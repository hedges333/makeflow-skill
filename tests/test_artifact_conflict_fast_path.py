#!/usr/bin/env python3
"""Hermetic Tier 1 unit and integration tests for deterministic artifact conflict fast path (GH-506).

Covers ``sync.deterministicArtifacts`` config normalization and cascade,
artifact-only versus mixed conflict classification in ``lib/gates/main_sync.py``,
verified in-place ``approved_tree.txt`` re-locking in ``lib/gates/artifact_relock.py``,
state machine and trial-merge integration, CLI/Makefile synthesis, governance
parity, and documentation contracts.
"""

import dataclasses
import io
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


class TestDeterministicArtifactConfig(unittest.TestCase):
  """Slice 1 tests for sync.deterministicArtifacts schema, normalizer, and cascade."""

  def test_default_schema_parity_across_manifests_and_defaults(self) -> None:
    """default_config.json, config.json.example, and DEFAULT_WORKFLOW_CONFIG declare sync.deterministicArtifacts."""
    from lib.config import DEFAULT_WORKFLOW_CONFIG, load_default_config

    expected = {
        "deterministicArtifacts": [],
        "autoFastForwardBeforeRegression": True,
        "trialMergeBeforeRegressionOnSkip": True,
    }
    self.assertEqual(DEFAULT_WORKFLOW_CONFIG.get("sync"), expected)
    self.assertEqual(load_default_config().get("sync"), expected)

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      sync_values = {
          k: v
          for k, v in (data.get("sync") or {}).items()
          if not k.startswith("$comment")
      }
      self.assertEqual(
          sync_values,
          expected,
          f"Missing or mismatched sync.deterministicArtifacts in {rel_path}",
      )

  def test_normalize_sync_config_validates_paths_and_rejects_malformed_entries(
      self,
  ) -> None:
    """_normalize_sync_config normalizes valid specs and rejects escaping, reserved, or unverified entries."""
    import lib.config as cfg_pkg
    from lib.config.normalizers import _normalize_sync_config

    self.assertIs(cfg_pkg._normalize_sync_config, _normalize_sync_config)
    default_sync = {
        "deterministicArtifacts": [],
        "autoFastForwardBeforeRegression": True,
        "trialMergeBeforeRegressionOnSkip": True,
    }
    self.assertEqual(_normalize_sync_config(None), default_sync)
    self.assertEqual(_normalize_sync_config("bad"), default_sync)
    self.assertEqual(
        _normalize_sync_config({"deterministicArtifacts": "bad"}),
        default_sync,
    )

    raw = {
        "deterministicArtifacts": [
            {
                "path": "./skills\\makeflow\\data/scars_registry.db",
                "rebuildCmd": "  git checkout origin/main -- skills/makeflow/data/scars_registry.db && make build-scars  ",
                "verifyCmd": "  python3 scripts/build_scars_db.py --check  ",
            },
            {
                "path": "docs/api/index.md",
                "verifyCmd": "make docs-check",
            },
            # Duplicate normalized path overrides earlier entry cleanly without duplication.
            {
                "path": "docs/api/index.md",
                "rebuildCmd": "make docs",
                "verifyCmd": "make docs-check",
            },
            # Invalid entries that must fail closed and be dropped:
            "not-a-dict",
            {"path": "", "verifyCmd": "true"},
            {"path": "missing_verify.bin", "rebuildCmd": "make build"},
            {"path": "blank_verify.bin", "verifyCmd": "   "},
            {"path": "/etc/passwd", "verifyCmd": "true"},
            {"path": "../escape.db", "verifyCmd": "true"},
            {"path": "a/../../escape.db", "verifyCmd": "true"},
            {"path": ".git/config", "verifyCmd": "true"},
            {"path": ".workflow/state/approved_tree.txt", "verifyCmd": "true"},
            {"path": "bad\x00path.db", "verifyCmd": "true"},
            {"path": "newline_cmd.db", "verifyCmd": "echo ok\nrm -rf /"},
            {
                "path": "newline_rebuild.db",
                "rebuildCmd": "make\nbuild",
                "verifyCmd": "true",
            },
        ]
    }
    normalized = _normalize_sync_config(raw)
    self.assertEqual(
        normalized,
        {
            "deterministicArtifacts": [
                {
                    "path": "skills/makeflow/data/scars_registry.db",
                    "rebuildCmd": (
                        "git checkout origin/main --"
                        " skills/makeflow/data/scars_registry.db && make build-scars"
                    ),
                    "verifyCmd": "python3 scripts/build_scars_db.py --check",
                },
                {
                    "path": "docs/api/index.md",
                    "rebuildCmd": "make docs",
                    "verifyCmd": "make docs-check",
                },
            ],
            "autoFastForwardBeforeRegression": True,
            "trialMergeBeforeRegressionOnSkip": True,
        },
    )

  def test_workflow_config_loader_cascades_sync_deterministic_artifacts(
      self,
  ) -> None:
    """WorkflowConfigLoader exposes normalized sync.deterministicArtifacts in resolve and hook configs."""
    from lib.config.agent_paths import PathContext
    from lib.config.loader import WorkflowConfigLoader

    with tempfile.TemporaryDirectory() as tmpdir:
      home = os.path.join(tmpdir, "home")
      ws = os.path.join(tmpdir, "ws")
      os.makedirs(home)
      os.makedirs(os.path.join(ws, ".workflow"))

      with open(
          os.path.join(ws, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "sync": {
                    "deterministicArtifacts": [
                        {
                            "path": "./build/schema.bin",
                            "rebuildCmd": "make schema",
                            "verifyCmd": "make schema-check",
                        },
                        {
                            "path": "../bad.bin",
                            "verifyCmd": "true",
                        },
                    ]
                }
            },
            fh,
        )

      loader = WorkflowConfigLoader(
          context=PathContext(workspace_dir=ws, agent="gemini", home_dir=home),
          env={},
      )
      resolved = loader.resolve_workflow_config()
      self.assertEqual(
          resolved["sync"]["deterministicArtifacts"],
          [
              {
                  "path": "build/schema.bin",
                  "rebuildCmd": "make schema",
                  "verifyCmd": "make schema-check",
              }
          ],
      )
      hook_cfg, _ = loader.get_workflow_config([ws])
      self.assertEqual(
          hook_cfg["sync"]["deterministicArtifacts"],
          resolved["sync"]["deterministicArtifacts"],
      )

  def test_makeflow_repo_config_declares_scars_registry_db_artifact(self) -> None:
    """Makeflow .workflow/config.json declares skills/makeflow/data/scars_registry.db."""
    from lib.config import resolve_workflow_config

    cfg = resolve_workflow_config(workspace_dir=REPO_ROOT)
    artifacts = cfg.get("sync", {}).get("deterministicArtifacts", [])
    matching = [
        item
        for item in artifacts
        if item.get("path") == "skills/makeflow/data/scars_registry.db"
    ]
    self.assertEqual(len(matching), 1)
    self.assertEqual(
        matching[0]["rebuildCmd"],
        "make build-scars",
    )
    self.assertEqual(
        matching[0]["verifyCmd"],
        "python3 scripts/build_scars_db.py --check",
    )


class TestArtifactConflictClassification(unittest.TestCase):
  """Slice 2 tests for lib/gates/main_sync.py artifact-only conflict detection and reflexes."""

  def test_classify_artifact_only_vs_mixed_and_empty_conflicts(self) -> None:
    """classify_artifact_only_conflicts distinguishes artifact-only conflicts from mixed or empty cases."""
    from lib.gates.main_sync import (
        DeterministicArtifactSpec,
        classify_artifact_only_conflicts,
    )

    configured = [
        {
            "path": "skills/makeflow/data/scars_registry.db",
            "rebuildCmd": "git checkout origin/main -- skills/makeflow/data/scars_registry.db && make build-scars",
            "verifyCmd": "python3 scripts/build_scars_db.py --check",
        },
        {
            "path": "docs/api/index.md",
            "rebuildCmd": "make docs",
            "verifyCmd": "make docs-check",
        },
    ]

    empty = classify_artifact_only_conflicts([], configured)
    self.assertFalse(empty.artifact_only)
    self.assertEqual(empty.matched_artifacts, ())
    self.assertEqual(empty.non_artifact_conflicts, ())

    artifact_only = classify_artifact_only_conflicts(
        ["skills/makeflow/data/scars_registry.db"], configured
    )
    self.assertTrue(artifact_only.artifact_only)
    self.assertEqual(len(artifact_only.matched_artifacts), 1)
    self.assertIsInstance(
        artifact_only.matched_artifacts[0], DeterministicArtifactSpec
    )
    self.assertEqual(
        artifact_only.matched_artifacts[0].path,
        "skills/makeflow/data/scars_registry.db",
    )
    self.assertEqual(artifact_only.non_artifact_conflicts, ())

    mixed = classify_artifact_only_conflicts(
        ["skills/makeflow/data/scars_registry.db", "lib/gates/main_sync.py"],
        configured,
    )
    self.assertFalse(mixed.artifact_only)
    self.assertEqual(mixed.non_artifact_conflicts, ("lib/gates/main_sync.py",))

    # Artifact without verifyCmd cannot qualify for the fast path.
    unverified = classify_artifact_only_conflicts(
        ["build/out.bin"],
        [{"path": "build/out.bin", "rebuildCmd": "make build", "verifyCmd": ""}],
    )
    self.assertFalse(unverified.artifact_only)
    self.assertEqual(unverified.non_artifact_conflicts, ("build/out.bin",))

  def test_evaluate_main_sync_gate_emits_fast_path_for_artifact_only_and_fallback_for_mixed(
      self,
  ) -> None:
    """evaluate_main_sync_gate emits fast-path guidance on artifact-only conflicts and GH-326 fallback on mixed conflicts."""
    from lib.gates.main_sync import evaluate_main_sync_gate

    configured = [
        {
            "path": "skills/makeflow/data/scars_registry.db",
            "rebuildCmd": "git checkout origin/main -- skills/makeflow/data/scars_registry.db && make build-scars",
            "verifyCmd": "python3 scripts/build_scars_db.py --check",
        }
    ]
    artifact_sync = {
        "status": "CONFLICT",
        "upstream_ref": "origin/main",
        "behind_count": 2,
        "conflicting_files": ["skills/makeflow/data/scars_registry.db"],
    }
    decision = evaluate_main_sync_gate(
        artifact_sync, deterministic_artifacts=configured
    )
    self.assertFalse(decision.ok)
    self.assertIsNotNone(decision.failure)
    assert decision.failure is not None
    self.assertEqual(decision.failure.scar_id, "GIT-0020")
    self.assertEqual(decision.failure.code, "UPSTREAM_MAIN_CONFLICT")
    reflex_lower = decision.failure.reflex.lower()
    self.assertIn("without altering git state", reflex_lower)
    self.assertIn("scar-git-0025", reflex_lower)
    self.assertIn("git rebase origin/main", reflex_lower)
    self.assertIn("rebuild-artifacts", reflex_lower)
    self.assertIn("relock-artifacts", reflex_lower)
    self.assertIn("python3 scripts/build_scars_db.py --check", decision.failure.reflex)
    self.assertIn("without target 40", reflex_lower)

    mixed_sync = {
        "status": "CONFLICT",
        "upstream_ref": "origin/main",
        "behind_count": 2,
        "conflicting_files": [
            "skills/makeflow/data/scars_registry.db",
            "lib/gates/state_machine.py",
        ],
    }
    mixed_decision = evaluate_main_sync_gate(
        mixed_sync, deterministic_artifacts=configured
    )
    self.assertFalse(mixed_decision.ok)
    self.assertIsNotNone(mixed_decision.failure)
    assert mixed_decision.failure is not None
    self.assertIn("conflicting hunks", mixed_decision.failure.reflex.lower())
    self.assertIn(
        "target 40 adversarial review", mixed_decision.failure.reflex.lower()
    )
    self.assertNotIn("relock-artifacts", mixed_decision.failure.reflex.lower())

  def test_format_artifact_conflict_reflex_supports_rebase_and_open_pr_merge_modes(
      self,
  ) -> None:
    """format_artifact_conflict_reflex emits rebase pre-PR and forward merge on open PRs (SCAR-GIT-0018)."""
    from lib.gates.main_sync import (
        DeterministicArtifactSpec,
        format_artifact_conflict_reflex,
    )

    spec = DeterministicArtifactSpec(
        path="skills/makeflow/data/scars_registry.db",
        rebuild_cmd="make build-scars",
        verify_cmd="python3 scripts/build_scars_db.py --check",
    )
    rebase_msg = format_artifact_conflict_reflex(
        "origin/main", (spec,), integration_mode="rebase"
    )
    self.assertIn("git rebase origin/main", rebase_msg)
    self.assertIn("relock-artifacts", rebase_msg)
    self.assertIn("SCAR-GIT-0025", rebase_msg)

    merge_msg = format_artifact_conflict_reflex(
        "origin/main", (spec,), integration_mode="merge"
    )
    self.assertIn("git fetch origin main && git merge origin/main", merge_msg)
    self.assertIn("relock-artifacts", merge_msg)
    self.assertIn("SCAR-GIT-0025", merge_msg)

    with self.assertRaises(ValueError):
      format_artifact_conflict_reflex(
          "origin/main", (spec,), integration_mode="force_push"
      )


def _git(
    repo_dir: str, *args: str, check: bool = True
) -> subprocess.CompletedProcess:
  """Runs an isolated Git command inside a temporary test repository."""
  env = dict(os.environ)
  env["GIT_CONFIG_GLOBAL"] = "/dev/null"
  env["GIT_CONFIG_NOSYSTEM"] = "1"
  env["GIT_EDITOR"] = "true"
  return subprocess.run(
      ["git", *args],
      cwd=repo_dir,
      env=env,
      capture_output=True,
      text=True,
      errors="replace",
      check=check,
  )


def _write_text(path: str, content: str) -> None:
  """Writes UTF-8 text creating parent directories."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    fh.write(content)


def _setup_artifact_conflict_repo(
    tmp_dir: str,
    *,
    include_non_artifact_conflict: bool = False,
    verify_cmd: str = "python3 scripts/verify_artifact.py",
    rebuild_cmd: str = (
        "git checkout origin/main -- build/index.bin && python3 scripts/build_artifact.py"
    ),
) -> dict:
  """Creates an isolated temporary Git repo with a local bare origin and artifact conflict.

  Both upstream main and the feature branch add disjoint JSON data files under
  ``data/`` and rebuild the binary deterministic artifact ``build/index.bin``
  from all ``data/*.json`` files.
  """
  bare_dir = os.path.join(tmp_dir, "origin.git")
  os.makedirs(bare_dir)
  _git(bare_dir, "init", "-q", "--bare")

  seed_dir = os.path.join(tmp_dir, "seed")
  os.makedirs(seed_dir)
  _git(seed_dir, "init", "-q", "-b", "main")
  _git(seed_dir, "config", "user.email", "test@example.com")
  _git(seed_dir, "config", "user.name", "Test User")
  _git(seed_dir, "config", "commit.gpgsign", "false")

  # Deterministic binary builder and parity checker scripts (fast, stdlib-only).
  _write_text(
      os.path.join(seed_dir, "scripts", "build_artifact.py"),
      "import glob, json, os\n"
      "items = []\n"
      "for p in sorted(glob.glob('data/*.json')):\n"
      "  with open(p, 'r', encoding='utf-8') as f:\n"
      "    items.append((os.path.basename(p), json.load(f)))\n"
      "os.makedirs('build', exist_ok=True)\n"
      "payload = b'\\x00BIN\\x01' + json.dumps(items, sort_keys=True).encode('utf-8')\n"
      "with open('build/index.bin', 'wb') as f:\n"
      "  f.write(payload)\n",
  )
  _write_text(
      os.path.join(seed_dir, "scripts", "verify_artifact.py"),
      "import glob, json, os, sys\n"
      "items = []\n"
      "for p in sorted(glob.glob('data/*.json')):\n"
      "  with open(p, 'r', encoding='utf-8') as f:\n"
      "    items.append((os.path.basename(p), json.load(f)))\n"
      "expected = b'\\x00BIN\\x01' + json.dumps(items, sort_keys=True).encode('utf-8')\n"
      "with open('build/index.bin', 'rb') as f:\n"
      "  actual = f.read()\n"
      "if actual != expected:\n"
      "  sys.stderr.write('artifact drift\\n')\n"
      "  sys.exit(1)\n",
  )
  _write_text(
      os.path.join(seed_dir, "data", "base.json"),
      json.dumps({"id": "base"}) + "\n",
  )
  _write_text(os.path.join(seed_dir, "src", "app.py"), "VALUE = 1\n")
  _write_text(
      os.path.join(seed_dir, ".workflow", "config.json"),
      json.dumps(
          {
              "testing": {"regressionCommand": "python3 -c 'import sys; sys.exit(0)'"},
              "sync": {
                  "deterministicArtifacts": [
                      {
                          "path": "build/index.bin",
                          "rebuildCmd": rebuild_cmd,
                          "verifyCmd": verify_cmd,
                      }
                  ]
              },
          },
          indent=2,
      )
      + "\n",
  )
  subprocess.run(
      [sys.executable, "scripts/build_artifact.py"], cwd=seed_dir, check=True
  )
  _git(seed_dir, "add", "-A")
  _git(seed_dir, "commit", "-q", "-m", "chore: initial baseline")
  _git(seed_dir, "remote", "add", "origin", bare_dir)
  _git(seed_dir, "push", "-q", "-u", "origin", "main")
  _git(bare_dir, "symbolic-ref", "HEAD", "refs/heads/main")
  base_sha = _git(seed_dir, "rev-parse", "HEAD").stdout.strip()

  # Clone working repo and create feature branch adding data/feature.json + rebuilt build/index.bin.
  work_dir = os.path.join(tmp_dir, "work")
  _git(tmp_dir, "clone", "-q", bare_dir, work_dir)
  _git(work_dir, "config", "user.email", "test@example.com")
  _git(work_dir, "config", "user.name", "Test User")
  _git(work_dir, "config", "commit.gpgsign", "false")
  _git(work_dir, "checkout", "-q", "-b", "feat/506-demo")
  _write_text(
      os.path.join(work_dir, "data", "feature.json"),
      json.dumps({"id": "feature"}) + "\n",
  )
  if include_non_artifact_conflict:
    _write_text(os.path.join(work_dir, "src", "app.py"), "VALUE = 200\n")
  subprocess.run(
      [sys.executable, "scripts/build_artifact.py"], cwd=work_dir, check=True
  )
  _git(work_dir, "add", "-A")
  _git(
      work_dir,
      "commit",
      "-q",
      "-m",
      "feat(data): add feature record (closes #506)",
  )
  approved_tree = _git(work_dir, "rev-parse", "HEAD^{tree}").stdout.strip()

  # Lock approved_tree.txt, approvals.json, and active_target.json at T60.
  state_dir = os.path.join(work_dir, ".workflow", "state")
  os.makedirs(state_dir, exist_ok=True)
  excl_path = _git(work_dir, "rev-parse", "--git-path", "info/exclude").stdout.strip()
  excl_abs = excl_path if os.path.isabs(excl_path) else os.path.join(work_dir, excl_path)
  _write_text(excl_abs, ".workflow/state/\n.workflow/archive/\n")
  _write_text(os.path.join(state_dir, "approved_tree.txt"), approved_tree + "\n")

  from lib.active_state import ActiveStateStore, ActiveTargetState
  from lib.approval_state import ApprovalStateStore

  ApprovalStateStore(state_dir).record_review_approval(1, approved_tree)
  ActiveStateStore(state_dir).save(
      ActiveTargetState(
          target="T60",
          target_name="push",
          previous_target="T50",
          status="ACTIVE",
          ticket_id="GH-506",
          branch="feat/506-demo",
          review_tree_sha=approved_tree,
      )
  )

  # Advance upstream main with a disjoint data/upstream.json + rebuilt build/index.bin.
  _write_text(
      os.path.join(seed_dir, "data", "upstream.json"),
      json.dumps({"id": "upstream"}) + "\n",
  )
  if include_non_artifact_conflict:
    _write_text(os.path.join(seed_dir, "src", "app.py"), "VALUE = 999\n")
  subprocess.run(
      [sys.executable, "scripts/build_artifact.py"], cwd=seed_dir, check=True
  )
  _git(seed_dir, "add", "-A")
  _git(seed_dir, "commit", "-q", "-m", "feat(data): add upstream record")
  _git(seed_dir, "push", "-q", "origin", "main")
  upstream_sha = _git(seed_dir, "rev-parse", "HEAD").stdout.strip()

  _git(work_dir, "fetch", "-q", "origin", "main")
  return {
      "bare_dir": bare_dir,
      "seed_dir": seed_dir,
      "work_dir": work_dir,
      "state_dir": state_dir,
      "base_sha": base_sha,
      "upstream_sha": upstream_sha,
      "approved_tree": approved_tree,
  }


class TestArtifactRelockGate(unittest.TestCase):
  """Slice 3 tests for lib/gates/artifact_relock.py snapshot, rebuild, and 4-check re-lock."""

  def test_module_hygiene_and_internal_state_registration(self) -> None:
    """lib/gates/artifact_relock.py has zero shebang and registers artifact_sync_state.json."""
    from lib.active_state import INTERNAL_STATE_JSON_FILES
    from lib.gates.artifact_relock import ARTIFACT_SYNC_STATE_FILENAME

    mod_path = os.path.join(REPO_ROOT, "lib", "gates", "artifact_relock.py")
    self.assertTrue(os.path.isfile(mod_path))
    with open(mod_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))
    self.assertEqual(ARTIFACT_SYNC_STATE_FILENAME, "artifact_sync_state.json")
    self.assertIn(ARTIFACT_SYNC_STATE_FILENAME, INTERNAL_STATE_JSON_FILES)

  def test_artifact_only_rebase_fast_path_relocks_in_place_without_t40(
      self,
  ) -> None:
    """Artifact-only conflict -> rebuild-artifacts -> rebase -> relock-artifacts re-locks tree and approvals."""
    from lib.active_state import ActiveStateStore
    from lib.approval_state import ApprovalStateStore
    from lib.gates.artifact_relock import (
        ArtifactRebuildRequest,
        ArtifactRelockRequest,
        ArtifactSyncStateStore,
        record_artifact_sync_snapshot,
        run_rebuild_artifacts_gate,
        run_relock_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]

      sync = inspect_main_sync(work_dir)
      self.assertEqual(sync["status"], "CONFLICT")
      self.assertTrue(sync["artifact_only_conflict"])
      self.assertEqual(sync["conflicting_files"], ["build/index.bin"])

      snap = record_artifact_sync_snapshot(
          work_dir, sync, integration_mode="rebase", source_target="T60"
      )
      self.assertIsNotNone(snap)
      assert snap is not None
      self.assertEqual(snap.base_sha, env["base_sha"])
      self.assertEqual(snap.approved_tree_sha, env["approved_tree"])

      # Operator-approved rebase stops with binary conflict on build/index.bin.
      rebase_proc = _git(work_dir, "rebase", "origin/main", check=False)
      self.assertNotEqual(rebase_proc.returncode, 0)

      # rebuild-artifacts executes configured rebuildCmd safely during active conflict.
      rebuild_res = run_rebuild_artifacts_gate(
          ArtifactRebuildRequest(repo_root=work_dir)
      )
      self.assertTrue(rebuild_res.ok, rebuild_res.failure)

      _git(work_dir, "add", "build/index.bin")
      _git(work_dir, "rebase", "--continue")
      new_tree = _git(work_dir, "rev-parse", "HEAD^{tree}").stdout.strip()
      self.assertNotEqual(new_tree, env["approved_tree"])

      relock_res = run_relock_artifacts_gate(
          ArtifactRelockRequest(repo_root=work_dir)
      )
      self.assertTrue(relock_res.ok, relock_res.failure)
      self.assertEqual(relock_res.json_payload["newTreeSha"], new_tree)
      self.assertEqual(relock_res.json_payload["previousTreeSha"], env["approved_tree"])
      self.assertEqual(
          relock_res.json_payload["verifiedArtifacts"], ["build/index.bin"]
      )

      with open(os.path.join(state_dir, "approved_tree.txt"), "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read().strip(), new_tree)
      self.assertEqual(
          ApprovalStateStore(state_dir).load().review.locked_tree_sha, new_tree
      )
      self.assertEqual(
          ActiveStateStore(state_dir).load().review_tree_sha, new_tree
      )
      self.assertFalse(ArtifactSyncStateStore(state_dir).exists())

  def test_artifact_only_open_pr_merge_fast_path_relocks_in_place(self) -> None:
    """Open-PR forward git merge origin/main with artifact-only conflict re-locks in place (SCAR-GIT-0018)."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.artifact_relock import (
        ArtifactRebuildRequest,
        ArtifactRelockRequest,
        record_artifact_sync_snapshot,
        run_rebuild_artifacts_gate,
        run_relock_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]

      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T70",
              target_name="bot-quiescence",
              previous_target="T60",
              status="ACTIVE",
              ticket_id="GH-506",
              branch="feat/506-demo",
              review_tree_sha=env["approved_tree"],
          )
      )
      sync = inspect_main_sync(work_dir)
      snap = record_artifact_sync_snapshot(
          work_dir, sync, integration_mode="merge", source_target="T70"
      )
      self.assertIsNotNone(snap)

      merge_proc = _git(work_dir, "merge", "origin/main", check=False)
      self.assertNotEqual(merge_proc.returncode, 0)

      rebuild_res = run_rebuild_artifacts_gate(
          ArtifactRebuildRequest(repo_root=work_dir)
      )
      self.assertTrue(rebuild_res.ok, rebuild_res.failure)

      _git(work_dir, "add", "build/index.bin")
      _git(work_dir, "merge", "--continue")
      new_tree = _git(work_dir, "rev-parse", "HEAD^{tree}").stdout.strip()

      relock_res = run_relock_artifacts_gate(
          ArtifactRelockRequest(repo_root=work_dir)
      )
      self.assertTrue(relock_res.ok, relock_res.failure)
      with open(os.path.join(state_dir, "approved_tree.txt"), "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read().strip(), new_tree)

  def test_mixed_conflict_rejects_snapshot_and_rebuild_artifacts(self) -> None:
    """Mixed artifact + non-artifact conflict clears snapshot and blocks rebuild-artifacts."""
    from lib.gates.artifact_relock import (
        ArtifactRebuildRequest,
        ArtifactSyncStateStore,
        record_artifact_sync_snapshot,
        run_rebuild_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(
          tmp, include_non_artifact_conflict=True
      )
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]

      sync = inspect_main_sync(work_dir)
      self.assertEqual(sync["status"], "CONFLICT")
      self.assertFalse(sync["artifact_only_conflict"])
      self.assertIn("src/app.py", sync["non_artifact_conflicts"])

      snap = record_artifact_sync_snapshot(
          work_dir, sync, integration_mode="rebase", source_target="T60"
      )
      self.assertIsNone(snap)
      self.assertFalse(ArtifactSyncStateStore(state_dir).exists())

      rebase_proc = _git(work_dir, "rebase", "origin/main", check=False)
      self.assertNotEqual(rebase_proc.returncode, 0)

      rebuild_res = run_rebuild_artifacts_gate(
          ArtifactRebuildRequest(repo_root=work_dir)
      )
      self.assertFalse(rebuild_res.ok)
      self.assertIsNotNone(rebuild_res.failure)
      assert rebuild_res.failure is not None
      self.assertEqual(rebuild_res.failure.code, "ARTIFACT_REBUILD_MIXED_CONFLICT")
      self.assertIn("src/app.py", rebuild_res.failure.trigger)
      _git(work_dir, "rebase", "--abort", check=False)

  def test_non_artifact_blob_drift_rejects_relock_and_preserves_approved_tree(
      self,
  ) -> None:
    """Any unreviewed non-artifact edit during rebase fails closed with ARTIFACT_RELOCK_NON_ARTIFACT_DRIFT."""
    from lib.gates.artifact_relock import (
        ArtifactRebuildRequest,
        ArtifactRelockRequest,
        record_artifact_sync_snapshot,
        run_rebuild_artifacts_gate,
        run_relock_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]

      sync = inspect_main_sync(work_dir)
      record_artifact_sync_snapshot(
          work_dir, sync, integration_mode="rebase", source_target="T60"
      )

      _git(work_dir, "rebase", "origin/main", check=False)
      self.assertTrue(
          run_rebuild_artifacts_gate(ArtifactRebuildRequest(repo_root=work_dir)).ok
      )
      # Sneak an unreviewed source edit into src/app.py during rebase!
      _write_text(os.path.join(work_dir, "src", "app.py"), "VALUE = 42  # drifted\n")
      _git(work_dir, "add", "build/index.bin", "src/app.py")
      _git(work_dir, "rebase", "--continue")

      relock_res = run_relock_artifacts_gate(
          ArtifactRelockRequest(repo_root=work_dir)
      )
      self.assertFalse(relock_res.ok)
      self.assertIsNotNone(relock_res.failure)
      assert relock_res.failure is not None
      self.assertEqual(
          relock_res.failure.code, "ARTIFACT_RELOCK_NON_ARTIFACT_DRIFT"
      )
      self.assertIn("src/app.py", relock_res.failure.trigger)
      self.assertIn("Target 40", relock_res.failure.reflex)
      # approved_tree.txt must remain untouched at the original approved tree!
      with open(os.path.join(state_dir, "approved_tree.txt"), "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read().strip(), env["approved_tree"])

  def test_failed_verifier_rejects_relock_and_preserves_approved_tree(
      self,
  ) -> None:
    """Non-zero verifyCmd exit fails closed with ARTIFACT_VERIFIER_FAILED and requires Target 40."""
    from lib.gates.artifact_relock import (
        ArtifactRelockRequest,
        record_artifact_sync_snapshot,
        run_relock_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]

      sync = inspect_main_sync(work_dir)
      record_artifact_sync_snapshot(
          work_dir, sync, integration_mode="rebase", source_target="T60"
      )

      _git(work_dir, "rebase", "origin/main", check=False)
      # Take origin/main's artifact WITHOUT running build_artifact.py so verify_artifact.py fails!
      _git(work_dir, "checkout", "origin/main", "--", "build/index.bin")
      _git(work_dir, "add", "build/index.bin")
      _git(work_dir, "rebase", "--continue")

      relock_res = run_relock_artifacts_gate(
          ArtifactRelockRequest(repo_root=work_dir)
      )
      self.assertFalse(relock_res.ok)
      self.assertIsNotNone(relock_res.failure)
      assert relock_res.failure is not None
      self.assertEqual(relock_res.failure.code, "ARTIFACT_VERIFIER_FAILED")
      self.assertIn("build/index.bin", relock_res.failure.trigger)
      self.assertIn("Target 40", relock_res.failure.reflex)
      with open(os.path.join(state_dir, "approved_tree.txt"), "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read().strip(), env["approved_tree"])

  def test_missing_upstream_integration_rejects_relock(self) -> None:
    """Calling relock-artifacts before rebasing or merging fails closed with ARTIFACT_RELOCK_NO_UPSTREAM_INTEGRATION."""
    from lib.gates.artifact_relock import (
        ArtifactRelockRequest,
        record_artifact_sync_snapshot,
        run_relock_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]

      sync = inspect_main_sync(work_dir)
      record_artifact_sync_snapshot(
          work_dir, sync, integration_mode="rebase", source_target="T60"
      )

      relock_res = run_relock_artifacts_gate(
          ArtifactRelockRequest(repo_root=work_dir)
      )
      self.assertFalse(relock_res.ok)
      self.assertIsNotNone(relock_res.failure)
      assert relock_res.failure is not None
      self.assertEqual(
          relock_res.failure.code, "ARTIFACT_RELOCK_NO_UPSTREAM_INTEGRATION"
      )

  def test_upstream_clobbered_and_auto_merged_non_artifact_drift_rejected(
      self,
  ) -> None:
    """Both auto-merged and upstream-clobbered non-artifact files fail closed with ARTIFACT_RELOCK_NON_ARTIFACT_DRIFT."""
    from lib.gates.artifact_relock import (
        ArtifactRebuildRequest,
        ArtifactRelockRequest,
        record_artifact_sync_snapshot,
        run_rebuild_artifacts_gate,
        run_relock_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    for clobber_upstream in (False, True):
      with self.subTest(clobber_upstream=clobber_upstream):
        with tempfile.TemporaryDirectory() as tmp:
          env = _setup_artifact_conflict_repo(tmp)
          seed_dir = env["seed_dir"]
          work_dir = env["work_dir"]
          state_dir = env["state_dir"]

          # Add a shared multi-line file on main, branch, and upstream (disjoint edits).
          _git(work_dir, "checkout", "-q", "main")
          _git(seed_dir, "reset", "-q", "--hard", env["base_sha"])
          shared_base = "line1\nline2\nline3\nline4\nline5\n"
          _write_text(os.path.join(seed_dir, "src", "shared.py"), shared_base)
          _git(seed_dir, "add", "src/shared.py")
          _git(seed_dir, "commit", "-q", "-m", "chore: add shared.py")
          _git(seed_dir, "push", "-q", "--force", "origin", "main")
          new_base = _git(seed_dir, "rev-parse", "HEAD").stdout.strip()

          _git(work_dir, "fetch", "-q", "origin", "main")
          _git(work_dir, "checkout", "-q", "-B", "feat/506-shared", new_base)
          branch_shared = "line1_feat\nline2\nline3\nline4\nline5\n"
          _write_text(os.path.join(work_dir, "src", "shared.py"), branch_shared)
          _write_text(
              os.path.join(work_dir, "data", "feature.json"),
              json.dumps({"id": "feature"}) + "\n",
          )
          subprocess.run(
              [sys.executable, "scripts/build_artifact.py"], cwd=work_dir, check=True
          )
          _git(work_dir, "add", "-A")
          _git(work_dir, "commit", "-q", "-m", "feat(data): edit shared and feature (closes #506)")
          approved_tree = _git(work_dir, "rev-parse", "HEAD^{tree}").stdout.strip()
          _write_text(os.path.join(state_dir, "approved_tree.txt"), approved_tree + "\n")

          # Upstream modifies disjoint line5 of src/shared.py and adds upstream.json.
          upstream_shared = "line1\nline2\nline3\nline4\nline5_upstream\n"
          _write_text(os.path.join(seed_dir, "src", "shared.py"), upstream_shared)
          _write_text(
              os.path.join(seed_dir, "data", "upstream.json"),
              json.dumps({"id": "upstream"}) + "\n",
          )
          subprocess.run(
              [sys.executable, "scripts/build_artifact.py"], cwd=seed_dir, check=True
          )
          _git(seed_dir, "add", "-A")
          _git(seed_dir, "commit", "-q", "-m", "feat(data): edit shared line5 and upstream")
          _git(seed_dir, "push", "-q", "origin", "main")
          _git(work_dir, "fetch", "-q", "origin", "main")

          sync = inspect_main_sync(work_dir)
          self.assertEqual(sync["status"], "CONFLICT")
          self.assertTrue(sync["artifact_only_conflict"])
          snap = record_artifact_sync_snapshot(
              work_dir, sync, integration_mode="rebase", source_target="T60"
          )
          self.assertIsNotNone(snap)

          _git(work_dir, "rebase", "origin/main", check=False)
          self.assertTrue(
              run_rebuild_artifacts_gate(ArtifactRebuildRequest(repo_root=work_dir)).ok
          )
          if clobber_upstream:
            # Silently clobber upstream's line5 edit back to the pre-sync branch blob!
            _write_text(os.path.join(work_dir, "src", "shared.py"), branch_shared)
            _git(work_dir, "add", "src/shared.py")
          _git(work_dir, "add", "build/index.bin")
          _git(work_dir, "rebase", "--continue")

          relock_res = run_relock_artifacts_gate(
              ArtifactRelockRequest(repo_root=work_dir)
          )
          self.assertFalse(relock_res.ok)
          self.assertIsNotNone(relock_res.failure)
          assert relock_res.failure is not None
          self.assertEqual(
              relock_res.failure.code, "ARTIFACT_RELOCK_NON_ARTIFACT_DRIFT"
          )
          self.assertIn("src/shared.py", relock_res.failure.trigger)
          with open(
              os.path.join(state_dir, "approved_tree.txt"), "r", encoding="utf-8"
          ) as fh:
            self.assertEqual(fh.read().strip(), approved_tree)

  def test_shell_runner_sanitizes_make_env_and_sets_dont_write_bytecode(
      self,
  ) -> None:
    """_default_shell_runner strips parent MAKEFLAGS/Makeflow vars and sets PYTHONDONTWRITEBYTECODE=1."""
    from lib.gates.artifact_relock import _default_shell_runner

    with tempfile.TemporaryDirectory() as tmp:
      poisoned = {
          "MAKEFLAGS": "-f .workflow/state/Makefile --no-print-directory",
          "MAKEOVERRIDES": "APPROVED=1",
          "MAKELEVEL": "2",
          "MFLAGS": "-w",
          "GNUMAKEFLAGS": "-r",
          "TICKET": "GH-506",
          "APPROVED": "1",
      }
      cmd = (
          f"{sys.executable} -c "
          "\"import json, os; print(json.dumps({k: os.environ.get(k) for k in "
          "('MAKEFLAGS','MAKEOVERRIDES','MAKELEVEL','MFLAGS','GNUMAKEFLAGS',"
          "'TICKET','APPROVED','PYTHONDONTWRITEBYTECODE')}))\""
      )
      with mock.patch.dict(os.environ, poisoned, clear=False):
        os.environ.pop("PYTHONDONTWRITEBYTECODE", None)
        proc = _default_shell_runner(tmp, cmd)
      self.assertEqual(proc.returncode, 0, proc.stderr)
      seen = json.loads(proc.stdout)
      for key in ("MAKEFLAGS", "MAKEOVERRIDES", "MAKELEVEL", "MFLAGS", "GNUMAKEFLAGS", "TICKET", "APPROVED"):
        self.assertIsNone(seen[key], f"Expected {key} stripped, got {seen[key]!r}")
      self.assertEqual(seen["PYTHONDONTWRITEBYTECODE"], "1")

  def test_failed_verify_regression_rejects_relock_and_preserves_approved_tree(
      self,
  ) -> None:
    """Failed Check 4 verify-regression fails closed and leaves approved_tree.txt untouched."""
    from lib.gates.artifact_relock import (
        ArtifactRebuildRequest,
        ArtifactRelockRequest,
        record_artifact_sync_snapshot,
        run_rebuild_artifacts_gate,
        run_relock_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]

      sync = inspect_main_sync(work_dir)
      record_artifact_sync_snapshot(
          work_dir, sync, integration_mode="rebase", source_target="T60"
      )
      _git(work_dir, "rebase", "origin/main", check=False)
      self.assertTrue(
          run_rebuild_artifacts_gate(ArtifactRebuildRequest(repo_root=work_dir)).ok
      )
      _git(work_dir, "add", "build/index.bin")
      _git(work_dir, "rebase", "--continue")

      relock_res = run_relock_artifacts_gate(
          ArtifactRelockRequest(
              repo_root=work_dir,
              regression_cmd=f"{sys.executable} -c 'import sys; sys.exit(1)'",
          )
      )
      self.assertFalse(relock_res.ok)
      self.assertIsNotNone(relock_res.failure)
      assert relock_res.failure is not None
      self.assertIn("REGRESSION", relock_res.failure.code)
      with open(os.path.join(state_dir, "approved_tree.txt"), "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read().strip(), env["approved_tree"])

  def test_mutating_verify_cmd_rejects_relock_with_mutated_tree(self) -> None:
    """A verifyCmd that mutates workspace files fails closed with ARTIFACT_VERIFIER_MUTATED_TREE."""
    from lib.gates.artifact_relock import (
        ArtifactRebuildRequest,
        ArtifactRelockRequest,
        record_artifact_sync_snapshot,
        run_rebuild_artifacts_gate,
        run_relock_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    with tempfile.TemporaryDirectory() as tmp:
      mutating_cmd = (
          f"{sys.executable} -c \"open('mutated_by_verify.tmp', 'w').write('dirty')\""
      )
      env = _setup_artifact_conflict_repo(tmp, verify_cmd=mutating_cmd)
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]

      sync = inspect_main_sync(work_dir)
      record_artifact_sync_snapshot(
          work_dir, sync, integration_mode="rebase", source_target="T60"
      )
      _git(work_dir, "rebase", "origin/main", check=False)
      self.assertTrue(
          run_rebuild_artifacts_gate(ArtifactRebuildRequest(repo_root=work_dir)).ok
      )
      _git(work_dir, "add", "build/index.bin")
      _git(work_dir, "rebase", "--continue")

      relock_res = run_relock_artifacts_gate(
          ArtifactRelockRequest(repo_root=work_dir)
      )
      self.assertFalse(relock_res.ok)
      self.assertIsNotNone(relock_res.failure)
      assert relock_res.failure is not None
      self.assertEqual(relock_res.failure.code, "ARTIFACT_VERIFIER_MUTATED_TREE")
      with open(os.path.join(state_dir, "approved_tree.txt"), "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read().strip(), env["approved_tree"])

  def test_rebuild_artifacts_preconditions_and_failure_codes(self) -> None:
    """rebuild-artifacts rejects idle trees, missing rebuildCmd, and failing rebuildCmd."""
    from lib.gates.artifact_relock import (
        ArtifactRebuildRequest,
        run_rebuild_artifacts_gate,
    )

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp, rebuild_cmd="")
      work_dir = env["work_dir"]

      # 1. Outside any active rebase/merge -> ARTIFACT_REBUILD_NO_ACTIVE_CONFLICT.
      idle_res = run_rebuild_artifacts_gate(
          ArtifactRebuildRequest(repo_root=work_dir)
      )
      self.assertFalse(idle_res.ok)
      assert idle_res.failure is not None
      self.assertEqual(idle_res.failure.code, "ARTIFACT_REBUILD_NO_ACTIVE_CONFLICT")

      # 2. Active artifact conflict with empty rebuildCmd -> ARTIFACT_REBUILD_CMD_MISSING.
      _git(work_dir, "rebase", "origin/main", check=False)
      missing_res = run_rebuild_artifacts_gate(
          ArtifactRebuildRequest(repo_root=work_dir)
      )
      self.assertFalse(missing_res.ok)
      assert missing_res.failure is not None
      self.assertEqual(missing_res.failure.code, "ARTIFACT_REBUILD_CMD_MISSING")
      _git(work_dir, "rebase", "--abort", check=False)

    with tempfile.TemporaryDirectory() as tmp_fail:
      env_fail = _setup_artifact_conflict_repo(
          tmp_fail, rebuild_cmd=f"{sys.executable} -c 'import sys; sys.exit(7)'"
      )
      _git(env_fail["work_dir"], "rebase", "origin/main", check=False)
      fail_res = run_rebuild_artifacts_gate(
          ArtifactRebuildRequest(repo_root=env_fail["work_dir"])
      )
      self.assertFalse(fail_res.ok)
      assert fail_res.failure is not None
      self.assertEqual(fail_res.failure.code, "ARTIFACT_REBUILD_FAILED")
      _git(env_fail["work_dir"], "rebase", "--abort", check=False)

  def test_relock_artifacts_preconditions_reject_dirty_missing_and_mismatched_tree(
      self,
  ) -> None:
    """relock-artifacts fails closed on dirty tree, missing snapshot, and approved_tree mismatch."""
    from lib.gates.artifact_relock import (
        ArtifactRelockRequest,
        ArtifactSyncStateStore,
        record_artifact_sync_snapshot,
        run_relock_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]

      # 1. Missing snapshot -> ARTIFACT_RELOCK_MISSING_SNAPSHOT.
      res_missing = run_relock_artifacts_gate(
          ArtifactRelockRequest(repo_root=work_dir)
      )
      self.assertFalse(res_missing.ok)
      assert res_missing.failure is not None
      self.assertEqual(res_missing.failure.code, "ARTIFACT_RELOCK_MISSING_SNAPSHOT")

      # 2. Mismatched approved_tree.txt -> ARTIFACT_RELOCK_TREE_MISMATCH.
      sync = inspect_main_sync(work_dir)
      record_artifact_sync_snapshot(
          work_dir, sync, integration_mode="rebase", source_target="T60"
      )
      _write_text(os.path.join(state_dir, "approved_tree.txt"), "deadbeef1234567\n")
      res_mismatch = run_relock_artifacts_gate(
          ArtifactRelockRequest(repo_root=work_dir)
      )
      self.assertFalse(res_mismatch.ok)
      assert res_mismatch.failure is not None
      self.assertEqual(res_mismatch.failure.code, "ARTIFACT_RELOCK_TREE_MISMATCH")

      # 3. Dirty working tree -> ARTIFACT_RELOCK_DIRTY_TREE.
      _write_text(os.path.join(work_dir, "untracked_dirty.txt"), "oops\n")
      res_dirty = run_relock_artifacts_gate(
          ArtifactRelockRequest(repo_root=work_dir)
      )
      self.assertFalse(res_dirty.ok)
      assert res_dirty.failure is not None
      self.assertEqual(res_dirty.failure.code, "ARTIFACT_RELOCK_DIRTY_TREE")
      self.assertTrue(ArtifactSyncStateStore(state_dir).exists())

  def test_compute_working_tree_sha_passes_split_index_false_and_handles_errors(
      self,
  ) -> None:
    """_compute_working_tree_sha passes -c core.splitIndex=false and catches ephemeral_git_index errors."""
    from lib.gates.artifact_relock import (
        ArtifactRebuildRequest,
        ArtifactRelockRequest,
        _compute_working_tree_sha,
        record_artifact_sync_snapshot,
        run_rebuild_artifacts_gate,
        run_relock_artifacts_gate,
    )
    from lib.gates.main_sync import inspect_main_sync

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]

      recorded_calls = []

      def _spy_git(repo_root, *git_args, **kwargs):
        recorded_calls.append(git_args)
        if "write-tree" in git_args:
          return subprocess.CompletedProcess(
              args=["git", *git_args],
              returncode=0,
              stdout="abcdef1234567890\n",
              stderr="",
          )
        return subprocess.CompletedProcess(
            args=["git", *git_args], returncode=0, stdout="", stderr=""
        )

      sha = _compute_working_tree_sha(work_dir, _spy_git)
      self.assertEqual(sha, "abcdef1234567890")
      self.assertEqual(
          recorded_calls,
          [
              ("-c", "core.splitIndex=false", "add", "-A"),
              ("-c", "core.splitIndex=false", "write-tree"),
          ],
      )

      # Verify ephemeral_git_index RuntimeError returns structured ARTIFACT_VERIFIER_TREE_HASH_FAILED.
      sync = inspect_main_sync(work_dir)
      record_artifact_sync_snapshot(
          work_dir, sync, integration_mode="rebase", source_target="T60"
      )
      _git(work_dir, "rebase", "origin/main", check=False)
      self.assertTrue(
          run_rebuild_artifacts_gate(ArtifactRebuildRequest(repo_root=work_dir)).ok
      )
      _git(work_dir, "add", "build/index.bin")
      _git(work_dir, "rebase", "--continue")

      with mock.patch(
          "lib.gates.artifact_relock.ephemeral_git_index",
          side_effect=RuntimeError("ephemeral index unavailable"),
      ):
        relock_res = run_relock_artifacts_gate(
            ArtifactRelockRequest(repo_root=work_dir)
        )
      self.assertFalse(relock_res.ok)
      assert relock_res.failure is not None
      self.assertEqual(relock_res.failure.code, "ARTIFACT_VERIFIER_TREE_HASH_FAILED")

  def test_no_remote_uniform_schema_yagni_requests_and_stale_snapshot_cleanup(
      self,
  ) -> None:
    """Covers NBO-3 uniform NO_REMOTE schema, NBO-4 stale snapshot clearing/mode inference, and NBO-5 YAGNI."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.artifact_relock import (
        ArtifactRebuildRequest,
        ArtifactRelockRequest,
        ArtifactSyncStateStore,
        record_artifact_sync_snapshot,
    )
    from lib.gates.main_sync import _no_remote_sync_result, inspect_main_sync
    from lib.gates.state_machine import _evaluate_upstream_sync
    from lib.gates.workflow_gates import WorkflowGatesScript

    # NBO-3: _no_remote_sync_result exposes the 4 additive keys.
    no_rem = _no_remote_sync_result()
    self.assertIn("merge_base", no_rem)
    self.assertIs(no_rem["artifact_only_conflict"], False)
    self.assertEqual(no_rem["conflicting_artifacts"], [])
    self.assertEqual(no_rem["non_artifact_conflicts"], [])

    # NBO-5: YAGNI removal of unused state_dir on ArtifactRebuildRequest & ArtifactRelockRequest.
    self.assertNotIn(
        "state_dir", {f.name for f in dataclasses.fields(ArtifactRebuildRequest)}
    )
    self.assertNotIn(
        "state_dir", {f.name for f in dataclasses.fields(ArtifactRelockRequest)}
    )

    # NBO-4: _check_main_sync infers merge/T75 from active_target.json, and
    # _evaluate_upstream_sync clears stale artifact_sync_state.json on clean sync.
    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T75",
              target_name="ready-to-land",
              previous_target="T70",
              status="ACTIVE",
              ticket_id="GH-506",
              branch="feat/506-demo",
              review_tree_sha=env["approved_tree"],
          )
      )
      out_ms, err_ms = io.StringIO(), io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=["--repo-root", work_dir, "main-sync", "--no-fetch", "--json"],
          stdout=out_ms,
          stderr=err_ms,
      )
      self.assertEqual(rc, 2)
      snap = ArtifactSyncStateStore(state_dir).load()
      self.assertIsNotNone(snap)
      assert snap is not None
      self.assertEqual(snap.integration_mode, "merge")
      self.assertEqual(snap.source_target, "T75")

      # When upstream sync becomes UP_TO_DATE, _evaluate_upstream_sync clears stale snapshot.
      with mock.patch(
          "lib.gates.state_machine.inspect_main_sync",
          return_value={
              "status": "UP_TO_DATE",
              "upstream_ref": "origin/main",
              "behind_count": 0,
              "conflicting_files": [],
          },
      ):
        clean_out = _evaluate_upstream_sync(
            "T60", "T70", work_dir, {"skipMainFetch": True}, state_dir=state_dir
        )
      self.assertTrue(clean_out.ok)
      self.assertFalse(ArtifactSyncStateStore(state_dir).exists())

  def test_check_main_sync_emits_open_pr_merge_reflex_for_artifact_and_mixed_conflicts(
      self,
  ) -> None:
    """check-main-sync and evaluate_main_sync_gate emit forward merge at T70-T80 and rebase pre-PR (SCAR-GIT-0018)."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.artifact_relock import infer_sync_integration_mode
    from lib.gates.main_sync import evaluate_main_sync_gate
    from lib.gates.workflow_gates import WorkflowGatesScript

    # Direct evaluate_main_sync_gate API honors integration_mode='merge'.
    artifact_sync = {
        "status": "CONFLICT",
        "upstream_ref": "origin/main",
        "behind_count": 1,
        "conflicting_files": ["build/index.bin"],
        "artifact_only_conflict": True,
        "conflicting_artifacts": [
            {
                "path": "build/index.bin",
                "rebuildCmd": "make build",
                "verifyCmd": "make verify",
            }
        ],
    }
    dec_art = evaluate_main_sync_gate(artifact_sync, integration_mode="merge")
    self.assertFalse(dec_art.ok)
    assert dec_art.failure is not None
    self.assertIn("git merge origin/main", dec_art.failure.reflex)
    self.assertNotIn("git rebase origin/main", dec_art.failure.reflex)

    mixed_sync = {
        "status": "CONFLICT",
        "upstream_ref": "origin/main",
        "behind_count": 1,
        "conflicting_files": ["src/app.py"],
        "artifact_only_conflict": False,
        "conflicting_artifacts": [],
    }
    dec_mix = evaluate_main_sync_gate(mixed_sync, integration_mode="merge")
    self.assertFalse(dec_mix.ok)
    assert dec_mix.failure is not None
    self.assertIn("git merge origin/main", dec_mix.failure.reflex)
    self.assertNotIn("git rebase origin/main", dec_mix.failure.reflex)

    # CLI check-main-sync infers merge at T75 for both artifact-only and mixed conflicts.
    for include_non_artifact in (False, True):
      with self.subTest(include_non_artifact=include_non_artifact):
        with tempfile.TemporaryDirectory() as tmp:
          env = _setup_artifact_conflict_repo(
              tmp, include_non_artifact_conflict=include_non_artifact
          )
          work_dir = env["work_dir"]
          state_dir = env["state_dir"]
          self.assertEqual(infer_sync_integration_mode(work_dir), ("rebase", "T60"))
          ActiveStateStore(state_dir).save(
              ActiveTargetState(
                  target="T75",
                  target_name="ready-to-land",
                  previous_target="T70",
                  status="ACTIVE",
                  ticket_id="GH-506",
                  branch="feat/506-demo",
                  review_tree_sha=env["approved_tree"],
              )
          )
          self.assertEqual(infer_sync_integration_mode(work_dir), ("merge", "T75"))
          out_ms, err_ms = io.StringIO(), io.StringIO()
          rc = WorkflowGatesScript().execute(
              args=["--repo-root", work_dir, "main-sync", "--no-fetch", "--json"],
              stdout=out_ms,
              stderr=err_ms,
          )
          self.assertEqual(rc, 2)
          reflex_payload = json.loads(err_ms.getvalue())
          self.assertIn("git merge origin/main", reflex_payload["reflex"])
          self.assertNotIn("git rebase origin/main", reflex_payload["reflex"])


class TestArtifactFastPathIntegration(unittest.TestCase):
  """Slice 4 tests for state machine, trial merge, CLI/Makefile, and governance parity."""

  def test_state_machine_upstream_sync_records_snapshot_and_emits_fast_path(
      self,
  ) -> None:
    """_evaluate_upstream_sync emits fast-path reflex on artifact-only conflict and fallback on mixed."""
    from lib.gates.artifact_relock import ArtifactSyncStateStore
    from lib.gates.state_machine import _evaluate_upstream_sync

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]

      outcome = _evaluate_upstream_sync(
          "T50",
          "T60",
          work_dir,
          {"skipMainFetch": True},
          state_dir=state_dir,
      )
      self.assertFalse(outcome.ok)
      self.assertIsNotNone(outcome.failure)
      assert outcome.failure is not None
      self.assertEqual(outcome.failure.code, "UPSTREAM_MAIN_CONFLICT")
      self.assertIn("rebuild-artifacts", outcome.failure.reflex)
      self.assertIn("relock-artifacts", outcome.failure.reflex)
      self.assertIn("git rebase origin/main", outcome.failure.reflex)
      snap = ArtifactSyncStateStore(state_dir).load()
      self.assertIsNotNone(snap)
      assert snap is not None
      self.assertEqual(snap.conflicting_files, ("build/index.bin",))
      self.assertEqual(snap.integration_mode, "rebase")

    with tempfile.TemporaryDirectory() as tmp_mix:
      env_mix = _setup_artifact_conflict_repo(
          tmp_mix, include_non_artifact_conflict=True
      )
      out_mix = _evaluate_upstream_sync(
          "T50",
          "T60",
          env_mix["work_dir"],
          {"skipMainFetch": True},
          state_dir=env_mix["state_dir"],
      )
      self.assertFalse(out_mix.ok)
      self.assertIsNotNone(out_mix.failure)
      assert out_mix.failure is not None
      self.assertNotIn("relock-artifacts", out_mix.failure.reflex)
      self.assertIn("adversarial-critic", out_mix.failure.reflex)
      self.assertFalse(ArtifactSyncStateStore(env_mix["state_dir"]).exists())

  def test_trial_merge_textual_conflict_emits_open_pr_merge_fast_path(
      self,
  ) -> None:
    """run_trial_merge_verification records merge snapshot and emits open-PR fast-path guidance."""
    from lib.gates.artifact_relock import ArtifactSyncStateStore
    from lib.gates.trial_merge import run_trial_merge_verification

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      decision = run_trial_merge_verification(
          env["work_dir"],
          no_fetch=True,
          state_dir=env["state_dir"],
      )
      self.assertFalse(decision.ok)
      self.assertEqual(decision.status, "TEXTUAL_CONFLICT")
      self.assertIsNotNone(decision.failure)
      assert decision.failure is not None
      self.assertIn("git merge origin/main", decision.failure.reflex)
      self.assertIn("rebuild-artifacts", decision.failure.reflex)
      self.assertIn("relock-artifacts", decision.failure.reflex)
      snap = ArtifactSyncStateStore(env["state_dir"]).load()
      self.assertIsNotNone(snap)
      assert snap is not None
      self.assertEqual(snap.integration_mode, "merge")

  def test_cli_workflow_gates_and_state_makefile_wire_artifact_fast_path(
      self,
  ) -> None:
    """WorkflowGatesScript CLI, state Makefile, and reference manuals wire rebuild-artifacts and relock-artifacts."""
    from lib.gates.state_makefile import generate_state_makefile
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.reference_manuals import AUXILIARY_GATE_TARGET_MAP

    self.assertIn("rebuild-artifacts", AUXILIARY_GATE_TARGET_MAP)
    self.assertIn("relock-artifacts", AUXILIARY_GATE_TARGET_MAP)

    with tempfile.TemporaryDirectory() as tmp:
      env = _setup_artifact_conflict_repo(tmp)
      work_dir = env["work_dir"]
      state_dir = env["state_dir"]

      mk_text = generate_state_makefile(work_dir)
      self.assertIn("rebuild-artifacts:", mk_text)
      self.assertIn("relock-artifacts:", mk_text)
      self.assertIn("rebuild-artifacts relock-artifacts", mk_text)

      # Step 1: main-sync --no-fetch --json detects artifact-only conflict and records snapshot.
      out1, err1 = io.StringIO(), io.StringIO()
      rc1 = WorkflowGatesScript().execute(
          args=["--repo-root", work_dir, "main-sync", "--no-fetch", "--json"],
          stdout=out1,
          stderr=err1,
      )
      self.assertEqual(rc1, 2)
      self.assertIn("relock-artifacts", err1.getvalue())

      # Step 2: operator-approved rebase stops on build/index.bin; CLI rebuild-artifacts succeeds.
      _git(work_dir, "rebase", "origin/main", check=False)
      out2, err2 = io.StringIO(), io.StringIO()
      rc2 = WorkflowGatesScript().execute(
          args=["--repo-root", work_dir, "rebuild-artifacts", "--json"],
          stdout=out2,
          stderr=err2,
      )
      self.assertEqual(rc2, 0, err2.getvalue())
      self.assertEqual(
          json.loads(out2.getvalue())["rebuiltArtifacts"], ["build/index.bin"]
      )

      _git(work_dir, "add", "build/index.bin")
      _git(work_dir, "rebase", "--continue")
      new_tree = _git(work_dir, "rev-parse", "HEAD^{tree}").stdout.strip()

      # Step 3: CLI relock-artifacts --json proves 4 checks and re-locks approved_tree.txt.
      out3, err3 = io.StringIO(), io.StringIO()
      rc3 = WorkflowGatesScript().execute(
          args=["--repo-root", work_dir, "relock-artifacts", "--json"],
          stdout=out3,
          stderr=err3,
      )
      self.assertEqual(rc3, 0, err3.getvalue())
      payload = json.loads(out3.getvalue())
      self.assertEqual(payload["status"], "RELOCKED")
      self.assertEqual(payload["newTreeSha"], new_tree)
      with open(os.path.join(state_dir, "approved_tree.txt"), "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read().strip(), new_tree)

  def test_governance_parity_registration_for_artifact_relock(self) -> None:
    """artifact_relock.py and artifact_sync_state.json are registered across all governance sets."""
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import (
        GOVERNANCE_FILE_RELPATHS,
        STATE_GOVERNANCE_RELPATHS,
    )
    from lib.guards.tdd_guard import CORE_GOVERNANCE_FILES

    self.assertIn("lib/gates/artifact_relock.py", CORE_GOVERNANCE_FILES)
    self.assertIn("lib/gates/artifact_relock.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/gates/artifact_relock.py", HARNESS_INTERNAL_RELPATHS)
    self.assertIn(
        ".workflow/state/artifact_sync_state.json", STATE_GOVERNANCE_RELPATHS
    )
    tdd_doc = os.path.join(
        REPO_ROOT, "skills", "makeflow", "references", "03_tdd_and_code_quality.md"
    )
    with open(tdd_doc, "r", encoding="utf-8") as fh:
      self.assertIn("- `lib/gates/artifact_relock.py`", fh.read())


class TestArtifactFastPathDocsAndScars(unittest.TestCase):
  """Slice 5 contract tests for scars, configuration guides, and conflict protocol docs."""

  def _read_rel(self, *parts: str) -> str:
    path = os.path.join(REPO_ROOT, *parts)
    with open(path, "r", encoding="utf-8") as fh:
      return fh.read()

  def test_scars_git_20_and_git_23_document_deterministic_artifact_fast_path(
      self,
  ) -> None:
    """SCAR-GIT-0020 and SCAR-GIT-0023 document sync.deterministicArtifacts, relock-artifacts, and fallback."""
    text = self._read_rel(
        "skills", "makeflow", "references", "scars", "git_and_shell.md"
    )
    self.assertIn("sync.deterministicArtifacts", text)
    self.assertIn("rebuild-artifacts", text)
    self.assertIn("relock-artifacts", text)

  def test_clean_commit_and_pr_manual_documents_fast_path_and_four_checks(
      self,
  ) -> None:
    """06_clean_commit_and_pr.md Section 1 documents rebuild-artifacts, relock-artifacts, and 4 checks."""
    text = self._read_rel(
        "skills", "makeflow", "references", "06_clean_commit_and_pr.md"
    )
    self.assertIn("sync.deterministicArtifacts", text)
    self.assertIn("rebuild-artifacts", text)
    self.assertIn("relock-artifacts", text)
    self.assertIn("artifact_sync_state.json", text)

  def test_config_docs_document_sync_deterministic_artifacts_schema(
      self,
  ) -> None:
    """13_configuration_and_user_preferences.md and docs/configuration.md document sync.deterministicArtifacts."""
    for rel in (
        ("skills", "makeflow", "references", "13_configuration_and_user_preferences.md"),
        ("docs", "configuration.md"),
    ):
      text = self._read_rel(*rel)
      self.assertIn("deterministicArtifacts", text)
      self.assertIn("rebuildCmd", text)
      self.assertIn("verifyCmd", text)


if __name__ == "__main__":
  unittest.main()

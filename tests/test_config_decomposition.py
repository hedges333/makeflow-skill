#!/usr/bin/env python3
"""Hermetic unit tests for GH-317 lib/config/ subpackage decomposition.

Verifies anchored PLUGIN_ROOT resolution, pure normalizers with injectable env
mappings, WorkflowConfigLoader composition, backward-compatible lib.config
facade object-identity parity, and relocated agent_paths and scar_locations.
"""

import json
import os
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)


class TestConfigSubpackageStructure(unittest.TestCase):
  """Verifies lib/config/ package layout, PLUGIN_ROOT depth, and facade parity."""

  def test_plugin_root_resolves_to_repository_root_not_lib(self) -> None:
    """PLUGIN_ROOT points to the repository root containing plugin.json."""
    from lib.config.defaults import PLUGIN_ROOT

    self.assertEqual(os.path.realpath(PLUGIN_ROOT), os.path.realpath(_REPO_ROOT))
    self.assertTrue(os.path.isfile(os.path.join(PLUGIN_ROOT, "plugin.json")))
    self.assertTrue(os.path.isfile(os.path.join(PLUGIN_ROOT, "default_config.json")))

  def test_config_facade_reexports_all_canonical_symbols_by_identity(self) -> None:
    """lib.config facade re-exports submodule objects with exact object identity."""
    import lib.config as cfg
    from lib.config import defaults, loader, normalizers, paths, planning

    expected_identity = {
        "PLUGIN_ROOT": defaults.PLUGIN_ROOT,
        "DEFAULT_WORKFLOW_CONFIG": defaults.DEFAULT_WORKFLOW_CONFIG,
        "DEFAULT_SCAR_DATABASES": defaults.DEFAULT_SCAR_DATABASES,
        "DEFAULT_SCAR_QUERY_LIMIT": defaults.DEFAULT_SCAR_QUERY_LIMIT,
        "DEFAULT_SCAR_INCLUDE_DORMANT": defaults.DEFAULT_SCAR_INCLUDE_DORMANT,
        "DEFAULT_REVIEW_MIRROR_ARTIFACT": defaults.DEFAULT_REVIEW_MIRROR_ARTIFACT,
        "REVIEW_MIRROR_ARTIFACT_ENV_VAR": defaults.REVIEW_MIRROR_ARTIFACT_ENV_VAR,
        "SCARS_QUERY_LIMIT_ENV_VAR": defaults.SCARS_QUERY_LIMIT_ENV_VAR,
        "SCARS_INCLUDE_DORMANT_ENV_VAR": defaults.SCARS_INCLUDE_DORMANT_ENV_VAR,
        "sanitize_make_subprocess_env": defaults.sanitize_make_subprocess_env,
        "deep_merge": normalizers.deep_merge,
        "_normalize_workers_config": normalizers._normalize_workers_config,
        "_normalize_ci_config": normalizers._normalize_ci_config,
        "_normalize_review_config": normalizers._normalize_review_config,
        "_normalize_testing_config": normalizers._normalize_testing_config,
        "_normalize_scars_config": normalizers._normalize_scars_config,
        "_apply_scars_env_overrides": normalizers._apply_scars_env_overrides,
        "_normalize_planning_config": normalizers._normalize_planning_config,
        "expand_user_path": paths.expand_user_path,
        "expand_scar_database_path": paths.expand_scar_database_path,
        "insert_scar_databases_before_bundled": paths.insert_scar_databases_before_bundled,
        "is_plugin_dir": paths.is_plugin_dir,
        "is_ticket_active": paths.is_ticket_active,
        "find_state_dir": paths.find_state_dir,
        "resolve_state_dir": paths.resolve_state_dir,
        "resolve_workspace_dir": paths.resolve_workspace_dir,
        "should_prompt_planning_bdd_mode": planning.should_prompt_planning_bdd_mode,
        "save_planning_bdd_mode": planning.save_planning_bdd_mode,
        "WorkflowConfigLoader": loader.WorkflowConfigLoader,
        "load_default_config": loader.load_default_config,
        "get_workflow_config": loader.get_workflow_config,
        "load_database_config": loader.load_database_config,
        "resolve_workflow_config": loader.resolve_workflow_config,
    }
    for name, expected_obj in expected_identity.items():
      with self.subTest(symbol=name):
        self.assertIs(getattr(cfg, name), expected_obj)
    self.assertFalse(hasattr(cfg, "map_to_agy_tier"))
    self.assertFalse(hasattr(defaults, "map_to_agy_tier"))
    self.assertNotIn("map_to_agy_tier", cfg.__all__)
    import mcp.server as mcp_server

    self.assertFalse(hasattr(mcp_server, "map_to_agy_tier"))

  def test_relocated_agent_paths_and_scar_locations_under_lib_config(self) -> None:
    """agent_paths and scar_locations live directly inside lib/config/."""
    from lib.config.agent_paths import AgentPathRegistry, PathContext
    from lib.config.scar_locations import ScarLocations, resolve_scar_locations

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      os.makedirs(ws)
      os.makedirs(home)
      profile = AgentPathRegistry(home_dir=home).get_profile("gemini")
      self.assertEqual(profile.name, "gemini")
      ctx = PathContext(workspace_dir=ws, agent="gemini", home_dir=home)
      locs = resolve_scar_locations(context=ctx)
      self.assertIsInstance(locs, ScarLocations)
      self.assertTrue(locs.bundled_db.endswith("skills/makeflow/data/scars_registry.db"))


class TestConfigInjectableTestSeams(unittest.TestCase):
  """Verifies pure env injection in normalizers and WorkflowConfigLoader."""

  def test_normalizer_env_overrides_accept_injected_env_without_os_environ(self) -> None:
    """Worker and CI env overrides accept explicit env dicts hermetically."""
    from lib.config.normalizers import (
        _apply_ci_env_overrides,
        _apply_worker_env_overrides,
        _normalize_ci_config,
        _normalize_workers_config,
    )

    workers = _normalize_workers_config({})
    applied_workers = _apply_worker_env_overrides(
        workers,
        env={
            "MAKEFILE_WORKFLOW_TDD_MODE": "subagent",
            "MAKEFILE_WORKFLOW_CRITIC_MODEL": "pro",
        },
    )
    self.assertEqual(workers["tdd-worker"]["mode"], "subagent")
    self.assertEqual(workers["adversarial-critic"]["model"], "pro")
    self.assertIn(("MAKEFILE_WORKFLOW_TDD_MODE", "subagent"), applied_workers)
    self.assertIn(("MAKEFILE_WORKFLOW_CRITIC_MODEL", "pro"), applied_workers)

    ci_cfg = _normalize_ci_config({})
    applied_ci = _apply_ci_env_overrides(
        ci_cfg,
        env={
            "MAKEFILE_WORKFLOW_CI_POLL_INTERVAL": "15",
            "MAKEFILE_WORKFLOW_CI_ENABLE_PEER_REVIEWS": "true",
            "MAKEFILE_WORKFLOW_CI_PARKING_CRON": "*/10 * * * *",
        },
    )
    self.assertEqual(ci_cfg["pollIntervalSeconds"], 15)
    self.assertTrue(ci_cfg["enablePeerReviews"])
    self.assertEqual(ci_cfg["parkingCronExpression"], "*/10 * * * *")
    self.assertEqual(len(applied_ci), 3)

  def test_workflow_config_loader_cascades_with_injected_context_and_env(self) -> None:
    """WorkflowConfigLoader resolves cascade and env overrides hermetically."""
    from lib.config.agent_paths import PathContext
    from lib.config.loader import WorkflowConfigLoader

    with tempfile.TemporaryDirectory() as tmpdir:
      home = os.path.join(tmpdir, "home")
      ws = os.path.join(tmpdir, "workspace")
      os.makedirs(os.path.join(ws, ".workflow"), exist_ok=True)
      os.makedirs(home, exist_ok=True)

      local_cfg_path = os.path.join(ws, ".workflow", "config.json")
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "planning": {"bddMode": "planning_only"},
                "ci": {"pollIntervalSeconds": 12},
                "database": {"prodDatabases": ["prod_main"]},
            },
            fh,
        )

      loader = WorkflowConfigLoader(
          context=PathContext(workspace_dir=ws, agent="gemini", home_dir=home),
          env={
              "MAKEFILE_WORKFLOW_PLANNING_BDD_MODE": "adaptive",
              "MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS": "45",
              "MAKEFILE_WORKFLOW_PROD_DBS": "prod_billing",
          },
      )
      resolved = loader.resolve_workflow_config()
      self.assertEqual(resolved["planning"]["bddMode"], "adaptive")
      self.assertEqual(resolved["ci"]["pollIntervalSeconds"], 12)
      self.assertEqual(resolved["ci"]["quiescenceSeconds"], 45)
      self.assertEqual(
          resolved["database"]["prodDatabases"], ["prod_main", "prod_billing"]
      )
      self.assertIn("MAKEFILE_WORKFLOW_PLANNING_BDD_MODE=adaptive", resolved["envOverrides"])

      hook_cfg, source = loader.get_workflow_config([ws])
      self.assertEqual(hook_cfg["planning"]["bddMode"], "adaptive")
      self.assertIn(local_cfg_path, source)
      self.assertIn("MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS", source)


if __name__ == "__main__":
  unittest.main()

"""Behavioral tests for cross-agent path registry, ScarLocations, and SQLite scar config cascade (GH-117, GH-304)."""

import copy
import inspect
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

import lib.config as config_mod
import lib.config.scar_locations as scar_locations_mod
from lib.config.agent_paths import (
    AGENT_ALIASES,
    SUPPORTED_AGENTS,
    AgentPathProfile,
    AgentPathRegistry,
    PathContext,
    normalize_agent_name,
    resolve_path_context,
)
from lib.config import (
    DEFAULT_SCAR_DATABASES,
    DEFAULT_WORKFLOW_CONFIG,
    SCARS_ENV_VAR,
    expand_scar_database_path,
    expand_user_path,
    get_workflow_config,
    insert_scar_databases_before_bundled,
    load_database_config,
    load_default_config,
    resolve_workflow_config,
)
from lib.reflex import resolve_core_scar_probe
from lib.config.scar_locations import (
    ScarLocations,
    get_configured_scar_databases,
    resolve_scar_locations,
)


def _isolated_env(home_dir, extra=None):
  """Build a minimal isolated environment pointing HOME to a temporary directory."""
  env = {
      "HOME": home_dir,
      "PATH": os.environ.get("PATH", ""),
  }
  if extra:
    env.update(extra)
  return env


def _build_mock_fs_root(tmp_root):
  """Create a hermetic virtual filesystem root inside tmp_root."""
  home_dir = os.path.join(tmp_root, "home")
  ws_dir = os.path.join(tmp_root, "workspace")
  plugin_root = os.path.join(tmp_root, "plugin_root")
  shared_dir = os.path.join(tmp_root, "shared_team")
  for directory in (home_dir, ws_dir, plugin_root, shared_dir):
    os.makedirs(directory, exist_ok=True)
  return {
      "home": home_dir,
      "workspace": ws_dir,
      "plugin_root": plugin_root,
      "shared": shared_dir,
  }


class TestAgentPathRegistry(unittest.TestCase):
  """Tests canonical cross-agent path profiles for all six supported agents."""

  def test_lib_agent_paths_and_scar_locations_have_no_shebang(self):
    """Verifies lib/config/agent_paths.py and lib/config/scar_locations.py obey SCAR-ARCH-0005 with zero shebang header."""
    for rel in ("lib/config/agent_paths.py", "lib/config/scar_locations.py"):
      with self.subTest(rel=rel):
        with open(os.path.join(REPO_ROOT, rel), "r", encoding="utf-8") as fh:
          first_line = fh.readline()
        self.assertFalse(first_line.startswith("#!"))

  def test_six_agents_profiles_frozen_and_markdown_dir_attrs_removed(self):
    """Verifies all six agents map to canonical SQLite/config paths with obsolete Markdown scars_dir removed."""
    with tempfile.TemporaryDirectory() as fake_home:
      registry = AgentPathRegistry(home_dir=fake_home)
      self.assertFalse(hasattr(registry, "scars_dirs"))
      self.assertEqual(
          SUPPORTED_AGENTS,
          (
              "gemini",
              "claude",
              "cursor",
              "copilot",
              "codex",
              "chatgpt",
              "opencode",
              "grok",
          ),
      )
      expected_plugin_dirs = {
          "gemini": os.path.join(
              fake_home, ".gemini", "antigravity-cli", "plugin_data", "makeflow"
          ),
          "claude": os.path.join(
              fake_home, ".claude", "plugin_data", "makeflow"
          ),
          "cursor": os.path.join(
              fake_home, ".cursor", "plugin_data", "makeflow"
          ),
          "copilot": os.path.join(
              fake_home, ".copilot", "plugin_data", "makeflow"
          ),
          "codex": os.path.join(
              fake_home, ".codex", "plugin_data", "makeflow"
          ),
          "chatgpt": os.path.join(
              fake_home, ".chatgpt", "plugin_data", "makeflow"
          ),
          "opencode": os.path.join(
              fake_home, ".config", "opencode", "plugin_data", "makeflow"
          ),
          "grok": os.path.join(
              fake_home, ".grok", "plugin_data", "makeflow"
          ),
      }
      for agent_name, expected_dir in expected_plugin_dirs.items():
        with self.subTest(agent=agent_name):
          profile = registry.get_profile(agent_name)
          self.assertIsInstance(profile, AgentPathProfile)
          self.assertFalse(hasattr(profile, "scars_dir"))
          self.assertFalse(hasattr(profile, "legacy_config_paths"))
          self.assertEqual(profile.name, agent_name)
          self.assertEqual(profile.plugin_data_dir, expected_dir)
          self.assertEqual(
              profile.global_config_path,
              os.path.join(expected_dir, "config.json"),
          )
          self.assertEqual(
              profile.scars_db_path,
              os.path.join(expected_dir, "scars_registry.db"),
          )
          with self.assertRaises(AttributeError):
            profile.name = "mutated"  # type: ignore[misc]

      summary = registry.to_dict(agent="claude", workspace_dir="/tmp/ws")
      self.assertNotIn("userScarsDir", summary)
      self.assertNotIn("projectScarsDir", summary)
      self.assertNotIn("legacyConfigPaths", summary)
      self.assertIn("userScarsDbPath", summary)
      self.assertIn("projectScarsDbPath", summary)
      for agent_meta in summary["allAgents"].values():
        self.assertNotIn("scarsDir", agent_meta)
        self.assertIn("scarsDbPath", agent_meta)

  def test_agent_normalization_aliases_env_and_invalid_rejection(self):
    """Verifies alias normalization, MAKEFLOW_AGENT env resolution, and invalid input rejection."""
    self.assertEqual(normalize_agent_name(None), "gemini")
    self.assertEqual(normalize_agent_name(""), "gemini")
    self.assertEqual(normalize_agent_name("claude-code"), "claude")
    self.assertEqual(normalize_agent_name("agy"), "gemini")
    self.assertIn("claude-code", AGENT_ALIASES)
    with self.assertRaises(ValueError):
      normalize_agent_name("unknown-agent-xyz")

    with tempfile.TemporaryDirectory() as fake_home:
      registry = AgentPathRegistry(home_dir=fake_home)
      with mock.patch.dict(
          os.environ, _isolated_env(fake_home, {"MAKEFLOW_AGENT": "codex"}), clear=True
      ):
        self.assertEqual(registry.resolve_active_agent(), "codex")
        ordered = registry.all_profiles()
        self.assertEqual(ordered[0].name, "codex")
        self.assertEqual(len(ordered), 8)
        self.assertEqual(
            registry.scars_db_paths()[0],
            os.path.join(
                fake_home, ".codex", "plugin_data", "makeflow", "scars_registry.db"
            ),
        )
        self.assertEqual(registry.resolve_active_agent("cursor"), "cursor")
        with self.assertRaises(ValueError):
          registry.resolve_active_agent("not-a-real-agent")

      with mock.patch.dict(
          os.environ,
          _isolated_env(fake_home, {"MAKEFLOW_AGENT": "bogus_env_agent"}),
          clear=True,
      ):
        self.assertEqual(registry.resolve_active_agent(), "gemini")

  def test_agent_user_mcp_config_paths_and_backward_compat(self):
    """Verifies multi-path user-global MCP config resolution for all eight agents (GH-859, GH-861, GH-850)."""
    with tempfile.TemporaryDirectory() as fake_home:
      registry = AgentPathRegistry(home_dir=fake_home)
      expected_mcp_path_tuples = {
          "gemini": (
              os.path.join(fake_home, ".gemini", "settings.json"),
              os.path.join(
                  fake_home, ".gemini", "antigravity", "mcp_config.json"
              ),
              os.path.join(
                  fake_home, ".gemini", "antigravity-cli", "mcp_config.json"
              ),
          ),
          "claude": (
              os.path.join(fake_home, ".claude", "settings.json"),
              os.path.join(fake_home, ".claude.json"),
          ),
          "cursor": (os.path.join(fake_home, ".cursor", "mcp.json"),),
          "copilot": (os.path.join(fake_home, ".copilot", "mcp-config.json"),),
          "codex": (os.path.join(fake_home, ".codex", "config.toml"),),
          "chatgpt": (os.path.join(fake_home, ".chatgpt", "mcp.json"),),
          "opencode": (
              os.path.join(fake_home, ".config", "opencode", "opencode.json"),
              os.path.join(fake_home, ".config", "opencode", "opencode.jsonc"),
          ),
          "grok": (os.path.join(fake_home, ".grok", "config.toml"),),
      }
      for agent_name, expected_paths in expected_mcp_path_tuples.items():
        with self.subTest(agent=agent_name):
          profile = registry.get_profile(agent_name)
          self.assertEqual(profile.mcp_config_path, expected_paths[0])
          self.assertIsInstance(profile.mcp_config_paths, tuple)
          self.assertEqual(profile.mcp_config_paths, expected_paths)
          # Frozen dataclass with tuple fields stays hashable (SCAR-LANG-PYTHON-DATA-0006)
          self.assertIsInstance(hash(profile), int)

      ordered_cursor = registry.mcp_config_paths(active_agent="cursor")
      self.assertEqual(len(ordered_cursor), 12)
      self.assertEqual(len(set(ordered_cursor)), 12)
      self.assertEqual(ordered_cursor[0], expected_mcp_path_tuples["cursor"][0])

      ordered_gemini = registry.mcp_config_paths(active_agent="gemini")
      self.assertEqual(
          tuple(ordered_gemini[:3]), expected_mcp_path_tuples["gemini"]
      )

      ordered_claude = registry.mcp_config_paths(active_agent="claude")
      self.assertEqual(
          tuple(ordered_claude[:2]), expected_mcp_path_tuples["claude"]
      )

      summary = registry.to_dict(agent="gemini", workspace_dir="/tmp/ws")
      self.assertEqual(
          summary["userMcpConfigPath"], expected_mcp_path_tuples["gemini"][0]
      )
      self.assertEqual(
          summary["userMcpConfigPaths"],
          list(expected_mcp_path_tuples["gemini"]),
      )
      for agent_name, expected_paths in expected_mcp_path_tuples.items():
        self.assertEqual(
            summary["allAgents"][agent_name]["mcpConfigPath"],
            expected_paths[0],
        )
        self.assertEqual(
            summary["allAgents"][agent_name]["mcpConfigPaths"],
            list(expected_paths),
        )

      # Additive positional compatibility for 4-, 5-, and 6-arg callers (SCAR-API-0002)
      legacy_4 = AgentPathProfile("gemini", "/a", "/a/c.json", "/a/s.db")
      self.assertEqual(legacy_4.mcp_config_path, "")
      self.assertEqual(legacy_4.mcp_config_paths, ())
      legacy_5 = AgentPathProfile(
          "gemini", "/a", "/a/c.json", "/a/s.db", "/a/t.db"
      )
      self.assertEqual(legacy_5.mcp_config_path, "")
      self.assertEqual(legacy_5.mcp_config_paths, ())
      legacy_6 = AgentPathProfile(
          "gemini", "/a", "/a/c.json", "/a/s.db", "/a/t.db", "/a/m.json"
      )
      self.assertEqual(legacy_6.mcp_config_path, "/a/m.json")
      self.assertEqual(legacy_6.mcp_config_paths, ("/a/m.json",))

      # Dual-field normalization preserves canonical mcp_config_path and enforces tuple immutability
      from_paths_only = AgentPathProfile(
          "claude",
          "/a",
          "/a/c.json",
          "/a/s.db",
          mcp_config_paths=["/a/m1.json", "/a/m2.json", "/a/m1.json"],
      )
      self.assertEqual(from_paths_only.mcp_config_path, "/a/m1.json")
      self.assertEqual(
          from_paths_only.mcp_config_paths, ("/a/m1.json", "/a/m2.json")
      )
      dual_fields = AgentPathProfile(
          "claude",
          "/a",
          "/a/c.json",
          "/a/s.db",
          mcp_config_path="/a/primary.json",
          mcp_config_paths=("/a/secondary.json", "/a/primary.json"),
      )
      self.assertEqual(dual_fields.mcp_config_path, "/a/primary.json")
      self.assertEqual(
          dual_fields.mcp_config_paths, ("/a/primary.json", "/a/secondary.json")
      )

      # Reject bare str or bytes passed to mcp_config_paths (NBO-2)
      for bad_value in ("/a/m.json", b"/a/m.json"):
        with self.assertRaisesRegex(TypeError, "mcp_config_paths"):
          AgentPathProfile(
              "claude",
              "/a",
              "/a/c.json",
              "/a/s.db",
              mcp_config_paths=bad_value,  # type: ignore[arg-type]
          )


class TestScarLocationsAndConfigCascade(unittest.TestCase):
  """Tests ScarLocations single source of truth and single-list scars.databases cascade (GH-304)."""

  def test_default_schema_parity_across_manifests_and_code(self):
    """Verifies default_config.json, config.json.example, and DEFAULT_WORKFLOW_CONFIG declare single scars.databases."""
    expected_databases = [
        ".workflow/scars/scars_registry.db",
        "{agent_data}/scars_registry.db",
        "{plugin_root}/skills/makeflow/data/scars_registry.db",
    ]
    expected_scars = {
        "databases": expected_databases,
        "queryLimit": None,
        "includeDormant": True,
        "automationExposureThreshold": 3,
    }
    self.assertEqual(SCARS_ENV_VAR, "MAKEFILE_WORKFLOW_SCAR_DBS")
    self.assertEqual(list(DEFAULT_SCAR_DATABASES), expected_databases)
    self.assertEqual(DEFAULT_WORKFLOW_CONFIG["scars"], expected_scars)

    loaded_default = load_default_config()
    self.assertEqual(loaded_default["scars"], expected_scars)

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      scars_values = {
          k: v
          for k, v in data["scars"].items()
          if not k.startswith("$comment")
      }
      self.assertEqual(
          scars_values,
          expected_scars,
          msg=f"Schema mismatch in {rel_path}",
      )
      self.assertNotIn("directories", data["scars"])
      self.assertNotIn("extraDatabases", data["scars"])

  def test_token_and_relative_path_expansion_across_agents(self):
    """Verifies public expand_user_path and expand_scar_database_path expand tokens strictly inside mock root."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      registry = AgentPathRegistry(home_dir=fs["home"])

      self.assertEqual(expand_user_path("~", home_dir=fs["home"]), fs["home"])
      self.assertEqual(
          expand_user_path("~/team.db", home_dir=fs["home"]),
          os.path.join(fs["home"], "team.db"),
      )

      for agent_alias, canonical in (
          ("antigravity", "gemini"),
          ("claude-code", "claude"),
          ("codex", "codex"),
          ("cursor", "cursor"),
          ("copilot", "copilot"),
          ("opencode-ai", "opencode"),
      ):
        with self.subTest(agent=agent_alias):
          expected_agent_db = registry.get_profile(canonical).scars_db_path
          self.assertEqual(
              expand_scar_database_path(
                  "{agent_data}/scars_registry.db",
                  workspace_dir=fs["workspace"],
                  agent=agent_alias,
                  home_dir=fs["home"],
                  plugin_root=fs["plugin_root"],
              ),
              expected_agent_db,
          )

      self.assertEqual(
          expand_scar_database_path(
              ".workflow/scars/scars_registry.db",
              workspace_dir=fs["workspace"],
              home_dir=fs["home"],
              plugin_root=fs["plugin_root"],
          ),
          os.path.join(fs["workspace"], ".workflow", "scars", "scars_registry.db"),
      )
      self.assertEqual(
          expand_scar_database_path(
              "{workspace}/custom.db",
              workspace_dir=fs["workspace"],
              home_dir=fs["home"],
              plugin_root=fs["plugin_root"],
          ),
          os.path.join(fs["workspace"], "custom.db"),
      )
      self.assertEqual(
          expand_scar_database_path(
              "{plugin_root}/skills/makeflow/data/scars_registry.db",
              workspace_dir=fs["workspace"],
              home_dir=fs["home"],
              plugin_root=fs["plugin_root"],
          ),
          os.path.join(
              fs["plugin_root"], "skills", "makeflow", "data", "scars_registry.db"
          ),
      )

  def test_resolve_scar_locations_immutability_process_spokes_env_and_reflex_delegation(self):
    """Verifies ScarLocations fields, process_scar_files, env ordering, existing_databases, and lib/reflex delegation."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      spokes_dir = os.path.join(
          fs["plugin_root"], "skills", "makeflow", "references", "scars"
      )
      os.makedirs(spokes_dir, exist_ok=True)
      spoke_a = os.path.join(spokes_dir, "alpha.md")
      spoke_b = os.path.join(spokes_dir, "beta.md")
      with open(spoke_a, "w", encoding="utf-8") as fh:
        fh.write(
            "### SCAR-CUSTOM-99: Synthetic Spoke Test\n"
            "- **Socratic Probe**: Did lib/reflex delegate to resolve_scar_locations?\n"
        )
      with open(spoke_b, "w", encoding="utf-8") as fh:
        fh.write("# Beta\n")
      with open(os.path.join(spokes_dir, "notes.txt"), "w", encoding="utf-8") as fh:
        fh.write("ignored non-md file\n")

      proj_db = os.path.join(fs["workspace"], ".workflow", "scars", "scars_registry.db")
      os.makedirs(os.path.dirname(proj_db), exist_ok=True)
      with open(proj_db, "wb") as fh:
        fh.write(b"")

      env_single_db = os.path.join(fs["shared"], "single_override.db")
      env_extra_db = os.path.join(fs["shared"], "env_extra.db")
      with open(env_single_db, "wb") as fh:
        fh.write(b"")

      registry = AgentPathRegistry(home_dir=fs["home"])
      user_db = registry.get_profile("claude").scars_db_path
      bundled_db = os.path.join(
          fs["plugin_root"], "skills", "makeflow", "data", "scars_registry.db"
      )

      env = _isolated_env(
          fs["home"],
          {
              "MAKEFLOW_AGENT": "claude",
              "MAKEFLOW_SCARS_DB": env_single_db,
              SCARS_ENV_VAR: env_extra_db,
          },
      )
      with mock.patch.dict(os.environ, env, clear=True):
        loc = resolve_scar_locations(
            workspace_dir=fs["workspace"],
            home_dir=fs["home"],
            plugin_root=fs["plugin_root"],
        )

      self.assertIsInstance(loc, ScarLocations)
      with self.assertRaises(AttributeError):
        loc.process_scars_dir = "/mutated"  # type: ignore[misc]

      self.assertEqual(loc.process_scars_dir, spokes_dir)
      self.assertEqual(loc.process_scar_files, (spoke_a, spoke_b))
      self.assertEqual(loc.project_db, proj_db)
      self.assertEqual(loc.user_db, user_db)
      self.assertEqual(loc.bundled_db, bundled_db)
      # MAKEFLOW_SCARS_DB prepends first; MAKEFILE_WORKFLOW_SCAR_DBS inserts before bundled_db
      self.assertEqual(
          loc.databases,
          (env_single_db, proj_db, user_db, env_extra_db, bundled_db),
      )
      # Only files existing on disk appear in existing_databases
      self.assertEqual(loc.existing_databases, (env_single_db, proj_db))

      as_dict = loc.to_dict()
      self.assertEqual(as_dict["process_scars_dir"], spokes_dir)
      self.assertEqual(as_dict["process_scar_files"], [spoke_a, spoke_b])
      self.assertEqual(as_dict["configured_databases"], list(loc.databases))
      self.assertEqual(as_dict["existing_databases"], [env_single_db, proj_db])

      # lib/reflex.resolve_core_scar_probe delegates to resolve_scar_locations().process_scar_files
      probe = resolve_core_scar_probe("SCAR-CUSTOM-99", repo_root=fs["plugin_root"])
      self.assertEqual(probe, "Did lib/reflex delegate to resolve_scar_locations?")

  def test_explicit_scars_databases_override_reordering_and_bundled_omission(self):
    """Verifies scars.databases uses strict override semantics across user-global and project-local layers."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      registry = AgentPathRegistry(home_dir=fs["home"])
      user_cfg_path = registry.get_profile("claude").global_config_path
      os.makedirs(os.path.dirname(user_cfg_path), exist_ok=True)

      # User-global overrides default ordering (user before project, omitting bundled)
      with open(user_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "scars": {
                    "databases": [
                        "{agent_data}/scars_registry.db",
                        ".workflow/scars/scars_registry.db",
                    ]
                }
            },
            fh,
        )

      with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
        user_resolved = get_configured_scar_databases(
            workspace_dir=fs["workspace"],
            agent="claude",
            home_dir=fs["home"],
            plugin_root=fs["plugin_root"],
        )

      expected_user_db = registry.get_profile("claude").scars_db_path
      expected_proj_db = os.path.join(
          fs["workspace"], ".workflow", "scars", "scars_registry.db"
      )
      expected_bundled_db = os.path.join(
          fs["plugin_root"], "skills", "makeflow", "data", "scars_registry.db"
      )
      self.assertEqual(user_resolved, [expected_user_db, expected_proj_db])
      self.assertNotIn(expected_bundled_db, user_resolved)

      # Project-local overrides user-global ordering verbatim (custom before project, no bundled)
      custom_first_db = os.path.join(fs["shared"], "override_first.db")
      local_cfg_path = os.path.join(fs["workspace"], ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg_path), exist_ok=True)
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "scars": {
                    "databases": [
                        custom_first_db,
                        ".workflow/scars/scars_registry.db",
                    ]
                }
            },
            fh,
        )

      with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
        proj_resolved = get_configured_scar_databases(
            workspace_dir=fs["workspace"],
            agent="claude",
            home_dir=fs["home"],
            plugin_root=fs["plugin_root"],
        )

      self.assertEqual(proj_resolved, [custom_first_db, expected_proj_db])
      self.assertNotIn(expected_user_db, proj_resolved)
      self.assertNotIn(expected_bundled_db, proj_resolved)

      # MAKEFILE_WORKFLOW_SCAR_DBS appends at the end when bundled entry was omitted
      env_extra_db = os.path.join(fs["shared"], "env_appended.db")
      with mock.patch.dict(
          os.environ,
          _isolated_env(fs["home"], {SCARS_ENV_VAR: env_extra_db}),
          clear=True,
      ):
        appended = get_configured_scar_databases(
            workspace_dir=fs["workspace"],
            agent="claude",
            home_dir=fs["home"],
            plugin_root=fs["plugin_root"],
        )
      self.assertEqual(appended, [custom_first_db, expected_proj_db, env_extra_db])

  def test_full_config_cascade_layers_and_env_scar_db_insertion(self):
    """Verifies default -> user-global -> project-local -> env cascade ignores legacy ~/.gemini/config/makeflow.json (GH-536)."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      registry = AgentPathRegistry(home_dir=fs["home"])

      proj_custom_db = os.path.join(fs["shared"], "project_custom.db")
      env_custom_db = os.path.join(fs["shared"], "env_custom.db")

      # 1. Decoy legacy global config (must be ignored completely)
      legacy_path = os.path.join(fs["home"], ".gemini", "config", "makeflow.json")
      os.makedirs(os.path.dirname(legacy_path), exist_ok=True)
      with open(legacy_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "workers": {
                    "adversarial-critic": {"mode": "subagent", "model": "flash"},
                    "tdd-worker": {"mode": "subagent", "model": "flash_lite"},
                    "archaeology-worker": {"mode": "subagent", "model": "pro"},
                },
                "ci": {"quiescenceSeconds": 90, "pollIntervalSeconds": 15},
                "database": {
                    "prodDatabases": ["legacy_prod"],
                    "prodHosts": ["legacy.db.internal"],
                },
            },
            fh,
        )

      # 2. Active agent user-global config
      claude_cfg_path = registry.get_profile("claude").global_config_path
      os.makedirs(os.path.dirname(claude_cfg_path), exist_ok=True)
      with open(claude_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "workers": {
                    "adversarial-critic": {"mode": "subagent", "model": "pro"},
                    "triage-worker": {"mode": "subagent", "model": "flash"},
                },
                "ci": {"quiescenceSeconds": 60},
                "database": {
                    "prodDatabases": ["global_prod"],
                    "testDatabases": ["global_test"],
                },
            },
            fh,
        )

      # 3. Project-local config defines ordered scars.databases
      local_cfg_path = os.path.join(fs["workspace"], ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg_path), exist_ok=True)
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "workers": {"tdd-worker": {"mode": "subagent", "model": "pro"}},
                "ci": {"quiescenceSeconds": 0},
                "database": {
                    "testDatabases": ["local_test"],
                    "prodHosts": ["local.prod.host"],
                },
                "scars": {
                    "databases": [
                        ".workflow/scars/scars_registry.db",
                        "{agent_data}/scars_registry.db",
                        proj_custom_db,
                        "{plugin_root}/skills/makeflow/data/scars_registry.db",
                    ]
                },
            },
            fh,
        )

      env = _isolated_env(
          fs["home"],
          {
              "MAKEFLOW_AGENT": "claude",
              SCARS_ENV_VAR: f"{env_custom_db},{proj_custom_db}",
              "MAKEFILE_WORKFLOW_PROD_DBS": "env_prod",
          },
      )
      with mock.patch.dict(os.environ, env, clear=True):
        mcp_cfg = resolve_workflow_config(
            fs["workspace"], home_dir=fs["home"], plugin_root=fs["plugin_root"]
        )
        hook_cfg, hook_src = get_workflow_config(
            [fs["workspace"]], home_dir=fs["home"], plugin_root=fs["plugin_root"]
        )
        db_cfg = load_database_config(
            {"workspacePaths": [fs["workspace"]]}, home_dir=fs["home"]
        )
        ordered_dbs = get_configured_scar_databases(
            workspace_dir=fs["workspace"],
            home_dir=fs["home"],
            plugin_root=fs["plugin_root"],
        )

      expected_raw_dbs = [
          ".workflow/scars/scars_registry.db",
          "{agent_data}/scars_registry.db",
          proj_custom_db,
          env_custom_db,
          "{plugin_root}/skills/makeflow/data/scars_registry.db",
      ]
      for cfg in (mcp_cfg, hook_cfg):
        self.assertEqual(
            cfg["workers"]["archaeology-worker"],
            {"mode": "supervisor"},
        )
        self.assertEqual(
            cfg["workers"]["adversarial-critic"],
            {"mode": "subagent", "model": "pro"},
        )
        self.assertEqual(
            cfg["workers"]["triage-worker"],
            {"mode": "subagent", "model": "flash"},
        )
        self.assertEqual(
            cfg["workers"]["tdd-worker"],
            {"mode": "subagent", "model": "pro"},
        )
        self.assertNotIn("models", cfg)
        self.assertEqual(cfg["ci"]["pollIntervalSeconds"], 30)
        self.assertEqual(cfg["ci"]["quiescenceSeconds"], 0)
        self.assertEqual(cfg["scars"]["databases"], expected_raw_dbs)
        self.assertNotIn("extraDatabases", cfg["scars"])

      expected_proj_db = os.path.join(
          fs["workspace"], ".workflow", "scars", "scars_registry.db"
      )
      expected_user_db = registry.get_profile("claude").scars_db_path
      expected_bundled_db = os.path.join(
          fs["plugin_root"], "skills", "makeflow", "data", "scars_registry.db"
      )
      self.assertEqual(
          ordered_dbs,
          [
              expected_proj_db,
              expected_user_db,
              proj_custom_db,
              env_custom_db,
              expected_bundled_db,
          ],
      )

      for db_map in (mcp_cfg["database"], hook_cfg["database"], db_cfg):
        self.assertEqual(
            db_map["prodDatabases"],
            ["global_prod", "env_prod"],
        )
        self.assertEqual(
            db_map["prodHosts"],
            ["local.prod.host"],
        )
        self.assertEqual(
            db_map["testDatabases"],
            ["global_test", "local_test"],
        )

      self.assertEqual(mcp_cfg["configSource"], local_cfg_path)
      self.assertEqual(
          mcp_cfg["configSources"],
          [claude_cfg_path, local_cfg_path],
      )
      self.assertNotIn(legacy_path, mcp_cfg["configSources"])
      self.assertIn(
          f"{SCARS_ENV_VAR}={env_custom_db},{proj_custom_db}",
          mcp_cfg["envOverrides"],
      )
      self.assertIsNotNone(hook_src)
      self.assertIn(SCARS_ENV_VAR, hook_src)
      self.assertNotIn("makeflow.json", hook_src)

  def test_legacy_global_config_ignored_while_canonical_user_global_loads(self):
    """Verifies legacy ~/.gemini/config/makeflow.json is ignored while canonical user-global config loads (GH-536)."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      legacy_path = os.path.join(fs["home"], ".gemini", "config", "makeflow.json")
      os.makedirs(os.path.dirname(legacy_path), exist_ok=True)
      with open(legacy_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "ci": {"quiescenceSeconds": 0},
                "database": {"prodDatabases": ["legacy_prod"]},
            },
            fh,
        )

      with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
        hook_cfg, hook_src = get_workflow_config(
            [fs["workspace"]], home_dir=fs["home"], plugin_root=fs["plugin_root"]
        )
        mcp_cfg = resolve_workflow_config(
            fs["workspace"], home_dir=fs["home"], plugin_root=fs["plugin_root"]
        )
        db_cfg = load_database_config(
            {"workspacePaths": [fs["workspace"]]}, home_dir=fs["home"]
        )

      self.assertIsNone(hook_src)
      self.assertEqual(hook_cfg["ci"]["quiescenceSeconds"], 180)
      self.assertEqual(mcp_cfg["ci"]["quiescenceSeconds"], 180)
      self.assertEqual(mcp_cfg["configSource"], "defaults")
      self.assertEqual(mcp_cfg["configSources"], [])
      self.assertEqual(db_cfg["prodDatabases"], [])
      self.assertEqual(hook_cfg["scars"]["databases"], list(DEFAULT_SCAR_DATABASES))
      self.assertEqual(mcp_cfg["scars"]["databases"], list(DEFAULT_SCAR_DATABASES))

      # Non-vacuous positive check: canonical user-global config loads cleanly
      canonical_path = AgentPathRegistry(home_dir=fs["home"]).get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(canonical_path), exist_ok=True)
      with open(canonical_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "ci": {"quiescenceSeconds": 0},
                "database": {"prodDatabases": ["canonical_prod"]},
            },
            fh,
        )

      with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
        canon_hook_cfg, canon_hook_src = get_workflow_config(
            [fs["workspace"]], home_dir=fs["home"], plugin_root=fs["plugin_root"]
        )
        canon_mcp_cfg = resolve_workflow_config(
            fs["workspace"], home_dir=fs["home"], plugin_root=fs["plugin_root"]
        )
        canon_db_cfg = load_database_config(
            {"workspacePaths": [fs["workspace"]]}, home_dir=fs["home"]
        )

      self.assertEqual(canon_hook_src, canonical_path)
      self.assertEqual(canon_hook_cfg["ci"]["quiescenceSeconds"], 0)
      self.assertEqual(canon_mcp_cfg["ci"]["quiescenceSeconds"], 0)
      self.assertEqual(canon_mcp_cfg["configSource"], canonical_path)
      self.assertEqual(canon_mcp_cfg["configSources"], [canonical_path])
      self.assertEqual(canon_db_cfg["prodDatabases"], ["canonical_prod"])

  def test_corrupt_and_non_dict_json_recovery_and_workspace_fallback(self):
    """Verifies corrupt or non-dict JSON configs recover and fall back across workspace_paths."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      ws_corrupt = os.path.join(tmp_root, "ws_corrupt")
      ws_list = os.path.join(tmp_root, "ws_list")
      ws_valid = os.path.join(tmp_root, "ws_valid")
      ws_second_valid = os.path.join(tmp_root, "ws_second_valid")
      for d in (ws_corrupt, ws_list, ws_valid, ws_second_valid):
        os.makedirs(d, exist_ok=True)

      legacy_path = os.path.join(fs["home"], ".gemini", "config", "makeflow.json")
      os.makedirs(os.path.dirname(legacy_path), exist_ok=True)
      with open(legacy_path, "w", encoding="utf-8") as fh:
        fh.write("{not valid json")

      registry = AgentPathRegistry(home_dir=fs["home"])
      global_path = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_path), exist_ok=True)
      global_db = os.path.join(fs["shared"], "from_global.db")
      with open(global_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "workers": {"adversarial-critic": {"mode": "subagent", "model": "pro"}},
                "scars": {"databases": [global_db]},
            },
            fh,
        )

      corrupt_local = os.path.join(ws_corrupt, ".workflow", "config.json")
      os.makedirs(os.path.dirname(corrupt_local), exist_ok=True)
      with open(corrupt_local, "w", encoding="utf-8") as fh:
        fh.write("{broken")

      list_local = os.path.join(ws_list, ".workflow", "config.json")
      os.makedirs(os.path.dirname(list_local), exist_ok=True)
      with open(list_local, "w", encoding="utf-8") as fh:
        json.dump(["not", "a", "dict"], fh)

      fallback_db = os.path.join(fs["shared"], "from_fallback_ws.db")
      valid_local = os.path.join(ws_valid, ".workflow", "config.json")
      os.makedirs(os.path.dirname(valid_local), exist_ok=True)
      with open(valid_local, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "workers": {"tdd-worker": {"mode": "subagent", "model": "flash"}},
                "database": {"testDatabases": ["fallback_test_db"]},
                "scars": {"databases": [fallback_db, global_db]},
            },
            fh,
        )

      with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
        hook_cfg, hook_src = get_workflow_config(
            [ws_corrupt, ws_list, ws_valid],
            home_dir=fs["home"],
            plugin_root=fs["plugin_root"],
        )
        db_cfg = load_database_config(
            {"workspacePaths": [ws_corrupt, ws_list, ws_valid]},
            home_dir=fs["home"],
        )

      self.assertEqual(
          hook_cfg["workers"]["adversarial-critic"],
          {"mode": "subagent", "model": "pro"},
      )
      self.assertEqual(
          hook_cfg["workers"]["tdd-worker"],
          {"mode": "subagent", "model": "flash"},
      )
      self.assertEqual(
          hook_cfg["scars"]["databases"],
          [fallback_db, global_db],
      )
      self.assertIn("fallback_test_db", db_cfg["testDatabases"])
      self.assertEqual(hook_src, f"{global_path} + {valid_local}")
      self.assertEqual(hook_cfg["configSources"], [global_path, valid_local])

      second_local = os.path.join(ws_second_valid, ".workflow", "config.json")
      os.makedirs(os.path.dirname(second_local), exist_ok=True)
      with open(second_local, "w", encoding="utf-8") as fh:
        json.dump(
            {"workers": {"tdd-worker": {"mode": "subagent", "model": "pro"}}},
            fh,
        )

      with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
        first_wins_cfg, first_wins_src = get_workflow_config(
            [ws_valid, ws_second_valid],
            home_dir=fs["home"],
            plugin_root=fs["plugin_root"],
        )
      self.assertEqual(
          first_wins_cfg["workers"]["tdd-worker"],
          {"mode": "subagent", "model": "flash"},
      )
      self.assertEqual(first_wins_src, f"{global_path} + {valid_local}")

  def test_path_deduplication_and_normalization_with_relative_tilde_and_symlinks(self):
    """Verifies duplicate relative, absolute, tilde, and symlinked paths collapse keeping highest precedence."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      target_db = os.path.join(fs["home"], "shared_scars.db")
      with open(target_db, "wb") as fh:
        fh.write(b"")
      symlink_db = os.path.join(fs["shared"], "linked_scars.db")
      os.symlink(target_db, symlink_db)

      rel_proj_db = ".workflow/scars/scars_registry.db"
      abs_proj_db = os.path.join(fs["workspace"], ".workflow", "scars", "scars_registry.db")
      os.makedirs(os.path.dirname(abs_proj_db), exist_ok=True)
      with open(abs_proj_db, "wb") as fh:
        fh.write(b"")

      unique_env_db = os.path.join(fs["shared"], "unique_env.db")
      local_cfg = os.path.join(fs["workspace"], ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "scars": {
                    "databases": [
                        rel_proj_db,
                        "~/shared_scars.db",
                        abs_proj_db,
                        symlink_db,
                        "{plugin_root}/skills/makeflow/data/scars_registry.db",
                    ]
                }
            },
            fh,
        )

      with mock.patch.dict(
          os.environ,
          _isolated_env(
              fs["home"],
              {SCARS_ENV_VAR: f"{target_db},{symlink_db},{unique_env_db}"},
          ),
          clear=True,
      ):
        ordered = get_configured_scar_databases(
            workspace_dir=fs["workspace"],
            home_dir=fs["home"],
            plugin_root=fs["plugin_root"],
        )

      expected_bundled = os.path.join(
          fs["plugin_root"], "skills", "makeflow", "data", "scars_registry.db"
      )
      self.assertEqual(
          ordered,
          [
              abs_proj_db,
              target_db,
              unique_env_db,
              expected_bundled,
          ],
      )

  def test_resolve_scar_locations_workspace_none_isolates_from_ambient_cwd_config(self):
    """Verifies workspace_dir=None ignores ambient CWD .workflow/config.json while explicit workspace loads it."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      ambient_custom_db = os.path.join(fs["shared"], "ambient_cwd_custom.db")
      local_cfg_path = os.path.join(fs["workspace"], ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg_path), exist_ok=True)
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "scars": {
                    "databases": [
                        ".workflow/scars/scars_registry.db",
                        ambient_custom_db,
                        "{agent_data}/scars_registry.db",
                        "{plugin_root}/skills/makeflow/data/scars_registry.db",
                    ]
                }
            },
            fh,
        )

      prev_cwd = os.getcwd()
      try:
        os.chdir(fs["workspace"])
        with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
          isolated = resolve_scar_locations(
              workspace_dir=None,
              home_dir=fs["home"],
              plugin_root=fs["plugin_root"],
          )
          explicit = resolve_scar_locations(
              workspace_dir=fs["workspace"],
              home_dir=fs["home"],
              plugin_root=fs["plugin_root"],
          )
      finally:
        os.chdir(prev_cwd)

      self.assertIsNone(isolated.project_db)
      self.assertNotIn(ambient_custom_db, isolated.databases)
      self.assertEqual(
          explicit.project_db,
          os.path.join(fs["workspace"], ".workflow", "scars", "scars_registry.db"),
      )
      self.assertIn(ambient_custom_db, explicit.databases)

  def test_planning_bdd_mode_default_cascade_env_override_and_invalid_fallback(self):
    """GH-270: Verifies planning.bddMode defaults, file cascade, env override, and invalid fallback."""
    from lib.config import VALID_PLANNING_BDD_MODES

    self.assertEqual(
        VALID_PLANNING_BDD_MODES,
        ("adaptive", "full_gherkin", "planning_only", "ask"),
    )
    self.assertEqual(DEFAULT_WORKFLOW_CONFIG["planning"], {"bddMode": ""})
    self.assertEqual(load_default_config()["planning"], {"bddMode": ""})

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      planning_values = {
          k: v
          for k, v in data["planning"].items()
          if not k.startswith("$comment")
      }
      self.assertEqual(
          planning_values,
          {"bddMode": ""},
          msg=f"Missing planning.bddMode in {rel_path}",
      )

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      registry = AgentPathRegistry(home_dir=fake_home)
      global_cfg = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_cfg), exist_ok=True)
      with open(global_cfg, "w", encoding="utf-8") as fh:
        json.dump({"planning": {"bddMode": "full_gherkin"}}, fh)

      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        mcp_cfg = resolve_workflow_config(ws_dir)
        hook_cfg, _ = get_workflow_config([ws_dir])
      self.assertEqual(mcp_cfg["planning"]["bddMode"], "full_gherkin")
      self.assertEqual(hook_cfg["planning"]["bddMode"], "full_gherkin")

      # Project-local overrides user-global
      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"planning": {"bddMode": "adaptive"}}, fh)

      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        mcp_local = resolve_workflow_config(ws_dir)
        hook_local, _ = get_workflow_config([ws_dir])
      self.assertEqual(mcp_local["planning"]["bddMode"], "adaptive")
      self.assertEqual(hook_local["planning"]["bddMode"], "adaptive")

      # Env override takes highest precedence
      env = _isolated_env(
          fake_home, {"MAKEFILE_WORKFLOW_PLANNING_BDD_MODE": "planning_only"}
      )
      with mock.patch.dict(os.environ, env, clear=True):
        mcp_env = resolve_workflow_config(ws_dir)
        hook_env, hook_src = get_workflow_config([ws_dir])
      self.assertEqual(mcp_env["planning"]["bddMode"], "planning_only")
      self.assertEqual(hook_env["planning"]["bddMode"], "planning_only")
      self.assertIn(
          "MAKEFILE_WORKFLOW_PLANNING_BDD_MODE=planning_only",
          mcp_env["envOverrides"],
      )
      self.assertIn("MAKEFILE_WORKFLOW_PLANNING_BDD_MODE", hook_src or "")

      # Invalid env var value is safely ignored (preserves underlying file value)
      env_bad = _isolated_env(
          fake_home, {"MAKEFILE_WORKFLOW_PLANNING_BDD_MODE": "not_a_valid_mode"}
      )
      with mock.patch.dict(os.environ, env_bad, clear=True):
        mcp_bad_env = resolve_workflow_config(ws_dir)
        hook_bad_env, hook_bad_src = get_workflow_config([ws_dir])
      self.assertEqual(mcp_bad_env["planning"]["bddMode"], "adaptive")
      self.assertEqual(hook_bad_env["planning"]["bddMode"], "adaptive")
      self.assertFalse(
          any(
              item.startswith("MAKEFILE_WORKFLOW_PLANNING_BDD_MODE=")
              for item in mcp_bad_env["envOverrides"]
          )
      )
      self.assertNotIn("MAKEFILE_WORKFLOW_PLANNING_BDD_MODE", hook_bad_src or "")

      # Invalid config value falls back safely to ""
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"planning": {"bddMode": "bogus_mode"}}, fh)
      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        mcp_bad = resolve_workflow_config(ws_dir)
        hook_bad, _ = get_workflow_config([ws_dir])
      self.assertEqual(mcp_bad["planning"]["bddMode"], "")
      self.assertEqual(hook_bad["planning"]["bddMode"], "")

  def test_save_planning_bdd_mode_persists_across_scopes_and_rejects_invalid_inputs(
      self,
  ):
    """GH-270: Verifies save_planning_bdd_mode writes user-global, project-local, or both."""
    from lib.config import save_planning_bdd_mode

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        # 1. Save project-local
        res_local = save_planning_bdd_mode(
            "adaptive", "project-local", workspace_dir=ws_dir
        )
        local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
        self.assertEqual(res_local["bddMode"], "adaptive")
        self.assertEqual(res_local["updatedFiles"], [os.path.abspath(local_cfg)])
        with open(local_cfg, "r", encoding="utf-8") as fh:
          self.assertEqual(json.load(fh)["planning"]["bddMode"], "adaptive")

        # 2. Save both scopes preserving unrelated keys
        with open(local_cfg, "w", encoding="utf-8") as fh:
          json.dump(
              {"workers": {"tdd-worker": {"mode": "subagent", "model": "pro"}}},
              fh,
          )
        res_both = save_planning_bdd_mode(
            "full_gherkin", "both", workspace_dir=ws_dir, agent="claude"
        )
        claude_cfg = AgentPathRegistry(home_dir=fake_home).get_profile("claude").global_config_path
        self.assertEqual(len(res_both["updatedFiles"]), 2)
        with open(local_cfg, "r", encoding="utf-8") as fh:
          local_data = json.load(fh)
        self.assertEqual(
            local_data["workers"]["tdd-worker"],
            {"mode": "subagent", "model": "pro"},
        )
        self.assertEqual(local_data["planning"]["bddMode"], "full_gherkin")
        with open(claude_cfg, "r", encoding="utf-8") as fh:
          self.assertEqual(json.load(fh)["planning"]["bddMode"], "full_gherkin")

        # 3. Invalid mode, invalid scope, missing workspace_dir, and non-dict JSON raise ValueError
        with self.assertRaises(ValueError):
          save_planning_bdd_mode("invalid", "user-global")
        with self.assertRaises(ValueError):
          save_planning_bdd_mode("ask", "invalid-scope")
        with self.assertRaises(ValueError):
          save_planning_bdd_mode("ask", "project-local", workspace_dir=None)
        with open(local_cfg, "w", encoding="utf-8") as fh:
          json.dump(["not", "a", "json", "object"], fh)
        with self.assertRaisesRegex(ValueError, "JSON object"):
          save_planning_bdd_mode(
              "adaptive", "project-local", workspace_dir=ws_dir
          )

  def test_planning_bdd_mode_prompt_classification_and_round_trip(self):
    """GH-337: Classifies concrete auto-run BDD modes vs prompt-triggering unset/ask values."""
    from lib.config import (
        CONCRETE_PLANNING_BDD_MODES,
        VALID_PLANNING_BDD_MODES,
        save_planning_bdd_mode,
        should_prompt_planning_bdd_mode,
    )

    self.assertEqual(
        CONCRETE_PLANNING_BDD_MODES,
        ("adaptive", "full_gherkin", "planning_only"),
    )
    self.assertEqual(
        VALID_PLANNING_BDD_MODES,
        ("adaptive", "full_gherkin", "planning_only", "ask"),
    )

    for concrete_value in (
        "adaptive",
        "full_gherkin",
        "planning_only",
        " ADAPTIVE ",
        "Full_Gherkin",
        "\tplanning_only\n",
    ):
      with self.subTest(concrete_value=concrete_value):
        self.assertFalse(should_prompt_planning_bdd_mode(concrete_value))

    for prompt_value in (
        "",
        "   ",
        "ask",
        " ASK ",
        "\task\n",
        None,
        123,
        True,
        [],
        {},
        "invalid",
        "gherkin",
    ):
      with self.subTest(prompt_value=prompt_value):
        self.assertTrue(should_prompt_planning_bdd_mode(prompt_value))

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        # Default unset mode prompts
        default_cfg = resolve_workflow_config(ws_dir)
        self.assertEqual(default_cfg["planning"]["bddMode"], "")
        self.assertTrue(
            should_prompt_planning_bdd_mode(default_cfg["planning"]["bddMode"])
        )

        # Persisting "ask" round-trips and still prompts every time
        save_planning_bdd_mode("ask", "project-local", workspace_dir=ws_dir)
        ask_cfg = resolve_workflow_config(ws_dir)
        self.assertEqual(ask_cfg["planning"]["bddMode"], "ask")
        self.assertTrue(
            should_prompt_planning_bdd_mode(ask_cfg["planning"]["bddMode"])
        )

        # Concrete env override over saved "ask" runs directly without prompting
        env_concrete = _isolated_env(
            fake_home, {"MAKEFILE_WORKFLOW_PLANNING_BDD_MODE": "planning_only"}
        )
        with mock.patch.dict(os.environ, env_concrete, clear=True):
          override_cfg = resolve_workflow_config(ws_dir)
        self.assertEqual(override_cfg["planning"]["bddMode"], "planning_only")
        self.assertFalse(
            should_prompt_planning_bdd_mode(
                override_cfg["planning"]["bddMode"]
            )
        )

        # Persisting concrete modes round-trips and skips prompting
        for mode in ("adaptive", "full_gherkin", "planning_only"):
          with self.subTest(saved_mode=mode):
            save_planning_bdd_mode(mode, "project-local", workspace_dir=ws_dir)
            concrete_cfg = resolve_workflow_config(ws_dir)
            self.assertEqual(concrete_cfg["planning"]["bddMode"], mode)
            self.assertFalse(
                should_prompt_planning_bdd_mode(
                    concrete_cfg["planning"]["bddMode"]
                )
            )

        # "ask" env override over saved concrete mode prompts every time
        env_ask = _isolated_env(
            fake_home, {"MAKEFILE_WORKFLOW_PLANNING_BDD_MODE": "ask"}
        )
        with mock.patch.dict(os.environ, env_ask, clear=True):
          ask_override_cfg = resolve_workflow_config(ws_dir)
        self.assertEqual(ask_override_cfg["planning"]["bddMode"], "ask")
        self.assertTrue(
            should_prompt_planning_bdd_mode(
                ask_override_cfg["planning"]["bddMode"]
            )
        )

  def test_is_plugin_dir_expanded_agent_caches_and_symlinks(self):
    """GH-331: is_plugin_dir detects Codex/Cursor/Copilot plugin caches and symlinked targets."""
    from lib.config import is_plugin_dir

    with (
        tempfile.TemporaryDirectory() as fake_home,
        tempfile.TemporaryDirectory() as ws_dir,
    ):
      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        for rel_dir in (
            os.path.join(".codex", "plugins", "makeflow"),
            os.path.join(".cursor", "plugins", "makeflow"),
            os.path.join(".copilot", "plugins", "makeflow"),
            os.path.join(".gemini", "config", "plugins", "makeflow"),
        ):
          with self.subTest(rel_dir=rel_dir):
            plugin_dir = os.path.join(fake_home, rel_dir)
            os.makedirs(plugin_dir, exist_ok=True)
            self.assertTrue(
                is_plugin_dir(plugin_dir),
                f"Expected is_plugin_dir True for {plugin_dir}",
            )
            link_dir = os.path.join(
                ws_dir, f"symlink_{rel_dir.replace(os.sep, '_')}"
            )
            os.symlink(plugin_dir, link_dir)
            self.assertTrue(
                is_plugin_dir(link_dir),
                f"Expected is_plugin_dir True for symlink {link_dir} -> {plugin_dir}",
            )

        # Normal git-backed consumer directory stays False
        os.makedirs(os.path.join(ws_dir, ".git"), exist_ok=True)
        self.assertFalse(is_plugin_dir(ws_dir))

  def test_is_plugin_dir_custom_non_git_symlink_subdir_and_git_worktree_file(
      self,
  ):
    """GH-331 NBO-2: Detects symlinks into custom non-Git install subdirs and excludes Git worktree .git files."""
    from lib.config import is_plugin_dir

    with (
        tempfile.TemporaryDirectory() as fake_home,
        tempfile.TemporaryDirectory() as custom_root,
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as worktree_dir,
    ):
      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        # (a) Custom non-Git Makeflow install outside known cache prefixes
        custom_install = os.path.join(custom_root, "custom_makeflow_install")
        custom_subdir = os.path.join(custom_install, "skills", "makeflow")
        os.makedirs(custom_subdir, exist_ok=True)
        with open(
            os.path.join(custom_install, "plugin.json"), "w", encoding="utf-8"
        ) as fh:
          json.dump({"name": "makeflow", "version": "1.0.0"}, fh)

        # Consumer Git workspace containing a symlink into custom install subdir
        os.makedirs(os.path.join(ws_dir, ".git"), exist_ok=True)
        subdir_link = os.path.join(ws_dir, "linked_makeflow_skills")
        os.symlink(custom_subdir, subdir_link)

        self.assertTrue(
            is_plugin_dir(custom_subdir),
            "Direct subdirectory of custom non-Git Makeflow install should be True",
        )
        self.assertTrue(
            is_plugin_dir(subdir_link),
            "Symlink into subdirectory of custom non-Git Makeflow install should be True",
        )

        # (b) Git worktree checkout of Makeflow where .git is a regular file
        wt_lib_dir = os.path.join(worktree_dir, "lib")
        os.makedirs(wt_lib_dir, exist_ok=True)
        with open(
            os.path.join(worktree_dir, "plugin.json"), "w", encoding="utf-8"
        ) as fh:
          json.dump({"name": "makeflow", "version": "1.0.0"}, fh)
        with open(
            os.path.join(worktree_dir, ".git"), "w", encoding="utf-8"
        ) as fh:
          fh.write("gitdir: /tmp/fake-main-repo/.git/worktrees/gh-331\n")

        wt_link = os.path.join(ws_dir, "linked_worktree_lib")
        os.symlink(wt_lib_dir, wt_link)

        self.assertFalse(
            is_plugin_dir(worktree_dir),
            "Git worktree checkout with regular .git file must return False",
        )
        self.assertFalse(
            is_plugin_dir(wt_lib_dir),
            "Subdirectory of Git worktree checkout must return False",
        )
        self.assertFalse(
            is_plugin_dir(wt_link),
            "Symlink into Git worktree checkout must return False",
        )

  def test_is_plugin_dir_ignores_adapter_manifest_subdirs_in_git_checkouts(
      self,
  ):
    """GH-563: is_plugin_dir returns False for .claude-plugin/.codex-plugin inside Git checkouts and True for non-Git installs."""
    from lib.config import is_plugin_dir

    with (
        tempfile.TemporaryDirectory() as fake_home,
        tempfile.TemporaryDirectory() as git_repo,
        tempfile.TemporaryDirectory() as wt_repo,
        tempfile.TemporaryDirectory() as non_git_install,
        tempfile.TemporaryDirectory() as consumer_dir,
    ):
      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        os.makedirs(os.path.join(git_repo, ".git"), exist_ok=True)
        with open(
            os.path.join(wt_repo, ".git"), "w", encoding="utf-8"
        ) as fh:
          fh.write("gitdir: /fake/main/.git/worktrees/gh-563\n")

        for adapter_dir in (".claude-plugin", ".codex-plugin"):
          for repo_dir in (git_repo, wt_repo):
            subdir = os.path.join(repo_dir, adapter_dir)
            os.makedirs(subdir, exist_ok=True)
            with open(
                os.path.join(subdir, "plugin.json"), "w", encoding="utf-8"
            ) as fh:
              json.dump({"name": "makeflow", "version": "1.0.0"}, fh)
            self.assertFalse(
                is_plugin_dir(subdir),
                f"Git checkout adapter dir {subdir} must return False",
            )

          install_subdir = os.path.join(non_git_install, adapter_dir)
          os.makedirs(install_subdir, exist_ok=True)
          with open(
              os.path.join(install_subdir, "plugin.json"),
              "w",
              encoding="utf-8",
          ) as fh:
            json.dump({"name": "makeflow", "version": "1.0.0"}, fh)
          self.assertTrue(
              is_plugin_dir(install_subdir),
              f"Non-Git Makeflow adapter dir {install_subdir} must return True",
          )

          consumer_subdir = os.path.join(consumer_dir, adapter_dir)
          os.makedirs(consumer_subdir, exist_ok=True)
          with open(
              os.path.join(consumer_subdir, "plugin.json"),
              "w",
              encoding="utf-8",
          ) as fh:
            json.dump({"name": "other-plugin", "version": "1.0.0"}, fh)
          self.assertFalse(
              is_plugin_dir(consumer_subdir),
              f"Foreign adapter dir {consumer_subdir} must return False",
          )


class TestPathContextBoundary(unittest.TestCase):
  """Behavioral tests for PathContext value object and resolve_path_context validator (GH-319)."""

  def test_path_context_defaults_immutability_hashability_and_zero_io(self):
    """Verifies PathContext is frozen, hashable, defaults to None, and performs zero construction I/O."""
    default_ctx = PathContext()
    self.assertIsNone(default_ctx.workspace_dir)
    self.assertIsNone(default_ctx.agent)
    self.assertIsNone(default_ctx.home_dir)
    self.assertIsNone(default_ctx.plugin_root)

    with mock.patch("os.path.expanduser", side_effect=AssertionError("unexpected I/O")), mock.patch(
        "os.path.abspath", side_effect=AssertionError("unexpected I/O")
    ):
      ctx = PathContext(
          workspace_dir="~/ws",
          agent="claude",
          home_dir="~/home",
          plugin_root="~/plugin",
      )

    self.assertEqual(ctx.workspace_dir, "~/ws")
    self.assertEqual(ctx.agent, "claude")
    self.assertEqual(ctx.home_dir, "~/home")
    self.assertEqual(ctx.plugin_root, "~/plugin")

    with self.assertRaises(AttributeError):
      ctx.agent = "gemini"  # type: ignore[misc]

    duplicate = PathContext(
        workspace_dir="~/ws",
        agent="claude",
        home_dir="~/home",
        plugin_root="~/plugin",
    )
    self.assertEqual(ctx, duplicate)
    self.assertEqual(hash(ctx), hash(duplicate))
    self.assertEqual({ctx: "ok"}[duplicate], "ok")

  def test_resolve_path_context_builds_from_legacy_kwargs_and_package_root(self):
    """Verifies resolve_path_context normalizes legacy kwargs, package_root alias, and empty workspace sentinel."""
    empty_ctx = resolve_path_context()
    self.assertEqual(empty_ctx, PathContext())

    from_legacy = resolve_path_context(
        workspace_dir="/repo",
        agent="codex",
        home_dir="/home/dev",
        plugin_root="/plugin",
    )
    self.assertEqual(
        from_legacy,
        PathContext(
            workspace_dir="/repo",
            agent="codex",
            home_dir="/home/dev",
            plugin_root="/plugin",
        ),
    )

    from_pkg = resolve_path_context(
        workspace_dir="",
        home_dir="/home/dev",
        package_root="/pkg_root",
    )
    self.assertEqual(from_pkg.workspace_dir, "")
    self.assertEqual(from_pkg.home_dir, "/home/dev")
    self.assertEqual(from_pkg.plugin_root, "/pkg_root")

    existing = PathContext(workspace_dir="", agent="claude")
    self.assertIs(resolve_path_context(existing), existing)

  def test_resolve_path_context_rejects_invalid_type_and_conflicting_arguments(self):
    """Verifies resolve_path_context raises TypeError on non-PathContext and ValueError on mixed args."""
    with self.assertRaises(TypeError):
      resolve_path_context(context={"workspace_dir": "/repo"})  # type: ignore[arg-type]

    with self.assertRaises(TypeError):
      resolve_path_context(context="/repo")  # type: ignore[arg-type]

    ctx = PathContext(home_dir="/home/dev")
    for kwargs, expected_name in (
        ({"workspace_dir": "/repo"}, "workspace_dir"),
        ({"workspace_dir": ""}, "workspace_dir"),
        ({"agent": "claude"}, "agent"),
        ({"home_dir": "/other"}, "home_dir"),
        ({"plugin_root": "/plugin"}, "plugin_root"),
        ({"package_root": "/pkg"}, "package_root"),
    ):
      with self.subTest(kwargs=kwargs):
        with self.assertRaises(ValueError) as exc_info:
          resolve_path_context(ctx, **kwargs)
        self.assertIn(expected_name, str(exc_info.exception))

    with self.assertRaises(ValueError) as pkg_conflict:
      resolve_path_context(plugin_root="/plugin", package_root="/pkg")
    self.assertIn("plugin_root", str(pkg_conflict.exception))
    self.assertIn("package_root", str(pkg_conflict.exception))

  def test_config_reexports_canonical_path_context_and_keeps_load_default_config_pure(self):
    """Verifies lib.config re-exports PathContext canonically and load_default_config stays free of context."""
    self.assertIs(config_mod.PathContext, PathContext)

    for fn in (
        expand_scar_database_path,
        insert_scar_databases_before_bundled,
        resolve_workflow_config,
    ):
      with self.subTest(fn=fn.__name__):
        sig = inspect.signature(fn)
        self.assertIn("context", sig.parameters)
        self.assertEqual(
            sig.parameters["context"].kind, inspect.Parameter.KEYWORD_ONLY
        )
        self.assertIsNone(sig.parameters["context"].default)

    default_sig = inspect.signature(load_default_config)
    self.assertEqual(list(default_sig.parameters.keys()), ["plugin_root"])
    for forbidden in ("home_dir", "agent", "context"):
      self.assertNotIn(forbidden, default_sig.parameters)

  def test_config_helpers_accept_path_context_with_parity_and_validation(self):
    """Verifies expand_scar_database_path, insert_scar_databases_before_bundled, and resolve_workflow_config."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      ctx = PathContext(
          workspace_dir=fs["workspace"],
          agent="claude",
          home_dir=fs["home"],
          plugin_root=fs["plugin_root"],
      )
      expected_agent_db = os.path.join(
          fs["home"], ".claude", "plugin_data", "makeflow", "scars_registry.db"
      )
      expected_bundled_db = os.path.join(
          fs["plugin_root"], "skills", "makeflow", "data", "scars_registry.db"
      )
      expected_proj_db = os.path.join(
          fs["workspace"], ".workflow", "scars", "scars_registry.db"
      )

      # 1. expand_scar_database_path parity
      self.assertEqual(
          expand_scar_database_path("{agent_data}/scars_registry.db", context=ctx),
          expected_agent_db,
      )
      self.assertEqual(
          expand_scar_database_path(".workflow/scars/scars_registry.db", context=ctx),
          expected_proj_db,
      )
      self.assertEqual(
          expand_scar_database_path(
              "{plugin_root}/skills/makeflow/data/scars_registry.db", context=ctx
          ),
          expected_bundled_db,
      )

      # 2. insert_scar_databases_before_bundled parity
      extra_db = os.path.join(fs["shared"], "team_extra.db")
      inserted = insert_scar_databases_before_bundled(
          [expected_proj_db, expected_bundled_db],
          [extra_db],
          context=ctx,
      )
      self.assertEqual(inserted, [expected_proj_db, extra_db, expected_bundled_db])

      # 3. resolve_workflow_config parity, positional compatibility, and "" CWD isolation
      local_cfg_path = os.path.join(fs["workspace"], ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg_path), exist_ok=True)
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "workers": {"tdd-worker": {"mode": "subagent", "model": "pro"}},
                "ci": {"quiescenceSeconds": 42},
            },
            fh,
        )

      with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
        via_ctx = resolve_workflow_config(context=ctx)
        via_positional = resolve_workflow_config(
            fs["workspace"], "claude", fs["home"], fs["plugin_root"]
        )
        self.assertEqual(
            via_ctx["workers"]["tdd-worker"],
            {"mode": "subagent", "model": "pro"},
        )
        self.assertEqual(via_ctx["ci"]["quiescenceSeconds"], 42)
        self.assertEqual(via_ctx["configSource"], local_cfg_path)
        self.assertEqual(via_ctx, via_positional)

        prev_cwd = os.getcwd()
        try:
          os.chdir(fs["workspace"])
          isolated_ctx = PathContext(
              workspace_dir="",
              agent="claude",
              home_dir=fs["home"],
              plugin_root=fs["plugin_root"],
          )
          isolated_cfg = resolve_workflow_config(context=isolated_ctx)
        finally:
          os.chdir(prev_cwd)

      self.assertEqual(isolated_cfg["configSource"], "defaults")
      self.assertEqual(
          isolated_cfg["workers"]["tdd-worker"], {"mode": "supervisor"}
      )

      # 4. Validation errors (TypeError and ValueError) across all three config functions
      with self.assertRaises(TypeError):
        expand_scar_database_path("x.db", context="not-a-context")  # type: ignore[arg-type]
      with self.assertRaises(ValueError):
        expand_scar_database_path("x.db", home_dir=fs["home"], context=ctx)

      with self.assertRaises(TypeError):
        insert_scar_databases_before_bundled([], [], context={})  # type: ignore[arg-type]
      with self.assertRaises(ValueError):
        insert_scar_databases_before_bundled(
            [], [extra_db], plugin_root=fs["plugin_root"], context=ctx
        )

      with self.assertRaises(TypeError):
        resolve_workflow_config(context=123)  # type: ignore[arg-type]
      with self.assertRaises(ValueError):
        resolve_workflow_config(fs["workspace"], context=ctx)

  def test_scar_locations_reexports_path_context_and_supports_context_and_cwd_isolation(self):
    """Verifies resolve_scar_locations and get_configured_scar_databases accept PathContext and isolate CWD."""
    self.assertIs(scar_locations_mod.PathContext, PathContext)

    for fn in (resolve_scar_locations, get_configured_scar_databases):
      with self.subTest(fn=fn.__name__):
        sig = inspect.signature(fn)
        self.assertIn("context", sig.parameters)
        self.assertEqual(
            sig.parameters["context"].kind, inspect.Parameter.KEYWORD_ONLY
        )
        self.assertIsNone(sig.parameters["context"].default)

    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      ambient_custom_db = os.path.join(fs["shared"], "ambient_ctx_custom.db")
      local_cfg_path = os.path.join(fs["workspace"], ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg_path), exist_ok=True)
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "scars": {
                    "databases": [
                        ".workflow/scars/scars_registry.db",
                        ambient_custom_db,
                        "{agent_data}/scars_registry.db",
                        "{plugin_root}/skills/makeflow/data/scars_registry.db",
                    ]
                }
            },
            fh,
        )

      explicit_ctx = PathContext(
          workspace_dir=fs["workspace"],
          agent="claude",
          home_dir=fs["home"],
          plugin_root=fs["plugin_root"],
      )
      isolated_ctx = PathContext(
          workspace_dir=None,
          agent="claude",
          home_dir=fs["home"],
          plugin_root=fs["plugin_root"],
      )
      expected_proj_db = os.path.join(
          fs["workspace"], ".workflow", "scars", "scars_registry.db"
      )
      expected_user_db = os.path.join(
          fs["home"], ".claude", "plugin_data", "makeflow", "scars_registry.db"
      )
      expected_bundled_db = os.path.join(
          fs["plugin_root"], "skills", "makeflow", "data", "scars_registry.db"
      )

      prev_cwd = os.getcwd()
      try:
        os.chdir(fs["workspace"])
        with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
          loc_explicit = resolve_scar_locations(context=explicit_ctx)
          dbs_explicit = get_configured_scar_databases(context=explicit_ctx)
          loc_isolated = resolve_scar_locations(context=isolated_ctx)
          dbs_isolated = get_configured_scar_databases(context=isolated_ctx)
      finally:
        os.chdir(prev_cwd)

      self.assertEqual(loc_explicit.project_db, expected_proj_db)
      self.assertEqual(loc_explicit.user_db, expected_user_db)
      self.assertEqual(loc_explicit.bundled_db, expected_bundled_db)
      self.assertEqual(
          list(loc_explicit.databases),
          [expected_proj_db, ambient_custom_db, expected_user_db, expected_bundled_db],
      )
      self.assertEqual(dbs_explicit, list(loc_explicit.databases))

      self.assertIsNone(loc_isolated.project_db)
      self.assertNotIn(ambient_custom_db, loc_isolated.databases)
      self.assertEqual(
          list(loc_isolated.databases),
          [expected_user_db, expected_bundled_db],
      )
      self.assertEqual(dbs_isolated, [expected_user_db, expected_bundled_db])

      with self.assertRaises(TypeError):
        resolve_scar_locations(context="bad")  # type: ignore[arg-type]
      with self.assertRaises(ValueError):
        resolve_scar_locations(agent="claude", context=explicit_ctx)
      with self.assertRaises(TypeError):
        get_configured_scar_databases(context="bad")  # type: ignore[arg-type]
      with self.assertRaises(ValueError):
        get_configured_scar_databases(home_dir=fs["home"], context=explicit_ctx)

  def test_workers_schema_defaults_normalization_and_env_overrides(self):
    """GH-355: Verifies six-role workers schema, partial merge, invalid fallback, and env overrides."""
    from lib.config import (
        DEFAULT_WORKFLOW_CONFIG,
        VALID_WORKER_MODES,
        WORKER_MODE_ENV_MAPPINGS,
        _normalize_workers_config,
        load_default_config,
    )

    self.assertEqual(VALID_WORKER_MODES, ("supervisor", "subagent"))
    self.assertNotIn("models", DEFAULT_WORKFLOW_CONFIG)
    expected_defaults = {
        "adversarial-critic": {"mode": "subagent", "model": "inherit"},
        "archaeology-worker": {"mode": "supervisor"},
        "tdd-worker": {"mode": "supervisor"},
        "triage-worker": {"mode": "supervisor"},
    }
    self.assertEqual(DEFAULT_WORKFLOW_CONFIG["workers"], expected_defaults)
    self.assertNotIn("MAKEFILE_WORKFLOW_SCAR_IMPORTER_MODE", WORKER_MODE_ENV_MAPPINGS)
    self.assertNotIn("MAKEFILE_WORKFLOW_SOCRATIC_PROBE_MODE", WORKER_MODE_ENV_MAPPINGS)
    self.assertIn("MAKEFILE_WORKFLOW_TRIAGE_MODE", WORKER_MODE_ENV_MAPPINGS)

    # Canonical defaults from disk and resolve_workflow_config
    with tempfile.TemporaryDirectory() as tmp_root:
      fs = _build_mock_fs_root(tmp_root)
      with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
        disk_defaults = load_default_config(plugin_root=REPO_ROOT)
        self.assertEqual(disk_defaults["workers"], expected_defaults)
        self.assertNotIn("models", disk_defaults)

        resolved_defaults = resolve_workflow_config(
            fs["workspace"], home_dir=fs["home"], plugin_root=REPO_ROOT
        )
        self.assertEqual(resolved_defaults["workers"], expected_defaults)
        self.assertNotIn("models", resolved_defaults)
        self.assertNotIn("agyModelTiers", resolved_defaults)

      # Malformed workers config falls back deterministically without mutating defaults
      before_snapshot = copy.deepcopy(DEFAULT_WORKFLOW_CONFIG["workers"])
      self.assertEqual(_normalize_workers_config("not-a-dict"), expected_defaults)
      self.assertEqual(_normalize_workers_config(None), expected_defaults)
      malformed = _normalize_workers_config({
          "adversarial-critic": {"mode": "bogus", "model": "   "},
          "tdd-worker": {"mode": "invalid_mode", "model": ""},
          "archaeology-worker": "not-a-dict",
          "triage-worker": {"mode": "SUBAGENT", "model": " Gemini Hydrogen (High) "},
      })
      self.assertEqual(
          malformed["adversarial-critic"],
          {"mode": "subagent", "model": "inherit"},
      )
      self.assertEqual(
          malformed["tdd-worker"],
          {"mode": "supervisor", "model": "inherit"},
      )
      self.assertEqual(malformed["archaeology-worker"], {"mode": "supervisor"})
      self.assertEqual(
          malformed["triage-worker"],
          {"mode": "subagent", "model": "Gemini Hydrogen (High)"},
      )
      self.assertEqual(DEFAULT_WORKFLOW_CONFIG["workers"], before_snapshot)

      # Partial workspace override preserves unspecified roles and passes models verbatim without agyModelTiers
      local_cfg_path = os.path.join(fs["workspace"], ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg_path), exist_ok=True)
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "workers": {
                    "tdd-worker": {
                        "mode": "subagent",
                        "model": "Gemini Hydrogen (High)",
                    },
                    "archaeology-worker": {
                        "mode": "subagent",
                        "model": "Gemini Neon (Low)",
                    },
                    "triage-worker": {
                        "mode": "subagent",
                        "model": "Gemini Carbon (Medium)",
                    },
                }
            },
            fh,
        )
      with mock.patch.dict(os.environ, _isolated_env(fs["home"]), clear=True):
        merged_mcp = resolve_workflow_config(
            fs["workspace"], home_dir=fs["home"], plugin_root=REPO_ROOT
        )
        merged_hook, _ = get_workflow_config(
            [fs["workspace"]], home_dir=fs["home"], plugin_root=REPO_ROOT
        )
      for cfg in (merged_mcp, merged_hook):
        self.assertEqual(
            cfg["workers"]["tdd-worker"],
            {"mode": "subagent", "model": "Gemini Hydrogen (High)"},
        )
        self.assertEqual(
            cfg["workers"]["adversarial-critic"],
            {"mode": "subagent", "model": "inherit"},
        )
        self.assertEqual(
            cfg["workers"]["archaeology-worker"],
            {"mode": "subagent", "model": "Gemini Neon (Low)"},
        )
        self.assertEqual(
            cfg["workers"]["triage-worker"],
            {"mode": "subagent", "model": "Gemini Carbon (Medium)"},
        )
        self.assertNotIn("agyModelTiers", cfg)

      # Legacy removed internal scar roles in user configs are ignored cleanly
      legacy_cfg = _normalize_workers_config({
          "synthetic-scar-importer": {"mode": "subagent", "model": "Gemini Neon (Low)"},
          "socratic-probe-writer": {"mode": "subagent", "model": "Gemini Hydrogen (High)"},
          "tdd-worker": {"mode": "subagent", "model": "Orchestrator (Neon)"},
      })
      self.assertNotIn("synthetic-scar-importer", legacy_cfg)
      self.assertNotIn("socratic-probe-writer", legacy_cfg)
      self.assertEqual(
          legacy_cfg["tdd-worker"],
          {"mode": "subagent", "model": "Orchestrator (Neon)"},
      )

      # Environment variable overrides for *_MODE and *_MODEL pass verbatim
      env_with_overrides = _isolated_env(
          fs["home"],
          {
              "MAKEFILE_WORKFLOW_CRITIC_MODE": "supervisor",
              "MAKEFILE_WORKFLOW_CRITIC_MODEL": "Gemini Hydrogen (High)",
              "MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODE": "subagent",
              "MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODEL": "Orchestrator (Neon)",
              "MAKEFILE_WORKFLOW_TRIAGE_MODE": "invalid_ignored",
          },
      )
      with mock.patch.dict(os.environ, env_with_overrides, clear=True):
        env_mcp = resolve_workflow_config(
            fs["workspace"], home_dir=fs["home"], plugin_root=REPO_ROOT
        )
        env_hook, env_src = get_workflow_config(
            [fs["workspace"]], home_dir=fs["home"], plugin_root=REPO_ROOT
        )
      for cfg in (env_mcp, env_hook):
        self.assertEqual(
            cfg["workers"]["adversarial-critic"],
            {"mode": "supervisor", "model": "Gemini Hydrogen (High)"},
        )
        self.assertEqual(
            cfg["workers"]["archaeology-worker"],
            {"mode": "subagent", "model": "Orchestrator (Neon)"},
        )
        self.assertEqual(
            cfg["workers"]["triage-worker"],
            {"mode": "subagent", "model": "Gemini Carbon (Medium)"},
        )
        self.assertNotIn("agyModelTiers", cfg)
      self.assertIn("MAKEFILE_WORKFLOW_CRITIC_MODE=supervisor", env_mcp["envOverrides"])
      self.assertIn(
          "MAKEFILE_WORKFLOW_CRITIC_MODEL=Gemini Hydrogen (High)",
          env_mcp["envOverrides"],
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODE=subagent", env_mcp["envOverrides"]
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODEL=Orchestrator (Neon)",
          env_mcp["envOverrides"],
      )
      self.assertFalse(
          any(item.startswith("MAKEFILE_WORKFLOW_TRIAGE_MODE=") for item in env_mcp["envOverrides"])
      )
      self.assertIn("MAKEFILE_WORKFLOW_CRITIC_MODE", env_src)
      self.assertIn("MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODEL", env_src)

  def test_release_prompt_on_finish_default_cascade_env_override_and_invalid_fallback(
      self,
  ):
    """GH-402: Verifies release.promptOnFinish defaults, cascade, env override, and invalid fallback."""
    from lib.config import RELEASE_PROMPT_ON_FINISH_ENV_VAR

    self.assertEqual(
        RELEASE_PROMPT_ON_FINISH_ENV_VAR,
        "MAKEFILE_WORKFLOW_RELEASE_PROMPT_ON_FINISH",
    )
    self.assertEqual(
        DEFAULT_WORKFLOW_CONFIG["release"], {"promptOnFinish": True}
    )
    self.assertEqual(
        load_default_config()["release"], {"promptOnFinish": True}
    )

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      release_values = {
          k: v
          for k, v in data["release"].items()
          if not k.startswith("$comment")
      }
      self.assertEqual(
          release_values,
          {"promptOnFinish": True},
          msg=f"Missing release.promptOnFinish in {rel_path}",
      )

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      registry = AgentPathRegistry(home_dir=fake_home)
      global_cfg = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_cfg), exist_ok=True)
      with open(global_cfg, "w", encoding="utf-8") as fh:
        json.dump({"release": {"promptOnFinish": False}}, fh)

      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        mcp_cfg = resolve_workflow_config(ws_dir)
        hook_cfg, _ = get_workflow_config([ws_dir])
      self.assertIs(mcp_cfg["release"]["promptOnFinish"], False)
      self.assertIs(hook_cfg["release"]["promptOnFinish"], False)

      # Project-local overrides user-global
      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"release": {"promptOnFinish": True}}, fh)

      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        mcp_local = resolve_workflow_config(ws_dir)
        hook_local, _ = get_workflow_config([ws_dir])
      self.assertIs(mcp_local["release"]["promptOnFinish"], True)
      self.assertIs(hook_local["release"]["promptOnFinish"], True)

      # Env override takes highest precedence
      env = _isolated_env(
          fake_home, {"MAKEFILE_WORKFLOW_RELEASE_PROMPT_ON_FINISH": "false"}
      )
      with mock.patch.dict(os.environ, env, clear=True):
        mcp_env = resolve_workflow_config(ws_dir)
        hook_env, hook_src = get_workflow_config([ws_dir])
      self.assertIs(mcp_env["release"]["promptOnFinish"], False)
      self.assertIs(hook_env["release"]["promptOnFinish"], False)
      self.assertIn(
          "MAKEFILE_WORKFLOW_RELEASE_PROMPT_ON_FINISH=False",
          mcp_env["envOverrides"],
      )
      self.assertIn("MAKEFILE_WORKFLOW_RELEASE_PROMPT_ON_FINISH", hook_src or "")

      # Invalid non-boolean config falls back safely to True
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"release": {"promptOnFinish": "nope"}}, fh)
      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        mcp_bad = resolve_workflow_config(ws_dir)
        hook_bad, _ = get_workflow_config([ws_dir])
      self.assertIs(mcp_bad["release"]["promptOnFinish"], True)
      self.assertIs(hook_bad["release"]["promptOnFinish"], True)

  def test_review_nbo_display_format_default_cascade_env_override_and_invalid_fallback(
      self,
  ):
    """GH-403: Verifies review.nboDisplayFormat defaults, cascade, env override, and invalid fallback."""
    from lib.config import (
        REVIEW_NBO_DISPLAY_FORMAT_ENV_VAR,
        VALID_REVIEW_NBO_DISPLAY_FORMATS,
        WorkflowConfigLoader,
        _normalize_review_config,
    )

    self.assertEqual(
        REVIEW_NBO_DISPLAY_FORMAT_ENV_VAR,
        "MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT",
    )
    self.assertEqual(VALID_REVIEW_NBO_DISPLAY_FORMATS, ("list", "table"))
    self.assertEqual(
        DEFAULT_WORKFLOW_CONFIG["review"]["nboDisplayFormat"], "list"
    )
    self.assertEqual(
        load_default_config()["review"]["nboDisplayFormat"], "list"
    )

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      self.assertEqual(
          data["review"]["nboDisplayFormat"],
          "list",
          msg=f"Missing review.nboDisplayFormat in {rel_path}",
      )

    for invalid_val in ("grid", "", "   ", None, True, 123, ["table"]):
      with self.subTest(invalid_val=invalid_val):
        norm = _normalize_review_config({"nboDisplayFormat": invalid_val})
        self.assertEqual(norm["nboDisplayFormat"], "list")

    self.assertEqual(
        _normalize_review_config({"nboDisplayFormat": " TABLE "})[
            "nboDisplayFormat"
        ],
        "table",
    )

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      registry = AgentPathRegistry(home_dir=fake_home)
      global_cfg = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_cfg), exist_ok=True)
      with open(global_cfg, "w", encoding="utf-8") as fh:
        json.dump({"review": {"nboDisplayFormat": "table"}}, fh)

      ctx = PathContext(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      mcp_global = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      self.assertEqual(mcp_global["review"]["nboDisplayFormat"], "table")

      # Project-local overrides user-global (case-insensitive with trimming)
      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"review": {"nboDisplayFormat": " LIST "}}, fh)

      mcp_local = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      self.assertEqual(mcp_local["review"]["nboDisplayFormat"], "list")

      # Env override takes highest precedence and records envOverrides
      env_table = _isolated_env(
          fake_home, {"MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT": " TABLE "}
      )
      mcp_env = WorkflowConfigLoader(
          context=ctx, env=env_table
      ).resolve_workflow_config()
      self.assertEqual(mcp_env["review"]["nboDisplayFormat"], "table")
      self.assertIn(
          "MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT=table",
          mcp_env["envOverrides"],
      )

      # Invalid env value is safely ignored (preserves underlying file setting)
      env_bad = _isolated_env(
          fake_home, {"MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT": "cards"}
      )
      mcp_bad_env = WorkflowConfigLoader(
          context=ctx, env=env_bad
      ).resolve_workflow_config()
      self.assertEqual(mcp_bad_env["review"]["nboDisplayFormat"], "list")
      self.assertFalse(
          any(
              item.startswith("MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT=")
              for item in mcp_bad_env["envOverrides"]
          )
      )

      # Invalid file value falls back safely to "list"
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"review": {"nboDisplayFormat": "grid"}}, fh)
      mcp_bad_file = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      self.assertEqual(mcp_bad_file["review"]["nboDisplayFormat"], "list")

  def test_scars_query_limit_default_cascade_env_override_and_invalid_fallback(
      self,
  ):
    """GH-417 / GH-522: Verifies scars.queryLimit defaults to None (unlimited), cascades, honors env overrides, and falls back safely."""
    from lib.config import (
        DEFAULT_SCAR_QUERY_LIMIT,
        SCARS_QUERY_LIMIT_ENV_VAR,
        WorkflowConfigLoader,
        _normalize_scars_config,
    )

    self.assertIsNone(DEFAULT_SCAR_QUERY_LIMIT)
    self.assertEqual(
        SCARS_QUERY_LIMIT_ENV_VAR,
        "MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT",
    )
    self.assertIsNone(DEFAULT_WORKFLOW_CONFIG["scars"]["queryLimit"])
    self.assertIsNone(load_default_config()["scars"]["queryLimit"])

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      self.assertIn(
          "queryLimit",
          data["scars"],
          msg=f"Missing scars.queryLimit in {rel_path}",
      )
      self.assertIsNone(
          data["scars"]["queryLimit"],
          msg=f"Expected null scars.queryLimit default in {rel_path}",
      )

    for unlimited_val in (
        None,
        0,
        "0",
        " 0 ",
        "none",
        "null",
        "unlimited",
        " UNLIMITED ",
    ):
      with self.subTest(unlimited_val=unlimited_val):
        norm = _normalize_scars_config({"queryLimit": unlimited_val})
        self.assertIsNone(norm["queryLimit"])

    for invalid_val in (-4, True, False, "", "   ", "abc", ["10"], 3.5):
      with self.subTest(invalid_val=invalid_val):
        norm = _normalize_scars_config({"queryLimit": invalid_val})
        self.assertIsNone(norm["queryLimit"])

    self.assertEqual(
        _normalize_scars_config({"queryLimit": " 12 "})["queryLimit"], 12
    )
    self.assertEqual(
        _normalize_scars_config({"queryLimit": 1})["queryLimit"], 1
    )

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      registry = AgentPathRegistry(home_dir=fake_home)
      global_cfg = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_cfg), exist_ok=True)
      with open(global_cfg, "w", encoding="utf-8") as fh:
        json.dump({"scars": {"queryLimit": 15}}, fh)

      ctx = PathContext(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      mcp_global = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_global, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_global["scars"]["queryLimit"], 15)
      self.assertEqual(hook_global["scars"]["queryLimit"], 15)

      # Project-local null or 0 overrides positive user-global cap to unlimited
      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      for local_unlimited in (None, 0):
        with self.subTest(local_unlimited=local_unlimited):
          with open(local_cfg, "w", encoding="utf-8") as fh:
            json.dump({"scars": {"queryLimit": local_unlimited}}, fh)
          mcp_unlim = WorkflowConfigLoader(
              context=ctx, env=_isolated_env(fake_home)
          ).resolve_workflow_config()
          hook_unlim, _ = WorkflowConfigLoader(
              context=ctx, env=_isolated_env(fake_home)
          ).get_workflow_config([ws_dir])
          self.assertIsNone(mcp_unlim["scars"]["queryLimit"])
          self.assertIsNone(hook_unlim["scars"]["queryLimit"])

      # Project-local positive int overrides user-global
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"scars": {"queryLimit": 8}}, fh)

      mcp_local = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_local, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_local["scars"]["queryLimit"], 8)
      self.assertEqual(hook_local["scars"]["queryLimit"], 8)

      # Env override takes highest precedence and records envOverrides
      env_valid = _isolated_env(
          fake_home, {"MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT": " 11 "}
      )
      mcp_env = WorkflowConfigLoader(
          context=ctx, env=env_valid
      ).resolve_workflow_config()
      hook_env, hook_src = WorkflowConfigLoader(
          context=ctx, env=env_valid
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_env["scars"]["queryLimit"], 11)
      self.assertEqual(hook_env["scars"]["queryLimit"], 11)
      self.assertIn(
          "MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT=11",
          mcp_env["envOverrides"],
      )
      self.assertIn("MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT", hook_src or "")

      # Env unlimited values override positive file cap to None
      for env_unlimited in ("0", " 0 ", "none", "null", "unlimited", "UNLIMITED"):
        with self.subTest(env_unlimited=env_unlimited):
          env_u = _isolated_env(
              fake_home, {"MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT": env_unlimited}
          )
          mcp_env_u = WorkflowConfigLoader(
              context=ctx, env=env_u
          ).resolve_workflow_config()
          hook_env_u, hook_src_u = WorkflowConfigLoader(
              context=ctx, env=env_u
          ).get_workflow_config([ws_dir])
          self.assertIsNone(mcp_env_u["scars"]["queryLimit"])
          self.assertIsNone(hook_env_u["scars"]["queryLimit"])
          self.assertIn(
              "MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT=unlimited",
              mcp_env_u["envOverrides"],
          )
          self.assertIn("MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT", hook_src_u or "")

      # Invalid env value is safely ignored (preserves underlying file setting)
      for bad_env in ("-3", "abc", ""):
        with self.subTest(bad_env=bad_env):
          env_bad = _isolated_env(
              fake_home, {"MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT": bad_env}
          )
          mcp_bad_env = WorkflowConfigLoader(
              context=ctx, env=env_bad
          ).resolve_workflow_config()
          self.assertEqual(mcp_bad_env["scars"]["queryLimit"], 8)
          self.assertFalse(
              any(
                  item.startswith("MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT=")
                  for item in mcp_bad_env["envOverrides"]
              )
          )

      # Invalid file value falls back safely to None (unlimited)
      for bad_file_val in (-5, "abc", True):
        with self.subTest(bad_file_val=bad_file_val):
          with open(local_cfg, "w", encoding="utf-8") as fh:
            json.dump({"scars": {"queryLimit": bad_file_val}}, fh)
          mcp_bad_file = WorkflowConfigLoader(
              context=ctx, env=_isolated_env(fake_home)
          ).resolve_workflow_config()
          self.assertIsNone(mcp_bad_file["scars"]["queryLimit"])

  def test_scars_include_dormant_default_cascade_env_override_and_invalid_fallback(
      self,
  ):
    """GH-527: Verifies scars.includeDormant defaults to True, cascades, honors env override, and falls back on invalid values."""
    from lib.config import (
        DEFAULT_SCAR_INCLUDE_DORMANT,
        SCARS_INCLUDE_DORMANT_ENV_VAR,
        WorkflowConfigLoader,
        _normalize_scars_config,
    )

    self.assertIs(DEFAULT_SCAR_INCLUDE_DORMANT, True)
    self.assertEqual(
        SCARS_INCLUDE_DORMANT_ENV_VAR,
        "MAKEFILE_WORKFLOW_SCARS_INCLUDE_DORMANT",
    )
    self.assertIs(DEFAULT_WORKFLOW_CONFIG["scars"]["includeDormant"], True)
    self.assertIs(load_default_config()["scars"]["includeDormant"], True)

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      self.assertIs(
          data["scars"]["includeDormant"],
          True,
          msg=f"Missing or non-true scars.includeDormant in {rel_path}",
      )

    self.assertIs(_normalize_scars_config({})["includeDormant"], True)
    self.assertIs(
        _normalize_scars_config({"includeDormant": False})["includeDormant"],
        False,
    )
    self.assertIs(
        _normalize_scars_config({"includeDormant": True})["includeDormant"],
        True,
    )
    for invalid_val in (0, 1, None, "", "false", "true", ["false"], {}):
      with self.subTest(invalid_val=invalid_val):
        norm = _normalize_scars_config({"includeDormant": invalid_val})
        self.assertIs(norm["includeDormant"], True)

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      registry = AgentPathRegistry(home_dir=fake_home)
      global_cfg = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_cfg), exist_ok=True)
      with open(global_cfg, "w", encoding="utf-8") as fh:
        json.dump({"scars": {"includeDormant": False}}, fh)

      ctx = PathContext(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      mcp_global = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_global, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertIs(mcp_global["scars"]["includeDormant"], False)
      self.assertIs(hook_global["scars"]["includeDormant"], False)

      # Project-local overrides user-global
      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"scars": {"includeDormant": True}}, fh)

      mcp_local = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_local, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertIs(mcp_local["scars"]["includeDormant"], True)
      self.assertIs(hook_local["scars"]["includeDormant"], True)

      # Env override takes highest precedence and records envOverrides
      for raw_false in ("false", "0", "no", " FALSE "):
        with self.subTest(raw_false=raw_false):
          env_false = _isolated_env(
              fake_home, {SCARS_INCLUDE_DORMANT_ENV_VAR: raw_false}
          )
          mcp_env = WorkflowConfigLoader(
              context=ctx, env=env_false
          ).resolve_workflow_config()
          hook_env, hook_src = WorkflowConfigLoader(
              context=ctx, env=env_false
          ).get_workflow_config([ws_dir])
          self.assertIs(mcp_env["scars"]["includeDormant"], False)
          self.assertIs(hook_env["scars"]["includeDormant"], False)
          self.assertIn(
              f"{SCARS_INCLUDE_DORMANT_ENV_VAR}=False",
              mcp_env["envOverrides"],
          )
          self.assertIn(SCARS_INCLUDE_DORMANT_ENV_VAR, hook_src or "")

      # Env override true beats project-local false
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"scars": {"includeDormant": False}}, fh)
      for raw_true in ("true", "1", "yes"):
        with self.subTest(raw_true=raw_true):
          env_true = _isolated_env(
              fake_home, {SCARS_INCLUDE_DORMANT_ENV_VAR: raw_true}
          )
          mcp_env_t = WorkflowConfigLoader(
              context=ctx, env=env_true
          ).resolve_workflow_config()
          hook_env_t, _ = WorkflowConfigLoader(
              context=ctx, env=env_true
          ).get_workflow_config([ws_dir])
          self.assertIs(mcp_env_t["scars"]["includeDormant"], True)
          self.assertIs(hook_env_t["scars"]["includeDormant"], True)
          self.assertIn(
              f"{SCARS_INCLUDE_DORMANT_ENV_VAR}=True",
              mcp_env_t["envOverrides"],
          )

      # Invalid env value is safely ignored (preserves underlying file setting False)
      for bad_env in ("maybe", "", "2"):
        with self.subTest(bad_env=bad_env):
          env_bad = _isolated_env(
              fake_home, {SCARS_INCLUDE_DORMANT_ENV_VAR: bad_env}
          )
          mcp_bad_env = WorkflowConfigLoader(
              context=ctx, env=env_bad
          ).resolve_workflow_config()
          self.assertIs(mcp_bad_env["scars"]["includeDormant"], False)
          self.assertFalse(
              any(
                  item.startswith(f"{SCARS_INCLUDE_DORMANT_ENV_VAR}=")
                  for item in mcp_bad_env["envOverrides"]
              )
          )

      # Invalid file value falls back safely to True
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"scars": {"includeDormant": "false"}}, fh)
      mcp_bad_file = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      self.assertIs(mcp_bad_file["scars"]["includeDormant"], True)

  def test_guards_output_limit_mode_cascade_env_override_and_example_comment(
      self,
  ):
    """GH-521: Verifies guards.outputLimitMode defaults to approve, cascades, honors env override, and documents modes."""
    from lib.config import (
        DEFAULT_GUARDS_OUTPUT_LIMIT_MODE,
        GUARDS_OUTPUT_LIMIT_MODE_ENV_VAR,
        VALID_GUARDS_OUTPUT_LIMIT_MODES,
        WorkflowConfigLoader,
        _normalize_guards_config,
        load_output_limit_mode,
    )

    self.assertEqual(DEFAULT_GUARDS_OUTPUT_LIMIT_MODE, "approve")
    self.assertEqual(
        VALID_GUARDS_OUTPUT_LIMIT_MODES, ("approve", "reason", "strict")
    )
    self.assertEqual(
        GUARDS_OUTPUT_LIMIT_MODE_ENV_VAR,
        "MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE",
    )
    self.assertEqual(
        DEFAULT_WORKFLOW_CONFIG["guards"],
        {
            "outputLimitMode": "approve",
            "schedulePollMode": "approve",
            "inlineScriptMode": "deny",
            "largeDiffMaxLines": 400,
        },
    )
    self.assertEqual(
        load_default_config()["guards"]["outputLimitMode"], "approve"
    )

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      self.assertEqual(
          data["guards"]["outputLimitMode"],
          "approve",
          msg=f"Missing guards.outputLimitMode in {rel_path}",
      )
      if rel_path == "default_config.json":
        comment = str(data["guards"].get("$comment") or "")
        for tok in (
            "approve",
            "reason",
            "strict",
            "MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE",
        ):
          self.assertIn(
              tok,
              comment,
              msg=f"{rel_path} guards.$comment missing '{tok}'",
          )
      else:
        field_comment = str(data["guards"].get("$comment_outputLimitMode") or "")
        self.assertLessEqual(len(field_comment), 50)
        for tok in ("approve", "reason", "strict"):
          self.assertIn(
              tok,
              field_comment,
              msg=f"{rel_path} guards.$comment_outputLimitMode missing '{tok}'",
          )

    for invalid_val in (None, "", "   ", "yolo", True, 42, ["approve"]):
      with self.subTest(invalid_val=invalid_val):
        norm = _normalize_guards_config({"outputLimitMode": invalid_val})
        self.assertEqual(
            norm,
            {
                "outputLimitMode": "approve",
                "schedulePollMode": "approve",
                "inlineScriptMode": "deny",
                "largeDiffMaxLines": 400,
            },
        )

    for valid_val in ("approve", " REASON ", "Strict"):
      with self.subTest(valid_val=valid_val):
        norm = _normalize_guards_config({"outputLimitMode": valid_val})
        self.assertEqual(norm["outputLimitMode"], valid_val.strip().lower())

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      registry = AgentPathRegistry(home_dir=fake_home)
      global_cfg = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_cfg), exist_ok=True)
      with open(global_cfg, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"outputLimitMode": "reason"}}, fh)

      ctx = PathContext(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      mcp_global = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_global, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_global["guards"]["outputLimitMode"], "reason")
      self.assertEqual(hook_global["guards"]["outputLimitMode"], "reason")

      # Project-local overrides user-global
      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"outputLimitMode": "strict"}}, fh)

      mcp_local = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_local, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_local["guards"]["outputLimitMode"], "strict")
      self.assertEqual(hook_local["guards"]["outputLimitMode"], "strict")
      self.assertEqual(
          WorkflowConfigLoader(
              context=ctx, env=_isolated_env(fake_home)
          ).load_output_limit_mode({"workspacePaths": [ws_dir]}),
          "strict",
      )

      # Env override takes highest precedence and records envOverrides
      env_valid = _isolated_env(
          fake_home,
          {"MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE": " reason "},
      )
      mcp_env = WorkflowConfigLoader(
          context=ctx, env=env_valid
      ).resolve_workflow_config()
      hook_env, hook_src = WorkflowConfigLoader(
          context=ctx, env=env_valid
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_env["guards"]["outputLimitMode"], "reason")
      self.assertEqual(hook_env["guards"]["outputLimitMode"], "reason")
      self.assertIn(
          "MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE=reason",
          mcp_env["envOverrides"],
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE", hook_src or ""
      )
      self.assertEqual(
          WorkflowConfigLoader(
              context=ctx, env=env_valid
          ).load_output_limit_mode({"workspacePaths": [ws_dir]}),
          "reason",
      )

      # Invalid env value is safely ignored (preserves file setting)
      env_bad = _isolated_env(
          fake_home,
          {"MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE": "invalid"},
      )
      mcp_bad = WorkflowConfigLoader(
          context=ctx, env=env_bad
      ).resolve_workflow_config()
      self.assertEqual(mcp_bad["guards"]["outputLimitMode"], "strict")
      self.assertFalse(
          any(
              item.startswith("MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE=")
              for item in mcp_bad["envOverrides"]
          )
      )

      # Direct top-level helper resolves cleanly in isolated env
      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        self.assertEqual(
            load_output_limit_mode(
                {"workspacePaths": [ws_dir]},
                agent="gemini",
                home_dir=fake_home,
            ),
            "strict",
        )


  def test_review_mirror_artifact_defaults_strict_bool_cascade_and_env_override(
      self,
  ):
    """GH-609: Verifies review.mirrorArtifact defaults to True, rejects non-booleans, cascades, and honors env."""
    from lib.config import (
        DEFAULT_REVIEW_MIRROR_ARTIFACT,
        REVIEW_MIRROR_ARTIFACT_ENV_VAR,
        WorkflowConfigLoader,
        _normalize_review_config,
    )

    self.assertIs(DEFAULT_REVIEW_MIRROR_ARTIFACT, True)
    self.assertEqual(
        REVIEW_MIRROR_ARTIFACT_ENV_VAR,
        "MAKEFILE_WORKFLOW_REVIEW_MIRROR_ARTIFACT",
    )
    self.assertIs(DEFAULT_WORKFLOW_CONFIG["review"]["mirrorArtifact"], True)
    self.assertIs(load_default_config()["review"]["mirrorArtifact"], True)

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      self.assertIs(
          data["review"]["mirrorArtifact"],
          True,
          msg=f"Missing or non-true review.mirrorArtifact in {rel_path}",
      )
      if rel_path == "default_config.json":
        comment = str(data["review"].get("$comment") or "")
        self.assertIn("mirrorArtifact", comment)
        self.assertIn("MAKEFILE_WORKFLOW_REVIEW_MIRROR_ARTIFACT", comment)
      else:
        field_comment = str(data["review"].get("$comment_mirrorArtifact") or "")
        self.assertTrue(field_comment)
        self.assertLessEqual(len(field_comment), 50)

    self.assertIs(_normalize_review_config({})["mirrorArtifact"], True)
    self.assertIs(
        _normalize_review_config({"mirrorArtifact": False})["mirrorArtifact"],
        False,
    )
    self.assertIs(
        _normalize_review_config({"mirrorArtifact": True})["mirrorArtifact"],
        True,
    )
    for invalid_val in (0, 1, None, "", "false", "true", ["false"], {}):
      with self.subTest(invalid_val=invalid_val):
        norm = _normalize_review_config({"mirrorArtifact": invalid_val})
        self.assertIs(norm["mirrorArtifact"], True)

    # NBO-2 (GH-607): _normalize_review_config strips $comment* and unknown keys without mutating input.
    raw_with_comments = {
        "$comment": "Target 40 to 45 adversarial review settings",
        "$comment_mirrorArtifact": "Mirror critic review to brain artifact",
        "mirrorArtifact": False,
        "unknownExtraKey": "should-not-leak",
    }
    raw_snapshot = dict(raw_with_comments)
    norm_clean = _normalize_review_config(raw_with_comments)
    self.assertEqual(raw_with_comments, raw_snapshot)
    self.assertEqual(
        set(norm_clean.keys()),
        set(DEFAULT_WORKFLOW_CONFIG["review"].keys()),
    )
    self.assertIs(norm_clean["mirrorArtifact"], False)
    self.assertNotIn("$comment", norm_clean)
    self.assertNotIn("$comment_mirrorArtifact", norm_clean)
    self.assertNotIn("unknownExtraKey", norm_clean)

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      registry = AgentPathRegistry(home_dir=fake_home)
      global_cfg = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_cfg), exist_ok=True)
      with open(global_cfg, "w", encoding="utf-8") as fh:
        json.dump({"review": {"mirrorArtifact": False}}, fh)

      ctx = PathContext(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      mcp_global = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_global, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertIs(mcp_global["review"]["mirrorArtifact"], False)
      self.assertIs(hook_global["review"]["mirrorArtifact"], False)

      # Project-local overrides user-global
      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"review": {"mirrorArtifact": True}}, fh)

      mcp_local = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_local, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertIs(mcp_local["review"]["mirrorArtifact"], True)
      self.assertIs(hook_local["review"]["mirrorArtifact"], True)

      # Env override false beats project-local true
      for raw_false in ("false", "0", "no", " FALSE "):
        with self.subTest(raw_false=raw_false):
          env_false = _isolated_env(
              fake_home, {REVIEW_MIRROR_ARTIFACT_ENV_VAR: raw_false}
          )
          mcp_env = WorkflowConfigLoader(
              context=ctx, env=env_false
          ).resolve_workflow_config()
          hook_env, hook_src = WorkflowConfigLoader(
              context=ctx, env=env_false
          ).get_workflow_config([ws_dir])
          self.assertIs(mcp_env["review"]["mirrorArtifact"], False)
          self.assertIs(hook_env["review"]["mirrorArtifact"], False)
          self.assertIn(
              f"{REVIEW_MIRROR_ARTIFACT_ENV_VAR}=False",
              mcp_env["envOverrides"],
          )
          self.assertIn(REVIEW_MIRROR_ARTIFACT_ENV_VAR, hook_src or "")

      # Env override true beats project-local false
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"review": {"mirrorArtifact": False}}, fh)
      for raw_true in ("true", "1", "yes"):
        with self.subTest(raw_true=raw_true):
          env_true = _isolated_env(
              fake_home, {REVIEW_MIRROR_ARTIFACT_ENV_VAR: raw_true}
          )
          mcp_env_t = WorkflowConfigLoader(
              context=ctx, env=env_true
          ).resolve_workflow_config()
          hook_env_t, _ = WorkflowConfigLoader(
              context=ctx, env=env_true
          ).get_workflow_config([ws_dir])
          self.assertIs(mcp_env_t["review"]["mirrorArtifact"], True)
          self.assertIs(hook_env_t["review"]["mirrorArtifact"], True)
          self.assertIn(
              f"{REVIEW_MIRROR_ARTIFACT_ENV_VAR}=True",
              mcp_env_t["envOverrides"],
          )

      # Invalid env value is safely ignored (preserves underlying file setting False)
      for bad_env in ("maybe", "", "2"):
        with self.subTest(bad_env=bad_env):
          env_bad = _isolated_env(
              fake_home, {REVIEW_MIRROR_ARTIFACT_ENV_VAR: bad_env}
          )
          mcp_bad_env = WorkflowConfigLoader(
              context=ctx, env=env_bad
          ).resolve_workflow_config()
          self.assertIs(mcp_bad_env["review"]["mirrorArtifact"], False)
          self.assertFalse(
              any(
                  item.startswith(f"{REVIEW_MIRROR_ARTIFACT_ENV_VAR}=")
                  for item in mcp_bad_env["envOverrides"]
              )
          )

      # Invalid file value falls back safely to True
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"review": {"mirrorArtifact": "false"}}, fh)
      mcp_bad_file = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      self.assertIs(mcp_bad_file["review"]["mirrorArtifact"], True)

  def test_notifications_finish_sound_log_file_and_flash_terminal_cascade(
      self,
  ) -> None:
    """Cascades notifications.finishSoundFile, logFile, and flashTerminal across layers (GH-692)."""
    from lib.config import (
        NOTIFICATIONS_FINISH_SOUND_FILE_ENV_VAR,
        NOTIFICATIONS_LOG_FILE_ENV_VAR,
        WorkflowConfigLoader,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      fake_home = os.path.join(tmpdir, "home")
      ws_dir = os.path.join(tmpdir, "ws")
      os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)
      profile = AgentPathRegistry(home_dir=fake_home).get_profile("gemini")
      os.makedirs(os.path.dirname(profile.global_config_path), exist_ok=True)
      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      ctx = PathContext(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )

      # Defaults
      mcp_def = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      self.assertEqual(
          mcp_def["notifications"]["finishSoundFile"], "horns_tada"
      )
      self.assertEqual(
          mcp_def["notifications"]["logFile"], "~/.workflow/alerts.log"
      )
      self.assertIs(mcp_def["notifications"]["flashTerminal"], True)

      # Global layer overrides defaults
      with open(profile.global_config_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "notifications": {
                    "finishSoundFile": "victory_fanfare",
                    "logFile": "~/custom-alerts.log",
                    "flashTerminal": False,
                }
            },
            fh,
        )
      mcp_global = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      self.assertEqual(
          mcp_global["notifications"]["finishSoundFile"], "victory_fanfare"
      )
      self.assertEqual(
          mcp_global["notifications"]["logFile"], "~/custom-alerts.log"
      )
      self.assertIs(mcp_global["notifications"]["flashTerminal"], False)

      # Project-local overrides global
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "notifications": {
                    "finishSoundFile": "bell",
                    "flashTerminal": True,
                }
            },
            fh,
        )
      mcp_local = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      self.assertEqual(mcp_local["notifications"]["finishSoundFile"], "bell")
      self.assertEqual(
          mcp_local["notifications"]["logFile"], "~/custom-alerts.log"
      )
      self.assertIs(mcp_local["notifications"]["flashTerminal"], True)

      # Env overrides beat project-local (including empty strings to disable)
      env_map = _isolated_env(
          fake_home,
          {
              NOTIFICATIONS_FINISH_SOUND_FILE_ENV_VAR: "",
              NOTIFICATIONS_LOG_FILE_ENV_VAR: "",
              "MAKEFILE_WORKFLOW_NOTIFICATIONS_FLASH_TERMINAL": "false",
          },
      )
      mcp_env = WorkflowConfigLoader(
          context=ctx, env=env_map
      ).resolve_workflow_config()
      hook_env, hook_src = WorkflowConfigLoader(
          context=ctx, env=env_map
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_env["notifications"]["finishSoundFile"], "")
      self.assertEqual(mcp_env["notifications"]["logFile"], "")
      self.assertIs(mcp_env["notifications"]["flashTerminal"], False)
      self.assertEqual(hook_env["notifications"], mcp_env["notifications"])
      self.assertIn(NOTIFICATIONS_FINISH_SOUND_FILE_ENV_VAR, hook_src or "")
      self.assertIn(NOTIFICATIONS_LOG_FILE_ENV_VAR, hook_src or "")

  def test_guards_inline_script_mode_defaults_cascade_and_env_override(self):
    """GH-673: Verifies guards.inlineScriptMode defaults to deny, cascades, honors env override, and documents modes."""
    from lib.config import (
        DEFAULT_GUARDS_INLINE_SCRIPT_MODE,
        GUARDS_INLINE_SCRIPT_MODE_ENV_VAR,
        VALID_GUARDS_INLINE_SCRIPT_MODES,
        WorkflowConfigLoader,
        _normalize_guards_config,
        load_inline_script_mode,
    )

    self.assertEqual(DEFAULT_GUARDS_INLINE_SCRIPT_MODE, "deny")
    self.assertEqual(
        VALID_GUARDS_INLINE_SCRIPT_MODES, ("deny", "warn", "allow")
    )
    self.assertEqual(
        GUARDS_INLINE_SCRIPT_MODE_ENV_VAR,
        "MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE",
    )
    self.assertEqual(
        DEFAULT_WORKFLOW_CONFIG["guards"]["inlineScriptMode"], "deny"
    )
    self.assertEqual(
        load_default_config()["guards"]["inlineScriptMode"], "deny"
    )

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      self.assertEqual(
          data["guards"]["inlineScriptMode"],
          "deny",
          msg=f"Missing guards.inlineScriptMode in {rel_path}",
      )
      if rel_path == "default_config.json":
        comment = str(data["guards"].get("$comment") or "")
        for tok in (
            "inlineScriptMode",
            "deny",
            "warn",
            "allow",
            "MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE",
        ):
          self.assertIn(
              tok,
              comment,
              msg=f"{rel_path} guards.$comment missing '{tok}'",
          )
      else:
        field_comment = str(
            data["guards"].get("$comment_inlineScriptMode") or ""
        )
        self.assertLessEqual(len(field_comment), 50)
        for tok in ("deny", "warn", "allow"):
          self.assertIn(
              tok,
              field_comment,
              msg=f"{rel_path} guards.$comment_inlineScriptMode missing '{tok}'",
          )

    for invalid_val in (None, "", "   ", "strict", True, 42, ["deny"]):
      with self.subTest(invalid_val=invalid_val):
        norm = _normalize_guards_config({"inlineScriptMode": invalid_val})
        self.assertEqual(norm["inlineScriptMode"], "deny")

    for valid_val in ("deny", " WARN ", "Allow"):
      with self.subTest(valid_val=valid_val):
        norm = _normalize_guards_config({"inlineScriptMode": valid_val})
        self.assertEqual(norm["inlineScriptMode"], valid_val.strip().lower())

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      registry = AgentPathRegistry(home_dir=fake_home)
      global_cfg = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_cfg), exist_ok=True)
      with open(global_cfg, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"inlineScriptMode": "warn"}}, fh)

      ctx = PathContext(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      mcp_global = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_global, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_global["guards"]["inlineScriptMode"], "warn")
      self.assertEqual(hook_global["guards"]["inlineScriptMode"], "warn")

      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"inlineScriptMode": "allow"}}, fh)

      mcp_local = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_local, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_local["guards"]["inlineScriptMode"], "allow")
      self.assertEqual(hook_local["guards"]["inlineScriptMode"], "allow")
      self.assertEqual(
          WorkflowConfigLoader(
              context=ctx, env=_isolated_env(fake_home)
          ).load_inline_script_mode({"workspacePaths": [ws_dir]}),
          "allow",
      )

      env_valid = _isolated_env(
          fake_home,
          {"MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE": " warn "},
      )
      mcp_env = WorkflowConfigLoader(
          context=ctx, env=env_valid
      ).resolve_workflow_config()
      hook_env, hook_src = WorkflowConfigLoader(
          context=ctx, env=env_valid
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_env["guards"]["inlineScriptMode"], "warn")
      self.assertEqual(hook_env["guards"]["inlineScriptMode"], "warn")
      self.assertIn(
          "MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE=warn",
          mcp_env["envOverrides"],
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE", hook_src or ""
      )
      self.assertEqual(
          WorkflowConfigLoader(
              context=ctx, env=env_valid
          ).load_inline_script_mode({"workspacePaths": [ws_dir]}),
          "warn",
      )

      env_bad = _isolated_env(
          fake_home,
          {"MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE": "bogus"},
      )
      mcp_bad = WorkflowConfigLoader(
          context=ctx, env=env_bad
      ).resolve_workflow_config()
      self.assertEqual(mcp_bad["guards"]["inlineScriptMode"], "allow")
      self.assertFalse(
          any(
              item.startswith("MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE=")
              for item in mcp_bad["envOverrides"]
          )
      )

      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        self.assertEqual(
            load_inline_script_mode(
                {"workspacePaths": [ws_dir]},
                agent="gemini",
                home_dir=fake_home,
            ),
            "allow",
        )

  def test_guards_large_diff_max_lines_defaults_cascade_and_env_override(self):
    """GH-909: Verifies guards.largeDiffMaxLines defaults to 400, cascades, supports 0 opt-out, and honors env override."""
    from lib.config import (
        DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES,
        GUARDS_LARGE_DIFF_MAX_LINES_ENV_VAR,
        WorkflowConfigLoader,
        _normalize_guards_config,
        load_large_diff_max_lines,
    )

    self.assertEqual(DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES, 400)
    self.assertEqual(
        GUARDS_LARGE_DIFF_MAX_LINES_ENV_VAR,
        "MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES",
    )
    self.assertEqual(
        DEFAULT_WORKFLOW_CONFIG["guards"]["largeDiffMaxLines"], 400
    )
    self.assertEqual(
        load_default_config()["guards"]["largeDiffMaxLines"], 400
    )

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      self.assertEqual(
          data["guards"]["largeDiffMaxLines"],
          400,
          msg=f"Missing guards.largeDiffMaxLines in {rel_path}",
      )
      if rel_path == "default_config.json":
        comment = str(data["guards"].get("$comment") or "")
        for tok in (
            "largeDiffMaxLines",
            "400",
            "0",
            "MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES",
        ):
          self.assertIn(
              tok,
              comment,
              msg=f"{rel_path} guards.$comment missing '{tok}'",
          )
      else:
        field_comment = str(
            data["guards"].get("$comment_largeDiffMaxLines") or ""
        )
        self.assertLessEqual(len(field_comment), 50)
        self.assertTrue(field_comment.strip())

    for invalid_val in (None, "", "   ", -1, -50, True, False, 3.5, "abc", [400]):
      with self.subTest(invalid_val=invalid_val):
        norm = _normalize_guards_config({"largeDiffMaxLines": invalid_val})
        self.assertEqual(norm["largeDiffMaxLines"], 400)

    for valid_val, expected in ((0, 0), (1, 1), (250, 250), (400, 400), (1200, 1200)):
      with self.subTest(valid_val=valid_val):
        norm = _normalize_guards_config({"largeDiffMaxLines": valid_val})
        self.assertEqual(norm["largeDiffMaxLines"], expected)

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      registry = AgentPathRegistry(home_dir=fake_home)
      global_cfg = registry.get_profile("gemini").global_config_path
      os.makedirs(os.path.dirname(global_cfg), exist_ok=True)
      with open(global_cfg, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"largeDiffMaxLines": 250}}, fh)

      ctx = PathContext(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      mcp_global = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_global, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_global["guards"]["largeDiffMaxLines"], 250)
      self.assertEqual(hook_global["guards"]["largeDiffMaxLines"], 250)

      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"largeDiffMaxLines": 0}}, fh)

      mcp_local = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).resolve_workflow_config()
      hook_local, _ = WorkflowConfigLoader(
          context=ctx, env=_isolated_env(fake_home)
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_local["guards"]["largeDiffMaxLines"], 0)
      self.assertEqual(hook_local["guards"]["largeDiffMaxLines"], 0)
      self.assertEqual(
          WorkflowConfigLoader(
              context=ctx, env=_isolated_env(fake_home)
          ).load_large_diff_max_lines({"workspacePaths": [ws_dir]}),
          0,
      )

      env_valid = _isolated_env(
          fake_home,
          {"MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES": " 600 "},
      )
      mcp_env = WorkflowConfigLoader(
          context=ctx, env=env_valid
      ).resolve_workflow_config()
      hook_env, hook_src = WorkflowConfigLoader(
          context=ctx, env=env_valid
      ).get_workflow_config([ws_dir])
      self.assertEqual(mcp_env["guards"]["largeDiffMaxLines"], 600)
      self.assertEqual(hook_env["guards"]["largeDiffMaxLines"], 600)
      self.assertIn(
          "MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES=600",
          mcp_env["envOverrides"],
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES", hook_src or ""
      )
      self.assertEqual(
          WorkflowConfigLoader(
              context=ctx, env=env_valid
          ).load_large_diff_max_lines({"workspacePaths": [ws_dir]}),
          600,
      )

      env_zero = _isolated_env(
          fake_home,
          {"MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES": "0"},
      )
      mcp_zero = WorkflowConfigLoader(
          context=ctx, env=env_zero
      ).resolve_workflow_config()
      self.assertEqual(mcp_zero["guards"]["largeDiffMaxLines"], 0)

      env_bad = _isolated_env(
          fake_home,
          {"MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES": "-5"},
      )
      mcp_bad = WorkflowConfigLoader(
          context=ctx, env=env_bad
      ).resolve_workflow_config()
      self.assertEqual(mcp_bad["guards"]["largeDiffMaxLines"], 0)
      self.assertFalse(
          any(
              item.startswith("MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES=")
              for item in mcp_bad["envOverrides"]
          )
      )

      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        self.assertEqual(
            load_large_diff_max_lines(
                {"workspacePaths": [ws_dir]},
                agent="gemini",
                home_dir=fake_home,
            ),
            0,
        )


if __name__ == "__main__":
  unittest.main()

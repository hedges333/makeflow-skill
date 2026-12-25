#!/usr/bin/env python3
"""Hermetic unit and boundary tests for user-configured Semgrep rules, scoping, and discovery (GH-528)."""

import io
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)


def _write_text(path: str, content: str) -> str:
  """Writes UTF-8 text to disk, creating parent directories."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as handle:
    handle.write(content)
  return os.path.abspath(path)


def _write_executable(path: str, content: str) -> str:
  """Writes an executable script file to disk."""
  written = _write_text(path, content)
  os.chmod(written, os.stat(written).st_mode | stat.S_IEXEC)
  return written


class TestSemgrepConfigSchemaAndUnionCascade(unittest.TestCase):
  """Slice 1: Semgrep config schema, facade exports, token expansion, and union cascading (GH-528)."""

  def test_default_config_example_and_constants_declare_semgrep_defaults(
      self,
  ) -> None:
    """default_config.json, config.json.example, and DEFAULT_WORKFLOW_CONFIG declare semgrep defaults."""
    import lib.config as cfg_facade
    from lib.config import defaults, normalizers, paths

    expected = {
        "extraRuleDirs": [],
        "extraConfigs": [],
        "enablePro": False,
        "jobs": "auto",
        "maxConcurrentRuns": "auto",
        "ruleTimeoutSeconds": 30.0,
        "lockWaitSeconds": 180.0,
    }
    self.assertEqual(defaults.DEFAULT_SEMGREP_CONFIG, expected)
    self.assertEqual(defaults.DEFAULT_WORKFLOW_CONFIG.get("semgrep"), expected)
    self.assertEqual(defaults.DEFAULT_WORKFLOW_CONFIG["testing"].get("jobs"), "auto")
    self.assertEqual(
        defaults.DEFAULT_WORKFLOW_CONFIG["testing"].get("hostMaxWorkers"),
        "auto",
    )

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with self.subTest(config_file=rel_path):
        full_path = os.path.join(REPO_ROOT, rel_path)
        with open(full_path, "r", encoding="utf-8") as fh:
          data = json.load(fh)
        semgrep_block = data.get("semgrep")
        self.assertIsInstance(semgrep_block, dict)
        assert isinstance(semgrep_block, dict)
        self.assertEqual(semgrep_block.get("extraRuleDirs"), [])
        self.assertEqual(semgrep_block.get("extraConfigs"), [])
        self.assertIs(semgrep_block.get("enablePro"), False)
        self.assertEqual(semgrep_block.get("jobs"), "auto")
        self.assertEqual(semgrep_block.get("maxConcurrentRuns"), "auto")
        self.assertEqual(semgrep_block.get("ruleTimeoutSeconds"), 30.0)
        self.assertEqual(semgrep_block.get("lockWaitSeconds"), 180.0)
        testing_block = data.get("testing")
        self.assertIsInstance(testing_block, dict)
        assert isinstance(testing_block, dict)
        self.assertEqual(testing_block.get("jobs"), "auto")
        self.assertEqual(testing_block.get("hostMaxWorkers"), "auto")
        if rel_path == "default_config.json":
          comment = str(semgrep_block.get("$comment") or "")
          self.assertIn("Community Edition", comment)
          self.assertIn("Registry", comment)
          self.assertIn("Pro", comment)
          self.assertIn("union", comment.lower())
        else:
          for field_key in (
              "$comment",
              "$comment_extraRuleDirs",
              "$comment_extraConfigs",
              "$comment_enablePro",
              "$comment_jobs",
              "$comment_maxConcurrentRuns",
              "$comment_ruleTimeoutSeconds",
              "$comment_lockWaitSeconds",
          ):
            field_comment = str(semgrep_block.get(field_key) or "")
            self.assertTrue(
                field_comment, msg=f"{rel_path} semgrep missing {field_key}"
            )
            self.assertLessEqual(
                len(field_comment), 50, msg=f"{rel_path} semgrep.{field_key} > 50"
            )

    for symbol_name, expected_obj in {
        "DEFAULT_SEMGREP_CONFIG": defaults.DEFAULT_SEMGREP_CONFIG,
        "SEMGREP_EXTRA_RULE_DIRS_ENV_VAR": defaults.SEMGREP_EXTRA_RULE_DIRS_ENV_VAR,
        "SEMGREP_EXTRA_CONFIGS_ENV_VAR": defaults.SEMGREP_EXTRA_CONFIGS_ENV_VAR,
        "SEMGREP_ENABLE_PRO_ENV_VAR": defaults.SEMGREP_ENABLE_PRO_ENV_VAR,
        "SEMGREP_JOBS_ENV_VAR": defaults.SEMGREP_JOBS_ENV_VAR,
        "SEMGREP_MAX_CONCURRENT_ENV_VAR": defaults.SEMGREP_MAX_CONCURRENT_ENV_VAR,
        "SEMGREP_RULE_TIMEOUT_ENV_VAR": defaults.SEMGREP_RULE_TIMEOUT_ENV_VAR,
        "SEMGREP_LOCK_WAIT_ENV_VAR": defaults.SEMGREP_LOCK_WAIT_ENV_VAR,
        "TESTING_JOBS_ENV_VAR": defaults.TESTING_JOBS_ENV_VAR,
        "TESTING_HOST_MAX_WORKERS_ENV_VAR": defaults.TESTING_HOST_MAX_WORKERS_ENV_VAR,
        "_normalize_semgrep_config": normalizers._normalize_semgrep_config,
        "_apply_semgrep_env_overrides": normalizers._apply_semgrep_env_overrides,
        "_apply_testing_env_overrides": normalizers._apply_testing_env_overrides,
        "expand_semgrep_rule_path": paths.expand_semgrep_rule_path,
    }.items():
      with self.subTest(symbol=symbol_name):
        self.assertIs(getattr(cfg_facade, symbol_name), expected_obj)

  def test_semgrep_config_unions_extra_rule_dirs_and_configs_across_layers_and_env(
      self,
  ) -> None:
    """User-global, project-local, and env semgrep lists union deduplicated while enablePro cascades."""
    from lib.config.agent_paths import AgentPathRegistry, PathContext
    from lib.config.loader import WorkflowConfigLoader

    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "workspace")
      os.makedirs(home_dir, exist_ok=True)
      os.makedirs(ws_dir, exist_ok=True)

      profile = AgentPathRegistry(home_dir=home_dir).get_profile("gemini")
      _write_text(
          profile.global_config_path,
          json.dumps(
              {
                  "semgrep": {
                      "extraRuleDirs": ["~/global-rules", "/opt/shared"],
                      "extraConfigs": ["p/security-audit"],
                      "enablePro": False,
                  }
              }
          ),
      )
      _write_text(
          os.path.join(ws_dir, ".workflow", "config.json"),
          json.dumps(
              {
                  "semgrep": {
                      "extraRuleDirs": [
                          os.path.join(home_dir, "global-rules"),
                          ".semgrep",
                      ],
                      "extraConfigs": ["p/python", "p/security-audit"],
                      "enablePro": True,
                  }
              }
          ),
      )

      ctx = PathContext(workspace_dir=ws_dir, agent="gemini", home_dir=home_dir)
      loader_no_env = WorkflowConfigLoader(context=ctx, env={})
      resolved_no_env = loader_no_env.resolve_workflow_config()
      self.assertEqual(
          resolved_no_env["semgrep"],
          {
              "extraRuleDirs": ["~/global-rules", "/opt/shared", ".semgrep"],
              "extraConfigs": ["p/security-audit", "p/python"],
              "enablePro": True,
              "jobs": "auto",
              "maxConcurrentRuns": "auto",
              "ruleTimeoutSeconds": 30.0,
              "lockWaitSeconds": 180.0,
          },
      )

      env = {
          "MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS": "/opt/team-rules, /opt/shared",
          "MAKEFILE_WORKFLOW_SEMGREP_EXTRA_CONFIGS": "r/python.lang.security,p/python",
          "MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO": "false",
      }
      loader_with_env = WorkflowConfigLoader(context=ctx, env=env)
      resolved = loader_with_env.resolve_workflow_config()
      self.assertEqual(
          resolved["semgrep"],
          {
              "extraRuleDirs": [
                  "~/global-rules",
                  "/opt/shared",
                  ".semgrep",
                  "/opt/team-rules",
              ],
              "extraConfigs": [
                  "p/security-audit",
                  "p/python",
                  "r/python.lang.security",
              ],
              "enablePro": False,
              "jobs": "auto",
              "maxConcurrentRuns": "auto",
              "ruleTimeoutSeconds": 30.0,
              "lockWaitSeconds": 180.0,
          },
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS=/opt/team-rules,/opt/shared",
          resolved["envOverrides"],
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_SEMGREP_EXTRA_CONFIGS=r/python.lang.security,p/python",
          resolved["envOverrides"],
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO=False",
          resolved["envOverrides"],
      )

      hook_cfg, source = loader_with_env.get_workflow_config([ws_dir])
      self.assertEqual(hook_cfg["semgrep"], resolved["semgrep"])
      self.assertIsNotNone(source)
      assert source is not None
      self.assertIn("MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS", source)
      self.assertIn("MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO", source)

      # Invalid types fall back safely without raising.
      from lib.config.normalizers import _normalize_semgrep_config

      normalized_bad = _normalize_semgrep_config(
          {
              "extraRuleDirs": "not-a-list",
              "extraConfigs": 42,
              "enablePro": "yes",
              "jobs": 0,
              "maxConcurrentRuns": True,
              "ruleTimeoutSeconds": -5,
              "lockWaitSeconds": "fast",
          }
      )
      self.assertEqual(
          normalized_bad,
          {
              "extraRuleDirs": [],
              "extraConfigs": [],
              "enablePro": False,
              "jobs": "auto",
              "maxConcurrentRuns": "auto",
              "ruleTimeoutSeconds": 30.0,
              "lockWaitSeconds": 180.0,
          },
      )

  def test_semgrep_and_testing_concurrency_config_and_env_overrides(
      self,
  ) -> None:
    """semgrep.* and testing.* concurrency keys cascade from config files and MAKEFLOW_* env overrides (GH-633)."""
    from lib.config.agent_paths import PathContext
    from lib.config.loader import WorkflowConfigLoader

    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "workspace")
      os.makedirs(home_dir, exist_ok=True)
      os.makedirs(ws_dir, exist_ok=True)

      _write_text(
          os.path.join(ws_dir, ".workflow", "config.json"),
          json.dumps(
              {
                  "semgrep": {
                      "jobs": 2,
                      "maxConcurrentRuns": 3,
                      "ruleTimeoutSeconds": 45.5,
                      "lockWaitSeconds": 90.0,
                  },
                  "testing": {
                      "jobs": 4,
                      "hostMaxWorkers": 10,
                  },
              }
          ),
      )
      ctx = PathContext(workspace_dir=ws_dir, agent="gemini", home_dir=home_dir)
      cfg_file = WorkflowConfigLoader(context=ctx, env={}).resolve_workflow_config()
      self.assertEqual(cfg_file["semgrep"]["jobs"], 2)
      self.assertEqual(cfg_file["semgrep"]["maxConcurrentRuns"], 3)
      self.assertEqual(cfg_file["semgrep"]["ruleTimeoutSeconds"], 45.5)
      self.assertEqual(cfg_file["semgrep"]["lockWaitSeconds"], 90.0)
      self.assertEqual(cfg_file["testing"]["jobs"], 4)
      self.assertEqual(cfg_file["testing"]["hostMaxWorkers"], 10)

      env = {
          "MAKEFLOW_SEMGREP_JOBS": "3",
          "MAKEFLOW_SEMGREP_MAX_CONCURRENT": "1",
          "MAKEFLOW_SEMGREP_RULE_TIMEOUT": "60.5",
          "MAKEFLOW_SEMGREP_LOCK_WAIT": "15.0",
          "MAKEFLOW_TEST_JOBS": "6",
          "MAKEFLOW_TEST_HOST_MAX_WORKERS": "12",
      }
      loader_env = WorkflowConfigLoader(context=ctx, env=env)
      cfg_env = loader_env.resolve_workflow_config()
      self.assertEqual(cfg_env["semgrep"]["jobs"], 3)
      self.assertEqual(cfg_env["semgrep"]["maxConcurrentRuns"], 1)
      self.assertEqual(cfg_env["semgrep"]["ruleTimeoutSeconds"], 60.5)
      self.assertEqual(cfg_env["semgrep"]["lockWaitSeconds"], 15.0)
      self.assertEqual(cfg_env["testing"]["jobs"], 6)
      self.assertEqual(cfg_env["testing"]["hostMaxWorkers"], 12)
      hook_cfg, _ = loader_env.get_workflow_config([ws_dir])
      self.assertEqual(hook_cfg["semgrep"]["jobs"], 3)
      self.assertEqual(hook_cfg["testing"]["hostMaxWorkers"], 12)

      # Invalid env overrides do not clobber valid file values.
      bad_env = {
          "MAKEFLOW_SEMGREP_JOBS": "0",
          "MAKEFLOW_SEMGREP_MAX_CONCURRENT": "-2",
          "MAKEFLOW_SEMGREP_RULE_TIMEOUT": "nan",
          "MAKEFLOW_SEMGREP_LOCK_WAIT": "-1",
          "MAKEFLOW_TEST_JOBS": "nope",
          "MAKEFLOW_TEST_HOST_MAX_WORKERS": "0",
      }
      cfg_bad_env = WorkflowConfigLoader(context=ctx, env=bad_env).resolve_workflow_config()
      self.assertEqual(cfg_bad_env["semgrep"]["jobs"], 2)
      self.assertEqual(cfg_bad_env["semgrep"]["maxConcurrentRuns"], 3)
      self.assertEqual(cfg_bad_env["semgrep"]["ruleTimeoutSeconds"], 45.5)
      self.assertEqual(cfg_bad_env["semgrep"]["lockWaitSeconds"], 90.0)
      self.assertEqual(cfg_bad_env["testing"]["jobs"], 4)
      self.assertEqual(cfg_bad_env["testing"]["hostMaxWorkers"], 10)

  def test_expand_semgrep_rule_path_supports_tokens_tilde_and_relative_paths(
      self,
  ) -> None:
    """expand_semgrep_rule_path expands {workspace}, {agent_data}, {plugin_root}, ~, and relative paths."""
    from lib.config.agent_paths import AgentPathRegistry, PathContext
    from lib.config.paths import expand_semgrep_rule_path

    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "workspace")
      plugin_root = os.path.join(tmp_dir, "plugin")
      ctx = PathContext(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=home_dir,
          plugin_root=plugin_root,
      )
      profile = AgentPathRegistry(home_dir=home_dir).get_profile("gemini")

      self.assertEqual(
          expand_semgrep_rule_path("{workspace}/.semgrep", context=ctx),
          os.path.abspath(os.path.join(ws_dir, ".semgrep")),
      )
      self.assertEqual(
          expand_semgrep_rule_path("{agent_data}/rules", context=ctx),
          os.path.abspath(os.path.join(profile.plugin_data_dir, "rules")),
      )
      self.assertEqual(
          expand_semgrep_rule_path("{plugin_root}/custom", context=ctx),
          os.path.abspath(os.path.join(plugin_root, "custom")),
      )
      self.assertEqual(
          expand_semgrep_rule_path("~/semgrep-rules", context=ctx),
          os.path.abspath(os.path.join(home_dir, "semgrep-rules")),
      )
      self.assertEqual(
          expand_semgrep_rule_path(".semgrep/rules", context=ctx),
          os.path.abspath(os.path.join(ws_dir, ".semgrep", "rules")),
      )
      self.assertIsNone(expand_semgrep_rule_path("   ", context=ctx))
      no_ws_ctx = PathContext(workspace_dir="", agent="gemini", home_dir=home_dir)
      self.assertIsNone(
          expand_semgrep_rule_path(".semgrep/rules", context=no_ws_ctx)
      )


class TestMultiTierDiscoveryAndUniversalRules(unittest.TestCase):
  """Slice 2: Multi-tier default rule directories and universal/generic rules (GH-528)."""

  def test_validate_semgrep_rules_accepts_universal_generic_and_rejects_misplaced_lang(
      self,
  ) -> None:
    """validate_semgrep_rules supports universal/ with generic or regex and rejects misplaced python rules."""
    from lib.guards.semgrep_rules import (
        SEMGREP_LANGUAGE_ALIASES,
        detect_yaml_parser,
        validate_semgrep_rules,
    )

    self.assertIn("universal", SEMGREP_LANGUAGE_ALIASES)
    self.assertEqual(SEMGREP_LANGUAGE_ALIASES["universal"], ("generic", "regex"))
    self.assertEqual(SEMGREP_LANGUAGE_ALIASES["generic"], ("generic", "regex"))

    if detect_yaml_parser() is None:
      return

    known_scars = {
        "SCAR-SEC-0099": {
            "id": "SCAR-SEC-0099",
            "languages": ["universal"],
            "lifecycle": "automated",
            "enforced_by": "semgrep:skills/makeflow/data/rules/universal/SCAR-SEC-0099.yaml",
        }
    }
    valid_generic = (
        "rules:\n"
        "  - id: SCAR-SEC-0099\n"
        "    languages: [generic]\n"
        "    severity: ERROR\n"
        '    message: "Avoid hardcoded private keys."\n'
        "    pattern-regex: 'BEGIN PRIVATE KEY'\n"
        "    metadata:\n"
        "      scar_id: SCAR-SEC-0099\n"
        "      license: MIT\n"
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "skills", "makeflow", "data", "rules")
      rule_file = os.path.join(rules_dir, "universal", "SCAR-SEC-0099.yaml")
      _write_text(rule_file, valid_generic)

      ok_res = validate_semgrep_rules(
          rules_dir=rules_dir, repo_root=tmp_dir, known_scars=known_scars
      )
      self.assertTrue(ok_res.ok, ok_res.errors)

      _write_text(
          rule_file,
          valid_generic.replace("languages: [generic]", "languages: [regex]"),
      )
      regex_res = validate_semgrep_rules(
          rules_dir=rules_dir, repo_root=tmp_dir, known_scars=known_scars
      )
      self.assertTrue(regex_res.ok, regex_res.errors)

      _write_text(
          rule_file,
          valid_generic.replace("languages: [generic]", "languages: [python]"),
      )
      bad_res = validate_semgrep_rules(
          rules_dir=rules_dir, repo_root=tmp_dir, known_scars=known_scars
      )
      self.assertFalse(bad_res.ok)
      self.assertTrue(
          any("universal" in err and "do not match" in err for err in bad_res.errors),
          bad_res.errors,
      )

  def test_extract_rule_file_languages_distinguishes_semgrep_rules_from_non_rule_yaml(
      self,
  ) -> None:
    """extract_rule_file_languages parses rule languages and returns None for non-Semgrep YAMLs."""
    from lib.guards import semgrep_rules
    from lib.guards.semgrep_rules import (
        YamlParserUnavailableError,
        extract_rule_file_languages,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      py_rule = _write_text(
          os.path.join(tmp_dir, "py.yaml"),
          (
              "rules:\n"
              "  - id: py-rule\n"
              "    languages: [python]\n"
              "    severity: ERROR\n"
              "    message: bad\n"
              "    pattern: eval(...)\n"
          ),
      )
      poly_rule = _write_text(
          os.path.join(tmp_dir, "poly.yml"),
          (
              "rules:\n"
              "  - id: js-rule\n"
              "    languages: [js, typescript]\n"
              "    severity: WARNING\n"
              "    message: bad\n"
              "    pattern: eval(...)\n"
          ),
      )
      non_rule = _write_text(
          os.path.join(tmp_dir, "mapping.yml"),
          "eslint:\n  mappings:\n    - id: no-eval\n",
      )
      bad_yaml = _write_text(
          os.path.join(tmp_dir, "broken.yaml"),
          "rules:\n  - [unclosed\n",
      )

      self.assertEqual(extract_rule_file_languages(py_rule), ("python",))
      self.assertEqual(
          extract_rule_file_languages(poly_rule), ("js", "typescript")
      )
      self.assertIsNone(extract_rule_file_languages(non_rule))
      self.assertIsNone(extract_rule_file_languages(bad_yaml))

      with (
          mock.patch.object(semgrep_rules, "detect_yaml_parser", return_value=None),
          mock.patch.object(
              semgrep_rules,
              "load_yaml_document",
              side_effect=YamlParserUnavailableError("no yaml parser"),
          ),
      ):
        self.assertEqual(extract_rule_file_languages(py_rule), ("python",))
        self.assertEqual(
            extract_rule_file_languages(poly_rule), ("js", "typescript")
        )
        self.assertIsNone(extract_rule_file_languages(non_rule))
        self.assertIsNone(extract_rule_file_languages(bad_yaml))

  def test_resolve_default_rule_tiers_and_select_rule_packs_with_universal_generic(
      self,
  ) -> None:
    """Auto-discovers project-local, user-global, and bundled tiers and selects universal/generic packs."""
    from lib.config.agent_paths import AgentPathRegistry
    from lib.guards.semgrep_guard import (
        resolve_default_rule_tiers,
        select_rule_packs,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "workspace")
      bundled_dir = os.path.join(tmp_dir, "bundled_rules")
      profile = AgentPathRegistry(home_dir=home_dir).get_profile("gemini")

      proj_rules = os.path.join(ws_dir, ".workflow", "rules")
      user_rules = os.path.join(profile.plugin_data_dir, "rules")

      _write_text(
          os.path.join(proj_rules, "python", "SCAR-LOCAL-SEC-0001.yaml"),
          "rules: []\n",
      )
      _write_text(
          os.path.join(proj_rules, "universal", "SCAR-LOCAL-SEC-0002.yaml"),
          "rules: []\n",
      )
      _write_text(
          os.path.join(user_rules, "python", "SCAR-USER-SEC-0001.yaml"),
          "rules: []\n",
      )
      _write_text(
          os.path.join(bundled_dir, "python", "SCAR-LANG-PYTHON-SEC-0001.yaml"),
          "rules: []\n",
      )
      _write_text(
          os.path.join(bundled_dir, "generic", "generic-secret.yaml"),
          "rules: []\n",
      )

      tiers = resolve_default_rule_tiers(
          repo_root=ws_dir,
          agent="gemini",
          home_dir=home_dir,
          rules_dir=bundled_dir,
      )
      self.assertEqual(
          tiers,
          (
              os.path.abspath(proj_rules),
              os.path.abspath(user_rules),
              os.path.abspath(bundled_dir),
          ),
      )

      # When project/user tiers are absent, only existing tiers are returned cleanly.
      empty_ws = os.path.join(tmp_dir, "empty_ws")
      empty_home = os.path.join(tmp_dir, "empty_home")
      os.makedirs(empty_ws)
      os.makedirs(empty_home)
      self.assertEqual(
          resolve_default_rule_tiers(
              repo_root=empty_ws,
              agent="gemini",
              home_dir=empty_home,
              rules_dir=bundled_dir,
          ),
          (os.path.abspath(bundled_dir),),
      )

      # select_rule_packs preserves backward-compatible include_generic=False default.
      self.assertEqual(select_rule_packs((), rules_dir=proj_rules), ())
      self.assertEqual(
          [os.path.basename(p) for p in select_rule_packs(("python",), rules_dir=proj_rules)],
          ["python"],
      )
      self.assertEqual(
          [
              os.path.basename(p)
              for p in select_rule_packs(("python",), rules_dir=proj_rules, include_generic=True)
          ],
          ["python", "universal"],
      )
      self.assertEqual(
          [
              os.path.basename(p)
              for p in select_rule_packs((), rules_dir=bundled_dir, include_generic=True)
          ],
          ["generic"],
      )


class TestLanguageSafeDispatchAndProOptIn(unittest.TestCase):
  """Slice 3: Language-safe extra rule scoping, missing-path errors, and Pro/Registry opt-in (GH-528)."""

  def test_select_extra_rule_configs_prunes_languages_handles_gitlab_and_skips_non_rule_yaml(
      self,
  ) -> None:
    """Prunes disjoint language dirs, supports GitLab rules/<license>/<lang>/, and skips non-rule YAMLs."""
    from lib.guards.semgrep_guard import (
        detect_config_languages,
        detect_repo_languages,
        is_remote_semgrep_config,
        select_extra_rule_configs,
    )

    self.assertTrue(is_remote_semgrep_config("p/security-audit"))
    self.assertTrue(is_remote_semgrep_config("r/python.lang.security"))
    self.assertTrue(is_remote_semgrep_config("s/org-pack"))
    self.assertTrue(is_remote_semgrep_config("auto"))
    self.assertTrue(is_remote_semgrep_config("https://semgrep.dev/c/p/ci"))
    self.assertFalse(is_remote_semgrep_config(".semgrep/rules.yaml"))
    self.assertFalse(is_remote_semgrep_config("/opt/semgrep-rules"))

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws_dir = os.path.join(tmp_dir, "workspace")
      _write_text(os.path.join(ws_dir, "app.py"), "x = 1\n")
      _write_text(os.path.join(ws_dir, "infra", "main.tf"), 'resource "a" "b" {}\n')
      _write_text(os.path.join(ws_dir, "Dockerfile"), "FROM python:3.12\n")

      # detect_repo_languages stays focused on programming languages.
      self.assertEqual(detect_repo_languages(ws_dir), ("python",))
      self.assertEqual(
          detect_config_languages(ws_dir),
          ("dockerfile", "terraform"),
      )

      extra_dir = os.path.join(tmp_dir, "external_pack")
      py_rule = (
          "rules:\n  - id: py-eval\n    languages: [python]\n"
          "    severity: ERROR\n    message: bad\n    pattern: eval(...)\n"
      )
      java_rule = (
          "rules:\n  - id: java-exec\n    languages: [java]\n"
          "    severity: ERROR\n    message: bad\n    pattern: Runtime.getRuntime().exec(...)\n"
      )
      go_rule = (
          "rules:\n  - id: go-ssrf\n    languages: [go]\n"
          "    severity: ERROR\n    message: bad\n    pattern: http.Get(...)\n"
      )
      generic_rule = (
          "rules:\n  - id: generic-key\n    languages: [generic]\n"
          "    severity: ERROR\n    message: secret\n    pattern-regex: 'SECRET_KEY'\n"
      )
      tf_rule = (
          "rules:\n  - id: tf-s3\n    languages: [terraform]\n"
          "    severity: WARNING\n    message: public\n    pattern: acl = \"public-read\"\n"
      )

      _write_text(os.path.join(extra_dir, "python", "no-eval.yaml"), py_rule)
      _write_text(os.path.join(extra_dir, "java", "no-exec.yaml"), java_rule)
      _write_text(os.path.join(extra_dir, "go", "no-ssrf.yaml"), go_rule)
      _write_text(os.path.join(extra_dir, "generic", "no-secret.yaml"), generic_rule)
      _write_text(os.path.join(extra_dir, "terraform", "no-public.yaml"), tf_rule)
      _write_text(
          os.path.join(extra_dir, "rules", "mitl", "python", "rule-exec.yml"),
          py_rule,
      )
      _write_text(
          os.path.join(extra_dir, "rules", "mitl", "go", "rule-ssrf.yml"),
          go_rule,
      )
      _write_text(
          os.path.join(extra_dir, "mappings", "eslint.yml"),
          "eslint:\n  mappings:\n    - id: no-eval\n",
      )
      flat_py = _write_text(
          os.path.join(extra_dir, "custom", "flat_py.yaml"), py_rule
      )
      flat_java = _write_text(
          os.path.join(extra_dir, "custom", "flat_java.yaml"), java_rule
      )
      flat_generic = _write_text(
          os.path.join(extra_dir, "custom", "flat_generic.yaml"), generic_rule
      )
      flat_non_rule = _write_text(
          os.path.join(extra_dir, "custom", "ci_workflow.yml"),
          "name: CI\non: [push]\n",
      )
      single_py = _write_text(os.path.join(tmp_dir, "single_py.yaml"), py_rule)
      single_java = _write_text(
          os.path.join(tmp_dir, "single_java.yaml"), java_rule
      )

      selected_local, selected_remote, errors = select_extra_rule_configs(
          extra_rule_dirs=(extra_dir, single_py, single_java),
          extra_configs=("p/security-audit",),
          detected_languages=("python",),
          config_languages=(),
          has_scannable_files=True,
          repo_root=ws_dir,
      )
      self.assertEqual(errors, ())
      self.assertEqual(selected_remote, ("p/security-audit",))
      self.assertIn(os.path.abspath(os.path.join(extra_dir, "python")), selected_local)
      self.assertIn(os.path.abspath(os.path.join(extra_dir, "generic")), selected_local)
      self.assertIn(
          os.path.abspath(os.path.join(extra_dir, "rules", "mitl", "python")),
          selected_local,
      )
      self.assertIn(single_py, selected_local)
      self.assertNotIn(os.path.abspath(os.path.join(extra_dir, "java")), selected_local)
      self.assertNotIn(os.path.abspath(os.path.join(extra_dir, "go")), selected_local)
      self.assertNotIn(
          os.path.abspath(os.path.join(extra_dir, "terraform")), selected_local
      )
      self.assertNotIn(
          os.path.abspath(os.path.join(extra_dir, "rules", "mitl", "go")),
          selected_local,
      )
      self.assertFalse(any("mappings" in p for p in selected_local), selected_local)
      self.assertIn(flat_py, selected_local)
      self.assertIn(flat_generic, selected_local)
      self.assertNotIn(flat_java, selected_local)
      self.assertNotIn(flat_non_rule, selected_local)
      self.assertNotIn(single_java, selected_local)

      # Adding terraform config_languages unlocks the terraform subdirectory.
      selected_with_tf, _, tf_errors = select_extra_rule_configs(
          extra_rule_dirs=(extra_dir,),
          extra_configs=(),
          detected_languages=("python",),
          config_languages=("terraform",),
          has_scannable_files=True,
          repo_root=ws_dir,
      )
      self.assertEqual(tf_errors, ())
      self.assertIn(
          os.path.abspath(os.path.join(extra_dir, "terraform")), selected_with_tf
      )

  def test_missing_configured_rule_path_fails_closed_without_running_semgrep(
      self,
  ) -> None:
    """Missing extraRuleDirs or local extraConfigs path returns ERROR and never spawns semgrep."""
    from lib.guards.semgrep_guard import run_semgrep_scan

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws_dir = os.path.join(tmp_dir, "workspace")
      home_dir = os.path.join(tmp_dir, "home")
      os.makedirs(home_dir)
      _write_text(os.path.join(ws_dir, "app.py"), "x = 1\n")
      sentinel = os.path.join(tmp_dir, "semgrep_ran.txt")
      stub = _write_executable(
          os.path.join(ws_dir, ".venv", "bin", "semgrep"),
          f"#!{sys.executable}\nopen({sentinel!r}, 'w').write('ran')\n",
      )

      missing_dir = os.path.join(tmp_dir, "does-not-exist-rules")
      res_dir = run_semgrep_scan(
          ws_dir,
          repo_root=ws_dir,
          extra_rule_dirs=(missing_dir,),
          semgrep_path=stub,
          home_dir=home_dir,
          use_host_pool=False,
      )
      self.assertEqual(res_dir.status, "ERROR")
      self.assertTrue(
          any("does-not-exist-rules" in err for err in res_dir.errors),
          res_dir.errors,
      )
      self.assertFalse(os.path.exists(sentinel))

      res_cfg = run_semgrep_scan(
          ws_dir,
          repo_root=ws_dir,
          extra_configs=("./missing_local_pack.yaml",),
          semgrep_path=stub,
          home_dir=home_dir,
          use_host_pool=False,
      )
      self.assertEqual(res_cfg.status, "ERROR")
      self.assertTrue(
          any("missing_local_pack.yaml" in err for err in res_cfg.errors),
          res_cfg.errors,
      )
      self.assertFalse(os.path.exists(sentinel))

  def test_run_semgrep_scan_multi_tier_offline_default_vs_pro_registry_and_cli(
      self,
  ) -> None:
    """Verifies four-tier offline execution, SEMGREP_APP_TOKEN gating, --pro opt-in, and CLI config loading."""
    from lib.config.agent_paths import AgentPathRegistry
    from lib.guards.semgrep_guard import SemgrepCheckScript, run_semgrep_scan

    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "workspace")
      bundled_dir = os.path.join(tmp_dir, "bundled")
      extra_dir = os.path.join(tmp_dir, "extra_pack")
      profile = AgentPathRegistry(home_dir=home_dir).get_profile("gemini")

      _write_text(os.path.join(ws_dir, "py_svc", "app.py"), "x = 1\n")
      _write_text(os.path.join(ws_dir, "go_svc", "main.go"), "package main\n")

      py_yaml = (
          "rules:\n  - id: py-check\n    languages: [python]\n"
          "    severity: ERROR\n    message: bad\n    pattern: eval(...)\n"
      )
      go_yaml = (
          "rules:\n  - id: go-check\n    languages: [go]\n"
          "    severity: ERROR\n    message: bad\n    pattern: panic(...)\n"
      )
      proj_py = os.path.join(ws_dir, ".workflow", "rules", "python")
      user_py = os.path.join(profile.plugin_data_dir, "rules", "python")
      bundled_py = os.path.join(bundled_dir, "python")
      extra_py = os.path.join(extra_dir, "python")
      extra_go = os.path.join(extra_dir, "go")

      _write_text(os.path.join(proj_py, "SCAR-LOCAL-SEC-0001.yaml"), py_yaml)
      _write_text(os.path.join(user_py, "SCAR-USER-SEC-0001.yaml"), py_yaml)
      _write_text(os.path.join(bundled_py, "SCAR-LANG-PYTHON-SEC-0001.yaml"), py_yaml)
      _write_text(os.path.join(extra_py, "custom_py.yaml"), py_yaml)
      _write_text(os.path.join(extra_go, "custom_go.yaml"), go_yaml)

      log_path = os.path.join(tmp_dir, "calls.jsonl")
      stub = _write_executable(
          os.path.join(ws_dir, ".venv", "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, os, sys\n"
              f"with open({log_path!r}, 'a', encoding='utf-8') as fh:\n"
              "  fh.write(json.dumps({'argv': sys.argv[1:], "
              "'app_token': os.environ.get('SEMGREP_APP_TOKEN'), "
              "'other_secret': os.environ.get('OTHER_SECRET')}) + '\\n')\n"
              "print(json.dumps({'results': [], 'errors': []}))\n"
              "sys.exit(0)\n"
          ),
      )

      from lib.signal_trap import SignalTrap
      self.addCleanup(SignalTrap.reset_instance)
      base_env = {
          "HOME": home_dir,
          "WORKFLOW_LOCK_DIR": os.path.join(tmp_dir, "locks"),
          "PATH": os.environ.get("PATH", ""),
          "SEMGREP_APP_TOKEN": "pro-secret-token",
          "OTHER_SECRET": "must-never-leak",
      }

      # 1. Offline scan of py_svc/: loads all 4 Python tiers, excludes Go pack, strips SEMGREP_APP_TOKEN.
      res_offline = run_semgrep_scan(
          [os.path.join(ws_dir, "py_svc")],
          repo_root=ws_dir,
          rules_dir=bundled_dir,
          extra_rule_dirs=(extra_dir,),
          semgrep_path=stub,
          env=base_env,
          home_dir=home_dir,
          use_host_pool=False,
      )
      self.assertEqual(res_offline.status, "PASSED", res_offline.errors)
      self.assertFalse(res_offline.pro_enabled)
      self.assertEqual(res_offline.extra_configs, ())

      # 2. Offline scan of go_svc/: loads ONLY Go pack, excludes all Python packs.
      res_go = run_semgrep_scan(
          [os.path.join(ws_dir, "go_svc")],
          repo_root=ws_dir,
          rules_dir=bundled_dir,
          extra_rule_dirs=(extra_dir,),
          semgrep_path=stub,
          env=base_env,
          home_dir=home_dir,
          use_host_pool=False,
      )
      self.assertEqual(res_go.status, "PASSED", res_go.errors)

      # 3. Opt-in Pro + Registry scan: passes --pro, --config p/owasp-top-ten, and SEMGREP_APP_TOKEN.
      res_pro = run_semgrep_scan(
          [os.path.join(ws_dir, "py_svc")],
          repo_root=ws_dir,
          rules_dir=bundled_dir,
          extra_rule_dirs=(extra_dir,),
          extra_configs=("p/owasp-top-ten",),
          enable_pro=True,
          semgrep_path=stub,
          env=base_env,
          home_dir=home_dir,
          use_host_pool=False,
      )
      self.assertEqual(res_pro.status, "PASSED", res_pro.errors)
      self.assertTrue(res_pro.pro_enabled)
      self.assertEqual(res_pro.extra_configs, ("p/owasp-top-ten",))

      # 4. SemgrepCheckScript loads cascaded .workflow/config.json automatically and honors --no-config.
      _write_text(
          os.path.join(ws_dir, ".workflow", "config.json"),
          json.dumps(
              {
                  "semgrep": {
                      "extraRuleDirs": [extra_dir],
                      "extraConfigs": ["p/python"],
                      "enablePro": True,
                  }
              }
          ),
      )
      with mock.patch.dict(os.environ, base_env, clear=True):
        out_cli = io.StringIO()
        err_cli = io.StringIO()
        code_cli = SemgrepCheckScript().execute(
            ["--repo-root", ws_dir, "--rules-dir", bundled_dir, "--src-dir", "py_svc", "--json"],
            stdout=out_cli,
            stderr=err_cli,
        )
        self.assertEqual(code_cli, 0, err_cli.getvalue())
        cli_payload = json.loads(out_cli.getvalue())
        self.assertTrue(cli_payload["pro_enabled"])
        self.assertEqual(cli_payload["extra_configs"], ["p/python"])

        out_nocfg = io.StringIO()
        code_nocfg = SemgrepCheckScript().execute(
            [
                "--repo-root",
                ws_dir,
                "--rules-dir",
                bundled_dir,
                "--src-dir",
                "py_svc",
                "--no-config",
                "--json",
            ],
            stdout=out_nocfg,
            stderr=io.StringIO(),
        )
        self.assertEqual(code_nocfg, 0)
        nocfg_payload = json.loads(out_nocfg.getvalue())
        self.assertFalse(nocfg_payload["pro_enabled"])
        self.assertEqual(nocfg_payload["extra_configs"], [])

        # Missing --extra-rule-dir with --strict emits exit code 2.
        err_missing = io.StringIO()
        code_missing = SemgrepCheckScript().execute(
            [
                "--repo-root",
                ws_dir,
                "--rules-dir",
                bundled_dir,
                "--no-config",
                "--extra-rule-dir",
                os.path.join(tmp_dir, "missing_cli_dir"),
                "--strict",
            ],
            stdout=io.StringIO(),
            stderr=err_missing,
        )
        self.assertEqual(code_missing, 2)
        self.assertIn("missing_cli_dir", err_missing.getvalue())

      with open(log_path, "r", encoding="utf-8") as fh:
        calls = [json.loads(line) for line in fh if line.strip()]
      self.assertEqual(len(calls), 5)

      # Verify call 0 (offline py_svc): 4 Python packs, no Go pack, no --pro, no token.
      call0 = calls[0]
      self.assertNotIn("--pro", call0["argv"])
      self.assertIn("--metrics=off", call0["argv"])
      self.assertIn("--disable-version-check", call0["argv"])
      self.assertIsNone(call0["app_token"])
      self.assertIsNone(call0["other_secret"])
      for expected_pack in (proj_py, user_py, bundled_py, extra_py):
        self.assertIn(os.path.abspath(expected_pack), call0["argv"])
      self.assertNotIn(os.path.abspath(extra_go), call0["argv"])

      # Verify call 1 (offline go_svc): Go pack present, zero Python packs.
      call1 = calls[1]
      self.assertIn(os.path.abspath(extra_go), call1["argv"])
      self.assertNotIn(os.path.abspath(extra_py), call1["argv"])
      self.assertNotIn(os.path.abspath(proj_py), call1["argv"])

      # Verify call 2 (Pro + Registry): --pro, p/owasp-top-ten, and SEMGREP_APP_TOKEN forwarded; OTHER_SECRET still stripped.
      call2 = calls[2]
      self.assertIn("--pro", call2["argv"])
      self.assertIn("p/owasp-top-ten", call2["argv"])
      self.assertEqual(call2["app_token"], "pro-secret-token")
      self.assertIsNone(call2["other_secret"])

      # Verify call 3 (CLI with config): --pro and p/python.
      call3 = calls[3]
      self.assertIn("--pro", call3["argv"])
      self.assertIn("p/python", call3["argv"])

      # Verify call 4 (CLI with --no-config): no --pro and no p/python.
      call4 = calls[4]
      self.assertNotIn("--pro", call4["argv"])
      self.assertNotIn("p/python", call4["argv"])


class TestSemgrepLibraryDiscoveryAndConfigSaver(unittest.TestCase):
  """Slice 4: System Semgrep library discovery, atomic config writer, and CLI wrapper (GH-528)."""

  def test_discover_semgrep_libraries_finds_standard_layouts_and_marks_status(
      self,
  ) -> None:
    """Discovers cache, community, GitLab SAST, workspace, and env rule libraries while skipping junk."""
    from lib.guards.semgrep_discovery import discover_semgrep_libraries

    py_rule = (
        "rules:\n  - id: py-eval\n    languages: [python]\n"
        "    severity: ERROR\n    message: bad\n    pattern: eval(...)\n"
    )
    go_rule = (
        "rules:\n  - id: go-ssrf\n    languages: [go]\n"
        "    severity: ERROR\n    message: bad\n    pattern: http.Get(...)\n"
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "workspace")
      env_pack = os.path.join(tmp_dir, "custom_env_rules")
      os.makedirs(home_dir)
      os.makedirs(ws_dir)

      cache_dir = os.path.join(home_dir, ".semgrep", "cache")
      _write_text(os.path.join(cache_dir, "p_security_audit.yaml"), py_rule)

      community_dir = os.path.join(home_dir, "semgrep-rules")
      _write_text(os.path.join(community_dir, "python", "no-eval.yaml"), py_rule)
      _write_text(os.path.join(community_dir, "go", "no-ssrf.yaml"), go_rule)

      gitlab_dir = os.path.join(home_dir, "dev", "sast-rules")
      _write_text(
          os.path.join(gitlab_dir, "rules", "mitl", "python", "rule-exec.yml"),
          py_rule,
      )
      _write_text(
          os.path.join(gitlab_dir, "mappings", "eslint.yml"),
          "eslint:\n  mappings: []\n",
      )

      ws_semgrep = os.path.join(ws_dir, ".semgrep")
      _write_text(os.path.join(ws_semgrep, "team_rule.yaml"), py_rule)

      # Non-rule YAML directory should NOT be discovered.
      junk_dir = os.path.join(home_dir, "dev", "semgrep-rules-empty")
      _write_text(os.path.join(junk_dir, "ci.yml"), "name: CI\non: [push]\n")

      # Auto-discovered .workflow/rules/ tier should NOT be proposed as an extra dir.
      _write_text(
          os.path.join(ws_dir, ".workflow", "rules", "python", "local.yaml"),
          py_rule,
      )

      # Env-configured pack.
      _write_text(os.path.join(env_pack, "env_rule.yaml"), py_rule)

      # Pre-configure community_dir in .workflow/config.json so already_configured=True.
      _write_text(
          os.path.join(ws_dir, ".workflow", "config.json"),
          json.dumps({"semgrep": {"extraRuleDirs": [community_dir]}}),
      )

      found = discover_semgrep_libraries(
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=home_dir,
          env={"HOME": home_dir, "SEMGREP_RULES_DIR": env_pack},
          include_system_paths=False,
      )
      by_path = {lib.path: lib for lib in found}

      self.assertIn(os.path.abspath(cache_dir), by_path)
      self.assertEqual(by_path[os.path.abspath(cache_dir)].source, "semgrep-cache")

      self.assertIn(os.path.abspath(community_dir), by_path)
      comm_lib = by_path[os.path.abspath(community_dir)]
      self.assertEqual(comm_lib.layout, "language-partitioned")
      self.assertTrue(comm_lib.already_configured)
      self.assertGreaterEqual(comm_lib.rule_count, 2)
      self.assertIn("python", comm_lib.languages)
      self.assertIn("go", comm_lib.languages)

      self.assertIn(os.path.abspath(gitlab_dir), by_path)
      self.assertEqual(by_path[os.path.abspath(gitlab_dir)].layout, "gitlab-sast")
      self.assertFalse(by_path[os.path.abspath(gitlab_dir)].already_configured)

      self.assertIn(os.path.abspath(ws_semgrep), by_path)
      self.assertEqual(by_path[os.path.abspath(ws_semgrep)].source, "workspace")

      self.assertIn(os.path.abspath(env_pack), by_path)
      self.assertEqual(by_path[os.path.abspath(env_pack)].source, "env")

      self.assertNotIn(os.path.abspath(junk_dir), by_path)
      self.assertNotIn(
          os.path.abspath(os.path.join(ws_dir, ".workflow", "rules")), by_path
      )

  def test_save_semgrep_rule_dirs_writes_atomically_across_scopes(self) -> None:
    """save_semgrep_rule_dirs merges deduplicated paths into project-local, user-global, or both."""
    from lib.config.agent_paths import AgentPathRegistry
    from lib.guards.semgrep_discovery import save_semgrep_rule_dirs

    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "workspace")
      os.makedirs(home_dir)
      os.makedirs(ws_dir)

      proj_cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      _write_text(
          proj_cfg_path,
          json.dumps({"planning": {"bddMode": "adaptive"}, "semgrep": {"enablePro": True}}),
      )

      res_local = save_semgrep_rule_dirs(
          ["/opt/rules-a", "/opt/rules-b"],
          scope="project-local",
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=home_dir,
      )
      self.assertEqual(res_local["scope"], "project-local")
      self.assertEqual(res_local["updatedFiles"], [os.path.abspath(proj_cfg_path)])
      with open(proj_cfg_path, "r", encoding="utf-8") as fh:
        saved_local = json.load(fh)
      self.assertEqual(saved_local["planning"]["bddMode"], "adaptive")
      self.assertTrue(saved_local["semgrep"]["enablePro"])
      self.assertEqual(
          saved_local["semgrep"]["extraRuleDirs"], ["/opt/rules-a", "/opt/rules-b"]
      )

      # Second save deduplicates cleanly and writes both project-local and user-global.
      profile = AgentPathRegistry(home_dir=home_dir).get_profile("gemini")
      res_both = save_semgrep_rule_dirs(
          ["/opt/rules-b", "/opt/rules-c"],
          scope="both",
          workspace_dir=ws_dir,
          agent="gemini",
          home_dir=home_dir,
      )
      self.assertEqual(len(res_both["updatedFiles"]), 2)
      with open(proj_cfg_path, "r", encoding="utf-8") as fh:
        saved_local2 = json.load(fh)
      self.assertEqual(
          saved_local2["semgrep"]["extraRuleDirs"],
          ["/opt/rules-a", "/opt/rules-b", "/opt/rules-c"],
      )
      with open(profile.global_config_path, "r", encoding="utf-8") as fh:
        saved_global = json.load(fh)
      self.assertEqual(
          saved_global["semgrep"]["extraRuleDirs"],
          ["/opt/rules-b", "/opt/rules-c"],
      )

      with self.assertRaises(ValueError):
        save_semgrep_rule_dirs(["/opt/rules-a"], scope="invalid", workspace_dir=ws_dir)
      with self.assertRaises(ValueError):
        save_semgrep_rule_dirs(["/opt/rules-a"], scope="project-local", workspace_dir=None)
      with self.assertRaises(ValueError):
        save_semgrep_rule_dirs([], scope="user-global", home_dir=home_dir)

  def test_discover_semgrep_rules_cli_and_thin_wrapper_layer_separation(
      self,
  ) -> None:
    """Verifies SCAR-ARCH-0005 layer separation and DiscoverSemgrepRulesScript JSON discovery + --add."""
    from lib.guards.semgrep_discovery import DiscoverSemgrepRulesScript

    lib_path = os.path.join(REPO_ROOT, "lib", "guards", "semgrep_discovery.py")
    wrapper_path = os.path.join(REPO_ROOT, "scripts", "discover_semgrep_rules.py")
    with open(lib_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))
    with open(wrapper_path, "r", encoding="utf-8") as fh:
      wrapper_src = fh.read()
    self.assertIn("sys.exit(DiscoverSemgrepRulesScript().execute())", wrapper_src)

    py_rule = (
        "rules:\n  - id: py-eval\n    languages: [python]\n"
        "    severity: ERROR\n    message: bad\n    pattern: eval(...)\n"
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "workspace")
      pack_dir = os.path.join(home_dir, "semgrep-rules")
      _write_text(os.path.join(pack_dir, "python", "rule.yaml"), py_rule)
      os.makedirs(ws_dir)

      from lib.signal_trap import SignalTrap
      self.addCleanup(SignalTrap.reset_instance)
      with mock.patch.dict(
          os.environ,
          {
              "HOME": home_dir,
              "WORKFLOW_LOCK_DIR": os.path.join(tmp_dir, "locks"),
              "PATH": "",
          },
          clear=True,
      ):
        out_disc = io.StringIO()
        err_disc = io.StringIO()
        rc_disc = DiscoverSemgrepRulesScript().execute(
            ["--workspace-dir", ws_dir, "--no-system-paths", "--json"],
            stdout=out_disc,
            stderr=err_disc,
        )
        self.assertEqual(rc_disc, 0, err_disc.getvalue())
        disc_data = json.loads(out_disc.getvalue())
        self.assertEqual(len(disc_data["libraries"]), 1)
        self.assertEqual(disc_data["libraries"][0]["path"], os.path.abspath(pack_dir))

        out_add = io.StringIO()
        err_add = io.StringIO()
        rc_add = DiscoverSemgrepRulesScript().execute(
            [
                "--workspace-dir",
                ws_dir,
                "--add",
                pack_dir,
                "--scope",
                "project-local",
                "--json",
            ],
            stdout=out_add,
            stderr=err_add,
        )
        self.assertEqual(rc_add, 0, err_add.getvalue())
        add_data = json.loads(out_add.getvalue())
        self.assertEqual(add_data["status"], "SAVED")
        with open(
            os.path.join(ws_dir, ".workflow", "config.json"), "r", encoding="utf-8"
        ) as fh:
          saved = json.load(fh)
        self.assertEqual(
            saved["semgrep"]["extraRuleDirs"], [os.path.abspath(pack_dir)]
        )


class TestSemgrepDocumentationAndMakefileParity(unittest.TestCase):
  """Slice 5: Dedicated Semgrep guide, docs tree updates, trigger phrase, and Makefile wiring (GH-528)."""

  def _read(self, rel_path: str) -> str:
    """Reads a repository file as UTF-8 text."""
    with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
      return fh.read()

  def test_semgrep_doc_covers_all_layouts_sources_scoping_and_licensing(self) -> None:
    """docs/semgrep.md documents language scoping, 4 tiers, all standard layouts/sources, and discovery."""
    from lib.docgen import check_markdown_links

    semgrep_doc = self._read("docs/semgrep.md")
    for token in (
        ".workflow/rules",
        "plugin_data/makeflow/rules",
        "extraRuleDirs",
        "extraConfigs",
        "enablePro",
        "languages:",
        "paths.include",
        "paths.exclude",
        "generic",
        "regex",
        "Semgrep Community Edition",
        "semgrep-rules",
        "Semgrep Registry",
        "~/.semgrep/cache",
        "Semgrep Pro",
        "--pro",
        "SEMGREP_APP_TOKEN",
        "Trail of Bits",
        "sast-rules",
        "OWASP",
        "MIT",
        "scripts/discover_semgrep_rules.py",
        "Please add my semgrep libraries to makeflow-skill config",
        "semgrep.jobs",
        "semgrep.maxConcurrentRuns",
        "semgrep.ruleTimeoutSeconds",
        "semgrep.lockWaitSeconds",
        "MAKEFLOW_SEMGREP_JOBS",
        "MAKEFLOW_SEMGREP_MAX_CONCURRENT",
        "MAKEFLOW_SEMGREP_RULE_TIMEOUT",
        "pools/semgrep",
    ):
      self.assertIn(token, semgrep_doc, f"docs/semgrep.md missing '{token}'")

    issues = check_markdown_links(
        REPO_ROOT,
        [
            "README.md",
            "docs/index.md",
            "docs/semgrep.md",
            "docs/configuration.md",
            "docs/polyglot.md",
        ],
    )
    self.assertEqual(issues, [], "\n".join(issues))

  def test_readme_docs_references_agents_and_makefile_wire_semgrep_config_and_discovery(
      self,
  ) -> None:
    """README, docs/index, docs/configuration, docs/polyglot, ref 13, AGENTS.md, and Makefile stay aligned."""
    readme = self._read("README.md")
    self.assertLessEqual(len(readme.splitlines()), 200)
    self.assertIn("docs/semgrep.md", readme)
    self.assertIn("Please add my semgrep libraries to makeflow-skill config", readme)

    docs_index = self._read("docs/index.md")
    self.assertIn("semgrep.md", docs_index)

    docs_cfg = self._read("docs/configuration.md")
    for tok in (
        "semgrep.md",
        "extraRuleDirs",
        "extraConfigs",
        "enablePro",
        "MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS",
        "MAKEFILE_WORKFLOW_SEMGREP_EXTRA_CONFIGS",
        "MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO",
        "MAKEFLOW_SEMGREP_JOBS",
        "MAKEFLOW_SEMGREP_MAX_CONCURRENT",
        "MAKEFLOW_SEMGREP_RULE_TIMEOUT",
        "MAKEFLOW_SEMGREP_LOCK_WAIT",
        "MAKEFLOW_TEST_JOBS",
        "MAKEFLOW_TEST_HOST_MAX_WORKERS",
        "hostMaxWorkers",
        "ruleTimeoutSeconds",
        "lockWaitSeconds",
        "maxConcurrentRuns",
    ):
      self.assertIn(tok, docs_cfg, f"docs/configuration.md missing '{tok}'")

    docs_poly = self._read("docs/polyglot.md")
    self.assertIn("semgrep.md", docs_poly)

    ref13 = self._read(
        "skills/makeflow/references/13_configuration_and_user_preferences.md"
    )
    for tok in (
        "extraRuleDirs",
        "extraConfigs",
        "enablePro",
        "MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS",
        "MAKEFILE_WORKFLOW_SEMGREP_EXTRA_CONFIGS",
        "MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO",
        "MAKEFLOW_SEMGREP_JOBS",
        "MAKEFLOW_SEMGREP_MAX_CONCURRENT",
        "MAKEFLOW_SEMGREP_RULE_TIMEOUT",
        "MAKEFLOW_SEMGREP_LOCK_WAIT",
        "MAKEFLOW_TEST_JOBS",
        "MAKEFLOW_TEST_HOST_MAX_WORKERS",
        "testing.jobs",
        "testing.hostMaxWorkers",
        "semgrep.jobs",
        "semgrep.maxConcurrentRuns",
        "semgrep.ruleTimeoutSeconds",
        "semgrep.lockWaitSeconds",
        "scripts/discover_semgrep_rules.py",
        "Please add my semgrep libraries to makeflow-skill config",
    ):
      self.assertIn(tok, ref13, f"ref 13 missing '{tok}'")

    agents_md = self._read("rules/AGENTS.md")
    self.assertLessEqual(len(agents_md.encode("utf-8")), 24000)
    self.assertIn("Please add my semgrep libraries to makeflow-skill config", agents_md)
    self.assertIn("scripts/discover_semgrep_rules.py", agents_md)

    makefile_text = self._read("Makefile")
    self.assertIn("test_semgrep_user_rules.py", makefile_text)


class TestRound1BlockerAndNboRegressions(unittest.TestCase):
  """Regression tests for Round 1 BLOCKER-1 through BLOCKER-3 and NBO-1 through NBO-4 (GH-528)."""

  def test_blocker1_zero_dependency_fallback_filters_non_rule_yaml_and_disjoint_languages(
      self,
  ) -> None:
    """BLOCKER-1: Without ruamel.yaml/PyYAML, extract_rule_file_languages and select_extra_rule_configs reject non-rule YAMLs and disjoint languages."""
    from lib.guards import semgrep_rules
    from lib.guards.semgrep_guard import select_extra_rule_configs
    from lib.guards.semgrep_rules import YamlParserUnavailableError, extract_rule_file_languages

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws_dir = os.path.join(tmp_dir, "workspace")
      extra_dir = os.path.join(tmp_dir, "extra")
      os.makedirs(ws_dir)

      quoted_inline = _write_text(
          os.path.join(extra_dir, "custom", "quoted_py.yaml"),
          (
              "rules:\n"
              "  - id: py-quoted\n"
              "    languages: ['python', \"bash\"]\n"
              "    severity: ERROR\n"
              "    message: bad\n"
              "    pattern: eval(...)\n"
          ),
      )
      quoted_block_java = _write_text(
          os.path.join(extra_dir, "custom", "quoted_java.yaml"),
          (
              "rules:\n"
              "  - id: java-quoted\n"
              "    languages:\n"
              "      - 'java'\n"
              "    severity: ERROR\n"
              "    message: bad\n"
              "    pattern: Runtime.getRuntime().exec(...)\n"
          ),
      )
      empty_langs = _write_text(
          os.path.join(extra_dir, "custom", "empty_langs.yaml"),
          (
              "rules:\n"
              "  - id: broken-empty\n"
              "    languages: []\n"
              "    severity: ERROR\n"
              "    message: bad\n"
              "    pattern: eval(...)\n"
          ),
      )
      precommit = _write_text(
          os.path.join(extra_dir, ".pre-commit-config.yaml"),
          "repos:\n  - repo: https://github.com/pre-commit/pre-commit-hooks\n",
      )
      stats_yml = _write_text(
          os.path.join(extra_dir, "stats", "summary.yml"),
          "total_rules: 42\n",
      )
      # File > 65536 bytes with a second rule declaring go past 64 KB.
      padding = "# " + ("x" * 70000) + "\n"
      large_bundle = _write_text(
          os.path.join(tmp_dir, "large_bundle.yaml"),
          (
              "rules:\n"
              "  - id: r1\n"
              "    languages: [python]\n"
              "    severity: ERROR\n"
              "    message: first\n"
              "    pattern: eval(...)\n"
              + padding
              + "  - id: r2\n"
              "    languages: ['go']\n"
              "    severity: ERROR\n"
              "    message: second\n"
              "    pattern: panic(...)\n"
          ),
      )

      with (
          mock.patch.object(semgrep_rules, "detect_yaml_parser", return_value=None),
          mock.patch.object(
              semgrep_rules,
              "load_yaml_document",
              side_effect=YamlParserUnavailableError("no yaml parser"),
          ),
      ):
        self.assertEqual(
            extract_rule_file_languages(quoted_inline), ("bash", "python")
        )
        self.assertEqual(
            extract_rule_file_languages(quoted_block_java), ("java",)
        )
        self.assertIsNone(extract_rule_file_languages(empty_langs))
        self.assertIsNone(extract_rule_file_languages(precommit))
        self.assertEqual(
            extract_rule_file_languages(large_bundle), ("go", "python")
        )

        selected_local, _, errors = select_extra_rule_configs(
            extra_rule_dirs=(extra_dir,),
            extra_configs=(),
            detected_languages=("python",),
            config_languages=(),
            has_scannable_files=True,
            repo_root=ws_dir,
        )
        self.assertEqual(errors, ())
        self.assertIn(quoted_inline, selected_local)
        self.assertNotIn(quoted_block_java, selected_local)
        self.assertNotIn(empty_langs, selected_local)
        self.assertNotIn(precommit, selected_local)
        self.assertNotIn(stats_yml, selected_local)

  def test_blocker2_discover_cli_add_uses_workspace_dir_and_preserves_tokens(
      self,
  ) -> None:
    """BLOCKER-2: DiscoverSemgrepRulesScript --add resolves relative paths against workspace_dir and preserves Makeflow tokens."""
    from lib.guards.semgrep_discovery import DiscoverSemgrepRulesScript

    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "target_workspace")
      other_cwd = os.path.join(tmp_dir, "unrelated_cwd")
      os.makedirs(home_dir)
      os.makedirs(ws_dir)
      os.makedirs(other_cwd)

      with (
          mock.patch.dict(os.environ, {"HOME": home_dir, "PATH": ""}, clear=True),
          mock.patch("os.getcwd", return_value=other_cwd),
      ):
        out = io.StringIO()
        err = io.StringIO()
        rc = DiscoverSemgrepRulesScript().execute(
            [
                "--workspace-dir",
                ws_dir,
                "--add",
                ".semgrep",
                "--add",
                "{workspace}/team-rules",
                "--add",
                "{agent_data}/rules",
                "--add",
                "{plugin_root}/custom",
                "--scope",
                "project-local",
                "--json",
            ],
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc, 0, err.getvalue())

      with open(
          os.path.join(ws_dir, ".workflow", "config.json"), "r", encoding="utf-8"
      ) as fh:
        saved = json.load(fh)
      self.assertEqual(
          saved["semgrep"]["extraRuleDirs"],
          [
              os.path.abspath(os.path.join(ws_dir, ".semgrep")),
              "{workspace}/team-rules",
              "{agent_data}/rules",
              "{plugin_root}/custom",
          ],
      )

  def test_blocker3_explicit_languages_override_excludes_config_and_implicit_generic(
      self,
  ) -> None:
    """BLOCKER-3: Explicit languages override excludes implicit config/IaC and generic packs, and languages=() returns NO_MATCHING_RULES."""
    from lib.guards.semgrep_guard import run_semgrep_scan

    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "workspace")
      extra_dir = os.path.join(tmp_dir, "extra_pack")
      bundled_dir = os.path.join(tmp_dir, "bundled")
      os.makedirs(home_dir)

      _write_text(os.path.join(ws_dir, "app.py"), "x = 1\n")
      _write_text(os.path.join(ws_dir, "Dockerfile"), "FROM python:3.12\n")
      _write_text(os.path.join(ws_dir, "main.tf"), 'resource "a" "b" {}\n')

      py_yaml = (
          "rules:\n  - id: py-r\n    languages: [python]\n"
          "    severity: ERROR\n    message: bad\n    pattern: eval(...)\n"
      )
      tf_yaml = (
          "rules:\n  - id: tf-r\n    languages: [terraform]\n"
          "    severity: WARNING\n    message: bad\n    pattern: acl = \"public-read\"\n"
      )
      docker_yaml = (
          "rules:\n  - id: dk-r\n    languages: [dockerfile]\n"
          "    severity: WARNING\n    message: bad\n    pattern: USER root\n"
      )
      gen_yaml = (
          "rules:\n  - id: gen-r\n    languages: [generic]\n"
          "    severity: ERROR\n    message: bad\n    pattern-regex: 'SECRET'\n"
      )
      _write_text(os.path.join(bundled_dir, "python", "p.yaml"), py_yaml)
      _write_text(os.path.join(ws_dir, ".workflow", "rules", "universal", "u.yaml"), gen_yaml)
      _write_text(os.path.join(extra_dir, "python", "ep.yaml"), py_yaml)
      _write_text(os.path.join(extra_dir, "terraform", "et.yaml"), tf_yaml)
      _write_text(os.path.join(extra_dir, "dockerfile", "ed.yaml"), docker_yaml)
      _write_text(os.path.join(extra_dir, "generic", "eg.yaml"), gen_yaml)

      stub = _write_executable(
          os.path.join(ws_dir, ".venv", "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json\n"
              "print(json.dumps({'results': [], 'errors': []}))\n"
          ),
      )

      # Explicit languages=('python',) excludes terraform, dockerfile, generic, and universal.
      res_py = run_semgrep_scan(
          ws_dir,
          repo_root=ws_dir,
          rules_dir=bundled_dir,
          languages=("python",),
          extra_rule_dirs=(extra_dir,),
          semgrep_path=stub,
          home_dir=home_dir,
          use_host_pool=False,
      )
      self.assertEqual(res_py.status, "PASSED", res_py.errors)
      self.assertIn(os.path.abspath(os.path.join(extra_dir, "python")), res_py.rule_packs)
      self.assertNotIn(os.path.abspath(os.path.join(extra_dir, "terraform")), res_py.rule_packs)
      self.assertNotIn(os.path.abspath(os.path.join(extra_dir, "dockerfile")), res_py.rule_packs)
      self.assertNotIn(os.path.abspath(os.path.join(extra_dir, "generic")), res_py.rule_packs)
      self.assertNotIn(
          os.path.abspath(os.path.join(ws_dir, ".workflow", "rules", "universal")),
          res_py.rule_packs,
      )

      # Explicit languages=() returns NO_MATCHING_RULES even with generic/universal and IaC files.
      res_empty = run_semgrep_scan(
          ws_dir,
          repo_root=ws_dir,
          rules_dir=bundled_dir,
          languages=(),
          extra_rule_dirs=(extra_dir,),
          semgrep_path=stub,
          home_dir=home_dir,
          use_host_pool=False,
      )
      self.assertEqual(res_empty.status, "NO_MATCHING_RULES")
      self.assertEqual(res_empty.rule_packs, ())

      # Explicit languages=('generic',) includes generic/universal packs and excludes python/terraform.
      res_gen = run_semgrep_scan(
          ws_dir,
          repo_root=ws_dir,
          rules_dir=bundled_dir,
          languages=("generic",),
          extra_rule_dirs=(extra_dir,),
          semgrep_path=stub,
          home_dir=home_dir,
          use_host_pool=False,
      )
      self.assertEqual(res_gen.status, "PASSED", res_gen.errors)
      self.assertIn(os.path.abspath(os.path.join(extra_dir, "generic")), res_gen.rule_packs)
      self.assertIn(
          os.path.abspath(os.path.join(ws_dir, ".workflow", "rules", "universal")),
          res_gen.rule_packs,
      )
      self.assertNotIn(os.path.abspath(os.path.join(extra_dir, "python")), res_gen.rule_packs)

  def test_nbo1_nbo2_nbo4_banner_modes_malformed_json_and_real_offline_semgrep(
      self,
  ) -> None:
    """NBO-1/2/4: Dynamic PASSED banner mode, uppercase .YAML dir check, malformed JSON rejection, and gated real offline semgrep scan."""
    from lib.guards.semgrep_discovery import save_semgrep_rule_dirs
    from lib.guards.semgrep_guard import (
        SemgrepCheckScript,
        run_semgrep_scan,
        select_extra_rule_configs,
    )
    from lib.optional_tools import find_optional_tool

    with tempfile.TemporaryDirectory() as tmp_dir:
      home_dir = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "workspace")
      extra_dir = os.path.join(tmp_dir, "extra")
      os.makedirs(home_dir)
      os.makedirs(ws_dir)

      # NBO-4: save_semgrep_rule_dirs rejects malformed JSON and non-object JSON.
      bad_json_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      _write_text(bad_json_cfg, "{broken json")
      with self.assertRaises(json.JSONDecodeError):
        save_semgrep_rule_dirs(
            ["/opt/rules"], scope="project-local", workspace_dir=ws_dir, home_dir=home_dir
        )
      _write_text(bad_json_cfg, "[1, 2, 3]\n")
      with self.assertRaises(ValueError):
        save_semgrep_rule_dirs(
            ["/opt/rules"], scope="project-local", workspace_dir=ws_dir, home_dir=home_dir
        )
      os.remove(bad_json_cfg)

      # NBO-2: uppercase .YAML extension inside a language subdirectory is detected.
      _write_text(
          os.path.join(extra_dir, "python", "UPPER.YAML"),
          (
              "rules:\n  - id: py-upper\n    languages: [python]\n"
              "    severity: ERROR\n    message: Avoid custom_danger\n"
              "    pattern: custom_danger(...)\n"
          ),
      )
      sel_upper, _, upper_errs = select_extra_rule_configs(
          extra_rule_dirs=(extra_dir,),
          extra_configs=(),
          detected_languages=("python",),
          repo_root=ws_dir,
      )
      self.assertEqual(upper_errs, ())
      self.assertIn(os.path.abspath(os.path.join(extra_dir, "python")), sel_upper)

      # NBO-1: PASSED banner reports pro/online, online, and generic/config accurately.
      _write_text(os.path.join(ws_dir, "notes.txt"), "clean text\n")
      _write_text(
          os.path.join(extra_dir, "generic", "secret.yaml"),
          (
              "rules:\n  - id: gen-secret\n    languages: [generic]\n"
              "    severity: ERROR\n    message: Avoid hardcoded secret\n"
              "    pattern-regex: 'HARDCODED_SUPER_SECRET'\n"
          ),
      )
      stub = _write_executable(
          os.path.join(ws_dir, ".venv", "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json\n"
              "print(json.dumps({'results': [], 'errors': []}))\n"
          ),
      )
      from lib.signal_trap import SignalTrap
      self.addCleanup(SignalTrap.reset_instance)
      with mock.patch.dict(
          os.environ,
          {
              "HOME": home_dir,
              "WORKFLOW_LOCK_DIR": os.path.join(tmp_dir, "locks"),
              "PATH": "",
          },
          clear=True,
      ):
        out_gen = io.StringIO()
        rc_gen = SemgrepCheckScript().execute(
            [
                "--repo-root",
                ws_dir,
                "--no-config",
                "--extra-rule-dir",
                extra_dir,
            ],
            stdout=out_gen,
            stderr=io.StringIO(),
        )
        self.assertEqual(rc_gen, 0)
        self.assertIn("(offline, languages: generic/config)", out_gen.getvalue())

        out_pro = io.StringIO()
        rc_pro = SemgrepCheckScript().execute(
            [
                "--repo-root",
                ws_dir,
                "--no-config",
                "--extra-rule-dir",
                extra_dir,
                "--pro",
            ],
            stdout=out_pro,
            stderr=io.StringIO(),
        )
        self.assertEqual(rc_pro, 0)
        self.assertIn("(pro/online, languages: generic/config)", out_pro.getvalue())

        out_online = io.StringIO()
        rc_online = SemgrepCheckScript().execute(
            [
                "--repo-root",
                ws_dir,
                "--no-config",
                "--extra-config",
                "p/security-audit",
            ],
            stdout=out_online,
            stderr=io.StringIO(),
        )
        self.assertEqual(rc_online, 0)
        self.assertIn("(online, languages: generic/config)", out_online.getvalue())

      os.remove(stub)

      # NBO-4: Gated real offline semgrep integration test when semgrep is installed.
      real_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
      if real_semgrep:
        real_ws = os.path.join(tmp_dir, "real_ws")
        real_extra = os.path.join(tmp_dir, "real_extra")
        _write_text(os.path.join(real_ws, "bad.py"), "custom_danger(1)\n")
        _write_text(os.path.join(real_ws, "secret.txt"), "HARDCODED_SUPER_SECRET=1\n")
        _write_text(
            os.path.join(real_extra, "python", "custom_py.yaml"),
            (
                "rules:\n  - id: custom-py-danger\n    languages: [python]\n"
                "    severity: ERROR\n    message: Avoid custom_danger\n"
                "    pattern: custom_danger(...)\n"
            ),
        )
        _write_text(
            os.path.join(real_extra, "java", "custom_java.yaml"),
            (
                "rules:\n  - id: custom-java-only\n    languages: [java]\n"
                "    severity: ERROR\n    message: Java only\n"
                "    pattern: Runtime.getRuntime().exec(...)\n"
            ),
        )
        _write_text(
            os.path.join(real_ws, ".workflow", "rules", "universal", "SCAR-LOCAL-SEC-0001.yaml"),
            (
                "rules:\n  - id: SCAR-LOCAL-SEC-0001\n    languages: [generic]\n"
                "    severity: ERROR\n    message: Avoid hardcoded secret\n"
                "    pattern-regex: 'HARDCODED_SUPER_SECRET'\n"
            ),
        )
        live_bad = run_semgrep_scan(
            real_ws,
            repo_root=real_ws,
            rules_dir=os.path.join(tmp_dir, "empty_bundled"),
            extra_rule_dirs=(real_extra,),
            semgrep_path=real_semgrep,
            home_dir=home_dir,
        )
        self.assertEqual(live_bad.status, "VIOLATIONS", live_bad.errors)
        found_ids = {f.rule_id for f in live_bad.findings}
        self.assertTrue(
            any("custom-py-danger" in rid for rid in found_ids), found_ids
        )
        self.assertTrue(
            any("SCAR-LOCAL-SEC-0001" in rid for rid in found_ids), found_ids
        )
        self.assertFalse(
            any("custom-java-only" in rid for rid in found_ids), found_ids
        )
        self.assertNotIn(
            os.path.abspath(os.path.join(real_extra, "java")), live_bad.rule_packs
        )

        # Clean files pass cleanly offline.
        _write_text(os.path.join(real_ws, "bad.py"), "safe_call(1)\n")
        _write_text(os.path.join(real_ws, "secret.txt"), "safe_value=1\n")
        live_ok = run_semgrep_scan(
            real_ws,
            repo_root=real_ws,
            rules_dir=os.path.join(tmp_dir, "empty_bundled"),
            extra_rule_dirs=(real_extra,),
            semgrep_path=real_semgrep,
            home_dir=home_dir,
        )
        self.assertEqual(live_ok.status, "PASSED", live_ok.errors)


if __name__ == "__main__":
  unittest.main()

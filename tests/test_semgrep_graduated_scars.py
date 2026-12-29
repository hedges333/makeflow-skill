#!/usr/bin/env python3
"""Hermetic unit and boundary tests for Semgrep graduated-scar infrastructure (GH-525)."""

import io
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

_MODULE_HOST_LOCK_TMPDIR = None
_MODULE_HOST_LOCK_PATCH = None


def setUpModule() -> None:
  """Isolates WORKFLOW_HOST_LOCK_DIR per test module run (GH-705, SCAR-TEST-0045)."""
  global _MODULE_HOST_LOCK_TMPDIR, _MODULE_HOST_LOCK_PATCH
  _MODULE_HOST_LOCK_TMPDIR = tempfile.TemporaryDirectory(
      prefix="makeflow-sg-host-lock-"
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


def _load_makeflow_mcp_server():
  """Loads repository ``mcp/server.py`` directly without PyPI ``mcp`` shadowing."""
  import importlib.util

  server_path = os.path.join(REPO_ROOT, "mcp", "server.py")
  spec = importlib.util.spec_from_file_location(
      "makeflow_mcp_server_under_test", server_path
  )
  assert spec is not None and spec.loader is not None
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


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


class TestOptionalToolsAndSessionStart(unittest.TestCase):
  """Slice 1: Zero-subprocess optional tool discovery and SessionStart UX (GH-525)."""

  def test_find_optional_tool_prefers_local_venv_over_path_and_honors_force_env(
      self,
  ) -> None:
    """find_optional_tool checks <repo>/.venv/bin before PATH and honors force-missing env."""
    from lib.optional_tools import (
        detect_missing_scar_enforcers,
        find_optional_tool,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      venv_semgrep = _write_executable(
          os.path.join(tmp_dir, ".venv", "bin", "semgrep"),
          "#!/bin/sh\nexit 0\n",
      )
      path_dir = os.path.join(tmp_dir, "bin")
      path_semgrep = _write_executable(
          os.path.join(path_dir, "semgrep"),
          "#!/bin/sh\nexit 0\n",
      )

      env = {"PATH": path_dir}
      self.assertEqual(
          find_optional_tool("semgrep", repo_root=tmp_dir, env=env),
          venv_semgrep,
      )
      self.assertEqual(
          detect_missing_scar_enforcers(repo_root=tmp_dir, env=env),
          (),
      )

      os.remove(venv_semgrep)
      self.assertEqual(
          find_optional_tool("semgrep", repo_root=tmp_dir, env=env),
          path_semgrep,
      )

      forced_env = {"PATH": path_dir, "MAKEFLOW_FORCE_NO_SEMGREP": "1"}
      self.assertIsNone(
          find_optional_tool("semgrep", repo_root=tmp_dir, env=forced_env)
      )
      self.assertEqual(
          detect_missing_scar_enforcers(repo_root=tmp_dir, env=forced_env),
          ("semgrep",),
      )

      empty_env = {"PATH": ""}
      self.assertIsNone(
          find_optional_tool("semgrep", repo_root=tmp_dir, env=empty_env)
      )
      self.assertEqual(
          detect_missing_scar_enforcers(repo_root=tmp_dir, env=empty_env),
          ("semgrep",),
      )

  def test_install_instructions_cover_platform_default_and_local_venv(
      self,
  ) -> None:
    """Install guidance includes macOS brew, Linux pipx/uv, local .venv, and make setup-venv."""
    from lib.optional_tools import format_tool_install_instructions

    mac_semgrep = format_tool_install_instructions(
        "semgrep", platform_name="darwin", is_makeflow_checkout=False
    )
    self.assertIn("brew install semgrep", mac_semgrep)
    self.assertIn("python3 -m venv .venv", mac_semgrep)
    self.assertIn(".venv/bin/pip install --upgrade semgrep", mac_semgrep)
    self.assertNotIn("make setup-venv", mac_semgrep)

    linux_semgrep = format_tool_install_instructions(
        "semgrep", platform_name="linux", is_makeflow_checkout=True
    )
    self.assertIn("pipx install semgrep", linux_semgrep)
    self.assertIn("uv tool install semgrep", linux_semgrep)
    self.assertIn(".venv/bin/pip install --upgrade semgrep", linux_semgrep)
    self.assertIn("make setup-venv", linux_semgrep)

    linux_ruff = format_tool_install_instructions(
        "ruff", platform_name="linux", is_makeflow_checkout=True
    )
    self.assertIn("pipx install ruff", linux_ruff)
    self.assertIn(".venv/bin/pip install --upgrade ruff", linux_ruff)
    self.assertIn("make setup-venv", linux_ruff)

  def test_build_optional_tools_warning_is_silent_when_tools_present_and_detailed_when_missing(
      self,
  ) -> None:
    """Emits zero noise when all relevant tools exist, and reports fallbacks and installs when absent."""
    from lib.optional_tools import build_optional_tools_warning

    with tempfile.TemporaryDirectory() as tmp_dir:
      path_dir = os.path.join(tmp_dir, "bin")
      _write_executable(os.path.join(path_dir, "semgrep"), "#!/bin/sh\nexit 0\n")
      _write_executable(os.path.join(path_dir, "ruff"), "#!/bin/sh\nexit 0\n")

      # All core tools present in a workspace without .sh files -> silent.
      self.assertIsNone(
          build_optional_tools_warning(
              workspace_root=tmp_dir,
              env={"PATH": path_dir},
              platform_name="linux",
          )
      )

      # Adding a shell script activates contextual shellcheck check when missing.
      _write_text(os.path.join(tmp_dir, "deploy.sh"), "#!/usr/bin/env bash\n")
      shell_warn = build_optional_tools_warning(
          workspace_root=tmp_dir,
          env={"PATH": path_dir},
          platform_name="linux",
      )
      self.assertIsNotNone(shell_warn)
      assert shell_warn is not None
      self.assertIn("shellcheck", shell_warn)
      self.assertNotIn("semgrep", shell_warn)
      self.assertNotIn("ruff", shell_warn)
      self.assertNotIn("None", shell_warn)

      # Missing semgrep and ruff in a non-Makeflow checkout -> both listed with fallbacks.
      missing_warn = build_optional_tools_warning(
          workspace_root=tmp_dir,
          env={"PATH": ""},
          platform_name="darwin",
      )
      self.assertIsNotNone(missing_warn)
      assert missing_warn is not None
      self.assertIn("semgrep", missing_warn)
      self.assertIn("ruff", missing_warn)
      self.assertIn("prose scars", missing_warn)
      self.assertIn("brew install semgrep", missing_warn)
      self.assertIn("python3 -m venv .venv", missing_warn)
      self.assertNotIn("None", missing_warn)

  def test_session_start_surfaces_missing_optional_tools_without_subprocesses(
      self,
  ) -> None:
    """SessionStart warns about missing optional tools with zero subprocess calls and stays silent when installed."""
    from lib.session_start import SessionStartScript

    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      clean_env = {"HOME": fake_home, "PATH": ""}
      payload_str = json.dumps({"workspacePaths": [ws_dir]})

      with (
          mock.patch.dict(os.environ, clean_env, clear=True),
          mock.patch("lib.session_start.resolve_gnu_make", return_value="/usr/bin/make"),
          mock.patch(
              "lib.session_start.refresh_state_makefile_if_ignored",
              return_value=False,
          ),
          mock.patch("subprocess.run") as mock_subp,
      ):
        out_missing = io.StringIO()
        code_missing = SessionStartScript().execute(
            args=[],
            stdout=out_missing,
            stderr=io.StringIO(),
            stdin=io.StringIO(payload_str),
        )
        self.assertEqual(code_missing, 0)
        mock_subp.assert_not_called()
        data_missing = json.loads(out_missing.getvalue())
        msg_missing = data_missing["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Optional static-analysis tools missing", msg_missing)
        self.assertIn("semgrep", msg_missing)
        self.assertIn("ruff", msg_missing)
        self.assertIn("prose scars", msg_missing)
        self.assertIn("python3 -m venv .venv", msg_missing)
        self.assertNotIn("None", msg_missing)

      # Populate .venv/bin/semgrep and .venv/bin/ruff -> SessionStart emits zero optional-tool noise.
      _write_executable(
          os.path.join(ws_dir, ".venv", "bin", "semgrep"),
          "#!/bin/sh\nexit 0\n",
      )
      _write_executable(
          os.path.join(ws_dir, ".venv", "bin", "ruff"),
          "#!/bin/sh\nexit 0\n",
      )
      with (
          mock.patch.dict(os.environ, clean_env, clear=True),
          mock.patch("lib.session_start.resolve_gnu_make", return_value="/usr/bin/make"),
          mock.patch(
              "lib.session_start.refresh_state_makefile_if_ignored",
              return_value=False,
          ),
          mock.patch("subprocess.run") as mock_subp_ok,
      ):
        out_present = io.StringIO()
        code_present = SessionStartScript().execute(
            args=[],
            stdout=out_present,
            stderr=io.StringIO(),
            stdin=io.StringIO(payload_str),
        )
        self.assertEqual(code_present, 0)
        mock_subp_ok.assert_not_called()
        data_present = json.loads(out_present.getvalue())
        msg_present = data_present["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertNotIn("Optional static-analysis tools missing", msg_present)


class TestSemgrepRuleDirectoryAndValidator(unittest.TestCase):
  """Slice 2: Canonical Semgrep rule YAML parser, MIT policy, and scar parity validator (GH-525)."""

  def test_bundled_seed_rules_validate_cleanly_with_yaml_library(
      self,
  ) -> None:
    """Bundled seed rules parse via ruamel.yaml or PyYAML and pass full validation."""
    from lib.guards.semgrep_rules import (
        DEFAULT_RULES_DIR,
        detect_yaml_parser,
        discover_semgrep_rule_files,
        load_yaml_document,
        validate_semgrep_rules,
    )

    rule_files = discover_semgrep_rule_files(DEFAULT_RULES_DIR)
    rel_files = [
        os.path.relpath(path, DEFAULT_RULES_DIR).replace(os.sep, "/")
        for path in rule_files
    ]
    self.assertIn("python/SCAR-LANG-PYTHON-SEC-0001.yaml", rel_files)
    self.assertIn("python/SCAR-LANG-PYTHON-DATA-0005.yaml", rel_files)
    self.assertIn("python/SCAR-LANG-PYTHON-ERR-0002.yaml", rel_files)
    self.assertIn("python/SCAR-LANG-PYTHON-SYS-0002.yaml", rel_files)
    self.assertIn("python/SCAR-LANG-PYTHON-TIME-0001.yaml", rel_files)
    self.assertIn("bash/SCAR-LANG-BASH-SEC-0001.yaml", rel_files)
    self.assertIn("bash/SCAR-SH-0024.yaml", rel_files)

    backend = detect_yaml_parser()
    if backend is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    for rule_path in rule_files:
      with open(rule_path, "r", encoding="utf-8") as handle:
        raw_text = handle.read()
      doc = load_yaml_document(raw_text)
      self.assertIsInstance(doc.get("rules"), list)
      self.assertGreaterEqual(len(doc["rules"]), 1)

    result = validate_semgrep_rules(
        rules_dir=DEFAULT_RULES_DIR,
        repo_root=REPO_ROOT,
    )
    self.assertFalse(result.skipped, result.skipped_reason)
    self.assertIn(result.parser_backend, ("ruamel.yaml", "pyyaml"))
    self.assertTrue(result.ok, result.errors)
    self.assertGreaterEqual(len(result.rules), 7)
    by_scar = {entry.scar_id: entry for entry in result.rules}
    for expected_id in (
        "SCAR-LANG-PYTHON-SEC-0001",
        "SCAR-LANG-PYTHON-DATA-0005",
        "SCAR-LANG-PYTHON-ERR-0002",
        "SCAR-LANG-PYTHON-SYS-0002",
        "SCAR-LANG-PYTHON-TIME-0001",
        "SCAR-LANG-BASH-SEC-0001",
        "SCAR-SH-0024",
    ):
      self.assertIn(expected_id, by_scar)
      self.assertEqual(by_scar[expected_id].license, "MIT")

  def test_yaml_loader_handles_complex_semgrep_yaml_prefers_ruamel_and_degrades_when_absent(
      self,
  ) -> None:
    """load_yaml_document parses block scalars/apostrophes, prefers ruamel.yaml, and skips cleanly if absent."""
    import types
    from lib.guards.semgrep_rules import (
        YamlParseError,
        YamlParserUnavailableError,
        detect_yaml_parser,
        load_yaml_document,
        validate_semgrep_rules,
    )

    if detect_yaml_parser() is not None:
      complex_yaml = (
          "# Leading comment with 'apostrophe'\n"
          "rules:\n"
          "- id: SCAR-LANG-PYTHON-SEC-0001\n"
          "  languages: [python]\n"
          "  severity: ERROR\n"
          "  message: Don't use eval with untrusted input # inline comment\n"
          "  pattern: |\n"
          "    if cond:\n"
          "      # keep comment inside block scalar\n"
          "      eval(\"user's input\")\n"
          "  metadata:\n"
          "    scar_id: SCAR-LANG-PYTHON-SEC-0001\n"
          "    license: MIT\n"
      )
      parsed = load_yaml_document(complex_yaml)
      self.assertEqual(len(parsed["rules"]), 1)
      rule = parsed["rules"][0]
      self.assertEqual(rule["id"], "SCAR-LANG-PYTHON-SEC-0001")
      self.assertIn("Don't use eval", rule["message"])
      self.assertIn("eval(\"user's input\")", rule["pattern"])
      self.assertIn("# keep comment inside block scalar", rule["pattern"])

      with self.assertRaises(YamlParseError):
        load_yaml_document("rules:\n  - [unclosed\n")

    # Verify ruamel.yaml is preferred over PyYAML when available.
    calls: list[str] = []

    class _FakeYamlError(Exception):
      pass

    class _FakeRuamelYAML:
      def __init__(self, *, typ: str = "rt") -> None:
        self.typ = typ

      def load(self, text: str):
        calls.append(self.typ)
        return {"rules": [{"id": "SCAR-LANG-PYTHON-SEC-0001"}]}

    fake_ruamel = types.ModuleType("ruamel")
    fake_ruamel_yaml = types.ModuleType("ruamel.yaml")
    fake_ruamel_yaml.YAML = _FakeRuamelYAML  # type: ignore[attr-defined]
    fake_ruamel_err = types.ModuleType("ruamel.yaml.error")
    fake_ruamel_err.YAMLError = _FakeYamlError  # type: ignore[attr-defined]

    with mock.patch.dict(
        sys.modules,
        {
            "ruamel": fake_ruamel,
            "ruamel.yaml": fake_ruamel_yaml,
            "ruamel.yaml.error": fake_ruamel_err,
        },
    ):
      self.assertEqual(detect_yaml_parser(), "ruamel.yaml")
      doc = load_yaml_document("rules: []\n")
      self.assertEqual(calls, ["safe"])
      self.assertEqual(doc["rules"][0]["id"], "SCAR-LANG-PYTHON-SEC-0001")

    # Verify Option B graceful skip when neither ruamel.yaml nor PyYAML is installed.
    with mock.patch.dict(
        sys.modules,
        {
            "ruamel": None,
            "ruamel.yaml": None,
            "ruamel.yaml.error": None,
            "yaml": None,
        },
    ):
      self.assertIsNone(detect_yaml_parser())
      with self.assertRaises(YamlParserUnavailableError):
        load_yaml_document("rules: []\n")
      with tempfile.TemporaryDirectory() as tmp_dir:
        rules_dir = os.path.join(tmp_dir, "rules")
        _write_text(
            os.path.join(rules_dir, "python", "SCAR-LANG-PYTHON-SEC-0001.yaml"),
            "rules: []\n",
        )
        skipped_res = validate_semgrep_rules(
            rules_dir=rules_dir,
            repo_root=tmp_dir,
            known_scars={},
        )
        self.assertTrue(skipped_res.ok)
        self.assertTrue(skipped_res.skipped)
        self.assertIn("make setup-venv", skipped_res.skipped_reason)

  def test_validator_rejects_bad_yaml_non_mit_mismatch_duplicates_and_dangling_scars(
      self,
  ) -> None:
    """Negative validation tests verify specific diagnostic reasons (SCAR-TEST-0050)."""
    from lib.guards.semgrep_rules import (
        YamlParseError,
        detect_yaml_parser,
        load_yaml_document,
        validate_semgrep_rules,
    )

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with self.assertRaises(YamlParseError):
      load_yaml_document("rules:\n\t- id: bad-tab\n")

    valid_rule = (
        "rules:\n"
        "  - id: SCAR-LANG-PYTHON-SEC-0001\n"
        "    languages: [python]\n"
        "    severity: ERROR\n"
        '    message: "SCAR-LANG-PYTHON-SEC-0001: Avoid pickle.loads on untrusted bytes."\n'
        "    pattern: pickle.loads(...)\n"
        "    metadata:\n"
        "      scar_id: SCAR-LANG-PYTHON-SEC-0001\n"
        "      license: MIT\n"
        "      author: makeflow\n"
        "      category: SEC\n"
    )

    known_scars = {
        "SCAR-LANG-PYTHON-SEC-0001": {
            "id": "SCAR-LANG-PYTHON-SEC-0001",
            "languages": ["python"],
            "lifecycle": "automated",
            "enforced_by": "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml",
        }
    }

    # Baseline passes so every negative mutation proves non-vacuous rejection.
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "skills", "makeflow", "data", "rules")
      rule_file = os.path.join(rules_dir, "python", "SCAR-LANG-PYTHON-SEC-0001.yaml")
      _write_text(rule_file, valid_rule)
      ok_res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars=known_scars,
      )
      self.assertTrue(ok_res.ok, ok_res.errors)

      # 1. Non-MIT license rejected.
      _write_text(
          rule_file,
          valid_rule.replace("license: MIT", "license: LGPL-2.1"),
      )
      lic_res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars=known_scars,
      )
      self.assertFalse(lic_res.ok)
      self.assertTrue(
          any("MIT" in err and "license" in err.lower() for err in lic_res.errors),
          lic_res.errors,
      )

      # 2. Rule ID / filename mismatch rejected.
      _write_text(
          rule_file,
          valid_rule.replace(
              "id: SCAR-LANG-PYTHON-SEC-0001",
              "id: SCAR-LANG-PYTHON-SEC-9999",
          ),
      )
      id_res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars=known_scars,
      )
      self.assertFalse(id_res.ok)
      self.assertTrue(
          any("mismatch" in err.lower() for err in id_res.errors),
          id_res.errors,
      )

      # 3. Unknown scar ID rejected.
      _write_text(rule_file, valid_rule)
      unknown_res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars={},
      )
      self.assertFalse(unknown_res.ok)
      self.assertTrue(
          any("not found" in err.lower() for err in unknown_res.errors),
          unknown_res.errors,
      )

      # 4. Path traversal in scar enforced_by rejected (SCAR-LANG-PYTHON-STORAGE-0001).
      traversal_scars = {
          "SCAR-LANG-PYTHON-SEC-0001": {
              "id": "SCAR-LANG-PYTHON-SEC-0001",
              "languages": ["python"],
              "lifecycle": "automated",
              "enforced_by": "semgrep:../../etc/passwd",
          }
      }
      trav_res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars=traversal_scars,
      )
      self.assertFalse(trav_res.ok)
      self.assertTrue(
          any("outside" in err.lower() or "escape" in err.lower() for err in trav_res.errors),
          trav_res.errors,
      )

      # 5. Missing pattern key rejected.
      _write_text(
          rule_file,
          valid_rule.replace("    pattern: pickle.loads(...)\n", ""),
      )
      pat_res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars=known_scars,
      )
      self.assertFalse(pat_res.ok)
      self.assertTrue(
          any("pattern" in err.lower() for err in pat_res.errors),
          pat_res.errors,
      )

      # 6. Malformed YAML rejected through validate_semgrep_rules.
      _write_text(rule_file, "rules:\n  - [unclosed\n")
      bad_yaml_res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars=known_scars,
      )
      self.assertFalse(bad_yaml_res.ok)
      self.assertTrue(
          any("yaml parse error" in err.lower() for err in bad_yaml_res.errors),
          bad_yaml_res.errors,
      )

      # 7. Duplicate rule IDs rejected.
      dup_rule = (
          valid_rule
          + "  - id: SCAR-LANG-PYTHON-SEC-0001\n"
          + "    languages: [python]\n"
          + "    severity: ERROR\n"
          + '    message: "Duplicate rule."\n'
          + "    pattern: shelve.open(...)\n"
          + "    metadata:\n"
          + "      scar_id: SCAR-LANG-PYTHON-SEC-0001\n"
          + "      license: MIT\n"
      )
      _write_text(rule_file, dup_rule)
      dup_res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars=known_scars,
      )
      self.assertFalse(dup_res.ok)
      self.assertTrue(
          any("duplicate rule id" in err.lower() for err in dup_res.errors),
          dup_res.errors,
      )

      # 8. Dangling enforced_by pointing to a missing file rejected (for both automated and hybrid).
      _write_text(rule_file, valid_rule)
      for enforced_lc in ("automated", "hybrid"):
        with self.subTest(enforced_lifecycle=enforced_lc):
          missing_file_scars = dict(known_scars)
          missing_file_scars["SCAR-LANG-PYTHON-SEC-0002"] = {
              "id": "SCAR-LANG-PYTHON-SEC-0002",
              "languages": ["python"],
              "lifecycle": enforced_lc,
              "enforced_by": "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SEC-0002.yaml",
          }
          missing_res = validate_semgrep_rules(
              rules_dir=rules_dir,
              repo_root=tmp_dir,
              known_scars=missing_file_scars,
          )
          self.assertFalse(missing_res.ok)
          self.assertTrue(
              any("rule file not found" in err.lower() for err in missing_res.errors),
              missing_res.errors,
          )

      # 9. Dangling enforced_by pointing to an existing file with mismatched scar_id rejected.
      mismatch_scars = dict(known_scars)
      mismatch_scars["SCAR-LANG-PYTHON-SEC-0002"] = {
          "id": "SCAR-LANG-PYTHON-SEC-0002",
          "languages": ["python"],
          "lifecycle": "automated",
          "enforced_by": "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml",
      }
      mismatch_res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars=mismatch_scars,
      )
      self.assertFalse(mismatch_res.ok)
      self.assertTrue(
          any("does not declare metadata.scar_id" in err for err in mismatch_res.errors),
          mismatch_res.errors,
      )


class TestSemgrepRunnerAndCli(unittest.TestCase):
  """Slice 3: Offline Semgrep BaseScript runner, language detection, and fallback UX (GH-525)."""

  def test_detect_repo_languages_and_select_rule_packs_skip_ignored_dirs(
      self,
  ) -> None:
    """Detects repo languages while skipping ignored dirs and selecting matching rule packs."""
    from lib.guards.semgrep_guard import (
        detect_repo_languages,
        select_rule_packs,
    )
    from lib.guards.semgrep_rules import DEFAULT_RULES_DIR

    with tempfile.TemporaryDirectory() as tmp_dir:
      _write_text(os.path.join(tmp_dir, "src", "app.py"), "x = 1\n")
      _write_text(os.path.join(tmp_dir, "bin", "run.sh"), "#!/usr/bin/env bash\n")
      _write_text(
          os.path.join(tmp_dir, "node_modules", "pkg", "index.js"),
          "console.log(1);\n",
      )
      _write_text(
          os.path.join(tmp_dir, ".venv", "lib", "ignored.rb"),
          "puts 1\n",
      )

      detected = detect_repo_languages(tmp_dir)
      self.assertEqual(detected, ("bash", "python"))

      packs = select_rule_packs(detected, rules_dir=DEFAULT_RULES_DIR)
      pack_names = [os.path.basename(p) for p in packs]
      self.assertEqual(pack_names, ["bash", "python"])

      empty_dir = os.path.join(tmp_dir, "empty_sub")
      os.makedirs(empty_dir)
      _write_text(os.path.join(empty_dir, "README.md"), "# docs\n")
      self.assertEqual(detect_repo_languages(empty_dir), ())
      self.assertEqual(select_rule_packs((), rules_dir=DEFAULT_RULES_DIR), ())

  def test_semgrep_runner_executes_offline_detects_violations_and_isolates_env(
      self,
  ) -> None:
    """Invokes .venv/bin/semgrep offline with allowlisted env, reports violations, and passes clean code."""
    from lib.guards.semgrep_guard import SemgrepCheckScript

    with tempfile.TemporaryDirectory() as tmp_dir:
      _write_text(
          os.path.join(tmp_dir, "src", "unsafe.py"),
          "import pickle\ndef load_it(raw):\n  return pickle.loads(raw)\n",
      )
      _write_text(
          os.path.join(tmp_dir, "scripts", "unsafe.sh"),
          "#!/usr/bin/env bash\neval \"$1\"\n",
      )

      log_path = os.path.join(tmp_dir, "semgrep_calls.jsonl")
      stub_semgrep = _write_executable(
          os.path.join(tmp_dir, ".venv", "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, os, sys\n"
              f"with open({log_path!r}, 'a', encoding='utf-8') as fh:\n"
              "  fh.write(json.dumps({'argv': sys.argv[1:], 'env_keys': sorted(os.environ.keys()), "
              "'send_metrics': os.environ.get('SEMGREP_SEND_METRICS'), "
              "'disable_ver': os.environ.get('SEMGREP_ENABLE_VERSION_CHECK')}) + '\\n')\n"
              "findings = []\n"
              "if os.path.exists(os.path.join(os.getcwd(), 'src', 'unsafe.py')):\n"
              "  with open(os.path.join(os.getcwd(), 'src', 'unsafe.py'), encoding='utf-8') as f:\n"
              "    if 'pickle.loads(' in f.read():\n"
              "      findings.append({\n"
              "        'check_id': 'skills.makeflow.data.rules.python.SCAR-LANG-PYTHON-SEC-0001',\n"
              "        'path': 'src/unsafe.py',\n"
              "        'start': {'line': 3, 'col': 10},\n"
              "        'extra': {'severity': 'ERROR', 'message': 'Avoid pickle.loads', 'metadata': {'scar_id': 'SCAR-LANG-PYTHON-SEC-0001'}},\n"
              "      })\n"
              "if os.path.exists(os.path.join(os.getcwd(), 'scripts', 'unsafe.sh')):\n"
              "  with open(os.path.join(os.getcwd(), 'scripts', 'unsafe.sh'), encoding='utf-8') as f:\n"
              "    if 'eval ' in f.read():\n"
              "      findings.append({\n"
              "        'check_id': 'SCAR-LANG-BASH-SEC-0001',\n"
              "        'path': 'scripts/unsafe.sh',\n"
              "        'start': {'line': 2, 'col': 1},\n"
              "        'extra': {'severity': 'ERROR', 'message': 'Avoid eval', 'metadata': {'scar_id': 'SCAR-LANG-BASH-SEC-0001'}},\n"
              "      })\n"
              "print(json.dumps({'results': findings, 'errors': []}))\n"
              "sys.exit(0)\n"
          ),
      )
      self.assertTrue(os.path.isfile(stub_semgrep))

      from lib.signal_trap import SignalTrap
      self.addCleanup(SignalTrap.reset_instance)
      secret_env = dict(os.environ)
      secret_env["SUPER_SECRET_API_TOKEN"] = "do-not-leak-me"
      secret_env["WORKFLOW_LOCK_DIR"] = os.path.join(tmp_dir, "locks")
      secret_env.pop("MAKEFLOW_FORCE_NO_SEMGREP", None)

      with mock.patch.dict(os.environ, secret_env, clear=True):
        out_bad = io.StringIO()
        err_bad = io.StringIO()
        code_bad = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir, "--strict"],
            stdout=out_bad,
            stderr=err_bad,
        )
        self.assertEqual(code_bad, 2, f"STDOUT:{out_bad.getvalue()}\nSTDERR:{err_bad.getvalue()}")
        self.assertIn("SCAR-LANG-PYTHON-SEC-0001", err_bad.getvalue())
        self.assertIn("SCAR-LANG-BASH-SEC-0001", err_bad.getvalue())
        self.assertIn("src/unsafe.py:3", err_bad.getvalue())
        self.assertIn("scripts/unsafe.sh:2", err_bad.getvalue())
        self.assertIn("SEMGREP_SCAR_VIOLATION", err_bad.getvalue())

        # Replace unsafe fixtures with clean code -> passes with exit 0.
        _write_text(
            os.path.join(tmp_dir, "src", "unsafe.py"),
            "import json\ndef load_it(raw):\n  return json.loads(raw)\n",
        )
        _write_text(
            os.path.join(tmp_dir, "scripts", "unsafe.sh"),
            "#!/usr/bin/env bash\ncmd=(printf '%s\\n' \"$1\")\n\"${cmd[@]}\"\n",
        )
        out_ok = io.StringIO()
        err_ok = io.StringIO()
        code_ok = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir, "--strict"],
            stdout=out_ok,
            stderr=err_ok,
        )
        self.assertEqual(code_ok, 0, f"STDOUT:{out_ok.getvalue()}\nSTDERR:{err_ok.getvalue()}")
        self.assertIn("PASSED", out_ok.getvalue())

      with open(log_path, "r", encoding="utf-8") as handle:
        calls = [json.loads(line) for line in handle if line.strip()]
      self.assertGreaterEqual(len(calls), 2)
      first_call = calls[0]
      argv = first_call["argv"]
      self.assertEqual(argv[0], "scan")
      self.assertIn("--metrics=off", argv)
      self.assertIn("--disable-version-check", argv)
      self.assertIn("--json", argv)
      self.assertIn("--", argv)
      self.assertEqual(first_call["send_metrics"], "off")
      self.assertEqual(first_call["disable_ver"], "0")
      self.assertNotIn("SUPER_SECRET_API_TOKEN", first_call["env_keys"])

  def test_semgrep_missing_emits_warning_and_exits_zero(
      self,
  ) -> None:
    """When semgrep is absent (simulated hermetically), runner warns with install hints and exits 0."""
    from lib.guards.semgrep_guard import SemgrepCheckScript

    with tempfile.TemporaryDirectory() as tmp_dir:
      _write_text(os.path.join(tmp_dir, "app.py"), "x = 1\n")
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
          clear=True,
      ):
        out_warn = io.StringIO()
        err_warn = io.StringIO()
        code = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir],
            stdout=out_warn,
            stderr=err_warn,
        )
        self.assertEqual(code, 0)
        self.assertIn("semgrep", err_warn.getvalue().lower())
        self.assertIn("prose scars", err_warn.getvalue().lower())
        self.assertIn("python3 -m venv .venv", err_warn.getvalue())

        out_json = io.StringIO()
        err_json = io.StringIO()
        code_json = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir, "--json"],
            stdout=out_json,
            stderr=err_json,
        )
        self.assertEqual(code_json, 0)
        payload = json.loads(out_json.getvalue())
        self.assertEqual(payload["status"], "SKIPPED_MISSING_SEMGREP")
        self.assertIn("semgrep", payload["install_instructions"])

  def test_validate_rules_cli_validates_bundled_rules_when_yaml_parser_installed(
      self,
  ) -> None:
    """--validate-rules --strict reports VALID on bundled rules when ruamel.yaml or PyYAML is installed."""
    from lib.guards.semgrep_guard import SemgrepCheckScript
    from lib.guards.semgrep_rules import detect_yaml_parser
    from lib.signal_trap import SignalTrap

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")
    self.addCleanup(SignalTrap.reset_instance)

    out_val = io.StringIO()
    err_val = io.StringIO()
    code_val = SemgrepCheckScript().execute(
        ["--repo-root", REPO_ROOT, "--validate-rules", "--strict"],
        stdout=out_val,
        stderr=err_val,
    )
    self.assertEqual(code_val, 0, f"{out_val.getvalue()}\n{err_val.getvalue()}")
    self.assertIn("VALID", out_val.getvalue())

  def test_validate_rules_cli_skips_gracefully_when_yaml_parser_absent(
      self,
  ) -> None:
    """--validate-rules --strict warns and exits 0 when no YAML parser is installed (simulated hermetically)."""
    from lib.guards.semgrep_guard import SemgrepCheckScript

    with mock.patch.dict(
        sys.modules,
        {
            "ruamel": None,
            "ruamel.yaml": None,
            "ruamel.yaml.error": None,
            "yaml": None,
        },
    ):
      out_val = io.StringIO()
      err_val = io.StringIO()
      code_val = SemgrepCheckScript().execute(
          ["--repo-root", REPO_ROOT, "--validate-rules", "--strict"],
          stdout=out_val,
          stderr=err_val,
      )
      self.assertEqual(code_val, 0, f"{out_val.getvalue()}\n{err_val.getvalue()}")
      self.assertEqual(out_val.getvalue(), "")
      self.assertIn("WARNING:", err_val.getvalue())
      self.assertIn("make setup-venv", err_val.getvalue())

  def test_cli_error_paths_for_validate_rules_require_semgrep_and_engine_failures(
      self,
  ) -> None:
    """Covers --validate-rules failure codes, --require-semgrep, missing YAML parser skip, and engine/JSON errors."""
    import subprocess
    from lib.guards.semgrep_guard import SemgrepCheckScript, run_semgrep_scan
    from lib.guards.semgrep_rules import detect_yaml_parser

    with tempfile.TemporaryDirectory() as tmp_dir:
      _write_text(os.path.join(tmp_dir, "app.py"), "x = 1\n")

      # 1. --require-semgrep fails closed (exit 1 normal, exit 2 strict, prose + JSON).
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
          clear=True,
      ):
        self.assertEqual(
            SemgrepCheckScript().execute(
                ["--repo-root", tmp_dir, "--require-semgrep"],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            ),
            1,
        )
        err_req_strict = io.StringIO()
        self.assertEqual(
            SemgrepCheckScript().execute(
                ["--repo-root", tmp_dir, "--require-semgrep", "--strict"],
                stdout=io.StringIO(),
                stderr=err_req_strict,
            ),
            2,
        )
        self.assertIn("SEMGREP_REQUIRED_TOOL_MISSING", err_req_strict.getvalue())
        out_req_json = io.StringIO()
        code_req_json = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir, "--require-semgrep", "--strict", "--json"],
            stdout=out_req_json,
            stderr=io.StringIO(),
        )
        self.assertEqual(code_req_json, 2)
        self.assertEqual(
            json.loads(out_req_json.getvalue())["status"],
            "SKIPPED_MISSING_SEMGREP",
        )

      # 2. --validate-rules failure exit codes (1 normal, 2 strict, JSON INVALID).
      bad_rules_dir = os.path.join(tmp_dir, "bad_rules")
      _write_text(
          os.path.join(bad_rules_dir, "python", "SCAR-LANG-PYTHON-SEC-0001.yaml"),
          (
              "rules:\n"
              "  - id: SCAR-LANG-PYTHON-SEC-0001\n"
              "    languages: [python]\n"
              "    severity: ERROR\n"
              '    message: "Bad license"\n'
              "    pattern: pickle.loads(...)\n"
              "    metadata:\n"
              "      scar_id: SCAR-LANG-PYTHON-SEC-0001\n"
              "      license: LGPL-2.1\n"
          ),
      )
      if detect_yaml_parser() is not None:
        self.assertEqual(
            SemgrepCheckScript().execute(
                ["--repo-root", tmp_dir, "--rules-dir", bad_rules_dir, "--validate-rules"],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            ),
            1,
        )
        err_strict = io.StringIO()
        self.assertEqual(
            SemgrepCheckScript().execute(
                [
                    "--repo-root",
                    tmp_dir,
                    "--rules-dir",
                    bad_rules_dir,
                    "--validate-rules",
                    "--strict",
                ],
                stdout=io.StringIO(),
                stderr=err_strict,
            ),
            2,
        )
        self.assertIn("SEMGREP_RULE_VALIDATION_FAILED", err_strict.getvalue())
        out_inv_json = io.StringIO()
        self.assertEqual(
            SemgrepCheckScript().execute(
                [
                    "--repo-root",
                    tmp_dir,
                    "--rules-dir",
                    bad_rules_dir,
                    "--validate-rules",
                    "--json",
                ],
                stdout=out_inv_json,
                stderr=io.StringIO(),
            ),
            1,
        )
        self.assertEqual(json.loads(out_inv_json.getvalue())["status"], "INVALID")

      # 3. Missing YAML parser (Option B) warns and exits 0 unless --require-semgrep is set.
      with mock.patch.dict(
          sys.modules,
          {
              "ruamel": None,
              "ruamel.yaml": None,
              "ruamel.yaml.error": None,
              "yaml": None,
          },
      ):
        err_skip_yaml = io.StringIO()
        code_skip_yaml = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir, "--rules-dir", bad_rules_dir, "--validate-rules", "--strict"],
            stdout=io.StringIO(),
            stderr=err_skip_yaml,
        )
        self.assertEqual(code_skip_yaml, 0)
        self.assertIn("make setup-venv", err_skip_yaml.getvalue())

        err_req_yaml = io.StringIO()
        code_req_yaml = SemgrepCheckScript().execute(
            [
                "--repo-root",
                tmp_dir,
                "--rules-dir",
                bad_rules_dir,
                "--validate-rules",
                "--require-semgrep",
                "--strict",
            ],
            stdout=io.StringIO(),
            stderr=err_req_yaml,
        )
        self.assertEqual(code_req_yaml, 2)
        self.assertIn("SEMGREP_YAML_PARSER_MISSING", err_req_yaml.getvalue())

      # 4. Offline Semgrep rule compilation reports rule engine errors via --validate-rules.
      valid_rules_dir = os.path.join(tmp_dir, "valid_rules")
      _write_text(
          os.path.join(
              tmp_dir,
              "skills",
              "makeflow",
              "data",
              "scars",
              "python",
              "SCAR-LANG-PYTHON-SEC-0001.json",
          ),
          json.dumps({
              "id": "SCAR-LANG-PYTHON-SEC-0001",
              "languages": ["python"],
              "lifecycle": "active",
          }),
      )
      _write_text(
          os.path.join(valid_rules_dir, "python", "SCAR-LANG-PYTHON-SEC-0001.yaml"),
          (
              "rules:\n"
              "  - id: SCAR-LANG-PYTHON-SEC-0001\n"
              "    languages: [python]\n"
              "    severity: ERROR\n"
              '    message: "Avoid pickle.loads"\n'
              "    pattern: pickle.loads(...)\n"
              "    metadata:\n"
              "      scar_id: SCAR-LANG-PYTHON-SEC-0001\n"
              "      license: MIT\n"
          ),
      )
      failing_compile_stub = _write_executable(
          os.path.join(tmp_dir, ".venv", "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, sys\n"
              "if '--dry-run' in sys.argv:\n"
              "  sys.stderr.write('Error: No such option: --dry-run\\n')\n"
              "  sys.exit(2)\n"
              f"if {valid_rules_dir!r} in sys.argv:\n"
              "  print(json.dumps({'results': [], 'errors': [{'message': 'invalid pattern syntax'}]}))\n"
              "  sys.exit(2)\n"
              "print('not-json-at-all')\n"
              "sys.exit(0)\n"
          ),
      )
      self.assertTrue(os.path.isfile(failing_compile_stub))

      from lib.signal_trap import SignalTrap
      self.addCleanup(SignalTrap.reset_instance)
      isolated_lock_dir = os.path.join(tmp_dir, "locks")
      if detect_yaml_parser() is not None:
        with mock.patch.dict(
            os.environ,
            {"PATH": "", "WORKFLOW_LOCK_DIR": isolated_lock_dir},
            clear=True,
        ):
          err_compile = io.StringIO()
          code_compile = SemgrepCheckScript().execute(
              [
                  "--repo-root",
                  tmp_dir,
                  "--rules-dir",
                  valid_rules_dir,
                  "--validate-rules",
                  "--strict",
              ],
              stdout=io.StringIO(),
              stderr=err_compile,
          )
          self.assertEqual(code_compile, 2, err_compile.getvalue())
          self.assertIn("invalid pattern syntax", err_compile.getvalue())
          self.assertNotIn("No such option: --dry-run", err_compile.getvalue())

      # Malformed JSON from semgrep scan returns ERROR and exit 2 under --strict.
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "WORKFLOW_LOCK_DIR": isolated_lock_dir},
          clear=True,
      ):
        bad_json_res = run_semgrep_scan(
            tmp_dir, repo_root=tmp_dir, use_host_pool=False
        )
        self.assertEqual(bad_json_res.status, "ERROR")
        self.assertTrue(
            any("json" in e.lower() for e in bad_json_res.errors),
            bad_json_res.errors,
        )
        self.assertEqual(
            SemgrepCheckScript().execute(
                ["--repo-root", tmp_dir, "--strict"],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            ),
            2,
        )

      # Non-zero exit / engine errors and subprocess timeout return ERROR cleanly.
      err_stub = _write_executable(
          os.path.join(tmp_dir, ".venv", "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, sys\n"
              "print(json.dumps({'results': [], 'errors': [{'message': 'engine crash'}]}))\n"
              "sys.exit(2)\n"
          ),
      )
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "WORKFLOW_LOCK_DIR": isolated_lock_dir},
          clear=True,
      ):
        eng_res = run_semgrep_scan(
            tmp_dir,
            repo_root=tmp_dir,
            semgrep_path=err_stub,
            use_host_pool=False,
        )
        self.assertEqual(eng_res.status, "ERROR")
        self.assertIn("engine crash", " ".join(eng_res.errors))

      fake_timeout_proc = mock.MagicMock()
      fake_timeout_proc.poll.return_value = None
      fake_timeout_proc.communicate.side_effect = subprocess.TimeoutExpired(
          cmd=["semgrep"], timeout=1
      )
      fake_timeout_proc.wait.return_value = -signal.SIGTERM
      with mock.patch("subprocess.Popen", return_value=fake_timeout_proc):
        timeout_res = run_semgrep_scan(
            tmp_dir,
            repo_root=tmp_dir,
            semgrep_path=err_stub,
            use_host_pool=False,
        )
        self.assertEqual(timeout_res.status, "ERROR")
        self.assertTrue(
            any("failed to execute semgrep" in e.lower() for e in timeout_res.errors),
            timeout_res.errors,
        )
        fake_timeout_proc.terminate.assert_called_once()
        fake_timeout_proc.wait.assert_called()

  def test_offline_semgrep_rule_validation_and_live_seed_fixtures(self) -> None:
    """Runs real offline semgrep rule compilation and positive/negative fixtures when semgrep is installed."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.guards.semgrep_rules import DEFAULT_RULES_DIR
    from lib.optional_tools import find_optional_tool

    live_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
    if live_semgrep is None:
      self.skipTest("semgrep not installed on host or in .venv/bin")

    val_status, val_errors = validate_rules_with_semgrep(
        rules_dir=DEFAULT_RULES_DIR,
        repo_root=REPO_ROOT,
        semgrep_path=live_semgrep,
    )
    self.assertEqual(val_status, "PASSED", val_errors)
    self.assertEqual(val_errors, ())

    # Negative live falsification: broken Semgrep rule pattern must fail offline compilation.
    with tempfile.TemporaryDirectory() as broken_rules_dir:
      _write_text(
          os.path.join(broken_rules_dir, "python", "SCAR-LANG-PYTHON-SEC-9999.yaml"),
          (
              "rules:\n"
              "  - id: SCAR-LANG-PYTHON-SEC-9999\n"
              "    languages: [python]\n"
              "    severity: ERROR\n"
              '    message: "Broken pattern falsification."\n'
              "    pattern: 'def ((((broken'\n"
              "    metadata:\n"
              "      scar_id: SCAR-LANG-PYTHON-SEC-9999\n"
              "      license: MIT\n"
          ),
      )
      bad_status, bad_errors = validate_rules_with_semgrep(
          rules_dir=broken_rules_dir,
          repo_root=REPO_ROOT,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(bad_status, "ERROR", (bad_status, bad_errors))
      self.assertTrue(len(bad_errors) >= 1, bad_errors)

    with tempfile.TemporaryDirectory() as tmp_dir:
      # Positive fixtures exercising all 4 Python patterns and Bash eval pattern.
      _write_text(
          os.path.join(tmp_dir, "bad_py.py"),
          (
              "import pickle, shelve\n"
              "def f1(b): return pickle.loads(b)\n"
              "def f2(fh): return pickle.load(fh)\n"
              "def f3(fh): return pickle.Unpickler(fh).load()\n"
              "def f4(p): return shelve.open(p)\n"
          ),
      )
      _write_text(
          os.path.join(tmp_dir, "bad_sh.sh"),
          '#!/usr/bin/env bash\neval "$1"\n',
      )
      pos_res = run_semgrep_scan(
          tmp_dir,
          repo_root=tmp_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(pos_res.status, "VIOLATIONS", pos_res.errors)
      py_hits = [f for f in pos_res.findings if f.scar_id == "SCAR-LANG-PYTHON-SEC-0001"]
      sh_hits = [f for f in pos_res.findings if f.scar_id == "SCAR-LANG-BASH-SEC-0001"]
      self.assertGreaterEqual(len(py_hits), 4, py_hits)
      self.assertGreaterEqual(len(sh_hits), 1, sh_hits)

    with tempfile.TemporaryDirectory() as clean_dir:
      # Clean negative fixtures must yield zero false positives.
      _write_text(
          os.path.join(clean_dir, "clean_py.py"),
          (
              "import json, sqlite3\n"
              "def load_safe(raw): return json.loads(raw)\n"
              "def open_db(): return sqlite3.connect(':memory:')\n"
          ),
      )
      _write_text(
          os.path.join(clean_dir, "clean_sh.sh"),
          '#!/usr/bin/env bash\ncmd=(printf "%s\\n" "$1")\n"${cmd[@]}"\n',
      )
      neg_res = run_semgrep_scan(
          clean_dir,
          repo_root=clean_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(neg_res.status, "PASSED", (neg_res.findings, neg_res.errors))
      self.assertEqual(neg_res.findings, ())

  def test_offline_python_automated_scar_rules_positive_and_negative_fixtures(
      self,
  ) -> None:
    """Verifies GH-601 Python MIT Semgrep rules offline against positive and negative fixtures."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.guards.semgrep_rules import (
        DEFAULT_RULES_DIR,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    expected_py_rules = (
        "python/SCAR-LANG-PYTHON-DATA-0005.yaml",
        "python/SCAR-LANG-PYTHON-ERR-0002.yaml",
        "python/SCAR-LANG-PYTHON-SYS-0002.yaml",
        "python/SCAR-LANG-PYTHON-TIME-0001.yaml",
    )
    rel_files = {
        os.path.relpath(path, DEFAULT_RULES_DIR).replace(os.sep, "/")
        for path in discover_semgrep_rule_files(DEFAULT_RULES_DIR)
    }
    for rel_rule in expected_py_rules:
      self.assertIn(rel_rule, rel_files)

    live_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
    if live_semgrep is None:
      self.skipTest("semgrep not installed on host or in .venv/bin")

    val_status, val_errors = validate_rules_with_semgrep(
        rules_dir=DEFAULT_RULES_DIR,
        repo_root=REPO_ROOT,
        semgrep_path=live_semgrep,
    )
    self.assertEqual(val_status, "PASSED", val_errors)
    self.assertEqual(val_errors, ())

    with tempfile.TemporaryDirectory() as pos_dir:
      _write_text(
          os.path.join(pos_dir, "bad_data_0005.py"),
          (
              "def check_int(val):\n"
              "  return isinstance(val, int)\n"
              "def check_positive(count):\n"
              "  if isinstance(count, int) and count > 0:\n"
              "    return count\n"
              "  return 0\n"
              "def check_numeric(num):\n"
              "  return isinstance(num, (int, float))\n"
              "def check_port(port):\n"
              "  if not isinstance(port, int) or port < 1:\n"
              "    raise ValueError('bad port')\n"
              "def check_union_left(val):\n"
              "  return isinstance(val, int | float)\n"
              "def check_union_right(val):\n"
              "  return isinstance(val, str | int)\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_err_0002.py"),
          (
              "def f1():\n"
              "  try:\n"
              "    work()\n"
              "  except BaseException:\n"
              "    return None\n"
              "def f2():\n"
              "  try:\n"
              "    work()\n"
              "  except BaseException as exc:\n"
              "    print(exc)\n"
              "    return False\n"
              "def f3():\n"
              "  try:\n"
              "    work()\n"
              "  except (ValueError, BaseException):\n"
              "    return 0\n"
              "def f4():\n"
              "  try:\n"
              "    work()\n"
              "  except:\n"
              "    return 0\n"
              "def f5(flag):\n"
              "  try:\n"
              "    work()\n"
              "  except BaseException:\n"
              "    if flag:\n"
              "      return None\n"
              "    raise\n"
              "def f6():\n"
              "  try:\n"
              "    work()\n"
              "  except ValueError:\n"
              "    return 1\n"
              "  except BaseException:\n"
              "    return 2\n"
              "  finally:\n"
              "    done()\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_sys_0002.py"),
          (
              "import asyncio, os, subprocess\n"
              "def r1(c): return subprocess.run(c, shell=True)\n"
              "def r2(c): return subprocess.Popen(c, shell=True)\n"
              "def r3(c): return subprocess.call(c, shell=True)\n"
              "def r4(c): return subprocess.check_call(c, shell=True)\n"
              "def r5(c): return subprocess.check_output(c, shell=True)\n"
              "def r6(c): return os.system(c)\n"
              "def r7(c): return os.popen(c)\n"
              "def r8(c): return subprocess.getoutput(c)\n"
              "def r9(c): return subprocess.getstatusoutput(c)\n"
              "async def r10(c): return await asyncio.create_subprocess_shell(c)\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_time_0001.py"),
          (
              "import datetime\n"
              "from datetime import datetime as dt\n"
              "def t1(): return datetime.datetime.now()\n"
              "def t2(): return dt.now()\n"
              "def t3(): return datetime.datetime.utcnow()\n"
              "def t4(): return dt.utcnow()\n"
              "def t5(ts): return datetime.datetime.utcfromtimestamp(ts)\n"
              "def t6(ts): return dt.utcfromtimestamp(ts)\n"
              "def t7(ts): return datetime.datetime.fromtimestamp(ts)\n"
              "def t8(ts): return dt.fromtimestamp(ts)\n"
              "def t9(): return datetime.datetime.today()\n"
              "def t10(): return dt.today()\n"
              "def t11(): return dt.now(None)\n"
              "def t12(): return dt.now(tz=None)\n"
              "def t13(ts): return dt.fromtimestamp(ts, None)\n"
              "def t14(ts): return dt.fromtimestamp(ts, tz=None)\n"
          ),
      )

      pos_res = run_semgrep_scan(
          pos_dir,
          repo_root=pos_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(pos_res.status, "VIOLATIONS", pos_res.errors)
      by_scar: dict[str, list] = {}
      for finding in pos_res.findings:
        by_scar.setdefault(finding.scar_id, []).append(finding)
      self.assertGreaterEqual(
          len(by_scar.get("SCAR-LANG-PYTHON-DATA-0005", [])), 6, pos_res.findings
      )
      self.assertGreaterEqual(
          len(by_scar.get("SCAR-LANG-PYTHON-ERR-0002", [])), 6, pos_res.findings
      )
      self.assertGreaterEqual(
          len(by_scar.get("SCAR-LANG-PYTHON-SYS-0002", [])), 10, pos_res.findings
      )
      self.assertGreaterEqual(
          len(by_scar.get("SCAR-LANG-PYTHON-TIME-0001", [])), 14, pos_res.findings
      )

    with tempfile.TemporaryDirectory() as neg_dir:
      _write_text(
          os.path.join(neg_dir, "clean_python.py"),
          (
              "import datetime\n"
              "from datetime import datetime as dt, timezone\n"
              "import subprocess\n"
              "\n"
              "def ok_data_1(v):\n"
              "  return isinstance(v, int) and not isinstance(v, bool)\n"
              "def ok_data_2(v):\n"
              "  return not isinstance(v, bool) and isinstance(v, int)\n"
              "def ok_data_3(v):\n"
              "  return isinstance(v, int) and not isinstance(v, bool) and v >= 0\n"
              "def ok_data_4(v):\n"
              "  if isinstance(v, bool) or not isinstance(v, int) or v < 1:\n"
              "    return 0\n"
              "  return v\n"
              "def ok_data_5(v):\n"
              "  if not isinstance(v, int) or isinstance(v, bool):\n"
              "    return 0\n"
              "  return v\n"
              "def ok_data_6(v):\n"
              "  if isinstance(v, bool):\n"
              "    return None\n"
              "  if isinstance(v, int):\n"
              "    return v\n"
              "  return None\n"
              "def ok_data_7(v):\n"
              "  if isinstance(v, bool):\n"
              "    return 1\n"
              "  elif isinstance(v, int):\n"
              "    return v\n"
              "  return 0\n"
              "def ok_data_8(v):\n"
              "  if isinstance(v, bool):\n"
              "    return False\n"
              "  return isinstance(v, (int, str))\n"
              "def ok_data_9(v):\n"
              "  return isinstance(v, (int, float)) and not isinstance(v, bool)\n"
              "def ok_data_10(v):\n"
              "  return isinstance(v, int | float) and not isinstance(v, bool)\n"
              "def ok_data_11(v):\n"
              "  if isinstance(v, bool):\n"
              "    return False\n"
              "  return isinstance(v, str | int)\n"
              "\n"
              "def ok_err_1():\n"
              "  try:\n"
              "    work()\n"
              "  except Exception as exc:\n"
              "    return str(exc)\n"
              "def ok_err_2():\n"
              "  try:\n"
              "    work()\n"
              "  except BaseException:\n"
              "    cleanup()\n"
              "    raise\n"
              "def ok_err_3():\n"
              "  try:\n"
              "    work()\n"
              "  except BaseException as exc:\n"
              "    cleanup(exc)\n"
              "    raise\n"
              "def ok_err_4():\n"
              "  try:\n"
              "    work()\n"
              "  except ValueError:\n"
              "    return 1\n"
              "  except BaseException:\n"
              "    cleanup()\n"
              "    raise\n"
              "  else:\n"
              "    ok()\n"
              "  finally:\n"
              "    done()\n"
              "\n"
              "def ok_sys_1(path):\n"
              "  return subprocess.run(['git', 'diff', '--', path], shell=False, check=False)\n"
              "def ok_sys_2():\n"
              "  return subprocess.Popen(['ls', '-la'])\n"
              "\n"
              "def ok_time_1():\n"
              "  return datetime.datetime.now(datetime.timezone.utc)\n"
              "def ok_time_2():\n"
              "  return dt.now(timezone.utc)\n"
              "def ok_time_3():\n"
              "  return dt.now(tz=timezone.utc)\n"
              "def ok_time_4(ts):\n"
              "  return datetime.datetime.fromtimestamp(ts, timezone.utc)\n"
              "def ok_time_5(ts):\n"
              "  return dt.fromtimestamp(ts, tz=timezone.utc)\n"
          ),
      )
      neg_res = run_semgrep_scan(
          neg_dir,
          repo_root=neg_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(neg_res.status, "PASSED", (neg_res.findings, neg_res.errors))
      self.assertEqual(neg_res.findings, ())

  def test_offline_bash_scar_sh_0024_rule_positive_and_negative_fixtures(
      self,
  ) -> None:
    """Verifies GH-601 Bash MIT Semgrep rule SCAR-SH-0024 offline against positive and negative fixtures."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.guards.semgrep_rules import (
        DEFAULT_RULES_DIR,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    rel_files = {
        os.path.relpath(path, DEFAULT_RULES_DIR).replace(os.sep, "/")
        for path in discover_semgrep_rule_files(DEFAULT_RULES_DIR)
    }
    self.assertIn("bash/SCAR-SH-0024.yaml", rel_files)

    live_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
    if live_semgrep is None:
      self.skipTest("semgrep not installed on host or in .venv/bin")

    val_status, val_errors = validate_rules_with_semgrep(
        rules_dir=DEFAULT_RULES_DIR,
        repo_root=REPO_ROOT,
        semgrep_path=live_semgrep,
    )
    self.assertEqual(val_status, "PASSED", val_errors)
    self.assertEqual(val_errors, ())

    with tempfile.TemporaryDirectory() as pos_dir:
      _write_text(
          os.path.join(pos_dir, "bad_git_show.sh"),
          (
              "#!/usr/bin/env bash\n"
              "git show $H:ARCHITECTURE.md\n"
              'git show "$SHA:pubspec.yaml"\n'
              'git -C "$REPO" show --no-patch $COMMIT:path/to/file.py\n'
          ),
      )
      pos_res = run_semgrep_scan(
          pos_dir,
          repo_root=pos_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(pos_res.status, "VIOLATIONS", pos_res.errors)
      hits = [f for f in pos_res.findings if f.scar_id == "SCAR-SH-0024"]
      self.assertGreaterEqual(len(hits), 3, pos_res.findings)

    with tempfile.TemporaryDirectory() as neg_dir:
      _write_text(
          os.path.join(neg_dir, "clean_git_show.sh"),
          (
              "#!/usr/bin/env bash\n"
              "# git show $H:ARCHITECTURE.md\n"
              'git show "${H}:ARCHITECTURE.md"\n'
              'git show "${SHA}:path/to/file.py"\n'
              "git show HEAD:README.md\n"
              "git show '$H:ARCHITECTURE.md'\n"
              "git show --format=%H:%s HEAD\n"
          ),
      )
      neg_res = run_semgrep_scan(
          neg_dir,
          repo_root=neg_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(neg_res.status, "PASSED", (neg_res.findings, neg_res.errors))
      self.assertEqual(neg_res.findings, ())

  def test_offline_gh665_python_rules_positive_and_negative_fixtures(
      self,
  ) -> None:
    """Verifies all 14 GH-665 Python MIT Semgrep rules offline against positive and negative fixtures."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.guards.semgrep_rules import (
        DEFAULT_RULES_DIR,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    expected_py_rules = (
        "python/SCAR-LANG-PYTHON-DB-0001.yaml",
        "python/SCAR-LANG-PYTHON-I18N-0001.yaml",
        "python/SCAR-LANG-PYTHON-STORAGE-0002.yaml",
        "python/SCAR-LANG-PYTHON-SYS-0005.yaml",
        "python/SCAR-TEST-0050.yaml",
        "python/SCAR-LANG-PYTHON-CONC-0001.yaml",
        "python/SCAR-TEST-0045.yaml",
        "python/SCAR-LANG-PYTHON-SYS-0001.yaml",
        "python/SCAR-LANG-PYTHON-SYS-0006.yaml",
        "python/SCAR-LANG-PYTHON-DATA-0001.yaml",
        "python/SCAR-LANG-PYTHON-ERR-0004.yaml",
        "python/SCAR-LANG-PYTHON-TIME-0002.yaml",
        "python/SCAR-LANG-PYTHON-DATA-0004.yaml",
        "python/SCAR-LANG-PYTHON-NET-0001.yaml",
    )
    rel_files = {
        os.path.relpath(path, DEFAULT_RULES_DIR).replace(os.sep, "/")
        for path in discover_semgrep_rule_files(DEFAULT_RULES_DIR)
    }
    for rel_rule in expected_py_rules:
      self.assertIn(rel_rule, rel_files)

    live_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
    if live_semgrep is None:
      self.skipTest("semgrep not installed on host or in .venv/bin")

    val_status, val_errors = validate_rules_with_semgrep(
        rules_dir=DEFAULT_RULES_DIR,
        repo_root=REPO_ROOT,
        semgrep_path=live_semgrep,
    )
    self.assertEqual(val_status, "PASSED", val_errors)
    self.assertEqual(val_errors, ())

    with tempfile.TemporaryDirectory() as pos_dir:
      _write_text(
          os.path.join(pos_dir, "bad_db_0001.py"),
          (
              "import sqlite3\n"
              "def d1(p):\n"
              "  with sqlite3.connect(p) as conn:\n"
              "    conn.execute('SELECT 1')\n"
              "def d2(p):\n"
              "  with sqlite3.connect(p):\n"
              "    pass\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_i18n_0001.py"),
          (
              "from pathlib import Path\n"
              "def f1(p): return open(p).read()\n"
              "def f2(p): return open(p, 'r').read()\n"
              "def f3(p): return open(p, 'w').write('x')\n"
              "def f4(p): return open(p, mode='a').write('x')\n"
              "def f5(p): return Path(p).read_text()\n"
              "def f6(p): return Path(p).write_text('hello')\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_storage_0002.py"),
          (
              "import pathlib, sqlite3, subprocess, tempfile\n"
              "def s1():\n"
              "  with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8') as f:\n"
              "    f.write('x')\n"
              "    open(f.name, 'r', encoding='utf-8')\n"
              "def s2():\n"
              "  with tempfile.NamedTemporaryFile() as f:\n"
              "    subprocess.run(['cat', f.name])\n"
              "def s3():\n"
              "  with tempfile.NamedTemporaryFile() as f:\n"
              "    pathlib.Path(f.name).read_text(encoding='utf-8')\n"
              "def s4():\n"
              "  with tempfile.NamedTemporaryFile() as f:\n"
              "    sqlite3.connect(f.name)\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_sys_0005.py"),
          (
              "import shutil\n"
              "def c1(a, b): shutil.copy2(a, b)\n"
              "def c2(a, b): shutil.copystat(a, b)\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_conc_0001.py"),
          (
              "import concurrent.futures\n"
              "import multiprocessing\n"
              "def m1(): return multiprocessing.get_context('fork')\n"
              "def m2(): multiprocessing.set_start_method('fork')\n"
              "def m3(fn): return multiprocessing.Process(target=fn)\n"
              "def m4(): return multiprocessing.Pool(2)\n"
              "def m5(): return concurrent.futures.ProcessPoolExecutor(max_workers=2)\n"
              "def m6(): return concurrent.futures.ProcessPoolExecutor(max_workers=2, mp_context=None)\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_sys_0001.py"),
          (
              "import subprocess\n"
              "def p1():\n"
              "  proc = subprocess.Popen(['ls'], stdout=subprocess.PIPE)\n"
              "  proc.wait()\n"
              "def p2():\n"
              "  proc = subprocess.Popen(['ls'], stderr=subprocess.PIPE)\n"
              "  proc.wait(timeout=5)\n"
              "def p3():\n"
              "  with subprocess.Popen(['ls'], stdout=subprocess.PIPE) as proc:\n"
              "    proc.wait()\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_sys_0006.py"),
          (
              "import os, subprocess\n"
              "def k1(): return subprocess.Popen(['ls'], preexec_fn=os.setsid)\n"
              "def k2(): return subprocess.run(['ls'], preexec_fn=os.setsid)\n"
              "def k3(): return subprocess.call(['ls'], preexec_fn=os.setsid)\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_data_0001.py"),
          (
              "def d1(items=[]): return items\n"
              "def d2(mapping={}): return mapping\n"
              "def d3(seen=set()): return seen\n"
              "def d4(items: list = []): return items\n"
              "def d5(items=list()): return items\n"
              "def d6(mapping=dict()): return mapping\n"
              "async def d7(items=[]): return items\n"
              "def d8(items=[1, 2]): return items\n"
              "def d9(cfg={'a': 1}): return cfg\n"
              "def d10(seen={1, 2}): return seen\n"
              "def d11(items: list = [1]): return items\n"
              "def d12(items=list((1,))): return items\n"
              "def d13(cfg=dict(a=1)): return cfg\n"
              "def d14(seen=set((1,))): return seen\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_err_0004.py"),
          (
              "def e1():\n"
              "  try:\n"
              "    work()\n"
              "  finally:\n"
              "    return 1\n"
              "def e2():\n"
              "  for x in range(3):\n"
              "    try:\n"
              "      work(x)\n"
              "    finally:\n"
              "      break\n"
              "def e3():\n"
              "  for x in range(3):\n"
              "    try:\n"
              "      work(x)\n"
              "    finally:\n"
              "      continue\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_time_0002.py"),
          (
              "import time\n"
              "def t1():\n"
              "  start = time.time()\n"
              "  work()\n"
              "  return time.time() - start\n"
              "def t2():\n"
              "  start = time.time()\n"
              "  work()\n"
              "  now = time.time()\n"
              "  return now - start\n"
              "def t3(limit):\n"
              "  deadline = time.time() + limit\n"
              "  while time.time() < deadline:\n"
              "    poll()\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_data_0004.py"),
          (
              "import decimal\n"
              "from decimal import Decimal\n"
              "def f1(): return decimal.Decimal(0.1)\n"
              "def f2(): return Decimal(12.34)\n"
              "def f3(): return Decimal(-0.25)\n"
              "def f4(): return Decimal(1e-2)\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_net_0001.py"),
          (
              "import http.client, socket, urllib.request\n"
              "def n1(u): return urllib.request.urlopen(u)\n"
              "def n2(u): return urllib.request.urlopen(u, timeout=None)\n"
              "def n3(h): return http.client.HTTPConnection(h)\n"
              "def n4(h): return http.client.HTTPSConnection(h, 443)\n"
              "def n5(a): return socket.create_connection(a)\n"
              "def n6(a): return socket.create_connection(a, timeout=None)\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "test_bad_fixtures.py"),
          (
              "import os, pathlib, sqlite3, tempfile, unittest\n"
              "import pytest\n"
              "class BadTests(unittest.TestCase):\n"
              "  def test_broad_exception(self):\n"
              "    with self.assertRaises(Exception):\n"
              "      boom()\n"
              "    with self.assertRaises(BaseException):\n"
              "      boom()\n"
              "    with pytest.raises(Exception):\n"
              "      boom()\n"
              "  def test_unsafe_temp(self):\n"
              "    d = tempfile.mkdtemp()\n"
              "    f = tempfile.NamedTemporaryFile(delete=False)\n"
              "    open('/tmp/fixed_out.txt', 'w', encoding='utf-8')\n"
              "    os.mkdir('/tmp/fixed_dir')\n"
              "    sqlite3.connect('/tmp/fixed.db')\n"
              "    pathlib.Path('/var/tmp/fixed.txt').write_text('x', encoding='utf-8')\n"
              "    return d, f\n"
          ),
      )

      pos_res = run_semgrep_scan(
          pos_dir,
          repo_root=pos_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(pos_res.status, "VIOLATIONS", pos_res.errors)
      by_scar: dict[str, list] = {}
      for finding in pos_res.findings:
        by_scar.setdefault(finding.scar_id, []).append(finding)

      min_expected = {
          "SCAR-LANG-PYTHON-DB-0001": 2,
          "SCAR-LANG-PYTHON-I18N-0001": 6,
          "SCAR-LANG-PYTHON-STORAGE-0002": 4,
          "SCAR-LANG-PYTHON-SYS-0005": 2,
          "SCAR-TEST-0050": 3,
          "SCAR-LANG-PYTHON-CONC-0001": 6,
          "SCAR-TEST-0045": 6,
          "SCAR-LANG-PYTHON-SYS-0001": 3,
          "SCAR-LANG-PYTHON-SYS-0006": 3,
          "SCAR-LANG-PYTHON-DATA-0001": 14,
          "SCAR-LANG-PYTHON-ERR-0004": 3,
          "SCAR-LANG-PYTHON-TIME-0002": 3,
          "SCAR-LANG-PYTHON-DATA-0004": 4,
          "SCAR-LANG-PYTHON-NET-0001": 6,
      }
      for scar_id, expected_min in min_expected.items():
        self.assertGreaterEqual(
            len(by_scar.get(scar_id, [])),
            expected_min,
            f"Expected >= {expected_min} findings for {scar_id}, got {by_scar.get(scar_id, [])}",
        )

    with tempfile.TemporaryDirectory() as neg_dir:
      _write_text(
          os.path.join(neg_dir, "clean_prod.py"),
          (
              "import concurrent.futures, contextlib, decimal, http.client\n"
              "import multiprocessing, os, pathlib, shutil, socket, sqlite3\n"
              "import subprocess, tempfile, time, urllib.request\n"
              "from decimal import Decimal\n"
              "from pathlib import Path\n"
              "\n"
              "def ok_db(p):\n"
              "  with contextlib.closing(sqlite3.connect(p)) as conn:\n"
              "    with conn:\n"
              "      conn.execute('SELECT 1')\n"
              "def ok_i18n(p, kw):\n"
              "  open(p, 'r', encoding='utf-8').read()\n"
              "  open(p, 'rb').read()\n"
              "  open(p, 'wb').write(b'x')\n"
              "  open(p, mode='rb').read()\n"
              "  open(p, 'r', **kw).read()\n"
              "  Path(p).read_text(encoding='utf-8')\n"
              "  Path(p).write_text('ok', encoding='utf-8')\n"
              "  Path(p).read_bytes()\n"
              "def ok_storage(parent, target):\n"
              "  with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=parent, delete=False) as f:\n"
              "    tmp_path = f.name\n"
              "    f.write('ok')\n"
              "  os.replace(tmp_path, target)\n"
              "  with tempfile.TemporaryDirectory() as td:\n"
              "    p = os.path.join(td, 'a.txt')\n"
              "    with open(p, 'w', encoding='utf-8') as f:\n"
              "      f.write('ok')\n"
              "    open(p, 'r', encoding='utf-8').read()\n"
              "def ok_sys_0005(a, b):\n"
              "  shutil.copyfile(a, b)\n"
              "def ok_conc(fn):\n"
              "  ctx = multiprocessing.get_context('spawn')\n"
              "  p = ctx.Process(target=fn)\n"
              "  ex = concurrent.futures.ProcessPoolExecutor(max_workers=2, mp_context=ctx)\n"
              "  return p, ex\n"
              "def ok_sys_0001():\n"
              "  proc = subprocess.Popen(['ls'], stdout=subprocess.PIPE)\n"
              "  proc.communicate(timeout=5)\n"
              "  proc2 = subprocess.Popen(['ls'], stdout=subprocess.PIPE)\n"
              "  proc2.terminate()\n"
              "  proc2.wait(timeout=5)\n"
              "  proc3 = subprocess.Popen(['ls'], stdout=subprocess.DEVNULL)\n"
              "  proc3.wait(timeout=5)\n"
              "def ok_sys_0006():\n"
              "  return subprocess.run(['ls'], preexec_fn=None)\n"
              "def ok_data_0001(items=None, mapping=None, tags=()):\n"
              "  items = [] if items is None else items\n"
              "  return items, mapping, tags\n"
              "def ok_err_0004():\n"
              "  try:\n"
              "    res = 1\n"
              "  finally:\n"
              "    for i in range(2):\n"
              "      if i == 1:\n"
              "        break\n"
              "    def _inner():\n"
              "      return 0\n"
              "  return res\n"
              "def ok_err_0004_return_in_try():\n"
              "  try:\n"
              "    return 42\n"
              "  finally:\n"
              "    cleanup()\n"
              "def ok_time_0002():\n"
              "  ts = {'createdAt': time.time()}\n"
              "  start = time.monotonic()\n"
              "  elapsed = time.monotonic() - start\n"
              "  return ts, elapsed\n"
              "def ok_data_0004(val):\n"
              "  return Decimal('0.1'), Decimal(10), Decimal(val), decimal.Decimal('1e-2')\n"
              "def ok_net_0001(u, h, a):\n"
              "  urllib.request.urlopen(u, timeout=10)\n"
              "  urllib.request.urlopen(u, None, 10)\n"
              "  http.client.HTTPConnection(h, 80, timeout=10)\n"
              "  http.client.HTTPSConnection(h, 443, 10)\n"
              "  socket.create_connection(a, timeout=10)\n"
              "  socket.create_connection(a, 10)\n"
              "def ok_prod_temp_non_test():\n"
              "  return tempfile.mkdtemp()\n"
          ),
      )
      _write_text(
          os.path.join(neg_dir, "test_clean_fixtures.py"),
          (
              "import os, pathlib, tempfile, unittest\n"
              "import pytest\n"
              "class CleanTests(unittest.TestCase):\n"
              "  def test_specific_exceptions(self):\n"
              "    with self.assertRaises(ValueError):\n"
              "      int('x')\n"
              "    with self.assertRaisesRegex(Exception, 'exact token'):\n"
              "      raise RuntimeError('exact token')\n"
              "    with pytest.raises(Exception, match='exact token'):\n"
              "      raise RuntimeError('exact token')\n"
              "  def test_ephemeral_temp(self):\n"
              "    with tempfile.TemporaryDirectory() as td:\n"
              "      p = os.path.join(td, 'out.txt')\n"
              "      with open(p, 'w', encoding='utf-8') as f:\n"
              "        f.write('ok')\n"
              "      pathlib.Path(p).read_text(encoding='utf-8')\n"
              "    with open('/tmp/readonly.txt', 'r', encoding='utf-8') as rf:\n"
              "      rf.read()\n"
          ),
      )
      neg_res = run_semgrep_scan(
          neg_dir,
          repo_root=neg_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(neg_res.status, "PASSED", (neg_res.findings, neg_res.errors))
      self.assertEqual(neg_res.findings, ())

  def test_offline_gh665_universal_scar_sh_0004_positive_and_negative_fixtures(
      self,
  ) -> None:
    """Verifies GH-665 universal MIT Semgrep rule SCAR-SH-0004 on shell scripts and GitHub Actions YAML."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.guards.semgrep_rules import (
        DEFAULT_RULES_DIR,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    rel_files = {
        os.path.relpath(path, DEFAULT_RULES_DIR).replace(os.sep, "/")
        for path in discover_semgrep_rule_files(DEFAULT_RULES_DIR)
    }
    self.assertIn("universal/SCAR-SH-0004.yaml", rel_files)

    live_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
    if live_semgrep is None:
      self.skipTest("semgrep not installed on host or in .venv/bin")

    val_status, val_errors = validate_rules_with_semgrep(
        rules_dir=DEFAULT_RULES_DIR,
        repo_root=REPO_ROOT,
        semgrep_path=live_semgrep,
    )
    self.assertEqual(val_status, "PASSED", val_errors)
    self.assertEqual(val_errors, ())

    with tempfile.TemporaryDirectory() as pos_dir:
      _write_text(
          os.path.join(pos_dir, "bad_deploy.sh"),
          (
              "#!/usr/bin/env bash\n"
              'echo "$$PWD/.venv/bin/python"\n'
              "export FOO=$$BAR\n"
              'echo "$${HOME}/bin"\n'
          ),
      )
      _write_text(
          os.path.join(pos_dir, ".github", "workflows", "ci.yml"),
          (
              "name: CI\n"
              "jobs:\n"
              "  test:\n"
              "    runs-on: ubuntu-latest\n"
              "    steps:\n"
              "      - name: Run\n"
              '        run: "$$PWD/.venv/bin/python -m unittest"\n'
          ),
      )
      pos_res = run_semgrep_scan(
          pos_dir,
          repo_root=pos_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(pos_res.status, "VIOLATIONS", pos_res.errors)
      hits = [f for f in pos_res.findings if f.scar_id == "SCAR-SH-0004"]
      self.assertGreaterEqual(len(hits), 4, pos_res.findings)

    with tempfile.TemporaryDirectory() as neg_dir:
      _write_text(
          os.path.join(neg_dir, "clean_deploy.sh"),
          (
              "#!/usr/bin/env bash\n"
              "# Do not write $$PWD in standalone bash\n"
              'echo "$PWD/.venv/bin/python"\n'
              'echo "${HOME}/bin"\n'
              "echo '$$PWD literal in single quotes'\n"
              'pid_file="/tmp/worker.$$"\n'
              'echo "pid=$$ done"\n'
              'lock="run-$$.lock"\n'
          ),
      )
      _write_text(
          os.path.join(neg_dir, ".github", "workflows", "ci.yml"),
          (
              "name: CI\n"
              "jobs:\n"
              "  test:\n"
              "    runs-on: ubuntu-latest\n"
              "    steps:\n"
              "      - name: Run\n"
              '        run: |\n'
              '          # comment mentioning $$VAR\n'
              '          "$PWD/.venv/bin/python" -m unittest\n'
              '          echo "${{ github.sha }}"\n'
              '          echo "pid=$$"\n'
          ),
      )
      _write_text(
          os.path.join(neg_dir, "Makefile"),
          (
              "all:\n"
              '\t@echo "$$PWD"\n'
          ),
      )
      _write_text(
          os.path.join(neg_dir, "README.md"),
          (
              "# Docs\n"
              "$$E = mc^2$$\n"
          ),
      )
      neg_res = run_semgrep_scan(
          neg_dir,
          repo_root=neg_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(neg_res.status, "PASSED", (neg_res.findings, neg_res.errors))
      self.assertEqual(neg_res.findings, ())

  def test_thin_cli_wrapper_and_no_shebang_in_lib_modules(self) -> None:
    """Enforces SCAR-ARCH-0005 layer separation across new lib/ and scripts/ modules."""
    import ast

    for rel_lib in (
        os.path.join("lib", "optional_tools.py"),
        os.path.join("lib", "guards", "semgrep_rules.py"),
        os.path.join("lib", "guards", "semgrep_guard.py"),
    ):
      abs_lib = os.path.join(REPO_ROOT, rel_lib)
      with open(abs_lib, "r", encoding="utf-8") as fh:
        first_line = fh.readline()
      self.assertFalse(
          first_line.startswith("#!"),
          f"{rel_lib} must not contain a shebang header",
      )

    wrapper_path = os.path.join(REPO_ROOT, "scripts", "semgrep_check.py")
    self.assertTrue(os.path.isfile(wrapper_path))
    with open(wrapper_path, "r", encoding="utf-8") as fh:
      wrapper_src = fh.read()
    self.assertIn("sys.exit(SemgrepCheckScript().execute())", wrapper_src)
    tree = ast.parse(wrapper_src, filename=wrapper_path)
    local_defs = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    self.assertEqual(local_defs, [])


class TestScarQueryAndMcpSemgrepFallback(unittest.TestCase):
  """Slice 4: Safety fallback keeping Semgrep-graduated scars active when semgrep is absent (GH-525)."""

  def test_query_scars_keeps_only_missing_enforcer_graduated_scars_active(
      self,
  ) -> None:
    """query_scars restores semgrep:-graduated scars only when semgrep is in missing_enforcers."""
    import sqlite3
    from lib.scars.db import (
        init_scars_db_schema,
        populate_scars_fts,
        query_scars,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "scars.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        cur.executemany(
            """
            INSERT INTO scars (
                id, title, category, category_slug, visibility,
                workflow_phases, applies_when, wound, trap, circuit_breaker,
                reflex, socratic_probe, source, keywords, languages,
                active, vetted, lifecycle, enforced_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    "SCAR-LANG-PYTHON-SEC-0901",
                    "Semgrep Graduated Pickle Rule",
                    "SEC",
                    "sec",
                    "public",
                    '["Target 30: tdd"]',
                    "Deserializing untrusted bytes",
                    "Calling pickle.loads runs arbitrary code.",
                    "Using pickle for external caches.",
                    "",
                    "Use json.loads instead of pickle.loads.",
                    "Did you replace pickle with JSON?",
                    "makeflow",
                    '["python pickle deserialize"]',
                    '["python"]',
                    1,
                    1,
                    "automated",
                    "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml",
                ),
                (
                    "SCAR-LANG-PYTHON-AST-0902",
                    "AST Automated Rule",
                    "AST",
                    "ast",
                    "public",
                    '["Target 30: tdd"]',
                    "Handling exceptions in Python",
                    "Silent broad except hides errors.",
                    "Writing except Exception: pass.",
                    "",
                    "Catch specific errors or log them.",
                    "Does this handler log or re-raise?",
                    "makeflow",
                    '["python silent exception"]',
                    '["python"]',
                    1,
                    1,
                    "automated",
                    "lib/guards/ast_scrub.py",
                ),
            ],
        )
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      # Without missing_enforcers, both graduated scars stay excluded from default hot queries.
      self.assertEqual(query_scars(db_path, language="python", limit=10), [])

      # With missing_enforcers=("semgrep",), ONLY the semgrep-graduated scar stays active.
      fallback_rows = query_scars(
          db_path,
          language="python",
          limit=10,
          missing_enforcers=("semgrep",),
      )
      self.assertEqual(
          [row["id"] for row in fallback_rows],
          ["SCAR-LANG-PYTHON-SEC-0901"],
      )

      # NBO-1: Bare string missing_enforcers="semgrep" and whitespace-padded enforced_by work cleanly.
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "UPDATE scars SET enforced_by = ? WHERE id = ?",
            (
                "  semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml  ",
                "SCAR-LANG-PYTHON-SEC-0901",
            ),
        )
        conn.commit()
      finally:
        conn.close()
      bare_str_rows = query_scars(
          db_path,
          language="python",
          limit=10,
          missing_enforcers="semgrep",
      )
      self.assertEqual(
          [row["id"] for row in bare_str_rows],
          ["SCAR-LANG-PYTHON-SEC-0901"],
      )

  def test_mcp_workflow_query_scars_toggles_semgrep_graduated_seed_scars_by_tool_presence(
      self,
  ) -> None:
    """MCP workflow_query_scars keeps graduated seed scars visible with warning when semgrep is missing."""
    mcp_server = _load_makeflow_mcp_server()

    bundled_db = os.path.join(
        REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    with tempfile.TemporaryDirectory() as ws_dir:
      # 1. Semgrep absent -> graduated seed scars stay active in hot query with non-fatal warning.
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
          clear=True,
      ):
        for scar_id, lang, q_text in (
            ("SCAR-LANG-PYTHON-SEC-0001", "python", "pickle loads dumps python"),
            ("SCAR-LANG-BASH-SEC-0001", "bash", "bash dynamic command arguments array"),
        ):
          resp_missing = mcp_server.handle_tools_call(
              1,
              "workflow_query_scars",
              {
                  "workspaceDir": ws_dir,
                  "dbPath": bundled_db,
                  "query": q_text,
                  "language": lang,
                  "limit": 10,
                  "refreshLoaded": True,
              },
          )
          self.assertFalse(resp_missing["result"].get("isError", False), resp_missing)
          payload_missing = json.loads(resp_missing["result"]["content"][0]["text"])
          self.assertIn(
              scar_id,
              [item["id"] for item in payload_missing["scars"]],
              f"{scar_id} must remain active as prose when semgrep is missing",
          )
          self.assertIn("warnings", payload_missing)
          joined_warnings = " ".join(payload_missing["warnings"])
          self.assertIn("semgrep", joined_warnings.lower())
          self.assertIn("python3 -m venv .venv", joined_warnings)

      # 2. Semgrep present in workspace .venv/bin/semgrep -> graduated seed scars excluded, zero warnings.
      _write_executable(
          os.path.join(ws_dir, ".venv", "bin", "semgrep"),
          "#!/bin/sh\nexit 0\n",
      )
      clean_env = {"PATH": ""}
      with mock.patch.dict(os.environ, clean_env, clear=True):
        resp_present = mcp_server.handle_tools_call(
            2,
            "workflow_query_scars",
            {
                "workspaceDir": ws_dir,
                "dbPath": bundled_db,
                "query": "SCAR-LANG-PYTHON-SEC-0001",
                "language": "python",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        self.assertFalse(resp_present["result"].get("isError", False), resp_present)
        payload_present = json.loads(resp_present["result"]["content"][0]["text"])
        self.assertNotIn(
            "SCAR-LANG-PYTHON-SEC-0001",
            [item["id"] for item in payload_present["scars"]],
        )
        self.assertNotIn("warnings", payload_present)

        # Explicit lifecycle='automated' and legacy 'graduated' + includeMetadata=True surface enforced_by.
        for req_id, lc_val in ((3, "automated"), (4, "graduated")):
          resp_auto = mcp_server.handle_tools_call(
              req_id,
              "workflow_query_scars",
              {
                  "workspaceDir": ws_dir,
                  "dbPath": bundled_db,
                  "query": "SCAR-LANG-PYTHON-SEC-0001",
                  "language": "python",
                  "lifecycle": lc_val,
                  "includeMetadata": True,
                  "limit": 10,
                  "refreshLoaded": True,
              },
          )
          self.assertFalse(resp_auto["result"].get("isError", False), resp_auto)
          payload_auto = json.loads(resp_auto["result"]["content"][0]["text"])
          self.assertEqual(
              [item["id"] for item in payload_auto["scars"]],
              ["SCAR-LANG-PYTHON-SEC-0001"],
          )
          self.assertEqual(payload_auto["scars"][0]["lifecycle"], "automated")
          self.assertEqual(
              payload_auto["scars"][0]["enforced_by"],
              "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml",
          )

  def test_mcp_workflow_query_scars_enforces_gh601_automated_and_hybrid_lifecycles(
      self,
  ) -> None:
    """Verifies GH-601 automated fallback and hybrid visibility across bundled scars_registry.db."""
    mcp_server = _load_makeflow_mcp_server()
    bundled_db = os.path.join(
        REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    automated_cases = (
        (
            "SCAR-LANG-PYTHON-DATA-0005",
            "python",
            "python isinstance int validation",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-DATA-0005.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-ERR-0002",
            "python",
            "python broad exception handler",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-ERR-0002.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-TIME-0001",
            "python",
            "python datetime now utc",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-TIME-0001.yaml",
        ),
        (
            "SCAR-SH-0024",
            "universal",
            "git show commit file path",
            "semgrep:skills/makeflow/data/rules/bash/SCAR-SH-0024.yaml",
        ),
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      # 1. Semgrep absent -> all four automated scars fall back to active prose with warning.
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
          clear=True,
      ):
        for idx, (scar_id, lang, q_text, _ref) in enumerate(automated_cases, start=100):
          resp = mcp_server.handle_tools_call(
              idx,
              "workflow_query_scars",
              {
                  "workspaceDir": ws_dir,
                  "dbPath": bundled_db,
                  "query": q_text,
                  "language": lang,
                  "limit": 10,
                  "refreshLoaded": True,
              },
          )
          self.assertFalse(resp["result"].get("isError", False), resp)
          payload = json.loads(resp["result"]["content"][0]["text"])
          self.assertIn(
              scar_id,
              [item["id"] for item in payload["scars"]],
              f"{scar_id} must stay visible as prose when semgrep is missing",
          )
          self.assertIn("warnings", payload)

      # 2. Semgrep present -> automated scars stay excluded, hybrid SYS-0002 stays visible.
      _write_executable(
          os.path.join(ws_dir, ".venv", "bin", "semgrep"),
          "#!/bin/sh\nexit 0\n",
      )
      with mock.patch.dict(os.environ, {"PATH": ""}, clear=True):
        for idx, (scar_id, lang, _q_text, expected_ref) in enumerate(
            automated_cases, start=200
        ):
          resp_hot = mcp_server.handle_tools_call(
              idx,
              "workflow_query_scars",
              {
                  "workspaceDir": ws_dir,
                  "dbPath": bundled_db,
                  "query": scar_id,
                  "language": lang,
                  "limit": 10,
                  "refreshLoaded": True,
              },
          )
          self.assertFalse(resp_hot["result"].get("isError", False), resp_hot)
          payload_hot = json.loads(resp_hot["result"]["content"][0]["text"])
          self.assertNotIn(
              scar_id,
              [item["id"] for item in payload_hot["scars"]],
          )
          self.assertNotIn("warnings", payload_hot)

          resp_meta = mcp_server.handle_tools_call(
              idx + 50,
              "workflow_query_scars",
              {
                  "workspaceDir": ws_dir,
                  "dbPath": bundled_db,
                  "query": scar_id,
                  "language": lang,
                  "lifecycle": "automated",
                  "includeMetadata": True,
                  "limit": 10,
                  "refreshLoaded": True,
              },
          )
          self.assertFalse(resp_meta["result"].get("isError", False), resp_meta)
          payload_meta = json.loads(resp_meta["result"]["content"][0]["text"])
          self.assertEqual([item["id"] for item in payload_meta["scars"]], [scar_id])
          self.assertEqual(payload_meta["scars"][0]["lifecycle"], "automated")
          self.assertEqual(payload_meta["scars"][0]["enforced_by"], expected_ref)

        resp_hybrid = mcp_server.handle_tools_call(
            300,
            "workflow_query_scars",
            {
                "workspaceDir": ws_dir,
                "dbPath": bundled_db,
                "query": "SCAR-LANG-PYTHON-SYS-0002",
                "language": "python",
                "includeMetadata": True,
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        self.assertFalse(resp_hybrid["result"].get("isError", False), resp_hybrid)
        payload_hybrid = json.loads(resp_hybrid["result"]["content"][0]["text"])
        self.assertEqual(
            [item["id"] for item in payload_hybrid["scars"]],
            ["SCAR-LANG-PYTHON-SYS-0002"],
        )
        self.assertEqual(payload_hybrid["scars"][0]["lifecycle"], "hybrid")
        self.assertEqual(
            payload_hybrid["scars"][0]["enforced_by"],
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SYS-0002.yaml",
        )

  def test_mcp_workflow_query_scars_enforces_gh665_automated_and_hybrid_lifecycles(
      self,
  ) -> None:
    """Verifies GH-665 automated fallback and hybrid visibility across bundled scars_registry.db."""
    mcp_server = _load_makeflow_mcp_server()
    bundled_db = os.path.join(
        REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    automated_cases = (
        (
            "SCAR-LANG-PYTHON-DB-0001",
            "python",
            "python sqlite3 context manager",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-DB-0001.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-I18N-0001",
            "python",
            "python open text file",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-I18N-0001.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-SYS-0005",
            "python",
            "shutil copyfile copy2",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SYS-0005.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-CONC-0001",
            "python",
            "multiprocessing get_context spawn",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-CONC-0001.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-SYS-0001",
            "python",
            "python subprocess Popen stdout PIPE",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SYS-0001.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-DATA-0001",
            "python",
            "python optional list parameter",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-DATA-0001.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-ERR-0004",
            "python",
            "python try finally return",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-ERR-0004.yaml",
        ),
        (
            "SCAR-SH-0004",
            "universal",
            "makefile recipe shell variable",
            "semgrep:skills/makeflow/data/rules/universal/SCAR-SH-0004.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-NET-0001",
            "python",
            "python urllib request urlopen",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-NET-0001.yaml",
        ),
    )
    hybrid_cases = (
        (
            "SCAR-LANG-PYTHON-STORAGE-0002",
            "python",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-STORAGE-0002.yaml",
        ),
        (
            "SCAR-TEST-0050",
            "universal",
            "semgrep:skills/makeflow/data/rules/python/SCAR-TEST-0050.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-ARCH-0003",
            "python",
            "lib/guards/ast_scrub.py",
        ),
        (
            "SCAR-TEST-0045",
            "universal",
            "semgrep:skills/makeflow/data/rules/python/SCAR-TEST-0045.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-SYS-0006",
            "python",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SYS-0006.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-TIME-0002",
            "python",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-TIME-0002.yaml",
        ),
        (
            "SCAR-LANG-PYTHON-DATA-0004",
            "python",
            "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-DATA-0004.yaml",
        ),
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      # 1. Semgrep absent -> all nine automated scars fall back to active prose with warning.
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
          clear=True,
      ):
        for idx, (scar_id, lang, q_text, _ref) in enumerate(
            automated_cases, start=400
        ):
          resp = mcp_server.handle_tools_call(
              idx,
              "workflow_query_scars",
              {
                  "workspaceDir": ws_dir,
                  "dbPath": bundled_db,
                  "query": q_text,
                  "language": lang,
                  "limit": 10,
                  "refreshLoaded": True,
              },
          )
          self.assertFalse(resp["result"].get("isError", False), resp)
          payload = json.loads(resp["result"]["content"][0]["text"])
          self.assertIn(
              scar_id,
              [item["id"] for item in payload["scars"]],
              f"{scar_id} must stay visible as prose when semgrep is missing",
          )
          self.assertIn("warnings", payload)

      # 2. Semgrep present -> automated scars excluded by default; hybrid scars remain visible.
      _write_executable(
          os.path.join(ws_dir, ".venv", "bin", "semgrep"),
          "#!/bin/sh\nexit 0\n",
      )
      with mock.patch.dict(os.environ, {"PATH": ""}, clear=True):
        for idx, (scar_id, lang, _q_text, expected_ref) in enumerate(
            automated_cases, start=500
        ):
          resp_hot = mcp_server.handle_tools_call(
              idx,
              "workflow_query_scars",
              {
                  "workspaceDir": ws_dir,
                  "dbPath": bundled_db,
                  "query": scar_id,
                  "language": lang,
                  "limit": 10,
                  "refreshLoaded": True,
              },
          )
          self.assertFalse(resp_hot["result"].get("isError", False), resp_hot)
          payload_hot = json.loads(resp_hot["result"]["content"][0]["text"])
          self.assertNotIn(scar_id, [item["id"] for item in payload_hot["scars"]])
          self.assertNotIn("warnings", payload_hot)

          resp_meta = mcp_server.handle_tools_call(
              idx + 50,
              "workflow_query_scars",
              {
                  "workspaceDir": ws_dir,
                  "dbPath": bundled_db,
                  "query": scar_id,
                  "language": lang,
                  "lifecycle": "automated",
                  "includeMetadata": True,
                  "limit": 10,
                  "refreshLoaded": True,
              },
          )
          self.assertFalse(resp_meta["result"].get("isError", False), resp_meta)
          payload_meta = json.loads(resp_meta["result"]["content"][0]["text"])
          self.assertEqual([item["id"] for item in payload_meta["scars"]], [scar_id])
          self.assertEqual(payload_meta["scars"][0]["lifecycle"], "automated")
          self.assertEqual(payload_meta["scars"][0]["enforced_by"], expected_ref)

        for idx, (scar_id, lang, expected_ref) in enumerate(
            hybrid_cases, start=700
        ):
          resp_hybrid = mcp_server.handle_tools_call(
              idx,
              "workflow_query_scars",
              {
                  "workspaceDir": ws_dir,
                  "dbPath": bundled_db,
                  "query": scar_id,
                  "language": lang,
                  "includeMetadata": True,
                  "limit": 10,
                  "refreshLoaded": True,
              },
          )
          self.assertFalse(
              resp_hybrid["result"].get("isError", False), resp_hybrid
          )
          payload_hybrid = json.loads(resp_hybrid["result"]["content"][0]["text"])
          self.assertEqual(
              [item["id"] for item in payload_hybrid["scars"]], [scar_id]
          )
          self.assertEqual(payload_hybrid["scars"][0]["lifecycle"], "hybrid")
          self.assertEqual(
              payload_hybrid["scars"][0]["enforced_by"], expected_ref
          )

  def test_mcp_fallback_warning_omitted_when_graduated_scar_is_truncated_past_limit(
      self,
  ) -> None:
    """NBO-2: Fallback warning appears strictly when a returned scar or reminder fell back."""
    import sqlite3
    from lib.scars.db import init_scars_db_schema, populate_scars_fts
    mcp_server = _load_makeflow_mcp_server()

    with tempfile.TemporaryDirectory() as tmp_dir:
      db_path = os.path.join(tmp_dir, "scars.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        cur = conn.cursor()
        cur.executemany(
            """
            INSERT INTO scars (
                id, title, category, category_slug, visibility,
                workflow_phases, applies_when, wound, trap, circuit_breaker,
                reflex, socratic_probe, source, keywords, languages,
                active, vetted, lifecycle, enforced_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    "SCAR-LANG-PYTHON-AAA-0001",
                    "Active Python Scar",
                    "SEC",
                    "sec",
                    "public",
                    '["Target 30: tdd"]',
                    "General Python work",
                    "Active wound.",
                    "Active trap.",
                    "",
                    "Active reflex.",
                    "Active probe?",
                    "makeflow",
                    '["python"]',
                    '["python"]',
                    1,
                    1,
                    "active",
                    None,
                ),
                (
                    "SCAR-LANG-PYTHON-ZZZ-0999",
                    "Graduated Semgrep Scar",
                    "SEC",
                    "sec",
                    "public",
                    '["Target 30: tdd"]',
                    "Pickle loading",
                    "Graduated wound.",
                    "Graduated trap.",
                    "",
                    "Graduated reflex.",
                    "Graduated probe?",
                    "makeflow",
                    '["python"]',
                    '["python"]',
                    1,
                    1,
                    "automated",
                    "semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml",
                ),
            ],
        )
        populate_scars_fts(cur)
        conn.commit()
      finally:
        conn.close()

      # With limit=1 and semgrep missing, only the active scar is returned -> no fallback warning.
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
          clear=True,
      ):
        resp = mcp_server.handle_tools_call(
            10,
            "workflow_query_scars",
            {
                "workspaceDir": tmp_dir,
                "dbPath": db_path,
                "language": "python",
                "limit": 1,
                "refreshLoaded": True,
            },
        )
        self.assertFalse(resp["result"].get("isError", False), resp)
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual([item["id"] for item in payload["scars"]], ["SCAR-LANG-PYTHON-AAA-0001"])
        self.assertNotIn("warnings", payload)


class TestMakefileAndStateMakefileWiring(unittest.TestCase):
  """Slice 5: Verify Makefile and .workflow/state/Makefile Semgrep wiring (GH-525)."""

  def test_root_makefile_wires_semgrep_check_validate_and_setup_venv(self) -> None:
    """Root Makefile wires semgrep-check into test-static, validates rules, and installs ruff+semgrep."""
    with open(os.path.join(REPO_ROOT, "Makefile"), "r", encoding="utf-8") as fh:
      mk_text = fh.read()

    self.assertIn("semgrep-check", mk_text)
    self.assertIn("test-semgrep", mk_text)
    self.assertIn("VENV_PYTHON", mk_text)
    self.assertIn("$(wildcard $(VENV_DIR)/bin/semgrep)", mk_text)
    self.assertIn("$(wildcard $(VENV_DIR)/bin/python)", mk_text)
    self.assertIn("test-static: ast-lint semgrep-check", mk_text)
    self.assertIn("_test-body: test-static\n", mk_text)
    self.assertIn("test: _test-body\n", mk_text)
    self.assertIn("VENV_REQUIREMENTS", mk_text)
    self.assertIn("requirements-dev.txt", mk_text)
    self.assertIn('install -r "$(VENV_REQUIREMENTS)"', mk_text)
    self.assertIn("$(abspath $(VENV_PYTHON))", mk_text)
    self.assertIn("$(abspath $(PYTHON))", mk_text)
    self.assertIn('test -f "$(TESTS_DIR)/test_semgrep_graduated_scars.py"', mk_text)
    self.assertIn('test -f "$(TESTS_DIR)/test_semgrep_user_rules.py"', mk_text)
    self.assertIn("semgrep_check.py\" --validate-rules --strict", mk_text)

  def test_make_test_with_temp_tests_dir_and_venv_semgrep_succeeds(self) -> None:
    """make test with overridden TESTS_DIR=<tmp> succeeds even when VENV_DIR has semgrep + python (BLOCKER-2)."""
    import subprocess

    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp_tests = os.path.join(tmp_dir, "tests")
      _write_text(
          os.path.join(tmp_tests, "test_dummy_discovery.py"),
          (
              "import unittest\n"
              "class TestDummy(unittest.TestCase):\n"
              "  def test_ok(self):\n"
              "    self.assertTrue(True)\n"
          ),
      )
      stub_venv = os.path.join(tmp_dir, "stub_venv")
      _write_executable(
          os.path.join(stub_venv, "bin", "python"),
          f"#!/bin/sh\nexec {sys.executable!r} \"$@\"\n",
      )
      _write_executable(
          os.path.join(stub_venv, "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, sys\n"
              "print(json.dumps({'results': [], 'errors': []}))\n"
              "sys.exit(0)\n"
          ),
      )
      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              os.path.join(REPO_ROOT, "Makefile"),
              "test",
              f"TESTS_DIR={tmp_tests}",
              f"VENV_DIR={stub_venv}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"make test with temp TESTS_DIR and stub venv failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )

  def test_make_test_skips_duplicate_test_semgrep_when_python_matches_venv(
      self,
  ) -> None:
    """make test runs Semgrep test modules once whether PYTHON matches VENV_PYTHON or differs (GH-549, GH-686)."""
    import subprocess

    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp_tests = os.path.join(tmp_dir, "tests")
      run_log = os.path.join(tmp_dir, "semgrep_runs.log")
      user_run_log = os.path.join(tmp_dir, "user_rules_runs.log")
      other_run_log = os.path.join(tmp_dir, "other_runs.log")
      _write_text(
          os.path.join(tmp_tests, "test_semgrep_graduated_scars.py"),
          (
              "import os, unittest\n"
              "class TestStubSemgrep(unittest.TestCase):\n"
              "  def test_record_run(self):\n"
              f"    with open({run_log!r}, 'a', encoding='utf-8') as fh:\n"
              "      fh.write(os.environ.get('STUB_VENV_MARKER', 'sys') + '\\n')\n"
          ),
      )
      _write_text(
          os.path.join(tmp_tests, "test_semgrep_user_rules.py"),
          (
              "import os, unittest\n"
              "class TestStubUserRules(unittest.TestCase):\n"
              "  def test_ok(self):\n"
              f"    with open({user_run_log!r}, 'a', encoding='utf-8') as fh:\n"
              "      fh.write(os.environ.get('STUB_VENV_MARKER', 'sys') + '\\n')\n"
          ),
      )
      stub_venv = os.path.join(tmp_dir, "stub_venv")
      stub_venv_python = os.path.join(stub_venv, "bin", "python")
      _write_executable(
          stub_venv_python,
          f"#!/bin/sh\nSTUB_VENV_MARKER=venv exec {sys.executable!r} \"$@\"\n",
      )
      _write_executable(
          os.path.join(stub_venv, "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, sys\n"
              "print(json.dumps({'results': [], 'errors': []}))\n"
              "sys.exit(0)\n"
          ),
      )

      rel_venv_python = os.path.relpath(stub_venv_python, REPO_ROOT)
      cases = (
          ("absolute_match", stub_venv_python, 1, "venv"),
          ("relative_match", rel_venv_python, 1, "venv"),
          ("different_python_semgrep_only", sys.executable, 1, "venv"),
      )
      for label, python_arg, expected_runs, expected_marker in cases:
        for log_file in (run_log, user_run_log, other_run_log):
          if os.path.exists(log_file):
            os.remove(log_file)
        proc = subprocess.run(
            [
                "make",
                "-s",
                "-f",
                os.path.join(REPO_ROOT, "Makefile"),
                "test",
                f"TESTS_DIR={tmp_tests}",
                f"VENV_DIR={stub_venv}",
                f"PYTHON={python_arg}",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"{label} failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        with open(run_log, "r", encoding="utf-8") as fh:
          runs = [line for line in fh.read().splitlines() if line.strip()]
        with open(user_run_log, "r", encoding="utf-8") as fh:
          user_runs = [line for line in fh.read().splitlines() if line.strip()]
        self.assertEqual(
            runs,
            [expected_marker] * expected_runs,
            f"{label}: expected {expected_runs} {expected_marker} run(s) of test_semgrep_graduated_scars.py, got {runs}",
        )
        self.assertEqual(
            user_runs,
            [expected_marker] * expected_runs,
            f"{label}: expected {expected_runs} {expected_marker} run(s) of test_semgrep_user_rules.py, got {user_runs}",
        )

      # Mixed TESTS_DIR: non-Semgrep tests run once under PYTHON, Semgrep suites once under VENV_PYTHON (GH-686).
      _write_text(
          os.path.join(tmp_tests, "test_other_unit.py"),
          (
              "import os, unittest\n"
              "class TestOther(unittest.TestCase):\n"
              "  def test_ok(self):\n"
              f"    with open({other_run_log!r}, 'a', encoding='utf-8') as fh:\n"
              "      fh.write(os.environ.get('STUB_VENV_MARKER', 'sys') + '\\n')\n"
          ),
      )
      for log_file in (run_log, user_run_log, other_run_log):
        if os.path.exists(log_file):
          os.remove(log_file)
      proc_mix = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              os.path.join(REPO_ROOT, "Makefile"),
              "test",
              f"TESTS_DIR={tmp_tests}",
              f"VENV_DIR={stub_venv}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc_mix.returncode,
          0,
          f"different_python_mixed failed:\nSTDOUT:\n{proc_mix.stdout}\nSTDERR:\n{proc_mix.stderr}",
      )
      with open(run_log, "r", encoding="utf-8") as fh:
        self.assertEqual([ln for ln in fh.read().splitlines() if ln.strip()], ["venv"])
      with open(user_run_log, "r", encoding="utf-8") as fh:
        self.assertEqual([ln for ln in fh.read().splitlines() if ln.strip()], ["venv"])
      with open(other_run_log, "r", encoding="utf-8") as fh:
        self.assertEqual([ln for ln in fh.read().splitlines() if ln.strip()], ["sys"])

  def test_make_test_semgrep_fails_closed_when_suite_file_missing(self) -> None:
    """make test-semgrep exits 2 when either expected Semgrep test file is absent (GH-549 NBO-2)."""
    import subprocess

    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp_tests = os.path.join(tmp_dir, "tests")
      _write_text(
          os.path.join(tmp_tests, "test_semgrep_graduated_scars.py"),
          (
              "import unittest\n"
              "class TestOnlyOne(unittest.TestCase):\n"
              "  def test_ok(self):\n"
              "    self.assertTrue(True)\n"
          ),
      )
      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              os.path.join(REPO_ROOT, "Makefile"),
              "test-semgrep",
              f"TESTS_DIR={tmp_tests}",
              f"VENV_DIR={os.path.join(tmp_dir, 'no_venv')}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          2,
          f"Expected make test-semgrep exit 2 when test_semgrep_user_rules.py is missing, got {proc.returncode}\n"
          f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertIn("SEMGREP_GUARD_SUITE_FAILED", proc.stderr)
      self.assertNotIn(
          "Ran 0 tests",
          proc.stderr,
          "test-semgrep must fail on explicit file-existence guard before unittest discover runs (Python 3.11 parity)",
      )

  def test_state_makefile_declares_semgrep_check_and_test_static(self) -> None:
    """generate_state_makefile declares semgrep-check and test-static while preserving ast-lint."""
    from lib.gates.state_makefile import generate_state_makefile

    with tempfile.TemporaryDirectory() as tmp_dir:
      mk_text = generate_state_makefile(tmp_dir)
      self.assertIn("semgrep-check", mk_text)
      self.assertIn("semgrep-check:", mk_text)
      self.assertIn("test-static: ast-lint semgrep-check", mk_text)
      self.assertIn("semgrep_check.py", mk_text)
      self.assertIn("ast-lint:", mk_text)

  def test_semgrep_cli_and_optional_tool_wording_uses_automated_terminology(
      self,
  ) -> None:
    """GH-531 NBO-3: Optional tool registry and SemgrepCheckScript output use automated-scar wording."""
    from lib.guards.semgrep_guard import SemgrepCheckScript
    from lib.optional_tools import OPTIONAL_TOOL_SPECS

    spec = OPTIONAL_TOOL_SPECS["semgrep"]
    self.assertIn("automated-scar", spec.summary)
    self.assertNotIn("graduated", spec.summary.lower())
    self.assertIn("Semgrep-automated", spec.fallback_note)
    self.assertNotIn("graduated", spec.fallback_note.lower())

    with tempfile.TemporaryDirectory() as tmp_dir:
      empty_dir = os.path.join(tmp_dir, "empty_repo")
      os.makedirs(empty_dir, exist_ok=True)
      out_buf = io.StringIO()
      err_buf = io.StringIO()
      rc = SemgrepCheckScript().execute(
          args=["--repo-root", empty_dir],
          stdout=out_buf,
          stderr=err_buf,
      )
      self.assertEqual(rc, 0)
      self.assertIn("automated-scar", out_buf.getvalue())
      self.assertNotIn("graduated", out_buf.getvalue().lower())

      py_dir = os.path.join(tmp_dir, "py_repo")
      _write_text(os.path.join(py_dir, "app.py"), "x = 1\n")
      out_buf2 = io.StringIO()
      err_buf2 = io.StringIO()
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
          clear=True,
      ):
        rc2 = SemgrepCheckScript().execute(
            args=["--repo-root", py_dir],
            stdout=out_buf2,
            stderr=err_buf2,
        )
      self.assertEqual(rc2, 0)
      self.assertIn("automated-scar", err_buf2.getvalue())
      self.assertIn("Semgrep-automated", err_buf2.getvalue())
      self.assertNotIn("graduated", err_buf2.getvalue().lower())

  def test_semgrep_rules_and_mcp_use_canonical_automated_hybrid_lifecycles(
      self,
  ) -> None:
    """GH-541: validate_semgrep_rules enforces canonical automated/hybrid lifecycles behaviorally without legacy graduated."""
    from lib.guards.semgrep_rules import detect_yaml_parser, validate_semgrep_rules

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      rule_file = os.path.join(rules_dir, "python", "SCAR-LANG-PYTHON-SEC-0001.yaml")
      _write_text(
          rule_file,
          "rules:\n"
          "  - id: SCAR-LANG-PYTHON-SEC-0001\n"
          "    languages: [python]\n"
          "    severity: ERROR\n"
          "    message: Avoid pickle.loads\n"
          "    pattern: pickle.loads(...)\n"
          "    metadata:\n"
          "      scar_id: SCAR-LANG-PYTHON-SEC-0001\n"
          "      license: MIT\n",
      )
      for lc in ("automated", "hybrid"):
        known_valid = {
            "SCAR-LANG-PYTHON-SEC-0001": {
                "id": "SCAR-LANG-PYTHON-SEC-0001",
                "languages": ["python"],
                "lifecycle": lc,
                "enforced_by": "semgrep:rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml",
            }
        }
        res = validate_semgrep_rules(
            rules_dir=rules_dir,
            repo_root=tmp_dir,
            known_scars=known_valid,
        )
        self.assertFalse(res.skipped)
        self.assertTrue(res.ok, res.errors)

        # Negative falsification (SCAR-TEST-0050): dangling semgrep rule is rejected for automated and hybrid
        known_dangling = {
            "SCAR-LANG-PYTHON-SEC-0001": {
                "id": "SCAR-LANG-PYTHON-SEC-0001",
                "languages": ["python"],
                "lifecycle": lc,
                "enforced_by": "semgrep:rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml",
            },
            "SCAR-LANG-PYTHON-SEC-0099": {
                "id": "SCAR-LANG-PYTHON-SEC-0099",
                "languages": ["python"],
                "lifecycle": lc,
                "enforced_by": "semgrep:rules/python/SCAR-LANG-PYTHON-SEC-0099.yaml",
            },
        }
        res_bad = validate_semgrep_rules(
            rules_dir=rules_dir,
            repo_root=tmp_dir,
            known_scars=known_dangling,
        )
        self.assertFalse(res_bad.skipped)
        self.assertFalse(res_bad.ok)
        self.assertTrue(
            any("not found" in err.lower() for err in res_bad.errors),
            res_bad.errors,
        )

      # Behavioral boundary: unnormalized raw lifecycle='graduated' is skipped by the canonical bidirectional loop
      known_legacy_raw = {
          "SCAR-LANG-PYTHON-SEC-0001": {
              "id": "SCAR-LANG-PYTHON-SEC-0001",
              "languages": ["python"],
              "lifecycle": "automated",
              "enforced_by": "semgrep:rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml",
          },
          "SCAR-LANG-PYTHON-SEC-0098": {
              "id": "SCAR-LANG-PYTHON-SEC-0098",
              "languages": ["python"],
              "lifecycle": "graduated",
              "enforced_by": "semgrep:rules/python/SCAR-LANG-PYTHON-SEC-0098.yaml",
          },
      }
      res_legacy = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars=known_legacy_raw,
      )
      self.assertFalse(res_legacy.skipped)
      self.assertTrue(res_legacy.ok, res_legacy.errors)


class TestSingleFileSemgrepRuleValidation(unittest.TestCase):
  """GH-534 Slice 1: Standalone Semgrep rule validation with tier-scoped IDs and single-file compile."""

  def test_validate_single_semgrep_rule_file_accepts_tier_scoped_and_canonical_ids(
      self,
  ) -> None:
    """validate_single_semgrep_rule_file accepts SCAR-LOCAL/USER/CUSTOM and canonical MIT rules."""
    from lib.guards.semgrep_rules import (
        detect_yaml_parser,
        validate_single_semgrep_rule_file,
    )

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with tempfile.TemporaryDirectory() as tmp_dir:
      cases = (
          ("python", "SCAR-LOCAL-SEC-0001", "python"),
          ("bash", "SCAR-USER-SH-0002", "bash"),
          ("universal", "SCAR-CUSTOM-ARCH-0003", "generic"),
          ("python", "SCAR-LANG-PYTHON-SEC-0001", "python"),
      )
      for lang_dir, scar_id, sg_lang in cases:
        with self.subTest(scar_id=scar_id):
          rule_path = os.path.join(tmp_dir, lang_dir, f"{scar_id}.yaml")
          _write_text(
              rule_path,
              "rules:\n"
              f"  - id: {scar_id}\n"
              f"    languages: [{sg_lang}]\n"
              "    severity: ERROR\n"
              f"    message: '{scar_id}: Avoid unsafe pattern.'\n"
              "    pattern: unsafe_call(...)\n"
              "    metadata:\n"
              f"      scar_id: {scar_id}\n"
              "      license: MIT\n",
          )
          res = validate_single_semgrep_rule_file(
              rule_path,
              expected_scar_id=scar_id,
              expected_language=lang_dir,
              require_mit_license=True,
          )
          self.assertFalse(res.skipped)
          self.assertTrue(res.ok, res.errors)
          self.assertEqual(len(res.rules), 1)
          self.assertEqual(res.rules[0].scar_id, scar_id)
          self.assertEqual(res.rules[0].rule_id, scar_id)
          self.assertEqual(res.rules[0].license, "MIT")
          self.assertEqual(res.rules[0].language_dir, lang_dir)

  def test_validate_single_semgrep_rule_file_rejects_non_mit_mismatch_and_invalid_yaml(
      self,
  ) -> None:
    """Negative validation rejects non-MIT license, wrong scar_id, language mismatch, missing pattern, and bad YAML."""
    from lib.guards.semgrep_rules import (
        detect_yaml_parser,
        validate_single_semgrep_rule_file,
    )

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with tempfile.TemporaryDirectory() as tmp_dir:
      non_mit = _write_text(
          os.path.join(tmp_dir, "python", "SCAR-LOCAL-SEC-0001.yaml"),
          "rules:\n"
          "  - id: SCAR-LOCAL-SEC-0001\n"
          "    languages: [python]\n"
          "    severity: ERROR\n"
          "    message: 'Avoid eval.'\n"
          "    pattern: eval(...)\n"
          "    metadata:\n"
          "      scar_id: SCAR-LOCAL-SEC-0001\n"
          "      license: LGPL-2.1\n",
      )
      res_non_mit = validate_single_semgrep_rule_file(
          non_mit,
          expected_scar_id="SCAR-LOCAL-SEC-0001",
          expected_language="python",
          require_mit_license=True,
      )
      self.assertFalse(res_non_mit.ok)
      self.assertTrue(
          any("mit" in err.lower() for err in res_non_mit.errors),
          res_non_mit.errors,
      )

      # Non-MIT is allowed only when caller opts out (local non-upstream rules).
      res_local_ok = validate_single_semgrep_rule_file(
          non_mit,
          expected_scar_id="SCAR-LOCAL-SEC-0001",
          expected_language="python",
          require_mit_license=False,
      )
      self.assertTrue(res_local_ok.ok, res_local_ok.errors)

      # Language mismatch fails closed.
      res_lang = validate_single_semgrep_rule_file(
          non_mit,
          expected_scar_id="SCAR-LOCAL-SEC-0001",
          expected_language="go",
          require_mit_license=False,
      )
      self.assertFalse(res_lang.ok)
      self.assertTrue(
          any("languages" in err.lower() for err in res_lang.errors),
          res_lang.errors,
      )

      # Mismatched expected_scar_id fails closed.
      res_id = validate_single_semgrep_rule_file(
          non_mit,
          expected_scar_id="SCAR-LOCAL-SEC-0099",
          expected_language="python",
          require_mit_license=False,
      )
      self.assertFalse(res_id.ok)
      self.assertTrue(
          any("scar_id" in err.lower() or "mismatch" in err.lower() for err in res_id.errors),
          res_id.errors,
      )

      # Malformed YAML fails closed.
      bad_yaml = _write_text(
          os.path.join(tmp_dir, "python", "SCAR-LOCAL-SEC-0002.yaml"),
          "rules:\n  - id: [unterminated\n",
      )
      res_bad_yaml = validate_single_semgrep_rule_file(
          bad_yaml,
          expected_scar_id="SCAR-LOCAL-SEC-0002",
          expected_language="python",
      )
      self.assertFalse(res_bad_yaml.ok)
      self.assertTrue(
          any("yaml" in err.lower() for err in res_bad_yaml.errors),
          res_bad_yaml.errors,
      )

      # Missing pattern key fails closed.
      no_pattern = _write_text(
          os.path.join(tmp_dir, "python", "SCAR-LOCAL-SEC-0003.yaml"),
          "rules:\n"
          "  - id: SCAR-LOCAL-SEC-0003\n"
          "    languages: [python]\n"
          "    severity: ERROR\n"
          "    message: 'Missing pattern.'\n"
          "    metadata:\n"
          "      scar_id: SCAR-LOCAL-SEC-0003\n"
          "      license: MIT\n",
      )
      res_no_pat = validate_single_semgrep_rule_file(
          no_pattern,
          expected_scar_id="SCAR-LOCAL-SEC-0003",
          expected_language="python",
      )
      self.assertFalse(res_no_pat.ok)
      self.assertTrue(
          any("pattern" in err.lower() for err in res_no_pat.errors),
          res_no_pat.errors,
      )

      # Missing file fails closed.
      res_missing = validate_single_semgrep_rule_file(
          os.path.join(tmp_dir, "python", "SCAR-LOCAL-SEC-9999.yaml")
      )
      self.assertFalse(res_missing.ok)
      self.assertTrue(
          any("not found" in err.lower() for err in res_missing.errors),
          res_missing.errors,
      )

      # Graceful skip when no YAML parser is installed.
      with mock.patch("lib.guards.semgrep_rules.detect_yaml_parser", return_value=None):
        res_skip = validate_single_semgrep_rule_file(non_mit)
        self.assertTrue(res_skip.skipped)
        self.assertTrue(res_skip.ok)

  def test_validate_rules_with_semgrep_supports_single_yaml_file(self) -> None:
    """validate_rules_with_semgrep compiles a single YAML rule file offline and reports errors cleanly."""
    from lib.guards.semgrep_guard import validate_rules_with_semgrep

    with tempfile.TemporaryDirectory() as tmp_dir:
      rule_file = _write_text(
          os.path.join(tmp_dir, "python", "SCAR-LOCAL-SEC-0001.yaml"),
          "rules:\n"
          "  - id: SCAR-LOCAL-SEC-0001\n"
          "    languages: [python]\n"
          "    severity: ERROR\n"
          "    message: 'Avoid eval.'\n"
          "    pattern: eval(...)\n"
          "    metadata:\n"
          "      scar_id: SCAR-LOCAL-SEC-0001\n"
          "      license: MIT\n",
      )
      args_log = os.path.join(tmp_dir, "semgrep_args.json")
      fake_ok = _write_executable(
          os.path.join(tmp_dir, "bin", "semgrep-ok"),
          "#!/usr/bin/env python3\n"
          "import json, sys\n"
          f"with open({args_log!r}, 'w', encoding='utf-8') as fh:\n"
          "  fh.write(json.dumps(sys.argv[1:]))\n"
          "print(json.dumps({'results': [], 'errors': []}))\n",
      )
      status, errors = validate_rules_with_semgrep(
          rule_file,
          repo_root=tmp_dir,
          semgrep_path=fake_ok,
          use_host_pool=False,
      )
      self.assertEqual(status, "PASSED")
      self.assertEqual(errors, ())
      with open(args_log, "r", encoding="utf-8") as handle:
        recorded_args = json.loads(handle.read())
      self.assertIn("--metrics=off", recorded_args)
      self.assertIn("--disable-version-check", recorded_args)
      self.assertIn("--config", recorded_args)
      cfg_idx = recorded_args.index("--config")
      self.assertEqual(recorded_args[cfg_idx + 1], os.path.abspath(rule_file))

      fake_err = _write_executable(
          os.path.join(tmp_dir, "bin", "semgrep-err"),
          "#!/usr/bin/env python3\n"
          "import json, sys\n"
          "print(json.dumps({'results': [], 'errors': [{'message': 'Invalid pattern syntax'}]}))\n"
          "sys.exit(2)\n",
      )
      status_err, err_msgs = validate_rules_with_semgrep(
          rule_file,
          repo_root=tmp_dir,
          semgrep_path=fake_err,
          use_host_pool=False,
      )
      self.assertEqual(status_err, "ERROR")
      self.assertTrue(
          any("Invalid pattern syntax" in msg for msg in err_msgs),
          err_msgs,
      )

      # Missing semgrep degrades safely.
      status_skip, skip_errs = validate_rules_with_semgrep(
          rule_file,
          repo_root=tmp_dir,
          env={"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
          use_host_pool=False,
      )
      self.assertEqual(status_skip, "SKIPPED_MISSING_SEMGREP")
      self.assertEqual(skip_errs, ())

      # Non-.yaml/.yml single file fails closed (GH-534 BLOCKER-4).
      txt_file = _write_text(os.path.join(tmp_dir, "not_a_rule.txt"), "rules: []\n")
      status_txt, txt_errs = validate_rules_with_semgrep(
          txt_file,
          repo_root=tmp_dir,
          semgrep_path=fake_ok,
          use_host_pool=False,
      )
      self.assertEqual(status_txt, "ERROR")
      self.assertTrue(
          any(".yaml" in msg and ".yml" in msg for msg in txt_errs),
          txt_errs,
      )


class TestAuthoredRuleEndToEndFallback(unittest.TestCase):
  """GH-534 Slice 2: Authored project/user Semgrep rules integrate with scan discovery and missing-semgrep prose fallback."""

  def test_authored_project_rule_auto_discovers_and_falls_back_to_prose_when_semgrep_missing(
      self,
  ) -> None:
    """SemgrepRuleAuthor writes .workflow/rules/<lang>/<ID>.yaml discovered by run_semgrep_scan and query_scars fallback."""
    from lib.guards.semgrep_guard import resolve_default_rule_tiers, select_rule_packs
    from lib.guards.semgrep_rules import detect_yaml_parser
    from lib.scars.db import query_scars
    from lib.scars.miner import MinedScarRecord, SqliteScarStore
    from lib.scars.rule_authoring import SemgrepRuleAuthor

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with tempfile.TemporaryDirectory() as tmp_dir:
      fake_home = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "project")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(ws_dir, exist_ok=True)
      proj_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
      saved = SqliteScarStore().save_scar(
          proj_db,
          MinedScarRecord(
              title="Block Dynamic Eval Execution",
              category="SEC",
              wound="Using Python eval ran arbitrary code strings.",
              trap="Callers assumed configuration strings were static.",
              reflex="Avoid Python eval and parse structured JSON instead.",
              socratic_probe="Does this Python module avoid eval on dynamic strings?",
          ),
          tier="project",
      )
      scar_id = saved["scarId"]

      from lib.signal_trap import SignalTrap
      self.addCleanup(SignalTrap.reset_instance)
      fake_semgrep = _write_executable(
          os.path.join(tmp_dir, "bin", "semgrep"),
          "#!/usr/bin/env python3\n"
          "import json\n"
          "print(json.dumps({'results': [], 'errors': []}))\n",
      )
      with mock.patch.dict(
          os.environ,
          {"WORKFLOW_LOCK_DIR": os.path.join(tmp_dir, "locks")},
          clear=False,
      ):
        result = SemgrepRuleAuthor().author_and_automate(
            db_path=proj_db,
            scar_id=scar_id,
            scar_tier="project",
            rule_tier="project",
            language="python",
            pattern="eval(...)",
            lifecycle="automated",
            workspace_dir=ws_dir,
            home_dir=fake_home,
            semgrep_path=fake_semgrep,
        )
      self.assertEqual(result.lifecycle, "automated")
      self.assertEqual(
          result.enforced_by,
          f"semgrep:.workflow/rules/python/{scar_id}.yaml",
      )
      self.assertTrue(os.path.isfile(result.rule_path))

      # Auto-discovered project tier picks up the newly authored rule pack.
      tiers = resolve_default_rule_tiers(
          repo_root=ws_dir,
          home_dir=fake_home,
          rules_dir=os.path.join(tmp_dir, "no_bundled"),
      )
      self.assertEqual(tiers, (os.path.abspath(os.path.join(ws_dir, ".workflow", "rules")),))
      packs = select_rule_packs(["python"], rules_dir=tiers[0])
      self.assertEqual(
          packs,
          (os.path.abspath(os.path.join(ws_dir, ".workflow", "rules", "python")),),
      )

      # When semgrep is installed, default hot query excludes automated scar.
      hits_with_semgrep = query_scars(proj_db, query="eval", language="python")
      self.assertEqual([h["id"] for h in hits_with_semgrep], [])

      # When semgrep is absent, missing_enforcers=("semgrep",) restores prose scar automatically.
      hits_missing_semgrep = query_scars(
          proj_db,
          query="eval",
          language="python",
          missing_enforcers=("semgrep",),
      )
      self.assertEqual([h["id"] for h in hits_missing_semgrep], [scar_id])


class TestSemgrepConcurrencyBudgetAndMakefileDedup(unittest.TestCase):
  """Tests hardware-scaled Semgrep -j/--timeout budgeting, host slot pool, and Makefile dedup (GH-633)."""

  def test_resolve_semgrep_jobs_and_max_concurrent_scale_with_cpus(self) -> None:
    """resolve_semgrep_jobs and resolve_semgrep_max_concurrent scale cleanly from C and reject invalid values."""
    from lib.guards.semgrep_guard import (
        resolve_semgrep_jobs,
        resolve_semgrep_max_concurrent,
    )

    for cpus, exp_jobs, exp_conc in (
        (1, 1, 1),
        (2, 1, 1),
        (4, 2, 1),
        (8, 4, 1),
        (16, 4, 2),
        (32, 4, 2),
    ):
      with self.subTest(cpus=cpus):
        self.assertEqual(resolve_semgrep_jobs("auto", available_cpus=cpus), exp_jobs)
        self.assertEqual(
            resolve_semgrep_max_concurrent("auto", available_cpus=cpus),
            exp_conc,
        )

    self.assertEqual(resolve_semgrep_jobs(3, available_cpus=16), 3)
    self.assertEqual(resolve_semgrep_jobs("2", available_cpus=16), 2)
    self.assertEqual(resolve_semgrep_max_concurrent(4, available_cpus=16), 4)

    for bad in (0, -1, True, False, "fast", "0"):
      with self.subTest(bad=bad):
        with self.assertRaises(ValueError):
          resolve_semgrep_jobs(bad, available_cpus=16)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
          resolve_semgrep_max_concurrent(bad, available_cpus=16)  # type: ignore[arg-type]

  def test_validate_rules_and_small_scans_force_j1_while_repo_scans_scale_and_set_timeout(
      self,
  ) -> None:
    """validate_rules_with_semgrep and <=4 file scans force -j 1; >4 file scans use scaled -j and --timeout."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      argv_log = os.path.join(tmp_dir, "argv.jsonl")
      stub_semgrep = _write_executable(
          os.path.join(tmp_dir, "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, sys\n"
              f"with open({argv_log!r}, 'a', encoding='utf-8') as fh:\n"
              "  fh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
              "print(json.dumps({'results': [], 'errors': []}))\n"
          ),
      )
      rules_dir = os.path.join(tmp_dir, "rules")
      _write_text(
          os.path.join(rules_dir, "python", "SCAR-TEST-9999.yaml"),
          "rules:\n  - id: test\n    languages: [python]\n    message: m\n    severity: ERROR\n    pattern: eval(...)\n",
      )

      from lib.signal_trap import SignalTrap
      self.addCleanup(SignalTrap.reset_instance)
      lock_dir = os.path.join(tmp_dir, "locks")
      with mock.patch("lib.guards.semgrep_guard.detect_available_cpus", return_value=16):
        # 1. validate_rules_with_semgrep -> -j 1 and --timeout 30
        val_status, val_errs = validate_rules_with_semgrep(
            rules_dir,
            repo_root=tmp_dir,
            semgrep_path=stub_semgrep,
            lock_dir=lock_dir,
        )
        self.assertEqual(val_status, "PASSED", val_errs)

        # 2. Exact upper boundary of small scan (4 files <= 4) -> forces -j 1 even on 16 cores.
        small_dir = os.path.join(tmp_dir, "small_repo")
        for idx in range(4):
          _write_text(os.path.join(small_dir, f"mod_{idx}.py"), "x = 1\n")
        small_res = run_semgrep_scan(
            small_dir,
            repo_root=small_dir,
            rules_dir=rules_dir,
            semgrep_path=stub_semgrep,
            include_default_tiers=False,
            lock_dir=lock_dir,
        )
        self.assertEqual(small_res.status, "PASSED", small_res.errors)

        # 3. Exact lower boundary of repo scan (5 files > 4) -> -j 4 and --timeout 30 on 16 cores.
        big_dir = os.path.join(tmp_dir, "big_repo")
        for idx in range(5):
          _write_text(os.path.join(big_dir, f"mod_{idx}.py"), "x = 1\n")
        big_res = run_semgrep_scan(
            big_dir,
            repo_root=big_dir,
            rules_dir=rules_dir,
            semgrep_path=stub_semgrep,
            include_default_tiers=False,
            lock_dir=lock_dir,
        )
        self.assertEqual(big_res.status, "PASSED", big_res.errors)

        # 4. Env overrides MAKEFLOW_SEMGREP_JOBS and MAKEFLOW_SEMGREP_RULE_TIMEOUT apply to repo scans.
        env_res = run_semgrep_scan(
            big_dir,
            repo_root=big_dir,
            rules_dir=rules_dir,
            semgrep_path=stub_semgrep,
            include_default_tiers=False,
            lock_dir=lock_dir,
            env={
                "PATH": os.environ.get("PATH", ""),
                "MAKEFLOW_SEMGREP_JOBS": "2",
                "MAKEFLOW_SEMGREP_RULE_TIMEOUT": "45.5",
            },
        )
        self.assertEqual(env_res.status, "PASSED", env_res.errors)

      with open(argv_log, "r", encoding="utf-8") as fh:
        invocations = [json.loads(line) for line in fh if line.strip()]
      self.assertEqual(len(invocations), 4)

      def _flag_val(argv: list[str], flag: str) -> str:
        idx = argv.index(flag)
        return argv[idx + 1]

      self.assertEqual(_flag_val(invocations[0], "-j"), "1")
      self.assertEqual(_flag_val(invocations[0], "--timeout"), "30")
      self.assertEqual(_flag_val(invocations[1], "-j"), "1")
      self.assertEqual(_flag_val(invocations[1], "--timeout"), "30")
      self.assertEqual(_flag_val(invocations[2], "-j"), "4")
      self.assertEqual(_flag_val(invocations[2], "--timeout"), "30")
      self.assertEqual(_flag_val(invocations[3], "-j"), "2")
      self.assertEqual(_flag_val(invocations[3], "--timeout"), "46")

  def test_run_semgrep_scan_gates_with_host_pool_and_fails_closed_on_timeout(
      self,
  ) -> None:
    """run_semgrep_scan acquires pools/semgrep slot and reports active holder diagnostics on timeout."""
    from lib.concurrency_gate import AtomicSlotPool
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.signal_trap import SignalTrap

    self.addCleanup(SignalTrap.reset_instance)

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      _write_text(
          os.path.join(rules_dir, "python", "SCAR-TEST-9998.yaml"),
          "rules:\n  - id: test\n    languages: [python]\n    message: m\n    severity: ERROR\n    pattern: eval(...)\n",
      )
      target_dir = os.path.join(tmp_dir, "src")
      _write_text(os.path.join(target_dir, "a.py"), "x = 1\n")
      lock_dir = os.path.join(tmp_dir, "locks")
      slot_seen_file = os.path.join(tmp_dir, "slot_seen.txt")
      stub_semgrep = _write_executable(
          os.path.join(tmp_dir, "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, os\n"
              f"pool_dir = os.path.join({lock_dir!r}, 'pools', 'semgrep')\n"
              "entries = sorted(os.listdir(pool_dir)) if os.path.isdir(pool_dir) else []\n"
              f"with open({slot_seen_file!r}, 'w', encoding='utf-8') as fh:\n"
              "  fh.write('\\n'.join(entries))\n"
              "print(json.dumps({'results': [], 'errors': []}))\n"
          ),
      )

      # Verify slot is actively held while semgrep executes and released afterward.
      res_ok = run_semgrep_scan(
          target_dir,
          repo_root=target_dir,
          rules_dir=rules_dir,
          semgrep_path=stub_semgrep,
          include_default_tiers=False,
          max_concurrent_runs=1,
          lock_dir=lock_dir,
      )
      self.assertEqual(res_ok.status, "PASSED", res_ok.errors)
      with open(slot_seen_file, "r", encoding="utf-8") as fh:
        self.assertIn("slot-0.lock", fh.read())
      self.assertEqual(os.listdir(os.path.join(lock_dir, "pools", "semgrep")), [])

      # Holding the sole slot causes a short-timeout scan to fail closed with holder diagnostics.
      holder_pool = AtomicSlotPool(
          "semgrep",
          max_slots=1,
          lock_dir=lock_dir,
          workspace_path="/ws/busy-holder",
          register_signal_trap=False,
      )
      with holder_pool.acquire():
        res_timeout = run_semgrep_scan(
            target_dir,
            repo_root=target_dir,
            rules_dir=rules_dir,
            semgrep_path=stub_semgrep,
            include_default_tiers=False,
            max_concurrent_runs=1,
            lock_wait_seconds=0.02,
            lock_dir=lock_dir,
        )
      self.assertEqual(res_timeout.status, "ERROR")
      self.assertTrue(
          any("busy-holder" in err and str(os.getpid()) in err for err in res_timeout.errors),
          f"Expected active holder diagnostic, got {res_timeout.errors}",
      )

  def test_makefile_test_runs_validate_rules_once_while_standalone_validate_runs_it(
      self,
  ) -> None:
    """make test invokes semgrep --validate-rules once (via test-static); standalone make validate still invokes it."""
    import subprocess

    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp_tests = os.path.join(tmp_dir, "tests")
      _write_text(
          os.path.join(tmp_tests, "test_dummy.py"),
          (
              "import unittest\n"
              "class TestDummy(unittest.TestCase):\n"
              "  def test_ok(self):\n"
              "    self.assertTrue(True)\n"
          ),
      )
      validate_log = os.path.join(tmp_dir, "semgrep_check_calls.jsonl")
      stub_venv = os.path.join(tmp_dir, "stub_venv")
      # Intercept Makefile's $(VENV_PYTHON) calls to scripts/semgrep_check.py directly
      # so the test stays hermetic even when REPO_ROOT/.venv/bin/semgrep exists (for example in CI).
      _write_executable(
          os.path.join(stub_venv, "bin", "python"),
          (
              f"#!{sys.executable}\n"
              "import json, sys\n"
              f"with open({validate_log!r}, 'a', encoding='utf-8') as fh:\n"
              "  fh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
          ),
      )
      # Makefile sets VENV_PYTHON=$(VENV_DIR)/bin/python only when both bin/python and bin/semgrep exist.
      _write_executable(
          os.path.join(stub_venv, "bin", "semgrep"),
          "#!/bin/sh\nexit 0\n",
      )
      env = dict(os.environ)
      env["WORKFLOW_LOCK_DIR"] = os.path.join(tmp_dir, "locks")

      # 1. make test should invoke semgrep_check.py exactly twice: 1x --validate-rules + 1x repo scan.
      proc_test = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              os.path.join(REPO_ROOT, "Makefile"),
              "test",
              f"TESTS_DIR={tmp_tests}",
              f"VENV_DIR={stub_venv}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc_test.returncode,
          0,
          f"make test failed:\nSTDOUT:\n{proc_test.stdout}\nSTDERR:\n{proc_test.stderr}",
      )
      with open(validate_log, "r", encoding="utf-8") as fh:
        test_calls = [json.loads(line) for line in fh if line.strip()]
      self.assertEqual(
          len(test_calls),
          2,
          f"Expected exactly 2 semgrep_check.py calls during make test (1 rule validation + 1 repo scan), got {len(test_calls)}: {test_calls}",
      )
      for call_argv in test_calls:
        self.assertTrue(call_argv, f"Unexpected empty argv in {test_calls}")
        self.assertEqual(os.path.basename(call_argv[0]), "semgrep_check.py")
        self.assertIn("--strict", call_argv)
      validate_calls_in_test = [
          call_argv for call_argv in test_calls if "--validate-rules" in call_argv
      ]
      scan_calls_in_test = [
          call_argv for call_argv in test_calls if "--validate-rules" not in call_argv
      ]
      self.assertEqual(
          len(validate_calls_in_test),
          1,
          f"Expected make test to invoke --validate-rules once, got {validate_calls_in_test}",
      )
      self.assertEqual(
          len(scan_calls_in_test),
          1,
          f"Expected make test to invoke repo scan once, got {scan_calls_in_test}",
      )

      # 2. Standalone make validate still runs semgrep rule validation once.
      os.remove(validate_log)
      proc_val = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              os.path.join(REPO_ROOT, "Makefile"),
              "validate",
              f"VENV_DIR={stub_venv}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc_val.returncode,
          0,
          f"make validate failed:\nSTDOUT:\n{proc_val.stdout}\nSTDERR:\n{proc_val.stderr}",
      )
      with open(validate_log, "r", encoding="utf-8") as fh:
        val_calls = [json.loads(line) for line in fh if line.strip()]
      self.assertEqual(
          len(val_calls),
          1,
          f"Expected standalone make validate to run 1 semgrep rule validation, got {len(val_calls)}",
      )
      self.assertEqual(os.path.basename(val_calls[0][0]), "semgrep_check.py")
      self.assertIn("--validate-rules", val_calls[0])
      self.assertIn("--strict", val_calls[0])

  def test_makefile_all_runs_agy_validate_and_semgrep_rule_validate_once(
      self,
  ) -> None:
    """make all runs agy plugin validate --strict and semgrep --validate-rules once each (GH-686)."""
    import subprocess

    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp_tests = os.path.join(tmp_dir, "tests")
      _write_text(
          os.path.join(tmp_tests, "test_dummy.py"),
          (
              "import unittest\n"
              "class TestDummy(unittest.TestCase):\n"
              "  def test_ok(self):\n"
              "    self.assertTrue(True)\n"
          ),
      )
      semgrep_log = os.path.join(tmp_dir, "semgrep_all_calls.jsonl")
      agy_log = os.path.join(tmp_dir, "agy_all_calls.jsonl")
      stub_venv = os.path.join(tmp_dir, "stub_venv")
      stub_bin = os.path.join(tmp_dir, "stub_bin")
      _write_executable(
          os.path.join(stub_venv, "bin", "python"),
          (
              f"#!{sys.executable}\n"
              "import json, sys\n"
              f"with open({semgrep_log!r}, 'a', encoding='utf-8') as fh:\n"
              "  fh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
          ),
      )
      _write_executable(
          os.path.join(stub_venv, "bin", "semgrep"),
          "#!/bin/sh\nexit 0\n",
      )
      _write_executable(
          os.path.join(stub_bin, "agy"),
          (
              f"#!{sys.executable}\n"
              "import json, sys\n"
              f"with open({agy_log!r}, 'a', encoding='utf-8') as fh:\n"
              "  fh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
          ),
      )
      env = dict(os.environ)
      env["WORKFLOW_LOCK_DIR"] = os.path.join(tmp_dir, "locks")
      env["PATH"] = f"{stub_bin}{os.pathsep}{env.get('PATH', '')}"

      proc_all = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              os.path.join(REPO_ROOT, "Makefile"),
              "all",
              f"TESTS_DIR={tmp_tests}",
              f"VENV_DIR={stub_venv}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc_all.returncode,
          0,
          f"make all failed:\nSTDOUT:\n{proc_all.stdout}\nSTDERR:\n{proc_all.stderr}",
      )
      with open(semgrep_log, "r", encoding="utf-8") as fh:
        semgrep_calls = [json.loads(line) for line in fh if line.strip()]
      validate_calls = [c for c in semgrep_calls if "--validate-rules" in c]
      scan_calls = [c for c in semgrep_calls if "--validate-rules" not in c]
      self.assertEqual(
          len(validate_calls),
          1,
          f"Expected make all to invoke --validate-rules once, got {validate_calls}",
      )
      self.assertEqual(
          len(scan_calls),
          1,
          f"Expected make all to invoke repo scan once, got {scan_calls}",
      )
      with open(agy_log, "r", encoding="utf-8") as fh:
        agy_calls = [json.loads(line) for line in fh if line.strip()]
      self.assertEqual(
          len(agy_calls),
          1,
          f"Expected make all to invoke agy plugin validate once, got {agy_calls}",
      )
      self.assertEqual(agy_calls[0][:2], ["plugin", "validate"])
      self.assertIn("--strict", agy_calls[0])


class TestSemgrepPopenAndScopedSignalTrap(unittest.TestCase):
  """Scoped SignalTrap, subprocess.Popen lifecycle, and slot ordering (GH-642)."""

  def setUp(self) -> None:
    """Saves OS signal handlers and resets global SignalTrap singleton."""
    from lib.signal_trap import SignalTrap

    self._orig_sigterm = signal.getsignal(signal.SIGTERM)
    self._orig_sigint = signal.getsignal(signal.SIGINT)
    SignalTrap.reset_instance()
    self.addCleanup(self._restore_signals)

  def _restore_signals(self) -> None:
    """Restores OS signal handlers and cleans global SignalTrap singleton."""
    from lib.signal_trap import SignalTrap

    SignalTrap.reset_instance()
    signal.signal(signal.SIGTERM, self._orig_sigterm)
    signal.signal(signal.SIGINT, self._orig_sigint)

  @staticmethod
  def _make_stub_env(tmp_dir: str) -> tuple[str, str, str, str]:
    """Creates minimal rule pack, target file, lock dir, and fast stub semgrep."""
    rules_dir = os.path.join(tmp_dir, "rules")
    _write_text(
        os.path.join(rules_dir, "python", "SCAR-TEST-6420.yaml"),
        "rules:\n  - id: test\n    languages: [python]\n    message: m\n    severity: ERROR\n    pattern: eval(...)\n",
    )
    target_dir = os.path.join(tmp_dir, "src")
    _write_text(os.path.join(target_dir, "a.py"), "x = 1\n")
    lock_dir = os.path.join(tmp_dir, "locks")
    stub_semgrep = _write_executable(
        os.path.join(tmp_dir, "bin", "semgrep"),
        (
            f"#!{sys.executable}\n"
            "import json\n"
            "print(json.dumps({'results': [], 'errors': []}))\n"
        ),
    )
    return rules_dir, target_dir, lock_dir, stub_semgrep

  def test_run_and_validate_use_popen_restore_signal_handlers_and_skip_global_singleton(
      self,
  ) -> None:
    """run_semgrep_scan and validate_rules_with_semgrep launch Popen and restore prior OS handlers without mutating global SignalTrap."""
    from lib.concurrency_gate import AtomicSlotPool
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.signal_trap import SignalTrap

    def custom_term(signum, frame):
      return None

    def custom_int(signum, frame):
      return None

    signal.signal(signal.SIGTERM, custom_term)
    signal.signal(signal.SIGINT, custom_int)

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir, target_dir, lock_dir, stub_semgrep = self._make_stub_env(tmp_dir)
      real_popen = subprocess.Popen
      popen_calls: list[list[str]] = []

      def _spy_popen(cmd, *args, **kwargs):
        popen_calls.append(list(cmd))
        return real_popen(cmd, *args, **kwargs)

      with (
          mock.patch("subprocess.Popen", side_effect=_spy_popen),
          mock.patch(
              "subprocess.run",
              side_effect=AssertionError("subprocess.run must not be called"),
          ),
      ):
        scan_res = run_semgrep_scan(
            target_dir,
            repo_root=target_dir,
            rules_dir=rules_dir,
            semgrep_path=stub_semgrep,
            include_default_tiers=False,
            max_concurrent_runs=1,
            lock_dir=lock_dir,
        )
        self.assertEqual(scan_res.status, "PASSED", scan_res.errors)
        self.assertIs(signal.getsignal(signal.SIGTERM), custom_term)
        self.assertIs(signal.getsignal(signal.SIGINT), custom_int)
        self.assertIsNone(SignalTrap._instance)

        val_status, val_errs = validate_rules_with_semgrep(
            rules_dir,
            repo_root=target_dir,
            semgrep_path=stub_semgrep,
            max_concurrent_runs=1,
            lock_dir=lock_dir,
        )
        self.assertEqual(val_status, "PASSED", val_errs)
        self.assertIs(signal.getsignal(signal.SIGTERM), custom_term)
        self.assertIs(signal.getsignal(signal.SIGINT), custom_int)
        self.assertIsNone(SignalTrap._instance)

        # ConcurrencyGateTimeoutError path also restores OS handlers.
        holder = AtomicSlotPool(
            "semgrep",
            max_slots=1,
            lock_dir=lock_dir,
            workspace_path="/ws/holder",
            register_signal_trap=False,
        )
        with holder.acquire():
          timeout_res = run_semgrep_scan(
              target_dir,
              repo_root=target_dir,
              rules_dir=rules_dir,
              semgrep_path=stub_semgrep,
              include_default_tiers=False,
              max_concurrent_runs=1,
              lock_wait_seconds=0.01,
              lock_dir=lock_dir,
          )
        self.assertEqual(timeout_res.status, "ERROR")
        self.assertIs(signal.getsignal(signal.SIGTERM), custom_term)
        self.assertIs(signal.getsignal(signal.SIGINT), custom_int)
        self.assertIsNone(SignalTrap._instance)

      self.assertEqual(len(popen_calls), 2)

  def test_scan_timeout_terminates_and_reaps_child_before_releasing_pool_slot(
      self,
  ) -> None:
    """TimeoutExpired terminates and reaps the child before releasing pools/semgrep and restores OS handlers."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )

    def custom_term(signum, frame):
      return None

    def custom_int(signum, frame):
      return None

    signal.signal(signal.SIGTERM, custom_term)
    signal.signal(signal.SIGINT, custom_int)

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir, target_dir, lock_dir, stub_semgrep = self._make_stub_env(tmp_dir)
      slot_path = os.path.join(lock_dir, "pools", "semgrep", "slot-0.lock")

      for mode in ("scan", "validate"):
        events: list[str] = []
        alive = {"running": True}

        fake_proc = mock.MagicMock()
        fake_proc.stdout = mock.MagicMock()
        fake_proc.stderr = mock.MagicMock()
        fake_proc.poll.side_effect = lambda: None if alive["running"] else -signal.SIGTERM

        def _fake_communicate(timeout=None):
          events.append(f"communicate_slot={os.path.isdir(slot_path)}")
          raise subprocess.TimeoutExpired(cmd=["semgrep"], timeout=timeout or 1)

        def _fake_terminate():
          events.append(f"terminate_slot={os.path.isdir(slot_path)}")

        def _fake_wait(timeout=None):
          events.append(f"wait_slot={os.path.isdir(slot_path)}")
          alive["running"] = False
          return -signal.SIGTERM

        fake_proc.communicate.side_effect = _fake_communicate
        fake_proc.terminate.side_effect = _fake_terminate
        fake_proc.wait.side_effect = _fake_wait

        with mock.patch("subprocess.Popen", return_value=fake_proc):
          if mode == "scan":
            res = run_semgrep_scan(
                target_dir,
                repo_root=target_dir,
                rules_dir=rules_dir,
                semgrep_path=stub_semgrep,
                include_default_tiers=False,
                max_concurrent_runs=1,
                lock_dir=lock_dir,
                timeout=0.5,
            )
            self.assertEqual(res.status, "ERROR")
          else:
            status, errs = validate_rules_with_semgrep(
                rules_dir,
                repo_root=target_dir,
                semgrep_path=stub_semgrep,
                max_concurrent_runs=1,
                lock_dir=lock_dir,
                timeout=0.5,
            )
            self.assertEqual(status, "ERROR", errs)

        self.assertEqual(
            events,
            [
                "communicate_slot=True",
                "terminate_slot=True",
                "wait_slot=True",
            ],
            f"Unexpected timeout cleanup ordering for {mode}: {events}",
        )
        fake_proc.stdout.close.assert_called_once()
        fake_proc.stderr.close.assert_called_once()
        self.assertFalse(os.path.exists(slot_path))
        self.assertIs(signal.getsignal(signal.SIGTERM), custom_term)
        self.assertIs(signal.getsignal(signal.SIGINT), custom_int)

  def test_worker_thread_execution_leaves_main_thread_signal_handlers_untouched(
      self,
  ) -> None:
    """Running scans on a non-main thread skips SignalTrap install and preserves main-thread OS handlers."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.signal_trap import SignalTrap

    def custom_term(signum, frame):
      return None

    def custom_int(signum, frame):
      return None

    signal.signal(signal.SIGTERM, custom_term)
    signal.signal(signal.SIGINT, custom_int)

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir, target_dir, lock_dir, stub_semgrep = self._make_stub_env(tmp_dir)
      outcomes: dict[str, object] = {}

      def _worker() -> None:
        outcomes["scan"] = run_semgrep_scan(
            target_dir,
            repo_root=target_dir,
            rules_dir=rules_dir,
            semgrep_path=stub_semgrep,
            include_default_tiers=False,
            max_concurrent_runs=1,
            lock_dir=lock_dir,
        )
        outcomes["validate"] = validate_rules_with_semgrep(
            rules_dir,
            repo_root=target_dir,
            semgrep_path=stub_semgrep,
            max_concurrent_runs=1,
            lock_dir=lock_dir,
        )

      thread = threading.Thread(target=_worker)
      thread.start()
      thread.join(timeout=10.0)
      self.assertFalse(thread.is_alive())
      self.assertEqual(outcomes["scan"].status, "PASSED")
      self.assertEqual(outcomes["validate"][0], "PASSED")
      self.assertIs(signal.getsignal(signal.SIGTERM), custom_term)
      self.assertIs(signal.getsignal(signal.SIGINT), custom_int)
      self.assertIsNone(SignalTrap._instance)
      self.assertEqual(os.listdir(os.path.join(lock_dir, "pools", "semgrep")), [])

  def test_sigterm_cleanup_terminates_reaps_escalates_before_slot_release_and_sys_exit(
      self,
  ) -> None:
    """Scoped SignalTrap terminates, escalates to SIGKILL when needed, reaps child, and releases slot in order before sys.exit."""
    from lib.concurrency_gate import SlotLease
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.signal_trap import SignalTrap

    def custom_term(signum, frame):
      return None

    def custom_int(signum, frame):
      return None

    signal.signal(signal.SIGTERM, custom_term)
    signal.signal(signal.SIGINT, custom_int)

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir, target_dir, lock_dir, stub_semgrep = self._make_stub_env(tmp_dir)
      slot_path = os.path.join(lock_dir, "pools", "semgrep", "slot-0.lock")
      real_release = SlotLease.release
      real_reap = SignalTrap.reap_zombies

      for mode, stubborn in (
          ("scan", False),
          ("validate", False),
          ("scan", True),
          ("validate", True),
      ):
        events: list[str] = []
        alive = {"running": True}
        wait_calls = {"count": 0}

        fake_proc = mock.MagicMock()
        fake_proc.stdout = mock.MagicMock()
        fake_proc.stderr = mock.MagicMock()
        fake_proc.poll.side_effect = (
            lambda: None if alive["running"] else (-signal.SIGKILL if stubborn else -signal.SIGTERM)
        )

        def _fake_communicate(timeout=None):
          handler = signal.getsignal(signal.SIGTERM)
          self.assertTrue(callable(handler))
          handler(signal.SIGTERM, None)
          return ("", "")

        def _fake_terminate():
          events.append(f"terminate_slot={os.path.isdir(slot_path)}")

        def _fake_wait(timeout=None):
          wait_calls["count"] += 1
          if stubborn and wait_calls["count"] == 1:
            events.append(f"wait_timeout_slot={os.path.isdir(slot_path)}")
            raise subprocess.TimeoutExpired(cmd=["semgrep"], timeout=timeout or 0.1)
          if stubborn:
            events.append(f"wait_after_kill_slot={os.path.isdir(slot_path)}")
            alive["running"] = False
            return -signal.SIGKILL
          events.append(f"wait_slot={os.path.isdir(slot_path)}")
          alive["running"] = False
          return -signal.SIGTERM

        def _fake_kill():
          events.append(f"kill_slot={os.path.isdir(slot_path)}")

        def _spy_reap():
          events.append(f"reap_zombies_slot={os.path.isdir(slot_path)}")
          return real_reap()

        def _spy_release(lease_self):
          if not lease_self.released:
            events.append(f"lease_release_alive={alive['running']}")
          return real_release(lease_self)

        def _spy_exit(code):
          events.append(f"sys_exit={code}")
          raise SystemExit(code)

        fake_proc.communicate.side_effect = _fake_communicate
        fake_proc.terminate.side_effect = _fake_terminate
        fake_proc.wait.side_effect = _fake_wait
        fake_proc.kill.side_effect = _fake_kill

        with (
            mock.patch("subprocess.Popen", return_value=fake_proc),
            mock.patch.object(SignalTrap, "reap_zombies", staticmethod(_spy_reap)),
            mock.patch.object(SlotLease, "release", _spy_release),
            mock.patch("lib.signal_trap.sys.exit", side_effect=_spy_exit),
        ):
          with self.assertRaises(SystemExit) as ctx:
            if mode == "scan":
              run_semgrep_scan(
                  target_dir,
                  repo_root=target_dir,
                  rules_dir=rules_dir,
                  semgrep_path=stub_semgrep,
                  include_default_tiers=False,
                  max_concurrent_runs=1,
                  lock_dir=lock_dir,
              )
            else:
              validate_rules_with_semgrep(
                  rules_dir,
                  repo_root=target_dir,
                  semgrep_path=stub_semgrep,
                  max_concurrent_runs=1,
                  lock_dir=lock_dir,
              )

        self.assertEqual(ctx.exception.code, 128 + signal.SIGTERM)
        expected_events = (
            [
                "terminate_slot=True",
                "wait_timeout_slot=True",
                "kill_slot=True",
                "wait_after_kill_slot=True",
                "reap_zombies_slot=True",
                "lease_release_alive=False",
                "reap_zombies_slot=False",
                f"sys_exit={128 + signal.SIGTERM}",
            ]
            if stubborn
            else [
                "terminate_slot=True",
                "wait_slot=True",
                "reap_zombies_slot=True",
                "lease_release_alive=False",
                "reap_zombies_slot=False",
                f"sys_exit={128 + signal.SIGTERM}",
            ]
        )
        self.assertEqual(
            events,
            expected_events,
            f"Unexpected signal cleanup order for mode={mode}, stubborn={stubborn}: {events}",
        )
        self.assertFalse(os.path.exists(slot_path))
        self.assertIs(signal.getsignal(signal.SIGTERM), custom_term)
        self.assertIs(signal.getsignal(signal.SIGINT), custom_int)
        self.assertIsNone(SignalTrap._instance)

  def test_live_subprocess_sigterm_terminates_child_before_slot_release_and_escalates_sigkill(
      self,
  ) -> None:
    """Real POSIX SIGTERM terminates and reaps child semgrep (with SIGKILL escalation) before releasing pools/semgrep."""
    from lib.concurrency_gate import is_pid_alive

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir, target_dir, lock_dir, _fast_stub = self._make_stub_env(tmp_dir)
      slot_path = os.path.join(lock_dir, "pools", "semgrep", "slot-0.lock")

      for case_name, mode, ignore_sigterm in (
          ("scan_graceful", "scan", False),
          ("validate_graceful", "validate", False),
          ("scan_sigkill_escalation", "scan", True),
      ):
        case_dir = os.path.join(tmp_dir, case_name)
        os.makedirs(case_dir, exist_ok=True)
        pid_file = os.path.join(case_dir, "child.pid")
        events_file = os.path.join(case_dir, "child_events.json")

        if ignore_sigterm:
          stub_body = (
              f"#!{sys.executable}\n"
              "import os, signal, time\n"
              "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
              f"tmp_pid = {pid_file!r} + '.tmp'\n"
              "with open(tmp_pid, 'w', encoding='utf-8') as fh:\n"
              "  fh.write(str(os.getpid()))\n"
              f"os.replace(tmp_pid, {pid_file!r})\n"
              "while True:\n"
              "  time.sleep(0.05)\n"
          )
        else:
          stub_body = (
              f"#!{sys.executable}\n"
              "import json, os, signal, sys, time\n"
              f"slot_path = {slot_path!r}\n"
              f"events_file = {events_file!r}\n"
              "def _on_term(signum, frame):\n"
              "  slot_on_sigterm = os.path.isdir(slot_path)\n"
              "  time.sleep(0.05)\n"
              "  slot_before_exit = os.path.isdir(slot_path)\n"
              "  tmp_ev = events_file + '.tmp'\n"
              "  with open(tmp_ev, 'w', encoding='utf-8') as fh:\n"
              "    json.dump({'slot_on_sigterm': slot_on_sigterm, 'slot_before_exit': slot_before_exit}, fh)\n"
              "  os.replace(tmp_ev, events_file)\n"
              "  sys.exit(0)\n"
              "signal.signal(signal.SIGTERM, _on_term)\n"
              f"tmp_pid = {pid_file!r} + '.tmp'\n"
              "with open(tmp_pid, 'w', encoding='utf-8') as fh:\n"
              "  fh.write(str(os.getpid()))\n"
              f"os.replace(tmp_pid, {pid_file!r})\n"
              "while True:\n"
              "  time.sleep(0.05)\n"
          )
        stub_semgrep = _write_executable(
            os.path.join(case_dir, "semgrep"), stub_body
        )

        if mode == "scan":
          call_stmt = (
              "semgrep_guard.run_semgrep_scan(\n"
              f"  {target_dir!r}, repo_root={target_dir!r}, rules_dir={rules_dir!r},\n"
              f"  semgrep_path={stub_semgrep!r}, include_default_tiers=False,\n"
              f"  max_concurrent_runs=1, lock_dir={lock_dir!r}\n"
              ")\n"
          )
        else:
          call_stmt = (
              "semgrep_guard.validate_rules_with_semgrep(\n"
              f"  {rules_dir!r}, repo_root={target_dir!r},\n"
              f"  semgrep_path={stub_semgrep!r}, max_concurrent_runs=1,\n"
              f"  lock_dir={lock_dir!r}\n"
              ")\n"
          )

        worker_code = (
            "import sys\n"
            f"sys.path.insert(0, {REPO_ROOT!r})\n"
            "from lib.guards import semgrep_guard\n"
            "semgrep_guard.DEFAULT_SEMGREP_TERMINATE_TIMEOUT_SECONDS = 0.15\n"
            + call_stmt
        )
        worker = subprocess.Popen(
            [sys.executable, "-c", worker_code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        child_pid = None
        try:
          deadline = time.monotonic() + 5.0
          while (
              (not os.path.isfile(pid_file) or not os.path.isdir(slot_path))
              and time.monotonic() < deadline
          ):
            time.sleep(0.02)
          self.assertTrue(
              os.path.isfile(pid_file),
              f"{case_name}: child semgrep did not start in time",
          )
          self.assertTrue(
              os.path.isdir(slot_path),
              f"{case_name}: pools/semgrep slot was not acquired",
          )
          with open(pid_file, "r", encoding="utf-8") as fh:
            child_pid = int(fh.read().strip())
          self.assertTrue(is_pid_alive(child_pid))

          worker.terminate()
          _out, err = worker.communicate(timeout=5.0)
          self.assertEqual(
              worker.returncode,
              128 + signal.SIGTERM,
              f"{case_name}: unexpected exit {worker.returncode}, stderr={err}",
          )
          self.assertFalse(
              is_pid_alive(child_pid),
              f"{case_name}: child semgrep PID {child_pid} survived parent SIGTERM",
          )
          self.assertFalse(
              os.path.exists(slot_path),
              f"{case_name}: pools/semgrep slot {slot_path} was not released",
          )
          if not ignore_sigterm:
            self.assertTrue(os.path.isfile(events_file))
            with open(events_file, "r", encoding="utf-8") as fh:
              child_events = json.load(fh)
            self.assertEqual(
                child_events,
                {"slot_on_sigterm": True, "slot_before_exit": True},
                f"{case_name}: slot released before child exited: {child_events}",
            )
        finally:
          if worker.poll() is None:
            worker.kill()
            worker.communicate()
          if child_pid is not None and is_pid_alive(child_pid):
            try:
              os.kill(child_pid, signal.SIGKILL)
            except OSError:
              pass

  def test_sigterm_in_spawn_window_terminates_child_before_slot_release(
      self,
  ) -> None:
    """SIGTERM arriving after Popen returns and before active_proc registration still terminates child before releasing slot (BLOCKER-1)."""
    from lib.concurrency_gate import SlotLease
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.signal_trap import SignalTrap

    def custom_term(signum, frame):
      return None

    def custom_int(signum, frame):
      return None

    signal.signal(signal.SIGTERM, custom_term)
    signal.signal(signal.SIGINT, custom_int)

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir, target_dir, lock_dir, stub_semgrep = self._make_stub_env(tmp_dir)
      slot_path = os.path.join(lock_dir, "pools", "semgrep", "slot-0.lock")
      events: list[str] = []
      alive = {"running": True}
      spawned = {"done": False, "fired": False}

      fake_proc = mock.MagicMock()
      fake_proc.stdout = mock.MagicMock()
      fake_proc.stderr = mock.MagicMock()
      fake_proc.poll.side_effect = lambda: None if alive["running"] else -signal.SIGTERM

      def _fake_terminate():
        events.append(f"terminate_slot={os.path.isdir(slot_path)}")

      def _fake_wait(timeout=None):
        events.append(f"wait_slot={os.path.isdir(slot_path)}")
        alive["running"] = False
        return -signal.SIGTERM

      fake_proc.terminate.side_effect = _fake_terminate
      fake_proc.wait.side_effect = _fake_wait

      def _fake_popen(*args, **kwargs):
        spawned["done"] = True
        return fake_proc

      real_rlock_cls = threading.RLock

      class _TriggerOnPostSpawnLock:
        def __init__(self):
          self._inner = real_rlock_cls()

        def __enter__(self):
          if spawned["done"] and not spawned["fired"]:
            spawned["fired"] = True
            handler = signal.getsignal(signal.SIGTERM)
            assert callable(handler)
            handler(signal.SIGTERM, None)
          return self._inner.__enter__()

        def __exit__(self, exc_type, exc_val, exc_tb):
          return self._inner.__exit__(exc_type, exc_val, exc_tb)

      real_release = SlotLease.release

      def _spy_release(lease_self):
        if not lease_self.released:
          events.append(f"lease_release_alive={alive['running']}")
        return real_release(lease_self)

      with (
          mock.patch("subprocess.Popen", side_effect=_fake_popen),
          mock.patch(
              "lib.guards.semgrep_guard.threading.RLock",
              side_effect=_TriggerOnPostSpawnLock,
          ),
          mock.patch.object(SlotLease, "release", _spy_release),
      ):
        with self.assertRaises(SystemExit) as ctx:
          run_semgrep_scan(
              target_dir,
              repo_root=target_dir,
              rules_dir=rules_dir,
              semgrep_path=stub_semgrep,
              include_default_tiers=False,
              max_concurrent_runs=1,
              lock_dir=lock_dir,
          )

      self.assertEqual(ctx.exception.code, 128 + signal.SIGTERM)
      self.assertEqual(
          events,
          [
              "terminate_slot=True",
              "wait_slot=True",
              "lease_release_alive=False",
          ],
          f"Spawn-window SIGTERM leaked child or released slot early: {events}",
      )
      fake_proc.stdout.close.assert_called_once()
      fake_proc.stderr.close.assert_called_once()
      self.assertFalse(os.path.exists(slot_path))
      self.assertIs(signal.getsignal(signal.SIGTERM), custom_term)
      self.assertIs(signal.getsignal(signal.SIGINT), custom_int)
      self.assertIsNone(SignalTrap._instance)

  def test_timeout_recovery_does_not_reap_unrelated_sibling_subprocess(
      self,
  ) -> None:
    """Recoverable TimeoutExpired reaps only its own child and preserves unrelated sibling exit status (BLOCKER-2)."""
    from lib.guards.semgrep_guard import run_semgrep_scan

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir, target_dir, lock_dir, _fast_stub = self._make_stub_env(tmp_dir)
      slow_stub = _write_executable(
          os.path.join(tmp_dir, "bin", "slow_semgrep"),
          f"#!{sys.executable}\nimport time\ntime.sleep(10)\n",
      )
      sibling_done_marker = os.path.join(tmp_dir, "sibling_done")
      sibling = subprocess.Popen(
          [
              sys.executable,
              "-c",
              (
                  "import os, sys\n"
                  f"open({sibling_done_marker!r}, 'w', encoding='utf-8').close()\n"
                  "sys.exit(7)\n"
              ),
          ],
          stdout=subprocess.DEVNULL,
          stderr=subprocess.DEVNULL,
      )
      try:
        deadline = time.monotonic() + 5.0
        while not os.path.isfile(sibling_done_marker) and time.monotonic() < deadline:
          time.sleep(0.01)
        # Allow the sibling process to enter zombie state without calling sibling.wait().
        time.sleep(0.1)

        res = run_semgrep_scan(
            target_dir,
            repo_root=target_dir,
            rules_dir=rules_dir,
            semgrep_path=slow_stub,
            include_default_tiers=False,
            max_concurrent_runs=1,
            lock_dir=lock_dir,
            timeout=0.05,
        )
        self.assertEqual(res.status, "ERROR")
        self.assertEqual(
            sibling.wait(timeout=5.0),
            7,
            "Unrelated sibling subprocess exit code was stolen by waitpid(-1) during timeout recovery",
        )
      finally:
        if sibling.poll() is None:
          sibling.kill()
          sibling.wait(timeout=5.0)
        if sibling.stdout is not None:
          sibling.stdout.close()
        if sibling.stderr is not None:
          sibling.stderr.close()


if __name__ == "__main__":
  unittest.main()

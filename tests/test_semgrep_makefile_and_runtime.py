"""Hermetic tests for Semgrep Makefile and state Makefile wiring (GH-525, GH-711)."""

import io
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from tests.semgrep_test_helpers import (
    _write_executable,
    _write_text,
    make_host_lock_module_hooks,
)

setUpModule, tearDownModule = make_host_lock_module_hooks()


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
    self.assertIn("test-static:\n", mk_text)
    self.assertIn("run-test-static --profile repo", mk_text)
    self.assertIn("_test-body: test-static\n", mk_text)
    self.assertIn("test: _test-body\n", mk_text)
    self.assertIn("VENV_REQUIREMENTS", mk_text)
    self.assertIn("requirements-dev.txt", mk_text)
    self.assertIn('install -r "$(VENV_REQUIREMENTS)"', mk_text)
    self.assertIn("$(abspath $(VENV_PYTHON))", mk_text)
    self.assertIn("$(abspath $(PYTHON))", mk_text)
    self.assertIn("SEMGREP_TEST_MODULES :=", mk_text)
    for semgrep_mod in (
        "test_semgrep_graduated_scars.py",
        "test_semgrep_rules_and_fallback.py",
        "test_semgrep_makefile_and_runtime.py",
        "test_semgrep_user_rules.py",
        "test_semgrep_framework_rules.py",
    ):
      self.assertIn(semgrep_mod, mk_text)
    self.assertIn("$(SEMGREP_TEST_MODULES)", mk_text)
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
      semgrep_modules = (
          "test_semgrep_graduated_scars.py",
          "test_semgrep_rules_and_fallback.py",
          "test_semgrep_makefile_and_runtime.py",
          "test_semgrep_user_rules.py",
          "test_semgrep_framework_rules.py",
      )
      semgrep_logs = {
          mod: os.path.join(tmp_dir, f"{mod}.log") for mod in semgrep_modules
      }
      other_run_log = os.path.join(tmp_dir, "other_runs.log")
      for idx, mod in enumerate(semgrep_modules):
        log_path = semgrep_logs[mod]
        _write_text(
            os.path.join(tmp_tests, mod),
            (
                "import os, unittest\n"
                f"class TestStubSemgrep{idx}(unittest.TestCase):\n"
                "  def test_record_run(self):\n"
                f"    with open({log_path!r}, 'a', encoding='utf-8') as fh:\n"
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
      all_logs = [*semgrep_logs.values(), other_run_log]
      for label, python_arg, expected_runs, expected_marker in cases:
        for log_file in all_logs:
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
        for mod, log_path in semgrep_logs.items():
          with open(log_path, "r", encoding="utf-8") as fh:
            runs = [line for line in fh.read().splitlines() if line.strip()]
          self.assertEqual(
              runs,
              [expected_marker] * expected_runs,
              f"{label}: expected {expected_runs} {expected_marker} run(s) of {mod}, got {runs}",
          )

      # Mixed TESTS_DIR: non-Semgrep tests run once under PYTHON, Semgrep suites once under VENV_PYTHON (GH-686, GH-711).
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
      for log_file in all_logs:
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
      for mod, log_path in semgrep_logs.items():
        with open(log_path, "r", encoding="utf-8") as fh:
          self.assertEqual(
              [ln for ln in fh.read().splitlines() if ln.strip()],
              ["venv"],
              f"Mixed run expected one venv execution of {mod}",
          )
      with open(other_run_log, "r", encoding="utf-8") as fh:
        self.assertEqual([ln for ln in fh.read().splitlines() if ln.strip()], ["sys"])

  def test_make_test_semgrep_fails_closed_when_suite_file_missing(self) -> None:
    """make test-semgrep exits 2 when any expected Semgrep test file is absent (GH-549 NBO-2, GH-711)."""
    import subprocess

    semgrep_modules = (
        "test_semgrep_graduated_scars.py",
        "test_semgrep_rules_and_fallback.py",
        "test_semgrep_makefile_and_runtime.py",
        "test_semgrep_user_rules.py",
        "test_semgrep_framework_rules.py",
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp_tests = os.path.join(tmp_dir, "tests")
      # Omit test_semgrep_rules_and_fallback.py to verify every split module is required.
      for mod in semgrep_modules:
        if mod == "test_semgrep_rules_and_fallback.py":
          continue
        _write_text(
            os.path.join(tmp_tests, mod),
            (
                "import unittest\n"
                "class TestOnlySome(unittest.TestCase):\n"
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
          f"Expected make test-semgrep exit 2 when test_semgrep_rules_and_fallback.py is missing, got {proc.returncode}\n"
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
      self.assertIn("test-static:\n", mk_text)
      self.assertIn("run-test-static --profile state", mk_text)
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


if __name__ == "__main__":
  unittest.main()

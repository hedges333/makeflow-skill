#!/usr/bin/env python3
"""Tests for opt-in Makefile setup-venv target and CI ruff setup (GH-353)."""

import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAKEFILE_PATH = os.path.join(REPO_ROOT, "Makefile")


def _write_executable(path: str, content: str) -> None:
  """Writes an executable script to disk.

  Args:
    path: Destination file path.
    content: Script text to write.
  """
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as handle:
    handle.write(content)
  os.chmod(path, stat.S_IRWXU)


def _create_pip_stub(pip_path: str, log_path: str, exit_code: int = 0) -> None:
  """Creates an executable stub pip binary that logs its arguments.

  Args:
    pip_path: Path where the stub pip executable is created.
    log_path: Path to the invocation log file.
    exit_code: Process exit status returned by the stub pip.
  """
  script = (
      f"#!{sys.executable}\n"
      "import json, sys\n"
      f"with open({log_path!r}, 'a', encoding='utf-8') as out:\n"
      "  out.write(json.dumps({'tool': 'pip', 'argv': sys.argv[1:]}) + '\\n')\n"
      f"sys.exit({exit_code})\n"
  )
  _write_executable(pip_path, script)


def _create_python_stub(
    stub_path: str, log_path: str, pip_exit_code: int = 0
) -> None:
  """Creates an executable stub python binary implementing `-m venv <dir>`.

  Args:
    stub_path: Path where the stub python executable is created.
    log_path: Path to the invocation log file.
    pip_exit_code: Process exit status for the created stub pip executable.
  """
  script = (
      f"#!{sys.executable}\n"
      "import json, os, stat, sys\n"
      f"log_path = {log_path!r}\n"
      "with open(log_path, 'a', encoding='utf-8') as out:\n"
      "  out.write(json.dumps({'tool': 'python', 'argv': sys.argv[1:]}) + '\\n')\n"
      "if len(sys.argv) >= 4 and sys.argv[1] == '-m' and sys.argv[2] == 'venv':\n"
      "  venv_dir = sys.argv[3]\n"
      "  pip_path = os.path.join(venv_dir, 'bin', 'pip')\n"
      "  os.makedirs(os.path.dirname(pip_path), exist_ok=True)\n"
      "  pip_body = (\n"
      f"      '#!{sys.executable}\\n'\n"
      "      'import json, sys\\n'\n"
      "      f'with open({log_path!r}, \"a\", encoding=\"utf-8\") as out:\\n'\n"
      "      '  out.write(json.dumps({\"tool\": \"pip\", \"argv\": sys.argv[1:]}) + \"\\\\n\")\\n'\n"
      f"      'sys.exit({pip_exit_code})\\n'\n"
      "  )\n"
      "  with open(pip_path, 'w', encoding='utf-8') as out:\n"
      "    out.write(pip_body)\n"
      "  os.chmod(pip_path, stat.S_IRWXU)\n"
      "  sys.exit(0)\n"
      "sys.exit(1)\n"
  )
  _write_executable(stub_path, script)


def _read_invocations(log_path: str) -> list[dict]:
  """Reads JSON-line tool invocations recorded by stubs.

  Args:
    log_path: Path to the invocation log file.

  Returns:
    List of recorded invocation dictionaries.
  """
  import json

  if not os.path.isfile(log_path):
    return []
  with open(log_path, "r", encoding="utf-8") as handle:
    return [json.loads(line) for line in handle if line.strip()]


class TestSetupVenvMakefile(unittest.TestCase):
  """Hermetic boundary and contract tests for Makefile setup-venv (GH-353)."""

  def _run_make_setup_venv(
      self, python_path: str, venv_dir: str
  ) -> subprocess.CompletedProcess:
    """Executes `make -s -f Makefile setup-venv` with injected overrides.

    Args:
      python_path: Stub python executable path.
      venv_dir: Isolated temporary virtualenv path.

    Returns:
      CompletedProcess result from GNU Make.
    """
    return subprocess.run(
        [
            "make",
            "-s",
            "-f",
            MAKEFILE_PATH,
            "setup-venv",
            f"PYTHON={python_path}",
            f"VENV_DIR={venv_dir}",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

  def test_setup_venv_creates_venv_and_upgrades_ruff_when_missing(self):
    """Creates VENV_DIR via `PYTHON -m venv` and installs ruff when missing."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      log_path = os.path.join(tmp_dir, "invocations.jsonl")
      stub_python = os.path.join(tmp_dir, "stub_python")
      venv_dir = os.path.join(tmp_dir, ".venv")
      _create_python_stub(stub_python, log_path, pip_exit_code=0)

      proc = self._run_make_setup_venv(stub_python, venv_dir)

      self.assertEqual(
          proc.returncode,
          0,
          f"Expected exit 0, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      pip_path = os.path.join(venv_dir, "bin", "pip")
      self.assertTrue(os.path.isfile(pip_path))
      self.assertTrue(os.access(pip_path, os.X_OK))
      self.assertEqual(
          _read_invocations(log_path),
          [
              {"tool": "python", "argv": ["-m", "venv", venv_dir]},
              {"tool": "pip", "argv": ["install", "--upgrade", "ruff", "semgrep"]},
          ],
      )

  def test_setup_venv_reuses_existing_venv_idempotently(self):
    """Skips `PYTHON -m venv` when `VENV_DIR/bin/pip` already exists."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      log_path = os.path.join(tmp_dir, "invocations.jsonl")
      stub_python = os.path.join(tmp_dir, "stub_python")
      venv_dir = os.path.join(tmp_dir, ".venv")
      pip_path = os.path.join(venv_dir, "bin", "pip")
      _create_python_stub(stub_python, log_path, pip_exit_code=0)
      _create_pip_stub(pip_path, log_path, exit_code=0)

      proc = self._run_make_setup_venv(stub_python, venv_dir)

      self.assertEqual(
          proc.returncode,
          0,
          f"Expected exit 0, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertEqual(
          _read_invocations(log_path),
          [
              {"tool": "pip", "argv": ["install", "--upgrade", "ruff", "semgrep"]},
          ],
      )

  def test_setup_venv_propagates_nonzero_pip_exit_code(self):
    """Propagates non-zero exit code when pip fails."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      log_path = os.path.join(tmp_dir, "invocations.jsonl")
      stub_python = os.path.join(tmp_dir, "stub_python")
      venv_dir = os.path.join(tmp_dir, ".venv")
      _create_python_stub(stub_python, log_path, pip_exit_code=42)

      proc = self._run_make_setup_venv(stub_python, venv_dir)

      self.assertNotEqual(
          proc.returncode,
          0,
          f"Expected non-zero exit code when pip fails\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )

  def test_setup_venv_in_phony_and_help(self):
    """Lists setup-venv in .PHONY and documents it in `make help`."""
    with open(MAKEFILE_PATH, "r", encoding="utf-8") as handle:
      makefile_text = handle.read()

    phony_match = re.search(r"^\.PHONY:(.*)$", makefile_text, re.MULTILINE)
    self.assertIsNotNone(phony_match, "Makefile missing .PHONY declaration")
    phony_targets = phony_match.group(1).split()
    self.assertIn("setup-venv", phony_targets)

    proc = subprocess.run(
        ["make", "-s", "-f", MAKEFILE_PATH, "help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    self.assertEqual(proc.returncode, 0, proc.stderr)
    self.assertIn("make setup-venv", proc.stdout)

  def test_offline_targets_do_not_depend_on_setup_venv(self):
    """Keeps test, test-static, and install independent of setup-venv."""
    with open(MAKEFILE_PATH, "r", encoding="utf-8") as handle:
      makefile_text = handle.read()

    for target_name in ("test", "test-static", "install"):
      match = re.search(
          rf"^{re.escape(target_name)}:(.*)$", makefile_text, re.MULTILINE
      )
      self.assertIsNotNone(
          match, f"Makefile missing target declaration for {target_name}"
      )
      prereqs = match.group(1).split()
      self.assertNotIn(
          "setup-venv",
          prereqs,
          f"Target {target_name} must not depend on setup-venv",
      )


class TestCiRuffWorkflow(unittest.TestCase):
  """Contract tests for CI ruff setup in .github/workflows/ci.yml (GH-353)."""

  def test_ci_runs_make_setup_venv_before_make_test(self):
    """Runs `make setup-venv` after Python setup and before `make test`."""
    ci_path = os.path.join(REPO_ROOT, ".github", "workflows", "ci.yml")
    with open(ci_path, "r", encoding="utf-8") as handle:
      ci_text = handle.read()

    setup_python_match = re.search(r"uses:\s*actions/setup-python@", ci_text)
    setup_venv_match = re.search(r"^\s*run:\s*make setup-venv\s*$", ci_text, re.MULTILINE)
    make_test_match = re.search(r"^\s*run:\s*make test\s*$", ci_text, re.MULTILINE)

    self.assertIsNotNone(setup_python_match, "Missing actions/setup-python step in ci.yml")
    self.assertIsNotNone(setup_venv_match, "Missing `run: make setup-venv` step in ci.yml")
    self.assertIsNotNone(make_test_match, "Missing `run: make test` step in ci.yml")
    self.assertLess(
        setup_python_match.start(),
        setup_venv_match.start(),
        "`make setup-venv` must run after `actions/setup-python`",
    )
    self.assertLess(
        setup_venv_match.start(),
        make_test_match.start(),
        "`make setup-venv` must run before `make test`",
    )

  def test_ci_preserves_mcp_unittest_step(self):
    """Preserves the existing MCP server unittest command in ci.yml."""
    ci_path = os.path.join(REPO_ROOT, ".github", "workflows", "ci.yml")
    with open(ci_path, "r", encoding="utf-8") as handle:
      ci_text = handle.read()

    self.assertIn(
        "python3 -m unittest -v -f tests/test_mcp_server.py",
        ci_text,
    )


if __name__ == "__main__":
  unittest.main()

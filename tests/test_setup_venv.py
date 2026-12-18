#!/usr/bin/env python3
"""Tests for pinned Makefile setup-venv, .venv CI caching, and deduplication (GH-353, GH-549)."""

import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)
MAKEFILE_PATH = os.path.join(REPO_ROOT, "Makefile")
REQUIREMENTS_PATH = os.path.join(REPO_ROOT, "requirements-dev.txt")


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
      self,
      python_path: str,
      venv_dir: str,
      requirements_path: str | None = None,
  ) -> subprocess.CompletedProcess:
    """Executes `make -s -f Makefile setup-venv` with injected overrides.

    Args:
      python_path: Stub python executable path.
      venv_dir: Isolated temporary virtualenv path.
      requirements_path: Optional override path for VENV_REQUIREMENTS.

    Returns:
      CompletedProcess result from GNU Make.
    """
    cmd = [
        "make",
        "-s",
        "-f",
        MAKEFILE_PATH,
        "setup-venv",
        f"PYTHON={python_path}",
        f"VENV_DIR={venv_dir}",
    ]
    if requirements_path is not None:
      cmd.append(f"VENV_REQUIREMENTS={requirements_path}")
    return subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

  def test_setup_venv_creates_venv_and_installs_pinned_requirements_when_missing(
      self,
  ):
    """Creates VENV_DIR via `PYTHON -m venv` and installs pinned requirements (GH-549)."""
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
              {"tool": "pip", "argv": ["install", "-r", REQUIREMENTS_PATH]},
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
              {"tool": "pip", "argv": ["install", "-r", REQUIREMENTS_PATH]},
          ],
      )

  def test_setup_venv_honors_venv_requirements_override(self):
    """Forwards custom VENV_REQUIREMENTS file path to pip install -r (GH-549)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      log_path = os.path.join(tmp_dir, "invocations.jsonl")
      stub_python = os.path.join(tmp_dir, "stub_python")
      venv_dir = os.path.join(tmp_dir, ".venv")
      custom_req = os.path.join(tmp_dir, "custom-reqs.txt")
      with open(custom_req, "w", encoding="utf-8") as handle:
        handle.write("ruff==0.17.8\nsemgrep==1.190.0\n")
      _create_python_stub(stub_python, log_path, pip_exit_code=0)

      proc = self._run_make_setup_venv(
          stub_python, venv_dir, requirements_path=custom_req
      )

      self.assertEqual(
          proc.returncode,
          0,
          f"Expected exit 0, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertEqual(
          _read_invocations(log_path),
          [
              {"tool": "python", "argv": ["-m", "venv", venv_dir]},
              {"tool": "pip", "argv": ["install", "-r", custom_req]},
          ],
      )

  def test_requirements_dev_pins_exact_ruff_and_semgrep_versions(self):
    """Pins exact ruff and semgrep versions in requirements-dev.txt for CI cache keys (GH-549)."""
    self.assertTrue(
        os.path.isfile(REQUIREMENTS_PATH),
        f"Missing pinned requirements file: {REQUIREMENTS_PATH}",
    )
    with open(REQUIREMENTS_PATH, "r", encoding="utf-8") as handle:
      entries = [
          line.strip()
          for line in handle
          if line.strip() and not line.lstrip().startswith("#")
      ]

    pinned = {}
    for entry in entries:
      match = re.fullmatch(r"([a-zA-Z0-9_.-]+)==([0-9]+(?:\.[0-9]+)+)", entry)
      self.assertIsNotNone(
          match,
          f"Expected exact 'pkg==x.y.z' pin in requirements-dev.txt, got: {entry!r}",
      )
      pinned[match.group(1).lower()] = match.group(2)

    self.assertIn("ruff", pinned, "requirements-dev.txt must pin ruff")
    self.assertIn("semgrep", pinned, "requirements-dev.txt must pin semgrep")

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
  """Contract tests for cached CI venv and deduplicated test steps in ci.yml (GH-353, GH-549)."""

  def test_ci_caches_venv_and_runs_setup_venv_on_cache_miss_before_make_test(
      self,
  ):
    """Caches .venv with deterministic key, gates make setup-venv on miss, and runs make test with venv Python."""
    from lib.guards.semgrep_rules import (
        YamlParserUnavailableError,
        load_yaml_document,
    )

    ci_path = os.path.join(REPO_ROOT, ".github", "workflows", "ci.yml")
    with open(ci_path, "r", encoding="utf-8") as handle:
      ci_text = handle.read()

    expected_key_tokens = (
        "${{ runner.os }}",
        "${{ steps.setup-python.outputs.python-version }}",
        "${{ hashFiles('requirements-dev.txt') }}",
    )
    self.assertNotIn(
        "$$PWD",
        ci_text,
        "ci.yml must use bash $PWD syntax rather than Makefile $$PWD escaping",
    )
    self.assertNotIn(
        "restore-keys:",
        ci_text,
        "ci.yml must not define restore-keys that could restore stale cross-patch .venv symlinks",
    )

    try:
      doc = load_yaml_document(ci_text)
    except YamlParserUnavailableError:
      doc = None

    if doc is not None:
      steps = doc["jobs"]["validate"]["steps"]
      setup_py_idx = next(
          (
              i
              for i, step in enumerate(steps)
              if step.get("id") == "setup-python"
              and step.get("uses") == "actions/setup-python@v5"
          ),
          None,
      )
      cache_idx = next(
          (
              i
              for i, step in enumerate(steps)
              if step.get("id") == "cache-venv"
              and step.get("uses") == "actions/cache@v4"
          ),
          None,
      )
      setup_venv_idx = next(
          (
              i
              for i, step in enumerate(steps)
              if (step.get("run") or "").strip() == "make setup-venv"
          ),
          None,
      )
      make_test_idx = next(
          (
              i
              for i, step in enumerate(steps)
              if (step.get("run") or "").strip()
              == 'make test PYTHON="$PWD/.venv/bin/python"'
          ),
          None,
      )
      bash_idx = next(
          (
              i
              for i, step in enumerate(steps)
              if (step.get("run") or "").strip() == "bash -n install.sh"
          ),
          None,
      )

      self.assertIsNotNone(setup_py_idx, "Missing setup-python@v5 step with id")
      self.assertIsNotNone(cache_idx, "Missing cache-venv actions/cache@v4 step")
      self.assertIsNotNone(setup_venv_idx, "Missing make setup-venv step")
      self.assertIsNotNone(make_test_idx, "Missing make test venv PYTHON step")
      self.assertIsNotNone(bash_idx, "Missing bash -n install.sh step")
      self.assertLess(setup_py_idx, cache_idx)
      self.assertLess(cache_idx, setup_venv_idx)
      self.assertLess(setup_venv_idx, make_test_idx)
      self.assertLess(make_test_idx, bash_idx)

      cache_with = steps[cache_idx].get("with", {})
      self.assertEqual(cache_with.get("path"), ".venv")
      self.assertNotIn("restore-keys", cache_with)
      cache_key = str(cache_with.get("key", ""))
      for token in expected_key_tokens:
        self.assertIn(token, cache_key)
      self.assertEqual(
          steps[setup_venv_idx].get("if"),
          "steps.cache-venv.outputs.cache-hit != 'true'",
      )

    # Step-scoped fallback checks always run, including under stdlib-only Python.
    step_blocks = re.split(r"(?m)^(?=\s*-\s+name:\s*)", ci_text)
    cache_block = next(
        (block for block in step_blocks if "id: cache-venv" in block),
        None,
    )
    self.assertIsNotNone(cache_block, "Missing cache-venv step block in ci.yml")
    self.assertIn("uses: actions/cache@v4", cache_block)
    self.assertRegex(cache_block, r"(?m)^\s*path:\s*\.venv\s*$")
    key_match = re.search(r"(?m)^\s*key:\s*(.+)$", cache_block)
    self.assertIsNotNone(key_match, "Missing key: inside cache-venv step block")
    for token in expected_key_tokens:
      self.assertIn(token, key_match.group(1))

    setup_py_match = re.search(
        r"id:\s*setup-python\s*\n\s*uses:\s*actions/setup-python@v5",
        ci_text,
    )
    cache_step_match = re.search(
        r"id:\s*cache-venv\s*\n\s*uses:\s*actions/cache@v4",
        ci_text,
    )
    setup_venv_match = re.search(
        r"if:\s*steps\.cache-venv\.outputs\.cache-hit\s*!=\s*'true'\s*\n\s*run:\s*make setup-venv\s*$",
        ci_text,
        re.MULTILINE,
    )
    make_test_match = re.search(
        r'^\s*run:\s*make test PYTHON="\$PWD/\.venv/bin/python"\s*$',
        ci_text,
        re.MULTILINE,
    )
    bash_check_match = re.search(
        r"^\s*run:\s*bash -n install\.sh\s*$", ci_text, re.MULTILINE
    )
    self.assertIsNotNone(setup_py_match)
    self.assertIsNotNone(cache_step_match)
    self.assertIsNotNone(setup_venv_match)
    self.assertIsNotNone(make_test_match)
    self.assertIsNotNone(bash_check_match)
    self.assertLess(setup_py_match.start(), cache_step_match.start())
    self.assertLess(cache_step_match.start(), setup_venv_match.start())
    self.assertLess(setup_venv_match.start(), make_test_match.start())
    self.assertLess(make_test_match.start(), bash_check_match.start())

  def test_ci_omits_duplicate_standalone_prestep_tests(self):
    """Removes redundant standalone pre-steps already discovered by make test (GH-549)."""
    ci_path = os.path.join(REPO_ROOT, ".github", "workflows", "ci.yml")
    with open(ci_path, "r", encoding="utf-8") as handle:
      ci_text = handle.read()

    for redundant_suite in (
        "tests/test_cross_agent_compatibility.py",
        "tests/test_compat_cwd.py",
        "tests/test_mcp_server.py",
        "tests/test_hooks.py",
    ):
      self.assertNotIn(
          redundant_suite,
          ci_text,
          f"ci.yml must not duplicate {redundant_suite} outside make test",
      )
      self.assertTrue(
          os.path.isfile(os.path.join(REPO_ROOT, redundant_suite)),
          f"Expected {redundant_suite} to exist for make test discovery",
      )

  def test_repo_mcp_package_beats_colliding_site_packages_mcp_package(self):
    """Repository mcp package resolves over a colliding PyPI mcp package in site-packages (GH-549)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      fake_site = os.path.join(tmp_dir, "site-packages")
      fake_mcp_dir = os.path.join(fake_site, "mcp")
      fake_mcp_server_dir = os.path.join(fake_mcp_dir, "server")
      os.makedirs(fake_mcp_server_dir, exist_ok=True)
      with open(
          os.path.join(fake_mcp_dir, "__init__.py"), "w", encoding="utf-8"
      ) as handle:
        handle.write("SHADOWED_BY_PYPI = True\n")
      with open(
          os.path.join(fake_mcp_server_dir, "__init__.py"),
          "w",
          encoding="utf-8",
      ) as handle:
        handle.write("SHADOWED_SERVER = True\n")

      probe = (
          "import os, sys\n"
          f"sys.path.insert(0, {fake_site!r})\n"
          f"sys.path.insert(0, {REPO_ROOT!r})\n"
          "import mcp\n"
          "import mcp.server as srv\n"
          "assert not getattr(mcp, 'SHADOWED_BY_PYPI', False), 'PyPI mcp shadowed repo mcp'\n"
          f"expected = os.path.realpath({os.path.join(REPO_ROOT, 'mcp', 'server.py')!r})\n"
          "actual = os.path.realpath(srv.__file__)\n"
          "assert actual == expected, f'Expected {expected}, got {actual}'\n"
          "assert callable(getattr(srv, 'handle_tools_call', None)), 'Missing handle_tools_call'\n"
      )
      proc = subprocess.run(
          [sys.executable, "-I", "-c", probe],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"Repository mcp.server was shadowed by simulated site-packages/mcp:\n"
          f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )


if __name__ == "__main__":
  unittest.main()

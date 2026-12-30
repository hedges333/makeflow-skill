#!/usr/bin/env python3
"""Tests for pinned Makefile setup-venv, .venv CI caching, and Dependabot config (GH-353, GH-549, GH-668)."""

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
DEPENDABOT_PATH = os.path.join(REPO_ROOT, ".github", "dependabot.yml")
CI_WORKFLOW_PATH = os.path.join(REPO_ROOT, ".github", "workflows", "ci.yml")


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

    for target_name in ("test", "test-shard", "test-static", "install"):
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

  def test_test_shard_in_phony_and_help(self):
    """Lists test-shard in .PHONY and documents it in `make help` (GH-640)."""
    with open(MAKEFILE_PATH, "r", encoding="utf-8") as handle:
      makefile_text = handle.read()

    phony_match = re.search(r"^\.PHONY:(.*)$", makefile_text, re.MULTILINE)
    self.assertIsNotNone(phony_match, "Makefile missing .PHONY declaration")
    phony_targets = phony_match.group(1).split()
    self.assertIn("test-shard", phony_targets)

    proc = subprocess.run(
        ["make", "-s", "-f", MAKEFILE_PATH, "help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    self.assertEqual(proc.returncode, 0, proc.stderr)
    self.assertIn("make test-shard", proc.stdout)

  def test_update_test_timings_in_phony_help_and_offline(self):
    """Lists update-test-timings in .PHONY, documents it in `make help`, and keeps it offline (GH-679)."""
    with open(MAKEFILE_PATH, "r", encoding="utf-8") as handle:
      makefile_text = handle.read()

    phony_match = re.search(r"^\.PHONY:(.*)$", makefile_text, re.MULTILINE)
    self.assertIsNotNone(phony_match, "Makefile missing .PHONY declaration")
    phony_targets = phony_match.group(1).split()
    self.assertIn("update-test-timings", phony_targets)

    target_match = re.search(
        r"^update-test-timings:(.*)$", makefile_text, re.MULTILINE
    )
    self.assertIsNotNone(
        target_match, "Makefile missing update-test-timings target"
    )
    self.assertNotIn("setup-venv", target_match.group(1).split())

    proc = subprocess.run(
        ["make", "-s", "-f", MAKEFILE_PATH, "help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    self.assertEqual(proc.returncode, 0, proc.stderr)
    self.assertIn("make update-test-timings", proc.stdout)


_PINNED_ACTION_TAG_RE = re.compile(r"v([1-9][0-9]*)(?:\.[0-9]+(?:\.[0-9]+)?)?")
_PINNED_ACTION_SHA_RE = re.compile(r"[0-9a-f]{40}")
_STEP_USES_LINE_RE = re.compile(
    r"(?m)^[ \t]*uses:[ \t]*(\S+)(?:[ \t]+#.*)?[ \t]*$"
)


def _extract_step_uses(step_block: str) -> str | None:
  """Extracts the single-line ``uses:`` scalar from a workflow step block.

  Args:
    step_block: Raw YAML text for a single workflow step block.

  Returns:
    The ``uses`` value without trailing comments, or ``None`` if absent.
  """
  match = _STEP_USES_LINE_RE.search(step_block)
  return match.group(1) if match is not None else None


def _is_pinned_action_ref(uses: object, action: str, min_major: int) -> bool:
  """Returns True when uses pins action to >= min_major tag or 40-char SHA.

  Args:
    uses: Raw step ``uses`` value from a workflow file.
    action: Expected owner/repo action identifier without ``@ref``.
    min_major: Minimum supported major version for ``vN`` tag pins.

  Returns:
    True when ``uses`` targets ``action`` with a valid pinned ref.
  """
  if not isinstance(uses, str):
    return False
  prefix = f"{action}@"
  if not uses.startswith(prefix):
    return False
  ref = uses[len(prefix) :]
  tag_match = _PINNED_ACTION_TAG_RE.fullmatch(ref)
  if tag_match is not None:
    return int(tag_match.group(1)) >= min_major
  return _PINNED_ACTION_SHA_RE.fullmatch(ref) is not None


class TestCiRuffWorkflow(unittest.TestCase):
  """Contract tests for sharded CI workflow, cached venv, and static gates in ci.yml (GH-353, GH-549, GH-640)."""

  def test_ci_shards_tests_with_cached_venv_static_gates_and_validate_aggregator(
      self,
  ):
    """ci.yml defines static-and-validate, 6-way test-shard matrix with zero gaps, and validate aggregator (GH-640, GH-711)."""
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
      triggers = doc.get("on") if "on" in doc else doc.get(True, {})
      self.assertIsInstance(triggers, dict)
      push_cfg = triggers.get("push", {})
      pr_cfg = triggers.get("pull_request", {})
      self.assertIn("main", push_cfg.get("branches", []))
      self.assertEqual(
          push_cfg.get("paths-ignore"),
          ["CHANGELOG.md", ".workflow/history.json", ".workflow/history.md"],
          "on.push must ignore Target 90 ledger-only files (GH-686)",
      )
      self.assertIn("main", pr_cfg.get("branches", []))
      self.assertNotIn(
          "paths-ignore",
          pr_cfg,
          "on.pull_request must stay unfiltered so protect-main required validate check always runs",
      )
      self.assertNotIn(
          "paths",
          pr_cfg,
          "on.pull_request must stay unfiltered so protect-main required validate check always runs",
      )

      jobs = doc.get("jobs", {})
      self.assertIn("static-and-validate", jobs)
      self.assertIn("test-shard", jobs)
      self.assertIn("validate", jobs)

      def _assert_venv_setup_steps(job_steps: list) -> int:
        setup_py_idx = next(
            (
                i
                for i, step in enumerate(job_steps)
                if step.get("id") == "setup-python"
                and _is_pinned_action_ref(
                    step.get("uses"), "actions/setup-python", min_major=5
                )
            ),
            None,
        )
        cache_idx = next(
            (
                i
                for i, step in enumerate(job_steps)
                if step.get("id") == "cache-venv"
                and _is_pinned_action_ref(
                    step.get("uses"), "actions/cache", min_major=4
                )
            ),
            None,
        )
        setup_venv_idx = next(
            (
                i
                for i, step in enumerate(job_steps)
                if (step.get("run") or "").strip() == "make setup-venv"
            ),
            None,
        )
        self.assertIsNotNone(
            setup_py_idx,
            "Missing pinned actions/setup-python@v5+ (or 40-char SHA) step with id setup-python",
        )
        self.assertIsNotNone(
            cache_idx,
            "Missing pinned actions/cache@v4+ (or 40-char SHA) step with id cache-venv",
        )
        self.assertIsNotNone(setup_venv_idx, "Missing make setup-venv step")
        self.assertLess(setup_py_idx, cache_idx)
        self.assertLess(cache_idx, setup_venv_idx)

        cache_with = job_steps[cache_idx].get("with", {})
        self.assertEqual(cache_with.get("path"), ".venv")
        self.assertNotIn("restore-keys", cache_with)
        cache_key = str(cache_with.get("key", ""))
        for token in expected_key_tokens:
          self.assertIn(token, cache_key)
        self.assertEqual(
            job_steps[setup_venv_idx].get("if"),
            "steps.cache-venv.outputs.cache-hit != 'true'",
        )
        return setup_venv_idx

      # 1. static-and-validate job
      static_steps = jobs["static-and-validate"]["steps"]
      static_venv_idx = _assert_venv_setup_steps(static_steps)
      static_runs = [
          (i, (step.get("run") or "").strip())
          for i, step in enumerate(static_steps)
          if step.get("run")
      ]
      static_joined = "\n".join(cmd for _, cmd in static_runs)
      for required_cmd in (
          'make test-static PYTHON="$PWD/.venv/bin/python"',
          "check-plugin-files",
          "check-skill-budget",
          "check-agents-budget",
          'make docs-check PYTHON="$PWD/.venv/bin/python"',
          'make validate PYTHON="$PWD/.venv/bin/python" SKIP_SEMGREP_RULE_VALIDATE=1',
          "bash -n install.sh",
      ):
        self.assertIn(required_cmd, static_joined)

      test_static_idx = next(
          i
          for i, cmd in static_runs
          if 'make test-static PYTHON="$PWD/.venv/bin/python"' in cmd
      )
      bash_idx = next(i for i, cmd in static_runs if "bash -n install.sh" in cmd)
      self.assertLess(static_venv_idx, test_static_idx)
      self.assertLess(test_static_idx, bash_idx)

      # 2. test-shard matrix job
      shard_job = jobs["test-shard"]
      strategy = shard_job.get("strategy", {})
      self.assertIs(strategy.get("fail-fast"), False)
      shard_values = strategy.get("matrix", {}).get("shard", [])
      self.assertEqual(
          shard_values,
          [1, 2, 3, 4, 5, 6],
          "test-shard matrix must cover exact contiguous shards [1, 2, 3, 4, 5, 6]",
      )
      shard_steps = shard_job["steps"]
      shard_venv_idx = _assert_venv_setup_steps(shard_steps)
      shard_run_idx = next(
          (
              i
              for i, step in enumerate(shard_steps)
              if (step.get("run") or "").strip()
              == 'make test-shard PYTHON="$PWD/.venv/bin/python" SHARD="${{ matrix.shard }}/6" TIMINGS=10'
          ),
          None,
      )
      self.assertIsNotNone(
          shard_run_idx,
          "test-shard must run make test-shard with venv PYTHON, SHARD=matrix.shard/6, and TIMINGS=10",
      )
      self.assertLess(shard_venv_idx, shard_run_idx)
      shard_step_env = shard_steps[shard_run_idx].get("env") or {}
      shard_job_env = shard_job.get("env") or {}
      self.assertEqual(
          str(
              shard_step_env.get(
                  "MAKEFLOW_NO_HOST_POOL",
                  shard_job_env.get("MAKEFLOW_NO_HOST_POOL", ""),
              )
          ),
          "1",
          "test-shard must disable the host slot pool on ephemeral CI runners via MAKEFLOW_NO_HOST_POOL='1' (GH-709)",
      )

      # Ensure cache keys match verbatim across static-and-validate and test-shard.
      static_cache_key = next(
          s["with"]["key"] for s in static_steps if s.get("id") == "cache-venv"
      )
      shard_cache_key = next(
          s["with"]["key"] for s in shard_steps if s.get("id") == "cache-venv"
      )
      self.assertEqual(static_cache_key, shard_cache_key)

      # 3. validate aggregator job
      agg_job = jobs["validate"]
      needs = agg_job.get("needs", [])
      if isinstance(needs, str):
        needs = [needs]
      self.assertEqual(set(needs), {"static-and-validate", "test-shard"})
      self.assertEqual(agg_job.get("if"), "always()")
      agg_steps = agg_job.get("steps", [])
      self.assertTrue(agg_steps, "validate aggregator must define verification step")
      agg_text = "\n".join(str(step) for step in agg_steps)
      self.assertIn("needs.static-and-validate.result", agg_text)
      self.assertIn("needs.test-shard.result", agg_text)
      self.assertIn("exit 1", agg_text)

    # Stdlib-only fallback checks always run even when PyYAML is absent.
    push_block = re.search(
        r"(?ms)^  push:\n(.*?)(?=^  pull_request:|\Z)", ci_text
    )
    self.assertIsNotNone(push_block, "Missing push trigger block in ci.yml")
    assert push_block is not None
    self.assertIn("paths-ignore:", push_block.group(1))
    for ignored_path in (
        "CHANGELOG.md",
        ".workflow/history.json",
        ".workflow/history.md",
    ):
      self.assertIn(
          ignored_path,
          push_block.group(1),
          f"push paths-ignore must list {ignored_path}",
      )
    pr_block = re.search(
        r"(?ms)^  pull_request:\n(.*?)(?=^jobs:|\Z)", ci_text
    )
    self.assertIsNotNone(pr_block, "Missing pull_request trigger block in ci.yml")
    assert pr_block is not None
    self.assertNotIn(
        "paths-ignore:",
        pr_block.group(1),
        "pull_request trigger must not define paths-ignore",
    )
    self.assertNotIn(
        "paths:",
        pr_block.group(1),
        "pull_request trigger must not define paths",
    )
    for required_job in ("static-and-validate:", "test-shard:", "validate:"):
      self.assertRegex(ci_text, rf"(?m)^  {re.escape(required_job)}\s*$")

    step_blocks = re.split(r"(?m)^(?=[ \t]*-[ \t]+name:[ \t]*)", ci_text)
    setup_py_blocks = [
        block
        for block in step_blocks
        if re.search(r"(?m)^[ \t]*id:[ \t]*setup-python[ \t]*$", block)
    ]
    self.assertEqual(
        len(setup_py_blocks),
        2,
        "Expected setup-python step in both static-and-validate and test-shard jobs",
    )
    for block in setup_py_blocks:
      uses_val = _extract_step_uses(block)
      self.assertIsNotNone(uses_val, "Missing uses field in setup-python step")
      self.assertTrue(
          _is_pinned_action_ref(
              uses_val, "actions/setup-python", min_major=5
          ),
          "Expected pinned actions/setup-python@v5+ (or 40-char SHA), "
          f"got {uses_val!r}",
      )

    cache_blocks = [
        block
        for block in step_blocks
        if re.search(r"(?m)^[ \t]*id:[ \t]*cache-venv[ \t]*$", block)
    ]
    self.assertEqual(
        len(cache_blocks),
        2,
        "Expected cache-venv step in both static-and-validate and test-shard jobs",
    )
    keys_seen = []
    for block in cache_blocks:
      uses_val = _extract_step_uses(block)
      self.assertIsNotNone(uses_val, "Missing uses field in cache-venv step")
      self.assertTrue(
          _is_pinned_action_ref(uses_val, "actions/cache", min_major=4),
          "Expected pinned actions/cache@v4+ (or 40-char SHA), "
          f"got {uses_val!r}",
      )
      self.assertRegex(block, r"(?m)^\s*path:\s*\.venv\s*$")
      key_match = re.search(r"(?m)^\s*key:\s*(.+)$", block)
      self.assertIsNotNone(key_match)
      key_val = key_match.group(1).strip()
      for token in expected_key_tokens:
        self.assertIn(token, key_val)
      keys_seen.append(key_val)
    self.assertEqual(keys_seen[0], keys_seen[1])

    matrix_match = re.search(r"(?m)^\s*shard:\s*\[([0-9,\s]+)\]\s*$", ci_text)
    self.assertIsNotNone(matrix_match, "Missing shard matrix list in ci.yml")
    matrix_ints = [int(tok.strip()) for tok in matrix_match.group(1).split(",")]
    shard_total = len(matrix_ints)
    self.assertGreaterEqual(shard_total, 2)
    self.assertEqual(
        matrix_ints,
        list(range(1, shard_total + 1)),
        "Shard matrix must cover 1..N with zero gaps",
    )
    self.assertRegex(
        ci_text,
        rf'(?m)^\s*run:\s*make test-shard PYTHON="\$PWD/\.venv/bin/python" SHARD="\$\{{\{{\s*matrix\.shard\s*\}}\}}/{shard_total}" TIMINGS=10\s*$',
    )
    shard_job_match = re.search(
        r"(?ms)^  test-shard:\n(.*?)(?=^  [A-Za-z0-9_-]+:|\Z)", ci_text
    )
    self.assertIsNotNone(
        shard_job_match, "Missing test-shard job block in ci.yml"
    )
    assert shard_job_match is not None
    shard_step_blocks = re.split(
        r"(?m)^(?=[ \t]*-[ \t]+name:[ \t]*)", shard_job_match.group(1)
    )
    shard_run_blocks = [
        block
        for block in shard_step_blocks
        if "make test-shard" in block
    ]
    self.assertEqual(
        len(shard_run_blocks),
        1,
        "Expected one make test-shard step block in test-shard job",
    )
    self.assertRegex(
        shard_run_blocks[0],
        r'(?m)^\s*MAKEFLOW_NO_HOST_POOL:\s*["\']?1["\']?\s*$',
        "test-shard step must export MAKEFLOW_NO_HOST_POOL: '1' (GH-709)",
    )
    self.assertRegex(ci_text, r"(?m)^\s*fail-fast:\s*false\s*$")
    self.assertRegex(
        ci_text,
        r'(?m)^\s*run:\s*make test-static PYTHON="\$PWD/\.venv/bin/python"\s*$',
    )
    self.assertRegex(
        ci_text,
        r'(?m)^\s*run:\s*make docs-check PYTHON="\$PWD/\.venv/bin/python"\s*$',
    )
    self.assertRegex(
        ci_text,
        r'(?m)^\s*run:\s*make validate PYTHON="\$PWD/\.venv/bin/python" SKIP_SEMGREP_RULE_VALIDATE=1\s*$',
    )
    self.assertIn("check-plugin-files", ci_text)
    self.assertIn("check-skill-budget", ci_text)
    self.assertIn("check-agents-budget", ci_text)
    self.assertRegex(ci_text, r"(?m)^\s*run:\s*bash -n install\.sh\s*$")
    setup_venv_guarded = re.findall(
        r"if:\s*steps\.cache-venv\.outputs\.cache-hit\s*!=\s*'true'\s*\n\s*run:\s*make setup-venv\s*$",
        ci_text,
        re.MULTILINE,
    )
    self.assertEqual(
        len(setup_venv_guarded),
        2,
        "Expected cache-miss guarded make setup-venv step in both static-and-validate and test-shard jobs",
    )
    self.assertRegex(
        ci_text,
        r"(?m)^\s*needs:\s*\[\s*static-and-validate\s*,\s*test-shard\s*\]\s*$",
    )
    self.assertRegex(ci_text, r"(?m)^\s*if:\s*always\(\)\s*$")
    self.assertIn("needs.static-and-validate.result", ci_text)
    self.assertIn("needs.test-shard.result", ci_text)
    self.assertIn("exit 1", ci_text)

  def test_pinned_action_ref_accepts_upgrades_and_rejects_downgrades_or_unpinned(
      self,
  ):
    """Accepts pinned action upgrades or 40-char SHAs and rejects unsafe refs (GH-677)."""
    valid_sha = "0057852bfaa89a56745cba8c7296529d2fc39830"
    for uses, action, min_major in (
        ("actions/setup-python@v5", "actions/setup-python", 5),
        ("actions/setup-python@v7", "actions/setup-python", 5),
        ("actions/setup-python@v7.1.0", "actions/setup-python", 5),
        ("actions/setup-python@v12.3", "actions/setup-python", 5),
        (f"actions/setup-python@{valid_sha}", "actions/setup-python", 5),
        ("actions/cache@v4", "actions/cache", 4),
        ("actions/cache@v6", "actions/cache", 4),
        ("actions/cache@v6.0.1", "actions/cache", 4),
        (f"actions/cache@{valid_sha}", "actions/cache", 4),
    ):
      with self.subTest(valid=uses):
        self.assertTrue(_is_pinned_action_ref(uses, action, min_major))

    for uses, action, min_major in (
        ("actions/setup-python@v4", "actions/setup-python", 5),
        ("actions/cache@v3", "actions/cache", 4),
        ("actions/cache@v0", "actions/cache", 4),
        ("actions/cache@v06", "actions/cache", 4),
        ("actions/cache", "actions/cache", 4),
        ("actions/cache@", "actions/cache", 4),
        ("actions/cache@main", "actions/cache", 4),
        ("actions/cache@latest", "actions/cache", 4),
        ("actions/cache@v6-beta", "actions/cache", 4),
        ("actions/cache@deadbeef", "actions/cache", 4),
        (f"actions/cache@{valid_sha.upper()}", "actions/cache", 4),
        ("actions/cache@v6\n", "actions/cache", 4),
        ("other/cache@v6", "actions/cache", 4),
        ("actions/cache-save@v6", "actions/cache", 4),
        (None, "actions/cache", 4),
        (123, "actions/cache", 4),
    ):
      with self.subTest(invalid=uses):
        self.assertFalse(_is_pinned_action_ref(uses, action, min_major))

    # Stdlib fallback uses-line extractor rejects cross-line bleed and #junk scalars.
    self.assertEqual(
        _extract_step_uses(
            f"    - name: Cache\n      uses: actions/cache@{valid_sha} # v6\n"
        ),
        f"actions/cache@{valid_sha}",
    )
    self.assertIsNone(
        _extract_step_uses("    - name: Cache\n      uses:\n      with:\n")
    )
    junk_uses = _extract_step_uses(
        "    - name: Cache\n      uses: actions/cache@v6#junk\n"
    )
    self.assertEqual(junk_uses, "actions/cache@v6#junk")
    self.assertFalse(_is_pinned_action_ref(junk_uses, "actions/cache", 4))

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
        "tests/test_hooks_pre_tool_guard.py",
        "tests/test_hooks_git_guards.py",
        "tests/test_hooks_session_and_cli.py",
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

  def test_makefile_test_hooks_covers_all_split_hook_modules(self):
    """Makefile defines HOOKS_TEST_MODULES, pre-checks all split hook files, and fails closed on missing files (GH-711)."""
    mk_path = os.path.join(REPO_ROOT, "Makefile")
    with open(mk_path, "r", encoding="utf-8") as handle:
      mk_text = handle.read()

    hook_modules = (
        "test_hooks.py",
        "test_hooks_pre_tool_guard.py",
        "test_hooks_git_guards.py",
        "test_hooks_session_and_cli.py",
    )
    self.assertIn("HOOKS_TEST_MODULES :=", mk_text)
    for mod in hook_modules:
      self.assertIn(mod, mk_text)
    self.assertIn("$(HOOKS_TEST_MODULES)", mk_text)
    self.assertIn("$(addprefix tests/,$(HOOKS_TEST_MODULES))", mk_text)

    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp_tests = os.path.join(tmp_dir, "tests")
      os.makedirs(tmp_tests, exist_ok=True)
      ran_marker = os.path.join(tmp_dir, "ran_first.marker")
      for idx, mod in enumerate(hook_modules):
        if mod == "test_hooks_session_and_cli.py":
          continue
        with open(os.path.join(tmp_tests, mod), "w", encoding="utf-8") as fh:
          fh.write(
              "import unittest\n"
              f"class TestStubHook{idx}(unittest.TestCase):\n"
              "  def test_ok(self):\n"
              f"    with open({ran_marker!r}, 'w', encoding='utf-8') as out:\n"
              "      out.write('ran')\n"
          )
      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              mk_path,
              "test-hooks",
              f"TESTS_DIR={tmp_tests}",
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
          f"Expected make test-hooks exit 2 when split hook file is missing, got {proc.returncode}\n"
          f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertIn("HOOK_GUARD_SUITE_FAILED", proc.stderr)
      self.assertFalse(
          os.path.exists(ran_marker),
          "test-hooks must pre-check all HOOKS_TEST_MODULES before running any hook suite",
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


class TestDependabotConfig(unittest.TestCase):
  """Contract tests for Dependabot v2 configuration and CI coupling (GH-668)."""

  def test_dependabot_config_defines_grouped_daily_pip_and_weekly_github_actions(
      self,
  ):
    """dependabot.yml defines valid v2 grouped daily pip and weekly github-actions entries (GH-668)."""
    from lib.guards.semgrep_rules import (
        YamlParserUnavailableError,
        load_yaml_document,
    )

    self.assertTrue(
        os.path.isfile(DEPENDABOT_PATH),
        f"Missing Dependabot configuration file: {DEPENDABOT_PATH}",
    )
    with open(DEPENDABOT_PATH, "r", encoding="utf-8") as handle:
      dependabot_text = handle.read()

    try:
      doc = load_yaml_document(dependabot_text)
    except YamlParserUnavailableError:
      doc = None

    if doc is not None:
      self.assertEqual(doc.get("version"), 2)
      updates = doc.get("updates")
      self.assertIsInstance(updates, list)
      self.assertEqual(
          len(updates),
          2,
          "Expected exactly two Dependabot update entries (pip and github-actions)",
      )

      by_ecosystem = {}
      for entry in updates:
        self.assertIsInstance(entry, dict)
        ecosystem = entry.get("package-ecosystem")
        self.assertNotIn(
            ecosystem,
            by_ecosystem,
            f"Duplicate Dependabot package-ecosystem entry: {ecosystem!r}",
        )
        by_ecosystem[ecosystem] = entry

      self.assertEqual(set(by_ecosystem.keys()), {"pip", "github-actions"})

      pip_entry = by_ecosystem["pip"]
      self.assertEqual(pip_entry.get("directory"), "/")
      self.assertEqual(pip_entry.get("schedule"), {"interval": "daily"})
      self.assertEqual(
          pip_entry.get("groups"),
          {"static-analysis": {"patterns": ["*"]}},
      )

      actions_entry = by_ecosystem["github-actions"]
      self.assertEqual(actions_entry.get("directory"), "/")
      self.assertEqual(actions_entry.get("schedule"), {"interval": "weekly"})
      self.assertEqual(
          actions_entry.get("groups"),
          {"github-actions": {"patterns": ["*"]}},
      )

    # Stdlib-only structural fallback assertions always run even without PyYAML/ruamel.yaml.
    self.assertRegex(dependabot_text, r"(?m)^version:\s*2\s*$")
    self.assertRegex(dependabot_text, r"(?m)^updates:\s*$")
    blocks = [
        block
        for block in re.split(
            r"(?m)^(?=\s*-\s+package-ecosystem:)", dependabot_text
        )
        if re.search(r"(?m)^\s*-\s+package-ecosystem:", block)
    ]
    self.assertEqual(len(blocks), 2)

    pip_blocks = [
        b
        for b in blocks
        if re.search(r'(?m)^\s*-\s+package-ecosystem:\s*["\']?pip["\']?\s*$', b)
    ]
    self.assertEqual(len(pip_blocks), 1, "Expected one pip update block")
    self.assertRegex(pip_blocks[0], r'(?m)^\s*directory:\s*["\']?/["\']?\s*$')
    self.assertRegex(
        pip_blocks[0], r'(?m)^\s*interval:\s*["\']?daily["\']?\s*$'
    )
    self.assertRegex(pip_blocks[0], r"(?m)^\s*static-analysis:\s*$")
    self.assertRegex(pip_blocks[0], r'(?m)^\s*-\s+["\']?\*["\']?\s*$')

    actions_blocks = [
        b
        for b in blocks
        if re.search(
            r'(?m)^\s*-\s+package-ecosystem:\s*["\']?github-actions["\']?\s*$',
            b,
        )
    ]
    self.assertEqual(
        len(actions_blocks), 1, "Expected one github-actions update block"
    )
    self.assertRegex(
        actions_blocks[0], r'(?m)^\s*directory:\s*["\']?/["\']?\s*$'
    )
    self.assertRegex(
        actions_blocks[0], r'(?m)^\s*interval:\s*["\']?weekly["\']?\s*$'
    )
    self.assertRegex(actions_blocks[0], r"(?m)^\s*github-actions:\s*$")
    self.assertRegex(actions_blocks[0], r'(?m)^\s*-\s+["\']?\*["\']?\s*$')

    # Verify monitored target files exist at the configured repository paths.
    self.assertTrue(os.path.isfile(REQUIREMENTS_PATH))
    self.assertTrue(os.path.isfile(CI_WORKFLOW_PATH))

  def test_dependabot_prs_trigger_ci_and_invalidate_venv_cache(self):
    """Dependabot pip PRs trigger ci.yml on main and invalidate the .venv cache key (GH-668)."""
    from lib.guards.semgrep_rules import (
        YamlParserUnavailableError,
        load_yaml_document,
    )

    self.assertTrue(os.path.isfile(DEPENDABOT_PATH))
    self.assertTrue(os.path.isfile(REQUIREMENTS_PATH))
    self.assertTrue(os.path.isfile(CI_WORKFLOW_PATH))

    with open(CI_WORKFLOW_PATH, "r", encoding="utf-8") as handle:
      ci_text = handle.read()

    try:
      ci_doc = load_yaml_document(ci_text)
    except YamlParserUnavailableError:
      ci_doc = None

    if ci_doc is not None:
      triggers = ci_doc.get("on") if "on" in ci_doc else ci_doc.get(True, {})
      self.assertIn(
          "main",
          triggers.get("pull_request", {}).get("branches", []),
          "ci.yml must trigger on pull_request targeting main for Dependabot PRs",
      )

    self.assertRegex(
        ci_text,
        r"(?ms)^\s*pull_request:\s*\n\s*branches:\s*\[\s*main\s*\]",
    )
    self.assertIn("${{ hashFiles('requirements-dev.txt') }}", ci_text)
    self.assertNotIn("restore-keys:", ci_text)


if __name__ == "__main__":
  unittest.main()

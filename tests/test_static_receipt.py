"""Hermetic unit and boundary tests for unified static runner and 30_static_receipt.json (GH-873)."""

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from typing import Dict, List, Optional, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.active_state import ActiveStateStore, ActiveTargetState
from lib.gates.state_makefile import generate_state_makefile


def _seed_active_ticket(
    state_dir: str,
    *,
    target: str = "T30",
    target_name: str = "implementation-diff",
    status: str = "ACTIVE",
    complete: bool = False,
    ticket_id: str = "GH-873",
    branch: str = "feat/873-static-receipt",
) -> None:
  """Persists an explicit ActiveTargetState inside state_dir for tests."""
  ActiveStateStore(state_dir).save(
      ActiveTargetState(
          target=target,
          target_name=target_name,
          status=status,
          complete=complete,
          ticket_id=ticket_id,
          branch=branch,
      )
  )


def _read_file(path: str) -> str:
  """Reads UTF-8 text from path using a context manager."""
  with open(path, "r", encoding="utf-8") as fh:
    return fh.read()


def _write_file(path: str, content: str) -> str:
  """Creates parent directories and writes UTF-8 text to path."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    fh.write(content)
  return path


def _git(repo_root: str, *args: str) -> subprocess.CompletedProcess:
  """Runs a hermetic Git command with isolated global/system config."""
  env = dict(os.environ)
  env["GIT_CONFIG_GLOBAL"] = "/dev/null"
  env["GIT_CONFIG_NOSYSTEM"] = "1"
  env["GIT_AUTHOR_NAME"] = "Test Author"
  env["GIT_AUTHOR_EMAIL"] = "test@example.com"
  env["GIT_COMMITTER_NAME"] = "Test Author"
  env["GIT_COMMITTER_EMAIL"] = "test@example.com"
  proc = subprocess.run(
      ["git", *args],
      cwd=repo_root,
      env=env,
      capture_output=True,
      text=True,
      check=False,
  )
  if proc.returncode != 0:
    raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}")
  return proc


def _init_git_repo(
    repo_root: str,
    *,
    with_state_dir: bool = True,
    with_active_ticket: bool = True,
) -> str:
  """Initializes a hermetic Git repo with one tracked Python file and optional .workflow/state."""
  _git(repo_root, "init", "-q")
  _write_file(os.path.join(repo_root, ".git", "info", "exclude"), ".workflow/state/\n")
  _write_file(os.path.join(repo_root, "pkg", "mod.py"), "def answer():\n  return 42\n")
  _git(repo_root, "add", "-A")
  _git(repo_root, "commit", "-q", "-m", "chore: initial commit")
  if with_state_dir:
    state_dir = os.path.join(repo_root, ".workflow", "state")
    _write_file(
        os.path.join(state_dir, "Makefile"),
        generate_state_makefile(repo_root),
    )
    if with_active_ticket:
      _seed_active_ticket(state_dir)
  return repo_root


def _isolated_env(home_dir: str, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
  """Builds a clean test environment stripping CI and MAKEFLOW_FORCE_TEST_STATIC."""
  env = dict(os.environ)
  for key in (
      "CI",
      "MAKEFLOW_FORCE_TEST_STATIC",
      "SKIP_TEST_STATIC",
      "MAKEFLOW_FORCE_NO_SEMGREP",
      "STATIC_CHECK_FORCE_NO_LINTER",
  ):
    env.pop(key, None)
  env["HOME"] = home_dir
  env["MAKEFLOW_DISABLE_TERMINAL_TITLE"] = "1"
  env["MAKEFLOW_DISABLE_ALERTS"] = "1"
  env["GIT_CONFIG_GLOBAL"] = "/dev/null"
  env["GIT_CONFIG_NOSYSTEM"] = "1"
  if extra:
    env.update(extra)
  return env


class TestStaticReceiptCore(unittest.TestCase):
  """Slice 1: Sealed 30_static_receipt.json cache, superset upgrade, TOCTOU, and bypasses (GH-873)."""

  def test_profiles_cache_hit_under_200ms_and_receipt_schema(self) -> None:
    """GH-873: First run executes checks and seals receipt; second run hits cache in < 200 ms."""
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        STATIC_CHECK_PROFILES,
        StaticCheckRunRequest,
        run_static_checks,
        verify_static_receipt,
    )

    self.assertEqual(
        STATIC_CHECK_PROFILES["state"],
        ("ast-lint", "semgrep-check", "pack-gates"),
    )
    self.assertEqual(
        STATIC_CHECK_PROFILES["repo"],
        (
            "ast-lint",
            "semgrep-validate-rules",
            "semgrep-check",
            "static_check",
            "test_static_analysis",
        ),
    )
    self.assertEqual(
        STATIC_CHECK_PROFILES["auto_remediate"],
        ("ast-lint", "semgrep-check"),
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)

      calls: List[str] = []

      def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, f"{check_name} ok\n", ""

      env = _isolated_env(home)
      req = StaticCheckRunRequest(repo_root=repo, profile="repo", env=env)
      first = run_static_checks(req, check_executor=stub_exec)
      self.assertTrue(first.ok, first.message)
      self.assertEqual(first.exit_code, 0)
      self.assertFalse(first.cache_hit)
      self.assertEqual(
          calls,
          [
              "ast-lint",
              "semgrep-validate-rules",
              "semgrep-check",
              "static_check",
              "test_static_analysis",
          ],
      )

      receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
      self.assertTrue(os.path.isfile(receipt_path))
      with open(receipt_path, "r", encoding="utf-8") as fh:
        receipt = json.load(fh)
      for key in (
          "schema_version",
          "tree_hash",
          "head_sha",
          "makefile_sha256",
          "toolchain_hash",
          "checks_executed",
          "environment_hash",
          "verified",
          "exit_code",
          "seal",
      ):
        self.assertIn(key, receipt)
      self.assertEqual(
          receipt["checks_executed"],
          sorted(STATIC_CHECK_PROFILES["repo"]),
      )
      self.assertTrue(receipt["verified"])
      self.assertEqual(receipt["exit_code"], 0)
      self.assertEqual(len(receipt["seal"]), 64)

      valid_ok, verified_payload, reason = verify_static_receipt(
          repo,
          required_checks=STATIC_CHECK_PROFILES["repo"],
          env=env,
      )
      self.assertTrue(valid_ok, reason)
      self.assertIsNotNone(verified_payload)

      calls.clear()
      t0 = time.monotonic()
      second = run_static_checks(req, check_executor=stub_exec)
      elapsed_ms = (time.monotonic() - t0) * 1000.0
      self.assertTrue(second.ok, second.message)
      self.assertEqual(second.exit_code, 0)
      self.assertTrue(second.cache_hit)
      self.assertEqual(calls, [])
      self.assertLess(
          elapsed_ms,
          200.0,
          f"Verified cache hit took {elapsed_ms:.1f} ms (expected < 200 ms)",
      )

  def test_one_byte_tracked_and_untracked_file_edits_invalidate_receipt(self) -> None:
    """GH-873: Editing a tracked file or adding an untracked file invalidates 30_static_receipt.json."""
    from lib.guards.static_receipt import StaticCheckRunRequest, run_static_checks

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)
      env = _isolated_env(home)

      calls: List[str] = []

      def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      req = StaticCheckRunRequest(repo_root=repo, profile="state", env=env)
      self.assertTrue(run_static_checks(req, check_executor=stub_exec).ok)
      self.assertEqual(len(calls), 3)

      # 1-byte tracked file edit invalidates cache
      calls.clear()
      _write_file(os.path.join(repo, "pkg", "mod.py"), "def answer():\n  return 43\n")
      res_tracked = run_static_checks(req, check_executor=stub_exec)
      self.assertTrue(res_tracked.ok)
      self.assertFalse(res_tracked.cache_hit)
      self.assertEqual(calls, ["ast-lint", "semgrep-check", "pack-gates"])

      # 1-byte untracked non-ignored file invalidates cache
      calls.clear()
      _write_file(os.path.join(repo, "pkg", "extra.py"), "X = 1\n")
      res_untracked = run_static_checks(req, check_executor=stub_exec)
      self.assertTrue(res_untracked.ok)
      self.assertFalse(res_untracked.cache_hit)
      self.assertEqual(calls, ["ast-lint", "semgrep-check", "pack-gates"])

  def test_src_dir_partial_scan_never_reads_or_writes_receipt(self) -> None:
    """GH-873: Non-empty SRC_DIR neither consults nor writes 30_static_receipt.json."""
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        StaticCheckRunRequest,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)
      env = _isolated_env(home)
      receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)

      calls: List[str] = []

      def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      # Partial scan does not write receipt
      partial_req = StaticCheckRunRequest(
          repo_root=repo, profile="state", src_dir="pkg", env=env
      )
      res1 = run_static_checks(partial_req, check_executor=stub_exec)
      self.assertTrue(res1.ok)
      self.assertFalse(res1.cache_hit)
      self.assertFalse(os.path.exists(receipt_path))

      # Full scan writes receipt
      calls.clear()
      full_req = StaticCheckRunRequest(repo_root=repo, profile="state", env=env)
      self.assertTrue(run_static_checks(full_req, check_executor=stub_exec).ok)
      self.assertTrue(os.path.isfile(receipt_path))
      before_raw = _read_file(receipt_path)

      # Subsequent partial scan still bypasses receipt read and does not alter it
      calls.clear()
      res2 = run_static_checks(partial_req, check_executor=stub_exec)
      self.assertTrue(res2.ok)
      self.assertFalse(res2.cache_hit)
      self.assertEqual(calls, ["ast-lint", "semgrep-check", "pack-gates"])
      self.assertEqual(_read_file(receipt_path), before_raw)

  def test_superset_matching_runs_only_missing_checks_and_upgrades_receipt(self) -> None:
    """GH-873: Narrower state receipt never skips repo-only checks, runs missing ones, and upgrades receipt."""
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        StaticCheckRunRequest,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)
      env = _isolated_env(home)
      receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)

      calls: List[str] = []

      def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      # 1. Run state profile (ast-lint, semgrep-check, pack-gates)
      state_req = StaticCheckRunRequest(repo_root=repo, profile="state", env=env)
      r_state = run_static_checks(state_req, check_executor=stub_exec)
      self.assertTrue(r_state.ok)
      self.assertEqual(calls, ["ast-lint", "semgrep-check", "pack-gates"])

      # 2. Narrower auto_remediate profile (ast-lint, semgrep-check) is a full superset hit
      calls.clear()
      auto_req = StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env)
      r_auto = run_static_checks(auto_req, check_executor=stub_exec)
      self.assertTrue(r_auto.ok)
      self.assertTrue(r_auto.cache_hit)
      self.assertEqual(calls, [])

      # 3. Wider repo profile runs ONLY the 3 missing checks and upgrades checks_executed
      calls.clear()
      repo_req = StaticCheckRunRequest(repo_root=repo, profile="repo", env=env)
      r_repo = run_static_checks(repo_req, check_executor=stub_exec)
      self.assertTrue(r_repo.ok)
      self.assertFalse(r_repo.cache_hit)
      self.assertEqual(
          calls,
          ["semgrep-validate-rules", "static_check", "test_static_analysis"],
      )
      with open(receipt_path, "r", encoding="utf-8") as fh:
        upgraded = json.load(fh)
      self.assertEqual(
          upgraded["checks_executed"],
          sorted([
              "ast-lint",
              "pack-gates",
              "semgrep-check",
              "semgrep-validate-rules",
              "static_check",
              "test_static_analysis",
          ]),
      )

      # 4. Second repo run is now a full cache hit
      calls.clear()
      r_repo2 = run_static_checks(repo_req, check_executor=stub_exec)
      self.assertTrue(r_repo2.ok)
      self.assertTrue(r_repo2.cache_hit)
      self.assertEqual(calls, [])

  def test_toctou_working_tree_mutation_rejects_receipt_write(self) -> None:
    """GH-873: If a check mutates the working tree during execution, no receipt is written."""
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        StaticCheckRunRequest,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)
      env = _isolated_env(home)
      receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)

      def mutating_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        if check_name == "ast-lint":
          _write_file(os.path.join(repo, "pkg", "dirty.py"), "MUTATED = True\n")
        return 0, "", ""

      req = StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env)
      res = run_static_checks(req, check_executor=mutating_exec)
      self.assertTrue(res.ok)
      self.assertFalse(res.receipt_written)
      self.assertFalse(os.path.exists(receipt_path))

  def test_tampered_receipt_fails_closed_and_reruns_checks(self) -> None:
    """GH-873: Tampering any sealed field or seal causes cache miss and fresh re-execution."""
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        StaticCheckRunRequest,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)
      env = _isolated_env(home)
      receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)

      calls: List[str] = []

      def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      req = StaticCheckRunRequest(repo_root=repo, profile="state", env=env)
      self.assertTrue(run_static_checks(req, check_executor=stub_exec).ok)
      original = json.loads(_read_file(receipt_path))

      for label, mutator in (
          ("bad_seal", lambda d: d.update({"seal": "0" * 64})),
          ("extra_check", lambda d: d.update({"checks_executed": sorted(d["checks_executed"] + ["static_check"])})),
          ("tree_hash", lambda d: d.update({"tree_hash": "a" * 40})),
          ("env_hash", lambda d: d.update({"environment_hash": "b" * 64})),
          ("head_sha", lambda d: d.update({"head_sha": "c" * 40})),
          ("corrupt_json", None),
      ):
        with self.subTest(tamper=label):
          if mutator is None:
            _write_file(receipt_path, "{not valid json")
          else:
            mutated = dict(original)
            mutator(mutated)
            _write_file(receipt_path, json.dumps(mutated, indent=2) + "\n")
          calls.clear()
          res = run_static_checks(req, check_executor=stub_exec)
          self.assertTrue(res.ok)
          self.assertFalse(res.cache_hit)
          self.assertEqual(calls, ["ast-lint", "semgrep-check", "pack-gates"])

  def test_force_run_ci_bypass_missing_state_dir_and_no_force_skip_flag(self) -> None:
    """GH-873: MAKEFLOW_FORCE_TEST_STATIC=1 bypasses reads; CI=true and missing state dir bypass all receipt I/O; SKIP_TEST_STATIC does nothing."""
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        StaticCheckRunRequest,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo, with_state_dir=False)
      receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
      state_dir = os.path.join(repo, ".workflow", "state")

      calls: List[str] = []

      def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      # 1. Missing .workflow/state/ bypasses reads and writes without creating .workflow/state/
      env_base = _isolated_env(home)
      res_nostate = run_static_checks(
          StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env_base),
          check_executor=stub_exec,
      )
      self.assertTrue(res_nostate.ok)
      self.assertFalse(res_nostate.cache_hit)
      self.assertFalse(res_nostate.receipt_written)
      self.assertFalse(os.path.exists(state_dir))

      # 2. Even with SKIP_TEST_STATIC=1 set, checks MUST still execute (zero force-skip surface)
      calls.clear()
      env_skip = _isolated_env(home, {"SKIP_TEST_STATIC": "1"})
      res_skip = run_static_checks(
          StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env_skip),
          check_executor=stub_exec,
      )
      self.assertTrue(res_skip.ok)
      self.assertEqual(calls, ["ast-lint", "semgrep-check"])

      # Create .workflow/state/Makefile and active ticket state for remaining checks
      _write_file(
          os.path.join(state_dir, "Makefile"),
          generate_state_makefile(repo),
      )
      _seed_active_ticket(state_dir)

      # 3. CI=true bypasses reads and writes
      calls.clear()
      env_ci = _isolated_env(home, {"CI": "true"})
      res_ci = run_static_checks(
          StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env_ci),
          check_executor=stub_exec,
      )
      self.assertTrue(res_ci.ok)
      self.assertFalse(res_ci.cache_hit)
      self.assertFalse(res_ci.receipt_written)
      self.assertFalse(os.path.exists(receipt_path))

      # 4. Normal run seals receipt, then MAKEFLOW_FORCE_TEST_STATIC=1 bypasses cache read
      calls.clear()
      self.assertTrue(
          run_static_checks(
              StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env_base),
              check_executor=stub_exec,
          ).ok
      )
      self.assertTrue(os.path.isfile(receipt_path))

      calls.clear()
      env_force = _isolated_env(home, {"MAKEFLOW_FORCE_TEST_STATIC": "1"})
      res_force = run_static_checks(
          StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env_force),
          check_executor=stub_exec,
      )
      self.assertTrue(res_force.ok)
      self.assertFalse(res_force.cache_hit)
      self.assertEqual(calls, ["ast-lint", "semgrep-check"])

      # 5. CI=true also ignores an existing valid receipt
      calls.clear()
      res_ci2 = run_static_checks(
          StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env_ci),
          check_executor=stub_exec,
      )
      self.assertTrue(res_ci2.ok)
      self.assertFalse(res_ci2.cache_hit)
      self.assertEqual(calls, ["ast-lint", "semgrep-check"])

  def test_failing_check_returns_nonzero_and_clears_stale_receipt(self) -> None:
    """GH-873: A failing check exits non-zero, does not seal, and unlinks any stale receipt."""
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        StaticCheckRunRequest,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)
      env = _isolated_env(home)
      receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
      _write_file(receipt_path, '{"stale": true}\n')

      def failing_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        if check_name == "semgrep-check":
          return 2, "", "semgrep finding"
        return 0, "", ""

      res = run_static_checks(
          StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env),
          check_executor=failing_exec,
      )
      self.assertFalse(res.ok)
      self.assertEqual(res.exit_code, 2)
      self.assertEqual(res.failed_check, "semgrep-check")
      self.assertFalse(os.path.exists(receipt_path))


class TestStaticEnvironmentHashInvalidation(unittest.TestCase):
  """Slice 2: Gitignored config, rules, ticket_packs, and semgrep binary/version invalidation (GH-873)."""

  def _make_executable(self, path: str, content: str) -> str:
    """Writes an executable script to path and returns path."""
    _write_file(path, content)
    os.chmod(path, 0o755)
    return path

  def test_gitignored_config_ticket_packs_and_rule_tiers_invalidate_receipt(self) -> None:
    """GH-873: Editing .workflow/config.json, ticket_packs.json, .workflow/rules, agent rules, or extraRuleDirs invalidates receipt."""
    from lib.config.agent_paths import AgentPathRegistry
    from lib.guards.static_receipt import (
        StaticCheckRunRequest,
        compute_static_environment_hash,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      extra_rules = os.path.join(tmp, "external_rules")
      os.makedirs(repo)
      os.makedirs(home)
      os.makedirs(extra_rules)
      _init_git_repo(repo)
      # Gitignore .workflow/rules/ and .workflow/config.json to prove git write-tree cannot see them
      _write_file(
          os.path.join(repo, ".git", "info", "exclude"),
          ".workflow/state/\n.workflow/rules/\n.workflow/config.json\n",
      )
      env = _isolated_env(home, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"})

      calls: List[str] = []

      def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      req = StaticCheckRunRequest(repo_root=repo, profile="state", env=env)
      self.assertTrue(run_static_checks(req, check_executor=stub_exec).ok)
      self.assertEqual(len(calls), 3)

      # 1. Edit gitignored .workflow/config.json (semgrep.extraRuleDirs)
      calls.clear()
      _write_file(
          os.path.join(repo, ".workflow", "config.json"),
          json.dumps({"semgrep": {"extraRuleDirs": [extra_rules]}}, indent=2) + "\n",
      )
      r_cfg = run_static_checks(req, check_executor=stub_exec)
      self.assertFalse(r_cfg.cache_hit)
      self.assertEqual(len(calls), 3)

      # 2. Add rule file inside extraRuleDirs
      calls.clear()
      _write_file(os.path.join(extra_rules, "python", "r1.yaml"), "rules: []\n")
      r_extra = run_static_checks(req, check_executor=stub_exec)
      self.assertFalse(r_extra.cache_hit)
      self.assertEqual(len(calls), 3)

      # 3. Add rule file inside .workflow/rules/
      calls.clear()
      _write_file(
          os.path.join(repo, ".workflow", "rules", "python", "local.yaml"),
          "rules: []\n",
      )
      r_local = run_static_checks(req, check_executor=stub_exec)
      self.assertFalse(r_local.cache_hit)
      self.assertEqual(len(calls), 3)

      # 4. Add rule file inside {agent_data}/rules/
      calls.clear()
      profile = AgentPathRegistry(home_dir=home).get_profile()
      _write_file(
          os.path.join(profile.plugin_data_dir, "rules", "python", "user.yaml"),
          "rules: []\n",
      )
      r_user = run_static_checks(req, check_executor=stub_exec)
      self.assertFalse(r_user.cache_hit)
      self.assertEqual(len(calls), 3)

      # 5. Create and mutate .workflow/state/ticket_packs.json
      calls.clear()
      tp_path = os.path.join(repo, ".workflow", "state", "ticket_packs.json")
      _write_file(tp_path, json.dumps({"enabled": []}, indent=2) + "\n")
      r_tp = run_static_checks(req, check_executor=stub_exec)
      self.assertFalse(r_tp.cache_hit)
      self.assertEqual(len(calls), 3)

      h_before = compute_static_environment_hash(repo, env=env, home_dir=home)
      _write_file(tp_path, json.dumps({"enabled": ["demo"]}, indent=2) + "\n")
      h_after = compute_static_environment_hash(repo, env=env, home_dir=home)
      self.assertNotEqual(h_before, h_after)

  def test_semgrep_availability_path_and_version_invalidate_receipt(self) -> None:
    """GH-873: Installing .venv/bin/semgrep (make setup-venv) or upgrading version invalidates pre-venv receipt."""
    from lib.guards.static_receipt import (
        StaticCheckRunRequest,
        compute_static_environment_hash,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      empty_bin = os.path.join(tmp, "empty_bin")
      os.makedirs(repo)
      os.makedirs(home)
      os.makedirs(empty_bin)
      _init_git_repo(repo)
      _write_file(
          os.path.join(repo, ".git", "info", "exclude"),
          ".workflow/state/\n.venv/\n",
      )

      # 1. Pre-venv run with no semgrep on PATH
      env_no_sg = _isolated_env(home, {"PATH": empty_bin})
      calls: List[str] = []

      def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      req = StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env_no_sg)
      self.assertTrue(run_static_checks(req, check_executor=stub_exec).ok)
      self.assertEqual(len(calls), 2)
      h_absent = compute_static_environment_hash(repo, env=env_no_sg, home_dir=home)

      # 2. Simulate make setup-venv installing .venv/bin/semgrep + dist-info METADATA
      self._make_executable(
          os.path.join(repo, ".venv", "bin", "semgrep"),
          "#!/bin/sh\necho 1.190.0\n",
      )
      meta_path = os.path.join(
          repo,
          ".venv",
          "lib",
          "python3.13",
          "site-packages",
          "semgrep-1.190.0.dist-info",
          "METADATA",
      )
      _write_file(meta_path, "Metadata-Version: 2.1\nName: semgrep\nVersion: 1.190.0\n")

      h_v1 = compute_static_environment_hash(repo, env=env_no_sg, home_dir=home)
      self.assertNotEqual(h_absent, h_v1)

      calls.clear()
      r_after_venv = run_static_checks(req, check_executor=stub_exec)
      self.assertFalse(r_after_venv.cache_hit)
      self.assertEqual(calls, ["ast-lint", "semgrep-check"])

      # 3. Upgrading semgrep version invalidates again
      _write_file(meta_path, "Metadata-Version: 2.1\nName: semgrep\nVersion: 1.191.0\n")
      h_v2 = compute_static_environment_hash(repo, env=env_no_sg, home_dir=home)
      self.assertNotEqual(h_v1, h_v2)

      calls.clear()
      r_upgraded = run_static_checks(req, check_executor=stub_exec)
      self.assertFalse(r_upgraded.cache_hit)
      self.assertEqual(calls, ["ast-lint", "semgrep-check"])

  def test_toctou_gitignored_input_mutation_during_check_rejects_receipt_write(self) -> None:
    """GH-873: Mutating a gitignored rule/config during execution rejects receipt sealing."""
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        StaticCheckRunRequest,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)
      _write_file(
          os.path.join(repo, ".git", "info", "exclude"),
          ".workflow/state/\n.workflow/rules/\n",
      )
      env = _isolated_env(home, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"})
      receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)

      def mutating_rule_exec(
          check_name: str, _req: StaticCheckRunRequest
      ) -> Tuple[int, str, str]:
        if check_name == "ast-lint":
          _write_file(
              os.path.join(repo, ".workflow", "rules", "python", "injected.yaml"),
              "rules: []\n",
          )
        return 0, "", ""

      res = run_static_checks(
          StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env),
          check_executor=mutating_rule_exec,
      )
      self.assertTrue(res.ok)
      self.assertFalse(res.receipt_written)
      self.assertFalse(os.path.exists(receipt_path))


class TestStaticRunnerWiring(unittest.TestCase):
  """Slice 3: CLI dispatch, Makefiles, auto_remediate, and _command_includes_static_checks wiring (GH-873)."""

  def test_workflow_gates_cli_run_test_static_dispatches_and_hits_cache(self) -> None:
    """GH-873: workflow_gates.py run-test-static runs checks via CLI and reuses sealed receipt."""
    from unittest import mock

    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.guards import static_receipt

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)
      env = _isolated_env(home, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"})

      calls: List[str] = []

      def stub_exec(check_name: str, _req: static_receipt.StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      with (
          mock.patch.dict(os.environ, env, clear=True),
          mock.patch.object(static_receipt, "_default_check_executor", side_effect=stub_exec),
      ):
        out1, err1 = io.StringIO(), io.StringIO()
        rc1 = WorkflowGatesScript().execute(
            ["--repo-root", repo, "run-test-static", "--profile", "auto_remediate", "--json"],
            stdout=out1,
            stderr=err1,
        )
        self.assertEqual(rc1, 0, err1.getvalue())
        p1 = json.loads(out1.getvalue())
        self.assertTrue(p1["ok"])
        self.assertFalse(p1["cache_hit"])
        self.assertTrue(p1["receipt_written"])
        self.assertEqual(calls, ["ast-lint", "semgrep-check"])

        calls.clear()
        out2, err2 = io.StringIO(), io.StringIO()
        rc2 = WorkflowGatesScript().execute(
            ["--repo-root", repo, "run-test-static", "--profile", "auto_remediate", "--json"],
            stdout=out2,
            stderr=err2,
        )
        self.assertEqual(rc2, 0, err2.getvalue())
        p2 = json.loads(out2.getvalue())
        self.assertTrue(p2["ok"])
        self.assertTrue(p2["cache_hit"])
        self.assertEqual(calls, [])

  def test_makefiles_remove_static_prereqs_export_force_env_and_have_no_skip_flag(self) -> None:
    """GH-873: Root and state Makefiles route test-static through run-test-static with zero prereqs and no SKIP_TEST_STATIC."""
    with open(os.path.join(REPO_ROOT, "Makefile"), "r", encoding="utf-8") as fh:
      root_mk = fh.read()
    self.assertIn("MAKEFLOW_FORCE_TEST_STATIC=1", root_mk)
    self.assertNotIn("SKIP_TEST_STATIC", root_mk)
    self.assertNotIn("test-static: ast-lint", root_mk)
    self.assertIn("\ntest-static:\n", root_mk)
    ts_block = root_mk.split("\ntest-static:\n", 1)[1].split("\n\n", 1)[0]
    self.assertIn("run-test-static", ts_block)
    self.assertIn("--profile repo", ts_block)

    with tempfile.TemporaryDirectory() as tmp:
      state_mk = generate_state_makefile(tmp)
    self.assertNotIn("SKIP_TEST_STATIC", state_mk)
    self.assertNotIn("test-static: ast-lint", state_mk)
    self.assertIn("\ntest-static:\n", state_mk)
    state_ts = state_mk.split("\ntest-static:\n", 1)[1]
    self.assertIn("run-test-static", state_ts)
    self.assertIn("--profile state", state_ts)
    self.assertIn("SRC_DIR=", state_ts)

  def test_auto_remediate_default_static_runner_reuses_sealed_receipt(self) -> None:
    """GH-873: _default_static_check_runner routes through run_static_checks and hits valid receipt with zero subprocesses."""
    from unittest import mock

    from lib.gates.auto_remediate import _default_static_check_runner
    from lib.guards import static_receipt

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)
      env = _isolated_env(home, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"})

      # Pre-seal a valid state receipt
      req = static_receipt.StaticCheckRunRequest(repo_root=repo, profile="state", env=env)
      self.assertTrue(
          static_receipt.run_static_checks(
              req, check_executor=lambda _c, _r: (0, "", "")
          ).ok
      )

      with (
          mock.patch.dict(os.environ, env, clear=True),
          mock.patch.object(
              static_receipt,
              "_default_check_executor",
              side_effect=AssertionError("Should reuse verified receipt without running checks"),
          ),
      ):
        ok, detail = _default_static_check_runner(repo)
        self.assertTrue(ok, detail)
        self.assertIn("30_static_receipt.json", detail)

  def test_command_includes_static_checks_recognizes_unified_runner_and_fails_closed(self) -> None:
    """GH-873: _command_includes_static_checks recognizes run-test-static profiles and rejects incomplete or scoped recipes."""
    from lib.guards.regression_gate import _command_includes_static_checks

    # Live root Makefile must still prove static checks are included
    self.assertTrue(_command_includes_static_checks(REPO_ROOT, "make test"))
    self.assertTrue(_command_includes_static_checks(REPO_ROOT, "make all"))

    with tempfile.TemporaryDirectory() as tmp:
      # Valid unified runner profile=repo with zero prereqs
      _write_file(
          os.path.join(tmp, "Makefile"),
          (
              "test-static:\n"
              "\t@$(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --profile repo\n"
              "test: test-static\n"
              "\t@true\n"
          ),
      )
      self.assertTrue(_command_includes_static_checks(tmp, "make test"))

      # Fail closed when recipe passes non-empty --src-dir
      _write_file(
          os.path.join(tmp, "Makefile"),
          (
              "test-static:\n"
              "\t@$(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --profile state --src-dir pkg\n"
              "test: test-static\n"
              "\t@true\n"
          ),
      )
      self.assertFalse(_command_includes_static_checks(tmp, "make test"))

      # Fail closed when recipe requests only ast-lint without semgrep-check
      _write_file(
          os.path.join(tmp, "Makefile"),
          (
              "test-static:\n"
              "\t@$(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --checks ast-lint\n"
              "test: test-static\n"
              "\t@true\n"
          ),
      )
      self.assertFalse(_command_includes_static_checks(tmp, "make test"))


class TestStaticReceiptGovernanceAndLifecycle(unittest.TestCase):
  """Slice 4: PreToolUse write block, governance sets, cleanup, and 99_next_action.md note (GH-873)."""

  def test_governance_constants_and_pre_tool_use_block_direct_receipt_writes(self) -> None:
    """GH-873: 30_static_receipt.json and static_receipt.py are registered and PreToolUse blocks direct writes."""
    from lib.active_state import INTERNAL_STATE_JSON_FILES
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import (
        GOVERNANCE_FILE_RELPATHS,
        STATE_GOVERNANCE_RELPATHS,
        evaluate_tool_call,
    )
    from lib.guards.tdd_guard import CORE_GOVERNANCE_FILES

    self.assertIn(".workflow/state/30_static_receipt.json", STATE_GOVERNANCE_RELPATHS)
    self.assertIn("lib/guards/static_receipt.py", CORE_GOVERNANCE_FILES)
    self.assertIn("lib/guards/static_receipt.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/guards/static_receipt.py", HARNESS_INTERNAL_RELPATHS)
    self.assertIn("30_static_receipt.json", INTERNAL_STATE_JSON_FILES)

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo)
      receipt_abs = os.path.join(repo, ".workflow", "state", "30_static_receipt.json")
      payload = {
          "workspacePaths": [repo],
          "toolCall": {
              "name": "write_file",
              "args": {
                  "Path": receipt_abs,
                  "Content": '{"verified": true}\n',
                  "Overwrite": True,
              },
          },
      }
      result = evaluate_tool_call(payload)
      self.assertEqual(result.get("decision"), "deny", result)

  def test_cancel_intake_and_finish_cleanup_remove_static_receipt(self) -> None:
    """GH-873: State reset, cancel, and finish cleanup remove .workflow/state/30_static_receipt.json."""
    from lib.gates.cancel_gates import _CANCEL_RECEIPT_FILES
    from lib.gates.intake_gates import cleanup_tdd_receipt
    from lib.gates.state_machine import _finalize_completed_ticket

    self.assertIn("30_static_receipt.json", _CANCEL_RECEIPT_FILES)

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo)
      state_dir = os.path.join(repo, ".workflow", "state")
      receipt_path = os.path.join(state_dir, "30_static_receipt.json")

      _write_file(receipt_path, '{"verified": true}\n')
      cleanup_tdd_receipt(repo, ticket_id="GH-873")
      self.assertFalse(os.path.exists(receipt_path))

      _write_file(receipt_path, '{"verified": true}\n')
      _finalize_completed_ticket(state_dir, workspace_dir=repo, previous_target="T90")
      self.assertFalse(os.path.exists(receipt_path))

  def test_next_action_card_adds_static_check_note_when_regression_includes_static_checks(self) -> None:
    """GH-873: 99_next_action.md notes verify-regression includes test-static when _command_includes_static_checks is True."""
    from lib.gates.state_machine import RenderCardSpec, render_next_action_card

    with tempfile.TemporaryDirectory() as tmp:
      repo_with = os.path.join(tmp, "repo_with")
      os.makedirs(repo_with)
      _init_git_repo(repo_with)
      _write_file(
          os.path.join(repo_with, "Makefile"),
          (
              "test-static:\n"
              "\t@python3 scripts/workflow_gates.py --repo-root . run-test-static --profile repo\n"
              "test: test-static\n"
              "\t@true\n"
          ),
      )
      md_with = render_next_action_card(
          RenderCardSpec(
              state_dir=os.path.join(repo_with, ".workflow", "state"),
              workspace_dir=repo_with,
              active_target="T30",
              previous_target="T20",
          )
      )
      self.assertIn("- Static Checks:", md_with)
      self.assertIn("verify-regression", md_with)
      self.assertIn("test-static", md_with)

      repo_without = os.path.join(tmp, "repo_without")
      os.makedirs(repo_without)
      _init_git_repo(repo_without)
      _write_file(
          os.path.join(repo_without, "Makefile"),
          "test:\n\t@true\n",
      )
      md_without = render_next_action_card(
          RenderCardSpec(
              state_dir=os.path.join(repo_without, ".workflow", "state"),
              workspace_dir=repo_without,
              active_target="T30",
              previous_target="T20",
          )
      )
      self.assertNotIn("- Static Checks:", md_without)


class TestStaticReceiptRemediationRegressions(unittest.TestCase):
  """Round 1 critic remediation tests: BLOCKER-1..4, NBO-1, and NBO-2 (GH-873)."""

  def test_blocker1_active_scar_pack_file_edits_invalidate_env_hash_and_receipt(self) -> None:
    """BLOCKER-1: Editing rules or gates inside an active Scar Pack invalidates environment_hash and 30_static_receipt.json."""
    from lib.guards.static_receipt import (
        StaticCheckRunRequest,
        compute_static_environment_hash,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      pack_dir = os.path.join(tmp, "ext_pack")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)

      rule_file = _write_file(
          os.path.join(pack_dir, "rules", "python", "SCAR-PACK-0001.yaml"),
          (
              "rules:\n"
              "  - id: SCAR-PACK-0001\n"
              "    languages: [python]\n"
              "    severity: ERROR\n"
              "    message: demo\n"
              "    pattern: eval(...)\n"
              "    metadata:\n"
              "      license: MIT\n"
          ),
      )
      gate_file = _write_file(
          os.path.join(pack_dir, "gates", "check_demo.py"),
          "import sys\nsys.exit(0)\n",
      )
      _write_file(
          os.path.join(pack_dir, "pack.json"),
          json.dumps(
              {
                  "schemaVersion": 1,
                  "id": "demo-pack",
                  "name": "Demo Pack",
                  "version": "1.0.0",
                  "license": "MIT",
                  "kind": "compliance",
                  "description": "Demo Scar Pack for static receipt invalidation test.",
                  "languages": ["python"],
                  "rulesDir": "rules",
                  "gates": [{"id": "demo-gate", "command": [sys.executable, "gates/check_demo.py"]}],
              },
              indent=2,
          )
          + "\n",
      )
      _write_file(
          os.path.join(repo, ".git", "info", "exclude"),
          ".workflow/state/\n.workflow/config.json\n",
      )
      _write_file(
          os.path.join(repo, ".workflow", "config.json"),
          json.dumps({"packs": {"paths": [pack_dir], "enforcement": "strict"}}, indent=2) + "\n",
      )
      env = _isolated_env(home, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"})

      calls: List[str] = []

      def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      req = StaticCheckRunRequest(repo_root=repo, profile="state", env=env)
      r1 = run_static_checks(req, check_executor=stub_exec)
      self.assertTrue(r1.ok)
      self.assertTrue(r1.receipt_written)
      h1 = compute_static_environment_hash(repo, env=env, home_dir=home)

      # Edit rule file inside external Scar Pack
      _write_file(rule_file, _read_file(rule_file) + "# edited rule\n")
      h2 = compute_static_environment_hash(repo, env=env, home_dir=home)
      self.assertNotEqual(h1, h2)
      calls.clear()
      r2 = run_static_checks(req, check_executor=stub_exec)
      self.assertTrue(r2.ok)
      self.assertFalse(r2.cache_hit)
      self.assertEqual(calls, ["ast-lint", "semgrep-check", "pack-gates"])

      # Edit gate script inside external Scar Pack
      _write_file(gate_file, "import sys\n# edited gate\nsys.exit(0)\n")
      h3 = compute_static_environment_hash(repo, env=env, home_dir=home)
      self.assertNotEqual(h2, h3)
      calls.clear()
      r3 = run_static_checks(req, check_executor=stub_exec)
      self.assertTrue(r3.ok)
      self.assertFalse(r3.cache_hit)
      self.assertEqual(calls, ["ast-lint", "semgrep-check", "pack-gates"])

  def test_blocker2_cross_profile_env_hash_matches_with_venv_python_and_no_cwd_shadow(self) -> None:
    """BLOCKER-2: state and repo (with venv_python='python3' or '.venv/bin/python') share environment_hash and upgrade receipt."""
    from lib.guards.static_receipt import (
        StaticCheckRunRequest,
        compute_static_environment_hash,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      empty_bin = os.path.join(tmp, "empty_bin")
      os.makedirs(repo)
      os.makedirs(home)
      os.makedirs(empty_bin)
      _init_git_repo(repo)
      _write_file(os.path.join(repo, ".git", "info", "exclude"), ".workflow/state/\n.venv/\n")

      # Case A: .venv absent, repo passes bare venv_python="python3"
      env_no_sg = _isolated_env(home, {"PATH": empty_bin})
      h_state_a = compute_static_environment_hash(repo, env=env_no_sg, home_dir=home)
      h_repo_a = compute_static_environment_hash(
          repo, venv_python="python3", env=env_no_sg, home_dir=home
      )
      self.assertEqual(h_state_a, h_repo_a)

      # Case B: .venv has python + semgrep; state omits venv_python while repo passes .venv/bin/python
      venv_bin = os.path.join(repo, ".venv", "bin")
      venv_py = _write_file(os.path.join(venv_bin, "python"), f"#!/bin/sh\nexec {sys.executable} \"$@\"\n")
      os.chmod(venv_py, 0o755)
      venv_sg = _write_file(os.path.join(venv_bin, "semgrep"), "#!/bin/sh\necho 1.190.0\n")
      os.chmod(venv_sg, 0o755)
      _write_file(
          os.path.join(
              repo, ".venv", "lib", "python3.13", "site-packages", "semgrep-1.190.0.dist-info", "METADATA"
          ),
          "Metadata-Version: 2.1\nName: semgrep\nVersion: 1.190.0\n",
      )

      h_state_b = compute_static_environment_hash(repo, env=env_no_sg, home_dir=home)
      h_repo_b = compute_static_environment_hash(
          repo, venv_python=venv_py, env=env_no_sg, home_dir=home
      )
      self.assertEqual(h_state_b, h_repo_b)

      calls: List[str] = []

      def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      # Seal state profile without venv_python, then upgrade via repo profile WITH venv_python
      r_state = run_static_checks(
          StaticCheckRunRequest(repo_root=repo, profile="state", env=env_no_sg),
          check_executor=stub_exec,
      )
      self.assertTrue(r_state.ok)
      self.assertEqual(calls, ["ast-lint", "semgrep-check", "pack-gates"])

      calls.clear()
      r_repo = run_static_checks(
          StaticCheckRunRequest(
              repo_root=repo, profile="repo", venv_python=venv_py, env=env_no_sg
          ),
          check_executor=stub_exec,
      )
      self.assertTrue(r_repo.ok)
      self.assertFalse(r_repo.cache_hit)
      self.assertEqual(
          calls,
          ["semgrep-validate-rules", "static_check", "test_static_analysis"],
      )

  def test_blocker3_dual_root_self_hosted_checkout_shares_and_upgrades_receipt(self) -> None:
    """BLOCKER-3: Distinct installed plugin root and self-hosted Makeflow checkout share and upgrade 30_static_receipt.json."""
    from unittest import mock

    from lib.gates.plugin_gates import REQUIRED_PLUGIN_FILES
    from lib.guards import static_receipt
    from lib.guards.tdd_guard import CORE_GOVERNANCE_FILES

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "makeflow_ws")
      installed = os.path.join(tmp, "installed_plugin")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(installed)
      os.makedirs(home)

      # Seed self-hosted Makeflow markers + core governance files in workspace
      _git(repo, "init", "-q")
      _write_file(os.path.join(repo, ".git", "info", "exclude"), ".workflow/state/\n")
      for rel in sorted(set(REQUIRED_PLUGIN_FILES) | set(CORE_GOVERNANCE_FILES)):
        src = os.path.join(REPO_ROOT, rel)
        if os.path.isfile(src):
          _write_file(os.path.join(repo, rel), _read_file(src))
      _write_file(
          os.path.join(repo, "skills", "makeflow", "data", "rules", "python", "r.yaml"),
          "rules: []\n",
      )
      _git(repo, "add", "-A")
      _git(repo, "commit", "-q", "-m", "chore: seed self-hosted checkout")

      # State Makefile synthesized by distinct installed plugin root (different path than workspace!)
      _write_file(
          os.path.join(repo, ".workflow", "state", "Makefile"),
          f"# Synthesized by {installed}/scripts/workflow_gates.py\ntest-static:\n\t@true\n",
      )
      _seed_active_ticket(os.path.join(repo, ".workflow", "state"))
      env = _isolated_env(home, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"})

      calls: List[str] = []

      def stub_exec(check_name: str, _req: static_receipt.StaticCheckRunRequest) -> Tuple[int, str, str]:
        calls.append(check_name)
        return 0, "", ""

      # 1. Installed plugin runs state profile (PLUGIN_ROOT = installed)
      with mock.patch.object(static_receipt, "PLUGIN_ROOT", installed):
        r_installed = static_receipt.run_static_checks(
            static_receipt.StaticCheckRunRequest(
                repo_root=repo, profile="state", plugin_root=installed, env=env
            ),
            check_executor=stub_exec,
        )
      self.assertTrue(r_installed.ok)
      self.assertTrue(r_installed.receipt_written)
      self.assertEqual(calls, ["ast-lint", "semgrep-check", "pack-gates"])

      # 2. Workspace root Makefile runs repo profile (PLUGIN_ROOT = repo) -> must reuse ast-lint & semgrep-check!
      calls.clear()
      with mock.patch.object(static_receipt, "PLUGIN_ROOT", repo):
        r_ws = static_receipt.run_static_checks(
            static_receipt.StaticCheckRunRequest(
                repo_root=repo, profile="repo", plugin_root=repo, env=env
            ),
            check_executor=stub_exec,
        )
      self.assertTrue(r_ws.ok)
      self.assertFalse(r_ws.cache_hit)
      self.assertTrue(r_ws.receipt_written)
      self.assertEqual(
          calls,
          ["semgrep-validate-rules", "static_check", "test_static_analysis"],
      )

      # 3. Second repo run from workspace is a full cache hit
      calls.clear()
      with mock.patch.object(static_receipt, "PLUGIN_ROOT", repo):
        r_ws2 = static_receipt.run_static_checks(
            static_receipt.StaticCheckRunRequest(
                repo_root=repo, profile="repo", plugin_root=repo, env=env
            ),
            check_executor=stub_exec,
        )
      self.assertTrue(r_ws2.ok)
      self.assertTrue(r_ws2.cache_hit)
      self.assertEqual(calls, [])

  def test_blocker4_command_includes_static_checks_rejects_shell_operators_and_echo_wrappers(self) -> None:
    """BLOCKER-4: _command_includes_static_checks fails closed on echo, || true, ; true, false &&, pipes, redirects, and comments."""
    from lib.guards.regression_gate import _command_includes_static_checks

    bad_recipes = (
        ("echo_wrapper", "\t@echo python3 scripts/workflow_gates.py --repo-root . run-test-static --profile repo\n"),
        ("or_true", "\t@$(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --profile repo || true\n"),
        ("semicolon_true", "\t@$(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --profile repo ; true\n"),
        ("false_and", "\t@false && $(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --profile repo\n"),
        ("pipe_cat", "\t@$(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --profile repo | cat\n"),
        ("redirect_out", "\t@$(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --profile repo > /dev/null\n"),
        ("commented_out", "\t@# $(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --profile repo\n"),
        ("ignore_error_prefix", "\t-@$(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --profile repo\n"),
        ("at_ignore_error_prefix", "\t@-$(PYTHON) scripts/workflow_gates.py --repo-root . run-test-static --profile repo\n"),
    )
    with tempfile.TemporaryDirectory() as tmp:
      for label, recipe in bad_recipes:
        with self.subTest(case=label):
          _write_file(
              os.path.join(tmp, "Makefile"),
              f"test-static:\n{recipe}test: test-static\n\t@true\n",
          )
          self.assertFalse(
              _command_includes_static_checks(tmp, "make test"),
              f"Expected False for non-enforcing recipe {label}: {recipe!r}",
          )

      # Valid synthesized state Makefile recipe with SRC_DIR='$(subst ...)' must return True
      _write_file(
          os.path.join(tmp, "Makefile"),
          generate_state_makefile(tmp) + "\ntest: test-static\n\t@true\n",
      )
      self.assertTrue(_command_includes_static_checks(tmp, "make test"))

  def test_nbo1_and_nbo2_timeout_bounds_cli_error_reflexes_autopilot_disarm_and_make_env_src_dir(self) -> None:
    """NBO-1 & NBO-2: Non-positive/non-finite timeouts fail closed, CLI error reflexes + autopilot disarm + --make-env SRC_DIR work."""
    from unittest import mock

    from lib.approval_state import ApprovalStateStore
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.guards import static_receipt

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      os.makedirs(repo)
      os.makedirs(home)
      _init_git_repo(repo)
      env = _isolated_env(home, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"})

      # 1. NBO-1: Non-positive and non-finite timeouts fail closed
      for bad_timeout in (0, -1.0, float("inf"), float("nan")):
        with self.subTest(bad_timeout=bad_timeout):
          with self.assertRaises(ValueError):
            static_receipt.run_static_checks(
                static_receipt.StaticCheckRunRequest(
                    repo_root=repo,
                    profile="auto_remediate",
                    timeout_seconds=bad_timeout,
                    env=env,
                )
            )
          out_t, err_t = io.StringIO(), io.StringIO()
          rc_t = WorkflowGatesScript().execute(
              ["--repo-root", repo, "run-test-static", "--profile", "auto_remediate", "--timeout", str(bad_timeout)],
              stdout=out_t,
              stderr=err_t,
          )
          self.assertEqual(rc_t, 2)
          self.assertIn("INVALID_STATIC_TIMEOUT", err_t.getvalue())

      # 2. NBO-2: Invalid profile emits INVALID_STATIC_PROFILE (exit 2)
      out_p, err_p = io.StringIO(), io.StringIO()
      rc_p = WorkflowGatesScript().execute(
          ["--repo-root", repo, "run-test-static", "--profile", "bogus"],
          stdout=out_p,
          stderr=err_p,
      )
      self.assertEqual(rc_p, 2)
      self.assertIn("INVALID_STATIC_PROFILE", err_p.getvalue())

      # 3. NBO-2: STATIC_CHECK_FAILED & STATIC_ANALYSIS_SUITE_FAILED emit reflex exit 2 and disarm autopilot
      state_dir = os.path.join(repo, ".workflow", "state")
      for fail_check, expected_code in (
          ("static_check", "STATIC_CHECK_FAILED"),
          ("test_static_analysis", "STATIC_ANALYSIS_SUITE_FAILED"),
      ):
        with self.subTest(fail_check=fail_check):
          store = ApprovalStateStore(state_dir)
          store.arm_autopilot(ticket_id="GH-873", human_turn_step_index=1)
          self.assertTrue(store.load().autopilot.armed)

          def fail_exec(name: str, _req: static_receipt.StaticCheckRunRequest) -> Tuple[int, str, str]:
            if name == fail_check:
              return 1, "", "boom\n"
            return 0, "", ""

          with (
              mock.patch.dict(os.environ, env, clear=True),
              mock.patch.object(static_receipt, "_default_check_executor", side_effect=fail_exec),
          ):
            out_f, err_f = io.StringIO(), io.StringIO()
            rc_f = WorkflowGatesScript().execute(
                ["--repo-root", repo, "run-test-static", "--profile", "repo"],
                stdout=out_f,
                stderr=err_f,
            )
          self.assertEqual(rc_f, 2)
          self.assertIn(expected_code, err_f.getvalue())
          reloaded = ApprovalStateStore(state_dir).load().autopilot
          self.assertIsNotNone(reloaded)
          self.assertFalse(reloaded.armed)

      # 4. NBO-2: --make-env hydrates SRC_DIR from environment and bypasses receipt writes
      receipt_path = os.path.join(repo, static_receipt.DEFAULT_STATIC_RECEIPT_REL)
      if os.path.exists(receipt_path):
        os.unlink(receipt_path)
      env_src = dict(env)
      env_src["SRC_DIR"] = "pkg"
      seen_src_dirs: List[str] = []

      def capture_src_exec(_name: str, req_obj: static_receipt.StaticCheckRunRequest) -> Tuple[int, str, str]:
        seen_src_dirs.append(req_obj.src_dir)
        return 0, "", ""

      with (
          mock.patch.dict(os.environ, env_src, clear=True),
          mock.patch.object(static_receipt, "_default_check_executor", side_effect=capture_src_exec),
      ):
        out_m, err_m = io.StringIO(), io.StringIO()
        rc_m = WorkflowGatesScript().execute(
            ["--repo-root", repo, "run-test-static", "--profile", "state", "--make-env", "--json"],
            stdout=out_m,
            stderr=err_m,
        )
      self.assertEqual(rc_m, 0, err_m.getvalue())
      self.assertEqual(seen_src_dirs, ["pkg", "pkg", "pkg"])
      self.assertFalse(os.path.exists(receipt_path))


class TestStaticReceiptActiveLifecycleGating(unittest.TestCase):
  """GH-877: Idle workspaces bypass 30_static_receipt.json while active tickets retain reuse."""

  def test_idle_workspace_states_bypass_receipt_read_and_write(self) -> None:
    """GH-877: COMPLETE, CANCELED, and absent active_target.json bypass receipt reads, writes, and verification."""
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        StaticCheckRunRequest,
        run_static_checks,
        verify_static_receipt,
    )

    idle_cases = (
        ("complete", "T90", "finish", "COMPLETE", True),
        ("canceled", "T30", "cancel", "CANCELED", False),
        ("absent_active_target", "", "", "", False),
    )
    for label, target, target_name, status, complete in idle_cases:
      with self.subTest(idle_state=label):
        with tempfile.TemporaryDirectory() as tmp:
          repo = os.path.join(tmp, "repo")
          home = os.path.join(tmp, "home")
          os.makedirs(repo)
          os.makedirs(home)
          _init_git_repo(repo, with_state_dir=True, with_active_ticket=True)
          state_dir = os.path.join(repo, ".workflow", "state")
          receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
          env = _isolated_env(home, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"})

          calls: List[str] = []

          def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
            calls.append(check_name)
            return 0, "", ""

          # Seal a valid receipt while active, then transition to idle state to test both write & read bypass.
          req = StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env)
          active_res = run_static_checks(req, check_executor=stub_exec)
          self.assertTrue(active_res.ok)
          self.assertTrue(active_res.receipt_written)
          self.assertTrue(os.path.isfile(receipt_path))

          if status:
            _seed_active_ticket(
                state_dir,
                target=target,
                target_name=target_name,
                status=status,
                complete=complete,
                ticket_id="GH-877",
                branch="main",
            )
          else:
            ActiveStateStore(state_dir).clear()

          # 1. Existing receipt on an idle workspace must NOT be treated as a cache hit.
          verify_ok, verify_payload, verify_reason = verify_static_receipt(
              repo,
              required_checks=("ast-lint", "semgrep-check"),
              env=env,
          )
          self.assertFalse(verify_ok)
          self.assertIsNone(verify_payload)
          self.assertEqual(verify_reason, "no active ticket")

          calls.clear()
          idle_with_orphan = run_static_checks(req, check_executor=stub_exec)
          self.assertTrue(idle_with_orphan.ok)
          self.assertFalse(idle_with_orphan.cache_hit)
          self.assertFalse(idle_with_orphan.receipt_written)
          self.assertEqual(calls, ["ast-lint", "semgrep-check"])

          # 2. Clean idle workspace must NOT create 30_static_receipt.json.
          os.unlink(receipt_path)
          calls.clear()
          idle_clean = run_static_checks(req, check_executor=stub_exec)
          self.assertTrue(idle_clean.ok)
          self.assertFalse(idle_clean.cache_hit)
          self.assertFalse(idle_clean.receipt_written)
          self.assertEqual(calls, ["ast-lint", "semgrep-check"])
          self.assertFalse(os.path.exists(receipt_path))

  def test_active_ticket_targets_seal_upgrade_and_reuse_receipt(self) -> None:
    """GH-877: Active T30 and T40 tickets continue sealing, upgrading, and reusing 30_static_receipt.json."""
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        StaticCheckRunRequest,
        run_static_checks,
        verify_static_receipt,
    )

    for target, target_name in (("T30", "implementation-diff"), ("T40", "adversarial-review")):
      with self.subTest(target=target):
        with tempfile.TemporaryDirectory() as tmp:
          repo = os.path.join(tmp, "repo")
          home = os.path.join(tmp, "home")
          os.makedirs(repo)
          os.makedirs(home)
          _init_git_repo(repo, with_state_dir=True, with_active_ticket=False)
          state_dir = os.path.join(repo, ".workflow", "state")
          _seed_active_ticket(
              state_dir,
              target=target,
              target_name=target_name,
              status="ACTIVE",
              ticket_id="GH-877",
              branch="fix/877-idle-static-receipt-intake-block",
          )
          receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
          env = _isolated_env(home, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"})

          calls: List[str] = []

          def stub_exec(check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
            calls.append(check_name)
            return 0, "", ""

          r1 = run_static_checks(
              StaticCheckRunRequest(repo_root=repo, profile="auto_remediate", env=env),
              check_executor=stub_exec,
          )
          self.assertTrue(r1.ok)
          self.assertFalse(r1.cache_hit)
          self.assertTrue(r1.receipt_written)
          self.assertTrue(os.path.isfile(receipt_path))

          ok_v, payload_v, reason_v = verify_static_receipt(
              repo,
              required_checks=("ast-lint", "semgrep-check"),
              env=env,
          )
          self.assertTrue(ok_v, reason_v)
          self.assertIsNotNone(payload_v)

          calls.clear()
          r2 = run_static_checks(
              StaticCheckRunRequest(repo_root=repo, profile="state", env=env),
              check_executor=stub_exec,
          )
          self.assertTrue(r2.ok)
          self.assertFalse(r2.cache_hit)
          self.assertTrue(r2.receipt_written)
          self.assertEqual(calls, ["pack-gates"])

          calls.clear()
          r3 = run_static_checks(
              StaticCheckRunRequest(repo_root=repo, profile="state", env=env),
              check_executor=stub_exec,
          )
          self.assertTrue(r3.ok)
          self.assertTrue(r3.cache_hit)
          self.assertEqual(calls, [])

  def test_finish_then_idle_static_checks_then_intake_succeeds(self) -> None:
    """GH-877: Full sequence make finish -> run_static_checks -> run_intake_gate succeeds cleanly."""
    from lib.gates.intake_gates import IntakeGateRequest, run_intake_gate
    from lib.gates.state_machine import _finalize_completed_ticket
    from lib.guards.static_receipt import (
        DEFAULT_STATIC_RECEIPT_REL,
        StaticCheckRunRequest,
        run_static_checks,
    )

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      home = os.path.join(tmp, "home")
      lock_dir = os.path.join(tmp, "locks")
      os.makedirs(repo)
      os.makedirs(home)
      os.makedirs(lock_dir)
      _init_git_repo(repo, with_state_dir=True, with_active_ticket=True)
      _write_file(
          os.path.join(repo, ".git", "info", "exclude"),
          ".workflow/state/\n.workflow/archive/\n",
      )
      state_dir = os.path.join(repo, ".workflow", "state")
      receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
      env = _isolated_env(home, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"})

      def stub_exec(_check_name: str, _req: StaticCheckRunRequest) -> Tuple[int, str, str]:
        return 0, "", ""

      # Seal receipt during active ticket, then finish ticket.
      active_res = run_static_checks(
          StaticCheckRunRequest(repo_root=repo, profile="repo", env=env),
          check_executor=stub_exec,
      )
      self.assertTrue(active_res.ok)
      self.assertTrue(os.path.isfile(receipt_path))

      _finalize_completed_ticket(state_dir, workspace_dir=repo, previous_target="T90")
      self.assertFalse(os.path.exists(receipt_path))
      loaded = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(loaded)
      self.assertEqual(loaded.status, "COMPLETE")

      # Simulate idle make test / make install / pre-push after make finish.
      idle_res = run_static_checks(
          StaticCheckRunRequest(repo_root=repo, profile="repo", env=env),
          check_executor=stub_exec,
      )
      self.assertTrue(idle_res.ok)
      self.assertFalse(idle_res.cache_hit)
      self.assertFalse(idle_res.receipt_written)
      self.assertFalse(os.path.exists(receipt_path))

      # Next Target 10 intake must succeed without UNCLEAN_INTAKE_STATE.
      intake_fail = run_intake_gate(
          IntakeGateRequest(repo_root=repo, lock_dir=lock_dir)
      )
      self.assertIsNone(intake_fail)

  def test_intake_unlinks_orphaned_static_receipt_when_idle_and_fails_closed_otherwise(self) -> None:
    """GH-877: Idle regular-file 30_static_receipt.json is unlinked safely; symlinks, active tickets, and other cards fail closed with release-intake reflex."""
    from lib.gates.intake_gates import IntakeGateRequest, run_intake_gate
    from lib.guards.static_receipt import DEFAULT_STATIC_RECEIPT_REL

    # Subcase A & B: Idle COMPLETE and absent active_target.json unlink regular-file orphan.
    for label, seed_complete in (("idle_complete", True), ("idle_absent", False)):
      with self.subTest(case=label):
        with tempfile.TemporaryDirectory() as tmp:
          repo = os.path.join(tmp, "repo")
          lock_dir = os.path.join(tmp, "locks")
          os.makedirs(repo)
          os.makedirs(lock_dir)
          _init_git_repo(repo, with_state_dir=True, with_active_ticket=False)
          _write_file(
              os.path.join(repo, ".git", "info", "exclude"),
              ".workflow/state/\n.workflow/archive/\n",
          )
          state_dir = os.path.join(repo, ".workflow", "state")
          if seed_complete:
            _seed_active_ticket(
                state_dir,
                target="T90",
                target_name="finish",
                status="COMPLETE",
                complete=True,
                ticket_id="GH-877",
                branch="main",
            )
          receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
          _write_file(receipt_path, '{"verified": true}\n')

          fail = run_intake_gate(
              IntakeGateRequest(repo_root=repo, lock_dir=lock_dir)
          )
          self.assertIsNone(fail)
          self.assertFalse(os.path.exists(receipt_path))

    # Subcase C: Symlink 30_static_receipt.json on idle workspace fails closed and is NOT unlinked.
    with self.subTest(case="idle_symlink_refused"):
      with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        lock_dir = os.path.join(tmp, "locks")
        os.makedirs(repo)
        os.makedirs(lock_dir)
        _init_git_repo(repo, with_state_dir=True, with_active_ticket=False)
        _write_file(
            os.path.join(repo, ".git", "info", "exclude"),
            ".workflow/state/\n.workflow/archive/\n",
        )
        state_dir = os.path.join(repo, ".workflow", "state")
        _seed_active_ticket(
            state_dir,
            target="T90",
            target_name="finish",
            status="COMPLETE",
            complete=True,
            ticket_id="GH-877",
            branch="main",
        )
        decoy = _write_file(os.path.join(tmp, "decoy.json"), '{"keep": true}\n')
        receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
        os.symlink(decoy, receipt_path)

        fail = run_intake_gate(
            IntakeGateRequest(repo_root=repo, lock_dir=lock_dir)
        )
        self.assertIsNotNone(fail)
        self.assertEqual(fail.code, "UNCLEAN_INTAKE_STATE")
        self.assertIn("30_static_receipt.json", fail.trigger)
        self.assertIn("release-intake", fail.reflex)
        self.assertTrue(os.path.islink(receipt_path))
        self.assertTrue(os.path.isfile(decoy))

    # Subcase D: Active ticket with 30_static_receipt.json fails closed and preserves receipt.
    with self.subTest(case="active_ticket_fails_closed"):
      with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        lock_dir = os.path.join(tmp, "locks")
        os.makedirs(repo)
        os.makedirs(lock_dir)
        _init_git_repo(repo, with_state_dir=True, with_active_ticket=True)
        _write_file(
            os.path.join(repo, ".git", "info", "exclude"),
            ".workflow/state/\n.workflow/archive/\n",
        )
        receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
        _write_file(receipt_path, '{"verified": true}\n')

        fail = run_intake_gate(
            IntakeGateRequest(repo_root=repo, lock_dir=lock_dir)
        )
        self.assertIsNotNone(fail)
        self.assertEqual(fail.code, "UNCLEAN_INTAKE_STATE")
        self.assertIn("30_static_receipt.json", fail.trigger)
        self.assertIn("release-intake", fail.reflex)
        self.assertTrue(os.path.isfile(receipt_path))

    # Subcase E: Idle workspace with orphan receipt AND leftover 20_plan.md unlinks receipt but fails closed on 20_plan.md.
    with self.subTest(case="idle_mixed_leftovers_fails_closed"):
      with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        lock_dir = os.path.join(tmp, "locks")
        os.makedirs(repo)
        os.makedirs(lock_dir)
        _init_git_repo(repo, with_state_dir=True, with_active_ticket=False)
        _write_file(
            os.path.join(repo, ".git", "info", "exclude"),
            ".workflow/state/\n.workflow/archive/\n",
        )
        state_dir = os.path.join(repo, ".workflow", "state")
        _seed_active_ticket(
            state_dir,
            target="T90",
            target_name="finish",
            status="COMPLETE",
            complete=True,
            ticket_id="GH-877",
            branch="main",
        )
        receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
        plan_path = os.path.join(state_dir, "20_plan.md")
        _write_file(receipt_path, '{"verified": true}\n')
        _write_file(plan_path, "# stale plan\n")

        fail = run_intake_gate(
            IntakeGateRequest(repo_root=repo, lock_dir=lock_dir)
        )
        self.assertIsNotNone(fail)
        self.assertEqual(fail.code, "UNCLEAN_INTAKE_STATE")
        self.assertIn("20_plan.md", fail.trigger)
        self.assertNotIn("30_static_receipt.json", fail.trigger)
        self.assertIn("release-intake", fail.reflex)
        self.assertFalse(os.path.exists(receipt_path))
        self.assertTrue(os.path.isfile(plan_path))

    # Subcase F: Broken symlink 30_static_receipt.json on idle workspace fails closed and stays untouched.
    with self.subTest(case="idle_broken_symlink_refused"):
      with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        lock_dir = os.path.join(tmp, "locks")
        os.makedirs(repo)
        os.makedirs(lock_dir)
        _init_git_repo(repo, with_state_dir=True, with_active_ticket=False)
        _write_file(
            os.path.join(repo, ".git", "info", "exclude"),
            ".workflow/state/\n.workflow/archive/\n",
        )
        state_dir = os.path.join(repo, ".workflow", "state")
        _seed_active_ticket(
            state_dir,
            target="T90",
            target_name="finish",
            status="COMPLETE",
            complete=True,
            ticket_id="GH-877",
            branch="main",
        )
        missing_target = os.path.join(tmp, "missing_target.json")
        receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
        os.symlink(missing_target, receipt_path)

        fail = run_intake_gate(
            IntakeGateRequest(repo_root=repo, lock_dir=lock_dir)
        )
        self.assertIsNotNone(fail)
        self.assertEqual(fail.code, "UNCLEAN_INTAKE_STATE")
        self.assertIn("30_static_receipt.json", fail.trigger)
        self.assertIn("release-intake", fail.reflex)
        self.assertTrue(os.path.islink(receipt_path))

    # Subcase G: OSError while unlinking idle orphan fails closed and preserves leftover error.
    with self.subTest(case="idle_unlink_oserror_fails_closed"):
      from unittest import mock

      with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        lock_dir = os.path.join(tmp, "locks")
        os.makedirs(repo)
        os.makedirs(lock_dir)
        _init_git_repo(repo, with_state_dir=True, with_active_ticket=False)
        _write_file(
            os.path.join(repo, ".git", "info", "exclude"),
            ".workflow/state/\n.workflow/archive/\n",
        )
        state_dir = os.path.join(repo, ".workflow", "state")
        _seed_active_ticket(
            state_dir,
            target="T90",
            target_name="finish",
            status="COMPLETE",
            complete=True,
            ticket_id="GH-877",
            branch="main",
        )
        receipt_path = os.path.join(repo, DEFAULT_STATIC_RECEIPT_REL)
        _write_file(receipt_path, '{"verified": true}\n')

        with mock.patch(
            "lib.gates.intake_gates.os.unlink",
            side_effect=PermissionError("denied"),
            autospec=True,
        ):
          fail = run_intake_gate(
              IntakeGateRequest(repo_root=repo, lock_dir=lock_dir)
          )
        self.assertIsNotNone(fail)
        self.assertEqual(fail.code, "UNCLEAN_INTAKE_STATE")
        self.assertIn("30_static_receipt.json", fail.trigger)
        self.assertIn("release-intake", fail.reflex)
        self.assertTrue(os.path.isfile(receipt_path))


if __name__ == "__main__":
  unittest.main()

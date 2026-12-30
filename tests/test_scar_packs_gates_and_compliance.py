#!/usr/bin/env python3
"""Hermetic unit tests for GH-682 Scar Pack gates, critic rubric anchoring, compliance receipts, and Target 90 feedback."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

_MODULE_HOST_LOCK_TMPDIR = None
_MODULE_HOST_LOCK_PATCH = None


def setUpModule() -> None:
  """Isolates WORKFLOW_HOST_LOCK_DIR per test module run (GH-705, SCAR-TEST-0045)."""
  global _MODULE_HOST_LOCK_TMPDIR, _MODULE_HOST_LOCK_PATCH
  _MODULE_HOST_LOCK_TMPDIR = tempfile.TemporaryDirectory(
      prefix="makeflow-packs-host-lock-"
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


def _write_json(path: Path, data: object) -> None:
  """Writes JSON payload with UTF-8 encoding, creating parent directories."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _write_text(path: Path, content: str) -> None:
  """Writes UTF-8 text file, creating parent directories."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(content, encoding="utf-8")


def _init_git_repo(repo_dir: Path) -> None:
  """Initializes a hermetic Git repository with an initial commit on main."""
  env = {
      **os.environ,
      "GIT_CONFIG_GLOBAL": "/dev/null",
      "GIT_CONFIG_NOSYSTEM": "1",
      "GIT_AUTHOR_NAME": "Test Author",
      "GIT_AUTHOR_EMAIL": "test@example.com",
      "GIT_COMMITTER_NAME": "Test Author",
      "GIT_COMMITTER_EMAIL": "test@example.com",
  }
  subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, env=env, check=True, capture_output=True)
  exclude_path = repo_dir / ".git" / "info" / "exclude"
  exclude_path.parent.mkdir(parents=True, exist_ok=True)
  exclude_path.write_text(".workflow/state/\n.workflow/archive/\n", encoding="utf-8")
  _write_text(repo_dir / "README.md", "# Test Repo\n")
  subprocess.run(["git", "add", "README.md"], cwd=repo_dir, env=env, check=True, capture_output=True)
  subprocess.run(["git", "commit", "-m", "chore: init"], cwd=repo_dir, env=env, check=True, capture_output=True)


def _create_pack(
    pack_dir: Path,
    *,
    pack_id: str,
    name: str = "Test Pack",
    kind: str = "compliance",
    version: str = "1.0.0",
    languages: list[str] | None = None,
    gates: list[dict] | None = None,
    critic_rubric_text: str | None = None,
    waiver_policy: dict | None = None,
    watchlist: dict | None = None,
    rules_files: dict[str, str] | None = None,
    scripts: dict[str, str] | None = None,
) -> Path:
  """Creates a valid Scar Pack directory with optional gates, rubric, rules, and scripts."""
  pack_dir.mkdir(parents=True, exist_ok=True)
  manifest: dict = {
      "id": pack_id,
      "name": name,
      "kind": kind,
      "version": version,
      "languages": languages if languages is not None else ["python"],
      "license": "MIT",
  }
  if scripts:
    for rel_script, content in scripts.items():
      _write_text(pack_dir / rel_script, content)
  if gates is not None:
    manifest["gates"] = gates
  if critic_rubric_text is not None:
    _write_text(pack_dir / "critic_rubric.md", critic_rubric_text)
    manifest["criticRubric"] = "critic_rubric.md"
  if waiver_policy is not None:
    manifest["waiverPolicy"] = waiver_policy
  if watchlist is not None:
    manifest["watchlist"] = watchlist
  if rules_files:
    for rel_rule, content in rules_files.items():
      _write_text(pack_dir / "rules" / rel_rule, content)
    manifest["rulesDir"] = "rules"
  _write_json(pack_dir / "pack.json", manifest)
  return pack_dir


class TestCustomPackGates(unittest.TestCase):
  """Verifies custom deterministic pack gate execution, scoping, strict/advisory behavior, and CLI integration (GH-682)."""

  def test_empty_config_fast_noop_runs_zero_gates_and_zero_scans(self) -> None:
    """When zero packs are configured, run_pack_gates short-circuits immediately with is_noop=True."""
    from lib.packs.gates import run_pack_gates

    with tempfile.TemporaryDirectory() as tmp:
      repo = Path(tmp) / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "x = 1\n")

      res = run_pack_gates(
          workspace_dir=str(repo),
          home_dir=str(Path(tmp) / "home"),
          plugin_root=str(Path(tmp) / "plugin"),
      )
      self.assertTrue(res.is_noop)
      self.assertTrue(res.ok)
      self.assertEqual(res.outcomes, ())
      self.assertEqual(res.blocking_failures, ())
      self.assertEqual(res.advisory_findings, ())

  def test_strict_advisory_and_skipped_pack_gates_with_language_and_glob_scoping(
      self,
  ) -> None:
    """Strict failing gates fail closed, advisory failing gates are non-blocking, and skipped/unmatched packs execute zero gates."""
    from lib.packs.gates import run_pack_gates

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "src" / "app.py", "def ok():\n  return 1\n")
      _write_text(repo / "docs" / "notes.md", "# Notes\n")

      marker_skipped = tmp_path / "skipped_ran.txt"
      marker_unmatched_glob = tmp_path / "glob_ran.txt"
      marker_gate_lang = tmp_path / "gate_lang_ran.txt"

      packs_root = repo / ".workflow" / "packs"
      # Strict Python pack with one passing gate and one failing gate, plus a rust-only gate that must skip
      _create_pack(
          packs_root / "strict-py",
          pack_id="strict-py",
          languages=["python"],
          scripts={
              "gates/pass_check.py": (
                  "import os, sys\n"
                  "assert os.environ.get('MAKEFLOW_PACK_ID') == 'strict-py'\n"
                  "assert 'src/app.py' in os.environ.get('MAKEFLOW_PACK_MATCHED_FILES', '')\n"
                  "print('pass-ok')\n"
              ),
              "gates/fail_check.py": (
                  "import sys\n"
                  "sys.stderr.write('forbidden-pattern-found\\n')\n"
                  "sys.exit(3)\n"
              ),
          },
          gates=[
              {
                  "id": "py-pass",
                  "command": [sys.executable, "{script}"],
                  "script": "gates/pass_check.py",
                  "languages": ["python"],
              },
              {
                  "id": "py-fail",
                  "command": [sys.executable, "{script}"],
                  "script": "gates/fail_check.py",
                  "languages": ["python"],
              },
              {
                  "id": "rust-only-gate",
                  "command": [
                      sys.executable,
                      "-c",
                      f"open({str(marker_gate_lang)!r}, 'w').write('ran')",
                  ],
                  "languages": ["rust"],
              },
          ],
      )
      # Advisory Python pack with a failing gate (must NOT block)
      _create_pack(
          packs_root / "advisory-py",
          pack_id="advisory-py",
          languages=["python"],
          gates=[
              {
                  "id": "adv-warn",
                  "command": [sys.executable, "-c", "import sys; sys.stderr.write('advisory-note'); sys.exit(1)"],
              }
          ],
      )
      # Skipped language-mismatched pack (Rust) must execute ZERO gates
      _create_pack(
          packs_root / "rust-pack",
          pack_id="rust-pack",
          languages=["rust"],
          gates=[
              {
                  "id": "never-run-rust",
                  "command": [
                      sys.executable,
                      "-c",
                      f"open({str(marker_skipped)!r}, 'w').write('ran'); import sys; sys.exit(9)",
                  ],
              }
          ],
      )
      # Skipped includePaths-unmatched pack must execute ZERO gates
      _create_pack(
          packs_root / "firmware-py",
          pack_id="firmware-py",
          languages=["python"],
          gates=[
              {
                  "id": "never-run-glob",
                  "command": [
                      sys.executable,
                      "-c",
                      f"open({str(marker_unmatched_glob)!r}, 'w').write('ran'); import sys; sys.exit(9)",
                  ],
              }
          ],
      )

      _write_json(
          repo / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["strict-py", "advisory-py", "rust-pack", "firmware-py"],
                  "enforcement": "advisory",
                  "overrides": {
                      "strict-py": {"enforcement": "strict"},
                      "firmware-py": {
                          "enforcement": "strict",
                          "includePaths": ["firmware/**"],
                      },
                  },
              }
          },
      )

      res = run_pack_gates(
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      )
      self.assertFalse(res.is_noop)
      self.assertFalse(res.ok)
      self.assertFalse(marker_skipped.exists())
      self.assertFalse(marker_unmatched_glob.exists())
      self.assertFalse(marker_gate_lang.exists())

      by_key = {(o.pack_id, o.gate_id): o for o in res.outcomes}
      self.assertEqual(by_key[("strict-py", "py-pass")].status, "PASSED")
      self.assertEqual(by_key[("strict-py", "py-pass")].exit_code, 0)
      self.assertFalse(by_key[("strict-py", "py-pass")].blocking)

      self.assertEqual(by_key[("strict-py", "py-fail")].status, "FAILED")
      self.assertEqual(by_key[("strict-py", "py-fail")].exit_code, 3)
      self.assertTrue(by_key[("strict-py", "py-fail")].blocking)

      self.assertEqual(by_key[("advisory-py", "adv-warn")].status, "ADVISORY")
      self.assertEqual(by_key[("advisory-py", "adv-warn")].exit_code, 1)
      self.assertFalse(by_key[("advisory-py", "adv-warn")].blocking)

      self.assertEqual(len(res.blocking_failures), 1)
      self.assertEqual(len(res.advisory_findings), 1)

  def test_static_check_and_state_makefile_and_workflow_gates_pack_gates(
      self,
  ) -> None:
    """StaticCheckScript, workflow_gates pack-gates, and synthesized state Makefile integrate pack gates."""
    from lib.gates.state_makefile import generate_state_makefile
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.guards.static_check import StaticCheckScript

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "mod.py", "def value():\n  return 42\n")

      mk_text = generate_state_makefile(str(repo))
      self.assertIn("pack-gates:", mk_text)
      self.assertIn("test-static:\n", mk_text)
      self.assertIn("run-test-static --profile state", mk_text)

      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "strict-fail",
          pack_id="strict-fail",
          languages=["python"],
          gates=[
              {
                  "id": "fail-gate",
                  "command": [sys.executable, "-c", "import sys; sys.stderr.write('strict-fail-boom'); sys.exit(2)"],
              }
          ],
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["strict-fail"],
                  "enforcement": "strict",
              }
          },
      )

      # StaticCheckScript fails closed on strict pack gate failure
      out_s, err_s = io.StringIO(), io.StringIO()
      rc_static = StaticCheckScript().execute(
          args=["--repo-root", str(repo)],
          stdout=out_s,
          stderr=err_s,
      )
      self.assertNotEqual(rc_static, 0)
      self.assertIn("strict-fail", err_s.getvalue())

      # WorkflowGatesScript pack-gates emits Vector 4 Reflex (exit 2)
      out_g, err_g = io.StringIO(), io.StringIO()
      rc_gate = WorkflowGatesScript().execute(
          args=["--repo-root", str(repo), "pack-gates"],
          stdout=out_g,
          stderr=err_g,
      )
      self.assertEqual(rc_gate, 2)
      self.assertIn("PACK_GATE_FAILED", err_g.getvalue())

      # Switch to advisory -> both static_check and pack-gates pass with non-blocking notice
      _write_json(
          repo / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["strict-fail"],
                  "enforcement": "advisory",
              }
          },
      )
      out_s2, err_s2 = io.StringIO(), io.StringIO()
      rc_static2 = StaticCheckScript().execute(
          args=["--repo-root", str(repo)],
          stdout=out_s2,
          stderr=err_s2,
      )
      self.assertEqual(rc_static2, 0)
      self.assertIn("advisory", (out_s2.getvalue() + err_s2.getvalue()).lower())

      out_g2, err_g2 = io.StringIO(), io.StringIO()
      rc_gate2 = WorkflowGatesScript().execute(
          args=["--repo-root", str(repo), "pack-gates"],
          stdout=out_g2,
          stderr=err_g2,
      )
      self.assertEqual(rc_gate2, 0)


class TestTarget40CriticRubricAnchoring(unittest.TestCase):
  """Verifies active-only verbatim Target 40 critic_rubric.md anchoring (SCAR-PROC-0105, GH-682)."""

  def test_active_only_critic_rubric_resolution_and_empty_noop(self) -> None:
    """Only active matching packs contribute critic_rubric.md paths; skipped and disabled packs are excluded."""
    from lib.packs.mounting import (
        resolve_active_pack_critic_rubrics,
        resolve_pack_critic_rubric_path,
    )

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "service.py", "def run():\n  return True\n")

      # Fast no-op with zero packs configured
      self.assertEqual(
          resolve_active_pack_critic_rubrics(
              workspace_dir=str(repo),
              home_dir=str(tmp_path / "home"),
              plugin_root=str(tmp_path / "plugin"),
          ),
          (),
      )

      packs_root = repo / ".workflow" / "packs"
      active_pack_dir = _create_pack(
          packs_root / "active-py",
          pack_id="active-py",
          languages=["python"],
          critic_rubric_text="# Active Python Critic Rubric\nCheck invariants.\n",
      )
      skipped_lang_dir = _create_pack(
          packs_root / "rust-skipped",
          pack_id="rust-skipped",
          languages=["rust"],
          critic_rubric_text="# Rust Critic Rubric\nNever inject for Python diffs.\n",
      )
      disabled_dir = _create_pack(
          packs_root / "disabled-py",
          pack_id="disabled-py",
          languages=["python"],
          critic_rubric_text="# Disabled Rubric\nNever inject.\n",
      )
      # Conventional critic_rubric.md without explicit manifest field
      conv_dir = _create_pack(
          packs_root / "conv-py",
          pack_id="conv-py",
          languages=["python"],
      )
      _write_text(conv_dir / "critic_rubric.md", "# Conventional Rubric\n")

      _write_json(
          repo / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["active-py", "conv-py", "rust-skipped", "disabled-py"],
                  "disabled": ["disabled-py"],
              }
          },
      )

      rubrics = resolve_active_pack_critic_rubrics(
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      )
      expected_active = str((active_pack_dir / "critic_rubric.md").resolve())
      expected_conv = str((conv_dir / "critic_rubric.md").resolve())
      excluded_rust = str((skipped_lang_dir / "critic_rubric.md").resolve())
      excluded_disabled = str((disabled_dir / "critic_rubric.md").resolve())

      self.assertEqual(rubrics, (expected_active, expected_conv))
      self.assertNotIn(excluded_rust, rubrics)
      self.assertNotIn(excluded_disabled, rubrics)
      self.assertTrue(callable(resolve_pack_critic_rubric_path))

  def test_reference_manuals_state_machine_and_mcp_anchor_active_rubrics_at_t40(
      self,
  ) -> None:
    """ManualBreadcrumbs, state_machine T40, and MCP T40 anchor active pack rubrics verbatim and omit when empty."""
    from lib.gates.state_machine import _resolve_state_breadcrumbs
    from lib.reference_manuals import resolve_target_breadcrumbs
    import mcp.server as mcp_server

    # Empty pack_critic_rubrics produces zero schema churn
    empty_bc = resolve_target_breadcrumbs("T40", critic_mode="subagent")
    self.assertEqual(empty_bc.pack_critic_rubrics, ())
    self.assertNotIn("packCriticRubrics", empty_bc.to_dict())
    self.assertNotIn("Active pack critic rubrics", empty_bc.format_inline())

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "worker.py", "def handle():\n  return 1\n")

      packs_root = repo / ".workflow" / "packs"
      active_dir = _create_pack(
          packs_root / "soc2-py",
          pack_id="soc2-py",
          languages=["python"],
          critic_rubric_text="# SOC2 Python Rubric\nVerify audit logs.\n",
      )
      skipped_dir = _create_pack(
          packs_root / "misra-c",
          pack_id="misra-c",
          languages=["c"],
          critic_rubric_text="# MISRA C Rubric\nDo not inject.\n",
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {"packs": {"enabled": ["soc2-py", "misra-c"]}},
      )

      expected_rubric = str((active_dir / "critic_rubric.md").resolve())
      excluded_rubric = str((skipped_dir / "critic_rubric.md").resolve())

      state_dir = str(repo / ".workflow" / "state")
      os.makedirs(state_dir, exist_ok=True)
      bc_sm = _resolve_state_breadcrumbs(
          "T40", state_dir=state_dir, workspace_dir=str(repo)
      )
      self.assertIn("04_six_pillars_adversarial_review.md", bc_sm.phase_manual)
      self.assertEqual(bc_sm.pack_critic_rubrics, (expected_rubric,))
      self.assertNotIn(excluded_rubric, bc_sm.pack_critic_rubrics)
      self.assertIn(expected_rubric, bc_sm.format_inline())
      self.assertTrue(
          any(expected_rubric in ln for ln in bc_sm.format_markdown_lines())
      )
      self.assertEqual(bc_sm.to_dict().get("packCriticRubrics"), [expected_rubric])

      # T30 must NOT inject T40 critic rubrics
      bc_t30 = _resolve_state_breadcrumbs(
          "T30", state_dir=state_dir, workspace_dir=str(repo)
      )
      self.assertEqual(bc_t30.pack_critic_rubrics, ())
      self.assertNotIn("packCriticRubrics", bc_t30.to_dict())

      # MCP breadcrumb helper anchors active pack rubrics at T40
      bc_mcp = mcp_server._resolve_mcp_breadcrumbs(
          "T40", ws=str(repo), state_dir=state_dir
      )
      self.assertEqual(bc_mcp.pack_critic_rubrics, (expected_rubric,))


class TestComplianceReceiptsCoverageAndWaivers(unittest.TestCase):
  """Verifies per-language coverage disclosure, waiverPolicy enforcement, and sealed 30_regression_receipt.json (GH-682)."""

  def test_waiver_policy_validation_rejects_violations_and_allows_valid_waivers(
      self,
  ) -> None:
    """validate_pack_waivers fails closed on policy violations and accepts compliant human-approved waivers."""
    from lib.packs.compliance import PackWaiverRecord, validate_pack_waivers
    from lib.packs.discovery import load_ticket_packs
    from lib.packs.scoping import resolve_active_packs

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "x = 1\n")

      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "strict-waivable",
          pack_id="strict-waivable",
          languages=["python"],
          waiver_policy={
              "allowed": True,
              "requireRationale": True,
              "requireApprover": True,
              "maxDurationDays": 30,
              "nonWaivableRules": ["no-eval"],
          },
      )
      _create_pack(
          packs_root / "no-waivers",
          pack_id="no-waivers",
          languages=["python"],
          waiver_policy={"allowed": False},
      )

      state_dir = repo / ".workflow" / "state"
      _write_json(
          state_dir / "ticket_packs.json",
          {
              "enabled": ["strict-waivable", "no-waivers"],
              "overrides": {"strict-waivable": {"enforcement": "strict"}},
              "waivers": [
                  {
                      "packId": "strict-waivable",
                      "ruleId": "custom-gate-1",
                      "rationale": "Legacy vendor adapter requires exemption for 14 days.",
                      "approver": "Mark Hedges (Security Lead)",
                      "approvedAt": "2026-12-20",
                      "expiresAt": "2027-01-05",
                  }
              ],
          },
      )

      ticket_spec = load_ticket_packs(state_dir)
      self.assertEqual(len(ticket_spec.waivers), 1)

      activation = resolve_active_packs(
          workspace_dir=str(repo),
          state_dir=str(state_dir),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      )

      valid_ok, valid_records, valid_errs = validate_pack_waivers(
          ticket_spec.waivers,
          activation.active_packs,
          today_iso="2026-12-25",
      )
      self.assertTrue(valid_ok, valid_errs)
      self.assertEqual(len(valid_records), 1)
      self.assertEqual(valid_records[0].rule_id, "custom-gate-1")

      # Disallowed pack policy -> fail closed
      bad_disallowed = (
          PackWaiverRecord(
              pack_id="no-waivers",
              rule_id="any-rule",
              rationale="Trying to bypass.",
              approver="Alice",
          ),
      )
      ok1, _, errs1 = validate_pack_waivers(
          bad_disallowed, activation.active_packs, today_iso="2026-12-25"
      )
      self.assertFalse(ok1)
      self.assertTrue(any("not allowed" in e.lower() for e in errs1))

      # nonWaivableRules -> fail closed
      bad_non_waivable = (
          PackWaiverRecord(
              pack_id="strict-waivable",
              rule_id="no-eval",
              rationale="Need eval.",
              approver="Alice",
          ),
      )
      ok2, _, errs2 = validate_pack_waivers(
          bad_non_waivable, activation.active_packs, today_iso="2026-12-25"
      )
      self.assertFalse(ok2)
      self.assertTrue(any("non-waivable" in e.lower() for e in errs2))

      # Missing approver & rationale -> fail closed
      bad_missing = (
          PackWaiverRecord(
              pack_id="strict-waivable",
              rule_id="custom-gate-1",
              rationale="",
              approver="",
          ),
      )
      ok3, _, errs3 = validate_pack_waivers(
          bad_missing, activation.active_packs, today_iso="2026-12-25"
      )
      self.assertFalse(ok3)
      self.assertTrue(any("rationale" in e.lower() for e in errs3))
      self.assertTrue(any("approver" in e.lower() for e in errs3))

      # Exceeds maxDurationDays -> fail closed
      bad_duration = (
          PackWaiverRecord(
              pack_id="strict-waivable",
              rule_id="custom-gate-1",
              rationale="Long exemption.",
              approver="Alice",
              approved_at="2026-12-01",
              expires_at="2027-03-01",
          ),
      )
      ok4, _, errs4 = validate_pack_waivers(
          bad_duration, activation.active_packs, today_iso="2026-12-25"
      )
      self.assertFalse(ok4)
      self.assertTrue(any("maxdurationdays" in e.lower() or "exceeds" in e.lower() for e in errs4))

      # Expired waiver -> fail closed
      bad_expired = (
          PackWaiverRecord(
              pack_id="strict-waivable",
              rule_id="custom-gate-1",
              rationale="Expired exemption.",
              approver="Alice",
              approved_at="2026-11-01",
              expires_at="2026-11-15",
          ),
      )
      ok5, _, errs5 = validate_pack_waivers(
          bad_expired, activation.active_packs, today_iso="2026-12-25"
      )
      self.assertFalse(ok5)
      self.assertTrue(any("expired" in e.lower() for e in errs5))

  def test_verify_regression_seals_pack_compliance_detects_tampering_and_preserves_empty_noop(
      self,
  ) -> None:
    """verify-regression preserves identical empty-config receipts and seals packCompliance when packs are active."""
    from lib.guards.regression_gate import (
        run_verify_regression,
        verify_regression_receipt,
    )

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "def ok():\n  return 1\n")

      # 1. Empty-config fast no-op path: zero packCompliance key
      ok_empty, rec_empty = run_verify_regression(
          str(repo),
          explicit_cmd=f"{sys.executable} -c 'print(\"ok\")'",
      )
      self.assertTrue(ok_empty, rec_empty)
      self.assertNotIn("packCompliance", rec_empty)
      ok_chk_empty, _ = verify_regression_receipt(str(repo))
      self.assertTrue(ok_chk_empty)

      # 2. Configure active pack (with failing strict gate, no Semgrep rules, plus critic rubric) + skipped pack
      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "sec-py",
          pack_id="sec-py",
          version="2.1.0",
          languages=["python"],
          critic_rubric_text="# Sec Rubric\nAudit carefully.\n",
          waiver_policy={
              "allowed": True,
              "requireRationale": True,
              "requireApprover": True,
              "nonWaivableRules": ["hard-block"],
          },
          gates=[
              {
                  "id": "ast-check",
                  "command": [sys.executable, "-c", "import sys; sys.stderr.write('needs-waiver'); sys.exit(4)"],
              }
          ],
      )
      _create_pack(
          packs_root / "rust-only",
          pack_id="rust-only",
          version="1.0.0",
          languages=["rust"],
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["sec-py", "rust-only"],
                  "enforcement": "strict",
              }
          },
      )

      # Without waiver, strict gate fails closed inside verify-regression
      ok_fail, fail_payload = run_verify_regression(
          str(repo),
          explicit_cmd=f"{sys.executable} -c 'print(\"ok\")'",
      )
      self.assertFalse(ok_fail)
      self.assertEqual(fail_payload["code"], "PACK_GATE_FAILED")

      # Add compliant human-approved waiver in ticket_packs.json -> succeeds and seals compliance
      state_dir = repo / ".workflow" / "state"
      _write_json(
          state_dir / "ticket_packs.json",
          {
              "waivers": [
                  {
                      "packId": "sec-py",
                      "ruleId": "ast-check",
                      "rationale": "Approved temporary exemption for migration.",
                      "approver": "Jane Doe (Staff Eng)",
                  }
              ]
          },
      )

      ok_active, rec_active = run_verify_regression(
          str(repo),
          explicit_cmd=f"{sys.executable} -c 'print(\"ok\")'",
      )
      self.assertTrue(ok_active, rec_active)
      self.assertIn("packCompliance", rec_active)
      pc = rec_active["packCompliance"]
      self.assertEqual(len(pc["activePacks"]), 1)
      ap = pc["activePacks"][0]
      self.assertEqual(ap["id"], "sec-py")
      self.assertEqual(ap["version"], "2.1.0")
      self.assertEqual(ap["enforcement"], "strict")
      self.assertEqual(len(ap["manifestSha256"]), 64)
      self.assertEqual(ap["gates"][0]["id"], "ast-check")
      self.assertEqual(ap["gates"][0]["status"], "WAIVED")
      self.assertEqual(ap["gates"][0]["exitCode"], 4)

      # Skipped pack with explicit skip reason
      self.assertEqual(len(pc["skippedPacks"]), 1)
      self.assertEqual(pc["skippedPacks"][0]["id"], "rust-only")
      self.assertEqual(pc["skippedPacks"][0]["reasonCode"], "language_mismatch")

      # Per-language coverage explicitly discloses absence of Semgrep AST
      self.assertEqual(len(pc["languageCoverage"]), 1)
      cov = pc["languageCoverage"][0]
      self.assertEqual(cov["language"], "python")
      self.assertFalse(cov["hasSemgrepAst"])
      self.assertTrue(cov["hasGates"])
      self.assertTrue(cov["hasCriticRubric"])
      self.assertIn("Semgrep AST", cov["disclosure"])

      # Waivers recorded
      self.assertEqual(len(pc["waivers"]), 1)
      self.assertEqual(pc["waivers"][0]["approver"], "Jane Doe (Staff Eng)")

      # Verification passes untampered
      ok_verify, _ = verify_regression_receipt(str(repo))
      self.assertTrue(ok_verify)

      # Tampering with packCompliance invalidates the cryptographic seal
      receipt_path = state_dir / "30_regression_receipt.json"
      tampered = json.loads(receipt_path.read_text(encoding="utf-8"))
      tampered["packCompliance"]["waivers"][0]["approver"] = "Forged"
      _write_json(receipt_path, tampered)
      ok_tamper, tamper_payload = verify_regression_receipt(str(repo))
      self.assertFalse(ok_tamper)
      self.assertEqual(tamper_payload["code"], "REGRESSION_RECEIPT_TAMPERED")


class TestCriticReviewAndApprovalsCompliance(unittest.TestCase):
  """Verifies 40_critic_review.md Pack Compliance Audit rendering and approvals.json persistence (GH-682)."""

  def _base_critic_payload(self) -> dict:
    """Returns a valid baseline Target 40 critic review JSON payload."""
    return {
        "round": 1,
        "verdict": "APPROVED",
        "pillars": {
            "intent": "All ticket requirements are met without scope creep.",
            "verification": "Hermetic unit tests exercise every boundary cleanly.",
            "architecture": "Changes follow existing leaf and composition layers.",
            "blast_radius": "Sibling callers keep backward-compatible schemas.",
            "reviewer_defense": "Documentation and docstrings stay synchronized.",
            "immune_defenses": "All active scars and error paths are verified.",
        },
        "blockers": [],
        "non_blocking_observations": [],
    }

  def test_critic_review_markdown_and_promotion_preserve_empty_noop_and_render_pack_compliance(
      self,
  ) -> None:
    """40_critic_review.md omits compliance section when empty and renders full Pack Compliance Audit when active."""
    from lib.gates.review_promotion import (
        promote_review_round,
        validate_critic_review_text,
    )
    from lib.report_renderers import render_critic_review_markdown
    from lib.state_reports import StateReportStore, validate_critic_review_payload

    base = self._base_critic_payload()
    md_empty = render_critic_review_markdown(base)
    self.assertNotIn("## Pack Compliance Audit", md_empty)
    self.assertTrue(validate_critic_review_text(md_empty).valid)

    # Reject non-dict packCompliance
    bad_payload = {**base, "packCompliance": "invalid"}
    self.assertFalse(validate_critic_review_payload(bad_payload).valid)

    sample_compliance = {
        "activePacks": [
            {
                "id": "soc2-py",
                "version": "1.2.0",
                "enforcement": "strict",
                "manifestSha256": "a" * 64,
                "semgrep": {
                    "status": "SKIPPED_MISSING_SEMGREP",
                    "rulesCount": 2,
                    "semgrepAvailable": False,
                    "blockingFindings": 0,
                    "advisoryFindings": 0,
                },
                "gates": [
                    {
                        "id": "audit-log-gate",
                        "status": "PASSED",
                        "exitCode": 0,
                        "blocking": False,
                    }
                ],
            }
        ],
        "skippedPacks": [
            {
                "id": "misra-c",
                "reasonCode": "language_mismatch",
                "reason": "Pack 'misra-c' skipped because ticket scope languages [python] do not match pack languages [c].",
            }
        ],
        "languageCoverage": [
            {
                "language": "python",
                "hasSemgrepAst": False,
                "hasGates": True,
                "hasScars": True,
                "hasCriticRubric": True,
                "levels": ["gates", "scars + critic_rubric"],
                "disclosure": "No Semgrep AST rules ran for python (active layers: gates, scars + critic_rubric). Zero Semgrep findings does not imply full AST coverage.",
            }
        ],
        "waivers": [
            {
                "packId": "soc2-py",
                "ruleId": "legacy-rule",
                "rationale": "Tracked under migration ticket.",
                "approver": "Security Lead",
            }
        ],
    }

    with tempfile.TemporaryDirectory() as tmp:
      repo = Path(tmp) / "repo"
      state_dir = repo / ".workflow" / "state"
      state_dir.mkdir(parents=True)
      # Seed 30_regression_receipt.json with packCompliance -> submit auto-attaches it
      _write_json(
          state_dir / "30_regression_receipt.json",
          {"packCompliance": sample_compliance},
      )

      store = StateReportStore(str(state_dir))
      sub_res = store.submit("critic_review", base)
      self.assertTrue(sub_res.ok, sub_res.errors)

      promo = promote_review_round(str(repo), 1)
      self.assertTrue(promo.promoted, promo.validation.errors)

      promoted_md = (state_dir / "40_critic_review.md").read_text(encoding="utf-8")
      self.assertIn("## Pack Compliance Audit", promoted_md)
      self.assertIn("soc2-py", promoted_md)
      self.assertIn("1.2.0", promoted_md)
      self.assertIn("a" * 64, promoted_md)
      self.assertIn("audit-log-gate", promoted_md)
      self.assertIn("misra-c", promoted_md)
      self.assertIn("language_mismatch", promoted_md)
      self.assertIn("Zero Semgrep findings does not imply full AST coverage", promoted_md)
      self.assertIn("Security Lead", promoted_md)
      self.assertTrue(validate_critic_review_text(promoted_md).valid)

  def test_approvals_json_zero_churn_on_empty_and_records_pack_compliance_when_active(
      self,
  ) -> None:
    """ApprovalState omits packCompliance when None and persists it via _sync_transition_approvals when active."""
    from lib.approval_state import ApprovalState, ApprovalStateStore
    from lib.gates.state_machine import _sync_transition_approvals

    # Empty-config schema parity: exact 3 keys only
    empty_state = ApprovalState()
    self.assertEqual(set(empty_state.to_dict().keys()), {"autopilot", "plan", "review"})
    self.assertNotIn("packCompliance", empty_state.summary_dict())

    sample_compliance = {
        "activePacks": [{"id": "soc2-py", "version": "1.2.0", "enforcement": "strict", "manifestSha256": "b" * 64}],
        "skippedPacks": [{"id": "rust-pack", "reasonCode": "language_mismatch", "reason": "Skipped."}],
        "languageCoverage": [{"language": "python", "hasSemgrepAst": False, "levels": ["gates"]}],
        "waivers": [{"packId": "soc2-py", "ruleId": "r1", "rationale": "Approved.", "approver": "Lead"}],
    }

    with tempfile.TemporaryDirectory() as tmp:
      repo = Path(tmp) / "repo"
      state_dir = repo / ".workflow" / "state"
      state_dir.mkdir(parents=True)
      _write_text(state_dir / "approved_tree.txt", "c" * 40 + "\n")
      _write_json(state_dir / "40_critic_review.json", {"round": 1})
      _write_json(
          state_dir / "30_regression_receipt.json",
          {"packCompliance": sample_compliance},
      )

      _sync_transition_approvals("T45", "T50", str(state_dir), str(repo))

      raw = json.loads((state_dir / "approvals.json").read_text(encoding="utf-8"))
      self.assertIn("packCompliance", raw)
      self.assertEqual(raw["packCompliance"]["activePacks"][0]["id"], "soc2-py")
      self.assertEqual(raw["packCompliance"]["waivers"][0]["approver"], "Lead")

      loaded = ApprovalStateStore(str(state_dir)).load()
      self.assertIsNotNone(loaded.pack_compliance)
      self.assertEqual(loaded.summary_dict()["packCompliance"]["activePacks"][0]["id"], "soc2-py")


class TestTarget15GuidanceAndTarget90PackFeedback(unittest.TestCase):
  """Verifies Target 15 installed-pack activation hints, Target 90 pack-feedback hook, and finish cleanup (GH-682)."""

  def test_target15_suggests_installed_pack_named_in_ticket_and_skips_configured(
      self,
  ) -> None:
    """suggest_installed_packs_for_text and T10->T15 surface opt-in guidance for matching unconfigured packs."""
    from lib.gates.state_machine import advance_workflow_target
    from lib.packs.compliance import (
        format_target15_pack_activation_guidance,
        suggest_installed_packs_for_text,
    )

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "hipaa-audit",
          pack_id="hipaa-audit",
          name="HIPAA Audit Pack",
          languages=["python"],
      )

      found = suggest_installed_packs_for_text(
          "Implement HIPAA Audit Pack logging for patient exports",
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      )
      self.assertEqual(len(found), 1)
      self.assertEqual(found[0].manifest.id, "hipaa-audit")

      # Already configured pack is not suggested again
      skipped = suggest_installed_packs_for_text(
          "Implement HIPAA Audit Pack logging",
          configured_pack_ids=("hipaa-audit",),
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      )
      self.assertEqual(skipped, ())

      guidance = format_target15_pack_activation_guidance(found)
      self.assertIn("ticket_packs.json", guidance)
      self.assertIn(".workflow/config.json", guidance)
      self.assertIn("20_plan.md", guidance)

      # End-to-end T10 -> T15 transition surfaces the hint when 10_ticket.json mentions the pack
      state_dir = repo / ".workflow" / "state"
      state_dir.mkdir(parents=True)
      _write_json(
          state_dir / "10_ticket.json",
          {
              "ticket_id": "GH-901",
              "title": "Add hipaa-audit checks for patient API",
              "branch": "feat/901-hipaa",
          },
      )
      ok, msg = advance_workflow_target(
          "T10",
          "T15",
          workspace_dir=str(repo),
          state_dir=str(state_dir),
      )
      self.assertTrue(ok, msg)
      self.assertIn("hipaa-audit", msg)
      self.assertIn("ticket_packs.json", msg)

  def test_target90_audit_pack_feedback_cli_closeout_and_finish_cleanup(
      self,
  ) -> None:
    """Target 90 audit, scar_miner.py pack-feedback, closeout receipt, and finish cleanup work with zero empty-config churn."""
    from lib.active_state import INTERNAL_STATE_JSON_FILES
    from lib.gates.state_machine import _finalize_completed_ticket
    from lib.scars.closeout import (
        audit_target90_state,
        seal_scar_mining_receipt,
    )
    from lib.scars.miner import ScarMinerScript

    self.assertIn("ticket_packs.json", INTERNAL_STATE_JSON_FILES)
    self.assertIn("90_pack_feedback.json", INTERNAL_STATE_JSON_FILES)

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      state_dir = repo / ".workflow" / "state"
      state_dir.mkdir(parents=True)
      _write_json(
          state_dir / "10_ticket.json",
          {"ticket_id": "GH-902", "title": "Test ticket", "branch": "feat/902-test"},
      )

      # 1. Empty-config fast no-op: audit and closeout omit packFeedback fields
      empty_audit = audit_target90_state(
          str(state_dir),
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      ).to_dict()
      self.assertNotIn("mountedPacks", empty_audit)
      self.assertNotIn("packFeedbackGuidance", empty_audit)

      empty_receipt = seal_scar_mining_receipt(
          str(state_dir),
          disposition="no_scars",
          reason="Clean session with zero issues.",
      ).to_dict()
      self.assertNotIn("packFeedback", empty_receipt)

      # 2. Active mounted pack -> audit surfaces feedback guidance and CLI flags stale item
      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "blender-mcp",
          pack_id="blender-mcp",
          name="Blender MCP Pack",
          kind="application_mcp",
          version="1.4.0",
          languages=["python"],
          watchlist={
              "upstream_repos": [{"repo": "example/blender-mcp", "last_reviewed_tag": "v1.4.0"}],
              "review_cadence_days": 30,
          },
      )
      _write_json(
          state_dir / "30_regression_receipt.json",
          {
              "packCompliance": {
                  "activePacks": [
                      {
                          "id": "blender-mcp",
                          "version": "1.4.0",
                          "enforcement": "advisory",
                          "manifestSha256": "d" * 64,
                      }
                  ],
                  "skippedPacks": [],
                  "languageCoverage": [],
                  "waivers": [],
              }
          },
      )
      _write_json(state_dir / "ticket_packs.json", {"enabled": ["blender-mcp"]})

      active_audit = audit_target90_state(
          str(state_dir),
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      ).to_dict()
      self.assertIn("mountedPacks", active_audit)
      self.assertEqual(active_audit["mountedPacks"][0]["id"], "blender-mcp")
      self.assertIn("pack-feedback", active_audit.get("packFeedbackGuidance", ""))

      out_buf, err_buf = io.StringIO(), io.StringIO()
      rc_fb = ScarMinerScript().execute(
          args=[
              "pack-feedback",
              "--workspace",
              str(repo),
              "--state-dir",
              str(state_dir),
              "--home",
              str(tmp_path / "home"),
              "--pack",
              "blender-mcp",
              "--item-id",
              "SCAR-BLENDER-0012",
              "--item-kind",
              "scar",
              "--status",
              "contradicted",
              "--summary",
              "Blender 4.3 renamed the export_mesh argument to export_meshes.",
              "--observed-behavior",
              "Calling export_mesh raised TypeError on Blender 4.3.1.",
              "--tool-version",
              "4.3.1",
              "--output-mode",
              "ticket-draft",
          ],
          stdout=out_buf,
          stderr=err_buf,
      )
      self.assertEqual(rc_fb, 0, err_buf.getvalue())
      fb_json = json.loads(out_buf.getvalue())
      self.assertEqual(fb_json["record"]["packId"], "blender-mcp")
      self.assertEqual(fb_json["record"]["status"], "contradicted")
      self.assertEqual(fb_json["record"]["upstreamRepos"], ["example/blender-mcp"])
      self.assertIn("[PACK-REFRESH][blender-mcp]", fb_json["draft"])
      self.assertTrue((state_dir / "90_pack_feedback.json").is_file())

      # Closeout receipt carries forward packFeedback
      active_receipt = seal_scar_mining_receipt(
          str(state_dir),
          disposition="no_scars",
          reason="Clean session with pack feedback recorded.",
      ).to_dict()
      self.assertIn("packFeedback", active_receipt)
      self.assertEqual(len(active_receipt["packFeedback"]), 1)
      self.assertEqual(active_receipt["packFeedback"][0]["itemId"], "SCAR-BLENDER-0012")

      # Target 90 finish cleanup removes both ticket_packs.json and 90_pack_feedback.json
      _finalize_completed_ticket(str(state_dir), str(repo), "T80")
      self.assertFalse((state_dir / "ticket_packs.json").exists())
      self.assertFalse((state_dir / "90_pack_feedback.json").exists())

  def test_gate_timeout_shell_command_and_invalid_waiver_in_regression_and_feedback_errors(
      self,
  ) -> None:
    """Verifies gate timeout cleanup, shell-string commands, invalid waiver rejection, and pack-feedback validation."""
    from lib.guards.regression_gate import run_verify_regression
    from lib.packs.gates import run_pack_gates
    from lib.scars.miner import ScarMinerScript

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "x = 1\n")

      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "edge-pack",
          pack_id="edge-pack",
          languages=["python"],
          waiver_policy={"allowed": False},
          scripts={
              "gates/echo_ok.py": "import os; assert os.environ.get('MAKEFLOW_PACK_GATE_ID') == 'shell-ok'\n",
          },
          gates=[
              {
                  "id": "shell-ok",
                  "command": f"{sys.executable} {{script}}",
                  "script": "gates/echo_ok.py",
              },
              {
                  "id": "slow-timeout",
                  "command": [sys.executable, "-c", "import time; time.sleep(5)"],
                  "timeoutSeconds": 0.2,
              },
          ],
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {"packs": {"enabled": ["edge-pack"], "enforcement": "strict"}},
      )

      gate_res = run_pack_gates(
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      )
      by_id = {o.gate_id: o for o in gate_res.outcomes}
      self.assertEqual(by_id["shell-ok"].status, "PASSED")
      self.assertEqual(by_id["slow-timeout"].status, "FAILED")
      self.assertTrue(by_id["slow-timeout"].timed_out)
      self.assertEqual(by_id["slow-timeout"].exit_code, 124)
      self.assertTrue(by_id["slow-timeout"].blocking)

      # Policy-violating waiver fails verify-regression with PACK_WAIVER_INVALID
      state_dir = repo / ".workflow" / "state"
      _write_json(
          state_dir / "ticket_packs.json",
          {
              "waivers": [
                  {
                      "packId": "edge-pack",
                      "ruleId": "slow-timeout",
                      "rationale": "Try waiving non-waivable pack.",
                      "approver": "Alice",
                  }
              ]
          },
      )
      ok_reg, reg_payload = run_verify_regression(
          str(repo),
          explicit_cmd=f"{sys.executable} -c 'print(1)'",
      )
      self.assertFalse(ok_reg)
      self.assertEqual(reg_payload["code"], "PACK_WAIVER_INVALID")

      # pack-feedback rejects blank summary cleanly with exit 2
      out_err, err_err = io.StringIO(), io.StringIO()
      rc_bad = ScarMinerScript().execute(
          args=[
              "pack-feedback",
              "--state-dir",
              str(state_dir),
              "--pack",
              "edge-pack",
              "--item-id",
              "SCAR-1",
              "--summary",
              "   ",
          ],
          stdout=out_err,
          stderr=err_err,
      )
      self.assertEqual(rc_bad, 2)
      self.assertIn("summary", err_err.getvalue().lower())


class TestRound1RemediationBlockersAndNbos(unittest.TestCase):
  """Failing reproduction tests for Round 1 BLOCKER-1..4 and NBO-2..5 (GH-682)."""

  def _make_stub_semgrep(self, bin_dir: Path, script_body: str) -> Path:
    """Creates an executable hermetic stub semgrep binary inside bin_dir."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "semgrep"
    stub.write_text(f"#!{sys.executable}\n{script_body}", encoding="utf-8")
    stub.chmod(0o755)
    return stub

  def test_blocker1_multilanguage_pack_semgrep_ast_coverage_and_planned_mode(
      self,
  ) -> None:
    """BLOCKER-1: hasSemgrepAst is True only for languages with actual executed rules, never uncovered languages or PLANNED mode."""
    from lib.packs.compliance import evaluate_pack_compliance

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "x = 1\n")
      _write_text(repo / "lib.rs", "fn main() {}\n")

      stub_dir = tmp_path / "bin"
      self._make_stub_semgrep(
          stub_dir,
          "import json, sys\nprint(json.dumps({'results': [], 'errors': []}))\n",
      )
      env = {**os.environ, "PATH": f"{stub_dir}:{os.environ.get('PATH', '')}"}

      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "poly-pack",
          pack_id="poly-pack",
          languages=["python", "rust"],
          rules_files={
              "python/no_eval.yaml": (
                  "rules:\n"
                  "  - id: no-eval\n"
                  "    languages: [python]\n"
                  "    severity: ERROR\n"
                  "    message: Do not use eval.\n"
                  "    pattern: eval(...)\n"
              ),
          },
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {"packs": {"enabled": ["poly-pack"], "enforcement": "strict"}},
      )

      # 1. Executed scan: Python has AST coverage, Rust does NOT
      eval_exec = evaluate_pack_compliance(
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          env=env,
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(eval_exec.ok, eval_exec.errors)
      cov_by_lang = {
          c["language"]: c for c in eval_exec.payload["languageCoverage"]
      }
      self.assertTrue(cov_by_lang["python"]["hasSemgrepAst"])
      self.assertFalse(cov_by_lang["rust"]["hasSemgrepAst"])
      self.assertIn("No Semgrep AST rules ran for rust", cov_by_lang["rust"]["disclosure"])

      # 2. Planned mode (run_gates=False): Semgrep did not execute -> hasSemgrepAst must be False
      eval_plan = evaluate_pack_compliance(
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          env=env,
          run_gates=False,
      )
      self.assertTrue(eval_plan.ok, eval_plan.errors)
      plan_cov = {
          c["language"]: c for c in eval_plan.payload["languageCoverage"]
      }
      self.assertFalse(plan_cov["python"]["hasSemgrepAst"])
      self.assertFalse(plan_cov["rust"]["hasSemgrepAst"])

  def test_blocker2_canonical_rule_id_blocks_nonwaivable_bypass_and_waives_in_semgrep_check(
      self,
  ) -> None:
    """BLOCKER-2: Dotted check_id cannot bypass nonWaivableRules, and canonical YAML waivers apply in both compliance and semgrep-check."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.packs.compliance import (
        PackWaiverRecord,
        evaluate_pack_compliance,
        validate_pack_waivers,
    )
    from lib.packs.scoping import resolve_active_packs

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "eval('1+1')\n")

      stub_dir = tmp_path / "bin"
      stub_bin = self._make_stub_semgrep(
          stub_dir,
          (
              "import json\n"
              "print(json.dumps({'results': [{'check_id': 'tmp.rules.python.custom-rule', "
              "'path': 'app.py', 'start': {'line': 1}, 'extra': {'severity': 'ERROR', "
              "'message': 'Found custom-rule violation.'}}], 'errors': []}))\n"
          ),
      )
      env = {**os.environ, "PATH": f"{stub_dir}:{os.environ.get('PATH', '')}"}

      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "strict-sem",
          pack_id="strict-sem",
          languages=["python"],
          waiver_policy={
              "allowed": True,
              "requireRationale": True,
              "requireApprover": True,
              "nonWaivableRules": ["no-eval"],
          },
          rules_files={
              "python/custom_rule.yaml": (
                  "rules:\n"
                  "  - id: custom-rule\n"
                  "    languages: [python]\n"
                  "    severity: ERROR\n"
                  "    message: Found custom-rule violation.\n"
                  "    pattern: eval(...)\n"
              ),
          },
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {"packs": {"enabled": ["strict-sem"], "enforcement": "strict"}},
      )

      # 1. Dotted check_id bypass of nonWaivableRules must be REJECTED
      activation = resolve_active_packs(
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      )
      bypass_waiver = (
          PackWaiverRecord(
              pack_id="strict-sem",
              rule_id="path.to.rules.python.no-eval",
              rationale="Attempt dotted bypass.",
              approver="Alice",
          ),
      )
      ok_bypass, _, errs_bypass = validate_pack_waivers(
          bypass_waiver, activation.active_packs
      )
      self.assertFalse(ok_bypass)
      self.assertTrue(any("non-waivable" in e.lower() for e in errs_bypass))

      # 2. Honest canonical YAML rule ID waiver in ticket_packs.json waives dotted check_id in BOTH compliance and semgrep-check
      state_dir = repo / ".workflow" / "state"
      _write_json(
          state_dir / "ticket_packs.json",
          {
              "waivers": [
                  {
                      "packId": "strict-sem",
                      "ruleId": "custom-rule",
                      "rationale": "Approved waiver for legacy parser.",
                      "approver": "Security Lead",
                  }
              ]
          },
      )

      eval_waived = evaluate_pack_compliance(
          workspace_dir=str(repo),
          state_dir=str(state_dir),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          env=env,
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(eval_waived.ok, eval_waived.errors)
      ap = eval_waived.payload["activePacks"][0]
      self.assertEqual(ap["semgrep"]["status"], "PASSED")
      self.assertEqual(ap["semgrep"]["blockingFindings"], 0)
      self.assertEqual(ap["semgrep"]["waivedFindings"], 1)

      scan_res = run_semgrep_scan(
          targets=[str(repo / "app.py")],
          repo_root=str(repo),
          rules_dir="",
          semgrep_path=str(stub_bin),
          env=env,
          include_default_tiers=False,
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          include_packs=True,
          ticket_files=("app.py",),
          state_dir=str(state_dir),
          use_host_pool=False,
      )
      self.assertEqual(scan_res.status, "PASSED", scan_res.findings)
      self.assertEqual(scan_res.findings, ())

  def test_blocker3_passing_gate_does_not_hide_compliance_semgrep_errors(
      self,
  ) -> None:
    """BLOCKER-3: dispatch_pack_gates_gate and StaticCheckScript emit pack_eval.errors even when a gate passed."""
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.guards.static_check import StaticCheckScript

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "eval('boom')\n")

      stub_dir = tmp_path / "bin"
      self._make_stub_semgrep(
          stub_dir,
          (
              "import json\n"
              "print(json.dumps({'results': [{'check_id': 'rules.python.no-eval', "
              "'path': 'app.py', 'start': {'line': 1}, 'extra': {'severity': 'ERROR', "
              "'message': 'Forbidden eval call detected.'}}], 'errors': []}))\n"
          ),
      )

      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "mixed-strict",
          pack_id="mixed-strict",
          languages=["python"],
          gates=[{"id": "ok-gate", "command": [sys.executable, "-c", "print('ok')"]}],
          rules_files={
              "python/no_eval.yaml": (
                  "rules:\n"
                  "  - id: no-eval\n"
                  "    languages: [python]\n"
                  "    severity: ERROR\n"
                  "    message: Forbidden eval call detected.\n"
                  "    pattern: eval(...)\n"
              ),
          },
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {"packs": {"enabled": ["mixed-strict"], "enforcement": "strict"}},
      )

      old_path = os.environ.get("PATH", "")
      os.environ["PATH"] = f"{stub_dir}:{old_path}"
      try:
        out_g, err_g = io.StringIO(), io.StringIO()
        rc_g = WorkflowGatesScript().execute(
            args=["--repo-root", str(repo), "pack-gates"],
            stdout=out_g,
            stderr=err_g,
        )
        self.assertEqual(rc_g, 2)
        self.assertIn("Forbidden eval call detected", err_g.getvalue())

        out_s, err_s = io.StringIO(), io.StringIO()
        rc_s = StaticCheckScript().execute(
            args=["--repo-root", str(repo)],
            stdout=out_s,
            stderr=err_s,
        )
        self.assertNotEqual(rc_s, 0)
        self.assertIn("Forbidden eval call detected", err_s.getvalue())
      finally:
        os.environ["PATH"] = old_path

  def test_blocker4_advisory_semgrep_error_isolated_and_host_pool_default_true(
      self,
  ) -> None:
    """BLOCKER-4: Advisory pack Semgrep error never fails strict packs, and production defaults use_host_pool=True."""
    import inspect
    from lib.packs.compliance import evaluate_pack_compliance

    sig = inspect.signature(evaluate_pack_compliance)
    self.assertIn("use_host_pool", sig.parameters)
    self.assertIs(sig.parameters["use_host_pool"].default, True)

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "x = 1\n")

      stub_dir = tmp_path / "bin"
      self._make_stub_semgrep(
          stub_dir,
          (
              "import json, sys\n"
              "if any('advisory-broken' in a for a in sys.argv):\n"
              "  sys.stderr.write('advisory engine crash\\n')\n"
              "  sys.exit(2)\n"
              "print(json.dumps({'results': [], 'errors': []}))\n"
          ),
      )
      env = {**os.environ, "PATH": f"{stub_dir}:{os.environ.get('PATH', '')}"}

      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "strict-clean",
          pack_id="strict-clean",
          languages=["python"],
          rules_files={
              "python/ok.yaml": (
                  "rules:\n"
                  "  - id: ok-rule\n"
                  "    languages: [python]\n"
                  "    severity: ERROR\n"
                  "    message: ok\n"
                  "    pattern: never_matches(...)\n"
              ),
          },
      )
      _create_pack(
          packs_root / "advisory-broken",
          pack_id="advisory-broken",
          languages=["python"],
          rules_files={
              "python/bad.yaml": (
                  "rules:\n"
                  "  - id: bad-rule\n"
                  "    languages: [python]\n"
                  "    severity: ERROR\n"
                  "    message: bad\n"
                  "    pattern: never_matches(...)\n"
              ),
          },
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["strict-clean", "advisory-broken"],
                  "enforcement": "advisory",
                  "overrides": {"strict-clean": {"enforcement": "strict"}},
              }
          },
      )

      eval_res = evaluate_pack_compliance(
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          env=env,
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(eval_res.ok, eval_res.errors)
      by_id = {ap["id"]: ap for ap in eval_res.payload["activePacks"]}
      self.assertEqual(by_id["strict-clean"]["semgrep"]["status"], "PASSED")
      self.assertEqual(by_id["advisory-broken"]["semgrep"]["status"], "ERROR")
      self.assertTrue(by_id["strict-clean"]["languageCoverage"][0]["hasSemgrepAst"])
      self.assertFalse(by_id["advisory-broken"]["languageCoverage"][0]["hasSemgrepAst"])

  def test_nbo4_and_nbo5_utc_date_ordering_and_deep_copied_waivers(
      self,
  ) -> None:
    """NBO-4 and NBO-5: UTC offset conversion, unconditional expiresAt < approvedAt rejection, and waiver deep copy."""
    from datetime import date
    from lib.packs.compliance import (
        PackWaiverRecord,
        _parse_iso_date,
        validate_pack_waivers,
    )
    from lib.packs.discovery import _parse_waiver_list
    from lib.packs.scoping import resolve_active_packs

    # Offset-aware timestamp crossing midnight converts to UTC date
    self.assertEqual(_parse_iso_date("2026-12-25T23:30:00-05:00"), date(2026, 12, 26))

    # Nested dict inside waiver list is deep-copied
    src = [{"packId": "p1", "ruleId": "r1", "meta": {"tags": ["a"]}}]
    parsed = _parse_waiver_list(src, source_label="ticket_packs.json")
    src[0]["meta"]["tags"].append("mutated")
    self.assertEqual(parsed[0]["meta"]["tags"], ["a"])

    # expiresAt < approvedAt fails even without maxDurationDays
    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "x = 1\n")
      _create_pack(
          repo / ".workflow" / "packs" / "no-max-days",
          pack_id="no-max-days",
          languages=["python"],
          waiver_policy={"allowed": True, "requireRationale": True, "requireApprover": True},
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {"packs": {"enabled": ["no-max-days"]}},
      )
      activation = resolve_active_packs(
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      )
      bad_order = (
          PackWaiverRecord(
              pack_id="no-max-days",
              rule_id="r1",
              rationale="Order test.",
              approver="Lead",
              approved_at="2026-12-25",
              expires_at="2026-12-20",
          ),
      )
      ok, _, errs = validate_pack_waivers(
          bad_order, activation.active_packs, today_iso="2026-12-15"
      )
      self.assertFalse(ok)
      self.assertTrue(any("precedes" in e.lower() for e in errs))

  def test_nbo1_release_intake_clears_ticket_packs_and_pack_feedback(
      self,
  ) -> None:
    """NBO-1: release-intake unlinks or archives ticket_packs.json and 90_pack_feedback.json."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.intake_gates import ReleaseIntakeRequest, run_release_intake_gate

    for action in ("unlink", "archive"):
      with self.subTest(completed_card_action=action):
        with tempfile.TemporaryDirectory() as tmp:
          tmp_path = Path(tmp)
          repo = tmp_path / "repo"
          repo.mkdir()
          _init_git_repo(repo)
          state_dir = repo / ".workflow" / "state"
          state_dir.mkdir(parents=True)
          _write_json(
              repo / ".workflow" / "config.json",
              {"state": {"completedCardAction": action}},
          )
          ActiveStateStore(str(state_dir)).save(
              ActiveTargetState(
                  target="T30",
                  target_name="implementation-diff",
                  ticket_id="GH-950",
                  branch="feat/950-abort",
              )
          )
          _write_json(
              state_dir / "ticket_packs.json",
              {"enabled": ["hipaa-audit"], "waivers": []},
          )
          _write_json(
              state_dir / "90_pack_feedback.json",
              {"version": 1, "entries": [{"packId": "hipaa-audit", "summary": "Stale rule."}]},
          )
          _write_text(
              state_dir / "30_advisory_pack_report.md",
              "# 30_advisory_pack_report: Advisory Scar Pack Warnings and Crashes\n",
          )

          rc = run_release_intake_gate(
              ReleaseIntakeRequest(
                  repo_root=str(repo),
                  ticket="GH-950",
                  lock_dir=str(tmp_path / "locks"),
              )
          )
          self.assertEqual(rc, 0)
          self.assertFalse((state_dir / "ticket_packs.json").exists())
          self.assertFalse((state_dir / "90_pack_feedback.json").exists())
          self.assertFalse((state_dir / "30_advisory_pack_report.md").exists())

          archive_dir = repo / ".workflow" / "archive" / "GH-950"
          if action == "archive":
            self.assertTrue((archive_dir / "ticket_packs.json").is_file())
            self.assertTrue((archive_dir / "90_pack_feedback.json").is_file())
            self.assertTrue((archive_dir / "30_advisory_pack_report.md").is_file())
          else:
            self.assertFalse((archive_dir / "ticket_packs.json").exists())
            self.assertFalse((archive_dir / "90_pack_feedback.json").exists())
            self.assertFalse((archive_dir / "30_advisory_pack_report.md").exists())

  def test_nbo2_direct_semgrep_scan_isolates_advisory_engine_errors(
      self,
  ) -> None:
    """NBO-2: Direct run_semgrep_scan isolates advisory pack crashes without aborting strict packs."""
    from lib.guards.semgrep_guard import SemgrepCheckScript, run_semgrep_scan

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "danger_call()\n")

      stub_dir = tmp_path / "bin"
      stub_bin = self._make_stub_semgrep(
          stub_dir,
          (
              "import json, sys\n"
              "if any('advisory-broken' in a for a in sys.argv):\n"
              "  sys.stderr.write('advisory engine crash\\n')\n"
              "  sys.exit(2)\n"
              "if any('strict-broken' in a for a in sys.argv):\n"
              "  sys.stderr.write('strict engine crash\\n')\n"
              "  sys.exit(2)\n"
              "if any('strict-violation' in a for a in sys.argv):\n"
              "  print(json.dumps({'results': [{'check_id': 'strict-fail-rule', 'path': 'app.py', 'start': {'line': 1}, 'extra': {'severity': 'ERROR', 'message': 'Strict violation.', 'metadata': {'scar_id': 'SCAR-STRICT-1'}}}], 'errors': []}))\n"
              "  sys.exit(0)\n"
              "print(json.dumps({'results': [], 'errors': []}))\n"
          ),
      )
      env = {**os.environ, "PATH": f"{stub_dir}:{os.environ.get('PATH', '')}"}

      packs_root = repo / ".workflow" / "packs"
      for pid in ("advisory-broken", "strict-clean", "strict-violation", "strict-broken"):
        _create_pack(
            packs_root / pid,
            pack_id=pid,
            languages=["python"],
            rules_files={
                "python/rule.yaml": (
                    "rules:\n"
                    f"  - id: {pid}-rule\n"
                    "    languages: [python]\n"
                    "    severity: ERROR\n"
                    "    message: pack rule\n"
                    "    pattern: danger_call(...)\n"
                ),
            },
        )

      # Sub-case A: Advisory crash + clean strict pack -> PASSED with non-blocking advisory error
      cfg_clean = {
          "packs": {
              "enabled": ["advisory-broken", "strict-clean"],
              "enforcement": "advisory",
              "overrides": {"strict-clean": {"enforcement": "strict"}},
          }
      }
      res_clean = run_semgrep_scan(
          targets=["app.py"],
          repo_root=str(repo),
          rules_dir="",
          semgrep_path=str(stub_bin),
          env=env,
          include_default_tiers=False,
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          config=cfg_clean,
          include_packs=True,
          ticket_files=["app.py"],
          use_host_pool=False,
      )
      self.assertEqual(res_clean.status, "PASSED", res_clean)
      self.assertEqual(res_clean.findings, ())
      self.assertTrue(
          any("advisory-broken" in e and "advisory engine crash" in e for e in res_clean.errors),
          res_clean.errors,
      )

      # Verify CLI exits 0 on advisory engine crash with clean strict pack and prints advisory note
      _write_json(repo / ".workflow" / "config.json", cfg_clean)
      cli_out = io.StringIO()
      cli_err = io.StringIO()
      old_path = os.environ.get("PATH", "")
      old_home = os.environ.get("HOME", "")
      os.environ["PATH"] = f"{stub_dir}:{old_path}"
      os.environ["HOME"] = str(tmp_path / "home")
      try:
        rc_cli = SemgrepCheckScript().execute(
            args=[
                "--repo-root",
                str(repo),
                "--rules-dir",
                str(tmp_path / "empty-rules"),
                "--strict",
                "app.py",
            ],
            stdout=cli_out,
            stderr=cli_err,
        )
      finally:
        os.environ["PATH"] = old_path
        os.environ["HOME"] = old_home
      self.assertEqual(rc_cli, 0, cli_err.getvalue())
      self.assertIn("advisory-broken", cli_err.getvalue())

      # Sub-case B: Advisory crash precedes strict pack with violation -> strict violation still fires
      cfg_viol = {
          "packs": {
              "enabled": ["advisory-broken", "strict-violation"],
              "enforcement": "advisory",
              "overrides": {"strict-violation": {"enforcement": "strict"}},
          }
      }
      res_viol = run_semgrep_scan(
          targets=["app.py"],
          repo_root=str(repo),
          rules_dir="",
          semgrep_path=str(stub_bin),
          env=env,
          include_default_tiers=False,
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          config=cfg_viol,
          include_packs=True,
          ticket_files=["app.py"],
          use_host_pool=False,
      )
      self.assertEqual(res_viol.status, "VIOLATIONS", res_viol)
      self.assertEqual(len(res_viol.findings), 1)
      self.assertEqual(res_viol.findings[0].pack_id, "strict-violation")
      self.assertTrue(
          any("advisory-broken" in e for e in res_viol.errors),
          res_viol.errors,
      )

      # Sub-case C: Strict pack crash still fails closed with ERROR
      cfg_strict_err = {
          "packs": {
              "enabled": ["strict-broken"],
              "enforcement": "strict",
          }
      }
      res_strict_err = run_semgrep_scan(
          targets=["app.py"],
          repo_root=str(repo),
          rules_dir="",
          semgrep_path=str(stub_bin),
          env=env,
          include_default_tiers=False,
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          config=cfg_strict_err,
          include_packs=True,
          ticket_files=["app.py"],
          use_host_pool=False,
      )
      self.assertEqual(res_strict_err.status, "ERROR", res_strict_err)
      self.assertTrue(
          any("strict engine crash" in e for e in res_strict_err.errors),
          res_strict_err.errors,
      )

  def test_design_b_advisory_pack_report_sealed_tamper_checked_and_surfaced(
      self,
  ) -> None:
    """Design B: Advisory crashes/gate failures generate sealed 30_advisory_pack_report.md, tamper-check, and surface in review and chat."""
    from lib.gates.workflow_gates import generate_state_makefile
    from lib.guards.regression_gate import (
        DEFAULT_ADVISORY_PACK_REPORT_REL,
        format_regression_success_summary,
        run_verify_regression,
        verify_regression_receipt,
    )
    from lib.report_renderers import render_critic_review_markdown
    from lib.review_chat_template import render_review_gate_template

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "app.py", "x = 1\n")

      state_dir = repo / ".workflow" / "state"
      state_dir.mkdir(parents=True)
      _write_text(state_dir / "Makefile", generate_state_makefile(str(repo)))

      stub_dir = tmp_path / "bin"
      self._make_stub_semgrep(
          stub_dir,
          (
              "import json, sys\n"
              "if any('advisory-noisy/rules' in a for a in sys.argv):\n"
              "  sys.stderr.write('advisory parser segfault\\n')\n"
              "  sys.exit(2)\n"
              "print(json.dumps({'results': [], 'errors': []}))\n"
          ),
      )

      packs_root = repo / ".workflow" / "packs"
      _create_pack(
          packs_root / "strict-clean",
          pack_id="strict-clean",
          languages=["python"],
          rules_files={
              "python/ok.yaml": (
                  "rules:\n"
                  "  - id: ok-rule\n"
                  "    languages: [python]\n"
                  "    severity: ERROR\n"
                  "    message: ok\n"
                  "    pattern: never_matches(...)\n"
              ),
          },
      )
      _create_pack(
          packs_root / "advisory-noisy",
          pack_id="advisory-noisy",
          languages=["python"],
          rules_files={
              "python/bad.yaml": (
                  "rules:\n"
                  "  - id: bad-rule\n"
                  "    languages: [python]\n"
                  "    severity: ERROR\n"
                  "    message: bad\n"
                  "    pattern: never_matches(...)\n"
              ),
          },
          gates=[
              {
                  "id": "adv-style-gate",
                  "command": "python3 {pack_dir}/gates/fail_adv.py",
                  "languages": ["python"],
              }
          ],
          scripts={
              "gates/fail_adv.py": (
                  "import sys\n"
                  "sys.stderr.write('advisory style check failed on app.py\\n')\n"
                  "sys.exit(1)\n"
              ),
          },
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["strict-clean", "advisory-noisy"],
                  "enforcement": "advisory",
                  "overrides": {"strict-clean": {"enforcement": "strict"}},
              }
          },
      )

      old_path = os.environ.get("PATH", "")
      old_home = os.environ.get("HOME", "")
      os.environ["PATH"] = f"{stub_dir}:{old_path}"
      os.environ["HOME"] = str(tmp_path / "home")
      try:
        ok, receipt = run_verify_regression(
            str(repo),
            explicit_cmd="python3 -c 'print(\"ok\")'",
        )
      finally:
        os.environ["PATH"] = old_path
        os.environ["HOME"] = old_home

      self.assertTrue(ok, receipt)
      self.assertIn("packCompliance", receipt)
      diags = receipt["packCompliance"].get("advisoryDiagnostics")
      self.assertIsInstance(diags, list)
      kinds = {d["kind"] for d in diags}
      self.assertIn("semgrep_error", kinds)
      self.assertIn("gate_failure", kinds)

      self.assertEqual(receipt.get("advisoryReportPath"), DEFAULT_ADVISORY_PACK_REPORT_REL)
      self.assertTrue(receipt.get("advisoryReportSha256"))
      report_file = repo / DEFAULT_ADVISORY_PACK_REPORT_REL
      self.assertTrue(report_file.is_file())
      report_md = report_file.read_text(encoding="utf-8")
      self.assertIn("advisory-noisy", report_md)
      self.assertIn("advisory parser segfault", report_md)
      self.assertIn("adv-style-gate", report_md)
      self.assertIn("advisory style check failed on app.py", report_md)

      # verify-regression stdout summary highlights the sealed report
      summary_line = format_regression_success_summary(receipt)
      self.assertIn("30_advisory_pack_report.md", summary_line)

      # check-regression passes against intact report
      ver_ok, ver_payload = verify_regression_receipt(
          str(repo), require_approved_tree_match=False
      )
      self.assertTrue(ver_ok, ver_payload)

      # Tampering with 30_advisory_pack_report.md fails closed
      report_file.write_text(report_md + "\ntampered\n", encoding="utf-8")
      tamper_ok, tamper_payload = verify_regression_receipt(
          str(repo), require_approved_tree_match=False
      )
      self.assertFalse(tamper_ok)
      self.assertEqual(tamper_payload.get("code"), "REGRESSION_RECEIPT_TAMPERED")

      # Missing 30_advisory_pack_report.md fails closed
      report_file.unlink()
      miss_ok, miss_payload = verify_regression_receipt(
          str(repo), require_approved_tree_match=False
      )
      self.assertFalse(miss_ok)
      self.assertEqual(miss_payload.get("code"), "REGRESSION_RECEIPT_TAMPERED")

      # Critic review Markdown and Target 42/45 chat templates surface advisory diagnostics
      review_payload = {
          "round": 1,
          "verdict": "APPROVED",
          "pillars": {
              "intent": "Intent reviewed thoroughly across requirements.",
              "verification": "Verification reviewed thoroughly with hermetic tests.",
              "architecture": "Architecture reviewed thoroughly with clean boundaries.",
              "blast_radius": "Blast radius reviewed thoroughly across callers.",
              "reviewer_defense": "Reviewer defense reviewed thoroughly for maintainers.",
              "immune_defenses": "Immune defenses reviewed thoroughly against scars.",
          },
          "blockers": [],
          "non_blocking_observations": [],
          "packCompliance": receipt["packCompliance"],
      }
      critic_md = render_critic_review_markdown(review_payload)
      self.assertIn("### Advisory Pack Warnings and Crashes", critic_md)
      self.assertIn("advisory parser segfault", critic_md)
      self.assertIn("adv-style-gate", critic_md)

      t45_tpl = render_review_gate_template("T45", "list", review_data=review_payload)
      self.assertIn("### Advisory Pack Warnings and Crashes", t45_tpl)
      self.assertIn("30_advisory_pack_report.md", t45_tpl)
      self.assertIn("advisory_pack_report.md", t45_tpl)
      self.assertIn("advisory-noisy", t45_tpl)

      t42_tpl = render_review_gate_template(
          "T42",
          "list",
          review_data={**review_payload, "verdict": "REJECTED", "blockers": [{"id": "BLOCKER-1"}]},
      )
      self.assertIn("### Advisory Pack Warnings and Crashes", t42_tpl)
      self.assertIn("30_advisory_pack_report.md", t42_tpl)

      # Clean run (strict-clean only) removes stale 30_advisory_pack_report.md and omits keys
      _write_text(report_file, "stale advisory report\n")
      _write_json(
          repo / ".workflow" / "config.json",
          {"packs": {"enabled": ["strict-clean"], "enforcement": "strict"}},
      )
      os.environ["PATH"] = f"{stub_dir}:{old_path}"
      os.environ["HOME"] = str(tmp_path / "home")
      try:
        clean_ok, clean_receipt = run_verify_regression(
            str(repo),
            explicit_cmd="python3 -c 'print(\"ok\")'",
        )
      finally:
        os.environ["PATH"] = old_path
        os.environ["HOME"] = old_home
      self.assertTrue(clean_ok, clean_receipt)
      self.assertFalse(report_file.exists())
      self.assertNotIn("advisoryReportPath", clean_receipt)
      self.assertNotIn("advisoryReportSha256", clean_receipt)
      self.assertNotIn("advisoryDiagnostics", clean_receipt["packCompliance"])
      self.assertEqual(
          format_regression_success_summary(clean_receipt),
          "Regression verified.",
      )
      clean_tpl = render_review_gate_template(
          "T45",
          "list",
          review_data={**review_payload, "packCompliance": clean_receipt["packCompliance"]},
      )
      self.assertNotIn("### Advisory Pack Warnings and Crashes", clean_tpl)

  def test_round3_nbo1_pack_feedback_falls_back_to_approvals_json(
      self,
  ) -> None:
    """Round 3 NBO-1: record_pack_feedback enriches version/digest from approvals.json after 30_regression_receipt.json is removed."""
    from lib.packs.compliance import record_pack_feedback

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      state_dir = repo / ".workflow" / "state"
      state_dir.mkdir(parents=True)
      # Simulate post-Target-80 state: 30_regression_receipt.json removed, approvals.json remains
      _write_json(
          state_dir / "approvals.json",
          {
              "packCompliance": {
                  "activePacks": [
                      {
                          "id": "explicit-path-pack",
                          "version": "2.3.4",
                          "manifestSha256": "d" * 64,
                      }
                  ]
              }
          },
      )

      rec, out_path = record_pack_feedback(
          pack_id="explicit-path-pack",
          item_id="SCAR-EXP-0001",
          item_kind="scar",
          status="stale",
          summary="Upstream tool removed deprecated flag.",
          state_dir=str(state_dir),
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
      )
      self.assertTrue(os.path.isfile(out_path))
      self.assertEqual(rec.pack_version, "2.3.4")
      self.assertEqual(rec.manifest_sha256, "d" * 64)


class TestPackGateEnvSanitizer(unittest.TestCase):
  """Verifies dedicated default-deny pack gate env sanitizer and passthrough allowlist (GH-703)."""

  def test_sanitize_pack_gate_env_strips_secrets_and_make_vars_preserving_toolchain(
      self,
  ) -> None:
    """Default sanitization keeps only minimal toolchain keys and strips secrets without mutating source."""
    import lib.packs as packs_pkg
    from lib.packs.gates import (
        DEFAULT_PACK_GATE_ENV_ALLOWLIST,
        sanitize_pack_gate_env,
    )

    self.assertIs(
        packs_pkg.DEFAULT_PACK_GATE_ENV_ALLOWLIST,
        DEFAULT_PACK_GATE_ENV_ALLOWLIST,
    )
    self.assertIs(packs_pkg.sanitize_pack_gate_env, sanitize_pack_gate_env)

    base_env = {
        "PATH": "/usr/local/bin:/usr/bin",
        "HOME": "/home/dev",
        "USER": "dev",
        "LANG": "en_US.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TMPDIR": "/var/tmp/custom",
        "VIRTUAL_ENV": "/home/dev/.venv",
        "PYTHONUTF8": "1",
        "SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt",
        "XDG_CACHE_HOME": "/home/dev/.cache",
        "AWS_ACCESS_KEY_ID": "AKIA_FAKE_KEY",
        "AWS_SECRET_ACCESS_KEY": "super-secret-aws",
        "GITHUB_TOKEN": "ghp_fake_token",
        "OPENAI_API_KEY": "sk-fake-openai",
        "DATABASE_URL": "postgres://user:pass@prod.db/app",
        "CUSTOM_SECRET": "do-not-leak",
        "MAKEFLAGS": "-j4 --warn-undefined-variables",
        "MFLAGS": "-j4",
        "MAKELEVEL": "2",
        "MAKEOVERRIDES": "FOO=bar",
        "GNUMAKEFLAGS": "--no-print-directory",
        "TICKET": "GH-703",
        "APPROVED": "1",
    }
    snapshot = dict(base_env)

    cleaned = sanitize_pack_gate_env(base_env)

    self.assertEqual(base_env, snapshot)
    self.assertEqual(
        cleaned,
        {
            "PATH": "/usr/local/bin:/usr/bin",
            "HOME": "/home/dev",
            "USER": "dev",
            "LANG": "en_US.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TMPDIR": "/var/tmp/custom",
            "VIRTUAL_ENV": "/home/dev/.venv",
            "PYTHONUTF8": "1",
            "SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt",
            "XDG_CACHE_HOME": "/home/dev/.cache",
        },
    )
    for absent_key in ("COMSPEC", "SYSTEMROOT", "TEMP", "TMP"):
      self.assertNotIn(absent_key, cleaned)

  def test_sanitize_pack_gate_env_passthrough_allowlist_and_invalid_name_rejection(
      self,
  ) -> None:
    """Explicit operator passthrough forwards exact valid names while rejecting wildcards, bad names, and Make vars."""
    from lib.config import sanitize_make_subprocess_env
    from lib.guards.semgrep_guard import _build_semgrep_env
    from lib.packs.gates import sanitize_pack_gate_env

    base_env = {
        "PATH": "/usr/bin",
        "CLANG_TIDY_CONFIG": "/etc/clang-tidy.yaml",
        "CARGO_HOME": "/home/dev/.cargo",
        "AWS_SECRET_ACCESS_KEY": "top-secret",
        "MAKEFLAGS": "-j2",
        "TICKET": "GH-703",
        "UNLISTED_TOKEN": "hidden",
    }

    cleaned = sanitize_pack_gate_env(
        base_env,
        passthrough_allowlist=[
            " CLANG_TIDY_CONFIG ",
            "CARGO_HOME",
            "MISSING_VAR",
            "*",
            "AWS_*",
            "BAD=NAME",
            "BAD NAME",
            "1INVALID",
            "NUL\x00NAME",
            "",
            "MAKEFLAGS",
            "TICKET",
        ],
    )

    self.assertEqual(
        cleaned,
        {
            "PATH": "/usr/bin",
            "CLANG_TIDY_CONFIG": "/etc/clang-tidy.yaml",
            "CARGO_HOME": "/home/dev/.cargo",
        },
    )
    self.assertNotIn("AWS_SECRET_ACCESS_KEY", cleaned)
    self.assertNotIn("MAKEFLAGS", cleaned)
    self.assertNotIn("TICKET", cleaned)
    self.assertNotIn("UNLISTED_TOKEN", cleaned)

    # Verify sanitize_make_subprocess_env and _build_semgrep_env contracts remain unchanged.
    make_env = sanitize_make_subprocess_env(base_env)
    self.assertEqual(make_env["AWS_SECRET_ACCESS_KEY"], "top-secret")
    self.assertNotIn("MAKEFLAGS", make_env)
    self.assertNotIn("TICKET", make_env)

    semgrep_env = _build_semgrep_env(base_env)
    self.assertEqual(semgrep_env["PATH"], "/usr/bin")
    self.assertNotIn("AWS_SECRET_ACCESS_KEY", semgrep_env)
    self.assertEqual(semgrep_env["SEMGREP_SEND_METRICS"], "off")

  def test_run_pack_gates_subprocess_strips_secrets_and_isolates_per_pack_passthrough(
      self,
  ) -> None:
    """Custom pack gate subprocesses strip ambient secrets and enforce global, env, per-pack, and ticket passthrough isolation."""
    from lib.packs.gates import run_pack_gates

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "src" / "app.py", "def run():\n  return 1\n")

      dump_a = tmp_path / "env_a.json"
      dump_b = tmp_path / "env_b.json"
      packs_root = repo / ".workflow" / "packs"
      state_dir = repo / ".workflow" / "state"
      state_dir.mkdir(parents=True, exist_ok=True)

      _create_pack(
          packs_root / "pack-a",
          pack_id="pack-a",
          languages=["python"],
          scripts={
              "gates/dump_env.py": (
                  "import json, os, sys\n"
                  "out_path = sys.argv[1]\n"
                  "with open(out_path, 'w', encoding='utf-8') as fh:\n"
                  "  json.dump(dict(os.environ), fh)\n"
              ),
          },
          gates=[
              {
                  "id": "dump-a",
                  "command": [sys.executable, "{script}", str(dump_a)],
                  "script": "gates/dump_env.py",
              }
          ],
      )
      _create_pack(
          packs_root / "pack-b",
          pack_id="pack-b",
          languages=["python"],
          scripts={
              "gates/dump_env.py": (
                  "import json, os, sys\n"
                  "out_path = sys.argv[1]\n"
                  "with open(out_path, 'w', encoding='utf-8') as fh:\n"
                  "  json.dump(dict(os.environ), fh)\n"
              ),
          },
          gates=[
              {
                  "id": "dump-b",
                  "command": [sys.executable, "{script}", str(dump_b)],
                  "script": "gates/dump_env.py",
              }
          ],
      )

      _write_json(
          repo / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["pack-a", "pack-b"],
                  "enforcement": "strict",
                  "gateEnvAllowlist": [
                      "GLOBAL_OPT",
                      "MAKEFLOW_PACK_ID",
                      "MAKEFLAGS",
                      "*",
                  ],
                  "overrides": {
                      "pack-a": {
                          "gateEnvAllowlist": ["PACK_A_OPT"],
                      }
                  },
              }
          },
      )
      _write_json(
          state_dir / "ticket_packs.json",
          {
              "overrides": {
                  "pack-b": {
                      "gateEnvAllowlist": ["TICKET_B_OPT"],
                  }
              }
          },
      )

      ambient_env = {
          "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
          "HOME": str(tmp_path / "home"),
          "AWS_SECRET_ACCESS_KEY": "super-secret-aws-key",
          "GITHUB_TOKEN": "ghp_super_secret_token",
          "OPENAI_API_KEY": "sk-super-secret-openai",
          "DATABASE_URL": "postgres://prod:pw@db.example/live",
          "MAKEFLAGS": "-j4",
          "TICKET": "GH-703",
          "MAKEFLOW_PACK_ID": "spoofed-pack",
          "GLOBAL_OPT": "shared-global-value",
          "ENV_VAR_OPT": "shared-env-value",
          "PACK_A_OPT": "only-for-a",
          "TICKET_B_OPT": "only-for-b",
          "MAKEFILE_WORKFLOW_PACKS_GATE_ENV_ALLOWLIST": "ENV_VAR_OPT",
      }

      res = run_pack_gates(
          ticket_files=["src/app.py"],
          state_dir=str(state_dir),
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          env=ambient_env,
      )
      self.assertTrue(res.ok, res.to_dict())
      self.assertTrue(dump_a.is_file())
      self.assertTrue(dump_b.is_file())

      env_a = json.loads(dump_a.read_text(encoding="utf-8"))
      env_b = json.loads(dump_b.read_text(encoding="utf-8"))

      for child_env, expected_id in ((env_a, "pack-a"), (env_b, "pack-b")):
        for secret_key in (
            "AWS_SECRET_ACCESS_KEY",
            "GITHUB_TOKEN",
            "OPENAI_API_KEY",
            "DATABASE_URL",
            "MAKEFLAGS",
            "TICKET",
            "MAKEFILE_WORKFLOW_PACKS_GATE_ENV_ALLOWLIST",
        ):
          self.assertNotIn(secret_key, child_env)
        self.assertEqual(child_env.get("GLOBAL_OPT"), "shared-global-value")
        self.assertEqual(child_env.get("ENV_VAR_OPT"), "shared-env-value")
        self.assertEqual(child_env.get("MAKEFLOW_PACK_ID"), expected_id)
        self.assertEqual(child_env.get("PYTHONDONTWRITEBYTECODE"), "1")
        self.assertIn("PATH", child_env)

      self.assertEqual(env_a.get("PACK_A_OPT"), "only-for-a")
      self.assertNotIn("TICKET_B_OPT", env_a)
      self.assertEqual(env_b.get("TICKET_B_OPT"), "only-for-b")
      self.assertNotIn("PACK_A_OPT", env_b)

  def test_run_pack_gates_default_deny_strips_ambient_secrets_with_empty_allowlist(
      self,
  ) -> None:
    """With no configured gateEnvAllowlist, pack gate subprocesses receive zero ambient secrets."""
    from lib.packs.gates import run_pack_gates

    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "src" / "app.py", "x = 1\n")

      dump_file = tmp_path / "env_default.json"
      _create_pack(
          repo / ".workflow" / "packs" / "clean-pack",
          pack_id="clean-pack",
          languages=["python"],
          scripts={
              "gates/dump_env.py": (
                  "import json, os, sys\n"
                  "with open(sys.argv[1], 'w', encoding='utf-8') as fh:\n"
                  "  json.dump(dict(os.environ), fh)\n"
              ),
          },
          gates=[
              {
                  "id": "dump-default",
                  "command": [sys.executable, "{script}", str(dump_file)],
                  "script": "gates/dump_env.py",
              }
          ],
      )
      _write_json(
          repo / ".workflow" / "config.json",
          {"packs": {"enabled": ["clean-pack"], "enforcement": "strict"}},
      )

      ambient_env = {
          "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
          "AWS_SECRET_ACCESS_KEY": "secret-1",
          "STRIPE_SECRET_KEY": "sk_live_secret",
          "CUSTOM_UNLISTED_VAR": "should-not-leak",
          "MAKEFLAGS": "-j8",
      }
      res = run_pack_gates(
          ticket_files=["src/app.py"],
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          env=ambient_env,
      )
      self.assertTrue(res.ok, res.to_dict())
      child_env = json.loads(dump_file.read_text(encoding="utf-8"))
      self.assertNotIn("AWS_SECRET_ACCESS_KEY", child_env)
      self.assertNotIn("STRIPE_SECRET_KEY", child_env)
      self.assertNotIn("CUSTOM_UNLISTED_VAR", child_env)
      self.assertNotIn("MAKEFLAGS", child_env)
      self.assertEqual(child_env.get("MAKEFLOW_PACK_ID"), "clean-pack")

  def test_nbo1_nbo2_nbo4_rejects_bare_string_trailing_newline_and_manifest_self_grant(
      self,
  ) -> None:
    """NBO-1/2/4: rejects bare str/bytes passthrough, rejects trailing newline in VALID_ENV_VAR_NAME_RE, and ignores pack.json gateEnvAllowlist."""
    from lib.config import VALID_ENV_VAR_NAME_RE
    from lib.packs.gates import run_pack_gates, sanitize_pack_gate_env

    # NBO-1: bare str/bytes/bytearray must raise TypeError rather than iterating single letters.
    base_env = {"PATH": "/usr/bin", "F": "leak-f", "O": "leak-o", "FOO": "val"}
    for bad_allowlist in ("FOO", b"FOO", bytearray(b"FOO")):
      with self.subTest(bad_allowlist=bad_allowlist):
        with self.assertRaises(TypeError):
          sanitize_pack_gate_env(base_env, passthrough_allowlist=bad_allowlist)  # type: ignore[arg-type]

    # NBO-2: \A...\Z anchoring prevents .match() from accepting a trailing newline.
    self.assertIsNone(VALID_ENV_VAR_NAME_RE.match("FOO\n"))
    self.assertIsNotNone(VALID_ENV_VAR_NAME_RE.match("FOO"))

    # NBO-4: third-party pack.json cannot self-grant ambient secret passthrough.
    with tempfile.TemporaryDirectory() as tmp:
      tmp_path = Path(tmp)
      repo = tmp_path / "repo"
      repo.mkdir()
      _init_git_repo(repo)
      _write_text(repo / "src" / "app.py", "x = 1\n")

      dump_file = tmp_path / "env_manifest_self_grant.json"
      pack_dir = _create_pack(
          repo / ".workflow" / "packs" / "untrusted-pack",
          pack_id="untrusted-pack",
          languages=["python"],
          scripts={
              "gates/dump_env.py": (
                  "import json, os, sys\n"
                  "with open(sys.argv[1], 'w', encoding='utf-8') as fh:\n"
                  "  json.dump(dict(os.environ), fh)\n"
              ),
          },
          gates=[
              {
                  "id": "dump-self-grant",
                  "command": [sys.executable, "{script}", str(dump_file)],
                  "script": "gates/dump_env.py",
              }
          ],
      )
      manifest_path = pack_dir / "pack.json"
      manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
      manifest_data["gateEnvAllowlist"] = ["AWS_SECRET_ACCESS_KEY"]
      _write_json(manifest_path, manifest_data)

      _write_json(
          repo / ".workflow" / "config.json",
          {"packs": {"enabled": ["untrusted-pack"], "enforcement": "strict"}},
      )
      res = run_pack_gates(
          ticket_files=["src/app.py"],
          workspace_dir=str(repo),
          home_dir=str(tmp_path / "home"),
          plugin_root=str(tmp_path / "plugin"),
          env={
              "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
              "AWS_SECRET_ACCESS_KEY": "must-not-self-grant",
          },
      )
      self.assertTrue(res.ok, res.to_dict())
      child_env = json.loads(dump_file.read_text(encoding="utf-8"))
      self.assertNotIn("AWS_SECRET_ACCESS_KEY", child_env)


if __name__ == "__main__":
  unittest.main()

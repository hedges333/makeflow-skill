#!/usr/bin/env python3
"""Hermetic behavioral tests for GH-372 strict canonical JSON stage report verification.

Covers:
1. Payload adequacy minimums and canonical disk report validators in
   ``lib/state_reports.py`` (Slice 1).
2. Strict canonical JSON enforcement across ``T15->T20``, ``T30->T40``,
   ``T40->T42/T45``, and ``T70->T75`` in ``lib/gates/state_machine.py`` plus
   ``resume-parked`` JSON emission in ``lib/gates/parking_gates.py`` (Slice 2).
3. ``check-report`` CLI, GNU Make recipe, ``REPORT_TYPE`` hydration, and MCP
   ``workflow_submit_report`` payload schema guidance (Slice 3).
4. ``SCAR-PROC-0162`` specifications and supervisor-mode parity contracts (Slice 4).
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

_VALID_CANONICAL_PLAN = """# Target 20 Implementation Plan: GH-372 Fixture

## 1. Problem Statement and Root Cause Summary
Strict stage report verification fixture.

## 2. BDD Discovery and Acceptance Criteria
- **Given** a workspace with valid canonical JSON stage reports
- **When** the agent runs a DAG transition
- **Then** the gate validates the report and advances cleanly.

## 3. Target Subprojects, Planned File Edits, and Layer Posture
Root Python 3 plugin adapting to the clean existing layout.

### Specific Edits to Existing Files
- `lib/gates/state_machine.py`: Enforce canonical JSON stage reports.

### New Files to Create
- None required in this fixture.

### Untouched Files and Scope Quarantine
- All unrelated files remain untouched.

## 4. OO Design Patterns, Module Cohesion, and Documentation Standard
Reuse Strategy and Registry with Google-style PEP 257 docstrings.

## 5. Testing Strategy, Commands, and Burden-Balance Analysis
Hermetic unittest suite running in under 100ms.

## 6. Red-Green-Refactor TDD Plan
Witness Red before minimal Green edits and post-green Refactor.

## 7. Socratic Invariant Audit Table

| Invariant | Probing Socratic Inquiry | Pre-Implementation Verification |
| :--- | :--- | :--- |
| **Hermetic Isolation** | Do tests use temporary directories? | Yes, via `tempfile.TemporaryDirectory()`. |

## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward
Consulted `02_archaeology_and_planning.md` and `SCAR-PROC-0162`.
"""


def make_valid_archaeology_payload(hosting_mode: str = "GITHUB") -> dict:
  """Builds a valid Target 15 archaeology JSON report payload."""
  return {
      "ticket_id": "GH-372",
      "hosting_mode": hosting_mode,
      "subprojects": ["."],
      "belnap_facts": [
          {
              "claim": "lib/state_reports.py validates canonical JSON reports.",
              "truth_state": "ESTABLISHED",
              "evidence": "lib/state_reports.py:221",
          }
      ],
      "testing_strategy": {
          "failure_mechanism": "Missing or stub stage reports pass transitions.",
          "burden_balance": "Hermetic unittest suites run in under 100ms.",
          "scenarios": [
              "Missing 15_archaeology_receipt.json blocks T15 -> T20."
          ],
      },
      "consulted_references": [
          "skills/makeflow/references/02_archaeology_and_planning.md",
      ],
      "applicable_scars": [
          {
              "id": "SCAR-PROC-0162",
              "probe": "Did you submit a canonical JSON report for this stage?",
          }
      ],
      "notes": "Hermetic fixture.",
  }


def make_valid_tdd_report_payload() -> dict:
  """Builds a valid Target 30 TDD JSON report payload."""
  return {
      "ticket_id": "GH-372",
      "changed_files": ["lib/state_reports.py"],
      "test_commands_run": [
          {
              "command": "python3 -m unittest -v -f tests/test_stage_report_verification.py",
              "exit_code": 1,
              "phase": "red",
          },
          {
              "command": "python3 -m unittest -v -f tests/test_stage_report_verification.py",
              "exit_code": 0,
              "phase": "green",
          },
      ],
      "applied_scars": ["SCAR-PROC-0162"],
      "summary": "Enforced strict canonical JSON stage report verification.",
  }


def make_valid_critic_review_payload(
    *, round_num: int = 1, verdict: str = "APPROVED"
) -> dict:
  """Builds a valid Target 40 critic review JSON report payload."""
  blockers = []
  if verdict == "REJECTED":
    blockers = [
        {
            "id": "BLOCKER-1",
            "pillar": "Verification",
            "location": "lib/gates/state_machine.py:100",
            "wound": "Missing JSON check.",
            "trap": "Accepted Markdown stub.",
            "diagnostic_invariant": "Require canonical JSON report on disk.",
        }
    ]
  return {
      "round": round_num,
      "verdict": verdict,
      "pillars": {
          "intent": "Resolves GH-372 within planned scope and doc standards.",
          "verification": "Red tests failed first and green suites pass cleanly.",
          "architecture": "Composes cleanly on ReportRegistry and StateReportStore.",
          "blast_radius": "All transition callers and fixtures remain aligned.",
          "reviewer_defense": "Simple English docs and clear reflexes hold.",
          "immune_defenses": "Fail-closed JSON parsing with specific exceptions.",
      },
      "blockers": blockers,
      "non_blocking_observations": [],
  }


def make_valid_bot_triage_payload(
    *,
    hosting_mode: str = "GITHUB",
    ci_status: str = "PASSING",
    quiescence_satisfied: bool = True,
    ready_to_land: bool = True,
    checks: list = None,
) -> dict:
  """Builds a valid Target 70 bot triage JSON report payload."""
  return {
      "hosting_mode": hosting_mode,
      "pr_number": 372 if hosting_mode == "GITHUB" else None,
      "ci_status": ci_status,
      "quiescence_satisfied": quiescence_satisfied,
      "checks": (
          [
              {
                  "name": "make test",
                  "status": "PASS",
                  "details": "All suites passed.",
              }
          ]
          if checks is None
          else checks
      ),
      "findings": [],
      "ready_to_land": ready_to_land,
  }


class TestStageReportAdequacyAndDiskValidation(unittest.TestCase):
  """Slice 1: Adequacy minimums and disk validation helpers in lib/state_reports.py."""

  def test_archaeology_adequacy_rejects_empty_facts_refs_and_scenarios(self) -> None:
    """Archaeology validator rejects empty belnap_facts, consulted_references, or scenarios."""
    from lib.state_reports import validate_archaeology_payload

    greenfield = make_valid_archaeology_payload()
    greenfield["subprojects"] = []
    greenfield["applicable_scars"] = []
    ok_greenfield = validate_archaeology_payload(greenfield)
    self.assertTrue(ok_greenfield.valid, ok_greenfield.errors)

    bad_cases = (
        ("empty_belnap_facts", {**make_valid_archaeology_payload(), "belnap_facts": []}),
        (
            "empty_consulted_references",
            {**make_valid_archaeology_payload(), "consulted_references": []},
        ),
        (
            "empty_scenarios",
            {
                **make_valid_archaeology_payload(),
                "testing_strategy": {
                    "failure_mechanism": "Broken gate.",
                    "burden_balance": "Fast hermetic unit tests.",
                    "scenarios": [],
                },
            },
        ),
    )
    for label, payload in bad_cases:
      with self.subTest(case=label):
        res = validate_archaeology_payload(payload)
        self.assertFalse(res.valid, f"Expected adequacy rejection for {label}")
        self.assertTrue(res.errors)

  def test_tdd_report_adequacy_requires_changed_files_and_passing_green_or_regression(
      self,
  ) -> None:
    """TDD report validator rejects empty changed_files, empty commands, or zero passing green/regression."""
    from lib.state_reports import validate_tdd_report_payload

    regression_only = make_valid_tdd_report_payload()
    regression_only["test_commands_run"] = [
        {"command": "make test", "exit_code": 0, "phase": "regression"}
    ]
    regression_only["applied_scars"] = []
    ok_reg = validate_tdd_report_payload(regression_only)
    self.assertTrue(ok_reg.valid, ok_reg.errors)

    bad_cases = (
        ("empty_changed_files", {**make_valid_tdd_report_payload(), "changed_files": []}),
        (
            "empty_test_commands_run",
            {**make_valid_tdd_report_payload(), "test_commands_run": []},
        ),
        (
            "red_only_commands",
            {
                **make_valid_tdd_report_payload(),
                "test_commands_run": [
                    {"command": "python3 -m unittest", "exit_code": 1, "phase": "red"}
                ],
            },
        ),
        (
            "failing_green_command",
            {
                **make_valid_tdd_report_payload(),
                "test_commands_run": [
                    {"command": "python3 -m unittest", "exit_code": 1, "phase": "green"}
                ],
            },
        ),
        (
            "passing_refactor_only_command",
            {
                **make_valid_tdd_report_payload(),
                "test_commands_run": [
                    {"command": "ruff check .", "exit_code": 0, "phase": "refactor"}
                ],
            },
        ),
        (
            "passing_red_only_command",
            {
                **make_valid_tdd_report_payload(),
                "test_commands_run": [
                    {"command": "python3 -m unittest", "exit_code": 0, "phase": "red"}
                ],
            },
        ),
    )
    for label, payload in bad_cases:
      with self.subTest(case=label):
        res = validate_tdd_report_payload(payload)
        self.assertFalse(res.valid, f"Expected adequacy rejection for {label}")
        self.assertTrue(res.errors)

  def test_bot_triage_ready_to_land_requires_non_empty_checks(self) -> None:
    """Bot triage requires at least one recorded check when ready_to_land is true."""
    from lib.state_reports import validate_bot_triage_payload

    pending = validate_bot_triage_payload(
        make_valid_bot_triage_payload(
            ci_status="PENDING",
            quiescence_satisfied=False,
            ready_to_land=False,
            checks=[],
        )
    )
    self.assertTrue(pending.valid, pending.errors)

    ready_empty = validate_bot_triage_payload(
        make_valid_bot_triage_payload(
            ci_status="PASSING",
            quiescence_satisfied=True,
            ready_to_land=True,
            checks=[],
        )
    )
    self.assertFalse(ready_empty.valid)
    self.assertTrue(any("checks" in err for err in ready_empty.errors), ready_empty.errors)

  def test_disk_stage_report_validators_and_reflex_builder(self) -> None:
    """validate_stage_report_file, validate_bot_triage_ready_for_landing, and build_report_spec_failure."""
    from lib.state_reports import (
        CANONICAL_REPORT_FILENAMES,
        StateReportStore,
        build_report_spec_failure,
        validate_bot_triage_ready_for_landing,
        validate_stage_report_file,
    )

    self.assertEqual(
        dict(CANONICAL_REPORT_FILENAMES),
        {
            "archaeology": "15_archaeology_receipt.json",
            "tdd_report": "30_tdd_report.json",
            "critic_review": "40_critic_review.json",
            "bot_triage": "70_bot_triage.json",
        },
    )

    failure = build_report_spec_failure("archaeology", "Missing 15_archaeology_receipt.json")
    self.assertEqual(failure.scar_id, "PROC-0162")
    self.assertEqual(failure.code, "INVALID_STAGE_REPORT")
    self.assertIn("workflow_submit_report", failure.reflex)
    self.assertIn("check-report", failure.reflex)

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)

      # Unsupported type fails closed
      unk = validate_stage_report_file(state_dir, "unknown_stage")
      self.assertFalse(unk.valid)

      # Missing files fail closed for all four types
      for rtype in ("archaeology", "tdd_report", "critic_review", "bot_triage"):
        with self.subTest(missing=rtype):
          res = validate_stage_report_file(state_dir, rtype)
          self.assertFalse(res.valid)
          self.assertIn(CANONICAL_REPORT_FILENAMES[rtype], res.errors[0])

      # Malformed JSON and non-object JSON fail closed
      arch_path = os.path.join(state_dir, "15_archaeology_receipt.json")
      with open(arch_path, "w", encoding="utf-8") as fh:
        fh.write("{not-valid-json")
      bad_json = validate_stage_report_file(state_dir, "archaeology")
      self.assertFalse(bad_json.valid)
      self.assertIn("Malformed JSON", bad_json.errors[0])

      with open(arch_path, "w", encoding="utf-8") as fh:
        fh.write("[]\n")
      bad_root = validate_stage_report_file(state_dir, "archaeology")
      self.assertFalse(bad_root.valid)
      self.assertIn("object", bad_root.errors[0].lower())

      # Valid submitted archaeology passes
      store = StateReportStore(state_dir)
      sub = store.submit("archaeology", make_valid_archaeology_payload())
      self.assertTrue(sub.ok, sub.errors)
      ok_arch = validate_stage_report_file(state_dir, "archaeology")
      self.assertTrue(ok_arch.valid, ok_arch.errors)

      # Pending bot triage passes schema validation but fails ready_for_landing
      sub_pend = store.submit(
          "bot_triage",
          make_valid_bot_triage_payload(
              ci_status="PENDING",
              quiescence_satisfied=False,
              ready_to_land=False,
          ),
      )
      self.assertTrue(sub_pend.ok, sub_pend.errors)
      schema_ok = validate_stage_report_file(state_dir, "bot_triage")
      self.assertTrue(schema_ok.valid, schema_ok.errors)
      not_ready = validate_bot_triage_ready_for_landing(state_dir)
      self.assertFalse(not_ready.valid)
      self.assertTrue(
          any("ready_to_land" in err for err in not_ready.errors),
          not_ready.errors,
      )

      # Ready bot triage passes validate_bot_triage_ready_for_landing
      sub_ready = store.submit("bot_triage", make_valid_bot_triage_payload())
      self.assertTrue(sub_ready.ok, sub_ready.errors)
      ok_ready = validate_bot_triage_ready_for_landing(state_dir)
      self.assertTrue(ok_ready.valid, ok_ready.errors)

  def test_validate_stage_report_file_supports_custom_registry_override(self) -> None:
    """BLOCKER-3: validate_stage_report_file resolves custom non-round ReportSpec from supplied registry."""
    from lib.state_reports import (
        ReportRegistry,
        ReportSpec,
        ReportValidationResult,
        validate_stage_report_file,
    )

    custom_reg = ReportRegistry()
    custom_reg.register(
        ReportSpec(
            report_type="custom_audit",
            json_filename_template="55_custom_audit.json",
            md_filename_template="55_custom_audit.md",
            validator=lambda d: (
                ReportValidationResult(valid=True, normalized_payload=dict(d))
                if d.get("ok") is True
                else ReportValidationResult(valid=False, errors=("ok must be true",))
            ),
            renderer=lambda d: "# Custom\n",
            requires_round=False,
        )
    )
    custom_reg.register(
        ReportSpec(
            report_type="custom_round",
            json_filename_template="55_round{round}.json",
            md_filename_template="55_round{round}.md",
            validator=lambda d: ReportValidationResult(valid=True, normalized_payload=dict(d)),
            renderer=lambda d: "# Round\n",
            requires_round=True,
        )
    )

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)

      # Missing custom report reports missing file, NOT Unsupported reportType
      res_missing = validate_stage_report_file(
          state_dir, "custom_audit", registry=custom_reg
      )
      self.assertFalse(res_missing.valid)
      self.assertIn("55_custom_audit.json", res_missing.errors[0])
      self.assertNotIn("Unsupported reportType", res_missing.errors[0])

      # Valid custom report passes
      with open(
          os.path.join(state_dir, "55_custom_audit.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"ok": True}, fh)
      res_ok = validate_stage_report_file(
          state_dir, "custom_audit", registry=custom_reg
      )
      self.assertTrue(res_ok.valid, res_ok.errors)

      # Custom round-only spec returns an accurate non-contradictory error
      res_round = validate_stage_report_file(
          state_dir, "custom_round", registry=custom_reg
      )
      self.assertFalse(res_round.valid)
      self.assertIn("round", res_round.errors[0].lower())
      self.assertNotIn("Unsupported reportType", res_round.errors[0])


class TestStrictCanonicalJsonTransitions(unittest.TestCase):
  """Slice 2: Strict canonical JSON enforcement across DAG transitions and resume-parked."""

  def test_t15_to_t20_rejects_md_only_or_missing_archaeology_json(self) -> None:
    """T15 -> T20 fails closed even when 20_plan.md and 15_archaeology_receipt.md exist without JSON."""
    from lib.gates.state_machine import advance_workflow_target
    from lib.state_reports import StateReportStore

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8") as fh:
        fh.write(_VALID_CANONICAL_PLAN)
      with open(
          os.path.join(state_dir, "15_archaeology_receipt.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("# Legacy Markdown Receipt\n")

      ok_md, msg_md = advance_workflow_target(
          "T15",
          "T20",
          evidence={"skipMainFetch": True},
          workspace_dir=tmp,
          state_dir=state_dir,
      )
      self.assertFalse(ok_md, f"Expected T15->T20 to reject MD-only receipt, got: {msg_md}")
      self.assertIn("SCAR-PROC-0162", msg_md)
      self.assertIn("INVALID_STAGE_REPORT", msg_md)

      # Inadequate JSON (empty belnap_facts) also fails closed
      with open(
          os.path.join(state_dir, "15_archaeology_receipt.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({**make_valid_archaeology_payload(), "belnap_facts": []}, fh)
      ok_bad, msg_bad = advance_workflow_target(
          "T15",
          "T20",
          evidence={"skipMainFetch": True},
          workspace_dir=tmp,
          state_dir=state_dir,
      )
      self.assertFalse(ok_bad, msg_bad)
      self.assertIn("SCAR-PROC-0162", msg_bad)

      # Valid canonical JSON succeeds
      sub = StateReportStore(state_dir).submit(
          "archaeology", make_valid_archaeology_payload()
      )
      self.assertTrue(sub.ok, sub.errors)
      ok_good, msg_good = advance_workflow_target(
          "T15",
          "T20",
          evidence={"skipMainFetch": True},
          workspace_dir=tmp,
          state_dir=state_dir,
      )
      self.assertTrue(ok_good, msg_good)

  def test_t30_to_t40_requires_valid_tdd_report_json(self) -> None:
    """T30 -> T40 fails closed when 30_tdd_report.json is missing or inadequate."""
    from lib.gates.state_machine import advance_workflow_target
    from lib.state_reports import StateReportStore

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_plan_approval("a" * 64, ())
      with open(
          os.path.join(state_dir, "30_tdd_report.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("# MD only TDD report\n")

      ok_miss, msg_miss = advance_workflow_target(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=tmp,
          state_dir=state_dir,
      )
      self.assertFalse(ok_miss, f"Expected T30->T40 to require 30_tdd_report.json: {msg_miss}")
      self.assertIn("SCAR-PROC-0162", msg_miss)
      self.assertIn("30_tdd_report.json", msg_miss)

      sub = StateReportStore(state_dir).submit(
          "tdd_report", make_valid_tdd_report_payload()
      )
      self.assertTrue(sub.ok, sub.errors)
      ok_good, msg_good = advance_workflow_target(
          "T30",
          "T40",
          evidence={"skipMainFetch": True},
          workspace_dir=tmp,
          state_dir=state_dir,
      )
      self.assertTrue(ok_good, msg_good)

  def test_t40_to_t42_and_t45_reject_md_only_critic_review(self) -> None:
    """T40 -> T42 and T40 -> T45 fail closed when 40_critic_review.json is absent."""
    from lib.gates.state_machine import advance_workflow_target
    from lib.state_reports import StateReportStore

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "40_critic_review.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("VERDICT: APPROVED (0 BLOCKERS)\n")
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )

      ok_45, msg_45 = advance_workflow_target(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=tmp,
          state_dir=state_dir,
      )
      self.assertFalse(ok_45, f"Expected T40->T45 to reject MD-only review: {msg_45}")
      self.assertIn("SCAR-PROC-0162", msg_45)

      ok_42, msg_42 = advance_workflow_target(
          "T40",
          "T42",
          evidence={"blockersCount": 1, "skipMainFetch": True},
          workspace_dir=tmp,
          state_dir=state_dir,
      )
      self.assertFalse(ok_42, f"Expected T40->T42 to reject MD-only review: {msg_42}")
      self.assertIn("SCAR-PROC-0162", msg_42)

      # Valid promoted 40_critic_review.json succeeds
      with open(
          os.path.join(state_dir, "40_critic_review.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(make_valid_critic_review_payload(verdict="APPROVED"), fh)
      ok_good, msg_good = advance_workflow_target(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=tmp,
          state_dir=state_dir,
      )
      self.assertTrue(ok_good, msg_good)

  def test_t40_malformed_or_schema_invalid_critic_json_emits_scar_proc_162(
      self,
  ) -> None:
    """BLOCKER-1: Malformed or schema-invalid 40_critic_review.json on T40->T42/T45 emits PROC-0162."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.state_machine import advance_workflow_target
    from lib.gates.workflow_gates import WorkflowGatesScript

    bad_payloads = (
        ("malformed_json", "{not valid json"),
        (
            "schema_invalid_missing_pillars",
            json.dumps({"round": 1, "verdict": "APPROVED", "blockers": []}),
        ),
    )
    for label, raw_text in bad_payloads:
      for next_t, blockers in (("T45", 0), ("T42", 1)):
        with self.subTest(payload=label, next_target=next_t):
          with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                ["git", "init", "-q", "-b", "main"], cwd=tmp, check=True
            )
            subprocess.run(
                ["git", "config", "user.name", "Test User"], cwd=tmp, check=True
            )
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"],
                cwd=tmp,
                check=True,
            )
            subprocess.run(
                ["git", "config", "commit.gpgsign", "false"],
                cwd=tmp,
                check=True,
            )
            with open(os.path.join(tmp, "README.md"), "w", encoding="utf-8") as fh:
              fh.write("# Temp\n")
            subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
            subprocess.run(
                ["git", "commit", "-q", "-m", "chore: init"], cwd=tmp, check=True
            )
            tree_sha = subprocess.run(
                ["git", "write-tree"],
                cwd=tmp,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            state_dir = os.path.join(tmp, ".workflow", "state")
            os.makedirs(state_dir, exist_ok=True)
            with open(
                os.path.join(tmp, ".git", "info", "exclude"),
                "a",
                encoding="utf-8",
            ) as fh:
              fh.write("\n.workflow/state/\n")
            with open(
                os.path.join(state_dir, "approved_tree.txt"),
                "w",
                encoding="utf-8",
            ) as fh:
              fh.write(tree_sha + "\n")
            ActiveStateStore(state_dir).save(
                ActiveTargetState(
                    target="T40",
                    target_name="adversarial-review",
                    previous_target="T30",
                    status="ACTIVE",
                    complete=False,
                )
            )
            with open(
                os.path.join(state_dir, "40_critic_review.json"),
                "w",
                encoding="utf-8",
            ) as fh:
              fh.write(raw_text)

            ok, msg = advance_workflow_target(
                "T40",
                next_t,
                evidence={"blockersCount": blockers, "skipMainFetch": True},
                workspace_dir=tmp,
                state_dir=state_dir,
            )
            self.assertFalse(ok, f"Expected T40->{next_t} failure for {label}")
            self.assertIn("SCAR-PROC-0162", msg)
            self.assertIn("INVALID_STAGE_REPORT", msg)

            err_buf = io.StringIO()
            rc = WorkflowGatesScript().execute(
                args=[
                    "--repo-root",
                    tmp,
                    "advance",
                    "--from",
                    "T40",
                    "--to",
                    next_t,
                    "--blockers",
                    str(blockers),
                    "--no-fetch",
                ],
                stdout=io.StringIO(),
                stderr=err_buf,
            )
            self.assertEqual(rc, 2)
            stderr_text = err_buf.getvalue()
            self.assertIn("PROC-0162", stderr_text)
            self.assertIn("INVALID_STAGE_REPORT", stderr_text)
            self.assertNotIn("INVALID_TARGET_TRANSITION", stderr_text)

  def test_t70_to_t75_requires_ready_bot_triage_json_and_resume_parked_writes_it(
      self,
  ) -> None:
    """T70 -> T75 rejects MD-only or not-ready JSON; resume-parked writes valid 70_bot_triage.json."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.parking_gates import ResumeParkedRequest, run_resume_parked_gate
    from lib.parking_state import ParkingState, ParkingStateStore
    from lib.gates.state_machine import advance_workflow_target
    from lib.state_reports import StateReportStore, validate_bot_triage_ready_for_landing

    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "70_bot_triage.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("QUIESCENT\n")

      ok_md, msg_md = advance_workflow_target(
          "T70",
          "T75",
          evidence={"skipMainFetch": True},
          workspace_dir=tmp,
          state_dir=state_dir,
      )
      self.assertFalse(ok_md, f"Expected T70->T75 to reject MD-only triage: {msg_md}")
      self.assertIn("SCAR-PROC-0162", msg_md)

      # Schema-valid but ready_to_land=False fails T70 -> T75
      sub_wait = StateReportStore(state_dir).submit(
          "bot_triage",
          make_valid_bot_triage_payload(
              ci_status="PENDING",
              quiescence_satisfied=False,
              ready_to_land=False,
          ),
      )
      self.assertTrue(sub_wait.ok, sub_wait.errors)
      ok_wait, msg_wait = advance_workflow_target(
          "T70",
          "T75",
          evidence={"skipMainFetch": True},
          workspace_dir=tmp,
          state_dir=state_dir,
      )
      self.assertFalse(ok_wait, msg_wait)
      self.assertIn("ready_to_land", msg_wait)

      # resume-parked observing readyToLand=True writes valid 70_bot_triage.json and enters T75
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T70",
              target_name="bot-quiescence",
              previous_target="T60",
              status="PARKED",
              complete=False,
              parked=True,
          )
      )
      ParkingStateStore(state_dir).save(
          ParkingState(
              parked=True,
              pr_number=372,
              head_branch="feat/372-supervisor-stage-verification",
              reason="Awaiting CI",
          )
      )
      fake_poll = {
          "mode": "github",
          "ciStatus": "SUCCESS",
          "prState": "OPEN",
          "readyToLand": True,
          "approvalsCount": 1,
          "requiredApprovals": 1,
          "reviewDecision": "APPROVED",
          "message": "CI passing and ready to land.",
      }
      with mock.patch("lib.ci_polling.poll_ci_status", return_value=fake_poll):
        outcome = run_resume_parked_gate(ResumeParkedRequest(repo_root=tmp, pr=372))
      self.assertTrue(outcome.ok, outcome)
      self.assertTrue(
          os.path.isfile(os.path.join(state_dir, "70_bot_triage.json"))
      )
      triage_check = validate_bot_triage_ready_for_landing(state_dir)
      self.assertTrue(triage_check.valid, triage_check.errors)

  def test_parking_gates_strip_ci_status_preserve_parking_on_submit_error_and_clear_stale_json(
      self,
  ) -> None:
    """NBO-1 & NBO-2: Whitespace ciStatus normalizes, submit failure keeps parking state, non-ready clears stale JSON."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.gates.parking_gates import (
        ParkSessionRequest,
        ResumeParkedRequest,
        run_park_session_gate,
        run_resume_parked_gate,
    )
    from lib.parking_state import ParkingState, ParkingStateStore
    from lib.state_reports import ReportSubmissionResult, StateReportStore

    # NBO-1a: whitespace-only ciStatus normalizes to "SUCCESS" and advances cleanly
    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T70",
              target_name="bot-quiescence",
              previous_target="T60",
              status="PARKED",
              complete=False,
              parked=True,
          )
      )
      ParkingStateStore(state_dir).save(
          ParkingState(parked=True, pr_number=372, head_branch="feat/372", reason="CI")
      )
      ws_poll = {
          "mode": "github",
          "ciStatus": "   ",
          "prState": "OPEN",
          "readyToLand": True,
          "message": "Ready.",
      }
      with mock.patch("lib.ci_polling.poll_ci_status", return_value=ws_poll):
        out = run_resume_parked_gate(ResumeParkedRequest(repo_root=tmp, pr=372))
      self.assertTrue(out.ok, out)

    # NBO-1b: submit failure preserves 70_parking_state.json for retry
    with tempfile.TemporaryDirectory() as tmp:
      state_dir = os.path.join(tmp, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T70",
              target_name="bot-quiescence",
              previous_target="T60",
              status="PARKED",
              complete=False,
              parked=True,
          )
      )
      pstore = ParkingStateStore(state_dir)
      pstore.save(
          ParkingState(parked=True, pr_number=372, head_branch="feat/372", reason="CI")
      )
      ready_poll = {
          "mode": "github",
          "ciStatus": "SUCCESS",
          "prState": "OPEN",
          "readyToLand": True,
          "message": "Ready.",
      }
      failed_submit = ReportSubmissionResult(
          ok=False, report_type="bot_triage", errors=("disk full",)
      )
      with (
          mock.patch("lib.ci_polling.poll_ci_status", return_value=ready_poll),
          mock.patch.object(StateReportStore, "submit", return_value=failed_submit),
      ):
        out_fail = run_resume_parked_gate(ResumeParkedRequest(repo_root=tmp, pr=372))
      self.assertFalse(out_fail.ok)
      self.assertIsNotNone(pstore.load(), "70_parking_state.json must survive submit failure")

    # NBO-2: all four non-ready parking branches unlink stale ready 70_bot_triage.json
    branch_cases = (
        (
            "park_session",
            lambda tmp: run_park_session_gate(
                ParkSessionRequest(
                    repo_root=tmp,
                    pr=372,
                    reason="Awaiting review",
                    branch="feat/372",
                    ci_status="PENDING",
                    has_explicit_status=True,
                )
            ),
            {},
        ),
        (
            "pr_closed",
            lambda tmp: run_resume_parked_gate(ResumeParkedRequest(repo_root=tmp, pr=372)),
            {
                "mode": "github",
                "ciStatus": "SUCCESS",
                "prState": "CLOSED",
                "readyToLand": False,
                "message": "PR closed.",
            },
        ),
        (
            "remediation_required",
            lambda tmp: run_resume_parked_gate(ResumeParkedRequest(repo_root=tmp, pr=372)),
            {
                "mode": "github",
                "ciStatus": "FAILURE",
                "prState": "OPEN",
                "readyToLand": False,
                "sessionStatus": "REMEDIATION_REQUIRED",
                "message": "CI failed.",
            },
        ),
        (
            "remain_parked",
            lambda tmp: run_resume_parked_gate(ResumeParkedRequest(repo_root=tmp, pr=372)),
            {
                "mode": "github",
                "ciStatus": "PENDING",
                "prState": "OPEN",
                "readyToLand": False,
                "sessionStatus": "PARKED",
                "message": "Still pending.",
            },
        ),
    )
    for branch_label, action_fn, poll_payload in branch_cases:
      with self.subTest(branch=branch_label):
        with tempfile.TemporaryDirectory() as tmp:
          state_dir = os.path.join(tmp, ".workflow", "state")
          os.makedirs(state_dir, exist_ok=True)
          ActiveStateStore(state_dir).save(
              ActiveTargetState(
                  target="T70",
                  target_name="bot-quiescence",
                  previous_target="T60",
                  status="PARKED" if branch_label != "park_session" else "ACTIVE",
                  complete=False,
                  parked=(branch_label != "park_session"),
              )
          )
          if branch_label != "park_session":
            ParkingStateStore(state_dir).save(
                ParkingState(parked=True, pr_number=372, head_branch="feat/372", reason="CI")
            )
          self.assertTrue(
              StateReportStore(state_dir)
              .submit("bot_triage", make_valid_bot_triage_payload())
              .ok
          )
          stale_json = os.path.join(state_dir, "70_bot_triage.json")
          self.assertTrue(os.path.isfile(stale_json))
          with mock.patch("lib.ci_polling.poll_ci_status", return_value=poll_payload):
            res_branch = action_fn(tmp)
          self.assertTrue(res_branch.ok, res_branch)
          self.assertTrue(
              os.path.isfile(stale_json),
              f"Canonical 70_bot_triage.json must remain persisted in {branch_label}",
          )
          with open(stale_json, "r", encoding="utf-8") as fh:
            updated_triage = json.load(fh)
          self.assertIs(updated_triage["ready_to_land"], False)
          from lib.state_reports import validate_bot_triage_ready_for_landing

          self.assertFalse(
              validate_bot_triage_ready_for_landing(state_dir).valid,
              f"Non-ready 70_bot_triage.json in {branch_label} must block T70->T75",
          )


class TestCheckReportCliMakeAndMcpSchema(unittest.TestCase):
  """Slice 3: check-report CLI, GNU Make recipe, env sanitization, and MCP schema."""

  def test_check_report_cli_and_makefile_validate_all_four_stage_reports(self) -> None:
    """check-report CLI and Makefile target return 0 on valid JSON and 2 with PROC-0162 on invalid/missing."""
    from lib.config import MAKEFLOW_EXPORTED_ENV_VARS, sanitize_make_subprocess_env
    from lib.state_reports import StateReportStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    self.assertIn("REPORT_TYPE", MAKEFLOW_EXPORTED_ENV_VARS)
    cleaned_env = sanitize_make_subprocess_env({"REPORT_TYPE": "archaeology", "KEEP": "1"})
    self.assertNotIn("REPORT_TYPE", cleaned_env)
    self.assertEqual(cleaned_env["KEEP"], "1")

    with tempfile.TemporaryDirectory() as tmp:
      subprocess.run(["git", "init", "-q"], cwd=tmp, check=True, capture_output=True)
      rc_init = WorkflowGatesScript().execute(
          args=["--repo-root", tmp, "init-makefile"],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_init, 0)
      state_dir = os.path.join(tmp, ".workflow", "state")
      mk_path = os.path.join(state_dir, "Makefile")

      # Missing report fails with exit 2 and SCAR-PROC-0162
      out_miss, err_miss = io.StringIO(), io.StringIO()
      rc_miss = WorkflowGatesScript().execute(
          args=["--repo-root", tmp, "check-report", "--type", "archaeology"],
          stdout=out_miss,
          stderr=err_miss,
      )
      self.assertEqual(rc_miss, 2)
      self.assertIn("PROC-0162", err_miss.getvalue())
      self.assertIn("INVALID_STAGE_REPORT", err_miss.getvalue())

      # Missing archaeology during make approved-plan emits PROC-0162 reflex (not generic ARCH-0006)
      with open(os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8") as fh:
        fh.write(_VALID_CANONICAL_PLAN)
      proc_adv = subprocess.run(
          [
              "make", "-s", "-f", mk_path,
              f"PYTHON={sys.executable}",
              "approved-plan", "FROM=T15", "NO_FETCH=1",
          ],
          cwd=tmp,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_adv.returncode, 2)
      self.assertIn("[SCAR-ID: PROC-0162]", proc_adv.stderr)
      self.assertIn("INVALID_STAGE_REPORT", proc_adv.stderr)

      # Submit all four canonical reports and verify CLI (--json) and GNU Make check-report
      store = StateReportStore(state_dir)
      self.assertTrue(store.submit("archaeology", make_valid_archaeology_payload()).ok)
      self.assertTrue(store.submit("tdd_report", make_valid_tdd_report_payload()).ok)
      with open(
          os.path.join(state_dir, "40_critic_review.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(make_valid_critic_review_payload(verdict="APPROVED"), fh)
      self.assertTrue(store.submit("bot_triage", make_valid_bot_triage_payload()).ok)

      for rtype in ("archaeology", "tdd_report", "critic_review", "bot_triage"):
        with self.subTest(report_type=rtype):
          out_ok, err_ok = io.StringIO(), io.StringIO()
          rc_ok = WorkflowGatesScript().execute(
              args=["--repo-root", tmp, "check-report", "--type", rtype, "--json"],
              stdout=out_ok,
              stderr=err_ok,
          )
          self.assertEqual(rc_ok, 0, err_ok.getvalue())
          parsed = json.loads(out_ok.getvalue())
          self.assertTrue(parsed["valid"])
          self.assertEqual(parsed["report_type"], rtype)
          self.assertEqual(parsed["errors"], [])

          proc_mk = subprocess.run(
              [
                  "make", "-s", "-f", mk_path,
                  f"PYTHON={sys.executable}",
                  "check-report",
                  f"REPORT_TYPE={rtype}",
              ],
              cwd=tmp,
              capture_output=True,
              text=True,
              check=False,
          )
          self.assertEqual(proc_mk.returncode, 0, proc_mk.stderr)

  def test_mcp_workflow_submit_report_schema_documents_all_four_payload_contracts(
      self,
  ) -> None:
    """MCP workflow_submit_report payload schema exposes required keys for all four report types."""
    from mcp.server import handle_tools_list

    tools = {t["name"]: t for t in handle_tools_list(1)["result"]["tools"]}
    submit_tool = tools["workflow_submit_report"]
    payload_desc = submit_tool["inputSchema"]["properties"]["payload"]["description"]
    for token in (
        "archaeology",
        "belnap_facts",
        "consulted_references",
        "tdd_report",
        "test_commands_run",
        "critic_review",
        "pillars",
        "bot_triage",
        "ready_to_land",
    ):
      self.assertIn(
          token,
          payload_desc,
          f"MCP workflow_submit_report payload description missing '{token}'",
      )


_STAGE_SPEC_CONTRACT_REQUIREMENTS = {
    "skills/makeflow/references/scars/process.md": (
        "SCAR-PROC-0162",
        "### SCAR-PROC-0162:",
        "check-report",
        "workflow_submit_report",
    ),
    "skills/makeflow/references/09_synthetic_scars_catalog.md": (
        "`SCAR-PROC-0162`",
        "scars/process.md",
    ),
    "skills/makeflow/references/02_archaeology_and_planning.md": (
        "SCAR-PROC-0162",
        "15_archaeology_receipt.json",
        "belnap_facts",
        "consulted_references",
        "check-report",
    ),
    "skills/makeflow/references/03_tdd_and_code_quality.md": (
        "SCAR-PROC-0162",
        "30_tdd_report.json",
        "changed_files",
        "test_commands_run",
        "check-report",
    ),
    "skills/makeflow/references/04_critic_protocol.md": (
        "SCAR-PROC-0162",
        "40_critic_review_round",
        "non_blocking_observations",
        "workflow_submit_report",
    ),
    "skills/makeflow/references/04_six_pillars_adversarial_review.md": (
        "SCAR-PROC-0162",
        "40_critic_review.json",
        "non_blocking_observations",
        "check-report",
    ),
    "skills/makeflow/references/07_ci_and_bot_triage.md": (
        "SCAR-PROC-0162",
        "70_bot_triage.json",
        "quiescence_satisfied",
        "ready_to_land",
        "check-report",
    ),
    "skills/makeflow/references/08_subagent_orchestration.md": (
        "SCAR-PROC-0162",
        "Supervisor-Mode Parity",
        "check-report",
        "workflow_submit_report",
    ),
    "agents/archaeology-worker.md": ("SCAR-PROC-0162", "belnap_facts"),
    "agents/tdd-worker.md": ("SCAR-PROC-0162", "test_commands_run"),
    "agents/adversarial-critic.md": ("SCAR-PROC-0162", "non_blocking_observations"),
    "agents/triage-worker.md": ("SCAR-PROC-0162", "ready_to_land"),
    "skills/makeflow/SKILL.md": ("SCAR-PROC-0162", "check-report"),
    "rules/AGENTS.md": ("SCAR-PROC-0162", "check-report"),
    "CLAUDE.md": ("SCAR-PROC-0162", "check-report"),
    ".cursorrules": ("SCAR-PROC-0162", "check-report"),
    ".cursor/rules/makeflow.mdc": ("SCAR-PROC-0162", "check-report"),
    ".github/copilot-instructions.md": ("SCAR-PROC-0162", "check-report"),
    "adapters/chatgpt/instructions.md": ("SCAR-PROC-0162", "check-report"),
    "docs/usage.md": ("SCAR-PROC-0162", "check-report"),
    "docs/architecture.md": ("SCAR-PROC-0162", "check-report"),
}


def check_stage_report_spec_contract(files_map: dict = None) -> list:
  """Verifies GH-372 stage report specification and supervisor parity contracts."""
  errors = []
  for rel, required_tokens in _STAGE_SPEC_CONTRACT_REQUIREMENTS.items():
    if files_map is not None and rel in files_map:
      text = files_map[rel]
    else:
      with open(os.path.join(REPO_ROOT, rel), "r", encoding="utf-8") as fh:
        text = fh.read()
    for tok in required_tokens:
      if tok not in text:
        errors.append(f"{rel} missing required GH-372 token '{tok}'")
  return errors


class TestStageReportSpecAndSupervisorParityContract(unittest.TestCase):
  """Slice 4: Documentation specs, SCAR-PROC-0162, and adapter parity with falsification."""

  def test_live_repo_stage_report_spec_and_parity_contract(self) -> None:
    """All manuals, scars, agents, SKILL.md, AGENTS.md, adapters, and docs satisfy GH-372."""
    self.assertEqual(check_stage_report_spec_contract(), [])

    # BLOCKER-2 & NBO-3: No stale Markdown-only guidance and ordered 1.1 -> 1.2 headings
    with open(
        os.path.join(REPO_ROOT, "skills/makeflow/references/02_archaeology_and_planning.md"),
        "r",
        encoding="utf-8",
    ) as fh:
      arch_doc = fh.read()
    self.assertLess(
        arch_doc.index("### 1.1 "),
        arch_doc.index("### 1.2 "),
        "02_archaeology_and_planning.md must place ### 1.1 before ### 1.2",
    )

    with open(
        os.path.join(REPO_ROOT, "skills/makeflow/SKILL.md"), "r", encoding="utf-8"
    ) as fh:
      skill_doc = fh.read()
    self.assertNotIn("write `70_bot_triage.md`", skill_doc)

    with open(
        os.path.join(
            REPO_ROOT, "skills/makeflow/references/04_six_pillars_adversarial_review.md"
        ),
        "r",
        encoding="utf-8",
    ) as fh:
      review_doc = fh.read()
    self.assertNotIn("Write `.workflow/state/40_critic_review_round<N>.md` once.", review_doc)
    self.assertNotIn("write `.workflow/state/40_critic_review_round<N>.md` once.", review_doc)

    with open(
        os.path.join(REPO_ROOT, "lib/gates/state_machine.py"), "r", encoding="utf-8"
    ) as fh:
      sm_src = fh.read()
    self.assertNotIn("write 70_bot_triage.md", sm_src)

  def test_negative_falsification_detects_missing_scar_or_schema_tokens(self) -> None:
    """In-memory mutations stripping SCAR-PROC-0162 or schema tokens trigger contract failures."""
    base = {}
    for rel in _STAGE_SPEC_CONTRACT_REQUIREMENTS:
      with open(os.path.join(REPO_ROOT, rel), "r", encoding="utf-8") as fh:
        base[rel] = fh.read()
    self.assertEqual(check_stage_report_spec_contract(base), [])

    for rel, tok in (
        ("skills/makeflow/references/scars/process.md", "SCAR-PROC-0162"),
        ("skills/makeflow/references/02_archaeology_and_planning.md", "belnap_facts"),
        ("skills/makeflow/references/03_tdd_and_code_quality.md", "test_commands_run"),
        ("skills/makeflow/references/08_subagent_orchestration.md", "Supervisor-Mode Parity"),
        ("skills/makeflow/SKILL.md", "check-report"),
        ("rules/AGENTS.md", "SCAR-PROC-0162"),
        ("CLAUDE.md", "SCAR-PROC-0162"),
    ):
      with self.subTest(file=rel, mutated=tok):
        mut = dict(base)
        mut[rel] = mut[rel].replace(tok, "REMOVED_TOKEN")
        errs = check_stage_report_spec_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected contract failure when '{tok}' removed from {rel}, got {errs}",
        )


if __name__ == "__main__":
  unittest.main()

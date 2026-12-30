"""Shared hermetic helpers for GNU Make DAG state machine test suites (GH-219, GH-711).

Provides repository script path constants, a canonical eight-section plan
fixture, isolated Git and GNU Make subprocess runners, canonical JSON stage
report seeders, tree-lock helpers, and transcript writers.
"""

import importlib.util
import json
import os
import subprocess
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

SESSION_START_SCRIPT = os.path.join(REPO_ROOT, "scripts", "session_start.py")
PRE_TOOL_SCRIPT = os.path.join(REPO_ROOT, "scripts", "pre_tool_guard.py")
WORKFLOW_GATES_SCRIPT = os.path.join(REPO_ROOT, "scripts", "workflow_gates.py")

_VALID_CANONICAL_PLAN = """# Target 20 Implementation Plan: Test Fixture

## 1. Problem Statement and Root Cause Summary
Deterministic workflow fixture satisfying the canonical eight-section plan contract.

## 2. BDD Discovery and Acceptance Criteria
- **Given** a repository with valid Target 15 archaeology state
- **When** the workflow runs `approved-plan`
- **Then** the gate validates the plan and enters Target 20.

## 3. Target Subprojects, Planned File Edits, and Layer Posture
Root Python 3 workspace adapting to the clean existing `lib/`, `scripts/`, and `tests/` layout.

### Specific Edits to Existing Files
- `lib/example.py`: Apply minimal scoped change.

### New Files to Create
- None required for this test fixture.

### Untouched Files and Scope Quarantine
- All unrelated workspace modules remain untouched.

## 4. OO Design Patterns, Module Cohesion, and Documentation Standard
Favor object composition, Google-style PEP 257 docstrings, and Simple English prose.

## 5. Testing Strategy, Commands, and Burden-Balance Analysis
Run targeted fail-fast unit tests in ephemeral temporary directories before full regression.

## 6. Red-Green-Refactor TDD Plan
Write failing Red tests first, implement minimal Green production code, and refactor cleanly.

## 7. Socratic Invariant Audit Table

| Invariant | Probing Socratic Inquiry | Pre-Implementation Verification |
| :--- | :--- | :--- |
| **Hermetic Isolation** | Do tests run inside temporary directories? | Yes, via `tempfile.TemporaryDirectory()`. |

## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward
Consulted `02_archaeology_and_planning.md`, `03_tdd_and_code_quality.md`, and `SCAR-PROC-0160`.
"""


def _load_script_module(name: str, path: str):
  """Loads a script file as an isolated Python module."""
  spec = importlib.util.spec_from_file_location(name, path)
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


def _git(cwd: str, *args: str) -> subprocess.CompletedProcess:
  """Runs a local git command inside cwd."""
  return subprocess.run(
      ["git", *args],
      cwd=cwd,
      capture_output=True,
      text=True,
      check=True,
  )


def _init_git_repo(repo_dir: str, branch: str = "feat/219-test") -> None:
  """Initializes a hermetic local Git repository with one initial commit."""
  _git(repo_dir, "init", "-q")
  _git(repo_dir, "config", "user.email", "test@example.com")
  _git(repo_dir, "config", "user.name", "Makeflow Test")
  _git(repo_dir, "config", "commit.gpgsign", "false")
  _git(repo_dir, "branch", "-M", "main")
  readme = os.path.join(repo_dir, "README.md")
  with open(readme, "w", encoding="utf-8") as f:
    f.write("# Test Repo\n")
  _git(repo_dir, "add", "README.md")
  _git(repo_dir, "commit", "-q", "-m", "chore: initial commit")
  if branch != "main":
    _git(repo_dir, "checkout", "-q", "-b", branch)


def _run_make(
    repo_dir: str, *make_args: str
) -> subprocess.CompletedProcess:
  """Executes GNU Make against .workflow/state/Makefile in repo_dir."""
  mk_path = os.path.join(repo_dir, ".workflow", "state", "Makefile")
  return subprocess.run(
      ["make", "-s", "-f", mk_path, f"PYTHON={sys.executable}", *make_args],
      cwd=repo_dir,
      capture_output=True,
      text=True,
      check=False,
  )


def _assert_make_rc(
    test_case: unittest.TestCase,
    proc: subprocess.CompletedProcess,
    expected_rc: int = 0,
) -> subprocess.CompletedProcess:
  """Asserts a _run_make exit code with stderr and stdout diagnostics (GH-249)."""
  test_case.assertEqual(
      proc.returncode,
      expected_rc,
      f"make {proc.args!r} exited {proc.returncode} (expected {expected_rc})\n"
      f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}",
  )
  return proc


def _write_file(path: str, content: str) -> None:
  """Writes UTF-8 text to path, creating parent directories if needed."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as f:
    f.write(content)


def _write_archaeology_json(
    state_dir: str,
    hosting_mode: str = "GITHUB",
    ticket_id: str = "GH-219",
) -> None:
  """Writes a valid canonical 15_archaeology_receipt.json and rendered .md view."""
  from lib.state_reports import StateReportStore

  res = StateReportStore(state_dir).submit(
      "archaeology",
      {
          "ticket_id": ticket_id,
          "hosting_mode": hosting_mode,
          "subprojects": ["."],
          "belnap_facts": [
              {
                  "claim": "Repository uses Python unittest.",
                  "truth_state": "ESTABLISHED",
                  "evidence": "README.md:1",
              }
          ],
          "testing_strategy": {
              "failure_mechanism": "Workflow state transition defect.",
              "burden_balance": "Hermetic unittest runs in under 100ms.",
              "scenarios": ["Valid transition advances DAG cleanly."],
          },
          "consulted_references": [
              "skills/makeflow/references/02_archaeology_and_planning.md"
          ],
          "applicable_scars": [],
          "notes": "",
      },
  )
  if not res.ok:
    raise AssertionError(f"Failed to seed archaeology fixture: {res.errors}")


def _write_tdd_report_json(
    state_dir: str,
    ticket_id: str = "GH-219",
) -> None:
  """Writes a valid canonical 30_tdd_report.json and rendered .md view."""
  from lib.state_reports import StateReportStore

  res = StateReportStore(state_dir).submit(
      "tdd_report",
      {
          "ticket_id": ticket_id,
          "changed_files": ["feature.py"],
          "test_commands_run": [
              {"command": "python3 -m unittest", "exit_code": 0, "phase": "green"}
          ],
          "applied_scars": [],
          "summary": "Implemented fixture change with green tests.",
      },
  )
  if not res.ok:
    raise AssertionError(f"Failed to seed tdd_report fixture: {res.errors}")


def _write_critic_review_json(
    state_dir: str,
    verdict: str = "APPROVED",
    blocker_count: int = 0,
    round_num: int = 1,
) -> None:
  """Writes a valid promoted canonical 40_critic_review.json and rendered .md view."""
  from lib.report_renderers import render_critic_review_markdown

  blockers = [
      {
          "id": f"BLOCKER-{idx}",
          "pillar": "Verification",
          "location": "feature.py:1",
          "wound": f"Defect {idx}.",
          "trap": "Missed check.",
          "diagnostic_invariant": "Enforce invariant.",
      }
      for idx in range(1, blocker_count + 1)
  ]
  payload = {
      "round": round_num,
      "verdict": verdict,
      "pillars": {
          "intent": "Scoped diff matches ticket intent cleanly.",
          "verification": "Hermetic unit tests verify behavior cleanly.",
          "architecture": "Changes follow existing module boundaries.",
          "blast_radius": "Sibling callers remain unaffected.",
          "reviewer_defense": "Documentation and error paths stay clear.",
          "immune_defenses": "Defensive validation and clean teardown hold.",
      },
      "blockers": blockers,
      "non_blocking_observations": [],
  }
  _write_file(
      os.path.join(state_dir, "40_critic_review.json"),
      json.dumps(payload, indent=2) + "\n",
  )
  _write_file(
      os.path.join(state_dir, "40_critic_review.md"),
      render_critic_review_markdown(payload),
  )


def _write_bot_triage_json(
    state_dir: str,
    hosting_mode: str = "GITHUB",
    ready_to_land: bool = True,
) -> None:
  """Writes a valid canonical 70_bot_triage.json and rendered .md view."""
  from lib.state_reports import StateReportStore

  res = StateReportStore(state_dir).submit(
      "bot_triage",
      {
          "hosting_mode": hosting_mode,
          "pr_number": 219 if hosting_mode == "GITHUB" else None,
          "ci_status": "PASSING" if ready_to_land else "PENDING",
          "quiescence_satisfied": ready_to_land,
          "checks": [{"name": "local-tests", "status": "PASS", "details": "ok"}],
          "findings": [],
          "ready_to_land": ready_to_land,
      },
  )
  if not res.ok:
    raise AssertionError(f"Failed to seed bot_triage fixture: {res.errors}")


def _lock_approved_tree(repo_dir: str) -> str:
  """Stages tracked files and writes git write-tree to approved_tree.txt."""
  _git(repo_dir, "add", "-A")
  wt = _git(repo_dir, "write-tree").stdout.strip()
  _write_file(
      os.path.join(repo_dir, ".workflow", "state", "approved_tree.txt"),
      wt + "\n",
  )
  return wt


def _append_transcript_step(transcript_path: str, step: dict) -> None:
  """Appends one JSONL step to transcript_path."""
  os.makedirs(os.path.dirname(transcript_path), exist_ok=True)
  with open(transcript_path, "a", encoding="utf-8") as f:
    f.write(json.dumps(step) + "\n")



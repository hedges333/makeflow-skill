#!/usr/bin/env python3
"""Cross-agent compatibility contracts for scar routing, two-tier lifecycle, TDD guard, AST scrubber, and isolation (GH-502)."""

import json
import os
import re
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.candidate import ScarCandidateValidator, split_into_sentences, validate_socratic_probe  # noqa: E402
from tests.cross_agent_helpers import (  # noqa: E402
    CROSS_AGENT_ADAPTER_FILES,
    REPO_ROOT,
    _check_prose_punctuation,
    _check_section_simple_english,
    _extract_agent_frontmatter_tools,
    _extract_markdown_h2_section,
    _extract_markdown_h3_section,
    check_makefile_test_discovery,
    check_polyglot_python_basescript_ast_lint_note,
    check_ref14_section4_polyglot_pointers,
    check_scar_catalog_routing,
    repo_path,
)


def validate_synthetic_scar_catalog_routing():
  """Validates strict table row regex matching for scar catalog routing (GH-59, SCAR-TOOL-0015).

  Verifies:
  1. Negative falsification: check_scar_catalog_routing correctly rejects:
     - Misrouted spoke destination (e.g., SCAR-PROC-0103 pointing to scars/testing.md)
     - Loose unanchored prose citations (not in a Markdown table row)
     - Multi-line separated citations
  2. Positive validation: check_scar_catalog_routing confirms valid table row formatting.
  """
  errors = []

  # 1. Negative Falsification Checks
  mock_misrouted = "| `SCAR-PROC-0103` | Lifecycle | Process | [`scars/testing.md`](./scars/testing.md) |"
  if check_scar_catalog_routing(mock_misrouted, "SCAR-PROC-0103", "process.md"):
    errors.append("check_scar_catalog_routing failed to reject misrouted spoke filename")

  mock_unanchored_prose = "See SCAR-PROC-0103 in scars/process.md for details."
  if check_scar_catalog_routing(mock_unanchored_prose, "SCAR-PROC-0103", "process.md"):
    errors.append("check_scar_catalog_routing failed to reject unanchored prose citation")

  mock_multiline = "| `SCAR-PROC-0103` |\n| scars/process.md |"
  if check_scar_catalog_routing(mock_multiline, "SCAR-PROC-0103", "process.md"):
    errors.append("check_scar_catalog_routing failed to reject multiline separated citation")

  # 2. Positive Verification
  mock_valid = "| `SCAR-PROC-0103` | Lifecycle | Process | [`scars/process.md`](./scars/process.md) |"
  if not check_scar_catalog_routing(mock_valid, "SCAR-PROC-0103", "process.md"):
    errors.append("check_scar_catalog_routing failed to match valid table row")

  return errors


def _check_scar_test_12_section(scar_section, source_rel):
  """Validates SCAR-TEST-0012 Four-Part Anatomy fields and core invariants."""
  sec_errors = []
  for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
    field_match = re.search(
        rf"\*\*{re.escape(field)}\*\*:\s*([^\n]+)", scar_section
    )
    if not field_match or not field_match.group(1).strip():
      sec_errors.append(
          f"{source_rel} SCAR-TEST-0012 missing non-empty '**{field}**:'"
      )
  for invariant in (
      "witness-red",
      "verify-green",
      "30_tdd_receipt.json",
      "forensic_log",
      "verify-citation",
      "UNCOMMITTED_WITNESS_FILE",
      "TRIVIAL_WITNESS_LINE",
  ):
    if invariant not in scar_section:
      sec_errors.append(
          f"{source_rel} SCAR-TEST-0012 missing invariant '{invariant}'"
      )
  return sec_errors


def validate_scar_lifecycle_and_two_tier_discovery(
    catalog_text: str, skill_text: str
) -> list[str]:
  """Validates Two-Tier scar architecture and Target 90 lifecycle rules (GH-93)."""
  errors = []

  # 1a. Tier 1 and Tier 2 definitions in catalog_text
  if "Tier 1" not in catalog_text or "skills/makeflow/references/scars/" not in catalog_text:
    errors.append(
        "09_synthetic_scars_catalog.md must define Tier 1 Core Built-In Scars in"
        " skills/makeflow/references/scars/"
    )
  if "Tier 2" not in catalog_text or ".workflow/scars/" not in catalog_text:
    errors.append(
        "09_synthetic_scars_catalog.md must define Tier 2 Project-Local Scars in"
        " .workflow/scars/"
    )

  # 1b. Ticket-scoped core scar lifecycle (T15, T20, T30 feature branch, T40) and T90 rule
  for required_stage in ("Target 15", "Target 20", "Target 30", "Target 40", "tdd-worker", "feature branch"):
    if required_stage not in catalog_text:
      errors.append(
          f"09_synthetic_scars_catalog.md must require '{required_stage}' for"
          " ticket-scoped core scars"
      )

  cat_lower = catalog_text.lower()
  if (
      "never creates or modifies core catalog files on `main`" not in cat_lower
      and "never create or modify core catalog files on `main`" not in cat_lower
  ):
    errors.append(
        "09_synthetic_scars_catalog.md must state that Target 90 never creates"
        " or modifies core catalog files on main"
    )
  if ".workflow/history.json" not in catalog_text or ".workflow/history.md" not in catalog_text:
    errors.append(
        "09_synthetic_scars_catalog.md must state that Target 90 records merged"
        " scar IDs in .workflow/history.json and .workflow/history.md"
    )

  # 1c. Prohibit legacy defective instruction to open references/scars/ and append at Target 90
  forbidden_patterns = (
      "open the matching domain spoke in `skills/makeflow/references/scars/`",
      "append the new scar at the end of the file",
      "add the new entry to the master routing table in this index",
  )
  for pat in forbidden_patterns:
    if pat in cat_lower:
      errors.append(
          "09_synthetic_scars_catalog.md must not instruct agents to"
          f" '{pat}' during Target 90 cleanup"
      )

  # 1d. Incidental retrospective lessons in makeflow-skill vs external user projects
  if "makeflow-skill" not in catalog_text or "ticket notes" not in cat_lower:
    errors.append(
        "09_synthetic_scars_catalog.md must explain noting incidental lessons"
        " in ticket notes inside makeflow-skill"
    )
  if ".workflow/scars/scars_registry.db" not in catalog_text:
    errors.append(
        "09_synthetic_scars_catalog.md must explain recording project-specific"
        " lessons in .workflow/scars/scars_registry.db for external projects"
    )

  # 1e. SKILL.md Target 90 clarification
  skill_lower = skill_text.lower()
  if ".workflow/scars/" not in skill_text:
    errors.append(
        "skills/makeflow/SKILL.md must reference .workflow/scars/ at Target 90"
    )
  if (
      "without editing core catalog files on `main`" not in skill_lower
      and "never edit core catalog files on `main`" not in skill_lower
      and "never modify core catalog files on `main`" not in skill_lower
  ):
    errors.append(
        "skills/makeflow/SKILL.md must prohibit editing core catalog files on"
        " main at Target 90"
    )

  return errors


def validate_two_tier_scar_lifecycle_and_discovery() -> list[str]:
  """Runs hermetic unit tests and repository checks for GH-93 scar lifecycle."""
  errors = []

  # 1. Hermetic unit tests for validate_scar_lifecycle_and_two_tier_discovery
  valid_catalog = (
      "Tier 1 Core Built-In Scars live in skills/makeflow/references/scars/.\n"
      "Tier 2 Project-Local Scars live in .workflow/scars/.\n"
      "Scope in Target 15, plan in Target 20, implement with tdd-worker in"
      " Target 30 on a feature branch, and audit in Target 40.\n"
      "Target 90 never creates or modifies core catalog files on `main`.\n"
      "Record merged scar IDs in .workflow/history.json and .workflow/history.md.\n"
      "In makeflow-skill, record incidental lessons in ticket notes.\n"
      "In external projects, record lessons in .workflow/scars/scars_registry.db.\n"
  )
  valid_skill = (
      "At Target 90, record merged scar IDs in .workflow/history.* and"
      " project-local scars in .workflow/scars/ without editing core catalog"
      " files on `main`."
  )
  unit_ok = validate_scar_lifecycle_and_two_tier_discovery(valid_catalog, valid_skill)
  if unit_ok:
    errors.append(f"Hermetic validator rejected valid input: {unit_ok}")

  defective_catalog_legacy = (
      valid_catalog
      + "\nOpen the matching domain spoke in `skills/makeflow/references/scars/`"
      " and append the new scar at the end of the file."
  )
  unit_legacy = validate_scar_lifecycle_and_two_tier_discovery(
      defective_catalog_legacy, valid_skill
  )
  if not unit_legacy:
    errors.append("Hermetic validator failed to reject legacy Target 90 spoke edit instruction")

  defective_catalog_missing_tier2 = "Tier 1 in skills/makeflow/references/scars/ only."
  unit_missing_tier2 = validate_scar_lifecycle_and_two_tier_discovery(
      defective_catalog_missing_tier2, valid_skill
  )
  if not any("Tier 2" in e for e in unit_missing_tier2):
    errors.append("Hermetic validator failed to detect missing Tier 2 definition")

  defective_skill = "At Target 90, record Synthetic Scars and update .workflow/history.json."
  unit_bad_skill = validate_scar_lifecycle_and_two_tier_discovery(
      valid_catalog, defective_skill
  )
  if not unit_bad_skill:
    errors.append("Hermetic validator failed to reject ambiguous SKILL.md Target 90 text")

  # 2. Validate repository 09_synthetic_scars_catalog.md and SKILL.md
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  skill_rel = "skills/makeflow/SKILL.md"
  cat_path = repo_path(cat_rel)
  skill_path = repo_path(skill_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  if not os.path.exists(skill_path):
    errors.append(f"Missing {skill_rel}")
  if os.path.exists(cat_path) and os.path.exists(skill_path):
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    with open(skill_path, "r", encoding="utf-8") as f:
      skill_text = f.read()
    errors.extend(
        validate_scar_lifecycle_and_two_tier_discovery(cat_text, skill_text)
    )

  # 3. Validate 12_request_history_ledger.md
  ledger_rel = "skills/makeflow/references/12_request_history_ledger.md"
  ledger_path = repo_path(ledger_rel)
  if not os.path.exists(ledger_path):
    errors.append(f"Missing {ledger_rel}")
  else:
    with open(ledger_path, "r", encoding="utf-8") as f:
      ledger_text = f.read()
    if ".workflow/scars/" not in ledger_text:
      errors.append(f"{ledger_rel} must reference project-local .workflow/scars/")
    if "merged" not in ledger_text.lower() or "scars_earned" not in ledger_text:
      errors.append(
          f"{ledger_rel} must clarify that scars_earned records merged scar IDs"
          " and project-local scars"
      )

  # 4. Validate Two-Tier Scar Discovery across agents, references, and rules
  discovery_files = (
      "agents/archaeology-worker.md",
      "agents/tdd-worker.md",
      "agents/adversarial-critic.md",
      "skills/makeflow/references/02_archaeology_and_planning.md",
      "skills/makeflow/references/03_tdd_and_code_quality.md",
      "skills/makeflow/references/04_six_pillars_adversarial_review.md",
      "skills/makeflow/references/08_subagent_orchestration.md",
      "rules/AGENTS.md",
  )
  for rel_path in discovery_files:
    full_path = repo_path(rel_path)
    if not os.path.exists(full_path):
      errors.append(f"Missing {rel_path}")
      continue
    with open(full_path, "r", encoding="utf-8") as f:
      content = f.read()
    if "skills/makeflow/references/scars/" not in content:
      errors.append(
          f"{rel_path} must document Tier 1 core scars path"
          " 'skills/makeflow/references/scars/'"
      )
    if ".workflow/scars/" not in content:
      errors.append(
          f"{rel_path} must document Tier 2 project-local scars path"
          " '.workflow/scars/'"
      )

  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if os.path.exists(agents_path):
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_content = f.read()
    if "1.6 Synthetic Scar Creation Lifecycle and Two-Tier Discovery" not in agents_content:
      errors.append(
          f"{agents_rel} must include section '1.6 Synthetic Scar Creation"
          " Lifecycle and Two-Tier Discovery'"
      )

  return errors


def validate_tdd_guard_scar():
  """Validates cryptographically anchored TDD receipts and SCAR-TEST-0012 (GH-53)."""
  errors = []

  testing_spoke_rel = "skills/makeflow/references/scars/testing.md"
  testing_spoke = repo_path(testing_spoke_rel)
  if not os.path.exists(testing_spoke):
    errors.append(f"Missing {testing_spoke_rel}")
  else:
    with open(testing_spoke, "r", encoding="utf-8") as f:
      test_text = f.read()
    if "### SCAR-TEST-0012" not in test_text:
      errors.append(f"{testing_spoke_rel} must document SCAR-TEST-0012")
    else:
      scar_section = (
          test_text.split("### SCAR-TEST-0012")[1].split("### SCAR-")[0]
      )
      errors.extend(_check_scar_test_12_section(scar_section, testing_spoke_rel))

  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_path = repo_path(cat_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  else:
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    if "SCAR-TEST-0012" not in cat_text:
      errors.append(f"{cat_rel} must index SCAR-TEST-0012")
    if not check_scar_catalog_routing(cat_text, "SCAR-TEST-0012", "testing.md"):
      errors.append(f"{cat_rel} must route SCAR-TEST-0012 to scars/testing.md")

  for doc_rel in (
      "skills/makeflow/references/03_tdd_and_code_quality.md",
      "agents/tdd-worker.md",
      "skills/makeflow/SKILL.md",
  ):
    doc_path = repo_path(doc_rel)
    if not os.path.exists(doc_path):
      errors.append(f"Missing {doc_rel}")
    else:
      with open(doc_path, "r", encoding="utf-8") as f:
        doc_text = f.read()
      for req_token in ("SCAR-TEST-0012", "witness-red", "verify-green"):
        if req_token not in doc_text:
          errors.append(f"{doc_rel} must document '{req_token}'")

  mk_rel = "Makefile"
  mk_path = repo_path(mk_rel)
  if not os.path.exists(mk_path):
    errors.append(f"Missing {mk_rel}")
  else:
    with open(mk_path, "r", encoding="utf-8") as f:
      mk_text = f.read()
    errors.extend(check_makefile_test_discovery(mk_text, ("test-tdd-guard",)))

  for script_rel in ("scripts/tdd_guard.py", "lib/guards/tdd_guard.py", "tests/test_tdd_guard.py"):
    script_path = repo_path(script_rel)
    if not os.path.exists(script_path):
      errors.append(f"Missing {script_rel}")

  guard_test_rel = "tests/test_tdd_guard.py"
  guard_test_path = repo_path(guard_test_rel)
  if os.path.exists(guard_test_path):
    with open(guard_test_path, "r", encoding="utf-8") as f:
      gt_text = f.read()
    if "sys.executable" not in gt_text:
      errors.append(
          f"{guard_test_rel} must use sys.executable for child subprocesses"
      )
    if '["python3"' in gt_text or "['python3'" in gt_text:
      errors.append(
          f"{guard_test_rel} must not hardcode 'python3' in subprocess calls"
      )

  tdd_doc_rel = "skills/makeflow/references/03_tdd_and_code_quality.md"
  tdd_doc_path = repo_path(tdd_doc_rel)
  if os.path.exists(tdd_doc_path):
    with open(tdd_doc_path, "r", encoding="utf-8") as f:
      tdd_doc_text = f.read()
    for req_token in ("verify-citation", "UNCOMMITTED_WITNESS_FILE", "TRIVIAL_WITNESS_LINE"):
      if req_token not in tdd_doc_text:
        errors.append(f"{tdd_doc_rel} must document '{req_token}'")

  tdd_guard_py = repo_path("lib/guards/tdd_guard.py")
  if os.path.exists(tdd_guard_py):
    with open(tdd_guard_py, "r", encoding="utf-8") as f:
      guard_code = f.read()
    for req_token in ("verify-citation", "UNCOMMITTED_WITNESS_FILE", "TRIVIAL_WITNESS_LINE"):
      if req_token not in guard_code:
        errors.append(f"lib/guards/tdd_guard.py must implement '{req_token}'")

  # Negative Falsification Checks
  mock_corrupted = "### SCAR-TEST-0012: Receipts\n- **Wound**: Tampered\n"
  corrupted_errs = _check_scar_test_12_section(mock_corrupted, testing_spoke_rel)
  if not any("Permanent Reflex" in e for e in corrupted_errs):
    errors.append(
        "Falsification failed: corrupted SCAR-TEST-0012 should lack Permanent Reflex"
    )
  mock_missing_citation = (
      "### SCAR-TEST-0012: Receipts\n"
      "- **Wound**: Tampered\n"
      "- **Trap**: Trap\n"
      "- **Permanent Reflex**: witness-red verify-green 30_tdd_receipt.json forensic_log\n"
      "- **Socratic Probe**: Probe\n"
  )
  missing_cit_errs = _check_scar_test_12_section(
      mock_missing_citation, testing_spoke_rel
  )
  if not any("verify-citation" in e for e in missing_cit_errs):
    errors.append(
        "Falsification failed: missing verify-citation should be detected"
    )
  if not any("UNCOMMITTED_WITNESS_FILE" in e for e in missing_cit_errs):
    errors.append(
        "Falsification failed: missing UNCOMMITTED_WITNESS_FILE should be detected"
    )
  if not any("TRIVIAL_WITNESS_LINE" in e for e in missing_cit_errs):
    errors.append(
        "Falsification failed: missing TRIVIAL_WITNESS_LINE should be detected"
    )
  mock_misrouted = (
      "| `SCAR-TEST-0012` | Cryptographically Anchored TDD Receipts | Testing |"
      " [`scars/process.md`](./scars/process.md) |"
  )
  if check_scar_catalog_routing(mock_misrouted, "SCAR-TEST-0012", "testing.md"):
    errors.append(
        "Falsification failed: misrouted SCAR-TEST-0012 catalog row was accepted"
    )

  return errors


def validate_ast_scrubber_scar_ast_01():
  """Validates structural AST scrubber gate and SCAR-AST-0001 (GH-56)."""
  errors = []

  testing_spoke_rel = "skills/makeflow/references/scars/testing.md"
  testing_spoke = repo_path(testing_spoke_rel)
  if not os.path.exists(testing_spoke):
    errors.append(f"Missing {testing_spoke_rel}")
  else:
    with open(testing_spoke, "r", encoding="utf-8") as f:
      test_text = f.read()
    if "### SCAR-AST-0001" not in test_text:
      errors.append(f"{testing_spoke_rel} must document SCAR-AST-0001")
    else:
      scar_section = (
          test_text.split("### SCAR-AST-0001")[1].split("### SCAR-")[0]
      )
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        if f"**{field}**:" not in scar_section:
          errors.append(f"{testing_spoke_rel} SCAR-AST-0001 missing '**{field}**:'")
    table_match = re.search(
        r"## Scars in this Category.*?(?=\n###|\Z)", test_text, re.DOTALL
    )
    table_section = table_match.group(0) if table_match else ""
    if "SCAR-AST-0001" not in table_section:
      errors.append(f"{testing_spoke_rel} category table must list SCAR-AST-0001")

  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_path = repo_path(cat_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  else:
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    if "SCAR-AST-0001" not in cat_text:
      errors.append(f"{cat_rel} must index SCAR-AST-0001")
    if not check_scar_catalog_routing(cat_text, "SCAR-AST-0001", "testing.md"):
      errors.append(f"{cat_rel} must route SCAR-AST-0001 to scars/testing.md")

  mk_rel = "Makefile"
  mk_path = repo_path(mk_rel)
  if not os.path.exists(mk_path):
    errors.append(f"Missing {mk_rel}")
  else:
    with open(mk_path, "r", encoding="utf-8") as f:
      mk_text = f.read()
    if "ast-lint:" not in mk_text:
      errors.append(f"{mk_rel} must define 'ast-lint:' target")
    if "test-static:" not in mk_text:
      errors.append(f"{mk_rel} must define 'test-static:' target")
    else:
      ts_block = mk_text.split("test-static:", 1)[1].split("\n\n", 1)[0]
      ts_header = ts_block.split("\n", 1)[0]
      has_ast_prereq = "ast-lint" in ts_header
      has_unified_runner = (
          "run-test-static" in ts_block and "--profile repo" in ts_block
      )
      if not (has_ast_prereq or has_unified_runner):
        errors.append(
            f"{mk_rel} 'test-static:' must list 'ast-lint' prerequisite or invoke 'run-test-static --profile repo'"
        )
    errors.extend(check_makefile_test_discovery(mk_text, ("test-ast-scrub",)))
    ast_lint_block = (
        mk_text.split("ast-lint:")[1].split("\n\n")[0]
        if "ast-lint:" in mk_text
        else ""
    )
    for expected_dir_tok in ("LIB_DIR", "SCRIPTS_DIR", "MCP_DIR", "TESTS_DIR"):
      if expected_dir_tok not in ast_lint_block:
        errors.append(f"{mk_rel} 'ast-lint:' must scrub $({expected_dir_tok})")

  gates_rel = "lib/gates/state_makefile.py"
  gates_path = repo_path(gates_rel)
  if not os.path.exists(gates_path):
    errors.append(f"Missing {gates_rel}")
  else:
    with open(gates_path, "r", encoding="utf-8") as f:
      gates_text = f.read()
    if "ast-lint:" not in gates_text:
      errors.append(f"{gates_rel} _init_makefile must include 'ast-lint:'")
    if "SRC_DIR ?=" not in gates_text:
      errors.append(
          f"{gates_rel} generate_state_makefile must declare 'SRC_DIR ?='"
      )
    if "ast-lint:" in gates_text:
      ast_lint_gen_block = gates_text.split("ast-lint:", 1)[1].split("\n  )", 1)[0]
      for required_tok in (
          "--repo-root",
          '--src-dir "$(SRC_DIR)"',
          "--strict",
      ):
        if required_tok not in ast_lint_gen_block:
          errors.append(
              f"{gates_rel} generate_state_makefile ast-lint must include '{required_tok}'"
          )
    for legacy_dir in ("lib", "scripts", "mcp", "tests"):
      if f"--src-dir {legacy_dir} --strict" in gates_text:
        errors.append(
            f"{gates_rel} generate_state_makefile ast-lint must not hardcode '--src-dir {legacy_dir} --strict'"
        )

  py_guide_rel = "skills/makeflow/references/polyglot/python.md"
  py_guide_path = repo_path(py_guide_rel)
  if not os.path.exists(py_guide_path):
    errors.append(f"Missing {py_guide_rel}")
  else:
    with open(py_guide_path, "r", encoding="utf-8") as f:
      py_guide_text = f.read()
    errors.extend(check_polyglot_python_basescript_ast_lint_note(py_guide_text))

  ref14_rel = "skills/makeflow/references/14_design_patterns_and_architecture.md"
  ref14_path = repo_path(ref14_rel)
  if not os.path.exists(ref14_path):
    errors.append(f"Missing {ref14_rel}")
  else:
    with open(ref14_path, "r", encoding="utf-8") as f:
      ref14_text = f.read()
    errors.extend(check_ref14_section4_polyglot_pointers(ref14_text))

  for script_rel in ("scripts/ast_scrub.py", "lib/guards/ast_scrub.py", "tests/test_ast_scrub.py"):
    script_path = repo_path(script_rel)
    if not os.path.exists(script_path):
      errors.append(f"Missing {script_rel}")

  # Negative Falsification
  mock_misrouted = (
      "| `SCAR-AST-0001` | Structural AST Anti-Shortcut Scrubbing Gate | Testing |"
      " [`scars/process.md`](./scars/process.md) |"
  )
  if check_scar_catalog_routing(mock_misrouted, "SCAR-AST-0001", "testing.md"):
    errors.append(
        "Falsification failed: misrouted SCAR-AST-0001 catalog row was accepted"
    )

  return errors


def check_optional_circuit_breaker_catalog(catalog_text):
  errs = []
  if "Circuit Breaker" not in catalog_text:
    errs.append("Catalog must mention Circuit Breaker")
  if "optional" not in catalog_text.lower():
    errs.append("Catalog must state Circuit Breaker is optional")
  if "halt" not in catalog_text.lower() and "stop" not in catalog_text.lower():
    errs.append("Catalog must describe Circuit Breaker as a halt or stop mechanism")
  return errs


def check_scar_has_circuit_breaker(spoke_text, scar_id):
  errs = []
  blocks = re.split(r"(?m)(?=^###\s+SCAR-)", spoke_text)
  found = False
  for b in blocks:
    if not b.startswith("### SCAR-"):
      continue
    sid = b.split("\n")[0].split(":")[0].replace("###", "").strip()
    if sid == scar_id:
      found = True
      cb_match = re.search(r"\*\*Circuit Breaker\*\*:[ \t]*([^\n\r]+)", b)
      if not cb_match or not cb_match.group(1).strip():
        errs.append(f"{scar_id} missing non-empty '**Circuit Breaker**:'")
      break
  if not found:
    errs.append(f"{scar_id} not found in spoke text")
  return errs


def validate_optional_circuit_breaker_invariants():
  """Validates optional Circuit Breaker format in catalog and backported scars (GH-120)."""
  errors = []

  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_path = repo_path(cat_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  else:
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    errors.extend(check_optional_circuit_breaker_catalog(cat_text))

  proc_rel = "skills/makeflow/references/scars/process.md"
  proc_path = repo_path(proc_rel)
  if not os.path.exists(proc_path):
    errors.append(f"Missing {proc_rel}")
  else:
    with open(proc_path, "r", encoding="utf-8") as f:
      proc_text = f.read()
    errors.extend(check_scar_has_circuit_breaker(proc_text, "SCAR-PROC-0108"))

  hci_rel = "skills/makeflow/references/scars/tooling_and_hci.md"
  hci_path = repo_path(hci_rel)
  if not os.path.exists(hci_path):
    errors.append(f"Missing {hci_rel}")
  else:
    with open(hci_path, "r", encoding="utf-8") as f:
      hci_text = f.read()
    errors.extend(check_scar_has_circuit_breaker(hci_text, "SCAR-HCI-0008"))

  # General schema invariant: across ALL spoke files, whenever Circuit Breaker is present,
  # it must be non-empty and well-formed.
  scars_dir = repo_path("skills/makeflow/references/scars")
  for fname in os.listdir(scars_dir):
    if not fname.endswith(".md"):
      continue
    spoke_path = os.path.join(scars_dir, fname)
    with open(spoke_path, "r", encoding="utf-8") as f:
      content = f.read()
    blocks = re.split(r"(?m)(?=^###\s+SCAR-)", content)
    for b in blocks:
      if not b.startswith("### SCAR-") or "**Circuit Breaker**:" not in b:
        continue
      sid = b.split("\n")[0].split(":")[0].replace("###", "").strip()
      cb_match = re.search(r"\*\*Circuit Breaker\*\*:[ \t]*([^\n\r]+)", b)
      if not cb_match or not cb_match.group(1).strip():
        errors.append(f"{fname} {sid} has empty or malformed '**Circuit Breaker**:'")

  # Negative falsification tests
  bad_catalog = "# 09. Synthetic Scars\n4. Four-Part Anatomy: Wound, Trap, Reflex, Probe."
  if not check_optional_circuit_breaker_catalog(bad_catalog):
    errors.append("Negative falsification failed: catalog missing Circuit Breaker was not rejected")

  bad_spoke = "### SCAR-PROC-0108: Test\n- **Wound**: W\n- **Trap**: T\n- **Permanent Reflex**: R\n- **Socratic Probe**: P\n"
  if not check_scar_has_circuit_breaker(bad_spoke, "SCAR-PROC-0108"):
    errors.append("Negative falsification failed: scar missing Circuit Breaker was not rejected")

  bad_empty_cb = "### SCAR-TEST-99: Test\n- **Circuit Breaker**:\n- **Wound**: W\n"
  if not check_scar_has_circuit_breaker(bad_empty_cb, "SCAR-TEST-99"):
    errors.append("Negative falsification failed: empty Circuit Breaker was not rejected")

  return errors


TARGET_30_REGRESSION_GATE_FILES = (
    "default_config.json",
    ".workflow/config.json.example",
    "agents/tdd-worker.md",
    "agents/adversarial-critic.md",
    "skills/makeflow/SKILL.md",
    "skills/makeflow/references/03_tdd_and_code_quality.md",
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "skills/makeflow/references/05_pre_commit_hygiene.md",
    "skills/makeflow/references/08_subagent_orchestration.md",
    "skills/makeflow/references/13_configuration_and_user_preferences.md",
    "rules/AGENTS.md",
    *CROSS_AGENT_ADAPTER_FILES,
)


def check_target_30_regression_gate_invariants(
    repo_files: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-233 Target 30 full regression gate invariants across configs, docs, and adapters."""
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if repo_files is not None:
    files_map = dict(repo_files)
  else:
    for rel in TARGET_30_REGRESSION_GATE_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  for rel in TARGET_30_REGRESSION_GATE_FILES:
    if rel not in files_map:
      if f"Missing {rel}" not in errs:
        errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. Config defaults and schema parity
  for cfg_rel in ("default_config.json", ".workflow/config.json.example"):
    try:
      cfg = json.loads(files_map[cfg_rel])
    except json.JSONDecodeError as exc:
      errs.append(f"{cfg_rel} is invalid JSON: {exc}")
      continue
    rev = cfg.get("review")
    if not isinstance(rev, dict) or rev.get("allowCriticHermeticTests") is not False:
      errs.append(
          f"{cfg_rel} must set review.allowCriticHermeticTests to false"
      )
    testing = cfg.get("testing")
    if not isinstance(testing, dict):
      errs.append(f"{cfg_rel} must define testing configuration object")
    else:
      if testing.get("regressionCommand") != "":
        errs.append(f"{cfg_rel} must set testing.regressionCommand to empty string")
      if testing.get("regressionTimeoutSeconds") != 300:
        errs.append(f"{cfg_rel} must set testing.regressionTimeoutSeconds to 300")

  # 2. Agent definitions
  for tok in ("verify-regression", "30_regression_receipt.json"):
    if tok not in files_map["agents/tdd-worker.md"]:
      errs.append(f"agents/tdd-worker.md must reference '{tok}'")
  for tok in ("30_regression_receipt.json", "review.allowCriticHermeticTests"):
    if tok not in files_map["agents/adversarial-critic.md"]:
      errs.append(f"agents/adversarial-critic.md must reference '{tok}'")

  # 3. SKILL.md budget and DAG wiring
  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  skill_bytes = len(skill_text.encode("utf-8"))
  if skill_bytes > 24576:
    errs.append(f"{skill_rel} exceeds 24576-byte budget ({skill_bytes} bytes)")
  for tok in (
      "adversarial-review: check-approved-tree check-regression",
      "verify-regression",
      "30_regression_receipt.json",
  ):
    if tok not in skill_text:
      errs.append(f"{skill_rel} must reference '{tok}'")

  # 4. Reference manuals
  manual_tokens = {
      "skills/makeflow/references/03_tdd_and_code_quality.md": (
          "verify-regression",
          "30_regression_receipt.json",
          "lib/guards/regression_gate.py",
      ),
      "skills/makeflow/references/04_six_pillars_adversarial_review.md": (
          "verify-regression",
          "30_regression_receipt.json",
          "review.allowCriticHermeticTests",
      ),
      "skills/makeflow/references/05_pre_commit_hygiene.md": (
          "30_regression_receipt.json",
      ),
      "skills/makeflow/references/08_subagent_orchestration.md": (
          "verify-regression",
          "review.allowCriticHermeticTests",
      ),
      "skills/makeflow/references/13_configuration_and_user_preferences.md": (
          "allowCriticHermeticTests",
          "regressionCommand",
          "regressionTimeoutSeconds",
      ),
  }
  for man_rel, req_tokens in manual_tokens.items():
    for tok in req_tokens:
      if tok not in files_map[man_rel]:
        errs.append(f"{man_rel} must reference '{tok}'")

  # 5. Rules and all cross-agent adapters
  for adapter_rel in (
      "rules/AGENTS.md",
      *CROSS_AGENT_ADAPTER_FILES,
  ):
    for tok in (
        "verify-regression",
        "30_regression_receipt.json",
        "review.allowCriticHermeticTests",
    ):
      if tok not in files_map[adapter_rel]:
        errs.append(f"{adapter_rel} must reference '{tok}'")

  return errs


class TestTarget30RegressionGateInvariants(unittest.TestCase):
  """Regression and negative falsification tests for GH-233 full subproject regression gate."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in TARGET_30_REGRESSION_GATE_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_repo_target30_regression_gate_files_pass(self) -> None:
    self.assertEqual(check_target_30_regression_gate_invariants(), [])

  def test_negative_falsifications_caught(self) -> None:
    base = self._load_base_files()

    # 1. Config default flipped to true or testing block removed
    mut_cfg = dict(base)
    cfg_data = json.loads(mut_cfg["default_config.json"])
    cfg_data["review"]["allowCriticHermeticTests"] = True
    mut_cfg["default_config.json"] = json.dumps(cfg_data)
    errs_cfg = check_target_30_regression_gate_invariants(mut_cfg)
    self.assertTrue(
        any("allowCriticHermeticTests" in e for e in errs_cfg),
        f"Expected allowCriticHermeticTests rejection, got: {errs_cfg}",
    )

    mut_ex = dict(base)
    ex_data = json.loads(mut_ex[".workflow/config.json.example"])
    ex_data.pop("testing", None)
    mut_ex[".workflow/config.json.example"] = json.dumps(ex_data)
    errs_ex = check_target_30_regression_gate_invariants(mut_ex)
    self.assertTrue(
        any("testing" in e for e in errs_ex),
        f"Expected missing testing block rejection, got: {errs_ex}",
    )

    # 2. Dropping check-regression from SKILL.md
    mut_skill = dict(base)
    mut_skill["skills/makeflow/SKILL.md"] = mut_skill[
        "skills/makeflow/SKILL.md"
    ].replace("check-regression", "REMOVED")
    errs_skill = check_target_30_regression_gate_invariants(mut_skill)
    self.assertTrue(
        any("check-regression" in e for e in errs_skill),
        f"Expected SKILL.md check-regression rejection, got: {errs_skill}",
    )

    # 3. Dropping required tokens from agents, rules, and all cross-agent adapters
    for rel in (
        "agents/tdd-worker.md",
        "agents/adversarial-critic.md",
        "rules/AGENTS.md",
        *CROSS_AGENT_ADAPTER_FILES,
    ):
      mut_rel = dict(base)
      mut_rel[rel] = mut_rel[rel].replace("30_regression_receipt.json", "REMOVED")
      errs_rel = check_target_30_regression_gate_invariants(mut_rel)
      self.assertTrue(
          any(rel in e for e in errs_rel),
          f"Expected {rel} rejection, got: {errs_rel}",
      )


TEMPDIR_TEST_ISOLATION_FILES = (
    "skills/makeflow/references/scars/testing.md",
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
    "skills/makeflow/references/04_testing_isolation.md",
    "skills/makeflow/references/polyglot/python.md",
    "agents/tdd-worker.md",
)


def check_tempdir_test_isolation_invariants(
    files_map: dict[str, str] | None = None,
) -> list[str]:
  """Verifies GH-215 SCAR-TEST-0045 and SCAR-TEST-0022 invariants across docs and agents."""
  if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
  from lib.scars.candidate import (
      ScarCandidateValidator,
      count_words_in_sentence,
      mask_code_and_math_spans,
      split_into_sentences,
      validate_socratic_probe,
  )

  if files_map is None:
    files_map = {}
    for rel in TEMPDIR_TEST_ISOLATION_FILES:
      full = repo_path(rel)
      if not os.path.isfile(full):
        return [f"Missing required GH-215 file: {rel}"]
      with open(full, "r", encoding="utf-8") as f:
        files_map[rel] = f.read()

  errs: list[str] = []

  def _check_procedural_line_word_limit(
      rel_path: str, line_text: str, label: str, max_words: int = 20
  ) -> None:
    stripped = re.sub(r"^\s*\d+\.\s+", "", line_text.strip())
    masked = mask_code_and_math_spans(stripped)
    for sent in split_into_sentences(masked):
      wc = count_words_in_sentence(sent)
      if wc > max_words:
        errs.append(
            f"{rel_path} {label} exceeds {max_words}-word procedural limit ({wc} words): {sent}"
        )

  def _validate_scar_section(
      rel_path: str, scar_id: str, section_text: str
  ) -> None:
    extracted: dict[str, str] = {}
    req_fields = ("Wound", "Trap", "Permanent Reflex", "Socratic Probe")
    for field in req_fields:
      fm = re.search(rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n\r]+)", section_text)
      val = fm.group(1).strip() if fm else ""
      extracted[field] = val
      if not val:
        errs.append(f"{rel_path} {scar_id} missing non-empty '**{field}**:'")
    cb_match = re.search(r"\*\*Circuit Breaker\*\*:[ \t]*([^\n\r]+)", section_text)
    cb_val = cb_match.group(1).strip() if cb_match else ""
    if all(extracted[f] for f in req_fields):
      candidate = {
          "id": scar_id,
          "raw_wound": extracted["Wound"],
          "wound": extracted["Wound"],
          "raw_trap": extracted["Trap"],
          "trap": extracted["Trap"],
          "raw_circuit_breaker": cb_val,
          "circuit_breaker": cb_val,
          "raw_reflex": extracted["Permanent Reflex"],
          "reflex": extracted["Permanent Reflex"],
          "socratic_probe": extracted["Socratic Probe"],
      }
      errs.extend(ScarCandidateValidator().validate(candidate))
      errs.extend(
          validate_socratic_probe(extracted["Socratic Probe"], scar_id=scar_id)
      )
      probe_sents = split_into_sentences(extracted["Socratic Probe"])
      if not (1 <= len(probe_sents) <= 3):
        errs.append(
            f"{rel_path} {scar_id} Socratic Probe must contain 1-3 '?' sentences, found {len(probe_sents)}"
        )

  # 1. skills/makeflow/references/scars/testing.md
  test_rel = "skills/makeflow/references/scars/testing.md"
  t_text = files_map[test_rel]
  r44 = re.search(r"(?m)^\|\s*`SCAR-TEST-0044`\s*\|", t_text)
  r45 = re.search(r"(?m)^\|\s*`SCAR-TEST-0045`\s*\|", t_text)
  if not (r44 and r45 and r44.start() < r45.start()):
    errs.append(f"{test_rel} summary table must list SCAR-TEST-0045 after SCAR-TEST-0044")

  m44 = re.search(r"(?m)^###\s+SCAR-TEST-0044:", t_text)
  m45 = re.search(r"(?m)^###\s+SCAR-TEST-0045:", t_text)
  if not (m44 and m45 and m44.start() < m45.start()):
    errs.append(f"{test_rel} must place '### SCAR-TEST-0045:' after '### SCAR-TEST-0044:'")
  else:
    sec45 = t_text[m45.start() :].split("\n### SCAR-")[0]
    for tok in ("tempfile.TemporaryDirectory()", "t.TempDir()", "TempDir", "mktemp -d", "trap"):
      if tok not in sec45:
        errs.append(f"{test_rel} SCAR-TEST-0045 missing multi-language helper token '{tok}'")
    _validate_scar_section(test_rel, "SCAR-TEST-0045", sec45)

  m22 = re.search(r"(?m)^###\s+SCAR-TEST-0022:", t_text)
  if not m22:
    errs.append(f"{test_rel} missing '### SCAR-TEST-0022:'")
  else:
    sec22 = t_text[m22.start() :].split("\n### SCAR-")[0]
    if "./tests/" not in sec22:
      errs.append(f"{test_rel} SCAR-TEST-0022 must direct placing tests under './tests/'")
    if "behavioral" not in sec22.lower():
      errs.append(f"{test_rel} SCAR-TEST-0022 must mandate behavioral domain naming")
    _validate_scar_section(test_rel, "SCAR-TEST-0022", sec22)

  # 2. skills/makeflow/references/09_synthetic_scars_catalog.md
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_text = files_map[cat_rel]
  if not check_scar_catalog_routing(cat_text, "SCAR-TEST-0045", "testing.md"):
    errs.append(
        f"{cat_rel} Master Routing Table must strictly route SCAR-TEST-0045 to scars/testing.md"
    )
  c44 = re.search(r"(?m)^\|\s*`SCAR-TEST-0044`\s*\|", cat_text)
  c45 = re.search(r"(?m)^\|\s*`SCAR-TEST-0045`\s*\|", cat_text)
  if not (c44 and c45 and c44.start() < c45.start()):
    errs.append(f"{cat_rel} must place SCAR-TEST-0045 monotonically after SCAR-TEST-0044")

  # 3. skills/makeflow/references/04_testing_isolation.md
  iso_rel = "skills/makeflow/references/04_testing_isolation.md"
  iso_text = files_map[iso_rel]
  for tok in ("SCAR-TEST-0045", "SCAR-TEST-0022", "tempfile.TemporaryDirectory()", "mkdtemp", "NamedTemporaryFile", "./tests/"):
    if tok not in iso_text:
      errs.append(f"{iso_rel} missing required GH-215 token '{tok}'")
  errs.extend(_check_prose_punctuation(iso_rel, iso_text))
  for raw_line in iso_text.splitlines():
    if "SCAR-TEST-0045" in raw_line or "SCAR-TEST-0022" in raw_line:
      if re.match(r"^\s*\d+\.\s+", raw_line):
        _check_procedural_line_word_limit(iso_rel, raw_line, "GH-215 list item")

  # 4. skills/makeflow/references/polyglot/python.md
  py_rel = "skills/makeflow/references/polyglot/python.md"
  py_text = files_map[py_rel]
  for tok in ("SCAR-TEST-0045", "SCAR-TEST-0022", "tempfile.TemporaryDirectory()"):
    if tok not in py_text:
      errs.append(f"{py_rel} missing required GH-215 token '{tok}'")
  errs.extend(_check_prose_punctuation(py_rel, py_text))

  # 5. agents/tdd-worker.md
  tdd_rel = "agents/tdd-worker.md"
  tdd_text = files_map[tdd_rel]
  for tok in ("SCAR-TEST-0045", "SCAR-TEST-0022"):
    if tok not in tdd_text:
      errs.append(f"{tdd_rel} missing required GH-215 token '{tok}'")
  errs.extend(_check_prose_punctuation(tdd_rel, tdd_text))
  for raw_line in tdd_text.splitlines():
    if "SCAR-TEST-0045" in raw_line:
      _check_procedural_line_word_limit(tdd_rel, raw_line, "Rule 15")

  return errs


class TestTempDirTestIsolationInvariants(unittest.TestCase):
  """Contract tests for GH-215 SCAR-TEST-0045 and SCAR-TEST-0022 docs and agents."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in TEMPDIR_TEST_ISOLATION_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_repo_tempdir_isolation_invariants_pass(self) -> None:
    self.assertEqual(check_tempdir_test_isolation_invariants(), [])

  def test_negative_falsifications_caught(self) -> None:
    base = self._load_base_files()

    # 1. testing.md: drop SCAR-TEST-0045 helper token, break SCAR-TEST-0022 ./tests/, invalid Socratic Probe
    test_rel = "skills/makeflow/references/scars/testing.md"
    mut_45 = dict(base)
    mut_45[test_rel] = mut_45[test_rel].replace("t.TempDir()", "REMOVED")
    self.assertTrue(
        any("t.TempDir()" in e for e in check_tempdir_test_isolation_invariants(mut_45)),
        "Expected missing t.TempDir() rejection in testing.md",
    )

    mut_22 = dict(base)
    mut_22[test_rel] = mut_22[test_rel].replace("./tests/", "REMOVED")
    self.assertTrue(
        any("./tests/" in e for e in check_tempdir_test_isolation_invariants(mut_22)),
        "Expected missing ./tests/ rejection in SCAR-TEST-0022",
    )

    mut_22_probe = dict(base)
    mut_22_probe[test_rel] = mut_22_probe[test_rel].replace(
        "Does this test live in the test directory with a behavioral domain name and a permanent ticket docstring?",
        "This probe has no question mark.",
    )
    self.assertTrue(
        any("SCAR-TEST-0022" in e and "?" in e for e in check_tempdir_test_isolation_invariants(mut_22_probe)),
        "Expected invalid SCAR-TEST-0022 Socratic Probe rejection",
    )

    # 2. 09_synthetic_scars_catalog.md: break routing / monotonicity
    cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
    mut_cat = dict(base)
    mut_cat[cat_rel] = mut_cat[cat_rel].replace("SCAR-TEST-0045", "SCAR-TEST-99")
    self.assertTrue(
        any(cat_rel in e for e in check_tempdir_test_isolation_invariants(mut_cat)),
        "Expected catalog routing rejection for SCAR-TEST-0045",
    )

    # 3. 04_testing_isolation.md: missing token and >20-word procedural line
    iso_rel = "skills/makeflow/references/04_testing_isolation.md"
    mut_iso = dict(base)
    mut_iso[iso_rel] = mut_iso[iso_rel].replace("NamedTemporaryFile", "REMOVED")
    self.assertTrue(
        any(iso_rel in e for e in check_tempdir_test_isolation_invariants(mut_iso)),
        "Expected 04_testing_isolation.md token rejection",
    )
    mut_iso_long = dict(base)
    mut_iso_long[iso_rel] = mut_iso_long[iso_rel] + (
        "\n4. Extra rule (`SCAR-TEST-0045`): Write one single extremely verbose procedural"
        " instruction sentence that deliberately exceeds the twenty word technical"
        " English limit right now.\n"
    )
    self.assertTrue(
        any("20-word procedural limit" in e for e in check_tempdir_test_isolation_invariants(mut_iso_long)),
        "Expected 04_testing_isolation.md 20-word procedural rejection",
    )

    # 4. polyglot/python.md: missing SCAR-TEST-0022 token
    py_rel = "skills/makeflow/references/polyglot/python.md"
    mut_py = dict(base)
    mut_py[py_rel] = mut_py[py_rel].replace("SCAR-TEST-0022", "REMOVED")
    self.assertTrue(
        any(py_rel in e for e in check_tempdir_test_isolation_invariants(mut_py)),
        "Expected polyglot/python.md token rejection",
    )

    # 5. agents/tdd-worker.md: missing SCAR-TEST-0045 token
    tdd_rel = "agents/tdd-worker.md"
    mut_tdd = dict(base)
    mut_tdd[tdd_rel] = mut_tdd[tdd_rel].replace("SCAR-TEST-0045", "REMOVED")
    self.assertTrue(
        any(tdd_rel in e for e in check_tempdir_test_isolation_invariants(mut_tdd)),
        "Expected agents/tdd-worker.md token rejection",
    )


EARLY_DESIGN_AND_SCAR_FILES = (
    "skills/makeflow/SKILL.md",
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/14_design_patterns_and_architecture.md",
    "skills/makeflow/references/03_tdd_and_code_quality.md",
    "skills/makeflow/references/08_subagent_orchestration.md",
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
    "agents/archaeology-worker.md",
    "agents/tdd-worker.md",
    "rules/AGENTS.md",
)


def check_early_design_and_scar_contract(
    files_by_relpath: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-252 Target 15/20/30 OO patterns, cohesion, TDD, and two-query scar contracts."""
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if files_by_relpath is not None:
    files_map = dict(files_by_relpath)
  else:
    for rel in EARLY_DESIGN_AND_SCAR_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  for rel in EARLY_DESIGN_AND_SCAR_FILES:
    if rel not in files_map and f"Missing {rel}" not in errs:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. skills/makeflow/SKILL.md: byte cap + anchored Target 15, Target 20, Target 30 sections
  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  if len(skill_text.encode("utf-8")) > 24576:
    errs.append(
        f"{skill_rel} exceeds 24,576-byte budget ({len(skill_text.encode('utf-8'))} bytes)"
    )

  t15_sec = _extract_markdown_h3_section(skill_text, "### Target 15:")
  if not t15_sec:
    errs.append(f"{skill_rel} missing '### Target 15:' section")
  else:
    for tok in (
        "references/14",
        "references/09",
        "references/08",
        "cohesion",
        "workflow_query_scars",
        "universal",
        "excludeCategories",
        "WORKFLOW",
    ):
      if tok.lower() not in t15_sec.lower():
        errs.append(f"{skill_rel} Target 15 must document '{tok}'")
    if "oo " not in t15_sec.lower() and "design pattern" not in t15_sec.lower():
      errs.append(f"{skill_rel} Target 15 must require OO or design pattern discovery")
    errs.extend(_check_section_simple_english(f"{skill_rel} [Target 15]", t15_sec))

  t20_sec = _extract_markdown_h3_section(skill_text, "### Target 20:")
  if not t20_sec:
    errs.append(f"{skill_rel} missing '### Target 20:' section")
  else:
    for tok in (
        "references/14",
        "references/03",
        "references/04_testing_isolation.md",
        "references/09",
        "cohesion",
        "red-green",
        "workflow_query_scars",
        'workflowPhase: "Target 20: plan"',
        "universal",
        "excludeCategories",
        "WORKFLOW",
        "socratic probe",
    ):
      if tok.lower() not in t20_sec.lower():
        errs.append(f"{skill_rel} Target 20 must document '{tok}'")
    if "oo " not in t20_sec.lower() and "design pattern" not in t20_sec.lower():
      errs.append(f"{skill_rel} Target 20 must require OO or design pattern evaluation")
    errs.extend(_check_section_simple_english(f"{skill_rel} [Target 20]", t20_sec))

  t30_sec = _extract_markdown_h3_section(skill_text, "### Target 30:")
  if not t30_sec:
    errs.append(f"{skill_rel} missing '### Target 30:' section")
  else:
    for tok in (
        "references/03",
        "references/04_testing_isolation.md",
        "references/08",
        "references/09",
        "references/10",
        "references/14",
        "20_plan.md",
        "workflow_query_scars",
        'workflowPhase: "Target 30: tdd"',
        "excludeCategories",
        "WORKFLOW",
        "refreshLoaded: true",
    ):
      if tok.lower() not in t30_sec.lower():
        errs.append(f"{skill_rel} Target 30 must document '{tok}'")
    errs.extend(_check_section_simple_english(f"{skill_rel} [Target 30]", t30_sec))

  # 2. skills/makeflow/references/02_archaeology_and_planning.md
  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_text = files_map[r02_rel]
  r02_sec1 = _extract_markdown_h2_section(r02_text, "## 1. Target 15")
  if not r02_sec1:
    errs.append(f"{r02_rel} missing '## 1. Target 15' section")
  else:
    for tok in (
        "14_design_patterns_and_architecture.md",
        "09_synthetic_scars_catalog.md",
        "04_testing_isolation.md",
        "10_security_and_data_isolation.md",
        "11_polyglot_monorepos.md",
        "cohesion",
        "skills/makeflow/references/",
        "workflow_query_scars",
        'workflowPhase: "Target 15: archaeology"',
        'language: "universal"',
        'excludeCategories: ["WORKFLOW"]',
    ):
      if tok not in r02_sec1:
        errs.append(f"{r02_rel} Section 1 must document '{tok}'")
    if "oo " not in r02_sec1.lower() and "object-oriented" not in r02_sec1.lower():
      errs.append(f"{r02_rel} Section 1 must require auditing sibling OO patterns")
    errs.extend(_check_section_simple_english(f"{r02_rel} [Section 1]", r02_sec1))

  r02_s21 = _extract_markdown_h3_section(
      r02_text, "### 2.1 Socratic Pre-Planning Deliberation"
  )
  if not r02_s21:
    errs.append(f"{r02_rel} missing '### 2.1 Socratic Pre-Planning Deliberation'")
  else:
    for tok in (
        "14_design_patterns_and_architecture.md",
        "03_tdd_and_code_quality.md",
        "04_testing_isolation.md",
        "Red-Green-Refactor",
        "cohesion",
        "skills/makeflow/references/",
        'workflowPhase: "Target 20: plan"',
        'language: "universal"',
        'excludeCategories: ["WORKFLOW"]',
    ):
      if tok not in r02_s21:
        errs.append(f"{r02_rel} Section 2.1 must document '{tok}'")
    errs.extend(_check_section_simple_english(f"{r02_rel} [Section 2.1]", r02_s21))

  r02_s22 = _extract_markdown_h3_section(
      r02_text, "### 2.2 Socratic Invariant Audit Table"
  )
  if not r02_s22:
    errs.append(f"{r02_rel} missing '### 2.2 Socratic Invariant Audit Table'")
  else:
    for row_tok in (
        "| **Red-Green-Refactor TDD Methodology** |",
        "| **OO Design Patterns and Module Cohesion** |",
        "| **Available Reference Manuals and Scar Carry-Forward** |",
    ):
      if row_tok not in r02_s22:
        errs.append(
            f"{r02_rel} Section 2.2 Socratic Invariant Audit Table missing row '{row_tok}'"
        )
    errs.extend(_check_section_simple_english(f"{r02_rel} [Section 2.2]", r02_s22))

  r02_s23 = _extract_markdown_h3_section(r02_text, "### 2.3 Required Plan Disclosures")
  if not r02_s23:
    errs.append(f"{r02_rel} missing '### 2.3 Required Plan Disclosures'")
  else:
    if "seven items" in r02_s23.lower():
      errs.append(f"{r02_rel} Section 2.3 must fix stale 'seven items' count")
    for tok in (
        "14_design_patterns_and_architecture.md",
        "03_tdd_and_code_quality.md",
        "04_testing_isolation.md",
        "Red-Green-Refactor",
        "cohesion",
        "Socratic probes",
        "tdd-worker",
        "20_plan.md",
    ):
      if tok not in r02_s23:
        errs.append(f"{r02_rel} Section 2.3 must document '{tok}'")
    errs.extend(_check_section_simple_english(f"{r02_rel} [Section 2.3]", r02_s23))

  # 3. skills/makeflow/references/14_design_patterns_and_architecture.md
  r14_rel = "skills/makeflow/references/14_design_patterns_and_architecture.md"
  r14_text = files_map[r14_rel]
  r14_header = r14_text.split("\n## ", 1)[0]
  for phase_tok in ("Target 15", "Target 20", "Target 30", "Target 40"):
    if phase_tok not in r14_header:
      errs.append(f"{r14_rel} scope header must cover '{phase_tok}'")
  if "for Target 30 implementation and Target 40 review" in r14_header:
    errs.append(
        f"{r14_rel} scope header must not restrict scope to Target 30 and Target 40"
    )
  errs.extend(_check_section_simple_english(f"{r14_rel} [Header]", r14_header))

  r14_cohesion = _extract_markdown_h2_section(
      r14_text, "Module Size and Cohesion Boundaries"
  )
  if not r14_cohesion:
    errs.append(
        f"{r14_rel} missing '## ... Module Size and Cohesion Boundaries' section"
    )
  else:
    for tok in ("cohesion", "SCAR-ARCH-0008", "decomposition"):
      if tok.lower() not in r14_cohesion.lower():
        errs.append(f"{r14_rel} Module Size and Cohesion section must document '{tok}'")
    errs.extend(
        _check_section_simple_english(f"{r14_rel} [Cohesion]", r14_cohesion)
    )

  # 4. skills/makeflow/references/03_tdd_and_code_quality.md
  r03_rel = "skills/makeflow/references/03_tdd_and_code_quality.md"
  r03_sec1 = _extract_markdown_h2_section(
      files_map[r03_rel], "## 1. Review Before Edit"
  )
  if not r03_sec1:
    errs.append(f"{r03_rel} missing '## 1. Review Before Edit' section")
  else:
    for tok in (
        "20_plan.md",
        "04_testing_isolation.md",
        "09_synthetic_scars_catalog.md",
        "10_security_and_data_isolation.md",
        "14_design_patterns_and_architecture.md",
        "cohesion",
        'workflowPhase: "Target 30: tdd"',
        'language: "universal"',
        'excludeCategories: ["WORKFLOW"]',
        "refreshLoaded: true",
    ):
      if tok not in r03_sec1:
        errs.append(f"{r03_rel} Section 1 must document '{tok}'")
    errs.extend(_check_section_simple_english(f"{r03_rel} [Section 1]", r03_sec1))

  # 5. skills/makeflow/references/08_subagent_orchestration.md
  r08_rel = "skills/makeflow/references/08_subagent_orchestration.md"
  r08_sec5 = _extract_markdown_h2_section(
      files_map[r08_rel], "## 5. Socratic Subagent Delegation Protocol"
  )
  if not r08_sec5:
    errs.append(f"{r08_rel} missing '## 5. Socratic Subagent Delegation Protocol'")
  else:
    m_aw = re.search(
        r"(?ms)^1\.\s+\*\*`archaeology-worker`.*?(?=^2\.\s+\*\*`tdd-worker`|\Z)",
        r08_sec5,
    )
    if not m_aw:
      errs.append(f"{r08_rel} Section 5 missing item 1 for archaeology-worker")
    else:
      aw_dispatch = m_aw.group(0)
      for tok in (
          "SCAR-PROC-0105",
          "skills/makeflow/references/02_archaeology_and_planning.md",
          "skills/makeflow/references/14_design_patterns_and_architecture.md",
          "skills/makeflow/references/09_synthetic_scars_catalog.md",
          "skills/makeflow/references/11_polyglot_monorepos.md",
          'excludeCategories: ["WORKFLOW"]',
      ):
        if tok not in aw_dispatch:
          errs.append(
              f"{r08_rel} Section 5 archaeology-worker dispatch must anchor '{tok}'"
          )

    m_tdd = re.search(
        r"(?ms)^2\.\s+\*\*`tdd-worker`.*?(?=^3\.\s+\*\*`adversarial-critic`|\Z)",
        r08_sec5,
    )
    if not m_tdd:
      errs.append(f"{r08_rel} Section 5 missing item 2 for tdd-worker")
    else:
      tdd_dispatch = m_tdd.group(0)
      for tok in (
          "SCAR-PROC-0105",
          "20_plan.md",
          "skills/makeflow/references/03_tdd_and_code_quality.md",
          "skills/makeflow/references/04_testing_isolation.md",
          "skills/makeflow/references/14_design_patterns_and_architecture.md",
          "skills/makeflow/references/09_synthetic_scars_catalog.md",
          "skills/makeflow/references/polyglot/<lang>.md",
          "Socratic probes",
          'excludeCategories: ["WORKFLOW"]',
          "refreshLoaded: true",
      ):
        if tok not in tdd_dispatch:
          errs.append(
              f"{r08_rel} Section 5 tdd-worker dispatch must anchor '{tok}'"
          )
    errs.extend(_check_section_simple_english(f"{r08_rel} [Section 5]", r08_sec5))

  # 6. skills/makeflow/references/09_synthetic_scars_catalog.md
  r09_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  r09_text = files_map[r09_rel]
  r09_sec1 = _extract_markdown_h2_section(r09_text, "## 1. Hub-and-Spoke")
  if "typescript_node.md" in r09_text:
    errs.append(
        f"{r09_rel} must not contain broken 'typescript_node.md' reference"
    )
  if "typescript_javascript.md" in r09_text:
    errs.append(
        f"{r09_rel} must not contain retired 'typescript_javascript.md' reference"
    )
  if "typescript.md" not in r09_sec1:
    errs.append(f"{r09_rel} Section 1 tree must reference 'typescript.md'")

  r09_playbook = _extract_markdown_h3_section(
      r09_text, "### 4.5 Two-Query MCP Playbook"
  )
  if not r09_playbook:
    errs.append(f"{r09_rel} missing '### 4.5 Two-Query MCP Playbook' section")
  else:
    for tok in (
        'language: "universal"',
        'excludeCategories: ["WORKFLOW"]',
        "scars.queryLimit",
        "refreshLoaded: true",
        "09_synthetic_scars_catalog.md",
    ):
      if tok not in r09_playbook:
        errs.append(f"{r09_rel} Section 4.5 playbook must document '{tok}'")
    errs.extend(
        _check_section_simple_english(f"{r09_rel} [Section 4.5]", r09_playbook)
    )

  # 7. agents/archaeology-worker.md
  aw_rel = "agents/archaeology-worker.md"
  aw_fm, aw_body = _extract_agent_frontmatter_tools(files_map[aw_rel])
  for forbidden_tool in (
      "write_file",
      "edit_file",
      "run_command",
      "call_mcp_tool",
      "list_resources",
      "read_resource",
  ):
    if forbidden_tool in aw_fm:
      errs.append(
          f"{aw_rel} frontmatter tools must not list '{forbidden_tool}' (SCAR-PROC-0106)"
      )
  if "six facts" in aw_body.lower():
    errs.append(f"{aw_rel} must fix stale 'six facts' count")
  for tok in (
      "02_archaeology_and_planning.md",
      "14_design_patterns_and_architecture.md",
      "09_synthetic_scars_catalog.md",
      "11_polyglot_monorepos.md",
      "cohesion",
      'workflowPhase: "Target 15: archaeology"',
      'language: "universal"',
      'excludeCategories: ["WORKFLOW"]',
      "Consulted References and Applicable Scars",
  ):
    if tok not in aw_body:
      errs.append(f"{aw_rel} body must document '{tok}'")
  if "oo " not in aw_body.lower() and "object-oriented" not in aw_body.lower():
    errs.append(f"{aw_rel} body must require auditing sibling OO patterns")
  errs.extend(_check_section_simple_english(aw_rel, aw_body))

  # 8. agents/tdd-worker.md
  tdd_rel = "agents/tdd-worker.md"
  tdd_fm, tdd_body = _extract_agent_frontmatter_tools(files_map[tdd_rel])
  for req_tool in ("write_file", "edit_file", "run_command"):
    if req_tool not in tdd_fm:
      errs.append(f"{tdd_rel} frontmatter tools must keep '{req_tool}'")
  for forbidden_tool in ("call_mcp_tool", "list_resources", "read_resource"):
    if forbidden_tool in tdd_fm:
      errs.append(
          f"{tdd_rel} frontmatter tools must not list '{forbidden_tool}' (SCAR-PROC-0106)"
      )
  for tok in (
      "20_plan.md",
      "03_tdd_and_code_quality.md",
      "04_testing_isolation.md",
      "14_design_patterns_and_architecture.md",
      "09_synthetic_scars_catalog.md",
      "polyglot/<lang>.md",
      "cohesion",
      'workflowPhase: "Target 30: tdd"',
      'language: "universal"',
      'excludeCategories: ["WORKFLOW"]',
      "refreshLoaded: true",
  ):
    if tok not in tdd_body:
      errs.append(f"{tdd_rel} body must document '{tok}'")
  if "scar guardrails" not in tdd_body.lower():
    errs.append(f"{tdd_rel} body must require reporting applied scar guardrails")
  errs.extend(_check_section_simple_english(tdd_rel, tdd_body))

  # 9. rules/AGENTS.md
  agents_rel = "rules/AGENTS.md"
  agents_text = files_map[agents_rel]
  sec_1_1 = _extract_markdown_h3_section(
      agents_text, "### 1.1 Target 20 Plan Artifact Lifecycle"
  )
  if not sec_1_1:
    errs.append(f"{agents_rel} missing '### 1.1 Target 20 Plan Artifact Lifecycle'")
  else:
    for tok in (
        "Red-Green",
        "14_design_patterns_and_architecture.md",
        "cohesion",
        "skills/makeflow/references/",
        'excludeCategories: ["WORKFLOW"]',
    ):
      if tok not in sec_1_1:
        errs.append(f"{agents_rel} Section 1.1 must document '{tok}'")
    errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.1]", sec_1_1))

  sec_1_4 = _extract_markdown_h3_section(
      agents_text, "### 1.4 Explicit Six Pillars Manual Path"
  )
  if not sec_1_4:
    errs.append(f"{agents_rel} missing '### 1.4 Explicit Six Pillars Manual Path'")
  else:
    for tok in (
        "Target 15",
        "Target 30",
        "archaeology-worker",
        "tdd-worker",
        "14_design_patterns_and_architecture.md",
    ):
      if tok not in sec_1_4:
        errs.append(f"{agents_rel} Section 1.4 must document '{tok}'")
    errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.4]", sec_1_4))

  return errs


class TestEarlyDesignPatternsAndScarsContract(unittest.TestCase):
  """Section-anchored contract and negative falsification tests for GH-252."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in EARLY_DESIGN_AND_SCAR_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_live_repo_early_design_and_scar_contract_passes(self) -> None:
    self.assertEqual(check_early_design_and_scar_contract(), [])

  def test_negative_falsification_early_design_and_scar_contract(self) -> None:
    base = self._load_base_files()
    self.assertEqual(check_early_design_and_scar_contract(base), [])

    mutations = (
        ("skills/makeflow/SKILL.md", "references/14", "REMOVED"),
        ("skills/makeflow/SKILL.md", "excludeCategories", "REMOVED"),
        ("skills/makeflow/SKILL.md", "refreshLoaded: true", "REMOVED"),
        (
            "skills/makeflow/references/02_archaeology_and_planning.md",
            "| **Red-Green-Refactor TDD Methodology** |",
            "| **Removed Row** |",
        ),
        (
            "skills/makeflow/references/02_archaeology_and_planning.md",
            "| **OO Design Patterns and Module Cohesion** |",
            "| **Removed Row** |",
        ),
        (
            "skills/makeflow/references/02_archaeology_and_planning.md",
            'excludeCategories: ["WORKFLOW"]',
            "REMOVED",
        ),
        (
            "skills/makeflow/references/14_design_patterns_and_architecture.md",
            "Target 15",
            "Target 99",
        ),
        (
            "skills/makeflow/references/14_design_patterns_and_architecture.md",
            "Module Size and Cohesion Boundaries",
            "Removed Section",
        ),
        (
            "skills/makeflow/references/03_tdd_and_code_quality.md",
            "refreshLoaded: true",
            "REMOVED",
        ),
        (
            "skills/makeflow/references/08_subagent_orchestration.md",
            "skills/makeflow/references/14_design_patterns_and_architecture.md",
            "REMOVED",
        ),
        (
            "skills/makeflow/references/09_synthetic_scars_catalog.md",
            "typescript.md",
            "typescript_node.md",
        ),
        (
            "skills/makeflow/references/09_synthetic_scars_catalog.md",
            "### 4.5 Two-Query MCP Playbook",
            "### 4.5 Removed Playbook",
        ),
        (
            "agents/archaeology-worker.md",
            "Consulted References and Applicable Scars",
            "Removed Section",
        ),
        (
            "agents/tdd-worker.md",
            "04_testing_isolation.md",
            "REMOVED",
        ),
        (
            "rules/AGENTS.md",
            'excludeCategories: ["WORKFLOW"]',
            "REMOVED",
        ),
    )
    for rel, token, repl in mutations:
      with self.subTest(rel=rel, token=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        errs = check_early_design_and_scar_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' mutated in {rel}, got: {errs}",
        )

    # Budget overflow falsification on SKILL.md
    mut_budget = dict(base)
    mut_budget["skills/makeflow/SKILL.md"] = (
        mut_budget["skills/makeflow/SKILL.md"] + ("\n" + "a" * 25000)
    )
    budget_errs = check_early_design_and_scar_contract(mut_budget)
    self.assertTrue(
        any("24,576-byte budget" in e for e in budget_errs),
        f"Expected SKILL.md budget error, got: {budget_errs}",
    )

    # Read-only frontmatter / SCAR-PROC-0106 falsification on archaeology-worker.md
    mut_aw_tool = dict(base)
    mut_aw_tool["agents/archaeology-worker.md"] = mut_aw_tool[
        "agents/archaeology-worker.md"
    ].replace("  - manage_task", "  - manage_task\n  - call_mcp_tool")
    aw_errs = check_early_design_and_scar_contract(mut_aw_tool)
    self.assertTrue(
        any("call_mcp_tool" in e for e in aw_errs),
        f"Expected call_mcp_tool rejection, got: {aw_errs}",
    )

    # Simple English contraction falsification
    mut_contraction = dict(base)
    mut_contraction["agents/tdd-worker.md"] = (
        mut_contraction["agents/tdd-worker.md"]
        + "\n16. Don't skip the failing test.\n"
    )
    se_errs = check_early_design_and_scar_contract(mut_contraction)
    self.assertTrue(
        any("contraction" in e for e in se_errs),
        f"Expected contraction rejection, got: {se_errs}",
    )


SCAR_QUERY_LIMIT_PROMPT_FILES = (
    "skills/makeflow/SKILL.md",
    "agents/archaeology-worker.md",
    "agents/tdd-worker.md",
    "agents/adversarial-critic.md",
    "adapters/opencode/agents/archaeology-worker.md",
    "adapters/opencode/agents/tdd-worker.md",
    "adapters/opencode/agents/adversarial-critic.md",
    "rules/AGENTS.md",
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/03_tdd_and_code_quality.md",
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "skills/makeflow/references/08_subagent_orchestration.md",
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
)


SCAR_QUERY_LIMIT_CONFIG_DOC_FILES = (
    "skills/makeflow/references/13_configuration_and_user_preferences.md",
    "docs/configuration.md",
)


def check_configurable_scar_query_limit_docs_contract(
    files_map: dict[str, str] | None = None,
) -> list[str]:
  """GH-417 / GH-522: Verifies prompt docs require focused query keywords and config docs document unlimited scars.queryLimit default."""
  if files_map is None:
    files_map = {}
    for rel in (*SCAR_QUERY_LIMIT_PROMPT_FILES, *SCAR_QUERY_LIMIT_CONFIG_DOC_FILES):
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        files_map[rel] = fh.read()

  errs: list[str] = []
  for rel in SCAR_QUERY_LIMIT_PROMPT_FILES:
    text = files_map.get(rel, "")
    if "limit: 5" in text:
      errs.append(f"{rel} must not hardcode 'limit: 5' (GH-417)")
    if "`query` keywords" not in text:
      errs.append(
          f"{rel} must instruct focused '`query` keywords' for workflow_query_scars (GH-522)"
      )

  r09_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  r09_playbook = _extract_markdown_h3_section(
      files_map.get(r09_rel, ""), "### 4.5 Two-Query MCP Playbook"
  )
  for tok in ("scars.queryLimit", "unlimited", "`query`"):
    if not r09_playbook or tok not in r09_playbook:
      errs.append(f"{r09_rel} Section 4.5 must document '{tok}'")
  if r09_playbook and "default `25`" in r09_playbook:
    errs.append(f"{r09_rel} Section 4.5 must not claim stale default `25` (GH-522)")

  r13_rel = "skills/makeflow/references/13_configuration_and_user_preferences.md"
  r13_text = files_map.get(r13_rel, "")
  for tok in (
      "scars.queryLimit",
      "MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT",
      '"queryLimit": null',
      "unlimited",
  ):
    if tok not in r13_text:
      errs.append(f"{r13_rel} must document '{tok}'")
  if '"queryLimit": 25' in r13_text:
    errs.append(f"{r13_rel} must not retain stale '\"queryLimit\": 25' (GH-522)")

  cfg_doc_rel = "docs/configuration.md"
  cfg_doc_text = files_map.get(cfg_doc_rel, "")
  for tok in (
      '"queryLimit": null',
      "MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT",
  ):
    if tok not in cfg_doc_text:
      errs.append(f"{cfg_doc_rel} must document '{tok}'")
  if '"queryLimit": 25' in cfg_doc_text:
    errs.append(f"{cfg_doc_rel} must not retain stale '\"queryLimit\": 25' (GH-522)")

  return errs


class TestConfigurableScarQueryLimitDocsContract(unittest.TestCase):
  """GH-417 / GH-522: Contract and negative falsification tests for scar query limit and focused query docs."""

  def _load_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in (*SCAR_QUERY_LIMIT_PROMPT_FILES, *SCAR_QUERY_LIMIT_CONFIG_DOC_FILES):
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        loaded[rel] = fh.read()
    return loaded

  def test_live_repo_satisfies_scar_query_limit_docs_contract(self) -> None:
    """Live repo omits hardcoded limit: 5 and documents unlimited scars.queryLimit default with focused queries."""
    errs = check_configurable_scar_query_limit_docs_contract(self._load_files())
    self.assertEqual(errs, [], f"GH-522 doc contract violations: {errs}")

  def test_negative_falsification_catches_hardcoded_limit_and_missing_config_docs(
      self,
  ) -> None:
    """Negative falsification rejects re-introduced limit: 5, missing focused query keywords, stale queryLimit: 25, and missing config docs."""
    base = self._load_files()
    self.assertEqual(check_configurable_scar_query_limit_docs_contract(base), [])

    for rel in SCAR_QUERY_LIMIT_PROMPT_FILES:
      with self.subTest(injected_limit_in=rel):
        mut = dict(base)
        mut[rel] = mut[rel] + "\nCall workflow_query_scars with limit: 5.\n"
        errs = check_configurable_scar_query_limit_docs_contract(mut)
        self.assertTrue(
            any(rel in e and "limit: 5" in e for e in errs),
            f"Expected hardcoded limit: 5 rejection in {rel}, got: {errs}",
        )
      with self.subTest(removed_query_keywords_in=rel):
        mut = dict(base)
        mut[rel] = mut[rel].replace("`query` keywords", "")
        errs = check_configurable_scar_query_limit_docs_contract(mut)
        self.assertTrue(
            any(rel in e and "`query` keywords" in e for e in errs),
            f"Expected missing focused query keywords rejection in {rel}, got: {errs}",
        )

    for rel, token in (
        ("skills/makeflow/references/09_synthetic_scars_catalog.md", "scars.queryLimit"),
        ("skills/makeflow/references/09_synthetic_scars_catalog.md", "`query`"),
        ("skills/makeflow/references/13_configuration_and_user_preferences.md", "scars.queryLimit"),
        ("skills/makeflow/references/13_configuration_and_user_preferences.md", "MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT"),
        ("skills/makeflow/references/13_configuration_and_user_preferences.md", '"queryLimit": null'),
        ("docs/configuration.md", '"queryLimit": null'),
        ("docs/configuration.md", "MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT"),
    ):
      with self.subTest(removed_token=token, file=rel):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, "REMOVED_TOKEN")
        errs = check_configurable_scar_query_limit_docs_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' removed from {rel}, got: {errs}",
        )

    for rel in SCAR_QUERY_LIMIT_CONFIG_DOC_FILES:
      with self.subTest(stale_25_in=rel):
        mut = dict(base)
        mut[rel] = mut[rel].replace('"queryLimit": null', '"queryLimit": 25')
        errs = check_configurable_scar_query_limit_docs_contract(mut)
        self.assertTrue(
            any(rel in e and "25" in e for e in errs),
            f"Expected stale queryLimit: 25 rejection in {rel}, got: {errs}",
        )


SCAR_INCLUDE_DORMANT_DOC_FILES = (
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
    "skills/makeflow/references/13_configuration_and_user_preferences.md",
    "docs/configuration.md",
)


def check_scars_include_dormant_docs_contract(
    files_map: dict[str, str] | None = None,
) -> list[str]:
  """GH-527: Verifies reference and user docs document scars.includeDormant (default true) and env override."""
  if files_map is None:
    files_map = {}
    for rel in SCAR_INCLUDE_DORMANT_DOC_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        files_map[rel] = fh.read()

  errs: list[str] = []
  r09_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  r09_text = files_map.get(r09_rel, "")
  if "scars.includeDormant" not in r09_text:
    errs.append(f"{r09_rel} must document 'scars.includeDormant'")
  r09_playbook = _extract_markdown_h3_section(
      r09_text, "### 4.5 Two-Query MCP Playbook"
  )
  if not r09_playbook or "scars.includeDormant" not in r09_playbook:
    errs.append(f"{r09_rel} Section 4.5 must document 'scars.includeDormant'")

  r13_rel = "skills/makeflow/references/13_configuration_and_user_preferences.md"
  r13_text = files_map.get(r13_rel, "")
  for tok in (
      "scars.includeDormant",
      "MAKEFILE_WORKFLOW_SCARS_INCLUDE_DORMANT",
      '"includeDormant": true',
  ):
    if tok not in r13_text:
      errs.append(f"{r13_rel} must document '{tok}'")

  cfg_doc_rel = "docs/configuration.md"
  cfg_doc_text = files_map.get(cfg_doc_rel, "")
  for tok in (
      '"includeDormant": true',
      "MAKEFILE_WORKFLOW_SCARS_INCLUDE_DORMANT",
  ):
    if tok not in cfg_doc_text:
      errs.append(f"{cfg_doc_rel} must document '{tok}'")

  return errs


class TestScarsIncludeDormantDocsContract(unittest.TestCase):
  """GH-527: Contract and negative falsification tests for scars.includeDormant docs."""

  def _load_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in SCAR_INCLUDE_DORMANT_DOC_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        loaded[rel] = fh.read()
    return loaded

  def test_live_repo_satisfies_scars_include_dormant_docs_contract(self) -> None:
    """Live repo documents scars.includeDormant default true and env override across docs."""
    errs = check_scars_include_dormant_docs_contract(self._load_files())
    self.assertEqual(errs, [], f"GH-527 doc contract violations: {errs}")

  def test_negative_falsification_catches_missing_include_dormant_docs(
      self,
  ) -> None:
    """Negative falsification rejects removal of scars.includeDormant or env tokens from docs."""
    base = self._load_files()
    self.assertEqual(check_scars_include_dormant_docs_contract(base), [])

    for rel, token in (
        ("skills/makeflow/references/09_synthetic_scars_catalog.md", "scars.includeDormant"),
        ("skills/makeflow/references/13_configuration_and_user_preferences.md", "scars.includeDormant"),
        ("skills/makeflow/references/13_configuration_and_user_preferences.md", "MAKEFILE_WORKFLOW_SCARS_INCLUDE_DORMANT"),
        ("skills/makeflow/references/13_configuration_and_user_preferences.md", '"includeDormant": true'),
        ("docs/configuration.md", '"includeDormant": true'),
        ("docs/configuration.md", "MAKEFILE_WORKFLOW_SCARS_INCLUDE_DORMANT"),
    ):
      with self.subTest(removed_token=token, file=rel):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, "REMOVED_TOKEN")
        errs = check_scars_include_dormant_docs_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' removed from {rel}, got: {errs}",
        )


class TestScarsAndTddContracts(unittest.TestCase):
  """Unittest wrappers for scar routing, two-tier lifecycle, optional circuit breaker, TDD guard, and AST scrubber contracts."""

  def test_synthetic_scar_catalog_routing(self) -> None:
    """Verifies strict synthetic scar catalog routing invariants (SCAR-TOOL-0015)."""
    errors = validate_synthetic_scar_catalog_routing()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_two_tier_scar_lifecycle_and_discovery(self) -> None:
    """Verifies two-tier scar lifecycle and discovery invariants (GH-93)."""
    errors = validate_two_tier_scar_lifecycle_and_discovery()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_tdd_guard_scar(self) -> None:
    """Verifies cryptographically anchored TDD receipt invariants (SCAR-TEST-0012)."""
    errors = validate_tdd_guard_scar()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_ast_scrubber_scar_ast_01(self) -> None:
    """Verifies structural AST anti-shortcut scrubbing gate invariants (SCAR-AST-0001)."""
    errors = validate_ast_scrubber_scar_ast_01()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_optional_circuit_breaker_invariants(self) -> None:
    """Verifies optional Circuit Breaker fifth-vector invariants (GH-120)."""
    errors = validate_optional_circuit_breaker_invariants()
    self.assertEqual(errors, [], "\n".join(errors))


if __name__ == "__main__":
  unittest.main()

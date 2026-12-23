"""Hermetic unit tests for canonical 20_plan.md validation and check-plan gate (GH-270).

Covers canonical 8-section Markdown parsing, fenced code block immunity
(SCAR-LOCAL-DATA-0001), Section 3 required subheadings, Section 2 Given-When-Then
acceptance criteria, Section 7 Markdown table validation, workflow_gates.py
check-plan Vector 4 Reflex output, make approved-plan prerequisite enforcement,
and state_machine.py T15 -> T20 fail-closed validation (SCAR-PROC-0160).
"""

from dataclasses import FrozenInstanceError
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


def make_canonical_plan_markdown() -> str:
  """Builds a valid canonical 8-section 20_plan.md document for tests.

  Returns:
    Valid canonical Markdown text satisfying SCAR-PROC-0160.
  """
  return (
      "# Target 20 Implementation Plan: GH-270\n\n"
      "## 1. Problem Statement and Root Cause Summary\n\n"
      "Planning artifacts lacked a deterministic schema, causing cross-model drift.\n\n"
      "## 2. BDD Discovery and Acceptance Criteria\n\n"
      "### Scenario 1: Valid Plan Passes Gate\n"
      "- **Given** a workspace with a canonical eight-section plan\n"
      "- **When** the agent runs check-plan\n"
      "- **Then** validation returns exit code 0.\n\n"
      "## 3. Target Subprojects, Planned File Edits, and Layer Posture\n\n"
      "- **Target Subproject**: Root Python plugin.\n"
      "- **Layer Posture (`SCAR-ARCH-0008`)**: Adapt to clean existing layout.\n\n"
      "### Specific Edits to Existing Files\n\n"
      "| File Path | Layer Role | Planned Specific Edits |\n"
      "| :--- | :--- | :--- |\n"
      "| `lib/gates/state_machine.py` | Library module | Validate plan on T20. |\n\n"
      "### New Files to Create\n\n"
      "| File Path | Layer Role | Purpose |\n"
      "| :--- | :--- | :--- |\n"
      "| `lib/gates/plan_validation.py` | Library module | Canonical plan parser. |\n\n"
      "### Untouched Files and Scope Quarantine\n\n"
      "- `install.sh` remains untouched.\n\n"
      "## 4. OO Design Patterns, Module Cohesion, and Documentation Standard\n\n"
      "- Frozen `PlanValidationResult` dataclass and Google-style docstrings.\n\n"
      "## 5. Testing Strategy, Commands, and Burden-Balance Analysis\n\n"
      "- Targeted command: `python3 -m unittest -v -f tests/test_plan_validation.py`.\n"
      "- Runs hermetically in under 100 ms using `tempfile.TemporaryDirectory()`.\n\n"
      "## 6. Red-Green-Refactor TDD Plan\n\n"
      "1. Red: Write failing tests first.\n"
      "2. Green: Implement minimal validator.\n"
      "3. Refactor: Run static checks and verify-regression.\n\n"
      "## 7. Socratic Invariant Audit Table\n\n"
      "| Invariant / Boundary | Probing Socratic Inquiry | Pre-Implementation Verification / Proof |\n"
      "| :--- | :--- | :--- |\n"
      "| **Fail-Fast Targeted Loops** | Which command runs? | `python3 -m unittest -v -f` |\n\n"
      "## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward\n\n"
      "- `skills/makeflow/references/02_archaeology_and_planning.md`\n"
      "- `SCAR-LOCAL-DATA-0001`: Track fenced code block state.\n"
  )


class TestPlanValidationModule(unittest.TestCase):
  """Direct unit tests for lib/gates/plan_validation.py (GH-270, SCAR-PROC-0160)."""

  def test_lib_plan_validation_has_no_shebang_and_frozen_result(self) -> None:
    """Verifies SCAR-ARCH-0005 no-shebang rule and immutable PlanValidationResult."""
    from lib.gates.plan_validation import (
        CANONICAL_PLAN_HEADINGS,
        REQUIRED_SECTION3_SUBHEADINGS,
        PlanValidationResult,
        validate_plan_markdown,
    )

    lib_path = os.path.join(REPO_ROOT, "lib", "gates", "plan_validation.py")
    with open(lib_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))

    self.assertEqual(len(CANONICAL_PLAN_HEADINGS), 8)
    self.assertEqual(len(REQUIRED_SECTION3_SUBHEADINGS), 3)

    res = validate_plan_markdown(make_canonical_plan_markdown())
    self.assertIsInstance(res, PlanValidationResult)
    self.assertTrue(res.valid, res.errors)
    self.assertEqual(res.errors, ())
    self.assertEqual(res.headings_found, CANONICAL_PLAN_HEADINGS)
    as_dict = res.to_dict()
    self.assertTrue(as_dict["valid"])
    self.assertEqual(as_dict["errors"], [])

    with self.assertRaises(FrozenInstanceError):
      res.valid = False  # type: ignore[misc]

  def test_rejects_empty_missing_duplicate_and_reordered_headings(self) -> None:
    """Verifies missing, duplicate, empty, and out-of-order canonical headings fail closed."""
    from lib.gates.plan_validation import (
        CANONICAL_PLAN_HEADINGS,
        validate_plan_markdown,
    )

    for empty_text in ("", "   \n\t\n", "# Plan\n"):
      with self.subTest(case=repr(empty_text)):
        res = validate_plan_markdown(empty_text)
        self.assertFalse(res.valid)
        self.assertTrue(res.errors)

    base = make_canonical_plan_markdown()

    # Missing each required heading one by one
    for heading in CANONICAL_PLAN_HEADINGS:
      with self.subTest(missing=heading):
        mutated = base.replace(heading, "## X. Removed Heading")
        res = validate_plan_markdown(mutated)
        self.assertFalse(res.valid)
        self.assertTrue(
            any(heading in err for err in res.errors),
            f"Expected missing heading error for {heading!r}, got {res.errors}",
        )

    # Duplicate canonical heading
    dup = base + "\n## 1. Problem Statement and Root Cause Summary\n\nExtra.\n"
    dup_res = validate_plan_markdown(dup)
    self.assertFalse(dup_res.valid)
    self.assertTrue(any("Duplicate" in err for err in dup_res.errors), dup_res.errors)

    # Out-of-order headings (swap sections 1 and 2)
    sec1_marker = "## 1. Problem Statement and Root Cause Summary"
    sec2_marker = "## 2. BDD Discovery and Acceptance Criteria"
    sec3_marker = "## 3. Target Subprojects, Planned File Edits, and Layer Posture"
    pre, rest1 = base.split(sec1_marker, 1)
    sec1_body, rest2 = rest1.split(sec2_marker, 1)
    sec2_body, tail = rest2.split(sec3_marker, 1)
    reordered = pre + sec2_marker + sec2_body + sec1_marker + sec1_body + sec3_marker + tail
    reord_res = validate_plan_markdown(reordered)
    self.assertFalse(reord_res.valid)
    self.assertTrue(any("order" in err.lower() for err in reord_res.errors), reord_res.errors)

  def test_rejects_empty_section_body_and_missing_section3_subheadings(self) -> None:
    """Verifies empty section bodies and missing/empty Section 3 subheadings fail closed."""
    from lib.gates.plan_validation import (
        REQUIRED_SECTION3_SUBHEADINGS,
        validate_plan_markdown,
    )

    base = make_canonical_plan_markdown()

    # Empty Section 4 body (only blank lines and horizontal rule)
    empty_sec4 = base.replace(
        "- Frozen `PlanValidationResult` dataclass and Google-style docstrings.",
        "---",
    )
    res4 = validate_plan_markdown(empty_sec4)
    self.assertFalse(res4.valid)
    self.assertTrue(
        any("4. OO Design Patterns" in err for err in res4.errors),
        res4.errors,
    )

    # Missing each required Section 3 subheading
    for sub in REQUIRED_SECTION3_SUBHEADINGS:
      with self.subTest(missing_sub=sub):
        mut = base.replace(sub, "### Other Subheading")
        res = validate_plan_markdown(mut)
        self.assertFalse(res.valid)
        self.assertTrue(
            any(sub in err for err in res.errors),
            f"Expected error for missing {sub!r}, got {res.errors}",
        )

    # Empty Section 3 subheading body
    empty_sub = base.replace("- `install.sh` remains untouched.", "   ")
    res_sub = validate_plan_markdown(empty_sub)
    self.assertFalse(res_sub.valid)
    self.assertTrue(
        any("Untouched Files" in err for err in res_sub.errors),
        res_sub.errors,
    )

    # Duplicate Section 3 required subheading fails closed
    dup_sub = base.replace(
        "### Untouched Files and Scope Quarantine\n\n- `install.sh` remains untouched.",
        (
            "### Untouched Files and Scope Quarantine\n\n"
            "- `install.sh` remains untouched.\n\n"
            "### Untouched Files and Scope Quarantine\n\n"
            "- Duplicate block."
        ),
    )
    res_dup_sub = validate_plan_markdown(dup_sub)
    self.assertFalse(res_dup_sub.valid)
    self.assertTrue(
        any("duplicate" in err.lower() and "Untouched Files" in err for err in res_dup_sub.errors),
        res_dup_sub.errors,
    )

  def test_section3_allows_nested_h4_subheadings_with_content_and_rejects_empty_h4(
      self,
  ) -> None:
    """GH-270 NBO-1: Section 3 allows #### subheadings with body content and rejects empty ####."""
    from lib.gates.plan_validation import validate_plan_markdown

    base = make_canonical_plan_markdown()

    # Nested #### subheading with prose/table content beneath it MUST PASS
    with_h4_content = base.replace(
        "### Specific Edits to Existing Files\n\n"
        "| File Path | Layer Role | Planned Specific Edits |\n"
        "| :--- | :--- | :--- |\n"
        "| `lib/gates/state_machine.py` | Library module | Validate plan on T20. |",
        (
            "### Specific Edits to Existing Files\n\n"
            "#### Library Layer\n\n"
            "| File Path | Layer Role | Planned Specific Edits |\n"
            "| :--- | :--- | :--- |\n"
            "| `lib/gates/state_machine.py` | Library module | Validate plan on T20. |\n\n"
            "#### Test Layer\n\n"
            "- `tests/test_state_machine.py`: Update fixtures."
        ),
    )
    res_h4_ok = validate_plan_markdown(with_h4_content)
    self.assertTrue(res_h4_ok.valid, res_h4_ok.errors)

    # Nested #### subheading with NO body text beneath it MUST FAIL
    with_h4_empty = base.replace(
        "### Specific Edits to Existing Files\n\n"
        "| File Path | Layer Role | Planned Specific Edits |\n"
        "| :--- | :--- | :--- |\n"
        "| `lib/gates/state_machine.py` | Library module | Validate plan on T20. |",
        "### Specific Edits to Existing Files\n\n#### Library Layer\n",
    )
    res_h4_empty = validate_plan_markdown(with_h4_empty)
    self.assertFalse(res_h4_empty.valid)
    self.assertTrue(
        any("Specific Edits to Existing Files" in err for err in res_h4_empty.errors),
        res_h4_empty.errors,
    )

  def test_requires_unfenced_bdd_given_when_then_and_section7_table(self) -> None:
    """Verifies Section 2 Given-When-Then and Section 7 Markdown table enforcement."""
    from lib.gates.plan_validation import validate_plan_markdown

    base = make_canonical_plan_markdown()

    # Missing When clause in Section 2
    no_when = base.replace("- **When** the agent runs check-plan", "- Execute check-plan")
    res_when = validate_plan_markdown(no_when)
    self.assertFalse(res_when.valid)
    self.assertTrue(
        any("When" in err or "Given-When-Then" in err for err in res_when.errors),
        res_when.errors,
    )

    # Missing Markdown table in Section 7
    no_table = base.replace(
        "| Invariant / Boundary | Probing Socratic Inquiry | Pre-Implementation Verification / Proof |\n"
        "| :--- | :--- | :--- |\n"
        "| **Fail-Fast Targeted Loops** | Which command runs? | `python3 -m unittest -v -f` |",
        "- Checked all invariants in prose without a table.",
    )
    res_tbl = validate_plan_markdown(no_table)
    self.assertFalse(res_tbl.valid)
    self.assertTrue(
        any("table" in err.lower() for err in res_tbl.errors),
        res_tbl.errors,
    )

    # Header+separator-only Section 7 table without any data row MUST FAIL
    header_sep_only = base.replace(
        "| Invariant / Boundary | Probing Socratic Inquiry | Pre-Implementation Verification / Proof |\n"
        "| :--- | :--- | :--- |\n"
        "| **Fail-Fast Targeted Loops** | Which command runs? | `python3 -m unittest -v -f` |",
        "| Invariant / Boundary | Probing Socratic Inquiry | Pre-Implementation Verification / Proof |\n"
        "| :--- | :--- | :--- |",
    )
    res_hdr_only = validate_plan_markdown(header_sep_only)
    self.assertFalse(res_hdr_only.valid)
    self.assertTrue(
        any("table" in err.lower() for err in res_hdr_only.errors),
        res_hdr_only.errors,
    )

  def test_fenced_code_block_immunity_scar_local_data_0001(self) -> None:
    """SCAR-LOCAL-DATA-0001: ignores headings, subheadings, GWT, and tables inside fenced blocks."""
    from lib.gates.plan_validation import validate_plan_markdown

    base = make_canonical_plan_markdown()

    # 1. Valid plan containing embedded fake headings inside triple-backtick and tilde fences MUST PASS
    with_fenced_examples = base.replace(
        "Planning artifacts lacked a deterministic schema, causing cross-model drift.",
        (
            "Planning artifacts lacked a deterministic schema, causing cross-model drift.\n\n"
            "```markdown\n"
            "## 1. Problem Statement and Root Cause Summary\n"
            "### Specific Edits to Existing Files\n"
            "---\n"
            "```\n\n"
            "~~~markdown\n"
            "## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward\n"
            "~~~"
        ),
    )
    res_ok = validate_plan_markdown(with_fenced_examples)
    self.assertTrue(res_ok.valid, f"Fenced example headings must not cause duplicates: {res_ok.errors}")

    # 2. Required heading placed ONLY inside a fenced code block MUST FAIL
    fenced_heading = base.replace(
        "## 6. Red-Green-Refactor TDD Plan",
        "```markdown\n## 6. Red-Green-Refactor TDD Plan\n```",
    )
    res_fh = validate_plan_markdown(fenced_heading)
    self.assertFalse(res_fh.valid)
    self.assertTrue(
        any("6. Red-Green-Refactor TDD Plan" in err for err in res_fh.errors),
        res_fh.errors,
    )

    # 3. Given-When-Then placed ONLY inside a tilde fenced block MUST FAIL
    fenced_gwt = base.replace(
        "- **Given** a workspace with a canonical eight-section plan\n"
        "- **When** the agent runs check-plan\n"
        "- **Then** validation returns exit code 0.",
        "Notes on discovery.\n\n~~~gherkin\nGiven a workspace\nWhen check-plan runs\nThen exit 0\n~~~",
    )
    res_fgwt = validate_plan_markdown(fenced_gwt)
    self.assertFalse(res_fgwt.valid)
    self.assertTrue(
        any("Given" in err or "BDD" in err for err in res_fgwt.errors),
        res_fgwt.errors,
    )

    # 4. Section 7 table placed ONLY inside a fenced code block MUST FAIL
    fenced_table = base.replace(
        "| Invariant / Boundary | Probing Socratic Inquiry | Pre-Implementation Verification / Proof |\n"
        "| :--- | :--- | :--- |\n"
        "| **Fail-Fast Targeted Loops** | Which command runs? | `python3 -m unittest -v -f` |",
        "Audit prose.\n\n```markdown\n| A | B | C |\n| :--- | :--- | :--- |\n| 1 | 2 | 3 |\n```",
    )
    res_ftbl = validate_plan_markdown(fenced_table)
    self.assertFalse(res_ftbl.valid)
    self.assertTrue(
        any("table" in err.lower() for err in res_ftbl.errors),
        res_ftbl.errors,
    )

    # 5. Unclosed code fence swallows subsequent required heading -> MUST FAIL
    unclosed_fence = base.replace(
        "## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward",
        "```markdown\n## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward",
    )
    res_unclosed = validate_plan_markdown(unclosed_fence)
    self.assertFalse(res_unclosed.valid)
    self.assertTrue(
        any("8. Consulted Reference Manuals" in err for err in res_unclosed.errors),
        res_unclosed.errors,
    )

    # 6. 4-backtick outer fence containing 3-backtick inner fence keeps inner duplicate heading fenced -> MUST PASS
    nested_four_tick = base.replace(
        "Planning artifacts lacked a deterministic schema, causing cross-model drift.",
        (
            "Planning artifacts lacked a deterministic schema, causing cross-model drift.\n\n"
            "````markdown\n"
            "```markdown\n"
            "## 1. Problem Statement and Root Cause Summary\n"
            "```\n"
            "## 2. BDD Discovery and Acceptance Criteria\n"
            "````"
        ),
    )
    res_nested = validate_plan_markdown(nested_four_tick)
    self.assertTrue(res_nested.valid, res_nested.errors)

    # 7. CommonMark 4.5: backtick info string containing another backtick is NOT a fence opener -> MUST PASS
    inline_backtick_info = base.replace(
        "Planning artifacts lacked a deterministic schema, causing cross-model drift.",
        (
            "Planning artifacts lacked a deterministic schema, causing cross-model drift.\n\n"
            "```inline`code``` remains ordinary prose."
        ),
    )
    res_inline = validate_plan_markdown(inline_backtick_info)
    self.assertTrue(res_inline.valid, res_inline.errors)

  def test_validate_plan_file_handles_missing_and_valid_files(self) -> None:
    """Verifies validate_plan_file on missing and valid temporary files."""
    from lib.gates.plan_validation import validate_plan_file

    with tempfile.TemporaryDirectory() as tmpdir:
      missing_path = os.path.join(tmpdir, "20_plan.md")
      res_missing = validate_plan_file(missing_path)
      self.assertFalse(res_missing.valid)
      self.assertTrue(any("not found" in err.lower() for err in res_missing.errors))

      with open(missing_path, "w", encoding="utf-8") as fh:
        fh.write(make_canonical_plan_markdown())
      res_valid = validate_plan_file(missing_path)
      self.assertTrue(res_valid.valid, res_valid.errors)

  def test_extract_planned_edit_text_and_plan_allows_edit_relpath_canonical(
      self,
  ) -> None:
    """GH-331: Extracts canonical Section 3 edits while excluding quarantine, other sections, and fences."""
    from lib.gates.plan_validation import (
        extract_planned_edit_text,
        plan_allows_edit_relpath,
        plan_mentions_relpath,
    )

    plan_text = (
        "# Target 20 Implementation Plan: GH-331\n\n"
        "## 1. Problem Statement and Root Cause Summary\n\n"
        "Investigated `lib/config/loader.py` and `lib/reflex.py` in problem background.\n\n"
        "## 3. Target Subprojects, Planned File Edits, and Layer Posture\n\n"
        "### Specific Edits to Existing Files\n\n"
        "#### Library Layer\n\n"
        "- `lib/gates/intake_gates.py`: Update intake rule.\n"
        "- `./lib/gates/plan_validation.py`: Add edit resolver.\n"
        "```markdown\n"
        "- `lib/guards/tdd_guard.py`: Fenced example must not count.\n"
        "### Specific Edits to Existing Files\n"
        "- `lib/gates/workflow_gates.py`: Also fenced.\n"
        "```\n\n"
        "### New Files to Create\n\n"
        "- `lib/new_helper.py`: New helper module.\n"
        "~~~python\n"
        "# lib/guards/shell_safety.py inside tilde fence\n"
        "~~~\n\n"
        "### Untouched Files and Scope Quarantine\n\n"
        "- `lib/gates/commit_gates.py`: Strictly untouched.\n"
        "- `scripts/tdd_guard.py`: Thin wrapper untouched.\n\n"
        "## 6. Red-Green-Refactor TDD Plan\n\n"
        "- Verify `lib/gates/state_makefile.py` indirectly.\n"
    )

    edit_text = extract_planned_edit_text(plan_text)
    self.assertIn("lib/gates/intake_gates.py", edit_text)
    self.assertIn("lib/gates/plan_validation.py", edit_text)
    self.assertIn("lib/new_helper.py", edit_text)
    self.assertNotIn("lib/guards/tdd_guard.py", edit_text)
    self.assertNotIn("lib/gates/workflow_gates.py", edit_text)
    self.assertNotIn("lib/guards/shell_safety.py", edit_text)
    self.assertNotIn("lib/gates/commit_gates.py", edit_text)
    self.assertNotIn("lib/config/loader.py", edit_text)
    self.assertNotIn("lib/gates/state_makefile.py", edit_text)

    # Allowed planned edits
    self.assertTrue(plan_allows_edit_relpath(plan_text, "lib/gates/intake_gates.py"))
    self.assertTrue(
        plan_allows_edit_relpath(plan_text, "./lib/gates/plan_validation.py")
    )
    self.assertTrue(plan_allows_edit_relpath(plan_text, "lib/new_helper.py"))

    # Denied: quarantined, fenced, section 1/6 only, and substring traps
    for denied in (
        "lib/gates/commit_gates.py",
        "scripts/tdd_guard.py",
        "lib/guards/tdd_guard.py",
        "lib/gates/workflow_gates.py",
        "lib/guards/shell_safety.py",
        "lib/config/loader.py",
        "lib/gates/state_makefile.py",
        "lib/gates/intake_gates.py.bak",
        "other/lib/gates/intake_gates.py",
    ):
      with self.subTest(denied=denied):
        self.assertFalse(plan_allows_edit_relpath(plan_text, denied))

    # plan_mentions_relpath matches absolute/file:// paths when plugin_root is supplied
    with tempfile.TemporaryDirectory() as fake_root:
      real_root = os.path.realpath(fake_root)
      abs_plan = (
          "### Specific Edits to Existing Files\n\n"
          f"- Edit [intake](file://{real_root}/lib/gates/intake_gates.py#L1-L10).\n"
          "- Trap: other/lib/gates/commit_gates.py and lib/gates/commit_gates.py.bak.\n"
      )
      self.assertTrue(
          plan_mentions_relpath(
              abs_plan, "lib/gates/intake_gates.py", plugin_root=fake_root
          )
      )
      self.assertTrue(
          plan_allows_edit_relpath(
              abs_plan, "lib/gates/intake_gates.py", plugin_root=fake_root
          )
      )
      self.assertFalse(
          plan_mentions_relpath(
              abs_plan, "lib/gates/commit_gates.py", plugin_root=fake_root
          )
      )

  def test_extract_planned_edit_text_compact_plan_fallback_and_quarantine(
      self,
  ) -> None:
    """GH-331: Compact plans without Section 3 edit headers still exclude quarantine and fences."""
    from lib.gates.plan_validation import (
        extract_planned_edit_text,
        plan_allows_edit_relpath,
    )

    compact_plan = (
        "# Plan\n\n"
        "- Edit `lib/gates/intake_gates.py`.\n"
        "```markdown\n"
        "### Specific Edits to Existing Files\n"
        "- `lib/guards/tdd_guard.py`\n"
        "```\n\n"
        "### Untouched Files and Scope Quarantine\n\n"
        "- `lib/gates/commit_gates.py`\n\n"
        "## Notes\n\n"
        "- Also update `lib/config/loader.py`.\n"
    )

    edit_text = extract_planned_edit_text(compact_plan)
    self.assertIn("lib/gates/intake_gates.py", edit_text)
    self.assertIn("lib/config/loader.py", edit_text)
    self.assertNotIn("lib/gates/commit_gates.py", edit_text)
    self.assertNotIn("lib/guards/tdd_guard.py", edit_text)

    self.assertTrue(
        plan_allows_edit_relpath(compact_plan, "lib/gates/intake_gates.py")
    )
    self.assertTrue(plan_allows_edit_relpath(compact_plan, "lib/config/loader.py"))
    self.assertFalse(
        plan_allows_edit_relpath(compact_plan, "lib/gates/commit_gates.py")
    )
    self.assertFalse(plan_allows_edit_relpath(compact_plan, "lib/guards/tdd_guard.py"))
    self.assertEqual(extract_planned_edit_text(""), "")
    self.assertFalse(plan_allows_edit_relpath("", "lib/gates/intake_gates.py"))

  def test_extract_planned_edit_paths_ignores_fences_and_quarantine(
      self,
  ) -> None:
    """GH-388: Extracts normalized planned POSIX paths while ignoring fences, URLs, and quarantine."""
    from lib.gates.plan_validation import extract_planned_edit_paths

    plan_text = (
        "### Specific Edits to Existing Files\n\n"
        "- `./lib/gates/plan_validation.py`: Update governance resolver.\n"
        "- `lib/gates/intake_gates.py` and `hooks.json`.\n"
        "- Absolute ref: file:///repo/lib/gates/state_machine.py\n"
        "- Substring decoy: `other/lib/config/loader.py` and `lib/config/loader.py.bak`\n"
        "- External URL: https://github.com/org/repo/lib/guards/tdd_guard.py\n"
        "- State file never authorized: `.workflow/state/approvals.json`\n"
        "```markdown\n"
        "- `lib/guards/tdd_guard.py`\n"
        "```\n\n"
        "### New Files to Create\n\n"
        "- `lib/approval_state.py`: Factored JSON approval store.\n\n"
        "### Untouched Files and Scope Quarantine\n\n"
        "- `lib/gates/commit_gates.py`\n"
    )
    extracted = extract_planned_edit_paths(plan_text, plugin_root="/repo")
    self.assertIn("lib/gates/plan_validation.py", extracted)
    self.assertIn("lib/gates/intake_gates.py", extracted)
    self.assertIn("lib/gates/state_machine.py", extracted)
    self.assertIn("lib/approval_state.py", extracted)
    self.assertIn("hooks.json", extracted)
    self.assertNotIn("lib/guards/tdd_guard.py", extracted)
    self.assertNotIn("lib/gates/commit_gates.py", extracted)
    self.assertNotIn("lib/config/loader.py", extracted)
    self.assertNotIn(".workflow/state/approvals.json", extracted)

  def test_resolve_approved_planned_governance_files_requires_git_plan_and_approval(
      self,
  ) -> None:
    """GH-331, GH-388: Requires .git, 20_plan.md, and matching canonical approvals.json."""
    from lib.approval_state import ApprovalStateStore, compute_file_sha256
    from lib.gates.plan_validation import (
        extract_planned_edit_paths,
        resolve_approved_planned_governance_files,
    )

    candidates = (
        "lib/guards/tdd_guard.py",
        "lib/gates/intake_gates.py",
        "lib/gates/commit_gates.py",
        "lib/gates/plan_validation.py",
    )
    plan_text = (
        "### Specific Edits to Existing Files\n\n"
        "- `lib/gates/plan_validation.py`\n"
        "- `lib/gates/intake_gates.py`\n"
        "```\n"
        "- `lib/guards/tdd_guard.py`\n"
        "```\n\n"
        "### Untouched Files and Scope Quarantine\n\n"
        "- `lib/gates/commit_gates.py`\n"
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir)
      plan_path = os.path.join(state_dir, "20_plan.md")
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write(plan_text)
      store = ApprovalStateStore(state_dir)
      store.record_plan_approval(
          compute_file_sha256(plan_path),
          extract_planned_edit_paths(plan_text, plugin_root=tmpdir),
      )

      # Missing .git -> empty
      self.assertEqual(
          resolve_approved_planned_governance_files(tmpdir, candidates), ()
      )

      # Add .git directory -> returns sorted planned matches only
      os.makedirs(os.path.join(tmpdir, ".git"))
      self.assertEqual(
          resolve_approved_planned_governance_files(tmpdir, candidates),
          ("lib/gates/intake_gates.py", "lib/gates/plan_validation.py"),
      )

      # Missing approvals.json (even if legacy 20_plan_approved.md exists) -> empty
      store.clear_all()
      with open(
          os.path.join(state_dir, "20_plan_approved.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("approved\n")
      self.assertEqual(
          resolve_approved_planned_governance_files(tmpdir, candidates), ()
      )

      # Restore canonical approval, mutate 20_plan.md -> SHA-256 drift fails closed
      store.record_plan_approval(
          compute_file_sha256(plan_path),
          extract_planned_edit_paths(plan_text, plugin_root=tmpdir),
      )
      with open(plan_path, "a", encoding="utf-8") as fh:
        fh.write("- `lib/gates/commit_gates.py`\n")
      self.assertEqual(
          resolve_approved_planned_governance_files(tmpdir, candidates), ()
      )

      # Remove 20_plan.md -> empty
      os.unlink(plan_path)
      self.assertEqual(
          resolve_approved_planned_governance_files(tmpdir, candidates), ()
      )

    # Also verify worktree-style .git file works
    with tempfile.TemporaryDirectory() as wt_dir:
      with open(os.path.join(wt_dir, ".git"), "w", encoding="utf-8") as fh:
        fh.write(f"gitdir: {os.path.join(wt_dir, 'worktree_meta')}\n")
      state_dir = os.path.join(wt_dir, ".workflow", "state")
      os.makedirs(state_dir)
      wt_plan = os.path.join(state_dir, "20_plan.md")
      with open(wt_plan, "w", encoding="utf-8") as fh:
        fh.write(plan_text)
      ApprovalStateStore(state_dir).record_plan_approval(
          compute_file_sha256(wt_plan),
          extract_planned_edit_paths(plan_text, plugin_root=wt_dir),
      )
      self.assertEqual(
          resolve_approved_planned_governance_files(wt_dir, candidates),
          ("lib/gates/intake_gates.py", "lib/gates/plan_validation.py"),
      )

  def test_extract_planned_edit_paths_handles_posix_abs_and_file_uri_anchors(
      self,
  ) -> None:
    """Verifies POSIX absolute paths and file:// #L anchors extract cleanly while rejecting out-of-root paths (GH-388)."""
    from lib.gates.plan_validation import extract_planned_edit_paths

    plugin_root = "/repo"
    plan_text = (
        "## 3. Target Subprojects, Planned File Edits, and Layer Posture\n\n"
        "### Specific Edits to Existing Files\n\n"
        "- /repo/lib/gates/state_machine.py: Plain POSIX absolute path.\n"
        "- [plan_validation.py](file:///repo/lib/gates/plan_validation.py#L10-L20): "
        "Clickable file URI with line anchor.\n"
        "- [approval_state.py](file:///repo/lib/approval_state.py?raw=1): "
        "Clickable file URI with query string.\n"
        "- /etc/passwd: Out-of-root POSIX path must be rejected.\n"
        "- /other/lib/config/loader.py: Another workspace path must be rejected.\n"
        "- file:///other/lib/guards/tdd_guard.py#L1-L5: Out-of-root file URI rejected.\n"
        "- https://github.com/hedges333/makeflow-skill/blob/main/lib/config/loader.py: "
        "External URL must be rejected.\n"
        "- /repo/.workflow/state/approvals.json: State governance file rejected.\n\n"
        "```python\n"
        "# Fenced path must be ignored: /repo/lib/gates/commit_gates.py\n"
        "```\n\n"
        "### Untouched Files and Scope Quarantine\n\n"
        "- /repo/lib/guards/regression_gate.py: Quarantined file must be ignored.\n"
    )
    self.assertEqual(
        extract_planned_edit_paths(plan_text, plugin_root=plugin_root),
        (
            "lib/approval_state.py",
            "lib/gates/plan_validation.py",
            "lib/gates/state_machine.py",
        ),
    )
    # Without plugin_root, absolute POSIX and file:// paths fail closed
    self.assertEqual(extract_planned_edit_paths(plan_text, plugin_root=None), ())


class TestPlanValidationGatesAndStateMachine(unittest.TestCase):
  """Tests check-plan CLI, make approved-plan prerequisite, and state_machine T15 -> T20 gate."""

  def test_workflow_gates_check_plan_pass_and_reflex_fail(self) -> None:
    """Verifies WorkflowGatesScript check-plan returns 0 on valid plan and exit 2 reflex on invalid."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir)
      plan_path = os.path.join(state_dir, "20_plan.md")

      # Invalid stub plan -> exit 2 with SCAR-PROC-0160 INVALID_PLAN_SPEC
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write("# Plan\n\nJust a stub.\n")
      out_fail, err_fail = io.StringIO(), io.StringIO()
      rc_fail = WorkflowGatesScript().execute(
          args=["--repo-root", tmpdir, "check-plan"],
          stdout=out_fail,
          stderr=err_fail,
      )
      self.assertEqual(rc_fail, 2)
      self.assertIn("[SCAR-ID: PROC-0160]", err_fail.getvalue())
      self.assertIn("INVALID_PLAN_SPEC", err_fail.getvalue())

      # Valid canonical plan -> exit 0 and valid JSON payload with --json
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write(make_canonical_plan_markdown())
      out_ok, err_ok = io.StringIO(), io.StringIO()
      rc_ok = WorkflowGatesScript().execute(
          args=["--repo-root", tmpdir, "check-plan", "--json"],
          stdout=out_ok,
          stderr=err_ok,
      )
      self.assertEqual(rc_ok, 0, err_ok.getvalue())
      parsed = json.loads(out_ok.getvalue())
      self.assertTrue(parsed["valid"])
      self.assertEqual(parsed["errors"], [])

  def test_state_machine_and_makefile_approved_plan_reject_invalid_plan(self) -> None:
    """Verifies both advance_workflow_target and make approved-plan fail closed on invalid plans."""
    from lib.gates.state_machine import advance_workflow_target
    from lib.state_reports import StateReportStore
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmpdir:
      subprocess.run(["git", "init", "-q"], cwd=tmpdir, check=True, capture_output=True)
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir)
      sub = StateReportStore(state_dir).submit(
          "archaeology",
          {
              "ticket_id": "GH-270",
              "hosting_mode": "PURE_GIT",
              "subprojects": ["."],
              "belnap_facts": [
                  {
                      "claim": "Root uses Python unittest.",
                      "truth_state": "ESTABLISHED",
                      "evidence": "Makefile:340",
                  }
              ],
              "testing_strategy": {
                  "failure_mechanism": "Invalid plan passes T20.",
                  "burden_balance": "Hermetic unittest runs in under 100ms.",
                  "scenarios": ["Stub plan fails check-plan with exit 2."],
              },
              "consulted_references": [
                  "skills/makeflow/references/02_archaeology_and_planning.md"
              ],
              "applicable_scars": [],
              "notes": "GH-270 fixture.",
          },
      )
      self.assertTrue(sub.ok, sub.errors)
      with open(os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8") as fh:
        fh.write("# Plan\n")

      # Direct state_machine transition T15 -> T20 fails closed
      ok_sm, msg_sm = advance_workflow_target(
          "T15",
          "T20",
          evidence={"skipMainFetch": True},
          workspace_dir=tmpdir,
          state_dir=state_dir,
      )
      self.assertFalse(ok_sm)
      self.assertIn("SCAR-PROC-0160", msg_sm)
      self.assertIn("INVALID_PLAN_SPEC", msg_sm)

      # Synthesize Makefile and run `make approved-plan` -> fails with exit 2 on stub plan
      rc_init = WorkflowGatesScript().execute(
          args=["--repo-root", tmpdir, "init-makefile"],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_init, 0)
      mk_path = os.path.join(state_dir, "Makefile")
      proc_bad = subprocess.run(
          ["make", "-s", "-f", mk_path, "approved-plan", "FROM=T15", "NO_FETCH=1", f"PYTHON={sys.executable}"],
          cwd=tmpdir,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_bad.returncode, 2, proc_bad.stdout + proc_bad.stderr)
      self.assertIn("PROC-0160", proc_bad.stderr)
      self.assertIn("INVALID_PLAN_SPEC", proc_bad.stderr)

      # Replace with valid canonical plan -> `make approved-plan` succeeds with exit 0
      with open(os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8") as fh:
        fh.write(make_canonical_plan_markdown())
      proc_ok = subprocess.run(
          ["make", "-s", "-f", mk_path, "approved-plan", "FROM=T15", "NO_FETCH=1", f"PYTHON={sys.executable}"],
          cwd=tmpdir,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_ok.returncode, 0, proc_ok.stdout + proc_ok.stderr)


class TestScarPlanWarnings(unittest.TestCase):
  """Tests non-blocking Target 20 scar anatomy/metadata warnings (GH-436)."""

  def _make_plan_targeting(self, target_path: str, extra_body: str = "") -> str:
    """Builds a valid canonical 8-section plan targeting ``target_path`` in Section 3."""
    base = make_canonical_plan_markdown()
    return base.replace(
        "| `lib/gates/state_machine.py` | Library module | Validate plan on T20. |",
        (
            f"| `{target_path}` | Scar catalog | Add or update synthetic scar. |\n"
            + extra_body
        ),
    )

  def test_non_scar_plan_and_quarantined_or_fenced_scar_paths_emit_zero_warnings(
      self,
  ) -> None:
    """Non-scar plans and quarantined/fenced scar path mentions emit no warnings."""
    from lib.gates.plan_validation import validate_plan_markdown

    # Baseline non-scar plan
    base = make_canonical_plan_markdown()
    res_base = validate_plan_markdown(base)
    self.assertTrue(res_base.valid, res_base.errors)
    self.assertEqual(res_base.warnings, ())
    self.assertEqual(res_base.to_dict()["warnings"], [])

    # Scar paths only in quarantine and fenced code blocks
    quarantined = base.replace(
        "- `install.sh` remains untouched.",
        (
            "- `skills/makeflow/references/scars/process.md` remains untouched.\n"
            "- `skills/makeflow/data/scars_registry.db` remains untouched.\n"
            "- `.workflow/scars/scars_registry.db` remains untouched."
        ),
    ).replace(
        "| `lib/gates/state_machine.py` | Library module | Validate plan on T20. |",
        (
            "| `lib/gates/state_machine.py` | Library module | Validate plan on T20. |\n\n"
            "```markdown\n"
            "- `skills/makeflow/references/scars/data_and_database.md`\n"
            "- `skills/makeflow/data/scars_registry.db`\n"
            "```"
        ),
    )
    res_q = validate_plan_markdown(quarantined)
    self.assertTrue(res_q.valid, res_q.errors)
    self.assertEqual(res_q.warnings, ())

  def test_markdown_spoke_target_warns_when_anatomy_fields_missing_and_clears_when_present(
      self,
  ) -> None:
    """Tier 1 scar spoke plans warn on missing anatomy fields and pass cleanly when present."""
    from lib.gates.plan_validation import validate_plan_markdown

    missing_plan = self._make_plan_targeting(
        "skills/makeflow/references/scars/data_and_database.md"
    )
    res_warn = validate_plan_markdown(missing_plan)
    self.assertTrue(res_warn.valid, res_warn.errors)
    self.assertEqual(len(res_warn.warnings), 1)
    warning_text = res_warn.warnings[0]
    for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
      self.assertIn(field, warning_text)
    self.assertIn("02_archaeology_and_planning.md", warning_text)

    # Fenced-only scar fields must NOT satisfy the check (SCAR-LOCAL-DATA-0001)
    fenced_only = self._make_plan_targeting(
        "skills/makeflow/references/scars/data_and_database.md",
        extra_body=(
            "\n```markdown\n"
            "- **Wound**: Example wound.\n"
            "- **Trap**: Example trap.\n"
            "- **Permanent Reflex**: Example reflex.\n"
            "- **Socratic Probe**: Example probe?\n"
            "```\n"
        ),
    )
    res_fenced = validate_plan_markdown(fenced_only)
    self.assertTrue(res_fenced.valid, res_fenced.errors)
    self.assertEqual(len(res_fenced.warnings), 1)

    # Unfenced full Tier 1 spoke scar fields clear the warning
    complete_spoke = self._make_plan_targeting(
        "skills/makeflow/references/scars/data_and_database.md",
        extra_body=(
            "\n#### Proposed Scar: SCAR-DB-10\n\n"
            "- **Wound**: Query leaks production rows.\n"
            "- **Trap**: Reusing production DSN in test config.\n"
            "- **Permanent Reflex**: Isolate test DSNs before query execution.\n"
            "- **Socratic Probe**: Does the test suite point exclusively to a test database?\n"
        ),
    )
    res_clean = validate_plan_markdown(complete_spoke)
    self.assertTrue(res_clean.valid, res_clean.errors)
    self.assertEqual(res_clean.warnings, ())

  def test_sqlite_registry_target_warns_on_missing_metadata_and_anatomy_fields(
      self,
  ) -> None:
    """SQLite scar registry plans check both core anatomy and metadata fields."""
    from lib.gates.plan_validation import validate_plan_markdown

    for db_path in (
        "skills/makeflow/data/scars_registry.db",
        ".workflow/scars/scars_registry.db",
        "team/custom/scars_registry.db",
    ):
      with self.subTest(db_path=db_path):
        # Plan with anatomy only (missing SQLite metadata) -> still warns for metadata
        anatomy_only = self._make_plan_targeting(
            db_path,
            extra_body=(
                "\n#### Proposed Scar: SCAR-DATA-0010\n\n"
                "- **Wound**: Summary hides exact scar prose.\n"
                "- **Trap**: Summarizing a scar in Target 20.\n"
                "- **Permanent Reflex**: Print all proposed scar fields in 20_plan.md.\n"
                "- **Socratic Probe**: Can the reviewer read every scar field at Target 20?\n"
            ),
        )
        res_meta = validate_plan_markdown(anatomy_only)
        self.assertTrue(res_meta.valid, res_meta.errors)
        self.assertEqual(len(res_meta.warnings), 1)
        for field in (
            "Title",
            "Category",
            "Languages",
            "Workflow Phases",
            "Applies When",
            "FTS5 Keywords",
        ):
          self.assertIn(field, res_meta.warnings[0])

        # Plan with all SQLite metadata + anatomy fields -> zero warnings
        complete_sqlite = self._make_plan_targeting(
            db_path,
            extra_body=(
                "\n#### Proposed Scar: SCAR-DATA-0010\n\n"
                "- **Title**: Full Proposed Scar Disclosure\n"
                "- **Category**: DATA\n"
                "- **Languages**: universal\n"
                "- **Workflow Phases**: Target 20: plan\n"
                "- **Applies When**: Creating a synthetic scar in Target 20\n"
                "- **Wound**: Summary hides exact scar prose.\n"
                "- **Trap**: Summarizing a scar in Target 20.\n"
                "- **Circuit Breaker**: Stop if proposed scar prose is missing.\n"
                "- **Permanent Reflex**: Print all proposed scar fields in 20_plan.md.\n"
                "- **Socratic Probe**: Can the reviewer read every scar field at Target 20?\n"
                "- **FTS5 Keywords**: target 20 plan scar anatomy fields\n"
            ),
        )
        res_ok = validate_plan_markdown(complete_sqlite)
        self.assertTrue(res_ok.valid, res_ok.errors)
        self.assertEqual(res_ok.warnings, ())

  def test_check_plan_cli_surfaces_scar_warnings_in_text_and_json_modes(
      self,
  ) -> None:
    """WorkflowGatesScript check-plan prints WARNING lines in text mode and warnings in JSON."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir)
      plan_path = os.path.join(state_dir, "20_plan.md")
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write(
            self._make_plan_targeting(
                "skills/makeflow/data/scars_registry.db"
            )
        )

      # Text mode: exit 0 with WARNING line on stdout
      out_txt, err_txt = io.StringIO(), io.StringIO()
      rc_txt = WorkflowGatesScript().execute(
          args=["--repo-root", tmpdir, "check-plan"],
          stdout=out_txt,
          stderr=err_txt,
      )
      self.assertEqual(rc_txt, 0, err_txt.getvalue())
      self.assertIn("Plan validated:", out_txt.getvalue())
      self.assertIn("WARNING:", out_txt.getvalue())
      self.assertIn("Wound", out_txt.getvalue())
      self.assertIn("FTS5 Keywords", out_txt.getvalue())

      # JSON mode: exit 0 with non-empty warnings array
      out_js, err_js = io.StringIO(), io.StringIO()
      rc_js = WorkflowGatesScript().execute(
          args=["--repo-root", tmpdir, "check-plan", "--json"],
          stdout=out_js,
          stderr=err_js,
      )
      self.assertEqual(rc_js, 0, err_js.getvalue())
      payload = json.loads(out_js.getvalue())
      self.assertTrue(payload["valid"])
      self.assertEqual(payload["errors"], [])
      self.assertEqual(len(payload["warnings"]), 1)

  def test_supports_colon_inside_bold_and_table_formats_and_deduplicates_dual_targets(
      self,
  ) -> None:
    """Supports bold-colon and table scar fields and emits one combined warning for dual targets."""
    from lib.gates.plan_validation import validate_plan_markdown

    # Colon inside bold (**Wound:**) and table rows (| **Trap** | ... |) clear spoke warnings
    mixed_fmt = self._make_plan_targeting(
        "skills/makeflow/references/scars/process.md",
        extra_body=(
            "\n- **Wound:** Agent skipped scar preview.\n"
            "| Field | Value |\n"
            "| :--- | :--- |\n"
            "| **Trap** | Summarizing scars in prose. |\n"
            "| **Permanent Reflex** | Print full scar fields in 20_plan.md. |\n"
            "#### Socratic Probe\n"
            "Can the reviewer read the exact proposed scar text?\n"
        ),
    )
    res_mixed = validate_plan_markdown(mixed_fmt)
    self.assertTrue(res_mixed.valid, res_mixed.errors)
    self.assertEqual(res_mixed.warnings, ())

    # Targeting both a Markdown spoke and a SQLite registry emits one unified warning
    dual_target = self._make_plan_targeting(
        "skills/makeflow/references/scars/process.md",
        extra_body="| `skills/makeflow/data/scars_registry.db` | SQLite registry | Insert scar. |\n",
    )
    res_dual = validate_plan_markdown(dual_target)
    self.assertTrue(res_dual.valid, res_dual.errors)
    self.assertEqual(len(res_dual.warnings), 1)
    self.assertIn("Title", res_dual.warnings[0])
    self.assertIn("Wound", res_dual.warnings[0])

  def test_reference_manuals_require_full_proposed_scar_fields_in_target20_plan(
      self,
  ) -> None:
    """Verifies 02_archaeology_and_planning.md and 09_synthetic_scars_catalog.md enforce GH-436."""
    plan_manual = os.path.join(
        REPO_ROOT, "skills", "makeflow", "references", "02_archaeology_and_planning.md"
    )
    catalog_manual = os.path.join(
        REPO_ROOT, "skills", "makeflow", "references", "09_synthetic_scars_catalog.md"
    )
    with open(plan_manual, "r", encoding="utf-8") as fh:
      plan_doc = fh.read()
    with open(catalog_manual, "r", encoding="utf-8") as fh:
      catalog_doc = fh.read()

    for token in (
        "Title",
        "Category",
        "Languages",
        "Workflow Phases",
        "Applies When",
        "Wound",
        "Trap",
        "Circuit Breaker",
        "Permanent Reflex",
        "Socratic Probe",
        "FTS5 Keywords",
    ):
      with self.subTest(manual="02_archaeology_and_planning.md", token=token):
        self.assertIn(token, plan_doc)
      with self.subTest(manual="09_synthetic_scars_catalog.md", token=token):
        self.assertIn(token, catalog_doc)


class TestSyncPlanGate(unittest.TestCase):
  """Hermetic unit tests for sync_plan_file, sync-plan CLI, and Makefile target (GH-609)."""

  def test_sync_plan_file_copies_via_safe_copy_and_validates(self) -> None:
    """Valid SRC copies to .workflow/state/20_plan.md via safe_copy_file without shutil.copy2."""
    from lib.gates.plan_validation import PlanSyncOutcome, sync_plan_file

    with tempfile.TemporaryDirectory() as tmpdir:
      repo_root = os.path.join(tmpdir, "repo")
      brain_dir = os.path.join(tmpdir, "brain dir's")
      os.makedirs(repo_root)
      os.makedirs(brain_dir)
      src_path = os.path.join(brain_dir, "plan.md")
      plan_text = make_canonical_plan_markdown()
      with open(src_path, "w", encoding="utf-8") as fh:
        fh.write(plan_text)

      with mock.patch("shutil.copy2", side_effect=AssertionError("shutil.copy2 forbidden")):
        failure, outcome = sync_plan_file(repo_root, src_path)

      self.assertIsNone(failure)
      self.assertIsInstance(outcome, PlanSyncOutcome)
      assert outcome is not None
      self.assertTrue(outcome.synced)
      self.assertTrue(outcome.validation.valid)
      self.assertEqual(outcome.source_path, os.path.abspath(src_path))
      expected_dst = os.path.join(os.path.abspath(repo_root), ".workflow", "state", "20_plan.md")
      self.assertEqual(outcome.destination_path, expected_dst)
      self.assertTrue(os.path.isfile(expected_dst))
      with open(expected_dst, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), plan_text)
      as_dict = outcome.to_dict()
      self.assertTrue(as_dict["synced"])
      self.assertTrue(as_dict["valid"])
      self.assertEqual(as_dict["source"], outcome.source_path)
      self.assertEqual(as_dict["destination"], expected_dst)

  def test_sync_plan_file_idempotent_when_src_is_destination(self) -> None:
    """Self-syncing .workflow/state/20_plan.md succeeds without raising SameFileError."""
    from lib.gates.plan_validation import sync_plan_file

    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir)
      plan_path = os.path.join(state_dir, "20_plan.md")
      plan_text = make_canonical_plan_markdown()
      with open(plan_path, "w", encoding="utf-8") as fh:
        fh.write(plan_text)

      failure, outcome = sync_plan_file(tmpdir, ".workflow/state/20_plan.md")
      self.assertIsNone(failure)
      self.assertIsNotNone(outcome)
      assert outcome is not None
      self.assertTrue(outcome.synced)
      self.assertTrue(outcome.validation.valid)
      with open(plan_path, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), plan_text)

      # Hardlink to same inode stays idempotent without raising shutil.SameFileError (NBO-1)
      hardlink_src = os.path.join(tmpdir, "plan_hardlink.md")
      os.link(plan_path, hardlink_src)
      hl_failure, hl_outcome = sync_plan_file(tmpdir, hardlink_src)
      self.assertIsNone(hl_failure)
      self.assertIsNotNone(hl_outcome)
      assert hl_outcome is not None
      self.assertTrue(hl_outcome.synced)
      self.assertTrue(hl_outcome.validation.valid)

  def test_sync_plan_file_rejects_missing_unreadable_and_invalid_src_without_overwriting(
      self,
  ) -> None:
    """Missing, directory, unreadable, or invalid SRC fails closed preserving existing 20_plan.md."""
    from lib.gates.plan_validation import sync_plan_file

    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir)
      existing_plan = os.path.join(state_dir, "20_plan.md")
      existing_text = make_canonical_plan_markdown()
      with open(existing_plan, "w", encoding="utf-8") as fh:
        fh.write(existing_text)

      # Empty / whitespace / nonexistent / directory SRC -> MISSING_PLAN_SOURCE
      for bad_src in ("", "   ", os.path.join(tmpdir, "does_not_exist.md"), state_dir):
        with self.subTest(bad_src=bad_src):
          failure, outcome = sync_plan_file(tmpdir, bad_src)
          self.assertIsNone(outcome)
          self.assertIsNotNone(failure)
          assert failure is not None
          self.assertEqual(failure.scar_id, "PROC-0160")
          self.assertEqual(failure.code, "MISSING_PLAN_SOURCE")

      # Schema-invalid SRC -> INVALID_PLAN_SPEC with sync-plan reflex and preserves 20_plan.md
      invalid_src = os.path.join(tmpdir, "bad_plan.md")
      with open(invalid_src, "w", encoding="utf-8") as fh:
        fh.write("# Stub Plan\n\nMissing canonical sections.\n")
      failure_inv, outcome_inv = sync_plan_file(tmpdir, invalid_src)
      self.assertIsNone(outcome_inv)
      self.assertIsNotNone(failure_inv)
      assert failure_inv is not None
      self.assertEqual(failure_inv.scar_id, "PROC-0160")
      self.assertEqual(failure_inv.code, "INVALID_PLAN_SPEC")
      self.assertEqual(failure_inv.target, "T20")
      self.assertIn(invalid_src, failure_inv.reflex)
      self.assertIn("sync-plan", failure_inv.reflex)
      self.assertNotIn("check-plan", failure_inv.reflex)
      self.assertNotIn(".workflow/state/20_plan.md", failure_inv.reflex)
      with open(existing_plan, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), existing_text)

      # Unreadable SRC -> PLAN_SYNC_IO_ERROR (SCAR-SYS-0005)
      valid_src = os.path.join(tmpdir, "valid_plan.md")
      with open(valid_src, "w", encoding="utf-8") as fh:
        fh.write(existing_text)
      with mock.patch("builtins.open", side_effect=PermissionError("denied")):
        failure_io, outcome_io = sync_plan_file(tmpdir, valid_src)
      self.assertIsNone(outcome_io)
      self.assertIsNotNone(failure_io)
      assert failure_io is not None
      self.assertEqual(failure_io.scar_id, "SYS-0005")
      self.assertEqual(failure_io.code, "PLAN_SYNC_IO_ERROR")

      # Copy failure -> PLAN_SYNC_IO_ERROR (SCAR-SYS-0005)
      with mock.patch("lib.safe_copy.safe_copy_file", side_effect=OSError("disk full")):
        failure_cp, outcome_cp = sync_plan_file(tmpdir, valid_src)
      self.assertIsNone(outcome_cp)
      self.assertIsNotNone(failure_cp)
      assert failure_cp is not None
      self.assertEqual(failure_cp.scar_id, "SYS-0005")
      self.assertEqual(failure_cp.code, "PLAN_SYNC_IO_ERROR")

  def test_workflow_gates_sync_plan_cli_and_makefile_target(self) -> None:
    """Verifies WorkflowGatesScript sync-plan CLI (--src, --json, --make-env) and make sync-plan SRC=..."""
    from lib.gates.state_makefile import generate_state_makefile
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmpdir:
      repo_root = os.path.join(tmpdir, "ws")
      brain_dir = os.path.join(tmpdir, "brain dir's")
      state_dir = os.path.join(repo_root, ".workflow", "state")
      os.makedirs(state_dir)
      os.makedirs(brain_dir)
      src_path = os.path.join(brain_dir, "plan.md")
      plan_text = make_canonical_plan_markdown().replace(
          "| `lib/gates/state_machine.py` | Library module | Validate plan on T20. |",
          "| `skills/makeflow/references/scars/process.md` | Tier 1 scar | Update scar. |",
      )
      with open(src_path, "w", encoding="utf-8") as fh:
        fh.write(plan_text)

      # CLI --src text mode (propagates non-blocking scar warning)
      out_txt, err_txt = io.StringIO(), io.StringIO()
      rc_txt = WorkflowGatesScript().execute(
          args=["--repo-root", repo_root, "sync-plan", "--src", src_path],
          stdout=out_txt,
          stderr=err_txt,
      )
      self.assertEqual(rc_txt, 0, err_txt.getvalue())
      self.assertIn("Synced ", out_txt.getvalue())
      self.assertIn("Plan validated:", out_txt.getvalue())
      self.assertIn("WARNING:", out_txt.getvalue())

      # CLI --json + --make-env reads SRC
      out_js, err_js = io.StringIO(), io.StringIO()
      with mock.patch.dict(os.environ, {"SRC": src_path}, clear=False):
        rc_js = WorkflowGatesScript().execute(
            args=["--repo-root", repo_root, "sync-plan", "--make-env", "--json"],
            stdout=out_js,
            stderr=err_js,
        )
      self.assertEqual(rc_js, 0, err_js.getvalue())
      payload = json.loads(out_js.getvalue())
      self.assertTrue(payload["synced"])
      self.assertTrue(payload["valid"])
      self.assertEqual(len(payload["warnings"]), 1)

      # CLI missing SRC -> exit 2 Vector 4 Reflex
      out_miss, err_miss = io.StringIO(), io.StringIO()
      rc_miss = WorkflowGatesScript().execute(
          args=["--repo-root", repo_root, "sync-plan", "--json"],
          stdout=out_miss,
          stderr=err_miss,
      )
      self.assertEqual(rc_miss, 2)
      miss_payload = json.loads(err_miss.getvalue())
      self.assertEqual(miss_payload["violation_code"], "MISSING_PLAN_SOURCE")

      # Real make -f .workflow/state/Makefile sync-plan SRC=... with spaces & single quote
      mk_path = os.path.join(state_dir, "Makefile")
      with open(mk_path, "w", encoding="utf-8") as fh:
        fh.write(generate_state_makefile(repo_root))
      plan_dst = os.path.join(state_dir, "20_plan.md")
      os.unlink(plan_dst)
      proc = subprocess.run(
          ["make", "-f", mk_path, "sync-plan", f"SRC={src_path}"],
          cwd=repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=15,
      )
      self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
      self.assertTrue(os.path.isfile(plan_dst))
      with open(plan_dst, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), plan_text)

      # Real make sync-plan with invalid SRC exits 2 and preserves 20_plan.md
      bad_src = os.path.join(brain_dir, "bad.md")
      with open(bad_src, "w", encoding="utf-8") as fh:
        fh.write("# Bad Plan\n")
      proc_bad = subprocess.run(
          ["make", "-f", mk_path, "sync-plan", f"SRC={bad_src}"],
          cwd=repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=15,
      )
      self.assertEqual(proc_bad.returncode, 2)
      self.assertIn("INVALID_PLAN_SPEC", proc_bad.stderr)
      with open(plan_dst, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), plan_text)


if __name__ == "__main__":
  unittest.main()

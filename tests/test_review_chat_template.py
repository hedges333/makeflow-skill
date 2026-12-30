#!/usr/bin/env python3
"""Hermetic tests for Target 42 and Target 45 chat display templates and checks (GH-410)."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.gates.state_machine import (
    RenderCardSpec,
    advance_workflow_target_outcome,
    render_next_action_card,
    run_makefile_advance,
)
from lib.gates.state_makefile import (
    ensure_git_exclude_workflow_dirs,
    generate_state_makefile,
)
from lib.report_renderers import render_critic_review_markdown
from lib.review_chat_template import (
    render_review_gate_template,
    render_t42_chat_template,
    render_t45_chat_template,
    validate_review_chat_response,
    validate_t42_chat_response,
    validate_t45_chat_response,
)


_VALID_T42_LIST = """## Target 42: Blocker Digest (Round 1 - VERDICT: REJECTED (1 BLOCKER))

Full review report: [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md)

### 1. Blocker Manifest

1. **`BLOCKER-1`** (`Architecture`, `lib/foo.py:42`)
   - **Wound**: Missing validation rejects valid records.
   - **Trap**: Parsed headings inside fenced code blocks.
   - **Diagnostic Invariant**: Track open backtick and tilde fences before matching headings.

### 2. Proposed Remediation Strategy

- **`BLOCKER-1` fix (`SCAR-ARCH-0009`)**: Add fence tracking in the line scanner with a failing Red unit test first.

### 3. Documentation Impact

- None.

### 4. Non-Blocking Observations (NBO) Summary (`SCAR-PROC-0108`)

1. **`NBO-1`** (`Reviewer Defense`, `lib/foo.py:10`)
   - **Observation**: Module docstring omits error conditions.
   - **Impact & Rationale**: Low risk and clarifies caller contract.
   - **Scope Relationship**: `Somewhat related`
   - **Proposed Disposition**: `Apply` - Add Raises section to docstring.
"""

_VALID_T42_TABLE = """## Target 42: Blocker Digest (Round 1 - VERDICT: REJECTED (1 BLOCKER))

Full review report: [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md)

### 1. Blocker Manifest

1. **`BLOCKER-1`** (`Verification`, `lib/bar.py:12`)
   - **Wound**: Edge case skips validation.
   - **Trap**: Empty string fell through default branch.
   - **Diagnostic Invariant**: Reject empty chat summaries explicitly.

### 2. Proposed Remediation Strategy

- **`BLOCKER-1` fix (`SCAR-ARCH-0009`)**: Guard empty text before parsing sections.

### 3. Documentation Impact

- Update `docs/usage.md` with Target 42 validation note.

### 4. Non-Blocking Observations (NBO) Summary (`SCAR-PROC-0108`)

| # | Observation | Location | Impact & Rationale | Scope Relationship | Proposed Disposition |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `NBO-1` | Helper name is vague. | `lib/bar.py:5` | Low risk readability item. | `Somewhat related` | `Skip` - Defer cleanup to later refactor. |
"""

_VALID_T42_ZERO_NBOS = """## Target 42: Blocker Digest (Round 1 - VERDICT: REJECTED (1 BLOCKER))

Full review report: `.workflow/state/40_critic_review.md`

### 1. Blocker Manifest

1. **`BLOCKER-1`** (`Intent`, `lib/baz.py:8`)
   - **Wound**: Requirement omitted.
   - **Trap**: Partial patch missed secondary target.
   - **Diagnostic Invariant**: Cover both targets in one module.

### 2. Proposed Remediation Strategy

- **`BLOCKER-1` fix (`SCAR-ARCH-0009`)**: Add missing target branch and unit tests.

### 3. Documentation Impact

- None.

### 4. Non-Blocking Observations (NBO) Summary (`SCAR-PROC-0108`)

- None.
"""

_VALID_T45_LIST = """Target 45 review sign-off summary. Full review: [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md).

### 1. Intent
Diff stays tightly scoped to the ticket requirements with documentation synced.

### 2. Verification
Hermetic unit tests pass with meaningful Red-Green coverage across all boundaries.

### 3. Architecture
New pure leaf module preserves one-way dependencies and avoids boolean flag creep.

### 4. Blast Radius
Sibling modules and existing callers remain backward compatible with zero regressions.

### 5. Reviewer Defense
Trade-offs and intentional non-changes are documented clearly in Simple English.

### 6. Immune Defenses & Crash Antibodies
Fence-aware line scanning and fail-open hook handling prevent runtime failures.

### Non-Blocking Observations (SCAR-PROC-0108)

1. **`NBO-1`** (`Architecture`, `lib/foo.py:22`)
   - **Observation**: Constant tuple could be sorted alphabetically.
   - **Impact & Rationale**: Purely cosmetic with zero behavioral impact.
   - **Scope Relationship**: `Totally unrelated`
   - **Proposed Disposition**: `Skip` - Conscious dismissal to keep diff minimal.
"""

_VALID_T45_TABLE = """Target 45 review sign-off summary. Full review: [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md).

### 1. Intent
Diff satisfies all ticket requirements cleanly.

### 2. Verification
All unit and integration tests pass hermetically.

### 3. Architecture
Module layout matches repository standards.

### 4. Blast Radius
No unintended impact on sibling callers.

### 5. Reviewer Defense
Docstrings and guides align with implementation.

### 6. Immune Defenses & Crash Antibodies
Exception handling and bounds checks hold under edge inputs.

### Non-Blocking Observations (SCAR-PROC-0108)

| # | Observation | Location | Impact & Rationale | Scope Relationship | Proposed Disposition |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `NBO-1` | Minor naming polish. | `lib/foo.py:22` | Negligible risk. | `Totally unrelated` | `Skip` - Conscious dismissal. |
"""

_VALID_T45_NO_NBOS = """Target 45 review sign-off summary. Full review: [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md).

### 1. Intent
Diff satisfies ticket requirements without scope creep.

### 2. Verification
All targeted and full regression tests pass.

### 3. Architecture
Design preserves existing interfaces and composition boundaries.

### 4. Blast Radius
Zero regressions across dependent modules.

### 5. Reviewer Defense
Documentation matches the implemented behavior.

### 6. Immune Defenses & Crash Antibodies
Defensive validation handles malformed inputs safely.
"""


class TestReviewChatTemplateRendererAndValidator(unittest.TestCase):
  """Tests Target 42 and Target 45 template rendering and fence-aware validation (GH-410)."""

  def test_render_t42_chat_template_supports_list_and_table_without_uppercase_complete(
      self,
  ) -> None:
    """Renders exact Section 5.2 four-section template for list and table formats."""
    list_tpl = render_t42_chat_template(
        "list", round_num=2, blockers_count=2, has_nbos=True
    )
    self.assertIn("Round 2 - VERDICT: REJECTED (2 BLOCKERS)", list_tpl)
    self.assertIn("### 1. Blocker Manifest", list_tpl)
    self.assertIn("**Wound**:", list_tpl)
    self.assertIn("**Trap**:", list_tpl)
    self.assertIn("**Diagnostic Invariant**:", list_tpl)
    self.assertIn("### 2. Proposed Remediation Strategy", list_tpl)
    self.assertIn("### 3. Documentation Impact", list_tpl)
    self.assertIn("### 4. Non-Blocking Observations (NBO) Summary", list_tpl)
    self.assertIn("**Observation**:", list_tpl)
    self.assertIn("**Impact & Rationale**:", list_tpl)
    self.assertIn("**Scope Relationship**:", list_tpl)
    self.assertIn("**Proposed Disposition**:", list_tpl)
    self.assertNotIn("COMPLETE", list_tpl)

    table_tpl = render_t42_chat_template(
        "table", round_num=1, blockers_count=1, has_nbos=True
    )
    self.assertIn("Round 1 - VERDICT: REJECTED (1 BLOCKER)", table_tpl)
    self.assertIn(
        "| # | Observation | Location | Impact & Rationale | Scope Relationship | Proposed Disposition |",
        table_tpl,
    )
    self.assertNotIn("COMPLETE", table_tpl)

  def test_render_t45_chat_template_includes_six_pillars_and_nbo_format(
      self,
  ) -> None:
    """Renders exact Section 6.2/6.3 six-pillar headings and list or table NBO section."""
    list_tpl = render_t45_chat_template("list", has_nbos=True)
    for heading in (
        "### 1. Intent",
        "### 2. Verification",
        "### 3. Architecture",
        "### 4. Blast Radius",
        "### 5. Reviewer Defense",
        "### 6. Immune Defenses & Crash Antibodies",
    ):
      self.assertIn(heading, list_tpl)
    self.assertIn("40_critic_review.md", list_tpl)
    self.assertIn("**Observation**:", list_tpl)
    self.assertIn("**Proposed Disposition**:", list_tpl)
    self.assertNotIn("COMPLETE", list_tpl)

    table_tpl = render_t45_chat_template("table", has_nbos=True)
    self.assertIn(
        "| # | Observation | Location | Impact & Rationale | Scope Relationship | Proposed Disposition |",
        table_tpl,
    )
    self.assertNotIn("COMPLETE", table_tpl)

  def test_render_review_gate_template_dispatches_from_review_payload(
      self,
  ) -> None:
    """Dispatches T42 and T45 templates from canonical review JSON and returns empty for others."""
    t42_out = render_review_gate_template(
        "T42",
        "table",
        review_data={
            "round": 3,
            "blockers": [{"id": "BLOCKER-1"}, {"id": "BLOCKER-2"}],
            "non_blocking_observations": [{"id": "NBO-1"}],
        },
    )
    self.assertIn("Round 3 - VERDICT: REJECTED (2 BLOCKERS)", t42_out)
    self.assertIn("| # | Observation |", t42_out)

    t45_out = render_review_gate_template(
        "T45",
        "list",
        review_data={"round": 1, "blockers": [], "non_blocking_observations": []},
    )
    self.assertIn("### 4. Blast Radius", t45_out)
    self.assertEqual(render_review_gate_template("T30", "list"), "")

  def test_validate_t42_accepts_valid_list_table_and_zero_nbo_responses(
      self,
  ) -> None:
    """Accepts conforming T42 Blocker Digests across list, table, and zero-NBO None cases."""
    res_list = validate_t42_chat_response(
        _VALID_T42_LIST, nbo_display_format="list", has_nbos=True
    )
    self.assertTrue(res_list.valid, res_list.errors)
    self.assertEqual(res_list.errors, ())

    res_table = validate_t42_chat_response(
        _VALID_T42_TABLE, nbo_display_format="table", has_nbos=True
    )
    self.assertTrue(res_table.valid, res_table.errors)

    res_none = validate_t42_chat_response(
        _VALID_T42_ZERO_NBOS, nbo_display_format="list", has_nbos=False
    )
    self.assertTrue(res_none.valid, res_none.errors)

    res_none_unknown = validate_t42_chat_response(
        _VALID_T42_ZERO_NBOS, nbo_display_format="table", has_nbos=None
    )
    self.assertTrue(res_none_unknown.valid, res_none_unknown.errors)

  def test_validate_t42_rejects_missing_sections_fields_and_nbo_format_mismatch(
      self,
  ) -> None:
    """Rejects ad-hoc T42 summaries, missing blocker fields, and list/table mismatches."""
    adhoc = "The critic found 1 blocker in lib/foo.py. Should I fix it?"
    res_adhoc = validate_t42_chat_response(adhoc, nbo_display_format="list")
    self.assertFalse(res_adhoc.valid)
    self.assertEqual(len(res_adhoc.missing_sections), 4)

    # Missing Trap and Diagnostic Invariant in Blocker Manifest
    missing_fields = _VALID_T42_ZERO_NBOS.replace(
        "   - **Trap**: Partial patch missed secondary target.\n", ""
    ).replace(
        "   - **Diagnostic Invariant**: Cover both targets in one module.\n", ""
    )
    res_fields = validate_t42_chat_response(
        missing_fields, nbo_display_format="list", has_nbos=False
    )
    self.assertFalse(res_fields.valid)
    self.assertIn("Trap", res_fields.missing_fields)
    self.assertIn("Diagnostic Invariant", res_fields.missing_fields)

    # List NBOs when table format is configured -> rejected
    res_wrong_table = validate_t42_chat_response(
        _VALID_T42_LIST, nbo_display_format="table", has_nbos=True
    )
    self.assertFalse(res_wrong_table.valid)
    self.assertTrue(any("table" in err.lower() for err in res_wrong_table.errors))

    # Table NBOs when list format is configured -> rejected
    res_wrong_list = validate_t42_chat_response(
        _VALID_T42_TABLE, nbo_display_format="list", has_nbos=True
    )
    self.assertFalse(res_wrong_list.valid)
    self.assertTrue(any("list" in err.lower() for err in res_wrong_list.errors))

    # Zero-NBO "None" text when canonical review actually has NBOs -> rejected
    res_hidden_nbo = validate_t42_chat_response(
        _VALID_T42_ZERO_NBOS, nbo_display_format="list", has_nbos=True
    )
    self.assertFalse(res_hidden_nbo.valid)

  def test_validate_t42_and_t45_ignore_headings_inside_fenced_code_blocks(
      self,
  ) -> None:
    """Tracks CommonMark backtick and tilde fences so code examples never spoof headings (SCAR-LOCAL-DATA-0001)."""
    fenced_t42 = (
        "Here is an example template:\n\n"
        "```markdown\n"
        + _VALID_T42_LIST
        + "```\n"
    )
    res_t42 = validate_t42_chat_response(fenced_t42, nbo_display_format="list")
    self.assertFalse(res_t42.valid)
    self.assertEqual(len(res_t42.missing_sections), 4)

    fenced_t45 = "~~~markdown\n" + _VALID_T45_LIST + "~~~\n"
    res_t45 = validate_t45_chat_response(fenced_t45, nbo_display_format="list")
    self.assertFalse(res_t45.valid)
    self.assertEqual(len(res_t45.missing_sections), 6)

  def test_validate_t45_checks_six_pillars_review_link_and_nbo_format(
      self,
  ) -> None:
    """Validates T45 six canonical headings, 40_critic_review.md reference, and NBO format."""
    self.assertTrue(
        validate_t45_chat_response(
            _VALID_T45_LIST, nbo_display_format="list", has_nbos=True
        ).valid
    )
    self.assertTrue(
        validate_t45_chat_response(
            _VALID_T45_TABLE, nbo_display_format="table", has_nbos=True
        ).valid
    )
    self.assertTrue(
        validate_t45_chat_response(
            _VALID_T45_NO_NBOS, nbo_display_format="list", has_nbos=False
        ).valid
    )

    # Missing 40_critic_review.md link
    no_link = _VALID_T45_NO_NBOS.replace("40_critic_review.md", "review.txt")
    res_no_link = validate_t45_chat_response(
        no_link, nbo_display_format="list", has_nbos=False
    )
    self.assertFalse(res_no_link.valid)
    self.assertTrue(any("40_critic_review.md" in err for err in res_no_link.errors))

    # Missing Blast Radius canary heading
    no_blast = _VALID_T45_NO_NBOS.replace("### 4. Blast Radius", "### 4. Risk")
    res_no_blast = validate_t45_chat_response(
        no_blast, nbo_display_format="list", has_nbos=False
    )
    self.assertFalse(res_no_blast.valid)
    self.assertIn("### 4. Blast Radius", res_no_blast.missing_sections)

    # Missing NBO section when review JSON has NBOs
    res_missing_nbo = validate_t45_chat_response(
        _VALID_T45_NO_NBOS, nbo_display_format="list", has_nbos=True
    )
    self.assertFalse(res_missing_nbo.valid)

    # Format mismatch on T45 NBOs
    res_t45_mismatch = validate_t45_chat_response(
        _VALID_T45_LIST, nbo_display_format="table", has_nbos=True
    )
    self.assertFalse(res_t45_mismatch.valid)

    # Unknown target raises ValueError
    with self.assertRaises(ValueError):
      validate_review_chat_response("T99", "text")

  def test_validate_zero_nbo_notices_with_trailing_pause_gate_prose_and_variants(
      self,
  ) -> None:
    """Accepts zero-NBO notices with trailing pause-gate prose and rejects bogus or hidden NBOs (GH-509)."""
    t42_rendered_with_prompt = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        (
            "- None. (0 non-blocking observations in canonical 40_critic_review.json.)\n\n"
            "Please confirm if I may proceed with remediation, or review "
            "40_critic_review.md with `/artifact`."
        ),
    )
    t42_rendered_with_hr_and_choices = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        (
            "- None. (0 non-blocking observations in canonical 40_critic_review.json.)\n\n"
            "---\n\n"
            "Reply to direct next steps:\n"
            "1. Proceed with remediation.\n"
            "2. Reject blocker as counterfeit."
        ),
    )
    for fmt in ("list", "table"):
      for has_nbos in (False, None):
        for body in (t42_rendered_with_prompt, t42_rendered_with_hr_and_choices):
          with self.subTest(case="t42_trailing", fmt=fmt, has_nbos=has_nbos):
            res = validate_t42_chat_response(
                body, nbo_display_format=fmt, has_nbos=has_nbos
            )
            self.assertTrue(res.valid, res.errors)

    for variant in (
        "Non-Blocking Observations: None (0 NBOs in canonical 40_critic_review.json).",
        "**Non-Blocking Observations**: None (0 NBOs).",
        "**Non-Blocking Observations:** None (0 NBOs).",
        "- 0 non-blocking observations in canonical 40_critic_review.json.",
        "- Zero non-blocking observations.",
        "- Zero NBOs.",
        "- No NBOs reported.",
        "- **None.** (0 NBOs)",
    ):
      doc = _VALID_T42_ZERO_NBOS.replace(
          "- None.",
          f"{variant}\n\nPlease reply to proceed with Target 30 remediation.",
      )
      for fmt in ("list", "table"):
        for has_nbos in (False, None):
          with self.subTest(
              case="t42_variant", variant=variant, fmt=fmt, has_nbos=has_nbos
          ):
            res = validate_t42_chat_response(
                doc, nbo_display_format=fmt, has_nbos=has_nbos
            )
            self.assertTrue(res.valid, res.errors)

    # Zero-NBO narrative prose under has_nbos=False is accepted without requiring NBO-1
    t42_prose_zero = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        "Canonical 40_critic_review.json reports 0 non-blocking observations.\n\nReply to proceed.",
    )
    for fmt in ("list", "table"):
      res_prose = validate_t42_chat_response(
          t42_prose_zero, nbo_display_format=fmt, has_nbos=False
      )
      self.assertTrue(res_prose.valid, res_prose.errors)

    # Target 45 with explicit NBO heading, zero-NBO notice, and trailing approval prompt
    for notice in (
        "- None. (0 non-blocking observations in canonical 40_critic_review.json.)",
        "Non-Blocking Observations: None (0 NBOs in canonical 40_critic_review.json).",
    ):
      t45_zero_heading = (
          _VALID_T45_NO_NBOS
          + "\n### Non-Blocking Observations (SCAR-PROC-0108)\n\n"
          + notice
          + "\n\nPlease reply to approve advancing to Target 50."
      )
      for fmt in ("list", "table"):
        for has_nbos in (False, None):
          with self.subTest(case="t45_heading", notice=notice, fmt=fmt, has_nbos=has_nbos):
            res_t45 = validate_t45_chat_response(
                t45_zero_heading, nbo_display_format=fmt, has_nbos=has_nbos
            )
            self.assertTrue(res_t45.valid, res_t45.errors)

    # When has_nbos=False, empty body, unrelated placeholder text (even with trailing bare 'none'),
    # or fabricated NBO entries/tables fail with truthful errors
    t42_empty_nbo = _VALID_T42_ZERO_NBOS.replace("- None.", "")
    res_empty = validate_t42_chat_response(
        t42_empty_nbo, nbo_display_format="list", has_nbos=False
    )
    self.assertFalse(res_empty.valid)
    self.assertIn("empty", " ".join(res_empty.errors).lower())

    t42_placeholder = _VALID_T42_ZERO_NBOS.replace("- None.", "TBD")
    t42_placeholder_trailing_none = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        "TBD\n\nPlease confirm if none of the blockers are counterfeit.",
    )
    for bad_placeholder in (t42_placeholder, t42_placeholder_trailing_none):
      for fmt in ("list", "table"):
        res_tbd = validate_t42_chat_response(
            bad_placeholder, nbo_display_format=fmt, has_nbos=False
        )
        self.assertFalse(res_tbd.valid)
        joined = " ".join(res_tbd.errors)
        self.assertIn("0 non-blocking observations", joined)
        self.assertNotIn("NBO-1", joined)

    res_fake_nbo = validate_t42_chat_response(
        _VALID_T42_LIST, nbo_display_format="list", has_nbos=False
    )
    self.assertFalse(res_fake_nbo.valid)
    self.assertIn("0 non-blocking observations", " ".join(res_fake_nbo.errors))

    t42_fake_table_without_nbo_id = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        (
            "| # | Observation | Location | Impact & Rationale | Scope Relationship | Proposed Disposition |\n"
            "| :--- | :--- | :--- | :--- | :--- | :--- |\n"
            "| 1 | None | `lib/foo.py:1` | Low. | `Somewhat related` | `Skip` - Defer. |"
        ),
    )
    res_fake_table = validate_t42_chat_response(
        t42_fake_table_without_nbo_id, nbo_display_format="table", has_nbos=False
    )
    self.assertFalse(res_fake_table.valid)
    self.assertIn("0 non-blocking observations", " ".join(res_fake_table.errors))

    # Inline NBO-<n> token on a single '- None.' line or multi-line '- None.' + NBO-1 fails cleanly
    t42_inline_nbo_marker = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        "- None. (see NBO-1 for details)",
    )
    res_inline_false = validate_t42_chat_response(
        t42_inline_nbo_marker, nbo_display_format="list", has_nbos=False
    )
    self.assertFalse(res_inline_false.valid)
    self.assertIn("0 non-blocking observations", " ".join(res_inline_false.errors))

    res_inline_none = validate_t42_chat_response(
        t42_inline_nbo_marker, nbo_display_format="list", has_nbos=None
    )
    self.assertFalse(res_inline_none.valid)
    self.assertIn("Observation", res_inline_none.missing_fields)

    # When has_nbos=None or False, contradictory '- None.' followed by NBO-1 or table fails
    t42_contradictory_list = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        "- None.\n1. **`NBO-1`** (`Architecture`, `lib/foo.py:1`)\n   - Missing structured fields.",
    )
    res_contra_false = validate_t42_chat_response(
        t42_contradictory_list, nbo_display_format="list", has_nbos=False
    )
    self.assertFalse(res_contra_false.valid)
    self.assertIn("0 non-blocking observations", " ".join(res_contra_false.errors))

    res_contra_list = validate_t42_chat_response(
        t42_contradictory_list, nbo_display_format="list", has_nbos=None
    )
    self.assertFalse(res_contra_list.valid)
    self.assertIn("Observation", res_contra_list.missing_fields)

    t42_contradictory_table = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        (
            "- None.\n"
            "| # | Observation | Location | Impact & Rationale | Scope Relationship | Proposed Disposition |\n"
            "| :--- | :--- | :--- | :--- | :--- | :--- |\n"
            "| `NBO-1` | Note. | `lib/foo.py:1` | Low. | `Somewhat related` | `Skip` - Defer. |"
        ),
    )
    res_contra_table = validate_t42_chat_response(
        t42_contradictory_table, nbo_display_format="list", has_nbos=None
    )
    self.assertFalse(res_contra_table.valid)
    self.assertTrue(any("table" in err.lower() for err in res_contra_table.errors))

    # When has_nbos=True, '- None.' with trailing pause-gate prose still fails strictly
    res_hidden_with_prompt = validate_t42_chat_response(
        t42_rendered_with_prompt, nbo_display_format="list", has_nbos=True
    )
    self.assertFalse(res_hidden_with_prompt.valid)
    self.assertIn("states None", " ".join(res_hidden_with_prompt.errors))


def _write_json(path: str, data: object) -> None:
  """Writes JSON text to path, creating parent directories as needed."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    json.dump(data, fh, indent=2)
    fh.write("\n")


def _seed_critic_review(
    state_dir: str,
    *,
    verdict: str,
    blocker_count: int,
    nbo_count: int,
    round_num: int = 1,
) -> None:
  """Writes canonical 40_critic_review.json and 40_critic_review.md into state_dir."""
  blockers = [
      {
          "id": f"BLOCKER-{idx}",
          "pillar": "Verification",
          "location": "lib/sample.py:10",
          "wound": f"Missing edge check {idx}.",
          "trap": "Assumed nominal input.",
          "diagnostic_invariant": "Reject malformed input.",
      }
      for idx in range(1, blocker_count + 1)
  ]
  nbos = [
      {
          "id": f"NBO-{idx}",
          "pillar": "Reviewer Defense",
          "location": "lib/sample.py:2",
          "relationship": "Somewhat related",
          "disposition": "Skip",
          "summary": f"Minor docstring note {idx}.",
          "recommended_action": "Skip for now.",
      }
      for idx in range(1, nbo_count + 1)
  ]
  payload = {
      "round": round_num,
      "verdict": verdict,
      "pillars": {
          "intent": "Scoped diff matches ticket requirements cleanly.",
          "verification": "Hermetic unit tests verify behavior cleanly.",
          "architecture": "Changes follow existing module boundaries.",
          "blast_radius": "Sibling callers remain unaffected.",
          "reviewer_defense": "Documentation and error paths stay clear.",
          "immune_defenses": "Defensive validation and clean teardown hold.",
      },
      "blockers": blockers,
      "non_blocking_observations": nbos,
  }
  _write_json(os.path.join(state_dir, "40_critic_review.json"), payload)
  with open(
      os.path.join(state_dir, "40_critic_review.md"), "w", encoding="utf-8"
  ) as fh:
    fh.write(render_critic_review_markdown(payload))


def _init_temp_git_repo(repo_dir: str) -> str:
  """Initializes a hermetic local Git repository and returns its tree SHA."""
  for args in (
      ("init", "-q"),
      ("config", "user.email", "test@example.com"),
      ("config", "user.name", "Makeflow Test"),
      ("config", "commit.gpgsign", "false"),
      ("branch", "-M", "main"),
  ):
    subprocess.run(
        ["git", *args], cwd=repo_dir, capture_output=True, text=True, check=True
    )
  with open(os.path.join(repo_dir, "README.md"), "w", encoding="utf-8") as fh:
    fh.write("# Test\n")
  subprocess.run(
      ["git", "add", "README.md"],
      cwd=repo_dir,
      capture_output=True,
      text=True,
      check=True,
  )
  subprocess.run(
      ["git", "commit", "-q", "-m", "chore: init"],
      cwd=repo_dir,
      capture_output=True,
      text=True,
      check=True,
  )
  proc = subprocess.run(
      ["git", "write-tree"],
      cwd=repo_dir,
      capture_output=True,
      text=True,
      check=True,
  )
  return proc.stdout.strip()


class TestGateAndReaderboardTemplateInjection(unittest.TestCase):
  """Tests T42/T45 chat display template injection in gates and 99_next_action.md (GH-410)."""

  def test_render_next_action_card_injects_t42_and_t45_templates_by_config(
      self,
  ) -> None:
    """Injects Section 5.2 and 6.2/6.3 templates into 99_next_action.md honoring nboDisplayFormat."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      _write_json(
          os.path.join(ws_dir, ".workflow", "config.json"),
          {"review": {"nboDisplayFormat": "table"}},
      )
      _seed_critic_review(
          state_dir, verdict="REJECTED", blocker_count=2, nbo_count=1, round_num=2
      )

      t42_card = render_next_action_card(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T42",
              previous_target="T40",
              workspace_dir=ws_dir,
          )
      )
      self.assertIn("## Required Chat Display Template", t42_card)
      self.assertIn("Round 2 - VERDICT: REJECTED (2 BLOCKERS)", t42_card)
      self.assertIn("### 1. Blocker Manifest", t42_card)
      self.assertIn("### 2. Proposed Remediation Strategy", t42_card)
      self.assertIn("### 3. Documentation Impact", t42_card)
      self.assertIn("### 4. Non-Blocking Observations (NBO) Summary", t42_card)
      self.assertIn("| # | Observation | Location |", t42_card)
      self.assertNotIn("COMPLETE", t42_card)

      _write_json(
          os.path.join(ws_dir, ".workflow", "config.json"),
          {"review": {"nboDisplayFormat": "list"}},
      )
      _seed_critic_review(
          state_dir, verdict="APPROVED", blocker_count=0, nbo_count=1, round_num=3
      )
      t45_card = render_next_action_card(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T45",
              previous_target="T40",
              workspace_dir=ws_dir,
          )
      )
      self.assertIn("## Required Chat Display Template", t45_card)
      self.assertIn("### 4. Blast Radius", t45_card)
      self.assertIn("**Proposed Disposition**:", t45_card)
      self.assertNotIn("COMPLETE", t45_card)

      t30_card = render_next_action_card(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T30",
              previous_target="T20",
              workspace_dir=ws_dir,
          )
      )
      self.assertNotIn("## Required Chat Display Template", t30_card)

  def test_advance_and_makefile_advance_preserve_multiline_t42_and_t45_templates(
      self,
  ) -> None:
    """Appends T42/T45 chat templates to gate output and preserves them through run_makefile_advance."""
    with tempfile.TemporaryDirectory() as ws_dir:
      tree_sha = _init_temp_git_repo(ws_dir)
      ensure_git_exclude_workflow_dirs(ws_dir)
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "Makefile"), "w", encoding="utf-8"
      ) as fh:
        fh.write(generate_state_makefile(ws_dir))
      _write_json(
          os.path.join(ws_dir, ".workflow", "config.json"),
          {"review": {"nboDisplayFormat": "table"}},
      )
      subprocess.run(
          ["git", "add", ".workflow/config.json"],
          cwd=ws_dir,
          capture_output=True,
          text=True,
          check=True,
      )
      tree_sha = subprocess.run(
          ["git", "write-tree"],
          cwd=ws_dir,
          capture_output=True,
          text=True,
          check=True,
      ).stdout.strip()
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(tree_sha + "\n")

      _seed_critic_review(
          state_dir, verdict="REJECTED", blocker_count=1, nbo_count=1, round_num=1
      )
      t42_out = advance_workflow_target_outcome(
          "T40",
          "T42",
          evidence={"blockersCount": 1, "skipMainFetch": True},
          workspace_dir=ws_dir,
          state_dir=state_dir,
      )
      self.assertTrue(t42_out.ok, t42_out.message)
      self.assertIn("### 1. Blocker Manifest", t42_out.message)
      self.assertIn("**Diagnostic Invariant**:", t42_out.message)
      self.assertIn("| # | Observation | Location |", t42_out.message)

      _seed_critic_review(
          state_dir, verdict="APPROVED", blocker_count=0, nbo_count=1, round_num=2
      )
      ok_mk, mk_msg = run_makefile_advance(
          "T40",
          "T45",
          evidence={"blockersCount": 0, "skipMainFetch": True},
          workspace_dir=ws_dir,
          state_dir=state_dir,
      )
      self.assertTrue(ok_mk, mk_msg)
      self.assertTrue(mk_msg.startswith("SUCCESS:"))
      self.assertIn("### 6. Immune Defenses & Crash Antibodies", mk_msg)
      self.assertIn("| # | Observation | Location |", mk_msg)


def _write_jsonl(path: str, records: list) -> None:
  """Writes JSONL transcript step dictionaries to path."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as fh:
    for rec in records:
      fh.write(json.dumps(rec) + "\n")


class TestTranscriptAuditReviewChatTemplates(unittest.TestCase):
  """Tests transcript-audit T42/T45 chat conformance checks and CLI flags (GH-410)."""

  def test_extract_and_audit_review_chat_templates_detects_conforming_and_violating_turns(
      self,
  ) -> None:
    """Audits T42 and T45 pause-gate chat presentations against Section 5.2, 6.2/6.3, and nboDisplayFormat."""
    from lib.transcript_audit import (
        AuditTranscriptsScript,
        audit_active_session,
        audit_transcripts,
        build_session_audit_summary,
        extract_review_chat_template_checks,
        format_audit_report,
        format_session_audit_summary,
        strip_session_audit_paths,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      _write_json(
          os.path.join(ws_dir, ".workflow", "config.json"),
          {"review": {"nboDisplayFormat": "list"}},
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Review code"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {
                          "CommandLine": (
                              "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=1"
                          )
                      },
                  }],
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": "Command exited with code 0.\nSUCCESS: Target transition T40 -> T42 passed.",
              },
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "Ad-hoc blocker summary without four sections.",
                  "tool_calls": [],
              },
              {
                  "step_index": 5,
                  "type": "USER_INPUT",
                  "content": "Fix it.",
              },
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {
                          "CommandLine": (
                              "make -f .workflow/state/Makefile approved-review BLOCKERS=0"
                          )
                      },
                  }],
              },
              {
                  "step_index": 7,
                  "type": "GENERIC",
                  "content": "Command exited with code 0.\nSUCCESS: Target transition T40 -> T45 passed.",
              },
              {
                  "step_index": 8,
                  "type": "PLANNER_RESPONSE",
                  "content": _VALID_T45_LIST,
                  "tool_calls": [],
              },
              {
                  "step_index": 9,
                  "type": "USER_INPUT",
                  "content": "Approved.",
              },
          ],
      )

      checks = extract_review_chat_template_checks(
          transcript_path, nbo_display_format="list", state_dir=state_dir
      )
      self.assertEqual(len(checks), 2)
      self.assertEqual(checks[0].target, "T42")
      self.assertFalse(checks[0].valid)
      self.assertEqual(len(checks[0].missing_sections), 4)
      self.assertEqual(checks[1].target, "T45")
      self.assertTrue(checks[1].valid, checks[1].errors)

      # Re-checking the same transcript with table format flags the list-formatted T45 NBOs
      checks_table = extract_review_chat_template_checks(
          transcript_path, nbo_display_format="table", state_dir=state_dir
      )
      self.assertFalse(checks_table[1].valid)

      report = audit_transcripts(
          transcript_path,
          include_review_templates=True,
          nbo_display_format="list",
      )
      self.assertIsNotNone(report.review_chat_templates)
      assert report.review_chat_templates is not None
      self.assertEqual(report.review_chat_templates.total_checked, 2)
      self.assertEqual(report.review_chat_templates.conforming, 1)
      self.assertEqual(report.review_chat_templates.violations, 1)
      self.assertIn("review_chat_templates", report.to_dict())
      self.assertIn("Review Chat Template Summary:", format_audit_report(report))

      active_report = audit_active_session(
          state_dir, transcript_path=transcript_path
      )
      self.assertIsNotNone(active_report)
      assert active_report is not None
      self.assertIsNotNone(active_report.review_chat_templates)
      summary = build_session_audit_summary(active_report, include_path=True)
      self.assertEqual(
          summary["review_chat_templates"],
          {"total_checked": 2, "conforming": 1, "violations": 1},
      )
      portable = strip_session_audit_paths(summary)
      self.assertEqual(
          portable["review_chat_templates"],
          {"total_checked": 2, "conforming": 1, "violations": 1},
      )
      self.assertIn(
          "review_templates(checked=2, conforming=1, violations=1)",
          format_session_audit_summary(summary),
      )

      stdout_buf = io.StringIO()
      stderr_buf = io.StringIO()
      rc = AuditTranscriptsScript().execute(
          args=[
              "--path",
              transcript_path,
              "--review-templates",
              "--nbo-format",
              "list",
              "--json",
          ],
          stdout=stdout_buf,
          stderr=stderr_buf,
      )
      self.assertEqual(rc, 0, stderr_buf.getvalue())
      cli_payload = json.loads(stdout_buf.getvalue())
      self.assertEqual(cli_payload["review_chat_templates"]["violations"], 1)


class TestPreToolUseReviewChatTemplateGuard(unittest.TestCase):
  """Tests PreToolUse T42->T30 and T45->T50 chat template enforcement and recovery (GH-410)."""

  def test_pre_tool_use_denies_adhoc_t42_and_allows_recovery_presentation(
      self,
  ) -> None:
    """Denies T42->T30 when T42 chat digest omits Section 5.2 sections and allows compliant recovery."""
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import (
        evaluate_review_chat_template_boundary,
        record_gate_entry,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      _write_json(
          os.path.join(ws_dir, ".workflow", "config.json"),
          {"review": {"nboDisplayFormat": "list"}},
      )
      _seed_critic_review(
          state_dir, verdict="REJECTED", blocker_count=1, nbo_count=1, round_num=1
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # Fails open when transcript is absent
      ok_missing, _ = evaluate_review_chat_template_boundary(
          "T42", "T30", "", state_dir=state_dir
      )
      self.assertTrue(ok_missing)

      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Run review"},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "",
              "tool_calls": [{
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=1"
                      )
                  },
              }],
          },
          {
              "step_index": 3,
              "type": "PLANNER_RESPONSE",
              "content": "Found 1 blocker in lib/sample.py. Proceed?",
              "tool_calls": [],
          },
      ]
      _write_jsonl(transcript_path, steps)
      record_gate_entry(state_dir, "T40", "T42", transcript_path=transcript_path)

      steps.append({
          "step_index": 4,
          "type": "USER_INPUT",
          "content": "Proceed with remediation.",
      })
      _write_jsonl(transcript_path, steps)

      exit_payload = {
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile implementation-diff FROM=T42 APPROVED=1"
                  )
              },
          },
      }
      deny_res = evaluate_tool_call(exit_payload)
      self.assertEqual(deny_res["decision"], "deny", deny_res)
      self.assertIn("REVIEW_CHAT_TEMPLATE_VIOLATION", deny_res["reason"])
      self.assertIn("Blocker Manifest", deny_res["reason"])

      # Recovery: compliant four-section Blocker Digest emitted after denial unlocks T42->T30
      steps.append({
          "step_index": 5,
          "type": "PLANNER_RESPONSE",
          "content": _VALID_T42_LIST,
          "tool_calls": [{
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile implementation-diff FROM=T42 APPROVED=1"
                  )
              },
          }],
      })
      _write_jsonl(transcript_path, steps)

      allow_res = evaluate_tool_call(exit_payload)
      self.assertEqual(allow_res["decision"], "allow", allow_res)

  def test_pre_tool_use_enforces_t45_six_pillars_and_table_nbo_format(
      self,
  ) -> None:
    """Denies T45->T50 when NBOs violate configured table format and allows compliant table response."""
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import record_gate_entry

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      _write_json(
          os.path.join(ws_dir, ".workflow", "config.json"),
          {"review": {"nboDisplayFormat": "table"}},
      )
      _seed_critic_review(
          state_dir, verdict="APPROVED", blocker_count=0, nbo_count=1, round_num=1
      )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Review code"},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "",
              "tool_calls": [{
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile approved-review BLOCKERS=0"
                      )
                  },
              }],
          },
          {
              "step_index": 3,
              "type": "PLANNER_RESPONSE",
              "content": _VALID_T45_LIST,
              "tool_calls": [],
          },
      ]
      _write_jsonl(transcript_path, steps)
      record_gate_entry(state_dir, "T40", "T45", transcript_path=transcript_path)

      steps.append({
          "step_index": 4,
          "type": "USER_INPUT",
          "content": "Review approved.",
      })
      _write_jsonl(transcript_path, steps)

      exit_payload = {
          "transcriptPath": transcript_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile commit FROM=T45 APPROVED=1"
                  )
              },
          },
      }
      deny_res = evaluate_tool_call(exit_payload)
      self.assertEqual(deny_res["decision"], "deny", deny_res)
      self.assertIn("REVIEW_CHAT_TEMPLATE_VIOLATION", deny_res["reason"])
      self.assertIn("table", deny_res["reason"].lower())

      # Re-presenting with the required six-column table satisfies PreToolUse
      steps.append({
          "step_index": 5,
          "type": "PLANNER_RESPONSE",
          "content": _VALID_T45_TABLE,
          "tool_calls": [],
      })
      _write_jsonl(transcript_path, steps)
      allow_res = evaluate_tool_call(exit_payload)
      self.assertEqual(allow_res["decision"], "allow", allow_res)

  def test_pre_tool_use_allows_cross_session_resume_and_resolves_truncated_full_transcript(
      self,
  ) -> None:
    """Fails open on cross-session resume without gate entry and reads transcript_full.jsonl on truncation."""
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import record_gate_entry

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      _write_json(
          os.path.join(ws_dir, ".workflow", "config.json"),
          {"review": {"nboDisplayFormat": "list"}},
      )

      # 1. Cross-session resume: fresh session transcript has no T45 entry
      fresh_transcript = os.path.join(ws_dir, "fresh", "transcript.jsonl")
      _write_jsonl(
          fresh_transcript,
          [{"step_index": 1, "type": "USER_INPUT", "content": "Review approved."}],
      )
      resume_res = evaluate_tool_call({
          "transcriptPath": fresh_transcript,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile commit FROM=T45 APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(resume_res["decision"], "allow", resume_res)

      # 2. Compact transcript with truncated PLANNER_RESPONSE recovers full text from transcript_full.jsonl
      logs_dir = os.path.join(ws_dir, "logs")
      compact_path = os.path.join(logs_dir, "transcript.jsonl")
      full_path = os.path.join(logs_dir, "transcript_full.jsonl")
      compact_steps = [
          {"step_index": 1, "type": "USER_INPUT", "content": "Review"},
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "",
              "tool_calls": [{
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=1"
                      )
                  },
              }],
          },
          {
              "step_index": 3,
              "type": "PLANNER_RESPONSE",
              "content": "## Target 42: Blocker Digest (truncated...)",
              "truncated_fields": ["content"],
              "tool_calls": [],
          },
      ]
      _write_jsonl(compact_path, compact_steps)
      _write_jsonl(
          full_path,
          [
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": _VALID_T42_LIST,
                  "tool_calls": [],
              }
          ],
      )
      record_gate_entry(state_dir, "T40", "T42", transcript_path=compact_path)
      compact_steps.append(
          {"step_index": 4, "type": "USER_INPUT", "content": "Fix it."}
      )
      _write_jsonl(compact_path, compact_steps)

      trunc_res = evaluate_tool_call({
          "transcriptPath": compact_path,
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile implementation-diff FROM=T42 APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(trunc_res["decision"], "allow", trunc_res)

  def test_pre_tool_use_allows_t42_and_t45_zero_nbo_templates_and_denies_non_empty_nbos(
      self,
  ) -> None:
    """Allows T42->T30 and T45->T50 with empty non_blocking_observations across list/table and keeps non-empty strict (GH-509)."""
    from lib.guards.pre_tool_guard import evaluate_tool_call
    from lib.guards.turn_boundary import record_gate_entry

    t42_zero_nbo_chat = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        (
            "- None. (0 non-blocking observations in canonical 40_critic_review.json.)\n\n"
            "Please confirm if I may proceed with Target 30 remediation."
        ),
    )
    t45_zero_nbo_chat = (
        _VALID_T45_NO_NBOS
        + "\n### Non-Blocking Observations (SCAR-PROC-0108)\n\n"
        + "- None. (0 non-blocking observations in canonical 40_critic_review.json.)\n\n"
        + "Please reply to approve advancing to Target 50."
    )
    t42_incomplete_list_chat = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        "1. **`NBO-1`** (`Reviewer Defense`, `lib/sample.py:2`)\n   - **Observation**: Missing docstring note.",
    )
    t45_incomplete_list_chat = (
        _VALID_T45_NO_NBOS
        + "\n### Non-Blocking Observations (SCAR-PROC-0108)\n\n"
        + "1. **`NBO-1`** (`Reviewer Defense`, `lib/sample.py:2`)\n"
        + "   - **Observation**: Missing docstring note."
    )

    for nbo_fmt in ("list", "table"):
      with self.subTest(gate="T42", nbo_fmt=nbo_fmt):
        with tempfile.TemporaryDirectory() as ws_dir:
          state_dir = os.path.join(ws_dir, ".workflow", "state")
          os.makedirs(state_dir, exist_ok=True)
          _write_json(
              os.path.join(ws_dir, ".workflow", "config.json"),
              {"review": {"nboDisplayFormat": nbo_fmt}},
          )
          _seed_critic_review(
              state_dir, verdict="REJECTED", blocker_count=1, nbo_count=0, round_num=3
          )
          transcript_path = os.path.join(ws_dir, "transcript.jsonl")
          steps = [
              {"step_index": 1, "type": "USER_INPUT", "content": "Run review"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {
                          "CommandLine": (
                              "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=1"
                          )
                      },
                  }],
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": t42_zero_nbo_chat,
                  "tool_calls": [],
              },
          ]
          _write_jsonl(transcript_path, steps)
          record_gate_entry(state_dir, "T40", "T42", transcript_path=transcript_path)
          steps.append({
              "step_index": 4,
              "type": "USER_INPUT",
              "content": "Proceed with remediation.",
          })
          _write_jsonl(transcript_path, steps)

          exit_payload = {
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile implementation-diff FROM=T42 APPROVED=1"
                      )
                  },
              },
          }
          allow_res = evaluate_tool_call(exit_payload)
          self.assertEqual(allow_res["decision"], "allow", allow_res)

          # Non-empty NBOs in canonical JSON must deny '- None.' and incomplete structured fields
          _seed_critic_review(
              state_dir, verdict="REJECTED", blocker_count=1, nbo_count=1, round_num=3
          )
          deny_none = evaluate_tool_call(exit_payload)
          self.assertEqual(deny_none["decision"], "deny", deny_none)
          self.assertIn("REVIEW_CHAT_TEMPLATE_VIOLATION", deny_none["reason"])
          self.assertIn("states None", deny_none["reason"])

          steps[2]["content"] = t42_incomplete_list_chat
          _write_jsonl(transcript_path, steps)
          deny_incomplete = evaluate_tool_call(exit_payload)
          self.assertEqual(deny_incomplete["decision"], "deny", deny_incomplete)
          self.assertIn("REVIEW_CHAT_TEMPLATE_VIOLATION", deny_incomplete["reason"])
          if nbo_fmt == "list":
            self.assertIn("Impact & Rationale", deny_incomplete["reason"])
            self.assertIn("Scope Relationship", deny_incomplete["reason"])
            self.assertIn("Proposed Disposition", deny_incomplete["reason"])
          else:
            self.assertIn("table", deny_incomplete["reason"].lower())

      with self.subTest(gate="T45", nbo_fmt=nbo_fmt):
        with tempfile.TemporaryDirectory() as ws_dir:
          state_dir = os.path.join(ws_dir, ".workflow", "state")
          os.makedirs(state_dir, exist_ok=True)
          _write_json(
              os.path.join(ws_dir, ".workflow", "config.json"),
              {"review": {"nboDisplayFormat": nbo_fmt}},
          )
          _seed_critic_review(
              state_dir, verdict="APPROVED", blocker_count=0, nbo_count=0, round_num=3
          )
          transcript_path = os.path.join(ws_dir, "transcript.jsonl")
          steps = [
              {"step_index": 1, "type": "USER_INPUT", "content": "Run review"},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {
                          "CommandLine": (
                              "make -f .workflow/state/Makefile approved-review BLOCKERS=0"
                          )
                      },
                  }],
              },
              {
                  "step_index": 3,
                  "type": "PLANNER_RESPONSE",
                  "content": t45_zero_nbo_chat,
                  "tool_calls": [],
              },
          ]
          _write_jsonl(transcript_path, steps)
          record_gate_entry(state_dir, "T40", "T45", transcript_path=transcript_path)
          steps.append({
              "step_index": 4,
              "type": "USER_INPUT",
              "content": "Review approved.",
          })
          _write_jsonl(transcript_path, steps)

          exit_payload = {
              "transcriptPath": transcript_path,
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile commit FROM=T45 APPROVED=1"
                      )
                  },
              },
          }
          allow_res = evaluate_tool_call(exit_payload)
          self.assertEqual(allow_res["decision"], "allow", allow_res)

          # Non-empty NBOs in canonical JSON must deny '- None.' and incomplete structured fields
          _seed_critic_review(
              state_dir, verdict="APPROVED", blocker_count=0, nbo_count=1, round_num=3
          )
          deny_none = evaluate_tool_call(exit_payload)
          self.assertEqual(deny_none["decision"], "deny", deny_none)
          self.assertIn("REVIEW_CHAT_TEMPLATE_VIOLATION", deny_none["reason"])
          self.assertIn("states None", deny_none["reason"])

          steps[2]["content"] = t45_incomplete_list_chat
          _write_jsonl(transcript_path, steps)
          deny_incomplete = evaluate_tool_call(exit_payload)
          self.assertEqual(deny_incomplete["decision"], "deny", deny_incomplete)
          self.assertIn("REVIEW_CHAT_TEMPLATE_VIOLATION", deny_incomplete["reason"])
          if nbo_fmt == "list":
            self.assertIn("Impact & Rationale", deny_incomplete["reason"])
            self.assertIn("Scope Relationship", deny_incomplete["reason"])
            self.assertIn("Proposed Disposition", deny_incomplete["reason"])
          else:
            self.assertIn("table", deny_incomplete["reason"].lower())


class TestRound1RemediationBlockersAndNbos(unittest.TestCase):
  """Regression tests for Round 1 BLOCKER-1, BLOCKER-2, NBO-1, and NBO-2 (GH-410)."""

  def test_blocker1_rendered_templates_round_trip_validate_across_all_formats_and_nbo_states(
      self,
  ) -> None:
    """Every rendered T42 and T45 template passes validate_review_chat_response including zero-NBO notices."""
    for target in ("T42", "T45"):
      for fmt in ("list", "table"):
        for has_nbos in (True, False, None):
          with self.subTest(target=target, fmt=fmt, has_nbos=has_nbos):
            if target == "T42":
              rendered = render_t42_chat_template(
                  fmt, round_num=1, blockers_count=2, has_nbos=has_nbos
              )
            else:
              rendered = render_t45_chat_template(fmt, has_nbos=has_nbos)
            res = validate_review_chat_response(
                target, rendered, nbo_display_format=fmt, has_nbos=has_nbos
            )
            self.assertTrue(
                res.valid,
                f"{target} ({fmt}, has_nbos={has_nbos}) failed round-trip: {res.errors}",
            )

            review_data = {
                "round": 1,
                "blockers": [{"id": "BLOCKER-1"}] if target == "T42" else [],
                "non_blocking_observations": (
                    [{"id": "NBO-1"}] if has_nbos is True else []
                ),
            }
            gate_rendered = render_review_gate_template(
                target, fmt, review_data=review_data
            )
            gate_has_nbos = has_nbos is True
            gate_res = validate_review_chat_response(
                target,
                gate_rendered,
                nbo_display_format=fmt,
                has_nbos=gate_has_nbos,
            )
            self.assertTrue(
                gate_res.valid,
                f"gate {target} ({fmt}, has_nbos={gate_has_nbos}) failed: {gate_res.errors}",
            )

    # Zero-NBO explanatory tail still fails when canonical review actually has NBOs
    zero_nbo_with_tail = _VALID_T42_ZERO_NBOS.replace(
        "- None.",
        "- None. (0 non-blocking observations in canonical 40_critic_review.json.)",
    )
    self.assertTrue(
        validate_t42_chat_response(
            zero_nbo_with_tail, nbo_display_format="list", has_nbos=False
        ).valid
    )
    self.assertTrue(
        validate_t42_chat_response(
            zero_nbo_with_tail, nbo_display_format="table", has_nbos=None
        ).valid
    )
    self.assertFalse(
        validate_t42_chat_response(
            zero_nbo_with_tail, nbo_display_format="list", has_nbos=True
        ).valid
    )

  def test_nbo1_child_h4_subheadings_stay_inside_parent_h3_sections(
      self,
  ) -> None:
    """Child H4 subheadings inside H3 Blocker Manifest and Remediation Strategy stay valid."""
    t42_with_h4 = """## Target 42: Blocker Digest (Round 1 - VERDICT: REJECTED (2 BLOCKERS))

Full review report: [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md)

### 1. Blocker Manifest

#### BLOCKER-1 (`Verification`, `lib/foo.py:10`)
- **Wound**: First failure mode.
- **Trap**: First root cause.
- **Diagnostic Invariant**: First invariant.

#### BLOCKER-2 (`Architecture`, `lib/bar.py:20`)
- **Wound**: Second failure mode.
- **Trap**: Second root cause.
- **Diagnostic Invariant**: Second invariant.

### 2. Proposed Remediation Strategy

#### Fix for BLOCKER-1
- Add Red test and upstream guard.

### 3. Documentation Impact

- None.

### 4. Non-Blocking Observations (NBO) Summary (`SCAR-PROC-0108`)

- None. (0 non-blocking observations in canonical 40_critic_review.json.)
"""
    res = validate_t42_chat_response(
        t42_with_h4, nbo_display_format="list", has_nbos=False
    )
    self.assertTrue(res.valid, res.errors)

  def test_blocker2_transcript_audit_ignores_denied_and_failed_gate_entries_before_retry(
      self,
  ) -> None:
    """Discards PreToolUse-denied and non-zero-exit T42/T45 entry attempts before a clean retry."""
    from lib.transcript_audit import extract_review_chat_template_checks

    with tempfile.TemporaryDirectory() as ws_dir:
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          transcript_path,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Review"},
              # 1. Denied by PreToolUse -> must NOT count as a missing-presentation violation
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {
                          "CommandLine": (
                              "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=2"
                          )
                      },
                  }],
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": (
                      "Created At: 2026-12-10T01:00:00Z\n"
                      "tool call denied by pre-tool hook: BLOCKED: [SCAR-ID: PROC-0095]\n"
                  ),
              },
              # 2. Failed with exit code 2 (for example before promote-review) -> must NOT count
              {
                  "step_index": 4,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {
                          "CommandLine": (
                              "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=2"
                          )
                      },
                  }],
              },
              {
                  "step_index": 5,
                  "type": "GENERIC",
                  "content": (
                      "Command exited with code 2.\n\n"
                      "Command output:\n"
                      "[SCAR-ID: PROC-0162] INVALID_STAGE_REPORT\n"
                  ),
              },
              # 3. Clean retry succeeds and emits compliant Blocker Digest
              {
                  "step_index": 6,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {
                          "CommandLine": (
                              "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=1"
                          )
                      },
                  }],
              },
              {
                  "step_index": 7,
                  "type": "GENERIC",
                  "content": (
                      "Command exited with code 0.\n\n"
                      "Command output:\n"
                      "SUCCESS: Target transition T40 -> T42 passed.\n"
                  ),
              },
              {
                  "step_index": 8,
                  "type": "PLANNER_RESPONSE",
                  "content": _VALID_T42_LIST,
                  "tool_calls": [],
              },
              {"step_index": 9, "type": "USER_INPUT", "content": "Fix it."},
              # 4. Failed approved-review via MCP JSON error -> must NOT count
              {
                  "step_index": 10,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "call_mcp_tool",
                      "args": {
                          "ServerName": "makeflow_makeflow",
                          "ToolName": "workflow_advance_target",
                          "Arguments": {
                              "currentTarget": "T40",
                              "nextTarget": "T45",
                          },
                      },
                  }],
              },
              {
                  "step_index": 11,
                  "type": "GENERIC",
                  "content": "BLOCKED: Claimed blockersCount does not match.",
              },
              # 5. Clean retry for T45 succeeds with compliant summary
              {
                  "step_index": 12,
                  "type": "PLANNER_RESPONSE",
                  "content": "",
                  "tool_calls": [{
                      "name": "run_command",
                      "args": {
                          "CommandLine": (
                              "make -f .workflow/state/Makefile approved-review BLOCKERS=0"
                          )
                      },
                  }],
              },
              {
                  "step_index": 13,
                  "type": "GENERIC",
                  "content": "Command exited with code 0.\nSUCCESS: Target transition T40 -> T45 passed.\n",
              },
              {
                  "step_index": 14,
                  "type": "PLANNER_RESPONSE",
                  "content": _VALID_T45_LIST,
                  "tool_calls": [],
              },
              {"step_index": 15, "type": "USER_INPUT", "content": "Approved."},
          ],
      )

      checks = extract_review_chat_template_checks(
          transcript_path, nbo_display_format="list"
      )
      self.assertEqual(len(checks), 2, checks)
      self.assertEqual([c.target for c in checks], ["T42", "T45"])
      self.assertEqual([c.entry_step_index for c in checks], [6, 12])
      self.assertTrue(all(c.valid for c in checks), checks)

  def test_nbo2_multi_transcript_directory_audit_does_not_bleed_workspace_state_dir(
      self,
  ) -> None:
    """Multi-transcript directory scans do not apply one workspace 40_critic_review.json has_nbos to all transcripts."""
    from lib.transcript_audit import audit_transcripts

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      _seed_critic_review(
          state_dir, verdict="REJECTED", blocker_count=1, nbo_count=2, round_num=1
      )
      brain_dir = os.path.join(ws_dir, "brain")
      for sess_name in ("sess-a", "sess-b"):
        tr_path = os.path.join(brain_dir, sess_name, "transcript.jsonl")
        _write_jsonl(
            tr_path,
            [
                {"step_index": 1, "type": "USER_INPUT", "content": "Review"},
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "content": "",
                    "tool_calls": [{
                        "name": "run_command",
                        "args": {
                            "CommandLine": (
                                "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=1"
                            )
                        },
                    }],
                },
                {
                    "step_index": 3,
                    "type": "GENERIC",
                    "content": "Command exited with code 0.\nSUCCESS: Target transition T40 -> T42 passed.",
                },
                {
                    "step_index": 4,
                    "type": "PLANNER_RESPONSE",
                    "content": _VALID_T42_ZERO_NBOS,
                    "tool_calls": [],
                },
                {"step_index": 5, "type": "USER_INPUT", "content": "Fix it."},
            ],
        )

      report = audit_transcripts(
          brain_dir,
          include_review_templates=True,
          nbo_display_format="list",
          state_dir=state_dir,
      )
      self.assertIsNotNone(report.review_chat_templates)
      assert report.review_chat_templates is not None
      self.assertEqual(report.review_chat_templates.total_checked, 2)
      self.assertEqual(report.review_chat_templates.violations, 0)
      self.assertEqual(report.review_chat_templates.conforming, 2)


class TestReviewMirrorArtifactTemplates(unittest.TestCase):
  """Tests Target 42 and Target 45 review chat templates honoring review.mirrorArtifact (GH-609)."""

  def test_render_t42_and_t45_templates_honor_mirror_artifact_toggle(self) -> None:
    """mirror_artifact=True instructs mirroring; False instructs skipping while remaining valid."""
    for target in ("T42", "T45"):
      with self.subTest(target=target):
        review_data = {
            "round": 2,
            "blockers": [{"id": "BLOCKER-1"}] if target == "T42" else [],
            "non_blocking_observations": [],
        }
        default_tpl = render_review_gate_template(
            target, "list", review_data=review_data
        )
        self.assertIn("<brain>/critic_review.md", default_tpl)
        self.assertIn("/artifact", default_tpl)
        self.assertNotIn("skip <brain>/critic_review.md mirroring", default_tpl)

        no_mirror_tpl = render_review_gate_template(
            target, "list", review_data=review_data, mirror_artifact=False
        )
        self.assertIn("skip <brain>/critic_review.md mirroring", no_mirror_tpl)
        self.assertIn("review.mirrorArtifact=false", no_mirror_tpl)
        self.assertIn("40_critic_review.md", no_mirror_tpl)
        self.assertNotIn("/artifact", no_mirror_tpl)

        res = validate_review_chat_response(
            target, no_mirror_tpl, nbo_display_format="list", has_nbos=False
        )
        self.assertTrue(res.valid, f"{target} no-mirror template failed validation: {res.errors}")

  def test_state_machine_template_block_respects_config_mirror_artifact(self) -> None:
    """_resolve_review_chat_template_block reads review.mirrorArtifact from workspace config."""
    from lib.gates.state_machine import _resolve_review_chat_template_block

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      _seed_critic_review(state_dir, verdict="APPROVED", blocker_count=0, nbo_count=0, round_num=1)

      _write_json(
          os.path.join(ws_dir, ".workflow", "config.json"),
          {"review": {"mirrorArtifact": False}},
      )
      block_false = _resolve_review_chat_template_block(
          "T45", state_dir=state_dir, workspace_dir=ws_dir
      )
      self.assertIn("skip <brain>/critic_review.md mirroring", block_false)
      self.assertIn("review.mirrorArtifact=false", block_false)
      self.assertNotIn("/artifact", block_false)

      _write_json(
          os.path.join(ws_dir, ".workflow", "config.json"),
          {"review": {"mirrorArtifact": True}},
      )
      block_true = _resolve_review_chat_template_block(
          "T45", state_dir=state_dir, workspace_dir=ws_dir
      )
      self.assertIn("mirror it to <brain>/critic_review.md", block_true)
      self.assertIn("/artifact", block_true)


class TestAutoRemediateChatTemplates(unittest.TestCase):
  """Slice 1 (GH-637): Target 45 auto-remediation additive template and T40 -> T30 guidance."""

  def test_t45_template_matches_off_mode_when_no_auto_remediate_records(self) -> None:
    """GH-637: Omitting or passing empty auto_remediate_records preserves exact off-mode output."""
    base = render_t45_chat_template("list", has_nbos=True, mirror_artifact=True)
    with_none = render_t45_chat_template(
        "list", has_nbos=True, mirror_artifact=True, auto_remediate_records=None
    )
    with_empty = render_t45_chat_template(
        "list", has_nbos=True, mirror_artifact=True, auto_remediate_records=[]
    )
    self.assertEqual(with_none, base)
    self.assertEqual(with_empty, base)
    self.assertNotIn("Auto-Remediation Applied", base)

  def test_t45_template_with_auto_remediate_records_appends_section_and_stays_valid(
      self,
  ) -> None:
    """GH-637: Auto-remediation records keep Six Pillars, NBO format, mirror flag, and add Auto-Remediation Applied."""
    nbo_record = {
        "roundNumber": 1,
        "kind": "recommended_nbos",
        "itemIds": ["NBO-1"],
        "remediatedTreeSha": "a1b2c3d4e5f67890" + "0" * 24,
        "skipReauditApplied": True,
    }
    blocker_record = {
        "roundNumber": 1,
        "kind": "blockers",
        "itemIds": ["BLOCKER-1"],
        "remediatedTreeSha": "",
        "skipReauditApplied": False,
    }

    for nbo_fmt in ("list", "table"):
      for mirror in (True, False):
        with self.subTest(nbo_fmt=nbo_fmt, mirror=mirror, case="nbo_relock"):
          rendered = render_review_gate_template(
              "T45",
              nbo_fmt,
              review_data={
                  "round": 1,
                  "blockers": [],
                  "non_blocking_observations": [{"id": "NBO-1"}],
              },
              mirror_artifact=mirror,
              auto_remediate_records=[nbo_record],
          )
          self.assertIn("### 1. Intent", rendered)
          self.assertIn("### 6. Immune Defenses & Crash Antibodies", rendered)
          self.assertIn("40_critic_review.md", rendered)
          self.assertIn("### Non-Blocking Observations", rendered)
          self.assertIn("### Auto-Remediation Applied", rendered)
          self.assertIn("Round 1 recommended_nbos [NBO-1]", rendered)
          self.assertNotIn("Round ?", rendered)
          self.assertIn("NBO-1", rendered)
          self.assertIn("auto-applied", rendered.lower())
          self.assertIn("a1b2c3d4e5f6", rendered)
          self.assertNotIn("COMPLETE", rendered)
          if mirror:
            self.assertIn("mirror it to <brain>/critic_review.md", rendered)
          else:
            self.assertIn("skip <brain>/critic_review.md mirroring", rendered)
          val = validate_t45_chat_response(
              rendered, nbo_display_format=nbo_fmt, has_nbos=True
          )
          self.assertTrue(val.valid, msg=f"Invalid T45 template: {val.errors}")

    # Post-remediation APPROVED review with 0 NBOs after blocker pass
    zero_nbo_tpl = render_review_gate_template(
        "T45",
        "list",
        review_data={"round": 2, "blockers": [], "non_blocking_observations": []},
        mirror_artifact=True,
        auto_remediate_records=[blocker_record],
    )
    self.assertIn("Non-Blocking Observations: None", zero_nbo_tpl)
    self.assertIn("### Auto-Remediation Applied", zero_nbo_tpl)
    self.assertIn("Round 1 blockers [BLOCKER-1]", zero_nbo_tpl)
    self.assertNotIn("Round ?", zero_nbo_tpl)
    val_zero = validate_t45_chat_response(
        zero_nbo_tpl, nbo_display_format="list", has_nbos=False
    )
    self.assertTrue(val_zero.valid, msg=f"Invalid zero-NBO T45 template: {val_zero.errors}")

    # BLOCKER-2: Round 1 NBO pass (skipReauditApplied=False) must NOT mark Round 2's fresh NBO-1 as auto-applied
    round2_reaudit_tpl = render_review_gate_template(
        "T45",
        "list",
        review_data={
            "round": 2,
            "blockers": [],
            "non_blocking_observations": [{"id": "NBO-1"}],
        },
        mirror_artifact=True,
        auto_remediate_records=[
            {
                "roundNumber": 1,
                "kind": "recommended_nbos",
                "itemIds": ["NBO-1"],
                "remediatedTreeSha": "",
                "skipReauditApplied": False,
            }
        ],
    )
    self.assertIn("### Auto-Remediation Applied", round2_reaudit_tpl)
    self.assertIn("Round 1 recommended_nbos [NBO-1]", round2_reaudit_tpl)
    self.assertNotIn("Round ?", round2_reaudit_tpl)
    nbo_part = round2_reaudit_tpl.split("### Auto-Remediation Applied", 1)[0]
    self.assertNotIn("auto-applied", nbo_part.lower())

  def test_t40_auto_remediate_chat_guidance_matches_off_structure_without_pausing(
      self,
  ) -> None:
    """GH-637: T40 -> T30 guidance prints off-format Round N summary and continues without pausing."""
    from lib.review_chat_template import render_t40_auto_remediate_chat_guidance

    # 1. REJECTED review with blockers -> four-section Blocker Digest structure, non-pausing
    rej_guidance = render_t40_auto_remediate_chat_guidance(
        "table",
        review_data={
            "round": 1,
            "verdict": "REJECTED",
            "blockers": [{"id": "BLOCKER-1"}],
            "non_blocking_observations": [{"id": "NBO-1"}],
        },
        remediation_record={
            "roundNumber": 1,
            "kind": "blockers",
            "itemIds": ["BLOCKER-1"],
        },
    )
    self.assertIn("Round 1", rej_guidance)
    self.assertIn("BLOCKER-1", rej_guidance)
    self.assertIn("without pausing", rej_guidance.lower())
    self.assertNotIn("stop tool calls", rej_guidance.lower())
    self.assertNotIn("/artifact", rej_guidance)
    self.assertNotIn("COMPLETE", rej_guidance)
    self.assertIn("### 1. Blocker Manifest", rej_guidance)
    self.assertIn("### 4. Non-Blocking Observations (NBO) Summary", rej_guidance)
    self.assertIn("| # | Observation |", rej_guidance)
    val_t42 = validate_t42_chat_response(
        rej_guidance, nbo_display_format="table", has_nbos=True
    )
    self.assertTrue(val_t42.valid, msg=f"REJECTED T40->T30 guidance not T42-shaped: {val_t42.errors}")

    # 2. APPROVED review with Apply NBOs -> Six Pillars + NBO summary structure, non-pausing, no /artifact hint
    app_guidance = render_t40_auto_remediate_chat_guidance(
        "list",
        review_data={
            "round": 2,
            "verdict": "APPROVED",
            "blockers": [],
            "non_blocking_observations": [{"id": "NBO-1"}, {"id": "NBO-2"}],
        },
        remediation_record={
            "roundNumber": 2,
            "kind": "recommended_nbos",
            "itemIds": ["NBO-1"],
        },
    )
    self.assertIn("Round 2", app_guidance)
    self.assertIn("NBO-1", app_guidance)
    self.assertIn("without pausing", app_guidance.lower())
    self.assertNotIn("stop tool calls", app_guidance.lower())
    self.assertNotIn("/artifact", app_guidance)
    self.assertNotIn("COMPLETE", app_guidance)
    self.assertIn("### 1. Intent", app_guidance)
    self.assertIn("### 6. Immune Defenses & Crash Antibodies", app_guidance)
    self.assertIn("40_critic_review.md", app_guidance)
    val_t45 = validate_t45_chat_response(
        app_guidance, nbo_display_format="list", has_nbos=True
    )
    self.assertTrue(val_t45.valid, msg=f"APPROVED T40->T30 guidance not T45-shaped: {val_t45.errors}")

    # 3. BLOCKER-1: review_data=None derives round from canonical AutoRemediateRoundRecord roundNumber
    rec_only = render_t40_auto_remediate_chat_guidance(
        "list",
        review_data=None,
        remediation_record={
            "roundNumber": 3,
            "kind": "blockers",
            "itemIds": ["BLOCKER-2"],
        },
    )
    self.assertIn("Round 3", rec_only)
    self.assertNotIn("Round <N>", rec_only)
    self.assertNotIn("Round ?", rec_only)
    self.assertNotIn("/artifact", rec_only)


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic unit and negative-falsification tests for Tier 1 spoke/catalog parity (GH-492).

Verifies dynamic 1-to-1 bidirectional parity between all eight Tier 1 Markdown
scar category spokes (``skills/makeflow/references/scars/*.md``) and the Master
Routing Table in ``skills/makeflow/references/09_synthetic_scars_catalog.md``,
including dynamic scar additions without hardcoded count bumps and single-fault
``SCAR-TEST-50`` negative falsification checks.
"""

import contextlib
import io
import os
import re
import sys
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.scars.spoke_parity import (
    REQUIRED_SCAR_ANATOMY_FIELDS,
    TIER1_SCAR_SPOKE_FILES,
    TIER1_SPOKE_SCAR_MIN_FLOOR,
    extract_master_routing_table_scars,
    extract_spoke_scars,
    validate_tier1_spoke_catalog_parity,
)


def _repo_path(*parts: str) -> str:
  """Resolve repository-relative path segments."""
  return os.path.normpath(os.path.join(REPO_ROOT, *parts))


def _load_live_catalog_and_spokes() -> tuple[str, dict[str, str]]:
  """Load live 09_synthetic_scars_catalog.md and all eight Tier 1 spoke files."""
  catalog_path = _repo_path(
      "skills", "makeflow", "references", "09_synthetic_scars_catalog.md"
  )
  with open(catalog_path, "r", encoding="utf-8") as fh:
    catalog_text = fh.read()

  spoke_texts: dict[str, str] = {}
  for spoke_file in TIER1_SCAR_SPOKE_FILES:
    spoke_path = _repo_path(
        "skills", "makeflow", "references", "scars", spoke_file
    )
    with open(spoke_path, "r", encoding="utf-8") as fh:
      spoke_texts[spoke_file] = fh.read()
  return catalog_text, spoke_texts


def _remove_catalog_row(catalog_text: str, scar_id: str) -> str:
  """Delete the single Master Routing Table row for ``scar_id``."""
  updated, count = re.subn(
      rf"(?m)^\|\s*`{re.escape(scar_id)}`\s*\|[^\n]*\n?",
      "",
      catalog_text,
  )
  if count != 1:
    raise AssertionError(
        f"Expected exactly 1 catalog row for {scar_id}, removed {count}"
    )
  return updated


def _remove_spoke_block(spoke_text: str, scar_id: str) -> str:
  """Delete the single ``### <scar_id>`` section block from a spoke file."""
  pattern = rf"(?ms)^###\s+{re.escape(scar_id)}\b.*?(?=^###\s+SCAR-|\Z)"
  updated, count = re.subn(pattern, "", spoke_text)
  if count != 1:
    raise AssertionError(
        f"Expected exactly 1 spoke block for {scar_id}, removed {count}"
    )
  return updated


def _sample_scar_block(scar_id: str, title: str = "Synthetic Parity Fixture") -> str:
  """Build a valid Four-Part Anatomy Tier 1 spoke scar block."""
  return (
      f"\n### {scar_id}: {title}\n\n"
      "- **Wound**: Fixture wound text for parity testing.\n"
      "- **Trap**: Fixture trap text for parity testing.\n"
      "- **Permanent Reflex**: Fixture permanent reflex for parity testing.\n"
      "- **Socratic Probe**: Does the dynamic parity check accept valid new scars?\n"
  )


class TestTier1SpokeCatalogParity(unittest.TestCase):
  """Verifies dynamic bidirectional Tier 1 spoke/catalog parity and falsification (GH-492)."""

  def test_constants_declare_all_eight_spokes_and_floor(self) -> None:
    """Canonical constants expose all eight category spokes, anatomy fields, and floor >= 72."""
    self.assertEqual(len(TIER1_SCAR_SPOKE_FILES), 8)
    self.assertEqual(TIER1_SPOKE_SCAR_MIN_FLOOR, 72)
    self.assertEqual(
        REQUIRED_SCAR_ANATOMY_FIELDS,
        ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"),
    )

  def test_live_repo_satisfies_tier1_spoke_catalog_parity(self) -> None:
    """Live eight Tier 1 spokes and Master Routing Table match 1-to-1 with >= 72 scars."""
    catalog_text, spoke_texts = _load_live_catalog_and_spokes()

    spoke_map, spoke_errs = extract_spoke_scars(spoke_texts)
    catalog_map, catalog_errs = extract_master_routing_table_scars(catalog_text)

    self.assertEqual(spoke_errs, [])
    self.assertEqual(catalog_errs, [])
    self.assertGreaterEqual(len(spoke_map), TIER1_SPOKE_SCAR_MIN_FLOOR)
    self.assertEqual(spoke_map, catalog_map)

    errs = validate_tier1_spoke_catalog_parity(catalog_text, spoke_texts)
    self.assertEqual(errs, [])

  def test_dynamic_addition_of_new_scar_passes_without_hardcoded_count_bump(
      self,
  ) -> None:
    """Adding a valid extra scar to both spoke and Master Routing Table passes with zero errors."""
    catalog_text, spoke_texts = _load_live_catalog_and_spokes()
    self.assertEqual(
        validate_tier1_spoke_catalog_parity(catalog_text, spoke_texts), []
    )

    new_id = "SCAR-TEST-999"
    mut_spokes = dict(spoke_texts)
    mut_spokes["testing.md"] = (
        mut_spokes["testing.md"] + _sample_scar_block(new_id)
    )
    anchor_row = (
        "| `SCAR-TEST-50` | Vacuous False-Green Negative Tests and Unspecific"
        " Denial Assertions | Testing | [`scars/testing.md`](./scars/testing.md) |"
    )
    self.assertIn(anchor_row, catalog_text)
    new_row = (
        f"| `{new_id}` | Synthetic Parity Fixture | Testing |"
        " [`scars/testing.md`](./scars/testing.md) |"
    )
    mut_catalog = catalog_text.replace(
        anchor_row, f"{anchor_row}\n{new_row}", 1
    )

    errs = validate_tier1_spoke_catalog_parity(mut_catalog, mut_spokes)
    self.assertEqual(errs, [])

  def test_negative_falsification_missing_catalog_row(self) -> None:
    """Removing one Master Routing Table row fails solely with a specific missing-row diagnostic."""
    catalog_text, spoke_texts = _load_live_catalog_and_spokes()
    self.assertEqual(
        validate_tier1_spoke_catalog_parity(catalog_text, spoke_texts), []
    )

    mut_catalog = _remove_catalog_row(catalog_text, "SCAR-TEST-50")
    errs = validate_tier1_spoke_catalog_parity(mut_catalog, spoke_texts)

    self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
    self.assertIn("SCAR-TEST-50", errs[0])
    self.assertIn("scars/testing.md", errs[0])
    self.assertIn("missing from", errs[0])
    self.assertIn("Master Routing Table", errs[0])

  def test_negative_falsification_extra_and_orphaned_catalog_rows(self) -> None:
    """Extra or orphaned Master Routing Table rows fail solely with specific orphan diagnostics."""
    catalog_text, spoke_texts = _load_live_catalog_and_spokes()
    self.assertEqual(
        validate_tier1_spoke_catalog_parity(catalog_text, spoke_texts), []
    )

    with self.subTest(case="extra_new_catalog_row"):
      extra_id = "SCAR-TEST-999"
      anchor_row = (
          "| `SCAR-TEST-50` | Vacuous False-Green Negative Tests and Unspecific"
          " Denial Assertions | Testing | [`scars/testing.md`](./scars/testing.md) |"
      )
      extra_row = (
          f"| `{extra_id}` | Orphaned Row | Testing |"
          " [`scars/testing.md`](./scars/testing.md) |"
      )
      mut_catalog = catalog_text.replace(
          anchor_row, f"{anchor_row}\n{extra_row}", 1
      )
      errs = validate_tier1_spoke_catalog_parity(mut_catalog, spoke_texts)
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn(extra_id, errs[0])
      self.assertIn("scars/testing.md", errs[0])
      self.assertIn("no matching ### heading", errs[0])

    with self.subTest(case="orphaned_existing_row_with_adjusted_floor"):
      mut_spokes = dict(spoke_texts)
      mut_spokes["testing.md"] = _remove_spoke_block(
          mut_spokes["testing.md"], "SCAR-TEST-50"
      )
      errs = validate_tier1_spoke_catalog_parity(
          catalog_text, mut_spokes, min_floor=TIER1_SPOKE_SCAR_MIN_FLOOR - 1
      )
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("SCAR-TEST-50", errs[0])
      self.assertIn("no matching ### heading", errs[0])

  def test_negative_falsification_misrouted_and_malformed_catalog_links(
      self,
  ) -> None:
    """Misrouted, malformed, or mismatched routing links fail solely with exact diagnostics."""
    catalog_text, spoke_texts = _load_live_catalog_and_spokes()
    self.assertEqual(
        validate_tier1_spoke_catalog_parity(catalog_text, spoke_texts), []
    )

    valid_row = (
        "| `SCAR-TEST-50` | Vacuous False-Green Negative Tests and Unspecific"
        " Denial Assertions | Testing | [`scars/testing.md`](./scars/testing.md) |"
    )
    self.assertIn(valid_row, catalog_text)

    with self.subTest(case="misrouted_spoke"):
      bad_row = valid_row.replace(
          "[`scars/testing.md`](./scars/testing.md)",
          "[`scars/process.md`](./scars/process.md)",
      )
      mut_catalog = catalog_text.replace(valid_row, bad_row, 1)
      errs = validate_tier1_spoke_catalog_parity(mut_catalog, spoke_texts)
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("SCAR-TEST-50", errs[0])
      self.assertIn("misroutes", errs[0])
      self.assertIn("scars/process.md", errs[0])
      self.assertIn("scars/testing.md", errs[0])

    with self.subTest(case="malformed_plain_link"):
      bad_row = valid_row.replace(
          "[`scars/testing.md`](./scars/testing.md)", "scars/testing.md"
      )
      mut_catalog = catalog_text.replace(valid_row, bad_row, 1)
      errs = validate_tier1_spoke_catalog_parity(mut_catalog, spoke_texts)
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("SCAR-TEST-50", errs[0])
      self.assertIn("invalid spoke link", errs[0])

    with self.subTest(case="mismatched_label_and_href"):
      bad_row = valid_row.replace(
          "[`scars/testing.md`](./scars/testing.md)",
          "[`scars/testing.md`](./scars/process.md)",
      )
      mut_catalog = catalog_text.replace(valid_row, bad_row, 1)
      errs = validate_tier1_spoke_catalog_parity(mut_catalog, spoke_texts)
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("SCAR-TEST-50", errs[0])
      self.assertIn("mismatched", errs[0])
      self.assertIn("scars/testing.md", errs[0])
      self.assertIn("./scars/process.md", errs[0])

  def test_negative_falsification_duplicate_spoke_and_catalog_ids(self) -> None:
    """Duplicate spoke headings and duplicate catalog rows fail solely with duplicate diagnostics."""
    catalog_text, spoke_texts = _load_live_catalog_and_spokes()
    self.assertEqual(
        validate_tier1_spoke_catalog_parity(catalog_text, spoke_texts), []
    )

    with self.subTest(case="duplicate_within_same_spoke"):
      mut_spokes = dict(spoke_texts)
      mut_spokes["testing.md"] = (
          mut_spokes["testing.md"] + _sample_scar_block("SCAR-TEST-50")
      )
      errs = validate_tier1_spoke_catalog_parity(catalog_text, mut_spokes)
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("Duplicate", errs[0])
      self.assertIn("SCAR-TEST-50", errs[0])
      self.assertIn("testing.md", errs[0])

    with self.subTest(case="duplicate_across_spokes"):
      mut_spokes = dict(spoke_texts)
      mut_spokes["process.md"] = (
          mut_spokes["process.md"] + _sample_scar_block("SCAR-TEST-50")
      )
      errs = validate_tier1_spoke_catalog_parity(catalog_text, mut_spokes)
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("Duplicate", errs[0])
      self.assertIn("SCAR-TEST-50", errs[0])
      self.assertIn("process.md", errs[0])
      self.assertIn("testing.md", errs[0])

    with self.subTest(case="duplicate_catalog_row"):
      valid_row = (
          "| `SCAR-TEST-50` | Vacuous False-Green Negative Tests and Unspecific"
          " Denial Assertions | Testing | [`scars/testing.md`](./scars/testing.md) |"
      )
      mut_catalog = catalog_text.replace(
          valid_row, f"{valid_row}\n{valid_row}", 1
      )
      errs = validate_tier1_spoke_catalog_parity(mut_catalog, spoke_texts)
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("Duplicate", errs[0])
      self.assertIn("SCAR-TEST-50", errs[0])

  def test_negative_falsification_below_minimum_floor_with_intact_parity(
      self,
  ) -> None:
    """Dropping below the minimum floor with intact 1-to-1 parity triggers only the floor error."""
    catalog_text, spoke_texts = _load_live_catalog_and_spokes()
    spoke_map, spoke_errs = extract_spoke_scars(spoke_texts)
    self.assertEqual(spoke_errs, [])
    live_count = len(spoke_map)
    self.assertGreaterEqual(live_count, TIER1_SPOKE_SCAR_MIN_FLOOR)
    self.assertEqual(
        validate_tier1_spoke_catalog_parity(
            catalog_text, spoke_texts, min_floor=live_count
        ),
        [],
    )

    mut_catalog = _remove_catalog_row(catalog_text, "SCAR-TEST-50")
    mut_spokes = dict(spoke_texts)
    mut_spokes["testing.md"] = _remove_spoke_block(
        mut_spokes["testing.md"], "SCAR-TEST-50"
    )

    errs = validate_tier1_spoke_catalog_parity(
        mut_catalog, mut_spokes, min_floor=live_count
    )
    self.assertEqual(len(errs), 1, f"Expected single floor error, got: {errs}")
    self.assertIn(f"Expected at least {live_count}", errs[0])
    self.assertIn(f"found {live_count - 1}", errs[0])

    with self.subTest(case="default_min_floor_on_one_scar_fixture"):
      small_spokes = {spoke: "# Empty Spoke\n" for spoke in TIER1_SCAR_SPOKE_FILES}
      small_spokes["testing.md"] = "# Testing Scars\n" + _sample_scar_block(
          "SCAR-TEST-999"
      )
      small_catalog = (
          "# Synthetic Scars Catalog\n\n"
          "## 2. Master Routing Table\n\n"
          "| Scar ID | Title | Category | Spoke File |\n"
          "| :--- | :--- | :--- | :--- |\n"
          "| `SCAR-TEST-999` | Synthetic Parity Fixture | Testing |"
          " [`scars/testing.md`](./scars/testing.md) |\n"
      )
      self.assertEqual(
          validate_tier1_spoke_catalog_parity(
              small_catalog, small_spokes, min_floor=1
          ),
          [],
      )
      default_floor_errs = validate_tier1_spoke_catalog_parity(
          small_catalog, small_spokes
      )
      self.assertEqual(
          len(default_floor_errs),
          1,
          f"Expected single default-floor error, got: {default_floor_errs}",
      )
      self.assertIn(
          f"Expected at least {TIER1_SPOKE_SCAR_MIN_FLOOR}",
          default_floor_errs[0],
      )
      self.assertIn("found 1", default_floor_errs[0])

  def test_negative_falsification_missing_anatomy_empty_catalog_and_missing_spoke(
      self,
  ) -> None:
    """Missing anatomy fields, empty catalog text, and missing spoke files fail specifically."""
    catalog_text, spoke_texts = _load_live_catalog_and_spokes()
    self.assertEqual(
        validate_tier1_spoke_catalog_parity(catalog_text, spoke_texts), []
    )

    with self.subTest(case="missing_anatomy_field"):
      mut_spokes = dict(spoke_texts)
      testing_text = mut_spokes["testing.md"]
      scar_50_start = testing_text.index("### SCAR-TEST-50")
      scar_50_end = testing_text.index("### SCAR-AST-01", scar_50_start)
      scar_50_block = testing_text[scar_50_start:scar_50_end]
      stripped_block, count = re.subn(
          r"(?m)^-\s+\*\*Socratic Probe\*\*:[^\n]*\n?", "", scar_50_block
      )
      self.assertEqual(count, 1)
      mut_spokes["testing.md"] = (
          testing_text[:scar_50_start]
          + stripped_block
          + testing_text[scar_50_end:]
      )
      errs = validate_tier1_spoke_catalog_parity(catalog_text, mut_spokes)
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("SCAR-TEST-50", errs[0])
      self.assertIn("**Socratic Probe**:", errs[0])

    with self.subTest(case="empty_catalog_text"):
      errs = validate_tier1_spoke_catalog_parity("", spoke_texts)
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("Master Routing Table is empty or unreadable", errs[0])

    with self.subTest(case="missing_required_spoke_file"):
      mut_spokes = dict(spoke_texts)
      del mut_spokes["data_and_database.md"]
      mut_catalog = _remove_catalog_row(catalog_text, "SCAR-DB-09")
      errs = validate_tier1_spoke_catalog_parity(
          mut_catalog,
          mut_spokes,
          min_floor=TIER1_SPOKE_SCAR_MIN_FLOOR - 1,
      )
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("Missing category spoke file", errs[0])
      self.assertIn("data_and_database.md", errs[0])

  def test_negative_falsification_blank_non_final_anatomy_fields(self) -> None:
    """Blank non-final Four-Part Anatomy lines fail with missing non-empty instead of crossing newlines."""
    catalog_text, spoke_texts = _load_live_catalog_and_spokes()
    self.assertEqual(
        validate_tier1_spoke_catalog_parity(catalog_text, spoke_texts), []
    )

    testing_text = spoke_texts["testing.md"]
    scar_50_start = testing_text.index("### SCAR-TEST-50")
    scar_50_end = testing_text.index("### SCAR-AST-01", scar_50_start)
    scar_50_block = testing_text[scar_50_start:scar_50_end]

    blank_cases = (
        ("Wound", "- **Wound**:   \n"),
        ("Trap", "- **Trap**:\n"),
        ("Permanent Reflex", "- **Permanent Reflex**: \t \n"),
    )
    for field, blank_line in blank_cases:
      with self.subTest(blank_field=field):
        mutated_block, count = re.subn(
            rf"(?m)^-\s+\*\*{re.escape(field)}\*\*:[^\n]*\n",
            blank_line,
            scar_50_block,
        )
        self.assertEqual(count, 1)
        mut_spokes = dict(spoke_texts)
        mut_spokes["testing.md"] = (
            testing_text[:scar_50_start]
            + mutated_block
            + testing_text[scar_50_end:]
        )
        errs = validate_tier1_spoke_catalog_parity(catalog_text, mut_spokes)
        self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
        self.assertIn("SCAR-TEST-50", errs[0])
        self.assertIn(f"missing non-empty '**{field}**:'", errs[0])

  def test_catalog_extraction_scopes_to_master_routing_table_section(
      self,
  ) -> None:
    """Master Routing Table parsing ignores unrelated sections and rejects missing Section 2 heading."""
    catalog_text, spoke_texts = _load_live_catalog_and_spokes()
    self.assertEqual(
        validate_tier1_spoke_catalog_parity(catalog_text, spoke_texts), []
    )

    with self.subTest(case="ignores_scar_table_outside_section_2"):
      unrelated_table = (
          "\n\n### Example Unrelated Reference Table\n\n"
          "| Example ID | Notes | Category | Link |\n"
          "| :--- | :--- | :--- | :--- |\n"
          "| `SCAR-DOC-999` | Illustrative row outside Section 2 | Docs |"
          " [`scars/tooling_and_hci.md`](./scars/tooling_and_hci.md) |\n"
      )
      mut_catalog = catalog_text + unrelated_table
      errs = validate_tier1_spoke_catalog_parity(mut_catalog, spoke_texts)
      self.assertEqual(errs, [], f"Expected section-scoped ignore, got: {errs}")

    with self.subTest(case="rejects_missing_master_routing_table_heading"):
      mut_catalog, count = re.subn(
          r"(?m)^##\s+2\.\s+Master Routing Table\s*\n",
          "",
          catalog_text,
      )
      self.assertEqual(count, 1)
      errs = validate_tier1_spoke_catalog_parity(mut_catalog, spoke_texts)
      self.assertEqual(len(errs), 1, f"Expected single error, got: {errs}")
      self.assertIn("Master Routing Table", errs[0])
      self.assertIn("section", errs[0])

  def test_cross_agent_compatibility_delegates_to_dynamic_parity_validator(
      self,
  ) -> None:
    """_collect_compatibility_errors executes cleanly and invokes validate_tier1_spoke_catalog_parity."""
    import tests.test_cross_agent_compatibility as compat_mod

    with (
        mock.patch.object(
            compat_mod,
            "validate_tier1_spoke_catalog_parity",
            wraps=validate_tier1_spoke_catalog_parity,
        ) as spy,
        contextlib.redirect_stdout(io.StringIO()),
    ):
      errors = compat_mod._collect_compatibility_errors()

    self.assertEqual(errors, [])
    spy.assert_called_once()
    call_args = spy.call_args
    passed_spokes = call_args.args[1]
    self.assertEqual(set(passed_spokes.keys()), set(TIER1_SCAR_SPOKE_FILES))


if __name__ == "__main__":
  unittest.main()

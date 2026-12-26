"""Bidirectional parity validation for Tier 1 Markdown scar spokes and catalog (GH-492, GH-540).

Validates 1-to-1 parity between ``### SCAR-*`` headings across all eight Tier 1
category spoke files (``skills/makeflow/references/scars/*.md``) and the Master
Routing Table in ``skills/makeflow/references/09_synthetic_scars_catalog.md``.
Enforces strict 4-digit padded Tier 1a IDs (``^SCAR-[A-Z0-9]+-\\d{4}$``),
Four-Part Anatomy completeness, strict Markdown spoke routing links, duplicate
detection, and a non-empty minimum scar floor without hardcoding an exact total
count.
"""

import os
import posixpath
import re
from typing import Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from lib.config.defaults import PLUGIN_ROOT
from lib.config.scar_locations import resolve_scar_locations

TIER1_SCAR_SPOKE_FILES: Tuple[str, ...] = (
    "process.md",
    "testing.md",
    "git_and_shell.md",
    "system_and_os.md",
    "data_and_database.md",
    "security_and_auth.md",
    "tooling_and_hci.md",
    "architecture.md",
)

TIER1_SPOKE_SCAR_MIN_FLOOR: int = 72

REQUIRED_SCAR_ANATOMY_FIELDS: Tuple[str, ...] = (
    "Wound",
    "Trap",
    "Permanent Reflex",
    "Socratic Probe",
)

_SPOKE_SPLIT_RE = re.compile(r"(?m)(?=^###\s+SCAR-)")
_SPOKE_HEADING_RE = re.compile(r"^###\s+(SCAR-[A-Z0-9-]+)\b")
_RETIRED_SPOKE_HEADING_RE = re.compile(
    r"^###\s+(SCAR-[A-Z0-9-]+)\s+\[RETIRED\](?:\s*:|\s*$)"
)
_CANONICAL_TIER1_SCAR_ID_RE = re.compile(r"\ASCAR-[A-Z0-9]+-\d{4}\Z")
_MASTER_ROUTING_SECTION_RE = re.compile(
    r"(?m)^##\s+(?:\d+\.\s+)?Master Routing Table\b[^\n]*\n?"
)
_NEXT_H2_RE = re.compile(r"(?m)^##\s+")
_CATALOG_ROW_RE = re.compile(r"(?m)^\|\s*`(SCAR-[A-Z0-9-]+)`\s*\|(.*)$")
_SPOKE_LINK_RE = re.compile(r"\|\s*\[`scars/([^`]+)`\]\(\./scars/([^)]+)\)")
_CORE_MD_SCAR_IDS_CACHE: Dict[str, FrozenSet[str]] = {}


def _iter_spoke_order(
    spoke_texts: Mapping[str, str],
    required_spokes: Sequence[str],
) -> List[str]:
  """Build a deterministic iteration order across required and extra spoke keys."""
  ordered: List[str] = []
  seen = set()
  for name in required_spokes:
    if name not in seen:
      ordered.append(name)
      seen.add(name)
  for name in sorted(spoke_texts.keys()):
    if name not in seen:
      ordered.append(name)
      seen.add(name)
  return ordered


def _extract_spoke_scars_with_locations(
    spoke_texts: Mapping[str, str],
    *,
    scars_dir_rel: str,
    required_spokes: Sequence[str],
) -> Tuple[Dict[str, str], Dict[str, str], Dict[str, List[str]], List[str]]:
  """Parse spoke headings, track active and retired scar IDs, and check anatomy."""
  errors: List[str] = []
  spoke_map: Dict[str, str] = {}
  retired_map: Dict[str, str] = {}
  all_locations: Dict[str, List[str]] = {}

  for spoke_file in required_spokes:
    if spoke_file not in spoke_texts:
      spoke_rel = posixpath.join(scars_dir_rel, spoke_file)
      errors.append(f"Missing category spoke file {spoke_rel}")

  for spoke_file in _iter_spoke_order(spoke_texts, required_spokes):
    if spoke_file not in spoke_texts:
      continue
    spoke_rel = posixpath.join(scars_dir_rel, spoke_file)
    spoke_text = spoke_texts[spoke_file]
    for block in _SPOKE_SPLIT_RE.split(spoke_text):
      if not block:
        continue
      first_line, _, rest_body = block.partition("\n")
      heading_match = _SPOKE_HEADING_RE.match(first_line)
      if not heading_match:
        continue
      scar_id = heading_match.group(1)
      is_retired = _RETIRED_SPOKE_HEADING_RE.match(first_line) is not None
      if not _CANONICAL_TIER1_SCAR_ID_RE.match(scar_id):
        errors.append(
            f"{spoke_rel} heading {scar_id} must use 4-digit padded format"
            " (SCAR-<DOMAIN>-NNNN)"
        )
      first_spoke = spoke_map.get(scar_id) or retired_map.get(scar_id)
      if first_spoke is not None:
        first_rel = posixpath.join(scars_dir_rel, first_spoke)
        errors.append(
            f"Duplicate Tier 1 spoke heading for {scar_id} in {spoke_rel}"
            f" (already defined in {first_rel})"
        )
        all_locations[scar_id].append(spoke_file)
      elif is_retired:
        retired_map[scar_id] = spoke_file
        all_locations[scar_id] = [spoke_file]
      else:
        spoke_map[scar_id] = spoke_file
        all_locations[scar_id] = [spoke_file]

      if is_retired:
        if not rest_body.strip():
          errors.append(
              f"{spoke_rel} retired scar {scar_id} missing retirement rationale"
          )
        continue

      for field in REQUIRED_SCAR_ANATOMY_FIELDS:
        field_match = re.search(
            rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n]+)", block
        )
        if not field_match or not field_match.group(1).strip():
          errors.append(
              f"{spoke_rel} {scar_id} missing non-empty '**{field}**:'"
          )

  return spoke_map, retired_map, all_locations, errors


def extract_spoke_scars(
    spoke_texts: Mapping[str, str],
    *,
    scars_dir_rel: str = "skills/makeflow/references/scars",
    required_spokes: Sequence[str] = TIER1_SCAR_SPOKE_FILES,
) -> Tuple[Dict[str, str], List[str]]:
  """Extract active Tier 1 scar IDs and validate Four-Part Anatomy across category spokes.

  ``[RETIRED]`` tombstone headings are validated for 4-digit ID format,
  uniqueness, and non-empty rationale, then excluded from the active map.

  Args:
    spoke_texts: Mapping of spoke filenames (for example ``testing.md``) to
      UTF-8 Markdown contents.
    scars_dir_rel: Repository-relative path to the Tier 1 scars directory used
      in diagnostics.
    required_spokes: Ordered tuple of spoke filenames that must be present.

  Returns:
    Tuple ``(scar_to_spoke, errors)`` mapping each active unique scar ID to its
    category spoke filename alongside any missing-file, duplicate, or anatomy
    diagnostic messages.
  """
  spoke_map, _retired_map, _all_locations, errors = (
      _extract_spoke_scars_with_locations(
          spoke_texts,
          scars_dir_rel=scars_dir_rel,
          required_spokes=required_spokes,
      )
  )
  return spoke_map, errors


def _extract_master_routing_table_section(catalog_text: str) -> Optional[str]:
  """Slice the ``## 2. Master Routing Table`` section out of catalog Markdown."""
  start_match = _MASTER_ROUTING_SECTION_RE.search(catalog_text)
  if not start_match:
    return None
  section_body = catalog_text[start_match.end() :]
  next_h2 = _NEXT_H2_RE.search(section_body)
  if next_h2:
    return section_body[: next_h2.start()]
  return section_body


def extract_master_routing_table_scars(
    catalog_text: str,
    *,
    catalog_rel: str = "skills/makeflow/references/09_synthetic_scars_catalog.md",
) -> Tuple[Dict[str, str], List[str]]:
  """Extract Tier 1 scar IDs and routed spoke filenames from the Master Routing Table.

  Scopes extraction to the ``## 2. Master Routing Table`` section so unrelated
  Markdown tables elsewhere in the catalog are ignored.

  Args:
    catalog_text: UTF-8 Markdown contents of ``09_synthetic_scars_catalog.md``.
    catalog_rel: Repository-relative catalog path used in diagnostics.

  Returns:
    Tuple ``(scar_to_routed_spoke, errors)`` mapping each catalog scar ID to its
    routed spoke filename (or empty string when the row link is malformed)
    alongside any missing-section, duplicate-row, or link-syntax diagnostic
    messages.
  """
  errors: List[str] = []
  catalog_map: Dict[str, str] = {}

  section_text = _extract_master_routing_table_section(catalog_text)
  if section_text is None:
    errors.append(
        f"{catalog_rel} is missing the '## 2. Master Routing Table' section"
    )
    return catalog_map, errors

  for match in _CATALOG_ROW_RE.finditer(section_text):
    scar_id = match.group(1)
    row_tail = match.group(2)

    if not _CANONICAL_TIER1_SCAR_ID_RE.match(scar_id):
      errors.append(
          f"{catalog_rel} Master Routing Table entry {scar_id} must use"
          " 4-digit padded format (SCAR-<DOMAIN>-NNNN)"
      )

    if scar_id in catalog_map:
      errors.append(
          f"Duplicate Master Routing Table entry for {scar_id} in {catalog_rel}"
      )
      continue

    link_match = _SPOKE_LINK_RE.search(row_tail)
    if not link_match:
      errors.append(
          f"{catalog_rel} Master Routing Table row for {scar_id} has invalid"
          " spoke link target"
      )
      catalog_map[scar_id] = ""
      continue

    label_spoke = link_match.group(1)
    href_spoke = link_match.group(2)
    if label_spoke != href_spoke:
      errors.append(
          f"{catalog_rel} Master Routing Table row for {scar_id} has mismatched"
          f" spoke link label 'scars/{label_spoke}' and target"
          f" './scars/{href_spoke}'"
      )
      catalog_map[scar_id] = ""
      continue

    catalog_map[scar_id] = label_spoke

  return catalog_map, errors


def validate_tier1_spoke_catalog_parity(
    catalog_text: str,
    spoke_texts: Mapping[str, str],
    *,
    min_floor: int = TIER1_SPOKE_SCAR_MIN_FLOOR,
    scars_dir_rel: str = "skills/makeflow/references/scars",
    catalog_rel: str = "skills/makeflow/references/09_synthetic_scars_catalog.md",
    required_spokes: Sequence[str] = TIER1_SCAR_SPOKE_FILES,
) -> List[str]:
  """Validate dynamic 1-to-1 bidirectional parity between spokes and Master Routing Table.

  Checks Four-Part Anatomy fields, duplicate scar IDs, strict spoke routing
  links, bidirectional set equality between spoke headings and Master Routing
  Table rows, and a non-empty minimum scar count floor.

  Args:
    catalog_text: UTF-8 Markdown contents of ``09_synthetic_scars_catalog.md``.
    spoke_texts: Mapping of spoke filenames to UTF-8 Markdown contents.
    min_floor: Minimum required unique Tier 1 spoke scar count.
    scars_dir_rel: Repository-relative path to the Tier 1 scars directory.
    catalog_rel: Repository-relative path to the Master Routing Table catalog.
    required_spokes: Ordered tuple of spoke filenames that must be present.

  Returns:
    List of diagnostic error strings. Empty list when all invariants hold.
  """
  spoke_map, retired_map, all_locations, errors = (
      _extract_spoke_scars_with_locations(
          spoke_texts,
          scars_dir_rel=scars_dir_rel,
          required_spokes=required_spokes,
      )
  )

  if len(spoke_map) < min_floor:
    errors.append(
        f"Expected at least {min_floor} Tier 1 spoke scars across category"
        f" spokes, found {len(spoke_map)}"
    )

  if not catalog_text or not catalog_text.strip():
    errors.append(f"{catalog_rel} Master Routing Table is empty or unreadable")
    return errors

  catalog_map, catalog_errors = extract_master_routing_table_scars(
      catalog_text, catalog_rel=catalog_rel
  )
  errors.extend(catalog_errors)
  if not catalog_map and catalog_errors:
    return errors

  for scar_id in sorted(spoke_map.keys()):
    spoke_file = spoke_map[scar_id]
    spoke_rel = posixpath.join(scars_dir_rel, spoke_file)
    if scar_id not in catalog_map:
      errors.append(
          f"{spoke_rel} scar {scar_id} is missing from {catalog_rel} Master"
          " Routing Table"
      )
      continue
    routed_spoke = catalog_map[scar_id]
    if routed_spoke and routed_spoke not in all_locations.get(scar_id, ()):
      errors.append(
          f"{catalog_rel} Master Routing Table misroutes {scar_id} to"
          f" scars/{routed_spoke} instead of scars/{spoke_file}"
      )

  for scar_id in sorted(catalog_map.keys()):
    if scar_id in retired_map:
      errors.append(
          f"{catalog_rel} Master Routing Table must not route retired scar"
          f" {scar_id} (retired in scars/{retired_map[scar_id]})"
      )
      continue
    if scar_id not in spoke_map:
      routed_spoke = catalog_map[scar_id]
      route_hint = (
          f" (routed to scars/{routed_spoke})" if routed_spoke else ""
      )
      errors.append(
          f"{catalog_rel} Master Routing Table entry {scar_id}{route_hint}"
          " has no matching ### heading in Tier 1 category spokes"
      )

  return errors


def extract_core_md_scar_ids_from_files(
    process_scar_files: Sequence[str],
) -> Set[str]:
  """Extract canonical 4-digit Tier 1a Markdown scar IDs from spoke files.

  Uses ``_SPOKE_HEADING_RE`` and ``_CANONICAL_TIER1_SCAR_ID_RE`` so suffixed or
  malformed headings are rejected consistently across spoke parity, telemetry,
  and closeout callers.

  Args:
    process_scar_files: Sequence of Tier 1a category spoke Markdown file paths.

  Returns:
    Mutable set of uppercase canonical 4-digit Tier 1a Markdown scar IDs.
  """
  found: Set[str] = set()
  for md_path in process_scar_files:
    if not os.path.isfile(md_path):
      continue
    try:
      with open(md_path, "r", encoding="utf-8") as fh:
        content = fh.read()
    except (OSError, UnicodeDecodeError):
      continue
    for line in content.splitlines():
      heading_match = _SPOKE_HEADING_RE.match(line)
      if not heading_match:
        continue
      scar_id = heading_match.group(1).upper()
      if _CANONICAL_TIER1_SCAR_ID_RE.match(scar_id):
        found.add(scar_id)
  return found


def load_core_md_scar_ids(
    plugin_root: Optional[str] = None,
) -> FrozenSet[str]:
  """Load canonical 4-digit Tier 1a Markdown process scar IDs from category spokes.

  Caches extracted heading IDs per resolved ``plugin_root`` so telemetry and
  closeout classifiers avoid repeated disk reads across calls.

  Args:
    plugin_root: Optional Makeflow plugin root directory override. Defaults to
      ``lib.config.defaults.PLUGIN_ROOT``.

  Returns:
    Frozen set of uppercase 4-digit Tier 1a Markdown scar IDs (for example
    ``SCAR-PROC-0102``).
  """
  root = os.path.abspath(plugin_root or PLUGIN_ROOT)
  cached = _CORE_MD_SCAR_IDS_CACHE.get(root)
  if cached is not None:
    return cached

  process_files = resolve_scar_locations(plugin_root=root).process_scar_files
  result = frozenset(extract_core_md_scar_ids_from_files(process_files))
  _CORE_MD_SCAR_IDS_CACHE[root] = result
  return result

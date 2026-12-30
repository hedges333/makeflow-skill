"""Canonical Target 20 implementation plan validator (GH-270, SCAR-PROC-0160).

Parses and validates ``.workflow/state/20_plan.md`` against the canonical
eight-section schema while tracking CommonMark fenced code blocks
(SCAR-LOCAL-DATA-0001) so embedded examples never spoof or duplicate headings,
Given-When-Then lines, or Markdown tables.
"""

from dataclasses import dataclass
import json
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from lib.approval_state import ApprovalStateStore
from lib.reflex import GateFailure
from lib.simple_english import validate_simple_english_prose

CANONICAL_PLAN_HEADINGS: Tuple[str, ...] = (
    "## 1. Problem Statement and Root Cause Summary",
    "## 2. BDD Discovery and Acceptance Criteria",
    "## 3. Target Subprojects, Planned File Edits, and Layer Posture",
    "## 4. OO Design Patterns, Module Cohesion, and Documentation Standard",
    "## 5. Testing Strategy, Commands, and Burden-Balance Analysis",
    "## 6. Red-Green-Refactor TDD Plan",
    "## 7. Socratic Invariant Audit Table",
    "## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward",
)

REQUIRED_SECTION3_SUBHEADINGS: Tuple[str, ...] = (
    "### Specific Edits to Existing Files",
    "### New Files to Create",
    "### Untouched Files and Scope Quarantine",
)

_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_H2_HEADING_RE = re.compile(r"^##\s+\S")
_H3_OR_HIGHER_HEADING_RE = re.compile(r"^#{1,3}\s+\S")
_ANY_HEADING_RE = re.compile(r"^#{1,6}\s+\S")
_HORIZONTAL_RULE_RE = re.compile(r"^(?:[-*_]\s*){3,}$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$")
_TRAILING_BOUNDARY_PATTERN = r"(?![A-Za-z0-9_/\-]|\.[A-Za-z0-9_])"
_LEADING_REL_BOUNDARY_PATTERN = r"(?:^|(?<=[^A-Za-z0-9_./\-]))(?:\./)?"
_PLANNED_EDIT_SUBHEADINGS = frozenset(REQUIRED_SECTION3_SUBHEADINGS[:2])
_QUARANTINE_SUBHEADING = REQUIRED_SECTION3_SUBHEADINGS[2]
_GWT_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("Given", re.compile(r"(?i)^\s*(?:[-*+]\s+)?(?:\*\*|__)?Given(?:\*\*|__)?\b")),
    ("When", re.compile(r"(?i)^\s*(?:[-*+]\s+)?(?:\*\*|__)?When(?:\*\*|__)?\b")),
    ("Then", re.compile(r"(?i)^\s*(?:[-*+]\s+)?(?:\*\*|__)?Then(?:\*\*|__)?\b")),
)
_SCAR_SPOKE_PREFIX = "skills/makeflow/references/scars/"
_SCAR_REGISTRY_BASENAME = "scars_registry.db"


def _compile_scar_field_pattern(label_regex: str) -> re.Pattern:
  """Compiles a Markdown field-label matcher for bullets, tables, and headings."""
  return re.compile(
      r"(?i)(?:"
      r"^\s*(?:[-*+]\s+)?(?:(?:\*\*|__|`)?"
      + label_regex
      + r"(?:\*\*|__|`)?\s*:|(?:\*\*|__)"
      + label_regex
      + r":(?:\*\*|__))"
      r"|^\s*#{1,6}\s+(?:\*\*|__|`)?"
      + label_regex
      + r"(?:\*\*|__|`)?(?:\s*[:\-].*|\s*)$"
      r"|\|\s*(?:\*\*|__|`)?"
      + label_regex
      + r"(?:\*\*|__|`)?\s*\|"
      r")"
  )


_SCAR_CORE_FIELD_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("Wound", _compile_scar_field_pattern(r"Wound")),
    ("Trap", _compile_scar_field_pattern(r"Trap")),
    ("Permanent Reflex", _compile_scar_field_pattern(r"Permanent\s+Reflex")),
    ("Socratic Probe", _compile_scar_field_pattern(r"Socratic\s+Probe")),
)

_SCAR_SQLITE_METADATA_FIELD_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("Title", _compile_scar_field_pattern(r"Title")),
    ("Category", _compile_scar_field_pattern(r"Category")),
    ("Languages", _compile_scar_field_pattern(r"Languages?")),
    ("Workflow Phases", _compile_scar_field_pattern(r"Workflow\s+Phases?")),
    ("Applies When", _compile_scar_field_pattern(r"Applies\s+When")),
    ("FTS5 Keywords", _compile_scar_field_pattern(r"(?:FTS5\s+)?Keywords")),
)


@dataclass(frozen=True)
class PlanValidationResult:
  """Immutable validation result for a Target 20 implementation plan document.

  Attributes:
    valid: True when all eight canonical headings, required Section 3
      subheadings, Section 2 Given-When-Then criteria, Section 7 Markdown
      table, and non-empty body checks pass.
    errors: Tuple of deterministic validation diagnostic messages.
    headings_found: Tuple of matched canonical headings in document order.
    warnings: Tuple of non-blocking advisory diagnostics (for example missing
      proposed scar anatomy or metadata fields when Section 3 edits scar files).
  """

  valid: bool
  errors: Tuple[str, ...]
  headings_found: Tuple[str, ...] = ()
  warnings: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the plan validation result into a JSON-compatible dictionary.

    Returns:
      Dictionary containing ``valid``, ``errors``, ``headings_found``, and
      ``warnings``.
    """
    return {
        "valid": self.valid,
        "errors": list(self.errors),
        "headings_found": list(self.headings_found),
        "warnings": list(self.warnings),
    }


def _extract_unfenced_lines(text: str) -> List[Tuple[int, str]]:
  """Returns unfenced ``(line_index, raw_line)`` tuples tracking CommonMark fences.

  Tracks triple-or-more backtick and tilde fences per SCAR-LOCAL-DATA-0001 and
  CommonMark section 4.5 (backtick info strings containing another backtick
  stay ordinary prose).

  Args:
    text: Raw UTF-8 Markdown text.

  Returns:
    Ordered list of 0-based ``(line_index, raw_line)`` pairs outside code fences.
  """
  unfenced: List[Tuple[int, str]] = []
  fence_char: Optional[str] = None
  fence_len = 0

  for idx, raw_line in enumerate(text.splitlines()):
    stripped = raw_line.strip()
    if fence_char is None:
      m_open = _FENCE_OPEN_RE.match(raw_line)
      if m_open:
        marker = m_open.group(1)
        candidate_char = marker[0]
        rest = raw_line[m_open.end() :]
        if candidate_char == "`" and "`" in rest:
          unfenced.append((idx, raw_line))
          continue
        fence_char = candidate_char
        fence_len = len(marker)
        continue
      unfenced.append((idx, raw_line))
    else:
      if (
          stripped
          and all(ch == fence_char for ch in stripped)
          and len(stripped) >= fence_len
      ):
        fence_char = None
        fence_len = 0

  return unfenced


def _slice_section_lines(
    unfenced: Sequence[Tuple[int, str]], start_pos: int
) -> List[str]:
  """Slices unfenced lines belonging to an H2 section until the next H2 heading.

  Args:
    unfenced: Ordered unfenced ``(line_index, raw_line)`` pairs.
    start_pos: Position in ``unfenced`` of the section's H2 heading.

  Returns:
    List of raw unfenced lines inside the section body.
  """
  body: List[str] = []
  for _line_idx, raw_line in unfenced[start_pos + 1 :]:
    stripped = raw_line.strip()
    if _H2_HEADING_RE.match(stripped):
      break
    body.append(raw_line)
  return body


def _has_substantive_prose(lines: Sequence[str]) -> bool:
  """Returns True when lines contain at least one non-heading alphanumeric line.

  Args:
    lines: Sequence of unfenced Markdown lines inside a section or subsection.

  Returns:
    True if substantive prose or table content is present, otherwise False.
  """
  for raw_line in lines:
    stripped = raw_line.strip()
    if not stripped:
      continue
    if _ANY_HEADING_RE.match(stripped) or _HORIZONTAL_RULE_RE.match(stripped):
      continue
    if any(ch.isalnum() for ch in stripped):
      return True
  return False


def _validate_section2_bdd(section_lines: Sequence[str]) -> List[str]:
  """Validates that Section 2 contains unfenced Given, When, and Then lines.

  Args:
    section_lines: Unfenced lines belonging to Section 2.

  Returns:
    List of validation errors (empty when valid).
  """
  missing_clauses: List[str] = []
  for keyword, pattern in _GWT_PATTERNS:
    if not any(pattern.match(line) for line in section_lines):
      missing_clauses.append(keyword)
  if missing_clauses:
    joined = ", ".join(missing_clauses)
    return [
        f"Section 2 ('{CANONICAL_PLAN_HEADINGS[1]}') must contain unfenced "
        f"Given-When-Then acceptance criteria (missing: {joined})."
    ]
  return []


def _validate_section3_subheadings(section_lines: Sequence[str]) -> List[str]:
  """Validates required Section 3 H3 subheadings and their non-empty bodies.

  Args:
    section_lines: Unfenced lines belonging to Section 3.

  Returns:
    List of validation errors (empty when valid).
  """
  errors: List[str] = []
  required_set = set(REQUIRED_SECTION3_SUBHEADINGS)
  positions: Dict[str, List[int]] = {sub: [] for sub in REQUIRED_SECTION3_SUBHEADINGS}

  for idx, raw_line in enumerate(section_lines):
    stripped = raw_line.strip()
    if stripped in required_set:
      positions[stripped].append(idx)

  for sub in REQUIRED_SECTION3_SUBHEADINGS:
    occ = positions[sub]
    if not occ:
      errors.append(
          f"Section 3 ('{CANONICAL_PLAN_HEADINGS[2]}') missing required "
          f"subheading '{sub}'."
      )
      continue
    if len(occ) > 1:
      errors.append(
          f"Section 3 duplicate required subheading '{sub}' found {len(occ)} times."
      )
    sub_body: List[str] = []
    for raw_line in section_lines[occ[0] + 1 :]:
      if _H3_OR_HIGHER_HEADING_RE.match(raw_line.strip()):
        break
      sub_body.append(raw_line)
    if not _has_substantive_prose(sub_body):
      errors.append(
          f"Section 3 subheading '{sub}' must contain non-empty body content."
      )
  return errors


def _validate_section7_table(section_lines: Sequence[str]) -> List[str]:
  """Validates that Section 7 contains an unfenced Markdown audit table.

  Args:
    section_lines: Unfenced lines belonging to Section 7.

  Returns:
    List of validation errors (empty when a valid Markdown table exists).
  """
  for idx in range(1, len(section_lines)):
    if not _TABLE_SEP_RE.match(section_lines[idx]):
      continue
    header_line = section_lines[idx - 1].strip()
    if "|" not in header_line or not any(ch.isalnum() for ch in header_line):
      continue
    for data_line in section_lines[idx + 1 :]:
      stripped = data_line.strip()
      if not stripped:
        break
      if "|" in stripped and any(ch.isalnum() for ch in stripped):
        return []
  return [
      f"Section 7 ('{CANONICAL_PLAN_HEADINGS[6]}') must contain an unfenced "
      "Markdown Socratic Invariant Audit Table with header, separator, and data row."
  ]


def _detect_scar_plan_targets(plan_text: str) -> Tuple[bool, bool]:
  """Detects whether Section 3 planned edits target scar spokes or SQLite registries.

  Args:
    plan_text: Raw UTF-8 contents of ``.workflow/state/20_plan.md``.

  Returns:
    Tuple ``(targets_markdown_spoke, targets_sqlite_registry)``.
  """
  planned_paths = extract_planned_edit_paths(plan_text)
  targets_spoke = any(
      path.startswith(_SCAR_SPOKE_PREFIX) and path.endswith(".md")
      for path in planned_paths
  )
  targets_sqlite = any(
      path == _SCAR_REGISTRY_BASENAME
      or path.endswith("/" + _SCAR_REGISTRY_BASENAME)
      for path in planned_paths
  )
  return targets_spoke, targets_sqlite


def _validate_scar_plan_warnings(
    plan_text: str, unfenced: Sequence[Tuple[int, str]]
) -> List[str]:
  """Builds non-blocking warnings when a scar-targeted plan omits proposed scar fields.

  Args:
    plan_text: Raw UTF-8 contents of ``.workflow/state/20_plan.md``.
    unfenced: Ordered unfenced ``(line_index, raw_line)`` tuples outside code fences.

  Returns:
    List of non-blocking warning strings (empty when no scar fields are missing
    or when Section 3 does not edit scar spokes or SQLite scar registries).
  """
  targets_spoke, targets_sqlite = _detect_scar_plan_targets(plan_text)
  if not targets_spoke and not targets_sqlite:
    return []

  required_patterns: List[Tuple[str, re.Pattern]] = list(_SCAR_CORE_FIELD_PATTERNS)
  if targets_sqlite:
    required_patterns = list(_SCAR_SQLITE_METADATA_FIELD_PATTERNS) + required_patterns

  unfenced_lines = [raw_line for _idx, raw_line in unfenced]
  missing_fields = [
      label
      for label, pattern in required_patterns
      if not any(pattern.search(line) for line in unfenced_lines)
  ]
  if not missing_fields:
    return []

  joined = ", ".join(missing_fields)
  return [
      "Section 3 targets synthetic scar files, but unfenced plan prose omits "
      f"proposed scar fields ({joined}). If this ticket creates or updates a "
      "synthetic scar, include the full proposed scar text and metadata fields "
      "per skills/makeflow/references/02_archaeology_and_planning.md."
  ]


def validate_plan_markdown(text: str) -> PlanValidationResult:
  """Validates Target 20 plan Markdown text against the canonical 8-section spec.

  Args:
    text: Full UTF-8 contents of ``.workflow/state/20_plan.md``.

  Returns:
    Immutable ``PlanValidationResult`` describing validity, diagnostics, and
    discovered canonical headings.
  """
  if not isinstance(text, str) or not text.strip():
    return PlanValidationResult(
        valid=False,
        errors=("Plan file is empty.",),
        headings_found=(),
    )

  unfenced = _extract_unfenced_lines(text)
  canonical_set = set(CANONICAL_PLAN_HEADINGS)
  found_headings: List[Tuple[str, int]] = []
  heading_counts: Dict[str, int] = {h: 0 for h in CANONICAL_PLAN_HEADINGS}
  first_pos_by_heading: Dict[str, int] = {}

  for pos, (_line_idx, raw_line) in enumerate(unfenced):
    stripped = raw_line.strip()
    if stripped in canonical_set:
      found_headings.append((stripped, pos))
      heading_counts[stripped] += 1
      if stripped not in first_pos_by_heading:
        first_pos_by_heading[stripped] = pos

  errors: List[str] = []
  for heading in CANONICAL_PLAN_HEADINGS:
    count = heading_counts[heading]
    if count == 0:
      errors.append(f"Missing canonical plan heading: '{heading}'.")
    elif count > 1:
      errors.append(
          f"Duplicate canonical plan heading '{heading}' found {count} times."
      )

  found_order = tuple(h for h, _pos in found_headings)
  if all(heading_counts[h] == 1 for h in CANONICAL_PLAN_HEADINGS):
    if found_order != CANONICAL_PLAN_HEADINGS:
      errors.append(
          "Canonical plan headings are out of order; expected sections 1 through 8 "
          "in canonical sequence."
      )

  all_lines = text.splitlines()

  for heading in CANONICAL_PLAN_HEADINGS:
    if heading not in first_pos_by_heading:
      continue
    start_pos = first_pos_by_heading[heading]
    sec_lines = _slice_section_lines(unfenced, start_pos)
    if not _has_substantive_prose(sec_lines):
      errors.append(
          f"Canonical plan section '{heading}' must contain non-empty body content."
      )
      continue
    if heading == CANONICAL_PLAN_HEADINGS[1]:
      errors.extend(_validate_section2_bdd(sec_lines))
    elif heading == CANONICAL_PLAN_HEADINGS[2]:
      errors.extend(_validate_section3_subheadings(sec_lines))
    elif heading == CANONICAL_PLAN_HEADINGS[6]:
      errors.extend(_validate_section7_table(sec_lines))

    start_line_idx = unfenced[start_pos][0]
    end_line_idx = len(all_lines)
    for next_line_idx, next_raw in unfenced[start_pos + 1 :]:
      if _H2_HEADING_RE.match(next_raw.strip()):
        end_line_idx = next_line_idx
        break
    raw_section_text = "\n".join(all_lines[start_line_idx + 1 : end_line_idx])
    errors.extend(
        validate_simple_english_prose(
            raw_section_text,
            context_label=f"Plan section '{heading}'",
            base_line=start_line_idx + 2,
        )
    )

  warnings = _validate_scar_plan_warnings(text, unfenced)

  return PlanValidationResult(
      valid=(len(errors) == 0),
      errors=tuple(errors),
      headings_found=found_order,
      warnings=tuple(warnings),
  )


def validate_plan_file(plan_path: str) -> PlanValidationResult:
  """Reads and validates a Target 20 plan Markdown file on disk.

  Args:
    plan_path: Path to ``.workflow/state/20_plan.md``.

  Returns:
    Immutable ``PlanValidationResult`` failing closed when the file is missing,
    unreadable, or violates the canonical plan specification.
  """
  if not plan_path or not isinstance(plan_path, str):
    return PlanValidationResult(
        valid=False,
        errors=("Plan file path is missing.",),
        headings_found=(),
    )
  if not os.path.isfile(plan_path):
    return PlanValidationResult(
        valid=False,
        errors=(f"Plan file not found: {plan_path}",),
        headings_found=(),
    )
  try:
    with open(plan_path, "r", encoding="utf-8", errors="replace") as fh:
      text = fh.read()
  except OSError as exc:
    return PlanValidationResult(
        valid=False,
        errors=(f"Failed to read plan file '{plan_path}': {exc}",),
        headings_found=(),
    )
  return validate_plan_markdown(text)


def build_plan_spec_failure(trigger: str) -> GateFailure:
  """Constructs the canonical SCAR-PROC-0160 GateFailure for invalid plan files.

  Args:
    trigger: Concise validation failure message describing plan defects.

  Returns:
    Immutable ``GateFailure`` carrying ``PROC-0160`` and ``INVALID_PLAN_SPEC``.
  """
  return GateFailure(
      scar_id="PROC-0160",
      code="INVALID_PLAN_SPEC",
      trigger=trigger,
      rejected=(
          "Entering Target 20 with an incomplete or non-canonical "
          ".workflow/state/20_plan.md."
      ),
      reflex=(
          "Update .workflow/state/20_plan.md with all 8 canonical headings in "
          "order, the 3 Section 3 subheadings, Section 2 Given-When-Then "
          "criteria, the Section 7 Socratic Invariant Audit Table, and Simple "
          "English prose (under 25 words per sentence, no contractions, "
          "semicolons, or em-dashes) per 02_archaeology_and_planning.md, then "
          "re-run check-plan."
      ),
  )


@dataclass(frozen=True)
class PlanSyncOutcome:
  """Immutable outcome of syncing and validating a Target 20 plan file.

  Attributes:
    synced: True when ``source_path`` passed canonical eight-section validation
      and is present at ``destination_path``.
    source_path: Resolved absolute path to the source plan file.
    destination_path: Resolved absolute path to ``.workflow/state/20_plan.md``.
    validation: Structured ``PlanValidationResult`` for the synced plan.
  """

  synced: bool
  source_path: str
  destination_path: str
  validation: PlanValidationResult

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the plan sync outcome into a JSON-compatible dictionary.

    Returns:
      Dictionary combining ``synced``, ``source``, ``destination``, and all
      fields from ``PlanValidationResult.to_dict()``.
    """
    return {
        "synced": self.synced,
        "source": self.source_path,
        "destination": self.destination_path,
        **self.validation.to_dict(),
    }


def sync_plan_file(
    repo_root: str, raw_src: str
) -> Tuple[Optional[GateFailure], Optional[PlanSyncOutcome]]:
  """Validates ``raw_src`` and copies it to ``.workflow/state/20_plan.md``.

  Reads and validates the source file against the canonical eight-section
  Target 20 schema before copying via ``safe_copy_file`` (``SCAR-SYS-0005``) so
  missing, unreadable, or schema-invalid sources never overwrite an existing
  ``.workflow/state/20_plan.md``. Skips copying when ``raw_src`` already
  resolves to ``.workflow/state/20_plan.md`` to remain idempotent.

  Args:
    repo_root: Workspace repository root directory.
    raw_src: Source plan path (absolute, ``~``-prefixed, or relative to
      ``repo_root``).

  Returns:
    Tuple ``(failure, outcome)`` where ``failure`` is a ``GateFailure`` on
    error (with ``outcome`` set to ``None``) and ``outcome`` is a
    ``PlanSyncOutcome`` on success (with ``failure`` set to ``None``).
  """
  cleaned = raw_src.strip() if isinstance(raw_src, str) else ""
  if not cleaned:
    return (
        GateFailure(
            scar_id="PROC-0160",
            code="MISSING_PLAN_SOURCE",
            trigger="Missing required plan source path (SRC or --src).",
            rejected="Running sync-plan without a source plan file path.",
            reflex=(
                "Pass SRC=<path-to-plan.md> (for example <brain>/plan.md) and "
                "re-run sync-plan."
            ),
            target="T20",
        ),
        None,
    )

  abs_repo = os.path.abspath(repo_root)
  expanded = os.path.expanduser(cleaned)
  src_path = (
      os.path.abspath(expanded)
      if os.path.isabs(expanded)
      else os.path.abspath(os.path.join(abs_repo, expanded))
  )
  if not os.path.isfile(src_path):
    return (
        GateFailure(
            scar_id="PROC-0160",
            code="MISSING_PLAN_SOURCE",
            trigger=f"Plan source file not found or not a regular file: {src_path}",
            rejected="Syncing .workflow/state/20_plan.md from a nonexistent or directory path.",
            reflex=(
                "Write the Target 20 plan to SRC first and re-run "
                "make -f .workflow/state/Makefile sync-plan SRC=<path>."
            ),
            target="T20",
        ),
        None,
    )

  try:
    with open(src_path, "r", encoding="utf-8", errors="replace") as fh:
      text = fh.read()
  except OSError as exc:
    return (
        GateFailure(
            scar_id="SYS-0005",
            code="PLAN_SYNC_IO_ERROR",
            trigger=f"Failed to read plan source '{src_path}': {exc}",
            rejected="Syncing .workflow/state/20_plan.md from an unreadable source file.",
            reflex="Check read permissions on the source plan file and re-run sync-plan.",
            target="T20",
        ),
        None,
    )

  validation = validate_plan_markdown(text)
  if not validation.valid:
    return (
        GateFailure(
            scar_id="PROC-0160",
            code="INVALID_PLAN_SPEC",
            trigger="; ".join(validation.errors),
            rejected=(
                "Syncing an incomplete or non-canonical Target 20 plan from "
                f"'{src_path}'."
            ),
            reflex=(
                f"Patch '{src_path}' using edit_file with all 8 canonical "
                "headings in order, the 3 Section 3 subheadings, Section 2 "
                "Given-When-Then criteria, the Section 7 Socratic Invariant "
                "Audit Table, and Simple English prose (under 25 words per "
                "sentence, no contractions, semicolons, or em-dashes) per "
                "02_archaeology_and_planning.md, then re-run "
                f"make -f .workflow/state/Makefile sync-plan SRC={src_path}."
            ),
            target="T20",
        ),
        None,
    )

  dst_path = os.path.join(abs_repo, ".workflow", "state", "20_plan.md")
  same_target = os.path.realpath(src_path) == os.path.realpath(dst_path)
  if not same_target and os.path.exists(dst_path):
    try:
      same_target = os.path.samefile(src_path, dst_path)
    except OSError:
      same_target = False
  if not same_target:
    from lib.safe_copy import safe_copy_file

    try:
      safe_copy_file(src_path, dst_path)
    except OSError as exc:
      return (
          GateFailure(
              scar_id="SYS-0005",
              code="PLAN_SYNC_IO_ERROR",
              trigger=f"Failed to copy plan '{src_path}' to '{dst_path}': {exc}",
              rejected="Proceeding when safe_copy_file could not populate .workflow/state/20_plan.md.",
              reflex="Check filesystem permissions on .workflow/state/ and re-run sync-plan.",
              target="T20",
          ),
          None,
      )

  return (
      None,
      PlanSyncOutcome(
          synced=True,
          source_path=src_path,
          destination_path=dst_path,
          validation=validation,
      ),
  )


def dispatch_sync_plan_gate(script: Any) -> int:
  """Executes the ``sync-plan`` workflow gate subcommand on a script facade.

  Args:
    script: Active ``WorkflowGatesScript`` instance holding ``repo_root``,
      ``plan_src``, ``as_json``, ``stdout``, and ``_fail_from``.

  Returns:
    Exit code ``0`` when ``SRC`` is valid and synced, or ``2`` on Vector 4
    Reflex failure.
  """
  failure, outcome = sync_plan_file(script.repo_root, script.plan_src)
  if failure is not None or outcome is None:
    return script._fail_from(
        failure
        or build_plan_spec_failure("sync-plan failed without a structured error."),
        default_target="T20",
    )
  if script.as_json:
    script.stdout.write(json.dumps(outcome.to_dict()) + "\n")
  else:
    script.stdout.write(
        f"Synced {outcome.source_path} -> {outcome.destination_path}\n"
        f"Plan validated: {outcome.destination_path}\n"
    )
    for warning in outcome.validation.warnings:
      script.stdout.write(f"WARNING: {warning}\n")
  return 0


def plan_mentions_relpath(
    plan_text: str, rel_path: str, plugin_root: Optional[str] = None
) -> bool:
  """Checks whether ``plan_text`` explicitly references ``rel_path`` at path boundaries.

  Matches backticked paths, ``./`` prefixed paths, Markdown table cells, and
  ``file://`` or absolute repository paths while rejecting substring traps such
  as ``other/lib/config/loader.py`` or ``lib/config/loader.py.bak``.

  Args:
    plan_text: Raw UTF-8 text of ``.workflow/state/20_plan.md`` or an extracted
      section body.
    rel_path: POSIX repository-relative path to search for.
    plugin_root: Optional Makeflow repository root for exact absolute and
      ``file://`` URL matching.

  Returns:
    True when ``plan_text`` explicitly references ``rel_path``, else False.
  """
  if not plan_text or not rel_path:
    return False
  norm_rel = rel_path.replace("\\", "/")
  while norm_rel.startswith("./"):
    norm_rel = norm_rel[2:]
  norm_rel = norm_rel.lstrip("/")
  if not norm_rel:
    return False
  escaped_rel = re.escape(norm_rel)

  rel_pattern = re.compile(
      _LEADING_REL_BOUNDARY_PATTERN + escaped_rel + _TRAILING_BOUNDARY_PATTERN
  )
  if rel_pattern.search(plan_text):
    return True

  if plugin_root:
    roots = {
        os.path.abspath(plugin_root).replace("\\", "/").rstrip("/"),
        os.path.realpath(plugin_root).replace("\\", "/").rstrip("/"),
    }
    for root in roots:
      abs_posix = f"{root}/{norm_rel}"
      abs_pat = re.compile(
          r"(?:^|(?<=[^A-Za-z0-9_./\-]))(?:file://)?"
          + re.escape(abs_posix)
          + _TRAILING_BOUNDARY_PATTERN
      )
      if abs_pat.search(plan_text):
        return True
  else:
    file_url_pat = re.compile(
        r"file://[^\s`'\"<>|)]+/" + escaped_rel + _TRAILING_BOUNDARY_PATTERN
    )
    if file_url_pat.search(plan_text):
      return True

  return False


def extract_planned_edit_text(plan_text: str) -> str:
  """Extracts unfenced planned-edit Markdown text while excluding quarantine sections.

  Tracks CommonMark fenced code blocks via ``_extract_unfenced_lines``
  (SCAR-LOCAL-DATA-0001). When canonical Section 3 edit subheadings
  (``### Specific Edits to Existing Files`` or ``### New Files to Create``)
  appear outside code fences, returns only the unfenced lines beneath those
  subheadings (including nested ``####`` subsections) and stops at the next
  H1-H3 heading. For compact plans lacking canonical edit subheadings, falls
  back to all unfenced lines outside ``### Untouched Files and Scope Quarantine``.

  Args:
    plan_text: Raw UTF-8 contents of ``.workflow/state/20_plan.md``.

  Returns:
    Newline-joined unfenced planned-edit text, or ``""`` when empty.
  """
  if not isinstance(plan_text, str) or not plan_text:
    return ""

  unfenced = _extract_unfenced_lines(plan_text)
  has_canonical_edit_header = any(
      raw_line.strip() in _PLANNED_EDIT_SUBHEADINGS
      for _idx, raw_line in unfenced
  )

  collected: List[str] = []
  if has_canonical_edit_header:
    in_planned_section = False
    for _idx, raw_line in unfenced:
      stripped = raw_line.strip()
      if stripped in _PLANNED_EDIT_SUBHEADINGS:
        in_planned_section = True
        continue
      if _H3_OR_HIGHER_HEADING_RE.match(stripped):
        in_planned_section = False
        continue
      if in_planned_section:
        collected.append(raw_line)
    return "\n".join(collected)

  in_quarantine = False
  for _idx, raw_line in unfenced:
    stripped = raw_line.strip()
    if stripped == _QUARANTINE_SUBHEADING:
      in_quarantine = True
      continue
    if in_quarantine and _H3_OR_HIGHER_HEADING_RE.match(stripped):
      in_quarantine = False
    if not in_quarantine:
      collected.append(raw_line)
  return "\n".join(collected)


_PATH_TOKEN_RE = re.compile(
    r"(?:file://[^\s`'\"<>|)]+|(?:\./|/)?[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+|(?:hooks|plugin|default_config|mcp_config)\.json)"
)
_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://")
_TOKEN_BOUNDARY_RE = re.compile(r"[\s`'\"<>|()\[\]]")


def _preceding_token_has_external_scheme(text: str, start: int) -> bool:
  """Returns True when ``start`` falls inside an external non-file URL token."""
  idx = start
  while idx > 0 and not _TOKEN_BOUNDARY_RE.match(text[idx - 1]):
    idx -= 1
  prefix = text[idx:start]
  return bool(_URL_SCHEME_RE.match(prefix)) and not prefix.startswith("file://")


def extract_planned_edit_paths(
    plan_text: str, plugin_root: Optional[str] = None
) -> Tuple[str, ...]:
  """Extracts sorted normalized repository-relative paths from Section 3 edit prose.

  Reads only unfenced planned-edit text from ``extract_planned_edit_text`` so
  CommonMark code fences and ``### Untouched Files and Scope Quarantine`` never
  authorize file edits (SCAR-LOCAL-DATA-0001). Excludes external URLs,
  out-of-root absolute paths, and ``.workflow/state/*`` runtime governance paths.

  Args:
    plan_text: Raw UTF-8 contents of ``.workflow/state/20_plan.md``.
    plugin_root: Optional Makeflow repository root for stripping exact absolute
      or ``file://`` prefixes.

  Returns:
    Sorted deduplicated tuple of POSIX repository-relative paths.
  """
  edit_text = extract_planned_edit_text(plan_text)
  if not edit_text:
    return ()

  file_uri_prefixes: List[str] = []
  abs_prefixes: List[str] = []
  if plugin_root:
    for root in {
        os.path.abspath(plugin_root).replace("\\", "/").rstrip("/"),
        os.path.realpath(plugin_root).replace("\\", "/").rstrip("/"),
    }:
      if root:
        file_uri_prefixes.append(f"file://{root}/")
        abs_prefixes.append(f"{root}/")
    file_uri_prefixes.sort(key=len, reverse=True)
    abs_prefixes.sort(key=len, reverse=True)

  extracted = set()
  for match in _PATH_TOKEN_RE.finditer(edit_text):
    start = match.start()
    raw = match.group(0).rstrip(".,:;)")
    # Skip tokens embedded inside external http/https/ssh/git URLs.
    if not raw.startswith("file://") and _preceding_token_has_external_scheme(
        edit_text, start
    ):
      continue
    if raw.startswith("file://"):
      matched_rel = ""
      for pref in file_uri_prefixes:
        if raw.startswith(pref):
          matched_rel = raw[len(pref) :]
          break
      if not matched_rel:
        continue
      norm = matched_rel.split("#", 1)[0].split("?", 1)[0]
    elif raw.startswith("/"):
      matched_rel = ""
      for pref in abs_prefixes:
        if raw.startswith(pref):
          matched_rel = raw[len(pref) :]
          break
      if not matched_rel:
        continue
      norm = matched_rel
    else:
      if _URL_SCHEME_RE.match(raw):
        continue
      norm = raw
      for pref in abs_prefixes:
        if norm.startswith(pref):
          norm = norm[len(pref) :]
          break
    norm = norm.replace("\\", "/")
    while norm.startswith("./"):
      norm = norm[2:]
    norm = norm.lstrip("/").rstrip("/")
    if (
        not norm
        or norm == ".workflow/state"
        or norm.startswith(".workflow/state/")
        or ".." in norm.split("/")
    ):
      continue
    extracted.add(norm)
  return tuple(sorted(extracted))


def plan_allows_edit_relpath(
    plan_text: str, rel_path: str, plugin_root: Optional[str] = None
) -> bool:
  """Checks whether ``plan_text`` authorizes editing ``rel_path``.

  Evaluates only unfenced planned-edit text extracted by
  ``extract_planned_edit_text`` so fenced code examples and
  ``### Untouched Files and Scope Quarantine`` entries never authorize edits.

  Args:
    plan_text: Raw UTF-8 contents of ``.workflow/state/20_plan.md``.
    rel_path: POSIX repository-relative path to check.
    plugin_root: Optional Makeflow repository root for exact absolute and
      ``file://`` URL matching.

  Returns:
    True when ``rel_path`` is referenced in the plan's unfenced planned-edit
    text, otherwise False.
  """
  edit_text = extract_planned_edit_text(plan_text)
  if not edit_text:
    return False
  return plan_mentions_relpath(edit_text, rel_path, plugin_root=plugin_root)


def resolve_approved_planned_governance_files(
    repo_root: str, candidate_relpaths: Sequence[str]
) -> Tuple[str, ...]:
  """Resolves sorted governance file paths authorized by canonical ``approvals.json``.

  Requires a Git-backed repository (``.git`` file or directory), a valid
  Target 20 plan approval in ``.workflow/state/approvals.json``, and a matching
  SHA-256 digest against ``.workflow/state/20_plan.md``. Never re-parses
  ``20_plan.md`` or falls back to legacy ``20_plan_approved.md`` (GH-388).

  Args:
    repo_root: Repository root directory to inspect.
    candidate_relpaths: Candidate POSIX relative paths (for example
      ``CORE_GOVERNANCE_FILES``) to match against cached approved paths.

  Returns:
    Deterministically sorted tuple of matched POSIX relative paths, or an empty
    tuple when any git, plan, approval, or SHA-256 prerequisite fails.
  """
  if not repo_root or not isinstance(repo_root, str):
    return ()
  abs_repo = os.path.abspath(repo_root)
  if not os.path.exists(os.path.join(abs_repo, ".git")):
    return ()
  state_dir = os.path.join(abs_repo, ".workflow", "state")
  plan_approval = ApprovalStateStore(state_dir).load().plan
  if plan_approval is None:
    return ()
  plan_path = os.path.join(state_dir, "20_plan.md")
  if not plan_approval.matches_plan_file(plan_path):
    return ()

  matched = sorted({
      rel.replace("\\", "/")
      for rel in candidate_relpaths
      if isinstance(rel, str) and plan_approval.allows_path(rel)
  })
  return tuple(matched)

"""Target 42 and Target 45 chat display template renderer and validator (GH-410).

Provides the single shared source of truth for rendering and verifying the
Target 42 Blocker Digest four-section template (Section 5.2) and Target 45
review sign-off summary and NBO formatting rules (Sections 6.2 and 6.3) from
``skills/makeflow/references/04_six_pillars_adversarial_review.md``.

This is a pure leaf module with zero upward imports beyond
``lib.report_renderers.CANONICAL_SIX_PILLAR_HEADINGS`` and tracks CommonMark
fenced code blocks before matching headings or tables (SCAR-LOCAL-DATA-0001).
"""

from dataclasses import dataclass
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from lib.report_renderers import CANONICAL_SIX_PILLAR_HEADINGS

VALID_NBO_DISPLAY_FORMATS: Tuple[str, ...] = ("list", "table")

T42_REQUIRED_SECTIONS: Tuple[str, ...] = (
    "Blocker Manifest",
    "Proposed Remediation Strategy",
    "Documentation Impact",
    "Non-Blocking Observations (NBO) Summary",
)

T42_REQUIRED_BLOCKER_FIELDS: Tuple[str, ...] = (
    "Wound",
    "Trap",
    "Diagnostic Invariant",
)

NBO_REQUIRED_LIST_FIELDS: Tuple[str, ...] = (
    "Observation",
    "Impact & Rationale",
    "Scope Relationship",
    "Proposed Disposition",
)

NBO_REQUIRED_TABLE_COLUMNS: Tuple[str, ...] = (
    "Observation",
    "Location",
    "Impact & Rationale",
    "Scope Relationship",
    "Proposed Disposition",
)

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_ANY_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*$")
_NUMBERED_ITEM_RE = re.compile(r"^\s*\d+\.\s+\S")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")

_T42_SECTION_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    (
        "Blocker Manifest",
        re.compile(r"^#{2,4}\s+(?:1\.\s+)?Blocker\s+Manifest\b", re.IGNORECASE),
    ),
    (
        "Proposed Remediation Strategy",
        re.compile(
            r"^#{2,4}\s+(?:2\.\s+)?(?:Proposed\s+)?Remediation\s+Strategy\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Documentation Impact",
        re.compile(
            r"^#{2,4}\s+(?:3\.\s+)?Documentation\s+Impact\b", re.IGNORECASE
        ),
    ),
    (
        "Non-Blocking Observations (NBO) Summary",
        re.compile(
            r"^#{2,4}\s+(?:4\.\s+)?Non-Blocking\s+Observations\b",
            re.IGNORECASE,
        ),
    ),
)

_T45_NBO_HEADING_RE = re.compile(
    r"^#{2,4}\s+(?:\d+\.\s+)?Non-Blocking\s+Observations\b", re.IGNORECASE
)

_QUALIFIED_ZERO_NBO_PATTERN = (
    r"(?:no|0|zero)\s+(?:non-blocking\s+observations|nbos?)"
)

_ZERO_NBO_CORE_PATTERN = rf"(?:none|{_QUALIFIED_ZERO_NBO_PATTERN})"

_EMPTY_NBO_NOTICE_RE = re.compile(
    r"^(?:[-*]\s+)?"
    r"(?:(?:\*\*)?(?:non-blocking\s+observations|nbos?)(?:\*\*\s*:\s*|\s*:\s*\*\*\s*|\s*:\s*))?"
    rf"(?:\*\*)?{_ZERO_NBO_CORE_PATTERN}[.:;!]?(?:\*\*)?"
    r"(?:[.:;,\-\u2013\u2014\s]+[^|\n]*)?$",
    re.IGNORECASE,
)

_EMPTY_NBO_PHRASE_RE = re.compile(
    rf"\b{_QUALIFIED_ZERO_NBO_PATTERN}\b",
    re.IGNORECASE,
)

_NBO_ITEM_MARKER_RE = re.compile(r"\bNBO-\d+\b", re.IGNORECASE)


@dataclass(frozen=True)
class ReviewChatValidationResult:
  """Immutable validation result for a Target 42 or Target 45 chat response.

  Attributes:
    valid: True when all required sections, fields, and NBO format rules pass.
    target: Canonical review gate target ID (``"T42"`` or ``"T45"``).
    nbo_display_format: Normalized NBO display format (``"list"`` or ``"table"``).
    errors: Ordered tuple of concrete violation descriptions.
    missing_sections: Ordered tuple of missing required section titles.
    missing_fields: Ordered tuple of missing required field labels.
  """

  valid: bool
  target: str
  nbo_display_format: str
  errors: Tuple[str, ...] = ()
  missing_sections: Tuple[str, ...] = ()
  missing_fields: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this validation result into a JSON-compatible dictionary.

    Returns:
      Dictionary containing validity flag, target, NBO format, errors, missing
      sections, and missing fields.
    """
    return {
        "valid": self.valid,
        "target": self.target,
        "nbo_display_format": self.nbo_display_format,
        "errors": list(self.errors),
        "missing_sections": list(self.missing_sections),
        "missing_fields": list(self.missing_fields),
    }


def normalize_nbo_display_format(raw_format: Optional[str]) -> str:
  """Normalizes ``review.nboDisplayFormat`` to ``"list"`` or ``"table"``.

  Args:
    raw_format: Raw configuration string or None.

  Returns:
    ``"table"`` when ``raw_format`` normalizes to ``"table"``, otherwise
    ``"list"``.
  """
  if isinstance(raw_format, str) and raw_format.strip().lower() == "table":
    return "table"
  return "list"


def _strip_fenced_lines(text: str) -> List[str]:
  """Returns only lines sitting outside CommonMark backtick or tilde fences."""
  if not isinstance(text, str) or not text:
    return []
  outside: List[str] = []
  fence_char: Optional[str] = None
  fence_len = 0
  for raw_line in text.replace("\r\n", "\n").splitlines():
    if fence_char is None:
      m_open = _FENCE_OPEN_RE.match(raw_line)
      if m_open:
        marker = m_open.group(1)
        rest = m_open.group(2)
        if not (marker[0] == "`" and "`" in rest):
          fence_char = marker[0]
          fence_len = len(marker)
          continue
      outside.append(raw_line)
    else:
      m_close = _FENCE_CLOSE_RE.match(raw_line)
      if (
          m_close
          and m_close.group(1)[0] == fence_char
          and len(m_close.group(1)) >= fence_len
      ):
        fence_char = None
        fence_len = 0
  return outside


def _render_nbo_block(nbo_format: str, *, has_nbos: Optional[bool]) -> List[str]:
  """Builds the NBO template snippet matching ``nbo_format``."""
  if has_nbos is False:
    return [
        "- None. (0 non-blocking observations in canonical 40_critic_review.json.)",
    ]
  if nbo_format == "table":
    return [
        "| # | Observation | Location | Impact & Rationale | Scope Relationship | Proposed Disposition |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
        "| `NBO-1` | <Concrete problem observed in 40_critic_review.md.> | `file:line` | <Why this matters or why risk is low.> | `Somewhat related` | `Apply` / `Skip` / `Defer to issue` - <Action or skip rationale.> |",
    ]
  return [
      "1. **`NBO-1`** (`<Pillar>`, `<file:line>`)",
      "   - **Observation**: <Concrete problem observed in 40_critic_review.md.>",
      "   - **Impact & Rationale**: <Why this matters or why risk is low.>",
      "   - **Scope Relationship**: `Very related` / `Somewhat related` / `Totally unrelated`",
      "   - **Proposed Disposition**: `Apply` / `Skip` / `Defer to issue` - <Recommended action or skip rationale.>",
  ]


def render_t42_chat_template(
    nbo_display_format: str = "list",
    *,
    round_num: Optional[int] = None,
    blockers_count: Optional[int] = None,
    has_nbos: Optional[bool] = None,
    mirror_artifact: bool = True,
) -> str:
  """Renders the canonical Target 42 four-section Blocker Digest chat template.

  Args:
    nbo_display_format: Configured ``review.nboDisplayFormat`` (``"list"`` or
      ``"table"``).
    round_num: Optional positive integer review round number.
    blockers_count: Optional blocker count from canonical review JSON.
    has_nbos: Optional flag indicating whether NBOs exist in the review report.
    mirror_artifact: Whether ``review.mirrorArtifact`` is enabled (default
      ``True``) to mirror ``40_critic_review.md`` to ``<brain>/critic_review.md``.

  Returns:
    Markdown template string following Section 5.2 of
    ``04_six_pillars_adversarial_review.md`` without uppercase ``COMPLETE``.
  """
  fmt = normalize_nbo_display_format(nbo_display_format)
  round_tok = (
      str(round_num)
      if isinstance(round_num, int)
      and not isinstance(round_num, bool)
      and round_num >= 1
      else "<N>"
  )
  if (
      isinstance(blockers_count, int)
      and not isinstance(blockers_count, bool)
      and blockers_count >= 1
  ):
    unit = "BLOCKER" if blockers_count == 1 else "BLOCKERS"
    verdict_tok = f"VERDICT: REJECTED ({blockers_count} {unit})"
  else:
    verdict_tok = "VERDICT: REJECTED (<K> BLOCKERS)"

  if mirror_artifact:
    mirror_clause = "mirror .workflow/state/40_critic_review.md to <brain>/critic_review.md"
    report_line = (
        "Full review report: "
        "[40_critic_review.md](file:///<repo>/.workflow/state/40_critic_review.md) "
        "(run `/artifact` in Antigravity to view verbatim)."
    )
  else:
    mirror_clause = "skip <brain>/critic_review.md mirroring (review.mirrorArtifact=false)"
    report_line = (
        "Full review report: "
        "[40_critic_review.md](file:///<repo>/.workflow/state/40_critic_review.md)."
    )

  lines = [
      f"Required Target 42 Chat Display Template (Section 5.2, review.nboDisplayFormat={fmt}):",
      f"Present all four sections below in plain chat, {mirror_clause}, never call ask_question, and stop tool calls.",
      "",
      f"## Target 42: Blocker Digest (Round {round_tok} - {verdict_tok})",
      "",
      report_line,
      "",
      "### 1. Blocker Manifest",
      "",
      "1. **`BLOCKER-1`** (`<Pillar>`, `<file:line>`)",
      "   - **Wound**: <Failure mode description from 40_critic_review.md.>",
      "   - **Trap**: <Root cause defect from 40_critic_review.md.>",
      "   - **Diagnostic Invariant**: <Required invariant from 40_critic_review.md.>",
      "",
      "### 2. Proposed Remediation Strategy",
      "",
      "- **`BLOCKER-1` fix (`SCAR-ARCH-0009`)**: <Failing reproduction test and upstream root-cause fix.>",
      "",
      "### 3. Documentation Impact",
      "",
      "- <Affected docs or None.>",
      "",
      "### 4. Non-Blocking Observations (NBO) Summary (`SCAR-PROC-0108`)",
      "",
      *_render_nbo_block(fmt, has_nbos=has_nbos),
  ]
  return "\n".join(lines)


def render_t45_chat_template(
    nbo_display_format: str = "list",
    *,
    has_nbos: Optional[bool] = None,
    mirror_artifact: bool = True,
) -> str:
  """Renders the canonical Target 45 six-pillar review sign-off chat template.

  Args:
    nbo_display_format: Configured ``review.nboDisplayFormat`` (``"list"`` or
      ``"table"``).
    has_nbos: Optional flag indicating whether NBOs exist in the review report.
    mirror_artifact: Whether ``review.mirrorArtifact`` is enabled (default
      ``True``) to mirror ``40_critic_review.md`` to ``<brain>/critic_review.md``.

  Returns:
    Markdown template string following Sections 6.2 and 6.3 of
    ``04_six_pillars_adversarial_review.md`` without uppercase ``COMPLETE``.
  """
  fmt = normalize_nbo_display_format(nbo_display_format)
  if mirror_artifact:
    mirror_clause = "mirror it to <brain>/critic_review.md"
    report_line = (
        "Full review report: "
        "[40_critic_review.md](file:///<repo>/.workflow/state/40_critic_review.md) "
        "(run `/artifact` in Antigravity to view verbatim)."
    )
  else:
    mirror_clause = "skip <brain>/critic_review.md mirroring (review.mirrorArtifact=false)"
    report_line = (
        "Full review report: "
        "[40_critic_review.md](file:///<repo>/.workflow/state/40_critic_review.md)."
    )

  lines = [
      f"Required Target 45 Chat Display Template (Sections 6.2-6.3, review.nboDisplayFormat={fmt}):",
      f"Write 1 to 2 concise sentences under all six canonical headings (never a summary table), link .workflow/state/40_critic_review.md, {mirror_clause}, never call ask_question, and stop tool calls.",
      "",
      report_line,
      "",
  ]
  for heading in CANONICAL_SIX_PILLAR_HEADINGS:
    lines.append(heading)
    lines.append("<1 to 2 concise sentences summarizing key findings.>")
    lines.append("")

  if has_nbos is False:
    lines.append(
        "Non-Blocking Observations: None (0 NBOs in canonical 40_critic_review.json)."
    )
  else:
    lines.append("### Non-Blocking Observations (SCAR-PROC-0108)")
    lines.append("")
    lines.extend(_render_nbo_block(fmt, has_nbos=has_nbos))
  return "\n".join(lines)


def render_review_gate_template(
    target: str,
    nbo_display_format: str = "list",
    *,
    review_data: Optional[Mapping[str, Any]] = None,
    mirror_artifact: bool = True,
) -> str:
  """Renders the chat display template for Target 42 or Target 45 from review JSON.

  Args:
    target: Canonical workflow target ID (for example ``"T42"`` or ``"T45"``).
    nbo_display_format: Configured ``review.nboDisplayFormat`` (``"list"`` or
      ``"table"``).
    review_data: Optional parsed canonical ``40_critic_review.json`` dictionary.
    mirror_artifact: Whether ``review.mirrorArtifact`` is enabled (default
      ``True``) to mirror ``40_critic_review.md`` to ``<brain>/critic_review.md``.

  Returns:
    Rendered template string for ``"T42"`` or ``"T45"``, or ``""`` for other
    targets.
  """
  norm_target = str(target or "").strip().upper()
  round_num: Optional[int] = None
  blockers_count: Optional[int] = None
  has_nbos: Optional[bool] = None
  if isinstance(review_data, Mapping):
    raw_round = review_data.get("round")
    if isinstance(raw_round, int) and not isinstance(raw_round, bool) and raw_round >= 1:
      round_num = raw_round
    raw_blockers = review_data.get("blockers")
    if isinstance(raw_blockers, list):
      blockers_count = len(raw_blockers)
    raw_nbos = review_data.get("non_blocking_observations")
    if isinstance(raw_nbos, list):
      has_nbos = len(raw_nbos) > 0

  if norm_target == "T42":
    return render_t42_chat_template(
        nbo_display_format,
        round_num=round_num,
        blockers_count=blockers_count,
        has_nbos=has_nbos,
        mirror_artifact=mirror_artifact,
    )
  if norm_target == "T45":
    return render_t45_chat_template(
        nbo_display_format,
        has_nbos=has_nbos,
        mirror_artifact=mirror_artifact,
    )
  return ""


def _extract_section_body(lines: Sequence[str], start_idx: int) -> str:
  """Extracts lines belonging to a heading section until the next peer or higher heading."""
  start_match = _ANY_HEADING_RE.match(lines[start_idx])
  start_depth = len(start_match.group(1)) if start_match else 6
  body_lines: List[str] = []
  for idx in range(start_idx + 1, len(lines)):
    line = lines[idx]
    next_match = _ANY_HEADING_RE.match(line)
    if next_match and len(next_match.group(1)) <= start_depth:
      break
    body_lines.append(line)
  return "\n".join(body_lines).strip()


def _has_field_label(body: str, label: str) -> bool:
  """Returns True when ``body`` contains a Markdown label such as ``**Wound**:``."""
  pattern = re.compile(
      rf"(?im)(?:^|\s|[-*`])(?:\*\*)?{re.escape(label)}(?:\*\*)?\s*:",
  )
  return bool(pattern.search(body))


def _body_is_explicit_none(body: str) -> bool:
  """Returns True when an NBO section leads with an explicit zero-NBO notice.

  Trailing pause-gate prose, horizontal rules, and approval prompts stay valid.
  An NBO Markdown table or any ``NBO-<n>`` token disqualifies the match.
  """
  non_empty = [ln.strip() for ln in body.splitlines() if ln.strip()]
  if not non_empty:
    return False
  if _EMPTY_NBO_NOTICE_RE.match(non_empty[0]) is None:
    return False
  if _NBO_ITEM_MARKER_RE.search(body):
    return False
  if len(non_empty) == 1:
    return True
  has_table, _ = _find_nbo_table(body)
  return not has_table


def _find_nbo_table(body: str) -> Tuple[bool, bool]:
  """Inspects ``body`` for a six-column NBO Markdown table.

  Returns:
    Tuple ``(has_nbo_table, has_valid_table_with_row)``.
  """
  lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
  for idx, line in enumerate(lines):
    if "|" not in line:
      continue
    cells = [c.strip().lower() for c in line.strip("|").split("|")]
    if len(cells) < 5:
      continue
    required_lower = [col.lower() for col in NBO_REQUIRED_TABLE_COLUMNS]
    if all(
        any(req in cell for cell in cells) for req in required_lower
    ):
      has_sep = idx + 1 < len(lines) and _TABLE_SEP_RE.match(lines[idx + 1]) is not None
      has_row = (
          has_sep
          and idx + 2 < len(lines)
          and "|" in lines[idx + 2]
          and _TABLE_SEP_RE.match(lines[idx + 2]) is None
      )
      return True, has_row
  return False, False


def _validate_nbo_section_body(
    body: str,
    nbo_format: str,
    *,
    has_nbos: Optional[bool],
    errors: List[str],
    missing_fields: List[str],
) -> None:
  """Validates an NBO section body against ``nbo_format`` and ``has_nbos``."""
  if not body:
    errors.append("Non-Blocking Observations section body is empty.")
    return

  if _body_is_explicit_none(body):
    if has_nbos is True:
      errors.append(
          "Canonical 40_critic_review.json contains non-blocking observations, "
          "but chat NBO section states None."
      )
    return

  has_table, has_valid_table_row = _find_nbo_table(body)

  if has_nbos is False:
    if (
        not has_table
        and not _NBO_ITEM_MARKER_RE.search(body)
        and _EMPTY_NBO_PHRASE_RE.search(body)
    ):
      return
    errors.append(
        "Canonical 40_critic_review.json contains 0 non-blocking observations. "
        "State '- None.' in the Non-Blocking Observations section."
    )
    return

  if nbo_format == "table":
    if not has_table:
      errors.append(
          "review.nboDisplayFormat is 'table', but NBO section is missing the "
          "six-column Markdown table (Observation, Location, Impact & Rationale, "
          "Scope Relationship, Proposed Disposition)."
      )
    elif not has_valid_table_row:
      errors.append(
          "review.nboDisplayFormat is 'table', but the NBO Markdown table is "
          "missing a valid separator row or data row."
      )
    return

  # nbo_format == "list"
  if has_table:
    errors.append(
        "review.nboDisplayFormat is 'list', but NBO section used a Markdown "
        "table instead of numbered list entries."
    )
    return

  if not any(_NUMBERED_ITEM_RE.match(ln) for ln in body.splitlines()):
    errors.append(
        "review.nboDisplayFormat is 'list', but NBO section is missing a "
        "numbered list entry (for example '1. **NBO-1** ...')."
    )
  for label in NBO_REQUIRED_LIST_FIELDS:
    if not _has_field_label(body, label):
      missing_fields.append(label)
      errors.append(
          f"NBO list entry is missing required field '{label}'."
      )


def validate_t42_chat_response(
    text: str,
    *,
    nbo_display_format: str = "list",
    has_nbos: Optional[bool] = None,
) -> ReviewChatValidationResult:
  """Validates a Target 42 chat response against Section 5.2 and NBO rules.

  Ignores headings, labels, and tables inside fenced code blocks
  (SCAR-LOCAL-DATA-0001).

  Args:
    text: Assistant chat Markdown content to validate.
    nbo_display_format: Active ``review.nboDisplayFormat`` (``"list"`` or
      ``"table"``).
    has_nbos: Optional ground-truth indicator from canonical
      ``40_critic_review.json`` (True when NBOs exist, False when 0 NBOs,
      None when unknown).

  Returns:
    Immutable ``ReviewChatValidationResult`` detailing any missing sections,
    missing blocker/NBO fields, or NBO display format mismatches.
  """
  fmt = normalize_nbo_display_format(nbo_display_format)
  lines = _strip_fenced_lines(text or "")
  errors: List[str] = []
  missing_sections: List[str] = []
  missing_fields: List[str] = []

  matched_indices: Dict[str, int] = {}
  for idx, raw_line in enumerate(lines):
    stripped = raw_line.strip()
    for sec_name, pattern in _T42_SECTION_PATTERNS:
      if sec_name not in matched_indices and pattern.match(stripped):
        matched_indices[sec_name] = idx
        break

  for sec_name, _ in _T42_SECTION_PATTERNS:
    if sec_name not in matched_indices:
      missing_sections.append(sec_name)
      errors.append(f"Target 42 Blocker Digest is missing required section '{sec_name}'.")

  if not missing_sections:
    ordered_positions = [matched_indices[name] for name in T42_REQUIRED_SECTIONS]
    if ordered_positions != sorted(ordered_positions):
      errors.append(
          "Target 42 Blocker Digest sections are out of canonical order "
          "(Blocker Manifest, Proposed Remediation Strategy, Documentation Impact, "
          "Non-Blocking Observations (NBO) Summary)."
      )

  if "Blocker Manifest" in matched_indices:
    manifest_body = _extract_section_body(lines, matched_indices["Blocker Manifest"])
    if not manifest_body:
      errors.append("Target 42 'Blocker Manifest' section body is empty.")
    else:
      for label in T42_REQUIRED_BLOCKER_FIELDS:
        if not _has_field_label(manifest_body, label):
          missing_fields.append(label)
          errors.append(
              f"Target 42 'Blocker Manifest' is missing required field '{label}'."
          )

  for prose_sec in ("Proposed Remediation Strategy", "Documentation Impact"):
    if prose_sec in matched_indices:
      sec_body = _extract_section_body(lines, matched_indices[prose_sec])
      if not sec_body:
        errors.append(f"Target 42 '{prose_sec}' section body is empty.")

  nbo_sec_name = "Non-Blocking Observations (NBO) Summary"
  if nbo_sec_name in matched_indices:
    nbo_body = _extract_section_body(lines, matched_indices[nbo_sec_name])
    _validate_nbo_section_body(
        nbo_body,
        fmt,
        has_nbos=has_nbos,
        errors=errors,
        missing_fields=missing_fields,
    )

  return ReviewChatValidationResult(
      valid=not errors,
      target="T42",
      nbo_display_format=fmt,
      errors=tuple(errors),
      missing_sections=tuple(missing_sections),
      missing_fields=tuple(missing_fields),
  )


def validate_t45_chat_response(
    text: str,
    *,
    nbo_display_format: str = "list",
    has_nbos: Optional[bool] = None,
) -> ReviewChatValidationResult:
  """Validates a Target 45 chat response against Sections 6.2 and 6.3.

  Ignores headings, links, and tables inside fenced code blocks
  (SCAR-LOCAL-DATA-0001).

  Args:
    text: Assistant chat Markdown content to validate.
    nbo_display_format: Active ``review.nboDisplayFormat`` (``"list"`` or
      ``"table"``).
    has_nbos: Optional ground-truth indicator from canonical
      ``40_critic_review.json`` (True when NBOs exist, False when 0 NBOs,
      None when unknown).

  Returns:
    Immutable ``ReviewChatValidationResult`` detailing any missing Six-Pillar
    headings, missing ``40_critic_review.md`` reference, or NBO formatting
    violations.
  """
  fmt = normalize_nbo_display_format(nbo_display_format)
  lines = _strip_fenced_lines(text or "")
  outside_text = "\n".join(lines)
  errors: List[str] = []
  missing_sections: List[str] = []
  missing_fields: List[str] = []

  pillar_positions: Dict[str, int] = {}
  for idx, raw_line in enumerate(lines):
    stripped = raw_line.strip()
    for heading in CANONICAL_SIX_PILLAR_HEADINGS:
      if heading not in pillar_positions and stripped == heading:
        pillar_positions[heading] = idx
        break

  for heading in CANONICAL_SIX_PILLAR_HEADINGS:
    if heading not in pillar_positions:
      missing_sections.append(heading)
      errors.append(
          f"Target 45 review summary is missing canonical heading '{heading}'."
      )

  if not missing_sections:
    ordered = [pillar_positions[h] for h in CANONICAL_SIX_PILLAR_HEADINGS]
    if ordered != sorted(ordered):
      errors.append(
          "Target 45 canonical Six-Pillar headings are out of canonical order."
      )

  for heading in CANONICAL_SIX_PILLAR_HEADINGS:
    if heading in pillar_positions:
      body = _extract_section_body(lines, pillar_positions[heading])
      if not body:
        errors.append(
            f"Target 45 canonical heading '{heading}' must contain 1 to 2 concise sentences."
        )

  if "40_critic_review.md" not in outside_text:
    errors.append(
        "Target 45 review summary must include a link or reference to 40_critic_review.md."
    )

  nbo_idx: Optional[int] = None
  for idx, raw_line in enumerate(lines):
    if _T45_NBO_HEADING_RE.match(raw_line.strip()):
      nbo_idx = idx
      break

  if nbo_idx is not None:
    nbo_body = _extract_section_body(lines, nbo_idx)
    _validate_nbo_section_body(
        nbo_body,
        fmt,
        has_nbos=has_nbos,
        errors=errors,
        missing_fields=missing_fields,
    )
  elif has_nbos is True:
    missing_sections.append("Non-Blocking Observations")
    errors.append(
        "Canonical 40_critic_review.json contains non-blocking observations, "
        "but Target 45 chat summary omitted the 'Non-Blocking Observations' section."
    )

  return ReviewChatValidationResult(
      valid=not errors,
      target="T45",
      nbo_display_format=fmt,
      errors=tuple(errors),
      missing_sections=tuple(missing_sections),
      missing_fields=tuple(missing_fields),
  )


def validate_review_chat_response(
    target: str,
    text: str,
    *,
    nbo_display_format: str = "list",
    has_nbos: Optional[bool] = None,
) -> ReviewChatValidationResult:
  """Validates a Target 42 or Target 45 chat response by canonical target ID.

  Args:
    target: Canonical workflow target ID (``"T42"`` or ``"T45"``).
    text: Assistant chat Markdown content to validate.
    nbo_display_format: Active ``review.nboDisplayFormat`` (``"list"`` or
      ``"table"``).
    has_nbos: Optional NBO presence indicator from canonical review JSON.

  Returns:
    Immutable ``ReviewChatValidationResult``.

  Raises:
    ValueError: If ``target`` is not ``"T42"`` or ``"T45"``.
  """
  norm = str(target or "").strip().upper()
  if norm == "T42":
    return validate_t42_chat_response(
        text, nbo_display_format=nbo_display_format, has_nbos=has_nbos
    )
  if norm == "T45":
    return validate_t45_chat_response(
        text, nbo_display_format=nbo_display_format, has_nbos=has_nbos
    )
  raise ValueError(
      f"Unsupported review chat template target '{target}'. Expected 'T42' or 'T45'."
  )

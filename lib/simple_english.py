"""Shared Simple English prose validator and protected-span masker (GH-878).

Provides a single pure-leaf validation engine enforcing Makeflow's Simple
English rules across archaeology receipts, Target 20 plans, critic reviews,
Target 42/45 chat summaries, and changelog entries. Masks non-prose spans
(fenced code blocks, inline code, display/inline math, URLs, Markdown link
targets, file paths, headings, and table separator/header rows) before
checking contractions, semicolons, em-dashes, and the 25-word sentence limit.

This module uses Python standard library imports only so every workflow gate,
report validator, and chat validator can depend downward without cycles.
"""

from dataclasses import dataclass
import re
import string
from typing import List, Optional, Tuple

DEFAULT_MAX_SENTENCE_WORDS: int = 25

_PUNCTUATION_CHARS: str = string.punctuation + "\u00ab\u00bb\u201c\u201d\u2018\u2019"

CONTRACTION_RE: re.Pattern = re.compile(
    r"\b(?:don['\u2019]t|doesn['\u2019]t|didn['\u2019]t|won['\u2019]t|"
    r"can['\u2019]t|cannot['\u2019]t|isn['\u2019]t|aren['\u2019]t|"
    r"wasn['\u2019]t|weren['\u2019]t|haven['\u2019]t|hasn['\u2019]t|"
    r"hadn['\u2019]t|wouldn['\u2019]t|shouldn['\u2019]t|couldn['\u2019]t|"
    r"mustn['\u2019]t|ain['\u2019]t|shan['\u2019]t|needn['\u2019]t|"
    r"mightn['\u2019]t|i['\u2019]m|you['\u2019]re|we['\u2019]re|"
    r"they['\u2019]re|i['\u2019]ve|you['\u2019]ve|we['\u2019]ve|"
    r"they['\u2019]ve|i['\u2019]ll|you['\u2019]ll|we['\u2019]ll|"
    r"they['\u2019]ll|he['\u2019]ll|she['\u2019]ll|i['\u2019]d|"
    r"you['\u2019]d|we['\u2019]d|they['\u2019]d|he['\u2019]d|"
    r"she['\u2019]d|it['\u2019]s|that['\u2019]s|there['\u2019]s|"
    r"here['\u2019]s|what['\u2019]s|who['\u2019]s|where['\u2019]s|"
    r"when['\u2019]s|why['\u2019]s|how['\u2019]s|he['\u2019]s|"
    r"she['\u2019]s|let['\u2019]s)\b",
    re.IGNORECASE,
)

_FENCE_OPEN_RE: re.Pattern = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE: re.Pattern = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_DISPLAY_MATH_DELIM_RE: re.Pattern = re.compile(r"^[ \t]*\$\$[ \t]*$")
_HEADING_RE: re.Pattern = re.compile(r"^ {0,3}#{1,6}[ \t]+\S")
_HORIZONTAL_RULE_RE: re.Pattern = re.compile(r"^ {0,3}(?:[-*_][ \t]*){3,}$")
_TABLE_SEP_RE: re.Pattern = re.compile(
    r"^[ \t]*\|?(?:[ \t]*:?-{2,}:?[ \t]*\|)+[ \t]*:?-{2,}:?[ \t]*\|?[ \t]*$"
)
_BLOCKQUOTE_PREFIX_RE: re.Pattern = re.compile(r"^ {0,3}(?:>[ \t]*)+")
_LIST_MARKER_RE: re.Pattern = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+")
_GHERKIN_LINE_RE: re.Pattern = re.compile(
    r"^[ \t]*(?:"
    r"(?:Feature|Background|Scenario[ \t]+Outline|Scenario|Examples)[ \t]*:"
    r"|(?:\*\*|__)?(?:Given|When|Then|And|But)(?:\*\*|__)?\b"
    r")",
    re.IGNORECASE,
)

_MULTI_BACKTICK_CODE_RE: re.Pattern = re.compile(
    r"(``+)(?!`)[^\n]*?(?<!`)\1"
)
_SINGLE_BACKTICK_CODE_RE: re.Pattern = re.compile(r"`[^`\n]*`")
_INLINE_DISPLAY_MATH_RE: re.Pattern = re.compile(r"\$\$[\s\S]+?\$\$")
_INLINE_MATH_RE: re.Pattern = re.compile(
    r"(?<!\$)\$(?!\$)([^\$\n]+?)(?<!\$)\$(?!\$)"
)
_MD_IMAGE_RE: re.Pattern = re.compile(
    r"!\[([^\]]*)\]\((?:[^()\s]|\([^()\s]*\))+(?:[ \t]+\"[^\"]*\")?\)"
)
_MD_LINK_RE: re.Pattern = re.compile(
    r"\[([^\]]+)\]\((?:[^()\s]|\([^()\s]*\))+(?:[ \t]+\"[^\"]*\")?\)"
)
_BARE_URL_RE: re.Pattern = re.compile(
    r"\b(?:(?:https?|file|ftp)://|mailto:)[^\s<>\"'`]+"
)
_URL_TRAILING_PUNCT: str = ".,!?;:)]}"

# File paths and file:line refs explicitly exclude apostrophes, semicolons, and
# em-dashes so contractions or forbidden punctuation cannot hide inside paths.
_SLASH_PATH_RE: re.Pattern = re.compile(
    r"(?<![A-Za-z0-9_'/\u2019])"
    r"(?:\.{0,2}/)?(?:[A-Za-z0-9_.*<>-]+/)+[A-Za-z0-9_.*<>:-]+"
    r"(?![A-Za-z0-9_/'\u2019])"
)
_KNOWN_FILENAME_RE: re.Pattern = re.compile(
    r"(?<![A-Za-z0-9_./'\u2019])"
    r"[A-Za-z0-9_<>-]+\."
    r"(?:py|md|json|yaml|yml|toml|txt|sh|js|ts|db|mdc|feature|sql|xml|html|css|cfg|ini|lock)"
    r"(?::\d+(?:-\d+)?)?"
    r"(?![A-Za-z0-9_/'\u2019])"
)
_PATH_TRAILING_PUNCT: str = ".,!?:)]}"

_STANDALONE_MASKED_BLOCK_RE: re.Pattern = re.compile(
    r"(?:^|\r?\n)[ \t]*(?:__FENCED_CODE__|__DISPLAY_MATH__)[ \t]*(?=\r?\n|$)"
)
_SENTENCE_SPLIT_RE: re.Pattern = re.compile(
    r"(?:(?<=[.!?])"
    r"|(?<=[.!?][\"'\u201d\u2019)\]])"
    r"|(?<=[.!?][\"'\u201d\u2019)\]]{2}))(?:\s+|$)"
)
_INLINE_FENCE_RE: re.Pattern = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")


@dataclass(frozen=True)
class SimpleEnglishViolation:
  """Immutable record describing one Simple English prose violation.

  Attributes:
    location: Field, section, or line context where the violation occurred.
    rule: Machine-readable rule key (``"semicolon"``, ``"em_dash"``,
      ``"contraction"``, or ``"word_limit"``).
    message: Actionable human-readable diagnostic message.
    excerpt: Offending sentence or matched token excerpt.
  """

  location: str
  rule: str
  message: str
  excerpt: str


def _mask_url_match(match: re.Match) -> str:
  """Replaces a matched bare URL with ``__URL__`` while preserving trailing punctuation."""
  raw = match.group(0)
  trimmed = raw.rstrip(_URL_TRAILING_PUNCT)
  trailing = raw[len(trimmed) :]
  if not trimmed:
    return raw
  return f" __URL__ {trailing}"


def _mask_path_match(match: re.Match) -> str:
  """Replaces a matched file path with ``__PATH__`` while preserving trailing punctuation."""
  raw = match.group(0)
  trimmed = raw.rstrip(_PATH_TRAILING_PUNCT)
  trailing = raw[len(trimmed) :]
  if not trimmed:
    return raw
  # Avoid masking plain English slash pairs like "and/or" or "list/table" when
  # neither segment contains a dot, underscore, angle bracket, colon, or wildcard asterisk.
  if "/" in trimmed and not any(
      ch in trimmed for ch in (".", "_", "<", ">", ":", "*")
  ) and trimmed.count("/") == 1 and not trimmed.startswith("/"):
    return raw
  return f" __PATH__ {trailing}"


def mask_protected_spans(text: str) -> str:
  """Masks non-prose spans with atomic tokens before Simple English checks.

  Masks fenced code blocks, inline code spans, display and inline math,
  Markdown image/link targets (retaining visible link label text), bare URLs
  (preserving trailing sentence punctuation), and file paths or ``file:line``
  references. Apostrophes are excluded from path patterns so contractions can
  never hide inside slash-separated prose.

  Args:
    text: Raw prose string containing optional code, math, links, or paths.

  Returns:
    Masked prose string ready for punctuation, contraction, and sentence checks.
  """
  content = text or ""
  masked = _INLINE_FENCE_RE.sub(" __FENCED_CODE__ ", content)
  masked = _MULTI_BACKTICK_CODE_RE.sub(" __INLINE_CODE__ ", masked)
  masked = _SINGLE_BACKTICK_CODE_RE.sub(" __INLINE_CODE__ ", masked)
  masked = _INLINE_DISPLAY_MATH_RE.sub(" __DISPLAY_MATH__ ", masked)
  masked = _INLINE_MATH_RE.sub(" __INLINE_MATH__ ", masked)
  masked = _MD_IMAGE_RE.sub(
      lambda m: m.group(1).strip() or " __IMAGE__ ", masked
  )
  masked = _MD_LINK_RE.sub(r"\1", masked)
  masked = _BARE_URL_RE.sub(_mask_url_match, masked)
  masked = _SLASH_PATH_RE.sub(_mask_path_match, masked)
  masked = _KNOWN_FILENAME_RE.sub(_mask_path_match, masked)
  return masked


def split_prose_sentences(text: str) -> List[str]:
  """Splits prose into sentences after masking protected spans.

  Splits across standalone masked code or math blocks and terminal punctuation.
  Also splits when terminal punctuation sits inside closing quotes,
  parentheses, or brackets.

  Args:
    text: Input prose string (raw or already masked).

  Returns:
    Ordered list of non-empty masked sentence strings.
  """
  if not text:
    return []
  masked = mask_protected_spans(text)
  segments = _STANDALONE_MASKED_BLOCK_RE.split(masked)
  sentences: List[str] = []
  for segment in segments:
    stripped_seg = segment.strip()
    if not stripped_seg:
      continue
    for raw_sentence in _SENTENCE_SPLIT_RE.split(stripped_seg):
      cleaned = raw_sentence.strip()
      if cleaned:
        sentences.append(cleaned)
  return sentences


def count_words_in_sentence(sentence: str) -> int:
  """Counts non-empty word tokens in a single masked sentence.

  Args:
    sentence: Single masked sentence string.

  Returns:
    Number of non-empty word tokens after stripping surrounding punctuation.
  """
  count = 0
  for token in sentence.split():
    cleaned = token.strip(_PUNCTUATION_CHARS)
    if cleaned:
      count += 1
  return count


def _split_markdown_table_cells(raw_line: str) -> List[str]:
  """Splits a Markdown table data row into individual cell strings on unescaped pipes."""
  stripped = raw_line.strip()
  if stripped.startswith("|"):
    stripped = stripped[1:]
  if stripped.endswith("|") and not stripped.endswith("\\|"):
    stripped = stripped[:-1]
  cells: List[str] = []
  buf: List[str] = []
  escaped = False
  in_code = False
  for ch in stripped:
    if escaped:
      buf.append(ch)
      escaped = False
      continue
    if ch == "\\" and not in_code:
      escaped = True
      buf.append(ch)
      continue
    if ch == "`":
      in_code = not in_code
      buf.append(ch)
      continue
    if ch == "|" and not in_code:
      cells.append("".join(buf).strip())
      buf = []
      continue
    buf.append(ch)
  cells.append("".join(buf).strip())
  return [cell for cell in cells if cell]


def _extract_prose_units(
    text: str,
    *,
    base_line: int = 1,
    track_markdown: bool = True,
) -> List[Tuple[int, str, bool]]:
  """Segments text into ``(line_no, unit_text, is_table_cell)`` prose units.

  Tracks CommonMark triple-or-more backtick and tilde fences (SCAR-DATA-0014)
  plus multi-line ``$$`` display math blocks. Skips headings, horizontal rules,
  and table header/separator rows. Keeps list items, Gherkin clauses, and table
  cells as separate prose units while joining wrapped continuation lines inside
  paragraphs and list items so long sentences cannot evade validation.
  """
  lines = text.splitlines()
  if not track_markdown:
    joined = " ".join(ln.strip() for ln in lines if ln.strip())
    return [(base_line, joined, False)] if joined else []

  units: List[Tuple[int, str, bool]] = []
  active_line: Optional[int] = None
  active_parts: List[str] = []

  def _flush() -> None:
    nonlocal active_line, active_parts
    if active_parts and active_line is not None:
      units.append((active_line, " ".join(active_parts), False))
    active_line = None
    active_parts = []

  fence_char: Optional[str] = None
  fence_len = 0
  in_display_math = False
  total = len(lines)

  for idx, raw_line in enumerate(lines):
    line_no = base_line + idx
    stripped = raw_line.strip()

    if fence_char is not None:
      m_close = _FENCE_CLOSE_RE.match(raw_line)
      if (
          m_close
          and m_close.group(1)[0] == fence_char
          and len(m_close.group(1)) >= fence_len
      ):
        fence_char = None
        fence_len = 0
      continue

    if in_display_math:
      if _DISPLAY_MATH_DELIM_RE.match(raw_line):
        in_display_math = False
      continue

    m_open = _FENCE_OPEN_RE.match(raw_line)
    if m_open:
      marker = m_open.group(1)
      rest = m_open.group(2)
      if not (marker[0] == "`" and "`" in rest):
        _flush()
        fence_char = marker[0]
        fence_len = len(marker)
        continue

    if _DISPLAY_MATH_DELIM_RE.match(raw_line):
      _flush()
      in_display_math = True
      continue

    if not stripped:
      _flush()
      continue

    content = _BLOCKQUOTE_PREFIX_RE.sub("", raw_line)
    content_stripped = content.strip()
    if not content_stripped:
      _flush()
      continue

    if _HEADING_RE.match(content) or _HORIZONTAL_RULE_RE.match(content_stripped):
      _flush()
      continue

    if _TABLE_SEP_RE.match(content_stripped):
      _flush()
      continue

    next_is_table_sep = (
        idx + 1 < total
        and bool(_TABLE_SEP_RE.match(_BLOCKQUOTE_PREFIX_RE.sub("", lines[idx + 1]).strip()))
    )
    if content_stripped.startswith("|") or ("|" in content_stripped and next_is_table_sep):
      _flush()
      if next_is_table_sep:
        continue
      for cell in _split_markdown_table_cells(content_stripped):
        units.append((line_no, cell, True))
      continue

    list_match = _LIST_MARKER_RE.match(content)
    if list_match:
      _flush()
      body = content[list_match.end() :].strip()
      if body:
        active_line = line_no
        active_parts = [body]
      continue

    if _GHERKIN_LINE_RE.match(content):
      _flush()
      active_line = line_no
      active_parts = [content_stripped]
      continue

    if active_line is None:
      active_line = line_no
    active_parts.append(content_stripped)

  _flush()
  return units


def _format_location(
    context_label: str, line_no: int, *, include_line: bool
) -> str:
  """Builds a concise location string with optional 1-based line number."""
  if include_line:
    return f"{context_label} (line {line_no})"
  return context_label


def check_simple_english_prose(
    text: str,
    *,
    context_label: str,
    max_words: int = DEFAULT_MAX_SENTENCE_WORDS,
    track_markdown: bool = True,
    allow_table_row_punctuation: bool = False,
    base_line: int = 1,
    include_line_numbers: Optional[bool] = None,
) -> Tuple[SimpleEnglishViolation, ...]:
  """Checks prose against Simple English rules and returns structured violations.

  Rejects contractions, semicolons (``;``), em-dashes (``—``), and sentences
  exceeding ``max_words`` outside protected non-prose spans.

  Args:
    text: Prose or Markdown string to validate.
    context_label: Human-readable field or section identifier for diagnostics.
    max_words: Maximum allowed words per sentence (defaults to ``25``).
    track_markdown: When True, parse Markdown fences, headings, tables, lists,
      and Gherkin clauses before checking prose units.
    allow_table_row_punctuation: When True, exempt Markdown table cells from
      semicolon and em-dash checks (for backward-compatible changelog rows).
    base_line: Starting 1-based line offset for diagnostics (defaults to ``1``).
    include_line_numbers: Optional explicit toggle for line numbers in error
      locations. Defaults to True when ``text`` contains multiple lines or
      ``base_line > 1``.

  Returns:
    Immutable tuple of ``SimpleEnglishViolation`` records (empty when valid).
  """
  if not isinstance(text, str) or not text.strip():
    return ()

  show_lines = (
      include_line_numbers
      if include_line_numbers is not None
      else ("\n" in text or base_line > 1)
  )
  units = _extract_prose_units(
      text, base_line=base_line, track_markdown=track_markdown
  )
  violations: List[SimpleEnglishViolation] = []

  for line_no, unit_text, is_table_cell in units:
    loc = _format_location(context_label, line_no, include_line=show_lines)
    masked = mask_protected_spans(unit_text)

    if not (allow_table_row_punctuation and is_table_cell):
      if ";" in masked:
        violations.append(
            SimpleEnglishViolation(
                location=loc,
                rule="semicolon",
                message=(
                    f"{loc} contains forbidden semicolon ';' outside protected spans: "
                    f"{unit_text!r}. Split into separate sentences."
                ),
                excerpt=unit_text,
            )
        )
      if "\u2014" in masked:
        violations.append(
            SimpleEnglishViolation(
                location=loc,
                rule="em_dash",
                message=(
                    f"{loc} contains forbidden em-dash '\u2014' outside protected spans: "
                    f"{unit_text!r}. Rewrite without em-dashes."
                ),
                excerpt=unit_text,
            )
        )

    contraction_match = CONTRACTION_RE.search(masked)
    if contraction_match:
      token = contraction_match.group(0)
      violations.append(
          SimpleEnglishViolation(
              location=loc,
              rule="contraction",
              message=(
                  f"{loc} contains forbidden contraction {token!r} outside protected spans: "
                  f"{unit_text!r}. Expand the contraction."
              ),
              excerpt=token,
          )
      )

    for sentence in split_prose_sentences(masked):
      word_count = count_words_in_sentence(sentence)
      if word_count > max_words:
        violations.append(
            SimpleEnglishViolation(
                location=loc,
                rule="word_limit",
                message=(
                    f"{loc} sentence exceeds {max_words}-word Simple English limit "
                    f"({word_count} > {max_words} words): {sentence!r}. "
                    f"Rewrite into shorter sentences under {max_words} words."
                ),
                excerpt=sentence,
            )
        )

  return tuple(violations)


def validate_simple_english_prose(
    text: str,
    *,
    context_label: str,
    max_words: int = DEFAULT_MAX_SENTENCE_WORDS,
    track_markdown: bool = True,
    allow_table_row_punctuation: bool = False,
    base_line: int = 1,
    include_line_numbers: Optional[bool] = None,
) -> List[str]:
  """Validates prose against Simple English rules and returns diagnostic strings.

  Args:
    text: Prose or Markdown string to validate.
    context_label: Human-readable field or section identifier for diagnostics.
    max_words: Maximum allowed words per sentence (defaults to ``25``).
    track_markdown: When True, parse Markdown fences, headings, tables, lists,
      and Gherkin clauses before checking prose units.
    allow_table_row_punctuation: When True, exempt Markdown table cells from
      semicolon and em-dash checks.
    base_line: Starting 1-based line offset for diagnostics (defaults to ``1``).
    include_line_numbers: Optional explicit toggle for line numbers in error
      locations.

  Returns:
    List of actionable error messages (empty list when prose is valid).
  """
  return [
      violation.message
      for violation in check_simple_english_prose(
          text,
          context_label=context_label,
          max_words=max_words,
          track_markdown=track_markdown,
          allow_table_row_punctuation=allow_table_row_punctuation,
          base_line=base_line,
          include_line_numbers=include_line_numbers,
      )
  ]

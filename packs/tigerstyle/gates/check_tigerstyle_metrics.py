"""Deterministic TigerStyle cross-language structural metrics gate (Apache-2.0).

Enforces TigerBeetle TigerStyle structural invariants across Zig, C, C++, Rust,
and Go using only the Python standard library:
  1. Hard 70-line function length limit (configurable via ``.workflow/tigerstyle_gates.json``).
  2. Minimum assertion density on non-trivial functions (default >= 2 assertions
     for functions with >= 10 non-empty body lines).
  3. Zig lexical safety checks (unbounded ``while (true)``, direct self-recursion,
     and negated compound conditions) to supplement Makeflow's non-AST Zig
     receipt coverage disclosure.

Attribution: Informed by TigerBeetle Systems, Inc. ``docs/TIGER_STYLE.md`` (Apache-2.0).
"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, List, Mapping, Optional, Sequence, Tuple

CONFIG_REL_PATH = ".workflow/tigerstyle_gates.json"
DEFAULT_MAX_FUNCTION_LINES = 70
DEFAULT_MIN_ASSERTIONS_PER_FUNCTION = 2
DEFAULT_ASSERTION_CHECK_MIN_LINES = 10

SUPPORTED_EXTENSIONS = frozenset({
    ".zig",
    ".c",
    ".h",
    ".cc",
    ".cpp",
    ".cxx",
    ".hh",
    ".hpp",
    ".hxx",
    ".rs",
    ".go",
})

_CPP_EXTENSIONS = frozenset({".cc", ".cpp", ".cxx", ".hh", ".hpp", ".hxx"})

_NON_FUNCTION_KEYWORDS = frozenset({
    "if",
    "else",
    "for",
    "while",
    "switch",
    "catch",
    "do",
    "struct",
    "union",
    "enum",
    "class",
    "namespace",
    "typedef",
    "return",
    "sizeof",
    "typeof",
    "alignof",
    "static_assert",
    "extern",
    "template",
})

_ASSERTION_RE = re.compile(
    r"\b(?:std\.debug\.assert|debug_assert_eq!|debug_assert_ne!|debug_assert!"
    r"|assert_eq!|assert_ne!|assert!|static_assert|comptime\s+assert"
    r"|TIGER_ASSERT|assert_invariant|assert)\s*\("
)
_ZIG_RUST_FN_NAME_RE = re.compile(r"\bfn\s+([A-Za-z_][A-Za-z0-9_]*)")
_GO_FUNC_NAME_RE = re.compile(
    r"\bfunc\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)"
)
_C_CPP_CONTAINER_RE = re.compile(
    r"\b(?:namespace|class|struct|extern)\b[^{;]*$"
)
_C_CPP_FN_DECL_RE = re.compile(
    r"(?:^|[;\n}:])\s*"
    r"(?:[A-Za-z_][A-Za-z0-9_:<>*&\s,]*?)"
    r"(?:(?<=[\s*&~:])|(?<=::))([A-Za-z_][A-Za-z0-9_]*)\s*"
    r"\(([^;{}]*)\)\s*"
    r"(?:const\b\s*)?(?:noexcept(?:\s*\([^)]*\))?\s*)?"
    r"(?:override\b\s*)?(?:final\b\s*)?"
    r"(?:->\s*[A-Za-z0-9_:<>*&\s]+\s*)?"
    r"(?::\s*[^{;]+)?$"
)
_ZIG_UNBOUNDED_WHILE_RE = re.compile(r"\bwhile\s*\(\s*true\s*\)")
_ZIG_IF_RE = re.compile(r"\bif\s*\(")
_ZIG_COMPOUND_OP_RE = re.compile(r"(?:\band\b|\bor\b|&&|\|\|)")
_ZIG_RETURN_BRACE_KW_RE = re.compile(
    r"\b(?:error|struct|enum|union)\s*(?:\([^)]*\)\s*)?$"
)
_GO_RETURN_BRACE_KW_RE = re.compile(r"\b(?:interface|struct)\s*$")
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_BIN_DIGITS = frozenset("01")


def _is_cpp_digit_separator(source_text: str, quote_idx: int) -> bool:
  """Returns True when ``'`` at ``quote_idx`` is a C++14 numeric digit separator.

  Requires the enclosing literal token before ``quote_idx`` to start with a
  decimal digit (excluding C++20 character prefixes like ``u8'0'`` or ``L'a'``)
  and validates adjacent digits against the literal radix (hex, binary, or decimal).
  """
  n = len(source_text)
  if quote_idx <= 0 or quote_idx + 1 >= n:
    return False
  prev_ch = source_text[quote_idx - 1]
  next_ch = source_text[quote_idx + 1]
  if prev_ch not in _HEX_DIGITS or next_ch not in _HEX_DIGITS:
    return False

  pos = quote_idx - 1
  while pos >= 0 and (
      source_text[pos].isalnum() or source_text[pos] in ("_", "'")
  ):
    pos -= 1
  token = source_text[pos + 1 : quote_idx]
  if not token or not token[0].isdigit():
    return False

  lower_tok = token.lower()
  if lower_tok.startswith("0x"):
    return len(token) > 2 and prev_ch in _HEX_DIGITS and next_ch in _HEX_DIGITS
  if lower_tok.startswith("0b"):
    return len(token) > 2 and prev_ch in _BIN_DIGITS and next_ch in _BIN_DIGITS
  return prev_ch.isdigit() and next_ch.isdigit()


@dataclass(frozen=True)
class MetricsConfig:
  """Immutable configuration for TigerStyle structural metrics checks.

  Attributes:
    max_function_lines: Maximum permitted inclusive line span per function.
    min_assertions_per_function: Minimum assertion calls required in non-trivial
      functions (0 disables assertion density enforcement).
    assertion_check_min_lines: Minimum non-empty stripped body lines before a
      function is treated as non-trivial for assertion density checks.
  """

  max_function_lines: int = DEFAULT_MAX_FUNCTION_LINES
  min_assertions_per_function: int = DEFAULT_MIN_ASSERTIONS_PER_FUNCTION
  assertion_check_min_lines: int = DEFAULT_ASSERTION_CHECK_MIN_LINES


@dataclass(frozen=True)
class FunctionMetric:
  """Measured structural metrics for one parsed function body.

  Attributes:
    name: Function identifier.
    start_line: 1-indexed line where the function declaration starts.
    end_line: 1-indexed line where the matching closing brace appears.
    line_span: Inclusive line count ``end_line - start_line + 1``.
    non_empty_body_lines: Count of non-empty stripped lines inside the body.
    assertion_count: Count of recognized assertion calls inside the body.
    body_text: Comment- and string-stripped body substring between ``{`` and ``}``.
  """

  name: str
  start_line: int
  end_line: int
  line_span: int
  non_empty_body_lines: int
  assertion_count: int
  body_text: str


@dataclass(frozen=True)
class MetricViolation:
  """Immutable structural violation emitted by the TigerStyle metrics gate.

  Attributes:
    rel_path: Repository-relative POSIX file path.
    line: 1-indexed line number of the violation.
    rule_id: Stable short structural rule identifier.
    message: Actionable violation diagnostic string.
  """

  rel_path: str
  line: int
  rule_id: str
  message: str

  def format(self) -> str:
    """Formats this violation as a single-line diagnostic."""
    return f"{self.rel_path}:{self.line}: [{self.rule_id}] {self.message}"


def _parse_int_env(
    raw: Optional[str], label: str, min_val: int
) -> Tuple[Optional[int], Optional[str]]:
  """Parses an integer configuration value bounded below by ``min_val``."""
  if raw is None or not str(raw).strip():
    return None, None
  try:
    parsed = int(str(raw).strip())
  except ValueError:
    return None, f"Invalid integer for {label}: {raw!r}."
  if parsed < min_val:
    return None, f"{label} must be >= {min_val}, got {parsed}."
  return parsed, None


def _parse_strict_int(
    raw: Any, label: str, min_val: int
) -> Tuple[Optional[int], Optional[str]]:
  """Validates a strict JSON integer (rejecting booleans) bounded by ``min_val``."""
  if raw is None:
    return None, None
  if isinstance(raw, bool) or not isinstance(raw, int):
    return None, f"{label} must be an integer >= {min_val}."
  if raw < min_val:
    return None, f"{label} must be >= {min_val}, got {raw}."
  return raw, None


def _resolve_contained_path(
    repo_root: Path, raw_rel: str, label: str
) -> Tuple[Optional[Path], Optional[str]]:
  """Resolves a relative path strictly inside ``repo_root`` (rejecting symlink escapes)."""
  if (
      not isinstance(raw_rel, str)
      or not raw_rel.strip()
      or "\x00" in raw_rel
      or "\n" in raw_rel
      or "\r" in raw_rel
  ):
    return None, f"{label} path must be a non-empty relative path."
  cleaned = raw_rel.strip().replace("\\", "/")
  if os.path.isabs(cleaned) or cleaned.startswith("/"):
    return None, f"{label} path '{raw_rel}' resolves outside repository root."
  try:
    resolved_root = repo_root.resolve()
    candidate = (resolved_root / cleaned).resolve()
  except (OSError, RuntimeError) as exc:
    return None, f"{label} path '{raw_rel}' failed containment resolution: {exc}"
  if not candidate.is_relative_to(resolved_root):
    return None, f"{label} path '{raw_rel}' resolves outside repository root."
  return candidate, None


def load_metrics_config(
    repo_root: Path, env: Mapping[str, str]
) -> Tuple[MetricsConfig, List[str]]:
  """Loads structural metrics configuration from JSON and allowlisted env vars.

  Args:
    repo_root: Repository root directory.
    env: Environment variable mapping.

  Returns:
    Tuple of ``(MetricsConfig, error_messages)``.
  """
  errors: List[str] = []
  max_lines = DEFAULT_MAX_FUNCTION_LINES
  min_asserts = DEFAULT_MIN_ASSERTIONS_PER_FUNCTION
  assert_min_lines = DEFAULT_ASSERTION_CHECK_MIN_LINES

  raw_cfg_path = repo_root / CONFIG_REL_PATH
  if os.path.lexists(raw_cfg_path):
    cfg_path, path_err = _resolve_contained_path(
        repo_root, CONFIG_REL_PATH, CONFIG_REL_PATH
    )
    if path_err:
      errors.append(path_err)
    elif cfg_path is not None and cfg_path.is_file():
      try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
      except (OSError, ValueError) as exc:
        errors.append(f"Failed to parse {CONFIG_REL_PATH}: {exc}")
        data = None
      if data is not None:
        if not isinstance(data, dict):
          errors.append(f"{CONFIG_REL_PATH} must contain a JSON object.")
        else:
          val, err = _parse_strict_int(
              data.get("maxFunctionLines"), "maxFunctionLines", 1
          )
          if err:
            errors.append(err)
          elif val is not None:
            max_lines = val

          val, err = _parse_strict_int(
              data.get("minAssertionsPerFunction"),
              "minAssertionsPerFunction",
              0,
          )
          if err:
            errors.append(err)
          elif val is not None:
            min_asserts = val

          val, err = _parse_strict_int(
              data.get("assertionCheckMinLines"), "assertionCheckMinLines", 1
          )
          if err:
            errors.append(err)
          elif val is not None:
            assert_min_lines = val

  for env_key, min_val, target in (
      ("MAKEFLOW_TIGERSTYLE_MAX_FUNCTION_LINES", 1, "max_lines"),
      ("MAKEFLOW_TIGERSTYLE_MIN_ASSERTIONS", 0, "min_asserts"),
      ("MAKEFLOW_TIGERSTYLE_ASSERTION_MIN_LINES", 1, "assert_min_lines"),
  ):
    val, err = _parse_int_env(env.get(env_key), env_key, min_val)
    if err:
      errors.append(err)
    elif val is not None:
      if target == "max_lines":
        max_lines = val
      elif target == "min_asserts":
        min_asserts = val
      else:
        assert_min_lines = val

  return (
      MetricsConfig(
          max_function_lines=max_lines,
          min_assertions_per_function=min_asserts,
          assertion_check_min_lines=assert_min_lines,
      ),
      errors,
  )


def _match_rust_raw_string(source_text: str, idx: int) -> Optional[Tuple[int, int]]:
  """Matches a Rust raw string starting at ``idx`` and returns ``(hash_count, quote_idx)``."""
  if idx > 0 and (source_text[idx - 1].isalnum() or source_text[idx - 1] == "_"):
    return None
  n = len(source_text)
  pos = idx
  if source_text[pos] in ("b", "c") and pos + 1 < n and source_text[pos + 1] == "r":
    pos += 1
  if pos >= n or source_text[pos] != "r":
    return None
  pos += 1
  hashes = 0
  while pos < n and source_text[pos] == "#":
    hashes += 1
    pos += 1
  if pos < n and source_text[pos] == '"':
    return hashes, pos
  return None


def strip_comments_and_strings(source_text: str, ext: str) -> str:
  """Replaces comments and string/char literals with spaces while preserving newlines.

  Handles Rust raw strings (``r"..."``, ``r#"..."#``, ``br#"..."#``), Rust nested
  block comments and lifetimes, Go backtick raw strings, Zig ``\\\\`` multiline
  strings, and C++14 numeric digit separators (``1'000``).

  Args:
    source_text: Raw UTF-8 source text.
    ext: Lowercase file extension (for example ``.zig``, ``.c``, ``.rs``, ``.go``).

  Returns:
    Line-aligned string with comments and string literals blanked to spaces.
  """
  out: List[str] = []
  n = len(source_text)
  i = 0
  at_line_start = True

  while i < n:
    ch = source_text[i]
    nxt = source_text[i + 1] if i + 1 < n else ""

    if ch == "\n":
      out.append("\n")
      i += 1
      at_line_start = True
      continue

    if at_line_start and ch in (" ", "\t", "\r"):
      out.append(ch)
      i += 1
      continue

    # Zig multiline string literal: \\ ... until newline
    if ext == ".zig" and at_line_start and ch == "\\" and nxt == "\\":
      while i < n and source_text[i] != "\n":
        out.append(" ")
        i += 1
      continue

    at_line_start = False

    # Line comment: // ...
    if ch == "/" and nxt == "/":
      while i < n and source_text[i] != "\n":
        out.append(" ")
        i += 1
      continue

    # Block comment: /* ... */ (supports nesting in Rust)
    if ch == "/" and nxt == "*":
      out.append(" ")
      out.append(" ")
      i += 2
      depth = 1
      while i < n and depth > 0:
        c = source_text[i]
        c_next = source_text[i + 1] if i + 1 < n else ""
        if ext == ".rs" and c == "/" and c_next == "*":
          out.append(" ")
          out.append(" ")
          i += 2
          depth += 1
          continue
        if c == "*" and c_next == "/":
          out.append(" ")
          out.append(" ")
          i += 2
          depth -= 1
          continue
        out.append("\n" if c == "\n" else " ")
        i += 1
      continue

    # Rust raw strings: r"...", r#"..."#, br#"..."#, cr#"..."#
    if ext == ".rs" and ch in ("r", "b", "c"):
      raw_match = _match_rust_raw_string(source_text, i)
      if raw_match is not None:
        hash_count, quote_idx = raw_match
        out.extend(" " * (quote_idx - i + 1))
        i = quote_idx + 1
        closing = '"' + ("#" * hash_count)
        while i < n:
          if source_text.startswith(closing, i):
            out.extend(" " * len(closing))
            i += len(closing)
            break
          out.append("\n" if source_text[i] == "\n" else " ")
          i += 1
        continue

    # Go raw backtick string
    if ext == ".go" and ch == "`":
      out.append(" ")
      i += 1
      while i < n and source_text[i] != "`":
        out.append("\n" if source_text[i] == "\n" else " ")
        i += 1
      if i < n:
        out.append(" ")
        i += 1
      continue

    # Double-quoted string literal
    if ch == '"':
      out.append(" ")
      i += 1
      while i < n:
        c = source_text[i]
        if c == "\\" and i + 1 < n:
          out.append(" ")
          out.append("\n" if source_text[i + 1] == "\n" else " ")
          i += 2
          continue
        if c == '"':
          out.append(" ")
          i += 1
          break
        out.append("\n" if c == "\n" else " ")
        i += 1
      continue

    # Single-quoted char literal (preserve Rust lifetimes and C++14 digit separators)
    if ch == "'":
      if ext == ".rs":
        char_match = re.match(
            r"'(?:\\(?:u\{[0-9A-Fa-f_]+\}|x[0-9A-Fa-f]{2}|.)|[^'\\\n])'",
            source_text[i:],
        )
        if char_match:
          span_len = len(char_match.group(0))
          out.extend(" " * span_len)
          i += span_len
          continue
        out.append(ch)
        i += 1
        continue

      # C++14 numeric digit separator: e.g. 1'000'000, 0xFF'FF, 0b1010'0101 (excludes u8'0')
      if ext in _CPP_EXTENSIONS and _is_cpp_digit_separator(source_text, i):
        out.append(" ")
        i += 1
        continue

      out.append(" ")
      i += 1
      while i < n:
        c = source_text[i]
        if c == "\\" and i + 1 < n:
          out.append(" ")
          out.append("\n" if source_text[i + 1] == "\n" else " ")
          i += 2
          continue
        if c == "'":
          out.append(" ")
          i += 1
          break
        if c == "\n":
          out.append("\n")
          i += 1
          at_line_start = True
          break
        out.append(" ")
        i += 1
      continue

    out.append(ch)
    i += 1

  return "".join(out)


def _line_number_at(text: str, offset: int) -> int:
  """Returns the 1-indexed line number for character ``offset`` in ``text``."""
  return text.count("\n", 0, offset) + 1


def _find_matching_delim(
    text: str, open_idx: int, open_ch: str, close_ch: str
) -> Optional[int]:
  """Finds the matching ``close_ch`` for ``open_ch`` at ``open_idx``."""
  depth = 0
  for idx in range(open_idx, len(text)):
    ch = text[idx]
    if ch == open_ch:
      depth += 1
    elif ch == close_ch:
      depth -= 1
      if depth == 0:
        return idx
  return None


def _find_matching_brace(text: str, open_idx: int) -> Optional[int]:
  """Finds the matching ``}`` index for ``{`` at ``open_idx`` in stripped text."""
  return _find_matching_delim(text, open_idx, "{", "}")


def _skip_generic_params_and_find_paren(
    text: str, after_name_idx: int, open_gen: str, close_gen: str
) -> Optional[int]:
  """Skips optional balanced generic parameters and returns the ``(`` index."""
  idx = after_name_idx
  n = len(text)
  while idx < n and text[idx].isspace():
    idx += 1
  if idx < n and text[idx] == open_gen:
    close_idx = _find_matching_delim(text, idx, open_gen, close_gen)
    if close_idx is None:
      return None
    idx = close_idx + 1
    while idx < n and text[idx].isspace():
      idx += 1
  if idx < n and text[idx] == "(":
    return idx
  return None


def _find_function_open_brace(
    text: str, open_paren_idx: int, ext: str
) -> Optional[int]:
  """Locates the function body ``{`` while skipping braced return-type expressions."""
  close_paren = _find_matching_delim(text, open_paren_idx, "(", ")")
  if close_paren is None:
    return None

  idx = close_paren + 1
  n = len(text)
  while idx < n:
    ch = text[idx]
    if ch == ";":
      return None
    if ch == "{":
      lookback = text[close_paren + 1 : idx]
      is_type_brace = (
          (ext == ".zig" and bool(_ZIG_RETURN_BRACE_KW_RE.search(lookback)))
          or (ext == ".go" and bool(_GO_RETURN_BRACE_KW_RE.search(lookback)))
      )
      if is_type_brace:
        close_type = _find_matching_brace(text, idx)
        if close_type is None:
          return None
        idx = close_type + 1
        continue
      return idx
    idx += 1
  return None


def _extract_keyword_functions(
    cleaned_text: str,
    pattern: re.Pattern,
    ext: str,
    *,
    generic_delims: Optional[Tuple[str, str]] = None,
) -> List[FunctionMetric]:
  """Extracts function metrics using a keyword-anchored regex (Zig, Rust, Go)."""
  results: List[FunctionMetric] = []
  for match in pattern.finditer(cleaned_text):
    fn_name = match.group(1)
    if generic_delims is not None:
      open_paren = _skip_generic_params_and_find_paren(
          cleaned_text, match.end(), generic_delims[0], generic_delims[1]
      )
    else:
      idx = match.end()
      while idx < len(cleaned_text) and cleaned_text[idx].isspace():
        idx += 1
      open_paren = idx if idx < len(cleaned_text) and cleaned_text[idx] == "(" else None
    if open_paren is None:
      continue
    open_brace = _find_function_open_brace(cleaned_text, open_paren, ext)
    if open_brace is None:
      continue
    close_brace = _find_matching_brace(cleaned_text, open_brace)
    if close_brace is None:
      continue
    start_line = _line_number_at(cleaned_text, match.start())
    end_line = _line_number_at(cleaned_text, close_brace)
    body_text = cleaned_text[open_brace + 1 : close_brace]
    non_empty_body = sum(1 for ln in body_text.splitlines() if ln.strip())
    assertions = len(_ASSERTION_RE.findall(body_text))
    results.append(
        FunctionMetric(
            name=fn_name,
            start_line=start_line,
            end_line=end_line,
            line_span=end_line - start_line + 1,
            non_empty_body_lines=non_empty_body,
            assertion_count=assertions,
            body_text=body_text,
        )
    )
  return results


def _extract_c_cpp_functions(cleaned_text: str) -> List[FunctionMetric]:
  """Extracts top-level, namespace, extern, and class/struct C/C++ functions."""
  results: List[FunctionMetric] = []
  n = len(cleaned_text)

  def _scan_scope(start_idx: int, end_idx: int) -> None:
    i = start_idx
    stmt_start = start_idx
    while i < end_idx:
      ch = cleaned_text[i]
      if ch == ";":
        stmt_start = i + 1
        i += 1
        continue
      if ch == "{":
        close_brace = _find_matching_brace(cleaned_text, i)
        if close_brace is None or close_brace >= end_idx:
          break
        header = cleaned_text[max(stmt_start, i - 320) : i]
        # Strip C++ access specifiers (public:, private:, protected:) from header start
        header_trimmed = re.sub(
            r"^\s*(?:public|private|protected)\s*:\s*", "", header
        )
        fn_match = _C_CPP_FN_DECL_RE.search(header_trimmed)
        if fn_match and fn_match.group(1) not in _NON_FUNCTION_KEYWORDS:
          fn_name = fn_match.group(1)
          decl_line_base = max(stmt_start, i - 320)
          decl_offset = decl_line_base + (len(header) - len(header_trimmed)) + fn_match.start(1)
          start_line = _line_number_at(cleaned_text, decl_offset)
          end_line = _line_number_at(cleaned_text, close_brace)
          body_text = cleaned_text[i + 1 : close_brace]
          non_empty_body = sum(
              1 for ln in body_text.splitlines() if ln.strip()
          )
          assertions = len(_ASSERTION_RE.findall(body_text))
          results.append(
              FunctionMetric(
                  name=fn_name,
                  start_line=start_line,
                  end_line=end_line,
                  line_span=end_line - start_line + 1,
                  non_empty_body_lines=non_empty_body,
                  assertion_count=assertions,
                  body_text=body_text,
              )
          )
          i = close_brace + 1
          stmt_start = i
          continue

        if _C_CPP_CONTAINER_RE.search(header_trimmed):
          _scan_scope(i + 1, close_brace)

        i = close_brace + 1
        stmt_start = i
        continue
      i += 1

  _scan_scope(0, n)
  return results


def analyze_functions(cleaned_text: str, ext: str) -> List[FunctionMetric]:
  """Parses comment/string-stripped source text into ``FunctionMetric`` entries.

  Args:
    cleaned_text: Source text produced by ``strip_comments_and_strings``.
    ext: Lowercase file extension.

  Returns:
    Ordered list of ``FunctionMetric`` objects.
  """
  if ext == ".zig":
    return _extract_keyword_functions(cleaned_text, _ZIG_RUST_FN_NAME_RE, ext)
  if ext == ".rs":
    return _extract_keyword_functions(
        cleaned_text, _ZIG_RUST_FN_NAME_RE, ext, generic_delims=("<", ">")
    )
  if ext == ".go":
    return _extract_keyword_functions(
        cleaned_text, _GO_FUNC_NAME_RE, ext, generic_delims=("[", "]")
    )
  return _extract_c_cpp_functions(cleaned_text)


def _find_zig_negated_compound_lines(cleaned_text: str) -> List[int]:
  """Finds 1-indexed line numbers of Zig ``if (!(... and/or ...))`` conditions using balanced parens."""
  lines: List[int] = []
  for match in _ZIG_IF_RE.finditer(cleaned_text):
    open_paren = match.end() - 1
    close_paren = _find_matching_delim(cleaned_text, open_paren, "(", ")")
    if close_paren is None:
      continue
    cond = cleaned_text[open_paren + 1 : close_paren].strip()
    if not cond.startswith("!"):
      continue
    after_bang = cond[1:].lstrip()
    if not after_bang.startswith("("):
      continue
    inner_close = _find_matching_delim(after_bang, 0, "(", ")")
    if inner_close is None:
      continue
    inner_expr = after_bang[1:inner_close]
    if _ZIG_COMPOUND_OP_RE.search(inner_expr):
      lines.append(_line_number_at(cleaned_text, match.start()))
  return lines


def check_zig_structural_rules(
    cleaned_text: str, functions: Sequence[FunctionMetric], rel_path: str
) -> List[MetricViolation]:
  """Runs Zig-specific lexical safety checks supplementing non-AST Zig coverage.

  Args:
    cleaned_text: Comment- and string-stripped Zig source text.
    functions: Parsed ``FunctionMetric`` list for the Zig file.
    rel_path: Repository-relative POSIX path for diagnostics.

  Returns:
    List of ``MetricViolation`` entries for Zig unbounded loops, direct
    self-recursion (including ``self.<fn>(...)``), and negated compound conditions.
  """
  violations: List[MetricViolation] = []

  for m in _ZIG_UNBOUNDED_WHILE_RE.finditer(cleaned_text):
    line = _line_number_at(cleaned_text, m.start())
    violations.append(
        MetricViolation(
            rel_path=rel_path,
            line=line,
            rule_id="tigerstyle-zig-unbounded-loop",
            message=(
                "Unbounded `while (true)` loop detected. Put an explicit "
                "constant upper bound on every loop."
            ),
        )
    )

  for line in _find_zig_negated_compound_lines(cleaned_text):
    violations.append(
        MetricViolation(
            rel_path=rel_path,
            line=line,
            rule_id="tigerstyle-zig-compound-negated-condition",
            message=(
                "Negated compound boolean condition detected. Split into "
                "explicit nested if/else branches."
            ),
        )
    )

  for fn in functions:
    call_re = re.compile(
        rf"(?:\bself\.|(?<![.\w])){re.escape(fn.name)}\s*\("
    )
    if call_re.search(fn.body_text):
      violations.append(
          MetricViolation(
              rel_path=rel_path,
              line=fn.start_line,
              rule_id="tigerstyle-zig-direct-recursion",
              message=(
                  f"Direct recursion detected in Zig function '{fn.name}'. "
                  "Replace recursion with a bounded iterative loop."
              ),
          )
      )

  return violations


def evaluate_source(
    source_text: str,
    rel_path: str,
    config: Optional[MetricsConfig] = None,
) -> List[MetricViolation]:
  """Evaluates one source file string against TigerStyle structural metrics.

  Args:
    source_text: UTF-8 source text.
    rel_path: Repository-relative POSIX path.
    config: Optional ``MetricsConfig`` override (defaults to TigerStyle values).

  Returns:
    Ordered list of ``MetricViolation`` entries (empty when compliant).
  """
  cfg = config or MetricsConfig()
  ext = Path(rel_path).suffix.lower()
  if ext not in SUPPORTED_EXTENSIONS:
    return []

  cleaned = strip_comments_and_strings(source_text, ext)
  functions = analyze_functions(cleaned, ext)
  violations: List[MetricViolation] = []

  for fn in functions:
    if fn.line_span > cfg.max_function_lines:
      violations.append(
          MetricViolation(
              rel_path=rel_path,
              line=fn.start_line,
              rule_id="tigerstyle-function-length",
              message=(
                  f"Function '{fn.name}' spans {fn.line_span} lines "
                  f"(limit is {cfg.max_function_lines})."
              ),
          )
      )
    if (
        cfg.min_assertions_per_function > 0
        and fn.non_empty_body_lines >= cfg.assertion_check_min_lines
        and fn.assertion_count < cfg.min_assertions_per_function
    ):
      violations.append(
          MetricViolation(
              rel_path=rel_path,
              line=fn.start_line,
              rule_id="tigerstyle-assertion-density",
              message=(
                  f"Non-trivial function '{fn.name}' ({fn.non_empty_body_lines} body lines) "
                  f"has {fn.assertion_count} assertion(s); TigerStyle requires at least "
                  f"{cfg.min_assertions_per_function}."
              ),
          )
      )

  if ext == ".zig":
    violations.extend(check_zig_structural_rules(cleaned, functions, rel_path))

  return violations


def _resolve_contained_file(repo_root: Path, rel_path: str) -> Optional[Path]:
  """Resolves ``rel_path`` strictly inside ``repo_root`` when it is a regular file."""
  candidate, err = _resolve_contained_path(repo_root, rel_path, "source file")
  if err or candidate is None or not candidate.is_file():
    return None
  return candidate


def evaluate_workspace(
    repo_root: Path,
    matched_files: Sequence[str],
    env: Mapping[str, str],
) -> Tuple[int, List[str]]:
  """Evaluates all matched repository files against TigerStyle structural rules.

  Args:
    repo_root: Repository root directory.
    matched_files: Sequence of repository-relative file paths from the gate env.
    env: Environment variable mapping.

  Returns:
    Tuple of ``(exit_code, formatted_error_lines)``.
  """
  cfg, cfg_errors = load_metrics_config(repo_root, env)
  if cfg_errors:
    return 1, cfg_errors

  failures: List[str] = []
  for rel_path in matched_files:
    cleaned_rel = rel_path.strip().replace("\\", "/")
    if not cleaned_rel:
      continue
    if Path(cleaned_rel).suffix.lower() not in SUPPORTED_EXTENSIONS:
      continue
    candidate = _resolve_contained_file(repo_root, cleaned_rel)
    if candidate is None:
      continue
    text = candidate.read_text(encoding="utf-8", errors="replace")
    for violation in evaluate_source(text, cleaned_rel, config=cfg):
      failures.append(violation.format())

  return (1 if failures else 0), failures


def main() -> int:
  """Executes the TigerStyle structural metrics gate from Makeflow gate env vars.

  Returns:
    ``0`` when all matched files comply, else ``1``.
  """
  repo_root = Path(os.environ.get("MAKEFLOW_REPO_ROOT") or os.getcwd()).resolve()
  raw_files = os.environ.get("MAKEFLOW_PACK_MATCHED_FILES", "")
  matched = [line.strip() for line in raw_files.splitlines() if line.strip()]
  rc, errors = evaluate_workspace(repo_root, matched, os.environ)
  for item in errors:
    sys.stderr.write(f"GATE VIOLATION: {item}\n")
  return rc


if __name__ == "__main__":
  sys.exit(main())

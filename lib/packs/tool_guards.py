"""Declarative data-only Scar Pack toolGuards schema, safety validation, and evaluation (GH-885).

Implements immutable ``PackToolGuardSpec`` value objects, pure-Python
recursive-descent regex safety validation (ReDoS prevention under
``SCAR-CRAFT-0011`` and ``SCAR-ARCH-0024``), scar linkage verification, and
data-only runtime matching for ``PreToolUse``.
"""

from dataclasses import dataclass
import io
import json
import re
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from lib.reflex import emit_reflex

VALID_TOOL_GUARD_TARGETS: Tuple[str, ...] = (
    "run_command",
    "call_mcp_tool",
)

VALID_TOOL_GUARD_ACTIONS: Tuple[str, ...] = (
    "ask",
    "deny",
)

MAX_PACK_TOOL_GUARDS = 50
MAX_TOOL_GUARD_PATTERN_LEN = 512
MAX_TOOL_GUARD_QUANTIFIER_BOUND = 100
MAX_TOOL_GUARD_NESTING_DEPTH = 16
TOOL_GUARD_ENFORCED_BY_PREFIX = "tool-guard:"

_RULE_ID_RE = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,63}\Z")
_SCAR_ID_RE = re.compile(r"\ASCAR-[A-Z0-9][A-Z0-9-]{1,127}\Z")
_QUANT_BRACE_RE = re.compile(r"\{(\d*)(?:,(\d*))?\}")

_RUN_COMMAND_ONLY_FIELDS: Tuple[str, ...] = ("commandPattern", "excludePattern")
_MCP_ONLY_FIELDS: Tuple[str, ...] = ("serverPattern", "toolPattern", "argPattern")

_DIGIT_CHARS: FrozenSet[str] = frozenset("0123456789")
_WORD_CHARS: FrozenSet[str] = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"
)
_SPACE_CHARS: FrozenSet[str] = frozenset(" \t\r\n\f\v")


@dataclass(frozen=True)
class PackToolGuardSpec:
  """Immutable declaration of one data-only runtime PreToolUse toolGuard rule.

  Attributes:
    id: Unique lowercase slug identifying this rule inside the pack.
    target: Guard target type (``"run_command"`` or ``"call_mcp_tool"``).
    scar_id: Canonical synthetic scar ID linked to this rule.
    action: Enforcement action (strictly ``"ask"`` or ``"deny"``).
    message: Single-line description of the blocked or guarded action.
    reflex: Single-line actionable recovery directive emitted in Vector 4 Reflex.
    command_pattern: Regex matched against shell command text for ``run_command``.
    exclude_pattern: Optional regex exempting safe shell commands for ``run_command``.
    server_pattern: Regex matched against MCP server name for ``call_mcp_tool``.
    tool_pattern: Regex matched against MCP tool name for ``call_mcp_tool``.
    arg_pattern: Optional regex matched against canonical JSON MCP arguments.
  """

  id: str
  target: str
  scar_id: str
  action: str
  message: str
  reflex: str
  command_pattern: Optional[str] = None
  exclude_pattern: Optional[str] = None
  server_pattern: Optional[str] = None
  tool_pattern: Optional[str] = None
  arg_pattern: Optional[str] = None

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this toolGuard declaration to canonical ``pack.json`` format.

    Returns:
      Dictionary matching canonical ``pack.json`` ``toolGuards`` field names.
    """
    payload: Dict[str, Any] = {
        "id": self.id,
        "target": self.target,
        "scarId": self.scar_id,
        "action": self.action,
        "message": self.message,
        "reflex": self.reflex,
    }
    if self.command_pattern is not None:
      payload["commandPattern"] = self.command_pattern
    if self.exclude_pattern is not None:
      payload["excludePattern"] = self.exclude_pattern
    if self.server_pattern is not None:
      payload["serverPattern"] = self.server_pattern
    if self.tool_pattern is not None:
      payload["toolPattern"] = self.tool_pattern
    if self.arg_pattern is not None:
      payload["argPattern"] = self.arg_pattern
    return payload


@dataclass(frozen=True)
class _AtomNode:
  """Parsed atomic regex token with conservative character-class metadata."""

  literal: Optional[str] = None
  chars: Optional[FrozenSet[str]] = None
  negated: bool = False
  is_wildcard: bool = False
  zero_width: bool = False


@dataclass(frozen=True)
class _QuantNode:
  """Parsed quantified regex subexpression."""

  child: object
  min_count: int
  max_count: Optional[int]


@dataclass(frozen=True)
class _SeqNode:
  """Parsed concatenation of regex nodes."""

  items: Tuple[object, ...]


@dataclass(frozen=True)
class _AltNode:
  """Parsed alternation of regex branches."""

  branches: Tuple[_SeqNode, ...]


@dataclass(frozen=True)
class _GroupNode:
  """Parsed parenthesized regex group."""

  body: _AltNode
  ignorecase: Optional[bool] = None


class _NestingDepthExceeded(Exception):
  """Internal control-flow signal aborting recursion past nesting limit."""


class _RegexSafetyParser:
  """Pure-Python recursive-descent regex AST parser for static ReDoS auditing."""

  def __init__(self, pattern: str, field_name: str) -> None:
    """Initializes parser state for one candidate regex pattern."""
    self._pattern = pattern
    self._length = len(pattern)
    self._pos = 0
    self._field_name = field_name
    self.errors: List[str] = []
    self.global_ignorecase: bool = False

  def parse(self) -> _AltNode:
    """Parses the full regex pattern into a structured AST."""
    try:
      return self._parse_alternation(depth=0)
    except _NestingDepthExceeded:
      return _AltNode(())

  def _parse_alternation(self, depth: int) -> _AltNode:
    """Parses pipe-separated branches at the given group nesting depth."""
    branches: List[_SeqNode] = [self._parse_sequence(depth)]
    while self._pos < self._length and self._pattern[self._pos] == "|":
      self._pos += 1
      branches.append(self._parse_sequence(depth))
    return _AltNode(tuple(branches))

  def _parse_sequence(self, depth: int) -> _SeqNode:
    """Parses sequential quantified atoms until ``|``, ``)``, or end-of-pattern."""
    items: List[object] = []
    while self._pos < self._length:
      ch = self._pattern[self._pos]
      if ch in ("|", ")"):
        break
      node = self._parse_atom(depth)
      node = self._parse_quantifiers(node)
      items.append(node)
    return _SeqNode(tuple(items))

  def _parse_atom(self, depth: int) -> object:
    """Parses a single atom, escape, character class, or parenthesized group."""
    ch = self._pattern[self._pos]
    if ch == "\\":
      return self._parse_escape()
    if ch == "[":
      return self._parse_char_class()
    if ch == "(":
      return self._parse_group(depth + 1)
    if ch == ".":
      self._pos += 1
      return _AtomNode(is_wildcard=True)
    if ch in ("^", "$"):
      self._pos += 1
      return _AtomNode(zero_width=True)
    self._pos += 1
    return _AtomNode(literal=ch, chars=frozenset((ch,)))

  def _parse_escape(self) -> _AtomNode:
    """Parses a backslash escape sequence and flags numeric backreferences."""
    self._pos += 1
    if self._pos >= self._length:
      return _AtomNode(is_wildcard=True)
    esc = self._pattern[self._pos]
    self._pos += 1
    if esc in "123456789":
      # Consume any trailing digits of a numeric backreference.
      while self._pos < self._length and self._pattern[self._pos].isdigit():
        self._pos += 1
      self.errors.append(
          f"Field '{self._field_name}' contains a forbidden backreference '\\{esc}'."
      )
      return _AtomNode(is_wildcard=True)
    if esc == "d":
      return _AtomNode(chars=_DIGIT_CHARS)
    if esc == "D":
      return _AtomNode(chars=_DIGIT_CHARS, negated=True)
    if esc == "w":
      return _AtomNode(chars=_WORD_CHARS)
    if esc == "W":
      return _AtomNode(chars=_WORD_CHARS, negated=True)
    if esc == "s":
      return _AtomNode(chars=_SPACE_CHARS)
    if esc == "S":
      return _AtomNode(chars=_SPACE_CHARS, negated=True)
    if esc in ("b", "B", "A", "Z"):
      return _AtomNode(zero_width=True)
    if esc == "x" and self._pos + 2 <= self._length:
      hex_val = self._pattern[self._pos : self._pos + 2]
      self._pos += 2
      try:
        char = chr(int(hex_val, 16))
        return _AtomNode(literal=char, chars=frozenset((char,)))
      except ValueError:
        return _AtomNode(is_wildcard=True)
    if esc == "u" and self._pos + 4 <= self._length:
      hex_val = self._pattern[self._pos : self._pos + 4]
      self._pos += 4
      try:
        char = chr(int(hex_val, 16))
        return _AtomNode(literal=char, chars=frozenset((char,)))
      except ValueError:
        return _AtomNode(is_wildcard=True)
    if esc == "t":
      return _AtomNode(literal="\t", chars=frozenset(("\t",)))
    if esc == "n":
      return _AtomNode(literal="\n", chars=frozenset(("\n",)))
    if esc == "r":
      return _AtomNode(literal="\r", chars=frozenset(("\r",)))
    return _AtomNode(literal=esc, chars=frozenset((esc,)))

  def _parse_char_class(self) -> _AtomNode:
    """Parses a bracketed character class ``[...]`` with conservative charset tracking."""
    self._pos += 1  # consume '['
    negated = False
    if self._pos < self._length and self._pattern[self._pos] == "^":
      negated = True
      self._pos += 1

    chars = set()
    broad = False
    first = True
    while self._pos < self._length:
      ch = self._pattern[self._pos]
      if ch == "]" and not first:
        self._pos += 1
        break
      first = False
      if ch == "\\":
        self._pos += 1
        if self._pos >= self._length:
          break
        esc = self._pattern[self._pos]
        self._pos += 1
        if esc == "d":
          chars.update(_DIGIT_CHARS)
        elif esc == "w":
          chars.update(_WORD_CHARS)
        elif esc == "s":
          chars.update(_SPACE_CHARS)
        elif esc in ("D", "W", "S"):
          broad = True
        else:
          chars.add(esc)
        continue
      if (
          self._pos + 2 < self._length
          and self._pattern[self._pos + 1] == "-"
          and self._pattern[self._pos + 2] != "]"
      ):
        start_ord = ord(ch)
        end_ord = ord(self._pattern[self._pos + 2])
        self._pos += 3
        if 0 <= end_ord - start_ord <= 128:
          for code in range(start_ord, end_ord + 1):
            chars.add(chr(code))
        else:
          broad = True
        continue
      chars.add(ch)
      self._pos += 1

    if broad:
      return _AtomNode(is_wildcard=True)
    return _AtomNode(chars=frozenset(chars), negated=negated)

  def _parse_group(self, depth: int) -> object:
    """Parses a parenthesized group, extension, or named backreference."""
    self._pos += 1  # consume '('
    if depth > MAX_TOOL_GUARD_NESTING_DEPTH:
      self.errors.append(
          f"Field '{self._field_name}' exceeds maximum group nesting depth"
          f" ({MAX_TOOL_GUARD_NESTING_DEPTH})."
      )
      raise _NestingDepthExceeded()

    group_ignorecase: Optional[bool] = None
    if self._pos < self._length and self._pattern[self._pos] == "?":
      self._pos += 1
      if self._pos < self._length:
        ext = self._pattern[self._pos]
        if ext == "#":
          # Inline comment (?#...)
          end_idx = self._pattern.find(")", self._pos + 1)
          self._pos = (end_idx + 1) if end_idx != -1 else self._length
          return _AtomNode(zero_width=True)
        if ext == "P":
          self._pos += 1
          if self._pos < self._length and self._pattern[self._pos] == "=":
            end_idx = self._pattern.find(")", self._pos + 1)
            ref_name = (
                self._pattern[self._pos + 1 : end_idx]
                if end_idx != -1
                else self._pattern[self._pos + 1 :]
            )
            self._pos = (end_idx + 1) if end_idx != -1 else self._length
            self.errors.append(
                f"Field '{self._field_name}' contains a forbidden named"
                f" backreference '(?P={ref_name})'."
            )
            return _AtomNode(is_wildcard=True)
          if self._pos < self._length and self._pattern[self._pos] == "<":
            end_name = self._pattern.find(">", self._pos + 1)
            if end_name != -1:
              self._pos = end_name + 1
        elif ext == ":":
          self._pos += 1
        elif ext in ("=", "!", ">"):
          self._pos += 1
        elif ext == "<":
          self._pos += 1
          if self._pos < self._length and self._pattern[self._pos] in ("=", "!"):
            self._pos += 1
        else:
          # Inline flags such as (?i) or (?i-m:...)
          flag_start = self._pos
          while self._pos < self._length and self._pattern[self._pos] in "aiLmsux-":
            self._pos += 1
          flag_spec = self._pattern[flag_start : self._pos]
          add_flags, _, rem_flags = flag_spec.partition("-")
          if "x" in add_flags:
            self.errors.append(
                f"Field '{self._field_name}' contains forbidden inline verbose"
                " flag '(?x)'."
            )
          if self._pos < self._length and self._pattern[self._pos] == ")":
            if "i" in add_flags:
              self.global_ignorecase = True
            self._pos += 1
            return _AtomNode(zero_width=True)
          if "i" in add_flags:
            group_ignorecase = True
          elif "i" in rem_flags:
            group_ignorecase = False
          if self._pos < self._length and self._pattern[self._pos] == ":":
            self._pos += 1

    body = self._parse_alternation(depth)
    if self._pos < self._length and self._pattern[self._pos] == ")":
      self._pos += 1
    return _GroupNode(body=body, ignorecase=group_ignorecase)

  def _parse_quantifiers(self, node: object) -> object:
    """Parses optional trailing quantifiers (``*``, ``+``, ``?``, ``{m,n}``)."""
    while self._pos < self._length:
      ch = self._pattern[self._pos]
      min_c: Optional[int] = None
      max_c: Optional[int] = None
      if ch == "*":
        min_c, max_c = 0, None
        self._pos += 1
      elif ch == "+":
        min_c, max_c = 1, None
        self._pos += 1
      elif ch == "?":
        min_c, max_c = 0, 1
        self._pos += 1
      elif ch == "{":
        match = _QUANT_BRACE_RE.match(self._pattern, self._pos)
        if not match or (not match.group(1) and not match.group(2)):
          break
        raw_min = match.group(1)
        raw_max = match.group(2)
        min_c = int(raw_min) if raw_min else 0
        if "," not in match.group(0):
          max_c = min_c
        elif raw_max:
          max_c = int(raw_max)
        else:
          max_c = None
        self._pos = match.end()
        if min_c > MAX_TOOL_GUARD_QUANTIFIER_BOUND or (
            max_c is not None and max_c > MAX_TOOL_GUARD_QUANTIFIER_BOUND
        ):
          self.errors.append(
              f"Field '{self._field_name}' quantifier '{match.group(0)}' exceeds"
              f" maximum bound ({MAX_TOOL_GUARD_QUANTIFIER_BOUND})."
          )
      else:
        break

      # Optional lazy '?' or possessive '+' modifier.
      if self._pos < self._length and self._pattern[self._pos] in ("?", "+"):
        self._pos += 1
      node = _QuantNode(child=node, min_count=min_c, max_count=max_c)
    return node


def _is_repeating_quant(node: _QuantNode) -> bool:
  """Returns True when a quantifier permits two or more repetitions."""
  return node.max_count is None or node.max_count > 1


def _can_match_empty(node: object) -> bool:
  """Conservatively determines whether an AST node can match the empty string."""
  if isinstance(node, _AtomNode):
    return node.zero_width
  if isinstance(node, _QuantNode):
    return node.min_count == 0 or _can_match_empty(node.child)
  if isinstance(node, _GroupNode):
    return _can_match_empty(node.body)
  if isinstance(node, _AltNode):
    return any(_can_match_empty(b) for b in node.branches)
  if isinstance(node, _SeqNode):
    return all(_can_match_empty(item) for item in node.items)
  return False


def _merge_signatures(
    sigs: Sequence[Tuple[Optional[FrozenSet[str]], bool, bool]],
) -> Tuple[Optional[FrozenSet[str]], bool, bool]:
  """Unions multiple leading character-class signatures conservatively."""
  if not sigs:
    return (frozenset(), False, False)
  if len(sigs) == 1:
    return sigs[0]
  combined = set()
  for chars, negated, wildcard in sigs:
    if wildcard or negated or chars is None:
      return (None, False, True)
    combined.update(chars)
  return (frozenset(combined), False, False)


def _leading_atom_signature(
    node: object, *, ignorecase: bool = False
) -> Tuple[Optional[FrozenSet[str]], bool, bool]:
  """Returns conservative ``(chars, negated, is_wildcard)`` for a node's first char."""
  if isinstance(node, _AtomNode):
    chars = node.chars
    if ignorecase and chars is not None:
      chars = frozenset(
          variant for ch in chars for variant in (ch.lower(), ch.upper())
      )
    return (chars, node.negated, node.is_wildcard)
  if isinstance(node, _QuantNode):
    return _leading_atom_signature(node.child, ignorecase=ignorecase)
  if isinstance(node, _GroupNode):
    eff_ic = node.ignorecase if node.ignorecase is not None else ignorecase
    return _leading_atom_signature(node.body, ignorecase=eff_ic)
  if isinstance(node, _SeqNode):
    prefix_sigs: List[Tuple[Optional[FrozenSet[str]], bool, bool]] = []
    for item in node.items:
      if isinstance(item, _AtomNode) and item.zero_width:
        continue
      prefix_sigs.append(_leading_atom_signature(item, ignorecase=ignorecase))
      if not _can_match_empty(item):
        break
    return _merge_signatures(prefix_sigs)
  if isinstance(node, _AltNode):
    return _merge_signatures([
        _leading_atom_signature(branch, ignorecase=ignorecase)
        for branch in node.branches
    ])
  return (None, False, True)


def _extract_literal_prefix(
    branch: _SeqNode, *, ignorecase: bool = False
) -> Optional[str]:
  """Extracts a pure leading literal string prefix when a branch starts with literals."""
  chars: List[str] = []
  for item in branch.items:
    if isinstance(item, _AtomNode) and item.zero_width:
      continue
    if isinstance(item, _AtomNode) and item.literal is not None:
      chars.append(item.literal.lower() if ignorecase else item.literal)
    else:
      break
  return "".join(chars) if chars else None


def _signatures_overlap(
    sig_a: Tuple[Optional[FrozenSet[str]], bool, bool],
    sig_b: Tuple[Optional[FrozenSet[str]], bool, bool],
) -> bool:
  """Returns True when two leading character-class signatures can match the same char."""
  chars_a, neg_a, wild_a = sig_a
  chars_b, neg_b, wild_b = sig_b
  if wild_a or wild_b or chars_a is None or chars_b is None:
    return True
  if neg_a and neg_b:
    return True
  if neg_a:
    return bool(chars_b - chars_a)
  if neg_b:
    return bool(chars_a - chars_b)
  return bool(chars_a & chars_b)


def _branches_overlap(
    branch_a: _SeqNode, branch_b: _SeqNode, *, ignorecase: bool = False
) -> bool:
  """Returns True when two alternation branches inside a repetition can overlap."""
  if _can_match_empty(branch_a) or _can_match_empty(branch_b):
    return True
  lit_a = _extract_literal_prefix(branch_a, ignorecase=ignorecase)
  lit_b = _extract_literal_prefix(branch_b, ignorecase=ignorecase)
  if lit_a is not None and lit_b is not None:
    if lit_a.startswith(lit_b) or lit_b.startswith(lit_a):
      return True
    return False
  return _signatures_overlap(
      _leading_atom_signature(branch_a, ignorecase=ignorecase),
      _leading_atom_signature(branch_b, ignorecase=ignorecase),
  )


def _audit_ast(
    node: object,
    *,
    inside_repeat: bool,
    ignorecase: bool,
    field_name: str,
    errors: List[str],
) -> None:
  """Audits a parsed regex AST for ReDoS structures."""
  if isinstance(node, _QuantNode):
    repeating = _is_repeating_quant(node)
    if repeating and inside_repeat:
      errors.append(
          f"Field '{field_name}' contains an unsafe nested quantifier (ReDoS risk)."
      )
    _audit_ast(
        node.child,
        inside_repeat=(inside_repeat or repeating),
        ignorecase=ignorecase,
        field_name=field_name,
        errors=errors,
    )
    return

  if isinstance(node, _GroupNode):
    eff_ic = node.ignorecase if node.ignorecase is not None else ignorecase
    _audit_ast(
        node.body,
        inside_repeat=inside_repeat,
        ignorecase=eff_ic,
        field_name=field_name,
        errors=errors,
    )
    return

  if isinstance(node, _AltNode):
    if inside_repeat and len(node.branches) >= 2:
      has_overlap = False
      for i in range(len(node.branches)):
        for j in range(i + 1, len(node.branches)):
          if _branches_overlap(
              node.branches[i], node.branches[j], ignorecase=ignorecase
          ):
            has_overlap = True
            break
        if has_overlap:
          break
      if has_overlap:
        errors.append(
            f"Field '{field_name}' contains an overlapping alternation under"
            " repetition (ReDoS risk)."
        )
    for branch in node.branches:
      _audit_ast(
          branch,
          inside_repeat=inside_repeat,
          ignorecase=ignorecase,
          field_name=field_name,
          errors=errors,
      )
    return

  if isinstance(node, _SeqNode):
    for idx, item in enumerate(node.items):
      _audit_ast(
          item,
          inside_repeat=inside_repeat,
          ignorecase=ignorecase,
          field_name=field_name,
          errors=errors,
      )
      if idx + 1 < len(node.items):
        nxt = node.items[idx + 1]
        if (
            isinstance(item, _QuantNode)
            and isinstance(nxt, _QuantNode)
            and item.max_count is None
            and nxt.max_count is None
            and _signatures_overlap(
                _leading_atom_signature(item.child, ignorecase=ignorecase),
                _leading_atom_signature(nxt.child, ignorecase=ignorecase),
            )
        ):
          errors.append(
              f"Field '{field_name}' contains adjacent unbounded quantifiers"
              " over overlapping tokens (ReDoS risk)."
          )


def validate_tool_guard_regex(pattern: object, field_name: str) -> List[str]:
  """Validates one ``toolGuards`` regex pattern for bounds, syntax, and ReDoS safety.

  Enforces finite length bounds, rejects control characters, checks ``re.compile``
  validity, and runs a pure-Python recursive-descent AST audit rejecting nested
  quantifiers, backreferences, inline verbose ``(?x)`` flags, overlapping
  repeated alternations, adjacent unbounded overlapping quantifiers, excessive
  quantifier bounds, and deep group nesting.

  Args:
    pattern: Candidate regex value from ``pack.json``.
    field_name: Manifest field path used in diagnostic error strings.

  Returns:
    List of diagnostic error strings (empty when safe and valid).
  """
  if not isinstance(pattern, str) or not pattern:
    return [f"Field '{field_name}' must be a non-empty regex string."]
  if "\x00" in pattern or "\n" in pattern or "\r" in pattern:
    return [
        f"Field '{field_name}' must be a single-line regex without control characters."
    ]
  if len(pattern) > MAX_TOOL_GUARD_PATTERN_LEN:
    return [
        f"Field '{field_name}' exceeds maximum regex length"
        f" ({len(pattern)} > {MAX_TOOL_GUARD_PATTERN_LEN})."
    ]
  try:
    re.compile(pattern)
  except re.error as exc:
    return [f"Field '{field_name}' is invalid regex: {exc}"]

  parser = _RegexSafetyParser(pattern, field_name)
  ast = parser.parse()
  errors: List[str] = list(parser.errors)
  _audit_ast(
      ast,
      inside_repeat=False,
      ignorecase=parser.global_ignorecase,
      field_name=field_name,
      errors=errors,
  )
  return list(dict.fromkeys(errors))


def _validate_single_line_text(
    raw_val: object, field_name: str, errors: List[str]
) -> Optional[str]:
  """Validates a required non-empty single-line string field."""
  if not isinstance(raw_val, str) or not raw_val.strip():
    errors.append(f"Field '{field_name}' must be a non-empty string.")
    return None
  if "\x00" in raw_val or "\n" in raw_val or "\r" in raw_val:
    errors.append(
        f"Field '{field_name}' must be a single-line string without control characters."
    )
    return None
  return raw_val.strip()


def validate_tool_guards_list(
    raw_guards: object, errors: List[str]
) -> Tuple[PackToolGuardSpec, ...]:
  """Validates an optional ``toolGuards`` array from ``pack.json``.

  Args:
    raw_guards: Raw ``toolGuards`` value from ``pack.json`` (or ``None``).
    errors: Mutable list receiving diagnostic validation errors.

  Returns:
    Tuple of immutable validated ``PackToolGuardSpec`` entries.
  """
  if raw_guards is None:
    return ()
  if not isinstance(raw_guards, list):
    errors.append("Field 'toolGuards' must be a list of toolGuard objects.")
    return ()
  if len(raw_guards) > MAX_PACK_TOOL_GUARDS:
    errors.append(
        f"Field 'toolGuards' exceeds maximum rule count per pack"
        f" ({len(raw_guards)} > {MAX_PACK_TOOL_GUARDS})."
    )
    return ()

  guards: List[PackToolGuardSpec] = []
  seen_ids = set()

  for idx, entry in enumerate(raw_guards):
    prefix = f"toolGuards[{idx}]"
    if not isinstance(entry, Mapping):
      errors.append(f"Field '{prefix}' must be an object.")
      continue

    entry_errors_before = len(errors)

    raw_id = entry.get("id")
    rule_id = ""
    if not isinstance(raw_id, str) or not _RULE_ID_RE.fullmatch(raw_id):
      errors.append(
          f"Field '{prefix}.id' must match lowercase slug pattern"
          " [a-z0-9][a-z0-9._-]*."
      )
    else:
      rule_id = raw_id
      if rule_id in seen_ids:
        errors.append(
            f"Field '{prefix}.id' contains duplicate toolGuard id '{rule_id}'."
        )
      seen_ids.add(rule_id)

    raw_target = entry.get("target")
    target = ""
    if not isinstance(raw_target, str) or raw_target not in VALID_TOOL_GUARD_TARGETS:
      allowed_targets = ", ".join(VALID_TOOL_GUARD_TARGETS)
      errors.append(f"Field '{prefix}.target' must be one of: {allowed_targets}.")
    else:
      target = raw_target

    raw_scar_id = entry.get("scarId")
    scar_id = ""
    if not isinstance(raw_scar_id, str) or not _SCAR_ID_RE.fullmatch(raw_scar_id):
      errors.append(
          f"Field '{prefix}.scarId' must be a valid canonical scar ID"
          " (for example 'SCAR-PACK-DOCKER-0001')."
      )
    else:
      scar_id = raw_scar_id

    raw_action = entry.get("action")
    action = ""
    if not isinstance(raw_action, str) or raw_action not in VALID_TOOL_GUARD_ACTIONS:
      errors.append(
          f"Field '{prefix}.action' must be 'ask' or 'deny'."
          " Allow or bypass actions are prohibited so packs never weaken core guards."
      )
    else:
      action = raw_action

    message = _validate_single_line_text(
        entry.get("message"), f"{prefix}.message", errors
    ) or ""
    reflex = _validate_single_line_text(
        entry.get("reflex"), f"{prefix}.reflex", errors
    ) or ""

    command_pattern: Optional[str] = None
    exclude_pattern: Optional[str] = None
    server_pattern: Optional[str] = None
    tool_pattern: Optional[str] = None
    arg_pattern: Optional[str] = None

    if target == "run_command":
      for forbidden_key in _MCP_ONLY_FIELDS:
        if entry.get(forbidden_key) is not None:
          errors.append(
              f"Field '{prefix}.{forbidden_key}' is only valid for"
              " target 'call_mcp_tool'."
          )
      raw_cmd_pat = entry.get("commandPattern")
      cmd_errs = validate_tool_guard_regex(raw_cmd_pat, f"{prefix}.commandPattern")
      if cmd_errs:
        errors.extend(cmd_errs)
      else:
        command_pattern = str(raw_cmd_pat)

      if entry.get("excludePattern") is not None:
        raw_excl = entry.get("excludePattern")
        excl_errs = validate_tool_guard_regex(raw_excl, f"{prefix}.excludePattern")
        if excl_errs:
          errors.extend(excl_errs)
        else:
          exclude_pattern = str(raw_excl)

    elif target == "call_mcp_tool":
      for forbidden_key in _RUN_COMMAND_ONLY_FIELDS:
        if entry.get(forbidden_key) is not None:
          errors.append(
              f"Field '{prefix}.{forbidden_key}' is only valid for"
              " target 'run_command'."
          )
      raw_server_pat = entry.get("serverPattern")
      srv_errs = validate_tool_guard_regex(
          raw_server_pat, f"{prefix}.serverPattern"
      )
      if srv_errs:
        errors.extend(srv_errs)
      else:
        server_pattern = str(raw_server_pat)

      raw_tool_pat = entry.get("toolPattern")
      tool_errs = validate_tool_guard_regex(raw_tool_pat, f"{prefix}.toolPattern")
      if tool_errs:
        errors.extend(tool_errs)
      else:
        tool_pattern = str(raw_tool_pat)

      if entry.get("argPattern") is not None:
        raw_arg_pat = entry.get("argPattern")
        arg_errs = validate_tool_guard_regex(raw_arg_pat, f"{prefix}.argPattern")
        if arg_errs:
          errors.extend(arg_errs)
        else:
          arg_pattern = str(raw_arg_pat)

    if len(errors) == entry_errors_before:
      guards.append(
          PackToolGuardSpec(
              id=rule_id,
              target=target,
              scar_id=scar_id,
              action=action,
              message=message,
              reflex=reflex,
              command_pattern=command_pattern,
              exclude_pattern=exclude_pattern,
              server_pattern=server_pattern,
              tool_pattern=tool_pattern,
              arg_pattern=arg_pattern,
          )
      )

  return tuple(guards)


def validate_pack_tool_guard_scar_linkage(
    pack_id: str,
    tool_guards: Sequence[PackToolGuardSpec],
    loaded_scars: Sequence[Mapping[str, Any]],
) -> Tuple[str, List[str]]:
  """Validates bidirectional linkage between ``toolGuards`` and pack scar JSON files.

  Verifies two invariants:
  1. Every ``toolGuard.scar_id`` resolves to an existing scar in ``loaded_scars``.
  2. Every scar declaring ``enforced_by`` with the ``tool-guard:`` prefix uses
     canonical ``tool-guard:<pack-id>:<rule-id>`` syntax pointing to an existing
     rule in ``tool_guards`` whose ``scar_id`` matches that scar.

  Args:
    pack_id: Canonical pack identifier from ``pack.json``.
    tool_guards: Validated ``PackToolGuardSpec`` entries from ``pack.json``.
    loaded_scars: Loaded scar JSON dictionaries from ``<pack_dir>/scars/*.json``.

  Returns:
    Tuple ``(status, errors)`` where ``status`` is ``"ABSENT"``, ``"PASSED"``,
    or ``"FAILED"``.
  """
  errors: List[str] = []
  guards_by_id: Dict[str, PackToolGuardSpec] = {g.id: g for g in tool_guards}
  scars_by_id: Dict[str, Mapping[str, Any]] = {}
  for rec in loaded_scars:
    sid = str(rec.get("id") or "").strip()
    if sid:
      scars_by_id[sid] = rec

  has_tool_guard_enforced_by = False
  for rec in loaded_scars:
    sid = str(rec.get("id") or "").strip()
    raw_enforced = rec.get("enforced_by")
    if not isinstance(raw_enforced, str) or not raw_enforced.strip():
      continue
    enforced = raw_enforced.strip()
    if not enforced.lower().startswith(TOOL_GUARD_ENFORCED_BY_PREFIX):
      continue
    has_tool_guard_enforced_by = True
    if not enforced.startswith(TOOL_GUARD_ENFORCED_BY_PREFIX):
      errors.append(
          f"Scar '{sid}' enforced_by '{enforced}' must use lowercase"
          f" '{TOOL_GUARD_ENFORCED_BY_PREFIX}<pack-id>:<rule-id>' prefix."
      )
      continue
    remainder = enforced[len(TOOL_GUARD_ENFORCED_BY_PREFIX) :]
    parts = remainder.split(":")
    if (
        len(parts) != 2
        or not _RULE_ID_RE.fullmatch(parts[0])
        or not _RULE_ID_RE.fullmatch(parts[1])
    ):
      errors.append(
          f"Scar '{sid}' enforced_by '{enforced}' must match"
          " 'tool-guard:<pack-id>:<rule-id>'."
      )
      continue
    ref_pack_id, ref_rule_id = parts
    if ref_pack_id != pack_id:
      errors.append(
          f"Scar '{sid}' enforced_by '{enforced}' references pack"
          f" '{ref_pack_id}', expected '{pack_id}'."
      )
      continue
    matched_guard = guards_by_id.get(ref_rule_id)
    if matched_guard is None:
      errors.append(
          f"Scar '{sid}' enforced_by '{enforced}' references unknown toolGuard"
          f" rule '{ref_rule_id}' in pack '{pack_id}'."
      )
      continue
    if matched_guard.scar_id != sid:
      errors.append(
          f"Scar '{sid}' enforced_by '{enforced}' points to toolGuard"
          f" '{ref_rule_id}', which links to scarId '{matched_guard.scar_id}'."
      )

  if not tool_guards and not has_tool_guard_enforced_by:
    return "ABSENT", []

  for guard in tool_guards:
    if guard.scar_id not in scars_by_id:
      errors.append(
          f"toolGuard '{guard.id}' references unknown scarId '{guard.scar_id}'"
          f" not found in pack '{pack_id}' scars/*.json."
      )

  return ("FAILED" if errors else "PASSED"), errors


_SHELL_TOOL_NAMES: FrozenSet[str] = frozenset({
    "run_command",
    "Bash",
    "bash",
    "shell",
    "run_terminal_cmd",
})


@dataclass(frozen=True)
class CompiledToolGuard:
  """Immutable pre-compiled runtime representation of one pack ``toolGuard``.

  Attributes:
    pack_id: Canonical ID of the Scar Pack owning this rule.
    spec: Validated immutable ``PackToolGuardSpec``.
    command_re: Compiled regex for ``run_command`` ``commandPattern``.
    exclude_re: Optional compiled regex for ``run_command`` ``excludePattern``.
    server_re: Compiled regex for ``call_mcp_tool`` ``serverPattern``.
    tool_re: Compiled regex for ``call_mcp_tool`` ``toolPattern``.
    arg_re: Optional compiled regex for ``call_mcp_tool`` ``argPattern``.
  """

  pack_id: str
  spec: PackToolGuardSpec
  command_re: Optional[re.Pattern] = None
  exclude_re: Optional[re.Pattern] = None
  server_re: Optional[re.Pattern] = None
  tool_re: Optional[re.Pattern] = None
  arg_re: Optional[re.Pattern] = None


@dataclass(frozen=True)
class ToolGuardMatch:
  """Immutable match record emitted when a declarative pack ``toolGuard`` triggers.

  Attributes:
    pack_id: Canonical ID of the Scar Pack owning the matched rule.
    rule_id: Unique rule ID within the pack.
    scar_id: Canonical synthetic scar ID linked to the rule.
    target: Guard target type (``"run_command"`` or ``"call_mcp_tool"``).
    action: Declared guard action (``"ask"`` or ``"deny"``).
    message: Single-line description of the rejected or guarded action.
    reflex: Actionable recovery directive for the agent.
    matched_summary: Concise summary of the matched command or MCP invocation.
  """

  pack_id: str
  rule_id: str
  scar_id: str
  target: str
  action: str
  message: str
  reflex: str
  matched_summary: str


def compile_pack_tool_guards(
    pack_id: str, specs: Sequence[PackToolGuardSpec]
) -> Tuple[CompiledToolGuard, ...]:
  """Compiles validated ``PackToolGuardSpec`` objects into ``CompiledToolGuard`` records.

  Args:
    pack_id: Canonical ID of the owning Scar Pack.
    specs: Sequence of validated ``PackToolGuardSpec`` declarations.

  Returns:
    Tuple of immutable ``CompiledToolGuard`` instances preserving rule order.
  """
  compiled: List[CompiledToolGuard] = []
  for spec in specs:
    if spec.target == "run_command":
      compiled.append(
          CompiledToolGuard(
              pack_id=pack_id,
              spec=spec,
              command_re=re.compile(spec.command_pattern or ""),
              exclude_re=(
                  re.compile(spec.exclude_pattern)
                  if spec.exclude_pattern is not None
                  else None
              ),
          )
      )
    elif spec.target == "call_mcp_tool":
      compiled.append(
          CompiledToolGuard(
              pack_id=pack_id,
              spec=spec,
              server_re=re.compile(spec.server_pattern or ""),
              tool_re=re.compile(spec.tool_pattern or ""),
              arg_re=(
                  re.compile(spec.arg_pattern)
                  if spec.arg_pattern is not None
                  else None
              ),
          )
      )
  return tuple(compiled)


def _unwrap_hook_value(val: Any) -> Any:
  """Unwraps Antigravity protobuf-style typed JSON value wrappers recursively."""
  if isinstance(val, Mapping):
    if len(val) == 1:
      if "stringValue" in val:
        return val["stringValue"]
      if "boolValue" in val:
        return val["boolValue"]
      if "numberValue" in val:
        return val["numberValue"]
      if "structValue" in val and isinstance(val["structValue"], Mapping):
        fields = val["structValue"].get("fields")
        if isinstance(fields, Mapping):
          return {k: _unwrap_hook_value(v) for k, v in fields.items()}
      if "listValue" in val and isinstance(val["listValue"], Mapping):
        values = val["listValue"].get("values")
        if isinstance(values, list):
          return [_unwrap_hook_value(v) for v in values]
    return {k: _unwrap_hook_value(v) for k, v in val.items()}
  if isinstance(val, list):
    return [_unwrap_hook_value(v) for v in val]
  return val


def _canonicalize_mcp_arguments(raw_arguments: Any) -> str:
  """Serializes MCP tool arguments deterministically for ``argPattern`` matching."""
  unwrapped = _unwrap_hook_value(raw_arguments)
  if unwrapped is None:
    return "{}"
  if isinstance(unwrapped, str):
    stripped = unwrapped.strip()
    if stripped.startswith("{") or stripped.startswith("["):
      try:
        parsed = json.loads(stripped)
        return json.dumps(parsed, sort_keys=True, ensure_ascii=False)
      except (json.JSONDecodeError, ValueError, TypeError):
        return unwrapped
    return unwrapped
  try:
    return json.dumps(unwrapped, sort_keys=True, ensure_ascii=False)
  except (TypeError, ValueError):
    return str(unwrapped)


def extract_mcp_tool_target(
    tool_name: str, args: Optional[Mapping[str, Any]]
) -> Optional[Tuple[str, str, str]]:
  """Extracts ``(server_name, mcp_tool_name, canonical_args_json)`` from an MCP tool call.

  Supports both Antigravity's ``call_mcp_tool`` envelope
  (``ServerName``/``ToolName``/``Arguments``) and double-underscore MCP aliases
  (``mcp__<server>__<tool>``) used by Claude Code, Grok, and OpenCode.

  Args:
    tool_name: Tool name from ``toolCall.name``.
    args: Tool arguments mapping from ``toolCall.args``.

  Returns:
    Tuple ``(server, tool, canonical_args_json)`` when the call targets an MCP
    tool, or ``None`` for non-MCP tools.
  """
  clean_name = str(tool_name or "").strip()
  raw_args: Mapping[str, Any] = args if isinstance(args, Mapping) else {}

  if clean_name == "call_mcp_tool":
    server = str(
        _unwrap_hook_value(
            raw_args.get("ServerName")
            or raw_args.get("serverName")
            or raw_args.get("server_name")
            or ""
        )
    ).strip()
    mcp_tool = str(
        _unwrap_hook_value(
            raw_args.get("ToolName")
            or raw_args.get("toolName")
            or raw_args.get("tool_name")
            or ""
        )
    ).strip()
    if not server and not mcp_tool:
      return None
    inner_args = (
        raw_args.get("Arguments")
        if "Arguments" in raw_args
        else raw_args.get("arguments", raw_args.get("args"))
    )
    return server, mcp_tool, _canonicalize_mcp_arguments(inner_args)

  if clean_name.startswith("mcp__"):
    parts = clean_name.split("__", 2)
    if len(parts) == 3 and parts[1].strip() and parts[2].strip():
      return (
          parts[1].strip(),
          parts[2].strip(),
          _canonicalize_mcp_arguments(raw_args),
      )

  return None


def format_tool_guard_reflex(match: ToolGuardMatch) -> str:
  """Formats a matched pack ``toolGuard`` as a standard Vector 4 Reflex block.

  Args:
    match: Immutable ``ToolGuardMatch`` produced by ``evaluate_pack_tool_guards``.

  Returns:
    Formatted multi-line Vector 4 Reflex string containing ``SCAR-ID``,
    ``TRIGGER``, ``REJECTED``, and ``REFLEX`` lines.
  """
  violation_code = (
      "PACK_TOOL_GUARD_DENIED"
      if match.action == "deny"
      else "PACK_TOOL_GUARD_CONFIRM_REQUIRED"
  )
  trigger = (
      f"Pack '{match.pack_id}' toolGuard '{match.rule_id}' matched"
      f" {match.matched_summary}."
  )
  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id=match.scar_id,
      violation_code=violation_code,
      trigger=trigger,
      rejected=match.message,
      reflex=match.reflex,
  )
  return buf.getvalue().strip()


def evaluate_pack_tool_guards(
    tool_name: str,
    args: Optional[Mapping[str, Any]],
    compiled_guards: Sequence[CompiledToolGuard],
) -> Tuple[str, str, Optional[ToolGuardMatch]]:
  """Evaluates pre-compiled declarative pack ``toolGuards`` against one tool call.

  Enforces ``deny > force_ask > allow`` precedence across all matching rules
  from stacked active packs. Never executes pack code and never produces an
  ``allow`` override over core Makeflow guards.

  Args:
    tool_name: Tool name from ``toolCall.name``.
    args: Tool arguments mapping from ``toolCall.args``.
    compiled_guards: Sequence of compiled active ``CompiledToolGuard`` entries.

  Returns:
    Tuple ``(decision, reason, match)`` where ``decision`` is ``"deny"``,
    ``"force_ask"``, or ``"allow"``.
  """
  if not compiled_guards:
    return "allow", "", None

  clean_name = str(tool_name or "").strip()
  raw_args: Mapping[str, Any] = args if isinstance(args, Mapping) else {}
  matches: List[ToolGuardMatch] = []

  if clean_name in _SHELL_TOOL_NAMES:
    cmd = str(
        _unwrap_hook_value(
            raw_args.get("CommandLine")
            or raw_args.get("command")
            or raw_args.get("cmd")
            or ""
        )
    ).strip()
    if not cmd:
      return "allow", "", None
    preview = cmd[:200] + ("..." if len(cmd) > 200 else "")
    for guard in compiled_guards:
      if guard.spec.target != "run_command" or guard.command_re is None:
        continue
      if not guard.command_re.search(cmd):
        continue
      if guard.exclude_re is not None and guard.exclude_re.search(cmd):
        continue
      matches.append(
          ToolGuardMatch(
              pack_id=guard.pack_id,
              rule_id=guard.spec.id,
              scar_id=guard.spec.scar_id,
              target=guard.spec.target,
              action=guard.spec.action,
              message=guard.spec.message,
              reflex=guard.spec.reflex,
              matched_summary=f"run_command '{preview}'",
          )
      )
  else:
    mcp_target = extract_mcp_tool_target(clean_name, raw_args)
    if mcp_target is None:
      return "allow", "", None
    server, mcp_tool, canonical_args = mcp_target
    for guard in compiled_guards:
      if (
          guard.spec.target != "call_mcp_tool"
          or guard.server_re is None
          or guard.tool_re is None
      ):
        continue
      if not guard.server_re.search(server):
        continue
      if not guard.tool_re.search(mcp_tool):
        continue
      if guard.arg_re is not None and not guard.arg_re.search(canonical_args):
        continue
      matches.append(
          ToolGuardMatch(
              pack_id=guard.pack_id,
              rule_id=guard.spec.id,
              scar_id=guard.spec.scar_id,
              target=guard.spec.target,
              action=guard.spec.action,
              message=guard.spec.message,
              reflex=guard.spec.reflex,
              matched_summary=f"call_mcp_tool({server}/{mcp_tool})",
          )
      )

  if not matches:
    return "allow", "", None

  winning = next((m for m in matches if m.action == "deny"), matches[0])
  decision = "deny" if winning.action == "deny" else "force_ask"
  return decision, format_tool_guard_reflex(winning), winning

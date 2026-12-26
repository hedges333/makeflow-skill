"""Deterministic PreToolUse and MCP inline-script guard for SCAR-SH-0001 (GH-673).

Detects complex inline interpreter invocations (``python``/``python3 -c``,
``bash``/``sh``/``zsh``/``dash``/``ksh -c``, ``node -e``/``--eval``,
``ruby -e``, ``perl -e``/``-E``) that are multiline, exceed 240 characters, or
contain fragile inline Python quote-escape traps. Supports three configurable
modes via ``guards.inlineScriptMode``: ``"deny"`` (default), ``"warn"``, and
``"allow"``.
"""

import ast
from dataclasses import dataclass
import io
import os
import re
import shlex
from typing import List, Optional, Sequence, Tuple

from lib.config.defaults import (
    DEFAULT_GUARDS_INLINE_SCRIPT_MODE,
    GUARDS_INLINE_SCRIPT_MODE_ENV_VAR,
    VALID_GUARDS_INLINE_SCRIPT_MODES,
)
from lib.guards.shell_safety import (
    ENV_ASSIGN_RE,
    SHELL_KEYWORDS,
    _extract_shell_substitutions,
    _preprocess_shell,
    _split_shell_subcommands,
    _strip_line_continuations,
    _strip_shell_redirections,
    _tokenize_subcommand,
)
from lib.reflex import emit_reflex

VIOLATION_CODE = "COMPLEX_INLINE_SCRIPT_BLOCKED"
MAX_INLINE_SCRIPT_CHARS = 240
MIN_MULTILINE_NON_EMPTY_LINES = 3
MIN_MULTILINE_NEWLINES = 2
_MAX_EXPANSION_DEPTH = 3

_PYTHON_EXE_RE = re.compile(r"^python(?:[23](?:\.\d+)?)?$")
_SHELL_EXES = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
_NODE_EXES = frozenset({"node", "nodejs"})

_PYTHON_VALUE_FLAGS = frozenset({
    "-W",
    "-X",
    "--check-hash-based-pycs",
})
_PYTHON_BOOL_SHORT_FLAGS = frozenset("bBdEiIOPqsSuvx3")

_SHELL_VALUE_FLAGS = frozenset({
    "-o",
    "+o",
    "-O",
    "+O",
    "--rcfile",
    "--init-file",
})

_NODE_VALUE_FLAGS = frozenset({
    "-r",
    "--require",
    "--import",
    "-C",
    "--conditions",
    "--input-type",
    "--loader",
    "--env-file",
    "--env-file-if-exists",
    "--redirect-warnings",
    "--diagnostic-dir",
    "--cpu-prof-dir",
    "--heap-prof-dir",
    "--title",
    "--max-old-space-size",
})
_NODE_INLINE_FLAGS = frozenset({"-e", "--eval", "-p", "--print", "-pe", "-ep"})
_NODE_INLINE_EQ_PREFIXES = ("--eval=", "--print=")

_RUBY_VALUE_FLAGS = frozenset({"-I", "-r", "-C", "-E", "-F", "-K", "-x"})
_RUBY_BOOL_SHORT_FLAGS = frozenset("adlnpsSvw")

_PERL_VALUE_FLAGS = frozenset({"-I", "-M", "-m", "-x", "-C"})
_PERL_BOOL_SHORT_FLAGS = frozenset("aFilnpsStTuUwW")


@dataclass(frozen=True)
class InlineScriptVerdict:
  """Classification result for a shell command inspected under SCAR-SH-0001.

  Attributes:
    decision: ``"allow"`` or ``"deny"``.
    interpreter: Matched interpreter basename (for example ``"python3"``).
    flag: Matched inline flag (for example ``"-c"`` or ``"-e"``).
    trigger_kind: Trigger category (``"multiline"``, ``"length"``, or
      ``"escape_trap"``) when denied, otherwise ``""``.
    detail: Human-readable metric explaining why the payload triggered.
    payload_preview: Compact single-line snippet of the inline payload.
  """

  decision: str
  interpreter: str = ""
  flag: str = ""
  trigger_kind: str = ""
  detail: str = ""
  payload_preview: str = ""


def _preview_payload(payload: str, max_chars: int = 80) -> str:
  """Builds a single-line preview of an inline script payload."""
  collapsed = " ".join(payload.split())
  if len(collapsed) <= max_chars:
    return collapsed
  return collapsed[: max_chars - 3].rstrip() + "..."


def _unwrap_non_shell_wrappers(
    tokens: Sequence[str],
) -> Tuple[Optional[str], List[str], Optional[str]]:
  """Strips leading shell keywords, env assignments, and non-shell wrappers.

  Returns:
    Tuple ``(exe_basename, remaining_args, eval_expansion)``. When an ``eval``
    or ``env -S`` wrapper is encountered, ``eval_expansion`` contains the inner
    command string to expand recursively.
  """
  idx = 0
  n = len(tokens)
  while idx < n:
    tok = tokens[idx]
    if tok in SHELL_KEYWORDS or ENV_ASSIGN_RE.match(tok):
      idx += 1
      continue
    exe = os.path.basename(tok)
    if exe == "eval":
      j = idx + 1
      if j < n and tokens[j] == "--":
        j += 1
      if j < n:
        return None, [], " ".join(tokens[j:])
      return None, [], None
    if exe == "env":
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        if flag in {"-S", "--split-string"}:
          if idx + 1 < n:
            return None, [], tokens[idx + 1]
          return None, [], None
        if flag.startswith("-S") and len(flag) > 2:
          return None, [], flag[2:]
        if flag.startswith("--split-string="):
          return None, [], flag.split("=", 1)[1]
        if flag in {"-u", "-C", "--unset", "--chdir"}:
          idx += 2
        else:
          idx += 1
      continue
    if exe in {"command", "builtin", "exec", "nohup", "time"}:
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        idx += 1
      continue
    if exe == "sudo":
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        if flag in {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-T", "-U"}:
          idx += 2
        else:
          idx += 1
      continue
    if exe == "xargs":
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        if flag in {"-n", "-L", "-s", "-P", "-I", "-d", "-E", "-a"}:
          idx += 2
        else:
          idx += 1
      continue
    if exe == "timeout":
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        if flag in {"-k", "-s", "--kill-after", "--signal"}:
          idx += 2
        else:
          idx += 1
      if idx < n:
        idx += 1
      continue
    if exe == "nice":
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        if flag in {"-n", "--adjustment"}:
          idx += 2
        else:
          idx += 1
      continue
    return exe, list(tokens[idx + 1 :]), None
  return None, [], None


def _extract_python_inline(args: Sequence[str]) -> Optional[Tuple[str, str]]:
  """Extracts ``(-c, payload)`` from Python CLI arguments if present."""
  idx = 0
  n = len(args)
  while idx < n:
    tok = args[idx]
    if tok in {"-", "--", "-m"} or tok.startswith("-m"):
      return None
    if not tok.startswith("-"):
      return None
    if tok == "-c":
      if idx + 1 < n:
        return "-c", args[idx + 1]
      return None
    if tok.startswith("-c") and len(tok) > 2:
      return "-c", tok[2:]
    if tok in _PYTHON_VALUE_FLAGS:
      idx += 2
      continue
    if tok.startswith(("-W", "-X", "--check-hash-based-pycs=")):
      idx += 1
      continue
    if tok.startswith("--"):
      idx += 1
      continue
    short = tok[1:]
    c_pos = short.find("c")
    if c_pos != -1 and all(ch in _PYTHON_BOOL_SHORT_FLAGS for ch in short[:c_pos]):
      attached = short[c_pos + 1 :]
      if attached:
        return tok[: c_pos + 2], attached
      if idx + 1 < n:
        return tok, args[idx + 1]
      return None
    idx += 1
  return None


def _extract_shell_inline(args: Sequence[str]) -> Optional[Tuple[str, str]]:
  """Extracts ``(-c, payload)`` from POSIX shell CLI arguments if present."""
  idx = 0
  n = len(args)
  has_c = False
  matched_flag = "-c"
  while idx < n:
    tok = args[idx]
    if tok in {"--", "-"}:
      idx += 1
      break
    if tok in _SHELL_VALUE_FLAGS:
      idx += 2
      continue
    if tok.startswith("--"):
      idx += 1
      continue
    if tok.startswith(("-", "+")) and len(tok) > 1:
      is_minus = tok.startswith("-")
      for pos, ch in enumerate(tok[1:], start=1):
        if is_minus and ch == "c":
          has_c = True
          matched_flag = tok
        elif ch in {"o", "O"}:
          if pos == len(tok) - 1:
            idx += 1
          break
      idx += 1
      continue
    break
  if has_c and idx < n:
    return matched_flag, args[idx]
  return None


def _extract_node_inline(args: Sequence[str]) -> Optional[Tuple[str, str]]:
  """Extracts ``(-e/--eval/-p/--print, payload)`` from Node CLI arguments."""
  idx = 0
  n = len(args)
  while idx < n:
    tok = args[idx]
    if tok == "--" or not tok.startswith("-"):
      return None
    if tok in {"-p", "--print"} and idx + 1 < n:
      nxt = args[idx + 1]
      if nxt in {"-e", "--eval"} or nxt.startswith("--eval="):
        idx += 1
        continue
    if tok in _NODE_INLINE_FLAGS:
      if idx + 1 < n:
        return tok, args[idx + 1]
      return None
    for prefix in _NODE_INLINE_EQ_PREFIXES:
      if tok.startswith(prefix):
        return prefix.rstrip("="), tok[len(prefix) :]
    if tok in _NODE_VALUE_FLAGS:
      idx += 2
      continue
    idx += 1
  return None


def _extract_ruby_or_perl_inline(
    args: Sequence[str],
    *,
    code_chars: Sequence[str],
    value_flags: Sequence[str],
    bool_short_flags: Sequence[str],
) -> Optional[Tuple[str, str]]:
  """Extracts combined inline ``-e``/``-E`` payloads for Ruby or Perl."""
  idx = 0
  n = len(args)
  payloads: List[str] = []
  first_flag = ""
  while idx < n:
    tok = args[idx]
    if tok == "--":
      break
    if not tok.startswith("-") or tok == "-":
      break
    if tok in value_flags:
      idx += 2
      continue
    if any(tok.startswith(vf) and len(tok) > len(vf) for vf in value_flags):
      idx += 1
      continue
    if tok.startswith("--"):
      idx += 1
      continue
    short = tok[1:]
    matched = False
    for pos, ch in enumerate(short):
      if ch in code_chars:
        if all(prev in bool_short_flags for prev in short[:pos]):
          attached = short[pos + 1 :]
          if attached:
            payloads.append(attached)
            first_flag = first_flag or f"-{ch}"
            matched = True
            idx += 1
          elif idx + 1 < n:
            payloads.append(args[idx + 1])
            first_flag = first_flag or tok
            matched = True
            idx += 2
          else:
            idx += 1
          break
    if not matched:
      idx += 1
  if not payloads:
    return None
  return first_flag, "\n".join(payloads)


def _extract_inline_invocation(
    exe: str, args: Sequence[str]
) -> Optional[Tuple[str, str, bool]]:
  """Extracts ``(flag, payload, is_python)`` for supported inline interpreters."""
  if _PYTHON_EXE_RE.match(exe):
    res = _extract_python_inline(args)
    if res is not None:
      return res[0], res[1], True
    return None
  if exe in _SHELL_EXES:
    res = _extract_shell_inline(args)
    if res is not None:
      return res[0], res[1], False
    return None
  if exe in _NODE_EXES:
    res = _extract_node_inline(args)
    if res is not None:
      return res[0], res[1], False
    return None
  if exe == "ruby":
    res = _extract_ruby_or_perl_inline(
        args,
        code_chars=("e",),
        value_flags=_RUBY_VALUE_FLAGS,
        bool_short_flags=_RUBY_BOOL_SHORT_FLAGS,
    )
    if res is not None:
      return res[0], res[1], False
    return None
  if exe == "perl":
    res = _extract_ruby_or_perl_inline(
        args,
        code_chars=("e", "E"),
        value_flags=_PERL_VALUE_FLAGS,
        bool_short_flags=_PERL_BOOL_SHORT_FLAGS,
    )
    if res is not None:
      return res[0], res[1], False
    return None
  return None


def _detect_python_escape_trap(payload: str) -> Optional[str]:
  """Detects fragile backslash-quote escape traps in inline Python payloads."""
  try:
    ast.parse(payload)
    return None
  except SyntaxError as exc:
    msg = str(exc).lower()
    has_escaped_quote = '\\"' in payload or "\\'" in payload
    if (
        "line continuation" in msg
        or "backslash" in msg
        or "f-string" in msg
        or has_escaped_quote
    ):
      return f"inline Python syntax/escape error ({exc.msg})"
  return None


def _evaluate_payload(
    interpreter: str, flag: str, payload: str, *, is_python: bool
) -> Optional[InlineScriptVerdict]:
  """Applies SCAR-SH-0001 complexity and escape heuristics to one payload."""
  normalized = payload.replace("\r\n", "\n").replace("\r", "\n")
  newline_count = normalized.count("\n")
  non_empty_lines = [ln for ln in normalized.splitlines() if ln.strip()]
  if (
      len(non_empty_lines) >= MIN_MULTILINE_NON_EMPTY_LINES
      or newline_count >= MIN_MULTILINE_NEWLINES
  ):
    return InlineScriptVerdict(
        decision="deny",
        interpreter=interpreter,
        flag=flag,
        trigger_kind="multiline",
        detail=(
            f"multiline inline script ({len(non_empty_lines)} non-empty lines,"
            f" {newline_count} newlines)"
        ),
        payload_preview=_preview_payload(normalized),
    )

  if len(payload) > MAX_INLINE_SCRIPT_CHARS:
    return InlineScriptVerdict(
        decision="deny",
        interpreter=interpreter,
        flag=flag,
        trigger_kind="length",
        detail=(
            f"inline script length {len(payload)} chars exceeds"
            f" {MAX_INLINE_SCRIPT_CHARS} char limit"
        ),
        payload_preview=_preview_payload(normalized),
    )

  if is_python:
    trap_detail = _detect_python_escape_trap(payload)
    if trap_detail:
      return InlineScriptVerdict(
          decision="deny",
          interpreter=interpreter,
          flag=flag,
          trigger_kind="escape_trap",
          detail=trap_detail,
          payload_preview=_preview_payload(normalized),
      )

  return None


def _check_broken_shell_quoting(seg: str) -> Optional[InlineScriptVerdict]:
  """Detects malformed shell quoting directly on an inline interpreter command."""
  cleaned = _strip_line_continuations(seg)
  try:
    shlex.split(cleaned, posix=True)
    return None
  except ValueError as exc:
    words = [t for t in re.split(r"[\s'\"]+", cleaned.strip()) if t]
    exe, args, _ = _unwrap_non_shell_wrappers(words)
    if exe and _extract_inline_invocation(exe, args) is not None:
      return InlineScriptVerdict(
          decision="deny",
          interpreter=exe,
          flag="-c" if exe in _SHELL_EXES or _PYTHON_EXE_RE.match(exe) else "-e",
          trigger_kind="escape_trap",
          detail=f"malformed shell quoting ({exc})",
          payload_preview=_preview_payload(cleaned),
      )
  return None


def classify_inline_script(cmd: str) -> InlineScriptVerdict:
  """Classifies a shell command against SCAR-SH-0001 inline-script heuristics.

  Args:
    cmd: Raw shell command string passed to ``run_command`` or MCP safety check.

  Returns:
    ``InlineScriptVerdict`` with ``decision="deny"`` on the first complex
    inline interpreter invocation found, or ``decision="allow"`` when safe.
  """
  if not isinstance(cmd, str) or not cmd.strip():
    return InlineScriptVerdict(decision="allow")

  queue: List[Tuple[str, int]] = [(cmd, 0)]
  while queue:
    raw_current, depth = queue.pop(0)
    current = _preprocess_shell(raw_current)
    if depth < _MAX_EXPANSION_DEPTH:
      for inner in _extract_shell_substitutions(current):
        queue.append((inner, depth + 1))

    for raw_seg in _split_shell_subcommands(current):
      seg = _strip_shell_redirections(raw_seg).strip()
      if not seg:
        continue

      broken = _check_broken_shell_quoting(seg)
      if broken is not None:
        return broken

      for tokens in _tokenize_subcommand(seg):
        exe, args, eval_expansion = _unwrap_non_shell_wrappers(tokens)
        if eval_expansion and depth < _MAX_EXPANSION_DEPTH:
          queue.append((eval_expansion, depth + 1))
          continue
        if not exe:
          continue

        extracted = _extract_inline_invocation(exe, args)
        if extracted is None:
          continue

        flag, payload, is_python = extracted
        verdict = _evaluate_payload(exe, flag, payload, is_python=is_python)
        if verdict is not None:
          return verdict

        if exe in _SHELL_EXES and depth < _MAX_EXPANSION_DEPTH:
          queue.append((payload, depth + 1))

  return InlineScriptVerdict(decision="allow")


def format_inline_script_reflex(
    verdict: InlineScriptVerdict,
    mode: str = DEFAULT_GUARDS_INLINE_SCRIPT_MODE,
) -> str:
  """Formats a SCAR-SH-0001 Vector 4 Reflex denial message for PreToolUse.

  Args:
    verdict: Denied ``InlineScriptVerdict`` instance.
    mode: Active ``guards.inlineScriptMode`` setting.

  Returns:
    Formatted Vector 4 Reflex string directing the agent to write a temporary
    script file and invoke the runtime interpreter on its path.
  """
  eff_mode = (
      mode
      if mode in VALID_GUARDS_INLINE_SCRIPT_MODES
      else DEFAULT_GUARDS_INLINE_SCRIPT_MODE
  )
  preview_note = (
      f" Preview: '{verdict.payload_preview}'" if verdict.payload_preview else ""
  )
  trigger = (
      f"Complex inline {verdict.interpreter} {verdict.flag} script blocked"
      f" ({verdict.detail}).{preview_note}"
  )
  rejected = (
      "Running multiline, oversized (>240 chars), or fragile-escape inline"
      " -c/-e scripts inside shell commands."
  )
  reflex = (
      "Write the script to a file in <brain>/scratch/ or a temporary directory"
      " and run the runtime interpreter on the file path (for example:"
      " python3 /path/to/script.py). Keep inline -c/-e commands limited to"
      " short, clean one-line probes. Operators can adjust guards.inlineScriptMode"
      f" (active: '{eff_mode}') or set {GUARDS_INLINE_SCRIPT_MODE_ENV_VAR}"
      " to 'warn' or 'allow' if needed."
  )
  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-SH-0001",
      violation_code=VIOLATION_CODE,
      trigger=trigger,
      rejected=rejected,
      reflex=reflex,
  )
  return buf.getvalue().strip()


def format_inline_script_warning(verdict: InlineScriptVerdict) -> str:
  """Formats a non-blocking SCAR-SH-0001 warning string for ``warn`` mode.

  Args:
    verdict: Matched ``InlineScriptVerdict`` instance.

  Returns:
    Concise warning message recommending a temporary script file.
  """
  return (
      f"WARNING: [SCAR-SH-0001] Complex inline {verdict.interpreter}"
      f" {verdict.flag} script detected ({verdict.detail}). Write complex"
      " scripts to <brain>/scratch/ or a temporary directory and invoke the"
      " runtime interpreter on the file path (for example:"
      " python3 /path/to/script.py)."
  )


def evaluate_inline_script_safety(
    cmd: str,
    mode: str = DEFAULT_GUARDS_INLINE_SCRIPT_MODE,
) -> Tuple[str, str]:
  """Evaluates a shell command against SCAR-SH-0001 under the active guard mode.

  Args:
    cmd: Raw shell command string.
    mode: Active ``guards.inlineScriptMode`` (``"deny"``, ``"warn"``, or
      ``"allow"``). Invalid values fall back fail-closed to ``"deny"``.

  Returns:
    Tuple ``(decision, reason)`` where ``decision`` is ``"allow"``, ``"warn"``,
    or ``"deny"``.
  """
  eff_mode = (
      mode.strip().lower()
      if isinstance(mode, str)
      and mode.strip().lower() in VALID_GUARDS_INLINE_SCRIPT_MODES
      else DEFAULT_GUARDS_INLINE_SCRIPT_MODE
  )
  if eff_mode == "allow":
    return "allow", ""

  verdict = classify_inline_script(cmd)
  if verdict.decision == "allow":
    return "allow", ""

  if eff_mode == "warn":
    return "warn", format_inline_script_warning(verdict)

  return "deny", format_inline_script_reflex(verdict, mode=eff_mode)

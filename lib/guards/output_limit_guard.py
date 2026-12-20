"""Deterministic PreToolUse and MCP output-limit guard for SCAR-TOOL-0016 (GH-521).

Detects unilateral output-truncation flags across query CLIs, shell pipelines,
Git history commands, and inline database CLI SQL statements. Supports three
configurable modes via ``guards.outputLimitMode``: ``"approve"`` (default),
``"reason"`` (unattended speed bump), and ``"strict"`` (no env-var override).
"""

from dataclasses import dataclass
import io
import os
import re
from typing import Iterator, List, Optional, Sequence, Tuple

from lib.config.defaults import (
    DEFAULT_GUARDS_OUTPUT_LIMIT_MODE,
    VALID_GUARDS_OUTPUT_LIMIT_MODES,
)
from lib.guards.shell_safety import (
    _parse_git_subcommand,
    _preprocess_shell,
    _strip_shell_redirections,
    _tokenize_subcommand,
    _unwrap_command_tokens,
)
from lib.guards.turn_boundary import (
    _SHELL_TOOL_NAMES,
    _is_planner_response_step,
    _unwrap_json_val,
    is_human_user_input_step,
    load_transcript_steps,
)
from lib.reflex import emit_reflex

VIOLATION_CODE = "ARBITRARY_OUTPUT_LIMIT_BLOCKED"
LIMIT_REASON_ENV_VAR = "MAKEFLOW_LIMIT_REASON"

_MIN_REASON_CHARS = 15
_MIN_REASON_WORDS = 3

_NUMERIC_SHORT_FLAG_RE = re.compile(r"^-\d+$")
_PLUS_OFFSET_RE = re.compile(r"^\+\d+$")

_GH_LIMIT_SUBCOMMANDS = frozenset({
    "list",
    "item-list",
    "search",
})

_GH_COMMON_VALUE_FLAGS = frozenset({
    "-R",
    "--repo",
    "-S",
    "--search",
    "-l",
    "--label",
    "-a",
    "--assignee",
    "-m",
    "--milestone",
    "-s",
    "--state",
    "-B",
    "--base",
    "-H",
    "--head",
    "-q",
    "--jq",
    "-t",
    "--template",
    "--json",
    "-b",
    "--branch",
    "-e",
    "--event",
    "-u",
    "--user",
    "--owner",
    "--app",
    "--mention",
    "--language",
    "--sort",
    "--order",
    "--match",
    "--visibility",
    "--topic",
})

_GH_SUBCOMMAND_VALUE_FLAGS = {
    "run": frozenset({"-w", "--workflow"}),
    "issue": frozenset({"-A", "--author"}),
    "pr": frozenset({"-A", "--author"}),
}

_REASON_PREFIX_KEYWORDS = frozenset({"!", "time"})

_GIT_LOG_VALUE_FLAGS = frozenset({
    "-S",
    "-G",
    "-L",
    "--grep",
    "--author",
    "--committer",
    "--since",
    "--after",
    "--until",
    "--before",
    "--date",
    "--diff-filter",
    "--skip",
    "--encoding",
    "--glob",
    "--exclude",
})

_SQL_CLI_EXECUTABLES = frozenset({
    "sqlite3",
    "psql",
    "mysql",
    "mariadb",
    "duckdb",
    "clickhouse-client",
    "sqlcmd",
})

_SQL_INLINE_VALUE_FLAGS_BY_EXE = {
    "sqlite3": frozenset({"-cmd"}),
    "psql": frozenset({"-c", "--command"}),
    "mysql": frozenset({"-e", "--execute"}),
    "mariadb": frozenset({"-e", "--execute"}),
    "duckdb": frozenset({"-c", "-cmd", "-s"}),
    "clickhouse-client": frozenset({"-q", "--query"}),
    "sqlcmd": frozenset({"-Q", "-q"}),
}

_SQL_INLINE_EQ_PREFIXES_BY_EXE = {
    "psql": ("--command=",),
    "mysql": ("--execute=",),
    "mariadb": ("--execute=",),
    "clickhouse-client": ("--query=",),
}

_SQL_INLINE_ATTACHED_PREFIXES_BY_EXE = {
    "psql": ("-c",),
    "mysql": ("-e",),
    "mariadb": ("-e",),
    "duckdb": ("-c", "-s"),
    "clickhouse-client": ("-q",),
    "sqlcmd": ("-Q", "-q"),
}

_SQL_BUNDLED_INLINE_SHORT_FLAGS_BY_EXE = {
    "psql": ("c", frozenset("tAqxXaen1z")),
    "mysql": ("e", frozenset("sNBqArtfv")),
    "mariadb": ("e", frozenset("sNBqArtfv")),
}

_SQL_OTHER_VALUE_FLAGS_BY_EXE = {
    "sqlite3": frozenset({
        "-init",
        "-separator",
        "-newline",
        "-nullvalue",
        "-lookaside",
        "-mmap",
        "-pagecache",
        "-pagesize",
        "-scratch",
        "-vfs",
        "-nonce",
        "-maxsize",
    }),
    "psql": frozenset({
        "-h",
        "--host",
        "-p",
        "--port",
        "-U",
        "--username",
        "-d",
        "--dbname",
        "-f",
        "--file",
        "-o",
        "--output",
        "-v",
        "--set",
        "--variable",
        "-F",
        "--field-separator",
        "-R",
        "--record-separator",
        "-T",
        "--table-attr",
        "-P",
        "--pset",
        "-L",
        "--log-file",
    }),
    "mysql": frozenset({
        "-h",
        "--host",
        "-P",
        "--port",
        "-u",
        "--user",
        "-D",
        "--database",
        "-S",
        "--socket",
        "--defaults-file",
        "--defaults-extra-file",
        "--default-character-set",
        "--protocol",
        "--init-command",
        "--tee",
    }),
    "mariadb": frozenset({
        "-h",
        "--host",
        "-P",
        "--port",
        "-u",
        "--user",
        "-D",
        "--database",
        "-S",
        "--socket",
        "--defaults-file",
        "--defaults-extra-file",
        "--default-character-set",
        "--protocol",
        "--init-command",
        "--tee",
    }),
    "duckdb": frozenset({
        "-init",
        "-separator",
        "-newline",
        "-nullvalue",
        "-f",
        "-storage-version",
        "-max-line-length",
    }),
    "clickhouse-client": frozenset({
        "-h",
        "--host",
        "--port",
        "-u",
        "--user",
        "--password",
        "-d",
        "--database",
        "-f",
        "--format",
        "--queries-file",
        "-c",
        "--config-file",
    }),
    "sqlcmd": frozenset({
        "-S",
        "-d",
        "-U",
        "-P",
        "-i",
        "-o",
        "-h",
        "-s",
        "-w",
        "-v",
        "-l",
        "-t",
        "-H",
        "-y",
        "-Y",
    }),
}

_SQL_SELECT_RE = re.compile(r"(?i)\bSELECT\b")
_SQL_LIMIT_CLAUSE_RE = re.compile(
    r"(?i)(?:"
    r"\bLIMIT\s+(?:\d+\s*,\s*)?\d+\b"
    r"|\bFETCH\s+(?:FIRST|NEXT)\s+\d+\s+ROWS?\s+ONLY\b"
    r"|\bSELECT\s+(?:DISTINCT\s+)?TOP(?:\s*\(\s*\d+\s*\)|\s+\d+\b)"
    r")"
)
_SQL_COUNT_RE = re.compile(r"(?i)\bSELECT\b[^;]*\bCOUNT\s*\(")

_VOLUME_CHECK_EXES = frozenset({"wc", "ls", "du", "stat"})


@dataclass(frozen=True)
class OutputLimitVerdict:
  """Immutable classification result for one shell command under SCAR-TOOL-0016.

  Attributes:
    decision: Classification outcome (``"allow"`` or ``"deny"``).
    rule: Canonical rule name (``"ok"``, ``"query_cli_limit"``,
      ``"pipeline_truncation"``, ``"git_count_limit"``, or
      ``"sql_cli_limit"``).
    detail: Human-readable matched flag or stage summary when denied.
    command_preview: Truncated single-line preview of the offending stage.
    limit_reason: Extracted ``MAKEFLOW_LIMIT_REASON`` string attached to the
      violating command list item, if any.
  """

  decision: str
  rule: str
  detail: str = ""
  command_preview: str = ""
  limit_reason: str = ""


_ALLOW_VERDICT = OutputLimitVerdict(decision="allow", rule="ok")


def _is_group_open_brace(cmd: str, idx: int) -> bool:
  """Returns True when ``cmd[idx] == '{'`` opens a shell brace command group."""
  prev_ok = idx == 0 or cmd[idx - 1] in " \t\r\n;|&({"
  next_ok = idx + 1 < len(cmd) and cmd[idx + 1] in " \t\r\n"
  return prev_ok and next_ok


def _split_command_lists(cmd: str) -> List[str]:
  """Splits a command on top-level ``;``, ``\\n``, ``&&``, ``||``, and ``&``.

  Tracks ``(...)`` and ``{ ... }`` nesting depth so separators inside subshells
  or brace groups stay intact, and preserves ``|``, ``|&``, and redirections.

  Args:
    cmd: Preprocessed shell command string.

  Returns:
    List of non-empty top-level command list segments.
  """
  parts: List[str] = []
  buf: List[str] = []
  quote: Optional[str] = None
  escaped = False
  paren_depth = 0
  brace_stack: List[bool] = []
  group_brace_depth = 0
  i = 0
  n = len(cmd)
  while i < n:
    ch = cmd[i]
    if escaped:
      buf.append(ch)
      escaped = False
      i += 1
      continue
    if ch == "\\" and quote != "'":
      buf.append(ch)
      escaped = True
      i += 1
      continue
    if quote:
      buf.append(ch)
      if ch == quote:
        quote = None
      i += 1
      continue
    if ch in ("'", '"'):
      quote = ch
      buf.append(ch)
      i += 1
      continue
    if ch == "(":
      paren_depth += 1
      buf.append(ch)
      i += 1
      continue
    if ch == ")":
      if paren_depth > 0:
        paren_depth -= 1
      buf.append(ch)
      i += 1
      continue
    if ch == "{":
      is_grp = _is_group_open_brace(cmd, i)
      brace_stack.append(is_grp)
      if is_grp:
        group_brace_depth += 1
      buf.append(ch)
      i += 1
      continue
    if ch == "}" and brace_stack:
      if brace_stack.pop():
        group_brace_depth -= 1
      buf.append(ch)
      i += 1
      continue

    if paren_depth == 0 and group_brace_depth == 0:
      if ch in (";", "\n"):
        seg = "".join(buf).strip()
        if seg:
          parts.append(seg)
        buf = []
        i += 1
        continue
      if ch == "|" and i + 1 < n and cmd[i + 1] == "|":
        seg = "".join(buf).strip()
        if seg:
          parts.append(seg)
        buf = []
        i += 2
        continue
      if ch == "&":
        if i + 1 < n and cmd[i + 1] == "&":
          seg = "".join(buf).strip()
          if seg:
            parts.append(seg)
          buf = []
          i += 2
          continue
        if (i > 0 and cmd[i - 1] in ("<", ">", "|")) or (
            i + 1 < n and cmd[i + 1] == ">"
        ):
          buf.append(ch)
          i += 1
          continue
        seg = "".join(buf).strip()
        if seg:
          parts.append(seg)
        buf = []
        i += 1
        continue

    buf.append(ch)
    i += 1
  tail = "".join(buf).strip()
  if tail:
    parts.append(tail)
  return parts


def _split_pipeline_stages(segment: str) -> List[str]:
  """Splits one command list segment on top-level unquoted ``|`` and ``|&``.

  Tracks ``(...)`` and ``{ ... }`` nesting depth and preserves ``>|`` clobber
  redirections and quoted pipe characters.

  Args:
    segment: Single command list segment without top-level ``||`` separators.

  Returns:
    Ordered list of pipeline stage strings.
  """
  stages: List[str] = []
  buf: List[str] = []
  quote: Optional[str] = None
  escaped = False
  paren_depth = 0
  brace_stack: List[bool] = []
  group_brace_depth = 0
  i = 0
  n = len(segment)
  while i < n:
    ch = segment[i]
    if escaped:
      buf.append(ch)
      escaped = False
      i += 1
      continue
    if ch == "\\" and quote != "'":
      buf.append(ch)
      escaped = True
      i += 1
      continue
    if quote:
      buf.append(ch)
      if ch == quote:
        quote = None
      i += 1
      continue
    if ch in ("'", '"'):
      quote = ch
      buf.append(ch)
      i += 1
      continue
    if ch == "(":
      paren_depth += 1
      buf.append(ch)
      i += 1
      continue
    if ch == ")":
      if paren_depth > 0:
        paren_depth -= 1
      buf.append(ch)
      i += 1
      continue
    if ch == "{":
      is_grp = _is_group_open_brace(segment, i)
      brace_stack.append(is_grp)
      if is_grp:
        group_brace_depth += 1
      buf.append(ch)
      i += 1
      continue
    if ch == "}" and brace_stack:
      if brace_stack.pop():
        group_brace_depth -= 1
      buf.append(ch)
      i += 1
      continue

    if paren_depth == 0 and group_brace_depth == 0 and ch == "|":
      if i > 0 and segment[i - 1] == ">":
        buf.append(ch)
        i += 1
        continue
      stage = "".join(buf).strip()
      if stage:
        stages.append(stage)
      buf = []
      if i + 1 < n and segment[i + 1] == "&":
        i += 2
      else:
        i += 1
      continue
    buf.append(ch)
    i += 1
  tail = "".join(buf).strip()
  if tail:
    stages.append(tail)
  return stages


def _unwrap_outer_group(stage: str) -> Tuple[bool, str]:
  """Unwraps a single outer ``(...)`` subshell or ``{ ... }`` brace group.

  Args:
    stage: Redirection-stripped shell stage string.

  Returns:
    Tuple of ``(was_group, inner_body)``.
  """
  s = stage.strip()
  if len(s) < 2:
    return False, stage

  if s[0] == "(" and s[-1] == ")":
    open_ch, close_ch = "(", ")"
  elif s[0] == "{" and s[-1] == "}" and s[1] in " \t\r\n":
    open_ch, close_ch = "{", "}"
  else:
    return False, stage

  depth = 0
  brace_stack: List[bool] = []
  quote: Optional[str] = None
  escaped = False
  n = len(s)
  for i, ch in enumerate(s):
    if escaped:
      escaped = False
      continue
    if ch == "\\" and quote != "'":
      escaped = True
      continue
    if quote:
      if ch == quote:
        quote = None
      continue
    if ch in ("'", '"'):
      quote = ch
      continue
    if open_ch == "(":
      if ch == "(":
        depth += 1
      elif ch == ")":
        depth -= 1
        if depth == 0:
          if i == n - 1:
            return True, s[1:-1].strip()
          return False, stage
    else:
      if ch == "{":
        is_grp = _is_group_open_brace(s, i)
        brace_stack.append(is_grp)
        if is_grp:
          depth += 1
      elif ch == "}" and brace_stack:
        if brace_stack.pop():
          depth -= 1
          if depth == 0:
            if i == n - 1:
              return True, s[1:-1].strip()
            return False, stage
  return False, stage


def _extract_command_substitutions(cmd: str) -> List[str]:
  """Extracts unescaped ``$(...)`` and backtick command substitution bodies."""
  results: List[str] = []
  in_single = False
  in_double = False
  escaped = False
  i = 0
  n = len(cmd)
  while i < n:
    ch = cmd[i]
    if escaped:
      escaped = False
      i += 1
      continue
    if ch == "\\" and not in_single:
      escaped = True
      i += 1
      continue
    if ch == "'" and not in_double:
      in_single = not in_single
      i += 1
      continue
    if ch == '"' and not in_single:
      in_double = not in_double
      i += 1
      continue
    if not in_single:
      if cmd[i : i + 2] == "$(":
        depth = 1
        j = i + 2
        sub_single = False
        sub_double = False
        sub_esc = False
        while j < n and depth > 0:
          c2 = cmd[j]
          if sub_esc:
            sub_esc = False
          elif c2 == "\\" and not sub_single:
            sub_esc = True
          elif c2 == "'" and not sub_double:
            sub_single = not sub_single
          elif c2 == '"' and not sub_single:
            sub_double = not sub_double
          elif not sub_single and not sub_double:
            if c2 == "(":
              depth += 1
            elif c2 == ")":
              depth -= 1
          j += 1
        inner = cmd[i + 2 : j - 1 if depth == 0 else j].strip()
        if inner:
          results.append(inner)
        i = j
        continue
      if ch == "`":
        j = i + 1
        sub_esc = False
        while j < n:
          c2 = cmd[j]
          if sub_esc:
            sub_esc = False
          elif c2 == "\\":
            sub_esc = True
          elif c2 == "`":
            break
          j += 1
        inner = cmd[i + 1 : j].strip()
        if inner:
          results.append(inner)
        i = j + 1
        continue
    i += 1
  return results


def extract_limit_reason(segment: str) -> str:
  """Extracts a leading ``MAKEFLOW_LIMIT_REASON=<text>`` value from one stage.

  Inspects leading environment assignments and ``env`` wrapper tokens without
  scanning command arguments so quoted prose never spoofs an override.

  Args:
    segment: Single shell command stage string.

  Returns:
    Trimmed ``MAKEFLOW_LIMIT_REASON`` string, or ``""`` when absent.
  """
  if not segment or not isinstance(segment, str):
    return ""
  prefix = f"{LIMIT_REASON_ENV_VAR}="
  for tokens in _tokenize_subcommand(segment):
    idx = 0
    n = len(tokens)
    while idx < n:
      tok = tokens[idx]
      if tok in _REASON_PREFIX_KEYWORDS:
        idx += 1
        continue
      if tok.startswith(prefix):
        return tok.removeprefix(prefix).strip()
      if "=" in tok and not tok.startswith("-"):
        key = tok.split("=", 1)[0]
        if key.isidentifier():
          idx += 1
          continue
      exe = os.path.basename(tok)
      if exe == "env":
        idx += 1
        while idx < n and tokens[idx].startswith("-"):
          flag = tokens[idx]
          if flag == "--":
            idx += 1
            break
          if flag in {"-u", "-C", "--unset", "--chdir"}:
            idx += 2
          else:
            idx += 1
        continue
      break
  return ""


def is_valid_limit_reason(reason: str) -> bool:
  """Returns True when ``reason`` is a non-trivial limit justification.

  Requires at least 15 characters and 3 whitespace-separated words so empty or
  single-word tokens like ``"because"`` are rejected.

  Args:
    reason: Candidate ``MAKEFLOW_LIMIT_REASON`` string.

  Returns:
    True when the reason meets minimum length and word-count floors.
  """
  if not reason or not isinstance(reason, str):
    return False
  cleaned = " ".join(reason.split())
  return (
      len(cleaned) >= _MIN_REASON_CHARS
      and len(cleaned.split()) >= _MIN_REASON_WORDS
  )


def _iter_pipeline_stages(
    cmd: str, max_depth: int = 4
) -> Iterator[Tuple[str, bool, str]]:
  """Yields ``(stage_text, is_piped, limit_reason)`` preserving piped context.

  Propagates ``is_piped=True`` through ``SHELL_C`` wrappers (``bash -c``,
  ``sh -c``, ``eval``, ``env -S``) and through parenthesized or brace-grouped
  pipeline stages, while scoping ``MAKEFLOW_LIMIT_REASON`` per command-list
  pipeline so compound commands cannot piggyback on an earlier reason.

  Args:
    cmd: Raw shell command string.
    max_depth: Maximum recursion depth for wrappers, groups, and substitutions.

  Yields:
    Tuples of ``(redirection_stripped_stage, is_piped, pipeline_reason)``.
  """
  queue: List[Tuple[str, int, bool, str]] = [(cmd, 0, False, "")]
  while queue:
    raw_current, depth, inherited_piped, inherited_reason = queue.pop(0)
    current = _preprocess_shell(raw_current)
    for list_seg in _split_command_lists(current):
      stages = _split_pipeline_stages(list_seg)
      if not stages:
        continue
      first_stage_clean = _strip_shell_redirections(stages[0]).strip()
      first_is_group, _ = _unwrap_outer_group(first_stage_clean)
      pipeline_reason = (
          inherited_reason
          if first_is_group
          else (extract_limit_reason(first_stage_clean) or inherited_reason)
      )
      for stage_idx, raw_stage in enumerate(stages):
        stage = _strip_shell_redirections(raw_stage).strip()
        if not stage:
          continue
        stage_piped = inherited_piped or (stage_idx > 0)

        is_group, inner_group = _unwrap_outer_group(stage)
        if is_group and inner_group and depth < max_depth:
          queue.append((inner_group, depth + 1, stage_piped, pipeline_reason))
          continue

        stage_reason = extract_limit_reason(stage) or pipeline_reason

        if depth < max_depth:
          for subst in _extract_command_substitutions(stage):
            queue.append((subst, depth + 1, False, stage_reason))

        yield stage, stage_piped, stage_reason

        if depth < max_depth:
          for tokens in _tokenize_subcommand(stage):
            exe, rem = _unwrap_command_tokens(tokens)
            if exe == "SHELL_C" and rem:
              queue.append((rem[0], depth + 1, stage_piped, stage_reason))


def _classify_query_cli(
    base_exe: str, rem: Sequence[str], preview: str, limit_reason: str
) -> Optional[OutputLimitVerdict]:
  """Detects arbitrary limit flags on forge and cloud query CLIs."""
  if base_exe == "gh":
    positionals: List[str] = []
    saw_short_l = False
    i = 0
    n = len(rem)
    while i < n:
      tok = rem[i]
      if tok == "--":
        break
      if tok == "--limit" or tok.startswith("--limit="):
        return OutputLimitVerdict(
            decision="deny",
            rule="query_cli_limit",
            detail="gh --limit",
            command_preview=preview,
            limit_reason=limit_reason,
        )
      if tok == "-L":
        saw_short_l = True
        i += 2
        continue
      if tok.startswith("-L") and len(tok) > 2:
        saw_short_l = True
        i += 1
        continue
      subcmd = positionals[0] if positionals else ""
      subcmd_val_flags = _GH_SUBCOMMAND_VALUE_FLAGS.get(subcmd, frozenset())
      if tok in _GH_COMMON_VALUE_FLAGS or tok in subcmd_val_flags:
        i += 2
        continue
      if tok.startswith("-"):
        i += 1
        continue
      positionals.append(tok.lower())
      i += 1
    if saw_short_l and any(p in _GH_LIMIT_SUBCOMMANDS for p in positionals[:3]):
      return OutputLimitVerdict(
          decision="deny",
          rule="query_cli_limit",
          detail="gh -L",
          command_preview=preview,
          limit_reason=limit_reason,
      )
    return None

  if base_exe == "glab":
    for tok in rem:
      if tok == "--":
        break
      if (
          tok in ("--limit", "--per-page", "-P")
          or tok.startswith("--limit=")
          or tok.startswith("--per-page=")
          or (tok.startswith("-P") and len(tok) > 2 and tok[2:].isdigit())
      ):
        flag_name = "-P" if tok.startswith("-P") else tok.split("=", 1)[0]
        return OutputLimitVerdict(
            decision="deny",
            rule="query_cli_limit",
            detail=f"glab {flag_name}",
            command_preview=preview,
            limit_reason=limit_reason,
        )
    return None

  if base_exe in ("gcloud", "tea"):
    for tok in rem:
      if tok == "--":
        break
      if tok == "--limit" or tok.startswith("--limit="):
        return OutputLimitVerdict(
            decision="deny",
            rule="query_cli_limit",
            detail=f"{base_exe} --limit",
            command_preview=preview,
            limit_reason=limit_reason,
        )
    return None

  if base_exe == "aws":
    for tok in rem:
      if tok == "--":
        break
      if tok == "--max-items" or tok.startswith("--max-items="):
        return OutputLimitVerdict(
            decision="deny",
            rule="query_cli_limit",
            detail="aws --max-items",
            command_preview=preview,
            limit_reason=limit_reason,
        )
    return None

  return None


def _is_non_truncating_tail_skip(rem: Sequence[str]) -> bool:
  """Returns True only when ``tail`` skips leading header lines via ``+K``."""
  saw_plus_line_skip = False
  i = 0
  n = len(rem)
  while i < n:
    tok = rem[i]
    if tok == "--":
      break
    if (
        tok in ("-c", "--bytes")
        or tok.startswith("--bytes=")
        or (tok.startswith("-c") and len(tok) > 2)
    ):
      return False
    if tok == "-n":
      if i + 1 >= n or not _PLUS_OFFSET_RE.fullmatch(rem[i + 1]):
        return False
      saw_plus_line_skip = True
      i += 2
      continue
    if tok.startswith("-n") and len(tok) > 2:
      if not _PLUS_OFFSET_RE.fullmatch(tok.removeprefix("-n")):
        return False
      saw_plus_line_skip = True
      i += 1
      continue
    if tok == "--lines":
      if i + 1 >= n or not _PLUS_OFFSET_RE.fullmatch(rem[i + 1]):
        return False
      saw_plus_line_skip = True
      i += 2
      continue
    if tok.startswith("--lines="):
      if not _PLUS_OFFSET_RE.fullmatch(tok.removeprefix("--lines=")):
        return False
      saw_plus_line_skip = True
      i += 1
      continue
    if _PLUS_OFFSET_RE.fullmatch(tok):
      saw_plus_line_skip = True
      i += 1
      continue
    if _NUMERIC_SHORT_FLAG_RE.fullmatch(tok):
      return False
    i += 1
  return saw_plus_line_skip


def _classify_pipeline_truncation(
    base_exe: str,
    rem: Sequence[str],
    is_piped: bool,
    preview: str,
    limit_reason: str,
) -> Optional[OutputLimitVerdict]:
  """Detects ``| head`` and ``| tail`` truncation stages in pipelines."""
  if not is_piped:
    return None
  if base_exe == "head":
    return OutputLimitVerdict(
        decision="deny",
        rule="pipeline_truncation",
        detail="| head",
        command_preview=preview,
        limit_reason=limit_reason,
    )
  if base_exe == "tail":
    if _is_non_truncating_tail_skip(rem):
      return None
    return OutputLimitVerdict(
        decision="deny",
        rule="pipeline_truncation",
        detail="| tail",
        command_preview=preview,
        limit_reason=limit_reason,
    )
  return None


def _classify_git_count_limit(
    base_exe: str, rem: Sequence[str], preview: str, limit_reason: str
) -> Optional[OutputLimitVerdict]:
  """Detects unapproved count caps on ``git log``, ``rev-list``, and ``shortlog``."""
  if base_exe != "git":
    return None
  subcmd, sub_args, _ = _parse_git_subcommand(rem)
  if subcmd not in ("log", "rev-list", "shortlog"):
    return None
  i = 0
  n = len(sub_args)
  while i < n:
    tok = sub_args[i]
    if tok == "--":
      break
    if tok == "--max-count" or tok.startswith("--max-count="):
      return OutputLimitVerdict(
          decision="deny",
          rule="git_count_limit",
          detail=f"git {subcmd} --max-count",
          command_preview=preview,
          limit_reason=limit_reason,
      )
    if _NUMERIC_SHORT_FLAG_RE.fullmatch(tok):
      return OutputLimitVerdict(
          decision="deny",
          rule="git_count_limit",
          detail=f"git {subcmd} {tok}",
          command_preview=preview,
          limit_reason=limit_reason,
      )
    if subcmd in ("log", "rev-list"):
      if tok == "-n" or (
          tok.startswith("-n") and len(tok) > 2 and tok[2:].isdigit()
      ):
        return OutputLimitVerdict(
            decision="deny",
            rule="git_count_limit",
            detail=f"git {subcmd} -n",
            command_preview=preview,
            limit_reason=limit_reason,
        )
    if tok in _GIT_LOG_VALUE_FLAGS:
      i += 2
      continue
    i += 1
  return None


def _strip_sql_literals_and_comments(sql: str) -> str:
  """Replaces SQL string literals and comments with spaces to avoid false matches."""
  out: List[str] = []
  i = 0
  n = len(sql)
  while i < n:
    ch = sql[i]
    if ch in ("'", '"'):
      quote = ch
      out.append(" ")
      i += 1
      while i < n:
        if sql[i] == quote:
          if i + 1 < n and sql[i + 1] == quote:
            i += 2
            continue
          i += 1
          break
        if sql[i] == "\\" and i + 1 < n:
          i += 2
          continue
        i += 1
      continue
    if sql[i : i + 2] == "--":
      out.append(" ")
      i += 2
      while i < n and sql[i] != "\n":
        i += 1
      continue
    if sql[i : i + 2] == "/*":
      out.append(" ")
      i += 2
      while i < n and sql[i : i + 2] != "*/":
        i += 1
      i += 2
      continue
    out.append(ch)
    i += 1
  return "".join(out)


def _extract_inline_sql_queries(base_exe: str, rem: Sequence[str]) -> List[str]:
  """Extracts inline SQL query arguments passed to database CLI tools."""
  queries: List[str] = []
  positionals: List[str] = []
  inline_flags = _SQL_INLINE_VALUE_FLAGS_BY_EXE.get(base_exe, frozenset())
  eq_prefixes = _SQL_INLINE_EQ_PREFIXES_BY_EXE.get(base_exe, ())
  attached_prefixes = _SQL_INLINE_ATTACHED_PREFIXES_BY_EXE.get(base_exe, ())
  bundled_spec = _SQL_BUNDLED_INLINE_SHORT_FLAGS_BY_EXE.get(base_exe)
  other_val_flags = _SQL_OTHER_VALUE_FLAGS_BY_EXE.get(base_exe, frozenset())

  i = 0
  n = len(rem)
  while i < n:
    tok = rem[i]
    if tok == "--":
      positionals.extend(rem[i + 1 :])
      break
    if tok in inline_flags:
      if i + 1 < n:
        queries.append(rem[i + 1])
      i += 2
      continue
    matched_eq = False
    for prefix in eq_prefixes:
      if tok.startswith(prefix):
        queries.append(tok.removeprefix(prefix))
        matched_eq = True
        break
    if matched_eq:
      i += 1
      continue
    if tok in other_val_flags:
      i += 2
      continue
    if bundled_spec is not None and tok.startswith("-") and not tok.startswith("--") and len(tok) > 2:
      sql_char, allowed_bools = bundled_spec
      if tok[-1] == sql_char and all(ch in allowed_bools for ch in tok[1:-1]):
        if i + 1 < n:
          queries.append(rem[i + 1])
        i += 2
        continue
    if attached_prefixes and any(
        tok.startswith(p) and len(tok) > len(p) for p in attached_prefixes
    ):
      for p in attached_prefixes:
        if tok.startswith(p) and len(tok) > len(p):
          queries.append(tok[len(p) :])
          break
      i += 1
      continue
    if tok.startswith("-"):
      i += 1
      continue
    positionals.append(tok)
    i += 1

  if base_exe in ("sqlite3", "duckdb") and len(positionals) >= 2:
    for pos_sql in positionals[1:]:
      if not pos_sql.strip().startswith("."):
        queries.append(pos_sql)
  return queries


def _classify_sql_cli_limit(
    base_exe: str, rem: Sequence[str], preview: str, limit_reason: str
) -> Optional[OutputLimitVerdict]:
  """Detects inline SQL ``LIMIT``, ``FETCH FIRST``, or ``TOP`` on DB CLI tools."""
  if base_exe not in _SQL_CLI_EXECUTABLES:
    return None
  for raw_sql in _extract_inline_sql_queries(base_exe, rem):
    scrubbed = _strip_sql_literals_and_comments(raw_sql)
    if _SQL_SELECT_RE.search(scrubbed) and _SQL_LIMIT_CLAUSE_RE.search(
        scrubbed
    ):
      return OutputLimitVerdict(
          decision="deny",
          rule="sql_cli_limit",
          detail=f"{base_exe} SQL LIMIT",
          command_preview=preview,
          limit_reason=limit_reason,
      )
  return None


def classify_output_limit_command(cmd: str) -> OutputLimitVerdict:
  """Classifies a shell command for arbitrary output-limit or truncation flags.

  Inspects top-level pipelines, command chains, wrapped subshells, brace
  groups, command substitutions, and ``sh -c``/``bash -c``/``eval`` payloads.
  If multiple command list items violate, any unreasoned violation takes
  precedence over a reasoned violation to prevent compound piggybacking.

  Args:
    cmd: Raw shell command string.

  Returns:
    Immutable ``OutputLimitVerdict`` with ``decision="deny"`` on violation or
    ``decision="allow"`` when safe.
  """
  if not cmd or not isinstance(cmd, str):
    return _ALLOW_VERDICT

  first_reasoned_violation: Optional[OutputLimitVerdict] = None
  for stage, is_piped, stage_reason in _iter_pipeline_stages(cmd):
    preview = " ".join(stage.split())[:120]
    for tokens in _tokenize_subcommand(stage):
      exe, rem = _unwrap_command_tokens(tokens)
      if not exe or exe == "SHELL_C":
        continue
      base_exe = os.path.basename(exe).lower()
      for verdict in (
          _classify_pipeline_truncation(
              base_exe, rem, is_piped, preview, stage_reason
          ),
          _classify_query_cli(base_exe, rem, preview, stage_reason),
          _classify_git_count_limit(base_exe, rem, preview, stage_reason),
          _classify_sql_cli_limit(base_exe, rem, preview, stage_reason),
      ):
        if verdict is not None:
          if not is_valid_limit_reason(verdict.limit_reason):
            return verdict
          if first_reasoned_violation is None:
            first_reasoned_violation = verdict

  if first_reasoned_violation is not None:
    return first_reasoned_violation
  return _ALLOW_VERDICT


def _is_volume_check_command(cmd: str) -> bool:
  """Returns True when a shell command inspects total volume or item counts."""
  if not cmd or not isinstance(cmd, str):
    return False
  for stage, _, _ in _iter_pipeline_stages(cmd):
    for tokens in _tokenize_subcommand(stage):
      exe, rem = _unwrap_command_tokens(tokens)
      if not exe or exe == "SHELL_C":
        continue
      base_exe = os.path.basename(exe).lower()
      if base_exe in _VOLUME_CHECK_EXES:
        return True
      if base_exe == "git":
        subcmd, sub_args, _ = _parse_git_subcommand(rem)
        if subcmd == "rev-list" and "--count" in sub_args:
          return True
      if base_exe in _SQL_CLI_EXECUTABLES:
        for raw_sql in _extract_inline_sql_queries(base_exe, rem):
          scrubbed = _strip_sql_literals_and_comments(raw_sql)
          if _SQL_COUNT_RE.search(scrubbed):
            return True
  return False


def _is_denied_tool_output(text: str) -> bool:
  """Returns True when a tool result step text represents a PreToolUse denial."""
  stripped = text.strip()
  return (
      stripped.startswith("BLOCKED:")
      or '"decision": "deny"' in stripped
      or "[SCAR-ID:" in stripped
  )


def _is_scar_tool_16_bump_output(text: str) -> bool:
  """Returns True when a tool result step is a genuine SCAR-TOOL-0016 denial."""
  return "[SCAR-ID: TOOL-0016]" in text and VIOLATION_CODE in text


def has_turn_local_speed_bump_or_volume_check(transcript_path: str) -> bool:
  """Returns True when the current turn already experienced a bump or volume check.

  Scans only steps emitted after the latest explicit human ``USER_INPUT`` step
  to prevent lazy pre-attachment of ``MAKEFLOW_LIMIT_REASON`` on fresh turns
  in unattended ``"reason"`` mode.

  Args:
    transcript_path: Path to the active conversation transcript JSONL file.

  Returns:
    True if a ``SCAR-TOOL-0016`` denial or a non-denied volume-measurement shell
    command ran earlier in the current turn; False otherwise.
  """
  if not transcript_path or not isinstance(transcript_path, str):
    return False
  steps = load_transcript_steps(transcript_path)
  if not steps:
    return False

  last_user_idx = -1
  for idx, step in enumerate(steps):
    if is_human_user_input_step(step):
      last_user_idx = idx
  start_idx = last_user_idx + 1 if last_user_idx >= 0 else 0

  n = len(steps)
  pos = start_idx
  while pos < n:
    st = steps[pos]
    if not isinstance(st, dict):
      pos += 1
      continue
    st_type = str(st.get("type") or "").strip()
    if st_type in ("GENERIC", "TOOL_RESULT"):
      raw = _unwrap_json_val(st.get("content"))
      text = raw if isinstance(raw, str) else str(raw or "")
      if _is_scar_tool_16_bump_output(text):
        return True
      pos += 1
      continue

    if _is_planner_response_step(st):
      tool_calls = st.get("tool_calls") or []
      vol_slots = set()
      for slot_idx, tc in enumerate(tool_calls):
        if not isinstance(tc, dict):
          continue
        tc_name = str(_unwrap_json_val(tc.get("name") or "")).strip()
        if tc_name not in _SHELL_TOOL_NAMES:
          continue
        tc_args = _unwrap_json_val(tc.get("args"))
        if not isinstance(tc_args, dict):
          continue
        raw_cmd = str(
            tc_args.get("CommandLine")
            or tc_args.get("command")
            or tc_args.get("cmd")
            or ""
        ).strip()
        if _is_volume_check_command(raw_cmd):
          vol_slots.add(slot_idx)

      if vol_slots:
        resp_idx = 0
        later_pos = pos + 1
        while later_pos < n:
          later_st = steps[later_pos]
          if not isinstance(later_st, dict):
            later_pos += 1
            continue
          if _is_planner_response_step(later_st) or is_human_user_input_step(
              later_st
          ):
            break
          later_type = str(later_st.get("type") or "").strip()
          if later_type in ("GENERIC", "TOOL_RESULT"):
            raw_out = _unwrap_json_val(later_st.get("content"))
            out_text = (
                raw_out if isinstance(raw_out, str) else str(raw_out or "")
            )
            if _is_scar_tool_16_bump_output(out_text):
              return True
            if resp_idx in vol_slots and not _is_denied_tool_output(out_text):
              return True
            resp_idx += 1
          later_pos += 1
    pos += 1

  return False


def format_output_limit_reflex(
    verdict: OutputLimitVerdict, mode: str = DEFAULT_GUARDS_OUTPUT_LIMIT_MODE
) -> str:
  """Formats a SCAR-TOOL-0016 Vector 4 Reflex denial string for PreToolUse and MCP.

  Args:
    verdict: Denied ``OutputLimitVerdict`` instance.
    mode: Active guard mode (``"approve"``, ``"reason"``, or ``"strict"``).

  Returns:
    Formatted Vector 4 Reflex block directing volume triage before limiting.
  """
  eff_mode = (
      mode
      if mode in VALID_GUARDS_OUTPUT_LIMIT_MODES
      else DEFAULT_GUARDS_OUTPUT_LIMIT_MODE
  )
  trigger = (
      f"Unapproved output limit or truncation detected ({verdict.detail}) in"
      f" shell command: {verdict.command_preview}"
  )
  rejected = (
      "Unilaterally appending --limit, -L, | head, | tail, git log"
      " -n/--max-count, or inline SQL LIMIT without checking total volume or"
      " disclosing partial scope."
  )
  if eff_mode == "strict":
    reflex = (
        "Strict mode is active (guards.outputLimitMode='strict'). Remove the"
        " limit flag or SQL LIMIT clause. Count total items first, tighten"
        " targeted filters (for example --search, WHERE, or a commit range),"
        " or interview the user before restricting output."
    )
  elif eff_mode == "reason":
    reflex = (
        "Remove the arbitrary limit flag if total output fits in context."
        " First count total volume (wc -l, ls -lh, SELECT COUNT(*)) or narrow"
        " filters. If a limit is genuinely justified, retry with"
        f" {LIMIT_REASON_ENV_VAR}='<concrete reason, >=15 chars and >=3 words>'"
        " and always disclose exact M of N coverage instead of claiming full"
        " completion."
    )
  else:
    reflex = (
        "Remove the arbitrary limit flag if total output fits in context."
        " First count total volume (wc -l, ls -lh, SELECT COUNT(*)) or narrow"
        " filters. If a limit is genuinely justified, retry with"
        f" {LIMIT_REASON_ENV_VAR}='<concrete reason, >=15 chars and >=3 words>'"
        " to request operator approval, and always disclose exact M of N"
        " coverage instead of claiming full completion."
    )
  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-TOOL-0016",
      violation_code=VIOLATION_CODE,
      trigger=trigger,
      rejected=rejected,
      reflex=reflex,
  )
  return buf.getvalue().strip()


def format_output_limit_force_ask(verdict: OutputLimitVerdict) -> str:
  """Formats a concise human-approval prompt for ``approve`` mode overrides.

  Args:
    verdict: Denied ``OutputLimitVerdict`` carrying a valid ``limit_reason``.

  Returns:
    Human-facing ``force_ask`` prompt showing the rule, command, stated
    rationale, and mandatory partial-coverage disclosure reminder.
  """
  return (
      f"SCAR-TOOL-0016 Output Limit Approval ({verdict.detail}): "
      f"Command: {verdict.command_preview} | "
      f"Agent rationale ({LIMIT_REASON_ENV_VAR}): \"{verdict.limit_reason}\". "
      "Approve only if this limit is justified. If approved, the agent must "
      "report exact M of N coverage and must not claim full completion."
  )


def evaluate_output_limit_safety(
    cmd: str,
    mode: str = DEFAULT_GUARDS_OUTPUT_LIMIT_MODE,
    transcript_path: str = "",
) -> Tuple[str, str]:
  """Evaluates a shell command against SCAR-TOOL-0016 under the active guard mode.

  Args:
    cmd: Raw shell command string to evaluate.
    mode: Active ``guards.outputLimitMode`` (``"approve"``, ``"reason"``, or
      ``"strict"``). Invalid values fall back safely to ``"approve"``.
    transcript_path: Optional conversation transcript JSONL path used in
      ``"reason"`` mode to require a turn-local speed bump or volume check.

  Returns:
    Tuple of ``(decision, reason)`` where ``decision`` is ``"allow"``,
    ``"deny"``, or ``"force_ask"``.
  """
  verdict = classify_output_limit_command(cmd)
  if verdict.decision == "allow":
    return "allow", ""

  eff_mode = (
      mode.strip().lower()
      if isinstance(mode, str)
      and mode.strip().lower() in VALID_GUARDS_OUTPUT_LIMIT_MODES
      else DEFAULT_GUARDS_OUTPUT_LIMIT_MODE
  )
  if eff_mode == "strict":
    return "deny", format_output_limit_reflex(verdict, mode="strict")

  if not is_valid_limit_reason(verdict.limit_reason):
    return "deny", format_output_limit_reflex(verdict, mode=eff_mode)

  if eff_mode == "approve":
    return "force_ask", format_output_limit_force_ask(verdict)

  if transcript_path and not has_turn_local_speed_bump_or_volume_check(
      transcript_path
  ):
    return "deny", format_output_limit_reflex(verdict, mode="reason")

  return "allow", ""

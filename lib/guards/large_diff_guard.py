"""Deterministic PreToolUse and MCP guard for large unscoped git diff calls (GH-909).

Intercepts oversized unscoped ``git diff`` commands (including unscoped
``--diff-filter`` calls and canonical Target 40 ``$(git merge-base ...)`` /
``$APPROVED_TREE`` shell forms) and oversized multi-file path-scoped diffs
before output overflows into truncated tool step files. Metadata-only flags
(``--stat``, ``--numstat``, ``--shortstat``, ``--summary``, ``--name-only``,
``--name-status``, ``--check``) and single-file path-scoped diffs remain
allowed.
"""

from dataclasses import dataclass
import io
import os
import re
import subprocess
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from lib.config.defaults import (
    DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES,
    GUARDS_LARGE_DIFF_MAX_LINES_ENV_VAR,
)
from lib.guards.shell_safety import (
    ENV_ASSIGN_RE,
    GIT_GLOBAL_VALUE_FLAGS,
    SHELL_KEYWORDS,
    _preprocess_shell,
    _split_shell_subcommands,
    _strip_line_continuations,
    _strip_shell_redirections,
    _unwrap_command_tokens,
)
from lib.reflex import emit_reflex

VIOLATION_CODE = "LARGE_UNSCOPED_GIT_DIFF_BLOCKED"
_MAX_EXPANSION_DEPTH = 3
_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_SIMPLE_VAR_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)$")
_BRACED_VAR_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
_ASSIGN_PREFIX_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)

_METADATA_ONLY_FLAGS = frozenset({
    "--stat",
    "--numstat",
    "--shortstat",
    "--summary",
    "--name-only",
    "--name-status",
    "--check",
    "--dirstat",
    "--raw",
    "-s",
    "--no-patch",
})
_METADATA_ONLY_PREFIXES = ("--stat=", "--dirstat=")

_PATCH_FORCING_FLAGS = frozenset({
    "-p",
    "--patch",
    "-u",
    "--patch-with-stat",
    "--patch-with-raw",
})

_DIFF_FILTER_VAL_RE = re.compile(r"^[A-Za-z*]+$")

_PRESERVED_BOOL_FLAGS = frozenset({
    "--cached",
    "--staged",
    "-R",
    "--no-renames",
    "-M",
    "-C",
    "--find-renames",
    "--find-copies",
    "--find-copies-harder",
    "-w",
    "--ignore-all-space",
    "-b",
    "--ignore-space-change",
    "--ignore-space-at-eol",
    "--ignore-blank-lines",
    "--relative",
    "--merge-base",
})

_PRESERVED_VALUE_FLAGS = frozenset({
    "--diff-filter",
    "-S",
    "-G",
})

_PRESERVED_VALUE_PREFIXES = (
    "--diff-filter=",
    "--find-renames=",
    "--find-copies=",
    "--relative=",
    "-M",
    "-C",
    "-S",
    "-G",
)

_SKIP_SEPARATE_VALUE_FLAGS = frozenset({
    "--output",
    "--src-prefix",
    "--dst-prefix",
    "--line-prefix",
    "--ws-error-highlight",
    "--word-diff-regex",
    "--diff-algorithm",
    "--inter-hunk-context",
    "--anchored",
    "--stat-width",
    "--stat-name-width",
    "--stat-count",
    "--stat-graph-width",
    "-O",
    "-l",
})

_SAFE_GIT_GLOBAL_BOOL_FLAGS = frozenset({
    "--no-pager",
    "--paginate",
    "--no-optional-locks",
    "--bare",
    "--literal-pathspecs",
    "--glob-pathspecs",
    "--noglob-pathspecs",
    "--icase-pathspecs",
})

GitRunner = Callable[[str, Sequence[str]], subprocess.CompletedProcess]


@dataclass(frozen=True)
class LargeDiffVerdict:
  """Classification result for a shell command inspected by the large-diff guard.

  Attributes:
    decision: ``"allow"`` or ``"deny"``.
    changed_lines: Measured total added plus deleted lines from ``--numstat``.
    file_count: Measured number of changed files from ``--numstat``.
    max_lines: Active line threshold that was evaluated.
    is_path_scoped: True when the command carried explicit non-trivial pathspecs.
    command_preview: Compact single-line snippet of the matched ``git diff`` call.
  """

  decision: str
  changed_lines: int = 0
  file_count: int = 0
  max_lines: int = DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES
  is_path_scoped: bool = False
  command_preview: str = ""


def _default_git_runner(
    cwd: str, git_args: Sequence[str]
) -> subprocess.CompletedProcess:
  """Runs a read-only Git plumbing command with ``shell=False``."""
  try:
    return subprocess.run(
        ["git", *git_args],
        cwd=cwd,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=5,
    )
  except (OSError, subprocess.SubprocessError) as exc:
    return subprocess.CompletedProcess(
        args=["git", *git_args],
        returncode=128,
        stdout="",
        stderr=str(exc),
    )


def _preview_command(subcmd: str, max_chars: int = 96) -> str:
  """Builds a single-line preview of a matched git diff command."""
  collapsed = " ".join(subcmd.split())
  if len(collapsed) <= max_chars:
    return collapsed
  return collapsed[: max_chars - 3].rstrip() + "..."


def _tokenize_preserving_substitutions(seg: str) -> List[str]:
  """Splits a shell segment into words while keeping ``$(...)`` and backticks intact.

  Unlike ``shlex.split``, unquoted command substitutions such as
  ``$(git merge-base HEAD origin/main)`` stay intact as one token so Target 40
  shell forms resolve cleanly without invoking a shell.
  """
  cleaned = _strip_line_continuations(seg).strip()
  if not cleaned:
    return []

  tokens: List[str] = []
  buf: List[str] = []
  in_token = False
  quote: Optional[str] = None
  i = 0
  n = len(cleaned)

  while i < n:
    ch = cleaned[i]
    if quote == "'":
      if ch == "'":
        quote = None
      else:
        buf.append(ch)
      i += 1
      continue

    if quote == '"':
      if ch == "\\" and i + 1 < n and cleaned[i + 1] in ('"', "\\", "$", "`"):
        buf.append(cleaned[i + 1])
        i += 2
        continue
      if ch == '"':
        quote = None
        i += 1
        continue
      if ch == "$" and i + 1 < n and cleaned[i + 1] == "(":
        end_idx = _scan_command_subst(cleaned, i)
        buf.append(cleaned[i:end_idx])
        i = end_idx
        continue
      if ch == "`":
        end_idx = _scan_backtick_subst(cleaned, i)
        buf.append(cleaned[i:end_idx])
        i = end_idx
        continue
      buf.append(ch)
      i += 1
      continue

    if ch in (" ", "\t", "\r", "\n"):
      if in_token:
        tokens.append("".join(buf))
        buf = []
        in_token = False
      i += 1
      continue

    in_token = True
    if ch == "\\" and i + 1 < n:
      buf.append(cleaned[i + 1])
      i += 2
      continue
    if ch in ("'", '"'):
      quote = ch
      i += 1
      continue
    if ch == "$" and i + 1 < n and cleaned[i + 1] == "(":
      end_idx = _scan_command_subst(cleaned, i)
      buf.append(cleaned[i:end_idx])
      i = end_idx
      continue
    if ch == "`":
      end_idx = _scan_backtick_subst(cleaned, i)
      buf.append(cleaned[i:end_idx])
      i = end_idx
      continue
    buf.append(ch)
    i += 1

  if in_token:
    tokens.append("".join(buf))
  return tokens


def _scan_command_subst(text: str, start: int) -> int:
  """Returns the exclusive end index of a balanced ``$(...)`` span at ``start``."""
  depth = 1
  i = start + 2
  n = len(text)
  quote: Optional[str] = None
  while i < n and depth > 0:
    ch = text[i]
    if quote == "'":
      if ch == "'":
        quote = None
      i += 1
      continue
    if quote == '"':
      if ch == "\\" and i + 1 < n:
        i += 2
        continue
      if ch == '"':
        quote = None
      i += 1
      continue
    if ch == "\\" and i + 1 < n:
      i += 2
      continue
    if ch in ("'", '"'):
      quote = ch
      i += 1
      continue
    if ch == "$" and i + 1 < n and text[i + 1] == "(":
      depth += 1
      i += 2
      continue
    if ch == "(":
      depth += 1
    elif ch == ")":
      depth -= 1
    i += 1
  return i


def _scan_backtick_subst(text: str, start: int) -> int:
  """Returns the exclusive end index of a `` `...` `` span starting at ``start``."""
  i = start + 1
  n = len(text)
  while i < n:
    ch = text[i]
    if ch == "\\" and i + 1 < n:
      i += 2
      continue
    i += 1
    if ch == "`":
      break
  return i


def _read_approved_tree_file(
    path_hint: str, repo_dir: str, state_dir: Optional[str]
) -> Optional[str]:
  """Reads a hex Git tree SHA from an approved_tree.txt file path safely."""
  candidates: List[str] = []
  cleaned = path_hint.strip()
  if cleaned:
    if os.path.isabs(cleaned):
      candidates.append(cleaned)
    else:
      if repo_dir:
        candidates.append(os.path.join(repo_dir, cleaned))
      if state_dir and os.path.basename(cleaned) == "approved_tree.txt":
        candidates.append(os.path.join(state_dir, "approved_tree.txt"))
  else:
    if state_dir:
      candidates.append(os.path.join(state_dir, "approved_tree.txt"))
    if repo_dir:
      candidates.append(
          os.path.join(repo_dir, ".workflow", "state", "approved_tree.txt")
      )

  for cand in candidates:
    if not cand or not os.path.isfile(cand):
      continue
    try:
      if os.path.getsize(cand) > 256:
        continue
      with open(cand, "r", encoding="utf-8", errors="replace") as fh:
        raw = fh.read().strip()
    except OSError:
      continue
    if _HEX_SHA_RE.match(raw):
      return raw
  return None


def _resolve_read_only_substitution(
    expr: str,
    repo_dir: str,
    state_dir: Optional[str],
    shell_vars: Mapping[str, str],
    git_runner: GitRunner,
) -> Optional[str]:
  """Resolves safe read-only command substitutions without invoking a shell.

  Supports:
  - ``$(cat <approved_tree_file>)`` and ``$(< <approved_tree_file>)``
  - ``$(git merge-base <rev1> <rev2> ...)``
  - ``$(git rev-parse [--verify] <rev>)``

  Rejects option-like operands (``SCAR-LANG-PYTHON-SYS-0002``) and any other
  command without executing it.
  """
  inner = expr.strip()
  if inner.startswith("$(") and inner.endswith(")"):
    body = inner[2:-1].strip()
  elif inner.startswith("`") and inner.endswith("`") and len(inner) >= 2:
    body = inner[1:-1].strip()
  else:
    return None
  if not body:
    return None

  if body.startswith("<"):
    target_file = body[1:].strip().strip("'\"")
    return _read_approved_tree_file(target_file, repo_dir, state_dir)

  toks = _tokenize_preserving_substitutions(body)
  if not toks:
    return None
  exe, rem = _unwrap_command_tokens(toks)
  if exe == "cat" and len(rem) == 1 and not rem[0].startswith("-"):
    return _read_approved_tree_file(rem[0], repo_dir, state_dir)

  if exe != "git":
    return None

  subcmd, subargs, sub_cwd = _extract_git_subcommand_and_cwd(rem, repo_dir)
  if not sub_cwd or not os.path.isdir(sub_cwd):
    return None

  if subcmd == "merge-base":
    resolved_revs: List[str] = []
    for arg in subargs:
      val = _resolve_token_value(arg, sub_cwd, state_dir, shell_vars, git_runner)
      if not val or val.startswith("-"):
        return None
      resolved_revs.append(val)
    if len(resolved_revs) < 2:
      return None
    proc = git_runner(
        sub_cwd, ["--no-optional-locks", "merge-base", *resolved_revs]
    )
    if proc.returncode != 0:
      return None
    sha = (proc.stdout or "").strip().splitlines()[0].strip() if proc.stdout else ""
    return sha if _HEX_SHA_RE.match(sha) else None

  if subcmd == "rev-parse":
    args_iter = list(subargs)
    if args_iter and args_iter[0] == "--verify":
      args_iter = args_iter[1:]
    if len(args_iter) != 1:
      return None
    val = _resolve_token_value(
        args_iter[0], sub_cwd, state_dir, shell_vars, git_runner
    )
    if not val or val.startswith("-"):
      return None
    proc = git_runner(
        sub_cwd, ["--no-optional-locks", "rev-parse", "--verify", val]
    )
    if proc.returncode != 0:
      return None
    sha = (proc.stdout or "").strip().splitlines()[0].strip() if proc.stdout else ""
    return sha if _HEX_SHA_RE.match(sha) else None

  return None


def _strip_outer_redirections(seg: str) -> str:
  """Strips outer shell redirections while preserving ``$(< file)`` substitutions."""
  placeholders: List[Tuple[str, str]] = []
  out: List[str] = []
  quote: Optional[str] = None
  i = 0
  n = len(seg)
  while i < n:
    ch = seg[i]
    if quote == "'":
      out.append(ch)
      if ch == "'":
        quote = None
      i += 1
      continue
    if quote == '"':
      if ch == "\\" and i + 1 < n:
        out.append(seg[i : i + 2])
        i += 2
        continue
      if ch == '"':
        quote = None
        out.append(ch)
        i += 1
        continue
      if ch == "$" and i + 1 < n and seg[i + 1] == "(":
        end_idx = _scan_command_subst(seg, i)
        key = f"__MF_SUBST_{len(placeholders)}__"
        placeholders.append((key, seg[i:end_idx]))
        out.append(key)
        i = end_idx
        continue
      if ch == "`":
        end_idx = _scan_backtick_subst(seg, i)
        key = f"__MF_SUBST_{len(placeholders)}__"
        placeholders.append((key, seg[i:end_idx]))
        out.append(key)
        i = end_idx
        continue
      out.append(ch)
      i += 1
      continue
    if ch == "\\" and i + 1 < n:
      out.append(seg[i : i + 2])
      i += 2
      continue
    if ch in ("'", '"'):
      quote = ch
      out.append(ch)
      i += 1
      continue
    if ch == "$" and i + 1 < n and seg[i + 1] == "(":
      end_idx = _scan_command_subst(seg, i)
      key = f"__MF_SUBST_{len(placeholders)}__"
      placeholders.append((key, seg[i:end_idx]))
      out.append(key)
      i = end_idx
      continue
    if ch == "`":
      end_idx = _scan_backtick_subst(seg, i)
      key = f"__MF_SUBST_{len(placeholders)}__"
      placeholders.append((key, seg[i:end_idx]))
      out.append(key)
      i = end_idx
      continue
    out.append(ch)
    i += 1

  stripped = _strip_shell_redirections("".join(out))
  for key, original in placeholders:
    stripped = stripped.replace(key, original)
  return stripped


def _split_top_level_range(tok: str) -> Optional[Tuple[str, str, str]]:
  """Splits a ``..`` or ``...`` Git revision range outside command substitutions."""
  i = 0
  n = len(tok)
  while i < n:
    ch = tok[i]
    if ch == "$" and i + 1 < n and tok[i + 1] == "(":
      i = _scan_command_subst(tok, i)
      continue
    if ch == "`":
      i = _scan_backtick_subst(tok, i)
      continue
    if ch == "." and i + 1 < n and tok[i + 1] == ".":
      sep = "..." if (i + 2 < n and tok[i + 2] == ".") else ".."
      return tok[:i], sep, tok[i + len(sep) :]
    i += 1
  return None


def _resolve_token_value(
    raw_token: str,
    repo_dir: str,
    state_dir: Optional[str],
    shell_vars: Mapping[str, str],
    git_runner: GitRunner,
) -> Optional[str]:
  """Resolves variable references, substitutions, and ``..``/``...`` ranges safely."""
  tok = raw_token.strip()
  if not tok:
    return ""

  if tok.startswith("$(") and _scan_command_subst(tok, 0) == len(tok):
    return _resolve_read_only_substitution(
        tok, repo_dir, state_dir, shell_vars, git_runner
    )
  if tok.startswith("`") and len(tok) >= 2 and _scan_backtick_subst(tok, 0) == len(tok):
    return _resolve_read_only_substitution(
        tok, repo_dir, state_dir, shell_vars, git_runner
    )

  range_parts = _split_top_level_range(tok)
  if range_parts is not None:
    left_raw, sep, right_raw = range_parts
    left_val = ""
    if left_raw:
      resolved_left = _resolve_token_value(
          left_raw, repo_dir, state_dir, shell_vars, git_runner
      )
      if not resolved_left or resolved_left.startswith("-"):
        return None
      left_val = resolved_left
    right_val = ""
    if right_raw:
      resolved_right = _resolve_token_value(
          right_raw, repo_dir, state_dir, shell_vars, git_runner
      )
      if not resolved_right or resolved_right.startswith("-"):
        return None
      right_val = resolved_right
    return f"{left_val}{sep}{right_val}"

  var_match = _SIMPLE_VAR_RE.match(tok) or _BRACED_VAR_RE.match(tok)
  if var_match:
    var_name = var_match.group(1)
    if var_name in shell_vars:
      return shell_vars[var_name]
    if var_name == "APPROVED_TREE":
      return _read_approved_tree_file("", repo_dir, state_dir)
    return None

  if "$(" in tok or "`" in tok or "$" in tok:
    return None
  return tok


def _extract_git_subcommand_and_cwd(
    git_args: Sequence[str], base_cwd: str
) -> Tuple[Optional[str], List[str], str]:
  """Strips global Git flags, tracking ``-C <dir>``, and returns ``(subcmd, args, cwd)``."""
  idx = 0
  n = len(git_args)
  eff_cwd = base_cwd
  while idx < n:
    tok = git_args[idx]
    if tok == "--":
      if idx + 1 < n:
        return git_args[idx + 1], list(git_args[idx + 2 :]), eff_cwd
      return None, [], eff_cwd
    if tok == "-C":
      if idx + 1 < n:
        target = git_args[idx + 1]
        eff_cwd = (
            os.path.abspath(target)
            if os.path.isabs(target)
            else os.path.abspath(os.path.join(eff_cwd, target))
            if eff_cwd
            else os.path.abspath(target)
        )
      idx += 2
      continue
    if tok.startswith("-C") and len(tok) > 2:
      target = tok[2:]
      eff_cwd = (
          os.path.abspath(target)
          if os.path.isabs(target)
          else os.path.abspath(os.path.join(eff_cwd, target))
          if eff_cwd
          else os.path.abspath(target)
      )
      idx += 1
      continue
    if tok == "-c":
      idx += 2
      continue
    if tok.startswith("-c") and len(tok) > 2:
      idx += 1
      continue
    if tok in GIT_GLOBAL_VALUE_FLAGS:
      idx += 2
      continue
    if any(tok.startswith(flag + "=") for flag in GIT_GLOBAL_VALUE_FLAGS):
      idx += 1
      continue
    if tok in _SAFE_GIT_GLOBAL_BOOL_FLAGS or tok.startswith("-"):
      idx += 1
      continue
    return tok, list(git_args[idx + 1 :]), eff_cwd
  return None, [], eff_cwd


def _is_nontrivial_pathspec(pathspec: str) -> bool:
  """Returns True when ``pathspec`` restricts the diff to a specific path."""
  cleaned = pathspec.strip().replace("\\", "/")
  while cleaned.startswith("./"):
    cleaned = cleaned[2:]
  cleaned = cleaned.rstrip("/")
  return cleaned not in ("", ".", ":/", ":(top)", "*")


def _is_git_object_or_range(
    tok: str, repo_dir: str, git_runner: GitRunner
) -> bool:
  """Returns True if ``tok`` is a Git revision range or valid Git object."""
  if ".." in tok or tok in ("HEAD", "@") or _HEX_SHA_RE.match(tok):
    return True
  if tok.startswith("-"):
    return False
  proc = git_runner(
      repo_dir,
      ["--no-optional-locks", "rev-parse", "--verify", "--quiet", f"{tok}^{{object}}"],
  )
  return proc.returncode == 0


def _parse_numstat_output(stdout: str) -> Optional[Tuple[int, int]]:
  """Parses ``git diff --numstat`` stdout into ``(file_count, changed_lines)``."""
  file_count = 0
  changed_lines = 0
  for raw_line in (stdout or "").splitlines():
    if not raw_line.strip():
      continue
    parts = raw_line.split("\t", 2)
    if len(parts) < 3:
      continue
    added_s, deleted_s = parts[0].strip(), parts[1].strip()
    file_count += 1
    if added_s == "-" or deleted_s == "-":
      continue
    try:
      added = int(added_s)
      deleted = int(deleted_s)
    except ValueError:
      return None
    if added < 0 or deleted < 0:
      return None
    changed_lines += added + deleted
  return file_count, changed_lines


def _evaluate_git_diff_args(
    diff_args: Sequence[str],
    repo_dir: str,
    state_dir: Optional[str],
    shell_vars: Mapping[str, str],
    max_lines: int,
    git_runner: GitRunner,
    preview: str,
) -> Optional[LargeDiffVerdict]:
  """Inspects one ``git diff`` invocation and returns a deny verdict if oversized."""
  if not repo_dir or not os.path.isdir(repo_dir):
    return None

  has_metadata_flag = False
  has_patch_forcing_flag = False
  has_double_dash = False
  preserved_flags: List[str] = []
  pre_dd_positionals: List[str] = []
  post_dd_paths: List[str] = []

  i = 0
  n = len(diff_args)
  while i < n:
    tok = diff_args[i]
    if tok == "--":
      has_double_dash = True
      post_dd_paths.extend(diff_args[i + 1 :])
      break
    if tok == "--no-index":
      return None
    if tok in _METADATA_ONLY_FLAGS or any(
        tok.startswith(pref) for pref in _METADATA_ONLY_PREFIXES
    ):
      has_metadata_flag = True
      i += 1
      continue
    if tok in _PATCH_FORCING_FLAGS:
      has_patch_forcing_flag = True
      i += 1
      continue
    if tok in _PRESERVED_VALUE_FLAGS:
      if i + 1 < n:
        next_val = diff_args[i + 1]
        if tok == "--diff-filter":
          if not next_val.startswith("-") and _DIFF_FILTER_VAL_RE.match(next_val):
            preserved_flags.append(f"--diff-filter={next_val}")
            i += 2
          else:
            i += 1
        else:
          preserved_flags.append(f"{tok}{next_val}")
          i += 2
      else:
        i += 1
      continue
    if any(tok.startswith(pref) for pref in _PRESERVED_VALUE_PREFIXES):
      if tok.startswith("--diff-filter="):
        fval = tok.split("=", 1)[1]
        if _DIFF_FILTER_VAL_RE.match(fval):
          preserved_flags.append(tok)
      else:
        preserved_flags.append(tok)
      i += 1
      continue
    if tok in _PRESERVED_BOOL_FLAGS:
      preserved_flags.append(tok)
      i += 1
      continue
    if tok in _SKIP_SEPARATE_VALUE_FLAGS:
      i += 2
      continue
    if tok.startswith("-"):
      # Combined short flags such as -pu force patch output.
      if not tok.startswith("--") and len(tok) > 1 and any(
          ch in ("p", "u") for ch in tok[1:]
      ):
        has_patch_forcing_flag = True
      i += 1
      continue
    pre_dd_positionals.append(tok)
    i += 1

  if has_metadata_flag and not has_patch_forcing_flag:
    return None

  resolved_pre: List[str] = []
  for raw_tok in pre_dd_positionals:
    val = _resolve_token_value(
        raw_tok, repo_dir, state_dir, shell_vars, git_runner
    )
    if val is None or not val or val.startswith("-"):
      return None
    resolved_pre.append(val)

  resolved_post: List[str] = []
  for raw_path in post_dd_paths:
    val = _resolve_token_value(
        raw_path, repo_dir, state_dir, shell_vars, git_runner
    )
    if val is None or not val:
      return None
    resolved_post.append(val)

  rev_args: List[str] = []
  path_args: List[str] = []
  if has_double_dash:
    rev_args = resolved_pre
    path_args = resolved_post
  else:
    in_paths = False
    for tok in resolved_pre:
      if not in_paths and _is_git_object_or_range(tok, repo_dir, git_runner):
        rev_args.append(tok)
      else:
        in_paths = True
        path_args.append(tok)

  is_path_scoped = bool(path_args) and all(
      _is_nontrivial_pathspec(p) for p in path_args
  )

  numstat_argv = [
      "--no-optional-locks",
      "diff",
      "--no-ext-diff",
      "--no-textconv",
      "--numstat",
      *preserved_flags,
      *rev_args,
  ]
  if path_args:
    numstat_argv.append("--")
    numstat_argv.extend(path_args)

  proc = git_runner(repo_dir, numstat_argv)
  if proc.returncode != 0:
    return None

  parsed = _parse_numstat_output(proc.stdout)
  if parsed is None:
    return None
  file_count, changed_lines = parsed

  if changed_lines <= max_lines:
    return LargeDiffVerdict(
        decision="allow",
        changed_lines=changed_lines,
        file_count=file_count,
        max_lines=max_lines,
        is_path_scoped=is_path_scoped,
        command_preview=preview,
    )
  if is_path_scoped and file_count <= 1:
    return LargeDiffVerdict(
        decision="allow",
        changed_lines=changed_lines,
        file_count=file_count,
        max_lines=max_lines,
        is_path_scoped=is_path_scoped,
        command_preview=preview,
    )

  return LargeDiffVerdict(
      decision="deny",
      changed_lines=changed_lines,
      file_count=file_count,
      max_lines=max_lines,
      is_path_scoped=is_path_scoped,
      command_preview=preview,
  )


def _record_shell_assignments(
    tokens: Sequence[str],
    repo_dir: str,
    state_dir: Optional[str],
    shell_vars: Dict[str, str],
    git_runner: GitRunner,
) -> None:
  """Captures leading ``VAR=...`` or ``export VAR=...`` assignments into ``shell_vars``."""
  idx = 0
  if tokens and tokens[0] in ("export", "local", "readonly"):
    idx = 1
  while idx < len(tokens):
    tok = tokens[idx]
    if tok in SHELL_KEYWORDS:
      idx += 1
      continue
    if not ENV_ASSIGN_RE.match(tok):
      break
    match = _ASSIGN_PREFIX_RE.match(tok)
    if match:
      var_name, raw_rhs = match.group(1), match.group(2)
      resolved = _resolve_token_value(
          raw_rhs, repo_dir, state_dir, shell_vars, git_runner
      )
      if resolved is not None:
        shell_vars[var_name] = resolved
    idx += 1


def _normalize_max_lines(max_lines: Any) -> int:
  """Normalizes ``max_lines`` so only integer 0 disables while invalid inputs fall back to 400."""
  if isinstance(max_lines, bool) or not isinstance(max_lines, int):
    return DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES
  if max_lines < 0:
    return DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES
  return max_lines


def classify_large_diff(
    cmd: str,
    *,
    repo_root: Optional[str] = None,
    state_dir: Optional[str] = None,
    max_lines: int = DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES,
    git_runner: Optional[GitRunner] = None,
) -> LargeDiffVerdict:
  """Classifies whether a shell command executes an oversized ``git diff``.

  Args:
    cmd: Raw shell command string to inspect.
    repo_root: Repository or working directory path for Git plumbing checks.
    state_dir: Optional ``.workflow/state`` directory path for ``approved_tree.txt``.
    max_lines: Non-negative changed-line threshold (``0`` disables the guard).
    git_runner: Optional injectable Git runner callable for testing.

  Returns:
    ``LargeDiffVerdict`` with ``decision="allow"`` or ``decision="deny"``.
  """
  eff_max = _normalize_max_lines(max_lines)
  if not cmd or not isinstance(cmd, str) or eff_max == 0:
    return LargeDiffVerdict(decision="allow", max_lines=eff_max)

  runner = git_runner or _default_git_runner
  base_cwd = os.path.abspath(repo_root) if repo_root else ""
  queue: List[Tuple[str, int, str, Dict[str, str]]] = [
      (cmd, 0, base_cwd, {})
  ]
  last_allowed: Optional[LargeDiffVerdict] = None

  while queue:
    raw_current, depth, cur_cwd, cur_vars = queue.pop(0)
    preprocessed = _preprocess_shell(raw_current)
    eff_cwd = cur_cwd
    shell_vars = dict(cur_vars)

    for raw_seg in _split_shell_subcommands(preprocessed):
      seg = _strip_outer_redirections(raw_seg).strip()
      if not seg:
        continue
      tokens = _tokenize_preserving_substitutions(seg)
      if not tokens:
        continue

      _record_shell_assignments(tokens, eff_cwd, state_dir, shell_vars, runner)
      exe, rem = _unwrap_command_tokens(tokens)

      if exe == "SHELL_C" and rem and depth < _MAX_EXPANSION_DEPTH:
        queue.append((rem[0], depth + 1, eff_cwd, dict(shell_vars)))
        continue

      if exe in ("cd", "pushd"):
        pos = [a for a in rem if not a.startswith("-")]
        if pos:
          target = os.path.expanduser(pos[0])
          eff_cwd = (
              os.path.abspath(target)
              if os.path.isabs(target)
              else os.path.abspath(os.path.join(eff_cwd, target))
              if eff_cwd
              else os.path.abspath(target)
          )
        continue

      if exe != "git":
        continue

      subcmd, subargs, git_cwd = _extract_git_subcommand_and_cwd(rem, eff_cwd)
      if subcmd != "diff":
        continue

      verdict = _evaluate_git_diff_args(
          subargs,
          git_cwd,
          state_dir,
          shell_vars,
          eff_max,
          runner,
          preview=_preview_command(seg),
      )
      if verdict is not None:
        if verdict.decision == "deny":
          return verdict
        last_allowed = verdict

  if last_allowed is not None:
    return last_allowed
  return LargeDiffVerdict(decision="allow", max_lines=eff_max)


def format_large_diff_reflex(verdict: LargeDiffVerdict) -> str:
  """Formats a Vector 4 Reflex denial message for an oversized ``git diff`` call.

  Args:
    verdict: Denied ``LargeDiffVerdict`` instance.

  Returns:
    Formatted Vector 4 Reflex string directing ``--stat --summary``,
    path-scoped ``--diff-filter=a -- <paths>``, and ``read_file`` for newly
    added (``A``) files.
  """
  scope_label = (
      "multi-file path-scoped" if verdict.is_path_scoped else "unscoped"
  )
  preview_note = (
      f" Command: '{verdict.command_preview}'." if verdict.command_preview else ""
  )
  trigger = (
      f"Large {scope_label} git diff blocked ({verdict.changed_lines} changed"
      f" lines across {verdict.file_count} file(s), threshold"
      f" {verdict.max_lines}).{preview_note}"
  )
  rejected = (
      "Running monolithic git diff calls that exceed inline output caps and"
      " double-read brand-new files."
  )
  reflex = (
      "Run `git diff --stat --summary` first to inspect per-file line counts"
      " and separate Added (A) files. Inspect non-added changed files in small"
      " groups with `git diff --diff-filter=a -- <path-group>` (keeping D, R,"
      " C, M, and T visible). Read newly added (A) files directly with"
      " `read_file` instead of dumping them through git diff. Adjust"
      " `guards.largeDiffMaxLines` (or set"
      f" {GUARDS_LARGE_DIFF_MAX_LINES_ENV_VAR}=0) to change or disable this cap."
  )
  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-PROC-0105",
      violation_code=VIOLATION_CODE,
      trigger=trigger,
      rejected=rejected,
      reflex=reflex,
  )
  return buf.getvalue().strip()


def _resolve_repo_dir(
    workspace_paths: Optional[Sequence[str]],
    state_dir: Optional[str],
    cwd: Optional[str],
) -> str:
  """Resolves the best-available working directory for Git diff inspection."""
  if isinstance(cwd, str) and cwd.strip() and os.path.isdir(cwd.strip()):
    return os.path.abspath(cwd.strip())
  if workspace_paths:
    for item in workspace_paths:
      if isinstance(item, str) and item.strip() and os.path.isdir(item.strip()):
        return os.path.abspath(item.strip())
  if isinstance(state_dir, str) and state_dir.strip():
    abs_state = os.path.abspath(state_dir.strip())
    if os.path.basename(abs_state) == "state" and os.path.basename(
        os.path.dirname(abs_state)
    ) == ".workflow":
      ws = os.path.dirname(os.path.dirname(abs_state))
      if os.path.isdir(ws):
        return ws
  return ""


def evaluate_large_diff_safety(
    cmd: str,
    *,
    workspace_paths: Optional[Sequence[str]] = None,
    state_dir: Optional[str] = None,
    cwd: Optional[str] = None,
    max_lines: int = DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES,
    git_runner: Optional[GitRunner] = None,
) -> Tuple[str, str]:
  """Evaluates a shell command against the Target 40 large-diff guard.

  Args:
    cmd: Raw shell command string.
    workspace_paths: Optional sequence of workspace root directories.
    state_dir: Optional ``.workflow/state`` directory path.
    cwd: Optional explicit command working directory from the hook payload.
    max_lines: Non-negative changed-line cap (``0`` disables the guard).
    git_runner: Optional injectable Git runner callable for tests.

  Returns:
    Tuple ``(decision, reason)`` where ``decision`` is ``"allow"`` or
    ``"deny"``.
  """
  eff_max = _normalize_max_lines(max_lines)
  if eff_max == 0:
    return "allow", ""

  repo_dir = _resolve_repo_dir(workspace_paths, state_dir, cwd)
  verdict = classify_large_diff(
      cmd,
      repo_root=repo_dir or None,
      state_dir=state_dir,
      max_lines=eff_max,
      git_runner=git_runner,
  )
  if verdict.decision == "deny":
    return "deny", format_large_diff_reflex(verdict)
  return "allow", ""

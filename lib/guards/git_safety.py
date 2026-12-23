"""Shared Git and GitHub CLI command safety classification helpers (GH-213).

Provides structured token classification for destructive Git guards and workflow
approval gates so ``mcp/server.py`` and ``scripts/pre_tool_guard.py`` share one
source of truth without circular dependencies on ``lib/guards/shell_safety.py``.
"""

from dataclasses import dataclass
import os
import re
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from lib.forges.base import MergeCliPattern
from lib.forges.github import GITHUB_MERGE_CLI_PATTERN
from lib.forges.registry import iter_gated_merge_cli_commands
from lib.guards.shell_safety import (
    GIT_GLOBAL_VALUE_FLAGS,
    _expand_shell_subcommands,
    _has_clean_force_config,
    _has_push_force_config,
    _parse_git_subcommand,
    _split_git_args,
    _strip_line_continuations,
    _tokenize_subcommand,
    _unwrap_command_tokens,
)
from lib.guards.target90_guard import (
    is_target_90_state_dir,
    iter_subcommand_tokens_with_target90,
)


@dataclass(frozen=True)
class GitTokenVerdict:
  """Structured classification result for one tokenized shell command.

  Attributes:
    decision: Classification outcome (``"allow"``, ``"deny"``, or
      ``"force_ask"``).
    rule: Canonical rule identifier for downstream policy rendering.
    detail: Optional rule-specific token detail such as a flag or subcommand.
    positionals: Positional arguments captured when downstream callers inspect
      target refs (for example ``git push`` destination refs).
  """

  decision: str
  rule: str
  detail: str = ""
  positionals: Tuple[str, ...] = ()


_ALLOW_VERDICT = GitTokenVerdict(decision="allow", rule="ok")

_AUTOSTASH_TRUTHY = frozenset({"true", "1", "yes", "on"})
_AUTOSTASH_FALSY = frozenset({"false", "0", "no", "off"})
_UNBRACED_GIT_SHOW_VAR_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*):.+$")


def _iter_subcommand_tokens_with_segment(
    cmd: str,
    *,
    is_t90_state: bool = False,
) -> Iterator[Tuple[List[str], Optional[str], bool]]:
  """Yields ``(tokens, subcmd_str, is_subcmd_t90)`` preserving Target 90 chain semantics."""
  t90_entries = list(
      iter_subcommand_tokens_with_target90(cmd, is_t90_state=is_t90_state)
  )
  expanded_segments = [
      subcmd
      for subcmd in _expand_shell_subcommands(cmd)
      for _ in _tokenize_subcommand(subcmd)
  ]
  if len(t90_entries) == len(expanded_segments):
    for (tokens, _, is_subcmd_t90), subcmd in zip(
        t90_entries, expanded_segments, strict=True
    ):
      yield tokens, subcmd, is_subcmd_t90
    return
  for tokens, _, is_subcmd_t90 in t90_entries:
    yield tokens, None, is_subcmd_t90


def _scan_shell_words_with_active_masks(
    raw_segment: str,
) -> List[Tuple[str, List[bool]]]:
  """Splits one shell subcommand into ``(word, active_mask)`` preserving quote state.

  Each boolean in ``active_mask`` is True when the matching decoded character
  occurred outside single quotes and ANSI-C quotes and was not backslash-escaped
  (so ``$`` and ``:`` remain active for shell parameter expansion in ``zsh``).
  """
  cleaned = _strip_line_continuations(raw_segment)
  words: List[Tuple[str, List[bool]]] = []
  chars: List[str] = []
  mask: List[bool] = []
  in_word = False
  quote: Optional[str] = None
  i = 0
  n = len(cleaned)

  while i < n:
    ch = cleaned[i]
    if quote is None:
      if ch in " \t\r\n":
        if in_word:
          words.append(("".join(chars), mask))
          chars = []
          mask = []
          in_word = False
        i += 1
        continue
      if ch == "\\":
        in_word = True
        if i + 1 < n:
          chars.append(cleaned[i + 1])
          mask.append(False)
          i += 2
        else:
          chars.append("\\")
          mask.append(False)
          i += 1
        continue
      if cleaned[i : i + 2] == "$'":
        in_word = True
        i += 2
        while i < n:
          c2 = cleaned[i]
          if c2 == "\\" and i + 1 < n:
            chars.append(cleaned[i + 1])
            mask.append(False)
            i += 2
            continue
          if c2 == "'":
            i += 1
            break
          chars.append(c2)
          mask.append(False)
          i += 1
        continue
      if ch in ("'", '"'):
        in_word = True
        quote = ch
        i += 1
        continue
      in_word = True
      chars.append(ch)
      mask.append(True)
      i += 1
      continue

    if quote == "'":
      if ch == "'":
        quote = None
        i += 1
        continue
      chars.append(ch)
      mask.append(False)
      i += 1
      continue

    # Inside double quotes: backslash escapes $, `, ", \, and newline;
    # otherwise characters remain active for shell variable expansion.
    if ch == "\\":
      if i + 1 < n:
        nxt = cleaned[i + 1]
        if nxt in ('$', '`', '"', '\\'):
          chars.append(nxt)
          mask.append(False)
        else:
          chars.append("\\")
          mask.append(True)
          chars.append(nxt)
          mask.append(True)
        i += 2
      else:
        chars.append("\\")
        mask.append(False)
        i += 1
      continue
    if ch == '"':
      quote = None
      i += 1
      continue
    chars.append(ch)
    mask.append(True)
    i += 1

  if in_word:
    words.append(("".join(chars), mask))
  return words


def _extract_git_show_arg_words(
    words: Sequence[Tuple[str, List[bool]]],
) -> Optional[List[Tuple[str, List[bool]]]]:
  """Finds ``git show`` argument ``(word, active_mask)`` entries in one subcommand."""
  git_idx = -1
  for idx, (word, _mask) in enumerate(words):
    if os.path.basename(word) == "git":
      git_idx = idx
      break
  if git_idx == -1:
    return None

  i = git_idx + 1
  n = len(words)
  while i < n:
    tok = words[i][0]
    if tok == "--":
      i += 1
      break
    if tok in GIT_GLOBAL_VALUE_FLAGS:
      i += 2
      continue
    if tok.startswith("-") and "=" in tok:
      i += 1
      continue
    if tok.startswith("-"):
      i += 1
      continue
    if tok == "show":
      return list(words[i + 1 :])
    return None
  return None


def _is_active_unbraced_var_spec(
    word: str,
    active_mask: Optional[Sequence[bool]],
) -> bool:
  """Returns True when ``word`` has an active unbraced ``$VAR:path`` expansion."""
  match = _UNBRACED_GIT_SHOW_VAR_RE.match(word)
  if not match:
    return False
  if active_mask is None:
    return True
  colon_idx = match.end(1)
  if colon_idx >= len(active_mask):
    return False
  return bool(active_mask[0] and active_mask[colon_idx])


def _find_unbraced_git_show_var_spec(
    sub_args: Sequence[str],
    raw_segment: Optional[str] = None,
) -> Optional[str]:
  """Returns the first active unbraced ``$VAR:path`` arg in ``git show``."""
  if isinstance(raw_segment, str):
    arg_words = _extract_git_show_arg_words(
        _scan_shell_words_with_active_masks(raw_segment)
    )
    if arg_words is not None:
      after_dd = False
      for word, active_mask in arg_words:
        if not after_dd and word == "--":
          after_dd = True
          continue
        if not after_dd and word.startswith("-"):
          continue
        if _is_active_unbraced_var_spec(word, active_mask):
          return word
      return None

  after_dd = False
  for arg in sub_args:
    if not after_dd and arg == "--":
      after_dd = True
      continue
    if not after_dd and arg.startswith("-"):
      continue
    if _is_active_unbraced_var_spec(arg, None):
      return arg
  return None


def _has_autostash_config(git_configs: Sequence[str], subcmd: str) -> bool:
  """Return True when git ``-c`` config entries enable autoStash for ``subcmd``."""
  if subcmd == "rebase":
    relevant_keys = ("rebase.autostash",)
  elif subcmd == "merge":
    relevant_keys = ("merge.autostash",)
  else:
    relevant_keys = ("rebase.autostash", "merge.autostash")

  key_state: Dict[str, bool] = {}
  for item in git_configs:
    if "=" in item:
      key, val = item.split("=", 1)
      norm_key = key.strip().lower()
      if norm_key in relevant_keys:
        norm_val = val.strip().lower()
        if norm_val in _AUTOSTASH_TRUTHY:
          key_state[norm_key] = True
        elif norm_val in _AUTOSTASH_FALSY:
          key_state[norm_key] = False
    else:
      norm_key = item.strip().lower()
      if norm_key in relevant_keys:
        key_state[norm_key] = True
  return any(key_state.values())


def _is_autostash_enabled(
    subcmd: str,
    sub_args: Sequence[str],
    git_configs: Sequence[str],
) -> bool:
  """Return True when ``--autostash`` or ``-c *.autoStash=true`` is active."""
  enabled = _has_autostash_config(git_configs, subcmd)
  _, _, ordered_opts, _, _ = _split_git_args(sub_args)
  for opt in ordered_opts:
    if opt == "--autostash":
      enabled = True
    elif opt == "--no-autostash":
      enabled = False
  return enabled

_MCP_DENY_REASONS = {
    "git_clean": "Destructive Git command blocked: git clean",
    "git_checkout_force": "Destructive Git command blocked: git checkout --force",
    "git_checkout_double_dash": (
        "Destructive Git command blocked: git checkout -- <path>"
    ),
    "git_checkout_path": (
        "Destructive Git command blocked: path-based git checkout"
    ),
    "git_checkout_tree_path": (
        "Destructive Git command blocked: git checkout <tree> <path>"
    ),
    "git_switch_force": (
        "Destructive Git command blocked: git switch --discard-changes"
    ),
    "git_restore_worktree": (
        "Destructive Git command blocked: working-tree git restore"
    ),
    "git_update_ref": "Destructive Git command blocked: git update-ref",
    "git_push_force": (
        "Destructive Git command blocked: force-push is forbidden"
    ),
}

GATED_FORGE_MERGE_COMMANDS: Tuple[MergeCliPattern, ...] = (
    GITHUB_MERGE_CLI_PATTERN,
)


def get_gated_forge_merge_commands() -> Tuple[MergeCliPattern, ...]:
  """Returns all Target 75 gated forge merge CLI command patterns.

  Combines the built-in declarative ``GATED_FORGE_MERGE_COMMANDS`` table with
  every ``MergeCliPattern`` declared on registered ``GitForgeProvider`` classes.

  Returns:
    Deduplicated tuple of ``MergeCliPattern`` entries.
  """
  combined: List[MergeCliPattern] = []
  seen = set()
  for pattern in (*GATED_FORGE_MERGE_COMMANDS, *iter_gated_merge_cli_commands()):
    key = (pattern.executable, pattern.subcommand_tokens)
    if key not in seen:
      seen.add(key)
      combined.append(pattern)
  return tuple(combined)


_MCP_GATE_REASONS = {
    "gh_pr_merge": (
        "Requires human operator approval at Target 75 Landing Gate"
    ),
    "gh_issue_create": (
        "Requires explicit human confirmation (SCAR-PROC-0108) before creating"
        " a GitHub issue"
    ),
    "forge_merge": (
        "Requires human operator approval at Target 75 Landing Gate"
    ),
    "git_push": "Requires human operator approval at Target 60 Push Gate",
    "git_rebase": "Requires human operator approval before running git rebase",
    "git_branch_force": (
        "Requires human operator approval before running git branch force flags"
    ),
}


def classify_git_tokens(
    tokens: Sequence[str],
    *,
    raw_segment: Optional[str] = None,
) -> GitTokenVerdict:
  """Classifies one command token sequence against Git and gh safety and approval rules.

  Args:
    tokens: Tokenized single shell command (may include wrapper prefixes such
      as ``env`` or ``sudo``).
    raw_segment: Optional raw un-tokenized shell subcommand segment preserving
      single quotes so ``SCAR-SH-0024`` avoids blocking single-quoted literals.

  Returns:
    Immutable ``GitTokenVerdict`` describing whether the command is allowed,
    blocked as destructive, or gated for human operator approval.
  """
  exe, rem = _unwrap_command_tokens(tokens)
  if not exe or exe == "SHELL_C":
    return _ALLOW_VERDICT

  exe_lower = exe.lower()
  for pattern in get_gated_forge_merge_commands():
    if exe_lower != pattern.executable:
      continue
    _, _, _, cli_pos, _ = _split_git_args(
        rem,
        short_value_chars=pattern.short_value_chars,
        long_value_flags=pattern.long_value_flags,
    )
    req_sub = pattern.subcommand_tokens
    if (
        len(cli_pos) >= len(req_sub)
        and tuple(tok.lower() for tok in cli_pos[: len(req_sub)]) == req_sub
    ):
      return GitTokenVerdict(
          decision="force_ask",
          rule=pattern.rule,
          detail=" ".join(pattern.tokens),
          positionals=tuple(cli_pos),
      )

  if exe_lower == "gh":
    _, _, _, gh_pos, _ = _split_git_args(
        rem,
        short_value_chars="R",
        long_value_flags=("--repo", "--hostname"),
    )
    if (
        len(gh_pos) >= 2
        and gh_pos[0].lower() == "issue"
        and gh_pos[1].lower() == "create"
    ):
      return GitTokenVerdict(
          decision="force_ask",
          rule="gh_issue_create",
          detail="gh issue create",
          positionals=tuple(gh_pos),
      )

  if exe != "git":
    return _ALLOW_VERDICT

  subcmd, sub_args, git_configs = _parse_git_subcommand(rem)
  if not subcmd:
    return _ALLOW_VERDICT

  if subcmd == "reset":
    long_opts, _, _, _, _ = _split_git_args(sub_args)
    for bad_flag in ("--hard", "--merge", "--keep"):
      if bad_flag in long_opts:
        return GitTokenVerdict(
            decision="deny",
            rule="git_reset",
            detail=bad_flag,
        )
    return _ALLOW_VERDICT

  if subcmd == "clean":
    _, _, ordered_opts, _, _ = _split_git_args(
        sub_args,
        short_value_chars="e",
        long_value_flags=("--exclude",),
    )
    cfg_force = _has_clean_force_config(git_configs)
    dry_run = False
    force = cfg_force
    interactive = False
    for opt in ordered_opts:
      if opt in {"-n", "--dry-run"}:
        dry_run = True
      elif opt == "--no-dry-run":
        dry_run = False
      elif opt in {"-f", "--force"}:
        force = True
      elif opt == "--no-force":
        force = cfg_force
      elif opt in {"-i", "--interactive"}:
        interactive = True
      elif opt == "--no-interactive":
        interactive = False
    if (force or interactive) and not dry_run:
      return GitTokenVerdict(decision="deny", rule="git_clean")
    return _ALLOW_VERDICT

  if subcmd == "checkout":
    long_opts, short_opts, _, pos, has_dd = _split_git_args(
        sub_args,
        short_value_chars="bBU",
        long_value_flags=(
            "--orphan",
            "--conflict",
            "--inter-hunk-context",
            "--pathspec-from-file",
        ),
    )
    if (
        any(ch in short_opts for ch in ("f", "p", "2", "3"))
        or any(
            opt
            in {
                "--force",
                "--discard-changes",
                "--patch",
                "--ours",
                "--theirs",
                "--pathspec-from-file",
            }
            or opt.startswith("--pathspec-from-file=")
            for opt in long_opts
        )
    ):
      return GitTokenVerdict(decision="deny", rule="git_checkout_force")
    if has_dd:
      return GitTokenVerdict(decision="deny", rule="git_checkout_double_dash")
    if any(
        p in {".", ".."}
        or p.startswith(("./", "../"))
        or any(ch in p for ch in "*?[")
        for p in pos
    ):
      return GitTokenVerdict(decision="deny", rule="git_checkout_path")
    creating_branch = (
        "b" in short_opts or "B" in short_opts or "--orphan" in long_opts
    )
    if not creating_branch and len(pos) >= 2:
      return GitTokenVerdict(decision="deny", rule="git_checkout_tree_path")
    return _ALLOW_VERDICT

  if subcmd == "switch":
    long_opts, short_opts, _, _, _ = _split_git_args(
        sub_args,
        short_value_chars="cC",
        long_value_flags=("--orphan", "--conflict"),
    )
    if (
        "f" in short_opts
        or "--force" in long_opts
        or "--discard-changes" in long_opts
    ):
      return GitTokenVerdict(decision="deny", rule="git_switch_force")
    return _ALLOW_VERDICT

  if subcmd == "restore":
    _, _, ordered_opts, _, _ = _split_git_args(
        sub_args,
        short_value_chars="s",
        long_value_flags=("--source", "--conflict", "--pathspec-from-file"),
    )
    staged = False
    worktree = False
    for opt in ordered_opts:
      if opt in {"-S", "--staged"}:
        staged = True
      elif opt == "--no-staged":
        staged = False
      elif opt in {"-W", "--worktree"}:
        worktree = True
      elif opt == "--no-worktree":
        worktree = False
    if not staged or worktree:
      return GitTokenVerdict(decision="deny", rule="git_restore_worktree")
    return _ALLOW_VERDICT

  if subcmd == "stash":
    if sub_args and sub_args[0] in {"list", "show"}:
      return _ALLOW_VERDICT
    _, _, _, pos, _ = _split_git_args(
        sub_args,
        short_value_chars="m",
        long_value_flags=("--message", "--pathspec-from-file"),
    )
    if pos and pos[0] in {"drop", "clear"}:
      return GitTokenVerdict(
          decision="deny",
          rule="git_stash",
          detail=pos[0],
      )
    return GitTokenVerdict(
        decision="deny",
        rule="git_stash_mutate",
        detail=pos[0] if pos else "push",
    )

  if subcmd in {"filter-branch", "filter-repo"}:
    return GitTokenVerdict(
        decision="deny",
        rule="git_filter",
        detail=subcmd,
    )

  if subcmd == "reflog":
    _, _, _, pos, _ = _split_git_args(sub_args)
    if pos and pos[0] in {"delete", "expire"}:
      return GitTokenVerdict(
          decision="deny",
          rule="git_reflog",
          detail=pos[0],
      )
    return _ALLOW_VERDICT

  if subcmd == "update-ref":
    long_opts, short_opts, _, _, _ = _split_git_args(
        sub_args, short_value_chars="m"
    )
    if "d" in short_opts or "--stdin" in long_opts:
      return GitTokenVerdict(decision="deny", rule="git_update_ref")
    return _ALLOW_VERDICT

  if subcmd == "push":
    long_opts, short_opts, _, pos, _ = _split_git_args(
        sub_args,
        short_value_chars="o",
        long_value_flags=("--repo", "--receive-pack", "--exec", "--push-option"),
    )
    has_force_flag = (
        "f" in short_opts
        or any(
            opt
            in {
                "--force",
                "--force-with-lease",
                "--force-if-includes",
                "--mirror",
            }
            or opt.startswith("--force-with-lease=")
            for opt in long_opts
        )
    )
    has_plus_refspec = (
        any(p.startswith("+") and len(p) > 1 for p in pos)
        or _has_push_force_config(git_configs)
    )
    if has_force_flag or has_plus_refspec:
      return GitTokenVerdict(
          decision="deny",
          rule="git_push_force",
          positionals=tuple(pos),
      )
    return GitTokenVerdict(
        decision="force_ask",
        rule="git_push",
        positionals=tuple(pos),
    )

  if subcmd == "rebase":
    if _is_autostash_enabled("rebase", sub_args, git_configs):
      return GitTokenVerdict(
          decision="deny",
          rule="git_autostash",
          detail="rebase --autostash",
      )
    return GitTokenVerdict(decision="force_ask", rule="git_rebase")

  if subcmd in {"pull", "merge"}:
    if _is_autostash_enabled(subcmd, sub_args, git_configs):
      return GitTokenVerdict(
          decision="deny",
          rule="git_autostash",
          detail=f"{subcmd} --autostash",
      )
    return _ALLOW_VERDICT

  if subcmd == "branch":
    long_opts, short_opts, _, _, _ = _split_git_args(
        sub_args,
        short_value_chars="u",
        long_value_flags=("--set-upstream-to",),
    )
    has_force_short = any(ch in short_opts for ch in ("D", "M", "C", "f"))
    if has_force_short or "--force" in long_opts:
      return GitTokenVerdict(decision="force_ask", rule="git_branch_force")
    return _ALLOW_VERDICT

  if subcmd == "commit":
    return GitTokenVerdict(decision="force_ask", rule="git_commit")

  if subcmd == "show":
    bad_spec = _find_unbraced_git_show_var_spec(
        sub_args, raw_segment=raw_segment
    )
    if bad_spec is not None:
      return GitTokenVerdict(
          decision="deny",
          rule="git_show_unbraced_var",
          detail=bad_spec,
      )
    return _ALLOW_VERDICT

  return _ALLOW_VERDICT


def has_wildcard_push_flags(tokens: Sequence[str]) -> bool:
  """Returns True when a ``git push`` command passes ``--all``, ``--mirror``, or ``--tags``.

  Args:
    tokens: Tokenized single shell command (may include wrapper prefixes).

  Returns:
    True when ``git push`` includes wildcard ref flags that could push
    protected default branches or unintended refs.
  """
  exe, rem = _unwrap_command_tokens(tokens)
  if exe != "git":
    return False
  subcmd, sub_args, _ = _parse_git_subcommand(rem)
  if subcmd != "push":
    return False
  long_opts, _, _, _, _ = _split_git_args(sub_args)
  return any(flag in long_opts for flag in ("--all", "--mirror", "--tags"))


def is_push_to_default_branch(positionals: Sequence[str]) -> bool:
  """Returns True when ``git push`` positional refspecs target ``main`` or ``master``.

  Args:
    positionals: Positional arguments captured from a ``git push`` invocation.

  Returns:
    True when any refspec pushes directly to ``main`` or ``master``.
  """
  for raw in positionals:
    tok = str(raw or "").strip()
    if not tok:
      continue
    dest = tok.split(":", 1)[1].strip() if ":" in tok else tok
    norm = dest.lstrip("+")
    if norm in ("main", "master", "refs/heads/main", "refs/heads/master"):
      return True
    if norm.endswith("/main") or norm.endswith("/master"):
      return True
  return False


def classify_git_rebase_action(tokens: Sequence[str]) -> str:
  """Classifies the action of a tokenized ``git rebase`` command.

  Args:
    tokens: Tokenized single shell command (may include wrapper prefixes).

  Returns:
    ``"continue"``, ``"abort"``, ``"skip"``, ``"start"`` for a ``git rebase``
    invocation, or empty string when ``tokens`` is not a ``git rebase`` command.
  """
  exe, rem = _unwrap_command_tokens(tokens)
  if exe != "git":
    return ""
  subcmd, sub_args, _ = _parse_git_subcommand(rem)
  if subcmd != "rebase":
    return ""
  long_opts, _, _, _, _ = _split_git_args(sub_args)
  if "--continue" in long_opts:
    return "continue"
  if "--abort" in long_opts:
    return "abort"
  if "--skip" in long_opts:
    return "skip"
  return "start"


def _evaluate_git_tokens_safety(
    tokens: Sequence[str],
    is_t90_commit: bool = False,
    autopilot_armed: bool = False,
    is_t90_state: bool = False,
    raw_segment: Optional[str] = None,
) -> Tuple[bool, str]:
  """Evaluates one tokenized command for MCP ``workflow_safety_check``.

  Args:
    tokens: Tokenized single shell command.
    is_t90_commit: True when the command is classified as a Target 90 ledger,
      scar, changelog, or release commit.
    autopilot_armed: True when verified Target 50 post-commit autopilot is
      actively armed in ``.workflow/state/approvals.json``.
    is_t90_state: True when the repository is actively in Target 90 closeout.
    raw_segment: Optional raw shell subcommand segment preserving quoting.

  Returns:
    Tuple of ``(safe, reason)`` where ``safe`` is False for blocked destructive
    commands and ``reason`` is ``"OK"`` or a human-readable block/gate message.
  """
  verdict = classify_git_tokens(tokens, raw_segment=raw_segment)
  if verdict.decision == "allow":
    return True, "OK"

  if verdict.decision == "deny":
    if verdict.rule == "git_show_unbraced_var":
      return (
          False,
          f"Unbraced git show variable spec blocked (SCAR-SH-0024): '{verdict.detail}'. "
          'Brace the shell variable before the colon as "${SHA}:path/to/file".',
      )
    if verdict.rule == "git_reset":
      return False, f"Destructive Git command blocked: git reset {verdict.detail}"
    if verdict.rule == "git_stash":
      return False, f"Destructive Git command blocked: git stash {verdict.detail}"
    if verdict.rule == "git_stash_mutate":
      return (
          False,
          f"Git stash mutation blocked (SCAR-GIT-0031): git stash {verdict.detail}. "
          "Keep edits on the feature branch, use an ephemeral git worktree, "
          "or ask the operator.",
      )
    if verdict.rule == "git_autostash":
      return (
          False,
          f"Git autostash blocked (SCAR-GIT-0031): git {verdict.detail}. "
          "Keep edits on the feature branch, use an ephemeral git worktree, "
          "or ask the operator.",
      )
    if verdict.rule == "git_filter":
      return False, f"Destructive Git command blocked: git {verdict.detail}"
    if verdict.rule == "git_reflog":
      return False, f"Destructive Git command blocked: git reflog {verdict.detail}"
    return False, _MCP_DENY_REASONS[verdict.rule]

  if autopilot_armed and verdict.rule in (
      "git_commit",
      "git_push",
      "gh_pr_merge",
      "forge_merge",
  ):
    if verdict.rule == "git_push" and not is_t90_state and (
        is_push_to_default_branch(verdict.positionals)
        or has_wildcard_push_flags(tokens)
    ):
      pass
    else:
      return True, "OK (Post-Commit Autopilot armed)"

  if verdict.rule == "git_commit":
    if is_t90_commit:
      return (
          True,
          "Requires human operator approval at Target 90 History Ledger Gate",
      )
    return True, "Requires human operator approval at Target 50 Commit Gate"

  return True, _MCP_GATE_REASONS.get(
      verdict.rule,
      "Requires human operator approval at Target 75 Landing Gate",
  )


def evaluate_git_safety(
    cmd: str,
    state_dir: Optional[str] = None,
) -> Tuple[bool, str]:
  """Checks all shell subcommands for destructive Git operations and gates.

  Args:
    cmd: Raw shell command line string.
    state_dir: Optional path to ``.workflow/state`` used for Target 90 state
      detection and verified autopilot checks.

  Returns:
    Tuple of ``(safe, reason)`` with deny taking precedence over approval gates
    and Target 50 commit gates taking precedence over Target 90 gates when mixed.
  """
  is_t90_state = is_target_90_state_dir(state_dir)
  autopilot_armed = False
  if state_dir:
    try:
      from lib.guards.turn_boundary import is_verified_autopilot_armed

      autopilot_armed = is_verified_autopilot_armed(state_dir)
    except ImportError:
      autopilot_armed = False
  last_reason = "OK"
  for tokens, subcmd_str, is_subcmd_t90 in _iter_subcommand_tokens_with_segment(
      cmd, is_t90_state=is_t90_state
  ):
    is_safe, reason = _evaluate_git_tokens_safety(
        tokens,
        is_t90_commit=is_subcmd_t90,
        autopilot_armed=autopilot_armed,
        is_t90_state=is_t90_state,
        raw_segment=subcmd_str,
    )
    if not is_safe:
      return False, reason
    if reason != "OK" and not reason.startswith("OK ") and (
        last_reason == "OK"
        or (
            "Target 90 History Ledger Gate" in last_reason
            and "Target 50 Commit Gate" in reason
        )
    ):
      last_reason = reason
  return True, last_reason

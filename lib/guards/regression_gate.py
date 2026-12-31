"""Deterministic Target 30 full subproject regression gate (GH-233, SCAR-TEST-0012).

Computes working-tree Git Merkle hashes using an ephemeral GIT_INDEX_FILE seeded
via native Git plumbing, resolves and runs the active subproject's full
regression suite, rejects workspace mutation during test execution, and seals or
validates .workflow/state/30_regression_receipt.json against live ground truth.
"""

import contextlib
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from lib.active_state import REGRESSION_FAILURE_LOG_FILENAME, atomic_write_text
from lib.config import resolve_workflow_config, sanitize_make_subprocess_env
from lib.git_index import ephemeral_git_index
from lib.gnu_make import resolve_gnu_make

DEFAULT_REGRESSION_RECEIPT_REL = os.path.join(
    ".workflow", "state", "30_regression_receipt.json"
)
DEFAULT_REGRESSION_FAILURE_LOG_REL = os.path.join(
    ".workflow", "state", REGRESSION_FAILURE_LOG_FILENAME
)
DEFAULT_ADVISORY_PACK_REPORT_REL = os.path.join(
    ".workflow", "state", "30_advisory_pack_report.md"
)
DEFAULT_REGRESSION_TIMEOUT_SECONDS = 300.0
RECEIPT_SCHEMA_VERSION = 1
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_FAILURE_TIER1_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r"^(?:FAIL|ERROR):\s+\S+"),
    re.compile(r"^(?:FAILED|ERROR)\s+\S+"),
    re.compile(r"^---\s+FAIL:\s+\S+"),
    re.compile(r"^test\s+\S+\s+\.\.\.\s+FAILED\b"),
    re.compile(r"^FAIL\s+\S+"),
    re.compile(r"^not ok\s+\d+"),
    re.compile(r"^test result:\s+FAILED\b"),
    re.compile(r"^\[FAIL\]\s+\S+"),
    re.compile(r"\b[1-9]\d*\s+failed\b"),
)
_FAILURE_TIER2_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(
        r"^(?:E\s+)?(?:AssertionError|Exception|[A-Za-z_][A-Za-z0-9_]*Error)\s*:"
    ),
    re.compile(r"^Assertion\s+failed\b"),
    re.compile(r"^TRIGGER\s*(?:\([^)]*\))?:\s+\S+"),
)
_FAILURE_NOISE_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r"^[-=]{4,}$"),
    re.compile(r"^make(?:\[\d+\])?:\s+\*\*\*.*Error\s+\d+"),
    re.compile(r"\b0\s+failed\b"),
)
SYNC_METADATA_KEYS: Tuple[str, ...] = (
    "fast_forward_synced",
    "previous_head_sha",
    "synced_head_sha",
    "upstream_ref",
    "fast_forward_skip_reason",
    "trial_merge_verified",
    "trial_merge_upstream_sha",
)

_MAKEFILE_TEST_TARGET_RE = re.compile(r"(?m)^test\s*:")
_MAKEFILE_RULE_RE = re.compile(
    r"^([A-Za-z0-9_.-]+(?:\s+[A-Za-z0-9_.-]+)*)\s*:(?!=)\s*(.*)$"
)
_SHELL_META_TOKENS = (";", "|", "&", "`", "$(", "\n", "\r", ">", "<")
_SAFE_MAKE_FLAGS = frozenset({
    "-s",
    "--silent",
    "--quiet",
    "--no-print-directory",
    "-k",
    "--keep-going",
})


def _single_line(text: str) -> str:
  """Collapses whitespace and newlines so Vector 4 Reflex fields stay single-line.

  Args:
    text: Raw message text.

  Returns:
    Whitespace-collapsed single-line string.
  """
  return " ".join((text or "").split())


def _failure_payload(
    scar_id: str,
    code: str,
    trigger: str,
    rejected: str,
    reflex: str,
) -> Dict[str, str]:
  """Builds a structured Vector 4 Reflex failure payload.

  Args:
    scar_id: Short scar identifier without the SCAR- prefix.
    code: Machine-readable violation code.
    trigger: Observed failure trigger description.
    rejected: Prohibited action description.
    reflex: Concrete recovery directive.

  Returns:
    Dictionary containing scar_id, code, trigger, rejected, and reflex strings.
  """
  return {
      "scar_id": scar_id,
      "code": code,
      "trigger": _single_line(trigger),
      "rejected": _single_line(rejected),
      "reflex": _single_line(reflex),
  }


def _run_git(
    repo_root: str,
    *git_args: str,
    env: Optional[Dict[str, str]] = None,
    timeout: int = 15,
) -> subprocess.CompletedProcess:
  """Executes a git command inside repo_root and returns the CompletedProcess.

  Args:
    repo_root: Git repository root directory.
    *git_args: Arguments passed to the git executable.
    env: Optional environment dictionary override.
    timeout: Command timeout in seconds.

  Returns:
    CompletedProcess with stdout, stderr, and returncode.
  """
  try:
    return subprocess.run(
        ["git", *git_args],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=timeout,
    )
  except (subprocess.SubprocessError, OSError) as exc:
    return subprocess.CompletedProcess(
        args=["git", *git_args],
        returncode=128,
        stdout="",
        stderr=str(exc),
    )


def _git_head_sha(repo_root: str) -> Tuple[Optional[str], str]:
  """Resolves the current Git HEAD commit SHA.

  Args:
    repo_root: Git repository root directory.

  Returns:
    Tuple of (head_sha, error_message) where head_sha is None on error.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return None, f"Repository root does not exist: {repo_root}"
  proc = _run_git(repo_root, "rev-parse", "--verify", "HEAD")
  if proc.returncode != 0:
    err = (proc.stderr or proc.stdout or "git rev-parse --verify HEAD failed").strip()
    return None, err
  sha = (proc.stdout or "").strip()
  if not sha:
    return None, "git rev-parse --verify HEAD returned empty SHA"
  return sha, ""


def compute_working_tree_hash(repo_root: str) -> str:
  """Computes the exact Git Merkle hash of the full working tree without mutating .git/index.

  Seeds an isolated ephemeral ``GIT_INDEX_FILE`` via native Git plumbing
  (``ephemeral_git_index``), runs ``git -c core.splitIndex=false add -A`` and
  ``git -c core.splitIndex=false write-tree`` against that ephemeral index, and
  returns the resulting tree SHA.

  Args:
    repo_root: Git repository root directory.

  Returns:
    Hexadecimal Git tree SHA matching ``git add -A && git write-tree``.

  Raises:
    RuntimeError: If repo_root is not a valid Git repository or git commands fail.
  """
  abs_repo = os.path.abspath(repo_root)
  with ephemeral_git_index(abs_repo) as env:
    add_proc = _run_git(
        abs_repo, "-c", "core.splitIndex=false", "add", "-A", env=env
    )
    if add_proc.returncode != 0:
      err = (add_proc.stderr or add_proc.stdout or "git add -A failed").strip()
      raise RuntimeError(err)

    wt_proc = _run_git(
        abs_repo, "-c", "core.splitIndex=false", "write-tree", env=env
    )
    tree_hash = (wt_proc.stdout or "").strip()
    if wt_proc.returncode != 0 or not tree_hash:
      err = (wt_proc.stderr or wt_proc.stdout or "git write-tree failed").strip()
      raise RuntimeError(err)
    return tree_hash


def validate_subproject(repo_root: str, subproject: str) -> Tuple[str, str]:
  """Validates that subproject resolves to a directory inside repo_root.

  Args:
    repo_root: Git repository root directory.
    subproject: Relative or repo-internal subproject path (or '.' for root).

  Returns:
    Tuple of (abs_subproject_path, normalized_rel_subproject).

  Raises:
    ValueError: If subproject escapes repo_root, traverses symlinks outside
      repo_root, or does not exist as a directory.
  """
  abs_repo = os.path.abspath(repo_root)
  real_repo = os.path.realpath(abs_repo)
  cleaned = (subproject or ".").strip() or "."

  candidate = (
      os.path.abspath(cleaned)
      if os.path.isabs(cleaned)
      else os.path.abspath(os.path.join(abs_repo, cleaned))
  )

  try:
    if os.path.commonpath([abs_repo, candidate]) != abs_repo:
      raise ValueError(f"Subproject '{subproject}' escapes repository root.")
  except ValueError as exc:
    raise ValueError(f"Subproject '{subproject}' escapes repository root.") from exc

  if not os.path.exists(candidate):
    raise ValueError(f"Subproject directory does not exist: '{subproject}'.")

  real_candidate = os.path.realpath(candidate)
  try:
    if os.path.commonpath([real_repo, real_candidate]) != real_repo:
      raise ValueError(f"Subproject '{subproject}' resolves outside repository root.")
  except ValueError as exc:
    raise ValueError(
        f"Subproject '{subproject}' resolves outside repository root."
    ) from exc

  if not os.path.isdir(real_candidate):
    raise ValueError(f"Subproject path is not a directory: '{subproject}'.")

  rel_sub = os.path.relpath(candidate, abs_repo).replace(os.sep, "/")
  if not rel_sub:
    rel_sub = "."
  return candidate, rel_sub


_validate_subproject = validate_subproject


def _makefile_has_test_target(directory: str) -> bool:
  """Checks whether Makefile or GNUmakefile in directory defines a test: target.

  Args:
    directory: Absolute path to the subproject directory.

  Returns:
    True when a Makefile or GNUmakefile defines a ``test:`` target.
  """
  for fname in ("Makefile", "GNUmakefile"):
    mk_path = os.path.join(directory, fname)
    if not os.path.isfile(mk_path):
      continue
    try:
      with open(mk_path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
      if _MAKEFILE_TEST_TARGET_RE.search(text):
        return True
    except OSError:
      continue
  return False


def _parse_makefile_prereqs(makefile_text: str) -> Dict[str, Set[str]]:
  """Parses static target-to-prerequisite edges from GNU Makefile text.

  Args:
    makefile_text: Raw UTF-8 Makefile content.

  Returns:
    Mapping from target name to the set of declared prerequisite tokens.
  """
  logical_lines = []
  buf = ""
  for raw_line in makefile_text.splitlines():
    if raw_line.startswith("\t") and not buf:
      continue
    if raw_line.endswith("\\"):
      buf += raw_line[:-1] + " "
      continue
    logical_lines.append(buf + raw_line)
    buf = ""
  if buf:
    logical_lines.append(buf)

  graph: Dict[str, Set[str]] = {}
  for line in logical_lines:
    if line.startswith("\t"):
      continue
    stripped = line.split("#", 1)[0].strip()
    if not stripped:
      continue
    match = _MAKEFILE_RULE_RE.match(stripped)
    if not match:
      continue
    targets = [
        tok for tok in match.group(1).split() if tok and not tok.startswith(".")
    ]
    if not targets:
      continue
    prereq_part = match.group(2).split(";", 1)[0]
    if "=" in prereq_part:
      continue
    prereqs = {tok for tok in prereq_part.split() if tok and tok != "|"}
    for target in targets:
      graph.setdefault(target, set()).update(prereqs)
  return graph


def _reachable_targets(
    graph: Dict[str, Set[str]], start: Set[str]
) -> Set[str]:
  """Returns all targets reachable from ``start`` in a Makefile prerequisite graph."""
  visited: Set[str] = set()
  stack = list(start)
  while stack:
    node = stack.pop()
    if node in visited:
      continue
    visited.add(node)
    for nxt in graph.get(node, ()):
      if nxt not in visited:
        stack.append(nxt)
  return visited


def _extract_target_recipe_lines(
    makefile_text: str, target_name: str
) -> list:
  """Extracts logical tab-indented recipe lines defined under ``target_name:``."""
  recipes = []
  in_target = False
  buf = ""
  for raw_line in makefile_text.splitlines():
    if raw_line.startswith("\t"):
      if not in_target:
        continue
      part = raw_line[1:]
      if part.endswith("\\"):
        buf += part[:-1] + " "
        continue
      recipes.append((buf + part).strip())
      buf = ""
      continue
    if buf and in_target:
      recipes.append(buf.strip())
      buf = ""
    stripped = raw_line.split("#", 1)[0].strip()
    if not stripped:
      continue
    match = _MAKEFILE_RULE_RE.match(stripped)
    if match:
      targets = [
          tok for tok in match.group(1).split() if tok and not tok.startswith(".")
      ]
      prereq_part = match.group(2).split(";", 1)[0]
      in_target = ("=" not in prereq_part) and (target_name in targets)
    else:
      in_target = False
  if buf and in_target:
    recipes.append(buf.strip())
  return recipes


_MAKE_SIMPLE_VAR_RE = re.compile(r"^\$\([A-Za-z_][A-Za-z0-9_]*\)$")
_ENV_ASSIGN_TOKEN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
_PYTHON_BIN_RE = re.compile(r"^python(?:\d+(?:\.\d+)*)?(?:\.exe)?$", re.IGNORECASE)


def _has_forbidden_shell_syntax(recipe_line: str) -> bool:
  """Returns True when a Makefile recipe line contains unquoted shell control or redirection syntax."""
  in_single = False
  in_double = False
  idx = 0
  length = len(recipe_line)
  while idx < length:
    ch = recipe_line[idx]
    if ch == "\\" and not in_single and idx + 1 < length:
      idx += 2
      continue
    if ch == "'" and not in_double:
      in_single = not in_single
      idx += 1
      continue
    if ch == '"' and not in_single:
      in_double = not in_double
      idx += 1
      continue
    if not in_single and not in_double:
      if ch in (";", "|", "&", ">", "<", "`", "\n", "\r"):
        return True
      if ch == "#" and (idx == 0 or recipe_line[idx - 1].isspace()):
        return True
      if ch == "$" and idx + 1 < length and recipe_line[idx + 1] == "(":
        end_idx = recipe_line.find(")", idx + 2)
        if end_idx == -1:
          return True
        var_expr = recipe_line[idx : end_idx + 1]
        if not _MAKE_SIMPLE_VAR_RE.match(var_expr):
          return True
        idx = end_idx + 1
        continue
    elif in_double and ch == "`":
      return True
    idx += 1
  return in_single or in_double


def _is_python_interpreter_token(token: str) -> bool:
  """Returns True when token is a Make Python variable or Python executable name."""
  if token in ("$(PYTHON)", "$(VENV_PYTHON)"):
    return True
  base = os.path.basename(token)
  return bool(_PYTHON_BIN_RE.match(base))


def _makefile_test_static_runs_unified_checks(makefile_text: str) -> bool:
  """Returns True when ``test-static:`` directly invokes ``workflow_gates.py run-test-static`` covering ast-lint and semgrep-check."""
  unified_profiles = frozenset({"repo", "state", "auto_remediate"})
  for line in _extract_target_recipe_lines(makefile_text, "test-static"):
    cleaned = line.lstrip("@+ ").strip()
    if not cleaned or cleaned.startswith("#"):
      continue
    if _has_forbidden_shell_syntax(cleaned):
      continue
    try:
      tokens = shlex.split(cleaned)
    except ValueError:
      continue
    if not tokens:
      continue

    cmd_idx = 0
    has_literal_src_dir = False
    while cmd_idx < len(tokens):
      assign_match = _ENV_ASSIGN_TOKEN_RE.match(tokens[cmd_idx])
      if not assign_match:
        break
      env_name, env_val = assign_match.group(1), assign_match.group(2).strip()
      if env_name == "SRC_DIR" and env_val and not env_val.startswith("$"):
        has_literal_src_dir = True
      cmd_idx += 1
    if has_literal_src_dir or cmd_idx + 2 >= len(tokens):
      continue

    py_tok = tokens[cmd_idx]
    script_tok = tokens[cmd_idx + 1]
    if not _is_python_interpreter_token(py_tok):
      continue
    if not (
        script_tok == "workflow_gates.py"
        or script_tok.endswith("/workflow_gates.py")
        or script_tok.endswith("\\workflow_gates.py")
    ):
      continue

    # Advance past optional workflow_gates.py global flags to the subcommand
    gate_idx = cmd_idx + 2
    while gate_idx < len(tokens) and tokens[gate_idx].startswith("-"):
      flag = tokens[gate_idx]
      if flag in ("--repo-root", "--lock-dir"):
        gate_idx += 2
      elif flag.startswith(("--repo-root=", "--lock-dir=")) or flag in (
          "--json",
          "--make-env",
      ):
        gate_idx += 1
      else:
        gate_idx = len(tokens)
        break
    if gate_idx >= len(tokens) or tokens[gate_idx] != "run-test-static":
      continue

    sub_tokens = tokens[gate_idx + 1 :]
    profile = ""
    explicit_checks: Set[str] = set()
    idx = 0
    while idx < len(sub_tokens):
      tok = sub_tokens[idx]
      if tok == "--profile" and idx + 1 < len(sub_tokens):
        profile = sub_tokens[idx + 1].strip()
        idx += 2
        continue
      if tok.startswith("--profile="):
        profile = tok.split("=", 1)[1].strip()
        idx += 1
        continue
      if tok == "--checks" and idx + 1 < len(sub_tokens):
        explicit_checks.update(
            c.strip() for c in sub_tokens[idx + 1].split(",") if c.strip()
        )
        idx += 2
        continue
      if tok.startswith("--checks="):
        explicit_checks.update(
            c.strip() for c in tok.split("=", 1)[1].split(",") if c.strip()
        )
        idx += 1
        continue
      if tok == "--src-dir" and idx + 1 < len(sub_tokens):
        val = sub_tokens[idx + 1].strip()
        if val and not val.startswith("$"):
          has_literal_src_dir = True
        idx += 2
        continue
      if tok.startswith("--src-dir="):
        val = tok.split("=", 1)[1].strip()
        if val and not val.startswith("$"):
          has_literal_src_dir = True
        idx += 1
        continue
      idx += 1
    if has_literal_src_dir:
      continue
    if explicit_checks:
      if "ast-lint" in explicit_checks and "semgrep-check" in explicit_checks:
        return True
      continue
    if profile in unified_profiles:
      return True
  return False


def _command_includes_static_checks(abs_sub: str, resolved_cmd: str) -> bool:
  """Returns True when ``resolved_cmd`` provably executes ``test-static`` via Make.

  Inspects only simple GNU Make invocations with safe flags and verifies via
  static Makefile prerequisite graph traversal that ``test-static`` is reachable
  from the invoked targets and either reaches both ``ast-lint`` and
  ``semgrep-check`` prerequisites or invokes the unified ``workflow_gates.py
  run-test-static`` runner covering both checks.
  Fails closed (returns False) on shell metacharacters, unknown/dry-run/skip
  flags, escaping ``-f`` paths, or missing prerequisites.

  Args:
    abs_sub: Absolute subproject directory where the command executes.
    resolved_cmd: Exact regression command string executed.

  Returns:
    True if Makeflow static analysis (``ast-lint`` and ``semgrep-check`` via
    ``test-static``) is provably included in ``resolved_cmd``; False otherwise.
  """
  cleaned = (resolved_cmd or "").strip()
  if not cleaned or any(tok in cleaned for tok in _SHELL_META_TOKENS):
    return False
  try:
    tokens = shlex.split(cleaned)
  except ValueError:
    return False
  if not tokens or os.path.basename(tokens[0]) not in ("make", "gmake"):
    return False

  explicit_makefile: Optional[str] = None
  targets: Set[str] = set()
  idx = 1
  while idx < len(tokens):
    tok = tokens[idx]
    if tok in _SAFE_MAKE_FLAGS:
      idx += 1
      continue
    if tok == "-j":
      if idx + 1 < len(tokens) and tokens[idx + 1].isdigit():
        idx += 2
      else:
        idx += 1
      continue
    if tok.startswith("-j") and tok[2:].isdigit():
      idx += 1
      continue
    if tok in ("-f", "--file", "--makefile"):
      if explicit_makefile is not None or idx + 1 >= len(tokens):
        return False
      explicit_makefile = tokens[idx + 1]
      idx += 2
      continue
    if tok.startswith("--file=") or tok.startswith("--makefile="):
      if explicit_makefile is not None:
        return False
      explicit_makefile = tok.split("=", 1)[1]
      idx += 1
      continue
    if tok.startswith("-"):
      return False
    if "=" in tok:
      idx += 1
      continue
    if tok.startswith("."):
      return False
    targets.add(tok)
    idx += 1

  if not targets:
    return False

  base_dir = Path(abs_sub).resolve()
  mk_path: Optional[Path] = None
  if explicit_makefile is not None:
    if not explicit_makefile:
      return False
    candidate = (base_dir / explicit_makefile).resolve()
    if not candidate.is_relative_to(base_dir) or not candidate.is_file():
      return False
    mk_path = candidate
  else:
    for fname in ("GNUmakefile", "makefile", "Makefile"):
      candidate = (base_dir / fname).resolve()
      if candidate.is_relative_to(base_dir) and candidate.is_file():
        mk_path = candidate
        break
  if mk_path is None:
    return False

  try:
    mk_text = mk_path.read_text(encoding="utf-8", errors="replace")
  except OSError:
    return False

  graph = _parse_makefile_prereqs(mk_text)
  if "test-static" not in _reachable_targets(graph, targets):
    return False
  static_deps = _reachable_targets(graph, {"test-static"})
  if "ast-lint" in static_deps and "semgrep-check" in static_deps:
    return True
  return _makefile_test_static_runs_unified_checks(mk_text)


def resolve_regression_command(
    repo_root: str,
    subproject: str = ".",
    explicit_cmd: str = "",
) -> Tuple[str, str, str]:
  """Resolves the active subproject directory and full regression command.

  Resolution order:
  1. Explicit command passed via CLI flag or ``REGRESSION_CMD``.
  2. ``testing.regressionCommand`` from ``.workflow/config.json``.
  3. Resolved GNU Make test command (``make test``, ``gmake test``, or a
     shell-quoted GNU Make path via ``resolve_gnu_make()``, falling back to
     ``make test``) when ``<subproject>/Makefile`` or ``GNUmakefile`` defines
     a ``test:`` target.

  Args:
    repo_root: Repository root directory.
    subproject: Relative subproject directory (default ``'.'``).
    explicit_cmd: Optional explicit command override.

  Returns:
    Tuple of ``(abs_subproject, rel_subproject, resolved_command)``.
    ``resolved_command`` is an empty string when no command could be resolved.

  Raises:
    ValueError: If ``subproject`` is invalid or escapes ``repo_root``.
  """
  abs_repo = os.path.abspath(repo_root)
  abs_sub, rel_sub = _validate_subproject(abs_repo, subproject)

  cleaned_explicit = (explicit_cmd or "").strip()
  if cleaned_explicit:
    return abs_sub, rel_sub, cleaned_explicit

  cfg = resolve_workflow_config(workspace_dir=abs_repo)
  cfg_testing = cfg.get("testing") if isinstance(cfg, dict) else None
  if isinstance(cfg_testing, dict):
    cfg_cmd = cfg_testing.get("regressionCommand")
    if isinstance(cfg_cmd, str) and cfg_cmd.strip():
      return abs_sub, rel_sub, cfg_cmd.strip()

  if _makefile_has_test_target(abs_sub):
    make_bin = resolve_gnu_make()
    if not make_bin:
      return abs_sub, rel_sub, "make test"
    base_name = os.path.basename(make_bin)
    which_bin = shutil.which(base_name) if base_name in ("make", "gmake") else None
    if which_bin and os.path.normpath(which_bin) == os.path.normpath(make_bin):
      return abs_sub, rel_sub, f"{base_name} test"
    return abs_sub, rel_sub, f"{shlex.quote(make_bin)} test"

  return abs_sub, rel_sub, ""


def format_regression_success_summary(receipt: Mapping[str, Any]) -> str:
  """Formats the concise stdout summary emitted by ``verify-regression``.

  Returns ``"Regression verified."`` on clean or zero-pack runs, appends
  explicit sync notices when fast-forward or ephemeral trial-merge ran (or
  when fast-forward was skipped, guiding agents to ``prepare-sync``), and
  appends an explicit ``ADVISORY_PACK_REPORT`` notice when a sealed advisory
  report was generated so agents surface advisory crashes and warnings directly
  in chat.

  Args:
    receipt: Sealed regression receipt dictionary returned by
      ``run_verify_regression``.

  Returns:
    Single-line summary string for gate stdout output.
  """
  parts = ["Regression verified."]
  upstream_ref = receipt.get("upstream_ref") or "origin/main"
  if receipt.get("fast_forward_synced") is True:
    prev_sha = str(receipt.get("previous_head_sha") or "")[:8]
    synced_sha = str(receipt.get("synced_head_sha") or "")[:8]
    parts.append(
        f"MAIN_SYNC_FAST_FORWARD: Fast-forwarded HEAD ({prev_sha} ->"
        f" {synced_sha}) to {upstream_ref} before regression."
    )
  elif receipt.get("trial_merge_verified") is True:
    skip_reason = str(receipt.get("fast_forward_skip_reason") or "skipped")
    tm_sha = str(receipt.get("trial_merge_upstream_sha") or "")[:8]
    parts.append(
        f"MAIN_SYNC_TRIAL_MERGE: Skipped fast-forward ({skip_reason})."
        f" Verified combined working tree + {upstream_ref} ({tm_sha}) in"
        " ephemeral worktree. For dirty overlapping trees, run 'make -f"
        " .workflow/state/Makefile prepare-sync' instead of blocked 'git stash"
        " push' (SCAR-GIT-0031)."
    )
  elif receipt.get("fast_forward_skip_reason"):
    skip_reason = str(receipt.get("fast_forward_skip_reason"))
    parts.append(
        f"MAIN_SYNC_FF_SKIPPED: Skipped fast-forward against {upstream_ref}"
        f" ({skip_reason}). For dirty overlapping trees, run 'make -f"
        " .workflow/state/Makefile prepare-sync' instead of blocked 'git stash"
        " push' (SCAR-GIT-0031)."
    )

  report_rel = receipt.get("advisoryReportPath")
  report_sha = receipt.get("advisoryReportSha256")
  if (
      isinstance(report_rel, str)
      and report_rel
      and isinstance(report_sha, str)
      and report_sha
  ):
    compliance = receipt.get("packCompliance")
    diags = (
        compliance.get("advisoryDiagnostics")
        if isinstance(compliance, Mapping)
        else None
    )
    count = len(diags) if isinstance(diags, list) else 0
    parts.append(
        f"ADVISORY_PACK_REPORT: {report_rel} "
        f"({count} advisory diagnostic(s); mirror verbatim to <brain>/advisory_pack_report.md "
        "and summarize every advisory crash or warning in chat)."
    )
  return " ".join(parts)


def compute_regression_seal(
    *,
    schema_version: int,
    subproject: str,
    regression_cmd: str,
    exit_code: int,
    verified: bool,
    tree_hash: str,
    head_sha: str,
    toolchain_hash: str,
    makefile_sha256: str,
    static_checks_included: Optional[bool] = None,
    pack_compliance: Optional[Dict[str, Any]] = None,
    advisory_report_sha256: Optional[str] = None,
    sync_metadata: Optional[Mapping[str, Any]] = None,
) -> str:
  """Computes canonical SHA-256 seal over regression receipt fields.

  Args:
    schema_version: Receipt schema version integer.
    subproject: Normalized relative subproject path.
    regression_cmd: Exact regression command executed.
    exit_code: Command exit code (0 on pass).
    verified: Boolean verification status.
    tree_hash: Working-tree Git Merkle hash.
    head_sha: Git HEAD commit SHA at verification time.
    toolchain_hash: Core Makeflow governance toolchain SHA-256 digest.
    makefile_sha256: Canonical .workflow/state/Makefile SHA-256 digest.
    static_checks_included: Optional boolean indicating whether the regression
      command already executed Makeflow static checks (``ast-lint`` and
      ``semgrep-check`` via ``test-static``). Included in the seal when not None.
    pack_compliance: Optional Scar Pack compliance metadata dictionary.
      Included in the seal only when packs are active (omitted on empty-config
      fast no-op path for byte-identical seals).
    advisory_report_sha256: Optional SHA-256 digest of deterministic
      ``.workflow/state/30_advisory_pack_report.md``. Included in the seal only
      when advisory diagnostics are present.
    sync_metadata: Optional mapping of pre-regression sync metadata fields
      (``fast_forward_synced``, ``previous_head_sha``, ``synced_head_sha``,
      ``upstream_ref``, ``fast_forward_skip_reason``, ``trial_merge_verified``,
      ``trial_merge_upstream_sha``). Included in the seal when not None.

  Returns:
    Hexadecimal SHA-256 digest string.
  """
  payload: Dict[str, Any] = {
      "exit_code": exit_code,
      "head_sha": head_sha,
      "makefile_sha256": makefile_sha256,
      "regression_cmd": regression_cmd,
      "schema_version": schema_version,
      "subproject": subproject,
      "toolchain_hash": toolchain_hash,
      "tree_hash": tree_hash,
      "verified": verified,
  }
  if static_checks_included is not None:
    payload["static_checks_included"] = static_checks_included
  if pack_compliance is not None:
    payload["packCompliance"] = pack_compliance
  if advisory_report_sha256 is not None:
    payload["advisoryReportSha256"] = advisory_report_sha256
  if sync_metadata is not None:
    for key in SYNC_METADATA_KEYS:
      payload[key] = sync_metadata.get(key)
  canonical = json.dumps(
      payload,
      sort_keys=True,
      separators=(",", ":"),
  )
  return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _check_state_makefile_integrity(repo_root: str) -> Tuple[bool, str, str]:
  """Computes canonical state Makefile SHA-256 and verifies live disk content.

  Args:
    repo_root: Repository root directory.

  Returns:
    Tuple of ``(is_valid, canonical_sha256, error_detail)``.
  """
  from lib.gates.workflow_gates import generate_state_makefile

  canonical = generate_state_makefile(repo_root)
  canonical_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
  mk_path = os.path.join(repo_root, ".workflow", "state", "Makefile")
  if os.path.exists(mk_path):
    try:
      with open(mk_path, "r", encoding="utf-8") as f:
        live_content = f.read()
    except OSError as exc:
      return False, canonical_sha, f"Failed to read {mk_path}: {exc}"
    if live_content != canonical:
      return (
          False,
          canonical_sha,
          ".workflow/state/Makefile does not match canonical synthesis template.",
      )
  return True, canonical_sha, ""


def _terminate_process_tree(proc: subprocess.Popen) -> None:
  """Terminates a spawned shell process group and waits for all members to exit.

  Delegates to ``terminate_child_process_group`` so shell-forked grandchildren
  receive ``SIGTERM``, escalate to ``SIGKILL`` if needed, and fully exit
  (``ESRCH``) before callers release ``slot-0.lock``.

  Args:
    proc: Running subprocess.Popen instance.
  """
  from lib.host_lock import terminate_child_process_group

  terminate_child_process_group(proc)


def _run_regression_shell(
    cmd: str,
    cwd: str,
    timeout_seconds: float,
    *,
    extra_env: Optional[Mapping[str, str]] = None,
) -> Tuple[Optional[subprocess.CompletedProcess], str]:
  """Runs a regression shell command with process-group timeout cleanup.

  Args:
    cmd: Shell command string executed via ``/bin/sh -c``.
    cwd: Working directory for command execution.
    timeout_seconds: Positive finite timeout in seconds.
    extra_env: Optional extra environment variables merged onto the sanitized
      subprocess environment.

  Returns:
    Tuple of ``(completed_process, error_message)``. ``completed_process`` is
    None on timeout or launch error.
  """
  env = sanitize_make_subprocess_env(os.environ)
  if extra_env:
    for key, val in extra_env.items():
      env[str(key)] = str(val)
  env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
  proc: Optional[subprocess.Popen] = None
  completed_normally = False
  prev_handlers: Dict[int, Any] = {}

  def _handle_termination_signal(signum: int, _frame: Any) -> None:
    if proc is not None:
      _terminate_process_tree(proc)
    raise SystemExit(128 + signum)

  try:
    if os.name != "nt":
      for sig in (signal.SIGTERM, signal.SIGINT):
        try:
          prev_handlers[sig] = signal.signal(sig, _handle_termination_signal)
        except ValueError:
          break
    proc = subprocess.Popen(
        ["/bin/sh", "-c", cmd],
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=(os.name != "nt"),
    )
    try:
      stdout_data, stderr_data = proc.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
      _terminate_process_tree(proc)
      try:
        proc.communicate(timeout=5)
      except (subprocess.SubprocessError, OSError):
        pass
      return None, f"Regression command timed out after {timeout_seconds}s: {cmd}"
    completed_normally = True
    return (
        subprocess.CompletedProcess(
            args=["/bin/sh", "-c", cmd],
            returncode=proc.returncode,
            stdout=stdout_data,
            stderr=stderr_data,
        ),
        "",
    )
  except (subprocess.SubprocessError, OSError) as exc:
    return None, f"Failed to execute regression command ({cmd}): {exc}"
  finally:
    if proc is not None:
      if not completed_normally:
        _terminate_process_tree(proc)
      for stream in (proc.stdout, proc.stderr):
        if stream is not None:
          try:
            stream.close()
          except OSError:
            pass
    for sig, prev in prev_handlers.items():
      try:
        signal.signal(sig, prev)
      except ValueError:
        pass


def _unlink_receipt(receipt_path: str) -> None:
  """Removes a stale regression receipt file when present.

  Args:
    receipt_path: Absolute path to 30_regression_receipt.json.
  """
  if os.path.isfile(receipt_path):
    try:
      os.unlink(receipt_path)
    except OSError:
      pass


def _unlink_failure_log(log_path: str) -> None:
  """Removes a stale regular-file regression failure log when present.

  Never follows or unlinks symlinks so external targets remain untouched.

  Args:
    log_path: Absolute path to ``.workflow/state/30_regression_failure.log``.
  """
  if os.path.isfile(log_path) and not os.path.islink(log_path):
    try:
      os.unlink(log_path)
    except OSError:
      pass


def extract_regression_failure_summary(
    stdout: str,
    stderr: str,
    *,
    max_lines: int = 8,
    max_chars: int = 600,
) -> str:
  """Extracts failing test summary lines from captured regression output.

  Scans combined ``stderr`` and ``stdout`` for test failure headers (unittest
  ``FAIL:``/``ERROR:``, pytest ``FAILED``/summary lines, Go/Cargo/Jest/TAP
  failure headers, assertion/exception headers, and inner ``TRIGGER:`` lines),
  ignoring Vector 4 Reflex borders and generic Make exit footers. Falls back to
  trailing non-noise lines when no structured failure headers match.

  Args:
    stdout: Captured standard output from the failed regression subprocess.
    stderr: Captured standard error from the failed regression subprocess.
    max_lines: Maximum number of summary lines included in the preview.
    max_chars: Maximum character length of the returned single-line preview.

  Returns:
    Bounded single-line summary string, or empty string when both streams are
    empty.
  """
  if max_lines <= 0 or max_chars <= 0:
    return ""

  combined_lines: List[str] = []
  for stream in (stderr or "", stdout or ""):
    for raw in stream.splitlines():
      line = _single_line(raw)
      if line:
        combined_lines.append(line)

  if not combined_lines:
    return ""

  tier1: List[str] = []
  tier2: List[str] = []
  seen: Set[str] = set()

  for line in combined_lines:
    if line in seen:
      continue
    if any(pat.search(line) for pat in _FAILURE_TIER1_PATTERNS):
      seen.add(line)
      tier1.append(line)
    elif any(pat.search(line) for pat in _FAILURE_TIER2_PATTERNS):
      seen.add(line)
      tier2.append(line)

  selected: List[str] = []
  for bucket in (tier1, tier2):
    for item in bucket:
      if len(selected) >= max_lines:
        break
      selected.append(item)
    if len(selected) >= max_lines:
      break

  if not selected:
    non_noise = [
        ln
        for ln in combined_lines
        if not any(pat.search(ln) for pat in _FAILURE_NOISE_PATTERNS)
    ]
    tail_source = non_noise if non_noise else combined_lines
    selected = tail_source[-max_lines:]

  joined = " | ".join(selected)
  if len(joined) <= max_chars:
    return joined
  if max_chars <= 3:
    return joined[:max_chars]
  return joined[: max_chars - 3].rstrip() + "..."


def write_regression_failure_log(
    log_path: str,
    *,
    command: str,
    subproject: str,
    exit_code: int,
    stdout: str,
    stderr: str,
    mode: str = "direct",
) -> Optional[str]:
  """Atomically persists full regression failure output to disk.

  Refuses symlinks and directories so arbitrary external paths can never be
  overwritten. Uses ``atomic_write_text`` (temporary file, fsync, and
  ``os.replace``) to avoid partial logs (SCAR-TOOL-0013).

  Args:
    log_path: Destination file path (typically
      ``.workflow/state/30_regression_failure.log``).
    command: Executed regression command string.
    subproject: Normalized relative subproject path.
    exit_code: Non-zero subprocess exit code.
    stdout: Full captured standard output text.
    stderr: Full captured standard error text.
    mode: Execution context label (for example ``"direct"`` or
      ``"trial-merge"``).

  Returns:
    ``None`` on success, or an error description string when persistence fails.
  """
  if os.path.islink(log_path):
    return f"Refusing to write regression failure log to symlink: {log_path}"
  if os.path.isdir(log_path):
    return f"Refusing to write regression failure log to directory: {log_path}"

  parent_dir = os.path.dirname(os.path.abspath(log_path))
  if os.path.islink(parent_dir):
    return f"Refusing to write regression failure log inside symlink directory: {parent_dir}"
  grandparent_dir = os.path.dirname(parent_dir)
  if os.path.basename(grandparent_dir) == ".workflow" and os.path.islink(
      grandparent_dir
  ):
    return f"Refusing to write regression failure log inside symlink directory: {grandparent_dir}"

  timestamp = datetime.now(timezone.utc).isoformat()
  stdout_body = stdout or ""
  stderr_body = stderr or ""
  if stdout_body and not stdout_body.endswith("\n"):
    stdout_body += "\n"
  if stderr_body and not stderr_body.endswith("\n"):
    stderr_body += "\n"

  content = (
      f"# Makeflow Regression Failure Log\n"
      f"timestamp: {timestamp}\n"
      f"mode: {mode}\n"
      f"subproject: {subproject}\n"
      f"command: {command}\n"
      f"exit_code: {exit_code}\n\n"
      f"=== STDOUT ===\n"
      f"{stdout_body}\n"
      f"=== STDERR ===\n"
      f"{stderr_body}"
  )
  try:
    atomic_write_text(
        log_path,
        content,
        prefix=".tmp_regression_failure_",
        suffix=".log",
    )
    return None
  except OSError as exc:
    return str(exc)


def _write_receipt_atomic(
    receipt_path: str, receipt: Dict[str, Any]
) -> Optional[str]:
  """Atomically writes receipt JSON using tempfile and os.replace.

  Args:
    receipt_path: Destination receipt file path.
    receipt: Receipt payload dictionary.

  Returns:
    None on success, or an error string on OSError.
  """
  tmp_path: Optional[str] = None
  try:
    receipt_dir = os.path.dirname(receipt_path)
    os.makedirs(receipt_dir, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=receipt_dir,
        prefix=".tmp_regression_receipt_",
        suffix=".json",
        delete=False,
    ) as tmp_file:
      tmp_path = tmp_file.name
      json.dump(receipt, tmp_file, indent=2, sort_keys=True)
      tmp_file.write("\n")
      tmp_file.flush()
      os.fsync(tmp_file.fileno())
    os.replace(tmp_path, receipt_path)
    tmp_path = None
    return None
  except OSError as exc:
    if tmp_path is not None:
      try:
        os.unlink(tmp_path)
      except OSError:
        pass
    return str(exc)


def _resolve_timeout(
    repo_root: str, timeout_seconds: Optional[float]
) -> Tuple[Optional[float], str]:
  """Resolves and validates regression command timeout in seconds.

  Args:
    repo_root: Repository root directory.
    timeout_seconds: Optional explicit timeout override.

  Returns:
    Tuple of ``(timeout_float, error_message)``.
  """
  if timeout_seconds is not None:
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or not math.isfinite(float(timeout_seconds))
        or float(timeout_seconds) <= 0
    ):
      return None, f"Invalid timeout_seconds: {timeout_seconds}"
    return float(timeout_seconds), ""

  cfg = resolve_workflow_config(workspace_dir=repo_root)
  cfg_testing = cfg.get("testing") if isinstance(cfg, dict) else None
  if isinstance(cfg_testing, dict):
    val = cfg_testing.get("regressionTimeoutSeconds")
    if (
        not isinstance(val, bool)
        and isinstance(val, (int, float))
        and math.isfinite(float(val))
        and float(val) >= 1
    ):
      return float(val), ""
  return DEFAULT_REGRESSION_TIMEOUT_SECONDS, ""


def _resolve_sync_regression_flags(repo_root: str) -> Tuple[bool, bool]:
  """Resolves ``(autoFastForwardBeforeRegression, trialMergeBeforeRegressionOnSkip)``."""
  cfg = resolve_workflow_config(workspace_dir=repo_root)
  cfg_sync = cfg.get("sync") if isinstance(cfg, dict) else None
  if not isinstance(cfg_sync, dict):
    return True, True
  raw_ff = cfg_sync.get("autoFastForwardBeforeRegression")
  raw_tm = cfg_sync.get("trialMergeBeforeRegressionOnSkip")
  return (
      raw_ff if isinstance(raw_ff, bool) else True,
      raw_tm if isinstance(raw_tm, bool) else True,
  )


def _resolve_host_test_lock_config(repo_root: str) -> Tuple[bool, float]:
  """Resolves ``(serializeHostTests, testLockWaitSeconds)`` from workflow config."""
  from lib.concurrency_gate import extract_host_test_lock_settings

  cfg = resolve_workflow_config(workspace_dir=repo_root)
  cfg_testing = cfg.get("testing") if isinstance(cfg, dict) else None
  return extract_host_test_lock_settings(cfg_testing)


def _validate_sync_metadata_fields(
    receipt: Mapping[str, Any],
) -> Tuple[bool, Optional[Dict[str, Any]]]:
  """Validates optional sync metadata fields on ``30_regression_receipt.json``."""
  present = [key for key in SYNC_METADATA_KEYS if key in receipt]
  if not present:
    return True, None
  if len(present) != len(SYNC_METADATA_KEYS):
    return False, None
  bool_keys = ("fast_forward_synced", "trial_merge_verified")
  str_or_none_keys = (
      "previous_head_sha",
      "synced_head_sha",
      "upstream_ref",
      "fast_forward_skip_reason",
      "trial_merge_upstream_sha",
  )
  extracted: Dict[str, Any] = {}
  for key in bool_keys:
    val = receipt.get(key)
    if not isinstance(val, bool):
      return False, None
    extracted[key] = val
  for key in str_or_none_keys:
    val = receipt.get(key)
    if val is not None and not isinstance(val, str):
      return False, None
    extracted[key] = val
  return True, extracted


def run_verify_regression(
    repo_root: str,
    *,
    explicit_cmd: str = "",
    subproject: str = ".",
    timeout_seconds: Optional[float] = None,
    no_fetch: bool = False,
    allow_fast_forward: bool = True,
) -> Tuple[bool, Dict[str, Any]]:
  """Runs the full subproject regression suite and seals 30_regression_receipt.json.

  Verifies state Makefile integrity, resolves the regression command and timeout,
  inspects upstream ``origin/main`` sync (blocking ``CONFLICT`` under
  ``SCAR-GIT-0020``, auto fast-forwarding disjoint ``BEHIND_CLEAN`` trees when
  enabled and permitted, or falling back to an ephemeral detached worktree
  trial-merge when fast-forward is skipped), unlinks any stale regular-file
  ``.workflow/state/30_regression_failure.log`` before computing
  ``before_tree_hash`` (preventing false ``REGRESSION_WORKSPACE_MUTATED`` errors
  in unignored consumer repositories), executes the command once, rejects any
  live working-tree mutation during execution, and atomically writes the sealed
  receipt. On test failure, persists full captured ``stdout`` and ``stderr`` to
  ``.workflow/state/30_regression_failure.log`` and surfaces extracted failing
  test summary lines plus the log path in the Vector 4 Reflex payload. Any
  failure unlinks stale receipts.

  Args:
    repo_root: Repository root directory.
    explicit_cmd: Optional explicit regression command override.
    subproject: Relative subproject directory (default ``'.'``).
    timeout_seconds: Optional positive timeout in seconds.
    no_fetch: When True, inspects local remote-tracking refs without fetching
      ``origin``.
    allow_fast_forward: When False, disables live ``git merge --ff-only`` so
      locked-tree callers (such as Target 40 and Target 50 ``check-regression``)
      never mutate ``HEAD`` or ``approved_tree.txt`` (``SCAR-GIT-0023``).

  Returns:
    Tuple of ``(ok, payload)``. When ``ok`` is True, ``payload`` is the sealed
    receipt dictionary. When ``ok`` is False, ``payload`` contains ``scar_id``,
    ``code``, ``trigger``, ``rejected``, and ``reflex``.
  """
  from lib.gates.main_sync import (
      evaluate_main_sync_gate,
      try_fast_forward_before_regression,
  )
  from lib.guards.tdd_guard import compute_toolchain_hash

  abs_repo = os.path.abspath(repo_root)
  receipt_path = os.path.join(abs_repo, DEFAULT_REGRESSION_RECEIPT_REL)
  failure_log_path = os.path.join(abs_repo, DEFAULT_REGRESSION_FAILURE_LOG_REL)

  mk_ok, makefile_sha256, mk_err = _check_state_makefile_integrity(abs_repo)
  if not mk_ok:
    _unlink_receipt(receipt_path)
    return False, _failure_payload(
        scar_id="ARCH-0006",
        code="REGRESSION_RECEIPT_TAMPERED",
        trigger=mk_err,
        rejected="Running verify-regression with a tampered .workflow/state/Makefile.",
        reflex=(
            "Re-run 'python3 scripts/workflow_gates.py --repo-root . init-makefile'"
            " to restore the canonical Makefile, then re-run verify-regression."
        ),
    )

  try:
    abs_sub, rel_sub, resolved_cmd = resolve_regression_command(
        abs_repo, subproject=subproject, explicit_cmd=explicit_cmd
    )
  except ValueError as exc:
    _unlink_receipt(receipt_path)
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="INVALID_SUBPROJECT",
        trigger=str(exc),
        rejected="Running regression tests outside a valid subproject inside the repository.",
        reflex="Pass a valid relative subproject path inside the repository via SUBPROJECT or --subproject.",
    )

  if not resolved_cmd:
    _unlink_receipt(receipt_path)
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="MISSING_REGRESSION_COMMAND",
        trigger=(
            f"No regression command found for subproject '{rel_sub}' via"
            " REGRESSION_CMD, testing.regressionCommand, or Makefile test: target."
        ),
        rejected="Advancing past Target 30 without executing a full subproject regression suite.",
        reflex=(
            "Configure testing.regressionCommand in .workflow/config.json or pass"
            " REGRESSION_CMD='<full test command>' to verify-regression."
        ),
    )

  eff_timeout, to_err = _resolve_timeout(abs_repo, timeout_seconds)
  if eff_timeout is None:
    _unlink_receipt(receipt_path)
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_SUITE_FAILED",
        trigger=to_err,
        rejected="Running verify-regression with an invalid timeout value.",
        reflex="Provide a positive finite timeout via --timeout or testing.regressionTimeoutSeconds.",
    )

  head_sha, head_err = _git_head_sha(abs_repo)
  if not head_sha:
    _unlink_receipt(receipt_path)
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_SUITE_FAILED",
        trigger=f"Cannot resolve Git HEAD in {abs_repo}: {head_err}",
        rejected="Sealing a regression receipt outside a valid Git repository with at least one commit.",
        reflex="Run verify-regression inside a valid Git repository checkout with an initial commit.",
    )

  auto_ff_enabled, trial_merge_on_skip_enabled = _resolve_sync_regression_flags(
      abs_repo
  )
  sync_res = try_fast_forward_before_regression(
      abs_repo,
      auto_fast_forward=(auto_ff_enabled and allow_fast_forward),
      no_fetch=no_fetch,
  )
  if sync_res.status == "CONFLICT":
    _unlink_receipt(receipt_path)
    conflict_dec = evaluate_main_sync_gate(
        sync_res.sync, integration_mode="rebase"
    )
    gf = conflict_dec.failure
    if gf is not None:
      return False, _failure_payload(
          scar_id=gf.scar_id,
          code=gf.code,
          trigger=gf.trigger,
          rejected=gf.rejected,
          reflex=gf.reflex,
      )
    return False, _failure_payload(
        scar_id="GIT-0020",
        code="UPSTREAM_MAIN_CONFLICT",
        trigger="Branch conflicts with upstream main.",
        rejected="Running verify-regression against a conflicted upstream base.",
        reflex="Stop without altering Git state (SCAR-GIT-0025) and resolve upstream conflicts.",
    )

  if sync_res.fast_forward_synced:
    head_sha, head_err = _git_head_sha(abs_repo)
    if not head_sha:
      _unlink_receipt(receipt_path)
      return False, _failure_payload(
          scar_id="TEST-0012",
          code="REGRESSION_SUITE_FAILED",
          trigger=f"Cannot resolve Git HEAD after fast-forward in {abs_repo}: {head_err}",
          rejected="Sealing a regression receipt without a verified post-fast-forward HEAD SHA.",
          reflex="Verify Git repository state and re-run verify-regression.",
      )
    if not (explicit_cmd or "").strip():
      try:
        abs_sub, rel_sub, resolved_cmd = resolve_regression_command(
            abs_repo, subproject=subproject, explicit_cmd=""
        )
      except ValueError as exc:
        _unlink_receipt(receipt_path)
        return False, _failure_payload(
            scar_id="TEST-0012",
            code="INVALID_SUBPROJECT",
            trigger=str(exc),
            rejected="Running regression tests outside a valid subproject inside the repository.",
            reflex="Pass a valid relative subproject path inside the repository via SUBPROJECT or --subproject.",
        )
      if not resolved_cmd:
        _unlink_receipt(receipt_path)
        return False, _failure_payload(
            scar_id="TEST-0012",
            code="MISSING_REGRESSION_COMMAND",
            trigger=(
                f"No regression command found for subproject '{rel_sub}' after"
                " fast-forward via REGRESSION_CMD, testing.regressionCommand,"
                " or Makefile test: target."
            ),
            rejected="Advancing past Target 30 without executing a full subproject regression suite.",
            reflex=(
                "Configure testing.regressionCommand in .workflow/config.json or pass"
                " REGRESSION_CMD='<full test command>' to verify-regression."
            ),
        )
    if timeout_seconds is None:
      eff_timeout, to_err = _resolve_timeout(abs_repo, None)
      if eff_timeout is None:
        _unlink_receipt(receipt_path)
        return False, _failure_payload(
            scar_id="TEST-0012",
            code="REGRESSION_SUITE_FAILED",
            trigger=to_err,
            rejected="Running verify-regression with an invalid timeout value.",
            reflex="Provide a positive finite timeout via --timeout or testing.regressionTimeoutSeconds.",
        )

  sync_metadata: Optional[Dict[str, Any]] = None
  if sync_res.status != "NO_REMOTE":
    sync_metadata = {
        "fast_forward_synced": bool(sync_res.fast_forward_synced),
        "previous_head_sha": (
            sync_res.previous_head_sha if sync_res.fast_forward_synced else None
        ),
        "synced_head_sha": (
            head_sha if sync_res.fast_forward_synced else None
        ),
        "upstream_ref": sync_res.upstream_ref,
        "fast_forward_skip_reason": sync_res.fast_forward_skip_reason,
        "trial_merge_verified": False,
        "trial_merge_upstream_sha": None,
    }
  use_trial_merge = (
      sync_res.status == "BEHIND_CLEAN"
      and not sync_res.fast_forward_synced
      and trial_merge_on_skip_enabled
      and bool(sync_res.upstream_sha)
  )

  # Unlink stale regular-file failure log BEFORE computing before_tree_hash so
  # unignored consumer repos never trigger false REGRESSION_WORKSPACE_MUTATED
  # errors and trial-merge snapshots stay clean (GH-905).
  _unlink_failure_log(failure_log_path)

  try:
    before_tree_hash = compute_working_tree_hash(abs_repo)
  except (RuntimeError, OSError) as exc:
    _unlink_receipt(receipt_path)
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_SUITE_FAILED",
        trigger=f"Failed to compute working-tree hash before regression run: {exc}",
        rejected="Sealing a regression receipt without a verified Git Merkle tree hash.",
        reflex="Ensure Git repository metadata is readable and re-run verify-regression.",
    )

  from lib.concurrency_gate import (
      ConcurrencyGateTimeoutError,
      acquire_host_test_lock,
      build_host_test_lock_child_env,
  )

  serialize_host_tests, lock_wait_seconds = _resolve_host_test_lock_config(
      abs_repo
  )
  with contextlib.ExitStack() as lock_stack:
    try:
      host_lease = lock_stack.enter_context(
          acquire_host_test_lock(
              workspace_path=abs_repo,
              wait_seconds=lock_wait_seconds,
              serialize_enabled=serialize_host_tests,
          )
      )
    except ConcurrencyGateTimeoutError as exc:
      _unlink_receipt(receipt_path)
      return False, _failure_payload(
          scar_id="SYS-0008",
          code="HOST_TEST_LOCK_TIMEOUT",
          trigger=str(exc),
          rejected=(
              "Executing verify-regression while another session holds the host"
              " make-test lock past testing.testLockWaitSeconds."
          ),
          reflex=(
              "Wait for the active test session to finish, raise"
              " testing.testLockWaitSeconds in .workflow/config.json, or set"
              " MAKEFLOW_DISABLE_TEST_LOCK=1 in isolated containers."
          ),
      )
    except PermissionError as exc:
      _unlink_receipt(receipt_path)
      return False, _failure_payload(
          scar_id="SYS-0008",
          code="HOST_TEST_LOCK_ERROR",
          trigger=str(exc),
          rejected=(
              "Acquiring the per-host make-test lock in an unsafe or unowned"
              " lock directory."
          ),
          reflex=(
              "Verify ownership and 0o700 permissions on WORKFLOW_HOST_LOCK_DIR"
              " or /tmp/makeflow-locks-<uid>, remove any symlink, and re-run"
              " verify-regression."
          ),
      )

    child_extra_env = build_host_test_lock_child_env(
        host_lease, serialize_host_tests
    )

    if use_trial_merge and sync_res.upstream_sha:
      from lib.gates.trial_merge import run_working_tree_trial_merge

      tm_dec = run_working_tree_trial_merge(
          abs_repo,
          head_sha=head_sha,
          tree_hash=before_tree_hash,
          upstream_sha=sync_res.upstream_sha,
          upstream_ref=sync_res.upstream_ref or "origin/main",
          behind_count=sync_res.behind_count,
          rel_sub=rel_sub,
          resolved_cmd=resolved_cmd,
          timeout_seconds=eff_timeout,
          extra_env=child_extra_env,
      )
      if not tm_dec.ok:
        _unlink_receipt(receipt_path)
        gf = tm_dec.failure
        if gf is not None:
          return False, _failure_payload(
              scar_id=gf.scar_id,
              code=gf.code,
              trigger=gf.trigger,
              rejected=gf.rejected,
              reflex=gf.reflex,
          )
        return False, _failure_payload(
            scar_id="GIT-0020",
            code="TRIAL_MERGE_SEMANTIC_CONFLICT",
            trigger="Ephemeral trial-merge regression verification failed.",
            rejected="Sealing a regression receipt when the combined tree fails tests.",
            reflex="Inspect upstream commits and use prepare-sync to integrate origin/main.",
        )
      if sync_metadata is not None:
        sync_metadata["trial_merge_verified"] = True
        sync_metadata["trial_merge_upstream_sha"] = sync_res.upstream_sha
    else:
      proc, exec_err = _run_regression_shell(
          resolved_cmd, abs_sub, eff_timeout, extra_env=child_extra_env
      )
      if proc is None:
        _unlink_receipt(receipt_path)
        log_err = write_regression_failure_log(
            failure_log_path,
            command=resolved_cmd,
            subproject=rel_sub,
            exit_code=124,
            stdout="",
            stderr=exec_err,
            mode="direct",
        )
        log_note = (
            f" Full log: {DEFAULT_REGRESSION_FAILURE_LOG_REL}."
            if log_err is None
            else (
                f" (Failed to persist {DEFAULT_REGRESSION_FAILURE_LOG_REL}:"
                f" {_single_line(log_err)})"
            )
        )
        reflex_prefix = (
            f"Inspect {DEFAULT_REGRESSION_FAILURE_LOG_REL}, fix"
            if log_err is None
            else "Fix"
        )
        return False, _failure_payload(
            scar_id="TEST-0012",
            code="REGRESSION_SUITE_FAILED",
            trigger=f"{exec_err}{log_note}",
            rejected="Advancing to Target 40 when the full regression suite timed out or failed to launch.",
            reflex=(
                f"{reflex_prefix} hangs or runner"
                " errors in the active subproject, and re-run verify-regression."
            ),
        )

      if proc.returncode != 0:
        _unlink_receipt(receipt_path)
        log_err = write_regression_failure_log(
            failure_log_path,
            command=resolved_cmd,
            subproject=rel_sub,
            exit_code=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            mode="direct",
        )
        summary = extract_regression_failure_summary(
            proc.stdout or "", proc.stderr or ""
        )
        summary_part = f" Failing summary: {summary}." if summary else ""
        log_part = (
            f" Full log: {DEFAULT_REGRESSION_FAILURE_LOG_REL}."
            if log_err is None
            else (
                f" (Failed to persist {DEFAULT_REGRESSION_FAILURE_LOG_REL}:"
                f" {_single_line(log_err)})"
            )
        )
        reflex_prefix = (
            f"Inspect {DEFAULT_REGRESSION_FAILURE_LOG_REL}, fix"
            if log_err is None
            else "Fix"
        )
        return False, _failure_payload(
            scar_id="TEST-0012",
            code="REGRESSION_SUITE_FAILED",
            trigger=(
                f"Full regression command '{resolved_cmd}' in '{rel_sub}'"
                f" exited {proc.returncode}.{summary_part}{log_part}"
            ),
            rejected="Locking approved_tree.txt or entering Target 40 while subproject regression tests fail.",
            reflex=(
                f"{reflex_prefix} all failing"
                " regression tests in the active subproject, and re-run"
                " verify-regression."
            ),
        )

  try:
    after_tree_hash = compute_working_tree_hash(abs_repo)
  except (RuntimeError, OSError) as exc:
    _unlink_receipt(receipt_path)
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_SUITE_FAILED",
        trigger=f"Failed to compute working-tree hash after regression run: {exc}",
        rejected="Sealing a regression receipt when post-test tree verification fails.",
        reflex="Ensure Git repository metadata remains intact during tests and re-run verify-regression.",
    )

  if after_tree_hash != before_tree_hash:
    _unlink_receipt(receipt_path)
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_WORKSPACE_MUTATED",
        trigger=(
            f"Regression command '{resolved_cmd}' mutated workspace files"
            f" (before={before_tree_hash}, after={after_tree_hash})."
        ),
        rejected="Sealing a regression receipt when tests create, modify, or delete workspace files.",
        reflex=(
            "Make tests hermetic by writing temporary files to tempfile.TemporaryDirectory(),"
            " clean leaked files, and re-run verify-regression."
        ),
    )

  from lib.packs.compliance import evaluate_pack_compliance

  pack_eval = evaluate_pack_compliance(
      workspace_dir=abs_repo,
      phase="diff",
      run_gates=True,
  )
  pack_compliance_payload: Optional[Dict[str, Any]] = None
  if not pack_eval.is_noop:
    if not pack_eval.ok:
      _unlink_receipt(receipt_path)
      err_code = pack_eval.error_code or "PACK_GATE_FAILED"
      err_detail = "; ".join(pack_eval.errors) or "Active Scar Pack verification failed."
      return False, _failure_payload(
          scar_id="TEST-0010",
          code=err_code,
          trigger=err_detail,
          rejected="Sealing 30_regression_receipt.json while strict Scar Pack gates or waiver policies fail.",
          reflex=(
              "Fix failing strict pack gates or invalid waivers in .workflow/state/ticket_packs.json,"
              " then re-run verify-regression."
          ),
      )
    try:
      after_gates_tree_hash = compute_working_tree_hash(abs_repo)
    except (RuntimeError, OSError) as exc:
      _unlink_receipt(receipt_path)
      return False, _failure_payload(
          scar_id="TEST-0012",
          code="REGRESSION_SUITE_FAILED",
          trigger=f"Failed to compute working-tree hash after pack gates: {exc}",
          rejected="Sealing a regression receipt when post-gate tree verification fails.",
          reflex="Ensure Git repository metadata remains intact during pack gates and re-run verify-regression.",
      )
    if after_gates_tree_hash != before_tree_hash:
      _unlink_receipt(receipt_path)
      return False, _failure_payload(
          scar_id="TEST-0012",
          code="REGRESSION_WORKSPACE_MUTATED",
          trigger=(
              f"Active Scar Pack gates mutated workspace files"
              f" (before={before_tree_hash}, after={after_gates_tree_hash})."
          ),
          rejected="Sealing a regression receipt when custom pack gates mutate workspace files.",
          reflex="Keep custom pack gates read-only, clean leaked files, and re-run verify-regression.",
      )
    pack_compliance_payload = pack_eval.payload

  advisory_report_path = os.path.join(abs_repo, DEFAULT_ADVISORY_PACK_REPORT_REL)
  advisory_report_sha256: Optional[str] = None
  raw_adv_diags = (
      pack_compliance_payload.get("advisoryDiagnostics")
      if isinstance(pack_compliance_payload, dict)
      else None
  )
  if isinstance(raw_adv_diags, list) and raw_adv_diags:
    from lib.report_renderers import render_advisory_pack_report_markdown

    report_md = render_advisory_pack_report_markdown(
        pack_compliance_payload,
        tree_hash=before_tree_hash,
        head_sha=head_sha,
    )
    try:
      atomic_write_text(advisory_report_path, report_md)
    except OSError as exc:
      return False, _failure_payload(
          scar_id="TEST-0012",
          code="REGRESSION_SUITE_FAILED",
          trigger=f"Could not write advisory pack report to {advisory_report_path}: {exc}",
          rejected="Proceeding without a persisted deterministic advisory Scar Pack report.",
          reflex="Check write permissions on .workflow/state/ and re-run verify-regression.",
      )
    advisory_report_sha256 = hashlib.sha256(
        report_md.encode("utf-8")
    ).hexdigest()
  elif os.path.isfile(advisory_report_path):
    try:
      os.unlink(advisory_report_path)
    except OSError:
      pass

  toolchain_hash = compute_toolchain_hash(abs_repo)
  static_checks_included = _command_includes_static_checks(abs_sub, resolved_cmd)
  seal = compute_regression_seal(
      schema_version=RECEIPT_SCHEMA_VERSION,
      subproject=rel_sub,
      regression_cmd=resolved_cmd,
      exit_code=0,
      verified=True,
      tree_hash=before_tree_hash,
      head_sha=head_sha,
      toolchain_hash=toolchain_hash,
      makefile_sha256=makefile_sha256,
      static_checks_included=static_checks_included,
      pack_compliance=pack_compliance_payload,
      advisory_report_sha256=advisory_report_sha256,
      sync_metadata=sync_metadata,
  )
  receipt: Dict[str, Any] = {
      "exit_code": 0,
      "head_sha": head_sha,
      "makefile_sha256": makefile_sha256,
      "receipt_seal": seal,
      "regression_cmd": resolved_cmd,
      "schema_version": RECEIPT_SCHEMA_VERSION,
      "static_checks_included": static_checks_included,
      "subproject": rel_sub,
      "toolchain_hash": toolchain_hash,
      "tree_hash": before_tree_hash,
      "verified": True,
      "verified_at": datetime.now(timezone.utc).isoformat(),
  }
  if sync_metadata is not None:
    receipt.update(sync_metadata)
  if pack_compliance_payload is not None:
    receipt["packCompliance"] = pack_compliance_payload
  if advisory_report_sha256 is not None:
    receipt["advisoryReportPath"] = DEFAULT_ADVISORY_PACK_REPORT_REL
    receipt["advisoryReportSha256"] = advisory_report_sha256
  _unlink_failure_log(failure_log_path)
  write_err = _write_receipt_atomic(receipt_path, receipt)
  if write_err is not None:
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_SUITE_FAILED",
        trigger=f"Could not write regression receipt to {receipt_path}: {write_err}",
        rejected="Proceeding without a persisted regression verification receipt.",
        reflex="Check write permissions on .workflow/state/ and re-run verify-regression.",
    )
  return True, receipt


def verify_regression_receipt(
    repo_root: str,
    *,
    require_approved_tree_match: bool = True,
    expected_subproject: Optional[str] = None,
) -> Tuple[bool, Dict[str, Any]]:
  """Independently validates .workflow/state/30_regression_receipt.json against live ground truth.

  Checks receipt presence, schema integrity, canonical Makefile integrity, live
  governance toolchain hash, cryptographic SHA-256 seal via ``hmac.compare_digest``,
  live Git HEAD parity, optional expected subproject match, live working-tree Git
  Merkle hash, and optional ``approved_tree.txt`` parity.

  Args:
    repo_root: Repository root directory.
    require_approved_tree_match: When True and ``approved_tree.txt`` exists,
      requires ``receipt['tree_hash']`` to match ``approved_tree.txt``.
    expected_subproject: Optional explicit subproject path that must validate
      inside ``repo_root`` and match ``receipt['subproject']``.

  Returns:
    Tuple of ``(ok, payload)``. When ``ok`` is True, ``payload`` is the verified
    receipt dictionary. When ``ok`` is False, ``payload`` contains ``scar_id``,
    ``code``, ``trigger``, ``rejected``, and ``reflex``.
  """
  from lib.guards.tdd_guard import compute_toolchain_hash

  abs_repo = os.path.abspath(repo_root)
  norm_expected_sub: Optional[str] = None
  if expected_subproject is not None and str(expected_subproject).strip():
    try:
      _, norm_expected_sub = validate_subproject(abs_repo, str(expected_subproject))
    except ValueError as exc:
      return False, _failure_payload(
          scar_id="TEST-0012",
          code="INVALID_SUBPROJECT",
          trigger=str(exc),
          rejected="Verifying a regression receipt against an invalid or escaping subproject path.",
          reflex="Pass a valid subproject path inside the repository via SUBPROJECT or --subproject.",
      )

  receipt_path = os.path.join(abs_repo, DEFAULT_REGRESSION_RECEIPT_REL)
  if not os.path.isfile(receipt_path):
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="MISSING_REGRESSION_RECEIPT",
        trigger=f"Missing regression receipt at {receipt_path}.",
        rejected="Entering Target 40 adversarial review before verifying the full subproject regression suite.",
        reflex="Run 'make -f .workflow/state/Makefile verify-regression' in Target 30 before running adversarial-review.",
    )

  try:
    with open(receipt_path, "r", encoding="utf-8") as f:
      receipt = json.load(f)
  except (OSError, ValueError) as exc:
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_RECEIPT_TAMPERED",
        trigger=f"Malformed JSON in {receipt_path}: {exc}",
        rejected="Accepting a corrupted or manually edited regression receipt.",
        reflex="Re-run 'make -f .workflow/state/Makefile verify-regression' to generate a fresh sealed receipt.",
    )

  if not isinstance(receipt, dict):
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_RECEIPT_TAMPERED",
        trigger=f"Receipt root in {receipt_path} is not a JSON object.",
        rejected="Accepting an invalid regression receipt schema.",
        reflex="Re-run 'make -f .workflow/state/Makefile verify-regression' to generate a valid sealed receipt.",
    )

  schema_version = receipt.get("schema_version")
  verified = receipt.get("verified")
  exit_code = receipt.get("exit_code")
  regression_cmd = receipt.get("regression_cmd")
  subproject = receipt.get("subproject")
  tree_hash = receipt.get("tree_hash")
  head_sha = receipt.get("head_sha")
  toolchain_hash = receipt.get("toolchain_hash")
  makefile_sha256 = receipt.get("makefile_sha256")
  actual_seal = receipt.get("receipt_seal")
  has_static_flag = "static_checks_included" in receipt
  raw_static_flag = receipt.get("static_checks_included")
  static_flag_valid = (not has_static_flag) or isinstance(raw_static_flag, bool)
  has_pack_compliance = "packCompliance" in receipt
  raw_pack_compliance = receipt.get("packCompliance")
  pack_compliance_valid = (not has_pack_compliance) or isinstance(
      raw_pack_compliance, dict
  )
  has_adv_path = "advisoryReportPath" in receipt
  has_adv_sha = "advisoryReportSha256" in receipt
  raw_adv_path = receipt.get("advisoryReportPath")
  raw_adv_sha = receipt.get("advisoryReportSha256")
  adv_fields_valid = (has_adv_path == has_adv_sha) and (
      (not has_adv_sha)
      or (
          isinstance(raw_adv_path, str)
          and raw_adv_path == DEFAULT_ADVISORY_PACK_REPORT_REL
          and isinstance(raw_adv_sha, str)
          and bool(_SHA256_HEX_RE.match(raw_adv_sha))
      )
  )
  sync_fields_valid, parsed_sync_metadata = _validate_sync_metadata_fields(
      receipt
  )

  fields_valid = (
      not isinstance(schema_version, bool)
      and schema_version == RECEIPT_SCHEMA_VERSION
      and verified is True
      and not isinstance(exit_code, bool)
      and exit_code == 0
      and isinstance(regression_cmd, str)
      and bool(regression_cmd.strip())
      and isinstance(subproject, str)
      and bool(subproject.strip())
      and isinstance(tree_hash, str)
      and bool(tree_hash.strip())
      and isinstance(head_sha, str)
      and bool(head_sha.strip())
      and isinstance(toolchain_hash, str)
      and bool(toolchain_hash.strip())
      and isinstance(makefile_sha256, str)
      and bool(makefile_sha256.strip())
      and isinstance(actual_seal, str)
      and bool(actual_seal.strip())
      and static_flag_valid
      and pack_compliance_valid
      and adv_fields_valid
      and sync_fields_valid
  )
  if not fields_valid:
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_RECEIPT_TAMPERED",
        trigger=f"Receipt {receipt_path} has missing, invalid, or unverified fields.",
        rejected="Accepting an unverified or altered regression receipt.",
        reflex="Re-run 'make -f .workflow/state/Makefile verify-regression' without manual receipt edits.",
    )

  mk_ok, canonical_mk_sha, mk_err = _check_state_makefile_integrity(abs_repo)
  if not mk_ok or not hmac.compare_digest(makefile_sha256, canonical_mk_sha):
    detail = mk_err or "Sealed makefile_sha256 does not match canonical .workflow/state/Makefile."
    return False, _failure_payload(
        scar_id="ARCH-0006",
        code="REGRESSION_RECEIPT_TAMPERED",
        trigger=detail,
        rejected="Accepting a regression receipt when .workflow/state/Makefile was tampered or out of sync.",
        reflex=(
            "Restore .workflow/state/Makefile via 'python3 scripts/workflow_gates.py --repo-root . init-makefile'"
            " and re-run verify-regression."
        ),
    )

  live_toolchain = compute_toolchain_hash(abs_repo)
  if not hmac.compare_digest(toolchain_hash, live_toolchain):
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_RECEIPT_TAMPERED",
        trigger="Sealed toolchain_hash does not match live core Makeflow governance scripts.",
        rejected="Accepting a regression receipt produced under a different or modified governance toolchain.",
        reflex="Re-run 'make -f .workflow/state/Makefile verify-regression' with the live governance toolchain.",
    )

  expected_seal = compute_regression_seal(
      schema_version=schema_version,
      subproject=subproject,
      regression_cmd=regression_cmd,
      exit_code=exit_code,
      verified=verified,
      tree_hash=tree_hash,
      head_sha=head_sha,
      toolchain_hash=toolchain_hash,
      makefile_sha256=makefile_sha256,
      static_checks_included=raw_static_flag if has_static_flag else None,
      pack_compliance=raw_pack_compliance if has_pack_compliance else None,
      advisory_report_sha256=raw_adv_sha if has_adv_sha else None,
      sync_metadata=parsed_sync_metadata,
  )
  if not hmac.compare_digest(actual_seal, expected_seal):
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_RECEIPT_TAMPERED",
        trigger=f"Cryptographic seal mismatch in {receipt_path}.",
        rejected="Forging or modifying .workflow/state/30_regression_receipt.json directly.",
        reflex="Re-run 'make -f .workflow/state/Makefile verify-regression' to produce a valid sealed receipt.",
    )

  if has_adv_sha:
    adv_report_abs = os.path.join(abs_repo, DEFAULT_ADVISORY_PACK_REPORT_REL)
    if not os.path.isfile(adv_report_abs):
      return False, _failure_payload(
          scar_id="TEST-0012",
          code="REGRESSION_RECEIPT_TAMPERED",
          trigger=f"Missing sealed advisory Scar Pack report at {adv_report_abs}.",
          rejected="Accepting a regression receipt whose sealed advisory Scar Pack report is missing.",
          reflex="Re-run 'make -f .workflow/state/Makefile verify-regression' to regenerate .workflow/state/30_advisory_pack_report.md.",
      )
    try:
      with open(adv_report_abs, "rb") as afh:
        live_adv_sha = hashlib.sha256(afh.read()).hexdigest()
    except OSError as exc:
      return False, _failure_payload(
          scar_id="TEST-0012",
          code="REGRESSION_RECEIPT_TAMPERED",
          trigger=f"Could not read sealed advisory Scar Pack report {adv_report_abs}: {exc}",
          rejected="Accepting a regression receipt with an unreadable advisory Scar Pack report.",
          reflex="Restore permissions and re-run 'make -f .workflow/state/Makefile verify-regression'.",
      )
    if not hmac.compare_digest(live_adv_sha, raw_adv_sha):
      return False, _failure_payload(
          scar_id="TEST-0012",
          code="REGRESSION_RECEIPT_TAMPERED",
          trigger=(
              f"Sealed advisoryReportSha256 mismatch for {adv_report_abs}"
              f" (sealed={raw_adv_sha}, live={live_adv_sha})."
          ),
          rejected="Accepting a modified or hand-edited .workflow/state/30_advisory_pack_report.md.",
          reflex="Re-run 'make -f .workflow/state/Makefile verify-regression' without editing 30_advisory_pack_report.md.",
      )

  if norm_expected_sub is not None and not hmac.compare_digest(
      subproject, norm_expected_sub
  ):
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_SUBPROJECT_MISMATCH",
        trigger=(
            f"Sealed regression receipt covers subproject '{subproject}',"
            f" not requested subproject '{norm_expected_sub}'."
        ),
        rejected="Reusing a regression receipt from a different subproject.",
        reflex=(
            f"Run 'make -f .workflow/state/Makefile verify-regression"
            f" SUBPROJECT={norm_expected_sub}' before checking or advancing."
        ),
    )

  live_head, head_err = _git_head_sha(abs_repo)
  if not live_head or not hmac.compare_digest(head_sha, live_head):
    detail = (
        f"Git HEAD drifted since verify-regression (sealed={head_sha}, live={live_head})."
        if live_head
        else f"Cannot verify live Git HEAD in {abs_repo}: {head_err}"
    )
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_HEAD_DRIFT",
        trigger=detail,
        rejected="Entering Target 40 after moving Git HEAD without re-running full regression tests.",
        reflex="Re-run 'make -f .workflow/state/Makefile verify-regression' on the current HEAD before adversarial-review.",
    )

  try:
    live_tree_hash = compute_working_tree_hash(abs_repo)
  except (RuntimeError, OSError) as exc:
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_TREE_DRIFT",
        trigger=f"Failed to compute live working-tree hash: {exc}",
        rejected="Accepting a regression receipt without verifying live working-tree parity.",
        reflex="Run check-regression inside a valid Git repository checkout and re-run verify-regression.",
    )

  if not hmac.compare_digest(tree_hash, live_tree_hash):
    return False, _failure_payload(
        scar_id="TEST-0012",
        code="REGRESSION_TREE_DRIFT",
        trigger=(
            f"Working tree drifted since verify-regression"
            f" (sealed={tree_hash}, live={live_tree_hash})."
        ),
        rejected="Entering Target 40 after modifying files without re-running full subproject regression tests.",
        reflex=(
            "Re-run 'make -f .workflow/state/Makefile verify-regression',"
            " re-lock approved_tree.txt, and then run adversarial-review."
        ),
    )

  if require_approved_tree_match:
    approved_path = os.path.join(
        abs_repo, ".workflow", "state", "approved_tree.txt"
    )
    if os.path.isfile(approved_path):
      try:
        with open(approved_path, "r", encoding="utf-8", errors="replace") as f:
          approved_tree = f.read().strip()
      except OSError as exc:
        return False, _failure_payload(
            scar_id="TEST-0012",
            code="REGRESSION_TREE_DRIFT",
            trigger=f"Could not read {approved_path}: {exc}",
            rejected="Advancing to Target 40 when approved_tree.txt is unreadable.",
            reflex="Fix permissions on .workflow/state/approved_tree.txt and re-run verify-regression.",
        )
      if not approved_tree or not hmac.compare_digest(tree_hash, approved_tree):
        return False, _failure_payload(
            scar_id="TEST-0012",
            code="REGRESSION_TREE_DRIFT",
            trigger=(
                f"Sealed regression tree_hash ({tree_hash}) does not match"
                f" approved_tree.txt ({approved_tree or 'empty'})."
            ),
            rejected="Advancing to Target 40 when regression verification and locked approved_tree.txt diverge.",
            reflex=(
                "Re-run 'make -f .workflow/state/Makefile verify-regression',"
                " update approved_tree.txt with git add -A && git write-tree > .workflow/state/approved_tree.txt,"
                " and re-run adversarial-review."
            ),
        )

  return True, receipt

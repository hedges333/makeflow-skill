"""Bounded read-only Git commit and patch ancestry collector (GH-393).

Collects structured recent Git commit metadata and bounded diffs for Target 15
temporal archaeology so agents recover historical intent (Chesterton's Fence)
before drafting Target 20 plans while keeping ``archaeology-worker`` strictly
read-only without shell execution.
"""

from dataclasses import dataclass
import os
import re
import subprocess
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from lib.config.agent_paths import safe_abspath
from lib.reflex import GateFailure

DEFAULT_ONELINE_LIMIT = 10
MAX_ONELINE_LIMIT = 50
DEFAULT_PATCH_LIMIT = 3
MAX_PATCH_LIMIT = 10
DEFAULT_MAX_PATCH_BYTES = 32768
MIN_PATCH_BYTES = 256
MAX_PATCH_BYTES_CEILING = 131072
DEFAULT_TIMEOUT_SECONDS = 15
MAX_TIMEOUT_SECONDS = 30
VALID_ANCESTRY_MODES: Tuple[str, ...] = ("oneline", "patch")

_RECORD_FORMAT = "%H%x1f%h%x1f%aI%x1f%an%x1f%s%x1e"
_PR_NUMBER_RE = re.compile(r"\(#(\d+)\)")
_UNBORN_STDERR_TOKENS: Tuple[str, ...] = (
    "does not have any commits yet",
    "bad default revision 'head'",
)

RunnerFn = Callable[[List[str], str, int], subprocess.CompletedProcess]


class GitAncestryError(RuntimeError):
  """Raised when Git ancestry path validation or command execution fails."""


def _validate_bounded_int(
    value: Any, name: str, minimum: int, maximum: int
) -> int:
  """Validates a non-boolean integer within an inclusive range.

  Args:
    value: Candidate numeric value.
    name: Parameter name used in error messages.
    minimum: Minimum allowed integer value (inclusive).
    maximum: Maximum allowed integer value (inclusive).

  Returns:
    Validated integer inside ``[minimum, maximum]``.

  Raises:
    ValueError: If ``value`` is a boolean, not an integer, or out of range.
  """
  if (
      isinstance(value, bool)
      or not isinstance(value, int)
      or value < minimum
      or value > maximum
  ):
    raise ValueError(
        f"{name} must be an integer between {minimum} and {maximum}."
    )
  return value


def _normalize_repo_path(raw_path: Any) -> str:
  """Normalizes and validates a single repository-relative path.

  Args:
    raw_path: Candidate repository-relative path string.

  Returns:
    Normalized POSIX relative path without leading ``./`` or trailing ``/``.

  Raises:
    GitAncestryError: If ``raw_path`` is empty, non-string, contains NUL
      bytes, starts with ``/`` or ``-``, or contains ``.`` / ``..`` traversal.
  """
  if not isinstance(raw_path, str):
    raise GitAncestryError(
        f"Path must be a string, got {type(raw_path).__name__}."
    )
  if "\x00" in raw_path:
    raise GitAncestryError("Path must not contain NUL bytes.")
  cleaned = raw_path.strip().replace("\\", "/")
  if not cleaned:
    raise GitAncestryError("Path must be a non-empty repository-relative path.")
  if cleaned.startswith("/"):
    raise GitAncestryError(
        f"Path must be repository-relative, got '{raw_path}'."
    )
  if cleaned.startswith("-"):
    raise GitAncestryError(
        f"Path must not start with '-' (option injection rejected): '{raw_path}'."
    )
  while cleaned.startswith("./"):
    cleaned = cleaned[2:]
  cleaned = cleaned.rstrip("/")
  if not cleaned or cleaned == ".":
    raise GitAncestryError(
        f"Path must name a repository-relative file or directory, got '{raw_path}'."
    )
  segments = [seg for seg in cleaned.split("/") if seg]
  if any(seg in (".", "..") for seg in segments):
    raise GitAncestryError(
        f"Path must not contain '.' or '..' traversal segments: '{raw_path}'."
    )
  normalized = "/".join(segments)
  if normalized.startswith("-"):
    raise GitAncestryError(
        f"Path must not start with '-' (option injection rejected): '{raw_path}'."
    )
  return normalized


def _normalize_paths(paths: Sequence[str]) -> Tuple[str, ...]:
  """Normalizes, validates, and deduplicates repository-relative paths in order."""
  if isinstance(paths, (str, bytes)):
    raise GitAncestryError("Paths must be a sequence of path strings, not a bare string.")
  seen: set[str] = set()
  ordered: List[str] = []
  for raw in paths:
    norm = _normalize_repo_path(raw)
    if norm not in seen:
      seen.add(norm)
      ordered.append(norm)
  return tuple(ordered)


def _decode_process_text(raw: Any) -> str:
  """Decodes CompletedProcess stdout or stderr from str or bytes cleanly."""
  if raw is None:
    return ""
  if isinstance(raw, bytes):
    return raw.decode("utf-8", errors="replace")
  return str(raw)


def _extract_pr_numbers(subject: str) -> Tuple[int, ...]:
  """Extracts deduplicated pull request numbers referenced as ``(#NNN)``."""
  seen: set[int] = set()
  numbers: List[int] = []
  for match in _PR_NUMBER_RE.finditer(subject):
    num = int(match.group(1))
    if num > 0 and num not in seen:
      seen.add(num)
      numbers.append(num)
  return tuple(numbers)


def _parse_commit_records(raw_stdout: str) -> Tuple["GitCommitEntry", ...]:
  """Parses ``_RECORD_FORMAT`` Git log output into frozen ``GitCommitEntry`` items."""
  entries: List[GitCommitEntry] = []
  for chunk in raw_stdout.split("\x1e"):
    record = chunk.strip("\r\n")
    if not record:
      continue
    parts = record.split("\x1f")
    if len(parts) < 5:
      continue
    sha, short_sha, date_str, author = (
        parts[0].strip(),
        parts[1].strip(),
        parts[2].strip(),
        parts[3].strip(),
    )
    subject = "\x1f".join(parts[4:]).strip()
    if not sha or not short_sha:
      continue
    entries.append(
        GitCommitEntry(
            sha=sha,
            short_sha=short_sha,
            date=date_str,
            author=author,
            subject=subject,
            pr_numbers=_extract_pr_numbers(subject),
        )
    )
  return tuple(entries)


def _truncate_utf8_bytes(text: str, max_bytes: int) -> Tuple[str, bool]:
  """Truncates ``text`` to at most ``max_bytes`` UTF-8 bytes without splitting codepoints."""
  raw = text.encode("utf-8")
  if len(raw) <= max_bytes:
    return text, False
  truncated = raw[:max_bytes].decode("utf-8", errors="ignore")
  return truncated, True


def _is_unborn_repo_error(returncode: int, stderr: str) -> bool:
  """Returns True when ``git log`` failed only because HEAD has zero commits."""
  if returncode != 128:
    return False
  lower = stderr.lower()
  return any(token in lower for token in _UNBORN_STDERR_TOKENS)


def _default_git_runner(
    cmd: List[str], cwd: str, timeout: int
) -> subprocess.CompletedProcess:
  """Executes a read-only Git command inside ``cwd`` with a strict timeout."""
  env = dict(os.environ)
  env["LC_ALL"] = "C"
  return subprocess.run(
      cmd,
      cwd=cwd,
      env=env,
      capture_output=True,
      text=True,
      encoding="utf-8",
      errors="replace",
      check=False,
      timeout=timeout,
  )


@dataclass(frozen=True)
class GitCommitEntry:
  """Immutable structured commit record from ``git log``.

  Attributes:
    sha: Full 40-character commit SHA.
    short_sha: Abbreviated commit SHA.
    date: Author ISO-8601 timestamp string.
    author: Author display name.
    subject: Commit subject line.
    pr_numbers: Tuple of pull request numbers found in ``(#NNN)`` tokens.
  """

  sha: str
  short_sha: str
  date: str
  author: str
  subject: str
  pr_numbers: Tuple[int, ...] = ()

  def __post_init__(self) -> None:
    """Normalizes ``pr_numbers`` into an immutable tuple."""
    object.__setattr__(self, "pr_numbers", tuple(self.pr_numbers))

  def format_oneline(self) -> str:
    """Formats the commit as a concise ``<short_sha> <subject>`` line.

    Returns:
      Single-line commit summary string.
    """
    return f"{self.short_sha} {self.subject}".strip()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the commit record into a camelCase JSON dictionary.

    Returns:
      JSON-compatible dictionary of commit metadata fields.
    """
    return {
        "sha": self.sha,
        "shortSha": self.short_sha,
        "date": self.date,
        "author": self.author,
        "subject": self.subject,
        "prNumbers": list(self.pr_numbers),
    }


@dataclass(frozen=True)
class GitAncestryResult:
  """Immutable result of a bounded Git commit or patch ancestry query.

  Attributes:
    repo_root: Normalized repository root path.
    mode: Query mode (``"oneline"`` or ``"patch"``).
    paths: Normalized tuple of repository-relative filter paths.
    limit: Maximum commits requested.
    commits: Ordered tuple of matching ``GitCommitEntry`` records.
    patch: Unified diff patch text in ``"patch"`` mode (empty in ``"oneline"``).
    truncated: True when ``patch`` exceeded ``max_patch_bytes`` and was truncated.
    empty_repo: True when the Git repository has zero commits (unborn HEAD).
    max_patch_bytes: Byte ceiling applied in ``"patch"`` mode, or None.
  """

  repo_root: str
  mode: str
  paths: Tuple[str, ...]
  limit: int
  commits: Tuple[GitCommitEntry, ...]
  patch: str = ""
  truncated: bool = False
  empty_repo: bool = False
  max_patch_bytes: Optional[int] = None

  def __post_init__(self) -> None:
    """Normalizes sequence fields into immutable tuples."""
    object.__setattr__(self, "paths", tuple(self.paths))
    object.__setattr__(self, "commits", tuple(self.commits))

  def format_text(self) -> str:
    """Formats the ancestry result for human-readable CLI or prompt display.

    Returns:
      Deterministic multiline text summary of commits and optional bounded patch.
    """
    meta_parts = [f"mode={self.mode}", f"{len(self.commits)} commit(s)", f"limit={self.limit}"]
    if self.paths:
      meta_parts.append(f"paths={', '.join(self.paths)}")
    lines = [f"Git ancestry ({', '.join(meta_parts)}):"]

    if self.empty_repo:
      lines.append("(empty repository: no commits yet)")
      return "\n".join(lines)

    if not self.commits:
      if self.paths:
        lines.append(f"(no commits matched paths: {', '.join(self.paths)})")
      else:
        lines.append("(no commits found)")
      return "\n".join(lines)

    for entry in self.commits:
      lines.append(entry.format_oneline())

    if self.mode == "patch" and self.patch:
      lines.append("")
      lines.append(self.patch.rstrip("\n"))
      if self.truncated and self.max_patch_bytes is not None:
        lines.append(
            f"... (patch output truncated at {self.max_patch_bytes} bytes)"
        )
    return "\n".join(lines)

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the ancestry result into a JSON-ready dictionary.

    Returns:
      JSON-compatible dictionary with camelCase metadata, commits, and patch.
    """
    return {
        "repoRoot": self.repo_root,
        "mode": self.mode,
        "paths": list(self.paths),
        "limit": self.limit,
        "commitCount": len(self.commits),
        "commits": [entry.to_dict() for entry in self.commits],
        "emptyRepo": self.empty_repo,
        "truncated": self.truncated,
        "maxPatchBytes": self.max_patch_bytes,
        "patch": self.patch,
        "formattedText": self.format_text(),
    }


class GitAncestryCollector:
  """Collects bounded read-only Git commit and patch history from a workspace."""

  def __init__(
      self,
      repo_root: str,
      runner: Optional[RunnerFn] = None,
      timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
  ) -> None:
    """Initializes the collector with a workspace path, runner, and timeout.

    Args:
      repo_root: Path to the target Git workspace.
      runner: Optional callable ``(cmd, cwd, timeout) -> CompletedProcess``
        used by hermetic unit tests.
      timeout_seconds: Subprocess timeout in ``[1, MAX_TIMEOUT_SECONDS]``.

    Raises:
      ValueError: If ``timeout_seconds`` is out of bounds or non-integer.
    """
    self.timeout_seconds = _validate_bounded_int(
        timeout_seconds, "timeout_seconds", 1, MAX_TIMEOUT_SECONDS
    )
    self.repo_root = (
        repo_root if runner is not None else safe_abspath(repo_root)
    )
    self._custom_runner = runner
    self._runner: RunnerFn = (
        runner if runner is not None else _default_git_runner
    )

  def _ensure_repo_root_exists(self) -> None:
    """Verifies ``repo_root`` exists on disk when using the live subprocess runner."""
    if self._custom_runner is None and (
        not self.repo_root or not os.path.isdir(self.repo_root)
    ):
      raise GitAncestryError(
          f"Repository root directory does not exist: {self.repo_root}"
      )

  def _run_git(self, cmd: List[str]) -> subprocess.CompletedProcess:
    """Runs a read-only Git command under ``self.timeout_seconds``."""
    try:
      return self._runner(cmd, self.repo_root, self.timeout_seconds)
    except (OSError, subprocess.SubprocessError) as exc:
      raise GitAncestryError(
          f"Failed to run git log in '{self.repo_root}': {exc}"
      ) from exc

  def collect_oneline(
      self,
      paths: Sequence[str] = (),
      limit: int = DEFAULT_ONELINE_LIMIT,
  ) -> GitAncestryResult:
    """Collects bounded structured commit summaries for optional repository paths.

    Args:
      paths: Optional sequence of repository-relative file or directory paths.
      limit: Maximum number of commits in ``[1, MAX_ONELINE_LIMIT]``.

    Returns:
      Immutable ``GitAncestryResult`` populated with structured commit metadata.

    Raises:
      ValueError: If ``limit`` is outside ``[1, MAX_ONELINE_LIMIT]``.
      GitAncestryError: If ``repo_root`` is missing, any path is invalid, or
        ``git log`` fails outside an unborn repository.
    """
    valid_limit = _validate_bounded_int(limit, "limit", 1, MAX_ONELINE_LIMIT)
    norm_paths = _normalize_paths(paths)
    self._ensure_repo_root_exists()

    cmd = ["git", "log", f"-n{valid_limit}", f"--format={_RECORD_FORMAT}"]
    if norm_paths:
      cmd.append("--")
      cmd.extend(norm_paths)

    proc = self._run_git(cmd)
    if proc.returncode != 0:
      stderr_text = _decode_process_text(proc.stderr).strip()
      if _is_unborn_repo_error(proc.returncode, stderr_text):
        return GitAncestryResult(
            repo_root=self.repo_root,
            mode="oneline",
            paths=norm_paths,
            limit=valid_limit,
            commits=(),
            empty_repo=True,
        )
      err_msg = stderr_text or f"exit code {proc.returncode}"
      raise GitAncestryError(
          f"git log failed in '{self.repo_root}': {err_msg}"
      )

    commits = _parse_commit_records(_decode_process_text(proc.stdout))
    return GitAncestryResult(
        repo_root=self.repo_root,
        mode="oneline",
        paths=norm_paths,
        limit=valid_limit,
        commits=commits,
    )

  def collect_patch(
      self,
      paths: Sequence[str],
      limit: int = DEFAULT_PATCH_LIMIT,
      max_patch_bytes: int = DEFAULT_MAX_PATCH_BYTES,
  ) -> GitAncestryResult:
    """Collects bounded commit metadata and unified patches for explicit paths.

    Uses ``--no-ext-diff`` and ``--no-textconv`` so repository diff drivers
    cannot run external programs during read-only archaeology.

    Args:
      paths: Non-empty sequence of repository-relative file or directory paths.
      limit: Maximum number of commits in ``[1, MAX_PATCH_LIMIT]``.
      max_patch_bytes: Maximum UTF-8 bytes returned in ``patch`` within
        ``[MIN_PATCH_BYTES, MAX_PATCH_BYTES_CEILING]``.

    Returns:
      Immutable ``GitAncestryResult`` containing commits and bounded patch text.

    Raises:
      ValueError: If ``limit`` or ``max_patch_bytes`` is out of bounds.
      GitAncestryError: If ``paths`` is empty, any path is invalid, or
        ``git log`` fails outside an unborn repository.
    """
    valid_limit = _validate_bounded_int(limit, "limit", 1, MAX_PATCH_LIMIT)
    valid_max_bytes = _validate_bounded_int(
        max_patch_bytes,
        "max_patch_bytes",
        MIN_PATCH_BYTES,
        MAX_PATCH_BYTES_CEILING,
    )
    norm_paths = _normalize_paths(paths)
    if not norm_paths:
      raise GitAncestryError(
          "Patch mode requires at least one repository-relative path."
      )

    meta_result = self.collect_oneline(paths=norm_paths, limit=valid_limit)
    if meta_result.empty_repo or not meta_result.commits:
      return GitAncestryResult(
          repo_root=self.repo_root,
          mode="patch",
          paths=norm_paths,
          limit=valid_limit,
          commits=(),
          patch="",
          truncated=False,
          empty_repo=meta_result.empty_repo,
          max_patch_bytes=valid_max_bytes,
      )

    cmd = [
        "git",
        "log",
        f"-n{valid_limit}",
        "--no-ext-diff",
        "--no-textconv",
        "-p",
        "--",
        *norm_paths,
    ]
    proc = self._run_git(cmd)
    if proc.returncode != 0:
      stderr_text = _decode_process_text(proc.stderr).strip()
      err_msg = stderr_text or f"exit code {proc.returncode}"
      raise GitAncestryError(
          f"git log -p failed in '{self.repo_root}': {err_msg}"
      )

    raw_patch = _decode_process_text(proc.stdout)
    bounded_patch, was_truncated = _truncate_utf8_bytes(
        raw_patch, valid_max_bytes
    )
    return GitAncestryResult(
        repo_root=self.repo_root,
        mode="patch",
        paths=norm_paths,
        limit=valid_limit,
        commits=meta_result.commits,
        patch=bounded_patch,
        truncated=was_truncated,
        empty_repo=False,
        max_patch_bytes=valid_max_bytes,
    )


def run_git_ancestry_query(
    repo_root: str,
    *,
    paths: Sequence[str] = (),
    mode: str = "oneline",
    limit: Optional[int] = None,
    max_patch_bytes: int = DEFAULT_MAX_PATCH_BYTES,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    runner: Optional[RunnerFn] = None,
) -> GitAncestryResult:
  """Dispatches a bounded oneline or patch ancestry query against ``repo_root``.

  Args:
    repo_root: Target Git repository root path.
    paths: Repository-relative paths to filter (required non-empty for patch).
    mode: Query mode (``"oneline"`` or ``"patch"``).
    limit: Optional commit count limit (defaults per mode).
    max_patch_bytes: Maximum UTF-8 bytes returned in patch mode.
    timeout_seconds: Subprocess timeout in seconds.
    runner: Optional fake runner for hermetic unit tests.

  Returns:
    Immutable ``GitAncestryResult`` from ``collect_oneline`` or ``collect_patch``.

  Raises:
    ValueError: If ``mode``, ``limit``, ``max_patch_bytes``, or
      ``timeout_seconds`` fails validation.
    GitAncestryError: If path validation or ``git log`` execution fails.
  """
  if not isinstance(mode, str) or mode not in VALID_ANCESTRY_MODES:
    raise ValueError(
        f"mode must be one of {list(VALID_ANCESTRY_MODES)}, got {mode!r}."
    )
  collector = GitAncestryCollector(
      repo_root, runner=runner, timeout_seconds=timeout_seconds
  )
  if mode == "patch":
    eff_limit = DEFAULT_PATCH_LIMIT if limit is None else limit
    return collector.collect_patch(
        paths=paths, limit=eff_limit, max_patch_bytes=max_patch_bytes
    )
  eff_limit = DEFAULT_ONELINE_LIMIT if limit is None else limit
  return collector.collect_oneline(paths=paths, limit=eff_limit)


@dataclass(frozen=True)
class GitAncestryRequest:
  """Immutable request object for bounded Git ancestry gate execution.

  Attributes:
    repo_root: Target Git repository root path.
    paths: Repository-relative file or directory paths to inspect.
    mode: Query mode (``"oneline"`` or ``"patch"``).
    limit: Optional commit count limit (defaults per mode when None).
    max_patch_bytes: Maximum UTF-8 bytes returned in patch mode.
    timeout_seconds: Subprocess timeout in seconds.
  """

  repo_root: str
  paths: Tuple[str, ...] = ()
  mode: str = "oneline"
  limit: Optional[int] = None
  max_patch_bytes: int = DEFAULT_MAX_PATCH_BYTES
  timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS

  def __post_init__(self) -> None:
    """Normalizes ``paths`` into an immutable tuple."""
    object.__setattr__(self, "paths", tuple(self.paths))


def run_git_ancestry_gate(
    request: GitAncestryRequest,
) -> Tuple[Optional[GateFailure], Optional[GitAncestryResult]]:
  """Runs bounded Git ancestry collection and maps errors to a ``GateFailure``.

  Args:
    request: Immutable ``GitAncestryRequest`` describing the target query.

  Returns:
    Tuple ``(None, result)`` on success, or ``(GateFailure, None)`` on error.
  """
  try:
    result = run_git_ancestry_query(
        request.repo_root,
        paths=request.paths,
        mode=request.mode or "oneline",
        limit=request.limit,
        max_patch_bytes=request.max_patch_bytes,
        timeout_seconds=request.timeout_seconds,
    )
    return None, result
  except (GitAncestryError, ValueError) as exc:
    return (
        GateFailure(
            scar_id="GIT-0025",
            code="GIT_ANCESTRY_COLLECTION_FAILED",
            trigger=str(exc),
            rejected=(
                "Inspecting Git ancestry with invalid paths, out-of-range "
                "limits, or outside a valid Git repository."
            ),
            reflex=(
                "Run git-ancestry inside a valid Git repository with bounded "
                "repository-relative ANCESTRY_PATHS and valid ANCESTRY_MODE / "
                "ANCESTRY_LIMIT."
            ),
        ),
        None,
    )

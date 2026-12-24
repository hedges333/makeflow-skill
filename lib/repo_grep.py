"""Read-only Git repository grep collector for targeted archaeology (GH-610).

Runs ``git grep`` with explicit ``-e`` pattern isolation, ``--`` path
separation, ``--no-textconv`` safety, and a bounded subprocess timeout so both
``supervisor`` and read-only ``subagent`` archaeology workers can locate symbol
definitions and call sites before reading targeted line windows.
"""

from collections import Counter
from dataclasses import dataclass, field
import os
import subprocess
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from lib.config.agent_paths import safe_abspath

DEFAULT_TIMEOUT_SECONDS = 15
MAX_TIMEOUT_SECONDS = 30

RunnerFn = Callable[[List[str], str, int], subprocess.CompletedProcess]


class RepoGrepError(RuntimeError):
  """Raised when repository grep validation or command execution fails."""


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
    ValueError: If ``value`` is a boolean, not an integer, or out of bounds.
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


def _validate_positive_int(value: Any, name: str) -> int:
  """Validates that ``value`` is a non-boolean integer greater than zero.

  Args:
    value: Candidate numeric value.
    name: Parameter name used in error messages.

  Returns:
    Validated positive integer.

  Raises:
    ValueError: If ``value`` is a boolean, not an integer, or ``<= 0``.
  """
  if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
    raise ValueError(f"{name} must be a positive integer.")
  return value


def _validate_pattern(pattern: Any) -> str:
  """Validates a required non-empty grep pattern without NUL bytes.

  Args:
    pattern: Candidate pattern string.

  Returns:
    Validated pattern string.

  Raises:
    RepoGrepError: If ``pattern`` is not a non-empty string or contains NUL.
  """
  if not isinstance(pattern, str) or not pattern:
    raise RepoGrepError("Pattern must be a non-empty string.")
  if "\x00" in pattern:
    raise RepoGrepError("Pattern must not contain NUL bytes.")
  return pattern


def _normalize_repo_path(raw_path: Any) -> str:
  """Normalizes and validates a single repository-relative path.

  Args:
    raw_path: Candidate repository-relative file or directory path.

  Returns:
    Normalized POSIX relative path without leading ``./`` or trailing ``/``.

  Raises:
    RepoGrepError: If ``raw_path`` is empty, non-string, contains NUL bytes,
      starts with ``/`` or ``-``, or contains ``.`` / ``..`` traversal.
  """
  if not isinstance(raw_path, str):
    raise RepoGrepError(
        f"Path must be a string, got {type(raw_path).__name__}."
    )
  if "\x00" in raw_path:
    raise RepoGrepError("Path must not contain NUL bytes.")
  cleaned = raw_path.strip().replace("\\", "/")
  if not cleaned:
    raise RepoGrepError("Path must be a non-empty repository-relative path.")
  if cleaned.startswith("/"):
    raise RepoGrepError(
        f"Path must be repository-relative, got '{raw_path}'."
    )
  if cleaned.startswith("-"):
    raise RepoGrepError(
        f"Path must not start with '-' (option injection rejected): '{raw_path}'."
    )
  while cleaned.startswith("./"):
    cleaned = cleaned[2:]
  cleaned = cleaned.rstrip("/")
  if not cleaned or cleaned == ".":
    raise RepoGrepError(
        f"Path must name a repository-relative file or directory, got '{raw_path}'."
    )
  segments = [seg for seg in cleaned.split("/") if seg]
  if any(seg in (".", "..") for seg in segments):
    raise RepoGrepError(
        f"Path must not contain '.' or '..' traversal segments: '{raw_path}'."
    )
  normalized = "/".join(segments)
  if normalized.startswith("-"):
    raise RepoGrepError(
        f"Path must not start with '-' (option injection rejected): '{raw_path}'."
    )
  return normalized


def _normalize_path_prefix(prefix: str) -> str:
  """Normalizes an optional path prefix, allowing empty string or ``'.'``."""
  if not isinstance(prefix, str):
    raise RepoGrepError(
        f"Path prefix must be a string, got {type(prefix).__name__}."
    )
  if "\x00" in prefix:
    raise RepoGrepError("Path prefix must not contain NUL bytes.")
  cleaned = prefix.strip().replace("\\", "/")
  if cleaned.startswith("/"):
    raise RepoGrepError(
        f"Path prefix must be repository-relative, got '{prefix}'."
    )
  while cleaned.startswith("./"):
    cleaned = cleaned[2:]
  cleaned = cleaned.rstrip("/")
  if cleaned in ("", "."):
    return ""
  return _normalize_repo_path(prefix)


def _normalize_paths(paths: Sequence[str]) -> Tuple[str, ...]:
  """Normalizes, validates, and deduplicates repository-relative paths in order."""
  if isinstance(paths, (str, bytes)):
    raise RepoGrepError(
        "Paths must be a sequence of path strings, not a bare string."
    )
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


def _format_count(count: int, singular: str, plural: str) -> str:
  """Formats an integer count with singular or plural noun."""
  return f"1 {singular}" if count == 1 else f"{count} {plural}"


def _format_denominator(
    shown: int,
    total: int,
    singular: str,
    plural: str,
    *,
    limited: bool,
) -> str:
  """Formats an explicit ``M of N`` or total denominator label."""
  if limited:
    noun = singular if total == 1 else plural
    return f"{shown} of {total} {noun}"
  return _format_count(total, singular, plural)


def _split_lf_lines(raw_stdout: str) -> List[str]:
  """Splits ``git grep`` output strictly on LF, stripping at most one trailing CR."""
  if not raw_stdout:
    return []
  lines: List[str] = []
  for chunk in raw_stdout.split("\n"):
    if chunk.endswith("\r"):
      chunk = chunk[:-1]
    if chunk:
      lines.append(chunk)
  return lines


def _parse_normal_matches(raw_stdout: str) -> Tuple["RepoGrepMatch", ...]:
  """Parses ``git grep -n -z`` output into frozen ``RepoGrepMatch`` tuples."""
  matches: List[RepoGrepMatch] = []
  for raw_line in _split_lf_lines(raw_stdout):
    parts = raw_line.split("\x00", 2)
    if len(parts) != 3:
      continue
    path, line_str, text = parts
    try:
      line_no = int(line_str)
    except ValueError:
      continue
    matches.append(RepoGrepMatch(path=path, line=line_no, text=text))
  return tuple(matches)


def _parse_count_only(raw_stdout: str) -> Dict[str, int]:
  """Parses ``git grep -c -z`` output into sorted ``{path: count}`` counts."""
  counts: Dict[str, int] = {}
  for raw_line in _split_lf_lines(raw_stdout):
    parts = raw_line.split("\x00", 1)
    if len(parts) != 2:
      continue
    path, count_str = parts
    try:
      count_val = int(count_str.strip())
    except ValueError:
      continue
    counts[path] = count_val
  return dict(sorted(counts.items(), key=lambda item: item[0]))


def _parse_files_only(raw_stdout: str) -> Tuple[str, ...]:
  """Parses ``git grep -l -z`` output into sorted unique relative paths."""
  return tuple(sorted({entry for entry in raw_stdout.split("\x00") if entry}))


def _default_git_runner(
    cmd: List[str], cwd: str, timeout: int
) -> subprocess.CompletedProcess:
  """Executes a read-only Git grep command inside ``cwd`` with a strict timeout."""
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
class RepoGrepMatch:
  """Immutable single line match produced by ``git grep -n -z``.

  Attributes:
    path: Repository-relative POSIX file path.
    line: 1-based line number of the match.
    text: Matching line content without trailing newline.
  """

  path: str
  line: int
  text: str

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the match into a JSON-compatible dictionary.

    Returns:
      Dictionary with ``path``, ``line``, and ``text`` keys.
    """
    return {
        "path": self.path,
        "line": self.line,
        "text": self.text,
    }


@dataclass(frozen=True)
class RepoGrepResult:
  """Immutable result of a read-only ``git grep`` repository search.

  Attributes:
    repo_root: Normalized repository root path.
    pattern: Search pattern passed to ``git grep -e``.
    paths: Normalized tuple of repository-relative filter paths.
    fixed_strings: True when literal matching (``-F``) was used.
    ignore_case: True when case-insensitive matching (``-i``) was used.
    files_only: True when ``-l`` returned file paths only.
    count_only: True when ``-c`` returned match counts without match lines.
    matches: Ordered tuple of ``RepoGrepMatch`` entries (normal mode).
    files: Sorted tuple of matching repository-relative file paths.
    file_counts: Sorted mapping from matching file path to match count.
    total_matches: Exact total line match count, or None in ``files_only`` mode.
    file_count: Exact number of matching files.
  """

  repo_root: str
  pattern: str
  paths: Tuple[str, ...] = ()
  fixed_strings: bool = False
  ignore_case: bool = False
  files_only: bool = False
  count_only: bool = False
  matches: Tuple[RepoGrepMatch, ...] = ()
  files: Tuple[str, ...] = ()
  file_counts: Dict[str, int] = field(default_factory=dict)
  total_matches: Optional[int] = 0
  file_count: int = 0

  def __post_init__(self) -> None:
    """Normalizes sequence and mapping fields into immutable or copied values."""
    object.__setattr__(self, "paths", tuple(self.paths))
    object.__setattr__(self, "matches", tuple(self.matches))
    object.__setattr__(self, "files", tuple(self.files))
    object.__setattr__(self, "file_counts", dict(self.file_counts))

  def to_dict(self, approved_limit: Optional[int] = None) -> Dict[str, Any]:
    """Serializes the grep result into a camelCase JSON-ready dictionary.

    Honors ``SCAR-TOOL-0016``: returns all matches or files with
    ``truncated: False`` when ``approved_limit`` is omitted, and reports exact
    ``M of N`` denominators when a user-approved limit is provided.

    Args:
      approved_limit: Optional user-approved positive integer ceiling on
        returned matches (normal mode) or files (``files_only`` mode).

    Returns:
      JSON-compatible dictionary with counts, coverage metadata, and matches or
      files.

    Raises:
      ValueError: If ``approved_limit`` is invalid or combined with
        ``count_only=True``.
    """
    limit_val: Optional[int] = None
    if approved_limit is not None:
      if self.count_only:
        raise ValueError(
            "approved_limit cannot be combined with count_only=True."
        )
      limit_val = _validate_positive_int(approved_limit, "approved_limit")

    payload: Dict[str, Any] = {
        "repoRoot": self.repo_root,
        "pattern": self.pattern,
        "paths": list(self.paths),
        "fixedStrings": bool(self.fixed_strings),
        "ignoreCase": bool(self.ignore_case),
        "filesOnly": bool(self.files_only),
        "countOnly": bool(self.count_only),
        "totalMatches": self.total_matches,
        "fileCount": self.file_count,
        "returnedCount": 0,
        "approvedLimit": limit_val,
        "truncated": False,
        "denominator": "",
        "fileCounts": dict(self.file_counts),
        "files": [],
        "matches": [],
    }

    if self.count_only:
      total_count = self.total_matches or 0
      match_lbl = _format_count(total_count, "match", "matches")
      file_lbl = _format_count(self.file_count, "file", "files")
      payload["denominator"] = f"{match_lbl} in {file_lbl}"
      return payload

    if self.files_only:
      selected_files = (
          list(self.files[:limit_val])
          if limit_val is not None
          else list(self.files)
      )
      returned = len(selected_files)
      payload.update({
          "totalMatches": None,
          "returnedCount": returned,
          "truncated": returned < self.file_count,
          "denominator": _format_denominator(
              returned,
              self.file_count,
              "file",
              "files",
              limited=limit_val is not None,
          ),
          "files": selected_files,
      })
      return payload

    selected_matches = (
        list(self.matches[:limit_val])
        if limit_val is not None
        else list(self.matches)
    )
    returned = len(selected_matches)
    total_count = (
        self.total_matches
        if self.total_matches is not None
        else len(self.matches)
    )
    payload.update({
        "returnedCount": returned,
        "truncated": returned < total_count,
        "denominator": _format_denominator(
            returned,
            total_count,
            "match",
            "matches",
            limited=limit_val is not None,
        ),
        "files": list(self.files),
        "matches": [m.to_dict() for m in selected_matches],
    })
    return payload


class RepoGrepCollector:
  """Collects read-only ``git grep`` search results from a Git workspace."""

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
        used by pure in-memory unit tests.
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
    """Verifies ``repo_root`` exists on disk when using the live runner."""
    if self._custom_runner is None and (
        not self.repo_root or not os.path.isdir(self.repo_root)
    ):
      raise RepoGrepError(
          f"Repository root directory does not exist: {self.repo_root}"
      )

  def _run_git(self, cmd: List[str]) -> subprocess.CompletedProcess:
    """Runs a read-only ``git grep`` command under ``self.timeout_seconds``."""
    try:
      return self._runner(cmd, self.repo_root, self.timeout_seconds)
    except (OSError, subprocess.SubprocessError) as exc:
      raise RepoGrepError(
          f"Failed to run git grep in '{self.repo_root}': {exc}"
      ) from exc

  def collect(
      self,
      pattern: str,
      *,
      path_prefix: str = "",
      paths: Sequence[str] = (),
      fixed_strings: bool = False,
      ignore_case: bool = False,
      files_only: bool = False,
      count_only: bool = False,
  ) -> RepoGrepResult:
    """Runs read-only ``git grep`` and returns an immutable ``RepoGrepResult``.

    Args:
      pattern: Required non-empty regex or literal search pattern.
      path_prefix: Optional single repository-relative path filter.
      paths: Optional sequence of repository-relative path filters.
      fixed_strings: True to match ``pattern`` literally (``-F``).
      ignore_case: True for case-insensitive matching (``-i``).
      files_only: True to return matching file paths only (``-l``).
      count_only: True to return total and per-file match counts only (``-c``).

    Returns:
      Immutable ``RepoGrepResult`` with exact match and file counts.

    Raises:
      ValueError: If ``files_only`` and ``count_only`` are both True, or if
        both ``path_prefix`` and ``paths`` are non-empty.
      RepoGrepError: If ``pattern`` or any path is invalid, ``repo_root`` is
        missing, or ``git grep`` fails with exit code ``>= 2``.
    """
    if files_only and count_only:
      raise ValueError("Cannot combine files_only=True with count_only=True.")

    valid_pattern = _validate_pattern(pattern)
    norm_prefix = _normalize_path_prefix(path_prefix) if path_prefix else ""
    norm_paths = _normalize_paths(paths) if paths else ()

    if norm_prefix and norm_paths:
      raise ValueError("Specify either path_prefix or paths, not both.")
    effective_paths: Tuple[str, ...] = (
        (norm_prefix,) if norm_prefix else norm_paths
    )

    self._ensure_repo_root_exists()

    cmd: List[str] = [
        "git",
        "-c",
        "grep.column=false",
        "-c",
        "grep.fallbackToNoIndex=false",
        "-c",
        "grep.patternType=basic",
        "grep",
        "-I",
        "--no-color",
        "--no-textconv",
        "--no-column",
        "-z",
    ]
    if count_only:
      cmd.append("-c")
    elif files_only:
      cmd.append("-l")
    else:
      cmd.append("-n")
    if fixed_strings:
      cmd.append("-F")
    if ignore_case:
      cmd.append("-i")
    cmd.extend(["-e", valid_pattern])
    if effective_paths:
      cmd.append("--")
      cmd.extend(effective_paths)

    proc = self._run_git(cmd)
    if proc.returncode == 1:
      stderr_text = _decode_process_text(proc.stderr).strip()
      if stderr_text:
        raise RepoGrepError(
            f"git grep failed in '{self.repo_root}': {stderr_text}"
        )
      return RepoGrepResult(
          repo_root=self.repo_root,
          pattern=valid_pattern,
          paths=effective_paths,
          fixed_strings=bool(fixed_strings),
          ignore_case=bool(ignore_case),
          files_only=bool(files_only),
          count_only=bool(count_only),
          total_matches=None if files_only else 0,
      )

    if proc.returncode != 0:
      stderr_text = _decode_process_text(proc.stderr).strip() or (
          f"exit code {proc.returncode}"
      )
      raise RepoGrepError(
          f"git grep failed in '{self.repo_root}': {stderr_text}"
      )

    raw_stdout = _decode_process_text(proc.stdout)
    if count_only:
      file_counts = _parse_count_only(raw_stdout)
      return RepoGrepResult(
          repo_root=self.repo_root,
          pattern=valid_pattern,
          paths=effective_paths,
          fixed_strings=bool(fixed_strings),
          ignore_case=bool(ignore_case),
          count_only=True,
          file_counts=file_counts,
          total_matches=sum(file_counts.values()),
          file_count=len(file_counts),
      )

    if files_only:
      matched_files = _parse_files_only(raw_stdout)
      return RepoGrepResult(
          repo_root=self.repo_root,
          pattern=valid_pattern,
          paths=effective_paths,
          fixed_strings=bool(fixed_strings),
          ignore_case=bool(ignore_case),
          files_only=True,
          files=matched_files,
          total_matches=None,
          file_count=len(matched_files),
      )

    matches = _parse_normal_matches(raw_stdout)
    per_file: Counter[str] = Counter(m.path for m in matches)
    sorted_counts = dict(sorted(per_file.items(), key=lambda item: item[0]))
    sorted_files = tuple(sorted_counts.keys())
    return RepoGrepResult(
        repo_root=self.repo_root,
        pattern=valid_pattern,
        paths=effective_paths,
        fixed_strings=bool(fixed_strings),
        ignore_case=bool(ignore_case),
        matches=matches,
        files=sorted_files,
        file_counts=sorted_counts,
        total_matches=len(matches),
        file_count=len(sorted_files),
    )


def run_repo_grep_query(
    repo_root: str,
    *,
    pattern: str,
    path_prefix: str = "",
    paths: Sequence[str] = (),
    fixed_strings: bool = False,
    ignore_case: bool = False,
    files_only: bool = False,
    count_only: bool = False,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    runner: Optional[RunnerFn] = None,
) -> RepoGrepResult:
  """Dispatches a read-only ``git grep`` query against ``repo_root``.

  Args:
    repo_root: Target Git repository root path.
    pattern: Required non-empty search pattern.
    path_prefix: Optional single repository-relative path filter.
    paths: Optional sequence of repository-relative path filters.
    fixed_strings: True to match ``pattern`` literally (``-F``).
    ignore_case: True for case-insensitive matching (``-i``).
    files_only: True to return matching file paths only (``-l``).
    count_only: True to return total and per-file counts only (``-c``).
    timeout_seconds: Subprocess timeout in seconds.
    runner: Optional fake runner for hermetic unit tests.

  Returns:
    Immutable ``RepoGrepResult`` from ``RepoGrepCollector.collect``.

  Raises:
    ValueError: If options conflict or ``timeout_seconds`` is invalid.
    RepoGrepError: If pattern/path validation or ``git grep`` execution fails.
  """
  collector = RepoGrepCollector(
      repo_root, runner=runner, timeout_seconds=timeout_seconds
  )
  return collector.collect(
      pattern=pattern,
      path_prefix=path_prefix,
      paths=paths,
      fixed_strings=fixed_strings,
      ignore_case=ignore_case,
      files_only=files_only,
      count_only=count_only,
  )

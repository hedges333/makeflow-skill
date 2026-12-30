"""Zero-dependency stdlib parallel unittest runner and CLI controller (GH-548, GH-679, GH-844).

Provides pure test discovery, duration-weighted greedy LPT scheduling, timing
manifest support, serpentine round-robin fallback, exclusion filtering, command
generation, per-run worker temp isolation, and timing summaries without
third-party dependencies (SCAR-DEP-0001).
"""

from concurrent import futures
import contextlib
from dataclasses import dataclass
import fnmatch
import logging
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set, TextIO, Tuple, Union

from lib.base_script import BaseScript, ScriptArgumentError, ScriptArgumentParser
from lib.concurrency_gate import (
    AtomicSlotPool,
    ConcurrencyGateCancelledError,
    SlotLease,
    detect_available_cpus,
    resolve_default_lock_dir,
)
from lib.config.agent_paths import PathContext, safe_getcwd
from lib.config.defaults import DISABLE_ALERTS_ENV_VAR
from lib.config.loader import WorkflowConfigLoader
from lib.signal_trap import SignalTrap
from lib.test_timings import (
    _is_valid_duration,
    _relative_posix_label,
    load_test_timings,
    resolve_module_weights,
    select_lpt_shard_indices,
    write_test_timings,
)

logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())

DEFAULT_AUTO_JOBS_CAP: int = 8
DEFAULT_TIMINGS_COUNT: int = 10
TEST_WORKERS_POOL_NAME: str = "test-workers"
WORKER_TEMP_DIR_PREFIX: str = "makeflow-test-run-"
NO_HOST_POOL_ENV_VAR: str = "MAKEFLOW_NO_HOST_POOL"
NESTED_HOST_POOL_ENV_VAR: str = "MAKEFLOW_TEST_RUNNER_IN_HOST_POOL"
DISABLE_TERMINAL_TITLE_ENV_VAR: str = "MAKEFLOW_DISABLE_TERMINAL_TITLE"
DEFAULT_HOST_LOCK_WAIT_SECONDS: float = 900.0
_POSITIVE_INT_RE = re.compile(r"\A[0-9]+\Z")
_SHARD_SPEC_RE = re.compile(r"\A([0-9]+)/([0-9]+)\Z")
_TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes", "on"})


def _is_host_pool_disabled_by_env(
    env: Optional[Mapping[str, str]] = None,
) -> bool:
  """Returns True when ``MAKEFLOW_NO_HOST_POOL`` disables host-pool locking."""
  source = os.environ if env is None else env
  raw = str(source.get(NO_HOST_POOL_ENV_VAR, "") or "").strip().lower()
  return raw in _TRUTHY_ENV_VALUES


@dataclass(frozen=True, slots=True)
class ShardSpec:
  """One-based shard partition specifier ``index/total``."""

  index: int
  total: int

  def __post_init__(self) -> None:
    """Validates shard bounds on construction.

    Raises:
      ValueError: If ``index`` or ``total`` is not a positive integer or ``index > total``.
    """
    if isinstance(self.index, bool) or not isinstance(self.index, int):
      raise ValueError(f"Shard index must be an integer, got {self.index!r}")
    if isinstance(self.total, bool) or not isinstance(self.total, int):
      raise ValueError(f"Shard total must be an integer, got {self.total!r}")
    if self.total < 1 or self.index < 1 or self.index > self.total:
      raise ValueError(
          f"Shard index/total must satisfy 1 <= index <= total, got {self.index}/{self.total}"
      )


@dataclass(frozen=True, slots=True)
class RunnerConfig:
  """Immutable configuration for one parallel test runner execution."""

  tests_dir: Path
  pattern: str = "test_*.py"
  jobs: int = 1
  failfast: bool = False
  excludes: Tuple[str, ...] = ()
  shard: Optional[ShardSpec] = None
  timings_limit: Optional[int] = None
  timings_file: Optional[Path] = None
  write_timings_file: Optional[Path] = None
  python_executable: str = ""
  cwd: Optional[Path] = None
  terminate_timeout: float = 2.0
  host_lock_dir: Optional[Path] = None
  host_max_workers: Optional[int] = None
  host_lock_wait_seconds: float = DEFAULT_HOST_LOCK_WAIT_SECONDS

  def __post_init__(self) -> None:
    """Validates numeric bounds on construction (SCAR-ARCH-0024).

    Raises:
      ValueError: If ``jobs``, ``terminate_timeout``, ``timings_limit``,
        ``host_max_workers``, or ``host_lock_wait_seconds`` is invalid, or if
        ``write_timings_file`` is combined with ``shard``.
    """
    if isinstance(self.jobs, bool) or not isinstance(self.jobs, int) or self.jobs < 1:
      raise ValueError(f"RunnerConfig.jobs must be a positive integer, got {self.jobs!r}")
    if (
        isinstance(self.terminate_timeout, bool)
        or not isinstance(self.terminate_timeout, (int, float))
        or not math.isfinite(self.terminate_timeout)
        or self.terminate_timeout < 0.0
    ):
      raise ValueError(
          f"RunnerConfig.terminate_timeout must be a finite non-negative number, got {self.terminate_timeout!r}"
      )
    if self.timings_limit is not None and (
        isinstance(self.timings_limit, bool)
        or not isinstance(self.timings_limit, int)
        or self.timings_limit < 1
    ):
      raise ValueError(
          f"RunnerConfig.timings_limit must be a positive integer, got {self.timings_limit!r}"
      )
    if self.host_max_workers is not None and (
        isinstance(self.host_max_workers, bool)
        or not isinstance(self.host_max_workers, int)
        or self.host_max_workers < 1
    ):
      raise ValueError(
          f"RunnerConfig.host_max_workers must be a positive integer, got {self.host_max_workers!r}"
      )
    if (
        isinstance(self.host_lock_wait_seconds, bool)
        or not isinstance(self.host_lock_wait_seconds, (int, float))
        or not math.isfinite(self.host_lock_wait_seconds)
        or self.host_lock_wait_seconds < 0.0
    ):
      raise ValueError(
          "RunnerConfig.host_lock_wait_seconds must be a finite non-negative "
          f"number, got {self.host_lock_wait_seconds!r}"
      )
    if self.write_timings_file is not None and self.shard is not None:
      raise ValueError(
          "RunnerConfig.write_timings_file cannot be combined with --shard. "
          "Run a full unsharded suite to refresh timings."
      )


@dataclass(frozen=True, slots=True)
class ModuleResult:
  """Execution result captured for a single isolated unittest module process."""

  module_path: Path
  module_label: str
  returncode: int
  duration_seconds: float
  stdout: str
  stderr: str
  cancelled: bool = False


@dataclass(frozen=True, slots=True)
class RunSummary:
  """Aggregated execution outcome across all selected test modules."""

  results: Tuple[ModuleResult, ...]
  total_discovered: int
  total_selected: int
  passed: int
  failed: int
  cancelled: int
  total_duration_seconds: float
  jobs: int
  exit_code: int
  interrupted_signal: Optional[int] = None


def resolve_jobs(
    raw: Union[str, int],
    *,
    available_cpus: Optional[int] = None,
) -> int:
  """Resolves a worker count specification (``auto`` or positive integer).

  Args:
    raw: Worker count string (``"auto"`` or positive integer digits) or integer.
    available_cpus: Optional CPU count override for deterministic testing.

  Returns:
    Positive integer worker count. ``"auto"`` resolves to
    ``min(detect_available_cpus(), 8)``.

  Raises:
    ValueError: If ``raw`` is a boolean, zero, negative, or non-integer string.
  """
  if isinstance(raw, bool):
    raise ValueError(f"Invalid --jobs value: {raw!r} (booleans are not allowed)")
  if not isinstance(raw, bool) and isinstance(raw, int):
    if raw < 1:
      raise ValueError(f"Invalid --jobs value: {raw} (must be >= 1)")
    return raw
  if not isinstance(raw, str):
    raise ValueError(f"Invalid --jobs value: {raw!r}")
  if raw.lower() == "auto":
    cpus = detect_available_cpus() if available_cpus is None else available_cpus
    if isinstance(cpus, bool) or not isinstance(cpus, int) or cpus < 1:
      raise ValueError(f"available_cpus must be a positive integer, got {cpus!r}")
    return min(cpus, DEFAULT_AUTO_JOBS_CAP)
  if not _POSITIVE_INT_RE.fullmatch(raw):
    raise ValueError(
        f"Invalid --jobs value: {raw!r} (expected 'auto' or positive integer)"
    )
  parsed = int(raw)
  if parsed < 1:
    raise ValueError(f"Invalid --jobs value: {raw!r} (must be >= 1)")
  return parsed


def resolve_host_max_workers(
    raw: Union[str, int] = "auto",
    *,
    available_cpus: Optional[int] = None,
) -> int:
  """Resolves host-wide ``pools/test-workers`` token capacity (``auto`` or positive int).

  When ``raw`` is ``"auto"``, computes ``max(1, C - 2)`` from
  ``detect_available_cpus()`` so 16-core hosts share 14 active workers, 8-core
  hosts share 6, and 4-core hosts share 2.

  Args:
    raw: ``"auto"`` or positive integer worker cap.
    available_cpus: Optional CPU count override for deterministic testing.

  Returns:
    Positive integer host-wide worker pool capacity.

  Raises:
    ValueError: If ``raw`` or ``available_cpus`` is invalid.
  """
  if isinstance(raw, bool):
    raise ValueError(
        f"Invalid host_max_workers value: {raw!r} (booleans are not allowed)"
    )
  if not isinstance(raw, bool) and isinstance(raw, int):
    if raw < 1:
      raise ValueError(f"Invalid host_max_workers value: {raw} (must be >= 1)")
    return raw
  if not isinstance(raw, str):
    raise ValueError(f"Invalid host_max_workers value: {raw!r}")
  if raw.lower() == "auto":
    cpus = detect_available_cpus() if available_cpus is None else available_cpus
    if isinstance(cpus, bool) or not isinstance(cpus, int) or cpus < 1:
      raise ValueError(f"available_cpus must be a positive integer, got {cpus!r}")
    return max(1, cpus - 2)
  if not _POSITIVE_INT_RE.fullmatch(raw):
    raise ValueError(
        f"Invalid host_max_workers value: {raw!r} (expected 'auto' or positive integer)"
    )
  parsed = int(raw)
  if parsed < 1:
    raise ValueError(f"Invalid host_max_workers value: {raw!r} (must be >= 1)")
  return parsed


def parse_shard(raw: str) -> ShardSpec:
  """Parses a strict ``i/N`` shard specification string.

  Args:
    raw: Shard specification in ``i/N`` format where ``1 <= i <= N``.

  Returns:
    Validated ``ShardSpec`` instance.

  Raises:
    ValueError: If ``raw`` does not strictly match ``i/N`` with valid bounds.
  """
  if not isinstance(raw, str):
    raise ValueError(f"Invalid --shard value: {raw!r} (expected i/N)")
  match = _SHARD_SPEC_RE.fullmatch(raw)
  if not match:
    raise ValueError(f"Invalid --shard value: {raw!r} (expected i/N)")
  return ShardSpec(index=int(match.group(1)), total=int(match.group(2)))


def _is_excluded(filename: str, rel_posix: str, excludes: Tuple[str, ...]) -> bool:
  """Returns True when a discovered module matches any configured exclusion rule."""
  stem = Path(filename).stem
  for rule in excludes:
    if (
        filename == rule
        or stem == rule
        or rel_posix == rule
        or fnmatch.fnmatch(filename, rule)
        or fnmatch.fnmatch(rel_posix, rule)
    ):
      return True
  return False


def discover_test_modules(
    tests_dir: Union[str, Path],
    pattern: str = "test_*.py",
    excludes: Sequence[str] = (),
    *,
    timings: Optional[Mapping[str, float]] = None,
) -> List[Path]:
  """Discovers test modules matching ``pattern`` sorted by duration or file size.

  Matches ``unittest.TestLoader.discover()`` recursion by descending only into
  importable Python package subdirectories containing ``__init__.py``.
  Sorts by descending expected duration with POSIX path tie-breaking when ``timings`` matches.
  Falls back to descending byte size when ``timings`` is absent or unmatched.

  Args:
    tests_dir: Directory to scan for test module files.
    pattern: Glob filename pattern (default ``"test_*.py"``).
    excludes: Optional sequence of filenames, stems, relative paths, or globs to skip.
    timings: Optional mapping of relative POSIX paths to recorded float seconds.

  Returns:
    List of resolved ``Path`` objects ordered by descending expected duration
    or descending byte size with relative POSIX path tie-breaking.

  Raises:
    FileNotFoundError: If ``tests_dir`` does not exist or is not a directory.
  """
  root = Path(tests_dir).resolve()
  if not root.is_dir():
    raise FileNotFoundError(f"Tests directory does not exist: {tests_dir}")

  exclude_rules = tuple(excludes)
  entries: List[Tuple[int, str, Path]] = []

  for current_dir, dirnames, filenames in os.walk(root):
    current_path = Path(current_dir)
    dirnames[:] = sorted(
        name
        for name in dirnames
        if name != "__pycache__"
        and not name.startswith(".")
        and name.isidentifier()
        and (current_path / name / "__init__.py").is_file()
    )
    for filename in sorted(filenames):
      if not fnmatch.fnmatch(filename, pattern):
        continue
      file_path = current_path / filename
      if not file_path.is_file():
        continue
      rel_posix = file_path.relative_to(root).as_posix()
      if exclude_rules and _is_excluded(filename, rel_posix, exclude_rules):
        continue
      size_bytes = file_path.stat().st_size
      entries.append((-size_bytes, rel_posix, file_path))

  if timings:
    module_paths = [item[2] for item in entries]
    weights = resolve_module_weights(module_paths, root, timings)
    if weights:
      weighted_entries = [
          (-weights[item[2]], item[1], item[2]) for item in entries
      ]
      weighted_entries.sort(key=lambda item: (item[0], item[1]))
      return [item[2] for item in weighted_entries]

  entries.sort(key=lambda item: (item[0], item[1]))
  return [item[2] for item in entries]


def _lookup_module_weight(
    module_path: Path,
    rel_label: str,
    weights: Mapping[Union[Path, str], float],
    *,
    allow_basename: bool,
) -> Optional[float]:
  """Looks up a finite non-negative weight for ``module_path`` from ``weights``."""
  candidates: List[Union[Path, str]] = [module_path, rel_label, module_path.as_posix()]
  if allow_basename:
    candidates.append(module_path.name)
  for key in candidates:
    if key in weights and _is_valid_duration(weights[key]):
      return float(weights[key])
  return None


def select_shard_modules(
    modules: Sequence[Path],
    shard: ShardSpec,
    *,
    weights: Optional[Mapping[Union[Path, str], float]] = None,
    tests_dir: Optional[Union[str, Path]] = None,
) -> List[Path]:
  """Selects a shard slice using greedy LPT bin-packing or serpentine round-robin.

  Uses greedy LPT bin-packing when ``weights`` supplies at least one valid weight (GH-679).
  Assigns modules in descending weight order to the shard with the lowest total load.
  Falls back to serpentine round-robin over ``shard.total`` blocks when ``weights`` is absent (GH-640).

  Args:
    modules: Sequence of discovered test module paths.
    shard: Validated ``ShardSpec`` specifying 1-based index and shard total.
    weights: Optional mapping of ``Path`` or relative POSIX path strings to
      expected durations in seconds.
    tests_dir: Optional root tests directory used to resolve relative POSIX keys.

  Returns:
    List of module paths assigned to ``shard`` in descending weight order
    (under LPT) or preserving input order (under serpentine fallback).
  """
  materialized = tuple(modules)
  if not materialized:
    return []

  if weights:
    resolved_root = Path(tests_dir).resolve() if tests_dir is not None else None
    labels: List[str] = []
    looked_up: List[Optional[float]] = []
    matched_values: List[float] = []
    for module_path in materialized:
      rel_label = (
          _relative_posix_label(module_path, resolved_root)
          if resolved_root is not None
          else Path(module_path).as_posix()
      )
      labels.append(rel_label)
      found = _lookup_module_weight(
          module_path,
          rel_label,
          weights,
          allow_basename=resolved_root is None,
      )
      looked_up.append(found)
      if found is not None:
        matched_values.append(found)

    if matched_values:
      fallback_weight = statistics.median(matched_values)
      weighted_items = [
          (label, val if val is not None else fallback_weight)
          for label, val in zip(labels, looked_up)
      ]
      indices = select_lpt_shard_indices(
          weighted_items, shard.index, shard.total
      )
      return [materialized[idx] for idx in indices]

  target_slot = shard.index - 1
  selected: List[Path] = []
  for idx, module_path in enumerate(materialized):
    block, offset = divmod(idx, shard.total)
    assigned_slot = offset if block % 2 == 0 else (shard.total - 1 - offset)
    if assigned_slot == target_slot:
      selected.append(module_path)
  return selected


def _escape_fnmatch_literal(filename: str) -> str:
  """Escapes fnmatch glob metacharacters so unittest discover matches one exact file."""
  return re.sub(r"([*?\[])", r"[\1]", filename)


def build_module_command(
    module_path: Path,
    tests_dir: Path,
    python_executable: str,
    failfast: bool = False,
) -> List[str]:
  """Builds an isolated ``unittest discover`` argv list for one test module.

  Uses ``-m unittest discover -s <dir> -p <exact_file>`` so both in-repo tests
  and out-of-repo temporary ``TESTS_DIR`` paths execute identically on Python
  3.11 and newer interpreters.

  Args:
    module_path: Path to the target test module file.
    tests_dir: Root tests directory passed to discovery.
    python_executable: Python interpreter executable path.
    failfast: Whether to pass ``-f`` to ``unittest discover``.

  Returns:
    Explicit ``argv`` command list suitable for ``subprocess.Popen`` with ``shell=False``.
  """
  resolved_module = Path(module_path).resolve()
  resolved_root = Path(tests_dir).resolve()
  exact_pattern = _escape_fnmatch_literal(resolved_module.name)

  argv: List[str] = [
      python_executable,
      "-m",
      "unittest",
      "discover",
      "-s",
      str(resolved_module.parent),
  ]
  if resolved_module.parent != resolved_root:
    argv.extend(["-t", str(resolved_root)])
  argv.extend(["-p", exact_pattern, "-v"])
  if failfast:
    argv.append("-f")
  return argv


def format_timings_report(
    results: Sequence[ModuleResult], limit: int = DEFAULT_TIMINGS_COUNT
) -> str:
  """Formats the slowest completed test modules in descending duration order.

  Args:
    results: Sequence of ``ModuleResult`` instances from a runner execution.
    limit: Maximum number of slowest modules to display (must be >= 1).

  Returns:
    Formatted multi-line timing summary string (empty string if no completed modules).

  Raises:
    ValueError: If ``limit`` is not a positive integer or is a boolean.
  """
  if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
    raise ValueError(f"Timings limit must be a positive integer, got {limit!r}")

  completed = [
      res
      for res in results
      if not res.cancelled and math.isfinite(res.duration_seconds)
  ]
  if not completed:
    return ""

  ranked = sorted(
      completed, key=lambda res: (-res.duration_seconds, res.module_label)
  )
  selected = ranked[:limit]
  lines = [f"Slowest {len(selected)} module(s):"]
  for res in selected:
    status = "ok" if res.returncode == 0 else f"exit {res.returncode}"
    lines.append(f"  {res.duration_seconds:6.2f}s  {res.module_label} ({status})")
  return "\n".join(lines) + "\n"


def _parse_positive_int_flag(raw: str, flag_name: str) -> int:
  """Parses a strictly positive integer CLI flag value.

  Args:
    raw: Raw CLI argument string.
    flag_name: Flag label for error diagnostics.

  Returns:
    Positive integer value.

  Raises:
    ScriptArgumentError: If ``raw`` is not a strictly positive integer.
  """
  if not _POSITIVE_INT_RE.fullmatch(raw) or int(raw) < 1:
    raise ScriptArgumentError(
        f"Invalid {flag_name} value: {raw!r} (must be a positive integer)",
        exit_code=2,
    )
  return int(raw)


class ParallelTestRunner:
  """Runs discovered unittest modules across isolated child Python processes.

  Uses ``concurrent.futures.ThreadPoolExecutor`` to supervise isolated
  ``subprocess.Popen`` children drained via ``communicate()`` so process-global
  ``os.chdir()`` mutations stay isolated without ``multiprocessing`` ``fork``
  hazards (SCAR-LANG-PYTHON-CONC-0001, SCAR-LANG-PYTHON-SYS-0001).
  """

  def __init__(
      self,
      config: RunnerConfig,
      *,
      stdout: Optional[TextIO] = None,
      stderr: Optional[TextIO] = None,
      popen_factory: Optional[Callable[..., subprocess.Popen]] = None,
      base_env: Optional[Mapping[str, str]] = None,
      install_signal_handlers: bool = True,
  ) -> None:
    """Initializes the parallel test runner with injectable collaborators.

    Args:
      config: Immutable ``RunnerConfig`` governing discovery and concurrency.
      stdout: Output stream for module stdout and summary lines.
      stderr: Error stream for module stderr and failure diagnostics.
      popen_factory: Optional ``subprocess.Popen`` factory for hermetic tests.
      base_env: Optional base environment mapping (defaults to ``os.environ``).
      install_signal_handlers: Whether to install main-thread POSIX signal handlers.
    """
    self.config = config
    self.stdout: TextIO = stdout if stdout is not None else sys.stdout
    self.stderr: TextIO = stderr if stderr is not None else sys.stderr
    self._popen_factory = popen_factory if popen_factory is not None else subprocess.Popen
    self._base_env: Dict[str, str] = (
        dict(base_env) if base_env is not None else dict(os.environ)
    )
    self._install_signal_handlers = install_signal_handlers
    self._state_lock = threading.RLock()
    self._io_lock = threading.Lock()
    self._cancel_event = threading.Event()
    self._active_procs: Set[subprocess.Popen] = set()
    self._active_leases: Set[SlotLease] = set()
    self._active_futures: List[futures.Future] = []
    self._interrupted_signal: Optional[int] = None
    self._host_pool: Optional[AtomicSlotPool] = None

  def _resolve_worker_temp_parent(self) -> Optional[str]:
    """Resolves a writable parent temp directory from base_env or returns None."""
    for env_key in ("TMPDIR", "TEMP", "TMP"):
      raw = self._base_env.get(env_key)
      if not raw or not raw.strip():
        continue
      candidate = os.path.abspath(os.path.expanduser(raw.strip()))
      if os.path.isdir(candidate) and os.access(candidate, os.W_OK | os.X_OK):
        return candidate
    return None

  def _create_worker_temp_dir(self) -> tempfile.TemporaryDirectory:
    """Creates a per-run parent temporary directory for child worker subprocesses."""
    parent_dir = self._resolve_worker_temp_parent()
    if parent_dir is not None:
      try:
        return tempfile.TemporaryDirectory(
            prefix=WORKER_TEMP_DIR_PREFIX,
            dir=parent_dir,
        )
      except OSError as exc:
        logger.debug(
            "Failed to create worker temp dir under %s (%s); falling back to OS tempdir",
            parent_dir,
            exc,
        )
    return tempfile.TemporaryDirectory(prefix=WORKER_TEMP_DIR_PREFIX)

  @staticmethod
  def _cleanup_worker_temp_dir(
      worker_tmp_dir: tempfile.TemporaryDirectory,
  ) -> None:
    """Removes the per-run worker temporary directory, repairing permissions if needed."""
    tmp_path = worker_tmp_dir.name
    try:
      worker_tmp_dir.cleanup()
    except OSError as exc:
      logger.debug(
          "Initial cleanup of worker temp dir %s failed (%s); relaxing permissions and retrying",
          tmp_path,
          exc,
      )
    if not os.path.exists(tmp_path):
      return
    try:
      os.chmod(tmp_path, 0o700)
    except OSError as exc:
      logger.debug("Unable to chmod worker temp root %s: %s", tmp_path, exc)
    for root, dirs, files in os.walk(tmp_path, topdown=True, followlinks=False):
      try:
        os.chmod(root, 0o700)
      except OSError as exc:
        logger.debug("Unable to chmod directory %s: %s", root, exc)
      for dir_name in dirs:
        dir_path = os.path.join(root, dir_name)
        if not os.path.islink(dir_path):
          try:
            os.chmod(dir_path, 0o700)
          except OSError as exc:
            logger.debug("Unable to chmod subdirectory %s: %s", dir_path, exc)
      for file_name in files:
        file_path = os.path.join(root, file_name)
        if not os.path.islink(file_path):
          try:
            os.chmod(file_path, 0o600)
          except OSError as exc:
            logger.debug("Unable to chmod file %s: %s", file_path, exc)
    shutil.rmtree(tmp_path, ignore_errors=True)

  def _build_child_env(
      self,
      *,
      worker_tmp_dir: Optional[Union[str, Path]] = None,
  ) -> Dict[str, str]:
    """Builds the child process environment with bytecode, alerts, title, and temp isolation."""
    child_env = dict(self._base_env)
    child_env["PYTHONDONTWRITEBYTECODE"] = "1"
    child_env.setdefault(DISABLE_ALERTS_ENV_VAR, "1")
    child_env.setdefault(DISABLE_TERMINAL_TITLE_ENV_VAR, "1")
    if self.config.host_lock_dir is not None:
      child_env[NESTED_HOST_POOL_ENV_VAR] = "1"
    if worker_tmp_dir is not None:
      tmp_str = os.fspath(worker_tmp_dir)
      child_env["TMPDIR"] = tmp_str
      child_env["TEMP"] = tmp_str
      child_env["TMP"] = tmp_str
    return child_env

  def _cancel_pending_futures(self) -> None:
    """Cancels all queued executor futures that have not yet started."""
    with self._state_lock:
      pending = list(self._active_futures)
    for fut in pending:
      fut.cancel()

  def _terminate_late_subprocess(self, proc: subprocess.Popen) -> None:
    """Terminates and drains a subprocess spawned across a cancellation TOCTOU boundary."""
    if proc.poll() is None:
      try:
        proc.terminate()
      except OSError as exc:
        logger.debug("Error terminating late child process: %s", exc)
    timeout = max(0.0, self.config.terminate_timeout)
    try:
      proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
      try:
        proc.kill()
      except OSError as exc:
        logger.debug("Error killing late child process: %s", exc)
      proc.communicate()

  def _terminate_active_subprocesses(self, *, wait_for_exit: bool = True) -> None:
    """Broadcasts SIGTERM to active children, waits on one deadline, and escalates to SIGKILL."""
    with self._state_lock:
      self._cancel_event.set()
      live_procs = [proc for proc in self._active_procs if proc.poll() is None]

    # Phase 1: Broadcast SIGTERM to every live child process outside the lock.
    signaled: List[subprocess.Popen] = []
    for proc in live_procs:
      if proc.poll() is not None:
        continue
      try:
        proc.terminate()
      except OSError as exc:
        logger.debug("Error terminating child process: %s", exc)
        continue
      signaled.append(proc)

    if not wait_for_exit or not signaled:
      return

    # Phase 2: Wait under one shared monotonic deadline while worker threads drain pipes.
    deadline = time.monotonic() + max(0.0, self.config.terminate_timeout)
    while time.monotonic() < deadline:
      if all(proc.poll() is not None for proc in signaled):
        return
      time.sleep(0.02)

    killed: List[subprocess.Popen] = []
    for proc in signaled:
      if proc.poll() is None:
        try:
          proc.kill()
        except OSError as exc:
          logger.debug("Error killing stubborn child process: %s", exc)
        else:
          killed.append(proc)

    if killed:
      kill_deadline = time.monotonic() + max(0.5, self.config.terminate_timeout)
      while time.monotonic() < kill_deadline:
        if all(proc.poll() is not None for proc in killed):
          break
        time.sleep(0.01)

  def _release_active_leases(self) -> None:
    """Releases all active host worker-token leases owned by this runner outside locks."""
    with self._state_lock:
      leases = list(self._active_leases)
      self._active_leases.clear()
    for lease in leases:
      try:
        lease.release()
      except Exception as exc:  # pylint: disable=broad-except
        logger.debug("Error releasing host worker lease %s: %s", lease.slot_path, exc)

  def _on_signal_cleanup(self, trap: SignalTrap) -> None:
    """SignalTrap cleanup callback recording the signal and aborting workers outside locks."""
    if trap.last_signal is None:
      return
    with self._state_lock:
      if self._interrupted_signal is None:
        self._interrupted_signal = trap.last_signal
      self._cancel_event.set()
    self._cancel_pending_futures()
    self._terminate_active_subprocesses(wait_for_exit=True)
    self._release_active_leases()

  def _run_single_module(
      self,
      module_path: Path,
      resolved_tests_dir: Path,
      python_executable: str,
      child_env: Mapping[str, str],
  ) -> ModuleResult:
    """Executes one test module in an isolated child process and captures output."""
    module_label = module_path.relative_to(resolved_tests_dir).as_posix()
    if self._cancel_event.is_set():
      return ModuleResult(
          module_path=module_path,
          module_label=module_label,
          returncode=0,
          duration_seconds=0.0,
          stdout="",
          stderr="",
          cancelled=True,
      )

    lease: Optional[SlotLease] = None
    if self._host_pool is not None:
      try:
        lease = self._host_pool.acquire(cancel_event=self._cancel_event)
      except ConcurrencyGateCancelledError:
        return ModuleResult(
            module_path=module_path,
            module_label=module_label,
            returncode=0,
            duration_seconds=0.0,
            stdout="",
            stderr="",
            cancelled=True,
        )
      with self._state_lock:
        if self._cancel_event.is_set():
          cancelled_after_acquire = True
        else:
          self._active_leases.add(lease)
          cancelled_after_acquire = False
      if cancelled_after_acquire:
        lease.release()
        return ModuleResult(
            module_path=module_path,
            module_label=module_label,
            returncode=0,
            duration_seconds=0.0,
            stdout="",
            stderr="",
            cancelled=True,
        )

    try:
      argv = build_module_command(
          module_path=module_path,
          tests_dir=resolved_tests_dir,
          python_executable=python_executable,
          failfast=self.config.failfast,
      )
      started = time.perf_counter()
      cwd_arg = str(self.config.cwd) if self.config.cwd is not None else None
      try:
        proc = self._popen_factory(
            argv,
            cwd=cwd_arg,
            env=dict(child_env),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
      except BaseException:
        self._cancel_event.set()
        raise

      terminate_now = False
      with self._state_lock:
        if self._cancel_event.is_set():
          terminate_now = True
        else:
          self._active_procs.add(proc)

      if terminate_now:
        self._terminate_late_subprocess(proc)
        return ModuleResult(
            module_path=module_path,
            module_label=module_label,
            returncode=proc.returncode if proc.returncode is not None else -15,
            duration_seconds=time.perf_counter() - started,
            stdout="",
            stderr="",
            cancelled=True,
        )

      try:
        stdout_text, stderr_text = proc.communicate()
      finally:
        with self._state_lock:
          self._active_procs.discard(proc)

      duration = time.perf_counter() - started
      returncode = proc.returncode if proc.returncode is not None else 1
      was_cancelled = self._cancel_event.is_set() and returncode != 0
      if self.config.failfast and returncode != 0 and not was_cancelled:
        self._cancel_event.set()
      return ModuleResult(
          module_path=module_path,
          module_label=module_label,
          returncode=returncode,
          duration_seconds=duration,
          stdout=stdout_text or "",
          stderr=stderr_text or "",
          cancelled=was_cancelled,
      )
    finally:
      if lease is not None:
        with self._state_lock:
          self._active_leases.discard(lease)
        lease.release()

  def _emit_module_output(self, result: ModuleResult) -> None:
    """Writes one completed module's buffered stdout and stderr atomically."""
    if result.cancelled:
      return
    with self._io_lock:
      if result.stdout:
        self.stdout.write(result.stdout)
        if not result.stdout.endswith("\n"):
          self.stdout.write("\n")
        self.stdout.flush()
      if result.stderr:
        self.stderr.write(result.stderr)
        if not result.stderr.endswith("\n"):
          self.stderr.write("\n")
        self.stderr.flush()

  def run(self) -> RunSummary:
    """Discovers, schedules, and executes selected test modules in parallel.

    Isolates child worker temporary files under one per-run parent ``TMPDIR``
    (``TMPDIR``, ``TEMP``, and ``TMP``). Removes that directory in ``finally``
    after all workers exit on normal runs, ``--failfast`` aborts, exceptions,
    or signals (GH-844). Caps ``effective_jobs`` to ``effective_host_max`` when
    the host-wide slot pool is enabled so internal worker threads do not exceed
    pool capacity and starve longer LPT-ordered modules.

    Returns:
      Immutable ``RunSummary`` describing module outcomes, timings, and exit code.
    """
    with self._state_lock:
      self._cancel_event.clear()
      self._interrupted_signal = None
      self._active_procs.clear()
      self._active_leases.clear()
      self._active_futures = []

    run_started = time.perf_counter()
    resolved_tests_dir = Path(self.config.tests_dir).resolve()
    effective_host_max: Optional[int] = None
    if self.config.host_lock_dir is not None:
      effective_host_max = (
          self.config.host_max_workers
          if self.config.host_max_workers is not None
          else resolve_host_max_workers("auto")
      )
      self._host_pool = AtomicSlotPool(
          TEST_WORKERS_POOL_NAME,
          max_slots=effective_host_max,
          lock_dir=self.config.host_lock_dir,
          workspace_path=str(self.config.cwd or resolved_tests_dir),
          wait_seconds=self.config.host_lock_wait_seconds,
          register_signal_trap=False,
      )
    else:
      self._host_pool = None
    loaded_timings = (
        load_test_timings(self.config.timings_file)
        if self.config.timings_file is not None
        else {}
    )
    discovered = discover_test_modules(
        resolved_tests_dir,
        pattern=self.config.pattern,
        excludes=self.config.excludes,
        timings=loaded_timings or None,
    )
    if not discovered:
      self.stderr.write(
          f"No test modules matching {self.config.pattern!r} found in {resolved_tests_dir}\n"
      )
      return RunSummary(
          results=(),
          total_discovered=0,
          total_selected=0,
          passed=0,
          failed=0,
          cancelled=0,
          total_duration_seconds=time.perf_counter() - run_started,
          jobs=self.config.jobs,
          exit_code=1,
      )

    if self.config.shard is not None:
      module_weights = (
          resolve_module_weights(discovered, resolved_tests_dir, loaded_timings)
          if loaded_timings
          else {}
      )
      selected = select_shard_modules(
          discovered,
          self.config.shard,
          weights=module_weights or None,
          tests_dir=resolved_tests_dir,
      )
    else:
      selected = discovered

    if not selected:
      shard = self.config.shard
      shard_label = f"{shard.index}/{shard.total}" if shard is not None else ""
      self.stdout.write(
          f"Shard {shard_label}: 0 of {len(discovered)} module(s) assigned; nothing to run.\n"
      )
      return RunSummary(
          results=(),
          total_discovered=len(discovered),
          total_selected=0,
          passed=0,
          failed=0,
          cancelled=0,
          total_duration_seconds=time.perf_counter() - run_started,
          jobs=self.config.jobs,
          exit_code=0,
      )

    python_executable = self.config.python_executable or sys.executable
    effective_jobs = min(self.config.jobs, len(selected))
    if self._host_pool is not None and effective_host_max is not None:
      effective_jobs = min(effective_jobs, effective_host_max)

    collected: List[ModuleResult] = []
    passed = 0
    failed = 0
    cancelled = 0
    failfast_aborted = False

    use_signal_trap = (
        self._install_signal_handlers
        and threading.current_thread() is threading.main_thread()
    )
    trap_ctx = (
        SignalTrap(exit_on_signal=False, cleanup_on_exit=False)
        if use_signal_trap
        else contextlib.nullcontext(None)
    )

    worker_tmp_dir = self._create_worker_temp_dir()
    try:
      child_env = self._build_child_env(worker_tmp_dir=worker_tmp_dir.name)
      with trap_ctx as trap:
        if trap is not None:
          trap.register_cleanup(self._on_signal_cleanup, trap)

        with futures.ThreadPoolExecutor(max_workers=effective_jobs) as executor:
          future_map = {
              executor.submit(
                  self._run_single_module,
                  module_path,
                  resolved_tests_dir,
                  python_executable,
                  child_env,
              ): module_path
              for module_path in selected
          }
          with self._state_lock:
            self._active_futures = list(future_map.keys())

          try:
            for fut in futures.as_completed(future_map):
              if fut.cancelled():
                cancelled += 1
                continue
              result = fut.result()
              collected.append(result)
              self._emit_module_output(result)
              if result.cancelled:
                cancelled += 1
              elif result.returncode == 0:
                passed += 1
              else:
                failed += 1
                if self.config.failfast and not failfast_aborted:
                  failfast_aborted = True
                  self._cancel_pending_futures()
                  self._terminate_active_subprocesses(wait_for_exit=True)
          except BaseException:
            self._cancel_pending_futures()
            self._terminate_active_subprocesses(wait_for_exit=True)
            self._release_active_leases()
            raise
          finally:
            with self._state_lock:
              self._active_futures = []
            self._release_active_leases()
    finally:
      self._cleanup_worker_temp_dir(worker_tmp_dir)

    total_duration = time.perf_counter() - run_started
    if self.config.timings_limit is not None:
      timings_text = format_timings_report(
          collected, limit=self.config.timings_limit
      )
      if timings_text:
        self.stdout.write(timings_text)

    self.stdout.write(
        f"Parallel test summary: {passed} passed, {failed} failed, "
        f"{cancelled} cancelled ({len(selected)} selected, jobs={effective_jobs}) "
        f"in {total_duration:.2f}s\n"
    )
    self.stdout.flush()

    if self._interrupted_signal is not None:
      exit_code = 128 + self._interrupted_signal
    elif failed > 0:
      exit_code = 1
    else:
      exit_code = 0

    if (
        self.config.write_timings_file is not None
        and exit_code == 0
        and cancelled == 0
        and self._interrupted_signal is None
    ):
      recorded_timings = {
          res.module_label: res.duration_seconds
          for res in collected
          if not res.cancelled and math.isfinite(res.duration_seconds)
      }
      write_test_timings(self.config.write_timings_file, recorded_timings)

    return RunSummary(
        results=tuple(collected),
        total_discovered=len(discovered),
        total_selected=len(selected),
        passed=passed,
        failed=failed,
        cancelled=cancelled,
        total_duration_seconds=total_duration,
        jobs=effective_jobs,
        exit_code=exit_code,
        interrupted_signal=self._interrupted_signal,
    )


class RunTestsScript(BaseScript):
  """BaseScript CLI controller for the stdlib parallel test runner (GH-548, SCAR-ARCH-0005)."""

  def __init__(self) -> None:
    """Initializes default runner configuration state."""
    super().__init__()
    self.config: Optional[RunnerConfig] = None
    self.last_summary: Optional[RunSummary] = None

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI options into an immutable ``RunnerConfig``.

    Honors ``--no-host-pool`` and ``MAKEFLOW_NO_HOST_POOL`` to disable host-wide
    ``pools/test-workers`` coordination while allowing explicit ``--host-lock-dir``
    to override environment opt-outs.

    Args:
      args: Optional list of CLI argument strings.

    Raises:
      ScriptArgumentError: If any CLI flag value fails validation.
    """
    super().parse_args(args)
    parser = ScriptArgumentParser(
        prog="run_tests.py",
        description="Run unittest modules in parallel isolated Python subprocesses.",
    )
    parser.add_argument(
        "--tests-dir",
        default="tests",
        help="Directory containing test modules (default: tests).",
    )
    parser.add_argument(
        "--pattern",
        default="test_*.py",
        help="Glob pattern matching test module filenames (default: test_*.py).",
    )
    parser.add_argument(
        "--jobs",
        default="auto",
        help="Worker count: 'auto' (min(detect_available_cpus(), 8)) or positive integer N.",
    )
    parser.add_argument(
        "--failfast",
        action="store_true",
        help="Stop queued modules and terminate active sibling workers on first failure.",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Filename, stem, or glob pattern to exclude (repeatable; default empty).",
    )
    parser.add_argument(
        "--shard",
        default=None,
        help="Optional 1-based shard specifier i/N using greedy LPT with --timings-file or serpentine fallback.",
    )
    parser.add_argument(
        "--timings",
        nargs="?",
        const=str(DEFAULT_TIMINGS_COUNT),
        default=None,
        metavar="N",
        help="Print top N slowest completed modules (default 10 when flag is bare).",
    )
    parser.add_argument(
        "--timings-file",
        default=None,
        metavar="PATH",
        help="Optional JSON timing manifest mapping relative POSIX test paths to float seconds.",
    )
    parser.add_argument(
        "--write-timings",
        default=None,
        metavar="PATH",
        help="Write sorted 2-decimal JSON timings manifest after a clean full unsharded run.",
    )
    parser.add_argument(
        "--host-max-workers",
        default=None,
        help="Host-wide worker token pool cap: 'auto' (max(1, C - 2)) or positive integer.",
    )
    parser.add_argument(
        "--host-lock-dir",
        default=None,
        help="Optional root lock directory for pools/test-workers (defaults to WORKFLOW_LOCK_DIR or ~/.workflow/locks).",
    )
    parser.add_argument(
        "--no-host-pool",
        action="store_true",
        help="Disable host-wide pools/test-workers token coordination (also disabled when MAKEFLOW_NO_HOST_POOL=1).",
    )

    parsed = parser.parse_args(self.raw_args)

    workspace_dir = safe_getcwd()
    loaded_cfg = WorkflowConfigLoader(
        context=PathContext(workspace_dir=workspace_dir)
    ).resolve_workflow_config()
    testing_cfg = loaded_cfg.get("testing") if isinstance(loaded_cfg, dict) else {}
    if not isinstance(testing_cfg, dict):
      testing_cfg = {}

    raw_jobs: Union[str, int] = parsed.jobs
    if isinstance(raw_jobs, str) and raw_jobs.lower() == "auto":
      cfg_jobs = testing_cfg.get("jobs", "auto")
      if cfg_jobs != "auto":
        raw_jobs = cfg_jobs

    try:
      jobs = resolve_jobs(raw_jobs)
    except ValueError as exc:
      raise ScriptArgumentError(str(exc), exit_code=2) from exc

    raw_host_workers: Union[str, int] = (
        parsed.host_max_workers
        if parsed.host_max_workers is not None
        else testing_cfg.get("hostMaxWorkers", "auto")
    )
    try:
      host_max_workers = resolve_host_max_workers(raw_host_workers)
    except ValueError as exc:
      raise ScriptArgumentError(str(exc), exit_code=2) from exc

    nested_in_host_pool = (
        parsed.host_lock_dir is None
        and os.environ.get(NESTED_HOST_POOL_ENV_VAR) == "1"
    )
    env_no_host_pool = (
        parsed.host_lock_dir is None and _is_host_pool_disabled_by_env()
    )
    host_lock_dir: Optional[Path] = (
        None
        if (parsed.no_host_pool or env_no_host_pool or nested_in_host_pool)
        else Path(resolve_default_lock_dir(parsed.host_lock_dir))
    )

    shard: Optional[ShardSpec] = None
    if parsed.shard is not None:
      try:
        shard = parse_shard(parsed.shard)
      except ValueError as exc:
        raise ScriptArgumentError(str(exc), exit_code=2) from exc

    timings_limit: Optional[int] = None
    if parsed.timings is not None:
      timings_limit = _parse_positive_int_flag(parsed.timings, "--timings")

    timings_file: Optional[Path] = (
        Path(parsed.timings_file) if parsed.timings_file else None
    )
    write_timings_file: Optional[Path] = None
    if parsed.write_timings is not None:
      stripped_write_path = parsed.write_timings.strip()
      if not stripped_write_path:
        raise ScriptArgumentError(
            "--write-timings path must be non-empty",
            exit_code=2,
        )
      write_timings_file = Path(stripped_write_path)
    if write_timings_file is not None and shard is not None:
      raise ScriptArgumentError(
          "--write-timings cannot be combined with --shard. Run a full suite to refresh timings.",
          exit_code=2,
      )

    self.config = RunnerConfig(
        tests_dir=Path(parsed.tests_dir),
        pattern=parsed.pattern,
        jobs=jobs,
        failfast=bool(parsed.failfast),
        excludes=tuple(parsed.exclude),
        shard=shard,
        timings_limit=timings_limit,
        timings_file=timings_file,
        write_timings_file=write_timings_file,
        python_executable=sys.executable,
        host_lock_dir=host_lock_dir,
        host_max_workers=host_max_workers,
    )

  def run(self) -> int:
    """Executes the configured ``ParallelTestRunner`` and returns its exit code.

    Returns:
      Process exit code (0 on pass, non-zero on failure, empty discovery, or signal).

    Raises:
      ScriptArgumentError: If ``parse_args`` has not populated ``self.config``.
    """
    if self.config is None:
      raise ScriptArgumentError("Runner configuration was not parsed.", exit_code=2)
    runner = ParallelTestRunner(
        self.config,
        stdout=self.stdout,
        stderr=self.stderr,
    )
    self.last_summary = runner.run()
    return self.last_summary.exit_code

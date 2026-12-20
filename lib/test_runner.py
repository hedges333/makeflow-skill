"""Zero-dependency stdlib parallel unittest runner and CLI controller (GH-548).

Provides pure test discovery, file-size-descending scheduling (LPT proxy),
round-robin sharding, exclusion filtering, command generation, and timing
summaries without third-party dependencies (SCAR-DEP-0001).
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
import subprocess
import sys
import threading
import time
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set, TextIO, Tuple, Union

from lib.base_script import BaseScript, ScriptArgumentError, ScriptArgumentParser
from lib.signal_trap import SignalTrap

logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())

DEFAULT_AUTO_JOBS_CAP: int = 8
DEFAULT_TIMINGS_COUNT: int = 10
_POSITIVE_INT_RE = re.compile(r"\A[0-9]+\Z")
_SHARD_SPEC_RE = re.compile(r"\A([0-9]+)/([0-9]+)\Z")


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
  python_executable: str = ""
  cwd: Optional[Path] = None
  terminate_timeout: float = 2.0

  def __post_init__(self) -> None:
    """Validates numeric bounds on construction (SCAR-ARCH-0024).

    Raises:
      ValueError: If ``jobs``, ``terminate_timeout``, or ``timings_limit`` is
        a boolean, non-finite, or outside its valid numeric envelope.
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


def resolve_jobs(raw: Union[str, int]) -> int:
  """Resolves a worker count specification (``auto`` or positive integer).

  Args:
    raw: Worker count string (``"auto"`` or positive integer digits) or integer.

  Returns:
    Positive integer worker count. ``"auto"`` resolves to ``min(os.cpu_count() or 1, 8)``.

  Raises:
    ValueError: If ``raw`` is a boolean, zero, negative, or non-integer string.
  """
  if isinstance(raw, bool):
    raise ValueError(f"Invalid --jobs value: {raw!r} (booleans are not allowed)")
  if isinstance(raw, int):
    if raw < 1:
      raise ValueError(f"Invalid --jobs value: {raw} (must be >= 1)")
    return raw
  if not isinstance(raw, str):
    raise ValueError(f"Invalid --jobs value: {raw!r}")
  if raw.lower() == "auto":
    return min(os.cpu_count() or 1, DEFAULT_AUTO_JOBS_CAP)
  if not _POSITIVE_INT_RE.fullmatch(raw):
    raise ValueError(
        f"Invalid --jobs value: {raw!r} (expected 'auto' or positive integer)"
    )
  parsed = int(raw)
  if parsed < 1:
    raise ValueError(f"Invalid --jobs value: {raw!r} (must be >= 1)")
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
) -> List[Path]:
  """Discovers test modules matching ``pattern`` sorted by descending file size.

  Matches ``unittest.TestLoader.discover()`` recursion semantics by descending
  only into importable Python package subdirectories (valid Python identifier
  names containing an ``__init__.py`` file).

  Args:
    tests_dir: Directory to scan for test module files.
    pattern: Glob filename pattern (default ``"test_*.py"``).
    excludes: Optional sequence of filenames, stems, relative paths, or globs to skip.

  Returns:
    List of resolved ``Path`` objects ordered by descending byte size with
    deterministic relative POSIX path tie-breaking.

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

  entries.sort(key=lambda item: (item[0], item[1]))
  return [item[2] for item in entries]


def select_shard_modules(
    modules: Sequence[Path], shard: ShardSpec
) -> List[Path]:
  """Selects a round-robin shard slice over ordered test modules.

  Args:
    modules: Ordered sequence of discovered test module paths.
    shard: Validated ``ShardSpec`` specifying 1-based index and shard total.

  Returns:
    List of module paths assigned to ``shard``.
  """
  materialized = tuple(modules)
  target_remainder = shard.index - 1
  return [
      module_path
      for idx, module_path in enumerate(materialized)
      if idx % shard.total == target_remainder
  ]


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
    self._active_futures: List[futures.Future] = []
    self._interrupted_signal: Optional[int] = None

  def _build_child_env(self) -> Dict[str, str]:
    """Builds the child process environment with bytecode writing disabled."""
    child_env = dict(self._base_env)
    child_env["PYTHONDONTWRITEBYTECODE"] = "1"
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

    for proc in signaled:
      if proc.poll() is None:
        try:
          proc.kill()
        except OSError as exc:
          logger.debug("Error killing stubborn child process: %s", exc)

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

    Returns:
      Immutable ``RunSummary`` describing module outcomes, timings, and exit code.
    """
    with self._state_lock:
      self._cancel_event.clear()
      self._interrupted_signal = None
      self._active_procs.clear()
      self._active_futures = []

    run_started = time.perf_counter()
    resolved_tests_dir = Path(self.config.tests_dir).resolve()
    discovered = discover_test_modules(
        resolved_tests_dir,
        pattern=self.config.pattern,
        excludes=self.config.excludes,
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
      selected = select_shard_modules(discovered, self.config.shard)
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
    child_env = self._build_child_env()
    effective_jobs = min(self.config.jobs, len(selected))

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
          raise
        finally:
          with self._state_lock:
            self._active_futures = []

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
        help="Worker count: 'auto' (min(cpu_count, 8)) or positive integer N.",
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
        help="Optional 1-based shard specifier i/N using round-robin over size-sorted modules.",
    )
    parser.add_argument(
        "--timings",
        nargs="?",
        const=str(DEFAULT_TIMINGS_COUNT),
        default=None,
        metavar="N",
        help="Print top N slowest completed modules (default 10 when flag is bare).",
    )

    parsed = parser.parse_args(self.raw_args)

    try:
      jobs = resolve_jobs(parsed.jobs)
    except ValueError as exc:
      raise ScriptArgumentError(str(exc), exit_code=2) from exc

    shard: Optional[ShardSpec] = None
    if parsed.shard is not None:
      try:
        shard = parse_shard(parsed.shard)
      except ValueError as exc:
        raise ScriptArgumentError(str(exc), exit_code=2) from exc

    timings_limit: Optional[int] = None
    if parsed.timings is not None:
      timings_limit = _parse_positive_int_flag(parsed.timings, "--timings")

    self.config = RunnerConfig(
        tests_dir=Path(parsed.tests_dir),
        pattern=parsed.pattern,
        jobs=jobs,
        failfast=bool(parsed.failfast),
        excludes=tuple(parsed.exclude),
        shard=shard,
        timings_limit=timings_limit,
        python_executable=sys.executable,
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

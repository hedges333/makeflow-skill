"""CLI runner for serializing host-wide test commands behind an atomic directory lock (GH-705).

Implements ``WithHostLockScript`` as a ``BaseScript`` Template Method subclass
(``SCAR-ARCH-0005``) that acquires the 1-slot per-host ``make-test`` lock from
``lib/concurrency_gate.py``, exports ``MAKEFLOW_TEST_LOCK_HELD=1`` into the
wrapped child process environment, forwards termination signals cleanly to the
child process group before releasing the slot (``SCAR-SYS-0007``), and honors
re-entrancy and explicit opt-out controls.
"""

import argparse
import contextlib
import errno
import math
import os
import signal
import subprocess
import threading
import time
from typing import Callable, Dict, List, Mapping, Optional

from lib.base_script import BaseScript, ScriptArgumentError, ScriptArgumentParser
from lib.concurrency_gate import (
    ConcurrencyGateTimeoutError,
    DEFAULT_POLL_INTERVAL_SECONDS,
    DEFAULT_TEST_LOCK_WAIT_SECONDS,
    HOST_TEST_LOCK_DISABLE_ENV_VAR,
    HOST_TEST_LOCK_HELD_ENV_VAR,
    HOST_TEST_LOCK_POOL_NAME,
    acquire_host_test_lock,
    is_host_test_lock_disabled,
    is_host_test_lock_held,
)
from lib.config.agent_paths import PathContext, safe_abspath
from lib.config.loader import WorkflowConfigLoader
from lib.signal_trap import SignalTrap

_DEFAULT_CHILD_TERMINATE_GRACE_SECONDS: float = 2.0
_DEFAULT_CHILD_KILL_WAIT_SECONDS: float = 2.0
_DEFAULT_CHILD_POLL_INTERVAL_SECONDS: float = 0.02


def is_process_group_alive(pgid: int) -> bool:
  """Checks whether any process remains in a POSIX process group.

  Args:
    pgid: POSIX process group ID.

  Returns:
    True when at least one process exists in ``pgid`` (or ``EPERM`` is raised);
    False on Windows, for invalid or non-positive ``pgid``, or when
    ``os.killpg(pgid, 0)`` raises ``ProcessLookupError`` (``ESRCH``).
  """
  if isinstance(pgid, bool) or not isinstance(pgid, int) or pgid <= 0:
    return False
  if os.name == "nt":
    return False
  try:
    os.killpg(pgid, 0)
    return True
  except ProcessLookupError:
    return False
  except PermissionError:
    return True
  except OSError as exc:
    if exc.errno == errno.ESRCH:
      return False
    if exc.errno == errno.EPERM:
      return True
    return False


def _is_proc_or_group_alive(proc: subprocess.Popen) -> bool:
  """Reaps ``proc`` if exited and reports whether ``proc`` or its POSIX group is alive."""
  if proc.poll() is None:
    return True
  if os.name != "nt":
    return is_process_group_alive(proc.pid)
  return False


def terminate_child_process_group(
    proc: subprocess.Popen,
    *,
    grace_seconds: float = _DEFAULT_CHILD_TERMINATE_GRACE_SECONDS,
    post_kill_wait_seconds: float = _DEFAULT_CHILD_KILL_WAIT_SECONDS,
    poll_interval_seconds: float = _DEFAULT_CHILD_POLL_INTERVAL_SECONDS,
) -> None:
  """Terminates a child process group with SIGTERM then SIGKILL escalation.

  Reaps the direct child ``proc`` via ``proc.poll()`` and waits until the
  entire POSIX process group ``pgid == proc.pid`` has exited
  (``os.killpg(pgid, 0)`` raising ``ProcessLookupError`` / ``ESRCH``). Escalates
  to ``SIGKILL`` if any member survives past ``grace_seconds`` and waits up to
  ``post_kill_wait_seconds`` for full process-group teardown before returning.

  Args:
    proc: Running ``subprocess.Popen`` handle started with ``start_new_session=True`` on POSIX.
    grace_seconds: Maximum seconds to wait after ``SIGTERM`` before sending ``SIGKILL``.
    post_kill_wait_seconds: Maximum seconds to wait after ``SIGKILL`` for the
      entire process group to exit.
    poll_interval_seconds: Sleep interval in seconds between liveness polls.
  """
  if not _is_proc_or_group_alive(proc):
    return

  step = max(0.005, float(poll_interval_seconds))
  pgid = proc.pid

  if os.name != "nt":
    try:
      os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
      if proc.poll() is None:
        try:
          proc.terminate()
        except OSError:
          pass
  else:
    try:
      proc.terminate()
    except OSError:
      pass

  deadline = time.monotonic() + max(0.0, grace_seconds)
  while _is_proc_or_group_alive(proc) and time.monotonic() < deadline:
    time.sleep(step)

  if _is_proc_or_group_alive(proc):
    if os.name != "nt":
      try:
        os.killpg(pgid, signal.SIGKILL)
      except (ProcessLookupError, PermissionError, OSError):
        pass
    if proc.poll() is None:
      try:
        proc.kill()
      except OSError:
        pass
    kill_deadline = time.monotonic() + max(0.0, post_kill_wait_seconds)
    while _is_proc_or_group_alive(proc) and time.monotonic() < kill_deadline:
      time.sleep(step)
    if proc.poll() is None:
      try:
        proc.wait(timeout=max(0.0, kill_deadline - time.monotonic()))
      except (subprocess.SubprocessError, OSError):
        pass


class WithHostLockScript(BaseScript):
  """BaseScript wrapper serializing a command behind the per-host ``make-test`` lock."""

  def __init__(
      self,
      *,
      env: Optional[Mapping[str, str]] = None,
      runner_fn: Optional[Callable[[List[str], Dict[str, str]], int]] = None,
      register_signal_trap: bool = True,
      poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
  ) -> None:
    """Initializes the host-lock wrapper with injectable environment and runner hooks.

    Args:
      env: Optional environment mapping overriding ``os.environ`` for hermetic tests.
      runner_fn: Optional callable ``(cmd, child_env) -> exit_code`` overriding
        ``subprocess.Popen`` execution for in-memory unit tests.
      register_signal_trap: Whether to install ``SignalTrap`` on the main thread.
      poll_interval_seconds: Polling interval while waiting for lock contention.
    """
    super().__init__()
    self._env: Dict[str, str] = dict(os.environ if env is None else env)
    self._runner_fn: Optional[Callable[[List[str], Dict[str, str]], int]] = (
        runner_fn
    )
    self._register_signal_trap: bool = bool(register_signal_trap)
    self._poll_interval_seconds: float = float(poll_interval_seconds)

    self.repo_root: str = safe_abspath(".")
    self.pool_name: str = HOST_TEST_LOCK_POOL_NAME
    self.lock_dir: Optional[str] = None
    self.wait_seconds_override: Optional[float] = None
    self.command: List[str] = []
    self._proc_lock = threading.RLock()
    self._active_proc: Optional[subprocess.Popen] = None

  def _build_parser(self) -> ScriptArgumentParser:
    """Builds the non-exiting CLI argument parser for host-lock execution."""
    parser = ScriptArgumentParser(
        prog="with_host_lock.py",
        description=(
            "Serialize a command per host using the 1-slot atomic make-test "
            "directory lock (GH-705, SCAR-SYS-0008)."
        ),
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Workspace directory recorded in owner.json and used for config resolution.",
    )
    parser.add_argument(
        "--pool",
        default=HOST_TEST_LOCK_POOL_NAME,
        help="Host lock pool name (default: make-test).",
    )
    parser.add_argument(
        "--lock-dir",
        default=None,
        help="Optional explicit per-host lock directory override.",
    )
    parser.add_argument(
        "--wait-seconds",
        type=float,
        default=None,
        help="Optional lock wait budget override in seconds.",
    )
    parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="Command to execute under the lock (separate with --).",
    )
    return parser

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI options and validates the wrapped command list.

    Args:
      args: Optional CLI argument list.

    Raises:
      ScriptArgumentError: If no wrapped command is supplied or wait budget is invalid.
    """
    parser = self._build_parser()
    parsed = parser.parse_args(args)
    self.repo_root = safe_abspath(parsed.repo_root or ".")
    self.pool_name = str(parsed.pool or HOST_TEST_LOCK_POOL_NAME)
    self.lock_dir = parsed.lock_dir
    if parsed.wait_seconds is not None:
      if (
          not math.isfinite(parsed.wait_seconds)
          or parsed.wait_seconds < 0.0
      ):
        raise ScriptArgumentError(
            f"--wait-seconds must be a finite number >= 0, got {parsed.wait_seconds!r}",
            exit_code=2,
        )
    self.wait_seconds_override = parsed.wait_seconds

    cmd = list(parsed.command or [])
    if cmd and cmd[0] == "--":
      cmd = cmd[1:]
    if not cmd:
      raise ScriptArgumentError(
          "No wrapped command specified. Usage: with_host_lock.py [options] -- <command> [args...]",
          exit_code=2,
      )
    self.command = cmd

  def _resolve_testing_lock_settings(self) -> tuple:
    """Resolves ``(serialize_enabled, wait_seconds)`` from cascaded workflow config."""
    cfg = WorkflowConfigLoader(
        context=PathContext(workspace_dir=self.repo_root),
        env=self._env,
    ).resolve_workflow_config()
    testing_cfg = cfg.get("testing") if isinstance(cfg, dict) else {}
    serialize_enabled = bool(testing_cfg.get("serializeHostTests", True))
    raw_wait = testing_cfg.get("testLockWaitSeconds", DEFAULT_TEST_LOCK_WAIT_SECONDS)
    cfg_wait = (
        float(raw_wait)
        if not isinstance(raw_wait, bool) and isinstance(raw_wait, (int, float))
        else DEFAULT_TEST_LOCK_WAIT_SECONDS
    )
    wait_seconds = (
        float(self.wait_seconds_override)
        if self.wait_seconds_override is not None
        else cfg_wait
    )
    return serialize_enabled, wait_seconds

  def _terminate_active_child(self) -> None:
    """Terminates the currently active child process group if still running."""
    with self._proc_lock:
      proc = self._active_proc
    if proc is not None:
      terminate_child_process_group(proc)

  def _run_subprocess(self, cmd: List[str], child_env: Dict[str, str]) -> int:
    """Runs the wrapped command in its own POSIX session with SignalTrap cleanup."""
    if self._runner_fn is not None:
      return int(self._runner_fn(cmd, child_env))

    if (
        self._register_signal_trap
        and threading.current_thread() is threading.main_thread()
    ):
      SignalTrap.get_instance().register_cleanup(self._terminate_active_child)

    proc: Optional[subprocess.Popen] = None
    completed_normally = False
    try:
      with self._proc_lock:
        proc = subprocess.Popen(
            cmd,
            env=child_env,
            start_new_session=(os.name != "nt"),
        )
        self._active_proc = proc
      returncode = proc.wait()
      completed_normally = True
    finally:
      if proc is not None and not completed_normally:
        terminate_child_process_group(proc)
      with self._proc_lock:
        if proc is not None and self._active_proc is proc:
          self._active_proc = None

    if returncode < 0:
      return 128 + abs(returncode)
    return int(returncode)

  def run(self) -> int:
    """Acquires the host lock when enabled, runs the wrapped command, and releases on exit.

    Returns:
      Wrapped command exit code, ``124`` on lock wait timeout, or ``1`` on
      host lock directory security failure.
    """
    serialize_enabled, wait_seconds = self._resolve_testing_lock_settings()
    held = is_host_test_lock_held(self._env)
    disabled = is_host_test_lock_disabled(self._env)
    if not serialize_enabled or held or disabled:
      bypass_env = dict(self._env)
      if held:
        bypass_env[HOST_TEST_LOCK_HELD_ENV_VAR] = "1"
      if not serialize_enabled or disabled:
        bypass_env[HOST_TEST_LOCK_DISABLE_ENV_VAR] = "1"
      return self._run_subprocess(self.command, bypass_env)

    signal_trap: Optional[SignalTrap] = None
    if (
        self._register_signal_trap
        and threading.current_thread() is threading.main_thread()
    ):
      signal_trap = SignalTrap.get_instance()

    with contextlib.ExitStack() as stack:
      try:
        stack.enter_context(
            acquire_host_test_lock(
                workspace_path=self.repo_root,
                pool_name=self.pool_name,
                wait_seconds=wait_seconds,
                lock_dir=self.lock_dir,
                env=self._env,
                stderr=self.stderr,
                serialize_enabled=True,
                register_signal_trap=self._register_signal_trap,
                signal_trap=signal_trap,
                poll_interval_seconds=self._poll_interval_seconds,
            )
        )
      except ConcurrencyGateTimeoutError as exc:
        self.stderr.write(
            f"Error: {exc} Increase testing.testLockWaitSeconds or set "
            "MAKEFLOW_DISABLE_TEST_LOCK=1 to bypass.\n"
        )
        return 124
      except PermissionError as exc:
        self.stderr.write(f"Error: Host lock security check failed: {exc}\n")
        return 1

      child_env = dict(self._env)
      child_env[HOST_TEST_LOCK_HELD_ENV_VAR] = "1"
      return self._run_subprocess(self.command, child_env)

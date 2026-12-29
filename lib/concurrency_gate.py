"""Host-wide atomic directory resource pools and CPU affinity detection (GH-633).

Implements a zero-dependency stdlib N-slot semaphore using atomic ``os.mkdir``
directory locks under ``<lock_dir>/pools/<pool_name>/slot-<i>.lock/``
(``SCAR-SYS-0008``), atomic ``owner.json`` promotion via ``os.replace()``,
creation grace windows, ``os.kill(pid, 0)`` stale-PID recovery with atomic
rename-before-remove race protection, and ``threading.RLock``-safe
``SignalTrap`` cleanup (``SCAR-SYS-0007``, ``SCAR-SYS-0009``).
"""

import atexit
import contextlib
from datetime import datetime, timezone
import errno
import json
import logging
import math
import os
import random
import re
import stat
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Set, TextIO, Tuple, Union
import uuid
import weakref

from lib.config.agent_paths import safe_abspath, safe_getcwd
from lib.signal_trap import SignalTrap

logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())

DEFAULT_LOCK_DIR_ENV_VAR: str = "WORKFLOW_LOCK_DIR"
DEFAULT_HOST_LOCK_DIR_ENV_VAR: str = "WORKFLOW_HOST_LOCK_DIR"
HOST_TEST_LOCK_POOL_NAME: str = "make-test"
HOST_TEST_LOCK_HELD_ENV_VAR: str = "MAKEFLOW_TEST_LOCK_HELD"
HOST_TEST_LOCK_DISABLE_ENV_VAR: str = "MAKEFLOW_DISABLE_TEST_LOCK"
DEFAULT_LOCK_WAIT_SECONDS: float = 180.0
DEFAULT_TEST_LOCK_WAIT_SECONDS: float = 1800.0
DEFAULT_WAIT_NOTIFY_INTERVAL_SECONDS: float = 30.0
DEFAULT_CREATION_GRACE_SECONDS: float = 1.0
DEFAULT_POLL_INTERVAL_SECONDS: float = 0.05
_TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes", "on"})

_POOL_NAME_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_ACTIVE_LEASES_LOCK = threading.RLock()
_ACTIVE_LEASES: Set["SlotLease"] = set()
_REGISTERED_TRAPS: "weakref.WeakSet[SignalTrap]" = weakref.WeakSet()


def detect_available_cpus() -> int:
  """Detects usable CPU count respecting Linux cgroup and taskset affinity.

  Calls ``len(os.sched_getaffinity(0))`` when supported by the platform, then
  falls back to ``os.cpu_count() or 1``.

  Returns:
    Positive integer count of available CPUs (always ``>= 1``).
  """
  getaffinity = getattr(os, "sched_getaffinity", None)
  if callable(getaffinity):
    try:
      affinity = getaffinity(0)
      count = len(affinity)
      if count >= 1:
        return count
    except (AttributeError, OSError):
      pass
  fallback = os.cpu_count() or 1
  return max(1, int(fallback))


def resolve_default_lock_dir(
    lock_dir: Optional[Union[str, os.PathLike]] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    home_dir: Optional[str] = None,
) -> str:
  """Resolves the root directory for host-wide workflow lock files.

  Precedence: explicit ``lock_dir`` argument, then ``WORKFLOW_LOCK_DIR``
  environment variable, then ``<home>/.workflow/locks``.

  Args:
    lock_dir: Optional explicit lock directory path.
    env: Optional environment mapping overriding ``os.environ``.
    home_dir: Optional home directory override for hermetic testing.

  Returns:
    Normalized absolute path string to the lock root directory.
  """
  if lock_dir is not None and str(lock_dir).strip():
    raw = os.fspath(lock_dir)
    return safe_abspath(os.path.expanduser(raw))

  source = os.environ if env is None else env
  env_val = source.get(DEFAULT_LOCK_DIR_ENV_VAR)
  if env_val and env_val.strip():
    return safe_abspath(os.path.expanduser(env_val.strip()))

  if home_dir is not None and home_dir.strip():
    base_home = os.path.expanduser(home_dir.strip())
  else:
    env_home = source.get("HOME")
    base_home = (
        os.path.expanduser(env_home.strip())
        if env_home and env_home.strip()
        else os.path.expanduser("~")
    )
  return safe_abspath(os.path.join(base_home, ".workflow", "locks"))


def resolve_host_lock_dir(
    lock_dir: Optional[Union[str, os.PathLike]] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    uid: Optional[int] = None,
) -> str:
  """Resolves the per-host temporary lock root directory (GH-705).

  Precedence: explicit ``lock_dir`` argument, then ``WORKFLOW_HOST_LOCK_DIR``
  environment variable, then ``<tmp>/makeflow-locks-<uid>`` using ``TMPDIR`` or
  ``/tmp`` on POSIX (or ``tempfile.gettempdir()`` on non-POSIX platforms).

  Args:
    lock_dir: Optional explicit host lock directory path.
    env: Optional environment mapping overriding ``os.environ``.
    uid: Optional numeric UID override for hermetic testing.

  Returns:
    Normalized absolute path string to the per-host lock root directory.
  """
  if lock_dir is not None and str(lock_dir).strip():
    raw = os.fspath(lock_dir)
    return safe_abspath(os.path.expanduser(raw))

  source = os.environ if env is None else env
  env_val = source.get(DEFAULT_HOST_LOCK_DIR_ENV_VAR)
  if env_val and env_val.strip():
    return safe_abspath(os.path.expanduser(env_val.strip()))

  raw_tmp = source.get("TMPDIR")
  if raw_tmp and raw_tmp.strip():
    tmp_root = os.path.expanduser(raw_tmp.strip())
  elif os.name != "nt":
    tmp_root = "/tmp"
  else:
    tmp_root = tempfile.gettempdir()

  if uid is not None:
    uid_label = str(int(uid))
  elif hasattr(os, "getuid"):
    uid_label = str(os.getuid())
  else:
    uid_label = "user"
  return safe_abspath(os.path.join(tmp_root, f"makeflow-locks-{uid_label}"))


def ensure_secure_host_lock_dir(
    lock_dir: Union[str, os.PathLike],
    *,
    expected_uid: Optional[int] = None,
) -> str:
  """Creates and validates a ``0o700`` UID-owned per-host lock directory (GH-705).

  Rejects symlinks, non-directories, and foreign-UID directories to prevent
  shared ``/tmp`` pre-creation or symlink attacks.

  Args:
    lock_dir: Target host lock root directory path.
    expected_uid: Optional expected POSIX owner UID (defaults to ``os.getuid()``).

  Returns:
    Normalized absolute path to the validated ``0o700`` lock directory.

  Raises:
    ValueError: If ``lock_dir`` is empty.
    PermissionError: If ``lock_dir`` is a symlink, non-directory, or owned by
      a different UID.
  """
  raw = os.fspath(lock_dir)
  if not str(raw).strip():
    raise ValueError("Host lock directory path must not be empty.")
  target = safe_abspath(os.path.expanduser(raw))

  try:
    lstat_res = os.lstat(target)
  except FileNotFoundError:
    parent = os.path.dirname(target)
    if parent and not os.path.isdir(parent):
      os.makedirs(parent, exist_ok=True)
    try:
      os.mkdir(target, 0o700)
    except FileExistsError:
      pass
  else:
    if stat.S_ISLNK(lstat_res.st_mode):
      raise PermissionError(
          f"Host lock directory must not be a symlink: {target}"
      )
    if not stat.S_ISDIR(lstat_res.st_mode):
      raise PermissionError(
          f"Host lock directory path is not a directory: {target}"
      )

  if os.name != "nt":
    open_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(
        os, "O_NOFOLLOW", 0
    )
    try:
      fd = os.open(target, open_flags)
    except OSError as exc:
      if exc.errno == errno.ELOOP:
        raise PermissionError(
            f"Host lock directory must not be a symlink: {target}"
        ) from exc
      if exc.errno == errno.ENOTDIR:
        raise PermissionError(
            f"Host lock directory path is not a directory: {target}"
        ) from exc
      raise PermissionError(
          f"Cannot safely open host lock directory '{target}': {exc}"
      ) from exc

    try:
      st = os.fstat(fd)
      if not stat.S_ISDIR(st.st_mode):
        raise PermissionError(
            f"Host lock directory path is not a directory: {target}"
        )
      uid = os.getuid() if expected_uid is None else int(expected_uid)
      if st.st_uid != uid:
        raise PermissionError(
            f"Host lock directory '{target}' is owned by UID {st.st_uid}, "
            f"expected UID {uid}."
        )
      if (stat.S_IMODE(st.st_mode) & 0o077) != 0:
        fchmod = getattr(os, "fchmod", None)
        if callable(fchmod):
          fchmod(fd, 0o700)
        else:
          os.chmod(target, 0o700)
    finally:
      os.close(fd)

  return target


def is_host_test_lock_held(env: Optional[Mapping[str, str]] = None) -> bool:
  """Returns True when ``MAKEFLOW_TEST_LOCK_HELD`` marks a parent lock holder.

  Args:
    env: Optional environment mapping overriding ``os.environ``.

  Returns:
    True when the environment indicates the host ``make-test`` lock is already held.
  """
  source = os.environ if env is None else env
  raw = str(source.get(HOST_TEST_LOCK_HELD_ENV_VAR, "") or "").strip().lower()
  return raw in _TRUTHY_ENV_VALUES


def is_host_test_lock_disabled(env: Optional[Mapping[str, str]] = None) -> bool:
  """Returns True when ``MAKEFLOW_DISABLE_TEST_LOCK`` opts out of host locking.

  Args:
    env: Optional environment mapping overriding ``os.environ``.

  Returns:
    True when host test serialization is disabled by environment variable.
  """
  source = os.environ if env is None else env
  raw = (
      str(source.get(HOST_TEST_LOCK_DISABLE_ENV_VAR, "") or "").strip().lower()
  )
  return raw in _TRUTHY_ENV_VALUES


def extract_host_test_lock_settings(
    testing_cfg: Optional[Mapping[str, Any]],
) -> Tuple[bool, float]:
  """Extracts ``(serializeHostTests, testLockWaitSeconds)`` from a ``testing`` config dict.

  Args:
    testing_cfg: Optional ``testing`` configuration mapping from
      ``resolve_workflow_config()``.

  Returns:
    Tuple of ``(serialize_enabled, wait_seconds)`` falling back safely to
    ``(True, DEFAULT_TEST_LOCK_WAIT_SECONDS)`` when missing or invalid.
  """
  if not isinstance(testing_cfg, Mapping):
    return True, DEFAULT_TEST_LOCK_WAIT_SECONDS
  raw_serialize = testing_cfg.get("serializeHostTests")
  serialize_enabled = (
      raw_serialize if isinstance(raw_serialize, bool) else True
  )
  raw_wait = testing_cfg.get("testLockWaitSeconds")
  if (
      not isinstance(raw_wait, bool)
      and isinstance(raw_wait, (int, float))
      and math.isfinite(float(raw_wait))
      and float(raw_wait) >= 0
  ):
    wait_seconds = float(raw_wait)
  else:
    wait_seconds = DEFAULT_TEST_LOCK_WAIT_SECONDS
  return serialize_enabled, wait_seconds


def build_host_test_lock_child_env(
    host_lease: Optional[Any],
    serialize_enabled: bool,
    *,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[Dict[str, str]]:
  """Builds extra host-lock environment markers for a child regression process.

  Forwards ``MAKEFLOW_TEST_LOCK_HELD=1`` when this process acquired the host
  lock lease, or ``MAKEFLOW_DISABLE_TEST_LOCK=1`` when host serialization is
  disabled by config and no parent already holds the lock.

  Args:
    host_lease: Active ``SlotLease`` returned by ``acquire_host_test_lock()``,
      or ``None`` when bypassed.
    serialize_enabled: Whether ``testing.serializeHostTests`` is enabled.
    env: Optional environment mapping overriding ``os.environ``.

  Returns:
    Extra environment dictionary for the child subprocess, or ``None`` when no
    override is needed.
  """
  if host_lease is not None:
    return {HOST_TEST_LOCK_HELD_ENV_VAR: "1"}
  if not serialize_enabled and not is_host_test_lock_held(env):
    return {HOST_TEST_LOCK_DISABLE_ENV_VAR: "1"}
  return None


def format_host_lock_wait_status(
    pool_name: str,
    active_holders: List[Dict[str, Any]],
    elapsed_seconds: float,
    wait_seconds: float,
) -> str:
  """Formats a clear single-line stderr notice while waiting for a host lock.

  Args:
    pool_name: Logical lock pool name (for example ``"make-test"``).
    active_holders: Snapshot list of current slot holder metadata dicts.
    elapsed_seconds: Seconds spent waiting so far.
    wait_seconds: Total wait budget in seconds.

  Returns:
    Human-readable status line including holder PID and workspace details.
  """
  if active_holders:
    holder_parts = [
        (
            f"pid={holder.get('pid', '?')} "
            f"workspace={holder.get('workspace_path') or '?'}"
        )
        for holder in active_holders
    ]
    holders_desc = "; ".join(holder_parts)
  else:
    holders_desc = "holder initializing"
  return (
      f"[makeflow] Waiting for host '{pool_name}' lock "
      f"(held by {holders_desc}; waited {elapsed_seconds:.1f}s / "
      f"{wait_seconds:.1f}s)..."
  )


def is_pid_alive(pid: int) -> bool:
  """Checks whether a process ID exists using POSIX signal 0.

  Args:
    pid: Operating system process ID.

  Returns:
    True when the process exists or permission is denied (``EPERM``); False
    when ``pid`` is invalid, boolean, non-positive, or missing (``ESRCH``).
  """
  if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
    return False
  try:
    os.kill(pid, 0)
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


class ConcurrencyGateTimeoutError(TimeoutError):
  """Raised when waiting for a host concurrency pool slot exceeds its budget."""

  def __init__(
      self,
      pool_name: str,
      max_slots: int,
      wait_seconds: float,
      active_holders: List[Dict[str, Any]],
  ) -> None:
    """Initializes a descriptive timeout error with active holder diagnostics.

    Args:
      pool_name: Logical pool name (for example ``"semgrep"``).
      max_slots: Configured slot capacity of the pool.
      wait_seconds: Maximum wait budget in seconds that elapsed.
      active_holders: Metadata snapshots for slots currently held.
    """
    self.pool_name: str = pool_name
    self.max_slots: int = max_slots
    self.wait_seconds: float = wait_seconds
    self.active_holders: List[Dict[str, Any]] = list(active_holders)
    if self.active_holders:
      holder_parts = [
          (
              f"{holder.get('slot', 'slot-?')}: pid={holder.get('pid', '?')} "
              f"workspace={holder.get('workspace_path', '?')}"
          )
          for holder in self.active_holders
      ]
      holders_summary = "; ".join(holder_parts)
    else:
      holders_summary = "none reported"
    message = (
        f"Timed out after {wait_seconds:.2f}s waiting for concurrency pool "
        f"'{pool_name}' ({max_slots} slot(s)). Active holders: {holders_summary}."
    )
    super().__init__(message)


class ConcurrencyGateCancelledError(RuntimeError):
  """Raised when a caller cancels slot acquisition via ``cancel_event``."""


def _read_owner_json(slot_dir: str) -> Dict[str, Any]:
  """Reads ``owner.json`` inside a slot directory, returning empty dict on failure."""
  owner_path = os.path.join(slot_dir, "owner.json")
  try:
    with open(owner_path, "r", encoding="utf-8") as fh:
      data = json.load(fh)
    if isinstance(data, dict):
      return data
  except (OSError, ValueError, json.JSONDecodeError):
    pass
  return {}


def _remove_private_dir(private_dir: str) -> None:
  """Unlinks files inside a privately renamed directory and removes it."""
  try:
    for entry in os.listdir(private_dir):
      try:
        os.unlink(os.path.join(private_dir, entry))
      except OSError:
        pass
    os.rmdir(private_dir)
  except (FileNotFoundError, OSError):
    pass


def _ensure_signal_trap_registered(
    signal_trap: Optional[SignalTrap] = None,
) -> None:
  """Registers ``release_all_active_leases`` once on the active ``SignalTrap``."""
  target_trap = signal_trap
  if target_trap is None:
    if threading.current_thread() is not threading.main_thread():
      return
    target_trap = SignalTrap.get_instance()

  with _ACTIVE_LEASES_LOCK:
    if target_trap in _REGISTERED_TRAPS:
      return
    _REGISTERED_TRAPS.add(target_trap)
    target_trap.register_cleanup(release_all_active_leases)


class SlotLease:
  """Active lease for one acquired atomic directory slot inside a pool."""

  def __init__(
      self,
      *,
      pool_name: str,
      slot_index: int,
      slot_path: str,
      lease_id: str,
      owner_metadata: Dict[str, Any],
  ) -> None:
    """Initializes an active slot lease.

    Args:
      pool_name: Pool identifier owning the slot.
      slot_index: Zero-based slot index.
      slot_path: Absolute path to ``slot-<i>.lock``.
      lease_id: Unique nonce verifying slot ownership prior to removal.
      owner_metadata: Snapshot of ``owner.json`` fields written for this lease.
    """
    self.pool_name: str = pool_name
    self.slot_index: int = slot_index
    self.slot_path: str = slot_path
    self.lease_id: str = lease_id
    self.owner_metadata: Dict[str, Any] = dict(owner_metadata)
    self._lock = threading.RLock()
    self._released: bool = False

  @property
  def released(self) -> bool:
    """Returns whether this lease has already been released.

    Returns:
      True after ``release()`` completes, otherwise False.
    """
    with self._lock:
      return self._released

  def release(self) -> bool:
    """Releases the slot atomically if still owned by this lease.

    Verifies that ``owner.json`` still carries this lease's ``lease_id`` and
    ``pid`` before renaming the directory to a private path, unlinking its
    contents, and calling ``os.rmdir()``. Safe and idempotent across threads
    and signal handlers.

    Returns:
      True when this call removed the owned slot directory; False if already
      released, absent, or owned by a different lease.
    """
    with self._lock:
      if self._released:
        return False
      self._released = True

    with _ACTIVE_LEASES_LOCK:
      _ACTIVE_LEASES.discard(self)

    owner = _read_owner_json(self.slot_path)
    if (
        owner.get("lease_id") != self.lease_id
        or owner.get("pid") != self.owner_metadata.get("pid")
    ):
      return False

    parent_dir = os.path.dirname(self.slot_path)
    slot_name = os.path.basename(self.slot_path)
    private_dir = os.path.join(
        parent_dir,
        f".release-{slot_name}-{os.getpid()}-{self.lease_id[:8]}.tmp",
    )
    try:
      os.rename(self.slot_path, private_dir)
    except (FileNotFoundError, OSError):
      return False

    _remove_private_dir(private_dir)
    return True

  def __enter__(self) -> "SlotLease":
    """Enters context manager returning this active lease.

    Returns:
      This ``SlotLease`` instance.
    """
    return self

  def __exit__(
      self,
      exc_type: Optional[type],
      exc_val: Optional[BaseException],
      exc_tb: Optional[Any],
  ) -> None:
    """Releases the held slot unconditionally on context exit.

    Args:
      exc_type: Exception type if raised inside the block.
      exc_val: Exception instance if raised inside the block.
      exc_tb: Traceback object if raised inside the block.
    """
    self.release()


def release_all_active_leases() -> int:
  """Releases every active ``SlotLease`` held by the current process.

  Snapshots active leases under ``threading.RLock`` and releases them outside
  the lock so POSIX signal handlers never self-deadlock (``SCAR-SYS-0009``).

  Returns:
    Count of slot directories actually removed by this call.
  """
  with _ACTIVE_LEASES_LOCK:
    leases = list(_ACTIVE_LEASES)
    _ACTIVE_LEASES.clear()
    _REGISTERED_TRAPS.clear()

  removed = 0
  for lease in leases:
    try:
      if lease.release():
        removed += 1
    except Exception as exc:  # pylint: disable=broad-except
      logger.debug("Error releasing active slot lease %s: %s", lease.slot_path, exc)
  return removed


atexit.register(release_all_active_leases)


def _validate_positive_finite(value: float, name: str, *, allow_zero: bool = False) -> float:
  """Validates a finite numeric bound while rejecting booleans (SCAR-ARCH-0024)."""
  if isinstance(value, bool) or not isinstance(value, (int, float)):
    raise ValueError(f"{name} must be a finite number, got {value!r}")
  numeric = float(value)
  if not math.isfinite(numeric):
    raise ValueError(f"{name} must be finite, got {value!r}")
  if allow_zero:
    if numeric < 0.0:
      raise ValueError(f"{name} must be >= 0, got {value!r}")
  else:
    if numeric <= 0.0:
      raise ValueError(f"{name} must be > 0, got {value!r}")
  return numeric


class AtomicSlotPool:
  """Host-wide N-slot atomic ``os.mkdir`` resource pool (SCAR-SYS-0008)."""

  def __init__(
      self,
      pool_name: str,
      max_slots: int,
      *,
      lock_dir: Optional[Union[str, os.PathLike]] = None,
      workspace_path: Optional[str] = None,
      wait_seconds: float = DEFAULT_LOCK_WAIT_SECONDS,
      creation_grace_seconds: float = DEFAULT_CREATION_GRACE_SECONDS,
      poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
      register_signal_trap: bool = True,
      signal_trap: Optional[SignalTrap] = None,
      pid_alive_fn: Optional[Callable[[int], bool]] = None,
      monotonic_fn: Optional[Callable[[], float]] = None,
      wall_time_fn: Optional[Callable[[], float]] = None,
      sleep_fn: Optional[Callable[[float], None]] = None,
      rng: Optional[random.Random] = None,
      env: Optional[Mapping[str, str]] = None,
      home_dir: Optional[str] = None,
  ) -> None:
    """Initializes an atomic directory slot pool with validated bounds.

    Args:
      pool_name: Safe pool identifier (letters, digits, ``.``, ``_``, ``-``).
      max_slots: Positive integer capacity for concurrent slot holders.
      lock_dir: Optional root lock directory override (defaults to
        ``WORKFLOW_LOCK_DIR`` or ``~/.workflow/locks``).
      workspace_path: Workspace directory recorded in ``owner.json``.
      wait_seconds: Default maximum acquisition wait time in seconds.
      creation_grace_seconds: Grace window protecting newly created slot
        directories before ``owner.json`` appears.
      poll_interval_seconds: Base polling sleep interval during contention.
      register_signal_trap: When True, registers cleanup on ``SignalTrap``.
      signal_trap: Optional explicit ``SignalTrap`` instance to register with.
      pid_alive_fn: Optional injectable PID liveness predicate for tests.
      monotonic_fn: Optional injectable monotonic clock for tests.
      wall_time_fn: Optional injectable wall clock for grace-window checks.
      sleep_fn: Optional injectable sleep callable for tests.
      rng: Optional ``random.Random`` instance for deterministic slot shuffling.
      env: Optional environment mapping for lock directory discovery.
      home_dir: Optional home directory override for lock directory discovery.

    Raises:
      ValueError: If ``pool_name``, ``max_slots``, or timeout arguments violate
        safety or numeric bounds.
    """
    if not isinstance(pool_name, str) or not _POOL_NAME_RE.fullmatch(pool_name):
      raise ValueError(
          f"Invalid pool_name {pool_name!r}: expected alphanumeric slug without path separators."
      )
    if isinstance(max_slots, bool) or not isinstance(max_slots, int) or max_slots < 1:
      raise ValueError(
          f"max_slots must be a positive integer, got {max_slots!r}"
      )

    self.pool_name: str = pool_name
    self.max_slots: int = max_slots
    self.lock_dir: str = resolve_default_lock_dir(
        lock_dir, env=env, home_dir=home_dir
    )
    self.pool_dir: str = os.path.join(self.lock_dir, "pools", self.pool_name)
    self.workspace_path: str = safe_abspath(workspace_path or safe_getcwd())
    self.wait_seconds: float = _validate_positive_finite(
        wait_seconds, "wait_seconds", allow_zero=True
    )
    self.creation_grace_seconds: float = _validate_positive_finite(
        creation_grace_seconds, "creation_grace_seconds", allow_zero=True
    )
    self.poll_interval_seconds: float = _validate_positive_finite(
        poll_interval_seconds, "poll_interval_seconds", allow_zero=False
    )
    self._register_signal_trap: bool = bool(register_signal_trap)
    self._signal_trap: Optional[SignalTrap] = signal_trap
    self._pid_alive_fn: Callable[[int], bool] = (
        pid_alive_fn if pid_alive_fn is not None else is_pid_alive
    )
    self._monotonic_fn: Callable[[], float] = (
        monotonic_fn if monotonic_fn is not None else time.monotonic
    )
    self._wall_time_fn: Callable[[], float] = (
        wall_time_fn if wall_time_fn is not None else time.time
    )
    self._sleep_fn: Callable[[float], None] = (
        sleep_fn if sleep_fn is not None else time.sleep
    )
    self._rng: random.Random = rng if rng is not None else random.Random()

  def slot_path(self, index: int) -> str:
    """Returns the absolute directory path for slot ``index``.

    Args:
      index: Zero-based slot index.

    Returns:
      Absolute path ``<lock_dir>/pools/<pool_name>/slot-<index>.lock``.
    """
    return os.path.join(self.pool_dir, f"slot-{index}.lock")

  def active_holders(self) -> List[Dict[str, Any]]:
    """Inspects currently existing slot directories and returns holder metadata.

    Returns:
      List of dictionaries describing active slot holders across ``0..max_slots-1``.
    """
    holders: List[Dict[str, Any]] = []
    for idx in range(self.max_slots):
      sp = self.slot_path(idx)
      if not os.path.isdir(sp):
        continue
      owner = _read_owner_json(sp)
      holders.append(
          {
              "slot": f"slot-{idx}.lock",
              "pid": owner.get("pid"),
              "workspace_path": owner.get("workspace_path", ""),
              "created_at_utc": owner.get("created_at_utc", ""),
              "pool": owner.get("pool", self.pool_name),
          }
      )
    return holders

  def _write_owner_metadata(
      self, slot_dir: str, owner_data: Dict[str, Any], lease_id: str
  ) -> None:
    """Atomically writes ``owner.json`` inside ``slot_dir`` via temp file and ``os.replace``."""
    tmp_path = os.path.join(slot_dir, f".owner-{os.getpid()}-{lease_id[:8]}.tmp")
    owner_path = os.path.join(slot_dir, "owner.json")
    try:
      with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(owner_data, fh, indent=2)
      os.replace(tmp_path, owner_path)
    except BaseException:
      try:
        os.unlink(tmp_path)
      except OSError:
        pass
      raise

  def _is_slot_stale_snapshot(
      self, slot_dir: str
  ) -> Tuple[bool, Optional[int]]:
    """Checks whether ``slot_dir`` is stale, returning ``(is_stale, inode)``."""
    try:
      st = os.stat(slot_dir)
    except (FileNotFoundError, OSError):
      return False, None

    owner = _read_owner_json(slot_dir)
    if owner:
      raw_pid = owner.get("pid")
      if (
          not isinstance(raw_pid, bool)
          and isinstance(raw_pid, int)
          and self._pid_alive_fn(raw_pid)
      ):
        return False, st.st_ino
      return True, st.st_ino

    age = self._wall_time_fn() - st.st_mtime
    if age < self.creation_grace_seconds:
      return False, st.st_ino
    return True, st.st_ino

  def _acquire_reclaim_guard(
      self, slot_index: int
  ) -> Optional[Tuple[str, str]]:
    """Acquires an atomic per-slot reclaim guard serializing concurrent reclaimers."""
    guard_dir = os.path.join(
        self.pool_dir, f".reclaim-guard-slot-{slot_index}.lock"
    )
    guard_grace = max(self.creation_grace_seconds, 2.0)

    for _ in range(2):
      try:
        os.mkdir(guard_dir)
      except FileExistsError:
        try:
          st = os.stat(guard_dir)
        except (FileNotFoundError, OSError):
          continue
        owner = _read_owner_json(guard_dir)
        raw_pid = owner.get("pid")
        is_live = (
            not isinstance(raw_pid, bool)
            and isinstance(raw_pid, int)
            and self._pid_alive_fn(raw_pid)
        )
        if is_live:
          return None
        if not owner and (self._wall_time_fn() - st.st_mtime) < guard_grace:
          return None
        stale_guard = os.path.join(
            self.pool_dir,
            f".reclaim-guard-stale-{slot_index}-{os.getpid()}-{uuid.uuid4().hex[:8]}.tmp",
        )
        try:
          os.rename(guard_dir, stale_guard)
        except (FileNotFoundError, OSError):
          return None
        _remove_private_dir(stale_guard)
        continue

      guard_id = uuid.uuid4().hex
      try:
        self._write_owner_metadata(
            guard_dir,
            {
                "pid": os.getpid(),
                "lease_id": guard_id,
                "pool": self.pool_name,
            },
            guard_id,
        )
      except (FileNotFoundError, OSError):
        return None
      return guard_dir, guard_id

    return None

  def _release_reclaim_guard(self, guard_dir: str, guard_id: str) -> None:
    """Releases a per-slot reclaim guard owned by ``guard_id`` via rename-before-remove."""
    owner = _read_owner_json(guard_dir)
    if owner.get("lease_id") != guard_id:
      return
    private_guard = os.path.join(
        self.pool_dir,
        f".reclaim-guard-rel-{os.getpid()}-{guard_id[:8]}.tmp",
    )
    try:
      os.rename(guard_dir, private_guard)
    except (FileNotFoundError, OSError):
      return
    _remove_private_dir(private_guard)

  def _try_reclaim_stale_slot(self, slot_dir: str, slot_index: int) -> bool:
    """Reclaims a stale slot safely under a per-slot atomic reclaim guard."""
    is_stale, _ = self._is_slot_stale_snapshot(slot_dir)
    if not is_stale:
      return False

    guard = self._acquire_reclaim_guard(slot_index)
    if guard is None:
      return False
    guard_dir, guard_id = guard

    try:
      # Re-verify staleness while holding the exclusive per-slot reclaim guard.
      still_stale, stale_inode = self._is_slot_stale_snapshot(slot_dir)
      if not still_stale or stale_inode is None:
        return False

      reclaim_dir = os.path.join(
          self.pool_dir,
          f".reclaim-slot-{slot_index}-{os.getpid()}-{uuid.uuid4().hex[:8]}.tmp",
      )
      try:
        os.rename(slot_dir, reclaim_dir)
      except (FileNotFoundError, OSError):
        return False

      # Post-rename verification guards live owners and uninitialized slots within grace window.
      reclaimed_stale, post_inode = self._is_slot_stale_snapshot(reclaim_dir)
      if not reclaimed_stale or post_inode != stale_inode:
        if not os.path.exists(slot_dir):
          try:
            os.rename(reclaim_dir, slot_dir)
          except OSError as exc:
            logger.warning(
                "Could not restore non-stale slot directory %s: %s",
                slot_dir,
                exc,
            )
        return False

      _remove_private_dir(reclaim_dir)
      return True
    finally:
      self._release_reclaim_guard(guard_dir, guard_id)

  def _cleanup_uninitialized_slot_if_same_inode(
      self, slot_dir: str, created_inode: int, lease_id: str
  ) -> None:
    """Cleans up ``slot_dir`` only when its inode still matches our empty creation."""
    try:
      st = os.stat(slot_dir)
    except (FileNotFoundError, OSError):
      return
    if st.st_ino != created_inode:
      return
    owner = _read_owner_json(slot_dir)
    if owner and owner.get("lease_id") != lease_id:
      return
    private_dir = os.path.join(
        self.pool_dir,
        f".abort-{os.path.basename(slot_dir)}-{os.getpid()}-{lease_id[:8]}.tmp",
    )
    try:
      os.rename(slot_dir, private_dir)
    except (FileNotFoundError, OSError):
      return
    _remove_private_dir(private_dir)

  def _try_acquire_slot(self, slot_index: int, owner_pid: int) -> Optional[SlotLease]:
    """Attempts atomic ``os.mkdir`` on one slot index, returning a ``SlotLease`` on success."""
    sp = self.slot_path(slot_index)
    try:
      os.mkdir(sp)
    except FileExistsError:
      return None

    try:
      created_inode = os.stat(sp).st_ino
    except (FileNotFoundError, OSError):
      return None

    lease_id = uuid.uuid4().hex
    owner_data = {
        "pid": owner_pid,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "workspace_path": self.workspace_path,
        "pool": self.pool_name,
        "lease_id": lease_id,
    }
    try:
      self._write_owner_metadata(sp, owner_data, lease_id)
    except (FileNotFoundError, OSError):
      self._cleanup_uninitialized_slot_if_same_inode(sp, created_inode, lease_id)
      return None
    except BaseException:
      self._cleanup_uninitialized_slot_if_same_inode(sp, created_inode, lease_id)
      raise

    lease = SlotLease(
        pool_name=self.pool_name,
        slot_index=slot_index,
        slot_path=sp,
        lease_id=lease_id,
        owner_metadata=owner_data,
    )
    with _ACTIVE_LEASES_LOCK:
      _ACTIVE_LEASES.add(lease)
    if self._register_signal_trap:
      _ensure_signal_trap_registered(self._signal_trap)
    return lease

  def acquire(
      self,
      *,
      wait_seconds: Optional[float] = None,
      cancel_event: Optional[threading.Event] = None,
      pid: Optional[int] = None,
      on_wait: Optional[
          Callable[[List[Dict[str, Any]], float, float], None]
      ] = None,
      wait_notify_interval_seconds: float = DEFAULT_WAIT_NOTIFY_INTERVAL_SECONDS,
  ) -> SlotLease:
    """Acquires one slot from this pool, blocking with jittered polling until available.

    Probes slots in randomized order on every pass, reclaims stale slots via
    atomic rename-before-remove, invokes ``on_wait`` periodically during
    contention, and raises ``ConcurrencyGateTimeoutError`` with active holder
    diagnostics when ``wait_seconds`` expires.

    Args:
      wait_seconds: Optional per-call timeout override in seconds.
      cancel_event: Optional ``threading.Event`` aborting waits immediately.
      pid: Optional owning process ID override (defaults to ``os.getpid()``).
      on_wait: Optional callback invoked during contention with
        ``(active_holders, elapsed_seconds, wait_seconds)``.
      wait_notify_interval_seconds: Minimum seconds between repeated ``on_wait``
        notifications when active holder metadata has not changed.

    Returns:
      Active ``SlotLease`` context manager.

    Raises:
      ConcurrencyGateCancelledError: If ``cancel_event`` is set while waiting.
      ConcurrencyGateTimeoutError: If no slot becomes free before timeout.
    """
    effective_wait = (
        self.wait_seconds
        if wait_seconds is None
        else _validate_positive_finite(wait_seconds, "wait_seconds", allow_zero=True)
    )
    notify_interval = _validate_positive_finite(
        wait_notify_interval_seconds,
        "wait_notify_interval_seconds",
        allow_zero=False,
    )
    owner_pid = os.getpid() if pid is None else int(pid)
    os.makedirs(self.pool_dir, exist_ok=True)

    start = self._monotonic_fn()
    deadline = start + effective_wait
    indices = list(range(self.max_slots))
    last_notify_at: Optional[float] = None
    last_holder_sig: Optional[Tuple[Tuple[Any, Any], ...]] = None

    while True:
      if cancel_event is not None and cancel_event.is_set():
        raise ConcurrencyGateCancelledError(
            f"Cancelled while waiting for concurrency pool '{self.pool_name}'."
        )

      probe_order = list(indices)
      self._rng.shuffle(probe_order)
      for idx in probe_order:
        lease = self._try_acquire_slot(idx, owner_pid)
        if lease is not None:
          return lease

        sp = self.slot_path(idx)
        if self._try_reclaim_stale_slot(sp, idx):
          lease = self._try_acquire_slot(idx, owner_pid)
          if lease is not None:
            return lease

      now = self._monotonic_fn()
      if now >= deadline:
        raise ConcurrencyGateTimeoutError(
            pool_name=self.pool_name,
            max_slots=self.max_slots,
            wait_seconds=effective_wait,
            active_holders=self.active_holders(),
        )

      if on_wait is not None:
        holders = self.active_holders()
        holder_sig = tuple(
            (holder.get("pid"), holder.get("workspace_path"))
            for holder in holders
        )
        if (
            last_notify_at is None
            or holder_sig != last_holder_sig
            or (now - last_notify_at) >= notify_interval
        ):
          on_wait(holders, max(0.0, now - start), effective_wait)
          last_notify_at = now
          last_holder_sig = holder_sig

      jitter = 0.5 + self._rng.random()
      sleep_dur = min(self.poll_interval_seconds * jitter, max(0.0, deadline - now))
      if cancel_event is not None:
        if cancel_event.wait(timeout=sleep_dur):
          raise ConcurrencyGateCancelledError(
              f"Cancelled while waiting for concurrency pool '{self.pool_name}'."
          )
      elif sleep_dur > 0.0:
        self._sleep_fn(sleep_dur)

  def slot(
      self,
      *,
      wait_seconds: Optional[float] = None,
      cancel_event: Optional[threading.Event] = None,
      pid: Optional[int] = None,
      on_wait: Optional[
          Callable[[List[Dict[str, Any]], float, float], None]
      ] = None,
      wait_notify_interval_seconds: float = DEFAULT_WAIT_NOTIFY_INTERVAL_SECONDS,
  ) -> SlotLease:
    """Acquires and returns a ``SlotLease`` context manager (alias for ``acquire``).

    Args:
      wait_seconds: Optional per-call timeout override in seconds.
      cancel_event: Optional ``threading.Event`` aborting waits immediately.
      pid: Optional owning process ID override.
      on_wait: Optional callback invoked during contention.
      wait_notify_interval_seconds: Minimum interval between wait notices.

    Returns:
      Active ``SlotLease`` context manager.
    """
    return self.acquire(
        wait_seconds=wait_seconds,
        cancel_event=cancel_event,
        pid=pid,
        on_wait=on_wait,
        wait_notify_interval_seconds=wait_notify_interval_seconds,
    )


@contextlib.contextmanager
def acquire_host_test_lock(
    *,
    workspace_path: Optional[str] = None,
    pool_name: str = HOST_TEST_LOCK_POOL_NAME,
    wait_seconds: float = DEFAULT_TEST_LOCK_WAIT_SECONDS,
    lock_dir: Optional[Union[str, os.PathLike]] = None,
    env: Optional[Mapping[str, str]] = None,
    stderr: Optional[TextIO] = None,
    serialize_enabled: bool = True,
    register_signal_trap: bool = True,
    signal_trap: Optional[SignalTrap] = None,
    pid_alive_fn: Optional[Callable[[int], bool]] = None,
    monotonic_fn: Optional[Callable[[], float]] = None,
    wall_time_fn: Optional[Callable[[], float]] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
    poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
    wait_notify_interval_seconds: float = DEFAULT_WAIT_NOTIFY_INTERVAL_SECONDS,
    expected_uid: Optional[int] = None,
) -> Iterator[Optional[SlotLease]]:
  """Acquires the 1-slot per-host ``make-test`` atomic directory lock (GH-705).

  Yields ``None`` without acquiring when ``serialize_enabled`` is False or when
  ``MAKEFLOW_TEST_LOCK_HELD`` or ``MAKEFLOW_DISABLE_TEST_LOCK`` is truthy.
  Otherwise validates the ``0o700`` UID-owned per-host lock root, acquires a
  1-slot ``AtomicSlotPool`` lease while logging active holder details to
  ``stderr`` on contention, and releases the lease unconditionally in
  ``finally``.

  Args:
    workspace_path: Workspace directory recorded in ``owner.json``.
    pool_name: Logical host lock pool name (default ``"make-test"``).
    wait_seconds: Maximum queue wait budget in seconds.
    lock_dir: Optional explicit host lock root override.
    env: Optional environment mapping overriding ``os.environ``.
    stderr: Optional text stream for wait status lines (defaults to ``sys.stderr``).
    serialize_enabled: Whether host serialization is enabled by config.
    register_signal_trap: Whether to register lease release on ``SignalTrap``.
    signal_trap: Optional explicit ``SignalTrap`` instance.
    pid_alive_fn: Optional injectable PID liveness predicate for tests.
    monotonic_fn: Optional injectable monotonic clock for tests.
    wall_time_fn: Optional injectable wall clock for tests.
    sleep_fn: Optional injectable sleep callable for tests.
    poll_interval_seconds: Base contention polling interval in seconds.
    wait_notify_interval_seconds: Minimum interval between repeated wait logs.
    expected_uid: Optional expected UID for directory ownership verification.

  Yields:
    Active ``SlotLease`` when acquired, or ``None`` when bypassed.

  Raises:
    PermissionError: If the host lock directory fails symlink or UID checks.
    ConcurrencyGateTimeoutError: If the wait budget expires before acquisition.
  """
  if (
      not serialize_enabled
      or is_host_test_lock_held(env)
      or is_host_test_lock_disabled(env)
  ):
    yield None
    return

  resolved_root = resolve_host_lock_dir(lock_dir, env=env, uid=expected_uid)
  secured_root = ensure_secure_host_lock_dir(
      resolved_root, expected_uid=expected_uid
  )
  err_stream = sys.stderr if stderr is None else stderr

  def _emit_wait(
      holders: List[Dict[str, Any]], elapsed: float, budget: float
  ) -> None:
    msg = format_host_lock_wait_status(pool_name, holders, elapsed, budget)
    try:
      err_stream.write(msg + "\n")
      err_stream.flush()
    except OSError:
      pass

  pool = AtomicSlotPool(
      pool_name,
      max_slots=1,
      lock_dir=secured_root,
      workspace_path=workspace_path,
      wait_seconds=wait_seconds,
      poll_interval_seconds=poll_interval_seconds,
      register_signal_trap=register_signal_trap,
      signal_trap=signal_trap,
      pid_alive_fn=pid_alive_fn,
      monotonic_fn=monotonic_fn,
      wall_time_fn=wall_time_fn,
      sleep_fn=sleep_fn,
  )
  lease = pool.acquire(
      wait_seconds=wait_seconds,
      on_wait=_emit_wait,
      wait_notify_interval_seconds=wait_notify_interval_seconds,
  )
  try:
    yield lease
  finally:
    lease.release()

#!/usr/bin/env python3
"""Hermetic unit and boundary tests for host-wide atomic directory resource pools (GH-633)."""

import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.concurrency_gate import (  # noqa: E402
    AtomicSlotPool,
    ConcurrencyGateCancelledError,
    ConcurrencyGateTimeoutError,
    SlotLease,
    detect_available_cpus,
    is_pid_alive,
    release_all_active_leases,
    resolve_default_lock_dir,
)
from lib.signal_trap import SignalTrap  # noqa: E402


class TestCpuAffinityAndLockDirDetection(unittest.TestCase):
  """Tests Linux CPU affinity detection, fallbacks, and lock directory resolution (GH-633)."""

  def test_detect_available_cpus_prefers_sched_getaffinity_and_falls_back(
      self,
  ) -> None:
    """detect_available_cpus uses sched_getaffinity when available and falls back to cpu_count or 1."""
    with mock.patch("lib.concurrency_gate.os.sched_getaffinity", return_value={0, 1, 2, 3}, create=True):
      self.assertEqual(detect_available_cpus(), 4)

    with mock.patch(
        "lib.concurrency_gate.os.sched_getaffinity",
        side_effect=OSError("unsupported"),
        create=True,
    ):
      with mock.patch("lib.concurrency_gate.os.cpu_count", return_value=6):
        self.assertEqual(detect_available_cpus(), 6)
      with mock.patch("lib.concurrency_gate.os.cpu_count", return_value=None):
        self.assertEqual(detect_available_cpus(), 1)
      with mock.patch("lib.concurrency_gate.os.cpu_count", return_value=0):
        self.assertEqual(detect_available_cpus(), 1)

  def test_resolve_default_lock_dir_honors_explicit_arg_env_and_home_dir(
      self,
  ) -> None:
    """resolve_default_lock_dir follows explicit arg > WORKFLOW_LOCK_DIR > home/.workflow/locks."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      explicit = os.path.join(tmp_dir, "explicit")
      env_dir = os.path.join(tmp_dir, "env_locks")
      home_dir = os.path.join(tmp_dir, "fake_home")

      self.assertEqual(
          resolve_default_lock_dir(explicit, env={"WORKFLOW_LOCK_DIR": env_dir}, home_dir=home_dir),
          os.path.abspath(explicit),
      )
      self.assertEqual(
          resolve_default_lock_dir(None, env={"WORKFLOW_LOCK_DIR": env_dir}, home_dir=home_dir),
          os.path.abspath(env_dir),
      )
      self.assertEqual(
          resolve_default_lock_dir(None, env={}, home_dir=home_dir),
          os.path.abspath(os.path.join(home_dir, ".workflow", "locks")),
      )


class TestAtomicSlotPoolAcquisitionAndContention(unittest.TestCase):
  """Tests atomic os.mkdir slot acquisition, metadata, queueing, cancellation, and diagnostics (GH-633)."""

  def test_pool_validates_name_and_numeric_bounds(self) -> None:
    """AtomicSlotPool rejects unsafe pool names, booleans, non-positive slots, and invalid floats."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      for bad_name in ("", "../escape", "a/b", "a\\b", ".hidden"):
        with self.subTest(bad_name=bad_name):
          with self.assertRaises(ValueError):
            AtomicSlotPool(bad_name, 1, lock_dir=tmp_dir, register_signal_trap=False)

      for bad_slots in (0, -2, True, False, "2"):
        with self.subTest(bad_slots=bad_slots):
          with self.assertRaises(ValueError):
            AtomicSlotPool("semgrep", bad_slots, lock_dir=tmp_dir, register_signal_trap=False)  # type: ignore[arg-type]

      for bad_kw in (
          {"wait_seconds": -1.0},
          {"wait_seconds": float("nan")},
          {"wait_seconds": float("inf")},
          {"wait_seconds": True},
          {"creation_grace_seconds": -0.1},
          {"poll_interval_seconds": 0.0},
      ):
        with self.subTest(bad_kw=bad_kw):
          with self.assertRaises(ValueError):
            AtomicSlotPool("semgrep", 1, lock_dir=tmp_dir, register_signal_trap=False, **bad_kw)  # type: ignore[arg-type]

  def test_acquire_writes_atomic_owner_json_under_pools_and_releases_cleanly(
      self,
  ) -> None:
    """Acquiring a slot creates pools/<pool>/slot-<i>.lock/owner.json and removes it on exit."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      pool = AtomicSlotPool(
          "semgrep",
          max_slots=2,
          lock_dir=tmp_dir,
          workspace_path="/tmp/ws-alpha",
          register_signal_trap=False,
      )
      with pool.acquire() as lease:
        self.assertIsInstance(lease, SlotLease)
        self.assertFalse(lease.released)
        self.assertEqual(
            os.path.dirname(lease.slot_path),
            os.path.join(tmp_dir, "pools", "semgrep"),
        )
        self.assertRegex(os.path.basename(lease.slot_path), r"^slot-[01]\.lock$")
        owner_file = os.path.join(lease.slot_path, "owner.json")
        self.assertTrue(os.path.isfile(owner_file))
        with open(owner_file, "r", encoding="utf-8") as fh:
          owner = json.load(fh)
        self.assertEqual(owner["pid"], os.getpid())
        self.assertEqual(owner["workspace_path"], os.path.abspath("/tmp/ws-alpha"))
        self.assertEqual(owner["pool"], "semgrep")
        self.assertTrue(owner["created_at_utc"])
        self.assertTrue(owner["lease_id"])
        # Release must leave zero temp files behind inside the slot.
        self.assertEqual(os.listdir(lease.slot_path), ["owner.json"])

      self.assertTrue(lease.released)
      self.assertFalse(os.path.exists(lease.slot_path))
      # Second release is idempotent.
      self.assertFalse(lease.release())

  def test_contention_queueing_enforces_max_slots_across_threads(self) -> None:
    """At most N concurrent threads hold slots simultaneously while queued waiters proceed on release."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      pool = AtomicSlotPool(
          "test-workers",
          max_slots=2,
          lock_dir=tmp_dir,
          wait_seconds=5.0,
          poll_interval_seconds=0.01,
          register_signal_trap=False,
      )
      active_count = 0
      peak_active = 0
      completed = 0
      counter_lock = threading.Lock()
      errors = []

      def _worker() -> None:
        nonlocal active_count, peak_active, completed
        try:
          with pool.acquire():
            with counter_lock:
              active_count += 1
              peak_active = max(peak_active, active_count)
            time.sleep(0.04)
            with counter_lock:
              active_count -= 1
              completed += 1
        except BaseException as exc:  # pylint: disable=broad-except
          errors.append(exc)

      threads = [threading.Thread(target=_worker) for _ in range(6)]
      for thread in threads:
        thread.start()
      for thread in threads:
        thread.join(timeout=5.0)

      self.assertEqual(errors, [])
      self.assertEqual(completed, 6)
      self.assertLessEqual(peak_active, 2)
      self.assertEqual(peak_active, 2)
      self.assertEqual(pool.active_holders(), [])

  def test_timeout_error_lists_active_holder_pids_and_workspaces(self) -> None:
    """Timed-out acquirer raises ConcurrencyGateTimeoutError detailing active holders."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      pool_a = AtomicSlotPool(
          "semgrep",
          max_slots=1,
          lock_dir=tmp_dir,
          workspace_path="/workspace/one",
          register_signal_trap=False,
      )
      pool_b = AtomicSlotPool(
          "semgrep",
          max_slots=1,
          lock_dir=tmp_dir,
          workspace_path="/workspace/two",
          wait_seconds=0.05,
          poll_interval_seconds=0.01,
          register_signal_trap=False,
      )
      with pool_a.acquire():
        with self.assertRaises(ConcurrencyGateTimeoutError) as ctx:
          pool_b.acquire()
      msg = str(ctx.exception)
      self.assertIn("semgrep", msg)
      self.assertIn(str(os.getpid()), msg)
      self.assertIn(os.path.abspath("/workspace/one"), msg)
      self.assertEqual(len(ctx.exception.active_holders), 1)

  def test_cancel_event_aborts_blocked_acquire_immediately(self) -> None:
    """Setting cancel_event wakes a waiting acquirer immediately with ConcurrencyGateCancelledError."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      pool = AtomicSlotPool(
          "test-workers",
          max_slots=1,
          lock_dir=tmp_dir,
          wait_seconds=30.0,
          poll_interval_seconds=0.2,
          register_signal_trap=False,
      )
      cancel_event = threading.Event()
      with pool.acquire():
        timer = threading.Timer(0.05, cancel_event.set)
        timer.start()
        started = time.monotonic()
        try:
          with self.assertRaises(ConcurrencyGateCancelledError):
            pool.acquire(cancel_event=cancel_event)
        finally:
          timer.cancel()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.0)


class TestStaleSlotReclamationAndSignalCleanup(unittest.TestCase):
  """Tests stale-PID recovery, creation grace window, rename-before-remove safety, and SignalTrap cleanup (GH-633)."""

  def test_reclaims_dead_pid_slot_via_atomic_rename_before_remove(self) -> None:
    """Stale dead-PID slots are reclaimed via os.rename before unlink/rmdir without disturbing live slots."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      pool = AtomicSlotPool(
          "semgrep",
          max_slots=1,
          lock_dir=tmp_dir,
          workspace_path="/ws/new",
          pid_alive_fn=lambda pid: pid == os.getpid(),
          register_signal_trap=False,
      )
      stale_slot = pool.slot_path(0)
      os.makedirs(stale_slot, exist_ok=True)
      with open(os.path.join(stale_slot, "owner.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "pid": 999999,
                "created_at_utc": "2026-01-01T00:00:00+00:00",
                "workspace_path": "/ws/dead",
                "pool": "semgrep",
                "lease_id": "dead-lease",
            },
            fh,
        )

      rename_calls = []
      real_rename = os.rename

      def _spy_rename(src: str, dst: str) -> None:
        rename_calls.append((src, dst))
        real_rename(src, dst)

      with mock.patch("lib.concurrency_gate.os.rename", side_effect=_spy_rename):
        with pool.acquire() as lease:
          self.assertEqual(lease.slot_path, stale_slot)
          self.assertEqual(lease.owner_metadata["pid"], os.getpid())
          self.assertTrue(
              any(src == stale_slot and ".reclaim-" in os.path.basename(dst) for src, dst in rename_calls),
              f"Expected atomic rename-before-remove for stale slot, saw {rename_calls}",
          )
      self.assertFalse(os.path.exists(stale_slot))

  def test_creation_grace_window_protects_newly_created_uninitialized_slot(
      self,
  ) -> None:
    """Uninitialized slot directory newer than creation_grace_seconds is not reclaimed; expired one is."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      now_holder = [1000.0]
      pool = AtomicSlotPool(
          "semgrep",
          max_slots=1,
          lock_dir=tmp_dir,
          wait_seconds=0.02,
          creation_grace_seconds=5.0,
          poll_interval_seconds=0.005,
          wall_time_fn=lambda: now_holder[0],
          register_signal_trap=False,
      )
      slot = pool.slot_path(0)
      os.makedirs(slot, exist_ok=True)
      os.utime(slot, (999.0, 999.0))  # 1.0s old < 5.0s grace

      with self.assertRaises(ConcurrencyGateTimeoutError):
        pool.acquire()
      self.assertTrue(os.path.isdir(slot))

      # Advance clock past grace window: now stale uninitialized dir is reclaimed.
      now_holder[0] = 1010.0
      with pool.acquire() as lease:
        self.assertEqual(lease.slot_path, slot)
      self.assertFalse(os.path.exists(slot))

  def test_lease_release_does_not_remove_reacquired_slot_owned_by_another_lease(
      self,
  ) -> None:
    """Releasing a lease never removes a slot directory whose owner.json belongs to a different lease_id."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      pool = AtomicSlotPool(
          "semgrep",
          max_slots=1,
          lock_dir=tmp_dir,
          register_signal_trap=False,
      )
      lease = pool.acquire()
      # Simulate another holder taking over the directory path with a new lease_id.
      with open(os.path.join(lease.slot_path, "owner.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "pid": os.getpid() + 1,
                "created_at_utc": "2026-01-01T00:00:00+00:00",
                "workspace_path": "/ws/other",
                "pool": "semgrep",
                "lease_id": "different-lease-id",
            },
            fh,
        )
      self.assertFalse(lease.release())
      self.assertTrue(os.path.isdir(lease.slot_path))

  def test_signal_trap_cleanup_releases_active_slot_on_sigterm_subprocess(
      self,
  ) -> None:
    """Child process holding an AtomicSlotPool slot cleans up slot directory on SIGTERM (SCAR-SYS-0007)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      ready_file = os.path.join(tmp_dir, "ready.txt")
      helper_code = (
          "import os, sys, time\n"
          f"sys.path.insert(0, {_REPO_ROOT!r})\n"
          "from lib.concurrency_gate import AtomicSlotPool\n"
          f"pool = AtomicSlotPool('semgrep', max_slots=1, lock_dir={tmp_dir!r}, workspace_path='/ws/child')\n"
          "with pool.acquire() as lease:\n"
          f"  with open({ready_file!r}, 'w', encoding='utf-8') as fh:\n"
          "    fh.write(lease.slot_path)\n"
          "  while True:\n"
          "    time.sleep(0.05)\n"
      )
      proc = subprocess.Popen(
          [sys.executable, "-c", helper_code],
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          text=True,
      )
      try:
        deadline = time.monotonic() + 5.0
        while not os.path.isfile(ready_file) and time.monotonic() < deadline:
          time.sleep(0.02)
        self.assertTrue(os.path.isfile(ready_file), "Child process did not acquire slot in time")
        with open(ready_file, "r", encoding="utf-8") as fh:
          slot_path = fh.read().strip()
        self.assertTrue(os.path.isdir(slot_path))

        proc.terminate()
        proc.communicate(timeout=5.0)
        self.assertEqual(proc.returncode, 128 + signal.SIGTERM)
        self.assertFalse(
            os.path.exists(slot_path),
            f"Slot directory {slot_path} was not cleaned up on SIGTERM",
        )
      finally:
        if proc.poll() is None:
          proc.kill()
          proc.communicate()

  def test_release_all_active_leases_and_explicit_signal_trap_integration(
      self,
  ) -> None:
    """Explicit SignalTrap cleanup callback releases active leases safely without deadlock."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      trap = SignalTrap(exit_on_signal=False, cleanup_on_exit=False)
      pool = AtomicSlotPool(
          "semgrep",
          max_slots=2,
          lock_dir=tmp_dir,
          signal_trap=trap,
      )
      lease = pool.acquire()
      self.assertTrue(os.path.isdir(lease.slot_path))
      trap.execute_cleanups()
      self.assertTrue(lease.released)
      self.assertFalse(os.path.exists(lease.slot_path))
      self.assertEqual(release_all_active_leases(), 0)

  def test_randomized_slot_probing_uses_injected_rng(self) -> None:
    """AtomicSlotPool probes slot indices in randomized order via rng.shuffle."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      rng = random.Random(42)
      expected_order = [0, 1, 2, 3]
      random.Random(42).shuffle(expected_order)
      pool = AtomicSlotPool(
          "test-workers",
          max_slots=4,
          lock_dir=tmp_dir,
          rng=rng,
          register_signal_trap=False,
      )
      with pool.acquire() as lease:
        self.assertEqual(lease.slot_index, expected_order[0])

  def test_is_pid_alive_handles_invalid_esrch_eperm_and_live_pid(self) -> None:
    """is_pid_alive returns False for <=0/bool/ESRCH and True for live PID or EPERM."""
    self.assertTrue(is_pid_alive(os.getpid()))
    self.assertFalse(is_pid_alive(0))
    self.assertFalse(is_pid_alive(-1))
    self.assertFalse(is_pid_alive(True))
    with mock.patch("lib.concurrency_gate.os.kill", side_effect=ProcessLookupError()):
      self.assertFalse(is_pid_alive(12345))
    with mock.patch("lib.concurrency_gate.os.kill", side_effect=PermissionError()):
      self.assertTrue(is_pid_alive(12345))

  def test_racing_reclaimers_serialize_and_never_steal_freshly_acquired_slot(
      self,
  ) -> None:
    """BLOCKER-1: Racing reclaimers serialize per slot and never delete a freshly acquired uninitialized slot."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      pool_b = AtomicSlotPool(
          "semgrep",
          max_slots=1,
          lock_dir=tmp_dir,
          workspace_path="/ws/reclaimer-b",
          wait_seconds=1.0,
          creation_grace_seconds=5.0,
          poll_interval_seconds=0.01,
          pid_alive_fn=lambda pid: pid == os.getpid(),
          register_signal_trap=False,
      )
      pool_c = AtomicSlotPool(
          "semgrep",
          max_slots=1,
          lock_dir=tmp_dir,
          workspace_path="/ws/reclaimer-c",
          wait_seconds=0.08,
          creation_grace_seconds=5.0,
          poll_interval_seconds=0.01,
          pid_alive_fn=lambda pid: pid == os.getpid(),
          register_signal_trap=False,
      )

      slot = pool_b.slot_path(0)
      os.makedirs(slot, exist_ok=True)
      with open(os.path.join(slot, "owner.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "pid": 999999,
                "created_at_utc": "2026-01-01T00:00:00+00:00",
                "workspace_path": "/ws/dead",
                "pool": "semgrep",
                "lease_id": "dead-lease",
            },
            fh,
        )

      # Force pool_c to pause after first read of dead owner.json, while pool_b
      # reclaims the dead slot and creates a fresh slot-0.lock (paused before owner.json write).
      c_saw_dead = threading.Event()
      b_created_fresh_dir = threading.Event()
      c_finished_attempt = threading.Event()
      b_lease_holder = []
      b_errors = []

      orig_read = __import__("lib.concurrency_gate", fromlist=["_read_owner_json"])._read_owner_json
      c_paused_once = [False]
      c_thread_id = [None]

      def _gated_read_owner(slot_dir: str):
        data = orig_read(slot_dir)
        if (
            threading.get_ident() == c_thread_id[0]
            and not c_paused_once[0]
            and data.get("pid") == 999999
        ):
          c_paused_once[0] = True
          c_saw_dead.set()
          b_created_fresh_dir.wait(timeout=3.0)
        return data

      orig_write_b = pool_b._write_owner_metadata

      def _slow_write_b(slot_dir: str, owner_data, lease_id: str) -> None:
        b_created_fresh_dir.set()
        c_finished_attempt.wait(timeout=3.0)
        orig_write_b(slot_dir, owner_data, lease_id)

      pool_b._write_owner_metadata = _slow_write_b  # type: ignore[method-assign]

      def _run_c() -> None:
        c_thread_id[0] = threading.get_ident()
        try:
          pool_c.acquire()
        except ConcurrencyGateTimeoutError:
          pass
        finally:
          c_finished_attempt.set()

      def _run_b() -> None:
        try:
          c_saw_dead.wait(timeout=3.0)
          lease = pool_b.acquire()
          b_lease_holder.append(lease)
        except BaseException as exc:  # pylint: disable=broad-except
          b_errors.append(exc)
        finally:
          b_created_fresh_dir.set()

      with mock.patch("lib.concurrency_gate._read_owner_json", side_effect=_gated_read_owner):
        tc = threading.Thread(target=_run_c)
        tb = threading.Thread(target=_run_b)
        tc.start()
        tb.start()
        tc.join(timeout=5.0)
        tb.join(timeout=5.0)

      self.assertEqual(b_errors, [], f"Live acquirer B crashed: {b_errors}")
      self.assertEqual(len(b_lease_holder), 1)
      lease_b = b_lease_holder[0]
      try:
        self.assertTrue(os.path.isdir(slot))
        with open(os.path.join(slot, "owner.json"), "r", encoding="utf-8") as fh:
          owner = json.load(fh)
        self.assertEqual(owner["lease_id"], lease_b.lease_id)
        # Zero leaked .reclaim-*.tmp directories.
        leftovers = [
            name for name in os.listdir(pool_b.pool_dir) if name.startswith(".reclaim-")
        ]
        self.assertEqual(leftovers, [], f"Leaked reclaim directories: {leftovers}")
      finally:
        lease_b.release()

  def test_acquire_metadata_write_failure_retries_and_never_deletes_foreign_slot(
      self,
  ) -> None:
    """BLOCKER-1: Transient FileNotFoundError during metadata write retries cleanly and never deletes a foreign slot."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      pool = AtomicSlotPool(
          "semgrep",
          max_slots=1,
          lock_dir=tmp_dir,
          workspace_path="/ws/retry",
          wait_seconds=0.05,
          poll_interval_seconds=0.01,
          register_signal_trap=False,
      )
      slot = pool.slot_path(0)
      orig_write = pool._write_owner_metadata
      first_call = [True]

      def _swap_slot_on_first_write(slot_dir: str, owner_data, lease_id: str) -> None:
        if first_call[0]:
          first_call[0] = False
          os.rmdir(slot_dir)
          os.mkdir(slot_dir)
          with open(os.path.join(slot_dir, "owner.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "pid": os.getpid(),
                    "created_at_utc": "2026-01-01T00:00:00+00:00",
                    "workspace_path": "/ws/foreign-live",
                    "pool": "semgrep",
                    "lease_id": "foreign-live-lease",
                },
                fh,
            )
          raise FileNotFoundError("simulated vanished dir")
        orig_write(slot_dir, owner_data, lease_id)

      pool._write_owner_metadata = _swap_slot_on_first_write  # type: ignore[method-assign]
      with self.assertRaises(ConcurrencyGateTimeoutError):
        pool.acquire()

      # Foreign live slot must remain completely intact!
      self.assertTrue(os.path.isdir(slot))
      with open(os.path.join(slot, "owner.json"), "r", encoding="utf-8") as fh:
        owner = json.load(fh)
      self.assertEqual(owner["lease_id"], "foreign-live-lease")


if __name__ == "__main__":
  unittest.main()

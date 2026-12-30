#!/usr/bin/env python3
"""Hermetic unit and boundary tests for host-wide make test and verify-regression serialization (GH-705)."""

import errno
import io
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)


class TestHostTestLockConfig(unittest.TestCase):
  """Slice 1 tests for testing.serializeHostTests and testing.testLockWaitSeconds (GH-705)."""

  def test_defaults_manifests_and_facade_exports(self) -> None:
    """default_config.json, config.json.example, and lib.config expose testing lock defaults."""
    import lib.config as cfg_pkg
    from lib.config import (
        DEFAULT_TESTING_SERIALIZE_HOST_TESTS,
        DEFAULT_TESTING_TEST_LOCK_WAIT_SECONDS,
        DEFAULT_WORKFLOW_CONFIG,
        TESTING_SERIALIZE_HOST_TESTS_ENV_VAR,
        TESTING_TEST_LOCK_WAIT_SECONDS_ENV_VAR,
        load_default_config,
    )
    from lib.config import defaults

    self.assertIs(DEFAULT_TESTING_SERIALIZE_HOST_TESTS, True)
    self.assertEqual(DEFAULT_TESTING_TEST_LOCK_WAIT_SECONDS, 1800)
    self.assertEqual(
        TESTING_SERIALIZE_HOST_TESTS_ENV_VAR,
        "MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS",
    )
    self.assertEqual(
        TESTING_TEST_LOCK_WAIT_SECONDS_ENV_VAR,
        "MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS",
    )
    self.assertIs(
        cfg_pkg.DEFAULT_TESTING_SERIALIZE_HOST_TESTS,
        defaults.DEFAULT_TESTING_SERIALIZE_HOST_TESTS,
    )
    self.assertIs(
        cfg_pkg.DEFAULT_TESTING_TEST_LOCK_WAIT_SECONDS,
        defaults.DEFAULT_TESTING_TEST_LOCK_WAIT_SECONDS,
    )
    self.assertIs(
        cfg_pkg.TESTING_SERIALIZE_HOST_TESTS_ENV_VAR,
        defaults.TESTING_SERIALIZE_HOST_TESTS_ENV_VAR,
    )
    self.assertIs(
        cfg_pkg.TESTING_TEST_LOCK_WAIT_SECONDS_ENV_VAR,
        defaults.TESTING_TEST_LOCK_WAIT_SECONDS_ENV_VAR,
    )

    for cfg_obj in (DEFAULT_WORKFLOW_CONFIG, load_default_config()):
      testing = cfg_obj.get("testing", {})
      self.assertIs(testing.get("serializeHostTests"), True)
      self.assertEqual(testing.get("testLockWaitSeconds"), 1800)

    for rel_path in (
        "default_config.json",
        os.path.join(".workflow", "config.json.example"),
    ):
      with open(os.path.join(_REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        data = json.load(fh)
      testing = data.get("testing", {})
      self.assertIs(testing.get("serializeHostTests"), True, rel_path)
      self.assertEqual(testing.get("testLockWaitSeconds"), 1800, rel_path)

  def test_normalize_testing_config_accepts_valid_and_rejects_invalid_values(
      self,
  ) -> None:
    """_normalize_testing_config validates serializeHostTests and testLockWaitSeconds safely."""
    from lib.config.normalizers import _normalize_testing_config

    default_norm = _normalize_testing_config(None)
    self.assertIs(default_norm["serializeHostTests"], True)
    self.assertEqual(default_norm["testLockWaitSeconds"], 1800)

    valid_norm = _normalize_testing_config(
        {"serializeHostTests": False, "testLockWaitSeconds": 0}
    )
    self.assertIs(valid_norm["serializeHostTests"], False)
    self.assertEqual(valid_norm["testLockWaitSeconds"], 0)

    float_norm = _normalize_testing_config(
        {"serializeHostTests": True, "testLockWaitSeconds": 45.5}
    )
    self.assertIs(float_norm["serializeHostTests"], True)
    self.assertEqual(float_norm["testLockWaitSeconds"], 45.5)

    for bad_serialize in ("false", "true", 0, 1, None, []):
      with self.subTest(bad_serialize=bad_serialize):
        norm = _normalize_testing_config({"serializeHostTests": bad_serialize})
        self.assertIs(norm["serializeHostTests"], True)

    for bad_wait in (True, False, -1, -0.01, float("nan"), float("inf"), "60", None):
      with self.subTest(bad_wait=bad_wait):
        norm = _normalize_testing_config({"testLockWaitSeconds": bad_wait})
        self.assertEqual(norm["testLockWaitSeconds"], 1800)

  def test_env_overrides_and_workspace_cascade(self) -> None:
    """MAKEFILE_WORKFLOW_TESTING_* env overrides cascade above workspace config."""
    from lib.config.agent_paths import PathContext
    from lib.config.loader import WorkflowConfigLoader
    from lib.config.normalizers import (
        _apply_testing_env_overrides,
        _normalize_testing_config,
    )

    cfg = _normalize_testing_config({})
    applied = _apply_testing_env_overrides(
        cfg,
        env={
            "MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS": "false",
            "MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS": "120.5",
        },
    )
    self.assertIs(cfg["serializeHostTests"], False)
    self.assertEqual(cfg["testLockWaitSeconds"], 120.5)
    self.assertIn(
        ("MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS", False), applied
    )
    self.assertIn(
        ("MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS", 120.5), applied
    )

    # Invalid env values are ignored without mutating existing values.
    bad_applied = _apply_testing_env_overrides(
        cfg,
        env={
            "MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS": "maybe",
            "MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS": "-5",
        },
    )
    self.assertEqual(bad_applied, [])
    self.assertIs(cfg["serializeHostTests"], False)
    self.assertEqual(cfg["testLockWaitSeconds"], 120.5)

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = os.path.join(tmp_dir, "ws")
      home = os.path.join(tmp_dir, "home")
      os.makedirs(os.path.join(ws, ".workflow"), exist_ok=True)
      os.makedirs(home, exist_ok=True)
      with open(
          os.path.join(ws, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "testing": {
                    "serializeHostTests": False,
                    "testLockWaitSeconds": 240,
                }
            },
            fh,
        )

      resolved_ws = WorkflowConfigLoader(
          context=PathContext(workspace_dir=ws, agent="gemini", home_dir=home),
          env={},
      ).resolve_workflow_config()
      self.assertIs(resolved_ws["testing"]["serializeHostTests"], False)
      self.assertEqual(resolved_ws["testing"]["testLockWaitSeconds"], 240)

      resolved_env = WorkflowConfigLoader(
          context=PathContext(workspace_dir=ws, agent="gemini", home_dir=home),
          env={
              "MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS": "1",
              "MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS": "0",
          },
      ).resolve_workflow_config()
      self.assertIs(resolved_env["testing"]["serializeHostTests"], True)
      self.assertEqual(resolved_env["testing"]["testLockWaitSeconds"], 0.0)


class TestHostLockDirectoryAndSlotPrimitives(unittest.TestCase):
  """Slice 2 tests for per-host /tmp 0o700 lock dir, security checks, and on_wait (GH-705)."""

  def test_resolve_host_lock_dir_precedence(self) -> None:
    """resolve_host_lock_dir honors explicit arg > WORKFLOW_HOST_LOCK_DIR > TMPDIR > /tmp."""
    from lib.concurrency_gate import resolve_host_lock_dir

    with tempfile.TemporaryDirectory() as tmp_dir:
      explicit = os.path.join(tmp_dir, "explicit-locks")
      env_dir = os.path.join(tmp_dir, "env-host-locks")
      custom_tmp = os.path.join(tmp_dir, "custom-tmp")

      self.assertEqual(
          resolve_host_lock_dir(
              explicit,
              env={"WORKFLOW_HOST_LOCK_DIR": env_dir, "TMPDIR": custom_tmp},
              uid=4242,
          ),
          os.path.abspath(explicit),
      )
      self.assertEqual(
          resolve_host_lock_dir(
              None,
              env={"WORKFLOW_HOST_LOCK_DIR": env_dir, "TMPDIR": custom_tmp},
              uid=4242,
          ),
          os.path.abspath(env_dir),
      )
      self.assertEqual(
          resolve_host_lock_dir(None, env={"TMPDIR": custom_tmp}, uid=4242),
          os.path.abspath(os.path.join(custom_tmp, "makeflow-locks-4242")),
      )
      if os.name != "nt":
        self.assertEqual(
            resolve_host_lock_dir(None, env={}, uid=4242),
            "/tmp/makeflow-locks-4242",
        )

  def test_ensure_secure_host_lock_dir_permissions_symlink_nondir_and_uid(
      self,
  ) -> None:
    """ensure_secure_host_lock_dir creates 0o700 dirs and rejects symlinks, files, and wrong UID."""
    from lib.concurrency_gate import ensure_secure_host_lock_dir

    with tempfile.TemporaryDirectory() as tmp_dir:
      lock_dir = os.path.join(tmp_dir, "makeflow-locks-test")
      secured = ensure_secure_host_lock_dir(lock_dir)
      self.assertEqual(secured, os.path.abspath(lock_dir))
      self.assertTrue(os.path.isdir(secured))
      if os.name != "nt":
        self.assertEqual(stat.S_IMODE(os.lstat(secured).st_mode), 0o700)

        # Loosely permitted directory owned by current UID is tightened back to 0o700.
        os.chmod(secured, 0o755)
        ensure_secure_host_lock_dir(secured)
        self.assertEqual(stat.S_IMODE(os.lstat(secured).st_mode), 0o700)

        # Symlink target is rejected fail-closed.
        real_target = os.path.join(tmp_dir, "real-target")
        os.mkdir(real_target, 0o700)
        link_path = os.path.join(tmp_dir, "symlink-locks")
        os.symlink(real_target, link_path)
        with self.assertRaises(PermissionError) as sym_ctx:
          ensure_secure_host_lock_dir(link_path)
        self.assertIn("symlink", str(sym_ctx.exception).lower())

        # Non-directory regular file is rejected fail-closed.
        file_path = os.path.join(tmp_dir, "regular-file")
        with open(file_path, "w", encoding="utf-8") as fh:
          fh.write("not a dir")
        with self.assertRaises(PermissionError):
          ensure_secure_host_lock_dir(file_path)

        # Foreign UID mismatch is rejected fail-closed.
        with self.assertRaises(PermissionError) as uid_ctx:
          ensure_secure_host_lock_dir(secured, expected_uid=os.getuid() + 1)
        self.assertIn("UID", str(uid_ctx.exception))

  def test_acquire_host_test_lock_waits_logs_holder_times_out_and_reclaims_stale(
      self,
  ) -> None:
    """acquire_host_test_lock enforces 1-slot exclusion, logs holder, times out, and reclaims stale PIDs."""
    from lib.concurrency_gate import (
        AtomicSlotPool,
        ConcurrencyGateTimeoutError,
        HOST_TEST_LOCK_POOL_NAME,
        acquire_host_test_lock,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      host_dir = os.path.join(tmp_dir, "host-locks")
      ws_a = os.path.join(tmp_dir, "worktree-a")
      ws_b = os.path.join(tmp_dir, "worktree-b")
      os.makedirs(ws_a)
      os.makedirs(ws_b)
      clean_env = {"WORKFLOW_HOST_LOCK_DIR": host_dir}

      # 1. Active holder blocks second waiter, logs PID and workspace to stderr, then times out.
      with acquire_host_test_lock(
          workspace_path=ws_a,
          wait_seconds=1.0,
          env=clean_env,
          register_signal_trap=False,
      ) as lease_a:
        self.assertIsNotNone(lease_a)
        self.assertEqual(lease_a.pool_name, HOST_TEST_LOCK_POOL_NAME)
        self.assertTrue(os.path.isdir(lease_a.slot_path))

        err_buf = io.StringIO()
        with self.assertRaises(ConcurrencyGateTimeoutError) as to_ctx:
          with acquire_host_test_lock(
              workspace_path=ws_b,
              wait_seconds=0.12,
              env=clean_env,
              stderr=err_buf,
              poll_interval_seconds=0.02,
              register_signal_trap=False,
          ):
            self.fail("Second waiter must not enter while lock is held")

        wait_text = err_buf.getvalue()
        self.assertIn("make-test", wait_text)
        self.assertIn(f"pid={os.getpid()}", wait_text)
        self.assertIn(os.path.abspath(ws_a), wait_text)
        self.assertEqual(to_ctx.exception.pool_name, HOST_TEST_LOCK_POOL_NAME)

        # 2. Bypass flags skip lock acquisition without self-deadlock.
        for bypass_kwargs in (
            {"serialize_enabled": False, "env": clean_env},
            {"env": {**clean_env, "MAKEFLOW_TEST_LOCK_HELD": "1"}},
            {"env": {**clean_env, "MAKEFLOW_DISABLE_TEST_LOCK": "1"}},
        ):
          with self.subTest(bypass_kwargs=bypass_kwargs):
            with acquire_host_test_lock(
                workspace_path=ws_b,
                wait_seconds=0.05,
                register_signal_trap=False,
                **bypass_kwargs,
            ) as bypassed:
              self.assertIsNone(bypassed)

      # 3. Stale dead-PID slot is reclaimed cleanly.
      pool = AtomicSlotPool(
          HOST_TEST_LOCK_POOL_NAME,
          max_slots=1,
          lock_dir=host_dir,
          workspace_path=ws_a,
          register_signal_trap=False,
      )
      os.makedirs(pool.pool_dir, exist_ok=True)
      slot0 = pool.slot_path(0)
      os.mkdir(slot0)
      with open(os.path.join(slot0, "owner.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "pid": 999999,
                "workspace_path": ws_a,
                "pool": HOST_TEST_LOCK_POOL_NAME,
                "lease_id": "dead-lease-id",
            },
            fh,
        )

      with acquire_host_test_lock(
          workspace_path=ws_b,
          wait_seconds=1.0,
          env=clean_env,
          pid_alive_fn=lambda pid: pid == os.getpid(),
          register_signal_trap=False,
      ) as reclaimed:
        self.assertIsNotNone(reclaimed)
        self.assertEqual(reclaimed.owner_metadata["workspace_path"], os.path.abspath(ws_b))

      # 4. Concurrent waiter acquires once holder releases in background thread.
      acquired_order = []
      holder_ready = threading.Event()
      release_holder = threading.Event()

      def _hold_lock() -> None:
        with acquire_host_test_lock(
            workspace_path=ws_a,
            wait_seconds=2.0,
            env=clean_env,
            register_signal_trap=False,
        ):
          acquired_order.append("holder")
          holder_ready.set()
          release_holder.wait(timeout=2.0)

      t = threading.Thread(target=_hold_lock)
      t.start()
      try:
        self.assertTrue(holder_ready.wait(timeout=2.0))
        timer = threading.Timer(0.08, release_holder.set)
        timer.start()
        try:
          waiter_err = io.StringIO()
          with acquire_host_test_lock(
              workspace_path=ws_b,
              wait_seconds=2.0,
              env=clean_env,
              stderr=waiter_err,
              poll_interval_seconds=0.02,
              register_signal_trap=False,
          ) as waiter_lease:
            self.assertIsNotNone(waiter_lease)
            acquired_order.append("waiter")
          self.assertIn("Waiting for host 'make-test' lock", waiter_err.getvalue())
        finally:
          timer.cancel()
      finally:
        release_holder.set()
        t.join(timeout=2.0)

      self.assertEqual(acquired_order, ["holder", "waiter"])

  def test_on_wait_throttling_holder_change_and_empty_lock_dir_validation(
      self,
  ) -> None:
    """NBO-5: Verifies on_wait throttling, holder-change notice, invalid interval, and empty dir."""
    from lib.concurrency_gate import (
        AtomicSlotPool,
        ConcurrencyGateTimeoutError,
        ensure_secure_host_lock_dir,
    )

    with self.assertRaises(ValueError):
      ensure_secure_host_lock_dir("")
    with self.assertRaises(ValueError):
      ensure_secure_host_lock_dir("   ")

    with tempfile.TemporaryDirectory() as tmp_dir:
      pool = AtomicSlotPool(
          "make-test",
          max_slots=1,
          lock_dir=tmp_dir,
          workspace_path=tmp_dir,
          register_signal_trap=False,
      )
      for bad_interval in (0.0, -1.0, float("nan"), float("inf"), True):
        with self.subTest(bad_interval=bad_interval):
          with self.assertRaises(ValueError):
            pool.acquire(
                wait_seconds=0.0,
                wait_notify_interval_seconds=bad_interval,  # type: ignore[arg-type]
            )

      # Deterministic fake clock verifies throttling and immediate re-notify on holder change.
      clock = [0.0]
      notices = []

      def _fake_monotonic() -> float:
        return clock[0]

      def _fake_sleep(dur: float) -> None:
        clock[0] += 1.0
        # Swap owner PID/workspace on step 2 to trigger immediate holder-change notice.
        if clock[0] == 2.0:
          with open(
              os.path.join(pool.slot_path(0), "owner.json"),
              "w",
              encoding="utf-8",
          ) as fh:
            json.dump(
                {
                    "pid": os.getpid(),
                    "workspace_path": "/ws/second-holder",
                    "pool": "make-test",
                    "lease_id": "second",
                },
                fh,
            )

      os.makedirs(pool.pool_dir, exist_ok=True)
      os.mkdir(pool.slot_path(0))
      with open(
          os.path.join(pool.slot_path(0), "owner.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "pid": os.getpid(),
                "workspace_path": "/ws/first-holder",
                "pool": "make-test",
                "lease_id": "first",
            },
            fh,
        )

      timed_pool = AtomicSlotPool(
          "make-test",
          max_slots=1,
          lock_dir=tmp_dir,
          workspace_path=tmp_dir,
          poll_interval_seconds=0.5,
          register_signal_trap=False,
          monotonic_fn=_fake_monotonic,
          sleep_fn=_fake_sleep,
      )
      with self.assertRaises(ConcurrencyGateTimeoutError):
        timed_pool.acquire(
            wait_seconds=6.0,
            on_wait=lambda holders, elapsed, budget: notices.append(
                (elapsed, holders[0]["workspace_path"])
            ),
            wait_notify_interval_seconds=3.0,
        )
      # Expect t=0 (initial), t=2 (holder changed), t=5 (interval 3s elapsed since t=2).
      self.assertEqual(
          notices,
          [
              (0.0, "/ws/first-holder"),
              (2.0, "/ws/second-holder"),
              (5.0, "/ws/second-holder"),
          ],
      )


class TestWithHostLockWrapperAndMakefile(unittest.TestCase):
  """Slice 3 tests for WithHostLockScript, scripts/with_host_lock.py, and Makefile test: (GH-705)."""

  def _clean_env(self, host_lock_dir: str, **extra: str) -> dict:
    """Builds a clean subprocess environment isolated from ambient host locks."""
    env = dict(os.environ)
    env.pop("MAKEFLOW_TEST_LOCK_HELD", None)
    env.pop("MAKEFLOW_DISABLE_TEST_LOCK", None)
    env.pop("MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS", None)
    env.pop("MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS", None)
    env["WORKFLOW_HOST_LOCK_DIR"] = host_lock_dir
    env.update(extra)
    return env

  def test_script_exports_lock_held_propagates_exit_and_handles_opt_outs(
      self,
  ) -> None:
    """WithHostLockScript sets MAKEFLOW_TEST_LOCK_HELD=1, propagates exit codes, and honors opt-outs."""
    from lib.concurrency_gate import acquire_host_test_lock
    from lib.host_lock import WithHostLockScript

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = os.path.join(tmp_dir, "ws")
      host_dir = os.path.join(tmp_dir, "host-locks")
      os.makedirs(ws)
      base_env = self._clean_env(host_dir)

      # 1. Missing command returns exit code 2.
      err_empty = io.StringIO()
      rc_empty = WithHostLockScript(env=base_env, register_signal_trap=False).execute(
          args=["--repo-root", ws],
          stdout=io.StringIO(),
          stderr=err_empty,
      )
      self.assertEqual(rc_empty, 2)
      self.assertIn("command", err_empty.getvalue().lower())

      # 2. Normal execution exports MAKEFLOW_TEST_LOCK_HELD=1 and propagates child exit code.
      seen_envs = []

      def _fake_runner(cmd, child_env):
        seen_envs.append((list(cmd), dict(child_env)))
        return 7

      rc = WithHostLockScript(
          env=base_env,
          runner_fn=_fake_runner,
          register_signal_trap=False,
      ).execute(
          args=["--repo-root", ws, "--", "echo", "hello"],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 7)
      self.assertEqual(len(seen_envs), 1)
      self.assertEqual(seen_envs[0][0], ["echo", "hello"])
      self.assertEqual(seen_envs[0][1].get("MAKEFLOW_TEST_LOCK_HELD"), "1")

      # 3. Held lock blocks waiter -> exit code 124 with active holder details on stderr.
      with acquire_host_test_lock(
          workspace_path=ws,
          wait_seconds=1.0,
          env=base_env,
          register_signal_trap=False,
      ):
        err_to = io.StringIO()
        rc_to = WithHostLockScript(
            env=base_env,
            runner_fn=lambda cmd, child_env: 0,
            register_signal_trap=False,
        ).execute(
            args=["--repo-root", ws, "--wait-seconds", "0.08", "--", "true"],
            stdout=io.StringIO(),
            stderr=err_to,
        )
        self.assertEqual(rc_to, 124)
        self.assertIn("make-test", err_to.getvalue())
        self.assertIn(f"pid={os.getpid()}", err_to.getvalue())

        # 4. Re-entrancy (MAKEFLOW_TEST_LOCK_HELD=1), MAKEFLOW_DISABLE_TEST_LOCK=1, and config false skip wait.
        for label, extra_env, write_cfg_false in (
            ("lock_held", {"MAKEFLOW_TEST_LOCK_HELD": "1"}, False),
            ("disabled_env", {"MAKEFLOW_DISABLE_TEST_LOCK": "1"}, False),
            ("disabled_config", {}, True),
        ):
          with self.subTest(label=label):
            sub_ws = os.path.join(tmp_dir, f"ws-{label}")
            os.makedirs(os.path.join(sub_ws, ".workflow"), exist_ok=True)
            if write_cfg_false:
              with open(
                  os.path.join(sub_ws, ".workflow", "config.json"),
                  "w",
                  encoding="utf-8",
              ) as fh:
                json.dump({"testing": {"serializeHostTests": False}}, fh)
            seen_skip_env = {}

            def _capture_skip(cmd, child_env):
              seen_skip_env.update(child_env)
              return 0

            rc_skip = WithHostLockScript(
                env=self._clean_env(host_dir, **extra_env),
                runner_fn=_capture_skip,
                register_signal_trap=False,
            ).execute(
                args=["--repo-root", sub_ws, "--wait-seconds", "0.05", "--", "true"],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            )
            self.assertEqual(rc_skip, 0)
            if write_cfg_false:
              self.assertEqual(seen_skip_env.get("MAKEFLOW_DISABLE_TEST_LOCK"), "1")

      # 5. Symlinked host lock directory fails closed with exit code 1.
      if os.name != "nt":
        real_dir = os.path.join(tmp_dir, "real-dir")
        os.mkdir(real_dir, 0o700)
        sym_dir = os.path.join(tmp_dir, "sym-dir")
        os.symlink(real_dir, sym_dir)
        err_sym = io.StringIO()
        rc_sym = WithHostLockScript(
            env=self._clean_env(sym_dir),
            runner_fn=lambda cmd, child_env: 0,
            register_signal_trap=False,
        ).execute(
            args=["--repo-root", ws, "--", "true"],
            stdout=io.StringIO(),
            stderr=err_sym,
        )
        self.assertEqual(rc_sym, 1)
        self.assertIn("symlink", err_sym.getvalue().lower())

  def test_cli_mutual_exclusion_reentrancy_and_sigterm_cleanup(self) -> None:
    """scripts/with_host_lock.py serializes concurrent processes, allows nesting, and cleans up on SIGTERM."""
    script_path = os.path.join(_REPO_ROOT, "scripts", "with_host_lock.py")
    with tempfile.TemporaryDirectory() as tmp_dir:
      host_dir = os.path.join(tmp_dir, "host-locks")
      ws_a = os.path.join(tmp_dir, "ws-a")
      ws_b = os.path.join(tmp_dir, "ws-b")
      os.makedirs(ws_a)
      os.makedirs(ws_b)
      events_log = os.path.join(tmp_dir, "events.jsonl")
      worker_script = os.path.join(tmp_dir, "record_window.py")
      with open(worker_script, "w", encoding="utf-8") as fh:
        fh.write(
            "import json, os, sys, time\n"
            "label, log_path, hold = sys.argv[1], sys.argv[2], float(sys.argv[3])\n"
            "start = time.monotonic()\n"
            "time.sleep(hold)\n"
            "end = time.monotonic()\n"
            "with open(log_path, 'a', encoding='utf-8') as out:\n"
            "    out.write(json.dumps({'label': label, 'start': start, 'end': end, 'held': os.environ.get('MAKEFLOW_TEST_LOCK_HELD')}) + '\\n')\n"
        )

      env = self._clean_env(host_dir)
      p1 = subprocess.Popen(
          [
              sys.executable,
              script_path,
              "--repo-root",
              ws_a,
              "--wait-seconds",
              "10",
              "--",
              sys.executable,
              worker_script,
              "first",
              events_log,
              "0.25",
          ],
          env=env,
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          text=True,
      )
      time.sleep(0.06)
      p2 = subprocess.Popen(
          [
              sys.executable,
              script_path,
              "--repo-root",
              ws_b,
              "--wait-seconds",
              "10",
              "--",
              sys.executable,
              worker_script,
              "second",
              events_log,
              "0.10",
          ],
          env=env,
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          text=True,
      )
      out1, err1 = p1.communicate(timeout=15)
      out2, err2 = p2.communicate(timeout=15)
      self.assertEqual(p1.returncode, 0, err1 or out1)
      self.assertEqual(p2.returncode, 0, err2 or out2)

      with open(events_log, "r", encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
      self.assertEqual(len(rows), 2)
      rows.sort(key=lambda r: r["start"])
      self.assertLessEqual(rows[0]["end"], rows[1]["start"])
      self.assertEqual(rows[0]["held"], "1")
      self.assertEqual(rows[1]["held"], "1")

      # Nested re-entrant invocation never self-deadlocks.
      nested = subprocess.run(
          [
              sys.executable,
              script_path,
              "--repo-root",
              ws_a,
              "--wait-seconds",
              "2",
              "--",
              sys.executable,
              script_path,
              "--repo-root",
              ws_a,
              "--wait-seconds",
              "0.2",
              "--",
              sys.executable,
              "-c",
              "import os; assert os.environ.get('MAKEFLOW_TEST_LOCK_HELD') == '1'",
          ],
          env=env,
          capture_output=True,
          text=True,
          timeout=10,
          check=False,
      )
      self.assertEqual(nested.returncode, 0, nested.stderr)

      # SIGTERM terminates child and releases slot-0.lock cleanly.
      if os.name != "nt":
        ready_file = os.path.join(tmp_dir, "child.ready")
        child_pid_file = os.path.join(tmp_dir, "child.pid")
        sleeper = os.path.join(tmp_dir, "sleeper.py")
        with open(sleeper, "w", encoding="utf-8") as fh:
          fh.write(
              "import os, sys, time\n"
              f"with open({child_pid_file!r}, 'w', encoding='utf-8') as f: f.write(str(os.getpid()))\n"
              f"with open({ready_file!r}, 'w', encoding='utf-8') as f: f.write('ready')\n"
              "time.sleep(30)\n"
          )
        sig_proc = subprocess.Popen(
            [
                sys.executable,
                script_path,
                "--repo-root",
                ws_a,
                "--wait-seconds",
                "5",
                "--",
                sys.executable,
                sleeper,
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 5.0
        while not os.path.isfile(ready_file) and time.monotonic() < deadline:
          time.sleep(0.02)
        self.assertTrue(os.path.isfile(ready_file), "Child never became ready")
        slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")
        self.assertTrue(os.path.isdir(slot_path))
        with open(child_pid_file, "r", encoding="utf-8") as fh:
          child_pid = int(fh.read().strip())

        sig_proc.send_signal(signal.SIGTERM)
        sig_proc.communicate(timeout=10)
        self.assertFalse(os.path.exists(slot_path), "slot-0.lock leaked after SIGTERM")

        # Verify child process was also terminated.
        from lib.concurrency_gate import is_pid_alive

        kill_deadline = time.monotonic() + 3.0
        while is_pid_alive(child_pid) and time.monotonic() < kill_deadline:
          time.sleep(0.02)
        self.assertFalse(is_pid_alive(child_pid), "Child process survived SIGTERM")

  def test_makefile_preserves_static_checks_reachability_and_wraps_test(
      self,
  ) -> None:
    """Makefile test: uses with_host_lock.py while preserving _command_includes_static_checks."""
    from lib.guards.regression_gate import _command_includes_static_checks

    self.assertTrue(_command_includes_static_checks(_REPO_ROOT, "make test"))
    self.assertTrue(_command_includes_static_checks(_REPO_ROOT, "make all"))

    with open(os.path.join(_REPO_ROOT, "Makefile"), "r", encoding="utf-8") as fh:
      mk_text = fh.read()
    self.assertIn("with_host_lock.py", mk_text)
    self.assertIn("MAKEFLOW_TEST_LOCK_HELD", mk_text)
    self.assertIn("MAKEFLOW_DISABLE_TEST_LOCK", mk_text)
    self.assertIn("_test-body: test-static", mk_text)

  def test_makefile_runtime_lock_wrapper_contention_forwarding_and_mixed_case_bypass(
      self,
  ) -> None:
    """BLOCKER-1 & BLOCKER-4: Executes real Makefile else wrapper for lock, contention, forwarding, and non-recursion."""
    from lib.concurrency_gate import acquire_host_test_lock

    with tempfile.TemporaryDirectory() as tmp_dir:
      host_dir = os.path.join(tmp_dir, "host-locks")
      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")
      capture_json = os.path.join(tmp_dir, "make_capture.json")
      fake_make = os.path.join(tmp_dir, "fake_make.py")
      with open(fake_make, "w", encoding="utf-8") as fh:
        fh.write(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            f"out_path = {capture_json!r}\n"
            f"slot = {slot_path!r}\n"
            "payload = {\n"
            "    'argv': sys.argv[1:],\n"
            "    'slot_exists': os.path.isdir(slot),\n"
            "    'held': os.environ.get('MAKEFLOW_TEST_LOCK_HELD'),\n"
            "    'disabled': os.environ.get('MAKEFLOW_DISABLE_TEST_LOCK'),\n"
            "}\n"
            "with open(out_path, 'w', encoding='utf-8') as out:\n"
            "    json.dump(payload, out)\n"
        )
      os.chmod(fake_make, 0o755)

      # 1. Unlocked direct `make test` acquires slot-0.lock, forwards _test-body + vars, sets HELD=1, then releases.
      proc_ok = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              os.path.join(_REPO_ROOT, "Makefile"),
              "test",
              f"MAKE={fake_make}",
              f"PYTHON={sys.executable}",
              "JOBS=3",
          ],
          cwd=_REPO_ROOT,
          env=self._clean_env(host_dir),
          capture_output=True,
          text=True,
          timeout=15,
          check=False,
      )
      self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr or proc_ok.stdout)
      with open(capture_json, "r", encoding="utf-8") as fh:
        cap = json.load(fh)
      self.assertTrue(cap["slot_exists"], "slot-0.lock must be held during wrapped make")
      self.assertEqual(cap["held"], "1")
      self.assertIn("_test-body", cap["argv"])
      self.assertIn("JOBS=3", cap["argv"])
      self.assertFalse(os.path.exists(slot_path), "slot-0.lock must release after make test")

      # 2. Held lock causes real Makefile else wrapper to log wait status and fail on timeout.
      with acquire_host_test_lock(
          workspace_path=tmp_dir,
          wait_seconds=2.0,
          env={"WORKFLOW_HOST_LOCK_DIR": host_dir},
          register_signal_trap=False,
      ):
        proc_to = subprocess.run(
            [
                "make",
                "-s",
                "-f",
                os.path.join(_REPO_ROOT, "Makefile"),
                "test",
                f"MAKE={fake_make}",
                f"PYTHON={sys.executable}",
            ],
            cwd=_REPO_ROOT,
            env=self._clean_env(
                host_dir,
                MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS="0.08",
            ),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertNotEqual(proc_to.returncode, 0)
        self.assertIn("Waiting for host 'make-test' lock", proc_to.stderr)
        self.assertIn(f"pid={os.getpid()}", proc_to.stderr)

        # 3. Mixed-case and whitespace-padded truthy values never recurse and canonicalize to '1'.
        for env_key, raw_val, cap_field in (
            ("MAKEFLOW_DISABLE_TEST_LOCK", " True ", "disabled"),
            ("MAKEFLOW_TEST_LOCK_HELD", " Yes ", "held"),
        ):
          with self.subTest(env_key=env_key, raw_val=raw_val):
            if os.path.exists(capture_json):
              os.unlink(capture_json)
            proc_bypass = subprocess.run(
                [
                    "make",
                    "-s",
                    "-f",
                    os.path.join(_REPO_ROOT, "Makefile"),
                    "test",
                    f"MAKE={fake_make}",
                    f"PYTHON={sys.executable}",
                ],
                cwd=_REPO_ROOT,
                env=self._clean_env(host_dir, **{env_key: raw_val}),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(
                proc_bypass.returncode,
                0,
                proc_bypass.stderr or proc_bypass.stdout,
            )
            with open(capture_json, "r", encoding="utf-8") as fh:
              bcap = json.load(fh)
            self.assertIn("_test-body", bcap["argv"])
            self.assertEqual(bcap[cap_field], "1")

  def test_invalid_wait_seconds_and_child_permission_error_isolation(
      self,
  ) -> None:
    """BLOCKER-2 & NBO-2: Validates --wait-seconds exit code 2 and isolates child PermissionError."""
    from lib.host_lock import WithHostLockScript

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = os.path.join(tmp_dir, "ws")
      host_dir = os.path.join(tmp_dir, "host-locks")
      os.makedirs(ws)
      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")

      # NBO-2: Negative, NaN, and Inf --wait-seconds fail with exit code 2 even when lock is disabled.
      for bad_wait in ("-1", "-0.01", "nan", "inf", "-inf"):
        with self.subTest(bad_wait=bad_wait):
          err_buf = io.StringIO()
          rc = WithHostLockScript(
              env=self._clean_env(host_dir, MAKEFLOW_DISABLE_TEST_LOCK="1"),
              runner_fn=lambda cmd, env: 0,
              register_signal_trap=False,
          ).execute(
              args=["--repo-root", ws, "--wait-seconds", bad_wait, "--", "true"],
              stdout=io.StringIO(),
              stderr=err_buf,
          )
          self.assertEqual(rc, 2)
          self.assertIn("wait-seconds", err_buf.getvalue().lower())

      # BLOCKER-2: Child PermissionError is NOT misreported as a host lock security check failure.
      def _raise_child_perm(cmd, child_env):
        raise PermissionError("non-executable wrapped binary")

      err_perm = io.StringIO()
      rc_perm = WithHostLockScript(
          env=self._clean_env(host_dir),
          runner_fn=_raise_child_perm,
          register_signal_trap=False,
      ).execute(
          args=["--repo-root", ws, "--", "/tmp/non-executable-bin"],
          stdout=io.StringIO(),
          stderr=err_perm,
      )
      self.assertEqual(rc_perm, 1)
      self.assertNotIn("Host lock security check failed", err_perm.getvalue())
      self.assertIn("non-executable wrapped binary", err_perm.getvalue())
      self.assertFalse(os.path.exists(slot_path))

  def test_is_process_group_alive_handles_esrch_eperm_invalid_and_windows(
      self,
  ) -> None:
    """is_process_group_alive handles signal-0 success, ESRCH, EPERM, invalid pgids, and Windows (GH-846)."""
    from lib.host_lock import is_process_group_alive

    self.assertFalse(is_process_group_alive(0))
    self.assertFalse(is_process_group_alive(-5))
    self.assertFalse(is_process_group_alive(True))  # type: ignore[arg-type]

    with mock.patch("lib.host_lock.os.name", "nt"):
      self.assertFalse(is_process_group_alive(12345))

    with mock.patch("lib.host_lock.os.name", "posix"):
      with mock.patch("lib.host_lock.os.killpg", create=True, return_value=None):
        self.assertTrue(is_process_group_alive(12345))
      with mock.patch(
          "lib.host_lock.os.killpg", create=True, side_effect=ProcessLookupError()
      ):
        self.assertFalse(is_process_group_alive(12345))
      with mock.patch(
          "lib.host_lock.os.killpg", create=True, side_effect=PermissionError()
      ):
        self.assertTrue(is_process_group_alive(12345))
      with mock.patch(
          "lib.host_lock.os.killpg",
          create=True,
          side_effect=OSError(errno.ESRCH, "No such process"),
      ):
        self.assertFalse(is_process_group_alive(12345))
      with mock.patch(
          "lib.host_lock.os.killpg",
          create=True,
          side_effect=OSError(errno.EPERM, "Operation not permitted"),
      ):
        self.assertTrue(is_process_group_alive(12345))

  def test_terminate_child_process_group_waits_for_grandchildren_and_escalates_sigkill(
      self,
  ) -> None:
    """terminate_child_process_group waits for PGID ESRCH after leader exits and escalates to SIGKILL (GH-846)."""
    from lib.host_lock import terminate_child_process_group

    class _FakeProc:
      def __init__(self, pid: int, leader_exits_after_term: bool = True) -> None:
        self.pid = pid
        self.returncode: Any = None
        self.terminated = False
        self.killed = False
        self._leader_exits_after_term = leader_exits_after_term

      def poll(self) -> Any:
        return self.returncode

      def terminate(self) -> None:
        self.terminated = True
        if self._leader_exits_after_term:
          self.returncode = -signal.SIGTERM

      def kill(self) -> None:
        self.killed = True
        self.returncode = -signal.SIGKILL

      def wait(self, timeout: float = 0.0) -> Any:
        return self.returncode

    # Case 1: Leader exits immediately on SIGTERM, grandchild lingers 2 polls then exits cleanly.
    signals_sent: list = []
    zero_polls = {"count": 0}
    fake_proc = _FakeProc(pid=4242)

    def _fake_killpg_delayed(pgid: int, sig: int) -> None:
      signals_sent.append((pgid, sig))
      if sig == signal.SIGTERM:
        fake_proc.returncode = -signal.SIGTERM
      elif sig == 0:
        zero_polls["count"] += 1
        if zero_polls["count"] >= 3:
          raise ProcessLookupError()

    with mock.patch("lib.host_lock.os.name", "posix"), mock.patch(
        "lib.host_lock.os.killpg", create=True, side_effect=_fake_killpg_delayed
    ), mock.patch("lib.host_lock.time.sleep"):
      terminate_child_process_group(
          fake_proc,  # type: ignore[arg-type]
          grace_seconds=0.5,
          post_kill_wait_seconds=0.5,
          poll_interval_seconds=0.005,
      )
    self.assertIn((4242, signal.SIGTERM), signals_sent)
    self.assertNotIn((4242, signal.SIGKILL), signals_sent)
    self.assertGreaterEqual(zero_polls["count"], 3)

    # Case 2: Leader exits on SIGTERM, grandchild ignores SIGTERM -> escalates to SIGKILL and waits for ESRCH.
    signals_sent_esc: list = []
    sigkill_seen = {"flag": False}
    post_kill_polls = {"count": 0}
    fake_proc_esc = _FakeProc(pid=5353)
    clock = {"now": 0.0}

    def _fake_monotonic() -> float:
      return clock["now"]

    def _fake_sleep(secs: float) -> None:
      clock["now"] += secs

    def _fake_killpg_escalate(pgid: int, sig: int) -> None:
      signals_sent_esc.append((pgid, sig))
      if sig == signal.SIGTERM:
        fake_proc_esc.returncode = -signal.SIGTERM
      elif sig == signal.SIGKILL:
        sigkill_seen["flag"] = True
      elif sig == 0:
        if sigkill_seen["flag"]:
          post_kill_polls["count"] += 1
          if post_kill_polls["count"] >= 2:
            raise ProcessLookupError()

    with mock.patch("lib.host_lock.os.name", "posix"), mock.patch(
        "lib.host_lock.os.killpg", create=True, side_effect=_fake_killpg_escalate
    ), mock.patch("lib.host_lock.time.monotonic", side_effect=_fake_monotonic), mock.patch(
        "lib.host_lock.time.sleep", side_effect=_fake_sleep
    ):
      terminate_child_process_group(
          fake_proc_esc,  # type: ignore[arg-type]
          grace_seconds=0.05,
          post_kill_wait_seconds=0.5,
          poll_interval_seconds=0.01,
      )
    self.assertIn((5353, signal.SIGTERM), signals_sent_esc)
    self.assertIn((5353, signal.SIGKILL), signals_sent_esc)
    self.assertGreaterEqual(post_kill_polls["count"], 2)

    # Case 3 (NBO-1): Windows fallback runs terminate() -> grace wait -> kill() without calling os.killpg.
    fake_proc_nt = _FakeProc(pid=6464, leader_exits_after_term=False)
    nt_clock = {"now": 0.0}

    def _nt_monotonic() -> float:
      return nt_clock["now"]

    def _nt_sleep(secs: float) -> None:
      nt_clock["now"] += secs

    with mock.patch("lib.host_lock.os.name", "nt"), mock.patch(
        "lib.host_lock.os.killpg",
        create=True,
        side_effect=AssertionError("os.killpg must not be called on Windows"),
    ), mock.patch("lib.host_lock.time.monotonic", side_effect=_nt_monotonic), mock.patch(
        "lib.host_lock.time.sleep", side_effect=_nt_sleep
    ):
      terminate_child_process_group(
          fake_proc_nt,  # type: ignore[arg-type]
          grace_seconds=0.05,
          post_kill_wait_seconds=0.5,
          poll_interval_seconds=0.01,
      )
    self.assertTrue(fake_proc_nt.terminated)
    self.assertTrue(fake_proc_nt.killed)
    self.assertGreaterEqual(nt_clock["now"], 0.05)

    # Case 4 (NBO-1): POSIX os.killpg(SIGTERM) OSError falls back to proc.terminate().
    fake_proc_fb = _FakeProc(pid=7575, leader_exits_after_term=True)

    def _fake_killpg_fallback(pgid: int, sig: int) -> None:
      if sig == signal.SIGTERM:
        raise PermissionError("killpg denied")
      if sig == 0:
        raise ProcessLookupError()

    with mock.patch("lib.host_lock.os.name", "posix"), mock.patch(
        "lib.host_lock.os.killpg", create=True, side_effect=_fake_killpg_fallback
    ), mock.patch("lib.host_lock.time.sleep"):
      terminate_child_process_group(
          fake_proc_fb,  # type: ignore[arg-type]
          grace_seconds=0.1,
          post_kill_wait_seconds=0.1,
          poll_interval_seconds=0.01,
      )
    self.assertTrue(fake_proc_fb.terminated)
    self.assertFalse(fake_proc_fb.killed)

  def test_with_host_lock_holds_slot_until_shell_grandchild_exits_and_escalates_on_ignore(
      self,
  ) -> None:
    """WithHostLockScript holds slot-0.lock until a shell-forked grandchild exits on delayed SIGTERM or SIGKILL (GH-846)."""
    if os.name == "nt":
      self.skipTest("POSIX process-group test")

    from lib.concurrency_gate import is_pid_alive
    from lib.host_lock import terminate_child_process_group

    script_path = os.path.join(_REPO_ROOT, "scripts", "with_host_lock.py")
    with tempfile.TemporaryDirectory() as tmp_dir:
      host_dir = os.path.join(tmp_dir, "host-locks")
      ws = os.path.join(tmp_dir, "ws")
      os.makedirs(ws)
      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")

      # Part A: /bin/sh forks a Python grandchild that delays exit by 0.25s on SIGTERM.
      pid_file = os.path.join(tmp_dir, "grandchild.pid")
      ready_file = os.path.join(tmp_dir, "grandchild.ready")
      done_file = os.path.join(tmp_dir, "grandchild.done")
      delayed_script = os.path.join(tmp_dir, "delayed_grandchild.py")
      with open(delayed_script, "w", encoding="utf-8") as fh:
        fh.write(
            "import os, signal, sys, time\n"
            "def _on_term(_signum, _frame):\n"
            "    time.sleep(0.25)\n"
            f"    with open({done_file!r}, 'w', encoding='utf-8') as f: f.write('done')\n"
            "    sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, _on_term)\n"
            f"with open({pid_file!r}, 'w', encoding='utf-8') as f: f.write(str(os.getpid()))\n"
            f"with open({ready_file!r}, 'w', encoding='utf-8') as f: f.write('ready')\n"
            "time.sleep(30)\n"
        )
      env = self._clean_env(host_dir)
      # Trailing '; :' guarantees /bin/sh forks Python as a grandchild instead of exec'ing in place.
      shell_cmd = f"{sys.executable} {delayed_script}; :"
      hl_proc = subprocess.Popen(
          [
              sys.executable,
              script_path,
              "--repo-root",
              ws,
              "--wait-seconds",
              "5",
              "--",
              "/bin/sh",
              "-c",
              shell_cmd,
          ],
          env=env,
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          text=True,
      )
      try:
        deadline = time.monotonic() + 5.0
        while not os.path.isfile(ready_file) and time.monotonic() < deadline:
          time.sleep(0.02)
        self.assertTrue(os.path.isfile(ready_file), "Delayed grandchild never started")
        self.assertTrue(os.path.isdir(slot_path), "slot-0.lock should be held")
        with open(pid_file, "r", encoding="utf-8") as fh:
          grandchild_pid = int(fh.read().strip())

        hl_proc.send_signal(signal.SIGTERM)
        lock_deadline = time.monotonic() + 5.0
        while os.path.exists(slot_path) and time.monotonic() < lock_deadline:
          time.sleep(0.01)
        self.assertFalse(os.path.exists(slot_path), "slot-0.lock leaked on SIGTERM")
        self.assertTrue(
            os.path.isfile(done_file),
            "slot-0.lock was released before delayed-SIGTERM grandchild finished exiting",
        )
        self.assertFalse(
            is_pid_alive(grandchild_pid),
            "Shell-forked grandchild was still alive when slot-0.lock was released",
        )
      finally:
        if hl_proc.poll() is None:
          hl_proc.kill()
        hl_proc.communicate(timeout=5)

      # Part B: /bin/sh forks a Python grandchild that ignores SIGTERM -> SIGKILL escalation kills it before return.
      ign_pid_file = os.path.join(tmp_dir, "ign_grandchild.pid")
      ign_ready_file = os.path.join(tmp_dir, "ign_grandchild.ready")
      ign_script = os.path.join(tmp_dir, "ignore_sigterm.py")
      with open(ign_script, "w", encoding="utf-8") as fh:
        fh.write(
            "import os, signal, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            f"with open({ign_pid_file!r}, 'w', encoding='utf-8') as f: f.write(str(os.getpid()))\n"
            f"with open({ign_ready_file!r}, 'w', encoding='utf-8') as f: f.write('ready')\n"
            "time.sleep(30)\n"
        )
      sh_proc = subprocess.Popen(
          ["/bin/sh", "-c", f"{sys.executable} {ign_script}; :"],
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          start_new_session=True,
      )
      try:
        deadline = time.monotonic() + 5.0
        while not os.path.isfile(ign_ready_file) and time.monotonic() < deadline:
          time.sleep(0.02)
        self.assertTrue(os.path.isfile(ign_ready_file), "Ignore-SIGTERM grandchild never started")
        with open(ign_pid_file, "r", encoding="utf-8") as fh:
          ign_grandchild_pid = int(fh.read().strip())
        self.assertNotEqual(ign_grandchild_pid, sh_proc.pid)

        terminate_child_process_group(
            sh_proc, grace_seconds=0.15, post_kill_wait_seconds=2.0
        )
        self.assertFalse(
            is_pid_alive(ign_grandchild_pid),
            "SIGTERM-ignoring grandchild survived SIGKILL escalation",
        )
      finally:
        if sh_proc.poll() is None:
          try:
            os.killpg(sh_proc.pid, signal.SIGKILL)
          except OSError:
            pass
          sh_proc.kill()
        sh_proc.communicate(timeout=5)


class TestVerifyRegressionHostLockSeparation(unittest.TestCase):
  """Slice 4 tests for run_verify_regression host lock acquisition outside execution timeout (GH-705)."""

  def _init_repo_with_state_makefile(
      self, repo: str, testing_cfg: dict
  ) -> None:
    """Initializes a hermetic git repo with canonical .workflow/state/Makefile and config."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    for git_args in (
        ("init", "-q", "-b", "main"),
        ("config", "user.name", "Test User"),
        ("config", "user.email", "test@example.com"),
        ("config", "commit.gpgsign", "false"),
    ):
      subprocess.run(
          ["git", *git_args], cwd=repo, capture_output=True, text=True, check=True
      )
    with open(os.path.join(repo, "README.md"), "w", encoding="utf-8") as fh:
      fh.write("# Temp Repo\n")
    os.makedirs(os.path.join(repo, ".workflow"), exist_ok=True)
    with open(
        os.path.join(repo, ".workflow", "config.json"), "w", encoding="utf-8"
    ) as fh:
      json.dump({"testing": testing_cfg}, fh)
    subprocess.run(
        ["git", "add", "-A"], cwd=repo, capture_output=True, text=True, check=True
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "chore: init"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    rc = WorkflowGatesScript().execute(
        args=["--repo-root", repo, "init-makefile"],
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )
    self.assertEqual(rc, 0)

  def _clean_env_patch(self, host_dir: str, **extra: str):
    """Returns a mock.patch.dict context isolating host test lock env vars."""
    env = dict(os.environ)
    env.pop("MAKEFLOW_TEST_LOCK_HELD", None)
    env.pop("MAKEFLOW_DISABLE_TEST_LOCK", None)
    env.pop("MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS", None)
    env.pop("MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS", None)
    env["WORKFLOW_HOST_LOCK_DIR"] = host_dir
    env.update(extra)
    return mock.patch.dict(os.environ, env, clear=True)

  def test_queue_wait_does_not_consume_regression_timeout_and_exports_lock_held(
      self,
  ) -> None:
    """run_verify_regression waits on testLockWaitSeconds without consuming regressionTimeoutSeconds."""
    from lib.concurrency_gate import acquire_host_test_lock
    from lib.guards.regression_gate import run_verify_regression

    with tempfile.TemporaryDirectory() as tmp_dir:
      repo = os.path.join(tmp_dir, "repo")
      host_dir = os.path.join(tmp_dir, "host-locks")
      ext_dir = os.path.join(tmp_dir, "ext")
      os.makedirs(repo)
      os.makedirs(ext_dir)
      self._init_repo_with_state_makefile(
          repo,
          {
              "serializeHostTests": True,
              "testLockWaitSeconds": 5.0,
              "regressionTimeoutSeconds": 10,
          },
      )
      marker = os.path.join(ext_dir, "held.txt")
      cmd = (
          f"{sys.executable} -c "
          f"\"import os; open({marker!r}, 'w', encoding='utf-8').write(os.environ.get('MAKEFLOW_TEST_LOCK_HELD', ''))\""
      )

      holder_ready = threading.Event()
      release_holder = threading.Event()

      def _hold_lock() -> None:
        with acquire_host_test_lock(
            workspace_path=tmp_dir,
            wait_seconds=5.0,
            env={"WORKFLOW_HOST_LOCK_DIR": host_dir},
            register_signal_trap=False,
        ):
          holder_ready.set()
          release_holder.wait(timeout=5.0)

      t = threading.Thread(target=_hold_lock)
      t.start()
      try:
        self.assertTrue(holder_ready.wait(timeout=2.0))
        # Hold the lock for 0.55s, which exceeds timeout_seconds=0.35s.
        timer = threading.Timer(0.55, release_holder.set)
        timer.start()
        try:
          with self._clean_env_patch(host_dir):
            ok, payload = run_verify_regression(
                repo,
                explicit_cmd=cmd,
                timeout_seconds=0.35,
                no_fetch=True,
            )
        finally:
          timer.cancel()
      finally:
        release_holder.set()
        t.join(timeout=5.0)

      self.assertTrue(ok, payload)
      with open(marker, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "1")
      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")
      self.assertFalse(os.path.exists(slot_path))

  def test_lock_timeout_security_error_and_release_on_command_failure(
      self,
  ) -> None:
    """run_verify_regression maps lock timeout/security errors to Vector 4 payloads and releases on failure."""
    from lib.concurrency_gate import acquire_host_test_lock
    from lib.guards.regression_gate import run_verify_regression

    with tempfile.TemporaryDirectory() as tmp_dir:
      repo = os.path.join(tmp_dir, "repo")
      host_dir = os.path.join(tmp_dir, "host-locks")
      os.makedirs(repo)
      self._init_repo_with_state_makefile(
          repo,
          {
              "serializeHostTests": True,
              "testLockWaitSeconds": 0.08,
          },
      )

      # 1. Queue wait timeout returns HOST_TEST_LOCK_TIMEOUT Vector 4 payload.
      with acquire_host_test_lock(
          workspace_path=tmp_dir,
          wait_seconds=2.0,
          env={"WORKFLOW_HOST_LOCK_DIR": host_dir},
          register_signal_trap=False,
      ):
        with self._clean_env_patch(host_dir):
          ok_to, payload_to = run_verify_regression(
              repo, explicit_cmd="true", no_fetch=True
          )
        self.assertFalse(ok_to)
        self.assertEqual(payload_to["scar_id"], "SYS-0008")
        self.assertEqual(payload_to["code"], "HOST_TEST_LOCK_TIMEOUT")
        self.assertIn(f"pid={os.getpid()}", payload_to["trigger"])

        # 2. MAKEFLOW_DISABLE_TEST_LOCK=1 bypasses the lock cleanly.
        with self._clean_env_patch(host_dir, MAKEFLOW_DISABLE_TEST_LOCK="1"):
          ok_dis, payload_dis = run_verify_regression(
              repo, explicit_cmd="true", no_fetch=True
          )
        self.assertTrue(ok_dis, payload_dis)

      # 3. Command failure releases lock slot unconditionally.
      with self._clean_env_patch(host_dir):
        ok_fail, payload_fail = run_verify_regression(
            repo, explicit_cmd="false", no_fetch=True
        )
      self.assertFalse(ok_fail)
      self.assertEqual(payload_fail["code"], "REGRESSION_SUITE_FAILED")
      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")
      self.assertFalse(os.path.exists(slot_path))

      # 4. Symlinked WORKFLOW_HOST_LOCK_DIR returns HOST_TEST_LOCK_ERROR.
      if os.name != "nt":
        real_dir = os.path.join(tmp_dir, "real-host")
        os.mkdir(real_dir, 0o700)
        sym_dir = os.path.join(tmp_dir, "sym-host")
        os.symlink(real_dir, sym_dir)
        with self._clean_env_patch(sym_dir):
          ok_sym, payload_sym = run_verify_regression(
              repo, explicit_cmd="true", no_fetch=True
          )
        self.assertFalse(ok_sym)
        self.assertEqual(payload_sym["scar_id"], "SYS-0008")
        self.assertEqual(payload_sym["code"], "HOST_TEST_LOCK_ERROR")

  def test_trial_merge_forwards_makeflow_test_lock_held_env(self) -> None:
    """run_verify_regression trial-merge path propagates MAKEFLOW_TEST_LOCK_HELD=1 to child command."""
    from lib.guards.regression_gate import run_verify_regression

    with tempfile.TemporaryDirectory() as tmp_dir:
      bare = os.path.join(tmp_dir, "origin.git")
      seed = os.path.join(tmp_dir, "seed")
      work = os.path.join(tmp_dir, "work")
      host_dir = os.path.join(tmp_dir, "host-locks")
      ext_dir = os.path.join(tmp_dir, "ext")
      os.makedirs(ext_dir)
      subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
      subprocess.run(["git", "clone", "-q", bare, seed], check=True)
      for git_args in (
          ("config", "user.name", "Test User"),
          ("config", "user.email", "test@example.com"),
          ("config", "commit.gpgsign", "false"),
      ):
        subprocess.run(["git", *git_args], cwd=seed, check=True)
      with open(os.path.join(seed, "app.txt"), "w", encoding="utf-8") as fh:
        fh.write("v1\n")
      subprocess.run(["git", "add", "-A"], cwd=seed, check=True)
      subprocess.run(["git", "commit", "-q", "-m", "chore: seed"], cwd=seed, check=True)
      subprocess.run(["git", "push", "-q", "-u", "origin", "main"], cwd=seed, check=True)

      # Clone working repo on a feature branch with 1 ahead commit so FF skips and trial-merge runs.
      subprocess.run(["git", "clone", "-q", bare, work], check=True)
      for git_args in (
          ("config", "user.name", "Test User"),
          ("config", "user.email", "test@example.com"),
          ("config", "commit.gpgsign", "false"),
          ("checkout", "-q", "-b", "feat/705-tm"),
      ):
        subprocess.run(["git", *git_args], cwd=work, check=True)
      with open(os.path.join(work, "feat.txt"), "w", encoding="utf-8") as fh:
        fh.write("feature\n")
      subprocess.run(["git", "add", "-A"], cwd=work, check=True)
      subprocess.run(["git", "commit", "-q", "-m", "feat: local"], cwd=work, check=True)

      # Advance origin/main with a disjoint commit.
      with open(os.path.join(seed, "upstream.txt"), "w", encoding="utf-8") as fh:
        fh.write("upstream\n")
      subprocess.run(["git", "add", "-A"], cwd=seed, check=True)
      subprocess.run(["git", "commit", "-q", "-m", "feat: upstream"], cwd=seed, check=True)
      subprocess.run(["git", "push", "-q", "origin", "main"], cwd=seed, check=True)

      from lib.gates.workflow_gates import WorkflowGatesScript

      rc = WorkflowGatesScript().execute(
          args=["--repo-root", work, "init-makefile"],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)

      marker = os.path.join(ext_dir, "tm_held.txt")
      cmd = (
          f"{sys.executable} -c "
          f"\"import os; open({marker!r}, 'w', encoding='utf-8').write(os.environ.get('MAKEFLOW_TEST_LOCK_HELD', ''))\""
      )
      with self._clean_env_patch(host_dir):
        ok, receipt = run_verify_regression(work, explicit_cmd=cmd)
      self.assertTrue(ok, receipt)
      self.assertIs(receipt.get("trial_merge_verified"), True)
      with open(marker, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "1")

      # NBO-1: When untracked .workflow/config.json sets serializeHostTests=false,
      # detached trial-merge child receives MAKEFLOW_DISABLE_TEST_LOCK=1.
      os.makedirs(os.path.join(work, ".workflow"), exist_ok=True)
      with open(
          os.path.join(work, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"testing": {"serializeHostTests": False}}, fh)
      dis_marker = os.path.join(ext_dir, "tm_disabled.txt")
      dis_cmd = (
          f"{sys.executable} -c "
          f"\"import os; open({dis_marker!r}, 'w', encoding='utf-8').write(os.environ.get('MAKEFLOW_DISABLE_TEST_LOCK', ''))\""
      )
      with self._clean_env_patch(host_dir):
        ok_dis, rec_dis = run_verify_regression(work, explicit_cmd=dis_cmd)
      self.assertTrue(ok_dis, rec_dis)
      with open(dis_marker, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "1")

  def test_child_permission_error_isolated_and_sigint_kills_child_before_lock_release(
      self,
  ) -> None:
    """BLOCKER-2 & BLOCKER-3: Isolates body PermissionError and terminates child before lock release on SIGINT."""
    from lib.concurrency_gate import is_pid_alive
    from lib.guards.regression_gate import run_verify_regression

    with tempfile.TemporaryDirectory() as tmp_dir:
      repo = os.path.join(tmp_dir, "repo")
      host_dir = os.path.join(tmp_dir, "host-locks")
      ext_dir = os.path.join(tmp_dir, "ext")
      os.makedirs(repo)
      os.makedirs(ext_dir)
      self._init_repo_with_state_makefile(
          repo, {"serializeHostTests": True, "testLockWaitSeconds": 5.0}
      )

      # BLOCKER-2: PermissionError raised by _run_regression_shell is NOT caught as HOST_TEST_LOCK_ERROR.
      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")
      with self._clean_env_patch(host_dir):
        with mock.patch(
            "lib.guards.regression_gate._run_regression_shell",
            side_effect=PermissionError("child worktree denied"),
        ):
          with self.assertRaises(PermissionError) as perm_ctx:
            run_verify_regression(repo, explicit_cmd="true", no_fetch=True)
      self.assertIn("child worktree denied", str(perm_ctx.exception))
      self.assertFalse(os.path.exists(slot_path))

      # BLOCKER-3: SIGINT during run_verify_regression kills child BEFORE releasing slot-0.lock.
      if os.name != "nt":
        child_pid_file = os.path.join(ext_dir, "reg_child.pid")
        ready_file = os.path.join(ext_dir, "reg_child.ready")
        child_script = os.path.join(ext_dir, "reg_sleeper.py")
        with open(child_script, "w", encoding="utf-8") as fh:
          fh.write(
              "import os, signal, time\n"
              "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
              f"with open({child_pid_file!r}, 'w', encoding='utf-8') as f: f.write(str(os.getpid()))\n"
              f"with open({ready_file!r}, 'w', encoding='utf-8') as f: f.write('ready')\n"
              "time.sleep(30)\n"
          )
        driver = os.path.join(ext_dir, "run_vr.py")
        with open(driver, "w", encoding="utf-8") as fh:
          fh.write(
              "import sys\n"
              f"sys.path.insert(0, {_REPO_ROOT!r})\n"
              "from lib.guards.regression_gate import run_verify_regression\n"
              f"run_verify_regression({repo!r}, explicit_cmd={f'{sys.executable} {child_script}'!r}, no_fetch=True)\n"
          )
        env = dict(os.environ)
        env.pop("MAKEFLOW_TEST_LOCK_HELD", None)
        env.pop("MAKEFLOW_DISABLE_TEST_LOCK", None)
        env.pop("MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS", None)
        env.pop("MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS", None)
        env["WORKFLOW_HOST_LOCK_DIR"] = host_dir
        vr_proc = subprocess.Popen(
            [sys.executable, driver],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
          deadline = time.monotonic() + 5.0
          while not os.path.isfile(ready_file) and time.monotonic() < deadline:
            time.sleep(0.02)
          self.assertTrue(os.path.isfile(ready_file), "Regression child never started")
          self.assertTrue(os.path.isdir(slot_path), "slot-0.lock should be held")
          with open(child_pid_file, "r", encoding="utf-8") as fh:
            child_pid = int(fh.read().strip())

          vr_proc.send_signal(signal.SIGINT)
          # Wait until slot-0.lock disappears, then IMMEDIATELY verify child is already dead.
          lock_deadline = time.monotonic() + 5.0
          while os.path.exists(slot_path) and time.monotonic() < lock_deadline:
            time.sleep(0.01)
          self.assertFalse(os.path.exists(slot_path), "slot-0.lock leaked on SIGINT")
          self.assertFalse(
              is_pid_alive(child_pid),
              "Child process was still alive when slot-0.lock was released on SIGINT",
          )
        finally:
          if vr_proc.poll() is None:
            vr_proc.kill()
          vr_proc.communicate(timeout=5)

  def test_verify_regression_sigint_holds_slot_until_delayed_shell_grandchild_exits(
      self,
  ) -> None:
    """run_verify_regression holds slot-0.lock until a shell-forked grandchild delaying SIGTERM exits (GH-846)."""
    if os.name == "nt":
      self.skipTest("POSIX process-group test")

    from lib.concurrency_gate import is_pid_alive
    from lib.guards.regression_gate import _terminate_process_tree

    # Unit check: _terminate_process_tree delegates to full process-group teardown with SIGTERM -> SIGKILL -> ESRCH.
    class _FakeProc:
      def __init__(self, pid: int) -> None:
        self.pid = pid
        self.returncode: Any = None

      def poll(self) -> Any:
        return self.returncode

      def terminate(self) -> None:
        self.returncode = -signal.SIGTERM

      def kill(self) -> None:
        self.returncode = -signal.SIGKILL

      def wait(self, timeout: float = 0.0) -> Any:
        return self.returncode

    seen_sigs: list = []
    esrch_polls = {"count": 0}
    fake_proc = _FakeProc(pid=6161)

    def _fake_killpg(pgid: int, sig: int) -> None:
      seen_sigs.append((pgid, sig))
      if sig == signal.SIGTERM:
        fake_proc.returncode = -signal.SIGTERM
      elif sig == 0:
        esrch_polls["count"] += 1
        if esrch_polls["count"] >= 2:
          raise ProcessLookupError()

    with mock.patch("lib.host_lock.os.name", "posix"), mock.patch(
        "lib.host_lock.os.killpg", create=True, side_effect=_fake_killpg
    ), mock.patch("lib.host_lock.time.sleep"):
      _terminate_process_tree(fake_proc)  # type: ignore[arg-type]
    self.assertIn((6161, signal.SIGTERM), seen_sigs)
    self.assertNotIn((6161, signal.SIGKILL), seen_sigs)
    self.assertGreaterEqual(esrch_polls["count"], 2)

    # Real POSIX integration check: /bin/sh forks Python grandchild that delays exit 0.25s on SIGTERM.
    with tempfile.TemporaryDirectory() as tmp_dir:
      repo = os.path.join(tmp_dir, "repo")
      host_dir = os.path.join(tmp_dir, "host-locks")
      ext_dir = os.path.join(tmp_dir, "ext")
      os.makedirs(repo)
      os.makedirs(ext_dir)
      self._init_repo_with_state_makefile(
          repo, {"serializeHostTests": True, "testLockWaitSeconds": 5.0}
      )
      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")

      child_pid_file = os.path.join(ext_dir, "delayed_reg.pid")
      ready_file = os.path.join(ext_dir, "delayed_reg.ready")
      done_file = os.path.join(ext_dir, "delayed_reg.done")
      child_script = os.path.join(ext_dir, "delayed_reg_child.py")
      with open(child_script, "w", encoding="utf-8") as fh:
        fh.write(
            "import os, signal, sys, time\n"
            "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
            "def _on_term(_signum, _frame):\n"
            "    time.sleep(0.25)\n"
            f"    with open({done_file!r}, 'w', encoding='utf-8') as f: f.write('done')\n"
            "    sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, _on_term)\n"
            f"with open({child_pid_file!r}, 'w', encoding='utf-8') as f: f.write(str(os.getpid()))\n"
            f"with open({ready_file!r}, 'w', encoding='utf-8') as f: f.write('ready')\n"
            "time.sleep(30)\n"
        )
      # Trailing '; :' forces /bin/sh to fork Python as a grandchild rather than exec'ing in place.
      explicit_cmd = f"{sys.executable} {child_script}; :"
      driver = os.path.join(ext_dir, "run_vr_delayed.py")
      with open(driver, "w", encoding="utf-8") as fh:
        fh.write(
            "import sys\n"
            f"sys.path.insert(0, {_REPO_ROOT!r})\n"
            "from lib.guards.regression_gate import run_verify_regression\n"
            f"run_verify_regression({repo!r}, explicit_cmd={explicit_cmd!r}, no_fetch=True)\n"
        )
      env = dict(os.environ)
      env.pop("MAKEFLOW_TEST_LOCK_HELD", None)
      env.pop("MAKEFLOW_DISABLE_TEST_LOCK", None)
      env.pop("MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS", None)
      env.pop("MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS", None)
      env["WORKFLOW_HOST_LOCK_DIR"] = host_dir
      vr_proc = subprocess.Popen(
          [sys.executable, driver],
          env=env,
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          text=True,
      )
      try:
        deadline = time.monotonic() + 5.0
        while not os.path.isfile(ready_file) and time.monotonic() < deadline:
          time.sleep(0.02)
        self.assertTrue(os.path.isfile(ready_file), "Delayed regression grandchild never started")
        self.assertTrue(os.path.isdir(slot_path), "slot-0.lock should be held")
        with open(child_pid_file, "r", encoding="utf-8") as fh:
          grandchild_pid = int(fh.read().strip())

        vr_proc.send_signal(signal.SIGINT)
        lock_deadline = time.monotonic() + 5.0
        while os.path.exists(slot_path) and time.monotonic() < lock_deadline:
          time.sleep(0.01)
        self.assertFalse(os.path.exists(slot_path), "slot-0.lock leaked on SIGINT")
        self.assertTrue(
            os.path.isfile(done_file),
            "slot-0.lock was released before delayed-SIGTERM regression grandchild exited",
        )
        self.assertFalse(
            is_pid_alive(grandchild_pid),
            "Regression grandchild was still alive when slot-0.lock was released on SIGINT",
        )
      finally:
        if vr_proc.poll() is None:
          vr_proc.kill()
        vr_proc.communicate(timeout=5)


class TestHostTestLockConfigAndEnvHelpers(unittest.TestCase):
  """Tests shared host-lock config extraction and child env helpers (GH-834)."""

  def test_extract_host_test_lock_settings_handles_defaults_and_edge_cases(
      self,
  ) -> None:
    """extract_host_test_lock_settings parses valid values and rejects invalid inputs."""
    from lib.concurrency_gate import (
        DEFAULT_TEST_LOCK_WAIT_SECONDS,
        extract_host_test_lock_settings,
    )

    self.assertEqual(
        extract_host_test_lock_settings(None),
        (True, DEFAULT_TEST_LOCK_WAIT_SECONDS),
    )
    self.assertEqual(
        extract_host_test_lock_settings({}),
        (True, DEFAULT_TEST_LOCK_WAIT_SECONDS),
    )
    self.assertEqual(
        extract_host_test_lock_settings(
            {"serializeHostTests": False, "testLockWaitSeconds": 45}
        ),
        (False, 45.0),
    )
    self.assertEqual(
        extract_host_test_lock_settings(
            {"serializeHostTests": True, "testLockWaitSeconds": 0}
        ),
        (True, 0.0),
    )
    self.assertEqual(
        extract_host_test_lock_settings(
            {"serializeHostTests": "yes", "testLockWaitSeconds": True}
        ),
        (True, DEFAULT_TEST_LOCK_WAIT_SECONDS),
    )
    self.assertEqual(
        extract_host_test_lock_settings(
            {"serializeHostTests": False, "testLockWaitSeconds": -5}
        ),
        (False, DEFAULT_TEST_LOCK_WAIT_SECONDS),
    )
    self.assertEqual(
        extract_host_test_lock_settings(
            {"serializeHostTests": True, "testLockWaitSeconds": float("inf")}
        ),
        (True, DEFAULT_TEST_LOCK_WAIT_SECONDS),
    )

  def test_build_host_test_lock_child_env_handles_lease_disabled_and_held(
      self,
  ) -> None:
    """build_host_test_lock_child_env propagates HELD or DISABLE markers cleanly."""
    from lib.concurrency_gate import (
        HOST_TEST_LOCK_DISABLE_ENV_VAR,
        HOST_TEST_LOCK_HELD_ENV_VAR,
        build_host_test_lock_child_env,
    )

    fake_lease = object()
    self.assertEqual(
        build_host_test_lock_child_env(fake_lease, True, env={}),
        {HOST_TEST_LOCK_HELD_ENV_VAR: "1"},
    )
    self.assertEqual(
        build_host_test_lock_child_env(None, False, env={}),
        {HOST_TEST_LOCK_DISABLE_ENV_VAR: "1"},
    )
    self.assertIsNone(
        build_host_test_lock_child_env(
            None, False, env={HOST_TEST_LOCK_HELD_ENV_VAR: "1"}
        )
    )
    self.assertIsNone(
        build_host_test_lock_child_env(None, True, env={})
    )


class TestTrialMergeHostLock(unittest.TestCase):
  """Tests Target 75 run_trial_merge_verification() host make-test locking (GH-834)."""

  def _clean_env_patch(
      self, host_lock_dir: str, **extra: str
  ) -> Any:
    """Returns mock.patch.dict scrubbing host lock markers and setting lock dir."""
    env = dict(os.environ)
    for key in (
        "MAKEFLOW_TEST_LOCK_HELD",
        "MAKEFLOW_DISABLE_TEST_LOCK",
        "MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS",
        "MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS",
    ):
      env.pop(key, None)
    env["WORKFLOW_HOST_LOCK_DIR"] = host_lock_dir
    env.update(extra)
    return mock.patch.dict(os.environ, env, clear=True)

  def _init_behind_clean_repo(
      self, tmp_dir: str, testing_cfg: Dict[str, Any]
  ) -> str:
    """Creates a local bare origin and a BEHIND_CLEAN feature clone with config."""
    bare = os.path.join(tmp_dir, "origin.git")
    seed = os.path.join(tmp_dir, "seed")
    work = os.path.join(tmp_dir, "work")
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", bare], check=True
    )
    subprocess.run(["git", "clone", "-q", bare, seed], check=True)
    for git_args in (
        ("config", "user.name", "Test User"),
        ("config", "user.email", "test@example.com"),
        ("config", "commit.gpgsign", "false"),
    ):
      subprocess.run(["git", *git_args], cwd=seed, check=True)
    with open(os.path.join(seed, "app.txt"), "w", encoding="utf-8") as fh:
      fh.write("v1\n")
    subprocess.run(["git", "add", "-A"], cwd=seed, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "chore: seed"], cwd=seed, check=True
    )
    subprocess.run(
        ["git", "push", "-q", "-u", "origin", "main"], cwd=seed, check=True
    )

    subprocess.run(["git", "clone", "-q", bare, work], check=True)
    for git_args in (
        ("config", "user.name", "Test User"),
        ("config", "user.email", "test@example.com"),
        ("config", "commit.gpgsign", "false"),
        ("checkout", "-q", "-b", "feat/834-tm"),
    ):
      subprocess.run(["git", *git_args], cwd=work, check=True)
    with open(os.path.join(work, "feat.txt"), "w", encoding="utf-8") as fh:
      fh.write("feature\n")
    subprocess.run(["git", "add", "-A"], cwd=work, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "feat: local"], cwd=work, check=True
    )

    with open(os.path.join(seed, "upstream.txt"), "w", encoding="utf-8") as fh:
      fh.write("upstream\n")
    subprocess.run(["git", "add", "-A"], cwd=seed, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "feat: upstream"], cwd=seed, check=True
    )
    subprocess.run(["git", "push", "-q", "origin", "main"], cwd=seed, check=True)
    subprocess.run(["git", "fetch", "-q", "origin", "main"], cwd=work, check=True)

    os.makedirs(os.path.join(work, ".workflow"), exist_ok=True)
    with open(
        os.path.join(work, ".workflow", "config.json"), "w", encoding="utf-8"
    ) as fh:
      json.dump({"testing": testing_cfg}, fh)
    return work

  def test_trial_merge_queue_wait_outside_timeout_and_propagates_lock_env(
      self,
  ) -> None:
    """run_trial_merge_verification acquires make-test lock outside eff_timeout and exports env."""
    from lib.concurrency_gate import acquire_host_test_lock
    from lib.gates.trial_merge import run_trial_merge_verification

    with tempfile.TemporaryDirectory() as tmp_dir:
      host_dir = os.path.join(tmp_dir, "host-locks")
      ext_dir = os.path.join(tmp_dir, "ext")
      os.makedirs(ext_dir)
      work = self._init_behind_clean_repo(
          tmp_dir,
          {
              "serializeHostTests": True,
              "testLockWaitSeconds": 5.0,
              "regressionTimeoutSeconds": 10,
          },
      )
      marker = os.path.join(ext_dir, "tm_held.txt")
      cmd = (
          f"{sys.executable} -c "
          f"\"import os; open({marker!r}, 'w', encoding='utf-8').write(os.environ.get('MAKEFLOW_TEST_LOCK_HELD', ''))\""
      )

      holder_ready = threading.Event()
      release_holder = threading.Event()

      def _hold_lock() -> None:
        with acquire_host_test_lock(
            workspace_path=tmp_dir,
            wait_seconds=5.0,
            env={"WORKFLOW_HOST_LOCK_DIR": host_dir},
            register_signal_trap=False,
        ):
          holder_ready.set()
          release_holder.wait(timeout=5.0)

      t = threading.Thread(target=_hold_lock)
      t.start()
      try:
        self.assertTrue(holder_ready.wait(timeout=2.0))
        timer = threading.Timer(0.55, release_holder.set)
        timer.start()
        try:
          with self._clean_env_patch(host_dir):
            decision = run_trial_merge_verification(
                work,
                explicit_cmd=cmd,
                timeout_seconds=0.35,
                no_fetch=True,
            )
        finally:
          timer.cancel()
      finally:
        release_holder.set()
        t.join(timeout=5.0)

      self.assertTrue(decision.ok, decision.failure)
      self.assertEqual(decision.status, "PASSED")
      with open(marker, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "1")
      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")
      self.assertFalse(os.path.exists(slot_path))

      # When untracked .workflow/config.json disables serializeHostTests,
      # detached worktree child receives MAKEFLOW_DISABLE_TEST_LOCK=1.
      with open(
          os.path.join(work, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"testing": {"serializeHostTests": False}}, fh)
      dis_marker = os.path.join(ext_dir, "tm_disabled.txt")
      dis_cmd = (
          f"{sys.executable} -c "
          f"\"import os; open({dis_marker!r}, 'w', encoding='utf-8').write(os.environ.get('MAKEFLOW_DISABLE_TEST_LOCK', ''))\""
      )
      with self._clean_env_patch(host_dir):
        dec_dis = run_trial_merge_verification(
            work, explicit_cmd=dis_cmd, no_fetch=True
        )
      self.assertTrue(dec_dis.ok, dec_dis.failure)
      with open(dis_marker, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "1")

  def test_trial_merge_lock_timeout_security_error_and_release_on_failure(
      self,
  ) -> None:
    """run_trial_merge_verification maps lock timeout/security errors to GateFailure and releases on failure."""
    from lib.concurrency_gate import acquire_host_test_lock
    from lib.gates.trial_merge import (
        DEFAULT_TRIAL_MERGE_RECEIPT_REL,
        run_trial_merge_verification,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      host_dir = os.path.join(tmp_dir, "host-locks")
      work = self._init_behind_clean_repo(
          tmp_dir,
          {
              "serializeHostTests": True,
              "testLockWaitSeconds": 0.08,
          },
      )
      receipt_path = os.path.join(work, DEFAULT_TRIAL_MERGE_RECEIPT_REL)
      os.makedirs(os.path.dirname(receipt_path), exist_ok=True)
      with open(receipt_path, "w", encoding="utf-8") as fh:
        json.dump({"stale": True}, fh)

      # 1. Queue wait timeout fails closed as HOST_TEST_LOCK_TIMEOUT and unlinks stale receipt.
      with acquire_host_test_lock(
          workspace_path=tmp_dir,
          wait_seconds=2.0,
          env={"WORKFLOW_HOST_LOCK_DIR": host_dir},
          register_signal_trap=False,
      ):
        with self._clean_env_patch(host_dir):
          dec_to = run_trial_merge_verification(
              work, explicit_cmd="true", no_fetch=True
          )
        self.assertFalse(dec_to.ok)
        self.assertEqual(dec_to.status, "HOST_TEST_LOCK_TIMEOUT")
        self.assertEqual(dec_to.exit_code, 124)
        self.assertIsNotNone(dec_to.failure)
        self.assertEqual(dec_to.failure.scar_id, "SYS-0008")
        self.assertEqual(dec_to.failure.code, "HOST_TEST_LOCK_TIMEOUT")
        self.assertIn(f"pid={os.getpid()}", dec_to.failure.trigger)
        self.assertFalse(os.path.exists(receipt_path))

        # 2. MAKEFLOW_DISABLE_TEST_LOCK=1 bypasses the lock cleanly.
        with self._clean_env_patch(host_dir, MAKEFLOW_DISABLE_TEST_LOCK="1"):
          dec_dis = run_trial_merge_verification(
              work, explicit_cmd="true", no_fetch=True
          )
        self.assertTrue(dec_dis.ok, dec_dis.failure)

      # 3. Command failure releases lock slot unconditionally.
      with self._clean_env_patch(host_dir):
        dec_fail = run_trial_merge_verification(
            work, explicit_cmd="false", no_fetch=True
        )
      self.assertFalse(dec_fail.ok)
      self.assertEqual(dec_fail.status, "SEMANTIC_CONFLICT")
      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")
      self.assertFalse(os.path.exists(slot_path))

      # 4. Symlinked WORKFLOW_HOST_LOCK_DIR fails closed as HOST_TEST_LOCK_ERROR.
      if os.name != "nt":
        with open(receipt_path, "w", encoding="utf-8") as fh:
          json.dump({"stale": True}, fh)
        real_dir = os.path.join(tmp_dir, "real-host")
        os.mkdir(real_dir, 0o700)
        sym_dir = os.path.join(tmp_dir, "sym-host")
        os.symlink(real_dir, sym_dir)
        with self._clean_env_patch(sym_dir):
          dec_sym = run_trial_merge_verification(
              work, explicit_cmd="true", no_fetch=True
          )
        self.assertFalse(dec_sym.ok)
        self.assertEqual(dec_sym.status, "HOST_TEST_LOCK_ERROR")
        self.assertIsNotNone(dec_sym.failure)
        self.assertEqual(dec_sym.failure.scar_id, "SYS-0008")
        self.assertEqual(dec_sym.failure.code, "HOST_TEST_LOCK_ERROR")
        self.assertFalse(os.path.exists(receipt_path))

  def test_trial_merge_body_permission_error_isolated_and_sigint_order(
      self,
  ) -> None:
    """Isolates body PermissionError and kills child before releasing slot-0.lock on SIGINT."""
    from lib.concurrency_gate import is_pid_alive
    from lib.gates.trial_merge import (
        load_trial_merge_receipt,
        run_trial_merge_verification,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      host_dir = os.path.join(tmp_dir, "host-locks")
      ext_dir = os.path.join(tmp_dir, "ext")
      os.makedirs(ext_dir)
      work = self._init_behind_clean_repo(
          tmp_dir,
          {"serializeHostTests": True, "testLockWaitSeconds": 5.0},
      )

      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")
      with self._clean_env_patch(host_dir):
        with mock.patch(
            "lib.gates.trial_merge._execute_detached_trial_merge_worktree",
            side_effect=PermissionError("worktree chmod denied"),
        ):
          with self.assertRaises(PermissionError) as perm_ctx:
            run_trial_merge_verification(
                work, explicit_cmd="true", no_fetch=True
            )
      self.assertIn("worktree chmod denied", str(perm_ctx.exception))
      self.assertFalse(os.path.exists(slot_path))

      if os.name != "nt":
        child_pid_file = os.path.join(ext_dir, "tm_child.pid")
        ready_file = os.path.join(ext_dir, "tm_child.ready")
        child_script = os.path.join(ext_dir, "tm_sleeper.py")
        with open(child_script, "w", encoding="utf-8") as fh:
          fh.write(
              "import os, signal, time\n"
              "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
              f"with open({child_pid_file!r}, 'w', encoding='utf-8') as f: f.write(str(os.getpid()))\n"
              f"with open({ready_file!r}, 'w', encoding='utf-8') as f: f.write('ready')\n"
              "time.sleep(30)\n"
          )
        driver = os.path.join(ext_dir, "run_tm.py")
        with open(driver, "w", encoding="utf-8") as fh:
          fh.write(
              "import sys\n"
              f"sys.path.insert(0, {_REPO_ROOT!r})\n"
              "from lib.gates.trial_merge import run_trial_merge_verification\n"
              f"run_trial_merge_verification({work!r}, explicit_cmd={f'{sys.executable} {child_script}'!r}, no_fetch=True)\n"
          )
        env = dict(os.environ)
        env.pop("MAKEFLOW_TEST_LOCK_HELD", None)
        env.pop("MAKEFLOW_DISABLE_TEST_LOCK", None)
        env.pop("MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS", None)
        env.pop("MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS", None)
        env["WORKFLOW_HOST_LOCK_DIR"] = host_dir
        tm_proc = subprocess.Popen(
            [sys.executable, driver],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
          deadline = time.monotonic() + 5.0
          while not os.path.isfile(ready_file) and time.monotonic() < deadline:
            time.sleep(0.02)
          self.assertTrue(os.path.isfile(ready_file), "Trial-merge child never started")
          self.assertTrue(os.path.isdir(slot_path), "slot-0.lock should be held")
          with open(child_pid_file, "r", encoding="utf-8") as fh:
            child_pid = int(fh.read().strip())

          tm_proc.send_signal(signal.SIGINT)
          lock_deadline = time.monotonic() + 5.0
          while os.path.exists(slot_path) and time.monotonic() < lock_deadline:
            time.sleep(0.01)
          self.assertFalse(os.path.exists(slot_path), "slot-0.lock leaked on SIGINT")
          self.assertFalse(
              is_pid_alive(child_pid),
              "Trial-merge child survived past slot-0.lock release on SIGINT",
          )
          self.assertIsNone(load_trial_merge_receipt(work))
          wt_list = subprocess.run(
              ["git", "worktree", "list", "--porcelain"],
              cwd=work,
              capture_output=True,
              text=True,
              check=True,
          )
          wt_paths = [
              os.path.realpath(line.split(" ", 1)[1].strip())
              for line in wt_list.stdout.splitlines()
              if line.startswith("worktree ")
          ]
          self.assertEqual(wt_paths, [os.path.realpath(work)])
          tm_proc.communicate(timeout=5)
        finally:
          if tm_proc.poll() is None:
            tm_proc.kill()
            tm_proc.communicate(timeout=5)

  def test_trial_merge_sigint_holds_slot_until_delayed_shell_grandchild_exits(
      self,
  ) -> None:
    """run_trial_merge_verification holds slot-0.lock until a shell-forked grandchild delaying SIGTERM exits (GH-846)."""
    if os.name == "nt":
      self.skipTest("POSIX process-group test")

    from lib.concurrency_gate import is_pid_alive
    from lib.gates.trial_merge import (
        load_trial_merge_receipt,
        run_trial_merge_verification,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      host_dir = os.path.join(tmp_dir, "host-locks")
      ext_dir = os.path.join(tmp_dir, "ext")
      os.makedirs(ext_dir)
      work = self._init_behind_clean_repo(
          tmp_dir,
          {"serializeHostTests": True, "testLockWaitSeconds": 5.0},
      )
      slot_path = os.path.join(host_dir, "pools", "make-test", "slot-0.lock")

      child_pid_file = os.path.join(ext_dir, "delayed_tm.pid")
      ready_file = os.path.join(ext_dir, "delayed_tm.ready")
      done_file = os.path.join(ext_dir, "delayed_tm.done")
      child_script = os.path.join(ext_dir, "delayed_tm_child.py")
      with open(child_script, "w", encoding="utf-8") as fh:
        fh.write(
            "import os, signal, sys, time\n"
            "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
            "def _on_term(_signum, _frame):\n"
            "    time.sleep(0.25)\n"
            f"    with open({done_file!r}, 'w', encoding='utf-8') as f: f.write('done')\n"
            "    sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, _on_term)\n"
            f"with open({child_pid_file!r}, 'w', encoding='utf-8') as f: f.write(str(os.getpid()))\n"
            f"with open({ready_file!r}, 'w', encoding='utf-8') as f: f.write('ready')\n"
            "time.sleep(30)\n"
        )
      explicit_cmd = f"{sys.executable} {child_script}; :"
      driver = os.path.join(ext_dir, "run_tm_delayed.py")
      with open(driver, "w", encoding="utf-8") as fh:
        fh.write(
            "import sys\n"
            f"sys.path.insert(0, {_REPO_ROOT!r})\n"
            "from lib.gates.trial_merge import run_trial_merge_verification\n"
            f"run_trial_merge_verification({work!r}, explicit_cmd={explicit_cmd!r}, no_fetch=True)\n"
        )
      env = dict(os.environ)
      env.pop("MAKEFLOW_TEST_LOCK_HELD", None)
      env.pop("MAKEFLOW_DISABLE_TEST_LOCK", None)
      env.pop("MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS", None)
      env.pop("MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS", None)
      env["WORKFLOW_HOST_LOCK_DIR"] = host_dir
      tm_proc = subprocess.Popen(
          [sys.executable, driver],
          env=env,
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          text=True,
      )
      try:
        deadline = time.monotonic() + 5.0
        while not os.path.isfile(ready_file) and time.monotonic() < deadline:
          time.sleep(0.02)
        self.assertTrue(os.path.isfile(ready_file), "Delayed trial-merge grandchild never started")
        self.assertTrue(os.path.isdir(slot_path), "slot-0.lock should be held")
        with open(child_pid_file, "r", encoding="utf-8") as fh:
          grandchild_pid = int(fh.read().strip())

        tm_proc.send_signal(signal.SIGINT)
        lock_deadline = time.monotonic() + 5.0
        while os.path.exists(slot_path) and time.monotonic() < lock_deadline:
          time.sleep(0.01)
        self.assertFalse(os.path.exists(slot_path), "slot-0.lock leaked on SIGINT")
        self.assertTrue(
            os.path.isfile(done_file),
            "slot-0.lock was released before delayed-SIGTERM trial-merge grandchild exited",
        )
        self.assertFalse(
            is_pid_alive(grandchild_pid),
            "Trial-merge grandchild was still alive when slot-0.lock was released on SIGINT",
        )
        self.assertIsNone(load_trial_merge_receipt(work))
      finally:
        if tm_proc.poll() is None:
          tm_proc.kill()
        tm_proc.communicate(timeout=5)


if __name__ == "__main__":
  unittest.main()

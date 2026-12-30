#!/usr/bin/env python3
"""Hermetic unit and boundary tests for the stdlib parallel test runner (GH-548)."""

import io
import json
import math
import os
from pathlib import Path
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

from lib.test_runner import (  # noqa: E402
    ModuleResult,
    ParallelTestRunner,
    RunnerConfig,
    RunTestsScript,
    ShardSpec,
    build_module_command,
    discover_test_modules,
    format_timings_report,
    parse_shard,
    resolve_jobs,
    select_shard_modules,
)


def _write_text(path: Path, content: str) -> None:
  """Writes UTF-8 text to path, creating parent directories."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(content, encoding="utf-8")


class TestParallelRunnerPurePipeline(unittest.TestCase):
  """Tests pure argument parsing, discovery, sharding, and formatting seams (GH-548)."""

  def test_resolve_jobs_handles_auto_positive_ints_and_rejects_invalid_values(
      self,
  ) -> None:
    """resolve_jobs maps auto to min(detect_available_cpus(), 8), accepts positive ints, and rejects invalid values."""
    with mock.patch("lib.test_runner.detect_available_cpus", return_value=16):
      self.assertEqual(resolve_jobs("auto"), 8)
    with mock.patch("lib.test_runner.detect_available_cpus", return_value=4):
      self.assertEqual(resolve_jobs("AUTO"), 4)
    with mock.patch("lib.test_runner.detect_available_cpus", return_value=1):
      self.assertEqual(resolve_jobs("auto"), 1)

    self.assertEqual(resolve_jobs("1"), 1)
    self.assertEqual(resolve_jobs("6"), 6)
    self.assertEqual(resolve_jobs(3), 3)

    for invalid in (0, -1, True, False, "", "0", "-3", "1.5", "fast", "4\n"):
      with self.subTest(invalid=invalid):
        with self.assertRaises(ValueError):
          resolve_jobs(invalid)

  def test_parse_shard_validates_bounds_and_rejects_trailing_newlines(
      self,
  ) -> None:
    """parse_shard parses strict i/N specifications with 1 <= i <= N."""
    self.assertEqual(parse_shard("1/1"), ShardSpec(index=1, total=1))
    self.assertEqual(parse_shard("2/4"), ShardSpec(index=2, total=4))
    self.assertEqual(parse_shard("4/4"), ShardSpec(index=4, total=4))

    for invalid in ("", "0/2", "3/2", "1/0", "-1/2", "1/2/3", "a/b", "1/2\n"):
      with self.subTest(invalid=invalid):
        with self.assertRaises(ValueError):
          parse_shard(invalid)

  def test_discover_test_modules_sorts_by_size_descending_with_zero_default_exclusions(
      self,
  ) -> None:
    """discover_test_modules orders largest first with path tie-break and excludes nothing by default."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(tests_dir / "test_small.py", "a" * 20)
      _write_text(tests_dir / "test_large.py", "b" * 400)
      _write_text(tests_dir / "test_tie_b.py", "c" * 100)
      _write_text(tests_dir / "test_tie_a.py", "d" * 100)
      _write_text(tests_dir / "test_static_analysis.py", "e" * 50)
      _write_text(tests_dir / "helper_module.py", "x" * 900)
      _write_text(tests_dir / "__pycache__" / "test_cached.py", "y" * 900)
      _write_text(tests_dir / ".hidden" / "test_secret.py", "z" * 900)

      discovered = discover_test_modules(tests_dir)
      self.assertEqual(
          [path.name for path in discovered],
          [
              "test_large.py",
              "test_tie_a.py",
              "test_tie_b.py",
              "test_static_analysis.py",
              "test_small.py",
          ],
      )

  def test_discover_test_modules_applies_exact_stem_and_glob_exclusions(
      self,
  ) -> None:
    """discover_test_modules supports filename, stem, and glob --exclude filters."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      for name in (
          "test_alpha.py",
          "test_beta.py",
          "test_gamma_one.py",
          "test_gamma_two.py",
          "test_static_analysis.py",
      ):
        _write_text(tests_dir / name, "# test\n")

      filtered = discover_test_modules(
          tests_dir,
          excludes=("test_static_analysis.py", "test_beta", "test_gamma_*.py"),
      )
      self.assertEqual([path.name for path in filtered], ["test_alpha.py"])

  def test_discover_test_modules_raises_on_missing_directory_and_empty_on_zero_matches(
      self,
  ) -> None:
    """Missing tests_dir raises FileNotFoundError while empty dir returns empty list."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      self.assertEqual(discover_test_modules(tests_dir), [])
      with self.assertRaises(FileNotFoundError):
        discover_test_modules(tests_dir / "does_not_exist")

  def test_select_shard_modules_produces_disjoint_complete_serpentine_partition(
      self,
  ) -> None:
    """select_shard_modules partitions size-sorted modules via serpentine round-robin (GH-548, GH-640)."""
    modules = [Path(f"test_{idx:02d}.py") for idx in range(7)]

    shards = [
        select_shard_modules(modules, ShardSpec(index=idx, total=3))
        for idx in range(1, 4)
    ]
    self.assertEqual(
        [path.name for path in shards[0]],
        ["test_00.py", "test_05.py", "test_06.py"],
    )
    self.assertEqual(
        [path.name for path in shards[1]],
        ["test_01.py", "test_04.py"],
    )
    self.assertEqual(
        [path.name for path in shards[2]],
        ["test_02.py", "test_03.py"],
    )

    union = [item for shard in shards for item in shard]
    self.assertEqual(len(union), len(set(union)))
    self.assertEqual(set(union), set(modules))

    # Single-shard pass-through preserves exact order.
    self.assertEqual(
        select_shard_modules(modules, ShardSpec(index=1, total=1)),
        modules,
    )

    # 4-way serpentine reverses odd blocks (0,1,2,3 then 3,2,1,0).
    eight = [Path(f"test_{idx:02d}.py") for idx in range(8)]
    four_way = [
        [p.name for p in select_shard_modules(eight, ShardSpec(index=idx, total=4))]
        for idx in range(1, 5)
    ]
    self.assertEqual(
        four_way,
        [
            ["test_00.py", "test_07.py"],
            ["test_01.py", "test_06.py"],
            ["test_02.py", "test_05.py"],
            ["test_03.py", "test_04.py"],
        ],
    )

    empty_shard = select_shard_modules(
        [Path("test_only.py")], ShardSpec(index=2, total=3)
    )
    self.assertEqual(empty_shard, [])
    self.assertEqual(select_shard_modules([], ShardSpec(index=1, total=4)), [])

  def test_select_shard_modules_4way_live_repo_covers_all_suites_with_zero_gaps(
      self,
  ) -> None:
    """4-way serpentine sharding covers 100% of live repo suites in order with zero overlap (GH-640)."""
    repo_tests = Path(_REPO_ROOT) / "tests"
    discovered = discover_test_modules(
        repo_tests, excludes=("test_static_analysis.py",)
    )
    self.assertGreater(len(discovered), 0)

    shards = [
        select_shard_modules(discovered, ShardSpec(index=idx, total=4))
        for idx in range(1, 5)
    ]
    union = [path for shard in shards for path in shard]
    self.assertEqual(len(union), len(discovered))
    self.assertEqual(len(set(union)), len(discovered))
    self.assertEqual(set(union), set(discovered))

    # Shard module counts stay balanced within at most 1 module.
    counts = [len(shard) for shard in shards]
    self.assertLessEqual(max(counts) - min(counts), 1)

    # Each shard preserves the descending-size order from discovered.
    rank_by_path = {path: idx for idx, path in enumerate(discovered)}
    for shard in shards:
      ranks = [rank_by_path[path] for path in shard]
      self.assertEqual(ranks, sorted(ranks))

  def test_select_shard_modules_4way_serpentine_separates_ranked_heavy_suites_and_cuts_skew(
      self,
  ) -> None:
    """Serpentine sharding separates plain-RR colliding ranks and cuts byte-load skew (GH-640)."""
    sizes = [200, 180, 160, 150, 140, 130, 120, 110, 100, 90, 80, 70]
    modules = [Path(f"test_rank_{idx:02d}.py") for idx in range(len(sizes))]
    size_by_path = dict(zip(modules, sizes))

    shards = [
        select_shard_modules(modules, ShardSpec(index=idx, total=4))
        for idx in range(1, 5)
    ]
    shard_by_rank = {
        int(path.stem.rsplit("_", 1)[1]): shard_idx
        for shard_idx, shard in enumerate(shards, start=1)
        for path in shard
    }
    # Under plain round-robin ranks 2 and 6 both map to shard 3; serpentine separates 2, 6, and 8.
    self.assertEqual(
        (shard_by_rank[2], shard_by_rank[6], shard_by_rank[8]),
        (3, 2, 1),
    )

    serpentine_loads = [
        sum(size_by_path[path] for path in shard) for shard in shards
    ]
    plain_rr_loads = [
        sum(sizes[i] for i in range(len(sizes)) if i % 4 == slot)
        for slot in range(4)
    ]
    self.assertLess(
        max(serpentine_loads) - min(serpentine_loads),
        max(plain_rr_loads) - min(plain_rr_loads),
    )

  def test_build_module_command_supports_flat_nested_and_failfast_modes(
      self,
  ) -> None:
    """build_module_command emits unittest discover argv safe for Python 3.11 and out-of-repo dirs."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir).resolve()
      flat_mod = tests_dir / "test_alpha.py"
      nested_mod = tests_dir / "subpkg" / "test_beta.py"

      flat_cmd = build_module_command(
          flat_mod,
          tests_dir,
          python_executable="/usr/bin/python3",
          failfast=True,
      )
      self.assertEqual(
          flat_cmd,
          [
              "/usr/bin/python3",
              "-m",
              "unittest",
              "discover",
              "-s",
              str(tests_dir),
              "-p",
              "test_alpha.py",
              "-v",
              "-f",
          ],
      )

      nested_cmd = build_module_command(
          nested_mod,
          tests_dir,
          python_executable="/usr/bin/python3",
          failfast=False,
      )
      self.assertEqual(
          nested_cmd,
          [
              "/usr/bin/python3",
              "-m",
              "unittest",
              "discover",
              "-s",
              str(nested_mod.parent),
              "-t",
              str(tests_dir),
              "-p",
              "test_beta.py",
              "-v",
          ],
      )

  def test_format_timings_report_sorts_slowest_completed_modules(self) -> None:
    """format_timings_report ranks non-cancelled modules slowest first and respects limit."""
    results = (
        ModuleResult(Path("tests/test_fast.py"), "test_fast.py", 0, 0.12, "", "", False),
        ModuleResult(Path("tests/test_slow.py"), "test_slow.py", 0, 4.50, "", "", False),
        ModuleResult(Path("tests/test_mid.py"), "test_mid.py", 1, 1.25, "", "", False),
        ModuleResult(Path("tests/test_cancelled.py"), "test_cancelled.py", -15, 9.99, "", "", True),
    )

    report = format_timings_report(results, limit=2)
    lines = [line for line in report.splitlines() if line.strip()]
    self.assertIn("Slowest 2 module(s):", lines[0])
    self.assertIn("4.50s", lines[1])
    self.assertIn("test_slow.py", lines[1])
    self.assertIn("1.25s", lines[2])
    self.assertIn("test_mid.py", lines[2])
    self.assertNotIn("test_fast.py", report)
    self.assertNotIn("test_cancelled.py", report)


def _passing_suite_source(marker: str, chdir_target: str = "") -> str:
  """Generates a small passing unittest module that checks PYTHONDONTWRITEBYTECODE=1."""
  chdir_line = f"    os.chdir({chdir_target!r})\n" if chdir_target else ""
  return (
      "import os\n"
      "import unittest\n\n"
      "class TestFixture(unittest.TestCase):\n"
      "  def test_run(self):\n"
      '    self.assertEqual(os.environ.get("PYTHONDONTWRITEBYTECODE"), "1")\n'
      f"{chdir_line}"
      f"    print({marker!r}, flush=True)\n"
  )


def _failing_suite_source(marker: str) -> str:
  """Generates a small failing unittest module."""
  return (
      "import unittest\n\n"
      "class TestFailFixture(unittest.TestCase):\n"
      "  def test_fail(self):\n"
      f"    print({marker!r}, flush=True)\n"
      '    self.fail("intentional runner test failure")\n'
  )


class TestParallelRunnerExecutionAndCli(unittest.TestCase):
  """Tests isolated subprocess execution, CLI flags, timings, and scripts/run_tests.py (GH-548)."""

  def test_parallel_and_serial_execution_isolate_chdir_and_skip_bytecode(
      self,
  ) -> None:
    """JOBS=1 and JOBS=2 run isolated child processes with PYTHONDONTWRITEBYTECODE=1 and chdir safety."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      tests_dir = root / "tests"
      alt_dir = root / "alt_cwd"
      alt_dir.mkdir(parents=True, exist_ok=True)
      _write_text(
          tests_dir / "test_one.py",
          _passing_suite_source("MARKER_ONE", chdir_target=str(alt_dir)),
      )
      _write_text(
          tests_dir / "test_two.py",
          _passing_suite_source("MARKER_TWO") + "\n# padding " + ("x" * 200),
      )

      for jobs_value in ("1", "2", "auto"):
        with self.subTest(jobs=jobs_value):
          out = io.StringIO()
          err = io.StringIO()
          code = RunTestsScript().execute(
              args=[
                  "--tests-dir",
                  str(tests_dir),
                  "--jobs",
                  jobs_value,
                  "--no-host-pool",
              ],
              stdout=out,
              stderr=err,
          )
          self.assertEqual(code, 0, f"STDERR:\n{err.getvalue()}\nSTDOUT:\n{out.getvalue()}")
          self.assertIn("MARKER_ONE", out.getvalue())
          self.assertIn("MARKER_TWO", out.getvalue())
          self.assertFalse((tests_dir / "__pycache__").exists())

  def test_standalone_exclude_defaults_empty_and_repeatable_exclude_filters_modules(
      self,
  ) -> None:
    """Standalone run executes 100% of modules by default; --exclude skips specified files."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(
          tests_dir / "test_static_analysis.py",
          _passing_suite_source("STATIC_RAN"),
      )
      _write_text(
          tests_dir / "test_alpha.py",
          _passing_suite_source("ALPHA_RAN"),
      )
      _write_text(
          tests_dir / "test_beta.py",
          _passing_suite_source("BETA_RAN"),
      )

      out_all = io.StringIO()
      err_all = io.StringIO()
      code_all = RunTestsScript().execute(
          args=["--tests-dir", str(tests_dir), "--jobs", "2", "--no-host-pool"],
          stdout=out_all,
          stderr=err_all,
      )
      self.assertEqual(code_all, 0, err_all.getvalue())
      self.assertIn("STATIC_RAN", out_all.getvalue())
      self.assertIn("ALPHA_RAN", out_all.getvalue())
      self.assertIn("BETA_RAN", out_all.getvalue())

      out_filtered = io.StringIO()
      err_filtered = io.StringIO()
      code_filtered = RunTestsScript().execute(
          args=[
              "--tests-dir",
              str(tests_dir),
              "--jobs",
              "2",
              "--no-host-pool",
              "--exclude",
              "test_static_analysis.py",
              "--exclude",
              "test_beta.py",
          ],
          stdout=out_filtered,
          stderr=err_filtered,
      )
      self.assertEqual(code_filtered, 0, err_filtered.getvalue())
      self.assertIn("ALPHA_RAN", out_filtered.getvalue())
      self.assertNotIn("STATIC_RAN", out_filtered.getvalue())
      self.assertNotIn("BETA_RAN", out_filtered.getvalue())

  def test_shard_flag_runs_disjoint_complete_partitions(self) -> None:
    """--shard 1/2 and --shard 2/2 execute disjoint subsets covering all discovered modules."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      expected = {"MOD_A", "MOD_B", "MOD_C", "MOD_D"}
      for idx, label in enumerate(("MOD_A", "MOD_B", "MOD_C", "MOD_D")):
        _write_text(
            tests_dir / f"test_{label.lower()}.py",
            _passing_suite_source(label) + f"\n# {'z' * (idx * 50)}\n",
        )

      seen_per_shard = []
      for shard_arg in ("1/2", "2/2"):
        out = io.StringIO()
        err = io.StringIO()
        code = RunTestsScript().execute(
            args=[
                "--tests-dir",
                str(tests_dir),
                "--jobs",
                "2",
                "--no-host-pool",
                "--shard",
                shard_arg,
            ],
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 0, err.getvalue())
        found = {m for m in expected if m in out.getvalue()}
        seen_per_shard.append(found)

      self.assertEqual(len(seen_per_shard[0] & seen_per_shard[1]), 0)
      self.assertEqual(seen_per_shard[0] | seen_per_shard[1], expected)

  def test_empty_discovery_missing_dir_and_failing_module_return_nonzero(
      self,
  ) -> None:
    """Empty discovery, missing directory, and failing modules all return non-zero exit codes."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      empty_dir = Path(tmp_dir) / "empty"
      empty_dir.mkdir()

      out = io.StringIO()
      err = io.StringIO()
      code_empty = RunTestsScript().execute(
          args=["--tests-dir", str(empty_dir), "--no-host-pool"], stdout=out, stderr=err
      )
      self.assertNotEqual(code_empty, 0)
      self.assertIn("No test modules", err.getvalue())

      err_missing = io.StringIO()
      code_missing = RunTestsScript().execute(
          args=["--tests-dir", str(Path(tmp_dir) / "missing"), "--no-host-pool"],
          stdout=io.StringIO(),
          stderr=err_missing,
      )
      self.assertNotEqual(code_missing, 0)

      fail_dir = Path(tmp_dir) / "failing"
      _write_text(fail_dir / "test_boom.py", _failing_suite_source("FAIL_MARKER"))
      out_fail = io.StringIO()
      err_fail = io.StringIO()
      code_fail = RunTestsScript().execute(
          args=["--tests-dir", str(fail_dir), "--jobs", "1", "--no-host-pool"],
          stdout=out_fail,
          stderr=err_fail,
      )
      self.assertEqual(code_fail, 1)
      self.assertIn("FAIL_MARKER", out_fail.getvalue())
      self.assertIn("intentional runner test failure", err_fail.getvalue())

  def test_invalid_cli_arguments_return_exit_code_2_and_timings_flag_prints_summary(
      self,
  ) -> None:
    """Invalid flags return exit code 2 without sys.exit; --timings [N] prints slowest modules."""
    for bad_args in (
        ["--jobs", "0"],
        ["--shard", "3/2"],
        ["--timings", "0"],
    ):
      with self.subTest(bad_args=bad_args):
        err = io.StringIO()
        code = RunTestsScript().execute(
            args=bad_args, stdout=io.StringIO(), stderr=err
        )
        self.assertEqual(code, 2, f"Expected exit 2 for {bad_args}, got {code}: {err.getvalue()}")

    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(tests_dir / "test_first.py", _passing_suite_source("FIRST_OK"))
      _write_text(tests_dir / "test_second.py", _passing_suite_source("SECOND_OK"))

      out = io.StringIO()
      err = io.StringIO()
      code = RunTestsScript().execute(
          args=["--tests-dir", str(tests_dir), "--jobs", "2", "--no-host-pool", "--timings", "1"],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(code, 0, err.getvalue())
      self.assertIn("Slowest 1 module(s):", out.getvalue())

  def test_scripts_run_tests_cli_entrypoint_executes_successfully(self) -> None:
    """Thin wrapper scripts/run_tests.py runs end-to-end as a standalone CLI subprocess."""
    script_path = Path(_REPO_ROOT) / "scripts" / "run_tests.py"
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(tests_dir / "test_cli_ok.py", _passing_suite_source("CLI_WRAPPER_OK"))

      proc = subprocess.run(
          [
              sys.executable,
              str(script_path),
              "--tests-dir",
              str(tests_dir),
              "--jobs",
              "2",
              "--no-host-pool",
              "--timings",
          ],
          cwd=_REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"scripts/run_tests.py failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertIn("CLI_WRAPPER_OK", proc.stdout)
      self.assertIn("Slowest 1 module(s):", proc.stdout)


def _is_pid_alive(pid: int) -> bool:
  """Returns True if an OS process with pid still exists and is not dead."""
  try:
    os.kill(pid, 0)
  except ProcessLookupError:
    return False
  except PermissionError:
    return True
  return True


def _wait_for_paths(paths: tuple[Path, ...], timeout_seconds: float = 5.0) -> bool:
  """Polls until every path exists or the monotonic deadline expires."""
  deadline = time.monotonic() + timeout_seconds
  while time.monotonic() < deadline:
    if all(p.is_file() for p in paths):
      return True
    time.sleep(0.02)
  return all(p.is_file() for p in paths)


class TestParallelRunnerCancellationAndSignals(unittest.TestCase):
  """Tests --failfast cancellation, SIGTERM/SIGKILL teardown, and SignalTrap (GH-548, GH-327)."""

  def test_failfast_cancels_queued_modules_and_terminates_active_sibling_via_sigterm(
      self,
  ) -> None:
    """--failfast stops queued work and terminates active sleeping sibling child processes promptly."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      tests_dir = root / "tests"
      slow_pid_file = root / "slow.pid"
      slow_ready_file = root / "slow.ready"
      queued_marker = root / "queued.ran"

      # Largest file -> scheduled first alongside test_fast_fail under jobs=2.
      _write_text(
          tests_dir / "test_slow_sibling.py",
          (
              "import os, time, unittest\n"
              "class TestSlowSibling(unittest.TestCase):\n"
              "  def test_sleep(self):\n"
              f"    with open({str(slow_pid_file)!r}, 'w', encoding='utf-8') as fh:\n"
              "      fh.write(str(os.getpid()))\n"
              f"    with open({str(slow_ready_file)!r}, 'w', encoding='utf-8') as fh:\n"
              "      fh.write('ready')\n"
              "    time.sleep(12)\n"
              "# " + ("S" * 600) + "\n"
          ),
      )
      # Second largest -> runs concurrently with test_slow_sibling under jobs=2.
      _write_text(
          tests_dir / "test_fast_fail.py",
          (
              "import os, time, unittest\n"
              "class TestFastFail(unittest.TestCase):\n"
              "  def test_fail_after_sibling_ready(self):\n"
              "    deadline = time.monotonic() + 5.0\n"
              f"    while not os.path.isfile({str(slow_ready_file)!r}) and time.monotonic() < deadline:\n"
              "      time.sleep(0.02)\n"
              '    self.fail("FAST_FAIL_TRIGGER")\n'
              "# " + ("F" * 300) + "\n"
          ),
      )
      # Smallest file -> stays queued behind jobs=2 and must never start.
      _write_text(
          tests_dir / "test_queued_never_runs.py",
          (
              "import unittest\n"
              "class TestQueued(unittest.TestCase):\n"
              "  def test_never(self):\n"
              f"    with open({str(queued_marker)!r}, 'w', encoding='utf-8') as fh:\n"
              "      fh.write('ran')\n"
          ),
      )

      out = io.StringIO()
      err = io.StringIO()
      started = time.perf_counter()
      code = RunTestsScript().execute(
          args=[
              "--tests-dir",
              str(tests_dir),
              "--jobs",
              "2",
              "--no-host-pool",
              "--failfast",
          ],
          stdout=out,
          stderr=err,
      )
      elapsed = time.perf_counter() - started

      self.assertEqual(code, 1)
      self.assertLess(
          elapsed,
          6.0,
          f"--failfast took {elapsed:.2f}s instead of terminating 12s sibling promptly",
      )
      self.assertIn("FAST_FAIL_TRIGGER", err.getvalue())
      self.assertFalse(
          queued_marker.exists(),
          "Queued module should have been cancelled after --failfast failure",
      )
      self.assertTrue(slow_pid_file.is_file(), "Slow sibling never started")
      slow_pid = int(slow_pid_file.read_text(encoding="utf-8").strip())
      self.assertFalse(
          _is_pid_alive(slow_pid),
          f"Slow sibling PID {slow_pid} stayed alive after --failfast teardown",
      )

  def test_failfast_escalates_sigterm_ignoring_child_to_sigkill_after_deadline(
      self,
  ) -> None:
    """--failfast escalates a SIGTERM-ignoring sibling to SIGKILL once terminate_timeout expires."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      tests_dir = root / "tests"
      stubborn_pid_file = root / "stubborn.pid"
      stubborn_ready_file = root / "stubborn.ready"

      _write_text(
          tests_dir / "test_stubborn_sibling.py",
          (
              "import os, signal, time, unittest\n"
              "class TestStubborn(unittest.TestCase):\n"
              "  def test_ignore_sigterm(self):\n"
              "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
              f"    with open({str(stubborn_pid_file)!r}, 'w', encoding='utf-8') as fh:\n"
              "      fh.write(str(os.getpid()))\n"
              f"    with open({str(stubborn_ready_file)!r}, 'w', encoding='utf-8') as fh:\n"
              "      fh.write('ready')\n"
              "    time.sleep(12)\n"
              "# " + ("X" * 600) + "\n"
          ),
      )
      _write_text(
          tests_dir / "test_trigger_fail.py",
          (
              "import os, time, unittest\n"
              "class TestTriggerFail(unittest.TestCase):\n"
              "  def test_fail(self):\n"
              "    deadline = time.monotonic() + 5.0\n"
              f"    while not os.path.isfile({str(stubborn_ready_file)!r}) and time.monotonic() < deadline:\n"
              "      time.sleep(0.02)\n"
              '    self.fail("STUBBORN_TRIGGER")\n'
              "# " + ("Y" * 300) + "\n"
          ),
      )

      config = RunnerConfig(
          tests_dir=tests_dir,
          jobs=2,
          failfast=True,
          python_executable=sys.executable,
          terminate_timeout=0.3,
      )
      out = io.StringIO()
      err = io.StringIO()
      started = time.perf_counter()
      summary = ParallelTestRunner(
          config, stdout=out, stderr=err, install_signal_handlers=False
      ).run()
      elapsed = time.perf_counter() - started

      self.assertEqual(summary.exit_code, 1)
      self.assertLess(elapsed, 6.0)
      self.assertIn("STUBBORN_TRIGGER", err.getvalue())
      stubborn_pid = int(stubborn_pid_file.read_text(encoding="utf-8").strip())
      self.assertFalse(
          _is_pid_alive(stubborn_pid),
          f"Stubborn PID {stubborn_pid} survived SIGKILL escalation",
      )

  def test_sigterm_to_runner_process_terminates_active_child_workers_cleanly(
      self,
  ) -> None:
    """Sending SIGTERM to scripts/run_tests.py terminates all active child suites with exit 143."""
    script_path = Path(_REPO_ROOT) / "scripts" / "run_tests.py"
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      tests_dir = root / "tests"
      pid_files = []
      ready_files = []
      for idx in (1, 2):
        pid_file = root / f"worker_{idx}.pid"
        ready_file = root / f"worker_{idx}.ready"
        pid_files.append(pid_file)
        ready_files.append(ready_file)
        _write_text(
            tests_dir / f"test_sleep_{idx}.py",
            (
                "import os, time, unittest\n"
                f"class TestSleep{idx}(unittest.TestCase):\n"
                "  def test_sleep(self):\n"
                f"    with open({str(pid_file)!r}, 'w', encoding='utf-8') as fh:\n"
                "      fh.write(str(os.getpid()))\n"
                f"    with open({str(ready_file)!r}, 'w', encoding='utf-8') as fh:\n"
                "      fh.write('ready')\n"
                "    time.sleep(12)\n"
            ),
        )

      proc = subprocess.Popen(
          [
              sys.executable,
              str(script_path),
              "--tests-dir",
              str(tests_dir),
              "--jobs",
              "2",
              "--no-host-pool",
          ],
          cwd=_REPO_ROOT,
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          text=True,
      )
      try:
        self.assertTrue(
            _wait_for_paths(tuple(ready_files), timeout_seconds=5.0),
            "Child test processes did not reach ready state in time",
        )
        proc.send_signal(signal.SIGTERM)
        stdout_text, stderr_text = proc.communicate(timeout=10)
      finally:
        if proc.poll() is None:
          proc.kill()
          proc.communicate(timeout=5)

      self.assertEqual(
          proc.returncode,
          128 + signal.SIGTERM,
          f"Expected exit code {128 + signal.SIGTERM}, got {proc.returncode}\n"
          f"STDOUT:\n{stdout_text}\nSTDERR:\n{stderr_text}",
      )
      for pid_file in pid_files:
        child_pid = int(pid_file.read_text(encoding="utf-8").strip())
        self.assertFalse(
            _is_pid_alive(child_pid),
            f"Child PID {child_pid} leaked after SIGTERM to run_tests.py",
        )


class TestMakefileParallelWiring(unittest.TestCase):
  """Tests live Makefile test: parallel runner wiring, JOBS=1, exclusion, and SCAR-TEST-0009 (GH-548)."""

  def test_makefile_test_runs_parallel_runner_with_jobs_and_excludes_static_analysis(
      self,
  ) -> None:
    """make test runs scripts/run_tests.py for JOBS=auto and JOBS=1 while excluding test_static_analysis.py."""
    makefile_path = Path(_REPO_ROOT) / "Makefile"
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(
          tests_dir / "test_custom_a.py",
          _passing_suite_source("MAKE_PARALLEL_A"),
      )
      _write_text(
          tests_dir / "test_custom_b.py",
          _passing_suite_source("MAKE_PARALLEL_B"),
      )
      _write_text(
          tests_dir / "test_static_analysis.py",
          _failing_suite_source("SHOULD_BE_EXCLUDED_IN_PARALLEL_STEP"),
      )

      for jobs_val in ("auto", "1"):
        with self.subTest(jobs=jobs_val):
          proc = subprocess.run(
              [
                  "make",
                  "-s",
                  "-f",
                  str(makefile_path),
                  "test",
                  f"TESTS_DIR={tests_dir}",
                  f"JOBS={jobs_val}",
                  f"PYTHON={sys.executable}",
              ],
              cwd=_REPO_ROOT,
              capture_output=True,
              text=True,
              check=False,
          )
          self.assertEqual(
              proc.returncode,
              0,
              f"make test JOBS={jobs_val} failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
          )
          self.assertIn("MAKE_PARALLEL_A", proc.stdout)
          self.assertIn("MAKE_PARALLEL_B", proc.stdout)
          self.assertNotIn("SHOULD_BE_EXCLUDED_IN_PARALLEL_STEP", proc.stdout)
          self.assertIn("Parallel test summary:", proc.stdout)

  def test_makefile_test_emits_scar_test_09_exit_2_on_parallel_failure(
      self,
  ) -> None:
    """make test emits [SCAR-ID: TEST-0009] and exits 2 when a discovered suite fails under run_tests.py."""
    makefile_path = Path(_REPO_ROOT) / "Makefile"
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(
          tests_dir / "test_parallel_fail.py",
          _failing_suite_source("MAKE_PARALLEL_FAIL_MARKER"),
      )

      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              str(makefile_path),
              "test",
              f"TESTS_DIR={tests_dir}",
              "JOBS=2",
              f"PYTHON={sys.executable}",
          ],
          cwd=_REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          2,
          f"Expected exit 2, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertIn("MAKE_PARALLEL_FAIL_MARKER", proc.stdout)
      self.assertIn("[SCAR-ID: TEST-0009]", proc.stderr)
      self.assertIn("TEST_DISCOVERY_SUITE_FAILED", proc.stderr)


def _is_lock_free_from_other_thread(lock: threading.RLock) -> bool:
  """Returns True iff another thread can acquire lock without blocking."""
  acquired = False

  def _probe() -> None:
    nonlocal acquired
    if lock.acquire(blocking=False):
      acquired = True
      lock.release()

  thread = threading.Thread(target=_probe)
  thread.start()
  thread.join(timeout=2.0)
  return acquired


class _FakePopen:
  """Hermetic subprocess.Popen double verifying communicate(), lock freedom, and teardown."""

  def __init__(
      self,
      *,
      state_lock: threading.RLock,
      block_until_terminated: bool = False,
      timeout_on_first_communicate: bool = False,
      returncode: int = 0,
      stdout_text: str = "",
      stderr_text: str = "",
      on_started: object = None,
  ) -> None:
    self._state_lock = state_lock
    self._block_until_terminated = block_until_terminated
    self._timeout_on_first_communicate = timeout_on_first_communicate
    self._target_returncode = returncode
    self._stdout_text = stdout_text
    self._stderr_text = stderr_text
    self._on_started = on_started
    self._terminated_event = threading.Event()
    self._done_event = threading.Event()
    self.returncode: int | None = None
    self.terminated = False
    self.killed = False
    self.wait_called = False
    self.communicate_calls = 0
    self.lock_free_during_terminate: bool | None = None
    self.lock_free_during_kill: bool | None = None
    self.lock_free_during_communicate: bool | None = None

  def poll(self) -> int | None:
    return self.returncode

  def terminate(self) -> None:
    self.lock_free_during_terminate = _is_lock_free_from_other_thread(
        self._state_lock
    )
    self.terminated = True
    self._terminated_event.set()
    if not self._timeout_on_first_communicate and not self._block_until_terminated:
      self.returncode = -15

  def kill(self) -> None:
    self.lock_free_during_kill = _is_lock_free_from_other_thread(
        self._state_lock
    )
    self.killed = True
    self._terminated_event.set()
    self.returncode = -9

  def wait(self, timeout: float | None = None) -> int:
    self.wait_called = True
    raise AssertionError("proc.wait() must never be called on PIPE subprocesses")

  def communicate(self, timeout: float | None = None) -> tuple[str, str]:
    self.communicate_calls += 1
    self.lock_free_during_communicate = _is_lock_free_from_other_thread(
        self._state_lock
    )
    if callable(self._on_started):
      self._on_started()
    if self._timeout_on_first_communicate and self.communicate_calls == 1:
      raise subprocess.TimeoutExpired(cmd=["fake"], timeout=timeout or 0.0)
    if self._block_until_terminated:
      self._terminated_event.wait(timeout=5.0)
      if self.returncode is None:
        self.returncode = -15 if self.terminated else self._target_returncode
    elif self.returncode is None:
      self.returncode = self._target_returncode
    self._done_event.set()
    return self._stdout_text, self._stderr_text


class TestBlockerAndNboRemediations(unittest.TestCase):
  """Regression tests for Round 1 blockers and NBOs (GH-548)."""

  def test_discover_and_run_descends_into_packages_and_skips_non_package_subdirs(
      self,
  ) -> None:
    """BLOCKER-2: discover_test_modules descends only into importable packages and runs end-to-end."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(tests_dir / "test_top.py", _passing_suite_source("TOP_RAN"))
      _write_text(tests_dir / "subpkg" / "__init__.py", "")
      _write_text(
          tests_dir / "subpkg" / "test_nested.py",
          _passing_suite_source("NESTED_PKG_RAN"),
      )
      # Non-package directory (missing __init__.py) with a test_*.py fixture file.
      _write_text(
          tests_dir / "fixtures" / "test_not_a_package.py",
          _failing_suite_source("NON_PACKAGE_SHOULD_SKIP"),
      )
      # Directory with __init__.py whose name is not a valid Python identifier.
      _write_text(tests_dir / "bad-name" / "__init__.py", "")
      _write_text(
          tests_dir / "bad-name" / "test_invalid_ident.py",
          _failing_suite_source("BAD_IDENT_SHOULD_SKIP"),
      )

      discovered = discover_test_modules(tests_dir)
      rel_paths = sorted(p.relative_to(tests_dir).as_posix() for p in discovered)
      self.assertEqual(rel_paths, ["subpkg/test_nested.py", "test_top.py"])

      out = io.StringIO()
      err = io.StringIO()
      summary = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=2,
              python_executable=sys.executable,
          ),
          stdout=out,
          stderr=err,
          install_signal_handlers=False,
      ).run()
      self.assertEqual(
          summary.exit_code,
          0,
          f"Nested package execution failed:\nSTDOUT:\n{out.getvalue()}\nSTDERR:\n{err.getvalue()}",
      )
      self.assertEqual(summary.passed, 2)
      self.assertEqual(summary.failed, 0)
      self.assertIn("TOP_RAN", out.getvalue())
      self.assertIn("NESTED_PKG_RAN", out.getvalue())
      self.assertNotIn("NON_PACKAGE_SHOULD_SKIP", out.getvalue())
      self.assertNotIn("BAD_IDENT_SHOULD_SKIP", out.getvalue())

  def test_toctou_late_subprocess_is_terminated_outside_lock_and_drained_via_communicate(
      self,
  ) -> None:
    """BLOCKER-1: Late spawn across cancellation TOCTOU terminates and escalates outside _state_lock."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(tests_dir / "test_late.py", "# late\n")

      for escalate_kill in (False, True):
        with self.subTest(escalate_kill=escalate_kill):
          created: list[_FakePopen] = []
          runner = ParallelTestRunner(
              RunnerConfig(
                  tests_dir=tests_dir,
                  jobs=1,
                  python_executable=sys.executable,
                  terminate_timeout=0.05,
              ),
              stdout=io.StringIO(),
              stderr=io.StringIO(),
              install_signal_handlers=False,
          )

          def _late_popen_factory(*args, **kwargs):
            # Simulate signal or --failfast flipping _cancel_event right after Popen spawns.
            fake = _FakePopen(
                state_lock=runner._state_lock,
                timeout_on_first_communicate=escalate_kill,
            )
            created.append(fake)
            runner._cancel_event.set()
            return fake

          runner._popen_factory = _late_popen_factory
          summary = runner.run()

          self.assertEqual(len(created), 1)
          fake_proc = created[0]
          self.assertTrue(fake_proc.terminated)
          self.assertEqual(fake_proc.killed, escalate_kill)
          self.assertFalse(fake_proc.wait_called)
          self.assertTrue(fake_proc.lock_free_during_terminate)
          self.assertTrue(fake_proc.lock_free_during_communicate)
          if escalate_kill:
            self.assertTrue(fake_proc.lock_free_during_kill)
            self.assertEqual(fake_proc.communicate_calls, 2)
          else:
            self.assertEqual(fake_proc.communicate_calls, 1)
          self.assertEqual(summary.cancelled, 1)

  def test_signal_cleanup_uses_single_registry_and_never_holds_lock_during_teardown(
      self,
  ) -> None:
    """BLOCKER-1: SignalTrap cleanup uses ParallelTestRunner's single registry without blocking under _state_lock."""
    from lib.signal_trap import SignalTrap

    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(tests_dir / "test_sig_target.py", "# target\n")

      started_event = threading.Event()
      created: list[_FakePopen] = []

      runner = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              python_executable=sys.executable,
              terminate_timeout=0.2,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          install_signal_handlers=True,
      )

      orig_register_subproc = SignalTrap.register_subprocess
      register_subproc_called = False

      def _forbid_trap_register(self_trap, proc, timeout=2.0):
        nonlocal register_subproc_called
        register_subproc_called = True
        return orig_register_subproc(self_trap, proc, timeout=timeout)

      def _popen_factory(*args, **kwargs):
        fake = _FakePopen(
            state_lock=runner._state_lock,
            block_until_terminated=True,
            on_started=started_event.set,
        )
        created.append(fake)
        return fake

      runner._popen_factory = _popen_factory

      def _send_sigterm_when_ready() -> None:
        if started_event.wait(timeout=3.0):
          os.kill(os.getpid(), signal.SIGTERM)

      with mock.patch.object(
          SignalTrap, "register_subprocess", new=_forbid_trap_register
      ):
        sender = threading.Thread(target=_send_sigterm_when_ready)
        sender.start()
        try:
          summary = runner.run()
        finally:
          sender.join(timeout=3.0)

      self.assertFalse(
          register_subproc_called,
          "ParallelTestRunner must not double-register subprocesses onto SignalTrap",
      )
      self.assertEqual(summary.exit_code, 128 + signal.SIGTERM)
      self.assertEqual(summary.interrupted_signal, signal.SIGTERM)
      self.assertEqual(len(created), 1)
      self.assertTrue(created[0].terminated)
      self.assertFalse(created[0].wait_called)
      self.assertTrue(created[0].lock_free_during_terminate)

  def test_unexpected_worker_exception_cancels_queued_and_terminates_active_siblings(
      self,
  ) -> None:
    """NBO-1: Unexpected worker OSError cancels pending futures, terminates active children, and re-raises."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(tests_dir / "test_active_sibling.py", "#" * 300)
      _write_text(tests_dir / "test_boom_spawn.py", "#" * 200)
      _write_text(tests_dir / "test_queued.py", "#" * 50)

      sibling_started = threading.Event()
      created: list[_FakePopen] = []
      spawned_patterns: list[str] = []

      runner = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=2,
              python_executable=sys.executable,
              terminate_timeout=0.2,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          install_signal_handlers=False,
      )

      def _popen_factory(argv, **kwargs):
        pat = argv[argv.index("-p") + 1]
        spawned_patterns.append(pat)
        if pat == "test_active_sibling.py":
          fake = _FakePopen(
              state_lock=runner._state_lock,
              block_until_terminated=True,
              on_started=sibling_started.set,
          )
          created.append(fake)
          return fake
        sibling_started.wait(timeout=3.0)
        raise OSError("synthetic spawn failure")

      runner._popen_factory = _popen_factory
      with self.assertRaisesRegex(OSError, "synthetic spawn failure"):
        runner.run()

      self.assertEqual(len(created), 1)
      self.assertTrue(created[0].terminated)
      self.assertTrue(created[0].lock_free_during_terminate)
      self.assertNotIn("test_queued.py", spawned_patterns)

  def test_empty_shard_timings_guards_and_shard_spec_bool_rejection(self) -> None:
    """NBO-2: Covers empty-shard exit-0, format_timings_report NaN/empty/invalid guards, and ShardSpec bools."""
    for bad_args in ((True, 2), (1, False), (0, 2), (3, 2)):
      with self.subTest(bad_shard=bad_args):
        with self.assertRaises(ValueError):
          ShardSpec(*bad_args)

    self.assertEqual(format_timings_report([], limit=5), "")
    for bad_limit in (0, -1, True, False):
      with self.subTest(bad_limit=bad_limit):
        with self.assertRaises(ValueError):
          format_timings_report([], limit=bad_limit)

    non_finite_results = (
        ModuleResult(Path("test_nan.py"), "test_nan.py", 0, float("nan"), "", "", False),
        ModuleResult(Path("test_inf.py"), "test_inf.py", 0, float("inf"), "", "", False),
        ModuleResult(Path("test_ok.py"), "test_ok.py", 0, 0.25, "", "", False),
    )
    report = format_timings_report(non_finite_results, limit=5)
    self.assertIn("Slowest 1 module(s):", report)
    self.assertIn("test_ok.py", report)
    self.assertNotIn("test_nan.py", report)
    self.assertNotIn("test_inf.py", report)

    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      _write_text(tests_dir / "test_single.py", _passing_suite_source("SINGLE_OK"))
      out = io.StringIO()
      err = io.StringIO()
      summary = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              shard=ShardSpec(index=2, total=2),
              python_executable=sys.executable,
          ),
          stdout=out,
          stderr=err,
          install_signal_handlers=False,
      ).run()
      self.assertEqual(summary.exit_code, 0)
      self.assertEqual(summary.total_discovered, 1)
      self.assertEqual(summary.total_selected, 0)
      self.assertIn("Shard 2/2: 0 of 1 module(s) assigned", out.getvalue())

  def test_runner_config_bounds_validation_and_runner_reuse_resets_state(
      self,
  ) -> None:
    """NBO-3: RunnerConfig rejects invalid jobs/timeout/timings_limit; reused runner resets per-run state."""
    for kwargs in (
        {"jobs": 0},
        {"jobs": -2},
        {"jobs": True},
        {"terminate_timeout": -0.1},
        {"terminate_timeout": float("nan")},
        {"terminate_timeout": float("inf")},
        {"terminate_timeout": True},
        {"timings_limit": 0},
        {"timings_limit": False},
    ):
      with self.subTest(bad_config=kwargs):
        with self.assertRaises(ValueError):
          RunnerConfig(tests_dir=Path("tests"), **kwargs)

    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir)
      test_file = tests_dir / "test_reusable.py"
      _write_text(test_file, _failing_suite_source("FIRST_FAIL"))

      runner = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              failfast=True,
              python_executable=sys.executable,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          install_signal_handlers=False,
      )
      first = runner.run()
      self.assertEqual(first.exit_code, 1)

      # Replace failing module with passing module and reuse the same runner instance.
      _write_text(test_file, _passing_suite_source("SECOND_PASS"))
      second = runner.run()
      self.assertEqual(second.exit_code, 0)
      self.assertEqual(second.passed, 1)
      self.assertEqual(second.failed, 0)
      self.assertEqual(second.cancelled, 0)


class TestHostWorkerTokenPoolCoordination(unittest.TestCase):
  """Tests host-wide pools/test-workers token coordination, CLI/env overrides, and SIGTERM cleanup (GH-633)."""

  def test_resolve_host_max_workers_scales_from_available_cpus(self) -> None:
    """resolve_host_max_workers maps auto to max(1, C - 2) and validates explicit values."""
    from lib.test_runner import resolve_host_max_workers

    for cpus, expected in ((16, 14), (8, 6), (4, 2), (2, 1), (1, 1)):
      with self.subTest(cpus=cpus):
        self.assertEqual(
            resolve_host_max_workers("auto", available_cpus=cpus),
            expected,
        )

    self.assertEqual(resolve_host_max_workers(5, available_cpus=16), 5)
    self.assertEqual(resolve_host_max_workers("7", available_cpus=16), 7)

    for bad in (0, -1, True, False, "", "0", "fast"):
      with self.subTest(bad=bad):
        with self.assertRaises(ValueError):
          resolve_host_max_workers(bad, available_cpus=16)  # type: ignore[arg-type]

  def test_two_concurrent_runners_share_host_pool_cap_and_reuse_freed_tokens(
      self,
  ) -> None:
    """Two concurrent ParallelTestRunner sessions sharing pools/test-workers never exceed host_max_workers."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      lock_dir = root / "locks"
      tests_a = root / "tests_a"
      tests_b = root / "tests_b"
      for tdir in (tests_a, tests_b):
        for idx in range(3):
          _write_text(tdir / f"test_mod_{idx}.py", _passing_suite_source(f"MOD_{idx}"))

      active_now = 0
      peak_active = 0
      peak_lock = threading.Lock()

      def _make_popen_factory():
        def _factory(argv, **kwargs):
          nonlocal active_now, peak_active
          with peak_lock:
            active_now += 1
            peak_active = max(peak_active, active_now)

          class _TimedFakePopen:
            returncode = 0

            def poll(self):
              return None

            def communicate(self, timeout=None):
              nonlocal active_now
              time.sleep(0.05)
              with peak_lock:
                active_now -= 1
              return ("OK\n", "")

            def terminate(self):
              pass

            def kill(self):
              pass

          return _TimedFakePopen()

        return _factory

      summaries = []
      errors = []

      def _run_one(tdir: Path) -> None:
        try:
          runner = ParallelTestRunner(
              RunnerConfig(
                  tests_dir=tdir,
                  jobs=3,
                  python_executable=sys.executable,
                  host_lock_dir=lock_dir,
                  host_max_workers=2,
                  host_lock_wait_seconds=10.0,
              ),
              stdout=io.StringIO(),
              stderr=io.StringIO(),
              popen_factory=_make_popen_factory(),
              install_signal_handlers=False,
          )
          summaries.append(runner.run())
        except BaseException as exc:  # pylint: disable=broad-except
          errors.append(exc)

      t1 = threading.Thread(target=_run_one, args=(tests_a,))
      t2 = threading.Thread(target=_run_one, args=(tests_b,))
      t1.start()
      t2.start()
      t1.join(timeout=10.0)
      t2.join(timeout=10.0)

      self.assertEqual(errors, [])
      self.assertEqual(len(summaries), 2)
      for summary in summaries:
        self.assertEqual(summary.exit_code, 0)
        self.assertEqual(summary.passed, 3)
      self.assertLessEqual(peak_active, 2)
      self.assertEqual(peak_active, 2)
      pool_dir = lock_dir / "pools" / "test-workers"
      self.assertEqual(list(pool_dir.iterdir()), [])

  def test_failfast_cancels_worker_waiting_for_host_token_immediately(
      self,
  ) -> None:
    """When failfast triggers, sibling threads blocked on pools/test-workers cancel without waiting for timeout."""
    from lib.concurrency_gate import AtomicSlotPool
    from lib.test_runner import TEST_WORKERS_POOL_NAME

    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      lock_dir = root / "locks"
      tests_dir = root / "tests"
      _write_text(tests_dir / "test_fail_fast.py", "#" * 300)
      _write_text(tests_dir / "test_waiting_sibling.py", "#" * 100)

      spawned = []

      def _popen_factory(argv, **kwargs):
        pat = argv[argv.index("-p") + 1]
        spawned.append(pat)

        class _QuickFailPopen:
          returncode = 1

          def poll(self):
            return 1

          def communicate(self, timeout=None):
            time.sleep(0.05)
            return ("FAIL\n", "")

          def terminate(self):
            pass

          def kill(self):
            pass

        return _QuickFailPopen()

      external_pool = AtomicSlotPool(
          TEST_WORKERS_POOL_NAME,
          max_slots=2,
          lock_dir=lock_dir,
          workspace_path=str(tests_dir),
          wait_seconds=5.0,
          register_signal_trap=False,
      )
      holder_lease = external_pool.acquire()
      try:
        runner = ParallelTestRunner(
            RunnerConfig(
                tests_dir=tests_dir,
                jobs=2,
                failfast=True,
                python_executable=sys.executable,
                host_lock_dir=lock_dir,
                host_max_workers=2,
                host_lock_wait_seconds=30.0,
            ),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
            popen_factory=_popen_factory,
            install_signal_handlers=False,
        )
        started = time.monotonic()
        summary = runner.run()
        elapsed = time.monotonic() - started
      finally:
        holder_lease.release()

      self.assertEqual(summary.exit_code, 1)
      self.assertEqual(summary.jobs, 2)
      self.assertLess(elapsed, 2.0)
      self.assertEqual(len(spawned), 1)
      pool_dir = lock_dir / "pools" / "test-workers"
      self.assertEqual(list(pool_dir.iterdir()), [])

  def test_host_pool_caps_effective_jobs_and_preserves_lpt_start_order(
      self,
  ) -> None:
    """ParallelTestRunner caps effective_jobs to effective_host_max when host pool is active, preserving LPT order (GH-709)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      lock_dir = root / "locks"
      tests_dir = root / "tests"
      timings_path = root / "test_timings.json"
      weighted_modules = (
          ("test_m1_120s.py", 120.0),
          ("test_m2_90s.py", 90.0),
          ("test_m3_60s.py", 60.0),
          ("test_m4_10s.py", 10.0),
          ("test_m5_5s.py", 5.0),
          ("test_m6_1s.py", 1.0),
      )
      for filename, _weight in weighted_modules:
        _write_text(tests_dir / filename, _passing_suite_source("LPT_CAP"))
      _write_text(
          timings_path,
          json.dumps(dict(weighted_modules), indent=2, sort_keys=True) + "\n",
      )

      def _run_lpt_case(
          *,
          host_lock_dir: object,
          host_max_workers: object,
          barrier_parties: int,
          hold_module_until_next=None,
      ):
        start_order = []
        active_now = 0
        peak_active = 0
        state_lock = threading.Lock()
        barrier = threading.Barrier(barrier_parties, timeout=5.0)
        barrier_hits = 0
        next_started = threading.Event()
        hold_timed_out = False

        def _popen_factory(argv, **kwargs):
          nonlocal active_now, peak_active, barrier_hits
          pat = argv[argv.index("-p") + 1]
          with state_lock:
            start_order.append(pat)
            active_now += 1
            peak_active = max(peak_active, active_now)
            should_wait = barrier_hits < barrier_parties
            if should_wait:
              barrier_hits += 1
          if (
              hold_module_until_next is not None
              and pat == hold_module_until_next[1]
          ):
            next_started.set()

          class _TrackedPopen:
            returncode = 0

            def poll(self):
              return None

            def communicate(self, timeout=None):
              nonlocal active_now, hold_timed_out
              if should_wait:
                barrier.wait()
              if (
                  hold_module_until_next is not None
                  and pat == hold_module_until_next[0]
              ):
                if not next_started.wait(timeout=5.0):
                  hold_timed_out = True
              with state_lock:
                active_now -= 1
              return ("OK\n", "")

            def terminate(self):
              pass

            def kill(self):
              pass

          return _TrackedPopen()

        stdout_buf = io.StringIO()
        runner = ParallelTestRunner(
            RunnerConfig(
                tests_dir=tests_dir,
                jobs=4,
                timings_file=timings_path,
                python_executable=sys.executable,
                host_lock_dir=host_lock_dir,  # type: ignore[arg-type]
                host_max_workers=host_max_workers,  # type: ignore[arg-type]
                host_lock_wait_seconds=10.0,
            ),
            stdout=stdout_buf,
            stderr=io.StringIO(),
            popen_factory=_popen_factory,
            install_signal_handlers=False,
        )
        summary = runner.run()
        self.assertFalse(hold_timed_out)
        return summary, stdout_buf.getvalue(), start_order, peak_active

      # 1. Explicit host_max_workers=2 caps jobs=4 -> effective_jobs=2 and starts heaviest 2 first.
      summary_explicit, out_explicit, order_explicit, peak_explicit = (
          _run_lpt_case(
              host_lock_dir=lock_dir,
              host_max_workers=2,
              barrier_parties=2,
              hold_module_until_next=("test_m1_120s.py", "test_m3_60s.py"),
          )
      )
      self.assertEqual(summary_explicit.exit_code, 0)
      self.assertEqual(summary_explicit.passed, 6)
      self.assertEqual(summary_explicit.jobs, 2)
      self.assertIn("jobs=2)", out_explicit)
      self.assertEqual(peak_explicit, 2)
      self.assertEqual(
          set(order_explicit[:2]),
          {"test_m1_120s.py", "test_m2_90s.py"},
      )
      self.assertEqual(order_explicit[2], "test_m3_60s.py")

      # 2. Auto host_max_workers=None on a 4-vCPU host resolves to 2 and caps effective_jobs=2.
      with mock.patch("lib.test_runner.detect_available_cpus", return_value=4):
        summary_auto, out_auto, order_auto, peak_auto = _run_lpt_case(
            host_lock_dir=lock_dir,
            host_max_workers=None,
            barrier_parties=2,
            hold_module_until_next=("test_m1_120s.py", "test_m3_60s.py"),
        )
      self.assertEqual(summary_auto.exit_code, 0)
      self.assertEqual(summary_auto.jobs, 2)
      self.assertIn("jobs=2)", out_auto)
      self.assertEqual(peak_auto, 2)
      self.assertEqual(
          set(order_auto[:2]),
          {"test_m1_120s.py", "test_m2_90s.py"},
      )
      self.assertEqual(order_auto[2], "test_m3_60s.py")

      # 3. Disabled host pool (host_lock_dir=None, CI opt-out) keeps all 4 workers concurrent.
      summary_ci, out_ci, order_ci, peak_ci = _run_lpt_case(
          host_lock_dir=None, host_max_workers=2, barrier_parties=4
      )
      self.assertEqual(summary_ci.exit_code, 0)
      self.assertEqual(summary_ci.jobs, 4)
      self.assertIn("jobs=4)", out_ci)
      self.assertEqual(peak_ci, 4)
      self.assertEqual(
          set(order_ci[:4]),
          {
              "test_m1_120s.py",
              "test_m2_90s.py",
              "test_m3_60s.py",
              "test_m4_10s.py",
          },
      )
      pool_dir = lock_dir / "pools" / "test-workers"
      self.assertEqual(list(pool_dir.iterdir()), [])

  def test_run_tests_script_honors_no_host_pool_cli_and_env_overrides(
      self,
  ) -> None:
    """RunTestsScript supports --no-host-pool, --host-max-workers, --host-lock-dir, and MAKEFLOW_TEST_* env vars."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir) / "tests"
      _write_text(tests_dir / "test_ok.py", _passing_suite_source("SCRIPT_OK"))

      script_no_pool = RunTestsScript()
      script_no_pool.parse_args(
          ["--tests-dir", str(tests_dir), "--jobs", "2", "--no-host-pool"]
      )
      assert script_no_pool.config is not None
      self.assertIsNone(script_no_pool.config.host_lock_dir)
      self.assertEqual(script_no_pool.config.jobs, 2)

      env_overrides = {
          "MAKEFLOW_TEST_JOBS": "3",
          "MAKEFLOW_TEST_HOST_MAX_WORKERS": "5",
          "WORKFLOW_LOCK_DIR": str(Path(tmp_dir) / "env_locks"),
          "MAKEFLOW_TEST_RUNNER_IN_HOST_POOL": "",
          "MAKEFLOW_NO_HOST_POOL": "",
      }
      with mock.patch.dict(os.environ, env_overrides, clear=False):
        script_env = RunTestsScript()
        script_env.parse_args(["--tests-dir", str(tests_dir), "--jobs", "auto"])
        assert script_env.config is not None
        self.assertEqual(script_env.config.jobs, 3)
        self.assertEqual(script_env.config.host_max_workers, 5)
        self.assertEqual(
            script_env.config.host_lock_dir,
            Path(tmp_dir).resolve() / "env_locks",
        )

      # Nested run_tests.py inside a host-pooled worker disables re-entrant pooling by default,
      # while explicit --host-lock-dir still enables it for dedicated pool tests.
      nested_env = dict(env_overrides)
      nested_env["MAKEFLOW_TEST_RUNNER_IN_HOST_POOL"] = "1"
      with mock.patch.dict(os.environ, nested_env, clear=False):
        script_nested = RunTestsScript()
        script_nested.parse_args(["--tests-dir", str(tests_dir), "--jobs", "2"])
        assert script_nested.config is not None
        self.assertIsNone(script_nested.config.host_lock_dir)

        explicit_locks = Path(tmp_dir) / "explicit_locks"
        script_explicit = RunTestsScript()
        script_explicit.parse_args(
            [
                "--tests-dir",
                str(tests_dir),
                "--jobs",
                "2",
                "--host-lock-dir",
                str(explicit_locks),
            ]
        )
        assert script_explicit.config is not None
        self.assertEqual(
            script_explicit.config.host_lock_dir,
            explicit_locks.resolve(),
        )

  def test_run_tests_script_honors_makeflow_no_host_pool_env_and_cli_precedence(
      self,
  ) -> None:
    """MAKEFLOW_NO_HOST_POOL disables host_lock_dir while respecting CLI precedence (GH-709)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir) / "tests"
      _write_text(tests_dir / "test_ok.py", _passing_suite_source("ENV_OPT_OUT"))
      env_locks = Path(tmp_dir).resolve() / "env_locks"
      explicit_locks = Path(tmp_dir).resolve() / "explicit_locks"
      base_env = {
          "WORKFLOW_LOCK_DIR": str(env_locks),
          "MAKEFLOW_TEST_RUNNER_IN_HOST_POOL": "",
      }

      for truthy in ("1", "true", "TRUE", "yes", "on", " 1 "):
        with self.subTest(truthy=truthy):
          with mock.patch.dict(
              os.environ,
              {**base_env, "MAKEFLOW_NO_HOST_POOL": truthy},
              clear=False,
          ):
            script = RunTestsScript()
            script.parse_args(["--tests-dir", str(tests_dir), "--jobs", "2"])
            assert script.config is not None
            self.assertIsNone(script.config.host_lock_dir)

      # Absent MAKEFLOW_NO_HOST_POOL keeps host_lock_dir enabled by default.
      with self.subTest(env_state="unset"):
        with mock.patch.dict(os.environ, base_env, clear=False):
          os.environ.pop("MAKEFLOW_NO_HOST_POOL", None)
          script_unset = RunTestsScript()
          script_unset.parse_args(["--tests-dir", str(tests_dir), "--jobs", "2"])
          assert script_unset.config is not None
          self.assertEqual(script_unset.config.host_lock_dir, env_locks)

      for falsy in ("0", "false", "no", "off", "2", "", "   "):
        with self.subTest(falsy=falsy):
          with mock.patch.dict(
              os.environ,
              {**base_env, "MAKEFLOW_NO_HOST_POOL": falsy},
              clear=False,
          ):
            script = RunTestsScript()
            script.parse_args(["--tests-dir", str(tests_dir), "--jobs", "2"])
            assert script.config is not None
            self.assertEqual(script.config.host_lock_dir, env_locks)

      # Explicit --host-lock-dir overrides ambient MAKEFLOW_NO_HOST_POOL=1.
      with mock.patch.dict(
          os.environ,
          {**base_env, "MAKEFLOW_NO_HOST_POOL": "1"},
          clear=False,
      ):
        script_explicit = RunTestsScript()
        script_explicit.parse_args(
            [
                "--tests-dir",
                str(tests_dir),
                "--jobs",
                "2",
                "--host-lock-dir",
                str(explicit_locks),
            ]
        )
        assert script_explicit.config is not None
        self.assertEqual(script_explicit.config.host_lock_dir, explicit_locks)

        # Explicit --no-host-pool always wins over --host-lock-dir.
        script_cli_off = RunTestsScript()
        script_cli_off.parse_args(
            [
                "--tests-dir",
                str(tests_dir),
                "--jobs",
                "2",
                "--host-lock-dir",
                str(explicit_locks),
                "--no-host-pool",
            ]
        )
        assert script_cli_off.config is not None
        self.assertIsNone(script_cli_off.config.host_lock_dir)

  def test_parallel_runner_sets_nested_pool_env_marker_when_host_pool_active(
      self,
  ) -> None:
    """ParallelTestRunner sets MAKEFLOW_TEST_RUNNER_IN_HOST_POOL=1 in child env iff host_lock_dir is active."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      tests_dir = root / "tests"
      _write_text(tests_dir / "test_ok.py", _passing_suite_source("ENV_MARKER"))
      captured_envs = []

      def _capture_popen(argv, **kwargs):
        captured_envs.append(dict(kwargs.get("env") or {}))

        class _InstantOkPopen:
          returncode = 0

          def poll(self):
            return 0

          def communicate(self, timeout=None):
            return ("OK\n", "")

          def terminate(self):
            pass

          def kill(self):
            pass

        return _InstantOkPopen()

      ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              python_executable=sys.executable,
              host_lock_dir=root / "locks",
              host_max_workers=2,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          popen_factory=_capture_popen,
          base_env={"PATH": os.environ.get("PATH", "")},
          install_signal_handlers=False,
      ).run()
      self.assertEqual(len(captured_envs), 1)
      self.assertEqual(captured_envs[0].get("MAKEFLOW_TEST_RUNNER_IN_HOST_POOL"), "1")

      captured_envs.clear()
      ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          popen_factory=_capture_popen,
          base_env={"PATH": os.environ.get("PATH", "")},
          install_signal_handlers=False,
      ).run()
      self.assertEqual(len(captured_envs), 1)
      self.assertNotIn("MAKEFLOW_TEST_RUNNER_IN_HOST_POOL", captured_envs[0])

  def test_sigterm_to_run_tests_releases_host_worker_tokens_cleanly(
      self,
  ) -> None:
    """Sending SIGTERM to scripts/run_tests.py releases all pools/test-workers slot directories."""
    script_path = Path(_REPO_ROOT) / "scripts" / "run_tests.py"
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      tests_dir = root / "tests"
      lock_dir = root / "locks"
      ready_file = root / "ready.txt"
      _write_text(
          tests_dir / "test_sleep_pool.py",
          (
              "import time, unittest\n"
              "class TestSleepPool(unittest.TestCase):\n"
              "  def test_sleep(self):\n"
              f"    with open({str(ready_file)!r}, 'w', encoding='utf-8') as fh:\n"
              "      fh.write('ready')\n"
              "    time.sleep(12)\n"
          ),
      )
      proc = subprocess.Popen(
          [
              sys.executable,
              str(script_path),
              "--tests-dir",
              str(tests_dir),
              "--jobs",
              "1",
              "--host-lock-dir",
              str(lock_dir),
              "--host-max-workers",
              "2",
          ],
          cwd=_REPO_ROOT,
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          text=True,
      )
      try:
        self.assertTrue(_wait_for_paths((ready_file,), timeout_seconds=5.0))
        pool_dir = lock_dir / "pools" / "test-workers"
        self.assertTrue(any(p.name.startswith("slot-") for p in pool_dir.iterdir()))
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=10)
      finally:
        if proc.poll() is None:
          proc.kill()
          proc.communicate(timeout=5)

      self.assertEqual(proc.returncode, 128 + signal.SIGTERM)
      self.assertEqual(list((lock_dir / "pools" / "test-workers").iterdir()), [])

  def test_build_child_env_defaults_alert_and_terminal_title_disable_and_preserves_overrides(
      self,
  ) -> None:
    """ParallelTestRunner._build_child_env defaults alert and title disable vars via setdefault (GH-657)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir) / "tests"
      _write_text(
          tests_dir / "test_env_defaults.py",
          (
              "import os, unittest\n"
              "class TestEnvDefaults(unittest.TestCase):\n"
              "  def test_flags(self):\n"
              '    self.assertEqual(os.environ.get("MAKEFLOW_DISABLE_ALERTS"), "1")\n'
              '    self.assertEqual(os.environ.get("MAKEFLOW_DISABLE_TERMINAL_TITLE"), "1")\n'
          ),
      )

      base_clean = {"PATH": os.environ.get("PATH", "")}
      runner_default = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          base_env=base_clean,
          install_signal_handlers=False,
      )
      env_default = runner_default._build_child_env()
      self.assertEqual(env_default.get("MAKEFLOW_DISABLE_ALERTS"), "1")
      self.assertEqual(env_default.get("MAKEFLOW_DISABLE_TERMINAL_TITLE"), "1")
      self.assertEqual(env_default.get("PYTHONDONTWRITEBYTECODE"), "1")

      # Explicit overrides in base_env must be preserved (setdefault semantics)
      runner_override = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          base_env={
              "PATH": os.environ.get("PATH", ""),
              "MAKEFLOW_DISABLE_ALERTS": "0",
              "MAKEFLOW_DISABLE_TERMINAL_TITLE": "0",
          },
          install_signal_handlers=False,
      )
      env_override = runner_override._build_child_env()
      self.assertEqual(env_override.get("MAKEFLOW_DISABLE_ALERTS"), "0")
      self.assertEqual(env_override.get("MAKEFLOW_DISABLE_TERMINAL_TITLE"), "0")

      # Child unittest process observes both default disable variables
      summary = runner_default.run()
      self.assertEqual(summary.exit_code, 0)


class TestTestTimingsManifestAndWeights(unittest.TestCase):
  """Hermetic unit tests for timing manifest I/O, fallback weights, and LPT indices (GH-679)."""

  def test_load_test_timings_parses_valid_json_and_skips_invalid_entries(
      self,
  ) -> None:
    """load_test_timings loads valid non-negative finite floats and skips bad entries (GH-679)."""
    from lib.test_timings import load_test_timings

    with tempfile.TemporaryDirectory() as tmp_dir:
      timings_path = Path(tmp_dir) / "test_timings.json"
      _write_text(
          timings_path,
          (
              '{\n'
              '  "test_alpha.py": 12.34,\n'
              '  "sub/test_beta.py": 5,\n'
              '  "test_zero.py": 0.0,\n'
              '  "test_bool.py": true,\n'
              '  "test_neg.py": -1.5,\n'
              '  "test_str.py": "3.2",\n'
              '  "test_null.py": null,\n'
              '  "test_nan.py": NaN,\n'
              '  "test_inf.py": Infinity,\n'
              '  "": 1.0\n'
              '}\n'
          ),
      )

      loaded = load_test_timings(timings_path)
      self.assertEqual(
          loaded,
          {
              "test_alpha.py": 12.34,
              "sub/test_beta.py": 5.0,
              "test_zero.py": 0.0,
          },
      )

  def test_load_test_timings_fails_safe_on_missing_empty_corrupt_or_non_dict(
      self,
  ) -> None:
    """load_test_timings returns {} when the manifest is missing, empty, invalid, or non-object (GH-679)."""
    from lib.test_timings import load_test_timings

    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      self.assertEqual(load_test_timings(root / "missing.json"), {})

      empty_path = root / "empty.json"
      _write_text(empty_path, "   \n")
      self.assertEqual(load_test_timings(empty_path), {})

      corrupt_path = root / "corrupt.json"
      _write_text(corrupt_path, "{not valid json")
      self.assertEqual(load_test_timings(corrupt_path), {})

      list_path = root / "list.json"
      _write_text(list_path, "[1, 2, 3]\n")
      self.assertEqual(load_test_timings(list_path), {})

  def test_write_test_timings_writes_sorted_two_decimal_json_atomically_and_rejects_bad_inputs(
      self,
  ) -> None:
    """write_test_timings writes deterministic 2-decimal JSON via atomic replace and rejects invalid inputs (GH-679)."""
    from lib.test_timings import write_test_timings

    with tempfile.TemporaryDirectory() as tmp_dir:
      out_path = Path(tmp_dir) / "nested" / "test_timings.json"
      written = write_test_timings(
          out_path,
          {
              "test_zeta.py": 1.236,
              "test_alpha.py": 42,
              "sub/test_mid.py": 0.004,
          },
      )
      self.assertEqual(
          written,
          {
              "sub/test_mid.py": 0.0,
              "test_alpha.py": 42.0,
              "test_zeta.py": 1.24,
          },
      )

      raw_text = out_path.read_text(encoding="utf-8")
      self.assertTrue(raw_text.endswith("\n"))
      self.assertEqual(
          list(json.loads(raw_text).keys()),
          ["sub/test_mid.py", "test_alpha.py", "test_zeta.py"],
      )
      # Atomic temp files must be cleaned up.
      sibling_names = [p.name for p in out_path.parent.iterdir()]
      self.assertEqual(sibling_names, ["test_timings.json"])

      for bad_payload in (
          {"": 1.0},
          {"test_a.py": True},
          {"test_a.py": -0.1},
          {"test_a.py": math.nan},
          {"test_a.py": math.inf},
          {"test_a.py": "1.0"},
      ):
        with self.subTest(bad_payload=bad_payload):
          with self.assertRaises(ValueError):
            write_test_timings(out_path, bad_payload)  # type: ignore[arg-type]

  def test_resolve_module_weights_uses_recorded_values_and_median_rate_fallback(
      self,
  ) -> None:
    """resolve_module_weights keeps recorded timings and estimates unrecorded modules via median sec/byte (GH-679)."""
    from lib.test_timings import resolve_module_weights

    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir).resolve()
      mod_a = tests_dir / "test_a.py"
      mod_b = tests_dir / "test_b.py"
      mod_c = tests_dir / "test_c.py"
      mod_new_big = tests_dir / "test_new_big.py"
      mod_new_small = tests_dir / "test_new_small.py"

      _write_text(mod_a, "a" * 100)  # rate = 10.0 / 100 = 0.10 s/B
      _write_text(mod_b, "b" * 100)  # rate = 20.0 / 100 = 0.20 s/B
      _write_text(mod_c, "c" * 100)  # rate = 90.0 / 100 = 0.90 s/B (outlier)
      _write_text(mod_new_big, "x" * 200)
      _write_text(mod_new_small, "y" * 50)

      modules = [mod_a, mod_b, mod_c, mod_new_big, mod_new_small]
      timings = {
          "test_a.py": 10.0,
          "test_b.py": 20.0,
          "test_c.py": 90.0,
      }
      weights = resolve_module_weights(modules, tests_dir, timings)
      self.assertAlmostEqual(weights[mod_a], 10.0, places=6)
      self.assertAlmostEqual(weights[mod_b], 20.0, places=6)
      self.assertAlmostEqual(weights[mod_c], 90.0, places=6)
      # Median rate across (0.10, 0.20, 0.90) is 0.20 s/B.
      self.assertAlmostEqual(weights[mod_new_big], 40.0, places=6)
      self.assertAlmostEqual(weights[mod_new_small], 10.0, places=6)

      # Zero-overlap manifest returns empty dict for byte-size fallback.
      self.assertEqual(
          resolve_module_weights(modules, tests_dir, {"test_other.py": 5.0}),
          {},
      )

  def test_select_lpt_shard_indices_balances_bins_and_preserves_partition(
      self,
  ) -> None:
    """select_lpt_shard_indices packs descending weights onto lowest-load bins deterministically (GH-679)."""
    from lib.test_timings import select_lpt_shard_indices

    items = [
        ("test_heavy_1.py", 85.0),
        ("test_heavy_2.py", 73.0),
        ("test_heavy_3.py", 72.0),
        ("test_heavy_4.py", 56.0),
        ("test_med_1.py", 39.0),
        ("test_med_2.py", 21.0),
        ("test_fast_1.py", 12.0),
        ("test_fast_2.py", 10.0),
    ]
    shards = [
        select_lpt_shard_indices(items, shard_index=i, shard_total=4)
        for i in range(1, 5)
    ]
    # Exact partition: every index 0..7 appears exactly once.
    flattened = [idx for shard in shards for idx in shard]
    self.assertEqual(len(flattened), len(items))
    self.assertEqual(set(flattened), set(range(len(items))))

    # Four heaviest suites must land in four distinct shards (indices 0,1,2,3).
    heavy_shards = {
        shard_idx
        for shard_idx, shard in enumerate(shards, start=1)
        for idx in shard
        if idx in (0, 1, 2, 3)
    }
    self.assertEqual(heavy_shards, {1, 2, 3, 4})

    # Verify exact greedy LPT bin totals (with lowest-index tie-break at 85.0):
    # Shard 1: 85 + 10 = 95
    # Shard 2: 73 + 12 = 85
    # Shard 3: 72 + 21 = 93
    # Shard 4: 56 + 39 = 95
    shard_loads = [
        round(sum(items[idx][1] for idx in shard), 2) for shard in shards
    ]
    self.assertEqual(shard_loads, [95.0, 85.0, 93.0, 95.0])

    # Empty input and out-of-range sparse shard return [].
    self.assertEqual(select_lpt_shard_indices([], shard_index=1, shard_total=4), [])
    self.assertEqual(
        select_lpt_shard_indices([("test_only.py", 1.0)], shard_index=2, shard_total=4),
        [],
    )


class TestDurationWeightedDiscoveryAndLptSharding(unittest.TestCase):
  """Tests duration-weighted discovery, greedy LPT sharding, and serpentine fallback (GH-679)."""

  def test_discover_test_modules_orders_by_duration_with_posix_tiebreak_and_fallback(
      self,
  ) -> None:
    """discover_test_modules sorts by descending duration when timings match and falls back on zero overlap (GH-679)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir).resolve()
      _write_text(tests_dir / "test_tiny_slow.py", "a" * 20)
      _write_text(tests_dir / "test_huge_fast.py", "b" * 5000)
      _write_text(tests_dir / "test_tie_b.py", "c" * 400)
      _write_text(tests_dir / "test_tie_a.py", "d" * 100)
      _write_text(tests_dir / "test_unrecorded.py", "e" * 200)

      timings = {
          "test_tiny_slow.py": 80.0,
          "test_huge_fast.py": 2.0,
          "test_tie_b.py": 10.0,
          "test_tie_a.py": 10.0,
      }
      ordered = discover_test_modules(tests_dir, timings=timings)
      # Rates: 80/20=4.0, 2/5000=0.0004, 10/400=0.025, 10/100=0.10 -> median=0.0625
      # Unrecorded (200 B) -> 12.5s -> ranks between 80.0s and 10.0s.
      self.assertEqual(
          [p.name for p in ordered],
          [
              "test_tiny_slow.py",
              "test_unrecorded.py",
              "test_tie_a.py",
              "test_tie_b.py",
              "test_huge_fast.py",
          ],
      )

      # Zero-overlap timings preserve descending byte-size fallback.
      fallback = discover_test_modules(tests_dir, timings={"test_unrelated.py": 99.0})
      self.assertEqual(fallback[0].name, "test_huge_fast.py")
      self.assertEqual(fallback[-1].name, "test_tiny_slow.py")

  def test_select_shard_modules_runs_greedy_lpt_with_weights_and_falls_back_to_serpentine(
      self,
  ) -> None:
    """select_shard_modules packs weighted modules via greedy LPT and keeps serpentine fallback (GH-679)."""
    from lib.test_runner import (
        load_test_timings,
        resolve_module_weights,
        write_test_timings,
    )

    self.assertTrue(callable(load_test_timings))
    self.assertTrue(callable(write_test_timings))
    self.assertTrue(callable(resolve_module_weights))

    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir).resolve()
      durations = {
          "test_state_machine.py": 85.4,
          "test_hooks.py": 73.0,
          "test_semgrep_graduated_scars.py": 72.4,
          "test_upstream_scars_json.py": 56.2,
          "test_parallel_test_runner.py": 39.0,
          "test_build_scars_db.py": 20.9,
          "test_mcp_server.py": 11.6,
          "test_fast_new.py": 8.0,
      }
      modules = [tests_dir / name for name in durations]
      for mod in modules:
        _write_text(mod, "# test\n")

      # Unsorted input still produces balanced LPT shards when weights are provided.
      reversed_modules = list(reversed(modules))
      shards = [
          select_shard_modules(
              reversed_modules,
              ShardSpec(index=idx, total=4),
              weights=durations,
              tests_dir=tests_dir,
          )
          for idx in range(1, 5)
      ]

      union = [p for shard in shards for p in shard]
      self.assertEqual(len(union), len(modules))
      self.assertEqual(set(union), set(modules))

      # Four heaviest suites land in four distinct shards.
      top_four = {
          "test_state_machine.py",
          "test_hooks.py",
          "test_semgrep_graduated_scars.py",
          "test_upstream_scars_json.py",
      }
      heavy_shards = {
          shard_idx
          for shard_idx, shard in enumerate(shards, start=1)
          for path in shard
          if path.name in top_four
      }
      self.assertEqual(heavy_shards, {1, 2, 3, 4})

      # Each shard executes slowest-first.
      for shard in shards:
        shard_weights = [durations[path.name] for path in shard]
        self.assertEqual(shard_weights, sorted(shard_weights, reverse=True))

      # Partial weight map (missing one key) still partitions cleanly without crashing.
      partial_weights = {k: v for k, v in durations.items() if k != "test_fast_new.py"}
      partial_shards = [
          select_shard_modules(
              modules,
              ShardSpec(index=idx, total=4),
              weights=partial_weights,
              tests_dir=tests_dir,
          )
          for idx in range(1, 5)
      ]
      partial_union = [p for shard in partial_shards for p in shard]
      self.assertEqual(len(partial_union), len(modules))
      self.assertEqual(set(partial_union), set(modules))

      # Empty or None weights preserve exact serpentine round-robin fallback.
      for empty_weights in (None, {}):
        self.assertEqual(
            select_shard_modules(
                modules,
                ShardSpec(index=2, total=4),
                weights=empty_weights,
                tests_dir=tests_dir,
            ),
            [modules[1], modules[6]],
        )


class TestTimingsCliAndRunnerIntegration(unittest.TestCase):
  """Tests --timings-file and --write-timings in RunnerConfig, ParallelTestRunner, and RunTestsScript (GH-679)."""

  def test_runner_config_and_cli_reject_write_timings_combined_with_shard(
      self,
  ) -> None:
    """Combining --write-timings with --shard fails closed in RunnerConfig and CLI (GH-679)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir) / "tests"
      _write_text(tests_dir / "test_one.py", _passing_suite_source("ONE"))
      out_path = Path(tmp_dir) / "timings.json"

      with self.assertRaises(ValueError):
        RunnerConfig(
            tests_dir=tests_dir,
            shard=ShardSpec(index=1, total=2),
            write_timings_file=out_path,
        )

      stdout = io.StringIO()
      stderr = io.StringIO()
      script = RunTestsScript()
      exit_code = script.execute(
          [
              "--tests-dir",
              str(tests_dir),
              "--shard",
              "1/2",
              "--write-timings",
              str(out_path),
              "--no-host-pool",
          ],
          stdout=stdout,
          stderr=stderr,
      )
      self.assertEqual(exit_code, 2)
      self.assertIn("--write-timings", stderr.getvalue())
      self.assertFalse(out_path.exists())

  def test_runner_applies_timings_file_for_ordering_and_lpt_sharding_and_writes_timings(
      self,
  ) -> None:
    """ParallelTestRunner honors timings_file for order/LPT shards and writes manifest on pass (GH-679)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      _write_text(tests_dir / "test_tiny_slow.py", "a" * 20)
      _write_text(tests_dir / "test_huge_fast.py", "b" * 4000)
      _write_text(tests_dir / "test_mid_1.py", "c" * 30)
      _write_text(tests_dir / "test_mid_2.py", "d" * 30)

      timings_path = root / "timings.json"
      _write_text(
          timings_path,
          json.dumps(
              {
                  "test_tiny_slow.py": 90.0,
                  "test_mid_1.py": 50.0,
                  "test_mid_2.py": 40.0,
                  "test_huge_fast.py": 1.0,
              }
          ),
      )

      launched: list[str] = []

      class _RecordingOkPopen:
        def __init__(self, argv, **_kwargs):
          self.returncode = 0
          pattern_idx = argv.index("-p") + 1
          launched.append(argv[pattern_idx])

        def poll(self):
          return self.returncode

        def communicate(self, timeout=None):
          return ("ok\n", "")

      # 1. Full unsharded run launches slowest-first and writes timing manifest.
      out_timings = root / "written_timings.json"
      runner = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              timings_file=timings_path,
              write_timings_file=out_timings,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          popen_factory=_RecordingOkPopen,
          install_signal_handlers=False,
      )
      summary = runner.run()
      self.assertEqual(summary.exit_code, 0)
      self.assertEqual(
          launched,
          [
              "test_tiny_slow.py",
              "test_mid_1.py",
              "test_mid_2.py",
              "test_huge_fast.py",
          ],
      )
      self.assertTrue(out_timings.is_file())
      persisted = json.loads(out_timings.read_text(encoding="utf-8"))
      self.assertEqual(
          list(persisted.keys()),
          [
              "test_huge_fast.py",
              "test_mid_1.py",
              "test_mid_2.py",
              "test_tiny_slow.py",
          ],
      )
      for val in persisted.values():
        self.assertIsInstance(val, float)
        self.assertGreaterEqual(val, 0.0)

      # 2. 2-way LPT sharding balances 90+1=91 on shard 1 vs 50+40=90 on shard 2.
      shard_runs: list[list[str]] = []
      for shard_idx in (1, 2):
        launched.clear()
        shard_runner = ParallelTestRunner(
            RunnerConfig(
                tests_dir=tests_dir,
                jobs=1,
                shard=ShardSpec(index=shard_idx, total=2),
                timings_file=timings_path,
                python_executable=sys.executable,
                host_lock_dir=None,
            ),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
            popen_factory=_RecordingOkPopen,
            install_signal_handlers=False,
        )
        shard_summary = shard_runner.run()
        self.assertEqual(shard_summary.exit_code, 0)
        shard_runs.append(list(launched))

      self.assertEqual(
          shard_runs[0], ["test_tiny_slow.py", "test_huge_fast.py"]
      )
      self.assertEqual(
          shard_runs[1], ["test_mid_1.py", "test_mid_2.py"]
      )

  def test_runner_skips_write_timings_on_failure_and_cli_handles_missing_timings_file(
      self,
  ) -> None:
    """Failed runs preserve existing baseline untouched, and missing --timings-file fails safe (GH-679)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      _write_text(tests_dir / "test_ok.py", _passing_suite_source("OK_PASS"))

      baseline = root / "existing_timings.json"
      sentinel_text = '{\n  "sentinel.py": 9.99\n}\n'
      _write_text(baseline, sentinel_text)

      class _FailPopen:
        def __init__(self, _argv, **_kwargs):
          self.returncode = 1

        def poll(self):
          return 1

        def communicate(self, timeout=None):
          return ("", "FAIL\n")

      failed_runner = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              write_timings_file=baseline,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          popen_factory=_FailPopen,
          install_signal_handlers=False,
      )
      summary = failed_runner.run()
      self.assertEqual(summary.exit_code, 1)
      self.assertEqual(baseline.read_text(encoding="utf-8"), sentinel_text)

      # CLI with missing --timings-file fails safe and writes --write-timings on pass.
      new_out = root / "fresh_timings.json"
      stdout = io.StringIO()
      stderr = io.StringIO()
      script = RunTestsScript()
      exit_code = script.execute(
          [
              "--tests-dir",
              str(tests_dir),
              "--jobs",
              "1",
              "--timings-file",
              str(root / "does_not_exist.json"),
              "--write-timings",
              str(new_out),
              "--no-host-pool",
          ],
          stdout=stdout,
          stderr=stderr,
      )
      self.assertEqual(exit_code, 0, stderr.getvalue())
      self.assertEqual(
          list(json.loads(new_out.read_text(encoding="utf-8")).keys()),
          ["test_ok.py"],
      )


class TestCheckedInTimingsAndMakefileWiring(unittest.TestCase):
  """Tests checked-in tests/test_timings.json 6-way balance and Makefile wiring (GH-679, GH-711)."""

  def test_checked_in_timings_separates_six_heaviest_suites_across_6way_lpt_shards(
      self,
  ) -> None:
    """Committed tests/test_timings.json covers GH-711 split suites, >=50% baseline overlap, and 6-way LPT balance (GH-679, GH-711)."""
    from lib.test_runner import load_test_timings, resolve_module_weights

    repo_tests = Path(_REPO_ROOT) / "tests"
    timings_path = repo_tests / "test_timings.json"
    self.assertTrue(
        timings_path.is_file(),
        "Committed baseline tests/test_timings.json must exist",
    )

    raw_text = timings_path.read_text(encoding="utf-8")
    raw_obj = json.loads(raw_text)
    self.assertIsInstance(raw_obj, dict)
    self.assertEqual(list(raw_obj.keys()), sorted(raw_obj.keys()))

    timings = load_test_timings(timings_path)
    self.assertGreater(len(timings), 0)

    discovered_lpt = discover_test_modules(
        repo_tests,
        excludes=("test_static_analysis.py",),
        timings=timings,
    )
    discovered_names = {path.name for path in discovered_lpt}
    split_modules = {
        "test_hooks.py",
        "test_hooks_pre_tool_guard.py",
        "test_hooks_git_guards.py",
        "test_hooks_session_and_cli.py",
        "test_semgrep_graduated_scars.py",
        "test_semgrep_rules_and_fallback.py",
        "test_semgrep_makefile_and_runtime.py",
        "test_state_machine.py",
        "test_state_machine_falsification.py",
        "test_state_machine_modes_and_approvals.py",
    }
    self.assertTrue(
        split_modules.issubset(timings.keys()),
        "Committed tests/test_timings.json must include valid sanitized durations for all GH-711 split test modules. "
        'Run make update-test-timings PYTHON="$PWD/.venv/bin/python" to refresh.',
    )
    self.assertTrue(
        split_modules.issubset(discovered_names),
        "Expected all GH-711 split test modules to be collected by test discovery.",
    )
    overlap_count = len(discovered_names & set(timings.keys()))
    self.assertGreaterEqual(
        overlap_count * 2,
        len(discovered_names),
        "Committed tests/test_timings.json must cover at least 50% of discovered test modules "
        'with valid sanitized durations. Run make update-test-timings '
        'PYTHON="$PWD/.venv/bin/python" to refresh.',
    )
    for helper_name in (
        "hooks_test_helpers.py",
        "semgrep_test_helpers.py",
        "state_machine_test_helpers.py",
    ):
      self.assertTrue(
          (repo_tests / helper_name).is_file(),
          f"Expected non-test helper module {helper_name} to exist",
      )
      self.assertNotIn(
          helper_name,
          discovered_names,
          f"Non-test helper {helper_name} must not be collected by test discovery",
      )
      self.assertNotIn(
          helper_name,
          raw_obj,
          f"Non-test helper {helper_name} must not appear in tests/test_timings.json",
      )

    weights = resolve_module_weights(discovered_lpt, repo_tests, timings)
    self.assertEqual(len(weights), len(discovered_lpt))

    shard_total = 6
    lpt_shards = [
        select_shard_modules(
            discovered_lpt,
            ShardSpec(index=idx, total=shard_total),
            weights=weights,
            tests_dir=repo_tests,
        )
        for idx in range(1, shard_total + 1)
    ]
    union = [path for shard in lpt_shards for path in shard]
    self.assertEqual(len(union), len(discovered_lpt))
    self.assertEqual(len(set(union)), len(discovered_lpt))
    self.assertEqual(set(union), set(discovered_lpt))

    heaviest_six = {
        path.name
        for path in sorted(
            discovered_lpt,
            key=lambda p: (-weights[p], p.name),
        )[:shard_total]
    }
    heavy_shard_map = {
        path.name: shard_idx
        for shard_idx, shard in enumerate(lpt_shards, start=1)
        for path in shard
        if path.name in heaviest_six
    }
    self.assertEqual(set(heavy_shard_map.keys()), heaviest_six)
    self.assertEqual(
        set(heavy_shard_map.values()),
        set(range(1, shard_total + 1)),
        f"Expected the {shard_total} heaviest suites in {shard_total} distinct shards, got {heavy_shard_map}",
    )

    # LPT shard load spread must beat byte-size serpentine spread under measured durations.
    lpt_loads = [sum(weights[p] for p in shard) for shard in lpt_shards]
    discovered_size = discover_test_modules(
        repo_tests, excludes=("test_static_analysis.py",)
    )
    serpentine_shards = [
        select_shard_modules(
            discovered_size, ShardSpec(index=idx, total=shard_total)
        )
        for idx in range(1, shard_total + 1)
    ]
    serpentine_loads = [
        sum(weights[p] for p in shard) for shard in serpentine_shards
    ]
    self.assertLess(
        max(lpt_loads) - min(lpt_loads),
        max(serpentine_loads) - min(serpentine_loads),
    )

  def test_makefile_update_test_timings_and_timings_file_wiring(self) -> None:
    """Makefile wires TIMINGS_FILE into test/test-shard and runs update-test-timings cleanly (GH-679)."""
    makefile_path = Path(_REPO_ROOT) / "Makefile"
    makefile_text = makefile_path.read_text(encoding="utf-8")
    self.assertIn("TIMINGS_FILE ?= $(TESTS_DIR)/test_timings.json", makefile_text)
    self.assertIn("-u TIMINGS_FILE", makefile_text)
    self.assertIn("--timings-file", makefile_text)
    self.assertIn("--write-timings", makefile_text)

    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      _write_text(tests_dir / "test_alpha.py", _passing_suite_source("ALPHA"))
      _write_text(tests_dir / "test_beta.py", _passing_suite_source("BETA"))
      out_timings = root / "generated_timings.json"

      proc = subprocess.run(
          [
              "make",
              "-f",
              str(makefile_path),
              "update-test-timings",
              f"PYTHON={sys.executable}",
              f"TESTS_DIR={tests_dir}",
              f"TIMINGS_FILE={out_timings}",
              "JOBS=1",
          ],
          cwd=_REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
      self.assertTrue(out_timings.is_file())
      data = json.loads(out_timings.read_text(encoding="utf-8"))
      self.assertEqual(list(data.keys()), ["test_alpha.py", "test_beta.py"])

      shard_proc = subprocess.run(
          [
              "make",
              "-f",
              str(makefile_path),
              "test-shard",
              f"PYTHON={sys.executable}",
              f"TESTS_DIR={tests_dir}",
              f"TIMINGS_FILE={out_timings}",
              "SHARD=1/2",
              "JOBS=1",
          ],
          cwd=_REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(shard_proc.returncode, 0, shard_proc.stderr or shard_proc.stdout)


class TestTimingsBlockerAndNboRemediations(unittest.TestCase):
  """Regression tests for Round 1 blockers and NBOs (GH-679)."""

  def test_load_test_timings_handles_non_utf8_bytes_and_oversized_json_ints(
      self,
  ) -> None:
    """load_test_timings fails safe on non-UTF-8 bytes and oversized JSON integers (BLOCKER-1, GH-679)."""
    from lib.test_timings import load_test_timings

    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir)
      bad_utf8 = root / "corrupt_bytes.json"
      bad_utf8.write_bytes(b"\xff\xfe\x80\x81")
      self.assertEqual(load_test_timings(bad_utf8), {})

      huge_int_path = root / "huge_int.json"
      huge_int_str = "9" * 400
      _write_text(
          huge_int_path,
          f'{{"test_huge.py": {huge_int_str}, "test_ok.py": 2.5}}\n',
      )
      self.assertEqual(load_test_timings(huge_int_path), {"test_ok.py": 2.5})

  def test_cli_rejects_empty_and_whitespace_write_timings_with_or_without_shard(
      self,
  ) -> None:
    """RunTestsScript rejects empty or whitespace --write-timings flags fail-closed (BLOCKER-2, GH-679)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir) / "tests"
      _write_text(tests_dir / "test_one.py", _passing_suite_source("ONE"))

      for argv_extra in (
          ["--write-timings", ""],
          ["--write-timings", "   "],
          ["--shard", "1/2", "--write-timings", ""],
      ):
        with self.subTest(argv_extra=argv_extra):
          stdout = io.StringIO()
          stderr = io.StringIO()
          script = RunTestsScript()
          exit_code = script.execute(
              ["--tests-dir", str(tests_dir), "--no-host-pool", *argv_extra],
              stdout=stdout,
              stderr=stderr,
          )
          self.assertEqual(exit_code, 2)
          self.assertIn("--write-timings", stderr.getvalue())

  def test_select_lpt_shard_indices_validates_bounds_labels_and_weights(
      self,
  ) -> None:
    """select_lpt_shard_indices rejects invalid shard bounds, labels, and weights (BLOCKER-3, GH-679)."""
    from lib.test_timings import select_lpt_shard_indices

    valid_items = [("test_a.py", 1.0)]
    for bad_index, bad_total in (
        (True, 2),
        (1, True),
        ("1", 2),
        (1, "2"),
        (0, 2),
        (3, 2),
        (1, 0),
    ):
      with self.subTest(bad_index=bad_index, bad_total=bad_total):
        with self.assertRaises(ValueError):
          select_lpt_shard_indices(valid_items, bad_index, bad_total)  # type: ignore[arg-type]

    with self.assertRaises(ValueError):
      select_lpt_shard_indices([(123, 1.0)], 1, 2)  # type: ignore[list-item]

    for bad_weight in (True, False, -0.5, math.nan, math.inf, 10**400, "1.0"):
      with self.subTest(bad_weight=bad_weight):
        with self.assertRaises(ValueError):
          select_lpt_shard_indices([("test_a.py", bad_weight)], 1, 2)  # type: ignore[list-item]

  def test_resolve_module_weights_zero_byte_matched_modules_fall_back_to_median_duration(
      self,
  ) -> None:
    """resolve_module_weights uses median_duration when all matched files are 0 bytes (BLOCKER-3, GH-679)."""
    from lib.test_timings import resolve_module_weights

    with tempfile.TemporaryDirectory() as tmp_dir:
      tests_dir = Path(tmp_dir).resolve()
      mod_a = tests_dir / "test_a.py"
      mod_b = tests_dir / "test_b.py"
      mod_new = tests_dir / "test_new.py"
      _write_text(mod_a, "")
      _write_text(mod_b, "")
      _write_text(mod_new, "x" * 200)

      weights = resolve_module_weights(
          [mod_a, mod_b, mod_new],
          tests_dir,
          {"test_a.py": 4.0, "test_b.py": 10.0},
      )
      self.assertAlmostEqual(weights[mod_a], 4.0, places=6)
      self.assertAlmostEqual(weights[mod_b], 10.0, places=6)
      self.assertAlmostEqual(weights[mod_new], 7.0, places=6)

  def test_runner_skips_write_timings_when_run_is_cancelled_or_interrupted(
      self,
  ) -> None:
    """Cancelled or signal-interrupted runs preserve existing timings baseline untouched (BLOCKER-3, GH-679)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      _write_text(tests_dir / "test_a.py", "a" * 50)
      _write_text(tests_dir / "test_b.py", "b" * 50)
      baseline = root / "baseline.json"
      sentinel = '{\n  "sentinel.py": 5.5\n}\n'
      _write_text(baseline, sentinel)

      runner_holder: list[ParallelTestRunner] = []

      class _CancellingPopen:
        def __init__(self, _argv, **_kwargs):
          self.returncode = -signal.SIGTERM
          runner_holder[0]._interrupted_signal = signal.SIGTERM
          runner_holder[0]._cancel_event.set()

        def poll(self):
          return self.returncode

        def terminate(self):
          pass

        def communicate(self, timeout=None):
          return ("", "")

      runner = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              write_timings_file=baseline,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          popen_factory=_CancellingPopen,
          install_signal_handlers=False,
      )
      runner_holder.append(runner)
      summary = runner.run()
      self.assertEqual(summary.exit_code, 128 + signal.SIGTERM)
      self.assertGreater(summary.cancelled, 0)
      self.assertEqual(baseline.read_text(encoding="utf-8"), sentinel)

  def test_write_test_timings_normalizes_negative_zero(self) -> None:
    """write_test_timings normalizes -0.0 to canonical 0.0 in serialized JSON (NBO-3, GH-679)."""
    from lib.test_timings import write_test_timings

    with tempfile.TemporaryDirectory() as tmp_dir:
      out_path = Path(tmp_dir) / "timings.json"
      result = write_test_timings(out_path, {"test_zero.py": -0.0})
      self.assertEqual(result, {"test_zero.py": 0.0})
      self.assertFalse(math.copysign(1.0, result["test_zero.py"]) < 0.0)
      raw_text = out_path.read_text(encoding="utf-8")
      self.assertNotIn("-0.0", raw_text)
      self.assertIn('"test_zero.py": 0.0', raw_text)


class TestParallelRunnerWorkerTempDirIsolation(unittest.TestCase):
  """Hermetic tests for per-run worker TMPDIR isolation and cleanup (GH-844)."""

  def test_build_child_env_sets_worker_temp_vars_and_keeps_zero_arg_compat(
      self,
  ) -> None:
    """_build_child_env sets TMPDIR/TEMP/TMP when worker_tmp_dir is given and keeps zero-arg compat (GH-844)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      tests_dir.mkdir()
      inherited_tmp = str(root / "inherited_tmp")
      worker_tmp = root / "makeflow-test-run-unit"
      worker_tmp.mkdir()

      runner = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          base_env={
              "PATH": os.environ.get("PATH", ""),
              "TMPDIR": inherited_tmp,
              "TEMP": inherited_tmp,
              "TMP": inherited_tmp,
          },
          install_signal_handlers=False,
      )

      env_default = runner._build_child_env()
      self.assertEqual(env_default.get("TMPDIR"), inherited_tmp)

      env_isolated = runner._build_child_env(worker_tmp_dir=worker_tmp)
      self.assertEqual(env_isolated.get("TMPDIR"), str(worker_tmp))
      self.assertEqual(env_isolated.get("TEMP"), str(worker_tmp))
      self.assertEqual(env_isolated.get("TMP"), str(worker_tmp))

  def test_normal_run_isolates_worker_tmpdir_and_cleans_up_on_exit(self) -> None:
    """ParallelTestRunner assigns one per-run TMPDIR/TEMP/TMP to workers and removes it on exit (GH-844)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      outer_tmp = root / "outer_tmp"
      outer_tmp.mkdir()
      report_dir = root / "reports"
      report_dir.mkdir()

      for idx in (1, 2):
        report_file = report_dir / f"worker_{idx}.json"
        _write_text(
            tests_dir / f"test_worker_{idx}.py",
            (
                "import json, os, tempfile, unittest\n"
                "from pathlib import Path\n"
                f"class TestWorker{idx}(unittest.TestCase):\n"
                "  def test_record_temp_env(self):\n"
                "    tmpdir = os.environ.get('TMPDIR', '')\n"
                "    with tempfile.TemporaryDirectory() as inner:\n"
                "      Path(inner, 'data.txt').write_text('payload', encoding='utf-8')\n"
                "      inner_parent = str(Path(inner).resolve().parent)\n"
                "    # Leave a file directly in worker TMPDIR to verify parent dir cleanup.\n"
                f"    Path(tmpdir, 'artifact_{idx}.txt').write_text('leftover', encoding='utf-8')\n"
                "    payload = {\n"
                "        'TMPDIR': tmpdir,\n"
                "        'TEMP': os.environ.get('TEMP', ''),\n"
                "        'TMP': os.environ.get('TMP', ''),\n"
                "        'gettempdir': str(Path(tempfile.gettempdir()).resolve()),\n"
                "        'inner_parent': inner_parent,\n"
                "    }\n"
                f"    Path({str(report_file)!r}).write_text(json.dumps(payload), encoding='utf-8')\n"
            ),
        )

      parent_tmpdir_before = os.environ.get("TMPDIR")
      parent_temp_before = os.environ.get("TEMP")
      parent_tmp_before = os.environ.get("TMP")

      base_env = dict(os.environ)
      base_env["TMPDIR"] = str(outer_tmp)
      base_env["TEMP"] = str(outer_tmp)
      base_env["TMP"] = str(outer_tmp)

      summary = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=2,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          base_env=base_env,
          install_signal_handlers=False,
      ).run()

      self.assertEqual(summary.exit_code, 0)
      self.assertEqual(summary.passed, 2)
      self.assertEqual(os.environ.get("TMPDIR"), parent_tmpdir_before)
      self.assertEqual(os.environ.get("TEMP"), parent_temp_before)
      self.assertEqual(os.environ.get("TMP"), parent_tmp_before)

      w1 = json.loads((report_dir / "worker_1.json").read_text(encoding="utf-8"))
      w2 = json.loads((report_dir / "worker_2.json").read_text(encoding="utf-8"))
      run_tmp = Path(w1["TMPDIR"]).resolve()
      self.assertEqual(w1["TMPDIR"], w2["TMPDIR"])
      self.assertEqual(w1["TEMP"], w1["TMPDIR"])
      self.assertEqual(w1["TMP"], w1["TMPDIR"])
      self.assertEqual(w1["gettempdir"], str(run_tmp))
      self.assertEqual(w1["inner_parent"], str(run_tmp))
      self.assertEqual(run_tmp.parent, outer_tmp)
      self.assertTrue(run_tmp.name.startswith("makeflow-test-run-"))
      self.assertFalse(
          run_tmp.exists(),
          f"Per-run worker temp directory leaked after normal exit: {run_tmp}",
      )
      self.assertEqual(list(outer_tmp.iterdir()), [])

  def test_unwritable_base_env_tmpdir_falls_back_to_os_tempdir(self) -> None:
    """Invalid base_env TMPDIR falls back cleanly to default OS tempdir and still cleans up (GH-844)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      missing_parent = root / "missing_tmp_parent_does_not_exist"
      recorded_path_file = root / "recorded_tmp.txt"

      _write_text(
          tests_dir / "test_fallback.py",
          (
              "import os, unittest\n"
              "from pathlib import Path\n"
              "class TestFallback(unittest.TestCase):\n"
              "  def test_ok(self):\n"
              "    worker_tmp = os.environ['TMPDIR']\n"
              "    self.assertTrue(os.path.isdir(worker_tmp))\n"
              f"    Path({str(recorded_path_file)!r}).write_text(worker_tmp, encoding='utf-8')\n"
          ),
      )

      base_env = dict(os.environ)
      base_env["TMPDIR"] = str(missing_parent)
      base_env["TEMP"] = str(missing_parent)
      base_env["TMP"] = str(missing_parent)

      summary = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          base_env=base_env,
          install_signal_handlers=False,
      ).run()

      self.assertEqual(summary.exit_code, 0)
      worker_tmp = Path(recorded_path_file.read_text(encoding="utf-8").strip())
      self.assertTrue(worker_tmp.name.startswith("makeflow-test-run-"))
      self.assertFalse(worker_tmp.exists())

  def test_host_test_lock_coordination_unaffected_by_worker_tmpdir(self) -> None:
    """WithHostLockScript and resolve_host_lock_dir remain unaffected by per-run worker TMPDIR (GH-844)."""
    from lib.concurrency_gate import resolve_host_lock_dir
    from lib.host_lock import WithHostLockScript

    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      host_tmp = root / "host_tmp"
      host_tmp.mkdir()
      worker_outer_tmp = root / "worker_outer_tmp"
      worker_outer_tmp.mkdir()
      recorded_worker_tmp = root / "worker_tmp.txt"

      _write_text(
          tests_dir / "test_under_host_lock.py",
          (
              "import os, unittest\n"
              "from pathlib import Path\n"
              "class TestUnderHostLock(unittest.TestCase):\n"
              "  def test_check(self):\n"
              f"    Path({str(recorded_worker_tmp)!r}).write_text(os.environ['TMPDIR'], encoding='utf-8')\n"
          ),
      )

      host_env = dict(os.environ)
      host_env.pop("WORKFLOW_HOST_LOCK_DIR", None)
      host_env.pop("MAKEFLOW_TEST_LOCK_HELD", None)
      host_env.pop("MAKEFLOW_DISABLE_TEST_LOCK", None)
      host_env["TMPDIR"] = str(host_tmp)
      expected_host_lock_root = Path(resolve_host_lock_dir(None, env=host_env))
      expected_slot = expected_host_lock_root / "pools" / "make-test" / "slot-0.lock"
      observed_slot_exists: list[bool] = []

      def _wrapped_runner(_cmd: list[str], child_env: dict[str, str]) -> int:
        observed_slot_exists.append(expected_slot.is_dir())
        runner_env = dict(child_env)
        runner_env["TMPDIR"] = str(worker_outer_tmp)
        runner_env["TEMP"] = str(worker_outer_tmp)
        runner_env["TMP"] = str(worker_outer_tmp)
        summary = ParallelTestRunner(
            RunnerConfig(
                tests_dir=tests_dir,
                jobs=1,
                python_executable=sys.executable,
                host_lock_dir=None,
            ),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
            base_env=runner_env,
            install_signal_handlers=False,
        ).run()
        return summary.exit_code

      out = io.StringIO()
      err = io.StringIO()
      code = WithHostLockScript(
          env=host_env,
          runner_fn=_wrapped_runner,
          register_signal_trap=False,
      ).execute(
          args=["--repo-root", str(root), "--", "dummy-test-cmd"],
          stdout=out,
          stderr=err,
      )

      self.assertEqual(code, 0, f"STDERR:\n{err.getvalue()}")
      self.assertEqual(observed_slot_exists, [True])
      self.assertFalse(expected_slot.exists(), "Host lock slot must release on exit")
      self.assertEqual(
          Path(resolve_host_lock_dir(None, env=host_env)),
          expected_host_lock_root,
      )
      worker_tmp = Path(recorded_worker_tmp.read_text(encoding="utf-8").strip())
      self.assertEqual(worker_tmp.resolve().parent, worker_outer_tmp)
      self.assertFalse(worker_tmp.exists())
      self.assertEqual(list(worker_outer_tmp.iterdir()), [])

  def test_failfast_sigterm_removes_leaked_worker_temp_files_and_readonly_subdirs(
      self,
  ) -> None:
    """--failfast SIGTERM teardown removes worker temp trees including read-only subdirs (GH-844)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      outer_tmp = root / "outer_tmp"
      outer_tmp.mkdir()
      slow_pid_file = root / "slow.pid"
      slow_tmp_file = root / "slow.tmp_path"
      slow_ready_file = root / "slow.ready"

      _write_text(
          tests_dir / "test_slow_writer.py",
          (
              "import os, tempfile, time, unittest\n"
              "from pathlib import Path\n"
              "class TestSlowWriter(unittest.TestCase):\n"
              "  def test_write_and_sleep(self):\n"
              "    with tempfile.TemporaryDirectory() as work_dir:\n"
              "      locked_dir = Path(work_dir) / 'readonly_sub'\n"
              "      locked_dir.mkdir()\n"
              "      locked_file = locked_dir / 'db.sqlite'\n"
              "      locked_file.write_bytes(b'sqlite-bytes' * 128)\n"
              "      os.chmod(locked_file, 0o400)\n"
              "      os.chmod(locked_dir, 0o500)\n"
              f"      Path({str(slow_pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
              f"      Path({str(slow_tmp_file)!r}).write_text(work_dir, encoding='utf-8')\n"
              f"      Path({str(slow_ready_file)!r}).write_text('ready', encoding='utf-8')\n"
              "      time.sleep(12)\n"
              "# " + ("S" * 600) + "\n"
          ),
      )
      _write_text(
          tests_dir / "test_fast_fail.py",
          (
              "import os, time, unittest\n"
              "class TestFastFail(unittest.TestCase):\n"
              "  def test_fail(self):\n"
              "    deadline = time.monotonic() + 5.0\n"
              f"    while not os.path.isfile({str(slow_ready_file)!r}) and time.monotonic() < deadline:\n"
              "      time.sleep(0.02)\n"
              '    self.fail("FAILFAST_TMP_TRIGGER")\n'
              "# " + ("F" * 300) + "\n"
          ),
      )

      base_env = dict(os.environ)
      base_env["TMPDIR"] = str(outer_tmp)
      base_env["TEMP"] = str(outer_tmp)
      base_env["TMP"] = str(outer_tmp)

      summary = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=2,
              failfast=True,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          base_env=base_env,
          install_signal_handlers=False,
      ).run()

      self.assertEqual(summary.exit_code, 1)
      slow_pid = int(slow_pid_file.read_text(encoding="utf-8").strip())
      self.assertFalse(_is_pid_alive(slow_pid))
      worker_inner_dir = Path(slow_tmp_file.read_text(encoding="utf-8").strip())
      self.assertFalse(
          worker_inner_dir.exists(),
          f"Leaked worker temp dir survived SIGTERM teardown: {worker_inner_dir}",
      )
      self.assertEqual(
          list(outer_tmp.iterdir()),
          [],
          f"Leaked per-run temp dirs in {outer_tmp}",
      )

  def test_failfast_sigkill_escalation_removes_leaked_worker_temp_files(
      self,
  ) -> None:
    """--failfast SIGKILL escalation removes worker temp trees after stubborn child exits (GH-844)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      outer_tmp = root / "outer_tmp"
      outer_tmp.mkdir()
      stubborn_pid_file = root / "stubborn.pid"
      stubborn_tmp_file = root / "stubborn.tmp_path"
      stubborn_ready_file = root / "stubborn.ready"

      _write_text(
          tests_dir / "test_stubborn_writer.py",
          (
              "import os, signal, tempfile, time, unittest\n"
              "from pathlib import Path\n"
              "class TestStubbornWriter(unittest.TestCase):\n"
              "  def test_ignore_sigterm_and_write(self):\n"
              "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
              "    with tempfile.TemporaryDirectory() as work_dir:\n"
              "      locked_dir = Path(work_dir) / 'readonly_sub'\n"
              "      locked_dir.mkdir()\n"
              "      (locked_dir / 'artifact.db').write_bytes(b'abc' * 256)\n"
              "      os.chmod(locked_dir, 0o500)\n"
              f"      Path({str(stubborn_pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
              f"      Path({str(stubborn_tmp_file)!r}).write_text(work_dir, encoding='utf-8')\n"
              f"      Path({str(stubborn_ready_file)!r}).write_text('ready', encoding='utf-8')\n"
              "      time.sleep(12)\n"
              "# " + ("X" * 600) + "\n"
          ),
      )
      _write_text(
          tests_dir / "test_trigger_fail.py",
          (
              "import os, time, unittest\n"
              "class TestTriggerFail(unittest.TestCase):\n"
              "  def test_fail(self):\n"
              "    deadline = time.monotonic() + 5.0\n"
              f"    while not os.path.isfile({str(stubborn_ready_file)!r}) and time.monotonic() < deadline:\n"
              "      time.sleep(0.02)\n"
              '    self.fail("STUBBORN_TMP_TRIGGER")\n'
              "# " + ("Y" * 300) + "\n"
          ),
      )

      base_env = dict(os.environ)
      base_env["TMPDIR"] = str(outer_tmp)
      base_env["TEMP"] = str(outer_tmp)
      base_env["TMP"] = str(outer_tmp)

      summary = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=2,
              failfast=True,
              python_executable=sys.executable,
              terminate_timeout=0.3,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          base_env=base_env,
          install_signal_handlers=False,
      ).run()

      self.assertEqual(summary.exit_code, 1)
      stubborn_pid = int(stubborn_pid_file.read_text(encoding="utf-8").strip())
      self.assertFalse(_is_pid_alive(stubborn_pid))
      worker_inner_dir = Path(
          stubborn_tmp_file.read_text(encoding="utf-8").strip()
      )
      self.assertFalse(worker_inner_dir.exists())
      self.assertEqual(list(outer_tmp.iterdir()), [])

  def test_sigterm_and_sigint_to_runner_remove_worker_temp_dir_cleanly(
      self,
  ) -> None:
    """Sending SIGTERM or SIGINT to scripts/run_tests.py removes per-run worker temp directories (GH-844)."""
    script_path = Path(_REPO_ROOT) / "scripts" / "run_tests.py"
    for sig in (signal.SIGTERM, signal.SIGINT):
      with self.subTest(signal=sig.name):
        with tempfile.TemporaryDirectory() as tmp_dir:
          root = Path(tmp_dir).resolve()
          tests_dir = root / "tests"
          outer_tmp = root / "outer_tmp"
          outer_tmp.mkdir()
          pid_files = []
          ready_files = []
          tmp_record_files = []
          for idx in (1, 2):
            pid_file = root / f"worker_{idx}.pid"
            ready_file = root / f"worker_{idx}.ready"
            tmp_rec = root / f"worker_{idx}.tmp_path"
            pid_files.append(pid_file)
            ready_files.append(ready_file)
            tmp_record_files.append(tmp_rec)
            _write_text(
                tests_dir / f"test_sig_sleep_{idx}.py",
                (
                    "import os, tempfile, time, unittest\n"
                    "from pathlib import Path\n"
                    f"class TestSigSleep{idx}(unittest.TestCase):\n"
                    "  def test_sleep(self):\n"
                    "    with tempfile.TemporaryDirectory() as work_dir:\n"
                    "      locked = Path(work_dir) / 'ro_dir'\n"
                    "      locked.mkdir()\n"
                    "      (locked / 'copy.db').write_bytes(b'db' * 128)\n"
                    "      os.chmod(locked, 0o500)\n"
                    f"      Path({str(pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
                    f"      Path({str(tmp_rec)!r}).write_text(work_dir, encoding='utf-8')\n"
                    f"      Path({str(ready_file)!r}).write_text('ready', encoding='utf-8')\n"
                    "      time.sleep(12)\n"
                ),
            )

          proc_env = dict(os.environ)
          proc_env["TMPDIR"] = str(outer_tmp)
          proc_env["TEMP"] = str(outer_tmp)
          proc_env["TMP"] = str(outer_tmp)
          proc = subprocess.Popen(
              [
                  sys.executable,
                  str(script_path),
                  "--tests-dir",
                  str(tests_dir),
                  "--jobs",
                  "2",
                  "--no-host-pool",
              ],
              cwd=_REPO_ROOT,
              env=proc_env,
              stdout=subprocess.PIPE,
              stderr=subprocess.PIPE,
              text=True,
          )
          try:
            self.assertTrue(
                _wait_for_paths(tuple(ready_files), timeout_seconds=5.0),
                f"Workers did not reach ready state before {sig.name}",
            )
            proc.send_signal(sig)
            stdout_text, stderr_text = proc.communicate(timeout=10)
          finally:
            if proc.poll() is None:
              proc.kill()
              proc.communicate(timeout=5)

          self.assertEqual(
              proc.returncode,
              128 + sig,
              f"Expected {128 + sig} for {sig.name}, got {proc.returncode}\n"
              f"STDOUT:\n{stdout_text}\nSTDERR:\n{stderr_text}",
          )
          for pid_file in pid_files:
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())
            self.assertFalse(_is_pid_alive(child_pid))
          for tmp_rec in tmp_record_files:
            leaked_dir = Path(tmp_rec.read_text(encoding="utf-8").strip())
            self.assertFalse(leaked_dir.exists())
          self.assertEqual(
              list(outer_tmp.iterdir()),
              [],
              f"Leaked per-run temp dirs after {sig.name}",
          )

  def test_exception_during_run_cleans_up_worker_temp_dir(self) -> None:
    """Unhandled exception inside ParallelTestRunner.run removes per-run temp dir before propagating (GH-844)."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      outer_tmp = root / "outer_tmp"
      outer_tmp.mkdir()
      _write_text(tests_dir / "test_boom.py", "import unittest\n")

      observed_tmp: list[str] = []

      def _exploding_popen(_argv, **kwargs):
        env = kwargs.get("env") or {}
        worker_tmp = Path(env["TMPDIR"])
        observed_tmp.append(str(worker_tmp))
        locked = worker_tmp / "readonly_artifact"
        locked.mkdir()
        (locked / "data.bin").write_bytes(b"boom")
        os.chmod(locked, 0o500)
        raise RuntimeError("BOOM_POPEN")

      base_env = dict(os.environ)
      base_env["TMPDIR"] = str(outer_tmp)
      base_env["TEMP"] = str(outer_tmp)
      base_env["TMP"] = str(outer_tmp)

      runner = ParallelTestRunner(
          RunnerConfig(
              tests_dir=tests_dir,
              jobs=1,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          popen_factory=_exploding_popen,
          base_env=base_env,
          install_signal_handlers=False,
      )

      with self.assertRaisesRegex(RuntimeError, "BOOM_POPEN"):
        runner.run()

      self.assertEqual(len(observed_tmp), 1)
      self.assertFalse(Path(observed_tmp[0]).exists())
      self.assertEqual(list(outer_tmp.iterdir()), [])

  def test_cleanup_falls_back_to_rmtree_when_temporary_directory_cleanup_raises(
      self,
  ) -> None:
    """When TemporaryDirectory.cleanup raises OSError, best-effort chmod + rmtree removes worker temp dir without altering symlink targets (GH-844)."""
    import stat

    with tempfile.TemporaryDirectory() as tmp_dir:
      root = Path(tmp_dir).resolve()
      tests_dir = root / "tests"
      outer_tmp = root / "outer_tmp"
      outer_tmp.mkdir()
      recorded_tmp = root / "worker_tmp.txt"
      ext_dir = root / "external_ro_dir"
      ext_dir.mkdir()
      ext_file = root / "external_ro_file.txt"
      ext_file.write_text("keep-readonly", encoding="utf-8")
      os.chmod(ext_file, 0o400)
      os.chmod(ext_dir, 0o500)

      try:
        _write_text(
            tests_dir / "test_ro_leftover.py",
            (
                "import os, unittest\n"
                "from pathlib import Path\n"
                "class TestReadOnlyLeftover(unittest.TestCase):\n"
                "  def test_create_readonly_tree(self):\n"
                "    wtmp = Path(os.environ['TMPDIR'])\n"
                "    ro_dir = wtmp / 'locked_subdir'\n"
                "    ro_dir.mkdir()\n"
                "    ro_file = ro_dir / 'locked.db'\n"
                "    ro_file.write_bytes(b'data')\n"
                "    os.chmod(ro_file, 0o400)\n"
                "    os.chmod(ro_dir, 0o500)\n"
                f"    os.symlink({str(ext_dir)!r}, str(wtmp / 'ext_dir_link'))\n"
                f"    os.symlink({str(ext_file)!r}, str(wtmp / 'ext_file_link'))\n"
                f"    Path({str(recorded_tmp)!r}).write_text(str(wtmp), encoding='utf-8')\n"
            ),
        )

        base_env = dict(os.environ)
        base_env["TMPDIR"] = str(outer_tmp)
        base_env["TEMP"] = str(outer_tmp)
        base_env["TMP"] = str(outer_tmp)

        orig_cleanup = tempfile.TemporaryDirectory.cleanup
        failed_targets: list[str] = []

        def _failing_worker_cleanup(
            self_td: tempfile.TemporaryDirectory,
        ) -> None:
          if Path(self_td.name).name.startswith("makeflow-test-run-"):
            failed_targets.append(self_td.name)
            raise PermissionError(
                f"Simulated cleanup failure for {self_td.name}"
            )
          orig_cleanup(self_td)

        with mock.patch.object(
            tempfile.TemporaryDirectory,
            "cleanup",
            new=_failing_worker_cleanup,
        ):
          summary = ParallelTestRunner(
              RunnerConfig(
                  tests_dir=tests_dir,
                  jobs=1,
                  python_executable=sys.executable,
                  host_lock_dir=None,
              ),
              stdout=io.StringIO(),
              stderr=io.StringIO(),
              base_env=base_env,
              install_signal_handlers=False,
          ).run()

        self.assertEqual(summary.exit_code, 0)
        self.assertEqual(len(failed_targets), 1)
        worker_tmp = Path(recorded_tmp.read_text(encoding="utf-8").strip())
        self.assertFalse(worker_tmp.exists())
        self.assertEqual(list(outer_tmp.iterdir()), [])
        self.assertTrue(ext_dir.is_dir())
        self.assertTrue(ext_file.is_file())
        self.assertEqual(stat.S_IMODE(ext_dir.stat().st_mode), 0o500)
        self.assertEqual(stat.S_IMODE(ext_file.stat().st_mode), 0o400)
      finally:
        os.chmod(ext_dir, 0o700)
        os.chmod(ext_file, 0o600)

  def test_terminate_active_subprocesses_waits_for_sigkilled_child_to_exit(
      self,
  ) -> None:
    """_terminate_active_subprocesses(wait_for_exit=True) waits via poll() after SIGKILL without proc.wait() (GH-844)."""

    class _DelayedKillPopen:
      def __init__(self) -> None:
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False
        self.wait_called = False
        self._polls_after_kill = 0

      def poll(self) -> int | None:
        if self.killed and self.returncode is None:
          self._polls_after_kill += 1
          if self._polls_after_kill >= 2:
            self.returncode = -9
        return self.returncode

      def terminate(self) -> None:
        self.terminated = True

      def kill(self) -> None:
        self.killed = True

      def wait(self, timeout: float | None = None) -> int:
        self.wait_called = True
        raise AssertionError("proc.wait() must never be called on PIPE subprocesses")

    with tempfile.TemporaryDirectory() as tmp_dir:
      runner = ParallelTestRunner(
          RunnerConfig(
              tests_dir=Path(tmp_dir),
              jobs=1,
              terminate_timeout=0.05,
              python_executable=sys.executable,
              host_lock_dir=None,
          ),
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          install_signal_handlers=False,
      )
      fake_proc = _DelayedKillPopen()
      runner._active_procs.add(fake_proc)  # type: ignore[arg-type]

      runner._terminate_active_subprocesses(wait_for_exit=True)

      self.assertTrue(fake_proc.terminated)
      self.assertTrue(fake_proc.killed)
      self.assertEqual(fake_proc.returncode, -9)
      self.assertFalse(fake_proc.wait_called)


if __name__ == "__main__":
  unittest.main()

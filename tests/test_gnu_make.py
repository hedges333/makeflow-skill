#!/usr/bin/env python3
"""Hermetic unit tests for GNU Make detection, fallback, and fail-fast gates (GH-401)."""

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)


def _write_fake_binary(directory: str, name: str, script_body: str) -> str:
  """Writes an executable POSIX shell shim inside a temporary directory."""
  path = os.path.join(directory, name)
  with open(path, "w", encoding="utf-8") as fh:
    fh.write("#!/bin/sh\n" + script_body + "\n")
  os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
  return path


class TestGnuMakeResolver(unittest.TestCase):
  """Tests lib.gnu_make version parsing, probing, and MAKE/gmake/make resolution."""

  def test_parse_gnu_make_version(self) -> None:
    """Parses GNU Make major.minor versions and rejects non-GNU version text."""
    from lib.gnu_make import parse_gnu_make_version

    self.assertEqual(
        parse_gnu_make_version("GNU Make 4.4.1\nBuilt for x86_64-pc-linux-gnu\n"),
        (4, 4),
    )
    self.assertEqual(
        parse_gnu_make_version("GNU Make 3.81\nCopyright (C) 2006\n"),
        (3, 81),
    )
    self.assertEqual(parse_gnu_make_version("GNU Make 3.80\n"), (3, 80))
    self.assertIsNone(parse_gnu_make_version("bmake: illegal option -- -\n"))
    self.assertIsNone(parse_gnu_make_version(""))

  def test_is_gnu_make_accepts_3_81_and_rejects_outdated_or_non_gnu(self) -> None:
    """Verifies is_gnu_make enforces GNU Make 3.81+ and rejects BSD or broken binaries."""
    from lib.gnu_make import GnuMakeProbeResult, is_gnu_make

    with tempfile.TemporaryDirectory() as bin_dir:
      ok_bin = _write_fake_binary(
          bin_dir,
          "make_381",
          'echo "GNU Make 3.81"\necho "Built for apple-darwin"',
      )
      old_bin = _write_fake_binary(
          bin_dir,
          "make_380",
          'echo "GNU Make 3.80"',
      )
      bsd_bin = _write_fake_binary(
          bin_dir,
          "bmake_fake",
          'echo "usage: make [-BeikNnqrstWw]" >&2\nexit 2',
      )
      missing_bin = os.path.join(bin_dir, "does_not_exist")

      probe = is_gnu_make(ok_bin)
      self.assertIsInstance(probe, GnuMakeProbeResult)
      assert probe is not None
      self.assertEqual(probe.executable, ok_bin)
      self.assertEqual(probe.version, (3, 81))
      self.assertIn("GNU Make 3.81", probe.version_line)

      self.assertIsNone(is_gnu_make(old_bin))
      self.assertIsNone(is_gnu_make(bsd_bin))
      self.assertIsNone(is_gnu_make(missing_bin))

  def test_is_gnu_make_handles_empty_timeout_and_stderr_fallback(self) -> None:
    """Rejects blank paths and timeouts while accepting GNU Make output on stderr."""
    from lib.gnu_make import is_gnu_make

    self.assertIsNone(is_gnu_make(""))
    self.assertIsNone(is_gnu_make("   "))

    with tempfile.TemporaryDirectory() as bin_dir:
      stderr_bin = _write_fake_binary(
          bin_dir,
          "stderr_make",
          'echo "GNU Make 4.4.1" >&2',
      )
      probe = is_gnu_make(stderr_bin)
      self.assertIsNotNone(probe)
      assert probe is not None
      self.assertEqual(probe.version, (4, 4))

    with mock.patch(
        "lib.gnu_make.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["make", "--version"], timeout=5.0),
    ):
      self.assertIsNone(is_gnu_make("/usr/bin/make"))

  def test_resolve_gnu_make_prefers_gnu_make_over_gnu_gmake_when_make_unset(self) -> None:
    """Prefers GNU make before falling back to gmake when MAKE is unset."""
    from lib.gnu_make import resolve_gnu_make

    with tempfile.TemporaryDirectory() as bin_dir:
      make_bin = _write_fake_binary(bin_dir, "make", 'echo "GNU Make 4.4.1"')
      _write_fake_binary(bin_dir, "gmake", 'echo "GNU Make 4.3"')
      self.assertEqual(resolve_gnu_make(env={"PATH": bin_dir}), make_bin)

  def test_resolve_gnu_make_prefers_explicit_make_override(self) -> None:
    """Uses MAKE env override when it points to a valid GNU Make 3.81+ binary."""
    from lib.gnu_make import resolve_gnu_make

    with tempfile.TemporaryDirectory() as bin_dir:
      custom_bin = _write_fake_binary(
          bin_dir, "custom_gmake", 'echo "GNU Make 4.4.1"'
      )
      _write_fake_binary(bin_dir, "gmake", 'echo "GNU Make 4.3"')
      _write_fake_binary(bin_dir, "make", 'echo "GNU Make 4.2"')

      env = {"PATH": bin_dir, "MAKE": custom_bin}
      self.assertEqual(resolve_gnu_make(env=env), custom_bin)

  def test_resolve_gnu_make_falls_back_to_gmake_when_make_is_non_gnu(self) -> None:
    """Selects gmake when make is BSD make or when MAKE points to non-GNU make."""
    from lib.gnu_make import resolve_gnu_make

    with tempfile.TemporaryDirectory() as bin_dir:
      bsd_make = _write_fake_binary(
          bin_dir, "make", 'echo "BSD make" >&2\nexit 1'
      )
      gmake_bin = _write_fake_binary(bin_dir, "gmake", 'echo "GNU Make 4.4.1"')

      self.assertEqual(resolve_gnu_make(env={"PATH": bin_dir}), gmake_bin)
      self.assertEqual(
          resolve_gnu_make(env={"PATH": bin_dir, "MAKE": bsd_make}),
          gmake_bin,
      )

  def test_resolve_gnu_make_uses_make_when_gmake_absent(self) -> None:
    """Selects GNU make on PATH when gmake is not installed."""
    from lib.gnu_make import resolve_gnu_make

    with tempfile.TemporaryDirectory() as bin_dir:
      make_bin = _write_fake_binary(bin_dir, "make", 'echo "GNU Make 3.81"')
      self.assertEqual(resolve_gnu_make(env={"PATH": bin_dir}), make_bin)

  def test_resolve_gnu_make_returns_none_when_missing_or_outdated(self) -> None:
    """Returns None when no GNU Make 3.81+ executable exists on PATH."""
    from lib.gnu_make import resolve_gnu_make

    with tempfile.TemporaryDirectory() as empty_dir:
      self.assertIsNone(resolve_gnu_make(env={"PATH": empty_dir}))

    with tempfile.TemporaryDirectory() as old_dir:
      _write_fake_binary(old_dir, "make", 'echo "GNU Make 3.80"')
      self.assertIsNone(resolve_gnu_make(env={"PATH": old_dir}))

  def test_format_missing_gnu_make_guidance_includes_install_hints(self) -> None:
    """Includes version requirement and cross-platform install hints."""
    from lib.gnu_make import format_missing_gnu_make_guidance

    msg = format_missing_gnu_make_guidance("running .workflow/state/Makefile")
    self.assertIn("GNU Make 3.81+", msg)
    self.assertIn("running .workflow/state/Makefile", msg)
    self.assertIn("apt install make", msg)
    self.assertIn("xcode-select --install", msg)
    self.assertIn("pkg install gmake", msg)


class TestStateMachineAndRegressionGmakeFallback(unittest.TestCase):
  """Tests gmake fallback and missing-make blocking in state_machine and regression_gate."""

  def test_run_makefile_advance_uses_resolved_gmake_and_preserves_breadcrumbs(self) -> None:
    """Spawns the resolved gmake executable and preserves GH-416 success breadcrumbs."""
    from lib.gates.state_machine import run_makefile_advance

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      mk_path = os.path.join(state_dir, "Makefile")
      with open(mk_path, "w", encoding="utf-8") as fh:
        fh.write("ticket-assigned:\n\t@true\n")

      fake_proc = mock.MagicMock()
      fake_proc.communicate.return_value = ("", "")
      fake_proc.returncode = 0
      fake_proc.poll.return_value = 0
      fake_proc.stdout = None
      fake_proc.stderr = None

      with (
          mock.patch(
              "lib.gates.state_machine.resolve_gnu_make",
              return_value="/usr/local/bin/gmake",
          ),
          mock.patch("lib.gates.state_machine.subprocess.Popen", return_value=fake_proc) as mock_popen,
      ):
        ok, msg = run_makefile_advance(
            "T00",
            "T10",
            workspace_dir=ws_dir,
            state_dir=state_dir,
        )

      self.assertTrue(ok)
      self.assertIn("SUCCESS: Target transition T00 -> T10 passed.", msg)
      self.assertIn("Reference manual:", msg)
      called_cmd = mock_popen.call_args[0][0]
      self.assertEqual(called_cmd[0], "/usr/local/bin/gmake")
      self.assertEqual(called_cmd[1:5], ["-s", "-f", mk_path, "ticket-assigned"])

  def test_run_makefile_advance_blocks_cleanly_when_gnu_make_missing(self) -> None:
    """Returns BLOCKED with install hints instead of spawning make when unavailable."""
    from lib.gates.state_machine import run_makefile_advance

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      with open(os.path.join(state_dir, "Makefile"), "w", encoding="utf-8") as fh:
        fh.write("ticket-assigned:\n\t@true\n")

      with (
          mock.patch("lib.gates.state_machine.resolve_gnu_make", return_value=None),
          mock.patch("lib.gates.state_machine.subprocess.Popen") as mock_popen,
      ):
        ok, msg = run_makefile_advance(
            "T00",
            "T10",
            workspace_dir=ws_dir,
            state_dir=state_dir,
        )

      self.assertFalse(ok)
      self.assertTrue(msg.startswith("BLOCKED:"))
      self.assertIn("GNU Make 3.81+", msg)
      self.assertIn("apt install make", msg)
      self.assertIn("xcode-select --install", msg)
      self.assertIn("pkg install gmake", msg)
      mock_popen.assert_not_called()

  def test_resolve_regression_command_uses_gmake_and_quotes_custom_paths(self) -> None:
    """Uses gmake test, make test, or shell-quoted explicit MAKE path for Makefile test:."""
    from lib.guards.regression_gate import resolve_regression_command

    with tempfile.TemporaryDirectory() as repo_dir:
      with open(os.path.join(repo_dir, "Makefile"), "w", encoding="utf-8") as fh:
        fh.write("test:\n\t@true\n")

      with (
          mock.patch(
              "lib.guards.regression_gate.resolve_gnu_make",
              return_value="/usr/local/bin/gmake",
          ),
          mock.patch(
              "lib.guards.regression_gate.shutil.which",
              side_effect=lambda name: "/usr/local/bin/gmake" if name == "gmake" else None,
          ),
      ):
        _, _, cmd = resolve_regression_command(repo_dir)
      self.assertEqual(cmd, "gmake test")

      with (
          mock.patch(
              "lib.guards.regression_gate.resolve_gnu_make",
              return_value="/usr/bin/make",
          ),
          mock.patch(
              "lib.guards.regression_gate.shutil.which",
              side_effect=lambda name: "/usr/bin/make" if name == "make" else None,
          ),
      ):
        _, _, cmd = resolve_regression_command(repo_dir)
      self.assertEqual(cmd, "make test")

      with (
          mock.patch(
              "lib.guards.regression_gate.resolve_gnu_make",
              return_value="/opt/my tools/gmake",
          ),
          mock.patch("lib.guards.regression_gate.shutil.which", return_value=None),
      ):
        _, _, cmd = resolve_regression_command(repo_dir)
      self.assertEqual(cmd, "'/opt/my tools/gmake' test")

      with (
          mock.patch(
              "lib.guards.regression_gate.resolve_gnu_make",
              return_value="/opt/custom/bin/make",
          ),
          mock.patch(
              "lib.guards.regression_gate.shutil.which",
              side_effect=lambda name: "/usr/bin/make" if name == "make" else None,
          ),
      ):
        _, _, cmd = resolve_regression_command(repo_dir)
      self.assertEqual(cmd, "/opt/custom/bin/make test")

      with mock.patch(
          "lib.guards.regression_gate.resolve_gnu_make", return_value=None
      ):
        _, _, cmd = resolve_regression_command(repo_dir)
      self.assertEqual(cmd, "make test")


class TestInitMakefileAndSessionStartGnuMakeChecks(unittest.TestCase):
  """Tests fail-fast init-makefile reflex and fail-open SessionStart warning."""

  def test_init_makefile_fails_fast_with_reflex_when_gnu_make_missing(self) -> None:
    """Emits exit 2 MISSING_GNU_MAKE reflex with T00 breadcrumbs and writes no Makefile."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as repo_dir:
      out_stream = io.StringIO()
      err_stream = io.StringIO()
      with mock.patch(
          "lib.gates.workflow_gates.resolve_gnu_make", return_value=None
      ):
        code = WorkflowGatesScript().execute(
            args=["--repo-root", repo_dir, "init-makefile", "--json"],
            stdout=out_stream,
            stderr=err_stream,
        )

      self.assertEqual(code, 2)
      self.assertFalse(
          os.path.exists(os.path.join(repo_dir, ".workflow", "state", "Makefile"))
      )
      payload = json.loads(err_stream.getvalue())
      self.assertEqual(payload["violation_code"], "MISSING_GNU_MAKE")
      self.assertEqual(payload["scar_id"], "SCAR-SYS-0006")
      self.assertIn("apt install make", payload["reflex"])
      self.assertIn("xcode-select --install", payload["reflex"])
      self.assertIn("pkg install gmake", payload["reflex"])
      self.assertIn("system_and_os.md", payload.get("scar_spoke", ""))
      self.assertIn("01_intake_and_branching.md", payload.get("phase_manual", ""))

  def test_init_makefile_succeeds_when_gmake_resolved(self) -> None:
    """Synthesizes .workflow/state/Makefile and emits GH-416 breadcrumbs when gmake exists."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as repo_dir:
      out_stream = io.StringIO()
      err_stream = io.StringIO()
      with mock.patch(
          "lib.gates.workflow_gates.resolve_gnu_make",
          return_value="/usr/local/bin/gmake",
      ):
        code = WorkflowGatesScript().execute(
            args=["--repo-root", repo_dir, "init-makefile"],
            stdout=out_stream,
            stderr=err_stream,
        )

      self.assertEqual(code, 0, msg=err_stream.getvalue())
      self.assertTrue(
          os.path.isfile(os.path.join(repo_dir, ".workflow", "state", "Makefile"))
      )
      self.assertIn("Reference manual:", out_stream.getvalue())

  def test_session_start_warns_fail_open_when_gnu_make_missing(self) -> None:
    """Stays fail-open (exit 0), warns in systemMessage, and preserves GH-416 fields."""
    from lib.session_start import SessionStartScript

    with tempfile.TemporaryDirectory() as ws_dir:
      payload_str = json.dumps({"workspacePaths": [ws_dir]})
      out_stream = io.StringIO()
      err_stream = io.StringIO()
      with mock.patch(
          "lib.session_start.resolve_gnu_make", return_value=None
      ):
        code = SessionStartScript().execute(
            args=[],
            stdout=out_stream,
            stderr=err_stream,
            stdin=io.StringIO(payload_str),
        )

      self.assertEqual(code, 0)
      resp = json.loads(out_stream.getvalue())
      msg = resp["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn("WARNING:", msg)
      self.assertIn("GNU Make 3.81+", msg)
      self.assertIn("apt install make", msg)
      self.assertIn("xcode-select --install", msg)
      self.assertIn("pkg install gmake", msg)
      self.assertIn("Reference manual:", msg)
      self.assertTrue(resp.get("phaseManual"))
      self.assertIsInstance(resp.get("companionManuals"), list)

  def test_session_start_omits_warning_when_gnu_make_present(self) -> None:
    """Omits GNU Make warning when a verified GNU Make binary is available."""
    from lib.session_start import SessionStartScript

    with tempfile.TemporaryDirectory() as ws_dir:
      payload_str = json.dumps({"workspacePaths": [ws_dir]})
      out_stream = io.StringIO()
      err_stream = io.StringIO()
      with mock.patch(
          "lib.session_start.resolve_gnu_make", return_value="/usr/bin/make"
      ):
        code = SessionStartScript().execute(
            args=[],
            stdout=out_stream,
            stderr=err_stream,
            stdin=io.StringIO(payload_str),
        )

      self.assertEqual(code, 0)
      resp = json.loads(out_stream.getvalue())
      msg = resp["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertNotIn("GNU Make 3.81+", msg)


class TestInstallScriptAndReadmeGnuMake(unittest.TestCase):
  """Tests install.sh fail-fast GNU Make check and README.md prerequisite docs."""

  def _run_install_dry_run(
      self, path_dir: str, extra_env: dict = None
  ) -> subprocess.CompletedProcess:
    """Runs install.sh --dry-run with a hermetically isolated PATH."""
    env = {"HOME": path_dir, "PATH": path_dir}
    if extra_env:
      env.update(extra_env)
    bash_bin = shutil.which("bash") or "/bin/bash"
    return subprocess.run(
        [bash_bin, os.path.join(_REPO_ROOT, "install.sh"), "--dry-run"],
        cwd=_REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

  def test_install_sh_fails_fast_when_gnu_make_missing(self) -> None:
    """Exits non-zero with install hints when neither gmake nor make exists."""
    with tempfile.TemporaryDirectory() as bin_dir:
      proc = self._run_install_dry_run(bin_dir)

    self.assertNotEqual(proc.returncode, 0)
    self.assertIn("GNU Make 3.81+", proc.stderr)
    self.assertIn("apt install make", proc.stderr)
    self.assertIn("xcode-select --install", proc.stderr)
    self.assertIn("pkg install gmake", proc.stderr)
    self.assertNotIn("Dry run: will copy", proc.stdout)

  def test_install_sh_fails_fast_when_make_is_non_gnu_or_outdated(self) -> None:
    """Rejects BSD make and GNU Make 3.80 in install.sh."""
    with tempfile.TemporaryDirectory() as bsd_dir:
      _write_fake_binary(bsd_dir, "make", 'echo "bmake" >&2\nexit 2')
      bsd_proc = self._run_install_dry_run(bsd_dir)
    self.assertNotEqual(bsd_proc.returncode, 0)
    self.assertIn("GNU Make 3.81+", bsd_proc.stderr)

    with tempfile.TemporaryDirectory() as old_dir:
      _write_fake_binary(old_dir, "make", 'echo "GNU Make 3.80"')
      old_proc = self._run_install_dry_run(old_dir)
    self.assertNotEqual(old_proc.returncode, 0)
    self.assertIn("GNU Make 3.81+", old_proc.stderr)

    with tempfile.TemporaryDirectory() as dir_override:
      dir_proc = self._run_install_dry_run(
          dir_override, extra_env={"MAKE": dir_override}
      )
    self.assertNotEqual(dir_proc.returncode, 0)
    self.assertIn("GNU Make 3.81+", dir_proc.stderr)

  def test_install_sh_accepts_gmake_fallback_macos_381_and_make_override(self) -> None:
    """Succeeds when GNU Make 3.81+ is provided via gmake, make 3.81, or MAKE override."""
    with tempfile.TemporaryDirectory() as gmake_dir:
      _write_fake_binary(gmake_dir, "make", 'echo "bmake" >&2\nexit 2')
      _write_fake_binary(gmake_dir, "gmake", 'echo "GNU Make 4.4.1"')
      gmake_proc = self._run_install_dry_run(gmake_dir)
    self.assertEqual(gmake_proc.returncode, 0, msg=gmake_proc.stderr)

    with tempfile.TemporaryDirectory() as macos_dir:
      _write_fake_binary(macos_dir, "make", 'echo "GNU Make 3.81"')
      macos_proc = self._run_install_dry_run(macos_dir)
    self.assertEqual(macos_proc.returncode, 0, msg=macos_proc.stderr)

    with tempfile.TemporaryDirectory() as override_dir:
      custom_bin = _write_fake_binary(
          override_dir, "custom_gmake", 'echo "GNU Make 4.3"'
      )
      empty_path = os.path.join(override_dir, "empty_path")
      os.makedirs(empty_path)
      override_proc = self._run_install_dry_run(
          empty_path, extra_env={"MAKE": custom_bin}
      )
    self.assertEqual(override_proc.returncode, 0, msg=override_proc.stderr)

  def test_readme_documents_gnu_make_prerequisite(self) -> None:
    """Documents GNU Make 3.81+ requirement and macOS /usr/bin/make compatibility."""
    readme_path = os.path.join(_REPO_ROOT, "README.md")
    with open(readme_path, "r", encoding="utf-8") as fh:
      content = fh.read()

    self.assertIn("### Prerequisites", content)
    self.assertIn("GNU Make 3.81+", content)
    self.assertIn("/usr/bin/make", content)
    self.assertIn("gmake", content)


if __name__ == "__main__":
  unittest.main()

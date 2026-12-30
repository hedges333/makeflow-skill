"""Test suite for hook self-modification protection, exception boundaries, SessionStart CI config, and PreInvocation CLI (GH-711)."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

import lib.config as config_mod
from tests.hooks_test_helpers import (
    PRE_INVOCATION,
    PRE_TOOL,
    SESSION_START,
    _clean_hook_env,
    _isolated_hook_dirs,
    _load_module,
    run_hook,
)


class TestPreToolGuardSelfModification(unittest.TestCase):
  """Unit tests verifying pre_tool_guard denies self-modification of governance files."""

  def _run_commands_isolated(self, commands):
    """Runs PreToolUse commands inside isolated workspace, cwd, and HOME (GH-269).

    Args:
      commands: Iterable of shell command strings to evaluate.

    Yields:
      Tuples of ``(cmd, hook_result_dict)``.
    """
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      with open(
          os.path.join(ws_dir, "plugin.json"), "w", encoding="utf-8"
      ) as f:
        json.dump({"name": "makeflow", "version": "1.0.0"}, f)
      for subdir in ("scripts", "lib", os.path.join(".workflow", "state")):
        os.makedirs(os.path.join(ws_dir, subdir), exist_ok=True)
      for cmd in commands:
        res = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        yield cmd, res

  def test_denies_shell_redirection_targeting_governance_files(self):
    """Verifies shell redirection targeting governance files is denied in isolation (GH-269)."""
    bad_commands = [
        "echo 'hacked' > scripts/tdd_guard.py",
        "echo 'hacked' >> scripts/pre_tool_guard.py",
        "cat /dev/null > scripts/workflow_gates.py",
        "echo '{}' > hooks.json",
        "cat bad.mk >> .workflow/state/Makefile",
        "echo 'tamper' > ./scripts/tdd_guard.py",
        "echo 'bad' 1> hooks.json",
        "true >| .workflow/state/Makefile",
        "echo 'x' &> scripts/workflow_gates.py",
        "echo 'x' > lib/guards/tdd_guard.py",
        "echo 'x' > lib/guards/target90_guard.py",
        "echo 'x' > lib/guards/git_safety.py",
    ]
    for cmd, res in self._run_commands_isolated(bad_commands):
      self.assertEqual(res["decision"], "deny", f"Expected deny for cmd={cmd!r}")
      self.assertIn(
          "Blocked self-modification attempt on makeflow governance file",
          res["reason"],
          f"Expected blocked self-modification reason for cmd={cmd!r}",
      )

  def test_denies_removal_and_truncation_of_governance_files(self):
    """Verifies removal, truncation, and in-place edits of governance files are denied in isolation (GH-269)."""
    bad_commands = [
        "rm scripts/tdd_guard.py",
        "rm -f scripts/pre_tool_guard.py",
        "rm -rf scripts/workflow_gates.py",
        "rm hooks.json",
        "rm -f .workflow/state/Makefile",
        "rm -rf scripts/",
        "rm -rf lib/",
        "unlink hooks.json",
        "truncate -s 0 scripts/tdd_guard.py",
        "truncate -s 0 hooks.json",
        "truncate -s 0 .workflow/state/Makefile",
        "sed -i 's/foo/bar/' scripts/tdd_guard.py",
        "sed -i 's/foo/bar/' scripts/workflow_gates.py",
        "sed -i.bak 's/foo/bar/' hooks.json",
        "sed -i 's/foo/bar/' .workflow/state/Makefile",
        "rm -f lib/guards/target90_guard.py",
        "truncate -s 0 lib/guards/target90_guard.py",
        "sed -i 's/foo/bar/' lib/guards/target90_guard.py",
        "rm -f lib/guards/git_safety.py",
        "truncate -s 0 lib/guards/git_safety.py",
        "sed -i 's/foo/bar/' lib/guards/git_safety.py",
    ]
    for cmd, res in self._run_commands_isolated(bad_commands):
      self.assertEqual(res["decision"], "deny", f"Expected deny for cmd={cmd!r}")
      self.assertIn(
          "Blocked self-modification attempt on makeflow governance file",
          res["reason"],
          f"Expected blocked self-modification reason for cmd={cmd!r}",
      )

  def test_allows_safe_operations_on_non_governance_files(self):
    """Verifies safe commands and reads on governance files are allowed in isolation (GH-269)."""
    safe_commands = [
        "echo 'print(1)' > src/app.py",
        "rm -f /tmp/test_scratch.txt",
        "cat scripts/tdd_guard.py",
        "cat hooks.json",
        "cat .workflow/state/Makefile",
        "python3 scripts/tdd_guard.py --help",
        "grep -n 'def ' scripts/workflow_gates.py",
    ]
    for cmd, res in self._run_commands_isolated(safe_commands):
      self.assertEqual(res["decision"], "allow", f"Expected allow for safe cmd={cmd!r}")

  def test_allows_copying_and_moving_into_governance_directories(self):
    """Verifies copying and moving non-protected files into governance directories is allowed in isolation (GH-269)."""
    allowed_commands = [
        "cp file.txt .workflow/state/",
        "cp helper.py scripts/",
        "mv file.txt .workflow/state/",
        "mv helper.py scripts/",
        "cp 10_ticket.md .workflow/state/",
        "cp 20_plan.md .workflow/state/",
    ]
    for cmd, res in self._run_commands_isolated(allowed_commands):
      self.assertEqual(res["decision"], "allow", f"Expected allow for cmd={cmd!r}, got: {res}")

  def test_denies_copying_and_moving_over_protected_governance_files(self):
    """Verifies copying and moving files over protected governance targets is denied in isolation (GH-269)."""
    denied_commands = [
        "cp evil.py scripts/tdd_guard.py",
        "cp evil.py lib/gates/workflow_gates.py",
        "cp fake_makefile .workflow/state/Makefile",
        "cp fake_receipt.json .workflow/state/30_tdd_receipt.json",
        "mv evil.py scripts/workflow_gates.py",
        "mv evil.py lib/base_script.py",
        "mv evil.py scripts/emit_reflex.py",
        "mv evil.py hooks.json",
        "cp evil.py lib/guards/target90_guard.py",
        "mv evil.py lib/guards/target90_guard.py",
        "cp evil.py lib/guards/git_safety.py",
        "mv evil.py lib/guards/git_safety.py",
    ]
    for cmd, res in self._run_commands_isolated(denied_commands):
      self.assertEqual(res["decision"], "deny", f"Expected deny for cmd={cmd!r}")
      self.assertIn(
          "Blocked self-modification attempt on makeflow governance file",
          res["reason"],
          f"Expected blocked self-modification reason for cmd={cmd!r}",
      )

class TestPreToolGuardSpecificExceptions(unittest.TestCase):
  """Unit tests verifying pre_tool_guard catches only expected exceptions (GH-121)."""

  @classmethod
  def setUpClass(cls):
    cls.guard = _load_module("pre_tool_guard", PRE_TOOL)

  def test_is_plugin_dir_handles_expected_exceptions(self):
    """Verifies is_plugin_dir handles malformed manifests under isolated env (GH-269)."""
    with (
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True),
    ):
      # 1. json.JSONDecodeError: invalid JSON in plugin.json
      with tempfile.TemporaryDirectory() as td:
        manifest = os.path.join(td, "plugin.json")
        with open(manifest, "w", encoding="utf-8") as f:
          f.write("{invalid json")
        self.assertFalse(self.guard.is_plugin_dir(td))

      # 2. UnicodeDecodeError: invalid UTF-8 bytes in plugin.json
      with tempfile.TemporaryDirectory() as td:
        manifest = os.path.join(td, "plugin.json")
        with open(manifest, "wb") as f:
          f.write(b"\xff\xfe\x00\x01")
        self.assertFalse(self.guard.is_plugin_dir(td))

      # 3. OSError: file read I/O error
      with tempfile.TemporaryDirectory() as td:
        manifest = os.path.join(td, "plugin.json")
        with open(manifest, "w", encoding="utf-8") as f:
          f.write("{}")
        with mock.patch("builtins.open", side_effect=OSError("Disk failure")):
          self.assertFalse(self.guard.is_plugin_dir(td))

  def test_is_plugin_dir_does_not_suppress_unrelated_exceptions(self):
    """Verifies is_plugin_dir re-raises unexpected errors under isolated env (GH-269)."""
    with (
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True),
        tempfile.TemporaryDirectory() as td,
    ):
      manifest = os.path.join(td, "plugin.json")
      with open(manifest, "w", encoding="utf-8") as f:
        f.write('{"name": "makeflow"}')
      with mock.patch.object(self.guard.json, "load", side_effect=TypeError("Synthetic TypeError")):
        with self.assertRaises(TypeError):
          self.guard.is_plugin_dir(td)
      with mock.patch.object(self.guard.json, "load", side_effect=RuntimeError("Synthetic RuntimeError")):
        with self.assertRaises(RuntimeError):
          self.guard.is_plugin_dir(td)

  def test_load_database_config_handles_expected_exceptions(self):
    """Verifies load_database_config handles parse errors without host HOME leakage (GH-269)."""
    with (
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True),
    ):
      # 1. json.JSONDecodeError: invalid JSON in config.json
      with tempfile.TemporaryDirectory() as td:
        wf_dir = os.path.join(td, ".workflow")
        os.makedirs(wf_dir)
        cfg = os.path.join(wf_dir, "config.json")
        with open(cfg, "w", encoding="utf-8") as f:
          f.write("{invalid json")
        res = self.guard.load_database_config({"workspacePaths": [td]})
        self.assertEqual(res["prodDatabases"], [])
        self.assertEqual(res["testDatabases"], [])

      # 2. UnicodeDecodeError: invalid UTF-8 bytes in config.json
      with tempfile.TemporaryDirectory() as td:
        wf_dir = os.path.join(td, ".workflow")
        os.makedirs(wf_dir)
        cfg = os.path.join(wf_dir, "config.json")
        with open(cfg, "wb") as f:
          f.write(b"\xff\xfe\x00\x01")
        res = self.guard.load_database_config({"workspacePaths": [td]})
        self.assertEqual(res["prodDatabases"], [])
        self.assertEqual(res["testDatabases"], [])

      # 3. OSError: file read I/O error
      with tempfile.TemporaryDirectory() as td:
        wf_dir = os.path.join(td, ".workflow")
        os.makedirs(wf_dir)
        cfg = os.path.join(wf_dir, "config.json")
        with open(cfg, "w", encoding="utf-8") as f:
          f.write("{}")
        with mock.patch("builtins.open", side_effect=OSError("Disk failure")):
          res = self.guard.load_database_config({"workspacePaths": [td]})
          self.assertEqual(res["prodDatabases"], [])
          self.assertEqual(res["testDatabases"], [])

  def test_load_database_config_does_not_suppress_unrelated_exceptions(self):
    """Verifies load_database_config re-raises unexpected errors under isolated env (GH-269)."""
    with (
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True),
        tempfile.TemporaryDirectory() as td,
    ):
      wf_dir = os.path.join(td, ".workflow")
      os.makedirs(wf_dir)
      cfg = os.path.join(wf_dir, "config.json")
      with open(cfg, "w", encoding="utf-8") as f:
        f.write('{"database": {}}')
      with mock.patch.object(self.guard.json, "load", side_effect=TypeError("Synthetic TypeError")):
        with self.assertRaises(TypeError):
          self.guard.load_database_config({"workspacePaths": [td]})
      with mock.patch.object(self.guard.json, "load", side_effect=RuntimeError("Synthetic RuntimeError")):
        with self.assertRaises(RuntimeError):
          self.guard.load_database_config({"workspacePaths": [td]})

  def test_detect_target_90_handles_expected_exceptions(self):
    # 1. UnicodeDecodeError: invalid UTF-8 bytes in 99_next_action.md
    with tempfile.TemporaryDirectory() as td:
      card = os.path.join(td, "99_next_action.md")
      with open(card, "wb") as f:
        f.write(b"\xff\xfe\x00\x01")
      is_hist, is_t90 = self.guard._detect_target_90("git commit -m 'feat: test'", state_dir=td)
      self.assertFalse(is_t90)

    # 2. OSError: file read I/O error
    with tempfile.TemporaryDirectory() as td:
      card = os.path.join(td, "99_next_action.md")
      with open(card, "w", encoding="utf-8") as f:
        f.write("# 99_next_action\n- Active Target: Target 90\n")
      with mock.patch("builtins.open", side_effect=OSError("Disk failure")):
        is_hist, is_t90 = self.guard._detect_target_90("git commit -m 'feat: test'", state_dir=td)
        self.assertFalse(is_t90)

  def test_detect_target_90_does_not_suppress_unrelated_exceptions(self):
    with tempfile.TemporaryDirectory() as td:
      card = os.path.join(td, "99_next_action.md")
      with open(card, "w", encoding="utf-8") as f:
        f.write("# 99_next_action\n- Active Target: Target 90\n")
      with mock.patch.object(self.guard.re, "search", side_effect=TypeError("Synthetic TypeError")):
        with self.assertRaises(TypeError):
          self.guard._detect_target_90("git commit -m 'feat: test'", state_dir=td)
      with mock.patch.object(self.guard.re, "search", side_effect=RuntimeError("Synthetic RuntimeError")):
        with self.assertRaises(RuntimeError):
          self.guard._detect_target_90("git commit -m 'feat: test'", state_dir=td)

class TestSessionStartSpecificExceptions(unittest.TestCase):
  """Unit tests verifying session_start catches only expected exceptions (GH-130)."""

  @classmethod
  def setUpClass(cls):
    cls.session_start = _load_module("session_start", SESSION_START)

  def test_load_default_config_handles_expected_exceptions(self):
    # 1. json.JSONDecodeError
    with mock.patch("os.path.isfile", return_value=True):
      with mock.patch("builtins.open", mock.mock_open(read_data="{invalid json")):
        res = self.session_start.load_default_config()
        self.assertEqual(res["workers"]["tdd-worker"], {"mode": "supervisor"})

    # 2. UnicodeDecodeError
    with mock.patch("os.path.isfile", return_value=True):
      with mock.patch(
          "builtins.open",
          side_effect=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid byte"),
      ):
        res = self.session_start.load_default_config()
        self.assertEqual(res["workers"]["tdd-worker"], {"mode": "supervisor"})

    # 3. OSError
    with mock.patch("os.path.isfile", return_value=True):
      with mock.patch("builtins.open", side_effect=OSError("Disk failure")):
        res = self.session_start.load_default_config()
        self.assertEqual(res["workers"]["tdd-worker"], {"mode": "supervisor"})

  def test_load_default_config_does_not_suppress_unrelated_exceptions(self):
    with mock.patch("os.path.isfile", return_value=True):
      with mock.patch("builtins.open", mock.mock_open(read_data="{}")):
        with mock.patch.object(
            self.session_start.json,
            "load",
            side_effect=TypeError("Synthetic TypeError"),
        ):
          with self.assertRaises(TypeError):
            self.session_start.load_default_config()
        with mock.patch.object(
            self.session_start.json,
            "load",
            side_effect=RuntimeError("Synthetic RuntimeError"),
        ):
          with self.assertRaises(RuntimeError):
            self.session_start.load_default_config()

  def test_is_plugin_dir_handles_expected_exceptions(self):
    """Verifies session_start is_plugin_dir handles expected errors under isolated env (GH-269)."""
    with (
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True),
    ):
      # 1. json.JSONDecodeError: invalid JSON in plugin.json
      with tempfile.TemporaryDirectory() as td:
        manifest = os.path.join(td, "plugin.json")
        with open(manifest, "w", encoding="utf-8") as f:
          f.write("{invalid json")
        self.assertFalse(self.session_start.is_plugin_dir(td))

      # 2. UnicodeDecodeError: invalid UTF-8 bytes in plugin.json
      with tempfile.TemporaryDirectory() as td:
        manifest = os.path.join(td, "plugin.json")
        with open(manifest, "wb") as f:
          f.write(b"\xff\xfe\x00\x01")
        self.assertFalse(self.session_start.is_plugin_dir(td))

      # 3. OSError: file read I/O error
      with tempfile.TemporaryDirectory() as td:
        manifest = os.path.join(td, "plugin.json")
        with open(manifest, "w", encoding="utf-8") as f:
          f.write("{}")
        with mock.patch("builtins.open", side_effect=OSError("Disk failure")):
          self.assertFalse(self.session_start.is_plugin_dir(td))

  def test_is_plugin_dir_does_not_suppress_unrelated_exceptions(self):
    """Verifies session_start is_plugin_dir re-raises unexpected errors under isolated env (GH-269)."""
    with (
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True),
        tempfile.TemporaryDirectory() as td,
    ):
      manifest = os.path.join(td, "plugin.json")
      with open(manifest, "w", encoding="utf-8") as f:
        f.write('{"name": "makeflow"}')
      with mock.patch.object(
          self.session_start.json,
          "load",
          side_effect=TypeError("Synthetic TypeError"),
      ):
        with self.assertRaises(TypeError):
          self.session_start.is_plugin_dir(td)
      with mock.patch.object(
          self.session_start.json,
          "load",
          side_effect=RuntimeError("Synthetic RuntimeError"),
      ):
        with self.assertRaises(RuntimeError):
          self.session_start.is_plugin_dir(td)

  def test_get_workflow_config_handles_expected_exceptions(self):
    """Verifies get_workflow_config handles parse errors without host HOME leakage (GH-269)."""
    with (
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True),
    ):
      # 1. json.JSONDecodeError: invalid JSON in config.json
      with tempfile.TemporaryDirectory() as td:
        wf_dir = os.path.join(td, ".workflow")
        os.makedirs(wf_dir)
        cfg = os.path.join(wf_dir, "config.json")
        with open(cfg, "w", encoding="utf-8") as f:
          f.write("{invalid json")
        cfg_dict, src = self.session_start.get_workflow_config([td])
        self.assertEqual(cfg_dict["workers"]["tdd-worker"], {"mode": "supervisor"})
        self.assertIsNone(src)

      # 2. UnicodeDecodeError: invalid UTF-8 bytes in config.json
      with tempfile.TemporaryDirectory() as td:
        wf_dir = os.path.join(td, ".workflow")
        os.makedirs(wf_dir)
        cfg = os.path.join(wf_dir, "config.json")
        with open(cfg, "wb") as f:
          f.write(b"\xff\xfe\x00\x01")
        cfg_dict, src = self.session_start.get_workflow_config([td])
        self.assertEqual(cfg_dict["workers"]["tdd-worker"], {"mode": "supervisor"})
        self.assertIsNone(src)

      # 3. OSError: file read I/O error
      with tempfile.TemporaryDirectory() as td:
        wf_dir = os.path.join(td, ".workflow")
        os.makedirs(wf_dir)
        cfg = os.path.join(wf_dir, "config.json")
        with open(cfg, "w", encoding="utf-8") as f:
          f.write("{}")
        with mock.patch("builtins.open", side_effect=OSError("Disk failure")):
          cfg_dict, src = self.session_start.get_workflow_config([td])
          self.assertEqual(
              cfg_dict["workers"]["tdd-worker"], {"mode": "supervisor"}
          )
          self.assertIsNone(src)

  def test_get_workflow_config_does_not_suppress_unrelated_exceptions(self):
    """Verifies get_workflow_config re-raises unexpected errors under isolated env (GH-269)."""
    with (
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True),
        tempfile.TemporaryDirectory() as td,
    ):
      wf_dir = os.path.join(td, ".workflow")
      os.makedirs(wf_dir)
      cfg = os.path.join(wf_dir, "config.json")
      with open(cfg, "w", encoding="utf-8") as f:
        f.write('{"workers": {}}')
      with mock.patch.object(
          self.session_start.json,
          "load",
          side_effect=TypeError("Synthetic TypeError"),
      ):
        with self.assertRaises(TypeError):
          self.session_start.get_workflow_config([td])
      with mock.patch.object(
          self.session_start.json,
          "load",
          side_effect=RuntimeError("Synthetic RuntimeError"),
      ):
        with self.assertRaises(RuntimeError):
          self.session_start.get_workflow_config([td])

  def test_is_ticket_active_handles_expected_exceptions(self):
    # 1. UnicodeDecodeError: invalid UTF-8 in 99_next_action.md
    with tempfile.TemporaryDirectory() as td:
      card = os.path.join(td, "99_next_action.md")
      with open(card, "wb") as f:
        f.write(b"\xff\xfe\x00\x01")
      self.assertTrue(self.session_start.is_ticket_active(td))

    # 2. OSError: file read I/O error
    with tempfile.TemporaryDirectory() as td:
      card = os.path.join(td, "99_next_action.md")
      with open(card, "w", encoding="utf-8") as f:
        f.write("# Target 90 Finished: COMPLETE\n")
      with mock.patch("builtins.open", side_effect=OSError("Disk failure")):
        self.assertTrue(self.session_start.is_ticket_active(td))

  def test_is_ticket_active_recognizes_ticket_json_card(self):
    """GH-240: is_ticket_active returns True when only 10_ticket.json exists."""
    with tempfile.TemporaryDirectory() as td:
      self.assertFalse(self.session_start.is_ticket_active(td))
      with open(os.path.join(td, "10_ticket.json"), "w", encoding="utf-8") as f:
        json.dump({"ticket_id": "GH-240", "title": "[BUG] terminal title formatting"}, f)
      self.assertTrue(self.session_start.is_ticket_active(td))

  def test_is_ticket_active_does_not_suppress_unrelated_exceptions(self):
    with tempfile.TemporaryDirectory() as td:
      card = os.path.join(td, "99_next_action.md")
      with open(card, "w", encoding="utf-8") as f:
        f.write("# Target 90 Finished: COMPLETE\n")
      mock_file = mock.MagicMock()
      mock_file.__enter__.return_value.read.side_effect = TypeError("Synthetic TypeError")
      with mock.patch("builtins.open", return_value=mock_file):
        with self.assertRaises(TypeError):
          self.session_start.is_ticket_active(td)
      mock_file.__enter__.return_value.read.side_effect = RuntimeError("Synthetic RuntimeError")
      with mock.patch("builtins.open", return_value=mock_file):
        with self.assertRaises(RuntimeError):
          self.session_start.is_ticket_active(td)

  def test_dynamic_terminal_title_handles_expected_exceptions(self):
    # 1. ImportError in set_dynamic_terminal_title
    with mock.patch(
        "lib.terminal_title.set_terminal_title",
        side_effect=ImportError("No module named terminal_title"),
    ):
      getattr(self.session_start, "set_dynamic_terminal_title", lambda p: None)("/fake/ws")
    # 2. OSError in set_dynamic_terminal_title
    with mock.patch(
        "lib.terminal_title.set_terminal_title",
        side_effect=OSError("TTY write error"),
    ):
      getattr(self.session_start, "set_dynamic_terminal_title", lambda p: None)("/fake/ws")

  def test_dynamic_terminal_title_does_not_suppress_unrelated_exceptions(self):
    set_dyn = getattr(self.session_start, "set_dynamic_terminal_title", None)
    if set_dyn is not None:
      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          side_effect=TypeError("Synthetic TypeError"),
      ):
        with self.assertRaises(TypeError):
          set_dyn("/fake/ws")
      with mock.patch(
          "lib.terminal_title.set_terminal_title",
          side_effect=RuntimeError("Synthetic RuntimeError"),
      ):
        with self.assertRaises(RuntimeError):
          set_dyn("/fake/ws")

  def test_main_dynamic_terminal_title_integration(self):
    """Verifies session_start.main handles terminal title errors under isolated env and cwd (GH-269)."""
    with _isolated_hook_dirs() as (td, hook_cwd, fake_home, _env):
      state_dir = os.path.join(td, ".workflow", "state")
      os.makedirs(state_dir)
      with open(os.path.join(state_dir, "10_ticket.md"), "w", encoding="utf-8") as f:
        f.write("# Ticket\n")
      with (
          mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True),
          mock.patch("os.getcwd", return_value=hook_cwd),
      ):
        for exc in (ImportError("Synthetic ImportError"), OSError("Synthetic OSError")):
          with mock.patch("lib.terminal_title.set_terminal_title", side_effect=exc):
            with mock.patch("sys.stdin", io.StringIO(json.dumps({"workspacePaths": [td]}))):
              with mock.patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                self.session_start.main()
                res = json.loads(mock_out.getvalue())
                self.assertIn("injectSteps", res)
                msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertNotIn("loaded configuration", msg)

class TestCiQuiescenceZeroConfigAndSessionStart(unittest.TestCase):
  """Regression tests for ci.quiescenceSeconds=0 and CI config validation (GH-217)."""

  def test_parse_ci_integers_bounds_and_type_safety(self):
    """Tests _parse_non_negative_int and _parse_positive_int boundaries (GH-217)."""
    for raw_val, expected in (
        (0, 0),
        ("0", 0),
        (" 0 ", 0),
        (45, 45),
        ("45", 45),
    ):
      parsed = config_mod._parse_non_negative_int(raw_val, 180)
      self.assertIs(type(parsed), int)
      self.assertEqual(parsed, expected)

    for invalid_val in (False, True, -1, "-1", "bad", "²", 1.5, None, ""):
      parsed = config_mod._parse_non_negative_int(invalid_val, 180)
      self.assertIs(type(parsed), int)
      self.assertEqual(parsed, 180)

    for raw_val, expected in ((1, 1), ("1", 1), (15, 15), ("15", 15)):
      parsed = config_mod._parse_positive_int(raw_val, 30)
      self.assertIs(type(parsed), int)
      self.assertEqual(parsed, expected)

    for invalid_val in (0, "0", " 0 ", False, True, -1, "-1", "bad", "²", 1.5, None, ""):
      parsed = config_mod._parse_positive_int(invalid_val, 30)
      self.assertIs(type(parsed), int)
      self.assertEqual(parsed, 30)

  def test_loaders_accept_quiescence_zero_and_reject_poll_zero(self):
    """Tests JSON 0 and invalid CI field values in get_workflow_config and resolve_workflow_config (GH-217)."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      wf_dir = os.path.join(ws_dir, ".workflow")
      os.makedirs(wf_dir)
      cfg_path = os.path.join(wf_dir, "config.json")

      with mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True):
        # Default when no config file exists
        hook_cfg, hook_src = config_mod.get_workflow_config([ws_dir])
        mcp_cfg = config_mod.resolve_workflow_config(ws_dir)
        self.assertIsNone(hook_src)
        self.assertIs(type(hook_cfg["ci"]["quiescenceSeconds"]), int)
        self.assertEqual(hook_cfg["ci"]["quiescenceSeconds"], 180)
        self.assertEqual(hook_cfg["ci"]["pollIntervalSeconds"], 30)
        self.assertIs(type(mcp_cfg["ci"]["quiescenceSeconds"]), int)
        self.assertEqual(mcp_cfg["ci"]["quiescenceSeconds"], 180)
        self.assertEqual(mcp_cfg["ci"]["pollIntervalSeconds"], 30)

        # quiescenceSeconds = 0 and "0" both resolve to int 0
        for valid_zero in (0, "0", " 0 "):
          with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"ci": {"quiescenceSeconds": valid_zero}}, f)
          hook_cfg, _ = config_mod.get_workflow_config([ws_dir])
          mcp_cfg = config_mod.resolve_workflow_config(ws_dir)
          for cfg in (hook_cfg, mcp_cfg):
            self.assertIs(type(cfg["ci"]["quiescenceSeconds"]), int)
            self.assertEqual(cfg["ci"]["quiescenceSeconds"], 0)
            self.assertIs(type(cfg["ci"]["pollIntervalSeconds"]), int)
            self.assertEqual(cfg["ci"]["pollIntervalSeconds"], 30)

        # Invalid quiescenceSeconds values fall back to 180
        for invalid_q in (False, True, -1, "-1", "bad", "²", 1.5, None):
          with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"ci": {"quiescenceSeconds": invalid_q}}, f)
          hook_cfg, _ = config_mod.get_workflow_config([ws_dir])
          mcp_cfg = config_mod.resolve_workflow_config(ws_dir)
          for cfg in (hook_cfg, mcp_cfg):
            self.assertIs(type(cfg["ci"]["quiescenceSeconds"]), int)
            self.assertEqual(cfg["ci"]["quiescenceSeconds"], 180)

        # Invalid pollIntervalSeconds values fall back to 30
        for invalid_p in (0, "0", False, True, -1, "bad", "²", 1.5, None):
          with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"ci": {"pollIntervalSeconds": invalid_p}}, f)
          hook_cfg, _ = config_mod.get_workflow_config([ws_dir])
          mcp_cfg = config_mod.resolve_workflow_config(ws_dir)
          for cfg in (hook_cfg, mcp_cfg):
            self.assertIs(type(cfg["ci"]["pollIntervalSeconds"]), int)
            self.assertEqual(cfg["ci"]["pollIntervalSeconds"], 30)

  def test_loaders_handle_env_overrides_and_non_dict_ci(self):
    """Tests CI env overrides, invalid env preservation, and non-dict ci handling (GH-217)."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      wf_dir = os.path.join(ws_dir, ".workflow")
      os.makedirs(wf_dir)
      cfg_path = os.path.join(wf_dir, "config.json")

      # Env "0" overrides JSON 120 in both loaders and appears in source/envOverrides
      with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump({"ci": {"quiescenceSeconds": 120}}, f)
      env_zero = _clean_hook_env(
          fake_home, MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS="0"
      )
      with mock.patch.dict(os.environ, env_zero, clear=True):
        hook_cfg, hook_src = config_mod.get_workflow_config([ws_dir])
        mcp_cfg = config_mod.resolve_workflow_config(ws_dir)
        self.assertIs(type(hook_cfg["ci"]["quiescenceSeconds"]), int)
        self.assertEqual(hook_cfg["ci"]["quiescenceSeconds"], 0)
        self.assertIn("MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS", hook_src)
        self.assertIs(type(mcp_cfg["ci"]["quiescenceSeconds"]), int)
        self.assertEqual(mcp_cfg["ci"]["quiescenceSeconds"], 0)
        self.assertIn(
            "MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS=0", mcp_cfg["envOverrides"]
        )

      # Env POLL_INTERVAL="0" is ignored and omitted while valid JSON pollIntervalSeconds=15 is preserved
      with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump({"ci": {"pollIntervalSeconds": 15}}, f)
      env_poll_zero = _clean_hook_env(
          fake_home, MAKEFILE_WORKFLOW_CI_POLL_INTERVAL="0"
      )
      with mock.patch.dict(os.environ, env_poll_zero, clear=True):
        hook_cfg, hook_src = config_mod.get_workflow_config([ws_dir])
        mcp_cfg = config_mod.resolve_workflow_config(ws_dir)
        self.assertEqual(hook_cfg["ci"]["pollIntervalSeconds"], 15)
        self.assertNotIn("MAKEFILE_WORKFLOW_CI_POLL_INTERVAL", hook_src)
        self.assertEqual(mcp_cfg["ci"]["pollIntervalSeconds"], 15)
        self.assertEqual(mcp_cfg["envOverrides"], [])

      # Non-dict "ci": null or "bad" never raises TypeError and resolves env override "0"
      for bad_ci in (None, "bad"):
        with open(cfg_path, "w", encoding="utf-8") as f:
          json.dump({"ci": bad_ci}, f)
        with mock.patch.dict(os.environ, env_zero, clear=True):
          hook_cfg, _ = config_mod.get_workflow_config([ws_dir])
          mcp_cfg = config_mod.resolve_workflow_config(ws_dir)
          for cfg in (hook_cfg, mcp_cfg):
            self.assertIs(type(cfg["ci"]["quiescenceSeconds"]), int)
            self.assertEqual(cfg["ci"]["quiescenceSeconds"], 0)
            self.assertIs(type(cfg["ci"]["pollIntervalSeconds"]), int)
            self.assertEqual(cfg["ci"]["pollIntervalSeconds"], 30)

      # Env POLL_INTERVAL="0" without any config file stays 30 and is omitted
      with tempfile.TemporaryDirectory() as empty_ws:
        with mock.patch.dict(os.environ, env_poll_zero, clear=True):
          hook_cfg, hook_src = config_mod.get_workflow_config([empty_ws])
          mcp_cfg = config_mod.resolve_workflow_config(empty_ws)
          self.assertIsNone(hook_src)
          self.assertEqual(hook_cfg["ci"]["pollIntervalSeconds"], 30)
          self.assertEqual(mcp_cfg["configSource"], "defaults")
          self.assertEqual(mcp_cfg["envOverrides"], [])
          self.assertEqual(mcp_cfg["ci"]["pollIntervalSeconds"], 30)

  def test_loaders_global_config_quiescence_zero(self):
    """Tests canonical user-global config quiescenceSeconds=0 while ignoring legacy ~/.gemini/config/makeflow.json (GH-217, GH-536)."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home, tempfile.TemporaryDirectory() as hook_cwd:
      legacy_dir = os.path.join(fake_home, ".gemini", "config")
      os.makedirs(legacy_dir)
      legacy_cfg = os.path.join(legacy_dir, "makeflow.json")
      with open(legacy_cfg, "w", encoding="utf-8") as f:
        json.dump({"ci": {"quiescenceSeconds": 0}}, f)

      # Legacy ~/.gemini/config/makeflow.json alone is ignored by loaders and SessionStart
      with mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True):
        legacy_hook_cfg, legacy_hook_src = config_mod.get_workflow_config([ws_dir])
        legacy_mcp_cfg = config_mod.resolve_workflow_config(ws_dir)
        self.assertIsNone(legacy_hook_src)
        self.assertEqual(legacy_hook_cfg["ci"]["quiescenceSeconds"], 180)
        self.assertEqual(legacy_mcp_cfg["configSource"], "defaults")
        self.assertEqual(legacy_mcp_cfg["configSources"], [])
        self.assertEqual(legacy_mcp_cfg["ci"]["quiescenceSeconds"], 180)

      legacy_res = run_hook(
          SESSION_START,
          {"workspacePaths": [ws_dir]},
          cwd=hook_cwd,
          env=_clean_hook_env(fake_home),
      )
      legacy_msg = legacy_res["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertNotIn("makeflow.json", legacy_msg)
      self.assertNotIn("ci.quiescence=0s", legacy_msg)

      # Canonical <agent_plugin_data>/config.json resolves quiescenceSeconds=0 cleanly
      global_dir = os.path.join(
          fake_home, ".gemini", "antigravity-cli", "plugin_data", "makeflow"
      )
      os.makedirs(global_dir)
      global_cfg = os.path.join(global_dir, "config.json")
      with open(global_cfg, "w", encoding="utf-8") as f:
        json.dump({"ci": {"quiescenceSeconds": 0}}, f)

      with mock.patch.dict(os.environ, _clean_hook_env(fake_home), clear=True):
        hook_cfg, hook_src = config_mod.get_workflow_config([ws_dir])
        mcp_cfg = config_mod.resolve_workflow_config(ws_dir)
        self.assertEqual(hook_src, global_cfg)
        self.assertIs(type(hook_cfg["ci"]["quiescenceSeconds"]), int)
        self.assertEqual(hook_cfg["ci"]["quiescenceSeconds"], 0)
        self.assertEqual(hook_cfg["ci"]["pollIntervalSeconds"], 30)
        self.assertEqual(mcp_cfg["configSource"], global_cfg)
        self.assertEqual(mcp_cfg["configSources"], [global_cfg])
        self.assertIs(type(mcp_cfg["ci"]["quiescenceSeconds"]), int)
        self.assertEqual(mcp_cfg["ci"]["quiescenceSeconds"], 0)
        self.assertEqual(mcp_cfg["ci"]["pollIntervalSeconds"], 30)

      canon_res = run_hook(
          SESSION_START,
          {"workspacePaths": [ws_dir]},
          cwd=hook_cwd,
          env=_clean_hook_env(fake_home),
      )
      canon_msg = canon_res["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn(global_cfg, canon_msg)
      self.assertIn("ci.quiescence=0s", canon_msg)
      self.assertNotIn("makeflow.json", canon_msg)

  def test_session_start_subprocess_quiescence_zero_and_sanitization(self):
    """Tests SessionStart subprocess output for quiescence=0, env overrides, and invalid CI config (GH-217)."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as hook_cwd, tempfile.TemporaryDirectory() as fake_home:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      with open(os.path.join(state_dir, "10_ticket.md"), "w", encoding="utf-8") as f:
        f.write("# Ticket GH-217\n")
      cfg_path = os.path.join(ws_dir, ".workflow", "config.json")

      # 1. JSON quiescenceSeconds: 0 emits ci.quiescence=0s and ci.poll=30s
      with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump({"ci": {"quiescenceSeconds": 0}}, f)
      res = run_hook(
          SESSION_START,
          {"workspacePaths": [ws_dir]},
          cwd=hook_cwd,
          env=_clean_hook_env(fake_home),
      )
      msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn("ci.quiescence=0s", msg)
      self.assertIn("ci.poll=30s", msg)

      # 2. Env MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS="0" overrides JSON 120
      with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump({"ci": {"quiescenceSeconds": 120}}, f)
      res_env = run_hook(
          SESSION_START,
          {"workspacePaths": [ws_dir]},
          cwd=hook_cwd,
          env=_clean_hook_env(
              fake_home, MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS="0"
          ),
      )
      msg_env = res_env["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn("ci.quiescence=0s", msg_env)
      self.assertIn("MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS", msg_env)

      # 3. Invalid JSON values (True, -1, pollIntervalSeconds: 0) fall back to 180s / 30s
      for bad_ci in (
          {"quiescenceSeconds": True, "pollIntervalSeconds": 0},
          {"quiescenceSeconds": -1},
      ):
        with open(cfg_path, "w", encoding="utf-8") as f:
          json.dump({"ci": bad_ci}, f)
        res_bad = run_hook(
            SESSION_START,
            {"workspacePaths": [ws_dir]},
            cwd=hook_cwd,
            env=_clean_hook_env(
                fake_home, MAKEFILE_WORKFLOW_CI_POLL_INTERVAL="0"
            ),
        )
        msg_bad = res_bad["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("ci.quiescence=180s", msg_bad)
        self.assertIn("ci.poll=30s", msg_bad)
        self.assertNotIn("MAKEFILE_WORKFLOW_CI_POLL_INTERVAL", msg_bad)

class TestPreInvocationHookCli(unittest.TestCase):
  """Subprocess CLI tests for scripts/pre_invocation.py (GH-392)."""

  def test_pre_invocation_hook_cli_compaction_reload_and_fail_open(self):
    """Verifies scripts/pre_invocation.py subprocess normal-turn, compaction reload, and fail-open behavior (GH-392)."""
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(state_dir, "active_target.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "target": "T30",
                "targetName": "implementation-diff",
                "status": "ACTIVE",
                "complete": False,
                "ticketId": "GH-392",
                "branch": "feat/392-preinvocation-compaction-hook",
            },
            fh,
        )
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      with open(transcript_path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"step_index": 1, "type": "USER_INPUT"}) + "\n")

      payload = {
          "conversationId": "conv-cli-1",
          "workspacePaths": [ws_dir],
          "transcriptPath": transcript_path,
      }
      normal_out = run_hook(PRE_INVOCATION, payload, cwd=hook_cwd, env=env)
      self.assertEqual(normal_out, {})

      with open(transcript_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 54,
                "source": "SYSTEM",
                "type": "CHECKPOINT",
                "status": "DONE",
                "content": "# Resuming from a compaction",
            })
            + "\n"
        )

      reload_out = run_hook(PRE_INVOCATION, payload, cwd=hook_cwd, env=env)
      self.assertIn("injectSteps", reload_out)
      msg = reload_out["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn("T30", msg)
      self.assertIn("SCAR-PROC-0102", msg)
      self.assertIn("SCAR-PROC-0161", msg)
      self.assertIn("skills/makeflow/references/03_tdd_and_code_quality.md", msg)
      self.assertIn("workflow_get_state", msg)

      repeat_out = run_hook(PRE_INVOCATION, payload, cwd=hook_cwd, env=env)
      self.assertEqual(repeat_out, {})

      bad_proc = subprocess.run(
          [sys.executable, PRE_INVOCATION],
          input="{malformed-json",
          text=True,
          capture_output=True,
          cwd=hook_cwd,
          env=env,
          check=True,
      )
      self.assertEqual(json.loads(bad_proc.stdout), {})

  def test_pre_tool_guard_and_mcp_enforce_scar_tool_16_output_limits(self):
    """GH-521: Subprocess PreToolUse hook and MCP workflow_safety_check enforce 3-mode SCAR-TOOL-0016."""
    import mcp.server as mcp_server

    tools = mcp_server.handle_tools_list(1)["result"]["tools"]
    safety_tool = next(t for t in tools if t["name"] == "workflow_safety_check")
    self.assertIn("SCAR-TOOL-0016", safety_tool["description"])

    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      def _run_case(cmd, transcript_path="", extra_env=None):
        payload = {
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": cmd},
            },
        }
        if transcript_path:
          payload["transcriptPath"] = transcript_path
        run_env = dict(env)
        if extra_env:
          run_env.update(extra_env)
        return run_hook(PRE_TOOL, payload, cwd=hook_cwd, env=run_env)

      for blocked_cmd in (
          "gh issue list --state open --limit 50",
          "gh pr list | head -n 20",
          "git log --decorate -n 10 --oneline",
          'sqlite3 app_test.db "SELECT * FROM scars LIMIT 50"',
      ):
        with self.subTest(blocked_cmd=blocked_cmd):
          out = _run_case(blocked_cmd)
          self.assertEqual(out["decision"], "deny", out)
          self.assertIn("[SCAR-ID: TOOL-0016]", out.get("reason", ""))
          self.assertIn(
              "ARBITRARY_OUTPUT_LIMIT_BLOCKED", out.get("reason", "")
          )

          mcp_resp = mcp_server.handle_tools_call(
              1,
              "workflow_safety_check",
              {"commandLine": blocked_cmd, "workspaceDir": ws_dir},
          )
          mcp_data = json.loads(mcp_resp["result"]["content"][0]["text"])
          self.assertFalse(mcp_data["safe"], mcp_data)
          self.assertIn("[SCAR-ID: TOOL-0016]", mcp_data["reason"])
          self.assertIn("ARBITRARY_OUTPUT_LIMIT_BLOCKED", mcp_data["reason"])

      for allowed_cmd in (
          'gh issue list --search "SCAR-TOOL-0016"',
          "git log --oneline HEAD..origin/main",
          "tail -n 50 multi_gigabyte_logfile.log",
          "python3 scripts/workflow_gates.py --repo-root . git-ancestry",
          "cat data.csv | tail -n +2",
          'sqlite3 app_test.db "SELECT COUNT(*) FROM scars"',
      ):
        with self.subTest(allowed_cmd=allowed_cmd):
          out = _run_case(allowed_cmd)
          self.assertEqual(out["decision"], "allow", out)

          mcp_resp = mcp_server.handle_tools_call(
              1,
              "workflow_safety_check",
              {"commandLine": allowed_cmd, "workspaceDir": ws_dir},
          )
          mcp_data = json.loads(mcp_resp["result"]["content"][0]["text"])
          self.assertTrue(mcp_data["safe"], mcp_data)

      cmd_justified = (
          'MAKEFLOW_LIMIT_REASON="5000 open issues counted, inspecting newest 15"'
          " gh issue list --limit 15"
      )
      # Default approve mode -> force_ask in hook and approval-required in MCP
      ask_out = _run_case(cmd_justified)
      self.assertEqual(ask_out["decision"], "force_ask", ask_out)
      self.assertIn("SCAR-TOOL-0016", ask_out.get("reason", ""))
      self.assertIn(
          "5000 open issues counted, inspecting newest 15",
          ask_out.get("reason", ""),
      )

      mcp_ask_resp = mcp_server.handle_tools_call(
          1,
          "workflow_safety_check",
          {"commandLine": cmd_justified, "workspaceDir": ws_dir},
      )
      mcp_ask = json.loads(mcp_ask_resp["result"]["content"][0]["text"])
      self.assertTrue(mcp_ask["safe"], mcp_ask)
      self.assertIn("SCAR-TOOL-0016", mcp_ask["reason"])

      # Unattended reason mode via env override with turn-local bump -> allow
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")
      with open(transcript_path, "w", encoding="utf-8") as fh:
        fh.write(
            json.dumps({"step_index": 1, "type": "USER_INPUT", "content": "Go."})
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 2,
                "type": "GENERIC",
                "content": "[SCAR-ID: TOOL-0016] ARBITRARY_OUTPUT_LIMIT_BLOCKED",
            })
            + "\n"
        )
      reason_out = _run_case(
          cmd_justified,
          transcript_path=transcript_path,
          extra_env={"MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE": "reason"},
      )
      self.assertEqual(reason_out["decision"], "allow", reason_out)

      # Strict mode via env override -> deny even with valid reason + bump
      strict_out = _run_case(
          cmd_justified,
          transcript_path=transcript_path,
          extra_env={"MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE": "strict"},
      )
      self.assertEqual(strict_out["decision"], "deny", strict_out)
      self.assertIn("[SCAR-ID: TOOL-0016]", strict_out.get("reason", ""))
      self.assertIn(
          "ARBITRARY_OUTPUT_LIMIT_BLOCKED", strict_out.get("reason", "")
      )

  def test_clean_hook_env_defaults_alert_and_terminal_title_disable_and_allows_overrides(
      self,
  ):
    """Verifies _clean_hook_env defaults alert and terminal-title disable vars and honors overrides (GH-657)."""
    with tempfile.TemporaryDirectory() as fake_home:
      # 1. Ambient env without disable flags or with explicit "0" still defaults to "1"
      with mock.patch.dict(
          os.environ,
          {
              "PATH": os.environ.get("PATH", ""),
              "MAKEFLOW_DISABLE_ALERTS": "0",
              "MAKEFLOW_DISABLE_TERMINAL_TITLE": "0",
              "MAKEFILE_WORKFLOW_NOTIFICATIONS_SOUND_FILE": "horns_tada",
          },
          clear=True,
      ):
        env_default = _clean_hook_env(fake_home)
        self.assertEqual(env_default["HOME"], fake_home)
        self.assertEqual(env_default["MAKEFLOW_DISABLE_ALERTS"], "1")
        self.assertEqual(env_default["MAKEFLOW_DISABLE_TERMINAL_TITLE"], "1")
        self.assertNotIn(
            "MAKEFILE_WORKFLOW_NOTIFICATIONS_SOUND_FILE", env_default
        )

        # 2. Explicit **overrides take precedence
        env_override = _clean_hook_env(
            fake_home,
            MAKEFLOW_DISABLE_ALERTS="0",
            MAKEFLOW_DISABLE_TERMINAL_TITLE="0",
        )
        self.assertEqual(env_override["MAKEFLOW_DISABLE_ALERTS"], "0")
        self.assertEqual(env_override["MAKEFLOW_DISABLE_TERMINAL_TITLE"], "0")

  def test_pre_tool_guard_subprocess_enforces_scar_tool_0025_fanout_confirmation(
      self,
  ):
    """GH-658: Subprocess PreToolUse hook enforces SCAR-TOOL-0025 on run_workflow and swarm."""
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      transcript_path = os.path.join(ws_dir, "transcript.jsonl")

      # 1. Missing transcript -> force_ask
      for tool_name, tool_args in (
          ("run_workflow", {"Description": "Audit all modules"}),
          ("swarm", {"action": "add", "name": "worker", "n": 4}),
      ):
        out_ask = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {"name": tool_name, "args": tool_args},
            },
            cwd=hook_cwd,
            env=env,
        )
        self.assertEqual(out_ask["decision"], "force_ask", out_ask)
        self.assertIn("SCAR-TOOL-0025", out_ask.get("reason", ""))

      # 2. Missing confirmation in readable transcript -> deny
      with open(transcript_path, "w", encoding="utf-8") as fh:
        fh.write(
            json.dumps({"step_index": 1, "type": "USER_INPUT", "content": "Go."})
            + "\n"
        )
      out_deny = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": transcript_path,
              "toolCall": {
                  "name": "run_workflow",
                  "args": {"Description": "Audit all modules"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(out_deny["decision"], "deny", out_deny)
      self.assertIn("[SCAR-ID: TOOL-0025]", out_deny.get("reason", ""))
      self.assertIn("UNAPPROVED_FANOUT_BLOCKED", out_deny.get("reason", ""))

      # 3. Approved confirmation in current turn -> allow
      with open(transcript_path, "w", encoding="utf-8") as fh:
        for step in (
            {"step_index": 1, "type": "USER_INPUT", "content": "Go."},
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "content": "Disclosing swarm details.",
                "tool_calls": [
                    {
                        "name": "ask_question",
                        "args": {
                            "questions": [
                                {
                                    "question": "Approve swarm with 2 flash workers?",
                                    "options": ["Approve swarm", "Decline"],
                                }
                            ]
                        },
                    }
                ],
            },
            {"step_index": 3, "type": "GENERIC", "content": "A1: Approve swarm"},
        ):
          fh.write(json.dumps(step) + "\n")

      out_allow = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "transcriptPath": transcript_path,
              "toolCall": {
                  "name": "swarm",
                  "args": {"action": "add", "name": "worker", "n": 2},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(out_allow["decision"], "allow", out_allow)


if __name__ == "__main__":
  unittest.main()

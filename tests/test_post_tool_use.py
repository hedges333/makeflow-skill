#!/usr/bin/env python3
"""Hermetic unit tests for the PostToolUse terminal title restore hook (GH-565)."""

import ast
import importlib.util
import io
import json
import os
import pty
import select
import sys
import tempfile
import unittest
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.active_state import ActiveStateStore, ActiveTargetState  # noqa: E402
from lib.base_script import BaseScript  # noqa: E402
from lib.post_tool_use import PostToolUseScript, main  # noqa: E402


class _ExplodingStdin:
  """Stdin double that fails the test when read."""

  def read(self, *args, **kwargs):
    """Raises AssertionError because stdin must stay unread."""
    raise AssertionError("stdin must not be read")


def _seed_workspace(
    ws_dir: str, status: str = "ACTIVE", complete: bool = False
) -> str:
  """Seeds ``.workflow/state/active_target.json`` under ``ws_dir``.

  Args:
    ws_dir: Temporary workspace root.
    status: Lifecycle status stored in ``active_target.json``.
    complete: Whether the ticket workflow is complete.

  Returns:
    Path to the seeded ``.workflow/state`` directory.
  """
  state_dir = os.path.join(ws_dir, ".workflow", "state")
  os.makedirs(state_dir, exist_ok=True)
  ActiveStateStore(state_dir).save(
      ActiveTargetState(
          target="T90" if complete else "T15",
          target_name="finish" if complete else "archaeology-verified",
          status=status,
          complete=complete,
          ticket_id="GH-565",
          branch="fix/565-terminal-title-after-ask-question",
      )
  )
  return state_dir


def _payload(ws_dir: str, tool_name: str = "ask_question") -> str:
  """Builds an Antigravity PostToolUse stdin payload string.

  Args:
    ws_dir: Workspace root listed in ``workspacePaths``.
    tool_name: Tool name stored in ``toolCall.name``.

  Returns:
    JSON payload text.
  """
  return json.dumps({
      "toolCall": {"id": "toolu_01", "name": tool_name, "args": {}},
      "stepIdx": 7,
      "conversationId": "conv-565",
      "workspacePaths": [ws_dir],
      "artifactDirectoryPath": "",
  })


class TestPostToolUseTitleRestore(unittest.TestCase):
  """Tests that the PostToolUse hook restores the terminal title after ask_question (GH-565)."""

  def _execute(self, payload_text: str):
    """Runs PostToolUseScript in memory with poisoned OS stdio streams.

    Args:
      payload_text: Raw stdin payload text.

    Returns:
      Tuple of (exit_code, stdout_text, stderr_text).
    """
    in_stream = io.StringIO(payload_text)
    out_stream = io.StringIO()
    err_stream = io.StringIO()
    orig = (sys.stdin, sys.stdout, sys.stderr)
    try:
      sys.stdin = None
      sys.stdout = None
      sys.stderr = None
      code = PostToolUseScript().execute(
          args=[], stdout=out_stream, stderr=err_stream, stdin=in_stream
      )
    finally:
      sys.stdin, sys.stdout, sys.stderr = orig
    return code, out_stream.getvalue(), err_stream.getvalue()

  def test_subclasses_base_script_and_has_no_shebang(self):
    """PostToolUseScript subclasses BaseScript and lib module has no shebang (SCAR-ARCH-0005)."""
    self.assertTrue(issubclass(PostToolUseScript, BaseScript))
    lib_path = os.path.join(_REPO_ROOT, "lib", "post_tool_use.py")
    with open(lib_path, "r", encoding="utf-8") as fh:
      first_line = fh.readline()
    self.assertFalse(first_line.startswith("#!"))

  def test_help_flag_exits_zero_without_reading_stdin(self):
    """The --help flag prints usage and exits 0 without reading stdin."""
    out_stream = io.StringIO()
    err_stream = io.StringIO()
    code = PostToolUseScript().execute(
        args=["--help"],
        stdout=out_stream,
        stderr=err_stream,
        stdin=_ExplodingStdin(),
    )
    self.assertEqual(code, 0)
    self.assertIn("post_tool_use.py", out_stream.getvalue())

  def test_active_ticket_ask_question_restores_title(self):
    """Given an active ticket, ask_question PostToolUse sets the title once with the workspace root."""
    with tempfile.TemporaryDirectory() as ws_dir:
      _seed_workspace(ws_dir)
      with mock.patch(
          "lib.terminal_title.is_temporary_directory_name", return_value=False
      ), mock.patch(
          "lib.terminal_title.set_terminal_title",
          return_value=(True, "ws/: GH-565"),
      ) as set_title:
        code, out, err = self._execute(_payload(ws_dir))
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    self.assertEqual(err, "")
    set_title.assert_called_once_with(
        repo_root=os.path.abspath(ws_dir),
        env=None,
        direct_tty_only=True,
    )

  def test_question_tool_name_and_cwd_fallback_restore_title(self):
    """Given an active ticket, question PostToolUse with cwd fallback restores title via direct TTY (GH-565)."""
    with tempfile.TemporaryDirectory() as ws_dir:
      _seed_workspace(ws_dir)
      payload = json.dumps({
          "toolCall": {"id": "toolu_03", "name": "question", "args": {}},
          "stepIdx": 9,
          "conversationId": "conv-565-q",
          "workspacePaths": [],
          "cwd": ws_dir,
          "artifactDirectoryPath": "",
      })
      with mock.patch(
          "lib.terminal_title.is_temporary_directory_name", return_value=False
      ), mock.patch(
          "lib.terminal_title.set_terminal_title",
          return_value=(True, "ws/: GH-565"),
      ) as set_title:
        code, out, err = self._execute(payload)
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    self.assertEqual(err, "")
    set_title.assert_called_once_with(
        repo_root=os.path.abspath(ws_dir),
        env=None,
        direct_tty_only=True,
    )

  def test_end_to_end_pty_delivery_preserves_pure_json_stdout(self):
    """GH-565: PostToolUse writes OSC bytes directly to /dev/tty under TERM=dumb while stdout stays pure {}."""
    from lib import terminal_title

    master_fd, slave_fd = pty.openpty()
    slave_path = os.ttyname(slave_fd)

    def _close_fds():
      for fd in (master_fd, slave_fd):
        try:
          os.close(fd)
        except OSError:
          pass

    self.addCleanup(_close_fds)

    with tempfile.TemporaryDirectory(prefix="makeflow_gh565_post_") as tmp_root:
      repo_dir = os.path.join(tmp_root, "makeflow-demo")
      state_dir = _seed_workspace(repo_dir)
      with open(
          os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {"ticket_id": "GH-565", "title": "[BUG] restore title"}, fh
        )
      with (
          mock.patch.dict(os.environ, {"TERM": "dumb"}, clear=True),
          mock.patch("lib.terminal_title.find_ancestor_pty", return_value=None),
          mock.patch.object(terminal_title, "_DEV_TTY_PATH", slave_path),
      ):
        code, out, err = self._execute(_payload(repo_dir))

    ready, _, _ = select.select([master_fd], [], [], 0.05)
    received = os.read(master_fd, 4096).decode("utf-8", errors="replace") if ready else ""
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    self.assertEqual(err, "")
    self.assertEqual(received, "\033]0;makeflow-demo/: GH-565 restore title\007")

  def test_temporary_workspace_name_skips_title(self):
    """A temporary workspace directory name never reaches set_terminal_title (GH-411)."""
    with tempfile.TemporaryDirectory() as ws_dir:
      _seed_workspace(ws_dir)
      with mock.patch(
          "lib.terminal_title.is_temporary_directory_name", return_value=True
      ), mock.patch("lib.terminal_title.set_terminal_title") as set_title:
        code, out, _ = self._execute(_payload(ws_dir))
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    set_title.assert_not_called()

  def test_missing_state_dir_skips_title(self):
    """Given no .workflow/state directory, the hook does not set the title."""
    with tempfile.TemporaryDirectory() as ws_dir:
      with mock.patch(
          "lib.terminal_title.is_temporary_directory_name", return_value=False
      ), mock.patch("lib.terminal_title.set_terminal_title") as set_title:
        code, out, _ = self._execute(_payload(ws_dir))
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    set_title.assert_not_called()

  def test_complete_ticket_skips_title(self):
    """Given a COMPLETE ticket, the hook keeps the T90 DONE title untouched."""
    with tempfile.TemporaryDirectory() as ws_dir:
      _seed_workspace(ws_dir, status="COMPLETE", complete=True)
      with mock.patch(
          "lib.terminal_title.is_temporary_directory_name", return_value=False
      ), mock.patch("lib.terminal_title.set_terminal_title") as set_title:
        code, out, _ = self._execute(_payload(ws_dir))
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    set_title.assert_not_called()

  def test_other_tool_name_skips_title(self):
    """Given an active ticket, a run_command PostToolUse does not set the title."""
    with tempfile.TemporaryDirectory() as ws_dir:
      _seed_workspace(ws_dir)
      with mock.patch(
          "lib.terminal_title.is_temporary_directory_name", return_value=False
      ), mock.patch("lib.terminal_title.set_terminal_title") as set_title:
        code, out, _ = self._execute(_payload(ws_dir, tool_name="run_command"))
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    set_title.assert_not_called()

  def test_malformed_stdin_fails_open(self):
    """Malformed JSON stdin prints {} and exits 0."""
    with mock.patch("lib.terminal_title.set_terminal_title") as set_title:
      code, out, _ = self._execute("{not json")
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    set_title.assert_not_called()

  def test_title_oserror_fails_open(self):
    """A set_terminal_title OSError prints {} and exits 0."""
    with tempfile.TemporaryDirectory() as ws_dir:
      _seed_workspace(ws_dir)
      with mock.patch(
          "lib.terminal_title.is_temporary_directory_name", return_value=False
      ), mock.patch(
          "lib.terminal_title.set_terminal_title",
          side_effect=OSError("EIO"),
      ) as set_title:
        code, out, _ = self._execute(_payload(ws_dir))
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    set_title.assert_called_once()

  def test_artifact_dir_state_fallback_skips_title(self):
    """Given empty workspacePaths and an active ticket under artifactDirectoryPath/state, the hook skips the title (GH-565 NBO-3)."""
    with tempfile.TemporaryDirectory() as tmp_root:
      cwd_dir = os.path.join(tmp_root, "plugin-cwd")
      brain_dir = os.path.join(tmp_root, "brain")
      os.makedirs(cwd_dir)
      brain_state = os.path.join(brain_dir, "state")
      os.makedirs(brain_state)
      ActiveStateStore(brain_state).save(
          ActiveTargetState(
              target="T15",
              target_name="archaeology-verified",
              status="ACTIVE",
              complete=False,
              ticket_id="GH-565",
              branch="fix/565-terminal-title-after-ask-question",
          )
      )
      payload = json.dumps({
          "toolCall": {"id": "toolu_02", "name": "ask_question", "args": {}},
          "workspacePaths": [],
          "artifactDirectoryPath": brain_dir,
      })
      with mock.patch(
          "lib.config.paths.safe_getcwd", return_value=cwd_dir
      ), mock.patch(
          "lib.terminal_title.is_temporary_directory_name", return_value=False
      ), mock.patch("lib.terminal_title.set_terminal_title") as set_title:
        code, out, _ = self._execute(payload)
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    set_title.assert_not_called()

  def test_main_defaults_args_ignoring_sys_argv(self):
    """main() ignores sys.argv test-runner flags and prints {} on empty stdin."""
    out_stream = io.StringIO()
    with mock.patch.object(sys, "argv", ["prog", "--bogus-flag"]):
      code = main(
          stdout=out_stream, stderr=io.StringIO(), stdin=io.StringIO("")
      )
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out_stream.getvalue()), {})


class TestPostToolUseRegistration(unittest.TestCase):
  """Tests hooks.json wiring and the thin scripts wrapper for the title restore hook (GH-565)."""

  def test_hooks_json_registers_ask_question_post_tool_use(self):
    """hooks.json declares one PostToolUse entry for ask_question that runs the wrapper."""
    hooks_path = os.path.join(_REPO_ROOT, "hooks.json")
    with open(hooks_path, "r", encoding="utf-8") as fh:
      guard = json.load(fh).get("makeflow-guard", {})
    self.assertIn("PostToolUse", guard)
    entries = [
        entry for entry in guard["PostToolUse"]
        if entry.get("matcher") == "ask_question"
    ]
    self.assertEqual(len(entries), 1)
    hooks = entries[0].get("hooks")
    self.assertEqual(
        hooks,
        [{
            "type": "command",
            "command": "python3 ./scripts/post_tool_use.py",
            "timeout": 10,
        }],
    )

  def test_scripts_wrapper_is_thin_and_delegates_to_base_script(self):
    """scripts/post_tool_use.py is a thin wrapper exporting PostToolUseScript and main (SCAR-ARCH-0005)."""
    wrapper_path = os.path.join(_REPO_ROOT, "scripts", "post_tool_use.py")
    self.assertTrue(os.path.isfile(wrapper_path))
    with open(wrapper_path, "r", encoding="utf-8") as fh:
      source = fh.read()
    self.assertTrue(source.startswith("#!/usr/bin/env python3\n"))
    tree = ast.parse(source, filename=wrapper_path)
    top_defs = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    self.assertEqual(top_defs, [])
    spec = importlib.util.spec_from_file_location(
        "post_tool_use_wrapper_test", wrapper_path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    self.assertIs(module.PostToolUseScript, PostToolUseScript)
    self.assertIs(module.main, main)
    self.assertEqual(set(module.__all__), {"PostToolUseScript", "main"})


if __name__ == "__main__":
  unittest.main()

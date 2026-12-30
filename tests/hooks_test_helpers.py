"""Shared hermetic helpers for SessionStart, PreToolUse, and PreInvocation hook tests (GH-711).

Centralizes repository script path constants, isolated hook subprocess execution
via ``sys.executable``, dynamic module loading, clean environment construction,
and isolated temporary workspace fixtures for split hook test suites.
"""

import contextlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

PRE_TOOL = os.path.join(REPO_ROOT, "scripts", "pre_tool_guard.py")
SESSION_START = os.path.join(REPO_ROOT, "scripts", "session_start.py")
PRE_INVOCATION = os.path.join(REPO_ROOT, "scripts", "pre_invocation.py")
MCP_SERVER = os.path.join(REPO_ROOT, "mcp", "server.py")


def run_hook(script_path, payload, cwd=None, env=None):
  """Executes a hook script in an isolated subprocess and parses its JSON decision."""
  proc = subprocess.run(
      [sys.executable, script_path],
      input=json.dumps(payload),
      text=True,
      capture_output=True,
      cwd=cwd or REPO_ROOT,
      env=env,
      check=True,
  )
  return json.loads(proc.stdout)


def _load_module(name, path):
  """Loads a repository Python script directly by file path."""
  spec = importlib.util.spec_from_file_location(name, path)
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


def _clean_hook_env(home_dir, **overrides):
  """Returns an environment isolated from host HOME, alerts, title escapes, and MAKEFILE_WORKFLOW_* vars (GH-269, GH-657).

  Args:
    home_dir: Ephemeral directory path assigned to ``HOME``.
    **overrides: Explicit environment variables applied after scrubbing and defaults.

  Returns:
    Environment dictionary safe for hook subprocesses and ``os.environ`` patches.
  """
  env = {
      k: v
      for k, v in os.environ.items()
      if not k.startswith("MAKEFILE_WORKFLOW_")
  }
  env["HOME"] = home_dir
  env["MAKEFLOW_DISABLE_ALERTS"] = "1"
  env["MAKEFLOW_DISABLE_TERMINAL_TITLE"] = "1"
  env.update(overrides)
  return env


@contextlib.contextmanager
def _isolated_hook_dirs():
  """Yields isolated workspace, seeded hook_cwd, fake HOME, and clean env (GH-269).

  Seeds ``active_subagent.json`` inside ``hook_cwd/.workflow/state`` so hook
  subprocesses honoring ``workspacePaths`` prove independence from ambient
  ``cwd`` airlock state, host ``HOME``, and ``MAKEFILE_WORKFLOW_*`` variables.

  Yields:
    Tuple of ``(ws_dir, hook_cwd, fake_home, clean_env)``.
  """
  with (
      tempfile.TemporaryDirectory() as ws_dir,
      tempfile.TemporaryDirectory() as hook_cwd,
      tempfile.TemporaryDirectory() as fake_home,
  ):
    hook_state = os.path.join(hook_cwd, ".workflow", "state")
    os.makedirs(hook_state)
    with open(
        os.path.join(hook_state, "active_subagent.json"),
        "w",
        encoding="utf-8",
    ) as f:
      json.dump(
          {
              "supervisorConversationId": "sup-live",
              "typeName": "tdd-worker",
              "dispatchedStepIdx": 20,
              "transcriptPath": "",
          },
          f,
      )
    yield ws_dir, hook_cwd, fake_home, _clean_hook_env(fake_home)

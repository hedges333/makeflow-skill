"""Shared hermetic helpers for Semgrep automated-scar test suites (GH-525, GH-711).

Provides repository root resolution, per-module isolated ``WORKFLOW_HOST_LOCK_DIR``
``setUpModule``/``tearDownModule`` hook factories (GH-705, SCAR-TEST-0045),
shadow-safe ``mcp/server.py`` loading, and temporary text/executable writers.
"""

import importlib.util
import os
import stat
import sys
import tempfile
from typing import Callable, Optional, Tuple
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)


def make_host_lock_module_hooks() -> Tuple[Callable[[], None], Callable[[], None]]:
  """Creates an isolated (setUpModule, tearDownModule) pair for WORKFLOW_HOST_LOCK_DIR (GH-705).

  Each split Semgrep test module calls this factory once so parallel test
  workers never share a mutable global temporary directory or lock state
  (SCAR-TEST-0045, SCAR-TEST-0051).

  Returns:
    Tuple of ``(set_up_module, tear_down_module)`` callables for ``unittest``.
  """
  state: dict[str, Optional[object]] = {"tmpdir": None, "patch": None}

  def _set_up_module() -> None:
    """Isolates WORKFLOW_HOST_LOCK_DIR per test module run (GH-705, SCAR-TEST-0045)."""
    tmpdir = tempfile.TemporaryDirectory(prefix="makeflow-sg-host-lock-")
    patcher = mock.patch.dict(
        os.environ,
        {"WORKFLOW_HOST_LOCK_DIR": tmpdir.name},
        clear=False,
    )
    patcher.start()
    state["tmpdir"] = tmpdir
    state["patch"] = patcher

  def _tear_down_module() -> None:
    """Restores WORKFLOW_HOST_LOCK_DIR and removes the ephemeral lock directory."""
    patcher = state["patch"]
    state["patch"] = None
    tmpdir = state["tmpdir"]
    state["tmpdir"] = None
    try:
      if patcher is not None:
        patcher.stop()
    finally:
      if tmpdir is not None:
        tmpdir.cleanup()

  return _set_up_module, _tear_down_module


def _load_makeflow_mcp_server():
  """Loads repository ``mcp/server.py`` directly without PyPI ``mcp`` shadowing."""
  server_path = os.path.join(REPO_ROOT, "mcp", "server.py")
  spec = importlib.util.spec_from_file_location(
      "makeflow_mcp_server_under_test", server_path
  )
  assert spec is not None and spec.loader is not None
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def _write_text(path: str, content: str) -> str:
  """Writes UTF-8 text to disk, creating parent directories."""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as handle:
    handle.write(content)
  return os.path.abspath(path)


def _write_executable(path: str, content: str) -> str:
  """Writes an executable script file to disk."""
  written = _write_text(path, content)
  os.chmod(written, os.stat(written).st_mode | stat.S_IEXEC)
  return written

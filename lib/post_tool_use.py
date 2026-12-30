"""PostToolUse hook that restores the Makeflow terminal title (GH-565).

The Antigravity CLI writes its own terminal title when an ``ask_question``
picker closes. This hook runs after the ``ask_question`` tool step. When a
ticket is active, it restores the Makeflow ticket title directly on the
controlling TTY without writing to stdout. On handled I/O, JSON, and import
errors, the hook prints ``{}`` and exits ``0``. Any other error exits non-zero,
and the host hook runner fails open. So the hook never blocks the agent.
"""

import json
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, TextIO

from lib.base_script import BaseScript, SilentArgumentParser
from lib.config import find_state_dir, is_ticket_active
from lib.hook_io import extract_hook_workspace_context, read_hook_payload

TITLE_RESTORE_TOOL_NAME = "ask_question"
TITLE_RESTORE_TOOL_NAMES: FrozenSet[str] = frozenset({
    TITLE_RESTORE_TOOL_NAME,
    "question",
    "AskUserQuestion",
})


def _extract_tool_name(payload: Dict[str, Any]) -> str:
  """Returns the ``toolCall.name`` string from a PostToolUse payload.

  Args:
    payload: Decoded Antigravity PostToolUse hook JSON dictionary.

  Returns:
    Tool name, or ``""`` when the field is missing or not a string.
  """
  tool_call = payload.get("toolCall")
  if not isinstance(tool_call, dict):
    return ""
  name = tool_call.get("name")
  return name if isinstance(name, str) else ""


class PostToolUseScript(BaseScript):
  """CLI runner for the Makeflow PostToolUse title restore hook (GH-565)."""

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI flags without consuming stdin.

    Args:
      args: Optional list of CLI arguments. Defaults to an empty list when None.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="post_tool_use.py",
        description=(
            "PostToolUse hook runner that restores the Makeflow terminal "
            "title after the ask_question tool step."
        ),
    )
    parser.parse_args(self.raw_args)

  def _restore_title(self) -> None:
    """Sets the ticket terminal title again when an active ticket exists.

    Raises:
      OSError: If state files or the terminal device cannot be accessed.
      ValueError: If stdin holds malformed JSON.
      ImportError: If the terminal title module cannot be imported.
    """
    payload = read_hook_payload(self.stdin)
    if _extract_tool_name(payload) not in TITLE_RESTORE_TOOL_NAMES:
      return
    workspace_paths, artifact_dir = extract_hook_workspace_context(payload)
    if not workspace_paths:
      raw_cwd = payload.get("cwd")
      if isinstance(raw_cwd, str) and raw_cwd.strip():
        workspace_paths = [raw_cwd.strip()]
    state_dir = find_state_dir(workspace_paths, artifact_dir)
    if not is_ticket_active(state_dir):
      return

    from lib.terminal_title import restore_hook_terminal_title

    restore_hook_terminal_title(state_dir)

  def run(self) -> int:
    """Executes the PostToolUse hook fail-open lifecycle.

    Catches ``OSError``, ``ValueError``, and ``ImportError`` only. Other
    errors propagate, and the host hook runner fails open on them.

    Returns:
      ``0`` after writing ``{}`` to stdout when no unhandled error occurs.
    """
    try:
      self._restore_title()
    except (OSError, ValueError, ImportError):
      pass
    self.stdout.write(json.dumps({}) + "\n")
    return 0


def main(
    args: Optional[Sequence[str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
) -> int:
  """Executes ``PostToolUseScript`` with explicit or default streams.

  Defaults ``args`` to ``[]`` when omitted so direct Python callers (such as
  unit tests) do not parse test-runner flags from ``sys.argv``.

  Args:
    args: Optional CLI arguments sequence. Defaults to ``[]``.
    stdout: Optional output stream. Defaults to ``sys.stdout``.
    stderr: Optional error stream. Defaults to ``sys.stderr``.
    stdin: Optional input stream. Defaults to ``sys.stdin``.

  Returns:
    Integer exit code returned by ``PostToolUseScript.execute()``.
  """
  return PostToolUseScript().execute(
      args=[] if args is None else list(args),
      stdout=stdout,
      stderr=stderr,
      stdin=stdin,
  )

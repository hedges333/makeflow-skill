"""Antigravity Stop hook guard for Target 90 SemVer release prompts (GH-479).

Enforces ``ask_question`` (SCAR-HCI-0008) before an agent yields a plain-text
Target 90 SemVer release prompt turn to the operator while keeping legitimate
pauses, errors, cancellations, background tasks, and continuation loops safe.
"""

import io
import json
import os
import re
from typing import Any, Dict, List, Optional, Sequence, TextIO

from lib.active_state import ActiveStateStore
from lib.guards.alert_policy import maybe_play_stop_alert
from lib.base_script import BaseScript, SilentArgumentParser
from lib.config import find_state_dir, resolve_workflow_config
from lib.guards.target90_guard import is_target90_autopilot_active
from lib.guards.turn_boundary import (
    _has_completed_ask_question_in_steps,
    _is_planner_response_step,
    _is_release_ask_question_call,
    _load_full_planner_content_map,
    _resolve_workspace_from_state_dir,
    _step_effective_index,
    _unwrap_json_val,
    is_human_user_input_step,
    load_transcript_steps,
    read_gate_entry,
    resolve_t90_entry_step_index,
)
from lib.hook_io import extract_hook_workspace_context, read_hook_payload
from lib.reflex import emit_reflex

STOP_HOOK_SYSTEM_MARKER = "Makefile Workflow Stop hook:"

_UNRELEASED_TOKEN_RE = re.compile(
    r"(?<![a-z0-9_])unreleased(?![a-z0-9_])", re.IGNORECASE
)
_SEMVER_LEVEL_TOKEN_RES = (
    re.compile(r"(?<![a-z0-9_])patch(?![a-z0-9_])", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9_])minor(?![a-z0-9_])", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9_])major(?![a-z0-9_])", re.IGNORECASE),
)
_SCAR_ANATOMY_MARKER_RES = (
    re.compile(r"(?im)(?:^|\b)\*{0,2}wound\*{0,2}\s*:"),
    re.compile(r"(?im)(?:^|\b)\*{0,2}trap\*{0,2}\s*:"),
    re.compile(r"(?im)(?:^|\b)\*{0,2}(?:permanent\s+)?reflex\*{0,2}\s*:"),
    re.compile(r"(?im)(?:^|\b)\*{0,2}socratic\s+probe\*{0,2}\s*:"),
)


def _allow_result() -> Dict[str, str]:
  """Returns the canonical fail-open Stop hook allow decision."""
  return {"decision": "allow"}


def _is_class1_scar_draft(text: str) -> bool:
  """Returns True when ``text`` contains Class 1 four-part scar draft anatomy."""
  anatomy_hits = sum(
      1 for pattern in _SCAR_ANATOMY_MARKER_RES if pattern.search(text)
  )
  return anatomy_hits >= 3


def has_release_prompt_signals(text: Any) -> bool:
  """Returns True when plain-text ``text`` appears to ask a Target 90 SemVer release prompt.

  Requires whole-token ``unreleased`` plus at least two SemVer bump level
  tokens (``patch``, ``minor``, ``major``) while explicitly excluding Class 1
  four-part synthetic scar draft reviews (``Wound``, ``Trap``, ``Reflex``,
  ``Socratic Probe``) so legitimate Target 90 plain-text pauses stay unblocked.

  Args:
    text: Candidate assistant response text from the final ``PLANNER_RESPONSE``.

  Returns:
    True when SemVer release prompt signals match without Class 1 scar-draft
    anatomy, otherwise False.
  """
  if not isinstance(text, str) or not text.strip():
    return False
  if _is_class1_scar_draft(text):
    return False
  if not _UNRELEASED_TOKEN_RE.search(text):
    return False
  bump_hits = sum(
      1 for pattern in _SEMVER_LEVEL_TOKEN_RES if pattern.search(text)
  )
  return bump_hits >= 2


def extract_final_turn_planner_text(
    steps: Sequence[Dict[str, Any]],
    transcript_path: str = "",
    entry_step_idx: int = -1,
) -> str:
  """Extracts text from the final zero-tool-call ``PLANNER_RESPONSE`` in the current turn.

  Restricts inspection to steps after the latest human ``USER_INPUT`` step and
  strictly after ``entry_step_idx``. Recovers full response text from sibling
  ``transcript_full.jsonl`` when compact ``transcript.jsonl`` marks
  ``"content"`` inside ``truncated_fields``.

  Args:
    steps: Ordered sequence of parsed transcript step dictionaries.
    transcript_path: Optional path to ``transcript.jsonl`` for full-content
      truncation recovery.
    entry_step_idx: Effective step index of Target 90 entry, or ``-1`` when
      unbounded.

  Returns:
    Trimmed assistant response text when the final turn step is a plain-text
    ``PLANNER_RESPONSE`` with zero tool calls, otherwise an empty string.
  """
  if not steps:
    return ""

  last_user_pos = -1
  for idx, st in enumerate(steps):
    if is_human_user_input_step(st):
      last_user_pos = idx

  for pos in range(len(steps) - 1, last_user_pos, -1):
    st = steps[pos]
    if not _is_planner_response_step(st):
      continue
    eff_idx = _step_effective_index(st, pos)
    if entry_step_idx >= 0 and eff_idx <= entry_step_idx:
      return ""
    tool_calls = st.get("tool_calls")
    if isinstance(tool_calls, list) and len(tool_calls) > 0:
      return ""

    raw_content = _unwrap_json_val(st.get("content"))
    text = raw_content if isinstance(raw_content, str) else str(raw_content or "")
    truncated = st.get("truncated_fields")
    if (
        transcript_path
        and isinstance(truncated, list)
        and "content" in truncated
    ):
      full_map = _load_full_planner_content_map(transcript_path)
      s_idx = st.get("step_index")
      if (
          isinstance(s_idx, int)
          and not isinstance(s_idx, bool)
          and s_idx in full_map
      ):
        text = full_map[s_idx]
    return text.strip()

  return ""


def _build_continue_reason() -> str:
  """Formats the Stop hook continuation instruction referencing SCAR-HCI-0008."""
  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-HCI-0008",
      violation_code="TARGET90_RELEASE_PROMPT_REQUIRED",
      trigger=(
          "Target 90 turn stopped with zero tool calls after printing SemVer"
          " release options (Unreleased, patch, minor, major) in plain chat"
          " without calling ask_question."
      ),
      rejected=(
          "Yielding a plain-text SemVer release prompt at Target 90 instead of"
          " presenting a structured ask_question picker (SCAR-HCI-0008)."
      ),
      reflex=(
          "Call ask_question now with the four SemVer release options"
          " (Unreleased, patch, minor, major) and include concise option"
          " descriptions in chat content before running"
          " make -f .workflow/state/Makefile finish."
      ),
  )
  return f"{STOP_HOOK_SYSTEM_MARKER} {buf.getvalue().strip()}"


def evaluate_stop_hook(payload: Any) -> Dict[str, str]:
  """Evaluates an Antigravity ``Stop`` hook payload for Target 90 release prompts.

  Returns ``{"decision": "continue", "reason": "..."}`` only when every safety
  precondition holds:
  1. ``terminationReason == "NO_TOOL_CALL"``, ``fullyIdle is True``, and
     ``continuationActive`` is ``False`` (or omitted proto3 default).
  2. Active target in ``.workflow/state/active_target.json`` is ``T90`` with
     ``complete == False`` and ``release.promptOnFinish`` is ``True``.
  3. No completed post-T90 release ``ask_question`` exists in the transcript.
  4. The final plain-text ``PLANNER_RESPONSE`` contains SemVer release prompt
     signals without Class 1 scar-draft anatomy.

  Args:
    payload: Decoded Antigravity ``Stop`` hook JSON dictionary.

  Returns:
    Strict protojson response dictionary: ``{"decision": "continue", "reason": ...}``
    to force continuation, or ``{"decision": "allow"}`` to permit stopping.
  """
  if not isinstance(payload, dict):
    return _allow_result()
  if payload.get("terminationReason") != "NO_TOOL_CALL":
    return _allow_result()
  if payload.get("fullyIdle") is not True:
    return _allow_result()
  if payload.get("continuationActive", False) is not False:
    return _allow_result()

  workspace_paths, artifact_dir = extract_hook_workspace_context(payload)
  if not workspace_paths:
    raw_cwd = payload.get("cwd")
    if isinstance(raw_cwd, str) and raw_cwd.strip():
      workspace_paths = [raw_cwd.strip()]

  state_dir = find_state_dir(workspace_paths, artifact_dir)
  if not state_dir:
    return _allow_result()

  active_state = ActiveStateStore(state_dir).load()
  if active_state is None or not active_state.is_target_90():
    return _allow_result()

  ws_dir = _resolve_workspace_from_state_dir(state_dir)
  try:
    cfg = resolve_workflow_config(
        workspace_dir=ws_dir if ws_dir and os.path.isdir(ws_dir) else None
    )
    if not bool((cfg.get("release") or {}).get("promptOnFinish", True)):
      return _allow_result()
  except (OSError, ValueError):
    pass

  entry = read_gate_entry(state_dir)
  raw_transcript = payload.get("transcriptPath", "")
  transcript_path = (
      raw_transcript.strip() if isinstance(raw_transcript, str) else ""
  )
  if not transcript_path and isinstance(entry, dict):
    transcript_path = str(entry.get("transcriptPath") or "").strip()
  if not transcript_path or not os.path.isfile(transcript_path):
    return _allow_result()

  if is_target90_autopilot_active(state_dir, transcript_path=transcript_path):
    return _allow_result()

  steps = load_transcript_steps(transcript_path)
  if not steps:
    return _allow_result()

  entry_step_idx = resolve_t90_entry_step_index(
      steps, state_dir=state_dir, entry=entry
  )
  if _has_completed_ask_question_in_steps(
      steps, entry_step_idx, _is_release_ask_question_call
  ):
    return _allow_result()

  final_text = extract_final_turn_planner_text(
      steps, transcript_path=transcript_path, entry_step_idx=entry_step_idx
  )
  if not has_release_prompt_signals(final_text):
    return _allow_result()

  return {
      "decision": "continue",
      "reason": _build_continue_reason(),
  }


class StopGuardScript(BaseScript):
  """CLI runner for the Antigravity Stop hook guard (GH-479, SCAR-ARCH-0005)."""

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI flags without consuming stdin.

    Args:
      args: Optional list of CLI argument strings. Defaults to an empty list.

    Raises:
      HelpExit: When ``--help`` or ``-h`` is requested.
      ReflexArgumentError: When unknown flags or unexpected arguments are given.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="stop_guard.py",
        description=(
            "Stop hook runner enforcing ask_question for Target 90 SemVer"
            " release prompts (SCAR-HCI-0008)."
        ),
    )
    parser.parse_args(self.raw_args)

  def _emit_allow(self) -> int:
    """Writes a fail-open allow decision to stdout and returns exit code ``0``."""
    self.stdout.write(json.dumps(_allow_result()) + "\n")
    return 0

  def run(self) -> int:
    """Executes the Stop hook fail-open lifecycle.

    Returns:
      Always returns ``0`` so hook errors never block turn termination.
    """
    try:
      payload = read_hook_payload(self.stdin)
      result = evaluate_stop_hook(payload)
      self.stdout.write(json.dumps(result) + "\n")
      if hasattr(self.stdout, "flush"):
        self.stdout.flush()
      try:
        maybe_play_stop_alert(payload, result)
      except Exception:  # pylint: disable=broad-except
        pass
      return 0
    except Exception:  # pylint: disable=broad-except
      return self._emit_allow()


def main(
    args: Optional[Sequence[str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
) -> int:
  """Executes ``StopGuardScript`` with explicit or default streams.

  Defaults ``args`` to ``[]`` when omitted so direct Python callers (such as
  unit tests) do not accidentally parse test-runner flags from ``sys.argv``.

  Args:
    args: Optional CLI arguments sequence. Defaults to ``[]``.
    stdout: Optional output stream. Defaults to ``sys.stdout``.
    stderr: Optional error stream. Defaults to ``sys.stderr``.
    stdin: Optional input stream. Defaults to ``sys.stdin``.

  Returns:
    Integer exit code returned by ``StopGuardScript.execute()``.
  """
  return StopGuardScript().execute(
      args=[] if args is None else list(args),
      stdout=stdout,
      stderr=stderr,
      stdin=stdin,
  )

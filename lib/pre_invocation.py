"""Deterministic PreInvocation hook for post-compaction state reload (GH-392).

Detects completed ``CHECKPOINT`` compaction boundaries in Antigravity
``transcript.jsonl`` files and persists per-conversation cursors inside
``.workflow/state/compaction_cursor.json``.
"""

import json
import os
from typing import Any, Dict, List, Optional, Sequence, TextIO

from lib.active_state import (
    COMPACTION_CURSOR_FILENAME,
    ActiveStateStore,
    ActiveTargetState,
    atomic_write_text,
)
from lib.approval_state import ApprovalState, ApprovalStateStore
from lib.base_script import BaseScript, SilentArgumentParser
from lib.config import find_state_dir, is_ticket_active
from lib.hook_io import (
    extract_hook_workspace_context,
    format_system_message_payload,
    read_hook_payload,
)

FALLBACK_PHASE_MANUAL = "skills/makeflow/SKILL.md"

PHASE_MANUAL_BY_TARGET: Dict[str, str] = {
    "T00": "skills/makeflow/references/01_intake_and_branching.md",
    "T10": "skills/makeflow/references/01_intake_and_branching.md",
    "T15": "skills/makeflow/references/02_archaeology_and_planning.md",
    "T20": "skills/makeflow/references/02_archaeology_and_planning.md",
    "T30": "skills/makeflow/references/03_tdd_and_code_quality.md",
    "T40": "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "T42": "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "T45": "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "T50": "skills/makeflow/references/05_pre_commit_hygiene.md",
    "T60": "skills/makeflow/references/06_clean_commit_and_pr.md",
    "T70": "skills/makeflow/references/07_ci_and_bot_triage.md",
    "T75": "skills/makeflow/references/07_ci_and_bot_triage.md",
    "T80": "skills/makeflow/references/07_ci_and_bot_triage.md",
    "T90": "skills/makeflow/references/12_request_history_ledger.md",
}

_CHECKPOINT_MARKER = b"CHECKPOINT"


def resolve_phase_manual(target: str) -> str:
  """Resolves the canonical Makeflow reference manual path for ``target``.

  Args:
    target: Canonical Makeflow target identifier such as ``"T30"`` or ``"T45"``.

  Returns:
    Repository-relative path to the active phase manual, or
    ``skills/makeflow/SKILL.md`` when ``target`` is empty or unrecognized.
  """
  if not isinstance(target, str):
    return FALLBACK_PHASE_MANUAL
  normalized = target.strip().upper()
  return PHASE_MANUAL_BY_TARGET.get(normalized, FALLBACK_PHASE_MANUAL)


def _coerce_step_index(value: Any, fallback_idx: int) -> int:
  """Coerces a transcript ``step_index`` field to ``int``, falling back to ``fallback_idx``."""
  if isinstance(value, bool) or value is None:
    return fallback_idx
  try:
    return int(value)
  except (ValueError, TypeError):
    return fallback_idx


def find_latest_compaction_step(transcript_path: str) -> Optional[int]:
  """Finds the highest completed ``CHECKPOINT`` step index in ``transcript_path``.

  Scans ``transcript_path`` in binary mode with an ASCII ``CHECKPOINT``
  substring pre-check so normal invocations skip UTF-8 decoding and JSON
  parsing for non-checkpoint transcript lines.

  Args:
    transcript_path: Path to the Antigravity ``transcript.jsonl`` file.

  Returns:
    Highest integer step index among completed ``CHECKPOINT`` records, or
    ``None`` when no completed compaction record exists or the file is absent
    or unreadable.
  """
  if not transcript_path or not isinstance(transcript_path, str):
    return None
  if not os.path.isfile(transcript_path):
    return None

  latest_step: Optional[int] = None
  try:
    with open(transcript_path, "rb") as fh:
      for line_idx, raw_line in enumerate(fh):
        if _CHECKPOINT_MARKER not in raw_line:
          continue
        try:
          record = json.loads(raw_line.decode("utf-8", errors="replace"))
        except (ValueError, TypeError):
          continue
        if not isinstance(record, dict) or record.get("type") != "CHECKPOINT":
          continue
        raw_status = record.get("status")
        status = (
            raw_status.strip().upper() if isinstance(raw_status, str) else ""
        )
        if status and status != "DONE":
          continue
        step_idx = _coerce_step_index(record.get("step_index"), line_idx)
        if latest_step is None or step_idx > latest_step:
          latest_step = step_idx
  except OSError:
    return None

  return latest_step


class CompactionCursorStore:
  """Atomic repository for ``.workflow/state/compaction_cursor.json`` (GH-392).

  Attributes:
    state_dir: Path to the ``.workflow/state`` directory.
  """

  def __init__(self, state_dir: str) -> None:
    """Initializes the cursor store for a workflow state directory.

    Args:
      state_dir: Path to ``.workflow/state``.
    """
    self.state_dir: str = state_dir

  @property
  def path(self) -> str:
    """Returns the full path to ``compaction_cursor.json`` inside ``state_dir``.

    Returns:
      Filesystem path to ``compaction_cursor.json``.
    """
    return os.path.join(self.state_dir, COMPACTION_CURSOR_FILENAME)

  def _load_map(self) -> Dict[str, Dict[str, Any]]:
    """Loads the ``conversations`` cursor mapping, failing open to an empty dict."""
    if not self.state_dir or not os.path.isfile(self.path):
      return {}
    try:
      with open(self.path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
      return {}
    if not isinstance(data, dict):
      return {}
    raw_convs = data.get("conversations")
    if not isinstance(raw_convs, dict):
      return {}
    return {
        str(k): dict(v)
        for k, v in raw_convs.items()
        if isinstance(k, str) and k and isinstance(v, dict)
    }

  def get_cursor(self, conversation_key: str) -> Optional[int]:
    """Returns the last handled compaction step index for ``conversation_key``.

    Args:
      conversation_key: Unique conversation identifier or normalized transcript path.

    Returns:
      Last handled integer step index, or ``None`` if unseen or malformed.
    """
    if not conversation_key or not isinstance(conversation_key, str):
      return None
    entry = self._load_map().get(conversation_key)
    if not isinstance(entry, dict):
      return None
    raw_step = entry.get("lastCompactionStep")
    if isinstance(raw_step, bool) or not isinstance(raw_step, int):
      return None
    return raw_step

  def record_cursor(
      self,
      conversation_key: str,
      step_index: int,
      transcript_path: str = "",
  ) -> str:
    """Atomically persists ``step_index`` for ``conversation_key``.

    Args:
      conversation_key: Unique conversation identifier or normalized transcript path.
      step_index: Handled compaction ``CHECKPOINT`` step index.
      transcript_path: Optional source transcript path stored for diagnostics.

    Returns:
      Filesystem path to the persisted ``compaction_cursor.json`` file.

    Raises:
      ValueError: If ``conversation_key`` is empty or ``step_index`` is not an int.
    """
    if not conversation_key or not isinstance(conversation_key, str):
      raise ValueError("conversation_key must be a non-empty string.")
    if isinstance(step_index, bool) or not isinstance(step_index, int):
      raise ValueError("step_index must be an integer.")
    conversations = self._load_map()
    conversations[conversation_key] = {
        "lastCompactionStep": step_index,
        "transcriptPath": (
            transcript_path if isinstance(transcript_path, str) else ""
        ),
    }
    serialized = (
        json.dumps({"conversations": conversations}, indent=2, sort_keys=True)
        + "\n"
    )
    return atomic_write_text(
        self.path,
        serialized,
        prefix=".tmp_compaction_cursor_",
        suffix=".json",
    )


def build_compaction_reload_message(
    state_dir: str,
    active_state: Optional[ActiveTargetState],
    approval_state: Optional[ApprovalState],
    compaction_step: int,
) -> str:
  """Builds a compact post-compaction state reload system message.

  Args:
    state_dir: Path to the active ``.workflow/state`` directory.
    active_state: Loaded ``ActiveTargetState`` from ``active_target.json``, or
      ``None`` when unavailable.
    approval_state: Loaded ``ApprovalState`` from ``approvals.json``, or
      ``None`` when unavailable.
    compaction_step: Transcript step index of the detected ``CHECKPOINT``.

  Returns:
    Compact Simple English system message text instructing the model to reload
    canonical workflow state and phase rules fresh from disk.
  """
  target = active_state.target if active_state and active_state.target else "UNKNOWN"
  target_name = (
      active_state.target_name
      if active_state and active_state.target_name
      else ""
  )
  ticket_id = (
      active_state.ticket_id if active_state and active_state.ticket_id else ""
  )
  branch = active_state.branch if active_state and active_state.branch else ""

  target_label = f"{target} ({target_name})" if target_name else target
  state_parts = [f"target={target_label}"]
  if ticket_id:
    state_parts.append(f"ticket={ticket_id}")
  if branch:
    state_parts.append(f"branch={branch}")

  approvals = approval_state if approval_state is not None else ApprovalState()
  plan_status = "approved" if approvals.has_plan_approval() else "pending"
  if approvals.review is not None:
    review_status = f"approved (round {approvals.review.review_round})"
  else:
    review_status = "pending"

  phase_manual = resolve_phase_manual(target)
  return (
      f"Makefile Workflow detected context compaction at step "
      f"{compaction_step}. "
      f"Active state is {', '.join(state_parts)} in {state_dir}. "
      f"Approvals: plan={plan_status}, review={review_status}. "
      f"Treat this turn as Turn 1. "
      f"Call workflow_get_state before any other tool call. "
      f"Reload {phase_manual} fresh from disk. "
      f"Obey SCAR-PROC-102 and SCAR-PROC-161. "
      f"Never self-approve or bypass pause gates "
      f"(T20, T42, T45, T50, T60, T75). "
      f"Never call ask_question at a pause gate. "
      f"Stop with empty tool calls when awaiting human declaration."
  )


def _resolve_conversation_key(
    payload: Dict[str, Any], transcript_path: str
) -> str:
  """Resolves a stable per-conversation cursor key from hook input fields."""
  raw_conv_id = payload.get("conversationId")
  if isinstance(raw_conv_id, str) and raw_conv_id.strip():
    return raw_conv_id.strip()
  return os.path.abspath(transcript_path)


class PreInvocationScript(BaseScript):
  """CLI runner for the Makeflow PreInvocation compaction reload hook (GH-392)."""

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI flags without consuming stdin.

    Args:
      args: Optional list of CLI arguments. Defaults to an empty list when None.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="pre_invocation.py",
        description=(
            "PreInvocation hook runner that detects mid-session context "
            "compaction boundaries and injects fresh Makeflow state reminders."
        ),
    )
    parser.parse_args(self.raw_args)

  def _emit_empty(self) -> int:
    """Writes an empty JSON object to stdout and returns exit code ``0``."""
    self.stdout.write("{}\n")
    return 0

  def run(self) -> int:
    """Executes the PreInvocation hook fail-open lifecycle.

    Returns:
      Always returns ``0`` so hook errors never block model invocations.
    """
    try:
      payload = read_hook_payload(self.stdin)
      raw_transcript = payload.get("transcriptPath", "")
      transcript_path = (
          raw_transcript.strip() if isinstance(raw_transcript, str) else ""
      )
      if not transcript_path:
        return self._emit_empty()

      workspace_paths, artifact_dir = extract_hook_workspace_context(payload)
      state_dir = find_state_dir(workspace_paths, artifact_dir)
      if not is_ticket_active(state_dir):
        return self._emit_empty()

      latest_step = find_latest_compaction_step(transcript_path)
      if latest_step is None:
        return self._emit_empty()

      conv_key = _resolve_conversation_key(payload, transcript_path)
      cursor_store = CompactionCursorStore(state_dir)
      last_step = cursor_store.get_cursor(conv_key)
      if last_step is not None and latest_step <= last_step:
        return self._emit_empty()

      active_state = ActiveStateStore(state_dir).load()
      if active_state is not None and active_state.is_complete():
        return self._emit_empty()

      approval_state = ApprovalStateStore(state_dir).load()
      message = build_compaction_reload_message(
          state_dir=state_dir,
          active_state=active_state,
          approval_state=approval_state,
          compaction_step=latest_step,
      )
      try:
        cursor_store.record_cursor(
            conv_key, latest_step, transcript_path=transcript_path
        )
      except OSError:
        pass

      output = format_system_message_payload(message)
      self.stdout.write(json.dumps(output) + "\n")
      return 0
    except Exception:
      return self._emit_empty()


def main(
    args: Optional[Sequence[str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
) -> int:
  """Executes ``PreInvocationScript`` with explicit or default streams.

  Defaults ``args`` to ``[]`` when omitted so direct Python callers (such as
  unit tests) do not accidentally parse test-runner flags from ``sys.argv``.

  Args:
    args: Optional CLI arguments sequence. Defaults to ``[]``.
    stdout: Optional output stream. Defaults to ``sys.stdout``.
    stderr: Optional error stream. Defaults to ``sys.stderr``.
    stdin: Optional input stream. Defaults to ``sys.stdin``.

  Returns:
    Integer exit code returned by ``PreInvocationScript.execute()``.
  """
  return PreInvocationScript().execute(
      args=[] if args is None else list(args),
      stdout=stdout,
      stderr=stderr,
      stdin=stdin,
  )

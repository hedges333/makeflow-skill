"""Hook alert notification policy and supervisor session ownership (GH-783).

Decides whether ``PreToolUse`` and ``Stop`` hook events should ring an audio
alert, flash the originating terminal, and append a JSONL audit record.
Delegates sound resolution, audio playback, terminal flashing, and JSONL file
writing strictly to ``lib.alert_sound``.

Enforces a small allowlist on ``Stop`` hooks:
- Normal stops allow only ``NO_TOOL_CALL``; error/limit stops allow
  ``_ERROR_STOP_REASONS`` (keeping ``/compact`` ``TERMINAL_CUSTOM_HOOK`` and
  ``INJECTED_RESPONSE`` silent).
- Active tickets and Target 90 finish chimes allow ``Stop`` alerts only when
  ``payload.conversationId`` matches ``active_target.json``
  ``supervisorConversationId``, refreshed when explicit human ``USER_INPUT``
  runs on the ticket.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import os
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from lib.active_state import (
    ActiveStateStore,
    FINISH_ALERT_PENDING_FILENAME,
    atomic_write_text,
)
from lib.alert_sound import (
    DEFAULT_FLASH_DURATION_MS,
    DEFAULT_FLASH_GAP_MS,
    DEFAULT_FLASH_PULSES,
    PlaybackOutcome,
    append_alert_log_entry,
    flash_terminal_detached,
    is_alerts_disabled,
    is_terminal_flash_disabled,
    play_alert_detached,
    resolve_alert_log_path,
    resolve_sound_target,
)
from lib.config import (
    find_state_dir,
    is_ticket_active,
    load_notifications_bundle,
)
from lib.guards.turn_boundary import (
    is_human_user_input_step,
    load_transcript_steps,
)
from lib.hook_io import extract_hook_workspace_context

_ASK_QUESTION_TOOL_NAMES = frozenset({"ask_question", "question"})
_NORMAL_STOP_REASONS = frozenset({"NO_TOOL_CALL"})
_ERROR_STOP_REASONS = frozenset({
    "ERROR",
    "MAX_INVOCATIONS",
    "MAX_FORCED_INVOCATIONS",
    "MAX_TOKEN_BUDGET_EXCEEDED",
})
_HUMAN_USER_INPUT_SOURCES = frozenset({"", "USER", "USER_EXPLICIT", "HUMAN"})


def _resolve_hook_state_dir(payload: Mapping[str, Any]) -> Tuple[List[str], str]:
  """Extracts workspace paths and existing state directory from a hook payload."""
  workspace_paths, artifact_dir = extract_hook_workspace_context(payload)
  if not workspace_paths:
    raw_cwd = payload.get("cwd")
    if isinstance(raw_cwd, str) and raw_cwd.strip():
      workspace_paths = [raw_cwd.strip()]
  state_dir = find_state_dir(workspace_paths, artifact_dir)
  return workspace_paths, state_dir


def is_temporary_directory_name(path_or_name: str) -> bool:
  """Delegates temporary-directory detection lazily to ``lib.terminal_title``.

  Args:
    path_or_name: Directory path or basename candidate.

  Returns:
    True when ``path_or_name`` matches a temporary directory pattern.
  """
  from lib.terminal_title import is_temporary_directory_name as _check_temp_dir

  return _check_temp_dir(path_or_name)


def _is_temporary_workspace(
    workspace_paths: Sequence[str],
    state_dir: str = "",
    is_temp_dir_fn: Optional[Callable[[str], bool]] = None,
) -> bool:
  """Returns True when any workspace or state directory lives in a temp path (GH-783)."""
  checker = (
      is_temporary_directory_name
      if is_temp_dir_fn is None
      else is_temp_dir_fn
  )
  candidates: List[str] = [
      p for p in workspace_paths if isinstance(p, str) and p.strip()
  ]
  if state_dir and isinstance(state_dir, str):
    candidates.append(state_dir)
  for path in candidates:
    if checker(path):
      return True
  return False


def _is_subagent_payload(payload: Mapping[str, Any]) -> bool:
  """Returns True when hook payload metadata explicitly identifies a child subagent."""
  if payload.get("isSubagent") is True:
    return True
  for key in ("parentConversationId", "subagentType", "parentId"):
    val = payload.get(key)
    if isinstance(val, str) and val.strip():
      return True
  return False


def _is_human_operator_input_step(step: Any) -> bool:
  """Returns True when a transcript step represents explicit human operator input."""
  if not is_human_user_input_step(step):
    return False
  source = str(step.get("source") or "").strip().upper()
  return source in _HUMAN_USER_INPUT_SOURCES


def _transcript_has_human_user_input(transcript_path: str) -> bool:
  """Returns True when ``transcript_path`` contains an explicit human ``USER_INPUT`` step."""
  if not transcript_path or not os.path.isfile(transcript_path):
    return False
  steps = load_transcript_steps(transcript_path)
  return any(_is_human_operator_input_step(step) for step in steps)


def refresh_supervisor_conversation_id(
    payload: Any,
    state_dir: str = "",
) -> bool:
  """Records or refreshes ``supervisorConversationId`` in ``active_target.json``.

  Updates ``supervisorConversationId`` only when:
  1. An active (non-complete) ticket exists in ``state_dir``.
  2. The payload is not speculative (``readOnly`` / ``checkOnly``) and carries
     no child-subagent markers.
  3. ``payload.conversationId`` is non-empty and differs from the stored value.
  4. ``payload.transcriptPath`` contains at least one explicit human operator
     ``USER_INPUT`` step (supporting initial intake and human session resume
     while blocking child subagents and ``run_workflow`` workers).

  Args:
    payload: Decoded ``PreInvocation`` or ``PreToolUse`` hook payload dict.
    state_dir: Optional pre-resolved ``.workflow/state`` directory path.

  Returns:
    True when ``active_target.json`` was updated with a new supervisor ID,
    otherwise False.
  """
  if not isinstance(payload, dict):
    return False
  if bool(payload.get("readOnly") or payload.get("checkOnly")):
    return False
  if _is_subagent_payload(payload):
    return False

  conv_id = str(payload.get("conversationId") or "").strip()
  if not conv_id:
    return False

  eff_state_dir = state_dir
  if not eff_state_dir:
    _, eff_state_dir = _resolve_hook_state_dir(payload)
  if not eff_state_dir or not os.path.isdir(eff_state_dir):
    return False

  store = ActiveStateStore(eff_state_dir)
  active_state = store.load()
  if active_state is None or not active_state.is_active():
    return False
  if active_state.supervisor_conversation_id == conv_id:
    return False

  raw_transcript = payload.get("transcriptPath")
  transcript_path = (
      raw_transcript.strip() if isinstance(raw_transcript, str) else ""
  )
  if not _transcript_has_human_user_input(transcript_path):
    return False

  try:
    store.save(replace(active_state, supervisor_conversation_id=conv_id))
    return True
  except OSError:
    return False


def write_finish_alert_marker(
    state_dir: str,
    ticket_id: str = "",
    supervisor_conversation_id: str = "",
) -> bool:
  """Atomically writes the one-shot Target 90 completion alert marker.

  Records ``.workflow/state/.finish_alert_pending`` so the closing Target 90
  ``Stop`` hook plays ``notifications.finishSoundFile`` once for the owning
  supervisor session even after ``active_target.json`` transitions to
  ``COMPLETE``.

  Args:
    state_dir: Path to the ``.workflow/state`` directory.
    ticket_id: Optional completed ticket identifier.
    supervisor_conversation_id: Optional owning supervisor conversation ID.

  Returns:
    True when the marker file was written, else False.
  """
  if not state_dir or not isinstance(state_dir, str):
    return False
  marker_path = os.path.join(state_dir, FINISH_ALERT_PENDING_FILENAME)
  payload: Dict[str, Any] = {
      "ticketId": str(ticket_id or "").strip(),
      "createdAt": datetime.now(timezone.utc).isoformat(),
  }
  sup_cid = str(supervisor_conversation_id or "").strip()
  if sup_cid:
    payload["supervisorConversationId"] = sup_cid
  try:
    atomic_write_text(marker_path, json.dumps(payload, sort_keys=True) + "\n")
    return True
  except OSError:
    return False


def _peek_finish_alert_marker(state_dir: str) -> Optional[Dict[str, Any]]:
  """Reads ``.finish_alert_pending`` metadata without unlinking it."""
  if not state_dir or not isinstance(state_dir, str):
    return None
  marker_path = os.path.join(state_dir, FINISH_ALERT_PENDING_FILENAME)
  if not os.path.isfile(marker_path):
    return None
  try:
    with open(marker_path, "r", encoding="utf-8") as fh:
      parsed = json.load(fh)
    return parsed if isinstance(parsed, dict) else {}
  except (OSError, ValueError, TypeError):
    return {}


def consume_finish_alert_marker(state_dir: str) -> Optional[Dict[str, Any]]:
  """Atomically consumes the one-shot Target 90 completion alert marker.

  Reads marker metadata and unlinks ``.finish_alert_pending`` so only the
  single supervisor hook process that wins the unlink plays the completion
  sound.

  Args:
    state_dir: Path to the ``.workflow/state`` directory.

  Returns:
    Parsed marker dictionary when this caller consumed the marker, else ``None``.
  """
  if not state_dir or not isinstance(state_dir, str):
    return None
  marker_path = os.path.join(state_dir, FINISH_ALERT_PENDING_FILENAME)
  if not os.path.isfile(marker_path):
    return None
  data = _peek_finish_alert_marker(state_dir)
  if data is None:
    return None
  try:
    os.unlink(marker_path)
  except OSError:
    return None
  return data


def _load_state_ticket_and_target(
    state_dir: str, fallback_ticket_id: str = ""
) -> Tuple[str, str]:
  """Reads canonical ticketId and target from ``active_target.json`` fail-open."""
  ticket_id = str(fallback_ticket_id or "").strip()
  target = ""
  if state_dir and os.path.isdir(state_dir):
    try:
      active_state = ActiveStateStore(state_dir).load()
      if active_state is not None:
        if not ticket_id:
          ticket_id = active_state.ticket_id
        target = active_state.target
    except (OSError, ValueError, TypeError):
      pass
  return ticket_id, target


def _log_alert_evaluation(
    *,
    hook: str,
    payload: Mapping[str, Any],
    result: Mapping[str, Any],
    outcome: PlaybackOutcome,
    workspace_paths: Sequence[str],
    state_dir: str,
    log_path: str,
    tool_name: str = "",
    ticket_id_override: str = "",
    env: Optional[Mapping[str, str]] = None,
) -> None:
  """Appends one structured JSONL alert evaluation record fail-open."""
  if not log_path or is_alerts_disabled(env):
    return
  ticket_id, target = _load_state_ticket_and_target(
      state_dir, fallback_ticket_id=ticket_id_override
  )
  record = {
      "timestamp": datetime.now(timezone.utc).isoformat(),
      "hook": hook,
      "ticketId": ticket_id,
      "workspace": workspace_paths[0] if workspace_paths else "",
      "conversationId": str(payload.get("conversationId") or "").strip(),
      "target": target,
      "toolName": tool_name,
      "decision": str(result.get("decision") or "").strip().lower(),
      "terminationReason": str(payload.get("terminationReason") or "").strip(),
      "fullyIdle": payload.get("fullyIdle"),
      "played": bool(outcome.played),
      "backend": outcome.backend,
      "flashed": bool(outcome.flashed),
      "reason": outcome.reason,
  }
  append_alert_log_entry(log_path, record, env=env)


@dataclass(frozen=True)
class AlertPlaybackOutcome(PlaybackOutcome):
  """``PlaybackOutcome`` carrying optional resolved ticket metadata (GH-925).

  Attributes:
    ticket_id: Optional ticket identifier captured from a consumed Target 90
      finish marker before the marker file is unlinked.
  """

  ticket_id: str = ""


def build_alert_event_metadata(
    outcome: PlaybackOutcome,
    *,
    hook: str,
    payload: Optional[Mapping[str, Any]] = None,
    state_dir: str = "",
    ticket_id_override: str = "",
) -> Dict[str, Any]:
  """Builds structured JSON alert metadata for host plugins that delegate terminal flashes.

  Args:
    outcome: ``PlaybackOutcome`` returned by ``maybe_play_pre_tool_alert`` or
      ``maybe_play_stop_alert``.
    hook: Hook name such as ``"PreToolUse"`` or ``"Stop"``.
    payload: Optional hook payload used to resolve ``state_dir`` when omitted.
    state_dir: Optional pre-resolved ``.workflow/state`` directory path.
    ticket_id_override: Optional ticket identifier override (for example from a
      consumed Target 90 finish marker).

  Returns:
    Dictionary containing ``played``, ``flash``, ``pulses``, ``durationMs``,
    ``gapMs``, ``hook``, ``reason``, and ``ticketId``.
  """
  eff_state_dir = state_dir
  if not eff_state_dir and isinstance(payload, Mapping):
    _, eff_state_dir = _resolve_hook_state_dir(payload)
  fallback_ticket = str(
      ticket_id_override or getattr(outcome, "ticket_id", "") or ""
  ).strip()
  ticket_id, _ = _load_state_ticket_and_target(
      eff_state_dir, fallback_ticket_id=fallback_ticket
  )
  return {
      "played": bool(outcome.played),
      "flash": bool(outcome.played and outcome.flashed),
      "pulses": DEFAULT_FLASH_PULSES,
      "durationMs": DEFAULT_FLASH_DURATION_MS,
      "gapMs": DEFAULT_FLASH_GAP_MS,
      "hook": str(hook or "").strip(),
      "reason": str(outcome.reason or "").strip(),
      "ticketId": ticket_id,
  }


def _trigger_flash_if_enabled(
    outcome: PlaybackOutcome,
    notif_cfg: Mapping[str, Any],
    *,
    env: Optional[Mapping[str, str]] = None,
    pty_resolver: Optional[Callable[[], Optional[str]]] = None,
    popen_fn: Optional[Callable[..., Any]] = None,
    flash_fn: Optional[Callable[[], bool]] = None,
    delegate_flash: bool = False,
) -> PlaybackOutcome:
  """Triggers detached terminal flash when playback succeeded and ``flashTerminal`` is True.

  When ``delegate_flash`` is True, skips spawning ``flash_terminal_detached()``
  so a host plugin (such as OpenCode's per-window TUI plugin) can emit the
  reverse-video flash directly on its own controlling TTY, while still setting
  ``outcome.flashed = True`` unless terminal flashing is disabled by config or
  environment.
  """
  if not (outcome.played and notif_cfg.get("flashTerminal", True)):
    return outcome
  if delegate_flash:
    if is_terminal_flash_disabled(env):
      return outcome
    return replace(outcome, flashed=True)
  flashed = False
  try:
    flashed = (
        bool(flash_fn())
        if flash_fn is not None
        else flash_terminal_detached(
            env=env,
            pty_resolver=pty_resolver,
            popen_fn=popen_fn,
        )
    )
  except Exception:  # pylint: disable=broad-except
    flashed = False
  if flashed:
    return replace(outcome, flashed=True)
  return outcome


def maybe_play_pre_tool_alert(
    payload: Any,
    result: Any,
    *,
    env: Optional[Mapping[str, str]] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    which_fn: Optional[Callable[[str], Optional[str]]] = None,
    popen_fn: Optional[Callable[..., Any]] = None,
    tty_writer: Optional[Callable[[bytes], bool]] = None,
    pty_resolver: Optional[Callable[[], Optional[str]]] = None,
    flash_fn: Optional[Callable[[], bool]] = None,
    is_temp_dir_fn: Optional[Callable[[str], bool]] = None,
) -> PlaybackOutcome:
  """Evaluates ``PreToolUse`` alert gates and spawns detached playback when warranted.

  Plays only when ``notifications.onAskQuestion`` is True and the tool is
  ``ask_question`` (or ``question``) with final decision ``"allow"``. Never
  plays on non-question tools (including hook ``"ask"`` or ``"force_ask"``
  confirmations), ``"deny"`` decisions, speculative ``readOnly``/``checkOnly``
  checks, temporary test workspaces (``is_temporary_directory_name``), or
  inactive tickets when ``activeTicketOnly`` is True. Triggers a detached
  terminal flash when ``played`` and ``notifications.flashTerminal`` are True,
  and appends a rolling JSONL log entry when ``notifications.logFile`` is set.

  Args:
    payload: Decoded Antigravity ``PreToolUse`` hook payload dictionary.
    result: Final hook decision dictionary emitted by ``evaluate_tool_call()``.
    env: Optional environment mapping override.
    agent: Optional agent profile name override.
    home_dir: Optional home directory override.
    plugin_root: Optional Makeflow plugin root override.
    which_fn: Optional ``shutil.which`` override for testing.
    popen_fn: Optional ``subprocess.Popen`` override for testing.
    tty_writer: Optional ``/dev/tty`` writer override for testing.
    pty_resolver: Optional direct PTY resolver override for testing.
    flash_fn: Optional terminal flash callback override for testing.
    is_temp_dir_fn: Optional temporary-directory detector override for testing.

  Returns:
    ``PlaybackOutcome`` indicating whether detached playback and flash started.
  """
  if not isinstance(payload, dict) or not isinstance(result, dict):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="invalid_payload"
    )
  if bool(payload.get("readOnly") or payload.get("checkOnly")):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="read_only"
    )
  if is_alerts_disabled(env):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="disabled_by_env"
    )

  workspace_paths, state_dir = _resolve_hook_state_dir(payload)
  if _is_temporary_workspace(
      workspace_paths, state_dir, is_temp_dir_fn=is_temp_dir_fn
  ):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="temporary_workspace"
    )

  decision = str(result.get("decision") or "").strip().lower()
  raw_tc = payload.get("toolCall")
  tool_name = (
      str(raw_tc.get("name") or "").strip() if isinstance(raw_tc, dict) else ""
  )
  is_ask_tool = tool_name in _ASK_QUESTION_TOOL_NAMES

  if not is_ask_tool:
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="not_prompting_user"
    )

  if decision == "deny":
    outcome = PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="denied"
    )
    bundle = load_notifications_bundle(
        {"workspacePaths": workspace_paths},
        agent=agent,
        home_dir=home_dir,
        plugin_root=plugin_root,
        env=env,
    )
    log_path = resolve_alert_log_path(
        bundle.config.get("logFile", ""),
        base_dir=bundle.log_base_dir,
        home_dir=home_dir,
        workspace_dir=workspace_paths[0] if workspace_paths else None,
    )
    _log_alert_evaluation(
        hook="PreToolUse",
        payload=payload,
        result=result,
        outcome=outcome,
        workspace_paths=workspace_paths,
        state_dir=state_dir,
        log_path=log_path,
        tool_name=tool_name,
        env=env,
    )
    return outcome

  if decision != "allow":
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="not_prompting_user"
    )

  bundle = load_notifications_bundle(
      {"workspacePaths": workspace_paths},
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
      env=env,
  )
  notif_cfg = bundle.config
  log_path = resolve_alert_log_path(
      notif_cfg.get("logFile", ""),
      base_dir=bundle.log_base_dir,
      home_dir=home_dir,
      workspace_dir=workspace_paths[0] if workspace_paths else None,
  )

  def _finish(out: PlaybackOutcome) -> PlaybackOutcome:
    _log_alert_evaluation(
        hook="PreToolUse",
        payload=payload,
        result=result,
        outcome=out,
        workspace_paths=workspace_paths,
        state_dir=state_dir,
        log_path=log_path,
        tool_name=tool_name,
        env=env,
    )
    return out

  if not notif_cfg.get("onAskQuestion", True):
    return _finish(
        PlaybackOutcome(
            played=False, backend="", resolved_path="", reason="on_ask_disabled"
        )
    )
  if notif_cfg.get("activeTicketOnly", True) and not is_ticket_active(state_dir):
    return _finish(
        PlaybackOutcome(
            played=False,
            backend="",
            resolved_path="",
            reason="no_active_ticket",
        )
    )

  target = resolve_sound_target(
      notif_cfg.get("soundFile", ""),
      base_dir=bundle.sound_base_dir,
      plugin_root=plugin_root,
      home_dir=home_dir,
      workspace_dir=workspace_paths[0] if workspace_paths else None,
  )
  outcome = play_alert_detached(
      target,
      env=env,
      which_fn=which_fn,
      popen_fn=popen_fn,
      tty_writer=tty_writer,
  )
  outcome = _trigger_flash_if_enabled(
      outcome,
      notif_cfg,
      env=env,
      pty_resolver=pty_resolver,
      popen_fn=popen_fn,
      flash_fn=flash_fn,
      delegate_flash=bool(payload.get("delegateFlash")),
  )
  return _finish(outcome)


def maybe_play_stop_alert(
    payload: Any,
    result: Any,
    *,
    env: Optional[Mapping[str, str]] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    which_fn: Optional[Callable[[str], Optional[str]]] = None,
    popen_fn: Optional[Callable[..., Any]] = None,
    tty_writer: Optional[Callable[[bytes], bool]] = None,
    pty_resolver: Optional[Callable[[], Optional[str]]] = None,
    flash_fn: Optional[Callable[[], bool]] = None,
    is_temp_dir_fn: Optional[Callable[[str], bool]] = None,
) -> PlaybackOutcome:
  """Evaluates ``Stop`` hook allowlist gates and spawns detached playback when warranted.

  Requires every allowlist precondition:
  1. Workspace is not a temporary test directory (``is_temporary_directory_name``).
  2. Final hook decision is ``"allow"`` (never ``"continue"``).
  3. ``fullyIdle`` is ``True`` (silencing background commands and subagent waits).
  4. ``terminationReason`` is ``"NO_TOOL_CALL"`` (normal stops) or in
     ``_ERROR_STOP_REASONS`` (errors and limits), silencing ``/compact``
     (``"TERMINAL_CUSTOM_HOOK"``), ``"INJECTED_RESPONSE"``, and
     ``"USER_CANCELED"``.
  5. Matching ``onStop`` or ``onError`` toggle is True.
  6. For an active ticket or pending Target 90 ``.finish_alert_pending`` marker,
     ``payload.conversationId`` must match the ticket's recorded
     ``supervisorConversationId``. Non-supervisor sessions stay silent and
     never consume ``.finish_alert_pending``.
  7. For non-ticket workspaces, alerts play only when ``activeTicketOnly`` is
     False and payload carries no child-subagent markers.

  Args:
    payload: Decoded Antigravity ``Stop`` hook payload dictionary.
    result: Final hook decision dictionary emitted by ``evaluate_stop_hook()``.
    env: Optional environment mapping override.
    agent: Optional agent profile name override.
    home_dir: Optional home directory override.
    plugin_root: Optional Makeflow plugin root override.
    which_fn: Optional ``shutil.which`` override for testing.
    popen_fn: Optional ``subprocess.Popen`` override for testing.
    tty_writer: Optional ``/dev/tty`` writer override for testing.
    pty_resolver: Optional direct PTY resolver override for testing.
    flash_fn: Optional terminal flash callback override for testing.
    is_temp_dir_fn: Optional temporary-directory detector override for testing.

  Returns:
    ``PlaybackOutcome`` indicating whether detached playback and flash started.
  """
  if not isinstance(payload, dict) or not isinstance(result, dict):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="invalid_payload"
    )
  if is_alerts_disabled(env):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="disabled_by_env"
    )

  workspace_paths, state_dir = _resolve_hook_state_dir(payload)
  if _is_temporary_workspace(
      workspace_paths, state_dir, is_temp_dir_fn=is_temp_dir_fn
  ):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="temporary_workspace"
    )
  bundle = load_notifications_bundle(
      {"workspacePaths": workspace_paths},
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
      env=env,
  )
  notif_cfg = bundle.config
  log_path = resolve_alert_log_path(
      notif_cfg.get("logFile", ""),
      base_dir=bundle.log_base_dir,
      home_dir=home_dir,
      workspace_dir=workspace_paths[0] if workspace_paths else None,
  )

  def _finish(
      out: PlaybackOutcome, *, ticket_id_override: str = ""
  ) -> PlaybackOutcome:
    _log_alert_evaluation(
        hook="Stop",
        payload=payload,
        result=result,
        outcome=out,
        workspace_paths=workspace_paths,
        state_dir=state_dir,
        log_path=log_path,
        ticket_id_override=ticket_id_override,
        env=env,
    )
    if ticket_id_override and not getattr(out, "ticket_id", ""):
      return AlertPlaybackOutcome(
          played=out.played,
          backend=out.backend,
          resolved_path=out.resolved_path,
          reason=out.reason,
          flashed=out.flashed,
          ticket_id=ticket_id_override,
      )
    return out

  if str(result.get("decision") or "").strip().lower() != "allow":
    return _finish(
        PlaybackOutcome(
            played=False,
            backend="",
            resolved_path="",
            reason="decision_not_allow",
        )
    )
  if payload.get("fullyIdle") is not True:
    return _finish(
        PlaybackOutcome(
            played=False, backend="", resolved_path="", reason="not_fully_idle"
        )
    )

  term_reason = str(payload.get("terminationReason") or "").strip()
  if term_reason == "USER_CANCELED":
    return _finish(
        PlaybackOutcome(
            played=False, backend="", resolved_path="", reason="user_canceled"
        )
    )
  if term_reason in _NORMAL_STOP_REASONS:
    toggle_key = "onStop"
  elif term_reason in _ERROR_STOP_REASONS:
    toggle_key = "onError"
  else:
    return _finish(
        PlaybackOutcome(
            played=False,
            backend="",
            resolved_path="",
            reason="unrecognized_termination_reason",
        )
    )

  if not notif_cfg.get(toggle_key, True):
    return _finish(
        PlaybackOutcome(
            played=False,
            backend="",
            resolved_path="",
            reason=f"{toggle_key}_disabled",
        )
    )

  payload_cid = str(payload.get("conversationId") or "").strip()
  active_state = (
      ActiveStateStore(state_dir).load()
      if state_dir and os.path.isdir(state_dir)
      else None
  )
  pending_finish = (
      _peek_finish_alert_marker(state_dir)
      if toggle_key == "onStop" and state_dir
      else None
  )

  marker_ticket_id = ""
  if pending_finish is not None:
    expected_sup_cid = (
        active_state.supervisor_conversation_id
        if active_state is not None
        else ""
    ) or str(pending_finish.get("supervisorConversationId") or "").strip()
    if not expected_sup_cid or payload_cid != expected_sup_cid:
      return _finish(
          PlaybackOutcome(
              played=False,
              backend="",
              resolved_path="",
              reason="not_supervisor_session",
          )
      )
    finish_marker = consume_finish_alert_marker(state_dir)
    if finish_marker is None:
      return _finish(
          PlaybackOutcome(
              played=False,
              backend="",
              resolved_path="",
              reason="no_active_ticket",
          )
      )
    marker_ticket_id = str(finish_marker.get("ticketId") or "").strip()
    raw_sound = notif_cfg.get("finishSoundFile", "")
    effective_base_dir = bundle.finish_sound_base_dir
  elif active_state is not None and active_state.is_active():
    expected_sup_cid = active_state.supervisor_conversation_id
    if not expected_sup_cid or payload_cid != expected_sup_cid:
      return _finish(
          PlaybackOutcome(
              played=False,
              backend="",
              resolved_path="",
              reason="not_supervisor_session",
          )
      )
    raw_sound = notif_cfg.get("soundFile", "")
    effective_base_dir = bundle.sound_base_dir
  else:
    if notif_cfg.get("activeTicketOnly", True):
      return _finish(
          PlaybackOutcome(
              played=False,
              backend="",
              resolved_path="",
              reason="no_active_ticket",
          )
      )
    if _is_subagent_payload(payload):
      return _finish(
          PlaybackOutcome(
              played=False,
              backend="",
              resolved_path="",
              reason="subagent_payload",
          )
      )
    raw_sound = notif_cfg.get("soundFile", "")
    effective_base_dir = bundle.sound_base_dir

  target = resolve_sound_target(
      raw_sound,
      base_dir=effective_base_dir,
      plugin_root=plugin_root,
      home_dir=home_dir,
      workspace_dir=workspace_paths[0] if workspace_paths else None,
  )
  outcome = play_alert_detached(
      target,
      env=env,
      which_fn=which_fn,
      popen_fn=popen_fn,
      tty_writer=tty_writer,
  )
  outcome = _trigger_flash_if_enabled(
      outcome,
      notif_cfg,
      env=env,
      pty_resolver=pty_resolver,
      popen_fn=popen_fn,
      flash_fn=flash_fn,
      delegate_flash=bool(payload.get("delegateFlash")),
  )
  return _finish(outcome, ticket_id_override=marker_ticket_id)

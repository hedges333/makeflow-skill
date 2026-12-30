"""Pure-Python Grok Build hook bridge and transcript normalizer (GH-850).

Translates Grok Build tool names, session transcripts (ACP ``updates.jsonl``
and raw ``chat_history.jsonl``), and lifecycle hook payloads into canonical
Makeflow guard contracts with zero third-party dependencies.
"""

import io
import json
import os
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, TextIO, Tuple

from lib.base_script import BaseScript, SilentArgumentParser
from lib.config import find_state_dir, is_plugin_dir, is_ticket_active
from lib.config.agent_paths import (
    _expand_agent_env_path,
    safe_abspath,
    safe_getcwd,
)
from lib.gates.workflow_gates import refresh_state_makefile_if_ignored
from lib.hook_io import read_hook_payload
from lib.session_start import set_dynamic_terminal_title

GROK_PHASE_WORKERS: FrozenSet[str] = frozenset({
    "archaeology-worker",
    "tdd-worker",
    "adversarial-critic",
    "triage-worker",
})

CANONICAL_MAKEFLOW_STEP_TYPES: FrozenSet[str] = frozenset({
    "USER_INPUT",
    "PLANNER_RESPONSE",
    "TOOL_RESULT",
    "GENERIC",
    "SYSTEM_MESSAGE",
    "CHECKPOINT",
})

_GROK_TOOL_ALIASES: Mapping[str, str] = {
    "bash": "Bash",
    "run_terminal_cmd": "run_terminal_cmd",
    "shell": "Bash",
    "read": "Read",
    "read_file": "read_file",
    "edit": "Edit",
    "strreplace": "StrReplace",
    "write": "Write",
    "askuserquestion": "AskUserQuestion",
    "task": "Task",
}


def normalize_grok_tool_name(tool_name: Any) -> str:
  """Normalizes a Grok Build tool name or double-underscore MCP name.

  Preserves recognized built-in Grok tool names (``Bash``, ``run_terminal_cmd``,
  ``Read``, ``read_file``, ``Edit``, ``StrReplace``, ``Write``,
  ``AskUserQuestion``, ``Task``) and unwraps double-underscore Makeflow MCP
  names (``makeflow__<tool>`` or ``mcp__makeflow__<tool>``) to their canonical
  Makeflow MCP tool identifier when applicable.

  Args:
    tool_name: Raw tool name from Grok hook stdin or transcript JSONL.

  Returns:
    Normalized non-empty tool name string, or ``""`` when empty.
  """
  cleaned = str(tool_name or "").strip()
  if not cleaned:
    return ""
  lowered = cleaned.lower()
  if lowered in _GROK_TOOL_ALIASES:
    return _GROK_TOOL_ALIASES[lowered]
  if lowered.startswith("mcp__makeflow__"):
    suffix = cleaned[len("mcp__makeflow__") :].strip()
    return suffix or cleaned
  if lowered.startswith("makeflow__"):
    suffix = cleaned[len("makeflow__") :].strip()
    return suffix or cleaned
  return cleaned


def _parse_json_dict(raw: Any) -> Dict[str, Any]:
  """Decodes a mapping or JSON-encoded object string into a dictionary."""
  if isinstance(raw, dict):
    return dict(raw)
  if isinstance(raw, str):
    stripped = raw.strip()
    if stripped.startswith("{"):
      try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
          return parsed
      except (json.JSONDecodeError, ValueError, TypeError):
        return {}
  return {}


def _extract_text_from_content(
    content: Any, *, preserve_whitespace: bool = False
) -> str:
  """Extracts text from Grok string, dict, or block-list message content.

  Args:
    content: Raw string, dict, or content-block list from Grok JSONL.
    preserve_whitespace: When True, preserves leading, trailing, and
      whitespace-only token deltas verbatim for streamed ACP chunks.

  Returns:
    Extracted text string.
  """
  if isinstance(content, str):
    return content if preserve_whitespace else content.strip()
  if isinstance(content, dict):
    for key in ("text", "content", "output", "result", "message"):
      val = content.get(key)
      if isinstance(val, str):
        if preserve_whitespace:
          if val != "":
            return val
        elif val.strip():
          return val.strip()
    nested = content.get("content")
    if isinstance(nested, (dict, list)):
      return _extract_text_from_content(
          nested, preserve_whitespace=preserve_whitespace
      )
    return ""
  if isinstance(content, list):
    parts: List[str] = []
    for item in content:
      if isinstance(item, str):
        if preserve_whitespace:
          if item != "":
            parts.append(item)
        elif item.strip():
          parts.append(item.strip())
      elif isinstance(item, dict):
        itype = str(item.get("type") or "").strip().lower()
        if itype in ("tool_use", "tool_call"):
          continue
        txt = _extract_text_from_content(
            item, preserve_whitespace=preserve_whitespace
        )
        if (preserve_whitespace and txt != "") or (
            not preserve_whitespace and txt
        ):
          parts.append(txt)
    if preserve_whitespace:
      return "".join(parts)
    return "\n".join(parts).strip()
  return ""


def _extract_phase_worker_from_args(args: Mapping[str, Any]) -> str:
  """Returns the Makeflow phase worker name from a Task tool args mapping."""
  for key in ("subagent_type", "subagentType", "agent", "TypeName", "typeName"):
    val = str(args.get(key) or "").strip()
    if val in GROK_PHASE_WORKERS:
      return val
  return ""


def _extract_acp_update_obj(record: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
  """Unwraps an ACP session update payload from a raw updates.jsonl record."""
  if "sessionUpdate" in record or "session_update" in record:
    return record
  raw_update = record.get("update")
  if isinstance(raw_update, Mapping):
    return raw_update
  params = record.get("params")
  if isinstance(params, Mapping) and isinstance(params.get("update"), Mapping):
    return params["update"]
  return None


def _extract_chat_tool_calls(record: Mapping[str, Any]) -> List[Tuple[str, Dict[str, Any], str]]:
  """Extracts ``(name, args, call_id)`` tuples from an assistant chat_history record."""
  extracted: List[Tuple[str, Dict[str, Any], str]] = []
  raw_tcs = record.get("tool_calls") or record.get("toolCalls")
  if isinstance(raw_tcs, list):
    for tc in raw_tcs:
      if not isinstance(tc, Mapping):
        continue
      call_id = str(tc.get("id") or tc.get("call_id") or tc.get("toolCallId") or "").strip()
      fn = tc.get("function")
      if isinstance(fn, Mapping):
        raw_name = fn.get("name")
        raw_args = fn.get("arguments")
      else:
        raw_name = tc.get("name") or tc.get("toolName") or tc.get("tool_name")
        raw_args = tc.get("args") or tc.get("arguments") or tc.get("input") or tc.get("toolInput")
      name = normalize_grok_tool_name(raw_name)
      if name:
        extracted.append((name, _parse_json_dict(raw_args), call_id))

  content = record.get("content")
  if isinstance(content, list):
    for block in content:
      if not isinstance(block, Mapping):
        continue
      btype = str(block.get("type") or "").strip().lower()
      if btype not in ("tool_use", "tool_call"):
        continue
      call_id = str(block.get("id") or block.get("toolCallId") or "").strip()
      name = normalize_grok_tool_name(
          block.get("name") or block.get("toolName") or block.get("tool_name")
      )
      raw_args = (
          block.get("input")
          or block.get("args")
          or block.get("arguments")
          or block.get("toolInput")
      )
      if name:
        extracted.append((name, _parse_json_dict(raw_args), call_id))
  return extracted


def is_grok_transcript_record(record: Mapping[str, Any]) -> bool:
  """Returns True when ``record`` uses Grok ACP ``updates.jsonl`` or ``chat_history.jsonl`` schema.

  Args:
    record: Parsed JSONL dictionary from a session transcript file.

  Returns:
    True if ``record`` carries ACP update keys or a chat ``role`` field
    without an uppercase Makeflow step ``type``.
  """
  if not isinstance(record, Mapping):
    return False
  raw_type = record.get("type")
  if isinstance(raw_type, str) and raw_type.strip() and raw_type.strip().isupper():
    return False
  if _extract_acp_update_obj(record) is not None:
    return True
  role = str(record.get("role") or "").strip().lower()
  return role in ("user", "assistant", "tool", "system")


def _is_canonical_makeflow_record(record: Mapping[str, Any]) -> bool:
  """Returns True when ``record`` already uses Makeflow canonical step schema."""
  step_type = str(record.get("type") or "").strip()
  return step_type in CANONICAL_MAKEFLOW_STEP_TYPES or (
      bool(step_type) and step_type.isupper()
  )


def normalize_grok_transcript_records(
    records: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
  """Normalizes Grok ``updates.jsonl`` and ``chat_history.jsonl`` records to Makeflow steps.

  Preserves already-canonical Makeflow step records unchanged so native
  Antigravity and OpenCode transcripts pass through with zero semantic drift.
  Translates Grok ACP stream updates (``user_message``, ``user_message_chunk``,
  ``agent_message``, ``agent_message_chunk``, ``tool_call``,
  ``tool_call_update``) and raw chat history messages (``role`` in ``user``,
  ``assistant``, ``tool``, ``system``) into canonical Makeflow steps
  (``USER_INPUT``, ``PLANNER_RESPONSE``, ``TOOL_RESULT``, ``SYSTEM_MESSAGE``)
  with sequential ``step_index`` integers.

  Args:
    records: Ordered sequence of parsed JSONL record dictionaries.

  Returns:
    Normalized list of Makeflow step dictionaries.
  """
  if not records:
    return []
  if not any(
      isinstance(rec, Mapping) and is_grok_transcript_record(rec)
      for rec in records
  ):
    return [dict(rec) for rec in records if isinstance(rec, Mapping)]

  steps: List[Dict[str, Any]] = []
  pending_user_chunks: List[str] = []
  pending_assistant_chunks: List[str] = []
  pending_tool_calls: List[Dict[str, Any]] = []
  tracked_task_workers: Dict[str, str] = {}
  last_task_worker: str = ""

  def _append_step(step: Dict[str, Any]) -> None:
    if "step_index" not in step:
      step["step_index"] = len(steps)
    steps.append(step)

  def _flush_user() -> None:
    if not pending_user_chunks:
      return
    text = "".join(pending_user_chunks).strip()
    pending_user_chunks.clear()
    _append_step({
        "type": "USER_INPUT",
        "source": "USER_EXPLICIT",
        "content": text,
    })

  def _flush_assistant() -> None:
    if not pending_assistant_chunks and not pending_tool_calls:
      return
    text = "".join(pending_assistant_chunks).strip()
    tcs = list(pending_tool_calls)
    pending_assistant_chunks.clear()
    pending_tool_calls.clear()
    _append_step({
        "type": "PLANNER_RESPONSE",
        "content": text,
        "tool_calls": tcs,
    })

  for rec in records:
    if not isinstance(rec, Mapping):
      continue
    if _is_canonical_makeflow_record(rec):
      _flush_user()
      _flush_assistant()
      _append_step(dict(rec))
      continue

    acp = _extract_acp_update_obj(rec)
    if acp is not None:
      upd_kind = str(
          acp.get("sessionUpdate") or acp.get("session_update") or ""
      ).strip().lower()
      if upd_kind in ("user_message", "user_message_chunk", "user_prompt"):
        _flush_assistant()
        is_chunk = upd_kind == "user_message_chunk"
        txt = _extract_text_from_content(
            acp.get("content"), preserve_whitespace=is_chunk
        )
        if is_chunk:
          if txt != "":
            pending_user_chunks.append(txt)
        else:
          if txt:
            if pending_user_chunks:
              pending_user_chunks.append("\n")
            pending_user_chunks.append(txt)
          _flush_user()
        continue

      if upd_kind in (
          "agent_message",
          "agent_message_chunk",
          "assistant_message",
          "assistant_message_chunk",
      ):
        _flush_user()
        is_chunk = upd_kind in ("agent_message_chunk", "assistant_message_chunk")
        txt = _extract_text_from_content(
            acp.get("content"), preserve_whitespace=is_chunk
        )
        if is_chunk:
          if txt != "":
            pending_assistant_chunks.append(txt)
        elif txt:
          if pending_assistant_chunks:
            pending_assistant_chunks.append("\n")
          pending_assistant_chunks.append(txt)
        continue

      if upd_kind in ("tool_call", "tool_use"):
        _flush_user()
        call_id = str(
            acp.get("toolCallId") or acp.get("callId") or acp.get("id") or ""
        ).strip()
        raw_name = (
            acp.get("toolName")
            or acp.get("tool_name")
            or acp.get("name")
            or acp.get("title")
        )
        tool_name = normalize_grok_tool_name(raw_name)
        args = _parse_json_dict(
            acp.get("rawInput")
            or acp.get("toolInput")
            or acp.get("input")
            or acp.get("args")
            or acp.get("arguments")
        )
        if tool_name:
          pending_tool_calls.append({"name": tool_name, "args": args})
          if tool_name in ("Task", "task"):
            worker = _extract_phase_worker_from_args(args)
            if worker:
              last_task_worker = worker
              if call_id:
                tracked_task_workers[call_id] = worker
        continue

      if upd_kind in ("tool_call_update", "tool_result"):
        status = str(acp.get("status") or "").strip().lower()
        has_output = any(
            acp.get(k) is not None
            for k in ("rawOutput", "output", "result", "content")
        )
        if upd_kind == "tool_call_update" and status not in (
            "completed",
            "complete",
            "done",
            "succeeded",
            "failed",
            "error",
            "",
        ):
          continue
        if upd_kind == "tool_call_update" and not status and not has_output:
          continue
        _flush_user()
        _flush_assistant()
        call_id = str(
            acp.get("toolCallId") or acp.get("callId") or acp.get("id") or ""
        ).strip()
        out_text = (
            _extract_text_from_content(acp.get("rawOutput"))
            or _extract_text_from_content(acp.get("output"))
            or _extract_text_from_content(acp.get("result"))
            or _extract_text_from_content(acp.get("content"))
            or "Tool completed."
        )
        _append_step({
            "type": "TOOL_RESULT",
            "content": out_text,
        })
        worker = tracked_task_workers.pop(call_id, "") if call_id else ""
        if not worker and str(acp.get("toolName") or acp.get("name") or "").strip() in ("Task", "task"):
          worker = last_task_worker
        if worker:
          _append_step({
              "type": "SYSTEM_MESSAGE",
              "content": f"Subagent {worker} completed.",
          })
        continue

      if upd_kind == "subagent_completed":
        _flush_user()
        _flush_assistant()
        _append_step({
            "type": "SYSTEM_MESSAGE",
            "content": _extract_text_from_content(acp.get("content")) or upd_kind,
        })
        continue

      if upd_kind == "system_message":
        _flush_user()
        _flush_assistant()
        continue

      continue

    role = str(rec.get("role") or "").strip().lower()
    if role == "user":
      _flush_assistant()
      raw_content = rec.get("content")
      if (
          isinstance(raw_content, list)
          and raw_content
          and all(
              isinstance(b, Mapping)
              and str(b.get("type") or "").strip().lower() == "tool_result"
              for b in raw_content
          )
      ):
        _flush_user()
        for block in raw_content:
          call_id = str(block.get("tool_use_id") or block.get("toolCallId") or "").strip()
          out_text = _extract_text_from_content(block.get("content")) or "Tool completed."
          _append_step({"type": "TOOL_RESULT", "content": out_text})
          worker = tracked_task_workers.pop(call_id, "") if call_id else ""
          if worker:
            _append_step({
                "type": "SYSTEM_MESSAGE",
                "content": f"Subagent {worker} completed.",
            })
        continue
      _flush_user()
      _append_step({
          "type": "USER_INPUT",
          "source": "USER_EXPLICIT",
          "content": _extract_text_from_content(raw_content),
      })
      continue

    if role == "assistant":
      _flush_user()
      _flush_assistant()
      text = _extract_text_from_content(rec.get("content"))
      tc_tuples = _extract_chat_tool_calls(rec)
      tcs: List[Dict[str, Any]] = []
      for name, args, call_id in tc_tuples:
        tcs.append({"name": name, "args": args})
        if name in ("Task", "task"):
          worker = _extract_phase_worker_from_args(args)
          if worker:
            last_task_worker = worker
            if call_id:
              tracked_task_workers[call_id] = worker
      _append_step({
          "type": "PLANNER_RESPONSE",
          "content": text,
          "tool_calls": tcs,
      })
      continue

    if role == "tool":
      _flush_user()
      _flush_assistant()
      call_id = str(
          rec.get("tool_call_id") or rec.get("toolCallId") or rec.get("call_id") or ""
      ).strip()
      out_text = _extract_text_from_content(rec.get("content")) or "Tool completed."
      _append_step({
          "type": "TOOL_RESULT",
          "content": out_text,
      })
      worker = tracked_task_workers.pop(call_id, "") if call_id else ""
      if not worker and str(rec.get("name") or rec.get("tool_name") or "").strip() in ("Task", "task"):
        worker = last_task_worker
      if worker:
        _append_step({
            "type": "SYSTEM_MESSAGE",
            "content": f"Subagent {worker} completed.",
        })
      continue

    if role == "system":
      _flush_user()
      _flush_assistant()
      continue

  _flush_user()
  _flush_assistant()
  return steps


def resolve_grok_transcript_path(
    payload: Mapping[str, Any],
    home_dir: Optional[str] = None,
) -> str:
  """Resolves the active Grok Build session transcript JSONL file path.

  Checks explicit ``transcript_path`` or ``transcriptPath`` first (resolving
  directories to ``updates.jsonl`` then ``chat_history.jsonl``). When omitted,
  searches ``<GROK_HOME or ~/.grok>/sessions/*/<sessionId>/`` for
  ``updates.jsonl`` first and ``chat_history.jsonl`` as fallback.

  Args:
    payload: Raw Grok Build hook JSON payload dictionary.
    home_dir: Optional home directory override for hermetic testing.

  Returns:
    Absolute path to the discovered transcript JSONL file, or ``""`` if none
    exists.
  """
  if not isinstance(payload, Mapping):
    return ""

  raw_path = str(
      payload.get("transcript_path") or payload.get("transcriptPath") or ""
  ).strip()
  if raw_path:
    abs_path = safe_abspath(os.path.expanduser(raw_path))
    if os.path.isfile(abs_path):
      return abs_path
    if os.path.isdir(abs_path):
      for fname in ("updates.jsonl", "chat_history.jsonl"):
        cand = os.path.join(abs_path, fname)
        if os.path.isfile(cand):
          return cand
    return abs_path

  session_id = str(
      payload.get("sessionId") or payload.get("session_id") or ""
  ).strip()
  if not session_id or session_id in (".", "..") or any(
      ch in session_id for ch in ("/", "\\", "\x00")
  ):
    return ""

  base_home = (
      safe_abspath(os.path.expanduser(home_dir))
      if home_dir
      else safe_abspath(os.path.expanduser("~"))
  )
  grok_home_env = os.getenv("GROK_HOME", "").strip()
  if grok_home_env:
    grok_home = _expand_agent_env_path(grok_home_env, base_home)
  else:
    grok_home = os.path.join(base_home, ".grok")

  sessions_root = os.path.join(grok_home, "sessions")
  if not os.path.isdir(sessions_root):
    return ""

  # Direct match or encoded-cwd parent directory scan
  candidates = [os.path.join(sessions_root, session_id)]
  try:
    for entry in sorted(os.listdir(sessions_root)):
      sub = os.path.join(sessions_root, entry, session_id)
      if os.path.isdir(sub):
        candidates.append(sub)
  except OSError:
    pass

  for session_dir in candidates:
    if not os.path.isdir(session_dir):
      continue
    for fname in ("updates.jsonl", "chat_history.jsonl"):
      cand = os.path.join(session_dir, fname)
      if os.path.isfile(cand):
        return cand
  return ""


def _extract_grok_workspace_paths(payload: Mapping[str, Any]) -> List[str]:
  """Extracts deduplicated non-empty workspace root paths from a Grok payload."""
  roots: List[str] = []
  seen = set()
  raw_list = payload.get("workspacePaths")
  if isinstance(raw_list, list):
    for item in raw_list:
      if isinstance(item, str) and item.strip():
        cleaned = item.strip()
        if cleaned not in seen:
          seen.add(cleaned)
          roots.append(cleaned)
  for key in ("workspaceRoot", "workspace_root", "cwd"):
    val = payload.get(key)
    if isinstance(val, str) and val.strip():
      cleaned = val.strip()
      if cleaned not in seen:
        seen.add(cleaned)
        roots.append(cleaned)
  return roots


def translate_grok_payload(
    payload: Mapping[str, Any],
    home_dir: Optional[str] = None,
) -> Tuple[str, Dict[str, Any]]:
  """Translates a Grok Build hook stdin dictionary into a canonical Makeflow payload.

  Normalizes ``hookEventName``, ``sessionId``, ``workspaceRoot`` / ``cwd``,
  ``transcript_path`` / ``transcriptPath``, ``toolName``, and ``toolInput`` into
  the canonical Makeflow hook dictionary expected by ``pre_tool_guard``,
  ``post_tool_use``, ``session_start``, and ``stop_guard``.

  Args:
    payload: Decoded JSON object received on Grok hook stdin.
    home_dir: Optional home directory override for session transcript discovery.

  Returns:
    Tuple ``(event_name, canonical_payload)`` where ``event_name`` is the
    trimmed Grok lifecycle event string.
  """
  if not isinstance(payload, Mapping):
    return "", {}

  event_name = str(
      payload.get("hookEventName")
      or payload.get("hook_event_name")
      or payload.get("event")
      or ""
  ).strip()
  workspace_paths = _extract_grok_workspace_paths(payload)
  session_id = str(
      payload.get("sessionId")
      or payload.get("session_id")
      or payload.get("conversationId")
      or ""
  ).strip()
  transcript_path = resolve_grok_transcript_path(payload, home_dir=home_dir)

  raw_tc = payload.get("toolCall")
  if isinstance(raw_tc, Mapping):
    raw_name = raw_tc.get("name")
    raw_args = raw_tc.get("args")
  else:
    raw_name = payload.get("toolName") or payload.get("tool_name")
    raw_args = (
        payload.get("toolInput")
        if "toolInput" in payload
        else payload.get("tool_input")
    )
  tool_name = normalize_grok_tool_name(raw_name)
  tool_args = _parse_json_dict(raw_args)

  canonical: Dict[str, Any] = {
      "workspacePaths": workspace_paths,
      "conversationId": session_id,
      "transcriptPath": transcript_path,
  }
  raw_cwd = payload.get("cwd")
  if isinstance(raw_cwd, str) and raw_cwd.strip():
    canonical["cwd"] = raw_cwd.strip()
  if tool_name:
    canonical["toolCall"] = {"name": tool_name, "args": tool_args}
  if payload.get("readOnly") or payload.get("checkOnly"):
    canonical["readOnly"] = True

  if event_name == "Stop":
    canonical["terminationReason"] = str(
        payload.get("terminationReason") or "NO_TOOL_CALL"
    )
    canonical["fullyIdle"] = bool(payload.get("fullyIdle", True))
    canonical["continuationActive"] = bool(
        payload.get("continuationActive")
        or payload.get("stop_hook_active")
        or payload.get("stopHookActive")
        or False
    )

  return event_name, canonical


def _handle_observe_only_event(workspace_paths: List[str]) -> Dict[str, Any]:
  """Handles observe-only Grok SessionStart and UserPromptSubmit events cleanly."""
  if workspace_paths:
    candidate_roots = workspace_paths
  else:
    cwd = safe_getcwd()
    candidate_roots = [cwd] if (cwd and not is_plugin_dir(cwd)) else []

  for root in candidate_roots:
    if not is_plugin_dir(root):
      refresh_state_makefile_if_ignored(root)

  state_dir = find_state_dir(workspace_paths, "")
  if is_ticket_active(state_dir):
    ws_root = workspace_paths[0] if workspace_paths else safe_getcwd()
    if ws_root:
      set_dynamic_terminal_title(ws_root)
  return {}


def dispatch_grok_hook(
    payload: Mapping[str, Any],
    home_dir: Optional[str] = None,
) -> Tuple[int, Dict[str, Any], str]:
  """Dispatches one Grok Build hook payload to the matching Makeflow guard.

  Args:
    payload: Decoded JSON object received on Grok hook stdin.
    home_dir: Optional home directory override for hermetic testing.

  Returns:
    Tuple ``(exit_code, response_dict, stderr_text)`` where blocking
    ``PreToolUse`` or ``Stop`` verdicts return exit code ``2`` and non-empty
    ``stderr_text`` alongside structured top-level ``decision`` JSON.
  """
  event_name, canonical = translate_grok_payload(payload, home_dir=home_dir)
  if not event_name:
    return 0, {}, ""

  if event_name == "PreToolUse":
    from lib.guards.pre_tool_guard import evaluate_tool_call

    result = evaluate_tool_call(canonical)
    decision = str(result.get("decision") or "allow").strip().lower()
    reason = str(result.get("reason") or "").strip()
    if decision == "deny":
      return 2, {"decision": "deny", "reason": reason}, reason
    if decision == "force_ask":
      return 0, {"decision": "ask", "reason": reason}, ""
    return 0, {"decision": "allow"}, ""

  if event_name == "PostToolUse":
    from lib.post_tool_use import PostToolUseScript

    PostToolUseScript().execute(
        args=[],
        stdin=io.StringIO(json.dumps(canonical, allow_nan=False)),
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )
    return 0, {}, ""

  if event_name in ("SessionStart", "UserPromptSubmit"):
    return 0, _handle_observe_only_event(canonical.get("workspacePaths") or []), ""

  if event_name == "Stop":
    from lib.guards.stop_guard import evaluate_stop_hook

    result = evaluate_stop_hook(canonical)
    decision = str(result.get("decision") or "allow").strip().lower()
    reason = str(result.get("reason") or "").strip()
    if decision == "continue":
      return 2, {"decision": "block", "reason": reason}, reason
    return 0, {"decision": "allow"}, ""

  return 0, {}, ""


class GrokHookScript(BaseScript):
  """CLI runner bridging Grok Build JSON hooks to Makeflow guards (GH-850, SCAR-ARCH-0005)."""

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI flags without consuming stdin.

    Args:
      args: Optional list of CLI argument strings. Defaults to an empty list.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="grok_hook.py",
        description=(
            "Pure-Python hook bridge translating Grok Build stdin JSON into "
            "Makeflow PreToolUse, PostToolUse, SessionStart, UserPromptSubmit, "
            "and Stop hook contracts."
        ),
    )
    parser.parse_args(self.raw_args)

  def run(self) -> int:
    """Reads Grok hook JSON from stdin, dispatches to Makeflow guards, and writes stdout.

    Fails open with ``{}`` and exit code ``0`` on malformed JSON or unexpected
    runtime errors so hook I/O failures never wedge a Grok Build session.

    Returns:
      Exit code ``0`` for allow/ask/observe-only events, or ``2`` for explicit
      ``PreToolUse`` deny and ``Stop`` block verdicts.
    """
    try:
      payload = read_hook_payload(self.stdin)
      exit_code, response, stderr_text = dispatch_grok_hook(payload)
      self.stdout.write(json.dumps(response, allow_nan=False) + "\n")
      if stderr_text:
        self.stderr.write(stderr_text + "\n")
      return exit_code
    except Exception as exc:
      self.stderr.write(f"grok_hook fail-open: {exc}\n")
      self.stdout.write(json.dumps({}, allow_nan=False) + "\n")
      return 0


def main(
    args: Optional[Sequence[str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
) -> int:
  """Executes ``GrokHookScript`` with explicit or default streams.

  Defaults ``args`` to ``[]`` when omitted so direct Python callers (such as
  unit tests) do not parse test-runner flags from ``sys.argv``.

  Args:
    args: Optional CLI arguments sequence. Defaults to ``[]``.
    stdout: Optional output stream. Defaults to ``sys.stdout``.
    stderr: Optional error stream. Defaults to ``sys.stderr``.
    stdin: Optional input stream. Defaults to ``sys.stdin``.

  Returns:
    Integer exit code returned by ``GrokHookScript.execute()``.
  """
  return GrokHookScript().execute(
      args=[] if args is None else list(args),
      stdout=stdout,
      stderr=stderr,
      stdin=stdin,
  )

"""Audit raw agy transcript.jsonl logs for workflow_query_scars usage (GH-365).

Scans agy session transcripts to extract every ``workflow_query_scars`` tool
invocation, its decoded input arguments, and its returned scar IDs from both
inline JSON responses and spilled ``output.txt`` files.
"""

from collections import Counter, deque
from dataclasses import dataclass
import json
import os
import re
from typing import Any, Deque, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import unquote

from lib.base_script import BaseScript, ScriptArgumentParser
from lib.review_chat_template import (
    VALID_NBO_DISPLAY_FORMATS,
    normalize_nbo_display_format,
    validate_review_chat_response,
)

DEFAULT_BRAIN_DIR = os.path.join("~", ".gemini", "antigravity-cli", "brain")

_SPILLED_OUTPUT_RE = re.compile(
    r"The output was large and was saved to:\s*file://([^\s]+)"
)
_SCAR_ID_RE = re.compile(r"\bSCAR-(?:[A-Z0-9]+-)+\d+\b")
_SCAR_ID_PARTS_RE = re.compile(r"^(SCAR-(?:[A-Z0-9]+-)+)(\d+)$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


@dataclass(frozen=True)
class ScarQueryCall:
  """Immutable record of one extracted ``workflow_query_scars`` tool call.

  Attributes:
    transcript_path: Absolute path to the source ``transcript.jsonl`` file.
    step_index: Integer step index of the ``PLANNER_RESPONSE`` record.
    arguments: Decoded dictionary of input arguments passed to the tool.
    returned_scar_ids: Ordered, deduplicated tuple of returned scar ID strings.
    total_results: Reported or derived total result count for the query.
    response_missing: True when no paired response payload could be parsed.
  """

  transcript_path: str
  step_index: int
  arguments: Dict[str, Any]
  returned_scar_ids: Tuple[str, ...]
  total_results: int
  response_missing: bool = False

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this tool call record into a JSON-compatible dictionary.

    Returns:
      Dictionary containing transcript path, step index, arguments, returned
      scar IDs, total results, and response status.
    """
    return {
        "transcript_path": self.transcript_path,
        "step_index": self.step_index,
        "arguments": dict(self.arguments),
        "returned_scar_ids": list(self.returned_scar_ids),
        "total_results": self.total_results,
        "response_missing": self.response_missing,
    }


def _decode_maybe_json(value: Any) -> Any:
  """Decode a JSON-encoded string when possible, returning other values as-is."""
  if not isinstance(value, str):
    return value
  stripped = value.strip()
  if not stripped:
    return value
  try:
    return json.loads(stripped)
  except (ValueError, TypeError):
    return value


def _extract_scar_call_arguments(tool_call: Dict[str, Any]) -> Optional[Dict[str, Any]]:
  """Return decoded arguments if ``tool_call`` invokes ``workflow_query_scars``."""
  name = str(tool_call.get("name") or "").strip()
  raw_args = tool_call.get("args")
  if not isinstance(raw_args, dict):
    raw_args = {}

  if name == "call_mcp_tool":
    tool_name = _decode_maybe_json(raw_args.get("ToolName"))
    if tool_name != "workflow_query_scars":
      return None
    decoded_args = _decode_maybe_json(raw_args.get("Arguments"))
    return decoded_args if isinstance(decoded_args, dict) else {}

  if name == "workflow_query_scars" or name.endswith("__workflow_query_scars"):
    return {key: _decode_maybe_json(val) for key, val in raw_args.items()}

  return None


def _parse_response_payload(content: str) -> Optional[Dict[str, Any]]:
  """Parse a ``workflow_query_scars`` JSON response from inline or spilled text."""
  if not isinstance(content, str) or not content.strip():
    return None

  spilled_match = _SPILLED_OUTPUT_RE.search(content)
  if spilled_match:
    spilled_path = unquote(spilled_match.group(1))
    if not os.path.isfile(spilled_path):
      return None
    try:
      with open(spilled_path, "r", encoding="utf-8", errors="replace") as handle:
        raw_text = handle.read()
    except OSError:
      return None
  else:
    raw_text = content

  brace_index = raw_text.find("{")
  if brace_index < 0:
    return None

  decoder = json.JSONDecoder()
  try:
    payload, _ = decoder.raw_decode(raw_text, brace_index)
  except (ValueError, TypeError):
    return None
  return payload if isinstance(payload, dict) else None


def _extract_scar_ids_from_payload(payload: Dict[str, Any]) -> Tuple[Tuple[str, ...], int]:
  """Extract ordered unique scar IDs and total result count from a response dict."""
  seen = set()
  ordered_ids: List[str] = []
  for field in ("scars", "alreadyLoaded"):
    items = payload.get(field)
    if not isinstance(items, list):
      continue
    for item in items:
      if isinstance(item, dict):
        scar_id = str(item.get("id") or "").strip()
      elif isinstance(item, str):
        scar_id = item.strip()
      else:
        scar_id = ""
      if scar_id and scar_id not in seen:
        seen.add(scar_id)
        ordered_ids.append(scar_id)

  raw_total = payload.get("totalResults")
  if isinstance(raw_total, int) and not isinstance(raw_total, bool):
    total_results = raw_total
  else:
    total_results = len(ordered_ids)

  return tuple(ordered_ids), total_results


def discover_transcript_files(root_path: str) -> List[str]:
  """Discover ``transcript.jsonl`` files from a file path or directory tree.

  Args:
    root_path: Path to a single transcript file or a root directory to scan
      recursively. Supports ``~`` home directory expansion.

  Returns:
    Sorted list of absolute ``transcript.jsonl`` file paths.

  Raises:
    FileNotFoundError: If ``root_path`` does not exist on disk.
  """
  expanded = os.path.abspath(os.path.expanduser(root_path))
  if not os.path.exists(expanded):
    raise FileNotFoundError(f"Transcript path does not exist: {expanded}")
  if os.path.isfile(expanded):
    return [expanded]

  discovered: List[str] = []
  for dirpath, dirnames, filenames in os.walk(expanded):
    dirnames.sort()
    if "transcript.jsonl" in filenames:
      discovered.append(os.path.abspath(os.path.join(dirpath, "transcript.jsonl")))
  discovered.sort()
  return discovered


def _safe_step_index(value: Any) -> int:
  """Coerce a transcript ``step_index`` field to ``int``, defaulting to ``-1``."""
  if isinstance(value, bool) or value is None:
    return -1
  try:
    return int(value)
  except (ValueError, TypeError):
    return -1


def _normalize_scar_id_key(scar_id: str) -> str:
  """Normalize zero-padded numeric scar suffixes while preserving namespaces."""
  cleaned = scar_id.strip().upper()
  match = _SCAR_ID_PARTS_RE.match(cleaned)
  if not match:
    return cleaned
  return f"{match.group(1)}{int(match.group(2))}"


def _is_content_truncated(record: Dict[str, Any]) -> bool:
  """Return True when a transcript record marks its ``content`` field truncated."""
  truncated = record.get("truncated_fields")
  return isinstance(truncated, list) and "content" in truncated


def _load_full_transcript_generic_contents(transcript_path: str) -> Dict[int, str]:
  """Load ``step_index -> content`` for ``GENERIC`` records from sibling ``transcript_full.jsonl``."""
  full_path = os.path.join(os.path.dirname(transcript_path), "transcript_full.jsonl")
  if os.path.abspath(full_path) == os.path.abspath(transcript_path):
    return {}
  if not os.path.isfile(full_path):
    return {}

  contents: Dict[int, str] = {}
  try:
    with open(full_path, "r", encoding="utf-8", errors="replace") as handle:
      for raw_line in handle:
        stripped = raw_line.strip()
        if not stripped:
          continue
        try:
          record = json.loads(stripped)
        except (ValueError, TypeError):
          continue
        if not isinstance(record, dict) or record.get("type") != "GENERIC":
          continue
        step_idx = _safe_step_index(record.get("step_index"))
        if step_idx >= 0:
          contents[step_idx] = str(record.get("content") or "")
  except OSError:
    return {}

  return contents


def extract_scar_query_calls(transcript_path: str) -> Tuple[List[ScarQueryCall], int]:
  """Extract all ``workflow_query_scars`` calls from one ``transcript.jsonl`` file.

  Pairs ``PLANNER_RESPONSE`` ``tool_calls`` entries with subsequent ``GENERIC``
  response records in order, resolving inline JSON, spilled ``output.txt``
  files, and sibling ``transcript_full.jsonl`` entries for truncated responses
  while skipping malformed JSON lines safely.

  Args:
    transcript_path: Path to a ``transcript.jsonl`` file on disk.

  Returns:
    Tuple of ``(calls, malformed_line_count)`` where ``calls`` is a list of
    ``ScarQueryCall`` records in chronological order.
  """
  abs_path = os.path.abspath(os.path.expanduser(transcript_path))
  calls: List[ScarQueryCall] = []
  malformed_lines = 0
  pending_slots: Deque[Optional[Tuple[int, Dict[str, Any]]]] = deque()
  full_generic_contents: Optional[Dict[int, str]] = None

  def _flush_unmatched() -> None:
    while pending_slots:
      slot = pending_slots.popleft()
      if slot is not None:
        step_idx, arguments = slot
        calls.append(
            ScarQueryCall(
                transcript_path=abs_path,
                step_index=step_idx,
                arguments=arguments,
                returned_scar_ids=(),
                total_results=0,
                response_missing=True,
            )
        )

  with open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
    for raw_line in handle:
      stripped = raw_line.strip()
      if not stripped:
        continue
      try:
        record = json.loads(stripped)
      except (ValueError, TypeError):
        malformed_lines += 1
        continue
      if not isinstance(record, dict):
        malformed_lines += 1
        continue

      record_type = record.get("type")
      if record_type == "PLANNER_RESPONSE":
        _flush_unmatched()
        tool_calls = record.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
          step_idx = _safe_step_index(record.get("step_index"))
          for tool_call in tool_calls:
            if isinstance(tool_call, dict):
              extracted_args = _extract_scar_call_arguments(tool_call)
            else:
              extracted_args = None
            if extracted_args is not None:
              pending_slots.append((step_idx, extracted_args))
            else:
              pending_slots.append(None)
      elif record_type == "GENERIC" and pending_slots:
        slot = pending_slots.popleft()
        if slot is None:
          continue
        step_idx, arguments = slot
        payload = (
            None
            if _is_content_truncated(record)
            else _parse_response_payload(str(record.get("content") or ""))
        )
        if payload is None:
          if full_generic_contents is None:
            full_generic_contents = _load_full_transcript_generic_contents(abs_path)
          generic_step_idx = _safe_step_index(record.get("step_index"))
          full_content = full_generic_contents.get(generic_step_idx)
          if full_content is not None:
            payload = _parse_response_payload(full_content)
        if payload is None:
          calls.append(
              ScarQueryCall(
                  transcript_path=abs_path,
                  step_index=step_idx,
                  arguments=arguments,
                  returned_scar_ids=(),
                  total_results=0,
                  response_missing=True,
              )
          )
        else:
          scar_ids, total_results = _extract_scar_ids_from_payload(payload)
          calls.append(
              ScarQueryCall(
                  transcript_path=abs_path,
                  step_index=step_idx,
                  arguments=arguments,
                  returned_scar_ids=scar_ids,
                  total_results=total_results,
                  response_missing=False,
              )
          )

  _flush_unmatched()
  return calls, malformed_lines


@dataclass(frozen=True)
class CitationComparison:
  """Comparison between returned scar IDs and scar IDs cited in Markdown artifacts.

  Attributes:
    source_paths: Ordered tuple of compared Markdown file paths.
    cited_scar_ids: Sorted tuple of unique scar IDs cited across source files.
    returned_and_cited: Sorted tuple of scar IDs both returned and cited.
    returned_not_cited: Sorted tuple of scar IDs returned but not cited.
    cited_not_returned: Sorted tuple of scar IDs cited but never returned.
  """

  source_paths: Tuple[str, ...]
  cited_scar_ids: Tuple[str, ...]
  returned_and_cited: Tuple[str, ...]
  returned_not_cited: Tuple[str, ...]
  cited_not_returned: Tuple[str, ...]

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this citation comparison into a JSON-compatible dictionary.

    Returns:
      Dictionary containing source paths and sorted scar ID comparison lists.
    """
    return {
        "source_paths": list(self.source_paths),
        "cited_scar_ids": list(self.cited_scar_ids),
        "returned_and_cited": list(self.returned_and_cited),
        "returned_not_cited": list(self.returned_not_cited),
        "cited_not_returned": list(self.cited_not_returned),
    }


@dataclass(frozen=True)
class FlightRecorderSummary:
  """Aggregated flight-recorder governance metrics across scanned transcripts (GH-402).

  Attributes:
    pre_tool_denials: Total ``PreToolUse`` hook denials observed.
    denial_details: Tuple of denial detail dictionaries
      (``transcript_path``, ``step_index``, ``tool_name``, ``reason``).
    repeated_tool_retries: Count of repeated failing or identical tool retry
      clusters.
    retry_clusters: Tuple of retry cluster dictionaries
      (``transcript_path``, ``tool_name``, ``count``, ``start_step``).
    compaction_events: Count of conversation compaction boundary records.
    compaction_steps: Tuple of compaction boundary dictionaries
      (``transcript_path``, ``step_index``, ``record_type``).
  """

  pre_tool_denials: int
  denial_details: Tuple[Dict[str, Any], ...]
  repeated_tool_retries: int
  retry_clusters: Tuple[Dict[str, Any], ...]
  compaction_events: int
  compaction_steps: Tuple[Dict[str, Any], ...]

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this flight-recorder summary into a JSON-compatible dictionary.

    Returns:
      Dictionary containing denial counts, retry clusters, and compaction steps.
    """
    return {
        "pre_tool_denials": self.pre_tool_denials,
        "denial_details": [dict(item) for item in self.denial_details],
        "repeated_tool_retries": self.repeated_tool_retries,
        "retry_clusters": [dict(item) for item in self.retry_clusters],
        "compaction_events": self.compaction_events,
        "compaction_steps": [dict(item) for item in self.compaction_steps],
    }


_PASSIVE_READ_TOOLS = frozenset({
    "read_file",
    "grep_search",
    "find_by_name",
    "list_dir",
})

_EXECUTED_COMMAND_PREFIXES = (
    "command exited with code ",
    "command output:",
    "the command timed out",
)

_HOOK_DENIAL_PREFIXES = (
    "tool call denied by pre-tool hook:",
    "error: tool call denied by pre-tool hook:",
)


def _strip_transcript_response_headers(content: str) -> str:
  """Strips leading Antigravity timestamp metadata lines from tool responses."""
  lines = content.splitlines()
  idx = 0
  while idx < len(lines):
    line = lines[idx].strip()
    if not line or line.startswith(("Created At:", "Completed At:")):
      idx += 1
      continue
    break
  return "\n".join(lines[idx:]).strip()


def _is_denial_response(content: str, tool_name: str = "") -> bool:
  """Returns True when a tool response content indicates a PreToolUse denial."""
  body = _strip_transcript_response_headers(content)
  if not body:
    return False
  lower_body = body.lower()
  if lower_body.startswith(_EXECUTED_COMMAND_PREFIXES):
    return False
  if lower_body.startswith(_HOOK_DENIAL_PREFIXES):
    return True
  if tool_name in _PASSIVE_READ_TOOLS:
    return False
  if body.startswith("BLOCKED:"):
    return True
  parsed = _decode_maybe_json(body)
  if isinstance(parsed, dict) and str(parsed.get("decision") or "").lower() == "deny":
    return True
  return False


def _is_compaction_record(record: Dict[str, Any]) -> bool:
  """Returns True when a transcript JSONL record marks a context compaction boundary."""
  rec_type = str(record.get("type") or "").strip().upper()
  if any(tok in rec_type for tok in ("COMPACT", "CHECKPOINT")):
    return True
  if rec_type == "SYSTEM_MESSAGE":
    text = str(record.get("content") or "").lower()
    if "context compact" in text or "conversation compacted" in text:
      return True
  return False


def extract_flight_recorder_events(
    transcript_path: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
  """Extracts PreToolUse denials, repeated tool retries, and compactions from one transcript.

  Args:
    transcript_path: Path to a ``transcript.jsonl`` file on disk.

  Returns:
    Tuple ``(denials, retry_clusters, compactions)`` extracted chronologically.
  """
  abs_path = os.path.abspath(os.path.expanduser(transcript_path))
  denials: List[Dict[str, Any]] = []
  retry_clusters: List[Dict[str, Any]] = []
  compactions: List[Dict[str, Any]] = []

  pending_tools: Deque[Tuple[int, str, str]] = deque()
  streak_tool = ""
  streak_sig = ""
  streak_start = 0
  streak_count = 0
  streak_had_error = False

  def _flush_streak() -> None:
    nonlocal streak_tool, streak_sig, streak_start, streak_count, streak_had_error
    if streak_tool and (
        (streak_count >= 2 and streak_had_error) or streak_count >= 3
    ):
      retry_clusters.append({
          "transcript_path": abs_path,
          "tool_name": streak_tool,
          "count": streak_count,
          "start_step": streak_start,
      })
    streak_tool = ""
    streak_sig = ""
    streak_start = 0
    streak_count = 0
    streak_had_error = False

  with open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
    for raw_line in handle:
      stripped = raw_line.strip()
      if not stripped:
        continue
      try:
        record = json.loads(stripped)
      except (ValueError, TypeError):
        continue
      if not isinstance(record, dict):
        continue

      step_idx = _safe_step_index(record.get("step_index"))
      rec_type = str(record.get("type") or "").strip()

      if _is_compaction_record(record):
        _flush_streak()
        compactions.append({
            "transcript_path": abs_path,
            "step_index": step_idx,
            "record_type": rec_type,
        })
        continue

      if rec_type == "PLANNER_RESPONSE":
        pending_tools.clear()
        tool_calls = record.get("tool_calls")
        if isinstance(tool_calls, list):
          for tc in tool_calls:
            if not isinstance(tc, dict):
              continue
            t_name = str(tc.get("name") or "").strip()
            t_sig = json.dumps(tc.get("args"), sort_keys=True, default=str)
            pending_tools.append((step_idx, t_name, t_sig))
            if t_name and t_name == streak_tool and t_sig == streak_sig:
              streak_count += 1
            else:
              _flush_streak()
              streak_tool = t_name
              streak_sig = t_sig
              streak_start = step_idx
              streak_count = 1 if t_name else 0
              streak_had_error = False
      elif rec_type in ("GENERIC", "TOOL_RESULT"):
        raw_content = record.get("content")
        text = raw_content if isinstance(raw_content, str) else str(raw_content or "")
        t_step, t_name, _ = (
            pending_tools.popleft() if pending_tools else (step_idx, "", "")
        )
        if _is_denial_response(text, tool_name=t_name):
          streak_had_error = True
          denials.append({
              "transcript_path": abs_path,
              "step_index": step_idx if step_idx >= 0 else t_step,
              "tool_name": t_name,
              "reason": text.strip()[:240],
          })
        elif (
            "Command exited with code 1" in text
            or "Command exited with code 2" in text
            or text.strip().startswith("Error:")
        ):
          streak_had_error = True

  _flush_streak()
  return denials, retry_clusters, compactions


@dataclass(frozen=True)
class ReviewChatTemplateCheck:
  """Immutable audit record for one Target 42 or Target 45 chat presentation (GH-410).

  Attributes:
    transcript_path: Absolute path to the source ``transcript.jsonl`` file.
    target: Canonical review gate target ID (``"T42"`` or ``"T45"``).
    entry_step_index: Step index where the gate transition entered ``target``.
    presentation_step_index: Step index of the audited ``PLANNER_RESPONSE``,
      or ``-1`` when no assistant chat content was emitted before human reply.
    nbo_display_format: Active ``review.nboDisplayFormat`` checked
      (``"list"`` or ``"table"``).
    valid: True when the chat presentation satisfied the required template.
    errors: Tuple of violation descriptions.
    missing_sections: Tuple of missing required section names.
    missing_fields: Tuple of missing required field labels.
  """

  transcript_path: str
  target: str
  entry_step_index: int
  presentation_step_index: int
  nbo_display_format: str
  valid: bool
  errors: Tuple[str, ...]
  missing_sections: Tuple[str, ...]
  missing_fields: Tuple[str, ...]

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this review chat template check into a JSON-compatible dictionary.

    Returns:
      Dictionary containing transcript path, target, step indices, format,
      validity flag, errors, missing sections, and missing fields.
    """
    return {
        "transcript_path": self.transcript_path,
        "target": self.target,
        "entry_step_index": self.entry_step_index,
        "presentation_step_index": self.presentation_step_index,
        "nbo_display_format": self.nbo_display_format,
        "valid": self.valid,
        "errors": list(self.errors),
        "missing_sections": list(self.missing_sections),
        "missing_fields": list(self.missing_fields),
    }


@dataclass(frozen=True)
class ReviewChatTemplateAuditSummary:
  """Aggregated Target 42 and Target 45 chat template audit metrics (GH-410).

  Attributes:
    total_checked: Total Target 42 and Target 45 presentations evaluated.
    conforming: Count of presentations satisfying all template rules.
    violations: Count of non-conforming presentations.
    checks: Ordered tuple of ``ReviewChatTemplateCheck`` records.
  """

  total_checked: int
  conforming: int
  violations: int
  checks: Tuple[ReviewChatTemplateCheck, ...]

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this summary into a JSON-compatible dictionary.

    Returns:
      Dictionary containing counts and per-presentation check records.
    """
    return {
        "total_checked": self.total_checked,
        "conforming": self.conforming,
        "violations": self.violations,
        "checks": [item.to_dict() for item in self.checks],
    }


def _load_full_transcript_planner_contents(transcript_path: str) -> Dict[int, str]:
  """Loads ``step_index -> content`` for ``PLANNER_RESPONSE`` records from ``transcript_full.jsonl``."""
  full_path = os.path.join(os.path.dirname(transcript_path), "transcript_full.jsonl")
  if os.path.abspath(full_path) == os.path.abspath(transcript_path):
    return {}
  if not os.path.isfile(full_path):
    return {}
  contents: Dict[int, str] = {}
  try:
    with open(full_path, "r", encoding="utf-8", errors="replace") as handle:
      for raw_line in handle:
        stripped = raw_line.strip()
        if not stripped:
          continue
        try:
          record = json.loads(stripped)
        except (ValueError, TypeError):
          continue
        if not isinstance(record, dict) or record.get("type") != "PLANNER_RESPONSE":
          continue
        step_idx = _safe_step_index(record.get("step_index"))
        if step_idx >= 0:
          contents[step_idx] = str(record.get("content") or "")
  except OSError:
    return {}
  return contents


def _resolve_planner_step_content(
    step: Dict[str, Any],
    transcript_path: str,
    full_cache: Dict[str, Optional[Dict[int, str]]],
) -> str:
  """Returns full ``PLANNER_RESPONSE`` content, resolving truncated compact entries."""
  raw = step.get("content")
  text = raw if isinstance(raw, str) else str(raw or "")
  if _is_content_truncated(step):
    if "contents" not in full_cache or full_cache["contents"] is None:
      full_cache["contents"] = _load_full_transcript_planner_contents(transcript_path)
    step_idx = _safe_step_index(step.get("step_index"))
    full_map = full_cache["contents"] or {}
    if step_idx in full_map:
      return full_map[step_idx]
  return text


_NON_ZERO_EXIT_RE = re.compile(
    r"(?im)^(?:command exited with code\s+[1-9]\d*\b|the command timed out\b)"
)


def _is_failed_gate_tool_result(content: str, tool_name: str = "") -> bool:
  """Returns True when a gate-entry tool result indicates denial or execution failure."""
  if _is_denial_response(content, tool_name=tool_name):
    return True
  body = _strip_transcript_response_headers(content)
  if not body:
    return False
  if _NON_ZERO_EXIT_RE.search(body):
    return True
  if body.startswith(("BLOCKED:", "Error:", "[SCAR-ID:")):
    return True
  parsed = _decode_maybe_json(body)
  if isinstance(parsed, dict):
    if parsed.get("ok") is False or parsed.get("isError") is True:
      return True
    if str(parsed.get("decision") or "").lower() == "deny":
      return True
    if str(parsed.get("status") or "").upper() == "ERROR":
      return True
    msg = str(parsed.get("message") or "").strip()
    if msg.startswith("BLOCKED:"):
      return True
  return False


def extract_review_chat_template_checks(
    transcript_path: str,
    *,
    nbo_display_format: str = "list",
    state_dir: Optional[str] = None,
) -> List[ReviewChatTemplateCheck]:
  """Extracts and validates Target 42 and Target 45 chat presentations from one transcript.

  Scans ``transcript_path`` chronologically for succeeded, non-denied
  transitions into ``T42`` (``triaged-blockers``) or ``T45``
  (``approved-review`` and ``relock-nbo-remediation``), correlating gate-entry
  tool calls with paired ``GENERIC`` or ``TOOL_RESULT`` outcomes so denied or
  failed entry attempts are discarded before validating the pause-gate
  ``PLANNER_RESPONSE`` chat presentation emitted before the next human
  ``USER_INPUT`` turn (GH-410, GH-637).

  Args:
    transcript_path: Path to a ``transcript.jsonl`` file on disk.
    nbo_display_format: Active ``review.nboDisplayFormat`` (``"list"`` or
      ``"table"``).
    state_dir: Optional ``.workflow/state`` directory for resolving
      ``FROM``-omitted shell advance calls and canonical ``40_critic_review.json``
      NBO presence.

  Returns:
    Ordered list of ``ReviewChatTemplateCheck`` results for every Target 42 and
    Target 45 presentation in the transcript.
  """
  from lib.guards.turn_boundary import (
      _extract_effective_advance_calls,
      is_human_user_input_step,
      load_transcript_steps,
  )

  abs_path = os.path.abspath(os.path.expanduser(transcript_path))
  fmt = normalize_nbo_display_format(nbo_display_format)
  steps = load_transcript_steps(abs_path)
  if not steps:
    return []

  eff_state_dir = state_dir or ""
  full_cache: Dict[str, Optional[Dict[int, str]]] = {"contents": None}
  full_generic_cache: Dict[str, Optional[Dict[int, str]]] = {"contents": None}

  # Collect (target, entry_step_idx, [(step_idx, is_finalized_chat, content)]) windows
  windows: List[Tuple[str, int, List[Tuple[int, bool, str]]]] = []
  active_window: Optional[Tuple[str, int, List[Tuple[int, bool, str]]]] = None
  pending_slots: Deque[Optional[Tuple[str, int, str, str]]] = deque()

  def _close_window() -> None:
    nonlocal active_window
    if active_window is not None:
      windows.append(active_window)
      active_window = None

  def _open_window(target: str, entry_idx: int, inline_content: str) -> None:
    nonlocal active_window
    _close_window()
    candidates: List[Tuple[int, bool, str]] = []
    if inline_content.strip():
      candidates.append((entry_idx, False, inline_content))
    active_window = (target, entry_idx, candidates)

  def _flush_pending_slots() -> None:
    while pending_slots:
      slot = pending_slots.popleft()
      if slot is not None:
        target, entry_idx, _, inline_content = slot
        _open_window(target, entry_idx, inline_content)

  for pos, step in enumerate(steps):
    if not isinstance(step, dict):
      continue
    if is_human_user_input_step(step):
      _flush_pending_slots()
      _close_window()
      continue

    rec_type = str(step.get("type") or "").strip()
    if rec_type in ("GENERIC", "TOOL_RESULT"):
      if not pending_slots:
        continue
      slot = pending_slots.popleft()
      if slot is None:
        continue
      target, entry_idx, t_name, inline_content = slot
      raw_resp = step.get("content")
      resp_text = raw_resp if isinstance(raw_resp, str) else str(raw_resp or "")
      if _is_content_truncated(step):
        if full_generic_cache["contents"] is None:
          full_generic_cache["contents"] = _load_full_transcript_generic_contents(
              abs_path
          )
        g_idx = _safe_step_index(step.get("step_index"))
        if g_idx in (full_generic_cache["contents"] or {}):
          resp_text = (full_generic_cache["contents"] or {})[g_idx]
      if not _is_failed_gate_tool_result(resp_text, tool_name=t_name):
        _open_window(target, entry_idx, inline_content)
      continue

    if rec_type != "PLANNER_RESPONSE":
      continue

    _flush_pending_slots()
    step_idx = _safe_step_index(step.get("step_index"))
    eff_idx = step_idx if step_idx >= 0 else pos
    tool_calls = step.get("tool_calls") or []
    content = _resolve_planner_step_content(step, abs_path, full_cache)
    is_finalized = not bool(tool_calls)

    step_has_review_entry = False
    if isinstance(tool_calls, list) and tool_calls:
      for tc in tool_calls:
        entered_review_gate = ""
        t_name = ""
        if isinstance(tc, dict):
          t_name = str(tc.get("name") or "").strip()
          adv_calls = _extract_effective_advance_calls(
              [tc], default_state_dir=eff_state_dir
          )
          for adv in adv_calls:
            nxt = str(adv.get("nextTarget") or "").strip()
            if nxt in ("T42", "T45"):
              entered_review_gate = nxt
        if entered_review_gate:
          step_has_review_entry = True
          pending_slots.append((entered_review_gate, eff_idx, t_name, content))
        else:
          pending_slots.append(None)

    if not step_has_review_entry and active_window is not None and content.strip():
      active_window[2].append((eff_idx, is_finalized, content))

  _flush_pending_slots()
  _close_window()

  # Optional canonical review JSON NBO presence for matching final presentation
  final_review_verdict = ""
  final_review_has_nbos: Optional[bool] = None
  if eff_state_dir and os.path.isdir(eff_state_dir):
    review_json = _read_state_json_dict(
        os.path.join(eff_state_dir, "40_critic_review.json")
    )
    if review_json is not None:
      final_review_verdict = str(review_json.get("verdict") or "").strip().upper()
      raw_nbos = review_json.get("non_blocking_observations")
      if isinstance(raw_nbos, list):
        final_review_has_nbos = len(raw_nbos) > 0

  last_idx_by_target: Dict[str, int] = {}
  for w_idx, (target, _, _) in enumerate(windows):
    last_idx_by_target[target] = w_idx

  checks: List[ReviewChatTemplateCheck] = []
  for w_idx, (target, entry_idx, candidates) in enumerate(windows):
    has_nbos: Optional[bool] = None
    if (
        final_review_has_nbos is not None
        and w_idx == last_idx_by_target.get(target)
        and (
            (target == "T42" and final_review_verdict == "REJECTED")
            or (target == "T45" and final_review_verdict == "APPROVED")
        )
    ):
      has_nbos = final_review_has_nbos

    finalized_cands = [c for c in candidates if c[1]]
    ordered_cands = finalized_cands if finalized_cands else candidates

    chosen_step_idx = -1
    chosen_result = validate_review_chat_response(
        target, "", nbo_display_format=fmt, has_nbos=has_nbos
    )
    for cand_step_idx, _, cand_text in ordered_cands:
      res = validate_review_chat_response(
          target, cand_text, nbo_display_format=fmt, has_nbos=has_nbos
      )
      chosen_step_idx = cand_step_idx
      chosen_result = res
      if res.valid:
        break

    checks.append(
        ReviewChatTemplateCheck(
            transcript_path=abs_path,
            target=target,
            entry_step_index=entry_idx,
            presentation_step_index=chosen_step_idx,
            nbo_display_format=fmt,
            valid=chosen_result.valid,
            errors=chosen_result.errors,
            missing_sections=chosen_result.missing_sections,
            missing_fields=chosen_result.missing_fields,
        )
    )

  return checks


@dataclass(frozen=True)
class TranscriptAuditReport:
  """Aggregated ``workflow_query_scars`` audit report across scanned transcripts.

  Attributes:
    root_path: Expanded root path scanned for transcripts.
    transcripts_scanned: Number of ``transcript.jsonl`` files inspected.
    total_calls: Total extracted ``workflow_query_scars`` tool calls.
    hit_calls: Count of calls that returned at least one scar.
    zero_hit_calls: Count of calls with parsed responses returning zero scars.
    missing_response_calls: Count of calls whose paired response was unreadable.
    malformed_lines: Total malformed JSONL lines skipped across transcripts.
    hit_rate: Fraction of ``total_calls`` that returned at least one scar.
    zero_hit_rate: Fraction of ``total_calls`` that returned zero scars.
    zero_hit_queries: Tuple of ``ScarQueryCall`` objects that returned zero hits.
    query_word_count_distribution: Sorted dict mapping query word count to calls.
    top_returned_scars: Top ``(scar_id, count)`` pairs sorted by frequency.
    citation_comparison: Optional ``CitationComparison`` against plan/review docs.
    flight_recorder: Optional ``FlightRecorderSummary`` when requested via
      ``include_flight_recorder=True`` (GH-402).
    review_chat_templates: Optional ``ReviewChatTemplateAuditSummary`` when
      requested via ``include_review_templates=True`` (GH-410).
  """

  root_path: str
  transcripts_scanned: int
  total_calls: int
  hit_calls: int
  zero_hit_calls: int
  missing_response_calls: int
  malformed_lines: int
  hit_rate: float
  zero_hit_rate: float
  zero_hit_queries: Tuple[ScarQueryCall, ...]
  query_word_count_distribution: Dict[int, int]
  top_returned_scars: Tuple[Tuple[str, int], ...]
  citation_comparison: Optional[CitationComparison] = None
  flight_recorder: Optional[FlightRecorderSummary] = None
  review_chat_templates: Optional[ReviewChatTemplateAuditSummary] = None
  query_calls: Tuple[ScarQueryCall, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this audit report into a JSON-compatible dictionary.

    Returns:
      Dictionary containing all summary counts, rates, distributions, zero-hit
      queries, top returned scars, optional citation comparison, optional
      flight-recorder summary, and optional review chat template summary.
    """
    payload: Dict[str, Any] = {
        "root_path": self.root_path,
        "transcripts_scanned": self.transcripts_scanned,
        "total_calls": self.total_calls,
        "hit_calls": self.hit_calls,
        "zero_hit_calls": self.zero_hit_calls,
        "missing_response_calls": self.missing_response_calls,
        "malformed_lines": self.malformed_lines,
        "hit_rate": round(self.hit_rate, 4),
        "zero_hit_rate": round(self.zero_hit_rate, 4),
        "zero_hit_queries": [call.to_dict() for call in self.zero_hit_queries],
        "query_word_count_distribution": {
            str(k): v for k, v in self.query_word_count_distribution.items()
        },
        "top_returned_scars": [
            {"id": scar_id, "count": count}
            for scar_id, count in self.top_returned_scars
        ],
        "citation_comparison": (
            self.citation_comparison.to_dict()
            if self.citation_comparison is not None
            else None
        ),
    }
    if self.flight_recorder is not None:
      payload["flight_recorder"] = self.flight_recorder.to_dict()
    if self.review_chat_templates is not None:
      payload["review_chat_templates"] = self.review_chat_templates.to_dict()
    return payload


def _count_query_words(arguments: Dict[str, Any]) -> int:
  """Count whitespace-separated words in the ``query`` argument."""
  raw_query = arguments.get("query")
  if not isinstance(raw_query, str):
    return 0
  return len(raw_query.split())


def extract_cited_scar_ids(markdown_path: str) -> Tuple[str, ...]:
  """Extract unique scar IDs cited outside fenced code blocks in a Markdown file.

  Args:
    markdown_path: Path to a Markdown file such as ``20_plan.md`` or
      ``40_critic_review.md``.

  Returns:
    Sorted tuple of unique scar ID strings found in the file.

  Raises:
    FileNotFoundError: If ``markdown_path`` does not exist on disk.
  """
  expanded = os.path.abspath(os.path.expanduser(markdown_path))
  if not os.path.isfile(expanded):
    raise FileNotFoundError(f"Markdown file does not exist: {expanded}")

  cited = set()
  fence_char: Optional[str] = None
  fence_len = 0

  with open(expanded, "r", encoding="utf-8", errors="replace") as handle:
    for line in handle:
      fence_match = _FENCE_RE.match(line)
      if fence_match:
        marker = fence_match.group(1)
        if fence_char is None:
          fence_char = marker[0]
          fence_len = len(marker)
          continue
        if marker[0] == fence_char and len(marker) >= fence_len:
          fence_char = None
          fence_len = 0
          continue
      if fence_char is not None:
        continue
      for match in _SCAR_ID_RE.findall(line):
        cited.add(match)

  return tuple(sorted(cited))


def compare_scar_citations(
    returned_scar_ids: Iterable[str],
    source_paths: Sequence[str],
) -> CitationComparison:
  """Compare returned scar IDs against scar IDs cited in one or more Markdown files.

  Args:
    returned_scar_ids: Iterable of scar IDs returned by ``workflow_query_scars``.
    source_paths: Sequence of Markdown file paths to scan for scar citations.

  Returns:
    ``CitationComparison`` summarizing overlap and discrepancies.

  Raises:
    FileNotFoundError: If any path in ``source_paths`` does not exist.
  """
  returned_set = {str(s).strip() for s in returned_scar_ids if str(s).strip()}
  normalized_paths: List[str] = []
  cited_set = set()
  for path in source_paths:
    expanded = os.path.abspath(os.path.expanduser(path))
    normalized_paths.append(expanded)
    cited_set.update(extract_cited_scar_ids(expanded))

  returned_keys = {_normalize_scar_id_key(s) for s in returned_set}
  cited_keys = {_normalize_scar_id_key(s) for s in cited_set}

  return CitationComparison(
      source_paths=tuple(normalized_paths),
      cited_scar_ids=tuple(sorted(cited_set)),
      returned_and_cited=tuple(
          sorted(s for s in returned_set if _normalize_scar_id_key(s) in cited_keys)
      ),
      returned_not_cited=tuple(
          sorted(s for s in returned_set if _normalize_scar_id_key(s) not in cited_keys)
      ),
      cited_not_returned=tuple(
          sorted(s for s in cited_set if _normalize_scar_id_key(s) not in returned_keys)
      ),
  )


def audit_transcripts(
    root_path: str,
    plan_path: Optional[str] = None,
    review_path: Optional[str] = None,
    top_n: int = 10,
    include_flight_recorder: bool = False,
    include_review_templates: bool = False,
    nbo_display_format: str = "list",
    state_dir: Optional[str] = None,
) -> TranscriptAuditReport:
  """Scan transcripts under ``root_path`` and aggregate ``workflow_query_scars`` metrics.

  Args:
    root_path: Path to a single ``transcript.jsonl`` file or directory tree.
    plan_path: Optional path to ``20_plan.md`` for citation comparison.
    review_path: Optional path to ``40_critic_review.md`` for citation comparison.
    top_n: Maximum number of top returned scar IDs to include.
    include_flight_recorder: When True, also summarize ``PreToolUse`` denials,
      repeated tool retries, and compaction boundaries (GH-402).
    include_review_templates: When True, also verify Target 42 and Target 45
      chat presentations against Section 5.2, Section 6.2/6.3, and
      ``nbo_display_format`` (GH-410).
    nbo_display_format: Active ``review.nboDisplayFormat`` (``"list"`` or
      ``"table"``) used when ``include_review_templates=True``.
    state_dir: Optional ``.workflow/state`` directory passed to review chat
      template extraction.

  Returns:
    ``TranscriptAuditReport`` containing aggregated counts, rates, distributions,
    zero-hit queries, top returned scar IDs, optional citation comparison,
    optional flight-recorder summary, and optional review chat template summary.

  Raises:
    FileNotFoundError: If ``root_path``, ``plan_path``, or ``review_path`` does
      not exist.
    ValueError: If ``top_n`` is less than 1.
  """
  if top_n < 1:
    raise ValueError(f"top_n must be at least 1, got {top_n}.")

  expanded_root = os.path.abspath(os.path.expanduser(root_path))
  transcript_files = discover_transcript_files(expanded_root)

  all_calls: List[ScarQueryCall] = []
  malformed_lines = 0
  all_denials: List[Dict[str, Any]] = []
  all_retries: List[Dict[str, Any]] = []
  all_compactions: List[Dict[str, Any]] = []
  all_template_checks: List[ReviewChatTemplateCheck] = []
  for transcript_file in transcript_files:
    calls, malformed = extract_scar_query_calls(transcript_file)
    all_calls.extend(calls)
    malformed_lines += malformed
    if include_flight_recorder:
      denials, retries, compactions = extract_flight_recorder_events(
          transcript_file
      )
      all_denials.extend(denials)
      all_retries.extend(retries)
      all_compactions.extend(compactions)
    if include_review_templates:
      scoped_state_dir = state_dir if len(transcript_files) == 1 else None
      all_template_checks.extend(
          extract_review_chat_template_checks(
              transcript_file,
              nbo_display_format=nbo_display_format,
              state_dir=scoped_state_dir,
          )
      )

  hit_calls = 0
  zero_hit_queries: List[ScarQueryCall] = []
  missing_response_calls = 0
  word_counts: Counter = Counter()
  scar_counts: Counter = Counter()

  for call in all_calls:
    word_counts[_count_query_words(call.arguments)] += 1
    if call.response_missing:
      missing_response_calls += 1
    elif call.total_results > 0 or call.returned_scar_ids:
      hit_calls += 1
      for scar_id in call.returned_scar_ids:
        scar_counts[scar_id] += 1
    else:
      zero_hit_queries.append(call)

  total_calls = len(all_calls)
  zero_hit_count = len(zero_hit_queries)
  hit_rate = (hit_calls / total_calls) if total_calls else 0.0
  zero_hit_rate = (zero_hit_count / total_calls) if total_calls else 0.0

  sorted_word_dist = {k: word_counts[k] for k in sorted(word_counts)}
  ranked_scars = sorted(scar_counts.items(), key=lambda pair: (-pair[1], pair[0]))
  top_returned = tuple(ranked_scars[:top_n])

  citation_sources = [p for p in (plan_path, review_path) if p]
  citation_comparison = (
      compare_scar_citations(scar_counts.keys(), citation_sources)
      if citation_sources
      else None
  )

  flight_recorder = (
      FlightRecorderSummary(
          pre_tool_denials=len(all_denials),
          denial_details=tuple(all_denials),
          repeated_tool_retries=len(all_retries),
          retry_clusters=tuple(all_retries),
          compaction_events=len(all_compactions),
          compaction_steps=tuple(all_compactions),
      )
      if include_flight_recorder
      else None
  )

  review_chat_templates = (
      ReviewChatTemplateAuditSummary(
          total_checked=len(all_template_checks),
          conforming=sum(1 for chk in all_template_checks if chk.valid),
          violations=sum(1 for chk in all_template_checks if not chk.valid),
          checks=tuple(all_template_checks),
      )
      if include_review_templates
      else None
  )

  return TranscriptAuditReport(
      root_path=expanded_root,
      transcripts_scanned=len(transcript_files),
      total_calls=total_calls,
      hit_calls=hit_calls,
      zero_hit_calls=zero_hit_count,
      missing_response_calls=missing_response_calls,
      malformed_lines=malformed_lines,
      hit_rate=hit_rate,
      zero_hit_rate=zero_hit_rate,
      zero_hit_queries=tuple(zero_hit_queries),
      query_word_count_distribution=sorted_word_dist,
      top_returned_scars=top_returned,
      citation_comparison=citation_comparison,
      flight_recorder=flight_recorder,
      review_chat_templates=review_chat_templates,
      query_calls=tuple(all_calls),
  )


def extract_passive_query_relevance_from_report(
    report: TranscriptAuditReport,
    extra_cited_scar_ids: Iterable[str] = (),
) -> Tuple[Any, ...]:
  """Extract passive ``(query_term, scar_id)`` relevance deltas from an audit report.

  Pairs non-empty FTS5 ``workflow_query_scars`` calls recorded in
  ``report.query_calls`` against cited scar IDs from
  ``report.citation_comparison`` and ``extra_cited_scar_ids`` while ignoring
  filter-only scans.

  Args:
    report: ``TranscriptAuditReport`` produced by ``audit_transcripts()`` or
      ``audit_active_session()``.
    extra_cited_scar_ids: Optional additional scar IDs cited in structured
      stage reports.

  Returns:
    Sorted tuple of ``QueryRelevanceDelta`` objects.
  """
  from lib.scars.relevance import extract_passive_query_relevance

  cited: List[str] = []
  if report.citation_comparison is not None:
    cited.extend(report.citation_comparison.cited_scar_ids)
  for sid in extra_cited_scar_ids:
    if isinstance(sid, str) and sid.strip():
      cited.append(sid.strip())
  return tuple(extract_passive_query_relevance(report.query_calls, cited))


def _resolve_single_transcript_file(raw_path: str) -> str:
  """Resolves a single session ``transcript.jsonl`` path without walking directories."""
  if not isinstance(raw_path, str) or not raw_path.strip():
    return ""
  expanded = os.path.abspath(os.path.expanduser(raw_path.strip()))
  if os.path.isfile(expanded):
    return expanded
  if os.path.isdir(expanded):
    candidate = os.path.join(
        expanded, ".system_generated", "logs", "transcript.jsonl"
    )
    if os.path.isfile(candidate):
      return os.path.abspath(candidate)
  return ""


def _read_state_json_dict(path: str) -> Optional[Dict[str, Any]]:
  """Reads a JSON object file safely, returning ``None`` when absent or invalid."""
  if not path or not os.path.isfile(path):
    return None
  try:
    with open(path, "r", encoding="utf-8") as handle:
      data = json.load(handle)
    return data if isinstance(data, dict) else None
  except (OSError, UnicodeDecodeError, ValueError, TypeError):
    return None


def resolve_active_session_transcript(
    state_dir: str,
    explicit_path: str = "",
    env: Optional[Dict[str, str]] = None,
) -> str:
  """Resolve the single active session ``transcript.jsonl`` without scanning ``DEFAULT_BRAIN_DIR``.

  Resolution precedence:
  1. Explicit ``explicit_path`` (file or session directory containing
     ``.system_generated/logs/transcript.jsonl``). When explicitly provided
     but missing on disk, returns ``""`` without falling back to another session.
  2. ``<state_dir>/gate_entry.json`` ``transcriptPath``.
  3. ``<state_dir>/compaction_cursor.json`` ``conversations[*].transcriptPath``
     selecting the highest ``lastCompactionStep`` entry pointing to an existing file.
  4. ``MAKEFLOW_TRANSCRIPT_PATH`` from ``env`` (or ``os.environ``).

  Args:
    state_dir: Path to the active ``.workflow/state`` directory.
    explicit_path: Optional explicit transcript file or session directory path.
    env: Optional environment mapping override for hermetic testing.

  Returns:
    Absolute path to the single active ``transcript.jsonl`` file, or ``""`` when
    no active session transcript is available.
  """
  if isinstance(explicit_path, str) and explicit_path.strip():
    return _resolve_single_transcript_file(explicit_path)

  if state_dir and os.path.isdir(state_dir):
    gate_entry = _read_state_json_dict(os.path.join(state_dir, "gate_entry.json"))
    if gate_entry:
      resolved_gate = _resolve_single_transcript_file(
          str(gate_entry.get("transcriptPath") or "")
      )
      if resolved_gate:
        return resolved_gate

    cursor_data = _read_state_json_dict(
        os.path.join(state_dir, "compaction_cursor.json")
    )
    conversations = (
        cursor_data.get("conversations")
        if isinstance(cursor_data, dict)
        else None
    )
    if isinstance(conversations, dict):
      candidates: List[Tuple[int, float, str]] = []
      for entry in conversations.values():
        if not isinstance(entry, dict):
          continue
        resolved_cursor = _resolve_single_transcript_file(
            str(entry.get("transcriptPath") or "")
        )
        if not resolved_cursor:
          continue
        raw_step = entry.get("lastCompactionStep")
        step_num = (
            raw_step
            if isinstance(raw_step, int) and not isinstance(raw_step, bool)
            else -1
        )
        try:
          mtime = os.path.getmtime(resolved_cursor)
        except OSError:
          mtime = 0.0
        candidates.append((step_num, mtime, resolved_cursor))
      if candidates:
        candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return candidates[0][2]

  eff_env = env if env is not None else os.environ
  env_path = eff_env.get("MAKEFLOW_TRANSCRIPT_PATH", "")
  if env_path:
    return _resolve_single_transcript_file(str(env_path))

  return ""


def audit_active_session(
    state_dir: str,
    transcript_path: str = "",
    *,
    top_n: int = 10,
    env: Optional[Dict[str, str]] = None,
) -> Optional[TranscriptAuditReport]:
  """Run a scoped transcript audit on the single active session before cleanup (GH-419).

  Passes ``<state_dir>/20_plan.md`` and ``<state_dir>/40_critic_review.md``
  when present on disk, with ``include_flight_recorder=True``.

  Args:
    state_dir: Path to the active ``.workflow/state`` directory.
    transcript_path: Optional explicit session transcript path override.
    top_n: Maximum number of top returned scar IDs to include.
    env: Optional environment mapping override for hermetic testing.

  Returns:
    ``TranscriptAuditReport`` for the active session, or ``None`` when no active
    session transcript file can be resolved.
  """
  resolved = resolve_active_session_transcript(
      state_dir, explicit_path=transcript_path, env=env
  )
  if not resolved:
    return None

  plan_candidate = os.path.join(state_dir, "20_plan.md") if state_dir else ""
  plan_path = (
      plan_candidate if (plan_candidate and os.path.isfile(plan_candidate)) else None
  )
  review_candidate = (
      os.path.join(state_dir, "40_critic_review.md") if state_dir else ""
  )
  review_path = (
      review_candidate
      if (review_candidate and os.path.isfile(review_candidate))
      else None
  )

  nbo_fmt = "list"
  if state_dir:
    try:
      from lib.config import resolve_workflow_config

      abs_state = os.path.abspath(state_dir)
      parent = os.path.dirname(abs_state)
      ws_dir = (
          os.path.dirname(parent)
          if (
              os.path.basename(abs_state) == "state"
              and os.path.basename(parent) == ".workflow"
          )
          else None
      )
      cfg = resolve_workflow_config(workspace_dir=ws_dir)
      review_cfg = cfg.get("review") if isinstance(cfg, dict) else None
      if isinstance(review_cfg, dict):
        nbo_fmt = normalize_nbo_display_format(review_cfg.get("nboDisplayFormat"))
    except (ImportError, OSError, ValueError):
      nbo_fmt = "list"

  return audit_transcripts(
      root_path=resolved,
      plan_path=plan_path,
      review_path=review_path,
      top_n=top_n,
      include_flight_recorder=True,
      include_review_templates=True,
      nbo_display_format=nbo_fmt,
      state_dir=state_dir or None,
  )


def build_session_audit_summary(
    report: TranscriptAuditReport,
    *,
    include_path: bool = True,
) -> Dict[str, Any]:
  """Build a compact JSON-serializable summary dict from a ``TranscriptAuditReport``.

  Args:
    report: Scoped ``TranscriptAuditReport`` returned by ``audit_active_session``.
    include_path: When True, include local ``transcript_path`` for closeout state
      and CLI output. Set False for portable version-controlled ``history.json``
      records.

  Returns:
    Dictionary containing query counts, hit rates, citation comparison lists,
    and flight-recorder counts.
  """
  summary: Dict[str, Any] = {
      "total_calls": report.total_calls,
      "hit_calls": report.hit_calls,
      "zero_hit_calls": report.zero_hit_calls,
      "hit_rate": round(report.hit_rate, 4),
      "zero_hit_rate": round(report.zero_hit_rate, 4),
  }
  if include_path:
    summary["transcript_path"] = report.root_path

  if report.citation_comparison is not None:
    comp = report.citation_comparison
    summary["citation_comparison"] = {
        "returned_and_cited": list(comp.returned_and_cited),
        "returned_not_cited": list(comp.returned_not_cited),
        "cited_not_returned": list(comp.cited_not_returned),
    }
  else:
    summary["citation_comparison"] = None

  if report.flight_recorder is not None:
    fr = report.flight_recorder
    summary["flight_recorder"] = {
        "pre_tool_denials": fr.pre_tool_denials,
        "repeated_tool_retries": fr.repeated_tool_retries,
        "compaction_events": fr.compaction_events,
    }
  else:
    summary["flight_recorder"] = None

  if report.review_chat_templates is not None:
    rct = report.review_chat_templates
    summary["review_chat_templates"] = {
        "total_checked": rct.total_checked,
        "conforming": rct.conforming,
        "violations": rct.violations,
    }

  return summary


def strip_session_audit_paths(summary: Dict[str, Any]) -> Dict[str, Any]:
  """Return a portable copy of a session audit summary with local paths removed.

  Args:
    summary: Session audit dictionary produced by ``build_session_audit_summary``.

  Returns:
    Clean dictionary safe for persistence in version-controlled ``.workflow/history.json``.
  """
  portable: Dict[str, Any] = {}
  for key in (
      "total_calls",
      "hit_calls",
      "zero_hit_calls",
      "hit_rate",
      "zero_hit_rate",
  ):
    if key in summary:
      portable[key] = summary[key]

  comp = summary.get("citation_comparison")
  if isinstance(comp, dict):
    portable["citation_comparison"] = {
        "returned_and_cited": list(comp.get("returned_and_cited") or []),
        "returned_not_cited": list(comp.get("returned_not_cited") or []),
        "cited_not_returned": list(comp.get("cited_not_returned") or []),
    }
  else:
    portable["citation_comparison"] = None

  fr = summary.get("flight_recorder")
  if isinstance(fr, dict):
    portable["flight_recorder"] = {
        "pre_tool_denials": int(fr.get("pre_tool_denials", 0)),
        "repeated_tool_retries": int(fr.get("repeated_tool_retries", 0)),
        "compaction_events": int(fr.get("compaction_events", 0)),
    }
  else:
    portable["flight_recorder"] = None

  rct = summary.get("review_chat_templates")
  if isinstance(rct, dict):
    portable["review_chat_templates"] = {
        "total_checked": int(rct.get("total_checked", 0)),
        "conforming": int(rct.get("conforming", 0)),
        "violations": int(rct.get("violations", 0)),
    }

  return portable


def format_session_audit_summary(summary: Dict[str, Any]) -> str:
  """Format a compact one-line ``Session audit:`` summary for Target 90 output.

  Args:
    summary: Session audit dictionary produced by ``build_session_audit_summary``.

  Returns:
    Concise single-line human-readable status summary string.
  """
  total = int(summary.get("total_calls", 0))
  hit_rate_pct = float(summary.get("hit_rate", 0.0)) * 100.0
  parts = [f"calls={total} (hit={hit_rate_pct:.1f}%)"]

  comp = summary.get("citation_comparison")
  if isinstance(comp, dict):
    both = len(comp.get("returned_and_cited") or ())
    ret_only = len(comp.get("returned_not_cited") or ())
    cited_only = len(comp.get("cited_not_returned") or ())
    parts.append(
        f"citations(both={both}, returned_only={ret_only}, cited_only={cited_only})"
    )

  fr = summary.get("flight_recorder")
  if isinstance(fr, dict):
    denials = int(fr.get("pre_tool_denials", 0))
    retries = int(fr.get("repeated_tool_retries", 0))
    compactions = int(fr.get("compaction_events", 0))
    parts.append(
        f"flight_recorder(denials={denials}, retries={retries}, compactions={compactions})"
    )

  rct = summary.get("review_chat_templates")
  if isinstance(rct, dict):
    checked = int(rct.get("total_checked", 0))
    conforming = int(rct.get("conforming", 0))
    violations = int(rct.get("violations", 0))
    if checked > 0:
      parts.append(
          f"review_templates(checked={checked}, conforming={conforming}, violations={violations})"
      )

  return "Session audit: " + ", ".join(parts) + "."


def format_audit_report(report: TranscriptAuditReport) -> str:
  """Render a ``TranscriptAuditReport`` as a concise human-readable text summary.

  Args:
    report: Aggregated ``TranscriptAuditReport`` instance.

  Returns:
    Formatted multiline text report.
  """
  lines: List[str] = [
      "Transcript Scar Query Audit Summary",
      f"Root path: {report.root_path}",
      f"Transcripts scanned: {report.transcripts_scanned}",
      f"Total workflow_query_scars calls: {report.total_calls}",
      f"Hit calls: {report.hit_calls} ({report.hit_rate * 100:.1f}%)",
      f"Zero-hit calls: {report.zero_hit_calls} ({report.zero_hit_rate * 100:.1f}%)",
  ]
  if report.missing_response_calls:
    lines.append(f"Calls missing response payload: {report.missing_response_calls}")
  if report.malformed_lines:
    lines.append(f"Malformed JSONL lines skipped: {report.malformed_lines}")

  lines.append("")
  lines.append("Query word count distribution:")
  if report.query_word_count_distribution:
    for word_count, call_count in report.query_word_count_distribution.items():
      label = "word" if word_count == 1 else "words"
      lines.append(f"  {word_count} {label}: {call_count}")
  else:
    lines.append("  (none)")

  lines.append("")
  lines.append("Top returned scar IDs:")
  if report.top_returned_scars:
    for scar_id, count in report.top_returned_scars:
      lines.append(f"  {scar_id}: {count}")
  else:
    lines.append("  (none)")

  lines.append("")
  lines.append("Zero-hit queries:")
  if report.zero_hit_queries:
    for call in report.zero_hit_queries:
      args_json = json.dumps(call.arguments, sort_keys=True)
      lines.append(f"  - [{call.transcript_path} step {call.step_index}] {args_json}")
  else:
    lines.append("  (none)")

  if report.citation_comparison is not None:
    comp = report.citation_comparison
    lines.append("")
    lines.append("Citation comparison:")
    lines.append(f"  Sources: {', '.join(comp.source_paths)}")
    lines.append(
        "  Returned and cited: "
        + (", ".join(comp.returned_and_cited) or "(none)")
    )
    lines.append(
        "  Returned but not cited: "
        + (", ".join(comp.returned_not_cited) or "(none)")
    )
    lines.append(
        "  Cited but not returned: "
        + (", ".join(comp.cited_not_returned) or "(none)")
    )

  if report.flight_recorder is not None:
    fr = report.flight_recorder
    lines.append("")
    lines.append("Flight-Recorder Summary:")
    lines.append(f"  PreToolUse denials: {fr.pre_tool_denials}")
    lines.append(f"  Repeated tool retry clusters: {fr.repeated_tool_retries}")
    lines.append(f"  Compaction boundaries: {fr.compaction_events}")

  if report.review_chat_templates is not None:
    rct = report.review_chat_templates
    lines.append("")
    lines.append("Review Chat Template Summary:")
    lines.append(f"  Target 42/45 presentations checked: {rct.total_checked}")
    lines.append(f"  Conforming presentations: {rct.conforming}")
    lines.append(f"  Non-conforming presentations: {rct.violations}")
    for chk in rct.checks:
      if not chk.valid:
        err_summary = "; ".join(chk.errors)
        lines.append(
            f"  - [{chk.transcript_path} entry step {chk.entry_step_index}, {chk.target}] {err_summary}"
        )

  return "\n".join(lines) + "\n"


class AuditTranscriptsScript(BaseScript):
  """BaseScript CLI entrypoint for auditing ``agy`` transcripts (GH-365)."""

  def __init__(self) -> None:
    """Initialize CLI script state with default parsed argument namespace."""
    super().__init__()
    self.parsed_args: Any = None

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parse CLI arguments using ``ScriptArgumentParser``.

    Args:
      args: Optional list of CLI argument strings.
    """
    parser = ScriptArgumentParser(
        prog="audit_transcripts.py",
        description=(
            "Audit raw agy transcript.jsonl files for workflow_query_scars "
            "hit rates, zero-hit queries, word counts, and top returned scars."
        ),
    )
    parser.add_argument(
        "--path",
        default=DEFAULT_BRAIN_DIR,
        help=(
            "Transcript file or root directory to scan recursively "
            f"(default: {DEFAULT_BRAIN_DIR})."
        ),
    )
    parser.add_argument(
        "--top",
        type=int,
        default=10,
        help="Maximum number of top returned scar IDs to display (default: 10).",
    )
    parser.add_argument(
        "--plan",
        default=None,
        help="Optional path to .workflow/state/20_plan.md for citation comparison.",
    )
    parser.add_argument(
        "--review",
        default=None,
        help=(
            "Optional path to .workflow/state/40_critic_review.md for citation "
            "comparison."
        ),
    )
    parser.add_argument(
        "--flight-recorder",
        action="store_true",
        help=(
            "Include flight-recorder summary of PreToolUse denials, repeated "
            "tool retries, and compaction boundaries."
        ),
    )
    parser.add_argument(
        "--review-templates",
        action="store_true",
        help=(
            "Audit Target 42 and Target 45 chat presentations against Section "
            "5.2, Section 6.2/6.3, and --nbo-format."
        ),
    )
    parser.add_argument(
        "--nbo-format",
        choices=VALID_NBO_DISPLAY_FORMATS,
        default="list",
        help=(
            "Expected review.nboDisplayFormat when --review-templates is "
            "enabled (default: list)."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON report instead of human-readable text.",
    )
    self.parsed_args = parser.parse_args(args)

  def run(self) -> int:
    """Execute the transcript audit and write the formatted report to stdout.

    Returns:
      Process exit code ``0`` on success.
    """
    report = audit_transcripts(
        root_path=self.parsed_args.path,
        plan_path=self.parsed_args.plan,
        review_path=self.parsed_args.review,
        top_n=self.parsed_args.top,
        include_flight_recorder=bool(self.parsed_args.flight_recorder),
        include_review_templates=bool(self.parsed_args.review_templates),
        nbo_display_format=str(self.parsed_args.nbo_format),
    )
    if self.parsed_args.json:
      self.stdout.write(json.dumps(report.to_dict(), indent=2) + "\n")
    else:
      self.stdout.write(format_audit_report(report))
    return 0

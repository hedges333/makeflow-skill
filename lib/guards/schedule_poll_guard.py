"""Deterministic PreToolUse schedule-polling guard for SCAR-TOOL-0024 (GH-593).

Intercepts ``schedule`` tool calls that use ``DurationSeconds`` or short-interval
``CronExpression`` schedules (< 15 minutes) so agents replace multi-turn timer
polling loops with bounded background watcher scripts (reusing an existing
project watcher CLI first, or writing a temporary script for a one-off task or
a permanent project script for a recurring workflow poll). Supports four modes
via ``guards.schedulePollMode`` and
``MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE``: ``"approve"`` (default),
``"reason"``, ``"strict"``, and ``"allow"``.
"""

from dataclasses import dataclass
import io
import math
import os
import re
from typing import Any, List, Mapping, Optional, Set, Tuple

from lib.config.defaults import (
    DEFAULT_GUARDS_SCHEDULE_POLL_MODE,
    GUARDS_SCHEDULE_POLL_MODE_ENV_VAR,
    PLUGIN_ROOT,
    VALID_GUARDS_SCHEDULE_POLL_MODES,
)
from lib.guards.turn_boundary import (
    _unwrap_json_val,
    is_human_user_input_step,
    load_transcript_steps,
)
from lib.reflex import emit_reflex

VIOLATION_CODE = "SCHEDULE_POLL_TIMER_BLOCKED"
TIMER_REASON_ENV_VAR = "MAKEFLOW_TIMER_REASON"
SHORT_CRON_INTERVAL_THRESHOLD_MINUTES = 15

_MIN_REASON_CHARS = 15
_MIN_REASON_WORDS = 3

_TIMER_REASON_KEY_RE = re.compile(r"\bMAKEFLOW_TIMER_REASON\s*=\s*")


@dataclass(frozen=True)
class SchedulePollVerdict:
  """Immutable classification result for one ``schedule`` tool invocation.

  Attributes:
    decision: Classification outcome (``"allow"`` or ``"deny"``).
    rule: Canonical rule identifier (``"ok"``, ``"schedule_duration_timer"``,
      or ``"schedule_short_cron"``).
    detail: Human-readable summary of the matched timer or cron expression.
    prompt_preview: Truncated single-line preview of the ``Prompt`` field.
    timer_reason: Extracted ``MAKEFLOW_TIMER_REASON`` justification, if any.
  """

  decision: str
  rule: str
  detail: str = ""
  prompt_preview: str = ""
  timer_reason: str = ""


_ALLOW_VERDICT = SchedulePollVerdict(decision="allow", rule="ok")


def extract_timer_reason(prompt: str) -> str:
  """Extracts an inline ``MAKEFLOW_TIMER_REASON=...`` justification from ``Prompt``.

  Handles double-quoted, single-quoted, and unquoted assignments without
  allowing empty quotes (``""`` / ``''``) or unclosed quotes to swallow
  trailing prompt prose.

  Args:
    prompt: Raw ``Prompt`` string passed to the ``schedule`` tool.

  Returns:
    Trimmed justification string, or ``""`` when absent or malformed.
  """
  if not prompt or not isinstance(prompt, str):
    return ""
  match = _TIMER_REASON_KEY_RE.search(prompt)
  if not match:
    return ""
  rest = prompt[match.end() :]
  if not rest:
    return ""
  first_line = rest.splitlines()[0]
  if not first_line:
    return ""
  if first_line[0] in ('"', "'"):
    quote_char = first_line[0]
    close_idx = first_line.find(quote_char, 1)
    if close_idx == -1:
      return ""
    return first_line[1:close_idx].strip()
  return first_line.strip()


def is_valid_timer_reason(reason: str) -> bool:
  """Returns True when ``reason`` is a non-trivial timer justification.

  Requires at least 15 characters and 3 whitespace-separated words so empty or
  single-word tokens are rejected.

  Args:
    reason: Candidate ``MAKEFLOW_TIMER_REASON`` string.

  Returns:
    True when the reason satisfies minimum length and word-count floors.
  """
  if not reason or not isinstance(reason, str):
    return False
  cleaned = " ".join(reason.split())
  return (
      len(cleaned) >= _MIN_REASON_CHARS
      and len(cleaned.split()) >= _MIN_REASON_WORDS
  )


def _expand_cron_field(
    field: str, min_val: int, max_val: int
) -> Optional[List[int]]:
  """Expands one numeric 5-field cron component into sorted unique integer values."""
  if not field or not isinstance(field, str):
    return None
  values: Set[int] = set()
  for raw_part in field.split(","):
    part = raw_part.strip()
    if not part:
      return None
    step = 1
    if "/" in part:
      range_part, step_part = part.split("/", 1)
      if not step_part.isascii() or not step_part.isdigit():
        return None
      step = int(step_part)
      if step <= 0:
        return None
    else:
      range_part = part

    if range_part == "*":
      start, end = min_val, max_val
    elif "-" in range_part:
      a_str, b_str = range_part.split("-", 1)
      if (
          not a_str.isascii()
          or not a_str.isdigit()
          or not b_str.isascii()
          or not b_str.isdigit()
      ):
        return None
      start, end = int(a_str), int(b_str)
      if start < min_val or end > max_val or start > end:
        return None
    else:
      if not range_part.isascii() or not range_part.isdigit():
        return None
      single = int(range_part)
      if single < min_val or single > max_val:
        return None
      if "/" in part:
        start, end = single, max_val
      else:
        start, end = single, single

    for val in range(start, end + 1, step):
      values.add(val)

  if not values:
    return None
  return sorted(values)


def estimate_cron_min_interval_minutes(cron_expr: str) -> Optional[int]:
  """Estimates the minimum gap in minutes between fires of a 5-field cron expression.

  Args:
    cron_expr: Standard 5-field cron expression (``minute hour dom month dow``).

  Returns:
    Positive integer minimum interval in minutes, or ``None`` when ``cron_expr``
    is empty or does not parse as a 5-field numeric minute/hour schedule.
  """
  if not cron_expr or not isinstance(cron_expr, str):
    return None
  fields = cron_expr.strip().split()
  if len(fields) != 5:
    return None

  minutes = _expand_cron_field(fields[0], 0, 59)
  hours = _expand_cron_field(fields[1], 0, 23)
  if not minutes or not hours:
    return None

  timestamps: List[int] = []
  for hour in hours:
    for minute in minutes:
      timestamps.append(hour * 60 + minute)

  if len(timestamps) == 1:
    return 1440

  min_gap = 1440
  for idx in range(len(timestamps) - 1):
    gap = timestamps[idx + 1] - timestamps[idx]
    if gap < min_gap:
      min_gap = gap
  wrap_gap = (1440 - timestamps[-1]) + timestamps[0]
  if wrap_gap < min_gap:
    min_gap = wrap_gap
  return min_gap


def classify_schedule_args(args: Mapping[str, Any]) -> SchedulePollVerdict:
  """Classifies a ``schedule`` tool argument dictionary under SCAR-TOOL-0024.

  Flags all positive ``DurationSeconds`` timers and short-interval 5-field
  ``CronExpression`` schedules (< 15 minutes). Allows long-horizon recurring
  crons (>= 15 minutes, such as parked PR cron checks).

  Args:
    args: Tool call ``args`` mapping for a ``schedule`` invocation.

  Returns:
    Immutable ``SchedulePollVerdict`` describing whether the call is blocked.
  """
  if not isinstance(args, Mapping):
    return _ALLOW_VERDICT

  raw_prompt = args.get("Prompt")
  prompt_str = raw_prompt if isinstance(raw_prompt, str) else ""
  preview = " ".join(prompt_str.split())[:120]
  timer_reason = extract_timer_reason(prompt_str)

  raw_duration = args.get("DurationSeconds")
  if (
      raw_duration is not None
      and not isinstance(raw_duration, bool)
      and isinstance(raw_duration, (int, float))
      and math.isfinite(float(raw_duration))
      and float(raw_duration) > 0
  ):
    return SchedulePollVerdict(
        decision="deny",
        rule="schedule_duration_timer",
        detail=f"DurationSeconds={raw_duration}",
        prompt_preview=preview,
        timer_reason=timer_reason,
    )

  raw_cron = args.get("CronExpression")
  if isinstance(raw_cron, str) and raw_cron.strip():
    cron_clean = raw_cron.strip()
    min_gap = estimate_cron_min_interval_minutes(cron_clean)
    if (
        min_gap is not None
        and min_gap < SHORT_CRON_INTERVAL_THRESHOLD_MINUTES
    ):
      return SchedulePollVerdict(
          decision="deny",
          rule="schedule_short_cron",
          detail=(
              f"CronExpression='{cron_clean}' ({min_gap}m interval <"
              f" {SHORT_CRON_INTERVAL_THRESHOLD_MINUTES}m)"
          ),
          prompt_preview=preview,
          timer_reason=timer_reason,
      )

  return _ALLOW_VERDICT


def _is_scar_tool_24_bump_output(text: str) -> bool:
  """Returns True when a tool result step is a genuine SCAR-TOOL-0024 denial."""
  return "[SCAR-ID: TOOL-0024]" in text and VIOLATION_CODE in text


def has_turn_local_schedule_poll_bump(transcript_path: str) -> bool:
  """Returns True when the current turn already experienced a SCAR-TOOL-0024 denial.

  Scans only steps emitted after the latest explicit human ``USER_INPUT`` step
  so ``"reason"`` mode requires a turn-local speed bump before allowing a
  justified one-shot retry.

  Args:
    transcript_path: Path to the active conversation transcript JSONL file.

  Returns:
    True when a ``SCAR-TOOL-0024`` denial appeared earlier in the current turn.
  """
  if not transcript_path or not isinstance(transcript_path, str):
    return False
  steps = load_transcript_steps(transcript_path)
  if not steps:
    return False

  last_user_idx = -1
  for idx, step in enumerate(steps):
    if is_human_user_input_step(step):
      last_user_idx = idx
  start_idx = last_user_idx + 1 if last_user_idx >= 0 else 0

  for st in steps[start_idx:]:
    if not isinstance(st, dict):
      continue
    st_type = str(st.get("type") or "").strip()
    if st_type in ("GENERIC", "TOOL_RESULT"):
      raw = _unwrap_json_val(st.get("content"))
      text = raw if isinstance(raw, str) else str(raw or "")
      if _is_scar_tool_24_bump_output(text):
        return True
  return False


def format_schedule_poll_reflex(
    verdict: SchedulePollVerdict,
    mode: str = DEFAULT_GUARDS_SCHEDULE_POLL_MODE,
) -> str:
  """Formats a SCAR-TOOL-0024 Vector 4 Reflex denial message for PreToolUse.

  Args:
    verdict: Denied ``SchedulePollVerdict`` instance.
    mode: Active ``guards.schedulePollMode`` setting.

  Returns:
    Formatted Vector 4 Reflex string directing the agent toward a bounded
    background watcher script and documenting override controls.
  """
  eff_mode = (
      mode
      if mode in VALID_GUARDS_SCHEDULE_POLL_MODES
      else DEFAULT_GUARDS_SCHEDULE_POLL_MODE
  )
  prompt_note = (
      f" Prompt: '{verdict.prompt_preview}'" if verdict.prompt_preview else ""
  )
  trigger = (
      f"Timer or short-interval schedule blocked ({verdict.detail})."
      f"{prompt_note}"
  )
  rejected = (
      "Using schedule timers or rapid crons to poll changing status across"
      " repeated LLM turns instead of running a bounded background watcher"
      " script."
  )
  wait_ci_path = os.path.join(PLUGIN_ROOT, "scripts", "wait_ci.py")
  watcher_guidance = (
      "Consider whether a bounded background watcher script run via"
      " run_command (WaitMsBeforeAsync: 500, NotificationTimeoutSeconds, clean"
      " SIGTERM/SIGINT handling, then empty tool_calls) will save context over"
      " repeated polls. Reuse an existing project watcher CLI first (such as"
      f" python3 {wait_ci_path} for PR CI/quiescence). Otherwise write a"
      " temporary script in <brain>/scratch/ (SCAR-SH-0001) for a one-off"
      " polling task, or a permanent script in the project being worked on for"
      " a poll repeated regularly in the project's workflow."
  )
  if eff_mode == "strict":
    override_guidance = (
        "Strict mode is active (guards.schedulePollMode='strict'). Use a"
        " bounded background watcher script or set"
        f" {GUARDS_SCHEDULE_POLL_MODE_ENV_VAR}=allow in the host environment"
        " to override."
    )
  elif eff_mode == "reason":
    override_guidance = (
        "If a one-shot timer is genuinely needed instead of polling, retry"
        f" with {TIMER_REASON_ENV_VAR}='<concrete reason, >=15 chars and >=3"
        " words>' in Prompt, or set"
        f" {GUARDS_SCHEDULE_POLL_MODE_ENV_VAR}=allow in the host environment."
    )
  else:
    override_guidance = (
        "If a one-shot timer is genuinely needed instead of polling, retry"
        f" with {TIMER_REASON_ENV_VAR}='<concrete reason, >=15 chars and >=3"
        " words>' in Prompt to request operator approval, or set"
        f" {GUARDS_SCHEDULE_POLL_MODE_ENV_VAR}=allow in the host environment."
    )

  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-TOOL-0024",
      violation_code=VIOLATION_CODE,
      trigger=trigger,
      rejected=rejected,
      reflex=f"{watcher_guidance} {override_guidance}",
  )
  return buf.getvalue().strip()


def format_schedule_poll_force_ask(verdict: SchedulePollVerdict) -> str:
  """Formats a concise human-approval prompt for ``approve`` mode retries.

  Args:
    verdict: Denied ``SchedulePollVerdict`` carrying a valid ``timer_reason``.

  Returns:
    Human-facing ``force_ask`` prompt showing the timer details and rationale.
  """
  return (
      f"SCAR-TOOL-0024 Schedule Timer Approval ({verdict.detail}): "
      f'Agent rationale ({TIMER_REASON_ENV_VAR}): "{verdict.timer_reason}". '
      "Approve only if a one-shot timer is justified instead of a bounded "
      "background watcher script."
  )


def evaluate_schedule_poll_safety(
    args: Mapping[str, Any],
    mode: str = DEFAULT_GUARDS_SCHEDULE_POLL_MODE,
    transcript_path: str = "",
) -> Tuple[str, str]:
  """Evaluates a ``schedule`` tool call against SCAR-TOOL-0024 under active mode.

  Args:
    args: Tool call ``args`` mapping for ``schedule``.
    mode: Active ``guards.schedulePollMode`` (``"approve"``, ``"reason"``,
      ``"strict"``, or ``"allow"``). Invalid values fall back to ``"approve"``.
    transcript_path: Optional conversation transcript JSONL path used in
      ``"reason"`` mode to require a turn-local speed bump.

  Returns:
    Tuple of ``(decision, reason)`` where ``decision`` is ``"allow"``,
    ``"deny"``, or ``"force_ask"``.
  """
  eff_mode = (
      mode.strip().lower()
      if isinstance(mode, str)
      and mode.strip().lower() in VALID_GUARDS_SCHEDULE_POLL_MODES
      else DEFAULT_GUARDS_SCHEDULE_POLL_MODE
  )
  if eff_mode == "allow":
    return "allow", ""

  verdict = classify_schedule_args(args)
  if verdict.decision == "allow":
    return "allow", ""

  if eff_mode == "strict":
    return "deny", format_schedule_poll_reflex(verdict, mode="strict")

  if not is_valid_timer_reason(verdict.timer_reason):
    return "deny", format_schedule_poll_reflex(verdict, mode=eff_mode)

  if eff_mode == "approve":
    return "force_ask", format_schedule_poll_force_ask(verdict)

  if transcript_path and not has_turn_local_schedule_poll_bump(transcript_path):
    return "deny", format_schedule_poll_reflex(verdict, mode="reason")

  return "allow", ""

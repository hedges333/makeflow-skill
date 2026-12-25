"""Deterministic PreToolUse multi-agent fan-out guard for SCAR-TOOL-0025 (GH-658).

Intercepts every ``run_workflow`` and ``swarm`` tool invocation and enforces a
two-stage fail-closed check requiring a completed, operator-approved
``ask_question`` confirmation in the current turn after the latest human
``USER_INPUT`` step. Missing or unreadable transcripts fail closed to
``"force_ask"`` rather than silently allowing execution.
"""

from dataclasses import dataclass
import io
import math
import os
import re
from typing import Any, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from lib.guards.turn_boundary import (
    _ASK_QUESTION_TOOL_NAMES,
    _extract_question_option_text,
    _is_completed_ask_question_response,
    _is_planner_response_step,
    _is_release_ask_question_call,
    _is_step2b_non_triage_ask_question_call,
    _unwrap_json_val,
    is_human_user_input_step,
    load_transcript_steps,
)
from lib.reflex import emit_reflex

FANOUT_TOOL_NAMES: FrozenSet[str] = frozenset({"run_workflow", "swarm"})
VIOLATION_CODE = "UNAPPROVED_FANOUT_BLOCKED"

_RUN_WORKFLOW_RE = re.compile(r"\brun(?:_workflow|[\s-]+workflow)\b", re.I)
_SWARM_RE = re.compile(r"\bswarm\b", re.I)

_BDD_MODE_OPTIONS = frozenset({"adaptive", "full_gherkin", "planning_only"})
_SCAR_TRIAGE_TOKENS = (
    "regret signal",
    "axis 1",
    "axis 2",
    "axis 3",
    "axis1",
    "axis2",
    "axis3a",
    "axis3b",
    "save scar",
    "dismiss scar",
    "scars_registry.db",
    "one-off ai slip",
    "how should we classify",
)

_APPROVAL_OPTION_RE = re.compile(
    r"\b(?:"
    r"yes|approv\w*|allow\w*|confirm\w*|proceed\w*|go\s+ahead|"
    r"authoriz\w*|accept\w*|ok|okay|continue|launch|spawn|"
    r"(?:use|run|start|enable)\s+(?:run_workflow|run[\s-]+workflow|swarm)"
    r")\b",
    re.I,
)

_DECLINE_ANSWER_RE = re.compile(
    r"\b(?:"
    r"no|not|never|declin\w*|deny|denied|reject\w*|cancel\w*|abort\w*|"
    r"dismiss\w*|skip\w*|stop|refus\w*|disapprov\w*|"
    r"cannot|can'?t|won'?t|wouldn'?t|shouldn'?t|mustn'?t|"
    r"haven'?t|hasn'?t|didn'?t|doesn'?t|don'?t|"
    r"isn'?t|aren'?t|wasn'?t|weren'?t|ain'?t|"
    r"hold\s+off|wait|pause|defer\w*|postpone\w*|later|"
    r"without\s+(?:run_workflow|run[\s-]+workflow|swarm|fan[- ]?out)|"
    r"single[- ]?session|sequential|normal\s+subagent|invoke_subagent|"
    r"instead|stay\s+(?:in\s+)?(?:this|single)|handle\s+directly"
    r")\b",
    re.I,
)

_CONFIRMATION_QUESTION_RE = re.compile(
    r"\b(?:"
    r"confirm\w*|approv\w*|allow\w*|authoriz\w*|proceed\w*|"
    r"launch\w*|spawn\w*|start\w*|fan[- ]?out|permission|ok\s+to"
    r")\b",
    re.I,
)

_ANSWER_LINE_RE = re.compile(r"(?im)^\s*A(\d+)\s*:\s*(.*)$")
_QUESTION_LINE_RE = re.compile(r"(?im)^\s*Q\d+\s*:")
_OPENCODE_QA_PAIR_RE = re.compile(r'"([^"]+)"\s*=\s*"([^"]*)"')


@dataclass(frozen=True)
class FanoutConfirmationVerdict:
  """Immutable classification result for one multi-agent fan-out tool call.

  Attributes:
    status: Classification status (``"approved"``, ``"declined"``,
      ``"missing"``, ``"unreadable_transcript"``, or ``"not_applicable"``).
    tool_name: Requested tool name (for example ``"run_workflow"`` or
      ``"swarm"``).
    detail: Concise human-readable summary of the requested fan-out call.
    matched_question: Question prompt text from a matched fan-out
      ``ask_question`` call, when present.
    response_preview: Truncated operator response preview from a matched
      completed ``ask_question`` step, when present.
  """

  status: str
  tool_name: str
  detail: str = ""
  matched_question: str = ""
  response_preview: str = ""


def _is_positive_finite_int(value: Any) -> bool:
  """Returns True when ``value`` is a positive finite non-boolean number."""
  if isinstance(value, bool):
    return False
  if isinstance(value, int):
    return value > 0
  if isinstance(value, float):
    return math.isfinite(value) and value > 0 and value.is_integer()
  return False


def summarize_fanout_args(
    tool_name: str, args: Optional[Mapping[str, Any]]
) -> str:
  """Formats a concise single-line summary of ``run_workflow`` or ``swarm`` args.

  Rejects booleans and non-finite numeric counts (``SCAR-LANG-PYTHON-MATH-0001``)
  and tolerates non-mapping inputs safely.

  Args:
    tool_name: Tool name (``"run_workflow"`` or ``"swarm"``).
    args: Tool call arguments mapping, or ``None``.

  Returns:
    Concise single-line summary string naming the tool and key parameters.
  """
  clean_name = str(tool_name or "").strip() or "fanout"
  if not isinstance(args, Mapping):
    return clean_name

  parts: List[str] = [clean_name]
  if clean_name == "swarm":
    action = str(_unwrap_json_val(args.get("action") or "")).strip()
    if action:
      parts.append(f"action={action}")
    name = str(_unwrap_json_val(args.get("name") or "")).strip()
    if name:
      parts.append(f"name={name}")
    raw_n = _unwrap_json_val(args.get("n"))
    if _is_positive_finite_int(raw_n):
      parts.append(f"n={int(raw_n)}")
    raw_tasks = _unwrap_json_val(args.get("tasks"))
    if isinstance(raw_tasks, list) and raw_tasks:
      parts.append(f"tasks={len(raw_tasks)}")
    model = str(_unwrap_json_val(args.get("model") or "")).strip()
    if model:
      parts.append(f"model={model}")
    return " ".join(parts)

  if clean_name == "run_workflow":
    script_path = str(_unwrap_json_val(args.get("ScriptPath") or "")).strip()
    if script_path:
      parts.append(f"script={os.path.basename(script_path)}")
    desc = str(_unwrap_json_val(args.get("Description") or "")).strip()
    if desc:
      compact = " ".join(desc.split())[:100]
      parts.append(f"desc='{compact}'")
    return " ".join(parts)

  return clean_name


def _text_mentions_fanout_tool(text: str, target_tool: str = "") -> bool:
  """Returns True when ``text`` explicitly names the target fan-out tool."""
  if not text:
    return False
  if target_tool == "run_workflow":
    return _RUN_WORKFLOW_RE.search(text) is not None
  if target_tool == "swarm":
    return _SWARM_RE.search(text) is not None
  return (
      _RUN_WORKFLOW_RE.search(text) is not None
      or _SWARM_RE.search(text) is not None
  )


def _is_excluded_non_fanout_picker(
    tool_call: Mapping[str, Any],
    question_texts: Sequence[str],
    option_texts: Sequence[str],
) -> bool:
  """Returns True when an ``ask_question`` call is an unrelated Makeflow picker."""
  if _is_release_ask_question_call(tool_call):
    return True
  if _is_step2b_non_triage_ask_question_call(tool_call):
    return True

  lowered_opts = [opt.lower() for opt in option_texts]
  bdd_hits = sum(
      1
      for mode in _BDD_MODE_OPTIONS
      if any(mode in opt for opt in lowered_opts)
  )
  if bdd_hits >= 2:
    return True

  combined = " ".join([q.lower() for q in question_texts] + lowered_opts)
  if any(tok in combined for tok in _SCAR_TRIAGE_TOKENS):
    return True
  return False


def _matching_fanout_questions(
    tool_call: Mapping[str, Any], target_tool: str = ""
) -> List[Tuple[int, str]]:
  """Returns ``(1_based_index, question_text)`` pairs matching a fan-out confirmation."""
  if not isinstance(tool_call, Mapping):
    return []
  tc_name = str(_unwrap_json_val(tool_call.get("name") or "")).strip()
  if tc_name not in _ASK_QUESTION_TOOL_NAMES:
    return []

  raw_args = _unwrap_json_val(tool_call.get("args"))
  if not isinstance(raw_args, Mapping):
    return []
  questions = _unwrap_json_val(raw_args.get("questions"))
  if not isinstance(questions, list) or not questions:
    return []

  all_q_texts: List[str] = []
  all_opt_texts: List[str] = []
  parsed_items: List[Tuple[int, str, List[str]]] = []

  for q_idx, item in enumerate(questions, start=1):
    if not isinstance(item, Mapping):
      continue
    q_text = str(_unwrap_json_val(item.get("question") or "")).strip()
    raw_opts = _unwrap_json_val(item.get("options"))
    opts: List[str] = []
    if isinstance(raw_opts, list):
      for opt in raw_opts:
        txt = _extract_question_option_text(opt)
        if txt:
          opts.append(txt)
    if q_text:
      all_q_texts.append(q_text)
    all_opt_texts.extend(opts)
    parsed_items.append((q_idx, q_text, opts))

  if not parsed_items:
    return []
  if _is_excluded_non_fanout_picker(tool_call, all_q_texts, all_opt_texts):
    return []

  matched: List[Tuple[int, str]] = []
  for q_idx, q_text, opts in parsed_items:
    combined = " ".join([q_text] + opts)
    if not _text_mentions_fanout_tool(combined, target_tool=target_tool):
      continue
    has_approve_opt = any(
        _APPROVAL_OPTION_RE.search(opt) and not _DECLINE_ANSWER_RE.search(opt)
        for opt in opts
    )
    if not has_approve_opt:
      continue
    has_decline_opt = any(_DECLINE_ANSWER_RE.search(opt) for opt in opts)
    has_confirm_q = _CONFIRMATION_QUESTION_RE.search(q_text) is not None
    if not (has_decline_opt or has_confirm_q):
      continue
    matched.append((q_idx, q_text))
  return matched


def is_fanout_ask_question_call(
    tool_call: Mapping[str, Any], target_tool: str = ""
) -> bool:
  """Returns True when ``tool_call`` is a fan-out confirmation ``ask_question``.

  Excludes unrelated Makeflow pickers (SemVer release, BDD mode, storage tier,
  and Target 90 scar triage) and requires both an explicit tool reference
  (``run_workflow`` or ``swarm``) and an affirmative approval option.

  Args:
    tool_call: Serialized tool call dictionary from a transcript step.
    target_tool: Optional specific fan-out tool (``"run_workflow"`` or
      ``"swarm"``) to enforce tool-specific confirmation matching.

  Returns:
    True when the tool call requests confirmation for the target fan-out tool.
  """
  return bool(_matching_fanout_questions(tool_call, target_tool=target_tool))


def _unwrap_answer_entry(entry: Any) -> str:
  """Extracts a trimmed non-empty answer string from a JSON answer entry."""
  if isinstance(entry, Mapping):
    for key in ("answer", "selected", "selection", "value"):
      val = entry.get(key)
      if isinstance(val, str) and val.strip():
        return val.strip()
    return ""
  if isinstance(entry, str):
    return entry.strip()
  return ""


def _extract_answer_segments(
    step: Mapping[str, Any],
    matched_qs: Sequence[Tuple[int, str]],
    target_tool: str,
) -> Optional[List[str]]:
  """Extracts one non-empty answer per targeted fan-out question, failing closed.

  Returns ``None`` whenever any targeted fan-out question index lacks a
  non-empty answer across structured JSON lists/dicts, ``A<N>:`` lines,
  OpenCode ``"Q"="A"`` pairs, or ``Q<N>:``-stripped text.
  """
  if not matched_qs:
    return None
  raw_content = _unwrap_json_val(step.get("content"))

  if isinstance(raw_content, Mapping):
    if "answers" in raw_content:
      answers = raw_content.get("answers")
      if isinstance(answers, list):
        selected: List[str] = []
        for q_idx, _ in matched_qs:
          if not (1 <= q_idx <= len(answers)):
            return None
          val = _unwrap_answer_entry(answers[q_idx - 1])
          if not val:
            return None
          selected.append(val)
        return selected
      if isinstance(answers, Mapping):
        use_zero_based = "0" in answers
        selected = []
        for q_idx, _ in matched_qs:
          key = str(q_idx - 1) if use_zero_based else str(q_idx)
          if key not in answers:
            return None
          val = _unwrap_answer_entry(answers[key])
          if not val:
            return None
          selected.append(val)
        return selected
      return None

    if len(matched_qs) == 1 and matched_qs[0][0] == 1:
      for key in ("answer", "selected", "selection", "response"):
        val = raw_content.get(key)
        if isinstance(val, str) and val.strip():
          return [val.strip()]
    return None

  text = raw_content if isinstance(raw_content, str) else str(raw_content or "")
  text = text.strip()
  if not text:
    return None

  a_matches = _ANSWER_LINE_RE.findall(text)
  if a_matches:
    by_idx = {int(num): ans.strip() for num, ans in a_matches}
    targeted: List[str] = []
    for q_idx, _ in matched_qs:
      ans = by_idx.get(q_idx, "")
      if not ans:
        return None
      targeted.append(ans)
    return targeted

  oc_pairs = _OPENCODE_QA_PAIR_RE.findall(text)
  if oc_pairs:
    targeted_oc: List[str] = []
    for _, q_text in matched_qs:
      norm_q = " ".join(q_text.lower().split())
      matched_ans = ""
      for pair_q, pair_a in oc_pairs:
        if norm_q and " ".join(pair_q.lower().split()) == norm_q:
          matched_ans = pair_a.strip()
          break
      if not matched_ans:
        for pair_q, pair_a in oc_pairs:
          if _text_mentions_fanout_tool(pair_q, target_tool=target_tool):
            matched_ans = pair_a.strip()
            break
      if not matched_ans:
        return None
      targeted_oc.append(matched_ans)
    return targeted_oc

  non_q_lines = [
      line.strip()
      for line in text.splitlines()
      if line.strip() and not _QUESTION_LINE_RE.match(line)
  ]
  if not non_q_lines:
    return None
  if len(matched_qs) != 1 or matched_qs[0][0] != 1:
    return None
  return [" ".join(non_q_lines)]


def _classify_answer_polarity(answer_text: str) -> str:
  """Classifies an operator answer as ``'approved'``, ``'declined'``, or ``'ambiguous'``."""
  cleaned = " ".join(str(answer_text or "").split()).strip()
  if not cleaned or "?" in cleaned:
    return "ambiguous"
  if _DECLINE_ANSWER_RE.search(cleaned):
    return "declined"
  if _APPROVAL_OPTION_RE.search(cleaned):
    return "approved"
  return "ambiguous"


def _load_strict_transcript(transcript_path: str) -> Optional[List[dict]]:
  """Loads transcript steps strictly, returning ``None`` when missing or unreadable."""
  if not transcript_path or not isinstance(transcript_path, str):
    return None
  if not os.path.isfile(transcript_path):
    return None
  steps = load_transcript_steps(transcript_path)
  if not steps:
    return None
  return steps


def _resolve_current_turn_start(steps: Sequence[dict]) -> int:
  """Resolves the start index of the active human turn in ``steps``.

  Handles both standard ``GENERIC``/``TOOL_RESULT`` tool responses after the
  latest human ``USER_INPUT`` and runtimes where an immediate ``USER_INPUT``
  answers a directly preceding unanswered ``ask_question`` step.
  """
  last_user_idx = -1
  for idx, step in enumerate(steps):
    if is_human_user_input_step(step):
      last_user_idx = idx
  if last_user_idx < 0:
    return 0

  # Check whether steps[last_user_idx] directly answers an immediately prior
  # PLANNER_RESPONSE containing an unanswered ask_question tool call.
  for prev_idx in range(last_user_idx - 1, -1, -1):
    prev_step = steps[prev_idx]
    if is_human_user_input_step(prev_step):
      break
    if not _is_planner_response_step(prev_step):
      continue
    raw_tcs = prev_step.get("tool_calls")
    tool_calls = raw_tcs if isinstance(raw_tcs, list) else []
    ask_slots = {
        slot_idx
        for slot_idx, tc in enumerate(tool_calls)
        if isinstance(tc, Mapping)
        and str(_unwrap_json_val(tc.get("name") or "")).strip()
        in _ASK_QUESTION_TOOL_NAMES
    }
    if not ask_slots:
      break
    resp_idx = 0
    for mid_idx in range(prev_idx + 1, last_user_idx):
      mid_type = str(steps[mid_idx].get("type") or "").strip()
      if mid_type in ("GENERIC", "TOOL_RESULT"):
        ask_slots.discard(resp_idx)
        resp_idx += 1
    if ask_slots:
      return prev_idx
    break

  return last_user_idx + 1


def classify_fanout_confirmation(
    tool_name: str,
    args: Optional[Mapping[str, Any]],
    transcript_path: str = "",
) -> FanoutConfirmationVerdict:
  """Evaluates transcript evidence for turn-local fan-out confirmation.

  Scans only steps in the active human turn and tracks paired tool-call
  responses chronologically so the latest completed confirmation matching
  ``tool_name`` determines whether the invocation is approved or declined.

  Args:
    tool_name: Tool name from ``toolCall.name``.
    args: Tool call arguments mapping from ``toolCall.args``.
    transcript_path: Path to the active session transcript JSONL file.

  Returns:
    Immutable ``FanoutConfirmationVerdict`` describing the confirmation state.
  """
  clean_name = str(tool_name or "").strip()
  if clean_name not in FANOUT_TOOL_NAMES:
    return FanoutConfirmationVerdict(
        status="not_applicable", tool_name=clean_name
    )

  detail = summarize_fanout_args(clean_name, args)
  steps = _load_strict_transcript(transcript_path)
  if steps is None:
    return FanoutConfirmationVerdict(
        status="unreadable_transcript",
        tool_name=clean_name,
        detail=detail,
    )

  start_idx = _resolve_current_turn_start(steps)
  latest_verdict: Optional[FanoutConfirmationVerdict] = None

  for pos in range(start_idx, len(steps)):
    step = steps[pos]
    if not _is_planner_response_step(step):
      continue
    raw_tcs = step.get("tool_calls")
    tool_calls = raw_tcs if isinstance(raw_tcs, list) else []
    pending_matches = {}
    for slot_idx, tc in enumerate(tool_calls):
      if not isinstance(tc, Mapping):
        continue
      matched_qs = _matching_fanout_questions(tc, target_tool=clean_name)
      if matched_qs:
        pending_matches[slot_idx] = matched_qs
    if not pending_matches:
      continue

    def _verdict_for_response(
        response_step: Mapping[str, Any],
        matched_qs: Sequence[Tuple[int, str]],
    ) -> FanoutConfirmationVerdict:
      q_label = matched_qs[0][1]
      ans_segments = _extract_answer_segments(
          response_step, matched_qs, clean_name
      )
      if ans_segments is None:
        return FanoutConfirmationVerdict(
            status="declined",
            tool_name=clean_name,
            detail=detail,
            matched_question=q_label,
            response_preview="",
        )
      polarities = [_classify_answer_polarity(seg) for seg in ans_segments]
      is_ok = bool(polarities) and all(p == "approved" for p in polarities)
      return FanoutConfirmationVerdict(
          status="approved" if is_ok else "declined",
          tool_name=clean_name,
          detail=detail,
          matched_question=q_label,
          response_preview=" ".join(" | ".join(ans_segments).split())[:120],
      )

    resp_idx = 0
    for later_pos in range(pos + 1, len(steps)):
      later_step = steps[later_pos]
      if not isinstance(later_step, dict):
        continue
      if _is_planner_response_step(later_step):
        break
      later_type = str(later_step.get("type") or "").strip()
      if later_type in ("GENERIC", "TOOL_RESULT"):
        if resp_idx in pending_matches:
          matched_qs = pending_matches.pop(resp_idx)
          if _is_completed_ask_question_response(later_step):
            latest_verdict = _verdict_for_response(later_step, matched_qs)
        resp_idx += 1
      elif is_human_user_input_step(later_step):
        if pending_matches:
          for slot_idx in sorted(pending_matches):
            latest_verdict = _verdict_for_response(
                later_step, pending_matches[slot_idx]
            )
          pending_matches.clear()
        break

  if latest_verdict is not None:
    return latest_verdict

  return FanoutConfirmationVerdict(
      status="missing",
      tool_name=clean_name,
      detail=detail,
  )


def format_fanout_reflex(verdict: FanoutConfirmationVerdict) -> str:
  """Formats a SCAR-TOOL-0025 Vector 4 Reflex denial message for PreToolUse.

  Args:
    verdict: Denied ``FanoutConfirmationVerdict`` (``"missing"`` or
      ``"declined"``).

  Returns:
    Formatted Vector 4 Reflex string directing the agent to disclose fan-out
    cost and alternatives in chat and obtain explicit ``ask_question`` approval.
  """
  if verdict.status == "declined":
    preview_note = (
        f" Operator response: '{verdict.response_preview}'."
        if verdict.response_preview
        else ""
    )
    trigger = (
        f"Multi-agent fan-out tool '{verdict.tool_name}' ({verdict.detail})"
        f" was not approved by the operator.{preview_note}"
    )
    rejected = (
        f"Proceeding with {verdict.tool_name} multi-agent fan-out after the"
        " operator declined or gave a non-affirmative response."
    )
    reflex = (
        "Respect the operator's decision and keep execution in the single"
        " session (or standard single-worker delegation). Only re-prompt via"
        " ask_question (SCAR-HCI-0008) if you disclose revised worker count,"
        " model tier, token cost, and single-session alternative in chat first"
        " and obtain explicit operator approval."
    )
  else:
    trigger = (
        f"Unapproved multi-agent fan-out tool '{verdict.tool_name}'"
        f" ({verdict.detail}) invoked without a completed operator-approved"
        " ask_question confirmation in the current turn."
    )
    rejected = (
        f"Launching {verdict.tool_name} parallel workers spontaneously without"
        " disclosing token cost and confirming operator intent via ask_question."
    )
    reflex = (
        f"Before calling {verdict.tool_name}, disclose in chat the fan-out"
        " tool, planned worker count, model tier, expected token cost, and"
        " single-session alternative. Then call ask_question (SCAR-HCI-0008)"
        f" explicitly naming '{verdict.tool_name}' with clear approve and"
        " decline options, and wait for operator approval before retrying."
    )

  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-TOOL-0025",
      violation_code=VIOLATION_CODE,
      trigger=trigger,
      rejected=rejected,
      reflex=reflex,
  )
  return buf.getvalue().strip()


def format_fanout_force_ask(verdict: FanoutConfirmationVerdict) -> str:
  """Formats a fail-closed operator prompt when transcript evidence is unreadable.

  Args:
    verdict: ``FanoutConfirmationVerdict`` with status
      ``"unreadable_transcript"``.

  Returns:
    Concise human-facing ``force_ask`` approval prompt citing SCAR-TOOL-0025.
  """
  return (
      f"SCAR-TOOL-0025 Multi-Agent Fan-Out Confirmation ({verdict.detail}): "
      "Session transcript was missing or unreadable, so PreToolUse could not "
      "verify turn-local ask_question approval for "
      f"'{verdict.tool_name}'. Approve only if spawning parallel multi-agent "
      "workers and multiplying token spend is intentional."
  )


def evaluate_fanout_safety(
    tool_name: str,
    args: Optional[Mapping[str, Any]],
    transcript_path: str = "",
) -> Tuple[str, str]:
  """Evaluates a ``run_workflow`` or ``swarm`` call under SCAR-TOOL-0025.

  Args:
    tool_name: Tool name from ``toolCall.name``.
    args: Tool call arguments mapping from ``toolCall.args``.
    transcript_path: Active conversation transcript JSONL file path.

  Returns:
    Tuple ``(decision, reason)`` where ``decision`` is ``"allow"``,
    ``"deny"``, or ``"force_ask"``.
  """
  verdict = classify_fanout_confirmation(
      tool_name, args, transcript_path=transcript_path
  )
  if verdict.status in ("not_applicable", "approved"):
    return "allow", ""
  if verdict.status == "unreadable_transcript":
    return "force_ask", format_fanout_force_ask(verdict)
  return "deny", format_fanout_reflex(verdict)

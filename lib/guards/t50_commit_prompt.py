"""Cohesive Target 50 commit/autopilot ask_question prompt guard helpers (GH-857).

Encapsulates structured Target 50 ``ask_question`` picker recognition,
multi-format transcript answer extraction (Antigravity, OpenCode, JSON, and
``USER_INPUT`` with ``transcript_full.jsonl`` recovery), fail-closed polarity
classification, chronological response lookup, and Target 50 ``Stop`` hook
signal detection.
"""

from dataclasses import dataclass
import json
import os
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_ASK_QUESTION_TOOL_NAMES = frozenset({
    "ask_question",
    "question",
    "AskUserQuestion",
})

_AUTOPILOT_TOKEN_RE = re.compile(r"\b(?:autopilot|auto[- ]pilot)\b", re.I)
_AUTOPILOT_NEG_RE = re.compile(
    r"(?:\b(?:no|not|without|don'?t|do\s+not|never|disable|disabled|disarm|"
    r"disarmed|stop|cancel|abort|skip|off|exit|halt|pause|avoid|"
    r"instead\s+of|rather\s+than)\b[^.!?\n]*\b(?:autopilot|auto[- ]pilot)\b)"
    r"|(?:\b(?:autopilot|auto[- ]pilot)\b[^.!?\n]*"
    r"\b(?:off|disabled?|disarmed?|cancelled?|canceled?|no|false|not|stopped?)\b)",
    re.I,
)
_PAUSE_OR_MODEL_SWITCH_WORD_FRAGMENT = (
    r"pause(?![ \t]+gates?\b)|paused|pauses|pausing|"
    r"compact(?:ing|ion)?|"
    r"(?:switch|chang|downgrad|upgrad)(?:e|ed|es|ing)?\s+"
    r"(?:(?:back|over)\s+)?"
    r"(?:to\s+)?"
    r"(?:(?:the|my|a|an|another)\s+)?"
    r"(?:(?:fast(?:er)?|cheap(?:er)?|small(?:er)?|light(?:er)?|"
    r"smart(?:er)?|strong(?:er)?|deep(?:er)?|reasoning|"
    r"different|other|default|previous|new|current|flash|pro)\s+){0,2}"
    r"/?models?"
)
_PAUSE_SLASH_CMD_FRAGMENT = r"(?<!\w)/(?:compact|model)\b"
_OPTION_DECLINE_RE = re.compile(
    r"(?:\b(?:"
    r"cancel\w*|declin\w*|deny|denied|reject\w*|abort\w*|"
    r"revis\w*|edit\w*|reword\w*|"
    r"hold(?:\s+on|\s+off|\s+commit)?|wait\s+for|defer\w*|postpone\w*|"
    r"not\s+ready|do\s+not\s+commit|don'?t\s+commit|no\s+commit|"
    r"stop\s+commit\w*|"
    + _PAUSE_OR_MODEL_SWITCH_WORD_FRAGMENT
    + r"|refus\w*|disapprov\w*"
    r")\b)|" + _PAUSE_SLASH_CMD_FRAGMENT,
    re.I,
)
_ANSWER_DECLINE_OR_QUERY_RE = re.compile(
    r"(?:\b(?:"
    r"cancel\w*|declin\w*|deny|denied|reject\w*|abort\w*|"
    r"revis\w*|edit\w*|reword\w*|modif\w*|rewrit\w*|"
    r"fix\s+(?:the\s+)?(?:typo|commit|message|scope|subject|title|wording)\b|"
    r"change\s+(?:the\s+)?(?:commit|message|scope|subject|title|wording)\b|"
    r"update\s+(?:the\s+)?(?:commit|message|scope|subject|title|wording)\b|"
    r"explain\w*|describ\w*|show\b|inspect\w*|review\b|check(?:\s+out)?\b|"
    r"tell\s+me\b|let\s+me\b|"
    r"hold(?:\s+on|\s+off|\s+commit)?|wait(?:\s+a|\s+for|\s+on|\s+until|\b)|"
    r"defer\w*|postpone\w*|later|maybe|stop\b|"
    + _PAUSE_OR_MODEL_SWITCH_WORD_FRAGMENT
    + r"|not\s+ready|do\s+not\s+commit|don'?t\s+commit|no\s+commit|"
    r"refus\w*|disapprov\w*"
    r")\b)|" + _PAUSE_SLASH_CMD_FRAGMENT,
    re.I,
)
_NO_AUTOPILOT_CLAUSE_RE = re.compile(
    r"\b(?:without|no)\s+(?:post[- ]commit\s+)?(?:autopilot|auto[- ]pilot)\b"
    r"|\b(?:autopilot|auto[- ]pilot)\s+(?:off|disabled?)\b",
    re.I,
)
_MID_SENTENCE_NEGATION_RE = re.compile(
    r"\b(?:no|not|never|don'?t|do\s+not|cannot|can'?t|won'?t|wouldn'?t|"
    r"shouldn'?t|isn'?t|aren'?t|wasn'?t|weren'?t|without|neither|nor|"
    r"unhappy|unsure|uncertain|disagree)\b",
    re.I,
)
_LEADING_REFUSAL_RE = re.compile(
    r"\A\s*(?:no\b|not\b|never\b|stop\b|cancel\b|disarm\b|disable\b|"
    r"don'?t\b|do\s+not\b|hold\b|wait\b)",
    re.I,
)
_LEADING_INTERROGATIVE_RE = re.compile(
    r"\A\s*(?:what|how|why|when|where|which|who|should|can|could|"
    r"would|is|are|does|do|will)\b",
    re.I,
)
_EXPLICIT_AFFIRM_VERB_RE = re.compile(
    r"\b(?:"
    r"approv(?:e|ed|ing)|continu(?:e|ing)|proceed(?:ing)?|go\s+ahead|"
    r"yes|ok|okay|lgtm|confirm(?:ed)?"
    r")\b",
    re.I,
)
_AUTOPILOT_OPT_IN_VERB_RE = re.compile(
    r"\b(?:"
    r"enabl(?:e|ed|ing)|arm(?:ed|ing)?|activat(?:e|ed|ing)|use|"
    r"run\s+(?:with\s+|on\s+|in\s+)?(?:post[- ]commit\s+)?(?:autopilot|auto[- ]pilot)"
    r")\b",
    re.I,
)
_STANDARD_OPTION_MARKER_RE = re.compile(
    r"\b(?:"
    r"without\s+(?:post[- ]commit\s+)?(?:autopilot|auto[- ]pilot)|"
    r"no\s+(?:post[- ]commit\s+)?(?:autopilot|auto[- ]pilot)|"
    r"standard\s+(?:pause\s+)?gates?|next\s+stage|target\s*60|t60|manual"
    r")\b",
    re.I,
)
_T50_PICKER_ANCHOR_RE = re.compile(
    r"(?:50_commit_msg\.txt|\bcommit\w*|\btarget\s*50\b|\bt50\b)",
    re.I,
)
_RECOMMENDED_PREFIX_RE = re.compile(r"\A\s*\(recommended\)\s*", re.I)

_FANOUT_EXCLUSION_RE = re.compile(
    r"\b(?:run(?:_workflow|[\s-]+workflow)|swarm)\b", re.I
)
_RELEASE_PROMPT_TOKENS = frozenset({"unreleased", "patch", "minor", "major"})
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
    "project-local",
    "user-wide",
)

_ANSWER_LINE_RE = re.compile(r"(?im)^\s*A(\d+)\s*:\s*(.*)$")
_QUESTION_LINE_RE = re.compile(r"(?im)^\s*Q\d+\s*:")
_OPENCODE_QA_PAIR_RE = re.compile(r'"([^"]+)"\s*=\s*"([^"]*)"')

_T50_PROMPT_ANCHOR_RE = re.compile(
    r"(?:50_commit_msg\.txt|\bcommit\s+(?:approval|gate|proposal|message)\b|"
    r"\bgit\s+commit\b|\btarget\s*50\b|\bt50\b)",
    re.I,
)
_T50_PROMPT_ACTION_RE = re.compile(
    r"\b(?:approv\w*|await\w*|reply|proceed\w*|confirm\w*|autopilot|"
    r"auto[- ]pilot|make\s+finish|ready\s+to\s+commit|please\s+review)\b",
    re.I,
)
_T50_CONFLICT_OR_ERROR_RE = re.compile(
    r"(?:BLOCKED:|\[SCAR-ID:|TRIGGER\s*\(THIS\):|REJECTED\s*\(TRAP\):|"
    r"\bmerge\s+conflict\b|\bSCAR-GIT-0020\b|\bconflict[- ]resolution\s+plan\b|"
    r"\bconflicting\s+hunks?\b|\bprepare-sync\b|\bgit\s+merge-tree\b|"
    r"\bcheck\s+failed\b|\bfailed\s+with\b|\bexit\s+code\s+[1-9]\d*\b|"
    r"\b(?:ruff|lint|test|static)\s+(?:error|errors|failed|failure)s?\b)",
    re.I,
)
_SCAR_ANATOMY_MARKER_RES = (
    re.compile(r"(?im)(?:^|\b)\*{0,2}wound\*{0,2}\s*:"),
    re.compile(r"(?im)(?:^|\b)\*{0,2}trap\*{0,2}\s*:"),
    re.compile(r"(?im)(?:^|\b)\*{0,2}(?:permanent\s+)?reflex\*{0,2}\s*:"),
    re.compile(r"(?im)(?:^|\b)\*{0,2}socratic\s+probe\*{0,2}\s*:"),
)


@dataclass(frozen=True)
class T50CommitPromptDecision:
  """Immutable outcome parsed from a post-Target-50 ``ask_question`` response.

  Attributes:
    status: One of ``"approved_autopilot"``, ``"approved_no_autopilot"``,
      ``"declined"``, or ``"missing"``.
    response_pos: Zero-based index into ``steps`` for the paired response step,
      or ``-1`` when missing.
    response_step_idx: Effective transcript step index (``step_index`` or
      fallback position) for the paired response step, or ``-1`` when missing.
    answer_text: Extracted trimmed answer text from the response step.
  """

  status: str
  response_pos: int = -1
  response_step_idx: int = -1
  answer_text: str = ""


def _unwrap_json_val(val: Any) -> Any:
  """Unwraps a string-encoded JSON object or list when possible."""
  if isinstance(val, str):
    stripped = val.strip()
    if stripped.startswith(("{", "[")):
      try:
        return json.loads(stripped)
      except (ValueError, TypeError):
        return val
  return val


def _extract_option_text(opt: Any) -> str:
  """Extracts human-readable text from a string or mapping option entry."""
  if isinstance(opt, str):
    return opt.strip()
  if isinstance(opt, Mapping):
    parts: List[str] = []
    for key in ("label", "title", "value", "description", "text"):
      val = opt.get(key)
      if isinstance(val, str) and val.strip():
        parts.append(val.strip())
    return " ".join(parts).strip()
  return ""


def _step_effective_index(step: Any, fallback_idx: int) -> int:
  """Returns canonical non-boolean integer ``step_index`` or ``fallback_idx``."""
  if isinstance(step, Mapping):
    raw = step.get("step_index")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
      return raw
  return fallback_idx


def _is_planner_response(step: Any) -> bool:
  """Returns True when ``step`` is a ``PLANNER_RESPONSE`` dictionary."""
  return (
      isinstance(step, Mapping)
      and str(step.get("type") or "").strip() == "PLANNER_RESPONSE"
  )


def _is_human_user_input(step: Any) -> bool:
  """Returns True when ``step`` is an explicit human ``USER_INPUT`` turn."""
  if not isinstance(step, Mapping):
    return False
  source = str(step.get("source") or "").strip()
  if source == "USER_EXPLICIT":
    return True
  step_type = str(step.get("type") or "").strip()
  return step_type == "USER_INPUT" and source != "SYSTEM"


def _is_completed_response(step: Any) -> bool:
  """Returns True when ``step`` is a completed non-denied ``ask_question`` response."""
  if not isinstance(step, Mapping):
    return False
  if _is_human_user_input(step):
    return True
  step_type = str(step.get("type") or "").strip()
  if step_type not in ("GENERIC", "TOOL_RESULT"):
    return False
  raw_content = _unwrap_json_val(step.get("content"))
  if isinstance(raw_content, Mapping):
    return bool(raw_content)
  text = raw_content if isinstance(raw_content, str) else str(raw_content or "")
  stripped = text.strip()
  if not stripped:
    return False
  if (
      stripped.startswith("BLOCKED:")
      or '"decision": "deny"' in stripped
      or "[SCAR-ID:" in stripped
      or "TRIGGER (THIS):" in stripped
      or "REJECTED (TRAP):" in stripped
  ):
    return False
  return True


def _load_full_content_map(transcript_path: str) -> Dict[int, str]:
  """Loads ``step_index -> content`` from sibling ``transcript_full.jsonl``."""
  if not transcript_path:
    return {}
  full_path = os.path.join(
      os.path.dirname(os.path.abspath(transcript_path)),
      "transcript_full.jsonl",
  )
  if os.path.abspath(full_path) == os.path.abspath(transcript_path):
    return {}
  if not os.path.isfile(full_path):
    return {}
  contents: Dict[int, str] = {}
  try:
    with open(full_path, "r", encoding="utf-8", errors="replace") as fh:
      for raw_line in fh:
        stripped = raw_line.strip()
        if not stripped:
          continue
        try:
          rec = json.loads(stripped)
        except (ValueError, TypeError):
          continue
        if not isinstance(rec, dict):
          continue
        s_idx = rec.get("step_index")
        if isinstance(s_idx, int) and not isinstance(s_idx, bool) and s_idx >= 0:
          contents[s_idx] = str(rec.get("content") or "")
  except OSError:
    return {}
  return contents


def _is_excluded_non_t50_picker(
    question_texts: Sequence[str], option_texts: Sequence[str]
) -> bool:
  """Returns True when an ``ask_question`` call belongs to an unrelated Makeflow picker."""
  combined_raw = " ".join(list(question_texts) + list(option_texts))
  if _FANOUT_EXCLUSION_RE.search(combined_raw):
    return True

  lowered_opts = [opt.lower() for opt in option_texts]
  release_hits = {
      tok
      for tok in _RELEASE_PROMPT_TOKENS
      if any(tok in opt for opt in lowered_opts)
  }
  if "unreleased" in release_hits and (
      release_hits & {"patch", "minor", "major"}
  ):
    return True
  if len(release_hits & {"patch", "minor", "major"}) >= 3:
    return True

  bdd_hits = sum(
      1
      for mode in _BDD_MODE_OPTIONS
      if any(mode in opt for opt in lowered_opts)
  )
  if bdd_hits >= 2:
    return True

  combined_lower = combined_raw.lower()
  if any(tok in combined_lower for tok in _SCAR_TRIAGE_TOKENS):
    return True
  return False


def _is_autopilot_option_text(opt: str) -> bool:
  """Returns True when ``opt`` clearly offers continuing with Post-Commit Autopilot."""
  cleaned = _RECOMMENDED_PREFIX_RE.sub("", opt).strip()
  if not cleaned:
    return False
  if _OPTION_DECLINE_RE.search(cleaned):
    return False
  if not _AUTOPILOT_TOKEN_RE.search(cleaned):
    return False
  if _AUTOPILOT_NEG_RE.search(cleaned):
    return False
  return (
      _EXPLICIT_AFFIRM_VERB_RE.search(cleaned) is not None
      or _AUTOPILOT_OPT_IN_VERB_RE.search(cleaned) is not None
  )


def _is_standard_option_text(opt: str) -> bool:
  """Returns True when ``opt`` clearly offers continuing without autopilot."""
  cleaned = _RECOMMENDED_PREFIX_RE.sub("", opt).strip()
  if not cleaned:
    return False
  if _OPTION_DECLINE_RE.search(cleaned):
    return False
  if _is_autopilot_option_text(cleaned):
    return False
  if _STANDARD_OPTION_MARKER_RE.search(cleaned):
    return _EXPLICIT_AFFIRM_VERB_RE.search(cleaned) is not None
  return False


def _matching_t50_questions(tool_call: Any) -> List[Tuple[int, str]]:
  """Returns ``(1_based_index, question_text)`` pairs matching Target 50 commit/autopilot."""
  if not isinstance(tool_call, Mapping):
    return []
  tc_name = str(_unwrap_json_val(tool_call.get("name") or "")).strip()
  if tc_name not in _ASK_QUESTION_TOOL_NAMES:
    return []

  raw_args = _unwrap_json_val(tool_call.get("args"))
  if not isinstance(raw_args, Mapping):
    return []
  questions = _unwrap_json_val(raw_args.get("questions"))
  if not isinstance(questions, list) or len(questions) != 1:
    return []

  item = questions[0]
  if not isinstance(item, Mapping):
    return []
  q_text = str(_unwrap_json_val(item.get("question") or "")).strip()
  raw_opts = _unwrap_json_val(item.get("options"))
  opts: List[str] = []
  if isinstance(raw_opts, list):
    for opt in raw_opts:
      txt = _extract_option_text(opt)
      if txt:
        opts.append(txt)

  if len(opts) < 2:
    return []
  all_q_texts = [q_text] if q_text else []
  if _is_excluded_non_t50_picker(all_q_texts, opts):
    return []

  combined = " ".join(all_q_texts + opts)
  if _T50_PICKER_ANCHOR_RE.search(combined) is None:
    return []

  has_autopilot = any(_is_autopilot_option_text(opt) for opt in opts)
  has_standard = any(_is_standard_option_text(opt) for opt in opts)
  if has_autopilot and has_standard:
    return [(1, q_text)]
  return []


def is_t50_commit_autopilot_ask_question_call(tool_call: Any) -> bool:
  """Returns True when ``tool_call`` is a structured Target 50 commit/autopilot picker.

  Requires ``ask_question`` (or OpenCode ``question``) with at least two options
  explicitly presenting both continuation without autopilot (standard pause
  gates) and continuation with Post-Commit Autopilot, optionally alongside a
  third pause-in-chat option for ``/compact`` or ``/model`` (GH-868), while
  excluding unrelated Makeflow pickers.

  Args:
    tool_call: Serialized tool call mapping from hook payload or transcript.

  Returns:
    True when the tool call is a valid Target 50 commit/autopilot picker.
  """
  return bool(_matching_t50_questions(tool_call))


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


def extract_t50_ask_question_answer(
    step: Mapping[str, Any],
    matched_q_indices: Sequence[int],
    *,
    transcript_path: str = "",
    full_content_map: Optional[Mapping[int, str]] = None,
    matched_q_texts: Sequence[str] = (),
) -> str:
  """Extracts the operator's answer for a Target 50 ``ask_question`` step.

  Supports Antigravity ``GENERIC``/``TOOL_RESULT`` (``A1: ...``,
  ``Q1: ...\\nA1: ...``, JSON ``answers``/``answer``), OpenCode ``"Q"="A"``,
  plain ``USER_INPUT``, and ``transcript_full.jsonl`` truncation recovery.

  Args:
    step: Completed transcript response step mapping.
    matched_q_indices: 1-based question indices matching the Target 50 picker.
    transcript_path: Optional path to ``transcript.jsonl`` for full-content
      truncation recovery.
    full_content_map: Optional preloaded ``step_index -> content`` map.
    matched_q_texts: Optional question prompt texts for OpenCode ``"Q"="A"``
      disambiguation.

  Returns:
    Trimmed operator answer string, or an empty string when missing or denied.
  """
  if not isinstance(step, Mapping) or not matched_q_indices:
    return ""
  if not _is_completed_response(step):
    return ""

  raw_content = _unwrap_json_val(step.get("content"))
  truncated = step.get("truncated_fields")
  if (
      transcript_path
      and isinstance(truncated, list)
      and "content" in truncated
  ):
    cmap = (
        full_content_map
        if full_content_map is not None
        else _load_full_content_map(transcript_path)
    )
    s_idx = step.get("step_index")
    if isinstance(s_idx, int) and not isinstance(s_idx, bool) and s_idx in cmap:
      raw_content = _unwrap_json_val(cmap[s_idx])

  target_idx = int(matched_q_indices[0])

  if isinstance(raw_content, Mapping):
    if "answers" in raw_content:
      answers = raw_content.get("answers")
      if isinstance(answers, list):
        if 1 <= target_idx <= len(answers):
          return _unwrap_answer_entry(answers[target_idx - 1])
        return ""
      if isinstance(answers, Mapping):
        use_zero_based = "0" in answers
        key = str(target_idx - 1) if use_zero_based else str(target_idx)
        return _unwrap_answer_entry(answers.get(key))
      return ""
    if target_idx == 1:
      for key in ("answer", "selected", "selection", "response"):
        val = raw_content.get(key)
        if isinstance(val, str) and val.strip():
          return val.strip()
    return ""

  text = raw_content if isinstance(raw_content, str) else str(raw_content or "")
  text = text.strip()
  if not text:
    return ""

  a_matches = _ANSWER_LINE_RE.findall(text)
  if a_matches:
    by_idx = {int(num): ans.strip() for num, ans in a_matches}
    return by_idx.get(target_idx, "")

  oc_pairs = _OPENCODE_QA_PAIR_RE.findall(text)
  if oc_pairs:
    for q_text in matched_q_texts:
      norm_q = " ".join(q_text.lower().split())
      if not norm_q:
        continue
      for pair_q, pair_a in oc_pairs:
        if " ".join(pair_q.lower().split()) == norm_q:
          return pair_a.strip()
    if 1 <= target_idx <= len(oc_pairs):
      return oc_pairs[target_idx - 1][1].strip()
    return ""

  non_q_lines = [
      line.strip()
      for line in text.splitlines()
      if line.strip() and not _QUESTION_LINE_RE.match(line)
  ]
  if not non_q_lines or target_idx != 1:
    return ""
  return " ".join(non_q_lines)


def classify_t50_commit_answer(answer_text: Any) -> str:
  """Classifies a Target 50 ``ask_question`` answer fail-closed.

  Rejects empty replies, questions, informational or inspection requests,
  revision directives, pause-in-chat choices for ``/compact`` or ``/model``
  (GH-868), and mid-sentence negations outside explicit ``without/no autopilot``
  clauses. Requires explicit affirmative approval or continuation verbs rather
  than bare topic nouns, while preserving ``standard pause gates`` Option 1
  wording.

  Args:
    answer_text: Extracted operator answer string.

  Returns:
    ``"approved_autopilot"`` when the answer unambiguously authorizes committing
    with Post-Commit Autopilot, ``"approved_no_autopilot"`` when it
    unambiguously approves committing without autopilot, or ``"declined"`` for
    pause-in-chat choices, declines, revision requests, questions, empty text,
    or ambiguous replies.
  """
  if not isinstance(answer_text, str):
    return "declined"
  cleaned = " ".join(_RECOMMENDED_PREFIX_RE.sub("", answer_text).split()).strip()
  if not cleaned:
    return "declined"
  if "?" in cleaned or _LEADING_INTERROGATIVE_RE.search(cleaned):
    return "declined"
  if _LEADING_REFUSAL_RE.search(cleaned):
    return "declined"
  if _ANSWER_DECLINE_OR_QUERY_RE.search(cleaned):
    return "declined"

  masked = _NO_AUTOPILOT_CLAUSE_RE.sub(" __NO_AUTOPILOT__ ", cleaned)
  had_no_autopilot_clause = masked != cleaned
  if _MID_SENTENCE_NEGATION_RE.search(masked):
    return "declined"

  has_explicit_affirm = _EXPLICIT_AFFIRM_VERB_RE.search(masked) is not None
  has_autopilot_opt_in = _AUTOPILOT_OPT_IN_VERB_RE.search(masked) is not None

  if _AUTOPILOT_TOKEN_RE.search(cleaned):
    if had_no_autopilot_clause or _AUTOPILOT_NEG_RE.search(cleaned):
      if has_explicit_affirm:
        return "approved_no_autopilot"
      return "declined"
    if has_explicit_affirm or has_autopilot_opt_in:
      return "approved_autopilot"
    return "declined"

  if has_explicit_affirm:
    return "approved_no_autopilot"
  return "declined"


def _iter_paired_t50_prompt_responses(
    steps: Sequence[Mapping[str, Any]],
    *,
    last_t50_entry_pos: int = -1,
    entry_step_idx: int = -1,
    transcript_path: str = "",
) -> List[T50CommitPromptDecision]:
  """Finds all completed paired Target 50 ``ask_question`` decisions after T50 entry."""
  decisions: List[T50CommitPromptDecision] = []
  full_map: Optional[Dict[int, str]] = None

  for pos, step in enumerate(steps):
    if not _is_planner_response(step):
      continue
    eff_idx = _step_effective_index(step, pos)
    if last_t50_entry_pos >= 0 and pos <= last_t50_entry_pos:
      continue
    if last_t50_entry_pos < 0 and entry_step_idx >= 0 and eff_idx <= entry_step_idx:
      continue

    raw_tcs = step.get("tool_calls")
    tool_calls = raw_tcs if isinstance(raw_tcs, list) else []
    pending_slots: Dict[int, List[Tuple[int, str]]] = {}
    for slot_idx, tc in enumerate(tool_calls):
      matched_qs = _matching_t50_questions(tc)
      if matched_qs:
        pending_slots[slot_idx] = matched_qs
    if not pending_slots:
      continue

    def _record(
        resp_pos: int,
        resp_step: Mapping[str, Any],
        matched_qs: Sequence[Tuple[int, str]],
    ) -> None:
      nonlocal full_map
      if (
          transcript_path
          and full_map is None
          and isinstance(resp_step.get("truncated_fields"), list)
      ):
        full_map = _load_full_content_map(transcript_path)
      q_indices = [q_idx for q_idx, _ in matched_qs]
      q_texts = [q_txt for _, q_txt in matched_qs]
      ans = extract_t50_ask_question_answer(
          resp_step,
          q_indices,
          transcript_path=transcript_path,
          full_content_map=full_map,
          matched_q_texts=q_texts,
      )
      status = classify_t50_commit_answer(ans)
      decisions.append(
          T50CommitPromptDecision(
              status=status,
              response_pos=resp_pos,
              response_step_idx=_step_effective_index(resp_step, resp_pos),
              answer_text=ans,
          )
      )

    resp_idx = 0
    for later_pos in range(pos + 1, len(steps)):
      later_step = steps[later_pos]
      if not isinstance(later_step, Mapping):
        continue
      if _is_planner_response(later_step):
        break
      later_type = str(later_step.get("type") or "").strip()
      if later_type in ("GENERIC", "TOOL_RESULT"):
        if resp_idx in pending_slots:
          matched_qs = pending_slots.pop(resp_idx)
          if _is_completed_response(later_step):
            _record(later_pos, later_step, matched_qs)
        resp_idx += 1
      elif _is_human_user_input(later_step):
        if pending_slots:
          for slot_idx in sorted(pending_slots):
            _record(later_pos, later_step, pending_slots[slot_idx])
          pending_slots.clear()
        break

  return decisions


def find_latest_t50_commit_prompt_decision(
    steps: Sequence[Mapping[str, Any]],
    *,
    last_t50_entry_pos: int = -1,
    entry_step_idx: int = -1,
    transcript_path: str = "",
) -> T50CommitPromptDecision:
  """Returns the latest completed post-Target-50 ``ask_question`` decision.

  Args:
    steps: Ordered sequence of parsed transcript step dictionaries.
    last_t50_entry_pos: Position of the latest Target 50 gate entry step in
      ``steps``, or ``-1`` if unknown.
    entry_step_idx: Effective step index from ``gate_entry.json``, or ``-1``.
    transcript_path: Optional path to ``transcript.jsonl`` for truncation
      recovery.

  Returns:
    Latest ``T50CommitPromptDecision``, or ``status="missing"`` when no
    completed post-T50 Target 50 ``ask_question`` response exists.
  """
  decisions = _iter_paired_t50_prompt_responses(
      steps,
      last_t50_entry_pos=last_t50_entry_pos,
      entry_step_idx=entry_step_idx,
      transcript_path=transcript_path,
  )
  if not decisions:
    return T50CommitPromptDecision(status="missing")
  return decisions[-1]


def list_t50_commit_prompt_decisions(
    steps: Sequence[Mapping[str, Any]],
    *,
    last_t50_entry_pos: int = -1,
    entry_step_idx: int = -1,
    transcript_path: str = "",
) -> List[T50CommitPromptDecision]:
  """Returns all completed post-Target-50 ``ask_question`` decisions in order.

  Args:
    steps: Ordered sequence of parsed transcript step dictionaries.
    last_t50_entry_pos: Position of the latest Target 50 gate entry step in
      ``steps``, or ``-1`` if unknown.
    entry_step_idx: Effective step index from ``gate_entry.json``, or ``-1``.
    transcript_path: Optional path to ``transcript.jsonl`` for truncation
      recovery.

  Returns:
    Chronological list of ``T50CommitPromptDecision`` records.
  """
  return _iter_paired_t50_prompt_responses(
      steps,
      last_t50_entry_pos=last_t50_entry_pos,
      entry_step_idx=entry_step_idx,
      transcript_path=transcript_path,
  )


def verify_t50_autopilot_ask_question_step(
    steps: Sequence[Mapping[str, Any]],
    target_pos: int,
    *,
    transcript_path: str = "",
) -> bool:
  """Verifies ``steps[target_pos]`` is an autopilot-approved T50 ``ask_question`` response.

  Args:
    steps: Ordered sequence of parsed transcript step dictionaries.
    target_pos: Zero-based index into ``steps`` anchored by
      ``AutopilotApproval.human_turn_step_index``.
    transcript_path: Optional path to ``transcript.jsonl`` for truncation
      recovery.

  Returns:
    True only when ``steps[target_pos]`` is the completed paired response to a
    preceding structured Target 50 commit/autopilot ``ask_question`` call whose
    answer classifies as ``"approved_autopilot"``.
  """
  if not isinstance(target_pos, int) or isinstance(target_pos, bool):
    return False
  if target_pos < 0 or target_pos >= len(steps):
    return False
  for dec in _iter_paired_t50_prompt_responses(
      steps, transcript_path=transcript_path
  ):
    if dec.response_pos == target_pos:
      return dec.status == "approved_autopilot"
  return False


def has_t50_commit_prompt_signals(text: Any) -> bool:
  """Returns True when plain-text ``text`` appears to ask a Target 50 commit prompt.

  Excludes merge conflicts, guard denials, error/test failures, and Class 1
  four-part scar drafts so ``stop_guard.py`` stays fail-open on legitimate
  escalations.

  Args:
    text: Candidate assistant response text from the final ``PLANNER_RESPONSE``.

  Returns:
    True when Target 50 commit-approval prompt signals match without exclusion
    markers, otherwise False.
  """
  if not isinstance(text, str) or not text.strip():
    return False
  anatomy_hits = sum(
      1 for pattern in _SCAR_ANATOMY_MARKER_RES if pattern.search(text)
  )
  if anatomy_hits >= 3:
    return False
  if _T50_CONFLICT_OR_ERROR_RE.search(text):
    return False
  return (
      _T50_PROMPT_ANCHOR_RE.search(text) is not None
      and _T50_PROMPT_ACTION_RE.search(text) is not None
  )

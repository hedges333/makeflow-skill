"""Target 90 regret-signal auditing, Tri-Axis triage, and scar-mining receipts (GH-402).

Provides immutable value objects, deterministic extraction of objective session
regret signals from ``.workflow/state/`` artifacts, exposed-scar tier
snapshotting, Tri-Axis (``axis1``, ``axis2``, ``axis3a``, ``axis3b``) triage
validation, human-turn dismissal checks, and atomic versioned persistence of
``.workflow/state/90_scar_mining_receipt.json`` (SCAR-WIRE-0001).
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import io
import json
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from lib.active_state import atomic_write_text
from lib.reflex import emit_reflex
from lib.ticket_state import canonicalize_ticket_id

_DEFAULT_GRADUATION_QUESTION = (
    "Does deterministic enforcement satisfy D < N * C? Graduate prose scars "
    "to deterministic checks whenever D < N * C."
)

SCAR_MINING_RECEIPT_FILENAME = "90_scar_mining_receipt.json"
SCAR_MINING_RECEIPT_SCHEMA_VERSION = 1

VALID_TRI_AXIS: Tuple[str, ...] = ("axis1", "axis2", "axis3a", "axis3b")
VALID_CLOSEOUT_DISPOSITIONS: Tuple[str, ...] = (
    "no_scars",
    "saved",
    "graduated",
    "dismissed",
)
VALID_CANDIDATE_DISPOSITIONS: Tuple[str, ...] = (
    "saved",
    "graduated",
    "dismissed",
)


class CloseoutValidationError(ValueError):
  """Raised when Target 90 closeout inputs or candidate coverage are invalid (exit code 2)."""

  exit_code = 2


class CloseoutCoverageError(PermissionError):
  """Raised when Target 90 dismissal or ask_question coverage fails closed (exit code 2)."""

  exit_code = 2

TRI_AXIS_DESCRIPTIONS: Dict[str, str] = {
    "axis1": "Real model or domain trap (save a scar or graduate to deterministic code).",
    "axis2": "Stochastic sampling variance (dismiss without writing a scar).",
    "axis3a": "Consumer repository harness or fixture debt (fix local tests, no scar).",
    "axis3b": "Makeflow harness, hook, or gate bug (file upstream makeflow-skill bug, no local scar).",
}

PLAIN_LANGUAGE_TRI_AXIS: Dict[str, Dict[str, str]] = {
    "axis1": {
        "label": "Real coding or workflow mistake (prevent it next time)",
        "summary": (
            "A genuine mistake worth preventing again. If an automated test, "
            "linter, or code check already blocks this mistake, you can dismiss "
            "it without a written reminder. Otherwise, save a short reusable "
            "lesson (called a scar) so the agent avoids it on future tickets."
        ),
    },
    "axis2": {
        "label": "One-off AI slip (no saved lesson needed)",
        "summary": (
            "A random one-time slip that is unlikely to repeat. Dismiss it "
            "without adding a new written rule."
        ),
    },
    "axis3a": {
        "label": "This project's own test or setup issue",
        "summary": (
            "Caused by a broken test fixture, stale mock, or tooling issue in "
            "this repository rather than a general coding lesson. Fix the "
            "project setup without saving a reusable rule."
        ),
    },
    "axis3b": {
        "label": "Makeflow tool or workflow bug",
        "summary": (
            "Caused by a bug inside Makeflow hooks, gates, or scripts. Dismiss "
            "it locally and optionally send a privacy-scrubbed bug report "
            "upstream to Makeflow."
        ),
    },
}

_SIGNAL_TYPE_PLAIN_LABELS: Dict[str, str] = {
    "critic_blocker": "Code review blocker",
    "bot_triage_accept": "Pull request review finding",
    "ci_failure": "CI check failure",
    "retracted_premise_bounce": "Plan revision during implementation",
    "tdd_forensic_anomaly": "Test verification anomaly",
}

_ROUND_REVIEW_RE = re.compile(r"^40_critic_review_round([1-9][0-9]*)\.json$")
_CORE_PROCESS_SCAR_RE = re.compile(
    r"\bSCAR-(?:PROC|TEST|GIT|SH|SYS|ENV|DATA|DB|SEC|AUTH|TOOL|HCI|DOC|ARCH|AST)-\d{2,3}\b"
)
_REFLEX_SHORT_SCAR_RE = re.compile(
    r"\[SCAR-ID:\s*((?:PROC|TEST|GIT|SH|SYS|ENV|DATA|DB|SEC|AUTH|TOOL|HCI|DOC|ARCH|AST)-\d{2,3})\]",
    re.IGNORECASE,
)
_FAILING_CHECK_STATUSES = frozenset({
    "FAIL",
    "FAILED",
    "FAILING",
    "FAILURE",
    "ERROR",
    "TIMED_OUT",
    "CANCELLED",
})


def _read_json_dict(path: str) -> Optional[Dict[str, Any]]:
  """Reads a JSON object file safely, returning None when absent or invalid."""
  if not path or not os.path.isfile(path):
    return None
  try:
    with open(path, "r", encoding="utf-8") as fh:
      data = json.load(fh)
    return data if isinstance(data, dict) else None
  except (OSError, UnicodeDecodeError, ValueError, TypeError):
    return None


def _classify_sql_scar_tier(scar_id: str) -> str:
  """Classifies a loaded SQLite scar ID into its canonical source tier."""
  upper = scar_id.strip().upper()
  if upper.startswith("SCAR-LOCAL-"):
    return "project"
  if upper.startswith("SCAR-USER-"):
    return "user"
  if upper.startswith("SCAR-CUSTOM-"):
    return "custom"
  return "bundled"


def _detect_ticket_id(state_dir: str) -> str:
  """Resolves canonical ticket ID from 10_ticket.json or active_target.json."""
  ticket_data = _read_json_dict(os.path.join(state_dir, "10_ticket.json"))
  if ticket_data:
    raw = str(ticket_data.get("ticketId") or ticket_data.get("ticket_id") or "").strip()
    if raw:
      return canonicalize_ticket_id(raw)
  active_data = _read_json_dict(os.path.join(state_dir, "active_target.json"))
  if active_data:
    raw = str(active_data.get("ticketId") or "").strip()
    if raw:
      return canonicalize_ticket_id(raw)
  return ""


def _list_critic_review_files(state_dir: str) -> List[Tuple[int, str]]:
  """Returns sorted ``(round_num, full_path)`` pairs for critic review JSON cards."""
  if not os.path.isdir(state_dir):
    return []
  rounds: List[Tuple[int, str]] = []
  for fname in os.listdir(state_dir):
    match = _ROUND_REVIEW_RE.match(fname)
    if match:
      rounds.append((int(match.group(1)), os.path.join(state_dir, fname)))
  if rounds:
    rounds.sort(key=lambda item: item[0])
    return rounds
  fallback = os.path.join(state_dir, "40_critic_review.json")
  if os.path.isfile(fallback):
    data = _read_json_dict(fallback)
    raw_round = data.get("round", 1) if isinstance(data, dict) else 1
    round_num = (
        raw_round
        if isinstance(raw_round, int) and not isinstance(raw_round, bool) and raw_round >= 1
        else 1
    )
    return [(round_num, fallback)]
  return []


@dataclass(frozen=True)
class RegretSignal:
  """Immutable objective regret signal extracted from Target 30..70 state artifacts.

  Attributes:
    source: State artifact filename or subsystem that produced the signal.
    signal_type: Canonical category (``critic_blocker``,
      ``retracted_premise_bounce``, ``bot_triage_accept``, ``ci_failure``, or
      ``tdd_forensic_anomaly``).
    summary: Concise description of the observed defect or anomaly.
    location: Optional code file path or line reference.
    wound: Optional extracted failure wound description.
    trap: Optional extracted false-assumption trap.
    diagnostic_invariant: Optional invariant or check that prevents recurrence.
    missed_by_local_critic: Optional Target 70 rationale explaining why Target 40
      missed an accepted PR defect.
  """

  source: str
  signal_type: str
  summary: str
  location: str = ""
  wound: str = ""
  trap: str = ""
  diagnostic_invariant: str = ""
  missed_by_local_critic: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this regret signal into a JSON-ready dictionary.

    Returns:
      Dictionary containing canonical regret signal fields.
    """
    out: Dict[str, Any] = {
        "source": self.source,
        "signalType": self.signal_type,
        "summary": self.summary,
    }
    if self.location:
      out["location"] = self.location
    if self.wound:
      out["wound"] = self.wound
    if self.trap:
      out["trap"] = self.trap
    if self.diagnostic_invariant:
      out["diagnosticInvariant"] = self.diagnostic_invariant
    if self.missed_by_local_critic:
      out["missedByLocalCritic"] = self.missed_by_local_critic
    return out


@dataclass(frozen=True)
class ExposedScarEntry:
  """Immutable snapshot entry for one scar consulted or triggered during the ticket.

  Attributes:
    scar_id: Canonical synthetic scar identifier.
    source_tier: Storage origin (``core-md``, ``bundled``, ``user``,
      ``project``, or ``custom``).
    exposure_kind: How the scar entered the session (``queried``, ``cited``, or
      ``triggered``).
  """

  scar_id: str
  source_tier: str
  exposure_kind: str

  def to_dict(self) -> Dict[str, str]:
    """Serializes this exposure snapshot entry to a dictionary.

    Returns:
      Dictionary with ``scarId``, ``sourceTier``, and ``exposureKind``.
    """
    return {
        "scarId": self.scar_id,
        "sourceTier": self.source_tier,
        "exposureKind": self.exposure_kind,
    }


@dataclass(frozen=True)
class CloseoutAuditReport:
  """Immutable structured Target 90 regret-signal and exposure audit report.

  Attributes:
    ticket_id: Canonical active ticket identifier.
    regret_signals: Ordered tuple of extracted ``RegretSignal`` instances.
    scars_exposed: Ordered tuple of ``ExposedScarEntry`` snapshots.
    critic_rounds: Number of Target 40 review rounds observed.
    critic_blockers: Total Target 40 blockers observed across rounds.
    bot_findings_accepted: Number of Target 70 ``Accept`` findings.
    retracted_premise_bounces: Count of recorded ``T30 -> T20`` or ``T42 -> T20``
      bounces.
    tdd_forensic_anomalies: Count of forensic log anomalies in ``30_tdd_receipt.json``.
    graduation_prompt: Canonical ``D < N * C`` graduation prompt text.
    session_audit: Optional compact scoped session transcript audit summary
      captured before Target 90 workspace cleanup (GH-419).
  """

  ticket_id: str
  regret_signals: Tuple[RegretSignal, ...]
  scars_exposed: Tuple[ExposedScarEntry, ...]
  critic_rounds: int
  critic_blockers: int
  bot_findings_accepted: int
  retracted_premise_bounces: int
  tdd_forensic_anomalies: int
  graduation_prompt: str = _DEFAULT_GRADUATION_QUESTION
  session_audit: Optional[Dict[str, Any]] = None

  @property
  def regret_signal_count(self) -> int:
    """Returns the total count of extracted objective regret signals.

    Returns:
      Integer count of items in ``regret_signals``.
    """
    return len(self.regret_signals)

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this audit report into a JSON-ready dictionary.

    Returns:
      Dictionary with ticket metadata, regret candidates, exposed scars,
      friction counts, graduation prompt, Tri-Axis descriptions, and optional
      scoped session transcript audit summary.
    """
    return {
        "ticketId": self.ticket_id,
        "regretSignalCount": self.regret_signal_count,
        "candidates": [sig.to_dict() for sig in self.regret_signals],
        "scarsExposed": [entry.to_dict() for entry in self.scars_exposed],
        "criticRounds": self.critic_rounds,
        "criticBlockers": self.critic_blockers,
        "botFindingsAccepted": self.bot_findings_accepted,
        "retractedPremiseBounces": self.retracted_premise_bounces,
        "tddForensicAnomalies": self.tdd_forensic_anomalies,
        "graduationPrompt": self.graduation_prompt,
        "triAxisOptions": dict(TRI_AXIS_DESCRIPTIONS),
        "plainLanguageOptions": {
            key: dict(val) for key, val in PLAIN_LANGUAGE_TRI_AXIS.items()
        },
        "askQuestionSpec": build_target90_ask_question_spec(self),
        "nextRequiredAction": build_target90_next_required_action(self),
        "sessionAudit": (
            dict(self.session_audit)
            if isinstance(self.session_audit, dict)
            else None
        ),
        "humanBriefingTemplate": render_target90_briefing(self),
    }


def _concise_signal_detail(sig: RegretSignal, max_chars: int = 120) -> str:
  """Returns a single-line plain-English summary snippet for one caught issue."""
  raw = (sig.wound or sig.summary or "").strip()
  collapsed = " ".join(raw.split()).rstrip(".")
  if len(collapsed) <= max_chars:
    return collapsed
  return collapsed[: max_chars - 3].rstrip() + "..."


def build_target90_ask_question_spec(
    report: CloseoutAuditReport,
) -> List[Dict[str, Any]]:
  """Builds copy-ready per-candidate ``ask_question`` items for Target 90 triage.

  Produces exactly one structured question per caught issue (``1..N``) using
  the plain-English ``PLAIN_LANGUAGE_TRI_AXIS`` option labels, or an empty
  list when ``report.regret_signal_count == 0`` (GH-414).

  Args:
    report: Structured ``CloseoutAuditReport`` produced by
      ``audit_target90_state()``.

  Returns:
    List of ``ask_question`` question dictionaries ready for ``questions=...``.
  """
  count = report.regret_signal_count
  if count == 0:
    return []

  options = [PLAIN_LANGUAGE_TRI_AXIS[axis]["label"] for axis in VALID_TRI_AXIS]
  spec: List[Dict[str, Any]] = []
  for idx, sig in enumerate(report.regret_signals, start=1):
    label = _SIGNAL_TYPE_PLAIN_LABELS.get(sig.signal_type, "Caught issue")
    loc_part = f" ({sig.location})" if sig.location else ""
    detail = _concise_signal_detail(sig)
    detail_part = f": {detail}" if detail else ""
    question = (
        f"Item {idx} of {count}: {label}{loc_part}{detail_part}. "
        "How should we classify this issue?"
    )
    spec.append(
        {
            "question": question,
            "options": list(options),
            "is_multi_select": False,
        }
    )
  return spec


def build_target90_next_required_action(report: CloseoutAuditReport) -> str:
  """Builds the deterministic next-step instruction for Target 90 closeout.

  Args:
    report: Structured ``CloseoutAuditReport`` produced by
      ``audit_target90_state()``.

  Returns:
    Concise directive instructing the agent how to complete Target 90 triage
    and closeout in compliance with SCAR-HCI-08 (GH-414).
  """
  count = report.regret_signal_count
  if count == 0:
    return (
        "Zero caught issues were detected. Run "
        "'python3 scripts/scar_miner.py closeout --workspace . --no-scars "
        "--reason \"<concise reason>\"' to seal 90_scar_mining_receipt.json."
    )
  noun = "issue" if count == 1 else "issues"
  return (
      f"Detected {count} caught {noun}. "
      "Step 2a (Class 2 picker): Print humanBriefingTemplate and file:// links in PLANNER_RESPONSE content. "
      f"Call ask_question(questions=askQuestionSpec) on that step with all {count} question(s). "
      "Step 2b (Class 1 draft review): Print full axis1 scar drafts in plain chat. "
      "Stop (tool_calls: []) for operator review before saving. "
      f"Then run 'python3 scripts/scar_miner.py closeout' covering items 1..{count}."
  )


def _append_session_audit_briefing_lines(
    lines: List[str], session_audit: Optional[Dict[str, Any]]
) -> None:
  """Appends a plain-English session transcript audit section when available."""
  if not isinstance(session_audit, dict):
    return
  total_calls = int(session_audit.get("total_calls", 0))
  hit_calls = int(session_audit.get("hit_calls", 0))
  zero_hit_calls = int(session_audit.get("zero_hit_calls", 0))
  hit_rate_pct = float(session_audit.get("hit_rate", 0.0)) * 100.0

  lines.extend(
      [
          "",
          "## Session Audit Summary",
          "",
          (
              f"- **Lesson queries**: {total_calls} total "
              f"({hit_calls} hit, {zero_hit_calls} zero-hit, {hit_rate_pct:.1f}% hit rate)"
          ),
      ]
  )
  comp = session_audit.get("citation_comparison")
  if isinstance(comp, dict):
    both = ", ".join(comp.get("returned_and_cited") or ()) or "(none)"
    ret_only = ", ".join(comp.get("returned_not_cited") or ()) or "(none)"
    cited_only = ", ".join(comp.get("cited_not_returned") or ()) or "(none)"
    lines.append(f"- **Returned and cited**: {both}")
    lines.append(f"- **Returned but not cited**: {ret_only}")
    lines.append(f"- **Cited but not returned**: {cited_only}")

  fr = session_audit.get("flight_recorder")
  if isinstance(fr, dict):
    denials = int(fr.get("pre_tool_denials", 0))
    retries = int(fr.get("repeated_tool_retries", 0))
    compactions = int(fr.get("compaction_events", 0))
    lines.append(f"- **PreToolUse hook denials**: {denials}")
    lines.append(f"- **Repeated tool retries**: {retries}")
    lines.append(f"- **Context compactions**: {compactions}")


def render_target90_briefing(report: CloseoutAuditReport) -> str:
  """Render a plain-English Target 90 review briefing for chat before ``ask_question``.

  Explains each issue caught during code review, testing, or CI one item at a
  time without unexplained jargon, and includes a plain-English glossary of
  closeout choices (GH-394).

  Args:
    report: Structured ``CloseoutAuditReport`` produced by
      ``audit_target90_state()``.

  Returns:
    Formatted plain-English Markdown briefing ready to present in chat.
  """
  ticket_label = report.ticket_id or "this ticket"
  lines: List[str] = [
      f"# End-of-Ticket Lessons Review: {ticket_label}",
      "",
      (
          "Before finishing this ticket, we review issues caught during code "
          "review, testing, or CI. You can decide whether each issue is already "
          "prevented by an automated check or should be saved as a short "
          "reusable lesson (called a scar) for future tickets."
      ),
  ]

  if report.regret_signal_count == 0:
    lines.extend(
        [
            "",
            (
                "Zero issues were caught during code review, testing, or CI on "
                f"{ticket_label}. No new saved lessons are needed."
            ),
        ]
    )
    _append_session_audit_briefing_lines(lines, report.session_audit)
    return "\n".join(lines) + "\n"

  count = report.regret_signal_count
  noun = "issue" if count == 1 else "issues"
  lines.extend(
      [
          "",
          f"## Issues Caught on This Ticket ({count} {noun})",
          "",
      ]
  )
  for idx, sig in enumerate(report.regret_signals, start=1):
    label = _SIGNAL_TYPE_PLAIN_LABELS.get(sig.signal_type, "Caught issue")
    lines.append(f"### {idx}. {label}")
    lines.append(f"- **Source**: `{sig.source}`")
    if sig.location:
      lines.append(f"- **Location**: `{sig.location}`")
    what_happened = sig.wound or sig.summary
    lines.append(f"- **What happened**: {what_happened}")
    if sig.trap:
      lines.append(f"- **Why it happened**: {sig.trap}")
    if sig.diagnostic_invariant:
      lines.append(f"- **Safeguard or fix**: {sig.diagnostic_invariant}")
    if sig.missed_by_local_critic:
      lines.append(f"- **Why local review missed it**: {sig.missed_by_local_critic}")
    lines.append("")

  lines.extend(
      [
          "## What Your Choices Mean",
          "",
      ]
  )
  for axis_key in VALID_TRI_AXIS:
    info = PLAIN_LANGUAGE_TRI_AXIS[axis_key]
    lines.append(f"- **{info['label']}** (`{axis_key}`): {info['summary']}")

  lines.extend(
      [
          "",
          "## Automated Check vs. Written Reminder",
          "",
          (
              "An automated test, linter, or code guard is better than a "
              "written reminder whenever the one-time effort pays off across "
              "future tickets. Save a written lesson only when an automated "
              "check is not practical."
          ),
          "",
          "## Next Step",
          "",
          (
              "Review each numbered item above and choose whether to save a "
              "reusable lesson, rely on an automated check, or dismiss it."
          ),
      ]
  )
  _append_session_audit_briefing_lines(lines, report.session_audit)
  return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class ScarMiningReceipt:
  """Immutable versioned receipt persisted to ``90_scar_mining_receipt.json``.

  Attributes:
    schema_version: Integer schema version (currently ``1``).
    ticket_id: Canonical ticket identifier bound to this closeout.
    disposition: Closeout outcome (``no_scars``, ``saved``, ``graduated``, or
      ``dismissed``).
    reason: Concise explanation of the closeout decision.
    regret_signal_count: Number of objective regret signals present at audit.
    axis_triage: Tuple of Tri-Axis classification records.
    saved_scar_ids: Tuple of scar IDs saved during Target 90.
    graduated_scar_ids: Tuple of scar IDs graduated during Target 90.
    scars_exposed: Tuple of serialized ``ExposedScarEntry`` dictionaries.
    critic_rounds: Observed Target 40 review round count.
    critic_blockers: Observed Target 40 blocker count.
    bot_findings_accepted: Observed Target 70 ``Accept`` finding count.
    retracted_premise_bounces: Observed ``RETRACTED_PREMISE`` bounce count.
    tdd_forensic_anomalies: Observed TDD receipt forensic anomaly count.
    sealed_at: UTC ISO-8601 timestamp when the receipt was sealed.
    session_audit: Optional scoped session transcript audit summary (GH-419).
  """

  schema_version: int
  ticket_id: str
  disposition: str
  reason: str
  regret_signal_count: int
  axis_triage: Tuple[Dict[str, Any], ...] = ()
  saved_scar_ids: Tuple[str, ...] = ()
  graduated_scar_ids: Tuple[str, ...] = ()
  scars_exposed: Tuple[Dict[str, str], ...] = ()
  critic_rounds: int = 0
  critic_blockers: int = 0
  bot_findings_accepted: int = 0
  retracted_premise_bounces: int = 0
  tdd_forensic_anomalies: int = 0
  sealed_at: str = ""
  session_audit: Optional[Dict[str, Any]] = None

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this receipt into a canonical JSON-ready dictionary.

    Returns:
      Dictionary matching ``90_scar_mining_receipt.json`` schema version 1.
    """
    payload: Dict[str, Any] = {
        "schemaVersion": self.schema_version,
        "ticketId": self.ticket_id,
        "disposition": self.disposition,
        "reason": self.reason,
        "regretSignalCount": self.regret_signal_count,
        "axisTriage": [dict(item) for item in self.axis_triage],
        "savedScarIds": list(self.saved_scar_ids),
        "graduatedScarIds": list(self.graduated_scar_ids),
        "scarsExposed": [dict(item) for item in self.scars_exposed],
        "criticRounds": self.critic_rounds,
        "criticBlockers": self.critic_blockers,
        "botFindingsAccepted": self.bot_findings_accepted,
        "retractedPremiseBounces": self.retracted_premise_bounces,
        "tddForensicAnomalies": self.tdd_forensic_anomalies,
        "sealedAt": self.sealed_at,
    }
    if isinstance(self.session_audit, dict):
      payload["sessionAudit"] = dict(self.session_audit)
    return payload

  @classmethod
  def from_dict(cls, data: Dict[str, Any]) -> "ScarMiningReceipt":
    """Deserializes a receipt dictionary while tolerating unknown keys (SCAR-WIRE-0001).

    Args:
      data: Parsed JSON dictionary loaded from ``90_scar_mining_receipt.json``.

    Returns:
      Immutable ``ScarMiningReceipt`` instance.

    Raises:
      TypeError: If ``data`` is not a dictionary.
    """
    if not isinstance(data, dict):
      raise TypeError("ScarMiningReceipt.from_dict expects a JSON object.")

    def _int_field(key: str, default: int = 0) -> int:
      val = data.get(key, default)
      if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
        return val
      return default

    raw_axis = data.get("axisTriage")
    axis_items: List[Dict[str, Any]] = []
    if isinstance(raw_axis, list):
      for item in raw_axis:
        if isinstance(item, dict):
          parsed_item: Dict[str, Any] = {}
          for k, v in item.items():
            if v is None:
              continue
            key_s = str(k)
            if (
                key_s == "candidateIndex"
                and isinstance(v, int)
                and not isinstance(v, bool)
            ):
              parsed_item[key_s] = v
            else:
              parsed_item[key_s] = str(v)
          axis_items.append(parsed_item)

    raw_exposed = data.get("scarsExposed")
    exposed_items: List[Dict[str, str]] = []
    if isinstance(raw_exposed, list):
      for item in raw_exposed:
        if isinstance(item, dict):
          exposed_items.append(
              {str(k): str(v) for k, v in item.items() if v is not None}
          )

    def _str_tuple(key: str) -> Tuple[str, ...]:
      raw = data.get(key)
      if not isinstance(raw, list):
        return ()
      return tuple(str(x).strip() for x in raw if isinstance(x, str) and x.strip())

    raw_ver = data.get("schemaVersion", 0)
    schema_version = (
        raw_ver
        if isinstance(raw_ver, int) and not isinstance(raw_ver, bool)
        else 0
    )

    raw_session_audit = data.get("sessionAudit")
    session_audit = (
        dict(raw_session_audit) if isinstance(raw_session_audit, dict) else None
    )

    return cls(
        schema_version=schema_version,
        ticket_id=str(data.get("ticketId") or "").strip(),
        disposition=str(data.get("disposition") or "").strip(),
        reason=str(data.get("reason") or "").strip(),
        regret_signal_count=_int_field("regretSignalCount"),
        axis_triage=tuple(axis_items),
        saved_scar_ids=_str_tuple("savedScarIds"),
        graduated_scar_ids=_str_tuple("graduatedScarIds"),
        scars_exposed=tuple(exposed_items),
        critic_rounds=_int_field("criticRounds"),
        critic_blockers=_int_field("criticBlockers"),
        bot_findings_accepted=_int_field("botFindingsAccepted"),
        retracted_premise_bounces=_int_field("retractedPremiseBounces"),
        tdd_forensic_anomalies=_int_field("tddForensicAnomalies"),
        sealed_at=str(data.get("sealedAt") or "").strip(),
        session_audit=session_audit,
    )


def _extract_exposed_scars(
    state_dir: str, transcript_path: str = ""
) -> Tuple[ExposedScarEntry, ...]:
  """Collects exposed SQLite scar IDs and cited or triggered Tier 1a scar IDs."""
  by_id: Dict[str, ExposedScarEntry] = {}

  loaded_data = _read_json_dict(os.path.join(state_dir, "loaded_scars.json"))
  if loaded_data and isinstance(loaded_data.get("loadedIds"), list):
    for raw_id in loaded_data["loadedIds"]:
      scar_id = str(raw_id or "").strip().upper()
      if scar_id and scar_id not in by_id:
        by_id[scar_id] = ExposedScarEntry(
            scar_id=scar_id,
            source_tier=_classify_sql_scar_tier(scar_id),
            exposure_kind="queried",
        )

  # Collect cited Tier 1a core process scars from structured stage reports
  cited_ids: List[str] = []
  arch_data = _read_json_dict(
      os.path.join(state_dir, "15_archaeology_receipt.json")
  )
  if arch_data and isinstance(arch_data.get("applicable_scars"), list):
    for item in arch_data["applicable_scars"]:
      if isinstance(item, dict) and isinstance(item.get("id"), str):
        cited_ids.append(item["id"].strip().upper())

  tdd_data = _read_json_dict(os.path.join(state_dir, "30_tdd_report.json"))
  if tdd_data and isinstance(tdd_data.get("applied_scars"), list):
    for raw_id in tdd_data["applied_scars"]:
      if isinstance(raw_id, str) and raw_id.strip():
        cited_ids.append(raw_id.strip().upper())

  for _, review_path in _list_critic_review_files(state_dir):
    rev_data = _read_json_dict(review_path)
    if rev_data:
      blob = json.dumps(rev_data)
      for match in _CORE_PROCESS_SCAR_RE.findall(blob):
        cited_ids.append(match.upper())

  for scar_id in cited_ids:
    if scar_id in by_id:
      continue
    if _CORE_PROCESS_SCAR_RE.fullmatch(scar_id):
      by_id[scar_id] = ExposedScarEntry(
          scar_id=scar_id,
          source_tier="core-md",
          exposure_kind="cited",
      )

  # Collect triggered Tier 1a scars from tool-result denial steps in transcript
  if transcript_path and os.path.isfile(transcript_path):
    from lib.guards.turn_boundary import load_transcript_steps
    from lib.transcript_audit import (
        _EXECUTED_COMMAND_PREFIXES,
        _HOOK_DENIAL_PREFIXES,
        _strip_transcript_response_headers,
    )

    for step in load_transcript_steps(transcript_path):
      if not isinstance(step, dict):
        continue
      if str(step.get("type") or "").strip() not in ("GENERIC", "TOOL_RESULT"):
        continue
      content = str(step.get("content") or "")
      body = _strip_transcript_response_headers(content)
      if not body:
        continue
      lower_body = body.lower()
      if lower_body.startswith(_EXECUTED_COMMAND_PREFIXES):
        continue
      is_denial = (
          body.startswith("BLOCKED:")
          or lower_body.startswith(_HOOK_DENIAL_PREFIXES)
          or '"decision": "deny"' in body
          or ("[SCAR-ID:" in body and "TRIGGER (THIS):" in body)
      )
      if not is_denial:
        continue
      triggered_ids = [m.upper() for m in _CORE_PROCESS_SCAR_RE.findall(content)]
      triggered_ids.extend(
          f"SCAR-{m.upper()}" for m in _REFLEX_SHORT_SCAR_RE.findall(content)
      )
      for norm in triggered_ids:
        if norm not in by_id:
          by_id[norm] = ExposedScarEntry(
              scar_id=norm,
              source_tier="core-md",
              exposure_kind="triggered",
          )

  return tuple(by_id[k] for k in sorted(by_id))


def audit_target90_state(
    state_dir: str,
    workspace_dir: Optional[str] = None,
    transcript_path: str = "",
) -> CloseoutAuditReport:
  """Audits ``.workflow/state/`` for objective regret signals and exposed scars.

  Args:
    state_dir: Path to the active ``.workflow/state`` directory.
    workspace_dir: Optional repository root directory (unused when ``state_dir``
      is explicit, retained for symmetrical caller contracts).
    transcript_path: Optional session transcript JSONL path for triggered hook
      scar extraction.

  Returns:
    Immutable ``CloseoutAuditReport`` summarizing regret signals and exposures.
  """
  del workspace_dir
  ticket_id = _detect_ticket_id(state_dir)
  signals: List[RegretSignal] = []

  # 1. Target 40 critic blockers across all rounds
  review_files = _list_critic_review_files(state_dir)
  critic_rounds = len(review_files)
  critic_blockers = 0
  for round_num, rev_path in review_files:
    rev_data = _read_json_dict(rev_path)
    if not rev_data:
      continue
    raw_blockers = rev_data.get("blockers")
    if isinstance(raw_blockers, list):
      for blk in raw_blockers:
        if not isinstance(blk, dict):
          continue
        critic_blockers += 1
        blk_id = str(blk.get("id") or f"round{round_num}").strip()
        pillar = str(blk.get("pillar") or "").strip()
        wound = str(blk.get("wound") or "").strip()
        trap = str(blk.get("trap") or "").strip()
        invariant = str(blk.get("diagnostic_invariant") or "").strip()
        location = str(blk.get("location") or "").strip()
        summary = (
            f"Round {round_num} blocker {blk_id}"
            + (f" ({pillar})" if pillar else "")
            + (f": {wound}" if wound else "")
        )
        signals.append(
            RegretSignal(
                source=os.path.basename(rev_path),
                signal_type="critic_blocker",
                summary=summary,
                location=location,
                wound=wound,
                trap=trap,
                diagnostic_invariant=invariant,
            )
        )

  # 2. Recorded RETRACTED_PREMISE bounces in active_target.json
  active_data = _read_json_dict(os.path.join(state_dir, "active_target.json"))
  raw_bounces = (
      active_data.get("retractedPremiseBounces", 0)
      if isinstance(active_data, dict)
      else 0
  )
  retracted_bounces = (
      raw_bounces
      if isinstance(raw_bounces, int)
      and not isinstance(raw_bounces, bool)
      and raw_bounces > 0
      else 0
  )
  if retracted_bounces > 0:
    signals.append(
        RegretSignal(
            source="active_target.json",
            signal_type="retracted_premise_bounce",
            summary=(
                f"Session recorded {retracted_bounces} RETRACTED_PREMISE "
                "plan bounce(s) (T30 -> T20 or T42 -> T20)."
            ),
        )
    )

  # 3. Target 70 CI failures and Accept findings (including missed_by_local_critic)
  bot_findings_accepted = 0
  bot_data = _read_json_dict(os.path.join(state_dir, "70_bot_triage.json"))
  if bot_data:
    ci_status = str(bot_data.get("ci_status") or "").strip().upper()
    if ci_status == "FAILING":
      signals.append(
          RegretSignal(
              source="70_bot_triage.json",
              signal_type="ci_failure",
              summary="Target 70 recorded CI status FAILING.",
          )
      )
    raw_checks = bot_data.get("checks")
    if isinstance(raw_checks, list):
      for chk in raw_checks:
        if not isinstance(chk, dict):
          continue
        chk_status = str(chk.get("status") or "").strip().upper()
        if chk_status in _FAILING_CHECK_STATUSES:
          chk_name = str(chk.get("name") or "check").strip()
          chk_details = str(chk.get("details") or "").strip()
          signals.append(
              RegretSignal(
                  source="70_bot_triage.json",
                  signal_type="ci_failure",
                  summary=f"CI check '{chk_name}' reported {chk_status}"
                  + (f": {chk_details}" if chk_details else ""),
              )
          )
    raw_findings = bot_data.get("findings")
    if isinstance(raw_findings, list):
      for finding in raw_findings:
        if not isinstance(finding, dict):
          continue
        action = str(finding.get("action") or "").strip()
        if action != "Accept":
          continue
        bot_findings_accepted += 1
        signals.append(
            RegretSignal(
                source="70_bot_triage.json",
                signal_type="bot_triage_accept",
                summary=str(finding.get("summary") or "Accepted PR finding").strip(),
                location=str(finding.get("location") or "").strip(),
                wound=str(finding.get("summary") or "").strip(),
                diagnostic_invariant=str(finding.get("rationale") or "").strip(),
                missed_by_local_critic=str(
                    finding.get("missed_by_local_critic") or ""
                ).strip(),
            )
        )

  # 4. Forensic anomalies in 30_tdd_receipt.json
  tdd_anomalies = 0
  tdd_receipt = _read_json_dict(os.path.join(state_dir, "30_tdd_receipt.json"))
  if tdd_receipt and isinstance(tdd_receipt.get("forensic_log"), list):
    for entry in tdd_receipt["forensic_log"]:
      tdd_anomalies += 1
      if isinstance(entry, dict):
        event = str(entry.get("event") or entry.get("code") or "anomaly").strip()
        detail = str(entry.get("detail") or entry.get("reason") or "").strip()
        desc = f"{event}: {detail}" if detail else event
      else:
        desc = str(entry).strip() or "forensic anomaly"
      signals.append(
          RegretSignal(
              source="30_tdd_receipt.json",
              signal_type="tdd_forensic_anomaly",
              summary=f"TDD receipt forensic anomaly: {desc}",
          )
      )

  from lib.transcript_audit import (
      audit_active_session,
      build_session_audit_summary,
      resolve_active_session_transcript,
  )

  eff_transcript = resolve_active_session_transcript(
      state_dir, explicit_path=transcript_path
  )
  scars_exposed = _extract_exposed_scars(
      state_dir, transcript_path=eff_transcript
  )
  session_audit: Optional[Dict[str, Any]] = None
  if eff_transcript:
    session_report = audit_active_session(
        state_dir, transcript_path=eff_transcript
    )
    if session_report is not None:
      session_audit = build_session_audit_summary(
          session_report, include_path=True
      )
  try:
    from lib.scars.schema import GRADUATION_CROSSOVER_QUESTION

    grad_prompt = GRADUATION_CROSSOVER_QUESTION
  except ImportError:
    grad_prompt = _DEFAULT_GRADUATION_QUESTION

  return CloseoutAuditReport(
      ticket_id=ticket_id,
      regret_signals=tuple(signals),
      scars_exposed=scars_exposed,
      critic_rounds=critic_rounds,
      critic_blockers=critic_blockers,
      bot_findings_accepted=bot_findings_accepted,
      retracted_premise_bounces=retracted_bounces,
      tdd_forensic_anomalies=tdd_anomalies,
      graduation_prompt=grad_prompt,
      session_audit=session_audit,
  )


def _format_t90_triage_reflex(
    violation_code: str, trigger: str, rejected: str, reflex: str
) -> str:
  """Formats a SCAR-HCI-08 Vector 4 Reflex message for Target 90 triage failures."""
  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-HCI-08",
      violation_code=violation_code,
      trigger=trigger,
      rejected=rejected,
      reflex=reflex,
  )
  return buf.getvalue().strip()


def verify_human_dismissal_turn(
    transcript_path: str,
    state_dir: Optional[str] = None,
    expected_question_count: int = 1,
) -> Tuple[bool, str]:
  """Verifies post-T90 human confirmation and 1-to-1 ``ask_question`` coverage.

  Reuses ``summarize_completed_ask_question_steps()`` in
  ``lib/guards/turn_boundary.py`` to count answered post-T90 lesson-triage
  ``ask_question`` items (excluding both SemVer release prompts and Step 2b
  non-triage pickers for storage-tier, config-scope, and upstream-sharing).
  When lesson-triage ``ask_question`` is used, rejects collapsed prompts
  answering fewer than ``expected_question_count`` items with a
  ``SCAR-HCI-08`` Vector 4 Reflex. Preserves Class 1 plain-chat human replies
  when no lesson-triage ``ask_question`` completed (GH-414).

  Args:
    transcript_path: Active session transcript JSONL path (or empty string to
      fall back to ``gate_entry.json``).
    state_dir: Optional ``.workflow/state`` directory containing ``gate_entry.json``.
    expected_question_count: Minimum number of answered Target 90 lesson-triage
      questions required when ``ask_question`` is used (default ``1``).

  Returns:
    Tuple ``(verified, reason)`` where ``verified`` is True when human
    confirmation satisfies coverage or no transcript file is configured.
  """
  from lib.guards.turn_boundary import (
      load_transcript_steps,
      read_gate_entry,
      summarize_completed_ask_question_steps,
  )

  entry = read_gate_entry(state_dir) if state_dir else None
  eff_transcript = transcript_path or (
      str(entry.get("transcriptPath") or "") if entry else ""
  )
  if (
      not eff_transcript
      or not isinstance(eff_transcript, str)
      or not os.path.isfile(eff_transcript)
  ):
    return True, ""

  steps = load_transcript_steps(eff_transcript)
  entry_step_idx = -1
  if entry and entry.get("gate") == "T90":
    raw_idx = entry.get("entryStepIndex")
    if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and raw_idx >= 0:
      entry_step_idx = raw_idx

  required_count = max(1, int(expected_question_count))
  summary = summarize_completed_ask_question_steps(steps, entry_step_idx)
  completed_calls = summary["completedCalls"]
  answered_questions = summary["answeredQuestions"]

  if completed_calls > 0:
    if answered_questions >= required_count:
      return True, ""
    shortfall = required_count - answered_questions
    return (
        False,
        _format_t90_triage_reflex(
            violation_code="TARGET90_TRIAGE_COVERAGE_SHORTFALL",
            trigger=(
                f"Target 90 ask_question triage answered {answered_questions} of "
                f"{required_count} caught issue(s) (shortfall: {shortfall})."
            ),
            rejected=(
                "Collapsing multiple Target 90 caught issues into fewer "
                "ask_question prompts than regretSignalCount."
            ),
            reflex=(
                "Run 'python3 scripts/scar_miner.py audit --workspace .', print "
                "humanBriefingTemplate in content on the PLANNER_RESPONSE step "
                "calling ask_question(questions=askQuestionSpec) with all "
                f"{required_count} per-candidate question(s), then re-run "
                "'python3 scripts/scar_miner.py closeout' with 1-to-1 candidate "
                "dispositions."
            ),
        ),
    )

  if summary["hasPlainHumanReply"]:
    return True, ""

  return (
      False,
      _format_t90_triage_reflex(
          violation_code="TARGET90_DISMISSAL_CONFIRMATION_REQUIRED",
          trigger=(
              "Dismissing Target 90 caught issues requires explicit post-T90 "
              "human confirmation via ask_question or a plain-chat USER_INPUT "
              "turn in transcriptPath."
          ),
          rejected=(
              "Dismissing Target 90 caught issues without human confirmation "
              "or after a denied ask_question call."
          ),
          reflex=(
              "Run 'python3 scripts/scar_miner.py audit --workspace .', print "
              "humanBriefingTemplate in content on the PLANNER_RESPONSE step "
              "calling ask_question(questions=askQuestionSpec) (or print "
              "humanBriefingTemplate with tool_calls: [] for a plain-chat "
              "human reply), then re-run 'python3 scripts/scar_miner.py closeout'."
          ),
      ),
  )


class Target90CloseoutStore:
  """Atomic persistence repository for ``.workflow/state/90_scar_mining_receipt.json``."""

  def __init__(self, state_dir: str) -> None:
    """Initializes a closeout receipt store rooted at ``state_dir``.

    Args:
      state_dir: Path to ``.workflow/state``.
    """
    self.state_dir = state_dir
    self.path = os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME)

  def load(self) -> Optional[ScarMiningReceipt]:
    """Loads ``90_scar_mining_receipt.json`` if present and valid JSON.

    Returns:
      Parsed ``ScarMiningReceipt`` instance, or None when absent or unreadable.
    """
    data = _read_json_dict(self.path)
    if data is None:
      return None
    try:
      return ScarMiningReceipt.from_dict(data)
    except (TypeError, ValueError):
      return None

  def save(self, receipt: ScarMiningReceipt) -> str:
    """Atomically writes ``receipt`` to ``90_scar_mining_receipt.json``.

    Args:
      receipt: Validated ``ScarMiningReceipt`` instance.

    Returns:
      Absolute path to the written receipt JSON file.
    """
    content = json.dumps(receipt.to_dict(), indent=2, sort_keys=False) + "\n"
    return atomic_write_text(self.path, content)


def parse_candidate_disposition_spec(raw: str) -> Dict[str, Any]:
  """Parses one CLI ``--candidate`` spec ``<index>:<disposition>:<axis>[:<scar-id>]``.

  Args:
    raw: Raw colon-delimited candidate specification string.

  Returns:
    Normalized dictionary with ``candidateIndex``, ``disposition``, ``axis``,
    and optional ``scarId``.

  Raises:
    CloseoutValidationError: If the specification syntax, index, disposition,
      axis, or required scar ID is invalid.
  """
  if not isinstance(raw, str) or not raw.strip():
    raise CloseoutValidationError(
        "Empty --candidate specification. Expected '<index>:<disposition>:<axis>[:<scar-id>]'."
    )
  parts = [part.strip() for part in raw.strip().split(":")]
  if len(parts) not in (3, 4):
    raise CloseoutValidationError(
        f"Invalid --candidate value '{raw}'. Expected "
        "'<index>:<disposition>:<axis>[:<scar-id>]'."
    )
  raw_idx, raw_disp, raw_axis = parts[0], parts[1], parts[2]
  raw_scar_id = parts[3] if len(parts) == 4 else ""

  if not raw_idx.isascii() or not raw_idx.isdigit() or int(raw_idx) < 1:
    raise CloseoutValidationError(
        f"Invalid candidate index '{raw_idx}' in '--candidate {raw}'. "
        "Expected a positive ASCII integer starting at 1."
    )
  disp = raw_disp.lower()
  if disp not in VALID_CANDIDATE_DISPOSITIONS:
    raise CloseoutValidationError(
        f"Invalid candidate disposition '{raw_disp}' in '--candidate {raw}'. "
        f"Expected one of: {', '.join(VALID_CANDIDATE_DISPOSITIONS)}."
    )
  axis = raw_axis.lower()
  if axis not in VALID_TRI_AXIS:
    raise CloseoutValidationError(
        f"Invalid candidate axis '{raw_axis}' in '--candidate {raw}'. "
        f"Expected one of: {', '.join(VALID_TRI_AXIS)}."
    )
  if disp in ("saved", "graduated") and not raw_scar_id:
    raise CloseoutValidationError(
        f"Candidate {raw_idx} with disposition='{disp}' requires a non-empty "
        f"scarId in '--candidate {raw}'."
    )
  if disp == "dismissed" and raw_scar_id:
    raise CloseoutValidationError(
        f"Candidate {raw_idx} with disposition='dismissed' must not specify "
        f"scarId '{raw_scar_id}' in '--candidate {raw}'."
    )
  out: Dict[str, Any] = {
      "candidateIndex": int(raw_idx),
      "disposition": disp,
      "axis": axis,
  }
  if raw_scar_id:
    out["scarId"] = raw_scar_id.upper()
  return out


def load_candidate_triage_json(path: str) -> Tuple[List[Dict[str, Any]], str]:
  """Loads per-candidate triage dispositions from a JSON file.

  Accepts either a top-level JSON array of candidate objects or a JSON object
  containing a ``candidates`` or ``axisTriage`` array and optional ``reason``.

  Args:
    path: Path to the candidate triage JSON file.

  Returns:
    Tuple ``(candidates, default_reason)``.

  Raises:
    CloseoutValidationError: If the file cannot be read or has invalid structure.
  """
  if not isinstance(path, str) or not path.strip():
    raise CloseoutValidationError("--triage-json path must be a non-empty string.")
  if not os.path.isfile(path):
    raise CloseoutValidationError(f"Triage JSON file not found at '{path}'.")
  try:
    with open(path, "r", encoding="utf-8") as fh:
      data = json.load(fh)
  except (OSError, UnicodeDecodeError, ValueError) as exc:
    raise CloseoutValidationError(
        f"Failed to parse triage JSON file '{path}': {exc}"
    ) from exc

  default_reason = ""
  if isinstance(data, list):
    raw_items = data
  elif isinstance(data, dict):
    raw_items = data.get("candidates")
    if raw_items is None:
      raw_items = data.get("axisTriage")
    if not isinstance(raw_items, list):
      raise CloseoutValidationError(
          f"Triage JSON object in '{path}' must contain a 'candidates' or 'axisTriage' list."
      )
    default_reason = str(data.get("reason") or "").strip()
  else:
    raise CloseoutValidationError(
        f"Triage JSON file '{path}' must contain a JSON array or object."
    )

  candidates: List[Dict[str, Any]] = []
  for idx, item in enumerate(raw_items, start=1):
    if not isinstance(item, dict):
      raise CloseoutValidationError(
          f"Triage JSON entry #{idx} in '{path}' must be a JSON object."
      )
    candidates.append(dict(item))
  return candidates, default_reason


def _normalize_candidate_entries(
    candidates: Sequence[Dict[str, Any]],
    expected_count: int,
    default_reason: str,
) -> Tuple[Tuple[Dict[str, Any], ...], Tuple[str, ...], Tuple[str, ...]]:
  """Validates 1-to-1 per-candidate triage entries covering indices ``1..expected_count``."""
  if expected_count <= 0:
    raise CloseoutValidationError(
        "Per-candidate triage entries cannot be supplied when regretSignalCount is 0. "
        "Use --no-scars instead."
    )
  if not candidates:
    raise CloseoutValidationError(
        f"Expected {expected_count} per-candidate triage entries covering 1..{expected_count}, "
        "but received 0."
    )

  by_index: Dict[int, Dict[str, Any]] = {}
  saved_ids: List[str] = []
  grad_ids: List[str] = []

  for pos, raw in enumerate(candidates, start=1):
    if not isinstance(raw, dict):
      raise CloseoutValidationError(
          f"Candidate entry #{pos} must be a dictionary."
      )
    raw_idx = (
        raw["candidateIndex"]
        if "candidateIndex" in raw
        else raw.get("candidate_index")
    )
    if isinstance(raw_idx, bool) or not isinstance(raw_idx, int):
      raise CloseoutValidationError(
          f"Candidate entry #{pos} must have an integer candidateIndex in 1..{expected_count}."
      )
    if raw_idx < 1 or raw_idx > expected_count:
      raise CloseoutValidationError(
          f"Candidate index {raw_idx} is out of range 1..{expected_count}."
      )
    if raw_idx in by_index:
      raise CloseoutValidationError(
          f"Duplicate candidateIndex {raw_idx} in per-candidate triage."
      )

    disp = str(raw.get("disposition") or "").strip().lower()
    if disp not in VALID_CANDIDATE_DISPOSITIONS:
      raise CloseoutValidationError(
          f"Invalid disposition '{raw.get('disposition')}' for candidate {raw_idx}. "
          f"Expected one of: {', '.join(VALID_CANDIDATE_DISPOSITIONS)}."
      )

    axis = str(raw.get("axis") or "").strip().lower()
    if not axis and disp in ("saved", "graduated"):
      axis = "axis1"
    if axis not in VALID_TRI_AXIS:
      raise CloseoutValidationError(
          f"Invalid Tri-Axis value '{raw.get('axis')}' for candidate {raw_idx}. "
          f"Expected one of: {', '.join(VALID_TRI_AXIS)}."
      )

    raw_scar = str(raw.get("scarId") or raw.get("scar_id") or "").strip().upper()
    if disp in ("saved", "graduated") and not raw_scar:
      raise CloseoutValidationError(
          f"Candidate {raw_idx} with disposition='{disp}' requires a non-empty scarId."
      )
    if disp == "dismissed" and raw_scar:
      raise CloseoutValidationError(
          f"Candidate {raw_idx} with disposition='dismissed' must not specify scarId '{raw_scar}'."
      )

    entry_reason = str(raw.get("reason") or default_reason or "").strip()
    if disp == "dismissed" and not entry_reason:
      raise CloseoutValidationError(
          f"Candidate {raw_idx} with disposition='dismissed' requires a non-empty reason."
      )

    normalized: Dict[str, Any] = {
        "candidateIndex": raw_idx,
        "axis": axis,
        "disposition": disp,
        "reason": entry_reason or f"Closed out candidate {raw_idx} with {disp}.",
    }
    if raw_scar:
      normalized["scarId"] = raw_scar
      if disp == "saved" and raw_scar not in saved_ids:
        saved_ids.append(raw_scar)
      elif disp == "graduated" and raw_scar not in grad_ids:
        grad_ids.append(raw_scar)
    by_index[raw_idx] = normalized

  expected_indices = list(range(1, expected_count + 1))
  missing = [idx for idx in expected_indices if idx not in by_index]
  if missing:
    missing_str = ", ".join(str(idx) for idx in missing)
    raise CloseoutValidationError(
        f"Incomplete per-candidate triage: received {len(by_index)} of {expected_count} "
        f"caught issue(s); missing candidate index(es): {missing_str}. "
        "Provide 1-to-1 dispositions covering every item in askQuestionSpec."
    )

  ordered = tuple(by_index[idx] for idx in expected_indices)
  return ordered, tuple(saved_ids), tuple(grad_ids)


def seal_scar_mining_receipt(
    state_dir: str,
    *,
    disposition: str = "",
    reason: str = "",
    axis: str = "",
    saved_scar_ids: Sequence[str] = (),
    graduated_scar_ids: Sequence[str] = (),
    candidates: Optional[Sequence[Dict[str, Any]]] = None,
    ticket_id: str = "",
    transcript_path: str = "",
) -> ScarMiningReceipt:
  """Validates closeout rules, runs Target 90 audit, and seals ``90_scar_mining_receipt.json``.

  Enforces 1-to-1 per-candidate ``axisTriage`` coverage matching
  ``report.regret_signal_count`` for all caught issues (``1..N``), supports
  mixed dispositions via ``candidates``, preserves single-candidate ergonomics
  when ``regret_signal_count == 1``, preserves ``session_audit`` (GH-419), and
  verifies post-T90 human confirmation and ``ask_question`` coverage whenever
  any candidate is dismissed (GH-414).

  Args:
    state_dir: Path to ``.workflow/state``.
    disposition: One of ``no_scars``, ``saved``, ``graduated``, or ``dismissed``.
      May be empty when ``candidates`` is provided so top-level disposition is
      derived automatically.
    reason: Concise explanation for the closeout decision.
    axis: Tri-Axis token (``axis1``, ``axis2``, ``axis3a``, ``axis3b``);
      required for single-candidate ``disposition == "dismissed"``.
    saved_scar_ids: Scar IDs persisted during Target 90 when ``disposition == "saved"``.
    graduated_scar_ids: Scar IDs graduated during Target 90 when
      ``disposition == "graduated"``.
    candidates: Optional sequence of per-candidate triage dictionaries covering
      candidate indices ``1..N`` (required when ``regret_signal_count >= 2``).
    ticket_id: Optional explicit ticket ID override.
    transcript_path: Optional transcript JSONL path for dismissal verification.

  Returns:
    The persisted ``ScarMiningReceipt`` instance.

  Raises:
    CloseoutValidationError: If disposition, Tri-Axis token, reason, or 1-to-1
      per-candidate coverage rules are violated (subclass of ``ValueError``,
      ``exit_code == 2``).
    CloseoutCoverageError: If any dismissed candidate lacks sufficient post-T90
      human confirmation or ``ask_question`` coverage (subclass of
      ``PermissionError``, ``exit_code == 2``).
  """
  clean_disp = str(disposition or "").strip().lower()
  if clean_disp and clean_disp not in VALID_CLOSEOUT_DISPOSITIONS:
    raise CloseoutValidationError(
        f"Invalid closeout disposition '{disposition}'. Expected one of: "
        f"{', '.join(VALID_CLOSEOUT_DISPOSITIONS)}."
    )

  clean_reason = str(reason or "").strip()
  clean_axis = str(axis or "").strip().lower()
  explicit_saved = [
      str(x).strip().upper() for x in saved_scar_ids if str(x).strip()
  ]
  explicit_grad = [
      str(x).strip().upper() for x in graduated_scar_ids if str(x).strip()
  ]

  report = audit_target90_state(state_dir, transcript_path=transcript_path)
  eff_ticket_id = (
      canonicalize_ticket_id(ticket_id) if ticket_id else report.ticket_id
  )

  if clean_axis and clean_axis not in VALID_TRI_AXIS:
    raise CloseoutValidationError(
        f"Invalid Tri-Axis value '{axis}'. Expected one of: "
        f"{', '.join(VALID_TRI_AXIS)}."
    )

  axis_entries: Tuple[Dict[str, Any], ...] = ()
  clean_saved: Tuple[str, ...] = tuple(explicit_saved)
  clean_grad: Tuple[str, ...] = tuple(explicit_grad)

  if candidates is not None:
    if clean_disp == "no_scars":
      raise CloseoutValidationError(
          "Cannot combine --no-scars with per-candidate triage entries."
      )
    axis_entries, cand_saved, cand_grad = _normalize_candidate_entries(
        candidates, report.regret_signal_count, clean_reason
    )
    cand_disps = {entry["disposition"] for entry in axis_entries}
    if not clean_disp:
      if "saved" in cand_disps:
        clean_disp = "saved"
      elif "graduated" in cand_disps:
        clean_disp = "graduated"
      else:
        clean_disp = "dismissed"
    elif clean_disp == "dismissed" and cand_disps != {"dismissed"}:
      raise CloseoutValidationError(
          "Top-level --dismissed cannot be combined with saved or graduated candidates."
      )
    elif clean_disp == "saved" and not cand_saved:
      raise CloseoutValidationError(
          "Closeout with --saved requires at least one saved candidate scarId."
      )
    elif clean_disp == "graduated" and not cand_grad:
      raise CloseoutValidationError(
          "Closeout with --graduated requires at least one graduated candidate scarId."
      )

    extra_saved = [sid for sid in explicit_saved if sid not in cand_saved]
    if extra_saved:
      raise CloseoutValidationError(
          "Explicit saved_scar_ids do not match per-candidate saved entries: "
          f"{', '.join(extra_saved)}."
      )
    extra_grad = [sid for sid in explicit_grad if sid not in cand_grad]
    if extra_grad:
      raise CloseoutValidationError(
          "Explicit graduated_scar_ids do not match per-candidate graduated entries: "
          f"{', '.join(extra_grad)}."
      )
    clean_saved = cand_saved
    clean_grad = cand_grad
  else:
    if not clean_disp:
      raise CloseoutValidationError(
          "Closeout requires a disposition (--no-scars, --saved, --graduated, "
          "--dismissed) or per-candidate triage (--candidate / --triage-json)."
      )
    if clean_disp == "no_scars":
      if report.regret_signal_count > 0:
        raise CloseoutValidationError(
            f"Cannot seal closeout as --no-scars because {report.regret_signal_count} "
            "objective regret signal(s) were detected. Run scar_miner.py audit and "
            "close out with per-candidate dispositions."
        )
      if not clean_reason:
        raise CloseoutValidationError(
            "Closeout with --no-scars requires a non-empty --reason."
        )
    elif report.regret_signal_count >= 2:
      raise CloseoutValidationError(
          f"Detected {report.regret_signal_count} caught issues, which cannot be "
          "collapsed into a single aggregate closeout. Provide 1-to-1 per-candidate "
          "dispositions for items 1.."
          f"{report.regret_signal_count} using repeatable "
          "--candidate <index>:<disposition>:<axis>[:<scar-id>] or --triage-json <path> "
          "matching askQuestionSpec."
      )
    elif clean_disp == "saved":
      if not clean_saved:
        raise CloseoutValidationError(
            "Closeout with --saved requires at least one --scar-id."
        )
      if not clean_axis:
        clean_axis = "axis1"
    elif clean_disp == "graduated":
      if not clean_grad:
        raise CloseoutValidationError(
            "Closeout with --graduated requires at least one --scar-id."
        )
      if not clean_axis:
        clean_axis = "axis1"
    elif clean_disp == "dismissed":
      if not clean_axis:
        raise CloseoutValidationError(
            "Closeout with --dismissed requires --axis "
            f"({', '.join(VALID_TRI_AXIS)})."
        )
      if not clean_reason:
        raise CloseoutValidationError(
            "Closeout with --dismissed requires a non-empty --reason."
        )

    if clean_axis:
      single_entry: Dict[str, Any] = {
          "axis": clean_axis,
          "disposition": clean_disp,
          "reason": clean_reason or f"Closed out with {clean_disp}.",
      }
      if report.regret_signal_count == 1:
        single_entry["candidateIndex"] = 1
      if clean_disp == "saved" and clean_saved:
        single_entry["scarId"] = clean_saved[0]
      elif clean_disp == "graduated" and clean_grad:
        single_entry["scarId"] = clean_grad[0]
      axis_entries = (single_entry,)

  has_dismissed_candidate = clean_disp == "dismissed" or any(
      str(entry.get("disposition") or "").strip().lower() == "dismissed"
      for entry in axis_entries
  )
  if report.regret_signal_count > 0 and has_dismissed_candidate:
    verified, err_msg = verify_human_dismissal_turn(
        transcript_path,
        state_dir=state_dir,
        expected_question_count=report.regret_signal_count,
    )
    if not verified:
      raise CloseoutCoverageError(err_msg)

  sealed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
  receipt = ScarMiningReceipt(
      schema_version=SCAR_MINING_RECEIPT_SCHEMA_VERSION,
      ticket_id=eff_ticket_id,
      disposition=clean_disp,
      reason=clean_reason or f"Closed out via {clean_disp}.",
      regret_signal_count=report.regret_signal_count,
      axis_triage=axis_entries,
      saved_scar_ids=clean_saved,
      graduated_scar_ids=clean_grad,
      scars_exposed=tuple(e.to_dict() for e in report.scars_exposed),
      critic_rounds=report.critic_rounds,
      critic_blockers=report.critic_blockers,
      bot_findings_accepted=report.bot_findings_accepted,
      retracted_premise_bounces=report.retracted_premise_bounces,
      tdd_forensic_anomalies=report.tdd_forensic_anomalies,
      sealed_at=sealed_at,
      session_audit=report.session_audit,
  )
  Target90CloseoutStore(state_dir).save(receipt)
  return receipt


def record_session_audit_in_history(
    history_path: str,
    ticket_id: str,
    session_audit: Optional[Dict[str, Any]],
) -> bool:
  """Atomically attaches path-free ``session_audit`` metrics to a ticket in ``history.json``.

  Args:
    history_path: Path to ``.workflow/history.json``.
    ticket_id: Canonical ticket identifier to match inside the ledger array.
    session_audit: Session audit summary dictionary from ``CloseoutAuditReport``
      or ``ScarMiningReceipt``.

  Returns:
    ``True`` when a matching ticket record was updated and written atomically,
    otherwise ``False``.
  """
  if (
      not history_path
      or not os.path.isfile(history_path)
      or not ticket_id
      or not isinstance(session_audit, dict)
  ):
    return False
  try:
    with open(history_path, "r", encoding="utf-8") as fh:
      entries = json.load(fh)
  except (OSError, UnicodeDecodeError, ValueError, TypeError):
    return False
  if not isinstance(entries, list):
    return False

  target_norm = canonicalize_ticket_id(ticket_id).lower()
  if not target_norm:
    return False

  matched_idx = -1
  for idx, item in enumerate(entries):
    if not isinstance(item, dict):
      continue
    entry_norm = canonicalize_ticket_id(str(item.get("id") or "")).lower()
    if entry_norm == target_norm:
      matched_idx = idx

  if matched_idx < 0:
    return False

  from lib.transcript_audit import strip_session_audit_paths

  entries[matched_idx]["session_audit"] = strip_session_audit_paths(session_audit)
  atomic_write_text(
      history_path,
      json.dumps(entries, indent=2) + "\n",
      prefix=".tmp_history_",
      suffix=".json",
  )
  return True


def validate_scar_mining_receipt(
    state_dir: str, expected_ticket_id: str = ""
) -> Tuple[bool, str, Optional[ScarMiningReceipt]]:
  """Validates ``.workflow/state/90_scar_mining_receipt.json`` before ``make finish``.

  Args:
    state_dir: Path to ``.workflow/state``.
    expected_ticket_id: Optional canonical ticket identifier that must match
      the receipt's ``ticketId`` when provided.

  Returns:
    Tuple ``(valid, reason, receipt)`` where ``reason`` is empty when valid.
  """
  store = Target90CloseoutStore(state_dir)
  if not os.path.isfile(store.path):
    return (
        False,
        f"Missing Target 90 scar-mining receipt '{SCAR_MINING_RECEIPT_FILENAME}'. "
        "Run 'python3 scripts/scar_miner.py audit' and 'python3 scripts/scar_miner.py closeout ...'.",
        None,
    )

  receipt = store.load()
  if receipt is None:
    return (
        False,
        f"Malformed JSON in '{SCAR_MINING_RECEIPT_FILENAME}'. Re-run scar_miner.py closeout.",
        None,
    )

  if receipt.schema_version != SCAR_MINING_RECEIPT_SCHEMA_VERSION:
    return (
        False,
        f"Unsupported schemaVersion {receipt.schema_version} in '{SCAR_MINING_RECEIPT_FILENAME}' "
        f"(expected {SCAR_MINING_RECEIPT_SCHEMA_VERSION}).",
        receipt,
    )

  if receipt.disposition not in VALID_CLOSEOUT_DISPOSITIONS:
    return (
        False,
        f"Invalid disposition '{receipt.disposition}' in '{SCAR_MINING_RECEIPT_FILENAME}'.",
        receipt,
    )

  norm_expected = (
      canonicalize_ticket_id(expected_ticket_id) if expected_ticket_id else ""
  )
  norm_actual = (
      canonicalize_ticket_id(receipt.ticket_id) if receipt.ticket_id else ""
  )
  if norm_expected and norm_actual.lower() != norm_expected.lower():
    return (
        False,
        f"Scar-mining receipt ticketId '{receipt.ticket_id or '<empty>'}' does not "
        f"match active ticket '{norm_expected}'.",
        receipt,
    )

  if receipt.disposition == "saved" and not receipt.saved_scar_ids:
    return (
        False,
        "Closeout receipt with disposition='saved' requires non-empty savedScarIds.",
        receipt,
    )
  if receipt.disposition == "graduated" and not receipt.graduated_scar_ids:
    return (
        False,
        "Closeout receipt with disposition='graduated' requires non-empty graduatedScarIds.",
        receipt,
    )
  if receipt.disposition == "dismissed":
    if not receipt.reason:
      return (
          False,
          "Closeout receipt with disposition='dismissed' requires a non-empty reason.",
          receipt,
      )
    axes = [
        str(item.get("axis") or "").strip().lower()
        for item in receipt.axis_triage
        if isinstance(item, dict)
    ]
    if not axes or any(ax not in VALID_TRI_AXIS for ax in axes):
      return (
          False,
          "Closeout receipt with disposition='dismissed' requires a valid Tri-Axis "
          f"entry ({', '.join(VALID_TRI_AXIS)}).",
          receipt,
      )

  live_audit = audit_target90_state(state_dir)
  expected_count = live_audit.regret_signal_count
  if receipt.disposition == "no_scars" and expected_count > 0:
    return (
        False,
        f"Closeout receipt claims 'no_scars', but {expected_count} "
        "objective regret signal(s) exist in .workflow/state/.",
        receipt,
    )

  if expected_count > 0:
    if len(receipt.axis_triage) != expected_count:
      return (
          False,
          f"Closeout receipt axisTriage covers {len(receipt.axis_triage)} of "
          f"{expected_count} objective regret signal(s). Re-run "
          "'python3 scripts/scar_miner.py closeout' with 1-to-1 per-candidate "
          f"dispositions covering 1..{expected_count}.",
          receipt,
      )
    seen_indices = set()
    saved_id_set = {s.upper() for s in receipt.saved_scar_ids}
    grad_id_set = {s.upper() for s in receipt.graduated_scar_ids}
    for pos, item in enumerate(receipt.axis_triage, start=1):
      if not isinstance(item, dict):
        return (
            False,
            f"Closeout receipt axisTriage entry #{pos} must be a JSON object.",
            receipt,
        )
      ax = str(item.get("axis") or "").strip().lower()
      if ax not in VALID_TRI_AXIS:
        return (
            False,
            f"Closeout receipt axisTriage entry #{pos} has invalid axis '{item.get('axis')}'.",
            receipt,
        )
      entry_disp = str(
          item.get("disposition") or receipt.disposition or ""
      ).strip().lower()
      if entry_disp not in VALID_CANDIDATE_DISPOSITIONS:
        return (
            False,
            f"Closeout receipt axisTriage entry #{pos} has invalid disposition '{entry_disp}'.",
            receipt,
        )
      entry_scar_id = str(item.get("scarId") or "").strip().upper()
      if entry_disp == "saved":
        if not saved_id_set:
          return (
              False,
              "Closeout receipt has a saved candidate entry without savedScarIds.",
              receipt,
          )
        if expected_count >= 2 and (
            not entry_scar_id or entry_scar_id not in saved_id_set
        ):
          return (
              False,
              f"Closeout receipt axisTriage entry #{pos} with disposition='saved' "
              "requires a scarId present in savedScarIds.",
              receipt,
          )
      if entry_disp == "graduated":
        if not grad_id_set:
          return (
              False,
              "Closeout receipt has a graduated candidate entry without graduatedScarIds.",
              receipt,
          )
        if expected_count >= 2 and (
            not entry_scar_id or entry_scar_id not in grad_id_set
        ):
          return (
              False,
              f"Closeout receipt axisTriage entry #{pos} with disposition='graduated' "
              "requires a scarId present in graduatedScarIds.",
              receipt,
          )
      if entry_disp == "dismissed" and expected_count >= 2:
        if not str(item.get("reason") or "").strip():
          return (
              False,
              f"Closeout receipt axisTriage entry #{pos} with disposition='dismissed' "
              "requires a non-empty reason.",
              receipt,
          )
      raw_idx = item.get("candidateIndex")
      if raw_idx is None:
        if expected_count == 1:
          cand_idx = 1
        else:
          return (
              False,
              f"Closeout receipt axisTriage entry #{pos} is missing integer "
              f"candidateIndex (expected 1..{expected_count}).",
              receipt,
          )
      elif isinstance(raw_idx, bool) or not isinstance(raw_idx, int):
        return (
            False,
            f"Closeout receipt axisTriage entry #{pos} has non-integer "
            f"candidateIndex '{raw_idx}'.",
            receipt,
        )
      else:
        cand_idx = raw_idx
      if cand_idx < 1 or cand_idx > expected_count or cand_idx in seen_indices:
        return (
            False,
            f"Closeout receipt axisTriage has invalid or duplicate candidateIndex "
            f"{cand_idx} (expected unique indices 1..{expected_count}).",
            receipt,
        )
      seen_indices.add(cand_idx)

  return True, "", receipt

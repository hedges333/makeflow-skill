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
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from lib.active_state import atomic_write_text
from lib.reflex import emit_reflex
from lib.ticket_state import canonicalize_ticket_id

_DEFAULT_AUTOMATION_QUESTION = (
    "Does deterministic enforcement satisfy D < N * C? Automate prose scars "
    "to deterministic checks whenever D < N * C."
)

SCAR_MINING_RECEIPT_FILENAME = "90_scar_mining_receipt.json"
SCAR_MINING_RECEIPT_SCHEMA_VERSION = 1

COMPACT_CLOSEOUT_SUMMARY_KEYS: Tuple[str, ...] = (
    "schemaVersion",
    "ticketId",
    "disposition",
    "reason",
    "regretSignalCount",
    "actionableCount",
    "alreadyHandledCount",
    "deferredCount",
    "savedScarIds",
    "hybridScarIds",
    "automatedScarIds",
    "criticRounds",
    "criticBlockers",
    "botFindingsAccepted",
    "receiptPath",
    "telemetryIngested",
    "runId",
    "queryRelevanceRecorded",
    "historyUpdated",
    "automationCandidateCount",
    "automationSummary",
)

VALID_TRI_AXIS: Tuple[str, ...] = ("axis1", "axis2", "axis3a", "axis3b")
DEFERRED_AXIS = "deferred"
VALID_CLOSEOUT_DISPOSITIONS: Tuple[str, ...] = (
    "no_scars",
    "saved",
    "hybrid",
    "automated",
    "dismissed",
    "already_handled",
    "autopilot_deferred",
)
VALID_CANDIDATE_DISPOSITIONS: Tuple[str, ...] = (
    "saved",
    "hybrid",
    "automated",
    "dismissed",
    "already_handled",
    "autopilot_deferred",
)
_SCAR_ID_DISPOSITIONS: Tuple[str, ...] = (
    "saved",
    "hybrid",
    "automated",
)


class CloseoutValidationError(ValueError):
  """Raised when Target 90 closeout inputs or candidate coverage are invalid (exit code 2)."""

  exit_code = 2


class CloseoutCoverageError(PermissionError):
  """Raised when Target 90 dismissal or ask_question coverage fails closed (exit code 2)."""

  exit_code = 2

TRI_AXIS_DESCRIPTIONS: Dict[str, str] = {
    "axis1": "Real model or domain trap (save a scar or automate to deterministic code).",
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

SIMPLE_ENGLISH_WRITING_RULE = (
    "Be brief. Start directly with core meaning. Express one concept or "
    "thought per sentence. Use active voice. Avoid multi-clause sentences. "
    "Keep sentences under 25 words. Rewrite longer sentences into multiple "
    "sentences. Do not use contractions, semicolons, or em-dashes. Omit "
    "conversational filler, idioms, slang, emotional appeals, and figurative "
    "expressions. Get to the point."
)

TARGET90_TRIAGE_GUIDANCE: Dict[str, Any] = {
    "retrospectiveFraming": (
        "Target 90 items are retrospective findings from earlier review, "
        "testing, or CI rounds, not newly discovered live bugs. State "
        "clearly when an earlier Round 1+ blocker was already fixed before "
        "merge."
    ),
    "simpleEnglishRule": (
        f"{SIMPLE_ENGLISH_WRITING_RULE} Describe both the issue and "
        "potential resolutions in plain Simple English (what happened, why "
        "it mattered, and what is already fixed or still open)."
    ),
    "noVerbatimPaste": (
        "Treat humanBriefingTemplate and candidates as raw audit input. "
        "Never paste raw critic wound, trap, diagnosticInvariant, internal "
        "symbol dumps, or file line ranges verbatim into chat or "
        "ask_question. Prefer short plain-English summaries such as "
        "'Contradictory CLI flags were accepted.'"
    ),
    "abstractionRule": (
        "Generalize and abstract candidate lessons before proposing an "
        "axis1 scar. Never propose a scar for a narrow one-off bug already "
        "fixed in this ticket. Propose a scar only when the mistake reflects "
        "a broader reusable engineering rule across tickets."
    ),
    "buckets": {
        "actionable": (
            "General, abstractable pitfalls worth a reusable synthetic scar (axis1). "
            "Also include unaddressed bugs in this project (axis3a) or Makeflow (axis3b). "
            "Include only bugs not yet fixed and not yet tracked in an open issue. "
            "Ask 1 plain-English ask_question per actionable item."
        ),
        "already_handled": (
            "Ticket-specific bugs already fixed and covered by automated "
            "tests in this ticket, or project or Makeflow issues already "
            "filed in an existing open issue. Omit these items from "
            "interactive ask_question prompts. Summarize them briefly in "
            "plain English in chat and explicitly tell the operator they can "
            "ask for full details on any item if desired. Record them in "
            "closeout with disposition already_handled, a plain-English "
            "summary, and a concrete PR, test, or open issue reference."
        ),
    },
}

_ROUND_REVIEW_RE = re.compile(r"^40_critic_review_round([1-9][0-9]*)\.json$")
_SQLITE_SCAR_ID_RE = re.compile(r"\bSCAR-(?:[A-Z0-9]+-)+\d{4,}\b")
_LEGACY_CORE_PROCESS_SCAR_RE = re.compile(
    r"\bSCAR-(?:PROC|TEST|GIT|SH|SYS|ENV|DATA|DB|SEC|AUTH|TOOL|HCI|DOC|ARCH|AST)-\d{2,3}\b"
)
_CORE_PROCESS_SCAR_RE = re.compile(
    r"\bSCAR-(?:PROC|TEST|GIT|SH|SYS|ENV|DATA|DB|SEC|AUTH|TOOL|HCI|DOC|ARCH|AST)-\d{2,4}\b"
)
_REFLEX_SHORT_SCAR_RE = re.compile(
    r"\[SCAR-ID:\s*((?:PROC|TEST|GIT|SH|SYS|ENV|DATA|DB|SEC|AUTH|TOOL|HCI|DOC|ARCH|AST)-\d{2,4})\]",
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


def _classify_sql_scar_tier(
    scar_id: str,
    *,
    bundled_pack_ids: Optional[FrozenSet[str]] = None,
    local_pack_ids: Optional[FrozenSet[str]] = None,
    plugin_root: Optional[str] = None,
) -> str:
  """Classifies a loaded SQLite scar ID into its canonical source tier."""
  upper = scar_id.strip().upper()
  if upper.startswith("SCAR-LOCAL-"):
    return "project"
  if upper.startswith("SCAR-USER-"):
    return "user"
  if upper.startswith("SCAR-CUSTOM-"):
    return "custom"
  if local_pack_ids and upper in local_pack_ids:
    return "pack-local"
  if bundled_pack_ids is None:
    from lib.scars.sanitizer import load_bundled_pack_scar_ids

    active_bundled_packs = load_bundled_pack_scar_ids(plugin_root=plugin_root)
  else:
    active_bundled_packs = bundled_pack_ids
  if upper in active_bundled_packs:
    return "pack-bundled"
  if upper.startswith("SCAR-PACK-"):
    return "pack-local"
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
    retrospective_status: Optional plain-English status clarifying whether this
      item was resolved in an earlier workflow round or remains open (GH-427).
  """

  source: str
  signal_type: str
  summary: str
  location: str = ""
  wound: str = ""
  trap: str = ""
  diagnostic_invariant: str = ""
  missed_by_local_critic: str = ""
  retrospective_status: str = ""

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
    if self.retrospective_status:
      out["retrospectiveStatus"] = self.retrospective_status
    return out


@dataclass(frozen=True)
class ExposedScarEntry:
  """Immutable snapshot entry for one scar consulted or triggered during the ticket.

  Attributes:
    scar_id: Canonical synthetic scar identifier.
    source_tier: Storage origin (``core-md``, ``bundled``, ``pack-bundled``,
      ``pack-local``, ``user``, ``project``, or ``custom``).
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
    automation_prompt: Canonical ``D < N * C`` automation prompt text.
    session_audit: Optional compact scoped session transcript audit summary
      captured before Target 90 workspace cleanup (GH-419).
    cited_scar_ids: Ordered tuple of canonical scar IDs explicitly cited in
      Target 15, 30, or 40 structured state reports during this session.
    automation_evaluation: Optional ``AutomationEvaluationReport`` summarizing
      threshold-crossing non-enforced scars exposed in this session.
  """

  ticket_id: str
  regret_signals: Tuple[RegretSignal, ...]
  scars_exposed: Tuple[ExposedScarEntry, ...]
  critic_rounds: int
  critic_blockers: int
  bot_findings_accepted: int
  retracted_premise_bounces: int
  tdd_forensic_anomalies: int
  automation_prompt: str = _DEFAULT_AUTOMATION_QUESTION
  session_audit: Optional[Dict[str, Any]] = None
  cited_scar_ids: Tuple[str, ...] = ()
  automation_evaluation: Optional[Any] = None
  query_relevance_deltas: Tuple[Dict[str, Any], ...] = ()
  mounted_packs: Tuple[Dict[str, Any], ...] = ()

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
      friction counts, automation prompt, Tri-Axis descriptions, and optional
      scoped session transcript audit summary.
    """
    base_payload: Dict[str, Any] = {
        "ticketId": self.ticket_id,
        "regretSignalCount": self.regret_signal_count,
        "candidates": [sig.to_dict() for sig in self.regret_signals],
        "scarsExposed": [entry.to_dict() for entry in self.scars_exposed],
        "criticRounds": self.critic_rounds,
        "criticBlockers": self.critic_blockers,
        "botFindingsAccepted": self.bot_findings_accepted,
        "retractedPremiseBounces": self.retracted_premise_bounces,
        "tddForensicAnomalies": self.tdd_forensic_anomalies,
        "automationPrompt": self.automation_prompt,
        "triAxisOptions": dict(TRI_AXIS_DESCRIPTIONS),
        "plainLanguageOptions": {
            key: dict(val) for key, val in PLAIN_LANGUAGE_TRI_AXIS.items()
        },
        "triageGuidance": {
            key: dict(val) if isinstance(val, dict) else val
            for key, val in TARGET90_TRIAGE_GUIDANCE.items()
        },
        "askQuestionSpec": build_target90_ask_question_spec(self),
        "nextRequiredAction": build_target90_next_required_action(self),
        "sessionAudit": (
            dict(self.session_audit)
            if isinstance(self.session_audit, dict)
            else None
        ),
        "queryRelevanceDeltas": [dict(d) for d in self.query_relevance_deltas],
        "humanBriefingTemplate": render_target90_briefing(self),
    }
    if self.automation_evaluation is not None:
      base_payload.update(self.automation_evaluation.to_dict())
    else:
      from lib.config.defaults import DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD

      base_payload.update(
          {
              "automationExposureThreshold": DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD,
              "automationInspectedCount": 0,
              "automationExcludedEnforcedCount": 0,
              "automationExcludedUnresolvedCount": 0,
              "automationBelowThresholdCount": 0,
              "automationCandidateCount": 0,
              "automationCandidates": [],
              "automationSummary": "",
          }
      )
    if self.mounted_packs:
      base_payload["mountedPacks"] = [dict(p) for p in self.mounted_packs]
      pack_ids = ", ".join(
          str(p.get("id") or "") for p in self.mounted_packs if p.get("id")
      )
      base_payload["packFeedbackGuidance"] = (
          f"Active mounted Scar Pack(s) in this session: {pack_ids}. "
          "If any pack scar, rule, gate, or rubric contradicted live tool "
          "behavior, run 'python3 scripts/scar_miner.py pack-feedback --pack <id> "
          "--item-id <scar-or-rule-id> --item-kind <scar|rule|gate|rubric> "
          "--status <stale|contradicted> --summary \"<details>\"' to generate a "
          "refresh note or ticket draft."
      )
    return base_payload


def _concise_signal_detail(sig: RegretSignal, max_chars: int = 300) -> str:
  """Returns a single-sentence plain-English snippet without backtick clutter."""
  raw = (sig.wound or sig.summary or "").strip()
  collapsed = " ".join(raw.replace("`", "").split())
  first_sentence = re.split(r"(?<=[.!?])\s+", collapsed, maxsplit=1)[0]
  cleaned = first_sentence.rstrip(".!?")
  if len(cleaned) <= max_chars:
    return cleaned
  return cleaned[: max_chars - 3].rstrip() + "..."


def build_target90_ask_question_spec(
    report: CloseoutAuditReport,
) -> List[Dict[str, Any]]:
  """Builds retrospective per-candidate ``ask_question`` drafts for Target 90 triage.

  Produces one structured retrospective draft question per caught issue
  (``1..N``) without raw ``file:line`` path clutter using the plain-English
  ``PLAIN_LANGUAGE_TRI_AXIS`` option labels, or an empty list when
  ``report.regret_signal_count == 0`` (GH-414, GH-427). Agents pre-triage
  candidates into Actionable versus Already handled and rewrite Actionable
  prompts into concise Simple English before calling ``ask_question``.

  Args:
    report: Structured ``CloseoutAuditReport`` produced by
      ``audit_target90_state()``.

  Returns:
    List of ``ask_question`` draft dictionaries ready to adapt for actionable
    candidates.
  """
  count = report.regret_signal_count
  if count == 0:
    return []

  options = [PLAIN_LANGUAGE_TRI_AXIS[axis]["label"] for axis in VALID_TRI_AXIS]
  spec: List[Dict[str, Any]] = []
  for idx, sig in enumerate(report.regret_signals, start=1):
    label = _SIGNAL_TYPE_PLAIN_LABELS.get(sig.signal_type, "Caught issue")
    detail = _concise_signal_detail(sig)
    detail_part = f": {detail}" if detail else ""
    question = (
        f"Item {idx} of {count} (Retrospective - {label}){detail_part}. "
        "How should we classify this retrospective item?"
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
    Concise directive instructing the agent to translate retrospective items
    into Simple English, separate Actionable versus Already handled buckets,
    and complete Target 90 triage and closeout in compliance with SCAR-HCI-0008
    (GH-414, GH-427).
  """
  auto_eval = report.automation_evaluation
  auto_candidates = (
      auto_eval.candidates
      if auto_eval is not None and getattr(auto_eval, "candidates", ())
      else ()
  )
  auto_suffix = ""
  if auto_candidates:
    a_count = len(auto_candidates)
    a_noun = "candidate" if a_count == 1 else "candidates"
    auto_suffix = (
        f" Optionally mention the {a_count} threshold-crossing automation "
        f"{a_noun} in automationCandidates without blocking closeout."
    )

  count = report.regret_signal_count
  if count == 0:
    return (
        "Zero caught issues were detected. Run "
        "'python3 scripts/scar_miner.py closeout --workspace . --no-scars "
        "--reason \"<concise reason>\"' to seal 90_scar_mining_receipt.json."
        + auto_suffix
    )
  noun = "issue" if count == 1 else "issues"
  return (
      f"Detected {count} retrospective {noun} from earlier rounds. "
      "Follow triageGuidance to rewrite issues and potential resolutions into concise Simple English. "
      "Never paste humanBriefingTemplate or raw critic text verbatim. "
      "Split items into Actionable (abstract scar candidates or untracked bugs) and Already handled. "
      "Already handled covers bugs fixed and tested here or tracked in open issues. "
      "Omit Already handled items from ask_question. "
      "Summarize them briefly in plain English and invite the operator to ask for full details. "
      "Step 2a (Class 2 picker): Print your Simple English summary and file:// links in PLANNER_RESPONSE content. "
      "Call ask_question on that step with 1 plain-English question per Actionable item (adapted from askQuestionSpec). "
      "Step 2b (Class 1 draft review): Print full axis1 scar drafts in plain chat and stop (tool_calls: []). "
      f"Then run 'python3 scripts/scar_miner.py closeout' covering items 1..{count}. "
      "Record Already handled items with disposition already_handled, summary, and reference."
      + auto_suffix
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
  """Render a plain-English Target 90 retrospective briefing template.

  Frames items clearly as historical findings from earlier review, testing, or
  CI rounds rather than newly discovered live bugs, explains the Actionable
  versus Already handled pre-triage buckets, and includes a plain-English
  glossary of closeout choices (GH-394, GH-427).

  Args:
    report: Structured ``CloseoutAuditReport`` produced by
      ``audit_target90_state()``.

  Returns:
    Formatted plain-English Markdown retrospective briefing template.
  """
  ticket_label = report.ticket_id or "this ticket"
  lines: List[str] = [
      f"# End-of-Ticket Lessons Review (Retrospective): {ticket_label}",
      "",
      (
          "This retrospective reviews earlier issues caught during code "
          "review, testing, or CI. Findings from earlier review rounds were "
          "already resolved before merge unless marked open. Summarize each "
          "item and its potential resolutions in brief Simple English instead "
          "of copying raw technical dumps verbatim."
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
    base_md = "\n".join(lines) + "\n"
    from lib.scars.automation import render_automation_candidates_markdown

    auto_md = render_automation_candidates_markdown(report.automation_evaluation)
    return base_md + auto_md

  count = report.regret_signal_count
  noun = "item" if count == 1 else "items"
  lines.extend(
      [
          "",
          f"## Retrospective Items From Earlier Rounds ({count} {noun})",
          "",
      ]
  )
  for idx, sig in enumerate(report.regret_signals, start=1):
    label = _SIGNAL_TYPE_PLAIN_LABELS.get(sig.signal_type, "Caught issue")
    lines.append(f"### {idx}. {label}")
    if sig.retrospective_status:
      lines.append(f"- **Status**: {sig.retrospective_status}")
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
          "## Pre-Triage Buckets",
          "",
          (
              "- **Actionable** (prompt via interactive choice): General, "
              "abstractable pitfalls worth a reusable lesson (`axis1`), or "
              "unaddressed bugs in this project (`axis3a`) or Makeflow "
              "(`axis3b`) not yet fixed or tracked in an open issue."
          ),
          (
              "- **Already handled** (omit from interactive prompts): "
              "Ticket-specific bugs already fixed and covered by automated "
              "tests in this ticket, or issues already tracked in an open "
              "issue. Summarize these briefly in plain English and let the "
              "operator know they can ask for full details on any item."
          ),
          "",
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
              "Summarize Already handled items briefly in plain English and "
              "invite detail requests. For each Actionable item, choose "
              "whether to save an abstract reusable lesson, file an "
              "untracked bug, rely on an automated check, or dismiss it."
          ),
      ]
  )
  _append_session_audit_briefing_lines(lines, report.session_audit)
  base_md = "\n".join(lines) + "\n"
  from lib.scars.automation import render_automation_candidates_markdown

  auto_md = render_automation_candidates_markdown(report.automation_evaluation)
  return base_md + auto_md


@dataclass(frozen=True)
class ScarMiningReceipt:
  """Immutable versioned receipt persisted to ``90_scar_mining_receipt.json``.

  Attributes:
    schema_version: Integer schema version (currently ``1``).
    ticket_id: Canonical ticket identifier bound to this closeout.
    disposition: Closeout outcome (``no_scars``, ``saved``, ``hybrid``,
      ``automated``, ``dismissed``, ``already_handled``, or
      ``autopilot_deferred``).
    reason: Concise explanation of the closeout decision.
    regret_signal_count: Number of objective regret signals present at audit.
    axis_triage: Tuple of Tri-Axis or ``autopilot_deferred`` classification records.
    saved_scar_ids: Tuple of scar IDs saved during Target 90.
    hybrid_scar_ids: Tuple of scar IDs transitioned to ``hybrid`` during Target 90.
    automated_scar_ids: Tuple of scar IDs transitioned to ``automated`` during Target 90.
    scars_exposed: Tuple of serialized ``ExposedScarEntry`` dictionaries.
    critic_rounds: Observed Target 40 review round count.
    critic_blockers: Observed Target 40 blocker count.
    bot_findings_accepted: Observed Target 70 ``Accept`` finding count.
    retracted_premise_bounces: Observed ``RETRACTED_PREMISE`` bounce count.
    tdd_forensic_anomalies: Observed TDD receipt forensic anomaly count.
    sealed_at: UTC ISO-8601 timestamp when the receipt was sealed.
    session_audit: Optional scoped session transcript audit summary (GH-419).
    query_relevance_deltas: Optional per-query scar relevance deltas (GH-520).
    automation_candidates: Optional threshold-crossing ``AutomationCandidate``
      dictionaries persisted at closeout for ``make finish`` hints (GH-663).
  """

  schema_version: int
  ticket_id: str
  disposition: str
  reason: str
  regret_signal_count: int
  axis_triage: Tuple[Dict[str, Any], ...] = ()
  saved_scar_ids: Tuple[str, ...] = ()
  hybrid_scar_ids: Tuple[str, ...] = ()
  automated_scar_ids: Tuple[str, ...] = ()
  scars_exposed: Tuple[Dict[str, str], ...] = ()
  critic_rounds: int = 0
  critic_blockers: int = 0
  bot_findings_accepted: int = 0
  retracted_premise_bounces: int = 0
  tdd_forensic_anomalies: int = 0
  sealed_at: str = ""
  session_audit: Optional[Dict[str, Any]] = None
  query_relevance_deltas: Tuple[Dict[str, Any], ...] = ()
  automation_candidates: Tuple[Dict[str, Any], ...] = ()
  pack_feedback: Tuple[Dict[str, Any], ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this receipt into a canonical JSON-ready dictionary.

    Returns:
      Dictionary matching ``90_scar_mining_receipt.json`` schema version 1.
    """
    already_handled_count = sum(
        1
        for item in self.axis_triage
        if isinstance(item, dict)
        and str(item.get("disposition") or self.disposition or "").strip().lower()
        == "already_handled"
    )
    deferred_count = sum(
        1
        for item in self.axis_triage
        if isinstance(item, dict)
        and (
            str(item.get("disposition") or self.disposition or "").strip().lower()
            == "autopilot_deferred"
            or item.get("autopilotDeferred") is True
        )
    )
    actionable_count = max(
        0, len(self.axis_triage) - already_handled_count - deferred_count
    )
    payload: Dict[str, Any] = {
        "schemaVersion": self.schema_version,
        "ticketId": self.ticket_id,
        "disposition": self.disposition,
        "reason": self.reason,
        "regretSignalCount": self.regret_signal_count,
        "actionableCount": actionable_count,
        "alreadyHandledCount": already_handled_count,
        "deferredCount": deferred_count,
        "axisTriage": [dict(item) for item in self.axis_triage],
        "savedScarIds": list(self.saved_scar_ids),
        "hybridScarIds": list(self.hybrid_scar_ids),
        "automatedScarIds": list(self.automated_scar_ids),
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
    if self.query_relevance_deltas:
      payload["queryRelevanceDeltas"] = [
          dict(d) for d in self.query_relevance_deltas
      ]
    if self.automation_candidates:
      payload["automationCandidates"] = [
          dict(c) for c in self.automation_candidates
      ]
    if self.pack_feedback:
      payload["packFeedback"] = [dict(item) for item in self.pack_feedback]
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
            elif key_s == "autopilotDeferred" and isinstance(v, bool):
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

    raw_rel_deltas = data.get("queryRelevanceDeltas")
    rel_deltas: List[Dict[str, Any]] = []
    if isinstance(raw_rel_deltas, list):
      for item in raw_rel_deltas:
        if not isinstance(item, dict):
          continue
        q_term = str(item.get("query_term") or "").strip().lower()
        s_id = str(item.get("scar_id") or "").strip().upper()
        r_d = item.get("relevant_delta", 0)
        i_d = item.get("irrelevant_delta", 0)
        if (
            q_term
            and s_id
            and isinstance(r_d, int)
            and not isinstance(r_d, bool)
            and r_d >= 0
            and isinstance(i_d, int)
            and not isinstance(i_d, bool)
            and i_d >= 0
        ):
          rel_deltas.append({
              "query_term": q_term,
              "scar_id": s_id,
              "relevant_delta": r_d,
              "irrelevant_delta": i_d,
          })

    raw_auto_cands = data.get("automationCandidates")
    auto_cands: List[Dict[str, Any]] = []
    if isinstance(raw_auto_cands, list):
      for item in raw_auto_cands:
        if isinstance(item, dict) and str(item.get("scarId") or "").strip():
          auto_cands.append(dict(item))

    raw_pack_fb = data.get("packFeedback")
    pack_fb_items: List[Dict[str, Any]] = []
    if isinstance(raw_pack_fb, list):
      for item in raw_pack_fb:
        if isinstance(item, dict) and str(item.get("packId") or "").strip():
          pack_fb_items.append(dict(item))

    return cls(
        schema_version=schema_version,
        ticket_id=str(data.get("ticketId") or "").strip(),
        disposition=str(data.get("disposition") or "").strip(),
        reason=str(data.get("reason") or "").strip(),
        regret_signal_count=_int_field("regretSignalCount"),
        axis_triage=tuple(axis_items),
        saved_scar_ids=_str_tuple("savedScarIds"),
        hybrid_scar_ids=_str_tuple("hybridScarIds"),
        automated_scar_ids=_str_tuple("automatedScarIds"),
        scars_exposed=tuple(exposed_items),
        critic_rounds=_int_field("criticRounds"),
        critic_blockers=_int_field("criticBlockers"),
        bot_findings_accepted=_int_field("botFindingsAccepted"),
        retracted_premise_bounces=_int_field("retractedPremiseBounces"),
        tdd_forensic_anomalies=_int_field("tddForensicAnomalies"),
        sealed_at=str(data.get("sealedAt") or "").strip(),
        session_audit=session_audit,
        query_relevance_deltas=tuple(rel_deltas),
        automation_candidates=tuple(auto_cands),
        pack_feedback=tuple(pack_fb_items),
    )


def format_target90_closing_telemetry_hint(
    receipt: Optional[ScarMiningReceipt],
) -> str:
  """Format a concise 2 to 4 line non-blocking closing telemetry summary for ``make finish``.

  Returns an empty string when ``receipt`` contains neither threshold-crossing
  ``automationCandidates`` nor ``autopilot_deferred`` regret items.

  Args:
    receipt: Loaded ``ScarMiningReceipt`` from ``90_scar_mining_receipt.json``.

  Returns:
    Concise 2 to 4 line Simple English summary string, or ``""`` when nothing
    needs offline follow-up.
  """
  if receipt is None:
    return ""

  cand_ids: List[str] = []
  for item in receipt.automation_candidates:
    if isinstance(item, dict):
      sid = str(item.get("scarId") or item.get("scar_id") or "").strip().upper()
      if sid and sid not in cand_ids:
        cand_ids.append(sid)

  deferred_count = sum(
      1
      for item in receipt.axis_triage
      if isinstance(item, dict)
      and (
          str(item.get("disposition") or receipt.disposition or "").strip().lower()
          == "autopilot_deferred"
          or item.get("autopilotDeferred") is True
      )
  )
  if not cand_ids and deferred_count == 0:
    return ""

  lines: List[str] = []
  if cand_ids:
    preview = ", ".join(cand_ids[:5])
    if len(cand_ids) > 5:
      preview += f" (+{len(cand_ids) - 5} more)"
    noun = "scar" if len(cand_ids) == 1 else "scars"
    lines.append(
        f"Telemetry hint: {len(cand_ids)} non-enforced {noun} crossed the "
        f"automation threshold ({preview})."
    )
  if deferred_count > 0:
    item_noun = "item" if deferred_count == 1 else "items"
    lines.append(
        f"Autopilot deferred {deferred_count} earlier-round regret {item_noun} "
        "for optional offline review."
    )
  if deferred_count > 0:
    lines.append(
        "Run 'python3 scripts/maintain_scars.py automation-candidates' or "
        "'python3 scripts/maintain_scars.py deferred-regrets' offline."
    )
  else:
    lines.append(
        "Run 'python3 scripts/maintain_scars.py automation-candidates' offline "
        "to rank automation candidates."
    )
  lines.append(
      "Run opt-in 'python3 scripts/scar_miner.py upstream-feedback --mode stats' "
      "to preview bundled telemetry before any GitHub post."
  )
  return "\n".join(lines)


def _compact_automation_summary(full_payload: Mapping[str, Any]) -> str:
  """Returns a bounded automation summary capping preview IDs at five entries."""
  raw_summary = str(full_payload.get("automationSummary") or "")
  raw_candidates = full_payload.get("automationCandidates")
  if not isinstance(raw_candidates, (list, tuple)) or len(raw_candidates) <= 5:
    return raw_summary

  cand_ids: List[str] = []
  for item in raw_candidates:
    if isinstance(item, Mapping):
      sid = str(item.get("scarId") or item.get("scar_id") or "").strip().upper()
      if sid and sid not in cand_ids:
        cand_ids.append(sid)

  count = len(cand_ids) if cand_ids else len(raw_candidates)
  if count <= 5:
    return raw_summary

  threshold = full_payload.get("automationExposureThreshold")
  thresh_part = (
      f" ({threshold})"
      if isinstance(threshold, int) and not isinstance(threshold, bool)
      else ""
  )
  if not cand_ids:
    return (
        f"{count} non-enforced session-exposed scars reached the exposure "
        f"threshold{thresh_part}. See receiptPath for full details."
    )
  preview = ", ".join(cand_ids[:5]) + f" (+{count - 5} more)"
  return (
      f"{count} non-enforced session-exposed scars reached the exposure "
      f"threshold{thresh_part}: {preview}. See receiptPath for full details."
  )


def build_compact_closeout_summary(
    full_payload: Mapping[str, Any],
) -> Dict[str, Any]:
  """Projects a full Target 90 closeout CLI payload into a compact summary.

  Retains the 21 essential closeout and transient telemetry ingestion keys
  defined in ``COMPACT_CLOSEOUT_SUMMARY_KEYS`` while omitting large arrays and
  nested audit objects (``automationCandidates``, ``queryRelevanceDeltas``,
  ``scarsExposed``, ``sessionAudit``, ``axisTriage``, and ``packFeedback``).
  Caps ``automationSummary`` to five preview scar IDs when more than five
  candidates exist so stdout remains under 1.5 KB regardless of scar count.

  Args:
    full_payload: Unabridged closeout dictionary assembled by
      ``ScarMinerScript._run_closeout()``.

  Returns:
    Compact JSON-serializable summary dictionary with copied list fields.
  """

  def _copy_str_list(key: str) -> List[str]:
    raw = full_payload.get(key)
    if isinstance(raw, (list, tuple)):
      return [str(item) for item in raw]
    return []

  def _int_or_zero(key: str) -> int:
    val = full_payload.get(key, 0)
    if isinstance(val, int) and not isinstance(val, bool):
      return val
    return 0

  return {
      "schemaVersion": _int_or_zero("schemaVersion"),
      "ticketId": str(full_payload.get("ticketId") or ""),
      "disposition": str(full_payload.get("disposition") or ""),
      "reason": str(full_payload.get("reason") or ""),
      "regretSignalCount": _int_or_zero("regretSignalCount"),
      "actionableCount": _int_or_zero("actionableCount"),
      "alreadyHandledCount": _int_or_zero("alreadyHandledCount"),
      "deferredCount": _int_or_zero("deferredCount"),
      "savedScarIds": _copy_str_list("savedScarIds"),
      "hybridScarIds": _copy_str_list("hybridScarIds"),
      "automatedScarIds": _copy_str_list("automatedScarIds"),
      "criticRounds": _int_or_zero("criticRounds"),
      "criticBlockers": _int_or_zero("criticBlockers"),
      "botFindingsAccepted": _int_or_zero("botFindingsAccepted"),
      "receiptPath": str(full_payload.get("receiptPath") or ""),
      "telemetryIngested": bool(full_payload.get("telemetryIngested", False)),
      "runId": str(full_payload.get("runId") or ""),
      "queryRelevanceRecorded": _int_or_zero("queryRelevanceRecorded"),
      "historyUpdated": bool(full_payload.get("historyUpdated", False)),
      "automationCandidateCount": _int_or_zero("automationCandidateCount"),
      "automationSummary": _compact_automation_summary(full_payload),
  }


def _extract_cited_scar_ids(state_dir: str) -> Tuple[str, ...]:
  """Collect unique Tier 1a core-md or 4+-digit SQLite scar IDs cited in structured reports."""
  cited: List[str] = []
  seen = set()

  def _add(raw_id: Any) -> None:
    if not isinstance(raw_id, str) or not raw_id.strip():
      return
    norm = raw_id.strip().upper()
    if norm in seen:
      return
    if _CORE_PROCESS_SCAR_RE.fullmatch(norm) or _SQLITE_SCAR_ID_RE.fullmatch(norm):
      seen.add(norm)
      cited.append(norm)

  arch_data = _read_json_dict(
      os.path.join(state_dir, "15_archaeology_receipt.json")
  )
  if arch_data and isinstance(arch_data.get("applicable_scars"), list):
    for item in arch_data["applicable_scars"]:
      if isinstance(item, dict):
        _add(item.get("id"))

  tdd_data = _read_json_dict(os.path.join(state_dir, "30_tdd_report.json"))
  if tdd_data and isinstance(tdd_data.get("applied_scars"), list):
    for raw_id in tdd_data["applied_scars"]:
      _add(raw_id)

  for _, review_path in _list_critic_review_files(state_dir):
    rev_data = _read_json_dict(review_path)
    if rev_data:
      blob = json.dumps(rev_data)
      for match in _CORE_PROCESS_SCAR_RE.findall(blob):
        _add(match)
      for match in _SQLITE_SCAR_ID_RE.findall(blob):
        _add(match)

  return tuple(sorted(cited))


def _extract_exposed_scars(
    state_dir: str,
    transcript_path: str = "",
    *,
    cited_scar_ids: Optional[Sequence[str]] = None,
    plugin_root: Optional[str] = None,
    local_pack_ids: Optional[FrozenSet[str]] = None,
) -> Tuple[ExposedScarEntry, ...]:
  """Collects exposed SQLite scar IDs and cited or triggered scar IDs across tiers."""
  from lib.scars.sanitizer import load_bundled_pack_scar_ids

  bundled_pack_ids = load_bundled_pack_scar_ids(plugin_root=plugin_root)
  by_key: Dict[Tuple[str, str], ExposedScarEntry] = {}
  loaded_ids: Set[str] = set()

  loaded_data = _read_json_dict(os.path.join(state_dir, "loaded_scars.json"))
  if loaded_data and isinstance(loaded_data.get("loadedIds"), list):
    for raw_id in loaded_data["loadedIds"]:
      scar_id = str(raw_id or "").strip().upper()
      if not scar_id:
        continue
      source_tier = _classify_sql_scar_tier(
          scar_id,
          bundled_pack_ids=bundled_pack_ids,
          local_pack_ids=local_pack_ids,
      )
      loaded_ids.add(scar_id)
      key = (scar_id, source_tier)
      if key not in by_key:
        by_key[key] = ExposedScarEntry(
            scar_id=scar_id,
            source_tier=source_tier,
            exposure_kind="queried",
        )

  from lib.scars.spoke_parity import load_core_md_scar_ids

  core_md_ids = load_core_md_scar_ids(plugin_root=plugin_root)
  eff_cited = (
      tuple(cited_scar_ids)
      if cited_scar_ids is not None
      else _extract_cited_scar_ids(state_dir)
  )
  for raw_cited in eff_cited:
    scar_id = str(raw_cited or "").strip().upper()
    if not scar_id or scar_id in loaded_ids:
      continue
    if scar_id in core_md_ids or _LEGACY_CORE_PROCESS_SCAR_RE.fullmatch(scar_id):
      source_tier = "core-md"
    elif _SQLITE_SCAR_ID_RE.fullmatch(scar_id):
      source_tier = _classify_sql_scar_tier(
          scar_id,
          bundled_pack_ids=bundled_pack_ids,
          local_pack_ids=local_pack_ids,
      )
    else:
      continue
    key = (scar_id, source_tier)
    if key not in by_key:
      by_key[key] = ExposedScarEntry(
          scar_id=scar_id,
          source_tier=source_tier,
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
        if norm in core_md_ids or _LEGACY_CORE_PROCESS_SCAR_RE.fullmatch(norm):
          source_tier = "core-md"
        else:
          source_tier = _classify_sql_scar_tier(
              norm,
              bundled_pack_ids=bundled_pack_ids,
              local_pack_ids=local_pack_ids,
          )
        key = (norm, source_tier)
        if key not in by_key:
          by_key[key] = ExposedScarEntry(
              scar_id=norm,
              source_tier=source_tier,
              exposure_kind="triggered",
          )

  return tuple(by_key[k] for k in sorted(by_key))


def evaluate_session_automation_candidates(
    scars_exposed: Sequence[Any],
    *,
    cited_scar_ids: Sequence[str] = (),
    ticket_id: str = "",
    workspace_dir: Optional[str] = None,
    telemetry_db_path: Optional[str] = None,
    exposure_threshold: Optional[int] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    current_run_id: str = "",
) -> Any:
  """Evaluate session-exposed scars against configured registries and telemetry read-only.

  Args:
    scars_exposed: Sequence of ``ExposedScarEntry`` objects or serialized dicts.
    cited_scar_ids: Optional sequence of canonical scar IDs cited in session artifacts.
    ticket_id: Active canonical ticket identifier used to compute ``run_id``.
    workspace_dir: Optional repository root path for scar database resolution
      and repo fingerprint derivation.
    telemetry_db_path: Optional path to ``scar_telemetry.db`` opened strictly
      read-only. When ``None``, evaluates without reading host telemetry files.
    exposure_threshold: Optional explicit positive integer threshold override.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root directory override.
    config: Optional pre-resolved workflow configuration dictionary.
    current_run_id: Optional explicit deterministic run identifier.

  Returns:
    Frozen ``AutomationEvaluationReport`` summarizing eligible candidates.
  """
  from lib.config.agent_paths import PathContext
  from lib.config.loader import resolve_workflow_config
  from lib.config.scar_locations import resolve_scar_locations
  from lib.scars.automation import (
      SessionAutomationEvaluator,
      resolve_automation_exposure_threshold,
  )

  ctx = PathContext(
      workspace_dir=workspace_dir if workspace_dir else "",
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  eff_config = config
  if eff_config is None and (workspace_dir or home_dir or agent or plugin_root):
    eff_config = resolve_workflow_config(context=ctx)

  eff_threshold = resolve_automation_exposure_threshold(
      eff_config, override=exposure_threshold
  )
  locations = resolve_scar_locations(context=ctx, config=eff_config)
  telemetry_metrics: Dict[Tuple[str, str], Dict[str, Any]] = {}
  eff_run_id = str(current_run_id or "").strip()
  if telemetry_db_path:
    from lib.scars.telemetry import (
        ScarTelemetryStore,
        compute_repo_fingerprint,
    )

    store = ScarTelemetryStore(telemetry_db_path, plugin_root=plugin_root)
    exposed_ids = [
        (
            str(item.get("scarId") or item.get("scar_id") or "").strip().upper()
            if isinstance(item, dict)
            else str(getattr(item, "scar_id", "") or "").strip().upper()
        )
        for item in scars_exposed
    ]
    telemetry_metrics = store.get_scar_exposure_metrics(
        scar_ids=[sid for sid in exposed_ids if sid]
    )
    if not eff_run_id and workspace_dir and ticket_id:
      eff_run_id = store.compute_run_id(
          compute_repo_fingerprint(workspace_dir), ticket_id
      )

  from lib.scars.sanitizer import collect_configured_and_bundled_pack_databases

  db_paths: List[str] = list(locations.existing_databases)
  pack_dbs: List[str] = list(locations.pack_databases)
  seen_real = {os.path.realpath(p) for p in db_paths if p}
  for pdb in collect_configured_and_bundled_pack_databases(
      context=ctx, config=eff_config, plugin_root=plugin_root
  ):
    real_pdb = os.path.realpath(pdb)
    if real_pdb not in seen_real:
      seen_real.add(real_pdb)
      db_paths.append(pdb)
    if pdb not in pack_dbs:
      pack_dbs.append(pdb)

  evaluator = SessionAutomationEvaluator(
      threshold=eff_threshold,
      db_paths=db_paths,
      project_db=locations.project_db,
      user_db=locations.user_db,
      bundled_db=locations.bundled_db,
      pack_databases=pack_dbs,
      plugin_root=plugin_root,
      telemetry_metrics=telemetry_metrics,
  )
  return evaluator.evaluate(
      scars_exposed,
      cited_scar_ids=cited_scar_ids,
      current_run_id=eff_run_id,
  )


def _audit_target90_core(
    state_dir: str,
    transcript_path: str = "",
    *,
    plugin_root: Optional[str] = None,
) -> CloseoutAuditReport:
  """Collect regret signals, exposed scars, and session audit without automation evaluation."""
  ticket_id = _detect_ticket_id(state_dir)
  signals: List[RegretSignal] = []

  # 1. Target 40 critic blockers across all rounds
  review_files = _list_critic_review_files(state_dir)
  critic_rounds = len(review_files)
  critic_blockers = 0
  parsed_reviews: List[Tuple[int, str, Dict[str, Any]]] = []
  approved_clear_rounds: List[int] = []
  for round_num, rev_path in review_files:
    rev_data = _read_json_dict(rev_path)
    if not rev_data:
      continue
    parsed_reviews.append((round_num, rev_path, rev_data))
    verdict = str(rev_data.get("verdict") or "").strip().upper()
    raw_blks = rev_data.get("blockers")
    if verdict == "APPROVED" and (not isinstance(raw_blks, list) or len(raw_blks) == 0):
      approved_clear_rounds.append(round_num)

  for round_num, rev_path, rev_data in parsed_reviews:
    raw_blockers = rev_data.get("blockers")
    resolved_in_later_round = any(r > round_num for r in approved_clear_rounds)
    retro_status = (
        f"Resolved in an earlier review round (Round {round_num} blocker fixed before merge)"
        if resolved_in_later_round
        else f"Historical Round {round_num} review finding"
    )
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
                retrospective_status=retro_status,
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
            retrospective_status="Historical plan revision during earlier implementation",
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
              retrospective_status="Earlier CI check failure during ticket execution",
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
                  retrospective_status="Earlier CI check failure during ticket execution",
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
        is_resolved = bool(finding.get("resolved"))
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
                retrospective_status=(
                    "Resolved before merge in pull request review"
                    if is_resolved
                    else "Open pull request review finding"
                ),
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
              retrospective_status="Earlier test verification anomaly during ticket execution",
          )
      )

  from lib.scars.relevance import (
      extract_explicit_relevance_from_state,
      reconcile_session_query_relevance,
  )
  from lib.transcript_audit import (
      audit_active_session,
      build_session_audit_summary,
      extract_passive_query_relevance_from_report,
      resolve_active_session_transcript,
  )

  eff_transcript = resolve_active_session_transcript(
      state_dir, explicit_path=transcript_path
  )
  cited_scar_ids = _extract_cited_scar_ids(state_dir)
  scars_exposed = _extract_exposed_scars(
      state_dir,
      transcript_path=eff_transcript,
      cited_scar_ids=cited_scar_ids,
      plugin_root=plugin_root,
  )
  session_audit: Optional[Dict[str, Any]] = None
  passive_deltas: Tuple[Any, ...] = ()
  if eff_transcript:
    session_report = audit_active_session(
        state_dir, transcript_path=eff_transcript
    )
    if session_report is not None:
      session_audit = build_session_audit_summary(
          session_report, include_path=True
      )
      passive_deltas = extract_passive_query_relevance_from_report(
          session_report, extra_cited_scar_ids=cited_scar_ids
      )
  explicit_ratings = extract_explicit_relevance_from_state(state_dir)
  reconciled_deltas = reconcile_session_query_relevance(
      explicit_ratings, passive_deltas
  )
  try:
    from lib.scars.schema import AUTOMATION_CROSSOVER_QUESTION

    auto_prompt = AUTOMATION_CROSSOVER_QUESTION
  except ImportError:
    auto_prompt = _DEFAULT_AUTOMATION_QUESTION

  return CloseoutAuditReport(
      ticket_id=ticket_id,
      regret_signals=tuple(signals),
      scars_exposed=scars_exposed,
      critic_rounds=critic_rounds,
      critic_blockers=critic_blockers,
      bot_findings_accepted=bot_findings_accepted,
      retracted_premise_bounces=retracted_bounces,
      tdd_forensic_anomalies=tdd_anomalies,
      automation_prompt=auto_prompt,
      session_audit=session_audit,
      cited_scar_ids=cited_scar_ids,
      query_relevance_deltas=tuple(d.to_dict() for d in reconciled_deltas),
  )


def _load_session_mounted_packs(state_dir: str) -> Tuple[Dict[str, Any], ...]:
  """Reads active mounted pack metadata from session receipts without scanning disks."""
  if not state_dir or not os.path.isdir(state_dir):
    return ()
  for fname in ("30_regression_receipt.json", "approvals.json"):
    fpath = os.path.join(state_dir, fname)
    if not os.path.isfile(fpath):
      continue
    try:
      with open(fpath, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
      continue
    pc = data.get("packCompliance") if isinstance(data, dict) else None
    active = pc.get("activePacks") if isinstance(pc, dict) else None
    if isinstance(active, list) and active:
      items = [
          {
              "id": str(ap.get("id") or ""),
              "version": str(ap.get("version") or ""),
              "enforcement": str(ap.get("enforcement") or ""),
              "manifestSha256": str(ap.get("manifestSha256") or ""),
          }
          for ap in active
          if isinstance(ap, dict) and str(ap.get("id") or "").strip()
      ]
      if items:
        return tuple(items)
  return ()


def audit_target90_state(
    state_dir: str,
    workspace_dir: Optional[str] = None,
    transcript_path: str = "",
    *,
    telemetry_db_path: Optional[str] = None,
    exposure_threshold: Optional[int] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
) -> CloseoutAuditReport:
  """Audits ``.workflow/state/`` for objective regret signals, exposed scars, and automation candidates.

  Args:
    state_dir: Path to the active ``.workflow/state`` directory.
    workspace_dir: Optional repository root directory used for scar database
      resolution and telemetry fingerprinting.
    transcript_path: Optional session transcript JSONL path for triggered hook
      scar extraction.
    telemetry_db_path: Optional path to ``scar_telemetry.db`` opened strictly
      read-only for cumulative exposure and soak metrics.
    exposure_threshold: Optional explicit positive integer exposure threshold.
    agent: Optional active agent override.
    home_dir: Optional home directory override for isolated testing.
    plugin_root: Optional Makeflow plugin root directory override.
    config: Optional pre-resolved workflow configuration dictionary.

  Returns:
    Immutable ``CloseoutAuditReport`` summarizing regret signals, exposures,
    and threshold-crossing automation candidates.
  """
  core_report = _audit_target90_core(
      state_dir, transcript_path=transcript_path, plugin_root=plugin_root
  )
  ws_anchor = (
      workspace_dir
      if isinstance(workspace_dir, str) and workspace_dir.strip()
      else (
          os.path.dirname(os.path.dirname(os.path.abspath(state_dir)))
          if state_dir
          and os.path.basename(os.path.normpath(state_dir)) == "state"
          and os.path.basename(os.path.dirname(os.path.normpath(state_dir)))
          == ".workflow"
          else ""
      )
  )
  automation_evaluation = evaluate_session_automation_candidates(
      core_report.scars_exposed,
      cited_scar_ids=core_report.cited_scar_ids,
      ticket_id=core_report.ticket_id,
      workspace_dir=ws_anchor,
      telemetry_db_path=telemetry_db_path,
      exposure_threshold=exposure_threshold,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
      config=config,
  )

  mounted_packs = _load_session_mounted_packs(state_dir)

  return CloseoutAuditReport(
      ticket_id=core_report.ticket_id,
      regret_signals=core_report.regret_signals,
      scars_exposed=core_report.scars_exposed,
      critic_rounds=core_report.critic_rounds,
      critic_blockers=core_report.critic_blockers,
      bot_findings_accepted=core_report.bot_findings_accepted,
      retracted_premise_bounces=core_report.retracted_premise_bounces,
      tdd_forensic_anomalies=core_report.tdd_forensic_anomalies,
      automation_prompt=core_report.automation_prompt,
      session_audit=core_report.session_audit,
      cited_scar_ids=core_report.cited_scar_ids,
      automation_evaluation=automation_evaluation,
      query_relevance_deltas=core_report.query_relevance_deltas,
      mounted_packs=mounted_packs,
  )


def _format_t90_triage_reflex(
    violation_code: str, trigger: str, rejected: str, reflex: str
) -> str:
  """Formats a SCAR-HCI-0008 Vector 4 Reflex message for Target 90 triage failures."""
  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-HCI-0008",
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
  ``SCAR-HCI-0008`` Vector 4 Reflex. Preserves Class 1 plain-chat human replies
  when no lesson-triage ``ask_question`` completed (GH-414).

  Args:
    transcript_path: Active session transcript JSONL path (or empty string to
      fall back to ``gate_entry.json``).
    state_dir: Optional ``.workflow/state`` directory containing ``gate_entry.json``.
    expected_question_count: Minimum number of answered Target 90 lesson-triage
      questions required for actionable items (default ``1``; ``0`` returns
      verified immediately when all items are recorded as ``already_handled``).

  Returns:
    Tuple ``(verified, reason)`` where ``verified`` is True when human
    confirmation satisfies actionable coverage, ``expected_question_count <= 0``,
    or no transcript file is configured.
  """
  if int(expected_question_count) <= 0:
    return True, ""

  from lib.guards.turn_boundary import (
      is_verified_autopilot_armed,
      load_transcript_steps,
      read_gate_entry,
      summarize_completed_ask_question_steps,
  )

  if state_dir and is_verified_autopilot_armed(
      state_dir, transcript_path=transcript_path
  ):
    return True, ""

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

  required_count = int(expected_question_count)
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
                f"{required_count} actionable issue(s) (shortfall: {shortfall})."
            ),
            rejected=(
                "Collapsing multiple actionable Target 90 issues into fewer "
                "ask_question prompts than actionableCount."
            ),
            reflex=(
                "Run 'python3 scripts/scar_miner.py audit --workspace .', print "
                "a concise Simple English retrospective summary in content on "
                "the PLANNER_RESPONSE step calling ask_question with all "
                f"{required_count} actionable question(s) (adapted from "
                "askQuestionSpec), and record already-handled items with "
                "disposition already_handled, summary, and reference before "
                "re-running 'python3 scripts/scar_miner.py closeout'."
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
              "Dismissing actionable Target 90 issues requires explicit post-T90 "
              "human confirmation via ask_question or a plain-chat USER_INPUT "
              "turn in transcriptPath."
          ),
          rejected=(
              "Dismissing actionable Target 90 issues without human confirmation "
              "or after a denied ask_question call."
          ),
          reflex=(
              "Run 'python3 scripts/scar_miner.py audit --workspace .', print "
              "a concise Simple English retrospective summary in content on "
              "the PLANNER_RESPONSE step calling ask_question for each "
              "Actionable item (adapted from askQuestionSpec), or print your "
              "Simple English summary with tool_calls: [] for a plain-chat "
              "human reply. Record already-handled items with disposition "
              "already_handled, summary, and reference, then re-run "
              "'python3 scripts/scar_miner.py closeout'."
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
  """Parses one CLI ``--candidate`` spec ``<index>:<disposition>:<axis>[:<scar-id-or-reference>]``.

  Supports ``saved``, ``hybrid``, and ``automated`` with
  a required ``scarId``, ``dismissed`` without a fourth token, and
  ``already_handled`` with a required ``reference`` (preserving colons such as
  ``tests/test_scar_miner.py:1340`` or issue URLs) (GH-414, GH-427, GH-531).

  Args:
    raw: Raw colon-delimited candidate specification string.

  Returns:
    Normalized dictionary with ``candidateIndex``, ``disposition``, ``axis``,
    and optional ``scarId`` or ``reference``.

  Raises:
    CloseoutValidationError: If the specification syntax, index, disposition,
      axis, or required scar ID or reference is invalid.
  """
  if not isinstance(raw, str) or not raw.strip():
    raise CloseoutValidationError(
        "Empty --candidate specification. Expected "
        "'<index>:<disposition>:<axis>[:<scar-id-or-reference>]'."
    )
  parts = [part.strip() for part in raw.strip().split(":", 3)]
  if len(parts) < 3:
    raise CloseoutValidationError(
        f"Invalid --candidate value '{raw}'. Expected "
        "'<index>:<disposition>:<axis>[:<scar-id-or-reference>]'."
    )
  raw_idx, raw_disp, raw_axis = parts[0], parts[1], parts[2]
  raw_tail = parts[3] if len(parts) == 4 else ""

  if not raw_idx.isascii() or not raw_idx.isdigit() or int(raw_idx) < 1:
    raise CloseoutValidationError(
        f"Invalid candidate index '{raw_idx}' in '--candidate {raw}'. "
        "Expected a positive ASCII integer starting at 1."
    )
  disp = raw_disp.lower()
  if disp == "autopilot_deferred":
    raise CloseoutValidationError(
        f"Candidate disposition 'autopilot_deferred' in '--candidate {raw}' is "
        "reserved for --autopilot closeout and cannot be supplied via --candidate."
    )
  manual_dispositions = tuple(
      d for d in VALID_CANDIDATE_DISPOSITIONS if d != "autopilot_deferred"
  )
  if disp not in manual_dispositions:
    raise CloseoutValidationError(
        f"Invalid candidate disposition '{raw_disp}' in '--candidate {raw}'. "
        f"Expected one of: {', '.join(manual_dispositions)}."
    )
  axis = raw_axis.lower()
  if axis not in VALID_TRI_AXIS:
    raise CloseoutValidationError(
        f"Invalid candidate axis '{raw_axis}' in '--candidate {raw}'. "
        f"Expected one of: {', '.join(VALID_TRI_AXIS)}."
    )

  if disp == "already_handled":
    if not raw_tail:
      raise CloseoutValidationError(
          f"Candidate {raw_idx} with disposition='already_handled' requires a "
          f"non-empty reference in '--candidate {raw}'."
      )
    return {
        "candidateIndex": int(raw_idx),
        "disposition": disp,
        "axis": axis,
        "reference": raw_tail,
    }

  if ":" in raw_tail:
    raise CloseoutValidationError(
        f"Invalid --candidate value '{raw}'. Expected "
        "'<index>:<disposition>:<axis>[:<scar-id>]'."
    )
  if disp in _SCAR_ID_DISPOSITIONS and not raw_tail:
    raise CloseoutValidationError(
        f"Candidate {raw_idx} with disposition='{disp}' requires a non-empty "
        f"scarId in '--candidate {raw}'."
    )
  if disp == "dismissed" and raw_tail:
    raise CloseoutValidationError(
        f"Candidate {raw_idx} with disposition='dismissed' must not specify "
        f"scarId '{raw_tail}' in '--candidate {raw}'."
    )
  out: Dict[str, Any] = {
      "candidateIndex": int(raw_idx),
      "disposition": disp,
      "axis": axis,
  }
  if raw_tail:
    out["scarId"] = raw_tail.upper()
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
) -> Tuple[Tuple[Dict[str, Any], ...], Dict[str, Tuple[str, ...]]]:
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
  ids_by_disp: Dict[str, List[str]] = {
      key: [] for key in _SCAR_ID_DISPOSITIONS
  }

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
    if disp == "autopilot_deferred":
      if not axis:
        axis = DEFERRED_AXIS
      if axis != DEFERRED_AXIS:
        raise CloseoutValidationError(
            f"Candidate {raw_idx} with disposition='autopilot_deferred' must "
            f"use axis '{DEFERRED_AXIS}', not '{raw.get('axis')}'."
        )
    else:
      if not axis and disp in _SCAR_ID_DISPOSITIONS:
        axis = "axis1"
      if axis not in VALID_TRI_AXIS:
        raise CloseoutValidationError(
            f"Invalid Tri-Axis value '{raw.get('axis')}' for candidate {raw_idx}. "
            f"Expected one of: {', '.join(VALID_TRI_AXIS)}."
        )

    raw_scar = str(raw.get("scarId") or raw.get("scar_id") or "").strip().upper()
    if disp in _SCAR_ID_DISPOSITIONS and not raw_scar:
      raise CloseoutValidationError(
          f"Candidate {raw_idx} with disposition='{disp}' requires a non-empty scarId."
      )
    if disp in ("dismissed", "already_handled", "autopilot_deferred") and raw_scar:
      raise CloseoutValidationError(
          f"Candidate {raw_idx} with disposition='{disp}' must not specify scarId '{raw_scar}'."
      )

    if disp in ("already_handled", "autopilot_deferred"):
      entry_ref = str(raw.get("reference") or "").strip()
      if not entry_ref:
        raise CloseoutValidationError(
            f"Candidate {raw_idx} with disposition='{disp}' requires a "
            "non-empty reference (PR/test path or open issue ID)."
        )
      entry_summary = str(
          raw.get("summary") or raw.get("reason") or default_reason or ""
      ).strip()
      if not entry_summary:
        raise CloseoutValidationError(
            f"Candidate {raw_idx} with disposition='{disp}' requires a "
            "non-empty plain-English summary."
        )
      explicit_reason = str(raw.get("reason") or "").strip()
      prefix = (
          "Autopilot deferred"
          if disp == "autopilot_deferred"
          else "Already handled"
      )
      normalized: Dict[str, Any] = {
          "candidateIndex": raw_idx,
          "axis": axis,
          "disposition": disp,
          "summary": entry_summary,
          "reference": entry_ref,
          "reason": explicit_reason or f"{prefix} ({entry_ref}): {entry_summary}",
      }
      if disp == "autopilot_deferred":
        normalized["autopilotDeferred"] = True
      by_index[raw_idx] = normalized
      continue

    entry_reason = str(raw.get("reason") or default_reason or "").strip()
    if disp == "dismissed" and not entry_reason:
      raise CloseoutValidationError(
          f"Candidate {raw_idx} with disposition='dismissed' requires a non-empty reason."
      )

    normalized = {
        "candidateIndex": raw_idx,
        "axis": axis,
        "disposition": disp,
        "reason": entry_reason or f"Closed out candidate {raw_idx} with {disp}.",
    }
    if raw_scar:
      normalized["scarId"] = raw_scar
      if disp in ids_by_disp and raw_scar not in ids_by_disp[disp]:
        ids_by_disp[disp].append(raw_scar)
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
  return ordered, {key: tuple(vals) for key, vals in ids_by_disp.items()}


def seal_scar_mining_receipt(
    state_dir: str,
    *,
    disposition: str = "",
    reason: str = "",
    axis: str = "",
    reference: str = "",
    saved_scar_ids: Sequence[str] = (),
    hybrid_scar_ids: Sequence[str] = (),
    automated_scar_ids: Sequence[str] = (),
    candidates: Optional[Sequence[Dict[str, Any]]] = None,
    ticket_id: str = "",
    transcript_path: str = "",
    autopilot_mode: bool = False,
) -> ScarMiningReceipt:
  """Validates closeout rules, runs Target 90 audit, and seals ``90_scar_mining_receipt.json``.

  Enforces 1-to-1 per-candidate ``axisTriage`` coverage matching
  ``report.regret_signal_count`` for all caught issues (``1..N``), supports
  mixed dispositions including ``hybrid``, ``automated``, and
  ``already_handled`` via ``candidates``, preserves single-candidate ergonomics
  when ``regret_signal_count == 1``, preserves ``session_audit`` (GH-419), and
  verifies post-T90 human confirmation and 1-to-1 ``ask_question`` coverage
  strictly over actionable candidates whenever any actionable candidate is
  dismissed (GH-414, GH-427, GH-531, GH-541).

  Args:
    state_dir: Path to ``.workflow/state``.
    disposition: One of ``no_scars``, ``saved``, ``hybrid``, ``automated``,
      ``dismissed``, or ``already_handled``. May be empty when ``candidates``
      is provided so top-level disposition is derived automatically.
    reason: Concise explanation (or plain-English summary for single-item
      ``already_handled``) for the closeout decision.
    axis: Tri-Axis token (``axis1``, ``axis2``, ``axis3a``, ``axis3b``);
      required for single-candidate ``dismissed`` or ``already_handled``.
    reference: Concrete PR/test path or open issue ID reference; required for
      single-candidate ``disposition == "already_handled"``.
    saved_scar_ids: Scar IDs persisted during Target 90 when ``disposition == "saved"``.
    hybrid_scar_ids: Scar IDs transitioned to ``hybrid`` when ``disposition == "hybrid"``.
    automated_scar_ids: Scar IDs transitioned to ``automated`` when ``disposition == "automated"``.
    candidates: Optional sequence of per-candidate triage dictionaries covering
      candidate indices ``1..N`` (required when ``regret_signal_count >= 2``).
    ticket_id: Optional explicit ticket ID override.
    transcript_path: Optional transcript JSONL path for dismissal verification.
    autopilot_mode: When True, skips interactive lesson triage strictly if
      verified human-armed Post-Commit Autopilot is active (GH-590).

  Returns:
    The persisted ``ScarMiningReceipt`` instance.

  Raises:
    CloseoutValidationError: If disposition, Tri-Axis token, reason, reference,
      or 1-to-1 per-candidate coverage rules are violated (subclass of
      ``ValueError``, ``exit_code == 2``).
    CloseoutCoverageError: If any dismissed actionable candidate lacks
      sufficient post-T90 human confirmation or ``ask_question`` coverage
      (subclass of ``PermissionError``, ``exit_code == 2``).
  """
  clean_disp = str(disposition or "").strip().lower()
  if clean_disp and clean_disp not in VALID_CLOSEOUT_DISPOSITIONS:
    raise CloseoutValidationError(
        f"Invalid closeout disposition '{disposition}'. Expected one of: "
        f"{', '.join(VALID_CLOSEOUT_DISPOSITIONS)}."
    )

  clean_reason = str(reason or "").strip()
  clean_axis = str(axis or "").strip().lower()
  clean_reference = str(reference or "").strip()
  explicit_ids_by_disp: Dict[str, List[str]] = {
      "saved": [str(x).strip().upper() for x in saved_scar_ids if str(x).strip()],
      "hybrid": [str(x).strip().upper() for x in hybrid_scar_ids if str(x).strip()],
      "automated": [
          str(x).strip().upper() for x in automated_scar_ids if str(x).strip()
      ],
  }

  report = _audit_target90_core(state_dir, transcript_path=transcript_path)
  eff_ticket_id = (
      canonicalize_ticket_id(ticket_id) if ticket_id else report.ticket_id
  )

  has_deferred_candidate = candidates is not None and any(
      isinstance(item, dict)
      and str(item.get("disposition") or "").strip().lower()
      == "autopilot_deferred"
      for item in candidates
  )
  if not autopilot_mode and (
      clean_disp == "autopilot_deferred" or has_deferred_candidate
  ):
    raise CloseoutCoverageError(
        "BLOCKED: [SCAR-PROC-0102] TARGET90_AUTOPILOT_NOT_ARMED: Cannot seal"
        " disposition='autopilot_deferred' without --autopilot and verified"
        " human-armed Post-Commit Autopilot in .workflow/state/approvals.json."
    )

  if autopilot_mode:
    from lib.guards.turn_boundary import is_verified_autopilot_armed

    if not is_verified_autopilot_armed(
        state_dir, transcript_path=transcript_path
    ):
      raise CloseoutCoverageError(
          "BLOCKED: [SCAR-PROC-0102] TARGET90_AUTOPILOT_NOT_ARMED: Cannot run"
          " Target 90 closeout with --autopilot unless verified human-armed"
          " Post-Commit Autopilot is active in .workflow/state/approvals.json."
      )
    if candidates is None and not clean_disp:
      if report.regret_signal_count == 0:
        clean_disp = "no_scars"
        if not clean_reason:
          clean_reason = (
              "Post-commit autopilot closeout (zero caught issues)."
          )
      else:
        clean_disp = "autopilot_deferred"
        if not clean_reason:
          clean_reason = (
              "Post-commit autopilot closeout (earlier-round regret items"
              " deferred for optional offline review under autopilot policy)."
          )
        ref_label = eff_ticket_id or "post-commit-autopilot"
        candidates = [
            {
                "candidateIndex": idx,
                "axis": DEFERRED_AXIS,
                "disposition": "autopilot_deferred",
                "autopilotDeferred": True,
                "summary": (
                    _concise_signal_detail(sig)
                    or f"Earlier-round item {idx} resolved before merge."
                ),
                "reference": ref_label,
                "reason": clean_reason,
            }
            for idx, sig in enumerate(report.regret_signals, start=1)
        ]

  if clean_axis and clean_axis not in VALID_TRI_AXIS:
    raise CloseoutValidationError(
        f"Invalid Tri-Axis value '{axis}'. Expected one of: "
        f"{', '.join(VALID_TRI_AXIS)}."
    )

  axis_entries: Tuple[Dict[str, Any], ...] = ()
  clean_ids_by_disp: Dict[str, Tuple[str, ...]] = {
      key: tuple(vals) for key, vals in explicit_ids_by_disp.items()
  }

  if candidates is not None:
    if clean_disp == "no_scars":
      raise CloseoutValidationError(
          "Cannot combine --no-scars with per-candidate triage entries."
      )
    if clean_reference:
      raise CloseoutValidationError(
          "Do not combine top-level --reference with per-candidate triage "
          "entries. Place reference inside each already_handled candidate."
      )
    axis_entries, cand_ids_by_disp = _normalize_candidate_entries(
        candidates, report.regret_signal_count, clean_reason
    )
    cand_disps = {entry["disposition"] for entry in axis_entries}
    if not clean_disp:
      for pref in (
          *_SCAR_ID_DISPOSITIONS,
          "dismissed",
          "already_handled",
          "autopilot_deferred",
      ):
        if pref in cand_disps:
          clean_disp = pref
          break
    elif clean_disp == "already_handled" and cand_disps != {"already_handled"}:
      raise CloseoutValidationError(
          "Top-level --already-handled cannot be combined with actionable "
          "saved, hybrid, automated, or dismissed candidates."
      )
    elif clean_disp == "autopilot_deferred" and cand_disps != {
        "autopilot_deferred"
    }:
      raise CloseoutValidationError(
          "Top-level autopilot_deferred requires every candidate entry to "
          "have disposition='autopilot_deferred'."
      )
    elif clean_disp == "dismissed" and (
        any(d in cand_disps for d in _SCAR_ID_DISPOSITIONS)
        or "dismissed" not in cand_disps
    ):
      raise CloseoutValidationError(
          "Top-level --dismissed requires at least one dismissed candidate and "
          "cannot be combined with saved, hybrid, or automated candidates."
      )
    elif clean_disp in _SCAR_ID_DISPOSITIONS and not cand_ids_by_disp[clean_disp]:
      raise CloseoutValidationError(
          f"Closeout with --{clean_disp} requires at least one {clean_disp} candidate scarId."
      )

    for key in _SCAR_ID_DISPOSITIONS:
      extra = [
          sid
          for sid in explicit_ids_by_disp[key]
          if sid not in cand_ids_by_disp[key]
      ]
      if extra:
        raise CloseoutValidationError(
            f"Explicit {key}_scar_ids do not match per-candidate {key} entries: "
            f"{', '.join(extra)}."
        )
    clean_ids_by_disp = cand_ids_by_disp
  else:
    if not clean_disp:
      raise CloseoutValidationError(
          "Closeout requires a disposition (--no-scars, --saved, --hybrid, "
          "--automated, --dismissed, --already-handled) or "
          "per-candidate triage (--candidate / --triage-json)."
      )
    if clean_reference and clean_disp != "already_handled":
      raise CloseoutValidationError(
          f"Closeout with --{clean_disp.replace('_', '-')} must not specify "
          "--reference. Pass --reference only with --already-handled."
      )
    has_any_explicit_ids = any(explicit_ids_by_disp.values())
    if has_any_explicit_ids and clean_disp in (
        "no_scars",
        "dismissed",
        "already_handled",
        "autopilot_deferred",
    ):
      raise CloseoutValidationError(
          f"Closeout with --{clean_disp.replace('_', '-')} must not specify "
          "--scar-id, saved_scar_ids, hybrid_scar_ids, or automated_scar_ids."
      )
    if clean_disp == "autopilot_deferred":
      raise CloseoutValidationError(
          "Explicit aggregate disposition='autopilot_deferred' is not allowed "
          "without per-candidate entries. Pass --autopilot without explicit "
          "disposition flags so autopilot populates deferred candidates automatically."
      )
    if clean_disp in _SCAR_ID_DISPOSITIONS:
      for other_key in _SCAR_ID_DISPOSITIONS:
        if other_key != clean_disp and explicit_ids_by_disp[other_key]:
          raise CloseoutValidationError(
              f"Closeout with --{clean_disp} must not specify {other_key}_scar_ids."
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
          "--candidate <index>:<disposition>:<axis>[:<scar-id-or-reference>] "
          "or --triage-json <path>."
      )
    elif clean_disp == "already_handled":
      if report.regret_signal_count == 0:
        raise CloseoutValidationError(
            "Cannot seal closeout as --already-handled when regretSignalCount is 0. "
            "Use --no-scars instead."
        )
      if not clean_axis:
        raise CloseoutValidationError(
            "Closeout with --already-handled requires --axis "
            f"({', '.join(VALID_TRI_AXIS)})."
        )
      if not clean_reference:
        raise CloseoutValidationError(
            "Closeout with --already-handled requires a non-empty --reference "
            "(PR/test path or open issue ID)."
        )
      if not clean_reason:
        raise CloseoutValidationError(
            "Closeout with --already-handled requires a non-empty --reason "
            "containing a concise plain-English summary."
        )
    elif clean_disp in _SCAR_ID_DISPOSITIONS:
      if not clean_ids_by_disp[clean_disp]:
        raise CloseoutValidationError(
            f"Closeout with --{clean_disp} requires at least one --scar-id."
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
      if clean_disp == "already_handled":
        single_entry: Dict[str, Any] = {
            "candidateIndex": 1,
            "axis": clean_axis,
            "disposition": clean_disp,
            "summary": clean_reason,
            "reference": clean_reference,
            "reason": f"Already handled ({clean_reference}): {clean_reason}",
        }
      else:
        single_entry = {
            "axis": clean_axis,
            "disposition": clean_disp,
            "reason": clean_reason or f"Closed out with {clean_disp}.",
        }
        if report.regret_signal_count == 1:
          single_entry["candidateIndex"] = 1
        if clean_disp in _SCAR_ID_DISPOSITIONS and clean_ids_by_disp[clean_disp]:
          single_entry["scarId"] = clean_ids_by_disp[clean_disp][0]
      axis_entries = (single_entry,)

  actionable_count = sum(
      1
      for entry in axis_entries
      if str(entry.get("disposition") or "").strip().lower()
      not in ("already_handled", "autopilot_deferred")
  )
  has_dismissed_candidate = clean_disp == "dismissed" or any(
      str(entry.get("disposition") or "").strip().lower() == "dismissed"
      for entry in axis_entries
  )
  if report.regret_signal_count > 0 and actionable_count > 0 and has_dismissed_candidate:
    verified, err_msg = verify_human_dismissal_turn(
        transcript_path,
        state_dir=state_dir,
        expected_question_count=actionable_count,
    )
    if not verified:
      raise CloseoutCoverageError(err_msg)

  from lib.packs.compliance import load_pack_feedback

  recorded_pack_feedback = tuple(
      item.to_dict() for item in load_pack_feedback(state_dir)
  )

  sealed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
  receipt = ScarMiningReceipt(
      schema_version=SCAR_MINING_RECEIPT_SCHEMA_VERSION,
      ticket_id=eff_ticket_id,
      disposition=clean_disp,
      reason=clean_reason or f"Closed out via {clean_disp}.",
      regret_signal_count=report.regret_signal_count,
      axis_triage=axis_entries,
      saved_scar_ids=clean_ids_by_disp["saved"],
      hybrid_scar_ids=clean_ids_by_disp["hybrid"],
      automated_scar_ids=clean_ids_by_disp["automated"],
      scars_exposed=tuple(e.to_dict() for e in report.scars_exposed),
      critic_rounds=report.critic_rounds,
      critic_blockers=report.critic_blockers,
      bot_findings_accepted=report.bot_findings_accepted,
      retracted_premise_bounces=report.retracted_premise_bounces,
      tdd_forensic_anomalies=report.tdd_forensic_anomalies,
      sealed_at=sealed_at,
      session_audit=report.session_audit,
      query_relevance_deltas=report.query_relevance_deltas,
      pack_feedback=recorded_pack_feedback,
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

  scar_id_sets = {
      "saved": {s.upper() for s in receipt.saved_scar_ids},
      "hybrid": {s.upper() for s in receipt.hybrid_scar_ids},
      "automated": {s.upper() for s in receipt.automated_scar_ids},
  }
  scar_id_field_names = {
      "saved": "savedScarIds",
      "hybrid": "hybridScarIds",
      "automated": "automatedScarIds",
  }
  has_any_scar_ids = any(scar_id_sets.values())

  if receipt.disposition in _SCAR_ID_DISPOSITIONS and not scar_id_sets[receipt.disposition]:
    field_name = scar_id_field_names[receipt.disposition]
    return (
        False,
        f"Closeout receipt with disposition='{receipt.disposition}' requires non-empty {field_name}.",
        receipt,
    )
  if receipt.disposition == "no_scars" and has_any_scar_ids:
    return (
        False,
        "Closeout receipt with disposition='no_scars' must not contain scar ID lists.",
        receipt,
    )
  if receipt.disposition == "dismissed":
    if has_any_scar_ids:
      return (
          False,
          "Closeout receipt with disposition='dismissed' must not contain "
          "savedScarIds, hybridScarIds, or automatedScarIds.",
          receipt,
      )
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

  if receipt.disposition in ("already_handled", "autopilot_deferred"):
    if has_any_scar_ids:
      return (
          False,
          f"Closeout receipt with disposition='{receipt.disposition}' must not contain "
          "savedScarIds, hybridScarIds, or automatedScarIds.",
          receipt,
      )
    if not receipt.axis_triage:
      return (
          False,
          f"Closeout receipt with disposition='{receipt.disposition}' requires non-empty "
          "axisTriage entries with summary and reference fields.",
          receipt,
      )

  live_audit = _audit_target90_core(state_dir)
  expected_count = live_audit.regret_signal_count
  if receipt.disposition == "no_scars" and expected_count > 0:
    return (
        False,
        f"Closeout receipt claims 'no_scars', but {expected_count} "
        "objective regret signal(s) exist in .workflow/state/.",
        receipt,
    )
  if receipt.disposition in ("already_handled", "autopilot_deferred") and expected_count == 0:
    return (
        False,
        f"Closeout receipt claims '{receipt.disposition}', but zero objective regret "
        "signals exist in .workflow/state/. Use --no-scars instead.",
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
    seen_disps = set()
    for pos, item in enumerate(receipt.axis_triage, start=1):
      if not isinstance(item, dict):
        return (
            False,
            f"Closeout receipt axisTriage entry #{pos} must be a JSON object.",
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
      ax = str(item.get("axis") or "").strip().lower()
      if entry_disp == "autopilot_deferred":
        if ax != DEFERRED_AXIS:
          return (
              False,
              f"Closeout receipt axisTriage entry #{pos} with disposition='autopilot_deferred' "
              f"must use axis '{DEFERRED_AXIS}', not '{item.get('axis')}'.",
              receipt,
          )
      elif ax not in VALID_TRI_AXIS:
        return (
            False,
            f"Closeout receipt axisTriage entry #{pos} has invalid axis '{item.get('axis')}'.",
            receipt,
        )
      seen_disps.add(entry_disp)
      entry_scar_id = str(item.get("scarId") or "").strip().upper()
      if entry_disp in _SCAR_ID_DISPOSITIONS:
        expected_set = scar_id_sets[entry_disp]
        field_name = scar_id_field_names[entry_disp]
        if not expected_set:
          return (
              False,
              f"Closeout receipt has a {entry_disp} candidate entry without {field_name}.",
              receipt,
          )
        if expected_count >= 2 and (
            not entry_scar_id or entry_scar_id not in expected_set
        ):
          return (
              False,
              f"Closeout receipt axisTriage entry #{pos} with disposition='{entry_disp}' "
              f"requires a scarId present in {field_name}.",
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
      if entry_disp in ("already_handled", "autopilot_deferred"):
        if entry_scar_id:
          return (
              False,
              f"Closeout receipt axisTriage entry #{pos} with disposition='{entry_disp}' "
              f"must not specify scarId '{entry_scar_id}'.",
              receipt,
          )
        if not str(item.get("summary") or "").strip():
          return (
              False,
              f"Closeout receipt axisTriage entry #{pos} with disposition='{entry_disp}' "
              "requires a non-empty summary.",
              receipt,
          )
        if not str(item.get("reference") or "").strip():
          return (
              False,
              f"Closeout receipt axisTriage entry #{pos} with disposition='{entry_disp}' "
              "requires a non-empty reference.",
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

    if receipt.disposition in ("already_handled", "autopilot_deferred") and seen_disps != {
        receipt.disposition
    }:
      return (
          False,
          f"Closeout receipt with disposition='{receipt.disposition}' requires every "
          f"axisTriage entry to have disposition='{receipt.disposition}'.",
          receipt,
      )
    if receipt.disposition == "dismissed" and (
        any(d in seen_disps for d in _SCAR_ID_DISPOSITIONS)
        or "dismissed" not in seen_disps
    ):
      return (
          False,
          "Closeout receipt with disposition='dismissed' requires at least one "
          "dismissed candidate entry and forbids saved, hybrid, or automated entries.",
          receipt,
      )
    if receipt.disposition in _SCAR_ID_DISPOSITIONS and receipt.disposition not in seen_disps:
      return (
          False,
          f"Closeout receipt with disposition='{receipt.disposition}' requires at least one "
          f"{receipt.disposition} candidate entry in axisTriage.",
          receipt,
      )

  return True, "", receipt

"""Pure deterministic Markdown renderers for canonical Makeflow JSON reports (GH-281).

Renders human-readable `.md` views from validated JSON payloads for Target 15
archaeology receipts, Target 30 TDD reports, Target 40 critic reviews, and
Target 70 bot triage reports while preserving fenced code blocks cleanly per
SCAR-LOCAL-DATA-0001. This is a pure leaf module with zero upward imports.
"""

import re
from typing import Any, List, Mapping, Optional, Sequence, Tuple

CANONICAL_SIX_PILLAR_HEADINGS: Tuple[str, ...] = (
    "### 1. Intent",
    "### 2. Verification",
    "### 3. Architecture",
    "### 4. Blast Radius",
    "### 5. Reviewer Defense",
    "### 6. Immune Defenses & Crash Antibodies",
)

PILLAR_KEY_ORDER: Tuple[Tuple[str, str], ...] = (
    ("intent", "### 1. Intent"),
    ("verification", "### 2. Verification"),
    ("architecture", "### 3. Architecture"),
    ("blast_radius", "### 4. Blast Radius"),
    ("reviewer_defense", "### 5. Reviewer Defense"),
    ("immune_defenses", "### 6. Immune Defenses & Crash Antibodies"),
)

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")


def ensure_balanced_fences(text: str) -> str:
  """Preserves fenced code blocks and closes any unterminated fence safely.

  Tracks active CommonMark fence character and length across lines
  (SCAR-LOCAL-DATA-0001). Indentation, blank lines, and embedded ``---`` or
  ``## `` lines inside valid fences remain verbatim. Closing fences must have
  at most three leading spaces per CommonMark 4.5. If prose leaves a fence
  unclosed, appends the matching closing fence so subsequent headings are
  never swallowed.

  Args:
    text: Raw Markdown prose string.

  Returns:
    Normalized prose string with balanced code fences and no trailing blank
    padding.
  """
  if not text:
    return ""
  normalized = text.replace("\r\n", "\n").strip("\n")
  if not normalized:
    return ""

  fence_char: Optional[str] = None
  fence_len = 0
  for line in normalized.splitlines():
    if fence_char is None:
      m_open = _FENCE_OPEN_RE.match(line)
      if m_open:
        marker = m_open.group(1)
        rest = m_open.group(2)
        if marker[0] == "`" and "`" in rest:
          continue
        fence_char = marker[0]
        fence_len = len(marker)
    else:
      m_close = _FENCE_CLOSE_RE.match(line)
      if (
          m_close
          and m_close.group(1)[0] == fence_char
          and len(m_close.group(1)) >= fence_len
      ):
        fence_char = None
        fence_len = 0

  if fence_char is not None:
    return f"{normalized}\n{fence_char * fence_len}"
  return normalized


def _single_line_cell(value: Any) -> str:
  """Formats a scalar value safely for single-line Markdown table cells.

  Args:
    value: Raw value to render inside a Markdown table cell.

  Returns:
    Single-line string with pipe characters escaped.
  """
  cleaned = " ".join(str(value or "").splitlines()).strip()
  return cleaned.replace("|", "\\|")


def _append_advisory_diagnostics_table(
    lines: List[str],
    diagnostics: Sequence[Mapping[str, Any]],
    *,
    heading: str,
) -> None:
  """Appends a Markdown table summarizing non-blocking advisory diagnostics."""
  valid = [d for d in diagnostics if isinstance(d, Mapping)]
  if not valid:
    return
  lines.extend([
      heading,
      "",
      "| Pack ID | Kind | Source | Detail |",
      "| :--- | :--- | :--- | :--- |",
  ])
  for diag in valid:
    pack_id = _single_line_cell(diag.get("packId"))
    kind = _single_line_cell(diag.get("kind"))
    if kind == "semgrep_finding":
      loc = f"{diag.get('path') or ''}:{diag.get('line') or 0}"
      rule_id = str(diag.get("ruleId") or "")
      source = f"{rule_id} ({loc})" if rule_id else loc
      detail = str(diag.get("message") or "")
    elif kind == "gate_failure":
      gate_id = str(diag.get("gateId") or "")
      exit_code = diag.get("exitCode")
      suffix = " (timed out)" if diag.get("timedOut") else f" (exit {exit_code})"
      source = f"{gate_id}{suffix}"
      detail = str(diag.get("detail") or "")
    else:
      source = "semgrep"
      detail = str(diag.get("detail") or "")
    lines.append(
        f"| `{pack_id}` "
        f"| `{kind}` "
        f"| `{_single_line_cell(source)}` "
        f"| {_single_line_cell(detail)} |"
    )
  lines.append("")


def render_advisory_pack_report_markdown(
    pack_compliance: Mapping[str, Any],
    *,
    tree_hash: str = "",
    head_sha: str = "",
) -> str:
  """Renders a deterministic advisory Scar Pack report from compliance JSON.

  Produces ``.workflow/state/30_advisory_pack_report.md`` directly from sealed
  ``packCompliance`` diagnostics so agents mirror the verified file instead of
  rewriting advisory errors from chat context.

  Args:
    pack_compliance: Structured ``packCompliance`` dictionary containing
      non-empty ``advisoryDiagnostics``.
    tree_hash: Optional Git working-tree Merkle hash sealed in the receipt.
    head_sha: Optional Git HEAD commit SHA sealed in the receipt.

  Returns:
    Canonical Markdown document ending with a trailing newline.
  """
  raw_diags = pack_compliance.get("advisoryDiagnostics")
  diagnostics = (
      [d for d in raw_diags if isinstance(d, Mapping)]
      if isinstance(raw_diags, list)
      else []
  )
  semgrep_errors = [d for d in diagnostics if d.get("kind") == "semgrep_error"]
  gate_failures = [d for d in diagnostics if d.get("kind") == "gate_failure"]
  semgrep_findings = [
      d for d in diagnostics if d.get("kind") == "semgrep_finding"
  ]

  lines: List[str] = [
      "# 30_advisory_pack_report: Advisory Scar Pack Warnings and Crashes",
      "",
      "This report records non-blocking Scar Pack diagnostics captured during `verify-regression`.",
      "Its SHA-256 digest is sealed inside `.workflow/state/30_regression_receipt.json`.",
      "",
      f"- **Total Advisory Diagnostics**: {len(diagnostics)}",
      f"- **Semgrep Engine Crashes**: {len(semgrep_errors)}",
      f"- **Advisory Custom Gate Failures**: {len(gate_failures)}",
      f"- **Advisory Semgrep Findings**: {len(semgrep_findings)}",
  ]
  if tree_hash:
    lines.append(f"- **Sealed Tree Hash**: `{_single_line_cell(tree_hash)}`")
  if head_sha:
    lines.append(f"- **Sealed HEAD SHA**: `{_single_line_cell(head_sha)}`")
  lines.append("")
  for heading, group in (
      ("## Semgrep Engine Crashes", semgrep_errors),
      ("## Advisory Custom Gate Failures", gate_failures),
      ("## Advisory Semgrep Findings", semgrep_findings),
  ):
    if group:
      _append_advisory_diagnostics_table(lines, group, heading=heading)

  lines.extend([
      "## Recommended Follow-Up",
      "",
      "- Review each advisory crash or finding above before committing.",
      "- To flag stale or broken pack rules at Target 90, run `python3 scripts/scar_miner.py pack-feedback`.",
      "- Full pack compliance tables also appear under `## Pack Compliance Audit` in `.workflow/state/40_critic_review.md`.",
  ])
  return "\n".join(lines).rstrip() + "\n"


def _append_pack_compliance_section(
    lines: List[str], payload: Mapping[str, Any]
) -> None:
  """Appends an optional ``## Pack Compliance Audit`` section when packs are active."""
  compliance = payload.get("packCompliance")
  if not isinstance(compliance, Mapping) or not compliance:
    return
  active_packs = compliance.get("activePacks") or []
  skipped_packs = compliance.get("skippedPacks") or []
  lang_coverage = compliance.get("languageCoverage") or []
  waivers = compliance.get("waivers") or []
  advisory_diags = compliance.get("advisoryDiagnostics") or []
  if not (
      active_packs or skipped_packs or lang_coverage or waivers or advisory_diags
  ):
    return

  lines.extend(["", "## Pack Compliance Audit", ""])

  if isinstance(active_packs, list) and active_packs:
    lines.extend([
        "### Active Packs",
        "",
        "| Pack ID | Version | Enforcement | Manifest SHA-256 | Semgrep Summary | Gate Exit Codes |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ])
    for ap in active_packs:
      if not isinstance(ap, Mapping):
        continue
      sem = ap.get("semgrep") if isinstance(ap.get("semgrep"), Mapping) else {}
      sem_status = str(sem.get("status") or "N/A")
      sem_rules = sem.get("rulesCount", 0)
      sem_block = sem.get("blockingFindings", 0)
      sem_adv = sem.get("advisoryFindings", 0)
      sem_cell = f"{sem_status} (rules={sem_rules}, blocking={sem_block}, advisory={sem_adv})"

      gates = ap.get("gates") if isinstance(ap.get("gates"), list) else []
      gate_parts: List[str] = []
      for g in gates:
        if not isinstance(g, Mapping):
          continue
        gid = str(g.get("id") or "")
        gstat = str(g.get("status") or "")
        gexit = g.get("exitCode")
        gate_parts.append(f"{gid}:{gstat}({gexit})")
      gates_cell = ", ".join(gate_parts) if gate_parts else "none"

      lines.append(
          f"| `{_single_line_cell(ap.get('id'))}` "
          f"| `{_single_line_cell(ap.get('version'))}` "
          f"| `{_single_line_cell(ap.get('enforcement'))}` "
          f"| `{_single_line_cell(ap.get('manifestSha256'))}` "
          f"| {_single_line_cell(sem_cell)} "
          f"| `{_single_line_cell(gates_cell)}` |"
      )
    lines.append("")

  if isinstance(skipped_packs, list) and skipped_packs:
    lines.extend([
        "### Skipped Packs",
        "",
        "| Pack ID | Reason Code | Reason |",
        "| :--- | :--- | :--- |",
    ])
    for sp in skipped_packs:
      if not isinstance(sp, Mapping):
        continue
      lines.append(
          f"| `{_single_line_cell(sp.get('id'))}` "
          f"| `{_single_line_cell(sp.get('reasonCode'))}` "
          f"| {_single_line_cell(sp.get('reason'))} |"
      )
    lines.append("")

  if isinstance(lang_coverage, list) and lang_coverage:
    lines.extend([
        "### Per-Language Enforcement Coverage",
        "",
        "| Language | Semgrep AST | Gates | Scars | Critic Rubric | Coverage Disclosure |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ])
    for cov in lang_coverage:
      if not isinstance(cov, Mapping):
        continue
      lines.append(
          f"| `{_single_line_cell(cov.get('language'))}` "
          f"| `{'yes' if cov.get('hasSemgrepAst') else 'no'}` "
          f"| `{'yes' if cov.get('hasGates') else 'no'}` "
          f"| `{'yes' if cov.get('hasScars') else 'no'}` "
          f"| `{'yes' if cov.get('hasCriticRubric') else 'no'}` "
          f"| {_single_line_cell(cov.get('disclosure'))} |"
      )
    lines.append("")

  if isinstance(advisory_diags, list) and advisory_diags:
    _append_advisory_diagnostics_table(
        lines,
        advisory_diags,
        heading="### Advisory Pack Warnings and Crashes",
    )

  if isinstance(waivers, list) and waivers:
    lines.extend([
        "### Approved Deviations and Waivers",
        "",
        "| Pack ID | Rule ID | Rationale | Approving Human Authority |",
        "| :--- | :--- | :--- | :--- |",
    ])
    for w in waivers:
      if not isinstance(w, Mapping):
        continue
      lines.append(
          f"| `{_single_line_cell(w.get('packId'))}` "
          f"| `{_single_line_cell(w.get('ruleId'))}` "
          f"| {_single_line_cell(w.get('rationale'))} "
          f"| {_single_line_cell(w.get('approver'))} |"
      )


def _append_scar_relevance_section(
    lines: List[str], payload: Mapping[str, Any]
) -> None:
  """Appends an optional ``## Scar Relevance Feedback`` Markdown table."""
  entries = payload.get("scar_relevance")
  if not isinstance(entries, list) or not entries:
    return
  lines.extend([
      "",
      "## Scar Relevance Feedback",
      "",
      "| Query | Scar ID | Relevance |",
      "| :--- | :--- | :--- |",
  ])
  for item in entries:
    if not isinstance(item, Mapping):
      continue
    label = "relevant" if item.get("relevant") is True else "irrelevant"
    lines.append(
        f"| `{_single_line_cell(item.get('query'))}` "
        f"| `{_single_line_cell(item.get('scar_id'))}` "
        f"| `{label}` |"
    )


def render_archaeology_markdown(payload: Mapping[str, Any]) -> str:
  """Renders ``15_archaeology_receipt.md`` from a validated archaeology payload.

  Args:
    payload: Validated Target 15 archaeology JSON dictionary.

  Returns:
    Deterministic UTF-8 Markdown ending with a single newline.
  """
  ticket_id = str(payload.get("ticket_id") or "").strip()
  hosting_mode = str(payload.get("hosting_mode") or "").strip()
  subprojects = payload.get("subprojects") or []
  belnap_facts = payload.get("belnap_facts") or []
  testing_strategy = payload.get("testing_strategy") or {}
  consulted_refs = payload.get("consulted_references") or []
  applicable_scars = payload.get("applicable_scars") or []
  historical_precedents = payload.get("historical_precedents") or []
  notes = ensure_balanced_fences(str(payload.get("notes") or ""))

  lines: List[str] = [
      "# Target 15: Repository Archaeology Receipt",
      "",
      f"- **Ticket**: `{ticket_id}`",
      f"- **HOSTING_MODE**: `{hosting_mode}`",
      "",
      "## Subprojects",
      "",
  ]
  if subprojects:
    for sub in subprojects:
      lines.append(f"- `{sub}`")
  else:
    lines.append("- None")

  lines.extend([
      "",
      "## Belnap Epistemic Facts",
      "",
  ])
  if belnap_facts:
    lines.extend([
        "| Truth State | Claim | Evidence |",
        "| :--- | :--- | :--- |",
    ])
    for fact in belnap_facts:
      lines.append(
          f"| `{_single_line_cell(fact.get('truth_state'))}` "
          f"| {_single_line_cell(fact.get('claim'))} "
          f"| `{_single_line_cell(fact.get('evidence'))}` |"
      )
  else:
    lines.append("- None")

  lines.extend([
      "",
      "## Testing Strategy",
      "",
      f"- **Failure Mechanism**: {_single_line_cell(testing_strategy.get('failure_mechanism'))}",
      f"- **Burden Balance**: {_single_line_cell(testing_strategy.get('burden_balance'))}",
      "",
      "### Given-When-Then Scenarios",
      "",
  ])
  scenarios = testing_strategy.get("scenarios") or []
  if scenarios:
    for idx, scenario in enumerate(scenarios, start=1):
      lines.append(f"{idx}. {_single_line_cell(scenario)}")
  else:
    lines.append("- None")

  lines.extend([
      "",
      "## Consulted References",
      "",
  ])
  if consulted_refs:
    for ref in consulted_refs:
      lines.append(f"- `{ref}`")
  else:
    lines.append("- None")

  lines.extend([
      "",
      "## Applicable Synthetic Scars",
      "",
  ])
  if applicable_scars:
    for scar in applicable_scars:
      lines.append(
          f"- **`{scar.get('id')}`**: {_single_line_cell(scar.get('probe'))}"
      )
  else:
    lines.append("- None")

  if historical_precedents:
    lines.extend([
        "",
        "## Historical Precedents (Chesterton's Fence)",
        "",
        "| Path | Disposition | Commits | Purpose Contract |",
        "| :--- | :--- | :--- | :--- |",
    ])
    for item in historical_precedents:
      commits_list = item.get("commits") or []
      commits_cell = ", ".join(_single_line_cell(c) for c in commits_list)
      lines.append(
          f"| `{_single_line_cell(item.get('path'))}` "
          f"| `{_single_line_cell(item.get('disposition'))}` "
          f"| {commits_cell} "
          f"| {_single_line_cell(item.get('purpose_contract'))} |"
      )

  if notes:
    lines.extend(["", "## Notes", "", notes])

  _append_scar_relevance_section(lines, payload)

  return "\n".join(lines) + "\n"


def render_tdd_report_markdown(payload: Mapping[str, Any]) -> str:
  """Renders ``30_tdd_report.md`` from a validated Target 30 TDD payload.

  Args:
    payload: Validated Target 30 TDD report JSON dictionary.

  Returns:
    Deterministic UTF-8 Markdown ending with a single newline.
  """
  ticket_id = str(payload.get("ticket_id") or "").strip()
  changed_files = payload.get("changed_files") or []
  test_commands = payload.get("test_commands_run") or []
  applied_scars = payload.get("applied_scars") or []
  summary = ensure_balanced_fences(str(payload.get("summary") or ""))

  lines: List[str] = [
      "# Target 30: TDD Implementation Report",
      "",
      f"- **Ticket**: `{ticket_id}`",
      "",
      "## Summary",
      "",
      summary,
      "",
      "## Changed Files",
      "",
  ]
  if changed_files:
    for path in changed_files:
      lines.append(f"- `{path}`")
  else:
    lines.append("- None")

  lines.extend([
      "",
      "## Test Commands Run",
      "",
  ])
  if test_commands:
    lines.extend([
        "| Phase | Exit Code | Command |",
        "| :--- | :--- | :--- |",
    ])
    for entry in test_commands:
      lines.append(
          f"| `{_single_line_cell(entry.get('phase'))}` "
          f"| `{entry.get('exit_code')}` "
          f"| `{_single_line_cell(entry.get('command'))}` |"
      )
  else:
    lines.append("- None")

  lines.extend([
      "",
      "## Applied Synthetic Scars",
      "",
  ])
  if applied_scars:
    for scar_id in applied_scars:
      lines.append(f"- `{scar_id}`")
  else:
    lines.append("- None")

  _append_scar_relevance_section(lines, payload)

  return "\n".join(lines) + "\n"


def render_critic_review_markdown(payload: Mapping[str, Any]) -> str:
  """Renders ``40_critic_review_round<N>.md`` / ``40_critic_review.md`` from JSON.

  Emits the exact six canonical H3 headings in order with fence-safe prose
  bodies followed by the exact binary ``VERDICT:`` header required by
  ``lib.gates.review_promotion.validate_critic_review_text``.

  Args:
    payload: Validated Target 40 critic review JSON dictionary.

  Returns:
    Deterministic UTF-8 Markdown ending with a single newline.
  """
  round_num = int(payload["round"])
  verdict = str(payload["verdict"]).strip()
  pillars = payload["pillars"]
  blockers = payload.get("blockers") or []
  nbos = payload.get("non_blocking_observations") or []
  pillar_summaries = payload.get("pillar_summaries") or {}

  lines: List[str] = [
      f"# Adversarial Code Review - Round {round_num}",
      "",
  ]
  audit_scope = payload.get("auditScope")
  base_tree = payload.get("baseTreeSha")
  target_tree = payload.get("targetTreeSha")
  if isinstance(audit_scope, str) and audit_scope.strip():
    scope_line = f"- **Audit Scope**: `{_single_line_cell(audit_scope)}`"
    if (
        isinstance(base_tree, str)
        and base_tree.strip()
        and isinstance(target_tree, str)
        and target_tree.strip()
    ):
      scope_line += (
          f" (`{_single_line_cell(base_tree)}`"
          f" -> `{_single_line_cell(target_tree)}`)"
      )
    lines.extend([scope_line, ""])
  for key, heading in PILLAR_KEY_ORDER:
    prose = ensure_balanced_fences(str(pillars[key]))
    lines.append(heading)
    lines.append("")
    lines.append(prose)
    lines.append("")

  blocker_count = len(blockers)
  if verdict == "APPROVED":
    verdict_line = "VERDICT: APPROVED (0 BLOCKERS)"
  else:
    unit = "BLOCKER" if blocker_count == 1 else "BLOCKERS"
    verdict_line = f"VERDICT: REJECTED ({blocker_count} {unit})"
  lines.append(verdict_line)

  if blockers:
    lines.extend(["", "## Blockers", ""])
    for blocker in blockers:
      lines.extend([
          f"- **ID**: `{_single_line_cell(blocker.get('id'))}`",
          f"  - **Pillar**: {_single_line_cell(blocker.get('pillar'))}",
          f"  - **Location**: `{_single_line_cell(blocker.get('location'))}`",
          f"  - **Wound**: {_single_line_cell(blocker.get('wound'))}",
          f"  - **Trap**: {_single_line_cell(blocker.get('trap'))}",
          f"  - **Diagnostic Invariant**: {_single_line_cell(blocker.get('diagnostic_invariant'))}",
      ])

  if nbos:
    lines.extend([
        "",
        "## Non-Blocking Observations (SCAR-PROC-0108)",
        "",
    ])
    for nbo in nbos:
      lines.extend([
          f"- **ID**: `{_single_line_cell(nbo.get('id'))}`",
          f"  - **Pillar**: {_single_line_cell(nbo.get('pillar'))}",
          f"  - **Location**: `{_single_line_cell(nbo.get('location'))}`",
          f"  - **Scope Relationship**: {_single_line_cell(nbo.get('relationship'))}",
          f"  - **Disposition**: `{_single_line_cell(nbo.get('disposition'))}`",
          f"  - **Observation**: {_single_line_cell(nbo.get('summary'))}",
          f"  - **Recommended Action**: {_single_line_cell(nbo.get('recommended_action'))}",
      ])

  if isinstance(pillar_summaries, Mapping) and pillar_summaries:
    lines.extend(["", "## Pillar Summaries", ""])
    for key, heading in PILLAR_KEY_ORDER:
      summary_val = pillar_summaries.get(key)
      if isinstance(summary_val, str) and summary_val.strip():
        lines.append(
            f"- **{heading.replace('### ', '')}**: {_single_line_cell(summary_val)}"
        )

  _append_pack_compliance_section(lines, payload)
  _append_scar_relevance_section(lines, payload)

  return "\n".join(lines) + "\n"


def _sanitize_non_ready_text(value: str) -> str:
  """Sanitizes non-ready Target 70 text so uppercase COMPLETE never appears."""
  return value.replace("COMPLETE", "Complete")


def render_bot_triage_markdown(payload: Mapping[str, Any]) -> str:
  """Renders ``70_bot_triage.md`` from a validated Target 70 triage payload.

  Renders optional ``session_status``, ``summary``, and ``parking`` fields
  deterministically while sanitizing uppercase ``COMPLETE`` whenever
  ``ready_to_land`` is False.

  Args:
    payload: Validated Target 70 bot triage JSON dictionary.

  Returns:
    Deterministic UTF-8 Markdown ending with a single newline.
  """
  hosting_mode = str(payload.get("hosting_mode") or "").strip()
  pr_number = payload.get("pr_number")
  ci_status = str(payload.get("ci_status") or "").strip()
  quiescence = bool(payload.get("quiescence_satisfied", False))
  ready = bool(payload.get("ready_to_land", False))
  checks = payload.get("checks") or []
  findings = payload.get("findings") or []
  session_status = str(payload.get("session_status") or "").strip()
  summary = str(payload.get("summary") or "").strip()
  parking = (
      payload.get("parking")
      if isinstance(payload.get("parking"), Mapping)
      else None
  )

  pr_url = str(parking.get("pr_url") or "").strip() if parking else ""
  if pr_url and pr_number is not None:
    pr_display = f"[#{pr_number}]({pr_url})"
  elif pr_number is not None:
    pr_display = f"#{pr_number}"
  else:
    pr_display = "None"

  lines: List[str] = [
      "# Target 70: Bot Quiescence and Triage Report",
      "",
      f"- **Hosting Mode**: `{hosting_mode}`",
      f"- **Pull Request**: {pr_display}",
      f"- **CI Status**: `{ci_status}`",
      f"- **Quiescence Satisfied**: `{'true' if quiescence else 'false'}`",
      f"- **Ready to Land**: `{'true' if ready else 'false'}`",
  ]
  if session_status:
    lines.append(f"- **Session Status**: `{session_status}`")
  if summary:
    lines.append(f"- **Summary**: {_single_line_cell(summary)}")
  reviewed_ids = payload.get("reviewed_comment_ids")
  if isinstance(reviewed_ids, list):
    lines.append(f"- **Reviewed Comment IDs**: {len(reviewed_ids)} recorded")

  if parking:
    status_label = str(parking.get("status_label") or "").strip()
    head_branch = str(parking.get("head_branch") or "").strip() or "unknown"
    raw_ci = str(parking.get("raw_ci_status") or "").strip() or "UNKNOWN"
    review_decision = (
        str(parking.get("review_decision") or "").strip() or "NONE"
    )
    approvals_count = int(parking.get("approvals_count", 0))
    required_approvals = int(parking.get("required_approvals", 0))
    require_codeowners = bool(parking.get("require_code_owner_reviews", False))
    pending_reviewers = parking.get("pending_reviewers") or []
    reviewers_str = (
        ", ".join(str(r) for r in pending_reviewers)
        if pending_reviewers
        else "None"
    )
    unresolved_threads = int(parking.get("unresolved_threads_count", 0))
    parked_at = str(parking.get("parked_at") or "").strip() or "unknown"
    last_checked = str(parking.get("last_checked_at") or "").strip() or "unknown"
    cron_expr = str(parking.get("cron_expression") or "").strip()
    cron_str = (
        f"`{cron_expr}`" if cron_expr else "On-demand (Target 00 resumption)"
    )
    lines.extend(["", "## Parking Details", ""])
    if status_label:
      lines.append(f"- **Status**: {_single_line_cell(status_label)}")
    lines.extend([
        f"- **Head Branch**: `{_single_line_cell(head_branch)}`",
        f"- **Raw CI Status**: `{_single_line_cell(raw_ci)}`",
        f"- **Review Decision**: `{_single_line_cell(review_decision)}`",
        f"- **Approvals**: {approvals_count}/{required_approvals}",
        f"- **CODEOWNERS Required**: {'yes' if require_codeowners else 'no'}",
        f"- **Pending Reviewers**: {_single_line_cell(reviewers_str)}",
        f"- **Unresolved Review Threads**: {unresolved_threads}",
        f"- **Parked At**: `{_single_line_cell(parked_at)}`",
        f"- **Last Checked**: `{_single_line_cell(last_checked)}`",
        f"- **Background Poll Schedule**: {cron_str}",
        "- **Resume Command**: `make -f .workflow/state/Makefile resume-parked`",
    ])

  lines.extend([
      "",
      "## Checks",
      "",
  ])
  if checks:
    lines.extend([
        "| Check | Status | Details |",
        "| :--- | :--- | :--- |",
    ])
    for chk in checks:
      lines.append(
          f"| {_single_line_cell(chk.get('name'))} "
          f"| `{_single_line_cell(chk.get('status'))}` "
          f"| {_single_line_cell(chk.get('details', ''))} |"
      )
  else:
    lines.append("- None")

  lines.extend([
      "",
      "## Findings",
      "",
  ])
  if findings:
    has_missed_critic = any(
        isinstance(f, Mapping) and str(f.get("missed_by_local_critic") or "").strip()
        for f in findings
    )
    if has_missed_critic:
      lines.extend([
          "| Source | Location | Action | Resolved | Summary | Rationale | Missed by Local Critic |",
          "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
      ])
    else:
      lines.extend([
          "| Source | Location | Action | Resolved | Summary | Rationale |",
          "| :--- | :--- | :--- | :--- | :--- | :--- |",
      ])
    for finding in findings:
      resolved_str = "true" if finding.get("resolved", False) else "false"
      row = (
          f"| {_single_line_cell(finding.get('source'))} "
          f"| `{_single_line_cell(finding.get('location'))}` "
          f"| `{_single_line_cell(finding.get('action'))}` "
          f"| `{resolved_str}` "
          f"| {_single_line_cell(finding.get('summary'))} "
          f"| {_single_line_cell(finding.get('rationale'))} |"
      )
      if has_missed_critic:
        missed_val = str(finding.get("missed_by_local_critic") or "").strip() or "-"
        row += f" {_single_line_cell(missed_val)} |"
      lines.append(row)
  else:
    lines.append("- None")

  rendered = "\n".join(lines) + "\n"
  if not ready:
    return _sanitize_non_ready_text(rendered)
  return rendered

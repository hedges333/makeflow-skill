"""Scar Pack compliance audit receipts, coverage disclosures, waivers, and feedback (GH-682).

Assembles canonical structured compliance metadata shared across
``30_regression_receipt.json``, ``40_critic_review.md``, and ``approvals.json``
(SCAR-ARCH-0010), computes explicit per-language enforcement coverage levels
(``Semgrep AST`` vs ``gates`` vs ``scars + critic_rubric``), enforces pack
``waiverPolicy`` fail-closed, suggests installed packs during Target 15, and
records Target 90 stale or contradicted pack feedback without auto-creating
remote issues (SCAR-PROC-0108).
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import os
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from lib.active_state import atomic_write_text
from lib.config.agent_paths import PathContext, resolve_path_context, safe_abspath
from lib.config.normalizers import expand_user_path
from lib.packs.discovery import (
    DiscoveredPack,
    discover_installed_packs,
    load_ticket_packs,
)
from lib.packs.gates import (
    GATE_STATUS_SKIPPED,
    PackGateOutcome,
    PackGateSuiteResult,
    run_pack_gates,
)
from lib.packs.manifest import PackValidationError, PackWaiverPolicy
from lib.packs.mounting import (
    resolve_active_pack_semgrep_rules,
    resolve_pack_critic_rubric_path,
    resolve_pack_scars_db_path,
)
from lib.packs.scoping import (
    ActivePack,
    PackActivationResult,
    detect_language_for_file_path,
    detect_languages_from_file_paths,
    resolve_active_packs,
)

PACK_FEEDBACK_FILENAME = "90_pack_feedback.json"
VALID_FEEDBACK_ITEM_KINDS: Tuple[str, ...] = ("scar", "rule", "gate", "rubric")
VALID_FEEDBACK_STATUSES: Tuple[str, ...] = ("stale", "contradicted")


def _parse_iso_date(raw_val: str) -> Optional[date]:
  """Parses an ISO-8601 date or timestamp string into a UTC ``date``."""
  cleaned = str(raw_val or "").strip()
  if not cleaned:
    return None
  candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
  try:
    if "T" in candidate or " " in candidate:
      dt = datetime.fromisoformat(candidate)
      if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).date()
      return dt.date()
    return date.fromisoformat(candidate)
  except ValueError:
    return None


def rule_id_matches(candidate_id: str, rule_pattern: str) -> bool:
  """Matches rule identifiers using exact equality or Semgrep dotted-tail equality.

  Prevents bypassing ``nonWaivableRules`` with path-prefixed Semgrep
  ``check_id`` strings (such as ``path.to.rules.python.no-eval``) while letting
  honest canonical YAML rule IDs (``no-eval``) match dotted Semgrep findings.

  Args:
    candidate_id: Candidate rule ID or Semgrep ``check_id``.
    rule_pattern: Policy rule ID or waiver rule ID.

  Returns:
    True when the identifiers match exactly or share the same non-empty dotted
    leaf rule identifier.
  """
  left = str(candidate_id or "").strip()
  right = str(rule_pattern or "").strip()
  if not left or not right:
    return False
  if left == right:
    return True
  left_tail = left.rsplit(".", 1)[-1]
  right_tail = right.rsplit(".", 1)[-1]
  return bool(left_tail) and left_tail == right_tail


def is_semgrep_finding_waived(
    pack_id: str,
    rule_id: str,
    scar_id: str,
    waived_keys: Iterable[Tuple[str, str]],
) -> bool:
  """Returns True when a Semgrep finding matches any validated waiver for ``pack_id``.

  Args:
    pack_id: Canonical Scar Pack identifier.
    rule_id: Finding ``rule_id`` / Semgrep ``check_id``.
    scar_id: Optional normalized ``scar_id`` from rule metadata.
    waived_keys: Iterable of ``(pack_id, rule_id)`` validated waiver pairs.

  Returns:
    True when a waiver for ``pack_id`` matches ``rule_id`` (exact or canonical
    dotted tail) or ``scar_id``.
  """
  for w_pack, w_rule in waived_keys:
    if w_pack != pack_id:
      continue
    if rule_id_matches(rule_id, w_rule):
      return True
    if scar_id and rule_id_matches(scar_id, w_rule):
      return True
  return False


def _today_utc_date(today_iso: Optional[str] = None) -> date:
  """Returns the current UTC date or parsed ``today_iso`` override."""
  if today_iso:
    parsed = _parse_iso_date(today_iso)
    if parsed is not None:
      return parsed
  return datetime.now(timezone.utc).date()


@dataclass(frozen=True)
class PackWaiverRecord:
  """Immutable structured deviation or waiver record matching pack ``waiverPolicy``.

  Attributes:
    pack_id: Canonical lowercase Scar Pack identifier.
    rule_id: Waived rule ID, scar ID, or gate ID.
    rationale: Human-readable justification for the deviation.
    approver: Approving human authority (name, handle, or role).
    approved_at: Optional ISO-8601 date or UTC timestamp when approved.
    expires_at: Optional ISO-8601 date or UTC timestamp when waiver expires.
  """

  pack_id: str
  rule_id: str
  rationale: str
  approver: str
  approved_at: str = ""
  expires_at: str = ""

  @classmethod
  def from_dict(cls, data: Mapping[str, Any]) -> "PackWaiverRecord":
    """Constructs a ``PackWaiverRecord`` from a JSON mapping.

    Args:
      data: Raw dictionary containing waiver fields (camelCase or snake_case).

    Returns:
      Normalized immutable ``PackWaiverRecord``.
    """
    pack_id = str(data.get("packId") or data.get("pack_id") or "").strip()
    rule_id = str(data.get("ruleId") or data.get("rule_id") or "").strip()
    rationale = str(data.get("rationale") or "").strip()
    approver = str(
        data.get("approver") or data.get("approvingAuthority") or ""
    ).strip()
    approved_at = str(
        data.get("approvedAt") or data.get("approved_at") or ""
    ).strip()
    expires_at = str(
        data.get("expiresAt") or data.get("expires_at") or ""
    ).strip()
    return cls(
        pack_id=pack_id,
        rule_id=rule_id,
        rationale=rationale,
        approver=approver,
        approved_at=approved_at,
        expires_at=expires_at,
    )

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this waiver record into canonical camelCase JSON fields.

    Returns:
      Dictionary containing ``packId``, ``ruleId``, ``rationale``,
      ``approver``, and optional date timestamps.
    """
    payload: Dict[str, Any] = {
        "packId": self.pack_id,
        "ruleId": self.rule_id,
        "rationale": self.rationale,
        "approver": self.approver,
    }
    if self.approved_at:
      payload["approvedAt"] = self.approved_at
    if self.expires_at:
      payload["expiresAt"] = self.expires_at
    return payload


@dataclass(frozen=True)
class LanguageCoverageRecord:
  """Immutable per-language enforcement coverage disclosure record.

  Attributes:
    language: Canonical lowercase language key.
    has_semgrep_ast: True only when Semgrep ran matching AST rules on this language.
    has_gates: True when one or more custom pack gates executed for this language.
    has_scars: True when one or more active packs mounted a compiled scar DB.
    has_critic_rubric: True when one or more active packs anchored ``critic_rubric.md``.
    levels: Ordered tuple of active enforcement layer labels.
    disclosure: Explicit Simple English statement clarifying coverage depth so
      zero Semgrep findings is never silently presented as full AST coverage.
  """

  language: str
  has_semgrep_ast: bool
  has_gates: bool
  has_scars: bool
  has_critic_rubric: bool
  levels: Tuple[str, ...]
  disclosure: str

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this coverage record into canonical camelCase JSON fields.

    Returns:
      Dictionary describing active enforcement layers and coverage disclosure.
    """
    return {
        "language": self.language,
        "hasSemgrepAst": self.has_semgrep_ast,
        "hasGates": self.has_gates,
        "hasScars": self.has_scars,
        "hasCriticRubric": self.has_critic_rubric,
        "levels": list(self.levels),
        "disclosure": self.disclosure,
    }


@dataclass(frozen=True)
class PackComplianceEvaluation:
  """Immutable result of evaluating Scar Pack compliance, gates, and waivers.

  Attributes:
    ok: True when all waivers satisfy ``waiverPolicy`` and zero unwaived strict
      pack gates failed.
    is_noop: True when zero packs were configured and evaluation short-circuited.
    payload: Canonical ``packCompliance`` dictionary when not ``is_noop``, else None.
    gate_suite: Optional ``PackGateSuiteResult`` from custom gate execution.
    waivers: Tuple of validated ``PackWaiverRecord`` instances.
    errors: Tuple of blocking error strings.
    error_code: Machine-readable reflex error code when ``ok`` is False.
  """

  ok: bool
  is_noop: bool = False
  payload: Optional[Dict[str, Any]] = None
  gate_suite: Optional[PackGateSuiteResult] = None
  waivers: Tuple[PackWaiverRecord, ...] = ()
  errors: Tuple[str, ...] = ()
  error_code: str = ""


def validate_pack_waivers(
    raw_waivers: Sequence[Union[PackWaiverRecord, Mapping[str, Any]]],
    active_packs: Sequence[ActivePack],
    *,
    today_iso: Optional[str] = None,
) -> Tuple[bool, Tuple[PackWaiverRecord, ...], Tuple[str, ...]]:
  """Validates structured deviation and waiver records against pack ``waiverPolicy``.

  Fails closed when a pack sets ``allowed: false``, lists ``ruleId`` in
  ``nonWaivableRules``, omits required ``rationale`` or ``approver``, exceeds
  ``maxDurationDays``, or references an expired date.

  Args:
    raw_waivers: Sequence of ``PackWaiverRecord`` or raw waiver dictionaries.
    active_packs: Active matching packs providing ``waiverPolicy`` declarations.
    today_iso: Optional ISO-8601 date string override for deterministic testing.

  Returns:
    Tuple ``(ok, validated_waivers, errors)``.
  """
  if not raw_waivers:
    return True, (), ()

  packs_by_id: Dict[str, ActivePack] = {p.id: p for p in active_packs}
  today = _today_utc_date(today_iso)
  validated: List[PackWaiverRecord] = []
  errors: List[str] = []

  for idx, item in enumerate(raw_waivers):
    prefix = f"waivers[{idx}]"
    if isinstance(item, PackWaiverRecord):
      rec = item
    elif isinstance(item, Mapping):
      rec = PackWaiverRecord.from_dict(item)
    else:
      errors.append(f"Field '{prefix}' must be a waiver object.")
      continue

    if not rec.pack_id:
      errors.append(f"Field '{prefix}.packId' must be a non-empty string.")
      continue
    if not rec.rule_id:
      errors.append(f"Field '{prefix}.ruleId' must be a non-empty string.")
      continue

    pack = packs_by_id.get(rec.pack_id)
    if pack is None:
      errors.append(
          f"Waiver '{prefix}' targets pack '{rec.pack_id}', which is not active in this ticket."
      )
      continue

    policy: PackWaiverPolicy = pack.manifest.waiver_policy or PackWaiverPolicy()
    if not policy.allowed:
      errors.append(
          f"Waivers are not allowed by pack '{rec.pack_id}' waiverPolicy."
      )
      continue
    if any(rule_id_matches(rec.rule_id, nw) for nw in policy.non_waivable_rules):
      errors.append(
          f"Rule '{rec.rule_id}' in pack '{rec.pack_id}' is non-waivable under waiverPolicy."
      )
      continue

    item_errors: List[str] = []
    if policy.require_rationale and not rec.rationale:
      item_errors.append(
          f"Waiver '{rec.pack_id}:{rec.rule_id}' requires a non-empty rationale."
      )
    if policy.require_approver and not rec.approver:
      item_errors.append(
          f"Waiver '{rec.pack_id}:{rec.rule_id}' requires an approving human authority (approver)."
      )

    approved_date = _parse_iso_date(rec.approved_at) if rec.approved_at else None
    expires_date = _parse_iso_date(rec.expires_at) if rec.expires_at else None
    if rec.approved_at and approved_date is None:
      item_errors.append(
          f"Waiver '{rec.pack_id}:{rec.rule_id}' has invalid ISO-8601 approvedAt '{rec.approved_at}'."
      )
    if rec.expires_at and expires_date is None:
      item_errors.append(
          f"Waiver '{rec.pack_id}:{rec.rule_id}' has invalid ISO-8601 expiresAt '{rec.expires_at}'."
      )

    if expires_date is not None and expires_date < today:
      item_errors.append(
          f"Waiver '{rec.pack_id}:{rec.rule_id}' expired on {expires_date.isoformat()}."
      )

    if (
        approved_date is not None
        and expires_date is not None
        and expires_date < approved_date
    ):
      item_errors.append(
          f"Waiver '{rec.pack_id}:{rec.rule_id}' expiresAt precedes approvedAt."
      )

    if policy.max_duration_days is not None:
      if approved_date is None or expires_date is None:
        item_errors.append(
            f"Waiver '{rec.pack_id}:{rec.rule_id}' must specify approvedAt and expiresAt "
            f"because waiverPolicy.maxDurationDays is {policy.max_duration_days}."
        )
      elif expires_date >= approved_date:
        span_days = (expires_date - approved_date).days
        if span_days > policy.max_duration_days:
          item_errors.append(
              f"Waiver '{rec.pack_id}:{rec.rule_id}' duration ({span_days} days) exceeds "
              f"waiverPolicy.maxDurationDays ({policy.max_duration_days} days)."
          )

    if item_errors:
      errors.extend(item_errors)
      continue
    validated.append(rec)

  return (len(errors) == 0), tuple(validated), tuple(errors)


def _build_language_coverage_record(
    lang: str,
    *,
    has_semgrep_ast: bool,
    has_gates: bool,
    has_scars: bool,
    has_critic_rubric: bool,
) -> LanguageCoverageRecord:
  """Constructs one ``LanguageCoverageRecord`` with explicit AST non-coverage disclosure."""
  levels: List[str] = []
  if has_semgrep_ast:
    levels.append("Semgrep AST")
  if has_gates:
    levels.append("gates")
  if has_scars and has_critic_rubric:
    levels.append("scars + critic_rubric")
  elif has_scars:
    levels.append("scars")
  elif has_critic_rubric:
    levels.append("critic_rubric")

  if has_semgrep_ast:
    disclosure = (
        f"Active enforcement for {lang}: {', '.join(levels)}."
    )
  else:
    active_str = ", ".join(levels) if levels else "none"
    disclosure = (
        f"No Semgrep AST rules ran for {lang} (active layers: {active_str}). "
        "Zero Semgrep findings does not imply full AST coverage."
    )

  return LanguageCoverageRecord(
      language=lang,
      has_semgrep_ast=has_semgrep_ast,
      has_gates=has_gates,
      has_scars=has_scars,
      has_critic_rubric=has_critic_rubric,
      levels=tuple(levels),
      disclosure=disclosure,
  )


def _rule_files_covered_languages(
    rule_paths: Sequence[str],
    target_languages: Iterable[str],
) -> Set[str]:
  """Computes the exact subset of ``target_languages`` covered by ``rule_paths``."""
  from lib.guards.semgrep_rules import (
      EXTERNAL_LANGUAGE_DIR_ALIASES,
      GENERIC_SEMGREP_LANGUAGES,
      SEMGREP_LANGUAGE_ALIASES,
      extract_rule_file_languages,
  )
  from lib.scars.ontology import expand_query_languages

  target_set = {
      str(lang).strip().lower()
      for lang in target_languages
      if isinstance(lang, str) and str(lang).strip()
  }
  if not target_set or not rule_paths:
    return set()

  declared_tokens: Set[str] = set()
  has_generic = False
  for rule_file in rule_paths:
    file_langs = extract_rule_file_languages(rule_file)
    if not file_langs:
      continue
    for tok in file_langs:
      cleaned = str(tok).strip().lower()
      if cleaned in GENERIC_SEMGREP_LANGUAGES:
        has_generic = True
      else:
        declared_tokens.add(cleaned)
        declared_tokens.add(EXTERNAL_LANGUAGE_DIR_ALIASES.get(cleaned, cleaned))

  if has_generic:
    return set(target_set)

  covered: Set[str] = set()
  for lang in target_set:
    expanded = set(expand_query_languages(lang))
    semgrep_tokens = set(expanded)
    for exp_lang in list(expanded):
      semgrep_tokens.update(SEMGREP_LANGUAGE_ALIASES.get(exp_lang, ()))
    for alias, canonical in EXTERNAL_LANGUAGE_DIR_ALIASES.items():
      if canonical in expanded:
        semgrep_tokens.add(alias)
    if declared_tokens & semgrep_tokens:
      covered.add(lang)
  return covered


def _compute_semgrep_pack_summaries(
    activation: PackActivationResult,
    *,
    workspace_dir: str,
    state_dir: Optional[str],
    config: Optional[Mapping[str, Any]],
    ctx: PathContext,
    env: Optional[Mapping[str, str]],
    run_semgrep: bool = False,
    waived_keys: Optional[Set[Tuple[str, str]]] = None,
    use_host_pool: bool = True,
) -> Tuple[
    Dict[str, Dict[str, Any]],
    Dict[str, Set[str]],
    List[str],
    List[Dict[str, Any]],
]:
  """Summarizes Semgrep coverage and findings per active pack with per-pack error isolation.

  When ``run_semgrep`` is True and active packs mount Semgrep rules with
  ``semgrep`` installed, executes isolated per-pack offline Semgrep scans under
  ``pools/semgrep`` (when ``use_host_pool`` is True) so advisory pack errors
  never contaminate strict packs and ``hasSemgrepAst`` reflects only executed
  rule-language coverage.
  """
  from lib.optional_tools import find_optional_tool

  mounted_packs, _ = resolve_active_pack_semgrep_rules(
      ticket_files=activation.ticket_files,
      config=config,
      state_dir=state_dir,
      context=ctx,
      env=env,
  )
  mounted_by_id = {mp.pack_id: mp for mp in mounted_packs}
  semgrep_bin = find_optional_tool("semgrep", repo_root=workspace_dir, env=env)
  semgrep_available = bool(semgrep_bin)

  summaries: Dict[str, Dict[str, Any]] = {}
  ast_langs_by_pack: Dict[str, Set[str]] = {}
  blocking_errors: List[str] = []
  advisory_diagnostics: List[Dict[str, Any]] = []
  waived_set = waived_keys or set()

  for ap in activation.active_packs:
    mp = mounted_by_id.get(ap.id)
    if mp is None or not mp.rule_paths:
      summaries[ap.id] = {
          "status": "NO_MATCHING_RULES",
          "rulesCount": 0,
          "semgrepAvailable": semgrep_available,
          "blockingFindings": 0,
          "advisoryFindings": 0,
      }
      ast_langs_by_pack[ap.id] = set()
      continue

    if not semgrep_available:
      summaries[ap.id] = {
          "status": "SKIPPED_MISSING_SEMGREP",
          "rulesCount": len(mp.rule_paths),
          "semgrepAvailable": False,
          "blockingFindings": 0,
          "advisoryFindings": 0,
      }
      ast_langs_by_pack[ap.id] = set()
      continue

    if not run_semgrep:
      summaries[ap.id] = {
          "status": "PLANNED",
          "rulesCount": len(mp.rule_paths),
          "semgrepAvailable": True,
          "blockingFindings": 0,
          "advisoryFindings": 0,
      }
      ast_langs_by_pack[ap.id] = set()
      continue

    from lib.guards.semgrep_guard import run_semgrep_scan

    isolated_pack_config = {
        "packs": {
            "enabled": [],
            "disabled": [],
            "paths": [ap.pack_dir],
            "enforcement": ap.enforcement,
            "overrides": {
                ap.id: {
                    "enforcement": ap.enforcement,
                    "includePaths": list(ap.include_paths),
                }
            },
        }
    }
    pack_scan = run_semgrep_scan(
        targets=mp.target_files,
        repo_root=workspace_dir,
        rules_dir="",
        semgrep_path=semgrep_bin,
        env=env,
        include_default_tiers=False,
        agent=ctx.agent,
        home_dir=ctx.home_dir,
        plugin_root=ctx.plugin_root,
        config=isolated_pack_config,
        include_packs=True,
        ticket_files=ap.matched_files,
        state_dir="",
        use_host_pool=use_host_pool,
    )

    if pack_scan.status == "ERROR" or (
        ap.enforcement == "advisory" and bool(pack_scan.errors)
    ):
      raw_adv_on_err = [
          f for f in pack_scan.advisory_findings if f.pack_id == ap.id
      ]
      summaries[ap.id] = {
          "status": "ERROR",
          "rulesCount": len(mp.rule_paths),
          "semgrepAvailable": True,
          "blockingFindings": 0,
          "advisoryFindings": len(raw_adv_on_err),
      }
      ast_langs_by_pack[ap.id] = set()
      err_msg = "; ".join(pack_scan.errors) or "Semgrep pack scan failed."
      if ap.enforcement == "strict":
        blocking_errors.append(f"Strict pack '{ap.id}' Semgrep error: {err_msg}")
      else:
        advisory_diagnostics.append({
            "kind": "semgrep_error",
            "packId": ap.id,
            "enforcement": ap.enforcement,
            "detail": err_msg,
        })
        for f in raw_adv_on_err:
          advisory_diagnostics.append({
              "kind": "semgrep_finding",
              "packId": ap.id,
              "enforcement": ap.enforcement,
              "ruleId": f.rule_id,
              "scarId": f.scar_id,
              "path": f.path,
              "line": f.line,
              "severity": f.severity,
              "message": f.message,
          })
      continue

    raw_block = [f for f in pack_scan.findings if f.pack_id == ap.id]
    raw_adv = [f for f in pack_scan.advisory_findings if f.pack_id == ap.id]
    unwaived_block = []
    waived_count = 0
    for f in raw_block:
      if is_semgrep_finding_waived(ap.id, f.rule_id, f.scar_id, waived_set):
        waived_count += 1
      else:
        unwaived_block.append(f)

    for f in raw_adv:
      advisory_diagnostics.append({
          "kind": "semgrep_finding",
          "packId": ap.id,
          "enforcement": ap.enforcement,
          "ruleId": f.rule_id,
          "scarId": f.scar_id,
          "path": f.path,
          "line": f.line,
          "severity": f.severity,
          "message": f.message,
      })

    pack_status = "VIOLATIONS" if unwaived_block else "PASSED"
    entry: Dict[str, Any] = {
        "status": pack_status,
        "rulesCount": len(mp.rule_paths),
        "semgrepAvailable": True,
        "blockingFindings": len(unwaived_block),
        "advisoryFindings": len(raw_adv),
    }
    if waived_count:
      entry["waivedFindings"] = waived_count
    summaries[ap.id] = entry
    ast_langs_by_pack[ap.id] = _rule_files_covered_languages(
        mp.rule_paths, detect_languages_from_file_paths(mp.target_files)
    )

    for f in unwaived_block:
      blocking_errors.append(
          f"Strict pack '{ap.id}' Semgrep rule '{f.rule_id}' failed at {f.path}:{f.line}: {f.message}"
      )

  return summaries, ast_langs_by_pack, blocking_errors, advisory_diagnostics


def evaluate_pack_compliance(
    *,
    ticket_files: Optional[Iterable[str]] = None,
    phase: str = "diff",
    run_gates: bool = True,
    config: Optional[Mapping[str, Any]] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
    today_iso: Optional[str] = None,
    use_host_pool: bool = True,
) -> PackComplianceEvaluation:
  """Evaluates active Scar Packs, waivers, custom gates, and coverage disclosures.

  Executes an immediate fast no-op path when zero packs are configured so
  unconfigured repositories incur zero scans, zero subprocesses, and zero
  receipt schema churn.

  Args:
    ticket_files: Optional explicit ticket-scoped file paths.
    phase: Scope collection mode (``"diff"`` or ``"plan"``).
    run_gates: When True, executes custom pack gates for active packs.
    config: Optional pre-resolved workflow config dictionary.
    state_dir: Optional ``.workflow/state`` directory path.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment mapping override.
    today_iso: Optional ISO-8601 date override for waiver expiration checks.
    use_host_pool: When True (default), honors the host-wide ``pools/semgrep``
      concurrency slot pool during pack Semgrep scans.

  Returns:
    Immutable ``PackComplianceEvaluation`` containing the canonical
    ``packCompliance`` dictionary when packs are configured.
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  eff_ws = (
      safe_abspath(expand_user_path(ctx.workspace_dir, home_dir=ctx.home_dir))
      if ctx.workspace_dir
      else os.getcwd()
  )
  eff_state_dir = (
      os.fspath(state_dir)
      if state_dir is not None
      else os.path.join(eff_ws, ".workflow", "state")
  )

  try:
    activation: PackActivationResult = resolve_active_packs(
        ticket_files=ticket_files,
        phase=phase,
        config=config,
        state_dir=eff_state_dir,
        context=ctx,
        env=env,
    )
  except PackValidationError as exc:
    return PackComplianceEvaluation(
        ok=False,
        is_noop=False,
        errors=(str(exc),),
        error_code="PACK_VALIDATION_FAILED",
    )

  if activation.is_noop:
    return PackComplianceEvaluation(ok=True, is_noop=True, payload=None)

  try:
    ticket_spec = load_ticket_packs(eff_state_dir)
  except PackValidationError as exc:
    return PackComplianceEvaluation(
        ok=False,
        is_noop=False,
        errors=(str(exc),),
        error_code="PACK_WAIVER_INVALID",
    )

  waivers_ok, validated_waivers, waiver_errors = validate_pack_waivers(
      ticket_spec.waivers,
      activation.active_packs,
      today_iso=today_iso,
  )
  if not waivers_ok:
    return PackComplianceEvaluation(
        ok=False,
        is_noop=False,
        waivers=validated_waivers,
        errors=waiver_errors,
        error_code="PACK_WAIVER_INVALID",
    )

  waived_gates_map: Dict[Tuple[str, str], str] = {
      (w.pack_id, w.rule_id): w.approver for w in validated_waivers
  }

  gate_suite: Optional[PackGateSuiteResult] = None
  if run_gates:
    gate_suite = run_pack_gates(
        activation=activation,
        waived_gates=waived_gates_map,
        config=config,
        state_dir=eff_state_dir,
        context=ctx,
        env=env,
    )

  (
      semgrep_summaries,
      ast_langs_by_pack,
      semgrep_block_errors,
      advisory_semgrep_diagnostics,
  ) = _compute_semgrep_pack_summaries(
      activation,
      workspace_dir=eff_ws,
      state_dir=eff_state_dir,
      config=config,
      ctx=ctx,
      env=env,
      run_semgrep=run_gates,
      waived_keys=set(waived_gates_map.keys()),
      use_host_pool=use_host_pool,
  )

  agg_lang_flags: Dict[str, Dict[str, bool]] = {}
  active_pack_entries: List[Dict[str, Any]] = []

  for ap in activation.active_packs:
    pack_outcomes: Tuple[PackGateOutcome, ...] = (
        gate_suite.outcomes_for_pack(ap.id) if gate_suite is not None else ()
    )
    executed_outcomes = [
        o for o in pack_outcomes if o.status != GATE_STATUS_SKIPPED
    ]
    rubric_path = resolve_pack_critic_rubric_path(ap)
    scars_db_path = resolve_pack_scars_db_path(ap.pack_dir)
    has_scars = bool(scars_db_path)
    has_rubric = bool(rubric_path)
    pack_ast_langs = ast_langs_by_pack.get(ap.id, set())

    pack_scope_langs = (
        detect_languages_from_file_paths(ap.matched_files)
        if "universal" in ap.matched_languages
        else ap.matched_languages
    )
    if not pack_scope_langs:
      pack_scope_langs = ap.matched_languages

    pack_lang_coverage: List[Dict[str, Any]] = []
    for lang in pack_scope_langs:
      lang_has_ast = lang in pack_ast_langs
      lang_has_gates = any(
          (not o.languages)
          or ("universal" in o.languages)
          or (lang in o.languages)
          or any(
              detect_language_for_file_path(f) == lang for f in o.matched_files
          )
          for o in executed_outcomes
      )
      cov_rec = _build_language_coverage_record(
          lang,
          has_semgrep_ast=lang_has_ast,
          has_gates=lang_has_gates,
          has_scars=has_scars,
          has_critic_rubric=has_rubric,
      )
      pack_lang_coverage.append(cov_rec.to_dict())

      flags = agg_lang_flags.setdefault(
          lang,
          {
              "has_semgrep_ast": False,
              "has_gates": False,
              "has_scars": False,
              "has_critic_rubric": False,
          },
      )
      flags["has_semgrep_ast"] = flags["has_semgrep_ast"] or lang_has_ast
      flags["has_gates"] = flags["has_gates"] or lang_has_gates
      flags["has_scars"] = flags["has_scars"] or has_scars
      flags["has_critic_rubric"] = flags["has_critic_rubric"] or has_rubric

    active_pack_entries.append({
        "id": ap.id,
        "name": ap.manifest.name,
        "kind": ap.manifest.kind,
        "version": ap.manifest.version,
        "enforcement": ap.enforcement,
        "manifestSha256": ap.manifest_sha256,
        "matchedFiles": list(ap.matched_files),
        "matchedLanguages": list(ap.matched_languages),
        "criticRubric": rubric_path,
        "scarsDb": scars_db_path,
        "semgrep": semgrep_summaries.get(ap.id, {}),
        "gates": [o.to_dict() for o in pack_outcomes],
        "languageCoverage": pack_lang_coverage,
    })

  agg_coverage = [
      _build_language_coverage_record(
          lang,
          has_semgrep_ast=flags["has_semgrep_ast"],
          has_gates=flags["has_gates"],
          has_scars=flags["has_scars"],
          has_critic_rubric=flags["has_critic_rubric"],
      ).to_dict()
      for lang, flags in sorted(agg_lang_flags.items())
  ]

  advisory_diagnostics: List[Dict[str, Any]] = list(advisory_semgrep_diagnostics)
  if gate_suite is not None:
    for adv_gate in gate_suite.advisory_findings:
      advisory_diagnostics.append({
          "kind": "gate_failure",
          "packId": adv_gate.pack_id,
          "enforcement": adv_gate.enforcement,
          "gateId": adv_gate.gate_id,
          "exitCode": adv_gate.exit_code,
          "timedOut": adv_gate.timed_out,
          "detail": adv_gate.output_tail
          or f"Advisory gate exited with code {adv_gate.exit_code}.",
      })

  payload: Dict[str, Any] = {
      "activePacks": active_pack_entries,
      "skippedPacks": [item.to_dict() for item in activation.skipped_packs],
      "languageCoverage": agg_coverage,
      "waivers": [w.to_dict() for w in validated_waivers],
  }
  if advisory_diagnostics:
    payload["advisoryDiagnostics"] = advisory_diagnostics

  if (gate_suite is not None and not gate_suite.ok) or semgrep_block_errors:
    gate_errs = list(gate_suite.errors) if gate_suite is not None else []
    if gate_suite is not None:
      for fail in gate_suite.blocking_failures:
        detail = f": {fail.output_tail}" if fail.output_tail else ""
        gate_errs.append(
            f"Strict pack gate '{fail.pack_id}:{fail.gate_id}' exited {fail.exit_code}{detail}"
        )
    gate_errs.extend(semgrep_block_errors)
    return PackComplianceEvaluation(
        ok=False,
        is_noop=False,
        payload=payload,
        gate_suite=gate_suite,
        waivers=validated_waivers,
        errors=tuple(gate_errs),
        error_code="PACK_GATE_FAILED",
    )

  return PackComplianceEvaluation(
      ok=True,
      is_noop=False,
      payload=payload,
      gate_suite=gate_suite,
      waivers=validated_waivers,
      errors=(),
      error_code="",
  )


def suggest_installed_packs_for_text(
    text: str,
    *,
    configured_pack_ids: Iterable[str] = (),
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
) -> Tuple[DiscoveredPack, ...]:
  """Suggests installed unconfigured Scar Packs named in ticket or prompt text.

  Performs case-insensitive word-boundary matching against each installed
  pack's ``id`` and ``name`` while skipping already-configured pack IDs.

  Args:
    text: Ticket title, description, or prompt text.
    configured_pack_ids: Pack IDs already enabled or disabled in config/ticket.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext``.

  Returns:
    Ordered tuple of matching unconfigured ``DiscoveredPack`` suggestions.
  """
  cleaned_text = str(text or "").strip()
  if not cleaned_text:
    return ()
  try:
    installed = discover_installed_packs(
        workspace_dir=workspace_dir,
        agent=agent,
        home_dir=home_dir,
        plugin_root=plugin_root,
        context=context,
    )
  except (PackValidationError, OSError):
    return ()
  if not installed:
    return ()

  excluded = {str(pid).strip().lower() for pid in configured_pack_ids if pid}
  lowered = cleaned_text.lower()
  matches: List[DiscoveredPack] = []
  for pack in installed:
    if pack.manifest.id.lower() in excluded:
      continue
    candidates = [pack.manifest.id.lower()]
    if pack.manifest.name.strip():
      candidates.append(pack.manifest.name.strip().lower())
    for token in candidates:
      if len(token) < 2:
        continue
      pattern = r"(?<![a-z0-9_])" + re.escape(token) + r"(?![a-z0-9_])"
      if re.search(pattern, lowered):
        matches.append(pack)
        break
  return tuple(matches)


def format_target15_pack_activation_guidance(
    suggested_packs: Sequence[DiscoveredPack],
) -> str:
  """Formats concise Target 15 opt-in pack activation guidance for suggested packs.

  Args:
    suggested_packs: Matching installed unconfigured packs from
      ``suggest_installed_packs_for_text()``.

  Returns:
    Simple English guidance string, or empty string when ``suggested_packs`` is
    empty.
  """
  if not suggested_packs:
    return ""
  labels = ", ".join(
      f"{p.manifest.id} ({p.manifest.name} v{p.manifest.version})"
      for p in suggested_packs
  )
  return (
      f"Installed Scar Pack match detected: {labels}. "
      "Ask the operator in Target 15 whether to activate ticket-only "
      "(.workflow/state/ticket_packs.json), persist in .workflow/config.json, "
      "or skip, and record the choice in .workflow/state/20_plan.md."
  )


@dataclass(frozen=True)
class PackFeedbackRecord:
  """Immutable Target 90 field feedback record for a stale or contradicted pack item.

  Attributes:
    pack_id: Canonical Scar Pack identifier.
    pack_version: Pack SemVer version string when known.
    manifest_sha256: Pack manifest SHA-256 digest when known.
    item_id: Specific scar ID, Semgrep rule ID, gate ID, or rubric section.
    item_kind: One of ``"scar"``, ``"rule"``, ``"gate"``, or ``"rubric"``.
    status: One of ``"stale"`` or ``"contradicted"``.
    summary: Concise Simple English explanation of the divergence.
    observed_behavior: Concrete observed live tool behavior.
    tool_version: Optional live tool version observed during the session.
    upstream_repos: Tuple of watched upstream repository slugs from pack watchlist.
    recorded_at: UTC ISO-8601 timestamp when feedback was recorded.
  """

  pack_id: str
  item_id: str
  item_kind: str
  status: str
  summary: str
  observed_behavior: str = ""
  tool_version: str = ""
  pack_version: str = ""
  manifest_sha256: str = ""
  upstream_repos: Tuple[str, ...] = ()
  recorded_at: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this feedback record into a JSON-compatible dictionary.

    Returns:
      Dictionary matching ``90_pack_feedback.json`` entry schema.
    """
    payload: Dict[str, Any] = {
        "packId": self.pack_id,
        "itemId": self.item_id,
        "itemKind": self.item_kind,
        "status": self.status,
        "summary": self.summary,
        "recordedAt": self.recorded_at,
    }
    if self.observed_behavior:
      payload["observedBehavior"] = self.observed_behavior
    if self.tool_version:
      payload["toolVersion"] = self.tool_version
    if self.pack_version:
      payload["packVersion"] = self.pack_version
    if self.manifest_sha256:
      payload["manifestSha256"] = self.manifest_sha256
    if self.upstream_repos:
      payload["upstreamRepos"] = list(self.upstream_repos)
    return payload

  @classmethod
  def from_dict(cls, data: Mapping[str, Any]) -> Optional["PackFeedbackRecord"]:
    """Reconstructs a validated ``PackFeedbackRecord`` from a JSON mapping.

    Args:
      data: Candidate dictionary loaded from ``90_pack_feedback.json``.

    Returns:
      Normalized ``PackFeedbackRecord``, or None when required fields are invalid.
    """
    if not isinstance(data, Mapping):
      return None
    pack_id = str(data.get("packId") or "").strip()
    item_id = str(data.get("itemId") or "").strip()
    item_kind = str(data.get("itemKind") or "").strip().lower()
    status = str(data.get("status") or "").strip().lower()
    summary = str(data.get("summary") or "").strip()
    if (
        not pack_id
        or not item_id
        or item_kind not in VALID_FEEDBACK_ITEM_KINDS
        or status not in VALID_FEEDBACK_STATUSES
        or not summary
    ):
      return None
    raw_repos = data.get("upstreamRepos")
    repos = (
        tuple(str(r).strip() for r in raw_repos if isinstance(r, str) and r.strip())
        if isinstance(raw_repos, list)
        else ()
    )
    return cls(
        pack_id=pack_id,
        item_id=item_id,
        item_kind=item_kind,
        status=status,
        summary=summary,
        observed_behavior=str(data.get("observedBehavior") or "").strip(),
        tool_version=str(data.get("toolVersion") or "").strip(),
        pack_version=str(data.get("packVersion") or "").strip(),
        manifest_sha256=str(data.get("manifestSha256") or "").strip(),
        upstream_repos=repos,
        recorded_at=str(data.get("recordedAt") or "").strip(),
    )


def load_pack_feedback(state_dir: Union[str, os.PathLike]) -> Tuple[PackFeedbackRecord, ...]:
  """Loads recorded Target 90 pack feedback items from ``90_pack_feedback.json``.

  Args:
    state_dir: Path to ``.workflow/state``.

  Returns:
    Tuple of validated ``PackFeedbackRecord`` entries (empty when absent).
  """
  if not state_dir:
    return ()
  fpath = os.path.join(os.fspath(state_dir), PACK_FEEDBACK_FILENAME)
  if not os.path.isfile(fpath):
    return ()
  try:
    with open(fpath, "r", encoding="utf-8") as fh:
      raw = json.load(fh)
  except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
    return ()
  items = raw.get("items") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
  if not isinstance(items, list):
    return ()
  records: List[PackFeedbackRecord] = []
  for entry in items:
    rec = PackFeedbackRecord.from_dict(entry)
    if rec is not None:
      records.append(rec)
  return tuple(records)


def format_pack_feedback_draft(
    record: PackFeedbackRecord, *, output_mode: str = "note"
) -> str:
  """Renders a Simple English refresh note or ticket draft for a flagged pack item.

  Args:
    record: Validated ``PackFeedbackRecord`` instance.
    output_mode: ``"note"`` (default) or ``"ticket-draft"``.

  Returns:
    Formatted Markdown refresh note or issue draft (never auto-creates issues).
  """
  title = (
      f"[PACK-REFRESH][{record.pack_id}] Flag {record.item_kind} "
      f"{record.item_id} as {record.status}"
  )
  lines = [
      f"# {title}" if output_mode == "ticket-draft" else f"## Pack Refresh Note: {record.pack_id}",
      "",
      f"- Pack ID: `{record.pack_id}`",
  ]
  if record.pack_version:
    lines.append(f"- Pack Version: `{record.pack_version}`")
  if record.manifest_sha256:
    lines.append(f"- Manifest SHA-256: `{record.manifest_sha256}`")
  lines.extend([
      f"- Flagged Item: `{record.item_id}` (`{record.item_kind}`)",
      f"- Status: `{record.status}`",
      f"- Summary: {record.summary}",
  ])
  if record.observed_behavior:
    lines.append(f"- Observed Live Behavior: {record.observed_behavior}")
  if record.tool_version:
    lines.append(f"- Tool Version: `{record.tool_version}`")
  if record.upstream_repos:
    lines.append(f"- Upstream Watchlist Repos: {', '.join(record.upstream_repos)}")
  lines.extend([
      "- Next Step: Verify upstream changes, update the pack scar or rule, and recompile scars_registry.db.",
  ])
  return "\n".join(lines) + "\n"


def record_pack_feedback(
    state_dir: Union[str, os.PathLike],
    *,
    pack_id: str,
    item_id: str,
    item_kind: str,
    status: str,
    summary: str,
    observed_behavior: str = "",
    tool_version: str = "",
    workspace_dir: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
) -> Tuple[PackFeedbackRecord, str]:
  """Validates and atomically appends a stale/contradicted pack feedback item.

  Resolves pack version, manifest SHA-256, and watchlist upstream repositories
  from session receipts or installed packs when available.

  Args:
    state_dir: Path to ``.workflow/state``.
    pack_id: Canonical Scar Pack identifier.
    item_id: Specific scar ID, Semgrep rule ID, gate ID, or rubric section.
    item_kind: One of ``"scar"``, ``"rule"``, ``"gate"``, or ``"rubric"``.
    status: One of ``"stale"`` or ``"contradicted"``.
    summary: Concise Simple English explanation of why the item is stale or
      contradicted.
    observed_behavior: Optional live tool behavior divergence details.
    tool_version: Optional observed tool version string.
    workspace_dir: Optional project root directory for pack metadata lookup.
    home_dir: Optional home directory override.
    plugin_root: Optional Makeflow plugin root override.

  Returns:
    Tuple ``(record, json_path)`` of the persisted record and state file path.

  Raises:
    ValueError: If any required input field is empty or has an unsupported value.
  """
  clean_pack = str(pack_id or "").strip()
  clean_item = str(item_id or "").strip()
  clean_kind = str(item_kind or "").strip().lower()
  clean_status = str(status or "").strip().lower()
  clean_summary = str(summary or "").strip()

  if not clean_pack:
    raise ValueError("Field 'pack_id' must be a non-empty string.")
  if not clean_item:
    raise ValueError("Field 'item_id' must be a non-empty string.")
  if clean_kind not in VALID_FEEDBACK_ITEM_KINDS:
    raise ValueError(
        f"Invalid item_kind '{item_kind}'. Expected one of: {', '.join(VALID_FEEDBACK_ITEM_KINDS)}."
    )
  if clean_status not in VALID_FEEDBACK_STATUSES:
    raise ValueError(
        f"Invalid status '{status}'. Expected one of: {', '.join(VALID_FEEDBACK_STATUSES)}."
    )
  if not clean_summary:
    raise ValueError("Field 'summary' must be a non-empty string.")

  pack_version = ""
  manifest_sha256 = ""
  upstream_repos: Tuple[str, ...] = ()

  # Check installed packs for version, digest, and watchlist repos
  try:
    installed = discover_installed_packs(
        workspace_dir=workspace_dir,
        home_dir=home_dir,
        plugin_root=plugin_root,
    )
  except (PackValidationError, OSError):
    installed = ()
  for pack in installed:
    if pack.manifest.id == clean_pack:
      pack_version = pack.manifest.version
      manifest_sha256 = pack.manifest.manifest_sha256
      if pack.manifest.watchlist is not None:
        upstream_repos = tuple(r.repo for r in pack.manifest.watchlist.upstream_repos)
      break

  # Fallback to session compliance artifacts when pack came from explicit path
  if not pack_version and state_dir:
    for fname in ("30_regression_receipt.json", "approvals.json"):
      artifact_path = os.path.join(os.fspath(state_dir), fname)
      if not os.path.isfile(artifact_path):
        continue
      try:
        with open(artifact_path, "r", encoding="utf-8") as fh:
          doc = json.load(fh)
        pc = doc.get("packCompliance") if isinstance(doc, dict) else None
        if isinstance(pc, dict):
          for ap in pc.get("activePacks") or ():
            if isinstance(ap, dict) and ap.get("id") == clean_pack:
              pack_version = str(ap.get("version") or "")
              manifest_sha256 = str(ap.get("manifestSha256") or "")
              break
      except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        pass
      if pack_version:
        break

  recorded_at = (
      datetime.now(timezone.utc)
      .replace(microsecond=0)
      .isoformat()
      .replace("+00:00", "Z")
  )
  record = PackFeedbackRecord(
      pack_id=clean_pack,
      item_id=clean_item,
      item_kind=clean_kind,
      status=clean_status,
      summary=clean_summary,
      observed_behavior=str(observed_behavior or "").strip(),
      tool_version=str(tool_version or "").strip(),
      pack_version=pack_version,
      manifest_sha256=manifest_sha256,
      upstream_repos=upstream_repos,
      recorded_at=recorded_at,
  )

  existing = list(load_pack_feedback(state_dir))
  existing.append(record)
  out_path = os.path.join(os.fspath(state_dir), PACK_FEEDBACK_FILENAME)
  serialized = (
      json.dumps(
          {"schemaVersion": 1, "items": [item.to_dict() for item in existing]},
          indent=2,
          sort_keys=True,
      )
      + "\n"
  )
  atomic_write_text(
      out_path, serialized, prefix=".tmp_pack_feedback_", suffix=".json"
  )
  return record, out_path

"""Target 90 session-wide non-enforced scar evaluation and deterministic automation classification.

Inspects exposed and cited scars across configured SQLite tiers read-only,
merges cumulative exposure, citation, and soak metrics from user-local
``scar_telemetry.db`` without double counting, fails closed on unresolved or
unreadable SQLite rows, excludes already-enforced (``automated`` or
``hybrid``) and inactive scars, classifies candidate deterministic enforcement
mechanisms, and formats non-intrusive ``D < N * C`` automation recommendations.
"""

from dataclasses import dataclass
import json
import os
import sqlite3
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple
import urllib.parse

from lib.config.defaults import DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD
from lib.config.normalizers import _parse_positive_int
from lib.scars.metadata import parse_json_list
from lib.scars.ontology import (
    extract_id_namespace_prefix,
    is_framework_scar_id,
    parse_canonical_framework_namespace,
)
from lib.scars.sanitizer import is_bundled_pack_db_path, is_pack_db_path
from lib.scars.schema import (
    ENFORCED_SCAR_LIFECYCLES,
    AUTOMATION_CROSSOVER_FORMULA,
    LIFECYCLE_ACTIVE,
    normalize_enforced_by,
    normalize_lifecycle,
)

_SQLITE_TIERS = frozenset({
    "bundled",
    "pack-bundled",
    "pack-local",
    "project",
    "user",
    "custom",
})
VALID_GLOBAL_AUTOMATION_TIERS: Tuple[str, ...] = (
    "all",
    "bundled",
    "pack-bundled",
    "pack-local",
    "user",
    "project",
    "custom",
)
VALID_AUTOMATION_SORT_KEYS: Tuple[str, ...] = (
    "exposed",
    "cited",
    "regressions",
)

_HOOK_SCRIPT_CATEGORIES = frozenset({
    "PROC",
    "GIT",
    "SH",
    "SYS",
    "ENV",
    "TOOL",
    "HCI",
    "DOC",
    "CI",
    "OPS",
    "WORKFLOW",
})

_CODE_PATTERN_CATEGORIES = frozenset({
    "SEC",
    "API",
    "DATA",
    "DB",
    "STORAGE",
    "WIRE",
    "CONC",
    "ASYNC",
    "NET",
    "MEM",
    "ERR",
    "INTEROP",
    "PERF",
    "STYLE",
    "TYPE",
    "REGEX",
    "MATH",
    "TIME",
    "STATE",
    "I18N",
    "TEST",
    "ARCH",
    "AST",
})

_AST_CATEGORIES = frozenset({"ARCH", "AST", "API", "DATA", "ERR", "SEC", "TYPE"})

_NATIVE_LINTER_HINTS: Dict[str, str] = {
    "python": "ruff or flake8 lint rule",
    "bash": "shellcheck rule",
    "sh": "shellcheck rule",
    "javascript": "ESLint rule",
    "typescript": "ESLint or tsc strict check",
    "go": "golangci-lint or go vet analyzer",
    "rust": "clippy lint or rustc deny attribute",
    "dart": "dart analyze custom lint rule",
    "ruby": "RuboCop cop",
    "sql": "SQLFluff rule",
    "java": "Error Prone or Checkstyle rule",
    "kotlin": "detekt or ktlint rule",
    "swift": "SwiftLint rule or Swift 6 compiler diagnostic",
    "csharp": "Roslyn analyzer rule",
    "dotnet": "Roslyn analyzer rule",
    "cpp": "clang-tidy check",
    "c": "clang-tidy check",
}

_HOOK_TEXT_TOKENS: Tuple[str, ...] = (
    "pretooluse",
    "hook",
    "git ",
    "makefile",
    "gate",
    "pause",
    "branch",
    "commit",
    "rebase",
    "cli ",
    "shell",
    "subprocess",
    "command",
)

_AST_TEXT_TOKENS: Tuple[str, ...] = (
    "ast",
    "shebang",
    "import",
    "dataclass",
    "decorator",
    "exception",
    "finally",
    "signature",
    "isinstance",
    "mutable default",
)

_LINTER_TEXT_TOKENS: Tuple[str, ...] = (
    "lint",
    "ruff",
    "flake8",
    "eslint",
    "shellcheck",
    "clippy",
    "format",
    "unused",
    "typing",
    "type check",
    "quote",
    "docstring",
)


@dataclass(frozen=True)
class EnforcementOption:
  """Immutable candidate deterministic enforcement mechanism for a scar.

  Attributes:
    mechanism: Canonical identifier (``semgrep``, ``ast_check``, ``linter``,
      or ``hook_script``).
    label: Short human-readable label for the enforcement mechanism.
    target_hint: Concrete rule path, analyzer name, or hook boundary suggestion.
  """

  mechanism: str
  label: str
  target_hint: str

  def to_dict(self) -> Dict[str, str]:
    """Serialize this enforcement option to a JSON-compatible dictionary.

    Returns:
      Dictionary containing ``mechanism``, ``label``, and ``targetHint``.
    """
    return {
        "mechanism": self.mechanism,
        "label": self.label,
        "targetHint": self.target_hint,
    }


@dataclass(frozen=True)
class AutomationCandidate:
  """Immutable Target 90 automation candidate for a threshold-crossing scar.

  Attributes:
    scar_id: Canonical uppercase scar identifier.
    title: Descriptive scar title from SQLite metadata.
    category: Canonical domain category code (or empty string if unknown).
    source_tier: Effective storage tier (``project``, ``user``, ``custom``,
      ``pack-local``, ``pack-bundled``, or ``bundled``).
    lifecycle: Current operational lifecycle (``active`` or ``dormant``).
    languages: Normalized language tags associated with the scar.
    exposure_kind: How the scar entered the current session (``queried``,
      ``cited``, or ``triggered``).
    cited_in_session: True when the scar was cited in current session artifacts.
    n_exposed: Cumulative distinct ticket runs exposing this scar.
    n_cited: Cumulative distinct ticket runs citing this scar.
    n_triggered: Cumulative distinct ticket runs where hooks triggered this scar.
    soak_healthy: Count of exposed runs marked ``healthy`` during soak.
    soak_hotfix: Count of exposed runs marked ``hotfix`` during soak.
    soak_rollback: Count of exposed runs marked ``rollback`` during soak.
    soak_pending: Count of exposed runs still ``pending`` soak review.
    axis1_regressions: Count of exposed runs with Axis 1 regressions or hotfix/rollback.
    axis1_failure_rate: Ratio ``axis1_regressions / n_exposed`` rounded to 4 decimals.
    threshold: Effective exposure threshold crossed by this candidate.
    crossover_formula: Canonical economic crossover formula (``D < N * C``).
    crossover_context: Concise Simple English ``D < N * C`` evaluation note.
    candidate_mechanisms: Ordered tuple of candidate ``EnforcementOption`` entries.
    recommended_action_kind: ``local_automate`` for mutable local/user/custom
      tiers, ``pack_source_rebuild`` for local or private Scar Packs, or
      ``upstream_automation_proposal`` for read-only bundled core or pack scars.
    recommended_action: Non-intrusive actionable next step in Simple English.
    db_path: Resolved SQLite database file path where the scar lives.
  """

  scar_id: str
  title: str
  category: str
  source_tier: str
  lifecycle: str
  languages: Tuple[str, ...]
  exposure_kind: str
  cited_in_session: bool
  n_exposed: int
  n_cited: int
  n_triggered: int
  soak_healthy: int
  soak_hotfix: int
  soak_rollback: int
  soak_pending: int
  axis1_regressions: int
  axis1_failure_rate: float
  threshold: int
  crossover_formula: str
  crossover_context: str
  candidate_mechanisms: Tuple[EnforcementOption, ...]
  recommended_action_kind: str
  recommended_action: str
  db_path: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this automation candidate into a JSON-compatible dictionary.

    Returns:
      Dictionary containing exposure metrics, ``D < N * C`` context,
      candidate enforcement mechanisms, and actionable guidance.
    """
    payload: Dict[str, Any] = {
        "scarId": self.scar_id,
        "title": self.title,
        "category": self.category,
        "sourceTier": self.source_tier,
        "lifecycle": self.lifecycle,
        "languages": list(self.languages),
        "exposureKind": self.exposure_kind,
        "citedInSession": self.cited_in_session,
        "nExposed": self.n_exposed,
        "nCited": self.n_cited,
        "nTriggered": self.n_triggered,
        "soakHealthy": self.soak_healthy,
        "soakHotfix": self.soak_hotfix,
        "soakRollback": self.soak_rollback,
        "soakPending": self.soak_pending,
        "axis1Regressions": self.axis1_regressions,
        "axis1FailureRate": self.axis1_failure_rate,
        "threshold": self.threshold,
        "crossoverFormula": self.crossover_formula,
        "crossoverContext": self.crossover_context,
        "candidateMechanisms": [opt.to_dict() for opt in self.candidate_mechanisms],
        "recommendedActionKind": self.recommended_action_kind,
        "recommendedAction": self.recommended_action,
    }
    if self.db_path:
      payload["dbPath"] = self.db_path
    return payload


@dataclass(frozen=True)
class AutomationEvaluationReport:
  """Immutable Target 90 evaluation summary across all session-exposed scars.

  Attributes:
    threshold: Effective exposure threshold applied during evaluation.
    inspected_count: Number of SQLite-tier exposed scars evaluated.
    excluded_enforced_count: Number of exposed scars skipped because they are
      already ``automated``, ``hybrid``, carry ``enforced_by``, or are inactive
      (``active == 0``).
    excluded_unresolved_count: Number of exposed scars skipped fail-closed
      because no readable SQLite row matched the ID across configured tiers.
    below_threshold_count: Number of non-enforced exposed scars strictly below
      ``threshold``.
    candidates: Ordered tuple of threshold-crossing ``AutomationCandidate`` items.
    summary: Concise Simple English summary when ``candidates`` is non-empty,
      or empty string when zero candidates crossed ``threshold``.
  """

  threshold: int
  inspected_count: int
  excluded_enforced_count: int
  excluded_unresolved_count: int
  below_threshold_count: int
  candidates: Tuple[AutomationCandidate, ...]
  summary: str

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this evaluation report into a JSON-compatible dictionary.

    Returns:
      Dictionary with threshold, counts, candidates list, and summary.
    """
    return {
        "automationExposureThreshold": self.threshold,
        "automationInspectedCount": self.inspected_count,
        "automationExcludedEnforcedCount": self.excluded_enforced_count,
        "automationExcludedUnresolvedCount": self.excluded_unresolved_count,
        "automationBelowThresholdCount": self.below_threshold_count,
        "automationCandidateCount": len(self.candidates),
        "automationCandidates": [cand.to_dict() for cand in self.candidates],
        "automationSummary": self.summary,
    }


def resolve_automation_exposure_threshold(
    config: Optional[Mapping[str, Any]] = None,
    *,
    override: Optional[int] = None,
) -> int:
  """Resolve the effective Target 90 automation exposure threshold.

  Validates an explicit ``override`` strictly (rejecting booleans and integers
  less than 1 with ``ValueError``). Otherwise reads
  ``config["scars"]["automationExposureThreshold"]`` and falls back safely to
  ``DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD`` (3).

  Args:
    config: Optional resolved workflow configuration mapping.
    override: Optional explicit positive integer override (for CLI flags).

  Returns:
    Validated positive integer exposure threshold (>= 1).

  Raises:
    ValueError: If ``override`` is provided and is not a positive integer.
  """
  if override is not None:
    if isinstance(override, bool) or not isinstance(override, int) or override < 1:
      raise ValueError(
          f"Invalid automation exposure threshold {override!r}. Expected an integer >= 1."
      )
    return override
  if isinstance(config, Mapping):
    scars_cfg = config.get("scars")
    if isinstance(scars_cfg, Mapping):
      return _parse_positive_int(
          scars_cfg.get("automationExposureThreshold"),
          DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD,
      )
  return DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD


def _primary_rule_language(languages: Sequence[str], scar_id: str) -> str:
  """Derive a clean lowercase language directory stem for Semgrep rule hints."""
  for lang in languages:
    cleaned = str(lang or "").strip().lower()
    if cleaned and cleaned != "universal":
      return cleaned
  parts = scar_id.strip().upper().split("-")
  if len(parts) >= 4 and parts[0] == "SCAR" and parts[1] == "LANG":
    return parts[2].lower()
  return "universal"


def _primary_framework_key(frameworks: Sequence[str], scar_id: str) -> str:
  """Derive a clean lowercase framework key for ``SCAR-FW-*`` rule hints."""
  norm_id = str(scar_id or "").strip().upper()
  if is_framework_scar_id(norm_id):
    try:
      fw_key, _ = parse_canonical_framework_namespace(
          extract_id_namespace_prefix(norm_id)
      )
      return fw_key
    except ValueError:
      parts = norm_id.split("-")
      if len(parts) >= 4 and parts[2]:
        return parts[2].lower()
  for fw in frameworks:
    cleaned = str(fw or "").strip().lower()
    if cleaned:
      return cleaned
  return ""


def _resolve_pack_id_from_db_path(
    db_path: str,
    *,
    plugin_root: Optional[str] = None,
) -> str:
  """Resolve canonical Scar Pack ID from ``pack.json`` or parent directory name."""
  if not db_path or not is_pack_db_path(db_path, plugin_root=plugin_root):
    return ""
  pack_dir = os.path.dirname(os.path.abspath(db_path))
  manifest_path = os.path.join(pack_dir, "pack.json")
  if os.path.isfile(manifest_path):
    try:
      with open(manifest_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
      if isinstance(raw, Mapping):
        raw_id = raw.get("id")
        if isinstance(raw_id, str) and raw_id.strip():
          return raw_id.strip().lower()
    except (OSError, ValueError, TypeError):
      pass
  return os.path.basename(pack_dir).strip().lower()


def classify_enforcement_mechanisms(
    *,
    scar_id: str,
    category: str = "",
    languages: Sequence[str] = (),
    title: str = "",
    wound: str = "",
    trap: str = "",
    circuit_breaker: str = "",
    reflex: str = "",
    keywords: Sequence[str] = (),
    source_tier: str = "bundled",
    frameworks: Sequence[str] = (),
    pack_id: str = "",
) -> Tuple[EnforcementOption, ...]:
  """Classify candidate deterministic enforcement mechanisms for a scar.

  Evaluates category, language tags, framework scope, Scar Pack identity, tier,
  and prose hints to recommend concrete mechanisms from ``semgrep``,
  ``ast_check``, ``linter``, ``hook_script``, ``pack_gate``, and ``tool_guard``.

  Args:
    scar_id: Canonical scar identifier.
    category: Domain category code (for example ``SEC``, ``DB``, ``GIT``).
    languages: Language tags associated with the scar.
    title: Scar title text.
    wound: Scar wound prose.
    trap: Scar trap prose.
    circuit_breaker: Optional circuit-breaker prose.
    reflex: Scar reflex prose.
    keywords: Optional happy-path keyword sequence.
    source_tier: Effective scar tier (``bundled``, ``pack-bundled``,
      ``pack-local``, ``project``, ``user``, or ``custom``) used to format
      tier-appropriate rule paths.
    frameworks: Optional sequence of framework slugs for ``SCAR-FW-*`` hints.
    pack_id: Optional canonical Scar Pack ID slug for ``SCAR-PACK-*`` hints.

  Returns:
    Non-empty ordered tuple of unique ``EnforcementOption`` recommendations.
  """
  norm_id = str(scar_id or "").strip().upper()
  norm_cat = str(category or "").strip().upper()
  norm_tier = str(source_tier or "bundled").strip().lower()
  norm_langs = tuple(
      str(lang).strip().lower()
      for lang in languages
      if isinstance(lang, str) and str(lang).strip()
  )
  primary_lang = _primary_rule_language(norm_langs, norm_id)
  clean_pack_id = str(pack_id or "").strip().lower()
  is_framework_scar = is_framework_scar_id(norm_id)
  fw_key = _primary_framework_key(frameworks, norm_id) if is_framework_scar else ""
  is_pack_scar = (
      norm_id.startswith("SCAR-PACK-")
      or norm_tier in ("pack-bundled", "pack-local")
      or bool(clean_pack_id)
  )
  text_blob = " ".join(
      [
          str(title or ""),
          str(wound or ""),
          str(trap or ""),
          str(circuit_breaker or ""),
          str(reflex or ""),
          " ".join(str(k) for k in keywords if isinstance(k, str)),
      ]
  ).lower()

  has_concrete_lang = any(lang != "universal" for lang in norm_langs) or (
      primary_lang != "universal"
  )
  is_hook_cat = norm_cat in _HOOK_SCRIPT_CATEGORIES
  is_code_cat = norm_cat in _CODE_PATTERN_CATEGORIES
  has_hook_signal = is_hook_cat or any(tok in text_blob for tok in _HOOK_TEXT_TOKENS)
  has_ast_signal = (
      norm_cat in _AST_CATEGORIES
      or primary_lang == "python"
      or any(tok in text_blob for tok in _AST_TEXT_TOKENS)
  )
  has_linter_signal = (
      primary_lang in _NATIVE_LINTER_HINTS
      or any(tok in text_blob for tok in _LINTER_TEXT_TOKENS)
  )
  has_semgrep_signal = (
      is_code_cat
      or is_framework_scar
      or has_concrete_lang
      or primary_lang in ("python", "bash", "sh", "javascript", "typescript", "go", "rust", "java")
  )

  if is_pack_scar:
    pack_slug = clean_pack_id or "<id>"
    semgrep_target_hint = f"packs/{pack_slug}/rules/{primary_lang}/{norm_id}.yaml"
  elif is_framework_scar and fw_key:
    semgrep_prefix = (
        "skills/makeflow/data/rules"
        if norm_tier == "bundled"
        else ".workflow/rules"
    )
    semgrep_target_hint = f"{semgrep_prefix}/frameworks/{fw_key}/{norm_id}.yaml"
  else:
    semgrep_prefix = (
        "skills/makeflow/data/rules"
        if norm_tier == "bundled"
        else ".workflow/rules"
    )
    semgrep_target_hint = f"{semgrep_prefix}/{primary_lang}/{norm_id}.yaml"

  semgrep_opt = EnforcementOption(
      mechanism="semgrep",
      label="Semgrep rule",
      target_hint=semgrep_target_hint,
  )
  ast_opt = EnforcementOption(
      mechanism="ast_check",
      label="AST check",
      target_hint=(
          "lib/guards/ast_scrub.py or language AST analyzer check"
          if primary_lang in ("python", "universal")
          else f"{primary_lang} AST static analyzer check"
      ),
  )
  linter_tool = _NATIVE_LINTER_HINTS.get(primary_lang, "native project linter rule")
  linter_opt = EnforcementOption(
      mechanism="linter",
      label="Native linter rule",
      target_hint=linter_tool,
  )
  hook_opt = EnforcementOption(
      mechanism="hook_script",
      label="PreToolUse hook or gate script",
      target_hint="PreToolUse hook guard (lib/guards/) or deterministic Make/CI script",
  )

  ordered: List[EnforcementOption] = []
  seen: Set[str] = set()

  def _add(option: EnforcementOption) -> None:
    if option.mechanism not in seen:
      seen.add(option.mechanism)
      ordered.append(option)

  if is_pack_scar:
    pack_slug = clean_pack_id or "<id>"
    pack_gate_opt = EnforcementOption(
        mechanism="pack_gate",
        label="Pack custom gate",
        target_hint=f"packs/{pack_slug}/gates/ (gate:<gate-id>)",
    )
    tool_guard_opt = EnforcementOption(
        mechanism="tool_guard",
        label="Declarative pack toolGuards",
        target_hint=(
            f"packs/{pack_slug}/pack.json toolGuards "
            f"(tool-guard:{pack_slug}:<rule-id>)"
        ),
    )
    if is_hook_cat or has_hook_signal:
      _add(tool_guard_opt)
      _add(pack_gate_opt)
      _add(semgrep_opt)
      if has_linter_signal:
        _add(linter_opt)
      if has_ast_signal and primary_lang == "python":
        _add(ast_opt)
    else:
      _add(semgrep_opt)
      _add(pack_gate_opt)
      _add(tool_guard_opt)
      if has_ast_signal:
        _add(ast_opt)
      if has_linter_signal:
        _add(linter_opt)
    return tuple(ordered)

  if is_hook_cat:
    _add(hook_opt)
    if has_linter_signal:
      _add(linter_opt)
    if has_semgrep_signal:
      _add(semgrep_opt)
    if has_ast_signal and primary_lang == "python":
      _add(ast_opt)
  else:
    if has_semgrep_signal:
      _add(semgrep_opt)
    if has_ast_signal:
      _add(ast_opt)
    if has_linter_signal:
      _add(linter_opt)
    if has_hook_signal or not ordered:
      _add(hook_opt)

  return tuple(ordered)


def _read_sqlite_scar_metadata_readonly(
    db_path: str,
    target_ids: Set[str],
) -> Dict[str, Dict[str, Any]]:
  """Read lifecycle and metadata rows for ``target_ids`` strictly read-only."""
  if not db_path or not target_ids or not os.path.isfile(db_path):
    return {}
  ro_uri = f"file:{urllib.parse.quote(os.path.abspath(db_path), safe='/')}?mode=ro"
  conn: Optional[sqlite3.Connection] = None
  try:
    conn = sqlite3.connect(ro_uri, uri=True)
    cur = conn.cursor()
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if cur.fetchone() is None:
      return {}
    cur.execute("PRAGMA table_info(scars)")
    available_cols = {
        str(row[1]).strip().lower() for row in cur.fetchall() if len(row) > 1
    }
    if "id" not in available_cols:
      return {}

    desired_cols = (
        "id",
        "title",
        "category",
        "languages",
        "frameworks",
        "wound",
        "trap",
        "circuit_breaker",
        "reflex",
        "keywords",
        "source",
        "active",
        "lifecycle",
        "enforced_by",
    )
    selected_cols = [col for col in desired_cols if col in available_cols]
    sorted_ids = sorted(target_ids)
    placeholders = ", ".join("?" for _ in sorted_ids)
    sql = (
        f"SELECT {', '.join(selected_cols)} FROM scars "
        f"WHERE UPPER(id) IN ({placeholders})"
    )
    cur.execute(sql, sorted_ids)
    results: Dict[str, Dict[str, Any]] = {}
    for row in cur.fetchall():
      record = {
          selected_cols[idx]: row[idx] for idx in range(len(selected_cols))
      }
      norm_id = str(record.get("id") or "").strip().upper()
      if not norm_id:
        continue
      raw_active = record.get("active", 1)
      is_active = True if raw_active is None else bool(int(raw_active))
      try:
        lifecycle = normalize_lifecycle(
            record.get("lifecycle"), default=LIFECYCLE_ACTIVE
        )
      except ValueError:
        lifecycle = LIFECYCLE_ACTIVE
      try:
        enforced_by = normalize_enforced_by(record.get("enforced_by"))
      except ValueError:
        enforced_by = None
      results[norm_id] = {
          "id": norm_id,
          "title": str(record.get("title") or "").strip(),
          "category": str(record.get("category") or "").strip().upper(),
          "languages": tuple(
              str(x).strip().lower()
              for x in parse_json_list(record.get("languages") or "[]")
              if str(x).strip()
          ),
          "frameworks": tuple(
              str(x).strip().lower()
              for x in parse_json_list(record.get("frameworks") or "[]")
              if str(x).strip()
          ),
          "wound": str(record.get("wound") or "").strip(),
          "trap": str(record.get("trap") or "").strip(),
          "circuit_breaker": str(record.get("circuit_breaker") or "").strip(),
          "reflex": str(record.get("reflex") or "").strip(),
          "keywords": tuple(
              str(x).strip()
              for x in parse_json_list(record.get("keywords") or "[]")
              if str(x).strip()
          ),
          "source": str(record.get("source") or "").strip().lower(),
          "active": is_active,
          "lifecycle": lifecycle,
          "enforced_by": enforced_by,
          "db_path": os.path.abspath(db_path),
      }
    return results
  except sqlite3.Error:
    return {}
  finally:
    if conn is not None:
      conn.close()


def _infer_tier_from_db_path(
    db_path: str,
    *,
    project_db: Optional[str],
    user_db: Optional[str],
    bundled_db: Optional[str],
    fallback: str,
    pack_databases: Sequence[str] = (),
    plugin_root: Optional[str] = None,
) -> str:
  """Map a resolved SQLite database file path to its canonical source tier."""
  if not db_path:
    return fallback
  real_db = os.path.realpath(db_path)
  if project_db and real_db == os.path.realpath(project_db):
    return "project"
  if user_db and real_db == os.path.realpath(user_db):
    return "user"
  if bundled_db and real_db == os.path.realpath(bundled_db):
    return "bundled"
  if is_bundled_pack_db_path(db_path, plugin_root=plugin_root):
    return "pack-bundled"
  pack_real = {os.path.realpath(p) for p in pack_databases if p}
  if real_db in pack_real or is_pack_db_path(db_path, plugin_root=plugin_root):
    return "pack-local"
  return "custom"


def _build_recommended_action(
    scar_id: str,
    source_tier: str,
    db_path: str,
    *,
    plugin_root: Optional[str] = None,
) -> Tuple[str, str]:
  """Build non-intrusive tier-appropriate automation action guidance."""
  eff_tier = str(source_tier or "").strip().lower()
  if eff_tier == "custom" and is_pack_db_path(db_path, plugin_root=plugin_root):
    eff_tier = (
        "pack-bundled"
        if is_bundled_pack_db_path(db_path, plugin_root=plugin_root)
        else "pack-local"
    )
  if eff_tier == "pack-bundled":
    pack_dir = os.path.dirname(db_path) if db_path else ""
    pack_id = os.path.basename(pack_dir) if pack_dir else "<pack-id>"
    return (
        "upstream_automation_proposal",
        (
            f"Bundled Scar Pack scar {scar_id} (pack '{pack_id}') is read-only "
            "locally. Check open issues for duplicates and ask for explicit "
            "human confirmation (SCAR-PROC-0108) before proposing an upstream "
            f"pack Semgrep rule or custom gate for packs/{pack_id}/ on "
            "hedges333/makeflow-skill."
        ),
    )
  if eff_tier == "pack-local":
    pack_dir = os.path.dirname(db_path) if db_path else ""
    pack_dir_hint = pack_dir or "packs/<id>"
    scars_dir_hint = (
        os.path.join(pack_dir, "scars") + "/"
        if pack_dir
        else "packs/<id>/scars/"
    )
    return (
        "pack_source_rebuild",
        (
            f"Scar Pack scar {scar_id} compiles from source JSON under "
            f"{scars_dir_hint} (do not mutate scars_registry.db directly). "
            f"Update the scar JSON lifecycle and enforced_by fields under "
            f"{scars_dir_hint} alongside your pack Semgrep rule or custom gate, "
            f"then rebuild with 'python3 scripts/scar_pack.py build {pack_dir_hint}'."
        ),
    )
  if eff_tier == "bundled":
    return (
        "upstream_automation_proposal",
        (
            f"Bundled scar {scar_id} is read-only locally. Check open issues for "
            "duplicates and ask for explicit human confirmation (SCAR-PROC-0108) "
            "before proposing an upstream automation ticket (or MIT Semgrep rule "
            "via 'scar_miner.py upstream-submit --semgrep-rule <path> --preview') "
            "on hedges333/makeflow-skill."
        ),
    )
  if eff_tier == "user":
    return (
        "local_automate",
        (
            f"Run 'python3 scripts/scar_miner.py automate-plan --tier user --id {scar_id}' "
            "to choose a format (Semgrep YAML via 'author-rule', native linter, test/script, "
            f"or prose), or run 'python3 scripts/scar_miner.py automate --tier user --id {scar_id} "
            "--enforced-by <ref> [--lifecycle automated|hybrid]' once deterministic "
            "enforcement exists."
        ),
    )
  if eff_tier == "custom":
    db_hint = db_path or "<path>"
    return (
        "local_automate",
        (
            f"Run 'python3 scripts/scar_miner.py automate-plan --tier custom "
            f"--custom-db {db_hint} --id {scar_id}' to choose a format (Semgrep YAML "
            "via 'author-rule', native linter, test/script, or prose), or run "
            f"'python3 scripts/scar_miner.py automate --tier custom "
            f"--custom-db {db_hint} --id {scar_id} --enforced-by <ref> "
            "[--lifecycle automated|hybrid]' once deterministic enforcement exists."
        ),
    )
  return (
      "local_automate",
      (
          f"Run 'python3 scripts/scar_miner.py automate-plan --tier project --workspace . "
          f"--id {scar_id}' to choose a format (Semgrep YAML via 'author-rule', native "
          "linter, test/script, or prose), or run 'python3 scripts/scar_miner.py "
          f"automate --tier project --workspace . --id {scar_id} --enforced-by <ref> "
          "[--lifecycle automated|hybrid]' once deterministic enforcement exists."
      ),
  )


def _extract_entry_fields(entry: Any) -> Tuple[str, str, str]:
  """Normalize an ExposedScarEntry or serialized exposure dict into ``(id, tier, kind)``."""
  if isinstance(entry, Mapping):
    sid = str(entry.get("scarId") or entry.get("scar_id") or "").strip().upper()
    tier = str(entry.get("sourceTier") or entry.get("source_tier") or "").strip().lower()
    kind = str(entry.get("exposureKind") or entry.get("exposure_kind") or "queried").strip().lower()
    return sid, tier, kind
  sid = str(getattr(entry, "scar_id", "") or "").strip().upper()
  tier = str(getattr(entry, "source_tier", "") or "").strip().lower()
  kind = str(getattr(entry, "exposure_kind", "queried") or "queried").strip().lower()
  return sid, tier, kind


class SessionAutomationEvaluator:
  """Evaluates session-exposed non-enforced scars against cumulative telemetry."""

  def __init__(
      self,
      *,
      threshold: int = DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD,
      db_paths: Optional[Sequence[str]] = None,
      project_db: Optional[str] = None,
      user_db: Optional[str] = None,
      bundled_db: Optional[str] = None,
      pack_databases: Optional[Sequence[str]] = None,
      plugin_root: Optional[str] = None,
      telemetry_metrics: Optional[Mapping[Tuple[str, str], Mapping[str, Any]]] = None,
  ) -> None:
    """Initialize SessionAutomationEvaluator with injected read-only collaborators.

    Args:
      threshold: Positive integer exposure threshold (>= 1) required to surface
        a scar as an automation candidate.
      db_paths: Ordered sequence of existing SQLite scar registry paths from
        highest to lowest precedence.
      project_db: Optional project-local SQLite scar database path for tier labeling.
      user_db: Optional user-wide SQLite scar database path for tier labeling.
      bundled_db: Optional bundled SQLite scar database path for tier labeling.
      pack_databases: Optional sequence of compiled Scar Pack SQLite registry
        paths used to distinguish pack databases from custom databases.
      plugin_root: Optional Makeflow plugin root directory override used to
        distinguish bundled Makeflow packs from local or private packs.
      telemetry_metrics: Optional mapping from ``(scar_id, source_tier)`` to
        historical telemetry metric dictionaries containing ``runIds``,
        ``citedRunIds``, ``triggeredRunIds``, soak counts, and Axis 1 counts.

    Raises:
      ValueError: If ``threshold`` is not a positive integer.
    """
    self.threshold = resolve_automation_exposure_threshold(override=threshold)
    self.db_paths: Tuple[str, ...] = tuple(db_paths) if db_paths else ()
    self.project_db = project_db
    self.user_db = user_db
    self.bundled_db = bundled_db
    self.pack_databases: Tuple[str, ...] = (
        tuple(pack_databases) if pack_databases else ()
    )
    self.plugin_root = plugin_root
    self.telemetry_metrics = telemetry_metrics or {}

  def _resolve_shadowed_metadata(
      self,
      scar_ids: Iterable[str],
  ) -> Dict[str, Dict[str, Any]]:
    """Lookup scar metadata across configured SQLite DBs advancing shadowing per tier."""
    remaining: Set[str] = {
        str(sid).strip().upper() for sid in scar_ids if str(sid).strip()
    }
    resolved: Dict[str, Dict[str, Any]] = {}
    for db_path in self.db_paths:
      if not remaining:
        break
      tier_rows = _read_sqlite_scar_metadata_readonly(db_path, remaining)
      # Advance shadowing strictly after each tier finishes (SCAR-DATA-0007).
      for norm_id, row in tier_rows.items():
        if norm_id not in resolved:
          resolved[norm_id] = row
      remaining -= set(tier_rows.keys())
    return resolved

  def _lookup_telemetry_row(
      self,
      scar_id: str,
      source_tier: str,
      fallback_tier: str,
  ) -> Mapping[str, Any]:
    """Find cumulative telemetry metrics for ``scar_id`` matching tier or fallback tier."""
    exact = self.telemetry_metrics.get((scar_id, source_tier))
    legacy_bundled = (
        self.telemetry_metrics.get((scar_id, "bundled"))
        if source_tier in ("pack-bundled", "pack-local")
        else None
    )
    if exact is not None and legacy_bundled is not None:
      exact_runs = set(exact.get("runIds") or ())
      legacy_runs = set(legacy_bundled.get("runIds") or ())
      merged_runs = exact_runs | legacy_runs
      merged_cited = set(exact.get("citedRunIds") or ()) | set(
          legacy_bundled.get("citedRunIds") or ()
      )
      merged_triggered = set(exact.get("triggeredRunIds") or ()) | set(
          legacy_bundled.get("triggeredRunIds") or ()
      )
      return {
          "runIds": frozenset(merged_runs),
          "citedRunIds": frozenset(merged_cited),
          "triggeredRunIds": frozenset(merged_triggered),
          "nExposed": (
              len(merged_runs)
              if merged_runs
              else int(exact.get("nExposed", 0))
              + int(legacy_bundled.get("nExposed", 0))
          ),
          "nCited": (
              len(merged_cited)
              if merged_cited
              else int(exact.get("nCited", 0))
              + int(legacy_bundled.get("nCited", 0))
          ),
          "nTriggered": (
              len(merged_triggered)
              if merged_triggered
              else int(exact.get("nTriggered", 0))
              + int(legacy_bundled.get("nTriggered", 0))
          ),
          "soakHealthy": int(exact.get("soakHealthy", 0))
          + int(legacy_bundled.get("soakHealthy", 0)),
          "soakHotfix": int(exact.get("soakHotfix", 0))
          + int(legacy_bundled.get("soakHotfix", 0)),
          "soakRollback": int(exact.get("soakRollback", 0))
          + int(legacy_bundled.get("soakRollback", 0)),
          "soakPending": int(exact.get("soakPending", 0))
          + int(legacy_bundled.get("soakPending", 0)),
          "axis1Regressions": int(exact.get("axis1Regressions", 0))
          + int(legacy_bundled.get("axis1Regressions", 0)),
      }
    if exact is not None:
      return exact
    if fallback_tier and fallback_tier != source_tier:
      alt = self.telemetry_metrics.get((scar_id, fallback_tier))
      if alt is not None:
        return alt
    if legacy_bundled is not None:
      return legacy_bundled
    return {}

  def _build_candidate(
      self,
      *,
      sid: str,
      meta: Mapping[str, Any],
      effective_tier: str,
      exposure_kind: str,
      cited_in_session: bool,
      n_exposed: int,
      n_cited: int,
      n_triggered: int,
      soak_healthy: int,
      soak_hotfix: int,
      soak_rollback: int,
      soak_pending: int,
      axis1_regressions: int,
  ) -> AutomationCandidate:
    """Build a frozen ``AutomationCandidate`` from resolved metadata and metrics."""
    title = meta["title"] or sid
    category = meta["category"]
    languages = meta["languages"]
    db_path = meta["db_path"]
    axis1_failure_rate = (
        round(axis1_regressions / n_exposed, 4) if n_exposed > 0 else 0.0
    )
    resolved_pack_id = (
        _resolve_pack_id_from_db_path(db_path, plugin_root=self.plugin_root)
        if effective_tier in ("pack-bundled", "pack-local")
        else ""
    )
    mechanisms = classify_enforcement_mechanisms(
        scar_id=sid,
        category=category,
        languages=languages,
        title=title,
        wound=meta["wound"],
        trap=meta["trap"],
        circuit_breaker=meta["circuit_breaker"],
        reflex=meta["reflex"],
        keywords=meta["keywords"],
        source_tier=effective_tier,
        frameworks=meta.get("frameworks", ()),
        pack_id=resolved_pack_id,
    )
    action_kind, action_text = _build_recommended_action(
        sid, effective_tier, db_path, plugin_root=self.plugin_root
    )
    crossover_context = (
        f"Exposed in {n_exposed} session(s) and cited in {n_cited} "
        f"(threshold {self.threshold}). "
        f"Check {AUTOMATION_CROSSOVER_FORMULA} for future runs. "
        "Automate this scar to automated or hybrid enforcement when D is lower."
    )
    return AutomationCandidate(
        scar_id=sid,
        title=title,
        category=category,
        source_tier=effective_tier,
        lifecycle=meta["lifecycle"],
        languages=languages,
        exposure_kind=exposure_kind,
        cited_in_session=cited_in_session,
        n_exposed=n_exposed,
        n_cited=n_cited,
        n_triggered=n_triggered,
        soak_healthy=soak_healthy,
        soak_hotfix=soak_hotfix,
        soak_rollback=soak_rollback,
        soak_pending=soak_pending,
        axis1_regressions=axis1_regressions,
        axis1_failure_rate=axis1_failure_rate,
        threshold=self.threshold,
        crossover_formula=AUTOMATION_CROSSOVER_FORMULA,
        crossover_context=crossover_context,
        candidate_mechanisms=mechanisms,
        recommended_action_kind=action_kind,
        recommended_action=action_text,
        db_path=db_path,
    )

  def evaluate(
      self,
      exposed_scars: Sequence[Any],
      *,
      cited_scar_ids: Sequence[str] = (),
      current_run_id: str = "",
  ) -> AutomationEvaluationReport:
    """Evaluate all session-exposed scars and return threshold-crossing candidates.

    Fails closed whenever a scar ID cannot be resolved in any readable SQLite
    registry across configured tiers, never fabricating ``active`` metadata.

    Args:
      exposed_scars: Sequence of ``ExposedScarEntry`` objects or serialized
        exposure dictionaries from the active session.
      cited_scar_ids: Optional sequence of scar IDs cited in session artifacts.
      current_run_id: Deterministic run identifier for the active ticket used
        to merge current-session exposures without double counting.

    Returns:
      Frozen ``AutomationEvaluationReport`` with sorted candidates and summary.
    """
    cited_set: Set[str] = {
        str(sid).strip().upper()
        for sid in cited_scar_ids
        if isinstance(sid, str) and sid.strip()
    }
    sqlite_entries: List[Tuple[str, str, str]] = []
    seen_ids: Set[str] = set()
    for raw_entry in exposed_scars:
      sid, tier, kind = _extract_entry_fields(raw_entry)
      if not sid or sid in seen_ids:
        continue
      if tier not in _SQLITE_TIERS:
        continue
      seen_ids.add(sid)
      sqlite_entries.append((sid, tier, kind))

    metadata_by_id = self._resolve_shadowed_metadata(
        sid for sid, _, _ in sqlite_entries
    )

    excluded_enforced = 0
    excluded_unresolved = 0
    below_threshold = 0
    candidates: List[AutomationCandidate] = []
    clean_run_id = str(current_run_id or "").strip()

    for sid, entry_tier, exposure_kind in sqlite_entries:
      meta = metadata_by_id.get(sid)
      # Fail closed when no readable SQLite row confirms current lifecycle.
      if meta is None:
        excluded_unresolved += 1
        continue

      lifecycle = meta["lifecycle"]
      enforced_by = meta["enforced_by"]
      is_active = bool(meta["active"])
      if (
          not is_active
          or lifecycle in ENFORCED_SCAR_LIFECYCLES
          or enforced_by is not None
      ):
        excluded_enforced += 1
        continue

      effective_tier = _infer_tier_from_db_path(
          meta["db_path"],
          project_db=self.project_db,
          user_db=self.user_db,
          bundled_db=self.bundled_db,
          fallback=entry_tier,
          pack_databases=self.pack_databases,
          plugin_root=self.plugin_root,
      )

      cited_in_session = exposure_kind == "cited" or sid in cited_set
      triggered_in_session = exposure_kind == "triggered"

      hist = self._lookup_telemetry_row(sid, effective_tier, entry_tier)
      hist_runs = set(hist.get("runIds") or ())
      hist_cited = set(hist.get("citedRunIds") or ())
      hist_triggered = set(hist.get("triggeredRunIds") or ())

      already_ingested = bool(clean_run_id and clean_run_id in hist_runs)
      n_exposed = len(hist_runs) + (0 if already_ingested else 1)
      if cited_in_session:
        already_cited = bool(clean_run_id and clean_run_id in hist_cited)
        n_cited = len(hist_cited) + (0 if already_cited else 1)
      else:
        n_cited = len(hist_cited)
      if triggered_in_session:
        already_triggered = bool(clean_run_id and clean_run_id in hist_triggered)
        n_triggered = len(hist_triggered) + (0 if already_triggered else 1)
      else:
        n_triggered = len(hist_triggered)

      soak_healthy = int(hist.get("soakHealthy", 0))
      soak_hotfix = int(hist.get("soakHotfix", 0))
      soak_rollback = int(hist.get("soakRollback", 0))
      soak_pending = int(hist.get("soakPending", 0)) + (0 if already_ingested else 1)
      axis1_regressions = int(hist.get("axis1Regressions", 0))

      if n_exposed < self.threshold:
        below_threshold += 1
        continue

      candidates.append(
          self._build_candidate(
              sid=sid,
              meta=meta,
              effective_tier=effective_tier,
              exposure_kind=exposure_kind,
              cited_in_session=cited_in_session,
              n_exposed=n_exposed,
              n_cited=n_cited,
              n_triggered=n_triggered,
              soak_healthy=soak_healthy,
              soak_hotfix=soak_hotfix,
              soak_rollback=soak_rollback,
              soak_pending=soak_pending,
              axis1_regressions=axis1_regressions,
          )
      )

    candidates.sort(key=lambda c: (-c.n_exposed, -c.n_cited, c.scar_id))
    ordered_candidates = tuple(candidates)
    if ordered_candidates:
      count = len(ordered_candidates)
      noun = "scar" if count == 1 else "scars"
      ids_preview = ", ".join(c.scar_id for c in ordered_candidates)
      summary = (
          f"{count} non-enforced session-exposed {noun} reached the exposure "
          f"threshold ({self.threshold}): {ids_preview}. Review D < N * C "
          "automation options optionally without blocking closeout."
      )
    else:
      summary = ""

    return AutomationEvaluationReport(
        threshold=self.threshold,
        inspected_count=len(sqlite_entries),
        excluded_enforced_count=excluded_enforced,
        excluded_unresolved_count=excluded_unresolved,
        below_threshold_count=below_threshold,
        candidates=ordered_candidates,
        summary=summary,
    )

  def evaluate_global(
      self,
      *,
      tier: str = "all",
      min_cited: int = 0,
      sort_by: str = "exposed",
  ) -> AutomationEvaluationReport:
    """Rank all non-enforced active SQLite scars in ``telemetry_metrics`` offline.

    Reuses shadowed metadata resolution, fail-closed exclusion of enforced,
    inactive, and unresolved scars, and ``classify_enforcement_mechanisms()``
    without incrementing exposure counts for a synthetic active session.

    Args:
      tier: SQLite tier filter (``all``, ``bundled``, ``pack-bundled``,
        ``pack-local``, ``user``, ``project``, or ``custom``).
      min_cited: Non-negative minimum ``N_cited`` filter (default ``0``).
      sort_by: Ranking sort key (``exposed``, ``cited``, or ``regressions``).

    Returns:
      Frozen ``AutomationEvaluationReport`` containing ranked candidates.

    Raises:
      ValueError: If ``tier``, ``min_cited``, or ``sort_by`` is invalid.
    """
    clean_tier = str(tier or "all").strip().lower()
    if clean_tier not in VALID_GLOBAL_AUTOMATION_TIERS:
      raise ValueError(
          f"Invalid tier filter '{tier}'. Expected one of: "
          f"{', '.join(VALID_GLOBAL_AUTOMATION_TIERS)}."
      )
    if (
        isinstance(min_cited, bool)
        or not isinstance(min_cited, int)
        or min_cited < 0
    ):
      raise ValueError("min_cited must be a non-negative integer.")
    clean_sort = str(sort_by or "exposed").strip().lower()
    if clean_sort not in VALID_AUTOMATION_SORT_KEYS:
      raise ValueError(
          f"Invalid sort key '{sort_by}'. Expected one of: "
          f"{', '.join(VALID_AUTOMATION_SORT_KEYS)}."
      )

    # Deduplicate SQLite-tier telemetry rows by uppercase scar ID.
    fallback_tier_by_id: Dict[str, str] = {}
    for (raw_sid, raw_tier), row in sorted(self.telemetry_metrics.items()):
      norm_sid = str(raw_sid or "").strip().upper()
      norm_tier = str(raw_tier or "").strip().lower()
      if not norm_sid or norm_tier not in _SQLITE_TIERS:
        continue
      if norm_sid not in fallback_tier_by_id:
        fallback_tier_by_id[norm_sid] = norm_tier
      else:
        prev_row = self.telemetry_metrics.get(
            (norm_sid, fallback_tier_by_id[norm_sid]), {}
        )
        if int(row.get("nExposed", 0)) > int(prev_row.get("nExposed", 0)):
          fallback_tier_by_id[norm_sid] = norm_tier

    metadata_by_id = self._resolve_shadowed_metadata(fallback_tier_by_id.keys())

    inspected = 0
    excluded_enforced = 0
    excluded_unresolved = 0
    below_threshold = 0
    candidates: List[AutomationCandidate] = []

    for sid, fallback_tier in sorted(fallback_tier_by_id.items()):
      meta = metadata_by_id.get(sid)
      if meta is None:
        if clean_tier == "all" or fallback_tier == clean_tier:
          inspected += 1
          excluded_unresolved += 1
        continue

      effective_tier = _infer_tier_from_db_path(
          meta["db_path"],
          project_db=self.project_db,
          user_db=self.user_db,
          bundled_db=self.bundled_db,
          fallback=fallback_tier,
          pack_databases=self.pack_databases,
          plugin_root=self.plugin_root,
      )
      if clean_tier != "all" and effective_tier != clean_tier:
        continue

      inspected += 1
      if (
          not bool(meta["active"])
          or meta["lifecycle"] in ENFORCED_SCAR_LIFECYCLES
          or meta["enforced_by"] is not None
      ):
        excluded_enforced += 1
        continue

      hist = self._lookup_telemetry_row(sid, effective_tier, fallback_tier)
      n_exposed = int(hist.get("nExposed", 0))
      n_cited = int(hist.get("nCited", 0))
      n_triggered = int(hist.get("nTriggered", 0))
      soak_healthy = int(hist.get("soakHealthy", 0))
      soak_hotfix = int(hist.get("soakHotfix", 0))
      soak_rollback = int(hist.get("soakRollback", 0))
      soak_pending = int(hist.get("soakPending", 0))
      axis1_regressions = int(hist.get("axis1Regressions", 0))

      if n_exposed < self.threshold or n_cited < min_cited:
        below_threshold += 1
        continue

      exposure_kind = (
          "triggered"
          if n_triggered > 0
          else ("cited" if n_cited > 0 else "queried")
      )
      candidates.append(
          self._build_candidate(
              sid=sid,
              meta=meta,
              effective_tier=effective_tier,
              exposure_kind=exposure_kind,
              cited_in_session=False,
              n_exposed=n_exposed,
              n_cited=n_cited,
              n_triggered=n_triggered,
              soak_healthy=soak_healthy,
              soak_hotfix=soak_hotfix,
              soak_rollback=soak_rollback,
              soak_pending=soak_pending,
              axis1_regressions=axis1_regressions,
          )
      )

    if clean_sort == "cited":
      candidates.sort(
          key=lambda c: (-c.n_cited, -c.n_exposed, -c.axis1_regressions, c.scar_id)
      )
    elif clean_sort == "regressions":
      candidates.sort(
          key=lambda c: (-c.axis1_regressions, -c.n_exposed, -c.n_cited, c.scar_id)
      )
    else:
      candidates.sort(
          key=lambda c: (-c.n_exposed, -c.n_cited, -c.axis1_regressions, c.scar_id)
      )

    ordered_candidates = tuple(candidates)
    if ordered_candidates:
      count = len(ordered_candidates)
      noun = "scar" if count == 1 else "scars"
      ids_preview = ", ".join(c.scar_id for c in ordered_candidates[:5])
      if count > 5:
        ids_preview += f" (+{count - 5} more)"
      summary = (
          f"{count} non-enforced SQLite {noun} matched offline ranking "
          f"(tier={clean_tier}, threshold={self.threshold}, min_cited={min_cited}, "
          f"sort={clean_sort}): {ids_preview}."
      )
    else:
      summary = ""

    return AutomationEvaluationReport(
        threshold=self.threshold,
        inspected_count=inspected,
        excluded_enforced_count=excluded_enforced,
        excluded_unresolved_count=excluded_unresolved,
        below_threshold_count=below_threshold,
        candidates=ordered_candidates,
        summary=summary,
    )


def render_automation_candidates_text(
    report: AutomationEvaluationReport,
    *,
    telemetry_db_path: str = "",
    tier: str = "all",
    min_cited: int = 0,
    sort_by: str = "exposed",
) -> str:
  """Render an offline global automation-candidate ranking report as plain text.

  Args:
    report: Frozen ``AutomationEvaluationReport`` from ``evaluate_global()``.
    telemetry_db_path: Optional resolved path to ``scar_telemetry.db``.
    tier: Active SQLite tier filter label.
    min_cited: Active minimum citation count filter.
    sort_by: Active ranking sort key.

  Returns:
    Human-readable multi-line plain-text summary with metrics, enforcement
    mechanisms, and next CLI steps.
  """
  lines: List[str] = [
      (
          f"Offline Automation Candidates ({len(report.candidates)} matched; "
          f"tier={tier}, threshold={report.threshold}, min_cited={min_cited}, sort={sort_by})"
      ),
  ]
  if telemetry_db_path:
    lines.append(f"Telemetry DB: {telemetry_db_path}")
  lines.append(
      f"Inspected={report.inspected_count}, excluded_enforced={report.excluded_enforced_count}, "
      f"excluded_unresolved={report.excluded_unresolved_count}, "
      f"below_threshold={report.below_threshold_count}"
  )
  if not report.candidates:
    lines.append("No non-enforced SQLite scars matched the current filters.")
    return "\n".join(lines) + "\n"

  for idx, cand in enumerate(report.candidates, start=1):
    mechs = ", ".join(
        f"{opt.mechanism} ({opt.label}: {opt.target_hint})"
        for opt in cand.candidate_mechanisms
    )
    soak_str = (
        f"healthy={cand.soak_healthy}, hotfix={cand.soak_hotfix}, "
        f"rollback={cand.soak_rollback}, pending={cand.soak_pending}"
    )
    lines.append(f"{idx}. {cand.scar_id} [{cand.source_tier}] {cand.title}")
    lines.append(
        f"   Metrics: N_exposed={cand.n_exposed}, N_cited={cand.n_cited}, "
        f"N_triggered={cand.n_triggered}, soak=({soak_str}), "
        f"axis1Regressions={cand.axis1_regressions}"
    )
    lines.append(f"   Mechanisms: {mechs}")
    lines.append(f"   Next step: {cand.recommended_action}")
  return "\n".join(lines) + "\n"


def render_automation_candidates_markdown(
    report: Optional[AutomationEvaluationReport],
) -> str:
  """Render a concise Simple English Markdown section for automation candidates.

  Returns an empty string when ``report`` is ``None`` or contains zero
  threshold-crossing candidates so Target 90 briefings stay free of noise.

  Args:
    report: Optional ``AutomationEvaluationReport`` produced during audit.

  Returns:
    Formatted Markdown string, or ``""`` when no candidates crossed threshold.
  """
  if report is None or not report.candidates:
    return ""

  lines: List[str] = [
      "",
      "## Automation Candidates (D < N * C)",
      "",
      (
          f"These non-enforced scars reached the cumulative exposure threshold "
          f"({report.threshold}). Review whether deterministic enforcement pays "
          "off across future runs. Automation is optional and never blocks closeout."
      ),
      "",
  ]
  for cand in report.candidates:
    mech_summary = ", ".join(
        f"{opt.label} ({opt.target_hint})" for opt in cand.candidate_mechanisms
    )
    soak_summary = (
        f"healthy={cand.soak_healthy}, hotfix={cand.soak_hotfix}, "
        f"rollback={cand.soak_rollback}, pending={cand.soak_pending}"
    )
    lines.append(f"- **{cand.scar_id}** (`{cand.source_tier}`): {cand.title}")
    lines.append(
        f"  - Exposure: `N_exposed={cand.n_exposed}`, `N_cited={cand.n_cited}`, "
        f"soak ({soak_summary}), Axis 1 regressions={cand.axis1_regressions}"
    )
    lines.append(f"  - Candidate checks: {mech_summary}")
    lines.append(f"  - Next step: {cand.recommended_action}")
  return "\n".join(lines) + "\n"

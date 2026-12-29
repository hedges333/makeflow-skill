"""SQLite schema DDL, four-state lifecycle contract, migrations, and tier ID allocation (GH-317, GH-391, GH-531).

Owns canonical ``scars`` column definitions, four-state lifecycle
(``active``, ``hybrid``, ``automated``, ``dormant``) and ``D < N * C``
automation helpers, pipeline SQL predicates, FTS5 table creation and rebuild
helpers, curation-column and legacy lifecycle migrations, raw-hash backfills,
and collision-free tier-scoped scar ID allocation.
"""

from dataclasses import dataclass
import hashlib
import json
import math
import os
import re
import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple
import urllib.parse

from lib.config.normalizers import expand_user_path
from lib.scars.ontology import normalize_domain_category

DEFAULT_REGISTRY_URL = "https://syntheticscars.org/registry.json"
RAW_HASH_VERSION = "4fields-v1"

LIFECYCLE_ACTIVE = "active"
LIFECYCLE_HYBRID = "hybrid"
LIFECYCLE_AUTOMATED = "automated"
LIFECYCLE_DORMANT = "dormant"

ENFORCED_SCAR_LIFECYCLES: Tuple[str, ...] = (
    LIFECYCLE_HYBRID,
    LIFECYCLE_AUTOMATED,
)
VALID_SCAR_LIFECYCLES: Tuple[str, ...] = (
    LIFECYCLE_ACTIVE,
    LIFECYCLE_HYBRID,
    LIFECYCLE_AUTOMATED,
    LIFECYCLE_DORMANT,
)
VALID_QUERY_LIFECYCLES: Tuple[str, ...] = (
    *VALID_SCAR_LIFECYCLES,
    "all",
)
LEGACY_LIFECYCLE_ALIASES: Dict[str, str] = {
    "graduated": LIFECYCLE_AUTOMATED,
}

PERMISSIVE_SCAR_LICENSES: Tuple[str, ...] = (
    "MIT",
    "Apache-2.0",
    "BSD-3-Clause",
    "BSD-2-Clause",
    "0BSD",
    "Zlib",
    "BSL-1.0",
    "PSF-2.0",
    "PostgreSQL",
    "CC0-1.0",
    "CC-BY-3.0",
    "CC-BY-4.0",
    "Public-Domain",
)

_PERMISSIVE_SCAR_LICENSE_SET = frozenset(PERMISSIVE_SCAR_LICENSES)

_DORMANT_STATUS_RE = re.compile(r"^\s*dormant\b", re.IGNORECASE)
_CODE_GRADUATED_STATUS_RE = re.compile(
    r"(?:^automated\b|^code[\s_-]*graduated\b|^enforced\b|^graduated\s*\(\s*(?:code|enforced|deterministic|lint|hook|test|gate|schema)\b)",
    re.IGNORECASE,
)

AUTOMATION_CROSSOVER_FORMULA = "D < N * C"
AUTOMATION_CROSSOVER_QUESTION = (
    "Does deterministic enforcement satisfy D < N * C (one-time build cost D "
    "less than expected runs N times per-run prose cost C)? If a deterministic "
    "lint, test, schema gate, or hook enforces this rule, transition the scar "
    "to automated (or hybrid when uncovered surfaces still need prose) with "
    "enforced_by."
)


@dataclass(frozen=True)
class AutomationAssessment:
  """Immutable result of evaluating the D < N * C automation crossover law.

  Attributes:
    d_cost: One-time engineering effort to build a deterministic check.
    n_runs: Expected future runs where the prose rule would be injected.
    c_cost: Per-run cognitive, token, or regression cost of prose guidance.
    projected_prose_cost: Computed product ``n_runs * c_cost``.
    should_automate: True strictly when ``d_cost < n_runs * c_cost``.
    formula: Canonical crossover formula string (``D < N * C``).
    recommendation: Concise Simple English action recommendation.
  """

  d_cost: float
  n_runs: float
  c_cost: float
  projected_prose_cost: float
  should_automate: bool
  formula: str = AUTOMATION_CROSSOVER_FORMULA
  recommendation: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this assessment into a JSON-ready dictionary.

    Returns:
      Dictionary containing numeric inputs, product, verdict, and guidance.
    """
    return {
        "formula": self.formula,
        "dCost": self.d_cost,
        "nRuns": self.n_runs,
        "cCost": self.c_cost,
        "projectedProseCost": self.projected_prose_cost,
        "shouldAutomate": self.should_automate,
        "recommendation": self.recommendation,
    }


def _validate_non_negative_number(value: Any, name: str) -> float:
  """Validate a finite non-negative numeric parameter while rejecting booleans."""
  if isinstance(value, bool) or not isinstance(value, (int, float)):
    raise ValueError(f"Parameter '{name}' must be a non-negative number.")
  num = float(value)
  if not math.isfinite(num) or num < 0.0:
    raise ValueError(f"Parameter '{name}' must be a finite number >= 0.")
  return num


def normalize_lifecycle(
    value: Any,
    *,
    default: str = LIFECYCLE_ACTIVE,
    allow_all: bool = False,
    allow_legacy: bool = True,
) -> str:
  """Normalize and validate a scar lifecycle token.

  Args:
    value: Raw lifecycle string or None.
    default: Default lifecycle when ``value`` is None or empty.
    allow_all: When True, also accept ``"all"`` for query filters.
    allow_legacy: When True (default), map legacy lifecycle alias
      ``"graduated"`` to ``"automated"``.

  Returns:
    Normalized lowercase canonical lifecycle string.

  Raises:
    ValueError: If ``value`` is not a recognized lifecycle token.
  """
  allowed = VALID_QUERY_LIFECYCLES if allow_all else VALID_SCAR_LIFECYCLES
  if value is None:
    cleaned = default
  elif isinstance(value, str):
    stripped = value.strip().lower()
    cleaned = stripped if stripped else default
  else:
    raise ValueError(
        f"Invalid lifecycle {value!r}. Expected one of: {', '.join(allowed)}."
    )
  if allow_legacy and cleaned in LEGACY_LIFECYCLE_ALIASES:
    cleaned = LEGACY_LIFECYCLE_ALIASES[cleaned]
  if cleaned not in allowed:
    raise ValueError(
        f"Invalid lifecycle '{value}'. Expected one of: {', '.join(allowed)}."
    )
  return cleaned


def normalize_enforced_by(value: Any) -> Optional[str]:
  """Normalize an optional ``enforced_by`` reference string.

  Args:
    value: Optional enforcement pointer (for example ``lib/guards/ast_scrub.py``).

  Returns:
    Stripped string when non-empty, or None when empty or absent.

  Raises:
    ValueError: If ``value`` is neither None nor a string.
  """
  if value is None:
    return None
  if not isinstance(value, str):
    raise ValueError(
        f"Field 'enforced_by' must be a string or null, got {type(value).__name__}."
    )
  stripped = value.strip()
  return stripped if stripped else None


def normalize_provenance_field(value: Any, field_name: str) -> Optional[str]:
  """Normalize an optional single-line provenance string field.

  Args:
    value: Candidate provenance field value (``license``, ``reference_source``,
      or ``reference_url``).
    field_name: Provenance column name used in error diagnostics.

  Returns:
    Stripped non-empty string, or None when ``value`` is None or whitespace.

  Raises:
    ValueError: If ``value`` is neither None nor a string.
  """
  if value is None:
    return None
  if not isinstance(value, str):
    raise ValueError(
        f"Field '{field_name}' must be a string or null, got {type(value).__name__}."
    )
  stripped = value.strip()
  return stripped if stripped else None


def validate_provenance_fields(
    license_value: Any,
    reference_source: Any,
    reference_url: Any,
    *,
    scar_id: Optional[str] = None,
    require_permissive_license: bool = False,
) -> List[str]:
  """Validate optional scar provenance and SPDX license attribution fields.

  Args:
    license_value: Candidate SPDX license string or None.
    reference_source: Candidate human-readable source attribution string or None.
    reference_url: Candidate canonical HTTP(S) reference URL string or None.
    scar_id: Optional scar ID used to prefix diagnostic messages.
    require_permissive_license: When True, require ``license_value`` to be a
      non-empty identifier in ``PERMISSIVE_SCAR_LICENSES``.

  Returns:
    List of diagnostic error strings (empty when valid).
  """
  prefix = f"Scar '{scar_id}' " if scar_id else ""
  errors: List[str] = []
  normalized: Dict[str, Optional[str]] = {}

  for field_name, raw_val in (
      ("license", license_value),
      ("reference_source", reference_source),
      ("reference_url", reference_url),
  ):
    if raw_val is not None and not isinstance(raw_val, str):
      errors.append(
          f"{prefix}field '{field_name}' must be a string or null, got {type(raw_val).__name__}."
      )
      normalized[field_name] = None
      continue
    raw_str = raw_val or ""
    if "\n" in raw_str or "\r" in raw_str or "\x00" in raw_str:
      errors.append(
          f"{prefix}field '{field_name}' must be a single line without control characters."
      )
      normalized[field_name] = None
      continue
    cleaned = raw_str.strip()
    normalized[field_name] = cleaned if cleaned else None

  norm_license = normalized["license"]
  if require_permissive_license:
    if not norm_license:
      errors.append(
          f"{prefix}field 'license' must be a non-empty permissive SPDX identifier."
      )
    elif norm_license not in _PERMISSIVE_SCAR_LICENSE_SET:
      allowed = ", ".join(PERMISSIVE_SCAR_LICENSES)
      errors.append(
          f"{prefix}field 'license' value '{norm_license}' is not in the bundled "
          f"permissive allowlist ({allowed})."
      )

  norm_url = normalized["reference_url"]
  if norm_url is not None:
    parsed = urllib.parse.urlparse(norm_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
      errors.append(
          f"{prefix}field 'reference_url' must be an http:// or https:// URL with a host, got '{norm_url}'."
      )

  return errors


def normalize_version_scope_field(value: Any, field_name: str) -> Optional[str]:
  """Normalize an optional single-line version scope field.

  Args:
    value: Candidate version scope value (``applies_versions`` or
      ``superseded_in``).
    field_name: Column name used in error diagnostics.

  Returns:
    Stripped non-empty string, or None when ``value`` is None or whitespace.

  Raises:
    ValueError: If ``value`` is neither None nor a string.
  """
  if value is None:
    return None
  if not isinstance(value, str):
    raise ValueError(
        f"Field '{field_name}' must be a string or null, got {type(value).__name__}."
    )
  stripped = value.strip()
  return stripped if stripped else None


def validate_version_scope_fields(
    applies_versions: Any,
    superseded_in: Any,
    *,
    scar_id: Optional[str] = None,
) -> List[str]:
  """Validate optional per-scar version scope fields.

  Accepts ``None``, empty/whitespace strings (normalized to ``None``), or
  single-line version expression strings without control characters.

  Args:
    applies_versions: Optional version range expression string or None.
    superseded_in: Optional superseding version string or None.
    scar_id: Optional scar ID used to prefix diagnostic messages.

  Returns:
    List of diagnostic error strings (empty when valid).
  """
  prefix = f"Scar '{scar_id}' " if scar_id else ""
  errors: List[str] = []
  for field_name, raw_val in (
      ("applies_versions", applies_versions),
      ("superseded_in", superseded_in),
  ):
    if raw_val is None:
      continue
    if not isinstance(raw_val, str):
      errors.append(
          f"{prefix}field '{field_name}' must be a string or null, got {type(raw_val).__name__}."
      )
      continue
    if "\n" in raw_val or "\r" in raw_val or "\x00" in raw_val:
      errors.append(
          f"{prefix}field '{field_name}' must be a single line without control characters."
      )
  return errors


_APPLICATION_SLUG_RE = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,63}\Z")


def normalize_applications_list(value: Any) -> List[str]:
  """Normalize an optional scar ``applications`` value into lowercase deduplicated slugs.

  Args:
    value: Optional list or tuple of application identifier strings, or None.

  Returns:
    Deduplicated list of normalized lowercase application slug strings.

  Raises:
    ValueError: If ``value`` is neither None nor a list/tuple of valid slugs.
  """
  if value is None:
    return []
  if not isinstance(value, (list, tuple)):
    raise ValueError(
        f"Field 'applications' must be a list of application slugs, got {type(value).__name__}."
    )
  normalized: List[str] = []
  seen: Set[str] = set()
  for idx, item in enumerate(value):
    if not isinstance(item, str):
      raise ValueError(
          f"Field 'applications[{idx}]' must be a string, got {type(item).__name__}."
      )
    if "\n" in item or "\r" in item or "\x00" in item:
      raise ValueError(
          f"Field 'applications[{idx}]' must not contain control characters."
      )
    slug = item.strip().lower()
    if not slug or not _APPLICATION_SLUG_RE.fullmatch(slug):
      raise ValueError(
          f"Field 'applications[{idx}]' has invalid application slug '{item.strip()}'. "
          "Expected lowercase pattern [a-z0-9][a-z0-9._-]*."
      )
    if slug not in seen:
      seen.add(slug)
      normalized.append(slug)
  return normalized


def validate_applications_field(
    applications: Any,
    *,
    scar_id: Optional[str] = None,
) -> List[str]:
  """Validate optional per-scar ``applications`` list of lowercase app slugs.

  Args:
    applications: Optional list of application slug strings or None.
    scar_id: Optional scar ID used to prefix diagnostic messages.

  Returns:
    List of diagnostic error strings (empty when valid).
  """
  if applications is None:
    return []
  prefix = f"Scar '{scar_id}' " if scar_id else ""
  if not isinstance(applications, (list, tuple)):
    return [
        f"{prefix}field 'applications' must be a list of application slugs, "
        f"got {type(applications).__name__}."
    ]
  errors: List[str] = []
  for idx, item in enumerate(applications):
    if not isinstance(item, str):
      errors.append(
          f"{prefix}field 'applications[{idx}]' must be a string, got {type(item).__name__}."
      )
      continue
    if "\n" in item or "\r" in item or "\x00" in item:
      errors.append(
          f"{prefix}field 'applications[{idx}]' must not contain control characters."
      )
      continue
    slug = item.strip().lower()
    if not slug or not _APPLICATION_SLUG_RE.fullmatch(slug):
      errors.append(
          f"{prefix}field 'applications[{idx}]' has invalid application slug '{item.strip()}'. "
          "Expected lowercase pattern [a-z0-9][a-z0-9._-]*."
      )
  return errors


def validate_lifecycle_enforcement(
    lifecycle: Any,
    enforced_by: Any,
    *,
    scar_id: Optional[str] = None,
) -> List[str]:
  """Validate invariants between ``lifecycle`` and ``enforced_by``.

  Args:
    lifecycle: Candidate lifecycle value.
    enforced_by: Candidate deterministic enforcement reference.
    scar_id: Optional scar ID used to prefix diagnostic messages.

  Returns:
    List of diagnostic error strings (empty when valid).
  """
  prefix = f"Scar '{scar_id}' " if scar_id else ""
  errors: List[str] = []
  try:
    norm_lifecycle = normalize_lifecycle(lifecycle)
  except ValueError as exc:
    return [f"{prefix}{exc}"]

  if enforced_by is not None and not isinstance(enforced_by, str):
    return [
        f"{prefix}field 'enforced_by' must be a string or null, got {type(enforced_by).__name__}."
    ]

  raw_enforced = enforced_by or ""
  if "\n" in raw_enforced or "\r" in raw_enforced or "\x00" in raw_enforced:
    errors.append(
        f"{prefix}field 'enforced_by' must be a single line without control characters."
    )
    return errors

  cleaned = raw_enforced.strip()
  if norm_lifecycle in ENFORCED_SCAR_LIFECYCLES and not cleaned:
    errors.append(
        f"{prefix}with lifecycle='{norm_lifecycle}' requires a non-empty 'enforced_by' reference."
    )
  elif norm_lifecycle not in ENFORCED_SCAR_LIFECYCLES and cleaned:
    errors.append(
        f"{prefix}with lifecycle='{norm_lifecycle}' must leave 'enforced_by' empty or null."
    )
  return errors


def classify_upstream_lifecycle(
    graduation_status: Any,
    *,
    lifecycle: Any = None,
    enforced_by: Any = None,
    source: str = "upstream",
) -> Tuple[str, Optional[str]]:
  """Derive canonical ``(lifecycle, enforced_by)`` from upstream or legacy metadata.

  Args:
    graduation_status: Raw ``graduation_status`` or upstream ``graduationStatus`` string.
    lifecycle: Optional explicit ``lifecycle`` value from upstream or caller.
    enforced_by: Optional deterministic enforcement reference string.
    source: Scar origin label (for example ``upstream``, ``makeflow``, ``local``).

  Returns:
    Tuple of ``(canonical_lifecycle, normalized_enforced_by)``.
  """
  clean_enforced = (
      enforced_by.strip()
      if isinstance(enforced_by, str) and enforced_by.strip()
      else None
  )

  raw_status = str(graduation_status or "").strip()
  fallback_enforced = f"upstream:{raw_status}" if raw_status else "upstream:automated"

  if isinstance(lifecycle, str) and lifecycle.strip():
    try:
      norm = normalize_lifecycle(lifecycle)
    except ValueError:
      norm = None
    if norm is not None:
      if norm in ENFORCED_SCAR_LIFECYCLES:
        return norm, (clean_enforced or fallback_enforced)
      return norm, None

  norm_source = str(source or "upstream").strip().lower()

  if norm_source == "upstream":
    if raw_status and _DORMANT_STATUS_RE.match(raw_status):
      return LIFECYCLE_DORMANT, None
    if clean_enforced is not None or (
        raw_status and _CODE_GRADUATED_STATUS_RE.match(raw_status)
    ):
      return LIFECYCLE_AUTOMATED, (clean_enforced or fallback_enforced)

  return LIFECYCLE_ACTIVE, None


def evaluate_automation_crossover(
    d_cost: float,
    n_runs: float,
    c_cost: float,
) -> AutomationAssessment:
  """Evaluate the D < N * C crossover law for automating a prose scar to code.

  Args:
    d_cost: One-time cost ``D`` to build a deterministic lint, test, gate, or hook.
    n_runs: Expected future sessions or runs ``N`` where the rule applies.
    c_cost: Per-run prompt/attention cost ``C`` of keeping the rule in prose.

  Returns:
    Frozen ``AutomationAssessment`` recording whether ``D < N * C`` holds.

  Raises:
    ValueError: If any numeric input is negative, non-finite, or boolean.
  """
  d_val = _validate_non_negative_number(d_cost, "d_cost")
  n_val = _validate_non_negative_number(n_runs, "n_runs")
  c_val = _validate_non_negative_number(c_cost, "c_cost")
  projected = n_val * c_val
  should_auto = d_val < projected
  if should_auto:
    recommendation = (
        "Transition this scar to deterministic code (lint, test, schema gate, or hook) "
        "and record enforced_by: use lifecycle 'automated' to exclude it from default "
        "prose queries, or 'hybrid' when prose guidance must stay visible."
    )
  else:
    recommendation = (
        "Keep this scar in active prose for now because deterministic enforcement "
        "cost D is not strictly below N * C."
    )
  return AutomationAssessment(
      d_cost=d_val,
      n_runs=n_val,
      c_cost=c_val,
      projected_prose_cost=projected,
      should_automate=should_auto,
      formula=AUTOMATION_CROSSOVER_FORMULA,
      recommendation=recommendation,
  )


def build_automation_prompt(scar_id: Optional[str] = None) -> Dict[str, Any]:
  """Build a structured D < N * C automation prompt payload for CLI outputs.

  Args:
    scar_id: Optional scar identifier being saved or reviewed.

  Returns:
    Dictionary containing ``formula``, ``question``, ``enforcementTypes``, and optional ``scarId``.
  """
  payload: Dict[str, Any] = {
      "formula": AUTOMATION_CROSSOVER_FORMULA,
      "question": AUTOMATION_CROSSOVER_QUESTION,
      "enforcementTypes": ["lint", "test", "schema_gate", "hook"],
  }
  if scar_id:
    payload["scarId"] = scar_id
  return payload

_CURATION_COLUMN_DEFS: Tuple[Tuple[str, str], ...] = (
    ("active", "INTEGER NOT NULL DEFAULT 1"),
    ("vetted", "INTEGER NOT NULL DEFAULT 0"),
    ("override", "INTEGER NOT NULL DEFAULT 0"),
    ("override_notes", "TEXT"),
    ("lifecycle", "TEXT NOT NULL DEFAULT 'active'"),
    ("enforced_by", "TEXT"),
)

_PROVENANCE_COLUMN_DEFS: Tuple[Tuple[str, str], ...] = (
    ("license", "TEXT"),
    ("reference_source", "TEXT"),
    ("reference_url", "TEXT"),
)

_VERSION_SCOPE_COLUMN_DEFS: Tuple[Tuple[str, str], ...] = (
    ("applies_versions", "TEXT"),
    ("superseded_in", "TEXT"),
)

_APPLICATION_SCOPE_COLUMN_DEFS: Tuple[Tuple[str, str], ...] = (
    ("applications", "TEXT"),
)

_SCARS_COLUMN_DEFS: Tuple[Tuple[str, str], ...] = (
    ("id", "TEXT NOT NULL PRIMARY KEY"),
    ("ss_id", "TEXT"),
    ("title", "TEXT"),
    ("category", "TEXT"),
    ("category_slug", "TEXT"),
    ("visibility", "TEXT"),
    ("workflow_phases", "TEXT"),
    ("ss_targets", "TEXT"),
    ("mf_targets", "TEXT"),
    ("applies_when", "TEXT"),
    ("graduation_status", "TEXT"),
    ("raw_wound", "TEXT"),
    ("raw_trap", "TEXT"),
    ("raw_circuit_breaker", "TEXT"),
    ("raw_reflex", "TEXT"),
    ("raw_hash", "TEXT"),
    ("wound", "TEXT"),
    ("trap", "TEXT"),
    ("circuit_breaker", "TEXT"),
    ("reflex", "TEXT"),
    ("socratic_probe", "TEXT"),
    ("source", "TEXT DEFAULT 'upstream'"),
    ("original_id", "TEXT"),
    ("keywords", "TEXT"),
    ("languages", "TEXT"),
    ("frameworks", "TEXT"),
    ("diagnostic_codes", "TEXT"),
    *_CURATION_COLUMN_DEFS,
    *_PROVENANCE_COLUMN_DEFS,
    *_VERSION_SCOPE_COLUMN_DEFS,
    *_APPLICATION_SCOPE_COLUMN_DEFS,
)

_SIMPLE_ENGLISH_COMPLETE_SQL = (
    "wound IS NOT NULL AND TRIM(wound) != '' "
    "AND trap IS NOT NULL AND TRIM(trap) != '' "
    "AND reflex IS NOT NULL AND TRIM(reflex) != '' "
    "AND (COALESCE(override, 0) = 1 "
    "OR raw_circuit_breaker IS NULL "
    "OR TRIM(raw_circuit_breaker) = '' "
    "OR (circuit_breaker IS NOT NULL AND TRIM(circuit_breaker) != ''))"
)

_NEEDS_IMPORTER_SQL = (
    "(wound IS NULL OR TRIM(wound) = '' "
    "OR trap IS NULL OR TRIM(trap) = '' "
    "OR reflex IS NULL OR TRIM(reflex) = '' "
    "OR (raw_circuit_breaker IS NOT NULL "
    "AND TRIM(raw_circuit_breaker) != '' "
    "AND (circuit_breaker IS NULL OR TRIM(circuit_breaker) = ''))) "
    "AND COALESCE(active, 1) = 1 AND COALESCE(override, 0) = 0"
)

_NEEDS_PROBE_WRITER_SQL = (
    f"({_SIMPLE_ENGLISH_COMPLETE_SQL}) "
    "AND (socratic_probe IS NULL OR TRIM(socratic_probe) = '') "
    "AND COALESCE(active, 1) = 1 AND COALESCE(override, 0) = 0"
)

_COMPLETE_SCAR_SQL = (
    f"({_SIMPLE_ENGLISH_COMPLETE_SQL}) "
    "AND socratic_probe IS NOT NULL AND TRIM(socratic_probe) != ''"
)

_NEEDS_PROCESSING_SQL = (
    f"(({_NEEDS_IMPORTER_SQL}) OR ({_NEEDS_PROBE_WRITER_SQL}))"
)

_NEEDS_RECONCILIATION_SQL = (
    "COALESCE(active, 1) = 1 "
    "AND COALESCE(override, 0) = 1 "
    "AND COALESCE(vetted, 0) = 0"
)

_UNVETTED_COMPLETE_SQL = (
    f"({_COMPLETE_SCAR_SQL}) "
    "AND COALESCE(active, 1) = 1 "
    "AND COALESCE(override, 0) = 0 "
    "AND COALESCE(vetted, 0) = 0"
)

_TIER_SCOPE_PREFIXES: Dict[str, str] = {
    "project": "LOCAL",
    "local": "LOCAL",
    "user": "USER",
    "custom": "CUSTOM",
}


def compute_raw_fields_hash(
    raw_wound: Any,
    raw_trap: Any,
    raw_circuit_breaker: Any,
    raw_reflex: Any,
) -> str:
  """Computes a deterministic SHA-256 digest over the four raw prose fields.

  Args:
    raw_wound: Raw upstream wound text.
    raw_trap: Raw upstream trap text.
    raw_circuit_breaker: Raw upstream circuit breaker text.
    raw_reflex: Raw upstream reflex text.

  Returns:
    Hex-encoded SHA-256 digest of the canonical 4-field JSON list.
  """
  canonical = json.dumps(
      [
          str(raw_wound or ""),
          str(raw_trap or ""),
          str(raw_circuit_breaker or ""),
          str(raw_reflex or ""),
      ],
      ensure_ascii=False,
      separators=(",", ":"),
  )
  return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def next_tier_scar_id(
    db_path: str,
    category: str,
    tier: str = "project",
) -> str:
  """Allocates the next unused tier-scoped 4-digit scar ID in ``db_path``.

  Reads existing ``scars.id`` values when ``db_path`` exists without creating
  an empty database file on disk.

  Args:
    db_path: Filesystem path to the target SQLite scars database.
    category: Canonical domain category code or prose alias.
    tier: Storage tier name (``project``, ``local``, ``user``, or ``custom``).

  Returns:
    Unique scar identifier such as ``SCAR-LOCAL-DATA-0001``.

  Raises:
    ValueError: If ``tier`` is unrecognized.
  """
  cleaned_tier = str(tier or "project").strip().lower()
  if cleaned_tier not in _TIER_SCOPE_PREFIXES:
    valid = ", ".join(sorted(_TIER_SCOPE_PREFIXES.keys()))
    raise ValueError(
        f"Unsupported scar tier '{tier}'. Expected one of: {valid}."
    )
  scope_prefix = _TIER_SCOPE_PREFIXES[cleaned_tier]
  domain = normalize_domain_category(category)
  prefix = f"SCAR-{scope_prefix}-{domain}"

  existing: Set[str] = set()
  norm_db_path = (
      os.path.abspath(expand_user_path(db_path))
      if db_path and db_path.strip()
      else ""
  )
  if norm_db_path and os.path.isfile(norm_db_path):
    conn = None
    try:
      conn = sqlite3.connect(norm_db_path)
      cur = conn.cursor()
      cur.execute(
          "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
      )
      if cur.fetchone():
        cur.execute("SELECT id FROM scars WHERE id IS NOT NULL")
        existing = {
            str(r[0]).strip().upper()
            for r in cur.fetchall()
            if r and str(r[0]).strip()
        }
    except sqlite3.Error:
      existing = set()
    finally:
      if conn:
        conn.close()

  seq = 1
  while True:
    candidate = f"{prefix}-{seq:04d}"
    if candidate.upper() not in existing:
      return candidate
    seq += 1


def _serialize_json_list_field(
    raw_value: Any, default_none: bool = False
) -> Optional[str]:
  """Serializes a list or JSON string field for SQLite storage."""
  if raw_value is None:
    return None if default_none else "[]"
  if isinstance(raw_value, str):
    stripped = raw_value.strip()
    if not stripped:
      return None if default_none else "[]"
    try:
      parsed = json.loads(stripped)
      if isinstance(parsed, list):
        return json.dumps(parsed)
    except (json.JSONDecodeError, ValueError, TypeError):
      pass
    return json.dumps([stripped])
  if isinstance(raw_value, (list, tuple)):
    return json.dumps(list(raw_value))
  return None if default_none else "[]"


def populate_scars_fts(cur: sqlite3.Cursor) -> None:
  """Rebuilds ``scars_fts`` from ``scars`` rows and optimizes the FTS5 index.

  Args:
    cur: Open SQLite cursor on a connection with an initialized ``scars_fts`` table.
  """
  cur.execute("DELETE FROM scars_fts")
  cur.execute(
      """
      INSERT INTO scars_fts (
          id, title, category, applies_when,
          wound, trap, reflex, socratic_probe,
          keywords, languages, frameworks, applications, diagnostic_codes, workflow_phases,
          source, original_id
      )
      SELECT
          id,
          title,
          category,
          applies_when,
          COALESCE(wound, raw_wound, ''),
          COALESCE(trap, raw_trap, ''),
          COALESCE(reflex, raw_reflex, ''),
          COALESCE(socratic_probe, ''),
          COALESCE(keywords, '[]'),
          COALESCE(languages, '[]'),
          COALESCE(frameworks, '[]'),
          COALESCE(applications, '[]'),
          COALESCE(diagnostic_codes, '[]'),
          COALESCE(workflow_phases, '[]'),
          source,
          COALESCE(original_id, '')
      FROM scars
      """
  )
  cur.execute("INSERT INTO scars_fts(scars_fts) VALUES('optimize')")


def _rebuild_scars_not_null_table(
    cur: sqlite3.Cursor, existing_cols: Set[str]
) -> None:
  """Atomically rebuilds legacy ``scars`` table so ``id`` enforces ``NOT NULL``."""
  col_defs_sql = ",\n            ".join(
      f"{col_name} {col_def}" for col_name, col_def in _SCARS_COLUMN_DEFS
  )
  cur.execute("DROP TABLE IF EXISTS scars__rebuild_tmp")
  cur.execute(
      f"CREATE TABLE scars__rebuild_tmp (\n            {col_defs_sql}\n        )"
  )
  copy_cols = [
      col_name
      for col_name, _ in _SCARS_COLUMN_DEFS
      if col_name in existing_cols
  ]
  copy_cols_sql = ", ".join(copy_cols)
  cur.execute(
      f"INSERT INTO scars__rebuild_tmp ({copy_cols_sql}) "
      f"SELECT {copy_cols_sql} FROM scars WHERE id IS NOT NULL AND TRIM(id) != ''"
  )
  cur.execute("DROP TABLE scars")
  cur.execute("ALTER TABLE scars__rebuild_tmp RENAME TO scars")


def _backfill_dormant_lifecycle(cur: sqlite3.Cursor) -> int:
  """Idempotently backfills ``lifecycle='dormant'`` for upstream ``Dormant*`` rows."""
  cur.execute(
      """
      UPDATE scars
      SET lifecycle = 'dormant'
      WHERE LOWER(COALESCE(source, 'upstream')) = 'upstream'
        AND LOWER(TRIM(COALESCE(graduation_status, ''))) LIKE 'dormant%'
        AND COALESCE(LOWER(NULLIF(TRIM(lifecycle), '')), 'active') = 'active'
      """
  )
  return int(cur.rowcount or 0)


def _migrate_legacy_graduated_lifecycle(cur: sqlite3.Cursor) -> int:
  """Idempotently migrates legacy ``lifecycle='graduated'`` rows to ``'automated'``."""
  cur.execute(
      """
      UPDATE scars
      SET lifecycle = 'automated'
      WHERE LOWER(TRIM(COALESCE(lifecycle, ''))) = 'graduated'
      """
  )
  return int(cur.rowcount or 0)


def _migrate_missing_curation_columns(conn: sqlite3.Connection) -> bool:
  """Adds missing curation and lifecycle columns and migrates legacy graduated rows in place."""
  try:
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(scars)")
    existing_cols = {r[1] for r in cur.fetchall()}
    added = False
    added_lifecycle = False
    for col_name, col_def in _CURATION_COLUMN_DEFS:
      if col_name not in existing_cols:
        cur.execute(f"ALTER TABLE scars ADD COLUMN {col_name} {col_def}")
        added = True
        if col_name == "lifecycle":
          added_lifecycle = True
    if added_lifecycle:
      _backfill_dormant_lifecycle(cur)
    migrated = 0
    if "lifecycle" in existing_cols or added_lifecycle:
      migrated = _migrate_legacy_graduated_lifecycle(cur)
    if added or migrated > 0:
      conn.commit()
    return added or migrated > 0
  except sqlite3.OperationalError:
    return False


def init_scars_db_schema(conn: sqlite3.Connection) -> bool:
  """Initializes ``meta``, ``scars``, indexes, and ``scars_fts`` virtual table.

  Args:
    conn: Open SQLite connection to initialize or migrate in place.

  Returns:
    True when FTS5 virtual table support is available and initialized.
  """
  cur = conn.cursor()
  cur.execute(
      """
      CREATE TABLE IF NOT EXISTS meta (
          key TEXT PRIMARY KEY,
          value TEXT
      )
      """
  )
  col_defs_sql = ",\n            ".join(
      f"{col_name} {col_def}" for col_name, col_def in _SCARS_COLUMN_DEFS
  )
  cur.execute(
      f"""
      CREATE TABLE IF NOT EXISTS scars (
          {col_defs_sql}
      )
      """
  )

  cur.execute("PRAGMA table_info(scars)")
  table_info = cur.fetchall()
  existing_cols = {r[1] for r in table_info}
  id_info = next((r for r in table_info if r[1] == "id"), None)
  if id_info is not None and int(id_info[3] or 0) == 0:
    _rebuild_scars_not_null_table(cur, existing_cols)
    cur.execute("PRAGMA table_info(scars)")
    existing_cols = {r[1] for r in cur.fetchall()}

  added_lifecycle = False
  for col_name, col_def in _SCARS_COLUMN_DEFS[1:]:
    if col_name not in existing_cols:
      cur.execute(f"ALTER TABLE scars ADD COLUMN {col_name} {col_def}")
      if col_name == "lifecycle":
        added_lifecycle = True

  if added_lifecycle:
    _backfill_dormant_lifecycle(cur)
  _migrate_legacy_graduated_lifecycle(cur)

  cur.execute(
      "CREATE UNIQUE INDEX IF NOT EXISTS idx_scars_ss_id "
      "ON scars(ss_id) WHERE ss_id IS NOT NULL"
  )

  cur.execute(
      """
      UPDATE scars
      SET raw_wound = COALESCE(raw_wound, wound),
          raw_trap = COALESCE(raw_trap, trap),
          raw_circuit_breaker = COALESCE(raw_circuit_breaker, circuit_breaker),
          raw_reflex = COALESCE(raw_reflex, reflex)
      WHERE raw_wound IS NULL
      """
  )

  has_fts5 = False
  try:
    cur.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='scars_fts'"
    )
    fts_row = cur.fetchone()
    if fts_row:
      fts_sql = str(fts_row[0] or "").lower()
      fts_sql_norm = re.sub(r"\s+", " ", fts_sql)
      cur.execute("PRAGMA table_info(scars_fts)")
      fts_cols = {r[1] for r in cur.fetchall()}
      required_fts_cols = {
          "id",
          "title",
          "category",
          "applies_when",
          "wound",
          "trap",
          "reflex",
          "socratic_probe",
          "keywords",
          "languages",
          "frameworks",
          "applications",
          "diagnostic_codes",
          "workflow_phases",
          "source",
          "original_id",
      }
      if (
          fts_cols != required_fts_cols
          or "id unindexed" in fts_sql_norm
          or "original_id unindexed" in fts_sql_norm
          or "porter unicode61" not in fts_sql_norm
      ):
        cur.execute("DROP TABLE scars_fts")

    cur.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS scars_fts USING fts5(
            id,
            title,
            category,
            applies_when,
            wound,
            trap,
            reflex,
            socratic_probe,
            keywords,
            languages,
            frameworks,
            applications,
            diagnostic_codes,
            workflow_phases,
            source UNINDEXED,
            original_id,
            tokenize='porter unicode61'
        )
        """
    )
    cur.execute("SELECT COUNT(*) FROM scars_fts")
    fts_count = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM scars")
    total_count = cur.fetchone()[0]
    if fts_count == 0 and total_count > 0:
      populate_scars_fts(cur)
    has_fts5 = True
  except sqlite3.OperationalError:
    has_fts5 = False

  conn.commit()
  return has_fts5


def update_db_size_meta(conn: sqlite3.Connection, db_path: str) -> int:
  """Records current SQLite database file byte size into ``meta.db_size_bytes``.

  Args:
    conn: Open SQLite connection.
    db_path: Filesystem path to the SQLite file.

  Returns:
    Measured file size in bytes (0 when file does not exist on disk).
  """
  file_size = os.path.getsize(db_path) if os.path.isfile(db_path) else 0
  cur = conn.cursor()
  cur.execute(
      "INSERT OR REPLACE INTO meta (key, value) VALUES ('db_size_bytes', ?)",
      (str(file_size),),
  )
  conn.commit()
  return file_size


def backfill_raw_hashes_if_needed(conn: sqlite3.Connection) -> int:
  """Performs lossless one-time 4-field ``raw_hash`` backfill tracked in ``meta``.

  Recomputes ``raw_hash`` over ``(raw_wound, raw_trap, raw_circuit_breaker,
  raw_reflex)`` for all existing rows when ``meta.raw_hash_version`` differs
  from ``RAW_HASH_VERSION``. Leaves all transformed prose columns untouched.

  Args:
    conn: Open SQLite connection with initialized schema.

  Returns:
    Number of rows whose ``raw_hash`` was backfilled (0 if already current).
  """
  cur = conn.cursor()
  cur.execute("SELECT value FROM meta WHERE key = 'raw_hash_version'")
  row = cur.fetchone()
  if row and row[0] == RAW_HASH_VERSION:
    return 0

  cur.execute(
      "SELECT id, raw_wound, raw_trap, raw_circuit_breaker, raw_reflex FROM scars"
  )
  rows = cur.fetchall()
  updates = [
      (compute_raw_fields_hash(r[1], r[2], r[3], r[4]), r[0]) for r in rows
  ]
  cur.executemany("UPDATE scars SET raw_hash = ? WHERE id = ?", updates)
  cur.execute(
      "INSERT OR REPLACE INTO meta (key, value) VALUES ('raw_hash_version', ?)",
      (RAW_HASH_VERSION,),
  )
  conn.commit()
  return len(updates)

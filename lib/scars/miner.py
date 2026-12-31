"""Target 90 Rapid-Regret Miner engine for ordered SQLite scar tiers and upstreaming (GH-117, GH-304).

Provides validated scar modeling, collision-free tier-scoped SQLite persistence
and explicit ``--id`` overrides composing directly with ``lib/scars/db.py``,
scoped JSON configuration updates (``scars.databases``), human-gated GitHub
issue upstreaming, and a BaseScript CLI controller with explicit subcommands
(SCAR-API-0001, SCAR-ARCH-0005).
"""

import argparse
from dataclasses import dataclass, replace
import json
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

from lib.config.agent_paths import AgentPathRegistry, PathContext, safe_abspath, safe_getcwd
from lib.base_script import BaseScript, ScriptArgumentParser
from lib.config import (
    DEFAULT_SCAR_DATABASES,
    expand_user_path,
    insert_scar_databases_before_bundled,
    resolve_workflow_config,
)
from lib.scars.candidate import ScarCandidateValidator, validate_socratic_probe
from lib.scars.closeout import (
    SCAR_MINING_RECEIPT_FILENAME,
    VALID_TRI_AXIS,
    CloseoutCoverageError,
    CloseoutValidationError,
    Target90CloseoutStore,
    _audit_target90_core,
    _extract_cited_scar_ids,
    audit_target90_state,
    build_compact_closeout_summary,
    evaluate_session_automation_candidates,
    load_candidate_triage_json,
    parse_candidate_disposition_spec,
    record_session_audit_in_history,
    seal_scar_mining_receipt,
)
from lib.scars.relevance import (
    RELEVANCE_TRACKING_ISSUE_TITLE,
    match_tracking_issue_number,
    sanitize_session_relevance_deltas,
)
from lib.scars.sanitizer import (
    PrivacySanitizer,
    RedactionFinding,
    build_sanitized_telemetry_export,
    collect_workspace_identifiers,
    is_bundled_export_scar_id,
)
from lib.scars.telemetry import (
    ScarTelemetryStore,
    compute_repo_fingerprint,
    read_makeflow_version,
    resolve_telemetry_db_path,
)
from lib.config.scar_locations import resolve_scar_locations
from lib.scars.ontology import normalize_domain_category
from lib.scars.db import (
    ENFORCED_SCAR_LIFECYCLES,
    LIFECYCLE_ACTIVE,
    LIFECYCLE_AUTOMATED,
    VALID_SCAR_LIFECYCLES,
    automate_scar_in_db,
    build_automation_prompt,
    evaluate_automation_crossover,
    next_tier_scar_id,
    normalize_enforced_by,
    normalize_lifecycle,
    set_scar_lifecycle_in_db,
    upsert_scar,
    validate_lifecycle_enforcement,
)
from lib.scars.rule_authoring import (
    VALID_RULE_STORAGE_TIERS,
    SemgrepRuleAuthor,
    SemgrepRuleAuthoringResult,
    SemgrepRuleContribution,
    SemgrepRuleTarget,
    build_automation_format_prompt,
    build_semgrep_storage_scope_prompt,
    normalize_rule_language,
    prepare_upstream_semgrep_rule,
)

UPSTREAM_REPO = "hedges333/makeflow-skill"

TIER_ID_PREFIXES: Dict[str, str] = {
    "project": "LOCAL",
    "local": "LOCAL",
    "user": "USER",
    "custom": "CUSTOM",
}

_TIER_SOURCE_LABELS: Dict[str, str] = {
    "project": "local",
    "local": "local",
    "user": "user",
    "custom": "custom",
}

_TRAVERSAL_RE = re.compile(r"[/\\]|\.\.|\x00")
_SCAR_ID_RE = re.compile(r"^SCAR-(?:[A-Z0-9]+-)+\d+$")
_LEADING_SCAR_ID_RE = re.compile(r"^\s*SCAR-(?:[A-Z0-9]+-)+\d+\s*[:\-–—]*\s*")
_TIER_SCOPED_SCAR_ID_RE = re.compile(
    r"\bSCAR-(?:LOCAL|USER|CUSTOM)-(?:[A-Z0-9]+-)*\d+\b:?\s*"
)
_PRIVATE_SCAR_TOKEN_RE = re.compile(
    r"\bSCAR-(?:LOCAL|USER|CUSTOM)-(?:[A-Z0-9]+-)*\d+\b",
    re.IGNORECASE,
)
_SQLITE_CANONICAL_SCAR_ID_RE = re.compile(
    r"\bSCAR-(?:LANG-[A-Z0-9]+-)?[A-Z0-9]+-\d{4,}\b:?\s*"
)
_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_GH_SUBPROCESS_TIMEOUT_SECONDS = 30


def _require_non_blank_optional_str(
    value: Optional[str], flag_name: str
) -> Optional[str]:
  """Rejects explicit empty, whitespace-only, or null-byte CLI flag values (SCAR-API-0011)."""
  if value is None:
    return None
  if not isinstance(value, str) or not value.strip() or "\x00" in value:
    raise ValueError(
        f"CLI option '{flag_name}' must not be blank when explicitly provided."
    )
  return value.strip()


def _validate_path_string(path: Any, label: str) -> str:
  """Validate that a filesystem path is a non-empty string without null bytes.

  Args:
    path: Candidate filesystem path value.
    label: Parameter label used in diagnostic error messages.

  Returns:
    Trimmed filesystem path string.

  Raises:
    ValueError: If ``path`` is not a non-empty string or contains null bytes.
  """
  if not isinstance(path, str) or not path.strip():
    raise ValueError(f"{label} must be a non-empty string path.")
  if "\x00" in path:
    raise ValueError(f"{label} must not contain embedded null bytes.")
  return path.strip()


def validate_scar_id(scar_id: Any) -> str:
  """Validate and normalize an explicit scar identifier for override/upsert.

  Accepts canonical patterns such as ``SCAR-ARCH-0001``,
  ``SCAR-LOCAL-DATA-0001``, ``SCAR-LANG-PYTHON-ARCH-0005``, and ``SCAR-TEST-0045``.

  Args:
    scar_id: Candidate scar identifier string.

  Returns:
    Normalized uppercase scar identifier string.

  Raises:
    ValueError: If ``scar_id`` is empty, multi-line, or malformed.
  """
  if not isinstance(scar_id, str) or not scar_id.strip():
    raise ValueError("Scar ID must be a non-empty string.")
  if "\n" in scar_id or "\r" in scar_id or "\x00" in scar_id:
    raise ValueError("Scar ID must be a single line without control characters.")
  normalized = scar_id.strip().upper()
  if not _SCAR_ID_RE.match(normalized):
    raise ValueError(
        f"Invalid scar ID '{scar_id}'. Expected format like 'SCAR-ARCH-0001' "
        "or 'SCAR-LOCAL-DATA-0001'."
    )
  return normalized


@dataclass(frozen=True)
class MinedScarRecord:
  """Immutable validated synthetic scar candidate captured at Target 90.

  Attributes:
    title: Short descriptive scar title.
    category: Canonical domain category code or prose alias.
    wound: Failure mode and observable operational impact.
    trap: False assumption or shortcut that caused the failure.
    reflex: Mandatory permanent engineering rule preventing recurrence.
    socratic_probe: One to three Simple English questions ending in ``?``.
    circuit_breaker: Optional explicit halt trigger before the permanent reflex.
    applies_when: Optional trigger scope summary.
    lifecycle: Operational lifecycle state (``active``, ``hybrid``,
      ``automated``, or ``dormant``).
    enforced_by: Optional deterministic enforcement pointer required when
      ``lifecycle`` is ``hybrid`` or ``automated``.
  """

  title: str
  category: str
  wound: str
  trap: str
  reflex: str
  socratic_probe: str
  circuit_breaker: str = ""
  applies_when: str = ""
  lifecycle: str = LIFECYCLE_ACTIVE
  enforced_by: str = ""


def validate_mined_scar(record: MinedScarRecord) -> List[str]:
  """Validate a MinedScarRecord against anatomy, ontology, and Simple English rules.

  Delegates prose and probe validation to ``ScarCandidateValidator`` and
  ``validate_socratic_probe()`` in ``lib/scars/candidate.py``.

  Args:
    record: Candidate scar record to validate.

  Returns:
    List of diagnostic error strings (empty when valid).
  """
  errors: List[str] = []
  if not isinstance(record.title, str) or not record.title.strip():
    errors.append("Scar field 'title' must be a non-empty string.")
  elif "\n" in record.title or "\r" in record.title:
    errors.append("Scar field 'title' must be a single line.")

  if record.applies_when:
    if not isinstance(record.applies_when, str):
      errors.append("Scar field 'applies_when' must be a string.")
    elif "\n" in record.applies_when or "\r" in record.applies_when:
      errors.append("Scar field 'applies_when' must be a single line.")

  if not isinstance(record.category, str) or not record.category.strip():
    errors.append("Category must be a non-empty string.")
  elif _TRAVERSAL_RE.search(record.category.strip()):
    errors.append(
        f"Category '{record.category}' contains forbidden path traversal characters."
    )
  else:
    normalize_domain_category(record.category.strip())

  candidate = {
      "id": "SCAR-DRAFT",
      "raw_wound": record.wound,
      "raw_trap": record.trap,
      "raw_circuit_breaker": record.circuit_breaker,
      "raw_reflex": record.reflex,
      "wound": record.wound,
      "trap": record.trap,
      "circuit_breaker": record.circuit_breaker,
      "reflex": record.reflex,
      "socratic_probe": record.socratic_probe,
  }
  validator = ScarCandidateValidator()
  for err in validator.validate(candidate):
    if err not in errors:
      errors.append(err)
  for err in validate_socratic_probe(record.socratic_probe, scar_id="SCAR-DRAFT"):
    if err not in errors:
      errors.append(err)
  for err in validate_lifecycle_enforcement(
      record.lifecycle, record.enforced_by, scar_id="SCAR-DRAFT"
  ):
    if err not in errors:
      errors.append(err)
  return errors


def _atomic_write_text(file_path: str, content: str) -> None:
  """Write UTF-8 text atomically within the destination file's parent directory."""
  parent_dir = os.path.dirname(os.path.abspath(file_path))
  os.makedirs(parent_dir, exist_ok=True)
  tmp_fd, tmp_path = tempfile.mkstemp(
      dir=parent_dir, prefix=".tmp_makeflow_", suffix=".tmp"
  )
  try:
    with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
      fh.write(content)
    os.replace(tmp_path, file_path)
  except Exception:
    if os.path.exists(tmp_path):
      try:
        os.unlink(tmp_path)
      except OSError:
        pass
    raise


class SqliteScarStore:
  """Persists and upserts validated mined scars into tiered SQLite registries."""

  def _normalize_tier(self, tier: str) -> Tuple[str, str]:
    """Normalize storage tier name to ``(canonical_tier, source_label)``."""
    cleaned = str(tier or "project").strip().lower()
    if cleaned not in TIER_ID_PREFIXES:
      valid = ", ".join(sorted(TIER_ID_PREFIXES.keys()))
      raise ValueError(
          f"Unsupported scar tier '{tier}'. Expected one of: {valid}."
      )
    canonical = "project" if cleaned == "local" else cleaned
    return canonical, _TIER_SOURCE_LABELS[cleaned]

  def save_scar(
      self,
      db_path: str,
      record: MinedScarRecord,
      tier: str = "project",
      scar_id: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Validate and upsert a mined scar into the target SQLite scars database.

    Args:
      db_path: Destination SQLite database file path.
      record: Candidate ``MinedScarRecord`` to validate and persist.
      tier: Storage tier (``project``, ``user``, or ``custom``).
      scar_id: Optional explicit scar ID for overriding/upserting an existing ID.

    Returns:
      Structured receipt with ``scarId``, ``category``, ``dbPath``, ``tier``,
      ``source``, and ``updated``.

    Raises:
      ValueError: If validation fails, ``scar_id`` is malformed, or ``db_path``
        is invalid or points to an existing directory.
    """
    clean_db_path = _validate_path_string(db_path, "db_path")
    abs_db_path = os.path.abspath(os.path.expanduser(clean_db_path))
    if os.path.isdir(abs_db_path):
      raise ValueError(
          f"Target scar database path '{abs_db_path}' exists and is a directory."
      )

    canonical_tier, source_label = self._normalize_tier(tier)
    validated_id = validate_scar_id(scar_id) if scar_id is not None else None

    errors = validate_mined_scar(record)
    if errors:
      raise ValueError("Invalid scar candidate: " + "; ".join(errors))

    domain = normalize_domain_category(record.category.strip())
    final_id = validated_id or next_tier_scar_id(
        abs_db_path, domain, tier=canonical_tier
    )
    norm_lifecycle = normalize_lifecycle(record.lifecycle)
    norm_enforced = normalize_enforced_by(record.enforced_by)
    upsert_receipt = upsert_scar(
        abs_db_path,
        {
            "id": final_id,
            "title": record.title.strip(),
            "category": domain,
            "category_slug": domain.lower(),
            "visibility": source_label,
            "applies_when": record.applies_when.strip(),
            "graduation_status": source_label,
            "wound": record.wound.strip(),
            "trap": record.trap.strip(),
            "circuit_breaker": record.circuit_breaker.strip(),
            "reflex": record.reflex.strip(),
            "socratic_probe": record.socratic_probe.strip(),
            "source": source_label,
            "lifecycle": norm_lifecycle,
            "enforced_by": norm_enforced,
        },
    )
    return {
        "scarId": final_id,
        "category": domain,
        "dbPath": upsert_receipt["db_path"],
        "tier": canonical_tier,
        "source": source_label,
        "lifecycle": norm_lifecycle,
        "enforcedBy": norm_enforced,
        "updated": bool(upsert_receipt["updated"]),
        "automationPrompt": build_automation_prompt(final_id),
    }

  def set_lifecycle(
      self,
      db_path: str,
      scar_id: str,
      lifecycle: str,
      enforced_by: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Update operational ``lifecycle`` and ``enforced_by`` for an existing scar.

    Delegates atomically to ``set_scar_lifecycle_in_db``, rebuilding
    ``scars_fts`` and refreshing ``meta.db_size_bytes``. Transitioning to
    ``lifecycle = 'hybrid'`` or ``lifecycle = 'automated'`` also sets
    ``vetted = 1``.

    Args:
      db_path: Target SQLite scars database file path.
      scar_id: Existing scar identifier to transition.
      lifecycle: Target lifecycle state (``active``, ``hybrid``,
        ``automated``, or ``dormant``).
      enforced_by: Deterministic enforcement pointer (required for ``hybrid``
        and ``automated``).

    Returns:
      Structured receipt with ``scarId``, ``dbPath``, ``lifecycle``, and ``enforcedBy``.

    Raises:
      ValueError: If path, scar ID, lifecycle invariants, or target row are invalid.
    """
    clean_db_path = _validate_path_string(db_path, "db_path")
    abs_db_path = os.path.abspath(os.path.expanduser(clean_db_path))
    validated_id = validate_scar_id(scar_id)
    result = set_scar_lifecycle_in_db(
        abs_db_path,
        validated_id,
        lifecycle,
        enforced_by=enforced_by,
    )
    return {
        "scarId": result["id"],
        "dbPath": result["db_path"],
        "lifecycle": result["lifecycle"],
        "enforcedBy": result["enforced_by"],
    }


class ScarConfigStore:
  """Persists SQLite scar database paths into ``scars.databases`` in JSON configs."""

  def __init__(self, registry: Optional[AgentPathRegistry] = None) -> None:
    """Initialize ScarConfigStore with an AgentPathRegistry collaborator.

    Args:
      registry: Optional ``AgentPathRegistry`` instance.
    """
    self.registry = registry or AgentPathRegistry()

  def _append_database_to_file(
      self,
      config_path: str,
      db_path: str,
      workspace_dir: Optional[str] = None,
      agent: Optional[str] = None,
  ) -> str:
    """Read, update ``scars.databases`` idempotently, and atomically write one JSON config."""
    abs_cfg = os.path.abspath(
        expand_user_path(config_path, home_dir=self.registry.home_dir)
    )
    data: Dict[str, Any] = {}
    if os.path.isfile(abs_cfg):
      with open(abs_cfg, "r", encoding="utf-8") as fh:
        raw_content = fh.read().strip()
      if raw_content:
        loaded = json.loads(raw_content)
        if not isinstance(loaded, dict):
          raise ValueError(
              f"Configuration file '{abs_cfg}' must contain a JSON object."
          )
        data = loaded

    scars_section = data.get("scars")
    if not isinstance(scars_section, dict):
      scars_section = {}
      data["scars"] = scars_section

    existing_dbs = scars_section.get("databases")
    if not isinstance(existing_dbs, list):
      existing_dbs = list(DEFAULT_SCAR_DATABASES)

    scars_section["databases"] = insert_scar_databases_before_bundled(
        existing_dbs,
        [db_path],
        context=PathContext(
            workspace_dir=workspace_dir,
            agent=agent,
            home_dir=self.registry.home_dir,
        ),
    )

    _atomic_write_text(abs_cfg, json.dumps(data, indent=2) + "\n")
    return abs_cfg

  def add_scar_database(
      self,
      db_path: str,
      scope: str,
      workspace_dir: Optional[str] = None,
      agent: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Persist a custom SQLite scar database into ``user-global``, ``project-local``, or ``both``.

    Inserts ``db_path`` into ``scars.databases`` immediately before the bundled
    registry entry (seeding defaults if ``scars.databases`` was absent) or
    appends it when the bundled entry was explicitly omitted.

    Args:
      db_path: Custom SQLite scar database path to persist.
      scope: Target scope (``user-global``, ``project-local``, or ``both``).
      workspace_dir: Project root path (required for ``project-local`` and ``both``).
      agent: Optional agent name override for user-global config path lookup.

    Returns:
      Dictionary with ``database``, ``scope``, and ``updatedFiles``.

    Raises:
      ValueError: If ``db_path``, ``scope``, or required ``workspace_dir`` is invalid.
    """
    clean_db = _validate_path_string(db_path, "db_path")
    clean_scope = str(scope or "").strip().lower()
    if clean_scope not in ("user-global", "project-local", "both"):
      raise ValueError(
          f"Invalid scope '{scope}'. Expected 'user-global', 'project-local', or 'both'."
      )

    targets: List[str] = []
    ws_abs: Optional[str] = None
    if clean_scope in ("user-global", "both"):
      profile = self.registry.get_profile(agent)
      targets.append(profile.global_config_path)
    if clean_scope in ("project-local", "both"):
      clean_ws = _validate_path_string(workspace_dir, "workspace_dir")
      ws_abs = os.path.abspath(
          expand_user_path(clean_ws, home_dir=self.registry.home_dir)
      )
      targets.append(os.path.join(ws_abs, ".workflow", "config.json"))

    updated = [
        self._append_database_to_file(
            cfg_path, clean_db, workspace_dir=ws_abs, agent=agent
        )
        for cfg_path in targets
    ]
    return {
        "database": clean_db,
        "scope": clean_scope,
        "updatedFiles": updated,
    }


class UpstreamIssuePublisher:
  """Verifies GitHub CLI access and submits human-approved community scar issues."""

  def __init__(self, repo: str = UPSTREAM_REPO) -> None:
    """Initialize UpstreamIssuePublisher targeting a GitHub repository.

    Args:
      repo: Target ``owner/repo`` slug (defaults to ``hedges333/makeflow-skill``).

    Raises:
      ValueError: If ``repo`` is not a valid ``owner/repo`` slug.
    """
    if not isinstance(repo, str) or not repo.strip():
      raise ValueError("Upstream repository must be a non-empty 'owner/repo' slug.")
    cleaned_repo = repo.strip()
    if cleaned_repo.startswith("-") or not _GITHUB_REPO_RE.match(cleaned_repo):
      raise ValueError(
          f"Invalid GitHub repository slug '{repo}'. Expected 'owner/repo'."
      )
    self.repo = cleaned_repo

  def _clean_title(self, title: str) -> str:
    """Strip any leading scar ID prefix, tier-scoped IDs, and canonical 4-digit IDs from a title.

    Args:
      title: Raw candidate scar title.

    Returns:
      Non-empty cleaned title text without assigned scar IDs.

    Raises:
      ValueError: If removing scar IDs leaves an empty title.
    """
    cleaned = title or ""
    while True:
      updated = _LEADING_SCAR_ID_RE.sub("", cleaned)
      if updated == cleaned:
        break
      cleaned = updated
    cleaned = _TIER_SCOPED_SCAR_ID_RE.sub("", cleaned)
    cleaned = _SQLITE_CANONICAL_SCAR_ID_RE.sub("", cleaned).strip()
    if not cleaned:
      raise ValueError(
          "Scar title must contain descriptive text beyond an assigned scar ID."
      )
    return cleaned

  def _strip_assigned_ids(self, text: str) -> str:
    """Strip tier-scoped and non-Tier-1a 4-digit SQLite scar IDs while keeping Tier 1a refs."""
    from lib.scars.spoke_parity import load_core_md_scar_ids

    core_md_ids = load_core_md_scar_ids()
    cleaned = _TIER_SCOPED_SCAR_ID_RE.sub("", text or "")

    def _keep_tier1a_or_strip(match: re.Match[str]) -> str:
      token = match.group(0).rstrip(": \t\r\n").upper()
      if token in core_md_ids:
        return match.group(0)
      return ""

    cleaned = _SQLITE_CANONICAL_SCAR_ID_RE.sub(_keep_tier1a_or_strip, cleaned)
    return cleaned.strip()

  def _format_code_fence(self, code: str, lang: str) -> List[str]:
    """Wraps a code snippet in a Markdown fence exceeding any embedded backtick run."""
    max_run = max((len(m.group(0)) for m in re.finditer(r"`+", code)), default=0)
    fence = "`" * max(3, max_run + 1)
    return [f"{fence}{lang}", code, fence]

  def format_issue_payload(
      self,
      record: MinedScarRecord,
      *,
      rule_contribution: Optional[SemgrepRuleContribution] = None,
  ) -> Dict[str, Any]:
    """Build an integer-ID-free GitHub issue title and Markdown body for a scar.

    Args:
      record: Validated ``MinedScarRecord`` instance.
      rule_contribution: Optional ``SemgrepRuleContribution`` containing an
        MIT-licensed Semgrep rule YAML and optional synthetic positive and
        negative code examples.

    Returns:
      Dictionary with ``repo``, ``title``, ``labels``, ``body``,
      ``hasSemgrepRule``, and ``ruleLicense``.

    Raises:
      ValueError: If the scar title has no descriptive text beyond a scar ID or
        an attached Semgrep rule fails MIT or schema validation.
    """
    domain = normalize_domain_category(record.category)
    clean_title = self._clean_title(record.title)
    title = f"[SCAR] [{domain}] {clean_title}"

    body_lines = [
        "## Proposed Synthetic Scar",
        "",
        f"- **Category**: `{domain}`",
        f"- **Title**: {clean_title}",
        "",
        f"- **Wound**: {self._strip_assigned_ids(record.wound)}",
        f"- **Trap**: {self._strip_assigned_ids(record.trap)}",
    ]
    if record.circuit_breaker and record.circuit_breaker.strip():
      body_lines.append(
          f"- **Circuit Breaker**: {self._strip_assigned_ids(record.circuit_breaker)}"
      )
    body_lines.append(
        f"- **Permanent Reflex**: {self._strip_assigned_ids(record.reflex)}"
    )
    body_lines.append(
        f"- **Socratic Probe**: {self._strip_assigned_ids(record.socratic_probe)}"
    )

    has_rule = False
    rule_license = ""
    if rule_contribution is not None:
      prepared = prepare_upstream_semgrep_rule(rule_contribution)
      has_rule = True
      rule_license = prepared["license"]
      body_lines.extend([
          "",
          "## Proposed MIT-Licensed Semgrep Rule",
          "",
          "- **Rule License**: MIT (original contribution)",
          "",
      ])
      body_lines.extend(self._format_code_fence(prepared["ruleYaml"], "yaml"))
      if prepared["positiveExample"]:
        body_lines.extend([
            "",
            "### Synthetic Positive Example (Should Match)",
            "",
        ])
        body_lines.extend(
            self._format_code_fence(
                prepared["positiveExample"], prepared["language"]
            )
        )
      if prepared["negativeExample"]:
        body_lines.extend([
            "",
            "### Synthetic Negative Example (Should Not Match)",
            "",
        ])
        body_lines.extend(
            self._format_code_fence(
                prepared["negativeExample"], prepared["language"]
            )
        )

    body_lines.extend(
        [
            "",
            "> Canonical scar ID assignment is deferred to maintainers on merge.",
        ]
    )
    return {
        "repo": self.repo,
        "title": title,
        "labels": ["enhancement"],
        "body": "\n".join(body_lines) + "\n",
        "hasSemgrepRule": has_rule,
        "ruleLicense": rule_license,
    }

  def check_access(self) -> Dict[str, Any]:
    """Verify that ``gh`` CLI is installed, authenticated, and can view the upstream repo.

    Returns:
      Status dictionary with ``ready``, ``ghInstalled``, ``authenticated``,
      ``repoAccessible``, ``repo``, and ``reason``.
    """
    if not shutil.which("gh"):
      return {
          "ready": False,
          "ghInstalled": False,
          "authenticated": False,
          "repoAccessible": False,
          "repo": self.repo,
          "reason": "GitHub CLI (gh) is not installed on PATH.",
      }

    try:
      auth_res = subprocess.run(
          ["gh", "auth", "status"],
          capture_output=True,
          text=True,
          check=False,
          timeout=_GH_SUBPROCESS_TIMEOUT_SECONDS,
      )
    except (subprocess.TimeoutExpired, OSError) as exc:
      return {
          "ready": False,
          "ghInstalled": True,
          "authenticated": False,
          "repoAccessible": False,
          "repo": self.repo,
          "reason": f"GitHub CLI auth check failed: {exc}",
      }
    if auth_res.returncode != 0:
      detail = (auth_res.stderr or auth_res.stdout or "not authenticated").strip()
      return {
          "ready": False,
          "ghInstalled": True,
          "authenticated": False,
          "repoAccessible": False,
          "repo": self.repo,
          "reason": f"GitHub CLI is not authenticated: {detail}",
      }

    try:
      repo_res = subprocess.run(
          ["gh", "repo", "view", self.repo, "--json", "nameWithOwner"],
          capture_output=True,
          text=True,
          check=False,
          timeout=_GH_SUBPROCESS_TIMEOUT_SECONDS,
      )
    except (subprocess.TimeoutExpired, OSError) as exc:
      return {
          "ready": False,
          "ghInstalled": True,
          "authenticated": True,
          "repoAccessible": False,
          "repo": self.repo,
          "reason": f"Cannot access upstream repository '{self.repo}': {exc}",
      }
    if repo_res.returncode != 0:
      detail = (repo_res.stderr or repo_res.stdout or "repo inaccessible").strip()
      return {
          "ready": False,
          "ghInstalled": True,
          "authenticated": True,
          "repoAccessible": False,
          "repo": self.repo,
          "reason": f"Cannot access upstream repository '{self.repo}': {detail}",
      }

    return {
        "ready": True,
        "ghInstalled": True,
        "authenticated": True,
        "repoAccessible": True,
        "repo": self.repo,
        "reason": "OK",
    }

  def _create_gh_issue(
      self,
      *,
      title: str,
      body: str,
      labels: List[str],
  ) -> str:
    """Invoke ``gh issue create --body-file`` using an ephemeral temporary directory."""
    access = self.check_access()
    if not access["ready"]:
      raise RuntimeError(access["reason"])

    with tempfile.TemporaryDirectory() as tmp_dir:
      body_path = os.path.join(tmp_dir, "issue_body.md")
      with open(body_path, "w", encoding="utf-8") as fh:
        fh.write(body)

      cmd = [
          "gh",
          "issue",
          "create",
          "--repo",
          self.repo,
          "--title",
          title,
          "--body-file",
          body_path,
      ]
      for label in labels:
        cmd.extend(["--label", label])

      try:
        create_res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=_GH_SUBPROCESS_TIMEOUT_SECONDS,
        )
      except (subprocess.TimeoutExpired, OSError) as exc:
        raise RuntimeError(f"gh issue create failed: {exc}") from exc
      if create_res.returncode != 0:
        detail = (create_res.stderr or create_res.stdout or "unknown error").strip()
        raise RuntimeError(f"gh issue create failed: {detail}")

    return (create_res.stdout or "").strip()

  def find_tracking_issue(self) -> Optional[int]:
    """Auto-discover the open keyword-relevance tracking issue on ``self.repo``.

    Returns:
      Positive integer issue number when found, or ``None``.

    Raises:
      RuntimeError: If ``gh`` preflight or ``gh issue list`` fails.
    """
    access = self.check_access()
    if not access["ready"]:
      raise RuntimeError(access["reason"])

    cmd = [
        "gh",
        "issue",
        "list",
        "--repo",
        self.repo,
        "--state",
        "open",
        "--search",
        RELEVANCE_TRACKING_ISSUE_TITLE,
        "--json",
        "number,title,labels",
    ]
    try:
      list_res = subprocess.run(
          cmd,
          capture_output=True,
          text=True,
          check=False,
          timeout=_GH_SUBPROCESS_TIMEOUT_SECONDS,
      )
    except (subprocess.TimeoutExpired, OSError) as exc:
      raise RuntimeError(f"gh issue list failed: {exc}") from exc
    if list_res.returncode != 0:
      detail = (list_res.stderr or list_res.stdout or "unknown error").strip()
      raise RuntimeError(f"gh issue list failed: {detail}")

    try:
      parsed = json.loads(list_res.stdout or "[]")
    except (ValueError, TypeError) as exc:
      raise RuntimeError(f"gh issue list returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, list):
      return None
    return match_tracking_issue_number(parsed)

  def post_issue_comment(self, issue_number: int, body: str) -> str:
    """Post a comment to ``issue_number`` on ``self.repo`` via ``gh issue comment --body-file``.

    Args:
      issue_number: Positive integer GitHub issue number.
      body: Markdown comment body to post.

    Returns:
      Trimmed stdout from ``gh issue comment`` (typically the comment URL).

    Raises:
      ValueError: If ``issue_number`` is not a positive integer.
      RuntimeError: If ``gh`` preflight or ``gh issue comment`` fails.
    """
    if isinstance(issue_number, bool) or not isinstance(issue_number, int) or issue_number < 1:
      raise ValueError("issue_number must be a positive integer >= 1.")
    access = self.check_access()
    if not access["ready"]:
      raise RuntimeError(access["reason"])

    with tempfile.TemporaryDirectory() as tmp_dir:
      body_path = os.path.join(tmp_dir, "comment_body.md")
      with open(body_path, "w", encoding="utf-8") as fh:
        fh.write(body)

      cmd = [
          "gh",
          "issue",
          "comment",
          str(issue_number),
          "--repo",
          self.repo,
          "--body-file",
          body_path,
      ]
      try:
        comment_res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=_GH_SUBPROCESS_TIMEOUT_SECONDS,
        )
      except (subprocess.TimeoutExpired, OSError) as exc:
        raise RuntimeError(f"gh issue comment failed: {exc}") from exc
      if comment_res.returncode != 0:
        detail = (comment_res.stderr or comment_res.stdout or "unknown error").strip()
        raise RuntimeError(f"gh issue comment failed: {detail}")

    return (comment_res.stdout or "").strip()

  def preview_issue(
      self,
      record: MinedScarRecord,
      *,
      workspace_dir: Optional[str] = None,
      env: Optional[Dict[str, str]] = None,
      rule_contribution: Optional[SemgrepRuleContribution] = None,
  ) -> Dict[str, Any]:
    """Validate, privacy-scrub, and render a mandatory human preview without calling ``gh``.

    Args:
      record: Candidate ``MinedScarRecord`` instance.
      workspace_dir: Optional active repository root used to detect workspace
        and git-remote identifiers for redaction.
      env: Optional environment mapping override for ``$USER`` redaction.
      rule_contribution: Optional ``SemgrepRuleContribution`` attaching an
        MIT-licensed Semgrep rule YAML and synthetic code examples.

    Returns:
      Dictionary containing ``previewOnly``, ``submitted``, ``requiresApproval``,
      ``repo``, ``title``, ``labels``, ``body``, ``hasSemgrepRule``,
      ``ruleLicense``, ``redactions``, ``redactionCount``, and ``previewText``.

    Raises:
      ValueError: If ``record`` fails scar validation or ``rule_contribution``
        fails MIT or Semgrep rule validation.
    """
    errors = validate_mined_scar(record)
    if errors:
      raise ValueError("Invalid scar candidate: " + "; ".join(errors))

    payload = self.format_issue_payload(
        record, rule_contribution=rule_contribution
    )
    ws_ctx = collect_workspace_identifiers(workspace_dir=workspace_dir, env=env)
    sanitizer = PrivacySanitizer(workspace_context=ws_ctx)
    clean_title, clean_body, findings = sanitizer.scrub_issue_fields(
        title=payload["title"],
        body=payload["body"],
    )
    preview_text = sanitizer.format_human_preview(
        title=clean_title,
        body=clean_body,
        findings=findings,
        repo=self.repo,
        labels=payload["labels"],
        payload_kind="upstream-submit",
    )
    return {
        "previewOnly": True,
        "submitted": False,
        "requiresApproval": True,
        "repo": self.repo,
        "title": clean_title,
        "labels": list(payload["labels"]),
        "body": clean_body,
        "hasSemgrepRule": bool(payload.get("hasSemgrepRule")),
        "ruleLicense": str(payload.get("ruleLicense") or ""),
        "redactions": [f.to_dict() for f in findings],
        "redactionCount": sum(f.count for f in findings),
        "previewText": preview_text,
    }

  def submit_issue(
      self,
      record: MinedScarRecord,
      approved: bool = False,
      *,
      workspace_dir: Optional[str] = None,
      env: Optional[Dict[str, str]] = None,
      rule_contribution: Optional[SemgrepRuleContribution] = None,
  ) -> Dict[str, Any]:
    """Submit a privacy-scrubbed, human-approved synthetic scar proposal via ``gh issue create``.

    Args:
      record: Validated ``MinedScarRecord`` instance.
      approved: Explicit human approval flag (required by SCAR-PROC-0108).
      workspace_dir: Optional repository root for dynamic workspace redaction.
      env: Optional environment mapping override for ``$USER`` redaction.
      rule_contribution: Optional ``SemgrepRuleContribution`` attaching an
        MIT-licensed Semgrep rule YAML and synthetic code examples.

    Returns:
      Submission receipt containing ``submitted``, ``repo``, ``issueUrl``,
      ``title``, ``body``, ``hasSemgrepRule``, ``ruleLicense``, ``redactions``,
      and ``redactionCount``.

    Raises:
      PermissionError: If ``approved`` is False.
      ValueError: If ``record`` fails scar validation or ``rule_contribution``
        fails MIT or Semgrep rule validation.
      RuntimeError: If ``gh`` preflight or ``gh issue create`` fails.
    """
    if not approved:
      raise PermissionError(
          "Explicit human approval (--approved) is required before submitting "
          "an upstream GitHub issue (SCAR-PROC-0108). Run with --preview first."
      )

    preview = self.preview_issue(
        record,
        workspace_dir=workspace_dir,
        env=env,
        rule_contribution=rule_contribution,
    )
    issue_url = self._create_gh_issue(
        title=preview["title"],
        body=preview["body"],
        labels=preview["labels"],
    )
    return {
        "submitted": True,
        "repo": self.repo,
        "issueUrl": issue_url,
        "title": preview["title"],
        "body": preview["body"],
        "hasSemgrepRule": preview["hasSemgrepRule"],
        "ruleLicense": preview["ruleLicense"],
        "redactions": preview["redactions"],
        "redactionCount": preview["redactionCount"],
    }


class UpstreamFeedbackPublisher:
  """Opt-in publisher for privacy-scrubbed bundled scar stats and Axis 1 or Axis 3b reports (GH-394)."""

  def __init__(self, repo: str = UPSTREAM_REPO) -> None:
    """Initialize UpstreamFeedbackPublisher targeting ``repo``.

    Args:
      repo: Target GitHub ``owner/repo`` slug (defaults to ``hedges333/makeflow-skill``).
    """
    self.publisher = UpstreamIssuePublisher(repo=repo)

  def publish_stats_feedback(
      self,
      telemetry_db_path: str,
      *,
      makeflow_version: Optional[str] = None,
      approved: bool = False,
  ) -> Dict[str, Any]:
    """Preview or submit an allowlist-only bundled scar aggregate statistics report.

    Args:
      telemetry_db_path: Path to user-local ``scar_telemetry.db``.
      makeflow_version: Optional Makeflow version override.
      approved: When True, submits via ``gh issue create``; when False, returns
        a local preview with zero network calls.

    Returns:
      Preview or submission receipt containing ``export``, ``title``, ``body``,
      ``previewText``, and ``submitted``.
    """
    version = makeflow_version or read_makeflow_version()
    export = build_sanitized_telemetry_export(
        ScarTelemetryStore(telemetry_db_path),
        makeflow_version=version,
    )
    title = f"[TELEMETRY] Bundled Scar Aggregate Feedback (Makeflow {export['makeflow_version']})"
    lines = [
        "## Opt-In Bundled Scar Telemetry Report",
        "",
        f"- **Makeflow Version**: `{export['makeflow_version']}`",
        f"- **Bundled Scars Reported**: `{len(export['scars'])}`",
        "",
        "| Scar ID | Tier | N_exposed | Axis 1 Regressions | Axis 3b Harness | Soak Healthy | Soak Hotfix | Soak Rollback |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in export["scars"]:
      lines.append(
          f"| `{row['scar_id']}` | `{row['source_tier']}` | {row['n_exposed']} | "
          f"{row['axis1_regressions']} | {row['axis3b_harness']} | "
          f"{row['soak_healthy']} | {row['soak_hotfix']} | {row['soak_rollback']} |"
      )
    if not export["scars"]:
      lines.append("| (none) | - | 0 | 0 | 0 | 0 | 0 | 0 |")
    lines.extend(
        [
            "",
            "### Allowlist-Sanitized JSON Payload",
            "",
            "```json",
            json.dumps(export, indent=2),
            "```",
        ]
    )
    body = "\n".join(lines) + "\n"
    labels = ["enhancement"]
    sanitizer = PrivacySanitizer()
    preview_text = sanitizer.format_human_preview(
        title=title,
        body=body,
        findings=(),
        repo=self.publisher.repo,
        labels=labels,
        payload_kind="upstream-feedback:stats",
    )
    if not approved:
      return {
          "previewOnly": True,
          "submitted": False,
          "requiresApproval": True,
          "mode": "stats",
          "repo": self.publisher.repo,
          "title": title,
          "labels": labels,
          "body": body,
          "export": export,
          "redactions": [],
          "redactionCount": 0,
          "previewText": preview_text,
      }

    issue_url = self.publisher._create_gh_issue(
        title=title,
        body=body,
        labels=labels,
    )
    return {
        "previewOnly": False,
        "submitted": True,
        "mode": "stats",
        "repo": self.publisher.repo,
        "issueUrl": issue_url,
        "title": title,
        "labels": labels,
        "body": body,
        "export": export,
        "redactions": [],
        "redactionCount": 0,
    }

  def publish_issue_feedback(
      self,
      *,
      axis: str,
      summary: str,
      scar_id: Optional[str] = None,
      details: str = "",
      workspace_dir: Optional[str] = None,
      env: Optional[Dict[str, str]] = None,
      makeflow_version: Optional[str] = None,
      approved: bool = False,
  ) -> Dict[str, Any]:
    """Preview or submit a privacy-scrubbed Axis 1 bundled-scar or Axis 3b harness issue.

    Args:
      axis: Either ``axis1`` (bundled scar failed despite exposure) or
        ``axis3b`` (Makeflow harness, hook, or gate bug).
      summary: Concise description of the observed failure.
      scar_id: Required Tier 1a/1b/2 bundled scar ID when ``axis == "axis1"``,
        optional when ``axis == "axis3b"``.
      details: Optional additional context (scrubbed through ``PrivacySanitizer``).
      workspace_dir: Optional repository root for dynamic workspace redaction.
      env: Optional environment mapping override for ``$USER`` redaction.
      makeflow_version: Optional Makeflow version string override.
      approved: When True, submits via ``gh issue create``; when False, returns
        a local preview with zero network calls.

    Returns:
      Preview or submission receipt dictionary.

    Raises:
      ValueError: If ``axis``, ``summary``, or ``scar_id`` violates allowlist rules.
    """
    clean_axis = str(axis or "").strip().lower()
    if clean_axis not in ("axis1", "axis3b"):
      raise ValueError(
          f"Unsupported upstream-feedback axis '{axis}'. Expected 'axis1' or 'axis3b'."
      )
    clean_summary = str(summary or "").strip()
    if not clean_summary:
      raise ValueError("--summary is required for upstream-feedback --mode issue.")

    norm_scar_id: Optional[str] = None
    if scar_id is not None and str(scar_id).strip():
      cand = str(scar_id).strip().upper()
      if not is_bundled_export_scar_id(cand):
        raise ValueError(
            f"Scar ID '{scar_id}' is not an allowlisted Tier 1a/1b/2 bundled scar ID. "
            "Private SCAR-LOCAL-*, SCAR-USER-*, and SCAR-CUSTOM-* IDs cannot be reported upstream."
        )
      norm_scar_id = cand
    elif clean_axis == "axis1":
      raise ValueError(
          "--scar-id referencing a bundled Tier 1a/1b/2 scar is required for --axis axis1."
      )

    version = makeflow_version or read_makeflow_version()
    if clean_axis == "axis1":
      raw_title = f"[FEEDBACK] [Axis 1] Bundled scar {norm_scar_id} failed despite exposure"
      labels = ["bug"]
    else:
      suffix = f" ({norm_scar_id})" if norm_scar_id else ""
      raw_title = f"[BUG] [Axis 3b] Makeflow harness issue{suffix}"
      labels = ["bug"]

    body_lines = [
        "## Opt-In Makeflow Feedback Report",
        "",
        f"- **Classification**: `{clean_axis}`",
        f"- **Makeflow Version**: `{version}`",
    ]
    if norm_scar_id:
      body_lines.append(f"- **Bundled Scar ID**: `{norm_scar_id}`")
    body_lines.extend(["", "### Summary", "", clean_summary])
    if details and details.strip():
      body_lines.extend(["", "### Additional Context", "", details.strip()])
    raw_body = "\n".join(body_lines) + "\n"

    ws_ctx = collect_workspace_identifiers(workspace_dir=workspace_dir, env=env)
    sanitizer = PrivacySanitizer(workspace_context=ws_ctx)
    clean_title, clean_body, base_findings = sanitizer.scrub_issue_fields(
        title=raw_title,
        body=raw_body,
    )
    findings_list = list(base_findings)
    clean_title, n_title_priv = _PRIVATE_SCAR_TOKEN_RE.subn(
        "[REDACTED_PRIVATE_SCAR]", clean_title
    )
    clean_title = clean_title.strip()
    if n_title_priv > 0:
      findings_list.append(
          RedactionFinding(
              category="private_scar_id",
              replacement="[REDACTED_PRIVATE_SCAR]",
              field="title",
              count=n_title_priv,
          )
      )
    clean_body, n_body_priv = _PRIVATE_SCAR_TOKEN_RE.subn(
        "[REDACTED_PRIVATE_SCAR]", clean_body
    )
    if n_body_priv > 0:
      findings_list.append(
          RedactionFinding(
              category="private_scar_id",
              replacement="[REDACTED_PRIVATE_SCAR]",
              field="body",
              count=n_body_priv,
          )
      )
    findings = tuple(findings_list)
    preview_text = sanitizer.format_human_preview(
        title=clean_title,
        body=clean_body,
        findings=findings,
        repo=self.publisher.repo,
        labels=labels,
        payload_kind=f"upstream-feedback:{clean_axis}",
    )
    redactions = [f.to_dict() for f in findings]
    redaction_count = sum(f.count for f in findings)

    if not approved:
      return {
          "previewOnly": True,
          "submitted": False,
          "requiresApproval": True,
          "mode": "issue",
          "axis": clean_axis,
          "scarId": norm_scar_id,
          "repo": self.publisher.repo,
          "title": clean_title,
          "labels": labels,
          "body": clean_body,
          "redactions": redactions,
          "redactionCount": redaction_count,
          "previewText": preview_text,
      }

    issue_url = self.publisher._create_gh_issue(
        title=clean_title,
        body=clean_body,
        labels=labels,
    )
    return {
        "previewOnly": False,
        "submitted": True,
        "mode": "issue",
        "axis": clean_axis,
        "scarId": norm_scar_id,
        "repo": self.publisher.repo,
        "issueUrl": issue_url,
        "title": clean_title,
        "labels": labels,
        "body": clean_body,
        "redactions": redactions,
        "redactionCount": redaction_count,
    }

  def publish_relevance_feedback(
      self,
      *,
      state_dir: Optional[str] = None,
      telemetry_db_path: Optional[str] = None,
      from_db: bool = False,
      workspace_dir: Optional[str] = None,
      env: Optional[Dict[str, str]] = None,
      drop_terms: Sequence[str] = (),
      issue_number: Optional[int] = None,
      makeflow_version: Optional[str] = None,
      approved: bool = False,
  ) -> Dict[str, Any]:
    """Preview or post sanitized per-query scar relevance deltas to the tracking issue.

    Args:
      state_dir: Path to ``.workflow/state`` containing ``90_scar_mining_receipt.json``
        or active stage reports.
      telemetry_db_path: Optional path to ``scar_telemetry.db`` used when
        ``from_db=True``.
      from_db: When True, export cumulative counters from ``scar_telemetry.db``
        instead of the active session receipt.
      workspace_dir: Optional repository root for dynamic workspace redaction.
      env: Optional environment mapping override for ``$USER`` redaction.
      drop_terms: Optional sequence of operator-excluded query terms.
      issue_number: Optional explicit tracking issue number overriding
        auto-discovery.
      makeflow_version: Optional Makeflow version override.
      approved: When True, posts comment via ``gh issue comment --body-file``;
        when False, returns local preview with zero network calls.

    Returns:
      Structured preview or submission receipt dictionary.

    Raises:
      RuntimeError: If ``approved=True`` and no tracking issue is found or no
        sanitized deltas remain to post.
    """
    raw_deltas: Sequence[Any] = ()
    if from_db and telemetry_db_path:
      raw_deltas = ScarTelemetryStore(telemetry_db_path).get_query_relevance_stats(
          min_irrelevant=0
      )
    elif state_dir and os.path.isdir(state_dir):
      receipt = Target90CloseoutStore(state_dir).load()
      if receipt is not None and receipt.query_relevance_deltas:
        raw_deltas = receipt.query_relevance_deltas
      else:
        live = _audit_target90_core(state_dir)
        raw_deltas = live.query_relevance_deltas

    version = makeflow_version or read_makeflow_version()
    preview = sanitize_session_relevance_deltas(
        raw_deltas,
        workspace_dir=workspace_dir,
        env=env,
        drop_terms=drop_terms,
        makeflow_version=version,
        repo=self.publisher.repo,
        issue_number=issue_number,
    )
    serialized_deltas = [d.to_dict() for d in preview.deltas]

    if not approved:
      return {
          "previewOnly": True,
          "submitted": False,
          "requiresApproval": True,
          "mode": "relevance",
          "repo": self.publisher.repo,
          "issueNumber": issue_number,
          "deltas": serialized_deltas,
          "redactedTerms": list(preview.redacted_terms),
          "droppedTerms": list(preview.dropped_terms),
          "commentBody": preview.comment_markdown,
          "previewText": preview.preview_text,
      }

    if not preview.deltas:
      raise RuntimeError(
          "No sanitized scar relevance deltas remain to post after redaction and --drop-term filtering."
      )

    resolved_issue = issue_number
    if resolved_issue is None:
      resolved_issue = self.publisher.find_tracking_issue()
      if resolved_issue is None:
        raise RuntimeError(
            f"No open tracking issue matching '{RELEVANCE_TRACKING_ISSUE_TITLE}' was found on "
            f"'{self.publisher.repo}'. Pass --issue <number> to specify the tracking issue explicitly."
        )

    comment_url = self.publisher.post_issue_comment(
        resolved_issue, preview.comment_markdown
    )
    return {
        "previewOnly": False,
        "submitted": True,
        "mode": "relevance",
        "repo": self.publisher.repo,
        "issueNumber": resolved_issue,
        "commentUrl": comment_url,
        "deltas": serialized_deltas,
        "redactedTerms": list(preview.redacted_terms),
        "droppedTerms": list(preview.dropped_terms),
        "commentBody": preview.comment_markdown,
    }


_CLOSEOUT_TRIAGE_JSON_EPILOG = """\
--triage-json schema:
  Accepted containers:
    - Top-level JSON array of candidate objects: [ { ... }, ... ]
    - JSON object with "candidates" or "axisTriage" array and optional "reason" string.

  Per-entry fields (1-to-1 covering candidateIndex 1..N):
    - candidateIndex (int, required): 1-based item index from audit output.
    - disposition (str, required): saved, hybrid, automated, dismissed, or already_handled.
    - axis (str): axis1, axis2, axis3a, or axis3b. Required for dismissed or already_handled. Defaults to axis1 for saved, hybrid, or automated.
    - scarId (str): Required for saved, hybrid, or automated. Forbidden for dismissed or already_handled.
    - reference (str): Required for already_handled (PR/test path or open issue ID).
    - summary (str): Required for already_handled (plain-English summary).
    - reason (str): Required for dismissed unless top-level reason or --reason is set. Optional otherwise.

Example (--triage-json payload):
{
  "reason": "Triaged all retrospective items.",
  "candidates": [
    {
      "candidateIndex": 1,
      "disposition": "already_handled",
      "axis": "axis2",
      "summary": "Fixed and covered by unit tests.",
      "reference": "PR #123"
    },
    {
      "candidateIndex": 2,
      "disposition": "saved",
      "axis": "axis1",
      "scarId": "SCAR-LOCAL-PROC-0001",
      "reason": "Saved reusable lesson."
    }
  ]
}
"""


def _parse_positive_int_arg(raw: str) -> int:
  """Parse a strictly positive ASCII integer CLI flag value (>= 1)."""
  cleaned = str(raw or "").strip()
  if not cleaned.isascii() or not cleaned.isdigit() or int(cleaned) < 1:
    raise argparse.ArgumentTypeError(
        f"Invalid threshold '{raw}'. Expected a positive integer >= 1."
    )
  return int(cleaned)


def _parse_lifecycle_arg(raw: str) -> str:
  """Normalize CLI ``--lifecycle`` values, mapping legacy ``graduated`` to ``automated``."""
  try:
    return normalize_lifecycle(raw)
  except ValueError as exc:
    raise argparse.ArgumentTypeError(str(exc)) from exc


def _parse_enforced_lifecycle_arg(raw: str) -> str:
  """Normalize CLI ``automate --lifecycle`` values to ``automated`` or ``hybrid``."""
  try:
    normalized = normalize_lifecycle(raw)
  except ValueError as exc:
    raise argparse.ArgumentTypeError(str(exc)) from exc
  if normalized not in ENFORCED_SCAR_LIFECYCLES:
    valid = ", ".join(ENFORCED_SCAR_LIFECYCLES)
    raise argparse.ArgumentTypeError(
        f"Invalid automate lifecycle '{raw}'. Expected one of: {valid}."
    )
  return normalized


def _add_scar_record_args(parser: ScriptArgumentParser) -> None:
  """Register shared scar field CLI flags on save and upstream-submit subparsers."""
  parser.add_argument(
      "--json-file",
      default=None,
      help="Optional path to a JSON file containing scar fields.",
  )
  parser.add_argument("--title", default="", help="Short descriptive scar title.")
  parser.add_argument("--category", default="", help="Domain category code or alias.")
  parser.add_argument("--wound", default="", help="Failure wound description.")
  parser.add_argument("--trap", default="", help="Root-cause false assumption.")
  parser.add_argument(
      "--circuit-breaker",
      default="",
      help="Optional explicit halt trigger before the permanent reflex.",
  )
  parser.add_argument("--reflex", default="", help="Permanent prevention reflex.")
  parser.add_argument(
      "--socratic-probe",
      default="",
      help="One to three Simple English Socratic probe questions.",
  )
  parser.add_argument(
      "--applies-when",
      default="",
      help="Optional trigger scope summary.",
  )
  parser.add_argument(
      "--lifecycle",
      type=_parse_lifecycle_arg,
      choices=VALID_SCAR_LIFECYCLES,
      default=None,
      help="Operational lifecycle state (defaults to JSON payload or active).",
  )
  parser.add_argument(
      "--enforced-by",
      default="",
      help="Deterministic enforcement pointer required when lifecycle is hybrid or automated.",
  )


class ScarMinerScript(BaseScript):
  """BaseScript CLI entrypoint for Target 90 Rapid-Regret Miner workflows."""

  def __init__(self) -> None:
    """Initialize ScarMinerScript with empty parsed argument namespace."""
    super().__init__()
    self.parsed_args: Any = None

  def _build_parser(self) -> ScriptArgumentParser:
    """Construct the subcommand CLI parser without boolean mode flags (SCAR-API-0001)."""
    parser = ScriptArgumentParser(
        prog="scar_miner.py",
        description="Target 90 Rapid-Regret Miner CLI for tiered SQLite scars and upstreaming.",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    paths_p = subparsers.add_parser(
        "paths",
        help="Resolve project, user-wide agent, bundled, and configured SQLite scar DB paths.",
    )
    paths_p.add_argument("--workspace", default=None, help="Project root directory.")
    paths_p.add_argument("--agent", default=None, help="Agent name override.")
    paths_p.add_argument("--home", default=None, help="Home directory override.")
    paths_p.add_argument(
        "--plugin-root",
        default=None,
        help="Optional Makeflow plugin root override.",
    )

    save_p = subparsers.add_parser(
        "save",
        help="Validate and upsert a scar into a tiered SQLite scars database.",
    )
    save_p.add_argument(
        "--tier",
        required=True,
        choices=("project", "user", "custom"),
        help="Target storage tier.",
    )
    save_p.add_argument("--workspace", default=None, help="Project root directory.")
    save_p.add_argument(
        "--custom-db",
        default=None,
        help="Custom SQLite database path for custom tier.",
    )
    save_p.add_argument(
        "--id",
        dest="scar_id",
        default=None,
        help="Optional explicit scar ID for overriding or upserting an existing ID.",
    )
    save_p.add_argument("--agent", default=None, help="Agent name override.")
    save_p.add_argument("--home", default=None, help="Home directory override.")
    _add_scar_record_args(save_p)

    auto_p = subparsers.add_parser(
        "automate",
        help="Transition an active scar to deterministic enforcement ('automated' or 'hybrid').",
    )
    auto_p.add_argument(
        "--tier",
        required=False,
        default=None,
        choices=("project", "user", "custom", "pack"),
        help="Target storage tier (optional when --pack is supplied).",
    )
    auto_p.add_argument(
        "--pack",
        default=None,
        help="Optional Scar Pack ID or directory path (edits pack scar JSON and rebuilds SQLite).",
    )
    auto_p.add_argument("--workspace", default=None, help="Project root directory.")
    auto_p.add_argument(
        "--custom-db",
        default=None,
        help="Custom SQLite database path for custom tier.",
    )
    auto_p.add_argument(
        "--plugin-root",
        default=None,
        help="Optional Makeflow plugin root override.",
    )
    auto_p.add_argument(
        "--id",
        dest="scar_id",
        required=True,
        help="Existing scar ID to transition to automated or hybrid enforcement.",
    )
    auto_p.add_argument(
        "--enforced-by",
        required=True,
        help="Deterministic lint, test, schema gate, or hook reference enforcing the rule.",
    )
    auto_p.add_argument(
        "--lifecycle",
        type=_parse_enforced_lifecycle_arg,
        choices=ENFORCED_SCAR_LIFECYCLES,
        default=LIFECYCLE_AUTOMATED,
        help=(
            "Target enforced lifecycle state: 'automated' (default; excludes scar "
            "from default prose queries) or 'hybrid' (keeps scar in default prose queries)."
        ),
    )
    auto_p.add_argument(
        "--d-cost",
        type=float,
        default=None,
        help="Optional deterministic implementation cost D for D < N * C evaluation.",
    )
    auto_p.add_argument(
        "--n-runs",
        type=float,
        default=None,
        help="Optional expected future runs N for D < N * C evaluation.",
    )
    auto_p.add_argument(
        "--c-cost",
        type=float,
        default=None,
        help="Optional per-run prose cost C for D < N * C evaluation.",
    )
    auto_p.add_argument("--agent", default=None, help="Agent name override.")
    auto_p.add_argument("--home", default=None, help="Home directory override.")

    plan_p = subparsers.add_parser(
        "automate-plan",
        help=(
            "Emit structured ask_question specs for Target 90 enforcement format "
            "and Semgrep rule storage tier selection."
        ),
    )
    plan_p.add_argument(
        "--tier",
        required=False,
        default=None,
        choices=("project", "user", "custom", "framework", "pack"),
        help="Target scar database tier (optional when --pack is supplied).",
    )
    plan_p.add_argument(
        "--pack",
        default=None,
        help="Optional Scar Pack ID or directory path.",
    )
    plan_p.add_argument(
        "--framework",
        default=None,
        help="Optional framework slug for SCAR-FW-* rule paths.",
    )
    plan_p.add_argument("--workspace", default=None, help="Project root directory.")
    plan_p.add_argument(
        "--custom-db",
        default=None,
        help="Custom SQLite database path for custom tier.",
    )
    plan_p.add_argument(
        "--plugin-root",
        default=None,
        help="Optional Makeflow plugin root override.",
    )
    plan_p.add_argument(
        "--id",
        dest="scar_id",
        required=True,
        help="Existing scar ID to prepare interactive automation prompts for.",
    )
    plan_p.add_argument(
        "--language",
        default=None,
        help="Optional target rule language override (defaults to first scar language or universal).",
    )
    plan_p.add_argument("--agent", default=None, help="Agent name override.")
    plan_p.add_argument("--home", default=None, help="Home directory override.")

    author_p = subparsers.add_parser(
        "author-rule",
        help=(
            "Scaffold or validate a Semgrep YAML rule in project, user, or custom "
            "storage and update the scar lifecycle to automated or hybrid."
        ),
    )
    author_p.add_argument(
        "--tier",
        required=False,
        default=None,
        choices=("project", "user", "custom", "framework", "pack"),
        help=(
            "SQLite scar database tier (optional when --pack is supplied or "
            "--rule-tier is 'framework')."
        ),
    )
    author_p.add_argument(
        "--pack",
        default=None,
        help="Optional Scar Pack ID or directory path (writes pack rule, edits scar JSON, rebuilds SQLite).",
    )
    author_p.add_argument(
        "--framework",
        default=None,
        help="Optional framework slug for SCAR-FW-* rule paths.",
    )
    author_p.add_argument(
        "--rule-tier",
        required=False,
        default=None,
        choices=VALID_RULE_STORAGE_TIERS,
        help=(
            "Semgrep rule storage tier: 'project', 'user', 'custom', 'framework', "
            "or 'pack' (defaults to 'pack' when --pack is supplied)."
        ),
    )
    author_p.add_argument("--workspace", default=None, help="Project root directory.")
    author_p.add_argument(
        "--custom-db",
        default=None,
        help="Custom SQLite database path when --tier is custom.",
    )
    author_p.add_argument(
        "--plugin-root",
        default=None,
        help="Optional Makeflow plugin root override.",
    )
    author_p.add_argument(
        "--custom-rule-dir",
        default=None,
        help="Custom Semgrep rules root directory when --rule-tier is custom.",
    )
    author_p.add_argument(
        "--register-config-scope",
        choices=("project-local", "user-global", "both"),
        default=None,
        help=(
            "Optional config scope for persisting --custom-rule-dir into "
            "semgrep.extraRuleDirs."
        ),
    )
    author_p.add_argument(
        "--id",
        dest="scar_id",
        required=True,
        help="Existing scar ID to automate with a Semgrep rule.",
    )
    author_p.add_argument(
        "--language",
        required=True,
        help="Target Semgrep rule language (for example python, bash, go, universal).",
    )
    author_p.add_argument(
        "--pattern",
        default=None,
        help="Single Semgrep pattern expression for rule scaffolding.",
    )
    author_p.add_argument(
        "--pattern-either",
        action="append",
        default=[],
        help="Repeatable Semgrep pattern-either expression for rule scaffolding.",
    )
    author_p.add_argument(
        "--pattern-regex",
        default=None,
        help="Semgrep pattern-regex expression for rule scaffolding.",
    )
    author_p.add_argument(
        "--rule-yaml",
        default=None,
        help="Path to an existing Semgrep YAML rule file overriding scaffolding.",
    )
    author_p.add_argument(
        "--message",
        default="",
        help="Optional violation message (defaults to scar reflex or title).",
    )
    author_p.add_argument(
        "--severity",
        choices=("ERROR", "WARNING", "INFO"),
        default="ERROR",
        help="Semgrep diagnostic severity (default: ERROR).",
    )
    author_p.add_argument(
        "--lifecycle",
        type=_parse_enforced_lifecycle_arg,
        choices=ENFORCED_SCAR_LIFECYCLES,
        default=LIFECYCLE_AUTOMATED,
        help="Target enforced lifecycle state: automated (default) or hybrid.",
    )
    author_p.add_argument(
        "--allow-non-mit",
        action="store_true",
        default=False,
        help="Allow non-MIT metadata.license for strictly local project/user rules.",
    )
    author_p.add_argument(
        "--require-semgrep",
        action="store_true",
        default=False,
        help="Fail closed if semgrep is not installed for offline rule compilation.",
    )
    author_p.add_argument("--agent", default=None, help="Agent name override.")
    author_p.add_argument("--home", default=None, help="Home directory override.")

    cfg_p = subparsers.add_parser(
        "save-config",
        help="Persist a custom SQLite scar database into scars.databases in user-global and/or project-local config.",
    )
    cfg_p.add_argument(
        "--db",
        required=True,
        dest="database",
        help="Custom SQLite scar database path.",
    )
    cfg_p.add_argument(
        "--scope",
        required=True,
        choices=("user-global", "project-local", "both"),
        help="Configuration scope to update.",
    )
    cfg_p.add_argument("--workspace", default=None, help="Project root directory.")
    cfg_p.add_argument("--agent", default=None, help="Agent name override.")
    cfg_p.add_argument("--home", default=None, help="Home directory override.")

    check_p = subparsers.add_parser(
        "upstream-check",
        help="Check gh CLI installation, authentication, and upstream repository access.",
    )
    check_p.add_argument(
        "--repo",
        default=UPSTREAM_REPO,
        help="Upstream GitHub owner/repo slug.",
    )

    submit_p = subparsers.add_parser(
        "upstream-submit",
        help="Preview or submit a privacy-scrubbed, human-approved synthetic scar issue upstream.",
    )
    submit_p.add_argument(
        "--repo",
        default=UPSTREAM_REPO,
        help="Upstream GitHub owner/repo slug.",
    )
    submit_p.add_argument(
        "--preview",
        action="store_true",
        default=False,
        help="Render the exact privacy-scrubbed preview and redaction summary without calling gh.",
    )
    submit_p.add_argument(
        "--workspace",
        default=None,
        help="Optional project root directory for dynamic workspace identifier redaction.",
    )
    submit_p.add_argument(
        "--approved",
        action="store_true",
        default=False,
        help="Explicit human approval confirmation required by SCAR-PROC-0108.",
    )
    submit_p.add_argument(
        "--semgrep-rule",
        default=None,
        help="Optional path to an MIT-licensed Semgrep YAML rule file to attach.",
    )
    submit_p.add_argument(
        "--rule-language",
        default="",
        help="Optional code fence language label for attached synthetic examples.",
    )
    submit_p.add_argument(
        "--positive-example",
        default="",
        help="Optional inline synthetic positive code example (should match rule).",
    )
    submit_p.add_argument(
        "--positive-example-file",
        default=None,
        help="Optional file containing a synthetic positive code example.",
    )
    submit_p.add_argument(
        "--negative-example",
        default="",
        help="Optional inline synthetic negative code example (should not match rule).",
    )
    submit_p.add_argument(
        "--negative-example-file",
        default=None,
        help="Optional file containing a synthetic negative code example.",
    )
    _add_scar_record_args(submit_p)

    fb_p = subparsers.add_parser(
        "upstream-feedback",
        help="Opt-in preview or submission of allowlist-scrubbed bundled scar stats, relevance deltas, or Axis 1/3b issues.",
    )
    fb_p.add_argument(
        "--mode",
        choices=("stats", "issue", "relevance"),
        default="stats",
        help=(
            "Feedback mode: 'stats' (aggregate bundled scar counts), 'issue' "
            "(targeted Axis 1/3b report), or 'relevance' (sanitized per-query keyword deltas)."
        ),
    )
    fb_p.add_argument(
        "--state-dir",
        default=None,
        help="Explicit .workflow/state directory for --mode relevance.",
    )
    fb_p.add_argument(
        "--issue",
        type=_parse_positive_int_arg,
        default=None,
        help="Explicit tracking issue number on --repo overriding auto-discovery for --mode relevance.",
    )
    fb_p.add_argument(
        "--drop-term",
        action="append",
        default=[],
        help="Repeatable query term to omit from --mode relevance preview and submission.",
    )
    fb_p.add_argument(
        "--from-db",
        action="store_true",
        default=False,
        help="Export cumulative relevance counters from scar_telemetry.db instead of session receipt.",
    )
    fb_p.add_argument(
        "--axis",
        choices=("axis1", "axis3b"),
        default="",
        help="Required for --mode issue: 'axis1' (bundled scar regression) or 'axis3b' (Makeflow harness bug).",
    )
    fb_p.add_argument(
        "--scar-id",
        default=None,
        help="Bundled Tier 1a/1b/2 scar ID (required for --mode issue --axis axis1).",
    )
    fb_p.add_argument(
        "--summary",
        default="",
        help="Concise failure description for --mode issue (scrubbed before preview/submit).",
    )
    fb_p.add_argument(
        "--details",
        default="",
        help="Optional additional context for --mode issue (scrubbed before preview/submit).",
    )
    fb_p.add_argument("--telemetry-db", default=None, help="Optional explicit scar_telemetry.db path.")
    fb_p.add_argument("--workspace", default=None, help="Optional project root for workspace redaction.")
    fb_p.add_argument("--agent", default=None, help="Optional active agent override.")
    fb_p.add_argument("--home", default=None, help="Optional home directory override.")
    fb_p.add_argument(
        "--repo",
        default=UPSTREAM_REPO,
        help="Upstream GitHub owner/repo slug.",
    )
    fb_p.add_argument(
        "--approved",
        action="store_true",
        default=False,
        help="Explicit human approval confirmation required before calling gh issue create.",
    )

    pack_fb_p = subparsers.add_parser(
        "pack-feedback",
        help="Flag a mounted Scar Pack scar, rule, gate, or rubric as stale or contradicted at Target 90.",
    )
    pack_fb_p.add_argument(
        "--pack",
        required=True,
        dest="pack_id",
        help="Canonical Scar Pack identifier.",
    )
    pack_fb_p.add_argument(
        "--item-id",
        required=True,
        dest="item_id",
        help="Flagged scar ID, Semgrep rule ID, gate ID, or rubric section.",
    )
    pack_fb_p.add_argument(
        "--item-kind",
        choices=("scar", "rule", "gate", "rubric"),
        default="scar",
        dest="item_kind",
        help="Kind of mounted pack item being flagged (default 'scar').",
    )
    pack_fb_p.add_argument(
        "--status",
        choices=("stale", "contradicted"),
        default="stale",
        help="Divergence status: 'stale' or 'contradicted'.",
    )
    pack_fb_p.add_argument(
        "--summary",
        required=True,
        help="Concise Simple English summary of how live tool behavior diverged.",
    )
    pack_fb_p.add_argument(
        "--observed-behavior",
        default="",
        dest="observed_behavior",
        help="Optional observed live tool behavior details.",
    )
    pack_fb_p.add_argument(
        "--tool-version",
        default="",
        dest="tool_version",
        help="Optional live tool version observed during the session.",
    )
    pack_fb_p.add_argument(
        "--output-mode",
        choices=("note", "ticket-draft"),
        default="note",
        dest="output_mode",
        help="Render a refresh 'note' (default) or 'ticket-draft' without creating remote issues.",
    )
    pack_fb_p.add_argument("--workspace", default=None, help="Project root directory.")
    pack_fb_p.add_argument("--state-dir", default=None, help="Explicit .workflow/state directory.")
    pack_fb_p.add_argument("--home", default=None, help="Optional home directory override.")

    audit_p = subparsers.add_parser(
        "audit",
        help="Audit .workflow/state/ for Target 90 regret signals, exposed scars, and Tri-Axis options.",
    )
    audit_p.add_argument("--workspace", default=None, help="Project root directory.")
    audit_p.add_argument("--state-dir", default=None, help="Explicit .workflow/state directory.")
    audit_p.add_argument(
        "--transcript",
        default="",
        help="Optional session transcript JSONL path for triggered hook scar extraction.",
    )
    audit_p.add_argument(
        "--format",
        dest="output_format",
        choices=("json", "markdown"),
        default="json",
        help="Output format: structured 'json' (default) or plain-English 'markdown' briefing.",
    )
    audit_p.add_argument("--agent", default=None, help="Agent name override.")
    audit_p.add_argument("--home", default=None, help="Home directory override.")
    audit_p.add_argument(
        "--telemetry-db",
        default=None,
        help="Optional explicit scar_telemetry.db path override (opened read-only).",
    )
    audit_p.add_argument(
        "--threshold",
        type=_parse_positive_int_arg,
        default=None,
        help="Optional exposure threshold override (>= 1) for automation candidates.",
    )

    closeout_p = subparsers.add_parser(
        "closeout",
        help="Seal .workflow/state/90_scar_mining_receipt.json after Target 90 regret-signal triage.",
        epilog=_CLOSEOUT_TRIAGE_JSON_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    closeout_p.add_argument("--workspace", default=None, help="Project root directory.")
    closeout_p.add_argument("--state-dir", default=None, help="Explicit .workflow/state directory.")
    closeout_p.add_argument(
        "--transcript",
        default="",
        help="Optional session transcript JSONL path for human dismissal verification.",
    )
    closeout_p.add_argument(
        "--ticket",
        default="",
        help="Optional explicit ticket ID override.",
    )
    disp_group = closeout_p.add_mutually_exclusive_group(required=False)
    disp_group.add_argument(
        "--no-scars",
        action="store_true",
        default=False,
        help="Seal closeout with zero regret signals and no new scars.",
    )
    disp_group.add_argument(
        "--saved",
        action="store_true",
        default=False,
        help="Seal closeout after saving one or more mined scars.",
    )
    disp_group.add_argument(
        "--hybrid",
        action="store_true",
        default=False,
        help="Seal closeout after transitioning one or more scars to hybrid enforcement.",
    )
    disp_group.add_argument(
        "--automated",
        action="store_true",
        default=False,
        help="Seal closeout after transitioning one or more scars to full automated enforcement.",
    )
    disp_group.add_argument(
        "--dismissed",
        action="store_true",
        default=False,
        help="Seal closeout after human-confirmed Tri-Axis dismissal of regret signals.",
    )
    disp_group.add_argument(
        "--already-handled",
        action="store_true",
        default=False,
        help="Seal closeout when a single retrospective item was already fixed and tested or tracked in an open issue.",
    )
    disp_group.add_argument(
        "--autopilot",
        action="store_true",
        default=False,
        help="Seal Target 90 closeout under verified human-armed Post-Commit Autopilot without interactive pickers.",
    )
    closeout_p.add_argument(
        "--candidate",
        action="append",
        default=[],
        help="Per-candidate triage spec '<index>:<disposition>:<axis>[:<scar-id-or-reference>]' (repeatable).",
    )
    closeout_p.add_argument(
        "--triage-json",
        default="",
        help=(
            "Path to a JSON file with 1-to-1 per-candidate triage dispositions "
            "(array or object with candidates or axisTriage). See --triage-json schema below."
        ),
    )
    closeout_p.add_argument(
        "--axis",
        choices=VALID_TRI_AXIS,
        default="",
        help="Tri-Axis classification (axis1, axis2, axis3a, axis3b).",
    )
    closeout_p.add_argument(
        "--reference",
        default="",
        help="PR/test path or open issue ID reference for single-item --already-handled closeout.",
    )
    closeout_p.add_argument(
        "--scar-id",
        action="append",
        default=[],
        help="Saved, hybrid, or automated scar ID (repeatable).",
    )
    closeout_p.add_argument(
        "--reason",
        default="",
        help="Concise explanation of the Target 90 closeout decision.",
    )
    closeout_p.add_argument("--agent", default=None, help="Agent name override.")
    closeout_p.add_argument("--home", default=None, help="Home directory override.")
    closeout_p.add_argument(
        "--telemetry-db",
        default=None,
        help="Optional explicit scar_telemetry.db path override.",
    )
    closeout_p.add_argument(
        "--threshold",
        type=_parse_positive_int_arg,
        default=None,
        help="Optional exposure threshold override (>= 1) for automation candidates.",
    )
    closeout_p.add_argument(
        "--update-history",
        action="store_true",
        default=False,
        help=(
            "Persist path-free session_audit metrics into the matching ticket "
            "entry inside .workflow/history.json when present."
        ),
    )
    output_group = closeout_p.add_mutually_exclusive_group(required=False)
    output_group.add_argument(
        "--compact",
        action="store_true",
        default=False,
        help=(
            "Emit a compact JSON summary to stdout while persisting the "
            "unabridged receipt to 90_scar_mining_receipt.json. Enabled by "
            "default under --autopilot."
        ),
    )
    output_group.add_argument(
        "--verbose",
        "--full-output",
        action="store_true",
        default=False,
        dest="verbose",
        help=(
            "Emit the complete unabridged closeout JSON payload to stdout "
            "(overrides default compact output under --autopilot)."
        ),
    )

    return parser

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parse CLI subcommand arguments into ``self.parsed_args``.

    Args:
      args: Optional CLI argument list.
    """
    super().parse_args(args)
    parser = self._build_parser()
    self.parsed_args = parser.parse_args(self.raw_args)

  def _load_record_from_args(self) -> MinedScarRecord:
    """Build a MinedScarRecord from ``--json-file`` or explicit CLI field flags."""
    ns = self.parsed_args
    payload: Dict[str, Any] = {}
    if ns.json_file:
      with open(ns.json_file, "r", encoding="utf-8") as fh:
        loaded = json.load(fh)
      if not isinstance(loaded, dict):
        raise ValueError("JSON scar input file must contain a JSON object.")
      payload = loaded

    def _field(cli_val: str, *json_keys: str) -> str:
      if cli_val:
        return cli_val
      for key in json_keys:
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
          return raw.strip()
      return ""

    return MinedScarRecord(
        title=_field(ns.title, "title"),
        category=_field(ns.category, "category"),
        wound=_field(ns.wound, "wound"),
        trap=_field(ns.trap, "trap"),
        circuit_breaker=_field(
            ns.circuit_breaker, "circuit_breaker", "circuitBreaker"
        ),
        reflex=_field(ns.reflex, "reflex", "permanent_reflex", "permanentReflex"),
        socratic_probe=_field(
            ns.socratic_probe, "socratic_probe", "socraticProbe"
        ),
        applies_when=_field(ns.applies_when, "applies_when", "appliesWhen"),
        lifecycle=(
            ns.lifecycle
            if ns.lifecycle is not None
            else (_field("", "lifecycle") or LIFECYCLE_ACTIVE)
        ),
        enforced_by=_field(ns.enforced_by, "enforced_by", "enforcedBy"),
    )

  def _emit_json(self, data: Dict[str, Any]) -> None:
    """Write formatted JSON output to ``self.stdout``."""
    self.stdout.write(json.dumps(data, indent=2, allow_nan=False) + "\n")

  def _run_paths(self) -> int:
    ns = self.parsed_args
    registry = AgentPathRegistry(home_dir=ns.home)
    ws_abs = (
        safe_abspath(expand_user_path(ns.workspace, home_dir=ns.home))
        if ns.workspace
        else None
    )
    locations = resolve_scar_locations(
        context=PathContext(
            workspace_dir=ws_abs,
            agent=ns.agent,
            home_dir=ns.home,
            plugin_root=ns.plugin_root,
        )
    )
    payload = registry.to_dict(agent=ns.agent, workspace_dir=ws_abs)
    payload.update(locations.to_dict())
    self._emit_json(payload)
    return 0

  def _resolve_tier_db_path(self, ns: Any) -> str:
    """Resolve the destination SQLite DB path for a CLI tier argument."""
    if ns.tier == "project":
      ws = ns.workspace or safe_getcwd()
      if not ws:
        raise ValueError(
            "--workspace is required when --tier is 'project' and current working directory is unavailable."
        )
      locations = resolve_scar_locations(
          context=PathContext(
              workspace_dir=ws,
              agent=ns.agent,
              home_dir=ns.home,
          ),
          include_packs=False,
      )
      assert locations.project_db is not None
      return locations.project_db
    if ns.tier == "user":
      locations = resolve_scar_locations(
          context=PathContext(agent=ns.agent, home_dir=ns.home),
          include_packs=False,
      )
      return locations.user_db
    if not ns.custom_db or not ns.custom_db.strip():
      raise ValueError("--custom-db is required when --tier is 'custom'.")
    return expand_user_path(ns.custom_db.strip(), home_dir=ns.home)

  def _run_save(self) -> int:
    ns = self.parsed_args
    target_db = self._resolve_tier_db_path(ns)
    record = self._load_record_from_args()
    receipt = SqliteScarStore().save_scar(
        target_db, record, tier=ns.tier, scar_id=ns.scar_id
    )
    self._emit_json(receipt)
    return 0

  def _run_automate(self) -> int:
    ns = self.parsed_args
    clean_pack = _require_non_blank_optional_str(ns.pack, "--pack")
    clean_ws = _require_non_blank_optional_str(ns.workspace, "--workspace")
    clean_home = _require_non_blank_optional_str(ns.home, "--home")
    clean_agent = _require_non_blank_optional_str(ns.agent, "--agent")
    clean_plugin = _require_non_blank_optional_str(ns.plugin_root, "--plugin-root")
    clean_custom_db = _require_non_blank_optional_str(ns.custom_db, "--custom-db")

    metrics = (ns.d_cost, ns.n_runs, ns.c_cost)
    assessment = None
    if any(m is not None for m in metrics):
      if any(m is None for m in metrics):
        raise ValueError(
            "Provide all three --d-cost, --n-runs, and --c-cost flags together for D < N * C evaluation."
        )
      assessment = evaluate_automation_crossover(
          ns.d_cost, ns.n_runs, ns.c_cost
      ).to_dict()

    if clean_pack is not None:
      if ns.tier not in (None, "pack"):
        raise ValueError(
            f"Cannot combine --pack with --tier '{ns.tier}'. Omit --tier or pass --tier pack."
        )
      if clean_custom_db is not None:
        raise ValueError("Cannot combine --pack with --custom-db.")
      from lib.packs.management import automate_pack_scar, resolve_pack_directory

      eff_ws = clean_ws if clean_ws is not None else safe_getcwd()
      _, pack_dir = resolve_pack_directory(
          clean_pack,
          workspace_dir=eff_ws,
          agent=clean_agent,
          home_dir=clean_home,
          plugin_root=clean_plugin,
      )
      validated_id = validate_scar_id(ns.scar_id)
      pack_res = automate_pack_scar(
          pack_dir,
          validated_id,
          ns.enforced_by,
          lifecycle=ns.lifecycle,
      )
      receipt: Dict[str, Any] = {
          "scarId": pack_res["id"],
          "packId": pack_res["packId"],
          "packDir": pack_res["packDir"],
          "scarJsonPath": pack_res["scarJsonPath"],
          "dbPath": pack_res["dbPath"],
          "lifecycle": pack_res["lifecycle"],
          "enforcedBy": pack_res["enforcedBy"],
          "tier": "pack",
          "automationPrompt": build_automation_prompt(pack_res["id"]),
      }
      if assessment is not None:
        receipt["assessment"] = assessment
      self._emit_json(receipt)
      return 0

    if not ns.tier or ns.tier == "pack":
      raise ValueError("--tier (project, user, or custom) or --pack <id> is required.")
    target_db = self._resolve_tier_db_path(ns)
    validated_id = validate_scar_id(ns.scar_id)
    result = automate_scar_in_db(
        target_db,
        validated_id,
        ns.enforced_by,
        lifecycle=ns.lifecycle,
    )
    receipt = {
        "scarId": result["id"],
        "dbPath": result["db_path"],
        "lifecycle": result["lifecycle"],
        "enforcedBy": result["enforced_by"],
        "tier": ns.tier,
        "automationPrompt": build_automation_prompt(result["id"]),
    }
    if assessment is not None:
      receipt["assessment"] = assessment
    self._emit_json(receipt)
    return 0

  def _run_automate_plan(self) -> int:
    ns = self.parsed_args
    clean_pack = _require_non_blank_optional_str(ns.pack, "--pack")
    clean_ws = _require_non_blank_optional_str(ns.workspace, "--workspace")
    clean_home = _require_non_blank_optional_str(ns.home, "--home")
    clean_agent = _require_non_blank_optional_str(ns.agent, "--agent")
    clean_plugin = _require_non_blank_optional_str(ns.plugin_root, "--plugin-root")
    clean_custom_db = _require_non_blank_optional_str(ns.custom_db, "--custom-db")
    clean_fw = _require_non_blank_optional_str(ns.framework, "--framework")
    clean_lang = _require_non_blank_optional_str(ns.language, "--language")

    author = SemgrepRuleAuthor()
    eff_ws = clean_ws if clean_ws is not None else safe_getcwd()

    if clean_pack is not None:
      if ns.tier not in (None, "pack"):
        raise ValueError(
            f"Cannot combine --pack with --tier '{ns.tier}'. Omit --tier or pass --tier pack."
        )
      if clean_fw is not None:
        raise ValueError("Cannot combine --pack with --framework.")
      if clean_custom_db is not None:
        raise ValueError("Cannot combine --pack with --custom-db.")
      from lib.packs.management import resolve_pack_directory

      manifest, pack_dir = resolve_pack_directory(
          clean_pack,
          workspace_dir=eff_ws,
          agent=clean_agent,
          home_dir=clean_home,
          plugin_root=clean_plugin,
      )
      scar_ctx = author.load_pack_scar_context(pack_dir, ns.scar_id)
      chosen_lang = clean_lang
      if not chosen_lang:
        chosen_lang = "universal"
        for candidate_lang in scar_ctx["languages"]:
          if not candidate_lang or candidate_lang == "universal":
            continue
          try:
            chosen_lang = normalize_rule_language(candidate_lang)
            break
          except ValueError:
            continue
      fmt_prompt = build_automation_format_prompt(
          scar_ctx["id"],
          title=scar_ctx["title"],
          languages=scar_ctx["languages"],
          source_tier="pack",
          pack_id=manifest.id,
      )
      storage_prompt = build_semgrep_storage_scope_prompt(
          scar_ctx["id"],
          chosen_lang,
          workspace_dir=eff_ws,
          agent=clean_agent,
          home_dir=clean_home,
          pack_dir=pack_dir,
      )
      self._emit_json({
          "scarId": scar_ctx["id"],
          "title": scar_ctx["title"],
          "category": scar_ctx["category"],
          "tier": "pack",
          "packId": manifest.id,
          "packDir": pack_dir,
          "dbPath": os.path.join(pack_dir, "scars_registry.db"),
          "language": storage_prompt["language"],
          "formatPrompt": fmt_prompt,
          "storageScopePrompt": storage_prompt,
      })
      return 0

    if ns.tier == "framework":
      if not eff_ws:
        raise ValueError("--workspace is required when --tier is 'framework'.")
      scar_ctx = author.load_framework_scar_context(
          eff_ws, ns.scar_id, home_dir=clean_home
      )
      target_db = scar_ctx["db_path"]
    else:
      if not ns.tier or ns.tier == "pack":
        raise ValueError(
            "--tier (project, user, custom, or framework) or --pack <id> is required."
        )
      target_db = self._resolve_tier_db_path(ns)
      scar_ctx = author.load_scar_context(target_db, ns.scar_id)

    chosen_lang = clean_lang
    if not chosen_lang:
      chosen_lang = "universal"
      for candidate_lang in scar_ctx["languages"]:
        if not candidate_lang or candidate_lang == "universal":
          continue
        try:
          chosen_lang = normalize_rule_language(candidate_lang)
          break
        except ValueError:
          continue

    cfg = resolve_workflow_config(
        workspace_dir=eff_ws,
        agent=clean_agent,
        home_dir=clean_home,
    )
    extra_dirs = (cfg.get("semgrep") or {}).get("extraRuleDirs") or []
    fmt_prompt = build_automation_format_prompt(
        scar_ctx["id"],
        title=scar_ctx["title"],
        languages=scar_ctx["languages"],
        source_tier=ns.tier,
    )
    storage_prompt = build_semgrep_storage_scope_prompt(
        scar_ctx["id"],
        chosen_lang,
        workspace_dir=eff_ws,
        agent=clean_agent,
        home_dir=clean_home,
        configured_extra_dirs=extra_dirs,
        framework=clean_fw,
    )
    payload: Dict[str, Any] = {
        "scarId": scar_ctx["id"],
        "title": scar_ctx["title"],
        "category": scar_ctx["category"],
        "tier": ns.tier,
        "dbPath": os.path.abspath(target_db),
        "language": storage_prompt["language"],
        "formatPrompt": fmt_prompt,
        "storageScopePrompt": storage_prompt,
    }
    if storage_prompt.get("framework"):
      payload["framework"] = storage_prompt["framework"]
    self._emit_json(payload)
    return 0

  def _run_author_rule(self) -> int:
    ns = self.parsed_args
    clean_pack = _require_non_blank_optional_str(ns.pack, "--pack")
    clean_ws = _require_non_blank_optional_str(ns.workspace, "--workspace")
    clean_home = _require_non_blank_optional_str(ns.home, "--home")
    clean_agent = _require_non_blank_optional_str(ns.agent, "--agent")
    clean_plugin = _require_non_blank_optional_str(ns.plugin_root, "--plugin-root")
    clean_custom_db = _require_non_blank_optional_str(ns.custom_db, "--custom-db")
    clean_custom_rule_dir = _require_non_blank_optional_str(
        ns.custom_rule_dir, "--custom-rule-dir"
    )
    clean_fw = _require_non_blank_optional_str(ns.framework, "--framework")
    clean_rule_yaml = _require_non_blank_optional_str(ns.rule_yaml, "--rule-yaml")

    eff_ws = clean_ws if clean_ws is not None else safe_getcwd()
    rule_yaml_text: Optional[str] = None
    if clean_rule_yaml:
      rule_yaml_path = os.path.abspath(
          expand_user_path(clean_rule_yaml, home_dir=clean_home)
      )
      if not os.path.isfile(rule_yaml_path):
        raise ValueError(f"Semgrep rule YAML file not found: '{rule_yaml_path}'.")
      with open(rule_yaml_path, "r", encoding="utf-8") as fh:
        rule_yaml_text = fh.read()

    author = SemgrepRuleAuthor()
    if clean_pack is not None:
      if ns.tier not in (None, "pack"):
        raise ValueError(
            f"Cannot combine --pack with --tier '{ns.tier}'. Omit --tier or pass --tier pack."
        )
      if ns.rule_tier not in (None, "pack"):
        raise ValueError(
            f"Cannot combine --pack with --rule-tier '{ns.rule_tier}'. "
            "Omit --rule-tier or pass --rule-tier pack."
        )
      if clean_fw is not None:
        raise ValueError("Cannot combine --pack with --framework.")
      if clean_custom_db is not None:
        raise ValueError("Cannot combine --pack with --custom-db.")
      if clean_custom_rule_dir is not None:
        raise ValueError("Cannot combine --pack with --custom-rule-dir.")
      if ns.register_config_scope is not None:
        raise ValueError("Cannot combine --pack with --register-config-scope.")
      from lib.packs.management import resolve_pack_directory

      _, pack_dir = resolve_pack_directory(
          clean_pack,
          workspace_dir=eff_ws,
          agent=clean_agent,
          home_dir=clean_home,
          plugin_root=clean_plugin,
      )
      result = author.author_and_automate(
          db_path="",
          scar_id=ns.scar_id,
          scar_tier="pack",
          rule_tier="pack",
          language=ns.language,
          pattern=ns.pattern,
          pattern_either=ns.pattern_either or None,
          pattern_regex=ns.pattern_regex,
          rule_yaml=rule_yaml_text,
          message=ns.message,
          severity=ns.severity,
          lifecycle=ns.lifecycle,
          workspace_dir=eff_ws,
          require_mit_license=not bool(ns.allow_non_mit),
          require_semgrep=bool(ns.require_semgrep),
          agent=clean_agent,
          home_dir=clean_home,
          pack_dir=pack_dir,
      )
      self._emit_json(result.to_dict())
      return 0

    if ns.rule_tier == "framework":
      if ns.tier not in (None, "framework"):
        raise ValueError(
            f"Cannot combine --rule-tier framework with --tier '{ns.tier}'. "
            "Omit --tier or pass --tier framework."
        )
      if clean_custom_db is not None:
        raise ValueError("Cannot combine --rule-tier framework with --custom-db.")
      if clean_custom_rule_dir is not None:
        raise ValueError("Cannot combine --rule-tier framework with --custom-rule-dir.")
      if ns.register_config_scope is not None:
        raise ValueError("Cannot combine --rule-tier framework with --register-config-scope.")
      result = author.author_and_automate(
          db_path="",
          scar_id=ns.scar_id,
          scar_tier="framework",
          rule_tier="framework",
          language=ns.language,
          pattern=ns.pattern,
          pattern_either=ns.pattern_either or None,
          pattern_regex=ns.pattern_regex,
          rule_yaml=rule_yaml_text,
          message=ns.message,
          severity=ns.severity,
          lifecycle=ns.lifecycle,
          workspace_dir=eff_ws,
          require_mit_license=not bool(ns.allow_non_mit),
          require_semgrep=bool(ns.require_semgrep),
          agent=clean_agent,
          home_dir=clean_home,
          framework=clean_fw,
      )
      self._emit_json(result.to_dict())
      return 0

    if not ns.tier or ns.tier in ("pack", "framework"):
      raise ValueError(
          "--tier (project, user, or custom), --rule-tier framework, or --pack <id> is required."
      )
    if not ns.rule_tier or ns.rule_tier == "pack":
      raise ValueError(
          "--rule-tier (project, user, custom, or framework) is required when --pack is omitted."
      )
    target_db = self._resolve_tier_db_path(ns)
    result = author.author_and_automate(
        db_path=target_db,
        scar_id=ns.scar_id,
        scar_tier=ns.tier,
        rule_tier=ns.rule_tier,
        language=ns.language,
        pattern=ns.pattern,
        pattern_either=ns.pattern_either or None,
        pattern_regex=ns.pattern_regex,
        rule_yaml=rule_yaml_text,
        message=ns.message,
        severity=ns.severity,
        lifecycle=ns.lifecycle,
        workspace_dir=eff_ws,
        custom_rule_dir=clean_custom_rule_dir,
        register_config_scope=ns.register_config_scope,
        require_mit_license=not bool(ns.allow_non_mit),
        require_semgrep=bool(ns.require_semgrep),
        agent=clean_agent,
        home_dir=clean_home,
        framework=clean_fw,
    )
    self._emit_json(result.to_dict())
    return 0

  def _run_save_config(self) -> int:
    ns = self.parsed_args
    registry = AgentPathRegistry(home_dir=ns.home)
    ws = ns.workspace
    if ns.scope in ("project-local", "both") and not ws:
      ws = safe_getcwd()
    receipt = ScarConfigStore(registry=registry).add_scar_database(
        ns.database,
        scope=ns.scope,
        workspace_dir=ws,
        agent=ns.agent,
    )
    self._emit_json(receipt)
    return 0

  def _run_upstream_check(self) -> int:
    ns = self.parsed_args
    status = UpstreamIssuePublisher(repo=ns.repo).check_access()
    self._emit_json(status)
    return 0 if status["ready"] else 1

  def _load_rule_contribution_from_args(
      self,
  ) -> Optional[SemgrepRuleContribution]:
    """Loads optional MIT Semgrep rule YAML and synthetic examples from CLI flags."""
    ns = self.parsed_args
    has_pos_inline = bool(str(ns.positive_example or "").strip())
    has_pos_file = bool(ns.positive_example_file)
    has_neg_inline = bool(str(ns.negative_example or "").strip())
    has_neg_file = bool(ns.negative_example_file)

    if has_pos_inline and has_pos_file:
      raise ValueError(
          "Provide either --positive-example or --positive-example-file, not both."
      )
    if has_neg_inline and has_neg_file:
      raise ValueError(
          "Provide either --negative-example or --negative-example-file, not both."
      )
    if not ns.semgrep_rule:
      if has_pos_inline or has_pos_file or has_neg_inline or has_neg_file:
        raise ValueError(
            "Positive and negative synthetic examples require --semgrep-rule <path>."
        )
      return None

    rule_path = os.path.abspath(expand_user_path(ns.semgrep_rule))
    if not os.path.isfile(rule_path):
      raise ValueError(f"Semgrep rule file not found: '{rule_path}'.")
    with open(rule_path, "r", encoding="utf-8") as fh:
      rule_yaml = fh.read()

    pos_text = str(ns.positive_example or "")
    if has_pos_file:
      pos_path = os.path.abspath(expand_user_path(ns.positive_example_file))
      if not os.path.isfile(pos_path):
        raise ValueError(f"Positive example file not found: '{pos_path}'.")
      with open(pos_path, "r", encoding="utf-8") as fh:
        pos_text = fh.read()

    neg_text = str(ns.negative_example or "")
    if has_neg_file:
      neg_path = os.path.abspath(expand_user_path(ns.negative_example_file))
      if not os.path.isfile(neg_path):
        raise ValueError(f"Negative example file not found: '{neg_path}'.")
      with open(neg_path, "r", encoding="utf-8") as fh:
        neg_text = fh.read()

    return SemgrepRuleContribution(
        rule_yaml=rule_yaml,
        language=str(ns.rule_language or "").strip(),
        positive_example=pos_text,
        negative_example=neg_text,
    )

  def _run_upstream_submit(self) -> int:
    ns = self.parsed_args
    record = self._load_record_from_args()
    rule_contribution = self._load_rule_contribution_from_args()
    publisher = UpstreamIssuePublisher(repo=ns.repo)
    eff_ws = ns.workspace or safe_getcwd()
    if ns.preview:
      preview = publisher.preview_issue(
          record,
          workspace_dir=eff_ws,
          rule_contribution=rule_contribution,
      )
      self._emit_json(preview)
      return 0
    receipt = publisher.submit_issue(
        record,
        approved=bool(ns.approved),
        workspace_dir=eff_ws,
        rule_contribution=rule_contribution,
    )
    self._emit_json(receipt)
    return 0

  def _run_upstream_feedback(self) -> int:
    ns = self.parsed_args
    publisher = UpstreamFeedbackPublisher(repo=ns.repo)
    if ns.mode == "stats":
      telemetry_db = resolve_telemetry_db_path(
          telemetry_db=ns.telemetry_db,
          agent=ns.agent,
          home_dir=ns.home,
      )
      result = publisher.publish_stats_feedback(
          telemetry_db,
          approved=bool(ns.approved),
      )
    elif ns.mode == "relevance":
      eff_ws = ns.workspace or safe_getcwd()
      state_dir = (
          safe_abspath(expand_user_path(ns.state_dir))
          if ns.state_dir
          else (
              os.path.join(safe_abspath(expand_user_path(eff_ws)), ".workflow", "state")
              if eff_ws
              else None
          )
      )
      telemetry_db = (
          resolve_telemetry_db_path(
              telemetry_db=ns.telemetry_db,
              agent=ns.agent,
              home_dir=ns.home,
          )
          if ns.from_db
          else None
      )
      result = publisher.publish_relevance_feedback(
          state_dir=state_dir,
          telemetry_db_path=telemetry_db,
          from_db=bool(ns.from_db),
          workspace_dir=eff_ws,
          drop_terms=ns.drop_term or (),
          issue_number=ns.issue,
          approved=bool(ns.approved),
      )
    else:
      eff_ws = ns.workspace or safe_getcwd()
      result = publisher.publish_issue_feedback(
          axis=ns.axis,
          summary=ns.summary,
          scar_id=ns.scar_id,
          details=ns.details,
          workspace_dir=eff_ws,
          approved=bool(ns.approved),
      )
    self._emit_json(result)
    return 0

  def _resolve_closeout_state_dir(self, ns: Any) -> str:
    """Resolves the target ``.workflow/state`` directory for audit/closeout."""
    if ns.state_dir:
      return safe_abspath(expand_user_path(ns.state_dir))
    ws = ns.workspace or safe_getcwd()
    if not ws:
      raise ValueError(
          "--workspace or --state-dir is required when current working directory is unavailable."
      )
    return os.path.join(safe_abspath(expand_user_path(ws)), ".workflow", "state")

  def _run_audit(self) -> int:
    ns = self.parsed_args
    state_dir = self._resolve_closeout_state_dir(ns)
    ws_anchor = (
        safe_abspath(expand_user_path(ns.workspace, home_dir=ns.home))
        if ns.workspace
        else os.path.dirname(os.path.dirname(state_dir))
    )
    cfg = resolve_workflow_config(
        workspace_dir=ws_anchor,
        agent=ns.agent,
        home_dir=ns.home,
    )
    telemetry_db = resolve_telemetry_db_path(
        telemetry_db=ns.telemetry_db,
        agent=ns.agent,
        home_dir=ns.home,
    )
    report = audit_target90_state(
        state_dir,
        workspace_dir=ws_anchor,
        transcript_path=ns.transcript or "",
        telemetry_db_path=telemetry_db,
        exposure_threshold=ns.threshold,
        agent=ns.agent,
        home_dir=ns.home,
        config=cfg,
    )
    if ns.output_format == "markdown":
      from lib.scars.closeout import render_target90_briefing

      self.stdout.write(render_target90_briefing(report))
      return 0
    self._emit_json(report.to_dict())
    return 0

  def _run_closeout(self) -> int:
    ns = self.parsed_args
    state_dir = self._resolve_closeout_state_dir(ns)
    if ns.no_scars:
      disposition = "no_scars"
    elif ns.saved:
      disposition = "saved"
    elif ns.hybrid:
      disposition = "hybrid"
    elif ns.automated:
      disposition = "automated"
    elif ns.dismissed:
      disposition = "dismissed"
    elif ns.already_handled:
      disposition = "already_handled"
    else:
      disposition = ""

    try:
      candidates = None
      eff_reason = ns.reason or ""
      if ns.candidate and ns.triage_json:
        raise CloseoutValidationError(
            "Provide either repeatable --candidate flags or --triage-json, not both."
        )
      if (ns.candidate or ns.triage_json) and (
          ns.scar_id or ns.axis or ns.reference
      ):
        raise CloseoutValidationError(
            "Do not combine top-level --scar-id, --axis, or --reference with "
            "--candidate or --triage-json. Place axes, scar IDs, and references "
            "inside each candidate specification."
        )
      if ns.candidate:
        candidates = [
            parse_candidate_disposition_spec(raw) for raw in ns.candidate
        ]
      elif ns.triage_json:
        candidates, json_reason = load_candidate_triage_json(ns.triage_json)
        if not eff_reason and json_reason:
          eff_reason = json_reason

      if ns.scar_id and disposition not in (
          "saved",
          "hybrid",
          "automated",
      ):
        disp_label = (
            f"--{disposition.replace('_', '-')}" if disposition else "closeout"
        )
        raise CloseoutValidationError(
            f"Do not combine --scar-id with {disp_label}. Pass --scar-id only "
            "with --saved, --hybrid, or --automated."
        )
      saved_ids = tuple(ns.scar_id) if disposition == "saved" else ()
      hybrid_ids = tuple(ns.scar_id) if disposition == "hybrid" else ()
      automated_ids = tuple(ns.scar_id) if disposition == "automated" else ()
      receipt = seal_scar_mining_receipt(
          state_dir,
          disposition=disposition,
          reason=eff_reason,
          axis=ns.axis or "",
          reference=ns.reference or "",
          saved_scar_ids=saved_ids,
          hybrid_scar_ids=hybrid_ids,
          automated_scar_ids=automated_ids,
          candidates=candidates,
          ticket_id=ns.ticket or "",
          transcript_path=ns.transcript or "",
          autopilot_mode=bool(getattr(ns, "autopilot", False)),
      )
    except (CloseoutValidationError, CloseoutCoverageError) as exc:
      msg = str(exc)
      self.stderr.write(msg if msg.endswith("\n") else f"{msg}\n")
      return int(exc.exit_code)

    payload = receipt.to_dict()
    payload["receiptPath"] = os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME)
    telemetry_db = resolve_telemetry_db_path(
        telemetry_db=ns.telemetry_db,
        agent=ns.agent,
        home_dir=ns.home,
    )
    ws_anchor = (
        safe_abspath(expand_user_path(ns.workspace, home_dir=ns.home))
        if ns.workspace
        else os.path.dirname(os.path.dirname(state_dir))
    )
    cited_ids = _extract_cited_scar_ids(state_dir)
    ingest_result = ScarTelemetryStore(telemetry_db).ingest_receipt(
        receipt,
        repo_fingerprint=compute_repo_fingerprint(ws_anchor),
        makeflow_version=read_makeflow_version(),
        cited_scar_ids=cited_ids,
        query_relevance_deltas=receipt.query_relevance_deltas,
    )
    payload["telemetryIngested"] = True
    payload["telemetryDbPath"] = ingest_result["dbPath"]
    payload["runId"] = ingest_result["runId"]
    payload["queryRelevanceRecorded"] = ingest_result["queryRelevanceRecorded"]
    cfg = resolve_workflow_config(
        workspace_dir=ws_anchor,
        agent=ns.agent,
        home_dir=ns.home,
    )
    auto_report = evaluate_session_automation_candidates(
        receipt.scars_exposed,
        cited_scar_ids=cited_ids,
        ticket_id=receipt.ticket_id,
        workspace_dir=ws_anchor,
        telemetry_db_path=telemetry_db,
        exposure_threshold=ns.threshold,
        agent=ns.agent,
        home_dir=ns.home,
        config=cfg,
        current_run_id=ingest_result["runId"],
    )
    if auto_report.candidates:
      receipt = replace(
          receipt,
          automation_candidates=tuple(
              cand.to_dict() for cand in auto_report.candidates
          ),
      )
      Target90CloseoutStore(state_dir).save(receipt)
    payload.update(auto_report.to_dict())
    if ns.update_history:
      history_path = os.path.join(ws_anchor, ".workflow", "history.json")
      payload["historyUpdated"] = record_session_audit_in_history(
          history_path,
          receipt.ticket_id,
          receipt.session_audit,
      )
    use_compact = not bool(getattr(ns, "verbose", False)) and (
        bool(getattr(ns, "compact", False))
        or bool(getattr(ns, "autopilot", False))
    )
    self._emit_json(
        build_compact_closeout_summary(payload) if use_compact else payload
    )
    return 0

  def _run_pack_feedback(self) -> int:
    """Flags a mounted Scar Pack scar, rule, gate, or rubric as stale or contradicted."""
    from lib.packs.compliance import (
        format_pack_feedback_draft,
        record_pack_feedback,
    )

    ns = self.parsed_args
    state_dir = self._resolve_closeout_state_dir(ns)
    os.makedirs(state_dir, exist_ok=True)
    ws_anchor = (
        safe_abspath(expand_user_path(ns.workspace, home_dir=ns.home))
        if ns.workspace
        else os.path.dirname(os.path.dirname(state_dir))
    )
    try:
      record, json_path = record_pack_feedback(
          state_dir,
          pack_id=ns.pack_id,
          item_id=ns.item_id,
          item_kind=ns.item_kind,
          status=ns.status,
          summary=ns.summary,
          observed_behavior=ns.observed_behavior,
          tool_version=ns.tool_version,
          workspace_dir=ws_anchor if os.path.isdir(ws_anchor) else None,
          home_dir=ns.home,
      )
    except ValueError as exc:
      self.stderr.write(f"ERROR: {exc}\n")
      return 2

    draft = format_pack_feedback_draft(record, output_mode=ns.output_mode)
    self._emit_json({
        "ok": True,
        "feedbackPath": json_path,
        "outputMode": ns.output_mode,
        "record": record.to_dict(),
        "draft": draft,
        "autoCreatedIssue": False,
    })
    return 0

  def run(self) -> int:
    """Dispatch the selected subcommand and return its integer exit code.

    Returns:
      Integer process exit status code.
    """
    handlers = {
        "paths": self._run_paths,
        "save": self._run_save,
        "automate": self._run_automate,
        "automate-plan": self._run_automate_plan,
        "author-rule": self._run_author_rule,
        "save-config": self._run_save_config,
        "upstream-check": self._run_upstream_check,
        "upstream-submit": self._run_upstream_submit,
        "upstream-feedback": self._run_upstream_feedback,
        "pack-feedback": self._run_pack_feedback,
        "audit": self._run_audit,
        "closeout": self._run_closeout,
    }
    handler = handlers[self.parsed_args.subcommand]
    return handler()

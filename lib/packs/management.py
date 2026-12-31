"""Scar Pack management operations for listing, activation, scaffolding, building, validation, and coverage (GH-683).

Provides cohesive domain logic behind ``scripts/scar_pack.py`` without calling
``sys.exit()`` or mutating global loggers. All JSON config updates write
atomically via temporary sibling files and ``os.replace()``.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

from lib.active_state import atomic_write_text
from lib.config.agent_paths import (
    AgentPathRegistry,
    PathContext,
    resolve_path_context,
    safe_abspath,
)
from lib.config.defaults import (
    DEFAULT_PACKS_ENFORCEMENT,
    VALID_PACKS_ENFORCEMENT_MODES,
)
from lib.config.loader import WorkflowConfigLoader
from lib.config.normalizers import _normalize_packs_config, expand_user_path
from lib.config.paths import expand_pack_path
from lib.guards.semgrep_rules import (
    EXTERNAL_LANGUAGE_DIR_ALIASES,
    GENERIC_SEMGREP_LANGUAGES,
    PACK_NON_RULE_DIRS,
    SEMGREP_LANGUAGE_ALIASES,
    discover_semgrep_rule_files,
    extract_rule_file_languages,
    validate_pack_semgrep_rules,
)
from lib.packs.discovery import (
    TICKET_PACKS_FILENAME,
    DiscoveredPack,
    _discovery_roots,
    _resolve_pack_by_id,
    discover_installed_packs,
    load_ticket_packs,
)
from lib.packs.manifest import (
    PACK_LANGUAGE_ALIASES,
    PACK_MANIFEST_FILENAME,
    VALID_PACK_KINDS,
    PackManifest,
    PackValidationError,
    _PACK_ID_RE,
    load_pack_manifest,
    normalize_pack_language,
)
from lib.packs.mounting import (
    PACK_CRITIC_RUBRIC_FILENAME,
    PACK_RULES_DIRNAME,
    PACK_SCARS_DB_FILENAME,
    PACK_SCARS_DIRNAME,
    resolve_pack_critic_rubric_path,
    resolve_pack_rules_dir,
    resolve_pack_scars_db_path,
    validate_pack_scars_parity,
)
from lib.packs.tool_guards import validate_pack_tool_guard_scar_linkage
from lib.reference_manuals import POLYGLOT_GUIDE_BY_LANGUAGE
from lib.scars.builder import (
    ScarBuildResult,
    atomic_write_json,
    build_scars_db,
    format_canonical_scar_json,
    load_scar_json_files,
    validate_scar_json_record,
)
from lib.scars.schema import (
    LIFECYCLE_AUTOMATED,
    normalize_enforced_by,
    normalize_lifecycle,
    validate_lifecycle_enforcement,
)

VALID_ACTIVATION_SCOPES: Tuple[str, ...] = ("project", "global", "ticket")


@dataclass(frozen=True)
class PackListEntry:
  """Immutable view of one installed or path-configured Scar Pack.

  Attributes:
    id: Canonical lowercase pack identifier.
    name: Human-readable pack display name.
    kind: Pack category (``compliance``, ``application_mcp``, or ``domain``).
    version: Validated SemVer version string.
    languages: Tuple of canonical lowercase language keys.
    applications: Tuple of lowercase application slugs for ``application_mcp`` packs.
    license: SPDX or proprietary license identifier.
    source: Discovery tier or source (``project``, ``user_global``, ``bundled``,
      ``path``, or ``ticket``).
    pack_dir: Resolved absolute directory path of the pack.
    enabled: True when the pack is currently active in resolved config or ticket
      overrides and not suppressed by ``disabled``.
    disabled: True when the pack is explicitly suppressed in ``disabled``.
    enforcement: Effective enforcement mode (``strict`` or ``advisory``).
  """

  id: str
  name: str
  kind: str
  version: str
  languages: Tuple[str, ...]
  license: str
  source: str
  pack_dir: str
  enabled: bool
  disabled: bool
  enforcement: str
  applications: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this pack list entry to a canonical camelCase JSON dictionary.

    Returns:
      Dictionary containing identity, metadata, source, path, and enabled state.
    """
    return {
        "id": self.id,
        "name": self.name,
        "kind": self.kind,
        "version": self.version,
        "languages": list(self.languages),
        "applications": list(self.applications),
        "license": self.license,
        "source": self.source,
        "packDir": self.pack_dir,
        "enabled": self.enabled,
        "disabled": self.disabled,
        "enforcement": self.enforcement,
    }


def _resolve_effective_enforcement(
    pack_id: str,
    default_enforcement: str,
    cfg_overrides: Mapping[str, Any],
    ticket_overrides: Mapping[str, Optional[str]],
) -> str:
  """Computes effective enforcement mode for ``pack_id`` across config and ticket layers."""
  eff = default_enforcement
  raw_ov = cfg_overrides.get(pack_id)
  if isinstance(raw_ov, Mapping):
    cand = raw_ov.get("enforcement")
    if isinstance(cand, str) and cand in VALID_PACKS_ENFORCEMENT_MODES:
      eff = cand
  ticket_enf = ticket_overrides.get(pack_id)
  if ticket_enf in VALID_PACKS_ENFORCEMENT_MODES:
    eff = ticket_enf
  return eff


def list_installed_packs(
    *,
    config: Optional[Mapping[str, Any]] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[PackListEntry, ...]:
  """Discovers and lists installed and path-configured Scar Packs with enabled status.

  Scans ``.workflow/packs/``, ``{agent_data}/packs/``, ``{plugin_root}/packs/``,
  configured ``packs.paths``, and ticket-level ``paths`` in deterministic order.
  Deduplicates by pack ID keeping the highest-precedence entry.

  Args:
    config: Optional pre-resolved workflow config dictionary or ``packs`` map.
    state_dir: Optional ``.workflow/state`` directory path.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment mapping override.

  Returns:
    Deterministic tuple of ``PackListEntry`` records sorted by pack ID.

  Raises:
    PackValidationError: If an installed or configured pack manifest is invalid.
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  if config is None:
    resolved_cfg = WorkflowConfigLoader(context=ctx, env=env).resolve_workflow_config()
    packs_cfg = _normalize_packs_config(
        resolved_cfg.get("packs"), home_dir=ctx.home_dir
    )
  elif "packs" in config and isinstance(config.get("packs"), Mapping):
    packs_cfg = _normalize_packs_config(config.get("packs"), home_dir=ctx.home_dir)
  else:
    packs_cfg = _normalize_packs_config(config, home_dir=ctx.home_dir)

  eff_state_dir: Optional[str] = None
  if state_dir is not None:
    eff_state_dir = os.fspath(state_dir)
  elif ctx.workspace_dir:
    ws_abs = safe_abspath(expand_user_path(ctx.workspace_dir, home_dir=ctx.home_dir))
    eff_state_dir = os.path.join(ws_abs, ".workflow", "state")
  ticket_spec = load_ticket_packs(eff_state_dir)

  disabled_set: Set[str] = set(packs_cfg["disabled"]) | set(ticket_spec.disabled)
  enabled_id_set: Set[str] = set(packs_cfg["enabled"]) | set(ticket_spec.enabled)
  default_enf = packs_cfg.get("enforcement") or DEFAULT_PACKS_ENFORCEMENT
  cfg_overrides = packs_cfg.get("overrides") or {}
  ticket_enf_map: Dict[str, Optional[str]] = {
      pid: ov.enforcement for pid, ov in ticket_spec.overrides
  }

  by_id: Dict[str, Tuple[DiscoveredPack, bool]] = {}

  def _add_path_entries(raw_paths: Sequence[str], source_label: str) -> None:
    for raw_path in raw_paths:
      expanded = expand_pack_path(raw_path, context=ctx)
      if not expanded:
        raise PackValidationError(
            f"Configured Scar Pack path '{raw_path}' could not be resolved."
        )
      pack_path = Path(expanded)
      if not pack_path.is_dir():
        raise PackValidationError(
            f"Configured Scar Pack path does not exist: '{raw_path}' (resolved to '{expanded}')."
        )
      manifest = load_pack_manifest(pack_path)
      if manifest.id in by_id:
        continue
      resolved_dir = str(pack_path.resolve())
      dp = DiscoveredPack(
          manifest=manifest,
          pack_dir=resolved_dir,
          manifest_path=str((pack_path / PACK_MANIFEST_FILENAME).resolve()),
          source=source_label,
      )
      by_id[manifest.id] = (dp, True)

  _add_path_entries(ticket_spec.paths, "ticket")
  _add_path_entries(packs_cfg["paths"], "path")

  for dp in discover_installed_packs(context=ctx):
    if dp.manifest.id not in by_id:
      by_id[dp.manifest.id] = (dp, False)

  entries: List[PackListEntry] = []
  for pack_id in sorted(by_id.keys()):
    dp, from_configured_path = by_id[pack_id]
    is_disabled = pack_id in disabled_set
    is_enabled = (not is_disabled) and (
        from_configured_path or (pack_id in enabled_id_set)
    )
    eff_enf = _resolve_effective_enforcement(
        pack_id, default_enf, cfg_overrides, ticket_enf_map
    )
    entries.append(
        PackListEntry(
            id=dp.manifest.id,
            name=dp.manifest.name,
            kind=dp.manifest.kind,
            version=dp.manifest.version,
            languages=dp.manifest.languages,
            license=dp.manifest.license,
            source=dp.source,
            pack_dir=dp.pack_dir,
            enabled=is_enabled,
            disabled=is_disabled,
            enforcement=eff_enf,
            applications=dp.manifest.applications,
        )
    )
  return tuple(entries)


def format_pack_list_table(entries: Sequence[PackListEntry]) -> str:
  """Formats discovered Scar Packs as a deterministic plain-text table.

  Args:
    entries: Ordered sequence of ``PackListEntry`` records.

  Returns:
    Human-readable table string (or a concise empty-state message).
  """
  if not entries:
    return "No Scar Packs found.\n"
  headers = ("ID", "KIND", "VERSION", "STATE", "ENFORCEMENT", "LANGUAGES", "SOURCE")
  rows: List[Tuple[str, ...]] = []
  for item in entries:
    if item.disabled:
      state = "disabled"
    elif item.enabled:
      state = "enabled"
    else:
      state = "available"
    rows.append((
        item.id,
        item.kind,
        item.version,
        state,
        item.enforcement,
        ",".join(item.languages),
        item.source,
    ))
  widths = [
      max(len(headers[idx]), *(len(row[idx]) for row in rows))
      for idx in range(len(headers))
  ]
  lines = [
      "  ".join(headers[idx].ljust(widths[idx]) for idx in range(len(headers))),
      "  ".join("-" * widths[idx] for idx in range(len(headers))),
  ]
  for row in rows:
    lines.append(
        "  ".join(row[idx].ljust(widths[idx]) for idx in range(len(headers)))
    )
  return "\n".join(lines) + "\n"


def _load_json_object_or_empty(
    file_path: str, *, allow_ticket_list: bool = False
) -> Dict[str, Any]:
  """Reads a JSON object file (or list-form ticket_packs.json) or returns an empty dict."""
  if not os.path.isfile(file_path):
    return {}
  try:
    with open(file_path, "r", encoding="utf-8") as fh:
      raw = fh.read().strip()
  except (OSError, UnicodeDecodeError) as exc:
    raise PackValidationError(
        f"Failed to read configuration file '{file_path}': {exc}"
    ) from exc
  if not raw:
    return {}
  try:
    parsed = json.loads(raw)
  except json.JSONDecodeError as exc:
    raise PackValidationError(
        f"Invalid JSON in configuration file '{file_path}': {exc}"
    ) from exc
  if isinstance(parsed, list) and allow_ticket_list:
    for idx, entry in enumerate(parsed):
      if not isinstance(entry, str) or not entry.strip():
        raise PackValidationError(
            f"Configuration file '{file_path}' entry [{idx}] must be a non-empty pack ID string."
        )
    return {"enabled": _dedupe_str_list(parsed)}
  if not isinstance(parsed, dict):
    raise PackValidationError(
        f"Configuration file '{file_path}' must contain a top-level JSON object."
    )
  return parsed


def _dedupe_str_list(items: Any) -> List[str]:
  """Normalizes an optional JSON string list into an ordered deduplicated list."""
  if not isinstance(items, list):
    return []
  out: List[str] = []
  seen: Set[str] = set()
  for entry in items:
    if isinstance(entry, str) and entry.strip():
      cleaned = entry.strip()
      if cleaned not in seen:
        seen.add(cleaned)
        out.append(cleaned)
  return out


def set_pack_activation(
    pack_id: str,
    *,
    enable: bool,
    scope: str = "project",
    enforcement: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
) -> Dict[str, Any]:
  """Enables or disables one Scar Pack atomically at project, global, or ticket scope.

  Updates ``.workflow/config.json`` (``project``),
  ``<agent_plugin_data>/config.json`` (``global``), or
  ``.workflow/state/ticket_packs.json`` (``ticket``) without overwriting
  unrelated configuration keys.

  Args:
    pack_id: Canonical lowercase pack ID slug.
    enable: When True, adds ``pack_id`` to ``enabled`` and removes it from
      ``disabled``. When False, removes ``pack_id`` from ``enabled`` and adds it
      to ``disabled``.
    scope: Target scope (``project``, ``global``, or ``ticket``).
    enforcement: Optional per-pack enforcement override (``strict`` or
      ``advisory``) applied when enabling.
    workspace_dir: Repository root directory (required for ``project`` scope,
      and default parent for ``ticket`` scope when ``state_dir`` is omitted).
    state_dir: Explicit ``.workflow/state`` directory for ``ticket`` scope.
    agent: Optional active agent override for ``global`` scope.
    home_dir: Optional home directory override for hermetic testing.

  Returns:
    Structured dictionary recording ``action``, ``packId``, ``scope``,
    ``enforcement``, and ``updatedFile``.

  Raises:
    PackValidationError: If ``pack_id``, ``scope``, ``enforcement``, or target
      paths are invalid or blank.
  """
  if not isinstance(pack_id, str) or not _PACK_ID_RE.fullmatch(pack_id.strip()):
    raise PackValidationError(
        f"Invalid Scar Pack ID {pack_id!r}: must match lowercase slug [a-z0-9][a-z0-9._-]*."
    )
  clean_id = pack_id.strip()

  clean_scope = str(scope or "").strip().lower()
  if clean_scope not in VALID_ACTIVATION_SCOPES:
    allowed = ", ".join(VALID_ACTIVATION_SCOPES)
    raise PackValidationError(
        f"Unsupported scope '{scope}'. Expected one of: {allowed}."
    )

  clean_enforcement: Optional[str] = None
  if enforcement is not None:
    cand_enf = str(enforcement).strip().lower()
    if cand_enf not in VALID_PACKS_ENFORCEMENT_MODES:
      allowed_enf = ", ".join(VALID_PACKS_ENFORCEMENT_MODES)
      raise PackValidationError(
          f"Unsupported enforcement '{enforcement}'. Expected one of: {allowed_enf}."
      )
    clean_enforcement = cand_enf

  if clean_scope == "global":
    profile = AgentPathRegistry(home_dir=home_dir).get_profile(agent)
    target_path = os.path.abspath(profile.global_config_path)
  elif clean_scope == "project":
    if not isinstance(workspace_dir, str) or not workspace_dir.strip():
      raise PackValidationError(
          "A non-empty workspace directory is required for scope 'project'."
      )
    ws_abs = safe_abspath(expand_user_path(workspace_dir.strip(), home_dir=home_dir))
    target_path = os.path.join(ws_abs, ".workflow", "config.json")
  else:
    if state_dir is not None:
      raw_state = os.fspath(state_dir)
      if not isinstance(raw_state, str) or not raw_state.strip():
        raise PackValidationError(
            "Explicit state directory must be a non-empty path."
        )
      eff_state = safe_abspath(expand_user_path(raw_state.strip(), home_dir=home_dir))
    else:
      if not isinstance(workspace_dir, str) or not workspace_dir.strip():
        raise PackValidationError(
            "A non-empty workspace or state directory is required for scope 'ticket'."
        )
      ws_abs = safe_abspath(expand_user_path(workspace_dir.strip(), home_dir=home_dir))
      eff_state = os.path.join(ws_abs, ".workflow", "state")
    target_path = os.path.join(eff_state, TICKET_PACKS_FILENAME)

  data = _load_json_object_or_empty(
      target_path, allow_ticket_list=(clean_scope == "ticket")
  )
  if clean_scope == "ticket":
    section = data
  else:
    raw_section = data.get("packs")
    if raw_section is None:
      section = {}
      data["packs"] = section
    elif isinstance(raw_section, dict):
      section = raw_section
    else:
      raise PackValidationError(
          f"Configuration file '{target_path}' field 'packs' must be a JSON object."
      )

  enabled_list = _dedupe_str_list(section.get("enabled"))
  disabled_list = _dedupe_str_list(section.get("disabled"))

  if enable:
    disabled_list = [pid for pid in disabled_list if pid != clean_id]
    if clean_id not in enabled_list:
      enabled_list.append(clean_id)
  else:
    enabled_list = [pid for pid in enabled_list if pid != clean_id]
    if clean_id not in disabled_list:
      disabled_list.append(clean_id)

  section["enabled"] = enabled_list
  section["disabled"] = disabled_list

  if enable and clean_enforcement is not None:
    raw_overrides = section.get("overrides")
    if raw_overrides is None:
      overrides: Dict[str, Any] = {}
      section["overrides"] = overrides
    elif isinstance(raw_overrides, dict):
      overrides = raw_overrides
    else:
      raise PackValidationError(
          f"Configuration file '{target_path}' field 'overrides' must be a JSON object."
      )
    pack_ov = overrides.get(clean_id)
    if not isinstance(pack_ov, dict):
      pack_ov = {}
      overrides[clean_id] = pack_ov
    pack_ov["enforcement"] = clean_enforcement

  serialized = json.dumps(data, indent=2) + "\n"
  atomic_write_text(
      target_path,
      serialized,
      prefix=".tmp_scar_pack_cfg_",
      suffix=".json",
  )
  return {
      "action": "enabled" if enable else "disabled",
      "packId": clean_id,
      "scope": clean_scope,
      "enforcement": clean_enforcement,
      "updatedFile": target_path,
  }


def _slugify_pack_id(raw_name: str) -> str:
  """Derives a canonical lowercase pack ID slug from a directory name."""
  lowered = re.sub(r"[^a-z0-9._-]+", "-", raw_name.strip().lower()).strip("-._")
  if not lowered:
    return "custom-pack"
  if not lowered[0].isalnum():
    lowered = "p-" + lowered
  return lowered[:64]


def _scar_token_from_pack_id(pack_id: str) -> str:
  """Builds an uppercase alphanumeric scar ID namespace token from ``pack_id``."""
  token = re.sub(r"[^A-Z0-9]+", "-", pack_id.upper()).strip("-")
  return token[:24] or "CUSTOM"


def init_pack_skeleton(
    target_dir: Union[str, os.PathLike],
    *,
    kind: str = "compliance",
    pack_id: Optional[str] = None,
    name: Optional[str] = None,
    languages: Sequence[str] = ("python",),
    applications: Sequence[str] = (),
    license_id: str = "MIT",
    force: bool = False,
) -> Dict[str, Any]:
  """Scaffolds a valid Scar Pack directory skeleton on disk.

  Creates ``pack.json``, ``scars/``, ``gates/``, and ``critic_rubric.md`` for
  all pack kinds, and creates ``rules/`` whenever ``languages`` is non-empty.
  Starter files immediately pass ``build_pack_scars()`` and
  ``validate_pack_directory()``.

  Args:
    target_dir: Destination directory path for the new Scar Pack.
    kind: Pack kind (``compliance``, ``application_mcp``, or ``domain``).
    pack_id: Optional canonical lowercase pack ID (derived from ``target_dir``
      basename when omitted).
    name: Optional human-readable pack name.
    languages: Sequence of target language identifiers (optional for
      ``application_mcp`` packs when ``applications`` is non-empty).
    applications: Optional sequence of lowercase target application slugs.
    license_id: SPDX or proprietary license identifier (default ``MIT``).
    force: When True, permits overwriting an existing ``pack.json``.

  Returns:
    Structured dictionary summarizing created files, pack ID, kind, and paths.

  Raises:
    PackValidationError: If inputs are invalid or ``pack.json`` already exists
      when ``force`` is False.
  """
  raw_dir = os.fspath(target_dir)
  if not isinstance(raw_dir, str) or not raw_dir.strip():
    raise PackValidationError("Target pack directory must be a non-empty path.")
  clean_kind = str(kind or "").strip().lower()
  if clean_kind not in VALID_PACK_KINDS:
    allowed = ", ".join(VALID_PACK_KINDS)
    raise PackValidationError(
        f"Unsupported pack kind '{kind}'. Expected one of: {allowed}."
    )
  if not isinstance(license_id, str) or not license_id.strip():
    raise PackValidationError("Field 'license' must be a non-empty string.")
  clean_license = license_id.strip()

  root = Path(os.path.abspath(os.path.expanduser(raw_dir.strip())))
  derived_id = pack_id.strip() if isinstance(pack_id, str) and pack_id.strip() else _slugify_pack_id(root.name)
  if not _PACK_ID_RE.fullmatch(derived_id):
    raise PackValidationError(
        f"Invalid Scar Pack ID '{derived_id}': must match [a-z0-9][a-z0-9._-]*."
    )
  display_name = (
      name.strip()
      if isinstance(name, str) and name.strip()
      else " ".join(part.capitalize() for part in re.split(r"[-_.]", derived_id) if part)
  )

  norm_apps: List[str] = []
  seen_apps: Set[str] = set()
  for raw_app in applications:
    if not isinstance(raw_app, str) or not raw_app.strip():
      raise PackValidationError("Each application slug must be a non-empty string.")
    slug = raw_app.strip().lower()
    if not _PACK_ID_RE.fullmatch(slug):
      raise PackValidationError(
          f"Invalid application slug '{raw_app}': must match [a-z0-9][a-z0-9._-]*."
      )
    if slug not in seen_apps:
      seen_apps.add(slug)
      norm_apps.append(slug)
  if clean_kind == "application_mcp" and not norm_apps:
    norm_apps.append(derived_id)

  norm_langs: List[str] = []
  seen_langs: Set[str] = set()
  for raw_lang in languages:
    canonical = normalize_pack_language(raw_lang)
    if canonical is None:
      raise PackValidationError(f"Unsupported pack language '{raw_lang}'.")
    if canonical not in seen_langs:
      seen_langs.add(canonical)
      norm_langs.append(canonical)
  if not norm_langs and not (clean_kind == "application_mcp" and norm_apps):
    raise PackValidationError("At least one valid pack language is required.")

  manifest_file = root / PACK_MANIFEST_FILENAME
  if manifest_file.exists() and not force:
    raise PackValidationError(
        f"Pack manifest already exists at '{manifest_file}'. Pass --force to overwrite."
    )

  primary_lang = norm_langs[0] if norm_langs else "universal"
  semgrep_lang = (
      SEMGREP_LANGUAGE_ALIASES[primary_lang][0]
      if primary_lang in SEMGREP_LANGUAGE_ALIASES
      else "generic"
  )
  scar_token = _scar_token_from_pack_id(derived_id)
  starter_scar_id = f"SCAR-PACK-{scar_token}-0001"
  today_iso = datetime.now(timezone.utc).date().isoformat()

  manifest_payload: Dict[str, Any] = {
      "id": derived_id,
      "name": display_name,
      "kind": clean_kind,
      "version": "0.1.0",
      "languages": norm_langs,
      "license": clean_license,
      "description": (
          f"Starter {clean_kind} Scar Pack for {', '.join(norm_apps)}."
          if clean_kind == "application_mcp" and norm_apps
          else f"Starter {clean_kind} Scar Pack for {', '.join(norm_langs)}."
      ),
      "criticRubric": PACK_CRITIC_RUBRIC_FILENAME,
      "waiverPolicy": {
          "allowed": True,
          "requireRationale": True,
          "requireApprover": True,
          "maxDurationDays": 90,
          "nonWaivableRules": [],
      },
      "watchlist": {
          "upstream_repos": [],
          "upstream_docs": [],
          "tested_versions": {},
          "last_verified_at": today_iso,
          "review_cadence_days": 90,
          "smoke_probes": [],
      },
  }
  if norm_apps:
    manifest_payload["applications"] = norm_apps
  if norm_langs:
    manifest_payload["rulesDir"] = PACK_RULES_DIRNAME
  starter_gate: Dict[str, Any] = {
      "id": "starter-gate",
      "command": ["python3", "{script}"],
      "script": "gates/check_pack_gate.py",
      "description": "Deterministic starter gate verifying pack hook wiring.",
      "timeoutSeconds": 30,
  }
  if norm_langs:
    starter_gate["languages"] = norm_langs
  manifest_payload["gates"] = [starter_gate]

  rule_yaml = (
      "rules:\n"
      f"  - id: {derived_id}-starter-placeholder\n"
      f"    languages: [{semgrep_lang}]\n"
      "    severity: WARNING\n"
      '    message: "Replace this starter rule with a domain Semgrep check."\n'
      '    pattern-regex: "MAKEFLOW_PACK_STARTER_PLACEHOLDER_NEVER_MATCH"\n'
      "    metadata:\n"
      f"      license: {clean_license}\n"
      f"      scar_id: {starter_scar_id}\n"
  )

  scar_languages = norm_langs if norm_langs else ["universal"]
  scar_record: Dict[str, Any] = {
      "id": starter_scar_id,
      "original_id": None,
      "title": (
          f"Checkpoint Project State Before Live MCP Edits in {display_name}"
          if clean_kind == "application_mcp"
          else f"Starter Engineering Invariant for {display_name}"
      ),
      "category": "TOOL" if clean_kind == "application_mcp" else "ARCH",
      "languages": scar_languages,
      "frameworks": ["mcp"] if clean_kind == "application_mcp" else [],
      "diagnostic_codes": [],
      "mf_targets": [15, 20, 30, 40],
      "workflow_phases": [
          "Target 15: archaeology",
          "Target 20: plan",
          "Target 30: tdd",
          "Target 40: review",
      ],
      "ss_targets": [
          "Target 15: archaeology",
          "Target 20: plan",
          "Target 30: tdd",
          "Target 40: review",
      ],
      "applies_when": (
          f"Driving {', '.join(norm_apps)} over MCP"
          if clean_kind == "application_mcp"
          else f"Authoring or reviewing {primary_lang} modules governed by {display_name}"
      ),
      "wound": (
          "Unchecked MCP mutations overwrote primary project state before visual verification."
          if clean_kind == "application_mcp"
          else "Unchecked domain invariants allow silent contract regressions into production builds."
      ),
      "trap": (
          "Agents execute live application commands without creating a backup checkpoint first."
          if clean_kind == "application_mcp"
          else "Teams assume general linters enforce project-specific architecture rules automatically."
      ),
      "circuit_breaker": "",
      "reflex": (
          "Save a backup checkpoint copy before mutating project files and inspect visual output after edits."
          if clean_kind == "application_mcp"
          else "Codify every recurring domain invariant as an automated rule, gate, or scar check."
      ),
      "socratic_probe": (
          "Did you save a backup checkpoint before mutating project state and inspect rendered output visually?"
          if clean_kind == "application_mcp"
          else "Does this change enforce every active invariant declared by this Scar Pack?"
      ),
      "keywords": [
          f"{derived_id} starter invariant",
          f"{norm_apps[0]} mcp checkpoint" if clean_kind == "application_mcp" and norm_apps else f"{primary_lang} compliance pack check",
      ],
      "license": clean_license,
      "reference_source": f"Scar Pack {derived_id}",
      "reference_url": None,
      "lifecycle": "active",
      "enforced_by": None,
      "active": 1,
      "vetted": 1,
  }
  if norm_apps:
    scar_record["applications"] = norm_apps

  gate_script = (
      '"""Deterministic starter custom gate script for Scar Pack scaffolding."""\n\n'
      "import os\n"
      "import sys\n\n\n"
      "def main() -> int:\n"
      '  """Validates matched ticket files and returns 0 when compliant."""\n'
      '  matched = [line for line in os.environ.get("MAKEFLOW_PACK_MATCHED_FILES", "").splitlines() if line.strip()]\n'
      "  if not matched:\n"
      "    return 0\n"
      "  return 0\n\n\n"
      'if __name__ == "__main__":\n'
      "  sys.exit(main())\n"
  )

  if clean_kind == "application_mcp":
    rubric_md = (
        f"# Target 40 Critic Rubric: {display_name}\n\n"
        f"Apply this checklist alongside the Six Pillars manual whenever `{derived_id}` is active.\n\n"
        "1. Confirm mutating MCP operations run against a checkpointed or disposable project copy.\n"
        "2. Verify scene, document, or state queries remain targeted and bounded.\n"
        "3. Confirm visual viewport renders or exported artifacts were inspected with `read_file`.\n"
        "4. Verify version-pinned API calls match `watchlist.tested_versions`.\n"
    )
  else:
    rubric_md = (
        f"# Target 40 Critic Rubric: {display_name}\n\n"
        f"Apply this checklist alongside the Six Pillars manual whenever `{derived_id}` is active.\n\n"
        "1. Verify every changed file honors pack Semgrep rules and custom gates.\n"
        "2. Confirm every strict-mode waiver records a human approver and valid rationale.\n"
        "3. Check boundary error handling and resource limits on every modified public seam.\n"
    )

  created_files = [
      str(manifest_file),
      str(root / PACK_SCARS_DIRNAME / f"{starter_scar_id}.json"),
      str(root / "gates" / "check_pack_gate.py"),
      str(root / PACK_CRITIC_RUBRIC_FILENAME),
  ]
  if norm_langs:
    created_files.append(str(root / PACK_RULES_DIRNAME / primary_lang / "starter-rule.yaml"))

  atomic_write_text(
      str(manifest_file),
      json.dumps(manifest_payload, indent=2) + "\n",
      prefix=".tmp_pack_init_",
      suffix=".json",
  )
  if norm_langs:
    atomic_write_text(
        str(root / PACK_RULES_DIRNAME / primary_lang / "starter-rule.yaml"),
        rule_yaml,
        prefix=".tmp_pack_rule_",
        suffix=".yaml",
    )
  atomic_write_text(
      str(root / PACK_SCARS_DIRNAME / f"{starter_scar_id}.json"),
      json.dumps(scar_record, indent=2) + "\n",
      prefix=".tmp_pack_scar_",
      suffix=".json",
  )
  atomic_write_text(
      str(root / "gates" / "check_pack_gate.py"),
      gate_script,
      prefix=".tmp_pack_gate_",
      suffix=".py",
  )
  atomic_write_text(
      str(root / PACK_CRITIC_RUBRIC_FILENAME),
      rubric_md,
      prefix=".tmp_pack_rubric_",
      suffix=".md",
  )

  return {
      "id": derived_id,
      "name": display_name,
      "kind": clean_kind,
      "languages": norm_langs,
      "applications": norm_apps,
      "packDir": str(root),
      "createdFiles": created_files,
  }


def build_pack_scars(pack_dir: Union[str, os.PathLike]) -> Dict[str, Any]:
  """Compiles ``<pack_dir>/scars/*.json`` into ``<pack_dir>/scars_registry.db``.

  Reuses ``lib.scars.builder.build_scars_db(..., pack_mode=True)`` so compiled
  pack SQLite registries share exact schema, FTS5 indexing, and parity checks.

  Args:
    pack_dir: Path to the Scar Pack root directory.

  Returns:
    Structured dictionary summarizing compiled scar counts and database path.

  Raises:
    PackValidationError: If ``pack.json`` or scar JSON validation fails.
  """
  raw_dir = os.fspath(pack_dir)
  if not isinstance(raw_dir, str) or not raw_dir.strip():
    raise PackValidationError("Pack directory must be a non-empty path.")
  root = Path(os.path.abspath(os.path.expanduser(raw_dir.strip())))
  manifest = load_pack_manifest(root)

  scars_dir = root / PACK_SCARS_DIRNAME
  db_path = root / PACK_SCARS_DB_FILENAME
  try:
    result: ScarBuildResult = build_scars_db(
        str(db_path),
        str(scars_dir),
        pack_mode=True,
    )
  except (ValueError, OSError) as exc:
    raise PackValidationError(
        f"Failed to compile scars for pack '{manifest.id}': {exc}"
    ) from exc

  return {
      "id": manifest.id,
      "packDir": str(root),
      "scarsDir": result.scars_dir,
      "dbPath": result.db_path,
      "upsertedCount": result.upserted_count,
      "prunedIds": list(result.pruned_ids),
      "totalScars": result.total_scars,
      "dbSizeBytes": result.db_size_bytes,
  }


@dataclass(frozen=True)
class PackValidationReport:
  """Immutable result of validating one Scar Pack directory.

  Attributes:
    ok: True when every check passed with zero errors.
    pack_id: Validated pack ID when ``pack.json`` parsed, else empty string.
    pack_dir: Resolved absolute directory path of the validated pack.
    checks: Tuple of ``(check_name, status)`` pairs.
    errors: Tuple of blocking validation error strings.
    warnings: Tuple of non-blocking warning strings (for example skipped
      Semgrep compilation when ``semgrep`` is absent).
  """

  ok: bool
  pack_id: str
  pack_dir: str
  checks: Tuple[Tuple[str, str], ...]
  errors: Tuple[str, ...]
  warnings: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this validation report to a JSON-ready dictionary.

    Returns:
      Dictionary with ``ok``, ``id``, ``packDir``, ``checks``, ``errors``,
      and ``warnings``.
    """
    return {
        "ok": self.ok,
        "id": self.pack_id,
        "packDir": self.pack_dir,
        "checks": {name: status for name, status in self.checks},
        "errors": list(self.errors),
        "warnings": list(self.warnings),
    }


def validate_pack_directory(
    pack_dir: Union[str, os.PathLike],
    *,
    repo_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    run_semgrep: bool = True,
) -> PackValidationReport:
  """Validates ``pack.json``, watchlist, Semgrep rules, scar JSON, gates, and SQLite parity.

  Args:
    pack_dir: Path to the Scar Pack root directory.
    repo_root: Optional repository root checked for ``.venv/bin/semgrep``.
    env: Optional environment mapping override for offline Semgrep checks.
    run_semgrep: When True (default), compiles pack rules offline via
      ``validate_rules_with_semgrep`` when ``semgrep`` is available.

  Returns:
    Immutable ``PackValidationReport`` detailing per-check statuses, errors,
    and warnings.
  """
  raw_dir = os.fspath(pack_dir)
  if not isinstance(raw_dir, str) or not raw_dir.strip():
    return _validation_error_report(
        pack_dir="",
        error="Pack directory must be a non-empty path.",
    )
  abs_dir = os.path.abspath(os.path.expanduser(raw_dir.strip()))
  checks: List[Tuple[str, str]] = []
  errors: List[str] = []
  warnings: List[str] = []

  manifest: Optional[PackManifest] = None
  try:
    manifest = load_pack_manifest(abs_dir)
    checks.append(("manifest", "PASSED"))
    checks.append(("watchlist", "PASSED" if manifest.watchlist is not None else "ABSENT"))
    checks.append(("gates", "PASSED" if manifest.gates else "ABSENT"))
  except PackValidationError as exc:
    checks.append(("manifest", "FAILED"))
    errors.extend(exc.errors)
    return PackValidationReport(
        ok=False,
        pack_id="",
        pack_dir=abs_dir,
        checks=tuple(checks),
        errors=tuple(errors),
        warnings=tuple(warnings),
    )

  # Validate Semgrep YAML rules
  dp = DiscoveredPack(
      manifest=manifest,
      pack_dir=abs_dir,
      manifest_path=os.path.join(abs_dir, PACK_MANIFEST_FILENAME),
      source="path",
  )
  rules_dir = resolve_pack_rules_dir(dp)
  if rules_dir:
    rule_files = discover_semgrep_rule_files(rules_dir, exclude_dirs=PACK_NON_RULE_DIRS)
    if not rule_files:
      checks.append(("semgrep_rules", "EMPTY"))
    else:
      yaml_res = validate_pack_semgrep_rules(rules_dir, allow_empty=True)
      if yaml_res.skipped:
        warnings.append(yaml_res.skipped_reason)
        checks.append(("semgrep_rules", "SKIPPED_NO_YAML_PARSER"))
      elif not yaml_res.ok:
        errors.extend(yaml_res.errors)
        checks.append(("semgrep_rules", "FAILED"))
      elif run_semgrep:
        from lib.guards.semgrep_guard import validate_rules_with_semgrep

        sg_status, sg_errs = validate_rules_with_semgrep(
            rules_dir,
            repo_root=repo_root,
            env=env,
            exclude_non_rule_dirs=True,
        )
        if sg_status == "ERROR":
          errors.extend(sg_errs)
          checks.append(("semgrep_rules", "FAILED"))
        elif sg_status == "SKIPPED_MISSING_SEMGREP":
          warnings.append(
              "Semgrep CLI not installed; verified YAML structure without offline compilation."
          )
          checks.append(("semgrep_rules", "PASSED_YAML_ONLY"))
        else:
          checks.append(("semgrep_rules", "PASSED"))
      else:
        checks.append(("semgrep_rules", "PASSED_YAML_ONLY"))
  else:
    checks.append(("semgrep_rules", "ABSENT"))

  # Validate scar JSON records via ScarCandidateValidator + builder rules
  scars_dir = os.path.join(abs_dir, PACK_SCARS_DIRNAME)
  has_scar_json = False
  if os.path.isdir(scars_dir):
    json_files = [
        fname
        for _, _, files in os.walk(scars_dir)
        for fname in files
        if fname.endswith(".json")
    ]
    has_scar_json = bool(json_files)
  loaded_scars: List[Tuple[str, Dict[str, Any]]] = []
  scar_errors: List[str] = []
  if has_scar_json:
    loaded_scars, scar_errors = load_scar_json_files(scars_dir, pack_mode=True)
    if scar_errors:
      errors.extend(scar_errors)
      checks.append(("scars_json", "FAILED"))
    else:
      checks.append(("scars_json", "PASSED"))
  else:
    checks.append(("scars_json", "ABSENT"))

  # Validate declarative toolGuards <-> scar JSON bidirectional linkage
  if scar_errors:
    checks.append(
        ("tool_guards", "FAILED" if manifest.tool_guards else "ABSENT")
    )
  else:
    tg_status, tg_errors = validate_pack_tool_guard_scar_linkage(
        manifest.id,
        manifest.tool_guards,
        [rec for _scar_path, rec in loaded_scars],
    )
    if tg_errors:
      errors.extend(tg_errors)
    checks.append(("tool_guards", tg_status))

  # Validate JSON-to-SQLite parity
  try:
    parity_report = validate_pack_scars_parity(abs_dir, pack_id=manifest.id)
    checks.append(("scars_parity", "PASSED" if parity_report is not None else "ABSENT"))
  except PackValidationError as exc:
    errors.extend(exc.errors)
    checks.append(("scars_parity", "FAILED"))

  return PackValidationReport(
      ok=(len(errors) == 0),
      pack_id=manifest.id,
      pack_dir=abs_dir,
      checks=tuple(checks),
      errors=tuple(errors),
      warnings=tuple(warnings),
  )


def _validation_error_report(*, pack_dir: str, error: str) -> PackValidationReport:
  """Constructs a failed ``PackValidationReport`` for a top-level argument error."""
  return PackValidationReport(
      ok=False,
      pack_id="",
      pack_dir=pack_dir,
      checks=(("manifest", "FAILED"),),
      errors=(error,),
      warnings=(),
  )


def format_validation_report(report: PackValidationReport) -> str:
  """Formats a ``PackValidationReport`` as concise human-readable text.

  Args:
    report: Completed ``PackValidationReport`` instance.

  Returns:
    Multi-line human-readable report string.
  """
  status = "PASSED" if report.ok else "FAILED"
  label = report.pack_id or report.pack_dir
  lines = [f"Pack validation {status}: {label} ({report.pack_dir})"]
  for check_name, check_status in report.checks:
    lines.append(f"  - {check_name}: {check_status}")
  for warning in report.warnings:
    lines.append(f"  [WARN] {warning}")
  for err in report.errors:
    lines.append(f"  [ERROR] {err}")
  return "\n".join(lines) + "\n"


def canonical_polyglot_languages() -> Tuple[str, ...]:
  """Returns sorted unique canonical languages from ``lib/reference_manuals.py``.

  Maps each distinct polyglot reference manual in
  ``POLYGLOT_GUIDE_BY_LANGUAGE`` to one canonical language key so aliases
  (such as ``py``/``python`` or ``c++``/``cpp``) do not create duplicate rows.

  Returns:
    Sorted tuple of canonical lowercase language identifiers.
  """
  by_guide: Dict[str, List[str]] = {}
  for lang_key, guide_path in POLYGLOT_GUIDE_BY_LANGUAGE.items():
    by_guide.setdefault(guide_path, []).append(lang_key)

  canonical_keys: List[str] = []
  for _guide, keys in by_guide.items():
    exact = [
        k for k in sorted(keys) if PACK_LANGUAGE_ALIASES.get(k, k) == k
    ]
    chosen = exact[0] if exact else sorted(keys, key=lambda s: (-len(s), s))[0]
    canonical_keys.append(chosen)
  return tuple(sorted(set(canonical_keys)))


def _pack_rule_covered_languages(
    dp: DiscoveredPack,
    all_langs: Sequence[str],
) -> Set[str]:
  """Computes canonical languages covered by Semgrep YAML rules in ``dp``."""
  rules_dir = resolve_pack_rules_dir(dp)
  if not rules_dir:
    return set()
  rule_files = discover_semgrep_rule_files(rules_dir, exclude_dirs=PACK_NON_RULE_DIRS)
  if not rule_files:
    return set()

  declared: Set[str] = set()
  has_generic = False
  for rf in rule_files:
    raw_langs = extract_rule_file_languages(rf)
    if not raw_langs:
      continue
    for tok in raw_langs:
      cleaned = str(tok).strip().lower()
      if cleaned in GENERIC_SEMGREP_LANGUAGES:
        has_generic = True
      else:
        canonical = EXTERNAL_LANGUAGE_DIR_ALIASES.get(cleaned, cleaned)
        declared.add(cleaned)
        declared.add(canonical)

  pack_langs = set(dp.manifest.languages)
  covered: Set[str] = set()
  for lang in all_langs:
    if has_generic and ("universal" in pack_langs or lang in pack_langs):
      covered.add(lang)
      continue
    aliases = set(SEMGREP_LANGUAGE_ALIASES.get(lang, (lang,))) | {lang}
    if declared & aliases:
      covered.add(lang)
  return covered


def _pack_gate_covered_languages(
    dp: DiscoveredPack,
    all_langs: Sequence[str],
) -> Set[str]:
  """Computes canonical languages covered by custom ``gates`` in ``dp``."""
  if not dp.manifest.gates:
    return set()
  pack_langs = set(dp.manifest.languages)
  covered: Set[str] = set()
  for gate in dp.manifest.gates:
    if not gate.languages:
      if "universal" in pack_langs:
        covered.update(all_langs)
      else:
        covered.update(lang for lang in all_langs if lang in pack_langs)
    elif "universal" in gate.languages:
      covered.update(all_langs)
    else:
      gate_set = set(gate.languages)
      covered.update(lang for lang in all_langs if lang in gate_set)
  return covered


def _pack_scar_covered_languages(
    dp: DiscoveredPack,
    all_langs: Sequence[str],
) -> Set[str]:
  """Computes canonical languages covered by ``scars/`` JSON or ``scars_registry.db``."""
  scars_dir = os.path.join(dp.pack_dir, PACK_SCARS_DIRNAME)
  db_path = resolve_pack_scars_db_path(dp.pack_dir)
  scar_langs: Set[str] = set()

  if os.path.isdir(scars_dir):
    loaded, _errors = load_scar_json_files(scars_dir, pack_mode=True)
    for _rel, rec in loaded:
      for raw_lang in rec.get("languages") or ():
        canonical = normalize_pack_language(str(raw_lang))
        if canonical:
          scar_langs.add(canonical)
  elif db_path:
    scar_langs.update(dp.manifest.languages)

  if not scar_langs:
    return set()
  if "universal" in scar_langs:
    return set(all_langs)
  return {lang for lang in all_langs if lang in scar_langs}


def _pack_rubric_covered_languages(
    dp: DiscoveredPack,
    all_langs: Sequence[str],
) -> Set[str]:
  """Computes canonical languages covered by ``critic_rubric.md`` in ``dp``."""
  if not resolve_pack_critic_rubric_path(dp):
    return set()
  pack_langs = set(dp.manifest.languages)
  if "universal" in pack_langs:
    return set(all_langs)
  return {lang for lang in all_langs if lang in pack_langs}


def compute_pack_coverage(
    *,
    extra_pack_dirs: Sequence[Union[str, os.PathLike]] = (),
    config: Optional[Mapping[str, Any]] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
  """Builds a deterministic Language x Pack enforcement coverage matrix.

  Cross-references ``canonical_polyglot_languages()`` from
  ``lib/reference_manuals.py`` against installed, configured, and explicitly
  supplied packs across four enforcement layers: Semgrep ``rules``, custom
  ``gates``, compiled/source ``scars``, and Target 40 ``criticRubric``.

  Args:
    extra_pack_dirs: Optional additional pack directories to include.
    config: Optional pre-resolved workflow config dictionary.
    state_dir: Optional ``.workflow/state`` directory path.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment mapping override.

  Returns:
    Structured dictionary with ``languages``, ``packs``, and ``matrix`` rows.
  """
  listed = list_installed_packs(
      config=config,
      state_dir=state_dir,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
      context=context,
      env=env,
  )

  packs_by_id: Dict[str, DiscoveredPack] = {}
  for entry in listed:
    manifest = load_pack_manifest(entry.pack_dir)
    packs_by_id[entry.id] = DiscoveredPack(
        manifest=manifest,
        pack_dir=entry.pack_dir,
        manifest_path=os.path.join(entry.pack_dir, PACK_MANIFEST_FILENAME),
        source=entry.source,
        enforcement=entry.enforcement,
    )

  for raw_dir in extra_pack_dirs:
    abs_dir = os.path.abspath(os.path.expanduser(os.fspath(raw_dir)))
    manifest = load_pack_manifest(abs_dir)
    if manifest.id not in packs_by_id:
      packs_by_id[manifest.id] = DiscoveredPack(
          manifest=manifest,
          pack_dir=abs_dir,
          manifest_path=os.path.join(abs_dir, PACK_MANIFEST_FILENAME),
          source="path",
      )

  all_langs = canonical_polyglot_languages()
  pack_ids = sorted(packs_by_id.keys())

  coverage_by_pack: Dict[str, Dict[str, Set[str]]] = {}
  for pid in pack_ids:
    dp = packs_by_id[pid]
    coverage_by_pack[pid] = {
        "rules": _pack_rule_covered_languages(dp, all_langs),
        "gates": _pack_gate_covered_languages(dp, all_langs),
        "scars": _pack_scar_covered_languages(dp, all_langs),
        "criticRubric": _pack_rubric_covered_languages(dp, all_langs),
    }

  matrix_rows: List[Dict[str, Any]] = []
  for lang in all_langs:
    pack_cells: Dict[str, Dict[str, bool]] = {}
    for pid in pack_ids:
      cov = coverage_by_pack[pid]
      pack_cells[pid] = {
          "rules": lang in cov["rules"],
          "gates": lang in cov["gates"],
          "scars": lang in cov["scars"],
          "criticRubric": lang in cov["criticRubric"],
      }
    matrix_rows.append({"language": lang, "packs": pack_cells})

  return {
      "languages": list(all_langs),
      "packs": pack_ids,
      "matrix": matrix_rows,
  }


def format_coverage_matrix(coverage: Mapping[str, Any]) -> str:
  """Formats a ``compute_pack_coverage()`` matrix as a plain-text table.

  Cell codes: ``R`` = Semgrep rules, ``G`` = custom gates, ``S`` = scars,
  ``C`` = critic rubric, ``-`` = uncovered.

  Args:
    coverage: Coverage dictionary produced by ``compute_pack_coverage()``.

  Returns:
    Deterministic formatted text matrix string.
  """
  pack_ids: List[str] = list(coverage.get("packs") or [])
  rows_data: List[Mapping[str, Any]] = list(coverage.get("matrix") or [])
  if not pack_ids:
    return "No Scar Packs found for coverage matrix.\n"

  headers = ["LANGUAGE", *pack_ids]
  table_rows: List[List[str]] = []
  for row in rows_data:
    lang = str(row["language"])
    packs_map = row["packs"]
    cells = [lang]
    for pid in pack_ids:
      cell = packs_map[pid]
      flags: List[str] = []
      if cell["rules"]:
        flags.append("R")
      if cell["gates"]:
        flags.append("G")
      if cell["scars"]:
        flags.append("S")
      if cell["criticRubric"]:
        flags.append("C")
      cells.append(",".join(flags) if flags else "-")
    table_rows.append(cells)

  widths = [
      max(len(headers[idx]), *(len(r[idx]) for r in table_rows))
      for idx in range(len(headers))
  ]
  lines = [
      "Legend: R=Semgrep rules, G=custom gates, S=scars, C=critic_rubric.md",
      "  ".join(headers[idx].ljust(widths[idx]) for idx in range(len(headers))),
      "  ".join("-" * widths[idx] for idx in range(len(headers))),
  ]
  for row in table_rows:
    lines.append(
        "  ".join(row[idx].ljust(widths[idx]) for idx in range(len(headers)))
    )
  return "\n".join(lines) + "\n"


def resolve_pack_directory(
    pack_ref: str,
    *,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
) -> Tuple[PackManifest, str]:
  """Resolves a Scar Pack ID or filesystem directory to a validated manifest and path.

  Accepts either an explicit pack directory path containing ``pack.json`` or a
  canonical lowercase pack ID discovered across ``.workflow/packs/``,
  ``{agent_data}/packs/``, ``{plugin_root}/packs/``, and configured
  ``packs.paths`` entries.

  Args:
    pack_ref: Canonical pack ID slug or path to a Scar Pack root directory.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.

  Returns:
    Tuple of ``(PackManifest, resolved_pack_dir)``.

  Raises:
    PackValidationError: If ``pack_ref`` is blank, invalid, or cannot be found.
  """
  if not isinstance(pack_ref, str) or not pack_ref.strip():
    raise PackValidationError(
        "Scar Pack reference must be a non-empty pack ID or directory path."
    )
  if "\x00" in pack_ref or "\n" in pack_ref or "\r" in pack_ref:
    raise PackValidationError(
        "Scar Pack reference must be a single line without control characters."
    )
  cleaned = pack_ref.strip()
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )

  # Direct filesystem directory containing pack.json takes precedence when it exists.
  expanded_direct = expand_pack_path(cleaned, context=ctx)
  if expanded_direct:
    direct_path = Path(expanded_direct)
    if direct_path.is_dir() and (direct_path / PACK_MANIFEST_FILENAME).is_file():
      manifest = load_pack_manifest(direct_path)
      return manifest, str(direct_path.resolve())

  if os.path.sep in cleaned or (os.path.altsep and os.path.altsep in cleaned):
    raise PackValidationError(
        f"Scar Pack directory '{cleaned}' does not exist or lacks '{PACK_MANIFEST_FILENAME}'."
    )

  roots = _discovery_roots(ctx)
  try:
    manifest, resolved_dir, _ = _resolve_pack_by_id(cleaned, roots)
    return manifest, resolved_dir
  except PackValidationError:
    pass

  # Fallback: search configured packs.paths across project/global configs.
  cfg = WorkflowConfigLoader(context=ctx).resolve_workflow_config()
  raw_paths = (cfg.get("packs") or {}).get("paths") or []
  for raw_p in raw_paths:
    if not isinstance(raw_p, str) or not raw_p.strip():
      continue
    expanded = expand_pack_path(raw_p, context=ctx)
    if not expanded:
      continue
    cand = Path(expanded)
    if not cand.is_dir() or not (cand / PACK_MANIFEST_FILENAME).is_file():
      continue
    try:
      manifest = load_pack_manifest(cand)
    except PackValidationError:
      continue
    if manifest.id == cleaned:
      return manifest, str(cand.resolve())

  searched = ", ".join(str(r) for _, r in roots)
  raise PackValidationError(
      f"Unknown Scar Pack '{cleaned}': not found in discovery roots ({searched}) "
      "or configured packs.paths."
  )


def automate_pack_scar(
    pack_dir: Union[str, os.PathLike],
    scar_id: str,
    enforced_by: str,
    *,
    lifecycle: str = LIFECYCLE_AUTOMATED,
) -> Dict[str, Any]:
  """Graduates one Scar Pack scar by editing source JSON and running ``build_pack_scars()``.

  Updates ``<pack_dir>/scars/<SCAR-ID>.json`` atomically and recompiles
  ``<pack_dir>/scars_registry.db`` without mutating SQLite directly. Rolls back
  the source JSON file atomically if compilation fails.

  Args:
    pack_dir: Path to the Scar Pack root directory.
    scar_id: Canonical pack scar identifier to graduate.
    enforced_by: Deterministic enforcement reference (for example
      ``semgrep:rules/<lang>/<id>.yaml``, ``gate:<gate-id>``, or
      ``tool-guard:<pack-id>:<rule-id>``).
    lifecycle: Target enforced lifecycle (``automated`` or ``hybrid``).

  Returns:
    Dictionary summarizing the updated JSON path, compiled database path,
    pack ID, lifecycle, ``enforcedBy``, total scars, and ``dbSizeBytes``.

  Raises:
    PackValidationError: If the pack, scar ID, lifecycle, or rebuild fails.
  """
  raw_dir = os.fspath(pack_dir)
  if not isinstance(raw_dir, str) or not raw_dir.strip():
    raise PackValidationError("Pack directory must be a non-empty path.")
  root = Path(os.path.abspath(os.path.expanduser(raw_dir.strip())))
  manifest = load_pack_manifest(root)

  if not isinstance(scar_id, str) or not scar_id.strip():
    raise PackValidationError("Scar ID must be a non-empty string.")
  norm_id = scar_id.strip().upper()
  norm_lifecycle = normalize_lifecycle(lifecycle)
  enf_errors = validate_lifecycle_enforcement(
      norm_lifecycle, enforced_by, scar_id=norm_id
  )
  if enf_errors:
    raise PackValidationError("; ".join(enf_errors))
  norm_enforced = normalize_enforced_by(enforced_by)

  scars_dir = root / PACK_SCARS_DIRNAME
  if not scars_dir.is_dir():
    raise PackValidationError(
        f"Scar Pack '{manifest.id}' has no '{PACK_SCARS_DIRNAME}/' directory at '{scars_dir}'."
    )
  loaded, load_errs = load_scar_json_files(str(scars_dir), pack_mode=True)
  if load_errs:
    raise PackValidationError("; ".join(load_errs))

  matched_rel: Optional[str] = None
  matched_rec: Optional[Dict[str, Any]] = None
  for rel_path, rec in loaded:
    if str(rec.get("id") or "").strip().upper() == norm_id:
      matched_rel = rel_path
      matched_rec = dict(rec)
      break
  if matched_rel is None or matched_rec is None:
    raise PackValidationError(
        f"Scar '{norm_id}' not found in pack '{manifest.id}' under '{scars_dir}'."
    )

  scar_json_abs = os.path.abspath(os.path.join(str(scars_dir), matched_rel))
  updated = dict(matched_rec)
  updated["lifecycle"] = norm_lifecycle
  updated["enforced_by"] = norm_enforced
  updated["vetted"] = 1
  canonical = format_canonical_scar_json(updated)
  val_errs = validate_scar_json_record(
      canonical, file_path=matched_rel, pack_mode=True
  )
  if val_errs:
    raise PackValidationError("; ".join(val_errs))

  with open(scar_json_abs, "rb") as orig_fh:
    orig_bytes = orig_fh.read()

  try:
    atomic_write_json(scar_json_abs, canonical)
    build_res = build_pack_scars(root)
  except Exception:
    try:
      atomic_write_text(
          scar_json_abs,
          orig_bytes.decode("utf-8"),
          prefix=".tmp_pack_scar_rb_",
          suffix=".json",
      )
    except OSError:
      pass
    raise

  return {
      "id": canonical["id"],
      "packId": manifest.id,
      "packDir": str(root),
      "scarJsonPath": scar_json_abs,
      "dbPath": build_res["dbPath"],
      "lifecycle": norm_lifecycle,
      "enforcedBy": norm_enforced,
      "totalScars": build_res["totalScars"],
      "dbSizeBytes": build_res["dbSizeBytes"],
  }


def evaluate_pack_automation_candidates(
    pack_dir: Union[str, os.PathLike],
    *,
    threshold: Optional[int] = None,
    min_cited: int = 0,
    sort_by: str = "exposed",
    telemetry_db: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
) -> Dict[str, Any]:
  """Ranks non-enforced active scars inside one Scar Pack against ``scar_telemetry.db``.

  Joins cumulative exposure, citation, trigger, and soak telemetry from
  ``scar_telemetry.db`` strictly against the scar IDs compiled in
  ``<pack_dir>/scars_registry.db`` read-only.

  Args:
    pack_dir: Path to the Scar Pack root directory.
    threshold: Optional positive integer exposure threshold override.
    min_cited: Non-negative minimum ``N_cited`` filter (default ``0``).
    sort_by: Ranking sort key (``exposed``, ``cited``, or ``regressions``).
    telemetry_db: Optional explicit ``scar_telemetry.db`` file path.
    workspace_dir: Optional repository root directory for config defaults.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.

  Returns:
    Dictionary containing pack metadata, telemetry path, and
    ``AutomationEvaluationReport.to_dict()`` fields.

  Raises:
    PackValidationError: If ``pack_dir`` is invalid or lacks a compiled
      ``scars_registry.db``.
    ValueError: If ``threshold``, ``min_cited``, or ``sort_by`` is invalid.
  """
  from lib.scars.automation import (
      SessionAutomationEvaluator,
      resolve_automation_exposure_threshold,
  )
  from lib.scars.sanitizer import _read_pack_db_scar_ids_readonly
  from lib.scars.telemetry import ScarTelemetryStore, resolve_telemetry_db_path

  raw_dir = os.fspath(pack_dir)
  if not isinstance(raw_dir, str) or not raw_dir.strip():
    raise PackValidationError("Pack directory must be a non-empty path.")
  root = Path(os.path.abspath(os.path.expanduser(raw_dir.strip())))
  manifest = load_pack_manifest(root)

  db_path = root / PACK_SCARS_DB_FILENAME
  if not db_path.is_file():
    raise PackValidationError(
        f"Compiled pack database not found at '{db_path}'. "
        f"Run 'python3 scripts/scar_pack.py build {root}' first."
    )

  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  cfg = WorkflowConfigLoader(context=ctx).resolve_workflow_config()
  eff_threshold = resolve_automation_exposure_threshold(cfg, override=threshold)
  telemetry_path = resolve_telemetry_db_path(
      telemetry_db=telemetry_db,
      agent=ctx.agent,
      home_dir=ctx.home_dir,
  )
  pack_scar_ids = sorted(_read_pack_db_scar_ids_readonly(str(db_path)))
  telemetry_metrics = (
      ScarTelemetryStore(
          telemetry_path, plugin_root=ctx.plugin_root
      ).get_scar_exposure_metrics(scar_ids=pack_scar_ids, tier="all")
      if pack_scar_ids
      else {}
  )
  evaluator = SessionAutomationEvaluator(
      threshold=eff_threshold,
      db_paths=[str(db_path)],
      pack_databases=[str(db_path)],
      plugin_root=ctx.plugin_root,
      telemetry_metrics=telemetry_metrics,
  )
  report = evaluator.evaluate_global(
      tier="all",
      min_cited=min_cited,
      sort_by=sort_by,
  )
  payload = report.to_dict()
  payload.update({
      "packId": manifest.id,
      "packName": manifest.name,
      "packDir": str(root),
      "packDbPath": str(db_path),
      "telemetryDbPath": telemetry_path,
      "totalPackScars": len(pack_scar_ids),
      "minCited": min_cited,
      "sortBy": sort_by,
  })
  return payload


def format_pack_automation_candidates(result: Mapping[str, Any]) -> str:
  """Formats an ``evaluate_pack_automation_candidates()`` payload as plain text.

  Args:
    result: Dictionary returned by ``evaluate_pack_automation_candidates()``.

  Returns:
    Human-readable multi-line plain-text summary of ranked pack candidates.
  """
  pack_id = str(result.get("packId") or "")
  pack_dir = str(result.get("packDir") or "")
  telemetry_db = str(result.get("telemetryDbPath") or "")
  threshold = int(result.get("automationExposureThreshold") or 3)
  min_cited = int(result.get("minCited") or 0)
  sort_by = str(result.get("sortBy") or "exposed")
  candidates = list(result.get("automationCandidates") or [])

  lines: List[str] = [
      (
          f"Pack Automation Candidates for '{pack_id}' "
          f"({len(candidates)} matched; threshold={threshold}, "
          f"min_cited={min_cited}, sort={sort_by})"
      ),
      f"Pack Dir: {pack_dir}",
  ]
  if telemetry_db:
    lines.append(f"Telemetry DB: {telemetry_db}")
  lines.append(
      f"Inspected={result.get('automationInspectedCount', 0)}, "
      f"excluded_enforced={result.get('automationExcludedEnforcedCount', 0)}, "
      f"excluded_unresolved={result.get('automationExcludedUnresolvedCount', 0)}, "
      f"below_threshold={result.get('automationBelowThresholdCount', 0)}"
  )
  if not candidates:
    lines.append(
        f"No non-enforced scars in pack '{pack_id}' matched the current filters."
    )
    return "\n".join(lines) + "\n"

  for idx, cand in enumerate(candidates, start=1):
    mechs = ", ".join(
        f"{opt['mechanism']} ({opt['label']}: {opt['targetHint']})"
        for opt in (cand.get("candidateMechanisms") or [])
    )
    soak_str = (
        f"healthy={cand.get('soakHealthy', 0)}, "
        f"hotfix={cand.get('soakHotfix', 0)}, "
        f"rollback={cand.get('soakRollback', 0)}, "
        f"pending={cand.get('soakPending', 0)}"
    )
    lines.append(
        f"{idx}. {cand['scarId']} [{cand['sourceTier']}] {cand['title']}"
    )
    lines.append(
        f"   Metrics: N_exposed={cand.get('nExposed', 0)}, "
        f"N_cited={cand.get('nCited', 0)}, "
        f"N_triggered={cand.get('nTriggered', 0)}, "
        f"soak=({soak_str}), "
        f"axis1Regressions={cand.get('axis1Regressions', 0)}"
    )
    lines.append(f"   Mechanisms: {mechs}")
    lines.append(f"   Next step: {cand.get('recommendedAction', '')}")
  return "\n".join(lines) + "\n"


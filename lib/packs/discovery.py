"""Opt-in Scar Pack discovery, ticket_packs.json loading, and precedence stacking (GH-680).

Discovers installed packs across ``.workflow/packs/``, ``{agent_data}/packs/``,
and ``{plugin_root}/packs/`` without touching unrelated paths, stacks configured
packs in deterministic precedence order (``ticket_packs.json`` > ``packs.paths``
> ``packs.enabled``), subtracts ``packs.disabled``, applies per-pack overrides,
and short-circuits via a fast no-op path when zero packs are configured.
"""

import copy
from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from lib.config.agent_paths import (
    AgentPathRegistry,
    PathContext,
    resolve_path_context,
    safe_abspath,
)
from lib.config.defaults import (
    DEFAULT_PACKS_ENFORCEMENT,
    PLUGIN_ROOT,
    VALID_PACKS_ENFORCEMENT_MODES,
    _SANITIZED_MAKE_ENV_VARS,
)
from lib.config.loader import WorkflowConfigLoader
from lib.config.normalizers import (
    VALID_ENV_VAR_NAME_RE,
    _normalize_env_var_allowlist,
    _normalize_packs_config,
    expand_user_path,
)
from lib.config.paths import expand_pack_path
from lib.packs.manifest import (
    PACK_MANIFEST_FILENAME,
    PackManifest,
    PackValidationError,
    _PACK_ID_RE,
    load_pack_manifest,
)

TICKET_PACKS_FILENAME = "ticket_packs.json"


@dataclass(frozen=True)
class PackOverrideSpec:
  """Immutable per-pack override settings for enforcement, scoping, and gate env passthrough.

  Attributes:
    enforcement: Optional per-pack override (``"strict"`` or ``"advisory"``).
    include_paths: Tuple of POSIX path glob patterns restricting pack scope.
    gate_env_allowlist: Tuple of operator-approved ambient environment variable
      names forwarded to custom gates for this pack.
  """

  enforcement: Optional[str] = None
  include_paths: Tuple[str, ...] = ()
  gate_env_allowlist: Tuple[str, ...] = ()


@dataclass(frozen=True)
class TicketPacksSpec:
  """Immutable parsed representation of ``.workflow/state/ticket_packs.json``.

  Attributes:
    enabled: Ordered tuple of pack IDs explicitly enabled for this ticket.
    disabled: Ordered tuple of pack IDs explicitly suppressed for this ticket.
    paths: Ordered tuple of explicit pack directory paths for this ticket.
    overrides: Tuple of ``(pack_id, PackOverrideSpec)`` per-ticket overrides.
    waivers: Tuple of structured deviation and waiver dictionaries for this ticket.
    gate_env_allowlist: Ordered tuple of ticket-scoped ambient environment
      variable names forwarded to active pack gates.
  """

  enabled: Tuple[str, ...] = ()
  disabled: Tuple[str, ...] = ()
  paths: Tuple[str, ...] = ()
  overrides: Tuple[Tuple[str, PackOverrideSpec], ...] = ()
  waivers: Tuple[Dict[str, Any], ...] = ()
  gate_env_allowlist: Tuple[str, ...] = ()

  @property
  def is_empty(self) -> bool:
    """Returns True when zero ticket-level pack entries are configured.

    Returns:
      True if ``enabled``, ``disabled``, ``paths``, ``overrides``, ``waivers``,
      and ``gate_env_allowlist`` are empty.
    """
    return not (
        self.enabled
        or self.disabled
        or self.paths
        or self.overrides
        or self.waivers
        or self.gate_env_allowlist
    )

  def override_for(self, pack_id: str) -> Optional[PackOverrideSpec]:
    """Looks up the ticket-level override for ``pack_id`` if present.

    Args:
      pack_id: Canonical pack identifier string.

    Returns:
      Matching ``PackOverrideSpec``, or ``None`` when no override exists.
    """
    for key, spec in self.overrides:
      if key == pack_id:
        return spec
    return None


@dataclass(frozen=True)
class DiscoveredPack:
  """Immutable resolved Scar Pack entry after discovery and override application.

  Attributes:
    manifest: Validated frozen ``PackManifest`` loaded from ``pack.json``.
    pack_dir: Resolved absolute filesystem path to the pack root directory.
    manifest_path: Resolved absolute filesystem path to ``pack.json``.
    source: Precedence source (``"ticket"``, ``"path"``, ``"enabled"``, or discovery tier).
    enforcement: Effective enforcement mode (``"strict"`` or ``"advisory"``).
    include_paths: Effective tuple of ``includePaths`` glob patterns.
    gate_env_allowlist: Effective tuple of operator-approved ambient environment
      variable names forwarded to custom gates for this pack.
  """

  manifest: PackManifest
  pack_dir: str
  manifest_path: str
  source: str
  enforcement: str = DEFAULT_PACKS_ENFORCEMENT
  include_paths: Tuple[str, ...] = ()
  gate_env_allowlist: Tuple[str, ...] = ()

  @property
  def manifest_sha256(self) -> str:
    """Returns the deterministic canonical-JSON SHA-256 digest of the manifest.

    Returns:
      64-character lowercase hexadecimal SHA-256 digest string.
    """
    return self.manifest.manifest_sha256

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the discovered pack metadata to a JSON-compatible dictionary.

    Returns:
      Dictionary containing pack identity, paths, SHA-256 digest, source,
      enforcement mode, ``includePaths``, and optional ``gateEnvAllowlist``.
    """
    payload: Dict[str, Any] = {
        "id": self.manifest.id,
        "name": self.manifest.name,
        "kind": self.manifest.kind,
        "version": self.manifest.version,
        "languages": list(self.manifest.languages),
        "license": self.manifest.license,
        "packDir": self.pack_dir,
        "manifestPath": self.manifest_path,
        "manifestSha256": self.manifest.manifest_sha256,
        "source": self.source,
        "enforcement": self.enforcement,
        "includePaths": list(self.include_paths),
    }
    if self.gate_env_allowlist:
      payload["gateEnvAllowlist"] = list(self.gate_env_allowlist)
    return payload


@dataclass(frozen=True)
class PackDiscoveryResult:
  """Immutable result of stacking configured Scar Packs before polyglot scoping.

  Attributes:
    stacked_packs: Ordered tuple of deduplicated active candidate packs in
      precedence order (``ticket_packs.json`` > ``packs.paths`` > ``packs.enabled``).
    disabled_packs: Ordered tuple of pack IDs suppressed via ``packs.disabled``
      or ticket-level ``disabled``.
    is_noop: True when zero packs were configured and discovery short-circuited.
  """

  stacked_packs: Tuple[DiscoveredPack, ...] = ()
  disabled_packs: Tuple[str, ...] = ()
  is_noop: bool = False


def _parse_override_map(
    raw_overrides: object, *, source_label: str
) -> Tuple[Tuple[str, PackOverrideSpec], ...]:
  """Validates and parses a per-pack overrides mapping."""
  if raw_overrides is None:
    return ()
  if not isinstance(raw_overrides, Mapping):
    raise PackValidationError(
        f"Invalid '{source_label}': field 'overrides' must be a JSON object."
    )
  parsed: List[Tuple[str, PackOverrideSpec]] = []
  for raw_id, raw_entry in raw_overrides.items():
    if not isinstance(raw_id, str) or not raw_id.strip():
      raise PackValidationError(
          f"Invalid '{source_label}': override pack IDs must be non-empty strings."
      )
    pack_id = raw_id.strip()
    if pack_id.startswith("$comment"):
      continue
    if not isinstance(raw_entry, Mapping):
      raise PackValidationError(
          f"Invalid '{source_label}': overrides['{pack_id}'] must be a JSON object."
      )
    enf: Optional[str] = None
    if "enforcement" in raw_entry and raw_entry.get("enforcement") is not None:
      raw_enf = raw_entry.get("enforcement")
      if not isinstance(raw_enf, str) or raw_enf.strip().lower() not in VALID_PACKS_ENFORCEMENT_MODES:
        raise PackValidationError(
            f"Invalid '{source_label}': overrides['{pack_id}'].enforcement must be 'strict' or 'advisory'."
        )
      enf = raw_enf.strip().lower()
    inc_paths: Tuple[str, ...] = ()
    if "includePaths" in raw_entry and raw_entry.get("includePaths") is not None:
      raw_inc = raw_entry.get("includePaths")
      if not isinstance(raw_inc, list) or not all(
          isinstance(item, str) and item.strip() for item in raw_inc
      ):
        raise PackValidationError(
            f"Invalid '{source_label}': overrides['{pack_id}'].includePaths must be a list of non-empty strings."
        )
      seen_inc = set()
      cleaned_inc: List[str] = []
      for item in raw_inc:
        tok = item.strip()
        if tok not in seen_inc:
          seen_inc.add(tok)
          cleaned_inc.append(tok)
      inc_paths = tuple(cleaned_inc)
    gate_env: Tuple[str, ...] = ()
    if "gateEnvAllowlist" in raw_entry and raw_entry.get("gateEnvAllowlist") is not None:
      gate_env = _parse_env_allowlist_strict(
          raw_entry.get("gateEnvAllowlist"),
          f"overrides['{pack_id}'].gateEnvAllowlist",
          source_label=source_label,
      )
    parsed.append(
        (
            pack_id,
            PackOverrideSpec(
                enforcement=enf,
                include_paths=inc_paths,
                gate_env_allowlist=gate_env,
            ),
        )
    )
  return tuple(parsed)


def _parse_env_allowlist_strict(
    raw_val: object, field_name: str, *, source_label: str
) -> Tuple[str, ...]:
  """Validates a strict list of exact non-Make environment variable names."""
  if raw_val is None:
    return ()
  if not isinstance(raw_val, list):
    raise PackValidationError(
        f"Invalid '{source_label}': field '{field_name}' must be a list of environment variable names."
    )
  items: List[str] = []
  seen = set()
  for idx, entry in enumerate(raw_val):
    if not isinstance(entry, str) or not entry.strip():
      raise PackValidationError(
          f"Invalid '{source_label}': field '{field_name}[{idx}]' must be a non-empty environment variable name."
      )
    cleaned = entry.strip()
    if not VALID_ENV_VAR_NAME_RE.fullmatch(cleaned):
      raise PackValidationError(
          f"Invalid '{source_label}': field '{field_name}[{idx}]' ({cleaned!r}) must match exact identifier ^[A-Za-z_][A-Za-z0-9_]*$ without wildcards."
      )
    if cleaned in _SANITIZED_MAKE_ENV_VARS:
      raise PackValidationError(
          f"Invalid '{source_label}': field '{field_name}[{idx}]' ({cleaned!r}) cannot allowlist GNU Make or Makeflow recursion variables."
      )
    if cleaned not in seen:
      seen.add(cleaned)
      items.append(cleaned)
  return tuple(items)


def _parse_str_list_strict(
    raw_val: object, field_name: str, *, source_label: str
) -> Tuple[str, ...]:
  """Validates a strict list of non-empty strings."""
  if raw_val is None:
    return ()
  if not isinstance(raw_val, list):
    raise PackValidationError(
        f"Invalid '{source_label}': field '{field_name}' must be a list of strings."
    )
  items: List[str] = []
  seen = set()
  for idx, entry in enumerate(raw_val):
    if not isinstance(entry, str) or not entry.strip():
      raise PackValidationError(
          f"Invalid '{source_label}': field '{field_name}[{idx}]' must be a non-empty string."
      )
    cleaned = entry.strip()
    if cleaned not in seen:
      seen.add(cleaned)
      items.append(cleaned)
  return tuple(items)


def _parse_waiver_list(
    raw_waivers: object, *, source_label: str
) -> Tuple[Dict[str, Any], ...]:
  """Validates optional ``waivers`` entries inside ``ticket_packs.json``."""
  if raw_waivers is None:
    return ()
  if not isinstance(raw_waivers, list):
    raise PackValidationError(
        f"Invalid '{source_label}': field 'waivers' must be a list of waiver objects."
    )
  parsed: List[Dict[str, Any]] = []
  for idx, entry in enumerate(raw_waivers):
    if not isinstance(entry, Mapping):
      raise PackValidationError(
          f"Invalid '{source_label}': field 'waivers[{idx}]' must be a JSON object."
      )
    parsed.append(copy.deepcopy(dict(entry)))
  return tuple(parsed)


def load_ticket_packs(
    state_dir: Optional[Union[str, os.PathLike]],
) -> TicketPacksSpec:
  """Loads and validates optional per-ticket pack overrides from ``ticket_packs.json``.

  Accepts either a JSON list of pack IDs or a JSON object with optional
  ``enabled``, ``disabled``, ``paths``, ``overrides``, ``waivers``, and
  ``gateEnvAllowlist`` keys. Returns an empty ``TicketPacksSpec`` when
  ``state_dir`` or ``ticket_packs.json`` does not exist.

  Args:
    state_dir: Path to the active ``.workflow/state`` directory, or ``None``.

  Returns:
    Immutable ``TicketPacksSpec`` instance.

  Raises:
    PackValidationError: If ``ticket_packs.json`` exists but contains malformed
      JSON or invalid schema fields.
  """
  if not state_dir:
    return TicketPacksSpec()
  ticket_file = Path(state_dir) / TICKET_PACKS_FILENAME
  if not ticket_file.is_file():
    return TicketPacksSpec()
  try:
    raw_data = json.loads(ticket_file.read_text(encoding="utf-8"))
  except (OSError, UnicodeDecodeError) as exc:
    raise PackValidationError(
        f"Failed to read '{ticket_file}': {exc}"
    ) from exc
  except json.JSONDecodeError as exc:
    raise PackValidationError(
        f"Invalid JSON in '{TICKET_PACKS_FILENAME}' ('{ticket_file}'): {exc}"
    ) from exc

  if isinstance(raw_data, list):
    enabled = _parse_str_list_strict(
        raw_data, "enabled", source_label=TICKET_PACKS_FILENAME
    )
    return TicketPacksSpec(enabled=enabled)
  if not isinstance(raw_data, dict):
    raise PackValidationError(
        f"Invalid '{TICKET_PACKS_FILENAME}': top-level value must be a JSON object or list of pack IDs."
    )
  enabled = _parse_str_list_strict(
      raw_data.get("enabled"), "enabled", source_label=TICKET_PACKS_FILENAME
  )
  disabled = _parse_str_list_strict(
      raw_data.get("disabled"), "disabled", source_label=TICKET_PACKS_FILENAME
  )
  paths = _parse_str_list_strict(
      raw_data.get("paths"), "paths", source_label=TICKET_PACKS_FILENAME
  )
  overrides = _parse_override_map(
      raw_data.get("overrides"), source_label=TICKET_PACKS_FILENAME
  )
  waivers = _parse_waiver_list(
      raw_data.get("waivers"), source_label=TICKET_PACKS_FILENAME
  )
  gate_env_allowlist = _parse_env_allowlist_strict(
      raw_data.get("gateEnvAllowlist"),
      "gateEnvAllowlist",
      source_label=TICKET_PACKS_FILENAME,
  )
  return TicketPacksSpec(
      enabled=enabled,
      disabled=disabled,
      paths=paths,
      overrides=overrides,
      waivers=waivers,
      gate_env_allowlist=gate_env_allowlist,
  )


def _discovery_roots(ctx: PathContext) -> List[Tuple[str, Path]]:
  """Returns ordered discovery roots ``(tier_name, root_path)`` without scanning."""
  roots: List[Tuple[str, Path]] = []
  if ctx.workspace_dir:
    ws_abs = safe_abspath(expand_user_path(ctx.workspace_dir, home_dir=ctx.home_dir))
    roots.append(("project", Path(ws_abs) / ".workflow" / "packs"))
  profile = AgentPathRegistry(home_dir=ctx.home_dir).get_profile(ctx.agent)
  roots.append(("user_global", Path(profile.plugin_data_dir) / "packs"))
  eff_plugin_root = (
      safe_abspath(expand_user_path(ctx.plugin_root, home_dir=ctx.home_dir))
      if ctx.plugin_root
      else PLUGIN_ROOT
  )
  roots.append(("bundled", Path(eff_plugin_root) / "packs"))
  return roots


def discover_installed_packs(
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    *,
    context: Optional[PathContext] = None,
) -> Tuple[DiscoveredPack, ...]:
  """Discovers installed Scar Packs across project, user-global, and bundled roots.

  Scans only ``.workflow/packs/``, ``{agent_data}/packs/``, and
  ``{plugin_root}/packs/`` in precedence order without inspecting unrelated
  directories. Deduplicates by ``manifest.id`` keeping the highest-precedence
  installation.

  Args:
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.

  Returns:
    Ordered tuple of validated ``DiscoveredPack`` instances.

  Raises:
    PackValidationError: If an installed pack directory containing ``pack.json``
      has an invalid manifest.
    TypeError: If ``context`` is not ``None`` and not a ``PathContext``.
    ValueError: If ``context`` is mixed with legacy path keyword arguments.
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  discovered: List[DiscoveredPack] = []
  seen_ids = set()

  for tier, root in _discovery_roots(ctx):
    if not root.is_dir():
      continue
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
      if entry.name.startswith(".") or not entry.is_dir():
        continue
      manifest_file = entry / PACK_MANIFEST_FILENAME
      if not manifest_file.is_file():
        continue
      manifest = load_pack_manifest(entry)
      if manifest.id in seen_ids:
        continue
      seen_ids.add(manifest.id)
      resolved_dir = str(entry.resolve())
      discovered.append(
          DiscoveredPack(
              manifest=manifest,
              pack_dir=resolved_dir,
              manifest_path=str((entry / PACK_MANIFEST_FILENAME).resolve()),
              source=tier,
          )
      )
  return tuple(discovered)


def _peek_pack_manifest_id(manifest_file: Path) -> Optional[str]:
  """Peeks at the raw ``id`` field in ``pack.json`` without failing on unrelated broken packs."""
  try:
    raw = json.loads(manifest_file.read_text(encoding="utf-8"))
  except (OSError, UnicodeDecodeError, json.JSONDecodeError):
    return None
  if not isinstance(raw, dict):
    return None
  pack_id = raw.get("id")
  return pack_id if isinstance(pack_id, str) else None


def _resolve_pack_by_id(
    pack_id: str,
    roots: Sequence[Tuple[str, Path]],
) -> Tuple[PackManifest, str, str]:
  """Resolves a validated pack ID across project, user-global, and bundled discovery roots."""
  if not isinstance(pack_id, str) or not _PACK_ID_RE.fullmatch(pack_id):
    raise PackValidationError(
        f"Invalid Scar Pack ID {pack_id!r}: must match lowercase slug pattern"
        " [a-z0-9][a-z0-9._-]*."
    )

  for _, root in roots:
    direct_dir = root / pack_id
    if direct_dir.is_dir() and (direct_dir / PACK_MANIFEST_FILENAME).is_file():
      manifest = load_pack_manifest(direct_dir)
      if manifest.id != pack_id:
        raise PackValidationError(
            f"Scar Pack directory '{direct_dir}' declares id '{manifest.id}', expected '{pack_id}'."
        )
      resolved_dir = str(direct_dir.resolve())
      return (
          manifest,
          resolved_dir,
          str((direct_dir / PACK_MANIFEST_FILENAME).resolve()),
      )

  for _, root in roots:
    if not root.is_dir():
      continue
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
      if entry.name.startswith(".") or not entry.is_dir():
        continue
      manifest_file = entry / PACK_MANIFEST_FILENAME
      if not manifest_file.is_file():
        continue
      if _peek_pack_manifest_id(manifest_file) == pack_id:
        manifest = load_pack_manifest(entry)
        resolved_dir = str(entry.resolve())
        return (
            manifest,
            resolved_dir,
            str(manifest_file.resolve()),
        )

  searched = ", ".join(str(root) for _, root in roots)
  raise PackValidationError(
      f"Unknown Scar Pack ID '{pack_id}': not found in discovery roots ({searched})."
  )


def _resolve_pack_by_path(
    raw_path: str, ctx: PathContext
) -> Tuple[PackManifest, str, str]:
  """Expands and loads an explicit pack directory from ``packs.paths`` or ticket paths."""
  expanded = expand_pack_path(raw_path, context=ctx)
  if not expanded:
    raise PackValidationError(
        f"Configured Scar Pack path '{raw_path}' could not be resolved without a workspace root."
    )
  pack_path = Path(expanded)
  if not pack_path.is_dir():
    raise PackValidationError(
        f"Configured Scar Pack path does not exist: '{raw_path}' (resolved to '{expanded}')."
    )
  manifest = load_pack_manifest(pack_path)
  resolved_dir = str(pack_path.resolve())
  return (
      manifest,
      resolved_dir,
      str((pack_path / PACK_MANIFEST_FILENAME).resolve()),
  )


def _effective_override(
    pack_id: str,
    default_enforcement: str,
    config_overrides: Mapping[str, Any],
    ticket_spec: TicketPacksSpec,
    global_gate_env_allowlist: Sequence[str] = (),
) -> Tuple[str, Tuple[str, ...], Tuple[str, ...]]:
  """Computes effective enforcement, includePaths, and gateEnvAllowlist for ``pack_id``."""
  enforcement = default_enforcement
  include_paths: Tuple[str, ...] = ()
  cfg_gate_env: List[str] = []

  raw_cfg_ov = config_overrides.get(pack_id)
  if isinstance(raw_cfg_ov, Mapping):
    cfg_enf = raw_cfg_ov.get("enforcement")
    if isinstance(cfg_enf, str) and cfg_enf in VALID_PACKS_ENFORCEMENT_MODES:
      enforcement = cfg_enf
    cfg_inc = raw_cfg_ov.get("includePaths")
    if isinstance(cfg_inc, list):
      include_paths = tuple(
          item.strip()
          for item in cfg_inc
          if isinstance(item, str) and item.strip()
      )
    cfg_gate_env = _normalize_env_var_allowlist(raw_cfg_ov.get("gateEnvAllowlist"))

  ticket_gate_env: Tuple[str, ...] = ()
  ticket_ov = ticket_spec.override_for(pack_id)
  if ticket_ov is not None:
    if ticket_ov.enforcement is not None:
      enforcement = ticket_ov.enforcement
    if ticket_ov.include_paths:
      include_paths = ticket_ov.include_paths
    if ticket_ov.gate_env_allowlist:
      ticket_gate_env = ticket_ov.gate_env_allowlist

  merged_gate_env = tuple(
      _normalize_env_var_allowlist(
          list(global_gate_env_allowlist),
          list(ticket_spec.gate_env_allowlist),
          cfg_gate_env,
          list(ticket_gate_env),
      )
  )
  return enforcement, include_paths, merged_gate_env


def resolve_stacked_packs(
    *,
    config: Optional[Mapping[str, Any]] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
) -> PackDiscoveryResult:
  """Resolves and stacks configured Scar Packs in deterministic precedence order.

  Applies strict opt-in semantics and returns a fast no-op result when
  ``packs.enabled``, ``packs.paths``, and ``ticket_packs.json`` are empty.
  Otherwise stacks packs in precedence order
  (``ticket_packs.json`` > ``packs.paths`` > ``packs.enabled``), subtracts
  ``packs.disabled``, deduplicates by pack ID keeping the highest-precedence
  entry, and applies per-pack overrides.

  Args:
    config: Optional pre-resolved workflow config dictionary (or ``packs``
      subsection inside it). Loaded via ``WorkflowConfigLoader`` when omitted.
    state_dir: Optional path to ``.workflow/state`` containing
      ``ticket_packs.json``. Defaults to ``<workspace>/.workflow/state`` when
      ``workspace_dir`` is set.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment variable mapping for config resolution.

  Returns:
    Immutable ``PackDiscoveryResult`` containing stacked packs, suppressed pack
    IDs, and ``is_noop``.

  Raises:
    PackValidationError: If any active pack ID is unknown, any configured pack
      directory is missing, or any manifest or ``ticket_packs.json`` is invalid.
    TypeError: If ``context`` is not ``None`` and not a ``PathContext``.
    ValueError: If ``context`` is mixed with legacy path keyword arguments.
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

  if (
      not packs_cfg["enabled"]
      and not packs_cfg["paths"]
      and ticket_spec.is_empty
  ):
    return PackDiscoveryResult(
        stacked_packs=(),
        disabled_packs=(),
        is_noop=True,
    )

  disabled_order: List[str] = []
  disabled_set = set()
  for pack_id in (*packs_cfg["disabled"], *ticket_spec.disabled):
    if pack_id not in disabled_set:
      disabled_set.add(pack_id)
      disabled_order.append(pack_id)

  roots = _discovery_roots(ctx)
  default_enf = packs_cfg["enforcement"]
  global_gate_env = packs_cfg["gateEnvAllowlist"]
  cfg_overrides = packs_cfg["overrides"]

  stacked: List[DiscoveredPack] = []
  seen_active_ids = set()
  suppressed_ids: List[str] = []
  seen_suppressed = set()

  def _record_suppressed(pid: str) -> None:
    if pid not in seen_suppressed:
      seen_suppressed.add(pid)
      suppressed_ids.append(pid)

  def _append_resolved(
      manifest: PackManifest, pack_dir: str, manifest_path: str, source: str
  ) -> None:
    if manifest.id in disabled_set:
      _record_suppressed(manifest.id)
      return
    if manifest.id in seen_active_ids:
      return
    seen_active_ids.add(manifest.id)
    enf, inc_paths, gate_env_allow = _effective_override(
        manifest.id,
        default_enf,
        cfg_overrides,
        ticket_spec,
        global_gate_env_allowlist=global_gate_env,
    )
    stacked.append(
        DiscoveredPack(
            manifest=manifest,
            pack_dir=pack_dir,
            manifest_path=manifest_path,
            source=source,
            enforcement=enf,
            include_paths=inc_paths,
            gate_env_allowlist=gate_env_allow,
        )
    )

  # 1. ticket_packs.json (highest precedence: explicit paths then IDs)
  for raw_path in ticket_spec.paths:
    manifest, pdir, mpath = _resolve_pack_by_path(raw_path, ctx)
    _append_resolved(manifest, pdir, mpath, "ticket")
  for pack_id in ticket_spec.enabled:
    if pack_id in disabled_set:
      _record_suppressed(pack_id)
      continue
    if pack_id in seen_active_ids:
      continue
    manifest, pdir, mpath = _resolve_pack_by_id(pack_id, roots)
    _append_resolved(manifest, pdir, mpath, "ticket")

  # 2. packs.paths
  for raw_path in packs_cfg["paths"]:
    manifest, pdir, mpath = _resolve_pack_by_path(raw_path, ctx)
    _append_resolved(manifest, pdir, mpath, "path")

  # 3. packs.enabled
  for pack_id in packs_cfg["enabled"]:
    if pack_id in disabled_set:
      _record_suppressed(pack_id)
      continue
    if pack_id in seen_active_ids:
      continue
    manifest, pdir, mpath = _resolve_pack_by_id(pack_id, roots)
    _append_resolved(manifest, pdir, mpath, "enabled")

  return PackDiscoveryResult(
      stacked_packs=tuple(stacked),
      disabled_packs=tuple(suppressed_ids),
      is_noop=False,
  )

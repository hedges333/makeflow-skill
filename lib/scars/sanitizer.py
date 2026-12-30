"""Privacy sanitization, allowlist telemetry export, and mandatory preview airlock (GH-394).

Enforces deterministic leak prevention before any upstream scar proposal
(``upstream-submit``) or opt-in bundled-scar telemetry report
(``upstream-feedback``) leaves the user's machine:

1. Hard schema allowlist for telemetry exports permitting only Tier 1a/1b/2
   bundled scar IDs, ``makeflow_version``, and integer aggregate counts.
2. Workspace-aware prose scrubber detecting absolute paths, emails, IPv4/IPv6
   addresses, URLs/domains, API tokens, UUIDs, ``$USER``, active repository
   folder basenames, ``git remote`` slugs, and top-level package names.
3. Deterministic human-readable preview renderer for explicit ``--approved``
   confirmation (``SCAR-PROC-0108``).
"""

from dataclasses import dataclass
import ipaddress
import json
import os
import re
import sqlite3
import subprocess
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple, Union
import urllib.parse

from lib.config.defaults import PLUGIN_ROOT

TELEMETRY_EXPORT_SCHEMA_VERSION = 1

ALLOWED_TELEMETRY_TIERS: Tuple[str, ...] = ("core-md", "bundled", "pack-bundled")
ALLOWED_TELEMETRY_TOP_KEYS: Tuple[str, ...] = (
    "schemaVersion",
    "makeflow_version",
    "scars",
)
ALLOWED_TELEMETRY_SCAR_KEYS: Tuple[str, ...] = (
    "scar_id",
    "source_tier",
    "n_exposed",
    "axis1_regressions",
    "axis3b_harness",
    "soak_healthy",
    "soak_hotfix",
    "soak_rollback",
)
_INTEGER_COUNT_KEYS: Tuple[str, ...] = (
    "n_exposed",
    "axis1_regressions",
    "axis3b_harness",
    "soak_healthy",
    "soak_hotfix",
    "soak_rollback",
)

_PRIVATE_SCAR_PREFIX_RE = re.compile(
    r"\ASCAR-(?:LOCAL|USER|CUSTOM)-", re.IGNORECASE
)
_BUNDLED_SCAR_ID_RE = re.compile(
    r"\ASCAR-(?:(?:LANG|FW)-[A-Z0-9]+-)?[A-Z0-9]+-\d{2,5}\Z"
)
_PACK_SCAR_ID_RE = re.compile(
    r"\ASCAR-PACK-(?:[A-Z0-9]+-)+\d{2,5}\Z"
)
_SAFE_VERSION_RE = re.compile(r"\A[A-Za-z0-9._+-]{1,32}\Z")
_BUNDLED_PACK_IDS_CACHE: Dict[
    str, Tuple[Tuple[Tuple[str, int, int], ...], FrozenSet[str]]
] = {}

_PUBLIC_ALLOWLIST_URL_PREFIXES: Tuple[str, ...] = (
    "https://github.com/hedges333/makeflow-skill",
    "https://syntheticscars.org",
    "https://dev.to/randalschwartz",
    "https://dev.to/gde/",
)

_GENERIC_IDENTIFIERS: Set[str] = {
    "app",
    "bin",
    "build",
    "code",
    "data",
    "dev",
    "dist",
    "docs",
    "home",
    "lib",
    "main",
    "makeflow",
    "makeflow-skill",
    "hedges333/makeflow-skill",
    "package",
    "project",
    "repo",
    "root",
    "runner",
    "scripts",
    "src",
    "test",
    "tests",
    "tmp",
    "ubuntu",
    "user",
    "work",
    "workspace",
}

_TOKEN_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}\b"),
)

_UNIX_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])/(?:home|Users|var|opt|srv|etc|mnt|private|root)/[^\s\"'`<>|;,]+"
)
_TILDE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_~])~/[^\s\"'`<>|;,]+"
)
_WINDOWS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s\"'`<>|;,]+"
)
_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
_URL_RE = re.compile(
    r"(?:https?://[^\s\"'`<>|)]+|ssh://[^\s\"'`<>|)]+|git@[A-Za-z0-9.-]+:[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+(?:\.git)?)"
)
_PRIVATE_DOMAIN_RE = re.compile(
    r"\b[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:internal|local|corp|lan|intranet|priv)\b",
    re.IGNORECASE,
)
_IPV4_RE = re.compile(
    r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"
)
_IPV6_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-z0-9_:])[0-9A-Fa-f:]{2,39}(?![A-Za-z0-9_:(])"
)
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_GIT_REMOTE_URL_RE = re.compile(
    r"(?:[:/])([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$"
)
_TOML_NAME_RE = re.compile(r'^\s*name\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)
_YAML_NAME_RE = re.compile(r"^\s*name\s*:\s*([A-Za-z0-9_.-]+)\s*$", re.MULTILINE)
_GO_MOD_RE = re.compile(r"^\s*module\s+(\S+)\s*$", re.MULTILINE)


def _strip_trailing_punctuation(token: str) -> Tuple[str, str]:
  """Split trailing sentence punctuation from a matched path or URL token."""
  trimmed = token.rstrip(".,;:!?")
  suffix = token[len(trimmed) :]
  return trimmed, suffix


def _resolve_bundled_packs_dir(plugin_root: Optional[str] = None) -> str:
  """Return the canonical absolute path to ``{plugin_root}/packs``."""
  root = (
      os.path.abspath(os.path.expanduser(plugin_root))
      if isinstance(plugin_root, str) and plugin_root.strip()
      else PLUGIN_ROOT
  )
  return os.path.realpath(os.path.join(root, "packs"))


def is_bundled_pack_db_path(
    db_path: str,
    *,
    plugin_root: Optional[str] = None,
) -> bool:
  """Return True when ``db_path`` is a compiled bundled Makeflow Scar Pack DB.

  Verifies symlink-resolved containment inside ``{plugin_root}/packs/<id>/``
  so symlinked private packs outside ``plugin_root`` are never treated as
  bundled Makeflow packs (SCAR-LANG-PYTHON-STORAGE-0001).

  Args:
    db_path: Candidate SQLite database path.
    plugin_root: Optional Makeflow plugin root directory override.

  Returns:
    True when ``db_path`` resolves to ``{plugin_root}/packs/<id>/scars_registry.db``.
  """
  if not isinstance(db_path, str) or not db_path.strip():
    return False
  packs_root = _resolve_bundled_packs_dir(plugin_root)
  real_db = os.path.realpath(os.path.expanduser(db_path.strip()))
  if os.path.basename(real_db) != "scars_registry.db":
    return False
  parent_dir = os.path.dirname(real_db)
  if os.path.dirname(parent_dir) != packs_root:
    return False
  try:
    return os.path.commonpath([packs_root, real_db]) == packs_root
  except ValueError:
    return False


def is_pack_db_path(
    db_path: str,
    *,
    plugin_root: Optional[str] = None,
) -> bool:
  """Return True when ``db_path`` is a compiled Scar Pack SQLite registry.

  Detects both bundled packs under ``{plugin_root}/packs/<id>/`` and local or
  private packs containing ``pack.json`` or located at
  ``.../packs/<id>/scars_registry.db``.

  Args:
    db_path: Candidate SQLite database path.
    plugin_root: Optional Makeflow plugin root directory override.

  Returns:
    True when ``db_path`` points to a compiled Scar Pack ``scars_registry.db``.
  """
  if not isinstance(db_path, str) or not db_path.strip():
    return False
  if is_bundled_pack_db_path(db_path, plugin_root=plugin_root):
    return True
  real_db = os.path.realpath(os.path.expanduser(db_path.strip()))
  if os.path.basename(real_db) != "scars_registry.db":
    return False
  parent_dir = os.path.dirname(real_db)
  if os.path.isfile(os.path.join(parent_dir, "pack.json")):
    return True
  return os.path.basename(os.path.dirname(parent_dir)) == "packs"


def list_bundled_pack_db_paths(
    plugin_root: Optional[str] = None,
) -> Tuple[str, ...]:
  """Return sorted real paths of compiled bundled pack databases under ``{plugin_root}/packs/``.

  Skips symlinked directories or files escaping ``{plugin_root}/packs/`` so
  private packs cannot masquerade as bundled Makeflow packs.

  Args:
    plugin_root: Optional Makeflow plugin root directory override.

  Returns:
    Sorted tuple of verified bundled ``scars_registry.db`` paths.
  """
  packs_root = _resolve_bundled_packs_dir(plugin_root)
  if not os.path.isdir(packs_root):
    return ()
  try:
    entries = sorted(os.listdir(packs_root))
  except OSError:
    return ()
  found: List[str] = []
  for name in entries:
    pack_dir = os.path.join(packs_root, name)
    if os.path.islink(pack_dir) or not os.path.isdir(pack_dir):
      continue
    real_pack_dir = os.path.realpath(pack_dir)
    if os.path.dirname(real_pack_dir) != packs_root:
      continue
    db_path = os.path.join(real_pack_dir, "scars_registry.db")
    if os.path.islink(db_path) or not os.path.isfile(db_path):
      continue
    real_db = os.path.realpath(db_path)
    if is_bundled_pack_db_path(real_db, plugin_root=plugin_root):
      found.append(real_db)
  return tuple(found)


def _read_pack_db_scar_ids_readonly(db_path: str) -> Set[str]:
  """Read all uppercase scar IDs from a compiled pack SQLite registry read-only."""
  if not db_path or not os.path.isfile(db_path):
    return set()
  ro_uri = f"file:{urllib.parse.quote(os.path.abspath(db_path), safe='/')}?mode=ro"
  conn: Optional[sqlite3.Connection] = None
  try:
    conn = sqlite3.connect(ro_uri, uri=True)
    cur = conn.cursor()
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
    )
    if cur.fetchone() is None:
      return set()
    cur.execute("SELECT id FROM scars WHERE id IS NOT NULL")
    return {
        str(row[0]).strip().upper()
        for row in cur.fetchall()
        if row and str(row[0]).strip()
    }
  except sqlite3.Error:
    return set()
  finally:
    if conn is not None:
      conn.close()


def load_bundled_pack_scar_ids(
    plugin_root: Optional[str] = None,
) -> FrozenSet[str]:
  """Load all scar IDs published in bundled ``{plugin_root}/packs/*/scars_registry.db``.

  Validates directory containment and caches results by file mtime and size so
  repeated allowlist checks stay fast and never serve stale test fixtures.

  Args:
    plugin_root: Optional Makeflow plugin root directory override.

  Returns:
    Frozen set of uppercase scar IDs present in bundled Makeflow Scar Packs.
  """
  packs_root = _resolve_bundled_packs_dir(plugin_root)
  db_paths = list_bundled_pack_db_paths(plugin_root=plugin_root)
  if not db_paths:
    return frozenset()

  sig_items: List[Tuple[str, int, int]] = []
  for db_path in db_paths:
    try:
      st = os.stat(db_path)
      sig_items.append((db_path, st.st_mtime_ns, st.st_size))
    except OSError:
      continue
  sig = tuple(sig_items)
  cached = _BUNDLED_PACK_IDS_CACHE.get(packs_root)
  if cached is not None and cached[0] == sig:
    return cached[1]

  ids: Set[str] = set()
  for db_path, _, _ in sig:
    ids.update(_read_pack_db_scar_ids_readonly(db_path))
  result = frozenset(ids)
  _BUNDLED_PACK_IDS_CACHE[packs_root] = (sig, result)
  return result


def collect_configured_and_bundled_pack_databases(
    *,
    context: Optional[Any] = None,
    config: Optional[Dict[str, Any]] = None,
    plugin_root: Optional[str] = None,
) -> Tuple[str, ...]:
  """Collect existing compiled SQLite registries from configured and bundled Scar Packs.

  Resolves stacked configured packs (including user-global ``packs.paths`` even
  when ``workspace_dir`` is empty) followed by read-only bundled pack registries
  under ``{plugin_root}/packs/``, deduplicated by canonical ``realpath``.

  Args:
    context: Optional ``PathContext`` for workspace, agent, home, and plugin root.
    config: Optional pre-resolved workflow configuration dictionary.
    plugin_root: Optional Makeflow plugin root directory override.

  Returns:
    Ordered, deduplicated tuple of existing Scar Pack ``scars_registry.db`` paths.
  """
  eff_plugin_root = plugin_root or (
      getattr(context, "plugin_root", None) if context is not None else None
  )
  ordered: List[str] = []
  seen_real: Set[str] = set()

  from lib.packs.discovery import resolve_stacked_packs
  from lib.packs.manifest import PackValidationError
  from lib.packs.mounting import resolve_pack_scars_db_path

  try:
    stacked = resolve_stacked_packs(context=context, config=config)
    for pack in stacked.stacked_packs:
      pdb = resolve_pack_scars_db_path(pack.pack_dir)
      if not pdb:
        continue
      real_pdb = os.path.realpath(pdb)
      if real_pdb not in seen_real:
        seen_real.add(real_pdb)
        ordered.append(pdb)
  except (PackValidationError, OSError, ValueError):
    pass

  for bp_db in list_bundled_pack_db_paths(plugin_root=eff_plugin_root):
    real_bp = os.path.realpath(bp_db)
    if real_bp not in seen_real:
      seen_real.add(real_bp)
      ordered.append(bp_db)

  return tuple(ordered)


def is_bundled_export_scar_id(
    scar_id: str,
    *,
    plugin_root: Optional[str] = None,
    bundled_pack_ids: Optional[Iterable[str]] = None,
) -> bool:
  """Return True only when ``scar_id`` is a valid bundled or bundled-pack scar ID.

  Accepts canonical universal, ``SCAR-LANG-*``, ``SCAR-FW-*``, and verified
  bundled ``SCAR-PACK-*`` IDs present in ``{plugin_root}/packs/`` registries.
  Rejects ``SCAR-LOCAL-*``, ``SCAR-USER-*``, ``SCAR-CUSTOM-*``, and private
  pack IDs from ``packs.paths``.

  Args:
    scar_id: Candidate scar identifier string.
    plugin_root: Optional Makeflow plugin root override for bundled pack lookup.
    bundled_pack_ids: Optional preloaded bundled pack scar ID collection.

  Returns:
    True if ``scar_id`` is allowlisted for upstream telemetry and keyword export.
  """
  if not isinstance(scar_id, str):
    return False
  norm = scar_id.strip().upper()
  if not norm or _PRIVATE_SCAR_PREFIX_RE.match(norm):
    return False
  if norm.startswith("SCAR-PACK-"):
    if not _PACK_SCAR_ID_RE.fullmatch(norm):
      return False
    if bundled_pack_ids is not None:
      active_pack_ids = frozenset(
          str(x).strip().upper() for x in bundled_pack_ids if str(x).strip()
      )
    else:
      active_pack_ids = load_bundled_pack_scar_ids(plugin_root=plugin_root)
    return norm in active_pack_ids
  return bool(_BUNDLED_SCAR_ID_RE.fullmatch(norm))


def validate_telemetry_export_payload(
    payload: Any,
    *,
    plugin_root: Optional[str] = None,
) -> List[str]:
  """Validate a telemetry export dictionary against the strict privacy allowlist.

  Args:
    payload: Candidate JSON export dictionary.
    plugin_root: Optional Makeflow plugin root override for bundled pack lookup.

  Returns:
    List of diagnostic violation strings (empty when strictly compliant).
  """
  errors: List[str] = []
  if not isinstance(payload, dict):
    return ["Telemetry export payload must be a JSON object."]

  extra_top = sorted(set(payload.keys()) - set(ALLOWED_TELEMETRY_TOP_KEYS))
  if extra_top:
    errors.append(f"Forbidden top-level key(s) in telemetry export: {', '.join(extra_top)}.")

  schema_ver = payload.get("schemaVersion")
  if isinstance(schema_ver, bool) or schema_ver != TELEMETRY_EXPORT_SCHEMA_VERSION:
    errors.append(
        f"Field 'schemaVersion' must equal {TELEMETRY_EXPORT_SCHEMA_VERSION}."
    )

  version = payload.get("makeflow_version")
  if not isinstance(version, str) or not _SAFE_VERSION_RE.fullmatch(version.strip()):
    errors.append("Field 'makeflow_version' must be a clean version token.")

  scars = payload.get("scars")
  if not isinstance(scars, list):
    errors.append("Field 'scars' must be a list.")
    return errors

  bundled_pack_ids = load_bundled_pack_scar_ids(plugin_root=plugin_root)
  allowed_set = set(ALLOWED_TELEMETRY_SCAR_KEYS)
  for idx, entry in enumerate(scars):
    if not isinstance(entry, dict):
      errors.append(f"scars[{idx}] must be a JSON object.")
      continue
    keys = set(entry.keys())
    extra = sorted(keys - allowed_set)
    missing = sorted(allowed_set - keys)
    if extra:
      errors.append(f"scars[{idx}] contains forbidden key(s): {', '.join(extra)}.")
    if missing:
      errors.append(f"scars[{idx}] missing required key(s): {', '.join(missing)}.")
    sid = entry.get("scar_id")
    if not isinstance(sid, str) or not is_bundled_export_scar_id(
        sid, bundled_pack_ids=bundled_pack_ids
    ):
      errors.append(
          f"scars[{idx}].scar_id '{sid}' is not an allowlisted Tier 1a/1b/2 bundled scar ID."
      )
    tier = entry.get("source_tier")
    if tier not in ALLOWED_TELEMETRY_TIERS:
      errors.append(
          f"scars[{idx}].source_tier '{tier}' must be one of: {', '.join(ALLOWED_TELEMETRY_TIERS)}."
      )
    for count_key in _INTEGER_COUNT_KEYS:
      val = entry.get(count_key)
      if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        errors.append(
            f"scars[{idx}].{count_key} must be a non-negative integer."
        )
  return errors


def build_sanitized_telemetry_export(
    source: Any,
    *,
    makeflow_version: str = "unknown",
    plugin_root: Optional[str] = None,
) -> Dict[str, Any]:
  """Build a strict allowlist-only aggregate telemetry export for bundled scars.

  Strips all ``SCAR-LOCAL-*``, ``SCAR-USER-*``, ``SCAR-CUSTOM-*``, and private
  ``pack-local`` IDs, workspace paths, repo names, git remotes, ticket IDs, and
  free text by construction.

  Args:
    source: Either a ``ScarTelemetryStore`` instance or a precomputed stats
      dictionary returned by ``ScarTelemetryStore.compute_stats()``.
    makeflow_version: Installed Makeflow version string.
    plugin_root: Optional Makeflow plugin root override for bundled pack lookup.

  Returns:
    Validated allowlist-only export dictionary.

  Raises:
    ValueError: If ``source`` is unsupported or resulting export fails
      allowlist validation.
  """
  if hasattr(source, "compute_stats") and callable(source.compute_stats):
    store_plugin_root = getattr(source, "plugin_root", None)
    eff_plugin_root = plugin_root or store_plugin_root
    if (
        plugin_root
        and plugin_root != store_plugin_root
        and isinstance(getattr(source, "db_path", None), str)
    ):
      raw_stats = source.__class__(
          source.db_path, plugin_root=plugin_root
      ).compute_stats(tier="all")
    else:
      raw_stats = source.compute_stats(tier="all")
  elif isinstance(source, dict):
    raw_stats = source
    eff_plugin_root = plugin_root
  else:
    raise ValueError(
        "source must be a ScarTelemetryStore or a compute_stats() dictionary."
    )

  raw_ver = str(makeflow_version or "unknown").strip()
  safe_ver = raw_ver if _SAFE_VERSION_RE.fullmatch(raw_ver) else "unknown"
  bundled_pack_ids = load_bundled_pack_scar_ids(plugin_root=eff_plugin_root)

  exported_scars: List[Dict[str, Any]] = []
  raw_list = raw_stats.get("scars") if isinstance(raw_stats, dict) else []
  if isinstance(raw_list, list):
    for item in raw_list:
      if not isinstance(item, dict):
        continue
      sid = str(item.get("scarId") or item.get("scar_id") or "").strip().upper()
      tier = str(item.get("sourceTier") or item.get("source_tier") or "").strip().lower()
      if tier not in ALLOWED_TELEMETRY_TIERS:
        continue
      if not is_bundled_export_scar_id(sid, bundled_pack_ids=bundled_pack_ids):
        continue
      if tier == "bundled" and sid in bundled_pack_ids:
        tier = "pack-bundled"
      exported_scars.append({
          "scar_id": sid,
          "source_tier": tier,
          "n_exposed": max(0, int(item.get("nExposed", item.get("n_exposed", 0)) or 0)),
          "axis1_regressions": max(
              0,
              int(
                  item.get(
                      "axis1Regressions", item.get("axis1_regressions", 0)
                  )
                  or 0
              ),
          ),
          "axis3b_harness": max(
              0,
              int(item.get("axis3bCount", item.get("axis3b_harness", 0)) or 0),
          ),
          "soak_healthy": max(
              0, int(item.get("soakHealthy", item.get("soak_healthy", 0)) or 0)
          ),
          "soak_hotfix": max(
              0, int(item.get("soakHotfix", item.get("soak_hotfix", 0)) or 0)
          ),
          "soak_rollback": max(
              0,
              int(item.get("soakRollback", item.get("soak_rollback", 0)) or 0),
          ),
      })

  exported_scars.sort(key=lambda row: (row["source_tier"], row["scar_id"]))
  payload: Dict[str, Any] = {
      "schemaVersion": TELEMETRY_EXPORT_SCHEMA_VERSION,
      "makeflow_version": safe_ver,
      "scars": exported_scars,
  }
  errors = validate_telemetry_export_payload(payload, plugin_root=eff_plugin_root)
  if errors:
    raise ValueError("Sanitized telemetry export failed allowlist validation: " + "; ".join(errors))
  return payload


@dataclass(frozen=True)
class WorkspaceIdentifierContext:
  """Immutable workspace-derived private identifiers collected for prose redaction.

  Attributes:
    workspace_names: Active repository directory basename tokens.
    remote_slugs: Git remote ``org/repo`` and organization slug tokens.
    usernames: Local OS username values from environment variables.
    package_names: Top-level project package names parsed from manifests.
  """

  workspace_names: Tuple[str, ...] = ()
  remote_slugs: Tuple[str, ...] = ()
  usernames: Tuple[str, ...] = ()
  package_names: Tuple[str, ...] = ()

  def all_sensitive_tokens(self) -> Tuple[Tuple[str, str], ...]:
    """Return deduplicated ``(token, replacement)`` pairs ordered longest-first.

    Returns:
      Ordered tuple of ``(sensitive_token, redaction_placeholder)`` pairs.
    """
    seen: Set[str] = set()
    pairs: List[Tuple[str, str]] = []
    sources: Tuple[Tuple[Tuple[str, ...], str], ...] = (
        (self.remote_slugs, "[REDACTED_WORKSPACE]"),
        (self.workspace_names, "[REDACTED_WORKSPACE]"),
        (self.package_names, "[REDACTED_WORKSPACE]"),
        (self.usernames, "[REDACTED_USER]"),
    )
    for group, placeholder in sources:
      for raw in group:
        cleaned = str(raw or "").strip()
        low = cleaned.lower()
        if len(cleaned) < 3 or low in _GENERIC_IDENTIFIERS or low in seen:
          continue
        seen.add(low)
        pairs.append((cleaned, placeholder))
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return tuple(pairs)


def extract_manifest_package_names(workspace_dir: str) -> List[str]:
  """Parse top-level package names from common project manifests read-only.

  Args:
    workspace_dir: Path to the project root directory to inspect.

  Returns:
    List of extracted package or module name tokens.
  """
  names: List[str] = []
  if not os.path.isdir(workspace_dir):
    return names

  pyproject = os.path.join(workspace_dir, "pyproject.toml")
  if os.path.isfile(pyproject):
    try:
      with open(pyproject, "r", encoding="utf-8") as fh:
        match = _TOML_NAME_RE.search(fh.read())
      if match:
        names.append(match.group(1).strip())
    except (OSError, UnicodeDecodeError):
      pass

  pkg_json = os.path.join(workspace_dir, "package.json")
  if os.path.isfile(pkg_json):
    try:
      with open(pkg_json, "r", encoding="utf-8") as fh:
        data = json.load(fh)
      if isinstance(data, dict) and isinstance(data.get("name"), str):
        raw_name = data["name"].strip()
        names.append(raw_name)
        if raw_name.startswith("@") and "/" in raw_name:
          scope_part, pkg_part = raw_name[1:].split("/", 1)
          names.extend([scope_part, pkg_part])
    except (OSError, UnicodeDecodeError, ValueError):
      pass

  cargo = os.path.join(workspace_dir, "Cargo.toml")
  if os.path.isfile(cargo):
    try:
      with open(cargo, "r", encoding="utf-8") as fh:
        match = _TOML_NAME_RE.search(fh.read())
      if match:
        names.append(match.group(1).strip())
    except (OSError, UnicodeDecodeError):
      pass

  pubspec = os.path.join(workspace_dir, "pubspec.yaml")
  if os.path.isfile(pubspec):
    try:
      with open(pubspec, "r", encoding="utf-8") as fh:
        match = _YAML_NAME_RE.search(fh.read())
      if match:
        names.append(match.group(1).strip())
    except (OSError, UnicodeDecodeError):
      pass

  gomod = os.path.join(workspace_dir, "go.mod")
  if os.path.isfile(gomod):
    try:
      with open(gomod, "r", encoding="utf-8") as fh:
        match = _GO_MOD_RE.search(fh.read())
      if match:
        mod_path = match.group(1).strip()
        names.append(mod_path)
        parts = [p for p in mod_path.split("/") if p]
        if len(parts) >= 2:
          names.append(f"{parts[-2]}/{parts[-1]}")
          names.append(parts[-1])
    except (OSError, UnicodeDecodeError):
      pass

  return names


_extract_manifest_package_names = extract_manifest_package_names


def _extract_git_remote_slugs(workspace_dir: str) -> List[str]:
  """Read ``git remote -v`` slugs from ``workspace_dir`` safely with a 5s timeout."""
  if not os.path.isdir(workspace_dir):
    return []
  try:
    res = subprocess.run(
        ["git", "-C", workspace_dir, "remote", "-v"],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
  except (OSError, subprocess.TimeoutExpired):
    return []
  if res.returncode != 0 or not res.stdout:
    return []

  slugs: List[str] = []
  for line in res.stdout.splitlines():
    parts = line.split()
    if len(parts) < 2:
      continue
    remote_url = parts[1].strip()
    match = _GIT_REMOTE_URL_RE.search(remote_url)
    if match:
      org, repo = match.group(1).strip(), match.group(2).strip()
      full_slug = f"{org}/{repo}"
      if full_slug.lower() == "hedges333/makeflow-skill":
        continue
      slugs.extend([full_slug, org, repo])
  return slugs


def collect_workspace_identifiers(
    *,
    workspace_dir: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> WorkspaceIdentifierContext:
  """Collect dynamic private identifiers from the active workspace and environment.

  Args:
    workspace_dir: Optional active repository root directory.
    env: Optional environment dictionary override (defaults to ``os.environ``).

  Returns:
    Frozen ``WorkspaceIdentifierContext`` containing normalized identifier sets.
  """
  active_env = env if env is not None else dict(os.environ)
  usernames: List[str] = []
  for key in ("USER", "LOGNAME", "USERNAME"):
    val = str(active_env.get(key) or "").strip()
    if val and len(val) >= 3 and val.lower() not in _GENERIC_IDENTIFIERS:
      if val not in usernames:
        usernames.append(val)

  workspace_names: List[str] = []
  remote_slugs: List[str] = []
  package_names: List[str] = []

  if workspace_dir and isinstance(workspace_dir, str) and workspace_dir.strip():
    norm_ws = os.path.normpath(os.path.abspath(workspace_dir.strip()))
    base = os.path.basename(norm_ws)
    if base and len(base) >= 3 and base.lower() not in _GENERIC_IDENTIFIERS:
      workspace_names.append(base)
    for slug in _extract_git_remote_slugs(norm_ws):
      if slug and len(slug) >= 3 and slug.lower() not in _GENERIC_IDENTIFIERS:
        if slug not in remote_slugs:
          remote_slugs.append(slug)
    for pkg in _extract_manifest_package_names(norm_ws):
      if pkg and len(pkg) >= 3 and pkg.lower() not in _GENERIC_IDENTIFIERS:
        if pkg not in package_names:
          package_names.append(pkg)

  return WorkspaceIdentifierContext(
      workspace_names=tuple(workspace_names),
      remote_slugs=tuple(remote_slugs),
      usernames=tuple(usernames),
      package_names=tuple(package_names),
  )


@dataclass(frozen=True)
class RedactionFinding:
  """Immutable record of one privacy redaction applied to outgoing prose.

  Attributes:
    category: Detector category (``token``, ``path``, ``email``, ``url``,
      ``ip``, ``uuid``, or ``workspace``).
    replacement: Redaction placeholder written into the sanitized output.
    field: Optional logical field name (for example ``title`` or ``body``).
    count: Number of occurrences replaced under this finding.
  """

  category: str
  replacement: str
  field: str = "text"
  count: int = 1

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this redaction finding to a JSON-safe dictionary without raw secrets.

    Returns:
      Dictionary containing ``category``, ``replacement``, ``field``, and ``count``.
    """
    return {
        "category": self.category,
        "replacement": self.replacement,
        "field": self.field,
        "count": self.count,
    }


@dataclass(frozen=True)
class SanitizationResult:
  """Immutable output of scrubbing one text string through ``PrivacySanitizer``.

  Attributes:
    sanitized_text: Scrubbed text safe for preview and approved submission.
    findings: Ordered tuple of ``RedactionFinding`` records.
  """

  sanitized_text: str
  findings: Tuple[RedactionFinding, ...]

  @property
  def redaction_count(self) -> int:
    """Return total individual occurrences redacted across all findings.

    Returns:
      Non-negative integer count of redacted tokens.
    """
    return sum(f.count for f in self.findings)


class PrivacySanitizer:
  """Deterministic workspace-aware prose scrubber and human preview renderer (GH-394)."""

  def __init__(
      self,
      workspace_context: Optional[WorkspaceIdentifierContext] = None,
      *,
      allowlisted_url_prefixes: Sequence[str] = _PUBLIC_ALLOWLIST_URL_PREFIXES,
  ) -> None:
    """Initialize PrivacySanitizer with optional workspace identifier context.

    Args:
      workspace_context: Optional ``WorkspaceIdentifierContext`` describing
        dynamic local identifiers to scrub.
      allowlisted_url_prefixes: Public URL prefixes preserved during URL
        redaction.
    """
    self.workspace_context = workspace_context or WorkspaceIdentifierContext()
    self.allowlisted_url_prefixes = tuple(allowlisted_url_prefixes)

  def _is_allowlisted_url(self, url: str) -> bool:
    """Return True if ``url`` structurally matches an allowlisted public host and path."""
    try:
      parsed = urllib.parse.urlsplit(url)
    except ValueError:
      return False
    if not parsed.scheme or not parsed.netloc:
      return False
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
      return False
    cand_scheme = parsed.scheme.lower()
    cand_netloc = parsed.netloc.lower()
    cand_path = parsed.path or ""

    for prefix in self.allowlisted_url_prefixes:
      try:
        pref = urllib.parse.urlsplit(prefix)
      except ValueError:
        continue
      if cand_scheme != pref.scheme.lower() or cand_netloc != pref.netloc.lower():
        continue
      pref_path = pref.path.rstrip("/")
      if not pref_path:
        return True
      if cand_path == pref_path or cand_path.startswith(pref_path + "/"):
        return True
    return False

  def scrub_text(self, text: str, *, field: str = "text") -> SanitizationResult:
    """Scrub sensitive patterns and workspace-derived identifiers from ``text``.

    Args:
      text: Input prose string to sanitize.
      field: Logical field label attached to each ``RedactionFinding``.

    Returns:
      Frozen ``SanitizationResult`` with scrubbed text and redaction findings.
    """
    current = str(text or "")
    counts: Dict[Tuple[str, str], int] = {}

    def _record(category: str, replacement: str, n: int = 1) -> None:
      if n > 0:
        key = (category, replacement)
        counts[key] = counts.get(key, 0) + n

    # 1. API keys and bearer tokens
    for pat in _TOKEN_PATTERNS:
      current, n = pat.subn("[REDACTED_TOKEN]", current)
      _record("token", "[REDACTED_TOKEN]", n)

    # 2. URLs (including SCP-style git@host:org/repo) and private domains BEFORE emails
    def _replace_url(match: re.Match) -> str:
      raw_tok, suffix = _strip_trailing_punctuation(match.group(0))
      if self._is_allowlisted_url(raw_tok):
        return match.group(0)
      _record("url", "[REDACTED_URL]", 1)
      return "[REDACTED_URL]" + suffix

    current = _URL_RE.sub(_replace_url, current)
    current, n = _PRIVATE_DOMAIN_RE.subn("[REDACTED_URL]", current)
    _record("url", "[REDACTED_URL]", n)

    # 3. Absolute Unix, tilde home, and Windows paths (backslash or forward-slash)
    def _replace_path(match: re.Match) -> str:
      _, suffix = _strip_trailing_punctuation(match.group(0))
      _record("path", "[REDACTED_PATH]", 1)
      return "[REDACTED_PATH]" + suffix

    current = _UNIX_PATH_RE.sub(_replace_path, current)
    current = _TILDE_PATH_RE.sub(_replace_path, current)
    current = _WINDOWS_PATH_RE.sub(_replace_path, current)

    # 4. Emails
    current, n = _EMAIL_RE.subn("[REDACTED_EMAIL]", current)
    _record("email", "[REDACTED_EMAIL]", n)

    # 5. IPv4 and validated IPv6 addresses (preserving C++/Rust :: scope syntax)
    current, n = _IPV4_RE.subn("[REDACTED_IP]", current)
    _record("ip", "[REDACTED_IP]", n)

    def _replace_ipv6(match: re.Match) -> str:
      candidate = match.group(0)
      if ":" not in candidate:
        return candidate
      if "::" not in candidate and candidate.count(":") < 3:
        return candidate
      if not any(ch.isdigit() for ch in candidate):
        return candidate
      try:
        ipaddress.IPv6Address(candidate)
      except ValueError:
        return candidate
      _record("ip", "[REDACTED_IP]", 1)
      return "[REDACTED_IP]"

    current = _IPV6_CANDIDATE_RE.sub(_replace_ipv6, current)

    # 6. UUIDs
    current, n = _UUID_RE.subn("[REDACTED_UUID]", current)
    _record("uuid", "[REDACTED_UUID]", n)

    # 7. Dynamic workspace-derived identifiers
    for token, placeholder in self.workspace_context.all_sensitive_tokens():
      pattern = re.compile(
          rf"(?<![A-Za-z0-9_]){re.escape(token)}(?![A-Za-z0-9_])",
          re.IGNORECASE,
      )
      current, n = pattern.subn(placeholder, current)
      _record("workspace", placeholder, n)

    findings = tuple(
        RedactionFinding(
            category=cat,
            replacement=repl,
            field=field,
            count=cnt,
        )
        for (cat, repl), cnt in sorted(counts.items())
    )
    return SanitizationResult(sanitized_text=current, findings=findings)

  def scrub_issue_fields(
      self,
      *,
      title: str,
      body: str,
  ) -> Tuple[str, str, Tuple[RedactionFinding, ...]]:
    """Scrub both title and Markdown body of an outgoing upstream issue.

    Args:
      title: Candidate GitHub issue title.
      body: Candidate GitHub issue Markdown body.

    Returns:
      Tuple ``(sanitized_title, sanitized_body, combined_findings)``.
    """
    title_res = self.scrub_text(title, field="title")
    body_res = self.scrub_text(body, field="body")
    return (
        title_res.sanitized_text,
        body_res.sanitized_text,
        title_res.findings + body_res.findings,
    )

  def format_human_preview(
      self,
      *,
      title: str,
      body: str,
      findings: Sequence[RedactionFinding],
      repo: str,
      labels: Sequence[str] = (),
      payload_kind: str = "upstream-submit",
  ) -> str:
    """Render a clear human preview of an outgoing payload before ``--approved``.

    Args:
      title: Sanitized GitHub issue title.
      body: Sanitized GitHub issue Markdown body.
      findings: Sequence of ``RedactionFinding`` items applied to the payload.
      repo: Destination GitHub ``owner/repo`` slug.
      labels: Target issue labels.
      payload_kind: Command kind label (for example ``upstream-submit`` or
        ``upstream-feedback``).

    Returns:
      Formatted multi-line preview string showing exact outgoing content and
      redaction summary.
    """
    total_redactions = sum(f.count for f in findings)
    lines: List[str] = [
        f"=== Upstream Privacy Airlock Preview ({payload_kind}) ===",
        f"Target Repository: {repo}",
        f"Labels: {', '.join(labels) if labels else 'none'}",
        f"Title: {title}",
        f"Redactions Applied: {total_redactions}",
    ]
    if findings:
      for finding in findings:
        lines.append(
            f"  - [{finding.field}] {finding.category}: replaced {finding.count} item(s) with {finding.replacement}"
        )
    else:
      lines.append("  - None detected.")
    lines.extend(
        [
            "--- Exact Sanitized Body ---",
            body.rstrip(),
            "----------------------------",
            "Re-run with --approved to submit this exact sanitized payload via gh issue create.",
        ]
    )
    return "\n".join(lines) + "\n"

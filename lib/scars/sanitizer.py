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
import subprocess
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union
import urllib.parse

TELEMETRY_EXPORT_SCHEMA_VERSION = 1

ALLOWED_TELEMETRY_TIERS: Tuple[str, ...] = ("core-md", "bundled")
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
    r"^SCAR-(?:LOCAL|USER|CUSTOM)-", re.IGNORECASE
)
_BUNDLED_SCAR_ID_RE = re.compile(
    r"^SCAR-(?:LANG-[A-Z0-9]+-)?[A-Z0-9]+-\d{2,5}$"
)
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9._+-]{1,32}$")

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


def is_bundled_export_scar_id(scar_id: str) -> bool:
  """Return True only when ``scar_id`` is a valid Tier 1a/1b/2 bundled scar ID.

  Args:
    scar_id: Candidate scar identifier string.

  Returns:
    True if ``scar_id`` matches bundled canonical patterns and is not a
    ``SCAR-LOCAL-*``, ``SCAR-USER-*``, or ``SCAR-CUSTOM-*`` identifier.
  """
  norm = str(scar_id or "").strip().upper()
  if not norm or _PRIVATE_SCAR_PREFIX_RE.match(norm):
    return False
  return bool(_BUNDLED_SCAR_ID_RE.fullmatch(norm))


def validate_telemetry_export_payload(payload: Any) -> List[str]:
  """Validate a telemetry export dictionary against the strict privacy allowlist.

  Args:
    payload: Candidate JSON export dictionary.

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
    if not isinstance(sid, str) or not is_bundled_export_scar_id(sid):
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
) -> Dict[str, Any]:
  """Build a strict allowlist-only aggregate telemetry export for bundled scars.

  Strips all ``SCAR-LOCAL-*``, ``SCAR-USER-*``, and ``SCAR-CUSTOM-*`` IDs,
  workspace paths, repo names, git remotes, ticket IDs, and free text by
  construction.

  Args:
    source: Either a ``ScarTelemetryStore`` instance or a precomputed stats
      dictionary returned by ``ScarTelemetryStore.compute_stats()``.
    makeflow_version: Installed Makeflow version string.

  Returns:
    Validated allowlist-only export dictionary.

  Raises:
    ValueError: If ``source`` is unsupported or resulting export fails
      allowlist validation.
  """
  if hasattr(source, "compute_stats") and callable(source.compute_stats):
    raw_stats = source.compute_stats(tier="all")
  elif isinstance(source, dict):
    raw_stats = source
  else:
    raise ValueError(
        "source must be a ScarTelemetryStore or a compute_stats() dictionary."
    )

  raw_ver = str(makeflow_version or "unknown").strip()
  safe_ver = raw_ver if _SAFE_VERSION_RE.fullmatch(raw_ver) else "unknown"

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
      if not is_bundled_export_scar_id(sid):
        continue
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
  errors = validate_telemetry_export_payload(payload)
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

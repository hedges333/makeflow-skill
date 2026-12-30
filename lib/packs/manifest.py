"""Unified Scar Pack manifest schema, path containment, and SHA-256 hashing (GH-680).

Defines immutable value objects and fail-fast validation for ``pack.json``
manifests stored in ``.workflow/packs/<pack>/``, ``{agent_data}/packs/<pack>/``,
``{plugin_root}/packs/<pack>/``, Git submodules, or shared directories.
"""

from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import urlparse

from lib.guards.semgrep_guard import CONFIG_EXTENSION_TO_LANGUAGE
from lib.packs.tool_guards import (
    MAX_PACK_TOOL_GUARDS,
    MAX_TOOL_GUARD_NESTING_DEPTH,
    MAX_TOOL_GUARD_PATTERN_LEN,
    MAX_TOOL_GUARD_QUANTIFIER_BOUND,
    TOOL_GUARD_ENFORCED_BY_PREFIX,
    VALID_TOOL_GUARD_ACTIONS,
    VALID_TOOL_GUARD_TARGETS,
    PackToolGuardSpec,
    validate_tool_guards_list,
)
from lib.scars.ontology import VALID_SCAR_LANGUAGES

PACK_MANIFEST_FILENAME = "pack.json"

VALID_PACK_KINDS: Tuple[str, ...] = (
    "compliance",
    "application_mcp",
    "domain",
)

VALID_WATCHLIST_DOC_ROLES: Tuple[str, ...] = (
    "normative",
    "revision_watch",
    "companion_profile",
    "reference",
)

PACK_LANGUAGE_ALIASES: Mapping[str, str] = MappingProxyType({
    "c++": "cpp",
    "cxx": "cpp",
    "cc": "cpp",
    "c#": "csharp",
    "cs": "csharp",
    ".net": "dotnet",
    "d": "dlang",
    "flutter": "dart",
    "godot": "gdscript",
    "golang": "go",
    "js": "javascript",
    "node": "javascript",
    "nodejs": "javascript",
    "kt": "kotlin",
    "py": "python",
    "rb": "ruby",
    "rs": "rust",
    "sh": "bash",
    "shell": "bash",
    "ts": "typescript",
    "pwsh": "powershell",
    "ps1": "powershell",
    "pg": "postgresql",
    "postgres": "postgresql",
    "plpgsql": "postgresql",
    "psql": "postgresql",
    "sqlite3": "sqlite",
    "docker": "dockerfile",
    "tf": "terraform",
    "yml": "yaml",
    "htm": "html",
})

VALID_PACK_LANGUAGES: FrozenSet[str] = frozenset(VALID_SCAR_LANGUAGES) | frozenset(
    CONFIG_EXTENSION_TO_LANGUAGE.values()
)

_PACK_ID_RE = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,63}\Z")
_SEMVER_RE = re.compile(
    r"\A\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?\Z"
)
_REPO_SLUG_RE = re.compile(r"\A[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
_SHA256_HEX_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_COMMIT_SHA_RE = re.compile(r"\A[0-9a-fA-F]{7,64}\Z")
_ALLOWED_DOC_SCHEMES = frozenset({"https", "http"})


class PackValidationError(ValueError):
  """Raised when a Scar Pack manifest, configuration, or discovery target is invalid.

  Attributes:
    errors: Tuple of human-readable validation error strings.
  """

  def __init__(self, message: str, *, errors: Sequence[str] = ()) -> None:
    """Initializes a PackValidationError with a summary message and error list.

    Args:
      message: Primary Simple English error summary.
      errors: Optional sequence of individual validation error strings.
    """
    super().__init__(message)
    self.errors: Tuple[str, ...] = tuple(errors) if errors else (message,)


@dataclass(frozen=True)
class PackGateSpec:
  """Immutable declaration of one custom deterministic pack gate.

  Attributes:
    id: Unique lowercase slug identifying the gate inside the pack.
    command: Single-line shell command string or tuple of argv strings.
    script: Optional pack-relative POSIX path to a checker script inside the pack.
    languages: Optional tuple of canonical languages scoping this gate.
    description: Optional concise description of what the gate checks.
    timeout_seconds: Finite positive execution timeout in seconds.
  """

  id: str
  command: Union[str, Tuple[str, ...]]
  script: Optional[str] = None
  languages: Tuple[str, ...] = ()
  description: str = ""
  timeout_seconds: float = 60.0

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the gate declaration to a JSON-compatible dictionary.

    Returns:
      Dictionary matching canonical ``pack.json`` gate field names.
    """
    payload: Dict[str, Any] = {
        "id": self.id,
        "command": (
            list(self.command)
            if isinstance(self.command, tuple)
            else self.command
        ),
        "timeoutSeconds": self.timeout_seconds,
    }
    if self.script is not None:
      payload["script"] = self.script
    if self.languages:
      payload["languages"] = list(self.languages)
    if self.description:
      payload["description"] = self.description
    return payload


@dataclass(frozen=True)
class PackWaiverPolicy:
  """Immutable deviation and waiver policy declared by a compliance pack.

  Attributes:
    allowed: Whether rule waivers are permitted for this pack.
    require_rationale: Whether every waiver must record a rationale.
    require_approver: Whether every waiver must record an approving human authority.
    max_duration_days: Optional maximum waiver validity window in days.
    non_waivable_rules: Tuple of rule IDs that cannot be waived.
  """

  allowed: bool = True
  require_rationale: bool = True
  require_approver: bool = True
  max_duration_days: Optional[int] = None
  non_waivable_rules: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the waiver policy to a JSON-compatible dictionary.

    Returns:
      Dictionary matching canonical ``pack.json`` ``waiverPolicy`` fields.
    """
    payload: Dict[str, Any] = {
        "allowed": self.allowed,
        "requireRationale": self.require_rationale,
        "requireApprover": self.require_approver,
        "nonWaivableRules": list(self.non_waivable_rules),
    }
    if self.max_duration_days is not None:
      payload["maxDurationDays"] = self.max_duration_days
    return payload


@dataclass(frozen=True)
class WatchlistRepo:
  """Immutable upstream GitHub repository entry in a pack watchlist.

  Attributes:
    repo: Repository slug in ``owner/name`` format.
    last_reviewed_tag: Optional last-reviewed release tag string.
    last_reviewed_commit: Optional last-reviewed hexadecimal commit SHA.
    branch: Optional tracked branch name.
  """

  repo: str
  last_reviewed_tag: Optional[str] = None
  last_reviewed_commit: Optional[str] = None
  branch: Optional[str] = None

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the watched repository entry to a dictionary.

    Returns:
      Dictionary with ``repo`` and any populated optional fields.
    """
    payload: Dict[str, Any] = {"repo": self.repo}
    if self.last_reviewed_tag is not None:
      payload["last_reviewed_tag"] = self.last_reviewed_tag
    if self.last_reviewed_commit is not None:
      payload["last_reviewed_commit"] = self.last_reviewed_commit
    if self.branch is not None:
      payload["branch"] = self.branch
    return payload


@dataclass(frozen=True)
class WatchlistDoc:
  """Immutable upstream documentation URL entry in a pack watchlist.

  Attributes:
    url: Validated ``http`` or ``https`` documentation URL.
    etag: Optional stored HTTP ``ETag`` header value.
    last_modified: Optional stored HTTP ``Last-Modified`` string.
    content_sha256: Optional 64-hex SHA-256 content digest.
    role: Optional standards link role (``normative``, ``revision_watch``,
      ``companion_profile``, or ``reference``).
  """

  url: str
  etag: Optional[str] = None
  last_modified: Optional[str] = None
  content_sha256: Optional[str] = None
  role: Optional[str] = None

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the watched document entry to a dictionary.

    Returns:
      Dictionary with ``url`` and any populated snapshot headers, hashes, or role.
    """
    payload: Dict[str, Any] = {"url": self.url}
    if self.etag is not None:
      payload["etag"] = self.etag
    if self.last_modified is not None:
      payload["last_modified"] = self.last_modified
    if self.content_sha256 is not None:
      payload["content_sha256"] = self.content_sha256
    if self.role is not None:
      payload["role"] = self.role
    return payload


@dataclass(frozen=True)
class WatchlistSmokeProbe:
  """Immutable local binary smoke probe entry in a pack watchlist.

  Attributes:
    id: Unique lowercase slug identifying the probe.
    binary: Executable name or command token without newlines or traversal.
    args: Tuple of CLI arguments passed to the binary.
    expect_exit_code: Expected integer exit code (default ``0``).
    expect_stdout_regex: Optional validated regex pattern expected on stdout.
  """

  id: str
  binary: str
  args: Tuple[str, ...] = ()
  expect_exit_code: int = 0
  expect_stdout_regex: Optional[str] = None

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the smoke probe declaration to a dictionary.

    Returns:
      Dictionary matching canonical ``watchlist.smoke_probes`` entries.
    """
    payload: Dict[str, Any] = {
        "id": self.id,
        "binary": self.binary,
        "args": list(self.args),
        "expect_exit_code": self.expect_exit_code,
    }
    if self.expect_stdout_regex is not None:
      payload["expect_stdout_regex"] = self.expect_stdout_regex
    return payload


@dataclass(frozen=True)
class PackWatchlist:
  """Immutable upstream watchlist declaration for zero-LLM freshness checks.

  Attributes:
    upstream_repos: Tuple of watched upstream GitHub repository specs.
    upstream_docs: Tuple of watched upstream documentation URL specs.
    tested_versions: Tuple of ``(tool_name, version_range)`` pairs.
    last_verified_at: Optional ISO-8601 date or UTC timestamp string.
    review_cadence_days: Optional positive integer freshness cadence in days.
    smoke_probes: Tuple of optional local binary smoke probe declarations.
  """

  upstream_repos: Tuple[WatchlistRepo, ...] = ()
  upstream_docs: Tuple[WatchlistDoc, ...] = ()
  tested_versions: Tuple[Tuple[str, str], ...] = ()
  last_verified_at: Optional[str] = None
  review_cadence_days: Optional[int] = None
  smoke_probes: Tuple[WatchlistSmokeProbe, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the watchlist section to a JSON-compatible dictionary.

    Returns:
      Dictionary matching canonical ``pack.json`` ``watchlist`` fields.
    """
    payload: Dict[str, Any] = {
        "upstream_repos": [item.to_dict() for item in self.upstream_repos],
        "upstream_docs": [item.to_dict() for item in self.upstream_docs],
        "tested_versions": dict(self.tested_versions),
        "smoke_probes": [probe.to_dict() for probe in self.smoke_probes],
    }
    if self.last_verified_at is not None:
      payload["last_verified_at"] = self.last_verified_at
    if self.review_cadence_days is not None:
      payload["review_cadence_days"] = self.review_cadence_days
    return payload


@dataclass(frozen=True)
class PackManifest:
  """Immutable validated representation of a Scar Pack ``pack.json`` manifest.

  Attributes:
    id: Unique canonical pack identifier slug.
    name: Human-readable display name.
    kind: Pack category (``"compliance"``, ``"application_mcp"``, or ``"domain"``).
    version: Validated SemVer version string.
    languages: Deduplicated tuple of canonical lowercase language keys (non-empty
      for compliance/domain packs; optional for ``application_mcp`` packs that
      declare non-empty ``applications``).
    license: Non-empty SPDX or proprietary license identifier.
    manifest_sha256: Deterministic SHA-256 hex digest of canonical manifest JSON.
    applications: Optional deduplicated tuple of lowercase application slugs
      (for example ``("blender",)`` or ``("godot",)``).
    description: Optional concise pack description.
    rules_dir: Optional pack-relative POSIX path to Semgrep rules directory.
    gates: Tuple of validated custom gate declarations.
    critic_rubric: Optional pack-relative POSIX path to Target 40 critic rubric file.
    waiver_policy: Optional validated ``PackWaiverPolicy`` specification.
    watchlist: Optional validated ``PackWatchlist`` specification.
    tool_guards: Tuple of validated declarative ``PreToolUse`` toolGuard specs.
  """

  id: str
  name: str
  kind: str
  version: str
  languages: Tuple[str, ...]
  license: str
  manifest_sha256: str
  applications: Tuple[str, ...] = ()
  description: str = ""
  rules_dir: Optional[str] = None
  gates: Tuple[PackGateSpec, ...] = ()
  critic_rubric: Optional[str] = None
  waiver_policy: Optional[PackWaiverPolicy] = None
  watchlist: Optional[PackWatchlist] = None
  tool_guards: Tuple[PackToolGuardSpec, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the validated manifest to a JSON-compatible dictionary.

    Returns:
      Dictionary containing manifest fields plus ``manifestSha256``.
    """
    payload: Dict[str, Any] = {
        "id": self.id,
        "name": self.name,
        "kind": self.kind,
        "version": self.version,
        "languages": list(self.languages),
        "license": self.license,
        "manifestSha256": self.manifest_sha256,
    }
    if self.applications:
      payload["applications"] = list(self.applications)
    if self.description:
      payload["description"] = self.description
    if self.rules_dir is not None:
      payload["rulesDir"] = self.rules_dir
    if self.gates:
      payload["gates"] = [gate.to_dict() for gate in self.gates]
    if self.critic_rubric is not None:
      payload["criticRubric"] = self.critic_rubric
    if self.waiver_policy is not None:
      payload["waiverPolicy"] = self.waiver_policy.to_dict()
    if self.watchlist is not None:
      payload["watchlist"] = self.watchlist.to_dict()
    if self.tool_guards:
      payload["toolGuards"] = [guard.to_dict() for guard in self.tool_guards]
    return payload


def normalize_pack_language(raw_language: str) -> Optional[str]:
  """Normalizes a language token or alias to a canonical pack language key.

  Args:
    raw_language: Raw language identifier or alias string.

  Returns:
    Canonical lowercase language key in ``VALID_PACK_LANGUAGES``, or ``None``
    when the token is blank or unrecognized.
  """
  if not isinstance(raw_language, str):
    return None
  cleaned = raw_language.strip().lower()
  if not cleaned or "\n" in cleaned or "\r" in cleaned:
    return None
  canonical = PACK_LANGUAGE_ALIASES.get(cleaned, cleaned)
  if canonical in VALID_PACK_LANGUAGES:
    return canonical
  return None


def compute_manifest_sha256(manifest_data: Mapping[str, Any]) -> str:
  """Computes a deterministic SHA-256 hex digest over canonical manifest JSON.

  Serializes ``manifest_data`` with sorted keys, compact separators, and strict
  ASCII encoding (``allow_nan=False``) so whitespace and key ordering changes
  never alter the verification receipt digest.

  Args:
    manifest_data: Parsed JSON object dictionary from ``pack.json``.

  Returns:
    64-character lowercase hexadecimal SHA-256 digest string.

  Raises:
    TypeError: If ``manifest_data`` is not a mapping.
    ValueError: If ``manifest_data`` contains non-JSON-serializable values.
  """
  if not isinstance(manifest_data, Mapping):
    raise TypeError("manifest_data must be a mapping.")
  canonical = json.dumps(
      dict(manifest_data),
      sort_keys=True,
      separators=(",", ":"),
      ensure_ascii=True,
      allow_nan=False,
  ).encode("utf-8")
  return hashlib.sha256(canonical).hexdigest()


def _is_strict_int(value: object) -> bool:
  """Returns True when ``value`` is an integer and not a bool."""
  return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: object) -> bool:
  """Returns True when ``value`` is a finite int or float and not a bool."""
  if isinstance(value, bool):
    return False
  if not isinstance(value, (int, float)):
    return False
  return math.isfinite(float(value))


def _validate_non_empty_str(
    value: object,
    field_name: str,
    errors: List[str],
    *,
    single_line: bool = True,
) -> Optional[str]:
  """Validates a required non-empty string field."""
  if not isinstance(value, str) or not value.strip():
    errors.append(f"Field '{field_name}' must be a non-empty string.")
    return None
  if single_line and ("\n" in value or "\r" in value):
    errors.append(f"Field '{field_name}' must not contain newline characters.")
    return None
  return value.strip()


def _validate_languages_list(
    raw_langs: object,
    field_name: str,
    errors: List[str],
    *,
    allow_empty: bool = False,
) -> Tuple[str, ...]:
  """Validates and normalizes a list of canonical pack language identifiers."""
  if not isinstance(raw_langs, list):
    errors.append(f"Field '{field_name}' must be a list of language strings.")
    return ()
  if not raw_langs and not allow_empty:
    errors.append(f"Field '{field_name}' must contain at least one language.")
    return ()
  normalized: List[str] = []
  seen = set()
  for idx, item in enumerate(raw_langs):
    if not isinstance(item, str) or not item.strip():
      errors.append(f"Field '{field_name}[{idx}]' must be a non-empty string.")
      continue
    if "\n" in item or "\r" in item:
      errors.append(
          f"Field '{field_name}[{idx}]' must not contain newline characters."
      )
      continue
    canonical = normalize_pack_language(item)
    if canonical is None:
      errors.append(
          f"Field '{field_name}[{idx}]' contains unsupported language '{item.strip()}'."
      )
      continue
    if canonical not in seen:
      seen.add(canonical)
      normalized.append(canonical)
  return tuple(normalized)


def _validate_applications_list(
    raw_apps: object,
    field_name: str,
    errors: List[str],
) -> Tuple[str, ...]:
  """Validates and normalizes an optional list of lowercase application slugs."""
  if raw_apps is None:
    return ()
  if not isinstance(raw_apps, list):
    errors.append(
        f"Field '{field_name}' must be a list of lowercase application slugs."
    )
    return ()
  normalized: List[str] = []
  seen = set()
  for idx, item in enumerate(raw_apps):
    if not isinstance(item, str) or not item.strip():
      errors.append(f"Field '{field_name}[{idx}]' must be a non-empty string.")
      continue
    if "\n" in item or "\r" in item or "\x00" in item:
      errors.append(
          f"Field '{field_name}[{idx}]' must not contain control characters."
      )
      continue
    slug = item.strip().lower()
    if not _PACK_ID_RE.fullmatch(slug):
      errors.append(
          f"Field '{field_name}[{idx}]' contains invalid application slug "
          f"'{item.strip()}'. Expected lowercase pattern [a-z0-9][a-z0-9._-]*."
      )
      continue
    if slug not in seen:
      seen.add(slug)
      normalized.append(slug)
  return tuple(normalized)


def _validate_contained_relpath(
    raw_path: object,
    field_name: str,
    pack_root: Optional[Path],
    errors: List[str],
    *,
    expect_dir: bool = False,
    expect_file: bool = False,
) -> Optional[str]:
  """Validates a pack-relative POSIX path and enforces containment within ``pack_root``."""
  if not isinstance(raw_path, str) or not raw_path.strip():
    errors.append(f"Field '{field_name}' must be a non-empty relative path.")
    return None
  if "\x00" in raw_path or "\n" in raw_path or "\r" in raw_path:
    errors.append(
        f"Field '{field_name}' must not contain NUL or newline characters."
    )
    return None
  cleaned = raw_path.strip().replace("\\", "/")
  if os.path.isabs(cleaned) or cleaned.startswith("/") or ":" in cleaned.split("/")[0]:
    errors.append(
        f"Field '{field_name}' must be a relative path inside the pack directory."
    )
    return None
  segments = [seg for seg in cleaned.split("/") if seg and seg != "."]
  if not segments or ".." in segments:
    errors.append(
        f"Field '{field_name}' must stay inside the pack directory without '..' traversal."
    )
    return None
  norm_rel = "/".join(segments)

  if pack_root is not None:
    resolved_root = pack_root.resolve()
    candidate = (resolved_root / norm_rel).resolve()
    if not candidate.is_relative_to(resolved_root):
      errors.append(
          f"Field '{field_name}' resolves outside the pack root directory."
      )
      return None
    if expect_dir and not candidate.is_dir():
      errors.append(
          f"Field '{field_name}' references missing directory '{norm_rel}'."
      )
      return None
    if expect_file and not candidate.is_file():
      errors.append(
          f"Field '{field_name}' references missing file '{norm_rel}'."
      )
      return None
  return norm_rel


def _validate_gates(
    raw_gates: object,
    pack_root: Optional[Path],
    errors: List[str],
) -> Tuple[PackGateSpec, ...]:
  """Validates optional ``gates`` declarations."""
  if raw_gates is None:
    return ()
  if not isinstance(raw_gates, list):
    errors.append("Field 'gates' must be a list of gate objects.")
    return ()

  gates: List[PackGateSpec] = []
  seen_ids = set()
  for idx, entry in enumerate(raw_gates):
    prefix = f"gates[{idx}]"
    if not isinstance(entry, Mapping):
      errors.append(f"Field '{prefix}' must be an object.")
      continue
    raw_id = entry.get("id")
    if not isinstance(raw_id, str) or not _PACK_ID_RE.fullmatch(raw_id):
      errors.append(
          f"Field '{prefix}.id' must match lowercase slug pattern [a-z0-9][a-z0-9._-]*."
      )
      gate_id = ""
    else:
      gate_id = raw_id
      if gate_id in seen_ids:
        errors.append(f"Field '{prefix}.id' contains duplicate gate id '{gate_id}'.")
      seen_ids.add(gate_id)

    raw_cmd = entry.get("command")
    command: Union[str, Tuple[str, ...]] = ""
    if isinstance(raw_cmd, str):
      if not raw_cmd.strip() or "\n" in raw_cmd or "\r" in raw_cmd:
        errors.append(
            f"Field '{prefix}.command' must be a non-empty single-line string or argv list."
        )
      else:
        command = raw_cmd.strip()
    elif isinstance(raw_cmd, list) and raw_cmd:
      argv_items: List[str] = []
      argv_ok = True
      for arg_idx, token in enumerate(raw_cmd):
        if not isinstance(token, str) or not token.strip() or "\n" in token or "\r" in token:
          errors.append(
              f"Field '{prefix}.command[{arg_idx}]' must be a non-empty single-line string."
          )
          argv_ok = False
        else:
          argv_items.append(token)
      if argv_ok:
        command = tuple(argv_items)
    else:
      errors.append(
          f"Field '{prefix}.command' must be a non-empty single-line string or argv list."
      )

    script_rel: Optional[str] = None
    if "script" in entry and entry.get("script") is not None:
      script_rel = _validate_contained_relpath(
          entry.get("script"),
          f"{prefix}.script",
          pack_root,
          errors,
          expect_file=True,
      )

    gate_langs: Tuple[str, ...] = ()
    if "languages" in entry and entry.get("languages") is not None:
      gate_langs = _validate_languages_list(
          entry.get("languages"),
          f"{prefix}.languages",
          errors,
          allow_empty=False,
      )

    description = ""
    if "description" in entry and entry.get("description") is not None:
      if not isinstance(entry.get("description"), str):
        errors.append(f"Field '{prefix}.description' must be a string.")
      else:
        description = str(entry.get("description")).strip()

    timeout_val = 60.0
    if "timeoutSeconds" in entry and entry.get("timeoutSeconds") is not None:
      raw_timeout = entry.get("timeoutSeconds")
      if not _is_finite_number(raw_timeout) or float(raw_timeout) <= 0.0:
        errors.append(
            f"Field '{prefix}.timeoutSeconds' must be a finite positive number."
        )
      else:
        timeout_val = float(raw_timeout)

    if gate_id and command:
      gates.append(
          PackGateSpec(
              id=gate_id,
              command=command,
              script=script_rel,
              languages=gate_langs,
              description=description,
              timeout_seconds=timeout_val,
          )
      )
  return tuple(gates)


def _validate_waiver_policy(
    raw_policy: object, errors: List[str]
) -> Optional[PackWaiverPolicy]:
  """Validates optional ``waiverPolicy`` declaration."""
  if raw_policy is None:
    return None
  if not isinstance(raw_policy, Mapping):
    errors.append("Field 'waiverPolicy' must be an object.")
    return None

  def _bool_field(key: str, default: bool) -> bool:
    if key not in raw_policy or raw_policy.get(key) is None:
      return default
    val = raw_policy.get(key)
    if not isinstance(val, bool):
      errors.append(f"Field 'waiverPolicy.{key}' must be a boolean.")
      return default
    return val

  allowed = _bool_field("allowed", True)
  require_rationale = _bool_field("requireRationale", True)
  require_approver = _bool_field("requireApprover", True)

  max_days: Optional[int] = None
  if "maxDurationDays" in raw_policy and raw_policy.get("maxDurationDays") is not None:
    raw_days = raw_policy.get("maxDurationDays")
    if not _is_strict_int(raw_days) or int(raw_days) < 1:
      errors.append(
          "Field 'waiverPolicy.maxDurationDays' must be a positive integer."
      )
    else:
      max_days = int(raw_days)

  non_waivable: List[str] = []
  if "nonWaivableRules" in raw_policy and raw_policy.get("nonWaivableRules") is not None:
    raw_rules = raw_policy.get("nonWaivableRules")
    if not isinstance(raw_rules, list):
      errors.append("Field 'waiverPolicy.nonWaivableRules' must be a list of strings.")
    else:
      seen = set()
      for idx, item in enumerate(raw_rules):
        if not isinstance(item, str) or not item.strip() or "\n" in item or "\r" in item:
          errors.append(
              f"Field 'waiverPolicy.nonWaivableRules[{idx}]' must be a non-empty single-line string."
          )
          continue
        cleaned = item.strip()
        if cleaned not in seen:
          seen.add(cleaned)
          non_waivable.append(cleaned)

  return PackWaiverPolicy(
      allowed=allowed,
      require_rationale=require_rationale,
      require_approver=require_approver,
      max_duration_days=max_days,
      non_waivable_rules=tuple(non_waivable),
  )


def _validate_iso_date_or_timestamp(raw_val: object, field_name: str, errors: List[str]) -> Optional[str]:
  """Validates an ISO-8601 date or timestamp string."""
  if not isinstance(raw_val, str) or not raw_val.strip() or "\n" in raw_val or "\r" in raw_val:
    errors.append(f"Field '{field_name}' must be a valid ISO-8601 date or timestamp string.")
    return None
  cleaned = raw_val.strip()
  candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
  try:
    if "T" in candidate or " " in candidate:
      datetime.fromisoformat(candidate)
    else:
      date.fromisoformat(candidate)
  except ValueError:
    errors.append(f"Field '{field_name}' is not a valid ISO-8601 date or timestamp: '{cleaned}'.")
    return None
  return cleaned


def _validate_watchlist(
    raw_watchlist: object, errors: List[str]
) -> Optional[PackWatchlist]:
  """Validates optional ``watchlist`` upstream freshness metadata."""
  if raw_watchlist is None:
    return None
  if not isinstance(raw_watchlist, Mapping):
    errors.append("Field 'watchlist' must be an object.")
    return None

  repos: List[WatchlistRepo] = []
  raw_repos = raw_watchlist.get("upstream_repos")
  if raw_repos is not None:
    if not isinstance(raw_repos, list):
      errors.append("Field 'watchlist.upstream_repos' must be a list.")
    else:
      for idx, item in enumerate(raw_repos):
        prefix = f"watchlist.upstream_repos[{idx}]"
        if not isinstance(item, Mapping):
          errors.append(f"Field '{prefix}' must be an object.")
          continue
        raw_repo = item.get("repo")
        if not isinstance(raw_repo, str) or not _REPO_SLUG_RE.fullmatch(raw_repo):
          errors.append(
              f"Field '{prefix}.repo' must match 'owner/name' format."
          )
          continue
        tag_val: Optional[str] = None
        if item.get("last_reviewed_tag") is not None:
          tag_val = _validate_non_empty_str(
              item.get("last_reviewed_tag"), f"{prefix}.last_reviewed_tag", errors
          )
        commit_val: Optional[str] = None
        if item.get("last_reviewed_commit") is not None:
          raw_commit = item.get("last_reviewed_commit")
          if not isinstance(raw_commit, str) or not _COMMIT_SHA_RE.fullmatch(raw_commit):
            errors.append(
                f"Field '{prefix}.last_reviewed_commit' must be a 7 to 64 hex commit SHA."
            )
          else:
            commit_val = raw_commit.lower()
        branch_val: Optional[str] = None
        if item.get("branch") is not None:
          branch_val = _validate_non_empty_str(
              item.get("branch"), f"{prefix}.branch", errors
          )
        repos.append(
            WatchlistRepo(
                repo=raw_repo,
                last_reviewed_tag=tag_val,
                last_reviewed_commit=commit_val,
                branch=branch_val,
            )
        )

  docs: List[WatchlistDoc] = []
  raw_docs = raw_watchlist.get("upstream_docs")
  if raw_docs is not None:
    if not isinstance(raw_docs, list):
      errors.append("Field 'watchlist.upstream_docs' must be a list.")
    else:
      for idx, item in enumerate(raw_docs):
        prefix = f"watchlist.upstream_docs[{idx}]"
        if not isinstance(item, Mapping):
          errors.append(f"Field '{prefix}' must be an object.")
          continue
        raw_url = item.get("url")
        if not isinstance(raw_url, str) or not raw_url.strip() or "\n" in raw_url or "\r" in raw_url:
          errors.append(f"Field '{prefix}.url' must be a valid http or https URL.")
          continue
        cleaned_url = raw_url.strip()
        parsed = urlparse(cleaned_url)
        if parsed.scheme.lower() not in _ALLOWED_DOC_SCHEMES or not parsed.netloc:
          errors.append(
              f"Field '{prefix}.url' must use http or https scheme with a valid host."
          )
          continue
        etag_val: Optional[str] = None
        if item.get("etag") is not None:
          etag_val = _validate_non_empty_str(item.get("etag"), f"{prefix}.etag", errors)
        last_mod_val: Optional[str] = None
        if item.get("last_modified") is not None:
          last_mod_val = _validate_non_empty_str(
              item.get("last_modified"), f"{prefix}.last_modified", errors
          )
        sha_val: Optional[str] = None
        if item.get("content_sha256") is not None:
          raw_sha = item.get("content_sha256")
          if not isinstance(raw_sha, str) or not _SHA256_HEX_RE.fullmatch(raw_sha):
            errors.append(
                f"Field '{prefix}.content_sha256' must be a 64-character hex SHA-256 digest."
            )
          else:
            sha_val = raw_sha.lower()
        role_val: Optional[str] = None
        if item.get("role") is not None:
          raw_role = item.get("role")
          if (
              not isinstance(raw_role, str)
              or raw_role.strip() not in VALID_WATCHLIST_DOC_ROLES
          ):
            allowed = ", ".join(VALID_WATCHLIST_DOC_ROLES)
            errors.append(
                f"Field '{prefix}.role' must be one of: {allowed}."
            )
          else:
            role_val = raw_role.strip()
        docs.append(
            WatchlistDoc(
                url=cleaned_url,
                etag=etag_val,
                last_modified=last_mod_val,
                content_sha256=sha_val,
                role=role_val,
            )
        )

  tested_versions: List[Tuple[str, str]] = []
  raw_tested = raw_watchlist.get("tested_versions")
  if raw_tested is not None:
    if not isinstance(raw_tested, Mapping):
      errors.append("Field 'watchlist.tested_versions' must be an object mapping tool names to version strings.")
    else:
      for tool_key, ver_val in raw_tested.items():
        if not isinstance(tool_key, str) or not tool_key.strip() or "\n" in tool_key or "\r" in tool_key:
          errors.append("Field 'watchlist.tested_versions' keys must be non-empty single-line strings.")
          continue
        if not isinstance(ver_val, str) or not ver_val.strip() or "\n" in ver_val or "\r" in ver_val:
          errors.append(
              f"Field 'watchlist.tested_versions.{tool_key}' must be a non-empty single-line version string."
          )
          continue
        tested_versions.append((tool_key.strip(), ver_val.strip()))

  last_verified: Optional[str] = None
  if raw_watchlist.get("last_verified_at") is not None:
    last_verified = _validate_iso_date_or_timestamp(
        raw_watchlist.get("last_verified_at"),
        "watchlist.last_verified_at",
        errors,
    )

  cadence_days: Optional[int] = None
  if raw_watchlist.get("review_cadence_days") is not None:
    raw_cadence = raw_watchlist.get("review_cadence_days")
    if not _is_strict_int(raw_cadence) or int(raw_cadence) < 1:
      errors.append(
          "Field 'watchlist.review_cadence_days' must be a positive integer."
      )
    else:
      cadence_days = int(raw_cadence)

  probes: List[WatchlistSmokeProbe] = []
  raw_probes = raw_watchlist.get("smoke_probes")
  if raw_probes is not None:
    if not isinstance(raw_probes, list):
      errors.append("Field 'watchlist.smoke_probes' must be a list.")
    else:
      seen_probe_ids = set()
      for idx, item in enumerate(raw_probes):
        prefix = f"watchlist.smoke_probes[{idx}]"
        if not isinstance(item, Mapping):
          errors.append(f"Field '{prefix}' must be an object.")
          continue
        raw_pid = item.get("id")
        if not isinstance(raw_pid, str) or not _PACK_ID_RE.fullmatch(raw_pid):
          errors.append(
              f"Field '{prefix}.id' must match lowercase slug pattern [a-z0-9][a-z0-9._-]*."
          )
          continue
        if raw_pid in seen_probe_ids:
          errors.append(f"Field '{prefix}.id' contains duplicate probe id '{raw_pid}'.")
        seen_probe_ids.add(raw_pid)

        raw_binary = item.get("binary")
        binary_val: Optional[str] = None
        if (
            not isinstance(raw_binary, str)
            or not raw_binary
            or "\x00" in raw_binary
            or "\n" in raw_binary
            or "\r" in raw_binary
            or any(ch.isspace() for ch in raw_binary)
            or "/" in raw_binary
            or "\\" in raw_binary
            or ".." in raw_binary
            or raw_binary == "."
        ):
          errors.append(
              f"Field '{prefix}.binary' must be a bare executable name without"
              " path separators, traversal, whitespace, or NUL bytes."
          )
        else:
          binary_val = raw_binary
        raw_args = item.get("args", [])
        args_tuple: Tuple[str, ...] = ()
        if not isinstance(raw_args, list):
          errors.append(f"Field '{prefix}.args' must be a list of strings.")
        else:
          arg_items: List[str] = []
          for a_idx, a_val in enumerate(raw_args):
            if not isinstance(a_val, str) or "\n" in a_val or "\r" in a_val:
              errors.append(
                  f"Field '{prefix}.args[{a_idx}]' must be a single-line string."
              )
            else:
              arg_items.append(a_val)
          args_tuple = tuple(arg_items)

        expect_code = 0
        if item.get("expect_exit_code") is not None:
          raw_code = item.get("expect_exit_code")
          if not _is_strict_int(raw_code):
            errors.append(
                f"Field '{prefix}.expect_exit_code' must be an integer."
            )
          else:
            expect_code = int(raw_code)

        stdout_re: Optional[str] = None
        if item.get("expect_stdout_regex") is not None:
          raw_re = item.get("expect_stdout_regex")
          if not isinstance(raw_re, str) or not raw_re:
            errors.append(
                f"Field '{prefix}.expect_stdout_regex' must be a non-empty regex string."
            )
          else:
            try:
              re.compile(raw_re)
              stdout_re = raw_re
            except re.error as exc:
              errors.append(
                  f"Field '{prefix}.expect_stdout_regex' is invalid regex: {exc}"
              )

        if binary_val is not None:
          probes.append(
              WatchlistSmokeProbe(
                  id=raw_pid,
                  binary=binary_val,
                  args=args_tuple,
                  expect_exit_code=expect_code,
                  expect_stdout_regex=stdout_re,
              )
          )

  return PackWatchlist(
      upstream_repos=tuple(repos),
      upstream_docs=tuple(docs),
      tested_versions=tuple(tested_versions),
      last_verified_at=last_verified,
      review_cadence_days=cadence_days,
      smoke_probes=tuple(probes),
  )


def validate_pack_manifest_dict(
    raw_data: Mapping[str, Any],
    *,
    pack_dir: Optional[Union[str, os.PathLike]] = None,
) -> PackManifest:
  """Validates a parsed ``pack.json`` mapping and returns a frozen ``PackManifest``.

  Args:
    raw_data: Parsed JSON dictionary loaded from ``pack.json``.
    pack_dir: Optional filesystem path to the pack root directory. When
      supplied, verifies that declared ``rulesDir``, ``criticRubric``, and gate
      ``script`` paths exist and stay strictly inside ``pack_dir``.

  Returns:
    Immutable validated ``PackManifest`` instance with canonical SHA-256 digest.

  Raises:
    PackValidationError: If any required metadata, optional subsystem field, or
      referenced pack file fails schema or containment validation.
  """
  if not isinstance(raw_data, Mapping):
    raise PackValidationError("Pack manifest must be a JSON object.")

  errors: List[str] = []
  pack_root = Path(pack_dir).resolve() if pack_dir is not None else None

  raw_id = raw_data.get("id")
  pack_id = ""
  if not isinstance(raw_id, str) or not _PACK_ID_RE.fullmatch(raw_id):
    errors.append(
        "Field 'id' must be a non-empty lowercase slug matching [a-z0-9][a-z0-9._-]*."
    )
  else:
    pack_id = raw_id

  name = _validate_non_empty_str(raw_data.get("name"), "name", errors) or ""

  raw_kind = raw_data.get("kind")
  kind = ""
  if not isinstance(raw_kind, str) or raw_kind not in VALID_PACK_KINDS:
    allowed = ", ".join(VALID_PACK_KINDS)
    errors.append(f"Field 'kind' must be one of: {allowed}.")
  else:
    kind = raw_kind

  raw_version = raw_data.get("version")
  version = ""
  if not isinstance(raw_version, str) or not _SEMVER_RE.fullmatch(raw_version):
    errors.append("Field 'version' must be a valid SemVer string (for example '1.0.0').")
  else:
    version = raw_version

  applications = _validate_applications_list(
      raw_data.get("applications"), "applications", errors
  )
  allow_empty_langs = kind == "application_mcp" and bool(applications)
  languages = _validate_languages_list(
      raw_data.get("languages"),
      "languages",
      errors,
      allow_empty=allow_empty_langs,
  )
  license_id = _validate_non_empty_str(
      raw_data.get("license"), "license", errors
  ) or ""

  description = ""
  if "description" in raw_data and raw_data.get("description") is not None:
    if not isinstance(raw_data.get("description"), str):
      errors.append("Field 'description' must be a string.")
    else:
      description = str(raw_data.get("description")).strip()

  rules_dir: Optional[str] = None
  if "rulesDir" in raw_data and raw_data.get("rulesDir") is not None:
    rules_dir = _validate_contained_relpath(
        raw_data.get("rulesDir"),
        "rulesDir",
        pack_root,
        errors,
        expect_dir=True,
    )

  critic_rubric: Optional[str] = None
  if "criticRubric" in raw_data and raw_data.get("criticRubric") is not None:
    critic_rubric = _validate_contained_relpath(
        raw_data.get("criticRubric"),
        "criticRubric",
        pack_root,
        errors,
        expect_file=True,
    )

  gates = _validate_gates(raw_data.get("gates"), pack_root, errors)
  waiver_policy = _validate_waiver_policy(raw_data.get("waiverPolicy"), errors)
  watchlist = _validate_watchlist(raw_data.get("watchlist"), errors)
  tool_guards = validate_tool_guards_list(raw_data.get("toolGuards"), errors)

  if errors:
    label = str(pack_root) if pack_root is not None else (pack_id or "<manifest>")
    joined = " | ".join(errors)
    raise PackValidationError(
        f"Invalid Scar Pack manifest '{label}': {joined}",
        errors=errors,
    )

  try:
    digest = compute_manifest_sha256(raw_data)
  except (TypeError, ValueError) as exc:
    raise PackValidationError(
        f"Pack manifest contains non-canonical JSON values: {exc}"
    ) from exc

  return PackManifest(
      id=pack_id,
      name=name,
      kind=kind,
      version=version,
      languages=languages,
      license=license_id,
      manifest_sha256=digest,
      applications=applications,
      description=description,
      rules_dir=rules_dir,
      gates=gates,
      critic_rubric=critic_rubric,
      waiver_policy=waiver_policy,
      watchlist=watchlist,
      tool_guards=tool_guards,
  )


def load_pack_manifest(pack_dir: Union[str, os.PathLike]) -> PackManifest:
  """Loads and validates ``pack.json`` from a Scar Pack directory on disk.

  Args:
    pack_dir: Filesystem path to the pack root directory containing ``pack.json``.

  Returns:
    Immutable validated ``PackManifest`` instance.

  Raises:
    PackValidationError: If ``pack_dir`` or ``pack.json`` does not exist,
      cannot be decoded as a JSON object, or fails schema/containment checks.
  """
  root = Path(pack_dir)
  if not root.is_dir():
    raise PackValidationError(
        f"Scar Pack directory does not exist (missing pack.json): '{root}'."
    )
  manifest_path = root / PACK_MANIFEST_FILENAME
  if not manifest_path.is_file():
    raise PackValidationError(
        f"Missing required '{PACK_MANIFEST_FILENAME}' inside Scar Pack directory '{root}'."
    )
  try:
    raw_text = manifest_path.read_text(encoding="utf-8")
    raw_data = json.loads(raw_text)
  except (OSError, UnicodeDecodeError) as exc:
    raise PackValidationError(
        f"Failed to read '{manifest_path}': {exc}"
    ) from exc
  except json.JSONDecodeError as exc:
    raise PackValidationError(
        f"Invalid JSON in '{manifest_path}': {exc}"
    ) from exc

  if not isinstance(raw_data, dict):
    raise PackValidationError(
        f"Manifest '{manifest_path}' must contain a top-level JSON object."
    )
  return validate_pack_manifest_dict(raw_data, pack_dir=root)

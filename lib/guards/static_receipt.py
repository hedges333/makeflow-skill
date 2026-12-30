"""Unified static-check runner and cryptographically sealed receipt cache (GH-873).

Eliminates duplicate ``ast-lint`` and ``semgrep-check`` executions on unchanged
working trees across root ``Makefile``, synthesized ``.workflow/state/Makefile``,
and ``lib/gates/auto_remediate.py`` while preserving zero force-skip surfaces.
Top-level imports stay strictly inside ``CORE_GOVERNANCE_FILES`` to preserve
zero-allowlist AST import closure (SCAR-ARCH-0008).
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import glob
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import subprocess
import sys
from typing import (
    Any,
    Callable,
    Dict,
    FrozenSet,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

from lib.active_state import atomic_write_text
from lib.config import resolve_workflow_config, sanitize_make_subprocess_env
from lib.config.agent_paths import AgentPathRegistry
from lib.config.defaults import PLUGIN_ROOT
from lib.config.paths import expand_semgrep_rule_path, is_ticket_active
from lib.guards.regression_gate import (
    _git_head_sha,
    compute_working_tree_hash,
)
from lib.reflex import emit_reflex

STATIC_RECEIPT_FILENAME = "30_static_receipt.json"
DEFAULT_STATIC_RECEIPT_REL = os.path.join(
    ".workflow", "state", STATIC_RECEIPT_FILENAME
)
STATIC_RECEIPT_SCHEMA_VERSION = 1
DEFAULT_STATIC_CHECK_TIMEOUT_SECONDS = 300.0
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SMALL_BINARY_HASH_LIMIT = 65536

STATIC_CHECK_PROFILES: Dict[str, Tuple[str, ...]] = {
    "state": ("ast-lint", "semgrep-check", "pack-gates"),
    "repo": (
        "ast-lint",
        "semgrep-validate-rules",
        "semgrep-check",
        "static_check",
        "test_static_analysis",
    ),
    "auto_remediate": ("ast-lint", "semgrep-check"),
}

KNOWN_STATIC_CHECKS: FrozenSet[str] = frozenset(
    check for checks in STATIC_CHECK_PROFILES.values() for check in checks
)


@dataclass(frozen=True)
class StaticCheckRunRequest:
  """Typed immutable request for unified static-check execution.

  Attributes:
    repo_root: Target Git repository root directory.
    profile: Named profile key in ``STATIC_CHECK_PROFILES`` (default ``"state"``).
    checks: Optional explicit tuple of check names overriding ``profile``.
    src_dir: Optional relative or absolute partial-scan directory. When
      non-empty, receipt reads and writes are bypassed unconditionally.
    venv_python: Optional Python executable path for Semgrep invocations.
    plugin_root: Optional Makeflow plugin root directory override.
    tests_dir: Optional tests directory override for the ``repo`` profile.
      When explicitly set outside ``<repo_root>/tests``, receipt caching is
      bypassed.
    timeout_seconds: Per-check subprocess timeout in seconds.
    env: Optional environment mapping overriding ``os.environ``.
  """

  repo_root: str
  profile: str = "state"
  checks: Tuple[str, ...] = ()
  src_dir: str = ""
  venv_python: str = ""
  plugin_root: str = ""
  tests_dir: str = ""
  timeout_seconds: float = DEFAULT_STATIC_CHECK_TIMEOUT_SECONDS
  env: Optional[Mapping[str, str]] = None


@dataclass(frozen=True)
class StaticCheckRunResult:
  """Typed immutable outcome returned by ``run_static_checks``.

  Attributes:
    ok: True when all required static checks passed or matched a verified cache.
    exit_code: Process exit code (``0`` on success, non-zero on failure).
    cache_hit: True when all required checks were satisfied by a verified receipt.
    receipt_written: True when a newly sealed or upgraded receipt was persisted.
    checks_executed: Sorted tuple of checks actually executed in this run.
    failed_check: Name of the failing check when ``ok`` is False, else ``""``.
    stdout: Combined stdout emitted by executed checks or cache-hit notice.
    stderr: Combined stderr emitted by executed checks.
    message: Short human-readable summary string.
    receipt: Sealed or verified receipt dictionary when available, else None.
  """

  ok: bool
  exit_code: int
  cache_hit: bool = False
  receipt_written: bool = False
  checks_executed: Tuple[str, ...] = ()
  failed_check: str = ""
  stdout: str = ""
  stderr: str = ""
  message: str = ""
  receipt: Optional[Dict[str, Any]] = None


CheckExecutor = Callable[
    [str, StaticCheckRunRequest], Tuple[int, str, str]
]


def _is_env_truthy(
    name: str, env: Optional[Mapping[str, str]] = None
) -> bool:
  """Returns True when environment variable ``name`` holds a truthy value."""
  source = os.environ if env is None else env
  raw = str(source.get(name, "") or "").strip().lower()
  return raw not in ("", "0", "false", "no", "off")


def _validate_timeout_seconds(timeout_seconds: Any) -> float:
  """Validates that ``timeout_seconds`` is a finite positive float (SCAR-ARCH-0024).

  Args:
    timeout_seconds: Candidate per-check subprocess timeout in seconds.

  Returns:
    Validated positive finite float timeout.

  Raises:
    ValueError: If ``timeout_seconds`` is boolean, non-numeric, NaN, infinite,
      or less than or equal to zero.
  """
  if isinstance(timeout_seconds, bool) or not isinstance(
      timeout_seconds, (int, float)
  ):
    raise ValueError("timeout_seconds must be a finite positive number.")
  val = float(timeout_seconds)
  if not math.isfinite(val) or val <= 0.0:
    raise ValueError("timeout_seconds must be a finite positive number.")
  return val


def resolve_required_checks(
    profile: str = "state",
    checks: Sequence[str] = (),
) -> Tuple[str, ...]:
  """Resolves ordered, deduplicated required static check names.

  Args:
    profile: Profile name from ``STATIC_CHECK_PROFILES`` when ``checks`` is empty.
    checks: Optional explicit sequence of canonical check names.

  Returns:
    Ordered tuple of unique canonical check names.

  Raises:
    ValueError: If ``profile`` or any check name is unknown or resolves empty.
  """
  raw_items: Iterable[str]
  if checks:
    raw_items = checks
  else:
    key = (profile or "").strip()
    if key not in STATIC_CHECK_PROFILES:
      valid = ", ".join(sorted(STATIC_CHECK_PROFILES))
      raise ValueError(
          f"Unknown static check profile '{profile}'. Expected one of: {valid}."
      )
    raw_items = STATIC_CHECK_PROFILES[key]

  resolved: List[str] = []
  seen = set()
  for raw in raw_items:
    name = str(raw or "").strip()
    if not name:
      continue
    if name not in KNOWN_STATIC_CHECKS:
      valid = ", ".join(sorted(KNOWN_STATIC_CHECKS))
      raise ValueError(
          f"Unknown static check '{name}'. Expected one of: {valid}."
      )
    if name not in seen:
      seen.add(name)
      resolved.append(name)
  if not resolved:
    raise ValueError("At least one static check must be requested.")
  return tuple(resolved)


def _sha256_file_bytes(path: str) -> str:
  """Returns SHA-256 hex digest of a regular file, or '<absent>' when missing."""
  if not path or not os.path.isfile(path):
    return "<absent>"
  hasher = hashlib.sha256()
  try:
    with open(path, "rb") as fh:
      while True:
        chunk = fh.read(65536)
        if not chunk:
          break
        hasher.update(chunk)
  except OSError:
    return "<unreadable>"
  return hasher.hexdigest()


def _hash_directory_tree(root_dir: str) -> List[List[str]]:
  """Collects sorted ``[rel_path, sha256]`` pairs for all regular files under ``root_dir``."""
  if not root_dir or not os.path.exists(root_dir):
    return []
  if os.path.isfile(root_dir):
    return [[os.path.basename(root_dir), _sha256_file_bytes(root_dir)]]
  if not os.path.isdir(root_dir):
    return []

  entries: List[List[str]] = []
  visited_dirs = set()
  abs_root = os.path.abspath(root_dir)
  for current_root, dirnames, filenames in os.walk(abs_root, followlinks=True):
    real_curr = os.path.realpath(current_root)
    if real_curr in visited_dirs:
      dirnames[:] = []
      continue
    visited_dirs.add(real_curr)
    dirnames[:] = sorted(
        d for d in dirnames if d not in (".git", "__pycache__", ".venv")
    )
    for fname in sorted(filenames):
      if fname.endswith((".pyc", ".pyo")):
        continue
      full_path = os.path.join(current_root, fname)
      rel_path = os.path.relpath(full_path, abs_root).replace(os.sep, "/")
      entries.append([rel_path, _sha256_file_bytes(full_path)])
  entries.sort(key=lambda pair: pair[0])
  return entries


def _read_dist_info_version(executable_path: str, dist_prefix: str) -> str:
  """Reads package Version from sibling venv ``dist-info/METADATA`` in < 1 ms."""
  candidates = []
  for path_variant in (executable_path, os.path.realpath(executable_path)):
    bin_dir = os.path.dirname(os.path.abspath(path_variant))
    env_root = os.path.dirname(bin_dir)
    if env_root and env_root not in candidates:
      candidates.append(env_root)

  patterns = (
      os.path.join("lib", "python*", "site-packages", f"{dist_prefix}-*.dist-info", "METADATA"),
      os.path.join("Lib", "site-packages", f"{dist_prefix}-*.dist-info", "METADATA"),
  )
  for env_root in candidates:
    for rel_glob in patterns:
      for meta_path in sorted(glob.glob(os.path.join(env_root, rel_glob))):
        try:
          with open(meta_path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
              if line.startswith("Version:"):
                version = line.split(":", 1)[1].strip()
                if version:
                  return version
              if not line.strip():
                break
        except OSError:
          continue
  return ""


def _probe_tool_fingerprint(
    tool_name: str,
    resolved_path: Optional[str],
    *,
    env: Mapping[str, str],
    allow_version_subprocess: bool = True,
) -> Dict[str, Any]:
  """Builds a deterministic availability, path, binary stat, and version fingerprint."""
  if not resolved_path:
    return {
        "available": False,
        "path": "",
        "realpath": "",
        "stat": "",
        "wrapper_sha256": "",
        "version": "",
    }
  abs_path = os.path.abspath(resolved_path)
  real_path = os.path.realpath(abs_path)
  stat_sig = ""
  wrapper_sha = ""
  try:
    st = os.stat(real_path)
    stat_sig = f"{st.st_size}:{st.st_mtime_ns}"
    if st.st_size <= _SMALL_BINARY_HASH_LIMIT:
      wrapper_sha = _sha256_file_bytes(real_path)
  except OSError:
    stat_sig = "<stat-error>"

  version = _read_dist_info_version(abs_path, tool_name)
  if not version and allow_version_subprocess:
    try:
      proc = subprocess.run(
          [abs_path, "--version"],
          env=dict(env),
          capture_output=True,
          text=True,
          errors="replace",
          check=False,
          timeout=10,
      )
      output = (proc.stdout or proc.stderr or "").strip()
      version = output.splitlines()[0].strip() if output else f"rc={proc.returncode}"
    except (subprocess.SubprocessError, OSError) as exc:
      version = f"<error:{type(exc).__name__}>"

  return {
      "available": True,
      "path": abs_path,
      "realpath": real_path,
      "stat": stat_sig,
      "wrapper_sha256": wrapper_sha,
      "version": version,
  }


def _resolve_semgrep_executable(
    repo_root: str,
    *,
    venv_python: str = "",
    env: Mapping[str, str],
) -> Optional[str]:
  """Resolves the active ``semgrep`` executable respecting ``venv_python`` and env."""
  if env.get("MAKEFLOW_FORCE_NO_SEMGREP") == "1":
    return None
  cleaned_py = (venv_python or "").strip()
  if cleaned_py:
    if os.sep in cleaned_py or (os.altsep and os.altsep in cleaned_py):
      resolved_py = os.path.abspath(cleaned_py)
    else:
      resolved_py = shutil.which(cleaned_py, path=env.get("PATH", "")) or ""
    if resolved_py:
      venv_bin_dir = os.path.dirname(resolved_py)
      for name in ("semgrep", "semgrep.exe"):
        cand = os.path.join(venv_bin_dir, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
          return os.path.abspath(cand)
  from lib.optional_tools import find_optional_tool

  return find_optional_tool("semgrep", repo_root=repo_root, env=env)


def _resolve_linter_executable(
    repo_root: str,
    *,
    env: Mapping[str, str],
) -> Tuple[str, Optional[str]]:
  """Resolves active Python static linter (``ruff`` or ``flake8``) without mutating ``os.environ``."""
  if env.get("STATIC_CHECK_FORCE_NO_LINTER") == "1":
    return "", None
  from lib.optional_tools import find_optional_tool

  for tool in ("ruff", "flake8"):
    hit = find_optional_tool(tool, repo_root=repo_root, env=env)
    if hit:
      return tool, hit
  return "", None


def compute_static_environment_hash(
    repo_root: str,
    *,
    venv_python: str = "",
    plugin_root: str = "",
    env: Optional[Mapping[str, str]] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
) -> str:
  """Computes canonical SHA-256 hash over gitignored static-check inputs.

  Covers inputs invisible to ``git write-tree``:
  1. Resolved ``semgrep.*`` and ``packs.*`` configuration plus raw digests of
     ``.workflow/config.json``, ``<agent_data>/config.json``, and
     ``.workflow/state/ticket_packs.json``.
  2. External Semgrep rules under ``.workflow/rules/``, ``{agent_data}/rules/``,
     configured ``semgrep.extraRuleDirs``, local ``semgrep.extraConfigs``,
     remote ``semgrep.extraConfigs`` specs, bundled Tier 1 rules, and active
     Scar Pack directories.
  3. Resolved ``semgrep`` executable path, availability, binary stat/wrapper
     digest, and version string, plus Python linter (``ruff``/``flake8``) and
     interpreter identity.

  Args:
    repo_root: Target repository root directory.
    venv_python: Optional Python interpreter override for Semgrep checks.
    plugin_root: Optional Makeflow plugin root directory override.
    env: Optional environment mapping overriding ``os.environ``.
    agent: Optional agent profile identifier for ``{agent_data}`` expansion.
    home_dir: Optional home directory override for hermetic tests.

  Returns:
    64-character lowercase hexadecimal SHA-256 digest.
  """
  abs_repo = os.path.abspath(repo_root)
  eff_plugin_root = os.path.abspath(plugin_root or PLUGIN_ROOT)
  eff_env = dict(os.environ if env is None else env)
  eff_home = home_dir if home_dir is not None else (eff_env.get("HOME") or None)

  cfg = resolve_workflow_config(
      workspace_dir=abs_repo,
      agent=agent,
      home_dir=eff_home,
      plugin_root=eff_plugin_root,
      env=eff_env,
  )
  semgrep_cfg = cfg.get("semgrep", {}) if isinstance(cfg, dict) else {}
  packs_cfg = cfg.get("packs", {}) if isinstance(cfg, dict) else {}

  profile = AgentPathRegistry(home_dir=eff_home).get_profile(agent)
  agent_rules_dir = os.path.join(profile.plugin_data_dir, "rules")
  agent_config_path = os.path.join(profile.plugin_data_dir, "config.json")
  repo_rules_dir = os.path.join(abs_repo, ".workflow", "rules")
  repo_config_path = os.path.join(abs_repo, ".workflow", "config.json")
  ticket_packs_path = os.path.join(
      abs_repo, ".workflow", "state", "ticket_packs.json"
  )
  from lib.guards.tdd_guard import _is_makeflow_plugin_repo

  rules_root = abs_repo if _is_makeflow_plugin_repo(abs_repo) else eff_plugin_root
  bundled_rules_dir = os.path.join(
      rules_root, "skills", "makeflow", "data", "rules"
  )

  extra_rule_digests: List[Dict[str, Any]] = []
  for raw_dir in semgrep_cfg.get("extraRuleDirs", []) or ():
    cleaned = str(raw_dir or "").strip()
    if not cleaned:
      continue
    expanded = expand_semgrep_rule_path(
        cleaned,
        workspace_dir=abs_repo,
        agent=agent,
        home_dir=eff_home,
        plugin_root=eff_plugin_root,
    )
    extra_rule_digests.append({
        "raw": cleaned,
        "expanded": expanded,
        "exists": bool(expanded and os.path.exists(expanded)),
        "files": _hash_directory_tree(expanded) if expanded else [],
    })

  extra_config_digests: List[Dict[str, Any]] = []
  for raw_cfg in semgrep_cfg.get("extraConfigs", []) or ():
    cleaned = str(raw_cfg or "").strip()
    if not cleaned:
      continue
    if cleaned.startswith(("p/", "r/", "http://", "https://")):
      extra_config_digests.append({"raw": cleaned, "remote": True})
    else:
      expanded = expand_semgrep_rule_path(
          cleaned,
          workspace_dir=abs_repo,
          agent=agent,
          home_dir=eff_home,
          plugin_root=eff_plugin_root,
      )
      extra_config_digests.append({
          "raw": cleaned,
          "remote": False,
          "expanded": expanded,
          "exists": bool(expanded and os.path.exists(expanded)),
          "files": _hash_directory_tree(expanded) if expanded else [],
      })

  active_pack_digests: List[Dict[str, Any]] = []
  has_pack_inputs = bool(
      packs_cfg.get("enabled")
      or packs_cfg.get("paths")
      or os.path.isfile(ticket_packs_path)
  )
  if has_pack_inputs:
    from lib.packs.discovery import resolve_stacked_packs
    from lib.packs.manifest import PackValidationError

    try:
      resolution = resolve_stacked_packs(
          workspace_dir=abs_repo,
          config=cfg,
          state_dir=os.path.join(abs_repo, ".workflow", "state"),
          agent=agent,
          home_dir=eff_home,
          plugin_root=eff_plugin_root,
          env=eff_env,
      )
      for pack in resolution.stacked_packs:
        active_pack_digests.append({
            "id": pack.manifest.id,
            "version": pack.manifest.version,
            "manifest_sha256": pack.manifest_sha256,
            "enforcement": pack.enforcement,
            "include_paths": list(pack.include_paths),
            "gate_env_allowlist": list(pack.gate_env_allowlist),
            "files": _hash_directory_tree(pack.pack_dir),
        })
    except (PackValidationError, OSError, ValueError) as exc:
      active_pack_digests.append({"error": f"{type(exc).__name__}:{exc}"})

  semgrep_path = _resolve_semgrep_executable(
      abs_repo, venv_python=venv_python, env=eff_env
  )
  semgrep_fp = _probe_tool_fingerprint(
      "semgrep", semgrep_path, env=eff_env, allow_version_subprocess=True
  )

  linter_name, linter_path = _resolve_linter_executable(abs_repo, env=eff_env)
  linter_fp = _probe_tool_fingerprint(
      linter_name or "ruff",
      linter_path,
      env=eff_env,
      allow_version_subprocess=False,
  )

  payload: Dict[str, Any] = {
      "schema_version": STATIC_RECEIPT_SCHEMA_VERSION,
      "semgrep_config": semgrep_cfg,
      "packs_config": packs_cfg,
      "repo_config_sha256": _sha256_file_bytes(repo_config_path),
      "agent_config_sha256": _sha256_file_bytes(agent_config_path),
      "ticket_packs_sha256": _sha256_file_bytes(ticket_packs_path),
      "repo_rules_files": _hash_directory_tree(repo_rules_dir),
      "agent_rules_files": _hash_directory_tree(agent_rules_dir),
      "bundled_rules_files": _hash_directory_tree(bundled_rules_dir),
      "extra_rule_dirs": extra_rule_digests,
      "extra_configs": extra_config_digests,
      "active_packs": active_pack_digests,
      "semgrep": semgrep_fp,
      "linter_name": linter_name,
      "linter": linter_fp,
      "python_version": list(sys.version_info[:3]),
  }
  canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
  return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_static_receipt_seal(
    *,
    schema_version: int,
    tree_hash: str,
    head_sha: str,
    makefile_sha256: str,
    toolchain_hash: str,
    checks_executed: Sequence[str],
    environment_hash: str,
    verified: bool,
    exit_code: int,
) -> str:
  """Computes canonical SHA-256 seal over ``30_static_receipt.json`` fields.

  Args:
    schema_version: Receipt schema version integer.
    tree_hash: Working-tree Git Merkle hash.
    head_sha: Git HEAD commit SHA at verification time.
    makefile_sha256: Canonical ``.workflow/state/Makefile`` SHA-256 digest.
    toolchain_hash: Core Makeflow governance toolchain SHA-256 digest.
    checks_executed: Sorted sequence of canonical static checks verified.
    environment_hash: SHA-256 digest of gitignored config, rules, and tool versions.
    verified: Boolean verification status.
    exit_code: Exit code (``0`` on pass).

  Returns:
    64-character lowercase hexadecimal SHA-256 digest.
  """
  payload: Dict[str, Any] = {
      "checks_executed": sorted(str(c) for c in checks_executed),
      "environment_hash": environment_hash,
      "exit_code": exit_code,
      "head_sha": head_sha,
      "makefile_sha256": makefile_sha256,
      "schema_version": schema_version,
      "toolchain_hash": toolchain_hash,
      "tree_hash": tree_hash,
      "verified": verified,
  }
  canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
  return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _unlink_static_receipt(receipt_path: str) -> None:
  """Removes a stale or invalid static receipt file when present."""
  if receipt_path and os.path.isfile(receipt_path):
    try:
      os.unlink(receipt_path)
    except OSError:
      pass


def _is_non_default_tests_dir(repo_root: str, tests_dir: str) -> bool:
  """Returns True when an explicit ``tests_dir`` differs from ``<repo_root>/tests``."""
  if not tests_dir:
    return False
  default_tests = os.path.realpath(os.path.join(repo_root, "tests"))
  actual_tests = os.path.realpath(os.path.abspath(tests_dir))
  return actual_tests != default_tests


def _can_use_receipt_cache(req: StaticCheckRunRequest) -> Tuple[bool, str]:
  """Checks whether receipt caching is eligible for ``req``.

  Returns ``(eligible, reason)`` where ``eligible`` is False when ``SRC_DIR``
  is non-empty, ``tests_dir`` overrides default ``tests/``, ``CI`` is truthy,
  ``.workflow/state/`` does not exist, or no ticket is active.
  """
  if (req.src_dir or "").strip():
    return False, "partial SRC_DIR scan"
  abs_repo = os.path.abspath(req.repo_root)
  if _is_non_default_tests_dir(abs_repo, (req.tests_dir or "").strip()):
    return False, "overridden TESTS_DIR"
  if _is_env_truthy("CI", req.env):
    return False, "CI environment"
  state_dir = os.path.join(abs_repo, ".workflow", "state")
  if not os.path.isdir(state_dir):
    return False, "absent .workflow/state/"
  if not is_ticket_active(state_dir):
    return False, "no active ticket"
  return True, ""


def _capture_live_ground_truth(
    repo_root: str,
    *,
    venv_python: str = "",
    plugin_root: str = "",
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Optional[Dict[str, str]], str]:
  """Captures live tree, HEAD, Makefile, toolchain, and environment hashes."""
  abs_repo = os.path.abspath(repo_root)
  head_sha, head_err = _git_head_sha(abs_repo)
  if not head_sha:
    return None, f"git HEAD unavailable: {head_err}"
  try:
    tree_hash = compute_working_tree_hash(abs_repo)
  except RuntimeError as exc:
    return None, f"working tree hash unavailable: {exc}"

  state_makefile_path = os.path.join(abs_repo, ".workflow", "state", "Makefile")
  makefile_sha256 = _sha256_file_bytes(state_makefile_path)

  from lib.guards.tdd_guard import (
      _hash_toolchain_from_root,
      _is_makeflow_plugin_repo,
      compute_toolchain_hash,
  )

  if _is_makeflow_plugin_repo(abs_repo):
    toolchain_hash = _hash_toolchain_from_root(abs_repo)
  else:
    toolchain_hash = compute_toolchain_hash(abs_repo)
  environment_hash = compute_static_environment_hash(
      abs_repo,
      venv_python=venv_python,
      plugin_root=plugin_root,
      env=env,
  )
  return {
      "tree_hash": tree_hash,
      "head_sha": head_sha,
      "makefile_sha256": makefile_sha256,
      "toolchain_hash": toolchain_hash,
      "environment_hash": environment_hash,
  }, ""


def _validate_receipt_dict_against_truth(
    receipt: Any,
    truth: Mapping[str, str],
) -> Tuple[bool, Tuple[str, ...], str]:
  """Validates a parsed receipt dictionary against live ground truth and seal.

  Returns ``(is_valid, checks_executed_tuple, error_reason)``.
  """
  if not isinstance(receipt, dict):
    return False, (), "receipt JSON root is not an object"
  if receipt.get("schema_version") != STATIC_RECEIPT_SCHEMA_VERSION:
    return False, (), "unsupported receipt schema_version"
  if receipt.get("verified") is not True or receipt.get("exit_code") != 0:
    return False, (), "receipt does not record a verified exit_code=0 run"

  raw_checks = receipt.get("checks_executed")
  if (
      not isinstance(raw_checks, list)
      or not raw_checks
      or not all(isinstance(c, str) and c in KNOWN_STATIC_CHECKS for c in raw_checks)
  ):
    return False, (), "invalid or empty checks_executed list"
  sorted_checks = sorted(set(raw_checks))
  if raw_checks != sorted_checks:
    return False, (), "checks_executed is not canonically sorted and deduplicated"

  seal = receipt.get("seal")
  if not isinstance(seal, str) or not _SHA256_HEX_RE.match(seal):
    return False, (), "missing or malformed SHA-256 seal"

  for key in (
      "tree_hash",
      "head_sha",
      "makefile_sha256",
      "toolchain_hash",
      "environment_hash",
  ):
    val = receipt.get(key)
    if not isinstance(val, str) or not val.strip():
      return False, (), f"missing sealed field '{key}'"

  expected_seal = compute_static_receipt_seal(
      schema_version=STATIC_RECEIPT_SCHEMA_VERSION,
      tree_hash=receipt["tree_hash"],
      head_sha=receipt["head_sha"],
      makefile_sha256=receipt["makefile_sha256"],
      toolchain_hash=receipt["toolchain_hash"],
      checks_executed=sorted_checks,
      environment_hash=receipt["environment_hash"],
      verified=True,
      exit_code=0,
  )
  if not hmac.compare_digest(expected_seal, seal):
    return False, (), "SHA-256 receipt seal mismatch"

  for key in (
      "tree_hash",
      "head_sha",
      "makefile_sha256",
      "toolchain_hash",
      "environment_hash",
  ):
    if not hmac.compare_digest(receipt[key], truth[key]):
      return False, (), f"live {key} mismatch"

  return True, tuple(sorted_checks), ""


def verify_static_receipt(
    repo_root: str,
    *,
    required_checks: Sequence[str],
    venv_python: str = "",
    plugin_root: str = "",
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
  """Independently verifies ``.workflow/state/30_static_receipt.json`` against live truth.

  Treats a receipt as a valid cache hit only when a ticket is active in
  ``.workflow/state/``, the cryptographic seal matches live ground truth, AND
  ``checks_executed`` is a superset of ``required_checks``.

  Args:
    repo_root: Target repository root directory.
    required_checks: Required canonical check names.
    venv_python: Optional Python executable path for Semgrep checks.
    plugin_root: Optional Makeflow plugin root directory override.
    env: Optional environment mapping overriding ``os.environ``.

  Returns:
    Tuple ``(is_hit, receipt_dict_or_none, reason)``.
  """
  abs_repo = os.path.abspath(repo_root)
  state_dir = os.path.join(abs_repo, ".workflow", "state")
  if not is_ticket_active(state_dir):
    return False, None, "no active ticket"
  receipt_path = os.path.join(abs_repo, DEFAULT_STATIC_RECEIPT_REL)
  if not os.path.isfile(receipt_path):
    return False, None, "receipt absent"

  try:
    with open(receipt_path, "r", encoding="utf-8") as fh:
      receipt = json.load(fh)
  except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
    return False, None, f"unreadable receipt JSON: {exc}"

  truth, truth_err = _capture_live_ground_truth(
      abs_repo, venv_python=venv_python, plugin_root=plugin_root, env=env
  )
  if truth is None:
    return False, None, truth_err

  valid, executed, err = _validate_receipt_dict_against_truth(receipt, truth)
  if not valid:
    return False, None, err

  req_set = set(required_checks)
  if not req_set.issubset(set(executed)):
    missing = sorted(req_set - set(executed))
    return False, receipt, f"receipt missing required checks: {', '.join(missing)}"

  return True, receipt, "verified static receipt hit"


def _default_check_executor(
    check_name: str, req: StaticCheckRunRequest
) -> Tuple[int, str, str]:
  """Executes one canonical static check subprocess for ``req``."""
  abs_repo = os.path.abspath(req.repo_root)
  eff_plugin_root = os.path.abspath(req.plugin_root or PLUGIN_ROOT)
  scripts_dir = os.path.join(eff_plugin_root, "scripts")
  py_bin = sys.executable
  venv_py = (req.venv_python or "").strip() or py_bin
  base_env = sanitize_make_subprocess_env(
      os.environ if req.env is None else req.env
  )
  timeout = _validate_timeout_seconds(req.timeout_seconds)
  src_dir = (req.src_dir or "").strip()

  commands: List[Tuple[List[str], Dict[str, str], str]] = []
  banner = ""
  if check_name == "ast-lint":
    banner = "Running structural AST scrubber...\n"
    if req.profile == "repo" and not src_dir:
      tests_dir = (
          os.path.abspath(req.tests_dir)
          if (req.tests_dir or "").strip()
          else os.path.join(eff_plugin_root, "tests")
      )
      for scan_dir in (
          os.path.join(eff_plugin_root, "lib"),
          os.path.join(eff_plugin_root, "scripts"),
          os.path.join(eff_plugin_root, "mcp"),
          tests_dir,
      ):
        commands.append((
            [
                py_bin,
                os.path.join(scripts_dir, "ast_scrub.py"),
                "--src-dir",
                scan_dir,
                "--strict",
            ],
            base_env,
            abs_repo,
        ))
    else:
      argv = [
          py_bin,
          os.path.join(scripts_dir, "ast_scrub.py"),
          "--repo-root",
          abs_repo,
      ]
      if src_dir:
        argv.extend(["--src-dir", src_dir])
      argv.append("--strict")
      commands.append((argv, base_env, abs_repo))
  elif check_name == "semgrep-validate-rules":
    banner = "Validating Makeflow MIT Semgrep scar rules and running offline checks...\n"
    commands.append((
        [
            venv_py,
            os.path.join(scripts_dir, "semgrep_check.py"),
            "--validate-rules",
            "--strict",
            "--repo-root",
            eff_plugin_root,
        ],
        base_env,
        abs_repo,
    ))
  elif check_name == "semgrep-check":
    argv = [
        venv_py,
        os.path.join(scripts_dir, "semgrep_check.py"),
        "--repo-root",
        abs_repo,
    ]
    if src_dir:
      argv.extend(["--src-dir", src_dir])
    argv.append("--strict")
    commands.append((argv, base_env, abs_repo))
  elif check_name == "pack-gates":
    commands.append((
        [
            py_bin,
            os.path.join(scripts_dir, "workflow_gates.py"),
            "--repo-root",
            abs_repo,
            "pack-gates",
        ],
        base_env,
        abs_repo,
    ))
  elif check_name == "static_check":
    banner = "Running pre-flight structural static analysis...\n"
    commands.append((
        [
            py_bin,
            os.path.join(scripts_dir, "static_check.py"),
            "--repo-root",
            abs_repo,
        ],
        base_env,
        abs_repo,
    ))
  elif check_name == "test_static_analysis":
    test_env = dict(base_env)
    test_env["MAKEFLOW_DISABLE_TERMINAL_TITLE"] = "1"
    test_env["MAKEFLOW_DISABLE_ALERTS"] = "1"
    test_env["MAKEFLOW_FORCE_TEST_STATIC"] = "1"
    test_env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    test_env["GIT_CONFIG_NOSYSTEM"] = "1"
    commands.append((
        [py_bin, os.path.join(eff_plugin_root, "tests", "test_static_analysis.py")],
        test_env,
        eff_plugin_root,
    ))
  else:
    return 2, "", f"Unknown static check: {check_name}\n"

  out_chunks: List[str] = [banner] if banner else []
  err_chunks: List[str] = []
  for argv, cmd_env, cwd in commands:
    try:
      proc = subprocess.run(
          argv,
          cwd=cwd,
          env=cmd_env,
          capture_output=True,
          text=True,
          errors="replace",
          check=False,
          timeout=timeout,
      )
    except (subprocess.SubprocessError, OSError) as exc:
      err_chunks.append(f"{check_name} execution failed: {exc}\n")
      return 2, "".join(out_chunks), "".join(err_chunks)
    if proc.stdout:
      out_chunks.append(proc.stdout)
    if proc.stderr:
      err_chunks.append(proc.stderr)
    if proc.returncode != 0:
      return proc.returncode, "".join(out_chunks), "".join(err_chunks)
  return 0, "".join(out_chunks), "".join(err_chunks)


def run_static_checks(
    req: StaticCheckRunRequest,
    *,
    check_executor: Optional[CheckExecutor] = None,
) -> StaticCheckRunResult:
  """Runs required static checks with sealed ``30_static_receipt.json`` reuse.

  Consults and writes ``.workflow/state/30_static_receipt.json`` only when a
  ticket is active and caching is eligible. Setting
  ``MAKEFLOW_FORCE_TEST_STATIC`` to a truthy value bypasses cache reads while
  still sealing a fresh receipt when caching is eligible. Reuses verified
  superset receipts immediately, runs only missing checks when upgrading a
  valid narrower receipt on an unchanged tree, and seals a new receipt only
  when all checks exit ``0`` with ``pre_tree_hash == post_tree_hash``.

  Args:
    req: Immutable ``StaticCheckRunRequest`` describing repo, profile, and env.
    check_executor: Optional callable replacing default subprocess execution
      for hermetic unit testing.

  Returns:
    Immutable ``StaticCheckRunResult`` capturing exit status, cache hit flag,
    receipt persistence, and captured outputs.
  """
  abs_repo = os.path.abspath(req.repo_root)
  _validate_timeout_seconds(req.timeout_seconds)
  required_checks = resolve_required_checks(req.profile, req.checks)
  receipt_path = os.path.join(abs_repo, DEFAULT_STATIC_RECEIPT_REL)
  executor = check_executor or _default_check_executor

  cache_eligible, _bypass_reason = _can_use_receipt_cache(req)
  force_run = _is_env_truthy("MAKEFLOW_FORCE_TEST_STATIC", req.env)

  pre_truth: Optional[Dict[str, str]] = None
  existing_valid_checks: Tuple[str, ...] = ()
  if cache_eligible:
    pre_truth, _truth_err = _capture_live_ground_truth(
        abs_repo,
        venv_python=req.venv_python,
        plugin_root=req.plugin_root,
        env=req.env,
    )
    if pre_truth is not None and not force_run and os.path.isfile(receipt_path):
      try:
        with open(receipt_path, "r", encoding="utf-8") as fh:
          parsed = json.load(fh)
      except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        parsed = None
      is_valid, executed_tuple, _err = _validate_receipt_dict_against_truth(
          parsed, pre_truth
      )
      if is_valid:
        existing_valid_checks = executed_tuple
        if set(required_checks).issubset(set(existing_valid_checks)):
          msg = (
              "Static checks PASSED (verified 30_static_receipt.json hit: "
              f"{', '.join(required_checks)}).\n"
          )
          return StaticCheckRunResult(
              ok=True,
              exit_code=0,
              cache_hit=True,
              receipt_written=False,
              checks_executed=(),
              stdout=msg,
              stderr="",
              message=msg.strip(),
              receipt=parsed,
          )

  checks_to_run = tuple(
      c for c in required_checks if c not in set(existing_valid_checks)
  )
  out_parts: List[str] = []
  err_parts: List[str] = []
  ran: List[str] = []
  for check_name in checks_to_run:
    rc, c_out, c_err = executor(check_name, req)
    ran.append(check_name)
    if c_out:
      out_parts.append(c_out)
    if c_err:
      err_parts.append(c_err)
    if rc != 0:
      if cache_eligible:
        _unlink_static_receipt(receipt_path)
      return StaticCheckRunResult(
          ok=False,
          exit_code=rc,
          cache_hit=False,
          receipt_written=False,
          checks_executed=tuple(sorted(ran)),
          failed_check=check_name,
          stdout="".join(out_parts),
          stderr="".join(err_parts),
          message=f"{check_name} failed (exit {rc})",
          receipt=None,
      )

  receipt_written = False
  sealed_receipt: Optional[Dict[str, Any]] = None
  if cache_eligible and pre_truth is not None:
    post_truth, _post_err = _capture_live_ground_truth(
        abs_repo,
        venv_python=req.venv_python,
        plugin_root=req.plugin_root,
        env=req.env,
    )
    unchanged = (
        post_truth is not None
        and hmac.compare_digest(pre_truth["tree_hash"], post_truth["tree_hash"])
        and hmac.compare_digest(pre_truth["head_sha"], post_truth["head_sha"])
        and hmac.compare_digest(
            pre_truth["makefile_sha256"], post_truth["makefile_sha256"]
        )
        and hmac.compare_digest(
            pre_truth["toolchain_hash"], post_truth["toolchain_hash"]
        )
        and hmac.compare_digest(
            pre_truth["environment_hash"], post_truth["environment_hash"]
        )
    )
    if unchanged:
      merged_checks = sorted(set(existing_valid_checks) | set(checks_to_run))
      seal = compute_static_receipt_seal(
          schema_version=STATIC_RECEIPT_SCHEMA_VERSION,
          tree_hash=pre_truth["tree_hash"],
          head_sha=pre_truth["head_sha"],
          makefile_sha256=pre_truth["makefile_sha256"],
          toolchain_hash=pre_truth["toolchain_hash"],
          checks_executed=merged_checks,
          environment_hash=pre_truth["environment_hash"],
          verified=True,
          exit_code=0,
      )
      sealed_receipt = {
          "checks_executed": merged_checks,
          "environment_hash": pre_truth["environment_hash"],
          "exit_code": 0,
          "head_sha": pre_truth["head_sha"],
          "makefile_sha256": pre_truth["makefile_sha256"],
          "schema_version": STATIC_RECEIPT_SCHEMA_VERSION,
          "seal": seal,
          "toolchain_hash": pre_truth["toolchain_hash"],
          "tree_hash": pre_truth["tree_hash"],
          "verified": True,
          "verified_at": datetime.now(timezone.utc).isoformat(),
      }
      serialized = json.dumps(sealed_receipt, indent=2, sort_keys=True) + "\n"
      try:
        atomic_write_text(
            receipt_path,
            serialized,
            prefix=".tmp_static_receipt_",
            suffix=".json",
        )
        receipt_written = True
      except OSError:
        receipt_written = False
    else:
      _unlink_static_receipt(receipt_path)

  return StaticCheckRunResult(
      ok=True,
      exit_code=0,
      cache_hit=False,
      receipt_written=receipt_written,
      checks_executed=tuple(sorted(ran)),
      stdout="".join(out_parts),
      stderr="".join(err_parts),
      message=f"Static checks PASSED ({', '.join(required_checks)}).",
      receipt=sealed_receipt,
  )


def dispatch_run_test_static_gate(script: Any) -> int:
  """Dispatches the ``workflow_gates.py run-test-static`` CLI subcommand.

  Args:
    script: Active ``WorkflowGatesScript`` instance providing parsed arguments
      and bound stdout/stderr streams.

  Returns:
    Process exit code (``0`` on pass, non-zero or ``2`` on static failure).
  """
  raw_timeout = getattr(script, "static_timeout", None)
  try:
    validated_timeout = (
        DEFAULT_STATIC_CHECK_TIMEOUT_SECONDS
        if raw_timeout is None
        else _validate_timeout_seconds(raw_timeout)
    )
  except ValueError as exc:
    emit_reflex(
        stream=script.stderr,
        scar_id="ARCH-0024",
        violation_code="INVALID_STATIC_TIMEOUT",
        trigger=str(exc),
        rejected="Running test-static with a non-positive or non-finite timeout.",
        reflex="Pass a finite positive --timeout in seconds and re-run.",
    )
    return 2

  try:
    req = StaticCheckRunRequest(
        repo_root=script.repo_root,
        profile=getattr(script, "static_profile", "state") or "state",
        checks=tuple(getattr(script, "static_checks", ()) or ()),
        src_dir=getattr(script, "src_dir", "") or "",
        venv_python=getattr(script, "venv_python", "") or "",
        plugin_root=getattr(script, "plugin_root", "") or "",
        tests_dir=getattr(script, "tests_dir", "") or "",
        timeout_seconds=validated_timeout,
    )
    result = run_static_checks(req)
  except ValueError as exc:
    emit_reflex(
        stream=script.stderr,
        scar_id="TEST-0010",
        violation_code="INVALID_STATIC_PROFILE",
        trigger=str(exc),
        rejected="Running test-static with an invalid profile or check specification.",
        reflex="Pass a valid --profile (state, repo, auto_remediate) and re-run.",
    )
    return 2

  if getattr(script, "as_json", False):
    payload = {
        "ok": result.ok,
        "exit_code": result.exit_code,
        "cache_hit": result.cache_hit,
        "receipt_written": result.receipt_written,
        "checks_executed": list(result.checks_executed),
        "failed_check": result.failed_check,
        "message": result.message,
    }
    script.stdout.write(json.dumps(payload) + "\n")
  else:
    if result.stdout:
      script.stdout.write(result.stdout)
    if result.stderr:
      script.stderr.write(result.stderr)

  if not result.ok:
    try:
      from lib.gates.autopilot_gates import disarm_autopilot_if_armed

      state_dir = os.path.join(os.path.abspath(script.repo_root), ".workflow", "state")
      disarm_autopilot_if_armed(
          state_dir,
          reason=f"{result.failed_check} failed (exit {result.exit_code})",
      )
    except OSError:
      pass
    if result.failed_check == "static_check":
      emit_reflex(
          stream=script.stderr,
          scar_id="TEST-0010",
          violation_code="STATIC_CHECK_FAILED",
          trigger="scripts/static_check.py reported Python syntax or undefined-symbol errors.",
          rejected="Running functional suites before structural static checks pass.",
          reflex="Fix reported syntax or symbol errors and re-run make test-static.",
      )
      return 2
    if result.failed_check == "test_static_analysis":
      emit_reflex(
          stream=script.stderr,
          scar_id="TEST-0010",
          violation_code="STATIC_ANALYSIS_SUITE_FAILED",
          trigger="tests/test_static_analysis.py failed.",
          rejected="Proceeding when pre-flight static analysis tests fail.",
          reflex="Run python3 tests/test_static_analysis.py directly, fix the regression, and re-run make test-static.",
      )
      return 2
    return result.exit_code
  return 0

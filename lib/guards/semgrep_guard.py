"""Offline Semgrep automated-scar static check runner (GH-525, SCAR-ARCH-0005).

Detects subproject languages, selects matching Makeflow MIT Semgrep rule packs
under ``skills/makeflow/data/rules/<lang>/``, executes ``semgrep`` strictly
offline (``--metrics=off``, ``--disable-version-check``, ``--json``) using a
minimal allowlisted environment, and degrades safely with install instructions
when ``semgrep`` is unavailable.
"""

import argparse
import contextlib
from dataclasses import dataclass
import json
import math
import os
import subprocess
import tempfile
import threading
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from lib.base_script import BaseScript, SilentArgumentParser
from lib.concurrency_gate import (
    AtomicSlotPool,
    ConcurrencyGateTimeoutError,
    SlotLease,
    detect_available_cpus,
)
from lib.config.agent_paths import AgentPathRegistry, PathContext, safe_abspath, safe_getcwd
from lib.config.defaults import (
    DEFAULT_SEMGREP_JOBS,
    DEFAULT_SEMGREP_LOCK_WAIT_SECONDS,
    DEFAULT_SEMGREP_MAX_CONCURRENT_RUNS,
    DEFAULT_SEMGREP_RULE_TIMEOUT_SECONDS,
    PLUGIN_ROOT,
    SEMGREP_JOBS_ENV_VAR,
    SEMGREP_LOCK_WAIT_ENV_VAR,
    SEMGREP_MAX_CONCURRENT_ENV_VAR,
    SEMGREP_RULE_TIMEOUT_ENV_VAR,
)
from lib.config.loader import WorkflowConfigLoader
from lib.config.normalizers import (
    _parse_auto_or_positive_int,
    _parse_finite_float,
    _union_path_lists,
    _union_str_lists,
)
from lib.config.paths import expand_semgrep_rule_path
from lib.guards.semgrep_rules import (
    DEFAULT_RULES_DIR,
    EXTERNAL_LANGUAGE_DIR_ALIASES,
    EXTERNAL_NON_RULE_DIRS,
    FRAMEWORKS_RULES_SUBDIR,
    GENERIC_SEMGREP_LANGUAGES,
    PACK_NON_RULE_DIRS,
    SEMGREP_LANGUAGE_ALIASES,
    discover_semgrep_rule_files,
    extract_rule_file_languages,
    validate_pack_semgrep_rules,
    validate_semgrep_rules,
)
from lib.optional_tools import (
    find_optional_tool,
    format_tool_install_instructions,
    is_makeflow_checkout,
)
from lib.python_files import (
    SKIP_SCAN_DIRS,
    is_ignored_dir_target,
    normalize_targets,
)
from lib.reference_manuals import (
    FRAMEWORK_PARENT_LANGUAGES,
    normalize_framework_key,
)
from lib.reflex import REFLEX_EXIT_CODE, emit_reflex
from lib.repo_tree import RepoTreeCollector, RepoTreeError
from lib.scars.ontology import VALID_SCAR_FRAMEWORKS, expand_query_languages
from lib.signal_trap import SignalTrap

DEFAULT_SEMGREP_TIMEOUT_SECONDS = 120.0
DEFAULT_SEMGREP_TERMINATE_TIMEOUT_SECONDS = 2.0
SMALL_TARGET_FILE_THRESHOLD = 4
SEMGREP_POOL_NAME = "semgrep"


def _parse_budget_int(raw: Union[str, int], field_name: str) -> Union[str, int]:
  """Validates ``"auto"`` or a positive integer budget value, raising ``ValueError`` otherwise."""
  if isinstance(raw, bool):
    raise ValueError(f"Invalid {field_name}: {raw!r} (booleans are not allowed)")
  if not isinstance(raw, bool) and isinstance(raw, int):
    if raw < 1:
      raise ValueError(f"Invalid {field_name}: {raw} (must be >= 1)")
    return raw
  if isinstance(raw, str):
    stripped = raw.strip()
    if stripped.lower() == "auto":
      return "auto"
    if stripped.isascii() and stripped.isdigit() and int(stripped) >= 1:
      return int(stripped)
  raise ValueError(
      f"Invalid {field_name}: {raw!r} (expected 'auto' or positive integer)"
  )


def resolve_semgrep_jobs(
    raw: Union[str, int] = DEFAULT_SEMGREP_JOBS,
    *,
    available_cpus: Optional[int] = None,
) -> int:
  """Resolves Semgrep ``-j`` thread count from config or hardware CPU budget.

  When ``raw`` is ``"auto"``, scales as ``min(4, max(1, C // 2))`` where ``C``
  is ``detect_available_cpus()``.

  Args:
    raw: ``"auto"`` or a positive integer thread count.
    available_cpus: Optional CPU count override for deterministic testing.

  Returns:
    Positive integer thread count passed to ``semgrep scan -j``.

  Raises:
    ValueError: If ``raw`` or ``available_cpus`` is invalid.
  """
  parsed = _parse_budget_int(raw, "semgrep.jobs")
  if not isinstance(parsed, bool) and isinstance(parsed, int):
    return parsed
  cpus = detect_available_cpus() if available_cpus is None else available_cpus
  if isinstance(cpus, bool) or not isinstance(cpus, int) or cpus < 1:
    raise ValueError(f"available_cpus must be a positive integer, got {cpus!r}")
  return min(4, max(1, cpus // 2))


def resolve_semgrep_max_concurrent(
    raw: Union[str, int] = DEFAULT_SEMGREP_MAX_CONCURRENT_RUNS,
    *,
    available_cpus: Optional[int] = None,
) -> int:
  """Resolves host-wide ``pools/semgrep`` slot capacity from config or hardware CPUs.

  When ``raw`` is ``"auto"``, scales as ``max(1, min(2, C // 8))`` so 16+ core
  hosts allow 2 concurrent Semgrep runs and smaller hosts serialize to 1.

  Args:
    raw: ``"auto"`` or a positive integer slot count.
    available_cpus: Optional CPU count override for deterministic testing.

  Returns:
    Positive integer host pool capacity for ``pools/semgrep``.

  Raises:
    ValueError: If ``raw`` or ``available_cpus`` is invalid.
  """
  parsed = _parse_budget_int(raw, "semgrep.maxConcurrentRuns")
  if not isinstance(parsed, bool) and isinstance(parsed, int):
    return parsed
  cpus = detect_available_cpus() if available_cpus is None else available_cpus
  if isinstance(cpus, bool) or not isinstance(cpus, int) or cpus < 1:
    raise ValueError(f"available_cpus must be a positive integer, got {cpus!r}")
  return max(1, min(2, cpus // 8))


def _format_semgrep_timeout_flag(rule_timeout_seconds: float) -> str:
  """Formats ``--timeout`` as a positive integer string accepted by both pysemgrep and osemgrep."""
  return str(max(1, int(math.ceil(rule_timeout_seconds))))


def _is_small_target_scan(
    target_list: Sequence[str],
    *,
    repo_root: str,
    threshold: int = SMALL_TARGET_FILE_THRESHOLD,
) -> bool:
  """Returns True when ``target_list`` resolves to ``threshold`` or fewer regular files."""
  count = 0
  for raw_target in target_list:
    candidate = (
        raw_target
        if os.path.isabs(raw_target)
        else os.path.join(repo_root, raw_target)
    )
    if os.path.isfile(candidate):
      count += 1
      if count > threshold:
        return False
    elif os.path.isdir(candidate):
      for current_dir, dirnames, filenames in os.walk(candidate):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in SKIP_SCAN_DIRS
            and not is_ignored_dir_target(os.path.join(current_dir, d))
        ]
        for fname in filenames:
          if os.path.isfile(os.path.join(current_dir, fname)):
            count += 1
            if count > threshold:
              return False
  return True


def _resolve_semgrep_runtime_budget(
    *,
    jobs: Optional[Union[str, int]] = None,
    max_concurrent_runs: Optional[Union[str, int]] = None,
    rule_timeout_seconds: Optional[float] = None,
    lock_wait_seconds: Optional[float] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[int, int, float, float]:
  """Resolves effective Semgrep thread, pool-slot, rule-timeout, and lock-wait budgets."""
  source = os.environ if env is None else env

  raw_jobs: Union[str, int]
  if jobs is not None:
    raw_jobs = jobs
  else:
    env_jobs = _parse_auto_or_positive_int(source.get(SEMGREP_JOBS_ENV_VAR), None)
    raw_jobs = env_jobs if env_jobs is not None else DEFAULT_SEMGREP_JOBS

  raw_max_conc: Union[str, int]
  if max_concurrent_runs is not None:
    raw_max_conc = max_concurrent_runs
  else:
    env_conc = _parse_auto_or_positive_int(
        source.get(SEMGREP_MAX_CONCURRENT_ENV_VAR), None
    )
    raw_max_conc = (
        env_conc if env_conc is not None else DEFAULT_SEMGREP_MAX_CONCURRENT_RUNS
    )

  if rule_timeout_seconds is not None:
    if (
        isinstance(rule_timeout_seconds, bool)
        or not isinstance(rule_timeout_seconds, (int, float))
        or not math.isfinite(float(rule_timeout_seconds))
        or float(rule_timeout_seconds) <= 0.0
    ):
      raise ValueError(
          f"rule_timeout_seconds must be a finite positive number, got {rule_timeout_seconds!r}"
      )
    effective_rule_timeout = float(rule_timeout_seconds)
  else:
    effective_rule_timeout = _parse_finite_float(
        source.get(SEMGREP_RULE_TIMEOUT_ENV_VAR),
        DEFAULT_SEMGREP_RULE_TIMEOUT_SECONDS,
        min_val=0.0,
        strict_gt=True,
    )

  if lock_wait_seconds is not None:
    if (
        isinstance(lock_wait_seconds, bool)
        or not isinstance(lock_wait_seconds, (int, float))
        or not math.isfinite(float(lock_wait_seconds))
        or float(lock_wait_seconds) < 0.0
    ):
      raise ValueError(
          f"lock_wait_seconds must be a finite non-negative number, got {lock_wait_seconds!r}"
      )
    effective_lock_wait = float(lock_wait_seconds)
  else:
    effective_lock_wait = _parse_finite_float(
        source.get(SEMGREP_LOCK_WAIT_ENV_VAR),
        DEFAULT_SEMGREP_LOCK_WAIT_SECONDS,
        min_val=0.0,
        strict_gt=False,
    )

  return (
      resolve_semgrep_jobs(raw_jobs),
      resolve_semgrep_max_concurrent(raw_max_conc),
      effective_rule_timeout,
      effective_lock_wait,
  )

EXTENSION_TO_LANGUAGE: Dict[str, str] = {
    ".bash": "bash",
    ".c": "c",
    ".cc": "cpp",
    ".cjs": "javascript",
    ".clj": "clojure",
    ".cljc": "clojure",
    ".cljs": "clojure",
    ".cpp": "cpp",
    ".cs": "csharp",
    ".cxx": "cpp",
    ".dart": "dart",
    ".ex": "elixir",
    ".exs": "elixir",
    ".go": "go",
    ".h": "c",
    ".hpp": "cpp",
    ".java": "java",
    ".jl": "julia",
    ".js": "javascript",
    ".jsx": "javascript",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".lua": "lua",
    ".mjs": "javascript",
    ".ml": "ocaml",
    ".mli": "ocaml",
    ".php": "php",
    ".py": "python",
    ".r": "r",
    ".rb": "ruby",
    ".rs": "rust",
    ".scala": "scala",
    ".sh": "bash",
    ".sql": "sql",
    ".swift": "swift",
    ".ts": "typescript",
    ".tsx": "typescript",
}

_ALLOWED_SEMGREP_ENV_KEYS: Tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "VIRTUAL_ENV",
    "PYTHONUTF8",
)

_OPT_IN_SEMGREP_AUTH_ENV_KEYS: Tuple[str, ...] = (
    "SEMGREP_APP_TOKEN",
    "SEMGREP_SETTINGS_FILE",
)

CONFIG_EXTENSION_TO_LANGUAGE: Dict[str, str] = {
    ".dockerfile": "dockerfile",
    ".hcl": "hcl",
    ".htm": "html",
    ".html": "html",
    ".json": "json",
    ".sol": "solidity",
    ".tf": "terraform",
    ".tfvars": "terraform",
    ".toml": "toml",
    ".xml": "xml",
    ".yaml": "yaml",
    ".yml": "yaml",
}

_EXTERNAL_NON_RULE_DIRS = EXTERNAL_NON_RULE_DIRS


@dataclass(frozen=True)
class SemgrepFinding:
  """Immutable representation of one Semgrep rule violation.

  Attributes:
    rule_id: Raw Semgrep ``check_id`` string.
    scar_id: Canonical Makeflow scar ID from rule metadata or rule ID suffix.
    path: Repository-relative or reported file path.
    line: 1-based starting line number of the match.
    severity: Diagnostic severity (``ERROR``, ``WARNING``, or ``INFO``).
    message: Human-readable rule violation message.
    pack_id: Optional owning Scar Pack ID when emitted by an active Scar Pack.
    enforcement: Optional effective enforcement mode (``"strict"`` or
      ``"advisory"``) when emitted by an active Scar Pack.
  """

  rule_id: str
  scar_id: str
  path: str
  line: int
  severity: str
  message: str
  pack_id: str = ""
  enforcement: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this finding to a JSON-ready dictionary.

    Returns:
      Dictionary containing ``rule_id``, ``scar_id``, ``path``, ``line``,
      ``severity``, ``message``, and optional pack attribution keys.
    """
    payload: Dict[str, Any] = {
        "rule_id": self.rule_id,
        "scar_id": self.scar_id,
        "path": self.path,
        "line": self.line,
        "severity": self.severity,
        "message": self.message,
    }
    if self.pack_id:
      payload["pack_id"] = self.pack_id
    if self.enforcement:
      payload["enforcement"] = self.enforcement
    return payload


@dataclass(frozen=True)
class SemgrepRunResult:
  """Immutable outcome returned by ``run_semgrep_scan``.

  Attributes:
    status: Execution status (``PASSED``, ``VIOLATIONS``, ``NO_MATCHING_RULES``,
      ``SKIPPED_MISSING_SEMGREP``, or ``ERROR``).
    languages: Sorted tuple of detected target languages.
    rule_packs: Sorted tuple of local rule pack paths selected for scanning.
    findings: Tuple of blocking ``SemgrepFinding`` records.
    errors: Tuple of execution or engine error messages.
    semgrep_path: Resolved ``semgrep`` executable path, or empty string.
    install_instructions: Actionable install instructions when ``semgrep`` is
      missing.
    extra_configs: Tuple of opt-in remote Registry or Pro ``--config`` specs.
    pro_enabled: True when Semgrep Pro Engine (``--pro``) was explicitly enabled.
    advisory_findings: Tuple of non-blocking Scar Pack ``SemgrepFinding``
      records (advisory packs or non-ERROR findings in strict packs).
    active_packs: Tuple of active Scar Pack IDs whose rules mounted for this scan.
    skipped_packs: Tuple of skipped or disabled Scar Pack IDs.
    frameworks: Sorted tuple of active Layer 2 framework keys whose bundled
      rules were scoped for this scan.
  """

  status: str
  languages: Tuple[str, ...] = ()
  rule_packs: Tuple[str, ...] = ()
  findings: Tuple[SemgrepFinding, ...] = ()
  errors: Tuple[str, ...] = ()
  semgrep_path: str = ""
  install_instructions: str = ""
  extra_configs: Tuple[str, ...] = ()
  pro_enabled: bool = False
  advisory_findings: Tuple[SemgrepFinding, ...] = ()
  active_packs: Tuple[str, ...] = ()
  skipped_packs: Tuple[str, ...] = ()
  frameworks: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this scan result to a JSON-ready dictionary.

    Returns:
      Dictionary with status, detected languages, active frameworks, rule packs,
      blocking and advisory findings, pack summaries, errors, executable path,
      install instructions, extra configs, and Pro toggle.
    """
    return {
        "status": self.status,
        "languages": list(self.languages),
        "frameworks": list(self.frameworks),
        "rule_packs": list(self.rule_packs),
        "findings": [f.to_dict() for f in self.findings],
        "advisory_findings": [f.to_dict() for f in self.advisory_findings],
        "active_packs": list(self.active_packs),
        "skipped_packs": list(self.skipped_packs),
        "errors": list(self.errors),
        "semgrep_path": self.semgrep_path,
        "install_instructions": self.install_instructions,
        "extra_configs": list(self.extra_configs),
        "pro_enabled": self.pro_enabled,
    }


def detect_repo_languages(
    targets: Union[str, os.PathLike, Iterable[Union[str, os.PathLike]]],
    *,
    repo_root: Optional[str] = None,
    ignore_dirs: Sequence[str] = tuple(sorted(SKIP_SCAN_DIRS)),
) -> Tuple[str, ...]:
  """Detects supported programming languages present across target paths.

  Skips ignored tooling, cache, and workflow directories and uses
  ``followlinks=False`` to avoid symlink directory cycles.

  Args:
    targets: Single path or iterable of files or directories to inspect.
    repo_root: Optional base directory used to resolve relative targets.
    ignore_dirs: Directory basenames excluded during traversal.

  Returns:
    Sorted tuple of unique canonical lowercase language identifiers.
  """
  ignored_set = frozenset(ignore_dirs)
  abs_base = os.path.abspath(repo_root) if repo_root else None
  detected: Set[str] = set()

  for raw_target in normalize_targets(targets):
    if os.path.isabs(raw_target) or abs_base is None:
      abs_target = os.path.abspath(raw_target)
    else:
      abs_target = os.path.abspath(os.path.join(abs_base, raw_target))

    if os.path.isfile(abs_target):
      ext = os.path.splitext(abs_target)[1].lower()
      lang = EXTENSION_TO_LANGUAGE.get(ext)
      if lang:
        detected.add(lang)
      continue

    if not os.path.isdir(abs_target):
      continue
    if is_ignored_dir_target(abs_target, base_dir=abs_base, ignore_dirs=ignored_set):
      continue

    for _root, dirs, filenames in os.walk(abs_target, followlinks=False):
      dirs[:] = sorted(d for d in dirs if d not in ignored_set)
      for fname in filenames:
        ext = os.path.splitext(fname)[1].lower()
        lang = EXTENSION_TO_LANGUAGE.get(ext)
        if lang:
          detected.add(lang)

  return tuple(sorted(detected))


def _detect_config_lang_for_file(filename: str) -> Optional[str]:
  """Maps a single filename to a Semgrep config/IaC language token if known."""
  base = os.path.basename(filename).lower()
  if base == "dockerfile" or base.startswith("dockerfile."):
    return "dockerfile"
  ext = os.path.splitext(base)[1]
  return CONFIG_EXTENSION_TO_LANGUAGE.get(ext)


def detect_config_languages(
    targets: Union[str, os.PathLike, Iterable[Union[str, os.PathLike]]],
    *,
    repo_root: Optional[str] = None,
    ignore_dirs: Sequence[str] = tuple(sorted(SKIP_SCAN_DIRS)),
) -> Tuple[str, ...]:
  """Detects configuration and IaC languages present across target paths.

  Inspects files for Dockerfile, Terraform, HCL, YAML, JSON, HTML, XML, TOML,
  and Solidity markers without changing ``detect_repo_languages`` behavior.

  Args:
    targets: Single path or iterable of files or directories to inspect.
    repo_root: Optional base directory used to resolve relative targets.
    ignore_dirs: Directory basenames excluded during traversal.

  Returns:
    Sorted tuple of unique detected configuration or IaC language identifiers.
  """
  ignored_set = frozenset(ignore_dirs)
  abs_base = os.path.abspath(repo_root) if repo_root else None
  detected: Set[str] = set()

  for raw_target in normalize_targets(targets):
    if os.path.isabs(raw_target) or abs_base is None:
      abs_target = os.path.abspath(raw_target)
    else:
      abs_target = os.path.abspath(os.path.join(abs_base, raw_target))

    if os.path.isfile(abs_target):
      lang = _detect_config_lang_for_file(abs_target)
      if lang:
        detected.add(lang)
      continue

    if not os.path.isdir(abs_target):
      continue
    if is_ignored_dir_target(abs_target, base_dir=abs_base, ignore_dirs=ignored_set):
      continue

    for _root, dirs, filenames in os.walk(abs_target, followlinks=False):
      dirs[:] = sorted(d for d in dirs if d not in ignored_set)
      for fname in filenames:
        lang = _detect_config_lang_for_file(fname)
        if lang:
          detected.add(lang)

  return tuple(sorted(detected))


def _has_scannable_files(
    targets: Union[str, os.PathLike, Iterable[Union[str, os.PathLike]]],
    *,
    repo_root: Optional[str] = None,
    ignore_dirs: Sequence[str] = tuple(sorted(SKIP_SCAN_DIRS)),
) -> bool:
  """Returns True when at least one non-ignored file exists in ``targets``."""
  ignored_set = frozenset(ignore_dirs)
  abs_base = os.path.abspath(repo_root) if repo_root else None

  for raw_target in normalize_targets(targets):
    if os.path.isabs(raw_target) or abs_base is None:
      abs_target = os.path.abspath(raw_target)
    else:
      abs_target = os.path.abspath(os.path.join(abs_base, raw_target))

    if os.path.isfile(abs_target):
      return True
    if not os.path.isdir(abs_target):
      continue
    if is_ignored_dir_target(abs_target, base_dir=abs_base, ignore_dirs=ignored_set):
      continue
    for _root, dirs, filenames in os.walk(abs_target, followlinks=False):
      dirs[:] = sorted(d for d in dirs if d not in ignored_set)
      if filenames:
        return True
  return False


def is_remote_semgrep_config(config_spec: str) -> bool:
  """Returns True when ``config_spec`` names a Semgrep Registry pack or remote URL.

  Args:
    config_spec: Raw Semgrep ``--config`` string such as ``"p/security-audit"``,
      ``"r/python.lang"``, ``"auto"``, ``"https://..."``, or a local path.

  Returns:
    True when the spec resolves remotely via Semgrep Registry or HTTP(S),
    False when it represents a local filesystem directory or file path.
  """
  cleaned = str(config_spec or "").strip()
  if not cleaned:
    return False
  lowered = cleaned.lower()
  if lowered in ("auto", "policy"):
    return True
  return lowered.startswith(("p/", "r/", "s/", "http://", "https://"))


def _dir_has_yaml_files(directory: str) -> bool:
  """Returns True when ``directory`` contains at least one ``.yaml`` or ``.yml`` file."""
  for _root, dirs, files in os.walk(directory, followlinks=False):
    dirs[:] = sorted(
        d
        for d in dirs
        if d not in _EXTERNAL_NON_RULE_DIRS
        and d.lower() not in _EXTERNAL_NON_RULE_DIRS
    )
    for fname in files:
      if fname.lower().endswith((".yaml", ".yml")):
        return True
  return False


def _rule_file_matches_languages(
    abs_file: str,
    active_semgrep_tokens: Set[str],
    generic_allowed: bool,
) -> bool:
  """Checks whether a candidate rule file matches active target languages or generic rules."""
  file_langs = extract_rule_file_languages(abs_file)
  if file_langs is None:
    return False
  for tok in file_langs:
    if tok in GENERIC_SEMGREP_LANGUAGES and generic_allowed:
      return True
    canonical = EXTERNAL_LANGUAGE_DIR_ALIASES.get(tok, tok)
    if tok in active_semgrep_tokens or canonical in active_semgrep_tokens:
      return True
  return False


def _collect_language_safe_from_dir(
    abs_dir: str,
    active_canonical_langs: Set[str],
    active_semgrep_tokens: Set[str],
    generic_allowed: bool,
    out_paths: List[str],
) -> None:
  """Recursively selects language-matched packs and rule files from an external rule directory."""
  try:
    entries = sorted(os.listdir(abs_dir))
  except OSError:
    return

  for name in entries:
    lowered = name.lower()
    if name in _EXTERNAL_NON_RULE_DIRS or lowered in _EXTERNAL_NON_RULE_DIRS:
      continue
    child_path = os.path.abspath(os.path.join(abs_dir, name))
    if os.path.isdir(child_path):
      if os.path.islink(child_path):
        continue
      mapped_lang = EXTERNAL_LANGUAGE_DIR_ALIASES.get(lowered)
      if mapped_lang is not None:
        if mapped_lang == "generic":
          if generic_allowed and _dir_has_yaml_files(child_path):
            out_paths.append(child_path)
        elif mapped_lang in active_canonical_langs:
          if _dir_has_yaml_files(child_path):
            out_paths.append(child_path)
        continue
      _collect_language_safe_from_dir(
          child_path,
          active_canonical_langs,
          active_semgrep_tokens,
          generic_allowed,
          out_paths,
      )
    elif os.path.isfile(child_path) and lowered.endswith((".yaml", ".yml")):
      if _rule_file_matches_languages(
          child_path,
          active_semgrep_tokens,
          generic_allowed,
      ):
        out_paths.append(child_path)


def select_extra_rule_configs(
    extra_rule_dirs: Sequence[str],
    extra_configs: Sequence[str],
    detected_languages: Sequence[str],
    config_languages: Sequence[str] = (),
    *,
    has_scannable_files: bool = True,
    repo_root: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
) -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]:
  """Validates and filters user-configured Semgrep rule directories and configs safely.

  Prunes non-matching language subdirectories (including community packs and
  GitLab ``rules/<license>/<lang>/`` layouts), skips non-Semgrep YAML files
  such as ``mappings/``, filters flat YAML rule files by declared ``languages``
  so language-A rules never load for language-B-only targets, and fails closed
  on missing local paths.

  Args:
    extra_rule_dirs: Configured local rule directory or file paths.
    extra_configs: Configured Semgrep Registry specs (``p/...``, ``r/...``) or
      local config paths.
    detected_languages: Detected programming languages in the scan targets.
    config_languages: Detected config/IaC languages (such as ``terraform`` or
      ``dockerfile``) in the scan targets.
    has_scannable_files: True when targets contain scannable files so
      ``generic`` and ``universal`` rules may apply.
    repo_root: Optional workspace root for relative and ``{workspace}`` paths.
    agent: Optional active agent name for ``{agent_data}`` token expansion.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional plugin root override for ``{plugin_root}`` expansion.

  Returns:
    Three-tuple ``(local_configs, remote_configs, errors)`` containing
    deduplicated local paths, opt-in remote Registry specs, and validation
    error messages for any missing local paths.
  """
  active_canonical_langs: Set[str] = set()
  for lang in detected_languages:
    active_canonical_langs.update(expand_query_languages(lang))
  for cfg_lang in config_languages:
    cleaned_cfg = str(cfg_lang or "").strip().lower()
    if cleaned_cfg:
      active_canonical_langs.add(cleaned_cfg)

  active_semgrep_tokens: Set[str] = set(active_canonical_langs)
  for lang in list(active_canonical_langs):
    active_semgrep_tokens.update(SEMGREP_LANGUAGE_ALIASES.get(lang, ()))
  for alias, canonical in EXTERNAL_LANGUAGE_DIR_ALIASES.items():
    if canonical in active_canonical_langs:
      active_semgrep_tokens.add(alias)

  generic_allowed = bool(has_scannable_files)

  local_candidates: List[str] = []
  remote_configs: List[str] = []
  seen_remote: Set[str] = set()
  errors: List[str] = []

  def _process_local_entry(raw_entry: str, field_name: str) -> None:
    cleaned = str(raw_entry or "").strip()
    if not cleaned:
      return
    expanded = expand_semgrep_rule_path(
        cleaned,
        workspace_dir=repo_root,
        agent=agent,
        home_dir=home_dir,
        plugin_root=plugin_root,
    )
    if not expanded or not os.path.exists(expanded):
      errors.append(
          f"Configured {field_name} path does not exist: '{cleaned}'."
      )
      return
    if os.path.isfile(expanded):
      if _rule_file_matches_languages(
          expanded,
          active_semgrep_tokens,
          generic_allowed,
      ):
        local_candidates.append(expanded)
      return
    if os.path.isdir(expanded):
      _collect_language_safe_from_dir(
          expanded,
          active_canonical_langs,
          active_semgrep_tokens,
          generic_allowed,
          local_candidates,
      )

  for raw_dir in extra_rule_dirs or ():
    _process_local_entry(raw_dir, "semgrep.extraRuleDirs")

  for raw_cfg in extra_configs or ():
    cleaned = str(raw_cfg or "").strip()
    if not cleaned:
      continue
    if is_remote_semgrep_config(cleaned):
      if cleaned not in seen_remote:
        seen_remote.add(cleaned)
        remote_configs.append(cleaned)
    else:
      _process_local_entry(cleaned, "semgrep.extraConfigs")

  deduped_local: List[str] = []
  seen_real: Set[str] = set()
  for path in local_candidates:
    real_key = os.path.realpath(path)
    if real_key not in seen_real:
      seen_real.add(real_key)
      deduped_local.append(path)

  return tuple(deduped_local), tuple(remote_configs), tuple(errors)


def resolve_default_rule_tiers(
    *,
    repo_root: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    rules_dir: str = DEFAULT_RULES_DIR,
) -> Tuple[str, ...]:
  """Resolves existing Makeflow default Semgrep rule tier directories in precedence order.

  Probes optional project-local ``<repo_root>/.workflow/rules``, optional
  user-global ``<agent_plugin_data>/rules``, and bundled Tier 1 ``rules_dir``.
  Absent optional tiers are skipped without error and remaining paths are
  deduplicated by ``os.path.realpath``.

  Args:
    repo_root: Optional workspace root directory for project-local tier discovery.
    agent: Optional active agent name override for user-global tier discovery.
    home_dir: Optional home directory override for hermetic testing.
    rules_dir: Bundled Tier 1 Semgrep rules root directory.

  Returns:
    Ordered tuple of existing absolute rule tier directory paths.
  """
  candidates: List[str] = []
  if repo_root:
    candidates.append(os.path.abspath(os.path.join(repo_root, ".workflow", "rules")))
  profile = AgentPathRegistry(home_dir=home_dir).get_profile(agent)
  candidates.append(os.path.abspath(os.path.join(profile.plugin_data_dir, "rules")))
  if rules_dir:
    candidates.append(os.path.abspath(rules_dir))

  existing: List[str] = []
  seen_real: Set[str] = set()
  for path in candidates:
    if not os.path.isdir(path):
      continue
    real_key = os.path.realpath(path)
    if real_key not in seen_real:
      seen_real.add(real_key)
      existing.append(path)
  return tuple(existing)


def select_rule_packs(
    languages: Sequence[str],
    *,
    rules_dir: str = DEFAULT_RULES_DIR,
    include_generic: bool = False,
) -> Tuple[str, ...]:
  """Selects existing local Semgrep rule pack directories for ``languages``.

  Expands superset languages via ``expand_query_languages`` (for example
  ``typescript`` also checks ``javascript`` rules, and ``cpp`` also checks ``c``
  rules). When ``include_generic`` is True, also includes language-agnostic
  ``generic`` and ``universal`` subdirectories when present.

  Args:
    languages: Detected or requested canonical language names.
    rules_dir: Root directory containing ``<lang>/<SCAR-ID>.yaml`` files.
    include_generic: When True, include ``generic`` and ``universal`` rule
      subdirectories alongside matching language packs.

  Returns:
    Sorted tuple of absolute language pack directory paths containing at least
    one ``*.yaml`` or ``*.yml`` rule file.
  """
  if not rules_dir or not os.path.isdir(rules_dir):
    return ()
  if not languages and not include_generic:
    return ()
  candidate_langs: Set[str] = set()
  for lang in languages:
    candidate_langs.update(expand_query_languages(lang))
  if include_generic:
    candidate_langs.update(("generic", "universal"))

  selected: List[str] = []
  for lang in sorted(candidate_langs):
    pack_dir = os.path.abspath(os.path.join(rules_dir, lang))
    if not os.path.isdir(pack_dir):
      continue
    try:
      has_yaml = any(
          fname.lower().endswith((".yaml", ".yml"))
          for fname in os.listdir(pack_dir)
          if os.path.isfile(os.path.join(pack_dir, fname))
      )
    except OSError:
      has_yaml = False
    if has_yaml:
      selected.append(pack_dir)
  return tuple(selected)


def _make_walk_collector(
    repo_root: str,
    *,
    ignore_dirs: Sequence[str] = tuple(sorted(SKIP_SCAN_DIRS)),
) -> RepoTreeCollector:
  """Builds a fallback ``RepoTreeCollector`` backed by ``os.walk`` for non-Git directories."""
  ignored_set = frozenset(ignore_dirs)
  abs_root = os.path.abspath(repo_root)

  def _walk_runner(cmd: List[str], cwd: str) -> subprocess.CompletedProcess:
    rel_files: List[str] = []
    for current_root, dirs, filenames in os.walk(abs_root, followlinks=False):
      dirs[:] = sorted(d for d in dirs if d not in ignored_set)
      filenames.sort()
      for fname in filenames:
        full = os.path.join(current_root, fname)
        rel = os.path.relpath(full, abs_root).replace(os.sep, "/")
        if rel and rel != ".":
          rel_files.append(rel)
    rel_files.sort()
    payload = "\x00".join(rel_files) + ("\x00" if rel_files else "")
    return subprocess.CompletedProcess(
        args=cmd, returncode=0, stdout=payload, stderr=""
    )

  return RepoTreeCollector(abs_root, runner=_walk_runner)


def detect_repo_frameworks(
    repo_root: str,
    *,
    plugin_root: Optional[str] = None,
) -> Tuple[str, ...]:
  """Detects active Layer 2 repository frameworks deterministically via ``detect_stack()``.

  Composes ``lib.stack_detect.detect_stack`` directly so framework manifest
  parsing stays single-sourced (`SCAR-ARCH-0009`). When ``repo_root`` is not a
  Git repository, falls back cleanly to an ``os.walk`` ``RepoTreeCollector``
  while skipping ``SKIP_SCAN_DIRS``.

  Args:
    repo_root: Repository root directory to inspect for framework manifests.
    plugin_root: Optional Makeflow plugin root override.

  Returns:
    Sorted tuple of unique canonical lowercase framework keys detected from
    repository manifests.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return ()
  from lib.stack_detect import detect_stack

  abs_root = os.path.abspath(repo_root)
  if not os.path.exists(os.path.join(abs_root, ".git")):
    result = detect_stack(
        abs_root,
        collector=_make_walk_collector(abs_root),
        plugin_root=plugin_root,
        pack_discoverer=lambda **_: (),
    )
  else:
    try:
      result = detect_stack(
          abs_root,
          plugin_root=plugin_root,
          pack_discoverer=lambda **_: (),
      )
    except RepoTreeError:
      result = detect_stack(
          abs_root,
          collector=_make_walk_collector(abs_root),
          plugin_root=plugin_root,
          pack_discoverer=lambda **_: (),
      )
  normalized_fws: Set[str] = set()
  for raw_fw in result.frameworks.keys():
    canon = normalize_framework_key(raw_fw)
    if canon in VALID_SCAR_FRAMEWORKS:
      normalized_fws.add(canon)
  return tuple(sorted(normalized_fws))


def _normalize_requested_frameworks(
    frameworks: Sequence[str],
) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
  """Normalizes explicit framework tokens and validates membership in ``VALID_SCAR_FRAMEWORKS``."""
  normalized: Set[str] = set()
  errors: List[str] = []
  for raw_item in frameworks:
    for part in str(raw_item or "").split(","):
      cleaned = part.strip()
      if not cleaned:
        continue
      fw_key = normalize_framework_key(cleaned)
      if not fw_key or fw_key not in VALID_SCAR_FRAMEWORKS:
        errors.append(
            f"Unsupported framework '{cleaned}' in --frameworks "
            f"(expected a canonical key from VALID_SCAR_FRAMEWORKS)."
        )
      else:
        normalized.add(fw_key)
  return tuple(sorted(normalized)), tuple(errors)


def select_framework_rule_packs(
    frameworks: Sequence[str],
    *,
    rules_dir: str = DEFAULT_RULES_DIR,
) -> Tuple[str, ...]:
  """Selects bundled or tier Semgrep YAML rule files for active ``frameworks``.

  Looks up ``<rules_dir>/frameworks/<fw>/`` for each normalized framework key
  and collects ``*.yaml`` / ``*.yml`` rule files while excluding non-rule
  fixture directories (``PACK_NON_RULE_DIRS``).

  Args:
    frameworks: Detected or explicitly requested framework keys.
    rules_dir: Root directory containing ``frameworks/<fw>/<SCAR-FW-...>.yaml``.

  Returns:
    Sorted deduplicated tuple of absolute framework rule YAML file paths.
  """
  if not rules_dir or not frameworks:
    return ()
  frameworks_root = os.path.abspath(
      os.path.join(rules_dir, FRAMEWORKS_RULES_SUBDIR)
  )
  if not os.path.isdir(frameworks_root):
    return ()

  selected: List[str] = []
  seen_real: Set[str] = set()
  norm_fws = sorted({
      canon
      for fw in frameworks
      for canon in (normalize_framework_key(str(fw)),)
      if canon and canon in VALID_SCAR_FRAMEWORKS
  })
  for fw in norm_fws:
    fw_dir = os.path.abspath(os.path.join(frameworks_root, fw))
    if not os.path.isdir(fw_dir):
      continue
    for rule_file in discover_semgrep_rule_files(
        fw_dir, exclude_dirs=PACK_NON_RULE_DIRS
    ):
      real_key = os.path.realpath(rule_file)
      if real_key not in seen_real:
        seen_real.add(real_key)
        selected.append(rule_file)
  return tuple(selected)


def _build_semgrep_env(
    env: Optional[Mapping[str, str]] = None,
    *,
    allow_auth_env: bool = False,
) -> Dict[str, str]:
  """Constructs a minimal allowlisted subprocess environment for Semgrep."""
  source = os.environ if env is None else env
  clean: Dict[str, str] = {}
  allowed_keys = (
      _ALLOWED_SEMGREP_ENV_KEYS + _OPT_IN_SEMGREP_AUTH_ENV_KEYS
      if allow_auth_env
      else _ALLOWED_SEMGREP_ENV_KEYS
  )
  for key in allowed_keys:
    val = source.get(key)
    if val is not None:
      clean[key] = val
  clean["SEMGREP_SEND_METRICS"] = "off"
  clean["SEMGREP_ENABLE_VERSION_CHECK"] = "0"
  return clean


def _extract_scar_id(result_entry: Mapping[str, Any]) -> str:
  """Extracts the canonical scar ID from a Semgrep JSON result entry."""
  extra = result_entry.get("extra")
  if isinstance(extra, Mapping):
    meta = extra.get("metadata")
    if isinstance(meta, Mapping):
      meta_id = str(meta.get("scar_id") or "").strip()
      if meta_id:
        return meta_id
  check_id = str(result_entry.get("check_id") or "").strip()
  if "." in check_id:
    tail = check_id.rsplit(".", 1)[-1].strip()
    if tail.startswith("SCAR-"):
      return tail
  return check_id or "UNKNOWN-SCAR"


def _parse_semgrep_json_output(
    raw_stdout: str,
) -> Tuple[Tuple[SemgrepFinding, ...], Tuple[str, ...]]:
  """Parses structured ``semgrep --json`` stdout into findings and engine errors."""
  if not raw_stdout.strip():
    return (), ()
  payload = json.loads(raw_stdout)
  if not isinstance(payload, dict):
    raise ValueError(
        f"Expected JSON object from semgrep --json, got {type(payload).__name__}."
    )

  findings: List[SemgrepFinding] = []
  for item in payload.get("results") or []:
    if not isinstance(item, Mapping):
      continue
    rule_id = str(item.get("check_id") or "").strip()
    scar_id = _extract_scar_id(item)
    path = str(item.get("path") or "").strip()
    start = item.get("start")
    raw_line = start.get("line", 0) if isinstance(start, Mapping) else 0
    line = (
        raw_line
        if isinstance(raw_line, int) and not isinstance(raw_line, bool)
        else 0
    )
    extra = item.get("extra") if isinstance(item.get("extra"), Mapping) else {}
    severity = str(extra.get("severity") or "ERROR").strip().upper()
    message = str(extra.get("message") or "").strip()
    findings.append(
        SemgrepFinding(
            rule_id=rule_id,
            scar_id=scar_id,
            path=path,
            line=line,
            severity=severity,
            message=message,
        )
    )

  engine_errors: List[str] = []
  for err in payload.get("errors") or []:
    if isinstance(err, Mapping):
      msg = str(err.get("message") or err.get("long_msg") or err.get("short_msg") or err)
      engine_errors.append(msg.strip())
    elif err:
      engine_errors.append(str(err).strip())

  return tuple(findings), tuple(engine_errors)


def _close_subprocess_pipes(proc: subprocess.Popen) -> None:
  """Closes open stdout and stderr pipes on a completed or terminated subprocess."""
  for stream in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
    if stream is not None:
      try:
        stream.close()
      except OSError:
        pass


def _terminate_and_reap_semgrep_proc(
    proc: subprocess.Popen,
    terminate_timeout: float,
) -> None:
  """Terminates a live Semgrep child via SIGTERM with SIGKILL escalation and reaps it."""
  wait_budget = max(0.0, float(terminate_timeout))
  if proc.poll() is None:
    try:
      proc.terminate()
    except OSError:
      pass
    try:
      proc.wait(timeout=wait_budget)
    except subprocess.TimeoutExpired:
      try:
        proc.kill()
      except OSError:
        pass
      try:
        proc.wait(timeout=wait_budget)
      except (subprocess.TimeoutExpired, OSError):
        pass
    except OSError:
      pass


def _run_semgrep_subprocess(
    cmd: Sequence[str],
    *,
    cwd: str,
    env: Mapping[str, str],
    timeout: float,
    pool: Optional[AtomicSlotPool] = None,
    terminate_timeout: Optional[float] = None,
) -> Tuple[int, str, str]:
  """Runs Semgrep via ``subprocess.Popen`` under an optional host slot and scoped ``SignalTrap``."""
  effective_terminate_timeout = (
      DEFAULT_SEMGREP_TERMINATE_TIMEOUT_SECONDS
      if terminate_timeout is None
      else float(terminate_timeout)
  )
  state_lock = threading.RLock()
  active_proc: List[Optional[subprocess.Popen]] = [None]
  active_lease: List[Optional[SlotLease]] = [None]
  spawn_in_flight: List[bool] = [False]

  def _cleanup_on_signal() -> None:
    with state_lock:
      if spawn_in_flight[0] and active_proc[0] is None:
        # Defer child termination and slot release to finally so a child
        # returned right before active_proc registration is stopped first.
        return
      proc_to_stop = active_proc[0]
      lease_to_release = active_lease[0]
      active_proc[0] = None
      active_lease[0] = None
    try:
      if proc_to_stop is not None:
        _terminate_and_reap_semgrep_proc(
            proc_to_stop, effective_terminate_timeout
        )
        SignalTrap.reap_zombies()
    finally:
      if lease_to_release is not None:
        lease_to_release.release()

  use_signal_trap = threading.current_thread() is threading.main_thread()
  trap_ctx = (
      SignalTrap(exit_on_signal=True, cleanup_on_exit=False)
      if use_signal_trap
      else contextlib.nullcontext(None)
  )

  with trap_ctx as trap:
    if trap is not None:
      trap.register_cleanup(_cleanup_on_signal)

    lease: Optional[SlotLease] = None
    proc: Optional[subprocess.Popen] = None
    try:
      lease = pool.acquire() if pool is not None else None
      with state_lock:
        active_lease[0] = lease
        spawn_in_flight[0] = True

      proc = subprocess.Popen(
          list(cmd),
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          text=True,
          cwd=cwd,
          env=dict(env),
          shell=False,
      )
      with state_lock:
        active_proc[0] = proc
        spawn_in_flight[0] = False

      stdout_text, stderr_text = proc.communicate(timeout=timeout)
      with state_lock:
        if active_proc[0] is proc:
          active_proc[0] = None

      returncode = proc.returncode if proc.returncode is not None else 1
      return returncode, stdout_text or "", stderr_text or ""
    finally:
      if proc is not None:
        try:
          if proc.poll() is None:
            _terminate_and_reap_semgrep_proc(proc, effective_terminate_timeout)
        finally:
          _close_subprocess_pipes(proc)
          with state_lock:
            if active_proc[0] is proc:
              active_proc[0] = None
      with state_lock:
        spawn_in_flight[0] = False
        if active_lease[0] is lease:
          active_lease[0] = None
      if lease is not None:
        lease.release()


def _derive_explicit_ticket_files(
    target_list: Sequence[str],
    active_root: str,
) -> Optional[Tuple[str, ...]]:
  """Returns normalized repo-relative POSIX paths when ``target_list`` contains only explicit files."""
  if not target_list:
    return None
  resolved_root = os.path.realpath(active_root)
  rel_files: List[str] = []
  for raw_target in target_list:
    abs_target = (
        os.path.abspath(raw_target)
        if os.path.isabs(raw_target)
        else os.path.abspath(os.path.join(active_root, raw_target))
    )
    if not os.path.isfile(abs_target):
      return None
    real_target = os.path.realpath(abs_target)
    try:
      rel = os.path.relpath(real_target, resolved_root).replace(os.sep, "/")
    except ValueError:
      return None
    if rel == ".." or rel.startswith("../"):
      return None
    rel_files.append(rel)
  return tuple(sorted(set(rel_files))) if rel_files else None


def run_semgrep_scan(
    targets: Union[str, os.PathLike, Iterable[Union[str, os.PathLike]]],
    *,
    repo_root: Optional[str] = None,
    rules_dir: str = DEFAULT_RULES_DIR,
    languages: Optional[Sequence[str]] = None,
    frameworks: Optional[Sequence[str]] = None,
    semgrep_path: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    timeout: float = DEFAULT_SEMGREP_TIMEOUT_SECONDS,
    extra_rule_dirs: Sequence[str] = (),
    extra_configs: Sequence[str] = (),
    enable_pro: bool = False,
    include_default_tiers: bool = True,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    jobs: Optional[Union[str, int]] = None,
    max_concurrent_runs: Optional[Union[str, int]] = None,
    rule_timeout_seconds: Optional[float] = None,
    lock_wait_seconds: Optional[float] = None,
    lock_dir: Optional[str] = None,
    use_host_pool: bool = True,
    config: Optional[Mapping[str, Any]] = None,
    include_packs: bool = True,
    ticket_files: Optional[Iterable[str]] = None,
    state_dir: Optional[str] = None,
) -> SemgrepRunResult:
  """Executes Makeflow Semgrep automated-scar, Scar Pack, and user-configured rules against ``targets``.

  Defaults to offline execution across ``.workflow/rules``,
  ``<agent_plugin_data>/rules``, bundled Tier 1 rules, configured
  ``extra_rule_dirs``, and active matching Scar Pack ``rules/`` directories.
  Active packs respect per-pack and global ``packs.enforcement``: ``"strict"``
  fails closed on ``ERROR``-severity pack findings while ``"advisory"`` (and
  non-``ERROR`` strict findings) report without blocking progression.
  Applies hardware-scaled ``-j`` and explicit ``--timeout`` flags and forces
  ``-j 1`` for 4 or fewer target files. Launches ``semgrep`` via
  ``subprocess.Popen`` under the host-wide ``pools/semgrep`` atomic pool and a
  scoped main-thread ``SignalTrap``. Terminates and reaps the child process
  with ``SIGKILL`` escalation before releasing the slot. Restores prior OS
  ``SIGINT`` and ``SIGTERM`` handlers on return. Opt-in ``enable_pro`` and
  remote Registry ``extra_configs`` pass ``--pro`` and allowlisted Semgrep auth
  variables only when explicitly enabled.

  Args:
    targets: Single path or iterable of target files or directories to scan.
    repo_root: Repository root directory used for ``.venv/bin`` discovery,
      relative target resolution, and subprocess working directory.
    rules_dir: Bundled Tier 1 root directory containing ``<lang>/<SCAR-ID>.yaml``
      and ``frameworks/<fw>/<SCAR-FW-...>.yaml``.
    languages: Optional explicit language filter overriding auto-detection.
    frameworks: Optional explicit framework override bypassing automatic
      ``detect_stack()`` manifest detection.
    semgrep_path: Optional explicit path to the ``semgrep`` executable.
    env: Optional environment mapping overriding ``os.environ``.
    timeout: Subprocess timeout in seconds (default 120).
    extra_rule_dirs: Optional user-configured local Semgrep rule directories or
      YAML files filtered safely by detected languages.
    extra_configs: Optional Semgrep Registry specs (such as ``p/security-audit``)
      or local config paths.
    enable_pro: When True, passes ``--pro`` and forwards ``SEMGREP_APP_TOKEN``.
    include_default_tiers: When True, auto-discovers existing
      ``.workflow/rules`` and ``<agent_plugin_data>/rules`` alongside
      ``rules_dir``.
    agent: Optional active agent identifier for user-global path expansion.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional plugin root override for ``{plugin_root}`` expansion.
    jobs: Optional Semgrep ``-j`` setting (``"auto"`` or positive integer).
    max_concurrent_runs: Optional ``pools/semgrep`` slot capacity (``"auto"``
      or positive integer).
    rule_timeout_seconds: Optional per-rule ``--timeout`` budget in seconds.
    lock_wait_seconds: Optional maximum seconds to wait for a Semgrep pool slot.
    lock_dir: Optional root lock directory override for ``pools/semgrep``.
    use_host_pool: When True, acquires a host-wide ``pools/semgrep`` slot before
      spawning ``semgrep``.
    config: Optional pre-resolved workflow configuration dictionary used for
      active Scar Pack discovery.
    include_packs: When True (default), auto-mounts active matching Scar Pack
      ``rules/`` directories with strict vs advisory enforcement.
    ticket_files: Optional explicit ticket-scoped relative file paths for pack
      activation.
    state_dir: Optional ``.workflow/state`` directory path for pack discovery.

  Returns:
    Immutable ``SemgrepRunResult`` capturing scan status, blocking and advisory
    findings, active/skipped packs, or safe missing-tool fallback guidance.
  """
  active_root = os.path.abspath(repo_root) if repo_root else PLUGIN_ROOT
  target_list = normalize_targets(targets)
  if not target_list:
    target_list = [active_root]

  effective_home = (
      home_dir
      if home_dir is not None
      else (env.get("HOME") if env is not None else None)
  )

  if languages is not None:
    detected_langs = tuple(
        sorted({str(lang).strip().lower() for lang in languages if str(lang).strip()})
    )
    config_langs: Tuple[str, ...] = ()
    has_files = any(
        lang in GENERIC_SEMGREP_LANGUAGES or lang == "universal"
        for lang in detected_langs
    )
  else:
    detected_langs = detect_repo_languages(target_list, repo_root=active_root)
    config_langs = detect_config_languages(target_list, repo_root=active_root)
    has_files = bool(detected_langs or config_langs) or _has_scannable_files(
        target_list, repo_root=active_root
    )

  if frameworks is not None:
    active_frameworks, fw_errors = _normalize_requested_frameworks(frameworks)
    if fw_errors:
      return SemgrepRunResult(
          status="ERROR",
          languages=detected_langs,
          errors=fw_errors,
          pro_enabled=bool(enable_pro),
      )
  else:
    repo_frameworks = detect_repo_frameworks(
        active_root, plugin_root=plugin_root
    )
    if repo_frameworks and detected_langs:
      expanded_target_langs: Set[str] = set()
      for lang in detected_langs:
        expanded_target_langs.update(expand_query_languages(lang))
      active_frameworks = tuple(
          fw
          for fw in repo_frameworks
          if expanded_target_langs.intersection(
              FRAMEWORK_PARENT_LANGUAGES.get(fw, ())
          )
      )
    elif repo_frameworks and not detected_langs:
      active_frameworks = ()
    else:
      active_frameworks = ()

  extra_local_packs, remote_configs, config_errors = select_extra_rule_configs(
      extra_rule_dirs=extra_rule_dirs,
      extra_configs=extra_configs,
      detected_languages=detected_langs,
      config_languages=config_langs,
      has_scannable_files=has_files,
      repo_root=active_root,
      agent=agent,
      home_dir=effective_home,
      plugin_root=plugin_root,
  )
  if config_errors:
    return SemgrepRunResult(
        status="ERROR",
        languages=detected_langs,
        frameworks=active_frameworks,
        errors=config_errors,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
    )

  tier_dirs = (
      resolve_default_rule_tiers(
          repo_root=active_root,
          agent=agent,
          home_dir=effective_home,
          rules_dir=rules_dir,
      )
      if include_default_tiers
      else ((os.path.abspath(rules_dir),) if rules_dir and os.path.isdir(rules_dir) else ())
  )
  combined_packs: List[str] = []
  seen_real: Set[str] = set()
  for tier_dir in tier_dirs:
    for pack in select_rule_packs(
        detected_langs, rules_dir=tier_dir, include_generic=has_files
    ):
      real_key = os.path.realpath(pack)
      if real_key not in seen_real:
        seen_real.add(real_key)
        combined_packs.append(pack)
    for fw_pack in select_framework_rule_packs(
        active_frameworks, rules_dir=tier_dir
    ):
      real_key = os.path.realpath(fw_pack)
      if real_key not in seen_real:
        seen_real.add(real_key)
        combined_packs.append(fw_pack)
  for extra_pack in extra_local_packs:
    real_key = os.path.realpath(extra_pack)
    if real_key not in seen_real:
      seen_real.add(real_key)
      combined_packs.append(extra_pack)

  mounted_scar_packs: Tuple[Any, ...] = ()
  skipped_pack_ids: Tuple[str, ...] = ()
  waived_pack_keys: Set[Tuple[str, str]] = set()
  if include_packs:
    from lib.packs.compliance import (
        is_semgrep_finding_waived,
        validate_pack_waivers,
    )
    from lib.packs.discovery import load_ticket_packs
    from lib.packs.manifest import PackValidationError
    from lib.packs.mounting import resolve_active_pack_semgrep_rules
    from lib.packs.scoping import resolve_active_packs

    eff_ticket_files = (
        ticket_files
        if ticket_files is not None
        else _derive_explicit_ticket_files(target_list, active_root)
    )
    eff_pack_state_dir = (
        state_dir
        if state_dir is not None
        else os.path.join(active_root, ".workflow", "state")
    )
    try:
      mounted_scar_packs, skipped_pack_ids = resolve_active_pack_semgrep_rules(
          ticket_files=eff_ticket_files,
          phase="diff",
          config=config,
          state_dir=eff_pack_state_dir,
          workspace_dir=active_root,
          agent=agent,
          home_dir=effective_home,
          plugin_root=plugin_root,
          env=env,
      )
      if mounted_scar_packs and eff_pack_state_dir:
        ticket_spec = load_ticket_packs(eff_pack_state_dir)
        if ticket_spec.waivers:
          activation = resolve_active_packs(
              ticket_files=eff_ticket_files,
              phase="diff",
              config=config,
              state_dir=eff_pack_state_dir,
              workspace_dir=active_root,
              agent=agent,
              home_dir=effective_home,
              plugin_root=plugin_root,
              env=env,
          )
          w_ok, valid_waivers, w_errs = validate_pack_waivers(
              ticket_spec.waivers, activation.active_packs
          )
          if not w_ok:
            return SemgrepRunResult(
                status="ERROR",
                languages=detected_langs,
                frameworks=active_frameworks,
                errors=w_errs,
                extra_configs=remote_configs,
                pro_enabled=bool(enable_pro),
            )
          waived_pack_keys = {(w.pack_id, w.rule_id) for w in valid_waivers}
    except PackValidationError as exc:
      return SemgrepRunResult(
          status="ERROR",
          languages=detected_langs,
          frameworks=active_frameworks,
          errors=(str(exc),),
          extra_configs=remote_configs,
          pro_enabled=bool(enable_pro),
      )

  core_packs = tuple(combined_packs)
  all_mounted_rule_paths: List[str] = list(core_packs)
  for mp in mounted_scar_packs:
    for rp in mp.rule_paths:
      real_key = os.path.realpath(rp)
      if real_key not in seen_real:
        seen_real.add(real_key)
        all_mounted_rule_paths.append(rp)

  packs = tuple(all_mounted_rule_paths)
  active_pack_ids = tuple(mp.pack_id for mp in mounted_scar_packs)
  if not packs and not remote_configs:
    return SemgrepRunResult(
        status="NO_MATCHING_RULES",
        languages=detected_langs,
        frameworks=active_frameworks,
        rule_packs=(),
        extra_configs=(),
        pro_enabled=bool(enable_pro),
        active_packs=active_pack_ids,
        skipped_packs=skipped_pack_ids,
    )

  resolved_semgrep = semgrep_path or find_optional_tool(
      "semgrep", repo_root=active_root, env=env
  )
  if not resolved_semgrep:
    instructions = format_tool_install_instructions(
        "semgrep",
        is_makeflow_checkout=is_makeflow_checkout(active_root),
    )
    return SemgrepRunResult(
        status="SKIPPED_MISSING_SEMGREP",
        languages=detected_langs,
        frameworks=active_frameworks,
        rule_packs=packs,
        install_instructions=instructions,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
        active_packs=active_pack_ids,
        skipped_packs=skipped_pack_ids,
    )

  try:
    resolved_jobs, resolved_max_conc, resolved_rule_timeout, resolved_lock_wait = (
        _resolve_semgrep_runtime_budget(
            jobs=jobs,
            max_concurrent_runs=max_concurrent_runs,
            rule_timeout_seconds=rule_timeout_seconds,
            lock_wait_seconds=lock_wait_seconds,
            env=env,
        )
    )
  except ValueError as exc:
    return SemgrepRunResult(
        status="ERROR",
        languages=detected_langs,
        frameworks=active_frameworks,
        rule_packs=packs,
        errors=(str(exc),),
        semgrep_path=resolved_semgrep,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
        active_packs=active_pack_ids,
        skipped_packs=skipped_pack_ids,
    )

  def _execute_one_scan(
      cfg_specs: Sequence[str],
      scan_target_paths: Sequence[str],
      *,
      allow_auth: bool,
  ) -> Tuple[Tuple[SemgrepFinding, ...], Tuple[str, ...], Optional[str], int]:
    eff_jobs = (
        1
        if _is_small_target_scan(scan_target_paths, repo_root=active_root)
        else resolved_jobs
    )
    cmd: List[str] = [
        resolved_semgrep,
        "scan",
        "--metrics=off",
        "--disable-version-check",
        "--json",
        "-j",
        str(eff_jobs),
        "--timeout",
        _format_semgrep_timeout_flag(resolved_rule_timeout),
    ]
    if enable_pro:
      cmd.append("--pro")
    for cfg_spec in cfg_specs:
      cmd.extend(["--config", cfg_spec])
    for ignored in sorted(SKIP_SCAN_DIRS):
      cmd.extend(["--exclude", ignored])
    cmd.append("--")
    cmd.extend(scan_target_paths)

    pool = (
        AtomicSlotPool(
            SEMGREP_POOL_NAME,
            max_slots=resolved_max_conc,
            lock_dir=lock_dir,
            workspace_path=active_root,
            wait_seconds=resolved_lock_wait,
            register_signal_trap=False,
            env=env,
            home_dir=effective_home,
        )
        if use_host_pool
        else None
    )
    try:
      returncode, stdout_text, stderr_text = _run_semgrep_subprocess(
          cmd,
          cwd=active_root,
          env=_build_semgrep_env(env, allow_auth_env=allow_auth),
          timeout=timeout,
          pool=pool,
      )
    except ConcurrencyGateTimeoutError as exc:
      return (), (), str(exc), 1
    except (OSError, subprocess.SubprocessError) as exc:
      return (), (), f"Failed to execute semgrep: {exc}", 1

    try:
      found, eng_errs = _parse_semgrep_json_output(stdout_text)
    except (ValueError, json.JSONDecodeError) as exc:
      err_detail = stderr_text.strip() or str(exc)
      return (), (), f"Failed to parse semgrep JSON output: {err_detail}", returncode or 1

    err_msgs = list(eng_errs)
    if returncode != 0 and not err_msgs:
      cleaned_stderr = stderr_text.strip()
      err_msgs.append(
          cleaned_stderr or f"semgrep exited with status {returncode}."
      )

    if not found and (returncode != 0 or err_msgs):
      return (), tuple(err_msgs), err_msgs[0], returncode
    return found, tuple(err_msgs), None, returncode

  blocking_findings: List[SemgrepFinding] = []
  advisory_findings: List[SemgrepFinding] = []
  all_engine_errors: List[str] = []
  advisory_engine_errors: List[str] = []
  had_nonzero_exit = False

  if core_packs or remote_configs:
    core_found, core_eng_errs, core_fatal, core_rc = _execute_one_scan(
        (*core_packs, *remote_configs),
        target_list,
        allow_auth=bool(enable_pro or remote_configs),
    )
    if core_fatal is not None:
      return SemgrepRunResult(
          status="ERROR",
          languages=detected_langs,
          frameworks=active_frameworks,
          rule_packs=packs,
          errors=core_eng_errs if core_eng_errs else (core_fatal,),
          semgrep_path=resolved_semgrep,
          extra_configs=remote_configs,
          pro_enabled=bool(enable_pro),
          active_packs=active_pack_ids,
          skipped_packs=skipped_pack_ids,
      )
    if core_rc != 0:
      had_nonzero_exit = True
    blocking_findings.extend(core_found)
    all_engine_errors.extend(core_eng_errs)

  for mp in mounted_scar_packs:
    pack_found, pack_eng_errs, pack_fatal, pack_rc = _execute_one_scan(
        mp.rule_paths,
        mp.target_files,
        allow_auth=bool(enable_pro),
    )
    if mp.enforcement == "advisory":
      if pack_fatal is not None:
        adv_items = pack_eng_errs if pack_eng_errs else (pack_fatal,)
        advisory_engine_errors.extend(
            f"[ADVISORY][{mp.pack_id}] {err}" for err in adv_items
        )
        continue
      if pack_eng_errs:
        advisory_engine_errors.extend(
            f"[ADVISORY][{mp.pack_id}] {err}" for err in pack_eng_errs
        )
      elif pack_rc != 0:
        advisory_engine_errors.append(
            f"[ADVISORY][{mp.pack_id}] semgrep exited with status {pack_rc}."
        )
    else:
      if pack_fatal is not None:
        fatal_items = pack_eng_errs if pack_eng_errs else (pack_fatal,)
        return SemgrepRunResult(
            status="ERROR",
            languages=detected_langs,
            frameworks=active_frameworks,
            rule_packs=packs,
            findings=tuple(blocking_findings),
            advisory_findings=tuple(advisory_findings),
            errors=tuple(all_engine_errors)
            + tuple(fatal_items)
            + tuple(advisory_engine_errors),
            semgrep_path=resolved_semgrep,
            extra_configs=remote_configs,
            pro_enabled=bool(enable_pro),
            active_packs=active_pack_ids,
            skipped_packs=skipped_pack_ids,
        )
      if pack_rc != 0:
        had_nonzero_exit = True
      all_engine_errors.extend(pack_eng_errs)
    for finding in pack_found:
      tagged = SemgrepFinding(
          rule_id=finding.rule_id,
          scar_id=finding.scar_id,
          path=finding.path,
          line=finding.line,
          severity=finding.severity,
          message=finding.message,
          pack_id=mp.pack_id,
          enforcement=mp.enforcement,
      )
      if mp.enforcement == "strict" and tagged.severity == "ERROR":
        if waived_pack_keys and is_semgrep_finding_waived(
            mp.pack_id, tagged.rule_id, tagged.scar_id, waived_pack_keys
        ):
          advisory_findings.append(tagged)
        else:
          blocking_findings.append(tagged)
      else:
        advisory_findings.append(tagged)

  combined_errors = tuple(all_engine_errors) + tuple(advisory_engine_errors)

  if blocking_findings:
    return SemgrepRunResult(
        status="VIOLATIONS",
        languages=detected_langs,
        frameworks=active_frameworks,
        rule_packs=packs,
        findings=tuple(blocking_findings),
        advisory_findings=tuple(advisory_findings),
        errors=combined_errors,
        semgrep_path=resolved_semgrep,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
        active_packs=active_pack_ids,
        skipped_packs=skipped_pack_ids,
    )

  if all_engine_errors or had_nonzero_exit:
    return SemgrepRunResult(
        status="ERROR",
        languages=detected_langs,
        frameworks=active_frameworks,
        rule_packs=packs,
        findings=(),
        advisory_findings=tuple(advisory_findings),
        errors=combined_errors or ("semgrep exited with a non-zero status.",),
        semgrep_path=resolved_semgrep,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
        active_packs=active_pack_ids,
        skipped_packs=skipped_pack_ids,
    )

  return SemgrepRunResult(
      status="PASSED",
      languages=detected_langs,
      frameworks=active_frameworks,
      rule_packs=packs,
      findings=(),
      advisory_findings=tuple(advisory_findings),
      errors=tuple(advisory_engine_errors),
      semgrep_path=resolved_semgrep,
      extra_configs=remote_configs,
      pro_enabled=bool(enable_pro),
      active_packs=active_pack_ids,
      skipped_packs=skipped_pack_ids,
  )


def _dir_contains_any_subdir(
    root_dir: str, target_names: Iterable[str]
) -> bool:
  """Returns True when any nested directory under ``root_dir`` matches ``target_names``."""
  lowered_targets = {str(name).strip().lower() for name in target_names if str(name).strip()}
  if not lowered_targets or not os.path.isdir(root_dir):
    return False
  for _cur, dirs, _files in os.walk(root_dir, followlinks=False):
    for dname in dirs:
      if dname.lower() in lowered_targets:
        return True
  return False


def validate_rules_with_semgrep(
    rules_dir: str = DEFAULT_RULES_DIR,
    *,
    repo_root: Optional[str] = None,
    semgrep_path: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    timeout: float = DEFAULT_SEMGREP_TIMEOUT_SECONDS,
    max_concurrent_runs: Optional[Union[str, int]] = None,
    rule_timeout_seconds: Optional[float] = None,
    lock_wait_seconds: Optional[float] = None,
    lock_dir: Optional[str] = None,
    use_host_pool: bool = True,
    exclude_non_rule_dirs: bool = True,
) -> Tuple[str, Tuple[str, ...]]:
  """Compiles and validates local Semgrep rule packs or a single rule file offline via ``semgrep scan``.

  Avoids ``semgrep --validate`` network fetches to ``semgrep.dev`` by running
  ``semgrep scan`` offline against an empty temporary directory. Runs
  ``semgrep`` via ``subprocess.Popen`` with ``-j 1`` and ``--timeout <T>`` under
  the ``pools/semgrep`` pool and a scoped ``SignalTrap``. Terminates and reaps
  the child process with ``SIGKILL`` escalation before releasing the slot.
  Restores prior OS ``SIGINT`` and ``SIGTERM`` handlers when validation returns.

  Args:
    rules_dir: Root directory containing Semgrep YAML rule files, or a single
      ``*.yaml`` / ``*.yml`` Semgrep rule file path.
    repo_root: Optional repository root directory checked for ``.venv/bin``.
    semgrep_path: Optional explicit path to the ``semgrep`` executable.
    env: Optional environment mapping overriding ``os.environ``.
    timeout: Subprocess timeout in seconds (default 120).
    max_concurrent_runs: Optional ``pools/semgrep`` slot capacity override.
    rule_timeout_seconds: Optional per-rule ``--timeout`` budget in seconds.
    lock_wait_seconds: Optional maximum wait time for a Semgrep pool slot.
    lock_dir: Optional root lock directory override for ``pools/semgrep``.
    use_host_pool: When True, acquires a host-wide ``pools/semgrep`` slot before
      spawning ``semgrep``.
    exclude_non_rule_dirs: When True on a directory, excludes non-rule fixture
      subdirectories (``PACK_NON_RULE_DIRS``) and passes discovered rule files
      explicitly to ``--config`` so Scar Pack test fixtures do not break
      offline compilation.

  Returns:
    Tuple ``(status, errors)`` where ``status`` is ``"PASSED"``,
    ``"SKIPPED_MISSING_SEMGREP"``, or ``"ERROR"``.
  """
  active_root = os.path.abspath(repo_root) if repo_root else PLUGIN_ROOT
  abs_rules_dir = os.path.abspath(rules_dir)
  config_args: List[str] = []
  if os.path.isfile(abs_rules_dir):
    if not abs_rules_dir.lower().endswith((".yaml", ".yml")):
      return (
          "ERROR",
          (f"Semgrep rule file '{abs_rules_dir}' must end with .yaml or .yml.",),
      )
    config_args = [abs_rules_dir]
  elif not os.path.isdir(abs_rules_dir):
    return (
        "ERROR",
        (f"No Semgrep *.yaml rule files found in '{abs_rules_dir}'.",),
    )
  else:
    discovered = discover_semgrep_rule_files(
        abs_rules_dir,
        exclude_dirs=PACK_NON_RULE_DIRS if exclude_non_rule_dirs else None,
    )
    if not discovered:
      return (
          "ERROR",
          (f"No Semgrep *.yaml rule files found in '{abs_rules_dir}'.",),
      )
    if exclude_non_rule_dirs and _dir_contains_any_subdir(
        abs_rules_dir, PACK_NON_RULE_DIRS
    ):
      config_args = discovered
    else:
      config_args = [abs_rules_dir]

  resolved_semgrep = semgrep_path or find_optional_tool(
      "semgrep", repo_root=active_root, env=env
  )
  if not resolved_semgrep:
    return ("SKIPPED_MISSING_SEMGREP", ())

  try:
    _jobs, resolved_max_conc, resolved_rule_timeout, resolved_lock_wait = (
        _resolve_semgrep_runtime_budget(
            jobs=1,
            max_concurrent_runs=max_concurrent_runs,
            rule_timeout_seconds=rule_timeout_seconds,
            lock_wait_seconds=lock_wait_seconds,
            env=env,
        )
    )
  except ValueError as exc:
    return ("ERROR", (str(exc),))

  effective_home = env.get("HOME") if env is not None else None
  with tempfile.TemporaryDirectory() as empty_target_dir:
    cmd: List[str] = [
        resolved_semgrep,
        "scan",
        "--metrics=off",
        "--disable-version-check",
        "--json",
        "-j",
        "1",
        "--timeout",
        _format_semgrep_timeout_flag(resolved_rule_timeout),
    ]
    for cfg_item in config_args:
      cmd.extend(["--config", cfg_item])
    cmd.extend(["--", empty_target_dir])
    pool = (
        AtomicSlotPool(
            SEMGREP_POOL_NAME,
            max_slots=resolved_max_conc,
            lock_dir=lock_dir,
            workspace_path=active_root,
            wait_seconds=resolved_lock_wait,
            register_signal_trap=False,
            env=env,
            home_dir=effective_home,
        )
        if use_host_pool
        else None
    )
    try:
      returncode, stdout_text, stderr_text = _run_semgrep_subprocess(
          cmd,
          cwd=active_root,
          env=_build_semgrep_env(env),
          timeout=timeout,
          pool=pool,
      )
    except ConcurrencyGateTimeoutError as exc:
      return ("ERROR", (str(exc),))
    except (OSError, subprocess.SubprocessError) as exc:
      return ("ERROR", (f"Failed to execute semgrep rule compilation: {exc}",))

  try:
    _findings, engine_errors = _parse_semgrep_json_output(stdout_text)
  except (ValueError, json.JSONDecodeError) as exc:
    err_detail = stderr_text.strip() or str(exc)
    return (
        "ERROR",
        (f"Failed to parse semgrep rule compilation JSON output: {err_detail}",),
    )

  if returncode != 0 or engine_errors:
    err_msgs = list(engine_errors)
    if not err_msgs:
      cleaned_stderr = stderr_text.strip()
      err_msgs.append(
          cleaned_stderr
          or f"semgrep rule compilation exited with status {returncode}."
      )
    return ("ERROR", tuple(err_msgs))

  return ("PASSED", ())


class SemgrepCheckScript(BaseScript):
  """CLI runner for offline Semgrep automated-scar checks and rule validation (GH-525)."""

  def __init__(self) -> None:
    """Initializes default CLI state for Semgrep rule checks."""
    super().__init__()
    self.repo_root: str = safe_getcwd("") or ""
    self.rules_dir: str = DEFAULT_RULES_DIR
    self.src_dir: Optional[str] = None
    self.targets: List[str] = []
    self.validate_rules_only: bool = False
    self.strict: bool = False
    self.as_json: bool = False
    self.require_semgrep: bool = False
    self.extra_rule_dirs: List[str] = []
    self.extra_configs: List[str] = []
    self.frameworks: Optional[List[str]] = None
    self.enable_pro: bool = False
    self.no_config: bool = False

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI options for Semgrep rule validation and scanning.

    Args:
      args: Optional CLI argument list. Defaults to ``sys.argv[1:]``.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="semgrep_check.py",
        description=(
            "Offline Makeflow Semgrep automated-scar static check runner and "
            "MIT rule validator (GH-525)."
        ),
        epilog=(
            "Examples:\n"
            "  python3 scripts/semgrep_check.py --validate-rules --strict\n"
            "  python3 scripts/semgrep_check.py --repo-root . --strict\n"
            "  python3 scripts/semgrep_check.py --src-dir src --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory to scan (defaults to current directory).",
    )
    parser.add_argument(
        "--rules-dir",
        default=DEFAULT_RULES_DIR,
        help="Root directory of Makeflow Semgrep YAML rules.",
    )
    parser.add_argument(
        "--src-dir",
        default=None,
        help="Optional subdirectory relative to --repo-root to scan.",
    )
    parser.add_argument(
        "--validate-rules",
        action="store_true",
        dest="validate_rules_only",
        help="Validate canonical Semgrep YAML rules, MIT license, and scar mapping only.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Emit Vector 4 Reflex with exit code 2 on rule violations or validation failures.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit structured JSON output.",
    )
    parser.add_argument(
        "--require-semgrep",
        action="store_true",
        help="Fail instead of warning when semgrep is not installed.",
    )
    parser.add_argument(
        "--extra-rule-dir",
        action="append",
        dest="extra_rule_dirs",
        default=[],
        help="Additional local Semgrep rule directory or YAML file (repeatable).",
    )
    parser.add_argument(
        "--extra-config",
        action="append",
        dest="extra_configs",
        default=[],
        help="Additional Semgrep Registry pack (for example p/security-audit) or local config path.",
    )
    parser.add_argument(
        "--frameworks",
        action="append",
        dest="frameworks",
        default=None,
        help="Explicit comma-separated or repeatable framework override (for example react,nextjs).",
    )
    parser.add_argument(
        "--pro",
        action="store_true",
        dest="enable_pro",
        help="Opt into Semgrep Pro Engine (--pro) and allow SEMGREP_APP_TOKEN.",
    )
    parser.add_argument(
        "--no-config",
        action="store_true",
        dest="no_config",
        help="Skip loading semgrep.* settings from cascaded workflow config files.",
    )
    parser.add_argument(
        "targets",
        nargs="*",
        help="Optional explicit files or directories to scan.",
    )
    parsed = parser.parse_args(self.raw_args)
    self.repo_root = safe_abspath(parsed.repo_root or safe_getcwd())
    self.rules_dir = safe_abspath(parsed.rules_dir)
    self.src_dir = parsed.src_dir
    self.validate_rules_only = bool(parsed.validate_rules_only)
    self.strict = bool(parsed.strict)
    self.as_json = bool(parsed.as_json)
    self.require_semgrep = bool(parsed.require_semgrep)
    self.extra_rule_dirs = list(parsed.extra_rule_dirs or [])
    self.extra_configs = list(parsed.extra_configs or [])
    self.frameworks = (
        list(parsed.frameworks) if parsed.frameworks is not None else None
    )
    self.enable_pro = bool(parsed.enable_pro)
    self.no_config = bool(parsed.no_config)
    self.targets = list(parsed.targets or [])

  def _run_rule_validation(self) -> int:
    """Validates canonical YAML rule files and optionally compiles them offline via Semgrep."""
    validation = validate_semgrep_rules(
        rules_dir=self.rules_dir,
        repo_root=self.repo_root,
    )
    if validation.skipped:
      if self.as_json:
        payload = {
            "status": "SKIPPED_MISSING_YAML_PARSER",
            "rules_dir": validation.rules_dir,
            "rule_count": 0,
            "errors": [],
            "warning": validation.skipped_reason,
        }
        self.stdout.write(json.dumps(payload, indent=2) + "\n")
      else:
        self.stderr.write(f"WARNING: {validation.skipped_reason}\n")
      if self.require_semgrep:
        if self.strict and not self.as_json:
          emit_reflex(
              scar_id="SCAR-TEST-0010",
              code="SEMGREP_YAML_PARSER_MISSING",
              trigger=validation.skipped_reason,
              rejected="Running --validate-rules --require-semgrep without ruamel.yaml or PyYAML installed.",
              reflex="Run 'make setup-venv' (or install ruamel.yaml/PyYAML) and re-run --validate-rules.",
              stream=self.stderr,
          )
        return REFLEX_EXIT_CODE if self.strict else 1
      return 0

    all_errors: List[str] = list(validation.errors)
    semgrep_status = "SKIPPED"
    if not all_errors:
      cfg_max_conc: Optional[Union[str, int]] = None
      cfg_rule_timeout: Optional[float] = None
      cfg_lock_wait: Optional[float] = None
      home_dir = os.environ.get("HOME")
      if not self.no_config:
        loaded_cfg = WorkflowConfigLoader(
            context=PathContext(workspace_dir=self.repo_root, home_dir=home_dir)
        ).resolve_workflow_config()
        semgrep_cfg = loaded_cfg.get("semgrep")
        if isinstance(semgrep_cfg, dict):
          cfg_max_conc = semgrep_cfg.get("maxConcurrentRuns")
          cfg_rule_timeout = semgrep_cfg.get("ruleTimeoutSeconds")
          cfg_lock_wait = semgrep_cfg.get("lockWaitSeconds")
      semgrep_status, semgrep_errors = validate_rules_with_semgrep(
          rules_dir=self.rules_dir,
          repo_root=self.repo_root,
          max_concurrent_runs=cfg_max_conc,
          rule_timeout_seconds=cfg_rule_timeout,
          lock_wait_seconds=cfg_lock_wait,
      )
      if semgrep_status == "ERROR":
        all_errors.extend(semgrep_errors)
      elif semgrep_status == "SKIPPED_MISSING_SEMGREP" and self.require_semgrep:
        all_errors.append(
            "semgrep is required for --validate-rules --require-semgrep but was not found."
        )

    is_valid = len(all_errors) == 0
    if self.as_json:
      payload = {
          "status": "VALID" if is_valid else "INVALID",
          "rules_dir": validation.rules_dir,
          "rule_count": len(validation.rules),
          "parser_backend": validation.parser_backend,
          "semgrep_validation": semgrep_status,
          "errors": all_errors,
      }
      self.stdout.write(json.dumps(payload, indent=2) + "\n")
      if is_valid:
        return 0
      return REFLEX_EXIT_CODE if self.strict else 1

    if is_valid:
      extra_note = (
          ", offline semgrep compile PASSED"
          if semgrep_status == "PASSED"
          else ""
      )
      self.stdout.write(
          f"✔ Semgrep rules VALID ({len(validation.rules)} rule(s) verified in "
          f"{validation.rules_dir}{extra_note}).\n"
      )
      return 0

    for err in all_errors:
      self.stderr.write(f"  - {err}\n")
    if self.strict:
      emit_reflex(
          scar_id="SCAR-TEST-0010",
          code="SEMGREP_RULE_VALIDATION_FAILED",
          trigger=f"Semgrep rule validation reported {len(all_errors)} error(s).",
          rejected="Shipping malformed, non-MIT, or unmapped Makeflow Semgrep rules.",
          reflex="Fix the reported rule YAML syntax, MIT license metadata, or scar_id mapping and re-run --validate-rules.",
          stream=self.stderr,
      )
      return REFLEX_EXIT_CODE
    return 1

  def run(self) -> int:
    """Executes rule validation or offline Semgrep automated-scar scanning.

    Returns:
      Zero on pass or safe missing-semgrep fallback, ``2`` on strict violations
      or validation failures, or ``1`` on non-strict failures.
    """
    if self.validate_rules_only:
      return self._run_rule_validation()

    if self.targets:
      scan_targets = list(self.targets)
    elif self.src_dir:
      scan_targets = [self.src_dir]
    else:
      scan_targets = [self.repo_root]

    cfg_extra_dirs: List[str] = []
    cfg_extra_configs: List[str] = []
    cfg_enable_pro = False
    cfg_jobs: Optional[Union[str, int]] = None
    cfg_max_conc: Optional[Union[str, int]] = None
    cfg_rule_timeout: Optional[float] = None
    cfg_lock_wait: Optional[float] = None
    loaded_cfg: Optional[Dict[str, Any]] = None
    home_dir = os.environ.get("HOME")
    if not self.no_config:
      loaded_cfg = WorkflowConfigLoader(
          context=PathContext(workspace_dir=self.repo_root, home_dir=home_dir)
      ).resolve_workflow_config()
      semgrep_cfg = loaded_cfg.get("semgrep")
      if isinstance(semgrep_cfg, dict):
        cfg_extra_dirs = list(semgrep_cfg.get("extraRuleDirs") or [])
        cfg_extra_configs = list(semgrep_cfg.get("extraConfigs") or [])
        cfg_enable_pro = bool(semgrep_cfg.get("enablePro"))
        cfg_jobs = semgrep_cfg.get("jobs")
        cfg_max_conc = semgrep_cfg.get("maxConcurrentRuns")
        cfg_rule_timeout = semgrep_cfg.get("ruleTimeoutSeconds")
        cfg_lock_wait = semgrep_cfg.get("lockWaitSeconds")

    merged_extra_dirs = _union_path_lists(
        cfg_extra_dirs, self.extra_rule_dirs, home_dir=home_dir
    )
    merged_extra_configs = _union_str_lists(
        cfg_extra_configs, self.extra_configs
    )
    merged_enable_pro = bool(cfg_enable_pro or self.enable_pro)

    result = run_semgrep_scan(
        scan_targets,
        repo_root=self.repo_root,
        rules_dir=self.rules_dir,
        frameworks=self.frameworks,
        extra_rule_dirs=merged_extra_dirs,
        extra_configs=merged_extra_configs,
        enable_pro=merged_enable_pro,
        home_dir=home_dir,
        jobs=cfg_jobs,
        max_concurrent_runs=cfg_max_conc,
        rule_timeout_seconds=cfg_rule_timeout,
        lock_wait_seconds=cfg_lock_wait,
        config=loaded_cfg,
        include_packs=not self.no_config,
    )

    if self.as_json:
      self.stdout.write(json.dumps(result.to_dict(), indent=2) + "\n")
      if result.status in ("PASSED", "NO_MATCHING_RULES"):
        return 0
      if result.status == "SKIPPED_MISSING_SEMGREP":
        if self.require_semgrep:
          return REFLEX_EXIT_CODE if self.strict else 1
        return 0
      return REFLEX_EXIT_CODE if self.strict else 1

    if result.status == "NO_MATCHING_RULES":
      self.stdout.write(
          "Semgrep automated-scar check: No matching polyglot rule packs for detected files.\n"
      )
      return 0

    if result.status == "PASSED":
      if result.advisory_findings:
        self.stderr.write(
            f"ADVISORY: Semgrep reported {len(result.advisory_findings)} non-blocking Scar Pack finding(s):\n"
        )
        for finding in result.advisory_findings:
          pack_tag = f"[{finding.pack_id}]" if finding.pack_id else ""
          self.stderr.write(
              f"  [ADVISORY]{pack_tag} {finding.path}:{finding.line}: "
              f"[{finding.severity}][{finding.scar_id}] {finding.message}\n"
          )
      if result.errors:
        self.stderr.write(
            f"ADVISORY: Semgrep reported {len(result.errors)} non-blocking Scar Pack engine error(s):\n"
        )
        for err in result.errors:
          self.stderr.write(f"  - {err}\n")
      lang_str = ", ".join(result.languages) if result.languages else "generic/config"
      fw_suffix = (
          f", frameworks: {', '.join(result.frameworks)}"
          if result.frameworks
          else ""
      )
      if result.pro_enabled:
        mode_str = "pro/online"
      elif result.extra_configs:
        mode_str = "online"
      else:
        mode_str = "offline"
      self.stdout.write(
          f"✔ Semgrep automated-scar check PASSED ({mode_str}, languages: {lang_str}{fw_suffix}).\n"
      )
      return 0

    if result.status == "SKIPPED_MISSING_SEMGREP":
      self.stderr.write(
          "WARNING: semgrep is not installed on PATH or in .venv/bin/semgrep. "
          "Skipping offline Semgrep automated-scar checks; Semgrep-automated "
          "scars remain active as prose scars in workflow_query_scars. "
          f"Install semgrep ({result.install_instructions}).\n"
      )
      if self.require_semgrep:
        if self.strict:
          emit_reflex(
              scar_id="SCAR-TEST-0010",
              code="SEMGREP_REQUIRED_TOOL_MISSING",
              trigger="semgrep executable not found on PATH or in .venv/bin/semgrep while --require-semgrep is set.",
              rejected="Bypassing required deterministic Semgrep automated-scar checks.",
              reflex=f"Install semgrep ({result.install_instructions}) and re-run scripts/semgrep_check.py.",
              stream=self.stderr,
          )
        return REFLEX_EXIT_CODE if self.strict else 1
      return 0

    if result.status == "VIOLATIONS":
      for finding in result.findings:
        pack_tag = f"[{finding.pack_id}] " if finding.pack_id else ""
        self.stderr.write(
            f"  {pack_tag}{finding.path}:{finding.line}: [{finding.scar_id}] {finding.message}\n"
        )
      for finding in result.advisory_findings:
        pack_tag = f"[{finding.pack_id}]" if finding.pack_id else ""
        self.stderr.write(
            f"  [ADVISORY]{pack_tag} {finding.path}:{finding.line}: "
            f"[{finding.severity}][{finding.scar_id}] {finding.message}\n"
        )
      for err in result.errors:
        self.stderr.write(f"  {err}\n")
      if self.strict:
        emit_reflex(
            scar_id="SCAR-TEST-0010",
            code="SEMGREP_SCAR_VIOLATION",
            trigger=f"Semgrep detected {len(result.findings)} automated-scar violation(s).",
            rejected="Advancing code that violates deterministic Makeflow Semgrep scar rules.",
            reflex="Fix the reported automated-scar findings above and re-run scripts/semgrep_check.py.",
            stream=self.stderr,
        )
        return REFLEX_EXIT_CODE
      return 1

    for err in result.errors:
      self.stderr.write(f"Error: {err}\n")
    return REFLEX_EXIT_CODE if self.strict else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
  """Executes ``SemgrepCheckScript`` with optional CLI arguments.

  Args:
    argv: Optional sequence of CLI arguments.

  Returns:
    Process exit code returned by ``SemgrepCheckScript.execute()``.
  """
  return SemgrepCheckScript().execute(
      args=list(argv) if argv is not None else None
  )

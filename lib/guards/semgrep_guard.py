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
    GENERIC_SEMGREP_LANGUAGES,
    SEMGREP_LANGUAGE_ALIASES,
    discover_semgrep_rule_files,
    extract_rule_file_languages,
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
from lib.reflex import REFLEX_EXIT_CODE, emit_reflex
from lib.scars.ontology import expand_query_languages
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
  """

  rule_id: str
  scar_id: str
  path: str
  line: int
  severity: str
  message: str

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this finding to a JSON-ready dictionary.

    Returns:
      Dictionary containing ``rule_id``, ``scar_id``, ``path``, ``line``,
      ``severity``, and ``message``.
    """
    return {
        "rule_id": self.rule_id,
        "scar_id": self.scar_id,
        "path": self.path,
        "line": self.line,
        "severity": self.severity,
        "message": self.message,
    }


@dataclass(frozen=True)
class SemgrepRunResult:
  """Immutable outcome returned by ``run_semgrep_scan``.

  Attributes:
    status: Execution status (``PASSED``, ``VIOLATIONS``, ``NO_MATCHING_RULES``,
      ``SKIPPED_MISSING_SEMGREP``, or ``ERROR``).
    languages: Sorted tuple of detected target languages.
    rule_packs: Sorted tuple of local rule pack paths selected for scanning.
    findings: Tuple of detected ``SemgrepFinding`` records.
    errors: Tuple of execution or engine error messages.
    semgrep_path: Resolved ``semgrep`` executable path, or empty string.
    install_instructions: Actionable install instructions when ``semgrep`` is
      missing.
    extra_configs: Tuple of opt-in remote Registry or Pro ``--config`` specs.
    pro_enabled: True when Semgrep Pro Engine (``--pro``) was explicitly enabled.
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

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this scan result to a JSON-ready dictionary.

    Returns:
      Dictionary with status, detected languages, rule packs, findings, errors,
      executable path, install instructions, extra configs, and Pro toggle.
    """
    return {
        "status": self.status,
        "languages": list(self.languages),
        "rule_packs": list(self.rule_packs),
        "findings": [f.to_dict() for f in self.findings],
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


def run_semgrep_scan(
    targets: Union[str, os.PathLike, Iterable[Union[str, os.PathLike]]],
    *,
    repo_root: Optional[str] = None,
    rules_dir: str = DEFAULT_RULES_DIR,
    languages: Optional[Sequence[str]] = None,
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
) -> SemgrepRunResult:
  """Executes Makeflow Semgrep automated-scar and user-configured rules against ``targets``.

  Defaults to offline execution across ``.workflow/rules``,
  ``<agent_plugin_data>/rules``, bundled Tier 1 rules, and configured
  ``extra_rule_dirs``. Applies hardware-scaled ``-j`` and explicit ``--timeout``
  flags and forces ``-j 1`` for 4 or fewer target files. Launches ``semgrep``
  via ``subprocess.Popen`` under the host-wide ``pools/semgrep`` atomic pool and
  a scoped main-thread ``SignalTrap``. Terminates and reaps the child process
  with ``SIGKILL`` escalation before releasing the slot. Restores prior OS
  ``SIGINT`` and ``SIGTERM`` handlers on return. Opt-in ``enable_pro`` and
  remote Registry ``extra_configs`` pass ``--pro`` and allowlisted Semgrep auth
  variables only when explicitly enabled.

  Args:
    targets: Single path or iterable of target files or directories to scan.
    repo_root: Repository root directory used for ``.venv/bin`` discovery,
      relative target resolution, and subprocess working directory.
    rules_dir: Bundled Tier 1 root directory containing ``<lang>/<SCAR-ID>.yaml``.
    languages: Optional explicit language filter overriding auto-detection.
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

  Returns:
    Immutable ``SemgrepRunResult`` capturing scan status, findings, or safe
    missing-tool fallback guidance.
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
  for extra_pack in extra_local_packs:
    real_key = os.path.realpath(extra_pack)
    if real_key not in seen_real:
      seen_real.add(real_key)
      combined_packs.append(extra_pack)

  packs = tuple(combined_packs)
  if not packs and not remote_configs:
    return SemgrepRunResult(
        status="NO_MATCHING_RULES",
        languages=detected_langs,
        rule_packs=(),
        extra_configs=(),
        pro_enabled=bool(enable_pro),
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
        rule_packs=packs,
        install_instructions=instructions,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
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
        rule_packs=packs,
        errors=(str(exc),),
        semgrep_path=resolved_semgrep,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
    )

  effective_jobs = (
      1
      if _is_small_target_scan(target_list, repo_root=active_root)
      else resolved_jobs
  )

  cmd: List[str] = [
      resolved_semgrep,
      "scan",
      "--metrics=off",
      "--disable-version-check",
      "--json",
      "-j",
      str(effective_jobs),
      "--timeout",
      _format_semgrep_timeout_flag(resolved_rule_timeout),
  ]
  if enable_pro:
    cmd.append("--pro")
  for pack in packs:
    cmd.extend(["--config", pack])
  for remote_cfg in remote_configs:
    cmd.extend(["--config", remote_cfg])
  for ignored in sorted(SKIP_SCAN_DIRS):
    cmd.extend(["--exclude", ignored])
  cmd.append("--")
  cmd.extend(target_list)

  allow_auth_env = bool(enable_pro or remote_configs)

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
        env=_build_semgrep_env(env, allow_auth_env=allow_auth_env),
        timeout=timeout,
        pool=pool,
    )
  except ConcurrencyGateTimeoutError as exc:
    return SemgrepRunResult(
        status="ERROR",
        languages=detected_langs,
        rule_packs=packs,
        errors=(str(exc),),
        semgrep_path=resolved_semgrep,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
    )
  except (OSError, subprocess.SubprocessError) as exc:
    return SemgrepRunResult(
        status="ERROR",
        languages=detected_langs,
        rule_packs=packs,
        errors=(f"Failed to execute semgrep: {exc}",),
        semgrep_path=resolved_semgrep,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
    )

  try:
    findings, engine_errors = _parse_semgrep_json_output(stdout_text)
  except (ValueError, json.JSONDecodeError) as exc:
    err_detail = stderr_text.strip() or str(exc)
    return SemgrepRunResult(
        status="ERROR",
        languages=detected_langs,
        rule_packs=packs,
        errors=(f"Failed to parse semgrep JSON output: {err_detail}",),
        semgrep_path=resolved_semgrep,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
    )

  if findings:
    return SemgrepRunResult(
        status="VIOLATIONS",
        languages=detected_langs,
        rule_packs=packs,
        findings=findings,
        errors=engine_errors,
        semgrep_path=resolved_semgrep,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
    )

  if returncode != 0 or engine_errors:
    err_msgs = list(engine_errors)
    if not err_msgs:
      cleaned_stderr = stderr_text.strip()
      err_msgs.append(
          cleaned_stderr or f"semgrep exited with status {returncode}."
      )
    return SemgrepRunResult(
        status="ERROR",
        languages=detected_langs,
        rule_packs=packs,
        errors=tuple(err_msgs),
        semgrep_path=resolved_semgrep,
        extra_configs=remote_configs,
        pro_enabled=bool(enable_pro),
    )

  return SemgrepRunResult(
      status="PASSED",
      languages=detected_langs,
      rule_packs=packs,
      semgrep_path=resolved_semgrep,
      extra_configs=remote_configs,
      pro_enabled=bool(enable_pro),
  )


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
) -> Tuple[str, Tuple[str, ...]]:
  """Compiles and validates local Semgrep rule packs or a single rule file offline via ``semgrep scan``.

  Avoids ``semgrep --validate`` network fetches to ``semgrep.dev`` by running
  ``semgrep scan`` offline against an empty temporary directory. Runs
  ``semgrep`` via ``subprocess.Popen`` with ``-j 1`` and ``--timeout <T>`` under
  the ``pools/semgrep`` pool and a scoped ``SignalTrap``. Terminates and reaps
  the child process with ``SIGKILL`` escalation before releasing the slot.
  Restores prior OS ``SIGINT`` and ``SIGTERM`` handlers when validation returns.

  Args:
    rules_dir: Root directory containing ``<lang>/<SCAR-ID>.yaml`` files, or a
      single ``*.yaml`` / ``*.yml`` Semgrep rule file path.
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

  Returns:
    Tuple ``(status, errors)`` where ``status`` is ``"PASSED"``,
    ``"SKIPPED_MISSING_SEMGREP"``, or ``"ERROR"``.
  """
  active_root = os.path.abspath(repo_root) if repo_root else PLUGIN_ROOT
  abs_rules_dir = os.path.abspath(rules_dir)
  if os.path.isfile(abs_rules_dir):
    if not abs_rules_dir.lower().endswith((".yaml", ".yml")):
      return (
          "ERROR",
          (f"Semgrep rule file '{abs_rules_dir}' must end with .yaml or .yml.",),
      )
  elif not os.path.isdir(abs_rules_dir) or not discover_semgrep_rule_files(abs_rules_dir):
    return (
        "ERROR",
        (f"No Semgrep *.yaml rule files found in '{abs_rules_dir}'.",),
    )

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
        "--config",
        abs_rules_dir,
        "--",
        empty_target_dir,
    ]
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
        extra_rule_dirs=merged_extra_dirs,
        extra_configs=merged_extra_configs,
        enable_pro=merged_enable_pro,
        home_dir=home_dir,
        jobs=cfg_jobs,
        max_concurrent_runs=cfg_max_conc,
        rule_timeout_seconds=cfg_rule_timeout,
        lock_wait_seconds=cfg_lock_wait,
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
      lang_str = ", ".join(result.languages) if result.languages else "generic/config"
      if result.pro_enabled:
        mode_str = "pro/online"
      elif result.extra_configs:
        mode_str = "online"
      else:
        mode_str = "offline"
      self.stdout.write(
          f"✔ Semgrep automated-scar check PASSED ({mode_str}, languages: {lang_str}).\n"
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
        self.stderr.write(
            f"  {finding.path}:{finding.line}: [{finding.scar_id}] {finding.message}\n"
        )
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

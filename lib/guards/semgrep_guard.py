"""Offline Semgrep automated-scar static check runner (GH-525, SCAR-ARCH-05).

Detects subproject languages, selects matching Makeflow MIT Semgrep rule packs
under ``skills/makeflow/data/rules/<lang>/``, executes ``semgrep`` strictly
offline (``--metrics=off``, ``--disable-version-check``, ``--json``) using a
minimal allowlisted environment, and degrades safely with install instructions
when ``semgrep`` is unavailable.
"""

import argparse
from dataclasses import dataclass
import json
import os
import subprocess
import tempfile
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from lib.base_script import BaseScript, SilentArgumentParser
from lib.config.agent_paths import safe_abspath, safe_getcwd
from lib.config.defaults import PLUGIN_ROOT
from lib.guards.semgrep_rules import (
    DEFAULT_RULES_DIR,
    discover_semgrep_rule_files,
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

DEFAULT_SEMGREP_TIMEOUT_SECONDS = 120.0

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
  """

  status: str
  languages: Tuple[str, ...] = ()
  rule_packs: Tuple[str, ...] = ()
  findings: Tuple[SemgrepFinding, ...] = ()
  errors: Tuple[str, ...] = ()
  semgrep_path: str = ""
  install_instructions: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this scan result to a JSON-ready dictionary.

    Returns:
      Dictionary with status, detected languages, rule packs, findings, errors,
      executable path, and install instructions.
    """
    return {
        "status": self.status,
        "languages": list(self.languages),
        "rule_packs": list(self.rule_packs),
        "findings": [f.to_dict() for f in self.findings],
        "errors": list(self.errors),
        "semgrep_path": self.semgrep_path,
        "install_instructions": self.install_instructions,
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


def select_rule_packs(
    languages: Sequence[str],
    *,
    rules_dir: str = DEFAULT_RULES_DIR,
) -> Tuple[str, ...]:
  """Selects existing local Semgrep rule pack directories for ``languages``.

  Expands superset languages via ``expand_query_languages`` (for example
  ``typescript`` also checks ``javascript`` rules, and ``cpp`` also checks ``c``
  rules).

  Args:
    languages: Detected or requested canonical language names.
    rules_dir: Root directory containing ``<lang>/<SCAR-ID>.yaml`` files.

  Returns:
    Sorted tuple of absolute language pack directory paths containing at least
    one ``*.yaml`` or ``*.yml`` rule file.
  """
  if not languages or not rules_dir or not os.path.isdir(rules_dir):
    return ()
  candidate_langs: Set[str] = set()
  for lang in languages:
    candidate_langs.update(expand_query_languages(lang))

  selected: List[str] = []
  for lang in sorted(candidate_langs):
    pack_dir = os.path.abspath(os.path.join(rules_dir, lang))
    if not os.path.isdir(pack_dir):
      continue
    try:
      has_yaml = any(
          fname.endswith((".yaml", ".yml"))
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
) -> Dict[str, str]:
  """Constructs a minimal allowlisted subprocess environment for offline Semgrep."""
  source = os.environ if env is None else env
  clean: Dict[str, str] = {}
  for key in _ALLOWED_SEMGREP_ENV_KEYS:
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


def run_semgrep_scan(
    targets: Union[str, os.PathLike, Iterable[Union[str, os.PathLike]]],
    *,
    repo_root: Optional[str] = None,
    rules_dir: str = DEFAULT_RULES_DIR,
    languages: Optional[Sequence[str]] = None,
    semgrep_path: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    timeout: float = DEFAULT_SEMGREP_TIMEOUT_SECONDS,
) -> SemgrepRunResult:
  """Executes offline Makeflow Semgrep automated-scar rules against ``targets``.

  Args:
    targets: Single path or iterable of target files or directories to scan.
    repo_root: Repository root directory used for ``.venv/bin`` discovery,
      relative target resolution, and subprocess working directory.
    rules_dir: Root directory containing ``<lang>/<SCAR-ID>.yaml`` packs.
    languages: Optional explicit language filter overriding auto-detection.
    semgrep_path: Optional explicit path to the ``semgrep`` executable.
    env: Optional environment mapping overriding ``os.environ``.
    timeout: Subprocess timeout in seconds (default 120).

  Returns:
    Immutable ``SemgrepRunResult`` capturing scan status, findings, or safe
    missing-tool fallback guidance.
  """
  active_root = os.path.abspath(repo_root) if repo_root else PLUGIN_ROOT
  target_list = normalize_targets(targets)
  if not target_list:
    target_list = [active_root]

  detected_langs = (
      tuple(sorted({str(lang).strip().lower() for lang in languages if str(lang).strip()}))
      if languages is not None
      else detect_repo_languages(target_list, repo_root=active_root)
  )
  packs = select_rule_packs(detected_langs, rules_dir=rules_dir)
  if not packs:
    return SemgrepRunResult(
        status="NO_MATCHING_RULES",
        languages=detected_langs,
        rule_packs=(),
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
    )

  cmd: List[str] = [
      resolved_semgrep,
      "scan",
      "--metrics=off",
      "--disable-version-check",
      "--json",
  ]
  for pack in packs:
    cmd.extend(["--config", pack])
  for ignored in sorted(SKIP_SCAN_DIRS):
    cmd.extend(["--exclude", ignored])
  cmd.append("--")
  cmd.extend(target_list)

  try:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=active_root,
        env=_build_semgrep_env(env),
        timeout=timeout,
        shell=False,
        check=False,
    )
  except (OSError, subprocess.SubprocessError) as exc:
    return SemgrepRunResult(
        status="ERROR",
        languages=detected_langs,
        rule_packs=packs,
        errors=(f"Failed to execute semgrep: {exc}",),
        semgrep_path=resolved_semgrep,
    )

  try:
    findings, engine_errors = _parse_semgrep_json_output(proc.stdout or "")
  except (ValueError, json.JSONDecodeError) as exc:
    err_detail = (proc.stderr or "").strip() or str(exc)
    return SemgrepRunResult(
        status="ERROR",
        languages=detected_langs,
        rule_packs=packs,
        errors=(f"Failed to parse semgrep JSON output: {err_detail}",),
        semgrep_path=resolved_semgrep,
    )

  if findings:
    return SemgrepRunResult(
        status="VIOLATIONS",
        languages=detected_langs,
        rule_packs=packs,
        findings=findings,
        errors=engine_errors,
        semgrep_path=resolved_semgrep,
    )

  if proc.returncode != 0 or engine_errors:
    err_msgs = list(engine_errors)
    if not err_msgs:
      stderr_text = (proc.stderr or "").strip()
      err_msgs.append(
          stderr_text or f"semgrep exited with status {proc.returncode}."
      )
    return SemgrepRunResult(
        status="ERROR",
        languages=detected_langs,
        rule_packs=packs,
        errors=tuple(err_msgs),
        semgrep_path=resolved_semgrep,
    )

  return SemgrepRunResult(
      status="PASSED",
      languages=detected_langs,
      rule_packs=packs,
      semgrep_path=resolved_semgrep,
  )


def validate_rules_with_semgrep(
    rules_dir: str = DEFAULT_RULES_DIR,
    *,
    repo_root: Optional[str] = None,
    semgrep_path: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    timeout: float = DEFAULT_SEMGREP_TIMEOUT_SECONDS,
) -> Tuple[str, Tuple[str, ...]]:
  """Compiles and validates local Semgrep rule packs offline via ``semgrep scan``.

  Avoids ``semgrep --validate`` network fetches to ``semgrep.dev`` by running
  ``semgrep scan --metrics=off --disable-version-check --json --config <rules_dir>``
  against an empty temporary directory so Semgrep compiles every rule YAML and
  AST pattern completely offline.

  Args:
    rules_dir: Root directory containing ``<lang>/<SCAR-ID>.yaml`` files.
    repo_root: Optional repository root directory checked for ``.venv/bin``.
    semgrep_path: Optional explicit path to the ``semgrep`` executable.
    env: Optional environment mapping overriding ``os.environ``.
    timeout: Subprocess timeout in seconds (default 120).

  Returns:
    Tuple ``(status, errors)`` where ``status`` is ``"PASSED"``,
    ``"SKIPPED_MISSING_SEMGREP"``, or ``"ERROR"``.
  """
  active_root = os.path.abspath(repo_root) if repo_root else PLUGIN_ROOT
  abs_rules_dir = os.path.abspath(rules_dir)
  if not os.path.isdir(abs_rules_dir) or not discover_semgrep_rule_files(abs_rules_dir):
    return (
        "ERROR",
        (f"No Semgrep *.yaml rule files found in '{abs_rules_dir}'.",),
    )

  resolved_semgrep = semgrep_path or find_optional_tool(
      "semgrep", repo_root=active_root, env=env
  )
  if not resolved_semgrep:
    return ("SKIPPED_MISSING_SEMGREP", ())

  with tempfile.TemporaryDirectory() as empty_target_dir:
    cmd: List[str] = [
        resolved_semgrep,
        "scan",
        "--metrics=off",
        "--disable-version-check",
        "--json",
        "--config",
        abs_rules_dir,
        "--",
        empty_target_dir,
    ]
    try:
      proc = subprocess.run(
          cmd,
          capture_output=True,
          text=True,
          cwd=active_root,
          env=_build_semgrep_env(env),
          timeout=timeout,
          shell=False,
          check=False,
      )
    except (OSError, subprocess.SubprocessError) as exc:
      return ("ERROR", (f"Failed to execute semgrep rule compilation: {exc}",))

  try:
    _findings, engine_errors = _parse_semgrep_json_output(proc.stdout or "")
  except (ValueError, json.JSONDecodeError) as exc:
    err_detail = (proc.stderr or "").strip() or str(exc)
    return (
        "ERROR",
        (f"Failed to parse semgrep rule compilation JSON output: {err_detail}",),
    )

  if proc.returncode != 0 or engine_errors:
    err_msgs = list(engine_errors)
    if not err_msgs:
      stderr_text = (proc.stderr or "").strip()
      err_msgs.append(
          stderr_text or f"semgrep rule compilation exited with status {proc.returncode}."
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
              scar_id="SCAR-TEST-10",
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
      semgrep_status, semgrep_errors = validate_rules_with_semgrep(
          rules_dir=self.rules_dir,
          repo_root=self.repo_root,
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
          scar_id="SCAR-TEST-10",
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

    result = run_semgrep_scan(
        scan_targets,
        repo_root=self.repo_root,
        rules_dir=self.rules_dir,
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
      lang_str = ", ".join(result.languages)
      self.stdout.write(
          f"✔ Semgrep automated-scar check PASSED (offline, languages: {lang_str}).\n"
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
              scar_id="SCAR-TEST-10",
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
            scar_id="SCAR-TEST-10",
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

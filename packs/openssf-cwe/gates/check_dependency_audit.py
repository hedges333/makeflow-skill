"""Optional OpenSSF / CWE Top 25 dependency vulnerability audit gate.

Runs an allowlisted local dependency audit scanner or validates a repository-
contained SARIF/JSON vulnerability receipt strictly when enabled via
``.workflow/openssf_cwe_gates.json`` or operator-allowlisted
``MAKEFLOW_OPENSSF_*`` environment variables. Returns exit code 0 when disabled.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

CONFIG_REL_PATH = ".workflow/openssf_cwe_gates.json"
DEFAULT_TIMEOUT_SECONDS = 50.0

ALLOWED_DEPENDENCY_SCANNERS: Mapping[str, Tuple[str, ...]] = {
    "pip-audit": ("pip-audit",),
    "npm": ("npm", "audit", "--audit-level=high"),
    "cargo-audit": ("cargo-audit", "audit"),
    "govulncheck": ("govulncheck", "./..."),
    "osv-scanner": ("osv-scanner", "scan", "-r", "."),
    "bundle-audit": ("bundle-audit", "check"),
    "composer": ("composer", "audit"),
    "dotnet": ("dotnet", "list", "package", "--vulnerable", "--format", "json"),
}

_SAFE_SUBPROCESS_ENV_KEYS: Tuple[str, ...] = (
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
    "VIRTUAL_ENV",
    "SYSTEMROOT",
    "COMSPEC",
)

WhichFn = Callable[[str], Optional[str]]
RunnerFn = Callable[[Sequence[str], Path, float], Tuple[int, str, str]]


def _parse_bool_str(raw: Optional[str]) -> Optional[bool]:
  """Parses a boolean environment string into True, False, or None."""
  if raw is None:
    return None
  cleaned = raw.strip().lower()
  if cleaned in ("1", "true", "yes", "on"):
    return True
  if cleaned in ("0", "false", "no", "off"):
    return False
  return None


def _resolve_contained_path(
    repo_root: Path, raw_rel: str, label: str
) -> Tuple[Optional[Path], Optional[str]]:
  """Resolves a relative file path strictly inside ``repo_root``."""
  if (
      not isinstance(raw_rel, str)
      or not raw_rel.strip()
      or "\x00" in raw_rel
      or "\n" in raw_rel
      or "\r" in raw_rel
  ):
    return None, f"{label} path must be a non-empty relative path."
  cleaned = raw_rel.strip().replace("\\", "/")
  if os.path.isabs(cleaned) or cleaned.startswith("/"):
    return None, f"{label} path '{raw_rel}' resolves outside repository root."
  try:
    resolved_root = repo_root.resolve()
    candidate = (resolved_root / cleaned).resolve()
  except (OSError, RuntimeError) as exc:
    return None, f"{label} path '{raw_rel}' failed containment resolution: {exc}"
  if not candidate.is_relative_to(resolved_root):
    return None, f"{label} path '{raw_rel}' resolves outside repository root."
  return candidate, None


def _minimal_env(env: Mapping[str, str]) -> Dict[str, str]:
  """Builds a minimal allowlisted environment map for child scanner execution."""
  return {key: env[key] for key in _SAFE_SUBPROCESS_ENV_KEYS if key in env}


def _default_runner(
    argv: Sequence[str], cwd: Path, timeout: float
) -> Tuple[int, str, str]:
  """Executes an allowlisted dependency scanner binary with ``shell=False``."""
  try:
    proc = subprocess.run(
        list(argv),
        cwd=str(cwd),
        env=_minimal_env(os.environ),
        shell=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""
  except subprocess.TimeoutExpired:
    return 124, "", f"Scanner timed out after {timeout:.0f}s."
  except OSError as exc:
    return 1, "", f"Failed to execute scanner: {exc}"


def _load_dependency_audit_config(
    repo_root: Path, env: Mapping[str, str]
) -> Tuple[Dict[str, Any], List[str]]:
  """Loads optional dependency-audit settings from config JSON and allowlisted env."""
  cfg: Dict[str, Any] = {
      "enabled": False,
      "scanner": "",
      "receiptPath": "",
      "requireScanner": False,
      "failOnHighOrCritical": True,
      "timeoutSeconds": DEFAULT_TIMEOUT_SECONDS,
  }
  errors: List[str] = []

  cfg_file, path_err = _resolve_contained_path(
      repo_root, CONFIG_REL_PATH, "OpenSSF gate config"
  )
  if path_err:
    errors.append(path_err)
  elif cfg_file is not None and cfg_file.is_file():
    try:
      parsed = json.loads(cfg_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
      errors.append(f"Failed to parse '{CONFIG_REL_PATH}': {exc}")
    else:
      if not isinstance(parsed, dict):
        errors.append(f"'{CONFIG_REL_PATH}' must contain a JSON object.")
      else:
        section = parsed.get("dependencyAudit")
        if section is not None:
          if not isinstance(section, dict):
            errors.append(
                f"'{CONFIG_REL_PATH}' field 'dependencyAudit' must be an object."
            )
          else:
            for bool_key in (
                "enabled",
                "requireScanner",
                "failOnHighOrCritical",
            ):
              if bool_key in section:
                if isinstance(section[bool_key], bool):
                  cfg[bool_key] = section[bool_key]
                else:
                  errors.append(
                      f"'{CONFIG_REL_PATH}' field 'dependencyAudit.{bool_key}' must be a boolean."
                  )
            for str_key in ("scanner", "receiptPath"):
              if str_key in section and section[str_key] is not None:
                if isinstance(section[str_key], str):
                  cfg[str_key] = section[str_key].strip()
                else:
                  errors.append(
                      f"'{CONFIG_REL_PATH}' field 'dependencyAudit.{str_key}' must be a string."
                  )

  for env_key, cfg_key in (
      ("MAKEFLOW_OPENSSF_ENABLE_DEPENDENCY_AUDIT", "enabled"),
      ("MAKEFLOW_OPENSSF_REQUIRE_SCANNER", "requireScanner"),
  ):
    raw_env = env.get(env_key)
    if raw_env is None or not str(raw_env).strip():
      continue
    parsed_bool = _parse_bool_str(str(raw_env))
    if parsed_bool is None:
      errors.append(
          f"Environment variable '{env_key}' has invalid boolean value '{str(raw_env).strip()}'."
      )
    else:
      cfg[cfg_key] = parsed_bool

  for env_key, cfg_key in (
      ("MAKEFLOW_OPENSSF_DEPENDENCY_SCANNER", "scanner"),
      ("MAKEFLOW_OPENSSF_DEPENDENCY_RECEIPT", "receiptPath"),
  ):
    raw_val = env.get(env_key)
    if isinstance(raw_val, str) and raw_val.strip():
      cfg[cfg_key] = raw_val.strip()

  return cfg, errors


def _has_active_suppression(result: Mapping[str, Any]) -> bool:
  """Returns True when a SARIF result carries a non-rejected suppression."""
  suppressions = result.get("suppressions")
  if not isinstance(suppressions, list):
    return False
  for entry in suppressions:
    if isinstance(entry, Mapping):
      status = str(entry.get("status") or "").strip().lower()
      if status != "rejected":
        return True
  return False


def _is_blocking_vuln_severity(
    sev: str, *, fail_on_high_or_critical: bool
) -> bool:
  """Returns True when a normalized severity string blocks the dependency audit."""
  upper = sev.strip().upper()
  if fail_on_high_or_critical:
    return upper in ("CRITICAL", "HIGH")
  return upper == "CRITICAL"


def validate_dependency_receipt(
    receipt_file: Path, *, fail_on_high_or_critical: bool = True
) -> List[str]:
  """Validates a SARIF or generic JSON dependency vulnerability receipt.

  Args:
    receipt_file: Contained path to an existing JSON/SARIF receipt file.
    fail_on_high_or_critical: When True, flags unwaived HIGH or CRITICAL items.

  Returns:
    List of violation strings (empty when compliant).
  """
  try:
    doc = json.loads(receipt_file.read_text(encoding="utf-8"))
  except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
    return [
        f"OpenSSF dependency audit (CWE-1104): Invalid JSON receipt '{receipt_file.name}': {exc}"
    ]

  if not isinstance(doc, dict):
    return [
        f"OpenSSF dependency audit (CWE-1104): Receipt '{receipt_file.name}' must be a JSON object."
    ]

  if isinstance(doc.get("runs"), list):
    version = doc.get("version")
    if not isinstance(version, str) or not version.strip():
      return [
          f"OpenSSF dependency audit (CWE-1104): SARIF receipt '{receipt_file.name}' requires non-empty string 'version'."
      ]
    blocking = 0
    for run in doc["runs"]:
      if not isinstance(run, Mapping):
        continue
      results = run.get("results")
      if not isinstance(results, list):
        continue
      for res in results:
        if not isinstance(res, Mapping) or _has_active_suppression(res):
          continue
        props = res.get("properties")
        sev = (
            str(props.get("severity") or "")
            if isinstance(props, Mapping)
            else ""
        )
        level = str(res.get("level") or "").strip().lower()
        if _is_blocking_vuln_severity(
            sev, fail_on_high_or_critical=fail_on_high_or_critical
        ) or level == "error":
          blocking += 1
    if blocking > 0:
      return [
          f"OpenSSF dependency audit (CWE-1104): SARIF receipt '{receipt_file.name}' reported {blocking} unwaived HIGH/CRITICAL finding(s)."
      ]
    return []

  items: Optional[List[Any]] = None
  for list_key in ("vulnerabilities", "results", "matches"):
    if isinstance(doc.get(list_key), list):
      items = doc[list_key]
      break
  if items is None:
    return [
        f"OpenSSF dependency audit (CWE-1104): Receipt '{receipt_file.name}' must be SARIF (version + runs) or JSON with a vulnerabilities, results, or matches list."
    ]

  blocking = 0
  for item in items:
    if not isinstance(item, Mapping) or item.get("waived") is True:
      continue
    sev = str(item.get("severity") or "")
    if not sev and isinstance(item.get("vulnerability"), Mapping):
      sev = str(item["vulnerability"].get("severity") or "")
    if _is_blocking_vuln_severity(
        sev, fail_on_high_or_critical=fail_on_high_or_critical
    ):
      blocking += 1
  if blocking > 0:
    return [
        f"OpenSSF dependency audit (CWE-1104): Receipt '{receipt_file.name}' reported {blocking} unwaived HIGH/CRITICAL vulnerability finding(s)."
    ]
  return []


def evaluate_dependency_audit(
    repo_root: Path,
    *,
    env: Optional[Mapping[str, str]] = None,
    which_fn: Optional[WhichFn] = None,
    runner_fn: Optional[RunnerFn] = None,
) -> Tuple[List[str], List[str]]:
  """Evaluates the optional OpenSSF dependency-audit gate.

  Args:
    repo_root: Target repository root directory.
    env: Optional environment mapping (defaults to ``os.environ``).
    which_fn: Optional executable lookup callable for hermetic tests.
    runner_fn: Optional subprocess execution callable for hermetic tests.

  Returns:
    Tuple of ``(violations, advisories)`` lists.
  """
  eff_env = os.environ if env is None else env
  cfg, errors = _load_dependency_audit_config(repo_root, eff_env)
  if errors:
    return errors, []
  if not cfg["enabled"]:
    return [], []

  violations: List[str] = []
  advisories: List[str] = []

  receipt_rel = cfg["receiptPath"]
  scanner_name = cfg["scanner"]
  if not receipt_rel and not scanner_name:
    return [
        "OpenSSF dependency audit (CWE-1104): Gate is enabled but requires at least one configured 'scanner' or 'receiptPath'."
    ], []
  if receipt_rel:
    receipt_file, path_err = _resolve_contained_path(
        repo_root, receipt_rel, "dependency audit receipt"
    )
    if path_err:
      violations.append(f"OpenSSF dependency audit (CWE-1104): {path_err}")
    elif receipt_file is None or not receipt_file.is_file():
      violations.append(
          f"OpenSSF dependency audit (CWE-1104): Missing dependency audit receipt '{receipt_rel}'."
      )
    else:
      violations.extend(
          validate_dependency_receipt(
              receipt_file,
              fail_on_high_or_critical=bool(cfg["failOnHighOrCritical"]),
          )
      )

  if scanner_name:
    if scanner_name not in ALLOWED_DEPENDENCY_SCANNERS:
      allowed = ", ".join(sorted(ALLOWED_DEPENDENCY_SCANNERS))
      violations.append(
          f"OpenSSF dependency audit (CWE-1104): Scanner '{scanner_name}' is not allowlisted. Choose one of: {allowed}."
      )
    else:
      argv = ALLOWED_DEPENDENCY_SCANNERS[scanner_name]
      lookup = shutil.which if which_fn is None else which_fn
      if not lookup(argv[0]):
        msg = (
            f"OpenSSF dependency audit (CWE-1104): Configured scanner '{argv[0]}' "
            "is not installed in PATH."
        )
        if cfg["requireScanner"]:
          violations.append(msg)
        else:
          advisories.append(msg)
      else:
        execute = _default_runner if runner_fn is None else runner_fn
        rc, stdout_text, stderr_text = execute(
            argv, repo_root.resolve(), float(cfg["timeoutSeconds"])
        )
        if rc != 0:
          tail = (stderr_text or stdout_text).strip()[-240:]
          detail = f": {tail}" if tail else ""
          violations.append(
              f"OpenSSF dependency audit (CWE-1104): Scanner '{scanner_name}' failed with exit code {rc}{detail}"
          )
        elif scanner_name == "dotnet":
          violations.extend(
              _evaluate_dotnet_json_output(
                  stdout_text,
                  fail_on_high_or_critical=bool(cfg["failOnHighOrCritical"]),
              )
          )

  return violations, advisories


def _evaluate_dotnet_json_output(
    stdout_text: str, *, fail_on_high_or_critical: bool = True
) -> List[str]:
  """Parses ``dotnet list package --vulnerable --format json`` stdout and fails closed on findings."""
  try:
    doc = json.loads(stdout_text)
  except json.JSONDecodeError as exc:
    return [
        f"OpenSSF dependency audit (CWE-1104): Failed to parse dotnet JSON output: {exc}"
    ]
  if not isinstance(doc, Mapping) or not isinstance(doc.get("projects"), list):
    return [
        "OpenSSF dependency audit (CWE-1104): Unexpected dotnet JSON output format (missing 'projects' list)."
    ]
  vulnerable_pkgs = 0
  for project in doc["projects"]:
    if not isinstance(project, Mapping):
      continue
    frameworks = project.get("frameworks")
    if not isinstance(frameworks, list):
      continue
    for fw in frameworks:
      if not isinstance(fw, Mapping):
        continue
      for pkg_key in ("topLevelPackages", "transitivePackages"):
        pkgs = fw.get(pkg_key)
        if not isinstance(pkgs, list):
          continue
        for pkg in pkgs:
          if not isinstance(pkg, Mapping):
            continue
          vulns = pkg.get("vulnerabilities")
          if not isinstance(vulns, list):
            continue
          has_blocking = False
          for vuln in vulns:
            if not isinstance(vuln, Mapping):
              continue
            sev = str(vuln.get("severity") or "")
            if not sev or _is_blocking_vuln_severity(
                sev, fail_on_high_or_critical=fail_on_high_or_critical
            ):
              has_blocking = True
              break
          if has_blocking:
            vulnerable_pkgs += 1
  if vulnerable_pkgs > 0:
    return [
        f"OpenSSF dependency audit (CWE-1104): dotnet reported {vulnerable_pkgs} vulnerable package(s)."
    ]
  return []


def main(argv: Optional[Sequence[str]] = None) -> int:
  """Entrypoint for the ``openssf-cwe-dependency-audit`` Makeflow pack gate.

  Args:
    argv: Unused CLI argument sequence (reserved for test compatibility).

  Returns:
    ``0`` when disabled or compliant, ``1`` when enabled audit checks fail.
  """
  _ = argv
  repo_root = Path(os.environ.get("MAKEFLOW_REPO_ROOT") or os.getcwd()).resolve()
  violations, advisories = evaluate_dependency_audit(repo_root)
  for note in advisories:
    sys.stderr.write(f"GATE ADVISORY: {note}\n")
  if violations:
    for item in violations:
      sys.stderr.write(f"GATE VIOLATION: {item}\n")
    return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())

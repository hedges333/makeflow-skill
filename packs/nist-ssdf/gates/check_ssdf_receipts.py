"""Optional NIST SSDF (SP 800-218) SBOM and vulnerability-scan receipt gate.

Validates CycloneDX/SPDX SBOM artifacts (NIST SSDF PS.3) and SARIF or JSON
vulnerability-scan receipts (NIST SSDF PW.8, RV.1) strictly when enabled via
``.workflow/ssdf_gates.json`` or operator-allowlisted ``MAKEFLOW_SSDF_*``
environment variables. Returns exit code 0 when disabled.
"""

import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

CONFIG_REL_PATH = ".workflow/ssdf_gates.json"

DEFAULT_SBOM_CANDIDATES: Tuple[str, ...] = (
    "sbom.cdx.json",
    "sbom.spdx.json",
    "sbom.json",
    ".workflow/state/sbom.cdx.json",
    ".workflow/state/sbom.spdx.json",
)

DEFAULT_VULN_SCAN_CANDIDATES: Tuple[str, ...] = (
    "vuln-scan.sarif.json",
    "vuln-scan.json",
    ".workflow/state/vuln_scan_receipt.json",
)


def _parse_bool_str(raw: Optional[str]) -> Optional[bool]:
  """Parses an optional boolean environment string into True, False, or None."""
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
  """Resolves a relative artifact path strictly within resolved ``repo_root``."""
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


def _load_receipt_config(
    repo_root: Path, env: Mapping[str, str]
) -> Tuple[Dict[str, Any], List[str]]:
  """Loads optional receipt gate settings from ``.workflow/ssdf_gates.json`` and env."""
  cfg: Dict[str, Any] = {
      "requireSbom": False,
      "sbomPath": "",
      "requireVulnScan": False,
      "vulnScanPath": "",
      "failOnCritical": True,
  }
  errors: List[str] = []

  cfg_file, path_err = _resolve_contained_path(
      repo_root, CONFIG_REL_PATH, "SSDF gate config"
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
        for bool_key in ("requireSbom", "requireVulnScan", "failOnCritical"):
          if bool_key in parsed:
            if isinstance(parsed[bool_key], bool):
              cfg[bool_key] = parsed[bool_key]
            else:
              errors.append(
                  f"'{CONFIG_REL_PATH}' field '{bool_key}' must be a boolean."
              )
        for str_key in ("sbomPath", "vulnScanPath"):
          if str_key in parsed and parsed[str_key] is not None:
            if isinstance(parsed[str_key], str):
              cfg[str_key] = parsed[str_key].strip()
            else:
              errors.append(
                  f"'{CONFIG_REL_PATH}' field '{str_key}' must be a string."
              )

  for env_key, cfg_key in (
      ("MAKEFLOW_SSDF_REQUIRE_SBOM", "requireSbom"),
      ("MAKEFLOW_SSDF_REQUIRE_VULN_SCAN", "requireVulnScan"),
      ("MAKEFLOW_SSDF_FAIL_ON_CRITICAL", "failOnCritical"),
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
      ("MAKEFLOW_SSDF_SBOM_PATH", "sbomPath"),
      ("MAKEFLOW_SSDF_VULN_SCAN_PATH", "vulnScanPath"),
  ):
    raw_val = env.get(env_key)
    if isinstance(raw_val, str) and raw_val.strip():
      cfg[cfg_key] = raw_val.strip()

  return cfg, errors


def _locate_artifact(
    repo_root: Path,
    configured_path: str,
    default_candidates: Tuple[str, ...],
    label: str,
) -> Tuple[Optional[Path], Optional[str]]:
  """Resolves an explicit or auto-discovered artifact file strictly within ``repo_root``."""
  if configured_path:
    resolved, err = _resolve_contained_path(repo_root, configured_path, label)
    if err:
      return None, err
    if resolved is None or not resolved.is_file():
      return None, f"Missing required {label} file '{configured_path}'."
    return resolved, None

  for rel in default_candidates:
    resolved, err = _resolve_contained_path(repo_root, rel, label)
    if err is None and resolved is not None and resolved.is_file():
      return resolved, None
  return None, f"Missing required {label} artifact (expected e.g. {default_candidates[0]})."


def validate_sbom_file(sbom_file: Path) -> List[str]:
  """Validates a CycloneDX or SPDX JSON SBOM file (NIST SSDF PS.3).

  Args:
    sbom_file: Path to an existing JSON SBOM artifact.

  Returns:
    List of violation strings (empty when valid).
  """
  try:
    doc = json.loads(sbom_file.read_text(encoding="utf-8"))
  except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
    return [f"NIST SSDF PS.3: Invalid SBOM JSON in '{sbom_file.name}': {exc}"]

  if not isinstance(doc, dict):
    return [f"NIST SSDF PS.3: SBOM '{sbom_file.name}' must be a JSON object."]

  is_cyclonedx = (
      doc.get("bomFormat") == "CycloneDX"
      and isinstance(doc.get("specVersion"), str)
      and bool(doc["specVersion"].strip())
  )
  spdx_ver = doc.get("spdxVersion")
  is_spdx = (
      isinstance(spdx_ver, str)
      and spdx_ver.strip().startswith("SPDX-")
      and (
          (isinstance(doc.get("SPDXID"), str) and bool(doc["SPDXID"].strip()))
          or (isinstance(doc.get("name"), str) and bool(doc["name"].strip()))
      )
  )
  if not (is_cyclonedx or is_spdx):
    return [
        f"NIST SSDF PS.3: SBOM '{sbom_file.name}' must declare valid CycloneDX (bomFormat + specVersion) or SPDX (spdxVersion + SPDXID/name) fields."
    ]
  return []


def _has_active_sarif_suppression(result: Mapping[str, Any]) -> bool:
  """Returns True when a SARIF result has at least one non-rejected suppression entry."""
  suppressions = result.get("suppressions")
  if not isinstance(suppressions, list):
    return False
  for entry in suppressions:
    if not isinstance(entry, Mapping):
      continue
    status = str(entry.get("status") or "").strip().lower()
    if status != "rejected":
      return True
  return False


def _is_critical_sarif_result(result: Mapping[str, Any]) -> bool:
  """Returns True when a SARIF result represents an unwaived critical finding."""
  if _has_active_sarif_suppression(result):
    return False
  props = result.get("properties")
  if isinstance(props, Mapping):
    sev = str(props.get("severity") or "").strip().upper()
    if sev == "CRITICAL":
      return True
    raw_score = props.get("security-severity")
    if raw_score is not None:
      try:
        if float(raw_score) >= 9.0:
          return True
      except (TypeError, ValueError):
        pass
  return str(result.get("level") or "").strip().lower() == "error"


def _is_critical_generic_vuln(entry: Mapping[str, Any]) -> bool:
  """Returns True when a generic vulnerability record is an unwaived CRITICAL finding."""
  if entry.get("waived") is True:
    return False
  sev = str(entry.get("severity") or "").strip().upper()
  if not sev and isinstance(entry.get("vulnerability"), Mapping):
    sev = str(entry["vulnerability"].get("severity") or "").strip().upper()
  return sev == "CRITICAL"


def validate_vuln_scan_file(
    vuln_file: Path, *, fail_on_critical: bool = True
) -> List[str]:
  """Validates a SARIF or scanner JSON vulnerability-scan receipt (NIST SSDF PW.8, RV.1).

  Args:
    vuln_file: Path to an existing JSON vulnerability-scan receipt.
    fail_on_critical: When True, rejects unwaived CRITICAL or SARIF error findings.

  Returns:
    List of violation strings (empty when valid).
  """
  try:
    doc = json.loads(vuln_file.read_text(encoding="utf-8"))
  except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
    return [
        f"NIST SSDF PW.8/RV.1: Invalid vulnerability scan JSON in '{vuln_file.name}': {exc}"
    ]

  if not isinstance(doc, dict):
    return [
        f"NIST SSDF PW.8/RV.1: Vulnerability scan receipt '{vuln_file.name}' must be a JSON object."
    ]

  # SARIF format
  if isinstance(doc.get("runs"), list):
    raw_version = doc.get("version")
    if not isinstance(raw_version, str) or not raw_version.strip():
      return [
          f"NIST SSDF PW.8/RV.1: SARIF receipt '{vuln_file.name}' requires a non-empty string 'version'."
      ]
    if not fail_on_critical:
      return []
    critical_count = 0
    for run in doc["runs"]:
      if not isinstance(run, Mapping):
        continue
      results = run.get("results")
      if not isinstance(results, list):
        continue
      for res in results:
        if isinstance(res, Mapping) and _is_critical_sarif_result(res):
          critical_count += 1
    if critical_count > 0:
      return [
          f"NIST SSDF PW.8/RV.1: Vulnerability scan '{vuln_file.name}' reported {critical_count} unwaived CRITICAL/error finding(s)."
      ]
    return []

  # Generic JSON scanner receipt format
  items: Optional[List[Any]] = None
  for list_key in ("vulnerabilities", "matches", "results"):
    if isinstance(doc.get(list_key), list):
      items = doc[list_key]
      break
  if items is None:
    return [
        f"NIST SSDF PW.8/RV.1: Vulnerability scan receipt '{vuln_file.name}' must be SARIF (version + runs) or JSON containing a vulnerabilities, matches, or results list."
    ]

  if fail_on_critical:
    critical_count = sum(
        1
        for item in items
        if isinstance(item, Mapping) and _is_critical_generic_vuln(item)
    )
    if critical_count > 0:
      return [
          f"NIST SSDF PW.8/RV.1: Vulnerability scan '{vuln_file.name}' reported {critical_count} unwaived CRITICAL vulnerability finding(s)."
      ]
  return []


def evaluate_ssdf_receipts(
    repo_root: Path, env: Optional[Mapping[str, str]] = None
) -> List[str]:
  """Evaluates optional SBOM and vulnerability-scan receipt hooks when enabled.

  Args:
    repo_root: Repository root directory.
    env: Optional environment mapping (defaults to ``os.environ``).

  Returns:
    List of violation strings (empty when disabled or compliant).
  """
  eff_env = os.environ if env is None else env
  cfg, errors = _load_receipt_config(repo_root, eff_env)
  if errors:
    return errors

  violations: List[str] = []
  if cfg["requireSbom"]:
    sbom_file, sbom_err = _locate_artifact(
        repo_root, cfg["sbomPath"], DEFAULT_SBOM_CANDIDATES, "SBOM"
    )
    if sbom_err:
      violations.append(f"NIST SSDF PS.3: {sbom_err}")
    elif sbom_file is not None:
      violations.extend(validate_sbom_file(sbom_file))

  if cfg["requireVulnScan"]:
    vuln_file, vuln_err = _locate_artifact(
        repo_root,
        cfg["vulnScanPath"],
        DEFAULT_VULN_SCAN_CANDIDATES,
        "vulnerability scan receipt",
    )
    if vuln_err:
      violations.append(f"NIST SSDF PW.8/RV.1: {vuln_err}")
    elif vuln_file is not None:
      violations.extend(
          validate_vuln_scan_file(
              vuln_file, fail_on_critical=bool(cfg["failOnCritical"])
          )
      )

  return violations


def main(argv: Optional[Sequence[str]] = None) -> int:
  """Entrypoint for the ``ssdf-sbom-and-vuln-receipt`` Makeflow pack gate.

  Args:
    argv: Unused CLI argument sequence (reserved for test compatibility).

  Returns:
    ``0`` when disabled or compliant, ``1`` when enabled receipts fail validation.
  """
  _ = argv
  repo_root = Path(os.environ.get("MAKEFLOW_REPO_ROOT") or os.getcwd()).resolve()
  violations = evaluate_ssdf_receipts(repo_root)
  if violations:
    for item in violations:
      sys.stderr.write(f"GATE VIOLATION: {item}\n")
    return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())

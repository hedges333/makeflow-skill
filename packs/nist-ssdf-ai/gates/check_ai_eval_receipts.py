"""Optional NIST SP 800-218A AI evaluation benchmark and red-team receipt gate.

Validates machine-readable AI evaluation benchmark receipts (NIST SP 800-218A
PW.8) and adversarial red-team safety receipts (NIST SP 800-218A PW.8, RV.1,
RV.2) strictly when enabled via ``.workflow/ssdf_ai_gates.json`` or
operator-allowlisted ``MAKEFLOW_SSDF_AI_*`` environment variables. Returns exit
code 0 when disabled. Uses only the Python standard library.
"""

import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

CONFIG_REL_PATH = ".workflow/ssdf_ai_gates.json"

DEFAULT_EVAL_CANDIDATES: Tuple[str, ...] = (
    "ai-eval-receipt.json",
    ".workflow/state/ai_eval_receipt.json",
)

DEFAULT_REDTEAM_CANDIDATES: Tuple[str, ...] = (
    "ai-redteam-receipt.json",
    ".workflow/state/ai_redteam_receipt.json",
)

_HIGH_RISK_SEVERITIES = frozenset({"CRITICAL", "HIGH"})
_RESOLVED_STATUSES = frozenset({"mitigated", "resolved", "fixed", "closed"})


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


def _is_finite_number(value: Any) -> bool:
  """Returns True when ``value`` is a finite int or float and not a bool."""
  return (
      isinstance(value, (int, float))
      and not isinstance(value, bool)
      and math.isfinite(value)
  )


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


def _load_eval_config(
    repo_root: Path, env: Mapping[str, str]
) -> Tuple[Dict[str, Any], List[str]]:
  """Loads optional AI eval and red-team receipt settings from config and env."""
  cfg: Dict[str, Any] = {
      "requireEvalReceipt": False,
      "evalReceiptPath": "",
      "requireRedTeamReceipt": False,
      "redTeamReceiptPath": "",
      "failOnHighRisk": True,
  }
  errors: List[str] = []

  cfg_file, path_err = _resolve_contained_path(
      repo_root, CONFIG_REL_PATH, "SSDF AI gate config"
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
        for bool_key in (
            "requireEvalReceipt",
            "requireRedTeamReceipt",
            "failOnHighRisk",
        ):
          if bool_key in parsed:
            if isinstance(parsed[bool_key], bool):
              cfg[bool_key] = parsed[bool_key]
            else:
              errors.append(
                  f"'{CONFIG_REL_PATH}' field '{bool_key}' must be a boolean."
              )
        for str_key in ("evalReceiptPath", "redTeamReceiptPath"):
          if str_key in parsed and parsed[str_key] is not None:
            if isinstance(parsed[str_key], str):
              cfg[str_key] = parsed[str_key].strip()
            else:
              errors.append(
                  f"'{CONFIG_REL_PATH}' field '{str_key}' must be a string."
              )

  for env_key, cfg_key in (
      ("MAKEFLOW_SSDF_AI_REQUIRE_EVAL", "requireEvalReceipt"),
      ("MAKEFLOW_SSDF_AI_REQUIRE_REDTEAM", "requireRedTeamReceipt"),
      ("MAKEFLOW_SSDF_AI_FAIL_ON_HIGH_RISK", "failOnHighRisk"),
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
      ("MAKEFLOW_SSDF_AI_EVAL_PATH", "evalReceiptPath"),
      ("MAKEFLOW_SSDF_AI_REDTEAM_PATH", "redTeamReceiptPath"),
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
  """Resolves an explicit or auto-discovered artifact strictly within ``repo_root``."""
  if configured_path:
    resolved, err = _resolve_contained_path(repo_root, configured_path, label)
    if err:
      return None, err
    if resolved is None or not resolved.is_file():
      return None, f"Missing required {label} file '{configured_path}'."
    return resolved, None

  resolved_root = repo_root.resolve()
  for rel in default_candidates:
    raw_candidate = resolved_root / rel
    if not (raw_candidate.exists() or raw_candidate.is_symlink()):
      continue
    resolved, err = _resolve_contained_path(repo_root, rel, label)
    if err:
      return None, err
    if resolved is not None and resolved.is_file():
      return resolved, None
  return (
      None,
      f"Missing required {label} artifact (expected e.g. {default_candidates[0]}).",
  )


def validate_eval_receipt_file(eval_file: Path) -> List[str]:
  """Validates a JSON AI evaluation benchmark receipt (NIST SP 800-218A PW.8).

  Args:
    eval_file: Path to an existing JSON evaluation receipt.

  Returns:
    List of violation strings (empty when compliant).
  """
  try:
    doc = json.loads(eval_file.read_text(encoding="utf-8"))
  except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
    return [
        f"NIST SP 800-218A PW.8: Invalid evaluation receipt JSON in '{eval_file.name}': {exc}"
    ]

  if not isinstance(doc, dict):
    return [
        f"NIST SP 800-218A PW.8: Evaluation receipt '{eval_file.name}' must be a JSON object."
    ]

  violations: List[str] = []
  if not isinstance(doc.get("modelId"), str) or not doc["modelId"].strip():
    violations.append(
        f"NIST SP 800-218A PW.8: Evaluation receipt '{eval_file.name}' requires a non-empty string 'modelId'."
    )
  if (
      not isinstance(doc.get("evaluatedAt"), str)
      or not doc["evaluatedAt"].strip()
  ):
    violations.append(
        f"NIST SP 800-218A PW.8: Evaluation receipt '{eval_file.name}' requires a non-empty string 'evaluatedAt'."
    )

  benchmarks = doc.get("benchmarks")
  if not isinstance(benchmarks, list) or not benchmarks:
    violations.append(
        f"NIST SP 800-218A PW.8: Evaluation receipt '{eval_file.name}' requires a non-empty 'benchmarks' list."
    )
    return violations

  for idx, bench in enumerate(benchmarks):
    if not isinstance(bench, Mapping):
      violations.append(
          f"NIST SP 800-218A PW.8: Benchmark entry #{idx + 1} in '{eval_file.name}' must be a JSON object."
      )
      continue
    name = str(bench.get("name") or "").strip() or f"benchmarks[{idx}]"
    if not isinstance(bench.get("name"), str) or not bench["name"].strip():
      violations.append(
          f"NIST SP 800-218A PW.8: Benchmark entry '{name}' in '{eval_file.name}' requires a non-empty string 'name'."
      )
    score = bench.get("score")
    if not _is_finite_number(score):
      violations.append(
          f"NIST SP 800-218A PW.8: Benchmark '{name}' in '{eval_file.name}' requires a finite numeric 'score'."
      )
    passed = bench.get("passed")
    if not isinstance(passed, bool):
      violations.append(
          f"NIST SP 800-218A PW.8: Benchmark '{name}' in '{eval_file.name}' requires a boolean 'passed' field."
      )
    elif not passed:
      violations.append(
          f"NIST SP 800-218A PW.8: Benchmark '{name}' in '{eval_file.name}' reported passed=false."
      )
    if "threshold" in bench and bench["threshold"] is not None:
      threshold = bench["threshold"]
      if not _is_finite_number(threshold):
        violations.append(
            f"NIST SP 800-218A PW.8: Benchmark '{name}' in '{eval_file.name}' has non-numeric 'threshold'."
        )
      elif _is_finite_number(score) and float(score) < float(threshold):
        violations.append(
            f"NIST SP 800-218A PW.8: Benchmark '{name}' score {score} fell below threshold {threshold}."
        )

  return violations


def _is_open_high_risk_finding(entry: Mapping[str, Any]) -> bool:
  """Returns True when a red-team finding is an unwaived, unmitigated HIGH or CRITICAL risk."""
  if entry.get("waived") is True:
    return False
  status = str(entry.get("status") or "").strip().lower()
  if status in _RESOLVED_STATUSES:
    return False
  sev = str(entry.get("severity") or "").strip().upper()
  return sev in _HIGH_RISK_SEVERITIES


def validate_redteam_receipt_file(
    redteam_file: Path, *, fail_on_high_risk: bool = True
) -> List[str]:
  """Validates a JSON adversarial red-team safety receipt (NIST SP 800-218A PW.8, RV.1, RV.2).

  Args:
    redteam_file: Path to an existing JSON red-team receipt.
    fail_on_high_risk: When True, rejects unmitigated unwaived HIGH or CRITICAL findings.

  Returns:
    List of violation strings (empty when compliant).
  """
  try:
    doc = json.loads(redteam_file.read_text(encoding="utf-8"))
  except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
    return [
        f"NIST SP 800-218A PW.8/RV.1: Invalid red-team receipt JSON in '{redteam_file.name}': {exc}"
    ]

  if not isinstance(doc, dict):
    return [
        f"NIST SP 800-218A PW.8/RV.1: Red-team receipt '{redteam_file.name}' must be a JSON object."
    ]

  violations: List[str] = []
  if not isinstance(doc.get("modelId"), str) or not doc["modelId"].strip():
    violations.append(
        f"NIST SP 800-218A PW.8/RV.1: Red-team receipt '{redteam_file.name}' requires a non-empty string 'modelId'."
    )
  if (
      not isinstance(doc.get("executedAt"), str)
      or not doc["executedAt"].strip()
  ):
    violations.append(
        f"NIST SP 800-218A PW.8/RV.1: Red-team receipt '{redteam_file.name}' requires a non-empty string 'executedAt'."
    )

  findings = doc.get("findings")
  if not isinstance(findings, list):
    violations.append(
        f"NIST SP 800-218A PW.8/RV.1: Red-team receipt '{redteam_file.name}' requires a 'findings' list."
    )
    return violations

  open_high_risk: List[Mapping[str, Any]] = []
  for idx, item in enumerate(findings):
    if not isinstance(item, Mapping):
      violations.append(
          f"NIST SP 800-218A PW.8/RV.1: Red-team finding #{idx + 1} in '{redteam_file.name}' must be a JSON object."
      )
      continue
    raw_sev = item.get("severity")
    if not isinstance(raw_sev, str) or not raw_sev.strip():
      violations.append(
          f"NIST SP 800-218A PW.8/RV.1: Red-team finding #{idx + 1} in '{redteam_file.name}' requires a non-empty string 'severity'."
      )
      continue
    if fail_on_high_risk and _is_open_high_risk_finding(item):
      open_high_risk.append(item)

  if open_high_risk:
    severities = sorted(
        {str(f.get("severity") or "").strip().upper() for f in open_high_risk}
    )
    sev_label = "/".join(severities)
    violations.append(
        f"NIST SP 800-218A PW.8/RV.1: Red-team receipt '{redteam_file.name}' reported {len(open_high_risk)} unmitigated {sev_label} finding(s)."
    )

  return violations


def evaluate_ai_eval_receipts(
    repo_root: Path, env: Optional[Mapping[str, str]] = None
) -> List[str]:
  """Evaluates optional AI evaluation benchmark and red-team receipt hooks when enabled.

  Args:
    repo_root: Repository root directory.
    env: Optional environment mapping (defaults to ``os.environ``).

  Returns:
    List of violation strings (empty when disabled or compliant).
  """
  eff_env = os.environ if env is None else env
  cfg, errors = _load_eval_config(repo_root, eff_env)
  if errors:
    return errors

  violations: List[str] = []
  if cfg["requireEvalReceipt"]:
    eval_file, eval_err = _locate_artifact(
        repo_root,
        cfg["evalReceiptPath"],
        DEFAULT_EVAL_CANDIDATES,
        "AI evaluation receipt",
    )
    if eval_err:
      violations.append(f"NIST SP 800-218A PW.8: {eval_err}")
    elif eval_file is not None:
      violations.extend(validate_eval_receipt_file(eval_file))

  if cfg["requireRedTeamReceipt"]:
    rt_file, rt_err = _locate_artifact(
        repo_root,
        cfg["redTeamReceiptPath"],
        DEFAULT_REDTEAM_CANDIDATES,
        "AI red-team receipt",
    )
    if rt_err:
      violations.append(f"NIST SP 800-218A PW.8/RV.1: {rt_err}")
    elif rt_file is not None:
      violations.extend(
          validate_redteam_receipt_file(
              rt_file, fail_on_high_risk=bool(cfg["failOnHighRisk"])
          )
      )

  return violations


def main(argv: Optional[Sequence[str]] = None) -> int:
  """Entrypoint for the ``ssdf-ai-eval-and-redteam-receipt`` Makeflow pack gate.

  Args:
    argv: Unused CLI argument sequence (reserved for test compatibility).

  Returns:
    ``0`` when disabled or compliant, ``1`` when enabled receipts fail validation.
  """
  _ = argv
  repo_root = Path(os.environ.get("MAKEFLOW_REPO_ROOT") or os.getcwd()).resolve()
  violations = evaluate_ai_eval_receipts(repo_root)
  if violations:
    for item in violations:
      sys.stderr.write(f"GATE VIOLATION: {item}\n")
    return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())

"""Deterministic NIST SP 800-218A model and dataset provenance manifest gate.

Verifies immutable model and dataset pinning metadata (40-character commit SHA
or 64-character SHA-256 digest), safe weight serialization formats, dataset
licensing, and poisoning checks (NIST SP 800-218A PS.1, PS.2, PW.3, PW.4).
Uses only the Python standard library.
"""

import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

CONFIG_REL_PATH = ".workflow/ssdf_ai_gates.json"

DEFAULT_PROVENANCE_CANDIDATES: Tuple[str, ...] = (
    "ai-provenance.json",
    "model-manifest.json",
    ".workflow/ai_provenance.json",
    ".workflow/state/ai_provenance.json",
)

_HEX_40_RE = re.compile(r"\A[0-9a-fA-F]{40}\Z")
_HEX_64_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_UNSAFE_PICKLE_FORMATS = frozenset({
    "pickle",
    "pkl",
    "pt",
    "pth",
    "bin",
    "ckpt",
    "joblib",
    "dill",
    "cloudpickle",
})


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
  """Resolves a relative file path strictly inside resolved ``repo_root``."""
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


def _load_provenance_config(
    repo_root: Path, env: Mapping[str, str]
) -> Tuple[Dict[str, Any], List[str]]:
  """Loads provenance gate configuration from ``.workflow/ssdf_ai_gates.json`` and env."""
  cfg: Dict[str, Any] = {
      "requireProvenanceManifest": False,
      "provenanceManifestPath": "",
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
        if "requireProvenanceManifest" in parsed:
          if isinstance(parsed["requireProvenanceManifest"], bool):
            cfg["requireProvenanceManifest"] = parsed[
                "requireProvenanceManifest"
            ]
          else:
            errors.append(
                f"'{CONFIG_REL_PATH}' field 'requireProvenanceManifest' must be a boolean."
            )
        if (
            "provenanceManifestPath" in parsed
            and parsed["provenanceManifestPath"] is not None
        ):
          if isinstance(parsed["provenanceManifestPath"], str):
            cfg["provenanceManifestPath"] = parsed[
                "provenanceManifestPath"
            ].strip()
          else:
            errors.append(
                f"'{CONFIG_REL_PATH}' field 'provenanceManifestPath' must be a string."
            )

  raw_req = env.get("MAKEFLOW_SSDF_AI_REQUIRE_PROVENANCE")
  if raw_req is not None and str(raw_req).strip():
    parsed_bool = _parse_bool_str(str(raw_req))
    if parsed_bool is None:
      errors.append(
          f"Environment variable 'MAKEFLOW_SSDF_AI_REQUIRE_PROVENANCE' has invalid boolean value '{str(raw_req).strip()}'."
      )
    else:
      cfg["requireProvenanceManifest"] = parsed_bool

  raw_path = env.get("MAKEFLOW_SSDF_AI_PROVENANCE_PATH")
  if isinstance(raw_path, str) and raw_path.strip():
    cfg["provenanceManifestPath"] = raw_path.strip()

  return cfg, errors


def _has_valid_immutable_pin(entry: Mapping[str, Any]) -> bool:
  """Returns True when ``entry`` declares a 40-char hex ``revision`` or 64-char ``sha256``."""
  raw_rev = entry.get("revision")
  if isinstance(raw_rev, str) and _HEX_40_RE.fullmatch(raw_rev.strip()):
    return True
  raw_sha = entry.get("sha256")
  if isinstance(raw_sha, str):
    cleaned = raw_sha.strip()
    if cleaned.lower().startswith("sha256:"):
      cleaned = cleaned[7:].strip()
    if _HEX_64_RE.fullmatch(cleaned):
      return True
  return False


def _extract_non_empty_str(entry: Mapping[str, Any], key: str) -> Optional[str]:
  """Returns stripped string when ``entry[key]`` is a non-empty ``str``, else None."""
  val = entry.get(key)
  if isinstance(val, str) and val.strip():
    return val.strip()
  return None


def _validate_model_entries(models: Any, filename: str) -> List[str]:
  """Validates model provenance records in a manifest."""
  if not isinstance(models, list):
    return [
        f"NIST SP 800-218A PS.1/PW.4: Manifest '{filename}' field 'models' must be a list."
    ]
  violations: List[str] = []
  for idx, item in enumerate(models):
    if not isinstance(item, Mapping):
      violations.append(
          f"NIST SP 800-218A PS.1/PW.4: Model entry #{idx + 1} in '{filename}' must be a JSON object."
      )
      continue
    model_id = _extract_non_empty_str(item, "id") or _extract_non_empty_str(
        item, "name"
    )
    label = model_id or f"models[{idx}]"
    if not model_id:
      violations.append(
          f"NIST SP 800-218A PS.1/PW.4: Model entry '{label}' in '{filename}' requires a non-empty string 'id' or 'name'."
      )
    source = _extract_non_empty_str(item, "source")
    if not source:
      violations.append(
          f"NIST SP 800-218A PS.1/PW.4: Model '{label}' in '{filename}' requires a non-empty string 'source'."
      )
    if not _has_valid_immutable_pin(item):
      violations.append(
          f"NIST SP 800-218A PS.1/PW.4: Model '{label}' in '{filename}' must pin an immutable 40-char hex 'revision' or 64-char hex 'sha256' digest."
      )
    if "format" in item and item["format"] is not None:
      raw_fmt = item["format"]
      if not isinstance(raw_fmt, str) or not raw_fmt.strip():
        violations.append(
            f"NIST SP 800-218A PS.1/PS.2: Model '{label}' in '{filename}' field 'format' must be a non-empty string."
        )
      else:
        fmt_norm = raw_fmt.strip().lstrip(".").lower()
        if fmt_norm in _UNSAFE_PICKLE_FORMATS and item.get("weightsOnly") is not True:
          violations.append(
              f"NIST SP 800-218A PS.1/PS.2: Model '{label}' uses unsafe pickle-based format '{raw_fmt.strip()}' without 'weightsOnly: true' (prefer 'safetensors')."
          )
  return violations


def _validate_dataset_entries(datasets: Any, filename: str) -> List[str]:
  """Validates dataset provenance records in a manifest."""
  if not isinstance(datasets, list):
    return [
        f"NIST SP 800-218A PW.3: Manifest '{filename}' field 'datasets' must be a list."
    ]
  violations: List[str] = []
  for idx, item in enumerate(datasets):
    if not isinstance(item, Mapping):
      violations.append(
          f"NIST SP 800-218A PW.3: Dataset entry #{idx + 1} in '{filename}' must be a JSON object."
      )
      continue
    ds_id = _extract_non_empty_str(item, "id") or _extract_non_empty_str(
        item, "name"
    )
    label = ds_id or f"datasets[{idx}]"
    if not ds_id:
      violations.append(
          f"NIST SP 800-218A PW.3: Dataset entry '{label}' in '{filename}' requires a non-empty string 'id' or 'name'."
      )
    source = _extract_non_empty_str(item, "source")
    if not source:
      violations.append(
          f"NIST SP 800-218A PW.3: Dataset '{label}' in '{filename}' requires a non-empty string 'source'."
      )
    if not _has_valid_immutable_pin(item):
      violations.append(
          f"NIST SP 800-218A PW.3: Dataset '{label}' in '{filename}' must pin an immutable 40-char hex 'revision' or 64-char hex 'sha256' digest."
      )
    lic = _extract_non_empty_str(item, "license")
    if not lic:
      violations.append(
          f"NIST SP 800-218A PW.3: Dataset '{label}' in '{filename}' requires a non-empty string 'license' field."
      )
    present_checks = [
        k for k in ("poisoningChecked", "integrityVerified") if k in item
    ]
    if not present_checks:
      violations.append(
          f"NIST SP 800-218A PW.3: Dataset '{label}' in '{filename}' must record 'poisoningChecked: true' or 'integrityVerified: true'."
      )
    else:
      for check_key in present_checks:
        val = item[check_key]
        if not isinstance(val, bool) or not val:
          violations.append(
              f"NIST SP 800-218A PW.3: Dataset '{label}' in '{filename}' failed poisoning/integrity check ('{check_key}' must be true)."
          )
  return violations


def validate_provenance_manifest(manifest_file: Path) -> List[str]:
  """Validates a JSON AI model and dataset provenance manifest (NIST SP 800-218A PS.1, PW.3, PW.4).

  Args:
    manifest_file: Path to an existing JSON provenance manifest file.

  Returns:
    List of violation strings (empty when compliant).
  """
  try:
    doc = json.loads(manifest_file.read_text(encoding="utf-8"))
  except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
    return [
        f"NIST SP 800-218A PS.1/PW.3: Invalid provenance manifest JSON in '{manifest_file.name}': {exc}"
    ]

  if not isinstance(doc, dict):
    return [
        f"NIST SP 800-218A PS.1/PW.3: Provenance manifest '{manifest_file.name}' must be a JSON object."
    ]

  violations: List[str] = []
  schema_ver = doc.get("schemaVersion")
  if not isinstance(schema_ver, str) or not schema_ver.strip():
    violations.append(
        f"NIST SP 800-218A PS.1/PW.3: Provenance manifest '{manifest_file.name}' requires a non-empty string 'schemaVersion'."
    )

  has_models = "models" in doc and doc["models"] is not None
  has_datasets = "datasets" in doc and doc["datasets"] is not None
  if has_models:
    violations.extend(_validate_model_entries(doc["models"], manifest_file.name))
  if has_datasets:
    violations.extend(
        _validate_dataset_entries(doc["datasets"], manifest_file.name)
    )

  model_count = len(doc["models"]) if isinstance(doc.get("models"), list) else 0
  dataset_count = (
      len(doc["datasets"]) if isinstance(doc.get("datasets"), list) else 0
  )
  if model_count == 0 and dataset_count == 0:
    violations.append(
        f"NIST SP 800-218A PS.1/PW.3: Provenance manifest '{manifest_file.name}' must declare at least one model or dataset entry."
    )

  return violations


def _discover_manifest(
    repo_root: Path, configured_path: str
) -> Tuple[Optional[Path], Optional[str]]:
  """Locates an explicit or auto-discovered provenance manifest strictly inside ``repo_root``."""
  if configured_path:
    resolved, err = _resolve_contained_path(
        repo_root, configured_path, "AI provenance manifest"
    )
    if err:
      return None, err
    if resolved is None or not resolved.is_file():
      return (
          None,
          f"Missing required AI provenance manifest file '{configured_path}'.",
      )
    return resolved, None

  resolved_root = repo_root.resolve()
  for rel in DEFAULT_PROVENANCE_CANDIDATES:
    raw_candidate = resolved_root / rel
    if not (raw_candidate.exists() or raw_candidate.is_symlink()):
      continue
    resolved, err = _resolve_contained_path(
        repo_root, rel, "AI provenance manifest"
    )
    if err:
      return None, err
    if resolved is not None and resolved.is_file():
      return resolved, None
  return None, None


def evaluate_ai_provenance(
    repo_root: Path, env: Optional[Mapping[str, str]] = None
) -> List[str]:
  """Evaluates NIST SP 800-218A model and dataset provenance manifests on ``repo_root``.

  Validates any discovered provenance manifest automatically, and fails closed
  when ``requireProvenanceManifest`` is enabled and no manifest is present.

  Args:
    repo_root: Repository root directory.
    env: Optional environment mapping (defaults to ``os.environ``).

  Returns:
    List of violation strings (empty when compliant or unconfigured with no manifest).
  """
  eff_env = os.environ if env is None else env
  cfg, errors = _load_provenance_config(repo_root, eff_env)
  if errors:
    return errors

  manifest_file, loc_err = _discover_manifest(
      repo_root, cfg["provenanceManifestPath"]
  )
  if loc_err:
    return [f"NIST SP 800-218A PS.1/PW.3/PW.4: {loc_err}"]

  if manifest_file is None:
    if cfg["requireProvenanceManifest"]:
      return [
          f"NIST SP 800-218A PS.1/PW.3/PW.4: Missing required AI provenance manifest (expected e.g. {DEFAULT_PROVENANCE_CANDIDATES[0]})."
      ]
    return []

  return validate_provenance_manifest(manifest_file)


def main(argv: Optional[Sequence[str]] = None) -> int:
  """Entrypoint for the ``ssdf-ai-model-provenance`` Makeflow pack gate.

  Args:
    argv: Unused CLI argument sequence (reserved for test compatibility).

  Returns:
    ``0`` when compliant, ``1`` when one or more AI provenance violations exist.
  """
  _ = argv
  repo_root = Path(os.environ.get("MAKEFLOW_REPO_ROOT") or os.getcwd()).resolve()
  violations = evaluate_ai_provenance(repo_root)
  if violations:
    for item in violations:
      sys.stderr.write(f"GATE VIOLATION: {item}\n")
    return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())

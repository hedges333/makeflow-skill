"""Optional Google Style standard linter adapter gate (CC-BY-3.0).

Disabled by default (returns exit code 0) so repositories without optional
linters pass cleanly. When enabled via ``.workflow/google_style_gates.json`` or
operator-allowlisted ``MAKEFLOW_GOOGLE_STYLE_*`` environment variables, invokes
allowlisted standard linters (``ruff``, ``shellcheck``, ``golangci-lint``, or
``auto`` language dispatch) with ``shell=False`` and a minimal sanitized
environment, or validates a repository-contained JSON/SARIF linter receipt
fail-closed.

Attribution: Informed by Google LLC Style Guides (``google/styleguide``, CC-BY 3.0).
"""

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

CONFIG_REL_PATH = ".workflow/google_style_gates.json"
DEFAULT_TIMEOUT_SECONDS = 50.0

ALLOWED_LINTER_COMMANDS: Mapping[str, Tuple[str, ...]] = {
    "ruff": ("ruff", "check"),
    "shellcheck": ("shellcheck", "-S", "warning"),
    "golangci-lint": ("golangci-lint", "run"),
}

_LINTER_EXTENSIONS: Mapping[str, Tuple[str, ...]] = {
    "ruff": (".py",),
    "shellcheck": (".sh", ".bash"),
    "golangci-lint": (".go",),
}

_AUTO_LINTER_ORDER: Tuple[str, ...] = ("ruff", "shellcheck", "golangci-lint")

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
    "VIRTUAL_ENV",
    "GOPATH",
    "GOMODCACHE",
    "GOCACHE",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "SYSTEMROOT",
    "COMSPEC",
)

WhichFn = Callable[[str], Optional[str]]
RunnerFn = Callable[[Sequence[str], Path, float], Tuple[int, str, str]]


@dataclass(frozen=True)
class LinterGateConfig:
  """Immutable settings for the optional Google Style linter adapter gate.

  Attributes:
    enabled: True when the optional linter or receipt check is active.
    linter: Allowlisted linter key (``ruff``, ``shellcheck``, ``golangci-lint``,
      or ``auto``) or empty string when using ``linters`` or receipt validation.
    linters: Optional tuple of explicit allowlisted linter keys to execute.
    require_linter: When True, missing linter binaries fail closed instead of skipping.
    receipt_path: Optional repository-relative path to a JSON or SARIF lint receipt.
    timeout_seconds: Positive finite timeout ceiling for child linter execution.
  """

  enabled: bool = False
  linter: str = ""
  linters: Tuple[str, ...] = ()
  require_linter: bool = False
  receipt_path: str = ""
  timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS


def _parse_bool_str(raw: Optional[str]) -> Optional[bool]:
  """Parses a boolean environment string into True, False, or None."""
  if raw is None or not str(raw).strip():
    return None
  cleaned = str(raw).strip().lower()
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
  """Builds a minimal allowlisted environment map for child linter execution."""
  return {key: env[key] for key in _SAFE_SUBPROCESS_ENV_KEYS if key in env}


def _default_runner(
    argv: Sequence[str], cwd: Path, timeout: float
) -> Tuple[int, str, str]:
  """Executes an allowlisted linter binary with ``shell=False``."""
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
    return 124, "", f"Linter command timed out after {timeout:.0f}s."
  except OSError as exc:
    return 1, "", f"Failed to execute linter command: {exc}"


def load_linter_config(
    repo_root: Path, env: Mapping[str, str]
) -> Tuple[LinterGateConfig, List[str]]:
  """Loads optional linter gate settings from config JSON and allowlisted env.

  Args:
    repo_root: Repository root directory.
    env: Environment variable mapping.

  Returns:
    Tuple of ``(LinterGateConfig, error_messages)``.
  """
  errors: List[str] = []
  enabled = False
  linter = ""
  linters: List[str] = []
  require_linter = False
  receipt_path = ""
  timeout_seconds = DEFAULT_TIMEOUT_SECONDS

  raw_cfg_path = repo_root / CONFIG_REL_PATH
  if os.path.lexists(raw_cfg_path):
    cfg_path, path_err = _resolve_contained_path(
        repo_root, CONFIG_REL_PATH, CONFIG_REL_PATH
    )
    if path_err:
      errors.append(path_err)
      data = None
    elif cfg_path is not None and cfg_path.is_file():
      try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
      except (OSError, ValueError) as exc:
        errors.append(f"Failed to parse {CONFIG_REL_PATH}: {exc}")
        data = None
    else:
      data = None
    if data is not None:
      if not isinstance(data, dict):
        errors.append(f"{CONFIG_REL_PATH} must contain a JSON object.")
      else:
        if "enabled" in data:
          if not isinstance(data["enabled"], bool):
            errors.append("enabled must be a boolean.")
          else:
            enabled = data["enabled"]
        if "linter" in data and data["linter"] is not None:
          if not isinstance(data["linter"], str):
            errors.append("linter must be a string.")
          else:
            linter = data["linter"].strip()
        if "linters" in data and data["linters"] is not None:
          raw_linters = data["linters"]
          if not isinstance(raw_linters, list):
            errors.append("linters must be a list of strings.")
          else:
            seen_linters = set()
            for idx, item in enumerate(raw_linters):
              if not isinstance(item, str) or not item.strip():
                errors.append(f"linters[{idx}] must be a non-empty string.")
                continue
              cleaned_name = item.strip()
              if cleaned_name not in seen_linters:
                seen_linters.add(cleaned_name)
                linters.append(cleaned_name)
        if "requireLinter" in data:
          if not isinstance(data["requireLinter"], bool):
            errors.append("requireLinter must be a boolean.")
          else:
            require_linter = data["requireLinter"]
        if "receiptPath" in data and data["receiptPath"] is not None:
          if not isinstance(data["receiptPath"], str):
            errors.append("receiptPath must be a string.")
          else:
            receipt_path = data["receiptPath"].strip()
        if "timeoutSeconds" in data and data["timeoutSeconds"] is not None:
          raw_to = data["timeoutSeconds"]
          if (
              isinstance(raw_to, bool)
              or not isinstance(raw_to, (int, float))
              or not math.isfinite(float(raw_to))
              or float(raw_to) <= 0
          ):
            errors.append("timeoutSeconds must be a finite positive number.")
          else:
            timeout_seconds = float(raw_to)

  env_enabled = _parse_bool_str(env.get("MAKEFLOW_GOOGLE_STYLE_LINTER_ENABLED"))
  if env_enabled is not None:
    enabled = env_enabled
  elif (env.get("MAKEFLOW_GOOGLE_STYLE_LINTER_ENABLED") or "").strip():
    errors.append("MAKEFLOW_GOOGLE_STYLE_LINTER_ENABLED must be a boolean string.")

  env_linter = env.get("MAKEFLOW_GOOGLE_STYLE_LINTER")
  if env_linter is not None and env_linter.strip():
    linter = env_linter.strip()

  env_req = _parse_bool_str(env.get("MAKEFLOW_GOOGLE_STYLE_REQUIRE_LINTER"))
  if env_req is not None:
    require_linter = env_req
  elif (env.get("MAKEFLOW_GOOGLE_STYLE_REQUIRE_LINTER") or "").strip():
    errors.append("MAKEFLOW_GOOGLE_STYLE_REQUIRE_LINTER must be a boolean string.")

  env_receipt = env.get("MAKEFLOW_GOOGLE_STYLE_RECEIPT_PATH")
  if env_receipt is not None and env_receipt.strip():
    receipt_path = env_receipt.strip()

  return (
      LinterGateConfig(
          enabled=enabled,
          linter=linter,
          linters=tuple(linters),
          require_linter=require_linter,
          receipt_path=receipt_path,
          timeout_seconds=timeout_seconds,
      ),
      errors,
  )


def _validate_linter_receipt(receipt_file: Path) -> List[str]:
  """Validates a JSON or SARIF linter receipt fail-closed."""
  if not receipt_file.is_file():
    return [f"Linter receipt not found: '{receipt_file.name}'."]
  try:
    payload = json.loads(receipt_file.read_text(encoding="utf-8"))
  except (OSError, ValueError) as exc:
    return [f"Invalid JSON in linter receipt: {exc}"]
  if not isinstance(payload, dict):
    return ["Linter receipt must be a JSON object."]

  if "runs" in payload:
    sarif_errors: List[str] = []
    version = payload.get("version")
    if not isinstance(version, str) or not version.strip():
      sarif_errors.append(
          "Linter SARIF receipt must declare a non-empty 'version' string."
      )
    runs = payload.get("runs")
    if not isinstance(runs, list) or not runs:
      sarif_errors.append(
          "Linter SARIF receipt must declare a non-empty 'runs' list."
      )
      return sarif_errors
    findings = 0
    for run_idx, run in enumerate(runs):
      if not isinstance(run, dict):
        sarif_errors.append(
            f"Linter SARIF receipt runs[{run_idx}] must be a JSON object."
        )
        continue
      if "results" not in run or not isinstance(run["results"], list):
        sarif_errors.append(
            f"Linter SARIF receipt runs[{run_idx}].results must be a JSON list."
        )
        continue
      for res_idx, result in enumerate(run["results"]):
        if not isinstance(result, dict):
          sarif_errors.append(
              f"Linter SARIF receipt runs[{run_idx}].results[{res_idx}] must be a JSON object."
          )
          continue
        level = str(result.get("level") or "warning").strip().lower()
        if level in ("error", "warning"):
          findings += 1
    if sarif_errors:
      return sarif_errors
    if findings > 0:
      return [f"Linter SARIF receipt reported {findings} finding(s)."]
    return []

  errors_val = payload.get("errors")
  warnings_val = payload.get("warnings")
  if (
      isinstance(errors_val, bool)
      or not isinstance(errors_val, int)
      or errors_val < 0
      or isinstance(warnings_val, bool)
      or not isinstance(warnings_val, int)
      or warnings_val < 0
  ):
    return [
        "Linter receipt must provide non-negative integer 'errors' and 'warnings' counts (or SARIF 'runs')."
    ]

  violations: List[str] = []
  if errors_val > 0:
    violations.append(f"Linter receipt reported {errors_val} error(s).")
  if warnings_val > 0:
    violations.append(f"Linter receipt reported {warnings_val} warning(s).")
  return violations


def _collect_targets_for_linter(
    repo_root: Path, matched_files: Sequence[str], linter_name: str
) -> List[str]:
  """Collects repository-contained matched source paths for ``linter_name``."""
  want_exts = _LINTER_EXTENSIONS.get(linter_name, ())
  targets: List[str] = []
  for raw_rel in matched_files:
    rel_clean = raw_rel.strip().replace("\\", "/")
    if not rel_clean or Path(rel_clean).suffix.lower() not in want_exts:
      continue
    resolved_target, t_err = _resolve_contained_path(
        repo_root, rel_clean, "source file"
    )
    if t_err is None and resolved_target is not None and resolved_target.is_file():
      targets.append(str(resolved_target))
  return targets


def evaluate_linter_gate(
    repo_root: Path,
    matched_files: Sequence[str],
    env: Mapping[str, str],
    *,
    which_fn: WhichFn = shutil.which,
    runner_fn: RunnerFn = _default_runner,
) -> Tuple[int, List[str]]:
  """Evaluates the optional Google Style linter adapter gate.

  Args:
    repo_root: Repository root directory.
    matched_files: Repository-relative matched files for the active ticket.
    env: Environment variable mapping.
    which_fn: Injectable binary locator (defaults to ``shutil.which``).
    runner_fn: Injectable command executor (defaults to ``_default_runner``).

  Returns:
    Tuple of ``(exit_code, error_messages)``.
  """
  cfg, cfg_errors = load_linter_config(repo_root, env)
  if cfg_errors:
    return 1, cfg_errors
  if not cfg.enabled:
    return 0, []

  if not cfg.linter and not cfg.linters and not cfg.receipt_path:
    return 1, [
        "Google Style linter gate is enabled but none of 'linter', 'linters', or 'receiptPath' is configured."
    ]

  errors: List[str] = []

  if cfg.receipt_path:
    resolved_receipt, path_err = _resolve_contained_path(
        repo_root, cfg.receipt_path, "receiptPath"
    )
    if path_err:
      errors.append(path_err)
    elif resolved_receipt is not None:
      errors.extend(_validate_linter_receipt(resolved_receipt))

  requested_specs: List[str] = []
  if cfg.linter:
    requested_specs.append(cfg.linter)
  for item in cfg.linters:
    if item not in requested_specs:
      requested_specs.append(item)

  if requested_specs:
    selected_linters: List[str] = []
    allowed = ", ".join((*sorted(ALLOWED_LINTER_COMMANDS), "auto"))
    for spec in requested_specs:
      if spec == "auto":
        for name in _AUTO_LINTER_ORDER:
          if name not in selected_linters:
            selected_linters.append(name)
      elif spec in ALLOWED_LINTER_COMMANDS:
        if spec not in selected_linters:
          selected_linters.append(spec)
      else:
        errors.append(
            f"Linter '{spec}' is not in the allowlisted set ({allowed})."
        )
        return 1, errors

    for linter_name in selected_linters:
      targets = _collect_targets_for_linter(repo_root, matched_files, linter_name)
      if not targets:
        continue
      base_argv = ALLOWED_LINTER_COMMANDS[linter_name]
      binary = base_argv[0]
      if not which_fn(binary):
        if cfg.require_linter:
          errors.append(
              f"Required linter binary '{binary}' for '{linter_name}' is not installed."
          )
        continue
      argv = list(base_argv)
      if linter_name in ("ruff", "shellcheck"):
        argv.append("--")
        argv.extend(targets)
      rc, stdout_text, stderr_text = runner_fn(argv, repo_root, cfg.timeout_seconds)
      if rc != 0:
        detail = (stderr_text.strip() or stdout_text.strip())[:240]
        errors.append(
            f"Linter '{linter_name}' exited {rc}: {detail or 'lint check failed.'}"
        )

  return (1 if errors else 0), errors


def main() -> int:
  """Executes the optional Google Style linter gate from Makeflow gate env vars.

  Returns:
    ``0`` when disabled or compliant, else ``1``.
  """
  repo_root = Path(os.environ.get("MAKEFLOW_REPO_ROOT") or os.getcwd()).resolve()
  raw_files = os.environ.get("MAKEFLOW_PACK_MATCHED_FILES", "")
  matched = [line.strip() for line in raw_files.splitlines() if line.strip()]
  rc, errors = evaluate_linter_gate(repo_root, matched, os.environ)
  for item in errors:
    sys.stderr.write(f"GATE VIOLATION: {item}\n")
  return rc


if __name__ == "__main__":
  sys.exit(main())

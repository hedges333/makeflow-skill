"""Optional Airbnb JavaScript Style Guide ESLint integration gate (MIT).

Disabled by default (returns exit code 0) so repositories without ESLint pass
cleanly. When enabled via ``.workflow/airbnb_js_gates.json`` or
operator-allowlisted ``MAKEFLOW_AIRBNB_JS_*`` environment variables, detects
whether the project already configures ESLint, runs repository-local or PATH
``eslint`` with ``shell=False`` and a minimal sanitized environment, or
validates a repository-contained ESLint JSON, summary JSON, or SARIF receipt
fail-closed.

Attribution: Informed by Airbnb, Inc., Airbnb JavaScript Style Guide
(``airbnb/javascript``, Copyright (c) 2012 Airbnb, MIT).
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
  WhichFn = Callable[[str], str | None]
  RunnerFn = Callable[[Sequence[str], Path, float], tuple[int, str, str]]

CONFIG_REL_PATH = ".workflow/airbnb_js_gates.json"
DEFAULT_TIMEOUT_SECONDS = 50.0

ESLINT_CONFIG_FILENAMES: tuple[str, ...] = (
    "eslint.config.js",
    "eslint.config.mjs",
    "eslint.config.cjs",
    "eslint.config.ts",
    "eslint.config.mts",
    "eslint.config.cts",
    ".eslintrc",
    ".eslintrc.js",
    ".eslintrc.cjs",
    ".eslintrc.yaml",
    ".eslintrc.yml",
    ".eslintrc.json",
)

_ESLINT_TARGET_EXTENSIONS: tuple[str, ...] = (
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
)

_SAFE_SUBPROCESS_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "NODE_PATH",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "SYSTEMROOT",
    "COMSPEC",
)


@dataclass(frozen=True)
class EslintGateConfig:
  """Immutable settings for the optional Airbnb ESLint integration gate.

  Attributes:
    enabled: True when the optional ESLint or receipt check is active.
    require_config: When True, missing project ESLint config fails closed.
    require_linter: When True, missing ESLint binary fails closed instead of skipping.
    receipt_path: Optional repository-relative path to an ESLint JSON or SARIF receipt.
    timeout_seconds: Positive finite timeout ceiling for child ESLint execution.
  """

  enabled: bool = False
  require_config: bool = False
  require_linter: bool = False
  receipt_path: str = ""
  timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS


def _parse_bool_str(raw: str | None) -> bool | None:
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
) -> tuple[Path | None, str | None]:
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


def _minimal_env(env: Mapping[str, str]) -> dict[str, str]:
  """Builds a minimal allowlisted environment map for child ESLint execution."""
  return {key: env[key] for key in _SAFE_SUBPROCESS_ENV_KEYS if key in env}


def _default_runner(
    argv: Sequence[str], cwd: Path, timeout: float
) -> tuple[int, str, str]:
  """Executes an allowlisted ESLint binary with ``shell=False``."""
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
    return 124, "", f"ESLint command timed out after {timeout:.0f}s."
  except OSError as exc:
    return 1, "", f"Failed to execute ESLint command: {exc}"


def detect_eslint_config(repo_root: Path) -> Path | None:
  """Detects an existing repository-contained ESLint configuration file.

  Checks flat configs (``eslint.config.*``), legacy ``.eslintrc*`` files, and
  ``"eslintConfig"`` inside ``package.json``.

  Args:
    repo_root: Repository root directory.

  Returns:
    Resolved ``Path`` to the detected config file, or ``None`` if absent.
  """
  for name in ESLINT_CONFIG_FILENAMES:
    raw = repo_root / name
    if not os.path.lexists(raw):
      continue
    resolved, err = _resolve_contained_path(repo_root, name, name)
    if err is None and resolved is not None and resolved.is_file():
      return resolved

  raw_pkg = repo_root / "package.json"
  if os.path.lexists(raw_pkg):
    resolved_pkg, err = _resolve_contained_path(
        repo_root, "package.json", "package.json"
    )
    if err is None and resolved_pkg is not None and resolved_pkg.is_file():
      try:
        pkg_data = json.loads(resolved_pkg.read_text(encoding="utf-8"))
      except (OSError, ValueError):
        return None
      if isinstance(pkg_data, dict) and isinstance(pkg_data.get("eslintConfig"), dict):
        return resolved_pkg
  return None


def load_eslint_config(
    repo_root: Path, env: Mapping[str, str]
) -> tuple[EslintGateConfig, list[str]]:
  """Loads optional ESLint gate settings from config JSON and allowlisted env.

  Args:
    repo_root: Repository root directory.
    env: Environment variable mapping.

  Returns:
    Tuple of ``(EslintGateConfig, error_messages)``.
  """
  errors: list[str] = []
  enabled = False
  require_config = False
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
        if "requireConfig" in data:
          if not isinstance(data["requireConfig"], bool):
            errors.append("requireConfig must be a boolean.")
          else:
            require_config = data["requireConfig"]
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

  env_enabled = _parse_bool_str(env.get("MAKEFLOW_AIRBNB_JS_ESLINT_ENABLED"))
  if env_enabled is not None:
    enabled = env_enabled
  elif (env.get("MAKEFLOW_AIRBNB_JS_ESLINT_ENABLED") or "").strip():
    errors.append("MAKEFLOW_AIRBNB_JS_ESLINT_ENABLED must be a boolean string.")

  env_req_cfg = _parse_bool_str(env.get("MAKEFLOW_AIRBNB_JS_REQUIRE_CONFIG"))
  if env_req_cfg is not None:
    require_config = env_req_cfg
  elif (env.get("MAKEFLOW_AIRBNB_JS_REQUIRE_CONFIG") or "").strip():
    errors.append("MAKEFLOW_AIRBNB_JS_REQUIRE_CONFIG must be a boolean string.")

  env_req_bin = _parse_bool_str(env.get("MAKEFLOW_AIRBNB_JS_REQUIRE_LINTER"))
  if env_req_bin is not None:
    require_linter = env_req_bin
  elif (env.get("MAKEFLOW_AIRBNB_JS_REQUIRE_LINTER") or "").strip():
    errors.append("MAKEFLOW_AIRBNB_JS_REQUIRE_LINTER must be a boolean string.")

  env_receipt = env.get("MAKEFLOW_AIRBNB_JS_RECEIPT_PATH")
  if env_receipt is not None and env_receipt.strip():
    receipt_path = env_receipt.strip()

  return (
      EslintGateConfig(
          enabled=enabled,
          require_config=require_config,
          require_linter=require_linter,
          receipt_path=receipt_path,
          timeout_seconds=timeout_seconds,
      ),
      errors,
  )


def _validate_eslint_receipt(receipt_file: Path) -> list[str]:
  """Validates an ESLint JSON array, summary JSON object, or SARIF receipt fail-closed."""
  if not receipt_file.is_file():
    return [f"ESLint receipt not found: '{receipt_file.name}'."]
  try:
    payload = json.loads(receipt_file.read_text(encoding="utf-8"))
  except (OSError, ValueError) as exc:
    return [f"Invalid JSON in ESLint receipt: {exc}"]

  # Native `eslint --format json` array payload
  if isinstance(payload, list):
    total_errors = 0
    total_warnings = 0
    for idx, entry in enumerate(payload):
      if not isinstance(entry, dict):
        return [f"ESLint JSON receipt entry [{idx}] must be a JSON object."]
      err_cnt = entry.get("errorCount")
      warn_cnt = entry.get("warningCount", 0)
      if (
          isinstance(err_cnt, bool)
          or not isinstance(err_cnt, int)
          or err_cnt < 0
          or isinstance(warn_cnt, bool)
          or not isinstance(warn_cnt, int)
          or warn_cnt < 0
      ):
        return [
            f"ESLint JSON receipt entry [{idx}] must declare non-negative integer 'errorCount' and 'warningCount'."
        ]
      total_errors += err_cnt
      total_warnings += warn_cnt
    violations: list[str] = []
    if total_errors > 0:
      violations.append(f"ESLint JSON receipt reported {total_errors} error(s).")
    if total_warnings > 0:
      violations.append(
          f"ESLint JSON receipt reported {total_warnings} warning(s)."
      )
    return violations

  if not isinstance(payload, dict):
    return ["ESLint receipt must be a JSON array or JSON object."]

  # SARIF payload
  if "runs" in payload:
    sarif_errors: list[str] = []
    version = payload.get("version")
    if not isinstance(version, str) or not version.strip():
      sarif_errors.append(
          "ESLint SARIF receipt must declare a non-empty 'version' string."
      )
    runs = payload.get("runs")
    if not isinstance(runs, list) or not runs:
      sarif_errors.append(
          "ESLint SARIF receipt must declare a non-empty 'runs' list."
      )
      return sarif_errors
    findings = 0
    for run_idx, run in enumerate(runs):
      if not isinstance(run, dict):
        sarif_errors.append(
            f"ESLint SARIF receipt runs[{run_idx}] must be a JSON object."
        )
        continue
      if "results" not in run or not isinstance(run["results"], list):
        sarif_errors.append(
            f"ESLint SARIF receipt runs[{run_idx}].results must be a JSON list."
        )
        continue
      for res_idx, result in enumerate(run["results"]):
        if not isinstance(result, dict):
          sarif_errors.append(
              f"ESLint SARIF receipt runs[{run_idx}].results[{res_idx}] must be a JSON object."
          )
          continue
        level = str(result.get("level") or "warning").strip().lower()
        if level in ("error", "warning"):
          findings += 1
    if sarif_errors:
      return sarif_errors
    if findings > 0:
      return [f"ESLint SARIF receipt reported {findings} finding(s)."]
    return []

  # Summary JSON object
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
        "ESLint receipt must provide an ESLint JSON array, SARIF 'runs', or non-negative integer 'errors' and 'warnings' counts."
    ]
  violations = []
  if errors_val > 0:
    violations.append(f"ESLint receipt reported {errors_val} error(s).")
  if warnings_val > 0:
    violations.append(f"ESLint receipt reported {warnings_val} warning(s).")
  return violations


def _collect_js_ts_targets(
    repo_root: Path, matched_files: Sequence[str]
) -> list[str]:
  """Collects repository-contained matched JavaScript and TypeScript file paths."""
  targets: list[str] = []
  for raw_rel in matched_files:
    rel_clean = raw_rel.strip().replace("\\", "/")
    if not rel_clean or Path(rel_clean).suffix.lower() not in _ESLINT_TARGET_EXTENSIONS:
      continue
    resolved_target, t_err = _resolve_contained_path(
        repo_root, rel_clean, "source file"
    )
    if t_err is None and resolved_target is not None and resolved_target.is_file():
      targets.append(str(resolved_target))
  return targets


def _resolve_eslint_binary(
    repo_root: Path, which_fn: WhichFn
) -> str | None:
  """Resolves repo-local ``node_modules/.bin/eslint`` first, then ``PATH``."""
  for rel in ("node_modules/.bin/eslint", "node_modules/.bin/eslint.cmd"):
    raw_bin = repo_root / rel
    if not os.path.lexists(raw_bin):
      continue
    resolved_bin, err = _resolve_contained_path(repo_root, rel, rel)
    if (
        err is None
        and resolved_bin is not None
        and resolved_bin.is_file()
        and os.access(str(resolved_bin), os.X_OK)
    ):
      return str(resolved_bin)
  return which_fn("eslint")


def evaluate_eslint_gate(
    repo_root: Path,
    matched_files: Sequence[str],
    env: Mapping[str, str],
    *,
    which_fn: WhichFn = shutil.which,
    runner_fn: RunnerFn = _default_runner,
) -> tuple[int, list[str]]:
  """Evaluates the optional Airbnb ESLint integration gate.

  Args:
    repo_root: Repository root directory.
    matched_files: Repository-relative matched files for the active ticket.
    env: Environment variable mapping.
    which_fn: Injectable binary locator (defaults to ``shutil.which``).
    runner_fn: Injectable command executor (defaults to ``_default_runner``).

  Returns:
    Tuple of ``(exit_code, error_messages)``.
  """
  cfg, cfg_errors = load_eslint_config(repo_root, env)
  if cfg_errors:
    return 1, cfg_errors
  if not cfg.enabled:
    return 0, []

  errors: list[str] = []

  if cfg.receipt_path:
    resolved_receipt, path_err = _resolve_contained_path(
        repo_root, cfg.receipt_path, "receiptPath"
    )
    if path_err:
      errors.append(path_err)
    elif resolved_receipt is not None:
      errors.extend(_validate_eslint_receipt(resolved_receipt))
    return (1 if errors else 0), errors

  eslint_cfg = detect_eslint_config(repo_root)
  if eslint_cfg is None:
    if cfg.require_config:
      return 1, [
          "ESLint gate is enabled with requireConfig=true, but no project ESLint configuration was found."
      ]
    return 0, []

  targets = _collect_js_ts_targets(repo_root, matched_files)
  if not targets:
    return 0, []

  eslint_bin = _resolve_eslint_binary(repo_root, which_fn)
  if not eslint_bin:
    if cfg.require_linter:
      return 1, ["Required linter binary 'eslint' is not installed."]
    return 0, []

  argv = [eslint_bin, "--no-error-on-unmatched-pattern", "--", *targets]
  rc, stdout_text, stderr_text = runner_fn(argv, repo_root, cfg.timeout_seconds)
  if rc != 0:
    detail = (stderr_text.strip() or stdout_text.strip())[:240]
    errors.append(
        f"ESLint exited {rc}: {detail or 'lint check failed.'}"
    )

  return (1 if errors else 0), errors


def main() -> int:
  """Executes the optional Airbnb ESLint gate from Makeflow gate env vars.

  Returns:
    ``0`` when disabled, unconfigured, or compliant, else ``1``.
  """
  repo_root = Path(os.environ.get("MAKEFLOW_REPO_ROOT") or os.getcwd()).resolve()
  raw_files = os.environ.get("MAKEFLOW_PACK_MATCHED_FILES", "")
  matched = [line.strip() for line in raw_files.splitlines() if line.strip()]
  rc, errors = evaluate_eslint_gate(repo_root, matched, os.environ)
  for item in errors:
    sys.stderr.write(f"GATE VIOLATION: {item}\n")
  return rc


if __name__ == "__main__":
  sys.exit(main())

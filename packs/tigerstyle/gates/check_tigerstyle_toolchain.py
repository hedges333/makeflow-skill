"""Optional TigerStyle native compiler and build warning gate (Apache-2.0).

Disabled by default (returns exit code 0) so repositories without local systems
compilers pass cleanly. When enabled via ``.workflow/tigerstyle_gates.json`` or
operator-allowlisted ``MAKEFLOW_TIGERSTYLE_*`` environment variables, executes
an allowlisted compiler or build warning check (``zig build``, ``zig build test``,
``cargo clippy``, ``go vet``, or C/C++ syntax-only strict warnings) with
``shell=False`` and a minimal sanitized environment, or validates a
repository-contained JSON/SARIF compiler-warning receipt fail-closed.

Attribution: Informed by TigerBeetle Systems, Inc. ``docs/TIGER_STYLE.md`` (Apache-2.0).
"""

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

CONFIG_REL_PATH = ".workflow/tigerstyle_gates.json"
DEFAULT_TIMEOUT_SECONDS = 50.0

ALLOWED_TOOLCHAIN_COMMANDS: Mapping[str, Tuple[str, ...]] = {
    "zig-build": ("zig", "build"),
    "zig-test": ("zig", "build", "test"),
    "cargo-clippy": ("cargo", "clippy", "--all-targets", "--", "-D", "warnings"),
    "go-vet": ("go", "vet", "./..."),
    "c-warnings": ("cc", "-fsyntax-only", "-Wall", "-Wextra", "-Werror"),
    "cpp-warnings": ("c++", "-fsyntax-only", "-Wall", "-Wextra", "-Werror"),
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
    "CARGO_HOME",
    "RUSTUP_HOME",
    "GOPATH",
    "GOMODCACHE",
    "GOCACHE",
    "ZIG_GLOBAL_CACHE_DIR",
    "ZIG_LOCAL_CACHE_DIR",
    "SYSTEMROOT",
    "COMSPEC",
)

WhichFn = Callable[[str], Optional[str]]
RunnerFn = Callable[[Sequence[str], Path, float], Tuple[int, str, str]]


@dataclass(frozen=True)
class ToolchainGateConfig:
  """Immutable settings for the optional TigerStyle native toolchain gate.

  Attributes:
    enabled: True when the optional native toolchain or receipt check is active.
    tool: Optional allowlisted tool key from ``ALLOWED_TOOLCHAIN_COMMANDS``.
    require_tool: When True, missing tool binaries fail closed instead of skipping.
    receipt_path: Optional repository-relative path to a JSON or SARIF warning receipt.
    timeout_seconds: Positive timeout ceiling for external compiler execution.
  """

  enabled: bool = False
  tool: str = ""
  require_tool: bool = False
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
  """Builds a minimal allowlisted environment map for child compiler execution."""
  return {key: env[key] for key in _SAFE_SUBPROCESS_ENV_KEYS if key in env}


def _default_runner(
    argv: Sequence[str], cwd: Path, timeout: float
) -> Tuple[int, str, str]:
  """Executes an allowlisted compiler or build tool with ``shell=False``."""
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
    return 124, "", f"Toolchain command timed out after {timeout:.0f}s."
  except OSError as exc:
    return 1, "", f"Failed to execute toolchain command: {exc}"


def load_toolchain_config(
    repo_root: Path, env: Mapping[str, str]
) -> Tuple[ToolchainGateConfig, List[str]]:
  """Loads optional toolchain gate settings from config JSON and allowlisted env.

  Args:
    repo_root: Repository root directory.
    env: Environment variable mapping.

  Returns:
    Tuple of ``(ToolchainGateConfig, error_messages)``.
  """
  errors: List[str] = []
  enabled = False
  tool = ""
  require_tool = False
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
      elif "toolchainGate" in data and data["toolchainGate"] is not None:
        section = data["toolchainGate"]
        if not isinstance(section, dict):
          errors.append(f"{CONFIG_REL_PATH} 'toolchainGate' must be a JSON object.")
        else:
          if "enabled" in section:
            if not isinstance(section["enabled"], bool):
              errors.append("toolchainGate.enabled must be a boolean.")
            else:
              enabled = section["enabled"]
          if "tool" in section and section["tool"] is not None:
            if not isinstance(section["tool"], str):
              errors.append("toolchainGate.tool must be a string.")
            else:
              tool = section["tool"].strip()
          if "requireTool" in section:
            if not isinstance(section["requireTool"], bool):
              errors.append("toolchainGate.requireTool must be a boolean.")
            else:
              require_tool = section["requireTool"]
          if "receiptPath" in section and section["receiptPath"] is not None:
            if not isinstance(section["receiptPath"], str):
              errors.append("toolchainGate.receiptPath must be a string.")
            else:
              receipt_path = section["receiptPath"].strip()
          if "timeoutSeconds" in section and section["timeoutSeconds"] is not None:
            raw_to = section["timeoutSeconds"]
            if (
                isinstance(raw_to, bool)
                or not isinstance(raw_to, (int, float))
                or not math.isfinite(float(raw_to))
                or float(raw_to) <= 0
            ):
              errors.append(
                  "toolchainGate.timeoutSeconds must be a finite positive number."
              )
            else:
              timeout_seconds = float(raw_to)

  env_enabled = _parse_bool_str(env.get("MAKEFLOW_TIGERSTYLE_TOOLCHAIN_ENABLED"))
  if env_enabled is not None:
    enabled = env_enabled
  elif env.get("MAKEFLOW_TIGERSTYLE_TOOLCHAIN_ENABLED"):
    errors.append("MAKEFLOW_TIGERSTYLE_TOOLCHAIN_ENABLED must be a boolean string.")

  env_tool = env.get("MAKEFLOW_TIGERSTYLE_TOOLCHAIN_TOOL")
  if env_tool is not None and env_tool.strip():
    tool = env_tool.strip()

  env_req = _parse_bool_str(env.get("MAKEFLOW_TIGERSTYLE_TOOLCHAIN_REQUIRE_TOOL"))
  if env_req is not None:
    require_tool = env_req
  elif env.get("MAKEFLOW_TIGERSTYLE_TOOLCHAIN_REQUIRE_TOOL"):
    errors.append("MAKEFLOW_TIGERSTYLE_TOOLCHAIN_REQUIRE_TOOL must be a boolean string.")

  env_receipt = env.get("MAKEFLOW_TIGERSTYLE_TOOLCHAIN_RECEIPT_PATH")
  if env_receipt is not None and env_receipt.strip():
    receipt_path = env_receipt.strip()

  return (
      ToolchainGateConfig(
          enabled=enabled,
          tool=tool,
          require_tool=require_tool,
          receipt_path=receipt_path,
          timeout_seconds=timeout_seconds,
      ),
      errors,
  )


def _validate_warning_receipt(receipt_file: Path) -> List[str]:
  """Validates a JSON or SARIF compiler-warning receipt fail-closed."""
  if not receipt_file.is_file():
    return [f"Toolchain warning receipt not found: '{receipt_file.name}'."]
  try:
    payload = json.loads(receipt_file.read_text(encoding="utf-8"))
  except (OSError, ValueError) as exc:
    return [f"Invalid JSON in toolchain warning receipt: {exc}"]
  if not isinstance(payload, dict):
    return ["Toolchain warning receipt must be a JSON object."]

  # SARIF format support (strict fail-closed schema validation)
  if "runs" in payload:
    sarif_errors: List[str] = []
    version = payload.get("version")
    if not isinstance(version, str) or not version.strip():
      sarif_errors.append(
          "Toolchain SARIF receipt must declare a non-empty 'version' string."
      )
    runs = payload.get("runs")
    if not isinstance(runs, list) or not runs:
      sarif_errors.append(
          "Toolchain SARIF receipt must declare a non-empty 'runs' list."
      )
      return sarif_errors
    findings = 0
    for run_idx, run in enumerate(runs):
      if not isinstance(run, dict):
        sarif_errors.append(
            f"Toolchain SARIF receipt runs[{run_idx}] must be a JSON object."
        )
        continue
      if "results" not in run or not isinstance(run["results"], list):
        sarif_errors.append(
            f"Toolchain SARIF receipt runs[{run_idx}].results must be a JSON list."
        )
        continue
      for res_idx, result in enumerate(run["results"]):
        if not isinstance(result, dict):
          sarif_errors.append(
              f"Toolchain SARIF receipt runs[{run_idx}].results[{res_idx}] must be a JSON object."
          )
          continue
        level = str(result.get("level") or "warning").strip().lower()
        if level in ("error", "warning"):
          findings += 1
    if sarif_errors:
      return sarif_errors
    if findings > 0:
      return [
          f"Toolchain SARIF receipt reported {findings} compiler warning/error finding(s)."
      ]
    return []

  # Simple JSON summary format: {"errors": 0, "warnings": 0}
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
        "Toolchain warning receipt must provide non-negative integer 'errors' and 'warnings' counts (or SARIF 'runs')."
    ]

  violations: List[str] = []
  if errors_val > 0:
    violations.append(f"Toolchain receipt reported {errors_val} compiler error(s).")
  if warnings_val > 0:
    violations.append(
        f"Toolchain receipt reported {warnings_val} compiler warning(s); TigerStyle treats warnings as errors."
    )
  return violations


def evaluate_toolchain_gate(
    repo_root: Path,
    matched_files: Sequence[str],
    env: Mapping[str, str],
    *,
    which_fn: WhichFn = shutil.which,
    runner_fn: RunnerFn = _default_runner,
) -> Tuple[int, List[str]]:
  """Evaluates the optional TigerStyle native compiler/build warning gate.

  Args:
    repo_root: Repository root directory.
    matched_files: Repository-relative matched files for the active ticket.
    env: Environment variable mapping.
    which_fn: Injectable binary locator (defaults to ``shutil.which``).
    runner_fn: Injectable command executor (defaults to ``_default_runner``).

  Returns:
    Tuple of ``(exit_code, error_messages)``.
  """
  cfg, cfg_errors = load_toolchain_config(repo_root, env)
  if cfg_errors:
    return 1, cfg_errors
  if not cfg.enabled:
    return 0, []

  if not cfg.tool and not cfg.receipt_path:
    return 1, [
        "toolchainGate is enabled but neither 'tool' nor 'receiptPath' is configured."
    ]

  errors: List[str] = []

  if cfg.receipt_path:
    resolved_receipt, path_err = _resolve_contained_path(
        repo_root, cfg.receipt_path, "toolchainGate.receiptPath"
    )
    if path_err:
      errors.append(path_err)
    elif resolved_receipt is not None:
      errors.extend(_validate_warning_receipt(resolved_receipt))

  if cfg.tool:
    base_argv = ALLOWED_TOOLCHAIN_COMMANDS.get(cfg.tool)
    if base_argv is None:
      allowed = ", ".join(sorted(ALLOWED_TOOLCHAIN_COMMANDS))
      errors.append(
          f"Toolchain tool '{cfg.tool}' is not in the allowlisted set ({allowed})."
      )
      return 1, errors

    binary = base_argv[0]
    if not which_fn(binary):
      if cfg.require_tool:
        errors.append(
            f"Required toolchain binary '{binary}' for '{cfg.tool}' is not installed."
        )
      else:
        return (1 if errors else 0), errors
    else:
      argv: List[str] = list(base_argv)
      if cfg.tool in ("c-warnings", "cpp-warnings"):
        want_exts = (".c",) if cfg.tool == "c-warnings" else (".cc", ".cpp", ".cxx")
        targets: List[str] = []
        for raw_rel in matched_files:
          rel_clean = raw_rel.strip().replace("\\", "/")
          if not rel_clean or Path(rel_clean).suffix.lower() not in want_exts:
            continue
          resolved_target, t_err = _resolve_contained_path(repo_root, rel_clean, "source file")
          if t_err is None and resolved_target is not None and resolved_target.is_file():
            targets.append(str(resolved_target))
        if not targets:
          return (1 if errors else 0), errors
        argv.extend(targets)

      rc, stdout_text, stderr_text = runner_fn(argv, repo_root, cfg.timeout_seconds)
      if rc != 0:
        detail = (stderr_text.strip() or stdout_text.strip())[:240]
        errors.append(
            f"Toolchain command '{cfg.tool}' exited {rc}: {detail or 'build/warning check failed.'}"
        )

  return (1 if errors else 0), errors


def main() -> int:
  """Executes the optional TigerStyle toolchain gate from Makeflow gate env vars.

  Returns:
    ``0`` when disabled or compliant, else ``1``.
  """
  repo_root = Path(os.environ.get("MAKEFLOW_REPO_ROOT") or os.getcwd()).resolve()
  raw_files = os.environ.get("MAKEFLOW_PACK_MATCHED_FILES", "")
  matched = [line.strip() for line in raw_files.splitlines() if line.strip()]
  rc, errors = evaluate_toolchain_gate(repo_root, matched, os.environ)
  for item in errors:
    sys.stderr.write(f"GATE VIOLATION: {item}\n")
  return rc


if __name__ == "__main__":
  sys.exit(main())

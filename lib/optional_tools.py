"""Zero-subprocess optional static-analysis tool discovery and install guidance (GH-525).

Resolves optional static-analysis binaries (``semgrep``, ``ruff``, and
workspace-contextual tools such as ``shellcheck``) across local ``.venv/bin``
and ``PATH`` without spawning subprocesses, detects missing scar enforcers for
``workflow_query_scars`` fallback, and formats platform-appropriate plus local
``.venv`` install instructions.
"""

from dataclasses import dataclass
import os
import shutil
import sys
from typing import Dict, List, Mapping, Optional, Tuple

from lib.python_files import SKIP_SCAN_DIRS

SEMGREP_ENFORCER_PREFIX = "semgrep"
_SHELL_EXTENSIONS = (".sh", ".bash")


@dataclass(frozen=True)
class OptionalToolSpec:
  """Immutable descriptor for one optional static-analysis tool.

  Attributes:
    name: Canonical executable name (for example ``"semgrep"`` or ``"ruff"``).
    summary: Short description of the checks backed by this tool.
    fallback_note: Concise description of fallback behavior when absent.
    pip_package: Optional PyPI package name for ``.venv`` and ``pipx``/``uv``.
    brew_formula: Optional Homebrew formula name for macOS installs.
    apt_package: Optional Debian/Ubuntu ``apt`` package for non-Python tools.
    force_missing_env: Optional environment variable forcing absent state.
  """

  name: str
  summary: str
  fallback_note: str
  pip_package: Optional[str] = None
  brew_formula: Optional[str] = None
  apt_package: Optional[str] = None
  force_missing_env: Optional[str] = None


@dataclass(frozen=True)
class OptionalToolStatus:
  """Resolved availability state for one optional static-analysis tool.

  Attributes:
    spec: Descriptor for the probed tool.
    available: True when an executable binary was located.
    resolved_path: Absolute executable path when found, else empty string.
    source: Discovery source label (``"venv"``, ``"path"``, or ``"missing"``).
  """

  spec: OptionalToolSpec
  available: bool
  resolved_path: str = ""
  source: str = "missing"


OPTIONAL_TOOL_SPECS: Dict[str, OptionalToolSpec] = {
    "semgrep": OptionalToolSpec(
        name="semgrep",
        summary="polyglot graduated-scar static checks",
        fallback_note=(
            "Semgrep checks are skipped and Semgrep-graduated scars stay "
            "active as prose scars in workflow_query_scars"
        ),
        pip_package="semgrep",
        brew_formula="semgrep",
        force_missing_env="MAKEFLOW_FORCE_NO_SEMGREP",
    ),
    "ruff": OptionalToolSpec(
        name="ruff",
        summary="fast Python syntax and undefined-symbol pre-flight checks",
        fallback_note=(
            "Python pre-flight checks fall back to flake8 or standard library "
            "AST syntax checks (skipping undefined-symbol F82 checks)"
        ),
        pip_package="ruff",
        brew_formula="ruff",
        force_missing_env="STATIC_CHECK_FORCE_NO_LINTER",
    ),
    "shellcheck": OptionalToolSpec(
        name="shellcheck",
        summary="Bash and POSIX shell static analysis",
        fallback_note="shell static linting is skipped",
        pip_package=None,
        brew_formula="shellcheck",
        apt_package="shellcheck",
        force_missing_env="MAKEFLOW_FORCE_NO_SHELLCHECK",
    ),
}


def _find_in_venv(repo_root: str, tool_name: str) -> Optional[str]:
  """Locates an executable tool inside ``<repo_root>/.venv`` without subprocesses."""
  abs_root = os.path.abspath(repo_root)
  candidates = (
      os.path.join(abs_root, ".venv", "bin", tool_name),
      os.path.join(abs_root, ".venv", "Scripts", f"{tool_name}.exe"),
      os.path.join(abs_root, ".venv", "Scripts", tool_name),
  )
  for candidate in candidates:
    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
      return os.path.abspath(candidate)
  return None


def _resolve_optional_tool(
    tool_name: str,
    *,
    repo_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Optional[str], str]:
  """Resolves an optional executable across ``.venv`` and ``PATH`` with source tag."""
  cleaned = (tool_name or "").strip()
  if not cleaned:
    return None, "missing"
  source_env = os.environ if env is None else env
  spec = OPTIONAL_TOOL_SPECS.get(cleaned)
  if spec and spec.force_missing_env:
    if source_env.get(spec.force_missing_env) == "1":
      return None, "missing"

  if repo_root:
    venv_hit = _find_in_venv(repo_root, cleaned)
    if venv_hit:
      return venv_hit, "venv"

  path_var = source_env.get("PATH", "")
  if not path_var:
    return None, "missing"
  resolved = shutil.which(cleaned, path=path_var)
  if resolved:
    return os.path.abspath(resolved), "path"
  return None, "missing"


def find_optional_tool(
    tool_name: str,
    *,
    repo_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
  """Resolves an optional static-analysis executable across ``.venv`` and ``PATH``.

  Probes ``<repo_root>/.venv/bin/<tool_name>`` first, then falls back to
  ``PATH`` via ``shutil.which``. Honors any ``force_missing_env`` override
  declared in ``OPTIONAL_TOOL_SPECS`` for hermetic testing.

  Args:
    tool_name: Executable name such as ``"semgrep"``, ``"ruff"``, or
      ``"shellcheck"``.
    repo_root: Optional repository root directory whose ``.venv`` is probed
      before ``PATH``.
    env: Optional environment mapping overriding ``os.environ``.

  Returns:
    Absolute path to the executable when found, or ``None`` when absent.
  """
  resolved, _source = _resolve_optional_tool(
      tool_name, repo_root=repo_root, env=env
  )
  return resolved


def is_makeflow_checkout(workspace_root: Optional[str]) -> bool:
  """Returns True when workspace_root is a Makeflow checkout with ``setup-venv``.

  Args:
    workspace_root: Optional workspace directory path to inspect.

  Returns:
    True when ``plugin.json`` and a ``Makefile`` declaring ``setup-venv:``
    exist inside ``workspace_root``, otherwise False.
  """
  if not workspace_root or not os.path.isdir(workspace_root):
    return False
  plugin_manifest = os.path.join(workspace_root, "plugin.json")
  makefile_path = os.path.join(workspace_root, "Makefile")
  if not (os.path.isfile(plugin_manifest) and os.path.isfile(makefile_path)):
    return False
  try:
    with open(makefile_path, "r", encoding="utf-8", errors="replace") as fh:
      return "setup-venv:" in fh.read()
  except OSError:
    return False


def _workspace_has_shell_scripts(workspace_root: Optional[str]) -> bool:
  """Checks top-level and ``scripts/`` directories for ``.sh`` or ``.bash`` files."""
  if not workspace_root or not os.path.isdir(workspace_root):
    return False
  scan_dirs = [workspace_root]
  scripts_dir = os.path.join(workspace_root, "scripts")
  if os.path.isdir(scripts_dir):
    scan_dirs.append(scripts_dir)

  for directory in scan_dirs:
    try:
      entries = sorted(os.listdir(directory))
    except OSError:
      continue
    for name in entries:
      if name in SKIP_SCAN_DIRS:
        continue
      full_path = os.path.join(directory, name)
      if os.path.isfile(full_path) and name.lower().endswith(_SHELL_EXTENSIONS):
        return True
  return False


def detect_optional_tools(
    *,
    workspace_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[OptionalToolStatus, ...]:
  """Probes relevant optional static-analysis tools for a workspace.

  Always probes ``semgrep`` and ``ruff``. Also probes ``shellcheck`` when the
  workspace contains shell scripts at the root or under ``scripts/``.

  Args:
    workspace_root: Optional workspace directory used for ``.venv/bin``
      discovery and contextual language probing.
    env: Optional environment mapping overriding ``os.environ``.

  Returns:
    Tuple of immutable ``OptionalToolStatus`` results in deterministic order.
  """
  tool_names: List[str] = ["semgrep", "ruff"]
  if _workspace_has_shell_scripts(workspace_root):
    tool_names.append("shellcheck")

  statuses: List[OptionalToolStatus] = []
  for name in tool_names:
    spec = OPTIONAL_TOOL_SPECS[name]
    resolved_path, source = _resolve_optional_tool(
        name, repo_root=workspace_root, env=env
    )
    if resolved_path:
      statuses.append(
          OptionalToolStatus(
              spec=spec,
              available=True,
              resolved_path=resolved_path,
              source=source,
          )
      )
    else:
      statuses.append(OptionalToolStatus(spec=spec, available=False))
  return tuple(statuses)


def detect_missing_scar_enforcers(
    *,
    repo_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[str, ...]:
  """Returns canonical scar enforcer prefixes whose external CLI is absent.

  Args:
    repo_root: Optional workspace root directory checked for ``.venv/bin``.
    env: Optional environment mapping overriding ``os.environ``.

  Returns:
    Tuple containing ``"semgrep"`` when ``semgrep`` is unavailable, else ``()``.
  """
  if find_optional_tool("semgrep", repo_root=repo_root, env=env) is None:
    return (SEMGREP_ENFORCER_PREFIX,)
  return ()


def format_tool_install_instructions(
    tool_name: str,
    *,
    platform_name: Optional[str] = None,
    is_makeflow_checkout: bool = False,
) -> str:
  """Formats default platform and local ``.venv`` install commands for a tool.

  Args:
    tool_name: Canonical tool name in ``OPTIONAL_TOOL_SPECS`` or an arbitrary
      tool name.
    platform_name: Optional ``sys.platform`` override (for example ``"darwin"``
      or ``"linux"``). Defaults to ``sys.platform``.
    is_makeflow_checkout: When True and the tool is packaged via pip, appends
      ``make setup-venv`` guidance.

  Returns:
    Single-line human-readable installation guidance string.
  """
  spec = OPTIONAL_TOOL_SPECS.get(tool_name)
  plat = (platform_name or sys.platform or "").lower()
  is_macos = plat.startswith("darwin")

  if spec is None:
    return f"Install {tool_name} and ensure it is on PATH or in .venv/bin."

  if spec.pip_package:
    if is_macos and spec.brew_formula:
      default_cmd = (
          f"brew install {spec.brew_formula} (or pipx install "
          f"{spec.pip_package} / uv tool install {spec.pip_package})"
      )
    else:
      default_cmd = (
          f"pipx install {spec.pip_package} or uv tool install "
          f"{spec.pip_package}"
      )
    venv_cmd = (
        f"python3 -m venv .venv && .venv/bin/pip install --upgrade "
        f"{spec.pip_package}"
    )
    if is_makeflow_checkout:
      return (
          f"default: {default_cmd} | local venv: {venv_cmd} "
          "(or run make setup-venv in this Makeflow checkout)"
      )
    return f"default: {default_cmd} | local venv: {venv_cmd}"

  if is_macos and spec.brew_formula:
    return f"default: brew install {spec.brew_formula}"
  if spec.apt_package and spec.brew_formula:
    return (
        f"default: apt install {spec.apt_package} or "
        f"brew install {spec.brew_formula}"
    )
  if spec.apt_package:
    return f"default: apt install {spec.apt_package}"
  return f"Install {spec.name} via your OS package manager."


def build_optional_tools_warning(
    *,
    workspace_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    platform_name: Optional[str] = None,
) -> Optional[str]:
  """Builds a concise SessionStart warning when optional static tools are missing.

  Returns ``None`` (zero noise) whenever every relevant optional tool is already
  available in ``.venv/bin`` or ``PATH``.

  Args:
    workspace_root: Optional active workspace root directory.
    env: Optional environment mapping overriding ``os.environ``.
    platform_name: Optional ``sys.platform`` override for deterministic testing.

  Returns:
    Formatted single-block warning string naming missing tools, skipped checks
    or prose-scar fallbacks, and both platform-default and local ``.venv``
    install commands, or ``None`` when all relevant tools are installed.
  """
  statuses = detect_optional_tools(workspace_root=workspace_root, env=env)
  missing = [status for status in statuses if not status.available]
  if not missing:
    return None

  checkout = is_makeflow_checkout(workspace_root)
  parts: List[str] = []
  for status in missing:
    spec = status.spec
    install_cmd = format_tool_install_instructions(
        spec.name,
        platform_name=platform_name,
        is_makeflow_checkout=checkout,
    )
    parts.append(f"{spec.name} ({spec.fallback_note}; install: {install_cmd})")

  names = ", ".join(status.spec.name for status in missing)
  return f"Optional static-analysis tools missing ({names}): " + " | ".join(parts) + "."

"""Non-destructive OpenCode installer and uninstaller for Makeflow (GH-480, SCAR-ARCH-0005).

Stages Makeflow's runtime tree using content-only stream copies (SCAR-SYS-0005),
installs OpenCode plugin, skill, rules, and subagent files, and merges or
removes Makeflow entries in ``opencode.json`` without disturbing user settings
or user-wide SQLite scar databases.
"""

from dataclasses import dataclass
import json
import os
import shutil
from typing import Any, Dict, List, Optional, Sequence, Tuple

from lib.active_state import atomic_write_text
from lib.base_script import BaseScript, SilentArgumentParser
from lib.config.agent_paths import safe_abspath
from lib.config.defaults import PLUGIN_ROOT

OPENCODE_SCHEMA_URL = "https://opencode.ai/config.json"

RUNTIME_ALLOWLIST: Tuple[str, ...] = (
    "plugin.json",
    "hooks.json",
    "mcp_config.json",
    "default_config.json",
    "LICENSE",
    "README.md",
    "assets",
    "agents",
    "lib",
    "mcp",
    "packs",
    "rules",
    "skills",
    "scripts",
)

OPENCODE_AGENT_FILES: Tuple[str, ...] = (
    "archaeology-worker.md",
    "tdd-worker.md",
    "adversarial-critic.md",
    "triage-worker.md",
)

OPENCODE_GATED_BASH_PERMISSIONS: Dict[str, str] = {
    "git commit*": "ask",
    "git push*": "ask",
    "git rebase*": "ask",
    "gh pr merge*": "ask",
    "glab mr merge*": "ask",
    "glab mr accept*": "ask",
}

_EXCLUDED_DIR_NAMES = frozenset({"__pycache__"})
_EXCLUDED_FILE_SUFFIXES = (".pyc", ".pyo", ".pyd", "$py.class")
_EXCLUDED_FILE_NAMES = frozenset({".DS_Store"})


@dataclass(frozen=True)
class OpenCodeInstallPaths:
  """Immutable value object describing all Makeflow OpenCode install destinations.

  Attributes:
    scope: Installation scope, either ``"global"`` or ``"project"``.
    config_dir: OpenCode configuration root (``~/.config/opencode`` or ``<project>/.opencode``).
    opencode_json_path: Path to ``opencode.json`` updated during install or uninstall.
    plugins_dir: Directory hosting auto-loaded OpenCode plugins.
    plugin_file_path: Destination path for ``makeflow.js``.
    skills_dir: Directory hosting OpenCode skills.
    skill_dir: Destination directory for the ``makeflow`` skill tree.
    agents_dir: Directory hosting OpenCode custom subagent Markdown files.
    plugin_data_dir: Persistent Makeflow plugin data directory for OpenCode.
    runtime_dir: Staged Makeflow runtime tree invoked by MCP and plugin hooks.
    rules_file_path: Installed OpenCode-specific Makeflow ``AGENTS.md`` rules file.
  """

  scope: str
  config_dir: str
  opencode_json_path: str
  plugins_dir: str
  plugin_file_path: str
  skills_dir: str
  skill_dir: str
  agents_dir: str
  plugin_data_dir: str
  runtime_dir: str
  rules_file_path: str


def resolve_opencode_install_paths(
    *,
    home_dir: Optional[str] = None,
    project_dir: Optional[str] = None,
) -> OpenCodeInstallPaths:
  """Computes canonical OpenCode destination paths with zero filesystem I/O.

  Args:
    home_dir: Optional home directory override for global installation.
    project_dir: Optional repository root for project-local installation.

  Returns:
    Frozen ``OpenCodeInstallPaths`` value object for the selected scope.
  """
  if project_dir is not None and str(project_dir).strip():
    proj_abs = safe_abspath(os.path.expanduser(str(project_dir).strip()))
    config_dir = os.path.join(proj_abs, ".opencode")
    opencode_json_path = os.path.join(proj_abs, "opencode.json")
    scope = "project"
  else:
    raw_home = home_dir if home_dir is not None else os.path.expanduser("~")
    home_abs = safe_abspath(os.path.expanduser(raw_home))
    config_dir = os.path.join(home_abs, ".config", "opencode")
    opencode_json_path = os.path.join(config_dir, "opencode.json")
    scope = "global"

  plugin_data_dir = os.path.join(config_dir, "plugin_data", "makeflow")
  return OpenCodeInstallPaths(
      scope=scope,
      config_dir=config_dir,
      opencode_json_path=opencode_json_path,
      plugins_dir=os.path.join(config_dir, "plugins"),
      plugin_file_path=os.path.join(config_dir, "plugins", "makeflow.js"),
      skills_dir=os.path.join(config_dir, "skills"),
      skill_dir=os.path.join(config_dir, "skills", "makeflow"),
      agents_dir=os.path.join(config_dir, "agents"),
      plugin_data_dir=plugin_data_dir,
      runtime_dir=os.path.join(plugin_data_dir, "runtime"),
      rules_file_path=os.path.join(plugin_data_dir, "AGENTS.md"),
  )


def _should_skip_file(filename: str) -> bool:
  """Returns True when a filename is bytecode or OS metadata excluded from staging."""
  return filename in _EXCLUDED_FILE_NAMES or filename.endswith(
      _EXCLUDED_FILE_SUFFIXES
  )


def _copy_file_stream(src_file: str, dst_file: str) -> None:
  """Copies file bytes safely using shutil.copyfile without copystat (SCAR-SYS-0005)."""
  os.makedirs(os.path.dirname(dst_file), exist_ok=True)
  shutil.copyfile(src_file, dst_file)


def _copy_tree_stream(src_dir: str, dst_dir: str) -> None:
  """Recursively copies a directory tree using content-only shutil.copyfile."""
  for current_root, dirs, files in os.walk(src_dir, followlinks=False):
    dirs[:] = sorted(d for d in dirs if d not in _EXCLUDED_DIR_NAMES)
    rel_dir = os.path.relpath(current_root, src_dir)
    target_root = (
        dst_dir if rel_dir == "." else os.path.join(dst_dir, rel_dir)
    )
    os.makedirs(target_root, exist_ok=True)
    for fname in sorted(files):
      if _should_skip_file(fname):
        continue
      _copy_file_stream(
          os.path.join(current_root, fname),
          os.path.join(target_root, fname),
      )


def _remove_path_safely(path: str) -> None:
  """Removes a file, symlink, or directory tree without following symlinks."""
  if not os.path.lexists(path):
    return
  if os.path.islink(path) or not os.path.isdir(path):
    os.unlink(path)
  else:
    shutil.rmtree(path)


def _stage_runtime_tree(source_root: str, runtime_dir: str) -> None:
  """Stages the 13-entry Makeflow runtime allowlist into runtime_dir cleanly."""
  _remove_path_safely(runtime_dir)
  os.makedirs(runtime_dir, exist_ok=True)
  for entry in RUNTIME_ALLOWLIST:
    src = os.path.join(source_root, entry)
    dst = os.path.join(runtime_dir, entry)
    if os.path.isdir(src):
      _copy_tree_stream(src, dst)
    elif os.path.isfile(src):
      _copy_file_stream(src, dst)


def merge_opencode_config(
    existing: Optional[Dict[str, Any]],
    paths: OpenCodeInstallPaths,
    python_bin: str = "python3",
) -> Dict[str, Any]:
  """Merges Makeflow MCP, instructions, and bash permissions into opencode.json.

  Preserves all existing user settings, third-party MCP servers, instructions,
  and custom permissions while remaining idempotent across repeated installs.

  Args:
    existing: Existing parsed ``opencode.json`` dictionary, or None.
    paths: Target ``OpenCodeInstallPaths`` value object.
    python_bin: Python executable recorded in the MCP ``command`` array.

  Returns:
    New merged configuration dictionary ready for JSON serialization.
  """
  merged: Dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
  merged.setdefault("$schema", OPENCODE_SCHEMA_URL)

  raw_instructions = merged.get("instructions")
  instructions: List[str] = (
      [str(item) for item in raw_instructions if isinstance(item, str)]
      if isinstance(raw_instructions, list)
      else []
  )
  if paths.rules_file_path not in instructions:
    instructions.append(paths.rules_file_path)
  merged["instructions"] = instructions

  raw_mcp = merged.get("mcp")
  mcp_map: Dict[str, Any] = dict(raw_mcp) if isinstance(raw_mcp, dict) else {}
  mcp_map["makeflow"] = {
      "type": "local",
      "command": [
          python_bin,
          os.path.join(paths.runtime_dir, "mcp", "server.py"),
      ],
      "environment": {
          "MAKEFLOW_AGENT": "opencode",
      },
      "enabled": True,
  }
  merged["mcp"] = mcp_map

  raw_perm = merged.get("permission")
  if raw_perm is None:
    merged["permission"] = {"bash": dict(OPENCODE_GATED_BASH_PERMISSIONS)}
  elif isinstance(raw_perm, dict):
    perm_map: Dict[str, Any] = dict(raw_perm)
    raw_bash = perm_map.get("bash")
    if isinstance(raw_bash, dict):
      bash_perm: Dict[str, Any] = dict(raw_bash)
      for pattern, rule in OPENCODE_GATED_BASH_PERMISSIONS.items():
        bash_perm.setdefault(pattern, rule)
      perm_map["bash"] = bash_perm
    elif raw_bash is None:
      perm_map["bash"] = dict(OPENCODE_GATED_BASH_PERMISSIONS)
    merged["permission"] = perm_map

  return merged


def remove_makeflow_from_opencode_config(
    existing: Optional[Dict[str, Any]],
    paths: OpenCodeInstallPaths,
) -> Dict[str, Any]:
  """Removes Makeflow-managed entries from opencode.json while keeping user keys.

  Args:
    existing: Existing parsed ``opencode.json`` dictionary, or None.
    paths: Target ``OpenCodeInstallPaths`` value object.

  Returns:
    Updated configuration dictionary with Makeflow entries removed.
  """
  updated: Dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}

  raw_mcp = updated.get("mcp")
  if isinstance(raw_mcp, dict) and "makeflow" in raw_mcp:
    mcp_map = {k: v for k, v in raw_mcp.items() if k != "makeflow"}
    if mcp_map:
      updated["mcp"] = mcp_map
    else:
      updated.pop("mcp", None)

  raw_instructions = updated.get("instructions")
  if isinstance(raw_instructions, list):
    kept = [
        item for item in raw_instructions if item != paths.rules_file_path
    ]
    if kept:
      updated["instructions"] = kept
    else:
      updated.pop("instructions", None)

  raw_perm = updated.get("permission")
  if isinstance(raw_perm, dict):
    perm_map = dict(raw_perm)
    raw_bash = perm_map.get("bash")
    if isinstance(raw_bash, dict):
      bash_map = {
          k: v
          for k, v in raw_bash.items()
          if not (
              k in OPENCODE_GATED_BASH_PERMISSIONS
              and v == OPENCODE_GATED_BASH_PERMISSIONS[k]
          )
      }
      if bash_map:
        perm_map["bash"] = bash_map
      else:
        perm_map.pop("bash", None)
    if perm_map:
      updated["permission"] = perm_map
    else:
      updated.pop("permission", None)

  return updated


def _load_json_dict(path: str) -> Dict[str, Any]:
  """Reads a JSON object from disk, returning an empty dict if absent."""
  if not os.path.isfile(path):
    return {}
  with open(path, "r", encoding="utf-8") as handle:
    parsed = json.load(handle)
  if not isinstance(parsed, dict):
    raise ValueError(f"Expected JSON object in {path}.")
  return parsed


def install_opencode(
    source_root: str = PLUGIN_ROOT,
    *,
    home_dir: Optional[str] = None,
    project_dir: Optional[str] = None,
    python_bin: str = "python3",
    dry_run: bool = False,
) -> Dict[str, Any]:
  """Installs Makeflow runtime, plugin, skill, rules, agents, and MCP config for OpenCode.

  Args:
    source_root: Makeflow repository root containing ``adapters/opencode/`` and runtime paths.
    home_dir: Optional home directory override for global installation.
    project_dir: Optional repository root for project-local installation.
    python_bin: Python interpreter command written into ``opencode.json``.
    dry_run: When True, validates source files and returns planned paths without writing.

  Returns:
    Summary dictionary with ``scope``, ``dryRun``, and installed destination paths.

  Raises:
    FileNotFoundError: If required source adapter files are missing under ``source_root``.
  """
  src_abs = safe_abspath(source_root)
  adapter_root = os.path.join(src_abs, "adapters", "opencode")
  plugin_src = os.path.join(adapter_root, "plugins", "makeflow.js")
  rules_src = os.path.join(adapter_root, "AGENTS.md")
  skill_src = os.path.join(src_abs, "skills", "makeflow")
  agents_src_dir = os.path.join(adapter_root, "agents")

  for required in (plugin_src, rules_src, os.path.join(skill_src, "SKILL.md")):
    if not os.path.isfile(required):
      raise FileNotFoundError(f"Missing OpenCode adapter asset: {required}")
  for agent_name in OPENCODE_AGENT_FILES:
    agent_src = os.path.join(agents_src_dir, agent_name)
    if not os.path.isfile(agent_src):
      raise FileNotFoundError(f"Missing OpenCode subagent asset: {agent_src}")

  paths = resolve_opencode_install_paths(
      home_dir=home_dir, project_dir=project_dir
  )
  summary: Dict[str, Any] = {
      "scope": paths.scope,
      "dryRun": bool(dry_run),
      "configDir": paths.config_dir,
      "opencodeJsonPath": paths.opencode_json_path,
      "pluginFilePath": paths.plugin_file_path,
      "skillDir": paths.skill_dir,
      "agentsDir": paths.agents_dir,
      "runtimeDir": paths.runtime_dir,
      "rulesFilePath": paths.rules_file_path,
  }
  if dry_run:
    return summary

  existing_cfg = _load_json_dict(paths.opencode_json_path)
  merged_cfg = merge_opencode_config(
      existing_cfg, paths, python_bin=python_bin
  )

  _stage_runtime_tree(src_abs, paths.runtime_dir)
  _copy_file_stream(plugin_src, paths.plugin_file_path)
  _copy_file_stream(rules_src, paths.rules_file_path)

  _remove_path_safely(paths.skill_dir)
  _copy_tree_stream(skill_src, paths.skill_dir)

  os.makedirs(paths.agents_dir, exist_ok=True)
  for agent_name in OPENCODE_AGENT_FILES:
    _copy_file_stream(
        os.path.join(agents_src_dir, agent_name),
        os.path.join(paths.agents_dir, agent_name),
    )

  os.makedirs(os.path.dirname(paths.opencode_json_path), exist_ok=True)
  atomic_write_text(
      paths.opencode_json_path,
      json.dumps(merged_cfg, indent=2) + "\n",
      prefix=".tmp_opencode_json_",
      suffix=".json",
  )
  return summary


def uninstall_opencode(
    *,
    home_dir: Optional[str] = None,
    project_dir: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
  """Removes Makeflow OpenCode assets while preserving user settings and scar databases.

  Args:
    home_dir: Optional home directory override for global uninstall.
    project_dir: Optional repository root for project-local uninstall.
    dry_run: When True, reports target paths without modifying disk.

  Returns:
    Summary dictionary listing removed or planned uninstall paths.
  """
  paths = resolve_opencode_install_paths(
      home_dir=home_dir, project_dir=project_dir
  )
  summary: Dict[str, Any] = {
      "scope": paths.scope,
      "dryRun": bool(dry_run),
      "opencodeJsonPath": paths.opencode_json_path,
      "pluginFilePath": paths.plugin_file_path,
      "skillDir": paths.skill_dir,
      "runtimeDir": paths.runtime_dir,
      "rulesFilePath": paths.rules_file_path,
  }
  if dry_run:
    return summary

  updated_cfg: Optional[Dict[str, Any]] = None
  if os.path.isfile(paths.opencode_json_path):
    existing_cfg = _load_json_dict(paths.opencode_json_path)
    updated_cfg = remove_makeflow_from_opencode_config(existing_cfg, paths)

  for file_path in (paths.plugin_file_path, paths.rules_file_path):
    if os.path.lexists(file_path):
      os.unlink(file_path)

  for agent_name in OPENCODE_AGENT_FILES:
    agent_path = os.path.join(paths.agents_dir, agent_name)
    if os.path.lexists(agent_path):
      os.unlink(agent_path)

  for dir_path in (paths.skill_dir, paths.runtime_dir):
    _remove_path_safely(dir_path)

  if updated_cfg is not None:
    atomic_write_text(
        paths.opencode_json_path,
        json.dumps(updated_cfg, indent=2) + "\n",
        prefix=".tmp_opencode_json_",
        suffix=".json",
    )

  return summary


class InstallOpenCodeScript(BaseScript):
  """CLI runner for installing or uninstalling Makeflow in OpenCode (SCAR-ARCH-0005)."""

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses OpenCode installer CLI arguments.

    Args:
      args: Optional list of CLI argument strings.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="install_opencode.py",
        description="Install or uninstall Makeflow native support for OpenCode.",
    )
    parser.add_argument(
        "action",
        nargs="?",
        choices=("install", "uninstall"),
        default="install",
        help="Action to perform: install (default) or uninstall.",
    )
    parser.add_argument(
        "--source-root",
        default=PLUGIN_ROOT,
        help="Makeflow repository root containing adapters/opencode/.",
    )
    parser.add_argument(
        "--home-dir",
        default=None,
        help="Optional home directory override for global scope.",
    )
    parser.add_argument(
        "--project",
        default=None,
        help="Optional project repository root for project-local installation.",
    )
    parser.add_argument(
        "--python",
        dest="python_bin",
        default="python3",
        help="Python executable written into opencode.json MCP config.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview planned changes without writing files.",
    )
    self.parsed = parser.parse_args(self.raw_args)

  def run(self) -> int:
    """Executes OpenCode install or uninstall and writes a concise summary.

    Returns:
      Zero on success, or non-zero on error.
    """
    if self.parsed.action == "uninstall":
      result = uninstall_opencode(
          home_dir=self.parsed.home_dir,
          project_dir=self.parsed.project,
          dry_run=self.parsed.dry_run,
      )
      verb = "Dry run uninstall" if result["dryRun"] else "Uninstalled"
    else:
      result = install_opencode(
          source_root=self.parsed.source_root,
          home_dir=self.parsed.home_dir,
          project_dir=self.parsed.project,
          python_bin=self.parsed.python_bin,
          dry_run=self.parsed.dry_run,
      )
      verb = "Dry run install" if result["dryRun"] else "Installed"
    self.stdout.write(
        f"{verb} Makeflow for OpenCode ({result['scope']}): "
        f"{result['opencodeJsonPath']}\n"
    )
    return 0


def main(args: Optional[Sequence[str]] = None) -> int:
  """Executes ``InstallOpenCodeScript`` with explicit or default arguments.

  Args:
    args: Optional CLI argument sequence.

  Returns:
    Process exit code integer.
  """
  return InstallOpenCodeScript().execute(
      args=None if args is None else list(args)
  )

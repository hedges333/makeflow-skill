"""Bounded system Semgrep rule library discovery and atomic config persistence (GH-528, SCAR-ARCH-0005).

Probes standard Semgrep CLI cache directories, XDG paths, environment variables,
common local rule-pack checkouts, system shared directories, and workspace rule
folders without network calls. Writes user-selected paths atomically into
project-local ``.workflow/config.json`` or user-global
``<agent_plugin_data>/config.json``.
"""

import argparse
from dataclasses import dataclass
import json
import os
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from lib.base_script import BaseScript, SilentArgumentParser
from lib.config.agent_paths import AgentPathRegistry, PathContext, safe_abspath, safe_getcwd
from lib.config.loader import WorkflowConfigLoader
from lib.config.normalizers import _union_path_lists, expand_user_path
from lib.config.paths import expand_semgrep_rule_path
from lib.guards.semgrep_guard import resolve_default_rule_tiers
from lib.guards.semgrep_rules import (
    DEFAULT_RULES_DIR,
    EXTERNAL_LANGUAGE_DIR_ALIASES,
    EXTERNAL_NON_RULE_DIRS,
    extract_rule_file_languages,
)

_SYSTEM_SEMGREP_DIRS: Tuple[str, ...] = (
    "/usr/local/share/semgrep",
    "/usr/share/semgrep",
    "/opt/semgrep",
    "/opt/homebrew/share/semgrep",
    "/etc/semgrep",
)

_COMMON_DEV_PARENT_DIRS: Tuple[str, ...] = (
    "dev",
    "src",
    "code",
    "projects",
    "repos",
    "workspace",
    "Security",
    "security",
    "tools",
    "rules",
)

_KNOWN_PACK_DIR_NAMES = frozenset({
    "semgrep-rules",
    "semgrep_rules",
    "sast-rules",
    "trailofbits-semgrep-rules",
    "semgrep-pro-rules",
})

_NON_RULE_SKIP_DIRS = EXTERNAL_NON_RULE_DIRS
_MAX_INSPECT_FILES = 500
_MAKEFLOW_PATH_TOKENS: Tuple[str, ...] = (
    "{workspace}",
    "{agent_data}",
    "{plugin_root}",
)


@dataclass(frozen=True)
class DiscoveredSemgrepLibrary:
  """Immutable descriptor for one locally discovered Semgrep rule library.

  Attributes:
    path: Normalized absolute path to the discovered directory or rule file.
    source: Discovery source category (``semgrep-cache``, ``home``, ``env``,
      ``system``, ``workspace``, or ``custom``).
    layout: Detected rule layout (``language-partitioned``, ``gitlab-sast``,
      ``flat-rules``, ``cached-bundle``, or ``single-file``).
    rule_count: Count of verified Semgrep rule YAML files inspected (capped at
      inspection bound).
    languages: Sorted tuple of detected canonical language identifiers.
    already_configured: True when this path is already listed in cascaded
      ``semgrep.extraRuleDirs``.
  """

  path: str
  source: str
  layout: str
  rule_count: int
  languages: Tuple[str, ...] = ()
  already_configured: bool = False

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this discovered library entry to a JSON-ready dictionary.

    Returns:
      Dictionary containing path, source, layout, rule_count, languages, and
      already_configured.
    """
    return {
        "path": self.path,
        "source": self.source,
        "layout": self.layout,
        "rule_count": self.rule_count,
        "languages": list(self.languages),
        "already_configured": self.already_configured,
    }


def _inspect_rule_file(abs_file: str) -> Optional[Tuple[str, ...]]:
  """Returns canonical languages tuple if ``abs_file`` is a valid Semgrep rule file."""
  raw_langs = extract_rule_file_languages(abs_file)
  if raw_langs is None:
    return None
  return tuple(
      sorted({EXTERNAL_LANGUAGE_DIR_ALIASES.get(tok, tok) for tok in raw_langs})
  )


def _is_pack_dir_name(name: str) -> bool:
  """Returns True when a directory basename matches a standard Semgrep pack name."""
  lowered = name.lower()
  if lowered in _KNOWN_PACK_DIR_NAMES:
    return True
  return (
      lowered.startswith("semgrep-rules-")
      or lowered.endswith("-semgrep-rules")
      or lowered.endswith("_semgrep_rules")
  )


def _classify_and_inspect_candidate(
    candidate_path: str,
    source: str,
    configured_real_paths: Set[str],
) -> Optional[DiscoveredSemgrepLibrary]:
  """Validates a candidate file or directory and extracts layout, count, and languages."""
  abs_path = os.path.abspath(candidate_path)
  if not os.path.exists(abs_path):
    return None
  real_path = os.path.realpath(abs_path)
  already_configured = real_path in configured_real_paths

  if os.path.isfile(abs_path):
    if not abs_path.lower().endswith((".yaml", ".yml")):
      return None
    langs = _inspect_rule_file(abs_path)
    if langs is None:
      return None
    return DiscoveredSemgrepLibrary(
        path=abs_path,
        source=source,
        layout="single-file",
        rule_count=1,
        languages=langs,
        already_configured=already_configured,
    )

  if not os.path.isdir(abs_path):
    return None

  try:
    top_entries = sorted(os.listdir(abs_path))
  except OSError:
    return None

  top_subdirs = {
      name.lower()
      for name in top_entries
      if os.path.isdir(os.path.join(abs_path, name))
      and not os.path.islink(os.path.join(abs_path, name))
  }
  lang_subdirs = [
      EXTERNAL_LANGUAGE_DIR_ALIASES[d]
      for d in sorted(top_subdirs)
      if d in EXTERNAL_LANGUAGE_DIR_ALIASES
  ]

  is_gitlab = False
  rules_subdir = os.path.join(abs_path, "rules")
  if os.path.isdir(rules_subdir) and ("mappings" in top_subdirs or os.path.isdir(os.path.join(rules_subdir, "mitl")) or os.path.isdir(os.path.join(rules_subdir, "lgpl"))):
    is_gitlab = True

  rule_count = 0
  detected_langs: Set[str] = set()
  inspected = 0

  for cur_root, dirs, files in os.walk(abs_path, followlinks=False):
    dirs[:] = sorted(
        d
        for d in dirs
        if d not in _NON_RULE_SKIP_DIRS
        and d.lower() not in _NON_RULE_SKIP_DIRS
        and not os.path.islink(os.path.join(cur_root, d))
    )
    for fname in sorted(files):
      if not fname.lower().endswith((".yaml", ".yml")):
        continue
      inspected += 1
      if inspected > _MAX_INSPECT_FILES:
        break
      fpath = os.path.join(cur_root, fname)
      file_langs = _inspect_rule_file(fpath)
      if file_langs is not None:
        rule_count += 1
        detected_langs.update(file_langs)
    if inspected > _MAX_INSPECT_FILES:
      break

  if rule_count == 0:
    return None

  if source == "semgrep-cache":
    layout = "cached-bundle"
  elif is_gitlab:
    layout = "gitlab-sast"
  elif lang_subdirs:
    layout = "language-partitioned"
    detected_langs.update(lang_subdirs)
  else:
    layout = "flat-rules"

  return DiscoveredSemgrepLibrary(
      path=abs_path,
      source=source,
      layout=layout,
      rule_count=rule_count,
      languages=tuple(sorted(detected_langs)),
      already_configured=already_configured,
  )


def discover_semgrep_libraries(
    workspace_dir: Optional[str] = None,
    *,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    search_roots: Optional[Sequence[str]] = None,
    include_system_paths: bool = True,
) -> Tuple[DiscoveredSemgrepLibrary, ...]:
  """Searches standard local locations for available Semgrep rule libraries.

  Probes ``~/.semgrep/cache``, ``~/.semgrep/rules``, XDG Semgrep directories,
  ``SEMGREP_RULES_DIR`` / ``SEMGREP_RULES_PATH``, common home developer
  checkouts (shallow depth), optional system shared directories, and workspace
  ``.semgrep`` / ``semgrep-rules`` paths. Excludes Makeflow's auto-discovered
  default tiers (``.workflow/rules``, ``<agent_plugin_data>/rules``, and
  bundled Tier 1 rules) so users are only offered additive libraries.

  Args:
    workspace_dir: Optional active repository root directory.
    agent: Optional active agent name override for config and tier lookups.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional plugin root override for bundled tier exclusion.
    env: Optional environment mapping overriding ``os.environ``.
    search_roots: Optional extra root directories to probe for rule packs.
    include_system_paths: When True, also probe OS shared directories such as
      ``/usr/local/share/semgrep``.

  Returns:
    Deterministic tuple of ``DiscoveredSemgrepLibrary`` instances.
  """
  source_env = os.environ if env is None else env
  raw_home = (
      home_dir
      if home_dir is not None
      else (source_env.get("HOME") or os.path.expanduser("~"))
  )
  abs_home = safe_abspath(os.path.expanduser(raw_home))
  abs_ws = (
      safe_abspath(expand_user_path(workspace_dir, home_dir=abs_home))
      if workspace_dir
      else None
  )

  # Exclude Makeflow auto-discovered default tiers so they are not duplicated in extraRuleDirs.
  eff_rules_dir = (
      os.path.join(
          safe_abspath(expand_user_path(plugin_root, home_dir=abs_home)),
          "skills",
          "makeflow",
          "data",
          "rules",
      )
      if plugin_root
      else DEFAULT_RULES_DIR
  )
  auto_tier_reals: Set[str] = {
      os.path.realpath(p)
      for p in resolve_default_rule_tiers(
          repo_root=abs_ws,
          agent=agent,
          home_dir=abs_home,
          rules_dir=eff_rules_dir,
      )
  }

  # Resolve currently configured extraRuleDirs to flag already_configured=True.
  ctx = PathContext(
      workspace_dir=abs_ws if abs_ws is not None else "",
      agent=agent,
      home_dir=abs_home,
      plugin_root=plugin_root,
  )
  resolved_cfg = WorkflowConfigLoader(context=ctx, env=source_env).resolve_workflow_config()
  raw_configured = (resolved_cfg.get("semgrep") or {}).get("extraRuleDirs") or []
  configured_reals: Set[str] = set()
  for entry in raw_configured:
    expanded = expand_semgrep_rule_path(entry, context=ctx)
    if expanded:
      configured_reals.add(os.path.realpath(expanded))

  candidates: List[Tuple[str, str]] = []

  # 1. Semgrep CLI cache and XDG directories.
  candidates.append((os.path.join(abs_home, ".semgrep", "cache"), "semgrep-cache"))
  candidates.append((os.path.join(abs_home, ".semgrep", "rules"), "home"))
  xdg_cache = source_env.get("XDG_CACHE_HOME") or os.path.join(abs_home, ".cache")
  xdg_config = source_env.get("XDG_CONFIG_HOME") or os.path.join(abs_home, ".config")
  xdg_data = source_env.get("XDG_DATA_HOME") or os.path.join(
      abs_home, ".local", "share"
  )
  candidates.append((os.path.join(xdg_cache, "semgrep"), "semgrep-cache"))
  candidates.append((os.path.join(xdg_config, "semgrep"), "home"))
  candidates.append((os.path.join(xdg_data, "semgrep"), "home"))

  # 2. Environment-pointed Semgrep rule directories.
  for env_key in ("SEMGREP_RULES_DIR", "SEMGREP_RULES_PATH"):
    raw_val = source_env.get(env_key, "")
    for part in raw_val.split(os.pathsep):
      cleaned = part.strip()
      if cleaned:
        candidates.append((expand_user_path(cleaned, home_dir=abs_home), "env"))

  # 3. Direct and shallow-depth known Semgrep pack directories under HOME.
  for pack_name in sorted(_KNOWN_PACK_DIR_NAMES):
    candidates.append((os.path.join(abs_home, pack_name), "home"))
  for parent_name in _COMMON_DEV_PARENT_DIRS:
    parent_path = os.path.join(abs_home, parent_name)
    if not os.path.isdir(parent_path) or os.path.islink(parent_path):
      continue
    try:
      child_names = sorted(os.listdir(parent_path))
    except OSError:
      continue
    for child in child_names:
      if _is_pack_dir_name(child):
        candidates.append((os.path.join(parent_path, child), "home"))

  # 4. System shared directories.
  if include_system_paths:
    for sys_dir in _SYSTEM_SEMGREP_DIRS:
      candidates.append((sys_dir, "system"))

  # 5. Workspace-local non-default rule locations.
  if abs_ws:
    for ws_rel in (".semgrep", ".semgrep.yml", ".semgrep.yaml", "semgrep-rules"):
      candidates.append((os.path.join(abs_ws, ws_rel), "workspace"))

  # 6. Caller-supplied extra search roots.
  for root_entry in search_roots or ():
    abs_root = safe_abspath(expand_user_path(root_entry, home_dir=abs_home))
    candidates.append((abs_root, "custom"))
    if os.path.isdir(abs_root) and not os.path.islink(abs_root):
      try:
        for child in sorted(os.listdir(abs_root)):
          if _is_pack_dir_name(child):
            candidates.append((os.path.join(abs_root, child), "custom"))
      except OSError:
        pass

  discovered: List[DiscoveredSemgrepLibrary] = []
  seen_reals: Set[str] = set()

  for cand_path, source_kind in candidates:
    if not cand_path or not os.path.exists(cand_path):
      continue
    real_key = os.path.realpath(cand_path)
    if real_key in seen_reals or real_key in auto_tier_reals:
      continue
    seen_reals.add(real_key)
    lib_info = _classify_and_inspect_candidate(
        cand_path,
        source_kind,
        configured_reals,
    )
    if lib_info is not None:
      discovered.append(lib_info)

  return tuple(discovered)


def _write_semgrep_rule_dirs_to_file(
    config_path: str,
    rule_dirs: Sequence[str],
    *,
    home_dir: Optional[str] = None,
) -> str:
  """Atomically merges ``rule_dirs`` into ``semgrep.extraRuleDirs`` in one JSON config file."""
  abs_cfg = os.path.abspath(expand_user_path(config_path, home_dir=home_dir))
  data: Dict[str, Any] = {}
  if os.path.isfile(abs_cfg):
    with open(abs_cfg, "r", encoding="utf-8") as fh:
      raw_content = fh.read().strip()
    if raw_content:
      loaded = json.loads(raw_content)
      if not isinstance(loaded, dict):
        raise ValueError(
            f"Configuration file '{abs_cfg}' must contain a JSON object."
        )
      data = loaded

  semgrep_section = data.get("semgrep")
  if not isinstance(semgrep_section, dict):
    semgrep_section = {}
    data["semgrep"] = semgrep_section
  existing_dirs = semgrep_section.get("extraRuleDirs")
  semgrep_section["extraRuleDirs"] = _union_path_lists(
      existing_dirs, list(rule_dirs), home_dir=home_dir
  )

  parent_dir = os.path.dirname(abs_cfg)
  os.makedirs(parent_dir, exist_ok=True)
  tmp_path: Optional[str] = None
  try:
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=parent_dir,
        prefix=".tmp_makeflow_semgrep_cfg_",
        suffix=".json",
        delete=False,
    ) as tmp_file:
      tmp_path = tmp_file.name
      json.dump(data, tmp_file, indent=2)
      tmp_file.write("\n")
      tmp_file.flush()
      os.fsync(tmp_file.fileno())
    os.replace(tmp_path, abs_cfg)
    tmp_path = None
  finally:
    if tmp_path is not None and os.path.exists(tmp_path):
      try:
        os.unlink(tmp_path)
      except OSError:
        pass
  return abs_cfg


def save_semgrep_rule_dirs(
    rule_dirs: Sequence[str],
    scope: str,
    workspace_dir: Optional[str] = None,
    *,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
) -> Dict[str, Any]:
  """Atomically adds Semgrep rule directories to project-local, user-global, or both configs.

  Args:
    rule_dirs: Non-empty sequence of local Semgrep rule directory or file paths.
    scope: Target configuration scope (``project-local``, ``user-global``, or
      ``both``).
    workspace_dir: Project root path (required for ``project-local`` and
      ``both`` scopes).
    agent: Optional active agent name override for user-global config lookup.
    home_dir: Optional home directory override for hermetic testing.

  Returns:
    Dictionary containing ``addedRuleDirs``, ``scope``, and ``updatedFiles``.

  Raises:
    ValueError: If ``rule_dirs`` is empty, ``scope`` is invalid, or
      ``workspace_dir`` is missing for project-local/both scope.
  """
  cleaned_dirs = _union_path_lists(list(rule_dirs or ()), home_dir=home_dir)
  if not cleaned_dirs:
    raise ValueError("At least one non-empty Semgrep rule directory path is required.")

  clean_scope = str(scope or "").strip().lower()
  if clean_scope not in ("user-global", "project-local", "both"):
    raise ValueError(
        f"Unsupported config scope '{scope}'. Expected user-global, project-local, or both."
    )
  if clean_scope in ("project-local", "both") and not (
      workspace_dir and isinstance(workspace_dir, str) and workspace_dir.strip()
  ):
    raise ValueError(
        "workspace_dir is required for project-local or both scope."
    )

  targets: List[str] = []
  if clean_scope in ("user-global", "both"):
    profile = AgentPathRegistry(home_dir=home_dir).get_profile(agent)
    targets.append(profile.global_config_path)
  if clean_scope in ("project-local", "both"):
    assert workspace_dir is not None
    ws_abs = os.path.abspath(
        expand_user_path(workspace_dir.strip(), home_dir=home_dir)
    )
    targets.append(os.path.join(ws_abs, ".workflow", "config.json"))

  updated_files = [
      _write_semgrep_rule_dirs_to_file(cfg_path, cleaned_dirs, home_dir=home_dir)
      for cfg_path in targets
  ]
  return {
      "status": "SAVED",
      "addedRuleDirs": cleaned_dirs,
      "scope": clean_scope,
      "updatedFiles": updated_files,
  }


class DiscoverSemgrepRulesScript(BaseScript):
  """CLI runner for discovering local Semgrep rule libraries and updating Makeflow config (GH-528)."""

  def __init__(self) -> None:
    """Initializes default CLI state for Semgrep library discovery and config saving."""
    super().__init__()
    self.workspace_dir: str = safe_getcwd("") or ""
    self.agent: Optional[str] = None
    self.search_roots: List[str] = []
    self.include_system_paths: bool = True
    self.add_paths: List[str] = []
    self.scope: str = "project-local"
    self.as_json: bool = False

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI arguments for discovery and config-update modes.

    Args:
      args: Optional CLI argument list. Defaults to ``sys.argv[1:]``.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="discover_semgrep_rules.py",
        description=(
            "Discover local Semgrep rule libraries on the system and optionally "
            "add selected paths to Makeflow project-local or user-global config."
        ),
        epilog=(
            "Examples:\n"
            "  python3 scripts/discover_semgrep_rules.py --json\n"
            "  python3 scripts/discover_semgrep_rules.py --add ~/semgrep-rules --scope user-global"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--workspace-dir",
        default=None,
        help="Target workspace root directory (defaults to current directory).",
    )
    parser.add_argument(
        "--agent",
        default=None,
        help="Optional Makeflow agent profile name (default: active MAKEFLOW_AGENT or gemini).",
    )
    parser.add_argument(
        "--search-root",
        action="append",
        dest="search_roots",
        default=[],
        help="Additional directory to search for Semgrep rule packs (repeatable).",
    )
    parser.add_argument(
        "--no-system-paths",
        action="store_true",
        help="Skip probing OS-wide shared directories such as /usr/local/share/semgrep.",
    )
    parser.add_argument(
        "--add",
        action="append",
        dest="add_paths",
        default=[],
        help="Add the specified Semgrep rule directory or file to semgrep.extraRuleDirs (repeatable).",
    )
    parser.add_argument(
        "--scope",
        choices=("project-local", "user-global", "both"),
        default="project-local",
        help="Configuration scope for --add (default: project-local).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit structured JSON output.",
    )
    parsed = parser.parse_args(self.raw_args)
    self.workspace_dir = safe_abspath(parsed.workspace_dir or safe_getcwd())
    self.agent = parsed.agent
    self.search_roots = list(parsed.search_roots or [])
    self.include_system_paths = not bool(parsed.no_system_paths)
    self.add_paths = list(parsed.add_paths or [])
    self.scope = parsed.scope
    self.as_json = bool(parsed.as_json)

  def run(self) -> int:
    """Executes library discovery or atomic config update.

    Returns:
      Zero on success, or ``1`` on validation error.
    """
    home_dir = os.environ.get("HOME")
    if self.add_paths:
      normalized_paths: List[str] = []
      for raw_entry in self.add_paths:
        cleaned = str(raw_entry or "").strip()
        if not cleaned:
          continue
        if any(token in cleaned for token in _MAKEFLOW_PATH_TOKENS):
          normalized_paths.append(cleaned)
        else:
          expanded = expand_user_path(cleaned, home_dir=home_dir)
          normalized_paths.append(
              safe_abspath(expanded, base_dir=self.workspace_dir)
          )
      try:
        saved = save_semgrep_rule_dirs(
            normalized_paths,
            scope=self.scope,
            workspace_dir=self.workspace_dir,
            agent=self.agent,
            home_dir=home_dir,
        )
      except ValueError as exc:
        self.stderr.write(f"Error: {exc}\n")
        return 1
      if self.as_json:
        self.stdout.write(json.dumps(saved, indent=2) + "\n")
      else:
        files_str = ", ".join(saved["updatedFiles"])
        self.stdout.write(
            f"Saved {len(saved['addedRuleDirs'])} Semgrep rule path(s) to {files_str}.\n"
        )
      return 0

    libraries = discover_semgrep_libraries(
        workspace_dir=self.workspace_dir,
        agent=self.agent,
        home_dir=home_dir,
        search_roots=self.search_roots,
        include_system_paths=self.include_system_paths,
    )
    profile = AgentPathRegistry(home_dir=home_dir).get_profile(self.agent)
    payload = {
        "workspaceDir": self.workspace_dir,
        "projectConfigPath": os.path.join(
            self.workspace_dir, ".workflow", "config.json"
        ),
        "userGlobalConfigPath": profile.global_config_path,
        "libraries": [lib.to_dict() for lib in libraries],
    }
    if self.as_json:
      self.stdout.write(json.dumps(payload, indent=2) + "\n")
      return 0

    if not libraries:
      self.stdout.write("No local Semgrep rule libraries were discovered.\n")
      return 0

    self.stdout.write(f"Discovered {len(libraries)} Semgrep rule library(ies):\n")
    for lib in libraries:
      status = "configured" if lib.already_configured else "available"
      langs = ", ".join(lib.languages) if lib.languages else "unknown"
      self.stdout.write(
          f"  - {lib.path} [{lib.source}, {lib.layout}, {lib.rule_count} file(s), "
          f"languages: {langs}, {status}]\n"
      )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
  """Executes ``DiscoverSemgrepRulesScript`` with optional CLI arguments.

  Args:
    argv: Optional sequence of CLI arguments.

  Returns:
    Process exit code returned by ``DiscoverSemgrepRulesScript.execute()``.
  """
  return DiscoverSemgrepRulesScript().execute(
      args=list(argv) if argv is not None else None
  )

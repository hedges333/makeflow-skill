"""Canonical cross-agent plugin data, configuration, and scar path registry (GH-117, GH-304, GH-480, GH-850).

Maps all eight supported Makeflow agent platforms (gemini, claude, cursor,
copilot, codex, chatgpt, opencode, grok) to immutable AgentPathProfile value
objects covering user-global JSON config files, user-wide SQLite scar
registries, telemetry stores, and user-global MCP configuration paths.
"""

from dataclasses import dataclass
import os
from typing import Any, Dict, List, Optional, Tuple, Union


def safe_getcwd(fallback: Optional[str] = None) -> Optional[str]:
  """Return the process current working directory or ``fallback`` on ``OSError``.

  Calls ``os.getcwd()`` directly so existing tests patching ``os.getcwd`` remain
  compatible. Guards against ``FileNotFoundError`` (ENOENT) and permission
  errors when a long-lived process's working directory is unlinked during a
  plugin upgrade.

  Args:
    fallback: Value returned when ``os.getcwd()`` raises ``OSError``. Defaults
      to ``None``.

  Returns:
    Current working directory path string, or ``fallback`` when unavailable.
  """
  try:
    return os.getcwd()
  except OSError:
    return fallback


def safe_abspath(
    path: Optional[Union[str, os.PathLike]],
    base_dir: Optional[Union[str, os.PathLike]] = None,
) -> str:
  """Normalize ``path`` to an absolute path without raising on a deleted CWD.

  When ``path`` is already absolute, normalizes it via ``os.path.normpath``
  without querying ``os.getcwd()``. When ``path`` is relative or empty, anchors
  it against ``base_dir`` (when supplied) or ``safe_getcwd()``; if no live base
  directory is available, returns ``os.path.normpath(path)`` (or ``""`` when
  empty) instead of raising ``FileNotFoundError``.

  Args:
    path: Filesystem path string, ``os.PathLike``, or ``None``.
    base_dir: Optional directory used to anchor relative or empty paths before
      falling back to the process working directory.

  Returns:
    Normalized absolute path string when an anchor is available, normalized
    relative path when no anchor exists, or ``""`` when ``path`` and anchors
    are empty.
  """
  raw = os.fspath(path) if path is not None else ""
  if not raw:
    if base_dir:
      return safe_abspath(base_dir)
    cwd = safe_getcwd()
    return os.path.normpath(cwd) if cwd else ""
  if os.path.isabs(raw):
    return os.path.normpath(raw)
  if base_dir:
    raw_base = os.fspath(base_dir)
    if os.path.isabs(raw_base):
      return os.path.normpath(os.path.join(raw_base, raw))
    cwd = safe_getcwd()
    if cwd:
      return os.path.normpath(os.path.join(cwd, raw_base, raw))
    return os.path.normpath(os.path.join(raw_base, raw))
  cwd = safe_getcwd()
  if cwd:
    return os.path.normpath(os.path.join(cwd, raw))
  return os.path.normpath(raw)

SUPPORTED_AGENTS: Tuple[str, ...] = (
    "gemini",
    "claude",
    "cursor",
    "copilot",
    "codex",
    "chatgpt",
    "opencode",
    "grok",
)

AGENT_ALIASES: Dict[str, str] = {
    "agy": "gemini",
    "antigravity": "gemini",
    "antigravity-cli": "gemini",
    "gemini-cli": "gemini",
    "claude-code": "claude",
    "claude_code": "claude",
    "github-copilot": "copilot",
    "github_copilot": "copilot",
    "openai-codex": "codex",
    "openai_codex": "codex",
    "gpt": "chatgpt",
    "opencode-ai": "opencode",
    "opencode_ai": "opencode",
    "grok-build": "grok",
    "grok_build": "grok",
    "xai": "grok",
}

_AGENT_PLUGIN_DATA_SEGMENTS: Dict[str, Tuple[str, ...]] = {
    "gemini": (".gemini", "antigravity-cli", "plugin_data", "makeflow"),
    "claude": (".claude", "plugin_data", "makeflow"),
    "cursor": (".cursor", "plugin_data", "makeflow"),
    "copilot": (".copilot", "plugin_data", "makeflow"),
    "codex": (".codex", "plugin_data", "makeflow"),
    "chatgpt": (".chatgpt", "plugin_data", "makeflow"),
    "opencode": (".config", "opencode", "plugin_data", "makeflow"),
    "grok": (".grok", "plugin_data", "makeflow"),
}

_AGENT_MCP_CONFIG_SEGMENTS: Dict[str, Tuple[Tuple[str, ...], ...]] = {
    "gemini": (
        (".gemini", "settings.json"),
        (".gemini", "antigravity", "mcp_config.json"),
        (".gemini", "antigravity-cli", "mcp_config.json"),
    ),
    "claude": (
        (".claude", "settings.json"),
        (".claude.json",),
    ),
    "cursor": ((".cursor", "mcp.json"),),
    "copilot": ((".copilot", "mcp-config.json"),),
    "codex": ((".codex", "config.toml"),),
    "chatgpt": ((".chatgpt", "mcp.json"),),
    "opencode": (
        (".config", "opencode", "opencode.json"),
        (".config", "opencode", "opencode.jsonc"),
    ),
    "grok": ((".grok", "config.toml"),),
}


def _expand_agent_env_path(raw_value: str, home_dir: str) -> str:
  """Expands a tilde- or relative-capable agent environment directory path."""
  cleaned = raw_value.strip()
  if cleaned == "~":
    return home_dir
  if cleaned.startswith(("~/", "~\\")):
    return safe_abspath(cleaned[2:], base_dir=home_dir)
  return safe_abspath(os.path.expanduser(cleaned), base_dir=home_dir)


def normalize_agent_name(agent: Optional[str]) -> str:
  """Normalize an agent name or alias to a canonical SUPPORTED_AGENTS key.

  Args:
    agent: Optional agent identifier or alias string. Defaults to ``gemini``
      when None or blank.

  Returns:
    Canonical lowercase agent name in ``SUPPORTED_AGENTS``.

  Raises:
    ValueError: If a non-empty agent name is not recognized.
  """
  cleaned = str(agent or "").strip().lower()
  if not cleaned:
    return "gemini"
  canonical = AGENT_ALIASES.get(cleaned, cleaned)
  if canonical not in _AGENT_PLUGIN_DATA_SEGMENTS:
    supported = ", ".join(SUPPORTED_AGENTS)
    raise ValueError(
        f"Unsupported agent '{agent}'. Expected one of: {supported}."
    )
  return canonical


@dataclass(frozen=True)
class PathContext:
  """Immutable value object bundling path-resolution boundary parameters (GH-319).

  Performs zero filesystem I/O on construction so callers can safely pass
  canonical or sentinel values (such as ``workspace_dir=""`` to disable ambient
  CWD fallback) across configuration and scar-resolution boundaries.

  Attributes:
    workspace_dir: Optional project repository root directory. Use ``""`` to
      explicitly suppress ambient CWD fallback.
    agent: Optional active agent identifier or alias override.
    home_dir: Optional home directory override for hermetic execution.
    plugin_root: Optional Makeflow plugin root directory override.
  """

  workspace_dir: Optional[str] = None
  agent: Optional[str] = None
  home_dir: Optional[str] = None
  plugin_root: Optional[str] = None


def resolve_path_context(
    context: Optional[PathContext] = None,
    *,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    package_root: Optional[str] = None,
) -> PathContext:
  """Normalize either a ``PathContext`` or legacy path kwargs at a boundary.

  Enforces type safety and mutual exclusion so boundary entrypoints share one
  consistent validation contract without duplicating argument checks.

  Args:
    context: Optional pre-built ``PathContext`` instance.
    workspace_dir: Optional legacy project root directory path.
    agent: Optional legacy active agent identifier override.
    home_dir: Optional legacy home directory override.
    plugin_root: Optional legacy Makeflow plugin root directory override.
    package_root: Optional legacy alias for ``plugin_root`` used by scar DB
      resolvers.

  Returns:
    Validated ``PathContext`` instance preserving all supplied fields,
    including the ``workspace_dir=""`` sentinel.

  Raises:
    TypeError: If ``context`` is not ``None`` and not a ``PathContext`` instance.
    ValueError: If ``context`` is combined with any non-``None`` legacy path
      keyword argument, or if both ``plugin_root`` and ``package_root`` are
      supplied.
  """
  if context is not None:
    if not isinstance(context, PathContext):
      raise TypeError(
          f"context must be a PathContext instance, got {type(context).__name__}."
      )
    conflicting = [
        name
        for name, val in (
            ("workspace_dir", workspace_dir),
            ("agent", agent),
            ("home_dir", home_dir),
            ("plugin_root", plugin_root),
            ("package_root", package_root),
        )
        if val is not None
    ]
    if conflicting:
      joined = ", ".join(conflicting)
      raise ValueError(
          f"Cannot specify both 'context' and legacy path parameter(s): {joined}."
      )
    return context

  if plugin_root is not None and package_root is not None:
    raise ValueError("Cannot specify both 'plugin_root' and 'package_root'.")

  return PathContext(
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root if plugin_root is not None else package_root,
  )


@dataclass(frozen=True)
class AgentPathProfile:
  """Immutable path profile for one Makeflow-supported agent platform.

  Attributes:
    name: Canonical agent name in ``SUPPORTED_AGENTS``.
    plugin_data_dir: Absolute path to agent-specific Makeflow plugin data root.
    global_config_path: Absolute path to user-global JSON configuration file.
    scars_db_path: Absolute path to user-wide SQLite synthetic scars registry.
    telemetry_db_path: Absolute path to user-local SQLite scar telemetry store.
    mcp_config_path: Absolute path to the agent's primary user-global MCP config file.
    mcp_config_paths: Ordered immutable tuple of all user-global MCP config files
      for the agent, starting with ``mcp_config_path``.
  """

  name: str
  plugin_data_dir: str
  global_config_path: str
  scars_db_path: str
  telemetry_db_path: str = ""
  mcp_config_path: str = ""
  mcp_config_paths: Tuple[str, ...] = ()

  def __post_init__(self) -> None:
    """Normalize mcp_config_paths into a deduplicated immutable tuple.

    Raises:
      TypeError: If ``mcp_config_paths`` is a bare ``str`` or ``bytes``.
    """
    if isinstance(self.mcp_config_paths, (str, bytes)):
      raise TypeError(
          "mcp_config_paths must be an iterable of path strings, not "
          f"{type(self.mcp_config_paths).__name__}."
      )
    raw_paths: List[str] = []
    if self.mcp_config_path:
      raw_paths.append(self.mcp_config_path)
    for path in self.mcp_config_paths:
      if path:
        raw_paths.append(path)
    deduped = tuple(dict.fromkeys(raw_paths))
    object.__setattr__(self, "mcp_config_paths", deduped)
    if not self.mcp_config_path and deduped:
      object.__setattr__(self, "mcp_config_path", deduped[0])


class AgentPathRegistry:
  """Registry resolving canonical Makeflow paths across all eight supported agents."""

  def __init__(self, home_dir: Optional[str] = None) -> None:
    """Initialize the registry anchored to a home directory.

    Args:
      home_dir: Optional home directory override. Defaults to ``os.path.expanduser("~")``.
    """
    raw_home = home_dir if home_dir is not None else os.path.expanduser("~")
    self.home_dir = safe_abspath(os.path.expanduser(raw_home))
    self._profiles: Dict[str, AgentPathProfile] = {}
    grok_home_env = os.getenv("GROK_HOME", "").strip()
    grok_plugin_data_env = os.getenv("GROK_PLUGIN_DATA", "").strip()
    for agent_name in SUPPORTED_AGENTS:
      if agent_name == "grok":
        grok_home = (
            _expand_agent_env_path(grok_home_env, self.home_dir)
            if grok_home_env
            else os.path.join(self.home_dir, ".grok")
        )
        plugin_data_dir = (
            _expand_agent_env_path(grok_plugin_data_env, self.home_dir)
            if grok_plugin_data_env
            else os.path.join(grok_home, "plugin_data", "makeflow")
        )
        mcp_paths = (os.path.join(grok_home, "config.toml"),)
      else:
        segments = _AGENT_PLUGIN_DATA_SEGMENTS[agent_name]
        plugin_data_dir = os.path.join(self.home_dir, *segments)
        mcp_segment_list = _AGENT_MCP_CONFIG_SEGMENTS[agent_name]
        mcp_paths = tuple(
            os.path.join(self.home_dir, *mcp_segments)
            for mcp_segments in mcp_segment_list
        )
      self._profiles[agent_name] = AgentPathProfile(
          name=agent_name,
          plugin_data_dir=plugin_data_dir,
          global_config_path=os.path.join(plugin_data_dir, "config.json"),
          scars_db_path=os.path.join(plugin_data_dir, "scars_registry.db"),
          telemetry_db_path=os.path.join(plugin_data_dir, "scar_telemetry.db"),
          mcp_config_path=mcp_paths[0],
          mcp_config_paths=mcp_paths,
      )

  def resolve_active_agent(self, agent: Optional[str] = None) -> str:
    """Resolve the active agent from an explicit argument or MAKEFLOW_AGENT env var.

    Explicitly passed unknown agent names raise ValueError. Unrecognized
    ``MAKEFLOW_AGENT`` environment values fall back safely to ``gemini``.

    Args:
      agent: Optional explicit agent identifier.

    Returns:
      Canonical lowercase agent name in ``SUPPORTED_AGENTS``.

    Raises:
      ValueError: If an explicit non-empty ``agent`` argument is unrecognized.
    """
    if agent is not None and str(agent).strip():
      return normalize_agent_name(agent)
    env_agent = os.getenv("MAKEFLOW_AGENT", "").strip()
    if not env_agent:
      return "gemini"
    try:
      return normalize_agent_name(env_agent)
    except ValueError:
      return "gemini"

  def get_profile(self, agent: Optional[str] = None) -> AgentPathProfile:
    """Return the immutable AgentPathProfile for the resolved agent.

    Args:
      agent: Optional explicit agent identifier.

    Returns:
      Frozen ``AgentPathProfile`` instance.

    Raises:
      ValueError: If an explicit non-empty ``agent`` argument is unrecognized.
    """
    canonical = self.resolve_active_agent(agent)
    return self._profiles[canonical]

  def all_profiles(
      self, active_agent: Optional[str] = None
  ) -> List[AgentPathProfile]:
    """Return all eight agent profiles ordered with the active agent first.

    Args:
      active_agent: Optional active agent override.

    Returns:
      Ordered list of all eight ``AgentPathProfile`` objects.
    """
    active = self.resolve_active_agent(active_agent)
    ordered = [self._profiles[active]]
    for name in SUPPORTED_AGENTS:
      if name != active:
        ordered.append(self._profiles[name])
    return ordered

  def scars_db_paths(self, active_agent: Optional[str] = None) -> List[str]:
    """Return all eight user-wide SQLite scar DB paths, active agent first.

    Args:
      active_agent: Optional active agent override.

    Returns:
      Ordered list of absolute ``scars_registry.db`` file paths.
    """
    return [p.scars_db_path for p in self.all_profiles(active_agent)]

  def telemetry_db_paths(self, active_agent: Optional[str] = None) -> List[str]:
    """Return all eight user-local SQLite telemetry DB paths, active agent first.

    Args:
      active_agent: Optional active agent override.

    Returns:
      Ordered list of absolute ``scar_telemetry.db`` file paths.
    """
    return [p.telemetry_db_path for p in self.all_profiles(active_agent)]

  def mcp_config_paths(self, active_agent: Optional[str] = None) -> List[str]:
    """Return all user-global MCP config paths across all eight agents, active agent first.

    Args:
      active_agent: Optional active agent override.

    Returns:
      Ordered deduplicated list of absolute user-global MCP configuration file
      paths across all supported agents, with the active agent's paths first.
    """
    ordered: List[str] = []
    for profile in self.all_profiles(active_agent):
      ordered.extend(profile.mcp_config_paths)
    return list(dict.fromkeys(ordered))

  def to_dict(
      self,
      agent: Optional[str] = None,
      workspace_dir: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Build a structured JSON-serializable summary of resolved paths.

    Args:
      agent: Optional explicit agent identifier.
      workspace_dir: Optional project repository root directory.

    Returns:
      Dictionary containing active agent paths, project paths, and all agent profiles.
    """
    profile = self.get_profile(agent)
    ws_abs = (
        safe_abspath(os.path.expanduser(workspace_dir))
        if workspace_dir
        else None
    )
    return {
        "activeAgent": profile.name,
        "pluginDataDir": profile.plugin_data_dir,
        "userConfigPath": profile.global_config_path,
        "userScarsDbPath": profile.scars_db_path,
        "userTelemetryDbPath": profile.telemetry_db_path,
        "userMcpConfigPath": profile.mcp_config_path,
        "userMcpConfigPaths": list(profile.mcp_config_paths),
        "projectConfigPath": (
            os.path.join(ws_abs, ".workflow", "config.json") if ws_abs else None
        ),
        "projectScarsDbPath": (
            os.path.join(ws_abs, ".workflow", "scars", "scars_registry.db")
            if ws_abs
            else None
        ),
        "allAgents": {
            p.name: {
                "pluginDataDir": p.plugin_data_dir,
                "globalConfigPath": p.global_config_path,
                "scarsDbPath": p.scars_db_path,
                "telemetryDbPath": p.telemetry_db_path,
                "mcpConfigPath": p.mcp_config_path,
                "mcpConfigPaths": list(p.mcp_config_paths),
            }
            for p in self.all_profiles(profile.name)
        },
    }

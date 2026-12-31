"""Secret-safe MCP client configuration detector for Target 15 archaeology (GH-859).

Inspects project-local MCP configuration files (plus opt-in user-global agent
MCP configs resolved via ``lib/config/agent_paths.py``) using Python standard
library parsers only. Extracts sanitized server identifiers and maps known
servers to canonical application keys without ever reading, storing, logging,
or emitting ``env`` blocks, HTTP headers, tokens, or URL credentials.
"""

from collections import defaultdict
from dataclasses import dataclass, field
import json
import os
import re
from types import MappingProxyType
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

try:
  import tomllib as _tomllib  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - Python 3.9/3.10 fallback
  _tomllib = None

from lib.config.agent_paths import AgentPathRegistry

_MAX_MANIFEST_BYTES = 1024 * 1024

PROJECT_MCP_CONFIG_FILENAMES: FrozenSet[str] = frozenset({
    ".mcp.json",
    "mcp.json",
    "mcp_config.json",
    "opencode.json",
    "opencode.jsonc",
})

PROJECT_MCP_CONFIG_NESTED_SUFFIXES: Tuple[str, ...] = (
    ".cursor/mcp.json",
    ".vscode/mcp.json",
    ".gemini/settings.json",
    ".claude/settings.json",
    ".opencode/opencode.json",
    ".opencode/opencode.jsonc",
    ".grok/config.toml",
)

PROJECT_ROOT_MCP_CONFIG_CANDIDATES: Tuple[str, ...] = (
    ".mcp.json",
    "mcp.json",
    "mcp_config.json",
    ".cursor/mcp.json",
    ".vscode/mcp.json",
    ".gemini/settings.json",
    ".claude/settings.json",
    "opencode.json",
    "opencode.jsonc",
    ".opencode/opencode.json",
    ".opencode/opencode.jsonc",
    ".grok/config.toml",
)

MCP_SERVER_TO_APPLICATION: Mapping[str, str] = MappingProxyType({
    "@playwright/mcp": "playwright",
    "playwright-mcp": "playwright",
    "playwright-mcp-server": "playwright",
    "mcp-playwright": "playwright",
    "mcp-server-playwright": "playwright",
    "playwright": "playwright",
    "chrome-devtools-mcp": "chrome-devtools",
    "@modelcontextprotocol/server-chrome-devtools": "chrome-devtools",
    "chrome-devtools": "chrome-devtools",
    "devtools-mcp": "chrome-devtools",
    "kubernetes-mcp-server": "kubernetes",
    "mcp-server-kubernetes": "kubernetes",
    "kubernetes-mcp": "kubernetes",
    "k8s-mcp": "kubernetes",
    "k8s-mcp-server": "kubernetes",
    "kubectl-mcp": "kubernetes",
    "kubernetes": "kubernetes",
    "k8s": "kubernetes",
    "terraform-mcp-server": "terraform",
    "@hashicorp/terraform-mcp-server": "terraform",
    "terraform-mcp": "terraform",
    "mcp-server-terraform": "terraform",
    "terraform": "terraform",
    "docker-mcp": "docker",
    "docker-mcp-server": "docker",
    "mcp-server-docker": "docker",
    "mcp-gateway": "docker",
    "docker": "docker",
    "blender-mcp": "blender",
    "blender-mcp-server": "blender",
    "mcp-blender": "blender",
    "blender": "blender",
    "godot-mcp": "godot",
    "godot-mcp-server": "godot",
    "mcp-godot": "godot",
    "godot": "godot",
    "kicad-mcp": "kicad",
    "kicad-mcp-server": "kicad",
    "mcp-kicad": "kicad",
    "kicad": "kicad",
    "freecad-mcp": "freecad",
    "freecad-mcp-server": "freecad",
    "freecad": "freecad",
    "gimp-mcp": "gimp",
    "gimp-mcp-server": "gimp",
    "gimp": "gimp",
    "krita-mcp": "krita",
    "krita-mcp-server": "krita",
    "krita": "krita",
    "audacity-mcp": "audacity",
    "audacity": "audacity",
    "scribus-mcp": "scribus",
    "scribus": "scribus",
    "simulink-mcp": "simulink",
    "simulink": "simulink",
    "ansible-mcp": "ansible",
    "ansible-mcp-server": "ansible",
    "ansible": "ansible",
    "helm-mcp": "helm",
    "helm": "helm",
})

_KNOWN_APPLICATION_SLUGS: FrozenSet[str] = frozenset(
    MCP_SERVER_TO_APPLICATION.values()
)

_MAKEFLOW_SELF_NAMES: FrozenSet[str] = frozenset({
    "makeflow",
    "makeflow_makeflow",
    "makeflow-skill",
    "makeflow-mcp",
})

_GENERIC_LAUNCHERS: FrozenSet[str] = frozenset({
    "npx",
    "npm",
    "pnpm",
    "pnpx",
    "yarn",
    "bun",
    "bunx",
    "node",
    "nodejs",
    "deno",
    "uvx",
    "uv",
    "pipx",
    "python",
    "py",
    "docker",
    "podman",
    "sh",
    "bash",
    "zsh",
    "cmd",
    "powershell",
    "pwsh",
    "env",
    "ruby",
    "go",
    "cargo",
    "java",
})

_CONTAINER_LAUNCHERS: FrozenSet[str] = frozenset({"docker", "podman"})

_LAUNCHER_SUBCOMMANDS: FrozenSet[str] = frozenset({
    "run",
    "exec",
    "dlx",
    "x",
    "tool",
    "start",
    "stdio",
    "serve",
})

_VALUE_TAKING_FLAGS: FrozenSet[str] = frozenset({
    "-e",
    "--env",
    "--env-file",
    "-h",
    "--header",
    "--headers",
    "--token",
    "--api-key",
    "--apikey",
    "--secret",
    "--password",
    "--passwd",
    "--auth",
    "--authorization",
    "--bearer",
    "--cookie",
    "--credentials",
    "--key",
    "--private-key",
    "--access-token",
    "--refresh-token",
    "--client-secret",
    "-c",
    "--config",
    "--cwd",
    "--dir",
    "--directory",
    "--project",
    "--python",
    "--with",
    "--with-requirements",
    "--index-url",
    "--extra-index-url",
    "-p",
    "--port",
    "--publish",
    "--host",
    "--url",
    "--endpoint",
    "--base-url",
    "-v",
    "--volume",
    "--mount",
    "--name",
    "--network",
    "-u",
    "--user",
    "-w",
    "--workdir",
    "--entrypoint",
    "--platform",
    "--pull",
    "--label",
    "-l",
    "--add-host",
})

_SENSITIVE_FLAG_TOKENS: Tuple[str, ...] = (
    "secret",
    "token",
    "key",
    "pass",
    "auth",
    "cred",
    "header",
    "env",
    "cookie",
)

_SECRET_PREFIXES: Tuple[str, ...] = (
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "ghr_",
    "github_pat_",
    "sk-",
    "xoxb-",
    "xoxp-",
    "xoxa-",
    "akia",
    "eyj",
    "glpat-",
    "npm_",
    "pypi-",
    "bearer ",
    "basic ",
)

_INTERPRETER_VERSION_RE = re.compile(r"\A([a-z][a-z0-9_-]*?)(?:\d+(?:\.\d+)*)?\Z")
_SCOPED_NPM_RE = re.compile(
    r"\A(@[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*)(?:@[^\s/]+)?\Z"
)
_BARE_PKG_RE = re.compile(
    r"\A([a-z0-9][a-z0-9._-]*)(?:(?:@|==|>=|<=|~=|!=)[^\s/]+)?\Z"
)
_SAFE_SERVER_KEY_RE = re.compile(r"\A@?[a-z0-9][a-z0-9._/@:-]{0,127}\Z")
_EXE_SUFFIX_RE = re.compile(r"\.(?:exe|cmd|bat)\Z")


@dataclass(frozen=True)
class McpConfigScanResult:
  """Immutable result of scanning MCP client configuration files.

  Attributes:
    mcp_servers: Frozen mapping of canonical MCP server identifier to sorted
      tuple of config source paths.
    applications: Frozen set of canonical application keys inferred from
      detected MCP servers for advisory Scar Pack matching.
  """

  mcp_servers: Mapping[str, Tuple[str, ...]] = field(
      default_factory=lambda: MappingProxyType({})
  )
  applications: FrozenSet[str] = field(default_factory=frozenset)

  def __post_init__(self) -> None:
    """Enforces immutable MappingProxyType and frozenset snapshots."""
    frozen_map = MappingProxyType({
        str(key): tuple(sorted(set(sources)))
        for key, sources in sorted(self.mcp_servers.items())
    })
    object.__setattr__(self, "mcp_servers", frozen_map)
    object.__setattr__(self, "applications", frozenset(self.applications))


def _read_bounded_utf8(full_path: str) -> Optional[str]:
  """Reads a bounded UTF-8 config file safely, returning None on error or oversize."""
  if not os.path.isfile(full_path):
    return None
  try:
    with open(full_path, "rb") as fh:
      raw = fh.read(_MAX_MANIFEST_BYTES + 1)
  except OSError:
    return None
  if len(raw) > _MAX_MANIFEST_BYTES or b"\x00" in raw:
    return None
  try:
    return raw.decode("utf-8")
  except UnicodeDecodeError:
    return None


def _looks_like_secret(value_lower: str) -> bool:
  """Returns True when a lowercased token matches a known secret prefix or URI."""
  if "://" in value_lower or "=" in value_lower:
    return True
  if any(ch.isspace() for ch in value_lower):
    return True
  return any(value_lower.startswith(prefix) for prefix in _SECRET_PREFIXES)


def _flag_takes_value(flag: str) -> bool:
  """Returns True when a CLI flag consumes the following argv token as a value."""
  low = flag.lower()
  if low in _VALUE_TAKING_FLAGS:
    return True
  if low.startswith("--"):
    return any(token in low for token in _SENSITIVE_FLAG_TOKENS)
  return False


def _sanitize_server_key(raw_key: Any) -> Optional[str]:
  """Normalizes and validates an MCP server map key without leaking secrets."""
  if not isinstance(raw_key, str):
    return None
  cleaned = raw_key.strip().lower()
  if not cleaned or _looks_like_secret(cleaned):
    return None
  if "@" in cleaned and not cleaned.startswith("@"):
    return None
  if not _SAFE_SERVER_KEY_RE.fullmatch(cleaned):
    return None
  return cleaned


def _normalize_launcher_name(raw_command: str) -> str:
  """Extracts a lowercased executable basename with version and Windows suffix stripped."""
  base = os.path.basename(raw_command.strip().replace("\\", "/")).lower()
  base = _EXE_SUFFIX_RE.sub("", base)
  match = _INTERPRETER_VERSION_RE.fullmatch(base)
  return match.group(1) if match else base


def _sanitize_package_token(
    raw_token: str, *, allow_container_image: bool = False
) -> Optional[str]:
  """Extracts a safe package or executable identifier from one command argument."""
  tok = raw_token.strip()
  if not tok or tok.startswith("-") or "\\" in tok:
    return None
  low = tok.lower()
  if _looks_like_secret(low):
    return None

  scoped = _SCOPED_NPM_RE.fullmatch(low)
  if scoped:
    return scoped.group(1)

  if "/" in low:
    if not allow_container_image or "@" in low:
      return None
    image_ref = low.split(":", 1)[0]
    leaf = image_ref.rsplit("/", 1)[-1]
    bare = _BARE_PKG_RE.fullmatch(leaf)
    return bare.group(1) if bare else None

  bare = _BARE_PKG_RE.fullmatch(low)
  return bare.group(1) if bare else None


def _extract_command_tokens(entry: Mapping[str, Any]) -> Tuple[str, ...]:
  """Reads only allowlisted ``command`` and ``args`` fields from one server entry."""
  tokens: List[str] = []
  raw_cmd = entry.get("command")
  if isinstance(raw_cmd, str) and raw_cmd.strip():
    tokens.append(raw_cmd.strip())
  elif isinstance(raw_cmd, list):
    for item in raw_cmd:
      if isinstance(item, str) and item.strip():
        tokens.append(item.strip())

  raw_args = entry.get("args")
  if isinstance(raw_args, list):
    for item in raw_args:
      if isinstance(item, str) and item.strip():
        tokens.append(item.strip())
  return tuple(tokens)


def _is_makeflow_self_server(
    server_key: str, cmd_tokens: Sequence[str]
) -> bool:
  """Returns True when an MCP entry refers to Makeflow's own MCP server."""
  if server_key in _MAKEFLOW_SELF_NAMES:
    return True
  for raw_tok in cmd_tokens:
    norm = raw_tok.strip().replace("\\", "/").lower()
    if (
        norm.endswith("/makeflow/mcp/server.py")
        or norm.endswith("/makeflow/runtime/mcp/server.py")
        or norm.endswith("/makeflow-skill/mcp/server.py")
    ):
      return True
    if server_key.startswith("makeflow") and norm.endswith("mcp/server.py"):
      return True
  return False


def _extract_safe_identifier(cmd_tokens: Sequence[str]) -> Optional[str]:
  """Extracts one sanitized package or executable identifier from command tokens."""
  if not cmd_tokens:
    return None
  raw_exe = cmd_tokens[0]
  base_exe = os.path.basename(raw_exe.strip().replace("\\", "/")).lower()
  base_exe = _EXE_SUFFIX_RE.sub("", base_exe)
  launcher_key = _normalize_launcher_name(raw_exe)

  if launcher_key not in _GENERIC_LAUNCHERS:
    return _sanitize_package_token(base_exe)

  allow_image = launcher_key in _CONTAINER_LAUNCHERS
  skip_next = False
  for raw_arg in cmd_tokens[1:]:
    if skip_next:
      skip_next = False
      continue
    arg = raw_arg.strip()
    if not arg:
      continue
    if arg.startswith("-"):
      if "=" not in arg and _flag_takes_value(arg):
        skip_next = True
      continue
    if launcher_key == "env" and "=" in arg:
      continue
    if arg.lower() in _LAUNCHER_SUBCOMMANDS:
      continue
    if ("/" not in arg and "\\" not in arg) or launcher_key == "env":
      nested_launcher = _normalize_launcher_name(arg)
      if nested_launcher in _GENERIC_LAUNCHERS:
        launcher_key = nested_launcher
        allow_image = launcher_key in _CONTAINER_LAUNCHERS
        continue
    # Fail closed on the first positional target token so trailing server
    # arguments or secrets after a local script path or URL are never scanned.
    return _sanitize_package_token(arg, allow_container_image=allow_image)
  return None


def map_mcp_server_to_application(identifier: str) -> Optional[str]:
  """Maps a canonical MCP server identifier or name to a canonical application key.

  Args:
    identifier: Sanitized MCP package, executable, or server key string.

  Returns:
    Canonical application key (for example ``"blender"``, ``"playwright"``,
    ``"kubernetes"``, ``"terraform"``, ``"docker"``, ``"godot"``), or ``None``
    when no known application mapping matches.
  """
  if not identifier:
    return None
  norm = identifier.strip().lower().replace("_", "-")
  direct = MCP_SERVER_TO_APPLICATION.get(norm)
  if direct is not None:
    return direct

  # Handle scoped packages like @org/blender-mcp or @blender/mcp
  if norm.startswith("@") and "/" in norm:
    scope, pkg = norm[1:].split("/", 1)
    if pkg in ("mcp", "mcp-server") and scope in _KNOWN_APPLICATION_SLUGS:
      return scope
    scoped_match = MCP_SERVER_TO_APPLICATION.get(pkg)
    if scoped_match is not None:
      return scoped_match
    norm = pkg

  for slug in _KNOWN_APPLICATION_SLUGS:
    if norm in (
        f"{slug}-mcp",
        f"{slug}-mcp-server",
        f"mcp-{slug}",
        f"mcp-server-{slug}",
    ):
      return slug
  return None


def is_project_mcp_config_path(rel_path: str) -> bool:
  """Returns True when a repository-relative POSIX path is a supported MCP config.

  Args:
    rel_path: Repository-relative file path using POSIX slashes.

  Returns:
    True if ``rel_path`` matches a known project-local MCP configuration file.
  """
  norm = rel_path.strip().replace("\\", "/")
  while norm.startswith("./"):
    norm = norm[2:]
  norm = norm.lower()
  if not norm:
    return False
  basename = os.path.basename(norm)
  if basename in PROJECT_MCP_CONFIG_FILENAMES:
    return True
  for suffix in PROJECT_MCP_CONFIG_NESTED_SUFFIXES:
    if norm == suffix or norm.endswith(f"/{suffix}"):
      return True
  return False


_OPENCODE_RESERVED_MCP_KEYS: FrozenSet[str] = frozenset({
    "servers",
    "timeout",
})


def _strip_jsonc(text: str) -> str:
  """Strips // comments, /* */ comments, and trailing commas outside JSON strings."""
  no_comments: List[str] = []
  n = len(text)
  i = 0
  in_string = False
  while i < n:
    ch = text[i]
    if in_string:
      no_comments.append(ch)
      if ch == "\\" and i + 1 < n:
        no_comments.append(text[i + 1])
        i += 2
        continue
      if ch == '"':
        in_string = False
      i += 1
      continue
    if ch == '"':
      in_string = True
      no_comments.append(ch)
      i += 1
      continue
    if ch == "/" and i + 1 < n and text[i + 1] == "/":
      i += 2
      while i < n and text[i] != "\n":
        i += 1
      continue
    if ch == "/" and i + 1 < n and text[i + 1] == "*":
      i += 2
      while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
        i += 1
      i = i + 2 if i + 1 < n else n
      no_comments.append(" ")
      continue
    no_comments.append(ch)
    i += 1

  cleaned = "".join(no_comments)
  out: List[str] = []
  m = len(cleaned)
  j = 0
  in_string = False
  while j < m:
    ch = cleaned[j]
    if in_string:
      out.append(ch)
      if ch == "\\" and j + 1 < m:
        out.append(cleaned[j + 1])
        j += 2
        continue
      if ch == '"':
        in_string = False
      j += 1
      continue
    if ch == '"':
      in_string = True
      out.append(ch)
      j += 1
      continue
    if ch == ",":
      k = j + 1
      while k < m and cleaned[k] in " \t\r\n":
        k += 1
      if k < m and cleaned[k] in "}]":
        j += 1
        continue
    out.append(ch)
    j += 1
  return "".join(out)


def _select_json_servers_mapping(
    rel_or_path: str, data: Mapping[str, Any]
) -> Optional[Mapping[str, Any]]:
  """Extracts the server mapping dictionary for a JSON or JSONC MCP config file."""
  norm = rel_or_path.replace("\\", "/").lower()
  basename = os.path.basename(norm)
  if basename in ("opencode.json", "opencode.jsonc"):
    section = data.get("mcp")
    if not isinstance(section, dict):
      return None
    servers = section.get("servers")
    if isinstance(servers, dict):
      return servers
    legacy = {
        k: v
        for k, v in section.items()
        if k not in _OPENCODE_RESERVED_MCP_KEYS and isinstance(v, dict)
    }
    return legacy or None
  if norm.endswith(".vscode/mcp.json"):
    section = data.get("servers")
    if isinstance(section, dict):
      return section
    fallback = data.get("mcpServers")
    return fallback if isinstance(fallback, dict) else None
  section = data.get("mcpServers")
  return section if isinstance(section, dict) else None


def _parse_mcp_config_text(
    rel_or_path: str, text: str
) -> List[Tuple[str, Optional[str]]]:
  """Parses JSON, JSONC, or TOML MCP config text into ``(canonical_id, application)`` pairs."""
  norm = rel_or_path.replace("\\", "/").lower()
  servers_map: Optional[Mapping[str, Any]] = None

  if norm.endswith(".toml"):
    if _tomllib is None:
      return []
    try:
      data = _tomllib.loads(text)
    except (_tomllib.TOMLDecodeError, ValueError):
      return []
    if isinstance(data, dict):
      raw_section = data.get("mcp_servers")
      if isinstance(raw_section, dict):
        servers_map = raw_section
  else:
    json_text = _strip_jsonc(text) if norm.endswith(".jsonc") else text
    try:
      data = json.loads(json_text)
    except (json.JSONDecodeError, ValueError):
      return []
    if isinstance(data, dict):
      servers_map = _select_json_servers_mapping(norm, data)

  if not isinstance(servers_map, dict):
    return []

  detected: List[Tuple[str, Optional[str]]] = []
  for raw_name, raw_entry in servers_map.items():
    if not isinstance(raw_entry, dict):
      continue
    if raw_entry.get("disabled") is True or raw_entry.get("enabled") is False:
      continue
    server_key = _sanitize_server_key(raw_name)
    if server_key is None:
      continue
    cmd_tokens = _extract_command_tokens(raw_entry)
    if _is_makeflow_self_server(server_key, cmd_tokens):
      continue
    extracted_id = _extract_safe_identifier(cmd_tokens)
    canonical_id = extracted_id if extracted_id is not None else server_key
    app = map_mcp_server_to_application(canonical_id)
    if app is None and canonical_id != server_key:
      app = map_mcp_server_to_application(server_key)
    detected.append((canonical_id, app))
  return detected


class McpConfigDetector:
  """Discovers and parses project-local and optional user-global MCP configs."""

  def __init__(
      self,
      repo_root: str,
      *,
      include_user_mcp_config: bool = False,
      home_dir: Optional[str] = None,
      agent: Optional[str] = None,
  ) -> None:
    """Initializes the MCP config detector for one repository root.

    Args:
      repo_root: Path to the target Git repository root.
      include_user_mcp_config: When True, also inspects the active agent's
        user-global MCP config paths resolved from ``lib/config/agent_paths.py``.
      home_dir: Optional home directory override for hermetic testing.
      agent: Optional active agent override for user-global config lookup.
    """
    self.repo_root = os.path.abspath(repo_root)
    self._include_user_mcp_config = bool(include_user_mcp_config)
    self._home_dir = home_dir
    self._agent = agent

  def detect(self, tree_files: Iterable[str] = ()) -> McpConfigScanResult:
    """Scans discovered and root MCP config files and returns an immutable result.

    Args:
      tree_files: Repository-relative POSIX file paths from ``RepoTreeCollector``.

    Returns:
      Frozen ``McpConfigScanResult`` with detected MCP server identifiers,
      config sources, and inferred canonical application keys.
    """
    server_sources: Dict[str, Set[str]] = defaultdict(set)
    inferred_apps: Set[str] = set()

    candidate_relpaths: List[str] = []
    seen_relpaths: Set[str] = set()

    for rel_path in tree_files:
      norm_rel = rel_path.strip().replace("\\", "/")
      while norm_rel.startswith("./"):
        norm_rel = norm_rel[2:]
      if is_project_mcp_config_path(norm_rel) and norm_rel not in seen_relpaths:
        seen_relpaths.add(norm_rel)
        candidate_relpaths.append(norm_rel)

    for root_candidate in PROJECT_ROOT_MCP_CONFIG_CANDIDATES:
      if root_candidate not in seen_relpaths:
        full_candidate = os.path.join(
            self.repo_root, *root_candidate.split("/")
        )
        if os.path.isfile(full_candidate):
          seen_relpaths.add(root_candidate)
          candidate_relpaths.append(root_candidate)

    for rel_path in sorted(candidate_relpaths):
      full_path = os.path.join(self.repo_root, *rel_path.split("/"))
      text = _read_bounded_utf8(full_path)
      if text is None:
        continue
      for canonical_id, app in _parse_mcp_config_text(rel_path, text):
        server_sources[canonical_id].add(rel_path)
        if app is not None:
          inferred_apps.add(app)

    if self._include_user_mcp_config:
      self._scan_user_global_config(server_sources, inferred_apps)

    frozen_servers = MappingProxyType({
        key: tuple(sorted(sources))
        for key, sources in sorted(server_sources.items())
    })
    return McpConfigScanResult(
        mcp_servers=frozen_servers,
        applications=frozenset(inferred_apps),
    )

  def _scan_user_global_config(
      self,
      server_sources: Dict[str, Set[str]],
      inferred_apps: Set[str],
  ) -> None:
    """Inspects all existing user-global MCP config files for the active agent."""
    try:
      registry = AgentPathRegistry(home_dir=self._home_dir)
      profile = registry.get_profile(self._agent)
    except (ValueError, OSError):
      return

    candidate_paths: Tuple[str, ...] = profile.mcp_config_paths
    if not candidate_paths and profile.mcp_config_path:
      candidate_paths = (profile.mcp_config_path,)

    seen_paths: Set[str] = set()
    for user_cfg_path in candidate_paths:
      if not user_cfg_path or not os.path.isfile(user_cfg_path):
        continue
      real_cfg_path = os.path.realpath(user_cfg_path)
      if real_cfg_path in seen_paths:
        continue
      seen_paths.add(real_cfg_path)

      text = _read_bounded_utf8(user_cfg_path)
      if text is None:
        continue

      try:
        rel_under_home = os.path.relpath(user_cfg_path, registry.home_dir)
        rel_posix = rel_under_home.replace("\\", "/")
        source_label = f"~/{rel_posix}"
      except ValueError:
        source_label = f"~/{os.path.basename(user_cfg_path)}"

      for canonical_id, app in _parse_mcp_config_text(user_cfg_path, text):
        server_sources[canonical_id].add(source_label)
        if app is not None:
          inferred_apps.add(app)

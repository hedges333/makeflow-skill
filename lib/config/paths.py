"""Plugin root, workspace, Memento state directory, and scar path resolvers (GH-317).

Handles filesystem path expansion, scar database insertion precedence, plugin
installation detection, active ticket state inspection, and deleted-CWD safe
workspace/state directory resolution.
"""

from dataclasses import replace
import json
import os
from typing import FrozenSet, List, Mapping, Optional

from lib.active_state import ActiveStateStore, list_state_card_files
from lib.config.agent_paths import (
    AgentPathRegistry,
    PathContext,
    resolve_path_context,
    safe_getcwd,
)
from lib.config.defaults import DEFAULT_BUNDLED_SCAR_DB_TOKEN, PLUGIN_ROOT
from lib.config.normalizers import (
    _normalize_str_list,
    _union_path_lists,
    expand_user_path,
)

ADAPTER_MANIFEST_DIRS: FrozenSet[str] = frozenset({
    ".claude-plugin",
    ".codex-plugin",
    ".grok-plugin",
})

PLUGIN_MANIFEST_RELPATHS: FrozenSet[str] = frozenset(
    {"plugin.json"} | {f"{d}/plugin.json" for d in ADAPTER_MANIFEST_DIRS}
)


def expand_scar_database_path(
    raw_path: str,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    *,
    context: Optional[PathContext] = None,
) -> Optional[str]:
  """Expands tokens and relative segments in a configured SQLite scar database path.

  Supports ``{workspace}``, ``{agent_data}``, ``{plugin_root}``, leading ``~``,
  and workspace-relative paths.

  Args:
    raw_path: Raw configured database path or token template string.
    workspace_dir: Optional project root directory for ``{workspace}`` and relative paths.
    agent: Optional active agent override for ``{agent_data}``.
    home_dir: Optional home directory override for tilde and agent paths.
    plugin_root: Optional Makeflow plugin root override for ``{plugin_root}``.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.

  Returns:
    Normalized absolute path string, or ``None`` if the path is empty or
    requires a workspace directory that was not provided.

  Raises:
    TypeError: If ``context`` is not ``None`` and not a ``PathContext``.
    ValueError: If ``context`` is mixed with any legacy path keyword argument.
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  if not isinstance(raw_path, str) or not raw_path.strip():
    return None
  expanded = raw_path.strip()

  ws_abs = (
      os.path.abspath(
          expand_user_path(ctx.workspace_dir, home_dir=ctx.home_dir)
      )
      if ctx.workspace_dir
      else None
  )
  if "{workspace}" in expanded:
    if not ws_abs:
      return None
    expanded = expanded.replace("{workspace}", ws_abs)

  if "{agent_data}" in expanded:
    profile = AgentPathRegistry(home_dir=ctx.home_dir).get_profile(ctx.agent)
    expanded = expanded.replace("{agent_data}", profile.plugin_data_dir)

  if "{plugin_root}" in expanded:
    eff_plugin_root = (
        os.path.abspath(
            expand_user_path(ctx.plugin_root, home_dir=ctx.home_dir)
        )
        if ctx.plugin_root
        else PLUGIN_ROOT
    )
    expanded = expanded.replace("{plugin_root}", eff_plugin_root)

  expanded = expand_user_path(expanded, home_dir=ctx.home_dir)
  if not os.path.isabs(expanded):
    if not ws_abs:
      return None
    expanded = os.path.join(ws_abs, expanded)
  return os.path.abspath(expanded)


def expand_semgrep_rule_path(
    raw_path: str,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    *,
    context: Optional[PathContext] = None,
) -> Optional[str]:
  """Expands tokens and relative segments in a configured Semgrep rule path.

  Supports ``{workspace}``, ``{agent_data}``, ``{plugin_root}``, leading ``~``,
  and workspace-relative paths using the same token contract as
  ``expand_scar_database_path``.

  Args:
    raw_path: Raw configured Semgrep rule directory or file path template.
    workspace_dir: Optional project root directory for ``{workspace}`` and
      relative paths.
    agent: Optional active agent override for ``{agent_data}``.
    home_dir: Optional home directory override for tilde and agent paths.
    plugin_root: Optional Makeflow plugin root override for ``{plugin_root}``.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.

  Returns:
    Normalized absolute filesystem path string, or ``None`` when the path is
    empty or requires a workspace directory that was not provided.

  Raises:
    TypeError: If ``context`` is not ``None`` and not a ``PathContext``.
    ValueError: If ``context`` is mixed with any legacy path keyword argument.
  """
  return expand_scar_database_path(
      raw_path,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
      context=context,
  )


def expand_pack_path(
    raw_path: str,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    *,
    context: Optional[PathContext] = None,
) -> Optional[str]:
  """Expands tokens and relative segments in a configured Scar Pack directory path.

  Supports ``{project_root}``, ``{workspace}``, ``{agent_data}``,
  ``{plugin_root}``, leading ``~``, workspace-relative paths, and absolute
  paths.

  Args:
    raw_path: Raw configured pack directory path or token template string.
    workspace_dir: Optional project root directory for ``{project_root}``,
      ``{workspace}``, and relative paths.
    agent: Optional active agent override for ``{agent_data}``.
    home_dir: Optional home directory override for tilde and agent paths.
    plugin_root: Optional Makeflow plugin root override for ``{plugin_root}``.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.

  Returns:
    Normalized absolute path string, or ``None`` when ``raw_path`` is empty or
    requires a workspace directory that was not provided.

  Raises:
    TypeError: If ``context`` is not ``None`` and not a ``PathContext``.
    ValueError: If ``context`` is mixed with any legacy path keyword argument.
  """
  if not isinstance(raw_path, str) or not raw_path.strip():
    resolve_path_context(
        context,
        workspace_dir=workspace_dir,
        agent=agent,
        home_dir=home_dir,
        plugin_root=plugin_root,
    )
    return None
  normalized = raw_path.strip().replace("{project_root}", "{workspace}")
  return expand_scar_database_path(
      normalized,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
      context=context,
  )


def insert_scar_databases_before_bundled(
    databases: List[str],
    extra_dbs: List[str],
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    *,
    context: Optional[PathContext] = None,
) -> List[str]:
  """Inserts extra SQLite scar DB paths immediately before the bundled registry entry.

  Appends extra entries at the end when the bundled registry entry was omitted
  from ``databases``. Deduplicates entries idempotently while keeping existing
  precedence positions intact.

  Args:
    databases: Ordered list of raw or expanded scar database paths.
    extra_dbs: Additional scar database paths to insert.
    workspace_dir: Optional project root directory for path normalization.
    agent: Optional active agent override.
    home_dir: Optional home directory override for tilde normalization.
    plugin_root: Optional Makeflow plugin root directory override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.

  Returns:
    Updated ordered list of scar database path strings.

  Raises:
    TypeError: If ``context`` is not ``None`` and not a ``PathContext``.
    ValueError: If ``context`` is mixed with any legacy path keyword argument.
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  cleaned_base = _union_path_lists(databases, home_dir=ctx.home_dir)
  cleaned_extra = _normalize_str_list(extra_dbs)
  if not cleaned_extra:
    return cleaned_base

  seen_norm = {
      os.path.normpath(expand_user_path(item, home_dir=ctx.home_dir))
      for item in cleaned_base
  }
  to_insert: List[str] = []
  for item in cleaned_extra:
    norm_key = os.path.normpath(expand_user_path(item, home_dir=ctx.home_dir))
    if norm_key not in seen_norm:
      seen_norm.add(norm_key)
      to_insert.append(item)
  if not to_insert:
    return cleaned_base

  eff_plugin_root = (
      os.path.abspath(expand_user_path(ctx.plugin_root, home_dir=ctx.home_dir))
      if ctx.plugin_root
      else PLUGIN_ROOT
  )
  bundled_real = os.path.realpath(
      os.path.abspath(
          os.path.join(
              eff_plugin_root,
              "skills",
              "makeflow",
              "data",
              "scars_registry.db",
          )
      )
  )

  effective_ctx = replace(ctx, plugin_root=eff_plugin_root)
  insert_idx: Optional[int] = None
  for idx, entry in enumerate(cleaned_base):
    if entry.strip() == DEFAULT_BUNDLED_SCAR_DB_TOKEN:
      insert_idx = idx
      break
    expanded = expand_scar_database_path(entry, context=effective_ctx)
    if expanded and os.path.realpath(expanded) == bundled_real:
      insert_idx = idx
      break

  if insert_idx is not None:
    return cleaned_base[:insert_idx] + to_insert + cleaned_base[insert_idx:]
  return cleaned_base + to_insert


def is_plugin_dir(path):
  """Checks whether a directory is inside a Makeflow plugin installation root.

  Checks both the expanded path and its resolved realpath against known agent
  plugin cache roots (Gemini, Claude, Codex, Cursor, Copilot, OpenCode, Grok)
  so symlinks into installed plugin caches are recognized, then walks upward on
  both the expanded path and resolved realpath for a non-Git Makeflow
  ``plugin.json`` manifest (treating both ``.git`` directories and worktree
  ``.git`` files as Git checkouts). Adapter manifest subdirectories
  (``.claude-plugin``, ``.codex-plugin``, ``.grok-plugin``) check their
  enclosing parent directory for ``.git`` before matching.

  Args:
    path: Directory path string to inspect.

  Returns:
    True when ``path`` lies inside a known plugin cache directory or non-Git
    Makeflow plugin installation root, otherwise False.
  """
  if not path or not isinstance(path, str):
    return False
  norm_path = os.path.abspath(os.path.expanduser(path))
  real_path = os.path.realpath(norm_path)
  raw_plugin_prefixes = [
      "~/.gemini/config/plugins",
      "~/.gemini/plugins",
      "~/.claude/plugins",
      "~/.codex/plugins",
      "~/.cursor/plugins",
      "~/.copilot/plugins",
      "~/.config/opencode/plugins",
      "~/.config/opencode/plugin_data/makeflow/runtime",
      "~/.grok/plugins",
      "~/.grok/plugin_data/makeflow/runtime",
  ]
  grok_home_env = os.getenv("GROK_HOME", "").strip()
  if grok_home_env:
    raw_plugin_prefixes.extend([
        os.path.join(grok_home_env, "plugins"),
        os.path.join(grok_home_env, "plugin_data", "makeflow", "runtime"),
    ])
  grok_data_env = os.getenv("GROK_PLUGIN_DATA", "").strip()
  if grok_data_env:
    raw_plugin_prefixes.append(os.path.join(grok_data_env, "runtime"))
  expanded_prefixes = {
      os.path.abspath(os.path.expanduser(p)) for p in raw_plugin_prefixes
  }
  known_plugin_prefixes = expanded_prefixes | {
      os.path.realpath(p) for p in expanded_prefixes
  }
  for cand in (norm_path, real_path):
    for prefix in known_plugin_prefixes:
      if cand == prefix or cand.startswith(prefix + os.sep):
        return True

  walk_roots = [norm_path]
  if real_path != norm_path:
    walk_roots.append(real_path)
  for start_path in walk_roots:
    curr = start_path
    while curr and curr != os.path.dirname(curr):
      if os.path.exists(os.path.join(curr, ".git")):
        break
      plugin_json_path = os.path.join(curr, "plugin.json")
      if os.path.isfile(plugin_json_path):
        try:
          with open(plugin_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
          if isinstance(data, dict) and data.get("name") == "makeflow":
            if os.path.basename(curr) in ADAPTER_MANIFEST_DIRS:
              parent = os.path.dirname(curr)
              if (
                  parent
                  and parent != curr
                  and os.path.exists(os.path.join(parent, ".git"))
              ):
                break
            return True
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
          pass
      curr = os.path.dirname(curr)
  return False


def is_ticket_active(state_dir):
  """Checks whether an active in-progress ticket exists in state_dir.

  Reads canonical ``active_target.json`` via ``ActiveStateStore`` first
  (SCAR-ARCH-0010). Explicit ``ACTIVE``/``PARKED``/``COMPLETE``/``CANCELED``
  lifecycle states are authoritative over ``99_next_action.md``. Falls back to
  minimal legacy Markdown checks only when ``active_target.json`` is absent or
  lacks explicit status fields (SCAR-ARCH-0007).

  Args:
    state_dir: Path to the ``.workflow/state`` directory.

  Returns:
    True when an active ticket workflow is in progress, otherwise False.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return False

  active_state = ActiveStateStore(state_dir).load()
  if active_state is not None:
    if active_state.is_terminal():
      return False
    if active_state.has_explicit_status():
      return active_state.is_active()

  state_files = list_state_card_files(state_dir)
  if not state_files:
    return False

  next_action_file = os.path.join(state_dir, "99_next_action.md")
  if os.path.isfile(next_action_file):
    try:
      with open(next_action_file, "r", encoding="utf-8") as f:
        content = f.read()
      if (
          "# Target 90 Finished: COMPLETE" in content
          or "Status: COMPLETE" in content
          or "make finish satisfied" in content
          or "# Ticket Canceled: CANCELED" in content
          or "Status: CANCELED" in content
          or "make cancel satisfied" in content
      ):
        return False
      if state_files == ["99_next_action.md"] and (
          "- Ticket: Unassigned" in content
          or "- Active Target: Target 00" in content
      ):
        return False
    except (OSError, UnicodeDecodeError):
      pass

  return True


def find_state_dir(workspace_paths, artifact_dir):
  """Finds an existing ``.workflow/state`` directory from workspace, CWD, or artifacts.

  Args:
    workspace_paths: Sequence of candidate workspace root paths.
    artifact_dir: Optional artifact directory path containing a fallback ``state`` folder.

  Returns:
    Path to the first existing state directory, or ``""`` if none exists.
  """
  if workspace_paths:
    for ws in workspace_paths:
      candidate = os.path.join(ws, ".workflow", "state")
      if os.path.isdir(candidate):
        return candidate
    return ""

  cwd = safe_getcwd()
  if cwd and not is_plugin_dir(cwd):
    cwd_state = os.path.join(cwd, ".workflow", "state")
    if os.path.isdir(cwd_state):
      return cwd_state

  if artifact_dir:
    brain_state = os.path.join(artifact_dir, "state")
    if os.path.isdir(brain_state):
      return brain_state

  return ""


def resolve_state_dir(payload):
  """Finds the active state directory from workspacePaths or artifactDirectoryPath.

  Filters blank, whitespace-only, and non-string entries from
  ``workspacePaths`` before probing for ``.workflow/state``.

  Args:
    payload: Hook payload dictionary with optional ``workspacePaths`` and
      ``artifactDirectoryPath`` keys.

  Returns:
    Resolved state directory path string, or ``""`` when none applies.
  """
  workspace_paths = [
      ws.strip()
      for ws in (payload.get("workspacePaths") or [])
      if isinstance(ws, str) and ws.strip()
  ]
  for ws in workspace_paths:
    candidate = os.path.join(ws, ".workflow", "state")
    if os.path.isdir(candidate):
      return candidate

  artifact_dir = payload.get("artifactDirectoryPath", "")
  if isinstance(artifact_dir, str) and artifact_dir.strip():
    brain_state = os.path.join(artifact_dir.strip(), "state")
    if os.path.isdir(brain_state):
      return brain_state

  if workspace_paths:
    return os.path.join(workspace_paths[0], ".workflow", "state")

  cwd = safe_getcwd()
  if cwd and not is_plugin_dir(cwd):
    return os.path.join(cwd, ".workflow", "state")

  return ""


def resolve_workspace_dir(
    arguments, env: Optional[Mapping[str, str]] = None
):
  """Resolves the target workspace root from MCP arguments, environment, or CWD.

  Args:
    arguments: Optional MCP tool arguments dictionary with ``workspaceDir``.
    env: Optional environment mapping override. Defaults to ``os.environ``.

  Returns:
    Expanded workspace directory path, or None when running inside the plugin directory.
  """
  ws = (arguments or {}).get("workspaceDir")
  if ws:
    return os.path.expanduser(ws)
  source = os.environ if env is None else env
  env_ws = source.get("MAKEFILE_WORKFLOW_WORKSPACE")
  if env_ws:
    return os.path.expanduser(env_ws)
  cwd = safe_getcwd()
  if not cwd or is_plugin_dir(cwd):
    return None
  return cwd

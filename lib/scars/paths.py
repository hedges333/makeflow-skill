"""SQLite synthetic scars database path resolution across configured tiers (GH-317).

Resolves primary and multi-tier SQLite scars database paths using anchored
``PLUGIN_ROOT`` and ``PathContext`` without importing SQLite query logic.
"""

from dataclasses import replace
import os
from typing import Any, Dict, Iterable, List, Optional

from lib.config.agent_paths import (
    PathContext,
    resolve_path_context,
    safe_abspath,
)
from lib.config.defaults import PLUGIN_ROOT
from lib.config.normalizers import expand_user_path
from lib.config.scar_locations import resolve_scar_locations

_REPO_ROOT = PLUGIN_ROOT


def resolve_scars_db_path(
    db_path: Optional[str] = None,
    agent: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    package_root: Optional[str] = None,
    home_dir: Optional[str] = None,
    *,
    context: Optional[PathContext] = None,
) -> str:
  """Resolves the primary SQLite scars database path by priority cascade.

  Args:
    db_path: Optional explicit filesystem path override.
    agent: Optional agent flavor name (gemini, claude, cursor, copilot, codex, chatgpt, opencode, grok).
    workspace_dir: Optional workspace directory to check for a project-local DB.
    package_root: Optional plugin root directory override.
    home_dir: Optional home directory override for isolated testing.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.

  Returns:
    Normalized absolute path to the selected SQLite database file.

  Raises:
    TypeError: If ``context`` is not ``None`` and not a ``PathContext``.
    ValueError: If ``context`` is mixed with any legacy path keyword argument
      (including ``package_root``).
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      package_root=package_root,
  )
  if db_path:
    return safe_abspath(expand_user_path(db_path, home_dir=ctx.home_dir))

  env_path = os.getenv("MAKEFLOW_SCARS_DB")
  if env_path:
    return safe_abspath(expand_user_path(env_path, home_dir=ctx.home_dir))

  effective_ctx = replace(ctx, plugin_root=ctx.plugin_root or _REPO_ROOT)
  try:
    locations = resolve_scar_locations(
        context=effective_ctx, include_packs=False
    )
    resolved_agent_db = (
        locations.user_db if (ctx.agent or "").strip() else None
    )
  except ValueError:
    locations = resolve_scar_locations(
        context=replace(effective_ctx, agent=None), include_packs=False
    )
    resolved_agent_db = None

  if os.path.exists(locations.bundled_db):
    return locations.bundled_db

  if locations.project_db and os.path.exists(locations.project_db):
    return locations.project_db

  if resolved_agent_db:
    return resolved_agent_db

  home = (
      os.path.abspath(os.path.expanduser(ctx.home_dir))
      if ctx.home_dir
      else os.path.expanduser("~")
  )
  xdg_cache = os.getenv("XDG_CACHE_HOME")
  if xdg_cache:
    xdg_db = os.path.join(xdg_cache, "makeflow", "scars_registry.db")
    if os.path.exists(xdg_db):
      return os.path.abspath(xdg_db)

  user_default = os.path.join(home, ".cache", "makeflow", "scars_registry.db")
  if os.path.exists(user_default):
    return user_default

  return locations.bundled_db


def resolve_scars_db_paths(
    db_path: Optional[str] = None,
    agent: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    package_root: Optional[str] = None,
    home_dir: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    *,
    context: Optional[PathContext] = None,
    ticket_files: Optional[Iterable[str]] = None,
    scope_phase: str = "auto",
    target_languages: Optional[Iterable[str]] = None,
    target_applications: Optional[Iterable[str]] = None,
    include_packs: bool = True,
    state_dir: Optional[str] = None,
) -> List[str]:
  """Resolves existing SQLite scars databases in configured precedence order.

  When ``db_path`` is explicitly supplied, isolates resolution to that single
  file without cascading into workspace, user, custom, or bundled tiers.
  Otherwise delegates to ``resolve_scar_locations()`` to return existing
  ordered SQLite scar databases (including active matching Scar Pack databases
  prepended in pack precedence order) without creating empty files on disk.

  Args:
    db_path: Optional explicit single database file path.
    agent: Optional active agent name override.
    workspace_dir: Optional project root directory path.
    package_root: Optional Makeflow plugin root directory override.
    home_dir: Optional home directory override for isolated testing.
    config: Optional pre-resolved workflow configuration dictionary.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    ticket_files: Optional explicit ticket-scoped file paths for polyglot pack
      activation.
    scope_phase: Automatic ticket file collection mode (``"auto"``, ``"plan"``,
      or ``"diff"``) when ``ticket_files`` is omitted.
    target_languages: Optional queried language filter(s) used as Target 15
      fallback when no ticket files exist yet.
    target_applications: Optional queried application slug(s) used to mount
      matching ``application_mcp`` packs during standalone or scoped queries.
    include_packs: When True (default), prepends active matching Scar Pack
      ``scars_registry.db`` files ahead of ``scars.databases``.
    state_dir: Optional ``.workflow/state`` directory path override.

  Returns:
    Deduplicated list of existing absolute SQLite database paths in exact
    precedence order (highest first).

  Raises:
    TypeError: If ``context`` is not ``None`` and not a ``PathContext``.
    ValueError: If ``context`` is mixed with any legacy path keyword argument
      (including ``package_root``).
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      package_root=package_root,
  )
  if db_path:
    norm_explicit = safe_abspath(
        expand_user_path(db_path, home_dir=ctx.home_dir)
    )
    return [norm_explicit] if os.path.isfile(norm_explicit) else []

  effective_ctx = replace(ctx, plugin_root=ctx.plugin_root or _REPO_ROOT)
  locations = resolve_scar_locations(
      config=config,
      context=effective_ctx,
      ticket_files=ticket_files,
      scope_phase=scope_phase,
      target_languages=target_languages,
      target_applications=target_applications,
      include_packs=include_packs,
      state_dir=state_dir,
  )
  return list(locations.existing_databases)

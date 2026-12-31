"""Cascaded workflow configuration loader with injectable PathContext and env (GH-317).

Separates file-cascade discovery and JSON I/O from pure section normalization.
``WorkflowConfigLoader`` accepts an explicit ``PathContext`` and ``env``
mapping so tests run hermetically without mutating ``os.environ``.
"""

import copy
from dataclasses import dataclass, replace
import json
import os
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from lib.config.agent_paths import (
    AgentPathRegistry,
    PathContext,
    resolve_path_context,
    safe_abspath,
    safe_getcwd,
)
from lib.config.defaults import (
    DB_ENV_MAPPINGS,
    DEFAULT_WORKFLOW_CONFIG,
    NOTIFICATIONS_FINISH_SOUND_FILE_ENV_VAR,
    NOTIFICATIONS_LOG_FILE_ENV_VAR,
    NOTIFICATIONS_SOUND_FILE_ENV_VAR,
    PLANNING_BDD_MODE_ENV_VAR,
    PLUGIN_ROOT,
    SCARS_ENV_VAR,
    VALID_PLANNING_BDD_MODES,
)
from lib.config.normalizers import (
    _apply_ci_env_overrides,
    _apply_forge_env_overrides,
    _apply_guards_env_overrides,
    _apply_notifications_env_overrides,
    _apply_packs_env_overrides,
    _apply_release_env_overrides,
    _apply_review_env_overrides,
    _apply_scars_env_overrides,
    _apply_semgrep_env_overrides,
    _apply_sync_env_overrides,
    _apply_testing_env_overrides,
    _apply_tracker_env_overrides,
    _apply_worker_env_overrides,
    _normalize_ci_config,
    _normalize_env_var_allowlist,
    _normalize_forge_config,
    _normalize_guards_config,
    _normalize_notifications_config,
    _normalize_packs_config,
    _normalize_planning_config,
    _normalize_release_config,
    _normalize_review_config,
    _normalize_scars_config,
    _normalize_semgrep_config,
    _normalize_sync_config,
    _normalize_testing_config,
    _normalize_tracker_config,
    _normalize_workers_config,
    _parse_csv_env,
    _union_path_lists,
    _union_str_lists,
    deep_merge,
    expand_user_path,
)
from lib.config.paths import (
    insert_scar_databases_before_bundled,
    is_plugin_dir,
    resolve_workspace_dir,
)


def _iter_cascaded_config_candidates(
    workspace_paths, agent=None, home_dir=None, allow_cwd_fallback=True
):
  """Builds ordered ``(path, label, layer_kind)`` config candidates from lowest to highest precedence."""
  profile = AgentPathRegistry(home_dir=home_dir).get_profile(agent)
  candidates = []
  seen_paths = set()

  def _add(path, label, layer_kind):
    if not path:
      return
    abs_path = safe_abspath(expand_user_path(path, home_dir=home_dir))
    if abs_path not in seen_paths:
      seen_paths.add(abs_path)
      candidates.append((abs_path, label or abs_path, layer_kind))

  _add(profile.global_config_path, profile.global_config_path, "user_global")

  local_candidates = []
  for ws in workspace_paths or []:
    local_candidates.append(os.path.join(ws, ".workflow", "config.json"))
  if allow_cwd_fallback and not workspace_paths:
    cwd = safe_getcwd()
    if cwd and not is_plugin_dir(cwd):
      local_candidates.append(os.path.join(cwd, ".workflow", "config.json"))

  for local_path in local_candidates:
    if os.path.isfile(local_path):
      _add(local_path, local_path, "project_local")

  return candidates


def _load_cascaded_config_layers(
    workspace_paths, agent=None, home_dir=None, allow_cwd_fallback=True
):
  """Loads existing config files in cascade order and computes merged layers."""
  candidates = _iter_cascaded_config_candidates(
      workspace_paths,
      agent=agent,
      home_dir=home_dir,
      allow_cwd_fallback=allow_cwd_fallback,
  )
  loaded_layers = []
  loaded_sources = []
  db_lists_by_key = {
      "prodDatabases": [],
      "testDatabases": [],
      "prodHosts": [],
  }
  semgrep_lists_by_key = {
      "extraRuleDirs": [],
      "extraConfigs": [],
  }

  loaded_project_local = False
  for cfg_path, label, layer_kind in candidates:
    if layer_kind == "project_local" and loaded_project_local:
      continue
    if not os.path.isfile(cfg_path):
      continue
    try:
      with open(cfg_path, "r", encoding="utf-8") as f:
        loaded = json.load(f)
      if isinstance(loaded, dict):
        if layer_kind == "project_local":
          loaded_project_local = True
        loaded_layers.append((layer_kind, loaded))
        loaded_sources.append((cfg_path, label))
        raw_db = loaded.get("database")
        if isinstance(raw_db, dict):
          for db_key in ("prodDatabases", "testDatabases", "prodHosts"):
            if db_key in raw_db:
              db_lists_by_key[db_key].append(raw_db[db_key])
        raw_semgrep = loaded.get("semgrep")
        if isinstance(raw_semgrep, dict):
          for sg_key in ("extraRuleDirs", "extraConfigs"):
            if sg_key in raw_semgrep:
              semgrep_lists_by_key[sg_key].append(raw_semgrep[sg_key])
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
      pass

  union_db_cfg = {
      db_key: _union_str_lists(*db_lists_by_key[db_key])
      for db_key in ("prodDatabases", "testDatabases", "prodHosts")
  }
  union_semgrep_cfg = {
      "extraRuleDirs": _union_path_lists(
          *semgrep_lists_by_key["extraRuleDirs"], home_dir=home_dir
      ),
      "extraConfigs": _union_str_lists(*semgrep_lists_by_key["extraConfigs"]),
  }
  return loaded_layers, loaded_sources, union_db_cfg, union_semgrep_cfg


def _collect_cascaded_packs_lists(loaded_layers, home_dir=None):
  """Unions ``packs`` list fields across config layers with higher precedence first."""
  enabled_lists = []
  disabled_lists = []
  path_lists = []
  gate_env_lists = []
  for _, layer_data in reversed(loaded_layers):
    raw_packs = layer_data.get("packs")
    if isinstance(raw_packs, dict):
      if "enabled" in raw_packs:
        enabled_lists.append(raw_packs["enabled"])
      if "disabled" in raw_packs:
        disabled_lists.append(raw_packs["disabled"])
      if "paths" in raw_packs:
        path_lists.append(raw_packs["paths"])
      if "gateEnvAllowlist" in raw_packs:
        gate_env_lists.append(raw_packs["gateEnvAllowlist"])
  return {
      "enabled": _union_str_lists(*enabled_lists),
      "disabled": _union_str_lists(*disabled_lists),
      "paths": _union_path_lists(*path_lists, home_dir=home_dir),
      "gateEnvAllowlist": _normalize_env_var_allowlist(*gate_env_lists),
  }


def load_default_config(plugin_root=None):
  """Loads canonical default_config.json from repository, plugin_root, or install root.

  Args:
    plugin_root: Optional Makeflow plugin root directory override.

  Returns:
    Parsed default workflow configuration dictionary.
  """
  if plugin_root:
    candidates = [
        os.path.join(
            safe_abspath(os.path.expanduser(plugin_root)),
            "default_config.json",
        )
    ]
  else:
    candidates = [
        os.path.join(PLUGIN_ROOT, "default_config.json"),
    ]
    cwd = safe_getcwd()
    if cwd:
      candidates.append(os.path.join(cwd, "default_config.json"))
    candidates.append(
        os.path.expanduser(
            "~/.gemini/config/plugins/makeflow/default_config.json"
        )
    )
  for path in candidates:
    if os.path.isfile(path):
      try:
        with open(path, "r", encoding="utf-8") as f:
          data = json.load(f)
        if isinstance(data, dict):
          return data
      except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        pass
  return copy.deepcopy(DEFAULT_WORKFLOW_CONFIG)


@dataclass(frozen=True)
class NotificationsConfigBundle:
  """Immutable cascaded notifications settings paired with per-field base directories.

  Attributes:
    config: Normalized ``notifications`` configuration dictionary.
    sound_base_dir: Base directory for relative ``notifications.soundFile`` paths.
    finish_sound_base_dir: Base directory for relative
      ``notifications.finishSoundFile`` paths.
    log_base_dir: Base directory for relative ``notifications.logFile`` paths.
    source: Human-readable label describing the active config layers and env overrides.
  """

  config: Dict[str, Any]
  sound_base_dir: str
  finish_sound_base_dir: str
  log_base_dir: str
  source: str


def _layer_base_dir(layer_kind: str, cfg_path: str) -> Optional[str]:
  """Returns the declaring base directory for a cascaded config layer."""
  if layer_kind == "user_global":
    return os.path.dirname(cfg_path)
  if layer_kind == "project_local":
    return os.path.dirname(os.path.dirname(cfg_path))
  return None


class WorkflowConfigLoader:
  """Composes ``PathContext`` and an injectable ``env`` mapping to resolve workflow config."""

  def __init__(
      self,
      *,
      context: Optional[PathContext] = None,
      env: Optional[Mapping[str, str]] = None,
  ) -> None:
    """Initializes a workflow configuration loader with optional path and env overrides.

    Args:
      context: Optional bundled ``PathContext`` controlling workspace, agent,
        home directory, and plugin root resolution.
      env: Optional environment variable mapping. Defaults to ``os.environ``.
    """
    self.context = context if context is not None else PathContext()
    self._env = env

  @property
  def env(self) -> Mapping[str, str]:
    """Returns the active environment mapping for override resolution.

    Returns:
      Injected environment mapping or live ``os.environ``.
    """
    return os.environ if self._env is None else self._env

  def get_workflow_config(
      self, workspace_paths: Optional[Sequence[str]] = None
  ) -> Tuple[Dict[str, Any], Optional[str]]:
    """Resolves normalized hook workflow configuration and source label.

    Args:
      workspace_paths: Optional sequence of candidate workspace root paths.

    Returns:
      Tuple of ``(config_dict, source_label)`` where ``source_label`` is
      ``None`` when no config file or environment override applies.
    """
    ctx = self.context
    env_map = self.env
    ws_paths = (
        list(workspace_paths)
        if workspace_paths is not None
        else ([ctx.workspace_dir] if ctx.workspace_dir else [])
    )

    merged_cfg = load_default_config(plugin_root=ctx.plugin_root)
    loaded_layers, loaded_sources, union_db_cfg, union_semgrep_cfg = (
        _load_cascaded_config_layers(
            ws_paths, agent=ctx.agent, home_dir=ctx.home_dir
        )
    )
    for _, layer_data in loaded_layers:
      merged_cfg = deep_merge(merged_cfg, layer_data)

    source = None
    if len(loaded_sources) == 1:
      source = loaded_sources[0][1]
    elif len(loaded_sources) > 1:
      source = " + ".join(label for _, label in loaded_sources)

    workers = _normalize_workers_config(merged_cfg.get("workers"))
    db_cfg = {
        "prodDatabases": list(union_db_cfg["prodDatabases"]),
        "testDatabases": list(union_db_cfg["testDatabases"]),
        "prodHosts": list(union_db_cfg["prodHosts"]),
    }
    scars_cfg = _normalize_scars_config(
        merged_cfg.get("scars"), home_dir=ctx.home_dir
    )
    semgrep_cfg = _normalize_semgrep_config(
        merged_cfg.get("semgrep"), home_dir=ctx.home_dir
    )
    semgrep_cfg["extraRuleDirs"] = _union_path_lists(
        union_semgrep_cfg["extraRuleDirs"],
        semgrep_cfg["extraRuleDirs"],
        home_dir=ctx.home_dir,
    )
    semgrep_cfg["extraConfigs"] = _union_str_lists(
        union_semgrep_cfg["extraConfigs"],
        semgrep_cfg["extraConfigs"],
    )
    packs_cfg = _normalize_packs_config(
        merged_cfg.get("packs"), home_dir=ctx.home_dir
    )
    union_packs_cfg = _collect_cascaded_packs_lists(
        loaded_layers, home_dir=ctx.home_dir
    )
    packs_cfg["enabled"] = _union_str_lists(
        union_packs_cfg["enabled"], packs_cfg["enabled"]
    )
    packs_cfg["disabled"] = _union_str_lists(
        union_packs_cfg["disabled"], packs_cfg["disabled"]
    )
    packs_cfg["paths"] = _union_path_lists(
        union_packs_cfg["paths"], packs_cfg["paths"], home_dir=ctx.home_dir
    )
    packs_cfg["gateEnvAllowlist"] = _normalize_env_var_allowlist(
        union_packs_cfg["gateEnvAllowlist"], packs_cfg["gateEnvAllowlist"]
    )
    ci_cfg = _normalize_ci_config(merged_cfg.get("ci"))
    forge_cfg = _normalize_forge_config(merged_cfg.get("forge"))
    tracker_cfg = _normalize_tracker_config(merged_cfg.get("tracker"))
    review_cfg = _normalize_review_config(merged_cfg.get("review"))
    planning_cfg = _normalize_planning_config(merged_cfg.get("planning"))
    guards_cfg = _normalize_guards_config(merged_cfg.get("guards"))
    release_cfg = _normalize_release_config(merged_cfg.get("release"))
    notifications_cfg = _normalize_notifications_config(
        merged_cfg.get("notifications")
    )
    testing_cfg = _normalize_testing_config(merged_cfg.get("testing"))
    sync_cfg = _normalize_sync_config(merged_cfg.get("sync"))

    env_applied = []
    for env_var, _ in _apply_worker_env_overrides(workers, env=env_map):
      env_applied.append(env_var)

    for env_var, _ in _apply_ci_env_overrides(ci_cfg, env=env_map):
      env_applied.append(env_var)

    for env_var, _ in _apply_forge_env_overrides(forge_cfg, env=env_map):
      env_applied.append(env_var)

    for env_var, _ in _apply_tracker_env_overrides(tracker_cfg, env=env_map):
      env_applied.append(env_var)

    for env_var, _ in _apply_guards_env_overrides(guards_cfg, env=env_map):
      env_applied.append(env_var)

    for env_var, _ in _apply_release_env_overrides(release_cfg, env=env_map):
      env_applied.append(env_var)

    for env_var, _ in _apply_notifications_env_overrides(
        notifications_cfg, env=env_map
    ):
      env_applied.append(env_var)

    for env_var, _ in _apply_review_env_overrides(review_cfg, env=env_map):
      env_applied.append(env_var)

    for env_var, db_key in DB_ENV_MAPPINGS.items():
      val = env_map.get(env_var)
      if val:
        items = [x.strip() for x in val.split(",") if x.strip()]
        if items:
          db_cfg[db_key] = _union_str_lists(db_cfg[db_key], items)
          env_applied.append(env_var)

    env_scar_dbs = _parse_csv_env(SCARS_ENV_VAR, env=env_map)
    if env_scar_dbs:
      first_ws = ws_paths[0] if ws_paths else None
      scars_cfg["databases"] = insert_scar_databases_before_bundled(
          scars_cfg["databases"],
          env_scar_dbs,
          context=replace(ctx, workspace_dir=first_ws),
      )
      env_applied.append(SCARS_ENV_VAR)

    for env_var, _ in _apply_scars_env_overrides(scars_cfg, env=env_map):
      env_applied.append(env_var)

    for env_var, _ in _apply_semgrep_env_overrides(
        semgrep_cfg, env=env_map, home_dir=ctx.home_dir
    ):
      env_applied.append(env_var)

    for env_var, _ in _apply_packs_env_overrides(
        packs_cfg, env=env_map, home_dir=ctx.home_dir
    ):
      env_applied.append(env_var)

    for env_var, _ in _apply_testing_env_overrides(testing_cfg, env=env_map):
      env_applied.append(env_var)

    for env_var, _ in _apply_sync_env_overrides(sync_cfg, env=env_map):
      env_applied.append(env_var)

    state_cfg = {"completedCardAction": "unlink"}
    raw_state = merged_cfg.get("state")
    if isinstance(raw_state, dict):
      action = raw_state.get("completedCardAction")
      if action in ("unlink", "archive"):
        state_cfg["completedCardAction"] = action

    env_card_action = env_map.get("MAKEFILE_WORKFLOW_COMPLETED_CARD_ACTION")
    if env_card_action and env_card_action.strip() in ("unlink", "archive"):
      state_cfg["completedCardAction"] = env_card_action.strip()
      env_applied.append("MAKEFILE_WORKFLOW_COMPLETED_CARD_ACTION")

    env_bdd_mode = env_map.get(PLANNING_BDD_MODE_ENV_VAR)
    if env_bdd_mode is not None:
      cleaned_bdd = env_bdd_mode.strip().lower()
      if cleaned_bdd in VALID_PLANNING_BDD_MODES:
        planning_cfg["bddMode"] = cleaned_bdd
        env_applied.append(PLANNING_BDD_MODE_ENV_VAR)

    if env_applied:
      env_label = "env (" + ", ".join(env_applied) + ")"
      source = (source + " + " + env_label) if source else env_label

    return {
        "workers": workers,
        "review": review_cfg,
        "planning": planning_cfg,
        "ci": ci_cfg,
        "forge": forge_cfg,
        "tracker": tracker_cfg,
        "database": db_cfg,
        "guards": guards_cfg,
        "state": state_cfg,
        "sync": sync_cfg,
        "release": release_cfg,
        "notifications": notifications_cfg,
        "testing": testing_cfg,
        "scars": scars_cfg,
        "semgrep": semgrep_cfg,
        "packs": packs_cfg,
        "configSources": [path for path, _ in loaded_sources],
    }, source

  def load_database_config(
      self, payload: Optional[Mapping[str, Any]] = None
  ) -> Dict[str, Any]:
    """Loads cascaded database isolation rules from global, workspace, and env layers.

    Args:
      payload: Optional hook payload dictionary containing ``workspacePaths``.

    Returns:
      Dictionary with ``prodDatabases``, ``testDatabases``, and ``prodHosts`` lists.
    """
    ctx = self.context
    env_map = self.env
    workspace_paths = (payload or {}).get("workspacePaths") or []
    _, _, union_db_cfg, _ = _load_cascaded_config_layers(
        workspace_paths, agent=ctx.agent, home_dir=ctx.home_dir
    )
    db_cfg = {
        "prodDatabases": list(union_db_cfg["prodDatabases"]),
        "testDatabases": list(union_db_cfg["testDatabases"]),
        "prodHosts": list(union_db_cfg["prodHosts"]),
    }

    for env_var, key in DB_ENV_MAPPINGS.items():
      vals = _parse_csv_env(env_var, env=env_map)
      if vals:
        db_cfg[key] = _union_str_lists(db_cfg[key], vals)

    return db_cfg

  def load_output_limit_mode(
      self, payload: Optional[Mapping[str, Any]] = None
  ) -> str:
    """Loads cascaded ``guards.outputLimitMode`` from global, workspace, and env layers.

    Args:
      payload: Optional hook payload dictionary containing ``workspacePaths``.

    Returns:
      Validated output-limit guard mode (``"approve"``, ``"reason"``, or
      ``"strict"``).
    """
    workspace_paths = (payload or {}).get("workspacePaths") or []
    cfg, _ = self.get_workflow_config(workspace_paths)
    return cfg["guards"]["outputLimitMode"]

  def load_schedule_poll_mode(
      self, payload: Optional[Mapping[str, Any]] = None
  ) -> str:
    """Loads cascaded ``guards.schedulePollMode`` from global, workspace, and env layers.

    Args:
      payload: Optional hook payload dictionary containing ``workspacePaths``.

    Returns:
      Validated schedule-polling guard mode (``"approve"``, ``"reason"``,
      ``"strict"``, or ``"allow"``).
    """
    workspace_paths = (payload or {}).get("workspacePaths") or []
    cfg, _ = self.get_workflow_config(workspace_paths)
    return cfg["guards"]["schedulePollMode"]

  def load_inline_script_mode(
      self, payload: Optional[Mapping[str, Any]] = None
  ) -> str:
    """Loads cascaded ``guards.inlineScriptMode`` from global, workspace, and env layers.

    Args:
      payload: Optional hook payload dictionary containing ``workspacePaths``.

    Returns:
      Validated inline-script guard mode (``"deny"``, ``"warn"``, or
      ``"allow"``).
    """
    workspace_paths = (payload or {}).get("workspacePaths") or []
    cfg, _ = self.get_workflow_config(workspace_paths)
    return cfg["guards"]["inlineScriptMode"]

  def load_large_diff_max_lines(
      self, payload: Optional[Mapping[str, Any]] = None
  ) -> int:
    """Loads cascaded ``guards.largeDiffMaxLines`` from global, workspace, and env layers.

    Args:
      payload: Optional hook payload dictionary containing ``workspacePaths``.

    Returns:
      Validated non-negative integer line threshold where ``0`` disables the
      large-diff guard.
    """
    workspace_paths = (payload or {}).get("workspacePaths") or []
    cfg, _ = self.get_workflow_config(workspace_paths)
    return cfg["guards"]["largeDiffMaxLines"]

  def load_notifications_bundle(
      self, payload: Optional[Mapping[str, Any]] = None
  ) -> NotificationsConfigBundle:
    """Loads cascaded ``notifications`` settings with per-field declaring base dirs.

    Tracks which configuration layer declared ``soundFile``, ``finishSoundFile``,
    and ``logFile`` so relative paths anchor to the declaring config directory
    or workspace root for environment overrides.

    Args:
      payload: Optional hook payload dictionary containing ``workspacePaths``.

    Returns:
      ``NotificationsConfigBundle`` containing normalized settings, per-field
      base directories, and the config source label.
    """
    ctx = self.context
    env_map = self.env
    raw_ws_paths = (payload or {}).get("workspacePaths") or []
    ws_paths = [
        ws.strip()
        for ws in raw_ws_paths
        if isinstance(ws, str) and ws.strip()
    ]
    if not ws_paths and ctx.workspace_dir:
      ws_paths = [ctx.workspace_dir]

    eff_plugin_root = (
        safe_abspath(expand_user_path(ctx.plugin_root, home_dir=ctx.home_dir))
        if ctx.plugin_root
        else PLUGIN_ROOT
    )
    merged_cfg = load_default_config(plugin_root=ctx.plugin_root)
    allow_cwd = ctx.workspace_dir != ""
    loaded_layers, loaded_sources, _, _ = _load_cascaded_config_layers(
        ws_paths,
        agent=ctx.agent,
        home_dir=ctx.home_dir,
        allow_cwd_fallback=allow_cwd,
    )

    sound_base_dir = eff_plugin_root
    finish_sound_base_dir = eff_plugin_root
    log_base_dir = eff_plugin_root
    for (layer_kind, layer_data), (cfg_path, _) in zip(
        loaded_layers, loaded_sources
    ):
      merged_cfg = deep_merge(merged_cfg, layer_data)
      raw_notif = layer_data.get("notifications")
      if not isinstance(raw_notif, dict):
        continue
      decl_base = _layer_base_dir(layer_kind, cfg_path)
      if not decl_base:
        continue
      if isinstance(raw_notif.get("soundFile"), str):
        sound_base_dir = decl_base
      if isinstance(raw_notif.get("finishSoundFile"), str):
        finish_sound_base_dir = decl_base
      if isinstance(raw_notif.get("logFile"), str):
        log_base_dir = decl_base

    notifications_cfg = _normalize_notifications_config(
        merged_cfg.get("notifications")
    )
    env_applied = _apply_notifications_env_overrides(
        notifications_cfg, env=env_map
    )
    env_vars_applied = {var for var, _ in env_applied}
    if ws_paths:
      env_base_dir = safe_abspath(
          expand_user_path(ws_paths[0], home_dir=ctx.home_dir)
      )
    else:
      cwd = safe_getcwd()
      env_base_dir = cwd if cwd else eff_plugin_root
    if NOTIFICATIONS_SOUND_FILE_ENV_VAR in env_vars_applied:
      sound_base_dir = env_base_dir
    if NOTIFICATIONS_FINISH_SOUND_FILE_ENV_VAR in env_vars_applied:
      finish_sound_base_dir = env_base_dir
    if NOTIFICATIONS_LOG_FILE_ENV_VAR in env_vars_applied:
      log_base_dir = env_base_dir

    source = None
    if len(loaded_sources) == 1:
      source = loaded_sources[0][1]
    elif len(loaded_sources) > 1:
      source = " + ".join(label for _, label in loaded_sources)
    if env_applied:
      env_label = "env (" + ", ".join(var for var, _ in env_applied) + ")"
      source = (source + " + " + env_label) if source else env_label
    return NotificationsConfigBundle(
        config=notifications_cfg,
        sound_base_dir=sound_base_dir,
        finish_sound_base_dir=finish_sound_base_dir,
        log_base_dir=log_base_dir,
        source=source or "defaults",
    )

  def load_notifications_config(
      self, payload: Optional[Mapping[str, Any]] = None
  ) -> Tuple[Dict[str, Any], str, str]:
    """Loads cascaded ``notifications`` settings, sound base dir, and source label.

    Tracks which configuration layer declared ``notifications.soundFile`` so
    relative paths anchor to the user-global config directory when set in
    user-global config, or to the workspace root when set in project-local
    ``.workflow/config.json`` or ``MAKEFILE_WORKFLOW_NOTIFICATIONS_SOUND_FILE``.

    Args:
      payload: Optional hook payload dictionary containing ``workspacePaths``.

    Returns:
      Tuple of ``(notifications_dict, sound_base_dir, config_source_label)``.
    """
    bundle = self.load_notifications_bundle(payload)
    return bundle.config, bundle.sound_base_dir, bundle.source

  def resolve_workflow_config(self) -> Dict[str, Any]:
    """Resolves full cascaded workflow configuration.

    Returns:
      Normalized workflow configuration dictionary including ``configSource``,
      ``configSources``, ``envOverrides``, and ``scars``.
    """
    ctx = self.context
    env_map = self.env
    allow_cwd_fallback = ctx.workspace_dir != ""
    ws = (
        ctx.workspace_dir
        if ctx.workspace_dir is not None
        else resolve_workspace_dir({}, env=env_map)
    )
    ws_list = [ws] if ws else []

    config = load_default_config(plugin_root=ctx.plugin_root)
    loaded_layers, loaded_sources, union_db_cfg, union_semgrep_cfg = (
        _load_cascaded_config_layers(
            ws_list,
            agent=ctx.agent,
            home_dir=ctx.home_dir,
            allow_cwd_fallback=allow_cwd_fallback,
        )
    )
    for _, layer_data in loaded_layers:
      config = deep_merge(config, layer_data)

    config["database"] = {
        "prodDatabases": list(union_db_cfg["prodDatabases"]),
        "testDatabases": list(union_db_cfg["testDatabases"]),
        "prodHosts": list(union_db_cfg["prodHosts"]),
    }
    config["scars"] = _normalize_scars_config(
        config.get("scars"), home_dir=ctx.home_dir
    )
    default_semgrep = _normalize_semgrep_config(
        config.get("semgrep"), home_dir=ctx.home_dir
    )
    config["semgrep"] = {
        "extraRuleDirs": _union_path_lists(
            union_semgrep_cfg["extraRuleDirs"],
            default_semgrep["extraRuleDirs"],
            home_dir=ctx.home_dir,
        ),
        "extraConfigs": _union_str_lists(
            union_semgrep_cfg["extraConfigs"],
            default_semgrep["extraConfigs"],
        ),
        "enablePro": default_semgrep["enablePro"],
        "jobs": default_semgrep["jobs"],
        "maxConcurrentRuns": default_semgrep["maxConcurrentRuns"],
        "ruleTimeoutSeconds": default_semgrep["ruleTimeoutSeconds"],
        "lockWaitSeconds": default_semgrep["lockWaitSeconds"],
    }
    default_packs = _normalize_packs_config(
        config.get("packs"), home_dir=ctx.home_dir
    )
    union_packs_cfg = _collect_cascaded_packs_lists(
        loaded_layers, home_dir=ctx.home_dir
    )
    config["packs"] = {
        "enabled": _union_str_lists(
            union_packs_cfg["enabled"], default_packs["enabled"]
        ),
        "disabled": _union_str_lists(
            union_packs_cfg["disabled"], default_packs["disabled"]
        ),
        "paths": _union_path_lists(
            union_packs_cfg["paths"],
            default_packs["paths"],
            home_dir=ctx.home_dir,
        ),
        "enforcement": default_packs["enforcement"],
        "gateEnvAllowlist": _normalize_env_var_allowlist(
            union_packs_cfg["gateEnvAllowlist"],
            default_packs["gateEnvAllowlist"],
        ),
        "overrides": default_packs["overrides"],
    }
    config["configSources"] = [path for path, _ in loaded_sources]
    config["configSource"] = (
        loaded_sources[-1][0] if loaded_sources else "defaults"
    )
    config["envOverrides"] = []

    config["workers"] = _normalize_workers_config(config.get("workers"))
    config.pop("models", None)
    config["ci"] = _normalize_ci_config(config.get("ci"))
    config["forge"] = _normalize_forge_config(config.get("forge"))
    config["tracker"] = _normalize_tracker_config(config.get("tracker"))
    config["review"] = _normalize_review_config(config.get("review"))
    config["planning"] = _normalize_planning_config(config.get("planning"))
    config["guards"] = _normalize_guards_config(config.get("guards"))
    config["release"] = _normalize_release_config(config.get("release"))
    config["notifications"] = _normalize_notifications_config(
        config.get("notifications")
    )
    config["testing"] = _normalize_testing_config(config.get("testing"))
    config["sync"] = _normalize_sync_config(config.get("sync"))

    for env_var, val in _apply_worker_env_overrides(
        config["workers"], env=env_map
    ):
      config["envOverrides"].append(f"{env_var}={val}")

    for env_var, db_key in DB_ENV_MAPPINGS.items():
      vals = _parse_csv_env(env_var, env=env_map)
      if vals:
        config["database"][db_key] = _union_str_lists(
            config["database"][db_key], vals
        )
        config["envOverrides"].append(f"{env_var}={','.join(vals)}")

    env_scar_dbs = _parse_csv_env(SCARS_ENV_VAR, env=env_map)
    if env_scar_dbs:
      config["scars"]["databases"] = insert_scar_databases_before_bundled(
          config["scars"]["databases"],
          env_scar_dbs,
          context=replace(ctx, workspace_dir=ws),
      )
      config["envOverrides"].append(
          f"{SCARS_ENV_VAR}={','.join(env_scar_dbs)}"
      )

    for env_var, val in _apply_scars_env_overrides(
        config["scars"], env=env_map
    ):
      config["envOverrides"].append(f"{env_var}={val}")

    for env_var, val in _apply_semgrep_env_overrides(
        config["semgrep"], env=env_map, home_dir=ctx.home_dir
    ):
      config["envOverrides"].append(f"{env_var}={val}")

    for env_var, val in _apply_packs_env_overrides(
        config["packs"], env=env_map, home_dir=ctx.home_dir
    ):
      config["envOverrides"].append(f"{env_var}={val}")

    for env_var, val in _apply_testing_env_overrides(
        config["testing"], env=env_map
    ):
      config["envOverrides"].append(f"{env_var}={val}")

    for env_var, val in _apply_sync_env_overrides(config["sync"], env=env_map):
      config["envOverrides"].append(f"{env_var}={val}")

    for env_var, num in _apply_ci_env_overrides(config["ci"], env=env_map):
      config["envOverrides"].append(f"{env_var}={num}")

    for env_var, val in _apply_forge_env_overrides(config["forge"], env=env_map):
      config["envOverrides"].append(f"{env_var}={val}")

    for env_var, val in _apply_tracker_env_overrides(
        config["tracker"], env=env_map
    ):
      config["envOverrides"].append(f"{env_var}={val}")

    for env_var, flag in _apply_release_env_overrides(
        config["release"], env=env_map
    ):
      config["envOverrides"].append(f"{env_var}={flag}")

    for env_var, val in _apply_notifications_env_overrides(
        config["notifications"], env=env_map
    ):
      config["envOverrides"].append(f"{env_var}={val}")

    for env_var, val in _apply_review_env_overrides(
        config["review"], env=env_map
    ):
      config["envOverrides"].append(f"{env_var}={val}")

    for env_var, val in _apply_guards_env_overrides(
        config["guards"], env=env_map
    ):
      config["envOverrides"].append(f"{env_var}={val}")

    if "state" not in config or not isinstance(config["state"], dict):
      config["state"] = {"completedCardAction": "unlink"}
    else:
      action = config["state"].get("completedCardAction", "unlink")
      if action not in ("unlink", "archive"):
        action = "unlink"
      config["state"]["completedCardAction"] = action

    env_card_action = env_map.get("MAKEFILE_WORKFLOW_COMPLETED_CARD_ACTION")
    if env_card_action and env_card_action.strip() in ("unlink", "archive"):
      config["state"]["completedCardAction"] = env_card_action.strip()
      config["envOverrides"].append(
          f"MAKEFILE_WORKFLOW_COMPLETED_CARD_ACTION={env_card_action.strip()}"
      )

    env_bdd_mode = env_map.get(PLANNING_BDD_MODE_ENV_VAR)
    if env_bdd_mode is not None:
      cleaned_bdd = env_bdd_mode.strip().lower()
      if cleaned_bdd in VALID_PLANNING_BDD_MODES:
        config["planning"]["bddMode"] = cleaned_bdd
        config["envOverrides"].append(
            f"{PLANNING_BDD_MODE_ENV_VAR}={cleaned_bdd}"
        )

    return config


def get_workflow_config(
    workspace_paths, agent=None, home_dir=None, plugin_root=None
):
  """Resolves normalized hook workflow configuration and source label.

  Cascades ``default_config.json`` -> active agent user-global ``config.json``
  -> project-local ``.workflow/config.json`` -> environment overrides.

  Args:
    workspace_paths: List of candidate workspace root paths.
    agent: Optional active agent override.
    home_dir: Optional home directory override for isolated testing.
    plugin_root: Optional plugin root directory override.

  Returns:
    Tuple of ``(config_dict, source_label)`` where ``source_label`` is ``None``
    when no config file or environment override applies.
  """
  ctx = PathContext(agent=agent, home_dir=home_dir, plugin_root=plugin_root)
  return WorkflowConfigLoader(context=ctx).get_workflow_config(workspace_paths)


def load_database_config(payload, agent=None, home_dir=None):
  """Loads cascaded database isolation rules from global config, workspace config, and env.

  Args:
    payload: Hook payload dictionary containing optional ``workspacePaths``.
    agent: Optional agent profile name for resolving user-global config.
    home_dir: Optional home directory override for tests.

  Returns:
    Dictionary with ``prodDatabases``, ``testDatabases``, and ``prodHosts`` lists.
  """
  ctx = PathContext(agent=agent, home_dir=home_dir)
  return WorkflowConfigLoader(context=ctx).load_database_config(payload)


def load_output_limit_mode(payload=None, agent=None, home_dir=None) -> str:
  """Loads cascaded ``guards.outputLimitMode`` from global config, workspace config, and env.

  Args:
    payload: Optional hook payload dictionary containing ``workspacePaths``.
    agent: Optional agent profile name for resolving user-global config.
    home_dir: Optional home directory override for tests.

  Returns:
    Validated guard mode string (``"approve"``, ``"reason"``, or ``"strict"``).
  """
  ctx = PathContext(agent=agent, home_dir=home_dir)
  return WorkflowConfigLoader(context=ctx).load_output_limit_mode(payload)


def load_schedule_poll_mode(payload=None, agent=None, home_dir=None) -> str:
  """Loads cascaded ``guards.schedulePollMode`` from global config, workspace config, and env.

  Args:
    payload: Optional hook payload dictionary containing ``workspacePaths``.
    agent: Optional agent profile name for resolving user-global config.
    home_dir: Optional home directory override for tests.

  Returns:
    Validated guard mode string (``"approve"``, ``"reason"``, ``"strict"``, or
    ``"allow"``).
  """
  ctx = PathContext(agent=agent, home_dir=home_dir)
  return WorkflowConfigLoader(context=ctx).load_schedule_poll_mode(payload)


def load_inline_script_mode(payload=None, agent=None, home_dir=None) -> str:
  """Loads cascaded ``guards.inlineScriptMode`` from global config, workspace config, and env.

  Args:
    payload: Optional hook payload dictionary containing ``workspacePaths``.
    agent: Optional agent profile name for resolving user-global config.
    home_dir: Optional home directory override for tests.

  Returns:
    Validated guard mode string (``"deny"``, ``"warn"``, or ``"allow"``).
  """
  ctx = PathContext(agent=agent, home_dir=home_dir)
  return WorkflowConfigLoader(context=ctx).load_inline_script_mode(payload)


def load_large_diff_max_lines(payload=None, agent=None, home_dir=None) -> int:
  """Loads cascaded ``guards.largeDiffMaxLines`` from global config, workspace config, and env.

  Args:
    payload: Optional hook payload dictionary containing ``workspacePaths``.
    agent: Optional agent profile name for resolving user-global config.
    home_dir: Optional home directory override for tests.

  Returns:
    Validated non-negative integer line threshold (``0`` disables the guard).
  """
  ctx = PathContext(agent=agent, home_dir=home_dir)
  return WorkflowConfigLoader(context=ctx).load_large_diff_max_lines(payload)


def load_notifications_bundle(
    payload=None,
    agent=None,
    home_dir=None,
    plugin_root=None,
    workspace_dir=None,
    *,
    env: Optional[Mapping[str, str]] = None,
) -> NotificationsConfigBundle:
  """Loads cascaded ``notifications`` settings with per-field base directories.

  Args:
    payload: Optional hook payload dictionary containing ``workspacePaths``.
    agent: Optional agent profile name for resolving user-global config.
    home_dir: Optional home directory override for tests.
    plugin_root: Optional Makeflow plugin root directory override.
    workspace_dir: Optional workspace directory override.
    env: Optional environment mapping override.

  Returns:
    ``NotificationsConfigBundle`` with normalized settings, per-field base
    directories, and the active config source label.
  """
  ctx = PathContext(
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  return WorkflowConfigLoader(context=ctx, env=env).load_notifications_bundle(
      payload
  )


def load_notifications_config(
    payload=None,
    agent=None,
    home_dir=None,
    plugin_root=None,
    workspace_dir=None,
    *,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Dict[str, Any], str, str]:
  """Loads cascaded ``notifications`` settings, declaring base dir, and source label.

  Args:
    payload: Optional hook payload dictionary containing ``workspacePaths``.
    agent: Optional agent profile name for resolving user-global config.
    home_dir: Optional home directory override for tests.
    plugin_root: Optional Makeflow plugin root directory override.
    workspace_dir: Optional workspace directory override.
    env: Optional environment mapping override.

  Returns:
    Tuple of ``(notifications_dict, sound_base_dir, config_source_label)``.
  """
  ctx = PathContext(
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  return WorkflowConfigLoader(context=ctx, env=env).load_notifications_config(
      payload
  )


def resolve_workflow_config(
    workspace_dir=None,
    agent=None,
    home_dir=None,
    plugin_root=None,
    *,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
):
  """Resolves cascaded workflow configuration from global, workspace, and env layers.

  Precedence order:
    ``default_config.json`` -> active agent user-global ``config.json`` ->
    project-local ``.workflow/config.json`` -> ``MAKEFILE_WORKFLOW_*``
    environment variables.

  Args:
    workspace_dir: Optional project root directory path.
    agent: Optional active agent override.
    home_dir: Optional home directory override for isolated testing.
    plugin_root: Optional plugin root directory override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment mapping override.

  Returns:
    Normalized workflow configuration dictionary including ``configSource``,
    ``configSources``, ``envOverrides``, and ``scars``.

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
  return WorkflowConfigLoader(context=ctx, env=env).resolve_workflow_config()

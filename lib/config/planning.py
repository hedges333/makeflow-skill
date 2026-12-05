"""Target 15 planning BDD mode helpers and atomic JSON persistence (GH-317).

Determines whether Target 15 must prompt for ``planning.bddMode`` and writes
selected modes atomically to project-local or user-global JSON configuration
files.
"""

import json
import os
import tempfile
from typing import Any, Dict, List, Optional

from lib.config.agent_paths import AgentPathRegistry
from lib.config.defaults import (
    CONCRETE_PLANNING_BDD_MODES,
    VALID_PLANNING_BDD_MODES,
)
from lib.config.normalizers import expand_user_path


def should_prompt_planning_bdd_mode(mode: Any) -> bool:
  """Returns whether Target 15 must prompt for a BDD mode in this turn.

  Concrete execution modes in ``CONCRETE_PLANNING_BDD_MODES`` run directly
  without prompting. Unset values (``""``), ``"ask"``, non-strings, and
  unrecognized values require prompting.

  Args:
    mode: Resolved or raw ``planning.bddMode`` value.

  Returns:
    ``False`` if ``mode`` normalizes to a concrete auto-run mode; ``True``
    otherwise.
  """
  cleaned = mode.strip().lower() if isinstance(mode, str) else ""
  return cleaned not in CONCRETE_PLANNING_BDD_MODES


def _write_planning_mode_to_file(config_path: str, mode: str) -> str:
  """Updates ``planning.bddMode`` in one JSON config file atomically."""
  abs_cfg = os.path.abspath(os.path.expanduser(config_path))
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

  planning_section = data.get("planning")
  if not isinstance(planning_section, dict):
    planning_section = {}
    data["planning"] = planning_section
  planning_section["bddMode"] = mode

  parent_dir = os.path.dirname(abs_cfg)
  os.makedirs(parent_dir, exist_ok=True)
  tmp_path: Optional[str] = None
  try:
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=parent_dir,
        prefix=".tmp_makeflow_cfg_",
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


def save_planning_bdd_mode(
    mode: str,
    scope: str,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
) -> Dict[str, Any]:
  """Persists ``planning.bddMode`` to ``user-global``, ``project-local``, or ``both``.

  Args:
    mode: BDD mode string (``adaptive``, ``full_gherkin``, ``planning_only``,
      or ``ask``).
    scope: Storage scope (``user-global``, ``project-local``, or ``both``).
    workspace_dir: Project root path (required for ``project-local`` and
      ``both`` scopes).
    agent: Optional agent name override for user-global config lookup.
    home_dir: Optional home directory override for isolated testing.

  Returns:
    Dictionary with ``bddMode``, ``scope``, and ``updatedFiles``.

  Raises:
    ValueError: If ``mode``, ``scope``, or required ``workspace_dir`` is invalid.
  """
  clean_mode = str(mode or "").strip().lower()
  if clean_mode not in VALID_PLANNING_BDD_MODES:
    valid = ", ".join(VALID_PLANNING_BDD_MODES)
    raise ValueError(
        f"Unsupported planning.bddMode '{mode}'. Expected one of: {valid}."
    )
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
      _write_planning_mode_to_file(cfg_path, clean_mode)
      for cfg_path in targets
  ]
  return {
      "bddMode": clean_mode,
      "scope": clean_scope,
      "updatedFiles": updated_files,
  }

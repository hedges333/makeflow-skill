"""SessionStart hook runner implementing BaseScript (SCAR-ARCH-0005).

Reads Memento state cards and user configuration from the active workspace
and emits a JSON system message payload for Antigravity SessionStart hooks.
"""

import json
from typing import Any, Dict, List, Optional, Sequence, TextIO, Tuple

from lib.active_state import list_state_card_files
from lib.config.agent_paths import safe_getcwd
from lib.base_script import BaseScript, SilentArgumentParser
from lib.config import (
    find_state_dir,
    get_workflow_config,
    is_plugin_dir,
    is_ticket_active,
)
from lib.gnu_make import format_missing_gnu_make_guidance, resolve_gnu_make
from lib.hook_io import (
    extract_hook_workspace_context,
    format_system_message_payload,
    read_hook_payload,
)
from lib.parking_state import ParkingStateStore, format_parking_status_label
from lib.reference_manuals import (
    ManualBreadcrumbs,
    extract_critic_mode,
    resolve_target_breadcrumbs,
)
from lib.state_reports import ARCHAEOLOGY_JSON_FILENAME, load_json_report
from lib.gates.workflow_gates import refresh_state_makefile_if_ignored


def _format_worker_summary(
    workers: Dict[str, Any], role: str, default_mode: str = "supervisor"
) -> str:
  """Formats one worker role summary as ``mode`` or ``mode/model``.

  Args:
    workers: Normalized ``workers`` configuration mapping.
    role: Canonical worker role name.
    default_mode: Fallback mode when ``role`` is missing or malformed.

  Returns:
    Concise label such as ``supervisor`` or ``subagent/inherit``.
  """
  spec = workers.get(role) if isinstance(workers, dict) else None
  if not isinstance(spec, dict):
    return default_mode
  mode = spec.get("mode", default_mode)
  model = spec.get("model")
  if mode == "subagent":
    return f"{mode}/{model or 'inherit'}"
  if isinstance(model, str) and model:
    return f"{mode}/{model}"
  return str(mode)


def set_dynamic_terminal_title(repo_root: str) -> None:
  """Sets the dynamic terminal title for an active ticket workspace.

  Writes escape bytes directly to the controlling TTY without writing to
  stdout (GH-565). Ignores missing terminal title module or terminal I/O
  errors while letting unexpected programming errors propagate.

  Args:
    repo_root: Absolute or relative workspace root directory.
  """
  try:
    from lib.terminal_title import set_terminal_title

    set_terminal_title(repo_root=repo_root, direct_tty_only=True)
  except (ImportError, OSError):
    pass


class SessionStartScript(BaseScript):
  """CLI runner for the Makeflow SessionStart hook (SCAR-ARCH-0005)."""

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI flags without consuming stdin.

    Args:
      args: Optional list of CLI arguments. Defaults to an empty list when None.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="session_start.py",
        description=(
            "SessionStart hook runner that restores Makeflow Memento state "
            "cards and workflow configuration from a JSON payload on stdin."
        ),
    )
    parser.parse_args(self.raw_args)

  def _read_payload(self) -> Dict[str, Any]:
    """Reads and decodes the JSON hook payload from ``self.stdin``.

    Returns:
      Decoded dictionary payload, or an empty dictionary when stdin is blank
      or decodes to a non-dict JSON value.
    """
    return read_hook_payload(self.stdin)

  def _resolve_breadcrumbs(
      self,
      state_dir: str,
      is_active: bool,
      workers: Dict[str, Any],
  ) -> ManualBreadcrumbs:
    """Resolves active-target or T00 intake breadcrumbs for SessionStart."""
    target = "T00"
    if is_active and state_dir:
      from lib.gates.state_machine import infer_current_target

      target = infer_current_target(state_dir)
      if target == "T00":
        parking = ParkingStateStore(state_dir).load()
        if parking is not None and parking.parked:
          target = "T70"

    critic_mode = extract_critic_mode({"workers": workers})

    detected_languages: List[str] = []
    if target == "T15" and state_dir:
      arch = load_json_report(state_dir, ARCHAEOLOGY_JSON_FILENAME)
      if isinstance(arch, dict) and isinstance(arch.get("subprojects"), list):
        detected_languages = [
            str(item) for item in arch["subprojects"] if isinstance(item, str)
        ]

    return resolve_target_breadcrumbs(
        target,
        critic_mode=critic_mode,
        detected_languages=detected_languages,
    )

  def _build_notes_and_breadcrumbs(
      self, workspace_paths: List[str], artifact_dir: str
  ) -> Tuple[List[str], ManualBreadcrumbs]:
    """Refreshes ignored state Makefiles and builds SessionStart notes and breadcrumbs."""
    if workspace_paths:
      candidate_roots = workspace_paths
    else:
      cwd = safe_getcwd()
      candidate_roots = [cwd] if (cwd and not is_plugin_dir(cwd)) else []
    for root in candidate_roots:
      refresh_state_makefile_if_ignored(root)

    state_dir = find_state_dir(workspace_paths, artifact_dir)
    cfg, cfg_source = get_workflow_config(workspace_paths)
    workers = cfg.get("workers") if isinstance(cfg.get("workers"), dict) else {}
    critic_summary = _format_worker_summary(
        workers, "adversarial-critic", default_mode="subagent"
    )
    arch_summary = _format_worker_summary(workers, "archaeology-worker")
    tdd_summary = _format_worker_summary(workers, "tdd-worker")
    triage_summary = _format_worker_summary(workers, "triage-worker")

    active_ticket = is_ticket_active(state_dir)
    breadcrumbs = self._resolve_breadcrumbs(state_dir, active_ticket, workers)

    notes: List[str] = []
    if active_ticket:
      state_files = list_state_card_files(state_dir)
      notes.append(
          f"Makefile Workflow found active ticket state ({len(state_files)} "
          f"state card(s)) in {state_dir}. Call workflow_get_state at Target "
          "00 (read-init-d) to restore compact JSON state before taking new "
          "action."
      )
      parking = ParkingStateStore(state_dir).load()
      if parking is not None and parking.parked:
        label = format_parking_status_label(parking)
        pr_info = f" (PR #{parking.pr_number})" if parking.pr_number else ""
        notes.append(
            f"Session Status: {label}{pr_info}. Run "
            "'make -f .workflow/state/Makefile resume-parked' at Target 00 "
            "to re-check status."
        )
      ws_root = workspace_paths[0] if workspace_paths else safe_getcwd()
      if ws_root:
        set_dynamic_terminal_title(ws_root)
    else:
      notes.append(
          "Makefile Workflow: Workspace is clean and ready for Target 10 intake."
      )

    notes.append(breadcrumbs.format_inline())

    if cfg_source:
      ci_cfg = cfg.get("ci") if isinstance(cfg.get("ci"), dict) else {}
      quiescence_sec = ci_cfg.get("quiescenceSeconds", 180)
      poll_interval_sec = ci_cfg.get("pollIntervalSeconds", 30)
      ci_summary = (
          f", ci.quiescence={quiescence_sec}s, ci.poll={poll_interval_sec}s"
      )
      db_cfg = (
          cfg.get("database") if isinstance(cfg.get("database"), dict) else {}
      )
      prod_dbs = db_cfg.get("prodDatabases") or []
      test_dbs = db_cfg.get("testDatabases") or []
      prod_hosts = db_cfg.get("prodHosts") or []
      db_summary = ""
      if prod_dbs or test_dbs or prod_hosts:
        db_summary = (
            f", prodDatabases={prod_dbs}, testDatabases={test_dbs}, "
            f"prodHosts={prod_hosts}"
        )
      notes.append(
          f"Makefile Workflow loaded configuration from {cfg_source} "
          f"(critic={critic_summary}, arch={arch_summary}, tdd={tdd_summary}, "
          f"triage={triage_summary}{ci_summary}{db_summary})."
      )

    if resolve_gnu_make() is None:
      notes.append(
          f"WARNING: {format_missing_gnu_make_guidance('Makeflow Makefile gates')}"
      )

    ws_for_tools = (
        workspace_paths[0]
        if workspace_paths
        else (candidate_roots[0] if candidate_roots else None)
    )
    try:
      from lib.optional_tools import build_optional_tools_warning

      optional_tools_note = build_optional_tools_warning(
          workspace_root=ws_for_tools
      )
    except ImportError:
      optional_tools_note = None
    if optional_tools_note:
      notes.append(optional_tools_note)

    return notes, breadcrumbs

  def _build_notes(
      self, workspace_paths: List[str], artifact_dir: str
  ) -> List[str]:
    """Refreshes ignored state Makefiles and builds SessionStart system notes.

    Args:
      workspace_paths: Non-empty workspace root directories from the payload.
      artifact_dir: Optional artifact directory path from the payload.

    Returns:
      List of human-readable status note strings to inject into the session.
    """
    notes, _ = self._build_notes_and_breadcrumbs(workspace_paths, artifact_dir)
    return notes

  def run(self) -> int:
    """Executes the SessionStart hook fail-open lifecycle.

    Returns:
      Always returns ``0`` so hook errors never block session startup.
    """
    try:
      payload = self._read_payload()
      workspace_paths, artifact_dir = extract_hook_workspace_context(payload)

      notes, breadcrumbs = self._build_notes_and_breadcrumbs(
          workspace_paths, artifact_dir
      )
      if notes:
        output = format_system_message_payload(" ".join(notes))
        output.update(breadcrumbs.to_dict())
        self.stdout.write(json.dumps(output) + "\n")
        return 0

      self.stdout.write(json.dumps({}) + "\n")
      return 0
    except Exception:
      self.stdout.write(json.dumps({}) + "\n")
      return 0


def main(
    args: Optional[Sequence[str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
) -> int:
  """Executes ``SessionStartScript`` with explicit or default streams.

  Defaults ``args`` to ``[]`` when omitted so direct Python callers (such as
  unit tests) do not accidentally parse test-runner flags from ``sys.argv``.

  Args:
    args: Optional CLI arguments sequence. Defaults to ``[]``.
    stdout: Optional output stream. Defaults to ``sys.stdout``.
    stderr: Optional error stream. Defaults to ``sys.stderr``.
    stdin: Optional input stream. Defaults to ``sys.stdin``.

  Returns:
    Integer exit code returned by ``SessionStartScript.execute()``.
  """
  return SessionStartScript().execute(
      args=[] if args is None else list(args),
      stdout=stdout,
      stderr=stderr,
      stdin=stdin,
  )

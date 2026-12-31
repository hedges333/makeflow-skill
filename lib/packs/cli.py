"""BaseScript CLI controller for managing Scar Packs (GH-683, SCAR-ARCH-0005).

Implements subcommands behind the thin ``scripts/scar_pack.py`` wrapper without
calling ``sys.exit()`` inside business logic.
"""

import argparse
import json
from typing import List, Optional

from lib.base_script import BaseScript, SilentArgumentParser
from lib.config.agent_paths import safe_getcwd
from lib.config.defaults import VALID_PACKS_ENFORCEMENT_MODES
from lib.packs.freshness import (
    check_packs_freshness,
    format_freshness_report,
)
from lib.packs.management import (
    VALID_ACTIVATION_SCOPES,
    build_pack_scars,
    compute_pack_coverage,
    evaluate_pack_automation_candidates,
    format_coverage_matrix,
    format_pack_automation_candidates,
    format_pack_list_table,
    format_validation_report,
    init_pack_skeleton,
    list_installed_packs,
    set_pack_activation,
    validate_pack_directory,
)
from lib.packs.manifest import VALID_PACK_KINDS, PackValidationError
from lib.scars.automation import VALID_AUTOMATION_SORT_KEYS


def _require_non_blank_optional_path(value: Optional[str], flag_name: str) -> Optional[str]:
  """Rejects explicit empty or whitespace-only CLI path values (SCAR-API-0011)."""
  if value is None:
    return None
  cleaned = value.strip()
  if not cleaned:
    raise PackValidationError(
        f"CLI option '{flag_name}' must not be blank when explicitly provided."
    )
  return cleaned


class ScarPackScript(BaseScript):
  """BaseScript CLI for discovering, activating, building, validating, and auditing Scar Packs."""

  def __init__(self) -> None:
    """Initializes default parsed CLI argument state."""
    super().__init__()
    self.parsed: Optional[argparse.Namespace] = None

  def _build_parser(self) -> SilentArgumentParser:
    """Constructs the argument parser for ``scar_pack.py`` subcommands."""
    parser = SilentArgumentParser(
        prog="scar_pack.py",
        description=(
            "Manage Makeflow Scar Packs (list, enable, disable, init, validate, "
            "build, coverage, check-freshness, automation-candidates)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def _add_context_flags(p: argparse.ArgumentParser, *, include_state: bool = False) -> None:
      p.add_argument("--workspace", default=None, help="Repository root directory (defaults to CWD).")
      p.add_argument("--home", default=None, help="Home directory override.")
      p.add_argument("--plugin-root", default=None, help="Makeflow plugin root override.")
      p.add_argument("--agent", default=None, help="Active agent profile override.")
      if include_state:
        p.add_argument("--state-dir", default=None, help="Workflow state directory override.")

    p_list = sub.add_parser("list", help="Discover and list installed and configured Scar Packs.")
    p_list.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON output.")
    _add_context_flags(p_list, include_state=True)

    p_enable = sub.add_parser("enable", help="Enable a Scar Pack at project, global, or ticket scope.")
    p_enable.add_argument("pack_id", help="Canonical lowercase Scar Pack ID.")
    p_enable.add_argument(
        "--scope",
        choices=VALID_ACTIVATION_SCOPES,
        default="project",
        help="Target configuration scope (project, global, or ticket).",
    )
    p_enable.add_argument(
        "--enforcement",
        choices=VALID_PACKS_ENFORCEMENT_MODES,
        default=None,
        help="Optional per-pack enforcement override (strict or advisory).",
    )
    p_enable.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON output.")
    _add_context_flags(p_enable, include_state=True)

    p_disable = sub.add_parser("disable", help="Disable a Scar Pack at project, global, or ticket scope.")
    p_disable.add_argument("pack_id", help="Canonical lowercase Scar Pack ID.")
    p_disable.add_argument(
        "--scope",
        choices=VALID_ACTIVATION_SCOPES,
        default="project",
        help="Target configuration scope (project, global, or ticket).",
    )
    p_disable.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON output.")
    _add_context_flags(p_disable, include_state=True)

    p_init = sub.add_parser("init", help="Scaffold a valid Scar Pack directory skeleton.")
    p_init.add_argument("pack_dir", help="Destination directory for the new Scar Pack.")
    p_init.add_argument(
        "--kind",
        choices=VALID_PACK_KINDS,
        default="compliance",
        help="Pack kind (compliance, application_mcp, or domain).",
    )
    p_init.add_argument("--id", dest="pack_id", default=None, help="Optional canonical pack ID slug.")
    p_init.add_argument("--name", default=None, help="Optional human-readable pack name.")
    p_init.add_argument(
        "--languages",
        default="python",
        help="Comma-separated canonical pack languages (default: python; may be empty for application_mcp packs with --applications).",
    )
    p_init.add_argument(
        "--applications",
        default="",
        help="Optional comma-separated lowercase target application slugs (for example 'blender' or 'godot').",
    )
    p_init.add_argument("--license", dest="license_id", default="MIT", help="SPDX or proprietary license string.")
    p_init.add_argument("--force", action="store_true", help="Overwrite an existing pack.json.")
    p_init.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON output.")

    p_validate = sub.add_parser("validate", help="Validate manifest, watchlist, Semgrep rules, scars, gates, and SQLite parity.")
    p_validate.add_argument("pack_dir", help="Path to the Scar Pack directory.")
    p_validate.add_argument("--workspace", default=None, help="Optional repo root checked for .venv/bin/semgrep.")
    p_validate.add_argument("--skip-semgrep", action="store_true", help="Skip offline semgrep scan compilation.")
    p_validate.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON output.")

    p_build = sub.add_parser("build", help="Compile <dir>/scars/*.json into <dir>/scars_registry.db.")
    p_build.add_argument("pack_dir", help="Path to the Scar Pack directory.")
    p_build.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON output.")

    p_cov = sub.add_parser("coverage", help="Print Language x Pack polyglot enforcement coverage matrix.")
    p_cov.add_argument("--pack-dir", action="append", default=[], help="Additional pack directory to include.")
    p_cov.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON output.")
    _add_context_flags(p_cov, include_state=True)

    p_fresh = sub.add_parser(
        "check-freshness",
        help="Run zero-LLM upstream watchlist freshness checks on one or more pack directories.",
    )
    p_fresh.add_argument("pack_dirs", nargs="+", help="One or more Scar Pack directories.")
    p_fresh.add_argument(
        "--update-snapshot",
        action="store_true",
        help="Atomically refresh stored release tags, doc hashes, and last_verified_at.",
    )
    p_fresh.add_argument(
        "--today",
        default=None,
        help="Optional ISO-8601 UTC date override (YYYY-MM-DD).",
    )
    p_fresh.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="HTTP and probe timeout in seconds (default: 15.0).",
    )
    p_fresh.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON output.")

    p_ac = sub.add_parser(
        "automation-candidates",
        help="Rank non-enforced active pack scars by cumulative exposure and citation telemetry.",
    )
    p_ac.add_argument("pack_dir", help="Path to the Scar Pack directory.")
    p_ac.add_argument(
        "--threshold",
        type=int,
        default=None,
        help="Optional positive integer exposure threshold override.",
    )
    p_ac.add_argument(
        "--min-cited",
        dest="min_cited",
        type=int,
        default=0,
        help="Minimum N_cited count required to include a scar (default: 0).",
    )
    p_ac.add_argument(
        "--sort",
        choices=VALID_AUTOMATION_SORT_KEYS,
        default="exposed",
        help="Sort order: exposed (default), cited, or regressions.",
    )
    p_ac.add_argument(
        "--telemetry-db",
        default=None,
        help="Optional explicit scar_telemetry.db path.",
    )
    p_ac.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON output.")
    _add_context_flags(p_ac, include_state=False)

    return parser

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI arguments using ``SilentArgumentParser`` without calling ``sys.exit``.

    Args:
      args: Optional list of CLI argument strings.
    """
    super().parse_args(args)
    parser = self._build_parser()
    self.parsed = parser.parse_args(self.raw_args)

  def _resolve_workspace(self, raw_workspace: Optional[str]) -> str:
    """Resolves the effective workspace directory while rejecting explicit blank paths."""
    checked = _require_non_blank_optional_path(raw_workspace, "--workspace")
    return checked if checked is not None else safe_getcwd()

  def _cmd_list(self, ns: argparse.Namespace) -> int:
    """Handles the ``list`` subcommand."""
    ws = self._resolve_workspace(ns.workspace)
    home = _require_non_blank_optional_path(ns.home, "--home")
    plugin_root = _require_non_blank_optional_path(ns.plugin_root, "--plugin-root")
    state_dir = _require_non_blank_optional_path(ns.state_dir, "--state-dir")
    agent = _require_non_blank_optional_path(ns.agent, "--agent")
    entries = list_installed_packs(
        workspace_dir=ws,
        state_dir=state_dir,
        home_dir=home,
        plugin_root=plugin_root,
        agent=agent,
    )
    if ns.as_json:
      self.stdout.write(
          json.dumps({"packs": [item.to_dict() for item in entries]}, indent=2) + "\n"
      )
    else:
      self.stdout.write(format_pack_list_table(entries))
    return 0

  def _cmd_activation(self, ns: argparse.Namespace, *, enable: bool) -> int:
    """Handles ``enable`` and ``disable`` subcommands."""
    ws = (
        _require_non_blank_optional_path(ns.workspace, "--workspace")
        if ns.scope == "global"
        else self._resolve_workspace(ns.workspace)
    )
    home = _require_non_blank_optional_path(ns.home, "--home")
    state_dir = _require_non_blank_optional_path(ns.state_dir, "--state-dir")
    agent = _require_non_blank_optional_path(ns.agent, "--agent")
    enforcement = getattr(ns, "enforcement", None) if enable else None
    result = set_pack_activation(
        ns.pack_id,
        enable=enable,
        scope=ns.scope,
        enforcement=enforcement,
        workspace_dir=ws,
        state_dir=state_dir,
        agent=agent,
        home_dir=home,
    )
    if ns.as_json:
      self.stdout.write(json.dumps(result, indent=2) + "\n")
    else:
      enf_note = f" (enforcement={result['enforcement']})" if result["enforcement"] else ""
      self.stdout.write(
          f"{result['action'].capitalize()} pack '{result['packId']}' "
          f"in {result['scope']} scope{enf_note}: {result['updatedFile']}\n"
      )
    return 0

  def _cmd_init(self, ns: argparse.Namespace) -> int:
    """Handles the ``init`` subcommand."""
    pack_dir = _require_non_blank_optional_path(ns.pack_dir, "pack_dir")
    assert pack_dir is not None
    pack_id = _require_non_blank_optional_path(ns.pack_id, "--id")
    name = _require_non_blank_optional_path(ns.name, "--name")
    license_id = _require_non_blank_optional_path(ns.license_id, "--license")
    assert license_id is not None
    raw_langs = [part.strip() for part in str(ns.languages or "").split(",") if part.strip()]
    raw_apps = [part.strip() for part in str(ns.applications or "").split(",") if part.strip()]
    result = init_pack_skeleton(
        pack_dir,
        kind=ns.kind,
        pack_id=pack_id,
        name=name,
        languages=raw_langs,
        applications=raw_apps,
        license_id=license_id,
        force=bool(ns.force),
    )
    if ns.as_json:
      self.stdout.write(json.dumps(result, indent=2) + "\n")
    else:
      self.stdout.write(
          f"Initialized {result['kind']} Scar Pack '{result['id']}' in {result['packDir']}\n"
      )
    return 0

  def _cmd_validate(self, ns: argparse.Namespace) -> int:
    """Handles the ``validate`` subcommand."""
    pack_dir = _require_non_blank_optional_path(ns.pack_dir, "pack_dir")
    assert pack_dir is not None
    ws = _require_non_blank_optional_path(ns.workspace, "--workspace")
    report = validate_pack_directory(
        pack_dir,
        repo_root=ws,
        run_semgrep=not bool(ns.skip_semgrep),
    )
    if ns.as_json:
      self.stdout.write(json.dumps(report.to_dict(), indent=2) + "\n")
    else:
      self.stdout.write(format_validation_report(report))
    return 0 if report.ok else 1

  def _cmd_build(self, ns: argparse.Namespace) -> int:
    """Handles the ``build`` subcommand."""
    pack_dir = _require_non_blank_optional_path(ns.pack_dir, "pack_dir")
    assert pack_dir is not None
    result = build_pack_scars(pack_dir)
    if ns.as_json:
      self.stdout.write(json.dumps(result, indent=2) + "\n")
    else:
      self.stdout.write(
          f"Built '{result['id']}' scars database ({result['totalScars']} scar(s)): {result['dbPath']}\n"
      )
    return 0

  def _cmd_coverage(self, ns: argparse.Namespace) -> int:
    """Handles the ``coverage`` subcommand."""
    ws = self._resolve_workspace(ns.workspace)
    home = _require_non_blank_optional_path(ns.home, "--home")
    plugin_root = _require_non_blank_optional_path(ns.plugin_root, "--plugin-root")
    state_dir = _require_non_blank_optional_path(ns.state_dir, "--state-dir")
    agent = _require_non_blank_optional_path(ns.agent, "--agent")
    extra_dirs = [
        _require_non_blank_optional_path(p, "--pack-dir") or ""
        for p in (ns.pack_dir or [])
    ]
    cov = compute_pack_coverage(
        extra_pack_dirs=extra_dirs,
        workspace_dir=ws,
        state_dir=state_dir,
        home_dir=home,
        plugin_root=plugin_root,
        agent=agent,
    )
    if ns.as_json:
      self.stdout.write(json.dumps(cov, indent=2) + "\n")
    else:
      self.stdout.write(format_coverage_matrix(cov))
    return 0

  def _cmd_check_freshness(self, ns: argparse.Namespace) -> int:
    """Handles the ``check-freshness`` subcommand."""
    cleaned_dirs: List[str] = []
    for raw_dir in ns.pack_dirs:
      checked = _require_non_blank_optional_path(raw_dir, "pack_dirs")
      assert checked is not None
      cleaned_dirs.append(checked)
    today_override = _require_non_blank_optional_path(ns.today, "--today")
    reports = check_packs_freshness(
        cleaned_dirs,
        today_iso=today_override,
        update_snapshot=bool(ns.update_snapshot),
        timeout_seconds=float(ns.timeout),
    )
    all_fresh = all(rep.fresh for rep in reports)
    if ns.as_json:
      self.stdout.write(
          json.dumps(
              {
                  "allFresh": all_fresh,
                  "packs": [rep.to_dict() for rep in reports],
              },
              indent=2,
          )
          + "\n"
      )
    else:
      self.stdout.write(format_freshness_report(reports))
    return 0 if all_fresh else 1

  def _cmd_automation_candidates(self, ns: argparse.Namespace) -> int:
    """Handles the ``automation-candidates`` subcommand."""
    pack_dir = _require_non_blank_optional_path(ns.pack_dir, "pack_dir")
    assert pack_dir is not None
    ws = _require_non_blank_optional_path(ns.workspace, "--workspace")
    home = _require_non_blank_optional_path(ns.home, "--home")
    plugin_root = _require_non_blank_optional_path(ns.plugin_root, "--plugin-root")
    agent = _require_non_blank_optional_path(ns.agent, "--agent")
    telemetry_db = _require_non_blank_optional_path(ns.telemetry_db, "--telemetry-db")
    result = evaluate_pack_automation_candidates(
        pack_dir,
        threshold=ns.threshold,
        min_cited=int(ns.min_cited),
        sort_by=str(ns.sort),
        telemetry_db=telemetry_db,
        workspace_dir=ws,
        agent=agent,
        home_dir=home,
        plugin_root=plugin_root,
    )
    if ns.as_json:
      self.stdout.write(json.dumps(result, indent=2) + "\n")
    else:
      self.stdout.write(format_pack_automation_candidates(result))
    return 0

  def run(self) -> int:
    """Executes the selected ``scar_pack.py`` subcommand.

    Returns:
      Process exit code (``0`` on success, non-zero on failure).

    Raises:
      PackValidationError: If the selected subcommand is unsupported or invalid.
    """
    assert self.parsed is not None
    ns = self.parsed
    cmd = ns.command
    if cmd == "list":
      return self._cmd_list(ns)
    if cmd == "enable":
      return self._cmd_activation(ns, enable=True)
    if cmd == "disable":
      return self._cmd_activation(ns, enable=False)
    if cmd == "init":
      return self._cmd_init(ns)
    if cmd == "validate":
      return self._cmd_validate(ns)
    if cmd == "build":
      return self._cmd_build(ns)
    if cmd == "coverage":
      return self._cmd_coverage(ns)
    if cmd == "check-freshness":
      return self._cmd_check_freshness(ns)
    if cmd == "automation-candidates":
      return self._cmd_automation_candidates(ns)
    raise PackValidationError(f"Unsupported scar_pack subcommand: '{cmd}'.")

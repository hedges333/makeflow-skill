"""Prioritized maintenance report formatter and BaseScript CLI controller (GH-830)."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

from lib.base_script import BaseScript, SilentArgumentParser
from lib.config.agent_paths import safe_getcwd
from lib.doc_refs.harvester import sync_doc_references
from lib.doc_refs.models import (
    DEFAULT_DB_REL_PATH,
    DEFAULT_LEDGER_REL_PATH,
    VALID_SCOPE_TYPES,
    DocLinkRecord,
    DocRefError,
    DocRefsReport,
    ReportItem,
)
from lib.doc_refs.prober import check_doc_references
from lib.doc_refs.store import (
    build_doc_refs_db,
    load_ledger,
    mark_doc_refs_incorporated,
)
from lib.packs.freshness import parse_iso_utc_date

_SCOPE_DISPLAY_ORDER: Tuple[str, ...] = (
    "compliance",
    "app_mcp",
    "framework",
    "language",
)


def _evaluate_effective_status(
    record: DocLinkRecord,
    *,
    today_iso: Optional[str],
    stale_days: int,
) -> Tuple[str, int]:
  """Computes effective maintenance status and sort priority rank for one link."""
  if record.status == "BROKEN":
    return "BROKEN", 0
  if record.lifecycle_transition == "revision_available":
    return "CHANGED", 1
  if record.lifecycle_transition == "status_changed":
    return "CHANGED", 2
  if record.status == "CHANGED":
    return "CHANGED", 3
  if record.last_checked_at is None or record.status == "UNCHECKED":
    return "UNCHECKED", 5

  ref_date = (
      parse_iso_utc_date(today_iso)
      if today_iso is not None
      else datetime.now(timezone.utc).date()
  )
  checked_date = parse_iso_utc_date(record.last_checked_at)
  if (
      ref_date is not None
      and checked_date is not None
      and (ref_date - checked_date).days >= stale_days
  ):
    return "STALE", 4

  return "OK", 6


def generate_doc_refs_report(
    ledger_path: Union[str, os.PathLike],
    *,
    changed_only: bool = False,
    broken_only: bool = False,
    stale_days: int = 90,
    scope_type: Optional[str] = None,
    scope_key: Optional[str] = None,
    today_iso: Optional[str] = None,
) -> DocRefsReport:
  """Builds a prioritized maintenance report from the canonical JSON ledger.

  Args:
    ledger_path: Path to the canonical JSON ledger file.
    changed_only: When True, include only ``CHANGED`` or lifecycle-alert links.
    broken_only: When True, include only ``BROKEN`` links.
    stale_days: Threshold in days after which checked links become ``STALE``.
    scope_type: Optional scope layer filter.
    scope_key: Optional scope key filter.
    today_iso: Optional ISO-8601 UTC date or timestamp override for staleness math.

  Returns:
    Immutable ``DocRefsReport`` with summary counts and prioritized items.

  Raises:
    DocRefError: If filter options, ``stale_days``, ``today_iso``, or ledger are invalid.
  """
  if scope_type is not None and scope_type not in VALID_SCOPE_TYPES:
    allowed = ", ".join(VALID_SCOPE_TYPES)
    raise DocRefError(f"Invalid '--scope' value '{scope_type}'. Expected one of: {allowed}.")
  if isinstance(stale_days, bool) or not isinstance(stale_days, int) or stale_days < 0:
    raise DocRefError(
        f"Option '--stale-days' must be a non-negative integer, got {stale_days!r}."
    )
  if today_iso is not None and parse_iso_utc_date(today_iso) is None:
    raise DocRefError(
        f"Option '--today' must be a valid ISO-8601 date or timestamp, got {today_iso!r}."
    )

  abs_ledger = Path(os.path.abspath(os.path.expanduser(os.fspath(ledger_path))))
  ledger = load_ledger(abs_ledger)

  files_by_url: Dict[str, List[str]] = {}
  for src in ledger.sources:
    files_by_url.setdefault(src.url, []).append(src.rel_path)
  for file_list in files_by_url.values():
    file_list.sort()

  norm_key = scope_key.strip().lower() if scope_key else None

  counts: Dict[str, int] = {
      "BROKEN": 0,
      "CHANGED": 0,
      "STALE": 0,
      "UNCHECKED": 0,
      "OK": 0,
      "revision_available": 0,
      "status_changed": 0,
  }
  total_matching = 0
  items: List[ReportItem] = []

  for url in sorted(ledger.links.keys()):
    rec = ledger.links[url]
    if scope_type is not None and scope_type not in rec.scope_types:
      continue
    if norm_key is not None and norm_key not in rec.scope_keys:
      continue
    total_matching += 1

    eff_status, rank = _evaluate_effective_status(
        rec, today_iso=today_iso, stale_days=stale_days
    )
    counts[eff_status] = counts.get(eff_status, 0) + 1
    if rec.lifecycle_transition in counts:
      counts[rec.lifecycle_transition] += 1

    include = True
    if broken_only and changed_only:
      include = eff_status in ("BROKEN", "CHANGED") or rec.lifecycle_transition is not None
    elif broken_only:
      include = eff_status == "BROKEN"
    elif changed_only:
      include = eff_status == "CHANGED" or rec.lifecycle_transition is not None

    if include:
      items.append(
          ReportItem(
              url=rec.url,
              effective_status=eff_status,
              priority_rank=rank,
              scope_types=rec.scope_types,
              scope_keys=rec.scope_keys,
              link_role=rec.link_role,
              http_status=rec.http_status,
              final_url=rec.final_url,
              redirected=rec.redirected,
              source_last_modified=rec.source_last_modified,
              content_changed_detected_at=rec.content_changed_detected_at,
              last_checked_at=rec.last_checked_at,
              last_incorporated_at=rec.last_incorporated_at,
              lifecycle_status=rec.lifecycle_status,
              lifecycle_transition=rec.lifecycle_transition,
              lifecycle_detail=rec.lifecycle_detail,
              affected_files=tuple(files_by_url.get(rec.url, ())),
          )
      )

  items.sort(key=lambda item: (item.priority_rank, item.url))
  return DocRefsReport(
      ledger_path=str(abs_ledger),
      total_links=total_matching,
      stale_days=stale_days,
      counts=counts,
      items=tuple(items),
  )


def _primary_scope_group(scope_types: Sequence[str]) -> str:
  """Selects the highest-priority scope bucket for human report grouping."""
  for scope in _SCOPE_DISPLAY_ORDER:
    if scope in scope_types:
      return scope
  return scope_types[0] if scope_types else "other"


def format_doc_refs_report(report: DocRefsReport) -> str:
  """Formats a ``DocRefsReport`` as prioritized plain text grouped by scope.

  Args:
    report: ``DocRefsReport`` produced by ``generate_doc_refs_report()``.

  Returns:
    Multi-line human-readable maintenance report listing affected files.
  """
  lines: List[str] = [
      f"Documentation Reference Freshness Report ({report.total_links} links, stale>{report.stale_days}d)",
      (
          f"Summary: BROKEN={report.counts.get('BROKEN', 0)}, "
          f"CHANGED={report.counts.get('CHANGED', 0)} "
          f"(revision_available={report.counts.get('revision_available', 0)}, "
          f"status_changed={report.counts.get('status_changed', 0)}), "
          f"STALE={report.counts.get('STALE', 0)}, "
          f"UNCHECKED={report.counts.get('UNCHECKED', 0)}, "
          f"OK={report.counts.get('OK', 0)}"
      ),
  ]

  actionable = [item for item in report.items if item.effective_status != "OK"]
  display_items = actionable if actionable else list(report.items)
  if not display_items:
    lines.append("No documentation references matched the active filters.")
    return "\n".join(lines) + "\n"

  grouped: Dict[str, List[ReportItem]] = {}
  for item in display_items:
    group = _primary_scope_group(item.scope_types)
    grouped.setdefault(group, []).append(item)

  for group in list(_SCOPE_DISPLAY_ORDER) + [
      g for g in sorted(grouped.keys()) if g not in _SCOPE_DISPLAY_ORDER
  ]:
    group_items = grouped.get(group)
    if not group_items:
      continue
    lines.append("")
    lines.append(f"## Scope: {group} ({len(group_items)})")
    for item in group_items:
      badge = item.effective_status
      if item.lifecycle_transition:
        badge = f"{item.effective_status}/{item.lifecycle_transition}"
      keys_label = ",".join(item.scope_keys)
      http_note = f"http={item.http_status}" if item.http_status is not None else "http=n/a"
      lines.append(f"- [{badge}] ({keys_label}, role={item.link_role}, {http_note}) {item.url}")
      if item.redirected and item.final_url and item.final_url != item.url:
        lines.append(f"    redirected_to: {item.final_url}")
      if item.lifecycle_status or item.lifecycle_detail:
        lines.append(
            f"    lifecycle: status={item.lifecycle_status or 'unknown'}"
            + (f" ({item.lifecycle_detail})" if item.lifecycle_detail else "")
        )
      if item.source_last_modified or item.last_checked_at:
        lines.append(
            f"    dates: upstream={item.source_last_modified or 'n/a'}, "
            f"checked={item.last_checked_at or 'never'}, "
            f"incorporated={item.last_incorporated_at or 'never'}"
        )
      if item.affected_files:
        lines.append("    affected_files: " + ", ".join(item.affected_files))

  return "\n".join(lines) + "\n"


def _resolve_paths(
    parsed: argparse.Namespace,
) -> Tuple[Path, Path, Path]:
  """Resolves repository root, ledger path, and SQLite DB path from CLI flags."""
  raw_root = getattr(parsed, "repo_root", None)
  repo_root = Path(
      os.path.abspath(os.path.expanduser(raw_root)) if raw_root else safe_getcwd()
  )
  raw_ledger = getattr(parsed, "ledger", None)
  ledger_path = (
      Path(os.path.abspath(os.path.expanduser(raw_ledger)))
      if raw_ledger
      else repo_root / DEFAULT_LEDGER_REL_PATH
  )
  raw_db = getattr(parsed, "db", None)
  db_path = (
      Path(os.path.abspath(os.path.expanduser(raw_db)))
      if raw_db
      else repo_root / DEFAULT_DB_REL_PATH
  )
  return repo_root, ledger_path, db_path


class DocRefsScript(BaseScript):
  """BaseScript CLI for syncing, compiling, probing, and reporting documentation references."""

  def __init__(self) -> None:
    """Initializes default parsed CLI argument state."""
    super().__init__()
    self.parsed: Optional[argparse.Namespace] = None

  def _build_parser(self) -> SilentArgumentParser:
    """Constructs the argument parser for ``scripts/doc_refs.py`` subcommands."""
    parser = SilentArgumentParser(
        prog="doc_refs.py",
        description=(
            "Centralized zero-LLM documentation reference freshness tracker "
            "(sync, build-db, check, report, mark-incorporated)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def _add_path_flags(p: argparse.ArgumentParser) -> None:
      p.add_argument(
          "--repo-root",
          default=None,
          help="Repository root directory (defaults to current working directory).",
      )
      p.add_argument(
          "--ledger",
          default=None,
          help=f"JSON ledger path (defaults to <repo-root>/{DEFAULT_LEDGER_REL_PATH}).",
      )
      p.add_argument(
          "--db",
          default=None,
          help=f"SQLite query DB path (defaults to <repo-root>/{DEFAULT_DB_REL_PATH}).",
      )

    p_sync = sub.add_parser(
        "sync",
        help="Re-harvest all documentation links and file lineage offline without network calls.",
    )
    _add_path_flags(p_sync)
    p_sync.add_argument(
        "--build-db",
        action="store_true",
        help="Also compile the SQLite query database after syncing.",
    )
    p_sync.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    p_build = sub.add_parser(
        "build-db",
        help="Compile the deterministic JSON ledger into the two-table SQLite query database.",
    )
    _add_path_flags(p_build)
    p_build.add_argument(
        "--check",
        action="store_true",
        help="Open SQLite read-only and verify 1-to-1 parity without modifying disk.",
    )
    p_build.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    p_check = sub.add_parser(
        "check",
        help="Probe upstream URLs with zero LLM calls and update freshness metadata.",
    )
    _add_path_flags(p_check)
    p_check.add_argument(
        "--scope",
        default=None,
        help="Scope layer filter (language, framework, app_mcp, or compliance).",
    )
    p_check.add_argument("--key", default=None, help="Scope key filter (for example python or nist-ssdf).")
    p_check.add_argument(
        "--stale-days",
        type=int,
        default=90,
        help="Skip links checked within this many days unless --force is set (default: 90).",
    )
    p_check.add_argument(
        "--force",
        action="store_true",
        help="Probe all matching links even if checked within --stale-days.",
    )
    p_check.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="Per-request HTTP timeout in seconds (default: 15.0).",
    )
    p_check.add_argument(
        "--today",
        default=None,
        help="Optional ISO-8601 UTC date or timestamp override.",
    )
    p_check.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    p_report = sub.add_parser(
        "report",
        help="Print a prioritized maintenance report showing broken, changed, and overdue links.",
    )
    _add_path_flags(p_report)
    p_report.add_argument("--changed-only", action="store_true", help="Show only changed or lifecycle-alert links.")
    p_report.add_argument("--broken-only", action="store_true", help="Show only broken links.")
    p_report.add_argument(
        "--scope",
        default=None,
        help="Scope layer filter (language, framework, app_mcp, or compliance).",
    )
    p_report.add_argument("--key", default=None, help="Scope key filter.")
    p_report.add_argument(
        "--stale-days",
        type=int,
        default=90,
        help="Mark links checked longer than this many days ago as STALE (default: 90).",
    )
    p_report.add_argument("--today", default=None, help="Optional ISO-8601 UTC date override.")
    p_report.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    p_inc = sub.add_parser(
        "mark-incorporated",
        help="Stamp last_incorporated_at on reviewed URLs and clear acknowledged change alerts.",
    )
    p_inc.add_argument("urls", nargs="+", help="One or more documentation URLs to mark incorporated.")
    _add_path_flags(p_inc)
    p_inc.add_argument("--today", default=None, help="Optional ISO-8601 UTC timestamp override.")
    p_inc.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    return parser

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI arguments using ``SilentArgumentParser``.

    Args:
      args: Optional list of CLI argument strings.
    """
    super().parse_args(args)
    parser = self._build_parser()
    self.parsed = parser.parse_args(self.raw_args)

  def run(self) -> int:
    """Dispatches the parsed subcommand and emits formatted text or JSON output.

    Returns:
      Zero on success, non-zero on validation or parity errors.
    """
    assert self.parsed is not None
    cmd = self.parsed.command
    repo_root, ledger_path, db_path = _resolve_paths(self.parsed)

    try:
      if cmd == "sync":
        res = sync_doc_references(repo_root, ledger_path=ledger_path)
        if self.parsed.build_db:
          build_doc_refs_db(ledger_path, db_path)
        if self.parsed.as_json:
          self.stdout.write(json.dumps(res.to_dict(), indent=2) + "\n")
        else:
          self.stdout.write(
              f"Synced {res.total_links} links ({res.total_sources} file mappings) "
              f"[added={res.added_links}, preserved={res.preserved_links}, removed={res.removed_links}] "
              f"-> {res.ledger_path}\n"
          )
        return 0

      if cmd == "build-db":
        res = build_doc_refs_db(
            ledger_path, db_path, check_only=bool(self.parsed.check)
        )
        if self.parsed.as_json:
          self.stdout.write(json.dumps(res.to_dict(), indent=2) + "\n")
        else:
          verb = "Verified" if res.checked_only else "Compiled"
          self.stdout.write(
              f"{verb} {res.total_links} links and {res.total_sources} sources -> {res.db_path}\n"
          )
        return 0

      if cmd == "check":
        res = check_doc_references(
            ledger_path,
            db_path=db_path,
            scope_type=self.parsed.scope,
            scope_key=self.parsed.key,
            stale_days=self.parsed.stale_days,
            force=bool(self.parsed.force),
            today_iso=self.parsed.today,
            timeout_seconds=self.parsed.timeout,
        )
        if self.parsed.as_json:
          self.stdout.write(json.dumps(res.to_dict(), indent=2) + "\n")
        else:
          self.stdout.write(
              f"Checked {res.checked_count} links (skipped={res.skipped_count}): "
              f"OK={res.ok_count}, CHANGED={res.changed_count}, BROKEN={res.broken_count}, "
              f"lifecycle_alerts={res.lifecycle_alerts}\n"
          )
        return 0

      if cmd == "report":
        rep = generate_doc_refs_report(
            ledger_path,
            changed_only=bool(self.parsed.changed_only),
            broken_only=bool(self.parsed.broken_only),
            stale_days=self.parsed.stale_days,
            scope_type=self.parsed.scope,
            scope_key=self.parsed.key,
            today_iso=self.parsed.today,
        )
        if self.parsed.as_json:
          self.stdout.write(json.dumps(rep.to_dict(), indent=2) + "\n")
        else:
          self.stdout.write(format_doc_refs_report(rep))
        return 0

      if cmd == "mark-incorporated":
        res = mark_doc_refs_incorporated(
            ledger_path,
            self.parsed.urls,
            db_path=db_path,
            today_iso=self.parsed.today,
        )
        if self.parsed.as_json:
          self.stdout.write(json.dumps(res.to_dict(), indent=2) + "\n")
        else:
          self.stdout.write(
              f"Marked {res.updated_count} URL(s) incorporated at {res.incorporated_at}.\n"
          )
        return 0
    except DocRefError as exc:
      self.stderr.write(f"Error: {exc}\n")
      return 1

    self.stderr.write(f"Error: Unsupported subcommand '{cmd}'.\n")
    return 1

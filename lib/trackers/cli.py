"""Deterministic issue tracker CLI runner using BaseScript (GH-305, SCAR-ARCH-0005).

Provides ``TrackerScript`` so Target 10 intake/backlog discovery, Target 45/70
NBO deduplication, and Target 80/90 ticket closure run deterministically over
any registered ``IssueTrackerProvider`` without ad-hoc curl invocations.
"""

from dataclasses import asdict
import json
import os
from typing import Any, Callable, Dict, List, Optional

from lib.base_script import BaseScript, ScriptArgumentError, ScriptArgumentParser
from lib.config import resolve_workflow_config
from lib.forges.registry import resolve_forge_provider
from lib.trackers.base import IssueTrackerProvider, TicketDetail, TicketSummary
from lib.trackers.registry import resolve_tracker_provider

ProviderFactory = Callable[[str, Optional[str]], IssueTrackerProvider]


def _default_provider_factory(
    repo_root: str, provider_override: Optional[str]
) -> IssueTrackerProvider:
  """Resolves the active ``IssueTrackerProvider`` from workspace config."""
  cfg = resolve_workflow_config(workspace_dir=repo_root)
  forge_name = resolve_forge_provider(
      repo_root=repo_root, config=cfg
  ).provider_name
  if provider_override:
    tracker_cfg = dict(cfg.get("tracker") or {})
    tracker_cfg["provider"] = provider_override.strip().lower()
    cfg = dict(cfg)
    cfg["tracker"] = tracker_cfg
  return resolve_tracker_provider(
      repo_root=repo_root,
      config=cfg,
      forge_provider=forge_name,
  )


def _detail_to_dict(detail: TicketDetail) -> Dict[str, Any]:
  """Serializes a frozen ``TicketDetail`` into a JSON-compatible dictionary."""
  raw = asdict(detail)
  raw["comments"] = list(detail.comments)
  raw["labels"] = list(detail.labels)
  raw["assignees"] = list(detail.assignees)
  return raw


def _summary_to_dict(summary: TicketSummary) -> Dict[str, Any]:
  """Serializes a frozen ``TicketSummary`` into a JSON-compatible dictionary."""
  raw = asdict(summary)
  raw["labels"] = list(summary.labels)
  raw["assignees"] = list(summary.assignees)
  return raw


def _read_optional_file(path: str) -> str:
  """Reads UTF-8 text from ``path`` for ``--body-file`` or ``--comment-file``."""
  with open(path, "r", encoding="utf-8") as fh:
    return fh.read()


class TrackerScript(BaseScript):
  """BaseScript CLI runner over Makeflow's decoupled ``IssueTrackerProvider``."""

  def __init__(
      self,
      *,
      provider_factory: Optional[ProviderFactory] = None,
  ) -> None:
    """Initializes the tracker CLI script with an optional provider factory.

    Args:
      provider_factory: Optional callable ``(repo_root, provider_override) ->
        IssueTrackerProvider`` injected in unit tests.
    """
    super().__init__()
    self._provider_factory: ProviderFactory = (
        provider_factory
        if provider_factory is not None
        else _default_provider_factory
    )
    self.repo_root: str = "."
    self.provider_override: Optional[str] = None
    self.as_json: bool = False
    self.subcommand: str = ""
    self.parsed: Any = None

  def _build_parser(self) -> ScriptArgumentParser:
    """Builds the non-exiting ``ScriptArgumentParser`` for tracker subcommands."""
    parser = ScriptArgumentParser(
        prog="tracker.py",
        description=(
            "Deterministic Makeflow issue tracker CLI supporting GitHub, "
            "GitLab, OpenProject, Local, and registered custom trackers."
        ),
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Git repository root directory (default: current directory).",
    )
    parser.add_argument(
        "--provider",
        default=None,
        help="Optional tracker provider override (for example openproject).",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Emit structured JSON output.",
    )

    sub = parser.add_subparsers(dest="subcommand")

    def _add_common_sub_flags(sp: Any) -> None:
      sp.add_argument(
          "--repo-root",
          dest="sub_repo_root",
          default=None,
          help="Git repository root directory (overrides parent flag).",
      )
      sp.add_argument(
          "--provider",
          dest="sub_provider",
          default=None,
          help="Optional tracker provider override.",
      )
      sp.add_argument(
          "--json",
          dest="sub_as_json",
          action="store_true",
          default=False,
          help="Emit structured JSON output.",
      )

    p_view = sub.add_parser("view", help="Fetch a ticket and discussion comments.")
    p_view.add_argument("--ticket", required=True, help="Ticket identifier.")
    _add_common_sub_flags(p_view)

    p_list = sub.add_parser("list", help="List backlog tickets by status.")
    p_list.add_argument(
        "--status",
        default="OPEN",
        choices=("OPEN", "CLOSED", "ALL"),
        help="Ticket status filter (default: OPEN).",
    )
    _add_common_sub_flags(p_list)

    p_search = sub.add_parser("search", help="Search open tickets for deduplication.")
    p_search.add_argument("--query", default="", help="Search query string.")
    _add_common_sub_flags(p_search)

    p_create = sub.add_parser("create", help="Create a new ticket in the tracker.")
    p_create.add_argument("--title", required=True, help="Ticket title.")
    p_create.add_argument("--body", default="", help="Ticket description text.")
    p_create.add_argument(
        "--body-file",
        default="",
        help="Optional UTF-8 file containing the ticket description.",
    )
    p_create.add_argument("--priority", default="", help="Optional priority label.")
    p_create.add_argument(
        "--label",
        dest="labels",
        action="append",
        default=[],
        help="Repeatable label flag.",
    )
    p_create.add_argument(
        "--blocked-by",
        dest="blocked_by",
        action="append",
        default=[],
        help="Repeatable upstream blocker ticket ID.",
    )
    _add_common_sub_flags(p_create)

    p_claim = sub.add_parser("claim", help="Claim a ticket in the tracker.")
    p_claim.add_argument("--ticket", required=True, help="Ticket identifier.")
    _add_common_sub_flags(p_claim)

    p_close = sub.add_parser("close", help="Close a ticket with an optional comment.")
    p_close.add_argument("--ticket", required=True, help="Ticket identifier.")
    p_close.add_argument("--comment", default="", help="Optional closing comment.")
    p_close.add_argument(
        "--comment-file",
        default="",
        help="Optional UTF-8 file containing the closing comment.",
    )
    _add_common_sub_flags(p_close)

    p_conflict = sub.add_parser(
        "check-conflict", help="Check remote assignment or status collisions."
    )
    p_conflict.add_argument("--ticket", required=True, help="Ticket identifier.")
    _add_common_sub_flags(p_conflict)

    p_deps = sub.add_parser(
        "check-dependencies", help="Check open upstream blocking dependencies."
    )
    p_deps.add_argument("--ticket", required=True, help="Ticket identifier.")
    _add_common_sub_flags(p_deps)

    return parser

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI arguments using ``ScriptArgumentParser``.

    Args:
      args: Optional list of CLI argument tokens.

    Raises:
      ScriptArgumentError: When no subcommand is supplied or flags are invalid.
    """
    parser = self._build_parser()
    ns = parser.parse_args(args)
    if not ns.subcommand:
      raise ScriptArgumentError(
          "A subcommand is required (view, list, search, create, claim, close, check-conflict, check-dependencies).",
          exit_code=2,
      )
    eff_repo_root = (
        ns.sub_repo_root if getattr(ns, "sub_repo_root", None) is not None else ns.repo_root
    )
    eff_provider = (
        ns.sub_provider if getattr(ns, "sub_provider", None) is not None else ns.provider
    )
    eff_json = bool(ns.as_json or getattr(ns, "sub_as_json", False))
    self.repo_root = os.path.abspath(eff_repo_root)
    self.provider_override = eff_provider
    self.as_json = eff_json
    self.subcommand = str(ns.subcommand)
    self.parsed = ns

  def _emit_json(self, payload: Any) -> None:
    """Writes formatted JSON to ``self.stdout``."""
    self.stdout.write(json.dumps(payload, indent=2) + "\n")

  def run(self) -> int:
    """Executes the selected tracker subcommand and writes formatted output.

    Returns:
      Process exit code (``0`` on success, non-zero on failure).
    """
    provider = self._provider_factory(self.repo_root, self.provider_override)
    ns = self.parsed

    if self.subcommand == "view":
      detail = provider.fetch_ticket(ns.ticket)
      if detail is None:
        self.stderr.write(f"Ticket not found: {ns.ticket}\n")
        return 1
      if self.as_json:
        self._emit_json(_detail_to_dict(detail))
      else:
        self.stdout.write(
            f"{detail.ticket_id} [{detail.status}] {detail.title}\n"
        )
        if detail.url:
          self.stdout.write(f"URL: {detail.url}\n")
        if detail.body:
          self.stdout.write(f"\n{detail.body}\n")
        if detail.comments:
          self.stdout.write(f"\nComments ({len(detail.comments)}):\n")
          for comment in detail.comments:
            author = comment.get("author") or "unknown"
            body = comment.get("body") or ""
            self.stdout.write(f"- {author}: {body}\n")
      return 0

    if self.subcommand in ("list", "search"):
      items = (
          provider.list_backlog(status=ns.status)
          if self.subcommand == "list"
          else provider.search_open(query=ns.query)
      )
      if self.as_json:
        self._emit_json({
            "provider": getattr(provider, "provider_name", ""),
            "count": len(items),
            "items": [_summary_to_dict(item) for item in items],
        })
      else:
        for item in items:
          prio = f" [{item.priority}]" if item.priority else ""
          self.stdout.write(
              f"{item.ticket_id}{prio} ({item.status}) {item.title}\n"
          )
      return 0

    if self.subcommand == "create":
      body = _read_optional_file(ns.body_file) if ns.body_file else ns.body
      created = provider.create_ticket(
          title=ns.title,
          body=body,
          labels=ns.labels or None,
          priority=ns.priority,
          blocked_by=ns.blocked_by or None,
      )
      if self.as_json:
        self._emit_json(_detail_to_dict(created))
      else:
        self.stdout.write(
            f"Created {created.ticket_id}: {created.title} {created.url}\n"
        )
      return 0

    if self.subcommand == "claim":
      res = provider.claim_ticket(ns.ticket)
      if self.as_json:
        self._emit_json(res)
      else:
        status = "claimed" if res.get("claimed") else "failed"
        self.stdout.write(f"Claim {status}: {res.get('ticket_id', ns.ticket)}\n")
      return 0 if res.get("claimed") else 1

    if self.subcommand == "close":
      comment = (
          _read_optional_file(ns.comment_file)
          if ns.comment_file
          else ns.comment
      )
      res = provider.close_ticket(ns.ticket, comment=comment)
      if self.as_json:
        self._emit_json(res)
      else:
        status = "closed" if res.get("closed") else "failed"
        self.stdout.write(f"Close {status}: {res.get('ticket_id', ns.ticket)}\n")
      return 0 if res.get("closed") else 1

    if self.subcommand == "check-conflict":
      res = provider.check_remote_conflict(ns.ticket)
      if self.as_json:
        self._emit_json(res)
      else:
        self.stdout.write(f"Conflict: {bool(res.get('conflict'))}\n")
      return 1 if res.get("conflict") else 0

    if self.subcommand == "check-dependencies":
      res = provider.check_dependencies(ns.ticket)
      if self.as_json:
        self._emit_json(res)
      else:
        self.stdout.write(
            f"Blocked: {bool(res.get('blocked'))} ({res.get('blocking_count', 0)})\n"
        )
      return 1 if res.get("blocked") else 0

    return 2


__all__ = [
    "ProviderFactory",
    "TrackerScript",
]

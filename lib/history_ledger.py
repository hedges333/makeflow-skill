"""Target 90 request history ledger validator, renderer, and CLI helper (GH-594).

Manages canonical ``.workflow/history.json`` records and deterministic
``.workflow/history.md`` Markdown rendering so Target 90 closeout never reads
large append-only ledger files into LLM context.
"""

import argparse
import collections
import copy
from datetime import datetime
import json
import os
import re
from typing import Any, Dict, List, Mapping, NoReturn, Optional, Sequence, Tuple

from lib.active_state import atomic_write_text, stage_atomic_text
from lib.base_script import BaseScript, SilentArgumentParser
from lib.changelog import TicketTypeRegistry, validate_simple_english_line
from lib.transcript_audit import strip_session_audit_paths

REQUIRED_RECORD_FIELDS: Tuple[str, ...] = (
    "id",
    "issue_url",
    "title",
    "request",
    "branch",
    "subprojects",
    "started_at",
    "completed_at",
    "commit_sha",
    "pr_number",
    "pr_url",
    "closes_issue",
    "tests_added",
    "scars_earned",
)

DEFAULT_HISTORY_JSON = os.path.join(".workflow", "history.json")
DEFAULT_HISTORY_MD = os.path.join(".workflow", "history.md")

_ISO_TIMESTAMP_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})"
)
_COMMIT_SHA_RE = re.compile(r"[0-9a-fA-F]{7,40}")
_SCAR_TOKEN_PREFIX_RE = re.compile(r"(SCAR-[A-Za-z0-9_*-]+)(\s+.*)")


class HistoryLedgerCliError(Exception):
  """Raised on invalid history ledger CLI arguments or validation failures."""

  exit_code = 2


class HistoryLedgerArgumentParser(SilentArgumentParser):
  """ArgumentParser subclass raising ``HistoryLedgerCliError`` with exit code 2."""

  def error(self, message: str) -> NoReturn:
    """Clear buffered parser messages and raise ``HistoryLedgerCliError``.

    Args:
      message: Parser error description.

    Raises:
      HistoryLedgerCliError: Always raised with exit code 2.
    """
    self._printed_messages.clear()
    raise HistoryLedgerCliError(message)

  def exit(self, status: int = 0, message: Optional[str] = None) -> NoReturn:
    """Raise ``HelpExit`` on status 0, or ``HistoryLedgerCliError`` on errors.

    Args:
      status: Parser exit status code.
      message: Optional trailing parser message.

    Raises:
      HelpExit: Raised when ``status == 0``.
      HistoryLedgerCliError: Raised when ``status != 0``.
    """
    if status == 0:
      super().exit(status, message)
    buffered = "".join(self._printed_messages)
    self._printed_messages.clear()
    raise HistoryLedgerCliError(
        message or buffered or f"Argument parser exited with status {status}"
    )


def _reject_non_standard_json_constant(token: str) -> NoReturn:
  """Reject non-standard ``NaN`` and ``Infinity`` tokens in JSON payloads."""
  raise ValueError(f"Non-standard JSON constant {token!r} is not allowed.")


def _is_strict_int(value: Any) -> bool:
  """Return True when ``value`` is an ``int`` and not a ``bool``."""
  return isinstance(value, int) and not isinstance(value, bool)


def _validate_non_empty_single_line(value: Any, field_name: str) -> str:
  """Validate a non-empty single-line string field."""
  if not isinstance(value, str):
    raise ValueError(f"History record field '{field_name}' must be a string.")
  if "\n" in value or "\r" in value:
    raise ValueError(
        f"History record field '{field_name}' must be a single line."
    )
  cleaned = value.strip()
  if not cleaned:
    raise ValueError(f"History record field '{field_name}' must not be empty.")
  return cleaned


def _validate_string_list(value: Any, field_name: str) -> List[str]:
  """Validate a list of non-empty strings."""
  if not isinstance(value, list):
    raise ValueError(f"History record field '{field_name}' must be a list.")
  normalized: List[str] = []
  for idx, item in enumerate(value):
    if not isinstance(item, str) or not item.strip():
      raise ValueError(
          f"History record field '{field_name}[{idx}]' must be a non-empty string."
      )
    normalized.append(item.strip())
  return normalized


def _validate_https_url(value: Any, field_name: str) -> str:
  """Validate a non-empty single-line ``https://`` URL string."""
  cleaned = _validate_non_empty_single_line(value, field_name)
  if not cleaned.startswith("https://"):
    raise ValueError(
        f"History record field '{field_name}' must start with 'https://'."
    )
  return cleaned


def _validate_iso_timestamp(value: Any, field_name: str) -> str:
  """Validate timezone-aware ISO-8601 syntax and real calendar bounds."""
  cleaned = _validate_non_empty_single_line(value, field_name)
  if not _ISO_TIMESTAMP_RE.fullmatch(cleaned):
    raise ValueError(
        f"History record field '{field_name}' must be an ISO-8601 timestamp: {cleaned!r}."
    )
  try:
    datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
  except ValueError as exc:
    raise ValueError(
        f"History record field '{field_name}' is not a valid calendar timestamp: {cleaned!r}."
    ) from exc
  return cleaned


def _canonical_record_id(
    record: Mapping[str, Any], registry: TicketTypeRegistry
) -> str:
  """Normalize an existing record's ``id`` through ``registry.try_resolve``."""
  raw = str(record.get("id") or "").strip()
  if not raw:
    return ""
  resolved = registry.try_resolve(raw)
  return resolved[1] if resolved is not None else raw


def _resolve_registry(
    registry: Optional[TicketTypeRegistry],
) -> TicketTypeRegistry:
  """Return ``registry`` when supplied, otherwise a fresh default registry."""
  return (
      registry if registry is not None else TicketTypeRegistry.default_registry()
  )


def load_history_records(
    history_json_path: str, *, allow_missing: bool = False
) -> List[Dict[str, Any]]:
  """Load and parse the JSON record list from ``.workflow/history.json``.

  Args:
    history_json_path: Path to ``.workflow/history.json``.
    allow_missing: When True, return an empty list if the file does not exist.

  Returns:
    List of raw record dictionaries parsed from JSON.

  Raises:
    FileNotFoundError: If ``history_json_path`` is missing and ``allow_missing``
      is False.
    ValueError: If the file contains invalid JSON, non-standard constants, or
      non-list root content.
  """
  if not os.path.isfile(history_json_path):
    if allow_missing:
      return []
    raise FileNotFoundError(f"History ledger not found: {history_json_path}")
  with open(history_json_path, "r", encoding="utf-8") as fh:
    raw = json.load(fh, parse_constant=_reject_non_standard_json_constant)
  if not isinstance(raw, list):
    raise ValueError(
        f"History ledger must be a JSON array: {history_json_path}"
    )
  for idx, entry in enumerate(raw):
    if not isinstance(entry, dict):
      raise ValueError(
          f"History ledger entry {idx} in {history_json_path} must be a JSON object."
      )
  return raw


def validate_history_record(
    record: Mapping[str, Any],
    *,
    registry: Optional[TicketTypeRegistry] = None,
) -> Dict[str, Any]:
  """Validate and normalize a single ``.workflow/history.json`` ticket record.

  Args:
    record: Candidate ticket dictionary to validate.
    registry: Optional custom ``TicketTypeRegistry`` for ticket ID normalization.

  Returns:
    Deep-copied normalized record dictionary safe for serialization.

  Raises:
    ValueError: If any required field is missing, mistyped, inconsistent, or
      violates Simple English title constraints.
  """
  if not isinstance(record, Mapping):
    raise ValueError("History record must be a JSON object.")

  missing = [field for field in REQUIRED_RECORD_FIELDS if field not in record]
  if missing:
    joined = ", ".join(missing)
    raise ValueError(f"History record is missing required field(s): {joined}.")

  reg = _resolve_registry(registry)
  raw_id = record["id"]
  if not isinstance(raw_id, str) or not raw_id.strip():
    raise ValueError("History record field 'id' must be a non-empty string.")
  try:
    ticket_kind, norm_id = reg.resolve(raw_id)
  except ValueError as exc:
    raise ValueError(f"Invalid history record field 'id': {exc}") from exc

  raw_issue_url = record["issue_url"]
  if ticket_kind == "LOCAL":
    if raw_issue_url is not None:
      raise ValueError(
          f"Local history record '{norm_id}' must have null 'issue_url'."
      )
    issue_url: Optional[str] = None
  elif ticket_kind == "GITHUB":
    if raw_issue_url is None:
      raise ValueError(
          f"GitHub history record '{norm_id}' requires a non-null 'issue_url'."
      )
    issue_url = _validate_https_url(raw_issue_url, "issue_url")
  else:
    issue_url = (
        None
        if raw_issue_url is None
        else _validate_https_url(raw_issue_url, "issue_url")
    )

  title = _validate_non_empty_single_line(record["title"], "title")
  validate_simple_english_line(
      title, label="History record title", allow_table_row=False
  )

  raw_request = record["request"]
  if not isinstance(raw_request, str) or not raw_request.strip():
    raise ValueError(
        "History record field 'request' must be a non-empty string."
    )
  request_text = raw_request.strip()

  branch = _validate_non_empty_single_line(record["branch"], "branch")
  subprojects = _validate_string_list(record["subprojects"], "subprojects")

  started_at = _validate_iso_timestamp(record["started_at"], "started_at")
  completed_at = _validate_iso_timestamp(record["completed_at"], "completed_at")

  commit_sha = _validate_non_empty_single_line(
      record["commit_sha"], "commit_sha"
  )
  if not _COMMIT_SHA_RE.fullmatch(commit_sha):
    raise ValueError(
        f"History record field 'commit_sha' must be a 7-to-40 char hex SHA: {commit_sha!r}."
    )

  pr_number = record["pr_number"]
  pr_url_raw = record["pr_url"]
  if pr_number is not None:
    if not _is_strict_int(pr_number) or pr_number < 1:
      raise ValueError(
          "History record field 'pr_number' must be a positive integer or null."
      )
    if pr_url_raw is None:
      raise ValueError(
          "History record field 'pr_url' is required when 'pr_number' is set."
      )
    pr_url: Optional[str] = _validate_https_url(pr_url_raw, "pr_url")
  else:
    if pr_url_raw is not None:
      raise ValueError(
          "History record field 'pr_number' is required when 'pr_url' is set."
      )
    pr_url = None

  closes_issue = record["closes_issue"]
  if not isinstance(closes_issue, bool):
    raise ValueError(
        "History record field 'closes_issue' must be a boolean."
    )

  tests_added = record["tests_added"]
  if not _is_strict_int(tests_added) or tests_added < 0:
    raise ValueError(
        "History record field 'tests_added' must be a non-negative integer."
    )

  scars_earned = _validate_string_list(record["scars_earned"], "scars_earned")

  normalized = copy.deepcopy(dict(record))
  normalized.update({
      "id": norm_id,
      "issue_url": issue_url,
      "title": title,
      "request": request_text,
      "branch": branch,
      "subprojects": subprojects,
      "started_at": started_at,
      "completed_at": completed_at,
      "commit_sha": commit_sha,
      "pr_number": pr_number,
      "pr_url": pr_url,
      "closes_issue": closes_issue,
      "tests_added": tests_added,
      "scars_earned": scars_earned,
  })

  if "session_audit" in normalized and normalized["session_audit"] is not None:
    if not isinstance(normalized["session_audit"], dict):
      raise ValueError(
          "History record field 'session_audit' must be a JSON object."
      )
    normalized["session_audit"] = strip_session_audit_paths(
        normalized["session_audit"]
    )

  return normalized


def _escape_markdown_cell(text: str) -> str:
  """Escape pipe characters and collapse newlines inside Markdown table cells."""
  single_line = " ".join(text.splitlines()).strip()
  return single_line.replace("|", "\\|")


def _format_scar_label(raw_scar: str) -> str:
  """Format one ``scars_earned`` entry as a compact Markdown cell token."""
  head = raw_scar.split(":", 1)[0].strip()
  escaped_head = _escape_markdown_cell(head)
  match = _SCAR_TOKEN_PREFIX_RE.fullmatch(escaped_head)
  if match:
    return f"`{match.group(1)}`{match.group(2)}"
  return f"`{escaped_head}`"


def render_history_markdown(records: Sequence[Mapping[str, Any]]) -> str:
  """Deterministically render ``.workflow/history.md`` from ``history.json`` records.

  Args:
    records: Ordered sequence of history record dictionaries.

  Returns:
    Full Markdown document string ending with a trailing newline.
  """
  lines: List[str] = [
      "# Repository Request History Log",
      "",
      "| Date | Ticket | Summary | Branch | PR | Tests | Scars Earned |",
      "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
  ]
  for rec in records:
    date_str = str(rec.get("completed_at") or "")[:10]
    ticket_id = _escape_markdown_cell(str(rec.get("id") or ""))
    issue_url = rec.get("issue_url")
    if isinstance(issue_url, str) and issue_url.strip():
      ticket_cell = f"[{ticket_id}]({issue_url.strip()})"
    else:
      ticket_cell = ticket_id

    summary_cell = _escape_markdown_cell(str(rec.get("title") or ""))
    branch_cell = f"`{_escape_markdown_cell(str(rec.get('branch') or ''))}`"

    pr_number = rec.get("pr_number")
    pr_url = rec.get("pr_url")
    if _is_strict_int(pr_number) and isinstance(pr_url, str) and pr_url.strip():
      pr_cell = f"[PR #{pr_number}]({pr_url.strip()})"
    elif _is_strict_int(pr_number):
      pr_cell = f"PR #{pr_number}"
    else:
      pr_cell = "-"

    tests_added = rec.get("tests_added", 0)
    tests_cell = f"+{tests_added}"

    scars = rec.get("scars_earned") or []
    if scars:
      scars_cell = ", ".join(_format_scar_label(str(s)) for s in scars)
    else:
      scars_cell = "-"

    lines.append(
        f"| {date_str} | {ticket_cell} | {summary_cell} | {branch_cell} "
        f"| {pr_cell} | {tests_cell} | {scars_cell} |"
    )

  return "\n".join(lines) + "\n"


def _write_ledger_pair_atomically(
    history_json_path: str,
    json_text: str,
    history_md_path: str,
    md_text: str,
) -> None:
  """Stage both temporary files before replacing authoritative JSON then Markdown."""
  tmp_json: Optional[str] = None
  tmp_md: Optional[str] = None
  json_replaced = False
  md_replaced = False
  try:
    tmp_json = stage_atomic_text(
        history_json_path,
        json_text,
        prefix=".tmp_history_",
        suffix=".json",
    )
    tmp_md = stage_atomic_text(
        history_md_path,
        md_text,
        prefix=".tmp_history_",
        suffix=".md",
    )
    os.replace(tmp_json, history_json_path)
    json_replaced = True
    os.replace(tmp_md, history_md_path)
    md_replaced = True
  finally:
    if tmp_json is not None and not json_replaced:
      try:
        os.unlink(tmp_json)
      except OSError:
        pass
    if tmp_md is not None and not md_replaced:
      try:
        os.unlink(tmp_md)
      except OSError:
        pass


def add_history_record(
    history_json_path: str,
    history_md_path: str,
    record: Mapping[str, Any],
    *,
    upsert: bool = False,
    registry: Optional[TicketTypeRegistry] = None,
) -> Dict[str, Any]:
  """Validate and atomically append or upsert a ticket into both ledger files.

  Args:
    history_json_path: Path to ``.workflow/history.json``.
    history_md_path: Path to ``.workflow/history.md``.
    record: Candidate ticket dictionary matching the canonical ledger schema.
    upsert: When True, replace an existing record with the same ticket ID.
    registry: Optional custom ``TicketTypeRegistry``.

  Returns:
    Summary dictionary containing ``action`` (``added`` or ``updated``),
    ``ticket_id``, ``total_records``, ``history_json``, and ``history_md``.

  Raises:
    ValueError: If ``record`` is invalid, contains ``NaN``/``Infinity``, or
      duplicates an existing ticket ID when ``upsert`` is False.
    OSError: If staging or atomic replacement fails.
  """
  reg = _resolve_registry(registry)
  normalized = validate_history_record(record, registry=reg)
  norm_id = normalized["id"]

  records = load_history_records(history_json_path, allow_missing=True)
  matched_idx = -1
  for idx, existing in enumerate(records):
    existing_id = _canonical_record_id(existing, reg)
    if existing_id.lower() == norm_id.lower():
      matched_idx = idx

  if matched_idx >= 0:
    if not upsert:
      raise ValueError(
          f"Duplicate ticket ID '{norm_id}' already exists in {history_json_path}. "
          "Pass --upsert to replace the existing record."
      )
    records[matched_idx] = normalized
    action = "updated"
  else:
    records.append(normalized)
    action = "added"

  json_text = json.dumps(records, indent=2, allow_nan=False) + "\n"
  md_text = render_history_markdown(records)
  _write_ledger_pair_atomically(
      history_json_path, json_text, history_md_path, md_text
  )

  return {
      "action": action,
      "ticket_id": norm_id,
      "total_records": len(records),
      "history_json": history_json_path,
      "history_md": history_md_path,
  }


def render_history_file(
    history_json_path: str,
    history_md_path: str,
    *,
    check: bool = False,
) -> Dict[str, Any]:
  """Rebuild ``.workflow/history.md`` from ``history.json`` or verify parity.

  Args:
    history_json_path: Path to ``.workflow/history.json``.
    history_md_path: Path to ``.workflow/history.md``.
    check: When True, verify exact parity without mutating ``history_md_path``.

  Returns:
    Dictionary summarizing sync status, record count, and change flag.

  Raises:
    FileNotFoundError: If ``history_json_path`` does not exist.
    ValueError: If ``check`` is True and ``history_md_path`` is missing or out
      of sync with rendered output.
  """
  records = load_history_records(history_json_path, allow_missing=False)
  expected_md = render_history_markdown(records)

  existing_md: Optional[str] = None
  if os.path.isfile(history_md_path):
    with open(history_md_path, "r", encoding="utf-8") as fh:
      existing_md = fh.read()

  if check:
    if existing_md is None:
      raise ValueError(
          f"History Markdown file is missing and out of sync: {history_md_path}"
      )
    if existing_md != expected_md:
      raise ValueError(
          f"History Markdown file is out of sync with {history_json_path}: {history_md_path}"
      )
    return {
        "in_sync": True,
        "changed": False,
        "record_count": len(records),
        "history_md": history_md_path,
    }

  changed = existing_md != expected_md
  if changed:
    atomic_write_text(
        history_md_path,
        expected_md,
        prefix=".tmp_history_",
        suffix=".md",
    )
  return {
      "in_sync": True,
      "changed": changed,
      "record_count": len(records),
      "history_md": history_md_path,
  }


def _compact_record(
    record: Mapping[str, Any], *, include_audit: bool = False
) -> Dict[str, Any]:
  """Return a copy of ``record`` omitting verbose ``session_audit`` by default."""
  result = copy.deepcopy(dict(record))
  if not include_audit:
    result.pop("session_audit", None)
  return result


def query_history(
    records: Sequence[Mapping[str, Any]],
    *,
    ticket_id: Optional[str] = None,
    recent: Optional[int] = None,
    stats: bool = False,
    include_audit: bool = False,
    registry: Optional[TicketTypeRegistry] = None,
) -> Dict[str, Any]:
  """Query history records by ticket ID, recent count, or aggregate statistics.

  Args:
    records: Sequence of history record dictionaries.
    ticket_id: Optional ticket identifier to look up.
    recent: Optional positive integer count of most recent records to return.
    stats: When True, return aggregate counts and date range statistics.
    include_audit: When True, retain verbose ``session_audit`` payloads.
    registry: Optional custom ``TicketTypeRegistry``.

  Returns:
    Compact query result dictionary keyed by ``mode`` (``ticket``, ``recent``,
    or ``stats``).

  Raises:
    ValueError: If zero or multiple query modes are set, ``recent`` is not a
      positive integer, or ``ticket_id`` is not found.
  """
  selected_modes = (
      int(ticket_id is not None) + int(recent is not None) + int(bool(stats))
  )
  if selected_modes != 1:
    raise ValueError(
        "Specify exactly one query mode: --ticket, --recent, or --stats."
    )

  reg = _resolve_registry(registry)

  if ticket_id is not None:
    _, norm_id = reg.resolve(ticket_id)
    matches = [
        _compact_record(rec, include_audit=include_audit)
        for rec in records
        if _canonical_record_id(rec, reg).lower() == norm_id.lower()
    ]
    if not matches:
      raise ValueError(f"Ticket '{norm_id}' not found in history ledger.")
    return {
        "mode": "ticket",
        "ticket_id": norm_id,
        "count": len(matches),
        "matches": matches,
    }

  if recent is not None:
    if not _is_strict_int(recent) or recent < 1:
      raise ValueError("--recent must be a positive integer.")
    sliced = [
        _compact_record(rec, include_audit=include_audit)
        for rec in records[-recent:]
    ]
    return {
        "mode": "recent",
        "requested": recent,
        "count": len(sliced),
        "total_records": len(records),
        "records": sliced,
    }

  github_count = 0
  local_count = 0
  total_tests_added = 0
  total_scars_earned = 0
  unique_scars: set[str] = set()
  for rec in records:
    raw_id = str(rec.get("id") or "").strip()
    resolved = reg.try_resolve(raw_id) if raw_id else None
    if resolved is not None and resolved[0] == "GITHUB":
      github_count += 1
    elif resolved is not None and resolved[0] == "LOCAL":
      local_count += 1
    tests_val = rec.get("tests_added", 0)
    if _is_strict_int(tests_val):
      total_tests_added += tests_val
    scars = rec.get("scars_earned") or []
    if isinstance(scars, list):
      total_scars_earned += len(scars)
      for s in scars:
        unique_scars.add(str(s).split(":", 1)[0].strip())

  first_completed = str(records[0].get("completed_at") or "") if records else None
  last_completed = str(records[-1].get("completed_at") or "") if records else None
  latest_ticket = str(records[-1].get("id") or "") if records else None

  return {
      "mode": "stats",
      "total_records": len(records),
      "github_count": github_count,
      "local_count": local_count,
      "total_tests_added": total_tests_added,
      "total_scars_earned": total_scars_earned,
      "unique_scars_count": len(unique_scars),
      "first_completed_at": first_completed,
      "last_completed_at": last_completed,
      "latest_ticket_id": latest_ticket,
  }


def format_query_markdown(result: Mapping[str, Any]) -> str:
  """Render a ``query_history`` result dictionary as compact Markdown.

  Args:
    result: Dictionary returned by ``query_history``.

  Returns:
    Markdown string ending with a trailing newline.

  Raises:
    ValueError: If ``result["mode"]`` is unknown.
  """
  mode = str(result.get("mode") or "")
  if mode == "ticket":
    return render_history_markdown(result.get("matches") or [])
  if mode == "recent":
    return render_history_markdown(result.get("records") or [])
  if mode == "stats":
    lines = [
        "# Request History Ledger Stats",
        "",
        "| Metric | Value |",
        "| :--- | :--- |",
        f"| Total Records | {result.get('total_records', 0)} |",
        f"| GitHub Issues | {result.get('github_count', 0)} |",
        f"| Local Tickets | {result.get('local_count', 0)} |",
        f"| Total Tests Added | +{result.get('total_tests_added', 0)} |",
        f"| Total Scars Earned | {result.get('total_scars_earned', 0)} |",
        f"| Unique Scars | {result.get('unique_scars_count', 0)} |",
        f"| First Completed | {result.get('first_completed_at') or '-'} |",
        f"| Last Completed | {result.get('last_completed_at') or '-'} |",
        f"| Latest Ticket | {result.get('latest_ticket_id') or '-'} |",
    ]
    return "\n".join(lines) + "\n"
  raise ValueError(f"Unsupported query result mode: {mode!r}.")


def validate_history_ledger(
    history_json_path: str,
    history_md_path: Optional[str] = None,
    *,
    check_md: bool = True,
    strict_unique: bool = False,
    registry: Optional[TicketTypeRegistry] = None,
) -> Dict[str, Any]:
  """Validate every record in ``history.json`` and verify ``history.md`` parity.

  Args:
    history_json_path: Path to ``.workflow/history.json``.
    history_md_path: Path to ``.workflow/history.md`` when ``check_md`` is True.
    check_md: When True, assert exact parity with ``history_md_path``.
    strict_unique: When True, fail if any duplicate ticket IDs exist.
    registry: Optional custom ``TicketTypeRegistry``.

  Returns:
    Validation summary dictionary containing ``valid``, ``record_count``,
    ``duplicate_ids``, and ``md_checked``.

  Raises:
    FileNotFoundError: If ``history_json_path`` does not exist.
    ValueError: If any record fails schema validation, ``strict_unique`` sees
      duplicate IDs, or ``history_md_path`` drifts from rendered output.
  """
  reg = _resolve_registry(registry)
  records = load_history_records(history_json_path, allow_missing=False)
  seen_counts: collections.Counter[str] = collections.Counter()
  for idx, rec in enumerate(records):
    try:
      normalized = validate_history_record(rec, registry=reg)
    except ValueError as exc:
      rec_id = rec.get("id", f"index {idx}")
      raise ValueError(
          f"Invalid history record #{idx} ({rec_id}): {exc}"
      ) from exc
    seen_counts[normalized["id"]] += 1

  duplicate_ids = sorted(tid for tid, cnt in seen_counts.items() if cnt > 1)
  if strict_unique and duplicate_ids:
    joined = ", ".join(duplicate_ids)
    raise ValueError(
        f"Duplicate ticket IDs found in {history_json_path}: {joined}."
    )

  if check_md:
    if not history_md_path:
      raise ValueError(
          "history_md_path is required when check_md is True."
      )
    render_history_file(history_json_path, history_md_path, check=True)

  return {
      "valid": True,
      "record_count": len(records),
      "duplicate_ids": duplicate_ids,
      "md_checked": bool(check_md),
      "history_json": history_json_path,
      "history_md": history_md_path if check_md else None,
  }


def _parse_subprojects_arg(raw_items: Optional[List[str]]) -> List[str]:
  """Split repeatable or comma-separated ``--subprojects`` flags into a list."""
  result: List[str] = []
  for item in raw_items or []:
    for part in item.split(","):
      cleaned = part.strip()
      if cleaned:
        result.append(cleaned)
  return result


class HistoryLedgerScript(BaseScript):
  """BaseScript runner for Target 90 request history ledger operations."""

  def __init__(self, registry: Optional[TicketTypeRegistry] = None) -> None:
    """Initialize the script runner with an optional ticket type registry.

    Args:
      registry: Optional custom ``TicketTypeRegistry``. Uses the default
        registry when None.
    """
    super().__init__()
    self.registry: TicketTypeRegistry = _resolve_registry(registry)
    self.subcommand: str = ""
    self.as_json: bool = False
    self.history_json_path: str = DEFAULT_HISTORY_JSON
    self.history_md_path: str = DEFAULT_HISTORY_MD
    self.record_file: Optional[str] = None
    self.upsert: bool = False
    self.record_flags: Dict[str, Any] = {}
    self.session_audit_file: Optional[str] = None
    self.check_only: bool = False
    self.query_ticket: Optional[str] = None
    self.query_recent: Optional[int] = None
    self.query_stats: bool = False
    self.query_format: str = "json"
    self.include_audit: bool = False
    self.skip_md: bool = False
    self.strict_unique: bool = False

  def _add_common_paths(
      self, parser: argparse.ArgumentParser, *, include_md: bool = True
  ) -> None:
    """Register shared ledger file path and JSON output flags on a subparser."""
    parser.add_argument(
        "--history-json",
        default=DEFAULT_HISTORY_JSON,
        help="Path to .workflow/history.json.",
    )
    if include_md:
      parser.add_argument(
          "--history-md",
          default=DEFAULT_HISTORY_MD,
          help="Path to .workflow/history.md.",
      )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="sub_json",
        help="Emit output as JSON.",
    )

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parse CLI arguments into script attributes without calling ``sys.exit()``.

    Args:
      args: Optional explicit argument vector for hermetic unit tests.
    """
    super().parse_args(args)
    parser = HistoryLedgerArgumentParser(
        prog="history_ledger.py",
        description="Validate, update, render, and query Target 90 request history ledgers.",
        epilog=(
            "Examples:\n"
            "  python3 scripts/history_ledger.py add --record-file /tmp/record.json\n"
            "  python3 scripts/history_ledger.py render --check\n"
            "  python3 scripts/history_ledger.py query --recent 5 --format markdown\n"
            "  python3 scripts/history_ledger.py validate"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit output as JSON.",
    )
    subparsers = parser.add_subparsers(
        dest="subcommand",
        parser_class=HistoryLedgerArgumentParser,
        help="Subcommand to execute (add, render, query, or validate).",
    )

    p_add = subparsers.add_parser(
        "add",
        help="Validate and atomically append or upsert a record into history.json and history.md.",
    )
    self._add_common_paths(p_add, include_md=True)
    p_add.add_argument(
        "--record-file",
        default=None,
        help="Path to a JSON file containing a single history record object.",
    )
    p_add.add_argument(
        "--upsert",
        action="store_true",
        default=False,
        help="Replace an existing ticket record with the same ID instead of failing.",
    )
    p_add.add_argument("--id", dest="ticket_id", default=None, help="Ticket ID (GH-<N> or LOCAL-<N>).")
    p_add.add_argument("--issue-url", default=None, help="Issue URL (required for GH-<N>, omitted for LOCAL-<N>).")
    p_add.add_argument("--title", default=None, help="Simple English summary title.")
    p_add.add_argument("--request", default=None, help="Ticket request description.")
    p_add.add_argument("--branch", default=None, help="Git branch name.")
    p_add.add_argument(
        "--subprojects",
        action="append",
        default=None,
        help="Subproject name(s), repeatable or comma-separated.",
    )
    p_add.add_argument("--started-at", default=None, help="ISO-8601 start timestamp.")
    p_add.add_argument("--completed-at", default=None, help="ISO-8601 completion timestamp.")
    p_add.add_argument("--commit-sha", default=None, help="Merged commit SHA (7-40 hex chars).")
    p_add.add_argument("--pr-number", type=int, default=None, help="Pull request number.")
    p_add.add_argument("--pr-url", default=None, help="Pull request HTTPS URL.")
    closes_grp = p_add.add_mutually_exclusive_group()
    closes_grp.add_argument(
        "--closes-issue",
        dest="closes_issue",
        action="store_true",
        default=None,
        help="Mark closes_issue as true.",
    )
    closes_grp.add_argument(
        "--no-closes-issue",
        dest="closes_issue",
        action="store_false",
        default=None,
        help="Mark closes_issue as false.",
    )
    p_add.add_argument("--tests-added", type=int, default=None, help="Number of tests added.")
    p_add.add_argument(
        "--scar",
        action="append",
        dest="scars_earned",
        default=None,
        help="Repeatable earned scar entry.",
    )
    p_add.add_argument(
        "--session-audit-file",
        default=None,
        help="Optional JSON file containing path-free session_audit metrics.",
    )

    p_render = subparsers.add_parser(
        "render",
        help="Deterministically rebuild .workflow/history.md from .workflow/history.json.",
    )
    self._add_common_paths(p_render, include_md=True)
    p_render.add_argument(
        "--check",
        action="store_true",
        default=False,
        help="Verify parity without mutating .workflow/history.md.",
    )

    p_query = subparsers.add_parser(
        "query",
        help="Print compact lookup output by ticket ID, recent count, or aggregate stats.",
    )
    self._add_common_paths(p_query, include_md=False)
    p_query.add_argument("--ticket", default=None, help="Lookup a specific ticket ID.")
    p_query.add_argument("--recent", type=int, default=None, help="Return the most recent N records.")
    p_query.add_argument("--stats", action="store_true", default=False, help="Print aggregate ledger counts.")
    p_query.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        dest="query_format",
        help="Output format (json or markdown).",
    )
    p_query.add_argument(
        "--include-audit",
        action="store_true",
        default=False,
        help="Include full session_audit payloads in ticket/recent queries.",
    )

    p_val = subparsers.add_parser(
        "validate",
        help="Validate .workflow/history.json schema and .workflow/history.md parity.",
    )
    self._add_common_paths(p_val, include_md=True)
    p_val.add_argument(
        "--skip-md",
        action="store_true",
        default=False,
        help="Skip .workflow/history.md parity verification.",
    )
    p_val.add_argument(
        "--strict-unique",
        action="store_true",
        default=False,
        help="Fail if duplicate ticket IDs exist anywhere in history.json.",
    )

    ns = parser.parse_args(self.raw_args)
    if not ns.subcommand:
      parser.error("Specify a subcommand: add, render, query, or validate.")

    self.subcommand = ns.subcommand
    self.as_json = bool(ns.as_json or getattr(ns, "sub_json", False))
    self.history_json_path = ns.history_json
    self.history_md_path = getattr(ns, "history_md", DEFAULT_HISTORY_MD)

    if self.subcommand == "add":
      self.record_file = ns.record_file
      self.upsert = bool(ns.upsert)
      self.session_audit_file = ns.session_audit_file
      flag_values = {
          "id": ns.ticket_id,
          "issue_url": ns.issue_url,
          "title": ns.title,
          "request": ns.request,
          "branch": ns.branch,
          "subprojects": ns.subprojects,
          "started_at": ns.started_at,
          "completed_at": ns.completed_at,
          "commit_sha": ns.commit_sha,
          "pr_number": ns.pr_number,
          "pr_url": ns.pr_url,
          "closes_issue": ns.closes_issue,
          "tests_added": ns.tests_added,
          "scars_earned": ns.scars_earned,
      }
      has_any_flag = any(v is not None for v in flag_values.values())
      if self.record_file is not None and has_any_flag:
        parser.error("Cannot combine --record-file with explicit record field flags.")
      if self.record_file is None and not has_any_flag:
        parser.error("Provide --record-file or explicit record field flags.")
      self.record_flags = flag_values
    elif self.subcommand == "render":
      self.check_only = bool(ns.check)
    elif self.subcommand == "query":
      selected = (
          int(ns.ticket is not None)
          + int(ns.recent is not None)
          + int(bool(ns.stats))
      )
      if selected != 1:
        parser.error("Specify exactly one of --ticket, --recent, or --stats.")
      if ns.recent is not None and ns.recent < 1:
        parser.error("--recent must be a positive integer.")
      self.query_ticket = ns.ticket
      self.query_recent = ns.recent
      self.query_stats = bool(ns.stats)
      self.query_format = "json" if self.as_json else ns.query_format
      self.include_audit = bool(ns.include_audit)
    elif self.subcommand == "validate":
      self.skip_md = bool(ns.skip_md)
      self.strict_unique = bool(ns.strict_unique)

  def _load_incoming_record(self) -> Dict[str, Any]:
    """Build the incoming record dict from ``--record-file`` or explicit flags."""
    if self.record_file is not None:
      if not os.path.isfile(self.record_file):
        raise FileNotFoundError(f"Record file not found: {self.record_file}")
      with open(self.record_file, "r", encoding="utf-8") as fh:
        payload = json.load(
            fh, parse_constant=_reject_non_standard_json_constant
        )
      if not isinstance(payload, dict):
        raise ValueError(
            f"Record file must contain a JSON object: {self.record_file}"
        )
      record: Dict[str, Any] = payload
    else:
      closes_val = self.record_flags.get("closes_issue")
      if closes_val is None:
        closes_val = self.record_flags.get("issue_url") is not None
      record = {
          "id": self.record_flags["id"],
          "issue_url": self.record_flags["issue_url"],
          "title": self.record_flags["title"],
          "request": self.record_flags["request"],
          "branch": self.record_flags["branch"],
          "subprojects": _parse_subprojects_arg(
              self.record_flags["subprojects"]
          ),
          "started_at": self.record_flags["started_at"],
          "completed_at": self.record_flags["completed_at"],
          "commit_sha": self.record_flags["commit_sha"],
          "pr_number": self.record_flags["pr_number"],
          "pr_url": self.record_flags["pr_url"],
          "closes_issue": closes_val,
          "tests_added": self.record_flags["tests_added"],
          "scars_earned": list(self.record_flags["scars_earned"] or []),
      }

    if self.session_audit_file is not None:
      if not os.path.isfile(self.session_audit_file):
        raise FileNotFoundError(
            f"Session audit file not found: {self.session_audit_file}"
        )
      with open(self.session_audit_file, "r", encoding="utf-8") as fh:
        audit_payload = json.load(
            fh, parse_constant=_reject_non_standard_json_constant
        )
      if not isinstance(audit_payload, dict):
        raise ValueError(
            f"Session audit file must contain a JSON object: {self.session_audit_file}"
        )
      record = copy.deepcopy(record)
      record["session_audit"] = audit_payload

    return record

  def _run_add(self) -> int:
    """Execute the ``add`` subcommand."""
    record = self._load_incoming_record()
    result = add_history_record(
        self.history_json_path,
        self.history_md_path,
        record,
        upsert=self.upsert,
        registry=self.registry,
    )
    if self.as_json:
      self.stdout.write(json.dumps(result, allow_nan=False) + "\n")
    else:
      verb = "Updated" if result["action"] == "updated" else "Added"
      self.stdout.write(
          f"{verb} {result['ticket_id']} ({result['total_records']} total records)\n"
      )
    return 0

  def _run_render(self) -> int:
    """Execute the ``render`` subcommand."""
    result = render_history_file(
        self.history_json_path,
        self.history_md_path,
        check=self.check_only,
    )
    if self.as_json:
      self.stdout.write(json.dumps(result, allow_nan=False) + "\n")
    elif self.check_only:
      self.stdout.write(
          f"OK: {self.history_md_path} matches {self.history_json_path} "
          f"({result['record_count']} records)\n"
      )
    elif result["changed"]:
      self.stdout.write(
          f"Rendered {self.history_md_path} ({result['record_count']} records)\n"
      )
    else:
      self.stdout.write(
          f"Already up to date: {self.history_md_path} "
          f"({result['record_count']} records)\n"
      )
    return 0

  def _run_query(self) -> int:
    """Execute the ``query`` subcommand."""
    records = load_history_records(self.history_json_path, allow_missing=False)
    result = query_history(
        records,
        ticket_id=self.query_ticket,
        recent=self.query_recent,
        stats=self.query_stats,
        include_audit=self.include_audit,
        registry=self.registry,
    )
    if self.query_format == "markdown":
      self.stdout.write(format_query_markdown(result))
    else:
      self.stdout.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return 0

  def _run_validate(self) -> int:
    """Execute the ``validate`` subcommand."""
    result = validate_history_ledger(
        self.history_json_path,
        self.history_md_path,
        check_md=not self.skip_md,
        strict_unique=self.strict_unique,
        registry=self.registry,
    )
    if self.as_json:
      self.stdout.write(json.dumps(result, allow_nan=False) + "\n")
    else:
      parity = "and history.md parity" if result["md_checked"] else "(JSON only)"
      self.stdout.write(
          f"OK: validated {result['record_count']} record(s) {parity}\n"
      )
    return 0

  def run(self) -> int:
    """Dispatch the selected history ledger subcommand.

    Returns:
      Process exit code (0 on success).

    Raises:
      HistoryLedgerCliError: If validation, file access, or dispatch fails.
    """
    try:
      if self.subcommand == "add":
        return self._run_add()
      if self.subcommand == "render":
        return self._run_render()
      if self.subcommand == "query":
        return self._run_query()
      if self.subcommand == "validate":
        return self._run_validate()
      raise HistoryLedgerCliError(f"Unsupported subcommand: {self.subcommand}")
    except (ValueError, OSError) as exc:
      raise HistoryLedgerCliError(str(exc)) from exc

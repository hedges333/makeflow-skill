"""Issue tracker provider base classes and immutable passive data models (GH-314).

Defines ``TicketIdScheme``, ``TicketSummary``, ``TicketDetail``, and the
abstract ``IssueTrackerProvider`` interface so Makeflow DAG gates program to
one tracker contract instead of branching on platform-specific identifiers.
All remote ticket text is normalized into frozen passive dataclasses
(SCAR-SEC-0001).
"""

import abc
from dataclasses import dataclass
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


def _parse_positive_ascii_int(text: str) -> Optional[int]:
  """Parses a strictly positive ASCII decimal integer string."""
  if not text or not text.isascii() or not text.isdigit():
    return None
  num = int(text)
  return num if num > 0 else None


@dataclass(frozen=True)
class TicketIdScheme:
  """Declarative ticket identifier, branch pattern, and commit trailer rules.

  Attributes:
    provider_name: Canonical tracker provider identifier (for example ``github``
      or ``local``).
    prefix: Canonical uppercase ID prefix including separator (for example
      ``GH-`` or ``LOCAL-``).
    branch_prefix: Lowercase prefix inside feature branches (for example ``""``
      for ``feat/42-slug`` or ``"local-"`` for ``feat/local-5-slug``).
    trailer_key: Default commit trailer key when same-provider auto-closing is
      disabled (for example ``Ticket`` or ``Issue``).
    uses_hash_ref: True when same-provider commits support ``Issue: #<N>`` and
      ``closes #<N>`` syntax.
    accepts_bare_digits: True when positive bare digits (``42`` or ``#42``)
      canonicalize into this scheme.
    numeric_pattern: Regex matching the ticket suffix following ``prefix``.
  """

  provider_name: str
  prefix: str
  branch_prefix: str = ""
  trailer_key: str = "Ticket"
  uses_hash_ref: bool = False
  accepts_bare_digits: bool = False
  numeric_pattern: str = r"[1-9][0-9]*"

  def canonicalize(self, raw_value: Any) -> Optional[str]:
    """Canonicalizes ``raw_value`` under this scheme, or returns None.

    Args:
      raw_value: Raw ticket identifier scalar (str, int, bool, or None).

    Returns:
      Canonical uppercase ticket identifier when matched, otherwise None.
    """
    if raw_value is None or isinstance(raw_value, bool):
      return None
    raw = str(raw_value).strip()
    if not raw:
      return None

    upper_prefix = self.prefix.upper()
    if upper_prefix and raw.upper().startswith(upper_prefix):
      suffix = raw[len(upper_prefix) :]
      if self.numeric_pattern == r"[1-9][0-9]*":
        num = _parse_positive_ascii_int(suffix)
        return f"{upper_prefix}{num}" if num is not None else None
      if re.fullmatch(self.numeric_pattern, suffix):
        return f"{upper_prefix}{suffix}"
      return None

    if self.accepts_bare_digits:
      if raw.startswith("#"):
        num = _parse_positive_ascii_int(raw[1:])
        return f"{upper_prefix}{num}" if num is not None else None
      num = _parse_positive_ascii_int(raw)
      if num is not None:
        return f"{upper_prefix}{num}"
    return None

  def matches(self, ticket_id: str) -> bool:
    """Returns True when ``ticket_id`` conforms to this scheme.

    Args:
      ticket_id: Candidate ticket identifier string.

    Returns:
      True when ``ticket_id`` matches this scheme's prefix or pattern.
    """
    return self.canonicalize(ticket_id) is not None

  def extract_number(self, ticket_id: str) -> Optional[str]:
    """Extracts the trailing numeric or key suffix from a ticket identifier.

    Args:
      ticket_id: Raw or canonical ticket identifier string.

    Returns:
      Trailing suffix string (for example ``"314"``), or None if unmatched.
    """
    canon = self.canonicalize(ticket_id)
    if canon is None:
      return None
    upper_prefix = self.prefix.upper()
    if upper_prefix and canon.startswith(upper_prefix):
      return canon[len(upper_prefix) :]
    return canon

  def parse_branch_ticket_id(self, branch_name: str) -> Optional[str]:
    """Extracts a canonical ticket ID from a standard Makeflow branch name.

    Args:
      branch_name: Git branch name (for example ``feat/314-providers`` or
        ``fix/local-7-bug``).

    Returns:
      Canonical ticket ID string when matched, otherwise None.
    """
    clean = (branch_name or "").strip()
    if not clean:
      return None
    escaped_bp = re.escape(self.branch_prefix)
    pattern = re.compile(
        rf"^(?:feat|fix|ticket)/{escaped_bp}({self.numeric_pattern})(?:-|$)",
        re.IGNORECASE,
    )
    match = pattern.match(clean)
    if not match:
      return None
    suffix = match.group(1)
    if self.numeric_pattern == r"[1-9][0-9]*":
      num = _parse_positive_ascii_int(suffix)
      if num is None:
        return None
      return f"{self.prefix.upper()}{num}"
    return f"{self.prefix.upper()}{suffix}"

  def parse_branch_slug(self, branch_name: str) -> Optional[str]:
    """Extracts the descriptive slug portion after the ticket segment.

    Args:
      branch_name: Git branch name (for example ``feat/local-7-fix-bug``).

    Returns:
      Raw slug substring after the ticket hyphen, or None if unmatched.
    """
    clean = (branch_name or "").strip()
    if not clean:
      return None
    escaped_bp = re.escape(self.branch_prefix)
    pattern = re.compile(
        rf"^(?:feat|fix|ticket)/{escaped_bp}(?:{self.numeric_pattern})-(.+)$",
        re.IGNORECASE,
    )
    match = pattern.match(clean)
    if not match:
      return None
    return match.group(1)

  def format_trailer(self, ticket_id: str, auto_close: bool = False) -> str:
    """Formats the canonical commit trailer line for ``ticket_id``.

    Args:
      ticket_id: Raw or canonical ticket identifier string.
      auto_close: True when forge and tracker share a same-provider auto-close
        contract (such as GitHub ``Issue: #<N>``).

    Returns:
      Formatted trailer line (for example ``Issue: #314`` or
      ``Ticket: LOCAL-5``).
    """
    canon = self.canonicalize(ticket_id) or str(ticket_id or "").strip()
    if self.uses_hash_ref and auto_close:
      num = self.extract_number(canon)
      if num:
        return f"{self.trailer_key}: #{num}"
    return f"{self.trailer_key}: {canon}"

  def matches_commit_trailer(
      self,
      msg: str,
      ticket_id: Optional[str] = None,
      auto_close: bool = False,
  ) -> bool:
    """Checks whether ``msg`` contains a compliant trailer for this scheme.

    Args:
      msg: Full commit message text.
      ticket_id: Optional expected ticket identifier to enforce.
      auto_close: True when same-provider ``closes #<N>`` syntax is allowed.

    Returns:
      True when ``msg`` contains a valid matching trailer line, otherwise False.
    """
    if self.uses_hash_ref and auto_close:
      if ticket_id:
        expected_num = self.extract_number(ticket_id)
        if not expected_num:
          return False
        num_pat = re.escape(expected_num)
      else:
        num_pat = r"\d+"
      if re.search(
          rf"(?im)^(?:Issue:\s*#{num_pat}|(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s*#{num_pat})\s*$",
          msg,
      ):
        return True
      if re.search(
          rf"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#{num_pat}\b",
          msg,
      ):
        return True
      return False

    expected = self.canonicalize(ticket_id) if ticket_id else None
    key_pat = re.escape(self.trailer_key)
    if expected:
      pattern = re.compile(
          rf"(?im)^{key_pat}:\s*{re.escape(expected)}\s*$"
      )
    else:
      pattern = re.compile(
          rf"(?im)^{key_pat}:\s*{re.escape(self.prefix.upper())}{self.numeric_pattern}\s*$"
      )
    return bool(pattern.search(msg))


@dataclass(frozen=True)
class TicketSummary:
  """Immutable passive summary for one backlog or search ticket (SCAR-SEC-0001).

  Attributes:
    ticket_id: Canonical ticket identifier (for example ``GH-314``).
    title: Ticket title text stored strictly as passive data.
    status: Normalized status string (for example ``OPEN`` or ``CLOSED``).
    priority: Optional priority label (for example ``P0`` through ``P3``).
    labels: Tuple of label strings.
    assignees: Tuple of assignee handles.
    url: Optional remote ticket URL.
    source: Tracker provider name tag.
  """

  ticket_id: str
  title: str
  status: str = "OPEN"
  priority: str = ""
  labels: Tuple[str, ...] = ()
  assignees: Tuple[str, ...] = ()
  url: str = ""
  source: str = ""


@dataclass(frozen=True)
class TicketDetail:
  """Immutable passive detail record for an intake ticket (SCAR-SEC-0001).

  Attributes:
    ticket_id: Canonical ticket identifier.
    title: Ticket title text.
    body: Full ticket description text.
    comments: Tuple of passive comment dictionaries from the discussion thread.
    labels: Tuple of normalized label strings.
    assignees: Tuple of assignee handles.
    status: Normalized status string (for example ``OPEN`` or ``CLOSED``).
    url: Optional remote ticket URL.
    source: Tracker provider name tag.
  """

  ticket_id: str
  title: str
  body: str = ""
  comments: Tuple[Dict[str, Any], ...] = ()
  labels: Tuple[str, ...] = ()
  assignees: Tuple[str, ...] = ()
  status: str = "OPEN"
  url: str = ""
  source: str = ""

  def to_metadata_dict(self, branch: str = "") -> Dict[str, Any]:
    """Converts this passive ticket detail into a ``10_ticket.json`` mapping.

    Args:
      branch: Optional active Git branch name.

    Returns:
      Dictionary compatible with ``TicketMetadata.from_dict``.
    """
    return {
        "ticket_id": self.ticket_id,
        "title": self.title,
        "url": self.url,
        "branch": branch,
        "labels": list(self.labels),
        "source": self.source,
    }


class IssueTrackerProvider(abc.ABC):
  """Abstract base class for pluggable Makeflow issue tracker providers."""

  provider_name: str = ""
  id_scheme: TicketIdScheme
  last_raw_issue: Optional[Dict[str, Any]] = None

  def __init__(
      self,
      repo_root: str = ".",
      config: Optional[Mapping[str, Any]] = None,
      lock_dir: Optional[str] = None,
  ) -> None:
    """Initializes the tracker provider for a repository workspace.

    Args:
      repo_root: Absolute or relative Git repository root path.
      config: Optional normalized ``tracker`` configuration dictionary.
      lock_dir: Optional workspace mutex lock directory override.
    """
    self.repo_root: str = repo_root or "."
    self.config: Dict[str, Any] = dict(config) if isinstance(config, Mapping) else {}
    self.lock_dir: Optional[str] = lock_dir
    self.last_raw_issue: Optional[Dict[str, Any]] = None

  @abc.abstractmethod
  def fetch_ticket(self, ticket_id: str) -> Optional[TicketDetail]:
    """Fetches full ticket details including comment history (SCAR-PROC-0107).

    Args:
      ticket_id: Raw or canonical ticket identifier.

    Returns:
      Frozen ``TicketDetail`` if found, otherwise None.
    """

  @abc.abstractmethod
  def list_backlog(self, status: str = "OPEN") -> List[TicketSummary]:
    """Lists backlog tickets filtered by status.

    Args:
      status: Status filter (for example ``OPEN``, ``CLOSED``, or ``ALL``).

    Returns:
      List of frozen ``TicketSummary`` records.
    """

  @abc.abstractmethod
  def check_remote_conflict(self, ticket_id: str) -> Dict[str, Any]:
    """Checks whether another contributor or session already claimed the ticket.

    Args:
      ticket_id: Raw or canonical ticket identifier.

    Returns:
      Dictionary containing at minimum ``conflict`` boolean and diagnostics.
    """

  @abc.abstractmethod
  def check_dependencies(self, ticket_id: str) -> Dict[str, Any]:
    """Checks whether open upstream blocking dependencies prevent intake.

    Args:
      ticket_id: Raw or canonical ticket identifier.

    Returns:
      Dictionary with ``blocked`` boolean, ``blocking_count``, and
      ``open_blockers`` list.
    """

  @abc.abstractmethod
  def claim_ticket(self, ticket_id: str) -> Dict[str, Any]:
    """Claims a ticket in the tracker during Target 10 intake.

    Args:
      ticket_id: Raw or canonical ticket identifier.

    Returns:
      Dictionary with ``claimed`` boolean and provider diagnostics.
    """

  @abc.abstractmethod
  def search_open(self, query: str = "") -> List[TicketSummary]:
    """Searches open tickets for Target 40/45 NBO deduplication (SCAR-PROC-0108).

    Args:
      query: Optional search query string.

    Returns:
      List of matching open ``TicketSummary`` records.
    """

  @abc.abstractmethod
  def create_ticket(
      self,
      title: str,
      body: str = "",
      labels: Optional[Sequence[str]] = None,
      priority: str = "",
      blocked_by: Optional[Sequence[str]] = None,
  ) -> TicketDetail:
    """Creates a new issue in the tracker.

    Args:
      title: Non-empty ticket title.
      body: Optional ticket description body.
      labels: Optional sequence of labels.
      priority: Optional priority level string.
      blocked_by: Optional sequence of upstream blocking ticket IDs.

    Returns:
      Frozen ``TicketDetail`` representing the newly created ticket.
    """

  @abc.abstractmethod
  def close_ticket(self, ticket_id: str, comment: str = "") -> Dict[str, Any]:
    """Closes a ticket and optionally posts a resolution comment.

    Args:
      ticket_id: Raw or canonical ticket identifier.
      comment: Optional resolution comment text.

    Returns:
      Dictionary containing ``closed`` boolean and ``ticket_id``.
    """

"""Audit raw agy transcript.jsonl logs for workflow_query_scars usage (GH-365).

Scans agy session transcripts to extract every ``workflow_query_scars`` tool
invocation, its decoded input arguments, and its returned scar IDs from both
inline JSON responses and spilled ``output.txt`` files.
"""

from collections import Counter, deque
from dataclasses import dataclass
import json
import os
import re
from typing import Any, Deque, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import unquote

from lib.base_script import BaseScript, ScriptArgumentParser

DEFAULT_BRAIN_DIR = os.path.join("~", ".gemini", "antigravity-cli", "brain")

_SPILLED_OUTPUT_RE = re.compile(
    r"The output was large and was saved to:\s*file://([^\s]+)"
)
_SCAR_ID_RE = re.compile(r"\bSCAR-(?:LOCAL-)?[A-Z]+-\d+\b")
_SCAR_ID_PARTS_RE = re.compile(r"^(SCAR-(?:LOCAL-)?[A-Z]+-)(\d+)$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


@dataclass(frozen=True)
class ScarQueryCall:
  """Immutable record of one extracted ``workflow_query_scars`` tool call.

  Attributes:
    transcript_path: Absolute path to the source ``transcript.jsonl`` file.
    step_index: Integer step index of the ``PLANNER_RESPONSE`` record.
    arguments: Decoded dictionary of input arguments passed to the tool.
    returned_scar_ids: Ordered, deduplicated tuple of returned scar ID strings.
    total_results: Reported or derived total result count for the query.
    response_missing: True when no paired response payload could be parsed.
  """

  transcript_path: str
  step_index: int
  arguments: Dict[str, Any]
  returned_scar_ids: Tuple[str, ...]
  total_results: int
  response_missing: bool = False

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this tool call record into a JSON-compatible dictionary.

    Returns:
      Dictionary containing transcript path, step index, arguments, returned
      scar IDs, total results, and response status.
    """
    return {
        "transcript_path": self.transcript_path,
        "step_index": self.step_index,
        "arguments": dict(self.arguments),
        "returned_scar_ids": list(self.returned_scar_ids),
        "total_results": self.total_results,
        "response_missing": self.response_missing,
    }


def _decode_maybe_json(value: Any) -> Any:
  """Decode a JSON-encoded string when possible, returning other values as-is."""
  if not isinstance(value, str):
    return value
  stripped = value.strip()
  if not stripped:
    return value
  try:
    return json.loads(stripped)
  except (ValueError, TypeError):
    return value


def _extract_scar_call_arguments(tool_call: Dict[str, Any]) -> Optional[Dict[str, Any]]:
  """Return decoded arguments if ``tool_call`` invokes ``workflow_query_scars``."""
  name = str(tool_call.get("name") or "").strip()
  raw_args = tool_call.get("args")
  if not isinstance(raw_args, dict):
    raw_args = {}

  if name == "call_mcp_tool":
    tool_name = _decode_maybe_json(raw_args.get("ToolName"))
    if tool_name != "workflow_query_scars":
      return None
    decoded_args = _decode_maybe_json(raw_args.get("Arguments"))
    return decoded_args if isinstance(decoded_args, dict) else {}

  if name == "workflow_query_scars" or name.endswith("__workflow_query_scars"):
    return {key: _decode_maybe_json(val) for key, val in raw_args.items()}

  return None


def _parse_response_payload(content: str) -> Optional[Dict[str, Any]]:
  """Parse a ``workflow_query_scars`` JSON response from inline or spilled text."""
  if not isinstance(content, str) or not content.strip():
    return None

  spilled_match = _SPILLED_OUTPUT_RE.search(content)
  if spilled_match:
    spilled_path = unquote(spilled_match.group(1))
    if not os.path.isfile(spilled_path):
      return None
    try:
      with open(spilled_path, "r", encoding="utf-8", errors="replace") as handle:
        raw_text = handle.read()
    except OSError:
      return None
  else:
    raw_text = content

  brace_index = raw_text.find("{")
  if brace_index < 0:
    return None

  decoder = json.JSONDecoder()
  try:
    payload, _ = decoder.raw_decode(raw_text, brace_index)
  except (ValueError, TypeError):
    return None
  return payload if isinstance(payload, dict) else None


def _extract_scar_ids_from_payload(payload: Dict[str, Any]) -> Tuple[Tuple[str, ...], int]:
  """Extract ordered unique scar IDs and total result count from a response dict."""
  seen = set()
  ordered_ids: List[str] = []
  for field in ("scars", "alreadyLoaded"):
    items = payload.get(field)
    if not isinstance(items, list):
      continue
    for item in items:
      if isinstance(item, dict):
        scar_id = str(item.get("id") or "").strip()
      elif isinstance(item, str):
        scar_id = item.strip()
      else:
        scar_id = ""
      if scar_id and scar_id not in seen:
        seen.add(scar_id)
        ordered_ids.append(scar_id)

  raw_total = payload.get("totalResults")
  if isinstance(raw_total, int) and not isinstance(raw_total, bool):
    total_results = raw_total
  else:
    total_results = len(ordered_ids)

  return tuple(ordered_ids), total_results


def discover_transcript_files(root_path: str) -> List[str]:
  """Discover ``transcript.jsonl`` files from a file path or directory tree.

  Args:
    root_path: Path to a single transcript file or a root directory to scan
      recursively. Supports ``~`` home directory expansion.

  Returns:
    Sorted list of absolute ``transcript.jsonl`` file paths.

  Raises:
    FileNotFoundError: If ``root_path`` does not exist on disk.
  """
  expanded = os.path.abspath(os.path.expanduser(root_path))
  if not os.path.exists(expanded):
    raise FileNotFoundError(f"Transcript path does not exist: {expanded}")
  if os.path.isfile(expanded):
    return [expanded]

  discovered: List[str] = []
  for dirpath, dirnames, filenames in os.walk(expanded):
    dirnames.sort()
    if "transcript.jsonl" in filenames:
      discovered.append(os.path.abspath(os.path.join(dirpath, "transcript.jsonl")))
  discovered.sort()
  return discovered


def _safe_step_index(value: Any) -> int:
  """Coerce a transcript ``step_index`` field to ``int``, defaulting to ``-1``."""
  if isinstance(value, bool) or value is None:
    return -1
  try:
    return int(value)
  except (ValueError, TypeError):
    return -1


def _normalize_scar_id_key(scar_id: str) -> str:
  """Normalize zero-padded numeric scar suffixes while preserving namespaces."""
  cleaned = scar_id.strip().upper()
  match = _SCAR_ID_PARTS_RE.match(cleaned)
  if not match:
    return cleaned
  return f"{match.group(1)}{int(match.group(2))}"


def _is_content_truncated(record: Dict[str, Any]) -> bool:
  """Return True when a transcript record marks its ``content`` field truncated."""
  truncated = record.get("truncated_fields")
  return isinstance(truncated, list) and "content" in truncated


def _load_full_transcript_generic_contents(transcript_path: str) -> Dict[int, str]:
  """Load ``step_index -> content`` for ``GENERIC`` records from sibling ``transcript_full.jsonl``."""
  full_path = os.path.join(os.path.dirname(transcript_path), "transcript_full.jsonl")
  if os.path.abspath(full_path) == os.path.abspath(transcript_path):
    return {}
  if not os.path.isfile(full_path):
    return {}

  contents: Dict[int, str] = {}
  try:
    with open(full_path, "r", encoding="utf-8", errors="replace") as handle:
      for raw_line in handle:
        stripped = raw_line.strip()
        if not stripped:
          continue
        try:
          record = json.loads(stripped)
        except (ValueError, TypeError):
          continue
        if not isinstance(record, dict) or record.get("type") != "GENERIC":
          continue
        step_idx = _safe_step_index(record.get("step_index"))
        if step_idx >= 0:
          contents[step_idx] = str(record.get("content") or "")
  except OSError:
    return {}

  return contents


def extract_scar_query_calls(transcript_path: str) -> Tuple[List[ScarQueryCall], int]:
  """Extract all ``workflow_query_scars`` calls from one ``transcript.jsonl`` file.

  Pairs ``PLANNER_RESPONSE`` ``tool_calls`` entries with subsequent ``GENERIC``
  response records in order, resolving inline JSON, spilled ``output.txt``
  files, and sibling ``transcript_full.jsonl`` entries for truncated responses
  while skipping malformed JSON lines safely.

  Args:
    transcript_path: Path to a ``transcript.jsonl`` file on disk.

  Returns:
    Tuple of ``(calls, malformed_line_count)`` where ``calls`` is a list of
    ``ScarQueryCall`` records in chronological order.
  """
  abs_path = os.path.abspath(os.path.expanduser(transcript_path))
  calls: List[ScarQueryCall] = []
  malformed_lines = 0
  pending_slots: Deque[Optional[Tuple[int, Dict[str, Any]]]] = deque()
  full_generic_contents: Optional[Dict[int, str]] = None

  def _flush_unmatched() -> None:
    while pending_slots:
      slot = pending_slots.popleft()
      if slot is not None:
        step_idx, arguments = slot
        calls.append(
            ScarQueryCall(
                transcript_path=abs_path,
                step_index=step_idx,
                arguments=arguments,
                returned_scar_ids=(),
                total_results=0,
                response_missing=True,
            )
        )

  with open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
    for raw_line in handle:
      stripped = raw_line.strip()
      if not stripped:
        continue
      try:
        record = json.loads(stripped)
      except (ValueError, TypeError):
        malformed_lines += 1
        continue
      if not isinstance(record, dict):
        malformed_lines += 1
        continue

      record_type = record.get("type")
      if record_type == "PLANNER_RESPONSE":
        _flush_unmatched()
        tool_calls = record.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
          step_idx = _safe_step_index(record.get("step_index"))
          for tool_call in tool_calls:
            if isinstance(tool_call, dict):
              extracted_args = _extract_scar_call_arguments(tool_call)
            else:
              extracted_args = None
            if extracted_args is not None:
              pending_slots.append((step_idx, extracted_args))
            else:
              pending_slots.append(None)
      elif record_type == "GENERIC" and pending_slots:
        slot = pending_slots.popleft()
        if slot is None:
          continue
        step_idx, arguments = slot
        payload = (
            None
            if _is_content_truncated(record)
            else _parse_response_payload(str(record.get("content") or ""))
        )
        if payload is None:
          if full_generic_contents is None:
            full_generic_contents = _load_full_transcript_generic_contents(abs_path)
          generic_step_idx = _safe_step_index(record.get("step_index"))
          full_content = full_generic_contents.get(generic_step_idx)
          if full_content is not None:
            payload = _parse_response_payload(full_content)
        if payload is None:
          calls.append(
              ScarQueryCall(
                  transcript_path=abs_path,
                  step_index=step_idx,
                  arguments=arguments,
                  returned_scar_ids=(),
                  total_results=0,
                  response_missing=True,
              )
          )
        else:
          scar_ids, total_results = _extract_scar_ids_from_payload(payload)
          calls.append(
              ScarQueryCall(
                  transcript_path=abs_path,
                  step_index=step_idx,
                  arguments=arguments,
                  returned_scar_ids=scar_ids,
                  total_results=total_results,
                  response_missing=False,
              )
          )

  _flush_unmatched()
  return calls, malformed_lines


@dataclass(frozen=True)
class CitationComparison:
  """Comparison between returned scar IDs and scar IDs cited in Markdown artifacts.

  Attributes:
    source_paths: Ordered tuple of compared Markdown file paths.
    cited_scar_ids: Sorted tuple of unique scar IDs cited across source files.
    returned_and_cited: Sorted tuple of scar IDs both returned and cited.
    returned_not_cited: Sorted tuple of scar IDs returned but not cited.
    cited_not_returned: Sorted tuple of scar IDs cited but never returned.
  """

  source_paths: Tuple[str, ...]
  cited_scar_ids: Tuple[str, ...]
  returned_and_cited: Tuple[str, ...]
  returned_not_cited: Tuple[str, ...]
  cited_not_returned: Tuple[str, ...]

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this citation comparison into a JSON-compatible dictionary.

    Returns:
      Dictionary containing source paths and sorted scar ID comparison lists.
    """
    return {
        "source_paths": list(self.source_paths),
        "cited_scar_ids": list(self.cited_scar_ids),
        "returned_and_cited": list(self.returned_and_cited),
        "returned_not_cited": list(self.returned_not_cited),
        "cited_not_returned": list(self.cited_not_returned),
    }


@dataclass(frozen=True)
class TranscriptAuditReport:
  """Aggregated ``workflow_query_scars`` audit report across scanned transcripts.

  Attributes:
    root_path: Expanded root path scanned for transcripts.
    transcripts_scanned: Number of ``transcript.jsonl`` files inspected.
    total_calls: Total extracted ``workflow_query_scars`` tool calls.
    hit_calls: Count of calls that returned at least one scar.
    zero_hit_calls: Count of calls with parsed responses returning zero scars.
    missing_response_calls: Count of calls whose paired response was unreadable.
    malformed_lines: Total malformed JSONL lines skipped across transcripts.
    hit_rate: Fraction of ``total_calls`` that returned at least one scar.
    zero_hit_rate: Fraction of ``total_calls`` that returned zero scars.
    zero_hit_queries: Tuple of ``ScarQueryCall`` objects that returned zero hits.
    query_word_count_distribution: Sorted dict mapping query word count to calls.
    top_returned_scars: Top ``(scar_id, count)`` pairs sorted by frequency.
    citation_comparison: Optional ``CitationComparison`` against plan/review docs.
  """

  root_path: str
  transcripts_scanned: int
  total_calls: int
  hit_calls: int
  zero_hit_calls: int
  missing_response_calls: int
  malformed_lines: int
  hit_rate: float
  zero_hit_rate: float
  zero_hit_queries: Tuple[ScarQueryCall, ...]
  query_word_count_distribution: Dict[int, int]
  top_returned_scars: Tuple[Tuple[str, int], ...]
  citation_comparison: Optional[CitationComparison] = None

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this audit report into a JSON-compatible dictionary.

    Returns:
      Dictionary containing all summary counts, rates, distributions, zero-hit
      queries, top returned scars, and optional citation comparison.
    """
    return {
        "root_path": self.root_path,
        "transcripts_scanned": self.transcripts_scanned,
        "total_calls": self.total_calls,
        "hit_calls": self.hit_calls,
        "zero_hit_calls": self.zero_hit_calls,
        "missing_response_calls": self.missing_response_calls,
        "malformed_lines": self.malformed_lines,
        "hit_rate": round(self.hit_rate, 4),
        "zero_hit_rate": round(self.zero_hit_rate, 4),
        "zero_hit_queries": [call.to_dict() for call in self.zero_hit_queries],
        "query_word_count_distribution": {
            str(k): v for k, v in self.query_word_count_distribution.items()
        },
        "top_returned_scars": [
            {"id": scar_id, "count": count}
            for scar_id, count in self.top_returned_scars
        ],
        "citation_comparison": (
            self.citation_comparison.to_dict()
            if self.citation_comparison is not None
            else None
        ),
    }


def _count_query_words(arguments: Dict[str, Any]) -> int:
  """Count whitespace-separated words in the ``query`` argument."""
  raw_query = arguments.get("query")
  if not isinstance(raw_query, str):
    return 0
  return len(raw_query.split())


def extract_cited_scar_ids(markdown_path: str) -> Tuple[str, ...]:
  """Extract unique scar IDs cited outside fenced code blocks in a Markdown file.

  Args:
    markdown_path: Path to a Markdown file such as ``20_plan.md`` or
      ``40_critic_review.md``.

  Returns:
    Sorted tuple of unique scar ID strings found in the file.

  Raises:
    FileNotFoundError: If ``markdown_path`` does not exist on disk.
  """
  expanded = os.path.abspath(os.path.expanduser(markdown_path))
  if not os.path.isfile(expanded):
    raise FileNotFoundError(f"Markdown file does not exist: {expanded}")

  cited = set()
  fence_char: Optional[str] = None
  fence_len = 0

  with open(expanded, "r", encoding="utf-8", errors="replace") as handle:
    for line in handle:
      fence_match = _FENCE_RE.match(line)
      if fence_match:
        marker = fence_match.group(1)
        if fence_char is None:
          fence_char = marker[0]
          fence_len = len(marker)
          continue
        if marker[0] == fence_char and len(marker) >= fence_len:
          fence_char = None
          fence_len = 0
          continue
      if fence_char is not None:
        continue
      for match in _SCAR_ID_RE.findall(line):
        cited.add(match)

  return tuple(sorted(cited))


def compare_scar_citations(
    returned_scar_ids: Iterable[str],
    source_paths: Sequence[str],
) -> CitationComparison:
  """Compare returned scar IDs against scar IDs cited in one or more Markdown files.

  Args:
    returned_scar_ids: Iterable of scar IDs returned by ``workflow_query_scars``.
    source_paths: Sequence of Markdown file paths to scan for scar citations.

  Returns:
    ``CitationComparison`` summarizing overlap and discrepancies.

  Raises:
    FileNotFoundError: If any path in ``source_paths`` does not exist.
  """
  returned_set = {str(s).strip() for s in returned_scar_ids if str(s).strip()}
  normalized_paths: List[str] = []
  cited_set = set()
  for path in source_paths:
    expanded = os.path.abspath(os.path.expanduser(path))
    normalized_paths.append(expanded)
    cited_set.update(extract_cited_scar_ids(expanded))

  returned_keys = {_normalize_scar_id_key(s) for s in returned_set}
  cited_keys = {_normalize_scar_id_key(s) for s in cited_set}

  return CitationComparison(
      source_paths=tuple(normalized_paths),
      cited_scar_ids=tuple(sorted(cited_set)),
      returned_and_cited=tuple(
          sorted(s for s in returned_set if _normalize_scar_id_key(s) in cited_keys)
      ),
      returned_not_cited=tuple(
          sorted(s for s in returned_set if _normalize_scar_id_key(s) not in cited_keys)
      ),
      cited_not_returned=tuple(
          sorted(s for s in cited_set if _normalize_scar_id_key(s) not in returned_keys)
      ),
  )


def audit_transcripts(
    root_path: str,
    plan_path: Optional[str] = None,
    review_path: Optional[str] = None,
    top_n: int = 10,
) -> TranscriptAuditReport:
  """Scan transcripts under ``root_path`` and aggregate ``workflow_query_scars`` metrics.

  Args:
    root_path: Path to a single ``transcript.jsonl`` file or directory tree.
    plan_path: Optional path to ``20_plan.md`` for citation comparison.
    review_path: Optional path to ``40_critic_review.md`` for citation comparison.
    top_n: Maximum number of top returned scar IDs to include.

  Returns:
    ``TranscriptAuditReport`` containing aggregated counts, rates, distributions,
    zero-hit queries, top returned scar IDs, and optional citation comparison.

  Raises:
    FileNotFoundError: If ``root_path``, ``plan_path``, or ``review_path`` does
      not exist.
    ValueError: If ``top_n`` is less than 1.
  """
  if top_n < 1:
    raise ValueError(f"top_n must be at least 1, got {top_n}.")

  expanded_root = os.path.abspath(os.path.expanduser(root_path))
  transcript_files = discover_transcript_files(expanded_root)

  all_calls: List[ScarQueryCall] = []
  malformed_lines = 0
  for transcript_file in transcript_files:
    calls, malformed = extract_scar_query_calls(transcript_file)
    all_calls.extend(calls)
    malformed_lines += malformed

  hit_calls = 0
  zero_hit_queries: List[ScarQueryCall] = []
  missing_response_calls = 0
  word_counts: Counter = Counter()
  scar_counts: Counter = Counter()

  for call in all_calls:
    word_counts[_count_query_words(call.arguments)] += 1
    if call.response_missing:
      missing_response_calls += 1
    elif call.total_results > 0 or call.returned_scar_ids:
      hit_calls += 1
      for scar_id in call.returned_scar_ids:
        scar_counts[scar_id] += 1
    else:
      zero_hit_queries.append(call)

  total_calls = len(all_calls)
  zero_hit_count = len(zero_hit_queries)
  hit_rate = (hit_calls / total_calls) if total_calls else 0.0
  zero_hit_rate = (zero_hit_count / total_calls) if total_calls else 0.0

  sorted_word_dist = {k: word_counts[k] for k in sorted(word_counts)}
  ranked_scars = sorted(scar_counts.items(), key=lambda pair: (-pair[1], pair[0]))
  top_returned = tuple(ranked_scars[:top_n])

  citation_sources = [p for p in (plan_path, review_path) if p]
  citation_comparison = (
      compare_scar_citations(scar_counts.keys(), citation_sources)
      if citation_sources
      else None
  )

  return TranscriptAuditReport(
      root_path=expanded_root,
      transcripts_scanned=len(transcript_files),
      total_calls=total_calls,
      hit_calls=hit_calls,
      zero_hit_calls=zero_hit_count,
      missing_response_calls=missing_response_calls,
      malformed_lines=malformed_lines,
      hit_rate=hit_rate,
      zero_hit_rate=zero_hit_rate,
      zero_hit_queries=tuple(zero_hit_queries),
      query_word_count_distribution=sorted_word_dist,
      top_returned_scars=top_returned,
      citation_comparison=citation_comparison,
  )


def format_audit_report(report: TranscriptAuditReport) -> str:
  """Render a ``TranscriptAuditReport`` as a concise human-readable text summary.

  Args:
    report: Aggregated ``TranscriptAuditReport`` instance.

  Returns:
    Formatted multiline text report.
  """
  lines: List[str] = [
      "Transcript Scar Query Audit Summary",
      f"Root path: {report.root_path}",
      f"Transcripts scanned: {report.transcripts_scanned}",
      f"Total workflow_query_scars calls: {report.total_calls}",
      f"Hit calls: {report.hit_calls} ({report.hit_rate * 100:.1f}%)",
      f"Zero-hit calls: {report.zero_hit_calls} ({report.zero_hit_rate * 100:.1f}%)",
  ]
  if report.missing_response_calls:
    lines.append(f"Calls missing response payload: {report.missing_response_calls}")
  if report.malformed_lines:
    lines.append(f"Malformed JSONL lines skipped: {report.malformed_lines}")

  lines.append("")
  lines.append("Query word count distribution:")
  if report.query_word_count_distribution:
    for word_count, call_count in report.query_word_count_distribution.items():
      label = "word" if word_count == 1 else "words"
      lines.append(f"  {word_count} {label}: {call_count}")
  else:
    lines.append("  (none)")

  lines.append("")
  lines.append("Top returned scar IDs:")
  if report.top_returned_scars:
    for scar_id, count in report.top_returned_scars:
      lines.append(f"  {scar_id}: {count}")
  else:
    lines.append("  (none)")

  lines.append("")
  lines.append("Zero-hit queries:")
  if report.zero_hit_queries:
    for call in report.zero_hit_queries:
      args_json = json.dumps(call.arguments, sort_keys=True)
      lines.append(f"  - [{call.transcript_path} step {call.step_index}] {args_json}")
  else:
    lines.append("  (none)")

  if report.citation_comparison is not None:
    comp = report.citation_comparison
    lines.append("")
    lines.append("Citation comparison:")
    lines.append(f"  Sources: {', '.join(comp.source_paths)}")
    lines.append(
        "  Returned and cited: "
        + (", ".join(comp.returned_and_cited) or "(none)")
    )
    lines.append(
        "  Returned but not cited: "
        + (", ".join(comp.returned_not_cited) or "(none)")
    )
    lines.append(
        "  Cited but not returned: "
        + (", ".join(comp.cited_not_returned) or "(none)")
    )

  return "\n".join(lines) + "\n"


class AuditTranscriptsScript(BaseScript):
  """BaseScript CLI entrypoint for auditing ``agy`` transcripts (GH-365)."""

  def __init__(self) -> None:
    """Initialize CLI script state with default parsed argument namespace."""
    super().__init__()
    self.parsed_args: Any = None

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parse CLI arguments using ``ScriptArgumentParser``.

    Args:
      args: Optional list of CLI argument strings.
    """
    parser = ScriptArgumentParser(
        prog="audit_transcripts.py",
        description=(
            "Audit raw agy transcript.jsonl files for workflow_query_scars "
            "hit rates, zero-hit queries, word counts, and top returned scars."
        ),
    )
    parser.add_argument(
        "--path",
        default=DEFAULT_BRAIN_DIR,
        help=(
            "Transcript file or root directory to scan recursively "
            f"(default: {DEFAULT_BRAIN_DIR})."
        ),
    )
    parser.add_argument(
        "--top",
        type=int,
        default=10,
        help="Maximum number of top returned scar IDs to display (default: 10).",
    )
    parser.add_argument(
        "--plan",
        default=None,
        help="Optional path to .workflow/state/20_plan.md for citation comparison.",
    )
    parser.add_argument(
        "--review",
        default=None,
        help=(
            "Optional path to .workflow/state/40_critic_review.md for citation "
            "comparison."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON report instead of human-readable text.",
    )
    self.parsed_args = parser.parse_args(args)

  def run(self) -> int:
    """Execute the transcript audit and write the formatted report to stdout.

    Returns:
      Process exit code ``0`` on success.
    """
    report = audit_transcripts(
        root_path=self.parsed_args.path,
        plan_path=self.parsed_args.plan,
        review_path=self.parsed_args.review,
        top_n=self.parsed_args.top,
    )
    if self.parsed_args.json:
      self.stdout.write(json.dumps(report.to_dict(), indent=2) + "\n")
    else:
      self.stdout.write(format_audit_report(report))
    return 0

"""Per-query scar relevance normalization, extraction, privacy preview, and maintainer aggregation (GH-520).

Provides pure value objects and functions to separate non-empty FTS5 keyword
queries from filter-only scans, reconcile explicit stage-report ratings with
passive transcript citations, build privacy-scrubbed Target 90 GitHub feedback
comments, parse external tracking comments safely as passive data, and flag
noisy happy-path keywords for maintainer pruning.
"""

from dataclasses import dataclass
import json
import os
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from lib.scars.sanitizer import (
    PrivacySanitizer,
    WorkspaceIdentifierContext,
    collect_workspace_identifiers,
    extract_manifest_package_names,
    is_bundled_export_scar_id,
)

RELEVANCE_COMMENT_SCHEMA_VERSION = 1
RELEVANCE_COMMENT_TAG = "makeflow-scar-relevance-v1"
RELEVANCE_TRACKING_ISSUE_TITLE = "[TELEMETRY] Scar Keyword Relevance Feedback"
RELEVANCE_TRACKING_ISSUE_LABEL = "scar-telemetry"
MAX_RELEVANCE_DELTA_PER_ENTRY = 1000
MAX_RELEVANCE_ENTRIES_PER_COMMENT = 500

_FTS_TOKEN_RE = re.compile(r"[a-zA-Z0-9_\-]+")
_SCAR_ID_TOKEN_RE = re.compile(
    r"\Ascar-(?:(?:local|user|custom)-(?:[a-z0-9]+-)*|pack-(?:[a-z0-9]+-)+|(?:(?:lang|fw)-[a-z0-9]+-)?[a-z0-9]+-)\d+\Z",
    re.IGNORECASE,
)
_SAFE_QUERY_TERM_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
_STOP_WORDS = frozenset({
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "that",
    "the",
    "this",
    "to",
    "with",
})


@dataclass(frozen=True)
class ScarRelevanceRating:
  """Immutable explicit relevance rating for one ``(query, scar_id)`` pair.

  Attributes:
    query: Original non-empty search query string supplied by the agent.
    scar_id: Canonical uppercase scar identifier string.
    relevant: True when the returned scar was useful for the query, False when
      irrelevant.
    source: Origin label (for example ``"explicit"``).
  """

  query: str
  scar_id: str
  relevant: bool
  source: str = "explicit"


@dataclass(frozen=True)
class QueryRelevanceDelta:
  """Immutable counter delta for one ``(query_term, scar_id)`` pair.

  Attributes:
    query_term: Normalized lowercase FTS5 search term.
    scar_id: Canonical uppercase bundled ``SCAR-*`` identifier.
    relevant_delta: Non-negative integer count of relevant observations.
    irrelevant_delta: Non-negative integer count of irrelevant observations.
  """

  query_term: str
  scar_id: str
  relevant_delta: int
  irrelevant_delta: int

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this delta into a canonical JSON-safe dictionary.

    Returns:
      Dictionary containing ``query_term``, ``scar_id``, ``relevant_delta``,
      and ``irrelevant_delta``.
    """
    return {
        "query_term": self.query_term,
        "scar_id": self.scar_id,
        "relevant_delta": self.relevant_delta,
        "irrelevant_delta": self.irrelevant_delta,
    }


def normalize_query_terms(query: Optional[str]) -> Tuple[str, ...]:
  """Normalize an FTS5 search query string into sorted unique lowercase terms.

  Extracts FTS5 tokens matching ``[a-zA-Z0-9_-]+``, strips leading and trailing
  punctuation dashes/underscores, and omits scar ID lookups (``SCAR-*``),
  single-character tokens, pure numeric tokens, and common English stop words.

  Args:
    query: Optional search query string passed to ``workflow_query_scars``.

  Returns:
    Sorted tuple of deduplicated normalized lowercase query terms.
  """
  if not isinstance(query, str) or not query.strip():
    return ()
  terms = set()
  for raw_tok in _FTS_TOKEN_RE.findall(query):
    cleaned = raw_tok.strip("_-").lower()
    if len(cleaned) < 2:
      continue
    if cleaned.isdigit():
      continue
    if cleaned in _STOP_WORDS:
      continue
    if _SCAR_ID_TOKEN_RE.fullmatch(cleaned):
      continue
    if not _SAFE_QUERY_TERM_RE.fullmatch(cleaned):
      continue
    terms.add(cleaned)
  return tuple(sorted(terms))


def is_filter_only_query(query: Optional[str]) -> bool:
  """Return True when ``query`` is empty or contains no keyword search terms.

  Filter-only scans (empty ``query``) and direct ``SCAR-*`` ID lookups are
  excluded from keyword relevance scoring so broad language or phase filters do
  not penalize returned scars.

  Args:
    query: Optional search query string passed to ``workflow_query_scars``.

  Returns:
    True when no normalized keyword search terms exist in ``query``.
  """
  return len(normalize_query_terms(query)) == 0


def validate_scar_relevance_entries(
    raw: Any,
    field_name: str = "scar_relevance",
) -> Tuple[Optional[List[Dict[str, Any]]], List[str]]:
  """Validate optional ``scar_relevance`` rating entries on stage reports.

  Args:
    raw: Candidate ``scar_relevance`` value from a stage report payload.
    field_name: Logical parent field name used in diagnostic error messages.

  Returns:
    Tuple ``(normalized_entries, errors)``. When ``raw`` is ``None``, returns
    ``(None, [])``. When invalid, returns ``(None, errors)``.
  """
  if raw is None:
    return None, []
  if not isinstance(raw, list):
    return None, [f"Field '{field_name}' must be a list of rating objects when provided."]

  errors: List[str] = []
  normalized: List[Dict[str, Any]] = []
  for idx, item in enumerate(raw):
    if not isinstance(item, dict):
      errors.append(f"Field '{field_name}[{idx}]' must be an object.")
      continue
    raw_query = item.get("query")
    raw_scar_id = item.get("scar_id")
    raw_relevant = item.get("relevant")

    ok = True
    if not isinstance(raw_query, str) or not raw_query.strip():
      errors.append(
          f"Field '{field_name}[{idx}].query' must be a non-empty string."
      )
      ok = False
    if not isinstance(raw_scar_id, str) or not raw_scar_id.strip():
      errors.append(
          f"Field '{field_name}[{idx}].scar_id' must be a non-empty string."
      )
      ok = False
    if not isinstance(raw_relevant, bool):
      errors.append(
          f"Field '{field_name}[{idx}].relevant' must be a boolean."
      )
      ok = False

    if ok:
      normalized.append({
          "query": raw_query.strip(),
          "scar_id": raw_scar_id.strip().upper(),
          "relevant": raw_relevant,
      })

  if errors:
    return None, errors
  return normalized, []


_PRE_CRITIC_REPORT_FILENAMES: Tuple[str, ...] = (
    "15_archaeology_receipt.json",
    "30_tdd_report.json",
)
_PROMOTED_CRITIC_REPORT_FILENAME = "40_critic_review.json"
_CRITIC_ROUND_JSON_RE = re.compile(r"^40_critic_review_round([1-9][0-9]*)\.json$")
_SCAR_NUMERIC_SUFFIX_RE = re.compile(r"^(SCAR-(?:(?:LANG-[A-Z0-9]+|LOCAL|USER|CUSTOM)-)?[A-Z0-9]+-)(\d+)$")


def _normalize_scar_match_key(scar_id: str) -> str:
  """Normalize zero-padded numeric scar suffixes while preserving namespaces."""
  cleaned = str(scar_id or "").strip().upper()
  match = _SCAR_NUMERIC_SUFFIX_RE.match(cleaned)
  if not match:
    return cleaned
  return f"{match.group(1)}{int(match.group(2))}"


def extract_explicit_relevance_from_state(
    state_dir: str,
) -> List[ScarRelevanceRating]:
  """Extract validated explicit ``scar_relevance`` ratings from stage reports.

  Inspects ``15_archaeology_receipt.json``, ``30_tdd_report.json``,
  ``40_critic_review.json``, and ``40_critic_review_round<N>.json`` inside
  ``state_dir`` read-only.

  Args:
    state_dir: Path to ``.workflow/state`` directory.

  Returns:
    Ordered list of ``ScarRelevanceRating`` objects extracted from valid stage
    reports.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return []

  candidate_files: List[str] = []
  for name in _PRE_CRITIC_REPORT_FILENAMES:
    path = os.path.join(state_dir, name)
    if os.path.isfile(path):
      candidate_files.append(path)

  round_matches: List[Tuple[int, str]] = []
  for fname in os.listdir(state_dir):
    match = _CRITIC_ROUND_JSON_RE.match(fname)
    if match:
      round_matches.append((int(match.group(1)), fname))
  for _, fname in sorted(round_matches, key=lambda item: item[0]):
    candidate_files.append(os.path.join(state_dir, fname))

  promoted_path = os.path.join(state_dir, _PROMOTED_CRITIC_REPORT_FILENAME)
  if os.path.isfile(promoted_path):
    candidate_files.append(promoted_path)

  ratings: List[ScarRelevanceRating] = []
  for file_path in candidate_files:
    try:
      with open(file_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    except (OSError, UnicodeDecodeError, ValueError, TypeError):
      continue
    if not isinstance(data, dict):
      continue
    raw_entries = data.get("scar_relevance")
    if not isinstance(raw_entries, list):
      continue
    normalized, errors = validate_scar_relevance_entries(raw_entries)
    if errors or not normalized:
      continue
    for entry in normalized:
      ratings.append(
          ScarRelevanceRating(
              query=entry["query"],
              scar_id=entry["scar_id"],
              relevant=entry["relevant"],
              source=os.path.basename(file_path),
          )
      )
  return ratings


def extract_passive_query_relevance(
    calls: Sequence[Any],
    cited_scar_ids: Iterable[str],
) -> List[QueryRelevanceDelta]:
  """Derive passive ``(query_term, scar_id)`` deltas from non-empty FTS5 calls.

  Separates non-empty FTS5 keyword queries from filter-only scans so broad
  language or phase filters never penalize returned scars. Restricts output to
  bundled ``SCAR-*`` identifiers (excluding ``SCAR-LOCAL-*``, ``SCAR-USER-*``,
  and ``SCAR-CUSTOM-*``) and deduplicates each ``(query_term, scar_id)`` pair
  once per session.

  Args:
    calls: Sequence of ``ScarQueryCall`` records (or mappings with
      ``arguments``, ``returned_scar_ids``, and ``response_missing``).
    cited_scar_ids: Iterable of scar IDs cited in session artifacts.

  Returns:
    Sorted list of ``QueryRelevanceDelta`` objects.
  """
  cited_keys = {
      _normalize_scar_match_key(str(sid))
      for sid in cited_scar_ids
      if isinstance(sid, str) and sid.strip()
  }

  seen_pairs: Dict[Tuple[str, str], bool] = {}
  for call in calls:
    if isinstance(call, dict):
      response_missing = bool(call.get("response_missing", False))
      arguments = call.get("arguments") or {}
      returned_ids = call.get("returned_scar_ids") or ()
    else:
      response_missing = bool(getattr(call, "response_missing", False))
      arguments = getattr(call, "arguments", None) or {}
      returned_ids = getattr(call, "returned_scar_ids", None) or ()

    if response_missing or not isinstance(arguments, dict):
      continue
    raw_query = arguments.get("query")
    if is_filter_only_query(raw_query):
      continue
    terms = normalize_query_terms(raw_query)
    if not terms:
      continue

    for raw_sid in returned_ids:
      sid = str(raw_sid or "").strip().upper()
      if not is_bundled_export_scar_id(sid):
        continue
      is_cited = _normalize_scar_match_key(sid) in cited_keys
      for term in terms:
        key = (term, sid)
        if key not in seen_pairs or is_cited:
          seen_pairs[key] = is_cited

  deltas: List[QueryRelevanceDelta] = []
  for (term, sid) in sorted(seen_pairs.keys()):
    is_rel = seen_pairs[(term, sid)]
    deltas.append(
        QueryRelevanceDelta(
            query_term=term,
            scar_id=sid,
            relevant_delta=1 if is_rel else 0,
            irrelevant_delta=0 if is_rel else 1,
        )
    )
  return deltas


def reconcile_session_query_relevance(
    explicit_ratings: Sequence[ScarRelevanceRating],
    passive_deltas: Sequence[QueryRelevanceDelta],
) -> Tuple[QueryRelevanceDelta, ...]:
  """Reconcile explicit stage-report ratings with passive transcript deltas.

  Explicit ratings take precedence over passive citation inference for the same
  ``(normalized_query_term, scar_id)`` pair so agent judgment is never double
  counted or contradicted. Private ``SCAR-LOCAL-*``, ``SCAR-USER-*``, and
  ``SCAR-CUSTOM-*`` IDs are always excluded.

  Args:
    explicit_ratings: Sequence of ``ScarRelevanceRating`` objects.
    passive_deltas: Sequence of passive ``QueryRelevanceDelta`` objects.

  Returns:
    Sorted tuple of reconciled ``QueryRelevanceDelta`` objects.
  """
  merged: Dict[Tuple[str, str], Tuple[int, int]] = {}

  for delta in passive_deltas:
    sid = str(delta.scar_id or "").strip().upper()
    if not is_bundled_export_scar_id(sid):
      continue
    for term in normalize_query_terms(delta.query_term):
      rel = max(0, int(delta.relevant_delta))
      irrel = max(0, int(delta.irrelevant_delta))
      if rel == 0 and irrel == 0:
        continue
      merged[(term, sid)] = (rel, irrel)

  # Explicit ratings supersede passive inference for matching (term, scar_id)
  for rating in explicit_ratings:
    sid = str(rating.scar_id or "").strip().upper()
    if not is_bundled_export_scar_id(sid):
      continue
    if is_filter_only_query(rating.query):
      continue
    for term in normalize_query_terms(rating.query):
      merged[(term, sid)] = (1, 0) if rating.relevant else (0, 1)

  return tuple(
      QueryRelevanceDelta(
          query_term=term,
          scar_id=sid,
          relevant_delta=rel,
          irrelevant_delta=irrel,
      )
      for (term, sid), (rel, irrel) in sorted(merged.items())
  )


@dataclass(frozen=True)
class SanitizedRelevancePreview:
  """Immutable output of privacy-scrubbing session relevance deltas for Target 90.

  Attributes:
    deltas: Sorted tuple of sanitized ``QueryRelevanceDelta`` entries ready for
      preview or approved posting.
    dropped_terms: Sorted tuple of operator-excluded query terms.
    redacted_terms: Sorted tuple of query terms dropped automatically because
      they matched private workspace, user, path, token, or unsafe patterns.
    comment_markdown: Compact machine-parseable GitHub comment body.
    preview_text: Human-readable privacy airlock preview text.
    makeflow_version: Sanitized Makeflow version string included in payload.
  """

  deltas: Tuple[QueryRelevanceDelta, ...]
  dropped_terms: Tuple[str, ...]
  redacted_terms: Tuple[str, ...]
  comment_markdown: str
  preview_text: str
  makeflow_version: str


def _coerce_delta(item: Any) -> Optional[QueryRelevanceDelta]:
  """Coerce a ``QueryRelevanceDelta`` or mapping into a validated delta object."""
  if isinstance(item, QueryRelevanceDelta):
    return item
  if not isinstance(item, Mapping):
    return None
  term = str(item.get("query_term") or "").strip().lower()
  sid = str(item.get("scar_id") or "").strip().upper()
  rel = item.get("relevant_delta", item.get("relevant_count", 0))
  irrel = item.get("irrelevant_delta", item.get("irrelevant_count", 0))
  if (
      not term
      or not sid
      or isinstance(rel, bool)
      or not isinstance(rel, int)
      or rel < 0
      or isinstance(irrel, bool)
      or not isinstance(irrel, int)
      or irrel < 0
  ):
    return None
  if rel == 0 and irrel == 0:
    return None
  return QueryRelevanceDelta(
      query_term=term,
      scar_id=sid,
      relevant_delta=rel,
      irrelevant_delta=irrel,
  )


def match_tracking_issue_number(
    issues: Sequence[Mapping[str, Any]],
) -> Optional[int]:
  """Select the open keyword-relevance tracking issue number from ``gh issue list`` JSON.

  Args:
    issues: Sequence of GitHub issue dictionaries containing ``number``,
      ``title``, and optional ``labels``.

  Returns:
    Positive integer issue number when a matching tracking issue is found, or
    ``None``.
  """
  title_exact = RELEVANCE_TRACKING_ISSUE_TITLE.strip().lower()
  label_target = RELEVANCE_TRACKING_ISSUE_LABEL.strip().lower()
  fallback_match: Optional[int] = None

  for item in issues:
    if not isinstance(item, Mapping):
      continue
    num = item.get("number")
    if isinstance(num, bool) or not isinstance(num, int) or num < 1:
      continue
    title = str(item.get("title") or "").strip().lower()
    if title == title_exact:
      return num
    raw_labels = item.get("labels")
    label_names = set()
    if isinstance(raw_labels, list):
      for lbl in raw_labels:
        if isinstance(lbl, Mapping):
          name = str(lbl.get("name") or "").strip().lower()
          if name:
            label_names.add(name)
        elif isinstance(lbl, str) and lbl.strip():
          label_names.add(lbl.strip().lower())
    if label_target in label_names or "scar keyword relevance feedback" in title:
      if fallback_match is None:
        fallback_match = num
  return fallback_match


def _collect_relevance_workspace_context(
    workspace_dir: Optional[str],
    env: Optional[Dict[str, str]],
) -> WorkspaceIdentifierContext:
  """Collect workspace identifiers without spawning ``git`` outside Git repos."""
  if (
      workspace_dir
      and isinstance(workspace_dir, str)
      and workspace_dir.strip()
      and os.path.exists(
          os.path.join(os.path.normpath(os.path.abspath(workspace_dir.strip())), ".git")
      )
  ):
    return collect_workspace_identifiers(workspace_dir=workspace_dir, env=env)

  base_ctx = collect_workspace_identifiers(workspace_dir=None, env=env)
  if not workspace_dir or not isinstance(workspace_dir, str) or not workspace_dir.strip():
    return base_ctx
  norm_ws = os.path.normpath(os.path.abspath(workspace_dir.strip()))
  base = os.path.basename(norm_ws)
  ws_names = (base,) if base and len(base) >= 3 else ()
  pkg_names = tuple(
      p for p in extract_manifest_package_names(norm_ws) if p and len(p) >= 3
  )
  return WorkspaceIdentifierContext(
      workspace_names=ws_names,
      remote_slugs=(),
      usernames=base_ctx.usernames,
      package_names=pkg_names,
  )


def sanitize_session_relevance_deltas(
    deltas: Sequence[Any],
    *,
    workspace_dir: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    drop_terms: Sequence[str] = (),
    makeflow_version: str = "unknown",
    repo: str = "hedges333/makeflow-skill",
    issue_number: Optional[int] = None,
) -> SanitizedRelevancePreview:
  """Scrub workspace-sensitive terms, apply ``drop_terms``, and format a preview.

  Every ``query_term`` is checked through ``PrivacySanitizer`` using workspace,
  git remote, manifest package, and environment username context. Any term
  triggering a redaction or failing the strict ASCII term allowlist is dropped
  automatically so proprietary identifiers never leave the local machine.

  Args:
    deltas: Sequence of ``QueryRelevanceDelta`` objects or dictionaries.
    workspace_dir: Optional project root used to detect local workspace names.
    env: Optional environment dictionary override for ``$USER`` detection.
    drop_terms: Optional sequence of operator-excluded query terms.
    makeflow_version: Installed Makeflow version string.
    repo: Destination GitHub ``owner/repo`` slug for preview rendering.
    issue_number: Optional explicit tracking issue number for preview display.

  Returns:
    Frozen ``SanitizedRelevancePreview`` containing sanitized deltas, dropped
    and redacted term lists, compact comment Markdown, and human preview text.
  """
  ws_ctx = _collect_relevance_workspace_context(workspace_dir, env)
  sanitizer = PrivacySanitizer(workspace_context=ws_ctx)
  drop_set = {
      str(t or "").strip().lower()
      for t in drop_terms
      if isinstance(t, str) and t.strip()
  }

  clean_version = str(makeflow_version or "unknown").strip()
  if not re.fullmatch(r"[A-Za-z0-9._+-]{1,32}", clean_version):
    clean_version = "unknown"

  kept_map: Dict[Tuple[str, str], Tuple[int, int]] = {}
  dropped_terms_set = set()
  redacted_terms_set = set()

  for raw_item in deltas:
    delta = _coerce_delta(raw_item)
    if delta is None:
      continue
    if not is_bundled_export_scar_id(delta.scar_id):
      continue
    term = delta.query_term.strip().lower()
    if term in drop_set:
      dropped_terms_set.add(term)
      continue
    scrubbed = sanitizer.scrub_text(term, field="query_term")
    if (
        scrubbed.redaction_count > 0
        or scrubbed.sanitized_text != term
        or not _SAFE_QUERY_TERM_RE.fullmatch(term)
    ):
      redacted_terms_set.add(term)
      continue
    prev_rel, prev_irrel = kept_map.get((term, delta.scar_id), (0, 0))
    kept_map[(term, delta.scar_id)] = (
        min(MAX_RELEVANCE_DELTA_PER_ENTRY, prev_rel + delta.relevant_delta),
        min(MAX_RELEVANCE_DELTA_PER_ENTRY, prev_irrel + delta.irrelevant_delta),
    )

  kept_deltas = tuple(
      QueryRelevanceDelta(
          query_term=term,
          scar_id=sid,
          relevant_delta=rel,
          irrelevant_delta=irrel,
      )
      for (term, sid), (rel, irrel) in sorted(kept_map.items())
  )

  wire_payload = {
      "schema": RELEVANCE_COMMENT_TAG,
      "schemaVersion": RELEVANCE_COMMENT_SCHEMA_VERSION,
      "makeflow_version": clean_version,
      "deltas": [
          [d.query_term, d.scar_id, d.relevant_delta, d.irrelevant_delta]
          for d in kept_deltas
      ],
  }
  compact_json = json.dumps(
      wire_payload,
      separators=(",", ":"),
      allow_nan=False,
  )

  comment_lines = [
      "### Scar Keyword Relevance Deltas",
      "",
      f"- **Makeflow Version**: `{clean_version}`",
      f"- **Entries**: `{len(kept_deltas)}`",
      "",
      "| Query Term | Scar ID | +Relevant | -Irrelevant |",
      "| :--- | :--- | ---: | ---: |",
  ]
  if kept_deltas:
    for d in kept_deltas:
      comment_lines.append(
          f"| `{d.query_term}` | `{d.scar_id}` | +{d.relevant_delta} | -{d.irrelevant_delta} |"
      )
  else:
    comment_lines.append("| (none) | - | 0 | 0 |")
  comment_lines.extend([
      "",
      f"<!-- {RELEVANCE_COMMENT_TAG} -->",
      "```json",
      compact_json,
      "```",
  ])
  comment_md = "\n".join(comment_lines) + "\n"

  issue_label = f"#{issue_number}" if issue_number is not None else "auto-discover"
  preview_lines = [
      "=== Upstream Privacy Airlock Preview (upstream-feedback:relevance) ===",
      f"Target Repository: {repo}",
      f"Tracking Issue: {issue_label}",
      f"Included Deltas: {len(kept_deltas)}",
      f"Auto-Redacted Terms Dropped: {', '.join(sorted(redacted_terms_set)) or 'none'}",
      f"Operator-Dropped Terms (--drop-term): {', '.join(sorted(dropped_terms_set)) or 'none'}",
      "--- Exact Sanitized Comment Body ---",
      comment_md.rstrip(),
      "------------------------------------",
      "Pass --drop-term <term> to remove any sensitive term, then re-run with --approved to post.",
  ]
  preview_text = "\n".join(preview_lines) + "\n"

  return SanitizedRelevancePreview(
      deltas=kept_deltas,
      dropped_terms=tuple(sorted(dropped_terms_set)),
      redacted_terms=tuple(sorted(redacted_terms_set)),
      comment_markdown=comment_md,
      preview_text=preview_text,
      makeflow_version=clean_version,
  )


@dataclass(frozen=True)
class NoisyKeywordCandidate:
  """Immutable maintainer report row for a noisy ``(query_term, scar_id)`` pair.

  Attributes:
    query_term: Normalized lowercase FTS5 query term.
    scar_id: Canonical uppercase bundled ``SCAR-*`` identifier.
    relevant_count: Aggregated relevant observations (``0`` for noisy candidates).
    irrelevant_count: Aggregated irrelevant observations.
    source_file: Matching scar JSON source file path when located, else ``""``.
    in_keywords: True when ``query_term`` matches the scar's current ``keywords``.
    current_keywords: Tuple of current ``keywords`` strings from the scar JSON.
  """

  query_term: str
  scar_id: str
  relevant_count: int
  irrelevant_count: int
  source_file: str = ""
  in_keywords: bool = False
  current_keywords: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serialize this noisy keyword candidate to a JSON-safe dictionary.

    Returns:
      Dictionary containing counter totals, JSON source path, and keywords.
    """
    return {
        "query_term": self.query_term,
        "scar_id": self.scar_id,
        "relevant_count": self.relevant_count,
        "irrelevant_count": self.irrelevant_count,
        "source_file": self.source_file,
        "in_keywords": self.in_keywords,
        "current_keywords": list(self.current_keywords),
    }


_TAGGED_JSON_BLOCK_RE = re.compile(
    r"<!--\s*makeflow-scar-relevance-v1\s*-->\s*```(?:json)?\s*(.*?)\s*```",
    re.DOTALL | re.IGNORECASE,
)


def parse_relevance_comment_blocks(
    comments: Sequence[Mapping[str, Any]],
) -> Tuple[List[QueryRelevanceDelta], int, int]:
  """Parse machine-readable relevance payloads from untrusted GitHub comments.

  Treats every comment body strictly as passive untrusted data (SCAR-SEC-0001).
  Validates schema version, allowlisted bundled ``SCAR-*`` IDs, safe ASCII
  query terms, and bounded non-negative integer deltas (SCAR-ARCH-0024).

  Args:
    comments: Sequence of GitHub comment mappings containing a ``body`` field.

  Returns:
    Tuple ``(parsed_deltas, blocks_parsed, blocks_skipped)``.
  """
  parsed_deltas: List[QueryRelevanceDelta] = []
  blocks_parsed = 0
  blocks_skipped = 0

  for comment in comments:
    if not isinstance(comment, Mapping):
      continue
    body = comment.get("body")
    if not isinstance(body, str) or RELEVANCE_COMMENT_TAG not in body:
      continue
    matches = _TAGGED_JSON_BLOCK_RE.findall(body)
    if not matches:
      blocks_skipped += 1
      continue

    for raw_json in matches:
      try:
        payload = json.loads(raw_json)
      except (ValueError, TypeError):
        blocks_skipped += 1
        continue
      if not isinstance(payload, dict):
        blocks_skipped += 1
        continue
      if payload.get("schema") != RELEVANCE_COMMENT_TAG:
        blocks_skipped += 1
        continue
      ver = payload.get("schemaVersion")
      if isinstance(ver, bool) or ver != RELEVANCE_COMMENT_SCHEMA_VERSION:
        blocks_skipped += 1
        continue
      raw_entries = payload.get("deltas")
      if (
          not isinstance(raw_entries, list)
          or len(raw_entries) > MAX_RELEVANCE_ENTRIES_PER_COMMENT
      ):
        blocks_skipped += 1
        continue

      blocks_parsed += 1
      for entry in raw_entries:
        if not isinstance(entry, list) or len(entry) != 4:
          continue
        raw_term, raw_sid, raw_rel, raw_irrel = entry
        if not isinstance(raw_term, str) or not isinstance(raw_sid, str):
          continue
        term = raw_term.strip().lower()
        sid = raw_sid.strip().upper()
        if not _SAFE_QUERY_TERM_RE.fullmatch(term):
          continue
        if not is_bundled_export_scar_id(sid):
          continue
        if (
            isinstance(raw_rel, bool)
            or not isinstance(raw_rel, int)
            or raw_rel < 0
            or raw_rel > MAX_RELEVANCE_DELTA_PER_ENTRY
            or isinstance(raw_irrel, bool)
            or not isinstance(raw_irrel, int)
            or raw_irrel < 0
            or raw_irrel > MAX_RELEVANCE_DELTA_PER_ENTRY
        ):
          continue
        if raw_rel == 0 and raw_irrel == 0:
          continue
        parsed_deltas.append(
            QueryRelevanceDelta(
                query_term=term,
                scar_id=sid,
                relevant_delta=raw_rel,
                irrelevant_delta=raw_irrel,
            )
        )

  return parsed_deltas, blocks_parsed, blocks_skipped


def _index_scar_json_keywords(
    *dirs: Optional[str],
) -> Dict[str, Tuple[str, Tuple[str, ...]]]:
  """Build a read-only ``scar_id -> (json_path, keywords)`` index from scar JSON trees."""
  index: Dict[str, Tuple[str, Tuple[str, ...]]] = {}
  for root_dir in dirs:
    if not root_dir or not os.path.isdir(root_dir):
      continue
    for dirpath, dirnames, filenames in os.walk(root_dir):
      dirnames.sort()
      for fname in sorted(filenames):
        if not fname.endswith(".json") or fname.startswith("_"):
          continue
        full_path = os.path.join(dirpath, fname)
        try:
          with open(full_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        except (OSError, UnicodeDecodeError, ValueError, TypeError):
          continue
        if not isinstance(data, dict):
          continue
        sid = str(data.get("id") or "").strip().upper()
        if not sid or sid in index:
          continue
        raw_kws = data.get("keywords")
        kws = (
            tuple(str(k).strip() for k in raw_kws if isinstance(k, str) and k.strip())
            if isinstance(raw_kws, list)
            else ()
        )
        index[sid] = (full_path, kws)
  return index


def aggregate_relevance_feedback(
    deltas: Sequence[Any],
    *,
    scars_dir: Optional[str] = None,
    upstream_dir: Optional[str] = None,
    min_irrelevant: int = 2,
) -> Dict[str, Any]:
  """Aggregate ``(query_term, scar_id)`` counters and flag noisy keywords for pruning.

  Args:
    deltas: Sequence of ``QueryRelevanceDelta`` objects or dictionaries.
    scars_dir: Optional directory containing Makeflow scar JSON files.
    upstream_dir: Optional directory containing upstream scar JSON files.
    min_irrelevant: Minimum ``irrelevant_count`` threshold for flagging a
      zero-relevant pair as a noisy keyword candidate (default ``2``).

  Returns:
    Dictionary containing ``min_irrelevant``, ``total_pairs``,
    ``noisy_candidates``, and ``pairs``.

  Raises:
    ValueError: If ``min_irrelevant`` is not a positive integer.
  """
  if isinstance(min_irrelevant, bool) or not isinstance(min_irrelevant, int) or min_irrelevant < 1:
    raise ValueError("min_irrelevant must be a positive integer >= 1.")

  totals: Dict[Tuple[str, str], Tuple[int, int]] = {}
  for raw_item in deltas:
    delta = _coerce_delta(raw_item)
    if delta is None or not is_bundled_export_scar_id(delta.scar_id):
      continue
    term = delta.query_term.strip().lower()
    if not _SAFE_QUERY_TERM_RE.fullmatch(term):
      continue
    prev_rel, prev_irrel = totals.get((term, delta.scar_id), (0, 0))
    totals[(term, delta.scar_id)] = (
        prev_rel + delta.relevant_delta,
        prev_irrel + delta.irrelevant_delta,
    )

  scar_index = _index_scar_json_keywords(scars_dir, upstream_dir)

  all_pairs: List[Dict[str, Any]] = []
  noisy_candidates: List[NoisyKeywordCandidate] = []
  sorted_items = sorted(
      totals.items(),
      key=lambda item: (-item[1][1], item[1][0], item[0][0], item[0][1]),
  )
  for (term, sid), (rel_count, irrel_count) in sorted_items:
    src_file, kws = scar_index.get(sid, ("", ()))
    in_kws = any(
        term in normalize_query_terms(kw) or term in kw.lower()
        for kw in kws
    )
    pair_dict = {
        "query_term": term,
        "scar_id": sid,
        "relevant_count": rel_count,
        "irrelevant_count": irrel_count,
        "source_file": src_file,
        "in_keywords": in_kws,
        "current_keywords": list(kws),
    }
    all_pairs.append(pair_dict)
    if rel_count == 0 and irrel_count >= min_irrelevant:
      noisy_candidates.append(
          NoisyKeywordCandidate(
              query_term=term,
              scar_id=sid,
              relevant_count=rel_count,
              irrelevant_count=irrel_count,
              source_file=src_file,
              in_keywords=in_kws,
              current_keywords=kws,
          )
      )

  return {
      "min_irrelevant": min_irrelevant,
      "total_pairs": len(all_pairs),
      "noisy_candidates": [c.to_dict() for c in noisy_candidates],
      "pairs": all_pairs,
  }


def render_keyword_feedback_markdown(report: Mapping[str, Any]) -> str:
  """Render a maintainer keyword-feedback aggregation report as Markdown.

  Args:
    report: Aggregated keyword feedback dictionary.

  Returns:
    Human-readable Markdown table highlighting noisy keywords and re-index steps.
  """
  noisy = report.get("noisy_candidates") or []
  lines = [
      "# Scar Keyword Relevance Feedback Report",
      "",
      f"- **Minimum Irrelevant Threshold**: `{report.get('min_irrelevant', 2)}`",
      f"- **Comments Blocks Parsed**: `{report.get('blocks_parsed', 0)}` "
      f"(skipped: `{report.get('blocks_skipped', 0)}`)",
      f"- **Total Aggregated Pairs**: `{report.get('total_pairs', 0)}`",
      f"- **Noisy Keyword Candidates (0 relevant)**: `{len(noisy)}`",
      "",
      "## Noisy Keyword Candidates",
      "",
      "| Query Term | Scar ID | Relevant | Irrelevant | In Keywords | Source File |",
      "| :--- | :--- | ---: | ---: | :---: | :--- |",
  ]
  if noisy:
    for cand in noisy:
      lines.append(
          f"| `{cand.get('query_term', '')}` "
          f"| `{cand.get('scar_id', '')}` "
          f"| {cand.get('relevant_count', 0)} "
          f"| {cand.get('irrelevant_count', 0)} "
          f"| `{'yes' if cand.get('in_keywords') else 'no'}` "
          f"| `{cand.get('source_file') or '-'}` |"
      )
  else:
    lines.append("| (none) | - | 0 | 0 | - | - |")

  lines.extend([
      "",
      "Prune noisy phrases from the listed scar JSON files and rebuild the FTS5 index with `make build-scars`.",
  ])
  return "\n".join(lines) + "\n"

#!/usr/bin/env python3
"""Hermetic unit tests for SQLite scar FTS5/LIKE query precision, BM25 weighting, and quorum matching (GH-611, GH-666).

Covers stopword filtering, safe short-token prefix handling on fallback,
tiered multi-term quorum matching, explicit column-weighted BM25 ranking,
legacy FTS5 schema compatibility, 1-of-K high-signal precision guards,
bundled keyword pruning, backward-compatible 1-word/2-word/scar-ID queries,
filters, shadowing, unlimited return behavior, non-FTS5 LIKE fallback parity,
and MCP/doc query guidance.
"""

from contextlib import closing
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from typing import Any, Dict, Iterable, List, Optional, Sequence

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.db import (  # noqa: E402
    DEFAULT_FTS_BM25_COLUMN_WEIGHTS,
    DEFAULT_FTS_BM25_FALLBACK_WEIGHT,
    FTS_HIGH_SIGNAL_COLUMNS,
    build_fts_bm25_sql,
)
from lib.scars.query import (  # noqa: E402
    ScarQueryFilter,
    _compute_quorum_threshold,
    _query_scars_connection,
    _sanitize_fts_query,
    query_scars,
)
from lib.scars.schema import (  # noqa: E402
    init_scars_db_schema,
    populate_scars_fts,
)


def _insert_complete_scar(
    conn: sqlite3.Connection,
    *,
    scar_id: str,
    title: str,
    category: str = "ARCH",
    wound: str = "Default wound.",
    trap: str = "Default trap.",
    reflex: str = "Default reflex.",
    socratic_probe: str = "Did you verify this invariant?",
    applies_when: str = "General engineering.",
    keywords: Optional[Sequence[str]] = None,
    languages: Optional[Sequence[str]] = None,
    frameworks: Optional[Sequence[str]] = None,
    workflow_phases: Optional[Sequence[str]] = None,
    mf_targets: Optional[Sequence[int]] = None,
    source: str = "makeflow",
    original_id: Optional[str] = None,
    lifecycle: str = "active",
) -> None:
  """Insert one complete scar row into an initialized scars database."""
  conn.execute(
      """
      INSERT INTO scars (
          id, title, category, category_slug, visibility,
          workflow_phases, ss_targets, mf_targets, applies_when,
          graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
          raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
          socratic_probe, source, original_id, keywords, languages,
          frameworks, diagnostic_codes, active, vetted, override, lifecycle
      ) VALUES (
          ?, ?, ?, ?, 'public',
          ?, '[]', ?, ?,
          'active', ?, ?, '',
          ?, 'hash', ?, ?, '', ?,
          ?, ?, ?, ?, ?,
          ?, '[]', 1, 1, 0, ?
      )
      """,
      (
          scar_id,
          title,
          category,
          category.lower(),
          json.dumps(list(workflow_phases or ["Target 15: archaeology", "Target 20: plan", "Target 30: tdd"])),
          json.dumps(list(mf_targets or [15, 20, 30])),
          applies_when,
          wound,
          trap,
          reflex,
          wound,
          trap,
          reflex,
          socratic_probe,
          source,
          original_id,
          json.dumps(list(keywords or [])),
          json.dumps(list(languages or ["universal"])),
          json.dumps(list(frameworks or [])),
          lifecycle,
      ),
  )


def _create_memory_fts_db(
    rows: Iterable[Dict[str, Any]],
) -> sqlite3.Connection:
  """Create an isolated in-memory SQLite FTS5 scars database with given rows."""
  conn = sqlite3.connect(":memory:")
  init_scars_db_schema(conn)
  for row in rows:
    _insert_complete_scar(conn, **row)
  populate_scars_fts(conn.cursor())
  conn.commit()
  return conn


class TestStopwordAndPrefixSanitization(unittest.TestCase):
  """Tests stopword stripping, deduplication, and safe short-token fallback prefixes (GH-611)."""

  def test_sanitize_fts_query_strips_stopwords_deduplicates_and_preserves_identifiers(
      self,
  ) -> None:
    """Common stopwords are stripped while scar IDs and technical identifiers remain intact."""
    sanitized = _sanitize_fts_query(
        "config validation for the read only guard and config",
        operator="AND",
    )
    for stopword in ("for", "the", "only", "and"):
      self.assertNotIn(f'"{stopword}"', sanitized.lower())
    for content_tok in ("config", "validation", "read", "guard"):
      self.assertIn(f'"{content_tok}"', sanitized)
    # Duplicate token "config" appears only once (one exact + one prefix in its clause)
    self.assertEqual(sanitized.lower().count('"config"'), 2)

    scar_id_clause = _sanitize_fts_query("SCAR-ARCH-0005", operator="AND")
    self.assertIn('"SCAR-ARCH-0005"', scar_id_clause)

    tech_clause = _sanitize_fts_query("read_only set-u", operator="AND")
    self.assertIn('"read_only"', tech_clause)
    self.assertIn('"set-u"', tech_clause)

    all_stop_clause = _sanitize_fts_query("only the and", operator="AND")
    self.assertIn('"only"', all_stop_clause)
    self.assertIn('"the"', all_stop_clause)
    self.assertIn('"and"', all_stop_clause)

  def test_sanitize_fts_query_omits_prefix_wildcard_for_short_tokens_in_fallback(
      self,
  ) -> None:
    """Fallback OR queries disable prefix wildcards on tokens of length <= 3."""
    fallback = _sanitize_fts_query("go pr db locking sqlite", operator="OR")
    for short_tok in ("go", "pr", "db"):
      self.assertIn(f'"{short_tok}"', fallback)
      self.assertNotIn(f'"{short_tok}"*', fallback)
    for long_tok in ("locking", "sqlite"):
      self.assertIn(f'("{long_tok}" OR "{long_tok}"*)', fallback)

  def test_short_token_fallback_avoids_unrelated_prefix_expansion(self) -> None:
    """Short tokens (len <= 3) in fallback queries do not match unrelated prefix words."""
    rows = [
        {
            "scar_id": "SCAR-TEST-0001",
            "title": "Print Debug Output",
            "wound": "Printing debug logs overflows stderr.",
            "reflex": "Avoid printing good debug lines.",
            "keywords": ["print", "debug", "good"],
        },
        {
            "scar_id": "SCAR-TEST-0002",
            "title": "Pull Request Check",
            "wound": "PR status checks fail silently.",
            "reflex": "Verify pr checks before merge.",
            "keywords": ["pr", "merge"],
        },
        {
            "scar_id": "SCAR-TEST-0003",
            "title": "SQLite Locking Contention",
            "wound": "Locking contention stalls concurrent writers.",
            "reflex": "Configure busy timeout for locking.",
            "keywords": ["locking", "sqlite"],
        },
    ]
    with closing(_create_memory_fts_db(rows)) as conn:
      # 2-token query with 1 unmatched token triggers OR fallback.
      # Short token "pr" (len=2) must match exact "pr", NOT "print".
      pr_matches = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="pr unmatched_token")
      )
      self.assertEqual([m["id"] for m in pr_matches], ["SCAR-TEST-0002"])

      # Longer token "lock" (len=4) still uses safe prefix expansion to match "locking".
      lock_matches = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="lock unmatched_token")
      )
      self.assertEqual([m["id"] for m in lock_matches], ["SCAR-TEST-0003"])

      # Zero-exact-hit short token ("go" len=2 against seeded "good") must return []
      # and must not fall through to substring LIKE '%go%'.
      go_matches = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="go unmatched_token")
      )
      self.assertEqual(go_matches, [])

  def test_len_three_cutoff_and_quorum_short_tokens_avoid_like_bypass(self) -> None:
    """len == 3 short tokens match exact only on 2-token and K >= 3 FTS5 quorum paths."""
    rows = [
        {
            "scar_id": "SCAR-TEST-0010",
            "title": "Category Probe Debug Apigee",
            "wound": "Category probe debug apigee rapid good print.",
            "reflex": "Inspect category probe debug apigee rapid good print.",
            "keywords": ["category", "probe", "debug", "apigee", "rapid", "good", "print"],
        },
        {
            "scar_id": "SCAR-TEST-0011",
            "title": "Exact API Gateway",
            "wound": "Exact api contract broke.",
            "reflex": "Validate api payload.",
            "keywords": ["api"],
        },
    ]
    with closing(_create_memory_fts_db(rows)) as conn:
      # len == 3 ("api") matches exact SCAR-TEST-0011, NOT "apigee" or "rapid" in SCAR-TEST-0010
      api_matches = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="api unmatched_token")
      )
      self.assertEqual([m["id"] for m in api_matches], ["SCAR-TEST-0011"])

      # Zero-exact-hit len == 3 ("cat" against "category") must return [], not fall through to LIKE
      cat_matches = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="cat unmatched_token")
      )
      self.assertEqual(cat_matches, [])

      # K >= 3 quorum query with zero exact short-token matches ("go pr db" vs "category"/"probe"/"debug")
      # must return [] instead of falling through to substring LIKE OR.
      quorum_zero = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="go pr db")
      )
      self.assertEqual(quorum_zero, [])

    # K >= 3 quorum query with one exact 2-term short-token scar excludes substring noise scar
    rows_with_exact = [
        *rows,
        {
            "scar_id": "SCAR-TEST-0012",
            "title": "Go PR Workflow",
            "wound": "Go pr review failed.",
            "reflex": "Check go pr status.",
            "keywords": ["go", "pr"],
        },
    ]
    with closing(_create_memory_fts_db(rows_with_exact)) as conn:
      quorum_exact = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="go pr db")
      )
      self.assertEqual([m["id"] for m in quorum_exact], ["SCAR-TEST-0012"])

  def test_legacy_unindexed_id_fts_recovers_exact_id_without_short_token_like_bypass(
      self,
  ) -> None:
    """Legacy id UNINDEXED FTS5 schemas recover exact scar IDs without widening short tokens to LIKE."""
    with closing(sqlite3.connect(":memory:")) as conn:
      init_scars_db_schema(conn)
      conn.execute("DROP TABLE scars_fts")
      conn.execute(
          """
          CREATE VIRTUAL TABLE scars_fts USING fts5(
              id UNINDEXED,
              title,
              category,
              applies_when,
              wound,
              trap,
              reflex,
              socratic_probe,
              source UNINDEXED,
              original_id UNINDEXED
          )
          """
      )
      _insert_complete_scar(
          conn,
          scar_id="SCAR-LEG-UNIDX-01",
          title="Good Category Print",
          wound="Good category print behavior.",
          reflex="Keep good category print.",
          keywords=["good", "category", "print"],
      )
      conn.execute(
          """
          INSERT INTO scars_fts (
              id, title, category, applies_when, wound, trap, reflex,
              socratic_probe, source, original_id
          )
          SELECT id, title, category, applies_when, wound, trap, reflex,
                 socratic_probe, source, COALESCE(original_id, '')
          FROM scars
          """
      )
      conn.commit()

      exact_id = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="SCAR-LEG-UNIDX-01")
      )
      self.assertEqual([m["id"] for m in exact_id], ["SCAR-LEG-UNIDX-01"])

      short_miss = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="go unmatched_token")
      )
      self.assertEqual(short_miss, [])

  def test_compute_quorum_threshold_uses_exact_integer_ceiling(self) -> None:
    """_compute_quorum_threshold avoids IEEE-754 float overshoot on multiples of 5."""
    expected = {
        1: 1,
        2: 2,
        3: 2,
        4: 2,
        5: 2,
        6: 3,
        7: 3,
        8: 4,
        9: 4,
        10: 4,
        35: 14,
        50: 20,
    }
    for token_count, expected_quorum in expected.items():
      with self.subTest(token_count=token_count):
        self.assertEqual(_compute_quorum_threshold(token_count), expected_quorum)


class TestTieredMultiTermQuorumMatching(unittest.TestCase):
  """Tests tiered multi-term quorum matching, BM25 order, filters, and LIKE parity (GH-611)."""

  def test_gh597_nine_word_query_excludes_single_word_hits_and_ranks_multi_term_first(
      self,
  ) -> None:
    """GH-597 9-word query strips 'only', excludes 1-word hits, and ranks 5-term above 4-term."""
    rows: List[Dict[str, Any]] = [
        {
            "scar_id": "SCAR-ARCH-0001",
            "title": "Config Validation State Machine",
            "wound": "Invalid config breaks state machine transitions.",
            "reflex": "Validate config before state machine entry.",
            "keywords": ["config", "validation", "state", "machine"],
        },
        {
            "scar_id": "SCAR-ARCH-0002",
            "title": "Config Validation State Machine Guard",
            "wound": "Unchecked config bypasses state machine guard.",
            "reflex": "Enforce validation guard on config state machine.",
            "keywords": ["config", "validation", "state", "machine", "guard"],
        },
        {
            "scar_id": "SCAR-ARCH-0003",
            "title": "Read State Helper",
            "wound": "Stale read state causes flicker.",
            "reflex": "Refresh read state on focus.",
            "keywords": ["read", "state"],
        },
        {
            "scar_id": "SCAR-ARCH-0004",
            "title": "Read Only Flag",
            "wound": "Read only mode ignores writes.",
            "reflex": "Use read only handles safely.",
            "keywords": ["read", "only"],
        },
    ]
    for idx in range(5, 25):
      rows.append({
          "scar_id": f"SCAR-ARCH-{idx:04d}",
          "title": f"Generic Only State Item {idx}",
          "wound": "Applies only to single state updates.",
          "reflex": "Check only the single state.",
          "keywords": ["only", "state"],
      })

    with closing(_create_memory_fts_db(rows)) as conn:
      matches = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(
              query="config validation state machine pause gate read only guard",
              limit=None,
          ),
      )
      # 8 content tokens after stripping 'only' -> quorum = max(2, ceil(8 * 0.4)) = 4.
      # 5-term match ranks before 4-term match; 2-term and 1-term hits are excluded.
      self.assertEqual(
          [m["id"] for m in matches],
          ["SCAR-ARCH-0002", "SCAR-ARCH-0001"],
      )

  def test_quorum_steps_down_to_highest_non_empty_tier_and_orders_bm25_ascending(
      self,
  ) -> None:
    """When quorum tier is empty, selects highest non-empty tier >= 2 ordered by BM25 ASC."""
    rows = [
        {
            "scar_id": "SCAR-ARCH-0010",
            "title": "Weak Three-Term Match",
            "wound": (
                "Long narrative about unrelated networking subsystems, socket "
                "buffers, packet headers, retry jitter, and diagnostics before "
                "briefly mentioning config validation state once."
            ),
            "trap": "Extra filler words dilute term frequency across columns.",
            "reflex": "Keep unrelated filler text long to produce weaker BM25.",
            "keywords": ["config", "validation", "state"],
        },
        {
            "scar_id": "SCAR-ARCH-0011",
            "title": "Config Validation State",
            "wound": "Config validation state failure.",
            "trap": "Config validation state drift.",
            "reflex": "Enforce config validation state.",
            "keywords": ["config", "validation", "state"],
        },
        {
            "scar_id": "SCAR-ARCH-0012",
            "title": "Two-Term Match",
            "wound": "Config validation fails.",
            "reflex": "Check config validation.",
            "keywords": ["config", "validation"],
        },
        {
            "scar_id": "SCAR-ARCH-0013",
            "title": "One-Term Noise",
            "wound": "Guard fails.",
            "reflex": "Add guard.",
            "keywords": ["guard"],
        },
    ]
    with closing(_create_memory_fts_db(rows)) as conn:
      matches = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(
              query="config validation state machine pause gate read only guard",
              limit=None,
          ),
      )
      # Quorum is 4 (0 hits); highest non-empty tier >= 2 is 3 (2 hits).
      # Tighter BM25 match (SCAR-ARCH-0011) must rank ahead of diluted match (SCAR-ARCH-0010).
      self.assertEqual(
          [m["id"] for m in matches],
          ["SCAR-ARCH-0011", "SCAR-ARCH-0010"],
      )

  def test_quorum_falls_back_to_one_of_k_only_when_zero_two_term_matches_exist(
      self,
  ) -> None:
    """Falls back to 1-of-K OR only when zero scars match 2 or more content tokens."""
    rows = [
        {
            "scar_id": "SCAR-ARCH-0020",
            "title": "Delta Cache",
            "wound": "Delta mismatch.",
            "reflex": "Verify delta.",
            "keywords": ["delta"],
        },
        {
            "scar_id": "SCAR-ARCH-0021",
            "title": "Alpha Router",
            "wound": "Alpha route breaks.",
            "reflex": "Normalize alpha.",
            "keywords": ["alpha"],
        },
    ]
    with closing(_create_memory_fts_db(rows)) as conn:
      matches = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(
              query="alpha beta gamma delta",
              limit=None,
          ),
      )
      self.assertEqual(
          {m["id"] for m in matches},
          {"SCAR-ARCH-0020", "SCAR-ARCH-0021"},
      )

  def test_one_word_two_word_and_scar_id_queries_remain_accurate(self) -> None:
    """1-word, 2-word strict/fallback, and scar ID queries continue matching accurately."""
    rows = [
        {
            "scar_id": "SCAR-ARCH-0005",
            "title": "BaseScript Pattern",
            "wound": "Top-level procedural scripts call sys.exit.",
            "reflex": "Wrap scripts in BaseScript.",
            "keywords": ["basescript", "cli"],
        },
        {
            "scar_id": "SCAR-LANG-PYTHON-DB-0002",
            "title": "SQLite Foreign Keys",
            "wound": "SQLite foreign keys default off.",
            "reflex": "Enable PRAGMA foreign_keys = ON.",
            "keywords": ["sqlite", "foreign_keys"],
            "languages": ["python"],
        },
        {
            "scar_id": "SCAR-DB-0001",
            "title": "SQLite Locking",
            "wound": "Concurrent SQLite writes trigger busy locking errors.",
            "reflex": "Configure busy_timeout and transactions.",
            "keywords": ["sqlite", "locking"],
        },
    ]
    with closing(_create_memory_fts_db(rows)) as conn:
      # Scar ID lookup
      by_id = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="SCAR-ARCH-0005")
      )
      self.assertEqual([m["id"] for m in by_id], ["SCAR-ARCH-0005"])

      by_lang_id = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="SCAR-LANG-PYTHON-DB-0002")
      )
      self.assertEqual([m["id"] for m in by_lang_id], ["SCAR-LANG-PYTHON-DB-0002"])

      # 1-word query
      one_word = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="sqlite")
      )
      self.assertEqual(
          {m["id"] for m in one_word},
          {"SCAR-LANG-PYTHON-DB-0002", "SCAR-DB-0001"},
      )

      # 2-word strict AND
      two_word_and = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="sqlite locking")
      )
      self.assertEqual([m["id"] for m in two_word_and], ["SCAR-DB-0001"])

      # 2-word fallback to 1-of-2 OR
      two_word_or = _query_scars_connection(
          conn, query_filter=ScarQueryFilter(query="locking unmatched_xyz")
      )
      self.assertEqual([m["id"] for m in two_word_or], ["SCAR-DB-0001"])

  def test_filters_language_expansion_shadowing_and_unlimited_limit(self) -> None:
    """excludeCategories, language expansion, multi-tier shadowing, and limit=None work with quorum."""
    with tempfile.TemporaryDirectory() as tmpdir:
      tier1_db = os.path.join(tmpdir, "tier1.db")
      tier2_db = os.path.join(tmpdir, "tier2.db")

      with closing(sqlite3.connect(tier1_db)) as conn1:
        init_scars_db_schema(conn1)
        _insert_complete_scar(
            conn1,
            scar_id="SCAR-ARCH-0100",
            title="Local Override Shadowed Anchor",
            wound="Local override without matching query terms.",
            reflex="Keep local override.",
            keywords=["unrelated"],
            languages=["typescript"],
        )
        populate_scars_fts(conn1.cursor())
        conn1.commit()

      with closing(sqlite3.connect(tier2_db)) as conn2:
        init_scars_db_schema(conn2)
        # Shadowed by tier1_db even though it matches 3 query terms
        _insert_complete_scar(
            conn2,
            scar_id="SCAR-ARCH-0100",
            title="Bundled Shadowed Three-Term Match",
            wound="Async promise timeout failure.",
            reflex="Bound async promise timeout.",
            keywords=["async", "promise", "timeout"],
            languages=["javascript"],
        )
        # Excluded by excludeCategories=["WORKFLOW"] even though it matches 3 terms
        _insert_complete_scar(
            conn2,
            scar_id="SCAR-PROC-0100",
            title="Workflow Async Promise Timeout",
            category="PROC",
            wound="Async promise timeout in workflow.",
            reflex="Follow workflow gate.",
            keywords=["async", "promise", "timeout"],
            languages=["javascript"],
        )
        # 30 valid 2-term JS scars (inherited by language="typescript") to verify limit=None
        for idx in range(1, 31):
          _insert_complete_scar(
              conn2,
              scar_id=f"SCAR-ASYNC-{idx:04d}",
              title=f"JS Async Promise Rule {idx}",
              category="ASYNC",
              wound=f"Unhandled async promise rejection {idx}.",
              reflex="Await every async promise.",
              keywords=["async", "promise"],
              languages=["javascript"],
          )
        # 1-term noise scar that must be excluded by quorum
        _insert_complete_scar(
            conn2,
            scar_id="SCAR-NET-0999",
            title="Unrelated Timeout Only",
            category="NET",
            wound="Socket timeout exceeded.",
            reflex="Set socket timeout.",
            keywords=["timeout"],
            languages=["javascript"],
        )
        populate_scars_fts(conn2.cursor())
        conn2.commit()

      # TypeScript expands to JavaScript; shadowed SCAR-ARCH-0100 and excluded SCAR-PROC-0100
      # must not hide the 30 2-term JS matches, and limit=None returns all 30 without truncation.
      unlimited_hits = query_scars(
          [tier1_db, tier2_db],
          query="async promise timeout cancel",
          language="typescript",
          exclude_categories=["WORKFLOW"],
          limit=None,
      )
      self.assertEqual(len(unlimited_hits), 30)
      returned_ids = {m["id"] for m in unlimited_hits}
      self.assertNotIn("SCAR-ARCH-0100", returned_ids)
      self.assertNotIn("SCAR-PROC-0100", returned_ids)
      self.assertNotIn("SCAR-NET-0999", returned_ids)

      # Explicit positive limit applies after quorum ranking
      capped_hits = query_scars(
          [tier1_db, tier2_db],
          query="async promise timeout cancel",
          language="typescript",
          exclude_categories=["WORKFLOW"],
          limit=2,
      )
      self.assertEqual(len(capped_hits), 2)
      for hit in capped_hits:
        self.assertTrue(hit["id"].startswith("SCAR-ASYNC-00"))

  def test_like_fallback_strips_stopwords_and_applies_quorum_matching(self) -> None:
    """Legacy non-FTS5 LIKE fallback strips stopwords and applies multi-term quorum ranking."""
    rows = [
        {
            "scar_id": "SCAR-LEG-0001",
            "title": "Config Validation Guard",
            "wound": "Config validation guard stops drift.",
            "reflex": "Run config validation guard.",
            "keywords": ["config", "validation", "guard"],
        },
        {
            "scar_id": "SCAR-LEG-0002",
            "title": "Read Only Mode",
            "wound": "Applies only to read views.",
            "reflex": "Use only read views.",
            "keywords": ["only", "read"],
        },
    ]
    with closing(_create_memory_fts_db(rows)) as conn:
      conn.execute("DROP TABLE scars_fts")
      conn.commit()

      matches = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(
              query="config validation guard pause only",
              limit=None,
          ),
      )
      self.assertEqual([m["id"] for m in matches], ["SCAR-LEG-0001"])

      # Stopword-only overlap with an unmatched content token must not leak via LIKE fallback
      no_leak = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(query="unmatched_alpha only"),
      )
      self.assertEqual(no_leak, [])

  def test_bundled_registry_gh597_query_avoids_single_word_or_blowup(self) -> None:
    """Bundled scars_registry.db handles GH-597 9-word query cleanly without 100-scar blowup."""
    bundled_db = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    self.assertTrue(os.path.isfile(bundled_db))

    hits = query_scars(
        bundled_db,
        query="config validation state machine pause gate read only guard",
        language="universal",
        exclude_categories=["WORKFLOW"],
        workflow_phase="Target 15: archaeology",
        limit=None,
    )
    self.assertGreater(len(hits), 0)
    self.assertLess(len(hits), 25)
    payload_bytes = len(json.dumps(hits, separators=(",", ":")).encode("utf-8"))
    self.assertLess(payload_bytes, 40000)


class TestQueryGuidanceContracts(unittest.TestCase):
  """Tests concise 2-to-4 keyword guidance across MCP schema, agent prompts, and manuals (GH-611)."""

  def test_mcp_tool_schema_guides_concise_two_to_four_keywords(self) -> None:
    """mcp/server.py workflow_query_scars query description guides concise 2 to 4 keywords."""
    server_path = os.path.join(_REPO_ROOT, "mcp", "server.py")
    spec = importlib.util.spec_from_file_location("mcp_server_gh611", server_path)
    self.assertIsNotNone(spec)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    tools_resp = mod.handle_tools_list(1)
    tools = {t["name"]: t for t in tools_resp["result"]["tools"]}
    desc = tools["workflow_query_scars"]["inputSchema"]["properties"]["query"]["description"]
    self.assertTrue(desc.startswith("Optional"))
    self.assertIn("when at least one filter", desc.lower())
    self.assertIn("2 to 4", desc)
    self.assertIn("narrow", desc.lower())
    self.assertIn("Avoid 8 to 10 word strings.", desc)
    self.assertLess(desc.index("sqlite locking"), desc.index("Avoid 8 to 10 word strings."))
    self.assertLess(desc.index("SCAR-ARCH-0005"), desc.index("Avoid 8 to 10 word strings."))

  def test_agent_prompts_and_catalog_manual_guide_concise_queries_and_quorum(
      self,
  ) -> None:
    """archaeology-worker prompts and 09_synthetic_scars_catalog.md document 2-to-4 keywords and quorum."""
    for rel_path in (
        "agents/archaeology-worker.md",
        "adapters/opencode/agents/archaeology-worker.md",
    ):
      full_path = os.path.join(_REPO_ROOT, rel_path)
      with open(full_path, "r", encoding="utf-8") as fh:
        content = fh.read()
      self.assertIn("`query` keywords", content, f"{rel_path} missing '`query` keywords'")
      self.assertIn("2 to 4", content, f"{rel_path} missing '2 to 4' guidance")

    catalog_path = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "references", "09_synthetic_scars_catalog.md"
    )
    with open(catalog_path, "r", encoding="utf-8") as fh:
      catalog_text = fh.read()
    self.assertIn("stopword", catalog_text.lower())
    self.assertIn("quorum", catalog_text.lower())
    self.assertIn("2 to 4", catalog_text)
    self.assertIn("scars.queryLimit", catalog_text)
    self.assertIn("unlimited", catalog_text)


class TestBm25ColumnWeighting(unittest.TestCase):
  """Tests explicit column-weighted BM25 ranking and legacy FTS5 compatibility (GH-666)."""

  def test_bm25_column_weights_rank_keywords_and_title_above_prose_only(
      self,
  ) -> None:
    """keywords and title hits strictly outrank prose-only matches for generic queries."""
    for term in ("json", "sqlite", "test", "documentation"):
      with self.subTest(term=term):
        rows = [
            {
                "scar_id": "SCAR-ARCH-0901",
                "title": "Unrelated Pipeline Behavior",
                "applies_when": "Running routine workspace scripts.",
                "wound": f"Repeated {term} narrative in wound mentioning {term} twice.",
                "trap": f"Developers overlook {term} details during {term} sweeps.",
                "reflex": f"Inspect {term} output carefully after every {term} step.",
                "socratic_probe": f"Did you check {term} before continuing?",
                "keywords": ["unrelated pipeline sweep"],
            },
            {
                "scar_id": "SCAR-ARCH-0902",
                "title": f"Explicit {term} handling contract",
                "applies_when": "Authoring module interfaces.",
                "wound": "Generic defect occurs without guard.",
                "trap": "Callers skip contract checks.",
                "reflex": "Enforce explicit boundary checks.",
                "socratic_probe": "Did you enforce the boundary contract?",
                "keywords": ["explicit module boundary"],
            },
            {
                "scar_id": "SCAR-ARCH-0903",
                "title": "Structured boundary contract",
                "applies_when": "Authoring module interfaces.",
                "wound": "Generic defect occurs without guard.",
                "trap": "Callers skip contract checks.",
                "reflex": "Enforce explicit boundary checks.",
                "socratic_probe": "Did you enforce the boundary contract?",
                "keywords": [f"{term} explicit module contract"],
            },
        ]
        with closing(_create_memory_fts_db(rows)) as conn:
          matches = _query_scars_connection(
              conn,
              query_filter=ScarQueryFilter(query=term, limit=None),
          )
          ranked_ids = [m["id"] for m in matches]
          self.assertEqual(
              set(ranked_ids),
              {"SCAR-ARCH-0901", "SCAR-ARCH-0902", "SCAR-ARCH-0903"},
          )
          self.assertLess(
              ranked_ids.index("SCAR-ARCH-0903"),
              ranked_ids.index("SCAR-ARCH-0901"),
              f"keywords hit must outrank prose-only hit for '{term}': {ranked_ids}",
          )
          self.assertLess(
              ranked_ids.index("SCAR-ARCH-0902"),
              ranked_ids.index("SCAR-ARCH-0901"),
              f"title hit must outrank prose-only hit for '{term}': {ranked_ids}",
          )

  def test_bm25_column_weights_legacy_reduced_fts_schema_avoids_operational_error(
      self,
  ) -> None:
    """Legacy SQLite DBs with fewer scars_fts columns query cleanly without OperationalError."""
    conn = sqlite3.connect(":memory:")
    with closing(conn):
      init_scars_db_schema(conn)
      _insert_complete_scar(
          conn,
          scar_id="SCAR-LEG-0901",
          title="Unrelated Worker",
          wound="Mentions sqlite sqlite sqlite in prose only.",
          trap="Repeated sqlite prose trap.",
          reflex="Audit sqlite prose reflex.",
          keywords=["unrelated worker pool"],
      )
      _insert_complete_scar(
          conn,
          scar_id="SCAR-LEG-0902",
          title="Connection Teardown",
          wound="Descriptor leaks on exit.",
          trap="Caller skips close.",
          reflex="Close connection explicitly.",
          keywords=["sqlite connection teardown"],
      )
      conn.execute("DROP TABLE scars_fts")
      conn.execute(
          """
          CREATE VIRTUAL TABLE scars_fts USING fts5(
              id,
              title,
              wound,
              trap,
              reflex,
              keywords,
              languages,
              tokenize='porter unicode61'
          )
          """
      )
      conn.execute(
          """
          INSERT INTO scars_fts (id, title, wound, trap, reflex, keywords, languages)
          SELECT id, title, wound, trap, reflex, keywords, languages FROM scars
          """
      )
      conn.commit()

      matches = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(query="sqlite", limit=None),
      )
      self.assertEqual(
          [m["id"] for m in matches],
          ["SCAR-LEG-0902", "SCAR-LEG-0901"],
      )

  def test_build_fts_bm25_sql_and_invalid_weights_fail_closed(self) -> None:
    """BM25 weight defaults prioritize high-signal columns, support overrides, and reject bad weights."""
    for high_col in (
        "keywords",
        "title",
        "diagnostic_codes",
        "applies_when",
        "languages",
        "frameworks",
    ):
      for prose_col in ("wound", "trap", "reflex", "socratic_probe"):
        self.assertGreater(
            DEFAULT_FTS_BM25_COLUMN_WEIGHTS[high_col],
            DEFAULT_FTS_BM25_COLUMN_WEIGHTS[prose_col],
            f"{high_col} weight must exceed {prose_col} weight",
        )

    expr, params = build_fts_bm25_sql(
        ("id", "title", "wound", "keywords", "custom_legacy_col")
    )
    self.assertEqual(expr, "bm25(scars_fts, ?, ?, ?, ?, ?)")
    self.assertEqual(
        params,
        (
            DEFAULT_FTS_BM25_COLUMN_WEIGHTS["id"],
            DEFAULT_FTS_BM25_COLUMN_WEIGHTS["title"],
            DEFAULT_FTS_BM25_COLUMN_WEIGHTS["wound"],
            DEFAULT_FTS_BM25_COLUMN_WEIGHTS["keywords"],
            DEFAULT_FTS_BM25_FALLBACK_WEIGHT,
        ),
    )

    self.assertIn("keywords", FTS_HIGH_SIGNAL_COLUMNS)
    self.assertIn("title", FTS_HIGH_SIGNAL_COLUMNS)
    self.assertNotIn("wound", FTS_HIGH_SIGNAL_COLUMNS)

    zero_expr, zero_params = build_fts_bm25_sql(
        ("id", "wound"), column_weights={"wound": 0.0}
    )
    self.assertEqual(zero_expr, "bm25(scars_fts, ?, ?)")
    self.assertEqual(
        zero_params, (DEFAULT_FTS_BM25_COLUMN_WEIGHTS["id"], 0.0)
    )

    empty_expr, empty_params = build_fts_bm25_sql(())
    self.assertEqual(empty_expr, "fts.rank")
    self.assertEqual(empty_params, ())

    for bad_weights in (
        {"keywords": -1.0},
        {"keywords": float("nan")},
        {"keywords": float("inf")},
        {"keywords": float("-inf")},
        {"keywords": True},
        {"keywords": "high"},  # type: ignore[dict-item]
        {"": 1.0},
        {"   ": 1.0},
        {123: 1.0},  # type: ignore[dict-item]
        [("keywords", 1.0)],  # type: ignore[arg-type]
    ):
      with self.subTest(bad_weights=bad_weights):
        with self.assertRaises(ValueError):
          build_fts_bm25_sql(("id", "keywords"), column_weights=bad_weights)

    rows = [
        {
            "scar_id": "SCAR-ARCH-0910",
            "title": "Generic Item",
            "wound": "Explicit sqlite wound detail.",
            "keywords": ["unrelated label"],
        },
        {
            "scar_id": "SCAR-ARCH-0911",
            "title": "Generic Item Two",
            "wound": "Unrelated prose detail.",
            "keywords": ["sqlite keyword label"],
        },
    ]
    with closing(_create_memory_fts_db(rows)) as conn:
      with self.assertRaises(ValueError):
        _query_scars_connection(
            conn,
            query_filter=ScarQueryFilter(query="sqlite"),
            bm25_weights={"keywords": -0.5},
        )
      flipped = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(query="sqlite"),
          bm25_weights={"wound": 50.0, "keywords": 0.1},
      )
      self.assertEqual(
          [m["id"] for m in flipped],
          ["SCAR-ARCH-0910", "SCAR-ARCH-0911"],
      )

    with tempfile.TemporaryDirectory() as tmpdir:
      db_file = os.path.join(tmpdir, "scars.db")
      with closing(sqlite3.connect(db_file)) as file_conn:
        init_scars_db_schema(file_conn)
        _insert_complete_scar(
            file_conn,
            scar_id="SCAR-ARCH-0912",
            title="File DB Scar",
            keywords=["sqlite file db"],
        )
        populate_scars_fts(file_conn.cursor())
        file_conn.commit()
      with self.assertRaises(ValueError):
        query_scars(
            db_file,
            query="sqlite",
            bm25_weights={"keywords": float("-inf")},
        )

  def test_quorum_query_uses_weighted_bm25_within_equal_match_tier(self) -> None:
    """Quorum matches in keywords/title strictly outrank prose-only hits at equal token count."""
    rows = [
        {
            "scar_id": "SCAR-QRM-0001",
            "title": "Unrelated Subsystem Note",
            "applies_when": "Running routine workspace scripts.",
            "wound": "Mentions sqlite sqlite and json json repeatedly in wound.",
            "trap": "Repeated sqlite json narrative in trap text.",
            "reflex": "Keep checking sqlite json prose carefully.",
            "socratic_probe": "Did you check sqlite and json?",
            "keywords": ["unrelated subsystem sweep"],
        },
        {
            "scar_id": "SCAR-QRM-0002",
            "title": "Explicit sqlite json boundary",
            "applies_when": "Working with structured persistence.",
            "wound": "Boundary drift happens silently.",
            "trap": "Callers skip strict validation.",
            "reflex": "Validate inputs at boundary.",
            "socratic_probe": "Did you validate boundary inputs?",
            "keywords": ["sqlite json persistence"],
        },
    ]
    with closing(_create_memory_fts_db(rows)) as conn:
      matches = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(
              query="sqlite json unmatchedalpha unmatchedbeta",
              limit=None,
          ),
      )
      self.assertEqual(
          [m["id"] for m in matches],
          ["SCAR-QRM-0002", "SCAR-QRM-0001"],
      )

  def test_quorum_one_of_k_fallback_prefers_high_signal_columns_over_prose_noise(
      self,
  ) -> None:
    """1-of-K quorum fallback returns high-signal matches and drops prose-only noise."""
    rows = [
        {
            "scar_id": "SCAR-QRM-0010",
            "title": "Structured Boundary",
            "applies_when": "Handling persisted records.",
            "wound": "Silent corruption occurs.",
            "trap": "Callers omit validation.",
            "reflex": "Validate persisted records.",
            "keywords": ["sqlite descriptor teardown"],
        },
        {
            "scar_id": "SCAR-QRM-0011",
            "title": "Explicit sqlite handler",
            "applies_when": "Opening database sessions.",
            "wound": "Handles leak on exit.",
            "trap": "Developers omit closing.",
            "reflex": "Close handles explicitly.",
            "keywords": ["database handle lifecycle"],
        },
        {
            "scar_id": "SCAR-QRM-0012",
            "title": "Unrelated Cache Narrative",
            "applies_when": "Managing UI state.",
            "wound": "Mentions sqlite only in long prose explanation.",
            "trap": "Developers ignore cache eviction.",
            "reflex": "Evict cache entries after durable write.",
            "keywords": ["ui memory cache eviction"],
        },
    ]
    with closing(_create_memory_fts_db(rows)) as conn:
      matches = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(
              query="sqlite unmatchedalpha unmatchedbeta",
              limit=None,
          ),
      )
      ranked_ids = [m["id"] for m in matches]
      self.assertEqual(set(ranked_ids), {"SCAR-QRM-0010", "SCAR-QRM-0011"})
      self.assertNotIn("SCAR-QRM-0012", ranked_ids)

  def test_quorum_one_of_k_fallback_preserves_prose_recall_when_no_high_signal_matches(
      self,
  ) -> None:
    """1-of-K fallback keeps prose-only matches when zero high-signal matches exist."""
    rows = [
        {
            "scar_id": "SCAR-QRM-0020",
            "title": "Unrelated Cache Narrative",
            "applies_when": "Managing UI state.",
            "wound": "Mentions xylophone only inside wound prose.",
            "trap": "Developers overlook prose note.",
            "reflex": "Verify state consistency.",
            "keywords": ["ui memory cache eviction"],
        },
    ]
    with closing(_create_memory_fts_db(rows)) as conn:
      matches = _query_scars_connection(
          conn,
          query_filter=ScarQueryFilter(
              query="xylophone unmatchedalpha unmatchedbeta",
              limit=None,
          ),
      )
      self.assertEqual([m["id"] for m in matches], ["SCAR-QRM-0020"])

  def test_bundled_registry_pruned_priority_scars_drop_noisy_tokens_and_keep_domain_recall(
      self,
  ) -> None:
    """Bundled pruned priority scars drop noisy tokens from keywords while keeping domain recall."""
    bundled_db = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    self.assertTrue(os.path.isfile(bundled_db))

    pruned_expectations = (
        ("SCAR-LANG-PYTHON-DATA-0004", "json", "decimal parse_float", "python"),
        ("SCAR-LANG-PYTHON-CONC-0001", "sqlite", "multiprocessing fork spawn", "python"),
        ("SCAR-STORAGE-0002", "sqlite", "in-memory cache durable eviction", "universal"),
        ("SCAR-DATA-0009", "test", "Firestore allow update", "universal"),
        ("SCAR-SCHEMA-0007", "test", "database seed migration", "universal"),
        ("SCAR-ARCH-0013", "documentation", "monorepo multi-package split", "universal"),
        ("SCAR-DOC-0009", "documentation", "citation linter rule", "universal"),
        ("SCAR-DOC-0014", "documentation", "published article archive", "universal"),
        ("SCAR-TEST-0016", "test", "copyWith nullable sentinel", "universal"),
        ("SCAR-DOC-0011", "documentation", "orphaned mirror files", "universal"),
        ("SCAR-PUB-0001", "documentation", "release announcement draft", "universal"),
    )

    with closing(sqlite3.connect(f"file:{bundled_db}?mode=ro", uri=True)) as conn:
      cur = conn.cursor()
      for scar_id, noisy_term, domain_query, lang in pruned_expectations:
        with self.subTest(scar_id=scar_id, noisy_term=noisy_term):
          cur.execute(
              "SELECT id FROM scars_fts WHERE id = ? AND keywords MATCH ?",
              (scar_id, f'"{noisy_term}"'),
          )
          self.assertEqual(
              cur.fetchall(),
              [],
              f"{scar_id} keywords must no longer match noisy term '{noisy_term}'",
          )
          hits = query_scars(
              bundled_db,
              query=domain_query,
              language=lang,
              lifecycle="all",
              limit=20,
          )
          self.assertIn(
              scar_id,
              [h["id"] for h in hits],
              f"{scar_id} lost domain recall for '{domain_query}' ({lang})",
          )

  def test_bundled_registry_high_relevance_benchmark_pairs_rank_strongly(
      self,
  ) -> None:
    """Weighted BM25 ranks high-relevance benchmark scars near the top of bundled queries."""
    bundled_db = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    self.assertTrue(os.path.isfile(bundled_db))

    benchmarks = (
        ("SCAR-DOC-0016", "package documentation", "universal", ["WORKFLOW"], 5),
        ("SCAR-LANG-PYTHON-DB-0001", "sqlite context manager", "python", None, 3),
        ("SCAR-TEST-0050", "negative unit test denial", "universal", ["WORKFLOW"], 5),
        ("SCAR-ARCH-0008", "multi-layer state sync", "universal", ["WORKFLOW"], 5),
        ("SCAR-TEST-0045", "temporary directory fixture", "universal", ["WORKFLOW"], 5),
    )
    for expected_id, q, lang, excl, max_rank in benchmarks:
      with self.subTest(expected_id=expected_id, query=q):
        hits = query_scars(
            bundled_db,
            query=q,
            language=lang,
            exclude_categories=excl,
            lifecycle="all",
            limit=None,
        )
        ids = [h["id"] for h in hits]
        self.assertIn(expected_id, ids, f"{expected_id} missing for query '{q}'")
        self.assertLess(
            ids.index(expected_id),
            max_rank,
            f"{expected_id} ranked #{ids.index(expected_id) + 1} (expected top {max_rank}) for '{q}': {ids[:10]}",
        )


if __name__ == "__main__":
  unittest.main()

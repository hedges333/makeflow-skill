#!/usr/bin/env python3
"""Hermetic contract tests for Standard SQL guide and synthetic scars (GH-454).

Verifies skills/makeflow/references/polyglot/sql.md idiomatic defaults,
permissive reference links, dialect portability boundaries, and all 20 bundled
SCAR-LANG-SQL-* rows in skills/makeflow/data/scars_registry.db using read-only
SQLite URI opens and isolated TemporaryDirectory copies (SCAR-TEST-08,
SCAR-TEST-45, SCAR-LANG-PYTHON-SYS-0005).
"""

import json
import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.scars.candidate import (
    ScarCandidateValidator,
    count_words_in_sentence,
    split_into_sentences,
)
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_maintain_scars_pending_clean,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
)

SQL_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "sql.md"
)
SQL_SCARS_DIR = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars", "sql"
)

DIALECT_ONLY_TOKENS = (
    "CONCURRENTLY",
    "PRAGMA foreign_keys",
    "TIMESTAMPTZ",
    "squawk",
    "busy_timeout",
)

STANDARD_SQL_SCAR_SPECS = (
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-DB-0001",
        title="NOT IN Subquery Empty-Set Collapse on NULL Values",
        category="DB",
        category_slug="db",
        languages=("sql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "NOT IN subquery",
            "SQL anti-join query",
            "NOT EXISTS correlated subquery",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-DB-0002",
        title="Direct Equality and Inequality Comparisons Against NULL",
        category="DB",
        category_slug="db",
        languages=("sql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL NULL comparison",
            "IS DISTINCT FROM SQL",
            "compare two nullable columns SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-DB-0003",
        title="UNIQUE Constraints Allowing Multiple NULL Rows by Default",
        category="DB",
        category_slug="db",
        languages=("sql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "SQL UNIQUE constraint nullable column",
            "composite UNIQUE key with NULL",
            "soft delete unique constraint",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-DATA-0001",
        title="COUNT(column) and AVG Silent Exclusion of NULL Rows",
        category="DATA",
        category_slug="data",
        languages=("sql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL COUNT column vs COUNT star",
            "SQL AVG nullable column",
            "COALESCE inside AVG SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-DB-0004",
        title="LEFT JOIN Converted to INNER JOIN by WHERE Clause Filters",
        category="DB",
        category_slug="db",
        languages=("sql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "LEFT JOIN WHERE filter",
            "LEFT OUTER JOIN ON vs WHERE",
            "preserve unmatched rows SQL join",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-DB-0005",
        title="One-to-Many Join Fan-Out Inflating SUM and COUNT Totals",
        category="DB",
        category_slug="db",
        languages=("sql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "SQL join multiple tables SUM",
            "pre-aggregate CTE before join",
            "aggregate across one-to-many join",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-DB-0006",
        title="Non-Deterministic LIMIT and Window Ranking Without Unique ORDER BY Tie-Breaker",
        category="DB",
        category_slug="db",
        languages=("sql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL LIMIT without ORDER BY",
            "ROW_NUMBER OVER ORDER BY",
            "tie-breaker primary key sort",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-DB-0007",
        title="UNION Implicit Deduplication Cost and Unintended Row Collapse",
        category="DB",
        category_slug="db",
        languages=("sql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL UNION vs UNION ALL",
            "combine multiple SELECT queries",
            "merge ledger rows SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-DB-0008",
        title="Non-Aggregated Columns Omitted From GROUP BY",
        category="DB",
        category_slug="db",
        languages=("sql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL GROUP BY select columns",
            "latest row per group SQL",
            "greatest-n-per-group SQL query",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-DB-0009",
        title="Unscoped UPDATE or DELETE Missing Key-Bound WHERE Correlation",
        category="DB",
        category_slug="db",
        languages=("sql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "SQL UPDATE WHERE clause",
            "correlated DELETE subquery",
            "table alias in UPDATE SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-TIME-0001",
        title="BETWEEN Inclusive Upper-Bound Drift on Timestamps and Ranges",
        category="TIME",
        category_slug="time",
        languages=("sql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL BETWEEN date range",
            "half-open time interval SQL",
            "filter timestamps by day SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-TIME-0002",
        title="Locale-Dependent Date Strings and Implicit Timezone Offsets",
        category="TIME",
        category_slug="time",
        languages=("sql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL date literal format",
            "store timestamps in UTC SQL",
            "ISO-8601 date string SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-MATH-0001",
        title="Integer Division Truncation and Unprotected Zero Denominators",
        category="MATH",
        category_slug="math",
        languages=("sql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL percentage calculation",
            "divide two COUNTs in SQL",
            "NULLIF denominator zero SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-MATH-0002",
        title="Binary Floating-Point Drift in Monetary and Exact SQL Columns",
        category="MATH",
        category_slug="math",
        languages=("sql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "SQL money column data type",
            "NUMERIC vs FLOAT SQL",
            "store monetary values SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-PERF-0001",
        title="Non-Sargable Functions and Implicit Casts Disabling Index Scans",
        category="PERF",
        category_slug="perf",
        languages=("sql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL WHERE function on indexed column",
            "sargable predicate SQL",
            "filter by year EXTRACT SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-PERF-0002",
        title="Deep OFFSET Pagination Linear Scan Cost and Concurrent Drift",
        category="PERF",
        category_slug="perf",
        languages=("sql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL OFFSET pagination",
            "keyset seek pagination SQL",
            "cursor pagination SQL query",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-PERF-0003",
        title="Leading-Wildcard LIKE Scans and Unescaped Pattern Metacharacters",
        category="PERF",
        category_slug="perf",
        languages=("sql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL LIKE wildcard search",
            "escape percent underscore LIKE SQL",
            "SQL ESCAPE clause pattern",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-CONC-0001",
        title="Read-Modify-Write Lost Updates (TOCTOU) Under READ COMMITTED",
        category="CONC",
        category_slug="conc",
        languages=("sql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "SQL update account balance",
            "decrement inventory stock SQL",
            "atomic conditional UPDATE SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-CONC-0002",
        title="Inconsistent Multi-Row Lock Acquisition Order Across Transactions",
        category="CONC",
        category_slug="conc",
        languages=("sql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL transfer between two accounts",
            "multi-row SELECT FOR UPDATE",
            "canonical lock ordering SQL",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQL-SYNTAX-0001",
        title="Empty IN () Parameter List Rejection and Unbounded IN Expansion",
        category="SYNTAX",
        category_slug="syntax",
        languages=("sql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "SQL IN clause dynamic list",
            "WHERE id IN empty array",
            "batch lookup by IDs SQL",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
)


class TestStandardSqlPolyglotGuide(unittest.TestCase):
  """Verify polyglot/sql.md Idiomatic Design Defaults and portability (GH-454)."""

  def test_sql_guide_contains_idiomatic_defaults_and_authoritative_links(
      self,
  ) -> None:
    """Standard SQL guide includes structured defaults and permissive links."""
    self.assertTrue(os.path.isfile(SQL_GUIDE_PATH))
    with open(SQL_GUIDE_PATH, "r", encoding="utf-8") as handle:
      content = handle.read()

    for required_token in (
        "# Polyglot Stack Guide: Standard SQL",
        "sqlfluff lint --dialect ansi",
        "## Idiomatic Design Defaults",
        "### Three-Valued NULL Logic and Predicates",
        "### Joins, Grouping, and Set Operations",
        "### Data Types, Precision, and Time Intervals",
        "### Query Performance, Indexing, and Pagination",
        "### Transactions, Concurrency, and Data Safety",
        "### Authoritative Lookup Resources",
        "NOT EXISTS",
        "IS DISTINCT FROM",
        "UNION ALL",
        "DECIMAL",
        "ISO-8601",
        "SELECT ... FOR UPDATE",
        "https://www.postgresql.org/docs/current/sql.html",
        "https://www.sqlite.org/lang.html",
        "https://docs.sqlfluff.com/en/stable/reference/rules.html",
        "https://duckdb.org/docs/stable/sql/introduction.html",
        "SCAR-DATA-0010",
        "SCAR-DATA-0011",
        "SCAR-DATA-0012",
        "SCAR-DATA-0013",
        "SCAR-SEC-0014",
    ):
      with self.subTest(required_token=required_token):
        self.assertIn(required_token, content)

  def test_sql_guide_quarantines_engine_specific_dialect_mechanics(self) -> None:
    """Standard SQL parent guide omits PostgreSQL-only and SQLite-only traps."""
    with open(SQL_GUIDE_PATH, "r", encoding="utf-8") as handle:
      content_lower = handle.read().lower()

    for dialect_only_token in DIALECT_ONLY_TOKENS:
      with self.subTest(dialect_only_token=dialect_only_token):
        self.assertNotIn(dialect_only_token.lower(), content_lower)

  def test_sql_guide_idiomatic_defaults_obey_20_word_procedural_limit(
      self,
  ) -> None:
    """Every procedural sentence under Idiomatic Design Defaults is <= 20 words."""
    with open(SQL_GUIDE_PATH, "r", encoding="utf-8") as handle:
      lines = handle.read().splitlines()

    in_defaults = False
    in_lookup = False
    checked_sentences = 0
    for line_no, raw_line in enumerate(lines, start=1):
      stripped = raw_line.strip()
      if stripped == "## Idiomatic Design Defaults":
        in_defaults = True
        continue
      if in_defaults and stripped.startswith("## "):
        break
      if not in_defaults or not stripped:
        continue
      if stripped.startswith("### "):
        in_lookup = stripped == "### Authoritative Lookup Resources"
        continue
      if in_lookup:
        continue
      prose = stripped[2:].strip() if stripped.startswith("- ") else stripped
      self.assertNotIn(";", prose, f"sql.md:{line_no} contains semicolon")
      self.assertNotIn("\u2014", prose, f"sql.md:{line_no} contains em-dash")
      for sent in split_into_sentences(prose):
        checked_sentences += 1
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            20,
            f"sql.md:{line_no} exceeds 20-word procedural limit ({wc} words): {sent}",
        )
    self.assertGreater(checked_sentences, 0)


class TestStandardSqlScarsContracts(unittest.TestCase):
  """Verify all 20 Standard SQL scars, FTS5/MCP recall, and sync survival (GH-454)."""

  def test_all_sql_scar_json_files_match_spec_inventory(self) -> None:
    """skills/makeflow/data/scars/sql/ contains exact JSON files for all 20 scars."""
    self.assertTrue(os.path.isdir(SQL_SCARS_DIR))
    disk_files = sorted(
        name for name in os.listdir(SQL_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(
        f"{spec.scar_id}.json" for spec in STANDARD_SQL_SCAR_SPECS
    )
    self.assertEqual(disk_files, expected_files)

  def test_all_standard_sql_scars_pass_readonly_contract_and_falsification(
      self,
  ) -> None:
    """All 20 Standard SQL scars satisfy schema, validator, and provenance rules."""
    validator = ScarCandidateValidator()
    for spec in STANDARD_SQL_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        assert_scar_negative_falsification(
            self, BUNDLED_SCARS_DB, spec.scar_id, validator=validator
        )

  def test_all_standard_sql_scars_recall_via_fts5_and_mcp(self) -> None:
    """query_scars and MCP workflow_query_scars recall every Standard SQL scar."""
    for spec in STANDARD_SQL_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, mode="query_scars"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=15)

      with self.subTest(scar_id=spec.scar_id, mode="mcp"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "sql",
                "excludeCategories": ["WORKFLOW"],
                "limit": 15,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

  def test_all_standard_sql_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 20 Standard SQL scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in STANDARD_SQL_SCAR_SPECS],
        etag='"mock-standard-sql-etag"',
    )

  def test_maintain_scars_pending_clean_after_standard_sql_build(self) -> None:
    """MaintainScarsScript pending reports zero unprocessed or unvetted rows."""
    assert_maintain_scars_pending_clean(self, BUNDLED_SCARS_DB)


if __name__ == "__main__":
  unittest.main()

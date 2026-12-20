#!/usr/bin/env python3
"""Hermetic contract tests for PostgreSQL guide and synthetic scars (GH-498).

Verifies skills/makeflow/references/polyglot/postgresql.md idiomatic defaults,
permissive reference links, PostgreSQL metadata auto-detection without
universal false positives, postgresql -> sql parent inheritance with zero
reverse leakage, and all 26 bundled SCAR-LANG-POSTGRESQL-* rows in
skills/makeflow/data/scars_registry.db using read-only SQLite URI opens and
isolated TemporaryDirectory copies (SCAR-TEST-0008, SCAR-TEST-0045,
SCAR-LANG-PYTHON-SYS-0005).
"""

import json
import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.scars.builder import (
    DEFAULT_SCARS_JSON_DIR,
    DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    check_scars_db_parity,
)
from lib.scars.candidate import (
    ScarCandidateValidator,
    count_words_in_sentence,
    split_into_sentences,
)
from lib.scars.db import query_scars
from lib.scars.metadata import extract_scar_metadata
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
    fetch_all_scar_rows_readonly,
)

POSTGRESQL_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "postgresql.md"
)
POSTGRESQL_SCARS_DIR = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars", "postgresql"
)

POSTGRESQL_SCAR_SPECS = (
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-SCHEMA-0001",
        title="Blocking Index Creation and Leftover INVALID Indexes Under CONCURRENTLY",
        category="SCHEMA",
        category_slug="schema",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "create index postgres",
            "CREATE INDEX CONCURRENTLY",
            "pg_index indisvalid check",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-SCHEMA-0002",
        title="Full-Table Scan Locks When Adding CHECK or FOREIGN KEY Constraints Without NOT VALID",
        category="SCHEMA",
        category_slug="schema",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "add foreign key constraint",
            "NOT VALID constraint postgresql",
            "ALTER TABLE VALIDATE CONSTRAINT",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-SCHEMA-0003",
        title="ACCESS EXCLUSIVE Full-Table Rewrites on ALTER COLUMN TYPE and Volatile Defaults",
        category="SCHEMA",
        category_slug="schema",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "alter column type",
            "volatile default postgresql",
            "binary coercible cast postgres",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-SCHEMA-0004",
        title="ACCESS EXCLUSIVE Lock Queue Amplification Behind Long-Running Queries",
        category="SCHEMA",
        category_slug="schema",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres lock_timeout migration",
            "ACCESS EXCLUSIVE lock queue",
            "metadata only ddl postgres",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-SCHEMA-0005",
        title="SERIAL Sequence Ownership, Permission, and Bulk-Load Drift Versus IDENTITY",
        category="SCHEMA",
        category_slug="schema",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "postgres serial vs identity",
            "GENERATED ALWAYS AS IDENTITY",
            "postgres sequence permissions",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-SCHEMA-0006",
        title="Declarative Partitioning Key Constraints and ATTACH PARTITION Table Scans",
        category="SCHEMA",
        category_slug="schema",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres table partitioning",
            "ATTACH PARTITION check constraint",
            "partitioned table primary key",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-DB-0001",
        title="VACUUM FULL Exclusive Table Locks and Temporary Double Disk Usage",
        category="DB",
        category_slug="db",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres vacuum full",
            "postgresql table bloat compaction",
            "pg_repack online vacuum",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-DB-0002",
        title="Missing B-Tree Indexes on Foreign-Key Referencing Child Columns",
        category="DB",
        category_slug="db",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "postgres foreign key index",
            "index child column foreign key",
            "unindexed foreign keys pg",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-DB-0003",
        title="ON CONFLICT Partial Unique Index Predicate Mismatch and Sequence Gaps",
        category="DB",
        category_slug="db",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres insert on conflict",
            "on conflict partial unique index",
            "postgresql upsert where predicate",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-DB-0004",
        title="Blocking REFRESH MATERIALIZED VIEW Without CONCURRENTLY and Unique Index Requirements",
        category="DB",
        category_slug="db",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "refresh materialized view concurrently",
            "postgres materialized view unique index",
            "create materialized view postgres",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-DB-0005",
        title="LISTEN and NOTIFY Commit Timing, Deduplication, Payload Limits, and Pooler Incompatibility",
        category="DB",
        category_slug="db",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres listen notify",
            "pg_notify payload size",
            "listen notify pgbouncer",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-DB-0006",
        title="Missing Autovacuum Horizon Monitoring and Transaction ID Wraparound Shutdown",
        category="DB",
        category_slug="db",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres autovacuum configuration",
            "postgresql transaction id wraparound",
            "datfrozenxid monitoring postgres",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-CONC-0001",
        title="Long-Lived Idle-in-Transaction Sessions Pinning MVCC Snapshots and Blocking Vacuum",
        category="CONC",
        category_slug="conc",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres idle in transaction",
            "idle_in_transaction_session_timeout",
            "postgresql mvcc xmin horizon",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-CONC-0002",
        title="SELECT FOR UPDATE Blocking Concurrent Foreign-Key Child Writes Instead of FOR NO KEY UPDATE",
        category="CONC",
        category_slug="conc",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "select for update postgres",
            "FOR NO KEY UPDATE postgresql",
            "foreign key lock FOR KEY SHARE",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-CONC-0003",
        title="Worker Queue Contention Without FOR UPDATE SKIP LOCKED",
        category="CONC",
        category_slug="conc",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres job queue",
            "FOR UPDATE SKIP LOCKED",
            "postgresql worker polling query",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-CONC-0004",
        title="Session-Scoped Advisory Locks Surviving Rollback and Connection Pooling",
        category="CONC",
        category_slug="conc",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "pg_advisory_lock postgres",
            "pg_advisory_xact_lock",
            "pgbouncer advisory lock",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-TYPE-0001",
        title="CHAR(n) Blank-Padding Storage Waste and Comparison Surprises Versus TEXT",
        category="TYPE",
        category_slug="type",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "postgres char vs text",
            "bpchar trailing spaces postgres",
            "check char_length text postgres",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-TYPE-0002",
        title="Locale-Dependent MONEY Column Formatting and Rounding Loss Versus NUMERIC",
        category="TYPE",
        category_slug="type",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres money type",
            "lc_monetary postgres",
            "postgresql currency column numeric",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-TYPE-0003",
        title="JSON Text Re-Parsing and Lack of GIN Indexing or Equality Versus JSONB",
        category="TYPE",
        category_slug="type",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "postgres json vs jsonb",
            "postgresql jsonb gin index",
            "jsonb_path_ops containment",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-TIME-0001",
        title="TIMESTAMP WITHOUT TIME ZONE Session Drift and AT TIME ZONE Inversion",
        category="TIME",
        category_slug="time",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres timestamptz vs timestamp",
            "AT TIME ZONE postgresql",
            "session TimeZone postgresql",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-PERF-0001",
        title="Non-C Locale B-Tree Indexes Skipping Prefix LIKE Without text_pattern_ops",
        category="PERF",
        category_slug="perf",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "postgres like prefix index",
            "text_pattern_ops postgresql",
            "pg_trgm gin index ilike",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-PERF-0002",
        title="Expression Indexes and Generated Columns Rejecting Non-IMMUTABLE Functions",
        category="PERF",
        category_slug="perf",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres expression index immutable",
            "generated always as stored postgres",
            "immutable wrapper function postgres",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-PERF-0003",
        title="CTE Materialization Fences and Volatile Re-Evaluation Across WITH Clauses",
        category="PERF",
        category_slug="perf",
        languages=("postgresql",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "postgres cte materialized",
            "with query not materialized",
            "postgresql cte optimization fence",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-SEC-0001",
        title="SECURITY DEFINER Functions Without Fixed search_path Enabling Privilege Escalation",
        category="SEC",
        category_slug="sec",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "plpgsql security definer",
            "postgres security definer search_path",
            "create function search_path pg_catalog",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-SEC-0002",
        title="PL/pgSQL Dynamic EXECUTE String Concatenation Instead of format('%I') and USING",
        category="SEC",
        category_slug="sec",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "plpgsql dynamic sql execute",
            "postgres format %I identifier",
            "plpgsql execute using parameters",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-POSTGRESQL-SEC-0003",
        title="Row-Level Security Bypass by Table Owners, BYPASSRLS Roles, and Definer Views",
        category="SEC",
        category_slug="sec",
        languages=("postgresql",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "postgres row level security",
            "force row level security postgres",
            "postgres view security_invoker rls",
        ),
        expected_license="PostgreSQL",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
)


class TestPostgresqlPolyglotGuide(unittest.TestCase):
  """Verify polyglot/postgresql.md Idiomatic Design Defaults and Simple English (GH-498)."""

  def test_postgresql_guide_contains_canonical_sections_and_official_links(
      self,
  ) -> None:
    """postgresql.md includes all canonical sections, defaults, and permissive links."""
    self.assertTrue(os.path.isfile(POSTGRESQL_GUIDE_PATH))
    with open(POSTGRESQL_GUIDE_PATH, "r", encoding="utf-8") as handle:
      content = handle.read()

    for required_token in (
        "# Polyglot Stack Guide: PostgreSQL",
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Database Isolation and Production Safety Rules",
        "sqlfluff lint --dialect postgres",
        "squawk",
        "plpgsql_check",
        "pg_prove",
        "TIMESTAMPTZ",
        "GENERATED ALWAYS AS IDENTITY",
        "JSONB",
        "lock_timeout",
        "statement_timeout",
        "CREATE INDEX CONCURRENTLY",
        "NOT VALID",
        "VALIDATE CONSTRAINT",
        "idle_in_transaction_session_timeout",
        "SECURITY INVOKER",
        "SET search_path",
        "## Idiomatic Design Defaults",
        "### Data Types, Identity Keys, and Storage",
        "### Online DDL, Locking, and Partitioning",
        "### MVCC, Concurrency, and Autovacuum Hygiene",
        "### Query Planning and Indexing",
        "### PL/pgSQL, Row-Level Security, and Notifications",
        "### Authoritative Lookup Resources",
        "https://www.postgresql.org/docs/current/explicit-locking.html",
        "https://www.postgresql.org/docs/current/sql-createindex.html",
        "https://www.postgresql.org/docs/current/sql-altertable.html",
        "https://www.postgresql.org/docs/current/routine-vacuuming.html",
        "https://www.postgresql.org/docs/current/ddl-partitioning.html",
        "https://www.postgresql.org/docs/current/ddl-rowsecurity.html",
        "https://www.postgresql.org/docs/current/sql-createfunction.html",
        "https://www.postgresql.org/docs/current/plpgsql-statements.html",
        "https://wiki.postgresql.org/wiki/Don%27t_Do_This",
        "https://squawkhq.com/docs/rules",
        "https://pgtap.org/documentation.html",
        "https://docs.sqlfluff.com/en/stable/reference/dialects.html#postgres",
    ):
      with self.subTest(required_token=required_token):
        self.assertIn(required_token, content)

  def test_postgresql_guide_idiomatic_defaults_obey_20_word_procedural_limit(
      self,
  ) -> None:
    """Every procedural sentence under Section 4 and Idiomatic Design Defaults is <= 20 words."""
    with open(POSTGRESQL_GUIDE_PATH, "r", encoding="utf-8") as handle:
      lines = handle.read().splitlines()

    checked_sections = {
        "## 4. Database Isolation and Production Safety Rules",
        "## Idiomatic Design Defaults",
    }
    in_checked_section = False
    in_lookup = False
    checked_sentences = 0
    for line_no, raw_line in enumerate(lines, start=1):
      stripped = raw_line.strip()
      if stripped.startswith("## "):
        in_checked_section = stripped in checked_sections
        in_lookup = False
        continue
      if not in_checked_section or not stripped:
        continue
      if stripped.startswith("### "):
        in_lookup = stripped == "### Authoritative Lookup Resources"
        continue
      if in_lookup:
        continue
      if stripped.startswith("- "):
        prose = stripped[2:].strip()
      elif stripped[0].isdigit() and ". " in stripped[:4]:
        prose = stripped.split(". ", 1)[1].strip()
      else:
        prose = stripped
      self.assertNotIn(";", prose, f"postgresql.md:{line_no} contains semicolon")
      self.assertNotIn(
          "\u2014", prose, f"postgresql.md:{line_no} contains em-dash"
      )
      for sent in split_into_sentences(prose):
        checked_sentences += 1
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            20,
            f"postgresql.md:{line_no} exceeds 20-word procedural limit ({wc} words): {sent}",
        )
    self.assertGreater(checked_sentences, 0)


class TestPostgresqlScarsContracts(unittest.TestCase):
  """Verify all 26 PostgreSQL scars, parent inheritance, metadata, and sync survival (GH-498)."""

  def test_all_postgresql_scar_json_files_match_spec_inventory_and_db_parity(
      self,
  ) -> None:
    """skills/makeflow/data/scars/postgresql/ matches all 26 specs with zero DB drift."""
    self.assertTrue(os.path.isdir(POSTGRESQL_SCARS_DIR))
    disk_files = sorted(
        name
        for name in os.listdir(POSTGRESQL_SCARS_DIR)
        if name.endswith(".json")
    )
    expected_files = sorted(
        f"{spec.scar_id}.json" for spec in POSTGRESQL_SCAR_SPECS
    )
    self.assertEqual(disk_files, expected_files)

    report = check_scars_db_parity(
        BUNDLED_SCARS_DB,
        DEFAULT_SCARS_JSON_DIR,
        upstream_dir=DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    )
    self.assertTrue(report.in_sync, report.to_dict())

  def test_all_postgresql_scars_pass_readonly_contract_and_falsification(
      self,
  ) -> None:
    """All 26 PostgreSQL scars satisfy schema, validator, and PostgreSQL SPDX rules."""
    validator = ScarCandidateValidator()
    for spec in POSTGRESQL_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        assert_scar_negative_falsification(
            self, BUNDLED_SCARS_DB, spec.scar_id, validator=validator
        )

  def test_all_postgresql_scars_recall_via_fts5_and_mcp_with_sql_inheritance(
      self,
  ) -> None:
    """query_scars and MCP recall all 26 PostgreSQL scars plus inherited SQL scars without reverse leakage."""
    for spec in POSTGRESQL_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, mode="query_scars"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=15)

      with self.subTest(scar_id=spec.scar_id, mode="mcp"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "postgresql",
                "excludeCategories": ["WORKFLOW"],
                "limit": 15,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    # Verify postgresql inherits Standard SQL parent scars on the real bundled DB.
    inherited_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="NOT IN subquery",
        language="postgresql",
        exclude_categories=["WORKFLOW"],
        limit=15,
    )
    self.assertIn("SCAR-LANG-SQL-DB-0001", [r["id"] for r in inherited_hits])

    # Verify aliases transitively inherit both postgresql and sql scars.
    for pg_alias in ("postgres", "pg", "plpgsql", "psql"):
      with self.subTest(pg_alias=pg_alias):
        alias_pg_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="CREATE INDEX CONCURRENTLY",
            language=pg_alias,
            exclude_categories=["WORKFLOW"],
            limit=15,
        )
        self.assertIn(
            "SCAR-LANG-POSTGRESQL-SCHEMA-0001",
            [r["id"] for r in alias_pg_hits],
        )
        alias_sql_hits = query_scars(
            BUNDLED_SCARS_DB,
            query="NOT IN subquery",
            language=pg_alias,
            exclude_categories=["WORKFLOW"],
            limit=15,
        )
        self.assertIn(
            "SCAR-LANG-SQL-DB-0001", [r["id"] for r in alias_sql_hits]
        )

    # Verify Standard SQL queries NEVER pull PostgreSQL-only child scars.
    for pg_only_query in (
        "CREATE INDEX CONCURRENTLY",
        "plpgsql security definer",
        "FOR UPDATE SKIP LOCKED",
    ):
      with self.subTest(reverse_leak_query=pg_only_query):
        sql_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=pg_only_query,
            language="sql",
            exclude_categories=["WORKFLOW"],
            limit=25,
        )
        self.assertEqual(
            [
                r["id"]
                for r in sql_hits
                if r["id"].startswith("SCAR-LANG-POSTGRESQL-")
            ],
            [],
            f"language='sql' must never return PostgreSQL scars for query '{pg_only_query}'",
        )

  def test_metadata_detects_postgresql_constructs_without_universal_false_positives(
      self,
  ) -> None:
    """extract_scar_metadata detects PostgreSQL markers while leaving universal scars clean."""
    positive_rows = (
        {
            "id": "SCAR-LANG-POSTGRESQL-SCHEMA-0001",
            "title": "Online index creation",
            "wound": "Run CREATE INDEX CONCURRENTLY outside transactions.",
        },
        {
            "id": "SCAR-SEC-0901",
            "title": "Harden SECURITY DEFINER",
            "wound": "A SECURITY DEFINER function without fixed search_path escalates privileges.",
        },
        {
            "id": "SCAR-CONC-0901",
            "title": "Worker queue polling",
            "wound": "Use FOR UPDATE SKIP LOCKED and FOR NO KEY UPDATE cleanly.",
        },
        {
            "id": "SCAR-CONC-0902",
            "title": "Advisory lock scope",
            "wound": "Prefer pg_advisory_xact_lock over session advisory locks.",
        },
        {
            "id": "SCAR-CONC-0903",
            "title": "Non-blocking advisory lock scope",
            "wound": "Use pg_try_advisory_xact_lock inside short transactions.",
        },
        {
            "id": "SCAR-DB-0901",
            "title": "Autovacuum freeze monitoring",
            "wound": "Watch autovacuum and idle in transaction snapshots.",
        },
        {
            "id": "SCAR-TYPE-0901",
            "title": "JSONB and TIMESTAMPTZ",
            "wound": "Store events in TIMESTAMPTZ and documents in JSONB.",
        },
    )
    for row in positive_rows:
      with self.subTest(positive_id=row["id"]):
        meta = extract_scar_metadata(row)
        self.assertIn("postgresql", meta["languages"])

    all_rows = fetch_all_scar_rows_readonly(BUNDLED_SCARS_DB)
    universal_checked = 0
    for row in all_rows:
      if json.loads(row.get("languages") or "[]") != ["universal"]:
        continue
      universal_checked += 1
      probe = dict(row)
      probe["languages"] = None
      detected = set(extract_scar_metadata(probe)["languages"])
      self.assertNotIn(
          "postgresql",
          detected,
          f"Universal scar {row['id']} false-positively matched language 'postgresql'",
      )
    self.assertGreater(universal_checked, 100)

  def test_all_postgresql_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 26 PostgreSQL scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in POSTGRESQL_SCAR_SPECS],
        etag='"mock-postgresql-etag"',
    )


if __name__ == "__main__":
  unittest.main()

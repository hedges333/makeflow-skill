#!/usr/bin/env python3
"""Hermetic contract tests for SQLite guide and synthetic scars (GH-499).

Verifies skills/makeflow/references/polyglot/sqlite.md idiomatic defaults,
permissive reference links, SQLite metadata auto-detection without universal
false positives, sqlite -> sql parent inheritance with zero reverse leakage,
and all 23 bundled SCAR-LANG-SQLITE-* rows in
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

SQLITE_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "sqlite.md"
)
SQLITE_SCARS_DIR = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars", "sqlite"
)

SQLITE_SCAR_SPECS = (
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-DB-0001",
        title="Foreign Key Enforcement Disabled by Default on Every Connection",
        category="DB",
        category_slug="db",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sqlite foreign keys",
            "PRAGMA foreign_keys ON",
            "sqlite ON DELETE CASCADE",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-DB-0002",
        title="WAL Durability Misconfiguration Using PRAGMA synchronous = OFF",
        category="DB",
        category_slug="db",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sqlite wal mode",
            "PRAGMA synchronous NORMAL",
            "sqlite durability configuration",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-DB-0003",
        title="INTEGER PRIMARY KEY Rowid Aliasing Broken by INT or DESC",
        category="DB",
        category_slug="db",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite integer primary key",
            "sqlite rowid alias",
            "INT vs INTEGER sqlite",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-DB-0004",
        title="INSERT OR REPLACE Deleting Rows and Triggering Cascade Removals",
        category="DB",
        category_slug="db",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sqlite upsert query",
            "sqlite INSERT OR REPLACE",
            "sqlite ON CONFLICT DO UPDATE",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-DB-0005",
        title="External-Content FTS5 Index Drift Without Synchronized Triggers",
        category="DB",
        category_slug="db",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sqlite fts5 external content",
            "sqlite fts5 triggers",
            "fts5 content_rowid setup",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-TYPE-0001",
        title="Dynamic Type Affinity Accepting Mismatched Column Types Without STRICT",
        category="TYPE",
        category_slug="type",
        languages=("sqlite",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "create table sqlite",
            "sqlite STRICT table",
            "sqlite type affinity",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-TYPE-0002",
        title="NUMERIC Affinity Stripping Leading Zeros and Altering String Codes",
        category="TYPE",
        category_slug="type",
        languages=("sqlite",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite numeric affinity",
            "sqlite leading zeros string",
            "sqlite datetime column type",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-SCHEMA-0001",
        title="Ignored VARCHAR(n) Length Limits in SQLite Column Definitions",
        category="SCHEMA",
        category_slug="schema",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite varchar length",
            "sqlite check constraint length",
            "create table varchar sqlite",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-SCHEMA-0002",
        title="Unsafe SQLite Table Rebuilds Skipping the 12-Step Foreign-Key Protocol",
        category="SCHEMA",
        category_slug="schema",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sqlite alter table rebuild",
            "sqlite 12 step migration",
            "PRAGMA foreign_key_check migration",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-SCHEMA-0003",
        title="Table Drop and Rename Removing Dependent Indexes, Triggers, and Views",
        category="SCHEMA",
        category_slug="schema",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite drop table indexes",
            "sqlite_schema inspect triggers",
            "sqlite dependent views migration",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-SYNTAX-0001",
        title="Double-Quoted String Literals Masking Misspelled Column Names",
        category="SYNTAX",
        category_slug="syntax",
        languages=("sqlite",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite string literal quotes",
            "SQLITE_DBCONFIG_DQS_DML",
            "sqlite double quotes identifier",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-CONC-0001",
        title="Deferred Transaction Read-to-Write Upgrade Triggering Immediate SQLITE_BUSY",
        category="CONC",
        category_slug="conc",
        languages=("sqlite",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sqlite begin immediate",
            "sqlite deferred transaction upgrade",
            "SQLITE_BUSY transaction handling",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-CONC-0002",
        title="Zero Default busy_timeout Failing Immediately Under Brief Contention",
        category="CONC",
        category_slug="conc",
        languages=("sqlite",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite busy_timeout",
            "PRAGMA busy_timeout sqlite",
            "sqlite concurrent access timeout",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-CONC-0003",
        title="WAL File Growth and Checkpoint Starvation From Long-Lived Readers",
        category="CONC",
        category_slug="conc",
        languages=("sqlite",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sqlite wal checkpoint",
            "PRAGMA wal_checkpoint truncate",
            "sqlite wal file size management",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-CONC-0004",
        title="Shared-Cache Mode Triggering Table-Level SQLITE_LOCKED Contention",
        category="CONC",
        category_slug="conc",
        languages=("sqlite",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite shared cache mode",
            "SQLITE_LOCKED table lock",
            "sqlite cache=shared uri",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-PERF-0001",
        title="Unnecessary AUTOINCREMENT Overhead and sqlite_sequence Contention",
        category="PERF",
        category_slug="perf",
        languages=("sqlite",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite autoincrement vs integer primary key",
            "sqlite_sequence table",
            "sqlite rowid key generation",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-PERF-0002",
        title="WITHOUT ROWID Write Amplification on Wide Rows and Secondary Indexes",
        category="PERF",
        category_slug="perf",
        languages=("sqlite",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite without rowid",
            "sqlite clustered index table",
            "sqlite junction table design",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-SEC-0001",
        title="Raw User Search Input in FTS5 MATCH Allowing Operator and Column Injection",
        category="SEC",
        category_slug="sec",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sqlite fts5 match",
            "escape fts5 search query",
            "sanitize fts5 user query",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-API-0001",
        title="FTS5 bm25() Sign Convention Returning More Negative Scores for Better Matches",
        category="API",
        category_slug="api",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite fts5 bm25",
            "sqlite fts5 order by rank",
            "fts5 relevance sorting sqlite",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-STORAGE-0001",
        title="Database Corruption From Placing SQLite Files on Network or Cloud-Synced Mounts",
        category="STORAGE",
        category_slug="storage",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sqlite nfs smb network drive",
            "sqlite filesystem placement",
            "sqlite wal shared memory local disk",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-STORAGE-0002",
        title="Copying Live WAL Databases Without VACUUM INTO or the Online Backup API",
        category="STORAGE",
        category_slug="storage",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "backup sqlite database",
            "sqlite vacuum into",
            "sqlite online backup api",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-STORAGE-0003",
        title="URI Read-Only Opens and immutable=1 Hazards on Mutable Databases",
        category="STORAGE",
        category_slug="storage",
        languages=("sqlite",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sqlite uri mode=ro",
            "sqlite immutable=1 uri",
            "open sqlite database read only",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SQLITE-SYS-0001",
        title="Unwritable or Undersized TMPDIR Breaking VACUUM, Sorting, and Index Builds",
        category="SYS",
        category_slug="sys",
        languages=("sqlite",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "sqlite temp directory tmpdir",
            "SQLITE_TMPDIR configuration",
            "sqlite vacuum disk space",
        ),
        expected_license="Public-Domain",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
    ),
)


class TestSqlitePolyglotGuide(unittest.TestCase):
  """Verify polyglot/sqlite.md Idiomatic Design Defaults and Simple English (GH-499)."""

  def test_sqlite_guide_contains_canonical_sections_and_authoritative_links(
      self,
  ) -> None:
    """SQLite guide includes all canonical sections, defaults, and permissive links."""
    self.assertTrue(os.path.isfile(SQLITE_GUIDE_PATH))
    with open(SQLITE_GUIDE_PATH, "r", encoding="utf-8") as handle:
      content = handle.read()

    for required_token in (
        "# Polyglot Stack Guide: SQLite",
        "sqlfluff lint --dialect sqlite",
        "PRAGMA foreign_keys = ON",
        "PRAGMA busy_timeout",
        "PRAGMA journal_mode = WAL",
        "PRAGMA synchronous = NORMAL",
        "STRICT",
        "INTEGER PRIMARY KEY",
        "BEGIN IMMEDIATE",
        "?mode=ro",
        "VACUUM INTO",
        "## Idiomatic Design Defaults",
        "### Per-Connection Pragmas and Initialization",
        "### Tables, Types, and Primary Keys",
        "### Transactions, Concurrency, and WAL Hygiene",
        "### Schema Evolution and Table Rebuilds",
        "### FTS5 Full-Text Search",
        "### Authoritative Lookup Resources",
        "https://www.sqlite.org/quirks.html",
        "https://www.sqlite.org/stricttables.html",
        "https://www.sqlite.org/wal.html",
        "https://www.sqlite.org/foreignkeys.html",
        "https://www.sqlite.org/lang_altertable.html",
        "https://www.sqlite.org/fts5.html",
        "https://www.sqlite.org/howtocorrupt.html",
        "https://www.sqlite.org/uri.html",
        "https://docs.sqlfluff.com/en/stable/reference/dialects.html#sqlite",
    ):
      with self.subTest(required_token=required_token):
        self.assertIn(required_token, content)

  def test_sqlite_guide_idiomatic_defaults_obey_20_word_procedural_limit(
      self,
  ) -> None:
    """Every procedural sentence under Idiomatic Design Defaults is <= 20 words."""
    with open(SQLITE_GUIDE_PATH, "r", encoding="utf-8") as handle:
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
      self.assertNotIn(";", prose, f"sqlite.md:{line_no} contains semicolon")
      self.assertNotIn("\u2014", prose, f"sqlite.md:{line_no} contains em-dash")
      for sent in split_into_sentences(prose):
        checked_sentences += 1
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            20,
            f"sqlite.md:{line_no} exceeds 20-word procedural limit ({wc} words): {sent}",
        )
    self.assertGreater(checked_sentences, 0)


class TestSqliteScarsContracts(unittest.TestCase):
  """Verify all 23 SQLite scars, parent inheritance, metadata, and sync survival (GH-499)."""

  def test_all_sqlite_scar_json_files_match_spec_inventory_and_db_parity(
      self,
  ) -> None:
    """skills/makeflow/data/scars/sqlite/ matches all 23 specs with zero DB drift."""
    self.assertTrue(os.path.isdir(SQLITE_SCARS_DIR))
    disk_files = sorted(
        name for name in os.listdir(SQLITE_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(
        f"{spec.scar_id}.json" for spec in SQLITE_SCAR_SPECS
    )
    self.assertEqual(disk_files, expected_files)

    report = check_scars_db_parity(
        BUNDLED_SCARS_DB,
        DEFAULT_SCARS_JSON_DIR,
        upstream_dir=DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    )
    self.assertTrue(report.in_sync, report.to_dict())

  def test_all_sqlite_scars_pass_readonly_contract_and_falsification(
      self,
  ) -> None:
    """All 23 SQLite scars satisfy schema, validator, and Public-Domain provenance rules."""
    validator = ScarCandidateValidator()
    for spec in SQLITE_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        assert_scar_negative_falsification(
            self, BUNDLED_SCARS_DB, spec.scar_id, validator=validator
        )

  def test_all_sqlite_scars_recall_via_fts5_and_mcp_with_sql_inheritance(
      self,
  ) -> None:
    """query_scars and MCP recall all 23 SQLite scars plus inherited SQL scars without reverse leakage."""
    for spec in SQLITE_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, mode="query_scars"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=15)

      with self.subTest(scar_id=spec.scar_id, mode="mcp"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "sqlite",
                "excludeCategories": ["WORKFLOW"],
                "limit": 15,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    # Verify sqlite inherits Standard SQL parent scars on the real bundled DB.
    inherited_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="NOT IN subquery",
        language="sqlite",
        exclude_categories=["WORKFLOW"],
        limit=15,
    )
    self.assertIn("SCAR-LANG-SQL-DB-0001", [r["id"] for r in inherited_hits])

    # Verify sqlite3 alias transitively inherits both sqlite and sql scars.
    alias_sqlite_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="sqlite wal mode",
        language="sqlite3",
        exclude_categories=["WORKFLOW"],
        limit=15,
    )
    self.assertIn(
        "SCAR-LANG-SQLITE-DB-0002", [r["id"] for r in alias_sqlite_hits]
    )
    alias_sql_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="NOT IN subquery",
        language="sqlite3",
        exclude_categories=["WORKFLOW"],
        limit=15,
    )
    self.assertIn("SCAR-LANG-SQL-DB-0001", [r["id"] for r in alias_sql_hits])

    # Verify Standard SQL queries NEVER pull SQLite-only child scars.
    for sqlite_only_query in ("sqlite wal mode", "sqlite fts5 match", "sqlite busy_timeout"):
      with self.subTest(reverse_leak_query=sqlite_only_query):
        sql_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=sqlite_only_query,
            language="sql",
            exclude_categories=["WORKFLOW"],
            limit=25,
        )
        self.assertEqual(
            [r["id"] for r in sql_hits if r["id"].startswith("SCAR-LANG-SQLITE-")],
            [],
            f"language='sql' must never return SQLite scars for query '{sqlite_only_query}'",
        )

  def test_metadata_detects_sqlite_constructs_without_universal_false_positives(
      self,
  ) -> None:
    """extract_scar_metadata detects SQLite engine markers while leaving universal scars clean."""
    positive_rows = (
        {
            "id": "SCAR-LANG-SQLITE-DB-0001",
            "title": "Enable PRAGMA foreign_keys",
            "wound": "SQLite disables PRAGMA foreign_keys = ON per connection.",
        },
        {
            "id": "SCAR-PERF-0901",
            "title": "WITHOUT ROWID layout",
            "wound": "WITHOUT ROWID duplicates composite keys in secondary indexes.",
        },
        {
            "id": "SCAR-STORAGE-0901",
            "title": "Hot WAL backups",
            "wound": "Use VACUUM INTO instead of copying live WAL files.",
        },
        {
            "id": "SCAR-SYNTAX-0901",
            "title": "Double-quoted string literals",
            "wound": "Legacy SQLITE_DBCONFIG_DQS_DML treats unknown double-quoted columns as strings.",
        },
        {
            "id": "SCAR-SYNTAX-0902",
            "title": "Double-quoted DDL literals",
            "wound": "Disable SQLITE_DBCONFIG_DQS_DDL to reject double-quoted string defaults.",
        },
        {
            "id": "SCAR-CONC-0901",
            "title": "Busy lock contention",
            "wound": "Deferred transaction upgrades return SQLITE_BUSY immediately.",
        },
        {
            "id": "SCAR-STORAGE-0902",
            "title": "Network mount corruption",
            "wound": "Broken advisory locks produce SQLITE_CORRUPT pages.",
        },
    )
    for row in positive_rows:
      with self.subTest(positive_id=row["id"]):
        meta = extract_scar_metadata(row)
        self.assertIn("sqlite", meta["languages"])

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
          "sqlite",
          detected,
          f"Universal scar {row['id']} false-positively matched language 'sqlite'",
      )
    self.assertGreater(universal_checked, 100)

  def test_all_sqlite_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 23 SQLite scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in SQLITE_SCAR_SPECS],
        etag='"mock-sqlite-etag"',
    )


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic contract tests for Database Migrations guide, routing, and universal scars (GH-497).

Verifies skills/makeflow/references/database_migrations.md idiomatic defaults,
permissive reference links, cross-links, dialect-mechanics quarantine,
lib/reference_manuals.py migration manifest routing, and all 16 bundled
universal migration scars (SCAR-SCHEMA-0001..0010, SCAR-DB-0001..0006) in
skills/makeflow/data/scars_registry.db using read-only SQLite URI opens and
isolated TemporaryDirectory copies (SCAR-TEST-0008, SCAR-TEST-0045).
"""

import json
import os
import re
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.reference_manuals import (
    DATABASE_MIGRATIONS_MANUAL,
    resolve_domain_manuals,
    resolve_target_breadcrumbs,
)
from lib.scars.builder import CANONICAL_SCAR_JSON_FIELDS
from lib.scars.candidate import (
    ScarCandidateValidator,
    count_words_in_sentence,
    split_into_sentences,
)
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
)

MIGRATIONS_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "database_migrations.md"
)
UNIVERSAL_SCARS_DIR = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars", "universal"
)

_CONTRACTION_RE = re.compile(
    r"\b(?:don't|doesn't|didn't|won't|can't|isn't|aren't|wasn't|weren't|"
    r"haven't|hasn't|hadn't|wouldn't|shouldn't|couldn't|it's|that's|"
    r"there's|let's|you're|we're|they're)\b",
    re.IGNORECASE,
)

DIALECT_ONLY_TOKENS = (
    "CONCURRENTLY",
    "PRAGMA foreign_keys",
    "TIMESTAMPTZ",
    "ACCESS EXCLUSIVE",
    "busy_timeout",
    "NOT VALID",
)

DATABASE_MIGRATION_SCAR_SPECS = (
    ScarContractSpec(
        scar_id="SCAR-SCHEMA-0001",
        title="Breaking Rolling Deployments With In-Place Column or Table Renames and Drops",
        category="SCHEMA",
        category_slug="schema",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rename column migration",
            "drop unused table",
            "expand and contract migration",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-SCHEMA-0002",
        title="Editing Applied Migration Files and Breaking Checksum Integrity",
        category="SCHEMA",
        category_slug="schema",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "edit existing migration file",
            "migration checksum validation",
            "immutable migration script",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-SCHEMA-0003",
        title="Relying on Destructive Down-Migrations to Reverse Production Schema Changes",
        category="SCHEMA",
        category_slug="schema",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "down migration rollback",
            "alembic downgrade script",
            "forward only database migration",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-SCHEMA-0004",
        title="Shipping Unaudited ORM Auto-Generated Migrations With Implicit Drops or Rebuilds",
        category="SCHEMA",
        category_slug="schema",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "alembic autogenerate",
            "prisma migrate dev",
            "orm schema diff migration",
        ),
        expected_license="MIT",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-SCHEMA-0005",
        title="Tightening Column Types or Constraints Without Pre-Validating Existing Rows",
        category="SCHEMA",
        category_slug="schema",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "add unique constraint migration",
            "alter column type migration",
            "validate existing rows migration",
        ),
        expected_license="MIT",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-SCHEMA-0006",
        title="Adding NOT NULL Columns Without Safe Defaults or Staged Backfills",
        category="SCHEMA",
        category_slug="schema",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "add not null constraint",
            "add required column migration",
            "nullable to not null migration",
        ),
        expected_license="MIT",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-SCHEMA-0007",
        title="Mixing Environment-Specific Seed Data or Test Fixtures Into Schema Migrations",
        category="SCHEMA",
        category_slug="schema",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "database seed data",
            "seed script vs migration",
            "prisma db seed",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-SCHEMA-0008",
        title="Importing Live Application ORM Models Inside Historical Migration Scripts",
        category="SCHEMA",
        category_slug="schema",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "orm model inside migration",
            "alembic data migration script",
            "self contained migration file",
        ),
        expected_license="MIT",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-SCHEMA-0009",
        title="Unmerged Migration Branch Heads and Conflicting Revision Ordering",
        category="SCHEMA",
        category_slug="schema",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "alembic multiple heads",
            "flyway version number conflict",
            "migration ordering deterministic",
        ),
        expected_license="MIT",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-SCHEMA-0010",
        title="Unnamed Constraints Blocking Portable Future Migration Drops and Alters",
        category="SCHEMA",
        category_slug="schema",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "constraint naming convention",
            "explicit foreign key name",
            "drop constraint migration",
        ),
        expected_license="MIT",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-DB-0001",
        title="Combining Schema DDL With Massive Unbatched Data Backfills in One Transaction",
        category="DB",
        category_slug="db",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "backfill new column",
            "chunked data backfill",
            "separate ddl from data migration",
        ),
        expected_license="MIT",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-DB-0002",
        title="Mixing Non-Transactional DDL With Transactional Steps Without Idempotency Guards",
        category="DB",
        category_slug="db",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "non transactional migration",
            "goose no transaction",
            "idempotent migration script",
        ),
        expected_license="MIT",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-DB-0003",
        title="Running Schema Migrations Automatically Across Concurrent Application Replicas at Startup",
        category="DB",
        category_slug="db",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "run migrations on startup",
            "pre deploy migration job",
            "multi replica migration lock",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-DB-0004",
        title="Verifying Migrations Only Against Empty Schemas Instead of Populated Snapshots",
        category="DB",
        category_slug="db",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "test database migration",
            "migration test populated data",
            "shadow database migration check",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-DB-0005",
        title="Executing Schema DDL Migrations Without Bounded Lock and Statement Timeouts",
        category="DB",
        category_slug="db",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "alter table lock timeout",
            "migration statement timeout",
            "ddl lock wait queue",
        ),
        expected_license="MIT",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-DB-0006",
        title="Applying Manual Out-of-Band DDL and Creating Unrecorded Schema Drift",
        category="DB",
        category_slug="db",
        languages=("universal",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "schema drift detection",
            "manual ddl hotfix",
            "flyway validate schema",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        min_keywords=5,
        max_keywords=None,
        forbidden_tokens=DIALECT_ONLY_TOKENS,
    ),
)


class TestDatabaseMigrationsGuideAndRouting(unittest.TestCase):
  """Verify database_migrations.md content, Simple English limits, cross-links, and routing (GH-497)."""

  def test_guide_contains_idiomatic_defaults_and_permissive_links(self) -> None:
    """Database Migrations guide covers all required themes and permissive docs."""
    self.assertTrue(os.path.isfile(MIGRATIONS_GUIDE_PATH))
    with open(MIGRATIONS_GUIDE_PATH, "r", encoding="utf-8") as handle:
      content = handle.read()

    for required_token in (
        "# Database Migrations: Cross-Stack Safety and Idiomatic Design Defaults",
        "migrations/",
        "flyway.conf",
        "liquibase.properties",
        "alembic.ini",
        "prisma/migrations/",
        "drizzle.config.*",
        "## Idiomatic Design Defaults",
        "### Expand-and-Contract Multi-Step Rollouts",
        "### Immutable History and Deterministic Ordering",
        "### Separating Fast Schema DDL From Data Backfills",
        "### Forward-Only Releases, Rollbacks, and ORM Hygiene",
        "### Multi-Replica Deployment and Hermetic Verification",
        "### Authoritative Lookup Resources",
        "https://squawkhq.com/docs/rules",
        "https://alembic.sqlalchemy.org/en/latest/autogenerate.html",
        "https://www.prisma.io/docs/orm/prisma-migrate/workflows/expand-and-contract-pattern",
        "https://github.com/flyway/flyway",
        "https://github.com/liquibase/liquibase",
        "https://github.com/pressly/goose",
        "https://www.postgresql.org/docs/current/ddl-alter.html",
        "https://www.sqlite.org/lang_altertable.html",
    ):
      with self.subTest(required_token=required_token):
        self.assertIn(required_token, content)

  def test_guide_quarantines_dialect_only_mechanics(self) -> None:
    """Database Migrations guide stays engine-agnostic without dialect-only traps."""
    with open(MIGRATIONS_GUIDE_PATH, "r", encoding="utf-8") as handle:
      content_lower = handle.read().lower()

    for dialect_token in DIALECT_ONLY_TOKENS:
      with self.subTest(dialect_token=dialect_token):
        self.assertNotIn(dialect_token.lower(), content_lower)

  def test_guide_idiomatic_defaults_obey_20_word_simple_english_limit(
      self,
  ) -> None:
    """Every procedural sentence under Idiomatic Design Defaults is <= 20 words."""
    with open(MIGRATIONS_GUIDE_PATH, "r", encoding="utf-8") as handle:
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
      self.assertNotIn(";", prose, f"database_migrations.md:{line_no} semicolon")
      self.assertNotIn(
          "\u2014", prose, f"database_migrations.md:{line_no} em-dash"
      )
      self.assertIsNone(
          _CONTRACTION_RE.search(prose),
          f"database_migrations.md:{line_no} contraction: {prose}",
      )
      for sent in split_into_sentences(prose):
        checked_sentences += 1
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            20,
            f"database_migrations.md:{line_no} exceeds 20 words ({wc}): {sent}",
        )
    self.assertGreater(checked_sentences, 0)

  def test_cross_links_present_across_references_and_docs(self) -> None:
    """Required references and docs cross-link database_migrations.md cleanly."""
    targets = (
        "skills/makeflow/references/10_security_and_data_isolation.md",
        "skills/makeflow/references/polyglot/sql.md",
        "skills/makeflow/references/11_polyglot_monorepos.md",
        "docs/polyglot.md",
        "docs/index.md",
    )
    for rel_path in targets:
      with self.subTest(rel_path=rel_path):
        abs_path = os.path.join(REPO_ROOT, rel_path)
        with open(abs_path, "r", encoding="utf-8") as handle:
          self.assertIn("database_migrations.md", handle.read())

  def test_reference_manual_routing_resolves_all_migration_manifests(
      self,
  ) -> None:
    """lib/reference_manuals.py routes every migration manifest marker at T15."""
    with tempfile.TemporaryDirectory() as fake_root:
      expected = os.path.join(
          os.path.abspath(fake_root), DATABASE_MIGRATIONS_MANUAL
      )
      for marker in (
          "migrations/",
          "flyway.conf",
          "liquibase.properties",
          "alembic.ini",
          "prisma/migrations/",
          "drizzle.config.ts",
      ):
        with self.subTest(marker=marker):
          self.assertEqual(
              resolve_domain_manuals([f"app ({marker})"], plugin_root=fake_root),
              (expected,),
          )
          t15 = resolve_target_breadcrumbs(
              "T15",
              plugin_root=fake_root,
              detected_languages=[f"app ({marker})"],
          )
          self.assertIn(expected, t15.companion_manuals)
          self.assertEqual(t15.domain_manuals, (expected,))


class TestDatabaseMigrationsScarsContracts(unittest.TestCase):
  """Verify all 16 universal migration scars, FTS5/MCP recall, and sync survival (GH-497)."""

  def test_all_migration_scar_json_files_have_exact_24_canonical_keys(
      self,
  ) -> None:
    """Each migration scar JSON file exists under universal/ with all 24 canonical keys."""
    self.assertTrue(os.path.isdir(UNIVERSAL_SCARS_DIR))
    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in DATABASE_MIGRATION_SCAR_SPECS:
      json_path = os.path.join(UNIVERSAL_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        self.assertTrue(
            os.path.isfile(json_path), f"Missing scar JSON file: {json_path}"
        )
        with open(json_path, "r", encoding="utf-8") as handle:
          data = json.load(handle)
        self.assertEqual(set(data.keys()), expected_keys)
        self.assertEqual(data["id"], spec.scar_id)
        self.assertEqual(data["languages"], ["universal"])

  def test_all_migration_scars_pass_readonly_contract_and_falsification(
      self,
  ) -> None:
    """All 16 universal migration scars pass schema, validator, and provenance checks."""
    validator = ScarCandidateValidator()
    for spec in DATABASE_MIGRATION_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        assert_scar_negative_falsification(
            self, BUNDLED_SCARS_DB, spec.scar_id, validator=validator
        )

  def test_all_migration_scars_recall_via_fts5_and_mcp_under_universal(
      self,
  ) -> None:
    """query_scars and MCP workflow_query_scars recall every migration scar under universal."""
    for spec in DATABASE_MIGRATION_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, mode="query_scars"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=15)

      with self.subTest(scar_id=spec.scar_id, mode="mcp"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "universal",
                "excludeCategories": ["WORKFLOW"],
                "limit": 15,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

  def test_all_migration_scars_survive_isolated_upstream_sync(self) -> None:
    """SyncSyntheticScarsScript preserves all 16 universal migration scars on a temp copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in DATABASE_MIGRATION_SCAR_SPECS],
        etag='"mock-database-migrations-etag"',
    )


if __name__ == "__main__":
  unittest.main()

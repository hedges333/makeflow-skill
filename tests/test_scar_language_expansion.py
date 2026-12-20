#!/usr/bin/env python3
"""Hermetic unit tests for parent-language scar query expansion (GH-494)."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.db import init_scars_db_schema, query_scars, upsert_scar
from mcp import server as mcp_server


def _make_scar(
    scar_id: str,
    *,
    title: str,
    languages: list[str],
    keywords: list[str],
    applies_when: str = "",
) -> dict:
  """Builds a complete scar dictionary for isolated SQLite test fixtures."""
  return {
      "id": scar_id,
      "title": title,
      "category": "ARCH",
      "wound": f"Failure wound for {scar_id}.",
      "trap": f"False assumption for {scar_id}.",
      "circuit_breaker": "",
      "reflex": f"Permanent reflex for {scar_id}.",
      "socratic_probe": f"Did you verify {scar_id}?",
      "source": "local",
      "languages": languages,
      "keywords": keywords,
      "applies_when": applies_when,
      "workflow_phases": ["Target 30: tdd"],
  }


class TestExpandQueryLanguages(unittest.TestCase):
  """Tests LANGUAGE_QUERY_PARENTS and cycle-safe expand_query_languages() (GH-494)."""

  def test_canonical_parent_table_is_immutable_and_matches_superset_rules(
      self,
  ) -> None:
    """Verifies LANGUAGE_QUERY_PARENTS maps only true supersets and rejects mutation."""
    from lib.scars.ontology import LANGUAGE_QUERY_PARENTS

    self.assertEqual(LANGUAGE_QUERY_PARENTS["typescript"], ("javascript",))
    self.assertEqual(LANGUAGE_QUERY_PARENTS["cpp"], ("c",))
    self.assertEqual(LANGUAGE_QUERY_PARENTS["sqlite"], ("sql",))
    self.assertEqual(LANGUAGE_QUERY_PARENTS["sqlite3"], ("sqlite",))
    self.assertEqual(LANGUAGE_QUERY_PARENTS["postgresql"], ("sql",))
    for pg_alias in ("postgres", "pg", "plpgsql", "psql"):
      self.assertEqual(LANGUAGE_QUERY_PARENTS[pg_alias], ("postgresql",))
    self.assertEqual(LANGUAGE_QUERY_PARENTS["dotnet"], ("csharp",))
    self.assertEqual(LANGUAGE_QUERY_PARENTS[".net"], ("dotnet",))
    for independent in (
        "javascript",
        "c",
        "csharp",
        "sql",
        "java",
        "kotlin",
        "scala",
        "r",
        "julia",
        "lua",
        "bash",
        "python",
    ):
      self.assertNotIn(independent, LANGUAGE_QUERY_PARENTS)
    with self.assertRaises(TypeError):
      LANGUAGE_QUERY_PARENTS["ruby"] = ("c",)  # type: ignore[index]

  def test_expand_query_languages_handles_direct_independent_and_empty(
      self,
  ) -> None:
    """Verifies direct superset expansion, independent languages, and blank inputs."""
    from lib.scars.ontology import expand_query_languages

    self.assertEqual(
        expand_query_languages("typescript"), ("typescript", "javascript")
    )
    self.assertEqual(
        expand_query_languages("  TypeScript  "), ("typescript", "javascript")
    )
    self.assertEqual(expand_query_languages("cpp"), ("cpp", "c"))
    self.assertEqual(expand_query_languages("CPP"), ("cpp", "c"))
    self.assertEqual(expand_query_languages("sqlite"), ("sqlite", "sql"))
    self.assertEqual(expand_query_languages("  SQLite  "), ("sqlite", "sql"))
    self.assertEqual(
        expand_query_languages("sqlite3"), ("sqlite3", "sqlite", "sql")
    )
    self.assertEqual(
        expand_query_languages("postgresql"), ("postgresql", "sql")
    )
    self.assertEqual(
        expand_query_languages("  PostgreSQL  "), ("postgresql", "sql")
    )
    for pg_alias in ("postgres", "pg", "plpgsql", "psql"):
      self.assertEqual(
          expand_query_languages(pg_alias), (pg_alias, "postgresql", "sql")
      )
    self.assertEqual(expand_query_languages("dotnet"), ("dotnet", "csharp"))
    self.assertEqual(expand_query_languages("  DotNet  "), ("dotnet", "csharp"))
    self.assertEqual(
        expand_query_languages(".net"), (".net", "dotnet", "csharp")
    )
    self.assertEqual(
        expand_query_languages("  .NET  "), (".net", "dotnet", "csharp")
    )
    for independent in (
        "javascript",
        "c",
        "csharp",
        "sql",
        "java",
        "kotlin",
        "scala",
        "r",
        "julia",
        "lua",
        "bash",
    ):
      with self.subTest(language=independent):
        self.assertEqual(expand_query_languages(independent), (independent,))
    self.assertEqual(expand_query_languages(""), ())
    self.assertEqual(expand_query_languages("   "), ())

  def test_expand_query_languages_supports_transitive_chains_and_cycle_safety(
      self,
  ) -> None:
    """Verifies transitive dialect inheritance, diamond deduplication, and cycle termination."""
    from lib.scars.ontology import expand_query_languages

    dialect_map = {
        "plpgsql": ("sql",),
        "sql": ("ansi_sql",),
    }
    self.assertEqual(
        expand_query_languages("plpgsql", parents_map=dialect_map),
        ("plpgsql", "sql", "ansi_sql"),
    )

    diamond_map = {
        "a": ("b", "c"),
        "b": ("d",),
        "c": ("d",),
    }
    self.assertEqual(
        expand_query_languages("a", parents_map=diamond_map),
        ("a", "b", "c", "d"),
    )

    cyclic_map = {
        "alpha": ("beta",),
        "beta": ("alpha",),
        "self_loop": ("self_loop",),
    }
    self.assertEqual(
        expand_query_languages("alpha", parents_map=cyclic_map),
        ("alpha", "beta"),
    )
    self.assertEqual(
        expand_query_languages("self_loop", parents_map=cyclic_map),
        ("self_loop",),
    )


class TestQueryScarsLanguageExpansion(unittest.TestCase):
  """Tests SQLite query_scars() and MCP workflow_query_scars parent-language expansion (GH-494)."""

  def _seed_polyglot_db(self, db_path: str) -> None:
    """Seeds an isolated SQLite DB with distinct per-language scars."""
    rows = [
        _make_scar(
            "SCAR-LANG-TYPESCRIPT-ARCH-0001",
            title="TypeScript strict null check",
            languages=["typescript"],
            keywords=["sharedtoken", "ts_only"],
        ),
        _make_scar(
            "SCAR-LANG-JAVASCRIPT-ARCH-0001",
            title="JavaScript prototype pollution guard",
            languages=["javascript"],
            keywords=["sharedtoken", "js_only"],
        ),
        _make_scar(
            "SCAR-LANG-CPP-ARCH-0001",
            title="C++ RAII ownership invariant",
            languages=["cpp"],
            keywords=["sharedtoken", "cpp_only"],
        ),
        _make_scar(
            "SCAR-LANG-C-ARCH-0001",
            title="C null-terminated buffer length guard",
            languages=["c"],
            keywords=["sharedtoken", "c_only"],
        ),
        _make_scar(
            "SCAR-LANG-CSHARP-ARCH-0001",
            title="C# disposable stream guard",
            languages=["csharp"],
            keywords=["sharedtoken", "csharp_only"],
        ),
        _make_scar(
            "SCAR-LANG-DOTNET-ARCH-0001",
            title=".NET IHttpClientFactory lifetime guard",
            languages=["dotnet"],
            keywords=["sharedtoken", "dotnet_only"],
        ),
        _make_scar(
            "SCAR-LANG-KOTLIN-ARCH-0001",
            title="Kotlin coroutine cancellation guard",
            languages=["kotlin"],
            keywords=["sharedtoken", "kotlin_only"],
        ),
        _make_scar(
            "SCAR-LANG-SQL-ARCH-0001",
            title="Standard SQL portable anti-join guard",
            languages=["sql"],
            keywords=["sharedtoken", "sql_only"],
        ),
        _make_scar(
            "SCAR-LANG-SQLITE-ARCH-0001",
            title="SQLite WAL mode busy_timeout guard",
            languages=["sqlite"],
            keywords=["sharedtoken", "sqlite_only"],
        ),
        _make_scar(
            "SCAR-LANG-POSTGRESQL-ARCH-0001",
            title="PostgreSQL CONCURRENTLY index lock guard",
            languages=["postgresql"],
            keywords=["sharedtoken", "postgresql_only"],
        ),
    ]
    for row in rows:
      upsert_scar(db_path, row)

  def test_query_scars_expands_typescript_and_cpp_without_reverse_leakage(
      self,
  ) -> None:
    """Verifies LIKE and FTS5 scar queries inherit parent language scars cleanly."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "scars_test.db")
      self._seed_polyglot_db(db_path)

      # Filter-only (LIKE path)
      ts_ids = {r["id"] for r in query_scars(db_path, language="typescript")}
      self.assertEqual(
          ts_ids,
          {
              "SCAR-LANG-TYPESCRIPT-ARCH-0001",
              "SCAR-LANG-JAVASCRIPT-ARCH-0001",
          },
      )

      js_ids = {r["id"] for r in query_scars(db_path, language="javascript")}
      self.assertEqual(js_ids, {"SCAR-LANG-JAVASCRIPT-ARCH-0001"})

      cpp_ids = {r["id"] for r in query_scars(db_path, language="cpp")}
      self.assertEqual(
          cpp_ids,
          {
              "SCAR-LANG-CPP-ARCH-0001",
              "SCAR-LANG-C-ARCH-0001",
          },
      )

      c_ids = {r["id"] for r in query_scars(db_path, language="c")}
      self.assertEqual(c_ids, {"SCAR-LANG-C-ARCH-0001"})

      kt_ids = {r["id"] for r in query_scars(db_path, language="kotlin")}
      self.assertEqual(kt_ids, {"SCAR-LANG-KOTLIN-ARCH-0001"})

      sqlite_ids = {r["id"] for r in query_scars(db_path, language="sqlite")}
      self.assertEqual(
          sqlite_ids,
          {
              "SCAR-LANG-SQLITE-ARCH-0001",
              "SCAR-LANG-SQL-ARCH-0001",
          },
      )

      sqlite3_ids = {r["id"] for r in query_scars(db_path, language="sqlite3")}
      self.assertEqual(
          sqlite3_ids,
          {
              "SCAR-LANG-SQLITE-ARCH-0001",
              "SCAR-LANG-SQL-ARCH-0001",
          },
      )

      sql_ids = {r["id"] for r in query_scars(db_path, language="sql")}
      self.assertEqual(sql_ids, {"SCAR-LANG-SQL-ARCH-0001"})

      for pg_lang in ("postgresql", "postgres", "pg", "plpgsql", "psql"):
        with self.subTest(pg_lang=pg_lang):
          pg_ids = {r["id"] for r in query_scars(db_path, language=pg_lang)}
          self.assertEqual(
              pg_ids,
              {
                  "SCAR-LANG-POSTGRESQL-ARCH-0001",
                  "SCAR-LANG-SQL-ARCH-0001",
              },
          )

      for dotnet_lang in ("dotnet", ".net"):
        with self.subTest(dotnet_lang=dotnet_lang):
          dotnet_ids = {
              r["id"] for r in query_scars(db_path, language=dotnet_lang)
          }
          self.assertEqual(
              dotnet_ids,
              {
                  "SCAR-LANG-DOTNET-ARCH-0001",
                  "SCAR-LANG-CSHARP-ARCH-0001",
              },
          )
      csharp_ids = {r["id"] for r in query_scars(db_path, language="csharp")}
      self.assertEqual(csharp_ids, {"SCAR-LANG-CSHARP-ARCH-0001"})

      # FTS5 keyword + language filter path
      fts_ts_ids = {
          r["id"]
          for r in query_scars(
              db_path, query="sharedtoken", language="typescript"
          )
      }
      self.assertEqual(
          fts_ts_ids,
          {
              "SCAR-LANG-TYPESCRIPT-ARCH-0001",
              "SCAR-LANG-JAVASCRIPT-ARCH-0001",
          },
      )
      fts_js_ids = {
          r["id"]
          for r in query_scars(
              db_path, query="sharedtoken", language="javascript"
          )
      }
      self.assertEqual(fts_js_ids, {"SCAR-LANG-JAVASCRIPT-ARCH-0001"})

      fts_cpp_ids = {
          r["id"]
          for r in query_scars(db_path, query="sharedtoken", language="cpp")
      }
      self.assertEqual(
          fts_cpp_ids,
          {
              "SCAR-LANG-CPP-ARCH-0001",
              "SCAR-LANG-C-ARCH-0001",
          },
      )
      fts_c_ids = {
          r["id"]
          for r in query_scars(db_path, query="sharedtoken", language="c")
      }
      self.assertEqual(fts_c_ids, {"SCAR-LANG-C-ARCH-0001"})

      fts_sqlite_ids = {
          r["id"]
          for r in query_scars(db_path, query="sharedtoken", language="sqlite")
      }
      self.assertEqual(
          fts_sqlite_ids,
          {
              "SCAR-LANG-SQLITE-ARCH-0001",
              "SCAR-LANG-SQL-ARCH-0001",
          },
      )
      fts_sql_ids = {
          r["id"]
          for r in query_scars(db_path, query="sharedtoken", language="sql")
      }
      self.assertEqual(fts_sql_ids, {"SCAR-LANG-SQL-ARCH-0001"})

      for pg_lang in ("postgresql", "postgres", "pg", "plpgsql", "psql"):
        with self.subTest(fts_pg_lang=pg_lang):
          fts_pg_ids = {
              r["id"]
              for r in query_scars(
                  db_path, query="sharedtoken", language=pg_lang
              )
          }
          self.assertEqual(
              fts_pg_ids,
              {
                  "SCAR-LANG-POSTGRESQL-ARCH-0001",
                  "SCAR-LANG-SQL-ARCH-0001",
              },
          )

      for dotnet_lang in ("dotnet", ".net"):
        with self.subTest(fts_dotnet_lang=dotnet_lang):
          fts_dotnet_ids = {
              r["id"]
              for r in query_scars(
                  db_path, query="sharedtoken", language=dotnet_lang
              )
          }
          self.assertEqual(
              fts_dotnet_ids,
              {
                  "SCAR-LANG-DOTNET-ARCH-0001",
                  "SCAR-LANG-CSHARP-ARCH-0001",
              },
          )
      fts_csharp_ids = {
          r["id"]
          for r in query_scars(db_path, query="sharedtoken", language="csharp")
      }
      self.assertEqual(fts_csharp_ids, {"SCAR-LANG-CSHARP-ARCH-0001"})

  def test_mcp_workflow_query_scars_inherits_parent_language_scars(
      self,
  ) -> None:
    """Verifies MCP workflow_query_scars exposes parent-language expansion end-to-end."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "mcp_scars_test.db")
      self._seed_polyglot_db(db_path)

      resp = mcp_server.handle_tools_call(
          91,
          "workflow_query_scars",
          {
              "language": "typescript",
              "dbPath": db_path,
              "refreshLoaded": True,
              "workspaceDir": tmpdir,
          },
      )
      self.assertFalse(resp["result"].get("isError"), resp)
      data = json.loads(resp["result"]["content"][0]["text"])
      returned_ids = {s["id"] for s in data["scars"]}
      self.assertEqual(
          returned_ids,
          {
              "SCAR-LANG-TYPESCRIPT-ARCH-0001",
              "SCAR-LANG-JAVASCRIPT-ARCH-0001",
          },
      )

      sqlite_resp = mcp_server.handle_tools_call(
          92,
          "workflow_query_scars",
          {
              "language": "sqlite",
              "dbPath": db_path,
              "refreshLoaded": True,
              "workspaceDir": tmpdir,
          },
      )
      self.assertFalse(sqlite_resp["result"].get("isError"), sqlite_resp)
      sqlite_data = json.loads(sqlite_resp["result"]["content"][0]["text"])
      self.assertEqual(
          {s["id"] for s in sqlite_data["scars"]},
          {
              "SCAR-LANG-SQLITE-ARCH-0001",
              "SCAR-LANG-SQL-ARCH-0001",
          },
      )

      sql_resp = mcp_server.handle_tools_call(
          93,
          "workflow_query_scars",
          {
              "language": "sql",
              "dbPath": db_path,
              "refreshLoaded": True,
              "workspaceDir": tmpdir,
          },
      )
      self.assertFalse(sql_resp["result"].get("isError"), sql_resp)
      sql_data = json.loads(sql_resp["result"]["content"][0]["text"])
      self.assertEqual(
          {s["id"] for s in sql_data["scars"]},
          {"SCAR-LANG-SQL-ARCH-0001"},
      )

      pg_resp = mcp_server.handle_tools_call(
          94,
          "workflow_query_scars",
          {
              "language": "postgresql",
              "dbPath": db_path,
              "refreshLoaded": True,
              "workspaceDir": tmpdir,
          },
      )
      self.assertFalse(pg_resp["result"].get("isError"), pg_resp)
      pg_data = json.loads(pg_resp["result"]["content"][0]["text"])
      self.assertEqual(
          {s["id"] for s in pg_data["scars"]},
          {
              "SCAR-LANG-POSTGRESQL-ARCH-0001",
              "SCAR-LANG-SQL-ARCH-0001",
          },
      )

      dotnet_resp = mcp_server.handle_tools_call(
          95,
          "workflow_query_scars",
          {
              "language": "dotnet",
              "dbPath": db_path,
              "refreshLoaded": True,
              "workspaceDir": tmpdir,
          },
      )
      self.assertFalse(dotnet_resp["result"].get("isError"), dotnet_resp)
      dotnet_data = json.loads(dotnet_resp["result"]["content"][0]["text"])
      self.assertEqual(
          {s["id"] for s in dotnet_data["scars"]},
          {
              "SCAR-LANG-DOTNET-ARCH-0001",
              "SCAR-LANG-CSHARP-ARCH-0001",
          },
      )

      csharp_resp = mcp_server.handle_tools_call(
          96,
          "workflow_query_scars",
          {
              "language": "csharp",
              "dbPath": db_path,
              "refreshLoaded": True,
              "workspaceDir": tmpdir,
          },
      )
      self.assertFalse(csharp_resp["result"].get("isError"), csharp_resp)
      csharp_data = json.loads(csharp_resp["result"]["content"][0]["text"])
      self.assertEqual(
          {s["id"] for s in csharp_data["scars"]},
          {"SCAR-LANG-CSHARP-ARCH-0001"},
      )

  def test_legacy_unpopulated_languages_column_fallback_expands_parents(
      self,
  ) -> None:
    """Verifies empty-languages fallback expands parents without '%c%' prose leakage (GH-494)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "legacy_scars_test.db")
      conn = sqlite3.connect(db_path)
      try:
        init_scars_db_schema(conn)
        legacy_rows = [
            (
                "SCAR-ARCH-0999",
                "Legacy JavaScript closure trap",
                "JavaScript event loops",
                "Use let or const bindings.",
            ),
            (
                "SCAR-ARCH-0998",
                "C buffer length guard",
                "C pointer arithmetic",
                "Pass explicit buffer lengths.",
            ),
            (
                "SCAR-ARCH-0997",
                "C++ RAII ownership guard",
                "cpp memory safety",
                "Bind handles to RAII objects.",
            ),
            (
                "SCAR-ARCH-0996",
                "C# disposable stream guard",
                "C# file handles",
                "Wrap streams in using blocks.",
            ),
        ]
        for scar_id, title, applies_when, reflex in legacy_rows:
          conn.execute(
              "INSERT INTO scars (id, title, category, category_slug, visibility, "
              "workflow_phases, ss_targets, mf_targets, applies_when, graduation_status, "
              "wound, trap, circuit_breaker, reflex, socratic_probe, source, "
              "keywords, languages, frameworks, diagnostic_codes, active, vetted, lifecycle) "
              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 'active')",
              (
                  scar_id,
                  title,
                  "ARCH",
                  "arch",
                  "public",
                  '["Target 30: tdd"]',
                  "[]",
                  "[30]",
                  applies_when,
                  "",
                  "Legacy wound.",
                  "Legacy trap.",
                  "",
                  reflex,
                  "Did you apply the guard?",
                  "local",
                  "[]",
                  "[]",
                  "[]",
                  "[]",
              ),
          )
        conn.commit()
      finally:
        conn.close()

      ts_ids = {r["id"] for r in query_scars(db_path, language="typescript")}
      self.assertEqual(ts_ids, {"SCAR-ARCH-0999"})

      cpp_ids = {r["id"] for r in query_scars(db_path, language="cpp")}
      self.assertEqual(cpp_ids, {"SCAR-ARCH-0998", "SCAR-ARCH-0997"})

      c_ids = {r["id"] for r in query_scars(db_path, language="c")}
      self.assertEqual(c_ids, {"SCAR-ARCH-0998"})

  def test_legacy_schema_without_languages_column_expands_parents_safely(
      self,
  ) -> None:
    """Verifies caps['has_languages']==False branch avoids single-char prose leakage (GH-494)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "legacy_no_lang_col.db")
      conn = sqlite3.connect(db_path)
      try:
        conn.execute(
            "CREATE TABLE scars ("
            "id TEXT PRIMARY KEY, title TEXT, category TEXT, category_slug TEXT, "
            "visibility TEXT, workflow_phases TEXT, applies_when TEXT, "
            "graduation_status TEXT, wound TEXT, trap TEXT, circuit_breaker TEXT, "
            "reflex TEXT, socratic_probe TEXT, active INTEGER DEFAULT 1)"
        )
        legacy_rows = [
            (
                "SCAR-LEG-0001",
                "Legacy JavaScript closure trap",
                "JavaScript event loops",
                "Use let or const bindings.",
            ),
            (
                "SCAR-LEG-0002",
                "C buffer length guard",
                "C pointer arithmetic",
                "Pass explicit buffer lengths.",
            ),
            (
                "SCAR-LEG-0003",
                "C++ RAII ownership guard",
                "cpp memory safety",
                "Bind handles to RAII objects.",
            ),
            (
                "SCAR-LEG-0004",
                "C# disposable stream guard",
                "C# file handles",
                "Wrap streams in using blocks.",
            ),
        ]
        for scar_id, title, applies_when, reflex in legacy_rows:
          conn.execute(
              "INSERT INTO scars (id, title, category, category_slug, visibility, "
              "workflow_phases, applies_when, graduation_status, wound, trap, "
              "circuit_breaker, reflex, socratic_probe, active) "
              "VALUES (?, ?, 'ARCH', 'arch', 'public', '[\"Target 30: tdd\"]', "
              "?, '', 'Legacy wound.', 'Legacy trap.', '', ?, 'Did you verify?', 1)",
              (scar_id, title, applies_when, reflex),
          )
        conn.commit()
      finally:
        conn.close()

      ts_ids = {r["id"] for r in query_scars(db_path, language="typescript")}
      self.assertEqual(ts_ids, {"SCAR-LEG-0001"})

      cpp_ids = {r["id"] for r in query_scars(db_path, language="cpp")}
      self.assertEqual(cpp_ids, {"SCAR-LEG-0002", "SCAR-LEG-0003"})

      c_ids = {r["id"] for r in query_scars(db_path, language="c")}
      self.assertEqual(c_ids, {"SCAR-LEG-0002"})


if __name__ == "__main__":
  unittest.main()

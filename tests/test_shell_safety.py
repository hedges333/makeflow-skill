#!/usr/bin/env python3
"""Unit tests for POSIX line continuation handling in lib/guards/shell_safety.py (GH-279)."""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

import lib.guards.shell_safety as shell_safety  # noqa: E402


class TestShellSafetyLineContinuations(unittest.TestCase):
  """Tests POSIX backslash-newline stripping across quoting and comment contexts (GH-279)."""

  def test_strip_line_continuations_unquoted_lf_and_crlf(self):
    """Strips unquoted LF and CRLF line continuations including mid-word joins (GH-279)."""
    strip = shell_safety._strip_line_continuations
    self.assertEqual(
        strip("echo ok && \\\nmake -f .workflow/state/Makefile commit APPROVED=1"),
        "echo ok && make -f .workflow/state/Makefile commit APPROVED=1",
    )
    self.assertEqual(
        strip(
            "echo ok && \\\r\nmake -f .workflow/state/Makefile commit APPROVED=1"
        ),
        "echo ok && make -f .workflow/state/Makefile commit APPROVED=1",
    )
    self.assertEqual(strip("gi\\\nt reset --hard"), "git reset --hard")
    self.assertEqual(
        strip("ps\\\r\nql -h prod.db.internal myapp"),
        "psql -h prod.db.internal myapp",
    )
    self.assertEqual(strip("echo \\\n\\\nhello"), "echo hello")
    self.assertEqual(strip("echo trailing\\"), "echo trailing\\")

  def test_strip_line_continuations_double_quoted_stripped_and_single_quoted_preserved(
      self,
  ):
    """Strips continuations inside double quotes and preserves single and ANSI-C quotes (GH-279)."""
    strip = shell_safety._strip_line_continuations
    self.assertEqual(strip('echo "foo\\\nbar"'), 'echo "foobar"')
    self.assertEqual(strip('echo "foo\\\r\nbar"'), 'echo "foobar"')
    self.assertEqual(strip("echo 'a\\\nb'"), "echo 'a\\\nb'")
    self.assertEqual(strip("echo 'a\\\r\nb'"), "echo 'a\\\r\nb'")
    self.assertEqual(strip("echo $'a\\\nb'"), "echo $'a\\\nb'")
    self.assertEqual(strip("echo $'a\\\r\nb'"), "echo $'a\\\r\nb'")
    self.assertEqual(
        strip("echo $'a\\'b\\\nc' && \\\ngit status"),
        "echo $'a\\'b\\\nc' && git status",
    )

    # End-to-end preprocessing and tokenization preserve literal single/ANSI-C text.
    self.assertEqual(
        shell_safety._tokenize_subcommand(
            shell_safety._preprocess_shell("echo 'a\\\nb'")
        ),
        [["echo", "a\\\nb"]],
    )
    self.assertEqual(
        shell_safety._tokenize_subcommand(
            shell_safety._preprocess_shell("echo $'a\\\nb'")
        ),
        [["echo", "a\\\nb"]],
    )
    self.assertEqual(
        shell_safety._tokenize_subcommand(
            shell_safety._preprocess_shell('echo "foo\\\nbar"')
        ),
        [["echo", "foobar"]],
    )

  def test_strip_line_continuations_even_and_odd_backslash_runs(self):
    """Distinguishes even escaped-backslash newlines from odd continuation runs (GH-279)."""
    strip = shell_safety._strip_line_continuations
    # Even (2 backslashes): literal \\ followed by real newline separator.
    self.assertEqual(
        strip("echo ok\\\\\ngit reset --hard"),
        "echo ok\\\\\ngit reset --hard",
    )
    self.assertEqual(
        strip("echo ok\\\\\r\ngit reset --hard"),
        "echo ok\\\\\r\ngit reset --hard",
    )
    self.assertEqual(
        strip('echo "foo\\\\\nbar"'),
        'echo "foo\\\\\nbar"',
    )
    # Odd (3 backslashes): literal \\ followed by stripped line continuation.
    self.assertEqual(
        strip("echo ok\\\\\\\ngit reset --hard"),
        "echo ok\\\\git reset --hard",
    )
    self.assertEqual(
        strip("echo ok\\\\\\\r\ngit reset --hard"),
        "echo ok\\\\git reset --hard",
    )
    self.assertEqual(
        strip('echo "foo\\\\\\\nbar"'),
        'echo "foo\\\\bar"',
    )

    # Subcommand expansion splits on real newline after even backslashes,
    # and joins onto one command after odd backslashes.
    self.assertEqual(
        shell_safety._expand_shell_subcommands("echo ok\\\\\ngit reset --hard"),
        ["echo ok\\\\", "git reset --hard"],
    )
    self.assertEqual(
        shell_safety._expand_shell_subcommands(
            "echo ok\\\\\\\ngit reset --hard"
        ),
        ["echo ok\\\\git reset --hard"],
    )

  def test_preprocess_and_expand_comment_anti_bypass_and_midword_hash(self):
    """Terminates # comments at newline even after backslash and keeps mid-word # (GH-279, SCAR-SH-0003)."""
    # Trailing backslash inside a # comment must NEVER swallow the next line.
    self.assertEqual(
        shell_safety._expand_shell_subcommands(
            "# comment \\\ngit reset --hard"
        ),
        ["git reset --hard"],
    )
    self.assertEqual(
        shell_safety._expand_shell_subcommands(
            "# comment \\\r\ngit reset --hard"
        ),
        ["git reset --hard"],
    )

    # Mid-word # directly after a stripped continuation is literal, not a comment.
    self.assertEqual(
        shell_safety._preprocess_shell("echo ok\\\n#notcomment"),
        "echo ok#notcomment",
    )
    self.assertEqual(
        shell_safety._tokenize_subcommand(
            shell_safety._preprocess_shell("echo ok\\\n#notcomment")
        ),
        [["echo", "ok#notcomment"]],
    )

    # Word-start # after whitespace and stripped continuation starts a real comment.
    self.assertEqual(
        shell_safety._expand_shell_subcommands(
            "echo ok \\\n#comment\ngit reset --hard"
        ),
        ["echo ok", "git reset --hard"],
    )

  def test_tokenize_subcommand_direct_calls_and_unclosed_quote_fallback(self):
    """Strips continuations on direct _tokenize_subcommand calls and malformed-quote fallback (GH-279)."""
    self.assertEqual(
        shell_safety._tokenize_subcommand(
            "\\\nmake -f .workflow/state/Makefile commit APPROVED=1"
        ),
        [["make", "-f", ".workflow/state/Makefile", "commit", "APPROVED=1"]],
    )
    self.assertEqual(
        shell_safety._tokenize_subcommand("\\\r\ngit reset --hard"),
        [["git", "reset", "--hard"]],
    )
    self.assertEqual(
        shell_safety._tokenize_subcommand("echo 'a\\\nb'"),
        [["echo", "a\\\nb"]],
    )
    self.assertEqual(
        shell_safety._tokenize_subcommand('echo "foo\\\nbar"'),
        [["echo", "foobar"]],
    )
    unclosed_groups = shell_safety._tokenize_subcommand(
        'echo "unterminated && \\\ngit reset --hard'
    )
    self.assertIn(["git", "reset", "--hard"], unclosed_groups)

  def test_database_safety_across_line_continuations(self):
    """Blocks production DB commands split across LF and CRLF continuations (GH-279)."""
    for bad_cmd in (
        "ps\\\nql -h prod.db.internal myapp",
        "ps\\\r\nql -h prod.db.internal myapp",
        "echo ok && \\\npsql -h prod.db.internal myapp",
        "echo ok && \\\r\npsql -h prod.db.internal myapp",
    ):
      hook_ok, _ = shell_safety.evaluate_database_safety(bad_cmd, {})
      mcp_ok, _ = shell_safety.evaluate_mcp_database_safety(bad_cmd, {})
      self.assertFalse(hook_ok, f"Expected Hook DB deny for {bad_cmd!r}")
      self.assertFalse(mcp_ok, f"Expected MCP DB deny for {bad_cmd!r}")

    safe_cmd = "psql -h localhost \\\nmyapp_test"
    cfg = {"testDatabases": ["myapp_test"]}
    self.assertTrue(shell_safety.evaluate_database_safety(safe_cmd, cfg)[0])
    self.assertTrue(
        shell_safety.evaluate_mcp_database_safety(safe_cmd, cfg)[0]
    )


class TestDatabaseSafetyTargetParsing(unittest.TestCase):
  """Tests connection-target database safety parsing and payload scrubbing (GH-384)."""

  def _assert_both_allowed(self, cmd, db_cfg=None):
    hook_ok, hook_reason = shell_safety.evaluate_database_safety(cmd, db_cfg)
    mcp_ok, mcp_reason = shell_safety.evaluate_mcp_database_safety(cmd, db_cfg)
    self.assertTrue(
        hook_ok, f"Expected Hook allow for {cmd!r}, got deny: {hook_reason}"
    )
    self.assertTrue(
        mcp_ok, f"Expected MCP allow for {cmd!r}, got deny: {mcp_reason}"
    )

  def _assert_both_blocked(self, cmd, db_cfg=None):
    hook_ok, hook_reason = shell_safety.evaluate_database_safety(cmd, db_cfg)
    mcp_ok, mcp_reason = shell_safety.evaluate_mcp_database_safety(cmd, db_cfg)
    self.assertFalse(
        hook_ok, f"Expected Hook deny for {cmd!r}, got allow: {hook_reason}"
    )
    self.assertFalse(
        mcp_ok, f"Expected MCP deny for {cmd!r}, got allow: {mcp_reason}"
    )

  def test_allows_local_db_cli_queries_mentioning_production_in_payloads(self):
    """Allows non-production CLI targets whose SQL, flags, or prose mention prod/production (GH-384)."""
    for safe_cmd in (
        'sqlite3 skills/makeflow/data/scars_registry.db "SELECT id FROM scars WHERE wound LIKE \'%production outage%\'"',
        'sqlite3 -readonly skills/makeflow/data/scars_registry.db "SELECT \'prod\', \'production\'"',
        'sqlite3 -cmd ".mode json" skills/makeflow/data/scars_registry.db "SELECT \'live production deployment\'"',
        'sqlite3 local.db "SELECT \'https://production.example.com\', \'ops@prod.example.com\'"',
        'psql -h localhost myapp_dev -c "SELECT \'production outage\'"',
        'psql --host=127.0.0.1 --dbname=myapp_dev --command="SELECT prod, \'https://prod.example.com\' FROM notes"',
        "psql -h localhost myapp_dev -v note='production outage' -c 'SELECT 1'",
        'psql "postgresql://prod_user:secret@localhost:5432/myapp_dev" -c "SELECT \'production\'"',
        'mysql -h localhost app_dev -e "SELECT \'production outage\'"',
        'mariadb -u root -D app_dev --execute="SELECT \'prod\'"',
        'mongosh "mongodb://localhost:27017/app_dev" --eval "db.notes.insertOne({text: \'production outage\'})"',
        'redis-cli -h localhost SET note "live production deployment"',
        'sqlcmd -S localhost -d app_dev -Q "SELECT \'production\'"',
        'alembic revision -m "fix production schema"',
        'DATABASE_URL=postgresql://user:pass@localhost:5432/myapp_dev psql -c "SELECT \'production\'"',
        'PGDATABASE=myapp_dev PGHOST=localhost psql -c "SELECT \'production outage\'"',
        'NOTE="production outage" sqlite3 local.db "SELECT 1"',
    ):
      self._assert_both_allowed(safe_cmd, {})

  def test_blocks_production_targets_across_cli_flags_uris_and_env_vars(self):
    """Strictly blocks prod/production hosts, URIs, DB names, env vars, prodHosts, and prodDatabases (GH-384)."""
    for bad_cmd in (
        'sqlite3 prod.db "SELECT 1"',
        'sqlite3 /var/data/production/app.db "SELECT 1"',
        'sqlite3 -readonly -cmd ".headers on" prod.db "SELECT 1"',
        'sqlite3 "file:production.db?mode=ro" "SELECT 1"',
        'psql -h prod.db.internal myapp_dev -c "SELECT 1"',
        "psql --host=production.db.internal myapp_dev",
        'psql -h localhost -d myapp_prod -c "SELECT 1"',
        "psql -h localhost --dbname=production",
        'psql "postgresql://user:pass@prod.db.internal:5432/myapp_dev"',
        'psql "postgresql://user:pass@localhost:5432/myapp_prod"',
        'psql "host=prod.db.internal dbname=myapp_dev"',
        'psql "host=localhost dbname=production"',
        "pg_dump -h localhost myapp_prod",
        "pg_restore -d myapp_prod dump.sql",
        'mysql -h prod.mysql.internal app_dev -e "SELECT 1"',
        'mysql -h localhost -D app_prod -e "SELECT 1"',
        "mariadb -u root myapp_prod",
        "mysqldump -h localhost --databases app_dev app_prod",
        'mongosh "mongodb://prod.mongo.internal:27017/app_dev"',
        'mongosh "mongodb://localhost:27017/app_prod"',
        "redis-cli -h prod.redis.internal GET key",
        "redis-cli -u redis://prod.redis.internal:6379/0 GET key",
        'sqlcmd -S prod.sql.internal -d app_dev -Q "SELECT 1"',
        'sqlcmd -S localhost -d app_prod -Q "SELECT 1"',
        'DATABASE_URL=postgresql://user:pass@prod.db.internal/app_dev psql -c "SELECT 1"',
        'DATABASE_URL=postgresql://user:pass@localhost/app_prod psql -c "SELECT 1"',
        'PGDATABASE=app_prod psql -h localhost -c "SELECT 1"',
        "PGHOST=production.db.internal psql -d app_dev",
        'goose postgres "host=prod.db.internal dbname=app_dev" up',
    ):
      self._assert_both_blocked(bad_cmd, {})

    cfg = {
        "prodHosts": ["db.company.internal"],
        "prodDatabases": ["billing_live"],
        "testDatabases": ["myapp_test", "billing"],
    }
    for cfg_bad_cmd in (
        "psql -h db.company.internal myapp_test",
        "psql -h localhost billing_live",
        'sqlite3 billing_live.db "SELECT 1"',
        "psql -h localhost billing-prod",
    ):
      self._assert_both_blocked(cfg_bad_cmd, cfg)

    mcp_ok, mcp_reason = shell_safety.evaluate_mcp_database_safety(
        'sqlite3 myapp_test.db "SELECT \'production\'"', cfg
    )
    self.assertTrue(mcp_ok)
    self.assertEqual(mcp_reason, "Allowed configured test database: myapp_test")

  def test_allows_inline_python_scripts_with_local_db_and_production_prose(self):
    """Allows python3 -c scripts connecting to local DBs when prose or SQL mentions production (GH-384)."""
    for safe_cmd in (
        'python3 -c \'import sqlite3; conn = sqlite3.connect("skills/makeflow/data/scars_registry.db"); cur = conn.execute("SELECT id FROM scars WHERE wound LIKE ?", ("%production outage%",)); print(cur.fetchall())\'',
        'python3 -c \'import sqlite3, json; conn = sqlite3.connect("local.db"); print(json.dumps({"override_notes": "live production deployment"}))\'',
        'python3 -c \'import sqlite3; conn = sqlite3.connect(database="skills/makeflow/data/scars_registry.db"); print("prod text")\'',
        'python3 -c \'import sqlite3; db = "skills/makeflow/data/scars_registry.db"; conn = sqlite3.connect(db); print("https://production.example.com ops@prod.example.com")\'',
        'python3 -c \'import sqlite3; conn = sqlite3.connect("file:skills/makeflow/data/scars_registry.db?mode=ro", uri=True); print("production")\'',
        'python3 -c \'import sqlite3, pathlib; conn = sqlite3.connect(pathlib.Path("skills/makeflow/data/scars_registry.db")); print("production")\'',
        'python3 -c \'import sqlite3, os; conn = sqlite3.connect(os.path.join("skills", "makeflow", "data", "scars_registry.db")); print("production")\'',
        'python -c \'import psycopg2; conn = psycopg2.connect(host="localhost", dbname="myapp_dev"); cur = conn.cursor(); cur.execute("SELECT * FROM logs WHERE msg LIKE %s", ("%production%",))\'',
        'DATABASE_URL=postgresql://user:pass@localhost/myapp_dev python3 -c \'print("live production deployment")\'',
        'python3 scripts/helper.py --note "sqlite3 production outage"',
    ):
      self._assert_both_allowed(safe_cmd, {})

  def test_blocks_inline_python_scripts_targeting_production_databases(self):
    """Strictly blocks python3 -c scripts connecting to prod/production targets or nested prod DB commands (GH-384)."""
    for bad_cmd in (
        'python3 -c \'import sqlite3; conn = sqlite3.connect("prod.db")\'',
        'python3 -c \'import sqlite3; conn = sqlite3.connect("production.sqlite")\'',
        'python3 -c \'import sqlite3; conn = sqlite3.connect("/var/data/prod/app.db")\'',
        'python3 -c \'import sqlite3; conn = sqlite3.connect(database="production.db")\'',
        'python3 -c \'import sqlite3; db = "prod.db"; conn = sqlite3.connect(db)\'',
        'python3 -c \'import sqlite3; conn = sqlite3.connect("file:/var/data/production.db?mode=ro", uri=True)\'',
        'python3 -c \'import sqlite3, os; conn = sqlite3.connect(os.path.join("/var/data", "prod", "app.db"))\'',
        'python3 -c \'import sqlite3, pathlib; conn = sqlite3.connect(pathlib.Path("production.db"))\'',
        'python3 -c \'import sqlite3; env = "x"; conn = sqlite3.connect(f"/var/data/{env}/prod.db")\'',
        'python3 -c \'import psycopg2; conn = psycopg2.connect(host="prod.db.internal", dbname="myapp_dev")\'',
        'python3 -c \'import psycopg2; conn = psycopg2.connect("postgresql://user:pass@prod.db.internal/myapp_dev")\'',
        'python3 -c \'import sqlite3, subprocess; subprocess.run(["psql", "-h", "prod.db.internal", "myapp_dev"])\'',
        'python3 -c \'import sqlite3, os; os.system("psql -h prod.db.internal myapp_dev")\'',
        'python3 -c \'import sqlite3; conn = sqlite3.connect("prod.db"\'',
    ):
      self._assert_both_blocked(bad_cmd, {})

    self._assert_both_blocked(
        'python3 -c \'import sqlite3; conn = sqlite3.connect("billing_live.db")\'',
        {"prodDatabases": ["billing_live"]},
    )

  def test_allows_safe_heredocs_and_non_db_commands_mentioning_production(self):
    """Allows SQL/Python heredocs on local DBs and non-DB commands mentioning sqlite3/production (GH-384)."""
    for safe_cmd in (
        "sqlite3 skills/makeflow/data/scars_registry.db <<'EOF'\n"
        "SELECT id FROM scars WHERE wound LIKE '%production outage%';\n"
        "SELECT 'sqlite3 production';\n"
        "EOF",
        "psql -h localhost myapp_dev <<'SQL'\n"
        "SELECT 'production outage', 'sqlite3 production', 'https://production.example.com';\n"
        "SQL",
        "python3 - <<'EOF'\n"
        "import sqlite3\n"
        'conn = sqlite3.connect("skills/makeflow/data/scars_registry.db")\n'
        'notes = {"override_notes": "live production deployment"}\n'
        "print(notes)\n"
        "EOF",
        "python3 - <<-'EOF'\n"
        "\timport sqlite3\n"
        '\tconn = sqlite3.connect("local.db")\n'
        '\tprint("production outage")\n'
        "\tEOF",
        'git commit -m "fix: allow sqlite3 queries mentioning production"',
        'git commit -m "fix connect() handling for production text"',
        'echo "sqlite3 production outage"',
    ):
      self._assert_both_allowed(safe_cmd, {})

  def test_blocks_production_targets_in_db_python_and_shell_heredocs(self):
    """Strictly blocks production targets in SQL headers, Python heredocs, and shell heredocs (GH-384)."""
    for bad_cmd in (
        "sqlite3 prod.db <<'EOF'\nSELECT 1;\nEOF",
        "psql -h prod.db.internal myapp_dev <<'SQL'\nSELECT 1;\nSQL",
        "python3 - <<'EOF'\nimport sqlite3\nconn = sqlite3.connect('prod.db')\nEOF",
        "python3 - <<'EOF'\nimport sqlite3\ndb = 'production.db'\nconn = sqlite3.connect(db)\nEOF",
        "bash <<'EOF'\npsql -h prod.db.internal myapp_dev\nEOF",
        "sh <<'EOF'\nsqlite3 prod.db \"SELECT 1\"\nEOF",
    ):
      self._assert_both_blocked(bad_cmd, {})

  def test_per_executable_flag_arities_and_positional_targets(self):
    """Enforces per-executable flag arities for psql, mysql, sqlite3, goose, sqlcmd, and redis-cli (GH-384)."""
    for bad_cmd in (
        "psql -t prod_db -c 'DROP TABLE users'",
        "psql -t 'postgresql://user:pass@prod.db.internal:5432/app_prod' -c 'SELECT 1'",
        "psql -n prod_db -c 'SELECT 1'",
        "psql -E prod_db -c 'SELECT 1'",
        "psql -S prod_db -c 'SELECT 1'",
        "mysql -r prod_db -e 'DROP TABLE users'",
        "mariadb -r prod_db -e 'SELECT 1'",
        "sqlite3 --cmd '.headers on' prod.db 'SELECT 1'",
        "goose sqlite3 prod.db up",
        "pg_dump -t items myapp_prod",
        "mysqldump -r out.sql app_prod",
        'sqlcmd --server prod.sql.internal --database app_dev -Q "SELECT 1"',
        'sqlcmd --server=localhost --database=app_prod -Q "SELECT 1"',
        "redis-cli -s /var/run/redis/prod.sock GET key",
    ):
      self._assert_both_blocked(bad_cmd, {})

    for safe_cmd in (
        'sqlite3 --cmd ".mode json" local.db "SELECT \'production\'"',
        "goose sqlite3 local.db up",
        "pg_dump -t prod_table myapp_dev",
        "mysqldump -r prod_dump.sql app_dev",
    ):
      self._assert_both_allowed(safe_cmd, {})

  def test_env_assignments_across_export_and_command_wrappers(self):
    """Blocks DB host/target env vars across export, declare, sudo, timeout, nice, and python invocations (GH-384)."""
    for bad_cmd in (
        "export PGHOST=prod.db.internal; psql",
        "export PGDATABASE=app_prod; psql",
        "export DB_HOST=prod.db.internal; ./run.sh",
        "declare -x PGHOST=prod.db.internal; psql",
        "sudo env PGHOST=prod.db.internal psql",
        "timeout 30 env DATABASE_URL=postgresql://prod.db.internal/app psql",
        "nohup nice -n 5 env PGDATABASE=app_prod psql",
        "MYSQL_HOST=prod.mysql.internal python3 migrate.py",
        "REDIS_URL=redis://prod.redis.internal:6379/0 python3 worker.py",
    ):
      self._assert_both_blocked(bad_cmd, {})

    self._assert_both_allowed(
        'export PGHOST=localhost PGDATABASE=myapp_dev; psql -c "SELECT \'production\'"',
        {},
    )

  def test_multiline_quotes_piped_prefix_and_nested_heredocs(self):
    """Tracks multiline quotes across <<, handles piped/prefix heredocs, non-Python heredocs, and nested bash -c heredocs (GH-384)."""
    for bad_cmd in (
        "python3 -c '\nx = 1 << 8\nimport sqlite3\nsqlite3.connect(\"prod.db\")\n'",
        "cat <<'EOF' | bash\npsql -h prod.db.internal myapp_dev\nEOF",
        "cat <<'EOF' | python3\nimport sqlite3\nsqlite3.connect('prod.db')\nEOF",
        "<<'EOF' python3 -\nimport sqlite3\nsqlite3.connect('prod.db')\nEOF",
        "<<'EOF' bash\nsqlite3 prod.db \"SELECT 1\"\nEOF",
        "node <<'EOF'\nconst db = connect('prod.db');\nEOF",
        "bash -c \"python3 - <<'EOF'\nimport sqlite3\nsqlite3.connect('prod.db')\nEOF\"",
    ):
      self._assert_both_blocked(bad_cmd, {})

    for safe_cmd in (
        "python3 -c '\nx = 1 << 8\nimport sqlite3\nsqlite3.connect(\"local.db\")\nprint(\"production\")\n'",
        "cat <<'EOF' | python3\nimport sqlite3\nsqlite3.connect('local.db')\nprint('production')\nEOF",
        "<<'EOF' python3 -\nimport sqlite3\nsqlite3.connect('local.db')\nprint('production')\nEOF",
        "bash -c \"python3 - <<'EOF'\nimport sqlite3\nsqlite3.connect('local.db')\nprint('production')\nEOF\"",
    ):
      self._assert_both_allowed(safe_cmd, {})

  def test_python_ast_nested_pipelines_aliases_reassignments_and_path_normalizers(
      self,
  ):
    """Handles nested pipelines, import aliases, var reassignments, multi-pos connect, and path normalizers (GH-384)."""
    for bad_cmd in (
        'python3 -c \'import os; os.system("echo hi; psql -h prod.db.internal myapp_dev")\'',
        'python3 -c \'import subprocess; subprocess.run("echo hi | psql -h prod.db.internal myapp_dev", shell=True)\'',
        'python3 -c \'from os import system; system("psql -h prod.db.internal myapp_dev")\'',
        'python3 -c \'from subprocess import run as r; r(["psql", "-h", "prod.db.internal", "myapp_dev"])\'',
        'python3 -c \'import subprocess as sp; sp.run(["sqlite3", "prod.db", "SELECT 1"])\'',
        'python3 -c \'import sqlite3; db = "prod.db"; sqlite3.connect(db); db = "local.db"\'',
        'python3 -c \'import pymysql; pymysql.connect("localhost", "u", "p", "myapp_prod")\'',
        'python3 -c \'import pymysql; pymysql.connect("prod.db.internal", "u", "p", "myapp_dev")\'',
        'python3 -c \'import sqlite3, os; sqlite3.connect(os.path.expanduser("~/prod.db"))\'',
        'python3 -c \'import sqlite3, os; sqlite3.connect(os.path.abspath("prod.db"))\'',
        'python3 -c \'import sqlite3, os; sqlite3.connect(os.path.realpath("prod.db"))\'',
        'python3 -c \'import sqlite3, pathlib; sqlite3.connect(pathlib.Path("prod.db").resolve())\'',
    ):
      self._assert_both_blocked(bad_cmd, {})

    for safe_cmd in (
        'python3 -c \'import pymysql; pymysql.connect("localhost", "prod_user", "secret", "myapp_dev")\'',
        'python3 -c \'import sqlite3, pathlib; sqlite3.connect(pathlib.Path("local.db").resolve()); print("production")\'',
    ):
      self._assert_both_allowed(safe_cmd, {})

  def test_malformed_ipv6_bracket_urls_do_not_crash_safety_evaluation(self):
    """Handles malformed IPv6 bracket URLs without raising unhandled ValueError (GH-384)."""
    self._assert_both_blocked("psql 'postgresql://[prod.db.internal/app'", {})
    self._assert_both_blocked(
        'python3 -c \'import sqlite3; sqlite3.connect("sqlite://[prod.db")\'', {}
    )
    hook_ok, _ = shell_safety.evaluate_database_safety(
        'python3 -c \'s = "sqlite://[bad"\'', {}
    )
    mcp_ok, _ = shell_safety.evaluate_mcp_database_safety(
        'python3 -c \'s = "sqlite://[bad"\'', {}
    )
    self.assertTrue(hook_ok)
    self.assertTrue(mcp_ok)
    self._assert_both_allowed("sqlite3 'file://[local.db'", {})

  def test_chained_bash_c_herestrings_arithmetic_and_fd_redirection_pipes(self):
    """Preserves sibling commands after bash -c, handles <<< and $((<<)), and skips 2>&1 & in pipes (GH-384)."""
    for bad_cmd in (
        "bash -c \"echo '<<'\" && psql -h prod.db.internal myapp_dev",
        "bash -c \"cat <<'EOF'\nhi\nEOF\" ; sqlite3 prod.db \"DROP TABLE users\"",
        "PGHOST=prod.db.internal bash -c \"cat <<'EOF'\nhi\nEOF\"",
        "echo hi && bash -c \"python3 - <<'EOF'\nimport sqlite3\nsqlite3.connect('prod.db')\nEOF\"",
        "cat <<< foo\npsql -h prod.db.internal myapp_dev",
        'grep -q ok <<< "$v"\nsqlite3 prod.db "DROP TABLE users"',
        "x=$((1 << 8))\npsql -h prod.db.internal myapp_dev",
        '(( y = 1 << 4 ))\nsqlite3 prod.db "SELECT 1"',
        "cat <<'EOF' 2>&1 | bash\npsql -h prod.db.internal myapp_dev\nEOF",
        "goose -dir migrations sqlite3 prod.db up",
    ):
      self._assert_both_blocked(bad_cmd, {})

    for safe_cmd in (
        "echo hi && bash -c \"python3 - <<'EOF'\nimport sqlite3\nsqlite3.connect('local.db')\nprint('production')\nEOF\"",
        'cat <<< "production"\nsqlite3 local.db "SELECT \'production\'"',
        "goose -dir migrations -table custom_migrations sqlite3 local.db up",
    ):
      self._assert_both_allowed(safe_cmd, {})

  def test_aliased_db_imports_subprocess_list_vars_and_direct_subcommand_parity(
      self,
  ):
    """Catches aliased DB driver imports, reassigned/list subprocess vars, and direct subcommand helper parity (GH-384)."""
    for bad_cmd in (
        'python3 -c \'from psycopg2 import connect as c; c(host="prod.db.internal", dbname="app")\'',
        'python3 -c \'from pymysql import connect as c; c("prod.db.internal", "u", "p", "app_prod")\'',
        'python3 -c \'from pymongo import MongoClient as MC; MC("prod.mongo.internal")\'',
        'python3 -c \'import subprocess; db = "local.db"; db = "prod.db"; subprocess.run(["sqlite3", db, "SELECT 1"])\'',
        'python3 -c \'import subprocess; cmd = ["sqlite3", "prod.db", "SELECT 1"]; subprocess.run(cmd)\'',
    ):
      self._assert_both_blocked(bad_cmd, {})

    self._assert_both_allowed(
        'python3 -c \'from psycopg2 import connect as c; c(host="localhost", dbname="app_dev"); print("production")\'',
        {},
    )

    nested_subcmd = (
        'python3 -c \'import os; os.system("echo hi; psql -h prod.db.internal myapp_dev")\''
    )
    self.assertFalse(
        shell_safety._evaluate_single_subcommand(nested_subcmd, {})[0]
    )
    self.assertFalse(
        shell_safety._evaluate_mcp_single_subcommand(nested_subcmd, {})[0]
    )


if __name__ == "__main__":
  unittest.main()

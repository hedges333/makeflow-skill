# Polyglot Stack Guide: SQLite

This guide covers detection markers, CLI and lint commands, smoke test templates, file safety rules, and SQLite-specific Idiomatic Design Defaults (`sqlite`).
SQLite inherits [`polyglot/sql.md`](./sql.md) and portable `sql` scars automatically.
Focus this guide strictly on SQLite engine semantics without duplicating portable Standard SQL rules.

## 1. Detection Markers

Look for these files and settings when scanning a SQLite subproject:

- `*.sqlite`, `*.sqlite3`, `schema.sql`, `migrations/`, `.sqlfluff` (`dialect = sqlite`)

## 2. Standard Commands

Run these commands against isolated test databases or temporary copies only:

- Lint: `sqlfluff lint --dialect sqlite <path>`
- Format: `sqlfluff format --dialect sqlite <path>`
- Targeted Test: `sqlite3 :memory: < tests/test_schema.sql`
- Integrity Check: `sqlite3 -readonly <test_db> "PRAGMA integrity_check; PRAGMA foreign_key_check;"`

## 3. Smoke Test Template

If no SQLite schema test exists, create `tests/test_schema.sql`:

```sql
-- SQLite Schema Smoke Test
.bail on
PRAGMA foreign_keys = ON;

CREATE TABLE smoke_items (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(name) <= 100)
) STRICT;

INSERT INTO smoke_items (name) VALUES ('ok');
PRAGMA integrity_check;
PRAGMA foreign_key_check;
```

## 4. Database Isolation and File Safety Rules

Follow seven mandatory isolation and durability rules for SQLite:

1. Use `:memory:` connections or files inside `tempfile.TemporaryDirectory()` for every unit test (`SCAR-TEST-0008`, `SCAR-TEST-0045`).
2. Never run schema migrations, `VACUUM`, or write tests against live production `.sqlite` or `.db` files.
3. Open read-only inspection connections with URI mode (`file:<encoded_path>?mode=ro`) instead of default read-write opens.
4. Reserve `immutable=1` strictly for sealed read-only media with zero concurrent writers.
5. Keep SQLite database files strictly on local POSIX or NTFS filesystems, never on NFS, SMB, CIFS, or cloud-synced directories.
6. Back up live WAL databases with `VACUUM INTO` or the SQLite Online Backup API (`sqlite3_backup`), never raw `cp` or `rsync`.
7. Point `SQLITE_TMPDIR` to a writable local volume with at least 2x database free space before `VACUUM` or large index builds.

## Idiomatic Design Defaults

Apply these SQLite engine defaults alongside portable rules in [`polyglot/sql.md`](./sql.md).
Query `workflow_query_scars` with `language: "sqlite"` to retrieve both SQLite and inherited Standard SQL scars.

### Per-Connection Pragmas and Initialization

- Execute `PRAGMA foreign_keys = ON` outside any transaction immediately on every opened SQLite connection.
- Set `PRAGMA busy_timeout = 5000` (or a tuned millisecond budget) on every connection to absorb transient writer contention.
- Enable `PRAGMA journal_mode = WAL` once during setup for concurrent readers and one active writer.
- Pair WAL mode with `PRAGMA synchronous = NORMAL` for safe concurrency, or `FULL` for per-commit power-loss durability.
- Never set `PRAGMA synchronous = OFF` in production services.
- Centralize all connection pragmas inside one shared connection factory so zero callers skip initialization.
- Disable double-quoted string literals (`SQLITE_DBCONFIG_DQS_DML` and `DQS_DDL`) whenever the host driver exposes connection config.

### Tables, Types, and Primary Keys

- Append `STRICT` to every new `CREATE TABLE` on SQLite 3.37+ so SQLite rejects mismatched column types.
- Use exact `INTEGER PRIMARY KEY` (ascending) to alias the 64-bit `rowid` without creating an extra auto-index.
- Omit `AUTOINCREMENT` by default and reserve it strictly when external contracts forbid reusing deleted keys.
- Declare `TEXT` for codes, postal numbers, phone strings, and ISO-8601 timestamps so `NUMERIC` affinity never strips leading zeros.
- Store monetary amounts as exact `INTEGER` minor units rather than `REAL` or `NUMERIC`.
- Enforce string length bounds with explicit `CHECK (length(col) <= n)` constraints because SQLite ignores `VARCHAR(n)` limits.
- Reserve `WITHOUT ROWID` for narrow tables (under 200 bytes per row) with small non-integer primary keys and few secondary indexes.

### Transactions, Concurrency, and WAL Hygiene

- Open every write or read-then-write transaction with `BEGIN IMMEDIATE` so SQLite acquires the write lock up front.
- Keep `BEGIN DEFERRED` strictly for read-only transactions.
- Close or finalize cursors and read transactions promptly so long-lived readers never starve WAL checkpoints.
- Run periodic `PRAGMA wal_checkpoint(TRUNCATE)` during quiet windows on write-heavy services to bound `-wal` file size.
- Avoid `cache=shared` mode in production and use WAL mode with private per-connection caches instead.
- Use `INSERT ... ON CONFLICT DO UPDATE` instead of `INSERT OR REPLACE` on tables with foreign keys or default columns.

### Schema Evolution and Table Rebuilds

- Track schema versions with `PRAGMA user_version` or a versioned `schema_migrations` table.
- Follow the official 12-step rebuild protocol whenever `ALTER TABLE` cannot alter constraints or column types directly.
- Run `PRAGMA foreign_keys = OFF` before `BEGIN`, check `PRAGMA foreign_key_check` before `COMMIT`, and re-enable `foreign_keys` afterward.
- Query `sqlite_schema` before dropping an old table so migrations recreate every secondary index, trigger, and dependent view.
- Run `PRAGMA integrity_check` and `PRAGMA foreign_key_check` in automated migration tests.

### FTS5 Full-Text Search

- Keep external-content FTS5 tables (`content='tbl'`) synchronized via `AFTER INSERT`, `AFTER DELETE`, and `AFTER UPDATE` triggers or atomic `rebuild`.
- Tokenize user search queries, escape `"` as `""`, and wrap literal terms in double quotes before binding to `MATCH ?`.
- Order FTS5 relevance with `ORDER BY bm25(fts) ASC` or `ORDER BY rank`, because more negative scores mean better matches.
- Verify FTS5 index consistency with `INSERT INTO fts(fts) VALUES('integrity-check')` in tests.

### Authoritative Lookup Resources

- [SQLite Official Documentation: Quirks, Caveats, and Gotchas](https://www.sqlite.org/quirks.html) (`Public-Domain`): dynamic typing, double-quoted string literals, and `PRIMARY KEY` quirks.
- [SQLite Official Documentation: STRICT Tables](https://www.sqlite.org/stricttables.html) (`Public-Domain`): strict column type enforcement and allowed storage classes.
- [SQLite Official Documentation: Write-Ahead Logging (WAL)](https://www.sqlite.org/wal.html) (`Public-Domain`): concurrency model, `synchronous = NORMAL`, checkpoints, and `-wal`/`-shm` sidecars.
- [SQLite Official Documentation: Foreign Key Support](https://www.sqlite.org/foreignkeys.html) (`Public-Domain`): per-connection `PRAGMA foreign_keys = ON`, cascades, and `PRAGMA foreign_key_check`.
- [SQLite Official Documentation: ALTER TABLE](https://www.sqlite.org/lang_altertable.html) (`Public-Domain`): supported alterations and the 12-step table rebuild procedure.
- [SQLite Official Documentation: FTS5 Extension](https://www.sqlite.org/fts5.html) (`Public-Domain`): external-content triggers, query syntax escaping, and `bm25()` ranking.
- [SQLite Official Documentation: How To Corrupt An SQLite Database File](https://www.sqlite.org/howtocorrupt.html) (`Public-Domain`): network filesystem hazards, active backup corruption, and locking failures.
- [SQLite Official Documentation: URI Filenames](https://www.sqlite.org/uri.html) (`Public-Domain`): `mode=ro`, `immutable=1`, and percent-encoding rules.
- [SQLFluff SQLite Dialect Reference](https://docs.sqlfluff.com/en/stable/reference/dialects.html#sqlite) (`MIT`): static SQLite lint and formatting rules.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place declarative SQLite DDL in `schema/` and parameterized repository queries in dedicated data-access library modules.
- **Executable Entrypoints and Controllers**: Place ordered, immutable DDL migration files in `migrations/` and connection factory initialization in startup entrypoints.
- **Test Suite Placement and Naming**: Place isolated `:memory:` or temp-file SQLite tests in `tests/` and verify `PRAGMA foreign_key_check` after writes.
- **Structural Anti-Patterns to Flag at Target 15**: Flag scattered `sqlite3` connections missing `PRAGMA foreign_keys = ON`, hardcoded database paths, or mutated `migrations/` files.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `.sqlfluff`, `schema/`, and `migrations/` SQL comment headers for schema documentation conventions at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Document every SQLite table, trigger, FTS5 virtual table, and migration file with clear leading `--` SQL comments.
- **Documentation Tree Assembly Command**: Run `sqlite3 :memory: < schema/schema.sql` with `SELECT sql FROM sqlite_schema` and `sqlfluff lint --dialect sqlite` to verify DDL docs.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag undocumented `STRICT` table constraints, FTS5 sync triggers, or `PRAGMA user_version` migrations.

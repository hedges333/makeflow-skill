# Polyglot Stack Guide: PostgreSQL

This guide covers detection markers, lint and test commands, smoke test templates, isolation rules, and PostgreSQL-specific Idiomatic Design Defaults (`postgresql`).
PostgreSQL inherits [`polyglot/sql.md`](./sql.md) and portable `sql` scars automatically.
Focus this guide strictly on PostgreSQL and PL/pgSQL mechanics without duplicating portable Standard SQL rules.

## 1. Detection Markers

Look for these files and settings when scanning a PostgreSQL subproject:

- `postgresql.conf`, `pg_hba.conf`, `.squawk.toml`, `.sqlfluff` (`dialect = postgres`), `schema.sql`, `migrations/`, `tests/*.sql` (pgTAP)

## 2. Standard Commands

Run these commands against isolated test databases only:

- Lint: `sqlfluff lint --dialect postgres <path>` and `squawk migrations/*.sql`
- Format: `sqlfluff format --dialect postgres <path>`
- PL/pgSQL Static Check: `psql -v ON_ERROR_STOP=1 -d <app>_test -c "SELECT * FROM plpgsql_check_function_tb('public.<fn>');"`
- Targeted Test: `pg_prove -U postgres -d <app>_test tests/*.sql`
- Parallel Test: `pg_prove -j <N> -U postgres -d <app>_test tests/*.sql` (requires transaction-isolated test files)

## 3. Smoke Test Template

If no PostgreSQL schema test exists, create `tests/test_schema.sql`:

```sql
-- PostgreSQL pgTAP Smoke Test
BEGIN;
SELECT plan(2);

CREATE TEMP TABLE smoke_items (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload JSONB NOT NULL DEFAULT '{}'::jsonb
);

SELECT has_table('smoke_items');
SELECT col_type_is('smoke_items', 'created_at', 'timestamp with time zone');

SELECT * FROM finish();
ROLLBACK;
```

## 4. Database Isolation and Production Safety Rules

Follow six mandatory PostgreSQL isolation and safety rules:

1. Point every `pg_prove`, `psql`, and migration test to a local container or `<app>_test` database, never production hosts.
2. Wrap pgTAP test files in `BEGIN` and `ROLLBACK` so zero test rows or temporary schema objects persist.
3. Pass `-v ON_ERROR_STOP=1` to every `psql` automation script so failing SQL stops immediately with a non-zero exit code.
4. Set explicit session `lock_timeout` and `statement_timeout` before running any DDL against shared or staging databases.
5. Run application traffic and RLS tests under a dedicated non-owner `NOBYPASSRLS` role instead of the table owner.
6. Never schedule `VACUUM FULL` against live production tables. Rely on tuned `autovacuum` or online `pg_repack` instead.

## Idiomatic Design Defaults

Apply these PostgreSQL and PL/pgSQL defaults alongside portable rules in [`polyglot/sql.md`](./sql.md).
Query `workflow_query_scars` with `language: "postgresql"` to retrieve both PostgreSQL and inherited Standard SQL scars.

### Data Types, Identity Keys, and Storage

- Store absolute event timestamps in `TIMESTAMPTZ` and run database sessions in UTC.
- Use `TEXT` over `VARCHAR(n)` and `CHAR(n)`, and enforce bounds with explicit `CHECK (char_length(col) <= n)` constraints.
- Store monetary amounts in `NUMERIC(p, s)` or `BIGINT` minor units paired with an ISO 4217 currency code, never `MONEY`.
- Default structured document columns to `JSONB` over `JSON` so GIN indexing and equality operators work.
- Declare surrogate integer keys as `BIGINT GENERATED ALWAYS AS IDENTITY` instead of legacy `SERIAL` or `BIGSERIAL`.
- Include all partition key columns in every `PRIMARY KEY` and `UNIQUE` constraint on declarative partitioned tables.

### Online DDL, Locking, and Partitioning

- Set a short session `lock_timeout` (for example `2s`) and `statement_timeout` before executing production DDL.
- Build and drop indexes on live tables with `CREATE INDEX CONCURRENTLY` and `DROP INDEX CONCURRENTLY` outside transactions.
- Query `pg_index` where `indisvalid` is false after failed concurrent index builds and drop invalid leftovers promptly.
- Add `CHECK` and `FOREIGN KEY` constraints with `NOT VALID` first, then run `ALTER TABLE ... VALIDATE CONSTRAINT`.
- Avoid full-table rewrites from non-binary-coercible `ALTER COLUMN TYPE` casts or volatile `ADD COLUMN ... DEFAULT` expressions.
- Validate a matching `CHECK` constraint on an existing table before running `ALTER TABLE ... ATTACH PARTITION`.

### MVCC, Concurrency, and Autovacuum Hygiene

- Keep transactions short and free of network calls, and configure `idle_in_transaction_session_timeout` per role or database.
- Keep `autovacuum = on`, tune per-table scale factors on hot tables, and monitor `age(datfrozenxid)` and replication slots.
- Use `SELECT ... FOR NO KEY UPDATE` when updating non-key columns on parent rows referenced by foreign keys.
- Claim concurrent job-queue rows with `SELECT ... FOR UPDATE SKIP LOCKED` inside atomic `UPDATE ... RETURNING` statements.
- Prefer transaction-scoped `pg_advisory_xact_lock()` over session-scoped `pg_advisory_lock()`, especially behind PgBouncer transaction pooling.
- Repeat the exact partial unique index `WHERE` predicate inside `INSERT ... ON CONFLICT (cols) WHERE <predicate>`.

### Query Planning and Indexing

- Add an explicit B-tree index on every `FOREIGN KEY` referencing child column because PostgreSQL does not auto-index them.
- Create a non-partial `UNIQUE` index on live materialized views and refresh them with `REFRESH MATERIALIZED VIEW CONCURRENTLY`.
- Use `text_pattern_ops` B-tree indexes for prefix `LIKE` under non-`C` locales, and `pg_trgm` GIN indexes for substring `ILIKE`.
- Pin timezones explicitly (for example `(ts AT TIME ZONE 'UTC')::date`) in expression indexes and generated columns rather than faking `IMMUTABLE`.
- Declare `WITH ... AS MATERIALIZED` or `AS NOT MATERIALIZED` explicitly when CTE evaluation count or predicate pushdown matters.

### PL/pgSQL, Row-Level Security, and Notifications

- Default SQL and PL/pgSQL functions to `SECURITY INVOKER` and mark pure helpers `STRICT` or handle `NULL` explicitly.
- On `SECURITY DEFINER` functions, set `SET search_path = pg_catalog, pg_temp`, schema-qualify objects, and revoke `EXECUTE` from `PUBLIC`.
- Build dynamic PL/pgSQL `EXECUTE` statements with `format('%I', ident)` for identifiers and `USING` parameters for values.
- Enable `FORCE ROW LEVEL SECURITY` where needed, run apps as `NOBYPASSRLS`, and create views `WITH (security_invoker = true)`.
- Keep `pg_notify()` payloads compact under 8000 bytes, back events with an outbox table, and avoid transaction-mode poolers for `LISTEN`.

### Authoritative Lookup Resources

- [PostgreSQL Official Documentation: Explicit Locking](https://www.postgresql.org/docs/current/explicit-locking.html) (`PostgreSQL` License): table lock modes, `FOR NO KEY UPDATE`, lock queues, and advisory locks.
- [PostgreSQL Official Documentation: CREATE INDEX](https://www.postgresql.org/docs/current/sql-createindex.html) (`PostgreSQL` License): `CONCURRENTLY` lock behavior, `INVALID` index recovery, and partial indexes.
- [PostgreSQL Official Documentation: ALTER TABLE](https://www.postgresql.org/docs/current/sql-altertable.html) (`PostgreSQL` License): `NOT VALID`, `VALIDATE CONSTRAINT`, fast constant defaults, and table-rewrite casts.
- [PostgreSQL Official Documentation: Routine Vacuuming](https://www.postgresql.org/docs/current/routine-vacuuming.html) (`PostgreSQL` License): MVCC dead-tuple reclamation, autovacuum tuning, and transaction ID wraparound prevention.
- [PostgreSQL Official Documentation: Table Partitioning](https://www.postgresql.org/docs/current/ddl-partitioning.html) (`PostgreSQL` License): declarative partition constraints and `ATTACH PARTITION` `CHECK` validation.
- [PostgreSQL Official Documentation: Row Security Policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html) (`PostgreSQL` License): `FORCE ROW LEVEL SECURITY`, owner exemptions, and `USING` vs `WITH CHECK`.
- [PostgreSQL Official Documentation: CREATE FUNCTION](https://www.postgresql.org/docs/current/sql-createfunction.html) (`PostgreSQL` License): writing safe `SECURITY DEFINER` functions with pinned `search_path`.
- [PostgreSQL Official Documentation: PL/pgSQL Statements](https://www.postgresql.org/docs/current/plpgsql-statements.html) (`PostgreSQL` License): dynamic `EXECUTE` with `format('%I')` and `USING` bind parameters.
- [PostgreSQL Wiki: Don't Do This](https://wiki.postgresql.org/wiki/Don%27t_Do_This) (`PostgreSQL` License): canonical PostgreSQL pitfalls covering `TIMESTAMPTZ`, `TEXT`, `NUMERIC`, `IDENTITY`, and `JSONB`.
- [Squawk PostgreSQL Migration Rules](https://squawkhq.com/docs/rules) (`MIT` / `Apache-2.0`): static PostgreSQL migration lint rules for locking DDL and timeouts.
- [pgTAP Official Documentation](https://pgtap.org/documentation.html) (`PostgreSQL` License): PostgreSQL unit testing assertions and `pg_prove` test execution.
- [SQLFluff PostgreSQL Dialect Reference](https://docs.sqlfluff.com/en/stable/reference/dialects.html#postgres) (`MIT`): static PostgreSQL syntax and formatting rules.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place declarative PostgreSQL tables, functions, and policies in `schema/` and parameterized queries in repository modules.
- **Executable Entrypoints and Controllers**: Place ordered, immutable DDL migration files in `migrations/` and role or timeout setup in bootstrap scripts.
- **Test Suite Placement and Naming**: Place pgTAP assertion suites in `tests/` wrapped in `BEGIN` and `ROLLBACK` against `<app>_test`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag blocking DDL without `lock_timeout`, unhardened `SECURITY DEFINER` functions, or mutated `migrations/` files.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `.sqlfluff`, `.squawk.toml`, `schema/`, and `migrations/` comment headers for schema documentation conventions at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `COMMENT ON TABLE`, `COMMENT ON COLUMN`, and `COMMENT ON FUNCTION` statements alongside leading `--` migration headers.
- **Documentation Tree Assembly Command**: Run `sqlfluff lint --dialect postgres` and `squawk` alongside `psql -d <app>_test -c "\d+"` to verify schema comments.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag new tables, `SECURITY DEFINER` functions, or RLS policies lacking `COMMENT ON` metadata.

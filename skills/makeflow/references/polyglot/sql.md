# Polyglot Stack Guide: Standard SQL

This guide covers detection markers, lint and test commands, smoke test templates, database safety rules, and engine-portable Idiomatic Design Defaults for Standard SQL (`sql`).
Child SQL dialects inherit this parent guide and portable `sql` scars while layering engine-specific behavior in their own guides.

## 1. Detection Markers

Look for these files and directories when scanning a SQL project:

- `schema.sql`, `*.sql`, `dbt_project.yml`, `flyway.conf`, `liquibase.properties`, `migrations/`

## 2. Standard Commands

Run these commands against isolated test databases only:

- Lint: `sqlfluff lint --dialect ansi <path>` (or pass the project target `--dialect <dialect>`)
- Format: `sqlfluff format --dialect ansi <path>`
- Targeted Test: `pg_prove -U postgres -d <app>_test tests/*.sql` or `dbt test --select <model>`
- Parallel Test: `dbt test --threads <N>` or `pg_prove -j <N> -U postgres -d <app>_test tests/*.sql`

## 3. Smoke Test Template

If no schema test exists, create `tests/test_schema.sql`:

```sql
-- Schema Smoke Test
BEGIN;
SELECT plan(1);

SELECT has_table('schema_migrations');

SELECT * FROM finish();
ROLLBACK;
```

## 4. Database Isolation and Query Performance Rules

Follow ten mandatory rules in SQL and NoSQL projects:

1. Never run `flyway migrate`, `liquibase update`, or `dbt run` against staging or production database hosts.
2. Point every schema test to a local Docker container, a database named `<app>_test`, or a target listed in `database.testDatabases` inside `.workflow/config.json`.
3. Declare custom live database names and hosts in `.workflow/config.json` or `MAKEFILE_WORKFLOW_PROD_DBS`. If live versus test database names are unclear at Target 15, ask the user.
4. Wrap SQL test scripts in `BEGIN` and `ROLLBACK` statements so zero test rows persist.
5. Use an ORM (a library that maps database rows to objects) for standard single-record access. If large datasets outgrow the ORM, encapsulate parameterized SQL or NoSQL queries behind repository methods. Validate dynamic table, column, and `ORDER BY` identifiers against an explicit static allowlist (`SCAR-SEC-0014`).
6. Preserve immutable audit logs and historical ledgers with `ON DELETE SET NULL` or `ON DELETE RESTRICT` instead of `ON DELETE CASCADE`, and store a denormalized identifier snapshot (`SCAR-DATA-0010`).
7. Normalize SQL aggregate (`SUM`, `AVG`) and `DECIMAL` outputs plus empty-set `NULL` values at the repository boundary. Keep financial math in exact `Decimal` or integer minor units (`SCAR-DATA-0011`).
8. Store uncalculated or absent numeric measurements as explicit `NULL` rather than magic sentinel numbers (`-1`, `0.0`, `999`) in database schemas and analytics columns (`SCAR-DATA-0012`).
9. Track incremental batch progress with persisted high-watermark cursors or dirty queues in the application layer. Keep database unique constraints as an idempotency backstop (`SCAR-DATA-0013`).
10. Follow engine-agnostic expand-and-contract, immutable history, and backfill separation rules in [`database_migrations.md`](../database_migrations.md) when planning or editing schema migrations.

## Idiomatic Design Defaults

Apply these engine-portable ANSI/ISO SQL defaults across relational schemas and queries.

### Three-Valued NULL Logic and Predicates

- Use `NOT EXISTS` with a correlated predicate instead of `NOT IN (subquery)` whenever the subquery column can be `NULL`.
- Test nullability with `IS NULL` or `IS NOT NULL`. Never write `= NULL` or `!= NULL`.
- Compare two nullable columns with `IS DISTINCT FROM` or `IS NOT DISTINCT FROM` rather than bare `=` or `<>`.
- Mark columns inside `UNIQUE` constraints `NOT NULL` by default, because standard SQL treats multiple `NULL` values as distinct.
- Use `COUNT(*)` to count rows and `COUNT(column)` only to count non-null values.
- Decide explicitly whether missing rows represent unknown values (`AVG(col)`) or zeros (`AVG(COALESCE(col, 0))`).
- Guard empty-set `SUM` or `AVG` outputs with `COALESCE` only when zero is semantically valid for empty input.

### Joins, Grouping, and Set Operations

- Write explicit `INNER JOIN`, `LEFT JOIN`, and `CROSS JOIN` syntax instead of comma-separated tables in `FROM`.
- List explicit column names in application `SELECT` statements instead of `SELECT *`.
- Qualify every column with table aliases in multi-table joins and subqueries to prevent shadowing.
- Place right-table filter predicates inside `LEFT JOIN ... ON`, keeping `WHERE` for left-table filters or `IS NULL` anti-joins.
- Pre-aggregate one-to-many child tables in separate CTEs before joining them onto a parent table for `SUM` or `COUNT`.
- Include every non-aggregated `SELECT` column in `GROUP BY`. Use `ROW_NUMBER()` window CTEs to pick one deterministic row per group.
- Use `UNION ALL` by default when combining queries. Reserve `UNION` strictly for explicit deduplication.
- Append a unique primary-key tie-breaker to every `ORDER BY` used with `LIMIT`, `FETCH`, or window ranking.

### Data Types, Precision, and Time Intervals

- Declare currency, rates, and exact base-10 quantities as `DECIMAL(p, s)` or `NUMERIC(p, s)` (or integer minor units), never `FLOAT`, `REAL`, or `DOUBLE`.
- Enforce domain invariants with `PRIMARY KEY`, `FOREIGN KEY`, `UNIQUE`, `CHECK`, and `NOT NULL` constraints alongside application validation.
- Filter timestamps and continuous ranges with half-open bounds (`ts >= start_inclusive AND ts < end_exclusive`) instead of `BETWEEN`.
- Format all SQL date literals as ISO-8601 (`YYYY-MM-DD`). Store event instants in UTC and convert timezones at presentation boundaries.
- Cast integer numerators to `DECIMAL` before dividing (`CAST(num AS DECIMAL(18, 6)) / NULLIF(denom, 0)`) to avoid integer truncation and zero-division aborts.
- Keep `CHECK` constraints deterministic and free of cross-row queries or volatile clock calls.

### Query Performance, Indexing, and Pagination

- Keep indexed columns bare in `WHERE` and `JOIN` predicates so the planner can use index scans.
- Match bind-parameter data types to target column types to prevent implicit casts from disabling indexes.
- Replace deep `LIMIT ... OFFSET` scans on large or live-mutating tables with keyset seek pagination (`WHERE (sort_col, id) > (?, ?) ORDER BY sort_col, id`) backed by a composite index.
- Create indexes on foreign-key child columns queried in joins or cascading deletes.
- Escape `%`, `_`, and the escape character in user `LIKE` patterns with an `ESCAPE` clause. Use full-text indexes for large substring searches.
- Inspect execution plans (`EXPLAIN`) against realistic row volumes before shipping complex analytical or reporting queries.

### Transactions, Concurrency, and Data Safety

- Keep transactions short and free of network calls, file I/O, or user prompts while holding database locks.
- Perform concurrent counter, balance, or state transitions via atomic conditional `UPDATE ... WHERE`, `SELECT ... FOR UPDATE`, or optimistic version columns (`WHERE version = ?`).
- Sort target primary keys in ascending order before locking or updating multiple rows to avoid circular waits.
- Require a table-qualified `WHERE` predicate on every `UPDATE` and `DELETE`. Verify destructive statements inside `BEGIN` and `ROLLBACK` first.
- Guard empty collections before building `IN (...)` clauses (`1 = 0`). Chunk large ID lists or join a temporary table.
- Bind all runtime values with parameterized queries and validate dynamic identifiers against static allowlists (`SCAR-SEC-0014`).

### Authoritative Lookup Resources

- [PostgreSQL Official Documentation: The SQL Language](https://www.postgresql.org/docs/current/sql.html) (`PostgreSQL` License): portable SQL queries, joins, CTEs, aggregates, constraints, and standard isolation levels.
- [PostgreSQL Official Documentation: Concurrency Control](https://www.postgresql.org/docs/current/mvcc.html) (`PostgreSQL` License): ANSI/ISO transaction isolation anomalies and explicit row locking.
- [SQLite Official Documentation: SQL Language Reference](https://www.sqlite.org/lang.html) (`Public-Domain`): expressions, operators, `IN` clauses, window functions, and common SQL grammar.
- [SQLFluff Official Rules Reference](https://docs.sqlfluff.com/en/stable/reference/rules.html) (`MIT`): ANSI dialect lint rules for structure, aliasing, ambiguity, and portability.
- [DuckDB Official SQL Documentation](https://duckdb.org/docs/stable/sql/introduction.html) (`MIT`): analytical SQL, window functions, aggregates, and CTE reference.
- [Database Migrations Cross-Stack Guide](../database_migrations.md): engine-agnostic schema evolution, expand-and-contract rollouts, immutable history, and data backfill defaults.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place reusable dbt transformations in `models/staging/` and `models/marts/`, reusable SQL macros in `macros/`, and declarative views in `schema/`.
- **Executable Entrypoints and Controllers**: Place ordered, immutable DDL change scripts in `migrations/` (such as `V1__init.sql`). Never edit a deployed migration file.
- **Test Suite Placement and Naming**: Place pgTAP or singular dbt assertion scripts in `tests/*.sql` and wrap procedural SQL tests in `BEGIN` and `ROLLBACK`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag mutated historical files in `migrations/`, hardcoded production schema names, or unparameterized SQL queries outside repository methods.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `dbt_project.yml`, `models/schema.yml`, and SQL script headers for documentation conventions at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `COMMENT ON TABLE` and `COMMENT ON COLUMN` statements in SQL DDL and `description:` fields in dbt YAML.
- **Documentation Tree Assembly Command**: Run `dbt docs generate` or inspect catalog metadata views to verify schema documentation trees.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag new tables or columns missing `COMMENT ON TABLE`, `COMMENT ON COLUMN`, or dbt `schema.yml` descriptions.

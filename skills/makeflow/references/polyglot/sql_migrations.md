# Polyglot Stack Guide: SQL and Database Migrations

This guide covers detection markers, lint and test commands, smoke test templates, and database safety rules for SQL migrations.

## 1. Detection Markers

Look for these files and directories when scanning a SQL project:

- `flyway.conf`, `liquibase.properties`, `dbt_project.yml`, `migrations/`, `schema.sql`, `*.sql`

## 2. Standard Commands

Run these commands against isolated test databases only:

- Lint: `sqlfluff lint --dialect <dialect> <path>`
- Format: `sqlfluff format --dialect <dialect> <path>`
- Targeted Test: `pg_prove -U postgres -d <app>_test tests/*.sql` or `dbt test --select <model>`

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

Follow nine mandatory rules in SQL and NoSQL projects:

1. Never run `flyway migrate`, `liquibase update`, or `dbt run` against staging or production database hosts.
2. Point every migration test to a local Docker container, a database named `<app>_test`, or a target listed in `database.testDatabases` inside `.workflow/config.json`.
3. Declare custom live database names and hosts in `.workflow/config.json` or `MAKEFILE_WORKFLOW_PROD_DBS`. If live versus test database names are unclear at Target 15, ask the user.
4. Wrap SQL test scripts in `BEGIN` and `ROLLBACK` statements so zero test rows persist.
5. Use an ORM (a library that maps database rows to objects) for standard single-record access. If large datasets outgrow the ORM, encapsulate parameterized SQL or NoSQL queries behind repository methods. Validate dynamic table, column, and `ORDER BY` identifiers against an explicit static allowlist (`SCAR-SEC-0014`).
6. Preserve immutable audit logs and historical ledgers with `ON DELETE SET NULL` or `ON DELETE RESTRICT` instead of `ON DELETE CASCADE`, and store a denormalized identifier snapshot (`SCAR-DATA-0010`).
7. Normalize SQL aggregate (`SUM`, `AVG`) and `DECIMAL` outputs plus empty-set `NULL` values at the repository boundary. Keep financial math in exact `Decimal` or integer minor units (`SCAR-DATA-0011`).
8. Store uncalculated or absent numeric measurements as explicit `NULL` rather than magic sentinel numbers (`-1`, `0.0`, `999`) in database schemas and analytics columns (`SCAR-DATA-0012`).
9. Track incremental batch progress with persisted high-watermark cursors or dirty queues in the application layer. Keep database unique constraints as an idempotency backstop (`SCAR-DATA-0013`).

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place reusable dbt transformations in `models/staging/` and `models/marts/`, reusable SQL macros in `macros/`, and declarative views in `schema/`.
- **Executable Entrypoints and Controllers**: Place ordered, immutable DDL change scripts in `migrations/` (such as `V1__init.sql`). Never edit a deployed migration file.
- **Test Suite Placement and Naming**: Place pgTAP or singular dbt assertion scripts in `tests/*.sql` and wrap procedural SQL tests in `BEGIN` and `ROLLBACK`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag mutated historical files in `migrations/`, hardcoded production schema names, or unparameterized SQL queries outside repository methods.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `dbt_project.yml`, `models/schema.yml`, and SQL migration headers for documentation conventions at Target 15 (`SCAR-PROC-159`).
- **Idiomatic Doc Comment Standard**: Write `COMMENT ON TABLE` and `COMMENT ON COLUMN` statements in SQL DDL and `description:` fields in dbt YAML.
- **Documentation Tree Assembly Command**: Run `dbt docs generate` or inspect catalog metadata views to verify schema documentation trees.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag new tables or columns missing `COMMENT ON TABLE`, `COMMENT ON COLUMN`, or dbt `schema.yml` descriptions.

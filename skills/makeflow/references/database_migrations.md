# Database Migrations: Cross-Stack Safety and Idiomatic Design Defaults

This guide covers engine-agnostic schema and data migration practices across every relational stack and ORM ecosystem.
Apply these defaults alongside language-specific guides, [`polyglot/sql.md`](./polyglot/sql.md), and [`10_security_and_data_isolation.md`](./10_security_and_data_isolation.md).
Leave engine-specific locking or DDL syntax to dedicated dialect guides and dialect scars.

## 1. Detection Markers

Look for these cross-stack migration manifests and directories during Target 15 archaeology:

- `migrations/`, `prisma/migrations/`, `flyway.conf`, `liquibase.properties`, `alembic.ini`, `drizzle.config.*`

## 2. Mechanical Linters and Schema Checks

Use deterministic tools to catch syntax, formatting, and default rule issues before review:

- SQL migration linting: `sqlfluff lint <migrations_dir>` or `squawk <migration.sql>`
- History and drift checks: `flyway validate`, `liquibase validate`, `prisma migrate status`, `alembic check`
- Schema replay verification: replay all migrations from scratch against an isolated `<app>_test` database in CI

## Idiomatic Design Defaults

Apply these engine-agnostic defaults across every relational migration pipeline.

### Expand-and-Contract Multi-Step Rollouts

- Treat every schema change as backward-compatible with currently running application replicas.
- Split column or table renames and drops into separate expand, backfill, cutover, and contract releases.
- Add new columns as nullable or with a safe constant default before deploying application writers.
- Dual-write old and new structures during transition windows until every old reader exits production.
- Drop obsolete columns or tables only in a later release after all application references disappear.

### Immutable History and Deterministic Ordering

- Never edit, reformat, or rewrite a migration file after it runs in any shared environment.
- Fix mistakes in earlier migrations by authoring a new forward versioned migration file.
- Enforce a single linear migration head or explicit merge revision in CI before merging branches.
- Assign explicit deterministic names to every primary key, foreign key, unique constraint, check constraint, and index.
- Route every production schema change through versioned migrations in source control to eliminate manual schema drift.

### Separating Fast Schema DDL From Data Backfills

- Keep schema DDL migrations fast and free of unbounded full-table `UPDATE` backfills.
- Run large data backfills as chunked, resumable, idempotent batch jobs using primary-key range checkpoints.
- Enforce bounded lock-wait and statement timeouts on migration sessions and retry safely on contention.
- Isolate each non-transactional DDL operation in a dedicated single-purpose migration file with idempotency guards.
- Avoid long-running application logic, network requests, or file I/O inside schema migration transactions.

### Forward-Only Releases, Rollbacks, and ORM Hygiene

- Design production schema rollouts as forward-only releases rather than relying on destructive down-migrations.
- Verify fresh backups or point-in-time recovery before executing irreversible table or column drops.
- Audit every line of ORM auto-generated migrations to catch implicit table drops or column rebuilds.
- Keep programmatic migration scripts self-contained with raw SQL or inline table definitions instead of live ORM models.
- Keep demo accounts, test fixtures, and environment-specific seed rows in standalone idempotent seed scripts.

### Multi-Replica Deployment and Hermetic Verification

- Run migrations once inside a dedicated pre-deploy release job protected by an exclusive migration lock.
- Never run schema migrations against production or staging hosts from local developer commands or automated tests.
- Point migration tests strictly to isolated local containers, `<app>_test` databases, or configured `database.testDatabases` targets.
- Verify every migration against a populated test snapshot containing `NULL` values, duplicates, and boundary rows.
- Verify clean from-scratch migration replay against target ORM or schema definitions in CI to catch drift.

### Authoritative Lookup Resources

- [Squawk Official Rules Documentation](https://squawkhq.com/docs/rules) (`MIT` / `Apache-2.0`): engine-agnostic rollout invariants, constraint staging, lock timeouts, and backfill separation.
- [Alembic Official Documentation: Auto Generating Migrations](https://alembic.sqlalchemy.org/en/latest/autogenerate.html) (`MIT`): reviewing generated diffs, [Branch Management](https://alembic.sqlalchemy.org/en/latest/branches.html), [Naming Constraints](https://alembic.sqlalchemy.org/en/latest/naming.html), and [Operation Reference](https://alembic.sqlalchemy.org/en/latest/ops.html).
- [Prisma Migrate Documentation: Expand and Contract Pattern](https://www.prisma.io/docs/orm/prisma-migrate/workflows/expand-and-contract-pattern) (`Apache-2.0`): multi-step schema evolution, [Seeding](https://www.prisma.io/docs/orm/prisma-migrate/workflows/seeding), and [Shadow Database](https://www.prisma.io/docs/orm/prisma-migrate/understanding-prisma-migrate/shadow-database).
- [Flyway Official Repository](https://github.com/flyway/flyway) (`Apache-2.0`): versioned migrations, checksum validation, and schema drift checks.
- [Liquibase Official Repository](https://github.com/liquibase/liquibase) (`Apache-2.0`): changeset checksums, drift checks, and rollback trade-offs.
- [Goose Official Repository](https://github.com/pressly/goose) (`MIT`): sequential SQL and code migrations plus non-transactional migration boundaries.
- [PostgreSQL Official Documentation: Modifying Tables](https://www.postgresql.org/docs/current/ddl-alter.html) (`PostgreSQL` License): transactional DDL and relational schema-evolution concepts.
- [SQLite Official Documentation: ALTER TABLE](https://www.sqlite.org/lang_altertable.html) (`Public-Domain`): schema evolution constraints and safe table rebuild procedures.

# 11. Polyglot Monorepo Orchestration

This manual explains how to scan and test repositories that contain multiple programming languages and subprojects.

## 1. Subproject Discovery (Target 15)

Run `make -f .workflow/state/Makefile detect-stack` (or `python3 scripts/detect_stack.py --repo-root . --json`) first during Target 15 archaeology.
The detector scans tracked and untracked non-ignored files once using Python standard library rules.
It reports detected `languages`, `frameworks`, and `applications` collapsed to their highest-level subdirectories, resolved `polyglot_manuals`, resolved `framework_manuals`, and advisory `suggested_packs`.
Pass detected `languages`, `frameworks`, and `applications` directly into `workflow_query_scars` without silently activating opt-in Scar Packs.

### Layer 2 Framework Guide Composition

Compose detected Layer 2 framework guides (`framework_manuals`) alongside matched Layer 1 guides (`polyglot/<lang>.md`).
Keep both layers active during Target 15, Target 20, and Target 30.
Store Layer 2 guides under `skills/makeflow/references/frameworks/`.
Multi-language frameworks load one shared guide alongside every matched parent language guide.
Examples include React, Next.js, Vue, Spring Boot, Android, ASP.NET Core, and Tauri.
Run targeted `workflow_query_scars(framework="<fw>", query="...", workflowPhase="...")` queries for each detected framework.
Bare `language` queries exclude `SCAR-FW-*` rows automatically to prevent cross-repository leakage.

In multi-language repositories (for example a Rust backend, a TypeScript web client, and Python scripts), `archaeology-worker` also confirms these manifest files:

- Bash and POSIX Shell: `*.sh`, `*.bash`, `.shellcheckrc`, `*.bats`
- Rust: `Cargo.toml`
- TypeScript: `tsconfig.json`, `tsconfig.build.json`, `*.ts`
- JavaScript: `package.json`, `*.js`, `*.mjs`
- Python: `pyproject.toml`, `requirements.txt`, `setup.py`
- Go: `go.mod`
- Dart and Flutter: `pubspec.yaml`
- PHP: `composer.json`
- Java: `pom.xml`, `build.gradle`, `*.java`
- Kotlin: `build.gradle.kts`, `settings.gradle.kts`, `*.kt`
- Scala: `build.sbt`, `*.scala`
- C: `CMakeLists.txt`, `meson.build`, `Makefile`, `*.c`, `*.h`
- C++: `CMakeLists.txt`, `meson.build`, `Makefile`, `*.cpp`, `*.hpp`
- Elixir: `mix.exs`
- Perl: `Makefile.PL`, `cpanfile`
- C#: `*.cs`, `*.asmdef`, `.editorconfig`
- .NET: `*.csproj`, `*.sln`, `global.json`, `Directory.Build.props`, `Directory.Packages.props`, `appsettings.json`
- PowerShell: `*.psd1`, `*.psm1`
- Swift: `Package.swift`
- Ruby: `Gemfile`
- Standard SQL: `schema.sql`, `*.sql`, `dbt_project.yml`, `flyway.conf`, `migrations/`
- PostgreSQL: `postgresql.conf`, `pg_hba.conf`, `.squawk.toml`, `schema.sql`, `migrations/`, `tests/*.sql` (`pgTAP`)
- SQLite: `*.sqlite`, `*.sqlite3`, `schema.sql`, `migrations/`, `.sqlfluff`
- Database Migrations (Cross-Stack): `migrations/`, `flyway.conf`, `liquibase.properties`, `alembic.ini`, `prisma/migrations/`, `drizzle.config.*` (routed to [`database_migrations.md`](./database_migrations.md))
- CI and Test Harness (Cross-Stack): `.github/workflows/`, `.github/dependabot.yml`, `.gitlab-ci.yml`, `.forgejo/workflows/`, `renovate.json` (routed to [`15_ci_and_test_harness_engineering.md`](./15_ci_and_test_harness_engineering.md))
- R: `DESCRIPTION`, `NAMESPACE`, `renv.lock`, `*.R`
- Julia: `Project.toml`, `Manifest.toml`, `*.jl`
- Lua: `*.rockspec`, `.busted`, `*.lua`
- GDScript and Godot: `project.godot`, `*.gd`, `*.tscn`
- Nim: `*.nimble`, `nim.cfg`, `config.nims`
- Haxe: `build.hxml`, `*.hxml`, `haxelib.json`, `project.xml`
- Odin: `ols.json`, `*.odin`
- D: `dub.json`, `dub.sdl`, `*.d`

When manifests appear in multiple directories, record a subproject table in `.workflow/state/15_archaeology_receipt.md` with six fields:

1. Subproject name and relative directory path.
2. Language and runtime version.
3. Targeted unit test command.
4. Formatter and linter commands.
5. Test database isolation method.
6. **Module Layout and Layer Separation**: How library code, executable entrypoints, and tests are separated compared against `skills/makeflow/references/polyglot/<lang>.md` (`SCAR-ARCH-0008`).
7. **Project Documentation Standard and Tree Assembly (`SCAR-PROC-0159`)**: Existing doc comment conventions and generator configs, or the default standard from `skills/makeflow/references/polyglot/<lang>.md`.

## 2. Directory Layout Rules

If a repository mixes multiple languages in the root directory without clear boundaries, handle layout changes with user approval:

1. Note the mixed layout in `.workflow/state/15_archaeology_receipt.md` during Target 15.
2. If moving files helps the ticket, propose clear subproject directories (for example `backend/`, `frontend/`, `scripts/`) in `.workflow/state/20_plan.md`.
3. Never move directories without explicit user approval at Target 20.

Within each subproject, enforce one-way dependencies (`entrypoints -> library`) under `SCAR-ARCH-0008` using this three-tier structural posture:

- **Adapt to clean existing layout**: Place files in the subproject's established layers.
- **Enforce canonical layout for new subprojects or subsystems**: Follow `skills/makeflow/references/polyglot/<lang>.md` (`entrypoints -> library`).
- **Flag messy existing layout at Target 15 and Target 20**: Offer a user choice at Target 20. Either keep in-ticket edits minimal with a follow-up ticket, or include scoped reorganization with explicit human approval.

## 3. Inner Test Loops vs Full Test Sweeps

### Inner Loop (Target 30 Implementation)

Run unit tests only inside the subproject directory that you edited:

- Rust in `backend/`: `cargo test --package backend`
- Python in `scripts/`: `pytest scripts/`
- TypeScript in `frontend/`: `npm test --prefix frontend`

Targeted runs keep each Red-Green-Refactor cycle under ten seconds.

### Outer Sweep (Target 50 Commit and Target 75 Landing)

Run the full test suite across every subproject in the repository before asking for commit or landing approval. Full sweeps make sure that backend changes do not break frontend contracts or shared scripts.

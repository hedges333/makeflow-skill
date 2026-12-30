# Polyglot Support

[Back to Documentation Index](index.md)

At Target 15, `archaeology-worker` runs `make -f .workflow/state/Makefile detect-stack` (or `python3 scripts/detect_stack.py --repo-root . --json`). The detector maps languages, frameworks, applications, and top subproject directories deterministically. If a subproject has no test suite, Makeflow creates a smoke test before editing production code. See [`11_polyglot_monorepos.md`](../skills/makeflow/references/11_polyglot_monorepos.md) for monorepo orchestration rules.

| Language | Test Runner | Smoke Test File | Lint and Format | Guide |
| :--- | :--- | :--- | :--- | :--- |
| Bash / POSIX Shell | `bats` | `tests/smoke.bats` | `shellcheck`, `shfmt` | [Bash / POSIX Shell Guide](../skills/makeflow/references/polyglot/bash_shell.md) |
| Python | `pytest` / `unittest` | `tests/test_smoke.py` | `ruff`, `black` | [Python Guide](../skills/makeflow/references/polyglot/python.md) |
| TypeScript | `vitest` / `jest` | `tests/smoke.test.ts` | `eslint`, `prettier` | [TypeScript Guide](../skills/makeflow/references/polyglot/typescript.md) |
| JavaScript | `node --test` / `vitest` | `tests/smoke.test.js` | `eslint`, `prettier` | [JavaScript Guide](../skills/makeflow/references/polyglot/javascript.md) |
| Rust | `cargo test` | `tests/smoke_test.rs` | `clippy`, `rustfmt` | [Rust Guide](../skills/makeflow/references/polyglot/rust.md) |
| Go | `go test` | `smoke_test.go` | `golangci-lint`, `gofmt` | [Go Guide](../skills/makeflow/references/polyglot/go.md) |
| Dart and Flutter | `flutter test` | `test/smoke_test.dart` | `dart analyze`, `dart format` | [Dart Guide](../skills/makeflow/references/polyglot/dart_flutter.md) |
| PHP | `phpunit` | `tests/SmokeTest.php` | `phpstan`, `php-cs-fixer` | [PHP Guide](../skills/makeflow/references/polyglot/php.md) |
| C | `ctest` | `tests/smoke_test.c` | `clang-tidy`, `clang-format` | [C Guide](../skills/makeflow/references/polyglot/c.md) |
| C++ | `ctest` | `tests/smoke_test.cpp` | `clang-tidy`, `clang-format` | [C++ Guide](../skills/makeflow/references/polyglot/cpp.md) |
| Elixir | `mix test` | `test/smoke_test.exs` | `mix compile --warnings-as-errors`, `mix credo --strict`, `dialyxir`, `mix format` | [Elixir Guide](../skills/makeflow/references/polyglot/elixir.md) |
| Perl | `prove` | `t/00-smoke.t` | `perlcritic`, `perltidy` | [Perl Guide](../skills/makeflow/references/polyglot/perl.md) |
| Java | `mvn` / `gradle` | `SmokeTest.java` | Spotless, Checkstyle | [Java Guide](../skills/makeflow/references/polyglot/java.md) |
| Kotlin | `gradle` / `mvn` | `SmokeTest.kt` | `ktlint`, `detekt` | [Kotlin Guide](../skills/makeflow/references/polyglot/kotlin.md) |
| Scala | `sbt` | `SmokeTest.scala` | `scalafmt`, `scalafix` | [Scala Guide](../skills/makeflow/references/polyglot/scala.md) |
| C# | `dotnet test` / host runner | `tests/SmokeTests.cs` | `dotnet format`, Roslyn analyzers | [C# Guide](../skills/makeflow/references/polyglot/csharp.md) |
| .NET | `dotnet test` | `tests/SmokeTests.cs` | `dotnet format`, `dotnet build /warnaserror` | [.NET Guide](../skills/makeflow/references/polyglot/dotnet.md) |
| PowerShell | `Invoke-Pester` | `tests/Smoke.Tests.ps1` | `PSScriptAnalyzer` | [PowerShell Guide](../skills/makeflow/references/polyglot/powershell.md) |
| Swift | `swift test` | `Tests/SmokeTests/SmokeTests.swift` | `swiftlint`, `swiftformat` | [Swift Guide](../skills/makeflow/references/polyglot/swift.md) |
| Ruby | `rspec` | `spec/smoke_spec.rb` | `rubocop` | [Ruby Guide](../skills/makeflow/references/polyglot/ruby.md) |
| Standard SQL | `pg_prove` / `dbt` | `tests/test_schema.sql` | `sqlfluff` | [Standard SQL Guide](../skills/makeflow/references/polyglot/sql.md) |
| PostgreSQL | `pg_prove` (`pgTAP`) | `tests/test_schema.sql` | `sqlfluff` (`--dialect postgres`), `squawk`, `plpgsql_check` | [PostgreSQL Guide](../skills/makeflow/references/polyglot/postgresql.md) |
| SQLite | `sqlite3` | `tests/test_schema.sql` | `sqlfluff` (`--dialect sqlite`) | [SQLite Guide](../skills/makeflow/references/polyglot/sqlite.md) |
| R | `testthat` | `tests/testthat/test-smoke.R` | `lintr`, `styler`, `R CMD check` | [R Guide](../skills/makeflow/references/polyglot/r.md) |
| Julia | `Pkg.test` | `test/runtests.jl` | `JET`, `JuliaFormatter` | [Julia Guide](../skills/makeflow/references/polyglot/julia.md) |
| Lua | `busted` | `spec/smoke_spec.lua` | `luacheck`, `stylua` | [Lua Guide](../skills/makeflow/references/polyglot/lua.md) |
| GDScript (Godot) | `godot --headless` (GUT / GdUnit4) | `test/unit/test_smoke.gd` | `gdlint`, `gdformat` | [GDScript Guide](../skills/makeflow/references/polyglot/gdscript_godot.md) |
| Nim | `nimble test` / `testament` | `tests/t_smoke.nim` | `nim check --warningAsError[UnusedImport]:on --styleCheck:error`, `nph` / `nimpretty` | [Nim Guide](../skills/makeflow/references/polyglot/nim.md) |
| Haxe | `haxe` (`utest`) | `test/SmokeTest.hx` | `haxe --no-output`, `checkstyle`, `formatter` | [Haxe Guide](../skills/makeflow/references/polyglot/haxe.md) |
| Odin | `odin test` | `tests/smoke_test.odin` | `odin check -vet -strict-style`, `odinfmt` | [Odin Guide](../skills/makeflow/references/polyglot/odin.md) |
| D | `dub test` / `dmd -unittest` | `source/smoke_test.d` | `dscanner`, `dfmt` | [D Guide](../skills/makeflow/references/polyglot/dlang.md) |

## Cross-Cutting Database Migrations Guide

Database migrations span every relational stack and ORM ecosystem, including repositories with no standalone `.sql` files.
When Target 15 detects migration manifests (`migrations/`, `flyway.conf`, `liquibase.properties`, `alembic.ini`, `prisma/migrations/`, or `drizzle.config.*`), `lib/reference_manuals.py` routes [`skills/makeflow/references/database_migrations.md`](../skills/makeflow/references/database_migrations.md) automatically alongside stack guides.
Engine-agnostic migration scars live under `universal` in `skills/makeflow/data/scars_registry.db` so Makeflow's standard two-query lookup surfaces them on every stack.

## Cross-Cutting CI and Test Harness Engineering Guide

Parallel test invariants, duration-weighted CI sharding, and pinned toolchain caching span every stack.
When Target 15 detects CI workflow or dependency automation manifests (`.github/workflows/`, `.github/dependabot.yml`, `.gitlab-ci.yml`, `.forgejo/workflows/`, or `renovate.json`), `lib/reference_manuals.py` routes [`skills/makeflow/references/15_ci_and_test_harness_engineering.md`](../skills/makeflow/references/15_ci_and_test_harness_engineering.md) automatically alongside stack guides.

## Polyglot Semgrep Automated-Scar Rules

Makeflow ships original MIT-licensed Semgrep YAML rules under `skills/makeflow/data/rules/<lang>/<SCAR-ID>.yaml`.
During Target 30, Target 50, and `make test-static`, `scripts/semgrep_check.py` detects repository languages and runs matching local rule packs offline (`--metrics=off --disable-version-check`).
Makeflow resolves `semgrep` across `<repo>/.venv/bin/semgrep` and `PATH` and never bundles or links the Semgrep binary.
When `semgrep` is absent, Makeflow emits a non-fatal warning with platform-default and local `.venv` install instructions.
In that state, `workflow_query_scars` keeps `semgrep:` automated scars active as prose so safety rules never disappear silently.
Inside a Makeflow checkout, run `make setup-venv` to install both `ruff` and `semgrep` into `.venv`.
Read [Semgrep Rules and User Rulesets](semgrep.md) to configure extra local rule directories, third-party packs, Semgrep Registry or Pro rulesets, and system library detection.

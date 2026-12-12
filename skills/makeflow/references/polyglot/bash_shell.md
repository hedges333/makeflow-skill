# Polyglot Stack Guide: Bash and POSIX Shell

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for Bash and POSIX Shell.

## 1. Detection Markers

Look for these files when scanning a Bash or POSIX Shell subproject:

- `*.sh`, `*.bash`, `.shellcheckrc`, `tests/*.bats`, `Makefile`

## 2. Standard Commands

Run these commands inside the shell subproject directory:

- Targeted Test: `bats tests/<name>.bats` or `bats tests/`
- Lint: `shellcheck -S warning <file>.sh`
- Format: `shfmt -d -i 2 -ci .` (write mode: `shfmt -w -i 2 -ci .`)

## 3. Smoke Test Template

If no BATS suite exists, create `tests/smoke.bats`:

```bash
#!/usr/bin/env bats

@test "smoke test harness runs" {
  run true
  [ "$status" -eq 0 ]
}
```

## 4. Test Database and Network Isolation

Follow three isolation rules in Bash and POSIX Shell tests:

1. Create ephemeral temporary directories with `mktemp -d` and remove them via `trap 'rm -rf "$tmp_dir"' EXIT` (`SCAR-TEST-45`).
2. Stub external commands (`curl`, `git`, `psql`) by prepending a temporary mock `bin/` directory to `PATH` inside tests.
3. Never connect shell tests to live databases or production paths. Pass isolated test paths through explicit environment variables or flags.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place sourceable shell function libraries in `lib/` without top-level execution side effects.
- **Executable Entrypoints and Controllers**: Place thin CLI scripts in `bin/` or `scripts/` that source helpers one-way from `lib/`.
- **Test Suite Placement and Naming**: Place BATS test suites in `tests/*.bats` and fixture stubs in `tests/fixtures/`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag top-level side effects in sourced `lib/` files, unquoted variable expansions, or tests inside `bin/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `.shellcheckrc`, `shdoc` comment headers, and `Makefile` doc targets at Target 15 (`SCAR-PROC-159`).
- **Idiomatic Doc Comment Standard**: Write `shdoc` headers with `@description`, `@arg`, `@stdout`, and `@exitcode` tags above public functions.
- **Documentation Tree Assembly Command**: Run `shdoc < lib/<module>.sh > docs/<module>.md` and verify scripts with `shellcheck`.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag stale `@arg` indices, missing `@exitcode` tags, or scripts failing `shellcheck` warnings.

# Polyglot Stack Guide: R

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for R.

## 1. Detection Markers

Look for these files when scanning an R package or subproject:

- `DESCRIPTION`, `NAMESPACE`, `renv.lock`, `*.R`, `*.Rmd`

## 2. Standard Commands

Run these commands inside the R subproject directory:

- Targeted Test: `Rscript -e "testthat::test_dir('tests')"` or `Rscript -e "devtools::test()"`
- Lint: `Rscript -e "lintr::lint_package()"`
- Format: `Rscript -e "styler::style_pkg()"`

## 3. Smoke Test Template

If no test exists, create `tests/testthat/test-smoke.R`:

```R
test_that("smoke test harness runs", {
  expect_true(TRUE)
})
```

## 4. Test Data and Environment Isolation

Follow three isolation rules in R tests:

1. Create ephemeral scratch directories with `withr::local_tempdir()` or `tempfile()` and clean up automatically.
2. Restore changed options and environment variables with `withr::local_options()` and `withr::local_envvar()`.
3. Stub external network or database calls with `testthat::local_mocked_bindings()` or in-memory `RSQLite::SQLite()` (`":memory:"`).

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place package functions in `R/*.R` and declare exported symbols in `NAMESPACE`.
- **Executable Entrypoints and Controllers**: Place thin CLI scripts in `inst/scripts/` or `bin/` and call package functions instead of sourcing raw files.
- **Test Suite Placement and Naming**: Place `testthat` suites in `tests/testthat/test-*.R` with `tests/testthat.R` as the package runner.
- **Structural Anti-Patterns to Flag at Target 15**: Flag top-level execution in `R/` files, `library()` calls inside `R/*.R`, or global workspace mutation.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `DESCRIPTION` (`roxygen2`) and `_pkgdown.yml` (`pkgdown`) at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `roxygen2` comments (`#' @param @return @export`) above exported R functions.
- **Documentation Tree Assembly Command**: Run `devtools::document()` and `pkgdown::build_site()` to generate `man/` pages and verify the documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag manual `man/*.Rd` edits, stale `@param` names, or exported functions missing `roxygen2` blocks.

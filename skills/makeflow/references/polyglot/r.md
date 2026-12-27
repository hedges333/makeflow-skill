# Polyglot Stack Guide: R

This guide covers detection markers, test and lint commands, smoke test templates, isolation rules, the testable script pattern, and Idiomatic Design Defaults for R subprojects.

## 1. Detection Markers

Look for these files when scanning an R package or subproject:

- `DESCRIPTION`, `NAMESPACE`, `renv.lock`, `*.R`, `*.Rmd`

## 2. Standard Commands

Run these commands inside the R subproject directory:

- Targeted Test: `Rscript -e "testthat::test_file('tests/testthat/test-<name>.R')"` or `Rscript -e "testthat::test_local()"`
- Parallel Test: `TESTTHAT_CPUS=<N> Rscript -e "testthat::test_local()"` (requires `Config/testthat/parallel: true` in `DESCRIPTION`, or `options(Ncpus = <N>)`)
- Lint: `Rscript -e "lintr::lint_package()"`
- Format: `Rscript -e "styler::style_pkg()"`
- Strict Static Analysis: run `Rscript -e "lintr::lint_package(linters = lintr::linters_with_defaults())"`, `R CMD check --no-manual`, and `Rscript -e "testthat::test_local()"` to enforce mechanical checks at zero scar-token cost

## 3. Smoke Test Template

If no test exists, create `tests/testthat/test-smoke.R`:

```R
test_that("smoke test harness runs", {
  expect_true(TRUE)
})
```

## 4. Test Data and Environment Isolation

Follow three isolation rules in R tests:

1. Create ephemeral scratch directories with `withr::local_tempdir()` or `withr::local_tempfile()` and clean up automatically.
2. Restore changed options, environment variables, and RNG seeds with `withr::local_options()`, `withr::local_envvar()`, and `withr::local_seed()`.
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

## Testable Script Pattern (Runner)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using a functional `cli_runner()` helper.
Pass `textConnection()` streams in `testthat` tests and return integer exit codes instead of calling `quit()` inside business logic.

```R
cli_runner <- function(
    task,
    args,
    stdin_con = stdin(),
    stdout_con = stdout(),
    stderr_con = stderr()
) {
  streams <- list(stdin = stdin_con, stdout = stdout_con, stderr = stderr_con)
  parsed <- task$parse_args(args)
  if (!isTRUE(parsed$ok)) {
    writeLines(parsed$message, con = streams$stderr)
    return(as.integer(parsed$status))
  }

  setup_res <- task$setup(parsed$value)
  if (!isTRUE(setup_res$ok)) {
    writeLines(setup_res$message, con = streams$stderr)
    return(as.integer(setup_res$status))
  }

  state <- setup_res$state
  tryCatch(
    as.integer(task$run(state, streams)),
    error = function(cnd) {
      writeLines(paste("Error:", conditionMessage(cnd)), con = streams$stderr)
      1L
    },
    finally = task$cleanup(state)
  )
}

make_sync_task <- function() {
  list(
    parse_args = function(args) {
      known <- c("--dry-run")
      unknown <- setdiff(args, known)
      if (length(unknown) > 0L) {
        return(list(
          ok = FALSE,
          status = 2L,
          message = paste("Unknown flags:", paste(unknown, collapse = ", "))
        ))
      }
      list(ok = TRUE, value = list(dry_run = "--dry-run" %in% args))
    },
    setup = function(parsed) {
      list(ok = TRUE, state = parsed)
    },
    run = function(state, streams) {
      writeLines("Sync complete.", con = streams$stdout)
      0L
    },
    cleanup = function(state) {
      invisible(NULL)
    }
  )
}

# Outermost Rscript entrypoint (after cli_runner() cleanup finishes):
# exit_code <- cli_runner(make_sync_task(), commandArgs(trailingOnly = TRUE))
# quit(save = "no", status = exit_code)
```

## Idiomatic Design Defaults

Apply these practical defaults alongside `lintr::lint_package()`, `styler::style_pkg()`, `R CMD check --no-manual`, and `testthat::test_local()`.
Query `workflow_query_scars` with `language: "r"` for conditional runtime traps.

### Subsetting, Data Frames, and Vector Safety

- Pass `drop = FALSE` when subsetting base R matrices or `data.frame` objects dynamically.
- Prefer `tibble::tibble()` over base `data.frame` to preserve dimensions and reject partial column matching.
- Use `x[["key", exact = TRUE]]` and `attr(x, "name", exact = TRUE)` for exact lookups on base lists.
- Enable `warnPartialMatchDollar`, `warnPartialMatchArgs`, and `warnPartialMatchAttr` options during development and tests.
- Generate loop indices with `seq_along(x)` or `seq_len(n)` instead of `1:length(x)` or `1:n`.
- Sample elements from dynamic vectors via `x[sample.int(length(x), size)]` instead of bare `sample(x, size)`.
- Validate shared vector lengths with `vctrs::vec_recycle_common()` so mismatched sizes never recycle silently.
- Filter rows with `dplyr::filter()`, `%in%`, or `which()` instead of bare logical indexing with `NA`.
- Declare explicit `join_by()`, `relationship`, and `na_matches = "never"` on relational `dplyr` joins.

### Types, Factors, Missing Values, and Comparisons

- Always spell logical constants as reserved `TRUE` and `FALSE` instead of shadowable `T` and `F`.
- Test missing values with `is.na(x)` and `is.null(x)` instead of `== NA`.
- Check S3 object inheritance with `inherits(x, "cls")` instead of comparing `class(x) == "cls"`.
- Guard uncertain scalar `if` predicates with `isTRUE(flag)`, `isFALSE(flag)`, or `rlang::is_bool(flag)`.
- Use scalar short-circuit operators `&&` and `||` inside `if` conditions instead of vectorized `&` and `|`.
- Convert numeric factor labels via `as.numeric(as.character(f))` instead of calling `as.numeric(f)` directly.
- Replace base `ifelse()` with `dplyr::if_else()` or `dplyr::case_when()` to preserve dates, timezones, and factors.
- Compare floating-point values with `isTRUE(all.equal(a, b))` or vectorized `dplyr::near(a, b)` instead of `==`.
- Declare explicit `col_types = readr::cols(...)` on production CSV reads and verify zero `readr::problems()`.

### Tidy Evaluation, Functions, and Pipes

- Use `<-` for variable assignment and reserve `=` for named function arguments.
- Name functions with clear `snake_case` verbs and keep file names lowercase with hyphens.
- Use native pipes (`|>`) and anonymous functions (`\(x) ...`) for readable sequential data transformations.
- Return the final expression implicitly and reserve explicit `return()` calls for early guard clauses.
- Qualify columns with `.data$col` or `.data[[col]]` and parameters with `.env$var` inside package verbs.
- Forward user column expressions through tidy-eval wrapper functions with embracing syntax (`{{ col }}`).
- Validate ellipsis parameters with `rlang::check_dots_empty()` or `rlang::check_dots_used()` so typos fail immediately.
- Prefer per-operation `.by` in `dplyr` verbs, or pass `.groups = "drop"` and `dplyr::ungroup()` after `group_by()`.
- Combine heterogeneous vectors with `vctrs::vec_c()` and row-bind tables with `vctrs::vec_rbind()` or `dplyr::bind_rows()`.

### Error Handling, Cleanup, and Scoped State

- Signal structured package errors with `rlang::abort()` or `cli::cli_abort()` instead of bare `stop()`.
- Accept `call = rlang::caller_env()` in internal validation helpers so errors blame the public caller.
- Catch specific typed condition classes with `rlang::try_fetch()` and chain parent causes via `parent = cnd`.
- Pass `add = TRUE, after = FALSE` to every `on.exit()` call or register teardown via `withr::defer()`.
- Scope directory, option, envvar, and graphics mutations with `withr::local_dir()`, `local_options()`, `local_envvar()`, and `local_par()`.
- Keep pure computation separate from side effects and return updated values instead of using `<<-`.
- Avoid `attach()` and `.GlobalEnv` writes, isolating unavoidable package caches in `new.env(parent = emptyenv())`.
- Guard `min()` and `max()` on empty or all-`NA` vectors so `Inf` and `-Inf` never leak downstream.
- Propagate `NA` by default in required summaries, or log missing counts alongside intentional `na.rm = TRUE`.

### Performance, Memory, and Vectorization

- Use `vapply(x, fn, FUN.VALUE = ...)` or typed `purrr::map_*()` instead of shape-unstable `sapply()`.
- Pre-allocate `vector("list", n)` before loops and combine results once with `purrr::list_rbind()` or `vctrs::vec_rbind()`.
- Use `vapply()`, `rowSums()`, `colMeans()`, or `dplyr::across()` on data frames instead of `apply()`.
- Pass `fixed = TRUE` to `grepl()`, `gsub()`, and `strsplit()`, or use `stringr::fixed()` for literal patterns.
- Check vector missingness with `anyNA(x)` and duplicates with `anyDuplicated(x) > 0L` for short-circuit scans.
- Use `nzchar(x)` instead of `nchar(x) > 0` when testing non-empty character strings.
- Compute vector sums of logical conditions directly with `sum(cond)` instead of subsetting full tables.
- Convert timestamps for display with `lubridate::with_tz()` and reinterpret naive clock digits strictly with `force_tz()`.
- Use `lubridate::add_with_rollback()` for month-end math, set explicit `roll_dst`, and run duration math in UTC.

### Package Structure, Namespaces, and Reproducibility

- Declare all runtime dependencies in `DESCRIPTION` and call `pkg::fn()` instead of `library()` inside `R/*.R`.
- Guard optional `Suggests` packages with `rlang::check_installed()` before invoking their functions.
- Call strictly exported `pkg::fn()` symbols and never depend on external internals via triple-colon `:::`.
- Keep `.onLoad()` silent, set only unset default options, and reserve `packageStartupMessage()` for `.onAttach()`.
- Pin project package versions in `renv.lock` via `renv::snapshot()` and recreate builds with `renv::restore()`.
- Document every exported function with `roxygen2` comments (`#'`) and rebuild `NAMESPACE` and `man/` via `devtools::document()`.
- Organize package files with public functions first followed by cohesive internal helpers in `R/`.
- Return integer exit codes from a functional `cli_runner()` and call `quit(save = "no", status = code)` only at entrypoints.
- Run `R CMD check --no-manual` cleanly with zero errors, warnings, or avoidable notes before release.

### Security, Subprocesses, HTTP, and Paths

- Launch external binaries with `processx::run(cmd, args = c(...), timeout = ...)` instead of `system(paste(...))`.
- Exchange untrusted external datasets in JSON, CSV, or Parquet instead of `load()` or `readRDS()`.
- Validate user-supplied paths with `fs::path_real()`, `fs::path_norm()`, and `fs::path_has_parent()` before reading or writing.
- Build cross-platform paths with `fs::path()` or `file.path()` instead of hardcoded slash strings.
- Pass `mustWork = TRUE` to `system.file()` so missing packaged `inst/` assets fail immediately.
- Load API tokens from `Sys.getenv()` and attach secret headers via `httr2::req_headers_redacted()`.
- Configure explicit `httr2::req_timeout()` and bounded `httr2::req_retry()` on every production HTTP request.
- Allocate ephemeral scratch files with `withr::local_tempdir()` or `withr::local_tempfile()` instead of fixed `tempdir()` names.
- Never commit `.RData`, `.Rhistory`, or plaintext `.Renviron` credentials into version control.

### Testing, Mocking, and Static Verification

- Run `testthat` edition 3 (`Config/testthat/edition: 3`) with `testthat::test_local()` for fast targeted suites.
- Assert exact type and value contracts with `testthat::expect_identical()`, reserving `expect_equal()` for floating-point tolerance.
- Scope deterministic random streams inside tests with `withr::local_seed()` instead of bare `set.seed()`.
- Stub external APIs and binaries through internal package bindings mocked with `testthat::local_mocked_bindings()`.
- Guard opt-in network integration suites with `testthat::skip_if_offline()` so offline checks stay green.
- Use `testthat` helper files and `withr::local_*()` fixtures so every test restores global state automatically.
- Run `lintr::lint_package()` and `styler::style_pkg()` in CI to enforce mechanical style rules automatically.
- Enable `testthat` parallel execution (`Config/testthat/parallel: true`) only after eliminating shared global state.
- Keep `tests/testthat/test-*.R` files mirrored to `R/*.R` modules so failures map directly to source files.

### Authoritative Lookup Resources

Use these permissive open-source references when checking R style, static analysis, tidy evaluation, vector stability, testing, and environment reproducibility:

- [Tidyverse Style Guide](https://style.tidyverse.org/) (`CC-BY-4.0`): Naming, syntax, pipe formatting, package file organization, and `roxygen2` documentation conventions.
- [lintr Rule Reference](https://lintr.r-lib.org/reference/index.html) (`MIT`): Mechanical defaults and semantic linters covering correctness, robustness, efficiency, and best practices.
- [rlang Data Masking Guide](https://rlang.r-lib.org/reference/topic-data-mask.html) (`MIT`): `.data` and `.env` pronouns, tidy evaluation scoping, `abort()`, `try_fetch()`, and dots checking.
- [vctrs Type and Size Stability](https://vctrs.r-lib.org/articles/stability.html) (`MIT`): Vector prototypes, strict size recycling rules, and type-stable combining primitives.
- [tibble Subsetting Invariants](https://tibble.tidyverse.org/articles/invariants.html) (`MIT`): Dimension preservation, exact column lookup, and strict tabular subsetting rules.
- [dplyr Programming Vignette](https://dplyr.tidyverse.org/articles/programming.html) (`MIT`): Embracing `{{ }}`, per-operation `.by`, grouping lifecycles, and relational `join_by()` contracts.
- [purrr Typed Iteration Reference](https://purrr.tidyverse.org/reference/map.html) (`MIT`): Type-stable `map_*()` iterators and single-pass `list_rbind()` aggregation.
- [readr Delimited Ingestion Reference](https://readr.tidyverse.org/reference/read_delim.html) (`MIT`): Explicit `col_types` schemas, locale settings, and `problems()` parse inspection.
- [lubridate Time Zone Reference](https://lubridate.tidyverse.org/reference/force_tz.html) (`MIT`): `with_tz()` vs `force_tz()`, `roll_dst` DST policies, and `add_with_rollback()` calendar math.
- [withr State Management Guide](https://withr.r-lib.org/articles/changing-and-restoring-state.html) (`MIT`): Scoped `local_*()` and `defer()` teardown for options, envvars, seeds, and temp paths.
- [testthat Mocking and Fixtures Reference](https://testthat.r-lib.org/reference/local_mocked_bindings.html) (`MIT`): Edition 3 equality assertions, `local_mocked_bindings()`, and offline integration guards.
- [processx Subprocess Runner Reference](https://processx.r-lib.org/reference/run.html) (`MIT`): Shell-free argument-vector command execution, timeouts, and stream capture.
- [fs Path Computation Reference](https://fs.r-lib.org/reference/path_math.html) (`MIT`): Cross-platform `path()`, canonical `path_real()`, and `path_has_parent()` containment checks.
- [httr2 HTTP Client Reference](https://httr2.r-lib.org/reference/req_retry.html) (`MIT`): Bounded timeouts, exponential backoff retries, and redacted authorization headers.
- [renv Reproducible Environments Guide](https://rstudio.github.io/renv/articles/renv.html) (`MIT`): Isolated project libraries, `renv.lock` snapshots, and deterministic CI restoration.

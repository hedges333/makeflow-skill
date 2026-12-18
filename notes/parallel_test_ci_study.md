# Parallel Test Execution and GitHub Actions CI Speedup Study (GH-538)

This study profiles local `make test` and GitHub Actions CI execution for `makeflow-skill`.
It audits parallel safety across all 97 test suites and recommends a phased speedup design.

## 1. Executive Summary

- **Current baseline**: GitHub Actions CI runs take 359s to 486s (median 470s). Latest run `50160306928` took 479s. Local `make test` takes 213.8s on a 16-core Linux host.
- **Primary bottleneck**: Single-process `unittest discover` consumes 369.1s in CI (93.0% of `make test`) and 209.1s locally (97.8% of `make test`).
- **Secondary bottlenecks**: Duplicate CI pre-steps waste 51.4s of test time (53s rounded step sum, 44.4s in `test_hooks.py`). Duplicate `test-semgrep` wastes 19.0s in CI. Uncached `make setup-venv` spends 20.6s per CI run.
- **Measured parallel speedup**: Concurrent child processes cut local test wall time from 209.1s to 55.9s at `JOBS=4` (3.74x). Wall time drops to 30.3s at `JOBS=8` (6.90x).
- **Critical pre-implementation blocker found**: `tests/test_ticket_state.py` fails 100% of the time in a fresh process. A circular import connects `lib/ticket_state.py` and `lib/config/__init__.py`.
- **Parallel safety**: All 96 other test modules passed across 15 concurrent runs, including three `JOBS=16` stress rounds, with zero flakes. `git status` stayed clean. Seven suites call `os.chdir()`, so process isolation is mandatory.
- **Recommended path**: Fix the circular import first. Ship **Option A** (zero-dependency stdlib parallel runner) with **Option C** (CI deduplication and `.venv` caching). Skip Option B (`pytest` plus `pytest-xdist`) as the primary runner to keep `make test` offline-capable.
- **Projected result**: Local `make test` drops from 214s to 35s to 60s. Single-job GitHub Actions CI drops from 479s to 115s to 135s (3.6x to 4.2x faster) with zero added runner jobs.

## 2. Baseline Timings: GitHub Actions CI and Local `make test`

### 2.1 Recent GitHub Actions `main` Runs

Six recent completed `main` runs on GitHub Actions (`ubuntu-latest`, 4 vCPUs, Python 3.11) averaged 441s (median 470s).

| Run ID | Commit Summary | Duplicate Pre-Steps | `make setup-venv` | `make test` | Total Job |
| :--- | :--- | ---: | ---: | ---: | ---: |
| `50160306928` | `docs(history): record GH-536` | 53s | 21s | 397s | 479s |
| `50159355729` | `refactor(config): remove legacy ...` | 54s | 23s | 402s | 486s |
| `49907064690` | `docs(history): record GH-531` | 51s | 19s | 389s | 465s |
| `49906072944` | `feat(scars): rename graduated ...` | 39s | 16s | 296s | 359s |
| `49884523058` | `docs(history): record GH-525` | 51s | 21s | 397s | 475s |
| `49883342716` | `feat(scars): add Semgrep ...` | 40s | 19s | 315s | 380s |

### 2.2 Stage-by-Stage Breakdown (CI Run `50160306928` vs. Local Host)

Local timings ran on a 16-core Linux host with Python 3.13.5 (`ruff` in `.venv`, `semgrep` absent locally).

| Stage | CI Run `50160306928` | Local Host | Duplicate Work? |
| :--- | ---: | ---: | :--- |
| Checkout and Python setup | 3s | N/A | No |
| Pre-step: `test_cross_agent_compatibility.py` | 0.4s | N/A | Yes (re-run in `make test`) |
| Pre-step: `test_compat_cwd.py` | 0.3s | N/A | Yes (re-run in `make test`) |
| Pre-step: `test_mcp_server.py` | 6.3s | N/A | Yes (re-run in `make test`) |
| Pre-step: `test_hooks.py` | 44.4s | N/A | Yes (re-run in `make test`) |
| `make setup-venv` (`ruff` + `semgrep`) | 20.6s | N/A | Uncached install every run |
| `make ast-lint` | 0.4s | 0.2s | No |
| `make semgrep-check` | 4.5s | 2.2s | No (local skips live scan) |
| `scripts/static_check.py` | 0.2s | 0.1s | No |
| `tests/test_static_analysis.py` | 0.7s | 0.4s | Yes (re-run in `unittest discover`) |
| `unittest discover` (97 files, 1,888 tests) | 369.1s | 209.1s | Sequential single process |
| `make test-semgrep` (under `VENV_PYTHON`) | 19.0s | 0.0s | Yes (re-runs `test_semgrep_graduated_scars.py`) |
| `plugin-files`, `skill-budget`, `agents-budget` | 0.4s | 0.2s | No |
| `make docs-check` | 1.2s | 0.5s | No |
| `make validate` | 2.0s | 1.2s | Re-validates Semgrep rules |
| **Total** | **479s** | **213.8s** | **71.1s log duplicate + 20.6s uncached in CI** |

Note: Table 2.1 reports GitHub Actions integer step durations (53s pre-steps), while Table 2.2 reports sub-second test log timings (51.4s pre-steps).

## 3. Per-File Timing Profile and Tail Stragglers

Execution time is heavily skewed across the 97 `tests/test_*.py` modules.
The slowest 4 files account for 39.4% of local test time and 42.6% of CI test time.
In contrast, 62 of 97 files finish in under 0.5s locally.
The bottom 72 files combine for only 20.4s (9.1% of local sum).

| Rank | Test Module | Tests | Local Wall | Local Share | CI Wall (`50160306928`) | Primary Cost Driver |
| ---: | :--- | ---: | ---: | ---: | ---: | :--- |
| 1 | `tests/test_state_machine.py` | 63 | 23.87s | 10.7% | 43.71s | 37 subprocess, Git, and Make calls |
| 2 | `tests/test_hooks.py` | 41 | 23.63s | 10.6% | 44.53s | Repeated hook CLI subprocess loops |
| 3 | `tests/test_upstream_scars_json.py` | 18 | 20.65s | 9.3% | 32.99s | Two full 853-scar scratch SQLite builds (9.0s each) |
| 4 | `tests/test_make_test_discovery.py` | 12 | 19.68s | 8.8% | 36.18s | Four nested `make test TESTS_DIR=<tmp>` runs (2.8s to 4.7s each) |
| 5 | `tests/test_semgrep_graduated_scars.py` | 22 | 10.39s | 4.7% | 13.29s | Rule validation and subprocess runs (plus 19.0s repeat in CI) |
| 6 | `tests/test_scar_provenance_and_harness.py` | 10 | 9.74s | 4.4% | 15.44s | Includes 11th bundled `MaintainScarsScript pending` check |
| 7 | `tests/test_tdd_guard.py` | 58 | 6.78s | 3.0% | 11.06s | 70 subprocess and Git temp-repo calls |
| 8 to 17 | 10 domain-scar suites (5.5s to 6.2s each) | 72 | 57.98s | 26.0% | 90.65s | Each duplicates `MaintainScarsScript pending` (5.35s local) |
| 18 | `tests/test_regression_gate.py` | 28 | 5.43s | 2.4% | 8.23s | Git index plumbing and subprocess tests |
| 19 | `tests/test_build_scars_db.py` | 19 | 4.48s | 2.0% | 7.25s | Full bundled JSON-to-SQLite parity build |
| 20 | `tests/test_trial_merge.py` | 28 | 4.12s | 1.9% | 6.70s | Temp Git repos and worktree merge trials |
| 21 to 25 | `scar_lifecycle`, `artifact_conflict`, `mcp_server`, `opencode_support`, `emit_reflex` | 165 | 15.65s | 7.0% | 27.61s | Subprocess CLI and SQLite lifecycle tests |
| 26 to 97 | Remaining 72 suites (incl. `test_ticket_state.py`) | 1,352 | 20.37s | 9.1% | 31.45s | Fast in-memory and small temp-dir unit tests |
| **Total** | **All 97 `tests/test_*.py` suites** | **1,888** | **222.77s** | **100.0%** | **369.09s** | **209.06s in single-process local discovery** |

### Hidden 11x Duplication Inside Scar Contract Suites

Per-method profiling of `tests/test_craft_scars.py` traced 5.35s of its 5.55s local runtime to one test method.
That method is `test_maintain_scars_pending_reports_zero_pending_or_unvetted_rows`.
Eleven separate suites run this exact global audit against bundled `skills/makeflow/data/scars_registry.db` (853 total rows, 828 with `active = 1`).
Seven call `assert_maintain_scars_pending_clean` (`tests/scar_contract_helpers.py:525`): `test_bash_domain_scars.py:673`, `test_gdscript_scars.py:625`, `test_julia_scars.py:609`, `test_python_domain_scars.py:753`, `test_scar_provenance_and_harness.py:676`, `test_standard_sql_scars.py:585`, and `test_vacuous_negative_test_scar.py:280`.
Four invoke `MaintainScarsScript` `pending` directly: `test_craft_scars.py:324`, `test_data_audit_ledger_scar.py:250`, `test_sanity_envelope_scar.py:293`, and `test_sql_domain_scars.py:344`.
Consolidating all 11 calls into one shared contract test removes about 53.5s of local CPU work (about 85s in CI).

## 4. Empirical Parallel Scaling Benchmarks

Each module ran in an isolated `python3 -m unittest -v -f <file>` child process with `TEST_ENV` (`MAKEFLOW_DISABLE_TERMINAL_TITLE=1`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`).
The benchmark compared three task submission orders: alphabetical (`alpha`), file-size descending (`size_desc`), and optimal Longest Processing Time first (`lpt`).

| Configuration | Scheduling Order | Wall Time | Speedup vs. 209.1s Baseline | Notes |
| :--- | :--- | ---: | ---: | :--- |
| Single process (`unittest discover`) | Alphabetical | 209.06s | 1.00x | Current `make test` |
| Per-file subprocesses (`JOBS=1`) | Alphabetical | 222.81s | 0.94x | ~13.7s total startup overhead across 97 processes |
| `JOBS=2` | `alpha` / `size_desc` / `lpt` | 114.32s / 112.60s / 111.16s | 1.83x / 1.86x / 1.88x | Near-linear scaling |
| `JOBS=4` (CI 4-vCPU parity) | `alpha` / `size_desc` / `lpt` | 62.52s / 57.56s / 55.89s | 3.34x / 3.63x / 3.74x | `size_desc` matches 97% of optimal LPT |
| `JOBS=8` | `alpha` / `size_desc` / `lpt` | 41.74s / 33.01s / 30.28s | 5.01x / 6.33x / 6.90x | `size_desc` beats `alpha` by 21% |
| `JOBS=16` | `alpha` / `size_desc` / `lpt` | 34.85s / 30.69s / 31.04s | 6.00x / 6.81x / 6.74x | Hits Amdahl ceiling from 24s slowest modules |
| Stress Rounds 1 to 3 (`JOBS=16`) | `size_desc` | 30.92s / 31.01s / 30.05s | 6.74x to 6.96x | Zero flakes across all 96 passing suites |

### Scheduling and Amdahl Ceiling Findings

1. **File-size descending is a strong zero-state proxy for LPT**: Sorting modules by descending file size needs zero timing history. It captures 92% to 99% of optimal LPT speed at `JOBS=4` through `JOBS=16`. Alphabetical order degrades at `JOBS=8` because `test_state_machine.py` and `test_upstream_scars_json.py` launch late.
2. **Amdahl's Law caps speedup above 8 workers**: `test_state_machine.py` (23.9s local, 43.7s CI) and `test_hooks.py` (23.6s local, 44.5s CI) each run inside one worker process. Adding workers beyond `JOBS=8` yields zero gain unless those suites split or run faster.

## 5. Parallel-Safety Audit and Required Pre-Implementation Fixes

### 5.1 Blocker Found: Cold-Import Circular Dependency in `tests/test_ticket_state.py`

Running `tests/test_ticket_state.py` in a fresh Python process fails deterministically with `ImportError`:

```text
lib/ticket_state.py:13 (imports lib.trackers.registry before line 15 defines TICKET_JSON_FILENAME)
  -> lib/trackers/__init__.py:15
    -> lib/trackers/local.py:10 (from lib.forges.pure_git import PureGitForgeProvider)
      -> lib/forges/__init__.py:13 (Python initializes parent package before pure_git.py)
        -> lib/forges/github.py:18
          -> lib/config/__init__.py:108 (from lib.ticket_state import TICKET_JSON_FILENAME)
ImportError: cannot import name 'TICKET_JSON_FILENAME' from partially initialized module 'lib.ticket_state'
```

Sequential `unittest discover` masked this bug because earlier alphabetical suites imported `lib.config` first.
When `lib.config` is pre-imported, all 17 tests in `tests/test_ticket_state.py` pass in 0.002s.
Both Option A and Option B will fail whenever a worker executes `tests/test_ticket_state.py` first.

**Required fix before implementation**: Move `TICKET_JSON_FILENAME` to a leaf constants module or defer the tracker cross-import.
Add a cold-process import regression test confirming every `tests/test_*.py` module loads cleanly on its own.

### 5.2 Static and Dynamic Isolation Audit Results

| Hazard Class | Audit Scope and Filter | Finding | Parallel Impact |
| :--- | :--- | :--- | :--- |
| Process-global `os.chdir()` | AST scan of all 97 files | 20 calls across 7 files (`test_commit_msg.py`, `test_config_cascade.py`, `test_deleted_cwd_resilience.py`, `test_hooks.py`, `test_pre_tool_guard.py`, `test_scar_miner.py`, `test_scar_sanitizer.py`). | Thread-level execution is unsafe. Subprocess or `spawn` workers isolate CWD completely. |
| Hardcoded `/tmp/` writes | Literal `"/tmp/"` line scan across all 97 files | 100 matching lines across 12 files, with zero live writes (`SCAR-AST-01` enforced). All matches are AST test inputs, mock strings, or path fixtures. | Safe. |
| Network sockets and fixed ports | `socket.` and `127.0.0.1\|localhost:` scans across all 97 files | Zero `socket.` calls. 13 loopback host lines are shell-safety command fixtures or doc assertions. | Safe. |
| Ambient `os.environ` mutations | AST scan of all 97 files | Zero unpatched mutations. Both `os.environ.pop()` calls sit inside `mock.patch.dict`. | Safe under subprocess workers. |
| Ticket locks (`~/.workflow/locks`) | Lock path scan across all 97 files | All mutex and intake lock tests isolate `WORKFLOW_LOCK_DIR` into temp dirs. | Safe. |
| Workspace mutations (`REPO_ROOT`) | 15 parallel runs | `git status --porcelain` stayed identical before and after all stress rounds. | Safe. Set `PYTHONDONTWRITEBYTECODE=1` to avoid concurrent `.pyc` writes. |
| Bundled SQLite DB reads | `sqlite3.connect` (20 files), `sqlite3` (23 files), `scars_registry.db` (35 files) | Bundled `scars_registry.db` opens read-only or copies to `TemporaryDirectory`. | Safe under concurrent reads. |

## 6. Option Evaluation and Trade-Off Matrix

| Criterion | Option A: Stdlib Parallel Runner (`lib/` + `scripts/run_tests.py`) | Option B: `pytest` + `pytest-xdist` (`pytest -n auto`) | Option C: CI Deduplication, Caching, and Sharding |
| :--- | :--- | :--- | :--- |
| Runtime dependencies | Zero (Python stdlib only, honors `SCAR-DEP-0001`) | Adds `pytest` + `pytest-xdist` (and `pytest-subtests` for `subTest` parity) | Zero runtime deps (`actions/cache@v4` in CI only) |
| Offline `make test` parity | Full parity without `.venv` | Requires `.venv` or maintaining dual runners | Applies to GitHub Actions CI only |
| Granularity | Per-module subprocesses (97 units) | Per-test-method workers (1,888 units) | Step deduplication + optional multi-job shards |
| Local speedup (`JOBS=4` / `JOBS=8`) | **3.63x** (57.6s) / **6.33x** (33.0s) using size-desc order | ~4x / ~7x+ (breaks single-file 24s ceiling on `test_hooks.py` and `test_state_machine.py`) | No local speedup |
| CI speedup (4-vCPU single job) | Drops `unittest` from 369s to 95s to 105s (~3.6x) | Drops `unittest` from 369s to 85s to 95s (~4.0x) | Saves 51.4s (pre-steps) + 19.0s (`test-semgrep`) + ~16s (venv cache) = **~86s** alone |
| Combined CI projection (A + C) | Single job: **115s to 135s** (vs. 479s, **~3.8x**). 2-way shard: **75s to 90s** | Similar to A + C plus extra pip install and cache size | Multiplicative when paired with Option A |
| Architecture fit | Fits `lib/` -> `scripts/` `BaseScript` -> `tests/` cleanly | Introduces non-stdlib runner diverging from `unittest` contract tests | Direct cleanup of `.github/workflows/ci.yml` |
| Failure mode risks | Must avoid `fork` (`SCAR-LANG-PYTHON-CONC-0001`) and `Popen.wait` deadlocks (`SCAR-LANG-PYTHON-SYS-0001`) | `subTest` reporting drift and dual-runner maintenance burden | Cache key drift if `pip install --upgrade` is not version-pinned |

### Recommendation

Adopt **Option A + Option C**, and **do not adopt Option B** as the primary runner.

1. Option A preserves the zero-dependency offline `make test` invariant (`SCAR-DEP-0001`, `test_setup_venv.py:217`). It delivers 3.6x to 6.9x local speedup with stdlib code only.
2. Option A should place runner logic in `lib/test_runner.py` and expose a thin `BaseScript` wrapper in `scripts/run_tests.py` (`SCAR-ARCH-05`, `SCAR-ARCH-08`).
3. Use `concurrent.futures.ThreadPoolExecutor` to supervise `subprocess.run(..., capture_output=True)` child processes (`python3 -m unittest -v -f <module>`) with `PYTHONDONTWRITEBYTECODE=1`. This avoids `multiprocessing` `fork` hazards (`SCAR-LANG-PYTHON-CONC-0001`) and `Popen.wait` pipe deadlocks (`SCAR-LANG-PYTHON-SYS-0001`).
4. Support `--tests-dir`, `--pattern`, `--jobs` (`JOBS=N`, default `min(os.cpu_count() or 1, 8)`), `--failfast`, and `--exclude`. Standalone `scripts/run_tests.py` runs default to zero exclusions, while `Makefile` `test:` passes `--exclude test_static_analysis.py` after `test-static`. Also add `--shard i/N` (round-robin over size-sorted modules) and `--timings` using `time.perf_counter()` (`SCAR-LANG-PYTHON-TIME-0002`).
5. Under Option C, remove the four duplicate pre-steps from `.github/workflows/ci.yml` and cache `.venv` with pinned `ruff` and `semgrep` versions. In `Makefile`, `VENV_PYTHON` is an absolute path (`$(MKFILE_DIR)/.venv/bin/python`, lines 3, 12, and 13) checked with raw string inequality at line 376. Normalize `$(abspath $(PYTHON))` against `$(abspath $(VENV_PYTHON))` in `Makefile` (or pass absolute `PYTHON="$PWD/.venv/bin/python"` in CI) so `test_semgrep_graduated_scars.py` runs once.
6. Defer multi-job CI sharding (`--shard 1/2`, `2/2`) until single-job CI exceeds 2.5 minutes again. Single-job Option A plus Option C already cuts CI from 8 minutes to about 2 minutes with zero extra runner overhead.

## 7. Existing Contract Tests Requiring Renegotiation (`SCAR-ARCH-0023`)

Before changing `Makefile` or `.github/workflows/ci.yml`, follow-up tickets must renegotiate seven existing contract test files:

1. [`tests/cross_agent_helpers.py`](../tests/cross_agent_helpers.py) (`check_makefile_test_discovery`, lines 50 to 117): Pins `$(PYTHON) -m unittest discover` in the `Makefile` `test:` recipe. Update it to validate the parallel runner while requiring `$(PYTHON)`, `$(TESTS_DIR)`, and `test-static` prerequisite ordering.
2. [`tests/test_local_tickets.py`](../tests/test_local_tickets.py) (lines 535 to 560): Asserts `"unittest discover"` inside the `Makefile` `test:` recipe. Update it alongside `check_makefile_test_discovery` in Ticket 2.
3. [`tests/test_cross_agent_compatibility.py`](../tests/test_cross_agent_compatibility.py) (lines 1249 to 1291): Unit-tests `check_makefile_test_discovery()` against `unittest discover` fixtures. Update those fixtures in Ticket 2 when `check_makefile_test_discovery()` transitions to the parallel runner contract.
4. [`tests/test_make_test_discovery.py`](../tests/test_make_test_discovery.py) (lines 260 to 372, 476 to 484, 575 to 832):
   - Lines 260 to 372 verify `make -s -f Makefile test TESTS_DIR=<tmp>` discovery and `SCAR-TEST-09` exit code `2`. Lines 575 to 832 verify terminal title suppression and `TEST_ENV` Git config isolation (`GIT_CONFIG_GLOBAL`, `GIT_CONFIG_NOSYSTEM`). Option A must preserve every one of these contracts verbatim.
   - Line 476 (`test_ci_workflow_runs_mcp_tests_via_unittest_runner`) pins `python3 -m unittest -v -f tests/test_mcp_server.py` in `.github/workflows/ci.yml`. Renegotiate this assertion in Ticket 3 when deduplicating CI steps.
5. [`tests/test_compat_architecture_scars.py`](../tests/test_compat_architecture_scars.py) (lines 239 to 256): Asserts `.github/workflows/ci.yml` lists all four standalone pre-step test filenames. Renegotiate it in Ticket 3 to verify `make test` coverage instead.
6. [`tests/test_semgrep_graduated_scars.py`](../tests/test_semgrep_graduated_scars.py) (line 1549): Asserts unpinned `install --upgrade ruff semgrep` inside `Makefile`. Renegotiate it in Ticket 3 if `setup-venv` adopts pinned tool versions for deterministic CI caching.
7. [`tests/test_setup_venv.py`](../tests/test_setup_venv.py) (lines 153, 177, 237 to 273):
   - Lines 153 and 177 assert unpinned `install --upgrade ruff semgrep` arguments from `make setup-venv`. Update them if Ticket 3 pins versions.
   - Lines 247 to 248 enforce exact anchored regexes `^\s*run:\s*make setup-venv\s*$` and `^\s*run:\s*make test\s*$` on `.github/workflows/ci.yml`. Update both regexes in Ticket 3 for cache-conditional venv setup and `make test PYTHON=...`.
   - Line 271 pins the standalone MCP unittest line in `.github/workflows/ci.yml`. Update it in Ticket 3 while keeping `setup-venv` opt-in for offline targets.

## 8. Recommended Phased Implementation Roadmap

Split implementation into small, independent pull requests (`SCAR-CRAFT-0007`, `SCAR-ARCH-0013`):

1. **Ticket 1 (Prerequisite): Fix `lib/ticket_state.py` circular import**: Break the `lib.ticket_state` and `lib.config` cycle. Add a cold-process import test covering all `tests/test_*.py` suites.
2. **Ticket 2 (Option A): Implement stdlib parallel runner**: Add `lib/test_runner.py`, `scripts/run_tests.py`, and hermetic unit tests. Support `JOBS`, `--failfast`, `--shard`, `--exclude`, and `SCAR-TEST-09` reflex parity. Wire `Makefile` `test:` with `JOBS ?= auto` and normalize `$(abspath $(PYTHON))` against `$(abspath $(VENV_PYTHON))`. Deduplicate `test_static_analysis.py` via `--exclude` and update `cross_agent_helpers.py`, `test_local_tickets.py`, and `test_cross_agent_compatibility.py`.
3. **Ticket 3 (Option C): Clean up and cache GitHub Actions CI**: Remove the four duplicate pre-steps from `.github/workflows/ci.yml`. Cache `.venv` with pinned `ruff` and `semgrep` versions. Run `make test PYTHON="$PWD/.venv/bin/python"` so `test-semgrep` runs once. Update CI assertions in `test_compat_architecture_scars.py`, `test_make_test_discovery.py`, `test_semgrep_graduated_scars.py`, and `test_setup_venv.py`.
4. **Ticket 4 (Optional): Shrink tail stragglers**: Consolidate all 11 bundled `MaintainScarsScript pending` checks into one shared contract test. This saves about 53.5s local and 85s CI CPU time. Evaluate splitting `test_hooks.py` and `test_state_machine.py` if CI approaches 2.5 minutes again.

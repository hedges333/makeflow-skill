# 15. CI and Test Harness Engineering

This manual covers parallel-safe testing, fast CI pipelines, duration-weighted test sharding, and reproducible toolchain caching for user projects.
Load this manual in Target 15 and Target 20 for greenfield repos, new test harnesses, or CI workflow edits.
Leave routine bugfix tickets free of CI setup overhead.

## 1. Detection Markers

`lib/reference_manuals.py` routes this manual automatically when Target 15 detects these cross-stack CI or dependency automation markers:

- `.github/workflows/`, `.github/dependabot.yml`, `.gitlab-ci.yml`, `.forgejo/workflows/`, `renovate.json`, or explicit `ci_and_test_harness` alias

## 2. Two-Stage Adoption Ladder

Adopt CI and test harness practices in two stages so small projects stay simple and large suites scale cleanly.

### Stage 1: Day-1 Defaults (Greenfield and Small Projects)

Apply four lightweight defaults from the first commit:

1. Keep every test parallel-safe from test one (`SCAR-TEST-0051`).
   Use ephemeral temp directories (`SCAR-TEST-0045`), `127.0.0.1:0` sockets or temp Unix sockets, and isolated database transactions or schemas.
   Pass explicit config and paths instead of mutating ambient environment variables or process working directories.
2. Run idiomatic parallel test runners locally when the stack supports them (`SCAR-TEST-0051`).
   Look up the `Parallel Test` command in `skills/makeflow/references/polyglot/<lang>.md`.
   Cap local workers to detected CPU affinity (`min(affinity_cpus, cap)`) instead of spawning unbounded processes.
3. Separate fast static checks from test execution in CI (`SCAR-CI-0023`).
   Run linters, format checks, type checks, and doc checks in a concurrent `static-and-validate` job alongside tests.
4. Exact-pin dev and CI tools in lockfiles and cache them cleanly (`SCAR-CI-0024`).
   Pin linters and analyzers in a lockfile or `requirements-dev.txt`.
   Key CI caches on lockfile hashes (`hashFiles(...)`) plus OS and runtime version.
   Pair exact pins with grouped Dependabot or Renovate pull requests so tool updates stay current.

### Stage 2: Scale-Up Patterns (Suites Over ~60s or Multi-Worktree Hosts)

Add four scale-up patterns once the test suite exceeds roughly 60 seconds or runs on shared multi-worktree hosts:

1. Use duration-weighted Longest Processing Time (LPT) matrix test sharding (`SCAR-CI-0023`).
   Enable `fail-fast: false` across shards so every failure surfaces in one CI run.
   Print slowest-test timings (`--durations=10` or `TIMINGS=10`) on every run to expose emerging bottlenecks.
   Avoid alphabetical or raw file-size sharding.
   Subprocess, compiler, and analyzer tests take far longer per byte than pure unit files, so size-based shards create severe stragglers.
   Check in or cache a measured timing manifest (for example `tests/test_timings.json`).
   Assign tests in descending duration order to the lightest shard bin using greedy LPT bin-packing.
   Fall back to byte size only for new unmeasured test files.
2. Degrade optional timing and cache manifests gracefully on corruption (`SCAR-STORAGE-0018`).
   Treat timing manifests, shard caches, and build hints as best-effort optimization inputs.
   Catch `OSError`, `UnicodeDecodeError`, and JSON or schema parse errors.
   Emit a warning or debug message and fall back to deterministic defaults instead of aborting the runner.
   Validate loaded entries for non-empty string keys and finite non-negative numbers before use.
3. Require one lightweight aggregator job for branch protection (`SCAR-CI-0023`).
   Configure one final `validate` job with `needs: [...]` and `if: always()`.
   Check that every upstream job result equals `success`.
   Require only that aggregator check in branch protection so changing matrix shard counts never breaks merge rules.
4. Bound local concurrency and share host-wide slot pools (`SCAR-TEST-0051`, `SCAR-SYS-0008`).
   Detect container and cgroup CPU limits via affinity checks (`os.sched_getaffinity(0)` where supported) and apply `min(affinity_cpus, cap)`.
   On multi-worktree hosts or heavy analyzers, coordinate slots with atomic `mkdir` locks (`SCAR-SYS-0008`) and POSIX signal cleanup (`SCAR-SYS-0007`).

## 3. Forge-Neutral Mapping

Apply the same architecture across every CI forge:

| Practice | GitHub Actions | GitLab CI | Forgejo Actions |
| :--- | :--- | :--- | :--- |
| Fast static job | Concurrent `static-and-validate` job | Parallel `static` stage job | Concurrent `static-and-validate` job |
| Lockfile cache key | `hashFiles('requirements-dev.txt')` | `cache:key:files: [requirements-dev.txt]` | `hashFiles('requirements-dev.txt')` |
| Matrix test shards | `strategy.matrix.shard` + `fail-fast: false` | `parallel: N` (`CI_NODE_INDEX`/`CI_NODE_TOTAL`) | `strategy.matrix.shard` + `fail-fast: false` |
| Stable required check | Single `if: always()` `validate` job | Required pipeline status or final gate job | Single `if: always()` `validate` job |
| Automated pin bumps | `.github/dependabot.yml` or `renovate.json` | `renovate.json` | `renovate.json` |

## 4. Concise Reference Examples

### GitHub Actions Workflow (Stage 1 + Stage 2)

```yaml
name: CI
on:
  pull_request:
    branches: [ main ]
  push:
    branches: [ main ]

jobs:
  static-and-validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        id: py
        with:
          python-version: '3.11'
      - uses: actions/cache@v4
        id: cache-venv
        with:
          path: .venv
          key: venv-${{ runner.os }}-py${{ steps.py.outputs.python-version }}-${{ hashFiles('requirements-dev.txt') }}
      - if: steps.cache-venv.outputs.cache-hit != 'true'
        run: python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
      - run: .venv/bin/ruff check .

  test-shard:
    runs-on: ubuntu-latest
    strategy:
      fail-fast: false
      matrix:
        shard: [1, 2, 3, 4]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        id: py
        with:
          python-version: '3.11'
      - uses: actions/cache@v4
        id: cache-venv
        with:
          path: .venv
          key: venv-${{ runner.os }}-py${{ steps.py.outputs.python-version }}-${{ hashFiles('requirements-dev.txt') }}
      - if: steps.cache-venv.outputs.cache-hit != 'true'
        run: python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
      - run: make test-shard SHARD="${{ matrix.shard }}/4" TIMINGS=10

  validate:
    needs: [static-and-validate, test-shard]
    if: always()
    runs-on: ubuntu-latest
    steps:
      - env:
          STATIC_RESULT: ${{ needs.static-and-validate.result }}
          SHARD_RESULT: ${{ needs.test-shard.result }}
        run: |
          if [ "$STATIC_RESULT" != "success" ] || [ "$SHARD_RESULT" != "success" ]; then
            echo "CI failed: static=$STATIC_RESULT shards=$SHARD_RESULT" >&2
            exit 1
          fi
```

### Grouped Dependabot Configuration (`.github/dependabot.yml`)

```yaml
version: 2
updates:
  - package-ecosystem: "pip"
    directory: "/"
    schedule:
      interval: "weekly"
    groups:
      dev-tooling:
        patterns:
          - "*"
  - package-ecosystem: "github-actions"
    directory: "/"
    schedule:
      interval: "weekly"
    groups:
      github-actions:
        patterns:
          - "*"
```

### Grouped Renovate Configuration (`renovate.json`)

```json
{
  "$schema": "https://docs.renovatebot.com/renovate-schema.json",
  "extends": ["config:recommended"],
  "packageRules": [
    {
      "groupName": "ci-and-dev-tooling",
      "matchManagers": ["github-actions"],
      "matchDepTypes": ["action"]
    },
    {
      "groupName": "ci-and-dev-tooling",
      "matchManagers": ["npm"],
      "matchDepTypes": ["devDependencies"]
    },
    {
      "groupName": "ci-and-dev-tooling",
      "matchManagers": ["cargo"],
      "matchDepTypes": ["dev-dependencies"]
    },
    {
      "groupName": "ci-and-dev-tooling",
      "matchManagers": ["pip_requirements"],
      "matchFileNames": ["requirements-dev.txt"]
    }
  ]
}
```

## 5. Related Manuals and Scars

- [`02_archaeology_and_planning.md`](./02_archaeology_and_planning.md): Three-tier conditional CI routing during Target 15 and Target 20.
- [`04_testing_isolation.md`](./04_testing_isolation.md): Parallel-safe test invariants, hermetic fixtures, and ephemeral temporary directories.
- [`11_polyglot_monorepos.md`](./11_polyglot_monorepos.md): Polyglot manifest discovery and per-stack `Parallel Test` commands.
- `SCAR-CI-0023`: Serial CI monolith and brittle per-shard branch protection.
- `SCAR-CI-0024`: Unpinned CI tooling breaking cache parity and stale pin drift.
- `SCAR-TEST-0051`: Parallel-safe test state and CPU-affinity worker caps.
- `SCAR-STORAGE-0018`: Graceful degradation for optional timing and cache manifests.

When editing CI workflows in Targets 15 to 30, query `workflow_query_scars` with `category="CI"` without `excludeCategories: ["WORKFLOW"]`.

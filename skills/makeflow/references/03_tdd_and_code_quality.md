# 03. TDD and Code Quality Protocol (`Target 30`)

This manual covers test-driven development (TDD, writing tests before production code), small edits, and documentation updates.

## 1. Review Before Edit (`SCAR-PROC-0104`)

Follow six rules before you modify any source file:

1. Read the file, its imports, its type signatures, and its comments first (`SCAR-PROC-0104`).
2. Make minimal, confident edits that solve the ticket. Do not rewrite an entire module when a three-line fix works.
3. Leave unrelated defects or style issues untouched, and note them for a separate ticket.
4. Read applicable Tier 1 core scars (`09_synthetic_scars_catalog.md`, `skills/makeflow/references/scars/`). Run two focused `workflow_query_scars` calls (`workflowPhase: "Target 30: tdd"`, task-specific `query` keywords, `refreshLoaded: true`) across `.workflow/scars/scars_registry.db` and configured `scars.databases` tiers. Query active languages, frameworks, and diagnostic codes first. Then query `language: "universal"` with `excludeCategories: ["WORKFLOW"]`.
5. Enforce idiomatic layer separation from `skills/makeflow/references/polyglot/<lang>.md` and one-way dependencies (`entrypoints -> library`) under `SCAR-ARCH-0008` and `SCAR-ARCH-0005`.
6. Read `.workflow/state/20_plan.md`, `04_testing_isolation.md`, `10_security_and_data_isolation.md`, `14_design_patterns_and_architecture.md`, and [`resources/tdd/00_index_and_tdd_synthesis.md`](./resources/tdd/00_index_and_tdd_synthesis.md) before writing Red tests. Read `.workflow/state/20_plan.md` in full from disk with pagination rather than a summary (`SCAR-PROC-0160`). This disk read is mandatory in fresh `tdd-worker` subagents, after `/compact`, and on session resume. An uncompacted `"supervisor"` that authored the approved plan in this session may skip a duplicate `read_file`. Follow planned OO patterns, cohesion boundaries, pre-agreed public seams, and carried-forward scar guardrails (`SCAR-TEST-0046` through `SCAR-TEST-0049`).

## 2. Red-Green-Refactor TDD Loop

Check `workers["tdd-worker"].mode` (default `"supervisor"`). When `"supervisor"`, run the TDD slices directly in the supervisor session without calling `invoke_subagent`. When `"subagent"`, apply subagent dispatch. In multi-agent runtimes, fork `tdd-worker` via `invoke_subagent` and enforce Immediate Supervisory Halt (`tool_calls: []`) until `<SYSTEM_MESSAGE>` wakeup (`SCAR-PROC-0095`). Scale the slice count to the complexity tier in `.workflow/state/20_plan.md` (`SCAR-TEST-0046`). Run `1` slice without padding on trivial fixes, or run ordered vertical slices sequentially for multi-behavior tasks. On multi-slice tasks, each subsequent `witness-red` archives the prior verified Green cycle into `completed_cycles` inside `.workflow/state/30_tdd_receipt.json` (which stays `[]` on single-slice tasks). Execute each slice in three ordered phases.

### Phase 1: Red (Failing Test First)

1. Write unit tests for the active slice at the declared public seam with independent literal expectations (`SCAR-TEST-0047`). Mock only external system boundaries. Derive tests from Section 2 Given-When-Then scenarios (`skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md`). If `planning.bddMode` is `full_gherkin` and a BDD runner exists, author matching `.feature` files too.
2. If the subproject has no test files, create the smoke test approved in Target 20 first.
3. Run the targeted subproject test command (`red_exit != 0`). Inspect the output to confirm Red fails on missing behavior, not a syntax typo (`SCAR-TEST-0048`).
4. Never write feature code before watching the test fail. If production code precedes a failing test, delete that code and start fresh from Red.
5. If tests live in a dedicated test directory, run `make -f .workflow/state/Makefile witness-red TEST_DIR=<dir> TEST_CMD="<cmd>"` (`SCAR-TEST-0012`).

### Phase 2: Green (Minimal Production Code)

1. Write the smallest production code change that makes the failing test pass.
2. Follow [`14_design_patterns_and_architecture.md`](./14_design_patterns_and_architecture.md): favor object composition over deep inheritance, and apply Game Programming Patterns in game subprojects.
3. Balance encapsulation with speed: use an ORM (a library that maps database rows to objects) by default, and place parameterized SQL or NoSQL queries inside repositories for large datasets.
4. Run the targeted subproject test command and make sure that all targeted tests pass (`green_exit == 0`).
5. If `.workflow/state/30_tdd_receipt.json` exists, run `make -f .workflow/state/Makefile verify-green` (`SCAR-TEST-0012`). Keep sealed test files, commands, and commits unchanged.

### Anchored TDD Receipts (`SCAR-TEST-0012`)

The `witness-red` gate writes `.workflow/state/30_tdd_receipt.json` with a cryptographic seal (a tamper-detection hash) over Git `HEAD`, `test_cmd`, and test files. The seal also hashes these core governance files:

- `scripts/tdd_guard.py`
- `scripts/workflow_gates.py`
- `scripts/emit_reflex.py`
- `lib/active_state.py`
- `lib/approval_state.py`
- `lib/base_script.py`
- `lib/commit_msg.py`
- `lib/config/__init__.py`
- `lib/config/agent_paths.py`
- `lib/config/defaults.py`
- `lib/config/loader.py`
- `lib/config/normalizers.py`
- `lib/config/paths.py`
- `lib/config/planning.py`
- `lib/config/scar_locations.py`
- `lib/forges/__init__.py`
- `lib/forges/base.py`
- `lib/forges/github.py`
- `lib/forges/gitlab.py`
- `lib/forges/gitlab_client.py`
- `lib/forges/pure_git.py`
- `lib/forges/registry.py`
- `lib/gates/__init__.py`
- `lib/gates/artifact_relock.py`
- `lib/gates/auto_remediate.py`
- `lib/gates/autopilot_gates.py`
- `lib/gates/cancel_gates.py`
- `lib/gates/commit_gates.py`
- `lib/gates/intake_gates.py`
- `lib/gates/main_sync.py`
- `lib/gates/parking_gates.py`
- `lib/gates/plan_validation.py`
- `lib/gates/plugin_gates.py`
- `lib/gates/state_makefile.py`
- `lib/gates/sync_gates.py`
- `lib/gates/trial_merge.py`
- `lib/gates/workflow_gates.py`
- `lib/gates/workflow_gates_cli.py`
- `lib/git_ancestry.py`
- `lib/git_index.py`
- `lib/gnu_make.py`
- `lib/guards/__init__.py`
- `lib/guards/db_safety.py`
- `lib/guards/regression_gate.py`
- `lib/guards/shell_safety.py`
- `lib/guards/static_receipt.py`
- `lib/guards/tdd_guard.py`
- `lib/reference_manuals.py`
- `lib/reflex.py`
- `lib/repo_tree.py`
- `lib/report_renderers.py`
- `lib/signal_trap.py`
- `lib/simple_english.py`
- `lib/state_reports.py`
- `lib/sync_state.py`
- `lib/ticket_state.py`
- `lib/trackers/__init__.py`
- `lib/trackers/base.py`
- `lib/trackers/cli.py`
- `lib/trackers/github.py`
- `lib/trackers/gitlab.py`
- `lib/trackers/http_client.py`
- `lib/trackers/local.py`
- `lib/trackers/openproject.py`
- `lib/trackers/registry.py`

The tree hash covers untracked fixtures such as `conftest.py` and ignores cache folders such as `__pycache__` and `.pytest_cache`. Dual-anchor toolchain hashing protects the executing plugin root unconditionally with zero exemptions. Inside a Makeflow checkout, `witness-red` also hashes unplanned workspace governance files and seals approved `planned_governance_files` from `.workflow/state/20_plan.md` into `30_tdd_receipt.json`. The `verify-green` gate verifies the receipt seal, Git `HEAD`, test tree hash, and dual-anchor governance toolchain using only sealed exemptions before replaying the command. It also verifies that `.workflow/state/Makefile` matches the canonical template. Tampering returns a Vector 4 Reflex (a runtime recovery directive) with exit code `2` and appends to `forensic_log`.

The `verify-regression` gate in `lib/guards/regression_gate.py` checks `origin/main` before hashing and running tests. When `status == "CONFLICT"`, it blocks under `SCAR-GIT-0020` without running fast-forward or trial-merge. When `BEHIND_CLEAN` with `ahead_count == 0`, no active Git operation, and disjoint dirty files, it checks `sync.autoFastForwardBeforeRegression`. When enabled, it fast-forwards via `git -c core.hooksPath=/dev/null merge --ff-only`. When fast-forward is skipped due to overlapping dirty files or `ahead_count > 0`, it checks `sync.trialMergeBeforeRegressionOnSkip`. When enabled, it merges the working tree with `origin/main` inside an ephemeral detached worktree. It runs the active subproject regression suite once. It then seals `.workflow/state/30_regression_receipt.json` over the live working-tree hash, Git `HEAD`, command, toolchain hash, Makefile digest, and optional sync metadata. If tests fail or mutate workspace files, `verify-regression` exits with code `2` and removes stale receipts. On semantic conflicts in the merged worktree, it reports the upstream commit summary and points to `prepare-sync`. Before Target 40, `check-regression` verifies the sealed receipt against live ground truth and `.workflow/state/approved_tree.txt`.

The `verify-citation` gate reads cited specification lines directly from immutable Git blobs at witnessed `HEAD`. It also verifies governance toolchain integrity. If a cited file does not exist in the witnessed `HEAD` commit, the gate rejects it with `UNCOMMITTED_WITNESS_FILE`. If a citation points to a blank line or comment line, the gate rejects it with `TRIVIAL_WITNESS_LINE`. Both violations return exit code `2` and roll back Green verification.

The `scripts/pre_tool_guard.py` hook blocks direct writes to installed plugin caches, cross-workspace Makeflow checkouts, and symlinks into caches or `.workflow/state/*`. Inside an active Git-backed Makeflow workspace, direct file tools can edit a protected governance file only when an approved `.workflow/state/20_plan.md` lists it under planned edits. The hook also blocks shell redirection (`>`, `>>`), `truncate`, `sed -i`, `rm`, and `unlink` on protected files. Protected targets include `lib/approval_state.py`, `lib/guards/regression_gate.py`, `lib/guards/static_receipt.py`, `lib/gates/state_machine.py`, `.workflow/state/approvals.json`, `.workflow/state/30_static_receipt.json`, `.workflow/state/30_regression_receipt.json`, `.workflow/state/active_target.json`, `.workflow/state/active_subagent.json`, and `.workflow/state/Makefile`.

### Phase 3: Refactor

1. Wait until `verify-green` exits 0 before touching any test file or fixture (`SCAR-TEST-0049`).
2. Remove duplicate logic in production code and test helpers, keep function interfaces clear, and verify one-way layer boundaries (`entrypoints -> library`, `SCAR-ARCH-0008`).
3. Run the code formatter and linter on the modified files. Update inline docstrings and planned `docs/` or `README.md` files (`SCAR-PROC-0159`, `SCAR-DOC-0016`). Run the planned documentation tree build and check command when configured.
4. Re-run the targeted test command to make sure that tests stay green before starting the next vertical slice.
5. After all planned slices finish, submit `.workflow/state/30_tdd_report.json` via MCP `workflow_submit_report` (`reportType: "tdd_report"`) and run `make -f .workflow/state/Makefile check-report REPORT_TYPE=tdd_report` (`SCAR-PROC-0162`). Then run `make -f .workflow/state/Makefile verify-regression` to execute the full active subproject regression suite and seal `.workflow/state/30_regression_receipt.json`.

### Canonical Target 30 TDD Report Schema (`30_tdd_report.json`, `SCAR-PROC-0162`)

Transition `T30 -> T40` (`adversarial-review`) strictly requires a valid `.workflow/state/30_tdd_report.json` alongside `.workflow/state/30_regression_receipt.json` and `.workflow/state/approved_tree.txt`.
Submit all five fields via `workflow_submit_report(reportType="tdd_report", payload=...)` in both supervisor mode and subagent mode:

| Field | Type and Adequacy Rule | Purpose |
| :--- | :--- | :--- |
| `ticket_id` | Non-empty string | Canonical ticket identifier (for example `GH-372`). |
| `changed_files` | Non-empty list (`>= 1`) of repository-relative file paths | Every source, test, and doc file modified in Target 30. |
| `test_commands_run` | Non-empty list (`>= 1`) of `{command, exit_code, phase}` with at least one `exit_code == 0` entry in phase `"green"` or `"regression"` | Exact Red, Green, Refactor, and Regression commands run (`phase` in `red`, `green`, `refactor`, `regression`). |
| `applied_scars` | List of non-empty scar ID strings | Synthetic scars enforced during implementation. |
| `summary` | Non-empty string | Concise summary of slices, seams, and doc-tree checks. |

Run `make -f .workflow/state/Makefile check-report REPORT_TYPE=tdd_report` to verify exit code `0` before entering Target 40.

## 3. Targeted Subproject Test Loops and Pre-Flight Checks (`SCAR-PROC-0104`, `SCAR-TEST-0009`, `SCAR-TEST-0010`)

In repositories with multiple subprojects (for example `backend/`, `frontend/`, and `scripts/`), keep inner loops fast:

1. Run fast pre-flight structural static analysis before you execute functional tests (`SCAR-TEST-0010`). Catch syntax errors and undefined symbols early using `ruff`, `flake8`, or standard library AST parsers. Run `make -f .workflow/state/Makefile test-static` (`ast-lint` and offline `semgrep-check`) to enforce automated polyglot scars when `semgrep` is installed.
2. Run inner Red-Green loops only inside the modified subproject directory during Target 30 (`SCAR-PROC-0104`).
3. Run targeted tests in tight loops with fail-fast flags (`pytest path/to/test.py::test_name -v -x` or script equivalent) until green (`SCAR-TEST-0009`).
4. Before Target 40, run `make -f .workflow/state/Makefile verify-regression` to catch regressions inside the active subproject.
5. Save cross-subproject full repository test sweeps for Target 50 before commit.

## 4. Documentation Tree (Progressive Disclosure) (`SCAR-DOC-0016`)

Update documentation alongside code across four progressive disclosure tree levels (`SCAR-DOC-0016`, `SCAR-PROC-0159`):

- **Leaf Inline Code Docstrings**: Update doc comments, parameter descriptions, return types, and exceptions in modified files.
- **Branch Subproject READMEs**: Update module README files when public contracts change.
- **Branch Guides and Examples**: Update usage examples and tutorials when flags or APIs change.
- **Root Overview and Changelogs**: If behavior changes, update top-level overview indexes and add ticket-prefixed entries (`- GH-1234:` or `- LOCAL-1234:`) under `## [Unreleased]` in `CHANGELOG.md` (`SCAR-DOC-0016`, `SCAR-PROC-0159`).

When full subproject regression tests pass and `.workflow/state/30_regression_receipt.json` is sealed, lock `.workflow/state/approved_tree.txt` and run `make -f .workflow/state/Makefile adversarial-review` to enter Target 40.

## 5. Upstream Merge-Conflict Protocol During Target 30 (`SCAR-GIT-0020`)

If upstream `origin/main` introduces merge conflicts at Target 30 (or when returning to Target 30 after conflicts at a later target), follow `06_clean_commit_and_pr.md` Section 1 consistently:

1. Stop without altering Git state (`SCAR-GIT-0025`). Inspect the upstream commit summary (`git log --oneline --stat HEAD..origin/main`) and conflicting hunks before dispatching `tdd-worker`.
2. Classify conflicts as trivial/mechanical or complex/semantic, and report affected hunks and trade-offs to the operator.
3. For complex conflicts, prompt the operator whether to draft and approve a conflict-resolution plan or revise `.workflow/state/20_plan.md` at Target 20 before dispatching `tdd-worker`.
4. Never run `git stash push` on uncommitted edits (`SCAR-GIT-0031`). Run `make -f .workflow/state/Makefile prepare-sync` at Target 20 through Target 45. Save pending actions in `.workflow/state/pending_review_actions.json`. Create an operator-approved `wip(sync):` checkpoint commit. Run operator-approved `git rebase origin/main` and resolve conflicts natively. Finish with `make -f .workflow/state/Makefile complete-sync` to return to Target 20 or Target 30.
5. After operator-approved conflict resolution, run `verify-regression`, re-lock `.workflow/state/approved_tree.txt` (`SCAR-GIT-0023`), run `make test-static`, and advance to Target 40 for `adversarial-critic` review (`SCAR-PROC-0105`).

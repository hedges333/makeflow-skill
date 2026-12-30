# 02. Archaeology and Planning (`Target 15` and `Target 20`)

This manual covers codebase archaeology, the Belnap fact table, plan file creation, and the human plan gate.

## 1. Target 15: Codebase Archaeology

Do not plan code edits from guesswork. Inspect the repository first to gather facts.

1. Check `workers["archaeology-worker"].mode` (default `"supervisor"`). Do not run a mandatory upfront full-tree capture. For large cross-cutting core tickets touching more than 5 large modules, prefer `"subagent"` mode for `archaeology-worker` so exploratory reads stay outside the supervisor context window.
2. In `"supervisor"` mode, run archaeology directly without calling `invoke_subagent`. Explore repository paths on demand with `git ls-files --cached --others --exclude-standard` (with path prefixes) or `make -f .workflow/state/Makefile repo-tree` (`COUNT_ONLY=1`, `PATH_PREFIX=<dir>`). That excludes `.git`, `.venv`, and `.gitignore` paths. Prefer MCP `workflow_repo_grep` (or `git grep -n` when chaining shell lookups) to locate symbols before reading large files.
3. In `"subagent"` mode, keep `archaeology-worker` read-only without shell access and fork it via `invoke_subagent`. Direct it to explore on demand via MCP `workflow_repo_tree` using `countOnly` and `pathPrefix` (backed by `git ls-files --cached --others --exclude-standard`), and to search symbols via MCP `workflow_repo_grep` (starting with `countOnly` or `filesOnly` for broad patterns). Empty greenfield repositories report `0 files` without blind probing.
4. Apply grep-first large-file discipline in both modes. Before reading any file larger than 400 lines, locate symbol definitions and call sites with `workflow_repo_grep` or `git grep -n`. Read targeted `StartLine`..`EndLine` windows around matching functions, classes, and call sites instead of paging 2,000 to 4,000 line monoliths sequentially. Reserve full-file reads for small modules or files undergoing broad structural rewrites.
5. In `"subagent"` mode, enforce Immediate Supervisory Halt (`tool_calls: []`) right after `invoke_subagent` (`SCAR-PROC-0095`). Do not run concurrent supervisor file reads or shell commands while the worker runs.
6. Never run live CLI or shell bug-reproduction experiments in the Depth-0 supervisor during Target 15. Direct live bug reproduction to `tdd-worker` at Target 30.
7. Run `make -f .workflow/state/Makefile detect-stack` (or `python3 scripts/detect_stack.py --repo-root . --json`). The detector reports `is_greenfield`, `unrecognized_extensions`, `languages`, `frameworks`, `applications`, `mcp_servers`, top subdirectories, `polyglot_manuals`, `framework_manuals`, and advisory `suggested_packs`. Pass `--include-user-mcp-config` to opt into inspecting the active agent user-global MCP config. When `is_greenfield` is `true`, run the greenfield discovery wizard in Section `1.3`. When `languages`, `frameworks`, and `applications` are empty and `is_greenfield` is `false`, report `unrecognized_extensions` or non-bootstrap files to the operator before assuming a blank project. Verify runtimes and test runners across discovered subprojects.
8. Apply anti-anchoring before reading speculative patches pasted in an issue. Inspect the problem contract, source files, and diagnostics first. Diagnose structural causes instead of locally polishing a speculative snippet.
9. Read sibling modules so that new code matches existing names, OO design patterns, error handling, and return types. Audit module size and cohesion boundaries against `skills/makeflow/references/14_design_patterns_and_architecture.md`. Record **Module Layout and Layer Separation** against `skills/makeflow/references/polyglot/<lang>.md` (`SCAR-ARCH-0008`), and flag structural anti-patterns with Belnap `ESTABLISHED` file evidence.
10. Run bounded temporal archaeology on candidate modified files using MCP `workflow_git_ancestry` (or optional `make -f .workflow/state/Makefile git-ancestry ANCESTRY_PATHS="<paths>"`). Start with `mode: "oneline"` (`limit: 10`), then inspect key guards with `mode: "patch"` (`limit: 3`). Recover historical intent (Chesterton's Fence) and note each existing Purpose Contract that the ticket will `preserve` or `renegotiate` inside `historical_precedents`.
11. Inspect `.workflow/config.json`, environment variables, and database manifests to identify live and test database names.
12. Tag each technical claim with one Belnap truth state (a four-state fact label):
    - `ESTABLISHED`: Proved true by reading source files or test output.
    - `CONTRADICTED`: Proved false by source files or test output.
    - `UNKNOWN`: Not yet checked against source files.
    - `RETRACTED`: Accepted earlier, then disproved by new facts.
13. If a project uses databases and live versus test database names remain `UNKNOWN`, ask the user and offer to save them in `.workflow/config.json`.
14. Apply complexity-scaled BDD discovery (`skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md`). Read `planning.bddMode` from `workflow_get_config` (`""`, `adaptive`, `full_gherkin`, `planning_only`, `ask`). If `planning.bddMode` is a concrete mode (`adaptive`, `full_gherkin`, or `planning_only`), run it directly without calling `ask_question`. If `planning.bddMode` is unset (`""`) or `ask` (`should_prompt_planning_bdd_mode`), call `ask_question` in Target 15 with two questions. Print concise BDD mode descriptions in chat `content` on that `PLANNER_RESPONSE` step (`SCAR-HCI-0008`). In Question 1, ask which concrete mode (`adaptive`, `full_gherkin`, or `planning_only`) to run in this turn. In Question 2, ask whether to save this choice, save `ask`, or do not save any choice. If saving this choice or `ask`, ask for storage scope (`project-local`, `user-global`, or `both`). Save the selected value with `save_planning_bdd_mode` in `lib/config/planning.py`. If the user selects do not save any choice, skip storage scope and leave all config files unchanged. Convert requirements into Given-When-Then scenarios that become unit tests in Target 30.
15. Complete all planning-stage `ask_question` discovery during Target 15 before writing `.workflow/state/20_plan.md` (`SCAR-PROC-0161`). When a ticket or user prompt names an installed unconfigured Scar Pack, ask the operator in Target 15 whether to activate it ticket-only (`.workflow/state/ticket_packs.json`), persist it in `.workflow/config.json` (`packs.enabled`), or skip it. Record active packs, skipped packs, and any planned waivers in `.workflow/state/20_plan.md`. Present complex architectural trade-offs in plain chat and stop (`tool_calls: []`) so the operator can read and reply in text. Never invoke `ask_question` at Target 20 or in the same turn after writing `20_plan.md`. If further clarification is needed after entering Target 20, recover `T20 -> T15` first.
16. If the target subproject has no test runner or test directory, prepare a smoke test template.
17. Classify the underlying failure mechanism and evaluate testing feasibility and execution burden balance (< 100 ms execution budget, hermetic fixtures) (`SCAR-TEST-0011`).
18. Discover repository-scoped hosting mode (`SCAR-GIT-0030`). Check `git remote get-url origin`, `gh` binary, `gh auth status`, and `gh repo view`. If origin does not point to GitHub or CLI checks fail, record `HOSTING_MODE: PURE_GIT`.
19. Scope reference manual loading to Target 15 and the active ticket scope. Read only needed Target 15 manuals (`02_archaeology_and_planning.md`, `14_design_patterns_and_architecture.md`, `09_synthetic_scars_catalog.md`, `10_security_and_data_isolation.md` when touching security or database boundaries, `11_polyglot_monorepos.md` when polyglot, `database_migrations.md` when migration manifests exist, `15_ci_and_test_harness_engineering.md` conditionally per the three-tier CI posture below, and `resources/bdd/00_bdd_discovery_and_scenarios.md`). Defer Target 30 TDD manuals (`03_tdd_and_code_quality.md`, `04_testing_isolation.md`, `polyglot/<lang>.md`) and Target 40 review manuals (`04_six_pillars_adversarial_review.md`) until their respective phases unless the ticket edits them. Load [`15_ci_and_test_harness_engineering.md`](./15_ci_and_test_harness_engineering.md) during Target 15 and Target 20 using a three-tier posture matching `SCAR-ARCH-0008`:
    - **Greenfield repo, new subproject, test harness, or CI workflow**: Apply Stage 1 defaults (and Stage 2 patterns when suites exceed ~60 seconds or share multi-worktree hosts).
    - **Clean existing CI pipeline**: Adapt to existing CI jobs and runners without churn.
    - **Slow serial CI or missing caching on existing repos**: Flag improvements as an optional follow-up ticket instead of expanding an unrelated ticket.
    Discover applicable Tier 1 core scars in `skills/makeflow/references/scars/`. Compose resolved Layer 2 guides (`framework_manuals`) alongside matched Layer 1 guides (`polyglot/<lang>.md`). Apply both guide layers across Target 15, Target 20, and Target 30. Run focused `workflow_query_scars` calls across `.workflow/scars/scars_registry.db` and `scars.databases` tiers. Pass `workflowPhase: "Target 15: archaeology"` and task-specific `query` keywords. Query detected `languages` and `applications` first. Run targeted `workflow_query_scars(framework="<fw>", ...)` calls for each detected framework. Bare `language` queries exclude `SCAR-FW-*` rows automatically. Query `language: "universal"` with `excludeCategories: ["WORKFLOW"]` last.
20. Inspect the subproject for doc comment styles and generator configs (`docs/conf.py`, `mkdocs.yml`, `typedoc.json`, `Doxyfile`, `Cargo.toml`, `Makefile`) (`SCAR-PROC-0159`). Also inventory affected `README.md`, `docs/`, and subproject README pages (`SCAR-DOC-0016`). Adapt to existing conventions, or fall back to `skills/makeflow/references/polyglot/<lang>.md` defaults.
21. Submit structured JSON via MCP `workflow_submit_report` (`reportType: "archaeology"`) in both supervisor mode and subagent mode (`SCAR-PROC-0162`). The server writes `.workflow/state/15_archaeology_receipt.json` and renders `.workflow/state/15_archaeology_receipt.md` atomically without re-reading scanned files. Verify the artifact with `make -f .workflow/state/Makefile check-report REPORT_TYPE=archaeology` before advancing to Target 20. If a concrete contradiction appears, re-read only that source file before drafting `.workflow/state/20_plan.md`.

### 1.1 Post-Archaeology Dependency Coupling Evaluation

If intake proceeded under `ALLOW_BLOCKED=1`, evaluate dependency coupling in Target 15.
Coupling means one module depends directly on another module.
Determine whether active code paths intersect the upstream blocker:

1. If archaeology proves an active technical blocker exists, recommend halting work or switching tickets.
2. If archaeology proves the code paths are decoupled, document the proof in `15_archaeology_receipt.json` via `workflow_submit_report`.
3. Proceed to Target 20 planning only if the implementation can complete safely without the upstream fix.

### 1.2 Canonical Target 15 Archaeology Report Schema (`15_archaeology_receipt.json`, `SCAR-PROC-0162`)

Write every prose field in `15_archaeology_receipt.json` in Simple English: Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point. Define unfamiliar technical terms plainly at first use. Both `workflow_submit_report` and `check-report REPORT_TYPE=archaeology` enforce these prose rules deterministically outside protected spans.

Transition `T15 -> T20` (`approved-plan`) strictly requires a valid `.workflow/state/15_archaeology_receipt.json` with zero Markdown-only fallback.
Submit the required fields (plus optional `historical_precedents` and `notes`) via `workflow_submit_report(reportType="archaeology", payload=...)`:

| Field | Type and Adequacy Rule | Purpose |
| :--- | :--- | :--- |
| `ticket_id` | Non-empty string | Canonical ticket identifier (for example `GH-372` or `LOCAL-1`). |
| `hosting_mode` | `"GITHUB"` or `"PURE_GIT"` | Repository hosting mode discovered under `SCAR-GIT-0030`. |
| `subprojects` | List of non-empty strings (may be `[]` for empty greenfield repos) | Detected subproject roots, runtimes, and layouts. |
| `belnap_facts` | Non-empty list (`>= 1`) of `{claim, truth_state, evidence}` | Verified facts tagged `ESTABLISHED`, `CONTRADICTED`, `UNKNOWN`, or `RETRACTED`. |
| `testing_strategy` | Object `{failure_mechanism, burden_balance, scenarios}` with `>= 1` scenario | Root failure mechanism, burden-balance analysis (`SCAR-TEST-0011`), and acceptance scenarios. |
| `consulted_references` | Non-empty list (`>= 1`) of reference paths | Manuals inspected during Target 15 archaeology. |
| `applicable_scars` | List of `{id, probe}` objects | Tier 1 and SQLite scars plus Socratic probes carried into planning. |
| `historical_precedents` | Optional list of `{path, commits, purpose_contract, disposition}` (`disposition` is `"preserve"` or `"renegotiate"`) | Bounded Git ancestry findings and Chesterton's Fence Purpose Contracts from `workflow_git_ancestry`. |
| `notes` | Optional string | Database isolation, doc standards, and affected doc files. |

Run `make -f .workflow/state/Makefile check-report REPORT_TYPE=archaeology` to confirm exit code `0` before entering Target 20.

### 1.3 Greenfield Guided Stack Discovery and Directory-Layout Proposal Wizard

Run this wizard in Target 15 when `detect-stack` returns `is_greenfield: true`.
Never create project directories, manifests, or source files before Target 20 plan approval.
Check when `languages`, `frameworks`, and `applications` are empty while `is_greenfield` is `false`.
List `unrecognized_extensions` and non-bootstrap files in chat and ask before starting greenfield setup.

Follow six rules across all discovery rounds:

1. **Skip already-answered rounds**: Pre-fill answers already stated in the ticket or user prompt. Skip any round whose choices are already complete.
2. **Use live registry catalogs**: Run `make -f .workflow/state/Makefile detect-stack CATALOG=1 JSON=1` (or `python3 <plugin_root>/scripts/detect_stack.py --catalog --json`) before Round 1. Run `make -f .workflow/state/Makefile detect-stack CATALOG_LANGUAGES=<csv> JSON=1` (or `python3 <plugin_root>/scripts/detect_stack.py --catalog-for-languages <csv> --json`) before Round 2. Never hardcode stale language, framework, or pack lists (`SCAR-ARCH-0010`).
3. **Present option context in chat (`SCAR-HCI-0008`)**: Print concise descriptions for every option in plain chat `content` before or alongside each `ask_question` call.
4. **Use cascading multi-select pickers with clean fallback**: Call `ask_question` with `is_multi_select: true` where supported and rely on the built-in `"Other"` write-in option for unlisted entries. On agents without multi-select UI support, print a concise numbered checklist in plain chat and stop (`tool_calls: []`) so the operator can reply in text.
5. **Run three cascading rounds**:
   - **Round 1 (Archetype and Languages)**: Ask for the project archetype (single-select, for example CLI tool, web app, API service, library, game/simulation, or data/ML pipeline). Ask for primary programming languages (multi-select from live `CATALOG=1` options).
   - **Round 2 (Frameworks and Opt-In Scar Packs)**: Run `make -f .workflow/state/Makefile detect-stack CATALOG_LANGUAGES=<csv> JSON=1` using Round 1 languages. Ask for Layer 2 frameworks filtered to those parent languages (multi-select). Ask for installed compliance or domain packs (multi-select) and `application_mcp` packs (multi-select). When `detect-stack` already found `mcp_servers` on the greenfield repository, pre-fill the matching `application_mcp` packs.
   - **Round 3 (Idiomatic Directory-Layout Proposals)**: Load the matched `polyglot/<lang>.md`, `frameworks/<fw>.md`, and `15_ci_and_test_harness_engineering.md` Stage 1 guides. Print 2 to 3 idiomatic directory layout proposals in plain chat following `SCAR-ARCH-0008` layer separation and `SCAR-TEST-0008` two-tier test isolation. Ask the operator to select or refine one layout before leaving Target 15.
6. **Persist decisions and defer scaffolding to Target 30**:
   - Record the confirmed archetype, languages, frameworks, packs, and chosen directory layout inside `15_archaeology_receipt.json` (`belnap_facts`, `subprojects`, `consulted_references`, and `notes`) via `workflow_submit_report`. On `/compact` or session resume, read `15_archaeology_receipt.json` and never re-quiz the operator.
   - When the operator picks Scar Packs, offer to persist `packs.enabled` in `.workflow/config.json` or keep them ticket-only in `.workflow/state/ticket_packs.json`.
   - Place the approved directory skeleton, bootstrap manifests, and initial smoke test files inside `.workflow/state/20_plan.md` Section 3. Target 30 scaffolds those files under Red-Green TDD after explicit Target 20 plan approval.

## 2. Target 20: Plan File Creation (`20_plan.md`)

Write the implementation plan using the canonical eight-section schema (`SCAR-PROC-0160`).
In Antigravity sessions, write the full plan once to `<brain>/plan.md` with `write_file` (`Overwrite: true`, `ArtifactMetadata: { UserFacing: true, RequestFeedback: true }`).
Run `make -f .workflow/state/Makefile sync-plan SRC=<brain>/plan.md` to copy it to `.workflow/state/20_plan.md` via `safe_copy_file` (`SCAR-SYS-0005`) and validate it in one command.
If `check-plan` reports schema defects, patch `<brain>/plan.md` with targeted `edit_file` edits and re-run `sync-plan`.
Non-Antigravity and OpenCode runtimes continue authoring `.workflow/state/20_plan.md` directly and validating with `make -f .workflow/state/Makefile check-plan`.
Keep Target 30 entry tombstone demotion of `<brain>/plan.md` unchanged (`SCAR-PROC-0103`).
Run `make -f .workflow/state/Makefile approved-plan` (which enforces `check-plan`) before pausing for approval.

### 2.0 Canonical Eight-Section `20_plan.md` Schema (`SCAR-PROC-0160`)

Write every prose section of `.workflow/state/20_plan.md` in Simple English: Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point. Define unfamiliar technical terms plainly at first use. Both `sync-plan` and `check-plan` enforce these prose rules deterministically outside protected spans. Protected spans include code fences, inline code, URLs, links, paths, math, headings, table separators, and Gherkin clauses.

Every `.workflow/state/20_plan.md` file must include these eight top-level `## ` headings in exact order, with non-empty body prose under each heading:

```markdown
# Target 20 Implementation Plan: <TICKET-ID>

## 1. Problem Statement and Root Cause Summary
- State verified defects and the upstream root cause fix (`SCAR-ARCH-0009`) so `tdd-worker` understands why each change exists.

## 2. BDD Discovery and Acceptance Criteria
- Record active `planning.bddMode` and unfenced Given-When-Then scenarios (`skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md`).

## 3. Target Subprojects, Planned File Edits, and Layer Posture
- State target subprojects, languages, and three-tier layer posture (`SCAR-ARCH-0008`).

### Specific Edits to Existing Files
- List exact file paths, layer roles, symbols, and concrete edits.

### New Files to Create
- List exact new file paths, layer roles, and purposes (or `None` if no new files).

### Untouched Files and Scope Quarantine
- List untouched files and quarantined unrelated defects.

## 4. OO Design Patterns, Module Cohesion, and Documentation Standard
- State planned OO patterns (`14_design_patterns_and_architecture.md`), module cohesion choices, doc comment standard, and doc tree command (`SCAR-PROC-0159`). List affected docstrings, API docs, `docs/` pages, and `README.md` sections, or state `None` (`SCAR-DOC-0016`).

## 5. Testing Strategy, Commands, and Burden-Balance Analysis
- State targeted fail-fast commands, full regression commands, smoke tests, existing test changes, DB/temp isolation, and burden-balance analysis (`SCAR-TEST-0011`).

## 6. Red-Green-Refactor TDD Plan
- Sequence failing Red tests, minimal Green code edits, and Refactor verification (`03_tdd_and_code_quality.md`, `04_testing_isolation.md`).

## 7. Socratic Invariant Audit Table
- Include the unfenced Markdown Socratic Invariant Audit Table with header, separator, and verified rows.

## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward
- List consulted `skills/makeflow/references/` manuals, carried-forward scar IDs, and Socratic probes for `tdd-worker`.
```

When a ticket creates or updates a synthetic scar, include the full proposed scar text and metadata fields inside Section 3 outside code fences.
The `check-plan` gate emits a non-blocking warning when Section 3 edits a scar spoke or SQLite scar registry without those fields.

### 2.1 Socratic Pre-Planning Deliberation

Do not draft implementation plans from passive checklists. Before writing `.workflow/state/20_plan.md`, interrogate your proposed solution with these fifteen Socratic questions:

1. **Targeted Test Loops (`SCAR-PROC-0104`, `SCAR-TEST-0009`)**: Will running targeted test loops with fail-fast flags (`-v -x`) isolate failures before running full test suites?
2. **Hermetic Test Isolation (`SCAR-TEST-0008`)**: Can tests run in memory, in temporary directories, or against mock fixtures without touching live databases or systems?
3. **Existing Test Modifications**: If an existing test must change, does the change reflect a true contract update rather than masking a bug?
4. **Comprehensive Coverage**: Do new tests reproduce the conditions and desired behavior addressed by the change request ticket?
5. **Minimal Scoped Edits (`SCAR-PROC-0104`)**: If you keep changes narrow and leave unrelated defects for future tickets, will regressions be less likely?
6. **Two-Tier Scar Discovery**: Did you check Tier 1 scars (`skills/makeflow/references/scars/`)? Did you run both focused `workflow_query_scars` calls (`workflowPhase: "Target 20: plan"`, task-specific `query` keywords) across `.workflow/scars/scars_registry.db` and configured `scars.databases` tiers? Did you include `language: "universal"` with `excludeCategories: ["WORKFLOW"]`?
7. **Code Structure and Layer Separation (`SCAR-ARCH-0008`)**: Does this change place reusable logic, thin entrypoints, and tests in idiomatic language layers without cross-entrypoint imports or unapproved reorganization?
8. **Upstream Root-Cause Remediation (`SCAR-ARCH-0009`)**: Would fixing the root cause upstream keep code simplest without harming other subsystems? Can you remove downstream workarounds instead of patching symptoms further down the control flow?
9. **Preserve Structured Data (`SCAR-ARCH-0010`)**: Does this module scrape prose with regexes for data that already exists as structured JSON upstream? Can consumers read one shared structured store instead?
10. **Red-Green-Refactor TDD Methodology**: Does the plan sequence Red, Green, and post-green Refactor using `03_tdd_and_code_quality.md`, `04_testing_isolation.md`, and `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`? Does it scale slice count to complexity (`1` for trivial fixes, or vertical slices) and declare public seams?
11. **OO Design Patterns and Module Cohesion**: Does the plan follow `14_design_patterns_and_architecture.md` and favor object composition over inheritance? Does it define clear module cohesion and decomposition boundaries?
12. **Available Reference Manuals and Scar Carry-Forward**: Did you inspect applicable manuals in `skills/makeflow/references/`? Did you record their paths, scar IDs, and Socratic probes in `20_plan.md` for `tdd-worker`?
13. **Documentation Impact and Tree Synchronization (`SCAR-DOC-0016`, `SCAR-PROC-0159`)**: Does `20_plan.md` list every affected docstring, `docs/` page, and `README.md` section? Does it specify the doc build and check command?
14. **Anti-Anchoring Discipline**: Did you inspect the problem contract and diagnostics before evaluating any speculative snippet pasted in the issue? Does your plan solve the structural root cause instead of locally polishing an incumbent patch?
15. **Full Proposed Scar Disclosure**: If the ticket creates or updates a synthetic scar, does `.workflow/state/20_plan.md` show the full proposed scar prose and metadata fields instead of a summary? Can the reviewer verify every scar field before implementation begins?

### 2.2 Socratic Invariant Audit Table

Include this audit table in every `.workflow/state/20_plan.md`:

| Invariant / Boundary | Probing Socratic Inquiry | Pre-Implementation Verification / Proof |
| :--- | :--- | :--- |
| **Fail-Fast Targeted Loops** | Which exact subproject test command runs in tight iteration with fail-fast flags (`-v -x`) before full sweeps? | List the exact command with `-v -x` flags. |
| **Red-Green-Refactor TDD Methodology** | Are failing Red tests witnessed before minimal Green edits and Refactor verification (`03_tdd_and_code_quality.md`, `04_testing_isolation.md`)? | State exact Red commands, minimal Green scope, and Refactor checks. |
| **Hermetic Test Isolation** | Can every test run in memory or against mock fixtures without live socket or database calls? | State the fixture strategy and temporary directory path. |
| **Existing Test Modification** | If any existing test is altered, why does this modification not mask a regression? | State the semantic reason, or note that zero existing tests change. |
| **Comprehensive Coverage** | Do new tests model the desired behavior of the new feature or bug fix? | State the ways that new tests will comprehensively cover the requested change. |
| **Minimal Scoped Edits** | What files will remain untouched, and how are unrelated defects quarantined? | List untouched modules and verify ticket scope boundaries. |
| **OO Design Patterns and Module Cohesion** | Does each module apply object composition and clean cohesion boundaries without premature abstractions (`14_design_patterns_and_architecture.md`)? | Name planned OO patterns, module boundaries, and decomposition choices. |
| **Code Structure and Layer Separation** | Does this change place reusable logic, thin entrypoints, and tests in idiomatic language layers without cross-entrypoint imports or unapproved reorganization? | State the layer role of each file and the structural posture (`SCAR-ARCH-0008`). |
| **Documentation Impact and Tree Synchronization** | Are affected docstrings, API docs, `docs/` pages, and `README.md` updates planned with doc-tree build checks (`SCAR-DOC-0016`, `SCAR-PROC-0159`)? | List affected doc files and doc build/check commands, or state `None` with rationale. |
| **Available Reference Manuals and Scar Carry-Forward** | Were `skills/makeflow/references/` manuals and two-query MCP scars checked and carried forward to Target 30? | List consulted manual paths, scar IDs, and Socratic probes in `20_plan.md`. |

### 2.3 Required Plan Disclosures

Include these twelve items in every plan:

1. Target subprojects and programming languages involved in the task.
2. Exact file paths to create or edit, the layer role of each planned file (library module, thin entrypoint, or test), and the three-tier structural posture (`SCAR-ARCH-0008`):
   - **Adapt to clean existing layout**: Place files in the subproject's established layers.
   - **Enforce canonical layout for new subprojects or subsystems**: Follow `skills/makeflow/references/polyglot/<lang>.md` and `entrypoints -> library` one-way dependencies.
   - **Flag messy existing layout at Target 15 and Target 20**: Offer a user choice at Target 20. Either keep in-ticket edits minimal with a follow-up reorganization ticket, or include scoped reorganization with explicit human approval.
3. Targeted subproject test commands for Target 30 and full repository test commands for Target 50.
4. Smoke test files and directories to create if the subproject lacks tests.
5. Any existing tests that must change, paired with the technical reason for each change.
6. Database and file isolation rules proving that tests use `*_test` databases, in-memory stores, or mocks, never production data.
7. Testing Strategy and Burden-Balance Analysis (`SCAR-TEST-0011`): Disclose testing depth against speed and dependency constraints. Prohibit surface-only testing when hermetic boundary testing is feasible.
8. Active Project Documentation Standard and Tree Assembly Command (`SCAR-PROC-0159`): Disclose the doc comment standard and tree command in `20_plan.md`. Use project conventions or `skills/makeflow/references/polyglot/<lang>.md`. List affected inline docstrings, API docs, `docs/` pages, and `README.md` sections, or state `None` (`SCAR-DOC-0016`).
9. OO Design Patterns and Module Cohesion: Disclose object composition, module cohesion, size, and decomposition choices from `14_design_patterns_and_architecture.md`.
10. Red-Green-Refactor TDD Plan: Consult `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`. Declare task complexity (`Trivial`, `Moderate`, or `Complex`), worker round estimate, and pre-agreed public seams. Plan `1` slice with zero padding for trivial fixes, or `2..N` ordered vertical slices for multi-behavior tasks. Disclose failing Red tests, minimal Green steps, and post-green Refactor checks citing `03_tdd_and_code_quality.md` and `04_testing_isolation.md`.
11. Consulted Reference Manuals and Target 30 Scar Carry-Forward: List inspected paths in `skills/makeflow/references/`. Include matched Layer 1 `polyglot/<lang>.md` and Layer 2 `skills/makeflow/references/frameworks/<guide>.md` guides. Record applicable scar IDs and Socratic probes in `20_plan.md` for `tdd-worker`. Include `SCAR-FW-*` results from `workflow_query_scars(framework=...)` queries.
12. Full Proposed Scar Text and Metadata Fields (when creating or updating a synthetic scar): Include every proposed scar field verbatim outside code fences before the Target 20 pause gate. For Tier 1 Markdown spoke scars, include Scar ID, Title, Category, Spoke File, Routing Table row, Wound, Trap, optional Circuit Breaker, Permanent Reflex, and Socratic Probe. For SQLite registry scars, include Scar ID (or tier and category prefix), Title, Category, Languages, Frameworks (when applicable), Workflow Phases, Applies When, Wound, Trap, Circuit Breaker (when applicable or `None`), Permanent Reflex, Socratic Probe, and FTS5 Keywords. The `check-plan` gate emits a non-blocking warning when Section 3 edits scar spokes or `scars_registry.db` without those unfenced fields.

## 3. Human Plan Approval Gate

Target 20 is a mandatory human pause gate (`SCAR-PROC-0102`, `SCAR-PROC-0161`).

1. Run `make -f .workflow/state/Makefile approved-plan` to execute `check-plan` (`SCAR-PROC-0160`), record Target 20, and render `AWAITING_DECLARATION` in `.workflow/state/99_next_action.md`.
2. Print the plan summary in plain chat with a `file://` link to `.workflow/state/20_plan.md`.
3. Never call `ask_question` at Target 20 or in the same turn after writing `20_plan.md` (`SCAR-PROC-0161`).
4. Stop execution with empty tool calls (`tool_calls: []`).
5. Never interpret an `ask_question` reply as plan approval or demote the plan artifact before explicit human approval.
6. Wait for explicit human approval in chat or via `/artifact` before editing any source files.
7. After the user approves the plan, run `make -f .workflow/state/Makefile implementation-diff APPROVED=1` (or `humanPlanApproved: true`). Makeflow automatically hashes `20_plan.md` and records canonical plan approval in `.workflow/state/approvals.json`.

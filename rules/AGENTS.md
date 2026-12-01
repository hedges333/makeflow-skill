# Makefile Workflow Plugin Rules

These rules apply when the `makeflow` plugin is active.

## 1. Chat Presentation, Input, and Artifact Rules

The chat stream is the main presentation surface. The `ask_question` tool is an input prompt, not a display surface.

### 1.1 Target 20 Plan Artifact Lifecycle in Antigravity (SCAR-PROC-103)

Antigravity renders an interactive review panel for artifacts. Follow these rules for implementation plans:

1. Write the implementation plan to `.workflow/state/20_plan.md`.
2. Mirror the plan to `<brain>/plan.md` with the built-in `write_file` tool.
3. Set `Overwrite: true` and `ArtifactMetadata: { UserFacing: true, RequestFeedback: true }`.
4. Always use the single fixed filename `<brain>/plan.md`. Do not create multiple plan files with different names.
5. Print a concise summary in chat with a `file://` link to `.workflow/state/20_plan.md`, then stop tool calls.
6. Accept either `/artifact` approval or verbal chat approval at Target 20.
7. If the user approves the plan, demote the artifact immediately at Target 30 entry.
8. Use the built-in `write_file` tool to overwrite `<brain>/plan.md`.
9. Set `Overwrite: true` and `ArtifactMetadata: { UserFacing: false, RequestFeedback: false }`.
10. Write an approved tombstone body inside `<brain>/plan.md`.
11. Do not use shell `rm` commands to delete artifacts. Overwriting with the built-in tool updates markdown content and companion JSON attributes safely.
12. If `.workflow/state/20_plan_approved.md` exists, never re-execute Target 30 from old artifact notifications. Always verify progress from `.workflow/state/`.
13. Include Testing Strategy and Burden-Balance Analysis (`SCAR-TEST-11`): In Target 20 plans, disclose testing depth against speed and dependency constraints. Prohibit surface-only testing when hermetic boundary testing is feasible.
14. Socratic Pre-Planning Inquiry and Invariant Audit: Before writing `.workflow/state/20_plan.md`, interrogate the solution with Socratic pre-planning inquiries. Include the mandatory Socratic Invariant Audit table (including `Code Structure and Layer Separation` under `SCAR-ARCH-08`) in every plan artifact. Disclose each file layer role, and offer a user choice at Target 20 when an existing layout is messy.
15. Surface OO Patterns, Cohesion, Complexity-Scaled TDD, and Scars: Include OO patterns and module cohesion choices (`14_design_patterns_and_architecture.md`) in `.workflow/state/20_plan.md`. Consult `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md` to declare complexity tier, worker rounds, public seams, and Red-Green-Refactor steps (`03_tdd_and_code_quality.md`, `04_testing_isolation.md`). Set the TDD slice count to `1` without padding for trivial fixes, or `2..N` vertical slices for multi-behavior tasks. Carry forward consulted manual paths, scar IDs, and Socratic probes from two-query `workflow_query_scars` calls (active stack plus `language: "universal"` with `excludeCategories: ["WORKFLOW"]`).
16. Canonical Eight-Section Plan and BDD Mode (`SCAR-PROC-160`): Author all eight canonical sections in `.workflow/state/20_plan.md` and validate them with `make -f .workflow/state/Makefile check-plan`. Concrete `planning.bddMode` values (`adaptive`, `full_gherkin`, `planning_only`) run directly without prompting. If `planning.bddMode` is unset (`""`) or `ask`, run the split two-question Target 15 prompt. Ask which concrete mode to run now and whether to save it, save `ask`, or do not save.
17. Separate Discovery Questions from Plan Approval (`SCAR-PROC-161`): Finish all `ask_question` discovery in Target 15 before writing `.workflow/state/20_plan.md`. Never invoke `ask_question` at Target 20. Never treat an `ask_question` answer as plan approval or demote `<brain>/plan.md` before explicit human approval.

### 1.2 Pause Gates, Question Prompts, and Declaration Authority (SCAR-PROC-102)

1. Enforce human declaration authority (`SCAR-PROC-102`): Stop and wait for explicit human approval at all six pause gates: Target 20 (plan), Target 42 (blocker triage), Target 45 (review), Target 50 (commit), Target 60 (push), and Target 75 (landing).
2. Explicitly prohibit agent self-approval: Agents must never self-approve, self-declare, or bypass any pause gate.
3. If the user must choose between two or more alternatives ($N \ge 2$) outside the six pause gates, call `ask_question`.
4. If a gate has one approval action ($N = 1$), do not call `ask_question` (`SCAR-PROC-161`). Print the proposal in chat with `file://` links and stop tool calls (`tool_calls: []`). This rule covers Plan Approval (Target 20), Blocker Triage (Target 42), Review Approval (Target 45), Commit Approval (Target 50), Push Approval (Target 60), and Landing Approval (Target 75). It applies even when presenting Non-Blocking Observation (NBO) recommendations. At Target 45, write 1 to 2 concise sentences per canonical pillar heading. Link `.workflow/state/40_critic_review.md` instead of pasting full review prose.
5. Before you ask for a decision, print the full facts in the chat message.
6. Add a `file://` markdown link for every file, diff, plan, or review card that you name.
7. When you call `ask_question`, include the full markdown explanation and `file://` links in `content` on that same `PLANNER_RESPONSE` step.
8. Alternatively, print the full details in chat first. Wait for the user to reply after reading them.

### 1.3 Ticket Disambiguation and Commit Protocol

To prevent accidental GitHub issue closures, distinguish local session tasks from remote issues:

1. Label local session tasks with the prefix `LOCAL-<N>`.
2. Label GitHub issues with the prefix `GH-<N>`.
3. For local session tasks, create branches named `feat/local-<N>-<slug>` or `fix/local-<N>-<slug>`.
4. Never use bare integer branch names for local tasks.
5. On local session commits, write `Ticket: LOCAL-<N>`.
6. Never write `closes #<N>`, `Closes #<N>`, or bare `#<N>` in local commit messages.

### 1.4 Explicit Six Pillars Manual Path in Critic Dispatch (SCAR-PROC-105)

When you run or dispatch workers at Target 15, Target 30, or Target 40 (`adversarial-critic`), anchor explicit manual paths:

1. Always include the explicit workspace path `skills/makeflow/references/04_six_pillars_adversarial_review.md` in the dispatch prompt or supervisor review checklist.
2. Instruct the critic to audit the diff against that manual and format findings under the canonical six headings.
3. Never substitute an informal prompt summary for the explicit manual reference.
4. Anchor explicit workspace paths in Target 15 (`archaeology-worker`: `02_archaeology_and_planning.md`, `14_design_patterns_and_architecture.md`, `09_synthetic_scars_catalog.md`, `11_polyglot_monorepos.md`). Also anchor Target 30 paths (`tdd-worker`: `.workflow/state/20_plan.md`, `03_tdd_and_code_quality.md`, `04_testing_isolation.md`, `14_design_patterns_and_architecture.md`, `09_synthetic_scars_catalog.md`, `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`, `polyglot/<lang>.md`). Pass planned slice counts, worker rounds, scar IDs, and Socratic probes.
5. Full Plan Reading (`SCAR-PROC-160`): Read `.workflow/state/20_plan.md` in full from disk with pagination when long, whether `tdd-worker` runs in `"supervisor"` or `"subagent"` mode. Never replace `.workflow/state/20_plan.md` with a summary.

### 1.5 Predetermined Subagent Tool Mounting (GH-83, GH-108)

In Antigravity CLI, `agents/*.md` files declare `name`, `description`, and `tools:` for `invoke_subagent`.

1. Declare component permissions in `agents/*.md` using only `name`, `description`, and a `tools:` list.
2. Grant `write_file`, `edit_file`, and `run_command` to `tdd-worker` in `tools:`.
3. Grant `run_command` without `write_file` or `edit_file` to `adversarial-critic` and `triage-worker` in `tools:`.
4. Omit `write_file`, `edit_file`, and `run_command` from `archaeology-worker` so it stays read-only.
5. Never list `call_mcp_tool`, `list_resources`, or `read_resource` in `tools:` because the runtime mounts MCP tools automatically.

### 1.6 Synthetic Scar Creation Lifecycle and Two-Tier Discovery

Synthetic Scars use a multi-tier storage and discovery lifecycle built on the Two-Tier core and local model:

1. Tier 1 core scars live in `skills/makeflow/references/scars/`, `skills/makeflow/references/polyglot/`, and bundled `skills/makeflow/data/scars_registry.db`.
2. Tier 2 project-local scars live in `.workflow/scars/scars_registry.db`.
3. User-wide agent scars live in `<agent_plugin_data>/scars_registry.db`. Shared team SQLite databases live in the ordered `scars.databases` list. Higher-precedence tiers override matching scar IDs in lower tiers.
4. If a core scar is a ticket deliverable, scope it in Target 15 and plan it in Target 20.
5. Author and test core scars with `tdd-worker` at Target 30 on a feature branch, and review in Target 40.
6. Target 90 never creates or modifies core catalog files on `main`.
7. At Target 90, run the Rapid-Regret Miner via `scripts/scar_miner.py`. Offer project, user-wide agent, or custom SQLite database storage (with optional `--id` override). Save optional custom database paths into `scars.databases` for `user-global`, `project-local`, or `both` configs.
8. Offer to submit an upstream enhancement issue on `hedges333/makeflow-skill` after local save. Require explicit human confirmation (`--approved`) under `SCAR-PROC-108` and omit assigned integer scar IDs.
9. Record merged and earned scar IDs in `.workflow/history.json` and `.workflow/history.md`. Update `CHANGELOG.md` under `## [Unreleased]` and prompt the user for a release.
10. During Target 15, Target 20, Target 30, Target 40, and Target 70, inspect `skills/makeflow/references/scars/`. Also query all configured `scars.databases` tiers via `workflow_query_scars`.

### 1.7 Full Discussion and Comment Thread Ingestion at Intake (SCAR-PROC-107)

When ingesting an assigned issue at Target 10:

1. Fetch the full discussion thread with `gh issue view <number> --comments` (or platform API equivalent).
2. Review all thread comments for course corrections, design updates, and architectural constraints.
3. Consolidate discussion updates into `.workflow/state/10_ticket.md` before drafting the Target 20 plan.
4. If comments exist on the issue, do not rely on the initial issue description alone.

### 1.8 Critic Observation Triage and Anti-Proliferation Protocol (SCAR-PROC-108)

To prevent ticket backlog inflation from review observations:

1. Before proposing a new ticket, search open issues with `gh issue list`.
2. Link the observation to any existing issue to prevent duplicate tickets.
3. If an observation is very related to active ticket scope, treat it as a blocker for `tdd-worker`.
4. If an observation is somewhat related, offer a plain chat choice to roll up or file a ticket. Never call `ask_question`.
5. If an observation is totally unrelated, propose a new ticket after deduplication.
6. If an observation has negligible risk or outsized complexity, perform conscious dismissal and document technical rationale without filing an issue.
7. Wait for explicit human confirmation at the human escalation gate before creating any issue.
8. Autonomous ticket creation is strictly prohibited.

### 1.9 Target 40 Model Picker Configuration Bypass and Turn Pause Invariant (GH-81)

When entering Target 40 adversarial review:

1. If `.workflow/config.json` specifies `workers` or `"inherit"`, bypass the interactive model picker prompt.
2. When model selection is unconfigured in interactive IDEs, prompt the user to switch the model picker to a deep-reasoning model.
3. Stop tool calls (`tool_calls: []`) to pause before dispatching `adversarial-critic`. Never dispatch the critic subagent in the same turn as the model picker prompt.
4. Before dispatching `adversarial-critic` in `"subagent"` mode on long sessions, recommend running `/compact` or opening a fresh session at Target 00 (`read-init-d`) so prompt cache loss stays cheap.

### 1.10 Target 60 Pre-Push Rebase and Critic Re-Audit Invariant (GH-126)

When resolving pre-push rebase conflicts at Target 60:

1. Never rebase autonomously without explicit operator direction (`SCAR-GIT-20`, `SCAR-GIT-25`).
2. Rebase conflict resolution invalidates the staged Merkle tree lock (`SCAR-GIT-23`).
3. Re-stage all resolved changes and update the approved tree lock: `git add -A && git write-tree > .workflow/state/approved_tree.txt`.
4. Run pre-flight static checks (`make test-static`).
5. Re-dispatch `adversarial-critic` with explicit manual path `skills/makeflow/references/04_six_pillars_adversarial_review.md` (`SCAR-PROC-105`) before advancing to push.
6. Advance target from `T60` to `T40` in the Makefile DAG to complete the adversarial re-audit.

### 1.11 Prohibit Arbitrary Output Limits and Require Volume Triage Interview (SCAR-TOOL-16)

When inspecting or triaging information sources:

1. Never unilaterally append arbitrary `--limit`, `-n`, or truncation flags (`head -n`, `--limit 10`).
2. If high output volume threatens context limits, halt tool execution immediately.
3. Report the volume risk and interview the user to select one of four paths:
   - Revise the directive or filter criteria.
   - Impose explicit user-approved limits.
   - Count total rows first before reading detailed content.
   - Proceed without limits.

### 1.12 Canonical Plugin and Repository Path Map

When you reference plugin files, use these repository paths:

1. Root manifests: `./hooks.json`, `./plugin.json`, `./mcp_config.json`, and `./default_config.json` live at the repository root.
2. MCP server: `./mcp/server.py` implements the workflow MCP server.
3. CLI entrypoints: `./scripts/*.py` holds executable entrypoints including `scripts/pre_tool_guard.py`, `scripts/workflow_gates.py`, `scripts/tdd_guard.py`, `scripts/emit_reflex.py`, and `scripts/session_start.py`.
4. Shared libraries: `./lib/*.py` holds shared logic including `lib/pre_tool_guard.py`, `lib/workflow_gates.py`, `lib/regression_gate.py`, `lib/shell_safety.py`, and `lib/config.py`.
5. Hook delegation: `scripts/pre_tool_guard.py` delegates hook execution to `lib/pre_tool_guard.py`, which delegates shell and config checks to `lib/shell_safety.py` and `lib/config.py`.
6. Rules and skill docs: `./rules/AGENTS.md` holds plugin rules, and `./skills/makeflow/SKILL.md` indexes manuals in `skills/makeflow/references/`.
7. Non-existent paths: No `hooks/` directory exists in this repository.

### 1.13 Immediate Supervisory Halt During Subagent Execution (SCAR-PROC-95)

Each worker role in `workers` (`archaeology-worker`, `tdd-worker`, `adversarial-critic`, `triage-worker`, `synthetic-scar-importer`, `socratic-probe-writer`) runs in `"supervisor"` or `"subagent"` mode. Routine phases default to `"supervisor"` so the active session keeps its prompt cache warm. `adversarial-critic` defaults to `"subagent"` (`"model": "inherit"`) for independent un-primed review.

When `workers.<role>.mode` is `"supervisor"`, execute the phase protocol directly in the supervisor session without calling `invoke_subagent` or arming `.workflow/state/active_subagent.json`. When the Depth-0 supervisor dispatches a Makeflow phase subagent (`workers.<role>.mode` is `"subagent"`):

1. Enforce Immediate Supervisory Halt (`tool_calls: []`) right after `invoke_subagent` across Target 15, Target 30, Target 40, and Target 70.
2. Never bundle or run concurrent supervisor reads, edits, or shell commands while a phase subagent executes.
3. The `PreToolUse` hook in `./hooks.json` and `scripts/pre_tool_guard.py` writes `.workflow/state/active_subagent.json` and blocks concurrent supervisor calls until `<SYSTEM_MESSAGE>` wakeup.
4. Child subagent tool calls (`conversationId != supervisorConversationId`) pass the airlock while safety guards stay active.
5. If a human `USER_INPUT` step arrives before wakeup, supervisor inspection tools are allowed while mutating tools stay blocked.
6. Never run live CLI or shell bug-reproduction experiments in the supervisor during Target 15. Direct live bug reproduction to `tdd-worker` at Target 30.
7. On `archaeology-worker` wakeup, write `.workflow/state/15_archaeology_receipt.md` directly from the worker receipt without re-reading scanned files.
8. Before dispatching `archaeology-worker` at Target 15, capture the Git file tree index with `make -f .workflow/state/Makefile repo-tree`. If `repo-tree` requires `SCAR-TOOL-16` triage, interview the user first, then attach the index. Use `workflow_repo_tree` as the read-only MCP fallback if the dispatch omits an index.

### 1.14 Black-Box Harness Boundary (SCAR-PROC-124)

During Target 30 through Target 90, treat the Makeflow workflow harness as a black box.

1. Do not read out-of-scope Makeflow guard, hook, or gate source files from the Depth-0 supervisor.
2. Do not read `.workflow/state/gate_entry.json`, `.workflow/state/active_target.json`, `.workflow/state/active_subagent.json`, or `.workflow/state/Makefile` during Target 30 through Target 90.
3. Run `make -f .workflow/state/Makefile` targets directly and follow any Vector 4 Reflex emitted on exit code `2`.
4. Read only files listed in `.workflow/state/20_plan.md`, files changed in the active Git diff, or workflow manuals in `skills/makeflow/`.
5. Child subagents (`conversationId != supervisorConversationId`) and external consumer repositories remain unblocked while installed plugin cache source files stay guarded.
6. If a guard denies an action with no documented path, stop tool calls and ask the user (`SCAR-PROC-124`).

## 2. Production Data Protection Rules

Never connect tests or agent commands to live systems.

1. Do not connect to live production databases, cloud storage, or mutable production files.
2. Point tests to isolated test databases (for example `*_test` or configured `database.testDatabases`), in-memory databases, or mock fixtures. If live versus test database names are unclear, ask the user before running tests.
3. Run file operations during tests inside temporary directories or mocked file systems.
4. Partition tests into two tiers (`SCAR-TEST-08`): Run pure unit tests in memory with zero external socket or daemon dependencies. Isolate integration tests behind explicit markers, and never connect live sockets or database DDL inside global autouse session fixtures. Tests may use self-contained ephemeral loopback sockets (`127.0.0.1:0` or temporary Unix domain sockets) for protocol or daemon verification.
5. Use safe file promotion (`SCAR-SYS-05`): When copying files across system users or service accounts, use `shutil.copyfile` to stream content bytes. Do not use `shutil.copy2` or `copystat` across user boundaries. Create destination directories with caller permissions.
6. Native runtime environment path pre-flight (`SCAR-SYS-06`): Before launching processes that initialize native compiled extensions, verify that temporary directories (`TMPDIR`) exist and are writable using `validate_runtime_path`. If an environment path is missing or unwritable, sanitize the environment with a verified safe fallback path.
7. POSIX signal trapping for long-running workers (`SCAR-SYS-07`): Intercept `SIGTERM` and `SIGINT` in worker processes and test daemons using `SignalTrap`. Register cleanup callbacks in reverse order (LIFO) and unlink lockfiles automatically. Terminate registered child subprocesses with kill escalation, reap zombies non-blockingly, and force-exit immediately if repeated signals arrive during shutdown.
8. Atomic directory-based mutual exclusion locks (`SCAR-SYS-08`): Use atomic directory creation (`os.mkdir` / `mkdir`) for process mutual exclusion instead of non-atomic lockfiles. Catch `FileExistsError` to detect contention, and remove lock directories with `os.rmdir` upon process exit or signal trapping. Catch `FileNotFoundError` silently during cleanup to handle concurrent removal safely.

## 3. Code Edit and Architecture Rules (`SCAR-PROC-104`)

Keep each code change small and within ticket scope.

1. Review before edit (`SCAR-PROC-104`): Read target files and their type contracts before you edit them.
2. Apply minimal edits that solve the active ticket. Favor object composition over deep class inheritance.
3. Run pre-flight structural static analysis (`SCAR-TEST-10`): If you modify code, run fast structural checks before functional test suites. Check syntax errors and undefined symbols with `ruff`, `flake8`, or standard library AST parsers.
4. Run fail-fast targeted test loops (`SCAR-PROC-104`, `SCAR-TEST-09`): Run targeted tests with `-v -x` until green. Before Target 40, run `make -f .workflow/state/Makefile verify-regression` to seal `.workflow/state/30_regression_receipt.json` (`SCAR-TEST-12`). Keep `review.allowCriticHermeticTests` set to `false` by default in `./default_config.json`.
5. Use an ORM (a library that maps database rows to objects) by default. If large datasets slow down the ORM, encapsulate parameterized SQL or NoSQL queries behind repository methods.
6. If you find unrelated defects during a ticket, do not edit them. Record them in ticket notes for a separate task.
7. Anti-speculative defenses and caller grounding (`SCAR-ARCH-07`): Defend only against inputs and states reachable by verified, real callers. Do not add speculative defense layers, multi-source regex heuristics, or unrequested CLI flag-order handling for internal scripts invoked only by deterministic targets. Balance "the problem could occur" against "the problem will occur": if an edge case is certain to occur for actual callers, address it; if it is merely hypothetical problem-hunting without observed failures, defer defense until a bug is observed or reported.
8. Polyglot layer separation and structural debt triage (`SCAR-ARCH-08`): Follow `skills/makeflow/references/polyglot/<lang>.md` and enforce one-way dependencies (`entrypoints -> library`). Adapt to clean existing layouts, and enforce canonical layouts for new subprojects. If an existing layout is messy, offer a user choice at Target 20. Either keep in-ticket edits minimal with a follow-up ticket, or include scoped reorganization with explicit human approval.
9. Preserve structured data (`SCAR-ARCH-10`): If upstream systems emit structured JSON or typed records, persist that structured data directly. Subagents submit JSON reports via MCP `workflow_submit_report`. The server writes canonical `.json` and rendered `.md` files atomically (`SCAR-TOOL-13`). Read structured fields from one shared module instead of regex-scraping Markdown prose. Keep human-readable Markdown notes separate from machine-read state.

### 3.1 Temporary Script and Automation Rules (`SCAR-SH-01`, `SCAR-TOOL-07`, `SCAR-ARCH-05`)

Apply these rules for scratch scripts and automation utilities:

1. For one-off scripts and automation tasks where the language is not specified, prefer Dart over Python if Dart is installed.
2. If Dart is not installed, use Python.
3. Never attempt to install Dart.
4. If shell commands require complex string escaping or multiple quoting layers, write the script to a file in a temporary directory. Pass the script path to the runtime interpreter command (`dart` or `python3`) under `SCAR-SH-01`. Before writing the temporary script, call `workflow_query_scars` for the selected language (`dart` or `python`).
5. Encapsulate CLI script logic in `BaseScript` Template Method subclasses under `SCAR-ARCH-05`. Place shared library modules in `lib/` without shebang headers. Keep thin CLI wrappers (`sys.exit(ScriptClass().execute())`) in `scripts/` without cross-script imports. Put unit tests in `tests/`.

## 4. Simple English Documentation Rules

Apply the open technical English rules in `skills/makeflow/references/resources/language/english/` to documentation, plans, changelogs, and pull request descriptions:

1. Keep procedural sentences at 20 words or fewer, with one instruction per sentence.
2. Keep descriptive sentences at 25 words or fewer, in simple tenses and active voice.
3. Put the condition before the command with a comma: "If the build fails, read the log."
4. Define each technical concept term in under ten words at first use.
5. Delete filler words, contractions, semicolons, and em-dashes.

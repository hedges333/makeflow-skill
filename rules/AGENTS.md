# Makefile Workflow Plugin Rules

These rules apply when the `makeflow` plugin is active.

## 1. Chat Presentation, Input, and Artifact Rules

The chat stream is the main presentation surface. The `ask_question` tool is an input prompt, not a display surface.

### 1.1 Target 20 Plan Artifact Lifecycle in Antigravity (SCAR-PROC-103)

Antigravity renders an interactive review panel for artifacts. Follow these rules for implementation plans:

1. Write the plan to `.workflow/state/20_plan.md`.
2. Mirror the plan to `<brain>/plan.md` with the built-in `write_file` tool (`Overwrite: true`).
3. Set `ArtifactMetadata: { UserFacing: true, RequestFeedback: true }`.
4. Always use the single fixed filename `<brain>/plan.md`. Do not create multiple plan files.
5. Print a concise summary in chat with a `file://` link to `.workflow/state/20_plan.md`, then stop tool calls.
6. Accept `/artifact` or verbal approval at Target 20.
7. On approval at Target 30 entry, demote `<brain>/plan.md` immediately with the built-in `write_file` tool.
8. Set `Overwrite: true` and `ArtifactMetadata: { UserFacing: false, RequestFeedback: false }`.
9. Write an approved tombstone body inside `<brain>/plan.md`.
10. Never use shell `rm` commands to delete artifacts.
11. If `.workflow/state/approvals.json` records plan approval (visible via `workflow_get_state`), never re-execute Target 30 from old notifications.
12. Verify progress from `.workflow/state/`.
13. Include Testing Strategy and Burden-Balance Analysis (`SCAR-TEST-11`) in Target 20 plans. Prohibit surface-only testing when hermetic boundary testing is feasible.
14. Run Socratic pre-planning inquiries and include the Socratic Invariant Audit table (including `Code Structure and Layer Separation` under `SCAR-ARCH-08`) in `.workflow/state/20_plan.md`. Disclose each file layer role and offer a user choice when an existing layout is messy.
15. Surface OO Patterns, Cohesion, Complexity-Scaled TDD, and Scars: Include OO patterns and module cohesion (`14_design_patterns_and_architecture.md`) in `.workflow/state/20_plan.md`. Consult `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md` to declare complexity tier, worker rounds, public seams, and Red-Green-Refactor steps (`03_tdd_and_code_quality.md`, `04_testing_isolation.md`). Set TDD slices to `1` for trivial fixes, or `2..N` vertical slices for multi-behavior tasks. Carry forward consulted paths, scar IDs, and Socratic probes from two-query `workflow_query_scars` calls (active stack plus `language: "universal"` with `excludeCategories: ["WORKFLOW"]`).
16. Canonical Eight-Section Plan and BDD Mode (`SCAR-PROC-160`): Author all eight canonical sections in `.workflow/state/20_plan.md` and validate with `make -f .workflow/state/Makefile check-plan`. Concrete `planning.bddMode` values (`adaptive`, `full_gherkin`, `planning_only`) run directly without prompting. If `planning.bddMode` is unset (`""`) or `ask`, run the split two-question Target 15 prompt asking which mode to run now and whether to save it, save `ask`, or do not save.
17. Separate Discovery Questions from Plan Approval (`SCAR-PROC-161`): Finish all `ask_question` discovery in Target 15 before writing `.workflow/state/20_plan.md`. Never invoke `ask_question` at Target 20. Never treat an `ask_question` answer as plan approval or demote `<brain>/plan.md` before explicit human approval.
18. Supervisor-Mode Parity and Canonical Stage Reports (`SCAR-PROC-162`): When running any role in `"supervisor"` mode, follow the matching `agents/<role>.md` checklist and submit canonical JSON via `workflow_submit_report` (`15_archaeology_receipt.json`, `30_tdd_report.json`, `40_critic_review.json`, `70_bot_triage.json`). Validate stage reports with `make -f .workflow/state/Makefile check-report REPORT_TYPE=<type>`. Transitions `T15 -> T20`, `T30 -> T40`, `T40 -> T42/T45`, and `T70 -> T75` strictly require valid canonical JSON reports with zero Markdown-only fallback.

### 1.2 Pause Gates, Question Prompts, and Declaration Authority (SCAR-PROC-102)

1. Enforce human declaration authority (`SCAR-PROC-102`): Stop for explicit human approval at all six pause gates: Target 20 (plan), Target 42 (blocker triage), Target 45 (review), Target 50 (commit), Target 60 (push), and Target 75 (landing).
2. Explicitly prohibit agent self-approval: Agents must never self-approve, self-declare, or bypass any pause gate.
3. Outside the six pause gates, call `ask_question` when choosing among two or more alternatives ($N \ge 2$). Include full markdown facts and `file://` links in `content` on that same `PLANNER_RESPONSE` step (or print full details in chat first and wait).
4. At any pause gate ($N = 1$), never call `ask_question` (`SCAR-PROC-161`). Print the proposal with `file://` links in chat and stop tool calls (`tool_calls: []`), including Non-Blocking Observation (NBO) recommendations. At Target 45, write 1 to 2 concise sentences per canonical pillar heading and link `.workflow/state/40_critic_review.md`.

### 1.3 Ticket Disambiguation and Commit Protocol

Distinguish local session tasks from remote issues to prevent accidental GitHub issue closures:

1. Prefix local tasks `LOCAL-<N>` and GitHub issues `GH-<N>`.
2. Name local branches `feat/local-<N>-<slug>` or `fix/local-<N>-<slug>`, never bare integers.
3. On local commits, write `Ticket: LOCAL-<N>`. Never write `closes #<N>`, `Closes #<N>`, or bare `#<N>`.

### 1.4 Explicit Six Pillars Manual Path in Critic Dispatch (SCAR-PROC-105)

When you run or dispatch workers at Target 15, Target 30, or Target 40 (`adversarial-critic`), anchor explicit workspace manual paths:

1. Include `skills/makeflow/references/04_six_pillars_adversarial_review.md` in every Target 40 dispatch or supervisor review.
2. Audit the diff against that manual and format findings under the canonical six headings.
3. Never substitute an informal summary for the explicit manual reference.
4. Anchor explicit workspace paths in Target 15 (`archaeology-worker`: `02_archaeology_and_planning.md`, `14_design_patterns_and_architecture.md`, `09_synthetic_scars_catalog.md`, `11_polyglot_monorepos.md`). Also anchor Target 30 paths (`tdd-worker`: `.workflow/state/20_plan.md`, `03_tdd_and_code_quality.md`, `04_testing_isolation.md`, `14_design_patterns_and_architecture.md`, `09_synthetic_scars_catalog.md`, `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`, `polyglot/<lang>.md`). Pass planned slice counts, worker rounds, scar IDs, and Socratic probes.
5. Full Plan Reading (`SCAR-PROC-160`): Read `.workflow/state/20_plan.md` in full from disk with pagination when long, whether `tdd-worker` runs in `"supervisor"` or `"subagent"` mode. Never substitute a summary.

### 1.5 Predetermined Subagent Tool Mounting (GH-83, GH-108)

In Antigravity CLI, `agents/*.md` files declare only `name`, `description`, and `tools:` for `invoke_subagent`:

1. Grant `write_file`, `edit_file`, and `run_command` to `tdd-worker`. Grant `run_command` only to `adversarial-critic` and `triage-worker`. Omit all three from read-only `archaeology-worker`.
2. Never list `call_mcp_tool`, `list_resources`, or `read_resource` in `tools:` because the runtime mounts MCP tools automatically.

### 1.6 Synthetic Scar Creation Lifecycle and Two-Tier Discovery

1. Tier 1 core scars live in `skills/makeflow/references/scars/`, `skills/makeflow/references/polyglot/`, and `skills/makeflow/data/scars_registry.db`. Tier 2 project-local scars live in `.workflow/scars/scars_registry.db`, user-wide scars in `<agent_plugin_data>/scars_registry.db`, and shared team databases in `scars.databases`. Higher tiers override lower tiers.
2. Scope core scar deliverables in Target 15, plan in Target 20, implement with `tdd-worker` in Target 30 on a feature branch, and review in Target 40. Target 90 never modifies core catalog files on `main`.
3. At Target 90, run `scripts/scar_miner.py` (with optional `--id` and `user-global`, `project-local`, or `both` config saves). Offer upstream submission to `hedges333/makeflow-skill` with explicit human confirmation (`--approved`, `SCAR-PROC-108`) and no assigned integer IDs.
4. Record merged and earned scar IDs in `.workflow/history.json` and `.workflow/history.md`, update `CHANGELOG.md` under `## [Unreleased]`, and prompt for a release.
5. During Targets 15, 20, 30, 40, and 70, inspect `skills/makeflow/references/scars/` and query all `scars.databases` tiers via `workflow_query_scars`.

### 1.7 Full Discussion and Comment Thread Ingestion at Intake (SCAR-PROC-107)

At Target 10, fetch full issue threads with `gh issue view <number> --comments` (or platform API equivalent). Review all comments for course corrections and consolidate them into `.workflow/state/10_ticket.md` before drafting Target 20. Do not rely on the initial description alone.

### 1.8 Critic Observation Triage and Anti-Proliferation Protocol (SCAR-PROC-108)

1. Search open issues with `gh issue list` and link duplicates before proposing any new ticket.
2. If an observation is very related to active ticket scope, treat it as a blocker for `tdd-worker`. If somewhat related, offer a plain chat choice to roll up or file (never `ask_question`). If totally unrelated, propose a new ticket after deduplication. If risk is negligible or complexity is outsized, document conscious dismissal without filing an issue.
3. Wait for explicit human confirmation before creating any issue. Autonomous ticket creation is strictly prohibited.

### 1.9 Target 40 Model Picker Configuration Bypass and Turn Pause Invariant (GH-81)

1. If `.workflow/config.json` specifies `workers` or `"inherit"`, bypass the model picker prompt.
2. When unconfigured in interactive IDEs, prompt the user to select a deep-reasoning model and stop tool calls (`tool_calls: []`) before dispatching `adversarial-critic`. Never dispatch in the same turn.
3. Before dispatching `adversarial-critic` in `"subagent"` mode on long sessions, recommend `/compact` or a fresh session (`read-init-d`) so prompt cache loss stays cheap.

### 1.10 Target 60 Pre-Push Rebase and Critic Re-Audit Invariant (GH-126)

1. Never rebase autonomously without explicit operator direction (`SCAR-GIT-20`, `SCAR-GIT-25`).
2. Rebase conflict resolution invalidates the Merkle tree lock (`SCAR-GIT-23`). Re-stage (`git add -A && git write-tree > .workflow/state/approved_tree.txt`), run `make test-static`, and advance `T60 -> T40` to re-run `adversarial-critic` with `skills/makeflow/references/04_six_pillars_adversarial_review.md` (`SCAR-PROC-105`) before pushing.

### 1.11 Prohibit Arbitrary Output Limits and Require Volume Triage Interview (SCAR-TOOL-16)

Never unilaterally append arbitrary `--limit`, `-n`, or `head -n` truncation flags. If high volume threatens context limits, halt and interview the user to choose: revise filters, impose explicit user-approved limits, count total rows first, or proceed without limits.

### 1.12 Canonical Plugin and Repository Path Map

1. Root manifests: `./hooks.json`, `./plugin.json`, `./mcp_config.json`, `./default_config.json`. MCP server: `./mcp/server.py`.
2. CLI entrypoints: `./scripts/*.py` (`scripts/pre_tool_guard.py`, `scripts/workflow_gates.py`, `scripts/tdd_guard.py`, `scripts/emit_reflex.py`, `scripts/session_start.py`).
3. Shared libraries: `./lib/` and domain subpackages (`lib/config/`, `lib/scars/`, `lib/gates/`, `lib/guards/`), including `lib/guards/pre_tool_guard.py`, `lib/gates/workflow_gates.py`, `lib/guards/regression_gate.py`, `lib/guards/shell_safety.py`, and `lib/config/__init__.py`. `scripts/pre_tool_guard.py` delegates to `lib/guards/pre_tool_guard.py`, which delegates to `lib/guards/shell_safety.py` and `lib/config/`.
4. Rules and docs: `./rules/AGENTS.md`, `./skills/makeflow/SKILL.md`, and `skills/makeflow/references/`.
5. Non-existent paths: No `hooks/` directory exists in this repository.

### 1.13 Immediate Supervisory Halt During Subagent Execution (SCAR-PROC-95)

Each role in `workers` (`archaeology-worker`, `tdd-worker`, `adversarial-critic`, `triage-worker`) runs in `"supervisor"` or `"subagent"` mode. Routine phases default to `"supervisor"`. `adversarial-critic` defaults to `"subagent"` (`"model": "inherit"`).

When `workers.<role>.mode` is `"supervisor"`, run the phase directly without `invoke_subagent` or `.workflow/state/active_subagent.json`. When `"subagent"`:

1. Enforce Immediate Supervisory Halt (`tool_calls: []`) right after `invoke_subagent` across Targets 15, 30, 40, and 70. Never run concurrent supervisor reads, edits, or shell commands while a phase subagent executes.
2. `./hooks.json` and `scripts/pre_tool_guard.py` write `.workflow/state/active_subagent.json` and block concurrent supervisor calls until `<SYSTEM_MESSAGE>` wakeup. Child subagents (`conversationId != supervisorConversationId`) pass the airlock. Human `USER_INPUT` allows supervisor inspection tools while blocking mutating tools.
3. Never run live bug-reproduction shell commands in the supervisor during Target 15. Defer to `tdd-worker` at Target 30.
4. Capture the Git file tree index with `make -f .workflow/state/Makefile repo-tree` (interviewing under `SCAR-TOOL-16` if triggered) before Target 15 dispatch, with `workflow_repo_tree` as MCP fallback. On `archaeology-worker` wakeup, submit `.workflow/state/15_archaeology_receipt.json` (which renders `.workflow/state/15_archaeology_receipt.md`) via `workflow_submit_report` directly without re-reading scanned files.

### 1.14 Black-Box Harness Boundary (SCAR-PROC-124)

During Target 30 through Target 90, treat the Makeflow harness as a black box:

1. Do not read out-of-scope Makeflow guard, hook, or gate source files, or `.workflow/state/gate_entry.json`, `.workflow/state/active_target.json`, `.workflow/state/active_subagent.json`, or `.workflow/state/Makefile`.
2. Run `make -f .workflow/state/Makefile` targets directly and follow any Vector 4 Reflex on exit code `2`.
3. Read only files in `.workflow/state/20_plan.md`, the active Git diff, or `skills/makeflow/`. Child subagents (`conversationId != supervisorConversationId`) and external consumer repos stay unblocked while plugin cache files stay guarded.
4. If a guard denies an action with no documented path, stop tool calls and ask the user (`SCAR-PROC-124`).

## 2. Production Data Protection Rules

Never connect tests or agent commands to live production databases, cloud storage, or mutable production files. Point tests to isolated `*_test` or `database.testDatabases` databases, in-memory stores, temporary directories, or mock fixtures (ask if live vs test names are unclear).

1. Partition tests into two tiers (`SCAR-TEST-08`) with two-tier test isolation: Run pure unit tests in memory with zero external sockets. Isolate integration tests behind explicit markers and never connect live sockets or DDL in global autouse fixtures. Ephemeral loopback sockets (`127.0.0.1:0` or temp Unix sockets) are allowed.
2. Safe file promotion (`SCAR-SYS-05`): Use `shutil.copyfile` across system users. Never use `shutil.copy2` or `copystat`.
3. Runtime path pre-flight (`SCAR-SYS-06`): Verify `TMPDIR` with `validate_runtime_path` before launching native extensions and sanitize missing or unwritable paths.
4. POSIX signal trapping (`SCAR-SYS-07`): Intercept `SIGTERM` and `SIGINT` with `SignalTrap`, run LIFO cleanup, unlink lockfiles, escalate child termination, reap zombies non-blockingly, and force-exit on repeated signals.
5. Atomic directory locks (`SCAR-SYS-08`): Use `os.mkdir` / `mkdir` (catching `FileExistsError`) and remove with `os.rmdir` (ignoring `FileNotFoundError`).

## 3. Code Edit and Architecture Rules (`SCAR-PROC-104`)

1. Review before edit (`SCAR-PROC-104`): Read target files and type contracts before editing. Apply minimal scoped edits favoring composition over deep inheritance. Record unrelated defects for separate tickets.
2. Pre-flight static analysis (`SCAR-TEST-10`): Run `ruff`, `flake8`, or AST checks before functional suites.
3. Fail-fast targeted test loops (`SCAR-PROC-104`, `SCAR-TEST-09`): Run targeted tests with `-v -x` until green. Before Target 40, run `make -f .workflow/state/Makefile verify-regression` to seal `.workflow/state/30_regression_receipt.json` (`SCAR-TEST-12`). Keep `review.allowCriticHermeticTests` set to `false` by default in `./default_config.json`.
4. Data access: Use an ORM (maps database rows to objects) by default, or encapsulate parameterized SQL/NoSQL queries behind repository methods for large datasets.
5. Anti-speculative defenses (`SCAR-ARCH-07`): Defend only against inputs reachable by verified real callers. Defer hypothetical problem-hunting.
6. Polyglot layer separation (`SCAR-ARCH-08`): Follow `skills/makeflow/references/polyglot/<lang>.md` with one-way `entrypoints -> library` dependencies. Adapt to clean existing layouts, enforce canonical layouts for new subprojects, and offer a Target 20 user choice if an existing layout is messy.
7. Preserve structured data (`SCAR-ARCH-10`, `SCAR-TOOL-13`): Persist upstream JSON directly via MCP `workflow_submit_report` (writing canonical `.json` and rendered `.md` atomically). Read structured fields from one shared module instead of regex-scraping Markdown.
8. Automatic documentation sync (`SCAR-PROC-159`, `SCAR-DOC-16`): Inventory affected `README.md`, `docs/`, and doc commands at Target 15. Disclose planned updates in Target 20 `20_plan.md`. Update docstrings and docs and run doc build checks in Target 30 Refactor. Verify clean doc builds at Targets 40 and 50.

### 3.1 Temporary Script and Automation Rules (`SCAR-SH-01`, `SCAR-TOOL-07`, `SCAR-ARCH-05`)

1. For one-off scripts where the language is unspecified, prefer Dart over Python if Dart is installed.
2. If Dart is not installed, use Python.
3. Never attempt to install Dart.
4. If shell commands need complex quoting, write the temporary script to a file in a temporary directory. Pass the script path to the runtime interpreter (`dart` or `python3`) under `SCAR-SH-01` after calling `workflow_query_scars` for that language.
5. Encapsulate CLI script logic in `BaseScript` Template Method subclasses under `SCAR-ARCH-05`. Place shared library modules in `lib/` without shebang headers. Keep thin CLI wrappers (`sys.exit(ScriptClass().execute())`) in `scripts/` without cross-script imports. Put unit tests in `tests/`.

## 4. Simple English Documentation Rules

Apply these rules to docs, plans, changelogs, and PR bodies: Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point.

# Makefile Workflow Plugin Rules

These rules apply when the `makeflow` plugin is active.

## 1. Chat Presentation, Input, and Artifact Rules

The chat stream is the main presentation surface. The `ask_question` tool is an input prompt, not a display surface.

### 1.1 Target 20 Plan Artifact Lifecycle in Antigravity (SCAR-PROC-103)

Follow these rules for implementation plans:

1. Write `.workflow/state/20_plan.md` using the canonical eight-section schema (`SCAR-PROC-160`) and validate with `make -f .workflow/state/Makefile check-plan`.
2. Mirror it to the single fixed file `<brain>/plan.md` with the built-in `write_file` tool (`Overwrite: true`, `ArtifactMetadata: { UserFacing: true, RequestFeedback: true }`).
3. Print a concise summary in chat with a `file://` link to `.workflow/state/20_plan.md`, then stop tool calls.
4. Accept `/artifact` or verbal approval. On Target 30 entry, demote `<brain>/plan.md` with built-in `write_file` (`Overwrite: true`, `ArtifactMetadata: { UserFacing: false, RequestFeedback: false }`) and write an approved tombstone body. Never use shell `rm` on artifacts.
5. At Target 42 and Target 45, mirror `.workflow/state/40_critic_review.md` verbatim to `<brain>/critic_review.md` with `write_file` (`Overwrite: true`, `ArtifactMetadata: { UserFacing: true, RequestFeedback: true }`). On Target 30 or Target 50 entry, demote `<brain>/critic_review.md` with `write_file` (`Overwrite: true`, `ArtifactMetadata: { UserFacing: false, RequestFeedback: false }`) and a tombstone body.
6. Check `.workflow/state/approvals.json` via `workflow_get_state` so you never re-execute Target 30 from old notifications.
7. Include Testing Strategy and Burden-Balance Analysis (`SCAR-TEST-11`) and the Socratic Invariant Audit table (`SCAR-ARCH-08`). Disclose each file layer role and offer a user choice when an existing layout is messy. Include OO patterns and cohesion (`14_design_patterns_and_architecture.md`) plus complexity-scaled Red-Green-Refactor TDD (`skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`). Carry forward two-query `workflow_query_scars` results using focused `query` keywords (active stack plus `language: "universal"` with `excludeCategories: ["WORKFLOW"]`).
8. Concrete `planning.bddMode` values (`adaptive`, `full_gherkin`, `planning_only`) run directly without prompting. If unset (`""`) or `ask`, run the split two-question Target 15 prompt. Ask which mode to run and whether to save it, save `ask`, or do not save.
9. Finish all `ask_question` discovery in Target 15 before writing `20_plan.md` (`PreToolUse` enforces `SCAR-PROC-161`).
10. Follow matching `agents/<role>.md` checklists in `"supervisor"` mode. Submit canonical JSON via `workflow_submit_report` and validate with `check-report` (`SCAR-PROC-162`, enforced by Make gates).

### 1.2 Pause Gates, Question Prompts, and Declaration Authority (SCAR-PROC-102)

1. Stop for explicit human approval at all six pause gates. Gates are Target 20, Target 42, Target 45, Target 50, Target 60, and Target 75. Prohibit agent self-approval (`PreToolUse` enforces `SCAR-PROC-102`).
2. Outside pause gates, separate questions into two classes (`PreToolUse` enforces `SCAR-HCI-08`). For complex decisions or long drafts, print full facts and `file://` links in plain chat, then stop (`tool_calls: []`). For structured multi-choice pickers ($N \ge 2$), print option descriptions and `file://` links in chat `content` on the same step calling `ask_question`. An uninterrupted prior finalized chat turn also satisfies context. Never defer option explanations until after `ask_question` returns.
3. At any pause gate ($N = 1$), never call `ask_question` (`PreToolUse` enforces `SCAR-PROC-161`). Print the proposal, `file://` links, and Non-Blocking Observation (NBO) options in plain chat, then stop (`tool_calls: []`). At Target 45, write 1 to 2 concise sentences per pillar heading and link `.workflow/state/40_critic_review.md`. Format Target 42 and Target 45 using `04_six_pillars_adversarial_review.md` and `review.nboDisplayFormat`. Keep each concrete observation separate from its recommended action.

### 1.3 Ticket Disambiguation and Commit Protocol

Prefix local tasks `LOCAL-<N>` and GitHub issues `GH-<N>`. Name local branches `feat/local-<N>-<slug>` or `fix/local-<N>-<slug>`. On local commits, write `Ticket: LOCAL-<N>` and never `closes #<N>` (`PreToolUse` and `check-commit-msg` enforce commit format).

### 1.4 Explicit Six Pillars Manual Path in Critic Dispatch (SCAR-PROC-105)

Anchor explicit workspace manual paths across Target 15, Target 30, and Target 40:

1. Target 40 (`adversarial-critic`): Pass `skills/makeflow/references/04_six_pillars_adversarial_review.md` verbatim. Format findings under the six canonical headings.
2. Target 15 (`archaeology-worker`): Anchor `02_archaeology_and_planning.md`, `11_polyglot_monorepos.md`, `14_design_patterns_and_architecture.md`, and `09_synthetic_scars_catalog.md`.
3. Target 30 (`tdd-worker`): Anchor `.workflow/state/20_plan.md`, `03_tdd_and_code_quality.md`, `04_testing_isolation.md`, `14_design_patterns_and_architecture.md`, `09_synthetic_scars_catalog.md`, and `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`.
4. Full Plan Reading (`SCAR-PROC-160`): Read `.workflow/state/20_plan.md` in full from disk rather than a summary in both `"supervisor"` and `"subagent"` modes.

### 1.5 Predetermined Subagent Tool Mounting (GH-83, GH-108)

Declare only `name`, `description`, and `tools:` in `agents/*.md` per `skills/makeflow/references/08_subagent_orchestration.md` (`make validate` enforces frontmatter and omits auto-mounted MCP tools).

### 1.6 Synthetic Scar Creation Lifecycle and Two-Tier Discovery

1. Tier 1 core scars live in `skills/makeflow/references/scars/` and bundled SQLite. Tier 2 `.workflow/scars/`, user-wide, and `scars.databases` tiers override lower tiers via `workflow_query_scars`.
2. Scope core scar edits on a feature branch in Targets 15 through 40. Target 90 never edits core catalog files on `main`.
3. At Target 90, run `scripts/scar_miner.py` (using `--approved` under `SCAR-PROC-108` for upstream submission). Update `.workflow/history.json`, `.workflow/history.md`, and `CHANGELOG.md` under `## [Unreleased]`. Follow `09_synthetic_scars_catalog.md`.

### 1.7 Full Discussion and Comment Thread Ingestion at Intake (SCAR-PROC-107)

At Target 10, fetch full issue threads with `gh issue view <number> --comments` and consolidate course corrections before Target 20.

### 1.8 Critic Observation Triage and Anti-Proliferation Protocol (SCAR-PROC-108)

1. Search open issues with `gh issue list` to deduplicate before proposing any new ticket.
2. Treat very related observations as blockers. Offer a plain chat rollup or ticket choice without `ask_question` for somewhat related items. Propose deduplicated tickets for unrelated items, or document conscious dismissal.
3. Require explicit human confirmation before creating any issue.

### 1.9 Target 40 Model Picker Configuration Bypass and Turn Pause Invariant (GH-81)

If `.workflow/config.json` specifies `workers` or `"inherit"`, bypass the model picker prompt. When unconfigured in interactive IDEs, prompt for a deep-reasoning model and pause (`tool_calls: []`) before dispatching `adversarial-critic`. Recommend `/compact` or a fresh session before `"subagent"` critic runs on long sessions.

### 1.10 Workflow-Wide Merge-Conflict Inspection, Complexity Gating, and Critic Re-Audit Invariant (GH-126, GH-326)

`PreToolUse` gates `git rebase` for operator direction (`SCAR-GIT-25`). Apply one sequence at any workflow target (Target 30 through Target 80) when upstream conflicts occur (`SCAR-GIT-20`):

1. Stop without altering Git state (`SCAR-GIT-25`). Inspect upstream commits (`git log --oneline --stat HEAD..origin/main`) and conflicting hunks before dispatching `tdd-worker`.
2. Classify conflicts as trivial/mechanical or complex/semantic, and report affected hunks and trade-offs. For complex conflicts, prompt for a conflict-resolution plan or a Target 20 `20_plan.md` revision.
3. Obtain explicit operator approval for `git rebase origin/main` (pre-PR targets including Target 60) or forward `git merge origin/main` (open PRs per `SCAR-GIT-18`).
4. After resolution, run `verify-regression`, re-lock `approved_tree.txt` (`SCAR-GIT-23`), and run `make test-static`. Then re-run Target 40 `adversarial-critic` (`T60 -> T40` at Target 60) with `skills/makeflow/references/04_six_pillars_adversarial_review.md` (`SCAR-PROC-105`).

### 1.11 Prohibit Arbitrary Output Limits and Require Volume Triage Interview (SCAR-TOOL-16)

Never unilaterally append arbitrary `--limit`, `-n`, `head -n`, or SQL `LIMIT` truncation flags (`PreToolUse` enforces `SCAR-TOOL-16` via `lib/guards/output_limit_guard.py` under `guards.outputLimitMode`). Always report exact `M of N` coverage if a justified limit applies. If high volume threatens context limits, halt and interview the user to choose: revise filters, impose explicit user-approved limits, count total rows first, or proceed without limits.

### 1.12 Canonical Plugin and Repository Path Map

1. Root manifests: `./hooks.json`, `./plugin.json`, `./mcp_config.json`, `./default_config.json`. MCP server: `./mcp/server.py`.
2. CLI entrypoints: `./scripts/*.py` (`scripts/pre_tool_guard.py`, `scripts/workflow_gates.py`, `scripts/tdd_guard.py`, `scripts/emit_reflex.py`, `scripts/session_start.py`).
3. Shared libraries: `./lib/` (`lib/config/__init__.py`, `lib/scars/`, `lib/gates/workflow_gates.py`, `lib/guards/pre_tool_guard.py`, `lib/guards/regression_gate.py`, `lib/guards/shell_safety.py`).
4. Rules and docs: `./rules/AGENTS.md`, `./skills/makeflow/SKILL.md`, and `skills/makeflow/references/`.
5. Non-existent paths: No `hooks/` directory exists in this repository.

### 1.13 Immediate Supervisory Halt During Subagent Execution (SCAR-PROC-95)

1. Honor `workers.<role>.mode` (`"supervisor"` default for routine phases, `"subagent"` for `adversarial-critic`). In `"subagent"` mode, enforce Immediate Supervisory Halt (`tool_calls: []`) right after `invoke_subagent` (`PreToolUse` enforces the airlock per `08_subagent_orchestration.md`).
2. Defer live bug-reproduction shell commands from Target 15 to `tdd-worker` at Target 30.
3. In Target 15 `"supervisor"` mode, explore files on demand with `git ls-files --cached --others --exclude-standard` or `repo-tree` (`COUNT_ONLY=1`, `PATH_PREFIX=<dir>`). In `"subagent"` mode, direct read-only `archaeology-worker` to explore via MCP `workflow_repo_tree` (`countOnly`, `pathPrefix`). On wakeup, submit `.workflow/state/15_archaeology_receipt.json` via `workflow_submit_report` without re-reading scanned files.

### 1.14 Black-Box Harness Boundary (SCAR-PROC-124)

During Target 30 through Target 90, treat the Makeflow harness as a black box (`PreToolUse` enforces `SCAR-PROC-124`). Do not read out-of-scope harness internals or runtime locks. Run `make -f .workflow/state/Makefile` targets directly and follow Vector 4 Reflex output on exit code `2`. Read only `.workflow/state/20_plan.md`, the active diff, or `skills/makeflow/`. If blocked with no documented path, stop and ask the user.

## 2. Production Data Protection Rules

Never connect tests or agent commands to live production databases or mutable production files (`PreToolUse` enforces live DB blocks). Point tests to `*_test` or `database.testDatabases` databases, in-memory stores, temp dirs, or mocks.

1. Two-tier test isolation (`SCAR-TEST-08`): Partition tests into two tiers. Run pure unit tests in memory with zero external sockets (ephemeral loopback `127.0.0.1:0` or temp Unix sockets allowed). Isolate integration tests behind explicit markers.
2. Safe file promotion (`SCAR-SYS-05`): Use `shutil.copyfile` across system users, never `shutil.copy2` or `copystat`.
3. Runtime path pre-flight (`SCAR-SYS-06`): Verify `TMPDIR` with `validate_runtime_path` before launching native extensions.
4. POSIX signal trapping (`SCAR-SYS-07`): Intercept `SIGTERM` and `SIGINT` with `SignalTrap` for LIFO cleanup and lockfile removal.
5. Atomic directory locks (`SCAR-SYS-08`): Use `os.mkdir` / `mkdir` and remove with `os.rmdir`.

## 3. Code Edit and Architecture Rules (`SCAR-PROC-104`)

1. Review before edit (`SCAR-PROC-104`): Read target files and type contracts before editing. Apply minimal scoped edits favoring composition over inheritance.
2. Pre-flight static analysis (`SCAR-TEST-10`): Run `ruff`, `flake8`, or AST checks before functional suites.
3. Fail-fast targeted test loops (`SCAR-PROC-104`, `SCAR-TEST-09`, `SCAR-TEST-12`): Run targeted tests with `-v -x` until green. Run `make -f .workflow/state/Makefile verify-regression` to seal `.workflow/state/30_regression_receipt.json` before Target 40. Keep `review.allowCriticHermeticTests` set to `false` in `./default_config.json`.
4. Data access: Use an ORM by default, or parameterized SQL/NoSQL inside repository methods for large datasets.
5. Anti-speculative defenses (`SCAR-ARCH-07`): Defend only against inputs reachable by verified real callers.
6. Polyglot layer separation (`SCAR-ARCH-08`): Follow `skills/makeflow/references/polyglot/<lang>.md` (`entrypoints -> library`) and offer a Target 20 user choice if an existing layout is messy.
7. Preserve structured data (`SCAR-ARCH-10`, `SCAR-TOOL-13`): Persist upstream JSON via `workflow_submit_report` instead of regex-scraping Markdown.
8. Automatic documentation sync (`SCAR-PROC-159`, `SCAR-DOC-16`): Inventory affected docs at Target 15 and disclose updates in `20_plan.md`. Update docs in Target 30 and verify builds at Targets 40 and 50.
9. Semgrep discovery: On `"Please add my semgrep libraries to makeflow-skill config"`, run `scripts/discover_semgrep_rules.py --json`, list results, prompt with `ask_question` for `.workflow/config.json` or global config, and save via `--add --scope`.

### 3.1 Temporary Script and Automation Rules (`SCAR-SH-01`, `SCAR-TOOL-07`, `SCAR-ARCH-05`)

1. For unspecified scratch scripts, prefer Dart over Python if Dart is installed.
2. If Dart is not installed, use Python.
3. Never attempt to install Dart.
4. If shell commands need complex quoting, write the script to a temporary directory. Pass its path to the runtime interpreter (`dart` or `python3`, `SCAR-SH-01`).
5. Encapsulate CLI script logic in `BaseScript` subclasses (`SCAR-ARCH-05`). Place shared modules in `lib/` without shebangs. Keep thin wrappers in `scripts/` without cross-script imports. Put unit tests in `tests/`.

## 4. Simple English Documentation Rules

Apply these rules to docs, plans, changelogs, and PR bodies: Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point.

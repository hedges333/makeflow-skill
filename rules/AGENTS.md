# Makefile Workflow Plugin Rules

Applies when the `makeflow` plugin is active.

## 1. Chat Presentation, Input, and Artifact Rules

The chat stream is the main presentation surface. The `ask_question` tool is an input prompt, not a display surface.

### 1.1 Target 20 Plan Artifact Lifecycle in Antigravity (SCAR-PROC-0103)

1. In Antigravity, write the eight-section plan (`SCAR-PROC-0160`) once to `<brain>/plan.md` via `write_file` (`Overwrite: true`, `UserFacing: true`, `RequestFeedback: true`).
2. Run `make -f .workflow/state/Makefile sync-plan SRC=<brain>/plan.md` to copy `.workflow/state/20_plan.md` and run `check-plan`. Patch schema errors with `edit_file` and re-run `sync-plan`. Other runtimes write `.workflow/state/20_plan.md` directly.
3. Summarize in chat with a `file://` link to `.workflow/state/20_plan.md`, then stop tool calls.
4. Accept `/artifact` or verbal approval. On Target 30 entry, demote `<brain>/plan.md` via built-in `write_file` (`Overwrite: true`, `UserFacing: false`, `RequestFeedback: false`) with a tombstone. Never use shell `rm` on artifacts.
5. When `review.mirrorArtifact` is `true` (default), mirror `.workflow/state/40_critic_review.md` to `<brain>/critic_review.md` at Target 42 and Target 45 (`UserFacing: true`, `RequestFeedback: true`). Skip when `false`. Demote on Target 30 or 50 entry (`UserFacing: false`, `RequestFeedback: false`) with a tombstone.
6. Check `.workflow/state/approvals.json` via `workflow_get_state` before Target 30.
7. Include Burden-Balance Analysis (`SCAR-TEST-0011`), Socratic Invariant Audit table (`SCAR-ARCH-0008`), and file layer roles. Include OO patterns and cohesion (`14_design_patterns_and_architecture.md`) plus Red-Green TDD (`skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`). Carry forward two-query `workflow_query_scars` (`query` keywords, active stack plus `language: "universal"`, `excludeCategories: ["WORKFLOW"]`).
8. Concrete `planning.bddMode` values (`adaptive`, `full_gherkin`, `planning_only`) run directly without prompting. If unset (`""`) or `ask`, run the split two-question Target 15 prompt (mode plus save, save `ask`, or do not save).
9. Finish `ask_question` discovery in Target 15 before writing `20_plan.md` (`SCAR-PROC-0161`).
10. Follow `agents/<role>.md` in `"supervisor"` mode. Submit canonical JSON via `workflow_submit_report` and run `check-report` (`SCAR-PROC-0162`).

### 1.2 Pause Gates, Question Prompts, and Declaration Authority (SCAR-PROC-0102)

1. Stop for explicit human approval at all six pause gates. Gates are Target 20, Target 42, Target 45, Target 50, Target 60, and Target 75. Prohibit agent self-approval (`PreToolUse` enforces `SCAR-PROC-0102`).
2. Post-Commit Autopilot (`T50 -> T90`) requires explicit human Target 50 authorization (`PreToolUse` blocks self-arming). It disarms fail-closed on complex conflicts, failures, blockers, or actionable bot findings.
3. Outside pause gates, separate questions into two classes (`PreToolUse` enforces `SCAR-HCI-0008`). For complex decisions or long drafts, print facts and `file://` links in plain chat and stop (`tool_calls: []`). For structured multi-choice pickers ($N \ge 2$), print option descriptions and `file://` links in chat `content` on the same step calling `ask_question`. An uninterrupted prior chat turn also works. Never defer option descriptions after `ask_question`.
4. At any pause gate ($N = 1$), never call `ask_question` (`PreToolUse` enforces `SCAR-PROC-0161`). Print the proposal, `file://` links, and Non-Blocking Observation (NBO) options in plain chat, then stop (`tool_calls: []`). At Target 45, write 1 to 2 concise sentences per pillar heading and link `.workflow/state/40_critic_review.md`. Format Target 42 and Target 45 using `04_six_pillars_adversarial_review.md` and `review.nboDisplayFormat`. Keep each concrete observation separate from its recommended action.

### 1.3 Ticket Disambiguation and Commit Protocol

Prefix local tasks `LOCAL-<N>` and GitHub issues `GH-<N>`. Name local branches `feat/local-<N>-<slug>` or `fix/local-<N>-<slug>`. On local commits, write `Ticket: LOCAL-<N>` and never `closes #<N>` (`PreToolUse` and `check-commit-msg` enforce commit format).

### 1.4 Explicit Six Pillars Manual Path in Critic Dispatch (SCAR-PROC-0105)

Anchor explicit manual paths across Targets 15, 30, and 40:

1. Target 40 (`adversarial-critic`): Pass `skills/makeflow/references/04_six_pillars_adversarial_review.md` verbatim. Format findings under the six canonical headings.
2. Target 15 (`archaeology-worker`): Anchor `02_archaeology_and_planning.md`, `11_polyglot_monorepos.md`, `14_design_patterns_and_architecture.md`, and `09_synthetic_scars_catalog.md`.
3. Target 30 (`tdd-worker`): Anchor `.workflow/state/20_plan.md`, `03_tdd_and_code_quality.md`, `04_testing_isolation.md`, `14_design_patterns_and_architecture.md`, `09_synthetic_scars_catalog.md`, and `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`.
4. Full Plan Reading (`SCAR-PROC-0160`): Read `.workflow/state/20_plan.md` in full from disk rather than a summary in fresh `tdd-worker` subagents, after `/compact`, or on resume. Uncompacted same-session supervisors may skip a duplicate `read_file`.

### 1.5 Predetermined Subagent Tool Mounting (GH-83, GH-108)

Declare only `name`, `description`, and `tools:` in `agents/*.md` per `skills/makeflow/references/08_subagent_orchestration.md` (`make validate` enforces frontmatter and omits auto-mounted MCP tools).

### 1.6 Synthetic Scar Creation Lifecycle and Two-Tier Discovery

1. Tier 1 core scars live in `skills/makeflow/references/scars/` and bundled SQLite. Tier 2 `.workflow/scars/`, user-wide, and `scars.databases` override lower tiers via `workflow_query_scars`.
2. Scope core scar edits on a feature branch in Targets 15 through 40. Target 90 never edits core catalog files on `main`.
3. At Target 90, run `scripts/scar_miner.py` (`--approved`, `SCAR-PROC-0108`), update `.workflow/history.json`/`.workflow/history.md` via `scripts/history_ledger.py add`, and update `CHANGELOG.md` via `scripts/changelog.py` (`add`/`show-unreleased`, no full reads). See `09_synthetic_scars_catalog.md`.

### 1.7 Full Discussion and Comment Thread Ingestion at Intake (SCAR-PROC-0107)

At Target 10, fetch full issue threads with `gh issue view <number> --comments` and consolidate course corrections before Target 20.

### 1.8 Critic Observation Triage and Anti-Proliferation Protocol (SCAR-PROC-0108)

1. Search open issues with `gh issue list` to deduplicate before proposing tickets.
2. Treat very related items as blockers. Offer a plain chat rollup or ticket choice without `ask_question` for somewhat related items. Propose deduplicated tickets for unrelated items, or document conscious dismissal.
3. Require explicit human confirmation before creating any issue.

### 1.9 Target 40 Model Picker Configuration Bypass and Turn Pause Invariant (GH-81)

Bypass the model picker when `.workflow/config.json` sets `workers` or `"inherit"`. When unconfigured, prompt for a deep-reasoning model and pause (`tool_calls: []`) before `adversarial-critic`. Recommend `/compact` or a fresh session before `"subagent"` critic runs.

### 1.10 Workflow-Wide Merge-Conflict Inspection, Complexity Gating, and Critic Re-Audit Invariant (GH-126, GH-326)

`PreToolUse` gates `git rebase` for operator direction (`SCAR-GIT-0025`). Apply one sequence at any workflow target (Target 30 through Target 80) when upstream conflicts occur (`SCAR-GIT-0020`):

1. Stop without altering Git state (`SCAR-GIT-0025`). Inspect upstream commits (`git log --oneline --stat HEAD..origin/main`) and conflicting hunks before dispatching `tdd-worker`.
2. Classify conflicts as trivial/mechanical or complex/semantic, and report affected hunks and trade-offs. For complex conflicts, prompt for a conflict-resolution plan or a Target 20 `20_plan.md` revision.
3. Obtain explicit operator approval for `git rebase origin/main` (pre-PR targets including Target 60) or forward `git merge origin/main` (open PRs per `SCAR-GIT-0018`).
4. After resolution, run `verify-regression`, re-lock `approved_tree.txt` (`SCAR-GIT-0023`), and run `make test-static`. Then re-run Target 40 `adversarial-critic` (`T60 -> T40` at Target 60) with `skills/makeflow/references/04_six_pillars_adversarial_review.md` (`SCAR-PROC-0105`).

### 1.11 Prohibit Arbitrary Output Limits and Require Volume Triage Interview (SCAR-TOOL-0016)

Never unilaterally append arbitrary `--limit`, `-n`, `head -n`, or SQL `LIMIT` (`PreToolUse` enforces `SCAR-TOOL-0016`, `lib/guards/output_limit_guard.py`, `guards.outputLimitMode`). Report exact `M of N` coverage if justified. If volume threatens context, halt and interview the user: revise filters, set user-approved limits, count rows first, or proceed without limits.

### 1.12 Canonical Plugin and Repository Path Map

1. Root manifests: `./hooks.json`, `./plugin.json`, `./mcp_config.json`, `./default_config.json`. MCP server: `./mcp/server.py`.
2. CLI entrypoints: `./scripts/*.py` (`scripts/pre_tool_guard.py`, `scripts/workflow_gates.py`, `scripts/tdd_guard.py`, `scripts/emit_reflex.py`, `scripts/session_start.py`).
3. Shared libraries: `./lib/` (`lib/config/__init__.py`, `lib/scars/`, `lib/gates/workflow_gates.py`, `lib/guards/pre_tool_guard.py`, `lib/guards/regression_gate.py`, `lib/guards/shell_safety.py`).
4. Rules and docs: `./rules/AGENTS.md`, `./skills/makeflow/SKILL.md`, and `skills/makeflow/references/`.
5. Non-existent paths: No `hooks/` directory exists in this repository.

### 1.13 Immediate Supervisory Halt During Subagent Execution (SCAR-PROC-0095)

1. Honor `workers.<role>.mode` (`"supervisor"` default, `"subagent"` for `adversarial-critic`). In `"subagent"` mode, enforce Immediate Supervisory Halt (`tool_calls: []`) right after `invoke_subagent` (`PreToolUse` airlock, `08_subagent_orchestration.md`).
2. Defer live bug reproduction from Target 15 to Target 30 (`tdd-worker`).
3. In Target 15 `"supervisor"` mode, explore on demand with `git ls-files --cached --others --exclude-standard` or `repo-tree` (`COUNT_ONLY=1`, `PATH_PREFIX=<dir>`). In `"subagent"` mode, direct `archaeology-worker` via `workflow_repo_tree` (`countOnly`, `pathPrefix`). Use `workflow_repo_grep` (or `git grep -n`) before targeted reads on >400-line files. Submit `15_archaeology_receipt.json` via `workflow_submit_report` without re-reading scanned files.

### 1.14 Black-Box Harness Boundary (SCAR-PROC-0124)

During Target 30 through Target 90, treat Makeflow as a black box (`PreToolUse` enforces `SCAR-PROC-0124`). Do not read out-of-scope internals or runtime locks. Run `make -f .workflow/state/Makefile` targets directly and follow exit-2 Vector 4 Reflex output. Read only `.workflow/state/20_plan.md`, active diff, or `skills/makeflow/`. If blocked, stop and ask the user.

### 1.15 Prohibit Unapproved Multi-Agent Fan-Out (SCAR-TOOL-0025)

Never call `run_workflow` or `swarm` without a completed, approved `ask_question` in the current turn (`PreToolUse` enforces `SCAR-TOOL-0025`, `lib/guards/fanout_guard.py`). Disclose tool, worker count, model tier, token impact, and single-session alternative in chat (`SCAR-HCI-0008`). Unreadable transcripts fail closed to `force_ask`.

## 2. Production Data Protection Rules

Never connect tests or commands to live production databases or mutable production files (`PreToolUse` enforces live DB blocks). Point tests to `*_test` or `database.testDatabases`, in-memory stores, temp dirs, or mocks.

1. Two-tier test isolation (`SCAR-TEST-0008`): Split tests into two tiers. Run unit tests in memory (`127.0.0.1:0` or temp Unix sockets allowed). Isolate integration tests behind markers.
2. Safe file promotion (`SCAR-SYS-0005`): Use `shutil.copyfile` across system users, never `shutil.copy2` or `copystat`.
3. Runtime path pre-flight (`SCAR-SYS-0006`): Check `TMPDIR` with `validate_runtime_path` before native extensions.
4. POSIX signal trapping (`SCAR-SYS-0007`): Intercept `SIGTERM` and `SIGINT` with `SignalTrap` for LIFO cleanup and lockfile removal.
5. Atomic directory locks (`SCAR-SYS-0008`): Use `os.mkdir`/`mkdir` and remove with `os.rmdir`.

## 3. Code Edit and Architecture Rules (`SCAR-PROC-0104`)

1. Review before edit (`SCAR-PROC-0104`): Read target files and type contracts before editing. Apply minimal edits favoring composition over inheritance.
2. Pre-flight static analysis (`SCAR-TEST-0010`): Run `ruff`, `flake8`, or AST checks before functional suites.
3. Fail-fast targeted test loops (`SCAR-PROC-0104`, `SCAR-TEST-0009`, `SCAR-TEST-0012`): Run targeted tests with `-v -x` until green. Run `make -f .workflow/state/Makefile verify-regression` to seal `.workflow/state/30_regression_receipt.json` before Target 40. Keep `review.allowCriticHermeticTests` `false` in `./default_config.json`.
4. Data access: Use an ORM by default, or parameterized SQL/NoSQL inside repository methods for large datasets.
5. Anti-speculative defenses (`SCAR-ARCH-0007`): Defend only against inputs reachable by verified real callers.
6. Polyglot layer separation (`SCAR-ARCH-0008`): Follow `skills/makeflow/references/polyglot/<lang>.md` (`entrypoints -> library`) and offer a Target 20 user choice if an existing layout is messy.
7. Preserve structured data (`SCAR-ARCH-0010`, `SCAR-TOOL-0013`): Persist upstream JSON via `workflow_submit_report` instead of regex-scraping Markdown.
8. Automatic documentation sync (`SCAR-PROC-0159`, `SCAR-DOC-0016`): Inventory affected docs at Target 15, disclose in `20_plan.md`, update in Target 30, and verify builds at Targets 40 and 50.
9. Semgrep discovery: On `"Please add my semgrep libraries to makeflow-skill config"`, run `scripts/discover_semgrep_rules.py --json`, list results, prompt with `ask_question` for `.workflow/config.json` or global config, and save via `--add --scope`.

### 3.1 Temporary Script and Automation Rules (`SCAR-SH-0001`, `SCAR-TOOL-0007`, `SCAR-ARCH-0005`)

1. For unspecified scratch scripts, prefer Dart over Python if Dart is installed.
2. If Dart is not installed, use Python.
3. Never attempt to install Dart.
4. If shell commands need complex quoting, write the script to a temporary directory. Pass its path to the runtime interpreter (`dart` or `python3`, `SCAR-SH-0001`).
5. Encapsulate CLI script logic in `BaseScript` subclasses (`SCAR-ARCH-0005`). Place shared modules in `lib/` without shebangs. Keep thin wrappers in `scripts/` without cross-script imports. Put unit tests in `tests/`.

## 4. Simple English Documentation Rules

Apply these rules to docs, plans, changelogs, and PR bodies: Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point.

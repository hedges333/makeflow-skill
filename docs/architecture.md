# Architecture and Foundations

[Back to Documentation Index](index.md)

## Six Theoretical Foundations

Six computer science and software design models shape Makeflow:

1. **Stuart Feldman (1976)**: `make` evaluates build targets as a DAG so prerequisites complete before downstream targets run.
2. **Fernando Flores (1986) and John Searle (1985)**: Committed speech acts model tasks as explicit requests, promises, assertions, and human declarations.
3. **Nuel Belnap (1977)**: Four-valued logic classifies repository facts during archaeology as `ESTABLISHED`, `CONTRADICTED`, `UNKNOWN`, or `RETRACTED`.
4. **AT&T System V `init.d`**: Lexically numbered files (`00_..` through `99_..`) restore execution state cleanly on startup.
5. **Gang of Four (1994) and Robert Nystrom (2014)**: [`14_design_patterns_and_architecture.md`](../skills/makeflow/references/14_design_patterns_and_architecture.md) covers composition, ORMs, parameterized queries, and game frame budgets.
6. **Francisco Grandón (`@fgrandon`, 2026)**: [*Antigravity Field Notes*](https://dev.to/fgrandon/series/45720) inspires Vector 4 Reflex gates (`SCAR-ARCH-0006`) that emit exit code `2` recovery hints. This keeps [`skills/makeflow/SKILL.md`](../skills/makeflow/SKILL.md) under `24,576` bytes (`make check-skill-budget`).

---

## Enforcement Layers

1. **Hardware Hooks ([`./hooks.json`](../hooks.json))**:
   - `SessionStart` (`scripts/session_start.py`) detects active `.workflow/state/` files, guides compact JSON restoration via `workflow_get_state`, and reports active config. It injects `PLUGIN_ROOT`-resolved phase and companion manual breadcrumbs inline inside `injectSteps[0].systemMessage.systemMessage`. Top-level stdout stays strictly `{"injectSteps": [...]}` or `{}` for Antigravity `protojson` compatibility (GH-889). When a ticket is active, it restores the terminal title directly on the controlling TTY (`direct_tty_only=True`, GH-565).
   - `PreInvocation` (`scripts/pre_invocation.py`) refreshes `supervisorConversationId` in `.workflow/state/active_target.json` on explicit human `USER_INPUT` via `lib/guards/alert_policy.py` and restores the active ticket terminal title directly on the controlling TTY before each model call (GH-565, GH-783). That step preserves the ticket title after `ask_question` TUI teardown. It also scans `transcriptPath` for completed compaction `CHECKPOINT` steps and returns `{}` on normal turns to preserve prompt caching. After compaction, it injects active target, approval status, pause-gate prohibitions (`SCAR-PROC-0102`, `SCAR-PROC-0161`), and the `PLUGIN_ROOT`-resolved phase manual path.
   - `PreToolUse` (`scripts/pre_tool_guard.py`) enforces these runtime guards:
     - Production database protection and destructive Git blocks.
     - Arbitrary output-limit blocks (`SCAR-TOOL-0016`, `lib/guards/output_limit_guard.py`).
     - Schedule timer-polling blocks (`SCAR-TOOL-0024`, `lib/guards/schedule_poll_guard.py`).
     - Complex inline-script blocks (`SCAR-SH-0001`, `lib/guards/inline_script_guard.py`).
     - Multi-agent fan-out confirmation blocks (`SCAR-TOOL-0025`, `lib/guards/fanout_guard.py`).
     - Pause-gate turn boundaries (`SCAR-PROC-0102`) and Target 42 and Target 45 chat display template conformance (`lib/review_chat_template.py`).
     - Write protection on `.workflow/state/approvals.json` and `.workflow/state/30_static_receipt.json`.
     - Subagent airlocks (`SCAR-PROC-0095`) and black-box harness boundaries (`SCAR-PROC-0124`).
     - Alert policy evaluation (`lib/guards/alert_policy.py`) and detached audio alerts (`lib/alert_sound.py`) on allowed `ask_question` or `question` calls.
   - Unified static-check runner (`lib/guards/static_receipt.py`, invoked via `scripts/workflow_gates.py run-test-static`) coordinates `Makefile`, `.workflow/state/Makefile`, and `lib/gates/auto_remediate.py`. During active tickets, it seals `.workflow/state/30_static_receipt.json` over working-tree, Git `HEAD`, Makefile, toolchain, `checks_executed`, and gitignored environment hashes so unchanged trees skip duplicate static scans without any force-skip flag.
   - `PostToolUse` (`scripts/post_tool_use.py`) runs after each `ask_question` step. When a ticket is active, it delegates to `lib.terminal_title.restore_hook_terminal_title` (GH-565). That helper writes escape bytes directly to the controlling TTY without writing to stdout. On handled I/O, JSON, and import errors, it returns `{}` with exit code 0. On any other error, the host hook runner fails open. So the hook never blocks the agent.
   - `Stop` (`scripts/stop_guard.py`) intercepts idle plain-text Target 50 commit approval prompts and Target 90 SemVer release prompts (`Unreleased`, `patch`, `minor`, `major`) that omit `ask_question` (`SCAR-HCI-0008`). It forces one continuation (`continuationActive == false`) while keeping merge conflicts, Class 1 scar drafts, error escalations, completed prompts, armed autopilot, and other targets unblocked. On allowed idle `NO_TOOL_CALL` pauses and error stops matching the ticket `supervisorConversationId`, it evaluates policy via `lib/guards/alert_policy.py` and plays detached audio alerts via `lib/alert_sound.py`.
2. **MCP Server ([`mcp/server.py`](../mcp/server.py))**:
   - Exposes 11 deterministic tools over JSON-RPC stdio: `workflow_get_state` (compact JSON summary of active target, ticket, approvals, reports, parking, main sync, and manual breadcrumbs), `workflow_advance_target`, `workflow_verify_tree`, `workflow_safety_check`, `workflow_get_config`, `workflow_poll_ci`, `workflow_query_scars`, `workflow_repo_tree`, `workflow_repo_grep`, `workflow_git_ancestry`, and `workflow_submit_report`.
   - Persists human plan and review approvals automatically in `.workflow/state/approvals.json` (`lib/approval_state.py`) and enforces strict canonical JSON stage report validation (`check-report`, `SCAR-PROC-0162`) across `15_archaeology_receipt.json`, `30_tdd_report.json`, `40_critic_review.json`, and `70_bot_triage.json` in both supervisor and subagent modes.
   - Emits `PLUGIN_ROOT`-resolved manual breadcrumbs (`lib/reference_manuals.py`) across `workflow_get_state`, `workflow_advance_target`, `workflow_submit_report(archaeology)`, GNU Make transitions, `.workflow/state/99_next_action.md`, and Vector 4 Reflex errors (including matching `scars/<spoke>.md` paths).
3. **Repository Module Layout (`SCAR-ARCH-0005`, `SCAR-ARCH-0008`)**:
   - `lib/`: Reusable Python library modules and domain subpackages (`lib/config/`, `lib/forges/`, `lib/trackers/`, `lib/scars/`, `lib/gates/`, `lib/guards/`) without shebang headers (see [API Reference](api/index.md)).
   - `scripts/`: Thin executable CLI wrappers delegating to `BaseScript` subclasses in `lib/` (including `scripts/wait_ci.py` for bounded background Target 70 CI watching).
   - `mcp/`: MCP server entrypoint.
   - `tests/`: Zero-dependency `unittest` suites run by `make test`.
   - `skills/makeflow/`: Core skill manifest, modular references, polyglot guides, and bundled SQLite scar database.
   - `assets/`: Project logo (`assets/logo.svg`) and six bundled CC0 audio alert clips (`assets/sounds/`).
   - `adapters/`: Platform adapters for OpenCode (`adapters/opencode/`) and ChatGPT (`adapters/chatgpt/`).
   - `docs/`: Progressive disclosure user guides, maintainer runbooks, and auto-generated API docs (`make docs` and `make docs-check`).

---

## Decoupled Forge and Issue Tracker Providers

Makeflow separates three concerns into independent layers:

1. **Raw Local Git**: Core DAG gates call `git` directly for branching, staging, commits, tree hashing, and worktrees.
2. **Git Forge Providers (`lib/forges/`)**: Hosted code review, CI polling, peer review checks, and remote merge commands implement `GitForgeProvider`. Built-in providers are `github` (`GitHubForgeProvider`) and `pure_git` (`PureGitForgeProvider`). Each forge declares `ForgeCapabilities`, including Target 75 `merge_cli_commands`.
3. **Issue Tracker Providers (`lib/trackers/`)**: Ticket lookup, intake conflict checks, dependency checks, claiming, and closure implement `IssueTrackerProvider`. Built-in providers are `github` (`GitHubTrackerProvider`) and `local` (`LocalTicketTrackerProvider`). Each tracker declares a `TicketIdScheme` for ID normalization, branch parsing, and commit trailers.

The `ForgeRegistry` and `TrackerRegistry` resolve configured or auto-detected providers at runtime. Mixed-mode pairings work without modifying core DAG gates. For example, a repository can pair a `github` forge with a `local` tracker. Commit messages enable `closes #<N>` auto-closing only when the active tracker matches the active forge and the forge supports same-provider auto-closing.

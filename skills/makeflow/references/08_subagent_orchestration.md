# 08. Subagent Orchestration and Delegation Protocol

This manual explains how the supervisor agent delegates work to child subagents so the main context window stays small.

## 1. Depth-0 Supervisor and Configurable Worker Modes

The main orchestrator agent runs at Depth 0 as a `make` supervisor.
Each worker role declares `"mode"` (`"supervisor"` or `"subagent"`) and optional `"model"` under `"workers"` in `.workflow/config.json`:

1. Routine workflow phases (`archaeology-worker`, `tdd-worker`, `triage-worker`) default to `"mode": "supervisor"`. Executing routine phases in the active session keeps the prompt cache warm and avoids duplicate file reads.
2. Independent review (`adversarial-critic`) defaults to `"mode": "subagent"` with `"model": "inherit"` so the critic audits the staged diff in a fresh un-primed context.
3. Only the supervisor writes `.workflow/state/` files directly (`SCAR-TOOL-0013`). Both supervisor-mode and subagent-mode workers submit validated JSON reports via MCP `workflow_submit_report` (`SCAR-PROC-0162`). The server writes canonical `.json` and rendered `.md` files atomically while the supervisor halts in subagent mode (`SCAR-PROC-0095`).

### 1.1 Supervisor-Mode Parity and Canonical Stage Report Verification (`SCAR-PROC-0162`)

Running a stage with `"mode": "supervisor"` changes only the execution location.
It never lowers the rigor or artifact standard required by the corresponding worker in `agents/*.md`.

1. Follow the exact checklist in `agents/<role>.md` when running that stage in supervisor mode.
2. Submit the stage's canonical JSON payload via MCP `workflow_submit_report` to write `.json` and rendered `.md` atomically.
3. Verify any stage report directly with `make -f .workflow/state/Makefile check-report REPORT_TYPE=<type>` (`archaeology`, `tdd_report`, `critic_review`, or `bot_triage`).
4. DAG transitions enforce strict canonical JSON verification with zero Markdown-only fallback:
   - `T15 -> T20` (`approved-plan`): requires valid `15_archaeology_receipt.json` (non-empty `belnap_facts`, `consulted_references`, and `testing_strategy.scenarios`) plus valid `20_plan.md` (`check-plan`).
   - `T30 -> T40` (`adversarial-review`): requires valid `30_tdd_report.json` (non-empty `changed_files` and at least one passing `green` or `regression` command) plus `30_regression_receipt.json` and `approved_tree.txt`.
   - `T40 -> T42` and `T40 -> T45`: require promoted canonical `40_critic_review.json` with all six pillars and exact verdict-to-blocker parity.
   - `T70 -> T75` (`ready-to-land`): requires valid `70_bot_triage.json` with `ready_to_land: true`, `ci_status: "PASSING"`, `quiescence_satisfied: true`, and at least one recorded check.

## 2. Worker Roles and Default Modes

Four worker roles handle workflow phases:

- `archaeology-worker` (Target 15): Scans languages, subprojects, sibling APIs, and existing tests with read-only tools. Default mode: `supervisor` (subagent tier default: `inherit`).
- `tdd-worker` (Target 30): Writes failing tests first, writes minimal feature code, runs targeted loops, and verifies full active subproject regressions via `verify-regression`. Default mode: `supervisor` (subagent tier default: `inherit`).
- `adversarial-critic` (Target 40): Audits the Git tree diff in an isolated read-only context without authoring bias (optional read-only hermetic tests only when `review.allowCriticHermeticTests: true`). Default mode: `subagent`, default model: `inherit`.
- `triage-worker` (Target 70): Polls remote CI checks and review bot comments through 180 seconds of quiet time. Default mode: `supervisor` (subagent tier default: `inherit`).

Read [13. Configuration and User Preferences](13_configuration_and_user_preferences.md) to override worker modes or model tiers per role.

When dispatching `adversarial-critic` at Target 40:
1. If `.workflow/config.json` specifies `workers` or `"inherit"`, bypass the model picker prompt.
2. When model selection is unconfigured in interactive IDEs, prompt the user to select a deep-reasoning model. Stop tool calls (`tool_calls: []`) to pause before critic dispatch.
3. On long sessions before subagent dispatch, recommend running `/compact` or opening a fresh session at Target 00 (`read-init-d`) so prompt cache expiry during review stays cheap.

## 3. Subagent Tool Permissions (GH-83, GH-108)

Antigravity CLI pre-registers `agents/*.md` at startup so the supervisor calls `invoke_subagent` directly.
Each `agents/*.md` file declares `name`, `description`, and a `tools:` list of built-in component tools:

| Subagent Role | Mutating / Shell Tools in `tools:` | Reason |
| :--- | :--- | :--- |
| `archaeology-worker` | None (read-only) | Safe read-only inspection with automatically mounted MCP tools. |
| `tdd-worker` | `write_file`, `edit_file`, `run_command` | Writes tests and production code and runs targeted test loops. |
| `adversarial-critic` | `run_command` | Runs git diff checks while file edits remain unmounted. |
| `triage-worker` | `run_command` | Runs git checks and uses automatically mounted MCP tools for CI polling. |

The runtime attaches `call_mcp_tool`, `list_resources`, and `read_resource` to subagents automatically outside the component registry.
Never list `call_mcp_tool`, `list_resources`, or `read_resource` under `tools:` in `agents/*.md`.

## 4. Subagent Lifecycle and Timers

Follow three rules when launching background subagents:

1. When you start a long subagent task such as CI polling, pair `invoke_subagent` with `schedule(DurationSeconds: 60, TimerCondition: "<subagent-id>")`.
2. Enforce Immediate Supervisory Halt (`tool_calls: []`) right after dispatch and wait for the `<SYSTEM_MESSAGE>` notification (`SCAR-PROC-0095`). Never poll in a loop with shell `sleep` commands (`SCAR-PROC-0053`).
3. If a timer conflict happens twice in a row, stop and yield to the user (`SCAR-PROC-0138`).

### 4.1 Deterministic Supervisory Halt Airlock (`SCAR-PROC-0095`)

The `PreToolUse` hook in `./hooks.json` runs `scripts/pre_tool_guard.py` and `lib/guards/turn_boundary.py` across eight supervisor tools:

1. When `invoke_subagent` starts `archaeology-worker`, `tdd-worker`, `adversarial-critic`, or `triage-worker`, the hook writes `.workflow/state/active_subagent.json`.
2. The lock file records `supervisorConversationId`, `typeName`, and `dispatchedStepIdx` from `transcriptPath`.
3. If a child subagent calls tools (`conversationId != supervisorConversationId`), the airlock passes while safety guards stay active.
4. While the phase worker runs, concurrent supervisor calls are denied with a `SCAR-PROC-0095` Vector 4 Reflex (a runtime recovery directive).
5. If a human `USER_INPUT` step arrives before wakeup, supervisor inspection tools (`read_file`, `manage_subagents`, `ask_question`, `call_mcp_tool`, `run_command`) are allowed.
6. When the subagent `<SYSTEM_MESSAGE>` wakeup arrives, the hook unlinks `.workflow/state/active_subagent.json` and resumes normal supervisor execution.

### 4.2 Mandatory Multi-Agent Fan-Out Confirmation (`SCAR-TOOL-0025`)

Never invoke `run_workflow` or `swarm` without a completed, operator-approved `ask_question` confirmation in the current turn.
The `PreToolUse` hook in `./hooks.json` enforces this boundary through `lib/guards/fanout_guard.py`:

1. Disclose the fan-out tool, worker count, model tier, token cost, and single-session alternative in chat (`SCAR-HCI-0008`).
2. Call `ask_question` explicitly naming `run_workflow` or `swarm` with clear approve and decline options.
3. PreToolUse denies missing, unrelated, cross-tool, prior-turn, or declined `ask_question` confirmations with a `SCAR-TOOL-0025` Vector 4 Reflex.
4. When `transcriptPath` is missing, empty, or unreadable, `PreToolUse` fails closed to `force_ask` instead of allowing execution.

## 5. Socratic Subagent Delegation Protocol

Do not prompt subagents with flat imperative commands alone. Frame dispatch prompts using directive-embedded Socratic questions to prune reckless reasoning branches:

1. **`archaeology-worker` (Target 15)**:
   Keep `archaeology-worker` strictly read-only without shell tools. Direct it to explore files on demand via MCP `workflow_repo_tree` using `countOnly` and `pathPrefix` (backed by `git ls-files --cached --others --exclude-standard`). Direct it to locate symbols via MCP `workflow_repo_grep` (`countOnly`, `filesOnly`, `pathPrefix`) before targeted line reads in files over 400 lines. Load only Target 15 manuals needed for the ticket scope (`SCAR-PROC-0105`): `skills/makeflow/references/02_archaeology_and_planning.md`, `skills/makeflow/references/14_design_patterns_and_architecture.md`, `skills/makeflow/references/09_synthetic_scars_catalog.md`, and `skills/makeflow/references/11_polyglot_monorepos.md`. Defer Target 30 and Target 40 manuals unless the ticket edits them.
   > *"Exploring on demand with MCP `workflow_repo_tree` (`countOnly` and `pathPrefix`, reporting greenfield on `0 files`) and MCP `workflow_repo_grep` (`countOnly`, `filesOnly`) for targeted line-range reads, what stack facts exist? Did you audit sibling OO patterns, module cohesion boundaries, and `skills/makeflow/references/scars/`? Did you run both focused `workflow_query_scars` calls with task `query` keywords across `.workflow/scars/scars_registry.db` and configured `scars.databases` tiers? Did you cover the detected stack plus `language: "universal"` with `excludeCategories: ["WORKFLOW"]`? What concrete file evidence proves each claim ESTABLISHED?"*
2. **`tdd-worker` (Target 30)**:
   Anchor explicit paths (`SCAR-PROC-0105`): `.workflow/state/20_plan.md`, `skills/makeflow/references/03_tdd_and_code_quality.md`, `skills/makeflow/references/04_testing_isolation.md`, `skills/makeflow/references/14_design_patterns_and_architecture.md`, `skills/makeflow/references/09_synthetic_scars_catalog.md`, `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`, and `skills/makeflow/references/polyglot/<lang>.md`. Never substitute a supervisor summary for `.workflow/state/20_plan.md` (`SCAR-PROC-0160`). Instruct `tdd-worker` to read `.workflow/state/20_plan.md` in full from disk with pagination when long. Pass the planned complexity tier, TDD slice count, worker round estimate, scar IDs, and Socratic probes. On any merge conflict (`SCAR-GIT-0020`), stop without altering Git state (`SCAR-GIT-0025`). Inspect upstream commits and conflicting hunks before dispatching `tdd-worker`. Classify conflicts as trivial/mechanical or complex/semantic. For complex conflicts, ask the operator to approve a conflict-resolution plan or revise `20_plan.md`. After resolution, run `verify-regression`, re-lock `approved_tree.txt` (`SCAR-GIT-0023`), run `make test-static`, and run Target 40 `adversarial-critic`.
   > *"Did you honor `.workflow/state/20_plan.md` by reading it in full from disk rather than a summary (`SCAR-PROC-0160`)? Did you follow the planned TDD slice count without padding trivial fixes and the anchored manuals? Did you inspect `skills/makeflow/references/scars/`? Did you run both focused `workflow_query_scars` calls with task `query` keywords (`refreshLoaded: true`) across `.workflow/scars/scars_registry.db` and configured `scars.databases` tiers? Did you cover the target stack plus `language: "universal"` with `excludeCategories: ["WORKFLOW"]`? Did Red fail on missing behavior before production edits? Did you refactor after `verify-green` and remove any unneeded abstraction?"*
3. **`adversarial-critic` (Target 40)**:
   > *"Does this staged Merkle tree diff satisfy the Six Pillars in skills/makeflow/references/04_six_pillars_adversarial_review.md? Did you audit Tier 1 scars in `skills/makeflow/references/scars/`? Did you query `.workflow/scars/scars_registry.db` and configured `scars.databases` tiers via `workflow_query_scars` using diff-focused `query` keywords? If this diff causes a production outage, what is the most likely failure point? Did changing an existing test mask a real regression?"* (`SCAR-PROC-0105`)
4. **`triage-worker` (Target 70)**:
   > *"Did continuous integration checks pass, and did bots or contributors file comments that need to be triaged against `workflow_query_scars`? If comments exist, does each finding require an Accept, Defend, Defer, or Acknowledge action without expanding ticket scope?"*

### 5.3 Critic Observation Triage and Relationship-Based Rollup Guidance

When handling review findings from `adversarial-critic`, the supervisor must adhere to the 4-step triage protocol (`SCAR-PROC-0108`):
1. **Existing Issue Deduplication**: Query open issues (`gh issue list`) before recommending any new issue to prevent duplicate backlog tickets.
2. **Scope Relationship and Rollup**: Classify observations relative to active ticket scope:
   - **Very Related**: Triage as a blocker for `tdd-worker`.
   - **Somewhat Related**: Present the human operator with a choice between rolling up the fix into the current change or filing a ticket.
   - **Totally Unrelated**: Propose filing a new ticket after deduplication.
3. **Conscious Dismissal**: Dismiss observations with negligible risk or outsized complexity, documenting the engineering rationale without filing an issue.
4. **Human Escalation Gate**: Prohibit autonomous ticket creation. Wait for explicit human declaration before opening any issue.

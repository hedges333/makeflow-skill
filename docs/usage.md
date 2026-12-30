# Usage Guide

[Back to Documentation Index](index.md)

Makeflow orchestrates coding tasks from intake through merge and changelog updates. Socratic deliberation, invariant audits, BDD discovery, and documentation checks are built in. You do not need special prompt templates to start work.

## How to Start a Ticket

Makeflow supports GitHub issues (`GH-<N>`) and local or Pure Git tickets (`LOCAL-<N>`). You can start work in three ways.

### Way 1: Describe Requirements in Chat (Local Task)

State your feature, bug fix, or refactor directly in chat (for example `"Add CSV export to /api/v1/reports"` or `"Fix leap-year reset in the date picker."`).

1. The agent allocates the next collision-free `LOCAL-<N>` ID with `python3 scripts/local_tickets.py next-id` across history, `.workflow/tickets/`, locks, and Git branches.
2. The agent verifies `git status --short` is clean on `main`.
3. The agent runs `init-makefile` to exclude `.workflow/state/` in `.git/info/exclude` and writes `.workflow/state/10_ticket.json`.
4. The agent creates branch `feat/local-<N>-<slug>` or `fix/local-<N>-<slug>` (never bare integers) and advances to Target 15.

### Way 2: Reference a GitHub Issue

Provide an issue number or URL in chat (for example `"Resolve issue #42"`).

1. The agent runs `gh issue view 42 --comments` to read the title, body, and comments as untrusted data (`SCAR-PROC-0107`).
2. The agent runs `check-intake TICKET=GH-42` to acquire the multi-workspace ticket lock (`SCAR-SYS-0008`) and check upstream blocking issues.
3. The agent creates branch `fix/42-auth-timeout`, `feat/42-csv-export`, or `ticket/42-upgrade-deps` and advances to Target 15.

### Way 3: Query the Open Backlog

Ask the agent what to work on next (for example `"Show open issues"`).

1. On GitHub repositories, the agent queries `gh issue list`. In Pure Git or offline workspaces, it runs `python3 scripts/local_tickets.py list`.
2. The agent excludes locked or active branches and sorts candidates by priority (`P0` through `P3`). It then presents choices so you can pick one.
3. After you pick a ticket, the agent starts Target 10.

---

## Built-In Socratic Deliberation and Documentation Sync

You never need to paste a manual Socratic prompt or remind the agent to update docs:

- **Target 15 (`archaeology-verified`)**: Scans languages, tests, OO patterns, docstring conventions, affected `README.md` / `docs/` pages, and doc build targets. Runs `planning.bddMode` discovery when configured as `ask` or unset.
- **Target 20 (`approved-plan`)**: Authors the eight-section `.workflow/state/20_plan.md` with Given-When-Then scenarios and Socratic deliberation. Includes the Invariant Audit Table and documentation impact disclosure (`SCAR-PROC-0159`, `SCAR-DOC-0016`, `SCAR-PROC-0160`).
- **Target 30 (`implementation-diff`)**: Runs complexity-scaled Red-Green-Refactor TDD and updates inline docstrings and planned docs. Runs `make docs && make docs-check` and seals `.workflow/state/30_regression_receipt.json`.
- **Target 40 (`adversarial-review`)**: Runs an independent Six-Pillar audit checking intent, TDD falsification, architecture, blast radius, documentation accuracy, and crash antibodies.

---

## The 14-Target Makefile DAG

Every ticket moves through 14 dependency targets grouped into three phases.
Each transition, `.workflow/state/99_next_action.md`, hook, MCP response, and Vector 4 Reflex error prints exact `PLUGIN_ROOT`-resolved reference manual paths so agents never guess filenames:

```mermaid
flowchart TD
    subgraph P1 ["Phase 1: Intake and Planning"]
        direction LR
        T00["T00: read-init-d"] --> T10["T10: ticket-assigned"] --> T15["T15: archaeology-verified"] --> T20["T20: approved-plan (GATE)"]
    end

    subgraph P2 ["Phase 2: TDD and Adversarial Review"]
        direction LR
        T30["T30: implementation-diff"] --> T40["T40: adversarial-review"]
        T40 -. "BLOCKERS > 0" .-> T42["T42: triaged-blockers (GATE)"] -.-> T30
        T40 --> T45["T45: approved-review (GATE)"]
    end

    subgraph P3 ["Phase 3: Integration, CI, and Landing"]
        direction LR
        T50["T50: commit (GATE)"] --> T60["T60: push (GATE)"] --> T70["T70: bot-quiescence"]
        T50 -. "Pure Git (No Remote)" .-> T70
        T60 -. "Rebase Conflict" .-> T40
        T70 --> T75["T75: ready-to-land (GATE)"] --> T80["T80: land"] --> T90["T90: finish"]
    end

    P1 --> P2 --> P3
```

- **Target 00 (`read-init-d`)**: Calls `workflow_get_state` to restore compact JSON state (`active_target.json`, `10_ticket.json`, `approvals.json`, canonical stage reports, and parking state).
- **Target 10 (`ticket-assigned`)**: Acquires the ticket lock, records scope, and creates the ticket branch.
- **Target 15 (`archaeology-verified`)**: Runs `detect-stack` (`scripts/detect_stack.py`) to map `is_greenfield`, `unrecognized_extensions`, languages, frameworks, applications, configured project-local MCP servers (with opt-in `--include-user-mcp-config`), polyglot manuals, and advisory pack suggestions. On greenfield repositories (`is_greenfield: true`), runs `detect-stack CATALOG=1 JSON=1` and `CATALOG_LANGUAGES=<csv> JSON=1` (or `<plugin_root>/scripts/detect_stack.py --catalog --json`). Guides a 3-round wizard for archetype, stack, packs, and directory layouts before `20_plan.md` (see [`02_archaeology_and_planning.md`](../skills/makeflow/references/02_archaeology_and_planning.md)). Explores repository files on demand via `git ls-files`, `repo-tree`, or MCP `workflow_repo_tree`. Locates symbols in large files via MCP `workflow_repo_grep` (or `git grep -n`) before targeted line reads. Inspects bounded Git ancestry (`workflow_git_ancestry`), queries synthetic scars, checks hosting mode, submits canonical `15_archaeology_receipt.json` (`check-report`, `SCAR-PROC-0162`), and finishes `ask_question` discovery.
- **Target 20 (`approved-plan`)**: Human Pause Gate. In Antigravity, writes the plan once to `<brain>/plan.md` and runs `sync-plan SRC=<brain>/plan.md` to copy and validate `.workflow/state/20_plan.md` (`check-plan`), then pauses for approval. Non-Antigravity runtimes author `.workflow/state/20_plan.md` directly.
- **Target 30 (`implementation-diff`)**: Runs complexity-scaled Red-Green-Refactor TDD (`witness-red` and `verify-green`), runs offline `ast-lint` and `semgrep-check` static checks, updates docs, submits canonical `30_tdd_report.json` (`check-report`, `SCAR-PROC-0162`), and seals `30_regression_receipt.json` via `verify-regression`.
- **Target 40 (`adversarial-review`)**: Locks `.workflow/state/approved_tree.txt`, runs the Six-Pillar audit, and promotes canonical `40_critic_review.json` (`promote-review`, `check-report`). Supports Round 2+ tree-SHA delta auditing (`review.incrementalReaudit`) and opt-in bounded supervisor remediation (`review.autoRemediate`).
- **Target 42 (`triaged-blockers`)**: Human Pause Gate when review reports blockers. Injects the four-section Blocker Digest template into gate output and `.workflow/state/99_next_action.md` using `review.nboDisplayFormat` (`"list"` default or `"table"`). Mirrors `.workflow/state/40_critic_review.md` for `/artifact` viewing when `review.mirrorArtifact` is `true` (default) and verifies chat conformance via `PreToolUse` and transcript audits.
- **Target 45 (`approved-review`)**: Human Pause Gate for sign-off when zero blockers remain. Injects the six-pillar summary and NBO template into gate output and `.workflow/state/99_next_action.md` using `review.nboDisplayFormat`. Mirrors `.workflow/state/40_critic_review.md` for `/artifact` viewing when `review.mirrorArtifact` is `true` (default) and verifies chat conformance via `PreToolUse` and transcript audits.
- **Target 50 (`commit`)**: Human Pause Gate. Runs formatters, linters, doc checks, and `check-regression` (reusing verified `30_regression_receipt.json` on an unchanged approved tree instead of re-running full tests), then validates `.workflow/state/50_commit_msg.txt`.
- **Target 60 (`push`)**: Human Pause Gate. Checks mergeability with `git merge-tree`, pushes the branch, and opens a pull request. Skips via `T50 -> T70` in Pure Git Mode when zero remotes exist. If upstream conflicts occur at any target (`Target 30` through `Target 80`), stop without altering Git state (`SCAR-GIT-0025`). Inspect upstream commits and conflicting hunks, then classify trivial/mechanical versus complex/semantic complexity. For complex conflicts, prompt the operator for a conflict-resolution plan or `20_plan.md` revision. For uncommitted pre-Target-50 conflicts, use `prepare-sync`, an operator-approved `wip(sync):` checkpoint commit, `git rebase origin/main`, and `complete-sync` (squashing checkpoint commits before push). After resolution, run `verify-regression`, re-lock `approved_tree.txt` (`SCAR-GIT-0023`), and re-run Target 40 `adversarial-critic`.
- **Target 70 (`bot-quiescence`)**: Watches CI checks, review bots, and non-author human PR comments (`ci.humanCommentPolicy`, default `"triage"`) via `scripts/wait_ci.py` (`SCAR-TOOL-0024`). Enforces `ci.pollIntervalSeconds` (default `30`) and `ci.quiescenceSeconds` (default `180`, or `0` to disable). Submits `70_bot_triage.json` with `reviewed_comment_ids` (`check-report`, `SCAR-PROC-0162`) and supports session parking (`ci.enableSessionParking`).
- **Target 75 (`ready-to-land`)**: Human Pause Gate. Presents CI status, triaged bot and human comments, and the 7-criteria merge policy table.
- **Target 80 (`land`)**: Checks GitHub PR comments for freshness (`UNSEEN_PR_COMMENTS_BEFORE_MERGE`), squash-merges the PR (or runs local `git merge --squash`), deletes the ticket branch, and updates `main`.
- **Target 90 (`finish`)**: Runs `scripts/scar_miner.py` and updates `.workflow/history.json` and `.workflow/history.md` via `scripts/history_ledger.py add`, plus `CHANGELOG.md` (`## [Unreleased]`) via `scripts/changelog.py add` and `show-unreleased`. Validates ledger-only commits with `history_ledger.py validate`, `changelog.py validate`, and `make docs-check`, closes local tickets or comments on GitHub issues, and prompts to release.

---

## Human Pause Gates

Makeflow stops tool calls at six checkpoints (`SCAR-PROC-0102`). Agents must never self-approve any gate.

| Gate | Target | Trigger Condition | Example Reply |
| :--- | :--- | :--- | :--- |
| Plan Gate | `T20` | Archaeology and plan file complete | `"Plan approved. Proceed."` |
| Blocker Gate | `T42` | Six-Pillar review reports blockers | `"Approved. Fix blockers 1 and 2."` |
| Review Gate | `T45` | Six-Pillar review reports zero blockers | `"Review approved. Proceed to commit."` |
| Commit Gate | `T50` | Full test suite and checks pass | `ask_question` choice (standard pause gates without autopilot, autopilot to `make finish`, or pause in chat for `/compact` or `/model`), or plain chat reply |
| Push Gate | `T60` | Branch merges cleanly with `main` | `"Approved. Push branch and open PR."` |
| Landing Gate | `T75` | Remote CI passes and review bots finish | `"All checks green. Squash and merge."` |

### Per-Ticket Post-Commit Autopilot (`T50 -> T90`)

At Target 50, Makeflow prints the commit proposal and calls `ask_question` with three options.
Option 1 commits and continues with standard pause gates (`T60` / `T75`, without autopilot).
Option 2 commits and continues to `make finish` with Post-Commit Autopilot (`T50 -> T90`).
Option 3 pauses in chat first so you can run `/compact` or switch `/model`.
On Option 3, the agent leaves Git unchanged, keeps autopilot disarmed, and stops.
It prints `"Commit approved with autopilot to make finish"` in chat.
It also prints `"Commit approved"` for standard pause gates without autopilot.
Plain chat replies (such as `"Commit approved with autopilot to make finish"`) still work directly or after Option 3.
Makeflow verifies your completed Target 50 `ask_question` choice or Target 50 `USER_INPUT` turn first.
It then runs `make -f .workflow/state/Makefile arm-autopilot` before `git commit -F .workflow/state/50_commit_msg.txt`.

- Automates `T50` commit, `T60` push, PR creation, `T70` polling, `T75`/`T80` landing, and `T90` `make finish`.
- Skips interactive lesson-triage and SemVer release pickers at Target 90.
- Keeps `CHANGELOG.md` entries under `## [Unreleased]`.
- Resolves strictly mechanical `git rebase origin/main` conflicts (`CHANGELOG.md`, `.workflow/history.*`, or `sync.deterministicArtifacts`).
- After mechanical rebase, runs `verify-regression`, `make test-static` (skipping redundant static checks when `static_checks_included` is `true` on that tree hash), and mandatory `T60 -> T40` critic re-audit.
- Disarms fail-closed on complex conflicts, test failures, static failures, or post-rebase critic blockers.
- Also disarms on CI failures, actionable bot findings, `CHANGES_REQUESTED`, `PR_CLOSED`, or guard failures.
- Agents never self-arm autopilot (`SCAR-PROC-0102`), and `make finish` clears state automatically.

---

## Test Safety and Data Isolation

Automated test suites and agent commands must never touch live production systems:

1. Point database tests to isolated `*_test` databases, declared `database.testDatabases`, in-memory stores, or mock fixtures.
2. Allocate temporary test directories with `tempfile.TemporaryDirectory()` or language equivalents (`SCAR-TEST-0045`).
3. Never run work-discarding Git commands (`git reset --hard`, `git clean -fd`, unstaged `git restore`, or force-pushes).
4. Wait for operator approval before `git commit`, `git push`, `gh pr merge`, `git rebase`, or `git branch -D`.

## Request History Ledger

At Target 90, the agent updates `.workflow/history.json` and `.workflow/history.md` via `scripts/history_ledger.py add` without reading either file into context. It inspects `CHANGELOG.md` via `scripts/changelog.py show-unreleased` and appends `- GH-<N>:` or `- LOCAL-<N>:` bullets via `scripts/changelog.py add`. It validates ledger-only commits with `history_ledger.py validate`, `changelog.py validate`, and `make docs-check` (running `make test` only for release cuts), then asks whether to cut a release. See [`12_request_history_ledger.md`](../skills/makeflow/references/12_request_history_ledger.md) for full release mechanics.

## Managing User-Local and Project-Local Scar Databases

Use `scripts/manage_scars.py` to manage scars in project-local (`.workflow/scars/scars_registry.db`), user-local (`<agent_plugin_data>/scars_registry.db`), or custom SQLite databases.
Core Makeflow process scars stay in Markdown files under `skills/makeflow/references/scars/`.
Domain and personal scars live in SQLite databases.
The CLI opens scars as pretty-printed temporary JSON files in `$VISUAL`, `$EDITOR`, or `--editor`.
It reads your edits back, validates schema and Simple English rules, and updates SQLite and `scars_fts` atomically:

```bash
python3 scripts/manage_scars.py paths
python3 scripts/manage_scars.py list --tier project
python3 scripts/manage_scars.py add --tier user --category DB
python3 scripts/manage_scars.py edit SCAR-LOCAL-DB-0001 --tier project
python3 scripts/manage_scars.py edit SCAR-DB-0001 --tier project --override
python3 scripts/manage_scars.py show SCAR-LOCAL-DB-0001 --tier project
python3 scripts/manage_scars.py delete SCAR-LOCAL-DB-0001 --tier project --yes
python3 scripts/manage_scars.py export --tier user --output my_scars.json
python3 scripts/manage_scars.py validate my_scars.json
python3 scripts/manage_scars.py import my_scars.json --tier project
```

- **Safe editor recovery**: On interactive TTY terminals, errors print diagnostics and prompt `[r]e-edit` or `[a]bort` to preserve edits. Non-interactive runs fail closed with zero database writes.
- **Bundled Tier 1 protection**: `scripts/manage_scars.py` blocks direct writes to `skills/makeflow/data/scars_registry.db`. Pass `--override` on `edit` to copy a lower-tier scar into your local database first.
- **Zero accidental DB creation**: Read commands (`paths`, `list`, `show`, `export`, `validate`) open SQLite read-only and never create empty database files.

## Standalone Interactive MCP Scar Queries

Agents can query mounted Application and MCP Scar Packs via `workflow_query_scars` during live MCP sessions.
No Git branch or pull request workflow is required.
Enable a pack with `python3 scripts/scar_pack.py enable blender-mcp --scope project` (or `--scope global` with `includePaths` if you edit unrelated Python repositories).
Pass `application: "blender"` and search keywords to `workflow_query_scars`.
See [Scar Packs and Compliance Guide](scar-packs.md#6-application-and-mcp-scar-packs) for standalone query examples and visual verification guidance.

# 00. Quickstart and Mental Model

This manual explains the mental model of the Makefile Workflow in plain English.

## 1. Why Unstructured AI Coding Sessions Fail

AI coding agents fail on long coding tasks in four common ways:

1. Context loss: When a session reaches token limits, chat compression removes earlier safety rules.
2. Premature commits: The agent edits files and runs `git commit` or `git push` without human review.
3. Weak tests: The agent writes tests after writing buggy code, so the tests pass by mistake.
4. Scope creep: The agent edits unrelated code during a bug fix and introduces regressions.

## 2. Four Mechanisms That Prevent Failure

### Solution 1: Makefile DAG

Stuart Feldman created `make` in 1976 to run software builds through a DAG (a dependency graph without loops). Instead of a flat prompt list, the agent runs 14 workflow targets in `.workflow/state/Makefile`. Make enforces prerequisites and auto-renders `.workflow/state/99_next_action.md` at every phase.

### Solution 2: Memento State Files

Memento state files store canonical JSON records (`active_target.json`, `approvals.json`, `10_ticket.json`, and stage report JSON files) alongside rendered markdown views inside `<workspace>/.workflow/state/`. Because each repository keeps its own `.workflow/state/` directory, sessions in separate terminal windows or projects never overwrite one another. If chat history resets or compresses, the agent calls `workflow_get_state` for compact JSON state and resumes in seconds.

### Solution 3: Human Pause Gates

The agent never commits, pushes, or merges code on its own. At six checkpoints (Targets 20, 42, 45, 50, 60, and 75), the agent prints its findings in chat and stops tool calls until you reply.

### Solution 4: Configurable Worker Modes (Supervisor or Subagent)

Each workflow worker role (`archaeology-worker`, `tdd-worker`, `adversarial-critic`, `triage-worker`) runs in `"supervisor"` or `"subagent"` mode via `"workers"` in `.workflow/config.json`. Routine phases default to `"supervisor"` so your active session keeps its prompt cache warm and avoids duplicate file reads. Independent review (`adversarial-critic`) defaults to `"subagent"` so the critic audits the diff in a fresh un-primed context.

## 3. The 14 Workflow Targets

```mermaid
flowchart LR
    T00["T00: Read State"] --> T10["T10: Ticket and Branch"]
    T10 --> T15["T15: Archaeology"]
    T15 --> T20["T20: Plan Gate"]
    T20 --> T30["T30: Red-Green TDD"]
    T30 --> T40["T40: Six Pillars Review"]
    T40 -. "Blockers > 0" .-> T42["T42: Blocker Gate"] -.-> T30
    T40 --> T45["T45: Review Gate"]
    T45 --> T50["T50: Commit Gate"]
    T50 --> T60["T60: Push Gate"]
    T50 -. "Pure Git (No Remote)" .-> T70
    T60 -. "Rebase Conflict" .-> T40
    T60 --> T70["T70: CI and Bots"]
    T70 --> T75["T75: Landing Gate"]
    T75 --> T80["T80: Merge and Cleanup"]
    T80 --> T90["T90: Finish and History"]
```

## 4. How to Talk to Your Agent

Start a task or query status with direct chat prompts:

- Start from requirements: `"Add CSV export to /api/reports using the makefile workflow."`
- Start from an issue: `"Resolve GitHub issue #123."`
- View progress: `"Show the active target and readerboard."`
- View backlog: `"List the top open issues by priority."`
- Cancel an active or parked ticket: `"Cancel this ticket because it became an Epic."` After explicit human approval (`SCAR-PROC-0102`), the agent runs `make -f .workflow/state/Makefile cancel REASON="<reason>"`. That cleans state artifacts, releases locks, resets the terminal title, preserves dirty Git work, and leaves `CHANGELOG.md` and `.workflow/history.*` untouched.

When the agent stops at a human pause gate, reply in chat to continue. After you reply, the agent runs `make -f .workflow/state/Makefile <target> APPROVED=1` or calls `workflow_advance_target` with the matching boolean `evidence` key (`BLOCKERS` and `blockersCount` route `T40` to `T42` or `T45`):

- Plan Gate (`T20 -> T30`, `humanPlanApproved: true`): `"Plan approved. Proceed."`
- Blocker Gate (`T42 -> T30`, `humanBlockerTriageApproved: true`): `"Approved. Fix blockers 1 and 2."`
- Review Gate (`T45 -> T50`, `humanReviewApproved: true`): `"Review approved. Proceed to commit."`
- Commit Gate (`T50 -> T60` or `T50 -> T70` in Pure Git Mode, `humanCommitApproved: true`): `"Approved. Commit the changes."`
- Push Gate (`T60 -> T70`, `humanPushApproved: true`): `"Approved. Push branch and open PR."`
- Landing Gate (`T75 -> T80`, `humanLandingApproved: true`): `"CI is green. Squash and merge."`

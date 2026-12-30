# 01. Intake, Feature Branching, and Readerboard (`Target 00` and `Target 10`)

This manual covers state restoration, ticket intake, Git branch setup, and live readerboard updates.

## 1. Target 00: Read State (`read-init-d`)

At the start of every turn, inspect `<workspace>/.workflow/state/`:

1. If `.workflow/state/` does not exist, start at Target 10.
2. If `.workflow/state/` exists, call MCP `workflow_get_state` first to restore compact structured JSON state (`status`, `active`, `ticket`, `approvals`, `reports`, `parking`, `mainSync`, and `stateFiles`). Read `20_plan.md` or rendered `.md` views only when full narrative context is needed.
3. Restore the active ticket ID, branch name, approval status, and active target from the JSON state.
4. If `.workflow/state/70_parking_state.json` marks the session `PARKED` at Target 70, run `make -f .workflow/state/Makefile resume-parked` to check the PR once. If ready, Makeflow clears parking and advances directly to Target 75 (`ready-to-land`) for human landing approval (`SCAR-PROC-0102`).
5. If `.workflow/state/active_target.json` records `status: "CANCELED"` from `make -f .workflow/state/Makefile cancel`, treat the workspace as idle and ready for Target 10 intake.
6. If an active ticket is restored, update the terminal tab title to `{dir_name}/: {ticket_number} {issue_tag}`.
7. If the user only asks for status, print the readerboard in chat and stop.

## 2. Target 10: Ticket Intake and Git Branching

### Mode A: Active Ticket Provided

When the user provides a task description, issue number, or issue URL, run these steps:

1. Extract the ticket ID and scope from the request. When an issue number or URL is provided, fetch the full discussion thread with `gh issue view <number> --comments` (or API equivalent). Consolidate latest course corrections, design decisions, and scope changes into the ticket description (`SCAR-PROC-0107`).
2. Make sure that `git status --short` is clean on the current branch. If uncommitted edits exist, stop and ask the user how to handle them.
3. Switch to the default branch (`main` or `master`) and pull the latest commits:
   ```bash
   git checkout main && git pull --ff-only
   ```
4. Synthesize `.workflow/state/Makefile` and configure `.git/info/exclude` for `.workflow/state/` and `.workflow/archive/`:
   ```bash
   python3 <plugin_root>/scripts/workflow_gates.py --repo-root . init-makefile
   ```
5. Check `.workflow/state/` for leftover `10_`..`80_` cards or `approved_tree.txt` before starting intake. If stale files exist, unlink them or archive them to `.workflow/archive/<old-id>/` per `state.completedCardAction`.
6. Run `make -f .workflow/state/Makefile check-intake TICKET=<ticket-id>` to verify a clean tree and check blockers. This command acquires the ticket lock (`SCAR-SYS-0008`) and saves `.workflow/state/10_ticket.json`. If another workspace holds the ticket, stop intake immediately.
7. Create and switch to a feature branch that matches standard Git naming rules:
   - GitHub Bug (`#<number>` or `GH-<number>`): `fix/<number>-<slug>`, for example `fix/42-login-redirect`. Ticket ID is `GH-<number>`.
   - GitHub Feature (`#<number>` or `GH-<number>`): `feat/<number>-<slug>`, for example `feat/101-csv-export`. Ticket ID is `GH-<number>`.
   - General GitHub Issue (`#<number>` or `GH-<number>`): `ticket/<number>-<slug>`, for example `ticket/55-upgrade-deps`. Ticket ID is `GH-<number>`.
   - GitLab Issue (`GL-<iid>`): `feat/gl-<iid>-<slug>` or `fix/gl-<iid>-<slug>`, for example `feat/gl-42-cache`. Bare `feat/<iid>-<slug>` also resolves to `GL-<iid>` when GitLab is active.
   - OpenProject Work Package (`OP-<N>`): `feat/op-<N>-<slug>` or `fix/op-<N>-<slug>`, for example `feat/op-42-sync`. Ticket ID is `OP-<N>`.
   - Ad-hoc Chat Task / Pure Git Session (no external tracker): Allocate the next ID with `python3 scripts/local_tickets.py next-id`. Use `feat/local-<N>-<slug>` or `fix/local-<N>-<slug>`. Ticket ID is `LOCAL-<N>`. Never use bare integers for local branches.
8. Format `<slug>` with lowercase letters, digits, and single hyphens (`[a-z0-9-]`), up to 40 characters.
9. Verify structured ticket metadata exists in `<workspace>/.workflow/state/10_ticket.json`. Optionally write consolidated discussion notes to `<workspace>/.workflow/state/10_ticket.md`.
10. Run `make -f .workflow/state/Makefile ticket-assigned` to record Target 10, auto-render `.workflow/state/99_next_action.md`, and refresh the terminal title automatically.
11. Run `make -f .workflow/state/Makefile archaeology-verified` to advance to Target 15.

### Multi-Workspace Mutual Exclusion (`SCAR-SYS-0008`)

A mutual exclusion lock prevents two workspaces from using one ticket.

Before you create a branch, acquire the ticket lock:

1. If you start intake, verify that no other workspace holds the ticket.
2. Compute the repository hash from the first Git commit.
3. Create the atomic lock directory at `~/.workflow/locks/<repo-hash>-<ticket>.lock`.
4. If the directory exists, read the recorded process ID and workspace path.
5. If the recorded workspace matches the current workspace, grant reentrant access.
6. If the session is active in another workspace, stop intake and report the collision.
7. If the session in the other workspace is dead or complete, purge the stale lock.
8. Record repository path, branch name, and process ID in `session.json`.
9. Register the lock with SignalTrap to clean it upon abnormal termination.
10. At Target 80 and Target 90, run `make -f .workflow/state/Makefile release-intake`.

### Same-Machine Locks vs. Multi-Machine Bare-Repo Claims

1. On one machine, `WorkspaceMutex` prevents multiple clones of the same bare repository from claiming the same ticket via `~/.workflow/locks/<repo-hash>-<ticket>.lock`.
2. Never point `WORKFLOW_LOCK_DIR` inside cloud-synced folders such as OneDrive, Dropbox, or iCloud. Cloud sync breaks atomic directory locks and spreads stale PIDs across hosts.
3. For repo-local overrides (`WORKFLOW_LOCK_DIR=.workflow/locks`), `.workflow/locks/` is ignored in `.gitignore` so lock directories are never committed.
4. Across separate machines sharing a bare `origin` remote, enable `tracker.enableRemoteClaims: true` (or `MAKEFILE_WORKFLOW_TRACKER_ENABLE_REMOTE_CLAIMS=1`).
5. When enabled, Target 10 intake atomically pushes a non-force claim ref (`refs/makeflow/claims/local-<N>`) to `origin` without mutating `HEAD` or the working tree (`SCAR-GIT-0025`).
6. Remote conflict checks and `local_tickets.py list` inspect both live `origin` heads and `refs/makeflow/claims/*` read-only, even when `enableRemoteClaims` is `false`.
7. Running `release-intake` or closing the local ticket deletes `refs/makeflow/claims/local-<N>` on `origin` when `enableRemoteClaims` is enabled.

### Operational Lock Commands

Use these commands to inspect or clear ticket locks:

1. To inspect lock status for a ticket, run:
   ```bash
   python3 scripts/workspace_mutex.py status --ticket <ticket-id>
   ```
2. To release an active lock directly, run:
   ```bash
   python3 scripts/workspace_mutex.py release --ticket <ticket-id>
   ```
3. To release the current ticket lock through make, run:
   ```bash
   make -f .workflow/state/Makefile release-intake TICKET=<ticket-id>
   ```

### Intake Blocker Detection and Operator Interview

During Target 10 intake, Makeflow checks for blocking GitHub, GitLab, OpenProject, and local tickets.
A blocker is an unresolved upstream issue.
For GitHub issues, Makeflow inspects `issueDependenciesSummary` and `blockedBy` nodes through the GitHub GraphQL API.
For GitLab CE issues, Makeflow inspects `/issues/:iid/links` for `is_blocked_by` entries when present. It degrades cleanly on CE instances by checking `Blocked by: #<iid>` description lines and the `blocked` label.
For OpenProject work packages, Makeflow inspects `/api/v3/work_packages/{id}/relations` for upstream `blocks`, `blocked`, `precedes`, and `follows` links where the blocker status has `isClosed` set to `false`.
For local tickets, Makeflow inspects the `blocked_by` list in `.workflow/tickets/<ID>.json`.

If open blockers exist, intake halts with exit code 2 and emits reflex `INTAKE_DEPENDENCY_BLOCKED`.
Before you launch the archaeology worker, interview the human operator with two choices:

1. **Option 1: Stop Work (Default)**
   If you select Option 1, halt intake until engineers resolve the blocking issue.
   Release the ticket lock and wait.

2. **Option 2: Proceed with Archaeology Investigation**
   If you select Option 2, run intake with `ALLOW_BLOCKED=1` in the Makefile.
   Alternatively, pass `--allow-blocked` to `scripts/workflow_gates.py intake`.
   Launch the archaeology worker to evaluate dependency coupling against the blocker.

### Mode B: Open Backlog Discovery

When the user asks what to work on next, run these steps:

1. Query open issues from the tracker with `gh issue list`, `python3 scripts/local_tickets.py list`, or `python3 scripts/tracker.py list`.
2. Exclude issues that already have an active branch, lock, or assignee.
3. Sort open items by priority label (`P0`, `P1`, `P2`, `P3`, then unlabeled).
4. For large backlogs or complex candidates, print the full candidate list in plain chat and stop (`tool_calls: []`).
5. If two or more candidates exist ($N \ge 2$), call `ask_question` so the user can pick one. Print the candidate list and issue links in chat `content` on that `PLANNER_RESPONSE` step (`SCAR-HCI-0008`).

### Local Ticket Store (`.workflow/tickets/`)

In Pure Git mode or offline environments, store open tickets in `.workflow/tickets/LOCAL-<N>.json`.
One JSON file per ticket avoids binary SQLite merge conflicts across work clones.

Use `python3 scripts/local_tickets.py` to manage local tickets:

1. To allocate the next collision-free ID across history, tickets, locks, and branches, run:
   ```bash
   python3 scripts/local_tickets.py next-id
   ```
2. To create a local ticket with priority and upstream blockers, run:
   ```bash
   python3 scripts/local_tickets.py create --title "<title>" --priority P1 --blocked-by LOCAL-1
   ```
3. To list open local tickets sorted by priority (`P0` through `P3`), run:
   ```bash
   python3 scripts/local_tickets.py list
   ```
4. To view or close a local ticket with a resolution summary, run:
   ```bash
   python3 scripts/local_tickets.py view --ticket LOCAL-1
   python3 scripts/local_tickets.py close --ticket LOCAL-1 --comment-file <file>
   python3 scripts/local_tickets.py close --ticket LOCAL-1 --comment "<summary>"
   ```

### Multi-Clone Pure Git Best Practices

When multiple clones share a bare Git remote, follow four habits:

1. Commit and push new `.workflow/tickets/LOCAL-<N>.json` files on `main` so other clones see the backlog.
2. Run `git pull --ff-only && git fetch --prune` on `main` before backlog discovery to keep ticket files and local refs current.
3. Use `local_tickets.py next-id` and `list` to query live `origin` heads and `refs/makeflow/claims/*`. Both commands fall back silently to local state when offline.
4. Push `main` after Target 80 squash-merge and Target 90 closeout so closed ticket files and `.workflow/history.json` reach every clone.

## 3. Live Readerboard (`99_next_action.md`)

Running `make -f .workflow/state/Makefile <target>` auto-renders `<workspace>/.workflow/state/99_next_action.md` and updates `.workflow/state/active_target.json` via `lib/gates/state_machine.py`. Do not hand-edit `99_next_action.md`. Active targets never write uppercase `COMPLETE` until `make -f .workflow/state/Makefile finish` runs.

```markdown
# 99_next_action: Live Memento Readerboard

- Ticket: [<ID>: <Title>](<URL>) (In Progress)
- Branch: `feat/<ID>-<slug>`
- Active Target: Target 15 (`archaeology-verified`)
- Last Completed Step: Target 10 (`ticket-assigned`)
- Next Action: Fork archaeology-worker to scan subprojects and tests

## Milestone Progress
- [x] T00: read-init-d
- [x] T10: ticket-assigned
- [>] T15: archaeology-verified
- [ ] T20: approved-plan (Human Pause Gate)
- [ ] T30: implementation-diff (Red-Green TDD)
- [ ] T40: adversarial-review (Six Pillars)
- [ ] T45: approved-review (Human Pause Gate)
- [ ] T50: commit (Human Pause Gate)
- [ ] T60: push (Human Pause Gate)
- [ ] T70: bot-quiescence (180s CI poll)
- [ ] T75: ready-to-land (Human Pause Gate)
- [ ] T80: land (Merge and Cleanup)
- [ ] T90: finish (History Ledger)
```

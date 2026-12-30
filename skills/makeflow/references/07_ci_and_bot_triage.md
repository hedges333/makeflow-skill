# 07. CI Quiescence, Bot Review Triage, and Landing (`Target 70`, `75`, and `80`)

This manual covers remote CI checks, review bot triage, the human landing gate, and branch cleanup.

---

## 1. Target 70: CI and Review Bot Quiescence

After opening a pull request, do not merge right away. Wait for remote continuous integration (CI) workflows and review bots to finish.

### 1.1 Worker Mode Dispatch and Asynchronous Background Watching (`SCAR-PROC-0095`, `SCAR-PROC-0053`, `SCAR-TOOL-0024`)

Check `workers["triage-worker"].mode` (default `"supervisor"`):

- When `"supervisor"`, launch `python3 <plugin_root>/scripts/wait_ci.py --pr <PR> --repo-root . --expected-branch <branch> --max-wait-seconds 900` once via `run_command`. Pass `WaitMsBeforeAsync: 500` and `NotificationTimeoutSeconds: 900`, then stop calling tools (`tool_calls: []`). The watcher wraps `lib/ci_polling.py:poll_ci_status()` with `SignalTrap` and honors `.workflow/config.json` defaults (`ci.pollIntervalSeconds`, `ci.quiescenceSeconds`, and peer-review settings). It exits on CI settle, failure, branch mismatch, or timeout. On wakeup, read stdout JSON (or `--output-json`) and advance to Target 75 or triage failures in 2 LLM turns. Never run repeated `schedule(DurationSeconds=...)` or shell `sleep` loops. Keep single-probe `workflow_poll_ci(maxWaitSeconds=1)` for `resume-parked`, one-shot checks, and fallback runtimes without background shell tasks.
- When `"subagent"`, delegate to an isolated child worker:

1. **Never Sleep-Poll in the Supervisor**:
   Do not run blocking `time.sleep()` loops or long-running MCP tool calls directly in the supervisor context. Hanging RPC sockets block conversation turns and risk client timeouts.
2. **Fork `triage-worker`**:
   Launch `triage-worker` via `invoke_subagent` with `Model` set to `workers["triage-worker"].model` (default `"inherit"`).
3. **Immediate Supervisory Halt**:
   Stop tool calls (`tool_calls: []`) immediately after launching the subagent.
4. **Isolated Monitoring**:
   `triage-worker` monitors CI completion and review bot comments in its isolated worker session using `workflow_poll_ci` or `gh pr view`.
5. **Reactive Wakeup**:
   When CI is green and quiescence is satisfied (or if bot comments need triage), `triage-worker` classifies findings and notifies the supervisor via `send_message`. The platform delivers a reactive wakeup to resume the supervisor turn cleanly.
6. **Card Persistence (`SCAR-PROC-0162`)**:
   Submit structured JSON via MCP `workflow_submit_report` (`reportType: "bot_triage"`) in both supervisor mode and subagent mode. The server writes `.workflow/state/70_bot_triage.json` and renders `.workflow/state/70_bot_triage.md` atomically. Verify with `make -f .workflow/state/Makefile check-report REPORT_TYPE=bot_triage`. Transition `T70 -> T75` (`ready-to-land`) strictly requires valid canonical `70_bot_triage.json` declaring `ready_to_land: true` with zero Markdown-only fallback.

### 1.1.1 Canonical Target 70 Bot Triage Report Schema (`70_bot_triage.json`, `SCAR-PROC-0162`)

Submit all seven fields via `workflow_submit_report(reportType="bot_triage", payload=...)`:

| Field | Type and Adequacy Rule | Purpose |
| :--- | :--- | :--- |
| `hosting_mode` | `"GITHUB"`, `"GITLAB"`, `"PURE_GIT"`, or registered forge | Active repository hosting mode (`SCAR-GIT-0030`). |
| `pr_number` | Positive integer (`>= 1`) or `null` | Pull request number in GitHub mode, or `null` in Pure Git Mode. |
| `ci_status` | `"PASSING"`, `"FAILING"`, or `"PENDING"` | Latest CI check status. |
| `quiescence_satisfied` | Boolean | `true` only after the configured quiescence window finishes cleanly. |
| `checks` | List of `{name, status, details}` (`>= 1` required when `ready_to_land` is `true`) | Executed remote CI checks or local `make all` verification checks. |
| `findings` | List of `{source, location, summary, action, rationale, resolved, missed_by_local_critic?}` | Triaged review comments (`action` in `Accept`, `Defend`, `Defer`, `Acknowledge`). Optional `missed_by_local_critic` records why Target 40 missed an accepted defect. |
| `ready_to_land` | Boolean (`true` requires `PASSING`, `quiescence_satisfied: true`, `>= 1` check, and zero unresolved `Accept` findings) | Gate predicate enforced strictly by `T70 -> T75` (`ready-to-land`). |
| `reviewed_comment_ids` | Optional list of non-empty strings | Deduplicated comment, review, and thread IDs triaged at Target 70 and checked by Target 80 `land` for late-arriving PR comments. |
| `session_status` | Optional string (`READY_TO_LAND`, `PARKED`, `REMEDIATION_REQUIRED`, `PR_MERGED`, or `PR_CLOSED`) | Explicit Target 70 outcome token (`READY_TO_LAND` requires `ready_to_land: true`; non-ready tokens require `ready_to_land: false`). |
| `summary` | Optional non-empty string | Concise one-line status or parking summary rendered in `70_bot_triage.md`. |
| `parking` | Optional object | Structured parking metadata (`status_label`, `pr_url`, `head_branch`, `reason`, `raw_ci_status`, `approvals_count`, `required_approvals`) recorded by `park-session` and `resume-parked`. |

Run `make -f .workflow/state/Makefile check-report REPORT_TYPE=bot_triage` to confirm exit code `0` before entering Target 75.

### 1.2 Single-Agent CLI Fallback & Single-Probe Inspection

In single-agent environments without subagent tools (such as basic command-line interfaces):
1. **Single-Probe Non-Blocking Query**:
   Call `workflow_poll_ci` with `maxWaitSeconds: 1` to query current CI status instantly without sleeping. The response includes `pollIntervalSeconds`, `quiescenceSeconds`, and (when pending) `quiescenceRemainingSeconds` and `recommendedNextPollSeconds`.
2. **Timer-Based Wakeup**:
   If CI or quiescence is pending, call `schedule(DurationSeconds=...)` with `recommendedNextPollSeconds` from `workflow_poll_ci`. Use `ci.pollIntervalSeconds` when that field is omitted. Never pick an arbitrary delay or run shell sleep loops. When `SCAR-TOOL-0024` is active, include `MAKEFLOW_TIMER_REASON` in `Prompt` or configure `guards.schedulePollMode` for fallback timers.

### 1.3 Review Bot Triage Actions

When review bots (such as Copilot, Gemini Code Assist, CodeRabbit, or SonarCloud) post comments or CI checks fail, `triage-worker` queries `workflow_query_scars` (`workflowPhase: "Target 70: ci-triage"`) for matching diagnostic codes and classifies each finding into one of four actions:
- **`Accept`**: Real defect or security vulnerability that requires a code fix.
- **`Defend`**: Incorrect bot claim, paired with a clear technical rebuttal.
- **`Defer`**: Valid suggestion outside active ticket scope, logged for a future ticket.
- **`Acknowledge`**: Informational note that requires zero code changes.

### 1.4 Fixing Accepted Findings

If any accepted finding requires code modifications:
1. Run `make -f .workflow/state/Makefile implementation-diff FROM=T70`, write a failing reproduction test, and implement the fix.
2. Run Target 40 adversarial review and secure Target 45 approval.
3. Run Target 50 commit and Target 60 push.
4. Re-enter Target 70 and dispatch `triage-worker` for a fresh quiescence cycle.
5. When CI is green and zero open comments remain, run `make -f .workflow/state/Makefile ready-to-land`.

### 1.5 Multi-Contributor PR-Branch Firewalling, Peer Reviews, and Session Parking

Makeflow preserves zero-wait sole-developer behavior by default while supporting growing teams through opt-in `ci.*` configuration keys.

#### Always-On PR-Branch Firewalling
1. `workflow_poll_ci` queries a single pull request and its HEAD commit (`commits(last: 1)`) using `gh api graphql`.
2. This PR scope firewalls `CheckRun`, legacy `StatusContext`, comments, reviews, and threads inside the active branch (`SCAR-PROC-0107`).
3. If PR `headRefName` does not match `expectedBranch` (or the local non-default Git branch), polling returns `ciStatus: "ERROR"` and `branchMismatch: true`.

#### Sole Developer Default vs Team Opt-In
1. When `ci.enablePeerReviews` is `false` (default), Target 70 checks CI, bot comments, and non-author human comments per `ci.humanCommentPolicy`.
   Valid policy values are `"triage"` (default), `"advisory"`, and `"ignore"`.
   Under `"triage"`, human conversation comments, non-empty review bodies (including `APPROVED` reviews with notes), and unresolved threads surface in `humanComments`.
   The agent triages them in `70_bot_triage.json` (`reviewed_comment_ids`), and Post-Commit Autopilot disarms.
   Sole developers never block or park on missing `+1` approvals, empty-body approvals, self-comments, or CODEOWNERS.
2. When `ci.enablePeerReviews` is `true`, Target 70 enforces GitHub branch protection rules (`requiredApprovingReviewCount`, `dismissesStaleReviews`, `requiresCodeOwnerReviews`). It also enforces `ci.minApprovals`, `ci.requireCodeOwnerReviews`, `CHANGES_REQUESTED`, and unresolved review threads.
3. If a non-admin token receives HTTP `403` or `404` from REST branch protection fallback, Makeflow degrades cleanly to `reviewDecision`, `mergeStateStatus`, `reviewRequests`, and local config floors.
4. If `CHANGES_REQUESTED`, CI `FAILURE`, or `CONFLICTING` occurs, Target 70 classifies `sessionStatus: "REMEDIATION_REQUIRED"` and routes back to Target 30 (`T70 -> T30`).

#### Session Parking and Resumption
1. When `ci.enableSessionParking` is `true`, Target 70 recommends `PARKED` for waiting pull requests.
2. Run `make -f .workflow/state/Makefile park-session PR=<num> BRANCH=<branch> REASON="<reason>"` to park the session.
3. The gate writes `70_parking_state.json`, submits canonical `70_bot_triage.json` (`ready_to_land: false`, `session_status: "PARKED"`), and prints a Parking Receipt.
4. Stop tool calls after printing the Parking Receipt.
5. On demand at Target 00, run `make -f .workflow/state/Makefile resume-parked` to probe the pull request once (`max_wait_sec=1`):
   - If ready, Makeflow clears parking and submits canonical `70_bot_triage.json` (`ready_to_land: true`, `session_status: "READY_TO_LAND"`). It then advances `T70 -> T75` for human landing approval (`SCAR-PROC-0102`).
   - If remediation is required, or if the pull request is merged or closed, Makeflow clears parking. It persists canonical `70_bot_triage.json` (`ready_to_land: false`) and prints recovery steps.
   - If still waiting, Makeflow refreshes `70_parking_state.json`, `70_bot_triage.json`, `70_bot_triage.md`, and `99_next_action.md`. It then prints an updated Parking Receipt.
6. For optional cron polling, set `ci.parkingCronExpression` (for example `"*/30 * * * *"`) and call `schedule(CronExpression=...)`. If repeated timer conflicts occur, yield immediately (`SCAR-PROC-0138`) and use Target 00 resumption.

---

## 2. Target 75: Ready to Land Gate

Target 75 is a mandatory human pause gate unless verified Target 50 Post-Commit Autopilot is armed in `.workflow/state/approvals.json`.
Under Post-Commit Autopilot, Target 70 disarms autopilot immediately if any CI check fails or `workflow_poll_ci` reports an error.
Target 70 also disarms on `REMEDIATION_REQUIRED`, `CHANGES_REQUESTED`, unreviewed human PR comments under `ci.humanCommentPolicy: "triage"`, or any unresolved non-`Acknowledge` finding.
Any `Accept` finding disarms autopilot fail-closed unless five checks pass.
Those checks require `resolved: true`, `ci_status: "PASSING"`, `quiescence_satisfied: true`, `ready_to_land: true`, and `t70RemediationBounces >= 1` in `active_target.json`.
Round 1 `Accept` findings always disarm autopilot.
Autopilot stays armed for resolved prior-round `Accept` findings after green CI and preserves Target 90 regret mining.
When CI passes with zero blocking findings and `70_bot_triage.json` declares `ready_to_land: true`, autopilot advances `T70 -> T75 -> T80` and merges cleanly.

1. In GitHub mode, verify that `gh pr view` reports `mergeable: "MERGEABLE"` and `mergeStateStatus: "CLEAN"`. In GitLab mode, verify that `detailed_merge_status` reports `mergeable`, pipelines pass, and blocking discussions are resolved. In Pure Git Mode (`SCAR-GIT-0030`), verify that local test suites pass with `make all`.
2. Print the CI summary (or local test sweep in Pure Git Mode) and resolved bot comment count in chat. Also list triaged human PR comments with author, association, and disposition (`Defer` to an issue or `Acknowledge`).
3. Print the 7-criteria review policy table:
   - Security impact.
   - Breaking API changes.
   - Database schema changes.
   - Performance impact.
   - Documentation updates.
   - Dependency changes.
   - Test coverage.
4. Stop tool calls (`tool_calls: []`) and wait for `human-landing-approval`. After approval, run `make -f .workflow/state/Makefile land APPROVED=1` (or `humanLandingApproved: true`) to enter Target 80. In GitHub mode, `land` runs one GraphQL probe comparing live comments against `reviewed_comment_ids` in `70_bot_triage.json`. Unseen bot comments always halt `land` with `UNSEEN_PR_COMMENTS_BEFORE_MERGE` (`SCAR-PROC-0107`) and disarm autopilot. Unseen human comments also halt `land` under `"triage"` and print passive summaries (`SCAR-SEC-0001`). Run `make -f .workflow/state/Makefile land APPROVED=1` in its own shell call without `&&`.
5. If branch protection forbids direct push, commit ledger and `CHANGELOG.md` updates on the feature branch before requesting landing approval.
6. If the pull request is `BEHIND_CLEAN`, the `ready-to-land` and `land` targets run a trial-merge of `HEAD` and `origin/main` (`SCAR-GIT-0018`). You can also run `make -f .workflow/state/Makefile verify-trial-merge`. The gate prunes stale `.git/worktrees/` entries before checkout, disables host Git hooks with `-c core.hooksPath=/dev/null`, and disables GPG commit signing with `-c commit.gpgsign=false`. It merges in a temporary detached `git worktree` and unlinks configured symlinks before removing the worktree. It seals `.workflow/state/75_trial_merge_receipt.json` for the commit pair and active trial-merge settings. If `origin/main` moves or settings change, the receipt is stale and the gate runs again.
7. The trial-merge needs a regression command. If none is set, the gate stops with `MISSING_REGRESSION_COMMAND`. Repositories with gitignored dependencies can set `testing.trialMergeSymlinkPaths` or `testing.trialMergeSetupCommand` in `.workflow/config.json`. Invalid symlink paths or failing setup commands stop with `TRIAL_MERGE_WORKTREE_ERROR`. Fix `.workflow/config.json` and re-run `verify-trial-merge`. If textual or semantic conflicts occur at Target 70, Target 75, or Target 80 (`SCAR-GIT-0020`, `TRIAL_MERGE_SEMANTIC_CONFLICT`), stop without altering Git state (`SCAR-GIT-0025`) and follow `06_clean_commit_and_pr.md` Section 1. Inspect upstream commits, conflicting hunks, and failing trial-merge output. Classify conflicts as trivial/mechanical or complex/semantic and report trade-offs. For complex conflicts, prompt the operator for a conflict-resolution plan or `20_plan.md` revision before dispatching `tdd-worker`. Request approval for forward `git merge origin/main` (never rebase an open pull request per `SCAR-GIT-0018`). Fix the conflict in Target 30, run `verify-regression`, re-lock `.workflow/state/approved_tree.txt` (`SCAR-GIT-0023`), run `make test-static`, and run Target 40 `adversarial-critic` (`SCAR-PROC-0105`). For `MISSING_REGRESSION_COMMAND`, ask the operator before merging `origin/main` or configuring `testing.regressionCommand`.

---

## 3. Target 80: Merge and Branch Cleanup

After the user approves landing, merge the changes and clean up local Git state:

1. In GitHub mode, squash-merge the pull request and delete the remote branch:
   ```bash
   gh pr merge <PR_NUMBER> --squash --delete-branch
   ```
   Verify that the linked GitHub issue is closed.
2. In GitLab mode, squash-merge the Merge Request and remove the source branch:
   ```bash
   glab mr merge <MR_IID> --squash --remove-source-branch
   ```
   Verify that the linked GitLab issue is closed.
3. In Pure Git Mode (`SCAR-GIT-0030`), switch to `main` and squash-merge the ticket branch:
   ```bash
   git checkout main && git merge --squash <branch>
   git commit -F .workflow/state/50_commit_msg.txt
   ```
3. If an `origin` remote exists, push `main` and pull the updated head:
   ```bash
   git push origin main && git pull --ff-only
   ```
   After Target 90 updates `.workflow/history.json`, `CHANGELOG.md`, and `.workflow/tickets/LOCAL-<N>.json`, push `main` again so other clones see the closed ticket. If zero remotes exist, skip push and pull steps.
4. Verify the squashed commit on `main`. Because `git merge --squash` creates one new commit without merge parents, `git branch -d` fails (`not fully merged`). Request operator confirmation under `SCAR-GIT-0025`, then force-delete the local ticket branch:
   ```bash
   git branch -D <branch>
   ```
5. Release the intake lock by running `make -f .workflow/state/Makefile release-intake` (`SCAR-SYS-0008`). When `tracker.enableRemoteClaims` is `true`, `release-intake` and `scripts/local_tickets.py close` delete the `refs/makeflow/claims/local-<N>` claim ref on `origin`.
6. Run `make -f .workflow/state/Makefile codified-scars-consolidated` to enter Target 90. Run `make -f .workflow/state/Makefile land APPROVED=1`, `gh pr merge`, and `make -f .workflow/state/Makefile codified-scars-consolidated` in separate shell calls without `&&`.

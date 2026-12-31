# 06. Clean Commit and Pull Request Creation (`Target 60`)

This manual covers the pre-push merge check, the human push gate, and pull request creation.

## 1. Pre-Push Merge Check and Workflow-Wide Conflict Protocol (`SCAR-GIT-0020`)

Never push a branch that conflicts with the remote default branch.
Apply the same conflict inspection, complexity analysis, planning prompt, verification, and critic re-audit sequence across `Target 30` through `Target 80`.

1. Run the deterministic upstream sync gate from `.workflow/state/Makefile`:
   ```bash
   make -f .workflow/state/Makefile check-main-sync
   ```
2. This gate fetches `origin/main` and tests a 3-way merge in memory with `git merge-tree`:
   ```bash
   git fetch origin main
   git merge-tree $(git merge-base HEAD origin/main) HEAD origin/main
   ```
3. If `git merge-tree` reports conflict markers at any target, stop tool calls immediately without altering Git state (`SCAR-GIT-0025`).
4. Inspect the upstream commit summary (`git log --oneline --stat HEAD..origin/main`) and the conflicting hunks before dispatching `tdd-worker`.
5. Classify conflict complexity into two tiers:
   - **Trivial / mechanical**: Non-overlapping adjacent edits, additive list entries, or simple formatting overlaps where existing plan assumptions remain intact.
   - **Complex / semantic**: Conflicts across core library logic, state schemas, configuration contracts, scar numbering, or overlapping features from multiple upstream pull requests.
6. Print the conflicting files, affected hunks, complexity tier, and trade-offs in chat. For complex conflicts, ask whether to approve a conflict-resolution plan or revise `.workflow/state/20_plan.md` at Target 20 before dispatching `tdd-worker`. Pause and await explicit operator direction before any rebase or merge action (`SCAR-GIT-0025`).
7. Execute only the operator-approved integration command:
   - At pre-Target-50 targets (`Target 20`, `Target 30`, `Target 40`, `Target 42`, and `Target 45`), handle uncommitted edits with `prepare-sync`. Run `make -f .workflow/state/Makefile prepare-sync` (optionally with `RETURN_TO=T20` or `RETURN_TO=T30`). This saves pending actions to `.workflow/state/pending_review_actions.json` and activates checkpoint sync mode. Stage edits and run an operator-approved `git commit -m "wip(sync): ..."` checkpoint commit. `PreToolUse` prompts `force_ask` and allows `wip(sync):` strictly while sync mode is active. Run operator-approved `git rebase origin/main` and resolve conflicts natively. Finish `git rebase --continue`, then run `make -f .workflow/state/Makefile complete-sync` to return to Target 20 or Target 30.
   - At Target 50 and Target 60 (already committed), run `git rebase origin/main` after explicit operator approval.
   - At open-PR targets (`Target 70`, `Target 75`, and `Target 80`), never rebase an open pull request (`SCAR-GIT-0018`, `SCAR-GIT-0025`). Run `git fetch origin main && git merge origin/main` after explicit operator approval.
8. Target 50 and Target 60 scan `merge-base..HEAD` and block any unamended `wip(sync):` commit (`UNSQUASHED_WIP_SYNC_COMMIT`). Amend a single checkpoint commit with `git commit --amend -F .workflow/state/50_commit_msg.txt` after operator approval. Squash multiple commits with `git reset --soft $(git merge-base HEAD origin/main) && git commit -F .workflow/state/50_commit_msg.txt`.
9. Conflict resolution invalidates the staged Merkle tree (`SCAR-GIT-0023`). After resolving conflicts, run full subproject regression verification:
   ```bash
   make -f .workflow/state/Makefile verify-regression
   ```
10. Re-stage all resolved files and re-lock the approved Merkle tree:
    ```bash
    git add -A && git write-tree > .workflow/state/approved_tree.txt
    ```
11. Run pre-flight static checks (skip when `30_regression_receipt.json` already seals `static_checks_included: true` on the same verified tree hash):
    ```bash
    make test-static
    ```
12. Re-dispatch `adversarial-critic` with explicit manual path `skills/makeflow/references/04_critic_protocol.md` (`SCAR-PROC-0105`) before pushing or landing.
13. At Target 60, run `make -f .workflow/state/Makefile adversarial-review FROM=T60` to advance from `T60` to `T40` and complete the fresh review. At other targets, return to Target 30 (and Target 20 when revising `20_plan.md`) and advance through Target 40 for the fresh critic re-audit.

### 1.1 Early Upstream Sync Across Target Transitions

Both `.workflow/state/Makefile` targets and the `workflow_advance_target` MCP tool check `origin/main` at each target transition:

1. From Target 10 through Target 40, if `origin/main` advances without conflicts, offer an operator-approved `git rebase origin/main` (`SCAR-GIT-0025`).
2. At Target 45 and Target 50, preserve `.workflow/state/approved_tree.txt` (`SCAR-GIT-0023`) when `origin/main` has zero conflicts.
3. If `origin/main` introduces merge conflicts at any transition (`Target 30` through `Target 80`), stop tool calls immediately without altering Git state (`SCAR-GIT-0025`).
4. Follow Steps 4 through 13 in Section 1 consistently at every target. Inspect upstream commits and conflicting hunks, classify trivial/mechanical versus complex/semantic complexity, and report trade-offs. For complex conflicts, prompt for a conflict-resolution plan or Target 20 `20_plan.md` revision. Obtain explicit operator direction and resolve conflicts. Run `verify-regression`, re-lock `.workflow/state/approved_tree.txt` (`SCAR-GIT-0023`), run `make test-static` (skip when `static_checks_included` is `true` on that tree hash), and re-run Target 40 `adversarial-critic` (`SCAR-PROC-0105`).
5. At Target 70, Target 75, and Target 80, never rebase an open pull request (`SCAR-GIT-0018`, `SCAR-GIT-0025`). Use operator-approved forward `git merge origin/main` and run the same inspection, complexity-gating, planning-prompt, `verify-regression`, Merkle tree re-lock, and Target 40 critic re-audit sequence.
6. If the open pull request is `BEHIND_CLEAN`, a clean merge does not prove the combined code works (`SCAR-GIT-0018`). Target 75 and Target 80 run an ephemeral trial-merge. The gate merges `origin/main` into a temporary detached `git worktree` and runs the regression command there. It never changes your branch, workspace, or `approved_tree.txt`. Read the `git log --oneline --stat HEAD..origin/main` summary that the gate prints.
7. If the trial-merge fails with textual or semantic conflicts, follow Steps 4 through 12 in Section 1. Use operator-approved `git merge origin/main` and fix the break at Target 30 (revising `20_plan.md` at Target 20 if complex). Then run `verify-regression`, re-lock `approved_tree.txt`, and return to Target 40 for critic re-audit.

### 1.2 Deterministic Generated-Artifact Conflict Fast Path (`sync.deterministicArtifacts`)

Some repositories commit deterministic generated files (for example `skills/makeflow/data/scars_registry.db`).
Concurrent branches can edit disjoint source files and rebuild the same binary artifact.
Only that declared artifact conflicts against `origin/main`.
Declare those artifacts in `.workflow/config.json` under `sync.deterministicArtifacts` (`path`, optional `rebuildCmd`, and required `verifyCmd`).

1. Upstream sync gates (`check-main-sync`, target transitions, and `verify-trial-merge`) halt without changing Git state (`SCAR-GIT-0025`).
2. When every conflicting path matches a declared artifact, the gate writes `.workflow/state/artifact_sync_state.json`.
3. Get explicit operator approval for `git rebase origin/main` (pre-PR) or `git merge origin/main` (open PRs, `SCAR-GIT-0018`).
4. While Git stops on the artifact-only conflict, run `make -f .workflow/state/Makefile rebuild-artifacts`.
5. Stage the rebuilt artifact and run `git rebase --continue` (or `git merge --continue`).
6. Run `make -f .workflow/state/Makefile relock-artifacts`. It re-locks `approved_tree.txt`, `approvals.json`, and `active_target.json` in place only after four checks pass:
   - Live `git merge-tree` proves only declared deterministic artifacts conflicted.
   - `git diff-tree` proves every non-artifact file blob in the branch diff matches the approved tree.
   - Every affected artifact `verifyCmd` exits 0 without changing workspace files.
   - `verify-regression` passes on the integrated tree.
7. Any non-artifact conflict, blob drift, or failed verifier fails closed. Fall back to the full `SCAR-GIT-0020` and `SCAR-GIT-0023` Target 40 `adversarial-critic` re-audit.

### 1.3 Mechanical Rebase Handling Under Post-Commit Autopilot

When verified human-armed Post-Commit Autopilot is active in `.workflow/state/approvals.json`:

1. Mechanical conflicts cover only `CHANGELOG.md`, `.workflow/history.json`, `.workflow/history.md`, and declared `sync.deterministicArtifacts`.
2. At Target 50 and Target 60, `PreToolUse` allows `git rebase origin/main` and `git rebase --continue` only for strictly mechanical conflicts.
3. After resolving a mechanical conflict, run `verify-regression`, re-lock `.workflow/state/approved_tree.txt`, and run `make -f .workflow/state/Makefile test-static` (skip when `static_checks_included` is `true` on that tree hash). Then run `make -f .workflow/state/Makefile adversarial-review FROM=T60` (or `relock-artifacts` for artifact-only conflicts).
4. Autopilot stays armed across `T60 -> T40`. It continues through `T40 -> T45 -> T50 -> T60` when the critic returns `APPROVED` with `0` blockers.
5. Any complex conflict, regression failure, static failure, or failed `relock-artifacts` disarms autopilot immediately. Open-PR rebase attempts (`SCAR-GIT-0018`) and post-rebase critic blockers (`T40 -> T42`) also disarm and halt for human direction.

## 2. Human Push Approval Gate

Target 60 is a mandatory human pause gate unless verified Target 50 Post-Commit Autopilot is armed in `.workflow/state/approvals.json`.
If zero Git remotes exist in Pure Git Mode (`SCAR-GIT-0030`), skip Target 60 via `T50 -> T70`.
If any Git remote exists, enter Target 60 even when `HOSTING_MODE: PURE_GIT` is active.

1. Run `make -f .workflow/state/Makefile push APPROVED=1` to run `check-main-sync` and render `AWAITING_DECLARATION (human-push-approval)` in `.workflow/state/99_next_action.md`.
2. Print the branch name, remote repository name, and local `HEAD` commit hash in chat.
3. Stop tool calls (`tool_calls: []`) and wait for explicit user approval before running `git push`.

## 3. Push Branch and Open Pull Request

Under armed Post-Commit Autopilot, `make -f .workflow/state/Makefile autopilot-commit-push` already committed, entered `T60`, and pushed with `--no-progress`.
Skip step 1 below and proceed directly to PR creation and `bot-quiescence APPROVED=1`.

After the user approves the push in standard mode, run these steps:

1. Push the feature branch to `origin`:
   ```bash
   git push -u origin <branch-name>
   ```
2. For GitHub mode (`SCAR-GIT-0030`), open a pull request with `gh pr create`. For GitLab mode (`HOSTING_MODE: GITLAB`), open a Merge Request with `glab mr create`. Include the Six Pillars summary in the description:
   - Intent and scope summary.
   - Verification commands and passing test counts.
   - Architecture and API symmetry notes.
   - Blast radius review.
   - Readability notes.
   - Error handling and edge cases covered.
3. If a non-GitHub remote uses Pure Git Mode (`SCAR-GIT-0030`), push the branch and skip `gh pr create` and `glab mr create`. Record `HOSTING_MODE: PURE_GIT` in `.workflow/state/15_archaeology_receipt.md`.
4. Run `make -f .workflow/state/Makefile bot-quiescence APPROVED=1` (or `humanPushApproved: true`) to advance to Target 70. Run `git push`, `gh pr create`, and `make -f .workflow/state/Makefile bot-quiescence APPROVED=1` in separate shell calls without `&&`.

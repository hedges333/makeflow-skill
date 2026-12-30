# 05. Pre-Commit Hygiene and Git Commit Protocol (`Target 50`)

This manual covers pre-commit formatting, full test sweeps, tree drift checks, and atomic Git commits.

## 1. Pre-Commit Verification Steps

Run these five checks under `set -euo pipefail` before you propose a commit:

1. Format check: Run the project formatter in check mode, for example `prettier --check .`, `ruff format --check .`, `cargo fmt -- --check`, or `gofmt -l .`.
2. Static analysis: Run the project linter with warnings treated as errors, such as `eslint .`, `ruff check .`, `cargo clippy -- -D warnings`, or `golangci-lint run`. Run `make -f .workflow/state/Makefile test-static` (`ast-lint` and offline `semgrep-check`). Skip it when `30_regression_receipt.json` verifies on the live tree with `static_checks_included: true`.
3. Documentation tree check (`SCAR-PROC-0159`): Run the project documentation tree build or check command when configured. Examples include `make docs-check`, `sphinx-build -W`, or `mkdocs build --strict`.
4. Regression receipt reuse and full test sweep: Run `make -f .workflow/state/Makefile check-regression` to verify `.workflow/state/30_regression_receipt.json` matches `approved_tree.txt` and live `git write-tree`. Skip re-running full tests when the receipt matches the unchanged tree. Re-run full tests only when the receipt is missing, stale, or omits sibling subprojects.
5. Two-layer tree drift check: Make sure that no unreviewed edits entered the workspace after Target 40:
   ```bash
   git diff --quiet
   test -z "$(git ls-files --others --exclude-standard)"
   test "$(git write-tree)" = "$(cat .workflow/state/approved_tree.txt)"
   ```
6. Working-tree stash hygiene (`SCAR-GIT-0031`): Never run `git stash`, `git stash push`, `git stash save`, or `--autostash` to clear dirty state. Keep edits on the active feature branch, use an ephemeral `git worktree` for isolated checks, or ask the operator. Read-only `git stash list` and `git stash show` remain allowed.

## 2. Commit Message Format

Write an atomic commit message to `.workflow/state/50_commit_msg.txt` using Conventional Commits (v1.0.0).

Conventional Commits defines structured commit titles. Use one of the 11 canonical types:
- `feat`: A new feature for the user
- `fix`: A bug fix for the user
- `docs`: Documentation changes only
- `style`: Formatting changes that do not alter code logic
- `refactor`: Code changes that neither fix a bug nor add a feature
- `perf`: Performance improvements
- `test`: Adding or correcting tests
- `build`: Changes to build systems or external dependencies
- `ci`: Changes to CI configuration files and scripts
- `chore`: Maintenance tasks and tool changes
- `revert`: Reverting a previous commit

Subject line rules:
- Format: `<type>(<scope>): <description>` or `<type>: <description>`.
- Use lowercase for type names.
- For breaking changes, add an exclamation mark `!` before the colon.
- Do not put a trailing period at the end of the description.

### 2.1 Mode A: Tracked Remote Issue (GitHub / GitLab)

```text
<type>(<scope>): <short summary> (closes #<ISSUE_ID>)

<plain English explanation of what changed and why>

Files changed:
- <path>:
  <1-line description of changes to the file>
  <1-line description of how it related to the current request>

Issue: #<ISSUE_ID>
Reviewed-by: adversarial-critic
```

On GitHub and GitLab, `closes #<ISSUE_ID>` links the pull request and closes the issue automatically upon merge.
Do not use `Ticket: GH-<N>` or `Ticket: LOCAL-<N>` on remote issues.

### 2.2 Mode B: Local Session Task (Pure Git Mode / Ad-Hoc Task)

```text
<type>(<scope>): <short summary>

<plain English explanation of what changed and why>

Files changed:
- <path>:
  <1-line description of changes to the file>
  <1-line description of how it related to the current request>

Ticket: LOCAL-<N>
Reviewed-by: adversarial-critic
```

> [!WARNING]
> Never use `closes #<N>`, `Closes #<N>`, `fixes #<N>`, or bare `#<N>` on local session or decoupled external tracker commits. Remote git hosting services treat bare `#<N>` as an issue reference. Pushing a commit with `closes #<N>` triggers webhooks that close unrelated remote issues. Use `Ticket: LOCAL-<N>` for local tasks and `Ticket: OP-<N>` for OpenProject work packages. Close OpenProject work packages explicitly at Target 80 or Target 90 with `python3 scripts/tracker.py close --ticket OP-<N> --comment "<summary>"`.

### 2.3 Two-Line Changed Files Structure

If a commit message includes a `Files changed:` block, format every file entry with two indented lines:
- Line 1: Write a one-line description of changes to the file.
- Line 2: Write a one-line description of how the changes relate to the request.

Indent both lines under the file bullet. Do not use one line only. Do not add extra lines.

### 2.4 Helper Script

Use `scripts/commit_msg.py` to format and validate commit messages:

1. Validate a message file:
   ```bash
   python3 scripts/commit_msg.py validate --file .workflow/state/50_commit_msg.txt
   ```
2. Format a message file:
   ```bash
   python3 scripts/commit_msg.py format \
     --type feat \
     --scope gates \
     --desc "add commit helper script" \
     --issue 112 \
     --file-change scripts/commit_msg.py "Add helper script." "Fulfills ticket requirement." \
     --out .workflow/state/50_commit_msg.txt
   ```

## 3. Human Commit Approval Gate and Runtime Enforcement

Target 50 is a mandatory human pause gate.

1. Run `make -f .workflow/state/Makefile commit APPROVED=1` to verify `check-approved-tree`, `check-commit-msg`, and `check-regression`. It renders `AWAITING_DECLARATION (human-commit-approval)` in `.workflow/state/99_next_action.md`.
2. Print `git status --short`, diff stat, a `file://` link to `.workflow/state/50_commit_msg.txt`, and its full text in chat `content` (`SCAR-HCI-0008`).
3. Call `ask_question` (or OpenCode `question`) in that step with three options:
   - Option 1: Commit and continue with standard pause gates (`T60` / `T75`, without autopilot).
   - Option 2: Commit and continue with Post-Commit Autopilot (`T50 -> T90`).
   - Option 3: Pause in chat first (to run `/compact` or switch `/model`).
   On agents without `ask_question`, stop (`tool_calls: []`) and wait in chat.
4. Check the operator's decision before running `git commit`:
   - If the operator chooses Option 3 (pause in chat), leave Git state unchanged, keep autopilot disarmed, and stop (`tool_calls: []`). Print the exact continuation phrase `"Commit approved with autopilot to make finish"` in chat. Also print `"Commit approved"` for standard pause gates without autopilot.
   - If the operator declines, cancels, or requests edits, do not commit. Revise `.workflow/state/50_commit_msg.txt` and re-verify.
   - If the operator chooses Post-Commit Autopilot, run `make -f .workflow/state/Makefile arm-autopilot` first in its own shell call before `git commit`.
   - If the operator chooses Option 1 via `ask_question` and Target 45 review approval matches, `PreToolUse` allows `git commit` directly. Target 60 and Target 75 pause gates remain active.
   - Run the staged commit in its own shell call:
     ```bash
     git commit -F .workflow/state/50_commit_msg.txt
     ```
5. The `PreToolUse` hook validates every active Target 50 `git commit` command before execution.
   - Inline `-m` / `--message` values (joined with blank lines) and `-F <file>` / `--file=<file>` contents must pass Conventional Commits 1.0.0 and trailer rules.
   - The hook denies stdin commits (`-F -`, `--file=-`), missing files, mixed `-m` and `-F` flags, and bare commits with `SCAR-GIT-0020`.
   - The hook denies alternate message flags (`-C`, `-c`, `--reuse-message`, `--reedit-message`, `--fixup`, `--squash`, `-t`, `--template`) and `--edit` / `-e` overrides.
   - `git commit --amend --no-edit` validates the current `HEAD` message fail-closed in the target repository directory.
   - Target 90 history commits, Target 80 landing commits, and inactive non-Makeflow workspaces stay unaffected.
   - `SCAR-PROC-0102` pause-gate bundling and same-turn checks always run before commit message validation.
6. Run the standalone post-commit gate to verify the committed `HEAD` message and tree lock:
   ```bash
   make -f .workflow/state/Makefile check-post-commit
   ```
   This gate checks three invariants:
   - `git log -1 --pretty=%B HEAD` passes Conventional Commits 1.0.0 and trailer validation (`SCAR-GIT-0020`).
   - The normalized `HEAD` message matches normalized `.workflow/state/50_commit_msg.txt` (`SCAR-GIT-0020`).
   - `git rev-parse HEAD^{tree}` equals `.workflow/state/approved_tree.txt` (`SCAR-GIT-0023`, `SCAR-GIT-0025`).
   - Zero temporary `wip(sync):` checkpoint commits remain in `merge-base..HEAD` (`UNSQUASHED_WIP_SYNC_COMMIT`). If `prepare-sync` and `complete-sync` created one checkpoint commit, amend it with `git commit --amend -F .workflow/state/50_commit_msg.txt`. If multiple commits exist, run `git reset --soft $(git merge-base HEAD origin/main) && git commit -F .workflow/state/50_commit_msg.txt` after operator approval.
7. If a Git remote exists, run `make -f .workflow/state/Makefile push APPROVED=1` (or set `humanCommitApproved: true`). If zero remotes exist in Pure Git Mode (`SCAR-GIT-0030`), run `make -f .workflow/state/Makefile bot-quiescence APPROVED=1`. Both Target 50 exit transitions (`T50 -> T60` and `T50 -> T70`) run post-commit `HEAD` revalidation automatically before advancing. Run `git commit` and `make -f .workflow/state/Makefile push APPROVED=1` in separate shell calls without `&&`.
8. If upstream `origin/main` introduces merge conflicts at Target 50 (`SCAR-GIT-0020`), stop without altering Git state (`SCAR-GIT-0025`) and follow `06_clean_commit_and_pr.md` Section 1. Inspect the upstream commit summary and conflicting hunks, then classify trivial/mechanical versus complex/semantic complexity. For complex conflicts, prompt the operator for a conflict-resolution plan or `20_plan.md` revision before dispatching `tdd-worker`. After operator-approved resolution, run `verify-regression`, re-lock `.workflow/state/approved_tree.txt` (`SCAR-GIT-0023`), run `make test-static` (skip when `30_regression_receipt.json` seals `static_checks_included: true` on that tree hash), and run Target 40 `adversarial-critic` (`SCAR-PROC-0105`).

## 4. Per-Ticket Post-Commit Autopilot (`T50 -> T90`)

Operators authorize Post-Commit Autopilot at Target 50 via `ask_question` or chat reply (such as `"Commit approved with autopilot to make finish"`).

1. Autopilot applies strictly to one ticket and never enables globally.
2. Run `make -f .workflow/state/Makefile arm-autopilot` in its own shell call immediately after human Target 50 autopilot approval and before `git commit -F .workflow/state/50_commit_msg.txt`. This is the single canonical way to arm Post-Commit Autopilot so `PreToolUse` allows `git commit` without a `force_ask` prompt.
3. `PreToolUse` and `scripts/workflow_gates.py` verify the completed Target 50 `ask_question` answer or Target 50 human `USER_INPUT` turn (`SCAR-PROC-0102`). Self-arming attempts fail closed.
4. Armed autopilot automates `T50` commit, `T60` push, PR creation, and `T70 -> T80` landing. It resolves mechanical `git rebase origin/main` conflicts (`CHANGELOG.md`, `.workflow/history.*`, `sync.deterministicArtifacts`). After rebase, it runs `verify-regression`, `make test-static` (skipping redundant static execution when `static_checks_included` is `true` on that tree), and `T60 -> T40` critic re-audit. At Target 90, it runs `scripts/scar_miner.py closeout --autopilot` and `make finish`.
5. Autopilot disarms immediately on complex conflicts, test failures, static failures, or critic blockers. It also disarms on CI failures, actionable bot findings, `CHANGES_REQUESTED`, `PR_CLOSED`, or guard failures. Destructive Git commands stay unconditionally denied (`SCAR-GIT-0025`).
6. Run `make -f .workflow/state/Makefile disarm-autopilot REASON="<reason>"` to disarm manually. Running `make finish` clears `.workflow/state/approvals.json` automatically.

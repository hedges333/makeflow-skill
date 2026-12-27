# Git and Shell Execution Scars

This reference manual documents Git operations and shell execution scars (`SCAR-GIT-*` and `SCAR-SH-*`). These rules protect repository trees, history integrity, and shell command tokenization. For Bash and POSIX Shell detection markers, BATS smoke tests, and project structure rules, read [`polyglot/bash_shell.md`](../polyglot/bash_shell.md).

## Scars in this Category

| ID | Title | Scope |
| :--- | :--- | :--- |
| `SCAR-SH-0001` | Prefer Temporary Script Files Over Complex Shell Quoting | Command Quoting & Script Isolation |
| `SCAR-SH-0003` | Shell Redirection and Comment Stripping | Pre-Tool Guard Parsing |
| `SCAR-SH-0004` | Makefile Double-Dollar Escaping Leaked Into Plain Shell and CI Commands | Makefile & CI Shell Escaping |
| `SCAR-GIT-0017` | Unchecked Direct Push CI Bypass Trap | Push Verification & CI Safety |
| `SCAR-GIT-0020` | Pre-Push Merge Check and Workflow-Wide Conflict Inspection | Branch Conflict Prevention |
| `SCAR-GIT-0022` | Pre-Commit Working Tree Cleanliness Deadlock | Review Gate Staging & Cleanliness |
| `SCAR-GIT-0023` | Native Merkle Tree Lock and TOCTOU Drift Attribution | Tree Hash Verification & Drift Prevention |
| `SCAR-GIT-0024` | Conventional Commits Type-Scope Decoupling | Commit Message Classification |
| `SCAR-GIT-0025` | Destructive Git Command Protection | Working Tree & Branch Safety |
| `SCAR-GIT-0030` | Pure Git Mode and Repository-Scoped Hosting Discovery | Non-GitHub / Offline Workflows |
| `SCAR-GIT-0031` | One-Way Git Stash Valve and Orphaned Stash Cruft | Working Tree & Stash Hygiene |

---

### SCAR-SH-0001: Prefer Temporary Script Files Over Complex Shell Quoting

- **Wound**: An agent runs multiline or complex quoted inline commands (`python3 -c '...'` or `bash -c "..."`). Shell escaping breaks syntax and wastes retry turns.
- **Trap**: Escaping nested quotes inline inside shell command strings, or relying on `chmod +x` executable permissions on `noexec` mounts.
- **Circuit Breaker**: Never run multiline, oversized (`> 240` chars), or fragile-escape inline `-c` or `-e` scripts directly in shell commands. `PreToolUse` enforces this rule via `lib/guards/inline_script_guard.py` (`guards.inlineScriptMode`).
- **Permanent Reflex**: If a script needs complex string escaping, nested quotes, or multiple lines, write it to `<brain>/scratch/` or a temporary directory. Pass the script path directly to the runtime interpreter (`python3 /path/to/script.py`). Explicit interpreter invocation bypasses `noexec` mount restrictions and removes reliance on `chmod +x` executable permissions. Keep inline `-c` and `-e` commands restricted to short, clean one-line probes.
- **Socratic Probe**: Does this inline `-c` or `-e` command have multiple lines, over 240 characters, or fragile quote escapes? Will writing a temporary script file and invoking the runtime interpreter avoid shell syntax errors and `noexec` failures?

### SCAR-SH-0003: Shell Redirection and Comment Stripping

- **Wound**: Complex shell commands containing redirections (`> /dev/null`) or inline comments fail parsing checks or bypass subcommand inspection guards.
- **Trap**: Naively tokenizing raw shell strings without stripping trailing redirections and comments before checking subcommands.
- **Permanent Reflex**: Strip shell redirections and unquoted comments before tokenizing command lines for Git and database safety checks.
- **Socratic Probe**: If you tokenize a raw shell string without stripping inline comments or redirections, could command safety checks be bypassed or fail? Will stripping unquoted comments and redirects reveal the true commands being executed?

### SCAR-SH-0004: Makefile Double-Dollar Escaping Leaked Into Plain Shell and CI Commands

- **Wound**: Copying Makefile double-dollar syntax (`$$PWD` or `$$VAR`) into bash scripts or CI YAML expands `$$` to the shell process ID. Commands then receive broken paths like `12345PWD/.venv/bin/python` and fail immediately.
- **Trap**: Developers switch between Makefile recipes and CI shell steps and reuse `$$VAR` escaping outside Make.
- **Circuit Breaker**: If a bash script or CI run block contains `$$` before a variable name, stop immediately.
- **Permanent Reflex**: Use `$$VAR` strictly inside Makefile recipes where Make unescapes `$$` to `$` before calling the shell. Use single-dollar `"$VAR"` or `"$PWD"` inside standalone bash scripts, CI workflow run blocks, and documentation snippets. Test shell snippets directly in bash before committing.
- **Socratic Probe**: Does any bash script or CI workflow command contain Makefile `$$VAR` escaping that expands `$$` to the shell process ID? If a shell script or CI run block puts `$$` before a variable, will you stop and use `"$VAR"`?

### SCAR-GIT-0017: Unchecked Direct Push CI Bypass Trap

- **Wound**: An agent pushes documentation edits directly to the default branch without running CI. A broken link or syntax error slips into production.
- **Trap**: Assuming that an edit is too trivial to require CI verification.
- **Circuit Breaker**: If you push to the default branch, never bypass automated CI verification.
- **Permanent Reflex**: Before you push, make sure that all commits pass local static analysis. If branch protection allows direct pushes, verify that push triggers run on CI.
- **Socratic Probe**: Is this commit verified locally, or are you bypassing checks because the edit seems trivial?

### SCAR-GIT-0020: Pre-Push Merge Check and Workflow-Wide Conflict Inspection

- **Wound**: An agent pushes a conflicted branch or delegates complex multi-PR conflicts straight to `tdd-worker`. Uninspected conflict edits skip operator alignment and critic re-audits.
- **Trap**: Assuming local unit tests guarantee a clean merge, running an autonomous `git rebase`, or varying conflict checks across targets.
- **Permanent Reflex**: Run `git fetch origin main` and `git merge-tree $(git merge-base HEAD origin/main) HEAD origin/main` as an in-memory conflict detection check. Never rebase autonomously. If conflicts occur at any workflow target (Target 30 through Target 80), stop immediately without altering Git state. Inspect the upstream commit summary (`git log --oneline --stat HEAD..origin/main`) and conflicting hunks before dispatching `tdd-worker`. Classify conflicts as trivial/mechanical or complex/semantic, and report affected hunks and trade-offs. For complex conflicts, prompt the operator for a conflict-resolution plan or a Target 20 `20_plan.md` revision. Require explicit operator approval under `SCAR-GIT-0025` before any rebase or merge (forward `git merge origin/main` on open PRs per `SCAR-GIT-0018`). If every conflict matches `sync.deterministicArtifacts` in `.workflow/config.json`, you may use the deterministic-artifact fast path. First get operator approval for rebase or merge. Then run `make -f .workflow/state/Makefile rebuild-artifacts` or the configured `rebuildCmd`. Next run `make -f .workflow/state/Makefile relock-artifacts`. That gate verifies artifact-only conflicts, zero non-artifact blob drift, passing `verifyCmd` checks, and passing `verify-regression`. When all four checks pass, it re-locks `approved_tree.txt` in place without a Target 40 critic re-audit. For any non-artifact conflict, blob drift, or failed verifier, fall back to full `SCAR-GIT-0023` remediation. Conflict resolution invalidates the staged Merkle tree lock (`SCAR-GIT-0023`). Run `verify-regression`, re-lock `approved_tree.txt`, run `make test-static`, and run a fresh Target 40 `adversarial-critic` re-audit.
- **Socratic Probe**: Has the remote branch moved ahead since you branched? Did `git merge-tree` detect conflicts in memory without altering Git state? Did you inspect conflicting hunks and prompt for a plan before operator approval (`SCAR-GIT-0025`)? For artifact-only conflicts, did `relock-artifacts` verify zero drift, verifiers, and `verify-regression`? Otherwise, did you run a fresh Target 40 critic re-audit?

### SCAR-GIT-0022: Pre-Commit Working Tree Cleanliness Deadlock

- **Wound**: A Makefile rule requires a clean Git status before review. Review requires uncommitted changes, so neither step can run.
- **Trap**: Demanding working tree cleanliness before code review completes.
- **Circuit Breaker**: If you evaluate pre-commit review gates, never require a clean working tree.
- **Permanent Reflex**: Separate pre-commit review from post-commit cleanliness. Make sure that review gates inspect the staged diff. Run cleanliness checks only after the commit completes.
- **Socratic Probe**: Are you checking diff correctness, or are you deadlocking on an uncommitted working tree?

### SCAR-GIT-0023: Native Merkle Tree Lock and TOCTOU Drift Attribution

- **Wound**: An agent reviews code changes as text. A background formatter or conflict resolution edits files before commit, so the committed code differs from the reviewed code.
- **Trap**: Relying on serialized text diffs instead of Git native object hashes.
- **Circuit Breaker**: If the index Merkle tree hash changes after review approval, halt immediately.
- **Permanent Reflex**: A TOCTOU race condition occurs between check and use. Capture the Git tree hash with `git write-tree` at Target 40. Make sure that the committed tree hash at Target 50 matches the approved tree hash exactly. Resolving merge or rebase conflicts at any workflow target (including Target 60 pre-push rebase) invalidates the staged Merkle tree. When every conflict matches `sync.deterministicArtifacts`, run `make -f .workflow/state/Makefile relock-artifacts`. It may re-lock `approved_tree.txt` in place without a Target 40 critic re-audit only after four checks pass. First, only declared deterministic artifacts conflicted. Second, every non-artifact file blob in the branch diff matches the approved tree. Third, every affected artifact `verifyCmd` exits 0. Fourth, `verify-regression` passes. If any check fails or any non-artifact file conflicts, fall back to full remediation. Run `verify-regression`, re-lock `approved_tree.txt` with `git write-tree`, run `make test-static`, and run a fresh Target 40 critic re-audit.
- **Socratic Probe**: Does the tree hash of this commit match the tree hash that the critic approved? After conflicts, did `relock-artifacts` prove artifact-only parity with zero non-artifact drift? Otherwise, did you run `verify-regression`, re-lock the Merkle tree, and obtain a fresh critic re-audit?

### SCAR-GIT-0024: Conventional Commits Type-Scope Decoupling

- **Wound**: An agent labels an internal refactoring commit as `feat:`. Automated release tools publish a false feature in customer release notes.
- **Trap**: Treating any completed ticket as a user-facing feature.
- **Circuit Breaker**: If a commit contains internal plumbing or refactoring, never use the `feat:` prefix.
- **Permanent Reflex**: Use `feat:` only when the change adds user-facing capability. Use `refactor:`, `chore:`, or `fix:` for internal changes.
- **Socratic Probe**: Does this change add a visible feature for end users, or is it internal maintenance?

### SCAR-GIT-0025: Destructive Working-Tree and History Guards

- **Wound**: An agent runs `git reset --hard`, `git clean -fd`, or `git checkout --` after a test failure and destroys uncommitted work.
- **Trap**: Blocking only `git push --force` to `main` while trusting prompt rules to stop other destructive Git commands.
- **Permanent Reflex**: Block work-discarding and force-push Git commands in hooks and MCP. Require explicit human approval before `git rebase` and `git branch -D`.
- **Socratic Probe**: If you run destructive Git commands to reset state, could you wipe out uncommitted user work? Would it be safer to isolate changes non-destructively and require human approval before altering history?

### SCAR-GIT-0030: Pure Git Mode and Repository-Scoped Hosting Discovery

- **Wound**: An agent checks global `gh auth status` or `glab auth status` on a machine where a forge CLI is logged in. The agent treats a local checkout or unsupported repository as a hosted forge repo. The agent then stalls at Target 60 or Target 70 on failing `gh pr create` or `glab mr create` calls.
- **Trap**: Relying on global CLI login state rather than verifying repository remote origin and reachability.
- **Permanent Reflex**: At Target 15, discover hosting mode for the current repository. Inspect `git remote get-url origin` and configured `forge.provider` and `forge.host`. For GitHub remotes, verify `gh auth status` succeeds and verify reachability with `gh repo view`. For GitLab remotes, verify `glab auth status` for the remote host with project reachability or verify a configured token against `/api/v4/version`. Record `HOSTING_MODE: GITHUB` or `HOSTING_MODE: GITLAB` only when repository-scoped checks succeed. If any check fails, record `HOSTING_MODE: PURE_GIT`. If zero Git remotes exist, advance `T50 -> T70` via `bot-quiescence` to bypass Target 60. If an unsupported remote exists, enter Target 60 to push and skip `gh pr create` and `glab mr create`. Run full local test sweeps at Target 70. Present local test results at Target 75. At Target 80, run `git merge --squash`, commit on `main`, and delete the branch with `git branch -D` under `SCAR-GIT-0025` confirmation.
- **Socratic Probe**: Does this repository have a remote pointing to a supported forge with verified repository-scoped auth and reachability? If `gh` or `glab` is globally logged in, will checking repository remote origin prevent failing downstream CLI calls?

### SCAR-GIT-0031: One-Way Git Stash Valve and Orphaned Stash Cruft

- **Wound**: Work directories accumulate orphaned `git stash` entries across Makeflow sessions. Because safety guards block `git stash drop` and `git stash clear`, agents cannot remove stashes they created during ad-hoc branch switches or rebases.
- **Trap**: Treating `git stash` as a safe temporary shelf for agents when destructive stash deletion is blocked. This creates a one-way valve that leaks permanent stash cruft.
- **Circuit Breaker**: If an agent needs to isolate changes or verify another branch, never create a `git stash` or pass `--autostash`.
- **Permanent Reflex**: Block agent `git stash` mutations (`git stash`, `push`, `save`, `pop`, `apply`, `create`, `store`, `branch`) and `--autostash` flags in hooks and MCP. Keep read-only `git stash list` and `git stash show` allowed. Keep edits on the active feature branch, use an ephemeral `git worktree` for isolated verification, or ask the operator when manual stashing is needed. At Target 90 `finish`, print a non-blocking notice if `git stash list` is non-empty.
- **Socratic Probe**: If an agent creates a `git stash` when `git stash drop` is blocked, will orphaned stash entries accumulate? Can you keep changes on the feature branch or use an ephemeral `git worktree` instead?

# Claude Code Guidelines: Makefile Workflow

This repository uses the Makefile Workflow. Follow these rules for every coding task.

## Core Rules

1. If `.workflow/state/` exists, read all `.md` files in alphabetical order (`cat .workflow/state/*.md`) to restore the active target.
2. Before you write code, make sure that `git status --short` is clean on `main`, then create a ticket branch.
3. Read target files before you edit them, apply small edits, and favor object composition. If large datasets outgrow an ORM, encapsulate parameterized SQL or NoSQL queries behind repository methods.
4. Point tests to isolated `*_test` databases, configured `database.testDatabases`, in-memory databases, or mock fixtures. If live versus test database names are unclear, ask the user first.
5. Follow `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`. Write failing seam tests before feature code, and run tests in the active subproject directory. Run `1` slice without padding on trivial fixes, or ordered vertical slices for multi-behavior tasks. Mock only external boundaries, and refactor after `verify-green`.
6. Stop and wait for explicit user approval at all six pause gates (`SCAR-PROC-102`):
   - Target 20: Plan approval.
   - Target 42: Blocker triage, when review finds blockers.
   - Target 45: Review sign-off.
   - Target 50: Commit approval.
   - Target 60: Push approval.
   - Target 75: Pull request merge approval.
   Agents must never declare or approve gates themselves. Forbid agent self-approval.
7. Run targeted subproject tests during Target 30 loops. Before Target 40, run `make -f .workflow/state/Makefile verify-regression` to seal `.workflow/state/30_regression_receipt.json`. Run the full repository test suite at Target 50 and Target 75. Keep `review.allowCriticHermeticTests` set to `false` by default.
8. Write documentation, commit messages, and pull request summaries in Simple English with short sentences and active voice.
9. Intercept POSIX signals (`SIGTERM` and `SIGINT`) in long-running workers and clean up lockfiles under `SCAR-SYS-07`.
10. If shell commands require complex string escaping or multiple quoting layers, write the script to a file in a temporary directory. Pass the path to the runtime interpreter under `SCAR-SH-01`.
11. Encapsulate script logic in testable classes using the BaseScript Template Method pattern under `SCAR-ARCH-05`. Separate library modules in `lib/` without shebangs, thin CLI wrappers in `scripts/`, and unit tests in `tests/`. Enforce polyglot layer separation (`entrypoints -> library`) and Target 20 structural debt triage under `SCAR-ARCH-08`.
12. Use atomic directory creation (`mkdir`) for mutual exclusion locks under `SCAR-SYS-08`.
13. Never arbitrarily impose `--limit` or truncation flags before assessing the full dataset. If output volume threatens context limits, halt tool execution immediately. Interview the user to select a triage path under `SCAR-TOOL-16`.
14. Honor `workers.<role>.mode` (`"supervisor"` default for routine phases, `"subagent"` default for `adversarial-critic`). Enforce Immediate Supervisory Halt (`tool_calls: []`) while phase subagents run (`SCAR-PROC-95`). Defer live bug reproduction to Target 30 instead of Target 15.
15. At Target 15, capture the Git file tree index with `make -f .workflow/state/Makefile repo-tree` under `SCAR-TOOL-16` triage before `invoke_subagent`. Attach that index to `archaeology-worker` dispatch, or use `workflow_repo_tree` as the read-only MCP fallback.
16. After Target 40 review, write `.workflow/state/40_critic_review_round<N>.md` once. Run `make -f .workflow/state/Makefile promote-review ROUND=<N>` to promote `.workflow/state/40_critic_review.md`. At Target 45, write 1 to 2 concise sentences per pillar heading with a `file://` link to `.workflow/state/40_critic_review.md`. Present Target 42 and Target 45 proposals and NBO options in plain chat. Stop tool calls (`tool_calls: []`), and never call `ask_question`.
17. Treat the Makeflow harness as a black box during Target 30 through Target 90 (`SCAR-PROC-124`). Do not read out-of-scope guard scripts or `.workflow/state/gate_entry.json`. Run `make -f .workflow/state/Makefile` targets directly and follow any Vector 4 Reflex on exit code `2`.
18. Persist structured subagent reports as canonical `.json` with rendered `.md` views via MCP `workflow_submit_report` (`SCAR-ARCH-10`, `SCAR-TOOL-13`).
19. Author `.workflow/state/20_plan.md` with all eight canonical sections and validate it with `check-plan` (`SCAR-PROC-160`). Instruct `tdd-worker` to read `.workflow/state/20_plan.md` in full from disk instead of a summary.
20. Complete `ask_question` discovery in Target 15 before writing `20_plan.md` (`SCAR-PROC-161`). Never call `ask_question` at any pause gate (`T20`, `T42`, `T45`, `T50`, `T60`, `T75`).
21. Follow the matching `agents/<role>.md` checklist in supervisor mode and submit canonical JSON stage reports (`15_archaeology_receipt.json`, `30_tdd_report.json`, `40_critic_review.json`, `70_bot_triage.json`) via `workflow_submit_report` (`SCAR-PROC-162`). Verify stage reports with `check-report` before advancing `T15 -> T20`, `T30 -> T40`, `T40 -> T42/T45`, and `T70 -> T75`.

## Model Selection and Configuration

Read cascaded config from `~/.claude/plugin_data/makeflow/config.json` (or legacy `~/.gemini/config/makeflow.json`) and `.workflow/config.json` when present.
User-wide synthetic scars live in `~/.claude/plugin_data/makeflow/scars_registry.db`. Project scars live in `.workflow/scars/scars_registry.db` alongside configured `scars.databases` tiers.
If `.workflow/config.json` specifies `workers` or `"inherit"`, bypass the model switch prompt.
Use your session model for standard implementation tasks.
When unconfigured in interactive sessions, prompt the user to switch models and pause before review. At Target 40, run the Six-Pillar review with a high-reasoning model:

```bash
claude -p --model claude-3-opus-20240229 "Run Six-Pillar review on $(git merge-base HEAD origin/main)..$(cat .workflow/state/approved_tree.txt)"
```

## Target Summary

- `T00`: Read `.workflow/state/*.md` state cards.
- `T10`: Record ticket scope and create branch `feat/<id>-<slug>`, `fix/<id>-<slug>`, or `feat/local-<n>-<slug>` for local tasks.
- `T15`: Scan subprojects, detect languages, and build the Belnap fact table.
- `T20`: Write `.workflow/state/20_plan.md`, state test changes, and wait for Target 20 plan approval.
- `T30`: Run Red-Green-Refactor TDD and targeted subproject loops. Seal `.workflow/state/30_regression_receipt.json` via `verify-regression` before Target 40.
- `T40`: Run the Six Pillars code review.
- `T42`: Present blockers and wait for triage approval.
- `T45`: Present zero-blocker review and wait for sign-off.
- `T50`: Format, lint, run full tests, wait for Target 50 commit approval, and commit (forbid `closes #` on local commits).
- `T60`: Check clean merge with `git merge-tree`, wait for push approval, push, and open a pull request. Skip via `T50 -> T70` in Pure Git Mode when zero remotes exist.
- `T70`: Poll CI checks and wait for review bots to finish (quiescence window).
- `T75`: Present policy checks and wait for merge approval.
- `T80`: Squash-merge the pull request, delete the ticket branch, and update `main`.
- `T90`: Record lessons, update `.workflow/history.json`, `.workflow/history.md`, and `CHANGELOG.md`, and prompt whether to cut a release.

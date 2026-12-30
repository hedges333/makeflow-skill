# Claude Code Guidelines: Makefile Workflow

This repository uses the Makefile Workflow. Follow these rules for every coding task.

## Core Rules

1. If `.workflow/state/` exists, call `workflow_get_state` (or read `.workflow/state/*.md`) to restore the active target.
2. Before writing code, verify `git status --short` is clean on `main`, then create a ticket branch.
3. Read target files before editing, apply small edits, and favor composition. Use an ORM by default, or parameterized queries behind repository methods for large datasets.
4. Point tests to `*_test` databases, `database.testDatabases`, in-memory stores, or mock fixtures. Ask if live versus test names are unclear.
5. Follow `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`. Write failing seam tests first (`1` slice on trivial fixes, vertical slices for multi-behavior tasks). Mock only external boundaries and refactor after `verify-green`.
6. Stop for explicit human approval at all six pause gates (`SCAR-PROC-0102`). Gates are Target 20, Target 42, Target 45, Target 50, Target 60, and Target 75. Forbid agent self-approval.
7. Run targeted tests in Target 30. Run `verify-regression` to seal `.workflow/state/30_regression_receipt.json` before Target 40. Run the full suite at Target 50 and Target 75. Keep `review.allowCriticHermeticTests` set to `false` by default.
8. Write archaeology reports, plans, critic reviews, review chat summaries, docs, commit messages, and PR summaries in Simple English. Use active voice, sentences under 25 words, terms defined at first use, and zero contractions, semicolons, or em-dashes.
9. Intercept `SIGTERM` and `SIGINT` (`SCAR-SYS-0007`) and use atomic `mkdir` locks (`SCAR-SYS-0008`). Write complex scripts to temporary files and pass paths to a runtime interpreter (`SCAR-SH-0001`).
10. Use `BaseScript` (`SCAR-ARCH-0005`) with `lib/` (no shebangs), `scripts/` (thin wrappers), and `tests/`. Enforce polyglot `entrypoints -> library` separation and Target 20 messy-layout triage (`SCAR-ARCH-0008`).
11. Never impose arbitrary `--limit` truncation flags. Halt and interview the user on high output volume (`SCAR-TOOL-0016`).
12. Honor `workers.<role>.mode`. Enforce Immediate Supervisory Halt (`tool_calls: []`) while phase subagents run (`SCAR-PROC-0095`). Defer live bug reproduction from Target 15 to Target 30.
13. In Target 15 supervisor mode, explore paths on demand with `git ls-files --cached --others --exclude-standard` or `repo-tree` (`COUNT_ONLY=1`, `PATH_PREFIX=<dir>`). In read-only subagent mode, use MCP `workflow_repo_tree` (`countOnly`, `pathPrefix`).
14. Submit canonical JSON reports (`15_archaeology_receipt.json`, `30_tdd_report.json`, `40_critic_review.json`, `70_bot_triage.json`) via `workflow_submit_report`. Promote reviews with `promote-review ROUND=<N>` and verify with `check-report` (`SCAR-ARCH-0010`, `SCAR-TOOL-0013`, `SCAR-PROC-0162`). At Target 45, write complete Simple English findings per pillar heading with no sentence-count cap linking `.workflow/state/40_critic_review.md`. Format Target 42 and Target 45 NBOs per `review.nboDisplayFormat` (`list` default or `table`). Keep each observation separate from its recommended action. Present Target 42 and Target 45 proposals and NBO options in plain chat, stop (`tool_calls: []`), and never call `ask_question`.
15. Treat the Makeflow harness as a black box during Target 30 through Target 90 (`SCAR-PROC-0124`). Run `make -f .workflow/state/Makefile` targets directly and follow Vector 4 Reflex output on exit code `2`.
16. Author eight-section `.workflow/state/20_plan.md` (`check-plan`) and read it in full at Target 30 (`SCAR-PROC-0160`). Finish `ask_question` discovery in Target 15 and never call `ask_question` at any pause gate (`SCAR-PROC-0161`).
17. On upstream merge or rebase conflicts at any workflow target (`Target 30` through `Target 80`, `SCAR-GIT-0020`), stop without altering Git state (`SCAR-GIT-0025`). Inspect upstream commits and conflicting hunks, then classify trivial/mechanical versus complex/semantic complexity. For complex conflicts, prompt for a conflict-resolution plan or `20_plan.md` revision before dispatching `tdd-worker`. After operator-approved resolution (forward `git merge origin/main` on open PRs per `SCAR-GIT-0018`), run `verify-regression` and re-lock `approved_tree.txt` (`SCAR-GIT-0023`). Then run `make test-static` and re-run Target 40 `adversarial-critic` (`SCAR-PROC-0105`).

## Model Selection and Configuration

Read cascaded config from `~/.claude/plugin_data/makeflow/config.json` and `.workflow/config.json`.
Store user scars in `~/.claude/plugin_data/makeflow/scars_registry.db` alongside `.workflow/scars/scars_registry.db` and `scars.databases`.
Bypass the model switch prompt when `.workflow/config.json` sets `workers` or `"inherit"`. When unconfigured, prompt to switch models and pause before Target 40:

```bash
claude -p --model claude-3-opus-20240229 "Run Six-Pillar review on $(git merge-base HEAD origin/main)..$(cat .workflow/state/approved_tree.txt)"
```

## Target Summary

- `T00`: Restore state via `workflow_get_state`.
- `T10`: Record ticket scope and branch (`feat/<id>-<slug>`, `fix/<id>-<slug>`, or `feat/local-<n>-<slug>`).
- `T15`: Scan subprojects, detect languages, and submit canonical archaeology receipt.
- `T20`: Write `.workflow/state/20_plan.md` and wait for Target 20 plan approval.
- `T30`: Run TDD loops and seal `.workflow/state/30_regression_receipt.json` via `verify-regression`.
- `T40`: Run Six Pillars review.
- `T42`: Present blockers and wait for triage approval.
- `T45`: Present zero-blocker review and wait for sign-off.
- `T50`: Format, lint, run full tests, wait for commit approval, and commit (forbid `closes #` on local commits).
- `T60`: Check `git merge-tree`, wait for push approval, push, and open PR. Skip via `T50 -> T70` in Pure Git Mode with zero remotes.
- `T70`: Poll CI and review bots.
- `T75`: Present policy checks and wait for merge approval.
- `T80`: Squash-merge, delete branch, and update `main`.
- `T90`: Mine scars, update `.workflow/history.json`, `.workflow/history.md`, and `CHANGELOG.md`, and prompt for release.

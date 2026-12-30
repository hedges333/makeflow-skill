# GitHub Copilot Instructions: Makefile Workflow

Follow the Makefile Workflow lifecycle when assisting in this repository:

1. Read target files and tests before proposing changes, working on `feat/<id>-<slug>`, `fix/<id>-<slug>`, or `feat/local-<n>-<slug>`.
2. Follow `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`. Write failing seam tests first (`1` slice on trivial fixes, vertical slices for multi-behavior tasks). Mock only external boundaries and refactor after `verify-green`.
3. Point tests to `*_test` databases, `database.testDatabases`, in-memory stores, or mock fixtures. Never connect to production databases.
4. Keep edits small and favor composition. Use an ORM by default, or parameterized SQL/NoSQL behind repository methods for large datasets.
5. Audit every diff against the Six Pillars: Intent, Verification, Architecture, Blast Radius, Reviewer Defense, and Immune Defenses.
6. Run targeted tests in Target 30. Run `verify-regression` to seal `.workflow/state/30_regression_receipt.json` before Target 40. Run the full suite before commit. Keep `review.allowCriticHermeticTests` set to `false` by default.
7. Stop for explicit human approval at all six pause gates (`SCAR-PROC-0102`). Gates are Target 20, Target 42, Target 45, Target 50, Target 60, and Target 75. Forbid agent self-approval and forbid `closes #` on local commits.
8. Write archaeology reports, plans, critic reviews, review chat summaries, commit messages, docs, and PR summaries in Simple English. Use active voice, sentences under 25 words, terms defined at first use, and zero contractions, semicolons, or em-dashes.
9. Cascade config from `~/.copilot/plugin_data/makeflow/config.json` and `.workflow/config.json`. Store user scars in `~/.copilot/plugin_data/makeflow/scars_registry.db` alongside `.workflow/scars/scars_registry.db` and `scars.databases`.
10. Intercept `SIGTERM` and `SIGINT` (`SCAR-SYS-0007`) and use atomic `mkdir` locks (`SCAR-SYS-0008`). Write complex scripts to temporary files and pass paths to a runtime interpreter (`SCAR-SH-0001`).
11. Use `BaseScript` (`SCAR-ARCH-0005`) with `lib/` (no shebangs), `scripts/` (thin wrappers), and `tests/`. Enforce polyglot `entrypoints -> library` separation and Target 20 structural debt triage (`SCAR-ARCH-0008`).
12. Never impose arbitrary `--limit` truncation flags. Halt and interview the user on high output volume (`SCAR-TOOL-0016`).
13. Honor `workers.<role>.mode`. Enforce Immediate Supervisory Halt (`tool_calls: []`) while phase subagents run (`SCAR-PROC-0095`). Defer live bug reproduction from Target 15 to Target 30.
14. In Target 15 supervisor mode, explore paths on demand with `git ls-files --cached --others --exclude-standard` or `repo-tree` (`COUNT_ONLY=1`, `PATH_PREFIX=<dir>`). In read-only subagent mode, use MCP `workflow_repo_tree` (`countOnly`, `pathPrefix`).
15. Submit canonical JSON reports (`15_archaeology_receipt.json`, `30_tdd_report.json`, `40_critic_review.json`, `70_bot_triage.json`) via `workflow_submit_report`. Promote reviews with `promote-review ROUND=<N>` and verify with `check-report` (`SCAR-ARCH-0010`, `SCAR-TOOL-0013`, `SCAR-PROC-0162`). At Target 45, write complete Simple English findings per pillar heading with no sentence-count cap linking `.workflow/state/40_critic_review.md`. Format Target 42 and Target 45 NBOs per `review.nboDisplayFormat` (`list` default or `table`). Keep each observation separate from its recommended action. Present Target 42 and Target 45 proposals and NBO options in plain chat, stop (`tool_calls: []`), and never call `ask_question`.
16. Treat the Makeflow harness as a black box during Target 30 through Target 90 (`SCAR-PROC-0124`). Run `make -f .workflow/state/Makefile` targets directly and follow Vector 4 Reflex output on exit code `2`.
17. Author eight-section `.workflow/state/20_plan.md` (`check-plan`) and read it in full at Target 30 (`SCAR-PROC-0160`). Finish `ask_question` discovery in Target 15 and never call `ask_question` at any pause gate (`SCAR-PROC-0161`).
18. On upstream merge or rebase conflicts at any workflow target (`Target 30` through `Target 80`, `SCAR-GIT-0020`), stop without altering Git state (`SCAR-GIT-0025`). Inspect upstream commits and conflicting hunks, then classify trivial/mechanical versus complex/semantic complexity. For complex conflicts, prompt for a conflict-resolution plan or `20_plan.md` revision before dispatching `tdd-worker`. After operator-approved resolution (forward `git merge origin/main` on open PRs per `SCAR-GIT-0018`), run `verify-regression` and re-lock `approved_tree.txt` (`SCAR-GIT-0023`). Then run `make test-static` and re-run Target 40 `adversarial-critic` (`SCAR-PROC-0105`).

## Interactive Model Switch Reminder

If `.workflow/config.json` specifies `workers` or `"inherit"`, bypass the model picker prompt. When unconfigured, prompt the user in Copilot Chat:

1. At Target 40, prompt: "Select a deep-reasoning model in Copilot Chat for review." Pause before dispatching the review.
2. At Target 45, tell the user: "Review passed. You can switch back to your default coding model."

# GitHub Copilot Instructions: Makefile Workflow

Follow the Makefile Workflow lifecycle when assisting in this repository:

1. Read target files and their existing tests before you propose changes.
2. Do all work on a dedicated branch, such as `feat/<id>-<slug>` or `fix/<id>-<slug>` (use `feat/local-<n>-<slug>` for local tasks).
3. Follow `skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md`. Write failing seam tests before production code. Run `1` slice without padding on trivial fixes, or ordered vertical slices for multi-behavior tasks. Mock only external boundaries, and refactor after `verify-green`.
4. Point tests to `*_test` databases, configured `database.testDatabases`, in-memory databases, or mock fixtures. Never connect to production databases.
5. Keep edits small and favor object composition. If large datasets outgrow an ORM, encapsulate parameterized SQL or NoSQL queries behind repository methods.
6. Audit every diff against the Six Pillars: Intent, Verification (TDD, failure falsification, boundary limits), Architecture, Blast Radius (mandatory canary), Reviewer Defense (intentional non-changes, Simple English), and Immune Defenses & Crash Antibodies.
7. Run targeted tests in the affected subproject first. Before Target 40, run `verify-regression` to seal `.workflow/state/30_regression_receipt.json` for that subproject. Run the full repository suite before commit. Keep `review.allowCriticHermeticTests` set to `false` by default.
8. Stop and wait for explicit user approval at all six pause gates: Target 20 (plan), Target 42 (blocker triage), Target 45 (review), Target 50 (commit), Target 60 (push), and Target 75 (landing). Never declare or approve gates yourself under SCAR-PROC-102. Forbid agent self-approval.
9. Write commit messages, documentation, and pull request summaries in Simple English: short sentences, active voice, and clear terms. Forbid `closes #` on local session commits.
10. Read cascaded config from `~/.copilot/plugin_data/makeflow/config.json` (or legacy `~/.gemini/config/makeflow.json`) and `.workflow/config.json` when present. Store user-wide scars in `~/.copilot/plugin_data/makeflow/scars_registry.db` alongside `.workflow/scars/scars_registry.db` and configured `scars.databases`.
11. Intercept POSIX signals (`SIGTERM` and `SIGINT`) in long-running workers and clean up lockfiles under `SCAR-SYS-07`.
12. If shell commands require complex string escaping or multiple quoting layers, write the script to a file in a temporary directory. Pass the path to the runtime interpreter under `SCAR-SH-01`.
13. Encapsulate script logic in testable classes using the BaseScript Template Method pattern under `SCAR-ARCH-05`. Separate library modules in `lib/` without shebangs, thin CLI wrappers in `scripts/`, and unit tests in `tests/`. Enforce polyglot layer separation (`entrypoints -> library`) and Target 20 structural debt triage under `SCAR-ARCH-08`.
14. Use atomic directory creation (`mkdir`) for mutual exclusion locks under `SCAR-SYS-08`.
15. Never arbitrarily impose `--limit` or truncation flags before assessing the full dataset. If output volume threatens context limits, halt tool execution immediately. Interview the user to select a triage path under `SCAR-TOOL-16`.
16. Honor `workers.<role>.mode` (`"supervisor"` default for routine phases, `"subagent"` default for `adversarial-critic`). Enforce Immediate Supervisory Halt (`tool_calls: []`) while phase subagents run (`SCAR-PROC-95`). Defer live bug reproduction to Target 30 instead of Target 15.
17. At Target 15, capture the Git file tree index with `make -f .workflow/state/Makefile repo-tree` under `SCAR-TOOL-16` triage before dispatching archaeology. Attach that index in the prompt, or call `workflow_repo_tree` as the read-only MCP fallback.
18. After Target 40 review, write `.workflow/state/40_critic_review_round<N>.md` once. Run `make -f .workflow/state/Makefile promote-review ROUND=<N>` to promote `.workflow/state/40_critic_review.md`. At Target 45, write 1 to 2 concise sentences per pillar heading with a `file://` link to `.workflow/state/40_critic_review.md`. Present Target 42 and Target 45 proposals and NBO options in plain chat. Stop tool calls (`tool_calls: []`), and never call `ask_question`.
19. Treat the Makeflow harness as a black box during Target 30 through Target 90 (`SCAR-PROC-124`). Do not read out-of-scope guard scripts or `.workflow/state/gate_entry.json`. Run `make -f .workflow/state/Makefile` targets directly and follow any Vector 4 Reflex on exit code `2`.
20. Persist structured subagent reports as canonical `.json` with rendered `.md` views via MCP `workflow_submit_report` (`SCAR-ARCH-10`, `SCAR-TOOL-13`).
21. Author `.workflow/state/20_plan.md` with all eight canonical sections and validate it with `check-plan` (`SCAR-PROC-160`). Read `.workflow/state/20_plan.md` in full from disk at Target 30 instead of using a summary.
22. Complete `ask_question` discovery in Target 15 before writing `20_plan.md` (`SCAR-PROC-161`). Never call `ask_question` at any pause gate (`T20`, `T42`, `T45`, `T50`, `T60`, `T75`).
23. Follow the matching `agents/<role>.md` checklist in supervisor mode and submit canonical JSON stage reports (`15_archaeology_receipt.json`, `30_tdd_report.json`, `40_critic_review.json`, `70_bot_triage.json`) via `workflow_submit_report` (`SCAR-PROC-162`). Verify stage reports with `check-report` before advancing `T15 -> T20`, `T30 -> T40`, `T40 -> T42/T45`, and `T70 -> T75`.

## Interactive Model Switch Reminder

If `.workflow/config.json` specifies `workers` or `"inherit"`, bypass the model picker prompt. When unconfigured, prompt the user in Copilot Chat at review boundaries:

1. At Target 40, prompt the user: "Select a deep-reasoning model in Copilot Chat for the Six Pillars review." Pause (stop tool calls) before dispatching the review.
2. At Target 45, tell the user: "Review passed. You can switch back to your default coding model."

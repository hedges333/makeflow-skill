# Changelog

All notable changes to this project appear in this file.
The format follows Keep a Changelog and Semantic Versioning.
Historical ticket records before the first tagged release live in `.workflow/history.md`.

## [Unreleased]

## [1.0.4] - 2026-12-31

### Added

- GH-924: Add verified-tree stamps for pre-push skip checks and dynamic push timeouts. Defer Target 90 main pushes until after release decisions.

## [1.0.3] - 2026-12-31

### Fixed

- GH-925: Wire OpenCode v2 stop alerts, per-window DECSCNM terminal flashing, child subagent session isolation, native titles, and bounded session maps via a plugin package directory.

## [1.0.2] - 2026-12-31

### Added

- GH-909: Split Target 40 diff acquisition across critic prompts, add configurable guards.largeDiffMaxLines guard with hook and MCP parity, and fetch CI Git tags.

### Fixed

- GH-905: Surface failing test summary lines and persist full captured output to .workflow/state/30_regression_failure.log on verify-regression and trial-merge failures with pre-hash unlinking and lifecycle cleanup.

## [1.0.1] - 2026-12-31

### Added

- GH-915: Emit compact JSON stdout summary under 1.5 KB from scar_miner.py closeout --autopilot and --compact while persisting unabridged 90_scar_mining_receipt.json and supporting --verbose/--full-output overrides.

### Fixed

- GH-921: Migrate OpenCode plugin, installer, MCP detection, turn boundary guard, agent files, docs, and tests to OpenCode v2 API and config schema.

## [1.0.0] - 2026-12-31

### Added

- GH-26: Codify `SCAR-DATA-0010` (`Immutable Audit Ledger Preservation (ON DELETE SET NULL over CASCADE)`) in `skills/makeflow/data/scars_registry.db`, cross-reference it in `sql_migrations.md` and `10_security_and_data_isolation.md`, and add hermetic contract tests.
- GH-303: Promote `SCAR-LOCAL-DATA-0001` into `skills/makeflow/data/scars_registry.db` as `SCAR-DATA-0014` with `NULL` `original_id`, drop superseded `SCAR-LOCAL-DATA-0002`, and retire `.workflow/scars/scars_registry.db` from `makeflow-skill`.
- GH-379: Block agent `git stash` mutations and `--autostash` overrides in hooks and MCP, add Target 90 `finish` stash notices, and codify `SCAR-GIT-31`.
- GH-378: Add curated `languages`, `target_namespace`, `target_domain`, atomic ID renaming, and non-shell language filtering in `maintain_scars` and `sync_synthetic_scars`.

- GH-219: Add `lib/state_machine.py` to execute 15 Makefile workflow targets and auto-render `.workflow/state/99_next_action.md`.
- GH-211: Add `CHANGELOG.md` and the two-stage Target 90 release workflow.
- GH-211: Add `lib/target90_guard.py` for shared hook and MCP Target 90 gating.
- GH-211: Add interactive Target 90 release prompting for SemVer patch, minor, or major cuts.
- GH-211: Add Target 90 ticket resolution comments for GitHub issues and local tickets.
- GH-211: Add 21 polyglot TDD guides, code documentation standards, and tree verification checks.
- GH-211: Add stacked SQLite Synthetic Scars search (`workflow_query_scars`) and local scar capture.
- GH-211: Add AST scrubbing, cryptographically sealed TDD receipts (`witness-red`, `verify-green`), and turn boundary guards.
- GH-228: Enforce ticket-ID prefixes on Target 90 changelog bullets with extensible Strategy and Registry support.
- GH-232: Add SCAR-ARCH-09 upstream root-cause scar, SCAR-ARCH-0009 SQLite row, and planning, TDD, and review directives.
- GH-220: Enforce deterministic SCAR-PROC-95 supervisory halt airlock in ./hooks.json, lib/turn_boundary.py, scripts/pre_tool_guard.py, and workflow manuals while phase subagents run.
- GH-233: Add `lib/regression_gate.py` and `verify-regression` to enforce full active subproject regression sweeps before Target 40.
- GH-246: Add lib/repo_tree.py, repo-tree Makefile target, workflow_repo_tree MCP tool, and Target 15 file tree dispatch contracts.
- GH-215: Add SCAR-TEST-45 ephemeral temp isolation, SCAR-TEST-0045 registry row, UNSAFE_TEMP_FIXTURE AST lint rule, and TemporaryDirectory fixture migrations.
- GH-252: Shift OO patterns, cohesion rules, TDD planning, and workflow scar exclusion into Targets 15 through 30.
- GH-221: Add lib/review_promotion.py, promote-review target, concise Target 45 pillar summaries, and plain-chat Target 42 and Target 45 NBO pause-gate rules.
- GH-222: Add Black-Box Harness Boundary guard in lib/harness_boundary.py, lib/pre_tool_guard.py, rules, SKILL.md, and cross-agent adapters.
- GH-292: Enforce Conventional Commits in PreToolUse git commit checks and add post-commit Target 50 exit revalidation across lib/commit_msg.py, lib/pre_tool_guard.py, lib/state_machine.py, and lib/workflow_gates.py.
- GH-47: Add opt-in peer review approvals, CODEOWNERS checks, PR-branch firewalling, and Target 70 and Target 00 session parking with sole-developer defaults.
- GH-296: Add forward-compatible AST import-closure parity tests, close top-level governance import gaps, and sync 03_tdd_and_code_quality.md with CORE_GOVERNANCE_FILES.
- GH-117: Add multi-tier scar miner, six-agent paths, cascading config, and four-tier scar discovery.
- GH-300: Add forward-compatible AST import-closure parity tests for non-hook HARNESS_INTERNAL_RELPATHS seeds and register four mcp/server.py helpers.
- GH-281: Add canonical pretty-printed JSON state stores, deterministic Markdown renderers, and workflow_submit_report MCP tool.
- GH-273: Add distilled TDD resource pack, SCAR-TEST-46 through SCAR-TEST-49, complexity-scaled slice budgets, and completed_cycles archiving.
- GH-270: Add canonical plan validation, pause-gate ask_question blocking, configurable BDD planning modes, full plan ingestion, and SCAR-PROC-160 and SCAR-PROC-161.
- GH-321: Add --workers parallel execution to import_synthetic_scars.py and write_scar_probes.py, single-writer SQLite commits, and two-phase broadcast SignalTrap shutdown.
- GH-323: Add SCAR-LOCAL-DATA-0002 to project-local storage and generalized SCAR-DATA-0007 to the bundled SQLite registry for tiered registry shadowing.
- GH-343: Add `lib/trial_merge.py` and the `verify-trial-merge` gate. At Target 75, if a branch is BEHIND_CLEAN, the gate merges `origin/main` in a temporary Git worktree and runs the regression command there. It never touches your branch, index, or `approved_tree.txt`. An interrupt stops the run and writes no receipt.
- GH-343: Add `active`, `vetted`, and `override` scar curation columns. Scar queries skip inactive scars. Old databases migrate once on the first query. If the file is read-only, the query still returns rows and leaves the file unchanged.
- GH-343: Rewrite SCAR-GIT-0018 so it requires the Target 75 trial merge before landing a BEHIND_CLEAN branch.
- GH-353: Add opt-in setup-venv Makefile target for ruff and run make setup-venv in .github/workflows/ci.yml.
- GH-362: Add `override_notes` to the `scars` SQLite schema, preserve it across `raw_hash` resets, and print non-empty notes to stdout.
- GH-366: Add `.githooks/pre-push` and `make setup-hooks` to run `make test` before pushing to `main`.
- GH-344: Add progressive disclosure `docs/` guides, 60 auto-generated `docs/api/` pages, stdlib AST generator (`lib/docgen.py`, `scripts/generate_docs.py`), and `Makefile` `docs`/`docs-check`/`test-docs` targets.
- GH-364: Add `porter unicode61` FTS5 stemming, BM25-ranked `OR` fallback, `validate_keywords()`, happy-path `keywords` importer rules, and keyword preservation in `lib/scar_metadata.py` and `lib/scars_db.py`.
- GH-372: Add canonical JSON stage-report adequacy validation across Targets 15, 30, 40, and 70, the `check-report` gate, canonical `70_bot_triage.json` in `resume-parked`, and `SCAR-PROC-162`.
- GH-357: Add `scripts/maintain_scars.py` and `lib/scar_maintenance.py` (`pending`, `validate`, `save`, `finalize`) for interactive synthetic scar processing and override reconciliation.
- GH-365: Add standalone `scripts/audit_transcripts.py` and `lib/transcript_audit.py` to audit `workflow_query_scars` hit rates, zero-hit queries, word counts, top scars, and Markdown citations across raw `agy` `transcript.jsonl` logs.
- GH-382: Distill eight universal craft scars (SCAR-CRAFT-0005 through SCAR-CRAFT-0012) from upstream SCAR-PROC-160 into the bundled SQLite registry.
- GH-391: Add three-state scar lifecycle (active, dormant, graduated), enforced_by tracking, includeDormant/lifecycle MCP filters, --scars=dormant CLI queries, and D < N * C graduation workflows.
- GH-392: Add deterministic fail-open PreInvocation compaction reload hook in hooks.json, lib/pre_invocation.py, scripts/pre_invocation.py, and leaf lib/hook_io.py while preserving SCAR-PROC-95 airlocks and SCAR-PROC-102 pause gates in lib/guards/turn_boundary.py.
- GH-396: Add hermetic Scar-as-Spec gate replay suite in tests/test_scar_replay.py, clear stale promoted critic reviews on T40 entry, and enforce monotonic round and tree bindings.
- GH-393: Add bounded read-only Git ancestry collector (lib/git_ancestry.py), workflow_git_ancestry MCP tool, recipe-scoped git-ancestry Makefile target, and optional historical_precedents in 15_archaeology_receipt.json.
- GH-402: Enforce Target 90 release ask_question prompt and 90_scar_mining_receipt.json closeout gates, add missed_by_local_critic to 70_bot_triage.json, and add --flight-recorder to audit_transcripts.py.
- GH-350: Harden Target 75 ephemeral trial-merge worktree by disabling host Git hooks, pre-pruning stale worktree metadata, and adding opt-in testing.trialMergeSymlinkPaths and testing.trialMergeSetupCommand.
- GH-403: Standardize Target 42 and Target 45 chat display templates, add review.nboDisplayFormat config, require NBO recommended_action, and mirror <brain>/critic_review.md.
- GH-394: Add user-local scar telemetry store, local soak and stats commands, privacy-sanitized upstream feedback airlock, and plain-English Target 90 briefings.
- GH-326: Add workflow-wide merge-conflict inspection, complexity-gated planning prompts, shared format_upstream_conflict_reflex across main_sync/state_machine/trial_merge, aligned governance manuals and cross-agent adapters, and hermetic contract tests.
- GH-314: Decouple issue tracker and Git forge providers into lib/trackers/ and lib/forges/ with auto config defaults, declarative Target 75 merge gating, and MCP mode fields.
- GH-416: Emit deterministic PLUGIN_ROOT-resolved reference manual, polyglot guide, and scar spoke breadcrumbs via lib/reference_manuals.py across Make transitions, 99_next_action.md, hooks, Vector 4 Reflexes, and MCP tools.
- GH-417: Add configurable scars.queryLimit (default 25) and MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT, wire lib/scars and mcp/server.py, and remove hardcoded limit: 5 from workflow Markdown docs.
- GH-401: Detect GNU Make 3.81+ with gmake fallback in lib/gnu_make.py, fail fast in init-makefile and install.sh, warn in SessionStart, and document prerequisites.
- GH-419: Run scoped active-session transcript audit during Target 90 closeout before cleanup, add --update-history, and fix PreToolUse denial classification.
- GH-414: Emit per-candidate askQuestionSpec from scar_miner.py audit, enforce 1-to-1 Target 90 triage coverage, exclude Step 2b pickers, and record per-candidate telemetry axes.
- GH-427: Simplify Target 90 scar_miner.py briefings into Simple English, add Actionable versus Already handled pre-triage buckets, and support already_handled closeout with actionable-only ask_question coverage.
- GH-410: Enforce Target 42 and Target 45 chat display templates across gate output, next-action cards, PreToolUse guards, and transcript audits.
- GH-425: Add native pre-Target-50 commit-and-rebase sync with prepare-sync, complete-sync, pending_review_actions.json persistence, T40/T45 recovery edges, PreToolUse wip(sync) gating, and Target 50/60 WIP commit blocking.
- GH-436: Require full proposed scar fields in Target 20 plans and add non-blocking scar-field warnings to check-plan.
- GH-439: Combine GH-27 through GH-30 to codify SCAR-DATA-0011, SCAR-DATA-0012, SCAR-DATA-0013, and SCAR-SEC-0014 in skills/makeflow/data/scars_registry.db, cross-reference them in sql_migrations.md and 04_six_pillars_adversarial_review.md, and add hermetic contract tests.
- GH-40: Align all five cross-agent adapters with SCAR-TOOL-07 Dart scratch script rules and add contract tests with mutation falsification.
- GH-37: Add hermetic unit tests in tests/test_pure_git_fallback.py for SCAR-GIT-30 Pure Git Mode fallback when gh CLI is missing or unauthenticated.
- GH-32: Codify SCAR-ARCH-0024 fail-closed sanity envelopes in skills/makeflow/data/scars_registry.db, align architecture and critic review manuals, add contract tests, and consolidate shared test helpers.
- GH-446: Add scar provenance/license SQLite columns, MIT backfill, compilation licensing docs, five polyglot language rules, and a shared hermetic scar contract-test harness.
- GH-480: Add full native OpenCode support with plugin hooks, subagent prompts, guard parity, CLI installer, documentation, and hermetic tests.
- GH-479: Add Antigravity Stop hook guard in hooks.json, lib/guards/stop_guard.py, and scripts/stop_guard.py to enforce ask_question on Target 90 SemVer release prompts.
- GH-485: Document --triage-json container shapes, per-entry schema fields, and copy-pasteable JSON example in scar_miner.py closeout --help, align 12_request_history_ledger.md, and add end-to-end hermetic CLI test coverage.
- GH-477: Store Makeflow scars as per-scar JSON files, add the deterministic make build-scars compiler with drift checks, update scar docs, and add 19 hermetic tests.
- GH-444: Fix case-insensitive remote branch matching and add live origin head queries for Pure Git tickets. Add opt-in bare-repo claim refs (tracker.enableRemoteClaims) and ignore .workflow/locks/.
- GH-432: Add synthetic scar SCAR-TEST-50 (SCAR-TEST-0050) for vacuous false-green negative tests. Compile SCAR-TEST-0050.json, update TDD and Pillar 2 manuals, and add hermetic contract tests.
- GH-469: Add 22 MIT-attributed Julia synthetic scars, Idiomatic Design Defaults and memory-safety guidance in julia.md, and hermetic contract tests.
- GH-461: Add 25 Bash synthetic scars, 62 Idiomatic Design Defaults in bash_shell.md, and hermetic contract tests.
- GH-506: Add deterministic generated-artifact conflict fast path with sync.deterministicArtifacts, rebuild-artifacts, and four-check relock-artifacts in lib/gates/artifact_relock.py. Update scars, config docs, API docs, and 30 hermetic tests.
- GH-471: Add 28 vetted CC-BY-3.0 GDScript synthetic scars, expand gdscript_godot.md with idiomatic defaults and lookup links, and add hermetic contract tests.
- GH-454: Rename SQL guide to polyglot/sql.md, add 20 Standard SQL synthetic scars and idiomatic defaults, and add hermetic contract tests.
- GH-449: Add 47 vetted Python synthetic scars and rebuild scars_registry.db. Expand polyglot/python.md with 68 Idiomatic Design Defaults and add 8 hermetic contract tests.
- GH-507: Store all 683 upstream scars as per-scar JSON under skills/makeflow/data/scars_upstream/, compile scars_registry.db completely from JSON, and simplify rebuildCmd to make build-scars.
- GH-527: Add scars.includeDormant config option (default true) and MAKEFILE_WORKFLOW_SCARS_INCLUDE_DORMANT across lib/config/, lib/scars/query.py, and mcp/server.py while keeping graduated scars excluded.
- GH-521: Add configurable three-mode SCAR-TOOL-16 output-limit guard across PreToolUse and MCP, active bundled SCAR-TOOL-0016 FTS5 recall, and synchronized documentation.
- GH-525: Add MIT Semgrep rule packs, offline static runner, missing-semgrep scar prose fallback, unified setup-venv, SessionStart install UX, and two graduated seed rules.
- GH-526: Add session-wide Target 90 scar automation evaluation in lib/scars/automation.py, scars.automationExposureThreshold config and telemetry rollup, and four-digit SQLite citation filtering.
- GH-528: Add user Semgrep rule directories, Registry and Pro rulesets, four-tier auto-discovery, language-safe external rule scoping, and system library discovery CLI.
- GH-538: Add parallel test execution and GitHub Actions CI speedup benchmark study in `notes/parallel_test_ci_study.md`.
- GH-553: Add bundled Python synthetic scar SCAR-LANG-PYTHON-ARCH-0003 for PEP 420 namespace package shadowing in virtual environments.
- GH-546: Codify universal scar SCAR-SH-04 (SCAR-SH-0004) for Makefile double-dollar escaping in shell and CI commands across JSON, SQLite, Tier 1 docs, and tests.
- GH-548: Add zero-dependency stdlib parallel unittest runner (lib/test_runner.py, scripts/run_tests.py) and wire Makefile test: with JOBS ?= auto.
- GH-534: Add interactive Target 90 scar automation authoring (automate-plan and author-rule) with three-tier Semgrep storage and rollback. Support scrubbed MIT Semgrep rules and examples in upstream-submit.
- GH-497: Add Database Migrations reference manual, Target 15 manifest routing in lib/reference_manuals.py, 16 universal migration scars (SCAR-SCHEMA-0001..0010, SCAR-DB-0001..0006), rebuilt scars_registry.db, and hermetic contract tests.
- GH-499: Add SQLite child-dialect support, polyglot guide, and 23 curated SQLite scars in scars_registry.db with dynamic language parity checks.
- GH-498: Add PostgreSQL child-dialect registration, polyglot guide, and 26 synthetic scars compiled into skills/makeflow/data/scars_registry.db.
- GH-327: Add SCAR-SYS-09 and Python SQLite scar SCAR-LANG-PYTHON-SYS-0006 covering parallel worker SIGTERM broadcast and multithreaded subprocess shutdown.
- GH-520: Add per-query scar relevance feedback, schema v2 telemetry persistence, Target 90 keyword preview comments, and maintainer keyword-feedback aggregation.
- GH-450: Add JavaScript idiomatic design defaults, 40 synthetic scars, rebuilt scars_registry.db, and hermetic contract tests.
- GH-452: Add Go idiomatic design defaults in skills/makeflow/references/polyglot/go.md, 38 vetted Go synthetic scars under skills/makeflow/data/scars/go/, rebuilt scars_registry.db, and 8 hermetic contract tests in tests/test_go_scars.py.
- GH-453: Add Rust Idiomatic Design Defaults, 31 vetted Rust synthetic scars, rebuilt scars_registry.db, and 9 hermetic contract tests in tests/test_rust_scars.py.
- GH-463: Add 35 Ruby synthetic scars, idiomatic Ruby defaults, Ruby BaseScript pattern, and 8 hermetic contract tests.
- GH-451: Add 35 TypeScript synthetic scars, idiomatic defaults in typescript.md, rebuilt scars_registry.db, and 9 hermetic contract tests.
- GH-455: Add 38 vetted C synthetic scars, C Idiomatic Design Defaults and permissive links in c.md, rebuilt scars_registry.db, and 9 hermetic contract tests in tests/test_c_scars.py.
- GH-457: Add 45 Java synthetic scars, expand java.md with 64 idiomatic defaults, rebuild scars_registry.db, and add 9 contract tests.
- GH-460: Add 32 pure C# synthetic scars, C# idiomatic defaults in csharp.md, one-way dotnet -> csharp dialect inheritance, and dotnet.md companion scaffold.
- GH-462: Add 37 vetted Swift synthetic scars, compiled scars_registry.db, expanded polyglot/swift.md defaults, Swift linter hint, and 10 hermetic contract tests.
- GH-578: Add 32 vetted .NET synthetic scars, expand polyglot/dotnet.md with BaseScript and Idiomatic Design Defaults, rebuild scars_registry.db, and add 11 hermetic contract tests in tests/test_dotnet_scars.py.
- GH-459: Add 42 Scala synthetic scars, rebuilt scars_registry.db, expanded scala.md with BaseScript and 65 idiomatic defaults, and 10 hermetic contract tests.
- GH-458: Add 58 Apache-2.0 Kotlin synthetic scars and rebuild scars_registry.db. Expand kotlin.md with static analysis, BaseScript, 72 idiomatic defaults, 7 links, and 8 contract tests.
- GH-456: Add 50 C++ synthetic scars, C++20 BaseScript pattern, 74 idiomatic defaults in cpp.md, rebuilt scars_registry.db, and 8 contract tests.
- GH-466: Add 54 Perl synthetic scars, expand polyglot/perl.md with idiomatic defaults and BaseScript, rebuild scars_registry.db, and add Perl scar contract tests.
- GH-465: Add 54 vetted Elixir synthetic scars, Runner script pattern, 72 idiomatic defaults in elixir.md, docs/polyglot.md update, rebuilt scars_registry.db, and hermetic contract tests.
- GH-464: Add 58 vetted PHP synthetic scars, BaseScript pattern, 64 Idiomatic Design Defaults in php.md, rebuilt scars_registry.db, and 8 hermetic contract tests.
- GH-590: Add per-ticket Post-Commit Autopilot mode from Target 50 through Target 90 with verified human opt-in and fail-closed disarm.
- GH-593: Add background CI and bot quiescence watcher (scripts/wait_ci.py), PreToolUse schedule-polling guard (lib/guards/schedule_poll_guard.py, guards.schedulePollMode), and universal scar SCAR-TOOL-0024.
- GH-594: Add lib/history_ledger.py, scripts/history_ledger.py, and changelog.py show-unreleased to avoid full-file Target 90 ledger reads.
- GH-597: Add opt-in supervisor auto-remediation for adversarial-critic blockers and recommended NBOs with default off and JSON comment in .workflow/config.json.example.
- GH-601: Automate five Python and shell scars via offline MIT Semgrep rules and live git show guard.
- GH-609: Add sync-plan Make target and CLI subcommand, boolean review.mirrorArtifact config (default true), turn-boundary sync-plan recognition, and refined Target 30 SCAR-PROC-0160 read guidance.
- GH-610: Add read-only workflow_repo_grep MCP tool backed by git grep with neutralized config, strict LF splitting, path guards, and Target 15 grep-first discipline.
- GH-470: Add 57 Lua synthetic scars across 14 categories, rebuild skills/makeflow/data/scars_registry.db, expand skills/makeflow/references/polyglot/lua.md with Runner pattern and 72 idiomatic defaults, and add tests/test_lua_domain_scars.py.
- GH-472: Add 56 Nim synthetic scars, Nim 2.x strict flags, six-stage Runner pattern, idiomatic defaults, docs/polyglot.md sync, and contract tests.
- GH-467: Add 37 vetted PowerShell synthetic scars, six-stage Runner pattern, 69 Idiomatic Design Defaults, permissive lookup links, and hermetic contract tests.
- GH-468: Add 47 vetted R synthetic scars, Runner pattern, 72 idiomatic defaults in r.md, docs/polyglot.md sync, and hermetic contract tests.
- GH-473: Add 24 BSL-1.0 D synthetic scars, rebuild scars_registry.db, expand dlang.md with BaseScript and 63 defaults, and add contract tests.
- GH-474: Add 34 Odin synthetic scars, rebuild scars_registry.db, expand odin.md with Runner and 64 defaults, sync docs/polyglot.md, and add tests.
- GH-475: Add 37 vetted Haxe synthetic scars, BaseScript pattern, idiomatic defaults in haxe.md, docs/polyglot.md sync, and hermetic contract tests.
- GH-641: Add configurable cross-platform audio alerts with six CC0 MP3 sounds, lib/alert_sound.py, scripts/play_alert.py, and fail-open PreToolUse and Stop hook triggers.
- GH-640: Shard GitHub Actions CI across 4 parallel matrix runners using scripts/run_tests.py --shard, add Makefile test-shard, and scrub GNU Make variables in TEST_ENV.
- GH-579: Backfill Testable Script Pattern in five CLI polyglot guides, link all 27 CLI guides from Reference 14, and enforce exhaustive partition checks.
- GH-668: Add .github/dependabot.yml for grouped daily pip updates and weekly GitHub Actions updates, contract tests in tests/test_setup_venv.py, and a local upgrade note in README.md.
- GH-661: Add incremental tree-SHA delta auditing for Round 2+ reviews, ephemeral review ref cleanup, incremental config keys, and auditScope metadata.
- GH-663: Separate autopilot_deferred regrets from human axis2, isolate unscoped scar_id=None rollups, add automation-candidates and deferred-regrets commands, and emit make finish telemetry hints.
- GH-679: Add duration-weighted LPT test sharding, optional JSON timing manifests (--timings-file and --write-timings), Makefile TIMINGS_FILE and update-test-timings wiring, and baseline tests/test_timings.json.
- GH-191: Add scripts/manage_scars.py and lib/scars/manager.py for editor-based CRUD, strict validation, atomic deletion, and weighted FTS5 search on local SQLite scar databases.
- GH-680: Add core Scar Pack manifest schema, packs configuration cascade, opt-in discovery, precedence stacking, polyglot ticket-scoped activation, and Target 15 validation in lib/packs/ and lib/config/.
- GH-665: Upgrade 16 bundled scars to 15 offline Semgrep YAML rules and one AST check, rebuild scars_registry.db, and fix surfaced repo defects.
- GH-687: Add ci.humanCommentPolicy, surface human PR comments and review bodies, disarm autopilot on unreviewed notes, and gate Target 80 merge freshness.
- GH-681: Add per-scar version scope schema, auto-mounted Scar Pack SQLite registries, and auto-mounted pack Semgrep rules with strict or advisory enforcement.
- GH-693: Enforce SCAR-LANG-PYTHON-ARCH-0003 missing __init__.py checks during --repo-root Git-diff ast-lint scans, exempt legacy directories, and normalize symlink paths in check_missing_package_init().
- GH-690: Add universal scars SCAR-API-0011, SCAR-DATA-0015, and SCAR-DATA-0016, rebuild scars_registry.db, and raise deferred-regret summary cap to 300 chars.
- GH-673: Enforce SCAR-SH-0001 via PreToolUse and MCP inline script guard (lib/guards/inline_script_guard.py, guards.inlineScriptMode) and retire SCAR-TOOL-0007 as a [RETIRED] tombstone.
- GH-682: Add custom Scar Pack gates, Target 40 critic rubric anchoring, sealed compliance and advisory reports, Target 15 hints, and Target 90 pack feedback.
- GH-702: Add pre-regression auto fast-forward, detached worktree trial-merge fallback, Target 20 prepare-sync support, sync config toggles, and sealed regression receipt sync metadata.
- GH-683: Add Scar Pack CLI (scripts/scar_pack.py), watchlist freshness engine (make check-pack-freshness), MIT embedded C template pack, and docs/scar-packs.md.
- GH-672: Add CI and parallel testing manual 15, conditional manifest routing, 24 polyglot Parallel Test commands, and four bundled universal scars.
- GH-312: Add GitLab Community Edition forge and issue tracker providers (GitLabClient, GitLabForgeProvider, GitLabTrackerProvider, GL-<iid>) and generalize governance modules for dynamic forges.
- GH-383: Add optional visual verification subsystem study in notes/visual_verification_study.md and raise local regression timeout to 600s in .workflow/config.json.
- GH-703: Add default-deny sanitize_pack_gate_env() helper and operator-controlled gateEnvAllowlist configuration for custom Scar Pack gates while blocking pack.json self-grants.
- GH-305: Add OpenProject API v3 ticket tracker support with OP-<N> IDs, reusable stdlib HTTP client, tracker.options config, TrackerScript CLI, tests, and docs.
- GH-620: Add first-class applications support for Scar Packs and MCP queries, five core MCP scars, opt-in packs/blender-mcp/, and examples/packs/application-mcp-template/.
- GH-652: Add optional public-domain NIST SP 800-218 compliance Scar Pack under packs/nist-ssdf/. Include Semgrep rules, two gates, 12 scars, rubric, docs, and 18 tests.
- GH-705: Serialize host-wide make test and verify-regression runs with a UID-scoped /tmp atomic lock directory, CLI wrapper, non-recursive Makefile _test-body, and testing lock config keys.
- GH-785: Add deterministic Target 15 stack detector (lib/stack_detect.py, scripts/detect_stack.py, detect-stack) with directory collapsing and advisory Scar Pack suggestions.
- GH-830: Add centralized zero-LLM documentation reference freshness tracker (lib/doc_refs, scripts/doc_refs.py, .workflow/doc_references.json, SQLite store, standards revision tracking, and docs).
- GH-787: Add Layer 2 frameworks guide registry, SCAR-FW ontology and query isolation, Target 15 framework_manuals wiring, docs/frameworks.md, and reusable contract test helpers.
- GH-784: Add make cancel workflow target, terminal CANCELED ticket status, PreToolUse human confirmation guard, governance registry parity, docs, and 19 hermetic tests.
- GH-788: Add Layer 2 React guide, react-dom detection, docs/frameworks.md entry, 35 MIT-sourced SCAR-FW-REACT-* scars, rebuilt SQLite registry, and contract tests.
- GH-859: Add secret-safe MCP server detection to detect-stack across nine project config paths and opt-in --include-user-mcp-config for application_mcp Scar Pack matching.
- GH-627: Add optional Playwright MCP Scar Pack with 14 compiled scars, offline Semgrep rules, critic rubric, docs, and hermetic tests.
- GH-651: Add opt-in OpenSSF and MITRE CWE Top 25 compliance pack at packs/openssf-cwe/ with CWE Semgrep rules, fixtures, optional gates, 12 scars, and docs.
- GH-857: Support a structured Target 50 ask_question commit and autopilot picker with Stop hook enforcement. Keep non-T50 pause gates and anti-bundling guards fail-closed.
- GH-831: Add optional NIST SP 800-218A SSDF GenAI compliance pack at packs/nist-ssdf-ai/ with Semgrep rules, stdlib gates, twelve scars, critic rubric, tests, and docs.
- GH-861: Support multiple user-global MCP config paths per agent in AgentPathRegistry and McpConfigDetector. Scan secondary Claude Code and Google Antigravity configs with realpath deduplication and secret safety.
- GH-628: Add optional Chrome DevTools MCP Scar Pack with 14 compiled scars, 2 offline Semgrep rules, critic rubric, docs, and hermetic tests.
- GH-850: Add Grok Build runtime support, pure-Python hook and transcript bridge (lib/grok_hook_bridge.py and scripts/grok_hook.py), adapters/grok/ bundle, and self-hosted .grok-plugin/ marketplace manifests.
- GH-789: Add Layer 2 Next.js framework guide, FRAMEWORK_GUIDE_BY_KEY and docs/frameworks.md wiring, 36 vetted permissive-licensed SCAR-FW-NEXTJS-* synthetic scars in skills/makeflow/data/scars_registry.db, and hermetic contract tests.
- GH-647: Add optional Apache-2.0 TigerBeetle TigerStyle compliance Scar Pack under packs/tigerstyle/ with Semgrep rules, deterministic gates, 12 scars, critic rubric, docs, and tests.
- GH-868: Add a third Target 50 ask_question pause option for /compact and /model. Extend fail-closed decline matching, Stop hook wording, docs, adapters, and tests.
- GH-860: Add greenfield classification, live registry catalog queries, detect-stack Makefile catalog flags, and Target 15 stack discovery wizard documentation.
- GH-873: Add unified static-check runner in lib/guards/static_receipt.py and seal .workflow/state/30_static_receipt.json to skip duplicate test-static runs on unchanged trees.
- GH-793: Add Node.js Layer 2 framework guide, .nvmrc stack detection, docs/frameworks.md row, 36 MIT-licensed SCAR-FW-NODEJS-* synthetic scars, rebuilt scars_registry.db, and hermetic contract tests.
- GH-631: Add optional Docker MCP scar pack under `packs/docker-mcp/` with 14 scars, 5 Semgrep rules, fixtures, rubric, docs, and 6 tests.
- GH-650: Add opt-in Google Style Guides compliance pack under packs/google-style/ with 28 Semgrep rules, 14 CC-BY-3.0 scars, critic rubric, optional linter gate, and tests.
- GH-878: Add lib/simple_english.py to enforce Simple English across archaeology receipts, plans, critic reviews, and review chat templates. Frontload Simple English rules and remove the Target 45 sentence cap.
- GH-883: Add framework-scoped bundled MIT Semgrep rules, stack_detect scoping, React and Next.js starter rules with fixtures, rebuilt scar database, and updated docs.
- GH-885: Add declarative data-only toolGuards to Scar Pack pack.json manifests with pure-Python ReDoS validation, bidirectional scar linkage, scoped mounting, and non-weakening PreToolUse hook evaluation.
- GH-653: Add optional Airbnb JavaScript Style Guide compliance pack under packs/airbnb-js/ with 14 Semgrep rules, 12 MIT scars, ESLint gate, rubric, docs, and tests.
- GH-886: Add framework and pack enforcement hints, pack JSON-plus-rebuild graduation CLI support, pack candidate ranking, and standalone interactive application_mcp exposure telemetry.
- GH-797: Add FastAPI Layer 2 guide, wiring, and 36 vetted SCAR-FW-FASTAPI-* scars. Add two MIT Semgrep rules, rebuilt SQLite registry, and contract tests.
- GH-914: Add compact arm-autopilot runbook and fail-closed composite Post-Commit Autopilot targets (autopilot-commit-push, autopilot-land, autopilot-finalize) with PreToolUse guards and 21 hermetic tests.

### Changed

- GH-317: Decompose `lib/config.py` into `lib/config/` and `lib/scars_db.py` into `lib/scars/`, and group gates and guards into `lib/gates/` and `lib/guards/`. Upgrade recursive `lib/docgen.py`, anchor `PLUGIN_ROOT`, and sync governance registries and API docs.
- GH-376: Fall back to sibling `transcript_full.jsonl` in `lib/transcript_audit.py` when `GENERIC.content` is truncated in `transcript.jsonl`.

- GH-219: Configure `.git/info/exclude` during `init-makefile` in `scripts/workflow_gates.py` and refresh `.workflow/state/Makefile` in `scripts/session_start.py`.
- GH-219: Route `workflow_advance_target` in `mcp/server.py` through GNU Make and enforce `lib/turn_boundary.py` across shell and Make transitions.
- GH-211: Load `serverInfo.version` dynamically from `./plugin.json` in `mcp/server.py`.
- GH-211: Set author metadata in `./plugin.json` to Mark Hedges.
- GH-211: Align hook and MCP commit gates on `docs(changelog):`, `docs(release):`, `chore(release):`, and `docs(scars):`.
- GH-224: Change terminal titles to start with the bare directory name and trailing slash instead of the project name.
- GH-212: Clarify optional query description when callers provide filters in workflow_query_scars MCP schema.
- GH-275: Extract shared Python file discovery into lib/python_files.py and generalize lib/static_check.py with --repo-root, adaptive root scanning, and external linter --extend-exclude parity.
- GH-213: Extract Git safety, hosting discovery, and CI polling from mcp/server.py into lib/git_safety.py and lib/ci_polling.py.
- GH-204: Extract PreToolUse guard logic into lib/pre_tool_guard.py with PreToolGuardScript and add stdin injection to BaseScript.
- GH-203: Extract SessionStart hook logic into lib/session_start.py with SessionStartScript and reduce scripts/session_start.py to a thin BaseScript wrapper.
- GH-209: Decompose lib/scars_db.py and sync_synthetic_scars.py into three single-purpose BaseScript CLIs, lib/scar_metadata.py, lib/scar_subagent.py, and read-only JSON-only subagents.
- GH-274: Decompose lib/workflow_gates.py into seven cohesive domain modules and unify GateFailure in lib/reflex.py.
- GH-319: Bundle path-resolution context into frozen PathContext across lib/agent_paths.py, lib/config.py, lib/scar_locations.py, lib/scars_db.py, lib/scar_miner.py, and mcp/server.py.
- GH-341: Classify FROM-omitted pause-gate exits structurally and require explicit FROM= on nine overloaded recovery edges into T30, T60, and T70 (lib/turn_boundary.py, lib/pre_tool_guard.py, lib/workflow_gates.py).
- GH-355: Replace `models` config with six-role `workers` mode and model settings across `lib/config.py`, `lib/session_start.py`, `mcp/server.py`, manuals, and adapters.
- GH-330: Trim `rules/AGENTS.md` and `skills/makeflow/SKILL.md` below 24,000 bytes, add `agents-budget` gate in `lib/plugin_gates.py`, and run `agents-budget` and `validate` inside `Makefile` `test`.
- GH-356: Replace language specification directory pointers in `rules/AGENTS.md`, `skills/makeflow/SKILL.md`, and `04_six_pillars_adversarial_review.md` with a concise inline language rule.
- GH-368: Migrate `agents/socratic-probe-writer.md` to the inline `Be brief.` language rule, move it to `OPEN_ENGLISH_INLINE_RULE_TARGETS`, and mark `skills/makeflow/references/resources/language/english/` as optional in `README.md`.
- GH-344: Shorten `README.md` to 125 lines, fix stale claims, audit public docstrings across 28 modules, and harden core prompts and `SCAR-PROC-159` for automatic documentation sync.
- GH-357: Remove internal `synthetic-scar-importer` and `socratic-probe-writer` subagents and subprocess scripts, preserve overridden prose on upstream sync hash changes, and rewrite `docs/scar-maintenance.md`.
- GH-349: Propagate structured GateFailure objects from lib/state_machine.py through lib/workflow_gates.py and lib/parking_gates.py and delete prose scraping in lib/trial_merge.py.
- GH-388: Replace Markdown approval markers with canonical approvals.json in lib/approval_state.py, persist canonical 70_bot_triage.json during parking, and return compact JSON from workflow_get_state.
- GH-397: Graduate hook-enforced prose in rules/AGENTS.md and adapters, add Target 15/20/40 anti-anchoring rules, and add Target 45 live Socratic cross-examination notes.
- GH-418: Restrict ss_id usage to import, sync, and maintenance only. Remove ss_id from scars_fts, runtime queries, shadowing, session reminders, and metadata keywords.
- GH-447: Move Section 4 polyglot BaseScript and Runner examples into five matching polyglot guides, add a Rust runner example, and update coupled tests.
- GH-492: Replace hardcoded Tier 1 spoke scar count in tests/test_cross_agent_compatibility.py with dynamic bidirectional parity validator lib/scars/spoke_parity.py and 12 hermetic SCAR-TEST-50 tests in tests/test_tier1_spoke_parity.py.
- GH-494: Split combined polyglot guides into 28 1:1 language files, add Bash scaffold, and wire companion-language expansion.
- GH-484: Consolidate nineteen legacy five-adapter parity loops in tests/test_cross_agent_compatibility.py onto shared six-adapter constants including OpenCode.
- GH-500: Slim workflow_query_scars MCP payloads to compact JSON with essential fields plus title, slim alreadyLoaded reminders, and opt-in includeMetadata.
- GH-502: Decompose monolithic tests/test_cross_agent_compatibility.py into shared tests/cross_agent_helpers.py, nine domain-scoped tests/test_compat_*.py suites, and tests/test_cross_agent_decomposition.py with Makefile test-compat discovery.
- GH-523: Deduplicate SQLite scar graduation and lifecycle writes into lib/scars/indexing.py, re-export via lib/scars/db.py, override SCAR-ARCH-0001, and rebuild scars_registry.db.
- GH-531: Rename scar lifecycle 'graduated' to 'automated', add 'hybrid' state, transition SCAR-TOOL-0016 and Semgrep seed scars, and keep legacy compatibility.
- GH-549: Remove duplicate CI test steps, pin ruff and semgrep in requirements-dev.txt, cache .venv, deduplicate test-semgrep, and add mcp/__init__.py.
- GH-550: Consolidate 11 bundled MaintainScarsScript pending checks into one contract test and AST anti-duplication guard in tests/test_build_scars_db.py.
- GH-541: Standardize remaining Makeflow graduate CLI subcommands, library APIs, closeout receipts, docs, and tests to automate and automation. Preserve upstream graduation_status ingestion and legacy SQLite row migration.
- GH-501: Audit and expand happy-path FTS5 keywords across 122 Python, Bash, Julia, and GDScript scars, rebuild skills/makeflow/data/scars_registry.db, and extend hermetic recall and precision tests.
- GH-522: Remove the default 25-row scars.queryLimit cap in favor of unlimited results. Require focused query keywords on T15 through T40 MCP scar calls.
- GH-540: Standardize all 74 Tier 1a process scars, derived upstream scar prose, references, docs, and tests to 4-digit scar IDs and rebuild scars_registry.db.
- GH-585: Default ScarContractSpec min_keywords to 1 and max_keywords to None in tests/scar_contract_helpers.py, update its docstring, and add unit tests for default and explicit keyword bounds.
- GH-602: Transition bundled SCAR-GIT-0018 lifecycle to hybrid with enforced_by guard references, rebuild skills/makeflow/data/scars_registry.db, and extend unit tests.
- GH-586: Enrich happy-path keywords on 777 sparse Makeflow scars, clarify SCAR-TOOL-0016 bounds, rebuild scars_registry.db, and remove five legacy 10-keyword test caps.
- GH-666: Add dynamic BM25 column weighting and high-signal quorum preference in lib/scars/query.py, prune noisy keywords in 26 bundled scars, and rebuild scars_registry.db.
- GH-607: Review docs, add no-warranty clauses to README.md and LICENSE, add per-field comments to .workflow/config.json.example, and allowlist keys in _normalize_review_config.
- GH-686: Eliminate redundant test, Semgrep, static-analysis, validation, and CI runs across Makefile, Target 50, Target 90, relock-nbo-remediation, and push triggers.
- GH-834: Acquire the per-host make-test lock in Target 75 trial-merge outside regressionTimeoutSeconds. Align MCP advance timeouts with testLockWaitSeconds and share lock helpers in lib/concurrency_gate.py.
- GH-783: Split hook alert policy from playback, use a supervisorConversationId Stop allowlist, isolate test alerts, and upgrade DECSCNM flash pulses.
- GH-711: Split slow hook, Semgrep, and state machine test suites into ten modules, refresh test timings, and expand CI to 6 LPT shards.
- GH-907: Split critic protocol into 04_critic_protocol.md, deduplicate core manuals in Simple English, and cut critic Turn 1 load by 38,232 bytes.

### Fixed

- GH-211: Route feature commits touching `CHANGELOG.md` to Target 50 instead of Target 90.
- GH-217: Allow `ci.quiescenceSeconds=0` and `MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS=0` across hooks, configuration loaders, and `workflow_poll_ci`.
- GH-216: Run MCP server tests through the `unittest` runner in `make test-mcp` and CI workflows, and split `TestMcpServer` into discrete methods.
- GH-237: Align .claude-plugin/plugin.json, .codex-plugin/plugin.json, and MCP fallback version to 0.0.1.
- GH-235: Resolve outer ancestor PTY and emulator hints before TERM=dumb, simplify title formats without backticks, and reset titles on finish.
- GH-248: Bypass Target 60 push pause in Pure Git Mode and align Target 80 squash-merge `git branch -D` cleanup with SCAR-GIT-25.
- GH-243: Preserve pre-subcommand `--repo-root` and `--lock-dir` flags and default to `os.getcwd()` across `local_tickets`, `workspace_mutex`, and `terminal_title` CLI runners.
- GH-244: Stage and validate only the 13-item runtime plugin allowlist in Makefile and install.sh, excluding repository artifacts and Python bytecode.
- GH-260: Enforce Simple English rules and exit code 2 in `lib/changelog.py` without legacy exemptions, and require `make test` before Target 90 commits.
- GH-258: Sanitize MAKEFLAGS, GNU Make recursion flags, and Makeflow exports in child regression, TDD, and Make advance subprocesses.
- GH-257: Anchor receipt hosting mode detection in lib/commit_msg.py and lib/workflow_gates.py to ignore prose quotes.
- GH-240: Persist structured ticket JSON in lib/ticket_state.py, remove Markdown regex scraping, deduplicate terminal titles, and codify SCAR-ARCH-10.
- GH-263: Restrict numeric fallback in WorkspaceMutex.is_session_active to bare ASCII digits so explicit ticket prefixes never cross-match.
- GH-245: Adapt synthesized ast-lint and AstScrubScript to external Python consumer layouts, and document BaseScript SCAR-AST-01 compliance in Reference 14.
- GH-249: Replace raw Git index copying with ephemeral native plumbing in lib/git_index.py, and surface Make stderr diagnostics.
- GH-247: Replace literal zero-tool wakeup rule in Reference 04 and SCAR-PROC-89 with bounded Target 42 entry.
- GH-269: Isolate tests/test_hooks.py and tests/test_pre_tool_guard.py from live active_subagent.json, 99_next_action.md, host HOME, and MAKEFILE_WORKFLOW_* variables.
- GH-271: Canonicalize bare numeric, hash, and prefixed ticket IDs in lib/ticket_state.py and WorkflowGatesScript intake and release paths.
- GH-279: Strip POSIX backslash-newline continuations in lib/shell_safety.py, preprocess redirection guards, and detect CLI entry-card writes in lib/turn_boundary.py.
- GH-242: Isolate external consumer repositories from Makeflow governance toolchain hashes, git diff checks, and shell self-modification guards in lib/tdd_guard.py and scripts/pre_tool_guard.py.
- GH-290: Verify CORE_GOVERNANCE_FILES against sealed witness-red toolchain hashes in lib/tdd_guard.py instead of HEAD-relative git diffs.
- GH-304: Store tiered scars in ordered SQLite databases with lib/scar_locations.py, --id overrides, and namespace-safe shadowing.
- GH-331: Anchor SCAR-TEST-12 toolchain hashing to the executing plugin, seal plan-scoped workspace governance exemptions, and harden direct write and plugin-cache guards.
- GH-316: Prevent same-turn denied-call pause-gate turn lockouts and T90 spoofing, clarify bundling denial messages, and add stage manual reminders.
- GH-325: Prevent release-intake from resetting active or completed terminal titles, and format finished titles with DONE in make finish.
- GH-336: Fix AgySubagentRunner.build_command() to place --agent ahead of attached --print=<prompt>.
- GH-337: Split Target 15 BDD prompt so unset or ask asks for this turn's mode and a save choice, and concrete preferences run directly.
- GH-328: Guard `os.getcwd` and relative `os.path.abspath` calls across MCP servers, config, scars, hooks, and CLI utilities against deleted working directories.
- GH-362: Restore bundled `SCAR-GIT-0018` with merged upstream improvements, document `override_notes`, and verify `raw_hash` dynamically with `compute_raw_fields_hash`.
- GH-366: Move `agents/synthetic-scar-importer.md` to `OPEN_ENGLISH_INLINE_RULE_TARGETS` in `tests/test_cross_agent_compatibility.py`.
- GH-384: Parse database connection targets in lib/db_safety.py so local queries, heredocs, and inline scripts mentioning production stay allowed while production targets stay blocked.
- GH-322: Enforce fresh chat context before ask_question in PreToolUse and codify two-class plain-chat vs ask_question rules in AGENTS.md, SCAR-HCI-08, and manuals.
- GH-411: Disable terminal title writes during Makefile tests and patch set_terminal_title in the Target 90 state machine gate test.
- GH-434: Prevent maintain_scars.py finalize from mutating unchanged scars rows and update _FRAMEWORK_RULES to match canonical SCAR-LANG-* and tier-scoped scar IDs.
- GH-442: Isolate host Git config in Makefile TEST_ENV and disable commit.gpgsign across all 21 temporary Git test suites.
- GH-448: Disable GPG commit signing on ephemeral detached worktree trial-merge commits in lib/gates/trial_merge.py with hermetic global and local signing tests.
- GH-514: Remove the 500-file repo-tree threshold wall, simplify unfiltered counts, use on-demand countOnly and pathPrefix exploration at Target 15, and update SCAR-PROC-0023.
- GH-509: Accept zero-NBO chat notices with trailing pause-gate prose on Target 42 and Target 45 while keeping non-empty NBO validation strict.
- GH-505: Tighten the docker framework regex in lib/scars/metadata.py, clean stale upstream docker tags, and rebuild skills/makeflow/data/scars_registry.db.
- GH-537: Expose polling timing metadata from workflow_poll_ci and bind Target 70 schedule timers to ci.pollIntervalSeconds.
- GH-547: Move TICKET_JSON_FILENAME to leaf lib/active_state.py to break the cold-import cycle with lib/config and add cold-import regression tests.
- GH-565: Restore active ticket terminal titles after ask_question via direct TTY probing, PreInvocation, PostToolUse, and SessionStart hooks.
- GH-563: Fix PreToolUse adapter manifest root detection and remove 28-language from .claude-plugin and .codex-plugin manifests.
- GH-571: Key closeout scar exposures by (scar_id, source_tier) in lib/scars/closeout.py and resolve colliding tiers in lib/scars/telemetry.py with 10 hermetic tests.
- GH-605: Isolate state_dir in Git guard test calls across test_provider_decoupling.py, test_git_safety.py, and test_mcp_server.py and add armed-autopilot isolation and AST invariant tests.
- GH-603: Add bounded subprocess timeouts and TimeoutExpired handling to GitHubForgeProvider GraphQL polling and REST branch-protection fallback requests.
- GH-611: Add stopword filtering, short-token prefix cutoff, tiered FTS5 quorum matching, and concise keyword guidance in workflow_query_scars to prevent AND-to-OR blowups.
- GH-633: Add host-wide atomic slot pools (lib/concurrency_gate.py), hardware-scaled Semgrep CPU and timeout budgets, coordinated test-runner worker tokens, and single-pass Semgrep rule validation during make test.
- GH-637: Preserve standard Target 42 and Target 45 review summary display under every review.autoRemediate mode with active-round NBO scoping.
- GH-642: Launch Semgrep via subprocess.Popen under a scoped SignalTrap. Terminate and reap children before slot release and restore prior OS signal handlers.
- GH-657: Suppress spurious audio alerts from workflow workers, direct test runs, and zero-USER_INPUT subagent Stop races.
- GH-658: Guard run_workflow and swarm calls behind mandatory turn-local ask_question confirmation in lib/guards/fanout_guard.py, add SCAR-TOOL-0025, and sync rules and docs.
- GH-677: Replace hardcoded actions/setup-python@v5 and actions/cache@v4 assertions in tests/test_setup_venv.py with pinned major-version floor and 40-character lowercase SHA validation.
- GH-692: Fix background-task and Target 90 finish audio alerts, add rolling JSONL alert logging, and flash the originating PTY.
- GH-709: Disable the CI host pool with MAKEFLOW_NO_HOST_POOL, cap ParallelTestRunner worker threads to host pool size, and guard PTY flash reverse-video writes against SIGTERM races.
- GH-780: Unify Target 50 autopilot arming via arm-autopilot before git commit. Remove late AUTOPILOT=1 arming, block bundled arm-autopilot commits, and sync docs and tests.
- GH-781: Allow Target 70 Post-Commit Autopilot to stay armed on resolved Accept findings after verified t70RemediationBounces and green CI. Keep Round 1 Accept findings fail-closed.
- GH-839: Remove PreToolUse ask and force_ask audio alerts and terminal flashes so only allowed ask_question and question calls play alerts.
- GH-843: Resolve concrete PTY device paths before detached terminal flashes and reject session-relative /dev/tty across start_new_session using POSIX path normalization.
- GH-844: Isolate ParallelTestRunner worker temporary directories under one per-run TMPDIR and delete it across normal exit, --failfast, exceptions, and signal interrupts.
- GH-846: Wait for full POSIX child process-group exit via os.killpg polling and SIGKILL escalation before releasing slot-0.lock across host-locked paths. Wrap vr_proc cleanup in try/finally.
- GH-877: Gate static receipt caching on active tickets and unlink idle regular-file 30_static_receipt.json orphans during Target 10 intake.
- GH-884: Fix SCAR-FW-* and bundled SCAR-PACK-* telemetry drops, align pack-bundled and pack-local tiers, and replace unsafe --tier custom pack automation hints.
- GH-889: Remove undeclared top-level keys from SessionStart stdout and keep manual breadcrumbs inline. Add 6 hermetic five-hook protojson schema tests with allow_nan=False.
- GH-916: Emit MCP 2026-07-28 resultType and cache hints in mcp/server.py with McpSessionState negotiation, preserving legacy envelopes and adding four hermetic tests.

### Removed

- GH-536: Remove legacy ~/.gemini/config/makeflow.json fallback so every agent loads one canonical <agent_plugin_data>/config.json file.
- GH-847: Remove deprecated map_to_agy_tier helper and agyModelTiers config field so workers.<role>.model strings pass through verbatim with inherit default.

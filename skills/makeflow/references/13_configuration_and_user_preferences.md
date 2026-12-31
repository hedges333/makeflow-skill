# 13. Configuration and User Preferences

This manual explains how users assign custom AI models and review limits in their local environments without editing shared plugin files.

## 1. Portability Design

Different teams use different AI providers, API keys, and cost budgets. For that reason, `./agents/*.md` files omit hardcoded `model:` fields. Each user sets local preferences through JSON configuration files or environment variables.

## 2. Configuration Precedence Order

When a session starts or `workflow_get_config` runs, Makeflow cascades configuration from lowest to highest precedence:

1. Canonical defaults in `./default_config.json` (packaged at repository root).
2. Active agent user-global file: `<agent_plugin_data>/config.json` (selected by `MAKEFLOW_AGENT`, defaulting to `gemini`).
3. Project-local workspace file: `<workspace>/.workflow/config.json` (git-ignored).
4. Environment variable overrides:
   - `MAKEFILE_WORKFLOW_CRITIC_MODE` and `MAKEFILE_WORKFLOW_CRITIC_MODEL` for `adversarial-critic`.
   - `MAKEFILE_WORKFLOW_WORKER_MODE`, `MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODE`, `MAKEFILE_WORKFLOW_WORKER_MODEL`, or `MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODEL` for `archaeology-worker`.
   - `MAKEFILE_WORKFLOW_TDD_MODE` and `MAKEFILE_WORKFLOW_TDD_MODEL` for `tdd-worker`.
   - `MAKEFILE_WORKFLOW_TRIAGE_MODE` and `MAKEFILE_WORKFLOW_TRIAGE_MODEL` for `triage-worker`.
   - `MAKEFILE_WORKFLOW_PROD_DBS` for comma-separated live database names to block.
   - `MAKEFILE_WORKFLOW_TEST_DBS` for comma-separated safe test database names to allow.
   - `MAKEFILE_WORKFLOW_PROD_HOSTS` for comma-separated live database hosts to block.
   - `MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE` for `SCAR-TOOL-0016` output-limit guard enforcement (`approve` default, `reason` unattended speed-bump, or `strict` no-override).
   - `MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE` for `SCAR-TOOL-0024` `schedule` timer-polling guard enforcement (`approve` default, `reason` unattended speed-bump, `strict` no agent override, or `allow` operator bypass).
   - `MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE` for `SCAR-SH-0001` inline-script guard enforcement (`deny` default, `warn` warning reason, or `allow` operator bypass).
   - `MAKEFILE_WORKFLOW_SCAR_DBS` for comma-separated SQLite synthetic scar database paths inserted before the bundled database.
   - `MAKEFLOW_SCARS_DB` for prepending a single highest-precedence SQLite synthetic scar database path.
   - `MAKEFILE_WORKFLOW_WORKSPACE` for setting the active workspace root directory override.
   - `MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT` sets the default cap for `workflow_query_scars` when `limit` is omitted. Default is unlimited (`null`, `0`, or `unlimited`). Set an integer `>= 1` to cap results.
   - `MAKEFILE_WORKFLOW_SCARS_INCLUDE_DORMANT` set to `true` or `false` to control whether `workflow_query_scars` includes dormant scars by default when `includeDormant` and `lifecycle` are omitted (default `true`).
   - `MAKEFILE_WORKFLOW_SCARS_AUTOMATION_EXPOSURE_THRESHOLD` sets the positive integer exposure threshold (`>= 1`, default `3`) for Target 90 automation candidates.
   - `MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS` for comma-separated local Semgrep rule directories or YAML files unioned across user-global and project-local configs.
   - `MAKEFILE_WORKFLOW_SEMGREP_EXTRA_CONFIGS` for comma-separated opt-in Semgrep Registry packs (`p/...`, `r/...`, `auto`) or local config paths unioned across layers.
   - `MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO` set to `true` or `1` to opt into Semgrep Pro Engine (`--pro`) and forward `SEMGREP_APP_TOKEN` (default `false`).
   - `MAKEFLOW_SEMGREP_JOBS`, `MAKEFLOW_SEMGREP_MAX_CONCURRENT`, `MAKEFLOW_SEMGREP_RULE_TIMEOUT`, and `MAKEFLOW_SEMGREP_LOCK_WAIT` for Semgrep thread budgeting, `pools/semgrep` slot capacity, per-rule `--timeout`, and slot wait bounds.
   - `MAKEFILE_WORKFLOW_PACKS_ENABLED`, `MAKEFILE_WORKFLOW_PACKS_DISABLED`, `MAKEFILE_WORKFLOW_PACKS_PATHS`, and `MAKEFILE_WORKFLOW_PACKS_ENFORCEMENT` for opt-in Scar Pack IDs, per-repo suppression, explicit pack directories, and default enforcement mode (`advisory` or `strict`).
   - `MAKEFLOW_TEST_JOBS`, `MAKEFLOW_TEST_HOST_MAX_WORKERS`, and `MAKEFLOW_NO_HOST_POOL` for per-session `run_tests.py` worker count, host-wide `pools/test-workers` capacity, and ephemeral CI host-pool opt-out (`1`, `true`, `yes`, or `on`).
   - `MAKEFILE_WORKFLOW_SYNC_AUTO_FF_BEFORE_REGRESSION` and `MAKEFILE_WORKFLOW_SYNC_TRIAL_MERGE_BEFORE_REGRESSION` for Target 30 `verify-regression` fast-forward and ephemeral worktree trial-merge toggles (both default `true`).
   - `MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS` for continuous integration quiet window in seconds (default 180). Set this variable to `0` to disable the post-CI quiescence wait.
   - `MAKEFILE_WORKFLOW_CI_POLL_INTERVAL` for continuous integration polling interval in seconds (default 30). Use an integer of `1` or higher.
   - `MAKEFILE_WORKFLOW_CI_ENABLE_PEER_REVIEWS` set to `true` or `1` to enforce PR peer review approvals, CODEOWNERS, and unresolved review threads at Target 70 (default `false`).
   - `MAKEFILE_WORKFLOW_CI_MIN_APPROVALS` for local minimum `+1` approvals floor when peer reviews are enabled (default `0`).
   - `MAKEFILE_WORKFLOW_CI_REQUIRE_CODEOWNER_REVIEWS` set to `true` or `1` to require pending CODEOWNERS team reviews when peer reviews are enabled (default `false`).
   - `MAKEFILE_WORKFLOW_CI_ENABLE_SESSION_PARKING` set to `true` or `1` to park Target 70 sessions cleanly while awaiting peer reviews or slow CI (default `false`).
   - `MAKEFILE_WORKFLOW_CI_PARKING_CRON` for optional background polling cron expression while parked (default `""`).
   - `MAKEFILE_WORKFLOW_COMPLETED_CARD_ACTION` for completed state card action (`unlink` or `archive`, default `unlink`).
   - `MAKEFILE_WORKFLOW_RELEASE_PROMPT_ON_FINISH` set to `true` or `false` to toggle the Target 90 SemVer release prompt (default `true`).
   - `MAKEFILE_WORKFLOW_FORGE_PROVIDER`, `MAKEFILE_WORKFLOW_FORGE_HOST`, `MAKEFILE_WORKFLOW_FORGE_EDITION`, and `MAKEFILE_WORKFLOW_FORGE_TOKEN_ENV_VAR` for decoupled Git forge selection, GitLab CE/EE edition, and host metadata.
   - `MAKEFILE_WORKFLOW_TRACKER_PROVIDER`, `MAKEFILE_WORKFLOW_TRACKER_BASE_URL`, `MAKEFILE_WORKFLOW_TRACKER_PROJECT`, `MAKEFILE_WORKFLOW_TRACKER_TOKEN_ENV_VAR`, and `MAKEFILE_WORKFLOW_TRACKER_ENABLE_REMOTE_CLAIMS` for decoupled issue tracker selection, project metadata, and opt-in bare-repo claim refs.
   - `MAKEFILE_WORKFLOW_PLANNING_BDD_MODE` for Target 15/20 BDD planning mode. Concrete modes (`adaptive`, `full_gherkin`, `planning_only`) run directly without prompting, while `ask` or unset `""` prompts in Target 15.
   - `MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT` for Target 42 and Target 45 NBO chat display (`list` default or `table`).
   - `MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE` for opt-in supervisor review auto-remediation (`off` default, `blockers`, or `blockers_and_recommended_nbos`).
   - `MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS` for maximum supervisor auto-remediation passes (default `1`, bounded by `review.maxReviewRounds`).
   - `MAKEFILE_WORKFLOW_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY` set to `true` or `1` to allow verified `relock-nbo-remediation` after an `APPROVED` review with `Apply` NBOs (default `false`).
   - `MAKEFILE_WORKFLOW_REVIEW_MIRROR_ARTIFACT` set to `true` or `false` to control Target 42 and Target 45 `<brain>/critic_review.md` mirroring (default `true`).
   - `MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_REAUDIT` set to `true` or `false` to enable or disable Round 2+ incremental tree-SHA delta auditing (default `true`).
   - `MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO` sets the maximum delta ratio in `(0.0, 1.0]` for Round 2+ incremental auditing (default `0.5`).
   - `MAKEFILE_WORKFLOW_NOTIFICATIONS_SOUND_FILE`, `MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_ASK_QUESTION`, `MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_STOP`, `MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_ERROR`, and `MAKEFILE_WORKFLOW_NOTIFICATIONS_ACTIVE_TICKET_ONLY` for audio alert notifications (default `soundFile: "ui_interaction_bell"`).
   - `MAKEFLOW_DISABLE_ALERTS` set to `1` or `true` to suppress audio alert playback in tests or headless shells.
   - `MAKEFLOW_AGENT` for selecting the active agent path profile (`gemini`, `claude`, `cursor`, `copilot`, `codex`, `chatgpt`, `opencode`).
   - `MAKEFLOW_DISABLE_TERMINAL_TITLE` set to `1` or `true` to disable automatic terminal tab title updates.

Scalar and nested dictionary keys override earlier layers recursively. Setting `scars.databases` overrides the ordered SQLite scar database list verbatim. `MAKEFILE_WORKFLOW_SCAR_DBS` inserts environment paths before the bundled database, or appends them if the bundled database is omitted. Database protection lists (`database.*`) and Semgrep rule lists (`semgrep.extraRuleDirs` and `semgrep.extraConfigs`) union safely across user-global, project-local, and environment layers. `workflow_get_config` returns `configSource` (highest-precedence loaded file) and `configSources` (full loaded cascade).

Canonical defaults in `./default_config.json`:
   - `workers.adversarial-critic`: `{"mode": "subagent", "model": "inherit"}`
   - `workers.archaeology-worker`: `{"mode": "supervisor"}`. Prefer `"mode": "subagent"` (or `MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODE=subagent`) on large cross-cutting tickets touching more than 5 large modules so exploratory reads stay outside the supervisor context window.
   - `workers.tdd-worker`: `{"mode": "supervisor"}`
   - `workers.triage-worker`: `{"mode": "supervisor"}`
   - `review.allowCriticHermeticTests`: `false`. Set to `true` only to allow read-only critic hermetic tests when no automated `T30 -> T40` gate exists.
   - `review.nboDisplayFormat`: `"list"` (default). Renders Target 42 and Target 45 NBOs as numbered items, or set `"table"` for the six-column Markdown table. Invalid values fall back safely to `"list"`.
   - `review.autoRemediate`: `"off"` (default). Preserves standard Target 42 and Target 45 pause gates. Set `"blockers"` or `"blockers_and_recommended_nbos"` for bounded supervisor remediation. Every mode preserves chat report summary parity with `"off"`. Intermediate `T40 -> T30` passes print non-pausing Round N summaries. Target 45 prints the full Six Pillars and NBO summary plus an additive `Auto-Remediation Applied` section. `adversarial-critic` stays read-only and Target 45 human approval stays mandatory. Invalid values fall back safely to `"off"`.
   - `review.autoRemediateMaxRounds`: `1` (default). Positive integer (`>= 1`) bounded by `review.maxReviewRounds`. Halts fail-closed at Target 42 when exhausted. Invalid values fall back safely to `1`.
   - `review.skipCriticReauditForNboOnly`: `false` (default). Set to `true` with `review.autoRemediate: "blockers_and_recommended_nbos"` to enable `relock-nbo-remediation` after `APPROVED` reviews with `Apply` NBOs. Target 45 still displays the full Six Pillars summary, `40_critic_review.md` link, `review.mirrorArtifact` handling, `review.nboDisplayFormat` NBO section, and additive `Auto-Remediation Applied` block.
   - `review.mirrorArtifact`: `true` (default). Boolean toggle controlling whether Target 42 and Target 45 mirror `.workflow/state/40_critic_review.md` to `<brain>/critic_review.md` for `/artifact` review. Set to `false` to rely on the structured chat pillar summary. Invalid non-boolean values fall back safely to `true`.
   - `review.incrementalReaudit`: `true` (default). Enables Round 2+ incremental tree-SHA delta auditing on `T30 -> T40`. Fails closed to a full audit on `HEAD` changes, plan changes, missing prior tree or report files, or large deltas. Independent of `review.skipCriticReauditForNboOnly`. Invalid non-boolean values fall back safely to `true`.
   - `review.incrementalMaxDeltaRatio`: `0.5` (default). Finite float in `(0.0, 1.0]` capping the Round 2+ remediation delta against the full feature diff. Evaluated on changed lines, and on file ratio when the full diff touches 4 or more files. Invalid values fall back safely to `0.5`.
   - `planning.bddMode`: `""` (unset default). Concrete auto-run modes (`adaptive`, `full_gherkin`, `planning_only`) execute directly without prompting. Prompt-triggering values (`""` and `ask`) trigger the split two-question Target 15 prompt. Invalid values fall back safely to `""`.
   - `testing.regressionCommand`: `""`. Set an explicit full subproject regression command for `verify-regression` when no `Makefile` `test:` target exists.
   - `testing.regressionTimeoutSeconds`: `300`. Positive timeout in seconds for `verify-regression` execution.
   - `testing.trialMergeSymlinkPaths`: `[]`. Optional list of repository-relative gitignored paths linked into the Target 75 trial-merge worktree and unlinked before removal.
   - `testing.trialMergeSetupCommand`: `""`. Optional setup shell command executed in the Target 75 trial-merge worktree subproject before regression tests.
   - `testing.jobs`: `"auto"` (default `min(C, 8)` from `detect_available_cpus()`, or positive integer) for `scripts/run_tests.py`.
   - `testing.hostMaxWorkers`: `"auto"` (default `max(1, C - 2)` from `detect_available_cpus()`, or positive integer) for the host-wide `pools/test-workers` atomic directory semaphore.
   - `testing.serializeHostTests`: `true` (default). Serializes full `make test`, `verify-regression`, and Target 75 `verify-trial-merge` runs to one session per host using a `0o700` UID-scoped `/tmp` atomic lock (`WORKFLOW_HOST_LOCK_DIR` overrides root). Override with `MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS`, or set `MAKEFLOW_DISABLE_TEST_LOCK=1` to opt out.
   - `testing.testLockWaitSeconds`: `1800` (default). Queue wait budget in seconds for the host `make-test` lock outside `testing.regressionTimeoutSeconds`. MCP Make transitions (`T30 -> T40` with `regressionCmd`, `T70 -> T75`, and `T75 -> T80`) include this wait budget when `testing.serializeHostTests` is enabled. Override with `MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS`.
   - `sync.deterministicArtifacts`: `[]`. Optional list of `{path, rebuildCmd, verifyCmd}` entries for committed generated artifacts. Enables verified in-place `relock-artifacts` recovery without a Target 40 critic re-audit.
   - `sync.autoFastForwardBeforeRegression`: `true` (default). Fast-forwards disjoint `BEHIND_CLEAN` trees with `ahead_count == 0` via `git merge --ff-only` before Target 30 `verify-regression`. Override with `MAKEFILE_WORKFLOW_SYNC_AUTO_FF_BEFORE_REGRESSION`.
   - `sync.trialMergeBeforeRegressionOnSkip`: `true` (default). Runs Target 30 `verify-regression` once in an ephemeral detached worktree merging the working tree with `origin/main` when fast-forward is skipped. Override with `MAKEFILE_WORKFLOW_SYNC_TRIAL_MERGE_BEFORE_REGRESSION`.
   - `ci.quiescenceSeconds`: `180`. Set to `0` to disable the post-CI quiescence wait.
   - `ci.pollIntervalSeconds`: `30`. Use `1` or higher.
   - `ci.enablePeerReviews`: `false` (sole-developer default). Set to `true` to enforce GitHub branch protection approvals, stale review dismissal, CODEOWNERS, `CHANGES_REQUESTED`, and unresolved review threads.
   - `ci.minApprovals`: `0`. Optional local floor (`>= 0`) for required `+1` approvals when `ci.enablePeerReviews` is `true`.
   - `ci.requireCodeOwnerReviews`: `false`. Optional local toggle to require pending CODEOWNERS reviews when `ci.enablePeerReviews` is `true`.
   - `ci.enableSessionParking`: `false`. Set to `true` to park Target 70 sessions cleanly while waiting on peer reviews or long-running CI.
   - `ci.parkingCronExpression`: `""`. Optional background polling cron schedule while parked (for example `"*/30 * * * *"`).
   - `ci.humanCommentPolicy`: `"triage"` (default). Controls handling of non-author human PR comments, non-empty review bodies, and unresolved inline threads. `"triage"` surfaces `humanComments`, requires `70_bot_triage.json` triage, disarms Autopilot, and blocks Target 80 `land` on unseen comments. `"advisory"` surfaces comments and emits a non-blocking notice. `"ignore"` keeps legacy bot-only filtering. Override via `MAKEFILE_WORKFLOW_CI_HUMAN_COMMENT_POLICY`.
   - `state.completedCardAction`: `unlink` (removes intermediate cards `10_` through `80_` and `approved_tree.txt` at Target 90). Set to `archive` to preserve them in `.workflow/archive/<ticket-id>/`.
   - `release.promptOnFinish`: `true` (default). Prompts for an optional SemVer release cut at Target 90 unless disabled.
   - `forge`: `{"provider": "auto", "host": "", "edition": "ce", "tokenEnvVar": ""}`. Selects the active Git forge provider (`"auto"`, `"github"`, `"gitlab"`, `"pure_git"`, or a registered custom forge) and GitLab edition (`"ce"` default or `"ee"`).
   - `tracker`: `{"provider": "auto", "baseUrl": "", "project": "", "tokenEnvVar": "", "enableRemoteClaims": false, "options": {}}`. Selects the active issue tracker provider (`"auto"`, `"github"`, `"gitlab"`, `"openproject"`, `"local"`, or a registered custom tracker). Set `options` for provider-specific scalar keys such as OpenProject `inProgressStatus`, `closedStatus`, and `defaultType`. Set `enableRemoteClaims` to `true` to publish and clean up non-force `refs/makeflow/claims/local-<N>` claim refs on `origin` for multi-machine Pure Git coordination.
   - `scars.databases`: `[".workflow/scars/scars_registry.db", "{agent_data}/scars_registry.db", "{plugin_root}/skills/makeflow/data/scars_registry.db"]`. Ordered SQLite scar database cascade supporting `{workspace}`, `{agent_data}`, `{plugin_root}`, and `~` tokens. Higher-precedence databases override matching scar IDs in lower tiers.
   - `scars.queryLimit`: `null` (default, unlimited). Set an integer `>= 1` to cap omitted-`limit` queries. Set `null` or `0` for unlimited results. Invalid values fall back to `null`. Explicit per-call `limit` overrides this setting.
   - `scars.includeDormant`: `true` (default). Boolean setting whether `workflow_query_scars` and `query_scars()` include dormant scars alongside `active` and `hybrid` scars when callers omit `includeDormant` and `lifecycle`. Invalid values fall back safely to `true`. `automated` scars stay excluded unless selected with `lifecycle`. Explicit per-call `includeDormant` or `lifecycle` arguments override this setting.
   - `scars.automationExposureThreshold`: `3` (default). Positive integer (`>= 1`) setting the cumulative `N_exposed` threshold for Target 90 automation candidates. Invalid values fall back safely to `3`. Explicit CLI `--threshold` arguments override this setting.
   - `semgrep.extraRuleDirs`: `[]` (default). List of local Semgrep rule directories or YAML files unioned across user-global, project-local, and `MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS`. Supports `{workspace}`, `{agent_data}`, `{plugin_root}`, `~`, and workspace-relative paths. Makeflow also auto-discovers optional `.workflow/rules/` and `<agent_plugin_data>/rules/` alongside bundled MIT rules offline. Configured paths fail closed if missing.
   - `semgrep.extraConfigs`: `[]` (default). List of opt-in Semgrep Registry packs (`p/...`, `r/...`, `auto`) or local config paths unioned across layers and `MAKEFILE_WORKFLOW_SEMGREP_EXTRA_CONFIGS`.
   - `semgrep.enablePro`: `false` (default). Boolean toggle that passes `--pro` to `semgrep scan` and forwards `SEMGREP_APP_TOKEN` and `SEMGREP_SETTINGS_FILE` when `true`.
   - `semgrep.jobs`: `"auto"` (default `min(4, max(1, C // 2))`, or positive integer). Rule validation and scans of `<= 4` files always force `-j 1`.
   - `semgrep.maxConcurrentRuns`: `"auto"` (default `max(1, min(2, C // 8))`, or positive integer) sizing the host-wide `pools/semgrep` slot pool.
   - `semgrep.ruleTimeoutSeconds`: `30.0` (default) passed explicitly via `--timeout` to `semgrep scan`.
   - `semgrep.lockWaitSeconds`: `180.0` (default) maximum seconds to wait for a `pools/semgrep` slot before failing closed.
   - `packs.enabled`: `[]` (default). Ordered list of opt-in pack IDs resolved across `.workflow/packs/`, `{agent_data}/packs/`, and `{plugin_root}/packs/`. Unions across layers with higher precedence first.
   - `packs.disabled`: `[]` (default). List of pack IDs suppressed in a specific repository when inherited from user-global config. Unions across layers.
   - `packs.paths`: `[]` (default). Ordered list of explicit pack directories supporting `{project_root}`, `{workspace}`, `{agent_data}`, `{plugin_root}`, `~`, relative, and absolute paths. Unions across layers.
   - `packs.enforcement`: `"advisory"` (default). Valid values are `"advisory"` or `"strict"`. Invalid values fall back safely to `"advisory"`.
   - `packs.overrides`: `{}` (default). Optional per-pack map configuring per-pack `enforcement` (`"strict"` or `"advisory"`) and `includePaths` globs. Merges recursively across layers.
   - Per-ticket overrides live in `.workflow/state/ticket_packs.json`. Packs stack in order (`ticket_packs.json` > `packs.paths` > `packs.enabled`), subtract `packs.disabled`, and activate strictly against ticket-scoped planned or Git diff files. Zero configured packs execute a fast no-op path.
   - `guards.outputLimitMode`: `"approve"` (default). Controls `SCAR-TOOL-0016` shell output-limit enforcement in `lib/guards/output_limit_guard.py`. `"approve"` denies without `MAKEFLOW_LIMIT_REASON` and escalates justified retries to `force_ask`. `"reason"` allows unattended retries with a non-trivial `MAKEFLOW_LIMIT_REASON` after a turn-local bump or volume check. `"strict"` always denies with zero env-var override. Invalid values fall back safely to `"approve"`.
   - `guards.schedulePollMode`: `"approve"` (default). Controls `SCAR-TOOL-0024` `schedule` timer-polling enforcement in `lib/guards/schedule_poll_guard.py`. Intercepts `DurationSeconds` timers and short-interval crons (`< 15` min) while allowing long-horizon crons (`>= 15` min). `"approve"` denies without `MAKEFLOW_TIMER_REASON` in `Prompt` and escalates justified retries to `force_ask`. `"reason"` allows unattended retries with `MAKEFLOW_TIMER_REASON` after a turn-local denial bump. `"strict"` always denies agents. `"allow"` bypasses the guard for operator workflows. Invalid values fall back safely to `"approve"`.
   - `guards.inlineScriptMode`: `"deny"` (default). Controls `SCAR-SH-0001` inline interpreter enforcement in `lib/guards/inline_script_guard.py`. Inspects `python`/`python3 -c`, shell `-c` (`bash`, `sh`, `zsh`, `dash`, `ksh`), `node -e`, `ruby -e`, and `perl -e`. Flags multiline payloads (`>= 3` lines or `>= 2` newlines), length `> 240` chars, or fragile Python quote escapes. `"deny"` blocks with a temp-file reflex. `"warn"` allows with a warning reason. `"allow"` bypasses the guard. Override with `MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE`. Invalid values fall back safely to `"deny"`.
   - `guards.largeDiffMaxLines`: `400` (default). Sets the changed-line cap for unscoped `git diff` calls (including unscoped `--diff-filter`) and oversized multi-file diffs in `lib/guards/large_diff_guard.py`. Metadata-only flags (`--stat`, `--numstat`, `--shortstat`, `--summary`, `--name-only`, `--name-status`, `--check`) and single-file path-scoped diffs remain allowed. Set `0` to disable the guard. Override with `MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES`. Invalid values fall back safely to `400`.
   - `notifications`: `{"soundFile": "ui_interaction_bell", "finishSoundFile": "horns_tada", "logFile": "~/.workflow/alerts.log", "flashTerminal": true, "onAskQuestion": true, "onStop": true, "onError": true, "activeTicketOnly": true}`. Plays detached audio alerts and a 3-pulse `DECSCNM` terminal flash on human-facing hooks. Covers allowed `ask_question` or `question` calls and supervisor-owned `NO_TOOL_CALL` or error `Stop` events. Active tickets enforce the `supervisorConversationId` allowlist so `/compact` (`TERMINAL_CUSTOM_HOOK`) and temp workspaces stay silent. Supports bundled CC0 sound names (`ui_interaction_bell`, `bell_hit`, `horns_tada`, `satisfy_fx`, `synth_trumpet_reverb`, `victory_fanfare`), file paths, `"bell"`, or `""`/`"off"`/`"none"`. Run `python3 scripts/play_alert.py --test` to verify.
   - Database guard: blocks standalone `prod` and `production` names automatically.

### Cross-Agent User-Global Paths

| Agent | User-Global Config | User-Wide SQLite Registry | User-Local Scar Telemetry Store |
| :--- | :--- | :--- | :--- |
| `gemini` | `~/.gemini/antigravity-cli/plugin_data/makeflow/config.json` | `~/.gemini/antigravity-cli/plugin_data/makeflow/scars_registry.db` | `~/.gemini/antigravity-cli/plugin_data/makeflow/scar_telemetry.db` |
| `claude` | `~/.claude/plugin_data/makeflow/config.json` | `~/.claude/plugin_data/makeflow/scars_registry.db` | `~/.claude/plugin_data/makeflow/scar_telemetry.db` |
| `cursor` | `~/.cursor/plugin_data/makeflow/config.json` | `~/.cursor/plugin_data/makeflow/scars_registry.db` | `~/.cursor/plugin_data/makeflow/scar_telemetry.db` |
| `copilot` | `~/.copilot/plugin_data/makeflow/config.json` | `~/.copilot/plugin_data/makeflow/scars_registry.db` | `~/.copilot/plugin_data/makeflow/scar_telemetry.db` |
| `codex` | `~/.codex/plugin_data/makeflow/config.json` | `~/.codex/plugin_data/makeflow/scars_registry.db` | `~/.codex/plugin_data/makeflow/scar_telemetry.db` |
| `chatgpt` | `~/.chatgpt/plugin_data/makeflow/config.json` | `~/.chatgpt/plugin_data/makeflow/scars_registry.db` | `~/.chatgpt/plugin_data/makeflow/scar_telemetry.db` |
| `opencode` | `~/.config/opencode/plugin_data/makeflow/config.json` | `~/.config/opencode/plugin_data/makeflow/scars_registry.db` | `~/.config/opencode/plugin_data/makeflow/scar_telemetry.db` |

## 3. Configuration File Schema

Copy [`.workflow/config.json.example`](../../../.workflow/config.json.example) to `<workspace>/.workflow/config.json` or your agent user-global config path:

```json
{
  "workers": {
    "adversarial-critic": {
      "mode": "subagent",
      "model": "inherit"
    },
    "archaeology-worker": {
      "mode": "supervisor"
    },
    "tdd-worker": {
      "mode": "supervisor"
    },
    "triage-worker": {
      "mode": "supervisor"
    }
  },
  "review": {
    "maxReviewRounds": 3,
    "strictSixPillars": true,
    "allowCriticHermeticTests": false,
    "nboDisplayFormat": "list",
    "autoRemediate": "off",
    "autoRemediateMaxRounds": 1,
    "skipCriticReauditForNboOnly": false,
    "mirrorArtifact": true,
    "incrementalReaudit": true,
    "incrementalMaxDeltaRatio": 0.5
  },
  "planning": {
    "bddMode": ""
  },
  "testing": {
    "regressionCommand": "",
    "regressionTimeoutSeconds": 300,
    "trialMergeSymlinkPaths": [],
    "trialMergeSetupCommand": "",
    "jobs": "auto",
    "hostMaxWorkers": "auto",
    "serializeHostTests": true,
    "testLockWaitSeconds": 1800
  },
  "sync": {
    "deterministicArtifacts": [],
    "autoFastForwardBeforeRegression": true,
    "trialMergeBeforeRegressionOnSkip": true
  },
  "ci": {
    "pollIntervalSeconds": 30,
    "quiescenceSeconds": 180,
    "enablePeerReviews": false,
    "minApprovals": 0,
    "requireCodeOwnerReviews": false,
    "enableSessionParking": false,
    "parkingCronExpression": "",
    "humanCommentPolicy": "triage"
  },
  "database": {
    "prodDatabases": [],
    "testDatabases": [],
    "prodHosts": []
  },
  "guards": {
    "outputLimitMode": "approve",
    "schedulePollMode": "approve",
    "inlineScriptMode": "deny",
    "largeDiffMaxLines": 400
  },
  "state": {
    "completedCardAction": "unlink"
  },
  "release": {
    "promptOnFinish": true
  },
  "forge": {
    "provider": "auto",
    "host": "",
    "edition": "ce",
    "tokenEnvVar": ""
  },
  "tracker": {
    "provider": "auto",
    "baseUrl": "",
    "project": "",
    "tokenEnvVar": "",
    "enableRemoteClaims": false,
    "options": {}
  },
  "notifications": {
    "soundFile": "ui_interaction_bell",
    "finishSoundFile": "horns_tada",
    "logFile": "~/.workflow/alerts.log",
    "flashTerminal": true,
    "onAskQuestion": true,
    "onStop": true,
    "onError": true,
    "activeTicketOnly": true
  },
  "scars": {
    "databases": [
      ".workflow/scars/scars_registry.db",
      "{agent_data}/scars_registry.db",
      "{plugin_root}/skills/makeflow/data/scars_registry.db"
    ],
    "queryLimit": null,
    "includeDormant": true,
    "automationExposureThreshold": 3
  },
  "semgrep": {
    "extraRuleDirs": [],
    "extraConfigs": [],
    "enablePro": false,
    "jobs": "auto",
    "maxConcurrentRuns": "auto",
    "ruleTimeoutSeconds": 30.0,
    "lockWaitSeconds": 180.0
  },
  "packs": {
    "enabled": [],
    "disabled": [],
    "paths": [],
    "enforcement": "advisory",
    "gateEnvAllowlist": [],
    "overrides": {}
  }
}
```

### Upgrading from Sole Developer to a Multi-Contributor Team

Sole developers keep default values (`enablePeerReviews: false`, `enableSessionParking: false`) for zero-wait landing after CI and bot triage.
When your team adds GitHub branch protection or `.github/CODEOWNERS`, opt in inside `<workspace>/.workflow/config.json`:

```json
{
  "ci": {
    "enablePeerReviews": true,
    "minApprovals": 1,
    "requireCodeOwnerReviews": true,
    "enableSessionParking": true,
    "parkingCronExpression": "*/30 * * * *"
  }
}
```

### System Semgrep Library Detection Prompt Flow

When the user says `"Please add my semgrep libraries to makeflow-skill config"` (or asks to detect local Semgrep rule packs):

1. Run `python3 scripts/discover_semgrep_rules.py --json` to search standard Semgrep cache, home, system, and workspace locations.
2. Print every discovered library (path, source, layout, rule count, detected languages, and configured status) in plain chat (`SCAR-HCI-0008`).
3. Call `ask_question` so the user picks which libraries to add and chooses the target scope: project-local `<workspace>/.workflow/config.json`, user-global `<agent_plugin_data>/config.json` (for example `~/.gemini/antigravity-cli/plugin_data/makeflow/config.json`), or both.
4. Save the confirmed selections atomically via `python3 scripts/discover_semgrep_rules.py --add <path> --scope <project-local|user-global|both>`.

### Hybrid Database Isolation Rules

Both `scripts/pre_tool_guard.py` and `workflow_safety_check` read the `database` block and `MAKEFILE_WORKFLOW_*` variables:

1. Any command targeting an entry in `prodHosts` or `prodDatabases` is denied at once, even if its name does not include `prod`.
2. Commands targeting a `testDatabases` entry on a non-production host are allowed. Queries selecting a column named `prod` do not trigger false alarms.
3. If no custom list matches, the built-in `prod` and `production` guard remains active.
4. When live or test database names are unclear from manifests or `.workflow/config.json`, ask the user at Target 15 or Target 20.

### Subagent Models and Reasoning Effort

Subagent model overrides apply to platforms that support `invoke_subagent` model selection, such as Google Antigravity (`agy`). Other platforms run as single chat sessions using the active session model.

Makeflow passes each configured `workers.<role>.model` string through verbatim without rewriting or tier mapping. When unset or blank, subagent dispatch defaults to `"inherit"`.

When set to `"inherit"`, child subagents inherit both the active model and the chat session reasoning effort (`/effort`) from the parent session. When set to an explicit model name (such as `Gemini Hydrogen (High)` or `Orchestrator (Neon)`), the runtime receives that exact string verbatim.

## 4. Agent File Shadowing in Antigravity

Antigravity loads agent definitions in priority order from three paths:

1. Workspace path: `<workspace>/.agents/agents/<name>.md`
2. Global user path: `~/.gemini/config/agents/<name>.md`
3. Plugin path: `~/.gemini/config/plugins/makeflow/agents/<name>.md`

If you want custom prompt rules for `adversarial-critic`, create `~/.gemini/config/agents/adversarial-critic.md`. Antigravity loads your file instead of the plugin copy, and your file survives plugin upgrades.

## 5. Interactive IDE Prompts (Cursor, Copilot, ChatGPT)

Interactive chat IDEs cannot switch models through subagent API calls.

If `.workflow/config.json` specifies `workers` or 'inherit', bypass the model picker prompt. The workflow respects your pre-configured worker modes and model settings without user interruption.

When model selection is unconfigured, the agent prints reminders in chat at review boundaries:

1. At Target 40, prompt the user: "Switch the model picker to a deep-reasoning model for the Six-Pillar review." Stop tool calls (`tool_calls: []`) to pause for model selection before critic dispatch.
2. At Target 45 (Review Sign-Off), prompt the user: "Review passed. You can switch back to your fast coding model for the remaining steps."

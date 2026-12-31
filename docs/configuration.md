# Configuration and Custom Models

[Back to Documentation Index](index.md)

Makeflow separates user preferences from plugin code. `./agents/*.md` files omit hardcoded model names so each team controls its own worker modes, worker models, CI waits, and database guards.

## Configuration Cascade Order

Makeflow merges configuration from lowest to highest precedence:

1. Packaged canonical defaults in [`default_config.json`](../default_config.json).
2. Active agent user-global file: `<agent_plugin_data>/config.json` (selected by `MAKEFLOW_AGENT`, defaulting to `gemini`).
3. Project-local workspace file: `<workspace>/.workflow/config.json`.
4. `MAKEFILE_WORKFLOW_*` environment variable overrides.

### User-Global Paths by Agent

| Agent | User-Global Config | User-Wide SQLite Scar Registry | User-Local Scar Telemetry Store |
| :--- | :--- | :--- | :--- |
| `gemini` | `~/.gemini/antigravity-cli/plugin_data/makeflow/config.json` | `~/.gemini/antigravity-cli/plugin_data/makeflow/scars_registry.db` | `~/.gemini/antigravity-cli/plugin_data/makeflow/scar_telemetry.db` |
| `claude` | `~/.claude/plugin_data/makeflow/config.json` | `~/.claude/plugin_data/makeflow/scars_registry.db` | `~/.claude/plugin_data/makeflow/scar_telemetry.db` |
| `cursor` | `~/.cursor/plugin_data/makeflow/config.json` | `~/.cursor/plugin_data/makeflow/scars_registry.db` | `~/.cursor/plugin_data/makeflow/scar_telemetry.db` |
| `copilot` | `~/.copilot/plugin_data/makeflow/config.json` | `~/.copilot/plugin_data/makeflow/scars_registry.db` | `~/.copilot/plugin_data/makeflow/scar_telemetry.db` |
| `codex` | `~/.codex/plugin_data/makeflow/config.json` | `~/.codex/plugin_data/makeflow/scars_registry.db` | `~/.codex/plugin_data/makeflow/scar_telemetry.db` |
| `chatgpt` | `~/.chatgpt/plugin_data/makeflow/config.json` | `~/.chatgpt/plugin_data/makeflow/scars_registry.db` | `~/.chatgpt/plugin_data/makeflow/scar_telemetry.db` |
| `opencode` | `~/.config/opencode/plugin_data/makeflow/config.json` | `~/.config/opencode/plugin_data/makeflow/scars_registry.db` | `~/.config/opencode/plugin_data/makeflow/scar_telemetry.db` |

---

## Worker Roles and Execution Modes

Each worker role declares `"mode"` (`"supervisor"` or `"subagent"`) and optional `"model"` under `"workers"`. Routine phases default to `"supervisor"` to preserve prompt cache warmth, while `adversarial-critic` defaults to `"subagent"` for independent review:

- `archaeology-worker` (Target 15): Scans the repository for polyglot subprojects across all supported stacks. Discovers test runners, sibling API patterns, documentation standards, and database configurations. Default: `"mode": "supervisor"`. Prefer `"mode": "subagent"` on large cross-cutting tickets touching more than 5 large modules to isolate exploratory reads from the supervisor context window.
- `tdd-worker` (Target 30): Executes Red-Green-Refactor test-driven development. Writes failing tests first, writes minimal feature code, updates planned docs, and runs fast targeted test loops. Default: `"mode": "supervisor"`.
- `adversarial-critic` (Target 40): Audits the staged Git Merkle tree diff against the Six Pillars in an isolated read-only context without authoring bias. Default: `"mode": "subagent", "model": "inherit"`.
- `triage-worker` (Target 70): Polls remote CI workflows, enforces configured bot quiescence, and classifies automated review comments into the 4-part Triage Table (`Accept`, `Defend`, `Defer`, `Acknowledge`). Default: `"mode": "supervisor"`.

---

## Full Configuration File Schema

Copy [`.workflow/config.json.example`](../.workflow/config.json.example) to `<workspace>/.workflow/config.json` or your agent user-global path:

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
  "forge": {
    "provider": "auto",
    "host": "",
    "tokenEnvVar": ""
  },
  "tracker": {
    "provider": "auto",
    "baseUrl": "",
    "project": "",
    "tokenEnvVar": "",
    "enableRemoteClaims": false
  },
  "release": {
    "promptOnFinish": true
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

### Subagent Models and Reasoning Effort

Subagent model overrides apply to platforms that support `invoke_subagent` model selection, such as Google Antigravity (`agy`). Other platforms run in a single chat session using the active model.

Makeflow passes each configured `workers.<role>.model` string through verbatim without rewriting or tier mapping. When unset, subagent dispatch defaults to `inherit`. When set to `inherit`, child subagents inherit both the active model and session reasoning effort (`/effort`) from the parent session. When set to an explicit model string such as `Gemini Hydrogen (High)`, Makeflow passes that exact string to the subagent runtime.

---

## Environment Variable Overrides

Set environment variables in your shell profile to override settings across projects:

```bash
export MAKEFILE_WORKFLOW_CRITIC_MODE="subagent"
export MAKEFILE_WORKFLOW_CRITIC_MODEL="inherit"
export MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODE="supervisor"
export MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODEL="inherit"
export MAKEFILE_WORKFLOW_TDD_MODE="supervisor"
export MAKEFILE_WORKFLOW_TDD_MODEL="inherit"
export MAKEFILE_WORKFLOW_TRIAGE_MODE="supervisor"
export MAKEFILE_WORKFLOW_TRIAGE_MODEL="inherit"
export MAKEFILE_WORKFLOW_PLANNING_BDD_MODE="adaptive"
export MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT="list"
export MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE="off"
export MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS="1"
export MAKEFILE_WORKFLOW_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY="false"
export MAKEFILE_WORKFLOW_REVIEW_MIRROR_ARTIFACT="true"
export MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_REAUDIT="true"
export MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO="0.5"
export MAKEFILE_WORKFLOW_PROD_DBS="billing_live,core_main"
export MAKEFILE_WORKFLOW_TEST_DBS="billing_sandbox,myapp_test"
export MAKEFILE_WORKFLOW_PROD_HOSTS="db.company.internal"
export MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE="approve"
export MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE="approve"
export MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE="deny"
export MAKEFILE_WORKFLOW_SCAR_DBS="/path/to/team_scars.db"
export MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT="unlimited"
export MAKEFILE_WORKFLOW_SCARS_INCLUDE_DORMANT="true"
export MAKEFILE_WORKFLOW_SCARS_AUTOMATION_EXPOSURE_THRESHOLD="3"
export MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS="~/semgrep-rules,.semgrep"
export MAKEFILE_WORKFLOW_SEMGREP_EXTRA_CONFIGS="p/security-audit"
export MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO="false"
export MAKEFLOW_SEMGREP_JOBS="auto"
export MAKEFLOW_SEMGREP_MAX_CONCURRENT="auto"
export MAKEFLOW_SEMGREP_RULE_TIMEOUT="30.0"
export MAKEFLOW_SEMGREP_LOCK_WAIT="180.0"
export MAKEFILE_WORKFLOW_PACKS_ENABLED=""
export MAKEFILE_WORKFLOW_PACKS_DISABLED=""
export MAKEFILE_WORKFLOW_PACKS_PATHS=""
export MAKEFILE_WORKFLOW_PACKS_ENFORCEMENT="advisory"
export MAKEFLOW_TEST_JOBS="auto"
export MAKEFLOW_TEST_HOST_MAX_WORKERS="auto"
export MAKEFLOW_NO_HOST_POOL="0"
export MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS="true"
export MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS="1800"
export MAKEFILE_WORKFLOW_SYNC_AUTO_FF_BEFORE_REGRESSION="true"
export MAKEFILE_WORKFLOW_SYNC_TRIAL_MERGE_BEFORE_REGRESSION="true"
export MAKEFLOW_SCARS_DB="/path/to/custom_scars.db"
export MAKEFILE_WORKFLOW_WORKSPACE="/path/to/project"
export MAKEFILE_WORKFLOW_CI_POLL_INTERVAL="30"
export MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS="180"
export MAKEFILE_WORKFLOW_CI_ENABLE_PEER_REVIEWS="false"
export MAKEFILE_WORKFLOW_CI_MIN_APPROVALS="0"
export MAKEFILE_WORKFLOW_CI_REQUIRE_CODEOWNER_REVIEWS="false"
export MAKEFILE_WORKFLOW_CI_ENABLE_SESSION_PARKING="false"
export MAKEFILE_WORKFLOW_CI_PARKING_CRON=""
export MAKEFILE_WORKFLOW_COMPLETED_CARD_ACTION="unlink"
export MAKEFILE_WORKFLOW_FORGE_PROVIDER="auto"
export MAKEFILE_WORKFLOW_FORGE_HOST=""
export MAKEFILE_WORKFLOW_FORGE_TOKEN_ENV_VAR=""
export MAKEFILE_WORKFLOW_TRACKER_PROVIDER="auto"
export MAKEFILE_WORKFLOW_TRACKER_BASE_URL=""
export MAKEFILE_WORKFLOW_TRACKER_PROJECT=""
export MAKEFILE_WORKFLOW_TRACKER_TOKEN_ENV_VAR=""
export MAKEFILE_WORKFLOW_TRACKER_ENABLE_REMOTE_CLAIMS="false"
export MAKEFILE_WORKFLOW_RELEASE_PROMPT_ON_FINISH="true"
export MAKEFILE_WORKFLOW_NOTIFICATIONS_SOUND_FILE="ui_interaction_bell"
export MAKEFILE_WORKFLOW_NOTIFICATIONS_FINISH_SOUND_FILE="horns_tada"
export MAKEFILE_WORKFLOW_NOTIFICATIONS_LOG_FILE="~/.workflow/alerts.log"
export MAKEFILE_WORKFLOW_NOTIFICATIONS_FLASH_TERMINAL="true"
export MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_ASK_QUESTION="true"
export MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_STOP="true"
export MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_ERROR="true"
export MAKEFILE_WORKFLOW_NOTIFICATIONS_ACTIVE_TICKET_ONLY="true"
export MAKEFLOW_DISABLE_ALERTS="0"
export MAKEFLOW_AGENT="gemini"
export MAKEFLOW_DISABLE_TERMINAL_TITLE="0"
```

---

## Audio Alert Notifications (`notifications`)

Makeflow hooks separate audio playback (`lib/alert_sound.py`) from hook alert policy (`lib/guards/alert_policy.py`).
Alerts cover allowed `ask_question` or `question` calls, idle `NO_TOOL_CALL` pauses, idle error stops, and Target 90 `make finish` completion.
`Stop` hooks use a small allowlist rather than a growing disallow-list.
Normal stops allow only `NO_TOOL_CALL`, while error stops allow `ERROR`, `MAX_INVOCATIONS`, `MAX_FORCED_INVOCATIONS`, and `MAX_TOKEN_BUDGET_EXCEEDED`.
`PreToolUse` stays silent on non-question tools (including hook `"ask"` and `"force_ask"` confirmations) and on `"deny"`.
`Stop` stays silent on `"continue"`, `fullyIdle: false` (background tasks and subagent waits), `"USER_CANCELED"`, `"TERMINAL_CUSTOM_HOOK"` (`/compact`), and `"INJECTED_RESPONSE"`.
Active tickets and Target 90 finish chimes allow `Stop` alerts only when `payload.conversationId` matches `supervisorConversationId` in `.workflow/state/active_target.json`.
`PreInvocation` and `PreToolUse` record and refresh `supervisorConversationId` whenever explicit human `USER_INPUT` runs on the ticket, supporting session resume while keeping child subagents and `run_workflow` workers silent.
Temporary test workspaces matching `is_temporary_directory_name()` skip playback, terminal flashing, and `alerts.log` writes automatically.
Direct `python3 -m unittest` runs also stay silent via `tests/__init__.py`, which sets `MAKEFLOW_DISABLE_ALERTS=1` and `MAKEFLOW_DISABLE_TERMINAL_TITLE=1` with `os.environ.setdefault`.

Configure alerts in `<agent_plugin_data>/config.json` (for example `~/.gemini/antigravity-cli/plugin_data/makeflow/config.json`) or `<workspace>/.workflow/config.json`:

- `notifications.soundFile`: Bundled CC0 sound name, file path, `"bell"`, or empty string `""` (or `"off"` / `"none"`) to disable alerts. Default is `"ui_interaction_bell"`.
- `notifications.finishSoundFile`: Separate one-shot completion sound played once for the supervisor session when Target 90 `make finish` closes a ticket, even with `activeTicketOnly: true`. Default is `"horns_tada"`. Set to `""`, `"off"`, or `"none"` to disable the completion chime independently.
- Bundled CC0 sounds (`assets/sounds/`): `ui_interaction_bell` (default), `bell_hit`, `horns_tada` (default completion chime), `satisfy_fx`, `synth_trumpet_reverb`, and `victory_fanfare`. See [`assets/sounds/CREDITS.md`](../assets/sounds/CREDITS.md).
- Relative paths for `soundFile`, `finishSoundFile`, and `logFile` declared in user-global config resolve against `<agent_plugin_data>/`. Relative paths declared in `.workflow/config.json` or `MAKEFILE_WORKFLOW_NOTIFICATIONS_*` environment variables resolve against the workspace root.
- `notifications.logFile`: Rolling user-local JSONL audit log path recording alert decisions without touching `stdout`, `stderr`, or transcripts. Default is `"~/.workflow/alerts.log"`. Set to `""`, `"off"`, or `"none"` to disable log writes.
- `notifications.flashTerminal`: Emit a detached 3-pulse `DECSCNM` reverse-video flash on the originating concrete PTY device (such as `/dev/pts/*` or `/dev/ttys*`) when an alert plays (default `true`). Each pulse lasts 250ms with 150ms gaps. Normal video (`\x1b[?5l`) always restores inside a signal-safe `finally` block. Skips flashing and logs `"flashed": false` when no concrete PTY can be resolved. Respects `MAKEFLOW_DISABLE_ALERTS=1` and `MAKEFLOW_DISABLE_TERMINAL_TITLE=1`.
- `notifications.onAskQuestion`: Play on allowed `ask_question` or `question` calls, not hook `"ask"` or `"force_ask"` confirmations (default `true`).
- `notifications.onStop`: Play when the agent finishes a turn cleanly and stops idle (default `true`).
- `notifications.onError`: Play when the agent stops idle on an error or limit termination (default `true`).
- `notifications.activeTicketOnly`: Play only when an active Makeflow ticket exists (default `true`). Target 90 `make finish` writes a one-shot marker so the closing completion chime still plays once while later idle sessions remain silent. Set `false` to chime in non-ticket chat sessions.
- Set `MAKEFLOW_DISABLE_ALERTS=1` to suppress audio playback, terminal flash, and alert log writes in automated tests or headless environments without changing config defaults.

Verify your sound configuration, terminal flash, and player backend synchronously with:

```bash
python3 scripts/play_alert.py --test
python3 scripts/play_alert.py --test --finish
python3 scripts/play_alert.py --list-sounds
```

---

## Opt-In Supervisor Auto-Remediation (`review.autoRemediate`)

Supervisor auto-remediation is off by default (`review.autoRemediate: "off"`) so standard Target 42 and Target 45 pause gates remain unchanged.
Configure opt-in behavior under `review` in `.workflow/config.json`, user-global config, or `MAKEFILE_WORKFLOW_REVIEW_*` environment variables:

- `review.autoRemediate`: `"off"` (default), `"blockers"`, or `"blockers_and_recommended_nbos"`. Set `"blockers"` to remediate Target 40 blockers via `T40 -> T30`. Set `"blockers_and_recommended_nbos"` to also apply critic-recommended `Apply` NBOs. On `T40 -> T30`, print the Round N summary matching `"off"` format and continue without pausing.
- `review.autoRemediateMaxRounds`: Positive integer (`1` default, bounded by `review.maxReviewRounds`). Exhausted rounds or repeated blockers halt fail-closed at Target 42.
- `review.skipCriticReauditForNboOnly`: Boolean toggle (`false` default). Pair `true` with `blockers_and_recommended_nbos` to enable `make -f .workflow/state/Makefile relock-nbo-remediation`. That gate verifies the `APPROVED` review, `verify-regression`, and static checks. It then re-locks `approved_tree.txt` and enters Target 45 (`AWAITING_DECLARATION`) for mandatory human approval (`SCAR-PROC-0102`).
- Target 45 report summary parity: `relock-nbo-remediation` and post-remediation `approved-review` require the full Six Pillars summary and `.workflow/state/40_critic_review.md` link. Honor `review.mirrorArtifact` and format NBOs per `review.nboDisplayFormat` with auto-applied versus remaining annotations. Append a concise `Auto-Remediation Applied` section in addition to the standard report summary.
- `review.mirrorArtifact`: Boolean toggle (`true` default). Controls whether Target 42 and Target 45 mirror `.workflow/state/40_critic_review.md` to `<brain>/critic_review.md` for `/artifact` viewing. Set to `false` (or `MAKEFILE_WORKFLOW_REVIEW_MIRROR_ARTIFACT=false`) to skip mirroring and rely on the structured chat summary. Invalid non-boolean values fall back safely to `true`.
- `review.incrementalReaudit`: Boolean toggle (`true` default). Enables Round 2+ incremental tree-SHA delta auditing via `.workflow/state/40_review_rounds.json` and ephemeral `refs/makeflow/review/<ticket-slug>/round-<N>` refs cleaned up on `make finish`. Fails closed to a full audit on `HEAD` changes, plan edits, missing prior tree objects or reports, large delta ratios, or opt-out (`MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_REAUDIT=false`). Stays orthogonal to `review.skipCriticReauditForNboOnly`.
- `review.incrementalMaxDeltaRatio`: Finite float in `(0.0, 1.0]` (`0.5` default, env `MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO`). Caps the allowed Round 2+ remediation delta ratio on changed lines, and on file ratio when the full diff touches 4 or more files. Invalid values fall back safely to `0.5`.
- `adversarial-critic` remains strictly read-only with zero write permissions. `PreToolUse` blocks autonomous `gh issue create` for NBOs (`SCAR-PROC-0108`).

---

## Output-Limit Guard Modes (`guards.outputLimitMode`, `SCAR-TOOL-0016`)

`PreToolUse` (`lib/guards/output_limit_guard.py`) and MCP `workflow_safety_check` intercept unapproved `--limit`, `-L`, piped `head`/`tail`, bounded `git log`, and inline SQL `LIMIT` queries. Standalone file `head`/`tail` reads and `| tail -n +K` header skips remain allowed. Configure enforcement via `guards.outputLimitMode` or `MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE`:

- `"approve"` (default): Denies commands without `MAKEFLOW_LIMIT_REASON`, then escalates retries carrying a non-trivial `MAKEFLOW_LIMIT_REASON` to `force_ask` displaying the rationale for operator approval.
- `"reason"` (unattended opt-in): Denies autopilot limits first. Allows retries with a non-trivial `MAKEFLOW_LIMIT_REASON` after a turn-local `SCAR-TOOL-0016` bump or volume check (`wc`, `ls`, `du`, `stat`, `SELECT COUNT`).
- `"strict"`: Always denies arbitrary limits with zero environment-variable override.

---

## Schedule-Polling Guard Modes (`guards.schedulePollMode`, `SCAR-TOOL-0024`)

`PreToolUse` (`lib/guards/schedule_poll_guard.py`) intercepts `schedule` calls using `DurationSeconds` or short crons (`< 15` minutes). This directs agents to run bounded background watcher scripts instead of multi-turn polling loops. Reuse existing watchers like `scripts/wait_ci.py` first. Otherwise write a temporary scratch script for one-off polls or a permanent project script for recurring polls. Long-horizon crons (`>= 15` minutes, such as parked PR `*/30 * * * *`) remain allowed. Configure enforcement via `guards.schedulePollMode` or `MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE`:

- `"approve"` (default): Denies matching `schedule` calls without `MAKEFLOW_TIMER_REASON` in `Prompt`, then escalates retries carrying a non-trivial `MAKEFLOW_TIMER_REASON` (`>= 15` chars and `>= 3` words) to `force_ask` for operator approval.
- `"reason"` (unattended opt-in): Denies first, then allows retries with a non-trivial `MAKEFLOW_TIMER_REASON` in `Prompt` after a turn-local `SCAR-TOOL-0024` denial bump.
- `"strict"`: Always denies matching `schedule` calls with zero agent-side override.
- `"allow"`: Operator-level environment or config bypass permitting `schedule` calls without denial.

---

## Inline-Script Guard Modes (`guards.inlineScriptMode`, `SCAR-SH-0001`)

`PreToolUse` (`lib/guards/inline_script_guard.py`) and MCP `workflow_safety_check` inspect inline interpreter flags (`python`/`python3 -c`, `bash`/`sh`/`zsh`/`dash`/`ksh -c`, `node -e`, `ruby -e`, `perl -e`). They flag multiline payloads (`>= 3` non-empty lines or `>= 2` newlines), long payloads (`> 240` chars), and fragile inline Python quote-escape traps. Short one-line probes (such as `python3 -c "import sys; print(sys.version)"`) remain allowed. Configure enforcement via `guards.inlineScriptMode` or `MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE`:

- `"deny"` (default): Blocks complex inline scripts with a `SCAR-SH-0001` reflex directing temp-file execution (`<brain>/scratch/` or a temporary directory).
- `"warn"`: Allows execution while returning a `SCAR-SH-0001` warning reason.
- `"allow"`: Operator bypass permitting inline scripts without denial or warning.

---

## Large-Diff Guard Threshold (`guards.largeDiffMaxLines`)

`PreToolUse` (`lib/guards/large_diff_guard.py`) and MCP `workflow_safety_check` measure total changed lines via `git diff --numstat` (`shell=False`).
They check unscoped `git diff` commands, unscoped `--diff-filter` calls, canonical Target 40 `$APPROVED_TREE` forms, and oversized multi-file diffs.
Metadata-only flags (`--stat`, `--numstat`, `--shortstat`, `--summary`, `--name-only`, `--name-status`, `--check`) and single-file path-scoped diffs remain allowed unconditionally.
Configure the threshold via `guards.largeDiffMaxLines` or `MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES`:

- `400` (default): Blocks oversized unscoped or multi-file diffs with a Vector 4 Reflex. The reflex directs `--stat --summary`, path-scoped `--diff-filter=a`, and `read_file` for added (`A`) files.
- `<N>` (`>= 1`): Sets a custom changed-line cap.
- `0`: Disables the large-diff guard cleanly. Invalid values fall back safely to `400`.

---

## Semgrep User Rulesets and Pro/Registry Packs (`semgrep`)

Makeflow auto-discovers optional project-local `.workflow/rules/`, user-global `<agent_plugin_data>/rules/`, and bundled MIT rules offline.
Use the `semgrep` block to add extra local packs (Semgrep Community Edition, third-party packs, or custom rules) and opt-in Registry or Pro packs:

- `semgrep.extraRuleDirs`: List of local rule directories or YAML files (supports `{workspace}`, `{agent_data}`, `{plugin_root}`, `~`, and relative paths). Unions across user-global config, project-local config, and `MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS`. Missing paths fail closed with an error.
- `semgrep.extraConfigs`: List of opt-in Semgrep Registry packs (`p/...`, `r/...`, `auto`) or local config paths. Unions across user-global config, project-local config, and `MAKEFILE_WORKFLOW_SEMGREP_EXTRA_CONFIGS`.
- `semgrep.enablePro`: Boolean toggle (default `false`) that passes `--pro` and forwards `SEMGREP_APP_TOKEN` when `true`. Override with `MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO`.
- `semgrep.jobs`: Semgrep `-j` thread budget (`"auto"` default scales to `min(4, max(1, C // 2))` from Linux CPU affinity, or a positive integer). Small scans (`<= 4` files) and rule validation always force `-j 1`. Override with `MAKEFLOW_SEMGREP_JOBS`.
- `semgrep.maxConcurrentRuns`: Host-wide `pools/semgrep` atomic `os.mkdir` slot capacity (`"auto"` default scales to `max(1, min(2, C // 8))`, or a positive integer). Override with `MAKEFLOW_SEMGREP_MAX_CONCURRENT`.
- `semgrep.ruleTimeoutSeconds`: Per-rule Semgrep `--timeout` budget in seconds (default `30.0`). Override with `MAKEFLOW_SEMGREP_RULE_TIMEOUT`.
- `semgrep.lockWaitSeconds`: Maximum wait in seconds for a `pools/semgrep` slot before failing closed (default `180.0`). Override with `MAKEFLOW_SEMGREP_LOCK_WAIT`.

Say `"Please add my semgrep libraries to makeflow-skill config"` to run `scripts/discover_semgrep_rules.py` and interactively add detected system packs.
Read [Semgrep Rules and User Rulesets](semgrep.md) for all supported layouts, sources, language-safe scoping, and licensing boundaries.

---

## Opt-In Scar Packs (`packs`)

Scar Packs are strictly opt-in and never activate silently by file extension alone.
Configure packs under `packs` in user-global config, project-local `.workflow/config.json`, or `MAKEFILE_WORKFLOW_PACKS_*` environment variables:

- `packs.enabled`: Ordered list of opt-in pack IDs resolved across `.workflow/packs/`, `<agent_plugin_data>/packs/`, and `<plugin_root>/packs/`. Unions across layers with higher-precedence entries first. Override with `MAKEFILE_WORKFLOW_PACKS_ENABLED`.
- `packs.disabled`: Optional list of pack IDs suppressed in a repository when inherited from user-global config. Unions across layers. Override with `MAKEFILE_WORKFLOW_PACKS_DISABLED`.
- `packs.paths`: Optional ordered list of explicit pack directories supporting `{project_root}`, `{workspace}`, `{agent_data}`, `{plugin_root}`, `~`, relative, and absolute paths. Unions across layers. Override with `MAKEFILE_WORKFLOW_PACKS_PATHS`.
- `packs.enforcement`: Default enforcement mode (`"advisory"` default or `"strict"`). Override with `MAKEFILE_WORKFLOW_PACKS_ENFORCEMENT`.
- `packs.gateEnvAllowlist`: Optional list of exact ambient environment variable names passed to custom pack gate subprocesses. Unions across layers (`env > project > global`). Rejects wildcards, malformed names, and GNU Make recursion variables. Override with `MAKEFILE_WORKFLOW_PACKS_GATE_ENV_ALLOWLIST`.
- `packs.overrides`: Optional per-pack map setting per-pack `enforcement` (`"strict"` or `"advisory"`), `includePaths` globs (for example `["firmware/**"]`), and per-pack `gateEnvAllowlist` variable names. Merges recursively across config layers.

Packs stack in deterministic precedence order (`ticket_packs.json` > `packs.paths` > `packs.enabled`), subtracting `packs.disabled`.
Active matching packs automatically prepend their compiled `scars_registry.db` files ahead of `scars.databases` with same-ID shadowing preserved (`SCAR-DATA-0007`).
Active matching packs auto-mount `rules/` directories into offline Semgrep checks.
They also run pack-declared `gates/` checks across `static_check.py`, `pack-gates`, `test-static`, and `verify-regression`.
Strict packs fail closed on `ERROR` Semgrep findings and unwaived failing gates.
Advisory packs report non-blocking findings.
At Target 40, Makeflow anchors each active pack `critic_rubric.md` path verbatim alongside `04_critic_protocol.md` (`SCAR-PROC-0105`).
Skipped and inactive packs never inject `critic_rubric.md`.
When packs are active, `.workflow/state/30_regression_receipt.json`, `.workflow/state/40_critic_review.md`, and `.workflow/state/approvals.json` record `packCompliance`:

- `activePacks`: Pack ID, version, enforcement mode, manifest SHA-256 digest, Semgrep summary, and gate exit codes.
- `skippedPacks`: Skipped or disabled pack IDs with explicit skip reasons.
- `languageCoverage`: Per-language coverage levels distinguishing `Semgrep AST` from `gates` and `scars + critic_rubric`.
- `advisoryDiagnostics`: Structured advisory Semgrep crashes, advisory Semgrep findings, and failing advisory gates (omitted when empty).
- `waivers`: Human-approved waivers from `.workflow/state/ticket_packs.json` validated against `waiverPolicy`.

When `advisoryDiagnostics` is non-empty, `verify-regression` writes `.workflow/state/30_advisory_pack_report.md` and seals `advisoryReportSha256` inside `30_regression_receipt.json`.
`check-regression` fails closed if that report is missing or modified.
Target 42 and Target 45 templates direct agents to copy the sealed report verbatim to `<brain>/advisory_pack_report.md` and summarize every advisory failure in chat.

Target 15 pack validation fails fast on uncompiled JSON-to-SQLite drift or invalid Semgrep YAML rules.
When a ticket names an installed unconfigured pack, Target 15 suggests opt-in activation.
Operators can enable packs for one ticket in `ticket_packs.json` or persistently in `.workflow/config.json`, then record the choice in `20_plan.md`.
At Target 90, maintainers can run `python3 scripts/scar_miner.py pack-feedback` to flag stale or contradicted mounted pack items.
That command records `.workflow/state/90_pack_feedback.json` and emits a refresh note or ticket draft without creating remote issues.
Activation evaluates planned files at Target 15 and Target 20.
At Target 30, Target 40, and Target 50, activation evaluates changed Git diff files intersected with `includePaths` globs.
Untouched repository languages never activate packs.
When zero packs are configured, resolution takes a fast no-op path with zero directory scans and zero receipt or `approvals.json` schema churn.
Use `scripts/scar_pack.py` to list, activate, scaffold, build, validate, and audit Scar Packs.
Read [Scar Packs and Compliance Guide](scar-packs.md) for private pack hosting, standards catalogs, and watchlist maintenance.

---

## Forge and Issue Tracker Providers

Makeflow configures Git forges and issue trackers independently. Both settings default to `"auto"` for zero-configuration GitHub and Pure Git detection.

- `forge.provider`: Selects the hosted Git forge (`"auto"`, `"github"`, `"gitlab"`, `"pure_git"`, or a registered custom forge).
- `forge.host`: Sets an optional forge host override for self-hosted instances.
- `forge.edition`: Sets the GitLab edition (`"ce"` default or `"ee"`). Override with `MAKEFILE_WORKFLOW_FORGE_EDITION`.
- `forge.tokenEnvVar`: Names an optional environment variable holding the forge API token (defaults to `"GITLAB_TOKEN"` for GitLab).
- `tracker.provider`: Selects the issue tracker (`"auto"`, `"github"`, `"gitlab"`, `"openproject"`, `"local"`, or a registered custom tracker).
- `tracker.baseUrl`: Sets an optional base URL for an external tracker API (for example `"https://openproject.example.com"`).
- `tracker.project`: Sets an optional project key, OpenProject project slug, or GitLab subgroup path for an external tracker.
- `tracker.tokenEnvVar`: Names an optional environment variable holding the tracker API token (defaults to `"OPENPROJECT_API_TOKEN"` for OpenProject).
- `tracker.enableRemoteClaims`: Opts in to non-force `refs/makeflow/claims/local-<N>` claim refs on `origin` (default `false`). Target 10 intake publishes the claim ref, and `release-intake` or ticket closeout deletes it.
- `tracker.options`: Stores provider-specific scalar options without bloating top-level config. OpenProject reads `inProgressStatus`, `closedStatus`, `defaultType`, and `pageSize` from `tracker.options`.

In `"auto"` mode, Makeflow detects `"github"` when `origin` points to `github.com` and `gh` is available. It detects `"gitlab"` when `origin` points to an authenticated GitLab instance (`glab auth status` or `GITLAB_TOKEN` against `/api/v4/version`). Otherwise, it falls back to `"pure_git"` and `"local"`.

Example OpenProject configuration paired with any Git forge:

```json
{
  "tracker": {
    "provider": "openproject",
    "baseUrl": "https://openproject.example.com",
    "project": "my-project",
    "tokenEnvVar": "OPENPROJECT_API_TOKEN",
    "options": {
      "inProgressStatus": "In progress",
      "closedStatus": "Closed",
      "defaultType": "Task"
    }
  }
}
```

Keep API tokens strictly in environment variables (`export OPENPROJECT_API_TOKEN=...`). Never store API tokens in `.workflow/config.json`. Use `python3 scripts/tracker.py` for deterministic `view`, `list`, `search`, `create`, `claim`, and `close` commands.

---

## Multi-Contributor Peer Reviews, CODEOWNERS, and Session Parking

By default, Makeflow runs in sole-developer mode (`enablePeerReviews: false`, `enableSessionParking: false`). Target 70 verifies PR-scoped CI workflows and review bots, then advances directly to Target 75.

When a team enables branch protection or `.github/CODEOWNERS`, opt in inside `<workspace>/.workflow/config.json`:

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

- `ci.enablePeerReviews`: Enforces approval counts, stale review dismissal, CODEOWNERS, `CHANGES_REQUESTED`, and unresolved review threads.
- `ci.minApprovals` and `ci.requireCodeOwnerReviews`: Provide local policy floors when tokens cannot query GitHub branch protection settings.
- `ci.enableSessionParking`: Parks Target 70 in `.workflow/state/70_parking_state.json`. Run `make -f .workflow/state/Makefile resume-parked` at Target 00 to re-check and advance to Target 75.
- `ci.parkingCronExpression`: Optional background polling cron schedule while parked.
- `ci.humanCommentPolicy`: Controls how Target 70 and Target 80 handle non-author human PR comments, review bodies, and unresolved inline threads.
  - `"triage"` (default): Surfaces comments in `humanComments`, requires triage in `70_bot_triage.json`, disarms Autopilot, and blocks Target 80 `land` on unseen comments.
  - `"advisory"`: Surfaces comments and emits `PRE_MERGE_COMMENTS_NOTICE` without blocking or disarming Autopilot.
  - `"ignore"`: Keeps legacy bot-only filtering.
  - Override with `MAKEFILE_WORKFLOW_CI_HUMAN_COMMENT_POLICY`.

---

## Trial-Merge Worktree Dependency Hardening

Target 75 runs `BEHIND_CLEAN` trial-merge tests inside an ephemeral detached Git worktree.
The gate disables host Git hooks with `-c core.hooksPath=/dev/null` and disables GPG commit signing with `-c commit.gpgsign=false`.
It prunes stale `.git/worktrees/` metadata before checkout.

By default, detached worktrees contain only tracked files and fail closed when gitignored dependencies are missing.
Consumer repositories can opt in under `testing`:

- `testing.trialMergeSymlinkPaths`: Optional list of repository-relative gitignored paths (such as `[".venv", "node_modules"]`). The gate links them into the worktree and unlinks them before removal.
- `testing.trialMergeSetupCommand`: Optional shell command run inside the worktree subproject before regression tests (such as `"dart pub get --offline"`). Setup errors fail closed as `TRIAL_MERGE_WORKTREE_ERROR`. Both commands share one `testing.regressionTimeoutSeconds` budget.
- `testing.jobs`: Per-session worker count for `scripts/run_tests.py` (`"auto"` default scales to `min(C, 8)` using `detect_available_cpus()`, or a positive integer). Override with `MAKEFLOW_TEST_JOBS` or `--jobs`.
- `testing.hostMaxWorkers`: Host-wide `pools/test-workers` atomic `os.mkdir` worker-token pool cap shared across concurrent terminals (`"auto"` default scales to `max(1, C - 2)`, or a positive integer). Override with `MAKEFLOW_TEST_HOST_MAX_WORKERS` or `--host-max-workers`. Set `MAKEFLOW_NO_HOST_POOL=1` (or pass `--no-host-pool`) to disable host-pool locking on ephemeral CI runners or isolated hermetic tests.
- `testing.serializeHostTests`: Boolean toggle (default `true`) that serializes full `make test`, `verify-regression`, and Target 75 `verify-trial-merge` runs per host. It acquires a 1-slot `make-test` atomic `os.mkdir` lock under `<tmp>/makeflow-locks-<uid>` (`0o700`, override root via `WORKFLOW_HOST_LOCK_DIR`). Override with `MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS`. Set `MAKEFLOW_DISABLE_TEST_LOCK=1` to bypass locking in isolated CI containers or unit tests. Nested invocations skip re-acquisition automatically when `MAKEFLOW_TEST_LOCK_HELD=1` is set.
- `testing.testLockWaitSeconds`: Non-negative finite wait budget in seconds (default `1800`) for waiting in the host `make-test` lock queue before starting `testing.regressionTimeoutSeconds`. MCP-triggered Make transitions (`T30 -> T40` with `regressionCmd`, `T70 -> T75`, and `T75 -> T80`) add this wait budget when `testing.serializeHostTests` is enabled. Override with `MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS`.

---

## Deterministic Generated Artifacts and Target 30 Sync (`sync`)

Target 30 `verify-regression` checks `origin/main` before hashing and running tests.
Two boolean toggles under `sync` control pre-regression sync behavior:

- `sync.autoFastForwardBeforeRegression`: Boolean toggle (default `true`). Fast-forwards `HEAD` to `origin/main` with `git -c core.hooksPath=/dev/null merge --ff-only` before hashing. Runs only when `BEHIND_CLEAN`, `ahead_count == 0`, no Git operation is active, and dirty paths stay disjoint. Override with `MAKEFILE_WORKFLOW_SYNC_AUTO_FF_BEFORE_REGRESSION`.
- `sync.trialMergeBeforeRegressionOnSkip`: Boolean toggle (default `true`). Runs regression once in an ephemeral detached worktree merging the working tree with `origin/main` when fast-forward is skipped. Keeps live Git state unchanged and records sync metadata in `30_regression_receipt.json`. Override with `MAKEFILE_WORKFLOW_SYNC_TRIAL_MERGE_BEFORE_REGRESSION`.

When `origin/main` has textual conflicts (`CONFLICT`), `verify-regression` preserves `SCAR-GIT-0020` conflict blocking without running fast-forward or trial-merge.
Repositories that commit deterministic build outputs (such as `skills/makeflow/data/scars_registry.db`) can declare them under `sync.deterministicArtifacts`:

```json
{
  "sync": {
    "deterministicArtifacts": [
      {
        "path": "skills/makeflow/data/scars_registry.db",
        "rebuildCmd": "make build-scars",
        "verifyCmd": "python3 scripts/build_scars_db.py --check"
      }
    ]
  }
}
```

- `path`: Normalized repository-relative POSIX path to the committed generated artifact. Absolute, escaping, `.git`, and `.workflow/state` paths are rejected.
- `rebuildCmd`: Optional single-line command run by `make -f .workflow/state/Makefile rebuild-artifacts` during an active artifact-only conflict.
- `verifyCmd`: Required read-only single-line parity command that exits 0 without changing workspace files.

When every `origin/main` conflict matches a declared artifact, Makeflow still requires operator approval (`SCAR-GIT-0025`) before rebase or merge.
Rebuild the artifact, finish the rebase or merge, and run `make -f .workflow/state/Makefile relock-artifacts`.
That gate re-locks `approved_tree.txt`, `approvals.json`, and `active_target.json` in place only after four checks pass.
It verifies artifact-only conflicts, zero non-artifact blob drift, passing `verifyCmd`, and passing `verify-regression`.
Any non-artifact conflict, blob drift, or failed verifier falls back to a Target 40 `adversarial-critic` re-audit.

---

## Interactive IDE Reminders and Agent Shadowing

- **Interactive IDEs (Cursor, Copilot, ChatGPT)**: If `.workflow/config.json` sets `workers` or `"inherit"`, the agent skips the model picker prompt. When unconfigured, the agent prompts you at Target 40 to switch to a deep-reasoning model and pauses. At Target 45, it notifies you when you can switch back.
- **Agent File Shadowing in Antigravity**: Antigravity loads agent prompts in priority order from `<workspace>/.agents/agents/<name>.md`, then `~/.gemini/config/agents/<name>.md`, then the installed plugin directory.

Read [`13_configuration_and_user_preferences.md`](../skills/makeflow/references/13_configuration_and_user_preferences.md) for full details.

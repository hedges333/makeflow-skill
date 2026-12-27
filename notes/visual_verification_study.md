# Optional Visual Verification Subsystem Design Study (GH-383)

This study evaluates an optional visual verification subsystem for `makeflow-skill`.
It targets user repositories that build web applications, mobile apps, or desktop UIs.
It grounds every recommendation in existing Makeflow modules and `SCAR-VERIF-0001` through `SCAR-VERIF-0006`.

## 1. Executive Summary

- **Opt-in default**: Add a `visualVerification` section to `default_config.json` with `enabled: false`. Non-UI repositories short-circuit immediately with zero runtime overhead.
- **DAG placement**: Recommend **Option A (Dual-Slot inside the 14-Target DAG)**. Run local capture and `read_file` self-inspection at Target 30. Permit parallel local capture alongside slow cloud previews at Target 70. Enforce human visual sign-off at Target 75. Keep the 14-target DAG and 6 pause gates unchanged.
- **Autopilot safety**: Disarm Target 50 Post-Commit Autopilot fail-closed whenever `visualVerification.enabled` is `true` and human visual proof sign-off is required (`SCAR-VERIF-0001`, `SCAR-PROC-0102`).
- **Canonical artifacts**: Store ephemeral screenshots under `.workflow/state/visual_proof/` (excluded via `.git/info/exclude`). Register one stage-tagged `visual_proof` report (`35_visual_proof.json` and `35_visual_proof.md`) in `lib/state_reports.py`.
- **Deterministic teardown**: Extend `SignalTrap` in `lib/signal_trap.py` with process-group registration (`start_new_session=True` and `os.killpg` on POSIX). Keep `threading.RLock`, avoid `preexec_fn`, and terminate browser, emulator, and dev-server trees immediately after capture before `verify-regression` runs.
- **Scar Pack separation**: Keep DAG orchestration, reports, and teardown in Makeflow core. Keep Playwright and Chrome DevTools tool-hygiene scars in optional Scar Packs (`GH-627` and `GH-628`).
- **Phased rollout**: Ship four small follow-up tickets across configuration, process-group teardown, canonical `visual_proof` reporting, and Target 70/75 integration plus `SCAR-VERIF-0005` activation.

## 2. Grounded Codebase Baseline and Scar Inventory

Standard unit tests and widget tests check state transitions and DOM presence.
They miss contrast flaws, clipped labels, overlapping overlays, and inverted spatial bounds (`SCAR-TEST-0014`).
Makeflow already includes six upstream visual verification scars and five reusable runtime primitives.

### 2.1 Existing `SCAR-VERIF-*` Registry Baseline

All six visual scars currently live under `skills/makeflow/data/scars_upstream/`.
Five carry vetted Makeflow overrides (`active = 1`) that remove undeclared `Target 72` references.
One scar (`SCAR-VERIF-0005`) remains deferred (`active = 0`) with null simplified fields.

| Scar ID | Upstream ID | Active | Target Binding | Core Operational Requirement |
| :--- | :--- | :---: | :--- | :--- |
| `SCAR-VERIF-0001` | `SCAR-VERIF-01` | `1` | `T75` | Present screenshots in chat and halt (`tool_calls: []`) for human confirmation before Target 80 merge. |
| `SCAR-VERIF-0002` | `SCAR-VERIF-02` | `1` | `T30` | Classify contrast, clipping, or overlap flaws as blocking `FAIL` and shut down simulators right after capture. |
| `SCAR-LANG-DART-VERIF-0003` | `SCAR-VERIF-03` | `1` | `T20`, `T30` | Shut down stalled `CoreSimulator` launches before pivoting to headless Chrome CDP across light and dark themes. |
| `SCAR-VERIF-0004` | `SCAR-VERIF-04` | `1` | `T20`, `T30` | Open every screenshot with `read_file` and state per-frame semantic observations tied to acceptance criteria. |
| `SCAR-VERIF-0005` | `SCAR-VERIF-05` | `0` | `T70` | Launch local visual verification in parallel while slow remote cloud preview deployments finish. |
| `SCAR-VERIF-0006` | `SCAR-VERIF-06` | `1` | `T75` | Render a first-class `Verification Proof` row in Target 75 with a reviewer handoff note when blocked. |

### 2.2 Reusable Makeflow Foundations

Codebase archaeology establishes zero existing runtime visual verification modules outside `skills/makeflow/data/scars_upstream/`.
Five existing subsystems provide direct extension seams:

| Existing Module | Current Capability | Gap for Visual Verification |
| :--- | :--- | :--- |
| `default_config.json`, `lib/config/defaults.py`, `lib/config/loader.py`, `lib/config/normalizers.py` | Cascaded config (`default -> user-global -> .workflow/config.json -> MAKEFILE_WORKFLOW_*`) with injectable `PathContext`. | Needs an opt-in `visualVerification` section with strict validation and empty-config fast no-op. |
| `lib/state_reports.py`, `lib/report_renderers.py` | Strategy + Registry canonical JSON reports (`archaeology`, `tdd_report`, `critic_review`, `bot_triage`) with atomic `.json` + `.md` dual writes. | Needs a `visual_proof` `ReportSpec` storing frame paths, SHA-256 digests, `read_file` inspection status, and per-frame findings. |
| `lib/signal_trap.py` | `threading.RLock`-guarded two-phase `SIGTERM` then `SIGKILL` shutdown over a shared monotonic deadline (`SCAR-LANG-PYTHON-SYS-0006`). | Tracks individual `subprocess.Popen` handles via `proc.terminate()`, not POSIX process groups (`os.killpg`). |
| `lib/packs/gates.py`, `lib/packs/compliance.py` | Runs pack commands with POSIX `os.killpg` teardown (`_terminate_gate_process_tree`), empty-config fast no-op, and structured receipts. | Designed for fast static checkers, not multi-process dev-server plus browser/simulator capture sessions. |
| `lib/gates/state_machine.py`, `lib/guards/turn_boundary.py`, `lib/gates/autopilot_gates.py` | Enforces 14 DAG targets, 6 pause gates (`T20`, `T42`, `T45`, `T50`, `T60`, `T75`), stage report checks, and fail-closed autopilot disarming. | Target 75 currently validates `70_bot_triage.json` only and does not check opt-in visual proof status. |

## 3. Opt-In Configuration Design

Visual verification must remain **disabled by default** so CLI tools, libraries, and backend services incur zero runtime cost.
Configuration follows Makeflow's four-layer cascade (`default_config.json` -> `<agent_data>/config.json` -> `.workflow/config.json` -> `MAKEFILE_WORKFLOW_VISUAL_*` env overrides).

### 3.1 Proposed `visualVerification` Config Schema

```json
{
  "visualVerification": {
    "enabled": false,
    "mode": "advisory",
    "timing": "t30_and_t70_parallel",
    "driver": "custom",
    "captureCommand": "",
    "serverCommand": "",
    "readyUrl": "",
    "readyTimeoutSeconds": 30,
    "captureTimeoutSeconds": 180,
    "teardownCommand": "",
    "artifactDir": ".workflow/state/visual_proof",
    "themes": ["light", "dark"],
    "viewports": ["1280x800"],
    "includePaths": [],
    "requireHumanApproval": true,
    "allowRemotePreviewOverlap": true
  }
}
```

### 3.2 Field Semantics and Fail-Closed Defaults

1. `enabled` (bool, default `false`): Master switch. When `false`, Makeflow takes an immediate zero-I/O no-op path across Targets 30, 70, and 75.
2. `mode` (`"strict"` or `"advisory"`, default `"advisory"`): In `"strict"` mode, missing or failed proof blocks Target 75. An explicit environment block with a reviewer handoff note overrides that block (`SCAR-VERIF-0006`). In `"advisory"` mode, missing capture surfaces as an explicit warning row in Target 75 without silent omission.
3. `timing` (`"t30_only"`, `"t70_parallel"`, or `"t30_and_t70_parallel"`, default `"t30_and_t70_parallel"`): Selects which workflow slots invoke capture.
4. `driver` (`"playwright"`, `"chrome_cdp"`, `"simulator"`, or `"custom"`, default `"custom"`): Selects built-in argument templates or delegates to a repository script in `captureCommand`.
5. `serverCommand` and `readyUrl`: Start an optional local dev server or emulator in its own process group. Poll `readyUrl` on loopback (`127.0.0.1` or `localhost`) only. Tear the server down before `verify-regression`.
6. `teardownCommand`: Optional driver cleanup hook (for example `xcrun simctl shutdown booted`) executed in `SignalTrap` `finally` blocks on both success and failure (`SCAR-VERIF-0002`).
7. `includePaths` (list of globs, default `[]`): Optional path filter (for example `["web/**", "lib/ui/**"]`). When non-empty and the ticket diff touches zero matching paths, visual verification marks itself `SKIPPED (no UI paths modified)` automatically.
8. `requireHumanApproval` (bool, default `true`): Forces explicit human visual confirmation at Target 75 and disarms Post-Commit Autopilot (`SCAR-VERIF-0001`).

### 3.3 Security and Production Safety Guardrails

- Validate `readyUrl` to allow only loopback hosts (`127.0.0.1`, `localhost`, `[::1]`) unless an explicit override is set (`SCAR-TEST-0008`).
- Prefer argv arrays or repo scripts with `shlex.quote` placeholder substitution (`lib/packs/gates.py`: `_substitute_command`). Reject shell metacharacters in driver templates.
- Reject `artifactDir` paths that escape the workspace root or point inside tracked source directories (`SCAR-TEST-0045`).

## 4. DAG Placement Option Matrix and Recommended Dual-Slot Architecture

GH-383 asks where visual verification should live in the Makefile DAG.
Three candidate architectures exist.

### 4.1 Option Comparison Matrix

| Criterion | Option A: Dual-Slot in 14-Target DAG (Recommended) | Option B: Target 30 Only | Option C: Dedicated Target 72 (`visual-proof`) |
| :--- | :--- | :--- | :--- |
| **DAG target count** | `14` (unchanged) | `14` (unchanged) | `15` (new target) |
| **Human pause gates** | `6` (unchanged, reuses `T75`) | `6` (unchanged, reuses `T45`/`T75`) | `7` (adds `T72` gate) |
| **Pre-commit defect detection (`SCAR-VERIF-0002`)** | Yes, catches UI flaws in `T30` before `T40` review and commit. | Yes, catches UI flaws in `T30`. | Late, catches UI flaws only after commit and push. |
| **Parallel local run during cloud previews (`SCAR-VERIF-0005`)** | Yes, supports `T70` parallel local capture while previews deploy. | No, cannot overlap slow `T70` cloud previews. | Yes, runs between `T70` and `T75`. |
| **Governance blast radius** | Low: preserves `TARGETS_CONFIG`, `PAUSE_GATE_TARGETS`, adapters, and hooks. | Lowest: touches `T30` and `T75` only. | High: alters `TARGETS_CONFIG`, `turn_boundary.py`, `state_machine.py`, `state_makefile.py`, `SKILL.md`, `AGENTS.md`, and all agent adapters. |
| **Non-UI repo complexity** | Zero added mental overhead. | Zero added mental overhead. | Adds conditional target skipping to every DAG diagram and transition table. |

### 4.2 Why Option A Wins

Option A satisfies every `SCAR-VERIF-*` invariant without mutating Makeflow's core 14-target state machine:

1. **Shift-left capture at Target 30 (`SCAR-VERIF-0002`, `SCAR-VERIF-0004`)**:
   - After unit tests pass and before `verify-regression` runs, the agent runs `make -f .workflow/state/Makefile verify-visual` when `includePaths` matches modified UI files.
   - The runner captures screenshots into `.workflow/state/visual_proof/`, shuts down the dev server and browser or simulator immediately, and prints captured frame paths.
   - The agent opens every PNG via `read_file` and submits canonical `visual_proof` findings via `workflow_submit_report`.
   - Mark any contrast, clipping, truncation, or overlap flaw as `FAIL (Blocking visual defect)`. Fix the UI defect inside Target 30 before Target 40 review or Target 50 commit.
2. **Optional parallel capture at Target 70 (`SCAR-VERIF-0005`)**:
   - A ticket can defer capture to Target 70 or re-capture after a rebase while slow cloud previews deploy. Run local `verify-visual` in parallel while `scripts/wait_ci.py` waits on remote CI checks.
   - Local capture never blocks on slow cloud preview jobs (`allowRemotePreviewOverlap: true`).
   - Teardown finishes before advancing to Target 75.
3. **Mandatory human visual sign-off at Target 75 (`SCAR-VERIF-0001`, `SCAR-VERIF-0006`)**:
   - Target 75 (`ready-to-land`) is already a mandatory human pause gate (`tool_calls: []`) before Target 80 (`gh pr merge`).
   - When `visualVerification.enabled` is `true` and UI paths changed, `ready-to-land` validates the `visual_proof` receipt alongside `70_bot_triage.json`.
   - The Target 75 chat summary displays a first-class `Verification Proof` row, lists each screenshot path and file size, and prints the agent's per-frame semantic observations.
   - The agent stops with `tool_calls: []` and asks whether the images validate ticket intent before Target 80 merge or reviewer handoff.

### 4.3 Interaction with Target 50 Post-Commit Autopilot

`SCAR-VERIF-0001` forbids merging on uninspected screenshots.
Therefore, autopilot must fail closed whenever human visual confirmation is pending:

1. Check whether `visualVerification.enabled` and `requireHumanApproval` are `true` and the diff matches `includePaths` (or `includePaths` is empty). When true, Target 75 (`ready-to-land`) calls `disarm_autopilot_if_armed` (`lib/gates/autopilot_gates.py`). The disarm reason states `"Visual verification requires human inspection at Target 75 (SCAR-VERIF-0001)"`.
2. An operator may inspect and approve exact tree-hash-matched `visual_proof` screenshots at Target 45 or Target 50 before arming autopilot. If zero files change afterward, a future enhancement can record `visualProofApprovedTreeSha` in `approvals.json`. That hash lets autopilot remain armed for unchanged UI trees.
3. Any `FAIL` or `BLOCKED` visual proof status always disarms autopilot immediately.

## 5. Canonical Artifact Storage, `visual_proof` Report Schema, and Pause-Gate Presentation

Makeflow prohibits regex-scraping Markdown prose for structured gate state (`SCAR-ARCH-0010`).
Visual verification must follow the exact Strategy + Registry pattern in `lib/state_reports.py`.

### 5.1 Ephemeral Artifact Storage

- Store captured PNGs in `.workflow/state/visual_proof/<run-id>/<step>-<theme>-<viewport>.png`.
- `.workflow/state/` is already excluded from Git by `ensure_git_exclude_workflow_dirs` in `lib/gates/state_makefile.py`.
- Screenshots never pollute `git status`, `approved_tree.txt`, or commit diffs (`SCAR-GIT-0023`).
- Avoid `tempfile.NamedTemporaryFile(delete=False)` during staging (`SCAR-LANG-PYTHON-STORAGE-0002`). Use `tempfile.TemporaryDirectory()` for scratch driver configs and promote completed PNGs atomically into `.workflow/state/visual_proof/`.
- Detect stale `.workflow/state/visual_proof/` directories in `lib/gates/intake_gates.py` at Target 10. Archive or unlink that directory inside `_finalize_completed_ticket` (`lib/gates/state_machine.py`) at Target 90 per `state.completedCardAction`.

### 5.2 Canonical `visual_proof` Report Schema (`lib/state_reports.py`)

Register `visual_proof` in `CANONICAL_REPORT_FILENAMES` as `35_visual_proof.json` (rendered to `35_visual_proof.md`), anchored to the active working tree hash (`tree_sha`):

| Field | Type and Validation Rule | Purpose |
| :--- | :--- | :--- |
| `ticket_id` | Non-empty canonical ticket ID | Links proof to active ticket. |
| `stage` | `"T30"` or `"T70"` | Records whether capture ran pre-commit or during Target 70 parallel CI wait. |
| `tree_sha` | 7 to 64 hex chars (`git write-tree` / `HEAD^{tree}`) | Detects stale screenshots after code edits (`SCAR-GIT-0023`). |
| `driver` | `"playwright"`, `"chrome_cdp"`, `"simulator"`, or `"custom"` | Records active capture backend. |
| `status` | `"PASS"`, `"FAIL"`, `"BLOCKED"`, or `"SKIPPED"` | Gate verdict enforced at Target 75. |
| `teardown_verified` | Boolean (`true` required for `"PASS"` or `"FAIL"`) | Confirms dev server, browser, and simulator shutdown completed (`SCAR-VERIF-0002`). |
| `frames` | List (`>= 1` when `status` is `"PASS"` or `"FAIL"`) of frame objects | Per-screenshot evidence entries. |
| `blocker_reason` | Non-empty string required when `status == "BLOCKED"` | Exact environment constraint (`SCAR-VERIF-0006`). |
| `reviewer_handoff_note` | Non-empty string required when `status == "BLOCKED"` | Ready-made PR handoff explanation (`SCAR-VERIF-0006`). |
| `summary` | Non-empty concise summary string | Rendered at the top of `35_visual_proof.md`. |

Each `frames` item enforces `SCAR-VERIF-0002` and `SCAR-VERIF-0004` structurally:

- `path`: Workspace-relative POSIX path under `.workflow/state/visual_proof/` (verified on disk, non-zero byte size).
- `bytes`: Positive integer file size.
- `sha256`: 64-character hex digest of the PNG file.
- `step`: Acceptance scenario or interaction step label.
- `theme`: Emulated theme (for example `"light"` or `"dark"`).
- `viewport`: Viewport dimensions (for example `"1280x800"`).
- `inspected_with_read_file`: Boolean (must be `true` for every frame when `status == "PASS"`).
- `observed_ui_state`: Non-empty description of what the frame actually shows against acceptance criteria.
- `defects`: List of observed contrast, clipping, truncation, or overlap defects. If any frame has non-empty `defects`, schema validation rejects `status: "PASS"` fail-closed (blocking `"Passed functionally"` whitewashing per `SCAR-VERIF-0002`).

### 5.3 Pause-Gate Presentation Contract (Target 45 and Target 75)

1. **At Target 30 (`FAIL`)**: When any frame records defects, `workflow_submit_report` rejects `PASS` and records `FAIL`. It instructs the agent to fix the UI code in Target 30 before proceeding. Never offer `"post as-is"` (`SCAR-VERIF-0002`).
2. **At Target 75 (`ready-to-land`)**:
   - Add an explicit **`Verification Proof`** row to the top-level Target 75 summary matrix (`PASS (N frames)`, `BLOCKED (<reason>)`, or `SKIPPED (no UI paths modified)`). Never bury blocked runs in footnotes (`SCAR-VERIF-0006`).
   - For `PASS`, list every frame with clickable `file://` path, byte size, theme/viewport, and observed UI state tied to acceptance criteria (`SCAR-VERIF-0004`).
   - For `BLOCKED`, display `blocker_reason` and the copy-ready `reviewer_handoff_note` prominently before requesting landing approval (`SCAR-VERIF-0006`).
   - Pause with zero tool calls (`tool_calls: []`) and ask explicitly whether the images validate ticket intent (`SCAR-VERIF-0001`).
   - Keep `makeflow` offline-first by default: never auto-upload local screenshots to external image hosts without explicit operator action.

## 6. Deterministic Teardown and Process-Group Safety

Browsers, Node dev servers, Flutter runners, and mobile simulators spawn deep child process trees.
Killing only the immediate shell wrapper leaks headless Chromium or emulator daemons, causing CPU contention during `verify-regression` (`SCAR-VERIF-0002`).

### 6.1 Required `SignalTrap` Process-Group Extension (`lib/signal_trap.py`)

`SignalTrap` already implements `threading.RLock`, shutdown-race closing in `register_subprocess`, two-phase `SIGTERM` broadcast under one shared `time.monotonic()` deadline, and main-thread-only `restore()` (`SCAR-LANG-PYTHON-SYS-0006`).
However, `SignalTrap` currently calls `proc.terminate()` and `proc.kill()` on individual PIDs across `_drain_subprocesses`, `_terminate_subprocess`, and `_wait_or_kill_subprocess`.
In contrast, `lib/packs/gates.py` (`_terminate_gate_process_tree`) kills POSIX process groups via `os.killpg(proc.pid, signal.SIGKILL)`.

Extend `SignalTrap` cleanly without breaking existing callers:

1. Add `process_group: bool = False` to `register_subprocess(self, proc, timeout=2.0, process_group=False)`. Callers spawning `start_new_session=True` children opt into group signaling.
2. Never pass `Popen(preexec_fn=os.setsid)` because `preexec_fn` deadlocks multithreaded Python pools (`SCAR-LANG-PYTHON-SYS-0006`). Use `start_new_session=True` on POSIX and `CREATE_NEW_PROCESS_GROUP` on Windows.
3. Update `_drain_subprocesses` Phase 1 and `_terminate_subprocess` to send `os.killpg(proc.pid, signal.SIGTERM)` when `process_group=True`. Fall back to `proc.terminate()` on Windows or `ProcessLookupError`. Updating `_terminate_subprocess` closes the late-registration shutdown race when `_signal_shutdown` is already active (`SCAR-LANG-PYTHON-SYS-0006`).
4. Update `_wait_or_kill_subprocess` to escalate stragglers with `os.killpg(proc.pid, signal.SIGKILL)`, then `proc.kill()`, then bounded `proc.wait(timeout=kill_timeout)`. Never call unbounded `proc.wait()` after `SIGKILL`.
5. Add `register_post_drain_cleanup` to `SignalTrap` for driver teardown hooks like `xcrun simctl shutdown booted`. Execute these callbacks inside `execute_cleanups()` strictly after draining subprocess groups (`SCAR-LANG-DART-VERIF-0003`).

### 6.2 Ordered Capture and Teardown Lifecycle

```text
[1] Start SignalTrap context (install SIGTERM/SIGINT handlers)
[2] Register optional teardownCommand via register_post_drain_cleanup
[3] If serverCommand set: spawn Popen(..., start_new_session=True)
    -> trap.register_subprocess(server_proc, timeout=5.0, process_group=True)
    -> poll loopback readyUrl with bounded monotonic deadline
[4] Spawn captureCommand Popen(..., start_new_session=True)
    -> trap.register_subprocess(capture_proc, timeout=5.0, process_group=True)
    -> wait with captureTimeoutSeconds budget
[5] finally (always runs on pass, fail, timeout, or signal):
    -> broadcast SIGTERM to capture_proc and server_proc process groups (os.killpg)
    -> wait against shared monotonic deadline, escalate via os.killpg(SIGKILL) + bounded wait(timeout=kill_timeout)
    -> reap zombies non-blockingly (os.waitpid(-1, os.WNOHANG))
    -> run post-drain teardownCommand hooks (for example xcrun simctl shutdown booted)
    -> assert zero registered children remain alive -> record teardown_verified: true
```

This guarantees simulators, browsers, and dev servers exit completely **before** the agent inspects PNGs or runs `verify-regression` (`SCAR-VERIF-0002`).

## 7. Scar Disposition Matrix and Scar Pack Coordination

### 7.1 Disposition for `SCAR-VERIF-0001` through `SCAR-VERIF-0006`

| Scar ID | Current State | Planned Disposition in Follow-Up Phases |
| :--- | :--- | :--- |
| `SCAR-VERIF-0001` | `active = 1` (override aligned to `T75`) | Keep active. Enforce structurally in Phase 4 (`ready-to-land` check + autopilot disarm). |
| `SCAR-VERIF-0002` | `active = 1` (override aligned to `T30`) | Keep active. Enforce structurally in Phase 2 (`SignalTrap` process-group teardown) and Phase 3 (`visual_proof` validator rejecting `PASS` with defects). |
| `SCAR-LANG-DART-VERIF-0003` | `active = 1` (`dart`/`flutter` override) | Keep active. Map simulator timeout fallback to the Phase 2 runner driver template and `GH-628` Chrome DevTools pack guidance. |
| `SCAR-VERIF-0004` | `active = 1` (override aligned to `T20`/`T30`) | Keep active. Enforce structurally via `inspected_with_read_file: true` and non-empty `observed_ui_state` in Phase 3. |
| `SCAR-VERIF-0005` | `active = 0` (deferred, null fields) | **Activate in Phase 4** with Simple English override aligned to Makeflow's `T70` parallel local proof (`scripts/wait_ci.py` + `verify-visual`) without referencing nonexistent `Target 72` or `GATE-06`. |
| `SCAR-VERIF-0006` | `active = 1` (override aligned to `T75`) | Keep active. Enforce structurally via required `blocker_reason` and `reviewer_handoff_note` fields rendered in Target 75 summary in Phase 4. |

### 7.2 Clean Boundary with MCP Scar Packs (`GH-627` and `GH-628`)

Makeflow defines Scar Packs in `lib/packs/manifest.py` (`VALID_PACK_KINDS = ("compliance", "application_mcp", "domain")`).
Open issues `GH-627` (Playwright MCP) and `GH-628` (Chrome DevTools MCP) complement `GH-383` without overlap:

| Concern | Owner | Rationale |
| :--- | :--- | :--- |
| **How to drive Playwright safely** (accessibility snapshots, deterministic waits, iframe/Shadow DOM, ephemeral browser contexts, console/network checks) | `GH-627` Playwright MCP Scar Pack | Tool-specific engineering knowledge scoped to repositories using `playwright-mcp`. |
| **How to drive Chrome DevTools safely** (loopback-only remote debugging, temp `--user-data-dir`, bounded network traces, SwiftShader WebGL flags, `Emulation.setEmulatedMedia`) | `GH-628` Chrome DevTools MCP Scar Pack | Tool-specific CDP hygiene scoped to repositories using `chrome-devtools-mcp`. |
| **When to capture, how to store/validate receipts, how to tear down process trees, and how to gate Target 75 + Autopilot** | Makeflow Core Visual Verification (`GH-383` follow-ups) | Tool-agnostic DAG lifecycle, canonical report persistence, `SignalTrap` safety, and human pause-gate authority (`SCAR-PROC-0102`). |

A user repository can enable `visualVerification` with a custom script without installing any Scar Pack.
Conversely, a repository using Playwright MCP or Chrome DevTools MCP gets both tool hygiene (from the pack) and deterministic DAG gating (from `visualVerification`).

## 8. Contract Touchpoints, Governance Blast Radius, and Phased Implementation Roadmap

### 8.1 Governance and Contract Touchpoints

Future implementation tickets touch Makeflow's protected governance surface.
Each follow-up ticket must declare affected governance files in its Target 20 plan (`SCAR-TEST-0012`).
When new core library modules join the governance toolchain, keep three registries synchronized: `CORE_GOVERNANCE_FILES` (`lib/guards/tdd_guard.py`), `GOVERNANCE_FILE_RELPATHS` (`lib/guards/pre_tool_guard.py`), and `skills/makeflow/references/03_tdd_and_code_quality.md`.

- **Config layer**: `default_config.json`, `lib/config/defaults.py`, `lib/config/normalizers.py`, `lib/config/loader.py`, `docs/configuration.md`, `skills/makeflow/references/13_configuration_and_user_preferences.md`.
- **Teardown and runner layer**: `lib/signal_trap.py`, new `lib/visual/` package (cohesive `VisualCaptureDriver` strategies, loopback readiness poller, runner), thin `scripts/visual_verify.py` (`BaseScript`, `SCAR-ARCH-0005`), `lib/gates/state_makefile.py` (`verify-visual` target).
- **Report layer**: `lib/state_reports.py`, `lib/report_renderers.py`, `mcp/server.py` (`workflow_submit_report` enum adding `visual_proof`).
- **DAG and gate layer**: `lib/gates/state_machine.py` (`T70 -> T75` check and `_finalize_completed_ticket` directory cleanup), `lib/gates/intake_gates.py` (Target 10 stale directory check), and `lib/gates/autopilot_gates.py` (fail-closed disarm). Also update `skills/makeflow/references/03_tdd_and_code_quality.md`, `skills/makeflow/references/07_ci_and_bot_triage.md`, and `skills/makeflow/data/scars_upstream/universal/SCAR-VERIF-0005.json`.

### 8.2 Phased Follow-Up Ticket Breakdown

Implement the subsystem in four small, independently shippable tickets.
Every follow-up test suite must assert exact denial codes and failure reasons rather than broad denial booleans (`SCAR-TEST-0050`).

| Phase | Proposed Ticket Scope | Primary Files | Exit Criteria |
| :--- | :--- | :--- | :--- |
| **Phase 1** | Opt-in `visualVerification` config schema, normalizers, env overrides, and empty-config fast no-op | `default_config.json`, `lib/config/{defaults,normalizers,loader}.py`, `docs/configuration.md`, `tests/test_config_cascade.py` | Cascaded config loads cleanly, invalid URLs/modes/paths fail with exact validation errors, default `enabled: false` is a zero-cost no-op. |
| **Phase 2** | `SignalTrap` POSIX process-group teardown (`start_new_session=True`, `os.killpg`) and `lib/visual/` runner + `scripts/visual_verify.py` | `lib/signal_trap.py`, `lib/visual/`, `scripts/visual_verify.py`, `lib/gates/state_makefile.py`, `tests/test_signal_trap.py`, `tests/test_visual_runner.py` | Hermetic process-tree tests prove grandchild processes exit on success, failure, timeout, and `SIGTERM` with zero orphans and `teardown_verified: true`. |
| **Phase 3** | Canonical `visual_proof` report (`35_visual_proof.json` / `.md`) in `lib/state_reports.py`, `lib/report_renderers.py`, `mcp/server.py`, and stale directory lifecycle | `lib/state_reports.py`, `lib/report_renderers.py`, `mcp/server.py`, `lib/gates/intake_gates.py`, `lib/gates/state_machine.py`, `tests/test_state_reports.py`, `tests/test_mcp_server.py` | Schema enforces `inspected_with_read_file`, rejects `PASS` when defects exist (`SCAR-VERIF-0002`), requires `blocker_reason` + `reviewer_handoff_note` on `BLOCKED` (`SCAR-VERIF-0006`), validates tree-SHA parity, and cleans `visual_proof/` directories at T10/T90. |
| **Phase 4** | Target 70 parallel local capture + Target 75 visual proof gate + fail-closed Autopilot disarm + activate `SCAR-VERIF-0005` | `lib/gates/state_machine.py`, `lib/gates/autopilot_gates.py`, `skills/makeflow/references/{03,07}_*.md`, `SCAR-VERIF-0005.json`, `tests/test_state_machine.py` | `ready-to-land` verifies opt-in `visual_proof`, disarms Autopilot on uninspected UI proof (`SCAR-VERIF-0001`), preserves zero overhead when disabled, and `make build-scars` passes with `SCAR-VERIF-0005` set to `active = 1`, `vetted = 1`, `override = 1`, non-empty `override_notes`, and populated curated prose. |

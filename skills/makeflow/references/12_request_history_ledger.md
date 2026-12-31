# 12. Request History Ledger

This manual describes the version-controlled history ledger that records completed tickets over the life of a repository.

## 1. Purpose of the Ledger

Chat sessions end, but the repository remains. The Request History Ledger records four things:

1. Every ticket completed through the Makefile Workflow.
2. Branch names, commit hashes, pull request links, and added test counts.
3. Synthetic Scars (process rules learned from past failures) earned during each task. The `scars_earned` list records merged core scar IDs and project-local `.workflow/scars/scars_registry.db` entries. Never make unreviewed core catalog edits on `main` at Target 90.
4. Completed local task numbers alongside `.workflow/tickets/LOCAL-<N>.json` for collision-free ID allocation.

## 2. File Locations and Formats

Store both ledger files inside `.workflow/` at the repository root:

- `.workflow/history.json`: Machine-readable JSON array of completed ticket records.
- `.workflow/history.md`: Human-readable markdown summary table.

### JSON Schema (`history.json`)

```json
[
  {
    "id": "GH-42",
    "issue_url": "https://github.com/owner/repo/issues/42",
    "title": "Fix login redirect timeout on HTTPS",
    "request": "Handle 301 and 308 redirects without dropping authorization header",
    "branch": "fix/42-login-redirect",
    "subprojects": ["backend"],
    "started_at": "2026-10-29T10:00:00Z",
    "completed_at": "2026-10-29T10:45:00Z",
    "commit_sha": "a1b2c3d4e5f6789012345678901234567890abcd",
    "pr_number": 45,
    "pr_url": "https://github.com/owner/repo/pull/45",
    "closes_issue": true,
    "tests_added": 3,
    "scars_earned": [
      "SCAR-AUTH-0002: Keep Authorization header on same-origin 308 redirects"
    ],
    "session_audit": {
      "total_calls": 2,
      "hit_calls": 2,
      "zero_hit_calls": 0,
      "hit_rate": 1.0,
      "zero_hit_rate": 0.0,
      "citation_comparison": {
        "returned_and_cited": ["SCAR-WIRE-0001"],
        "returned_not_cited": [],
        "cited_not_returned": []
      },
      "flight_recorder": {
        "pre_tool_denials": 0,
        "repeated_tool_retries": 0,
        "compaction_events": 0
      }
    }
  },
  {
    "id": "LOCAL-1",
    "issue_url": null,
    "title": "Add health endpoint",
    "request": "Add /api/health endpoint returning uptime and database ping",
    "branch": "feat/local-1-health-endpoint",
    "subprojects": ["backend"],
    "started_at": "2026-10-29T11:00:00Z",
    "completed_at": "2026-10-29T11:30:00Z",
    "commit_sha": "f1e2d3c4b5a6789012345678901234567890ef01",
    "pr_number": null,
    "pr_url": null,
    "closes_issue": false,
    "tests_added": 2,
    "scars_earned": []
  }
]
```

### Markdown Table Format (`history.md`)

`.workflow/history.md` is a derived view generated deterministically from `.workflow/history.json`.
Never hand-edit `.workflow/history.md` or read `.workflow/history.json`, `.workflow/history.md`, or full `CHANGELOG.md` into context at Target 90.

```markdown
# Repository Request History Log

| Date | Ticket | Summary | Branch | PR | Tests | Scars Earned |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-10-29 | [GH-42](https://github.com/owner/repo/issues/42) | Fix login redirect timeout on HTTPS | `fix/42-login-redirect` | [PR #45](https://github.com/owner/repo/pull/45) | +3 | `SCAR-AUTH-0002` |
| 2026-10-29 | LOCAL-1 | Add health endpoint | `feat/local-1-health-endpoint` | - | +2 | - |
```

### Target 90 CLI Helpers

Use `scripts/history_ledger.py` and `scripts/changelog.py` instead of full-file reads:

1. Append or upsert a ticket and re-render `.workflow/history.md` atomically:
   ```bash
   python3 scripts/history_ledger.py add --record-file <path>
   ```
   Pass `--upsert` to replace an existing ticket record.
   Explicit flags (`--id`, `--issue-url`, `--title`, `--request`, `--branch`, `--subprojects`, `--started-at`, `--completed-at`, `--commit-sha`, `--tests-added`) also work.
2. Rebuild `.workflow/history.md` from `.workflow/history.json` or check parity without mutating files:
   ```bash
   python3 scripts/history_ledger.py render
   python3 scripts/history_ledger.py render --check
   ```
3. Run compact lookups without loading the full ledger into context:
   ```bash
   python3 scripts/history_ledger.py query --ticket GH-42
   python3 scripts/history_ledger.py query --recent 5 --format markdown
   python3 scripts/history_ledger.py query --stats
   ```
4. Validate `.workflow/history.json` schema and `.workflow/history.md` parity:
   ```bash
   python3 scripts/history_ledger.py validate
   ```
5. Inspect only `## [Unreleased]` in `CHANGELOG.md` without reading older releases:
   ```bash
   python3 scripts/changelog.py show-unreleased --file CHANGELOG.md
   ```

## 3. Git Lifecycle by Repository Mode

Select the Git lifecycle that matches your branch protection settings:

### Mode 1: Pull Request Mode with Branch Protection

If branch protection forbids direct pushes to `main`, follow this lifecycle:
1. Update `.workflow/history.json`, `.workflow/history.md`, and `CHANGELOG.md` `## [Unreleased]` with a ticket-prefixed bullet during Target 75 on the feature branch.
2. Commit the updates to the feature branch with `git commit -m "docs(history): record <id>"` or `git commit -m "docs(changelog): add <id>"`.
3. Push the feature branch to update the pull request. Wait for required status checks to pass before requesting landing approval.
4. When `gh pr merge --squash` runs at Target 80, the pull request merges the ledger and changelog updates into `main`.
5. At Target 90, pull `main` to verify the ledger and changelog commits are present.

### Mode 2: Pull Request Mode with Direct Push Allowed

If direct pushes to `main` are permitted for automated workflows, follow this lifecycle:
1. Complete the pull request squash merge and branch deletion at Target 80.
2. Switch to `main` and pull the latest commits with `git checkout main && git pull --ff-only`.
3. Update `.workflow/history.json`, `.workflow/history.md`, and `CHANGELOG.md` `## [Unreleased]` with a ticket-prefixed bullet at Target 90.
4. For ledger-only commits, validate changed files with `python3 scripts/history_ledger.py validate`, `python3 scripts/changelog.py validate --file CHANGELOG.md`, and `make docs-check` and confirm zero failures.
5. Commit the updates with `git commit -m "docs(history): record <id>"` or `git commit -m "docs(changelog): add <id>"`.
6. Defer pushing `main` until after the Section 4 SemVer release decision so `git push origin main` runs once.

### Mode 3: Pure Git Mode

If the repository runs without pull requests, follow this lifecycle:
1. At Target 80, squash-merge the feature branch into `main` and delete the feature branch.
2. At Target 90, update `.workflow/history.json`, `.workflow/history.md`, and `CHANGELOG.md` `## [Unreleased]` with a ticket-prefixed bullet.
3. For ledger-only commits, validate changed files with `python3 scripts/history_ledger.py validate`, `python3 scripts/changelog.py validate --file CHANGELOG.md`, and `make docs-check` and confirm zero failures.
4. Commit the updates with `git commit -m "docs(history): record <id>"` or `git commit -m "docs(changelog): add <id>"`.
5. Defer pushing `main` until after the Section 4 SemVer release decision so `git push origin main` runs once.

## 4. Update Steps at Target 90

Run these steps during Target 90 after a pull request merges:

1. Run `make -f .workflow/state/Makefile codified-scars-consolidated` to enter Target 90 (`finish`) while keeping the session active. Create `.workflow/` if the directory does not exist.
2. Run `python3 scripts/scar_miner.py audit --workspace .` (or `--format markdown`) to inspect caught issues, `triageGuidance`, `askQuestionSpec`, `nextRequiredAction`, exposed scars, `automationCandidates`, and the session audit. It reads the active transcript from `gate_entry.json` or `compaction_cursor.json` without scanning other sessions. It compares scar citations against `20_plan.md` and `40_critic_review.md` and counts real `PreToolUse` denials. It also inspects session-exposed non-enforced SQLite scars read-only against `<agent_plugin_data>/scar_telemetry.db`. It filters candidates using `scars.automationExposureThreshold` (default `3`, overridable via `--threshold`). Already-enforced (`automated` or `hybrid`), unresolved, and below-threshold scars stay hidden for zero prompt noise. Follow the retrospective pre-triage rules and two-class split (`SCAR-HCI-0008`):
   - **Simple English and retrospective framing**: Apply this rule to every Target 90 summary and prompt. Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point. Frame Target 90 findings as retrospective items from earlier rounds, not live bugs. Treat `humanBriefingTemplate` and `candidates` as raw audit input. Never paste raw critic `wound`, `trap`, `diagnosticInvariant`, internal symbols, or line ranges verbatim into chat or `ask_question`. Describe both issues and potential resolutions in plain Simple English (for example, `"Contradictory CLI flags were accepted."`). Avoid unexplained jargon such as `regret signals`, bare `Axis 1`, or bare `D < N * C`.
   - **Abstract and pre-triage into two buckets**: Evaluate each caught issue before prompting the user. Generalize reusable rules across tickets. Never propose a scar for a one-off bug fixed in this ticket.
     - **Actionable** (prompt via `ask_question`): General, abstractable pitfalls that fit a reusable synthetic scar (`axis1`). This bucket also covers unaddressed bugs in this project (`axis3a`) or Makeflow (`axis3b`). Include only bugs not yet fixed and not yet tracked in an open issue.
     - **Already handled** (omit from `ask_question`): Ticket-specific bugs already fixed and tested in this ticket. This bucket also covers project or Makeflow issues already filed in an open issue. Summarize these items briefly in plain English in chat. Explicitly tell the user they can ask for full details on any item.
   - **Step 2a (Class 2 picker for Actionable items)**: When Actionable items exist, print a short Simple English retrospective summary in `PLANNER_RESPONSE` `content`. Include plain-language potential resolutions, the brief Already handled summary, and `file://` links. Call `ask_question` on that same step with 1 plain-English question per Actionable item. Adapt questions from `askQuestionSpec` without raw `file:line` dumps. Never collapse multiple Actionable items into fewer questions. Never defer the briefing until after `ask_question` returns. Plain-chat replies remain valid when you print the summary with `tool_calls: []` and the operator answers all Actionable items. When every caught item is Already handled, omit `ask_question`, print the brief plain-English summary inviting full details, and run `closeout`. When `regretSignalCount == 0`, skip `ask_question` and run `closeout --no-scars`.
   - **Step 2b (Class 1 full scar draft review)**: When the operator selects save under `axis1`, print the full abstract scar draft in plain chat. Include Title, Category, Wound, Trap, Circuit Breaker, Reflex, and Socratic Probe. Stop (`tool_calls: []`) for operator review before saving.
   - Inspect resolved paths with `python3 scripts/scar_miner.py paths --workspace .`. Ask the user to pick a tier: `.workflow/scars/scars_registry.db`, user-wide `<agent_plugin_data>/scars_registry.db`, or a custom SQLite database (`--custom-db`).
   - If the user enters a custom database, offer to save it into `scars.databases`. Run `python3 scripts/scar_miner.py save-config --db <path>` for `user-global`, `project-local`, or `both` configs.
   - Persist or override the scar in SQLite via `python3 scripts/scar_miner.py save` (with optional `--id <SCAR-ID>`). Never edit Tier 1 core catalog files on `main`.
   - When deterministic code enforces prose, transition the scar to `automated` or `hybrid`. Run `python3 scripts/scar_miner.py automate --tier project --id <SCAR-ID> --enforced-by <ref>`. Pass `--lifecycle hybrid` for partial guards, or use `--tier user` or `--tier custom --custom-db <path>`.
   - When `audit` or `closeout` surfaces non-empty `automationCandidates`, mention them briefly without blocking closeout. Each candidate lists `nExposed`, `nCited`, soak metrics, `D < N * C` context, and candidate checks (`hook_script`, `linter`, `ast_check`, or `semgrep`). To automate a local, user, or custom scar, run `python3 scripts/scar_miner.py automate-plan --tier <tier> --id <SCAR-ID>`. Print the four enforcement format options in chat and prompt via `ask_question` (`SCAR-HCI-0008`): Semgrep YAML rule, native linter, test or script, or prose. For Semgrep rules, print the three storage tiers and prompt via `ask_question`: `.workflow/rules/`, `<agent_plugin_data>/rules/`, or custom `semgrep.extraRuleDirs`. Then run `python3 scripts/scar_miner.py author-rule` to validate offline via `semgrep scan`, write the rule file, and set `enforced_by: "semgrep:<path>"`. Pass `--register-config-scope` for custom directories and `--lifecycle hybrid` when prose stays visible. For native linters or tests, run `scripts/scar_miner.py automate --tier <tier> --id <SCAR-ID> --enforced-by <ref>`. For bundled scars, offer an upstream automation proposal only after duplicate search and explicit human confirmation (`SCAR-PROC-0108`).
   - Offer to share general lessons, MIT Semgrep rules, or opt-in bundled scar feedback on `hedges333/makeflow-skill`. Check `gh` CLI access with `python3 scripts/scar_miner.py upstream-check`. Preview sanitized output first with `upstream-submit --preview --workspace .` or `upstream-feedback --mode stats` (or `--mode issue --axis axis1|axis3b`, or `--mode relevance --workspace .` with optional repeatable `--drop-term <term>` and `--issue <N>`). Pass `--semgrep-rule <path>` plus optional `--positive-example-file` and `--negative-example-file` to attach a scrubbed MIT Semgrep rule. Never include local paths or proprietary project code. Wait for explicit human approval (`SCAR-PROC-0108`) before running with `--approved`.
   - When active Scar Packs were mounted during the session, `audit` surfaces `mountedPacks` and `packFeedbackGuidance`. If live tool behavior contradicted a mounted pack scar, rule, gate, or rubric, run `python3 scripts/scar_miner.py pack-feedback --pack <id> --item-id <id> --item-kind <scar|rule|gate|rubric> --status <stale|contradicted> --summary "<details>"` (with optional `--output-mode ticket-draft`). This records `.workflow/state/90_pack_feedback.json` and outputs a refresh note or ticket draft without auto-creating GitHub issues (`SCAR-PROC-0108`). Closeout carries recorded feedback into `90_scar_mining_receipt.json`, and `make finish` cleans up `ticket_packs.json` and `90_pack_feedback.json`.
   - Run `python3 scripts/scar_miner.py closeout` before `make finish`. This seals `.workflow/state/90_scar_mining_receipt.json` (including `sessionAudit` and reconciled `queryRelevanceDeltas`) and records queried, cited, and bundled-only `(query_term, scar_id)` relevance counters idempotently in `<agent_plugin_data>/scar_telemetry.db`. Agents can also record explicit ratings via optional `scar_relevance` entries (`[{query, scar_id, relevant}]`) in `workflow_submit_report` (`archaeology`, `tdd_report`, `critic_review`). It also reports threshold-crossing `automationCandidates` without double counting. Pass `--no-scars` for zero issues. For one issue, pass `--saved`, `--hybrid`, `--automated`, `--dismissed --axis <axis>`, or `--already-handled --axis <axis> --reference <ref> --reason "<summary>"`. For multiple or mixed issues, pass repeatable `--candidate <index>:<disposition>:<axis>[:<scar-id-or-reference>]` or `--triage-json <path>` covering every item `1..N`. Each `--triage-json` entry uses `candidateIndex`, `disposition`, and `axis`, plus `scarId`, `reference`, `summary`, or `reason` as needed. `python3 scripts/scar_miner.py closeout --help` shows accepted container shapes (`candidates` or `axisTriage`) and a JSON example. Record each Already handled candidate with disposition `already_handled`, a plain-English `summary`, and a concrete `reference` (PR/test or open issue ID). Pass `--update-history` when the ticket exists in `.workflow/history.json` to attach path-free `session_audit` metrics.
   - After merging, update post-merge soak health locally without dirtying Git. Run `python3 scripts/maintain_scars.py soak --ticket <ID> --status healthy|hotfix|rollback`. Inspect cross-repo metrics via `python3 scripts/maintain_scars.py stats --tier all|core-md|bundled|user|project`.
3. Never read `.workflow/history.json`, `.workflow/history.md`, or full `CHANGELOG.md` into context at Target 90.
4. Record the completed ticket (including earned scar IDs in `scars_earned`) via `python3 scripts/history_ledger.py add --record-file <path>` (or explicit flags). This validates the record, appends to `.workflow/history.json`, and re-renders `.workflow/history.md` atomically in exact sync.
5. Check `## [Unreleased]` with `python3 scripts/changelog.py show-unreleased --file CHANGELOG.md`. If a ticket bullet is missing, add a ticket-prefixed bullet under `## [Unreleased]` in `CHANGELOG.md` using `python3 scripts/changelog.py add`. Start each bullet with the normalized ticket ID, such as `- GH-1234: Added feature` or `- LOCAL-1234: Added task`. In external projects, update `CHANGELOG.md` when it exists or when the user asks to create it.
6. Verify ledger parity with `python3 scripts/history_ledger.py validate` if needed.
7. If the ticket is a local ticket, run `python3 scripts/local_tickets.py close --ticket <id> --comment-file <file>` with the resolution summary.
8. For ledger-only commits, validate changed files with `python3 scripts/history_ledger.py validate`, `python3 scripts/changelog.py validate --file CHANGELOG.md`, and `make docs-check` before committing.
9. Commit the ledger and changelog updates locally when tracked in Git: `git commit -m "docs(history): record <id>"` or `git commit -m "docs(changelog): add <id>"`. Do not push yet under Mode 2 or Mode 3.
10. Describe the `Unreleased`, `patch`, `minor`, and `major` options in chat `content` on the `PLANNER_RESPONSE` step calling `ask_question` (`SCAR-HCI-0008`).
11. If the user selects `Unreleased` (or `release.promptOnFinish` is `false`), push once with `git push origin main` under Mode 2 or Mode 3. Then skip to step 16.
12. Move `## [Unreleased]` entries into `## [X.Y.Z] - YYYY-MM-DD` inside `CHANGELOG.md`. Keep an empty `## [Unreleased]` heading at the top.
13. Bump versions across all project manifests (such as `./plugin.json`, `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, or `package.json`) and docs (`SCAR-DOC-0020`).
14. Run the full repository test suite (`make test`) once and confirm zero failures before committing and tagging.
15. Under Mode 1, cut `release/vX.Y.Z`, commit with `git commit -m "docs(release): cut vX.Y.Z"`, and open a pull request. Under Mode 2 or Mode 3, commit with `git commit -m "docs(release): cut vX.Y.Z"`, create tag `vX.Y.Z`, and run `git push origin main vX.Y.Z`. Optionally run `gh release create vX.Y.Z --generate-notes`.
16. After the push succeeds for a GitHub issue, post `"Target 90: Workflow Complete"` with `gh issue comment <number> --body-file <file>`. If `planning.bddMode` is `full_gherkin`, include the executed BDD scenario names in the resolution comment. Use the same chat message to give a brief, high-level summary of delivered changes.
17. Release the ticket lock by running `make -f .workflow/state/Makefile release-intake` (`SCAR-SYS-0008`).
18. Run `make -f .workflow/state/Makefile finish` to print the pre-cleanup session audit summary and release the intake lock. It cleans up completed state cards per `state.completedCardAction` and renders `COMPLETE (make finish satisfied)` in `.workflow/state/99_next_action.md`:
   - If `state.completedCardAction` is `unlink` (default), `finish` removes intermediate cards `10_` through `80_` and `approved_tree.txt` from `.workflow/state/`.
   - If `state.completedCardAction` is `archive`, `finish` moves intermediate cards `10_` through `80_` and `approved_tree.txt` to `.workflow/archive/<ticket-id>/`.
19. Print the closing summary in chat.

### 4.1 Target 90 Closeout Under Post-Commit Autopilot

When verified human-armed Post-Commit Autopilot is active in `.workflow/state/approvals.json`:

1. Update `.workflow/history.json` and `.workflow/history.md` via `python3 scripts/history_ledger.py add` and update `CHANGELOG.md` via `python3 scripts/changelog.py add` (using `show-unreleased` to inspect `## [Unreleased]`). Never read full ledger or changelog files into context.
2. Run `python3 scripts/scar_miner.py closeout --workspace . --autopilot --update-history` without interactive pickers. This seals the full receipt in `.workflow/state/90_scar_mining_receipt.json` and attaches path-free `session_audit` metrics to `.workflow/history.json`. Under `--autopilot`, stdout emits a compact JSON summary (under 1.5 KB) by default. Pass `--verbose` (or `--full-output`) to print the full payload, or pass `--compact` on interactive runs. Autopilot stamps earlier-round regret signals as `autopilot_deferred` instead of human `axis2`. Running `--autopilot` without verified human-armed autopilot fails closed with exit code `2` (`SCAR-PROC-0102`).
3. Post the closing comment before finalize cleans `.workflow/state/`. Run `gh issue comment <number> --body-file <file>` for GitHub, or `python3 scripts/local_tickets.py close --ticket <ID> --comment-file <file>` locally.
4. Run `make -f .workflow/state/Makefile autopilot-finalize`. It runs `history_ledger.py validate`, `changelog.py validate --file CHANGELOG.md`, and `make docs-check` when configured. It commits and pushes dirty ledger files with `--no-progress`, using `HEAD:<default-branch>` on detached `HEAD`. Under Mode 1, it skips commit and push when clean. It disarms fail-closed on push rejection, releases locks after finish, and runs `make finish`.
5. Running `autopilot-finalize` skips the interactive SemVer release picker and clears `.workflow/state/approvals.json`. It prints a 2 to 4 line summary for deferred items or automation candidates without calling GitHub (`SCAR-PROC-0108`).
6. Run offline batch reviews at your convenience without blocking tickets:
   - Rank non-enforced active SQLite scars read-only: `python3 scripts/maintain_scars.py automation-candidates`
   - Inspect unreviewed autopilot-deferred regret summaries read-only: `python3 scripts/maintain_scars.py deferred-regrets`
   - Preview opt-in sanitized bundled telemetry before any GitHub post: `python3 scripts/scar_miner.py upstream-feedback --mode stats`

### 4.2 Canceling Abandoned or Epic-Converted Tickets (`make cancel`)

Use `make -f .workflow/state/Makefile cancel [REASON="..."]` instead of `make finish` for abandoned, declined, or Epic-converted tickets.
It works from any `ACTIVE` or `PARKED` target (`T10` through `T90`):

1. Obtain explicit human confirmation first. `PreToolUse` enforces `SCAR-PROC-0102` and blocks unilateral agent cancellation.
2. `make cancel` saves `status: "CANCELED"` and optional `cancelReason` in `.workflow/state/active_target.json`.
3. It cleans intermediate state cards per `state.completedCardAction` and removes transient runtime files and `.finish_alert_pending`.
4. It deletes review-round Git refs, releases `WorkspaceMutex` locks, renders `CANCELED` in `99_next_action.md`, and resets the terminal title.
5. `make cancel` never runs destructive Git commands (`SCAR-GIT-0025`, `SCAR-GIT-0031`).
6. It preserves dirty working trees and unmerged commits, and switches to the default branch only when clean with zero unique commits.
7. It leaves `CHANGELOG.md` and `.workflow/history.*` untouched.

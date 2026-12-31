# 04. Six Pillars Adversarial Review Orchestration (`Target 40`, `42`, and `45`)

This manual defines supervisor orchestration for Target 40 dispatch, Target 42 blocker triage, Target 45 review sign-off, and auto-remediation.
The compact worker audit protocol (Six Pillars rubric, Merkle and incremental diffs, verdict contract, and `40_critic_review.json` schema) lives in [`04_critic_protocol.md`](./04_critic_protocol.md).

Write all review reports, Blocker Digests, and Target 45 chat summaries in Simple English: Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point. Define unfamiliar technical terms plainly at first use.

---

## 1. Overview and Core Invariants

An author agent carries authoring bias and overlooks edge cases. An independent critic must inspect every staged diff before commit.

### 1.1 The Mandatory Un-Primed Context Gate
Every code change must pass adversarial review before commit. The critic must not share the builder's conversational history so false assumptions do not propagate.

### 1.2 The Dijkstra Blocker Barrier (`SCAR-REVIEW-0005`, `SCAR-PROC-0077`)
Adversarial review is an impassable boolean gate:
$$\text{CanAdvanceToTarget45} \iff \operatorname{Count}(\text{CriticBlockers}) = 0$$

If the critic reports any blocker:
1. Halt immediately at **Target 42 (`triaged-blockers`)**.
2. Do not draft commit messages or push code.
3. Present the Blocker Digest in chat and stop tool calls.
4. Proceed with remediation only after explicit human direction.

### 1.3 Anti-Anchoring Review Discipline
Inspect the problem contract, source invariants, and diagnostics before evaluating speculative issue snippets or author framing. See [`04_critic_protocol.md`](./04_critic_protocol.md) Section 1.

---

## 2. The Progressive Three-Tier Critic Hierarchy

The review invariant applies across all agent runtimes while adapting execution to host capabilities.

### Tier 3: Dedicated Subagent (Antigravity Orchestrator)
Launch `adversarial-critic` with `workers["adversarial-critic"].model` (default `"inherit"`).
- **Tool Permissions**: `agents/adversarial-critic.md` mounts read-only `run_command` for Git inspection. Mutating commands and edits stay prohibited. Read-only hermetic tests run only when `review.allowCriticHermeticTests: true` without an automated `T30 -> T40` gate.
- **Tool Restrictions**: `write_file`, `edit_file`, and subagent creation tools stay unmounted.
- **Model Selection**: Pass `workers["adversarial-critic"].model` verbatim (default `"inherit"`).

#### The Six Subagent Invariants:
1. **Sequential Read-Before-Define Barrier (`SCAR-PROC-0114`)**:
   Never invoke or define the critic in the same turn that reads this manual or `04_critic_protocol.md`. Complete the read in Turn $t$ before calling `invoke_subagent` in Turn $t+1$.
2. **Canonical Six-Pillar Headings & Blast Radius Canary**:
   Every critic report and Target 45 chat summary must use these six canonical level-3 headings from [`04_critic_protocol.md`](./04_critic_protocol.md):
   - `### 1. Intent`
   - `### 2. Verification`
   - `### 3. Architecture`
   - `### 4. Blast Radius`
   - `### 5. Reviewer Defense`
   - `### 6. Immune Defenses & Crash Antibodies`
   `Blast Radius` serves as a mandatory domain canary. Write complete Simple English prose under every heading with no sentence-count cap and link `.workflow/state/40_critic_review.md`. Never compress findings into a six-row summary table.
3. **Self-Contained Canonical Review Artifacts Across Rounds (`SCAR-PROC-0162`)**:
   Submit structured JSON via MCP `workflow_submit_report` (`reportType: "critic_review"`) in both subagent and supervisor modes. Run `make -f .workflow/state/Makefile promote-review ROUND=<N>` to promote `.workflow/state/40_critic_review.json` and `.workflow/state/40_critic_review.md`. Verify with `make -f .workflow/state/Makefile check-report REPORT_TYPE=critic_review`. Never write `.workflow/state/40_critic_review.md` manually or reduce it to a link stub.
4. **Exhaustive Round 1 Falsification & Anti-Single-Blocker Satisficing (`SCAR-PROC-0115`)**:
   Finding an initial blocker never excuses relaxing scrutiny on remaining paths or excusing new defects via legacy code.
5. **Post-Compaction Rubric Anchoring in `00_governance.md` (`SCAR-PROC-0121`)**:
   Pin the six canonical headings verbatim inside `.workflow/state/00_governance.md` at Target 00. Re-read `04_critic_protocol.md` if compaction occurs before a subsequent review round.
6. **Explicit Critic Protocol Path in Dispatch Prompt (`SCAR-PROC-0105`)**:
   When launching `adversarial-critic`, pass `skills/makeflow/references/04_critic_protocol.md` explicitly in the dispatch prompt so the critic audits against the slim worker protocol instead of loading supervisor pause-gate prose. When active matching Scar Packs provide `critic_rubric.md`, pass each active pack's resolved `critic_rubric.md` path verbatim alongside `04_critic_protocol.md`. Never pass `critic_rubric.md` for skipped or inactive packs. When `30_regression_receipt.json` carries `packCompliance`, `40_critic_review.md` renders `## Pack Compliance Audit` disclosing active packs, skipped packs with reasons, per-language coverage levels, advisory diagnostics, and validated waivers. When advisory packs emit warnings or crashes, `verify-regression` writes `.workflow/state/30_advisory_pack_report.md` and seals `advisoryReportSha256` inside `30_regression_receipt.json`. Copy `.workflow/state/30_advisory_pack_report.md` verbatim to `<brain>/advisory_pack_report.md` when `review.mirrorArtifact` is `true` and summarize every item in chat. Demote `<brain>/advisory_pack_report.md` with a tombstone when entering Target 50 or finishing the ticket.

### Tier 2: Ephemeral Generic Subagent (Baseline Multi-Agent Runtimes)
Launch a generic read-only worker (`Role: "Adversarial Code Reviewer"`, `TypeName: "research"`) using `workers["adversarial-critic"].model` (default `"inherit"`). Anchor `skills/makeflow/references/04_critic_protocol.md` and pass the `$APPROVED_TREE` hash inside the prompt.

### Tier 1: In-Session Role Switch (Single-Agent CLI Runtimes)
Adopt the Adversarial Reviewer persona in-session, follow [`04_critic_protocol.md`](./04_critic_protocol.md), submit `workflow_submit_report` (`reportType: "critic_review"`), and run `promote-review ROUND=<N>` (`SCAR-PROC-0162`). If blockers exist, return to author mode for reproduction tests and fixes.

### Dynamic Degradation Fallback Protocol (`SCAR-PROC-0051`)
If a Tier 3 or Tier 2 subagent fails from transient transport errors, fall back cleanly to Tier 1 without crashing. Audit `git diff origin/main...HEAD` against `04_critic_protocol.md`, submit `workflow_submit_report`, run `promote-review ROUND=<N>`, and verify `VERDICT: APPROVED (0 BLOCKERS)` before proceeding.

---

## 3. Target 40: Supervisor Dispatch and Merkle Lock

### 3.1 Verify Regression Receipt and Lock the Merkle Tree (`SCAR-GIT-0023`, `SCAR-DIFF-0005`, `SCAR-TEST-0012`)
Run the full active subproject regression sweep, stage all edits, lock the Git Merkle tree hash, and enter Target 40:
```bash
make -f .workflow/state/Makefile verify-regression
git add -A && git write-tree > .workflow/state/approved_tree.txt
make -f .workflow/state/Makefile adversarial-review
```
Verify `.workflow/state/30_regression_receipt.json` matches `.workflow/state/approved_tree.txt` and `git status --porcelain` shows zero untracked files.
If `origin/main` introduces merge conflicts at Target 40 or Target 45 (`SCAR-GIT-0020`), stop without altering Git state (`SCAR-GIT-0025`). Follow [`06_clean_commit_and_pr.md`](./06_clean_commit_and_pr.md) Section 1 before re-running Target 40 (`SCAR-PROC-0105`).

### 3.2 Model Picker Configuration Bypass and Interactive Turn Pause (GH-81)
If `.workflow/config.json` specifies `workers` or `"inherit"`, bypass the model picker prompt automatically.
Before dispatching `adversarial-critic` in `"subagent"` mode on long sessions, recommend `/compact` or a fresh session at Target 00 (`read-init-d`).
When model selection is unconfigured in interactive IDEs, prompt the user to select a deep-reasoning model and stop (`tool_calls: []`). Never dispatch `adversarial-critic` in the same turn as the model picker prompt.

### 3.3 Direct Merkle Tree Diff
Compute the diff directly from the Git object database per [`04_critic_protocol.md`](./04_critic_protocol.md) Section 2 without writing intermediate diff files to disk.
Run `git diff --stat --summary` first, inspect non-added files with path-scoped `--diff-filter=a -- <path-group>`, and read newly added (`A`) files directly.

### 3.4 Mandatory Machine-Readable Binary Verdict Header (`SCAR-PROC-0089`)
The critic report must end with `VERDICT: APPROVED (0 BLOCKERS)` or `VERDICT: REJECTED (<N> BLOCKERS)` per [`04_critic_protocol.md`](./04_critic_protocol.md) Section 4. Soft tokens and copy-paste code blocks are prohibited.

### 3.5 Single-Shot Subagent Lifecycle and Immediate Supervisory Halt (`SCAR-PROC-0089`, `SCAR-PROC-0095`)
After dispatching `adversarial-critic` via `invoke_subagent`, enforce Immediate Supervisory Halt (`tool_calls: []`) until `<SYSTEM_MESSAGE>` wakeup (`SCAR-PROC-0095`). Never negotiate with or send updated diffs to an existing critic subagent. Every review round requires a fresh un-primed subagent instance.

### 3.6 Canonical Target 40 Critic Review Report Promotion (`SCAR-PROC-0162`)
The critic submits `.workflow/state/40_critic_review_round<N>.json` via `workflow_submit_report(reportType="critic_review")` per [`04_critic_protocol.md`](./04_critic_protocol.md) Section 4 (including `non_blocking_observations` with `summary` and `recommended_action`).
Promote and verify the canonical review before advancing to Target 42 or Target 45:
```bash
make -f .workflow/state/Makefile promote-review ROUND=<N>
make -f .workflow/state/Makefile check-report REPORT_TYPE=critic_review
```

### 3.7 Incremental Tree-SHA Delta Auditing (Round 2+, GH-661)
When `promote-review ROUND=<N>` validates a round report, Makeflow records baseline metadata in `.workflow/state/40_review_rounds.json` and pins the tree SHA under `refs/makeflow/review/<ticket-slug>/round-<N>` without mutating commits or the index. Running `make finish` or `release-intake` deletes those ephemeral refs automatically.

Control incremental auditing with two config keys:
- `review.incrementalReaudit`: Boolean toggle (`true` default, env `MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_REAUDIT`).
- `review.incrementalMaxDeltaRatio`: Finite float in `(0.0, 1.0]` (`0.5` default, env `MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO`).

On `T30 -> T40`, Makeflow fails closed to a full `HEAD..working-tree` audit if any of six preconditions fail:
1. `review.incrementalReaudit` is `false`.
2. `minReviewRound < 2` or no valid prior baseline exists in `.workflow/state/40_review_rounds.json`.
3. `HEAD` changed since Round N (such as after rebase or merge in `T60 -> T40`).
4. `.workflow/state/20_plan.md` changed since Round N (such as after `T42 -> T20 -> T30`).
5. `git cat-file -e <prev_tree_sha>` fails or `.workflow/state/40_critic_review_round<N>.json` is missing or invalid.
6. The delta exceeds `review.incrementalMaxDeltaRatio` on changed lines, or on file ratio when the full diff touches 4 or more files.

When eligible, `T30 -> T40` emits `INCREMENTAL_REVIEW_SCOPE` with `previousRound`, `previousTreeSha`, `currentTreeSha`, delta stats, prior round path, and `git diff` commands.
Pass those values to the fresh Round N+1 critic following [`04_critic_protocol.md`](./04_critic_protocol.md) Section 2.2 (`auditScope`, `baseTreeSha`, `targetTreeSha`).
Keep `review.skipCriticReauditForNboOnly` independent of `review.incrementalReaudit`.

---

## 4. The Canonical Six Pillars (Worker Protocol Pointer)

The full Six Pillars rubric, Socratic probes, scar audit rules (`workflow_query_scars`), and `40_critic_review.json` schema live in [`04_critic_protocol.md`](./04_critic_protocol.md) Sections 3 and 4.
Anchor `skills/makeflow/references/04_critic_protocol.md` in every Target 40 dispatch (`SCAR-PROC-0105`).
All reports and Target 45 chat summaries must preserve these six exact level-3 headings:
- `### 1. Intent`
- `### 2. Verification`
- `### 3. Architecture`
- `### 4. Blast Radius`
- `### 5. Reviewer Defense`
- `### 6. Immune Defenses & Crash Antibodies`

---

## 5. Target 42: Blocker Triage Gate (`BLOCKERS > 0`)

When Target 40 yields `VERDICT: REJECTED (<N> BLOCKERS)`, enter Target 42 (`T40` to `T42`) during the critic wakeup turn before halting.

### 5.1 The Bounded Target 42 Blocker Airlock (`SCAR-PROC-0089`)
During a critic blocker wakeup turn, run only bounded Target 42 entry actions:
1. Submit structured review JSON via `workflow_submit_report` (`reportType: "critic_review"`) to write `.workflow/state/40_critic_review_round<N>.json` and `.workflow/state/40_critic_review_round<N>.md`. Run `make -f .workflow/state/Makefile promote-review ROUND=<N>` to promote `.workflow/state/40_critic_review.json` and `.workflow/state/40_critic_review.md` (`SCAR-PROC-0162`).
2. Run `make -f .workflow/state/Makefile triaged-blockers BLOCKERS=<N>` to enter Target 42 and record `.workflow/state/gate_entry.json`.
3. In Antigravity, when `review.mirrorArtifact` is `true` (default), mirror `.workflow/state/40_critic_review.md` verbatim to `<brain>/critic_review.md` with `write_file` (`Overwrite: true`, `UserFacing: true`, `RequestFeedback: true`). Skip mirroring when `false`.
4. Present the Blocker Digest in chat and stop tool calls (`tool_calls: []`) until human triage arrives (`SCAR-PROC-0102`).

Before explicit human triage arrives, never take any other action:
- Never edit source files or test files.
- Never run test commands or linters.
- Never send messages to, argue with, or negotiate with the critic.
- Never dispatch subagents or draft commit messages.
- Never advance past Target 42 (`make -f .workflow/state/Makefile implementation-diff APPROVED=1`).

Entering Target 42 during wakeup lets one human reply authorize `T42 -> T30` under `scripts/pre_tool_guard.py`.

### 5.2 The Blocker Digest
Present a four-section Blocker Digest in chat using the Simple English rule at the top of this manual.
Running `triaged-blockers` injects this template into gate output and `.workflow/state/99_next_action.md` using active `review.nboDisplayFormat`.
`PreToolUse` checks Target 42 chat conformance before allowing `T42 -> T30`, and `scripts/audit_transcripts.py --review-templates` audits transcripts.
1. **Blocker Manifest**: List every blocker ID, pillar, file location, wound, and trap.
2. **Remediation Strategy**: Propose a failing reproduction test and upstream root-cause fix for each blocker (`SCAR-ARCH-0009`). Avoid downstream workarounds unless upstream changes harm other subsystems.
3. **Documentation Impact**: Note any required documentation or changelog updates.
4. **Non-Blocking Observations (NBO) Summary**: When a rejected review round identifies NBOs, present an NBO summary in chat (`SCAR-PROC-0108`). Include full technical description, `file:line` location, impact, rationale, scope relationship, and proposed disposition (`Apply`, `Skip`, or `Defer to issue`).

Format Section 4 as numbered items when `review.nboDisplayFormat` is `"list"` (default).
Use the six-column table in Section 6.3 when `review.nboDisplayFormat` is `"table"`.
Never replace an observed problem with only a remediation plan:

```markdown
## Target 42: Blocker Digest (Round <N> - VERDICT: REJECTED (<K> BLOCKERS))

Full review report: `.workflow/state/40_critic_review.md` (run `/artifact` in Antigravity to view verbatim).

### 1. Blocker Manifest

1. **`BLOCKER-1`** (`<Pillar>`, `<file:line>`)
   - **Wound**: <Failure mode description from 40_critic_review.md.>
   - **Trap**: <Root cause defect from 40_critic_review.md.>
   - **Diagnostic Invariant**: <Required invariant from 40_critic_review.md.>

### 2. Proposed Remediation Strategy

- **`BLOCKER-1` fix (`SCAR-ARCH-0009`)**: <Failing reproduction test and upstream root-cause fix.>

### 3. Documentation Impact

- <Affected docs or None.>

### 4. Non-Blocking Observations (NBO) Summary (`SCAR-PROC-0108`)

1. **`NBO-1`** (`<Pillar>`, `<file:line>`)
   - **Observation**: <Concrete problem observed in 40_critic_review.md.>
   - **Impact & Rationale**: <Why this matters or why risk is low.>
   - **Scope Relationship**: `Very related` / `Somewhat related` / `Totally unrelated`
   - **Proposed Disposition**: `Apply` / `Skip` / `Defer to issue` - <Recommended action or skip rationale.>
```

### 5.3 Sovereign Human Direction
Halt and wait for explicit human steering (proceed with remediation, update docs, reject counterfeit blockers per `SCAR-INV-0003`, or adjust NBO dispositions).
After authorization, run `make -f .workflow/state/Makefile implementation-diff APPROVED=1` (or `humanBlockerTriageApproved: true`) to return `T42 -> T30`.
In Antigravity, demote `<brain>/critic_review.md` via `write_file` (`Overwrite: true`, `UserFacing: false`, `RequestFeedback: false`) with a tombstone (`SCAR-PROC-0103`).
Implement reproduction tests and fixes, then dispatch a fresh critic for Round $N+1$.

---

## 6. Target 45: Review Sign-Off Gate (`0 BLOCKERS`)

When Target 40 yields `VERDICT: APPROVED (0 BLOCKERS)`, submit `workflow_submit_report` (`reportType: "critic_review"`), run `make -f .workflow/state/Makefile promote-review ROUND=<N>` (`SCAR-PROC-0162`), and run `make -f .workflow/state/Makefile approved-review BLOCKERS=0` (or `blockersCount: 0`) to route `T40 -> T45`.
In Antigravity, mirror `.workflow/state/40_critic_review.md` verbatim to `<brain>/critic_review.md` when `review.mirrorArtifact` is `true` (default), or skip when `false`.

### 6.1 Merkle Tree Verification
Confirm the working tree still matches the locked Merkle tree:
```bash
test "$(git write-tree)" = "$(cat .workflow/state/approved_tree.txt)"
```

### 6.2 Canonical Prose Presentation
Present complete findings in chat under all six canonical headings using the Simple English rule at the top of this manual, with no sentence-count cap.
Add a `file://` link to `.workflow/state/40_critic_review.md` for unabridged prose.
Never paste the full critic review verbatim into chat and never compress findings into a summary table.
Running `approved-review` injects this template into gate output and `.workflow/state/99_next_action.md` using active `review.nboDisplayFormat`.
`PreToolUse` checks Target 45 chat conformance before allowing `T45 -> T50`, and `scripts/audit_transcripts.py --review-templates` audits transcripts.

### 6.3 Non-Blocking Observations (NBO) Matrix and 4-Step Triage Protocol (`SCAR-REVIEW-0012`, `SCAR-REVIEW-0028`, `SCAR-PROC-0108`)
Read `review.nboDisplayFormat` from `workflow_get_config`.
Format each NBO as a numbered item for `"list"` (default). Keep the observed problem under **Observation** and the proposed action or skip rationale under **Proposed Disposition**. Never replace the observed problem with only a proposed remediation:

```markdown
### Non-Blocking Observations (SCAR-PROC-0108)

1. **`NBO-1`** (`<Pillar>`, `<file:line>`)
   - **Observation**: <Concrete problem observed in 40_critic_review.md.>
   - **Impact & Rationale**: <Why this matters or why risk is low.>
   - **Scope Relationship**: `Very related` / `Somewhat related` / `Totally unrelated`
   - **Proposed Disposition**: `Apply` / `Skip` / `Defer to issue` - <Recommended action or skip rationale.>
```

When `review.nboDisplayFormat` is `"table"`, use this six-column table at Target 42 and Target 45:

```markdown
| # | Observation | Location | Impact & Rationale | Scope Relationship | Proposed Disposition |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `NBO-1` | <Concrete problem observed in 40_critic_review.md.> | `file:line` | <Why this matters or why risk is low.> | `Somewhat related` | `Apply` - <Recommended action or skip rationale.> |
```

Never label observations as `"Acknowledged"`. Apply the **4-Step Observation Triage Protocol**:
1. **Existing Issue Deduplication**: Search open issues with `gh issue list` (or tracker API) before proposing new tickets and link duplicates.
2. **Scope Relationship and Rollup**: Classify every observation relative to active ticket scope:
   - **Very related**: Triage as a blocker for `tdd-worker` and return to Target 30.
   - **Somewhat related**: Offer a plain-chat choice to roll up the fix or file a ticket.
   - **Totally unrelated**: Propose filing a new ticket subject to human approval.
3. **Conscious Dismissal**: Dismiss observations with negligible risk or outsized complexity using documented rationale without filing an issue.
4. **Human Escalation Gate**: Prohibit autonomous ticket creation without explicit human declaration.

At Target 42 and Target 45, present NBO recommendations in plain chat and stop (`tool_calls: []`). Never call `ask_question` at Target 42 or Target 45.

### 6.4 Single-Target Turn Airlock (`SCAR-PROC-0084`, `SCAR-PROC-0123`)
Target 45 is an absolute turn-ending airlock:
1. Confirm all accepted edits are tested and staged.
2. Do not look ahead to commit messages or pull request drafting.
3. Stop calling tools and wait for human review approval.
4. After approval, write `.workflow/state/50_commit_msg.txt` and run `make -f .workflow/state/Makefile commit APPROVED=1` (or `humanReviewApproved: true`). Demote `<brain>/critic_review.md` with a tombstone when mirrored (`SCAR-PROC-0103`). Makeflow validates `40_critic_review.json` and `approved_tree.txt` and records review approval in `.workflow/state/approvals.json`.

### 6.5 Live Socratic Cross-Examination
Target 45 lets operators ask live cross-examination questions while the author stays in context before commit approval.
Answer each question from verified code evidence while keeping the turn airlock intact.
If cross-examination uncovers a defect or unnecessary code, return to Target 30 (`implementation-diff FROM=T45`). Demote `<brain>/critic_review.md` with a tombstone if mirrored.

---

## 7. Opt-In Supervisor Auto-Remediation (GH-597)

By default, `review.autoRemediate` is `"off"` to preserve standard Target 42 and Target 45 pause gates.
Operators may opt in inside `.workflow/config.json` or user-global config so the supervisor fixes obvious findings while prompt cache stays hot.

### 7.1 Configuration Keys and Defaults
- `review.autoRemediate`: `"off"` (default), `"blockers"`, or `"blockers_and_recommended_nbos"`.
- `review.autoRemediateMaxRounds`: Positive integer cap (`1` default, bounded by `review.maxReviewRounds`).
- `review.skipCriticReauditForNboOnly`: Boolean toggle (`false` default) permitting `relock-nbo-remediation` after an `APPROVED` verdict with `Apply` NBOs.

### 7.2 Strict Read-Only Critic Boundary
Keep `agents/adversarial-critic.md` and `adapters/opencode/agents/adversarial-critic.md` strictly read-only with zero mutating permissions.
Run all code edits, targeted tests, `verify-regression`, `make test-static`, and `approved_tree.txt` re-locking in Target 30 via the supervisor or `tdd-worker`.

### 7.3 Blocker Auto-Remediation and Fail-Closed Target 42 Halts
When `review.autoRemediate` is `"blockers"` or `"blockers_and_recommended_nbos"` and Target 40 returns `REJECTED` (`blockers > 0`):
1. Run `promote-review ROUND=<N>` and transition `T40 -> T30` via `make -f .workflow/state/Makefile implementation-diff FROM=T40`.
2. Print the Round N four-section Blocker Digest in chat matching `review.autoRemediate: "off"` (Section 5.2 and `review.nboDisplayFormat`). Name the auto-remediated blockers and continue into Target 30 without pausing.
3. Apply fixes, run `verify-regression`, run `make test-static` (skip when `30_regression_receipt.json` seals `static_checks_included: true` on the same tree hash), re-lock `approved_tree.txt`, and run a fresh critic round.
4. Halt fail-closed at Target 42 (`triaged-blockers`) when `review.autoRemediateMaxRounds` expires, a blocker repeats, or remediation needs a Target 20 plan revision (`SCAR-PROC-0102`).
5. When a later round enters Target 45 via `approved-review`, print the full Six Pillars and NBO summary honoring `review.mirrorArtifact` and `review.nboDisplayFormat`. Append `### Auto-Remediation Applied` listing fixes, verification checks, and the updated tree hash.

### 7.4 Recommended NBO Auto-Remediation and Mandatory Target 45 Approval
When `review.autoRemediate` is `"blockers_and_recommended_nbos"` and Target 40 returns `APPROVED` with critic-recommended `Apply` NBOs:
1. Transition `T40 -> T30` via `make -f .workflow/state/Makefile implementation-diff FROM=T40`. Print the Round N Six Pillars and NBO summary matching `review.autoRemediate: "off"` (Sections 6.2 and 6.3). Name the `Apply` NBOs and continue into Target 30 without pausing. Apply only `Apply` NBOs.
2. When `review.skipCriticReauditForNboOnly` is `false`, run `verify-regression`, re-lock `approved_tree.txt`, and run a fresh Target 40 critic round.
3. When `review.skipCriticReauditForNboOnly` is `true`, run `make -f .workflow/state/Makefile relock-nbo-remediation`. The gate verifies the `APPROVED` review, `verify-regression`, and static checks (skipping duplicates when `static_checks_included: true` on that tree). It then re-locks `approved_tree.txt` and enters Target 45 (`AWAITING_DECLARATION`).
4. At Target 45, present the full review summary matching `review.autoRemediate: "off"` (Sections 6.2 and 6.3) with no sentence-count cap. Link `.workflow/state/40_critic_review.md` and honor `review.mirrorArtifact` and `review.nboDisplayFormat`. Annotate auto-applied versus human-decision NBOs. Append `### Auto-Remediation Applied` listing applied fixes, checks, and the updated tree hash, then stop (`tool_calls: []`) for explicit human approval (`SCAR-PROC-0102`).
5. Never auto-create GitHub issues for deferred or unrelated NBOs (`SCAR-PROC-0108`). `PreToolUse` denies autonomous `gh issue create` during review turns.

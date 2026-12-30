# 04. Six Pillars Adversarial Architecture & Code Review (`Target 40`, `42`, and `45`)

This manual defines the Six Pillars code audit, the Progressive Three-Tier Critic Hierarchy, the Git Merkle tree lock, and the human review gates.

---

## 1. Overview and Core Invariants

An agent that writes code possesses authoring bias. The author rationalizes compromises and overlooks edge cases. To guarantee software reliability, an independent critic must inspect the code diff with cold detachment.

### 1.1 The Mandatory Un-Primed Context Gate
Every code change must pass an adversarial code review before commit. The critic must not share the builder's conversational history. An un-primed context prevents the critic from inheriting the builder's false assumptions.

### 1.2 The Dijkstra Blocker Barrier (`SCAR-REVIEW-0005`, `SCAR-PROC-0077`)
Adversarial review is an impassable boolean gate:
$$\text{CanAdvanceToTarget45} \iff \operatorname{Count}(\text{CriticBlockers}) = 0$$

If the critic identifies any blocker:
1. The workflow halts immediately at **Target 42 (`triaged-blockers`)**.
2. The agent must not draft commit messages or push code.
3. The agent must present the Blocker Digest to the human operator and stop tool calls.
4. Remediation proceeds only after the human operator gives direction.

### 1.3 Anti-Anchoring Review Discipline
Handing an incumbent patch or speculative snippet to a review causes local polishing instead of structural problem solving. Inspect the problem contract, source invariants, and diagnostics first. Evaluate speculative issue snippets or author framing only afterward. Verify that the diff solves the structural root cause instead of refining an initial guess.

---

## 2. The Progressive Three-Tier Critic Hierarchy

The review invariant is universal across all agent runtimes. The execution mechanism adapts dynamically to the capabilities of the host environment:

### Tier 3: Dedicated Subagent (Antigravity Orchestrator)
When running in an orchestrator that supports subagents, launch `adversarial-critic` with `workers["adversarial-critic"].model` (default `"inherit"`).
- **Tool Permissions**: `agents/adversarial-critic.md` mounts `run_command` via `tools:` (prompt-restricted strictly to read-only Git commands: `git diff`, `git log`, `git status`). Mutating commands and file edits are strictly prohibited. If `.workflow/config.json` sets `review.allowCriticHermeticTests: true` without an automated `T30 -> T40` gate, the critic may run read-only hermetic unit tests.
- **Tool Restrictions**: `write_file`, `edit_file`, and subagent creation tools remain unmounted.
- **Model Selection**: Pass `workers["adversarial-critic"].model` verbatim (default `"inherit"`). The critic inherits the active model and `/effort`, or uses your configured review model.

#### The Six Subagent Invariants:
1. **Sequential Read-Before-Define Barrier (`SCAR-PROC-0114`)**:
   Never invoke or define the critic in the same turn that reads this manual. Wait for the file read tool to return in Turn $t$ before calling `invoke_subagent` in Turn $t+1$. Calling both in parallel causes prompt hallucination.
2. **Canonical Six-Pillar Headings & Blast Radius Canary**:
   The critic report and chat summaries must use the exact six canonical level-3 headings:
   - `### 1. Intent`
   - `### 2. Verification`
   - `### 3. Architecture`
   - `### 4. Blast Radius`
   - `### 5. Reviewer Defense`
   - `### 6. Immune Defenses & Crash Antibodies`
   `Blast Radius` serves as a mandatory domain canary. The critic writes clear, complete Simple English prose under every heading inside `.workflow/state/40_critic_review_round<N>.md`. In chat, the supervisor writes complete Simple English findings per heading with no sentence-count cap and links `.workflow/state/40_critic_review.md`. Never compress findings into a six-row summary table.
3. **Self-Contained Canonical Review Artifacts Across Rounds (`SCAR-PROC-0162`)**:
   In both subagent mode and supervisor mode, submit structured JSON via MCP `workflow_submit_report` (`reportType: "critic_review"`). The server writes `40_critic_review_round<N>.json` and `40_critic_review_round<N>.md` atomically. Run `make -f .workflow/state/Makefile promote-review ROUND=<N>` to promote `.workflow/state/40_critic_review.json` and `.workflow/state/40_critic_review.md`. Verify the promoted file with `make -f .workflow/state/Makefile check-report REPORT_TYPE=critic_review`. Transitions `T40 -> T42` and `T40 -> T45` strictly require valid canonical `40_critic_review.json` with zero Markdown-only fallback. Never write `.workflow/state/40_critic_review.md` manually or reduce it to a link stub.
4. **Exhaustive Round 1 Falsification & Anti-Single-Blocker Satisficing (`SCAR-PROC-0115`)**:
   Finding an initial blocker does not excuse relaxing scrutiny on remaining paths. The critic must evaluate all added or modified state flags across all enclosing control structures. Never excuse a new defect because older code has similar defects.
5. **Post-Compaction Rubric Anchoring in `00_governance.md` (`SCAR-PROC-0121`)**:
   Context compaction can evict earlier instructions. Pin the six canonical headings verbatim inside `.workflow/state/00_governance.md` at Target 00. Re-read this manual if context compaction occurs before a subsequent review round.
6. **Explicit Manual Reference in Dispatch Prompt (`SCAR-PROC-0105`)**:
   When launching `adversarial-critic`, the supervisor must explicitly pass `skills/makeflow/references/04_six_pillars_adversarial_review.md` in the dispatch prompt. Omitting this explicit path leads to shallow prompts and superficial reviews. When active matching Scar Packs provide `critic_rubric.md`, pass each active pack's resolved `critic_rubric.md` path verbatim alongside `04_six_pillars_adversarial_review.md`. Never pass `critic_rubric.md` for skipped or inactive packs. When `30_regression_receipt.json` carries `packCompliance`, `40_critic_review.md` renders a `## Pack Compliance Audit` section disclosing active packs, skipped packs with reasons, per-language coverage levels, advisory pack diagnostics, and validated waivers. When advisory packs emit warnings or crashes, `verify-regression` writes `.workflow/state/30_advisory_pack_report.md` and seals `advisoryReportSha256` inside `30_regression_receipt.json`. Copy `.workflow/state/30_advisory_pack_report.md` verbatim to `<brain>/advisory_pack_report.md` when `review.mirrorArtifact` is `true` and summarize every item in chat. Demote `<brain>/advisory_pack_report.md` with a tombstone when entering Target 50 or finishing the ticket.

### Tier 2: Ephemeral Generic Subagent (Baseline Multi-Agent Runtimes)
If the runtime supports subagents without specialized agent definitions, launch a generic read-only worker (`Role: "Adversarial Code Reviewer"`, `TypeName: "research"`). Set `Model` to `workers["adversarial-critic"].model` (default `"inherit"`). Package the full Six Pillars rubric and the `$APPROVED_TREE` hash inside the task prompt.

### Tier 1: In-Session Role Switch (Single-Agent CLI Runtimes)
In single-agent environments without subagent tools (such as Claude Code or basic CLIs), execute an In-Session Role Switch:
1. Temporarily adopt the Adversarial Reviewer persona.
2. Read the diff directly against origin/main.
3. Audit the diff with cold detachment across all six pillars.
4. Submit the evaluation via MCP `workflow_submit_report` (`reportType: "critic_review"`) and run `make -f .workflow/state/Makefile promote-review ROUND=<N>` to produce canonical `.workflow/state/40_critic_review.json` and `.workflow/state/40_critic_review.md` (`SCAR-PROC-0162`).
5. If blockers exist, revert to author mode to write failing reproduction tests and fixes before asking to commit.

### Dynamic Degradation Fallback Protocol (`SCAR-PROC-0051`)
If a Tier 3 or Tier 2 subagent fails due to transient network or transport errors:
1. Do not crash or dump stack traces.
2. Fall back seamlessly to **Tier 1 (In-Session Role Switch)**.
3. Inspect `git diff origin/main...HEAD` directly, submit structured JSON via MCP `workflow_submit_report` (`reportType: "critic_review"`), and run `make -f .workflow/state/Makefile promote-review ROUND=<N>` to generate canonical `.workflow/state/40_critic_review.json` and `.workflow/state/40_critic_review.md` (`SCAR-PROC-0162`).
4. Ensure `VERDICT: APPROVED (0 BLOCKERS)` is verified before proceeding.

---

## 3. Target 40: Adversarial Review Protocol

### 3.1 Verify Regression Receipt and Lock the Merkle Tree (`SCAR-GIT-0023`, `SCAR-DIFF-0005`, `SCAR-TEST-0012`)
Run the full active subproject regression sweep first. Stage all changes, record the Git Merkle tree hash, and enter Target 40:
```bash
make -f .workflow/state/Makefile verify-regression
git add -A && git write-tree > .workflow/state/approved_tree.txt
make -f .workflow/state/Makefile adversarial-review
```
Verify that `.workflow/state/30_regression_receipt.json` matches `.workflow/state/approved_tree.txt` and that zero untracked files remain (`git status --porcelain` is clean). The tree hash and regression receipt provide an immutable cryptographic anchor.

If upstream `origin/main` introduces merge conflicts at Target 40 or Target 45 (`SCAR-GIT-0020`), stop without altering Git state (`SCAR-GIT-0025`) and apply `06_clean_commit_and_pr.md` Section 1. Inspect the upstream commit summary and conflicting hunks, classify trivial/mechanical versus complex/semantic complexity, and report trade-offs. For complex conflicts, prompt the operator whether to approve a conflict-resolution plan or revise `.workflow/state/20_plan.md` at Target 20 before dispatching `tdd-worker`. After operator-approved conflict resolution, run `verify-regression`, re-lock `.workflow/state/approved_tree.txt` (`SCAR-GIT-0023`), run `make test-static`, and run a fresh Target 40 `adversarial-critic` re-audit (`SCAR-PROC-0105`).

### 3.2 Model Picker Configuration Bypass and Interactive Turn Pause (GH-81)
If `.workflow/config.json` specifies `workers` or `"inherit"`, bypass the model picker prompt. The workflow honors configured worker modes and model settings automatically.
Before dispatching `adversarial-critic` in `"subagent"` mode on long sessions, recommend running `/compact` or opening a fresh session at Target 00 (`read-init-d`) so prompt cache expiry stays cheap.
When model selection is unconfigured in interactive IDE environments, prompt the human user to switch to a deep-reasoning model.
Stop tool calls (`tool_calls: []`) to pause the turn before critic dispatch. Never dispatch `adversarial-critic` in the same turn as the model picker prompt.

### 3.3 Compute Direct Merkle Tree Diff
The critic computes the diff directly from the Git object database:
```bash
APPROVED_TREE=$(cat .workflow/state/approved_tree.txt)
git diff $(git merge-base HEAD origin/main) "$APPROVED_TREE"
```
Do not serialize intermediate diff files to disk. Intermediate diff files risk truncated redirects and formatting errors.

### 3.4 Mandatory Machine-Readable Binary Verdict Header (`SCAR-PROC-0089`)
The critic report must conclude with an exact binary verdict header:
```text
VERDICT: APPROVED (0 BLOCKERS)
```
or
```text
VERDICT: REJECTED (<N> BLOCKERS)
BLOCKERS:
  - ID: BLOCKER-1
    PILLAR: <Pillar Name>
    LOCATION: <File:Line>
    WOUND: <Failure mode description>
    TRAP: <Root cause defect>
    DIAGNOSTIC_INVARIANT: <Invariant that must be satisfied>
```
Soft tokens (such as `REQUEST_CHANGES` or `NEEDS_WORK`) are prohibited. The critic must not supply copy-paste implementation code blocks.

### 3.5 Single-Shot Subagent Lifecycle and Immediate Supervisory Halt (`SCAR-PROC-0089`, `SCAR-PROC-0095`)
After dispatching `adversarial-critic` via `invoke_subagent`, enforce Immediate Supervisory Halt (`tool_calls: []`) until `<SYSTEM_MESSAGE>` wakeup (`SCAR-PROC-0095`). Never negotiate with, argue with, or send updated diffs to an existing critic subagent. Each review round requires a fresh, un-primed subagent instance.

### 3.6 Canonical Target 40 Critic Review Report Schema (`40_critic_review.json`, `SCAR-PROC-0162`)

Submit all required fields via `workflow_submit_report(reportType="critic_review", payload=...)` and promote with `make -f .workflow/state/Makefile promote-review ROUND=<N>`:

| Field | Type and Adequacy Rule | Purpose |
| :--- | :--- | :--- |
| `round` | Positive integer (`>= 1`) | Review round number matching `40_critic_review_round<N>.json`. |
| `verdict` | `"APPROVED"` or `"REJECTED"` | Binary verdict matching `len(blockers)` (`APPROVED` requires `0` and `REJECTED` requires `>= 1`). |
| `pillars` | Object with all 6 keys (`intent`, `verification`, `architecture`, `blast_radius`, `reviewer_defense`, `immune_defenses`) | Non-empty unfenced Simple English prose for every canonical pillar. |
| `blockers` | List of `{id, pillar, location, wound, trap, diagnostic_invariant}` | Structured blockers when `verdict` is `"REJECTED"`, or an empty list when `"APPROVED"`. |
| `non_blocking_observations` | List of `{id, pillar, location, relationship, disposition, summary, recommended_action}` | Scope-triaged observations per `SCAR-PROC-0108`. `summary` states the observed problem. `recommended_action` states the proposed fix or dismissal rationale. |
| `pillar_summaries` | Optional object mapping pillar keys to Simple English strings | Clear Simple English summaries per pillar for Target 45 chat output. |
| `auditScope` | Optional `"full"` or `"incremental"` | Records whether the round audited the full feature diff or a tree-SHA remediation delta. |
| `baseTreeSha` | Optional 7 to 64 hex Git SHA (required when `auditScope` is `"incremental"`) | Prior round baseline Git tree SHA used for `git diff <baseTreeSha> <targetTreeSha>`. |
| `targetTreeSha` | Optional 7 to 64 hex Git SHA (required when `auditScope` is `"incremental"`) | Active locked Git tree SHA reviewed in this round. |

Run `make -f .workflow/state/Makefile check-report REPORT_TYPE=critic_review` to verify canonical `.workflow/state/40_critic_review.json` before advancing to Target 42 or Target 45.

### 3.7 Incremental Tree-SHA Delta Auditing (Round 2+, GH-661)

Every review round already writes a real Git tree object through `compute_working_tree_hash()`.
When `promote-review ROUND=<N>` validates a canonical round report, Makeflow records Round N baseline metadata in `.workflow/state/40_review_rounds.json`.
It also pins the tree SHA under an ephemeral local ref (`refs/makeflow/review/<ticket-slug>/round-<N>`) with zero commits, zero branches, and zero index mutations.
Running `make finish` or `release-intake` deletes all `refs/makeflow/review/<ticket-slug>/*` refs automatically.

Control incremental auditing with two config keys:

- `review.incrementalReaudit`: Boolean toggle (`true` default, env `MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_REAUDIT`).
- `review.incrementalMaxDeltaRatio`: Finite float in `(0.0, 1.0]` (`0.5` default, env `MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO`).

On `T30 -> T40` entry, Makeflow computes incremental eligibility deterministically and fails closed to a full `HEAD..working-tree` audit if any of six preconditions fail:

1. `review.incrementalReaudit` is `false`.
2. `minReviewRound < 2` or no valid prior round baseline exists in `.workflow/state/40_review_rounds.json`.
3. `HEAD` changed since Round N (such as after rebase or merge in `T60 -> T40`).
4. `.workflow/state/20_plan.md` changed since Round N (such as after `T42 -> T20 -> T30`).
5. `git cat-file -e <prev_tree_sha>` fails or `.workflow/state/40_critic_review_round<N>.json` is missing or invalid.
6. The remediation delta exceeds `review.incrementalMaxDeltaRatio` of the full diff on changed lines, or on file ratio when the full diff touches 4 or more files.

When eligible, `T30 -> T40` emits `INCREMENTAL_REVIEW_SCOPE` with `previousRound`, `previousTreeSha`, `currentTreeSha`, delta stats, `.workflow/state/40_critic_review_round<N>.json`, and exact `git diff` commands.
The fresh Round N+1 `adversarial-critic` reads `.workflow/state/40_critic_review_round<N>.json`.
It inspects `git diff --stat <prev_tree_sha> <current_tree_sha>` and `git diff <prev_tree_sha> <current_tree_sha>`.
It verifies every Round N blocker and applied NBO, then audits the delta across all Six Pillars.
When a delta alters a public signature or schema, it inspects untouched callers.
It carries forward unchanged Round N findings for untouched files.
Keep `review.skipCriticReauditForNboOnly` independent and orthogonal to `review.incrementalReaudit`.

---

## 4. The Canonical Six Pillars (Polyglot Engineering Audit)

The critic evaluates the diff against six engineering pillars. Every pillar, blocker, and non-blocking observation must use clear, complete Simple English prose: Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point. Define unfamiliar technical terms plainly at first use. The `workflow_submit_report` tool, `promote-review`, and `check-report REPORT_TYPE=critic_review` enforce these rules deterministically outside protected spans.

### 1. Intent
- **Requirement Completeness**: Does the diff fulfill all issue requirements without scope creep, unneeded refactorings, or piggybacking?
- **Project-Adaptive Documentation Standard & Documentation Tree (Progressive Disclosure) (`SCAR-PROC-0159`, `SCAR-DOC-0016`)**: Does the diff follow the planned project or language documentation standard from `skills/makeflow/references/polyglot/<lang>.md`? Does it satisfy dual-audience documentation with operational instructions for maintainers and clear guides for end consumers organized as a progressive disclosure tree?
- **Changelog and Release Hygiene**: If user-facing behavior changed, did the author add a ticket-prefixed entry under `## [Unreleased]` in `CHANGELOG.md` without bumping release versions prematurely?
- **Socratic Probe**: Does this diff contain any edit that is not strictly required to resolve the ticket?

### 2. Verification
Test-Driven Development (TDD) is the core discipline of this workflow. The critic must rigorously verify that the builder followed TDD methodology and engineered comprehensive, hermetic tests rather than shallow happy-path checks:

- **Red-Green-Refactor Protocol with Failure Falsification**:
  - Did the builder author failing reproduction tests *before* modifying production code?
  - Was each test proven genuine through failure falsification? Verify that tests cannot pass tautologically (`SCAR-TEST-0047`) or vacuously (`SCAR-TEST-0050`).
  - For negative guard tests, confirm fixtures pass without the guard and assertions verify the exact denial code (`SCAR-TEST-0050`).
  - If a bug fix is claimed, does the test fail when the fix is removed or reverted?
- **Comprehensive Boundary and Input Domain Testing**:
  - Does the test suite probe the full operational envelope, rather than a single nominal input?
  - **Boundary Limits**: Are empty collections, zero values, negative values, maximum integer limits, single-item collections, and off-by-one indices explicitly exercised?
  - **Negative and Error Paths**: Are malformed inputs, schema violations, timeout expiries, missing required fields, and permission rejections verified? Do negative tests assert exact error types or denial reasons (`SCAR-TEST-0050`)?
  - **State Machine Invariants**: Does the test diff maintain a 1-to-1 bijection with all state transitions, entry conditions, exit invariants, and rollback steps?
- **Defensive and Fallback Branch Preservation (`SCAR-TEST-0024`)**:
  - Are fallback branches (`else { super.method(); }`, default switch branches, and catch handlers) thoroughly exercised?
  - Prohibit deleting defensive branches or error-recovery logic simply to game coverage metrics.
- **Genuine Verification vs Counterfeit Mock-Only Coverage (`SCAR-LANG-DART-ARCH-0018`)**:
  - Does the test suite verify real domain logic, data transformation, and serialization contracts?
  - Reject counterfeit tests that merely assert that a mock was called while leaving real logic and boundary conditions unexercised.
  - Ensure mock fixtures conform strictly to real interface types and invariants.
- **Hermetic Test Isolation (`SCAR-TEST-0008`, `SCAR-TEST-0011`)**:
  - Do tests run completely in memory, in temporary directories, or against hermetic mock fixtures?
  - Zero live production databases, cloud APIs, or mutable host files may be accessed during tests.
  - For network protocols, background daemons, or sockets, do tests bind exclusively to self-contained ephemeral loopbacks (`127.0.0.1:0` or temporary Unix domain sockets)? Unmanaged host daemons are strictly prohibited.
- **Burden-Balance Analysis (`SCAR-TEST-0011`)**:
  - Does the test plan achieve deep boundary confidence without placing an excessive burden on execution time or dependencies?
  - Surface-only testing is prohibited when hermetic boundary testing is feasible.
- **Socratic Probe**: Could any new or modified test pass even if the underlying defect remained active in production?

### 3. Architecture
- **Contract and Symmetry Compliance**: Does the diff follow established project patterns and type contracts?
- **API Diamond Invariant (`SCAR-API-0006`)**: Does the design maintain a minimal, stable core spine with rich compositional periphery?
- **Anti-Speculative Defenses and Caller Grounding (`SCAR-ARCH-0007`)**: Does the diff defend only against inputs and states reachable by verified, real callers? Prohibit speculative defense layers, multi-source prose regexes, or unrequested CLI flag-order permutation handling for internal scripts invoked only by deterministic targets. Balance "the problem could occur" against "the problem will occur": if an edge case is certain to occur for actual callers, it must be addressed; if it is merely hypothetical problem-hunting without observed failures, defer defense until a bug is observed or reported.
- **Design Pattern Discipline**: Does the code use suitable Gang of Four or Game Programming Patterns (`14_design_patterns_and_architecture.md`) without introducing unnecessary abstraction layers?
- **Persistence Boundaries**: Does the code use an ORM for standard entity relationships? If processing high-volume datasets, are parameterized queries cleanly encapsulated behind repository interfaces? Are all runtime values bound via parameters and dynamic SQL identifiers validated against static allowlists (`SCAR-SEC-0014`)?
- **Structural Decoupling**: Are user interfaces, business logic controllers, and runtime entry points cleanly separated?
- **Polyglot Layer Separation and Structural Debt Triage (`SCAR-ARCH-0008`)**: Does the diff respect `skills/makeflow/references/polyglot/<lang>.md` and one-way dependencies (`entrypoints -> library`)? Treat new layer-boundary violations introduced in the diff as Pillar 3 Blockers. Treat pre-existing structural debt in adjacent legacy files as Non-Blocking Observations (`SCAR-PROC-0108`) to prevent unapproved mid-ticket directory reorganizations.
- **Upstream Root-Cause Remediation (`SCAR-ARCH-0009`)**: Does the diff fix defects upstream at the earliest safe boundary instead of adding downstream workarounds? Can downstream defensive branches be removed when fixing the upstream contract keeps other subsystems safe?
- **Preserve Structured Data (`SCAR-ARCH-0010`)**: Does the diff preserve structured JSON or typed records instead of serializing fields into Markdown prose and scraping them back with regexes? Can downstream consumers read one shared structured store?
- **Socratic Probe**: Does this design create tight coupling or premature abstractions that will complicate future maintenance?

### 4. Blast Radius
- **Cross-Module Regressions**: What are the risks to sibling modules, callers, database schemas, and downstream consumers?
- **Caller In-Degree**: Did the diff account for all callers and mock implementations of modified interfaces?
- **Chesterton's Fence**: Did the author preserve historical bug guards found in `git log`? If removing a guard, is the historical context explained?
- **Dependency Bounds**: Are upstream and downstream dependency bounds updated appropriately?
- **Concurrent Ticket Collision**: Does this change conflict with concurrent in-flight branches or shared resources?
- **Socratic Probe**: If this change breaks production at 3 AM, what is the exact failure cascade?

### 5. Reviewer Defense
- **Intentional Non-Changes**: What trade-offs were made, and why were alternative approaches or untouched adjacent files intentionally left alone?
- **Anticipation of Questions**: What questions will external human maintainers or automated bots raise? Are proactive explanations included?
- **Documentation Content Accuracy and Code Snippet Parity (`SCAR-LANG-DART-DOC-0007`, `SCAR-PROC-0159`)**: Do doc comments accurately describe every parameter, return type, raised exception, and usage example? Are documentation and README code snippets updated to match new API signatures and lifecycle invariants?
- **Essential vs Counterfeit Invariants (`SCAR-INV-0003`)**: Does the code defend essential business invariants rather than brittle implementation details?
- **Simple English Compliance**: Do comments, plans, commit messages, and your own review prose follow this rule? Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point. Keep procedural sentences at 20 words or fewer. Define unfamiliar technical terms plainly at first use.
- **Socratic Probe**: What is the strongest objection an external reviewer could raise against this diff?

### 6. Immune Defenses & Crash Antibodies
- **Two-Tier Scar Audit**: Audit the diff against Tier 1 core scars in `skills/makeflow/references/scars/`. Query `.workflow/scars/scars_registry.db` and configured `scars.databases` tiers via `workflow_query_scars` (`workflowPhase: "Target 40: review"`, diff-focused `query` keywords).
- **Doc Comment Formatting & Machine-Extractable Documentation Tree Buildability (`SCAR-PROC-0159`)**: Do modified doc comments follow language parser syntax? Does the documentation tree compiler build cleanly without warnings, invalid references, or broken links?
- **Sensitive Runtime Boundaries**: Did the diff touch asynchronous streams, event loops, lifecycles, memory, or cache storage?
- **Asynchronous 4-Tuple Contract**:
  1. Re-check mounted or open state after asynchronous suspensions.
  2. Re-throw unexpected errors in intermediate catch blocks.
  3. Release acquired locks in guaranteed `finally` blocks.
  4. Cancel pending timers or background subscriptions on teardown.
- **Strict Exception Isolation (`SCAR-LANG-DART-ERR-0002`, `SCAR-LANG-DART-ERR-0003`)**:
  Do boundary observers and catch blocks catch specific recoverable exception types (e.g. `on Exception catch`)? Broad, silent error-swallowing blocks (such as bare `catch` or catching root `Object`) are strictly prohibited.
- **Defensive Validation & Range Clamping**:
  - Handle null pointers and empty collections explicitly.
  - Use `NULL` rather than sentinel dummy numbers (`-1`, `0.0`) (`SCAR-DATA-0012`).
  - Enforce explicit sanity envelopes (`min <= value <= max`, finite, non-NaN) on calculated numbers before external or irreversible calls (`SCAR-ARCH-0024`). Fail closed on irreversible operations instead of silently clamping, and reserve range clamping for safe bounded parameters.
  - Return unmodifiable snapshots of internal collections.
- **Socratic Probe**: What unexpected runtime exception or resource leak could crash this process under extreme load?

---

## 5. Target 42: Blocker Triage Gate (`BLOCKERS > 0`)

If Target 40 yields `VERDICT: REJECTED (<N> BLOCKERS)`, enter Target 42 (`T40` to `T42`) during the critic wakeup turn before halting.

### 5.1 The Bounded Target 42 Blocker Airlock (`SCAR-PROC-0089`)
During a critic blocker wakeup turn, the agent may execute only bounded Target 42 entry actions:
1. Submit structured review JSON via MCP `workflow_submit_report` (`reportType: "critic_review"`) to write `.workflow/state/40_critic_review_round<N>.json` and `.workflow/state/40_critic_review_round<N>.md`. Run `make -f .workflow/state/Makefile promote-review ROUND=<N>` to promote `.workflow/state/40_critic_review.json` and `.workflow/state/40_critic_review.md` (`SCAR-PROC-0162`).
2. Run `make -f .workflow/state/Makefile triaged-blockers BLOCKERS=<N>` to enter Target 42 (`T40` to `T42`) and record `.workflow/state/gate_entry.json`.
3. In Antigravity, check `review.mirrorArtifact` (`true` default). When `true`, mirror `.workflow/state/40_critic_review.md` verbatim to `<brain>/critic_review.md` with `write_file` (`Overwrite: true`, `UserFacing: true`, `RequestFeedback: true`). When `false`, skip `<brain>/critic_review.md` mirroring and present the Blocker Digest in chat.
4. Present the Blocker Digest in chat and stop tool calls (`tool_calls: []`) until human triage arrives (`SCAR-PROC-0102`).

Before explicit human triage arrives, the agent must never take any other action:
- Never edit source files or test files.
- Never run test commands or linters.
- Never send messages to, argue with, or negotiate with the critic.
- Never dispatch subagents or draft commit messages.
- Never advance past Target 42 (for example `make -f .workflow/state/Makefile implementation-diff APPROVED=1`) in the wakeup turn.

Entering Target 42 during wakeup lets a single human reply authorize `make -f .workflow/state/Makefile implementation-diff APPROVED=1` (`T42` to `T30`) under `scripts/pre_tool_guard.py`.

### 5.2 The Blocker Digest
Present a structured Blocker Digest directly in chat using the four-section framework below.
Write every section in Simple English: Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point. Define unfamiliar technical terms plainly at first use.
Running `triaged-blockers` injects this template into gate output and `.workflow/state/99_next_action.md` using active `review.nboDisplayFormat`.
`PreToolUse` verifies Target 42 chat conformance before allowing `T42 -> T30`, and `scripts/audit_transcripts.py --review-templates` audits compliance across transcripts.
1. **Blocker Manifest**: List every blocker ID, pillar, file location, wound, and trap.
2. **Remediation Strategy**: Propose a failing reproduction test and upstream root-cause fix for each blocker (`SCAR-ARCH-0009`). Avoid downstream workarounds unless upstream changes harm other subsystems.
3. **Documentation Impact**: Note any documentation or changelog updates required.
4. **Non-Blocking Observations (NBO) Summary**: If a rejected review round identifies NBOs, present an NBO summary in chat (`SCAR-PROC-0108`). Include the full technical description, `file:line` location, impact, and rationale for each item. Evaluate scope relationship and propose a disposition (`Apply` in Target 30, `Skip` with rationale, or `Defer to issue`).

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
Halt and wait for explicit human steering:
- *"Proceed with remediation."*
- *"Update documentation per the proposed strategy."*
- *"Reject blocker as counterfeit per SCAR-INV-0003."*
- Confirm or adjust proposed NBO dispositions (`Apply`, `Skip`, or `Defer to issue`).

After human authorization, run `make -f .workflow/state/Makefile implementation-diff APPROVED=1` (or `humanBlockerTriageApproved: true`) to return from `T42` to `T30`. In Antigravity, when `<brain>/critic_review.md` was mirrored, demote it with `write_file` (`Overwrite: true`, `UserFacing: false`, `RequestFeedback: false`) and a tombstone body (`SCAR-PROC-0103`). Implement reproduction tests and fixes, then dispatch a fresh critic for Round $N+1$.

---

## 6. Target 45: Review Sign-Off Gate (`0 BLOCKERS`)

If Target 40 yields `VERDICT: APPROVED (0 BLOCKERS)`, submit structured review JSON via MCP `workflow_submit_report` (`reportType: "critic_review"`). Run `make -f .workflow/state/Makefile promote-review ROUND=<N>` to promote `.workflow/state/40_critic_review.json` and `.workflow/state/40_critic_review.md` (`SCAR-PROC-0162`). Then run `make -f .workflow/state/Makefile approved-review BLOCKERS=0` (or `blockersCount: 0`) to route from `T40` to `T45`. In Antigravity, when `review.mirrorArtifact` is `true` (default), mirror `.workflow/state/40_critic_review.md` verbatim to `<brain>/critic_review.md` with `write_file` (`Overwrite: true`, `UserFacing: true`, `RequestFeedback: true`). When `review.mirrorArtifact` is `false`, skip mirroring and present the structured pillar summary in chat.

### 6.1 Merkle Tree Verification
Verify that the working tree still matches the recorded Merkle tree:
```bash
test "$(git write-tree)" = "$(cat .workflow/state/approved_tree.txt)"
```

### 6.2 Canonical Prose Presentation
Present complete findings in chat using the exact six canonical headings. Write clear Simple English prose under each heading with no artificial sentence-count cap. Follow Makeflow's Simple English rule: Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point. Define unfamiliar technical terms plainly at first use. Add a `file://` link to `.workflow/state/40_critic_review.md` for the full unabridged review prose. Never paste the full critic review verbatim into chat. Never compress findings into a summary table.
Running `approved-review` injects this template into gate output and `.workflow/state/99_next_action.md` using active `review.nboDisplayFormat`.
`PreToolUse` verifies Target 45 chat conformance before allowing `T45 -> T50`, and `scripts/audit_transcripts.py --review-templates` audits compliance across transcripts.

### 6.3 Non-Blocking Observations (NBO) Matrix and 4-Step Triage Protocol (`SCAR-REVIEW-0012`, `SCAR-REVIEW-0028`, `SCAR-PROC-0108`)
If the critic identifies non-blocking observations, read `review.nboDisplayFormat` from `workflow_get_config`.
Format each item as a numbered entry when `review.nboDisplayFormat` is `"list"` (default).
State the concrete problem from `.workflow/state/40_critic_review.md` under **Observation**.
Put the proposed fix or skip rationale under **Proposed Disposition**.
Never replace the concrete observation with only a proposed remediation:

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

Do not label observations as `"Acknowledged"`. Evaluate and triage every observation using the **4-Step Observation Triage Protocol**:

1. **Existing Issue Deduplication**: Before proposing a new ticket, search open issues with `gh issue list` (or tracker API) to avoid duplicate backlog items. If an existing issue covers the finding, link to it instead of proposing a duplicate.
2. **Scope Relationship and Rollup**: Evaluate how each observation relates to current ticket scope:
   - **Very related**: Triage as a blocker for `tdd-worker`. Return to Target 30 for immediate resolution.
   - **Somewhat related**: Offer a plain-chat choice to roll up the fix or file a new ticket.
   - **Totally unrelated**: Propose filing a new ticket subject to human approval.
3. **Conscious Dismissal**: If an observation presents negligible risk or outsized complexity, perform a conscious dismissal. Document the technical rationale to skip the observation without filing an issue.
4. **Human Escalation Gate**: Prohibit autonomous ticket creation. Require explicit human declaration before opening any new tickets.

At Target 42 and Target 45, always present NBO recommendations in plain chat and stop tool calls (`tool_calls: []`). Never call `ask_question` at Target 42 or Target 45, even when offering `Apply`, `Skip`, or `Defer to issue` options.

### 6.4 Single-Target Turn Airlock (`SCAR-PROC-0084`, `SCAR-PROC-0123`)
Target 45 is an absolute turn-ending airlock:
1. Confirm that all accepted changes are tested and staged in the working tree.
2. Prohibit looking ahead to commit messages or pull request drafting.
3. Stop calling tools and wait for human review approval.
4. After approval, prepare `.workflow/state/50_commit_msg.txt` and run `make -f .workflow/state/Makefile commit APPROVED=1` (or `humanReviewApproved: true`). In Antigravity, if `<brain>/critic_review.md` was mirrored, demote it with `write_file` (`Overwrite: true`, `UserFacing: false`, `RequestFeedback: false`) and a tombstone body (`SCAR-PROC-0103`). Makeflow validates canonical `40_critic_review.json` and `approved_tree.txt` and records review approval in `.workflow/state/approvals.json`.

### 6.5 Live Socratic Cross-Examination
Target 45 is an interactive pause gate where the author sits live in context before commit approval.
Operators may ask brief cross-examination questions, such as asking why a specific line or guard exists.
Live cross-examination breaks cold pull-request habits and surfaces redundant code or weak assumptions early.
Answer each question from verified code evidence while keeping the turn airlock intact.
If cross-examination reveals unnecessary code or a defect, return to Target 30 (`implementation-diff FROM=T45`) before committing.
In Antigravity, if `<brain>/critic_review.md` was mirrored, demote it with `write_file` (`UserFacing: false`, `RequestFeedback: false`) and a tombstone body.

---

## 7. Opt-In Supervisor Auto-Remediation (GH-597)

By default, `review.autoRemediate` is `"off"` to preserve standard Target 42 and Target 45 pause gates.
Operators may opt in inside `.workflow/config.json` or user-global config so the supervisor fixes obvious review findings while its prompt cache stays hot.

### 7.1 Configuration Keys and Defaults

- `review.autoRemediate`: Controls opt-in supervisor auto-remediation (`"off"` default, `"blockers"`, or `"blockers_and_recommended_nbos"`).
- `review.autoRemediateMaxRounds`: Caps supervisor auto-remediation passes per ticket (`1` default, bounded by `review.maxReviewRounds`).
- `review.skipCriticReauditForNboOnly`: Boolean toggle (`false` default) permitting `relock-nbo-remediation` after an `APPROVED` verdict with recommended `Apply` NBOs.

### 7.2 Strict Read-Only Critic Boundary

Keep `agents/adversarial-critic.md` and `adapters/opencode/agents/adversarial-critic.md` strictly read-only with zero write or mutating tool permissions.
Perform all code edits, targeted tests, `verify-regression`, `make test-static`, and `approved_tree.txt` re-locking inside Target 30 via the supervisor or `tdd-worker`.

### 7.3 Blocker Auto-Remediation and Fail-Closed Target 42 Halts

When `review.autoRemediate` is `"blockers"` or `"blockers_and_recommended_nbos"` and Target 40 returns `REJECTED` (`blockers > 0`):

1. Promote the round report via `promote-review ROUND=<N>`.
2. Transition `T40 -> T30` via `make -f .workflow/state/Makefile implementation-diff FROM=T40`.
3. Print the Round N four-section Blocker Digest in chat matching `review.autoRemediate: "off"` (Section 5.2 and `review.nboDisplayFormat`). Name the auto-remediated blockers and continue into Target 30 without pausing.
4. Apply fixes, run `verify-regression`, run `make test-static` (skip when `30_regression_receipt.json` seals `static_checks_included: true` on the same tree hash), and re-lock `approved_tree.txt`. Then advance `T30 -> T40` for a fresh critic round.
5. Halt fail-closed at Target 42 (`triaged-blockers`) when `review.autoRemediateMaxRounds` expires or a blocker repeats. Also halt if remediation needs a Target 20 plan revision (`SCAR-PROC-0102`).
6. When a later round enters Target 45 via `approved-review`, print the full Six Pillars and NBO summary. Link `.workflow/state/40_critic_review.md` and honor `review.mirrorArtifact` and `review.nboDisplayFormat`. Append a concise `### Auto-Remediation Applied` section listing fixes, verification checks, and the updated tree hash.

### 7.4 Recommended NBO Auto-Remediation and Mandatory Target 45 Approval

When `review.autoRemediate` is `"blockers_and_recommended_nbos"` and Target 40 returns `APPROVED` with critic-recommended `Apply` NBOs:

1. Transition `T40 -> T30` via `make -f .workflow/state/Makefile implementation-diff FROM=T40`. Print the Round N Six Pillars and NBO summary matching `review.autoRemediate: "off"` (Sections 6.2 and 6.3). Name the `Apply` NBOs and continue into Target 30 without pausing. Apply only the `Apply` NBOs.
2. When `review.skipCriticReauditForNboOnly` is `false`, run `verify-regression` and re-lock `approved_tree.txt`. Then run a fresh Target 40 critic round.
3. When `review.skipCriticReauditForNboOnly` is `true`, run `make -f .workflow/state/Makefile relock-nbo-remediation`.
4. The gate verifies the `APPROVED` review, `verify-regression`, and static checks (skipping duplicate static execution when `30_regression_receipt.json` seals `static_checks_included: true` on that tree hash). It re-locks `approved_tree.txt` and enters Target 45 (`AWAITING_DECLARATION`).
5. At Target 45, present the full review summary matching `review.autoRemediate: "off"` (Sections 6.2 and 6.3). Write complete Simple English findings under all six canonical pillar headings with no sentence-count cap. Link `.workflow/state/40_critic_review.md` and mirror `<brain>/critic_review.md` when `review.mirrorArtifact` is `true` (skip mirroring when `false`). Format the NBO section per `review.nboDisplayFormat` (`list` or `table`) and keep observations separate from dispositions. Annotate which NBOs were auto-applied versus which remain for human decision. Append a concise `### Auto-Remediation Applied` section listing applied fixes, checks, and the updated tree hash. Stop tool calls for explicit human approval (`SCAR-PROC-0102`).
6. Never auto-create GitHub issues for deferred or unrelated NBOs (`SCAR-PROC-0108`). `PreToolUse` denies autonomous `gh issue create` during review turns.


# 04. Adversarial Critic Worker Protocol (`Target 40`)

This compact manual defines the worker audit protocol for `adversarial-critic`.
Supervisor orchestration (model picker, Target 42, Target 45, and auto-remediation) lives in [`04_six_pillars_adversarial_review.md`](./04_six_pillars_adversarial_review.md).

Write all Six Pillars prose, `pillar_summaries`, blockers, and non-blocking observation `summary` and `recommended_action` fields in Simple English: Be brief. Start directly with core meaning. Express one concept or thought per sentence. Use active voice. Avoid multi-clause sentences. Keep sentences under 25 words. Rewrite longer sentences into multiple sentences. Do not use contractions, semicolons, or em-dashes. Omit conversational filler, idioms, slang, emotional appeals, and figurative expressions. Get to the point. Define unfamiliar technical terms plainly at first use.

## 1. Read-Only Boundary and Pre-Audit Checks

1. Keep access strictly read-only. Never edit files, run mutating commands, or contact live services.
2. Do not run tests by default. Run read-only hermetic unit tests only when `.workflow/config.json` sets `review.allowCriticHermeticTests: true` without an automated `T30 -> T40` gate.
3. Verify `.workflow/state/30_regression_receipt.json` matches `.workflow/state/approved_tree.txt` when Target 30 gating is active. Confirm `regression_cmd` ran the full subproject suite.
4. When Target 40 dispatch anchors active Scar Pack `critic_rubric.md` paths alongside this manual (`SCAR-PROC-0105`), read each active pack `critic_rubric.md` verbatim and enforce its checks. Never consult `critic_rubric.md` files from skipped or inactive packs.
5. When `30_regression_receipt.json` includes `packCompliance`, verify per-language coverage disclosures, custom gate outcomes, and human-approved waivers.
6. Apply anti-anchoring discipline. Inspect the problem contract, source invariants, and diagnostics before evaluating speculative issue snippets or author framing. Confirm the diff fixes the structural root cause.
7. Apply exhaustive Round 1 falsification (`SCAR-PROC-0115`). Finding one blocker never excuses relaxing scrutiny on remaining paths or excusing new defects because legacy code has similar flaws.

## 2. Direct Merkle Tree Diff and Incremental Delta Audit

Compute diffs directly from the Git object database without writing intermediate diff files to disk.
Never dump monolithic unscoped `git diff` output across large changes (`guards.largeDiffMaxLines`, default `400`).

### 2.1 Full Audit (Round 1 or Fallback)

1. Run `--stat --summary` first to inspect per-file line counts and identify newly added (`A`) files:
   ```bash
   APPROVED_TREE=$(cat .workflow/state/approved_tree.txt)
   git diff --stat --summary $(git merge-base HEAD origin/main) "$APPROVED_TREE"
   ```
2. Inspect non-added changed files in bounded path groups using lowercase `--diff-filter=a`:
   ```bash
   git diff --diff-filter=a $(git merge-base HEAD origin/main) "$APPROVED_TREE" -- <path-group>
   ```
   Lowercase `a` excludes only Added (`A`) files. It keeps Modified (`M`), Deleted (`D`), Renamed (`R`), Copied (`C`), and Type-changed (`T`) files visible so deleted tests or fallbacks (`SCAR-TEST-0024`) stay audited.
3. Inspect newly added (`A`) files directly with `read_file` instead of dumping them through `git diff`. This eliminates double-reads and relies on the deterministic `T30 -> T40` working-tree parity check against `approved_tree.txt`.

### 2.2 Incremental Delta Audit (Round 2+)

When `T30 -> T40` emits `auditScope: incremental`:

1. Read `.workflow/state/40_critic_review_round<N>.json` for prior blockers, non-blocking observations, and verified findings.
2. Run `git diff --stat --summary <prev_tree_sha> <current_tree_sha>` first. Inspect non-added delta files with `git diff --diff-filter=a <prev_tree_sha> <current_tree_sha> -- <path-group>`.
3. Read files newly added (`A`) in `<prev_tree_sha>..<current_tree_sha>` directly with `read_file`. Files added in Round 1 and edited in Round 2 appear as `M` in the delta.
4. Verify every Round N blocker and applied non-blocking observation is resolved cleanly.
5. Audit the remediation delta across all Six Pillars. Inspect untouched callers whenever the delta alters a public signature, schema, or shared constant.
6. Carry forward unchanged Round N findings for untouched files. Rely on full-repo `verify-regression` and `make test-static` already sealed on `<current_tree_sha>`.

## 3. The Canonical Six Pillars

Use these exact six canonical level-3 headings with clear, complete Simple English prose under every heading. Never compress findings into a six-row summary table.

### 1. Intent
- Verify requirement completeness without scope creep, unneeded refactorings, or piggybacking.
- Verify the planned documentation standard and `Documentation Tree (Progressive Disclosure)` (`SCAR-PROC-0159`, `SCAR-DOC-0016`) across developer instructions and user guides.
- Verify ticket-prefixed `## [Unreleased]` entries in `CHANGELOG.md` when behavior changes, without premature version bumps.
- Socratic Probe: Does this diff contain any edit not strictly required to resolve the ticket?

### 2. Verification
- Confirm Test-Driven Development (TDD) with failing reproduction tests written before production code.
- Confirm failure falsification preventing tautological (`SCAR-TEST-0047`) and vacuous negative tests (`SCAR-TEST-0050`). For negative guard tests, confirm fixtures pass without the guard and assertions verify the exact denial code.
- Verify comprehensive boundary limits (empty, zero, negative, maximum, single-item, off-by-one), negative error paths, and 1-to-1 state-transition bijection.
- Verify fallback and error-recovery branches stay exercised instead of deleted to game coverage (`SCAR-TEST-0024`).
- Reject counterfeit mock-only coverage that leaves domain logic unexercised (`SCAR-LANG-DART-ARCH-0018`).
- Confirm hermetic isolation (`SCAR-TEST-0008`, `SCAR-TEST-0011`) in memory, temporary directories, or ephemeral loopbacks (`127.0.0.1:0` or temp Unix sockets) with zero live databases or unmanaged host daemons.
- Verify burden-balance analysis (`SCAR-TEST-0011`). Reject surface-only testing when hermetic boundary tests are feasible.
- Socratic Probe: Could any new or modified test pass even if the underlying defect stayed active?

### 3. Architecture
- Verify contract symmetry and the API Diamond Invariant (`SCAR-API-0006`: minimal stable core spine, rich compositional periphery).
- Reject speculative defenses for hypothetical callers (`SCAR-ARCH-0007`). Ground every branch in verified real-caller needs, balancing "could occur" against "will occur".
- Verify suitable GoF or Game Programming Patterns (`14_design_patterns_and_architecture.md`) without premature abstractions.
- Verify persistence boundaries: ORM by default, parameterized queries inside repositories for large datasets, and static allowlists for dynamic SQL identifiers (`SCAR-SEC-0014`).
- Verify clean decoupling across UI, controllers, and entrypoints.
- Verify polyglot layer separation (`SCAR-ARCH-0008`, `skills/makeflow/references/polyglot/<lang>.md`, `entrypoints -> library`). Treat new layer-boundary violations in the diff as Pillar 3 Blockers. Treat pre-existing structural debt in adjacent legacy files as Non-Blocking Observations (`SCAR-PROC-0108`).
- Verify Upstream Root-Cause Remediation (`SCAR-ARCH-0009`) over stacked downstream workarounds.
- Verify Preserve Structured Data (`SCAR-ARCH-0010`) so typed records or JSON stay intact instead of regex-scraping prose.
- Socratic Probe: Does this design create tight coupling or premature abstractions that hinder maintenance?

### 4. Blast Radius
- Inspect blast radius as a mandatory domain canary.
- Audit cross-module regression risks to sibling modules, callers, database schemas, and downstream consumers.
- Verify caller in-degree and mock contracts for modified interfaces.
- Verify Chesterton's Fence by checking historical bug guards in `git log`.
- Check dependency lower bounds and concurrent in-flight branch collisions.
- Socratic Probe: If this change breaks production at 3 AM, what is the exact failure cascade?

### 5. Reviewer Defense
- Verify intentional non-changes, trade-offs, and proactive answers to external reviewer or bot questions.
- Verify doc comment parameters, return types, exceptions, usage examples, and README snippet parity (`SCAR-LANG-DART-DOC-0007`, `SCAR-PROC-0159`).
- Verify code defends essential invariants instead of brittle implementation details (`SCAR-INV-0003`).
- Verify Simple English compliance across docs, comments, plans, and your own review prose. Keep procedural sentences at 20 words or fewer and descriptive sentences at 25 words or fewer.
- Socratic Probe: What is the strongest objection an external reviewer could raise against this diff?

### 6. Immune Defenses & Crash Antibodies
- Audit Tier 1 scars in `skills/makeflow/references/scars/`. Query `.workflow/scars/scars_registry.db` and `scars.databases` via `workflow_query_scars` (`workflowPhase: "Target 40: review"`, diff-focused `query` keywords). See `09_synthetic_scars_catalog.md` Section 4.5.
- Verify machine-extractable doc comment syntax and clean documentation tree builds without warnings or broken links (`SCAR-PROC-0159`).
- Audit sensitive runtime boundaries (async streams, event loops, lifecycles, memory, caches).
- Enforce the async 4-tuple contract. Re-check open or mounted state after suspensions and re-throw unexpected errors. Release locks in `finally` and cancel timers or subscriptions on teardown.
- Enforce strict exception isolation (`SCAR-LANG-DART-ERR-0002`, `SCAR-LANG-DART-ERR-0003`) catching specific exception types instead of bare error swallowing.
- Handle nulls explicitly (`NULL` over dummy sentinels like `-1` or `0.0`, `SCAR-DATA-0012`) and return unmodifiable collection snapshots.
- Enforce sanity envelopes (`min <= value <= max`, finite, non-NaN) on calculated numbers before external or irreversible calls (`SCAR-ARCH-0024`). Fail closed on irreversible calls and reserve clamping for safe bounded parameters.
- Socratic Probe: What unexpected exception or resource leak could crash this process under extreme load?

## 4. Binary Verdict, NBO Separation, and Canonical JSON Schema

End your review with one exact binary verdict header (`SCAR-PROC-0089`):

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

Never use soft tokens (`REQUEST_CHANGES` or `NEEDS_WORK`) and never supply copy-paste implementation code blocks.
Classify every non-blocking observation (`SCAR-PROC-0108`) with scope relationship (`Very related`, `Somewhat related`, `Totally unrelated`) and disposition (`Apply`, `Skip`, `Defer to issue`).
Put the observed problem in `summary` and the proposed fix or skip rationale in `recommended_action`.

Submit structured JSON via MCP `workflow_submit_report(reportType="critic_review", payload=...)` (`SCAR-PROC-0162`):

| Field | Type and Adequacy Rule | Purpose |
| :--- | :--- | :--- |
| `round` | Positive integer (`>= 1`) | Review round matching `40_critic_review_round<N>.json`. |
| `verdict` | `"APPROVED"` or `"REJECTED"` | Binary verdict matching `len(blockers)`. |
| `pillars` | Object with `intent`, `verification`, `architecture`, `blast_radius`, `reviewer_defense`, `immune_defenses` | Non-empty unfenced Simple English prose for every canonical pillar. |
| `blockers` | List of `{id, pillar, location, wound, trap, diagnostic_invariant}` | Structured blockers when `REJECTED`, or `[]` when `APPROVED`. |
| `non_blocking_observations` | List of `{id, pillar, location, relationship, disposition, summary, recommended_action}` | Scope-triaged observations separating `summary` from `recommended_action`. |
| `pillar_summaries` | Optional object mapping pillar keys to Simple English strings | Clear Simple English summaries per pillar for Target 45 chat output. |
| `auditScope` | Optional `"full"` or `"incremental"` | Records full branch audit versus tree-SHA remediation delta. |
| `baseTreeSha` | Optional 7 to 64 hex Git SHA (required when `incremental`) | Prior round baseline Git tree SHA. |
| `targetTreeSha` | Optional 7 to 64 hex Git SHA (required when `incremental`) | Active locked Git tree SHA reviewed in this round. |

Notify the supervisor via `send_message` with the round, verdict, and blocker count.

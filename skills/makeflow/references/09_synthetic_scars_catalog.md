# 09. Synthetic Scars Master Catalog and Routing Index

This manual serves as the Master Routing Index for all Synthetic Scars (engineering rules codified from past operational failures).

## 1. Hub-and-Spoke and Multi-Tier Architecture

Synthetic Scars operate across four discovery tiers anchored by the Two-Tier core and local foundation:

1. **Tier 1 (Core Built-In Scars)**: Universal engineering rules live in `skills/makeflow/references/scars/`, `skills/makeflow/references/polyglot/`, and the bundled SQLite registry `skills/makeflow/data/scars_registry.db`.
2. **Tier 2 (Project-Local Scars)**: Workspace-specific domain rules live in `.workflow/scars/scars_registry.db`.
3. **User-Wide Agent Scars**: Cross-project personal scars live in `<agent_plugin_data>/scars_registry.db` (for example `~/.gemini/antigravity-cli/plugin_data/makeflow/scars_registry.db` or `~/.claude/plugin_data/makeflow/scars_registry.db`).
4. **Custom Configured Databases**: Shared team SQLite scar databases live in the ordered `scars.databases` list. Higher-precedence databases override lower-precedence rows with the same scar ID.
5. **Opt-In Scar Packs**: Active matching Scar Packs prepend their compiled `scars_registry.db` ahead of `scars.databases`. Manage packs with `scripts/scar_pack.py` and read [`docs/scar-packs.md`](../../../docs/scar-packs.md).

To scale the synthetic scar catalog to hundreds of community contributions without hitting context limits (`SCAR-PROC-0099`) or causing Git merge conflicts, scars are organized into a **Hub-and-Spoke** architecture:

```
references/
├── 09_synthetic_scars_catalog.md    <-- Master Routing Index Table (Hub)
├── scars/                           <-- Category Spokes (Universal Rules)
│   ├── process.md                   <-- SCAR-PROC-*
│   ├── testing.md                   <-- SCAR-TEST-*, SCAR-AST-*
│   ├── git_and_shell.md             <-- SCAR-GIT-*, SCAR-SH-*
│   ├── system_and_os.md             <-- SCAR-SYS-*, SCAR-ENV-*
│   ├── data_and_database.md         <-- SCAR-DATA-*, SCAR-DB-*
│   ├── security_and_auth.md         <-- SCAR-SEC-*, SCAR-AUTH-*
│   ├── tooling_and_hci.md           <-- SCAR-TOOL-*, SCAR-HCI-*, SCAR-DOC-*
│   └── architecture.md              <-- SCAR-ARCH-*
└── polyglot/                        <-- Language Spokes (Domain-Specific)
    ├── bash_shell.md                <-- Bash and POSIX Shell Stack Guide
    ├── csharp.md                    <-- C# Stack Guide
    ├── dart_flutter.md              <-- Dart and Flutter Stack Guide
    ├── dotnet.md                    <-- .NET Stack Guide (inherits csharp.md)
    ├── javascript.md                <-- JavaScript Stack Guide
    ├── postgresql.md                <-- PostgreSQL Stack Guide
    ├── python.md                    <-- Python Stack Guide
    ├── sqlite.md                    <-- SQLite Stack Guide
    ├── typescript.md                <-- TypeScript Stack Guide
    └── ... (all supported languages and dialects)
```

### Numbering Rules
1. **Category-Scoped Sequencing**: Scars follow sequential numbering inside each category spoke file and inside the bundled SQLite registry.
2. **Canonical SQLite Scar IDs**: Single-language SQLite scars use `SCAR-LANG-<FULL_LANGUAGE_NAME>-<DOMAIN_CATEGORY>-<NNNN>`. Universal or multi-language scars use `SCAR-<DOMAIN_CATEGORY>-<NNNN>`.
3. **End-of-Sequence Appending**: When you add a Tier 1 scar, assign the next sequential integer at the file end.
4. **Upstream Separation**: SQLite stores raw upstream IDs in nullable `ss_id` with a partial unique index. Makeflow keeps its own primary key in `id`. When migration renames a Makeflow scar, Makeflow records the prior key in `original_id`.
5. **Per-Row Provenance and Bundled Tier 1 Source Policy**: The bundled `skills/makeflow/data/scars_registry.db` database is a compilation with nullable per-row SPDX `license`, `reference_source`, and `reference_url` attribution. Bundled Tier 1 scars use only permissive open-source and open-content licenses that permit commercial use and derivative works. Allowed SPDX identifiers are `MIT`, `Apache-2.0`, `BSD-*`, `0BSD`, `Zlib`, `BSL-1.0`, `PSF-2.0`, `PostgreSQL`, `CC0-1.0`, `Public-Domain`, `CC-BY-3.0`, and `CC-BY-4.0`. Exclude `NC`, `ND`, GPL and copyleft licenses, and commercial All-Rights-Reserved works from bundled Tier 1 scars. Require original Simple English prose in every bundled scar. Downstream users may synthesize scars from any source they choose into their own local `.workflow/scars/scars_registry.db`.
6. **Four-Part Anatomy & Optional Circuit Breaker**: Every scar in a spoke file must record:
   - **Wound**: The exact bug, data loss, or broken build that happened.
   - **Trap**: The false assumption or shortcut that caused the failure.
   - **Permanent Reflex**: The mandatory rule that prevents recurrence.
   - **Socratic Probe**: A concise heuristic inquiry that tests attention against the specific failure mode during execution.

   A scar may optionally include an explicit **Circuit Breaker** between the Trap and the Permanent Reflex:
   - **Circuit Breaker**: An explicit halt trigger giving the agent immediate permission to stop before executing the permanent reflex ("If X, stop immediately or never Y").

### Socratic Reflex Protocol

Rules alone can be mechanically recited without changing reasoning behavior. To prevent cognitive bypass, every synthetic scar includes a **Socratic Probe** (a focused diagnostic inquiry).

Agents must use Socratic Probes during:
1. **Target 15 & Target 20 (Archaeology & Planning)**: Interrogate design assumptions against catalog failure modes before writing code.
2. **Target 30 (Implementation Loops)**: Evaluate whether proposed edits introduce unnecessary abstractions, violate hermetic isolation, or alter unreviewed code.
3. **Target 40 (Adversarial Review)**: Scrutinize diffs using probe questions to uncover silent regressions and unhandled failure modes.

---

## 2. Master Routing Table

| Scar ID | Title | Category | Spoke File |
| :--- | :--- | :--- | :--- |
| `SCAR-PROC-0045` | Subagent System Prompt Paraphrasing and Rubric Mutagenesis | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0053` | Prohibit Shell Sleep Polling | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0089` | Subagent IPC Back-Channel Conflation and Reactive Wakeup Airlock | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0095` | Depth-0 Supervisor and Subagent Isolation | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0099` | Single-Page SKILL.md Size Ceiling | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0102` | Human Declaration Authority | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0103` | Single Plan Artifact Lifecycle and Demotion | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0104` | Review Before Edit and Targeted Loops | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0105` | Explicit Critic Six Pillars Manual Path | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0106` | Predetermined Subagent Tool Mounting via tools Lists | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0107` | Full Discussion and Comment Thread Ingestion at Intake | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0108` | Critic Observation Triage and Anti-Proliferation Protocol | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0110` | Premature Subagent Termination and Speculative Verdict Hallucination | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0120` | Belnap Four-Valued Epistemic State Ledger and Fact Retraction | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0122` | Upfront Human-Review Policy Evaluation Matrix | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0124` | Review Process or Halt on Guard Denial | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0138` | Yield on Repeated Timer Conflicts | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0150` | Target Transition Header Dead-Air Cliff | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0152` | Graphviz Attributed Graph IR for Mealy Automaton Completeness | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0158` | Persistent Memento Readerboard Truncation Trap | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0159` | Project-Adaptive Code Documentation Standards and Tree Verification | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0160` | Canonical Eight-Section Plan Contract and Full Worker Ingestion | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0161` | Pause-Gate `ask_question` Focus Capture and Plan Approval Separation | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-PROC-0162` | Supervisor-Mode Parity and Canonical Stage Report Verification | Process | [`scars/process.md`](./scars/process.md) |
| `SCAR-TEST-0005` | Isolated Test Environments | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0008` | Two-Tier Test Isolation | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0009` | Fail-Fast Targeted TDD Loop | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0010` | Pre-Flight Structural Static Analysis Gate | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0011` | Shift-Left Testing Burden Balance | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0012` | Cryptographically Anchored TDD Receipts | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0022` | Traceable Test Naming and Artifact Longevity | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0024` | Coverage-Driven Fallback Branch Deletion Trap | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0029` | Red-Green Marginal-Line Test Law | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0044` | Phase-Separated Flakiness Discrimination | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0045` | Ephemeral Temporary Directory Isolation | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0046` | Horizontal Test-First Dumping and Uncalibrated Slice Granularity | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0047` | Tautological Assertions and Implementation-Coupled Mocks | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0048` | False Red Witnesses and Unverified Test-After Rationalization | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0049` | Premature Test Refactoring and Skipped Post-Green Cleanup | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-TEST-0050` | Vacuous False-Green Negative Tests and Unspecific Denial Assertions | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-AST-0001` | Structural AST Anti-Shortcut Scrubbing Gate | Testing | [`scars/testing.md`](./scars/testing.md) |
| `SCAR-SH-0001` | Prefer Temporary Script Files Over Complex Shell Quoting | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-SH-0003` | Shell Redirection and Comment Stripping | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-SH-0004` | Makefile Double-Dollar Escaping Leaked Into Plain Shell and CI Commands | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-GIT-0017` | Unchecked Direct Push CI Bypass Trap | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-GIT-0020` | Pre-Push Merge Check | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-GIT-0022` | Pre-Commit Working Tree Cleanliness Deadlock | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-GIT-0023` | Native Merkle Tree Lock and TOCTOU Drift Attribution | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-GIT-0024` | Conventional Commits Type-Scope Decoupling | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-GIT-0025` | Destructive Working-Tree and History Guards | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-GIT-0030` | Pure Git Mode and Repository-Scoped Hosting Discovery | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-GIT-0031` | One-Way Git Stash Valve and Orphaned Stash Cruft | Git & Shell | [`scars/git_and_shell.md`](./scars/git_and_shell.md) |
| `SCAR-ENV-0004` | Shared Workspace Umask Permissions | System & OS | [`scars/system_and_os.md`](./scars/system_and_os.md) |
| `SCAR-SYS-0005` | Cross-User File Promotion | System & OS | [`scars/system_and_os.md`](./scars/system_and_os.md) |
| `SCAR-SYS-0006` | Native Runtime Environment Path Pre-Flight | System & OS | [`scars/system_and_os.md`](./scars/system_and_os.md) |
| `SCAR-SYS-0007` | POSIX Signal Trapping for Long-Running Workers | System & OS | [`scars/system_and_os.md`](./scars/system_and_os.md) |
| `SCAR-SYS-0008` | Atomic Directory-Based Mutual Exclusion Locks | System & OS | [`scars/system_and_os.md`](./scars/system_and_os.md) |
| `SCAR-SYS-0009` | Parallel Subprocess SIGTERM Broadcast and Multithreaded Worker Shutdown | System & OS | [`scars/system_and_os.md`](./scars/system_and_os.md) |
| `SCAR-DB-0009` | Pipeline Splitting and URI Userinfo Stripping | Data & Database | [`scars/data_and_database.md`](./scars/data_and_database.md) |
| `SCAR-SEC-0001` | Untrusted External Text Airlock | Security & Auth | [`scars/security_and_auth.md`](./scars/security_and_auth.md) |
| `SCAR-AUTH-0002` | Preserve Authorization on Same-Origin Redirects | Security & Auth | [`scars/security_and_auth.md`](./scars/security_and_auth.md) |
| `SCAR-TOOL-0013` | Single State Writer Isolation | Tooling & HCI | [`scars/tooling_and_hci.md`](./scars/tooling_and_hci.md) |
| `SCAR-TOOL-0014` | Programmatic Tool Polling vs Subagent Scrape Loops | Tooling & HCI | [`scars/tooling_and_hci.md`](./scars/tooling_and_hci.md) |
| `SCAR-TOOL-0015` | Anchored State Marker Detection vs Substring Matching | Tooling & HCI | [`scars/tooling_and_hci.md`](./scars/tooling_and_hci.md) |
| `SCAR-TOOL-0016` | Prohibit Arbitrary Output Limits and Require Volume Triage Interview | Tooling & HCI | [`scars/tooling_and_hci.md`](./scars/tooling_and_hci.md) |
| `SCAR-TOOL-0025` | Guard Multi-Agent Fan-Out Behind Mandatory Operator Confirmation | Tooling & HCI | [`scars/tooling_and_hci.md`](./scars/tooling_and_hci.md) |
| `SCAR-HCI-0008` | Multi-Choice Prompt Rule | Tooling & HCI | [`scars/tooling_and_hci.md`](./scars/tooling_and_hci.md) |
| `SCAR-DOC-0016` | Documentation Tree (Progressive Disclosure) | Tooling & HCI | [`scars/tooling_and_hci.md`](./scars/tooling_and_hci.md) |
| `SCAR-ARCH-0005` | Testable Object-Oriented Script Template (BaseScript Pattern) | Architecture | [`scars/architecture.md`](./scars/architecture.md) |
| `SCAR-ARCH-0006` | Just-in-Time Vector 4 Reflex Gates | Architecture | [`scars/architecture.md`](./scars/architecture.md) |
| `SCAR-ARCH-0007` | Anti-Speculative Defenses and Caller Grounding | Architecture | [`scars/architecture.md`](./scars/architecture.md) |
| `SCAR-ARCH-0008` | Polyglot Layer Separation and Structural Debt Triage | Architecture | [`scars/architecture.md`](./scars/architecture.md) |
| `SCAR-ARCH-0009` | Upstream Root-Cause Remediation Over Downstream Workarounds | Architecture | [`scars/architecture.md`](./scars/architecture.md) |
| `SCAR-ARCH-0010` | Preserve Structured Data Over Lossy Prose Round-Trips | Architecture | [`scars/architecture.md`](./scars/architecture.md) |

### Language-Specific Failure Vaccines

Language-specific failure vaccines and framework scars are stored in the SQLite registry (`skills/makeflow/data/scars_registry.db`).
Query them on demand with `workflow_query_scars` using `language` and `framework` filters across Target 15, Target 20, Target 30, Target 40, and Target 70.

---

## 3. Scar Creation Lifecycle and Target 90 Rules

### 3.1 Ticket-Scoped Core Scars (Tier 1)

1. If a core scar is a ticket deliverable, scope it during archaeology at Target 15.
2. Plan the spoke file, routing row, and unit tests in `.workflow/state/20_plan.md` at Target 20. Include the full proposed scar text and metadata fields verbatim outside code fences whenever a ticket creates or updates a Tier 1 spoke scar or SQLite registry scar. Include Scar ID, Title, Category, Languages, Frameworks (when applicable), Workflow Phases, Applies When, Wound, Trap, Circuit Breaker (when applicable or `None`), Permanent Reflex, Socratic Probe, and FTS5 Keywords.
3. Implement and test the scar with `tdd-worker` at Target 30 on a feature branch.
4. Audit the scar diff with `adversarial-critic` at Target 40 before merging.
5. Target 90 never creates or modifies core catalog files on `main`.
6. At Target 90, record only merged scar IDs in `.workflow/history.json` and `.workflow/history.md`. Update `CHANGELOG.md` under `## [Unreleased]` and prompt the user for a release.

### 3.2 Unified Target 90 Rapid-Regret Miner and Multi-Tier Storage

1. Target 90 runs the unified Rapid-Regret Miner across every project without editing Tier 1 core catalog files on `main`.
2. For each session lesson, draft Title, Category, Wound, Trap, optional Circuit Breaker, Permanent Reflex, and Socratic Probe.
3. Ask where to save the scar: `.workflow/scars/scars_registry.db`, user-wide `<agent_plugin_data>/scars_registry.db`, or a custom SQLite database (`--custom-db`).
4. If the user chooses a custom SQLite database, offer to save it into `scars.databases`. Run `python3 scripts/scar_miner.py save-config --db <path>` for `user-global`, `project-local`, or `both` configs.
5. Save or override the scar in SQLite using `python3 scripts/scar_miner.py save`. Auto-allocated tier-scoped IDs (`SCAR-LOCAL-<CAT>-<NNNN>`, `SCAR-USER-<CAT>-<NNNN>`, `SCAR-CUSTOM-<CAT>-<NNNN>`) prevent collisions. Pass `--id <SCAR-ID>` (for example `--id SCAR-ARCH-0001`) to override a lower-precedence scar in place and refresh `scars_fts`. Evaluate the `D < N * C` automation prompt returned in the receipt. To automate a scar interactively, run `python3 scripts/scar_miner.py automate-plan --tier <tier> --id <SCAR-ID>` (or `--pack <id>` for Scar Packs). Prompt for the enforcement format (`Semgrep YAML rule`, `Native language linter rule`, `Project test or guard script`, or `Keep as prose`; or `Pack custom gate` and `Declarative pack toolGuards` for packs). For Semgrep rules, prompt for the rule storage tier (`.workflow/rules/`, `<agent_plugin_data>/rules/`, custom `semgrep.extraRuleDirs`, `framework`, or `pack`). Run `python3 scripts/scar_miner.py author-rule` with `--rule-tier <project|user|custom|framework|pack>`, `--language <lang>`, and `--pattern <expr>` (or `--rule-yaml <path>`). It validates YAML syntax, MIT licensing, framework parent languages, and offline `semgrep scan` before writing the file and setting `enforced_by: "semgrep:<path>"`. Pass `--pack <id>` to update `packs/<id>/scars/<SCAR-ID>.json` and rebuild `packs/<id>/scars_registry.db` via `build_pack_scars()`. Pass `--register-config-scope` for custom directories and `--lifecycle hybrid` when prose must remain visible. For non-Semgrep checks, run `python3 scripts/scar_miner.py automate --tier project --id <SCAR-ID> --enforced-by <ref>` (or `--tier user`, `--tier custom --custom-db <path>`, or `--tier pack --pack <id>`).
6. Inside `makeflow-skill`, record incidental session lessons in ticket notes for a future feature ticket. Never commit a project-local database in `makeflow-skill`. External user projects record project-local scars in `.workflow/scars/scars_registry.db`.
7. After saving locally, offer to open an enhancement issue on `hedges333/makeflow-skill`. Verify `gh` CLI access via `python3 scripts/scar_miner.py upstream-check`. For MIT Semgrep rules, pass `--semgrep-rule <path>` plus optional `--positive-example-file` and `--negative-example-file` to `upstream-submit --preview --workspace .`. Makeflow verifies `metadata.license: MIT`, rewrites local IDs to `SCAR-TBD`, and scrubs workspace paths and secrets. Wait for explicit human approval (`SCAR-PROC-0108`), then run `python3 scripts/scar_miner.py upstream-submit --approved` without integer scar IDs.
8. Record earned scar IDs in `.workflow/history.json` and `.workflow/history.md`.

---

## 4. Multi-Dimensional SQLite Registry and FTS5 Search

The bundled SQLite database (`skills/makeflow/data/scars_registry.db`) stores all scars with an FTS5 (full-text search) virtual index using `tokenize='porter unicode61'`.
The `scars_fts` table indexes `id`, `original_id`, `keywords`, `languages`, `frameworks`, `diagnostic_codes`, and `workflow_phases` directly.
Free-text queries strip common English stopwords.
Fallback queries omit prefix wildcards on short tokens (`len <= 3`).
Queries run strict `AND` first.
For 3 or more content tokens, empty `AND` results use tiered quorum matching (`max(2, ceil(K * 0.4))` or highest non-empty tier `>= 2`).
FTS5 queries rank hits with column-weighted `bm25(scars_fts, ...)` built from `PRAGMA table_info(scars_fts)`.
High-signal columns (`id`, `original_id`, `keywords`, `title`, `diagnostic_codes`, `applies_when`, `languages`, `frameworks`, and `category`) outrank prose columns (`wound`, `trap`, `reflex`, and `socratic_probe`).
Quorum results sort by matched-token count descending and weighted BM25 rank ascending.
Queries fall back to 1-of-`K` `OR` only when zero scars match 2 or more content tokens.
That 1-of-`K` fallback prefers high-signal column hits over single-token prose-only matches when available.
Enrichment preserves happy-path trigger phrases stored in `keywords` instead of overwriting them with title words.

### 4.1 Multi-Dimensional Query Filters

Use `workflow_query_scars` (or `lib/scars/db.py`) to filter scars by multiple dimensions:

1. `query`: Search by canonical `id`, `original_id`, or technical keywords.
2. `category`: Filter by canonical domain code (for example `UI`, `RIV`, `ARCH`), prose name, or language tag.
3. `language`: Filter by normalized language (for example `dart`, `python`, `rust`, `go`, or `universal`).
4. `framework`: Filter by framework or library (for example `flutter`, `riverpod`, `bloc`, `a2ui`, `genui`, `opentelemetry`, `mcp`, or `sqlite`).
5. `application`: Filter by target desktop application or external tool slug (for example `blender`, `godot`, or `kicad`). Mounts matching configured `application_mcp` packs automatically during standalone queries.
6. `diagnosticCode`: Filter by compiler, signal, or runtime code (for example `StateError`, `UNDEFINED_GETTER`, or `SIGTERM`).
7. `workflowPhase`: Filter by canonical target phase label (for example `Target 20: plan` or `Target 30: tdd`).
8. `mfTarget`: Filter by integer Makeflow target binding stored in `mf_targets` (for example `15`, `20`, `30`, or `40`).
9. `excludeCategories`: Exclude a list of category codes, prose aliases, or `"WORKFLOW"` to omit workflow governance tags during universal queries.
10. `includeDormant`: Optional boolean overriding `scars.includeDormant` (default `true`). Default queries return `active`, `hybrid`, and `dormant` rows while excluding `automated` rows. Pass `includeDormant: false` or configure `scars.includeDormant: false` to return only `active` and `hybrid` rows.
11. `lifecycle`: Filter explicitly by operational lifecycle (`active`, `hybrid`, `automated`, `dormant`, or `all`). Legacy `graduated` maps cleanly to `automated`. Explicit `lifecycle` takes precedence over `includeDormant`. Both `hybrid` and `automated` scars carry a non-empty `enforced_by` reference when `includeMetadata` is `true`. When `enforced_by` starts with `semgrep:` and `semgrep` is missing, `workflow_query_scars` keeps those `automated` scars active as prose. It also emits a non-fatal install warning. Makeflow-owned MIT Semgrep rule files live under `skills/makeflow/data/rules/<lang>/<SCAR-ID>.yaml`.
12. `includeMetadata`: Optional boolean (default `false`). Default responses return compact JSON containing only `id`, `title`, `wound`, `trap`, non-empty `circuit_breaker`, `reflex`, `socratic_probe`, and non-empty `applications`, `applies_versions`, or `superseded_in`, plus slim `alreadyLoaded` reminders. Pass `includeMetadata: true` to include full canonical snake_case metadata fields and `searchedDatabases`.

### 4.2 Reference Ontology

Every scar in `skills/makeflow/data/scars_registry.db` maps to one of 68 canonical domain codes (59 upstream codes plus 9 Makeflow codes):

| Group | Domain Codes |
| :--- | :--- |
| Architecture, Layout & Reuse | `ARCH`, `DIR`, `API`, `DEP`, `PUB`, `REFACTOR`, `INTEROP`, `MIXIN`, `INV` |
| Types, Syntax & Execution | `TYPE`, `AST`, `REGEX`, `SYNTAX`, `TMPL`, `ASYNC`, `CONC`, `STATE`, `BLOC`, `RIV`, `ERR`, `FAIL`, `PERF`, `MATH`, `GEOM` |
| Data, Wire & Persistence | `DATA`, `SCHEMA`, `DB`, `STORAGE`, `WIRE`, `NET` |
| UI & Content | `UI`, `FLUTTER`, `NAV`, `GENUI`, `A2UI`, `HCI`, `A11Y`, `I18N`, `DOC`, `SKILL`, `WEB`, `SSR` |
| Verification, Security & Operations | `TEST`, `VERIF`, `SEC`, `AUTH`, `SYS`, `ENV`, `TIME`, `SH`, `SCRIPT`, `BUILD`, `CI`, `OBS`, `OTEL`, `DIAG`, `GIT`, `HOOK`, `TOOL` |
| Workflow & Governance | `PROC`, `METRIC`, `GOV`, `REVIEW`, `DIFF`, `COLLAB`, `META`, `CRAFT`, `PEDAGOGY` |

### 4.3 Upstream Ecosystem Normalization and Shift-Left Targets

Makeflow preserves raw upstream phase labels in `ss_targets`. Shift-left target binding adds earlier Makeflow targets (`15`, `20`, `30`) in `mf_targets` so agents load design scars early. Shift-left binding never shifts right to add `40`.

| Upstream Input Category | Canonical Domain Code | Normalization Rule |
| :--- | :--- | :--- |
| All 59 `syntheticscars.org` domain codes (`FLUTTER`, `RIV`, `BLOC`, `A2UI`, `OTEL`, `PUB`, `SSR`, `HOOK`, `SCRIPT`, `INV`, `REGEX`, etc.) | Same Code (1-to-1) | Preserve upstream domain codes verbatim while populating `frameworks`. |
| Makeflow Tier 1 codes (`A11Y`, `DB`, `ENV`, `I18N`, `MATH`, `NET`, `SCHEMA`, `SH`, `SYS`) | Same Code (1-to-1) | Preserve Makeflow domain codes verbatim across SQLite and markdown spokes. |
| Bare language tags (`LANG`, `LANGUAGES`, `POLYGLOT`, `DART`, `PYTHON`, etc.) | Inferred Domain | Infer `AST`, `ASYNC`, `TYPE`, `DEP`, `TEST`, or fallback `ARCH` from content. |
| Human prose names (`Architecture`, `Testing`, `Process`, `Security`, `Database`, `System`, `Environment`, `Documentation`, `Tooling`) | Canonical 68-Code Key | Map human prose names to `ARCH`, `TEST`, `PROC`, `SEC`, `DB`, `SYS`, `ENV`, `DOC`, `TOOL`. |
| Empty or unknown category | Prefix or Inferred Domain | Read valid `^SCAR-([A-Z0-9]+)-\d+$` prefix first, or infer from content. |

### 4.4 Internal Registry Sync, JSON Authoring, and Maintainer Workflow

Internal `makeflow-skill` maintainers store Makeflow-owned bundled scars (`source = 'makeflow'`) as per-scar JSON files under `skills/makeflow/data/scars/<lang>/<SCAR-ID>.json`.
Synced upstream scars (`source = 'upstream'`) live as per-scar JSON files under `skills/makeflow/data/scars_upstream/<lang>/<SCAR-ID>.json` with `_sync_meta.json`.
Maintainers update `skills/makeflow/data/scars_registry.db` using three deterministic Python CLIs paired with one interactive `agy` session:

```bash
make build-scars
python3 scripts/build_scars_db.py --check
make sync-scars
python3 scripts/maintain_scars.py pending --db-path skills/makeflow/data/scars_registry.db
```

1. `scripts/build_scars_db.py` (`make build-scars`): Loads `skills/makeflow/data/scars/**/*.json` and `skills/makeflow/data/scars_upstream/**/*.json` in sorted order. Validates schema, prose, probes, keywords, ontology, provenance, and directory parity. Compiles `scars_registry.db` from scratch via `lib/scars/indexing.py:upsert_scar()` and restores sync metadata. Rebuilds `scars_fts`, runs `VACUUM`, and updates `meta.db_size_bytes`. Pass `--check` for read-only parity checks across both trees.
2. `scripts/sync_synthetic_scars.py` (`make sync-scars`): Fetches `https://syntheticscars.org/registry.json` and updates per-scar JSON files under `skills/makeflow/data/scars_upstream/` plus `_sync_meta.json`. Preserves overridden custom prose with `vetted = 0` when an overridden scar changes upstream. Imports unseen scars deterministically, leaves Makeflow JSON untouched, recompiles SQLite, and prints scar counts.
3. `scripts/maintain_scars.py`: Provides eleven deterministic subcommands (`pending`, `query`, `automate`, `validate`, `save`, `finalize`, `soak`, `stats`, `automation-candidates`, `deferred-regrets`, and `keyword-feedback`). Writes upstream and Makeflow JSON updates atomically and recompiles SQLite deterministically. Pass `--pack <id>` on `automate` to edit `packs/<id>/scars/<SCAR-ID>.json` and rebuild via `build_pack_scars()`. Use `automation-candidates` (with optional `--pack <id>`) or `scripts/scar_pack.py automation-candidates <pack-dir>` to rank non-enforced active SQLite scars offline. Use `deferred-regrets` to inspect autopilot-deferred items read-only. Use `keyword-feedback` to aggregate tracking issue relevance counters, prune noisy `keywords` in `skills/makeflow/data/scars/**/*.json`, and re-index via `make build-scars`.
4. Read `docs/scar-maintenance.md` for the JSON authoring schema, rebase rebuild workflow, and copy-paste interactive `agy` processing, override reconciliation, and vetting prompt.

### 4.5 Two-Query MCP Playbook

Language filters match exact language tags and omit universal scars.
Run two focused `workflow_query_scars` calls at Target 15, Target 20, Target 30, and Target 40 to cover both stacks.
Pass 2 to 4 domain-specific `query` keywords (or a `diagnosticCode`), or run multiple narrow queries.
Avoid 8 to 10 word strings and empty phase scans:

1. Query language and framework scars with `workflowPhase`, 2 to 4 domain-specific `query` keywords, `language: "<lang>"`, and optional `framework`. Omit `limit` to use configured `scars.queryLimit` (default `null`, unlimited).
2. Query universal software-development scars with `workflowPhase`, 2 to 4 domain-specific `query` keywords, `language: "universal"`, `excludeCategories: ["WORKFLOW"]`, and optional domain `category`. Omit `limit` to use configured `scars.queryLimit` (default `null`, unlimited).
3. Omit `includeDormant` to follow `scars.includeDormant` (default `true`) while keeping `automated` scars excluded.
4. Pass `refreshLoaded: true` inside fresh isolated subagents (`tdd-worker` and `adversarial-critic`) so prior session lookups do not strip scar fields.
5. Always inspect `09_synthetic_scars_catalog.md` and `skills/makeflow/references/scars/` alongside `workflow_query_scars`. The MCP tool queries configured `scars.databases` tiers in order with strict same-ID shadowing. Pass `includeMetadata: true` to inspect `searchedDatabases` and provenance metadata.

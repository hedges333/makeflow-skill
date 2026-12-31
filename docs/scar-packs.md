# Scar Packs and Compliance Guide

[Back to Documentation Index](index.md)

Scar Packs package Semgrep YAML rules, custom gates, synthetic scars, and Target 40 critic rubrics into portable opt-in directories.
Teams use Scar Packs to enforce private company coding standards, regulated safety profiles, and application or MCP tool conventions without modifying Makeflow plugin files.

---

## 1. Private and Enterprise Standards Pitch

Engineering organizations maintain internal coding standards, architecture decision records (ADRs), and security review checklists.
Those rules fail when they stay trapped in wikis that coding agents never read.

Scar Packs turn private standards into executable workflow gates:

1. **Private Git Repositories**: Host internal compliance packs in private Git repositories with access controls.
2. **Git Submodules**: Pin a team pack as a Git submodule. Point `packs.paths` to that submodule directory.
3. **Shared Folders**: Mount organization packs from read-only shares or home checkouts. Use `{workspace}`, `{agent_data}`, `{plugin_root}`, or `~` tokens in `packs.paths`.
4. **Strict Opt-In Isolation**: Packs never activate silently by file extension alone. Every repository opts in through `.workflow/config.json`, `<agent_plugin_data>/config.json`, or `.workflow/state/ticket_packs.json`.

Configure a private pack in `.workflow/config.json`:

```json
{
  "packs": {
    "paths": [
      "vendor/company-standards-pack",
      "~/enterprise-packs/security-adr-pack"
    ],
    "enforcement": "strict"
  }
}
```

---

## 2. Known Standards Catalog

Makeflow's Scar Pack framework supports clean-room open packs and privately licensed organizational packs across four domains.
Never copy copyrighted text from proprietary standards into public repositories.
Keep licensed institutional prose inside private packs hosted under `packs.paths`.

### Aviation and Aerospace

| Standard | Typical Scope | Packaging Guidance |
| :--- | :--- | :--- |
| `JPL-D-60411` | Safety-critical flight C software (Power of 10 lineage) | Private institutional pack or clean-room original MIT rules inspired by public principles. |
| NASA `NPR 7150.2` | NASA software engineering and assurance requirements | Combine process checklists in `critic_rubric.md` with static gates and receipts. |
| `DO-178C` | Airborne software considerations and traceability | Enforce coding rules in `rules/`, deterministic checkers in `gates/`, and waiver logs in `packCompliance`. |
| `DO-254` | Airborne electronic hardware design assurance | Scope HDL or verification tooling gates via `includePaths` and `critic_rubric.md`. |
| `JSF AV C++` | Joint Strike Fighter Air Vehicle C++ coding rules | Partition AST rules into `rules/cpp/` and compiler warning gates into `gates/`. |
| `ECSS-E-ST-40C` | European Space Agency software engineering standard | Map verification checklists into `scars/` and `critic_rubric.md` with strict waivers. |

### Automotive, Rail, and Safety-Critical Systems

| Standard | Typical Scope | Packaging Guidance |
| :--- | :--- | :--- |
| `MISRA-C` | Embedded C safety guidelines (licensed rulebook) | Keep copyrighted rule text in a private company pack under `packs.paths`. |
| `AUTOSAR C++14` | Automotive safety-critical C++14 guidelines | Pair `clang-tidy` or compiler flag custom gates with `rules/cpp/` Semgrep checks. |
| `ISO 26262` | Road vehicle functional safety lifecycle | Use strict enforcement, mandatory waiver rationale, and archived `packCompliance` receipts. |
| `EN 50128` | Railway control and protection software | Require non-waivable safety rules in `waiverPolicy.nonWaivableRules`. |
| `IEC 61508` | Functional safety of electrical and programmable systems | Stack domain safety packs with language-specific static analysis gates. |
| `TigerStyle` | Deterministic systems engineering (`Apache-2.0`) | Bundled `Apache-2.0` opt-in compliance pack at [`packs/tigerstyle/`](../packs/tigerstyle/pack.json). |
| SEI `CERT` | Secure coding rules for C, C++, Java, and Python | Map syntactic checks to `rules/` and dataflow or build checks to `gates/`. |

### Medical and Regulated Domains

| Standard | Typical Scope | Packaging Guidance |
| :--- | :--- | :--- |
| `IEC 62304` | Medical device software lifecycle processes | Record pack manifest SHA-256 digests and human waivers inside `approvals.json`. |
| `HIPAA` | Protected health information (PHI) safeguards | Ban PHI logging in `rules/` and verify access boundaries in `critic_rubric.md`. |
| `NIST SSDF` | Secure Software Development Framework (`SP 800-218`) | Bundled public-domain opt-in compliance pack at [`packs/nist-ssdf/`](../packs/nist-ssdf/pack.json). |
| `NIST SSDF GenAI` | Generative AI and Foundation Models Profile (`SP 800-218A`) | Bundled public-domain opt-in companion pack at [`packs/nist-ssdf-ai/`](../packs/nist-ssdf-ai/pack.json). |
| `PCI-DSS` | Payment card data handling and cryptography | Enforce secret redaction, TLS rules, and audit logging via strict packs. |

### Open Community Style and Security Guides

| Standard | Typical Scope | Packaging Guidance |
| :--- | :--- | :--- |
| `C++ Core Guidelines` | Modern safe C++ resource and ownership rules | Combine `rules/cpp/` Semgrep checks with `scars/` design guidance. |
| `Rust API Guidelines` | Idiomatic public Rust crate design and safety | Pair `clippy` custom gates with `critic_rubric.md` API audits. |
| `OpenSSF` | OpenSSF Concise Guide and MITRE CWE Top 25 | Bundled MIT opt-in compliance pack at [`packs/openssf-cwe/`](../packs/openssf-cwe/pack.json). |
| `Google Style Guides` | Multi-language style conventions (`CC-BY-3.0`) | Bundled `CC-BY-3.0` opt-in compliance pack at [`packs/google-style/`](../packs/google-style/pack.json). |
| `Airbnb JS` | JavaScript and TypeScript style rules (`MIT`) | Bundled MIT opt-in compliance pack at [`packs/airbnb-js/`](../packs/airbnb-js/pack.json). |

---

## 3. Worked `JPL-D-60411` Compliance Walkthrough

This walkthrough shows how an engineering team builds a clean-room embedded C compliance pack modeled on `JPL-D-60411` principles using [`examples/packs/strict-embedded-c-template/`](../examples/packs/strict-embedded-c-template/pack.json).

### Step 1: Respect Licensing Boundaries

- Write original Simple English rules, scar prose, and rubric items when publishing MIT packs.
- Never copy verbatim clauses from copyrighted standards (`MISRA-C`, `DO-178C`, or proprietary institutional manuals) into public packs.
- Store internal company adaptations in private Git repos and reference them via `packs.paths`.

### Step 2: Partition Rules Using `D < N * C`

Makeflow applies the automation cost threshold `D < N * C` (automation development cost `D` is less than expected future exposures `N` times per-violation cost `C`):

1. **Semgrep YAML (`rules/`)**: Enforce deterministic syntax and API bans first. For example, `rules/c/no-dynamic-heap-alloc.yaml` bans `malloc`, `calloc`, `realloc`, and `free` in embedded C control paths.
2. **Custom Deterministic Gates (`gates/`)**: Enforce structural or toolchain invariants that exceed single-pattern Semgrep matching. For example, `gates/check_c_function_length.py` verifies bounded function length, and production teams can invoke `gcc -Wall -Wextra -Werror` or `clang-tidy`. Custom gate subprocesses run inside a default-deny minimal toolchain environment (`sanitize_pack_gate_env()`), stripping unrelated ambient secrets and GNU Make recursion variables (`SCAR-LANG-PYTHON-SYS-0003`). Operators can forward specific named variables via `packs.gateEnvAllowlist`, `MAKEFILE_WORKFLOW_PACKS_GATE_ENV_ALLOWLIST`, `packs.overrides.<pack-id>.gateEnvAllowlist`, or `.workflow/state/ticket_packs.json`. Pack manifests (`pack.json`) cannot self-grant ambient environment passthrough.
3. **Synthetic Scars (`scars/` -> `scars_registry.db`)**: Teach design intent that requires human or agent reasoning, such as `SCAR-PACK-EMBEDDED-C-0001` for bounded hardware register wait loops.
4. **Target 40 Critic Rubric (`critic_rubric.md`)**: Anchor domain review checklists verbatim at Target 40 alongside `04_six_pillars_adversarial_review.md`.

### Step 3: Author, Compile, and Validate with `scripts/scar_pack.py`

Use `scripts/scar_pack.py` for every pack lifecycle operation without hand-editing JSON:

```bash
# Scaffold a new compliance, application_mcp, or domain pack
python3 scripts/scar_pack.py init .workflow/packs/flight-c --kind compliance --languages c

# Compile scars/*.json into scars_registry.db using lib/scars/builder.py
python3 scripts/scar_pack.py build examples/packs/strict-embedded-c-template

# Validate pack.json, watchlist, Semgrep YAML rules, scars, gates, and SQLite parity
python3 scripts/scar_pack.py validate examples/packs/strict-embedded-c-template

# List installed and configured packs
python3 scripts/scar_pack.py list
python3 scripts/scar_pack.py list --json

# Rank non-enforced pack scars against scar_telemetry.db exposures
python3 scripts/scar_pack.py automation-candidates examples/packs/strict-embedded-c-template --threshold 3
python3 scripts/maintain_scars.py automation-candidates --pack strict-embedded-c-template

# Graduate a pack scar via JSON edit plus build_pack_scars() rebuild
python3 scripts/maintain_scars.py automate --pack strict-embedded-c-template --id SCAR-PACK-EMBEDDED-C-0001 --enforced-by gate:max-c-function-length
python3 scripts/scar_miner.py author-rule --pack strict-embedded-c-template --id SCAR-PACK-EMBEDDED-C-0001 --language c --pattern "goto $LBL;"
```

Always commit compiled `scars_registry.db` alongside `scars/*.json` in tracked packs (`SCAR-DOC-0015`).
Re-run `python3 scripts/scar_pack.py build <dir>` and `python3 scripts/scar_pack.py validate <dir>` after every scar JSON edit.
Graduation CLIs (`maintain_scars.py automate --pack` and `scar_miner.py automate` or `author-rule --pack`) update `scars/<SCAR-ID>.json` atomically and rebuild `scars_registry.db` via `build_pack_scars()`.
Never mutate a pack `scars_registry.db` file directly.

### Step 4: Stack Packs, Enforce `strict`, and Inspect Compliance Receipts

Activate packs at project, global, or ticket scope with `scripts/scar_pack.py`:

```bash
python3 scripts/scar_pack.py enable strict-embedded-c-template --scope project --enforcement strict
python3 scripts/scar_pack.py enable my-domain-pack --scope ticket --enforcement advisory
python3 scripts/scar_pack.py disable old-pack --scope project
```

Stacking precedence follows `ticket_packs.json` > `packs.paths` > `packs.enabled`, subtracting `packs.disabled`.
When `enforcement` is `strict`, unwaived `ERROR` Semgrep findings and failing custom gates block Target 30, Target 40, and Target 50 progression.
Deviations require a structured human waiver in `.workflow/state/ticket_packs.json` satisfying `waiverPolicy` (`allowed`, `requireRationale`, `requireApprover`, `maxDurationDays`, and `nonWaivableRules`).

Inspect the resulting `packCompliance` object in three sealed workflow artifacts:

- `.workflow/state/30_regression_receipt.json`: Records `activePacks` (ID, version, `manifestSha256`, Semgrep summary, gate exit codes), `skippedPacks`, `languageCoverage`, `waivers`, and optional `advisoryDiagnostics`.
- `.workflow/state/40_critic_review.md`: Summarizes active packs, explicit per-language AST coverage disclosures, and anchored `critic_rubric.md` paths.
- `.workflow/state/approvals.json`: Preserves the approved compliance snapshot at Target 50.

### Template Pack Production Contrast Matrix (`SCAR-DOC-0010`)

The bundled template pack [`examples/packs/strict-embedded-c-template/`](../examples/packs/strict-embedded-c-template/pack.json) keeps dependencies minimal for clarity.
Before deploying an embedded C compliance pack to production firmware, upgrade the didactic shortcuts listed below:

| Template Simplification | Production Compliance Architecture | Reason |
| :--- | :--- | :--- |
| Line-based brace counter in `gates/check_c_function_length.py` | `clang-tidy` (`readability-function-size`) or `libclang` AST gate | Macros, strings, and `#ifdef` branches can skew naive brace counts. |
| Single heap-allocation Semgrep YAML rule | Full compiler warning gate (`-Wall -Wextra -Werror -Wconversion`) plus multi-rule `rules/c/` suite | Single syntax rules do not catch type narrowing or undefined behavior. |
| Empty `upstream_repos` and `upstream_docs` arrays | Populated GitHub tool repos and toolchain documentation URLs | Keeps rules synchronized with compiler and analyzer releases. |

---

## 4. Polyglot Ticket Scoping and Coverage Matrix

Scar Packs never scan untouched repository languages.

- **Target 15 and Target 20**: Activation evaluates Section 3 planned files from `.workflow/state/20_plan.md`.
- **Target 30, Target 40, and Target 50**: Activation evaluates changed Git diff files intersected with per-pack `includePaths` globs.
- **Zero-Config Fast Path**: Repositories with zero configured packs skip directory scans and emit zero `packCompliance` schema churn.

Inspect enforcement coverage across all canonical Makeflow polyglot languages in `lib/reference_manuals.py`:

```bash
python3 scripts/scar_pack.py coverage
python3 scripts/scar_pack.py coverage --json --pack-dir examples/packs/strict-embedded-c-template
```

The deterministic Language x Pack matrix displays four enforcement indicators per cell:

- `R`: Semgrep YAML rules covering that language.
- `G`: Custom deterministic gates covering that language.
- `S`: Synthetic scars covering that language.
- `C`: Target 40 `critic_rubric.md` covering that language.

---

## 5. Watchlist Maintenance and Scar Retirement

Keep application, MCP, and toolchain packs accurate without spending LLM tokens on routine freshness checks.

### Configure `watchlist` in `pack.json`

Declare upstream GitHub repositories, documentation URLs, review cadence, and optional local binary smoke probes:

```json
{
  "watchlist": {
    "upstream_repos": [
      { "repo": "semgrep/semgrep", "last_reviewed_tag": "v1.100.0" }
    ],
    "upstream_docs": [
      {
        "url": "https://example.org/tool/manual",
        "etag": "\"abc123\"",
        "content_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
      }
    ],
    "tested_versions": { "semgrep": ">=1.90.0" },
    "last_verified_at": "2026-12-26",
    "review_cadence_days": 90,
    "smoke_probes": [
      {
        "id": "tool-version-check",
        "binary": "python3",
        "args": ["--version"],
        "expect_exit_code": 0,
        "expect_stdout_regex": "Python 3\\."
      }
    ]
  }
}
```

### Run Zero-LLM Freshness Audits

Run the Makefile target or invoke `scripts/scar_pack.py check-freshness` directly:

```bash
make check-pack-freshness
make check-pack-freshness PACK_DIRS="examples/packs/strict-embedded-c-template .workflow/packs/my-pack"
python3 scripts/scar_pack.py check-freshness examples/packs/strict-embedded-c-template --json
```

The engine queries GitHub Releases or Commits APIs and checks HTTP doc headers (`HEAD`, `ETag`, `Last-Modified`, SHA-256).
It also checks `review_cadence_days` and runs installed `smoke_probes` inside an allowlisted environment.
Missing optional probe binaries report `SKIPPED_MISSING_BINARY` instead of failing.

### Update Snapshots and Retire Fixed Scars to `dormant`

After reviewing upstream release notes and verifying pack rules:

1. Open `<pack>/scars/*.json` for each fixed scar. Set `superseded_in` to the fixing version and set `lifecycle` to `"dormant"`.
2. Recompile and verify parity:
   ```bash
   python3 scripts/scar_pack.py build <pack-dir>
   python3 scripts/scar_pack.py validate <pack-dir>
   ```
3. Refresh stored release tags, doc headers, content hashes, and `last_verified_at` atomically:
   ```bash
   python3 scripts/scar_pack.py check-freshness <pack-dir> --update-snapshot
   ```
4. At Target 90 closeout, record stale or contradicted mounted pack items with `python3 scripts/scar_miner.py pack-feedback`.

---

## 6. Application and MCP Scar Packs

Application and MCP Scar Packs (`kind: "application_mcp"`) teach agents safe rules for driving desktop apps and MCP tools.
Applications use a first-class `applications` field instead of overloading `languages`.
Keep `languages` for programming or config languages (such as `python` or `gdscript`).
Declare target application slugs in `applications` (such as `["blender"]` or `["godot"]`).
For pure GUI tools without code files, an `application_mcp` pack may set `"languages": []` alongside a non-empty `"applications"` list.

### Core Cross-App MCP Scars (`MIT`)

Makeflow bundles five original MIT cross-app MCP control scars in `skills/makeflow/data/scars_registry.db` under `framework: "mcp"`:

- `SCAR-TOOL-0026`: Save a backup checkpoint or disposable copy before mutating binary project files over MCP.
- `SCAR-TOOL-0027`: Prefer headless CLI batching over live GUI MCP sockets for repeatable exports and validations.
- `SCAR-TOOL-0028`: Run targeted bounded property queries instead of dumping full scene graphs or document trees.
- `SCAR-TOOL-0029`: Apply small incremental MCP edits paired with visual viewport verification via `read_file`.
- `SCAR-TOOL-0030`: Keep synchronous MCP main-thread calls brief and re-query state after manual GUI edits.

### Reference Blender MCP Pack (`packs/blender-mcp/`)

Makeflow ships the clean-room MIT reference pack [`packs/blender-mcp/`](../packs/blender-mcp/pack.json) inside `{plugin_root}/packs/`.
Like every Scar Pack, `blender-mcp` stays strictly opt-in until you enable it:

```bash
python3 scripts/scar_pack.py list
python3 scripts/scar_pack.py enable blender-mcp --scope project
python3 scripts/scar_pack.py validate packs/blender-mcp --workspace .
```

Use `--scope project`, `--scope ticket`, or `includePaths` when you also work on non-Blender Python repositories.
Because `blender-mcp` declares `"languages": ["python"]`, unscoped `--scope global` activates it on all Python tickets.

The Blender pack provides:

1. **14 Clean-Room MIT Scars (`SCAR-PACK-BLENDER-0001` through `0014`)**: Covers `bpy.data`, `bmesh`, `StructRNA`, and `bpy.app.timers` main-thread marshaling. Also covers radians, Z-up exports, scale, normals, modifiers, textures, `.blend` checkpoints, and bounded viewport loops.
2. **Version-Pinned API Drift Tags (`applies_versions`)**: Tags Blender 4.0+ `Principled BSDF` socket renames (`>=4.0`) and Blender 4.1+ `use_auto_smooth` removal (`>=4.1`). Also tags Blender 4.2 through 5.0 EEVEE, Grease Pencil v3, compositor, and Action changes (`>=4.2`).
3. **Semgrep Python Rules (`rules/python/`)**: Flags removed `use_auto_smooth` attributes and `bpy.ops` loops offline.
4. **Watchlist Freshness**: Tracks `blender/blender`, official Blender API docs, and `tested_versions`. Includes an optional `blender --version` probe that reports `SKIPPED_MISSING_BINARY` when Blender is absent.

### Playwright MCP Pack (`packs/playwright-mcp/`)

Makeflow bundles the optional [`packs/playwright-mcp/`](../packs/playwright-mcp/pack.json) pack for `microsoft/playwright-mcp` and Playwright inside `{plugin_root}/packs/`.
Enable it explicitly in repositories that run Playwright tests or drive browsers over MCP:

```bash
python3 scripts/scar_pack.py enable playwright-mcp --scope project
python3 scripts/scar_pack.py build packs/playwright-mcp
python3 scripts/scar_pack.py validate packs/playwright-mcp --workspace .
```

Use `--scope project`, `--scope ticket`, or `includePaths` when you work on unrelated repositories.
Because `playwright-mcp` declares `"languages": ["typescript", "javascript", "python"]`, unscoped `--scope global` activates it on those tickets.

The Playwright MCP pack provides:

1. **14 Compiled Scars (`SCAR-PACK-PLAYWRIGHT-0001` through `0014`)**: Original MIT and attributed Apache-2.0 scars cover snapshots, role locators, landmark scoping, waits, iframes, and Shadow DOM. They also cover stale refs, `--isolated` contexts, production safety, `storageState` hygiene, console diagnostics, and clean browser exit.
2. **Offline Semgrep Rules (`rules/javascript/`, `rules/python/`)**: Flags `waitForTimeout`, `wait_for_timeout`, and `networkidle` waits across TypeScript, JavaScript, and Python with positive and negative fixtures under `rules/fixtures/`.
3. **Target 40 Critic Rubric (`critic_rubric.md`)**: Anchors Playwright MCP verification checks automatically when `packs.enabled` includes `"playwright-mcp"`.
4. **Watchlist Freshness**: Tracks `microsoft/playwright-mcp`, `microsoft/playwright`, official Playwright docs, `tested_versions`, and an optional `playwright --version` probe.

### Chrome DevTools MCP Pack (`packs/chrome-devtools-mcp/`)

Makeflow bundles the optional [`packs/chrome-devtools-mcp/`](../packs/chrome-devtools-mcp/pack.json) pack for `ChromeDevTools/chrome-devtools-mcp` and CDP inside `{plugin_root}/packs/`.
Enable it explicitly in repositories that inspect live pages, network waterfalls, or performance traces over Chrome DevTools MCP:

```bash
python3 scripts/scar_pack.py enable chrome-devtools-mcp --scope project
python3 scripts/scar_pack.py build packs/chrome-devtools-mcp
python3 scripts/scar_pack.py validate packs/chrome-devtools-mcp --workspace .
```

Use `--scope project`, `--scope ticket`, or `includePaths` when you work on unrelated repositories.
Because `chrome-devtools-mcp` declares `"languages": ["javascript", "typescript"]`, unscoped `--scope global` activates it on those tickets.

The Chrome DevTools MCP pack provides:

1. **14 Compiled Scars (`SCAR-PACK-CHROME-DEVTOOLS-0001` through `0014`)**: Original MIT and attributed Apache-2.0 scars cover isolated profiles, loopback remote debugging, and TLS verification. They also cover bounded network, console, trace, and heap capture, ephemeral live edits, CDP target lifecycle, source maps, timing resets, and header redaction.
2. **Offline Semgrep Rules (`rules/javascript/`)**: Flags wildcard `--remote-debugging-address=0.0.0.0`, `::`, or `[::]` binds and disabled TLS checks in JavaScript and TypeScript. Positive and negative fixtures live under `rules/fixtures/`.
3. **Target 40 Critic Rubric (`critic_rubric.md`)**: Anchors Chrome DevTools MCP verification checks automatically when `packs.enabled` includes `"chrome-devtools-mcp"`.
4. **Watchlist Freshness**: Tracks `ChromeDevTools/chrome-devtools-mcp`, official tool and configuration docs, CDP docs, `tested_versions`, and an optional `chrome-devtools-mcp --version` probe.

### Docker MCP Pack (`packs/docker-mcp/`)

Makeflow bundles the optional [`packs/docker-mcp/`](../packs/docker-mcp/pack.json) pack for Docker Engine, BuildKit, Compose v2, and `docker/mcp-gateway` inside `{plugin_root}/packs/`.
Enable it explicitly in repositories that build container images, manage Compose stacks, or drive Docker MCP servers:

```bash
python3 scripts/scar_pack.py enable docker-mcp --scope project
python3 scripts/scar_pack.py build packs/docker-mcp
python3 scripts/scar_pack.py validate packs/docker-mcp --workspace .
```

Use `--scope project`, `--scope ticket`, or `includePaths` when you work on unrelated repositories.
Because `docker-mcp` declares `"languages": ["dockerfile", "yaml"]`, unscoped `--scope global` activates it on all Dockerfile and YAML tickets.

The Docker MCP pack provides:

1. **14 Compiled Scars (`SCAR-PACK-DOCKER-0001` through `0014`)**: Original MIT and attributed Apache-2.0 scars cover socket boundaries, least-privilege capabilities, non-root containers, and volume protection. They also cover digest pinning, multi-stage builds, BuildKit secret mounts, cache order, bounded logs, diagnostics, loopback ports, Compose isolation, and `docker/mcp-gateway`.
2. **Offline Semgrep Rules (`rules/dockerfile/`, `rules/yaml/`)**: Flags `/var/run/docker.sock` mounts, `privileged: true`, and `0.0.0.0` or `[::]` port binds in Compose YAML. Also flags floating base image tags and literal secret `ENV` or `ARG` values in Dockerfiles. Positive and negative fixtures live under `rules/fixtures/`.
3. **Target 40 Critic Rubric (`critic_rubric.md`)**: Anchors Docker security, volume protection, BuildKit, log scoping, and Compose isolation checks automatically when `packs.enabled` includes `"docker-mcp"`.
4. **Watchlist Freshness**: Tracks `docker/mcp-gateway`, `docker/compose`, `moby/buildkit`, official Docker and MCP docs, `tested_versions`, and an optional `docker --version` probe.

### Standalone Interactive MCP Query Ergonomics

You can query mounted `application_mcp` packs during live MCP sessions without starting a Git branch, `20_plan.md`, or pull request:

```json
{
  "tool": "workflow_query_scars",
  "arguments": {
    "application": "blender",
    "query": "smooth shading normals"
  }
}
```

- **Explicit `application` filter**: Passing `application: "blender"` mounts configured packs declaring `"blender"` in `pack.json`. It filters SQLite rows to that application even when zero Git diff files exist and `language` is omitted.
- **Standalone filterless queries**: Calling `workflow_query_scars(query="blender viewport")` outside an active diff mounts configured `application_mcp` packs without `includePaths`. Unrelated compliance packs stay skipped.
- **Coding ticket isolation**: During normal code tickets (for example editing Rust files without `application: "blender"`), `blender-mcp` stays skipped. Language tickets incur zero noise.
- **Standalone interactive exposure telemetry**: Outside an active Git ticket session, `workflow_query_scars` records mounted `application_mcp` pack exposures in `scar_telemetry.db` idempotently once per interactive session. Active Git ticket sessions skip standalone recording so Target 90 closeout never double counts exposures. Rank accumulated interactive exposures with `python3 scripts/scar_pack.py automation-candidates <pack-dir>`.

### Visual Verification Synergy (`#383`)

Coordinate viewport and render checks in `application_mcp` packs with Makeflow's visual verification design (`#383`):

1. Apply small incremental MCP edits and render multi-angle viewport previews or exported frames (`SCAR-TOOL-0029`, `SCAR-PACK-BLENDER-0014`).
2. Inspect every rendered image directly with `read_file`. Catch clipped geometry, inverted normals, missing textures, or framing flaws early.
3. For Git-backed `#383` workflows, store ephemeral frames under `.workflow/state/visual_proof/`. Record per-frame `read_file` observations in `35_visual_proof.json` for Target 75 review.

### Authoring Packs for `#621` Through `#631`

Start new Application and MCP packs from [`examples/packs/application-mcp-template/`](../examples/packs/application-mcp-template/pack.json) or scaffold with `scripts/scar_pack.py init`:

```bash
python3 scripts/scar_pack.py init packs/godot-mcp \
  --kind application_mcp \
  --applications godot \
  --languages gdscript
python3 scripts/scar_pack.py build packs/godot-mcp
python3 scripts/scar_pack.py validate packs/godot-mcp --workspace .
```

Keep bundled packs 100% clean-room MIT or permissive open-content licensed (`docs/scar-maintenance.md`).
Never paraphrase copyleft manuals section-by-section into bundled packs.
Mount external copyleft or proprietary packs locally through `packs.paths` or `scars.databases`.

---

## 7. Bundled NIST SSDF (`SP 800-218`) Compliance Pack (`packs/nist-ssdf/`)

Makeflow bundles the optional public-domain compliance pack [`packs/nist-ssdf/`](../packs/nist-ssdf/pack.json) inside `{plugin_root}/packs/`.
All normative checks anchor on NIST SP 800-218 Version 1.1 Final (February 2022).
Covered practice groups are `PO.1` to `PO.5`, `PS.1` to `PS.3`, `PW.1` to `PW.9`, and `RV.1` to `RV.3`.
Like every Scar Pack, `nist-ssdf` stays strictly opt-in until you enable it:

```bash
python3 scripts/scar_pack.py enable nist-ssdf --scope project --enforcement strict
python3 scripts/scar_pack.py validate packs/nist-ssdf --workspace .
```

The `nist-ssdf` pack includes five components:

1. **Supply-Chain Semgrep YAML Rules (`rules/` + `rules/tests/`)**: Flags unpinned GitHub Actions (`PW.4`, `PS.1`), `permissions: write-all` (`PS.1`), and unpinned container base images (`PW.4`). Also flags `curl | sh` installers (`PW.4`, `PS.1`) and disabled TLS or signature checks (`PW.4`, `PW.5`).
2. **Deterministic Hygiene Gate (`ssdf-lockfile-and-security-policy`)**: Checks for a non-empty `SECURITY.md` disclosure policy (`RV.1`) and committed pinned lockfiles for detected package manifests (`PW.4`).
3. **Optional Receipt Gate (`ssdf-sbom-and-vuln-receipt`)**: Validates CycloneDX or SPDX JSON SBOM artifacts (`PS.3`) and SARIF or JSON vulnerability receipts (`PW.8`, `RV.1`). Enable it via `.workflow/ssdf_gates.json` or allowlisted `MAKEFLOW_SSDF_*` environment variables.
4. **12 Compiled Public-Domain Scars (`SCAR-PACK-NIST-SSDF-0001` through `0012`)**: Maps `PO`, `PS`, `PW`, and `RV` practices into Makeflow workflows with NIST SP 800-218 provenance.
5. **Target 40 Critic Rubric and Dual Watchlist**: Anchors SSDF traceability checks plus a non-normative note on upcoming Rev. 1 `PS.4` update-delivery hygiene. The watchlist tracks both `https://csrc.nist.gov/pubs/sp/800/218/final` and `https://csrc.nist.gov/pubs/sp/800/218/r1/ipd` for `scripts/scar_pack.py check-freshness`.

Enable optional SBOM and vulnerability-scan receipt verification by adding `.workflow/ssdf_gates.json`:

```json
{
  "requireSbom": true,
  "sbomPath": "sbom.cdx.json",
  "requireVulnScan": true,
  "vulnScanPath": "vuln-scan.sarif.json",
  "failOnCritical": true
}
```

---

## 8. Bundled OpenSSF and MITRE CWE Top 25 Compliance Pack (`packs/openssf-cwe/`)

Makeflow bundles the optional MIT compliance pack [`packs/openssf-cwe/`](../packs/openssf-cwe/pack.json) inside `{plugin_root}/packs/`.
The pack enforces cross-language secure coding practices from two public sources.
It draws from the OpenSSF Concise Guide for Developing More Secure Software (`CC-BY-4.0` docs / `Apache-2.0` code).
It also covers MITRE CWE Top 25 Most Dangerous Software Weaknesses (Copyright The MITRE Corporation, CWE trademark).
Like every Scar Pack, `openssf-cwe` stays strictly opt-in until you enable it:

```bash
python3 scripts/scar_pack.py enable openssf-cwe --scope project --enforcement strict
python3 scripts/scar_pack.py build packs/openssf-cwe
python3 scripts/scar_pack.py validate packs/openssf-cwe --workspace .
```

The `openssf-cwe` pack includes five components:

1. **Cross-Language CWE Semgrep YAML Rules (`rules/` + `rules/tests/`)**: Covers command injection (`CWE-78`), SQL injection (`CWE-89`), XSS (`CWE-79`), and path traversal (`CWE-22`). Also covers unsafe deserialization (`CWE-502`), hardcoded credentials (`CWE-798`), SSRF (`CWE-918`), weak crypto (`CWE-327`, `CWE-330`), disabled TLS (`CWE-295`), wildcard CORS (`CWE-942`), and unsafe temp files (`CWE-377`). Positive and negative fixtures live in `rules/tests/`.
2. **Optional Dependency-Audit Gate (`openssf-cwe-dependency-audit`)**: Runs an allowlisted local scanner (`pip-audit`, `npm`, `cargo-audit`, `govulncheck`, `osv-scanner`, `bundle-audit`, `composer`, or `dotnet`) or validates a SARIF/JSON receipt.
3. **Optional Secret-Scan Gate (`openssf-cwe-secret-scan`)**: Runs an allowlisted local secret scanner (`gitleaks`, `trufflehog`, or `detect-secrets`) with redacted diagnostics, or validates a SARIF/JSON receipt.
4. **12 Compiled Scars (`SCAR-PACK-OPENSSF-CWE-0001` through `0012`)**: Covers allowlists, parameterized queries, output encoding, least privilege, auth boundaries (`CWE-306`, `CWE-862`, `CWE-863`), safe defaults, and dependency hygiene.
5. **Target 40 Critic Rubric and Watchlist**: Audits trust boundaries, authorization checks, secret handling, and fail-closed error paths. The watchlist tracks `ossf/wg-best-practices-os-developers` and MITRE CWE Top 25 URLs for `scripts/scar_pack.py check-freshness`.

Enable optional dependency-audit or secret-scan hooks by adding `.workflow/openssf_cwe_gates.json`.
If you configure gates via `MAKEFLOW_OPENSSF_*` environment variables instead, forward those variable names through `packs.gateEnvAllowlist`.

```json
{
  "dependencyAudit": {
    "enabled": true,
    "scanner": "osv-scanner",
    "requireScanner": false
  },
  "secretScan": {
    "enabled": true,
    "scanner": "gitleaks",
    "requireScanner": false
  }
}
```

---

## 9. Bundled NIST SSDF GenAI (`SP 800-218A`) Companion Pack (`packs/nist-ssdf-ai/`)

Makeflow bundles the optional public-domain companion pack [`packs/nist-ssdf-ai/`](../packs/nist-ssdf-ai/pack.json) inside `{plugin_root}/packs/`.
All normative checks anchor on NIST SP 800-218A Final (July 26, 2024) for Generative AI and Dual-Use Foundation Models.
Covered practice groups are `PO.1` to `PO.5`, `PS.1` to `PS.3`, `PW.1` to `PW.9` (including `PW.3` training data integrity), and `RV.1` to `RV.3`.
Teams building or integrating AI models stack `nist-ssdf-ai` cleanly on top of `nist-ssdf` with zero rule ID, gate ID, or scar ID collisions:

```bash
python3 scripts/scar_pack.py enable nist-ssdf --scope project --enforcement strict
python3 scripts/scar_pack.py enable nist-ssdf-ai --scope project --enforcement strict
python3 scripts/scar_pack.py validate packs/nist-ssdf-ai --workspace .
```

The `nist-ssdf-ai` pack includes five components:

1. **AI Security Semgrep YAML Rules (`rules/` + `rules/tests/`)**: Flags unsafe `torch.load`, pickle, and `numpy.load` model deserialization (`PS.1`, `PS.2`, `PW.4`). Flags unpinned remote model or dataset downloads (`PS.1`, `PW.3`, `PW.4`) and `trust_remote_code=True` (`PS.1`, `PW.4`, `PW.6`). Also flags hardcoded AI provider API keys (`PO.5`, `PS.1`, `PW.6`) and unvalidated model execution sinks (`PW.1`, `PW.2`, `PW.6`, `PW.9`).
2. **Deterministic Model and Dataset Provenance Gate (`ssdf-ai-model-provenance`)**: Validates model pins, safe serialization formats, dataset licenses, and `PW.3` poisoning checks (`PS.1`, `PS.2`, `PW.3`, `PW.4`). Automatically validates present provenance manifests and enforces required manifests when enabled.
3. **Optional Evaluation and Red-Team Receipt Gate (`ssdf-ai-eval-and-redteam-receipt`)**: Validates AI benchmark evaluation receipts (`PW.8`) and adversarial red-team safety receipts (`PW.8`, `RV.1`, `RV.2`). Enable it via `.workflow/ssdf_ai_gates.json` or allowlisted `MAKEFLOW_SSDF_AI_*` environment variables.
4. **12 Compiled Public-Domain Scars (`SCAR-PACK-NIST-SSDF-AI-0001` through `0012`)**: Maps AI SDLC failure modes across `PO`, `PS`, `PW`, and `RV`. Records `PW.3` data integrity controls and NIST SP 800-218A provenance.
5. **Target 40 Critic Rubric and Dual Watchlist**: Anchors AI traceability checks for dataset provenance, pinned models, inference boundaries, red-team coverage, acquirer vetting, and waivers. The watchlist tracks `https://csrc.nist.gov/pubs/sp/800/218a/final` and parent `https://csrc.nist.gov/pubs/sp/800/218/final` for `scripts/scar_pack.py check-freshness` and `scripts/doc_refs.py`.

Enable required provenance, evaluation, and red-team receipt verification by adding `.workflow/ssdf_ai_gates.json`:

```json
{
  "requireProvenanceManifest": true,
  "provenanceManifestPath": "ai-provenance.json",
  "requireEvalReceipt": true,
  "evalReceiptPath": "ai-eval-receipt.json",
  "requireRedTeamReceipt": true,
  "redTeamReceiptPath": "ai-redteam-receipt.json",
  "failOnHighRisk": true
}
```

---

## 10. Bundled TigerBeetle TigerStyle Compliance Pack (`packs/tigerstyle/`)

Makeflow bundles the optional `Apache-2.0` systems engineering compliance pack [`packs/tigerstyle/`](../packs/tigerstyle/pack.json) inside `{plugin_root}/packs/`.
The pack encodes safety, performance, and developer-experience principles from TigerBeetle's [`docs/TIGER_STYLE.md`](https://github.com/tigerbeetle/tigerbeetle/blob/main/docs/TIGER_STYLE.md) (`Apache-2.0`).
Like every Scar Pack, `tigerstyle` stays strictly opt-in until you enable it:

```bash
python3 scripts/scar_pack.py enable tigerstyle --scope project --enforcement strict
python3 scripts/scar_pack.py build packs/tigerstyle
python3 scripts/scar_pack.py validate packs/tigerstyle --workspace .
```

The `tigerstyle` pack includes five components:

1. **Systems Language Semgrep YAML Rules (`rules/{c,cpp,rust,go}/` + `rules/tests/`)**: Flags unbounded loops, direct recursion, and hot-path dynamic heap allocation. Also flags architecture-dependent integer fields (`usize`, bare `int`) in structs, compound negated conditions, missing switch defaults, implicit `fallthrough`, and discarded error returns.
2. **Cross-Language Structural Metrics Gate (`tigerstyle-structural-metrics`)**: Covers Zig, C, C++, Rust, and Go with comment- and string-aware scanning. Enforces the 70-line function limit, minimum assertion density on non-trivial functions, and Zig lexical checks (unbounded `while (true)`, direct recursion, and negated compound conditions). Semgrep lacks a native Zig AST parser. Zig tickets therefore report `No Semgrep AST rules ran for zig` alongside active `gates` and `scars + critic_rubric`.
3. **Optional Native Toolchain Gate (`tigerstyle-native-toolchain`)**: Disabled by default. Enable allowlisted compiler or build warning hooks (`zig-build`, `zig-test`, `cargo-clippy`, `go-vet`, `c-warnings`, `cpp-warnings`) or JSON/SARIF warning receipt checks via `.workflow/tigerstyle_gates.json`.
4. **12 Compiled `Apache-2.0` Scars (`SCAR-PACK-TIGERSTYLE-0001` through `0012`)**: Covers explicit bounds, paired assertions, split conditions, zero recursion, static allocation, and fixed-width integers. Also covers explicit error handling, resource budgets, batching, cache layout, unit-suffixed naming, and comments. `SCAR-PACK-TIGERSTYLE-0001` and `critic_rubric.md` distinguish explicit runtime upper bounds and full paginated loops from `SCAR-TOOL-0016` silent dataset truncation.
5. **Target 40 Critic Rubric and Watchlist**: Anchors TigerStyle review checks and waiver governance automatically when `tigerstyle` is active. The watchlist tracks `tigerbeetle/tigerbeetle` (`docs/TIGER_STYLE.md`) for `scripts/scar_pack.py check-freshness` and `scripts/doc_refs.py`.

Configure optional structural overrides or native compiler checks by adding `.workflow/tigerstyle_gates.json`:

```json
{
  "maxFunctionLines": 70,
  "minAssertionsPerFunction": 2,
  "assertionCheckMinLines": 10,
  "toolchainGate": {
    "enabled": true,
    "tool": "zig-build",
    "requireTool": false
  }
}
```

---

## 11. Bundled Google Style Guides Compliance Pack (`packs/google-style/`)

Makeflow bundles the optional `CC-BY-3.0` compliance pack [`packs/google-style/`](../packs/google-style/pack.json) inside `{plugin_root}/packs/`.
The pack encodes enforceable semantic rules from Google's [`google/styleguide`](https://github.com/google/styleguide) (`CC-BY-3.0`).
Supported languages are C++, Python, Go, Java, TypeScript, Bash, and R.
Like every Scar Pack, `google-style` stays strictly opt-in until you enable it:

```bash
python3 scripts/scar_pack.py enable google-style --scope project --enforcement strict
python3 scripts/scar_pack.py build packs/google-style
python3 scripts/scar_pack.py validate packs/google-style --workspace .
```

The `google-style` pack includes five components:

1. **Seven-Language Semgrep YAML Rules (`rules/` and `rules/tests/`)**: Targets enforceable non-formatting rules across all seven languages. Covers Python mutable defaults, bare `except:`, wildcard imports, mutable globals, and unmanaged `open()`. Covers TypeScript `any`, `var`, `namespace`, double casts, and coercing equality. Covers C++ header `using namespace`, static destructors, implicit constructors, and C-style casts. Covers Go ignored errors, `init()` side effects, context structs, and library panics. Covers Bash unquoted expansions, `eval`, missing `local`, and unchecked `cd`. Covers Java unsafe deserialization, reflection, and mutable public statics. Covers R `attach()`, `T`/`F` shortcuts, and `<<-` super-assignment.
2. **Optional Linter Adapter Gate (`google-style-linters`)**: Disabled by default. Enable allowlisted linters (`ruff`, `shellcheck`, `golangci-lint`, or `auto`) via `.workflow/google_style_gates.json`. Supports JSON and SARIF lint receipt checks.
3. **14 Compiled `CC-BY-3.0` Scars (`SCAR-PACK-GOOGLE-STYLE-0001` through `0014`)**: Captures Google Style rationales for readability, ownership, API boundaries, docstrings, and errors. Records upstream section URLs and Google LLC attribution.
4. **Target 40 Critic Rubric and License Notice (`critic_rubric.md`, `LICENSE`)**: Audits API readability, docstrings, modularity, idioms, and waivers. Preserves explicit `CC-BY-3.0` Google LLC attribution.
5. **Watchlist Freshness**: Tracks `google/styleguide` (`gh-pages` branch) and all seven official guide URLs. Works with `scripts/scar_pack.py check-freshness` and `scripts/doc_refs.py`.

Enable optional standard linter checks by adding `.workflow/google_style_gates.json`:

```json
{
  "enabled": true,
  "linter": "auto",
  "requireLinter": false
}
```

---

## 12. Declarative Runtime `toolGuards` in `pack.json`

Static Semgrep rules and pack gates inspect files on disk.
They cannot intercept live shell commands or Model Context Protocol (MCP) tool calls during execution.
Scar Packs can declare an optional, data-only `toolGuards` array inside `pack.json` for `PreToolUse` enforcement.

### Schema and Supported Target Types

Every `toolGuards` entry requires `id`, `target`, `scarId`, `action`, `message`, and `reflex`.
Supported `target` values are `run_command` and `call_mcp_tool`:

- **`run_command`**: Matches shell command text with `commandPattern` and optional `excludePattern`.
- **`call_mcp_tool`**: Matches `serverPattern`, `toolPattern`, and optional `argPattern` against canonical sorted JSON arguments. Also matches double-underscore `mcp__<server>__<tool>` tool names.
- **`action`**: Accepts only `ask` or `deny`. Any `allow` or bypass action fails validation.

```json
{
  "toolGuards": [
    {
      "id": "no-docker-volume-prune",
      "target": "run_command",
      "scarId": "SCAR-PACK-DOCKER-0004",
      "action": "deny",
      "commandPattern": "\\bdocker\\s+system\\s+prune\\b.*(?:--volumes|-v)\\b",
      "excludePattern": "--dry-run\\b",
      "message": "Deleting Docker volumes causes irreversible data loss.",
      "reflex": "Remove --volumes and prune only explicit stopped containers."
    },
    {
      "id": "confirm-mcp-delete",
      "target": "call_mcp_tool",
      "scarId": "SCAR-PACK-DOCKER-0010",
      "action": "ask",
      "serverPattern": "\\Adocker(?:_mcp)?\\Z",
      "toolPattern": "\\A(?:delete|remove|prune)_[a-z0-9_]+\\Z",
      "argPattern": "\"force\"\\s*:\\s*true",
      "message": "Destructive MCP delete call requires confirmation.",
      "reflex": "Inspect target resources before approving force deletion."
    }
  ]
}
```

### Static Validation Limits and Scar Linkage

`load_pack_manifest` and `scripts/scar_pack.py validate` enforce strict static bounds before runtime:

1. **Rule count cap**: At most `50` `toolGuards` rules per pack.
2. **Regex length cap**: At most `512` single-line characters per pattern without control characters.
3. **ReDoS rejection**: Blocks Regular Expression Denial of Service (ReDoS, slow exponential backtracking) patterns. Rejects nested quantifiers (`(a+)+`), backreferences (`\1`, `(?P=name)`), inline verbose `(?x)`, and overlapping repeated alternations (`(a|ab)+`). Also rejects adjacent unbounded overlapping quantifiers (`.*.*`), quantifier bounds above `100`, and group nesting deeper than `16`.
4. **Action restriction**: Rejects every action other than `ask` or `deny`.
5. **Bidirectional scar linkage**: `scripts/scar_pack.py validate` verifies that every `toolGuard.scarId` exists in `<pack>/scars/*.json`. Pack scars may record `"enforced_by": "tool-guard:<pack-id>:<rule-id>"`. Validation verifies that `<pack-id>`, `<rule-id>`, and `scarId` match.

### Runtime Scoping and Security Boundaries

`lib/guards/pre_tool_guard.py` evaluates `toolGuards` with four strict guarantees:

1. **Zero arbitrary pack code execution**: `PreToolUse` reads only validated JSON regex data. It never imports or runs pack Python files.
2. **Non-weakening precedence**: Core Makeflow guards always run first with `deny > force_ask > allow` precedence. A pack `deny` can tighten a core `force_ask`. No pack can downgrade a core `deny` or `force_ask`.
3. **Strict opt-in and scope isolation**: Only explicitly enabled, scope-matched packs trigger `toolGuards`. Disabled packs, unmatched `includePaths`, and unmatched language packs never fire. When zero enabled packs declare `toolGuards`, evaluation skips immediately.
4. **Vector 4 Reflex output**: Matching `deny` and `ask` (`force_ask`) rules emit standard `SCAR-ID`, `TRIGGER`, `REJECTED`, and `REFLEX` lines.

---

## 13. Bundled Airbnb JavaScript Style Guide Compliance Pack (`packs/airbnb-js/`)

Makeflow bundles the optional MIT compliance pack [`packs/airbnb-js/`](../packs/airbnb-js/pack.json) inside `{plugin_root}/packs/`.
The pack encodes enforceable semantic rules from Airbnb's [`airbnb/javascript`](https://github.com/airbnb/javascript) (`Copyright (c) 2012 Airbnb`, MIT).
Supported languages are JavaScript and TypeScript, including JSX and TSX React components.
Like every Scar Pack, `airbnb-js` stays strictly opt-in until you enable it:

```bash
python3 scripts/scar_pack.py enable airbnb-js --scope project --enforcement strict
python3 scripts/scar_pack.py build packs/airbnb-js
python3 scripts/scar_pack.py validate packs/airbnb-js --workspace .
```

The `airbnb-js` pack includes five components:

1. **14 Semgrep YAML Rules (`rules/javascript/` and `rules/tests/`)**: Targets enforceable non-formatting rules across JavaScript, TypeScript, JSX, and TSX. Covers `var` declarations, chained assignments, global writes, parameter reassignment, loose equality, `eval()`, `new Function()`, and direct `Object.prototype` calls. Also covers unguarded `for..in` loops, mutating array iterations, missing `parseInt` radix, array-index React `key`, direct `this.state` mutation, and unsanitized `dangerouslySetInnerHTML`.
2. **Optional ESLint Integration Gate (`airbnb-js-eslint`)**: Disabled by default. Detects existing project ESLint configs (`eslint.config.*`, `.eslintrc*`, or `package.json` `eslintConfig`) and runs repo-local or `PATH` `eslint`. Supports native ESLint JSON arrays, summary JSON objects, and SARIF receipt validation via `.workflow/airbnb_js_gates.json`.
3. **12 Compiled MIT Scars (`SCAR-PACK-AIRBNB-JS-0001` through `0012`)**: Covers block scoping, accidental globals, parameter immutability, shallow-copy aliasing, destructuring, module hygiene, strict equality, and React component safety. Records `Copyright (c) 2012 Airbnb` attribution and verified upstream section anchors.
4. **Target 40 Critic Rubric and License Notice (`critic_rubric.md`, `LICENSE`)**: Audits side-effect isolation, shared object immutability, module boundaries, React render purity, and waiver governance. Preserves explicit Airbnb MIT attribution.
5. **Watchlist Freshness**: Tracks `airbnb/javascript` (`master` branch) and the core and React style guide URLs. Works with `scripts/scar_pack.py check-freshness` and `scripts/doc_refs.py`.

Enable optional ESLint integration checks by adding `.workflow/airbnb_js_gates.json`:

```json
{
  "enabled": true,
  "requireConfig": false,
  "requireLinter": false
}
```

Read [Configuration and Custom Models](configuration.md) and [Semgrep Rules and User Rulesets](semgrep.md) for related settings.

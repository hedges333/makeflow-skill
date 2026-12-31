# Frameworks Support

[Back to Documentation Index](index.md)

Makeflow separates language guidance, framework guidance, and opt-in compliance packs into three orthogonal layers:

1. **Layer 1 (Languages and Dialects)**: Auto-detected language guides live in `skills/makeflow/references/polyglot/`. See [Polyglot Support](polyglot.md).
2. **Layer 2 (Code Frameworks and Major Libraries)**: Auto-detected framework guides live in [`skills/makeflow/references/frameworks/`](../skills/makeflow/references/frameworks/README.md).
3. **Layer 3 (Standards, Compliance, and App/MCP Overlays)**: Opt-in Scar Packs live in `packs/`. See [Scar Packs and Compliance Guide](scar-packs.md).

## Target 15 Auto-Detection and Guide Composition

At Target 15, `archaeology-worker` runs `make -f .workflow/state/Makefile detect-stack` (or `python3 scripts/detect_stack.py --repo-root . --json`).
The detector parses project manifests using Python standard library parsers and reports `frameworks`, `polyglot_manuals`, and `framework_manuals`.
Makeflow composes detected Layer 2 framework guides alongside their matched Layer 1 parent language guides across Target 15, Target 20, and Target 30.
Multi-language frameworks (such as React, Next.js, Vue, Spring Boot, Android, ASP.NET Core, and Tauri) share one framework guide without duplicating files across parent languages.

## Framework Scar Ontology and Query Isolation

Bundled Layer 2 synthetic scars live under `skills/makeflow/data/scars/frameworks/<fw>/` and compile into `skills/makeflow/data/scars_registry.db`.
Every bundled framework scar obeys five invariants:

1. **Canonical IDs**: Framework scars use `SCAR-FW-<FRAMEWORK>-<DOMAIN>-<NNNN>` with an uppercase alphanumeric framework key from `VALID_SCAR_FRAMEWORKS`.
2. **Declared Parent Languages**: The `languages` field lists one or more parent languages declared in `FRAMEWORK_PARENT_LANGUAGES[<fw>]`.
3. **Exact Framework Scope**: Compilation preserves exact `frameworks: ["<fw>"]` metadata without merging prose-extracted sibling frameworks.
4. **Zero Bare-Language Leakage**: Calling `workflow_query_scars(language=...)` without `framework` excludes `SCAR-FW-*` rows while keeping all existing non-`SCAR-FW-*` rows visible.
5. **Permissive SPDX Provenance**: Every bundled framework scar cites MIT-compatible open-source references matching `PERMISSIVE_SCAR_LICENSES` or clean-room runtime semantics (`MIT`).

For each detected framework `<fw>`, agents run targeted `workflow_query_scars(framework="<fw>", query="...", workflowPhase="...")` queries alongside standard language and universal queries.
See [`02_archaeology_and_planning.md`](../skills/makeflow/references/02_archaeology_and_planning.md) and [`11_polyglot_monorepos.md`](../skills/makeflow/references/11_polyglot_monorepos.md) for Target 15 and Target 20 instructions.

## Framework-Scoped Bundled Semgrep Rules

High-signal framework traps ship as MIT-licensed Semgrep rules under `skills/makeflow/data/rules/frameworks/<fw>/<SCAR-FW-...>.yaml`.
Keep positive and negative verification fixtures under `skills/makeflow/data/rules/frameworks/<fw>/fixtures/` (or `tests/`).
Makeflow excludes fixture directories (`PACK_NON_RULE_DIRS`) from rule validation and live scans.

Framework Semgrep rules follow five strict invariants:

1. **Deterministic Manifest Scoping**: `lib/guards/semgrep_guard.py` calls `detect_stack()` from `lib/stack_detect.py` and mounts `rules/frameworks/<fw>/` only when `<fw>` is detected in repository manifests or passed via `--frameworks`. Plain language repositories load zero framework rules.
2. **Ontology and Parent-Language Validation**: `scripts/semgrep_check.py --validate-rules --strict` validates `<fw>` against `VALID_SCAR_FRAMEWORKS`, validates every declared rule language against `FRAMEWORK_PARENT_LANGUAGES[<fw>]`, and enforces `metadata.license: MIT`.
3. **Bidirectional Scar Linking**: Each automated or hybrid framework scar records `enforced_by: "semgrep:skills/makeflow/data/rules/frameworks/<fw>/<SCAR-FW-...>.yaml"` in its JSON file and compiles into `skills/makeflow/data/scars_registry.db` via `make build-scars`.
4. **Missing-Semgrep Prose Fallback**: When `semgrep` is unavailable locally, `workflow_query_scars` keeps `automated` `SCAR-FW-*` scars active as prose and emits an install warning while preserving bare-language isolation.
5. **`D < N * C` Authoring Guidance for `#786` Tickets**: Add a framework Semgrep rule only when deterministic AST detection cost (`D`) stays lower than repeated incident frequency (`N`) times fix cost (`C`). Target concrete, zero-false-positive API or config traps. Set `lifecycle: "automated"` when the rule enforces the entire scar, or `lifecycle: "hybrid"` when design prose must remain visible.
6. **Unified Graduation CLI Support**: `classify_enforcement_mechanisms()` recommends `skills/makeflow/data/rules/frameworks/<fw>/<SCAR-ID>.yaml` for `SCAR-FW-*` scars. Use `scripts/scar_miner.py automate-plan` and `scripts/scar_miner.py author-rule --rule-tier framework` to validate parent languages and write framework Semgrep rules. Use `scripts/maintain_scars.py automate` to update `skills/makeflow/data/scars/frameworks/<fw>/<SCAR-ID>.json` and rebuild `scars_registry.db`.

Read [Semgrep Rules and User Rulesets](semgrep.md) for full CLI flags, tier discovery, and offline runtime controls.

## Registered Framework Guides

Individual framework guides register in `FRAMEWORK_GUIDE_BY_KEY` (`lib/reference_manuals.py`) and appear in the table below as each framework guide lands.

| Framework / Library | Key | Parent Languages | Detection Markers | Guide |
| :--- | :--- | :--- | :--- | :--- |
| FastAPI | `fastapi` | `python` | `pyproject.toml`, `requirements*.txt` (`fastapi`, `fastapi-slim`) | [fastapi.md](../skills/makeflow/references/frameworks/fastapi.md) |
| Next.js | `nextjs` | `javascript`, `typescript` | `package.json` (`next`), `next.config.*` | [nextjs.md](../skills/makeflow/references/frameworks/nextjs.md) |
| Node.js | `nodejs` | `javascript`, `typescript` | `package.json` (`engines.node`, `express`, `fastify`, `koa`, `hono`, `@nestjs/core`, `@types/node`), `.nvmrc` | [nodejs.md](../skills/makeflow/references/frameworks/nodejs.md) |
| React | `react` | `javascript`, `typescript` | `package.json` (`react`, `react-dom`) | [react.md](../skills/makeflow/references/frameworks/react.md) |

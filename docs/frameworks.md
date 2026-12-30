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

## Registered Framework Guides

Individual framework guides register in `FRAMEWORK_GUIDE_BY_KEY` (`lib/reference_manuals.py`) and appear in the table below as each framework guide lands.

| Framework / Library | Key | Parent Languages | Detection Markers | Guide |
| :--- | :--- | :--- | :--- | :--- |
| Next.js | `nextjs` | `javascript`, `typescript` | `package.json` (`next`), `next.config.*` | [nextjs.md](../skills/makeflow/references/frameworks/nextjs.md) |
| Node.js | `nodejs` | `javascript`, `typescript` | `package.json` (`engines.node`, `express`, `fastify`, `koa`, `hono`, `@nestjs/core`, `@types/node`), `.nvmrc` | [nodejs.md](../skills/makeflow/references/frameworks/nodejs.md) |
| React | `react` | `javascript`, `typescript` | `package.json` (`react`, `react-dom`) | [react.md](../skills/makeflow/references/frameworks/react.md) |

# Makeflow Documentation

This directory organizes Makeflow documentation as a progressive disclosure tree (`SCAR-DOC-0016`). Start with the user guides below, then inspect maintainer runbooks or auto-generated API docs as needed.

## User Guides

- [Usage Guide](usage.md): Start local or GitHub tickets, run the 14-target DAG, and use Pure Git Mode. Also covers pause gates, built-in checks, and history ledgers.
- [Configuration and Custom Models](configuration.md): Configure cascaded JSON files, four worker roles, subagent models, and `/effort` inheritance. Also covers environment overrides, peer reviews, and session parking.
- [Multi-Agent Setup and Enforcement](multi-agent.md): Setup instructions for Google Antigravity, Claude Code, OpenAI Codex, Cursor, GitHub Copilot, ChatGPT, and OpenCode.
- [OpenCode Setup and Operations Guide](opencode.md): Dedicated OpenCode guide for global or project-local installation, ESM plugin hooks, MCP configuration, subagents, and clean uninstallation.
- [Polyglot Support](polyglot.md): Detection markers, test runners, smoke test templates, and linters for all supported polyglot stacks.
- [Frameworks Support](frameworks.md): Layer 2 composable framework guides, Target 15 auto-detection, `SCAR-FW-*` ontology, and query isolation.
- [Scar Packs and Compliance Guide](scar-packs.md): Private enterprise standards, regulated standards catalog, bundled NIST SSDF (`packs/nist-ssdf/`, `packs/nist-ssdf-ai/`), OpenSSF / MITRE CWE Top 25 (`packs/openssf-cwe/`), TigerStyle (`packs/tigerstyle/`), Google Style Guides (`packs/google-style/`), and Airbnb JavaScript Style Guide (`packs/airbnb-js/`) compliance packs, Application and MCP packs (`packs/blender-mcp/`, `packs/playwright-mcp/`, `packs/chrome-devtools-mcp/`, `packs/docker-mcp/`), standalone `workflow_query_scars` queries, `scripts/scar_pack.py` CLI, and watchlist freshness checks.
- [Semgrep Rules and User Rulesets](semgrep.md): Five-tier rule discovery, language-safe scoping, Community/Registry/Pro/third-party packs, licensing boundaries, and system library detection.

## Architecture and Maintainer Guides

- [Architecture and Foundations](architecture.md): Computer science foundations, Vector 4 Reflexes, MCP tools, hooks, and repository layout.
- [Scar Maintenance](scar-maintenance.md): Internal maintainer workflow for syncing, processing, reconciling overrides, and vetting the bundled Synthetic Scars SQLite database.

## Auto-Generated Code Reference

- [API Reference](api/index.md): Generated directly from Python ASTs and PEP 257 docstrings across `lib/`, `scripts/`, and `mcp/`. Rebuild with `make docs` and verify with `make docs-check`.

## Deep Agent Reference Manuals

Detailed phase procedures used by Makeflow agents live in [`skills/makeflow/references/`](../skills/makeflow/references/00_quickstart_and_mental_model.md) and [`skills/makeflow/SKILL.md`](../skills/makeflow/SKILL.md).
Cross-stack schema evolution and data backfill defaults live in [`skills/makeflow/references/database_migrations.md`](../skills/makeflow/references/database_migrations.md).
CI sharding, parallel testing, and toolchain caching defaults live in [`skills/makeflow/references/15_ci_and_test_harness_engineering.md`](../skills/makeflow/references/15_ci_and_test_harness_engineering.md).

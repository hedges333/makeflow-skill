<p align="center">
  <img src="assets/logo.svg" width="140" height="140" alt="Makefile Workflow Logo">
</p>

<h1 align="center">Makefile Workflow Skill for AI Coding Agents</h1>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
  <a href="https://github.com/hedges333/makeflow-skill"><img src="https://img.shields.io/badge/plugin-antigravity-38bdf8.svg" alt="Antigravity Plugin"></a>
  <a href="https://github.com/hedges333/makeflow-skill"><img src="https://img.shields.io/badge/protocols-MCP%20%7C%20Hooks%20%7C%20Rules-818cf8.svg" alt="Protocols"></a>
  <a href="https://github.com/hedges333/makeflow-skill"><img src="https://img.shields.io/badge/polyglot-multi--language-10b981.svg" alt="Polyglot Support"></a>
</p>

<p align="center">
  Compaction-immune, DAG-based software engineering assistant workflow for Google Antigravity, Claude Code, OpenAI Codex, Cursor, GitHub Copilot, ChatGPT, and OpenCode.
</p>

<p align="center">Stop arguing with the AI coding assistant as if it is a "junior" or even a "person." Make it work like the machine that it is.</p>

---

## About

The Makefile Workflow (Makeflow) is a deterministic task orchestration plugin for AI coding agents. Unstructured sessions fail on long tasks because chat compression drops rules. Agents also commit unreviewed edits, run tests too late, and drift out of scope.

Makeflow prevents those failures with six built-in mechanisms:

1. **14-Target Makefile DAG**: The agent follows a dependency graph without loops (`.workflow/state/Makefile`) enforced by Vector 4 Reflex gates.
2. **Memento State Files**: Numbered cards under `<workspace>/.workflow/state/` let any fresh or compacted session resume cleanly without colliding across repositories.
3. **Built-in Socratic Deliberation**: Targets 15 and 20 run Socratic checks, invariant audits, BDD discovery, and doc impact analysis. No manual user prompt is needed.
4. **Six Human Pause Gates**: The agent stops and waits for your chat approval at six gates. Gates cover Plan (`T20`), Blocker Triage (`T42`), Review (`T45`), Commit (`T50`), Push (`T60`), and Landing (`T75`).
5. **Configurable Worker Modes**: Routine phases default to `"supervisor"` mode for prompt cache warmth. `adversarial-critic` defaults to `"subagent"` mode for independent review.
6. **Audio Alert Notifications**: Hooks play a bundled CC0 sound (`ui_interaction_bell` default) when the agent asks a question or stops idle for human input. Run `python3 scripts/play_alert.py --test` to verify playback. Configure custom paths, `"bell"`, or silence under `notifications` in [Configuration and Models](docs/configuration.md).

---

## Installation

### Prerequisites

Makeflow requires **GNU Make 3.81+** and Python 3.9+.
On macOS, Xcode Command Line Tools `/usr/bin/make` ships GNU Make 3.81 and works without extra setup.
On BSD or Solaris systems, Makeflow automatically falls back to `gmake` when `make` is missing or non-GNU.
You can also point the `MAKE` environment variable to any GNU Make 3.81+ binary.
Optional static-analysis tools (`ruff` and `semgrep`) run offline checks across `.venv/bin` and `PATH`.
Inside a Makeflow checkout, run `make setup-venv` to install both `ruff` and `semgrep` into `.venv`.
Run `git pull && make setup-venv` to upgrade local `.venv` tools to the pinned versions in `requirements-dev.txt`.
When `semgrep` is absent, Semgrep-automated scars stay active as prose in `workflow_query_scars`.
You can configure local Semgrep Community Edition, Registry, Pro, or third-party rule packs via `semgrep.extraRuleDirs` and `semgrep.extraConfigs`.
Say `"Please add my semgrep libraries to makeflow-skill config"` to detect and add installed libraries automatically. See [Semgrep Rules and User Rulesets](docs/semgrep.md).

### Google Antigravity CLI (`agy`)

```bash
agy plugin install https://github.com/hedges333/makeflow-skill
```

From a local clone:

```bash
agy plugin install .
```

### Bash Installer or GNU Make

```bash
curl -fsSL https://raw.githubusercontent.com/hedges333/makeflow-skill/main/install.sh | bash
```

From a local clone, validate, test, and install with:

```bash
make install
```

### OpenCode

Install Makeflow natively into `~/.config/opencode/` (plugin bridge, MCP server, skill, four subagents, and rules):

```bash
curl -fsSL https://raw.githubusercontent.com/hedges333/makeflow-skill/main/install.sh | bash -s -- --opencode
```

From a local clone:

```bash
make install-opencode
```

See the [OpenCode Setup Guide](docs/opencode.md) for project-local installs, plugin hooks, and uninstallation.
See [Multi-Agent Setup](docs/multi-agent.md) for Claude Code, OpenAI Codex, Cursor, GitHub Copilot, ChatGPT, and OpenCode setup.

### Built-in Technical English and TDD Guidelines

Makeflow enforces clear technical communication with inline Simple English rules and detailed standards in [`skills/makeflow/references/resources/language/english/`](./skills/makeflow/references/resources/language/english/). It also guides planning and execution with complexity-scaled test-driven development resources in [`skills/makeflow/references/resources/tdd/`](./skills/makeflow/references/resources/tdd/).

---

## Quickstart

Start work in plain chat with no boilerplate prompt. Makeflow supports GitHub issues (`GH-<N>`) and local or Pure Git tasks (`LOCAL-<N>`).

1. Open your repository with your AI coding agent active.
2. State your task in chat (for example `"Add a health endpoint at /api/health"` or `"Resolve issue #42"`).
3. Wait while the agent creates a ticket branch (such as `feat/local-1-health-endpoint` or `fix/42-auth-timeout`). It then scans your codebase and drafts `.workflow/state/20_plan.md`.
4. Read the plan at Target 20 and reply `"Plan approved. Proceed."`
5. Review the Red-Green TDD results and Six-Pillar audit. Approve each pause gate through commit, push, merge, and Target 90 `CHANGELOG.md` updates.

---

## Documentation

Browse the full documentation tree in [`docs/`](docs/index.md):

| Guide | Contents |
| :--- | :--- |
| [Documentation Index](docs/index.md) | Reading map across user guides, maintainer guides, and generated API docs. |
| [Usage Guide](docs/usage.md) | Starting tickets (Chat/Local, GitHub, Backlog), 14-target DAG, Pure Git Mode, six pause gates, test isolation, and Target 90 history ledger. |
| [Configuration and Models](docs/configuration.md) | Config cascade, full JSON schema, all four worker roles, Antigravity model tiers and `/effort` inheritance, environment variables, peer reviews, and session parking. |
| [Multi-Agent Setup](docs/multi-agent.md) | Native enforcement and installation for Antigravity ([`./hooks.json`](./hooks.json)), Claude Code, OpenAI Codex, Cursor, Copilot, ChatGPT, and OpenCode. |
| [OpenCode Setup Guide](docs/opencode.md) | Native OpenCode installer, ESM plugin bridge, MCP config, four subagents, troubleshooting, and clean uninstall. |
| [Polyglot Support](docs/polyglot.md) | Language detection, test runners, smoke test templates, and linters across all supported stacks. |
| [Frameworks Support](docs/frameworks.md) | Layer 2 composable framework guides, Target 15 auto-detection, `SCAR-FW-*` ontology, and query isolation. |
| [Scar Packs and Compliance](docs/scar-packs.md) | Opt-in compliance, domain, and app/MCP packs, `scripts/scar_pack.py` CLI, watchlist freshness checks, and MIT template pack. |
| [Semgrep Rules and User Rulesets](docs/semgrep.md) | Five-tier rule discovery, language-safe scoping, Community/Registry/Pro/third-party packs, licensing boundaries, and library detection. |
| [Architecture and Foundations](docs/architecture.md) | Six computer science models, Vector 4 Reflex gates, MCP tools, lifecycle hooks, and repository layout. |
| [Scar Maintenance](docs/scar-maintenance.md) | Internal maintainer workflow for `make sync-scars`, `scripts/maintain_scars.py`, interactive `agy` processing, and scar vetting. |
| [API Reference](docs/api/index.md) | Auto-generated code documentation for `lib/`, `scripts/`, and `mcp/` built by `make docs` and verified by `make docs-check`. |

---

## License and Acknowledgments

### Copyright and License

Copyright (c) 2026 Mark Hedges. To some extent copyright 2026 Randal L. Schwartz where his work was used with permission.

This repository uses the MIT License. Read [`LICENSE`](./LICENSE) for the full license text.
The bundled database `skills/makeflow/data/scars_registry.db` is a compilation where individual rows may carry per-row SPDX `license`, `reference_source`, and `reference_url` attribution.
All Semgrep YAML rule files under `skills/makeflow/data/rules/` are original MIT-licensed rules.
Makeflow invokes `semgrep` strictly as an external user-installed CLI subprocess and never bundles or links the Semgrep engine.
The rest of `makeflow-skill` remains MIT-licensed.

### No Warranty

Makeflow, its workflow rules, and the bundled synthetic scars database are provided "as is", with no warranty of any kind.
The authors disclaim all express and implied warranties, including merchantability, non-infringement, and fitness for any particular purpose.
You use this software and all AI agent workflow guidance strictly at your own risk.

### Donations

Unofficially, this is Jobware or Coffeeware. If you like it, please [donate to buy me a coffee](https://ko-fi.com/stellaratorgames). If you really like it, or if your company finds it invaluable, please offer me a job.

### Acknowledgments

- **Methodology**: Created by [Randal L. Schwartz](https://github.com/RandalSchwartz) in the [*Synthetic Scars* series on DEV.to](https://dev.to/randalschwartz/series/44156) and GitHub Gist `598a1f2b5760a23c1d70b57e9e85393f`.
- **Plugin Packaging and Polyglot Guides**: Maintained by [Mark Hedges](https://github.com/hedges333).
- **Documentation Style**: Inline Simple English rules use public-domain and open-source guides in [`skills/makeflow/references/resources/language/english/`](./skills/makeflow/references/resources/language/english/). Sources include `plainlanguage.gov`, `MIL-STD-38784B`, `NASA SP-7084`, *Google Developer Documentation Style Guide* (`CC-BY-4.0`), and *Attempto Controlled English*.
- **TDD Resources**: Distilled in [`skills/makeflow/references/resources/tdd/`](./skills/makeflow/references/resources/tdd/) from seven license-verified open-source projects:
  - [`obra/superpowers`](https://github.com/obra/superpowers) by Jesse Vincent (`MIT`).
  - [`mattpocock/skills`](https://github.com/mattpocock/skills/tree/main/skills/engineering/tdd) by Matt Pocock (`MIT`).
  - [`tweag/agentic-coding-handbook`](https://github.com/tweag/agentic-coding-handbook) by Modus Labs (`MIT`).
  - [`AsiaOstrich/universal-dev-standards`](https://github.com/AsiaOstrich/universal-dev-standards) by Universal Development Standards Contributors (`CC BY 4.0` / `MIT`).
  - [`fheikens/stdd`](https://github.com/fheikens/stdd) by Frank Heikens (`CC BY 4.0`).
  - [`emilybache/DiamondKata`](https://github.com/emilybache/DiamondKata) by Emily Bache (`MIT`).
  - [`emilybache/Racing-Car-Katas`](https://github.com/emilybache/Racing-Car-Katas) by Emily Bache (`MIT`).
- **Design Patterns**: [Game Programming Patterns](https://gameprogrammingpatterns.com) by Robert Nystrom and *Design Patterns: Elements of Reusable Object-Oriented Software* by E. Gamma, R. Helm, R. Johnson, and J. Vlissides (Addison-Wesley, 1994).
- **Audio Alert Sounds**: Six CC0 public-domain clips bundled in [`assets/sounds/`](./assets/sounds/) with source attributions in [`assets/sounds/CREDITS.md`](./assets/sounds/CREDITS.md).
- **Vector 4 Reflexes**: Inspired by Francisco Grandón (`@fgrandon`) in the [*Antigravity Field Notes*](https://dev.to/fgrandon/series/45720) series.

# OpenCode Setup and Operations Guide

[Back to Documentation Index](index.md) | [Multi-Agent Setup](multi-agent.md)

Makeflow provides full native support for OpenCode. It combines the 14-target Makefile DAG, stdio MCP server, four OpenCode subagents, platform-neutral rules, and a zero-dependency ESM plugin bridge.

## Prerequisites

Install these tools before setting up Makeflow in OpenCode:

1. **GNU Make 3.81+** (or `gmake` on BSD and Solaris).
2. **Python 3.9+** available as `python3` on your `PATH`.
3. **OpenCode** installed and configured with your preferred model provider.

## Installation

### Global Installation (Recommended)

Install Makeflow into `~/.config/opencode/` so every OpenCode workspace inherits the plugin, skill, subagents, MCP server, and rules.

From a local clone:

```bash
./install.sh --opencode
```

Or run the Make target (which runs the full test suite first):

```bash
make install-opencode
```

Or install directly from GitHub:

```bash
curl -fsSL https://raw.githubusercontent.com/hedges333/makeflow-skill/main/install.sh | bash -s -- --opencode
```

Preview planned destination paths without modifying disk:

```bash
./install.sh --opencode --dry-run
```

### Project-Local Installation

Install Makeflow inside a single repository (`.opencode/` and `./opencode.json`) instead of your home directory:

```bash
./install.sh --opencode --project /path/to/your/repo
```

You can also invoke the Python CLI directly:

```bash
python3 scripts/install_opencode.py install --project /path/to/your/repo
```

## What the Installer Writes

The installer stages Makeflow non-destructively and preserves existing keys in `opencode.json`:

| Destination Path | Purpose |
| :--- | :--- |
| `~/.config/opencode/plugin_data/makeflow/runtime/` | Staged 13-entry Makeflow runtime tree (`lib/`, `mcp/`, `scripts/`, `skills/`, manifests). |
| `~/.config/opencode/plugins/makeflow.js` | Zero-dependency ESM plugin bridging OpenCode lifecycle hooks to Python guards. |
| `~/.config/opencode/skills/makeflow/` | Native OpenCode skill (`SKILL.md`, reference manuals, and bundled scar database). |
| `~/.config/opencode/agents/{archaeology-worker,tdd-worker,adversarial-critic,triage-worker}.md` | Four OpenCode subagent prompts (`mode: subagent`) with role-scoped tool permissions. |
| `~/.config/opencode/plugin_data/makeflow/AGENTS.md` | OpenCode-adapted Makeflow rules without Antigravity artifact requirements. |
| `~/.config/opencode/opencode.json` | Non-destructive merge adding `mcp.makeflow`, `instructions`, and `permission.bash` ask rules. |

For project-local installs, replace `~/.config/opencode/` with `<repo>/.opencode/` and `~/.config/opencode/opencode.json` with `<repo>/opencode.json`.

See [`adapters/opencode/opencode.json`](../adapters/opencode/opencode.json) for a standalone configuration template. If you copy that template manually, replace `/ABSOLUTE/PATH/TO` in `mcp.makeflow.command` with your actual home directory path.

## Native Enforcement via `makeflow.js`

The ESM plugin [`adapters/opencode/plugins/makeflow.js`](../adapters/opencode/plugins/makeflow.js) delegates every safety decision to Makeflow's Python guard authority with zero duplicated rules:

1. **`tool.execute.before`**: Sends `bash`, `read`, `write`, `edit`, `patch`, `question`, `task`, and `makeflow_workflow_advance_target` calls to `scripts/pre_tool_guard.py`. Throws an error on `"decision": "deny"`. This blocks destructive Git commands, live production databases, unauthorized governance writes, and out-of-scope harness reads (`SCAR-PROC-0124`). It also blocks pause-gate `question` calls (`SCAR-PROC-0161`) and same-turn pause-gate exits (`SCAR-PROC-0102`).
2. **`chat.message`**: Flushes assistant prose to the per-session JSONL transcript before recording each human turn. Makeflow then verifies intervening human approvals before exiting Target 20, Target 42, Target 45, Target 50, Target 60, and Target 75.
3. **`permission.ask`**: Runs `pre_tool_guard.py` in read-only mode. Maps `"deny"` to `"deny"` and `"force_ask"` (`git commit`, `git push`, `git rebase`, `gh pr merge`) to `"ask"`.
4. **`tool.execute.after`**: Records completed `question` responses and appends subagent wakeup steps when phase `task` workers finish (`SCAR-PROC-0095`).
5. **`experimental.chat.system.transform`**: Runs `scripts/session_start.py` once per session to inject active ticket state, configuration summary, and phase manual breadcrumbs.
6. **`experimental.session.compacting`**: Appends a `CHECKPOINT` boundary and runs `scripts/pre_invocation.py` so context compaction preserves active target and approval reminders.

## Configuration and User-Wide Scars

The merged MCP server sets `MAKEFLOW_AGENT=opencode` automatically. Makeflow resolves user-global OpenCode files under `~/.config/opencode/plugin_data/makeflow/`:

- User configuration: `~/.config/opencode/plugin_data/makeflow/config.json`
- User SQLite scars registry: `~/.config/opencode/plugin_data/makeflow/scars_registry.db`
- User SQLite scar telemetry: `~/.config/opencode/plugin_data/makeflow/scar_telemetry.db`

See [Configuration and Custom Models](configuration.md) for the full schema and environment overrides.

## Subagents

Makeflow installs four OpenCode subagents (`mode: subagent`):

- `archaeology-worker`: Read-only (`write: false`, `edit: false`, `bash: false`).
- `tdd-worker`: Read-write (`read: true`, `write: true`, `edit: true`, `bash: true`).
- `adversarial-critic`: Read-only Six-Pillar reviewer (`write: false`, `edit: false`, `bash: true`).
- `triage-worker`: Read-only CI and bot triager (`write: false`, `edit: false`, `bash: true`).

By default, routine roles run in `"supervisor"` mode and `adversarial-critic` runs in `"subagent"` mode.

## Uninstallation

Remove Makeflow from OpenCode while keeping your `opencode.json` settings, custom agents, `config.json`, and `scars_registry.db` intact:

```bash
./install.sh --uninstall-opencode
```

Or via GNU Make:

```bash
make uninstall-opencode
```

For a project-local install:

```bash
./install.sh --uninstall-opencode --project /path/to/your/repo
```

## Troubleshooting

- **MCP tools missing in OpenCode**: Check that `python3` is on your `PATH` and that `mcp.makeflow.enabled` is `true` in `opencode.json`.
- **Custom Python virtual environment**: Pass `--python /path/to/python3` to `scripts/install_opencode.py install` or set `MAKEFLOW_PYTHON` in your shell environment.
- **Custom runtime checkout**: Set `MAKEFLOW_PLUGIN_ROOT=/path/to/makeflow-skill` to point `makeflow.js` at a local development clone.
- **Verify OpenCode support locally**: Run `make test-opencode` from a Makeflow checkout to execute Python unit tests and live Node.js plugin hook checks.

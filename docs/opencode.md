# OpenCode Setup and Operations Guide

[Back to Documentation Index](index.md) | [Multi-Agent Setup](multi-agent.md)

Makeflow provides full native support for OpenCode v2.
It combines the 14-target Makefile DAG, stdio MCP server, four OpenCode v2 subagents, platform-neutral rules, and a zero-dependency ESM plugin bridge.

## Prerequisites

Install these tools before setting up Makeflow in OpenCode:

1. **GNU Make 3.81+** (or `gmake` on BSD and Solaris).
2. **Python 3.9+** available as `python3` on your `PATH`.
3. **OpenCode v2** installed and configured with your preferred model provider.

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

The installer stages Makeflow non-destructively and preserves existing keys in `opencode.json`.
It also removes stale Makeflow V1 keys (`mcp.makeflow` and Makeflow-managed `permission.bash` rules) while keeping user overrides intact.

| Destination Path | Purpose |
| :--- | :--- |
| `~/.config/opencode/plugin_data/makeflow/runtime/` | Staged 13-entry Makeflow runtime tree (`lib/`, `mcp/`, `scripts/`, `skills/`, manifests). |
| `~/.config/opencode/plugins/makeflow.js` | Zero-dependency OpenCode v2 ESM plugin auto-discovered directly by OpenCode. |
| `~/.config/opencode/skills/makeflow/` | Native OpenCode skill (`SKILL.md`, reference manuals, and bundled scar database). |
| `~/.config/opencode/agents/{archaeology-worker,tdd-worker,adversarial-critic,triage-worker}.md` | Four OpenCode v2 subagent prompts (`mode: subagent`) with V2 `permissions:` rule lists. |
| `~/.config/opencode/plugin_data/makeflow/AGENTS.md` | OpenCode-adapted Makeflow rules without Antigravity artifact requirements. |
| `~/.config/opencode/opencode.json` | Non-destructive V2 merge adding `mcp.servers.makeflow` (`disabled: false`), `instructions`, and plural `permissions` shell ask rules. |

For project-local installs, replace `~/.config/opencode/` with `<repo>/.opencode/` and `~/.config/opencode/opencode.json` with `<repo>/opencode.json`.

See [`adapters/opencode/opencode.json`](../adapters/opencode/opencode.json) for a standalone OpenCode v2 configuration template.
If you copy that template manually, replace `/ABSOLUTE/PATH/TO` in `mcp.servers.makeflow.command` with your actual home directory path.

## Native Enforcement via `makeflow.js`

The ESM plugin [`adapters/opencode/plugins/makeflow.js`](../adapters/opencode/plugins/makeflow.js) exports a plain OpenCode v2 definition `{ id: "makeflow", async setup(ctx) { ... } }` with zero npm dependencies.
It reads the workspace root from `ctx.location.directory` and delegates every safety decision to Makeflow's Python guard authority:

1. **`ctx.tool.hook("execute.before")`**: Sends `shell`, `read`, `edit`, `write`, `patch`, `question`, `subagent`, and `makeflow_workflow_advance_target` calls to `scripts/pre_tool_guard.py`. Throws an error on `"decision": "deny"`. This blocks destructive Git commands, live production databases, unauthorized governance writes, and out-of-scope harness reads (`SCAR-PROC-0124`). It also blocks pause-gate `question` calls (`SCAR-PROC-0161`) and same-turn pause-gate exits (`SCAR-PROC-0102`).
2. **`ctx.session.hook("prompt")`**: Flushes assistant prose captured from `ctx.event.subscribe` (`session.text.ended` and `session.message.content.updated`) before recording each human turn (`USER_INPUT`). Makeflow verifies intervening human approvals before exiting Target 20, Target 42, Target 45, Target 50, Target 60, and Target 75.
3. **`ctx.permission.hook("evaluate")`**: Runs `pre_tool_guard.py` in read-only mode on `event.action` and `event.resources`. Sets `event.effect` to `"deny"` or `"ask"` (`git commit`, `git push`, `git rebase`, `gh pr merge`) and populates `event.message`.
4. **`ctx.tool.hook("execute.after")`**: Records completed `question` responses from `event.result`. Releases the subagent airlock (`SCAR-PROC-0095`) on `session.execution.*` completion, or immediately when no child session ID is returned.
5. **`ctx.session.hook("context")`**: Runs `scripts/session_start.py` once per session and pushes `{ type: "text", text }` parts onto `event.system`.
6. **`ctx.session.hook("compaction")`**: Appends a `CHECKPOINT` boundary, runs `scripts/pre_invocation.py`, and pushes reload reminders onto `event.system`.
7. **Cleanup callback**: Returns an async teardown function from `setup(ctx)` that aborts the `ctx.event.subscribe` stream on unload.

## Configuration and User-Wide Scars

The merged MCP server sets `MAKEFLOW_AGENT=opencode` automatically.
Makeflow resolves user-global OpenCode files under `~/.config/opencode/plugin_data/makeflow/`:

- User configuration: `~/.config/opencode/plugin_data/makeflow/config.json`
- User SQLite scars registry: `~/.config/opencode/plugin_data/makeflow/scars_registry.db`
- User SQLite scar telemetry: `~/.config/opencode/plugin_data/makeflow/scar_telemetry.db`

Target 15 stack detection scans `opencode.json`, `opencode.jsonc`, `.opencode/opencode.json`, and `.opencode/opencode.jsonc` under `mcp.servers` (with clean fallback for legacy V1 entries).

See [Configuration and Custom Models](configuration.md) for the full schema and environment overrides.

## Subagents

Makeflow installs four OpenCode v2 subagents (`mode: subagent`) using V2 ordered `permissions:` rules:

- `archaeology-worker`: Read-only (`edit: deny`, `shell: deny`).
- `tdd-worker`: Read-write (`edit: allow`, `shell: allow`, preserving default `.env` read protection).
- `adversarial-critic`: Read-only Six-Pillar reviewer (`edit: deny`, `shell: allow`).
- `triage-worker`: Read-only CI and bot triager (`edit: deny`, `shell: allow`).

By default, routine roles run in `"supervisor"` mode and `adversarial-critic` runs in `"subagent"` mode.

## Uninstallation

Remove Makeflow from OpenCode while keeping your `opencode.json` settings, third-party MCP servers, custom agents, `config.json`, and `scars_registry.db` intact:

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

- **Verify plugin load in OpenCode v2**: Run `opencode plugin list` and confirm no `failed to load plugin` warning appears in `~/.local/share/opencode/log/opencode.log`.
- **MCP tools missing in OpenCode**: Check that `python3` is on your `PATH` and that `mcp.servers.makeflow.disabled` is `false` in `opencode.json`.
- **Custom Python virtual environment**: Pass `--python /path/to/python3` to `scripts/install_opencode.py install` or set `MAKEFLOW_PYTHON` in your shell environment.
- **Custom runtime checkout**: Set `MAKEFLOW_PLUGIN_ROOT=/path/to/makeflow-skill` to point `makeflow.js` at a local development clone.
- **Verify OpenCode support locally**: Run `make test-opencode` from a Makeflow checkout to execute Python unit tests and live Node.js OpenCode v2 plugin hook checks.

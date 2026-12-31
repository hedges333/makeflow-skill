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
| `~/.config/opencode/plugins/makeflow/` | Zero-dependency OpenCode v2 plugin package (`package.json`, `index.js`, `tui.js`, `rpc.js`) auto-discovered by server and TUI. |
| `~/.config/opencode/skills/makeflow/` | Native OpenCode skill (`SKILL.md`, reference manuals, and bundled scar database). |
| `~/.config/opencode/agents/{archaeology-worker,tdd-worker,adversarial-critic,triage-worker}.md` | Four OpenCode v2 subagent prompts (`mode: subagent`) with V2 `permissions:` rule lists. |
| `~/.config/opencode/plugin_data/makeflow/AGENTS.md` | OpenCode-adapted Makeflow rules without Antigravity artifact requirements. |
| `~/.config/opencode/opencode.json` | Non-destructive V2 merge adding `mcp.servers.makeflow` (`disabled: false`), `instructions`, and plural `permissions` shell ask rules. |

For project-local installs, replace `~/.config/opencode/` with `<repo>/.opencode/` and `~/.config/opencode/opencode.json` with `<repo>/opencode.json`.

See [`adapters/opencode/opencode.json`](../adapters/opencode/opencode.json) for a standalone OpenCode v2 configuration template.
If you copy that template manually, replace `/ABSOLUTE/PATH/TO` in `mcp.servers.makeflow.command` with your actual home directory path.

## Native Enforcement, Alerts, and Titles via `plugins/makeflow/`

The ESM plugin package [`adapters/opencode/plugins/makeflow/`](../adapters/opencode/plugins/makeflow/index.js) ships three zero-dependency modules (`index.js`, `tui.js`, and `rpc.js`) declared in `package.json`.
OpenCode v2 discovers the server part (`.`) and the TUI part (`./tui`) automatically from `plugins/makeflow/`.
The installer removes any legacy single-file `plugins/makeflow.js` automatically during upgrades.

### Server Plugin (`index.js`) and RPC (`rpc.js`)

The server plugin reads the workspace root from `ctx.location.directory` and delegates safety, alert, and title logic to Makeflow's Python modules:

1. **`ctx.tool.hook("execute.before")`**: Sends tool calls (`shell`, `read`, `edit`, `write`, `patch`, `question`, `subagent`, `makeflow_workflow_advance_target`) to `scripts/pre_tool_guard.py`. Passes `isSubagent: true` and `parentConversationId` on child subagent sessions so child activity never overwrites `supervisorConversationId`. Passes `delegateFlash: true` and `includeAlertMeta: true`. Emits a typed `MakeflowRpc` `"alert"` event when a `question` alert requests a terminal flash.
2. **`ctx.session.hook("prompt")`**: Identifies child sessions via `ctx.session.get({ sessionID })` (`parentID`). Records child prompts with `source: "SUBAGENT_PROMPT"` instead of `USER_EXPLICIT`. Resets the per-turn `continuationActive` guard for human prompts and flushes pending `session.text.ended` assistant prose.
3. **`ctx.event.subscribe(...)` (`Stop` hook wiring)**: Subscribes only to valid OpenCode v2 events (`session.text.ended`, `session.execution.succeeded`, `session.execution.failed`, `session.execution.interrupted`). Computes `fullyIdle` across active child sessions and running non-persistent background jobs before calling `scripts/stop_guard.py`. Plays configured pause-gate and Target 90 finish sounds. Emits a `MakeflowRpc` `"alert"` event when flash is enabled. Dispatches `ctx.session.synthetic` with a per-turn `continuationActive` guard on `decision: "continue"`.
4. **`ctx.session.hook("title")` and `ctx.session.update`**: Computes Makeflow's formatted title (`<dir>/: <ticket_id> <tag>`, or `<dir>/` after finish or cancel) via `scripts/terminal_title.py info --json`. Applies the title at session start and ticket transitions, supplies `event.result` during title generation, and leaves non-Makeflow workspaces untouched.
5. **`ctx.permission.hook("evaluate")`**: Runs `pre_tool_guard.py` in read-only mode on `event.action` and `event.resources` with child-session metadata preserved.
6. **`ctx.tool.hook("execute.after")`**: Records completed `question` responses, syncs session titles after state-changing tools, and tracks all background child subagents until completion (`SCAR-PROC-0095`).
7. **`ctx.session.hook("context")` and `ctx.session.hook("compaction")`**: Runs `scripts/session_start.py` and `scripts/pre_invocation.py` with `MAKEFLOW_DISABLE_TERMINAL_TITLE=1` and pushes `{ type: "text", text }` parts onto `event.system`.
8. **Cleanup callback**: Aborts the `ctx.event.subscribe` stream and disposes all hook and RPC registrations on unload.

### Per-Window TUI Plugin (`tui.js`)

Because OpenCode v2 runs one shared `opencode serve --service` daemon for all terminal windows, server-side `/proc` PTY lookup cannot target secondary TUI windows reliably.
The TUI plugin (`tui.js`) runs inside each OpenCode terminal window process and subscribes to `MakeflowRpc` `"alert"` events via `context.client.rpc(MakeflowRpc)`:

1. Verifies that the alerted `sessionID` belongs to that TUI window's active route, open tabs, or session root.
2. Emits a bounded, signal-safe three-pulse DEC reverse-video (`\x1b[?5h` / `\x1b[?5l`) flash directly to that window's controlling `/dev/tty` when `notifications.flashTerminal` is enabled.
3. Restores normal video (`\x1b[?5l`) in `finally` blocks and detaches `SIGTERM`, `SIGINT`, and RPC listeners on plugin unload.

### Coordinating `~/.config/opencode/cli.json`

Makeflow coordinates cleanly with OpenCode v2 TUI preferences in `~/.config/opencode/cli.json`:

- **`terminal.title`**: Keep `"terminal": { "title": true }` (OpenCode default). OpenCode renders Makeflow's session title directly to the owning terminal window without PTY conflicts.
- **`attention.sound`**: Makeflow plays its own configured pause-gate and Target 90 finish audio (`notifications.soundFile` and `notifications.finishSoundFile`). Set `"attention": { "sound": false }` in `~/.config/opencode/cli.json` if you want Makeflow audio alerts without duplicate OpenCode turn chimes.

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
- **Custom runtime checkout**: Set `MAKEFLOW_PLUGIN_ROOT=/path/to/makeflow-skill` to point `plugins/makeflow/index.js` at a local development clone.
- **Verify OpenCode support locally**: Run `make test-opencode` from a Makeflow checkout to execute Python unit tests and live Node.js OpenCode v2 plugin hook checks.

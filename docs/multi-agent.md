# Multi-Agent Setup and Enforcement

[Back to Documentation Index](index.md)

Each AI coding platform enforces Makeflow through its native plugin manifests, hooks, rules, and MCP server integration.

| Platform | Enforcement Mechanism | Setup Instructions |
| :--- | :--- | :--- |
| Google Antigravity | Lifecycle hooks ([`./hooks.json`](../hooks.json)), MCP server ([`./mcp_config.json`](../mcp_config.json)), and [`rules/AGENTS.md`](../rules/AGENTS.md) | Run `agy plugin install https://github.com/hedges333/makeflow-skill`. |
| Claude Code | Plugin manifest ([`.claude-plugin/plugin.json`](../.claude-plugin/plugin.json)), root [`CLAUDE.md`](../CLAUDE.md), and MCP server | Register MCP with `claude mcp add makeflow -- python3 /path/to/mcp/server.py`. |
| OpenAI Codex | Plugin manifest ([`.codex-plugin/plugin.json`](../.codex-plugin/plugin.json)), [`skills/makeflow/SKILL.md`](../skills/makeflow/SKILL.md), and MCP server | Install the plugin or register `python3 /path/to/mcp/server.py` as an MCP server. |
| Cursor | [`.cursorrules`](../.cursorrules), [`.cursor/rules/makeflow.mdc`](../.cursor/rules/makeflow.mdc), and MCP server | Enable the MCP server in Cursor Settings under Features and MCP. |
| GitHub Copilot | [`.github/copilot-instructions.md`](../.github/copilot-instructions.md) | Active automatically in VS Code and GitHub Copilot Chat when present in the repository. |
| ChatGPT | [`adapters/chatgpt/instructions.md`](../adapters/chatgpt/instructions.md) | Paste the prompt into Custom GPT instructions or project instructions. |
| OpenCode | ESM plugin package ([`adapters/opencode/plugins/makeflow/`](../adapters/opencode/plugins/makeflow/index.js)), [`adapters/opencode/AGENTS.md`](../adapters/opencode/AGENTS.md), subagents, and MCP server | Run `./install.sh --opencode` or `make install-opencode`. See [OpenCode Setup Guide](opencode.md). |

## Verification

Run `make test-compat` from a local clone to verify cross-agent adapter parity across all seven platforms.

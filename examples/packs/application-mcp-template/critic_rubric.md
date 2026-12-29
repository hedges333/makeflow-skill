# Target 40 Critic Rubric: Application and MCP Starter Template Pack

Apply this starter MIT rubric alongside Makeflow's Six Pillars Adversarial Review whenever this `application_mcp` pack is active.

## Application MCP Verification Checklist

1. **Project Checkpointing**: Confirm mutating MCP commands operate on a backup checkpoint or disposable project copy (`SCAR-TOOL-0026`).
2. **Headless-First Automation**: Confirm repeatable exports, builds, and validations run through headless CLI commands where interactive GUI feedback is unnecessary (`SCAR-TOOL-0027`).
3. **Bounded State Queries**: Confirm MCP inspection queries fetch counts, named targets, and property slices rather than dumping entire document or scene trees (`SCAR-TOOL-0028`).
4. **Visual Output Verification (`#383`)**: Confirm rendered viewports, exported images, or layout artifacts were inspected directly with `read_file` between incremental edits (`SCAR-TOOL-0029`).
5. **Version Freshness**: Confirm API calls match `watchlist.tested_versions` and update `applies_versions` / `superseded_in` on major tool releases.

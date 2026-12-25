# Tooling, HCI, and Documentation Scars

This reference manual documents developer tooling, interaction patterns, prompt gates, and documentation architecture scars (`SCAR-TOOL-*`, `SCAR-HCI-*`, and `SCAR-DOC-*`).

## Scars in this Category

| ID | Title | Scope |
| :--- | :--- | :--- |
| `SCAR-TOOL-0007` | Prefer Dart Over Python for Scratch Scripts | Temporary Scripts & Escaping |
| `SCAR-TOOL-0013` | Single State Writer Isolation | Subagent State File Concurrency |
| `SCAR-TOOL-0014` | Programmatic Tool Polling vs Subagent Scrape Loops | Remote Polling & Subagent Latency |
| `SCAR-TOOL-0015` | Anchored State Marker Detection vs Substring Matching | Workflow State Parsing |
| `SCAR-TOOL-0016` | Prohibit Arbitrary Output Limits and Require Volume Triage Interview | Information Triage & Output Limits |
| `SCAR-TOOL-0025` | Guard Multi-Agent Fan-Out Behind Mandatory Operator Confirmation | Multi-Agent Fan-Out & Token Quota |
| `SCAR-HCI-0008` | Multi-Choice Prompt Rule | User Interaction & Choice Gates |
| `SCAR-DOC-0016` | Documentation Tree (Progressive Disclosure) | Layered Architecture & Readability |

---

### SCAR-TOOL-0007: Prefer Installed Dart and Temporary Files for Scratch Scripts

- **Wound**: Inline shell scripts with nested quoting fail or corrupt strings, and Python scratch scripts fail on missing packages or virtual environment restrictions.
- **Trap**: Defaulting blindly to inline multiline Python commands with complex shell escapes instead of checking for installed Dart or using script files.
- **Permanent Reflex**: If Dart is installed and the language is not specified, prefer Dart over Python for scratch scripts. If Dart is not installed, use Python without attempting to install Dart. If shell commands require complex string escaping, write the script to a file in a temporary directory. Before writing the temporary script, call `workflow_query_scars` for the selected language (`dart` or `python`).
- **Socratic Probe**: Will long inline scripts run directly in a shell risk string escape defects or environment conflicts? Did you call `workflow_query_scars` for the selected temporary script language (`dart` or `python`) before writing the script?

### SCAR-TOOL-0013: Single State Writer Isolation

- **Wound**: Child subagents modify `.workflow/state/*.md` files concurrently with the orchestrator, corrupting state and causing race conditions.
- **Trap**: Allowing child subagents direct filesystem writes to workflow state cards instead of one atomic boundary.
- **Permanent Reflex**: Only the Depth-0 supervisor writes `.workflow/state/` files directly. Child subagents submit validated JSON reports via MCP `workflow_submit_report`. The server writes canonical `.json` and rendered `.md` files atomically while the supervisor halts (`SCAR-PROC-0095`).
- **Socratic Probe**: If child subagents edit state files directly, will concurrent writes corrupt workflow state? Do subagents submit reports through atomic MCP `workflow_submit_report` calls while the supervisor halts?

### SCAR-HCI-0008: Multi-Choice Prompt Rule

- **Wound**: Calling `ask_question` with empty `content` or at pause gates leaves users with terse choices and delayed summaries.
- **Trap**: Relying on stale pre-tool narration, `GENERIC` tool outputs, or post-answer summaries instead of describing options before the prompt.
- **Circuit Breaker**: If a decision has one action ($N = 1$), sits at a pause gate, or needs long draft review, never call `ask_question`. Print full details with `file://` links in plain chat and stop (`tool_calls: []`).
- **Permanent Reflex**: Reserve `ask_question` for structured multi-choice pickers ($N \ge 2$) outside pause gates. Print option explanations and `file://` links in `content` on the `PLANNER_RESPONSE` step calling `ask_question`. An uninterrupted prior finalized chat turn also satisfies context. Present complex trade-offs and long drafts in plain chat with `tool_calls: []`. Never defer explanations until after `ask_question` returns.
- **Socratic Probe**: Does this decision belong in plain chat (`tool_calls: []`) or a structured multi-choice picker? If calling `ask_question`, did you print option descriptions and `file://` links in `content` on that `PLANNER_RESPONSE` step?

### SCAR-DOC-0016: Documentation Tree (Progressive Disclosure)

- **Wound**: Deep implementation mechanics mixed into top-level user guides overwhelm readers and cause prompt token exhaustion.
- **Trap**: Treating all documentation as a single flat manual without progressive disclosure.
- **Permanent Reflex**: Organize documentation as a progressive disclosure tree: Root Overview and Index, Branch Workflow Guides, and Leaf API Reference Manuals.
- **Socratic Probe**: If you put deep internals into root guides, will readers suffer context overload? Can you use a progressive disclosure tree?

### SCAR-TOOL-0014: Programmatic Tool Polling vs Subagent Scrape Loops

- **Wound**: Polling pull request status checks and review bot comments by delegating to a read-only subagent triggered 29 sequential HTTP API round-trips via `read_url_content` and 89 seconds of model inference latency.
- **Trap**: Assuming subagents can poll remote endpoints efficiently without recognizing that read-only subagents lack shell tools and must scrape REST APIs across dozens of sequential model turns.
- **Permanent Reflex**: Keep mechanical polling loops inside programmatic native tools or scripts (`workflow_poll_ci`). Invoke subagents only for single-turn cognitive evaluation after pre-fetching data.
- **Socratic Probe**: If a read-only subagent polls an API across dozens of turns, will it waste context and add severe latency? Can you use native programmatic tools to poll status quickly, invoking subagents only for single-turn analysis?

### SCAR-TOOL-0015: Anchored State Marker Detection vs Substring Matching

- **Wound**: Coarse substring checks on workflow state files (`"Target 90" in txt` or `"finish" in txt.lower()`) falsely matched static milestone checklists in state card templates, suppressing review checks on feature branches.
- **Trap**: Assuming substring matching is sufficient to identify active workflow targets without recognizing that milestone templates contain all target names.
- **Permanent Reflex**: When parsing workflow state files, never use unanchored substring matching. Always use anchored regular expressions that match the active target line or active milestone marker (such as `re.search(r"(?im)^-\s*Active Target:\s*...", txt)`).
- **Socratic Probe**: If you test for target names with loose substring matching, will milestone checklists trigger false positive transitions? Are you using anchored regular expressions to match only the active target header?

### SCAR-TOOL-0016: Prohibit Arbitrary Output Limits and Require Volume Triage Interview

- **Wound**: An agent restricts an ad-hoc query or one-off script with an arbitrary truncation cap. The capped run cuts off task completeness early, omits vital records, and yields flawed conclusions.
- **Trap**: The agent assumes high output volume will exhaust context. It adds arbitrary limits instead of counting rows, paginating to completion, or consulting the user.
- **Circuit Breaker**: Never append arbitrary truncation caps to agent queries or one-off scripts processing full datasets. If high volume threatens context limits, halt tool execution immediately and interview the user. `PreToolUse` enforces shell limits via `lib/guards/output_limit_guard.py` (`guards.outputLimitMode`).
- **Permanent Reflex**: Never impose arbitrary `--limit` or truncation caps in agent queries or one-off scripts before assessing the full dataset. `PreToolUse` (`lib/guards/output_limit_guard.py`) blocks unapproved `--limit`, `-L`, piped `head`/`tail`, bounded `git log`, and inline SQL `LIMIT` queries. Per-page or per-batch limits in sequential paginated queries remain valid when loops run to full completion. Explicit fail-fast resource bounds in production application code do not violate `SCAR-TOOL-0016`. Always state exact `M of N` coverage if a justified limit applies, and never report a capped task as complete. If volume threatens context limits, report the risk first and interview the user for one of four paths:
  1. Revise the directive or filter criteria.
  2. Impose explicit user-approved limits.
  3. Count total rows first before reading detailed content.
  4. Proceed without limits.
- **Socratic Probe**: Did you impose an arbitrary `--limit` truncation cap on an agent query or one-off script instead of paginating to completion? If output volume might crowd context, did you stop to count rows and interview the user before restricting data?

### SCAR-TOOL-0025: Guard Multi-Agent Fan-Out Behind Mandatory Operator Confirmation

- **Wound**: An agent invoked `run_workflow` without plan approval and spawned dozens of parallel workers. This unapproved fan-out burned weekly token quota.
- **Trap**: The agent treats parallel fan-out tools as local helpers. It launches multi-agent workloads without disclosing cost or confirming operator intent.
- **Circuit Breaker**: Never invoke `run_workflow` or `swarm` without a completed, operator-approved `ask_question` confirmation in the current turn. `PreToolUse` enforces this gate via `lib/guards/fanout_guard.py`.
- **Permanent Reflex**: Disclose the fan-out tool, worker count, model tier, token impact, and single-session alternative in chat first. Call `ask_question` naming `run_workflow` or `swarm` with clear approve and decline options (`SCAR-HCI-0008`). Wait for operator approval before invoking `run_workflow` or `swarm`. If the operator declines, stay in the single session or use standard single-worker delegation. If transcript evidence is unavailable, `PreToolUse` fails closed to `force_ask`.
- **Socratic Probe**: Did you disclose the fan-out tool, worker count, model tier, token impact, and single-session alternative before calling `ask_question`? Did the operator approve this fan-out tool in the current turn?



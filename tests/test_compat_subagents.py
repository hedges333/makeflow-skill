#!/usr/bin/env python3
"""Cross-agent compatibility contracts for subagent tool mounting, halt airlock, and Target 15 exploration (GH-502)."""

import json
import os
import re
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.candidate import validate_socratic_probe  # noqa: E402
from tests.cross_agent_helpers import (  # noqa: E402
    CROSS_AGENT_ADAPTER_FILES,
    REPO_ROOT,
    _extract_markdown_h2_section,
    parse_frontmatter,
    repo_path,
)


def _check_subagent_frontmatter_content(rel_path, content, spec):
  """Validates a single subagent markdown content string against its tool spec."""
  errs = []
  for bad_flag in ("enable_write_tools", "enable_mcp_tools", "enable_subagent_tools"):
    if re.search(rf"^{bad_flag}:", content, re.MULTILINE):
      errs.append(f"{rel_path} must not contain top-level snake_case '{bad_flag}'")

  fm = parse_frontmatter(content)
  if "options" in fm or re.search(r"^options:", content, re.MULTILINE):
    errs.append(f"{rel_path} frontmatter must not contain obsolete 'options:' block")

  if fm.get("name") != spec["name"]:
    errs.append(f"{rel_path} frontmatter name must be '{spec['name']}', got '{fm.get('name')}'")
  if not fm.get("description"):
    errs.append(f"{rel_path} frontmatter missing non-empty 'description'")

  tools_list = fm.get("tools")
  if not isinstance(tools_list, list):
    errs.append(f"{rel_path} frontmatter missing 'tools:' list")
  else:
    for pro_t in spec["prohibited_tools"]:
      if pro_t in tools_list:
        errs.append(f"{rel_path} tools list must not contain prohibited tool '{pro_t}'")
    for req_t in spec["tools"]:
      if req_t not in tools_list:
        errs.append(f"{rel_path} tools list missing required tool '{req_t}'")
    if tools_list != spec["tools"]:
      errs.append(
          f"{rel_path} tools list must exactly match {spec['tools']}, got {tools_list}"
      )
  return errs


def validate_subagent_tool_mounting_permissions():
  """Validates subagent tools lists and exclusion of unresolvable MCP meta-tools (GH-83, GH-108)."""
  errors = []

  expected_perms = {
      "agents/tdd-worker.md": {
          "name": "tdd-worker",
          "tools": [
              "send_message",
              "read_file",
              "search_web",
              "schedule",
              "generate_image",
              "write_file",
              "edit_file",
              "run_command",
              "manage_task",
          ],
          "prohibited_tools": [
              "call_mcp_tool",
              "list_resources",
              "read_resource",
          ],
      },
      "agents/adversarial-critic.md": {
          "name": "adversarial-critic",
          "tools": [
              "send_message",
              "read_file",
              "search_web",
              "schedule",
              "generate_image",
              "run_command",
              "manage_task",
          ],
          "prohibited_tools": [
              "write_file",
              "edit_file",
              "call_mcp_tool",
              "list_resources",
              "read_resource",
          ],
      },
      "agents/triage-worker.md": {
          "name": "triage-worker",
          "tools": [
              "send_message",
              "read_file",
              "search_web",
              "schedule",
              "generate_image",
              "run_command",
              "manage_task",
          ],
          "prohibited_tools": [
              "write_file",
              "edit_file",
              "call_mcp_tool",
              "list_resources",
              "read_resource",
          ],
      },
      "agents/archaeology-worker.md": {
          "name": "archaeology-worker",
          "tools": [
              "send_message",
              "read_file",
              "search_web",
              "schedule",
              "generate_image",
              "manage_task",
          ],
          "prohibited_tools": [
              "write_file",
              "edit_file",
              "run_command",
              "call_mcp_tool",
              "list_resources",
              "read_resource",
          ],
      },
  }

  for rel_path, spec in expected_perms.items():
    full_path = repo_path(rel_path)
    if not os.path.exists(full_path):
      errors.append(f"Missing {rel_path}")
      continue
    with open(full_path, "r", encoding="utf-8") as f:
      content = f.read()
    errors.extend(_check_subagent_frontmatter_content(rel_path, content, spec))

  # In-memory negative falsification checks
  sample_spec = expected_perms["agents/archaeology-worker.md"]
  valid_tools_yaml = "\n".join(f"  - {t}" for t in sample_spec["tools"])
  for bad_mcp_tool in ("call_mcp_tool", "list_resources", "read_resource"):
    bad_content = (
        f"---\nname: archaeology-worker\ndescription: Desc.\ntools:\n"
        f"{valid_tools_yaml}\n  - {bad_mcp_tool}\n---\n# Body\n"
    )
    neg_errs = _check_subagent_frontmatter_content(
        "agents/archaeology-worker.md", bad_content, sample_spec
    )
    if not any(bad_mcp_tool in e for e in neg_errs):
      errors.append(
          f"Negative falsification failed to reject prohibited MCP tool '{bad_mcp_tool}'"
      )

  bad_options_content = (
      f"---\nname: archaeology-worker\ndescription: Desc.\noptions:\n"
      f"  EnableWriteTools: false\ntools:\n{valid_tools_yaml}\n---\n# Body\n"
  )
  if not any(
      "options:" in e
      for e in _check_subagent_frontmatter_content(
          "agents/archaeology-worker.md", bad_options_content, sample_spec
      )
  ):
    errors.append("Negative falsification failed to reject obsolete 'options:' block")

  omitted_tools_yaml = "\n".join(f"  - {t}" for t in sample_spec["tools"][1:])
  bad_omitted_content = (
      f"---\nname: archaeology-worker\ndescription: Desc.\ntools:\n"
      f"{omitted_tools_yaml}\n---\n# Body\n"
  )
  if not any(
      "send_message" in e
      for e in _check_subagent_frontmatter_content(
          "agents/archaeology-worker.md", bad_omitted_content, sample_spec
      )
  ):
    errors.append("Negative falsification failed to catch omitted required tool 'send_message'")

  # Verify scripts/workflow_gates.py, lib/gates/workflow_gates.py, and lib/gates/workflow_gates_cli.py do NOT contain subagent-def or _gate_subagent_def
  for gates_rel in (
      "scripts/workflow_gates.py",
      "lib/gates/workflow_gates.py",
      "lib/gates/workflow_gates_cli.py",
  ):
    gates_script = repo_path(gates_rel)
    if not os.path.exists(gates_script):
      errors.append(f"Missing {gates_rel}")
    else:
      with open(gates_script, "r", encoding="utf-8") as f:
        gates_text = f.read()
      for removed_sym in ("subagent-def", "_gate_subagent_def"):
        if removed_sym in gates_text:
          errors.append(f"{gates_rel} must not contain removed '{removed_sym}'")

  # Check reference manual 08_subagent_orchestration.md, rules/AGENTS.md, and scars/process.md
  for doc_rel in (
      "skills/makeflow/references/08_subagent_orchestration.md",
      "skills/makeflow/references/scars/process.md",
  ):
    doc_path = repo_path(doc_rel)
    if not os.path.exists(doc_path):
      errors.append(f"Missing {doc_rel}")
      continue
    with open(doc_path, "r", encoding="utf-8") as f:
      text = f.read()
    for req_term in (
        "tools:",
        "call_mcp_tool",
        "list_resources",
        "read_resource",
    ):
      if req_term.lower() not in text.lower():
        errors.append(f"{doc_rel} must document '{req_term}'")
    if "subagent-def" in text:
      errors.append(f"{doc_rel} must not reference removed 'subagent-def'")

  agents_doc_rel = "rules/AGENTS.md"
  agents_doc_path = repo_path(agents_doc_rel)
  if not os.path.exists(agents_doc_path):
    errors.append(f"Missing {agents_doc_rel}")
  else:
    with open(agents_doc_path, "r", encoding="utf-8") as f:
      agents_doc_text = f.read()
    for req_term in ("tools:", "08_subagent_orchestration.md"):
      if req_term.lower() not in agents_doc_text.lower():
        errors.append(f"{agents_doc_rel} must document '{req_term}'")
    if "subagent-def" in agents_doc_text:
      errors.append(f"{agents_doc_rel} must not reference removed 'subagent-def'")

  ref_08_path = repo_path("skills/makeflow/references/08_subagent_orchestration.md")
  if os.path.exists(ref_08_path):
    with open(ref_08_path, "r", encoding="utf-8") as f:
      ref_08_text = f.read()
    for role_term in (
        "tdd-worker",
        "adversarial-critic",
        "triage-worker",
        "archaeology-worker",
    ):
      if role_term not in ref_08_text:
        errors.append(
            f"skills/makeflow/references/08_subagent_orchestration.md must document '{role_term}'"
        )
    for removed_role in ("synthetic-scar-importer", "socratic-probe-writer"):
      if removed_role in ref_08_text:
        errors.append(
            f"skills/makeflow/references/08_subagent_orchestration.md must not document removed '{removed_role}'"
        )

  ref_04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
  ref_04_path = repo_path(ref_04_rel)
  if not os.path.exists(ref_04_path):
    errors.append(f"Missing {ref_04_rel}")
  else:
    with open(ref_04_path, "r", encoding="utf-8") as f:
      ref_04_text = f.read()
    for obs_flag in ("enable_write_tools", "enable_mcp_tools", "enable_subagent_tools"):
      if obs_flag in ref_04_text:
        errors.append(f"{ref_04_rel} must not contain obsolete '{obs_flag}'")

  return errors


EXPECTED_PRE_TOOL_MATCHER = (
    "invoke_subagent|read_file|write_file|edit_file|run_command|"
    "call_mcp_tool|manage_subagents|ask_question|schedule|run_workflow|swarm"
)


SCAR_PROC_95_AIRLOCK_FILES = (
    "hooks.json",
    "skills/makeflow/SKILL.md",
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/03_tdd_and_code_quality.md",
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "skills/makeflow/references/08_subagent_orchestration.md",
    "skills/makeflow/references/scars/process.md",
    "rules/AGENTS.md",
    *CROSS_AGENT_ADAPTER_FILES,
)


def check_scar_proc_95_subagent_halt_airlock(
    files_map: dict[str, str] | None = None,
) -> list[str]:
  """Validates GH-220 SCAR-PROC-0095 PreToolUse matcher and Immediate Supervisory Halt docs."""
  if files_map is None:
    files_map = {}
    for rel in SCAR_PROC_95_AIRLOCK_FILES:
      fpath = repo_path(rel)
      if os.path.isfile(fpath):
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  errs: list[str] = []
  for rel in SCAR_PROC_95_AIRLOCK_FILES:
    if rel not in files_map:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. ./hooks.json PreToolUse matcher
  try:
    hooks_data = json.loads(files_map["hooks.json"])
    pre_hooks = hooks_data.get("makeflow-guard", {}).get("PreToolUse", [])
    actual_matcher = pre_hooks[0].get("matcher", "") if pre_hooks else ""
    if actual_matcher != EXPECTED_PRE_TOOL_MATCHER:
      errs.append(
          f"hooks.json PreToolUse[0].matcher expected '{EXPECTED_PRE_TOOL_MATCHER}',"
          f" got '{actual_matcher}'"
      )
  except (json.JSONDecodeError, TypeError, AttributeError) as exc:
    errs.append(f"hooks.json invalid JSON structure: {exc}")

  # 2. skills/makeflow/SKILL.md across T15, T30, T40, and T70
  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  for hdr in (
      "### Target 15:",
      "### Target 30:",
      "### Target 40,",
      "### Target 70,",
  ):
    if hdr not in skill_text:
      errs.append(f"{skill_rel} missing section '{hdr}'")
      continue
    sec = re.split(r"\n###\s+|\n---\n", skill_text.split(hdr, 1)[1], maxsplit=1)[0]
    for tok in ("Immediate Supervisory Halt", "tool_calls: []", "SCAR-PROC-0095"):
      if tok not in sec:
        errs.append(f"{skill_rel} section '{hdr}' must document '{tok}'")
  t15_sec = (
      re.split(
          r"\n###\s+",
          skill_text.split("### Target 15:", 1)[1],
          maxsplit=1,
      )[0]
      if "### Target 15:" in skill_text
      else ""
  )
  if "Target 30" not in t15_sec or "reproduction" not in t15_sec.lower():
    errs.append(
        f"{skill_rel} Target 15 must defer live bug reproduction to Target 30"
    )
  if "without re-reading" not in t15_sec.lower():
    errs.append(
        f"{skill_rel} Target 15 must instruct writing 15_archaeology_receipt.md without re-reading scanned files"
    )

  # 3. Reference manuals 02, 03, 04, and 08
  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_text = files_map[r02_rel]
  for tok in (
      "Immediate Supervisory Halt",
      "tool_calls: []",
      "SCAR-PROC-0095",
      "tdd-worker",
      "Target 30",
      "15_archaeology_receipt.md",
  ):
    if tok not in r02_text:
      errs.append(f"{r02_rel} must document '{tok}'")
  if "without re-reading" not in r02_text.lower():
    errs.append(
        f"{r02_rel} must instruct synthesizing 15_archaeology_receipt.md without re-reading scanned files"
    )

  for ref_rel in (
      "skills/makeflow/references/03_tdd_and_code_quality.md",
      "skills/makeflow/references/04_six_pillars_adversarial_review.md",
  ):
    ref_text = files_map[ref_rel]
    for tok in ("Immediate Supervisory Halt", "tool_calls: []", "SCAR-PROC-0095"):
      if tok not in ref_text:
        errs.append(f"{ref_rel} must document '{tok}'")

  r08_rel = "skills/makeflow/references/08_subagent_orchestration.md"
  r08_text = files_map[r08_rel]
  for tok in (
      "Immediate Supervisory Halt",
      "tool_calls: []",
      "SCAR-PROC-0095",
      "./hooks.json",
      "scripts/pre_tool_guard.py",
      ".workflow/state/active_subagent.json",
      "archaeology-worker",
      "tdd-worker",
      "adversarial-critic",
      "triage-worker",
      "<SYSTEM_MESSAGE>",
      "USER_INPUT",
  ):
    if tok not in r08_text:
      errs.append(f"{r08_rel} must document '{tok}'")

  # 4. Tier 1 scar spoke process.md (in-place SCAR-PROC-0095 update)
  proc_rel = "skills/makeflow/references/scars/process.md"
  proc_text = files_map[proc_rel]
  if "### SCAR-PROC-0095" not in proc_text:
    errs.append(f"{proc_rel} missing '### SCAR-PROC-0095'")
  else:
    sec_95 = proc_text.split("### SCAR-PROC-0095", 1)[1].split("### SCAR-", 1)[0]
    for tok in (
        "Immediate Supervisory Halt",
        "tool_calls: []",
        "scripts/pre_tool_guard.py",
        ".workflow/state/active_subagent.json",
    ):
      if tok not in sec_95:
        errs.append(f"{proc_rel} SCAR-PROC-0095 must document '{tok}'")
    m_probe = re.search(r"(?m)^-\s+\*\*Socratic Probe\*\*:\s*(.+)$", sec_95)
    if not m_probe:
      errs.append(f"{proc_rel} SCAR-PROC-0095 missing Socratic Probe")
    else:
      errs.extend(
          validate_socratic_probe(m_probe.group(1).strip(), scar_id="SCAR-PROC-0095")
      )

  # 5. rules/AGENTS.md Section 1.13 (lean orientation pointer; hook mechanics graduated under GH-397)
  agents_rel = "rules/AGENTS.md"
  agents_text = files_map[agents_rel]
  sec_hdr = "### 1.13 Immediate Supervisory Halt During Subagent Execution (SCAR-PROC-0095)"
  if sec_hdr not in agents_text:
    errs.append(f"{agents_rel} missing '{sec_hdr}'")
  else:
    sec_1_13 = re.split(
        r"\n#{2,3}\s+", agents_text.split(sec_hdr, 1)[1], maxsplit=1
    )[0]
    for tok in (
        "Immediate Supervisory Halt",
        "tool_calls: []",
        "PreToolUse",
        "Target 15",
        "Target 30",
        "15_archaeology_receipt",
    ):
      if tok not in sec_1_13:
        errs.append(f"{agents_rel} Section 1.13 must document '{tok}'")

  # 6. Cross-agent adapters
  for adapter_rel in CROSS_AGENT_ADAPTER_FILES:
    adapter_text = files_map[adapter_rel]
    for tok in (
        "Immediate Supervisory Halt",
        "tool_calls: []",
        "SCAR-PROC-0095",
        "Target 15",
        "Target 30",
    ):
      if tok not in adapter_text:
        errs.append(f"{adapter_rel} must document '{tok}'")

  return errs


class TestScarProc95SubagentHaltAirlock(unittest.TestCase):
  """Regression and negative falsification tests for GH-220 SCAR-PROC-0095 airlock docs."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in SCAR_PROC_95_AIRLOCK_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_live_repo_scar_proc_95_airlock_invariants(self):
    self.assertEqual(check_scar_proc_95_subagent_halt_airlock(), [])

  def test_negative_falsification_scar_proc_95_airlock(self):
    base = self._load_base_files()
    self.assertEqual(check_scar_proc_95_subagent_halt_airlock(base), [])

    mut_hooks = dict(base)
    mut_hooks["hooks.json"] = json.dumps({
        "makeflow-guard": {
            "PreToolUse": [{"matcher": "run_command|call_mcp_tool|ask_question"}]
        }
    })
    self.assertTrue(
        any(
            "hooks.json" in e
            for e in check_scar_proc_95_subagent_halt_airlock(mut_hooks)
        )
    )

    for rel in (
        "skills/makeflow/SKILL.md",
        "skills/makeflow/references/02_archaeology_and_planning.md",
        "skills/makeflow/references/08_subagent_orchestration.md",
        "rules/AGENTS.md",
        *CROSS_AGENT_ADAPTER_FILES,
    ):
      mut = dict(base)
      mut[rel] = mut[rel].replace("Immediate Supervisory Halt", "Optional Pause")
      errs = check_scar_proc_95_subagent_halt_airlock(mut)
      self.assertTrue(
          any(rel in e for e in errs),
          f"Expected rejection when Immediate Supervisory Halt omitted from {rel}, got: {errs}",
      )


ARCHAEOLOGY_FILE_TREE_DISPATCH_FILES = (
    "agents/archaeology-worker.md",
    "adapters/opencode/agents/archaeology-worker.md",
    "docs/usage.md",
    "skills/makeflow/SKILL.md",
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/08_subagent_orchestration.md",
    "rules/AGENTS.md",
    *CROSS_AGENT_ADAPTER_FILES,
)


def check_archaeology_file_tree_dispatch_contract(
    repo_files: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-514 Target 15 on-demand file exploration invariants across agents, docs, and adapters."""
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if repo_files is not None:
    files_map = dict(repo_files)
  else:
    for rel in ARCHAEOLOGY_FILE_TREE_DISPATCH_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  for rel in ARCHAEOLOGY_FILE_TREE_DISPATCH_FILES:
    if rel not in files_map and f"Missing {rel}" not in errs:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. agents/archaeology-worker.md: read-only, on-demand workflow_repo_tree with countOnly/pathPrefix
  aw_rel = "agents/archaeology-worker.md"
  aw_text = files_map[aw_rel]
  if "run_command" in aw_text:
    errs.append(f"{aw_rel} must remain read-only without run_command")
  for tok in (
      "workflow_repo_tree",
      "countOnly",
      "pathPrefix",
      "git ls-files --cached --others --exclude-standard",
      "0 files",
  ):
    if tok not in aw_text:
      errs.append(f"{aw_rel} must document '{tok}'")
  if "probe" not in aw_text.lower() and "guess" not in aw_text.lower():
    errs.append(f"{aw_rel} must forbid blind path probing")

  # 1b. adapters/opencode/agents/archaeology-worker.md: read-only, on-demand workflow_repo_tree
  from tests.cross_agent_helpers import parse_opencode_permissions_frontmatter

  oc_aw_rel = "adapters/opencode/agents/archaeology-worker.md"
  oc_aw_text = files_map[oc_aw_rel]
  oc_aw_fm = oc_aw_text.split("---", 2)[1] if oc_aw_text.startswith("---\n") else oc_aw_text
  oc_aw_rules = parse_opencode_permissions_frontmatter(oc_aw_text)
  for expected_rule in (("edit", "*", "deny"), ("shell", "*", "deny")):
    if expected_rule not in oc_aw_rules:
      errs.append(f"{oc_aw_rel} must declare V2 read-only rule {expected_rule}")
  if "tools:" in oc_aw_fm:
    errs.append(f"{oc_aw_rel} must not use legacy V1 'tools:' frontmatter")
  for tok in (
      "workflow_repo_tree",
      "countOnly",
      "pathPrefix",
      "git ls-files --cached --others --exclude-standard",
  ):
    if tok not in oc_aw_text:
      errs.append(f"{oc_aw_rel} must document '{tok}'")
  if "probe" not in oc_aw_text.lower() and "guess" not in oc_aw_text.lower():
    errs.append(f"{oc_aw_rel} must forbid blind path probing")

  # 2. skills/makeflow/SKILL.md: Target 15 on-demand exploration without mandatory upfront repo-tree gate
  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  if len(skill_text.encode("utf-8")) > 24576:
    errs.append(f"{skill_rel} exceeds 24576-byte budget")
  if "### Target 15:" not in skill_text:
    errs.append(f"{skill_rel} missing '### Target 15:' section")
  else:
    t15_sec = re.split(
        r"\n###\s+|\n---\n",
        skill_text.split("### Target 15:", 1)[1],
        maxsplit=1,
    )[0]
    for tok in (
        "git ls-files --cached --others --exclude-standard",
        "repo-tree",
        "COUNT_ONLY",
        "PATH_PREFIX",
        "workflow_repo_tree",
        "countOnly",
        "pathPrefix",
        "archaeology-worker",
        "Immediate Supervisory Halt",
    ):
      if tok not in t15_sec:
        errs.append(f"{skill_rel} Target 15 must document '{tok}'")
    for forbidden in ("On exit `2` (`SCAR-TOOL-0016`)", "REPO_TREE_VOLUME_TRIAGE_REQUIRED"):
      if forbidden in t15_sec:
        errs.append(f"{skill_rel} Target 15 must not require '{forbidden}'")

  # 3. skills/makeflow/references/02_archaeology_and_planning.md Section 1
  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_sec1 = _extract_markdown_h2_section(files_map[r02_rel], "## 1. Target 15")
  for tok in (
      "git ls-files --cached --others --exclude-standard",
      "repo-tree",
      "COUNT_ONLY",
      "PATH_PREFIX",
      "workflow_repo_tree",
      "countOnly",
      "pathPrefix",
      "0 files",
      "invoke_subagent",
  ):
    if tok not in r02_sec1:
      errs.append(f"{r02_rel} Section 1 must document '{tok}'")
  for forbidden in ("REPO_TREE_VOLUME_TRIAGE_REQUIRED", "--no-limit", "--threshold"):
    if forbidden in r02_sec1:
      errs.append(f"{r02_rel} Section 1 must not reference removed '{forbidden}'")

  # 4. skills/makeflow/references/08_subagent_orchestration.md Section 5
  r08_rel = "skills/makeflow/references/08_subagent_orchestration.md"
  r08_sec5 = _extract_markdown_h2_section(
      files_map[r08_rel], "## 5. Socratic Subagent Delegation Protocol"
  )
  for tok in (
      "workflow_repo_tree",
      "countOnly",
      "pathPrefix",
      "git ls-files --cached --others --exclude-standard",
      "0 files",
  ):
    if tok not in r08_sec5:
      errs.append(f"{r08_rel} Section 5 must document '{tok}'")
  if "exits `2` (`SCAR-TOOL-0016`)" in r08_sec5:
    errs.append(f"{r08_rel} Section 5 must not require upfront repo-tree exit-2 triage")

  # 5. rules/AGENTS.md Section 1.13
  agents_rel = "rules/AGENTS.md"
  sec_hdr = "### 1.13 Immediate Supervisory Halt During Subagent Execution (SCAR-PROC-0095)"
  agents_text = files_map[agents_rel]
  if sec_hdr not in agents_text:
    errs.append(f"{agents_rel} missing '{sec_hdr}'")
  else:
    sec_1_13 = re.split(
        r"\n#{2,3}\s+", agents_text.split(sec_hdr, 1)[1], maxsplit=1
    )[0]
    for tok in (
        "git ls-files --cached --others --exclude-standard",
        "repo-tree",
        "COUNT_ONLY",
        "PATH_PREFIX",
        "workflow_repo_tree",
        "countOnly",
        "pathPrefix",
        "archaeology-worker",
    ):
      if tok not in sec_1_13:
        errs.append(f"{agents_rel} Section 1.13 must document '{tok}'")
    if "SCAR-TOOL-0016" in sec_1_13:
      errs.append(f"{agents_rel} Section 1.13 must not tie repo-tree to SCAR-TOOL-0016 exit-2 triage")

  # 6. Cross-agent adapters
  for adapter_rel in CROSS_AGENT_ADAPTER_FILES:
    ad_text = files_map[adapter_rel]
    if "git ls-files --cached --others --exclude-standard" not in ad_text:
      errs.append(
          f"{adapter_rel} must reference 'git ls-files --cached --others --exclude-standard'"
      )
    for tok in ("workflow_repo_tree", "countOnly", "pathPrefix", "SCAR-TOOL-0016"):
      if tok not in ad_text:
        errs.append(f"{adapter_rel} must reference '{tok}'")

  # 7. docs/usage.md Target 15 bullet
  usage_rel = "docs/usage.md"
  usage_text = files_map[usage_rel]
  if "Captures the Git file tree index" in usage_text:
    errs.append(f"{usage_rel} must not describe Target 15 as mandatory upfront 'Captures the Git file tree index'")
  usage_t15_lines = [ln for ln in usage_text.splitlines() if "Target 15 (`archaeology-verified`)" in ln]
  if not usage_t15_lines:
    errs.append(f"{usage_rel} missing Target 15 (`archaeology-verified`) bullet")
  else:
    usage_t15 = "\n".join(usage_t15_lines)
    for tok in ("git ls-files", "workflow_repo_tree"):
      if tok not in usage_t15:
        errs.append(f"{usage_rel} Target 15 bullet must reference '{tok}'")

  return errs


class TestArchaeologyFileTreeDispatch(unittest.TestCase):
  """Regression and negative falsification tests for GH-514 Target 15 on-demand file exploration."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in ARCHAEOLOGY_FILE_TREE_DISPATCH_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_live_repo_archaeology_file_tree_dispatch_contract(self) -> None:
    self.assertEqual(check_archaeology_file_tree_dispatch_contract(), [])

  def test_negative_falsification_archaeology_file_tree_dispatch(self) -> None:
    base = self._load_base_files()
    self.assertEqual(check_archaeology_file_tree_dispatch_contract(base), [])

    mutations = (
        ("agents/archaeology-worker.md", "workflow_repo_tree", "REMOVED"),
        ("agents/archaeology-worker.md", "countOnly", "REMOVED"),
        ("adapters/opencode/agents/archaeology-worker.md", "pathPrefix", "REMOVED"),
        ("docs/usage.md", "workflow_repo_tree", "REMOVED"),
        ("skills/makeflow/SKILL.md", "countOnly", "REMOVED"),
        ("skills/makeflow/references/02_archaeology_and_planning.md", "0 files", "REMOVED"),
        ("skills/makeflow/references/08_subagent_orchestration.md", "workflow_repo_tree", "REMOVED"),
        ("rules/AGENTS.md", "PATH_PREFIX", "REMOVED"),
        *((ad, "countOnly", "REMOVED") for ad in CROSS_AGENT_ADAPTER_FILES),
    )
    for rel, token, repl in mutations:
      with self.subTest(kind="omit", rel=rel, token=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        self.assertNotEqual(mut[rel], base[rel], f"Mutation did not change {rel}")
        errs = check_archaeology_file_tree_dispatch_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' omitted from {rel}, got: {errs}",
        )

    forbidden_injections = (
        (
            "skills/makeflow/SKILL.md",
            "### Target 15:",
            "### Target 15:\nREPO_TREE_VOLUME_TRIAGE_REQUIRED",
        ),
        (
            "skills/makeflow/references/02_archaeology_and_planning.md",
            "## 1. Target 15: Codebase Archaeology",
            "## 1. Target 15: Codebase Archaeology\n--no-limit",
        ),
        (
            "skills/makeflow/references/02_archaeology_and_planning.md",
            "## 1. Target 15: Codebase Archaeology",
            "## 1. Target 15: Codebase Archaeology\n--threshold",
        ),
        (
            "skills/makeflow/references/08_subagent_orchestration.md",
            "## 5. Socratic Subagent Delegation Protocol",
            "## 5. Socratic Subagent Delegation Protocol\nexits `2` (`SCAR-TOOL-0016`)",
        ),
        (
            "rules/AGENTS.md",
            "### 1.13 Immediate Supervisory Halt During Subagent Execution (SCAR-PROC-0095)",
            "### 1.13 Immediate Supervisory Halt During Subagent Execution (SCAR-PROC-0095)\nSCAR-TOOL-0016",
        ),
        (
            "docs/usage.md",
            "**Target 15 (`archaeology-verified`)**:",
            "**Target 15 (`archaeology-verified`)**: Captures the Git file tree index.",
        ),
    )
    for rel, anchor, injected in forbidden_injections:
      with self.subTest(kind="inject", rel=rel, anchor=anchor):
        mut = dict(base)
        mut[rel] = mut[rel].replace(anchor, injected, 1)
        self.assertNotEqual(mut[rel], base[rel], f"Injection did not change {rel}")
        errs = check_archaeology_file_tree_dispatch_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when forbidden token injected into {rel}, got: {errs}",
        )

  def test_bundled_scar_proc_0023_uses_on_demand_workflow_repo_tree(self) -> None:
    """Bundled SCAR-PROC-0023 directs read-only archaeology-worker to on-demand workflow_repo_tree (GH-514)."""
    import contextlib
    import sqlite3

    db_path = repo_path("skills", "makeflow", "data", "scars_registry.db")
    with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
      row = conn.execute(
          "SELECT reflex, socratic_probe, override, vetted, active FROM scars WHERE id = ?",
          ("SCAR-PROC-0023",),
      ).fetchone()
    self.assertIsNotNone(row, "SCAR-PROC-0023 missing from bundled scars_registry.db")
    reflex, socratic_probe, override, vetted, active = row
    self.assertEqual((override, vetted, active), (1, 1, 1))
    for tok in ("workflow_repo_tree", "countOnly", "pathPrefix"):
      self.assertIn(tok, reflex)
    self.assertNotIn("Pre-capture required shell outputs such as `repo-tree`", reflex)
    self.assertIn("workflow_repo_tree", socratic_probe)


class TestSubagentContracts(unittest.TestCase):
  """Unittest wrapper for predetermined subagent tool mounting permissions (GH-83)."""

  def test_subagent_tool_mounting_permissions(self) -> None:
    """Verifies predetermined subagent tool mounting frontmatter invariants (GH-83)."""
    errors = validate_subagent_tool_mounting_permissions()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_archaeology_repo_grep_and_phase_scoped_manual_parity(self) -> None:
    """Verifies GH-610 workflow_repo_grep, grep-first reads, phase-scoped manuals, and subagent isolation."""
    def _read_rel(rel: str) -> str:
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        return fh.read()

    aw = _read_rel("agents/archaeology-worker.md")
    self.assertNotIn("run_command", aw)
    for tok in ("workflow_repo_grep", "countOnly", "filesOnly", "400", "StartLine", "EndLine"):
      self.assertIn(tok, aw, f"agents/archaeology-worker.md missing '{tok}'")
    self.assertIn("03_tdd_and_code_quality.md", aw)
    self.assertIn("04_six_pillars_adversarial_review.md", aw)

    from tests.cross_agent_helpers import parse_opencode_permissions_frontmatter

    oc_aw = _read_rel("adapters/opencode/agents/archaeology-worker.md")
    oc_aw_fm = oc_aw.split("---", 2)[1]
    oc_aw_rules = parse_opencode_permissions_frontmatter(oc_aw)
    self.assertIn(("edit", "*", "deny"), oc_aw_rules)
    self.assertIn(("shell", "*", "deny"), oc_aw_rules)
    self.assertNotIn("tools:", oc_aw_fm)
    for tok in ("workflow_repo_grep", "400"):
      self.assertIn(tok, oc_aw, f"adapters/opencode/agents/archaeology-worker.md missing '{tok}'")

    r02 = _read_rel("skills/makeflow/references/02_archaeology_and_planning.md")
    for tok in (
        "workflow_repo_grep",
        "git grep -n",
        "400",
        "StartLine",
        "EndLine",
        "03_tdd_and_code_quality.md",
        "04_six_pillars_adversarial_review.md",
        "subagent",
    ):
      self.assertIn(tok, r02, f"02_archaeology_and_planning.md missing '{tok}'")

    r08 = _read_rel("skills/makeflow/references/08_subagent_orchestration.md")
    self.assertIn("workflow_repo_grep", r08)

    r13 = _read_rel("skills/makeflow/references/13_configuration_and_user_preferences.md")
    self.assertIn("archaeology-worker", r13)
    self.assertIn("cross-cutting", r13.lower())

    skill_md = _read_rel("skills/makeflow/SKILL.md")
    self.assertIn("workflow_repo_grep", skill_md)
    self.assertLessEqual(len(skill_md.encode("utf-8")), 24576)

    agents_md = _read_rel("rules/AGENTS.md")
    self.assertIn("workflow_repo_grep", agents_md)
    self.assertLessEqual(len(agents_md.encode("utf-8")), 24000)

    arch_md = _read_rel("docs/architecture.md")
    self.assertIn("11 deterministic tools", arch_md)
    self.assertIn("workflow_repo_grep", arch_md)

    usage_md = _read_rel("docs/usage.md")
    self.assertIn("workflow_repo_grep", usage_md)

    cfg_md = _read_rel("docs/configuration.md")
    self.assertIn("cross-cutting", cfg_md.lower())


if __name__ == "__main__":
  unittest.main()

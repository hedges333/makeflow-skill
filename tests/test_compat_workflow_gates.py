#!/usr/bin/env python3
"""Cross-agent compatibility contracts for workflow pause gates, plan lifecycle, BDD, and HCI (GH-502)."""

import os
import re
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.candidate import ScarCandidateValidator, split_into_sentences, validate_socratic_probe  # noqa: E402
from tests.cross_agent_helpers import (  # noqa: E402
    CROSS_AGENT_ADAPTER_FILES,
    REPO_ROOT,
    _check_lines_procedural_word_limit,
    _check_prose_punctuation,
    _check_section_simple_english,
    _extract_markdown_h2_section,
    _extract_markdown_h3_section,
    _extract_scar_block,
    check_scar_catalog_routing,
    repo_path,
)


def validate_human_declaration_authority_and_pause_gates():
  """Validates human declaration authority and pause gates (TEST-SCAR-PROC-0102).

  Verifies:
  1. All 6 human pause gates (Target 20, Target 42, Target 45, Target 50,
     Target 60, Target 75) are present in rules/AGENTS.md,
     skills/makeflow/SKILL.md, and all CROSS_AGENT_ADAPTER_FILES.
  2. Agent self-declaration / self-approval is explicitly prohibited in each
     rule and adapter file under SCAR-PROC-0102.
  3. SCAR-PROC-0102 is indexed in the catalog and process spoke files.
  """
  errors = []
  target_files = (
      "rules/AGENTS.md",
      "skills/makeflow/SKILL.md",
      *CROSS_AGENT_ADAPTER_FILES,
  )
  required_gates = [
      "Target 20",
      "Target 42",
      "Target 45",
      "Target 50",
      "Target 60",
      "Target 75",
  ]

  for fpath in target_files:
    full_fpath = repo_path(fpath)
    if not os.path.exists(full_fpath):
      errors.append(f"Missing {fpath}")
      continue
    with open(full_fpath, "r", encoding="utf-8") as f:
      content = f.read()

    # Check pause gates
    for gate in required_gates:
      if gate not in content:
        errors.append(f"{fpath} missing required pause gate '{gate}'")

    # Check SCAR-PROC-0102 citation
    if "SCAR-PROC-0102" not in content:
      errors.append(f"{fpath} must reference SCAR-PROC-0102")

    # Check explicit prohibition of self-approval / self-declaration
    content_lower = content.lower()
    has_prohibition = any(
        term in content_lower
        for term in (
            "self-approval",
            "self-declaration",
            "declare or approve gates themselves",
            "declare or approve gates yourself",
            "approve their own",
            "approve its own",
        )
    )
    if not has_prohibition:
      errors.append(
          f"{fpath} must explicitly prohibit agent self-approval / self-declaration"
      )

  # Check reference catalog and category spoke
  catalog_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  catalog_path = repo_path(catalog_rel)
  if not os.path.exists(catalog_path):
    errors.append(f"Missing {catalog_rel}")
  else:
    with open(catalog_path, "r", encoding="utf-8") as f:
      catalog_text = f.read()
    if "SCAR-PROC-0102" not in catalog_text:
      errors.append(f"{catalog_rel} must document SCAR-PROC-0102")
    if not check_scar_catalog_routing(catalog_text, "SCAR-PROC-0102", "process.md"):
      errors.append(f"{catalog_rel} must route SCAR-PROC-0102 to scars/process.md")
    if "Human Declaration Authority" not in catalog_text:
      errors.append(f"{catalog_rel} must index SCAR-PROC-0102 Human Declaration Authority")

  process_spoke_rel = "skills/makeflow/references/scars/process.md"
  process_spoke = repo_path(process_spoke_rel)
  if not os.path.exists(process_spoke):
    errors.append(f"Missing {process_spoke_rel}")
  else:
    with open(process_spoke, "r", encoding="utf-8") as f:
      proc_text = f.read()
    if "SCAR-PROC-0102" not in proc_text:
      errors.append(f"{process_spoke_rel} must document SCAR-PROC-0102")
    if "Human Declaration Authority" not in proc_text:
      errors.append(f"{process_spoke_rel} must document SCAR-PROC-0102 Human Declaration Authority")
    for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
      if f"**{field}**:" not in proc_text:
        errors.append(f"{process_spoke_rel} SCAR-PROC-0102 missing '**{field}**:'")

  return errors


def validate_plan_artifact_lifecycle_and_demotion():
  """Validates plan artifact lifecycle and demotion invariants (TEST-SCAR-PROC-0103).

  Verifies:
  1. rules/AGENTS.md references SCAR-PROC-0103.
  2. rules/AGENTS.md specifies single fixed <brain>/plan.md mirroring.
  3. rules/AGENTS.md specifies artifact demotion with UserFacing: false and RequestFeedback: false.
  4. rules/AGENTS.md explicitly prohibits shell rm commands for artifact deletion.
  5. rules/AGENTS.md specifies built-in write_file tool demotion.
  6. rules/AGENTS.md guards against duplicate execution using approvals.json.
  7. rules/AGENTS.md specifies Overwrite: true and writing an approved tombstone body inside <brain>/plan.md.
  8. skills/makeflow/references/09_synthetic_scars_catalog.md indexes SCAR-PROC-0103 pointing to scars/process.md.
  9. skills/makeflow/references/scars/process.md documents SCAR-PROC-0103 with complete Four-Part Anatomy
     (**Wound**:, **Trap**:, **Permanent Reflex**:, **Socratic Probe**:) and key invariants.
  10. skills/makeflow/SKILL.md preserves platform neutrality by not containing <brain> references.
  """
  errors = []

  # 1. Antigravity rules (rules/AGENTS.md)
  agents_rel = "rules/AGENTS.md"
  agents_md = repo_path(agents_rel)
  if not os.path.exists(agents_md):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_md, "r", encoding="utf-8") as f:
      agents_text = f.read()

    if "SCAR-PROC-0103" not in agents_text:
      errors.append(f"{agents_rel} must reference SCAR-PROC-0103")
    if "<brain>/plan.md" not in agents_text:
      errors.append(f"{agents_rel} must specify single fixed '<brain>/plan.md' mirroring")
    if "UserFacing: false" not in agents_text or "RequestFeedback: false" not in agents_text:
      errors.append(f"{agents_rel} must specify artifact demotion with UserFacing: false and RequestFeedback: false")
    if "shell `rm`" not in agents_text and "shell rm" not in agents_text:
      errors.append(f"{agents_rel} must explicitly prohibit shell rm commands for artifact deletion")
    if "write_file" not in agents_text or "built-in" not in agents_text:
      errors.append(f"{agents_rel} must specify built-in write_file tool demotion")
    if "approvals.json" not in agents_text:
      errors.append(f"{agents_rel} must guard against duplicate execution using approvals.json")
    if "Overwrite: true" not in agents_text:
      errors.append(f"{agents_rel} must specify 'Overwrite: true' for plan artifact operations")
    if "tombstone" not in agents_text.lower():
      errors.append(f"{agents_rel} must specify writing an approved tombstone body inside <brain>/plan.md")

  # 2. Synthetic Scars Catalog Index
  catalog_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  catalog_path = repo_path(catalog_rel)
  if not os.path.exists(catalog_path):
    errors.append(f"Missing {catalog_rel}")
  else:
    with open(catalog_path, "r", encoding="utf-8") as f:
      catalog_text = f.read()
    if "SCAR-PROC-0103" not in catalog_text:
      errors.append(f"{catalog_rel} must index SCAR-PROC-0103")
    if not check_scar_catalog_routing(catalog_text, "SCAR-PROC-0103", "process.md"):
      errors.append(f"{catalog_rel} must route SCAR-PROC-0103 to scars/process.md")

  # 3. Process Spoke Four-Part Anatomy & Key Invariants
  process_spoke_rel = "skills/makeflow/references/scars/process.md"
  process_spoke = repo_path(process_spoke_rel)
  if not os.path.exists(process_spoke):
    errors.append(f"Missing {process_spoke_rel}")
  else:
    with open(process_spoke, "r", encoding="utf-8") as f:
      proc_text = f.read()

    if "SCAR-PROC-0103" not in proc_text:
      errors.append(f"{process_spoke_rel} must document SCAR-PROC-0103")
    else:
      scar_section = proc_text.split("### SCAR-PROC-0103")[1].split("### SCAR-")[0] if "### SCAR-PROC-0103" in proc_text else ""
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        if f"**{field}**:" not in scar_section:
          errors.append(f"{process_spoke_rel} SCAR-PROC-0103 missing '**{field}**:'")
      for invariant in ("<brain>/plan.md", "write_file", "UserFacing: false", "RequestFeedback: false", "approvals.json"):
        if invariant not in scar_section:
          errors.append(f"{process_spoke_rel} SCAR-PROC-0103 missing invariant '{invariant}'")
      if "shell `rm`" not in scar_section and "shell rm" not in scar_section:
        errors.append(f"{process_spoke_rel} SCAR-PROC-0103 missing shell rm invariant")

  # 4. Platform Neutrality in SKILL.md
  skill_rel = "skills/makeflow/SKILL.md"
  skill_md = repo_path(skill_rel)
  if not os.path.exists(skill_md):
    errors.append(f"Missing {skill_rel}")
  else:
    with open(skill_md, "r", encoding="utf-8") as f:
      skill_text = f.read()
    if "<brain>" in skill_text or "<brain/" in skill_text:
      errors.append(f"{skill_rel} must preserve platform neutrality by not containing '<brain>' references")

  return errors


def validate_comment_thread_ingestion_scar_proc_107():
  """Validates full discussion and comment thread ingestion at intake (GH-78, SCAR-PROC-0107).

  Verifies:
  1. skills/makeflow/references/scars/process.md documents SCAR-PROC-0107 with
     all Four-Part Anatomy sections non-empty (**Wound**, **Trap**, **Permanent Reflex**, **Socratic Probe**).
  2. skills/makeflow/references/09_synthetic_scars_catalog.md routes SCAR-PROC-0107 to scars/process.md.
  3. rules/AGENTS.md references SCAR-PROC-0107 and mandates '--comments'.
  """
  errors = []

  # 1. skills/makeflow/references/scars/process.md
  proc_rel = "skills/makeflow/references/scars/process.md"
  proc_path = repo_path(proc_rel)
  if not os.path.exists(proc_path):
    errors.append(f"Missing {proc_rel}")
  else:
    with open(proc_path, "r", encoding="utf-8") as f:
      proc_text = f.read()
    if "### SCAR-PROC-0107" not in proc_text:
      errors.append(f"{proc_rel} must document SCAR-PROC-0107")
    else:
      scar_section = (
          proc_text.split("### SCAR-PROC-0107")[1].split("### SCAR-")[0]
          if "### SCAR-PROC-0107" in proc_text
          else ""
      )
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        field_match = re.search(
            rf"\*\*{re.escape(field)}\*\*:\s*([^\n]+)", scar_section
        )
        if not field_match or not field_match.group(1).strip():
          errors.append(f"{proc_rel} SCAR-PROC-0107 missing non-empty '**{field}**:'")
      for invariant in ("--comments", "intake", "thread"):
        if invariant.lower() not in scar_section.lower():
          errors.append(f"{proc_rel} SCAR-PROC-0107 missing invariant '{invariant}'")

  # 2. skills/makeflow/references/09_synthetic_scars_catalog.md
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_path = repo_path(cat_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  else:
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    if "SCAR-PROC-0107" not in cat_text:
      errors.append(f"{cat_rel} must index SCAR-PROC-0107")
    if not check_scar_catalog_routing(cat_text, "SCAR-PROC-0107", "process.md"):
      errors.append(f"{cat_rel} must route SCAR-PROC-0107 to scars/process.md")

  # 3. rules/AGENTS.md
  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if not os.path.exists(agents_path):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_text = f.read()
    if "SCAR-PROC-0107" not in agents_text:
      errors.append(f"{agents_rel} must reference SCAR-PROC-0107")
    if "--comments" not in agents_text:
      errors.append(f"{agents_rel} must reference '--comments'")

  return errors


def check_scar_tool_16_spoke(spoke_text):
  """Checks that scars/tooling_and_hci.md documents SCAR-TOOL-0016 with 5 required anatomy elements and permanent reflex invariants."""
  errors = []
  if "### SCAR-TOOL-0016" not in spoke_text:
    errors.append("skills/makeflow/references/scars/tooling_and_hci.md missing '### SCAR-TOOL-0016'")
    return errors

  sec_match = re.search(
      r"(?m)^###\s+SCAR-TOOL-0016\b.*?(?=^###\s+SCAR-|\Z)", spoke_text, re.DOTALL
  )
  if not sec_match:
    errors.append(
        "skills/makeflow/references/scars/tooling_and_hci.md could not isolate"
        " SCAR-TOOL-0016 section"
    )
    return errors
  sec = sec_match.group(0)

  required_fields = (
      "Wound",
      "Trap",
      "Circuit Breaker",
      "Permanent Reflex",
      "Socratic Probe",
  )
  for field in required_fields:
    field_match = re.search(rf"\*\*{re.escape(field)}\*\*:\s*([^\n]+)", sec)
    if not field_match or not field_match.group(1).strip():
      errors.append(
          "skills/makeflow/references/scars/tooling_and_hci.md SCAR-TOOL-0016"
          f" missing non-empty '**{field}:**'"
      )

  reflex_match = re.search(
      r"\*\*Permanent Reflex\*\*:\s*(.*?)(?=\n\s*-\s*\*\*|\Z)", sec, re.DOTALL
  )
  reflex_text = reflex_match.group(1) if reflex_match else ""
  reflex_lower = reflex_text.lower()

  if "--limit" not in reflex_text:
    errors.append("SCAR-TOOL-0016 Permanent Reflex must document '--limit'")
  if "context" not in reflex_lower:
    errors.append("SCAR-TOOL-0016 Permanent Reflex must document context crowding or limits")
  if "volume" not in reflex_lower:
    errors.append("SCAR-TOOL-0016 Permanent Reflex must document volume risk")
  if "interview" not in reflex_lower:
    errors.append("SCAR-TOOL-0016 Permanent Reflex must require user interview")

  # 4 canonical paths
  if "revise" not in reflex_lower:
    errors.append(
        "SCAR-TOOL-0016 Permanent Reflex must document path: revise directive or"
        " filter criteria"
    )
  if "user-approved" not in reflex_lower and "user approved" not in reflex_lower:
    errors.append(
        "SCAR-TOOL-0016 Permanent Reflex must document path: explicit user-approved"
        " limits"
    )
  if "count" not in reflex_lower or "row" not in reflex_lower:
    errors.append(
        "SCAR-TOOL-0016 Permanent Reflex must document path: count total rows first"
    )
  if "proceed without limits" not in reflex_lower:
    errors.append(
        "SCAR-TOOL-0016 Permanent Reflex must document path: proceed without limits"
    )

  return errors


def check_scar_tool_16_catalog(catalog_text):
  """Checks that 09_synthetic_scars_catalog.md routes SCAR-TOOL-0016 strictly to scars/tooling_and_hci.md."""
  errors = []
  if "SCAR-TOOL-0016" not in catalog_text:
    errors.append(
        "skills/makeflow/references/09_synthetic_scars_catalog.md missing"
        " SCAR-TOOL-0016"
    )
    return errors
  if not check_scar_catalog_routing(
      catalog_text, "SCAR-TOOL-0016", "tooling_and_hci.md"
  ):
    errors.append(
        "skills/makeflow/references/09_synthetic_scars_catalog.md Master"
        " Routing Table must strictly route SCAR-TOOL-0016 to"
        " scars/tooling_and_hci.md"
    )
  if (
      "Prohibit Arbitrary Output Limits and Require Volume Triage Interview"
      not in catalog_text
  ):
    errors.append(
        "skills/makeflow/references/09_synthetic_scars_catalog.md missing title"
        " for SCAR-TOOL-0016"
    )
  return errors


def check_agents_rule_1_11_volume_triage(agents_text):
  """Checks that rules/AGENTS.md defines Rule 1.11 for SCAR-TOOL-0016 volume triage interview."""
  errors = []
  sec_match = re.search(
      r"(?m)^###\s+1\.11\b.*?(?=^##\s+2\b|\Z)", agents_text, re.DOTALL
  )
  if not sec_match:
    errors.append("rules/AGENTS.md missing Section 1.11")
    return errors
  sec = sec_match.group(0)
  sec_lower = sec.lower()

  if "scar-tool-0016" not in sec_lower:
    errors.append("rules/AGENTS.md Section 1.11 must reference SCAR-TOOL-0016")
  if "--limit" not in sec:
    errors.append("rules/AGENTS.md Section 1.11 must prohibit '--limit'")
  if "head -n" not in sec and "truncation" not in sec_lower:
    errors.append(
        "rules/AGENTS.md Section 1.11 must prohibit truncation / 'head -n'"
    )
  if "halt" not in sec_lower or "context" not in sec_lower:
    errors.append(
        "rules/AGENTS.md Section 1.11 must mandate immediate halt when volume"
        " threatens context"
    )
  if "interview" not in sec_lower:
    errors.append(
        "rules/AGENTS.md Section 1.11 must require interviewing the user"
    )
  for path_token in ("revise", "user-approved", "count", "proceed without limits"):
    if path_token not in sec_lower:
      errors.append(
          f"rules/AGENTS.md Section 1.11 must document triage path containing"
          f" '{path_token}'"
      )
  return errors


def check_adapter_scar_tool_16(fpath, content):
  """Checks that adapter file documents SCAR-TOOL-0016 prohibiting arbitrary limits and requiring volume triage interview."""
  errors = []
  if "SCAR-TOOL-0016" not in content:
    errors.append(f"{fpath} must reference SCAR-TOOL-0016")
  if "--limit" not in content:
    errors.append(f"{fpath} must document prohibition of '--limit'")
  content_lower = content.lower()
  if "interview" not in content_lower:
    errors.append(f"{fpath} must require volume triage interview")
  if fpath == "adapters/chatgpt/instructions.md":
    blast_match = re.search(
        r"3\.\s+BLAST RADIUS CONTROL.*?(?=4\.\s+SIMPLE ENGLISH|\Z)",
        content,
        re.DOTALL,
    )
    if not blast_match or "SCAR-TOOL-0016" not in blast_match.group(0):
      errors.append(
          f"{fpath} must document SCAR-TOOL-0016 under Section 3 BLAST RADIUS"
          " CONTROL"
      )
  return errors


def validate_volume_triage_interview_scar_tool_16():
  """Validates SCAR-TOOL-0016 prohibition of arbitrary output limits and volume triage interview (GH-128).

  Verifies:
  1. skills/makeflow/references/scars/tooling_and_hci.md documents SCAR-TOOL-0016
     with 5-part anatomy (Wound, Trap, Circuit Breaker, Permanent Reflex, Socratic Probe)
     and 4 canonical triage paths in Permanent Reflex.
  2. skills/makeflow/references/09_synthetic_scars_catalog.md Master Routing Table
     strictly routes SCAR-TOOL-0016 to scars/tooling_and_hci.md.
  3. rules/AGENTS.md defines Rule 1.11 codifying SCAR-TOOL-0016.
  4. All cross-agent adapters (CROSS_AGENT_ADAPTER_FILES) document SCAR-TOOL-0016.
  5. Negative mutation falsification tests rejecting incomplete definitions or omissions.
  """
  errors = []

  # 1. Spoke file
  spoke_rel = "skills/makeflow/references/scars/tooling_and_hci.md"
  spoke_path = repo_path(spoke_rel)
  if not os.path.exists(spoke_path):
    errors.append(f"Missing {spoke_rel}")
  else:
    with open(spoke_path, "r", encoding="utf-8") as f:
      spoke_text = f.read()
    errors.extend(check_scar_tool_16_spoke(spoke_text))

  # 2. Master Catalog Routing
  catalog_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  catalog_path = repo_path(catalog_rel)
  if not os.path.exists(catalog_path):
    errors.append(f"Missing {catalog_rel}")
  else:
    with open(catalog_path, "r", encoding="utf-8") as f:
      catalog_text = f.read()
    errors.extend(check_scar_tool_16_catalog(catalog_text))

  # 3. rules/AGENTS.md
  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if not os.path.exists(agents_path):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_text = f.read()
    errors.extend(check_agents_rule_1_11_volume_triage(agents_text))

  # 4. Cross-agent adapter files
  for ad in CROSS_AGENT_ADAPTER_FILES:
    ad_path = repo_path(ad)
    if not os.path.exists(ad_path):
      errors.append(f"Missing {ad}")
    else:
      with open(ad_path, "r", encoding="utf-8") as f:
        ad_content = f.read()
      errors.extend(check_adapter_scar_tool_16(ad, ad_content))

  # 5. Negative Mutation Falsification Tests
  sample_spoke = """
### SCAR-TOOL-0016: Prohibit Arbitrary Output Limits and Require Volume Triage Interview

- **Wound**: An agent investigates or triages an information source and unilaterally restricts output with an arbitrary limit argument.
- **Trap**: The agent assumes high output volume will exhaust context.
- **Circuit Breaker**: If you investigate or triage an information source, never append arbitrary limit arguments.
- **Permanent Reflex**: Never arbitrarily impose --limit or truncation flags before assessing the full dataset. If you suspect output volume will crowd context or make the directive unfeasible, report the volume risk first. Interview the user to select one of four paths:
  1. Revise the directive or filter criteria.
  2. Impose explicit user-approved limits.
  3. Count total rows first before reading detailed content.
  4. Proceed without limits.
- **Socratic Probe**: Did you arbitrarily impose a --limit flag on an information source during triage?
"""
  if check_scar_tool_16_spoke(sample_spoke):
    errors.append("Negative falsification baseline failed for valid spoke sample")

  bad_spoke_no_cb = sample_spoke.replace("- **Circuit Breaker**:", "- **Other Field**:")
  if not check_scar_tool_16_spoke(bad_spoke_no_cb):
    errors.append("Negative falsification failed: spoke missing Circuit Breaker was not rejected")

  bad_spoke_no_path = sample_spoke.replace("Proceed without limits.", "Ignore limits.")
  if not check_scar_tool_16_spoke(bad_spoke_no_path):
    errors.append("Negative falsification failed: spoke missing 4th path was not rejected")

  bad_spoke_no_limit = sample_spoke.replace("--limit", "--unbounded")
  if not check_scar_tool_16_spoke(bad_spoke_no_limit):
    errors.append("Negative falsification failed: spoke missing '--limit' was not rejected")

  bad_catalog = "| `SCAR-TOOL-0016` | Prohibit Arbitrary Output Limits and Require Volume Triage Interview | Tooling & HCI | [`scars/other.md`](./scars/other.md) |"
  if not check_scar_tool_16_catalog(bad_catalog):
    errors.append("Negative falsification failed: catalog with wrong routing was not rejected")

  bad_agents = (
      "### 1.11 Prohibit Limits (SCAR-TOOL-0016)\n"
      "Never use --limit or head -n. Interview user across paths: revise, user-approved, count, proceed without limits.\n"
  )
  if not check_agents_rule_1_11_volume_triage(bad_agents):
    errors.append("Negative falsification failed: AGENTS.md missing halt on context threat was not rejected")

  bad_adapter = "Never use --limit under SCAR-TOOL-0016."
  if not check_adapter_scar_tool_16("CLAUDE.md", bad_adapter):
    errors.append("Negative falsification failed: adapter missing interview was not rejected")

  return errors


def check_scar_proc_124_spoke(spoke_text):
  """Checks scars/process.md for SCAR-PROC-0124 placement, invariants, and Simple English rules."""
  errors = []
  spoke_rel = "skills/makeflow/references/scars/process.md"

  # 1. Verify category table lists SCAR-PROC-0124 monotonically between SCAR-PROC-0122 and SCAR-PROC-0138
  cat_match = re.search(
      r"(?m)^##\s+Scars in this Category\b.*?(?=^---|^###\s+SCAR-|\Z)",
      spoke_text,
      re.DOTALL,
  )
  if not cat_match:
    errors.append(f"{spoke_rel} missing '## Scars in this Category' section")
  else:
    cat_sec = cat_match.group(0)
    t122 = re.search(r"(?m)^\|\s*`SCAR-PROC-0122`\s*\|", cat_sec)
    t124 = re.search(r"(?m)^\|\s*`SCAR-PROC-0124`\s*\|", cat_sec)
    t138 = re.search(r"(?m)^\|\s*`SCAR-PROC-0138`\s*\|", cat_sec)
    if not t124:
      errors.append(f"{spoke_rel} '## Scars in this Category' missing SCAR-PROC-0124 row")
    elif not (t122 and t138 and t122.start() < t124.start() < t138.start()):
      errors.append(
          f"{spoke_rel} table must place SCAR-PROC-0124 monotonically between SCAR-PROC-0122 and SCAR-PROC-0138"
      )

  # 2. Verify body section placement monotonically between SCAR-PROC-0122 and SCAR-PROC-0138
  h122 = re.search(r"(?m)^###\s+SCAR-PROC-0122\b", spoke_text)
  h124 = re.search(r"(?m)^###\s+SCAR-PROC-0124:", spoke_text)
  h138 = re.search(r"(?m)^###\s+SCAR-PROC-0138\b", spoke_text)
  if not h124:
    errors.append(f"{spoke_rel} missing '### SCAR-PROC-0124:' heading")
    return errors
  if not (h122 and h138 and h122.start() < h124.start() < h138.start()):
    errors.append(
        f"{spoke_rel} must place '### SCAR-PROC-0124:' monotonically between SCAR-PROC-0122 and SCAR-PROC-0138"
    )

  sec_match = re.search(
      r"(?m)^###\s+SCAR-PROC-0124:.*?(?=^###\s+SCAR-|\Z)", spoke_text, re.DOTALL
  )
  if not sec_match:
    errors.append(f"{spoke_rel} could not isolate SCAR-PROC-0124 section")
    return errors
  sec = sec_match.group(0)

  # 3. Extract 5 required fields (single-line text after each bold label)
  required_fields = (
      "Wound",
      "Trap",
      "Circuit Breaker",
      "Permanent Reflex",
      "Socratic Probe",
  )
  extracted = {}
  for field in required_fields:
    field_match = re.search(rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n\r]+)", sec)
    val = field_match.group(1).strip() if field_match else ""
    if not val:
      errors.append(f"{spoke_rel} SCAR-PROC-0124 missing non-empty '**{field}**:'")
    extracted[field] = val

  cb_lower = extracted["Circuit Breaker"].lower()
  reflex_lower = extracted["Permanent Reflex"].lower()
  combined_lower = f"{cb_lower} {reflex_lower}"

  # 4. Core behavioral invariants
  if cb_lower and not (
      ("guard" in cb_lower or "hook" in cb_lower)
      and "process" in cb_lower
      and "scar" in cb_lower
  ):
    errors.append(
        f"{spoke_rel} SCAR-PROC-0124 Circuit Breaker must instruct reviewing makeflow process files and tier-1 scars on guard/hook denial"
    )
  if cb_lower and (
      "stop tool calls" not in cb_lower
      or "verbatim" not in cb_lower
      or "user" not in cb_lower
  ):
    errors.append(
        f"{spoke_rel} SCAR-PROC-0124 Circuit Breaker must instruct stopping tool calls and reporting the denial verbatim to the user"
    )
  if reflex_lower and ("wait" not in reflex_lower or "user" not in reflex_lower):
    errors.append(
        f"{spoke_rel} SCAR-PROC-0124 Permanent Reflex must instruct waiting for explicit user direction when no documented path exists"
    )
  if reflex_lower and not (
      "never" in combined_lower
      and "read" in reflex_lower
      and "grep" in reflex_lower
      and ("guard" in reflex_lower or "hook" in reflex_lower)
      and ("evade" in reflex_lower or "bypass" in reflex_lower)
  ):
    errors.append(
        f"{spoke_rel} SCAR-PROC-0124 Permanent Reflex must prohibit reading, grepping, or testing guard/hook source files to evade or bypass a denial"
    )

  # 5. Simple English & punctuation compliance via ScarCandidateValidator + _check_prose_punctuation
  if all(extracted[f] for f in required_fields):
    candidate = {
        "id": "SCAR-PROC-0124",
        "raw_wound": extracted["Wound"],
        "wound": extracted["Wound"],
        "raw_trap": extracted["Trap"],
        "trap": extracted["Trap"],
        "raw_circuit_breaker": extracted["Circuit Breaker"],
        "circuit_breaker": extracted["Circuit Breaker"],
        "raw_reflex": extracted["Permanent Reflex"],
        "reflex": extracted["Permanent Reflex"],
        "socratic_probe": extracted["Socratic Probe"],
    }
    errors.extend(ScarCandidateValidator().validate(candidate))
    probe_sentences = split_into_sentences(extracted["Socratic Probe"])
    if not (1 <= len(probe_sentences) <= 3):
      errors.append(
          f"{spoke_rel} SCAR-PROC-0124 Socratic Probe must contain 1-3 '?' sentences, found {len(probe_sentences)}"
      )
  errors.extend(_check_prose_punctuation(f"{spoke_rel}#SCAR-PROC-0124", sec))

  return errors


def check_scar_proc_124_catalog(catalog_text):
  """Checks that 09_synthetic_scars_catalog.md routes SCAR-PROC-0124 monotonically to scars/process.md."""
  errors = []
  catalog_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  if not check_scar_catalog_routing(catalog_text, "SCAR-PROC-0124", "process.md"):
    errors.append(
        f"{catalog_rel} Master Routing Table must strictly route SCAR-PROC-0124 to scars/process.md"
    )
    return errors

  m122 = re.search(r"(?m)^\|\s*`SCAR-PROC-0122`\s*\|", catalog_text)
  m124 = re.search(r"(?m)^\|\s*`SCAR-PROC-0124`\s*\|", catalog_text)
  m138 = re.search(r"(?m)^\|\s*`SCAR-PROC-0138`\s*\|", catalog_text)
  if not (m122 and m124 and m138 and m122.start() < m124.start() < m138.start()):
    errors.append(
        f"{catalog_rel} must place SCAR-PROC-0124 monotonically between SCAR-PROC-0122 and SCAR-PROC-0138"
    )
  return errors


def validate_guard_denial_protocol_scar_proc_124():
  """Validates SCAR-PROC-0124 guard denial protocol and negative mutation falsification (GH-167)."""
  errors = []

  spoke_rel = "skills/makeflow/references/scars/process.md"
  spoke_path = repo_path(spoke_rel)
  if not os.path.exists(spoke_path):
    errors.append(f"Missing {spoke_rel}")
  else:
    with open(spoke_path, "r", encoding="utf-8") as f:
      spoke_text = f.read()
    errors.extend(check_scar_proc_124_spoke(spoke_text))

  catalog_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  catalog_path = repo_path(catalog_rel)
  if not os.path.exists(catalog_path):
    errors.append(f"Missing {catalog_rel}")
  else:
    with open(catalog_path, "r", encoding="utf-8") as f:
      catalog_text = f.read()
    errors.extend(check_scar_proc_124_catalog(catalog_text))

  # Negative Mutation Falsification Tests
  sample_spoke = """
## Scars in this Category

| ID | Title | Scope |
| :--- | :--- | :--- |
| `SCAR-PROC-0122` | Upfront Human-Review Policy Evaluation Matrix | Landing Gate Policy Evaluation |
| `SCAR-PROC-0124` | Review Process or Halt on Guard Denial | Guard & Hook Denial Handling |
| `SCAR-PROC-0138` | Yield on Repeated Timer Conflicts | Schedule Conflict Handling |

---

### SCAR-PROC-0122: Upfront Human-Review Policy Evaluation Matrix

- **Wound**: Placeholder wound.
- **Trap**: Placeholder trap.
- **Circuit Breaker**: Placeholder breaker.
- **Permanent Reflex**: Placeholder reflex.
- **Socratic Probe**: Placeholder probe?

### SCAR-PROC-0124: Review Process or Halt on Guard Denial

- **Wound**: When a workflow guard denies a command, an agent reads hook source code or probes rules to force the blocked action through.
- **Trap**: The agent treats a guard denial as a puzzle to bypass instead of a hard boundary that protects project integrity.
- **Circuit Breaker**: If a hook or guard denies a tool call, stop probing immediately. Review makeflow process files and tier-1 scars first. If no valid workflow path exists, stop tool calls and report the denial verbatim to the user.
- **Permanent Reflex**: Never read, grep, or test guard or hook source files to evade a denial. Follow documented makeflow alternatives, such as forward-merging instead of force-pushing. If no documented path exists, wait for explicit user direction.
- **Socratic Probe**: Did you inspect makeflow workflow guides instead of probing guard scripts? Can you trust these guards and ask the user when blocked?

### SCAR-PROC-0138: Yield on Repeated Timer Conflicts

- **Wound**: Placeholder wound.
- **Trap**: Placeholder trap.
- **Permanent Reflex**: Placeholder reflex.
- **Socratic Probe**: Placeholder probe?
"""
  sample_catalog = (
      "| `SCAR-PROC-0122` | Upfront Human-Review Policy Evaluation Matrix | Process | [`scars/process.md`](./scars/process.md) |\n"
      "| `SCAR-PROC-0124` | Review Process or Halt on Guard Denial | Process | [`scars/process.md`](./scars/process.md) |\n"
      "| `SCAR-PROC-0138` | Yield on Repeated Timer Conflicts | Process | [`scars/process.md`](./scars/process.md) |\n"
  )

  baseline_spoke_errs = check_scar_proc_124_spoke(sample_spoke)
  if baseline_spoke_errs:
    errors.append(
        f"Negative falsification baseline failed for valid SCAR-PROC-0124 spoke sample: {baseline_spoke_errs}"
    )
  baseline_cat_errs = check_scar_proc_124_catalog(sample_catalog)
  if baseline_cat_errs:
    errors.append(
        f"Negative falsification baseline failed for valid SCAR-PROC-0124 catalog sample: {baseline_cat_errs}"
    )

  bad_no_cb = sample_spoke.replace("- **Circuit Breaker**:", "- **Other Field**:")
  if not check_scar_proc_124_spoke(bad_no_cb):
    errors.append("Negative falsification failed: spoke missing Circuit Breaker was not rejected")

  bad_no_reflex = sample_spoke.replace("- **Permanent Reflex**:", "- **Other Field**:")
  if not check_scar_proc_124_spoke(bad_no_reflex):
    errors.append("Negative falsification failed: spoke missing Permanent Reflex was not rejected")

  bad_no_anti_evasion = sample_spoke.replace(
      "Never read, grep, or test guard or hook source files to evade a denial.",
      "Inspect environment paths first.",
  )
  if not check_scar_proc_124_spoke(bad_no_anti_evasion):
    errors.append("Negative falsification failed: spoke missing anti-evasion prohibition was not rejected")

  bad_no_halt = sample_spoke.replace(
      "stop tool calls and report the denial verbatim to the user",
      "retry the tool call automatically",
  )
  if not check_scar_proc_124_spoke(bad_no_halt):
    errors.append("Negative falsification failed: spoke missing halt/user-escalation requirement was not rejected")

  bad_long_proc = sample_spoke.replace(
      "If a hook or guard denies a tool call, stop probing immediately.",
      "If a hook or guard denies a tool call then you must immediately stop probing and carefully check every single workflow file first.",
  )
  if not check_scar_proc_124_spoke(bad_long_proc):
    errors.append("Negative falsification failed: spoke with >20-word procedural sentence was not rejected")

  bad_semicolon = sample_spoke.replace(
      "stop probing immediately. Review",
      "stop probing immediately; review",
  )
  if not check_scar_proc_124_spoke(bad_semicolon):
    errors.append("Negative falsification failed: spoke with prose semicolon was not rejected")

  bad_catalog = sample_catalog.replace(
      "[`scars/process.md`](./scars/process.md) |\n| `SCAR-PROC-0138`",
      "[`scars/other.md`](./scars/other.md) |\n| `SCAR-PROC-0138`",
  )
  if not check_scar_proc_124_catalog(bad_catalog):
    errors.append("Negative falsification failed: catalog with misrouted SCAR-PROC-0124 row was not rejected")

  return errors


BLACK_BOX_HARNESS_CONTRACT_FILES = (
    "rules/AGENTS.md",
    "skills/makeflow/SKILL.md",
    *CROSS_AGENT_ADAPTER_FILES,
)


BLACK_BOX_HARNESS_ADAPTER_FILES = CROSS_AGENT_ADAPTER_FILES


def check_black_box_harness_boundary_contract(
    files_by_relpath: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-222 Black-Box Harness Boundary rules across AGENTS.md, SKILL.md, and all cross-agent adapters.

  Args:
    files_by_relpath: Optional in-memory map of repo-relative paths to contents.
    repo_root: Optional repository root directory override.

  Returns:
    List of diagnostic error strings (empty when all GH-222 contracts hold).
  """
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if files_by_relpath is not None:
    files_map = dict(files_by_relpath)
  else:
    for rel in BLACK_BOX_HARNESS_CONTRACT_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  for rel in BLACK_BOX_HARNESS_CONTRACT_FILES:
    if rel not in files_map and f"Missing {rel}" not in errs:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. rules/AGENTS.md (Section 1.14 lean orientation pointer; lockfile list graduated under GH-397)
  agents_rel = "rules/AGENTS.md"
  sec114 = _extract_markdown_h3_section(
      files_map[agents_rel], "### 1.14 Black-Box Harness Boundary"
  )
  if not sec114:
    errs.append(
        f"{agents_rel} missing '### 1.14 Black-Box Harness Boundary (SCAR-PROC-0124)'"
    )
  else:
    for tok in (
        "SCAR-PROC-0124",
        "Target 30",
        "Target 90",
        "black box",
        "PreToolUse",
        "make -f .workflow/state/Makefile",
        "Vector 4 Reflex",
        ".workflow/state/20_plan.md",
    ):
      if tok not in sec114:
        errs.append(f"{agents_rel} Section 1.14 must document '{tok}'")
    errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.14]", sec114))

  # 2. skills/makeflow/SKILL.md (Core Rules + budget + platform neutrality)
  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  skill_bytes = len(skill_text.encode("utf-8"))
  if skill_bytes > 24576:
    errs.append(
        f"{skill_rel} exceeds 24,576-byte budget ({skill_bytes} bytes)"
    )
  if "<brain>" in skill_text:
    errs.append(f"{skill_rel} must stay platform-neutral without '<brain>'")
  core_rules = skill_text.split("---", 2)[-1].split("---", 1)[0]
  for tok in (
      "black box",
      "Target 30",
      "Target 90",
      "SCAR-PROC-0124",
      "make -f .workflow/state/Makefile",
      "Vector 4 Reflex",
  ):
    if tok not in core_rules:
      errs.append(f"{skill_rel} Core Rules must document '{tok}'")
  errs.extend(_check_section_simple_english(f"{skill_rel} [Core Rules]", core_rules))

  # 3. All cross-agent adapters (lean orientation pointer; lockfile list graduated under GH-397)
  for adapter_rel in BLACK_BOX_HARNESS_ADAPTER_FILES:
    ad_text = files_map[adapter_rel]
    matching_lines = [
        ln for ln in ad_text.splitlines() if "SCAR-PROC-0124" in ln
    ]
    if not matching_lines:
      errs.append(f"{adapter_rel} must document SCAR-PROC-0124 Black-Box Harness Boundary")
      continue
    rule_block = "\n".join(matching_lines)
    for tok in (
        "black box",
        "Target 30",
        "Target 90",
        "make -f .workflow/state/Makefile",
        "Vector 4 Reflex",
    ):
      if tok not in rule_block:
        errs.append(f"{adapter_rel} SCAR-PROC-0124 rule must document '{tok}'")
    errs.extend(
        _check_section_simple_english(f"{adapter_rel} [SCAR-PROC-0124]", rule_block)
    )

  return errs


class TestBlackBoxHarnessBoundaryContract(unittest.TestCase):
  """Section-anchored contract, Simple English, and negative falsification tests for GH-222."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in BLACK_BOX_HARNESS_CONTRACT_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_live_repo_black_box_harness_boundary_contract(self) -> None:
    """Verifies live AGENTS.md, SKILL.md, and all cross-agent adapters satisfy GH-222 contracts."""
    self.assertEqual(check_black_box_harness_boundary_contract(), [])

  def test_negative_falsification_rejects_dropped_boundary_rules_and_simple_english_drift(
      self,
  ) -> None:
    """In-memory mutations removing GH-222 invariants or breaking Simple English must fail."""
    base = self._load_base_files()
    self.assertEqual(check_black_box_harness_boundary_contract(base), [])

    mutations = (
        ("rules/AGENTS.md", "### 1.14 Black-Box Harness Boundary", "### 1.14 Removed"),
        ("rules/AGENTS.md", "Vector 4 Reflex", "REMOVED_REFLEX"),
        ("rules/AGENTS.md", "Do not read", "Don't read"),
        ("skills/makeflow/SKILL.md", "SCAR-PROC-0124", "REMOVED_SCAR"),
        ("skills/makeflow/SKILL.md", "black box", "open box"),
        *((ad, "SCAR-PROC-0124", "REMOVED_SCAR") for ad in CROSS_AGENT_ADAPTER_FILES),
    )
    for rel, token, repl in mutations:
      with self.subTest(file=rel, mutated=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        self.assertNotEqual(mut[rel], base[rel])
        errs = check_black_box_harness_boundary_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' mutated in {rel}, got: {errs}",
        )

    # Verify SKILL.md platform-neutrality and byte ceiling falsification
    mut_brain = dict(base)
    mut_brain["skills/makeflow/SKILL.md"] += "\n<brain>/plan.md\n"
    brain_errs = check_black_box_harness_boundary_contract(mut_brain)
    self.assertTrue(any("<brain>" in e for e in brain_errs), brain_errs)

    mut_big = dict(base)
    mut_big["skills/makeflow/SKILL.md"] += "\n" + ("x" * 10000)
    big_errs = check_black_box_harness_boundary_contract(mut_big)
    self.assertTrue(any("24,576-byte" in e for e in big_errs), big_errs)


class TestJsonStateAndReportContract(unittest.TestCase):
  """Verifies canonical JSON state and workflow_submit_report contracts across docs and adapters (GH-281)."""

  def test_agents_docs_and_adapters_document_workflow_submit_report(self) -> None:
    """Agent prompts, SKILL.md, AGENTS.md, and all cross-agent adapters document canonical JSON reports."""
    required_files = (
        "agents/archaeology-worker.md",
        "agents/tdd-worker.md",
        "agents/adversarial-critic.md",
        "agents/triage-worker.md",
        "skills/makeflow/SKILL.md",
        "rules/AGENTS.md",
        *CROSS_AGENT_ADAPTER_FILES,
    )
    for rel in required_files:
      with self.subTest(file=rel):
        with open(repo_path(rel), "r", encoding="utf-8") as f:
          text = f.read()
        self.assertIn(
            "workflow_submit_report",
            text,
            f"{rel} must document the workflow_submit_report MCP tool (GH-281).",
        )
        if rel.startswith("agents/"):
          frontmatter = text.split("---", 2)[1]
          self.assertNotIn(
              "call_mcp_tool",
              frontmatter,
              f"{rel} must omit call_mcp_tool from tools: frontmatter (SCAR-PROC-0106).",
          )


PLAN_SPEC_AND_BDD_CONTRACT_FILES = (
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/03_tdd_and_code_quality.md",
    "skills/makeflow/references/08_subagent_orchestration.md",
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
    "skills/makeflow/references/12_request_history_ledger.md",
    "skills/makeflow/references/13_configuration_and_user_preferences.md",
    "skills/makeflow/references/scars/process.md",
    "skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md",
    "agents/tdd-worker.md",
    "rules/AGENTS.md",
    "skills/makeflow/SKILL.md",
    *CROSS_AGENT_ADAPTER_FILES,
)


PLAN_SPEC_ADAPTER_FILES = CROSS_AGENT_ADAPTER_FILES


BDD_ATTRIBUTED_REPOS = (
    "cucumber/docs",
    "RSginer/spec-kit-bdd",
    "H2Sxxa/spec-coding-skills",
    "AsiaOstrich/universal-dev-standards",
    "angelo-v/opencode-playground",
    "openpracticelibrary/openpracticelibrary",
    "bifravst/bdd-markdown",
    "reqnroll/Sample-ReqOverflow",
)


def check_plan_spec_and_bdd_interrogation_contract(
    files_by_relpath: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-270/GH-337 canonical plan spec, SCAR-PROC-0160/161, full tdd-worker plan reading, and split BDD prompt docs.

  Args:
    files_by_relpath: Optional in-memory map of repo-relative paths to contents.
    repo_root: Optional repository root directory override.

  Returns:
    List of diagnostic error strings (empty when all GH-270 and GH-337 contracts hold).
  """
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if files_by_relpath is not None:
    files_map = dict(files_by_relpath)
  else:
    for rel in PLAN_SPEC_AND_BDD_CONTRACT_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  for rel in PLAN_SPEC_AND_BDD_CONTRACT_FILES:
    if rel not in files_map and f"Missing {rel}" not in errs:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. Core Scars SCAR-PROC-0160 and SCAR-PROC-0161 + Master Routing Table
  proc_rel = "skills/makeflow/references/scars/process.md"
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  for scar_id in ("SCAR-PROC-0160", "SCAR-PROC-0161"):
    if not check_scar_catalog_routing(files_map[cat_rel], scar_id, "process.md"):
      errs.append(f"{cat_rel} must route {scar_id} to scars/process.md")
    block = _extract_scar_block(files_map[proc_rel], scar_id)
    if not block:
      errs.append(f"{proc_rel} missing '{scar_id}' entry")
    else:
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        if f"**{field}**:" not in block:
          errs.append(f"{proc_rel} {scar_id} missing '**{field}**:'")
      errs.extend(_check_section_simple_english(f"{proc_rel} [{scar_id}]", block))

  # 2. 02_archaeology_and_planning.md preserves anchored heading & documents 8-section spec + BDD
  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_text = files_map[r02_rel]
  if "## 2. Target 20: Plan File Creation (`20_plan.md`)" not in r02_text:
    errs.append(f"{r02_rel} must preserve heading '## 2. Target 20: Plan File Creation (`20_plan.md`)'")
  for tok in (
      "SCAR-PROC-0160",
      "SCAR-PROC-0161",
      "## 1. Problem Statement and Root Cause Summary",
      "## 2. BDD Discovery and Acceptance Criteria",
      "### Specific Edits to Existing Files",
      "### New Files to Create",
      "### Untouched Files and Scope Quarantine",
      "planning.bddMode",
      "check-plan",
      "resources/bdd/00_bdd_discovery_and_scenarios.md",
  ):
    if tok not in r02_text:
      errs.append(f"{r02_rel} must document '{tok}'")

  t15_sec = _extract_markdown_h2_section(r02_text, "Target 15: Codebase Archaeology")
  for tok in (
      "should_prompt_planning_bdd_mode",
      'unset (`""`) or `ask`',
      "Question 1",
      "Question 2",
      "do not save any choice",
      "save_planning_bdd_mode",
      "project-local",
      "user-global",
      "both",
      "without calling `ask_question`",
  ):
    if tok not in t15_sec:
      errs.append(f"{r02_rel} Target 15 must document GH-337 contract token '{tok}'")
  errs.extend(_check_section_simple_english(f"{r02_rel} [Target 15]", t15_sec))

  # 3. Full verbatim 20_plan.md reading for tdd-worker across worker, 03, 08, AGENTS.md, SKILL.md
  for rel in (
      "agents/tdd-worker.md",
      "skills/makeflow/references/03_tdd_and_code_quality.md",
      "skills/makeflow/references/08_subagent_orchestration.md",
  ):
    txt = files_map[rel]
    if "SCAR-PROC-0160" not in txt:
      errs.append(f"{rel} must reference SCAR-PROC-0160")
    if "20_plan.md" not in txt or "summary" not in txt.lower():
      errs.append(f"{rel} must require full 20_plan.md disk read rather than a summary")

  # 4. 12_request_history_ledger.md & 13_configuration_and_user_preferences.md
  if "full_gherkin" not in files_map["skills/makeflow/references/12_request_history_ledger.md"]:
    errs.append("skills/makeflow/references/12_request_history_ledger.md must document full_gherkin scenario recording")
  r13_rel = "skills/makeflow/references/13_configuration_and_user_preferences.md"
  r13_text = files_map[r13_rel]
  for tok in ("planning.bddMode", "MAKEFILE_WORKFLOW_PLANNING_BDD_MODE", "adaptive", "full_gherkin", "planning_only", "ask"):
    if tok not in r13_text:
      errs.append(f"{r13_rel} must document '{tok}'")
  r13_sec2 = _extract_markdown_h2_section(r13_text, "Configuration Precedence Order")
  for tok in ("without prompting", "split two-question Target 15 prompt"):
    if tok not in r13_sec2:
      errs.append(f"{r13_rel} Section 2 must document GH-337 contract token '{tok}'")
  r13_bdd_lines = "\n".join(
      line for line in r13_sec2.splitlines()
      if "bddMode" in line or "PLANNING_BDD_MODE" in line
  )
  errs.extend(_check_section_simple_english(f"{r13_rel} [bddMode]", r13_bdd_lines))

  # 5. Attributed BDD resource guide + Simple English compliance
  bdd_rel = "skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md"
  bdd_text = files_map[bdd_rel]
  for repo_slug in BDD_ATTRIBUTED_REPOS:
    if repo_slug not in bdd_text:
      errs.append(f"{bdd_rel} missing attribution for '{repo_slug}'")
  for tok in ("Three Amigos", "Example Mapping", "Given", "When", "Then", "planning.bddMode"):
    if tok not in bdd_text:
      errs.append(f"{bdd_rel} must document '{tok}'")
  bdd_sec3 = _extract_markdown_h2_section(bdd_text, "Complexity scaling")
  for tok in (
      "CONCRETE_PLANNING_BDD_MODES",
      "should_prompt_planning_bdd_mode",
      "Run directly without prompting",
      "directly without calling `ask_question`",
      "Question 1",
      "Question 2",
      "do not save any choice",
      "save_planning_bdd_mode",
      "project-local",
      "user-global",
      "both",
  ):
    if tok not in bdd_sec3:
      errs.append(f"{bdd_rel} Section 3 must document GH-337 contract token '{tok}'")
  if "ask every time" not in bdd_sec3.lower():
    errs.append(f"{bdd_rel} Section 3 must document 'ask every time'")
  errs.extend(_check_section_simple_english(bdd_rel, bdd_text))

  # 6. rules/AGENTS.md Section 1.1, 1.2, 1.4
  agents_rel = "rules/AGENTS.md"
  sec11 = _extract_markdown_h3_section(files_map[agents_rel], "### 1.1 Target 20 Plan Artifact")
  sec12 = _extract_markdown_h3_section(files_map[agents_rel], "### 1.2 Pause Gates")
  sec14 = _extract_markdown_h3_section(files_map[agents_rel], "### 1.4 Explicit Six Pillars")
  for tok in (
      "SCAR-PROC-0160",
      "SCAR-PROC-0161",
      "planning.bddMode",
      "ask_question",
      "run directly without prompting",
      "split two-question Target 15 prompt",
      "do not save",
  ):
    if tok not in sec11:
      errs.append(f"{agents_rel} Section 1.1 must document '{tok}'")
  if "Target 20" not in sec12 or "SCAR-PROC-0161" not in sec12:
    errs.append(f"{agents_rel} Section 1.2 must include Target 20 and SCAR-PROC-0161")
  if "SCAR-PROC-0160" not in sec14:
    errs.append(f"{agents_rel} Section 1.4 must document SCAR-PROC-0160 full plan reading")
  errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.1]", sec11))
  errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.2]", sec12))
  errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.4]", sec14))

  # 7. SKILL.md byte budget, zero <brain>, and GH-270 tokens
  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  skill_bytes = len(skill_text.encode("utf-8"))
  if skill_bytes > 24576:
    errs.append(f"{skill_rel} exceeds 24,576-byte budget ({skill_bytes} bytes)")
  if "<brain>" in skill_text:
    errs.append(f"{skill_rel} must not contain '<brain>'")
  for tok in ("check-plan", "SCAR-PROC-0160", "SCAR-PROC-0161", "planning.bddMode"):
    if tok not in skill_text:
      errs.append(f"{skill_rel} must document '{tok}'")

  # 8. All cross-agent adapters
  for adapter_rel in PLAN_SPEC_ADAPTER_FILES:
    ad_text = files_map[adapter_rel]
    for tok in ("SCAR-PROC-0160", "SCAR-PROC-0161"):
      if tok not in ad_text:
        errs.append(f"{adapter_rel} must document '{tok}'")

  return errs


class TestPlanSpecAndBddInterrogationContract(unittest.TestCase):
  """Section-anchored contract and negative falsification tests for GH-270."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in PLAN_SPEC_AND_BDD_CONTRACT_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_live_repo_plan_spec_and_bdd_interrogation_contract(self) -> None:
    """Verifies live manuals, scars, BDD resource, rules, SKILL.md, and adapters satisfy GH-270."""
    self.assertEqual(check_plan_spec_and_bdd_interrogation_contract(), [])

  def test_negative_falsification_rejects_dropped_scars_attribution_or_simple_english(
      self,
  ) -> None:
    """In-memory mutations removing GH-270 contracts or attribution must trigger failures."""
    base = self._load_base_files()
    self.assertEqual(check_plan_spec_and_bdd_interrogation_contract(base), [])

    mutations = (
        ("skills/makeflow/references/09_synthetic_scars_catalog.md", "SCAR-PROC-0160", "REMOVED_160"),
        ("skills/makeflow/references/09_synthetic_scars_catalog.md", "SCAR-PROC-0161", "REMOVED_161"),
        ("skills/makeflow/references/02_archaeology_and_planning.md", "check-plan", "REMOVED_GATE"),
        ("skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md", "cucumber/docs", "REMOVED_REPO"),
        ("agents/tdd-worker.md", "SCAR-PROC-0160", "REMOVED_160"),
        ("rules/AGENTS.md", "SCAR-PROC-0161", "REMOVED_161"),
        ("skills/makeflow/SKILL.md", "SCAR-PROC-0160", "REMOVED_160"),
        *(
            (
                ad,
                "SCAR-PROC-0160" if idx % 2 == 0 else "SCAR-PROC-0161",
                "REMOVED_160" if idx % 2 == 0 else "REMOVED_161",
            )
            for idx, ad in enumerate(CROSS_AGENT_ADAPTER_FILES)
        ),
    )
    for rel, token, repl in mutations:
      with self.subTest(file=rel, mutated=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        self.assertNotEqual(mut[rel], base[rel])
        errs = check_plan_spec_and_bdd_interrogation_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' mutated in {rel}, got: {errs}",
        )

  def test_negative_falsification_rejects_broken_split_bdd_prompt_contract(
      self,
  ) -> None:
    """GH-337: In-memory mutations removing split BDD prompt rules or adding contractions must fail."""
    base = self._load_base_files()
    self.assertEqual(check_plan_spec_and_bdd_interrogation_contract(base), [])

    mutations = (
        ("skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md", "CONCRETE_PLANNING_BDD_MODES", "REMOVED_CONST"),
        ("skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md", "should_prompt_planning_bdd_mode", "REMOVED_PRED"),
        ("skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md", "Question 1", "REMOVED_Q1"),
        ("skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md", "Question 2", "REMOVED_Q2"),
        ("skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md", "do not save any choice", "don't save any choice"),
        ("skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md", "directly without calling `ask_question`", "REMOVED_DIRECT"),
        ("skills/makeflow/references/02_archaeology_and_planning.md", 'unset (`""`) or `ask`', 'unset (`""`)'),
        ("skills/makeflow/references/02_archaeology_and_planning.md", "Question 1", "REMOVED_Q1"),
        ("skills/makeflow/references/02_archaeology_and_planning.md", "Question 2", "REMOVED_Q2"),
        ("skills/makeflow/references/02_archaeology_and_planning.md", "do not save any choice", "don't save any choice"),
        ("skills/makeflow/references/02_archaeology_and_planning.md", "should_prompt_planning_bdd_mode", "REMOVED_PRED"),
        ("skills/makeflow/references/13_configuration_and_user_preferences.md", "without prompting", "REMOVED_DIRECT"),
        ("skills/makeflow/references/13_configuration_and_user_preferences.md", "split two-question Target 15 prompt", "REMOVED_SPLIT"),
        ("rules/AGENTS.md", "run directly without prompting", "REMOVED_DIRECT"),
        ("rules/AGENTS.md", "split two-question Target 15 prompt", "REMOVED_SPLIT"),
        ("rules/AGENTS.md", "do not save", "don't save"),
    )
    for rel, token, repl in mutations:
      with self.subTest(file=rel, mutated=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        self.assertNotEqual(mut[rel], base[rel])
        errs = check_plan_spec_and_bdd_interrogation_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' mutated in {rel}, got: {errs}",
        )


GRADUATED_AGENTS_CONTRACT_FILES = (
    "rules/AGENTS.md",
    *CROSS_AGENT_ADAPTER_FILES,
)


GRADUATED_AGENTS_MAX_BYTES = 15000


def check_agents_graduated_prose_contract(
    files_by_relpath: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-397 D < N * C graduation trim across rules/AGENTS.md and all cross-agent mirrors.

  Args:
    files_by_relpath: Optional in-memory map of repo-relative paths to contents.
    repo_root: Optional repository root directory override.

  Returns:
    List of diagnostic error strings (empty when all graduated-prose invariants hold).
  """
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if files_by_relpath is not None:
    files_map = dict(files_by_relpath)
  else:
    for rel in GRADUATED_AGENTS_CONTRACT_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  for rel in GRADUATED_AGENTS_CONTRACT_FILES:
    if rel not in files_map and f"Missing {rel}" not in errs:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  agents_rel = "rules/AGENTS.md"
  agents_text = files_map[agents_rel]
  actual_bytes = len(agents_text.encode("utf-8"))
  if actual_bytes > GRADUATED_AGENTS_MAX_BYTES:
    errs.append(
        f"{agents_rel} is {actual_bytes} bytes, exceeding GH-397 graduated target"
        f" of {GRADUATED_AGENTS_MAX_BYTES} bytes"
    )

  graduated_checks = (
      ("### 1.2 Pause Gates", ("PLANNER_RESPONSE",), ("PreToolUse",)),
      (
          "### 1.5 Predetermined Subagent Tool Mounting",
          ("call_mcp_tool", "list_resources", "read_resource"),
          ("tools:", "08_subagent_orchestration.md"),
      ),
      (
          "### 1.13 Immediate Supervisory Halt",
          ("./hooks.json", "scripts/pre_tool_guard.py", "conversationId != supervisorConversationId"),
          ("PreToolUse", "tool_calls: []"),
      ),
      (
          "### 1.14 Black-Box Harness Boundary",
          (
              ".workflow/state/gate_entry.json",
              ".workflow/state/active_target.json",
              ".workflow/state/active_subagent.json",
              "conversationId != supervisorConversationId",
          ),
          ("PreToolUse", "black box"),
      ),
  )
  for heading, forbidden_tokens, required_tokens in graduated_checks:
    sec = _extract_markdown_h3_section(agents_text, heading)
    if not sec:
      errs.append(f"{agents_rel} missing '{heading}'")
      continue
    for tok in forbidden_tokens:
      if tok in sec:
        errs.append(
            f"{agents_rel} {heading} still repeats graduated hook token '{tok}'"
        )
    for tok in required_tokens:
      if tok not in sec:
        errs.append(
            f"{agents_rel} {heading} missing lean orientation token '{tok}'"
        )

  sec14 = _extract_markdown_h3_section(agents_text, "### 1.4 Explicit Six Pillars")
  if not sec14:
    errs.append(f"{agents_rel} missing '### 1.4 Explicit Six Pillars'")
  else:
    t15_lines = [ln for ln in sec14.splitlines() if "Target 15" in ln]
    t30_lines = [ln for ln in sec14.splitlines() if "Target 30" in ln]
    if not t15_lines:
      errs.append(f"{agents_rel} Section 1.4 missing separate Target 15 anchor line")
    else:
      t15_block = "\n".join(t15_lines)
      for tok in ("02_archaeology_and_planning.md", "11_polyglot_monorepos.md"):
        if tok not in t15_block:
          errs.append(f"{agents_rel} Section 1.4 Target 15 line missing '{tok}'")
      if "20_plan.md" in t15_block:
        errs.append(
            f"{agents_rel} Section 1.4 Target 15 line must not direct archaeology-worker to '20_plan.md'"
        )
    if not t30_lines:
      errs.append(f"{agents_rel} Section 1.4 missing separate Target 30 anchor line")
    else:
      t30_block = "\n".join(t30_lines)
      for tok in (
          ".workflow/state/20_plan.md",
          "03_tdd_and_code_quality.md",
          "04_testing_isolation.md",
          "skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md",
      ):
        if tok not in t30_block:
          errs.append(f"{agents_rel} Section 1.4 Target 30 line missing '{tok}'")

  for adapter_rel in GRADUATED_AGENTS_CONTRACT_FILES[1:]:
    ad_text = files_map[adapter_rel]
    if ".workflow/state/gate_entry.json" in ad_text:
      errs.append(
          f"{adapter_rel} still repeats graduated lockfile '.workflow/state/gate_entry.json'"
      )
    if "40_critic_review_round<N>.md" in ad_text:
      errs.append(
          f"{adapter_rel} still contains stale Markdown-only '40_critic_review_round<N>.md' write prose"
      )
    for report_file in (
        "15_archaeology_receipt.json",
        "30_tdd_report.json",
        "40_critic_review.json",
        "70_bot_triage.json",
    ):
      if report_file not in ad_text:
        errs.append(
            f"{adapter_rel} missing canonical stage report reference '{report_file}'"
        )

  return errs


class TestAgentsGraduatedProseContract(unittest.TestCase):
  """Regression and negative falsification tests for GH-397 D < N * C prose graduation."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in GRADUATED_AGENTS_CONTRACT_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_live_repo_agents_graduated_prose_contract(self) -> None:
    """Verifies live rules/AGENTS.md and all cross-agent mirrors satisfy GH-397 graduation limits."""
    self.assertEqual(check_agents_graduated_prose_contract(), [])

  def test_negative_falsification_rejects_reintroduced_hook_bloat_or_oversized_agents_md(
      self,
  ) -> None:
    """In-memory mutations re-introducing hook bloat, dropping pointers, or breaking phase anchors fail."""
    base = self._load_base_files()
    self.assertEqual(check_agents_graduated_prose_contract(base), [])

    mut_big = dict(base)
    mut_big["rules/AGENTS.md"] = base["rules/AGENTS.md"] + ("\n" + ("x" * 6000))
    self.assertTrue(
        any("rules/AGENTS.md" in e for e in check_agents_graduated_prose_contract(mut_big))
    )

    mut_lock = dict(base)
    mut_lock["rules/AGENTS.md"] = base["rules/AGENTS.md"].replace(
        "### 1.14 Black-Box Harness Boundary (SCAR-PROC-0124)\n",
        "### 1.14 Black-Box Harness Boundary (SCAR-PROC-0124)\nDo not read .workflow/state/gate_entry.json.\n",
    )
    self.assertTrue(
        any("gate_entry.json" in e for e in check_agents_graduated_prose_contract(mut_lock))
    )

    mut_missing_ptr = dict(base)
    mut_missing_ptr["rules/AGENTS.md"] = base["rules/AGENTS.md"].replace(
        "PreToolUse", "manual review"
    )
    self.assertTrue(
        any("PreToolUse" in e for e in check_agents_graduated_prose_contract(mut_missing_ptr))
    )

    mut_t15_plan = dict(base)
    mut_t15_plan["rules/AGENTS.md"] = base["rules/AGENTS.md"].replace(
        "02_archaeology_and_planning.md", ".workflow/state/20_plan.md"
    )
    self.assertTrue(
        any("Target 15" in e for e in check_agents_graduated_prose_contract(mut_t15_plan))
    )

    mut_adapter = dict(base)
    mut_adapter["CLAUDE.md"] = base["CLAUDE.md"] + "\nDo not read .workflow/state/gate_entry.json.\n"
    self.assertTrue(
        any("CLAUDE.md" in e for e in check_agents_graduated_prose_contract(mut_adapter))
    )

    mut_stale_md = dict(base)
    mut_stale_md[".cursorrules"] = (
        base[".cursorrules"] + "\nWrite .workflow/state/40_critic_review_round<N>.md once.\n"
    )
    self.assertTrue(
        any(
            "40_critic_review_round<N>.md" in e
            for e in check_agents_graduated_prose_contract(mut_stale_md)
        )
    )

    mut_chatgpt = dict(base)
    mut_chatgpt["adapters/chatgpt/instructions.md"] = base[
        "adapters/chatgpt/instructions.md"
    ].replace("30_tdd_report.json", "REMOVED_REPORT")
    self.assertTrue(
        any(
            "30_tdd_report.json" in e
            for e in check_agents_graduated_prose_contract(mut_chatgpt)
        )
    )


ASK_QUESTION_TWO_CLASS_FILES = (
    "rules/AGENTS.md",
    "skills/makeflow/references/scars/tooling_and_hci.md",
    "skills/makeflow/references/12_request_history_ledger.md",
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md",
    "skills/makeflow/references/01_intake_and_branching.md",
)


def check_ask_question_two_class_and_context_contract(
    files_map: dict[str, str],
) -> list[str]:
  """Validates GH-322 two-class ask_question context contract across rules, scars, and manuals."""
  errors: list[str] = []
  for rel in ASK_QUESTION_TWO_CLASS_FILES:
    if rel not in files_map or not files_map[rel]:
      errors.append(f"Missing required file: {rel}")
  if errors:
    return errors

  # 1. rules/AGENTS.md Section 1.2
  agents_rel = "rules/AGENTS.md"
  agents_text = files_map[agents_rel]
  sec12 = (
      agents_text.split("### 1.2 ")[1].split("### 1.3 ")[0]
      if "### 1.2 " in agents_text and "### 1.3 " in agents_text
      else ""
  )
  if not sec12:
    errors.append(f"{agents_rel} missing Section 1.2")
  else:
    for tok in (
        "`ask_question`",
        "same step",
        "`content`",
        "`file://`",
        "`tool_calls: []`",
        "SCAR-HCI-0008",
        "PreToolUse",
        "plain chat",
    ):
      if tok not in sec12:
        errors.append(f"{agents_rel} Section 1.2 missing required token '{tok}'")
    if "after" not in sec12.lower() and "defer" not in sec12.lower():
      errors.append(
          f"{agents_rel} Section 1.2 must prohibit deferring option explanations until after ask_question"
      )
    errors.extend(_check_section_simple_english(f"{agents_rel}#1.2", sec12))
    errors.extend(
        _check_lines_procedural_word_limit(
            f"{agents_rel}#1.2", sec12.splitlines(), max_words=25
        )
    )

  # 2. skills/makeflow/references/scars/tooling_and_hci.md SCAR-HCI-0008
  hci_rel = "skills/makeflow/references/scars/tooling_and_hci.md"
  hci_text = files_map[hci_rel]
  if "### SCAR-HCI-0008" not in hci_text:
    errors.append(f"{hci_rel} missing SCAR-HCI-0008 section")
  else:
    scar_sec = hci_text.split("### SCAR-HCI-0008")[1].split("### SCAR-")[0]
    req_fields = (
        "Wound",
        "Trap",
        "Circuit Breaker",
        "Permanent Reflex",
        "Socratic Probe",
    )
    extracted: dict[str, str] = {}
    for field in req_fields:
      match = re.search(rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n\r]+)", scar_sec)
      val = match.group(1).strip() if match else ""
      extracted[field] = val
      if not val:
        errors.append(f"{hci_rel} SCAR-HCI-0008 missing non-empty '**{field}**:'")
    for tok in (
        "`ask_question`",
        "`PLANNER_RESPONSE`",
        "`content`",
        "`tool_calls: []`",
        "plain chat",
    ):
      if tok not in scar_sec:
        errors.append(f"{hci_rel} SCAR-HCI-0008 missing required token '{tok}'")
    errors.extend(_check_section_simple_english(f"{hci_rel}#SCAR-HCI-0008", scar_sec))
    if all(extracted[f] for f in req_fields):
      candidate = {
          "id": "SCAR-HCI-0008",
          "raw_wound": extracted["Wound"],
          "wound": extracted["Wound"],
          "raw_trap": extracted["Trap"],
          "trap": extracted["Trap"],
          "raw_circuit_breaker": extracted["Circuit Breaker"],
          "circuit_breaker": extracted["Circuit Breaker"],
          "raw_reflex": extracted["Permanent Reflex"],
          "reflex": extracted["Permanent Reflex"],
          "socratic_probe": extracted["Socratic Probe"],
      }
      errors.extend(ScarCandidateValidator().validate(candidate))
      errors.extend(
          validate_socratic_probe(
              extracted["Socratic Probe"], scar_id="SCAR-HCI-0008"
          )
      )

  # 3. skills/makeflow/references/12_request_history_ledger.md
  r12_rel = "skills/makeflow/references/12_request_history_ledger.md"
  r12_text = files_map[r12_rel]
  for tok in ("SCAR-HCI-0008", "`PLANNER_RESPONSE`", "`tool_calls: []`", "`content`"):
    if tok not in r12_text:
      errors.append(f"{r12_rel} missing required GH-322 token '{tok}'")

  # 4. skills/makeflow/references/02_archaeology_and_planning.md
  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_text = files_map[r02_rel]
  t15_sec = (
      r02_text.split("## 1. Target 15:")[1].split("## 2. Target 20:")[0]
      if "## 1. Target 15:" in r02_text and "## 2. Target 20:" in r02_text
      else ""
  )
  for tok in ("SCAR-HCI-0008", "`content`", "`tool_calls: []`"):
    if tok not in t15_sec:
      errors.append(f"{r02_rel} Target 15 missing required GH-322 token '{tok}'")

  # 5. skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md
  bdd_rel = "skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md"
  bdd_text = files_map[bdd_rel]
  for tok in ("SCAR-HCI-0008", "`PLANNER_RESPONSE`", "`content`"):
    if tok not in bdd_text:
      errors.append(f"{bdd_rel} missing required GH-322 token '{tok}'")

  # 6. skills/makeflow/references/01_intake_and_branching.md
  r01_rel = "skills/makeflow/references/01_intake_and_branching.md"
  r01_text = files_map[r01_rel]
  mode_b_sec = (
      r01_text.split("### Mode B:")[1].split("### Local Ticket Store")[0]
      if "### Mode B:" in r01_text and "### Local Ticket Store" in r01_text
      else ""
  )
  for tok in ("SCAR-HCI-0008", "`content`", "`tool_calls: []`"):
    if tok not in mode_b_sec:
      errors.append(f"{r01_rel} Mode B missing required GH-322 token '{tok}'")

  return errors


class TestAskQuestionTwoClassAndContextContract(unittest.TestCase):
  """GH-322: Verifies two-class ask_question guidance, SCAR-HCI-0008, and Simple English parity."""

  def _load_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in ASK_QUESTION_TWO_CLASS_FILES:
      full = repo_path(rel)
      with open(full, "r", encoding="utf-8") as fh:
        loaded[rel] = fh.read()
    return loaded

  def test_live_repo_satisfies_ask_question_two_class_contract(self) -> None:
    """GH-322: Live repository rules, SCAR-HCI-0008, and reference manuals satisfy the contract."""
    errs = check_ask_question_two_class_and_context_contract(self._load_files())
    self.assertEqual(errs, [], f"GH-322 contract violations: {errs}")

  def test_negative_falsification_rejects_missing_tokens_and_simple_english_drift(
      self,
  ) -> None:
    """GH-322: Negative falsification catches dropped tokens, anatomy omissions, contractions, and long sentences."""
    base = self._load_files()
    self.assertEqual(check_ask_question_two_class_and_context_contract(base), [])

    mutations = (
        ("rules/AGENTS.md", "same step", "REMOVED_STEP"),
        ("rules/AGENTS.md", "SCAR-HCI-0008", "REMOVED-SCAR"),
        ("skills/makeflow/references/scars/tooling_and_hci.md", "`PLANNER_RESPONSE`", "`REMOVED_STEP`"),
        ("skills/makeflow/references/12_request_history_ledger.md", "SCAR-HCI-0008", "REMOVED-SCAR"),
        ("skills/makeflow/references/02_archaeology_and_planning.md", "SCAR-HCI-0008", "REMOVED-SCAR"),
        ("skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md", "SCAR-HCI-0008", "REMOVED-SCAR"),
        ("skills/makeflow/references/01_intake_and_branching.md", "SCAR-HCI-0008", "REMOVED-SCAR"),
    )
    for rel, token, repl in mutations:
      with self.subTest(file=rel, mutated=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        self.assertNotEqual(mut[rel], base[rel])
        errs = check_ask_question_two_class_and_context_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' mutated in {rel}, got: {errs}",
        )

    # Negative falsification for SCAR-HCI-0008 Four-Part Anatomy + Circuit Breaker fields (NBO-1)
    hci_rel = "skills/makeflow/references/scars/tooling_and_hci.md"
    for field in ("Wound", "Trap", "Circuit Breaker", "Permanent Reflex", "Socratic Probe"):
      with self.subTest(missing_scar_field=field):
        mut_field = dict(base)
        scar_sec = mut_field[hci_rel].split("### SCAR-HCI-0008")[1].split("### SCAR-")[0]
        replaced_sec = re.sub(
            rf"(?m)^-\s+\*\*{re.escape(field)}\*\*:.*$",
            "",
            scar_sec,
            count=1,
        )
        self.assertNotEqual(replaced_sec, scar_sec)
        mut_field[hci_rel] = mut_field[hci_rel].replace(scar_sec, replaced_sec, 1)
        errs = check_ask_question_two_class_and_context_contract(mut_field)
        self.assertTrue(
            any(f"**{field}**:" in e for e in errs),
            f"Expected rejection when SCAR-HCI-0008 '{field}' removed, got: {errs}",
        )

    mut_contraction = dict(base)
    mut_contraction["rules/AGENTS.md"] = mut_contraction["rules/AGENTS.md"].replace(
        "### 1.2 Pause Gates, Question Prompts, and Declaration Authority (SCAR-PROC-0102)\n",
        "### 1.2 Pause Gates, Question Prompts, and Declaration Authority (SCAR-PROC-0102)\n"
        "Don't omit option text.\n",
        1,
    )
    self.assertTrue(
        any(
            "contraction" in e
            for e in check_ask_question_two_class_and_context_contract(mut_contraction)
        )
    )

    mut_long_reflex = dict(base)
    mut_long_reflex[hci_rel] = mut_long_reflex[hci_rel].replace(
        "Never defer explanations until after `ask_question` returns.",
        "Always write an overly verbose procedural explanation stretching well past twenty words inside a single sentence so the procedural validator rejects it.",
        1,
    )
    errs_long = check_ask_question_two_class_and_context_contract(mut_long_reflex)
    self.assertTrue(
        any("20" in e or "word" in e.lower() for e in errs_long),
        f"Expected >20-word procedural rejection on SCAR-HCI-0008 reflex, got: {errs_long}",
    )


class TestWorkflowGateContracts(unittest.TestCase):
  """Unittest wrappers for pause gates, plan lifecycle, comment ingestion, volume triage, and guard denial contracts."""

  def test_human_declaration_authority_and_pause_gates(self) -> None:
    """Verifies all six human pause gates and self-approval bans (SCAR-PROC-0102)."""
    errors = validate_human_declaration_authority_and_pause_gates()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_plan_artifact_lifecycle_and_demotion(self) -> None:
    """Verifies plan artifact mirroring and demotion invariants (SCAR-PROC-0103)."""
    errors = validate_plan_artifact_lifecycle_and_demotion()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_comment_thread_ingestion_scar_proc_107(self) -> None:
    """Verifies full issue comment ingestion at Target 10 intake (SCAR-PROC-0107)."""
    errors = validate_comment_thread_ingestion_scar_proc_107()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_volume_triage_interview_scar_tool_16(self) -> None:
    """Verifies volume triage interview invariants (SCAR-TOOL-0016)."""
    errors = validate_volume_triage_interview_scar_tool_16()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_guard_denial_protocol_scar_proc_124(self) -> None:
    """Verifies black-box guard denial protocol invariants (SCAR-PROC-0124)."""
    errors = validate_guard_denial_protocol_scar_proc_124()
    self.assertEqual(errors, [], "\n".join(errors))


SYNC_PLAN_CONTRACT_FILES = (
    "rules/AGENTS.md",
    "skills/makeflow/SKILL.md",
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/03_tdd_and_code_quality.md",
    "docs/usage.md",
)


def check_sync_plan_and_write_once_contract(
    files_by_relpath: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-609 write-once plan sync and SCAR-PROC-0160 supervisor read guidance.

  Args:
    files_by_relpath: Optional in-memory map of repo-relative paths to contents.
    repo_root: Optional repository root directory override.

  Returns:
    List of diagnostic error strings (empty when all GH-609 plan contracts hold).
  """
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if files_by_relpath is not None:
    files_map = dict(files_by_relpath)
  else:
    for rel in SYNC_PLAN_CONTRACT_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as fh:
          files_map[rel] = fh.read()
  if errs:
    return errs

  agents_rel = "rules/AGENTS.md"
  sec11 = _extract_markdown_h3_section(files_map[agents_rel], "### 1.1 ")
  sec14 = _extract_markdown_h3_section(files_map[agents_rel], "### 1.4 ")
  for tok in ("sync-plan", "<brain>/plan.md", "edit_file", ".workflow/state/20_plan.md"):
    if tok not in sec11:
      errs.append(f"{agents_rel} Section 1.1 missing '{tok}'")
  for tok in ("/compact", "resume"):
    if tok not in sec14.lower():
      errs.append(f"{agents_rel} Section 1.4 missing '{tok}' for SCAR-PROC-0160")
  errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.1]", sec11))
  errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.4]", sec14))

  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  if "<brain>" in skill_text or "<brain/" in skill_text:
    errs.append(f"{skill_rel} must remain platform-neutral without '<brain>'")
  if len(skill_text.encode("utf-8")) > 24576:
    errs.append(f"{skill_rel} exceeds 24,576-byte budget")
  if "sync-plan" not in skill_text:
    errs.append(f"{skill_rel} must document 'sync-plan'")
  if "/compact" not in skill_text:
    errs.append(f"{skill_rel} Target 30 must document '/compact' full plan read rule")

  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_text = files_map[r02_rel]
  for tok in ("sync-plan", "<brain>/plan.md", "edit_file", "OpenCode"):
    if tok not in r02_text:
      errs.append(f"{r02_rel} missing '{tok}'")

  r03_rel = "skills/makeflow/references/03_tdd_and_code_quality.md"
  r03_text = files_map[r03_rel]
  for tok in ("/compact", "resume"):
    if tok not in r03_text.lower():
      errs.append(f"{r03_rel} missing '{tok}' for SCAR-PROC-0160")

  usage_rel = "docs/usage.md"
  if "sync-plan" not in files_map[usage_rel]:
    errs.append(f"{usage_rel} missing 'sync-plan'")

  return errs


class TestSyncPlanWriteOnceContract(unittest.TestCase):
  """Contract and negative falsification tests for GH-609 sync-plan docs."""

  def test_live_repo_sync_plan_write_once_contract(self) -> None:
    """Verifies live rules, SKILL.md, manuals, and docs satisfy GH-609."""
    self.assertEqual(check_sync_plan_and_write_once_contract(), [])

  def test_negative_falsification_rejects_missing_sync_plan_or_brain_in_skill(
      self,
  ) -> None:
    """Mutating required sync-plan tokens or adding <brain> to SKILL.md fails."""
    base = {}
    for rel in SYNC_PLAN_CONTRACT_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        base[rel] = fh.read()
    self.assertEqual(check_sync_plan_and_write_once_contract(base), [])

    mutations = (
        ("rules/AGENTS.md", "sync-plan", "REMOVED_SYNC"),
        ("skills/makeflow/SKILL.md", "sync-plan", "REMOVED_SYNC"),
        ("skills/makeflow/references/02_archaeology_and_planning.md", "sync-plan", "REMOVED_SYNC"),
        ("skills/makeflow/references/03_tdd_and_code_quality.md", "/compact", "/removed"),
        ("docs/usage.md", "sync-plan", "REMOVED_SYNC"),
    )
    for rel, token, repl in mutations:
      with self.subTest(file=rel, token=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        self.assertNotEqual(mut[rel], base[rel])
        errs = check_sync_plan_and_write_once_contract(mut)
        self.assertTrue(any(rel in e for e in errs), errs)

    mut_brain = dict(base)
    mut_brain["skills/makeflow/SKILL.md"] += "\nWrite <brain>/plan.md.\n"
    self.assertTrue(
        any("<brain>" in e for e in check_sync_plan_and_write_once_contract(mut_brain))
    )


if __name__ == "__main__":
  unittest.main()

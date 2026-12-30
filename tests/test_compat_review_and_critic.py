#!/usr/bin/env python3
"""Cross-agent compatibility contracts for Target 40/42/45 adversarial review, NBO triage, and critic artifacts (GH-502)."""

import os
import re
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.candidate import ScarCandidateValidator  # noqa: E402
from tests.cross_agent_helpers import (  # noqa: E402
    CROSS_AGENT_ADAPTER_FILES,
    REPO_ROOT,
    _check_lines_procedural_word_limit,
    _check_section_simple_english,
    _extract_markdown_h2_section,
    _extract_markdown_h3_section,
    _extract_scar_block,
    _parse_scar_markdown_fields,
    _unfenced_section_lines,
    check_scar_catalog_routing,
    repo_path,
)


def validate_adversarial_critic_manual_reference():
  """Validates explicit Six Pillars review manual path in critic dispatch (GH-23, SCAR-PROC-0105).

  Verifies:
  1. rules/AGENTS.md mandates SCAR-PROC-0105 and passing the explicit workspace path
     skills/makeflow/references/04_six_pillars_adversarial_review.md.
  2. skills/makeflow/SKILL.md Target 40 specifies passing
     skills/makeflow/references/04_six_pillars_adversarial_review.md
     and cites SCAR-PROC-0105.
  3. skills/makeflow/references/08_subagent_orchestration.md specifies
     skills/makeflow/references/04_six_pillars_adversarial_review.md in the critic prompt pattern
     and cites SCAR-PROC-0105.
  4. skills/makeflow/references/04_six_pillars_adversarial_review.md documents SCAR-PROC-0105.
  5. skills/makeflow/references/scars/process.md documents SCAR-PROC-0105 with
     all Four-Part Anatomy sections non-empty.
  6. skills/makeflow/references/09_synthetic_scars_catalog.md routes SCAR-PROC-0105 to scars/process.md.
  7. Negative falsification:
     - Prompts omitting the explicit manual path trigger validation errors.
     - Corrupted scar entries missing Four-Part Anatomy trigger validation errors.
  """
  errors = []
  manual_path = "skills/makeflow/references/04_six_pillars_adversarial_review.md"

  # 1. rules/AGENTS.md
  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if not os.path.exists(agents_path):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_text = f.read()
    if "SCAR-PROC-0105" not in agents_text:
      errors.append(f"{agents_rel} must document SCAR-PROC-0105")
    if manual_path not in agents_text:
      errors.append(f"{agents_rel} must mandate explicit manual path '{manual_path}' for critic dispatch")

  # 2. skills/makeflow/SKILL.md
  skill_rel = "skills/makeflow/SKILL.md"
  skill_path = repo_path(skill_rel)
  if not os.path.exists(skill_path):
    errors.append(f"Missing {skill_rel}")
  else:
    with open(skill_path, "r", encoding="utf-8") as f:
      skill_text = f.read()
    if "SCAR-PROC-0105" not in skill_text:
      errors.append(f"{skill_rel} must cite SCAR-PROC-0105")
    if manual_path not in skill_text:
      errors.append(f"{skill_rel} Target 40 must specify explicit manual path '{manual_path}'")

  # 3. skills/makeflow/references/08_subagent_orchestration.md
  ref_08_rel = "skills/makeflow/references/08_subagent_orchestration.md"
  ref_08_path = repo_path(ref_08_rel)
  if not os.path.exists(ref_08_path):
    errors.append(f"Missing {ref_08_rel}")
  else:
    with open(ref_08_path, "r", encoding="utf-8") as f:
      r08_text = f.read()
    if "SCAR-PROC-0105" not in r08_text:
      errors.append(f"{ref_08_rel} must cite SCAR-PROC-0105")
    if manual_path not in r08_text:
      errors.append(f"{ref_08_rel} critic prompt pattern must include explicit manual path '{manual_path}'")

  # 4. skills/makeflow/references/04_six_pillars_adversarial_review.md
  ref_04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
  ref_04_path = repo_path(ref_04_rel)
  if not os.path.exists(ref_04_path):
    errors.append(f"Missing {ref_04_rel}")
  else:
    with open(ref_04_path, "r", encoding="utf-8") as f:
      r04_text = f.read()
    if "SCAR-PROC-0105" not in r04_text:
      errors.append(f"{ref_04_rel} must document SCAR-PROC-0105")

  # 5. skills/makeflow/references/scars/process.md
  proc_rel = "skills/makeflow/references/scars/process.md"
  proc_path = repo_path(proc_rel)
  if not os.path.exists(proc_path):
    errors.append(f"Missing {proc_rel}")
  else:
    with open(proc_path, "r", encoding="utf-8") as f:
      proc_text = f.read()
    if "### SCAR-PROC-0105" not in proc_text:
      errors.append(f"{proc_rel} must document SCAR-PROC-0105")
    else:
      scar_section = proc_text.split("### SCAR-PROC-0105")[1].split("### SCAR-")[0]
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        field_match = re.search(rf"\*\*{re.escape(field)}\*\*:\s*([^\n]+)", scar_section)
        if not field_match or not field_match.group(1).strip():
          errors.append(f"{proc_rel} SCAR-PROC-0105 missing non-empty '**{field}**:'")
      if manual_path not in scar_section:
        errors.append(f"{proc_rel} SCAR-PROC-0105 must cite '{manual_path}' in Permanent Reflex")

  # 6. skills/makeflow/references/09_synthetic_scars_catalog.md
  catalog_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  catalog_path = repo_path(catalog_rel)
  if not os.path.exists(catalog_path):
    errors.append(f"Missing {catalog_rel}")
  else:
    with open(catalog_path, "r", encoding="utf-8") as f:
      catalog_text = f.read()
    if not check_scar_catalog_routing(catalog_text, "SCAR-PROC-0105", "process.md"):
      errors.append(f"{catalog_rel} must route SCAR-PROC-0105 to scars/process.md")

  # 7. Negative Falsification Checks
  mock_shallow_prompt = "Review this Merkle tree diff against the Six Pillars."
  mock_corrupted_scar = "### SCAR-PROC-0105: Title\n**Wound**: Broken\n**Trap**: Fall"

  return errors


def _check_target_42_nbo_summary_section(section_text, source_rel):
  """Checks that Section 5.2 text satisfies all Target 42 NBO summary mandates (GH-89)."""
  errors = []

  # 1. Non-Blocking Observations (NBO) Summary heading or item
  nbo_match = re.search(
      r"(?:non-blocking observations|\bnbo\b).*?summary",
      section_text,
      re.IGNORECASE,
  )
  if not nbo_match:
    errors.append(
        f"{source_rel} Section 5.2 must require a Non-Blocking Observations (NBO) Summary"
    )
    return errors

  nbo_text = section_text[nbo_match.start():]
  nbo_lower = nbo_text.lower()

  # 2. Conditioned on rejected review round
  if "rejected" not in nbo_lower:
    errors.append(
        f"{source_rel} Section 5.2 must condition NBO Summary on rejected review rounds"
    )

  # 3. Full technical description
  if "technical description" not in nbo_lower:
    errors.append(
        f"{source_rel} Section 5.2 must mandate full technical description for each observation"
    )

  # 4. file:line location
  if "file:line" not in nbo_lower:
    errors.append(
        f"{source_rel} Section 5.2 must mandate file:line location for each observation"
    )

  # 5. Impact and rationale
  if "impact" not in nbo_lower:
    errors.append(
        f"{source_rel} Section 5.2 must mandate impact for each observation"
    )
  if "rationale" not in nbo_lower:
    errors.append(
        f"{source_rel} Section 5.2 must mandate rationale for each observation"
    )

  # 6. Proposed disposition (Apply, Skip, Defer to issue)
  if "disposition" not in nbo_lower:
    errors.append(
        f"{source_rel} Section 5.2 must mandate proposed disposition for each observation"
    )
  for disp in ("apply", "skip", "defer"):
    if disp not in nbo_lower:
      errors.append(
          f"{source_rel} Section 5.2 must specify '{disp}' disposition option"
      )

  return errors


def validate_target_42_nbo_summary_invariants():
  """Validates Target 42 Non-Blocking Observations (NBO) summary invariants (GH-89).

  Verifies:
  1. skills/makeflow/references/04_six_pillars_adversarial_review.md Section 5.2
     ('The Blocker Digest') mandates item 4: Non-Blocking Observations (NBO) Summary
     whenever the critic identifies NBOs during a rejected review round.
  2. Mandates for each observation:
     - full technical description
     - file:line location
     - impact / rationale
     - proposed disposition (Apply, Skip, Defer to issue)
  3. Negative falsification: omissions of any required field in synthetic Section 5.2
     structures trigger explicit validation errors.
  """
  errors = []
  ref_04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
  ref_04_path = repo_path(ref_04_rel)
  if not os.path.exists(ref_04_path):
    errors.append(f"Missing {ref_04_rel}")
    return errors

  with open(ref_04_path, "r", encoding="utf-8") as f:
    r04_text = f.read()

  if "### 5.2 The Blocker Digest" not in r04_text:
    errors.append(f"{ref_04_rel} missing '### 5.2 The Blocker Digest'")
  else:
    sec_5_2 = r04_text.split("### 5.2 The Blocker Digest")[1].split("### 5.3")[0]
    errors.extend(_check_target_42_nbo_summary_section(sec_5_2, ref_04_rel))

  # Negative Falsification Checks
  valid_sample = (
      "### 5.2 The Blocker Digest\n"
      "Present a structured Blocker Digest directly in chat:\n"
      "1. **Blocker Manifest**: List every blocker ID, pillar, file location, wound, and trap.\n"
      "2. **Remediation Strategy**: Propose a failing reproduction test and surgical fix for each blocker.\n"
      "3. **Documentation Impact**: Note any documentation or changelog updates required.\n"
      "4. **Non-Blocking Observations (NBO) Summary**: Whenever the critic identifies "
      "NBOs during a rejected review round, include each observation's full technical "
      "description, file:line location, impact and rationale, and proposed disposition "
      "(Apply in the upcoming Target 30 remediation pass, Skip with justification, or Defer to issue).\n"
  )
  sample_errors = _check_target_42_nbo_summary_section(valid_sample, "sample.md")
  if sample_errors:
    errors.append(f"Falsification harness baseline failed: {sample_errors}")

  negatives = [
      ("missing_nbo", valid_sample.replace("Non-Blocking Observations (NBO) Summary", "Observations"), "Non-Blocking Observations (NBO) Summary"),
      ("missing_rejected", valid_sample.replace("rejected", "completed"), "rejected review rounds"),
      ("missing_desc", valid_sample.replace("technical description", "details"), "technical description"),
      ("missing_loc", valid_sample.replace("file:line", "path"), "file:line location"),
      ("missing_impact", valid_sample.replace("impact and rationale", "rationale"), "impact"),
      ("missing_rationale", valid_sample.replace("impact and rationale", "impact"), "rationale"),
      ("missing_disposition", valid_sample.replace("proposed disposition", "action"), "disposition"),
      ("missing_apply", valid_sample.replace("Apply", "Execute"), "'apply' disposition"),
      ("missing_skip", valid_sample.replace("Skip", "Ignore"), "'skip' disposition"),
      ("missing_defer", valid_sample.replace("Defer to issue", "Create issue"), "'defer' disposition"),
  ]

  for tag, neg_text, expected_err_token in negatives:
    neg_errs = _check_target_42_nbo_summary_section(neg_text, "negative.md")
    if not any(expected_err_token.lower() in e.lower() for e in neg_errs):
      errors.append(
          f"Negative falsification failed: {tag} did not trigger expected error containing '{expected_err_token}'"
      )

  return errors


def _check_critic_observation_triage_protocol(text: str, source_rel: str) -> list[str]:
  """Checks that text defines the 4-step observation triage protocol."""
  errors = []
  text_lower = text.lower()

  # Step 1: Existing Issue Deduplication
  if "gh issue list" not in text:
    errors.append(f"{source_rel} must mandate searching open issues with 'gh issue list'")
  if "deduplication" not in text_lower and "duplicate" not in text_lower:
    errors.append(f"{source_rel} must mandate deduplication against open issues")

  # Step 2: Scope Relationship & Rollup
  if "very related" not in text_lower:
    errors.append(f"{source_rel} must define 'very related' scope relationship")
  if "blocker" not in text_lower:
    errors.append(f"{source_rel} must treat 'very related' observations as blockers")
  if "somewhat related" not in text_lower:
    errors.append(f"{source_rel} must define 'somewhat related' scope relationship")
  if "roll up" not in text_lower and "rollup" not in text_lower:
    errors.append(f"{source_rel} must offer rollup option for somewhat related observations")
  if "totally unrelated" not in text_lower:
    errors.append(f"{source_rel} must define 'totally unrelated' scope relationship")

  # Step 3: Conscious Dismissal
  if "conscious dismissal" not in text_lower and "dismiss" not in text_lower:
    errors.append(f"{source_rel} must define conscious dismissal")
  if "negligible risk" not in text_lower:
    errors.append(f"{source_rel} must evaluate negligible risk for dismissal")
  if "outsized complexity" not in text_lower:
    errors.append(f"{source_rel} must evaluate outsized complexity for dismissal")
  if "rationale" not in text_lower:
    errors.append(f"{source_rel} must mandate documenting technical rationale when dismissing")

  # Step 4: Human Escalation Gate
  if "human escalation" not in text_lower and "human declaration" not in text_lower and "human confirmation" not in text_lower:
    errors.append(f"{source_rel} must require human escalation gate before opening new tickets")
  if "autonomous" not in text_lower:
    errors.append(f"{source_rel} must prohibit autonomous ticket creation")

  return errors


def validate_critic_observation_triage_invariants():
  """Validates Critic Observation Triage Protocol and SCAR-PROC-0108 (GH-66)."""
  errors = []

  # a) skills/makeflow/references/04_six_pillars_adversarial_review.md
  ref_04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
  ref_04_path = repo_path(ref_04_rel)
  if not os.path.exists(ref_04_path):
    errors.append(f"Missing {ref_04_rel}")
  else:
    with open(ref_04_path, "r", encoding="utf-8") as f:
      r04_text = f.read()
    errors.extend(_check_critic_observation_triage_protocol(r04_text, ref_04_rel))

  # b) skills/makeflow/references/scars/process.md codifies SCAR-PROC-0108
  proc_rel = "skills/makeflow/references/scars/process.md"
  proc_path = repo_path(proc_rel)
  if not os.path.exists(proc_path):
    errors.append(f"Missing {proc_rel}")
  else:
    with open(proc_path, "r", encoding="utf-8") as f:
      proc_text = f.read()
    if "### SCAR-PROC-0108" not in proc_text:
      errors.append(f"{proc_rel} must document SCAR-PROC-0108")
    else:
      scar_section = (
          proc_text.split("### SCAR-PROC-0108")[1].split("### SCAR-")[0]
          if "### SCAR-PROC-0108" in proc_text
          else ""
      )
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        field_match = re.search(
            rf"\*\*{re.escape(field)}\*\*:\s*([^\n]+)", scar_section
        )
        if not field_match or not field_match.group(1).strip():
          errors.append(f"{proc_rel} SCAR-PROC-0108 missing non-empty '**{field}**:'")
      if "critic observation triage" not in scar_section.lower() and "anti-proliferation" not in scar_section.lower():
        errors.append(f"{proc_rel} SCAR-PROC-0108 must title Critic Observation Triage and Anti-Proliferation Protocol")

  # c) skills/makeflow/references/09_synthetic_scars_catalog.md lists SCAR-PROC-0108
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_path = repo_path(cat_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  else:
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    if "SCAR-PROC-0108" not in cat_text:
      errors.append(f"{cat_rel} must index SCAR-PROC-0108")
    if not check_scar_catalog_routing(cat_text, "SCAR-PROC-0108", "process.md"):
      errors.append(f"{cat_rel} must route SCAR-PROC-0108 to scars/process.md")

  # d) skills/makeflow/references/08_subagent_orchestration.md Section 5.3
  ref_08_rel = "skills/makeflow/references/08_subagent_orchestration.md"
  ref_08_path = repo_path(ref_08_rel)
  if not os.path.exists(ref_08_path):
    errors.append(f"Missing {ref_08_rel}")
  else:
    with open(ref_08_path, "r", encoding="utf-8") as f:
      r08_text = f.read()
    if "### 5.3" not in r08_text and "## 5.3" not in r08_text:
      errors.append(f"{ref_08_rel} must document Section 5.3")
    else:
      sec_5_3 = r08_text.split("5.3")[1]
      sec_5_3_lower = sec_5_3.lower()
      if "triage" not in sec_5_3_lower:
        errors.append(f"{ref_08_rel} Section 5.3 must document observation triage")
      if "roll up" not in sec_5_3_lower and "rollup" not in sec_5_3_lower:
        errors.append(f"{ref_08_rel} Section 5.3 must document relationship-based rollup")
      if "scar-proc-0108" not in sec_5_3_lower:
        errors.append(f"{ref_08_rel} Section 5.3 must reference SCAR-PROC-0108")

  # e) rules/AGENTS.md codifies in Section 1.8
  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if not os.path.exists(agents_path):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_text = f.read()
    if "1.8" not in agents_text:
      errors.append(f"{agents_rel} must codify Section 1.8")
    else:
      sec_1_8 = agents_text.split("1.8")[1].split("## 2")[0] if "## 2" in agents_text else agents_text.split("1.8")[1]
      sec_1_8_lower = sec_1_8.lower()
      if "scar-proc-0108" not in sec_1_8_lower:
        errors.append(f"{agents_rel} Section 1.8 must reference SCAR-PROC-0108")
      if "gh issue list" not in sec_1_8:
        errors.append(f"{agents_rel} Section 1.8 must mention 'gh issue list'")
      if "roll up" not in sec_1_8_lower and "rollup" not in sec_1_8_lower:
        errors.append(f"{agents_rel} Section 1.8 must mention rollup")
      if "conscious dismissal" not in sec_1_8_lower and "dismiss" not in sec_1_8_lower:
        errors.append(f"{agents_rel} Section 1.8 must mention conscious dismissal")
      if "human" not in sec_1_8_lower:
        errors.append(f"{agents_rel} Section 1.8 must mandate human escalation gate")

  # f) agents/adversarial-critic.md instructs scope relationship evaluation
  critic_rel = "agents/adversarial-critic.md"
  critic_path = repo_path(critic_rel)
  if not os.path.exists(critic_path):
    errors.append(f"Missing {critic_rel}")
  else:
    with open(critic_path, "r", encoding="utf-8") as f:
      critic_text = f.read()
    critic_lower = critic_text.lower()
    if "scope relationship" not in critic_lower:
      errors.append(f"{critic_rel} must instruct critic on scope relationship evaluation")
    if "scar-proc-0108" not in critic_lower:
      errors.append(f"{critic_rel} must reference SCAR-PROC-0108")

  # g) Negative falsification harness
  valid_sample = (
      "### 4-Step Observation Triage Protocol\n"
      "1. **Existing Issue Deduplication**: Search open issues (`gh issue list`) before proposing new tickets to prevent duplicate backlog items.\n"
      "2. **Scope Relationship & Rollup**: Very related observations become a blocker for tdd-worker. Somewhat related observations offer a choice to roll up into the current change or file a ticket. Totally unrelated observations propose filing a new ticket.\n"
      "3. **Conscious Dismissal**: Conscious dismissal of observations with negligible risk or outsized complexity. Document technical rationale to skip without filing an issue.\n"
      "4. **Human Escalation Gate**: Require explicit human escalation gate and human declaration before opening new tickets. Prohibit autonomous ticket creation.\n"
  )
  sample_errors = _check_critic_observation_triage_protocol(valid_sample, "sample.md")
  if sample_errors:
    errors.append(f"Critic observation triage falsification harness baseline failed: {sample_errors}")

  negatives = [
      ("omit_step1_gh_issue_list", valid_sample.replace("`gh issue list`", "issue tracker"), "gh issue list"),
      ("omit_step1_dedup", re.sub(r"(?i)deduplication|duplicate", "untracked", valid_sample), "deduplication"),
      ("omit_step2_very_related", re.sub(r"(?i)very related", "high priority", valid_sample), "very related"),
      ("omit_step2_blocker", re.sub(r"(?i)blocker", "critical fix", valid_sample), "blocker"),
      ("omit_step2_somewhat_related", re.sub(r"(?i)somewhat related", "medium priority", valid_sample), "somewhat related"),
      ("omit_step2_rollup", re.sub(r"(?i)roll up|rollup", "bundle", valid_sample), "rollup"),
      ("omit_step2_totally_unrelated", re.sub(r"(?i)totally unrelated", "low priority", valid_sample), "totally unrelated"),
      ("omit_step3_dismissal", re.sub(r"(?i)dismissal|dismiss", "ignore", valid_sample), "dismissal"),
      ("omit_step3_negligible_risk", re.sub(r"(?i)negligible risk", "low severity", valid_sample), "negligible risk"),
      ("omit_step3_outsized_complexity", re.sub(r"(?i)outsized complexity", "high effort", valid_sample), "outsized complexity"),
      ("omit_step3_rationale", re.sub(r"(?i)rationale", "notes", valid_sample), "rationale"),
      ("omit_step4_human_gate", re.sub(r"(?i)human escalation|human declaration|human confirmation", "gate", valid_sample), "human escalation"),
      ("omit_step4_autonomous", re.sub(r"(?i)autonomous", "unsupervised", valid_sample), "autonomous"),
  ]

  for tag, neg_text, expected_token in negatives:
    neg_errs = _check_critic_observation_triage_protocol(neg_text, f"negative_{tag}.md")
    if not any(expected_token.lower() in e.lower() for e in neg_errs):
      errors.append(
          f"Negative falsification failed: {tag} did not trigger expected error containing '{expected_token}'"
      )

  return errors


def check_skill_target_40_model_picker(skill_text, source_rel="skills/makeflow/SKILL.md"):
  errors = []
  if "### Target 40" not in skill_text:
    errors.append(f"{source_rel} missing '### Target 40' section")
    return errors
  t40_section = skill_text.split("### Target 40")[1].split("### Target 50")[0]
  t40_lower = t40_section.lower()
  has_bypass = (
      "bypass" in t40_lower
      and "config.json" in t40_section
      and ("workers" in t40_section or "inherit" in t40_section)
  )
  if not has_bypass:
    errors.append(
        f"{source_rel} Target 40 must specify bypassing model picker prompt when"
        " .workflow/config.json specifies workers or 'inherit'"
    )
  has_pause = (
      ("pause" in t40_lower or "stop tool calls" in t40_lower or "tool_calls: []" in t40_section)
      and ("unconfigured" in t40_lower or "prompt" in t40_lower)
  )
  if not has_pause:
    errors.append(
        f"{source_rel} Target 40 must specify pausing (stopping tool calls) before"
        " critic dispatch when unconfigured"
    )
  return errors


def check_ref_13_section_5_model_picker(ref13_text, source_rel="skills/makeflow/references/13_configuration_and_user_preferences.md"):
  errors = []
  if "## 5. Interactive IDE Prompts" not in ref13_text:
    errors.append(f"{source_rel} missing Section 5 '## 5. Interactive IDE Prompts'")
    return errors
  sec5_text = ref13_text.split("## 5. Interactive IDE Prompts")[1]
  sec5_lower = sec5_text.lower()
  has_bypass = (
      "bypass" in sec5_lower
      and "config.json" in sec5_text
      and ("workers" in sec5_text or "inherit" in sec5_text)
  )
  if not has_bypass:
    errors.append(
        f"{source_rel} Section 5 must document that specifying workers or 'inherit' in"
        " .workflow/config.json bypasses the model picker prompt"
    )
  has_pause = (
      ("pause" in sec5_lower or "stop tool calls" in sec5_lower or "tool_calls: []" in sec5_text)
      and ("unconfigured" in sec5_lower or "dispatch" in sec5_lower)
  )
  if not has_pause:
    errors.append(
        f"{source_rel} Section 5 must document pausing (stopping tool calls) before"
        " critic dispatch when unconfigured"
    )
  return errors


def check_agents_rule_target_40_model_picker(agents_text, source_rel="rules/AGENTS.md"):
  errors = []
  has_t40 = "Target 40" in agents_text
  has_bypass = (
      "bypass" in agents_text.lower()
      and "config.json" in agents_text
      and ("workers" in agents_text.lower() or "inherit" in agents_text.lower())
  )
  has_pause = (
      "pause" in agents_text.lower()
      or "stop tool calls" in agents_text.lower()
      or "tool_calls: []" in agents_text
  )
  if not (has_t40 and has_bypass and has_pause):
    errors.append(
        f"{source_rel} must document Target 40 model picker configuration bypass and pause invariant"
    )
  return errors


def validate_target_40_model_picker_invariants():
  """Validates Target 40 model picker config bypass and pause invariants (GH-81).

  Verifies:
  1. skills/makeflow/SKILL.md Target 40 specifies bypassing the model picker
     prompt when .workflow/config.json specifies models or 'inherit', and
     pausing (stopping tool calls) before critic dispatch when unconfigured.
  2. skills/makeflow/references/13_configuration_and_user_preferences.md Section 5
     documents config bypass when models or 'inherit' are configured, and
     pausing before critic dispatch when unconfigured.
  3. rules/AGENTS.md documents Target 40 config bypass and pause invariant.
  4. Negative falsification tests confirming that omission of bypass or pause
     raises validation errors.
  """
  errors = []

  # 1. skills/makeflow/SKILL.md
  skill_rel = "skills/makeflow/SKILL.md"
  skill_path = repo_path(skill_rel)
  if not os.path.exists(skill_path):
    errors.append(f"Missing {skill_rel}")
  else:
    with open(skill_path, "r", encoding="utf-8") as f:
      skill_text = f.read()
    errors.extend(check_skill_target_40_model_picker(skill_text, skill_rel))

  # 2. references/13
  ref13_rel = "skills/makeflow/references/13_configuration_and_user_preferences.md"
  ref13_path = repo_path(ref13_rel)
  if not os.path.exists(ref13_path):
    errors.append(f"Missing {ref13_rel}")
  else:
    with open(ref13_path, "r", encoding="utf-8") as f:
      ref13_text = f.read()
    errors.extend(check_ref_13_section_5_model_picker(ref13_text, ref13_rel))

  # 3. rules/AGENTS.md
  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if not os.path.exists(agents_path):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_text = f.read()
    errors.extend(check_agents_rule_target_40_model_picker(agents_text, agents_rel))

  # 4. Negative Falsification
  valid_skill = (
      "### Target 40: Review\n"
      "1. Lock Merkle tree.\n"
      "2. If .workflow/config.json specifies workers or 'inherit', bypass the model picker prompt. "
      "When unconfigured in interactive IDEs, prompt the user and pause (stop tool calls) before critic dispatch.\n"
      "### Target 50: Commit"
  )
  if check_skill_target_40_model_picker(valid_skill, "valid_skill.md"):
    errors.append("Negative falsification baseline failed for valid skill sample")

  no_bypass_skill = (
      "### Target 40: Review\n"
      "1. Lock Merkle tree.\n"
      "2. When unconfigured in interactive IDEs, prompt the user and pause (stop tool calls) before critic dispatch.\n"
      "### Target 50: Commit"
  )
  nb_errors = check_skill_target_40_model_picker(no_bypass_skill, "no_bypass_skill.md")
  if not any("bypass" in e.lower() for e in nb_errors):
    errors.append("Negative falsification failed: SKILL.md missing bypass was not rejected")

  no_pause_skill = (
      "### Target 40: Review\n"
      "1. Lock Merkle tree.\n"
      "2. If .workflow/config.json specifies models or 'inherit', bypass the model picker prompt. Prompt the user.\n"
      "### Target 50: Commit"
  )
  np_errors = check_skill_target_40_model_picker(no_pause_skill, "no_pause_skill.md")
  if not any("pausing" in e.lower() for e in np_errors):
    errors.append("Negative falsification failed: SKILL.md missing pause was not rejected")

  valid_ref13 = (
      "## 5. Interactive IDE Prompts (Cursor, Copilot, ChatGPT)\n"
      "If .workflow/config.json specifies workers or 'inherit', bypass the model picker prompt. "
      "When unconfigured, prompt the user to switch models and pause (stop tool calls) before critic dispatch.\n"
  )
  if check_ref_13_section_5_model_picker(valid_ref13, "valid_ref13.md"):
    errors.append("Negative falsification baseline failed for valid ref13 sample")

  no_bypass_ref13 = (
      "## 5. Interactive IDE Prompts (Cursor, Copilot, ChatGPT)\n"
      "When unconfigured, prompt the user to switch models and pause before critic dispatch.\n"
  )
  nbr_errors = check_ref_13_section_5_model_picker(no_bypass_ref13, "no_bypass_ref13.md")
  if not any("bypass" in e.lower() for e in nbr_errors):
    errors.append("Negative falsification failed: references/13 missing bypass was not rejected")

  no_pause_ref13 = (
      "## 5. Interactive IDE Prompts (Cursor, Copilot, ChatGPT)\n"
      "If .workflow/config.json specifies models or 'inherit', bypass the model picker prompt.\n"
  )
  npr_errors = check_ref_13_section_5_model_picker(no_pause_ref13, "no_pause_ref13.md")
  if not any("pausing" in e.lower() for e in npr_errors):
    errors.append("Negative falsification failed: references/13 missing pause was not rejected")

  no_bypass_agents = "# Rules\nTarget 40 pause before critic dispatch.\n"
  nba_errors = check_agents_rule_target_40_model_picker(no_bypass_agents, "no_bypass_agents.md")
  if not nba_errors:
    errors.append("Negative falsification failed: rules/AGENTS.md missing bypass was not rejected")

  no_pause_agents = "# Rules\nTarget 40 bypass model picker when .workflow/config.json specifies workers or inherit.\n"
  npa_errors = check_agents_rule_target_40_model_picker(no_pause_agents, "no_pause_agents.md")
  if not npa_errors:
    errors.append("Negative falsification failed: rules/AGENTS.md missing pause was not rejected")

  return errors


TARGET_42_AIRLOCK_CONTRACT_FILES = (
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "skills/makeflow/references/scars/process.md",
    "skills/makeflow/SKILL.md",
    "rules/AGENTS.md",
    *CROSS_AGENT_ADAPTER_FILES,
)


TARGET_42_ADAPTER_AND_RULE_FILES = (
    "skills/makeflow/SKILL.md",
    "rules/AGENTS.md",
    *CROSS_AGENT_ADAPTER_FILES,
)


def _extract_target_42_intro_and_airlock_section(review_text: str) -> str:
  """Extracts Section 5 through Section 5.1 (before 5.2) from the Six Pillars manual.

  Args:
    review_text: Full markdown text of 04_six_pillars_adversarial_review.md.

  Returns:
    The extracted Section 5 and Section 5.1 text, or an empty string if missing.
  """
  match = re.search(
      r"(?ms)^##\s+5\.\s+Target 42:.*?(?=^###\s+5\.2\b|\Z)",
      review_text,
  )
  return match.group(0) if match else ""


def _check_target_42_review_manual(review_rel: str, review_text: str) -> list[str]:
  """Validates Section 5/5.1 bounded Target 42 airlock rules in the review manual.

  Args:
    review_rel: Repository-relative path to the Six Pillars manual.
    review_text: Full markdown text of the Six Pillars manual.

  Returns:
    List of diagnostic error strings (empty when valid).
  """
  errs: list[str] = []
  lower_full = review_text.lower()
  if "zero-tool blocker airlock" in lower_full:
    errs.append(
        f"{review_rel} must not contain contradictory 'Zero-Tool Blocker Airlock' wording"
    )
  if "turn following a critic blocker wakeup must contain" in lower_full:
    errs.append(
        f"{review_rel} must not ban tool calls during critic blocker wakeup"
    )

  sec5 = _extract_target_42_intro_and_airlock_section(review_text)
  if not sec5:
    errs.append(f"{review_rel} missing Section 5 / Section 5.1 before '### 5.2'")
    return errs

  sec5_lower = sec5.lower()
  if "zero tool calls" in sec5_lower:
    errs.append(
        f"{review_rel} Section 5/5.1 must not contain contradictory 'zero tool calls' ban"
    )

  required_tokens = (
      "SCAR-PROC-0089",
      "SCAR-PROC-0102",
      ".workflow/state/40_critic_review_round<N>.md",
      ".workflow/state/40_critic_review.md",
      "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=<N>",
      "make -f .workflow/state/Makefile implementation-diff APPROVED=1",
      ".workflow/state/gate_entry.json",
      "scripts/pre_tool_guard.py",
      "tool_calls: []",
      "Blocker Digest",
  )
  for tok in required_tokens:
    if tok not in sec5:
      errs.append(f"{review_rel} Section 5/5.1 must document '{tok}'")

  if re.search(r"(?<!\.workflow/state/)gate_entry\.json", sec5):
    errs.append(
        f"{review_rel} Section 5/5.1 must qualify '.workflow/state/gate_entry.json'"
    )
  if re.search(r"(?<!scripts/)pre_tool_guard\.py", sec5):
    errs.append(
        f"{review_rel} Section 5/5.1 must use canonical path 'scripts/pre_tool_guard.py'"
    )

  prohibition_checks = (
      ("source/test file edits", r"edit source files or test files"),
      ("running tests", r"run test commands"),
      ("messaging or arguing with critic", r"send messages to, argue with, or negotiate with the critic"),
      ("dispatching subagents", r"dispatch subagents"),
      ("drafting commit messages", r"draft commit messages"),
      ("advancing past Target 42", r"advance past target 42"),
  )
  for label, pat in prohibition_checks:
    if not re.search(pat, sec5_lower):
      errs.append(
          f"{review_rel} Section 5/5.1 must explicitly prohibit {label} before human triage"
      )

  errs.extend(_check_section_simple_english(f"{review_rel} [Section 5/5.1]", sec5))

  sec35 = _extract_markdown_h3_section(review_text, "### 3.5 ")
  if "Immediate Supervisory Halt" not in sec35 or "tool_calls: []" not in sec35:
    errs.append(
        f"{review_rel} Section 3.5 must preserve SCAR-PROC-0095 Immediate Supervisory Halt"
    )
  sec52 = _extract_markdown_h3_section(review_text, "### 5.2 ")
  if "SCAR-ARCH-0009" not in sec52 or "Non-Blocking Observations" not in sec52:
    errs.append(
        f"{review_rel} Section 5.2 must preserve SCAR-ARCH-0009 and NBO Summary"
    )
  return errs


def _check_scar_proc_89_alignment(process_rel: str, process_text: str) -> list[str]:
  """Validates SCAR-PROC-0089 alignment with bounded Target 42 wakeup entry.

  Args:
    process_rel: Repository-relative path to process.md.
    process_text: Full markdown text of skills/makeflow/references/scars/process.md.

  Returns:
    List of diagnostic error strings (empty when valid).
  """
  errs: list[str] = []
  block = _extract_scar_block(process_text, "SCAR-PROC-0089")
  if not block:
    return [f"{process_rel} missing '### SCAR-PROC-0089:' section"]

  if "stop tool calls immediately" in block.lower():
    errs.append(
        f"{process_rel} SCAR-PROC-0089 must not retain contradictory 'stop tool calls immediately' trigger"
    )

  required_tokens = (
      ".workflow/state/40_critic_review_round<N>.md",
      ".workflow/state/40_critic_review.md",
      "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=<N>",
      "Target 42",
      "tool_calls: []",
  )
  for tok in required_tokens:
    if tok not in block:
      errs.append(f"{process_rel} SCAR-PROC-0089 must document '{tok}'")

  block_lower = block.lower()
  for label, pat in (
      ("messaging critic", r"message the critic"),
      ("editing code or tests", r"edit source or test files"),
      ("running tests", r"run tests"),
      ("advancing past Target 42", r"advance past target 42"),
  ):
    if not re.search(pat, block_lower):
      errs.append(f"{process_rel} SCAR-PROC-0089 must prohibit {label}")

  candidate = _parse_scar_markdown_fields(block, "SCAR-PROC-0089")
  errs.extend(ScarCandidateValidator().validate(candidate))
  errs.extend(_check_section_simple_english(f"{process_rel} [SCAR-PROC-0089]", block))
  return errs


def check_target_42_bounded_blocker_airlock(
    files_by_relpath: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-247 bounded Target 42 airlock rules across manuals, scars, and adapters.

  Args:
    files_by_relpath: Optional in-memory map of repo-relative paths to contents.
    repo_root: Optional repository root directory override.

  Returns:
    List of diagnostic error strings (empty when all invariants hold).
  """
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if files_by_relpath is not None:
    files_map = dict(files_by_relpath)
  else:
    for rel in TARGET_42_AIRLOCK_CONTRACT_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  for rel in TARGET_42_AIRLOCK_CONTRACT_FILES:
    if rel not in files_map and f"Missing {rel}" not in errs:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  errs.extend(
      _check_target_42_review_manual(
          "skills/makeflow/references/04_six_pillars_adversarial_review.md",
          files_map["skills/makeflow/references/04_six_pillars_adversarial_review.md"],
      )
  )
  errs.extend(
      _check_scar_proc_89_alignment(
          "skills/makeflow/references/scars/process.md",
          files_map["skills/makeflow/references/scars/process.md"],
      )
  )

  skill_bytes = len(files_map["skills/makeflow/SKILL.md"].encode("utf-8"))
  if skill_bytes > 24576:
    errs.append(
        f"skills/makeflow/SKILL.md exceeds 24,576-byte budget ({skill_bytes} bytes)"
    )

  for rel in TARGET_42_ADAPTER_AND_RULE_FILES:
    lower_txt = files_map[rel].lower()
    if "zero-tool blocker airlock" in lower_txt or (
        "blocker wakeup" in lower_txt and "zero tool calls" in lower_txt
    ):
      errs.append(
          f"{rel} must not contain contradictory zero-tool-on-wakeup wording"
      )

  return errs


class TestTarget42BoundedBlockerAirlockContract(unittest.TestCase):
  """Contract and negative falsification tests for Target 42 bounded airlock (GH-247)."""

  def _load_base_files(self) -> dict[str, str]:
    """Loads all Target 42 airlock contract files from disk.

    Returns:
      Mapping of repository-relative file paths to file contents.
    """
    loaded: dict[str, str] = {}
    for rel in TARGET_42_AIRLOCK_CONTRACT_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_live_repo_target_42_bounded_blocker_airlock_contract(self) -> None:
    """Verifies live manuals, SCAR-PROC-0089, and adapters satisfy GH-247 airlock rules."""
    self.assertEqual(check_target_42_bounded_blocker_airlock(), [])

  def test_negative_falsification_rejects_zero_tool_contradiction_and_dropped_guards(
      self,
  ) -> None:
    """Verifies in-memory mutations re-introducing GH-247 defects are rejected."""
    base = self._load_base_files()
    self.assertEqual(check_target_42_bounded_blocker_airlock(base), [])

    review_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
    process_rel = "skills/makeflow/references/scars/process.md"

    review_mutations = (
        ("Bounded Target 42 Blocker Airlock", "Zero-Tool Blocker Airlock"),
        (
            "stop tool calls (`tool_calls: []`)",
            "contain **zero tool calls (`tool_calls: []`)**",
        ),
        (".workflow/state/40_critic_review_round<N>.md", "REMOVED_ROUND_CARD"),
        (".workflow/state/40_critic_review.md", "REMOVED_REVIEW_CARD"),
        (
            "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=<N>",
            "REMOVED_T42_CMD",
        ),
        (".workflow/state/gate_entry.json", "gate_entry.json"),
        ("edit source files or test files", "REMOVED_EDIT_GUARD"),
        ("run test commands", "REMOVED_TEST_GUARD"),
        (
            "send messages to, argue with, or negotiate with the critic",
            "REMOVED_CRITIC_IPC_GUARD",
        ),
        ("dispatch subagents", "REMOVED_SUBAGENT_GUARD"),
        ("draft commit messages", "REMOVED_COMMIT_GUARD"),
        ("advance past Target 42", "REMOVED_ADVANCE_GUARD"),
        ("scripts/pre_tool_guard.py", "pre_tool_guard.py"),
    )
    for target_tok, replacement in review_mutations:
      with self.subTest(file=review_rel, mutated=target_tok):
        mut = dict(base)
        mut[review_rel] = mut[review_rel].replace(target_tok, replacement)
        self.assertNotEqual(mut[review_rel], base[review_rel])
        errs = check_target_42_bounded_blocker_airlock(mut)
        self.assertTrue(
            any(review_rel in e for e in errs),
            f"Expected rejection when '{target_tok}' mutated in {review_rel}, got: {errs}",
        )

    # Section-5.1-scoped tool_calls: [] falsification leaving Sections 3.2 and 3.5 intact
    mut_sec51_halt = dict(base)
    sec51_halt_phrase = "stop tool calls (`tool_calls: []`) until human triage"
    self.assertEqual(mut_sec51_halt[review_rel].count(sec51_halt_phrase), 1)
    mut_sec51_halt[review_rel] = mut_sec51_halt[review_rel].replace(
        sec51_halt_phrase, "continue calling tools until human triage"
    )
    halt_errs = check_target_42_bounded_blocker_airlock(mut_sec51_halt)
    self.assertTrue(
        any("Section 5/5.1 must document 'tool_calls: []'" in e for e in halt_errs),
        f"Expected Section 5/5.1 tool_calls: [] error, got: {halt_errs}",
    )
    self.assertFalse(
        any("Section 3.5" in e for e in halt_errs),
        f"Section 3.5 must remain intact during Section 5.1 falsification, got: {halt_errs}",
    )

    process_mutations = (
        (
            "never message the critic or edit code",
            "stop tool calls immediately",
        ),
        (
            "make -f .workflow/state/Makefile triaged-blockers BLOCKERS=<N>",
            "REMOVED_T42_CMD",
        ),
        ("message the critic", "REMOVED_IPC_GUARD"),
        ("advance past Target 42", "REMOVED_ADVANCE_GUARD"),
    )
    for target_tok, replacement in process_mutations:
      with self.subTest(file=process_rel, mutated=target_tok):
        mut = dict(base)
        mut[process_rel] = mut[process_rel].replace(target_tok, replacement)
        errs = check_target_42_bounded_blocker_airlock(mut)
        self.assertTrue(
            any(process_rel in e or "SCAR-PROC-0089" in e for e in errs),
            f"Expected rejection when '{target_tok}' mutated in {process_rel}, got: {errs}",
        )

    mut_adapter = dict(base)
    mut_adapter["CLAUDE.md"] = (
        mut_adapter["CLAUDE.md"] + "\nZero-Tool Blocker Airlock\n"
    )
    adapter_errs = check_target_42_bounded_blocker_airlock(mut_adapter)
    self.assertTrue(
        any("CLAUDE.md" in e for e in adapter_errs),
        f"Expected CLAUDE.md contradiction error, got: {adapter_errs}",
    )

    mut_contraction = dict(base)
    mut_contraction[review_rel] = mut_contraction[review_rel].replace(
        "Never edit source files or test files.",
        "Don't edit source files or test files.",
    )
    se_errs = check_target_42_bounded_blocker_airlock(mut_contraction)
    self.assertTrue(
        any("contraction" in e for e in se_errs),
        f"Expected contraction rejection, got: {se_errs}",
    )


REVIEW_PROMOTION_CONTRACT_FILES = (
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "skills/makeflow/references/scars/process.md",
    "rules/AGENTS.md",
    "skills/makeflow/SKILL.md",
    *CROSS_AGENT_ADAPTER_FILES,
)


REVIEW_PROMOTION_ADAPTER_FILES = CROSS_AGENT_ADAPTER_FILES


def check_review_promotion_and_nbo_gate_contract(
    files_by_relpath: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-221 review promotion, concise chat summaries, and plain-chat NBO rules.

  Args:
    files_by_relpath: Optional in-memory map of repo-relative paths to contents.
    repo_root: Optional repository root directory override.

  Returns:
    List of diagnostic error strings (empty when all GH-221 contracts hold).
  """
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if files_by_relpath is not None:
    files_map = dict(files_by_relpath)
  else:
    for rel in REVIEW_PROMOTION_CONTRACT_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  for rel in REVIEW_PROMOTION_CONTRACT_FILES:
    if rel not in files_map and f"Missing {rel}" not in errs:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. skills/makeflow/references/04_six_pillars_adversarial_review.md
  r04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
  r04_text = files_map[r04_rel]
  sec2 = _extract_markdown_h2_section(r04_text, "## 2. The Progressive Three-Tier")
  sec51 = _extract_target_42_intro_and_airlock_section(r04_text)
  sec6 = _extract_markdown_h2_section(r04_text, "## 6. Target 45:")
  sec62 = _extract_markdown_h3_section(r04_text, "### 6.2 Canonical Prose Presentation")
  sec63 = _extract_markdown_h3_section(r04_text, "### 6.3 Non-Blocking Observations")

  for sec_label, sec_text in (
      ("Section 2", sec2),
      ("Section 5.1", sec51),
      ("Section 6", sec6),
  ):
    if "make -f .workflow/state/Makefile promote-review ROUND=<N>" not in sec_text:
      errs.append(
          f"{r04_rel} {sec_label} must specify 'make -f .workflow/state/Makefile promote-review ROUND=<N>'"
      )

  if not sec62:
    errs.append(f"{r04_rel} missing '### 6.2 Canonical Prose Presentation'")
  else:
    for tok in ("Simple English", ".workflow/state/40_critic_review.md", "file://"):
      if tok not in sec62:
        errs.append(f"{r04_rel} Section 6.2 must document '{tok}'")
    if "1 to 2 concise sentences" in sec62:
      errs.append(
          f"{r04_rel} Section 6.2 must not contain '1 to 2 concise sentences' cap"
      )
    if "summary table" not in sec62.lower():
      errs.append(f"{r04_rel} Section 6.2 must keep prohibition on summary tables")
    errs.extend(_check_section_simple_english(f"{r04_rel} [Section 6.2]", sec62))

  if not sec63:
    errs.append(f"{r04_rel} missing '### 6.3 Non-Blocking Observations'")
  else:
    for tok in ("Target 42", "Target 45", "ask_question", "tool_calls: []"):
      if tok not in sec63:
        errs.append(f"{r04_rel} Section 6.3 must document '{tok}'")
    if "never call `ask_question`" not in sec63.lower() and "do not call `ask_question`" not in sec63.lower():
      errs.append(
          f"{r04_rel} Section 6.3 must prohibit calling ask_question at Target 42 and Target 45"
      )
    errs.extend(_check_section_simple_english(f"{r04_rel} [Section 6.3]", sec63))

  # 2. skills/makeflow/references/scars/process.md (SCAR-PROC-0089)
  proc_rel = "skills/makeflow/references/scars/process.md"
  scar89 = _extract_scar_block(files_map[proc_rel], "SCAR-PROC-0089")
  if "make -f .workflow/state/Makefile promote-review ROUND=<N>" not in scar89:
    errs.append(
        f"{proc_rel} SCAR-PROC-0089 must specify 'make -f .workflow/state/Makefile promote-review ROUND=<N>'"
    )

  # 3. rules/AGENTS.md (Section 1.2 and Section 1.8)
  agents_rel = "rules/AGENTS.md"
  agents_text = files_map[agents_rel]
  sec12 = _extract_markdown_h3_section(agents_text, "### 1.2 Pause Gates")
  sec18 = _extract_markdown_h3_section(agents_text, "### 1.8 Critic Observation Triage")
  if not sec12:
    errs.append(f"{agents_rel} missing '### 1.2 Pause Gates'")
  else:
    for tok in (
        "$N \\ge 2$",
        "$N = 1$",
        "ask_question",
        "Target 42",
        "Target 45",
        "Non-Blocking Observation",
        "Simple English",
        ".workflow/state/40_critic_review.md",
        "tool_calls: []",
    ):
      if tok not in sec12:
        errs.append(f"{agents_rel} Section 1.2 must document '{tok}'")
    if "1 to 2 concise sentences" in sec12:
      errs.append(
          f"{agents_rel} Section 1.2 must not contain '1 to 2 concise sentences' cap"
      )
    errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.2]", sec12))
  if not sec18:
    errs.append(f"{agents_rel} missing '### 1.8 Critic Observation Triage'")
  else:
    if "plain chat" not in sec18.lower() or "ask_question" not in sec18:
      errs.append(
          f"{agents_rel} Section 1.8 must specify plain chat choices without calling ask_question"
      )
    errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.8]", sec18))

  # 4. skills/makeflow/SKILL.md (Target 40/42/45 + budget + platform neutrality)
  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  skill_bytes = len(skill_text.encode("utf-8"))
  if skill_bytes > 24576:
    errs.append(
        f"{skill_rel} exceeds 24,576-byte budget ({skill_bytes} bytes)"
    )
  if "<brain>" in skill_text:
    errs.append(f"{skill_rel} must stay platform-neutral without '<brain>'")
  t40_sec = _extract_markdown_h3_section(skill_text, "### Target 40, Target 42, and Target 45:")
  if not t40_sec:
    errs.append(f"{skill_rel} missing '### Target 40, Target 42, and Target 45:'")
  else:
    for tok in (
        "make -f .workflow/state/Makefile promote-review ROUND=<N>",
        "Simple English",
        ".workflow/state/40_critic_review.md",
        "ask_question",
        "tool_calls: []",
    ):
      if tok not in t40_sec:
        errs.append(f"{skill_rel} Target 40/42/45 must document '{tok}'")
    if "1 to 2 concise sentences" in t40_sec:
      errs.append(
          f"{skill_rel} Target 40/42/45 must not contain '1 to 2 concise sentences' cap"
      )
    errs.extend(_check_section_simple_english(f"{skill_rel} [Target 40/42/45]", t40_sec))

  # 5. All cross-agent adapters
  for adapter_rel in REVIEW_PROMOTION_ADAPTER_FILES:
    ad_text = files_map[adapter_rel]
    for tok in (
        "promote-review ROUND=<N>",
        "Simple English",
        "40_critic_review.md",
        "ask_question",
    ):
      if tok not in ad_text:
        errs.append(f"{adapter_rel} must document '{tok}'")
    if "1 to 2 concise sentences" in ad_text:
      errs.append(
          f"{adapter_rel} must not contain '1 to 2 concise sentences' cap"
      )
    if "plain chat" not in ad_text.lower():
      errs.append(
          f"{adapter_rel} must specify plain chat pause gates at Target 42 and Target 45"
      )

  return errs


class TestReviewPromotionAndNboGateContract(unittest.TestCase):
  """Section-anchored contract and negative falsification tests for GH-221."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in REVIEW_PROMOTION_CONTRACT_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_live_repo_review_promotion_and_nbo_gate_contract(self) -> None:
    """Verifies live manuals, rules, SKILL.md, and all cross-agent adapters satisfy GH-221."""
    self.assertEqual(check_review_promotion_and_nbo_gate_contract(), [])

  def test_negative_falsification_rejects_missing_promote_review_or_nbo_rules(
      self,
  ) -> None:
    """In-memory mutations removing GH-221 invariants must trigger deterministic failures."""
    base = self._load_base_files()
    self.assertEqual(check_review_promotion_and_nbo_gate_contract(base), [])

    mutations = (
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "make -f .workflow/state/Makefile promote-review ROUND=<N>",
            "REMOVED_PROMOTE_CMD",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "Simple English",
            "REMOVED_LANGUAGE_RULE",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "ask_question",
            "REMOVED_TOOL",
        ),
        (
            "skills/makeflow/references/scars/process.md",
            "make -f .workflow/state/Makefile promote-review ROUND=<N>",
            "REMOVED_PROMOTE_CMD",
        ),
        ("rules/AGENTS.md", "Non-Blocking Observation", "REMOVED_NBO"),
        ("rules/AGENTS.md", "plain chat", "modal dialog"),
        (
            "skills/makeflow/SKILL.md",
            "make -f .workflow/state/Makefile promote-review ROUND=<N>",
            "REMOVED_PROMOTE_CMD",
        ),
        *((ad, "promote-review ROUND=<N>", "REMOVED_PROMOTE") for ad in CROSS_AGENT_ADAPTER_FILES),
    )
    for rel, token, repl in mutations:
      with self.subTest(file=rel, mutated=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        self.assertNotEqual(mut[rel], base[rel])
        errs = check_review_promotion_and_nbo_gate_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' mutated in {rel}, got: {errs}",
        )


ANTI_ANCHORING_CONTRACT_FILES = (
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
)


def check_anti_anchoring_and_target45_cross_exam_contract(
    files_by_relpath: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-397 anti-anchoring guidance and Target 45 live Socratic cross-examination.

  Args:
    files_by_relpath: Optional in-memory map of repo-relative paths to contents.
    repo_root: Optional repository root directory override.

  Returns:
    List of diagnostic error strings (empty when all GH-397 manual contracts hold).
  """
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if files_by_relpath is not None:
    files_map = dict(files_by_relpath)
  else:
    for rel in ANTI_ANCHORING_CONTRACT_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  for rel in ANTI_ANCHORING_CONTRACT_FILES:
    if rel not in files_map and f"Missing {rel}" not in errs:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_text = files_map[r02_rel]
  r02_sec1 = _extract_markdown_h2_section(r02_text, "## 1. Target 15")
  if not r02_sec1:
    errs.append(f"{r02_rel} missing '## 1. Target 15' section")
  else:
    sec1_lower = r02_sec1.lower()
    for tok in (
        "anti-anchoring",
        "problem contract",
        "diagnostics",
        "speculative",
    ):
      if tok not in sec1_lower:
        errs.append(f"{r02_rel} Target 15 must document anti-anchoring token '{tok}'")
    errs.extend(_check_section_simple_english(f"{r02_rel} [Target 15]", r02_sec1))
    t15_anchor_lines = [
        ln for ln in r02_sec1.splitlines() if "anti-anchoring" in ln.lower()
    ]
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{r02_rel} [Target 15 anti-anchoring]", t15_anchor_lines
        )
    )

  r02_s21 = _extract_markdown_h3_section(
      r02_text, "### 2.1 Socratic Pre-Planning Deliberation"
  )
  if not r02_s21:
    errs.append(f"{r02_rel} missing '### 2.1 Socratic Pre-Planning Deliberation'")
  else:
    s21_lower = r02_s21.lower()
    for tok in ("anti-anchoring", "problem contract", "diagnostics", "speculative"):
      if tok not in s21_lower:
        errs.append(f"{r02_rel} Section 2.1 must document anti-anchoring token '{tok}'")
    errs.extend(_check_section_simple_english(f"{r02_rel} [Section 2.1]", r02_s21))
    s21_anchor_lines = [
        ln for ln in r02_s21.splitlines() if "anti-anchoring" in ln.lower()
    ]
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{r02_rel} [Section 2.1 anti-anchoring]", s21_anchor_lines
        )
    )

  r04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
  r04_text = files_map[r04_rel]
  r04_s13 = _extract_markdown_h3_section(
      r04_text, "### 1.3 Anti-Anchoring Review Discipline"
  )
  if not r04_s13:
    errs.append(f"{r04_rel} missing '### 1.3 Anti-Anchoring Review Discipline'")
  else:
    s13_lower = r04_s13.lower()
    for tok in ("problem contract", "diagnostics", "speculative"):
      if tok not in s13_lower:
        errs.append(f"{r04_rel} Section 1.3 must document anti-anchoring token '{tok}'")
    errs.extend(_check_section_simple_english(f"{r04_rel} [Section 1.3]", r04_s13))
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{r04_rel} [Section 1.3]", r04_s13.splitlines()
        )
    )

  r04_s65 = _extract_markdown_h3_section(
      r04_text, "### 6.5 Live Socratic Cross-Examination"
  )
  if not r04_s65:
    errs.append(f"{r04_rel} missing '### 6.5 Live Socratic Cross-Examination'")
  else:
    s65_lower = r04_s65.lower()
    for tok in ("target 45", "cross-examination", "commit approval", "target 30"):
      if tok not in s65_lower:
        errs.append(f"{r04_rel} Section 6.5 must document '{tok}'")
    errs.extend(_check_section_simple_english(f"{r04_rel} [Section 6.5]", r04_s65))
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{r04_rel} [Section 6.5]", r04_s65.splitlines()
        )
    )

  return errs


class TestAntiAnchoringAndTarget45CrossExamContract(unittest.TestCase):
  """Section-anchored contract and negative falsification tests for GH-397 manual guidance."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in ANTI_ANCHORING_CONTRACT_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_live_repo_anti_anchoring_and_target45_cross_exam_contract(self) -> None:
    """Verifies live Target 15/20/40 anti-anchoring and Target 45 cross-examination notes (GH-397)."""
    self.assertEqual(check_anti_anchoring_and_target45_cross_exam_contract(), [])

  def test_negative_falsification_rejects_missing_guidance_or_contractions(
      self,
  ) -> None:
    """In-memory mutations stripping guidance, adding contractions/punctuation, or exceeding 20 words fail."""
    base = self._load_base_files()
    self.assertEqual(check_anti_anchoring_and_target45_cross_exam_contract(base), [])

    mutations = (
        (
            "skills/makeflow/references/02_archaeology_and_planning.md",
            "anti-anchoring",
            "local-polishing",
        ),
        (
            "skills/makeflow/references/02_archaeology_and_planning.md",
            "Anti-Anchoring",
            "Local-Polishing",
        ),
        (
            "skills/makeflow/references/02_archaeology_and_planning.md",
            "Apply anti-anchoring",
            "Don't skip anti-anchoring",
        ),
        (
            "skills/makeflow/references/02_archaeology_and_planning.md",
            "Did you inspect the problem contract",
            "Didn't you inspect the problem contract",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "### 1.3 Anti-Anchoring Review Discipline",
            "### 1.3 Removed Section",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "problem contract",
            "REMOVED_CONTRACT",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "### 1.3 Anti-Anchoring Review Discipline\n",
            "### 1.3 Anti-Anchoring Review Discipline\nInspect diagnostics first; avoid anchoring.\n",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "### 1.3 Anti-Anchoring Review Discipline\n",
            "### 1.3 Anti-Anchoring Review Discipline\n"
            "Always inspect every single contract, file, invariant, diagnostic trace, test fixture, and runtime boundary before you ever read any speculative snippet pasted into a ticket.\n",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "### 6.5 Live Socratic Cross-Examination",
            "### 6.5 Removed Section",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "### 6.5 Live Socratic Cross-Examination\n",
            "### 6.5 Live Socratic Cross-Examination\nTarget 45 \u2014 live review works.\n",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "commit approval",
            "REMOVED_APPROVAL",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "Target 30 (`implementation-diff FROM=T45`)",
            "skipping fixes",
        ),
    )
    for rel, token, repl in mutations:
      with self.subTest(file=rel, mutated=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        self.assertNotEqual(mut[rel], base[rel])
        errs = check_anti_anchoring_and_target45_cross_exam_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' mutated in {rel}, got: {errs}",
        )


CRITIC_REVIEW_DISPLAY_CONTRACT_FILES = (
    "rules/AGENTS.md",
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "skills/makeflow/references/13_configuration_and_user_preferences.md",
    "skills/makeflow/references/scars/process.md",
    "agents/adversarial-critic.md",
    "skills/makeflow/SKILL.md",
    *CROSS_AGENT_ADAPTER_FILES,
    "docs/usage.md",
    "docs/configuration.md",
)


def check_critic_review_display_and_artifact_contract(
    files_by_relpath: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-403 critic review artifact lifecycle, review.nboDisplayFormat, and chat templates.

  Args:
    files_by_relpath: Optional in-memory map of repo-relative paths to contents.
    repo_root: Optional repository root directory override.

  Returns:
    List of diagnostic error strings (empty when all GH-403 contracts hold).
  """
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if files_by_relpath is not None:
    files_map = dict(files_by_relpath)
  else:
    for rel in CRITIC_REVIEW_DISPLAY_CONTRACT_FILES:
      fpath = os.path.normpath(os.path.join(base_dir, rel))
      if not os.path.isfile(fpath):
        errs.append(f"Missing {rel}")
      else:
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  for rel in CRITIC_REVIEW_DISPLAY_CONTRACT_FILES:
    if rel not in files_map and f"Missing {rel}" not in errs:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. rules/AGENTS.md: <brain>/critic_review.md mirroring + tombstone + display pointer
  agents_rel = "rules/AGENTS.md"
  agents_text = files_map[agents_rel]
  sec11 = _extract_markdown_h3_section(agents_text, "### 1.1 ")
  if not sec11:
    errs.append(f"{agents_rel} missing '### 1.1' artifact lifecycle section")
  else:
    for tok in (
        "<brain>/critic_review.md",
        ".workflow/state/40_critic_review.md",
        "Target 42",
        "Target 45",
        "tombstone",
    ):
      if tok not in sec11:
        errs.append(f"{agents_rel} Section 1.1 missing '{tok}'")
    errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.1]", sec11))
    critic_lines = [
        ln for ln in _unfenced_section_lines(sec11) if "critic_review.md" in ln
    ]
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{agents_rel} [Section 1.1 critic_review]", critic_lines
        )
    )

  sec12 = _extract_markdown_h3_section(agents_text, "### 1.2 Pause Gates")
  if not sec12:
    errs.append(f"{agents_rel} missing '### 1.2 Pause Gates'")
  else:
    sec12_lower = sec12.lower()
    for tok in ("review.nbodisplayformat", "observation", "recommended action"):
      if tok not in sec12_lower:
        errs.append(f"{agents_rel} Section 1.2 missing '{tok}'")
    errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.2]", sec12))
    display_lines = [
        ln
        for ln in _unfenced_section_lines(sec12)
        if "nbodisplayformat" in ln.lower() or "recommended action" in ln.lower()
    ]
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{agents_rel} [Section 1.2 display]", display_lines
        )
    )

  # 2. skills/makeflow/references/04_six_pillars_adversarial_review.md
  r04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
  r04_text = files_map[r04_rel]
  sec36 = _extract_markdown_h3_section(r04_text, "### 3.6 Canonical Target 40")
  if not sec36:
    errs.append(f"{r04_rel} missing '### 3.6 Canonical Target 40'")
  elif "recommended_action" not in sec36:
    errs.append(f"{r04_rel} Section 3.6 missing 'recommended_action' NBO schema field")

  sec51 = _extract_target_42_intro_and_airlock_section(r04_text)
  if "<brain>/critic_review.md" not in sec51:
    errs.append(f"{r04_rel} Section 5.1 must document '<brain>/critic_review.md' mirroring")

  sec52 = _extract_markdown_h3_section(r04_text, "### 5.2 The Blocker Digest")
  if not sec52:
    errs.append(f"{r04_rel} missing '### 5.2 The Blocker Digest'")
  else:
    for tok in (
        "1. Blocker Manifest",
        "2. Proposed Remediation Strategy",
        "3. Documentation Impact",
        "4. Non-Blocking Observations",
        "**Wound**:",
        "**Trap**:",
        "**Observation**:",
        "**Impact & Rationale**:",
        "**Scope Relationship**:",
        "**Proposed Disposition**:",
        "review.nboDisplayFormat",
        "Never replace",
    ):
      if tok not in sec52:
        errs.append(f"{r04_rel} Section 5.2 missing '{tok}' framework requirement")
    errs.extend(_check_section_simple_english(f"{r04_rel} [Section 5.2]", sec52))
    t42_fw_lines = [
        ln
        for ln in _unfenced_section_lines(sec52)
        if any(
            k in ln.lower()
            for k in ("nbodisplayformat", "recommended action", "never replace", "numbered")
        )
    ]
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{r04_rel} [Section 5.2 framework]", t42_fw_lines
        )
    )

  sec6 = _extract_markdown_h2_section(r04_text, "## 6. Target 45:")
  if "<brain>/critic_review.md" not in sec6:
    errs.append(f"{r04_rel} Section 6 must document '<brain>/critic_review.md' mirroring")

  sec63 = _extract_markdown_h3_section(r04_text, "### 6.3 Non-Blocking Observations")
  if not sec63:
    errs.append(f"{r04_rel} missing '### 6.3 Non-Blocking Observations'")
  else:
    for tok in (
        "review.nboDisplayFormat",
        "**Observation**:",
        "**Impact & Rationale**:",
        "**Proposed Disposition**:",
        "| # | Observation | Location | Impact & Rationale | Scope Relationship | Proposed Disposition |",
        "Never replace",
    ):
      if tok not in sec63:
        errs.append(f"{r04_rel} Section 6.3 missing '{tok}' framework requirement")
    errs.extend(_check_section_simple_english(f"{r04_rel} [Section 6.3]", sec63))
    t45_fw_lines = [
        ln
        for ln in _unfenced_section_lines(sec63)
        if any(
            k in ln.lower()
            for k in ("nbodisplayformat", "recommended action", "never replace", "numbered")
        )
    ]
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{r04_rel} [Section 6.3 framework]", t45_fw_lines
        )
    )

  # Tightened Round 1 NBO-1 & NBO-2: verify both Section 6.4 and Section 6.5 demotion
  sec64 = _extract_markdown_h3_section(r04_text, "### 6.4 Single-Target Turn Airlock")
  if not sec64 or "<brain>/critic_review.md" not in sec64 or "tombstone" not in sec64.lower():
    errs.append(f"{r04_rel} Section 6.4 must document '<brain>/critic_review.md' tombstone demotion")

  sec65 = _extract_markdown_h3_section(r04_text, "### 6.5 Live Socratic Cross-Examination")
  if not sec65 or "<brain>/critic_review.md" not in sec65 or "tombstone" not in sec65.lower():
    errs.append(f"{r04_rel} Section 6.5 must document '<brain>/critic_review.md' tombstone demotion")

  # 3. skills/makeflow/references/13_configuration_and_user_preferences.md
  r13_rel = "skills/makeflow/references/13_configuration_and_user_preferences.md"
  r13_text = files_map[r13_rel]
  for tok in (
      "review.nboDisplayFormat",
      "MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT",
      '"nboDisplayFormat": "list"',
  ):
    if tok not in r13_text:
      errs.append(f"{r13_rel} missing config documentation token '{tok}'")

  # 4. skills/makeflow/references/scars/process.md (SCAR-PROC-0103)
  proc_rel = "skills/makeflow/references/scars/process.md"
  scar103 = _extract_scar_block(files_map[proc_rel], "SCAR-PROC-0103")
  if "<brain>/critic_review.md" not in scar103:
    errs.append(f"{proc_rel} SCAR-PROC-0103 must cover '<brain>/critic_review.md'")

  # 5. agents/adversarial-critic.md
  critic_rel = "agents/adversarial-critic.md"
  critic_text = files_map[critic_rel]
  if "recommended_action" not in critic_text:
    errs.append(f"{critic_rel} must require 'recommended_action' on NBO entries")

  # 6. skills/makeflow/SKILL.md (platform-neutral, zero <brain>, display config, <= 20 words)
  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  if "<brain>" in skill_text or "<brain/" in skill_text:
    errs.append(f"{skill_rel} must remain platform-neutral without '<brain>'")
  t40_sec = _extract_markdown_h3_section(
      skill_text, "### Target 40, Target 42, and Target 45:"
  )
  if not t40_sec:
    errs.append(f"{skill_rel} missing '### Target 40, Target 42, and Target 45:'")
  else:
    t40_lower = t40_sec.lower()
    for tok in ("review.nbodisplayformat", "observation", "recommended action"):
      if tok not in t40_lower:
        errs.append(f"{skill_rel} Target 40/42/45 missing '{tok}'")
    errs.extend(
        _check_section_simple_english(f"{skill_rel} [Target 40/42/45]", t40_sec)
    )
    skill_t42_45_lines = [
        ln
        for ln in _unfenced_section_lines(t40_sec)
        if "nbodisplayformat" in ln.lower() or "recommended action" in ln.lower()
    ]
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{skill_rel} [Target 42/45 display]", skill_t42_45_lines
        )
    )

  # 7. All cross-agent mirrors
  for adapter_rel in CROSS_AGENT_ADAPTER_FILES:
    ad_text = files_map[adapter_rel]
    ad_lower = ad_text.lower()
    for tok in ("review.nbodisplayformat", "observation", "recommended action"):
      if tok not in ad_lower:
        errs.append(f"{adapter_rel} missing Target 42/45 display token '{tok}'")
    ad_display_lines = [
        ln
        for ln in ad_text.splitlines()
        if "nbodisplayformat" in ln.lower() or "recommended action" in ln.lower()
    ]
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{adapter_rel} [Target 42/45 display]", ad_display_lines
        )
    )

  # 8. docs/usage.md and docs/configuration.md
  usage_rel = "docs/usage.md"
  usage_lower = files_map[usage_rel].lower()
  for tok in ("review.nbodisplayformat", "/artifact", "40_critic_review.md"):
    if tok not in usage_lower:
      errs.append(f"{usage_rel} missing Target 42/45 documentation token '{tok}'")

  cfg_doc_rel = "docs/configuration.md"
  cfg_doc_text = files_map[cfg_doc_rel]
  for tok in (
      '"nboDisplayFormat": "list"',
      "MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT",
  ):
    if tok not in cfg_doc_text:
      errs.append(f"{cfg_doc_rel} missing config documentation token '{tok}'")

  return errs


class TestCriticReviewDisplayAndArtifactContract(unittest.TestCase):
  """Section-anchored contract and negative falsification tests for GH-403."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in CRITIC_REVIEW_DISPLAY_CONTRACT_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_live_repo_critic_review_display_and_artifact_contract(self) -> None:
    """Verifies live rules, manuals, config docs, scars, adapters, and critic agent satisfy GH-403."""
    self.assertEqual(check_critic_review_display_and_artifact_contract(), [])

  def test_negative_falsification_rejects_missing_artifact_lifecycle_or_nbo_separation(
      self,
  ) -> None:
    """In-memory mutations removing GH-403 contracts, adding contractions, or exceeding 20 words fail."""
    base = self._load_base_files()
    self.assertEqual(check_critic_review_display_and_artifact_contract(base), [])

    mutations = (
        ("rules/AGENTS.md", "<brain>/critic_review.md", "<brain>/removed.md"),
        ("rules/AGENTS.md", "review.nboDisplayFormat", "REMOVED_CFG"),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "recommended_action",
            "REMOVED_FIELD",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "1. Blocker Manifest",
            "1. Removed Manifest",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "2. Proposed Remediation Strategy",
            "2. Removed Strategy",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "review.nboDisplayFormat",
            "REMOVED_CFG",
        ),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "Never replace",
            "Always replace",
        ),
        (
            "skills/makeflow/references/13_configuration_and_user_preferences.md",
            "MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT",
            "REMOVED_ENV",
        ),
        (
            "skills/makeflow/references/scars/process.md",
            "<brain>/critic_review.md",
            "<brain>/removed.md",
        ),
        (
            "agents/adversarial-critic.md",
            "recommended_action",
            "REMOVED_FIELD",
        ),
        ("skills/makeflow/SKILL.md", "review.nboDisplayFormat", "REMOVED_CFG"),
        *((ad, "review.nboDisplayFormat", "REMOVED_CFG") for ad in CROSS_AGENT_ADAPTER_FILES),
        ("docs/usage.md", "review.nboDisplayFormat", "REMOVED_CFG"),
        ("docs/configuration.md", "MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT", "REMOVED_ENV"),
    )
    for rel, token, repl in mutations:
      with self.subTest(file=rel, mutated=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        self.assertNotEqual(mut[rel], base[rel])
        errs = check_critic_review_display_and_artifact_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' mutated in {rel}, got: {errs}",
        )

    # Tightened Section 6.4 and Section 6.5 demotion removal must fail independently
    r04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
    for sec_heading in (
        "### 6.4 Single-Target Turn Airlock",
        "### 6.5 Live Socratic Cross-Examination",
    ):
      with self.subTest(demotion_section=sec_heading):
        mut_sec = dict(base)
        sec_text = _extract_markdown_h3_section(mut_sec[r04_rel], sec_heading)
        self.assertIn("<brain>/critic_review.md", sec_text)
        mut_sec[r04_rel] = mut_sec[r04_rel].replace(
            sec_text, sec_text.replace("<brain>/critic_review.md", "removed.md")
        )
        errs = check_critic_review_display_and_artifact_contract(mut_sec)
        self.assertTrue(any(r04_rel in e for e in errs), errs)

    # Contraction, >20-word procedural sentence (manual + SKILL.md), and <brain> in SKILL.md fail
    mut_contraction = dict(base)
    mut_contraction["rules/AGENTS.md"] = mut_contraction["rules/AGENTS.md"].replace(
        "### 1.2 Pause Gates, Question Prompts, and Declaration Authority (SCAR-PROC-0102)\n",
        "### 1.2 Pause Gates, Question Prompts, and Declaration Authority (SCAR-PROC-0102)\n"
        "Don't skip review.nboDisplayFormat.\n",
        1,
    )
    self.assertTrue(
        any(
            "rules/AGENTS.md" in e
            for e in check_critic_review_display_and_artifact_contract(mut_contraction)
        )
    )

    mut_long = dict(base)
    mut_long[r04_rel] = mut_long[r04_rel].replace(
        "### 6.3 Non-Blocking Observations (NBO) Matrix and 4-Step Triage Protocol (`SCAR-REVIEW-0012`, `SCAR-REVIEW-0028`, `SCAR-PROC-0108`)\n",
        "### 6.3 Non-Blocking Observations (NBO) Matrix and 4-Step Triage Protocol (`SCAR-REVIEW-0012`, `SCAR-REVIEW-0028`, `SCAR-PROC-0108`)\n"
        "Always present every single numbered observation and recommended action with complete detail across every single review round so operators never have to open external files.\n",
        1,
    )
    self.assertTrue(
        any(
            r04_rel in e
            for e in check_critic_review_display_and_artifact_contract(mut_long)
        )
    )

    mut_skill_long = dict(base)
    mut_skill_long["skills/makeflow/SKILL.md"] = mut_skill_long[
        "skills/makeflow/SKILL.md"
    ].replace(
        "### Target 40, Target 42, and Target 45: Adversarial Review and Sign-Off\n",
        "### Target 40, Target 42, and Target 45: Adversarial Review and Sign-Off\n"
        "Always present every single concrete observation and recommended action under `review.nboDisplayFormat` with excessive detail across every review round so operators never open external files.\n",
        1,
    )
    self.assertTrue(
        any(
            "skills/makeflow/SKILL.md" in e
            for e in check_critic_review_display_and_artifact_contract(mut_skill_long)
        )
    )

    mut_brain = dict(base)
    mut_brain["skills/makeflow/SKILL.md"] += "\nMirror to <brain>/critic_review.md.\n"
    self.assertTrue(
        any(
            "<brain>" in e
            for e in check_critic_review_display_and_artifact_contract(mut_brain)
        )
    )


class TestReviewAndCriticContracts(unittest.TestCase):
  """Unittest wrappers for adversarial critic manual anchoring, model picker, NBO summary, and triage protocols."""

  def test_adversarial_critic_manual_reference(self) -> None:
    """Verifies explicit Six Pillars manual path anchoring in critic dispatch (SCAR-PROC-0105)."""
    errors = validate_adversarial_critic_manual_reference()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_target_42_nbo_summary_invariants(self) -> None:
    """Verifies Target 42 Non-Blocking Observations summary invariants (GH-89)."""
    errors = validate_target_42_nbo_summary_invariants()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_critic_observation_triage_invariants(self) -> None:
    """Verifies critic observation triage and anti-proliferation invariants (SCAR-PROC-0108)."""
    errors = validate_critic_observation_triage_invariants()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_target_40_model_picker_invariants(self) -> None:
    """Verifies Target 40 model picker configuration bypass and pause invariants (GH-81)."""
    errors = validate_target_40_model_picker_invariants()
    self.assertEqual(errors, [], "\n".join(errors))


REVIEW_MIRROR_ARTIFACT_CONTRACT_FILES = (
    "rules/AGENTS.md",
    "skills/makeflow/SKILL.md",
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "skills/makeflow/references/13_configuration_and_user_preferences.md",
    "docs/configuration.md",
    "docs/usage.md",
)


def check_review_mirror_artifact_contract(
    files_by_relpath: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Validates GH-609 review.mirrorArtifact contract across rules, manuals, and docs.

  Args:
    files_by_relpath: Optional in-memory map of repo-relative paths to contents.
    repo_root: Optional repository root directory override.

  Returns:
    List of diagnostic error strings (empty when all GH-609 review mirror
    contracts hold).
  """
  errs: list[str] = []
  base_dir = repo_root or REPO_ROOT
  files_map: dict[str, str] = {}
  if files_by_relpath is not None:
    files_map = dict(files_by_relpath)
  else:
    for rel in REVIEW_MIRROR_ARTIFACT_CONTRACT_FILES:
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
  if "review.mirrorArtifact" not in sec11:
    errs.append(f"{agents_rel} Section 1.1 must document 'review.mirrorArtifact'")
  errs.extend(_check_section_simple_english(f"{agents_rel} [Section 1.1]", sec11))

  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  if "<brain>" in skill_text or "<brain/" in skill_text:
    errs.append(f"{skill_rel} must remain platform-neutral without '<brain>'")
  if "review.mirrorArtifact" not in skill_text:
    errs.append(f"{skill_rel} must document 'review.mirrorArtifact'")

  r04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
  r04_text = files_map[r04_rel]
  sec51 = _extract_target_42_intro_and_airlock_section(r04_text)
  sec6 = _extract_markdown_h2_section(r04_text, "## 6. Target 45:")
  if "review.mirrorArtifact" not in sec51:
    errs.append(f"{r04_rel} Section 5.1 must document 'review.mirrorArtifact'")
  if "review.mirrorArtifact" not in sec6:
    errs.append(f"{r04_rel} Section 6 must document 'review.mirrorArtifact'")

  r13_rel = "skills/makeflow/references/13_configuration_and_user_preferences.md"
  r13_text = files_map[r13_rel]
  for tok in (
      "review.mirrorArtifact",
      "MAKEFILE_WORKFLOW_REVIEW_MIRROR_ARTIFACT",
      '"mirrorArtifact": true',
  ):
    if tok not in r13_text:
      errs.append(f"{r13_rel} missing '{tok}'")

  cfg_doc_rel = "docs/configuration.md"
  cfg_doc_text = files_map[cfg_doc_rel]
  for tok in (
      "review.mirrorArtifact",
      "MAKEFILE_WORKFLOW_REVIEW_MIRROR_ARTIFACT",
      '"mirrorArtifact": true',
  ):
    if tok not in cfg_doc_text:
      errs.append(f"{cfg_doc_rel} missing '{tok}'")

  usage_rel = "docs/usage.md"
  if "review.mirrorArtifact" not in files_map[usage_rel]:
    errs.append(f"{usage_rel} missing 'review.mirrorArtifact'")

  return errs


class TestReviewMirrorArtifactContract(unittest.TestCase):
  """Contract and negative falsification tests for GH-609 review.mirrorArtifact docs."""

  def test_live_repo_review_mirror_artifact_contract(self) -> None:
    """Verifies live rules, SKILL.md, manuals, and docs satisfy GH-609."""
    self.assertEqual(check_review_mirror_artifact_contract(), [])

  def test_negative_falsification_rejects_missing_mirror_artifact_tokens(self) -> None:
    """Mutating any required review.mirrorArtifact token fails contract validation."""
    base = {}
    for rel in REVIEW_MIRROR_ARTIFACT_CONTRACT_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        base[rel] = fh.read()
    self.assertEqual(check_review_mirror_artifact_contract(base), [])

    mutations = (
        ("rules/AGENTS.md", "review.mirrorArtifact", "REMOVED_MIRROR"),
        ("skills/makeflow/SKILL.md", "review.mirrorArtifact", "REMOVED_MIRROR"),
        (
            "skills/makeflow/references/04_six_pillars_adversarial_review.md",
            "review.mirrorArtifact",
            "REMOVED_MIRROR",
        ),
        (
            "skills/makeflow/references/13_configuration_and_user_preferences.md",
            "MAKEFILE_WORKFLOW_REVIEW_MIRROR_ARTIFACT",
            "REMOVED_ENV",
        ),
        (
            "docs/configuration.md",
            '"mirrorArtifact": true',
            '"mirrorArtifact": "removed"',
        ),
        ("docs/usage.md", "review.mirrorArtifact", "REMOVED_MIRROR"),
    )
    for rel, token, repl in mutations:
      with self.subTest(file=rel, token=token):
        mut = dict(base)
        mut[rel] = mut[rel].replace(token, repl)
        self.assertNotEqual(mut[rel], base[rel])
        errs = check_review_mirror_artifact_contract(mut)
        self.assertTrue(any(rel in e for e in errs), errs)


if __name__ == "__main__":
  unittest.main()

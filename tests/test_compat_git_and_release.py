#!/usr/bin/env python3
"""Cross-agent compatibility contracts for Pure Git mode, rebase re-audit, and Target 90 release hygiene (GH-502)."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.candidate import split_into_sentences  # noqa: E402
from tests.cross_agent_helpers import (  # noqa: E402
    REPO_ROOT,
    TARGET_90_SUMMARY_ADAPTER_FILES,
    _check_prose_punctuation,
    _extract_markdown_h2_section,
    repo_path,
)


def validate_hosting_mode_and_pure_git_invariants():
  """Validates repository-scoped hosting discovery and Pure Git mode invariants (GH-76, SCAR-GIT-0030).

  Verifies:
  1. skills/makeflow/references/scars/git_and_shell.md documents SCAR-GIT-0030 with
     complete Four-Part Anatomy (**Wound**:, **Trap**:, **Permanent Reflex**:, **Socratic Probe**:),
     referencing repository-scoped hosting discovery (remote URL, gh binary, gh auth status, gh repo view).
  2. skills/makeflow/references/02_archaeology_and_planning.md references Target 15 hosting discovery
     under SCAR-GIT-0030.
  3. skills/makeflow/references/06_clean_commit_and_pr.md specifies Pure Git Mode bypass of gh pr create.
  4. skills/makeflow/references/07_ci_and_bot_triage.md specifies Target 75 local readiness and
     Target 80 local squash-merge for Pure Git Mode.
  5. skills/makeflow/SKILL.md documents hosting discovery / Pure Git Mode across Target 15,
     Target 60, Target 70, Target 75, and Target 80, staying within 24 KB ceiling.
  """
  errors = []

  # 1. Spoke reference: scars/git_and_shell.md
  spoke_rel = "skills/makeflow/references/scars/git_and_shell.md"
  spoke_path = repo_path(spoke_rel)
  if not os.path.exists(spoke_path):
    errors.append(f"Missing {spoke_rel}")
  else:
    with open(spoke_path, "r", encoding="utf-8") as f:
      spoke_text = f.read()
    if "SCAR-GIT-0030" not in spoke_text:
      errors.append(f"{spoke_rel} must document SCAR-GIT-0030")
    else:
      scar_section = (
          spoke_text.split("### SCAR-GIT-0030")[1].split("### SCAR-")[0]
          if "### SCAR-GIT-0030" in spoke_text
          else ""
      )
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        if f"**{field}**:" not in scar_section:
          errors.append(f"{spoke_rel} SCAR-GIT-0030 missing '**{field}**:'")
      for required_phrase in (
          "git remote get-url origin",
          "gh auth status",
          "gh repo view",
          "HOSTING_MODE: PURE_GIT",
      ):
        if required_phrase not in scar_section:
          errors.append(
              f"{spoke_rel} SCAR-GIT-0030 missing required phrase '{required_phrase}'"
          )

  # 2. Target 15 discovery: references/02_archaeology_and_planning.md
  arch_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  arch_path = repo_path(arch_rel)
  if not os.path.exists(arch_path):
    errors.append(f"Missing {arch_rel}")
  else:
    with open(arch_path, "r", encoding="utf-8") as f:
      arch_text = f.read()
    if "SCAR-GIT-0030" not in arch_text:
      errors.append(f"{arch_rel} must reference SCAR-GIT-0030 for hosting discovery")
    if "git remote get-url origin" not in arch_text:
      errors.append(
          f"{arch_rel} must reference 'git remote get-url origin' for hosting discovery"
      )

  # 3. Target 60 bypass: references/06_clean_commit_and_pr.md
  commit_rel = "skills/makeflow/references/06_clean_commit_and_pr.md"
  commit_path = repo_path(commit_rel)
  if not os.path.exists(commit_path):
    errors.append(f"Missing {commit_rel}")
  else:
    with open(commit_path, "r", encoding="utf-8") as f:
      commit_text = f.read()
    if "SCAR-GIT-0030" not in commit_text:
      errors.append(f"{commit_rel} must reference SCAR-GIT-0030")
    if "HOSTING_MODE: PURE_GIT" not in commit_text:
      errors.append(f"{commit_rel} must reference 'HOSTING_MODE: PURE_GIT'")

  # 4. Target 75 & 80 local readiness/merge: references/07_ci_and_bot_triage.md
  ci_rel = "skills/makeflow/references/07_ci_and_bot_triage.md"
  ci_path = repo_path(ci_rel)
  if not os.path.exists(ci_path):
    errors.append(f"Missing {ci_rel}")
  else:
    with open(ci_path, "r", encoding="utf-8") as f:
      ci_text = f.read()
    if "SCAR-GIT-0030" not in ci_text:
      errors.append(f"{ci_rel} must reference SCAR-GIT-0030")
    if "git merge --squash" not in ci_text:
      errors.append(
          f"{ci_rel} must reference 'git merge --squash' for Pure Git Mode landing"
      )
    if "git branch -D" not in ci_text:
      errors.append(
          f"{ci_rel} must document 'git branch -D' after 'git merge --squash'"
      )

  # 5. SKILL.md invariants and size ceiling
  skill_rel = "skills/makeflow/SKILL.md"
  skill_path = repo_path(skill_rel)
  if not os.path.exists(skill_path):
    errors.append(f"Missing {skill_rel}")
  else:
    with open(skill_path, "r", encoding="utf-8") as f:
      skill_text = f.read()
    if "SCAR-GIT-0030" not in skill_text:
      errors.append(f"{skill_rel} must reference SCAR-GIT-0030")
    if "HOSTING_MODE: PURE_GIT" not in skill_text:
      errors.append(f"{skill_rel} must reference 'HOSTING_MODE: PURE_GIT'")
    if "T50 -> T70" not in skill_text:
      errors.append(
          f"{skill_rel} must document bypassing Target 60 (T50 -> T70) when no remote exists"
      )
    skill_size = os.path.getsize(skill_path)
    if skill_size > 24576:
      errors.append(
          f"{skill_rel} exceeds 24 KB ceiling ({skill_size} bytes > 24576 bytes)"
      )

  return errors


def check_pre_push_conflict_text(commit_text):
  """Checks pre-push merge check instructions for autonomous rebase prohibition and human pause gate."""
  errors = []
  sec1_match = re.search(
      r"(?m)^##\s+1\.\s+Pre-Push Merge Check\b.*?(?=^##\s+2\b|\Z)",
      commit_text,
      re.DOTALL,
  )
  sec1_text = sec1_match.group(0) if sec1_match else commit_text

  # Autonomous rebase check: must not command autonomous rebase
  autonomous_patterns = [
      r"(?i)\brebase\s+onto\s+`?origin/main`?",
      r"(?i)\bstop at once\.\s*rebase\b",
      r"(?i)\bautonomously\s+rebase\b",
  ]
  for pat in autonomous_patterns:
    if re.search(pat, sec1_text):
      errors.append("must not command autonomous git rebase on conflict")
      break

  # Mandatory instructions on conflict
  required_phrases = [
      ("stop tool calls immediately without altering git state", "command stopping tool calls immediately without altering Git state"),
      ("scar-git-0025", "cite SCAR-GIT-0025 on conflict detection"),
      ("conflicting files", "command reporting conflicting files in chat"),
      ("operator direction", "require explicit operator direction before rebase or merge"),
  ]
  sec1_lower = sec1_text.lower()
  for token, desc in required_phrases:
    if token not in sec1_lower:
      errors.append(f"must {desc}")

  return errors


def check_scar_git_20_text(spoke_text):
  """Checks SCAR-GIT-0020 text for detection-only scope, autonomous rebase prohibition, and SCAR-GIT-0025 governance."""
  errors = []
  if "### SCAR-GIT-0020" not in spoke_text:
    errors.append("missing SCAR-GIT-0020")
    return errors

  section = spoke_text.split("### SCAR-GIT-0020")[1].split("### SCAR-")[0]
  sec_lower = section.lower()

  if "in-memory" not in sec_lower or "conflict detection" not in sec_lower:
    errors.append("SCAR-GIT-0020 must define pre-push check as an in-memory conflict detection check")

  if not any(phrase in sec_lower for phrase in [
      "never rebase autonomously",
      "forbid autonomous rebase",
      "prohibit autonomous rebase",
      "without human approval",
  ]):
    errors.append("SCAR-GIT-0020 must forbid autonomous rebase")

  if "scar-git-0025" not in sec_lower:
    errors.append("SCAR-GIT-0020 must reference SCAR-GIT-0025")
  if not any(phrase in sec_lower for phrase in ["operator approval", "human approval"]):
    errors.append("SCAR-GIT-0020 must mandate operator approval before rebase or merge")
  if "altering git state" not in sec_lower and "alter git state" not in sec_lower:
    errors.append("SCAR-GIT-0020 must mention altering Git state")

  return errors


def validate_pre_push_conflict_and_rebase_invariants():
  """Validates pre-push conflict handling and autonomous rebase prohibition invariants (GH-95, SCAR-GIT-0020, SCAR-GIT-0025).

  Verifies:
  1. skills/makeflow/references/06_clean_commit_and_pr.md does not command
     autonomous git rebase, commands stopping tool calls immediately without
     altering Git state, reporting conflicting files in chat, and pausing for
     explicit operator direction under SCAR-GIT-0025.
  2. skills/makeflow/references/scars/git_and_shell.md defines SCAR-GIT-0020 as
     an in-memory conflict detection check, forbids autonomous rebase, and
     mandates explicit human operator approval under SCAR-GIT-0025 before altering
     Git state.
  3. Negative falsification tests ensure corrupted instructions are caught.
  """
  errors = []

  # 1. 06_clean_commit_and_pr.md
  commit_rel = "skills/makeflow/references/06_clean_commit_and_pr.md"
  commit_path = repo_path(commit_rel)
  if not os.path.exists(commit_path):
    errors.append(f"Missing {commit_rel}")
  else:
    with open(commit_path, "r", encoding="utf-8") as f:
      commit_text = f.read()
    commit_errors = check_pre_push_conflict_text(commit_text)
    for err in commit_errors:
      errors.append(f"{commit_rel} {err}")

  # 2. scars/git_and_shell.md
  spoke_rel = "skills/makeflow/references/scars/git_and_shell.md"
  spoke_path = repo_path(spoke_rel)
  if not os.path.exists(spoke_path):
    errors.append(f"Missing {spoke_rel}")
  else:
    with open(spoke_path, "r", encoding="utf-8") as f:
      spoke_text = f.read()
    scar_errors = check_scar_git_20_text(spoke_text)
    for err in scar_errors:
      errors.append(f"{spoke_rel} {err}")

  # 3. Negative Falsification
  bad_pr_text = (
      "## 1. Pre-Push Merge Check (`SCAR-GIT-0020`)\n"
      "3. If `git merge-tree` reports conflict markers, stop at once. Rebase onto `origin/main`.\n"
      "## 2. Human Push Approval Gate\n"
  )
  bad_pr_errors = check_pre_push_conflict_text(bad_pr_text)
  if not bad_pr_errors or not any("autonomous" in e for e in bad_pr_errors):
    errors.append(
        "Negative falsification failed: autonomous rebase instruction in clean"
        " commit doc was not rejected"
    )

  incomplete_pr_text = (
      "## 1. Pre-Push Merge Check (`SCAR-GIT-0020`)\n"
      "3. If `git merge-tree` reports conflict markers, stop tool calls"
      " immediately without altering Git state. Print conflicting files.\n"
      "## 2. Human Push Approval Gate\n"
  )
  inc_pr_errors = check_pre_push_conflict_text(incomplete_pr_text)
  if not any("scar-git-0025" in e.lower() for e in inc_pr_errors):
    errors.append(
        "Negative falsification failed: missing SCAR-GIT-0025 in clean commit"
        " doc was not rejected"
    )
  if not any("operator direction" in e.lower() for e in inc_pr_errors):
    errors.append(
        "Negative falsification failed: missing operator direction in clean"
        " commit doc was not rejected"
    )

  bad_scar_text = (
      "### SCAR-GIT-0020: Pre-Push Merge Check\n"
      "- **Permanent Reflex**: Run `git merge-tree` and rebase onto main.\n"
      "### SCAR-GIT-0025\n"
  )
  bad_scar_errors = check_scar_git_20_text(bad_scar_text)
  if not bad_scar_errors or not any("in-memory" in e for e in bad_scar_errors):
    errors.append(
        "Negative falsification failed: missing in-memory detection in"
        " SCAR-GIT-0020 was not rejected"
    )
  if not any("scar-git-0025" in e.lower() for e in bad_scar_errors):
    errors.append(
        "Negative falsification failed: missing SCAR-GIT-0025 reference in"
        " SCAR-GIT-0020 was not rejected"
    )

  return errors


def check_mcp_t60_transitions(server_text, state_machine_text=None):
  """Checks VALID_TRANSITIONS['T60'] across lib/guards/turn_boundary.py, lib/gates/state_machine.py, and mcp/server.py."""
  errors = []
  if state_machine_text is not None:
    if not re.search(
        r"from\s+lib\.gates\.state_machine\s+import\b[^;]*\bVALID_TRANSITIONS\b",
        server_text,
        re.DOTALL,
    ):
      errors.append(
          "mcp/server.py must import and re-export VALID_TRANSITIONS from lib.gates.state_machine"
      )
    if not re.search(
        r"from\s+lib\.guards\.turn_boundary\s+import\b[^;]*\bVALID_TRANSITIONS\b",
        state_machine_text,
        re.DOTALL,
    ):
      errors.append(
          "lib/gates/state_machine.py must import VALID_TRANSITIONS from lib.guards.turn_boundary"
      )
    from lib.gates.state_machine import VALID_TRANSITIONS as sm_transitions
    from lib.guards.turn_boundary import VALID_TRANSITIONS as tb_transitions

    if sm_transitions != tb_transitions:
      errors.append(
          "lib/gates/state_machine.py VALID_TRANSITIONS diverged from lib/guards/turn_boundary.py"
      )
    targets = set(sm_transitions.get("T60", ()))
    if "T40" not in targets:
      errors.append("VALID_TRANSITIONS['T60'] must contain 'T40'")
    if "T70" not in targets:
      errors.append("VALID_TRANSITIONS['T60'] must contain 'T70'")
    return errors

  match = re.search(r'"T60"\s*:\s*\{([^}]+)\}', server_text)
  if not match:
    errors.append("VALID_TRANSITIONS missing 'T60' entry")
    return errors
  targets = {t.strip(' "\'') for t in match.group(1).split(",") if t.strip(' "\'')}
  if "T40" not in targets:
    errors.append("VALID_TRANSITIONS['T60'] must contain 'T40'")
  if "T70" not in targets:
    errors.append("VALID_TRANSITIONS['T60'] must contain 'T70'")
  return errors


def check_clean_commit_rebase_reaudit(commit_text):
  """Checks that 06_clean_commit_and_pr.md Section 1 mandates post-rebase approved_tree.txt locking, static checks, and critic re-dispatch under SCAR-PROC-0105."""
  errors = []
  sec1_match = re.search(
      r"(?m)^##\s+1\.\s+Pre-Push Merge Check\b.*?(?=^##\s+2\b|\Z)",
      commit_text,
      re.DOTALL,
  )
  sec1_text = sec1_match.group(0) if sec1_match else commit_text
  sec1_lower = sec1_text.lower()

  if "approved_tree.txt" not in sec1_text or "git write-tree" not in sec1_text:
    errors.append(
        "06_clean_commit_and_pr.md Section 1 must mandate re-locking approved_tree.txt (git add -A && git write-tree > .workflow/state/approved_tree.txt)"
    )
  if "make test-static" not in sec1_text:
    errors.append(
        "06_clean_commit_and_pr.md Section 1 must mandate pre-flight static checks (make test-static)"
    )
  if "adversarial-critic" not in sec1_lower:
    errors.append(
        "06_clean_commit_and_pr.md Section 1 must mandate re-dispatching adversarial-critic"
    )
  if "skills/makeflow/references/04_critic_protocol.md" not in sec1_text:
    errors.append(
        "06_clean_commit_and_pr.md Section 1 must include explicit manual path skills/makeflow/references/04_critic_protocol.md"
    )
  if "scar-proc-0105" not in sec1_lower:
    errors.append(
        "06_clean_commit_and_pr.md Section 1 must cite SCAR-PROC-0105"
    )
  return errors


def check_scars_rebase_reaudit(spoke_text):
  """Checks that scars/git_and_shell.md SCAR-GIT-0020 and SCAR-GIT-0023 document Merkle tree invalidation and critic re-audit upon rebase."""
  errors = []
  if "### SCAR-GIT-0020" not in spoke_text:
    errors.append("missing SCAR-GIT-0020 in scars/git_and_shell.md")
    return errors
  if "### SCAR-GIT-0023" not in spoke_text:
    errors.append("missing SCAR-GIT-0023 in scars/git_and_shell.md")
    return errors

  sec20 = spoke_text.split("### SCAR-GIT-0020")[1].split("### SCAR-")[0].lower()
  sec23 = spoke_text.split("### SCAR-GIT-0023")[1].split("### SCAR-")[0].lower()

  if not ("invalidate" in sec20 and ("merkle tree" in sec20 or "tree lock" in sec20)):
    errors.append("SCAR-GIT-0020 must document that human-approved rebase invalidates the staged Merkle tree")
  if not ("critic" in sec20 and ("re-audit" in sec20 or "re-dispatch" in sec20 or "review" in sec20)):
    errors.append("SCAR-GIT-0020 must document that human-approved rebase requires fresh critic re-audit")

  if not ("rebase" in sec23 and "invalidate" in sec23):
    errors.append("SCAR-GIT-0023 must document that human-approved rebase invalidates the Merkle tree")
  if not ("critic" in sec23 and ("re-audit" in sec23 or "re-dispatch" in sec23 or "review" in sec23)):
    errors.append("SCAR-GIT-0023 must document that human-approved rebase requires fresh critic re-audit")

  return errors


def check_agents_rule_1_10_rebase_reaudit(agents_text):
  """Checks that rules/AGENTS.md defines Rule 1.10 for Target 60 pre-push rebase critic re-audit invariant."""
  errors = []
  if not re.search(r"(?m)^###\s+1\.10\b", agents_text):
    errors.append("rules/AGENTS.md missing Section 1.10")
    return errors
  sec1_10_match = re.search(
      r"(?m)^###\s+1\.10\b.*?(?=^##\s+2\b|\Z)",
      agents_text,
      re.DOTALL,
  )
  sec1_10 = sec1_10_match.group(0) if sec1_10_match else agents_text
  sec1_10_lower = sec1_10.lower()

  if "target 60" not in sec1_10_lower:
    errors.append("rules/AGENTS.md Section 1.10 must reference Target 60")
  if "approved_tree.txt" not in sec1_10 and "write-tree" not in sec1_10:
    errors.append("rules/AGENTS.md Section 1.10 must mandate re-locking approved_tree.txt")
  if "make test-static" not in sec1_10:
    errors.append("rules/AGENTS.md Section 1.10 must require make test-static")
  if "adversarial-critic" not in sec1_10_lower:
    errors.append("rules/AGENTS.md Section 1.10 must mandate re-dispatching adversarial-critic")
  if "skills/makeflow/references/04_critic_protocol.md" not in sec1_10:
    errors.append("rules/AGENTS.md Section 1.10 must include explicit manual path skills/makeflow/references/04_critic_protocol.md")
  if "scar-proc-0105" not in sec1_10_lower:
    errors.append("rules/AGENTS.md Section 1.10 must reference SCAR-PROC-0105")
  return errors


def check_quickstart_mermaid_t60_rebase_loop(quickstart_text):
  """Checks that skills/makeflow/references/00_quickstart_and_mental_model.md includes T60 -> T40 loop."""
  errors = []
  if 'T60 -. "Rebase Conflict" .-> T40' not in quickstart_text:
    errors.append(
        'skills/makeflow/references/00_quickstart_and_mental_model.md Mermaid chart must contain \'T60 -. "Rebase Conflict" .-> T40\''
    )
  return errors


def validate_target_60_rebase_critic_reaudit_invariants():
  """Validates Target 60 pre-push rebase conflict resolution and critic re-audit invariants (GH-126).

  Verifies:
  1. mcp/server.py VALID_TRANSITIONS maps T60 to a set containing T40 and T70.
  2. skills/makeflow/references/06_clean_commit_and_pr.md Section 1 mandates
     re-locking approved_tree.txt, running make test-static, and re-dispatching
     adversarial-critic with explicit manual path references/04_six_pillars_adversarial_review.md
     under SCAR-PROC-0105 upon rebase.
  3. skills/makeflow/references/scars/git_and_shell.md SCAR-GIT-0020 and SCAR-GIT-0023
     document Merkle tree invalidation and fresh critic re-audit upon rebase.
  4. rules/AGENTS.md defines Rule 1.10 for the Target 60 pre-push rebase critic re-audit invariant.
  5. skills/makeflow/references/00_quickstart_and_mental_model.md Mermaid chart
     includes T60 -. "Rebase Conflict" .-> T40.
  6. Negative falsification tests verifying rejection of omitted instructions or missing DAG edge.
  """
  errors = []

  # 1. mcp/server.py + lib/gates/state_machine.py
  server_rel = "mcp/server.py"
  server_path = repo_path(server_rel)
  sm_rel = "lib/gates/state_machine.py"
  sm_path = repo_path(sm_rel)
  if not os.path.exists(server_path):
    errors.append(f"Missing {server_rel}")
  elif not os.path.exists(sm_path):
    errors.append(f"Missing {sm_rel}")
  else:
    with open(server_path, "r", encoding="utf-8") as f:
      server_text = f.read()
    with open(sm_path, "r", encoding="utf-8") as f:
      sm_text = f.read()
    errors.extend(check_mcp_t60_transitions(server_text, sm_text))

  # 2. references/06_clean_commit_and_pr.md
  commit_rel = "skills/makeflow/references/06_clean_commit_and_pr.md"
  commit_path = repo_path(commit_rel)
  if not os.path.exists(commit_path):
    errors.append(f"Missing {commit_rel}")
  else:
    with open(commit_path, "r", encoding="utf-8") as f:
      commit_text = f.read()
    errors.extend(check_clean_commit_rebase_reaudit(commit_text))

  # 3. references/scars/git_and_shell.md
  spoke_rel = "skills/makeflow/references/scars/git_and_shell.md"
  spoke_path = repo_path(spoke_rel)
  if not os.path.exists(spoke_path):
    errors.append(f"Missing {spoke_rel}")
  else:
    with open(spoke_path, "r", encoding="utf-8") as f:
      spoke_text = f.read()
    errors.extend(check_scars_rebase_reaudit(spoke_text))

  # 4. rules/AGENTS.md
  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if not os.path.exists(agents_path):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_text = f.read()
    errors.extend(check_agents_rule_1_10_rebase_reaudit(agents_text))

  # 5. references/00_quickstart_and_mental_model.md
  qs_rel = "skills/makeflow/references/00_quickstart_and_mental_model.md"
  qs_path = repo_path(qs_rel)
  if not os.path.exists(qs_path):
    errors.append(f"Missing {qs_rel}")
  else:
    with open(qs_path, "r", encoding="utf-8") as f:
      qs_text = f.read()
    errors.extend(check_quickstart_mermaid_t60_rebase_loop(qs_text))

  # 6. Negative Falsification Tests
  bad_mcp = 'VALID_TRANSITIONS = {"T60": {"T70"}}'
  bm_errors = check_mcp_t60_transitions(bad_mcp)
  if not any("t40" in e.lower() for e in bm_errors):
    errors.append("Negative falsification failed: mcp/server.py missing T40 was not rejected")

  bad_commit_no_tree = (
      "## 1. Pre-Push Merge Check (`SCAR-GIT-0020`)\n"
      "make test-static\n"
      "adversarial-critic skills/makeflow/references/04_critic_protocol.md SCAR-PROC-0105\n"
      "## 2. Push Gate\n"
  )
  if not check_clean_commit_rebase_reaudit(bad_commit_no_tree):
    errors.append("Negative falsification failed: clean commit missing approved_tree.txt was not rejected")

  bad_commit_no_critic = (
      "## 1. Pre-Push Merge Check (`SCAR-GIT-0020`)\n"
      "git add -A && git write-tree > .workflow/state/approved_tree.txt\n"
      "make test-static\n"
      "## 2. Push Gate\n"
  )
  if not check_clean_commit_rebase_reaudit(bad_commit_no_critic):
    errors.append("Negative falsification failed: clean commit missing critic re-audit was not rejected")

  bad_commit_no_path = (
      "## 1. Pre-Push Merge Check (`SCAR-GIT-0020`)\n"
      "git add -A && git write-tree > .workflow/state/approved_tree.txt\n"
      "make test-static\n"
      "adversarial-critic SCAR-PROC-0105\n"
      "## 2. Push Gate\n"
  )
  if not check_clean_commit_rebase_reaudit(bad_commit_no_path):
    errors.append("Negative falsification failed: clean commit missing 04 manual path was not rejected")

  bad_scars_no_inv = (
      "### SCAR-GIT-0020\nrebase critic re-audit\n"
      "### SCAR-GIT-0023\nrebase critic re-audit\n"
      "### SCAR-GIT-0024\n"
  )
  if not check_scars_rebase_reaudit(bad_scars_no_inv):
    errors.append("Negative falsification failed: scars missing Merkle tree invalidation was not rejected")

  bad_scars_no_critic = (
      "### SCAR-GIT-0020\nrebase invalidates Merkle tree lock\n"
      "### SCAR-GIT-0023\nrebase invalidates Merkle tree\n"
      "### SCAR-GIT-0024\n"
  )
  if not check_scars_rebase_reaudit(bad_scars_no_critic):
    errors.append("Negative falsification failed: scars missing critic re-audit was not rejected")

  bad_agents = "## 1. Rules\n### 1.9 Target 40\n## 2. Production Data"
  if not check_agents_rule_1_10_rebase_reaudit(bad_agents):
    errors.append("Negative falsification failed: AGENTS.md missing Rule 1.10 was not rejected")

  bad_quickstart = "flowchart LR\nT50 --> T60 --> T70"
  if not check_quickstart_mermaid_t60_rebase_loop(bad_quickstart):
    errors.append("Negative falsification failed: quickstart missing T60 -> T40 loop was not rejected")

  return errors


TARGET_90_RESOLUTION_COMMENT_FILES = (
    "skills/makeflow/SKILL.md",
    "skills/makeflow/references/12_request_history_ledger.md",
    "skills/makeflow/references/01_intake_and_branching.md",
)


def check_target_90_resolution_comment_invariants(
    files_map: dict[str, str] | None = None,
) -> list[str]:
  """Validates Target 90 ticket resolution comment instructions across skill and reference manuals (GH-197)."""
  if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
  from lib.scars.candidate import (
      count_words_in_sentence,
      mask_code_and_math_spans,
      split_into_sentences,
  )

  if files_map is None:
    files_map = {}
    for rel in TARGET_90_RESOLUTION_COMMENT_FILES:
      fpath = repo_path(rel)
      if os.path.isfile(fpath):
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  errs: list[str] = []
  for rel in TARGET_90_RESOLUTION_COMMENT_FILES:
    if rel not in files_map:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. skills/makeflow/SKILL.md Target 90 section
  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  t90_match = re.search(
      r"(?m)^###\s+Target 70, Target 75, Target 80, and Target 90\b.*?(?=^---|\n##\s+|\n###\s+|\Z)",
      skill_text,
      re.DOTALL,
  )
  t90_sec = t90_match.group(0) if t90_match else ""
  if not t90_sec:
    errs.append(
        f"{skill_rel} missing section '### Target 70, Target 75, Target 80, and Target 90'"
    )
  else:
    for req_tok in (
        "gh issue comment",
        "scripts/local_tickets.py close",
        "Target 90: Workflow Complete",
    ):
      if req_tok not in t90_sec:
        errs.append(
            f"{skill_rel} Target 90 section must reference '{req_tok}'"
        )
    step6_lines = [
        line.strip()
        for line in t90_sec.splitlines()
        if line.strip().startswith("6.")
    ]
    if not step6_lines:
      errs.append(f"{skill_rel} Target 90 section missing step 6")
    else:
      for step_line in step6_lines:
        errs.extend(_check_prose_punctuation(f"{skill_rel}#T90-step6", step_line))
        prose_body = re.sub(r"^\d+\.\s+", "", step_line)
        masked = mask_code_and_math_spans(prose_body)
        for sent in split_into_sentences(masked):
          wc = count_words_in_sentence(sent)
          if wc > 20:
            errs.append(
                f"{skill_rel}#T90-step6 sentence exceeds 20-word procedural limit ({wc} words): {sent}"
            )

  # 2. skills/makeflow/references/12_request_history_ledger.md Section 4
  ledger_rel = "skills/makeflow/references/12_request_history_ledger.md"
  ledger_text = files_map[ledger_rel]
  sec4 = _extract_markdown_h2_section(
      ledger_text, "## 4. Update Steps at Target 90"
  )
  if not sec4.strip():
    errs.append(
        f"{ledger_rel} missing required section '## 4. Update Steps at Target 90'"
    )
  else:
    for req_tok in (
        "Target 90: Workflow Complete",
        "gh issue comment",
        "--body-file",
        "python3 scripts/local_tickets.py close",
        "--comment-file",
    ):
      if req_tok not in sec4:
        errs.append(
            f"{ledger_rel} Section 4 must reference '{req_tok}'"
        )
    sec4_lower = sec4.lower()
    if "high-level" not in sec4_lower and "summary" not in sec4_lower:
      errs.append(
          f"{ledger_rel} Section 4 must specify posting a high-level resolution summary"
      )
    errs.extend(_check_prose_punctuation(f"{ledger_rel}#Section4", sec4))
    in_fence = False
    for idx, raw_line in enumerate(sec4.splitlines(), start=1):
      stripped = raw_line.strip()
      if stripped.startswith("```"):
        in_fence = not in_fence
        continue
      if in_fence or not stripped or stripped.startswith("#"):
        continue
      prose_body = re.sub(r"^(?:-\s+|\d+\.\s+)", "", stripped)
      masked = mask_code_and_math_spans(prose_body)
      for sent in split_into_sentences(masked):
        wc = count_words_in_sentence(sent)
        if wc > 25:
          errs.append(
              f"{ledger_rel}#Section4:{idx} sentence exceeds 25-word limit ({wc} words): {sent}"
          )

  # 3. skills/makeflow/references/01_intake_and_branching.md Local Ticket Store
  intake_rel = "skills/makeflow/references/01_intake_and_branching.md"
  intake_text = files_map[intake_rel]
  if "python3 scripts/local_tickets.py close" not in intake_text or (
      "--comment" not in intake_text and "--comment-file" not in intake_text
  ):
    errs.append(
        f"{intake_rel} must document 'python3 scripts/local_tickets.py close' with '--comment' or '--comment-file'"
    )

  return errs


class TestTarget90ResolutionCommentInvariants(unittest.TestCase):
  """Hermetic unit and negative falsification tests for Target 90 ticket resolution comments (GH-197)."""

  def test_live_repository_target_90_resolution_comment_invariants(self):
    """Verifies live repository manuals satisfy Target 90 ticket resolution comment rules."""
    self.assertEqual(check_target_90_resolution_comment_invariants(), [])

  def test_negative_falsification_target_90_resolution_comment_in_tempdir(self):
    """Verifies omitting Target 90 resolution comment tokens or violating Simple English fails validation."""
    with tempfile.TemporaryDirectory() as tmpdir:
      base_files: dict[str, str] = {}
      for rel in TARGET_90_RESOLUTION_COMMENT_FILES:
        src_path = repo_path(rel)
        dst_path = os.path.join(tmpdir, rel)
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        with open(src_path, "r", encoding="utf-8") as f:
          text = f.read()
        with open(dst_path, "w", encoding="utf-8") as f:
          f.write(text)
        base_files[rel] = text

      self.assertEqual(
          check_target_90_resolution_comment_invariants(base_files), []
      )

      # 1. Omitting gh issue comment from SKILL.md or 12_request_history_ledger.md fails validation
      for target_rel in (
          "skills/makeflow/SKILL.md",
          "skills/makeflow/references/12_request_history_ledger.md",
      ):
        mut_no_gh = dict(base_files)
        mut_no_gh[target_rel] = mut_no_gh[target_rel].replace(
            "gh issue comment", "gh issue view"
        )
        errs_no_gh = check_target_90_resolution_comment_invariants(mut_no_gh)
        self.assertTrue(
            any(target_rel in e and "gh issue comment" in e for e in errs_no_gh),
            f"Expected missing 'gh issue comment' error in {target_rel}, got: {errs_no_gh}",
        )

      # 2. Omitting Target 90: Workflow Complete from 12_request_history_ledger.md fails validation
      ledger_rel = "skills/makeflow/references/12_request_history_ledger.md"
      mut_no_banner = dict(base_files)
      mut_no_banner[ledger_rel] = mut_no_banner[ledger_rel].replace(
          "Target 90: Workflow Complete", "Workflow Done"
      )
      errs_no_banner = check_target_90_resolution_comment_invariants(
          mut_no_banner
      )
      self.assertTrue(
          any(
              ledger_rel in e and "Target 90: Workflow Complete" in e
              for e in errs_no_banner
          ),
          f"Expected missing 'Target 90: Workflow Complete' error, got: {errs_no_banner}",
      )

      # 3. Omitting --comment / --comment-file from 01_intake_and_branching.md fails validation
      intake_rel = "skills/makeflow/references/01_intake_and_branching.md"
      mut_no_comment_flag = dict(base_files)
      mut_no_comment_flag[intake_rel] = (
          mut_no_comment_flag[intake_rel]
          .replace("--comment-file", "--flag-omitted")
          .replace("--comment", "--flag-omitted")
      )
      errs_no_flag = check_target_90_resolution_comment_invariants(
          mut_no_comment_flag
      )
      self.assertTrue(
          any(intake_rel in e and "--comment" in e for e in errs_no_flag),
          f"Expected missing '--comment' error in {intake_rel}, got: {errs_no_flag}",
      )

      # 4. Injecting a >25-word sentence or semicolon into Section 4 of 12_request_history_ledger.md fails validation
      mut_long_sec4 = dict(base_files)
      mut_long_sec4[ledger_rel] = mut_long_sec4[ledger_rel].replace(
          "## 4. Update Steps at Target 90\n",
          "## 4. Update Steps at Target 90\n\n"
          "1. When you finish merging the pull request at the end of the workflow, always write an unnecessarily long and verbose sentence that contains far more than twenty five words in total.\n",
      )
      errs_long_sec4 = check_target_90_resolution_comment_invariants(
          mut_long_sec4
      )
      self.assertTrue(
          any(
              ledger_rel in e and "exceeds 25-word limit" in e
              for e in errs_long_sec4
          ),
          f"Expected >25-word sentence rejection in {ledger_rel}, got: {errs_long_sec4}",
      )

      mut_semi_sec4 = dict(base_files)
      mut_semi_sec4[ledger_rel] = mut_semi_sec4[ledger_rel].replace(
          "## 4. Update Steps at Target 90\n",
          "## 4. Update Steps at Target 90\n\n"
          "1. Close the ticket; push the branch.\n",
      )
      errs_semi_sec4 = check_target_90_resolution_comment_invariants(
          mut_semi_sec4
      )
      self.assertTrue(
          any(ledger_rel in e and "semicolon" in e for e in errs_semi_sec4),
          f"Expected semicolon rejection in {ledger_rel}, got: {errs_semi_sec4}",
      )


TARGET_90_CHANGELOG_FILES = (
    "CHANGELOG.md",
    "plugin.json",
    ".claude-plugin/plugin.json",
    ".codex-plugin/plugin.json",
    ".grok-plugin/plugin.json",
    ".grok-plugin/marketplace.json",
    "skills/makeflow/SKILL.md",
    "skills/makeflow/references/12_request_history_ledger.md",
    "skills/makeflow/references/03_tdd_and_code_quality.md",
    "skills/makeflow/references/04_critic_protocol.md",
    "skills/makeflow/references/07_ci_and_bot_triage.md",
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
    "README.md",
    "rules/AGENTS.md",
    *TARGET_90_SUMMARY_ADAPTER_FILES,
)


def _discover_semver_git_tags(base_dir: str) -> set[str]:
  """Returns normalized X.Y.Z tags present in base_dir when a Git repo exists."""
  if not os.path.exists(os.path.join(base_dir, ".git")):
    return set()
  res = subprocess.run(
      ["git", "tag", "-l"],
      cwd=base_dir,
      capture_output=True,
      text=True,
      check=False,
      timeout=5,
  )
  if res.returncode != 0:
    return set()
  tags: set[str] = set()
  for raw in res.stdout.splitlines():
    tok = raw.strip().lstrip("v")
    if re.match(r"^\d+\.\d+\.\d+$", tok):
      tags.add(tok)
  return tags


def check_target_90_changelog_and_release_invariants(
    files_map: dict[str, str] | None = None,
    repo_root: str | None = None,
    known_tags: set[str] | None = None,
) -> list[str]:
  """Validates Keep-a-Changelog workflow, Target 90 release prompting, and manifest metadata (GH-211)."""
  if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
  from lib.scars.candidate import (
      _CONTRACTION_RE,
      count_words_in_sentence,
      mask_code_and_math_spans,
      split_into_sentences,
  )

  base_dir = repo_root or REPO_ROOT
  from_disk = files_map is None
  if files_map is None:
    files_map = {}
    for rel in TARGET_90_CHANGELOG_FILES:
      fpath = os.path.join(base_dir, rel)
      if os.path.isfile(fpath):
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  errs: list[str] = []
  for rel in TARGET_90_CHANGELOG_FILES:
    if rel not in files_map:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. Manifest author.name and unified SemVer version across manifests
  manifest_versions: dict[str, str] = {}
  for m_rel in (
      "plugin.json",
      ".claude-plugin/plugin.json",
      ".codex-plugin/plugin.json",
      ".grok-plugin/plugin.json",
  ):
    try:
      m_data = json.loads(files_map[m_rel])
    except json.JSONDecodeError as exc:
      errs.append(f"{m_rel} is invalid JSON: {exc}")
      continue
    ver = m_data.get("version")
    if not isinstance(ver, str) or not re.match(r"^\d+\.\d+\.\d+$", ver):
      errs.append(f"{m_rel} must declare a valid SemVer X.Y.Z version")
    else:
      manifest_versions[m_rel] = ver
    if m_rel == "plugin.json":
      author_obj = m_data.get("author")
      if not isinstance(author_obj, dict) or author_obj.get("name") != "Mark Hedges":
        errs.append("plugin.json author.name must be 'Mark Hedges'")
  grok_mp_rel = ".grok-plugin/marketplace.json"
  try:
    grok_mp = json.loads(files_map[grok_mp_rel])
    mp_plugins = grok_mp.get("plugins") if isinstance(grok_mp, dict) else None
    mp_ver = (
        mp_plugins[0].get("version")
        if isinstance(mp_plugins, list)
        and mp_plugins
        and isinstance(mp_plugins[0], dict)
        else None
    )
    if not isinstance(mp_ver, str) or not re.match(r"^\d+\.\d+\.\d+$", mp_ver):
      errs.append(
          f"{grok_mp_rel} plugins[0] must declare a valid SemVer X.Y.Z version"
      )
    else:
      manifest_versions[grok_mp_rel] = mp_ver
  except json.JSONDecodeError as exc:
    errs.append(f"{grok_mp_rel} is invalid JSON: {exc}")
  if len(set(manifest_versions.values())) > 1:
    errs.append(
        f"Manifest versions diverge across manifests: {manifest_versions}"
    )

  canonical_ver = (
      manifest_versions.get("plugin.json")
      if len(set(manifest_versions.values())) == 1
      else None
  )
  if known_tags is not None:
    resolved_tags = {t.lstrip("v") for t in known_tags}
  elif from_disk:
    resolved_tags = _discover_semver_git_tags(base_dir)
  else:
    resolved_tags = set()

  # 2. CHANGELOG.md format, backed-only release headings, and Simple English checks
  changelog_text = files_map["CHANGELOG.md"]
  if not re.search(r"(?m)^#\s+Changelog\b", changelog_text):
    errs.append("CHANGELOG.md must begin with '# Changelog' heading")
  if "## [Unreleased]" not in changelog_text:
    errs.append("CHANGELOG.md must include '## [Unreleased]' section")

  for rel_ver in re.findall(
      r"(?m)^##\s+\[(?!Unreleased\b)(\d+\.\d+\.\d+)\]", changelog_text
  ):
    is_tagged = rel_ver in resolved_tags
    is_active_release_bump = (
        canonical_ver is not None
        and rel_ver == canonical_ver
        and (canonical_ver not in ("0.0.1", "1.4.1") or is_tagged)
    )
    if not is_tagged and not is_active_release_bump:
      errs.append(
          "CHANGELOG.md must not contain fabricated release version heading:"
          f" ## [{rel_ver}]"
      )

  in_fence = False
  for raw_line in changelog_text.splitlines():
    stripped = raw_line.strip()
    if stripped.startswith("```"):
      in_fence = not in_fence
      continue
    if (
        in_fence
        or not stripped
        or stripped.startswith("#")
        or stripped.startswith("<!--")
    ):
      continue
    errs.extend(_check_prose_punctuation("CHANGELOG.md", stripped))
    no_code = re.sub(r"`[^`]*`", "", stripped)
    cmatch = _CONTRACTION_RE.search(no_code)
    if cmatch:
      errs.append(
          f"CHANGELOG.md contains forbidden contraction '{cmatch.group(0)}' in prose"
      )
    body = re.sub(r"^(?:-\s+|\*\s+|\d+\.\s+)", "", stripped)
    masked = mask_code_and_math_spans(body)
    for sent in split_into_sentences(masked):
      wc = count_words_in_sentence(sent)
      if wc > 25:
        errs.append(
            f"CHANGELOG.md sentence exceeds 25-word limit ({wc} words): {sent}"
        )

  # 3. skills/makeflow/SKILL.md budget and Target 90 changelog/release tokens
  skill_rel = "skills/makeflow/SKILL.md"
  skill_text = files_map[skill_rel]
  skill_bytes = len(skill_text.encode("utf-8"))
  if skill_bytes > 24576:
    errs.append(
        f"{skill_rel} exceeds 24576-byte budget ({skill_bytes} bytes)"
    )
  t90_row = next(
      (line for line in skill_text.splitlines() if "| `90` |" in line), ""
  )
  if "CHANGELOG.md" not in t90_row:
    errs.append(f"{skill_rel} Target 90 table row must reference 'CHANGELOG.md'")

  t90_sec_match = re.search(
      r"(?m)^###\s+Target 70, Target 75, Target 80, and Target 90\b.*?(?=^---|\n##\s+|\n###\s+|\Z)",
      skill_text,
      re.DOTALL,
  )
  t90_sec = t90_sec_match.group(0) if t90_sec_match else ""
  step6_lines = [
      line.strip()
      for line in t90_sec.splitlines()
      if line.strip().startswith("6.")
  ]
  if not step6_lines or "CHANGELOG.md" not in step6_lines[0]:
    errs.append(f"{skill_rel} Target 90 step 6 must reference 'CHANGELOG.md'")
  elif "release" not in step6_lines[0].lower():
    errs.append(f"{skill_rel} Target 90 step 6 must prompt for a release")
  if step6_lines:
    for prefix_tok in ("- GH-", "- LOCAL-"):
      if prefix_tok not in step6_lines[0]:
        errs.append(
            f"{skill_rel} Target 90 step 6 must include ticket-prefixed"
            f" CHANGELOG.md example '{prefix_tok}'"
        )
    for ledger_check_tok in (
        "history_ledger.py validate",
        "changelog.py validate",
        "make docs-check",
    ):
      if ledger_check_tok not in step6_lines[0]:
        errs.append(
            f"{skill_rel} Target 90 step 6 must require running '{ledger_check_tok}'"
            " before committing or pushing ledger and CHANGELOG.md updates"
        )
      elif "push `origin main`" in step6_lines[0] and (
          step6_lines[0].index(ledger_check_tok)
          > step6_lines[0].index("push `origin main`")
      ):
        errs.append(
            f"{skill_rel} Target 90 step 6 must require '{ledger_check_tok}' before"
            " pushing `origin main`"
        )

  # 4. 12_request_history_ledger.md two-stage changelog & release prompt
  ledger_rel = "skills/makeflow/references/12_request_history_ledger.md"
  ledger_text = files_map[ledger_rel]
  for mode_heading in (
      "### Mode 1: Pull Request Mode with Branch Protection",
      "### Mode 2: Pull Request Mode with Direct Push Allowed",
      "### Mode 3: Pure Git Mode",
      "## 4. Update Steps at Target 90",
  ):
    if mode_heading not in ledger_text:
      errs.append(f"{ledger_rel} missing heading '{mode_heading}'")
  if "CHANGELOG.md" not in ledger_text or "## [Unreleased]" not in ledger_text:
    errs.append(
        f"{ledger_rel} must describe updating CHANGELOG.md under ## [Unreleased]"
    )

  mode1_match = re.search(
      r"(?m)^### Mode 1: Pull Request Mode with Branch Protection\b.*?(?=^### Mode 2:|\Z)",
      ledger_text,
      re.DOTALL,
  )
  mode1_sec = mode1_match.group(0) if mode1_match else ""
  if "docs(changelog):" not in mode1_sec:
    errs.append(f"{ledger_rel} Mode 1 must reference 'docs(changelog):'")

  mode2_match = re.search(
      r"(?m)^### Mode 2: Pull Request Mode with Direct Push Allowed\b.*?(?=^### Mode 3:|\Z)",
      ledger_text,
      re.DOTALL,
  )
  mode2_sec = mode2_match.group(0) if mode2_match else ""
  for ledger_check_tok in (
      "history_ledger.py validate",
      "changelog.py validate",
      "make docs-check",
  ):
    if ledger_check_tok not in mode2_sec:
      errs.append(
          f"{ledger_rel} Mode 2 must require running '{ledger_check_tok}' before committing and pushing to main"
      )
    elif "git commit" in mode2_sec and (
        mode2_sec.index(ledger_check_tok) > mode2_sec.index("git commit")
    ):
      errs.append(
          f"{ledger_rel} Mode 2 must require '{ledger_check_tok}' before 'git commit'"
      )

  mode3_match = re.search(
      r"(?m)^### Mode 3: Pure Git Mode\b.*?(?=^## 4\.|\Z)",
      ledger_text,
      re.DOTALL,
  )
  mode3_sec = mode3_match.group(0) if mode3_match else ""
  for ledger_check_tok in (
      "history_ledger.py validate",
      "changelog.py validate",
      "make docs-check",
  ):
    if ledger_check_tok not in mode3_sec:
      errs.append(
          f"{ledger_rel} Mode 3 must require running '{ledger_check_tok}' before committing and pushing to main"
      )
    elif "git commit" in mode3_sec and (
        mode3_sec.index(ledger_check_tok) > mode3_sec.index("git commit")
    ):
      errs.append(
          f"{ledger_rel} Mode 3 must require '{ledger_check_tok}' before 'git commit'"
      )

  sec4 = _extract_markdown_h2_section(
      ledger_text, "## 4. Update Steps at Target 90"
  )
  for req_tok in (
      "CHANGELOG.md",
      "## [Unreleased]",
      "ask_question",
      "patch",
      "minor",
      "major",
      "release/v",
      "test",
      "Keep an empty `## [Unreleased]`",
      "asks to create",
      "- GH-",
      "- LOCAL-",
      "scripts/changelog.py",
  ):
    if req_tok not in sec4:
      errs.append(f"{ledger_rel} Section 4 must reference '{req_tok}'")
  history_commit_tok = 'git commit -m "docs(history):'
  if history_commit_tok not in sec4:
    errs.append(
        f"{ledger_rel} Section 4 must reference '{history_commit_tok}'"
    )
  else:
    pre_history_commit = sec4.split(history_commit_tok, 1)[0]
    for ledger_check_tok in (
        "history_ledger.py validate",
        "changelog.py validate",
        "make docs-check",
    ):
      if ledger_check_tok not in pre_history_commit:
        errs.append(
            f"{ledger_rel} Section 4 must require running '{ledger_check_tok}' before '{history_commit_tok}'"
        )
    post_history_commit = sec4.split(history_commit_tok, 1)[1]
    if "make test" not in post_history_commit:
      errs.append(
          f"{ledger_rel} Section 4 release steps must still require running 'make test'"
      )
    semver_prompt_idx = post_history_commit.find("ask_question")
    push_main_idx = post_history_commit.find("git push origin main")
    if push_main_idx == -1:
      errs.append(
          f"{ledger_rel} Section 4 must reference 'git push origin main' after the SemVer decision"
      )
    elif semver_prompt_idx == -1 or push_main_idx < semver_prompt_idx:
      errs.append(
          f"{ledger_rel} Section 4 must defer 'git push origin main' until after the SemVer ask_question prompt (GH-924)"
      )
    if "git push origin main vX.Y.Z" not in post_history_commit:
      errs.append(
          f"{ledger_rel} Section 4 release step must push commits and tag together via 'git push origin main vX.Y.Z' (GH-924)"
      )
  if sec4.count('git commit -m "docs(release): cut vX.Y.Z"') < 2:
    errs.append(
        f"{ledger_rel} Section 4 release step must specify 'git commit -m \"docs(release): cut vX.Y.Z\"' for both Mode 1 and Mode 2/3"
    )

  # 5. Sibling docs & rules alignment
  r03_rel = "skills/makeflow/references/03_tdd_and_code_quality.md"
  r03_text = files_map[r03_rel]
  if (
      "## [Unreleased]" not in r03_text
      or "CHANGELOG.md" not in r03_text
      or "If behavior changes," not in r03_text
      or "SCAR-DOC-18" in r03_text
  ):
    errs.append(
        f"{r03_rel} must document CHANGELOG.md and ## [Unreleased] with condition-first syntax and valid SCAR-DOC-0016 citation"
    )

  r04_rel = "skills/makeflow/references/04_critic_protocol.md"
  if "## [Unreleased]" not in files_map[r04_rel] or "CHANGELOG.md" not in files_map[r04_rel]:
    errs.append(
        f"{r04_rel} Pillar 1 must check CHANGELOG.md and ## [Unreleased] hygiene"
    )

  r07_rel = "skills/makeflow/references/07_ci_and_bot_triage.md"
  if "CHANGELOG.md" not in files_map[r07_rel]:
    errs.append(
        f"{r07_rel} Target 75 must include CHANGELOG.md before landing on protected main"
    )

  r09_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  r09_sec31_match = re.search(
      r"(?m)^### 3\.1 Ticket-Scoped Core Scars\b.*?(?=^### 3\.2|\Z)",
      files_map[r09_rel],
      re.DOTALL,
  )
  r09_sec31 = r09_sec31_match.group(0) if r09_sec31_match else ""
  if "CHANGELOG.md" not in r09_sec31 or "release" not in r09_sec31.lower():
    errs.append(
        f"{r09_rel} Section 3.1 step 6 must reference CHANGELOG.md and release prompting"
    )

  for summary_rel in (
      "README.md",
      "rules/AGENTS.md",
      *TARGET_90_SUMMARY_ADAPTER_FILES,
  ):
    if "CHANGELOG.md" not in files_map[summary_rel]:
      errs.append(
          f"{summary_rel} must reference CHANGELOG.md in Target 90 guidance"
      )

  return errs


class TestTarget90ChangelogAndReleaseInvariants(unittest.TestCase):
  """Regression and negative falsification tests for GH-211 CHANGELOG.md and Target 90 release workflow."""

  def _load_base_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in TARGET_90_CHANGELOG_FILES:
      fpath = repo_path(rel)
      with open(fpath, "r", encoding="utf-8") as f:
        loaded[rel] = f.read()
    return loaded

  def test_repo_target90_changelog_and_release_files_pass(self):
    errs = check_target_90_changelog_and_release_invariants()
    self.assertEqual(errs, [])

  def test_negative_falsifications_caught(self):
    base = self._load_base_files()

    # 1. Missing CHANGELOG.md in isolated tempdir repo root
    with tempfile.TemporaryDirectory() as td:
      for rel, content in base.items():
        if rel == "CHANGELOG.md":
          continue
        dest = os.path.join(td, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
          f.write(content)
      errs_missing = check_target_90_changelog_and_release_invariants(repo_root=td)
      self.assertTrue(
          any("Missing CHANGELOG.md" in e for e in errs_missing),
          f"Expected missing CHANGELOG.md rejection, got: {errs_missing}",
      )

    # 2. Missing ## [Unreleased]
    mut_no_unrel = dict(base)
    mut_no_unrel["CHANGELOG.md"] = "# Changelog\n\n- Added a feature.\n"
    errs_no_unrel = check_target_90_changelog_and_release_invariants(mut_no_unrel)
    self.assertTrue(
        any("## [Unreleased]" in e for e in errs_no_unrel),
        f"Expected missing ## [Unreleased] rejection, got: {errs_no_unrel}",
    )

    # 3. Fabricated historical release heading (no tags exist)
    mut_fab = dict(base)
    mut_fab["CHANGELOG.md"] += "\n## [1.4.1] - 2026-01-01\n- Legacy notes.\n"
    errs_fab = check_target_90_changelog_and_release_invariants(mut_fab)
    self.assertTrue(
        any("fabricated release version heading" in e for e in errs_fab),
        f"Expected fabricated release heading rejection, got: {errs_fab}",
    )

    mut_fab_001 = dict(base)
    mut_fab_001["CHANGELOG.md"] += (
        "\n## [0.0.1] - 2026-01-01\n- Initial notes.\n"
    )
    errs_fab_001 = check_target_90_changelog_and_release_invariants(mut_fab_001)
    self.assertTrue(
        any("fabricated release version heading" in e for e in errs_fab_001),
        f"Expected fabricated 0.0.1 heading rejection, got: {errs_fab_001}",
    )

    # 4. Over-25-word sentence and contraction in CHANGELOG.md
    mut_verbose = dict(base)
    mut_verbose["CHANGELOG.md"] += (
        "\n- This entry deliberately includes far more than twenty five words"
        " inside a single descriptive bullet sentence so Simple English"
        " checks catch overly complex release notes quickly.\n"
    )
    errs_verbose = check_target_90_changelog_and_release_invariants(mut_verbose)
    self.assertTrue(
        any("exceeds 25-word limit" in e for e in errs_verbose),
        f"Expected >25-word rejection in CHANGELOG.md, got: {errs_verbose}",
    )

    for bad_line, expected_tok in (
        ("\n- We don't break existing commands.\n", "contraction"),
        ("\n- We cannot't break existing commands.\n", "contraction"),
        ("\n- We didn't skip existing checks.\n", "contraction"),
        ("\n- Validate bullets; reject invalid lines.\n", "semicolon"),
        ("\n- Validate bullets\u2014reject invalid lines.\n", "em-dash"),
    ):
      mut_prose = dict(base)
      mut_prose["CHANGELOG.md"] += bad_line
      errs_prose = check_target_90_changelog_and_release_invariants(mut_prose)
      self.assertTrue(
          any(expected_tok in e for e in errs_prose),
          f"Expected {expected_tok} rejection for {bad_line!r} in CHANGELOG.md, got: {errs_prose}",
      )

    from lib.scars.candidate import _CONTRACTION_RE

    self.assertIsNotNone(_CONTRACTION_RE.search("cannot't"))
    self.assertIsNotNone(_CONTRACTION_RE.search("didn't"))

    # 5. Wrong plugin.json author or mismatched manifest version
    mut_author = dict(base)
    plugin_data = json.loads(mut_author["plugin.json"])
    plugin_data["author"]["name"] = "Other Author"
    mut_author["plugin.json"] = json.dumps(plugin_data)
    errs_author = check_target_90_changelog_and_release_invariants(mut_author)
    self.assertTrue(
        any("Mark Hedges" in e for e in errs_author),
        f"Expected author rejection, got: {errs_author}",
    )

    mut_str_author = dict(base)
    str_author_data = json.loads(mut_str_author["plugin.json"])
    str_author_data["author"] = "Mark Hedges"
    mut_str_author["plugin.json"] = json.dumps(str_author_data)
    errs_str_author = check_target_90_changelog_and_release_invariants(
        mut_str_author
    )
    self.assertTrue(
        any("Mark Hedges" in e for e in errs_str_author),
        f"Expected non-dict author rejection, got: {errs_str_author}",
    )

    mut_mismatch = dict(base)
    claude_data = json.loads(mut_mismatch[".claude-plugin/plugin.json"])
    claude_data["version"] = "9.9.9"
    mut_mismatch[".claude-plugin/plugin.json"] = json.dumps(claude_data)
    errs_mismatch = check_target_90_changelog_and_release_invariants(mut_mismatch)
    self.assertTrue(
        any("diverge" in e for e in errs_mismatch),
        f"Expected manifest version divergence rejection, got: {errs_mismatch}",
    )

    # 6. Omitting ask_question, release/v, docs(changelog):, ticket-prefix, or make test guidance in 12_request_history_ledger.md
    ledger_rel = "skills/makeflow/references/12_request_history_ledger.md"
    for bad_tok in (
        "ask_question",
        "release/v",
        "docs(changelog):",
        "asks to create",
        "Keep an empty `## [Unreleased]`",
        "- GH-",
        "- LOCAL-",
        "scripts/changelog.py",
    ):
      mut_ledger = dict(base)
      mut_ledger[ledger_rel] = mut_ledger[ledger_rel].replace(bad_tok, "REMOVED")
      errs_ledger = check_target_90_changelog_and_release_invariants(mut_ledger)
      self.assertTrue(
          any(bad_tok in e for e in errs_ledger),
          f"Expected '{bad_tok}' rejection, got: {errs_ledger}",
      )

    # 6b. Omitting or deferring ledger/changelog/docs-check in Mode 2, Mode 3, or Section 4 before ledger commit
    mode2_match = re.search(
        r"(?ms)^### Mode 2: Pull Request Mode with Direct Push Allowed\b.*?(?=^### Mode 3:|\Z)",
        base[ledger_rel],
    )
    self.assertIsNotNone(mode2_match)
    mut_mode2_missing = dict(base)
    mut_mode2_missing[ledger_rel] = base[ledger_rel].replace(
        mode2_match.group(0),
        mode2_match.group(0).replace("make docs-check", "lint"),
    )
    errs_mode2_missing = check_target_90_changelog_and_release_invariants(
        mut_mode2_missing
    )
    self.assertTrue(
        any("Mode 2" in e and "make docs-check" in e for e in errs_mode2_missing),
        f"Expected Mode 2 missing make docs-check rejection, got: {errs_mode2_missing}",
    )

    mut_mode2_order = dict(base)
    mut_mode2_order[ledger_rel] = base[ledger_rel].replace(
        mode2_match.group(0),
        "### Mode 2: Pull Request Mode with Direct Push Allowed\n\n"
        "1. Commit the updates with `git commit -m \"docs(history): record <id>\"`.\n"
        "2. Run `history_ledger.py validate`, `changelog.py validate`, and `make docs-check`.\n"
        "3. Push with `git push origin main`.\n\n",
    )
    errs_mode2_order = check_target_90_changelog_and_release_invariants(
        mut_mode2_order
    )
    self.assertTrue(
        any("Mode 2" in e and "before 'git commit'" in e for e in errs_mode2_order),
        f"Expected Mode 2 ordering rejection, got: {errs_mode2_order}",
    )

    mode3_match = re.search(
        r"(?ms)^### Mode 3: Pure Git Mode\b.*?(?=^## 4\.|\Z)",
        base[ledger_rel],
    )
    self.assertIsNotNone(mode3_match)
    mut_mode3_missing = dict(base)
    mut_mode3_missing[ledger_rel] = base[ledger_rel].replace(
        mode3_match.group(0),
        mode3_match.group(0).replace("make docs-check", "lint"),
    )
    errs_mode3_missing = check_target_90_changelog_and_release_invariants(
        mut_mode3_missing
    )
    self.assertTrue(
        any("Mode 3" in e and "make docs-check" in e for e in errs_mode3_missing),
        f"Expected Mode 3 missing make docs-check rejection, got: {errs_mode3_missing}",
    )

    mut_mode3_order = dict(base)
    mut_mode3_order[ledger_rel] = base[ledger_rel].replace(
        mode3_match.group(0),
        "### Mode 3: Pure Git Mode\n\n"
        "1. Commit the updates with `git commit -m \"docs(history): record <id>\"`.\n"
        "2. Run `history_ledger.py validate`, `changelog.py validate`, and `make docs-check`.\n"
        "3. Push `main` with `git push origin main`.\n\n",
    )
    errs_mode3_order = check_target_90_changelog_and_release_invariants(
        mut_mode3_order
    )
    self.assertTrue(
        any("Mode 3" in e and "before 'git commit'" in e for e in errs_mode3_order),
        f"Expected Mode 3 ordering rejection, got: {errs_mode3_order}",
    )

    sec4_idx = base[ledger_rel].index("## 4. Update Steps at Target 90")
    hist_commit_tok = 'git commit -m "docs(history):'
    hist_commit_idx = base[ledger_rel].index(hist_commit_tok, sec4_idx)
    mut_sec4_pre = dict(base)
    mut_sec4_pre[ledger_rel] = (
        base[ledger_rel][:sec4_idx]
        + base[ledger_rel][sec4_idx:hist_commit_idx].replace("make docs-check", "lint")
        + base[ledger_rel][hist_commit_idx:]
    )
    errs_sec4_pre = check_target_90_changelog_and_release_invariants(
        mut_sec4_pre
    )
    self.assertTrue(
        any("Section 4" in e and "make docs-check" in e for e in errs_sec4_pre),
        f"Expected Section 4 pre-commit make docs-check rejection, got: {errs_sec4_pre}",
    )

    mut_sec4_release = dict(base)
    mut_sec4_release[ledger_rel] = (
        base[ledger_rel][:hist_commit_idx]
        + base[ledger_rel][hist_commit_idx:].replace("make test", "lint")
    )
    errs_sec4_release = check_target_90_changelog_and_release_invariants(
        mut_sec4_release
    )
    self.assertTrue(
        any("Section 4 release" in e and "make test" in e for e in errs_sec4_release),
        f"Expected Section 4 release make test rejection, got: {errs_sec4_release}",
    )

    mut_sec4_early_push = dict(base)
    mut_sec4_early_push[ledger_rel] = (
        base[ledger_rel][:hist_commit_idx]
        + base[ledger_rel][hist_commit_idx:].replace(
            'docs(changelog): add <id>"`.',
            'docs(changelog): add <id>"`. Push early with `git push origin main`.',
            1,
        )
    )
    errs_early_push = check_target_90_changelog_and_release_invariants(
        mut_sec4_early_push
    )
    self.assertTrue(
        any("defer 'git push origin main'" in e for e in errs_early_push),
        f"Expected early push before SemVer prompt rejection, got: {errs_early_push}",
    )

    mut_sec4_no_tag_push = dict(base)
    mut_sec4_no_tag_push[ledger_rel] = base[ledger_rel].replace(
        "git push origin main vX.Y.Z", "git push origin main"
    )
    errs_no_tag_push = check_target_90_changelog_and_release_invariants(
        mut_sec4_no_tag_push
    )
    self.assertTrue(
        any("git push origin main vX.Y.Z" in e for e in errs_no_tag_push),
        f"Expected missing single tag push rejection, got: {errs_no_tag_push}",
    )

    # 7. Omitting CHANGELOG.md, ticket-prefix examples, or ledger validation from SKILL.md Step 6
    skill_rel = "skills/makeflow/SKILL.md"
    mut_no_skill_cl = dict(base)
    mut_no_skill_cl[skill_rel] = mut_no_skill_cl[skill_rel].replace(
        "CHANGELOG.md", "HISTORY.txt"
    )
    errs_skill_cl = check_target_90_changelog_and_release_invariants(
        mut_no_skill_cl
    )
    self.assertTrue(
        any(skill_rel in e and "CHANGELOG.md" in e for e in errs_skill_cl),
        f"Expected SKILL.md CHANGELOG.md rejection, got: {errs_skill_cl}",
    )

    for prefix_tok in ("- GH-", "- LOCAL-"):
      mut_skill_prefix = dict(base)
      mut_skill_prefix[skill_rel] = mut_skill_prefix[skill_rel].replace(
          prefix_tok, "REMOVED"
      )
      errs_skill_prefix = check_target_90_changelog_and_release_invariants(
          mut_skill_prefix
      )
      self.assertTrue(
          any(skill_rel in e and prefix_tok in e for e in errs_skill_prefix),
          f"Expected SKILL.md '{prefix_tok}' rejection, got: {errs_skill_prefix}",
      )

    mut_skill_no_test = dict(base)
    mut_skill_no_test[skill_rel] = mut_skill_no_test[skill_rel].replace(
        "make docs-check", "lint"
    )
    errs_skill_no_test = check_target_90_changelog_and_release_invariants(
        mut_skill_no_test
    )
    self.assertTrue(
        any(skill_rel in e and "make docs-check" in e for e in errs_skill_no_test),
        f"Expected SKILL.md missing make docs-check rejection, got: {errs_skill_no_test}",
    )

    mut_skill_order = dict(base)
    step6_prefix = "6. At Target 90,"
    step6_pos = mut_skill_order[skill_rel].index(step6_prefix)
    step6_end = mut_skill_order[skill_rel].index("\n", step6_pos)
    mut_skill_order[skill_rel] = (
        mut_skill_order[skill_rel][:step6_pos]
        + "6. At Target 90, update `CHANGELOG.md` (`- GH-1:` or `- LOCAL-1:`), push `origin main`, run `history_ledger.py validate`, `changelog.py validate`, and `make docs-check`, and prompt for a release."
        + mut_skill_order[skill_rel][step6_end:]
    )
    errs_skill_order = check_target_90_changelog_and_release_invariants(
        mut_skill_order
    )
    self.assertTrue(
        any(skill_rel in e and "before pushing" in e for e in errs_skill_order),
        f"Expected SKILL.md ledger validation ordering rejection, got: {errs_skill_order}",
    )

    # 8. Omitting CHANGELOG.md from sibling docs and summary adapters
    for sibling_rel in (
        "skills/makeflow/references/03_tdd_and_code_quality.md",
        "skills/makeflow/references/04_critic_protocol.md",
        "skills/makeflow/references/07_ci_and_bot_triage.md",
        "skills/makeflow/references/09_synthetic_scars_catalog.md",
        "README.md",
        "rules/AGENTS.md",
        *TARGET_90_SUMMARY_ADAPTER_FILES,
    ):
      mut_sib = dict(base)
      mut_sib[sibling_rel] = mut_sib[sibling_rel].replace(
          "CHANGELOG.md", "REMOVED.md"
      )
      errs_sib = check_target_90_changelog_and_release_invariants(mut_sib)
      self.assertTrue(
          any(sibling_rel in e for e in errs_sib),
          f"Expected rejection for {sibling_rel}, got: {errs_sib}",
      )

  def test_release_cut_heading_allowed_when_manifests_or_tags_match(self):
    base = self._load_base_files()

    # Active release cut (Step 12-14 before tagging): manifests bumped to 1.4.2, ## [Unreleased] kept at top
    cut_files = dict(base)
    for m_rel in (
        "plugin.json",
        ".claude-plugin/plugin.json",
        ".codex-plugin/plugin.json",
        ".grok-plugin/plugin.json",
    ):
      m_data = json.loads(cut_files[m_rel])
      m_data["version"] = "1.4.2"
      cut_files[m_rel] = json.dumps(m_data)
    mp_data = json.loads(cut_files[".grok-plugin/marketplace.json"])
    mp_data["plugins"][0]["version"] = "1.4.2"
    cut_files[".grok-plugin/marketplace.json"] = json.dumps(mp_data)
    cut_files["CHANGELOG.md"] = (
        "# Changelog\n\n## [Unreleased]\n\n"
        "## [1.4.2] - 2026-11-15\n\n### Added\n- Release cut test.\n"
    )
    self.assertEqual(
        check_target_90_changelog_and_release_invariants(
            cut_files, known_tags=set()
        ),
        [],
    )

    # Subsequent release cut 1.5.0 when v1.4.2 is tagged
    next_cut = dict(cut_files)
    for m_rel in (
        "plugin.json",
        ".claude-plugin/plugin.json",
        ".codex-plugin/plugin.json",
        ".grok-plugin/plugin.json",
    ):
      m_data = json.loads(next_cut[m_rel])
      m_data["version"] = "1.5.0"
      next_cut[m_rel] = json.dumps(m_data)
    mp_next = json.loads(next_cut[".grok-plugin/marketplace.json"])
    mp_next["plugins"][0]["version"] = "1.5.0"
    next_cut[".grok-plugin/marketplace.json"] = json.dumps(mp_next)
    next_cut["CHANGELOG.md"] = (
        "# Changelog\n\n## [Unreleased]\n\n"
        "## [1.5.0] - 2026-12-01\n\n### Added\n- Minor release.\n\n"
        "## [1.4.2] - 2026-11-15\n\n### Added\n- Release cut test.\n"
    )
    self.assertEqual(
        check_target_90_changelog_and_release_invariants(
            next_cut, known_tags={"1.4.2"}
        ),
        [],
    )

    # Unbacked fabricated heading 0.9.0 alongside valid 1.4.2 still fails
    bad_cut = dict(cut_files)
    bad_cut["CHANGELOG.md"] += "\n## [0.9.0] - 2025-01-01\n- Fake release.\n"
    errs_bad = check_target_90_changelog_and_release_invariants(
        bad_cut, known_tags=set()
    )
    self.assertTrue(
        any("0.9.0" in e for e in errs_bad),
        f"Expected fabricated 0.9.0 rejection, got: {errs_bad}",
    )

  def test_ci_test_shard_checkout_fetches_tags(self):
    """Verifies CI test-shard checkout fetches SemVer tags for CHANGELOG.md verification."""
    ci_path = repo_path(".github/workflows/ci.yml")
    with open(ci_path, "r", encoding="utf-8") as f:
      ci_text = f.read()
    shard_match = re.search(
        r"(?ms)^  test-shard:\n.*?(?=^  \S|\Z)",
        ci_text,
    )
    self.assertIsNotNone(
        shard_match, "Missing test-shard job in .github/workflows/ci.yml"
    )
    shard_block = shard_match.group(0)
    self.assertRegex(
        shard_block,
        r"(?ms)uses:\s*actions/checkout@v\d+\s*\n\s*with:\s*\n(?:\s+[a-z0-9-]+:[^\n]*\n)*?\s+fetch-tags:\s*true\b",
        ".github/workflows/ci.yml test-shard checkout step must set fetch-tags: true so git tag -l sees historical release tags",
    )


class TestGitAndReleaseContracts(unittest.TestCase):
  """Unittest wrappers for hosting discovery, pre-push conflicts, and Target 60 rebase critic re-audit invariants."""

  def test_hosting_mode_and_pure_git_invariants(self) -> None:
    """Verifies repository-scoped hosting discovery and Pure Git invariants (SCAR-GIT-0030)."""
    errors = validate_hosting_mode_and_pure_git_invariants()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_pre_push_conflict_and_rebase_invariants(self) -> None:
    """Verifies pre-push conflict and rebase invariants (SCAR-GIT-0020, SCAR-GIT-0025)."""
    errors = validate_pre_push_conflict_and_rebase_invariants()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_target_60_rebase_critic_reaudit_invariants(self) -> None:
    """Verifies Target 60 pre-push rebase and critic re-audit invariants (GH-126)."""
    errors = validate_target_60_rebase_critic_reaudit_invariants()
    self.assertEqual(errors, [], "\n".join(errors))


if __name__ == "__main__":
  unittest.main()

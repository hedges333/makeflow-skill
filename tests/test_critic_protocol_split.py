#!/usr/bin/env python3
"""Behavioral tests for GH-907 critic protocol split, routing, and deduplication."""

import json
import os
import sys
import tempfile
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.simple_english import check_simple_english_prose  # noqa: E402

CRITIC_PROTOCOL_REL = "skills/makeflow/references/04_critic_protocol.md"
SUPERVISOR_REVIEW_REL = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
CRITIC_AGENT_REL = "agents/adversarial-critic.md"
BASELINE_TURN1_BYTES = 44997 + 9563  # Pre-GH-907 04_six_pillars + adversarial-critic.md
MIN_TURN1_BYTE_REDUCTION = 32000  # >= 8K tokens at ~4 bytes/token


def _read_repo_file(rel_path: str) -> str:
  """Reads a UTF-8 file from the repository root."""
  full_path = os.path.join(_REPO_ROOT, rel_path)
  with open(full_path, "r", encoding="utf-8") as handle:
    return handle.read()


def _strip_frontmatter(text: str) -> str:
  """Removes optional leading YAML frontmatter before prose validation."""
  if text.startswith("---\n"):
    parts = text.split("\n---\n", 1)
    if len(parts) == 2:
      return parts[1]
  return text


class TestCriticProtocolSplit(unittest.TestCase):
  """Verifies GH-907 critic protocol extraction, token savings, and routing."""

  def test_critic_protocol_manual_exists_and_cuts_turn1_load_over_8k_tokens(self) -> None:
    """Critic Turn 1 instruction load drops by >= 32,000 bytes (~8K+ tokens)."""
    protocol_path = os.path.join(_REPO_ROOT, CRITIC_PROTOCOL_REL)
    self.assertTrue(
        os.path.isfile(protocol_path),
        f"Missing compact critic protocol manual: {CRITIC_PROTOCOL_REL}",
    )

    protocol_bytes = os.path.getsize(protocol_path)
    critic_agent_bytes = os.path.getsize(os.path.join(_REPO_ROOT, CRITIC_AGENT_REL))
    supervisor_bytes = os.path.getsize(
        os.path.join(_REPO_ROOT, SUPERVISOR_REVIEW_REL)
    )

    combined_turn1 = protocol_bytes + critic_agent_bytes
    saved_bytes = BASELINE_TURN1_BYTES - combined_turn1
    self.assertGreaterEqual(
        saved_bytes,
        MIN_TURN1_BYTE_REDUCTION,
        f"Expected >= {MIN_TURN1_BYTE_REDUCTION} byte Turn 1 drop, got {saved_bytes} "
        f"(protocol={protocol_bytes}, agent={critic_agent_bytes})",
    )
    self.assertLess(
        protocol_bytes,
        13000,
        f"Compact critic protocol should stay under 13,000 bytes, got {protocol_bytes}",
    )
    self.assertLess(
        supervisor_bytes,
        28000,
        f"Supervisor review manual should drop below 28,000 bytes, got {supervisor_bytes}",
    )

  def test_critic_protocol_preserves_six_pillars_schema_and_invariants(self) -> None:
    """04_critic_protocol.md retains all Six Pillars, schema fields, and scar invariants."""
    text = _read_repo_file(CRITIC_PROTOCOL_REL)

    for heading in (
        "### 1. Intent",
        "### 2. Verification",
        "### 3. Architecture",
        "### 4. Blast Radius",
        "### 5. Reviewer Defense",
        "### 6. Immune Defenses & Crash Antibodies",
    ):
      self.assertIn(heading, text, f"Missing canonical heading {heading!r}")

    for token in (
        "VERDICT: APPROVED (0 BLOCKERS)",
        "VERDICT: REJECTED (<N> BLOCKERS)",
        "approved_tree.txt",
        "30_regression_receipt.json",
        "critic_rubric.md",
        "packCompliance",
        "auditScope",
        "baseTreeSha",
        "targetTreeSha",
        "40_critic_review_round",
        "workflow_submit_report",
        "workflow_query_scars",
        "non_blocking_observations",
        "recommended_action",
        "pillar_summaries",
        "SCAR-PROC-0108",
        "SCAR-PROC-0159",
        "SCAR-PROC-0162",
        "SCAR-DOC-0016",
        "SCAR-TEST-0008",
        "SCAR-TEST-0011",
        "SCAR-TEST-0024",
        "SCAR-TEST-0047",
        "SCAR-TEST-0050",
        "SCAR-API-0006",
        "SCAR-ARCH-0007",
        "SCAR-ARCH-0008",
        "SCAR-ARCH-0009",
        "SCAR-ARCH-0010",
        "SCAR-ARCH-0024",
        "SCAR-SEC-0014",
        "SCAR-DATA-0012",
        "SCAR-INV-0003",
    ):
      self.assertIn(token, text, f"Missing required critic protocol token: {token!r}")

    violations = check_simple_english_prose(
        _strip_frontmatter(text), context_label=CRITIC_PROTOCOL_REL
    )
    self.assertEqual(
        violations,
        (),
        "04_critic_protocol.md has Simple English violations:\n"
        + "\n".join(v.message for v in violations),
    )

  def test_supervisor_manual_keeps_stable_sections_and_cross_references_protocol(
      self,
  ) -> None:
    """04_six_pillars_adversarial_review.md keeps Sections 5.2, 6.2, 6.3, 7 and points to 04_critic_protocol.md."""
    text = _read_repo_file(SUPERVISOR_REVIEW_REL)
    self.assertIn("04_critic_protocol.md", text)
    for marker in (
        "## 5. Target 42:",
        "### 5.2",
        "## 6. Target 45:",
        "### 6.2",
        "### 6.3",
        "## 7. Opt-In Supervisor Auto-Remediation",
    ):
      self.assertIn(marker, text, f"Missing stable section marker {marker!r}")

    violations = check_simple_english_prose(
        _strip_frontmatter(text), context_label=SUPERVISOR_REVIEW_REL
    )
    self.assertEqual(
        violations,
        (),
        "04_six_pillars_adversarial_review.md has Simple English violations:\n"
        + "\n".join(v.message for v in violations),
    )

  def test_reference_manuals_routes_critic_protocol_companion_at_t40(self) -> None:
    """lib/reference_manuals.py registers 04_critic_protocol.md as a T40 companion."""
    from lib import reference_manuals as rm

    self.assertEqual(rm.CRITIC_PROTOCOL_MANUAL, CRITIC_PROTOCOL_REL)
    self.assertIn(CRITIC_PROTOCOL_REL, rm.all_canonical_manual_relpaths())

    with tempfile.TemporaryDirectory() as fake_root:
      exp_sup = os.path.join(os.path.abspath(fake_root), SUPERVISOR_REVIEW_REL)
      exp_proto = os.path.join(os.path.abspath(fake_root), CRITIC_PROTOCOL_REL)
      exp_sub = os.path.join(
          os.path.abspath(fake_root),
          "skills/makeflow/references/08_subagent_orchestration.md",
      )

      t40_sup = rm.resolve_target_breadcrumbs(
          "T40", plugin_root=fake_root, critic_mode="supervisor"
      )
      self.assertEqual(t40_sup.phase_manual, exp_sup)
      self.assertEqual(t40_sup.companion_manuals, (exp_proto,))

      t40_sub = rm.resolve_target_breadcrumbs(
          "T40", plugin_root=fake_root, critic_mode="subagent"
      )
      self.assertEqual(t40_sub.phase_manual, exp_sup)
      self.assertEqual(t40_sub.companion_manuals, (exp_proto, exp_sub))

  def test_scar_proc_0105_and_dispatch_anchors_point_to_critic_protocol(self) -> None:
    """SCAR-PROC-0105, main_sync reflex, critic agents, and overridden SQLite scars anchor 04_critic_protocol.md."""
    from lib.gates.main_sync import format_upstream_conflict_reflex

    reflex = format_upstream_conflict_reflex("origin/main", integration_mode="rebase")
    self.assertIn(CRITIC_PROTOCOL_REL, reflex)
    self.assertNotIn(SUPERVISOR_REVIEW_REL, reflex)

    proc_text = _read_repo_file("skills/makeflow/references/scars/process.md")
    scar_block = proc_text.split("### SCAR-PROC-0105")[1].split("### SCAR-")[0]
    self.assertIn(CRITIC_PROTOCOL_REL, scar_block)

    for rel in (
        CRITIC_AGENT_REL,
        "adapters/grok/agents/adversarial-critic.md",
        "adapters/opencode/agents/adversarial-critic.md",
    ):
      agent_text = _read_repo_file(rel)
      self.assertIn(CRITIC_PROTOCOL_REL, agent_text, f"{rel} must anchor {CRITIC_PROTOCOL_REL}")

    for scar_json in (
        "skills/makeflow/data/scars_upstream/universal/SCAR-PROC-0043.json",
        "skills/makeflow/data/scars_upstream/universal/SCAR-PROC-0045.json",
    ):
      data = json.loads(_read_repo_file(scar_json))
      self.assertIn(CRITIC_PROTOCOL_REL, data["reflex"])
      self.assertIn(CRITIC_PROTOCOL_REL, data["socratic_probe"])

  def test_core_manuals_and_prompts_pass_simple_english_with_zero_violations(
      self,
  ) -> None:
    """All core workflow manuals, rules, skill, and agent prompts pass Simple English checks."""
    targets = [
        "rules/AGENTS.md",
        "skills/makeflow/SKILL.md",
    ]
    for subdir in (
        "agents",
        "adapters/grok/agents",
        "adapters/opencode/agents",
        "skills/makeflow/references",
    ):
      full_dir = os.path.join(_REPO_ROOT, subdir)
      for name in sorted(os.listdir(full_dir)):
        if name.endswith(".md"):
          targets.append(f"{subdir}/{name}")

    failures = []
    for rel in targets:
      violations = check_simple_english_prose(
          _strip_frontmatter(_read_repo_file(rel)), context_label=rel
      )
      for violation in violations:
        failures.append(violation.message)

    self.assertEqual(
        failures,
        [],
        "Core instruction files have Simple English violations:\n"
        + "\n".join(failures),
    )

  def test_deduplicated_cross_references_and_dispatch_anchors_across_core_docs(
      self,
  ) -> None:
    """Core manuals anchor 04_critic_protocol.md and use canonical cross-references."""
    for rel in (
        "rules/AGENTS.md",
        "skills/makeflow/SKILL.md",
        "skills/makeflow/references/06_clean_commit_and_pr.md",
        "skills/makeflow/references/08_subagent_orchestration.md",
    ):
      text = _read_repo_file(rel)
      self.assertIn(
          CRITIC_PROTOCOL_REL,
          text,
          f"{rel} must anchor {CRITIC_PROTOCOL_REL} under SCAR-PROC-0105",
      )

    skill_bytes = os.path.getsize(
        os.path.join(_REPO_ROOT, "skills/makeflow/SKILL.md")
    )
    agents_bytes = os.path.getsize(os.path.join(_REPO_ROOT, "rules/AGENTS.md"))
    self.assertLess(skill_bytes, 23500)
    self.assertLess(agents_bytes, 15000)

    r08 = _read_repo_file("skills/makeflow/references/08_subagent_orchestration.md")
    self.assertIn("04_six_pillars_adversarial_review.md", r08)
    self.assertIn("Section 6.3", r08)

    for rel in (
        "skills/makeflow/references/03_tdd_and_code_quality.md",
        "skills/makeflow/references/04_six_pillars_adversarial_review.md",
        "skills/makeflow/references/05_pre_commit_hygiene.md",
        "skills/makeflow/references/07_ci_and_bot_triage.md",
    ):
      self.assertIn(
          "06_clean_commit_and_pr.md",
          _read_repo_file(rel),
          f"{rel} must cross-reference 06_clean_commit_and_pr.md Section 1",
      )


if __name__ == "__main__":
  unittest.main()

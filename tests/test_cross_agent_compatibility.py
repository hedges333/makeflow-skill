#!/usr/bin/env python3
"""Cross-Agent Compatibility Validator (Core Suite and Backward-Compatible Facade).

Verifies the configuration files, manifests, and rules for:
1. Anthropic Claude Code (.claude-plugin/plugin.json, CLAUDE.md)
2. OpenAI Codex (.codex-plugin/plugin.json)
3. Cursor IDE (.cursorrules, .cursor/rules/makeflow.mdc)
4. GitHub Copilot (.github/copilot-instructions.md)
5. ChatGPT (adapters/chatgpt/instructions.md)
6. OpenCode (adapters/opencode/AGENTS.md, adapters/opencode/opencode.json)
7. Hooks & MCP Declarations (hooks.json, mcp_config.json)

Domain-scoped compatibility suites live in tests/test_compat_*.py, and shared
constants and helpers live in tests/cross_agent_helpers.py (GH-502).
"""

import ast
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

from lib.scars.spoke_parity import (  # noqa: E402
    TIER1_SCAR_SPOKE_FILES,
    validate_tier1_spoke_catalog_parity,
)
from tests.cross_agent_helpers import (  # noqa: E402
    CROSS_AGENT_ADAPTER_FILES,
    REPO_ROOT,
    TARGET_90_SUMMARY_ADAPTER_FILES,
    check_makefile_test_discovery,
    check_scar_catalog_routing,
    repo_path,
)
from tests.test_compat_architecture_scars import (  # noqa: E402
    SCAR_ARCH_08_ADAPTER_FILES,
    SCAR_ARCH_08_TARGET_FILES,
)
from tests.test_compat_git_and_release import (  # noqa: E402
    TARGET_90_CHANGELOG_FILES,
)
from tests.test_compat_review_and_critic import (  # noqa: E402
    CRITIC_REVIEW_DISPLAY_CONTRACT_FILES,
    REVIEW_PROMOTION_ADAPTER_FILES,
    REVIEW_PROMOTION_CONTRACT_FILES,
    TARGET_42_ADAPTER_AND_RULE_FILES,
    TARGET_42_AIRLOCK_CONTRACT_FILES,
)
from tests.test_compat_scars_and_tdd import (  # noqa: E402
    TARGET_30_REGRESSION_GATE_FILES,
)
from tests.test_compat_shell_and_system import (  # noqa: E402
    DART_SCRATCH_SCRIPT_ADAPTER_FILES,
    DART_SCRATCH_SCRIPT_RULE_FILES,
)
from tests.test_compat_subagents import (  # noqa: E402
    ARCHAEOLOGY_FILE_TREE_DISPATCH_FILES,
    SCAR_PROC_95_AIRLOCK_FILES,
)
from tests.test_compat_workflow_gates import (  # noqa: E402
    BLACK_BOX_HARNESS_ADAPTER_FILES,
    BLACK_BOX_HARNESS_CONTRACT_FILES,
    GRADUATED_AGENTS_CONTRACT_FILES,
    PLAN_SPEC_ADAPTER_FILES,
    PLAN_SPEC_AND_BDD_CONTRACT_FILES,
)


def validate_diagnostic_path_formatting():
  """Validates standardized diagnostic relative path formatting (GH-63).

  Verifies:
  1. No diagnostic error string in tests/test_cross_agent_compatibility.py formats
     absolute repo_path variables into 'Missing ...' or 'Invalid ...' messages.
  2. All 13 canonical relative path variables are present and used in diagnostics:
     claude_rel, codex_rel, claude_md_rel, cursorrules_rel, cursor_mdc_rel,
     copilot_rel, chatgpt_rel, hooks_rel, mcp_rel, cfg_template_rel,
     ref_13_rel, ref_08_rel, ref_14_rel.
  3. Critic agent invariant errors format critic_agent_rel instead of absolute critic_agent.
  """
  errors = []
  compat_script_rel = "tests/test_cross_agent_compatibility.py"
  compat_script = repo_path(compat_script_rel)
  if not os.path.exists(compat_script):
    errors.append(f"Missing {compat_script_rel}")
    return errors

  with open(compat_script, "r", encoding="utf-8") as f:
    source_text = f.read()

  if "\ndef validate():\n" not in source_text:
    errors.append(f"{compat_script_rel} missing 'def validate():'")
    return errors

  validate_body = source_text.split("\ndef validate():\n")[1]

  # Check unstandardized legacy variable names in Missing/Invalid diagnostics
  legacy_defect_patterns = [
      ("Missing {claude_path}", "claude_rel"),
      ("Invalid {claude_path}", "claude_rel"),
      ("Missing {codex_path}", "codex_rel"),
      ("Invalid {codex_path}", "codex_rel"),
      ("Missing {claude_md}", "claude_md_rel"),
      ("Missing {cursorrules}", "cursorrules_rel"),
      ("Missing {cursor_mdc}", "cursor_mdc_rel"),
      ("Missing {copilot_path}", "copilot_rel"),
      ("Missing {chatgpt_path}", "chatgpt_rel"),
      ("Missing {hooks_path}", "hooks_rel"),
      ("Invalid {hooks_path}", "hooks_rel"),
      ("Missing {mcp_path}", "mcp_rel"),
      ("Invalid {mcp_path}", "mcp_rel"),
      ("Missing {cfg_template}", "cfg_template_rel"),
      ("Invalid {cfg_template}", "cfg_template_rel"),
      ("{cfg_template} must declare 'models'", "cfg_template_rel"),
      ("Missing {ref_13}", "ref_13_rel"),
      ("Missing {ref_08}", "ref_08_rel"),
      ("Missing {ref_14}", "ref_14_rel"),
      ("Incomplete pattern coverage in {ref_14}", "ref_14_rel"),
  ]

  for legacy_pattern, expected_rel in legacy_defect_patterns:
    if legacy_pattern in validate_body:
      errors.append(
          f"{compat_script_rel} contains unstandardized diagnostic '{legacy_pattern}' (expected '{expected_rel}')"
      )

  # Check critic agent check formatting in lines 718-736
  if "{critic_agent} must contain canonical heading" in validate_body:
    errors.append(
        f"{compat_script_rel} formats absolute '{{critic_agent}}' instead of '{{critic_agent_rel}}' in heading checks"
    )
  if "{critic_agent} must inspect blast radius" in validate_body:
    errors.append(
        f"{compat_script_rel} formats absolute '{{critic_agent}}' instead of '{{critic_agent_rel}}' in blast radius check"
    )
  if "{critic_agent} Pillar 2" in validate_body or "{critic_agent} Pillar 5" in validate_body:
    errors.append(
        f"{compat_script_rel} formats absolute '{{critic_agent}}' instead of '{{critic_agent_rel}}' in Pillar checks"
    )

  # Check that all canonical relative path variables are declared
  canonical_rel_vars = [
      "claude_rel",
      "codex_rel",
      "claude_md_rel",
      "cursorrules_rel",
      "cursor_mdc_rel",
      "copilot_rel",
      "chatgpt_rel",
      "hooks_rel",
      "mcp_rel",
      "cfg_template_rel",
      "ref_13_rel",
      "ref_08_rel",
      "ref_14_rel",
  ]
  for rel_var in canonical_rel_vars:
    if f"{rel_var} = " not in validate_body:
      errors.append(f"{compat_script_rel} must declare canonical relative variable '{rel_var}'")

  return errors


def validate_arbitrary_cwd_execution(timeout: float = 30.0):
  """Validates arbitrary cwd execution without breaking relative path lookups (GH-62)."""
  if os.environ.get("_COMPAT_CHILD") == "1":
    return []

  child_env = os.environ.copy()
  child_env["_COMPAT_CHILD"] = "1"
  try:
    proc = subprocess.run(
        [sys.executable, os.path.abspath(__file__)],
        cwd=tempfile.gettempdir(),
        capture_output=True,
        text=True,
        env=child_env,
        timeout=timeout,
    )
  except subprocess.TimeoutExpired as exc:
    return [
        f"Arbitrary CWD validation timed out after {timeout}s: {exc}"
    ]
  except (subprocess.SubprocessError, OSError) as exc:
    return [
        f"Arbitrary CWD validation execution error: {exc}"
    ]

  if proc.returncode != 0:
    return [
        f"Arbitrary CWD validation failed (exit code {proc.returncode}):\n{proc.stderr or proc.stdout}"
    ]
  if "All cross-agent configuration files validated successfully!" not in proc.stdout:
    return [
        "Arbitrary CWD validation did not produce expected success banner in stdout."
    ]
  return []


def validate():
  """Runs cross-agent compatibility validation and exits non-zero on failure."""
  errors = _collect_compatibility_errors()
  if errors:
    print(f"\n❌ Validation failed with {len(errors)} error(s):")
    for err in errors:
      print(f"  - {err}")
    sys.exit(1)
  print("\n✔ All cross-agent configuration files validated successfully!")


def _collect_compatibility_errors():
  """Collects cross-agent configuration, adapter, and scar invariant errors."""
  errors = []

  # 1. Claude Plugin Manifest
  claude_rel = ".claude-plugin/plugin.json"
  claude_path = repo_path(claude_rel)
  if not os.path.exists(claude_path):
    errors.append(f"Missing {claude_rel}")
  else:
    try:
      with open(claude_path, encoding="utf-8") as f:
        data = json.load(f)
      assert data.get("name") == "makeflow"
      assert "skills" in data
      print(f"✔ Claude Code plugin manifest ({claude_rel}) valid.")
    except Exception as e:
      errors.append(f"Invalid {claude_rel}: {e}")

  # 2. Codex Plugin Manifest
  codex_rel = ".codex-plugin/plugin.json"
  codex_path = repo_path(codex_rel)
  if not os.path.exists(codex_path):
    errors.append(f"Missing {codex_rel}")
  else:
    try:
      with open(codex_path, encoding="utf-8") as f:
        data = json.load(f)
      assert data.get("name") == "makeflow"
      print(f"✔ OpenAI Codex plugin manifest ({codex_rel}) valid.")
    except Exception as e:
      errors.append(f"Invalid {codex_rel}: {e}")

  # 3. CLAUDE.md
  claude_md_rel = "CLAUDE.md"
  claude_md = repo_path(claude_md_rel)
  if not os.path.exists(claude_md):
    errors.append(f"Missing {claude_md_rel}")
  else:
    with open(claude_md, encoding="utf-8") as f:
      content = f.read()
    assert "Makefile Workflow" in content
    assert "Target 20" in content
    assert "Target 50" in content
    if "approved_tree.txt" not in content:
      errors.append("CLAUDE.md Target 40 command must reference .workflow/state/approved_tree.txt")
    if "..HEAD" in content:
      errors.append("CLAUDE.md Target 40 command must not diff against ..HEAD (use locked approved_tree)")
    print(f"✔ Claude Code root instructions ({claude_md_rel}) valid.")

  # 4. Cursor Rules
  cursorrules_rel = ".cursorrules"
  cursorrules = repo_path(cursorrules_rel)
  cursor_mdc_rel = ".cursor/rules/makeflow.mdc"
  cursor_mdc = repo_path(cursor_mdc_rel)
  if not os.path.exists(cursorrules):
    errors.append(f"Missing {cursorrules_rel}")
  else:
    with open(cursorrules, encoding="utf-8") as f:
      cr_text = f.read()
    assert "Target 40" in cr_text or "deep-reasoning" in cr_text
    print(f"✔ Cursor rules ({cursorrules_rel}) valid with model reminder.")

  if not os.path.exists(cursor_mdc):
    errors.append(f"Missing {cursor_mdc_rel}")
  else:
    with open(cursor_mdc, encoding="utf-8") as f:
      mdc_content = f.read()
    assert mdc_content.startswith("---")
    assert "description:" in mdc_content
    assert "globs:" in mdc_content
    assert "alwaysApply:" in mdc_content
    assert "Model Switch Reminder" in mdc_content
    print(f"✔ Cursor MDC rule file ({cursor_mdc_rel}) valid.")

  # 5. GitHub Copilot Instructions
  copilot_rel = ".github/copilot-instructions.md"
  copilot_path = repo_path(copilot_rel)
  if not os.path.exists(copilot_path):
    errors.append(f"Missing {copilot_rel}")
  else:
    with open(copilot_path, encoding="utf-8") as f:
      c_content = f.read()
    assert "Makefile Workflow" in c_content
    assert "Six Pillars" in c_content
    assert "Interactive Model Switch Reminder" in c_content
    print(f"✔ GitHub Copilot instructions ({copilot_rel}) valid.")

  # 6. ChatGPT System Prompt
  chatgpt_rel = "adapters/chatgpt/instructions.md"
  chatgpt_path = repo_path(chatgpt_rel)
  if not os.path.exists(chatgpt_path):
    errors.append(f"Missing {chatgpt_rel}")
  else:
    with open(chatgpt_path, encoding="utf-8") as f:
      cg_content = f.read()
    assert "Target 00" in cg_content
    assert "Target 90" in cg_content
    print(f"✔ ChatGPT system instructions ({chatgpt_rel}) valid.")

  # 7. Hooks Configuration
  hooks_rel = "hooks.json"
  hooks_path = repo_path(hooks_rel)
  if not os.path.exists(hooks_path):
    errors.append(f"Missing {hooks_rel}")
  else:
    try:
      with open(hooks_path, encoding="utf-8") as f:
        hooks_data = json.load(f)
      guard = hooks_data.get("makeflow-guard", {})
      assert "PreToolUse" in guard
      assert "SessionStart" in guard
      assert "PreInvocation" in guard
      assert "Stop" in guard
      print(f"✔ Antigravity hooks manifest ({hooks_rel}) valid.")
    except Exception as e:
      errors.append(f"Invalid {hooks_rel}: {e}")

  # 8. MCP Server Configuration
  mcp_rel = "mcp_config.json"
  mcp_path = repo_path(mcp_rel)
  if not os.path.exists(mcp_path):
    errors.append(f"Missing {mcp_rel}")
  else:
    try:
      with open(mcp_path, encoding="utf-8") as f:
        mcp_data = json.load(f)
      servers = mcp_data.get("mcpServers", {})
      assert "makeflow" in servers
      server_script = servers["makeflow"]["args"][0]
      full_server_script = (
          repo_path(server_script)
          if not os.path.isabs(server_script)
          else server_script
      )
      assert os.path.exists(full_server_script)
      print(f"✔ MCP configuration ({mcp_rel}) valid.")
    except Exception as e:
      errors.append(f"Invalid {mcp_rel}: {e}")

  # 9. Configuration Template & Reference Manual
  cfg_template_rel = ".workflow/config.json.example"
  cfg_template = repo_path(cfg_template_rel)
  if not os.path.exists(cfg_template):
    errors.append(f"Missing {cfg_template_rel}")
  else:
    try:
      with open(cfg_template, encoding="utf-8") as f:
        cfg_data = json.load(f)
      assert "database" in cfg_data
      assert "prodDatabases" in cfg_data["database"]
      assert "testDatabases" in cfg_data["database"]
      assert "prodHosts" in cfg_data["database"]
      assert "workers" in cfg_data, f"{cfg_template_rel} must declare 'workers' section"
      assert "models" not in cfg_data, f"{cfg_template_rel} must not declare legacy 'models' section"
      expected_template_workers = {
          "adversarial-critic": {"mode": "subagent", "model": "inherit"},
          "archaeology-worker": {"mode": "supervisor"},
          "tdd-worker": {"mode": "supervisor"},
          "triage-worker": {"mode": "supervisor"},
      }
      worker_roles = {
          k: v
          for k, v in cfg_data["workers"].items()
          if not k.startswith("$comment")
      }
      assert set(worker_roles.keys()) == set(expected_template_workers.keys()), (
          f"{cfg_template_rel} workers must contain only the four user-facing roles, got {sorted(worker_roles.keys())}"
      )
      for role, expected_spec in expected_template_workers.items():
        role_values = {
            k: v
            for k, v in (worker_roles.get(role) or {}).items()
            if not k.startswith("$comment")
        }
        assert (
            role_values == expected_spec
        ), f"{cfg_template_rel} role '{role}' must default to {expected_spec}, got '{role_values}'"
      with open(cfg_template, encoding="utf-8") as f:
        cfg_raw = f.read()
      if "inherit" not in cfg_raw or "verbatim" not in cfg_raw.lower():
        errors.append(f"{cfg_template_rel} must document 'inherit' default and verbatim model pass-through")
      if "agyModelTiers" in cfg_raw or "flash_lite" in cfg_raw:
        errors.append(f"{cfg_template_rel} must not reference deprecated agyModelTiers or flash_lite tier mapping")
      print(f"✔ Workflow configuration template ({cfg_template_rel}) valid.")
    except Exception as e:
      errors.append(f"Invalid {cfg_template_rel}: {e}")

  # 9b. Canonical Default Configuration (default_config.json)
  default_cfg_rel = "default_config.json"
  default_cfg_path = repo_path(default_cfg_rel)
  if not os.path.exists(default_cfg_path):
    errors.append(f"Missing canonical {default_cfg_rel}")
  else:
    try:
      with open(default_cfg_path, encoding="utf-8") as f:
        d_cfg = json.load(f)
      assert "workers" in d_cfg, f"{default_cfg_rel} must declare 'workers'"
      assert "models" not in d_cfg, f"{default_cfg_rel} must not declare legacy 'models'"
      assert "review" in d_cfg, f"{default_cfg_rel} must declare 'review'"
      assert "ci" in d_cfg, f"{default_cfg_rel} must declare 'ci'"
      assert "database" in d_cfg, f"{default_cfg_rel} must declare 'database'"
      assert d_cfg["ci"]["pollIntervalSeconds"] > 0
      assert d_cfg["ci"]["quiescenceSeconds"] > 0
      print(f"✔ Canonical default configuration ({default_cfg_rel}) valid.")
    except Exception as e:
      errors.append(f"Invalid {default_cfg_rel}: {e}")

  ref_13_rel = "skills/makeflow/references/13_configuration_and_user_preferences.md"
  ref_13 = repo_path(ref_13_rel)
  if not os.path.exists(ref_13):
    errors.append(f"Missing {ref_13_rel}")
  else:
    with open(ref_13, encoding="utf-8") as f:
      r13_text = f.read()
    if '"workers"' not in r13_text or "supervisor" not in r13_text or "subagent" not in r13_text:
      errors.append(f"{ref_13_rel} must document 'workers' schema with 'supervisor' and 'subagent' modes")
    for role in (
        "adversarial-critic",
        "archaeology-worker",
        "tdd-worker",
        "triage-worker",
    ):
      if role not in r13_text:
        errors.append(f"{ref_13_rel} must document worker role '{role}'")
    for removed_role in ("synthetic-scar-importer", "socratic-probe-writer"):
      if removed_role in r13_text:
        errors.append(f"{ref_13_rel} must not document removed worker role '{removed_role}'")
    if "inherit" not in r13_text or "verbatim" not in r13_text.lower():
      errors.append(f"{ref_13_rel} must document 'inherit' default and verbatim workers.<role>.model pass-through")
    if "agyModelTiers" in r13_text or "map_to_agy_tier" in r13_text:
      errors.append(f"{ref_13_rel} must not reference deprecated agyModelTiers or map_to_agy_tier")
    if "reasoning effort" not in r13_text.lower() and "/effort" not in r13_text:
      errors.append(f"{ref_13_rel} must document reasoning effort (/effort) inheritance")
    if not any("references/13_" in e for e in errors):
      print(f"✔ Configuration reference manual ({ref_13_rel}) valid.")

  ref_08_rel = "skills/makeflow/references/08_subagent_orchestration.md"
  ref_08 = repo_path(ref_08_rel)
  if not os.path.exists(ref_08):
    errors.append(f"Missing {ref_08_rel}")
  else:
    with open(ref_08, encoding="utf-8") as f:
      r08_text = f.read()
    if "Default tier: flash" in r08_text or "Default tier: pro" in r08_text:
      errors.append(f"{ref_08_rel} must default all subagents to inherit")
    if "subagent tier default" in r08_text.lower():
      errors.append(f"{ref_08_rel} must not reference legacy 'subagent tier default' phrasing")
    if "model tiers" in r08_text.lower():
      errors.append(f"{ref_08_rel} must not reference legacy 'model tiers' phrasing")
    if "socratic" not in r08_text.lower() or "delegation protocol" not in r08_text.lower():
      errors.append(f"{ref_08_rel} must document Socratic Subagent Delegation Protocol")
    for role_name in ("archaeology-worker", "tdd-worker", "adversarial-critic", "triage-worker"):
      if role_name not in r08_text:
        errors.append(f"{ref_08_rel} must document Socratic prompt pattern for {role_name}")

  # 10. Design Patterns Reference Manual
  ref_14_rel = "skills/makeflow/references/14_design_patterns_and_architecture.md"
  ref_14 = repo_path(ref_14_rel)
  if not os.path.exists(ref_14):
    errors.append(f"Missing {ref_14_rel}")
  else:
    with open(ref_14, encoding="utf-8") as f:
      r14_text = f.read()
    if "Factory Method" not in r14_text or "Game Loop" not in r14_text or "ORM" not in r14_text:
      errors.append(f"Incomplete pattern coverage in {ref_14_rel}")
    else:
      print(f"✔ Design patterns reference manual ({ref_14_rel}) valid.")

  # 11. Polyglot Guides and Manifests
  for guide_name in (
      "gdscript_godot.md",
      "nim.md",
      "haxe.md",
      "odin.md",
      "dlang.md",
      "postgresql.md",
      "sqlite.md",
  ):
    guide_rel = os.path.join(
        "skills", "makeflow", "references", "polyglot", guide_name
    )
    guide_path = repo_path(guide_rel)
    if not os.path.exists(guide_path):
      errors.append(f"Missing polyglot guide {guide_rel}")
  if not any("polyglot guide" in e for e in errors):
    with open(
        repo_path("skills/makeflow/references/polyglot/dlang.md"),
        encoding="utf-8",
    ) as f:
      dlang_text = f.read()
    if "dfmt --check" in dlang_text:
      errors.append("dlang.md must not use nonexistent 'dfmt --check' flag")
    else:
      print(
          "✔ All 7 checked polyglot guides (GDScript, Nim, Haxe, Odin, D, PostgreSQL, SQLite) present."
      )

  canonical_version = None
  root_plugin_path = repo_path("plugin.json")
  if os.path.exists(root_plugin_path):
    with open(root_plugin_path, encoding="utf-8") as f:
      root_plugin_data = json.load(f)
    canonical_version = root_plugin_data.get("version")
    if not isinstance(canonical_version, str) or not re.match(
        r"^\d+\.\d+\.\d+$", canonical_version
    ):
      errors.append(
          "Manifest plugin.json must declare a SemVer X.Y.Z version"
      )
    author_obj = root_plugin_data.get("author")
    if not isinstance(author_obj, dict) or author_obj.get("name") != "Mark Hedges":
      errors.append("Manifest plugin.json author.name must be 'Mark Hedges'")

  for manifest_rel in (
      "plugin.json",
      ".claude-plugin/plugin.json",
      ".codex-plugin/plugin.json",
  ):
    manifest_path = repo_path(manifest_rel)
    if os.path.exists(manifest_path):
      with open(manifest_path, encoding="utf-8") as f:
        m_data = json.load(f)
      desc = m_data.get("description", "")
      if (
          canonical_version
          and m_data.get("version") != canonical_version
      ) or "polyglot" not in desc.lower():
        errors.append(
            f"Manifest {manifest_rel} must match canonical version"
            f" {canonical_version} and declare polyglot support"
        )
      if re.search(r"\b\d+-language\b", desc):
        errors.append(
            f"Manifest {manifest_rel} must avoid hardcoded '<N>-language' counts"
        )

  ref_09_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  ref_09 = repo_path(ref_09_rel)
  r09_text = ""
  if not os.path.exists(ref_09):
    errors.append(f"Missing {ref_09_rel}")
  else:
    with open(ref_09, encoding="utf-8") as f:
      r09_text = f.read()
    if "SCAR-GIT-0025" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-GIT-0025")
    if "SCAR-PROC-0103" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-PROC-0103")
    if "SCAR-PROC-0104" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-PROC-0104")
    if "SCAR-GIT-0030" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-GIT-0030")
    if "SCAR-TEST-0008" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-TEST-0008")
    if "SCAR-TEST-0009" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-TEST-0009")
    if "SCAR-TOOL-0007" in r09_text:
      errors.append(f"{ref_09_rel} must not route retired SCAR-TOOL-0007")
    if "SCAR-TEST-0010" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-TEST-0010")
    if "SCAR-SYS-0005" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-SYS-0005")
    if "SCAR-SYS-0006" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-SYS-0006")
    if "SCAR-SYS-0007" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-SYS-0007")
    if "SCAR-SYS-0008" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-SYS-0008")
    if "SCAR-TEST-0011" not in r09_text:
      errors.append(f"{ref_09_rel} must document SCAR-TEST-0011")
    if "Hub-and-Spoke" not in r09_text and "Master Routing" not in r09_text and "Master Index" not in r09_text:
      errors.append(f"{ref_09_rel} must document Hub-and-Spoke architecture and Master Index")
    if "scars/process.md" not in r09_text or "scars/testing.md" not in r09_text:
      errors.append(f"{ref_09_rel} must link to domain spoke category files")
    if "Four-Part Anatomy" not in r09_text:
      errors.append(f"{ref_09_rel} must define Four-Part Anatomy")
    if "Socratic Probe" not in r09_text:
      errors.append(f"{ref_09_rel} must reference Socratic Probe")
    if "Socratic Reflex Protocol" not in r09_text:
      errors.append(f"{ref_09_rel} must document Socratic Reflex Protocol")
    for required_doc_term in (
        "Reference Ontology",
        "Upstream Ecosystem Normalization",
        "68",
        "ss_id",
        "original_id",
        "mf_targets",
        "sync-scars",
        "maintain_scars.py",
    ):
      if required_doc_term not in r09_text:
        errors.append(
            f"{ref_09_rel} must document GH-193/GH-357 term '{required_doc_term}'"
        )
    for removed_doc_term in ("import-scars", "probe-scars"):
      if removed_doc_term in r09_text:
        errors.append(
            f"{ref_09_rel} must not reference removed target '{removed_doc_term}'"
        )
    import re as _re
    if _re.search(r"scars_fts[^\n.]*ss_id", r09_text):
      errors.append(
          f"{ref_09_rel} must not include 'ss_id' in the scars_fts indexed columns list (GH-418)"
      )

  # 11b. Hub-and-Spoke Category Files (references/scars/)
  scars_dir_rel = "skills/makeflow/references/scars"
  spoke_texts = {}
  for sf in TIER1_SCAR_SPOKE_FILES:
    sf_rel = os.path.join(scars_dir_rel, sf)
    sf_path = repo_path(sf_rel)
    if os.path.exists(sf_path):
      with open(sf_path, "r", encoding="utf-8") as f:
        spoke_texts[sf] = f.read()
  errors.extend(
      validate_tier1_spoke_catalog_parity(
          r09_text,
          spoke_texts,
          scars_dir_rel=scars_dir_rel,
          catalog_rel=ref_09_rel,
      )
  )

  testing_spoke_rel = os.path.join(scars_dir_rel, "testing.md")
  testing_spoke = repo_path(testing_spoke_rel)
  if os.path.exists(testing_spoke):
    with open(testing_spoke, encoding="utf-8") as f:
      t_text = f.read()
    if "SCAR-TEST-0010" not in t_text:
      errors.append(f"{testing_spoke_rel} must document SCAR-TEST-0010")
    if "SCAR-TEST-0011" not in t_text:
      errors.append(f"{testing_spoke_rel} must document SCAR-TEST-0011")
    if "burden" not in t_text.lower() or "shift-left" not in t_text.lower():
      errors.append(f"{testing_spoke_rel} must document shift-left testing burden balance for SCAR-TEST-0011")

  system_spoke_rel = os.path.join(scars_dir_rel, "system_and_os.md")
  system_spoke = repo_path(system_spoke_rel)
  if os.path.exists(system_spoke):
    with open(system_spoke, encoding="utf-8") as f:
      sys_text = f.read()
    if "SCAR-SYS-0005" not in sys_text:
      errors.append(f"{system_spoke_rel} must document SCAR-SYS-0005")
    if "shutil.copyfile" not in sys_text or "copystat" not in sys_text:
      errors.append(f"{system_spoke_rel} must document shutil.copyfile and copystat for SCAR-SYS-0005")
    if "SCAR-SYS-0006" not in sys_text:
      errors.append(f"{system_spoke_rel} must document SCAR-SYS-0006")
    if "TMPDIR" not in sys_text or "validate_runtime_path" not in sys_text:
      errors.append(f"{system_spoke_rel} must document TMPDIR and validate_runtime_path for SCAR-SYS-0006")
    if "SCAR-SYS-0007" not in sys_text:
      errors.append(f"{system_spoke_rel} must document SCAR-SYS-0007")
    if "SIGTERM" not in sys_text or "SignalTrap" not in sys_text:
      errors.append(f"{system_spoke_rel} must document SIGTERM and SignalTrap for SCAR-SYS-0007")
    if "SCAR-SYS-0008" not in sys_text:
      errors.append(f"{system_spoke_rel} must document SCAR-SYS-0008")
    if "mkdir" not in sys_text or "FileExistsError" not in sys_text:
      errors.append(f"{system_spoke_rel} must document mkdir and FileExistsError for SCAR-SYS-0008")

  # 11c. Dart & Flutter Scars Migrated to SQLite Registry & 5-Stage workflow_query_scars Wiring (GH-192)
  dart_guide_rel = "skills/makeflow/references/polyglot/dart_flutter.md"
  dart_guide = repo_path(dart_guide_rel)
  if not os.path.exists(dart_guide):
    errors.append(f"Missing {dart_guide_rel}")
  else:
    with open(dart_guide, encoding="utf-8") as f:
      dg_text = f.read()
    for d_scar in ("SCAR-LANG-DART-01", "SCAR-LANG-DART-02", "SCAR-LANG-DART-03", "SCAR-LANG-DART-04"):
      if d_scar in dg_text:
        errors.append(f"{dart_guide_rel} must not contain inline {d_scar} (migrated to SQLite scars_registry.db)")
    if "workflow_query_scars" not in dg_text:
      errors.append(f"{dart_guide_rel} must direct agents to query Dart/Flutter scars via workflow_query_scars")

  cat_09_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_09_path = repo_path(cat_09_rel)
  if os.path.exists(cat_09_path):
    with open(cat_09_path, encoding="utf-8") as f:
      cat_09_text = f.read()
    for d_scar in ("SCAR-LANG-DART-01", "SCAR-LANG-DART-02", "SCAR-LANG-DART-03", "SCAR-LANG-DART-04"):
      if d_scar in cat_09_text:
        errors.append(f"{cat_09_rel} must not index {d_scar} in static Markdown routing table")

  for stage_doc_rel in (
      "skills/makeflow/SKILL.md",
      "skills/makeflow/references/02_archaeology_and_planning.md",
      "skills/makeflow/references/03_tdd_and_code_quality.md",
      "skills/makeflow/references/04_six_pillars_adversarial_review.md",
      "skills/makeflow/references/07_ci_and_bot_triage.md",
      "skills/makeflow/references/08_subagent_orchestration.md",
      "agents/archaeology-worker.md",
      "agents/tdd-worker.md",
      "agents/adversarial-critic.md",
      "agents/triage-worker.md",
  ):
    stage_doc_path = repo_path(stage_doc_rel)
    if os.path.exists(stage_doc_path):
      with open(stage_doc_path, encoding="utf-8") as f:
        st_text = f.read()
      if "workflow_query_scars" not in st_text:
        errors.append(f"{stage_doc_rel} must wire workflow_query_scars into workflow stage execution")

  ref_03_rel = "skills/makeflow/references/03_tdd_and_code_quality.md"
  ref_03 = repo_path(ref_03_rel)
  if not os.path.exists(ref_03):
    errors.append(f"Missing {ref_03_rel}")
  else:
    with open(ref_03, encoding="utf-8") as f:
      r03_text = f.read()
    if "SCAR-PROC-0104" not in r03_text:
      errors.append(f"{ref_03_rel} must document SCAR-PROC-0104")
    if "SCAR-TEST-0009" not in r03_text:
      errors.append(f"{ref_03_rel} must document SCAR-TEST-0009")
    if "SCAR-TEST-0010" not in r03_text:
      errors.append(f"{ref_03_rel} must document SCAR-TEST-0010")

  ref_04_rel = "skills/makeflow/references/04_testing_isolation.md"
  ref_04 = repo_path(ref_04_rel)
  if not os.path.exists(ref_04):
    errors.append(f"Missing {ref_04_rel}")
  else:
    with open(ref_04, encoding="utf-8") as f:
      r04_text = f.read()
    if "SCAR-TEST-0008" not in r04_text or "two-tier" not in r04_text.lower():
      errors.append(f"{ref_04_rel} must document SCAR-TEST-0008 and two-tier test isolation")
    if "ephemeral loopback socket" not in r04_text.lower() and "127.0.0.1:0" not in r04_text:
      errors.append(f"{ref_04_rel} must document self-contained ephemeral loopback sockets (127.0.0.1:0)")

  # Archaeology worker and planning manual shift-left checks (SCAR-TEST-0011)
  arch_worker_rel = "agents/archaeology-worker.md"
  arch_worker = repo_path(arch_worker_rel)
  if not os.path.exists(arch_worker):
    errors.append(f"Missing {arch_worker_rel}")
  else:
    with open(arch_worker, encoding="utf-8") as f:
      aw_text = f.read()
    if "failure mechanism" not in aw_text.lower() or "burden" not in aw_text.lower():
      errors.append(f"{arch_worker_rel} must instruct worker to classify failure mechanisms and evaluate testing burden balance")
    if "evidence" not in aw_text.lower() or "guess" not in aw_text.lower():
      errors.append(f"{arch_worker_rel} Rule 5 must instruct worker to question verification evidence for Belnap claims")

  ref_02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  ref_02 = repo_path(ref_02_rel)
  if not os.path.exists(ref_02):
    errors.append(f"Missing {ref_02_rel}")
  else:
    with open(ref_02, encoding="utf-8") as f:
      r02_text = f.read()
    if "burden" not in r02_text.lower() or "Testing Strategy and Burden-Balance" not in r02_text:
      errors.append(f"{ref_02_rel} must mandate Testing Strategy and Burden-Balance Analysis in Target 20 plan disclosures")
    if "socratic" not in r02_text.lower() or "deliberation" not in r02_text.lower():
      errors.append(f"{ref_02_rel} must mandate Socratic Pre-Planning Deliberation protocol")
    if "invariant audit" not in r02_text.lower():
      errors.append(f"{ref_02_rel} must mandate Socratic Invariant Audit table in plan template")

  # TDD implementation worker definition
  tdd_worker_rel = "agents/tdd-worker.md"
  tdd_worker = repo_path(tdd_worker_rel)
  if not os.path.exists(tdd_worker):
    errors.append(f"Missing {tdd_worker_rel}")
  else:
    with open(tdd_worker, encoding="utf-8") as f:
      tdd_text = f.read()
    if "did the test fail" not in tdd_text.lower():
      errors.append(f"{tdd_worker_rel} Rule 1 must question test failure before code edits")
    if "unnecessary abstraction" not in tdd_text.lower() and "abstraction" not in tdd_text.lower():
      errors.append(f"{tdd_worker_rel} Rule 3 must question unnecessary code abstractions")

  # Critic agent and Six Pillars review definitions
  critic_agent_rel = "agents/adversarial-critic.md"
  critic_agent = repo_path(critic_agent_rel)
  if not os.path.exists(critic_agent):
    errors.append(f"Missing {critic_agent_rel}")
  else:
    with open(critic_agent, encoding="utf-8") as f:
      critic_text = f.read()
    if "approved_tree" not in critic_text:
      errors.append(f"{critic_agent_rel} Rule 2 must reference approved_tree.txt")
    if "git diff $(git merge-base HEAD origin/main) HEAD" in critic_text:
      errors.append(f"{critic_agent_rel} Rule 2 must not diff against HEAD")
    canonical_pillars = [
        "1. Intent",
        "2. Verification",
        "3. Architecture",
        "4. Blast Radius",
        "5. Reviewer Defense",
        "6. Immune Defenses & Crash Antibodies",
    ]
    for pillar in canonical_pillars:
      if f"### {pillar}" not in critic_text:
        errors.append(f"{critic_agent_rel} must contain canonical heading '### {pillar}'")
    if "blast radius" not in critic_text.lower():
      errors.append(f"{critic_agent_rel} must inspect blast radius as mandatory canary")
    if "compressed" not in critic_text.lower() and "table" not in critic_text.lower():
      errors.append(f"{critic_agent_rel} must prohibit compressed summary tables")
    if "comprehensiveness" not in critic_text.lower() and "comprehensive" not in critic_text.lower():
      errors.append(f"{critic_agent_rel} Pillar 2 must assess test comprehensiveness")
    if "tdd" not in critic_text.lower() and "test-driven" not in critic_text.lower():
      errors.append(f"{critic_agent_rel} Pillar 2 must mandate TDD methodology")
    if "failure falsification" not in critic_text.lower():
      errors.append(f"{critic_agent_rel} Pillar 2 must mandate failure falsification")
    if "burden" not in critic_text.lower() and "balance" not in critic_text.lower():
      errors.append(f"{critic_agent_rel} Pillar 2 must assess test execution burden balance")
    if "ephemeral" not in critic_text.lower():
      errors.append(f"{critic_agent_rel} Pillar 2 must clarify ephemeral loopback socket permissions")
    if "simple english" not in critic_text.lower():
      errors.append(f"{critic_agent_rel} Pillar 5 must enforce Simple English standards")
    if "20 words" not in critic_text:
      errors.append(f"{critic_agent_rel} Pillar 5 must document sentence length caps (20 words)")

  triage_agent_rel = "agents/triage-worker.md"
  triage_agent = repo_path(triage_agent_rel)
  if not os.path.exists(triage_agent):
    errors.append(f"Missing {triage_agent_rel}")
  else:
    with open(triage_agent, encoding="utf-8") as f:
      tw_text = f.read()
    if "configured quiescence" not in tw_text.lower():
      errors.append(f"{triage_agent_rel} Rule 2 must reference configured quiescence duration")
    if "defect" not in tw_text.lower() or "suggestion" not in tw_text.lower():
      errors.append(f"{triage_agent_rel} Rule 3 must interrogate whether bot comments are defects or suggestions")
    if "send_message" not in tw_text:
      errors.append(f"{triage_agent_rel} Rule 4 must instruct returning results via send_message")
    if "pre-fetched" in tw_text.lower():
      errors.append(f"{triage_agent_rel} must not require pre-fetched CI results from supervisor")

  ref_07_rel = "skills/makeflow/references/07_ci_and_bot_triage.md"
  ref_07 = repo_path(ref_07_rel)
  if not os.path.exists(ref_07):
    errors.append(f"Missing {ref_07_rel}")
  else:
    with open(ref_07, encoding="utf-8") as f:
      r07_text = f.read()
    if "triage-worker" not in r07_text.lower():
      errors.append(f"{ref_07_rel} must document triage-worker subagent delegation")
    if "reactive wakeup" not in r07_text.lower():
      errors.append(f"{ref_07_rel} must document reactive wakeup protocol for Target 70")
    if "maxwaitseconds" not in r07_text.lower() and "single-probe" not in r07_text.lower():
      errors.append(f"{ref_07_rel} must document single-probe non-blocking query option")
    if "`workers[\"triage-worker\"].model` (default `\"inherit\"`)" not in r07_text:
      errors.append(f"{ref_07_rel} must document workers[\"triage-worker\"].model default inherit")
    if "agyModelTiers" in r07_text:
      errors.append(f"{ref_07_rel} must not reference deprecated agyModelTiers")

  ref_04_protocol_rel = "skills/makeflow/references/04_critic_protocol.md"
  ref_04_protocol = repo_path(ref_04_protocol_rel)
  if not os.path.exists(ref_04_protocol):
    errors.append(f"Missing {ref_04_protocol_rel}")
  else:
    with open(ref_04_protocol, encoding="utf-8") as f:
      r04_proto_text = f.read()
    for pillar in canonical_pillars:
      if f"### {pillar}" not in r04_proto_text:
        errors.append(f"{ref_04_protocol_rel} must contain canonical heading '### {pillar}'")
    if "comprehensiveness" not in r04_proto_text.lower() and "comprehensive" not in r04_proto_text.lower():
      errors.append(f"{ref_04_protocol_rel} Pillar 2 must evaluate test comprehensiveness")
    if "tdd" not in r04_proto_text.lower() and "test-driven" not in r04_proto_text.lower():
      errors.append(f"{ref_04_protocol_rel} Pillar 2 must mandate TDD methodology")
    if "failure falsification" not in r04_proto_text.lower():
      errors.append(f"{ref_04_protocol_rel} Pillar 2 must mandate failure falsification")
    if "boundary" not in r04_proto_text.lower():
      errors.append(f"{ref_04_protocol_rel} Pillar 2 must evaluate boundary limits testing")
    if "counterfeit" not in r04_proto_text.lower():
      errors.append(f"{ref_04_protocol_rel} Pillar 2 must prohibit counterfeit mock-only passes")
    if "burden" not in r04_proto_text.lower():
      errors.append(f"{ref_04_protocol_rel} Pillar 2 must evaluate test burden balance")
    if "ephemeral" not in r04_proto_text.lower():
      errors.append(f"{ref_04_protocol_rel} Pillar 2 must clarify ephemeral loopback socket permissions")
    if "simple english" not in r04_proto_text.lower():
      errors.append(f"{ref_04_protocol_rel} Pillar 5 must evaluate Simple English compliance")
    if "20 words" not in r04_proto_text:
      errors.append(f"{ref_04_protocol_rel} Pillar 5 must document sentence length caps (20 words)")

  ref_04_review_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
  ref_04_review = repo_path(ref_04_review_rel)
  if not os.path.exists(ref_04_review):
    errors.append(f"Missing {ref_04_review_rel}")
  else:
    with open(ref_04_review, encoding="utf-8") as f:
      r04_rev_text = f.read()
    for pillar in canonical_pillars:
      if f"### {pillar}" not in r04_rev_text:
        errors.append(f"{ref_04_review_rel} must contain canonical heading '### {pillar}'")
    if "three-tier critic hierarchy" not in r04_rev_text.lower():
      errors.append(f"{ref_04_review_rel} must document the Progressive Three-Tier Critic Hierarchy")
    if "tier 3" not in r04_rev_text.lower() or "tier 2" not in r04_rev_text.lower() or "tier 1" not in r04_rev_text.lower():
      errors.append(f"{ref_04_review_rel} must document Tier 1, Tier 2, and Tier 3 execution mechanisms")
    if 'Model: "pro"' in r04_rev_text:
      errors.append(f"{ref_04_review_rel} must not hardcode Model: \"pro\" for critic dispatch")
    if '`workers["adversarial-critic"].model`' not in r04_rev_text:
      errors.append(f"{ref_04_review_rel} must reference workers[\"adversarial-critic\"].model for critic dispatch")
    if "model tiers" in r04_rev_text.lower():
      errors.append(f"{ref_04_review_rel} must not reference legacy 'model tiers' phrasing")
    if "scar-proc-0051" not in r04_rev_text.lower() and "degradation" not in r04_rev_text.lower():
      errors.append(f"{ref_04_review_rel} must document Dynamic Degradation Fallback (SCAR-PROC-0051)")
    if "scar-proc-0114" not in r04_rev_text.lower() and "read-before-define" not in r04_rev_text.lower():
      errors.append(f"{ref_04_review_rel} must document Sequential Read-Before-Define Barrier (SCAR-PROC-0114)")
    if "scar-proc-0115" not in r04_rev_text.lower() and "anti-single-blocker" not in r04_rev_text.lower():
      errors.append(f"{ref_04_review_rel} must document Anti-Single-Blocker Satisficing (SCAR-PROC-0115)")
    if "scar-proc-0121" not in r04_rev_text.lower() and "rubric anchoring" not in r04_rev_text.lower():
      errors.append(f"{ref_04_review_rel} must document Post-Compaction Rubric Anchoring (SCAR-PROC-0121)")

  ref_10_rel = "skills/makeflow/references/10_security_and_data_isolation.md"
  ref_10 = repo_path(ref_10_rel)
  if not os.path.exists(ref_10):
    errors.append(f"Missing {ref_10_rel}")
  else:
    with open(ref_10, encoding="utf-8") as f:
      r10_text = f.read()
    if "git reset --hard" not in r10_text or "git rebase" not in r10_text:
      errors.append(f"{ref_10_rel} must document destructive Git command protections")
    if "SCAR-TOOL-0007" in r10_text or "prefer dart" in r10_text.lower():
      errors.append(f"{ref_10_rel} must remove retired SCAR-TOOL-0007 and Dart-over-Python rules")
    if "SCAR-SH-0001" not in r10_text or "lib/guards/inline_script_guard.py" not in r10_text:
      errors.append(f"{ref_10_rel} must document SCAR-SH-0001 and lib/guards/inline_script_guard.py")
    if "SCAR-SYS-0005" not in r10_text or "copyfile" not in r10_text.lower():
      errors.append(f"{ref_10_rel} Section 5 must document SCAR-SYS-0005 and cross-user file promotion")
    if "SCAR-SYS-0006" not in r10_text or "TMPDIR" not in r10_text:
      errors.append(f"{ref_10_rel} Section 6 must document SCAR-SYS-0006 and native runtime environment path pre-flight")
    if "SCAR-SYS-0007" not in r10_text or "SignalTrap" not in r10_text:
      errors.append(f"{ref_10_rel} Section 7 must document SCAR-SYS-0007 and POSIX signal trapping")
    if "SCAR-SYS-0008" not in r10_text or "mkdir" not in r10_text:
      errors.append(f"{ref_10_rel} Section 8 must document SCAR-SYS-0008 and atomic directory-based locks")

  # 12. SKILL.md and rules/AGENTS.md Size Ceilings (SCAR-PROC-0099, SCAR-DOC-0016, GH-330)
  agents_budget_rel = "rules/AGENTS.md"
  agents_budget_md = repo_path(agents_budget_rel)
  if not os.path.exists(agents_budget_md):
    errors.append(f"Missing {agents_budget_rel}")
  else:
    agents_bytes = os.path.getsize(agents_budget_md)
    if agents_bytes > 24000:
      errors.append(
          f"{agents_budget_rel} is {agents_bytes} bytes, exceeding SCAR-DOC-0016 24000-byte limit"
      )
    else:
      print(f"✔ {agents_budget_rel} size ({agents_bytes} bytes) is within 24000-byte limit.")

  skill_rel = "skills/makeflow/SKILL.md"
  skill_md = repo_path(skill_rel)
  if not os.path.exists(skill_md):
    errors.append(f"Missing {skill_rel}")
  else:
    skill_bytes = os.path.getsize(skill_md)
    if skill_bytes > 24576:
      errors.append(
          f"{skill_rel} is {skill_bytes} bytes, exceeding SCAR-PROC-0099 24576-byte limit"
      )
    else:
      print(f"✔ {skill_rel} size ({skill_bytes} bytes) is within 24 KB limit.")
    with open(skill_md, encoding="utf-8") as f:
      s_text = f.read()
    if "<brain>" in s_text or "<brain/" in s_text:
      errors.append(
          f"{skill_rel} must remain platform-neutral and not reference '<brain>'"
      )
    else:
      print(f"✔ {skill_rel} is platform-neutral (no <brain> references).")
    if "`workers[\"archaeology-worker\"].model` (default `\"inherit\"`)" not in s_text:
      errors.append(f"{skill_rel} Target 15 must document workers[\"archaeology-worker\"].model default inherit")
    if "`workers[\"tdd-worker\"].model` (default `\"inherit\"`)" not in s_text:
      errors.append(f"{skill_rel} Target 30 must document workers[\"tdd-worker\"].model default inherit")
    if "`workers[\"adversarial-critic\"].model` (default `\"inherit\"`)" not in s_text:
      errors.append(f"{skill_rel} Target 40 must document workers[\"adversarial-critic\"].model default inherit")
    if "`workers[\"triage-worker\"].model` (default `\"inherit\"`)" not in s_text:
      errors.append(f"{skill_rel} Target 70 must document workers[\"triage-worker\"].model default inherit")
    if "agyModelTiers" in s_text:
      errors.append(f"{skill_rel} must not reference deprecated agyModelTiers")
    if "workers" not in s_text or "supervisor" not in s_text or "/compact" not in s_text:
      errors.append(
          f"{skill_rel} must document configurable 'workers' modes ('supervisor'/'subagent') and '/compact' guidance before Target 40"
      )
    if "burden" not in s_text.lower() and "feasibility" not in s_text.lower():
      errors.append(f"{skill_rel} must document testing burden balance in Target 15 / Target 20")
    if "socratic" not in s_text.lower() or "deliberation" not in s_text.lower():
      errors.append(f"{skill_rel} Target 20 must instruct supervisor to evaluate Socratic pre-planning questions")

  # 13. Antigravity Development Rules (rules/AGENTS.md)
  agents_rel = "rules/AGENTS.md"
  agents_md = repo_path(agents_rel)
  if not os.path.exists(agents_md):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_md, encoding="utf-8") as f:
      a_text = f.read()
    if "SCAR-TOOL-0007" in a_text or "prefer dart over python" in a_text.lower():
      errors.append(f"{agents_rel} must remove retired SCAR-TOOL-0007 Dart-over-Python preference")
    if "lib/guards/inline_script_guard.py" not in a_text:
      errors.append(f"{agents_rel} Section 3.1 must document lib/guards/inline_script_guard.py enforcement")
    if "temporary directory" not in a_text:
      errors.append(f"{agents_rel} must specify writing temporary scripts to temporary directories")
    if "SCAR-PROC-0104" not in a_text or "targeted test loops" not in a_text.lower():
      errors.append(f"{agents_rel} Section 3 must document SCAR-PROC-0104 and targeted test loops")
    if "SCAR-TEST-0009" not in a_text or "fail-fast" not in a_text.lower():
      errors.append(f"{agents_rel} Section 3 must document SCAR-TEST-0009 and fail-fast targeted test loops")
    if "SCAR-TEST-0010" not in a_text or "static analysis" not in a_text.lower():
      errors.append(f"{agents_rel} Section 3 must document SCAR-TEST-0010 and pre-flight structural static analysis")
    if "SCAR-TEST-0008" not in a_text or "two tiers" not in a_text.lower():
      errors.append(f"{agents_rel} Section 2 must document SCAR-TEST-0008 and two-tier test isolation")
    if "ephemeral loopback socket" not in a_text.lower() and "127.0.0.1:0" not in a_text:
      errors.append(f"{agents_rel} Section 2 must clarify ephemeral loopback socket permissions")
    if "SCAR-SYS-0005" not in a_text or "shutil.copyfile" not in a_text:
      errors.append(f"{agents_rel} Section 2 must document SCAR-SYS-0005 cross-user file promotion")
    if "SCAR-SYS-0006" not in a_text or "validate_runtime_path" not in a_text and "TMPDIR" not in a_text:
      errors.append(f"{agents_rel} Section 2 must document SCAR-SYS-0006 native runtime environment path pre-flight")
    if "SCAR-SYS-0007" not in a_text or "SignalTrap" not in a_text:
      errors.append(f"{agents_rel} Section 2 must document SCAR-SYS-0007 POSIX signal trapping")
    if "SCAR-SYS-0008" not in a_text or "mkdir" not in a_text:
      errors.append(f"{agents_rel} Section 2 must document SCAR-SYS-0008 atomic directory locks")
    if "SCAR-TEST-0011" not in a_text or "burden-balance" not in a_text.lower() and "burden balance" not in a_text.lower():
      errors.append(f"{agents_rel} Section 1.1 must document SCAR-TEST-0011 testing strategy and burden-balance analysis")
    if "socratic" not in a_text.lower() or "invariant audit" not in a_text.lower():
      errors.append(f"{agents_rel} Section 1.1 must document Socratic pre-planning inquiry and invariant audit table")
    if not any("rules/AGENTS.md" in e for e in errors):
      print(f"✔ Antigravity development rules ({agents_rel}) valid.")

  # 14. Built-in Technical English Guidelines, README.md Overhaul & Configuration Docs (GH-152, GH-344)
  readme_rel = "README.md"
  readme_path = repo_path(readme_rel)
  if not os.path.exists(readme_path):
    errors.append(f"Missing {readme_rel}")
  else:
    with open(readme_path, encoding="utf-8") as f:
      rm_text = f.read()
    if "skills/makeflow/references/resources/language/english/" not in rm_text:
      errors.append(
          f"{readme_rel} must reference skills/makeflow/references/resources/language/english/"
      )
    elif "SimpleEnglish" in rm_text or "AminBlg/SimpleEnglish" in rm_text:
      errors.append(f"{readme_rel} must not recommend external SimpleEnglish plugin")
    else:
      print("✔ Built-in Technical English guidelines documented in README.md.")

    if "socratic" not in rm_text.lower() or "invariant" not in rm_text.lower():
      errors.append(f"{readme_rel} must explain built-in Socratic deliberation and invariant auditing")
    if "socratic intake prompt" in rm_text.lower():
      errors.append(f"{readme_rel} must not contain obsolete 'Socratic Intake Prompt' instructions")
    if "jira" in rm_text.lower() or "linear" in rm_text.lower():
      errors.append(f"{readme_rel} must not claim unsupported Jira or Linear trackers")
    if "docs/configuration.md" not in rm_text:
      errors.append(f"{readme_rel} must link to docs/configuration.md")

  cfg_doc_rel = "docs/configuration.md"
  cfg_doc_path = repo_path(cfg_doc_rel)
  if not os.path.exists(cfg_doc_path):
    errors.append(f"Missing {cfg_doc_rel}")
  else:
    with open(cfg_doc_path, encoding="utf-8") as f:
      cfg_text = f.read()
    if '"workers"' not in cfg_text or '"mode": "supervisor"' not in cfg_text or '"mode": "subagent"' not in cfg_text:
      errors.append(f"{cfg_doc_rel} config snippet must show 'workers' with 'supervisor' and 'subagent' modes")
    for role in (
        "adversarial-critic",
        "archaeology-worker",
        "tdd-worker",
        "triage-worker",
    ):
      if f'"{role}"' not in cfg_text:
        errors.append(f"{cfg_doc_rel} config snippet must show '{role}'")
      if role not in cfg_text:
        errors.append(f"{cfg_doc_rel} must document worker role '{role}'")
    for removed_role in ("synthetic-scar-importer", "socratic-probe-writer"):
      if removed_role in cfg_text:
        errors.append(f"{cfg_doc_rel} must not document removed worker role '{removed_role}'")

    if "triage-worker" not in cfg_text or "quiescence" not in cfg_text.lower() or "triage table" not in cfg_text.lower():
      errors.append(f"{cfg_doc_rel} must explain triage-worker purpose (CI polling, quiescence, triage table)")
    if "archaeology-worker" not in cfg_text or "polyglot" not in cfg_text.lower():
      errors.append(f"{cfg_doc_rel} must explain archaeology-worker purpose (discovery, polyglot scan)")
    if "adversarial-critic" not in cfg_text or "six pillars" not in cfg_text.lower():
      errors.append(f"{cfg_doc_rel} must explain adversarial-critic purpose (independent review, Six Pillars)")
    if "tdd-worker" not in cfg_text or "red-green-refactor" not in cfg_text.lower():
      errors.append(f"{cfg_doc_rel} must explain tdd-worker purpose (TDD, red-green-refactor)")
    if "reasoning effort" not in cfg_text.lower() and "/effort" not in cfg_text:
      errors.append(f"{cfg_doc_rel} must document reasoning effort inheritance for 'inherit'")
    if "verbatim" not in cfg_text.lower() or "inherit" not in cfg_text:
      errors.append(f"{cfg_doc_rel} must document verbatim workers.<role>.model pass-through and 'inherit' default")
    if "agyModelTiers" in cfg_text or "map_to_agy_tier" in cfg_text:
      errors.append(f"{cfg_doc_rel} must not reference deprecated agyModelTiers or map_to_agy_tier")

  # 15. Pre-flight Static Check Integration in Makefile and scripts (SCAR-TEST-0010)
  makefile_rel = "Makefile"
  makefile_path = repo_path(makefile_rel)
  if not os.path.exists(makefile_path):
    errors.append(f"Missing {makefile_rel}")
  else:
    with open(makefile_path, encoding="utf-8") as f:
      mk_text = f.read()
    errors.extend(
        check_makefile_test_discovery(
            mk_text, ("test-safe-copy", "test-env-preflight")
        )
    )

  static_check_rel = "scripts/static_check.py"
  static_check_script = repo_path(static_check_rel)
  if not os.path.exists(static_check_script):
    errors.append(f"Missing {static_check_rel}")
  static_test_rel = "tests/test_static_analysis.py"
  static_test_script = repo_path(static_test_rel)
  if not os.path.exists(static_test_script):
    errors.append(f"Missing {static_test_rel}")
  safe_copy_rel = "lib/safe_copy.py"
  safe_copy_script = repo_path(safe_copy_rel)
  if not os.path.exists(safe_copy_script):
    errors.append(f"Missing {safe_copy_rel}")
  safe_copy_test_rel = "tests/test_safe_copy.py"
  safe_copy_test_script = repo_path(safe_copy_test_rel)
  if not os.path.exists(safe_copy_test_script):
    errors.append(f"Missing {safe_copy_test_rel}")
  env_preflight_rel = "scripts/env_preflight.py"
  env_preflight_script = repo_path(env_preflight_rel)
  if not os.path.exists(env_preflight_script):
    errors.append(f"Missing {env_preflight_rel}")
  env_preflight_test_rel = "tests/test_env_preflight.py"
  env_preflight_test_script = repo_path(env_preflight_test_rel)
  if not os.path.exists(env_preflight_test_script):
    errors.append(f"Missing {env_preflight_test_rel}")

  # 16. Python Interpreter Inheritance (sys.executable in test subprocesses)
  hooks_helper_rel = "tests/hooks_test_helpers.py"
  hooks_helper_path = repo_path(hooks_helper_rel)
  if not os.path.exists(hooks_helper_path):
    errors.append(f"Missing {hooks_helper_rel}")
  else:
    with open(hooks_helper_path, encoding="utf-8") as f:
      helper_text = f.read()
    if "sys.executable" not in helper_text:
      errors.append(
          f"{hooks_helper_rel} must use sys.executable for child subprocesses"
      )
    if '["python3"' in helper_text or "['python3'" in helper_text:
      errors.append(
          f"{hooks_helper_rel} must not hardcode 'python3' in subprocess calls"
      )

  for hooks_test_rel in (
      "tests/test_hooks.py",
      "tests/test_hooks_pre_tool_guard.py",
      "tests/test_hooks_git_guards.py",
      "tests/test_hooks_session_and_cli.py",
  ):
    hooks_test_script = repo_path(hooks_test_rel)
    if not os.path.exists(hooks_test_script):
      errors.append(f"Missing {hooks_test_rel}")
      continue
    with open(hooks_test_script, encoding="utf-8") as f:
      ht_text = f.read()
    if '["python3"' in ht_text or "['python3'" in ht_text:
      errors.append(
          f"{hooks_test_rel} must not hardcode 'python3' in subprocess calls"
      )

  mcp_test_rel = "tests/test_mcp_server.py"
  mcp_test_script = repo_path(mcp_test_rel)
  if os.path.exists(mcp_test_script):
    with open(mcp_test_script, encoding="utf-8") as f:
      mt_text = f.read()
    if "sys.executable" not in mt_text:
      errors.append(f"{mcp_test_rel} must use sys.executable for child subprocesses")
    if '["python3"' in mt_text or "['python3'" in mt_text:
      errors.append(f"{mcp_test_rel} must not hardcode 'python3' in subprocess calls")

  # 17. Ticket Disambiguation, Branch Naming, and Ledger Schema
  history_json_rel = ".workflow/history.json"
  history_json_path = repo_path(history_json_rel)
  if not os.path.exists(history_json_path):
    errors.append(f"Missing {history_json_rel}")
  else:
    try:
      with open(history_json_path, encoding="utf-8") as f:
        history_data = json.load(f)
      local_id_regex = re.compile(r"^LOCAL-[1-9][0-9]*$")
      gh_id_regex = re.compile(r"^GH-[1-9][0-9]*$")
      for idx, item in enumerate(history_data):
        item_id = item.get("id")
        issue_url = item.get("issue_url")
        if not item_id:
          errors.append(f"{history_json_rel} entry {idx} is missing 'id'")
          continue
        if local_id_regex.match(item_id):
          if issue_url is not None:
            errors.append(f"{history_json_rel} entry {idx} ({item_id}) is a local ticket but has non-null issue_url: {issue_url}")
        elif gh_id_regex.match(item_id):
          if not issue_url or not issue_url.startswith("https://github.com/"):
            errors.append(f"{history_json_rel} entry {idx} ({item_id}) is a GitHub ticket but lacks valid GitHub issue_url")
        else:
          errors.append(f"{history_json_rel} entry {idx} has invalid id '{item_id}' - must match LOCAL-<N> or GH-<N>")
    except Exception as e:
      errors.append(f"Error parsing {history_json_rel}: {e}")

  history_md_rel = ".workflow/history.md"
  history_md_path = repo_path(history_md_rel)
  if not os.path.exists(history_md_path):
    errors.append(f"Missing {history_md_rel}")
  else:
    with open(history_md_path, encoding="utf-8") as f:
      hmd_text = f.read()
    if "(Local)" in hmd_text:
      errors.append(f"{history_md_rel} must use LOCAL-<N> instead of '#<N> (Local)'")
    if "GH-1" not in hmd_text:
      errors.append(f"{history_md_rel} must use GH-<N> for GitHub issue links")

  # Request History Ledger Git lifecycle documentation check
  ledger_ref_rel = "skills/makeflow/references/12_request_history_ledger.md"
  ledger_ref = repo_path(ledger_ref_rel)
  if os.path.exists(ledger_ref):
    with open(ledger_ref, encoding="utf-8") as f:
      ledger_text = f.read()
    if "git push origin main" not in ledger_text:
      errors.append(
          f"{ledger_ref_rel} must document 'git push origin main' for Target 90"
          " history commit push"
      )
    if "branch protection" not in ledger_text.lower():
      errors.append(
          f"{ledger_ref_rel} must document branch protection lifecycle for request"
          " history ledger"
      )

  intake_ref_rel = "skills/makeflow/references/01_intake_and_branching.md"
  intake_ref = repo_path(intake_ref_rel)
  if os.path.exists(intake_ref):
    with open(intake_ref, encoding="utf-8") as f:
      intake_text = f.read()
    if "feat/local-" not in intake_text and "feat/local-<N>" not in intake_text:
      errors.append(f"{intake_ref_rel} must mandate 'feat/local-<N>-<slug>' or 'fix/local-<N>-<slug>' for ad-hoc / local tasks")

  hygiene_ref_rel = "skills/makeflow/references/05_pre_commit_hygiene.md"
  hygiene_ref = repo_path(hygiene_ref_rel)
  if os.path.exists(hygiene_ref):
    with open(hygiene_ref, encoding="utf-8") as f:
      hygiene_text = f.read()
    if "Ticket: LOCAL-" not in hygiene_text:
      errors.append(f"{hygiene_ref_rel} must document 'Ticket: LOCAL-<N>' for local session commits")
    if "closes #" in hygiene_text.lower() and "never" not in hygiene_text.lower() and "prohibit" not in hygiene_text.lower() and "forbid" not in hygiene_text.lower():
      errors.append(f"{hygiene_ref_rel} must explicitly forbid 'closes #' on local session commits")

  agents_rule_rel = "rules/AGENTS.md"
  agents_rule = repo_path(agents_rule_rel)
  if os.path.exists(agents_rule):
    with open(agents_rule, encoding="utf-8") as f:
      agents_text = f.read()
    if "LOCAL-" not in agents_text:
      errors.append(f"{agents_rule_rel} must codify LOCAL-<N> ticket disambiguation")
    if "closes #" not in agents_text and "Closes #" not in agents_text:
      errors.append(f"{agents_rule_rel} must forbid 'closes #' syntax on local session commits")

  # Adapter and Platform Guidance Alignment for Local Tickets
  for path, expected_tokens in [
      *((adapter_rel, ["feat/local-", "closes #"]) for adapter_rel in CROSS_AGENT_ADAPTER_FILES),
      ("skills/makeflow/SKILL.md", ["feat/local-", "closes #", "LOCAL-", "GH-"]),
  ]:
    full_path = repo_path(path)
    if os.path.exists(full_path):
      with open(full_path, encoding="utf-8") as f:
        content = f.read()
      for token in expected_tokens:
        if token not in content:
          errors.append(f"{path} missing expected token '{token}' for local ticket disambiguation")

  # Diagnostic Path Formatting (GH-63)
  path_formatting_errors = validate_diagnostic_path_formatting()
  errors.extend(path_formatting_errors)
  if not path_formatting_errors:
    print("✔ Diagnostic missing path formatting (GH-63) verified.")

  # Arbitrary CWD Execution Validation (GH-60)
  cwd_errors = validate_arbitrary_cwd_execution()
  errors.extend(cwd_errors)
  if not cwd_errors and os.environ.get("_COMPAT_CHILD") != "1":
    print("✔ Arbitrary CWD execution verified from temporary directory.")

  return errors


validate_all = validate


class TestCrossAgentCompatibility(unittest.TestCase):
  """Unittest wrapper for core cross-agent compatibility and manifest invariants (GH-205, GH-502)."""

  def test_cross_agent_compatibility(self):
    """Verifies all cross-agent configuration files, adapters, and scar invariants."""
    errors = _collect_compatibility_errors()
    if not errors:
      print("\n✔ All cross-agent configuration files validated successfully!")
    self.assertEqual(
        errors,
        [],
        f"Validation failed with {len(errors)} error(s):\n"
        + "\n".join(f"  - {err}" for err in errors),
    )

  def test_check_makefile_test_discovery_requires_single_active_command(self):
    """Negative falsification: split-line or commented tokens must not satisfy discovery check."""
    valid_mk = (
        "PYTHON ?= python3\n"
        "test-static:\n\t@true\n"
        "test-sample:\n\t@true\n"
        "test: test-static\n"
        '\t@$(PYTHON) "$(SCRIPTS_DIR)/run_tests.py" --tests-dir "$(TESTS_DIR)" --jobs "$(JOBS)" --failfast || $(PYTHON) emit_reflex.py\n'
    )
    self.assertEqual(
        check_makefile_test_discovery(valid_mk, ("test-sample",)), []
    )

    continued_mk = (
        "PYTHON ?= python3\n"
        "test-static:\n\t@true\n"
        "test: test-static\n"
        '\t@$(PYTHON) "$(SCRIPTS_DIR)/run_tests.py" \\\n'
        '\t\t--tests-dir "$(TESTS_DIR)" --jobs "$(JOBS)" --failfast\n'
    )
    self.assertEqual(check_makefile_test_discovery(continued_mk), [])

    commented_mk = (
        "PYTHON ?= python3\n"
        "test-static:\n\t@true\n"
        "test: test-static\n"
        '\t# $(PYTHON) "$(SCRIPTS_DIR)/run_tests.py" --tests-dir "$(TESTS_DIR)"\n'
        "\t@true\n"
    )
    self.assertTrue(
        any("test:' recipe" in err for err in check_makefile_test_discovery(commented_mk))
    )

    split_pipeline_mk = (
        "PYTHON ?= python3\n"
        "test-static:\n\t@true\n"
        "test: test-static\n"
        '\t@echo "$(TESTS_DIR)"\n'
        '\t@python3 "$(SCRIPTS_DIR)/run_tests.py" --tests-dir "$(TESTS_DIR)" || $(PYTHON) emit_reflex.py\n'
    )
    self.assertTrue(
        any("test:' recipe" in err for err in check_makefile_test_discovery(split_pipeline_mk))
    )


class TestOpenCodeCrossAgentParity(unittest.TestCase):
  """Verifies native OpenCode adapter, SKILL.md compatibility, and docs parity (GH-480, GH-484, GH-502)."""

  def test_skill_frontmatter_and_opencode_adapter_parity(self) -> None:
    """SKILL.md lists opencode and adapters/opencode/ satisfies cross-agent parity invariants."""
    with open(repo_path("skills/makeflow/SKILL.md"), "r", encoding="utf-8") as fh:
      skill_text = fh.read()
    compat_line = next(
        (ln for ln in skill_text.splitlines() if ln.startswith("compatibility:")),
        "",
    )
    self.assertIn("opencode", compat_line.split())

    with open(repo_path("adapters/opencode/AGENTS.md"), "r", encoding="utf-8") as fh:
      oc_agents = fh.read()
    for required_token in (
        "SCAR-PROC-0102",
        "SCAR-SH-0001",
        "SCAR-ARCH-0005",
        "SCAR-ARCH-0008",
        "SCAR-TOOL-0016",
        "SCAR-PROC-0095",
        "SCAR-PROC-0124",
        "SCAR-PROC-0160",
        "SCAR-PROC-0161",
        "SCAR-PROC-0162",
        "SCAR-GIT-0020",
        "Target 20",
        "Target 42",
        "Target 45",
        "Target 50",
        "Target 60",
        "Target 75",
    ):
      self.assertIn(required_token, oc_agents)
    self.assertNotIn("<brain>", oc_agents)
    self.assertNotIn("SCAR-TOOL-0007", oc_agents)

    for rel in (
        "adapters/opencode/opencode.json",
        "adapters/opencode/plugins/makeflow/package.json",
        "adapters/opencode/plugins/makeflow/index.js",
        "adapters/opencode/plugins/makeflow/tui.js",
        "adapters/opencode/plugins/makeflow/rpc.js",
        "adapters/opencode/agents/archaeology-worker.md",
        "adapters/opencode/agents/tdd-worker.md",
        "adapters/opencode/agents/adversarial-critic.md",
        "adapters/opencode/agents/triage-worker.md",
    ):
      self.assertTrue(os.path.isfile(repo_path(rel)), f"Missing {rel}")

  def test_opencode_documented_across_readme_and_docs_tree(self) -> None:
    """README.md, docs/index.md, docs/multi-agent.md, docs/opencode.md, docs/configuration.md, and ref 13 cover OpenCode."""
    checks = {
        "README.md": ("OpenCode", "docs/opencode.md", "--opencode"),
        "docs/index.md": ("OpenCode", "opencode.md"),
        "docs/multi-agent.md": ("OpenCode", "opencode.md", "seven"),
        "docs/opencode.md": (
            "install.sh --opencode",
            "make install-opencode",
            "opencode.json",
            "plugins/makeflow/",
            "tui.js",
            "cli.json",
            "uninstall",
        ),
        "docs/configuration.md": (
            "`opencode`",
            "~/.config/opencode/plugin_data/makeflow/config.json",
        ),
        "skills/makeflow/references/13_configuration_and_user_preferences.md": (
            "`opencode`",
            "~/.config/opencode/plugin_data/makeflow/config.json",
        ),
    }
    for rel, tokens in checks.items():
      full = repo_path(rel)
      self.assertTrue(os.path.isfile(full), f"Missing doc file: {rel}")
      with open(full, "r", encoding="utf-8") as fh:
        content = fh.read()
      for tok in tokens:
        self.assertIn(tok, content, f"{rel} missing expected token '{tok}'")

  def test_canonical_cross_agent_adapter_files_constant_and_aliases(self) -> None:
    """CROSS_AGENT_ADAPTER_FILES includes all seven adapters and anchors all parity constants (GH-484, GH-850)."""
    expected_adapters = (
        "CLAUDE.md",
        ".cursorrules",
        ".cursor/rules/makeflow.mdc",
        ".github/copilot-instructions.md",
        "adapters/chatgpt/instructions.md",
        "adapters/opencode/AGENTS.md",
        "adapters/grok/AGENTS.md",
    )
    self.assertEqual(CROSS_AGENT_ADAPTER_FILES, expected_adapters)
    self.assertEqual(
        TARGET_90_SUMMARY_ADAPTER_FILES,
        (
            "CLAUDE.md",
            "adapters/chatgpt/instructions.md",
            "adapters/opencode/AGENTS.md",
            "adapters/grok/AGENTS.md",
        ),
    )

    for alias_name, alias_val in (
        ("SCAR_ARCH_08_ADAPTER_FILES", SCAR_ARCH_08_ADAPTER_FILES),
        ("REVIEW_PROMOTION_ADAPTER_FILES", REVIEW_PROMOTION_ADAPTER_FILES),
        ("BLACK_BOX_HARNESS_ADAPTER_FILES", BLACK_BOX_HARNESS_ADAPTER_FILES),
        ("PLAN_SPEC_ADAPTER_FILES", PLAN_SPEC_ADAPTER_FILES),
        ("DART_SCRATCH_SCRIPT_ADAPTER_FILES", DART_SCRATCH_SCRIPT_ADAPTER_FILES),
    ):
      with self.subTest(alias=alias_name):
        self.assertEqual(alias_val, CROSS_AGENT_ADAPTER_FILES)

    for tuple_name, files_tuple in (
        ("SCAR_ARCH_08_TARGET_FILES", SCAR_ARCH_08_TARGET_FILES),
        ("TARGET_90_CHANGELOG_FILES", TARGET_90_CHANGELOG_FILES),
        ("SCAR_PROC_95_AIRLOCK_FILES", SCAR_PROC_95_AIRLOCK_FILES),
        ("TARGET_30_REGRESSION_GATE_FILES", TARGET_30_REGRESSION_GATE_FILES),
        ("ARCHAEOLOGY_FILE_TREE_DISPATCH_FILES", ARCHAEOLOGY_FILE_TREE_DISPATCH_FILES),
        ("TARGET_42_AIRLOCK_CONTRACT_FILES", TARGET_42_AIRLOCK_CONTRACT_FILES),
        ("TARGET_42_ADAPTER_AND_RULE_FILES", TARGET_42_ADAPTER_AND_RULE_FILES),
        ("REVIEW_PROMOTION_CONTRACT_FILES", REVIEW_PROMOTION_CONTRACT_FILES),
        ("BLACK_BOX_HARNESS_CONTRACT_FILES", BLACK_BOX_HARNESS_CONTRACT_FILES),
        ("PLAN_SPEC_AND_BDD_CONTRACT_FILES", PLAN_SPEC_AND_BDD_CONTRACT_FILES),
        ("GRADUATED_AGENTS_CONTRACT_FILES", GRADUATED_AGENTS_CONTRACT_FILES),
        ("CRITIC_REVIEW_DISPLAY_CONTRACT_FILES", CRITIC_REVIEW_DISPLAY_CONTRACT_FILES),
        ("DART_SCRATCH_SCRIPT_RULE_FILES", DART_SCRATCH_SCRIPT_RULE_FILES),
    ):
      with self.subTest(contract_tuple=tuple_name):
        self.assertIn("adapters/opencode/AGENTS.md", files_tuple)

  def test_no_legacy_five_adapter_literal_sequences_remain(self) -> None:
    """AST guard verifies zero legacy five-adapter literal sequences remain across all compat files (GH-484, GH-502)."""
    legacy_five = set(CROSS_AGENT_ADAPTER_FILES) - {
        "adapters/opencode/AGENTS.md",
        "adapters/grok/AGENTS.md",
    }

    def _find_legacy_five_sequences(source_text: str) -> list[int]:
      tree = ast.parse(source_text)
      hits: list[int] = []
      for node in ast.walk(tree):
        if not isinstance(node, (ast.Tuple, ast.List)):
          continue
        direct_strs = {
            elt.value
            for elt in node.elts
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
        }
        nested_first_strs = {
            elt.elts[0].value
            for elt in node.elts
            if isinstance(elt, (ast.Tuple, ast.List))
            and elt.elts
            and isinstance(elt.elts[0], ast.Constant)
            and isinstance(elt.elts[0].value, str)
        }
        for candidate in (direct_strs, nested_first_strs):
          if legacy_five.issubset(candidate) and "adapters/opencode/AGENTS.md" not in candidate:
            hits.append(node.lineno)
            break
      return sorted(set(hits))

    tests_dir = repo_path("tests")
    scan_files = [
        "tests/cross_agent_helpers.py",
        "tests/test_cross_agent_compatibility.py",
        *sorted(
            f"tests/{fname}"
            for fname in os.listdir(tests_dir)
            if fname.startswith("test_compat_") and fname.endswith(".py")
        ),
    ]
    self.assertGreaterEqual(len(scan_files), 11)
    for rel_path in scan_files:
      with self.subTest(file=rel_path):
        with open(repo_path(rel_path), "r", encoding="utf-8") as fh:
          live_src = fh.read()
        self.assertEqual(
            _find_legacy_five_sequences(live_src),
            [],
            f"Found legacy five-adapter literal sequences omitting adapters/opencode/AGENTS.md in {rel_path}",
        )

    # Negative falsification (SCAR-TEST-0050): prove synthetic legacy list and tuple-table are detected
    sample_legacy_list = (
        'ADAPTERS = ("CLAUDE.md", ".cursorrules", ".cursor/rules/makeflow.mdc",'
        ' ".github/copilot-instructions.md", "adapters/chatgpt/instructions.md")\n'
    )
    self.assertEqual(_find_legacy_five_sequences(sample_legacy_list), [1])

    sample_legacy_table = (
        'MUTATIONS = [\n'
        '    ("CLAUDE.md", "tok", "X"),\n'
        '    (".cursorrules", "tok", "X"),\n'
        '    (".cursor/rules/makeflow.mdc", "tok", "X"),\n'
        '    (".github/copilot-instructions.md", "tok", "X"),\n'
        '    ("adapters/chatgpt/instructions.md", "tok", "X"),\n'
        ']\n'
    )
    self.assertEqual(_find_legacy_five_sequences(sample_legacy_table), [1])

  def test_single_canonical_global_config_path_across_docs_templates_and_adapters(
      self,
  ) -> None:
    """Verifies templates, docs, API docs, and all seven adapters omit legacy ~/.gemini/config/makeflow.json (GH-536, GH-850)."""
    canonical_adapter_paths = {
        "CLAUDE.md": "~/.claude/plugin_data/makeflow/config.json",
        ".cursorrules": "~/.cursor/plugin_data/makeflow/config.json",
        ".cursor/rules/makeflow.mdc": "~/.cursor/plugin_data/makeflow/config.json",
        ".github/copilot-instructions.md": "~/.copilot/plugin_data/makeflow/config.json",
        "adapters/chatgpt/instructions.md": "~/.chatgpt/plugin_data/makeflow/config.json",
        "adapters/opencode/AGENTS.md": "~/.config/opencode/plugin_data/makeflow/config.json",
        "adapters/grok/AGENTS.md": "~/.grok/plugin_data/makeflow/config.json",
    }
    self.assertEqual(
        tuple(canonical_adapter_paths.keys()), CROSS_AGENT_ADAPTER_FILES
    )

    files_forbidding_legacy = (
        "default_config.json",
        ".workflow/config.json.example",
        "docs/configuration.md",
        "skills/makeflow/references/13_configuration_and_user_preferences.md",
        "docs/api/lib/config/agent_paths.md",
        "docs/api/lib/config/loader.md",
        *CROSS_AGENT_ADAPTER_FILES,
    )
    for rel_path in files_forbidding_legacy:
      with self.subTest(file=rel_path):
        with open(repo_path(rel_path), "r", encoding="utf-8") as fh:
          content = fh.read()
        self.assertNotIn(
            "~/.gemini/config/makeflow.json",
            content,
            f"{rel_path} still references retired legacy ~/.gemini/config/makeflow.json",
        )
        self.assertNotIn(
            "legacy_config_paths",
            content,
            f"{rel_path} still references retired legacy_config_paths",
        )
        if rel_path in canonical_adapter_paths:
          self.assertIn(
              canonical_adapter_paths[rel_path],
              content,
              f"{rel_path} missing canonical user-global config path",
          )

  def test_grok_adapter_and_marketplace_parity(self) -> None:
    """SKILL.md lists grok and adapters/grok/ + .grok-plugin/ satisfy cross-agent parity (GH-850)."""
    with open(repo_path("skills/makeflow/SKILL.md"), "r", encoding="utf-8") as fh:
      skill_text = fh.read()
    compat_line = next(
        (ln for ln in skill_text.splitlines() if ln.startswith("compatibility:")),
        "",
    )
    self.assertIn("grok", compat_line.split())

    with open(repo_path("adapters/grok/AGENTS.md"), "r", encoding="utf-8") as fh:
      grok_agents = fh.read()
    for required_token in (
        "SCAR-PROC-0102",
        "SCAR-SH-0001",
        "SCAR-ARCH-0005",
        "SCAR-ARCH-0008",
        "SCAR-TOOL-0016",
        "SCAR-PROC-0095",
        "SCAR-PROC-0124",
        "SCAR-PROC-0160",
        "SCAR-PROC-0161",
        "SCAR-PROC-0162",
        "SCAR-GIT-0020",
        "Target 20",
        "Target 42",
        "Target 45",
        "Target 50",
        "Target 60",
        "Target 75",
    ):
      self.assertIn(required_token, grok_agents)
    self.assertNotIn("<brain>", grok_agents)
    self.assertNotIn("SCAR-TOOL-0007", grok_agents)

    for rel in (
        ".grok-plugin/plugin.json",
        ".grok-plugin/marketplace.json",
        "adapters/grok/AGENTS.md",
        "adapters/grok/.mcp.json",
        "adapters/grok/hooks/hooks.json",
        "adapters/grok/agents/archaeology-worker.md",
        "adapters/grok/agents/tdd-worker.md",
        "adapters/grok/agents/adversarial-critic.md",
        "adapters/grok/agents/triage-worker.md",
    ):
      self.assertTrue(os.path.isfile(repo_path(rel)), f"Missing {rel}")


if __name__ == "__main__":
  unittest.main()

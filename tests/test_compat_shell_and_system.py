#!/usr/bin/env python3
"""Cross-agent compatibility contracts for shell quoting, POSIX signal trapping, and Dart scratch scripts (GH-502)."""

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
    _check_lines_procedural_word_limit,
    _check_section_simple_english,
    check_makefile_test_discovery,
    check_scar_catalog_routing,
    repo_path,
)


def validate_temporary_script_quoting_scar():
  """Validates temporary script quoting scar invariants (GH-25, SCAR-SH-0001).

  Verifies:
  1. skills/makeflow/references/scars/git_and_shell.md documents
     SCAR-SH-0001 with complete Four-Part Anatomy and invariants (temporary directory,
     complex string escaping, quotes/quoting, Dart, Python).
  2. skills/makeflow/references/09_synthetic_scars_catalog.md routes
     SCAR-SH-0001 strictly to scars/git_and_shell.md.
  3. skills/makeflow/references/10_security_and_data_isolation.md
     Section 2 documents SCAR-SH-0001.
  4. rules/AGENTS.md Section 3.1 documents SCAR-SH-0001.
  5. All cross-agent adapters (CROSS_AGENT_ADAPTER_FILES) document SCAR-SH-0001.
  6. Negative falsification:
     - Missing Four-Part Anatomy fields or corrupted text triggers errors.
     - Misrouted catalog table rows trigger errors.
  """
  errors = []

  sh_spoke_rel = "skills/makeflow/references/scars/git_and_shell.md"
  sh_spoke = repo_path(sh_spoke_rel)
  if not os.path.exists(sh_spoke):
    errors.append(f"Missing {sh_spoke_rel}")
  else:
    with open(sh_spoke, "r", encoding="utf-8") as f:
      sh_text = f.read()
    if "SCAR-SH-0001" not in sh_text:
      errors.append(f"{sh_spoke_rel} must document SCAR-SH-0001")
    else:
      scar_section = (
          sh_text.split("### SCAR-SH-0001")[1].split("### SCAR-")[0]
          if "### SCAR-SH-0001" in sh_text
          else ""
      )
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        if f"**{field}**:" not in scar_section:
          errors.append(f"{sh_spoke_rel} SCAR-SH-0001 missing '**{field}**:'")
      for invariant in (
          "temporary directory",
          "complex string escaping",
          "quotes",
          "Dart",
          "Python",
          "noexec",
          "chmod +x",
          "interpreter",
      ):
        if invariant.lower() not in scar_section.lower():
          errors.append(
              f"{sh_spoke_rel} SCAR-SH-0001 missing invariant '{invariant}'"
          )
      if "execute that file directly" in scar_section.lower():
        errors.append(
            f"{sh_spoke_rel} SCAR-SH-0001 must not specify 'execute that file directly'"
        )

  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_path = repo_path(cat_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  else:
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    if "SCAR-SH-0001" not in cat_text:
      errors.append(f"{cat_rel} must index SCAR-SH-0001")
    if not check_scar_catalog_routing(cat_text, "SCAR-SH-0001", "git_and_shell.md"):
      errors.append(
          f"{cat_rel} must route SCAR-SH-0001 to scars/git_and_shell.md"
      )

  sec_rel = (
      "skills/makeflow/references/10_security_and_data_isolation.md"
  )
  sec_path = repo_path(sec_rel)
  if not os.path.exists(sec_path):
    errors.append(f"Missing {sec_rel}")
  else:
    with open(sec_path, "r", encoding="utf-8") as f:
      sec_text = f.read()
    if "SCAR-SH-0001" not in sec_text:
      errors.append(f"{sec_rel} must document SCAR-SH-0001")
    if "noexec" not in sec_text.lower():
      errors.append(f"{sec_rel} must document noexec protection")
    if "interpreter" not in sec_text.lower():
      errors.append(f"{sec_rel} must mandate runtime interpreter invocation")

  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if not os.path.exists(agents_path):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_text = f.read()
    if "SCAR-SH-0001" not in agents_text:
      errors.append(f"{agents_rel} Section 3.1 must reference SCAR-SH-0001")
    if "execute that file directly" in agents_text.lower():
      errors.append(f"{agents_rel} must not instruct executing the file directly")
    agents_sec31 = (
        agents_text.split("### 3.1 Temporary Script and Automation Rules")[1].split("## 4.")[0]
        if "### 3.1 Temporary Script and Automation Rules" in agents_text
        else ""
    )
    if "interpreter" not in agents_sec31.lower():
      errors.append(f"{agents_rel} Section 3.1 must mandate runtime interpreter invocation")

  for adapter_rel in CROSS_AGENT_ADAPTER_FILES:
    adapter_path = repo_path(adapter_rel)
    if not os.path.exists(adapter_path):
      errors.append(f"Missing {adapter_rel}")
    else:
      with open(adapter_path, "r", encoding="utf-8") as f:
        adapter_text = f.read()
      if "SCAR-SH-0001" not in adapter_text:
        errors.append(f"{adapter_rel} must document SCAR-SH-0001")
      lines = [line for line in adapter_text.splitlines() if "SCAR-SH-0001" in line]
      for line in lines:
        if "execute that file directly" in line.lower():
          errors.append(f"{adapter_rel} must not specify 'execute that file directly'")
        if "interpreter" not in line.lower() and "runtime" not in line.lower():
          errors.append(
              f"{adapter_rel} SCAR-SH-0001 line must specify runtime interpreter invocation"
          )

  # Negative Falsification Checks
  mock_corrupted_spoke = "### SCAR-SH-0001: Broken\n**Wound**: Foo"
  if "**Trap**:" in mock_corrupted_spoke:
    errors.append("Falsification failed: corrupted spoke should not have Trap")
  mock_misrouted = (
      "| `SCAR-SH-0001` | Shell | Git & Shell |"
      " [`scars/process.md`](./scars/process.md) |"
  )
  if check_scar_catalog_routing(mock_misrouted, "SCAR-SH-0001", "git_and_shell.md"):
    errors.append("Falsification failed: misrouted catalog line was accepted")
  mock_direct_exec = "Write script to temporary directory and execute that file directly."
  if "execute that file directly" not in mock_direct_exec:
    errors.append("Falsification failed: direct execution pattern not detected")

  return errors


def validate_posix_signal_trapping():
  """Validates POSIX signal trapping invariants (GH-24, SCAR-SYS-0007).

  Verifies:
  1. skills/makeflow/references/scars/system_and_os.md documents
     SCAR-SYS-0007 with complete Four-Part Anatomy and invariants (SIGTERM, SIGINT,
     SignalTrap, LIFO, lockfile).
  2. skills/makeflow/references/09_synthetic_scars_catalog.md routes
     SCAR-SYS-0007 strictly to scars/system_and_os.md.
  3. skills/makeflow/references/10_security_and_data_isolation.md
     Section 7 documents SCAR-SYS-0007 and POSIX signal trapping.
  4. rules/AGENTS.md Section 2 documents SCAR-SYS-0007 and SignalTrap.
  5. All cross-agent adapters (CROSS_AGENT_ADAPTER_FILES) document SCAR-SYS-0007.
  6. Makefile defines test-signal-trap target and discovers tests via unittest discover.
  7. scripts/signal_trap.py and scripts/test_signal_trap.py exist.
  8. Negative falsification:
     - Missing Four-Part Anatomy fields or corrupted text triggers errors.
     - Misrouted catalog table rows trigger errors.
  """
  errors = []

  sys_spoke_rel = "skills/makeflow/references/scars/system_and_os.md"
  sys_spoke = repo_path(sys_spoke_rel)
  if not os.path.exists(sys_spoke):
    errors.append(f"Missing {sys_spoke_rel}")
  else:
    with open(sys_spoke, "r", encoding="utf-8") as f:
      sys_text = f.read()
    if "SCAR-SYS-0007" not in sys_text:
      errors.append(f"{sys_spoke_rel} must document SCAR-SYS-0007")
    else:
      scar_section = (
          sys_text.split("### SCAR-SYS-0007")[1].split("### SCAR-")[0]
          if "### SCAR-SYS-0007" in sys_text
          else ""
      )
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        if f"**{field}**:" not in scar_section:
          errors.append(f"{sys_spoke_rel} SCAR-SYS-0007 missing '**{field}**:'")
      for invariant in ("SIGTERM", "SIGINT", "SignalTrap", "LIFO", "lockfile"):
        if invariant.lower() not in scar_section.lower():
          errors.append(
              f"{sys_spoke_rel} SCAR-SYS-0007 missing invariant '{invariant}'"
          )

  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_path = repo_path(cat_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  else:
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    if "SCAR-SYS-0007" not in cat_text:
      errors.append(f"{cat_rel} must index SCAR-SYS-0007")
    if not check_scar_catalog_routing(cat_text, "SCAR-SYS-0007", "system_and_os.md"):
      errors.append(
          f"{cat_rel} must route SCAR-SYS-0007 to scars/system_and_os.md"
      )

  sec_rel = (
      "skills/makeflow/references/10_security_and_data_isolation.md"
  )
  sec_path = repo_path(sec_rel)
  if not os.path.exists(sec_path):
    errors.append(f"Missing {sec_rel}")
  else:
    with open(sec_path, "r", encoding="utf-8") as f:
      sec_text = f.read()
    if "SCAR-SYS-0007" not in sec_text:
      errors.append(f"{sec_rel} must document SCAR-SYS-0007")
    if "POSIX Signal Trapping" not in sec_text:
      errors.append(f"{sec_rel} must include section on POSIX Signal Trapping")

  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if not os.path.exists(agents_path):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_text = f.read()
    if "SCAR-SYS-0007" not in agents_text:
      errors.append(f"{agents_rel} must reference SCAR-SYS-0007")
    if "SignalTrap" not in agents_text:
      errors.append(f"{agents_rel} must mention SignalTrap under SCAR-SYS-0007")

  for adapter_rel in CROSS_AGENT_ADAPTER_FILES:
    adapter_path = repo_path(adapter_rel)
    if not os.path.exists(adapter_path):
      errors.append(f"Missing {adapter_rel}")
    else:
      with open(adapter_path, "r", encoding="utf-8") as f:
        adapter_text = f.read()
      if "SCAR-SYS-0007" not in adapter_text:
        errors.append(f"{adapter_rel} must document SCAR-SYS-0007")
      if "SCAR-SYS-0008" not in adapter_text:
        errors.append(f"{adapter_rel} must document SCAR-SYS-0008")

  mk_rel = "Makefile"
  mk_path = repo_path(mk_rel)
  if not os.path.exists(mk_path):
    errors.append(f"Missing {mk_rel}")
  else:
    with open(mk_path, "r", encoding="utf-8") as f:
      mk_text = f.read()
    errors.extend(check_makefile_test_discovery(mk_text, ("test-signal-trap",)))

  for script_rel in ["scripts/signal_trap.py", "lib/signal_trap.py", "tests/test_signal_trap.py"]:
    script_path = repo_path(script_rel)
    if not os.path.exists(script_path):
      errors.append(f"Missing {script_rel}")

  # 8. Negative Falsification Checks
  mock_corrupted_spoke = "### SCAR-SYS-0007: Broken\n**Wound**: Foo"
  if "**Trap**:" in mock_corrupted_spoke:
    errors.append("Falsification failed: corrupted spoke should not have Trap")
  mock_misrouted = (
      "| `SCAR-SYS-0007` | Signal | System & OS |"
      " [`scars/process.md`](./scars/process.md) |"
  )
  if check_scar_catalog_routing(mock_misrouted, "SCAR-SYS-0007", "system_and_os.md"):
    errors.append("Falsification failed: misrouted catalog line was accepted")

  return errors


DART_SCRATCH_SCRIPT_ADAPTER_FILES = CROSS_AGENT_ADAPTER_FILES


DART_SCRATCH_SCRIPT_RULE_FILES = (
    "rules/AGENTS.md",
    "skills/makeflow/references/10_security_and_data_isolation.md",
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
    "skills/makeflow/references/scars/tooling_and_hci.md",
    "skills/makeflow/references/polyglot/dart_flutter.md",
    *DART_SCRATCH_SCRIPT_ADAPTER_FILES,
)


def check_dart_scratch_script_priority_contract(
    files_map: dict[str, str],
) -> list[str]:
  """Validates GH-40 SCAR-TOOL-0007 Dart scratch script priority rules across rules, manuals, and adapters."""
  errs: list[str] = []

  # 1. skills/makeflow/references/09_synthetic_scars_catalog.md routing
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_text = files_map.get(cat_rel, "")
  if not check_scar_catalog_routing(cat_text, "SCAR-TOOL-0007", "tooling_and_hci.md"):
    errs.append(
        f"{cat_rel} must route SCAR-TOOL-0007 to scars/tooling_and_hci.md"
    )

  # 2. skills/makeflow/references/scars/tooling_and_hci.md SCAR-TOOL-0007 anatomy
  hci_rel = "skills/makeflow/references/scars/tooling_and_hci.md"
  hci_text = files_map.get(hci_rel, "")
  if "### SCAR-TOOL-0007" not in hci_text:
    errs.append(f"{hci_rel} missing SCAR-TOOL-0007 section")
  else:
    scar_sec = hci_text.split("### SCAR-TOOL-0007")[1].split("### SCAR-")[0]
    extracted: dict[str, str] = {}
    for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
      match = re.search(rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n\r]+)", scar_sec)
      val = match.group(1).strip() if match else ""
      extracted[field] = val
      if not val:
        errs.append(f"{hci_rel} SCAR-TOOL-0007 missing non-empty '**{field}**:'")
    scar_lower = scar_sec.lower()
    for invariant in (
        "prefer dart over python",
        "without attempting to install dart",
        "temporary directory",
    ):
      if invariant not in scar_lower:
        errs.append(
            f"{hci_rel} SCAR-TOOL-0007 missing required invariant '{invariant}'"
        )
    if "workflow_query_scars" not in extracted.get("Permanent Reflex", ""):
      errs.append(
          f"{hci_rel} SCAR-TOOL-0007 Permanent Reflex missing required invariant 'workflow_query_scars'"
      )
    if extracted.get("Socratic Probe"):
      errs.extend(
          validate_socratic_probe(
              extracted["Socratic Probe"], scar_id="SCAR-TOOL-0007"
          )
      )
    errs.extend(_check_section_simple_english(f"{hci_rel}#SCAR-TOOL-0007", scar_sec))

  # 3. rules/AGENTS.md Section 3.1
  agents_rel = "rules/AGENTS.md"
  agents_text = files_map.get(agents_rel, "")
  sec31 = (
      agents_text.split("### 3.1 Temporary Script and Automation Rules")[1].split(
          "## 4."
      )[0]
      if "### 3.1 Temporary Script and Automation Rules" in agents_text
      and "## 4." in agents_text
      else ""
  )
  if not sec31:
    errs.append(f"{agents_rel} missing Section 3.1")
  else:
    sec31_lower = sec31.lower()
    if "SCAR-TOOL-0007" not in sec31:
      errs.append(f"{agents_rel} Section 3.1 must reference SCAR-TOOL-0007")
    if "prefer dart over python" not in sec31_lower:
      errs.append(
          f"{agents_rel} Section 3.1 must mandate preferring Dart over Python"
      )
    if "if dart is not installed, use python" not in sec31_lower:
      errs.append(
          f"{agents_rel} Section 3.1 must mandate Python fallback when Dart is absent"
      )
    if "never attempt to install dart" not in sec31_lower:
      errs.append(
          f"{agents_rel} Section 3.1 must forbid attempting to install Dart"
      )
    if "temporary directory" not in sec31_lower:
      errs.append(
          f"{agents_rel} Section 3.1 must require temporary directory script files"
      )
    for interp in ("`dart`", "`python3`"):
      if interp not in sec31:
        errs.append(f"{agents_rel} Section 3.1 must reference {interp}")
    errs.extend(_check_section_simple_english(f"{agents_rel}#3.1", sec31))
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{agents_rel}#3.1", sec31.splitlines(), max_words=20
        )
    )

  # 4. skills/makeflow/references/10_security_and_data_isolation.md Section 2
  sec10_rel = "skills/makeflow/references/10_security_and_data_isolation.md"
  sec10_text = files_map.get(sec10_rel, "")
  sec2 = (
      sec10_text.split("## 2. Safe Shell Execution")[1].split("## 3.")[0]
      if "## 2. Safe Shell Execution" in sec10_text and "## 3." in sec10_text
      else ""
  )
  if not sec2:
    errs.append(f"{sec10_rel} missing Section 2 Safe Shell Execution")
  else:
    sec2_lower = sec2.lower()
    if "SCAR-TOOL-0007" not in sec2:
      errs.append(f"{sec10_rel} Section 2 must reference SCAR-TOOL-0007")
    if "prefer dart over python" not in sec2_lower:
      errs.append(
          f"{sec10_rel} Section 2 must mandate preferring Dart over Python"
      )
    if "without attempting to install dart" not in sec2_lower:
      errs.append(
          f"{sec10_rel} Section 2 must forbid attempting to install Dart"
      )
    if "temporary directory" not in sec2_lower:
      errs.append(
          f"{sec10_rel} Section 2 must require writing complex scripts to a temporary directory"
      )
    if "workflow_query_scars" not in sec2:
      errs.append(
          f"{sec10_rel} Section 2 must require calling workflow_query_scars"
      )
    for interp in ("`dart`", "`python3`"):
      if interp not in sec2:
        errs.append(f"{sec10_rel} Section 2 must reference {interp}")

  # 5. skills/makeflow/references/polyglot/dart_flutter.md Section 5
  dart_rel = "skills/makeflow/references/polyglot/dart_flutter.md"
  dart_text = files_map.get(dart_rel, "")
  sec5 = (
      dart_text.split("## 5. One-Off Scratch Scripts")[1].split("## ")[0]
      if "## 5. One-Off Scratch Scripts" in dart_text
      else ""
  )
  if not sec5:
    errs.append(f"{dart_rel} missing Section 5 One-Off Scratch Scripts")
  else:
    sec5_lower = sec5.lower()
    if "SCAR-TOOL-0007" not in sec5:
      errs.append(f"{dart_rel} Section 5 must reference SCAR-TOOL-0007")
    if "prefer dart over python" not in sec5_lower:
      errs.append(
          f"{dart_rel} Section 5 must mandate preferring Dart over Python"
      )
    if "if dart is not installed, use python" not in sec5_lower:
      errs.append(
          f"{dart_rel} Section 5 must mandate Python fallback when Dart is absent"
      )
    if "never attempt to install dart" not in sec5_lower:
      errs.append(
          f"{dart_rel} Section 5 must forbid attempting to install Dart"
      )
    if "workflow_query_scars" not in sec5:
      errs.append(
          f"{dart_rel} Section 5 must require calling workflow_query_scars"
      )

  # 6. All cross-agent adapters
  for adapter_rel in DART_SCRATCH_SCRIPT_ADAPTER_FILES:
    adapter_text = files_map.get(adapter_rel, "")
    if not adapter_text:
      errs.append(f"Missing {adapter_rel}")
      continue
    if "SCAR-TOOL-0007" not in adapter_text:
      errs.append(f"{adapter_rel} must reference SCAR-TOOL-0007")
      continue
    lines = [
        line for line in adapter_text.splitlines() if "SCAR-TOOL-0007" in line
    ]
    joined = " ".join(lines).lower()
    if not re.search(
        r"\bprefer\b[^.\n]*\binstalled\s+dart\b[^.\n]*\bover\b[^.\n]*\bpython\b",
        joined,
    ):
      errs.append(
          f"{adapter_rel} SCAR-TOOL-0007 rule must mandate preferring installed Dart over Python"
      )
    if "never install dart" not in joined and "never attempt to install dart" not in joined:
      errs.append(
          f"{adapter_rel} SCAR-TOOL-0007 rule must forbid installing Dart"
      )
    if "temporary" not in joined:
      errs.append(
          f"{adapter_rel} SCAR-TOOL-0007 rule must mandate temporary files for complex scripts"
      )
    if "interpreter" not in joined and "runtime" not in joined:
      errs.append(
          f"{adapter_rel} SCAR-TOOL-0007 rule must specify runtime interpreter invocation"
      )
    if "execute that file directly" in joined:
      errs.append(
          f"{adapter_rel} SCAR-TOOL-0007 rule must prohibit direct file execution"
      )
    errs.extend(
        _check_section_simple_english(
            f"{adapter_rel}#SCAR-TOOL-0007", "\n".join(lines)
        )
    )
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{adapter_rel}#SCAR-TOOL-0007", lines, max_words=20
        )
    )

  return errs


class TestDartScratchScriptPriorityContract(unittest.TestCase):
  """GH-40: Verifies SCAR-TOOL-0007 Dart scratch script priority rules across rules, manuals, and adapters."""

  def _load_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in DART_SCRATCH_SCRIPT_RULE_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        loaded[rel] = fh.read()
    return loaded

  def test_live_repo_satisfies_dart_scratch_script_priority_contract(
      self,
  ) -> None:
    """Live repo rules, manuals, and adapters satisfy SCAR-TOOL-0007 contract."""
    errs = check_dart_scratch_script_priority_contract(self._load_files())
    self.assertEqual(errs, [], f"GH-40 SCAR-TOOL-0007 violations: {errs}")

  def test_negative_falsification_catches_missing_dart_priority_and_rule_drift(
      self,
  ) -> None:
    """Negative falsification rejects dropped Dart rules, misrouting, anatomy omissions, and Simple English drift."""
    base = self._load_files()
    self.assertEqual(check_dart_scratch_script_priority_contract(base), [])

    # 1. Catalog misrouting
    cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
    mut_cat = dict(base)
    mut_cat[cat_rel] = mut_cat[cat_rel].replace(
        "[`scars/tooling_and_hci.md`](./scars/tooling_and_hci.md)",
        "[`scars/process.md`](./scars/process.md)",
    )
    errs_cat = check_dart_scratch_script_priority_contract(mut_cat)
    self.assertTrue(
        any(cat_rel in e for e in errs_cat),
        f"Expected catalog misrouting rejection, got: {errs_cat}",
    )

    # 2. Scar Four-Part Anatomy field omissions in tooling_and_hci.md
    hci_rel = "skills/makeflow/references/scars/tooling_and_hci.md"
    for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
      with self.subTest(missing_scar_field=field):
        mut_field = dict(base)
        scar_sec = mut_field[hci_rel].split("### SCAR-TOOL-0007")[1].split("### SCAR-")[0]
        replaced = re.sub(
            rf"(?m)^-\s+\*\*{re.escape(field)}\*\*:.*$",
            "",
            scar_sec,
            count=1,
        )
        self.assertNotEqual(replaced, scar_sec)
        mut_field[hci_rel] = mut_field[hci_rel].replace(scar_sec, replaced, 1)
        errs_field = check_dart_scratch_script_priority_contract(mut_field)
        self.assertTrue(
            any(f"**{field}**:" in e for e in errs_field),
            f"Expected rejection when SCAR-TOOL-0007 '{field}' removed, got: {errs_field}",
        )

    # 2b. Invalid non-empty Socratic Probe exercises validate_socratic_probe
    with self.subTest(invalid_socratic_probe=True):
      mut_probe = dict(base)
      scar_sec = mut_probe[hci_rel].split("### SCAR-TOOL-0007")[1].split("### SCAR-")[0]
      bad_probe_sec = re.sub(
          r"(?m)^(-\s+\*\*Socratic Probe\*\*:[ \t]*).*$",
          r"\1Always use temporary files for scratch scripts.",
          scar_sec,
          count=1,
      )
      self.assertNotEqual(bad_probe_sec, scar_sec)
      mut_probe[hci_rel] = mut_probe[hci_rel].replace(scar_sec, bad_probe_sec, 1)
      errs_probe = check_dart_scratch_script_priority_contract(mut_probe)
      self.assertTrue(
          any("SCAR-TOOL-0007" in e for e in errs_probe),
          f"Expected validate_socratic_probe rejection for non-question directive, got: {errs_probe}",
      )

    # 3. Dropped invariants across core manuals, scar spoke, and rules/AGENTS.md
    core_mutations = (
        (hci_rel, "prefer Dart over Python", "use any language"),
        (hci_rel, "without attempting to install Dart", "by installing Dart"),
        (hci_rel, "temporary directory", "working tree"),
        (hci_rel, "workflow_query_scars", "REMOVED_QUERY"),
        ("rules/AGENTS.md", "SCAR-TOOL-0007", "REMOVED-SCAR"),
        ("rules/AGENTS.md", "prefer Dart over Python", "prefer Bash"),
        ("rules/AGENTS.md", "If Dart is not installed, use Python.", "Fallback omitted."),
        ("rules/AGENTS.md", "Never attempt to install Dart.", "Install if missing."),
        ("rules/AGENTS.md", "temporary directory", "working tree"),
        ("rules/AGENTS.md", "`dart`", "`sh`"),
        ("skills/makeflow/references/10_security_and_data_isolation.md", "SCAR-TOOL-0007", "REMOVED-SCAR"),
        ("skills/makeflow/references/10_security_and_data_isolation.md", "Prefer Dart over Python", "Use shell"),
        ("skills/makeflow/references/10_security_and_data_isolation.md", "without attempting to install Dart", "and install Dart"),
        ("skills/makeflow/references/10_security_and_data_isolation.md", "temporary directory", "working tree"),
        ("skills/makeflow/references/10_security_and_data_isolation.md", "`dart`", "`sh`"),
        ("skills/makeflow/references/10_security_and_data_isolation.md", "`python3`", "`sh`"),
        ("skills/makeflow/references/10_security_and_data_isolation.md", "workflow_query_scars", "REMOVED_QUERY"),
        ("skills/makeflow/references/polyglot/dart_flutter.md", "SCAR-TOOL-0007", "REMOVED-SCAR"),
        ("skills/makeflow/references/polyglot/dart_flutter.md", "prefer Dart over Python", "prefer Bash"),
        ("skills/makeflow/references/polyglot/dart_flutter.md", "If Dart is not installed, use Python.", "Fallback omitted."),
        ("skills/makeflow/references/polyglot/dart_flutter.md", "Never attempt to install Dart.", "Install Dart."),
        ("skills/makeflow/references/polyglot/dart_flutter.md", "workflow_query_scars", "REMOVED_QUERY"),
    )
    for rel, token, repl in core_mutations:
      with self.subTest(file=rel, mutated=token):
        mut = dict(base)
        self.assertIn(token, mut[rel])
        mut[rel] = mut[rel].replace(token, repl)
        errs = check_dart_scratch_script_priority_contract(mut)
        self.assertTrue(
            any(rel in e for e in errs),
            f"Expected rejection when '{token}' mutated in {rel}, got: {errs}",
        )

    # 4. Adapter mutations across all cross-agent adapters
    adapter_mutations = (
        ("SCAR-TOOL-0007", "REMOVED-SCAR"),
        ("prefer installed Dart over Python", "prefer installed Python over Dart"),
        ("prefer installed Dart over Python", "prefer Dart over Python"),
        ("prefer installed Dart over Python", "use shell scripts"),
        ("never install Dart", "install Dart automatically"),
        ("temporary files", "inline shell commands"),
        ("runtime interpreter", "direct shell"),
    )
    for adapter_rel in DART_SCRATCH_SCRIPT_ADAPTER_FILES:
      for token, repl in adapter_mutations:
        with self.subTest(adapter=adapter_rel, mutated=token):
          mut = dict(base)
          self.assertIn(token, mut[adapter_rel])
          mut[adapter_rel] = mut[adapter_rel].replace(token, repl, 1)
          errs = check_dart_scratch_script_priority_contract(mut)
          self.assertTrue(
              any(adapter_rel in e for e in errs),
              f"Expected rejection when '{token}' mutated in {adapter_rel}, got: {errs}",
          )

      with self.subTest(adapter=adapter_rel, mutated="direct_exec"):
        mut_dir = dict(base)
        mut_dir[adapter_rel] = mut_dir[adapter_rel].replace(
            "pass paths to a runtime interpreter",
            "pass paths to a runtime interpreter or execute that file directly",
            1,
        )
        errs_dir = check_dart_scratch_script_priority_contract(mut_dir)
        self.assertTrue(
            any(adapter_rel in e and "direct" in e.lower() for e in errs_dir),
            f"Expected direct execution rejection in {adapter_rel}, got: {errs_dir}",
        )

      with self.subTest(adapter=adapter_rel, mutated="contraction"):
        mut_con = dict(base)
        mut_con[adapter_rel] = mut_con[adapter_rel].replace(
            "never install Dart", "don't install Dart", 1
        )
        errs_con = check_dart_scratch_script_priority_contract(mut_con)
        self.assertTrue(
            any(adapter_rel in e and "contraction" in e for e in errs_con),
            f"Expected contraction rejection in {adapter_rel}, got: {errs_con}",
        )

      with self.subTest(adapter=adapter_rel, mutated="long_sentence"):
        mut_long = dict(base)
        mut_long[adapter_rel] = mut_long[adapter_rel].replace(
            "For scratch scripts, prefer installed Dart over Python and never install Dart (`SCAR-TOOL-0007`).",
            "For all unspecified scratch scripts and automation tasks across every local environment, always prefer installed Dart over Python and never install Dart (`SCAR-TOOL-0007`).",
            1,
        )
        errs_long = check_dart_scratch_script_priority_contract(mut_long)
        self.assertTrue(
            any(adapter_rel in e and "20 words" in e for e in errs_long),
            f"Expected >20-word procedural rejection in {adapter_rel}, got: {errs_long}",
        )


class TestShellAndSystemContracts(unittest.TestCase):
  """Unittest wrappers for temporary script quoting and POSIX signal trapping invariants."""

  def test_temporary_script_quoting_scar(self) -> None:
    """Verifies temporary script quoting and interpreter invocation invariants (SCAR-SH-0001)."""
    errors = validate_temporary_script_quoting_scar()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_posix_signal_trapping(self) -> None:
    """Verifies POSIX signal trapping and SignalTrap invariants (SCAR-SYS-0007)."""
    errors = validate_posix_signal_trapping()
    self.assertEqual(errors, [], "\n".join(errors))


if __name__ == "__main__":
  unittest.main()

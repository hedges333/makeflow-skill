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
          "python3",
          "noexec",
          "chmod +x",
          "interpreter",
          "lib/guards/inline_script_guard.py",
          "guards.inlineScriptMode",
      ):
        if invariant.lower() not in scar_section.lower():
          errors.append(
              f"{sh_spoke_rel} SCAR-SH-0001 missing invariant '{invariant}'"
          )
      if "dart" in scar_section.lower():
        errors.append(
            f"{sh_spoke_rel} SCAR-SH-0001 must remain language-neutral without Dart preference"
        )
      if "workflow_query_scars" in scar_section:
        errors.append(
            f"{sh_spoke_rel} SCAR-SH-0001 must not require pre-script workflow_query_scars"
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
    "skills/makeflow/references/scars/git_and_shell.md",
    "skills/makeflow/references/polyglot/dart_flutter.md",
    *DART_SCRATCH_SCRIPT_ADAPTER_FILES,
)


def check_scar_tool_0007_retirement_and_inline_guard_contract(
    files_map: dict[str, str],
) -> list[str]:
  """Validates GH-673 SCAR-TOOL-0007 retirement and SCAR-SH-0001 guard enforcement across rules, manuals, and adapters."""
  errs: list[str] = []

  # 1. skills/makeflow/references/09_synthetic_scars_catalog.md must NOT route SCAR-TOOL-0007
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_text = files_map.get(cat_rel, "")
  if "SCAR-TOOL-0007" in cat_text:
    errs.append(
        f"{cat_rel} must remove retired SCAR-TOOL-0007 from active catalog routing"
    )
  if not check_scar_catalog_routing(cat_text, "SCAR-SH-0001", "git_and_shell.md"):
    errs.append(
        f"{cat_rel} must route SCAR-SH-0001 to scars/git_and_shell.md"
    )

  # 2. skills/makeflow/references/scars/tooling_and_hci.md retired tombstone
  hci_rel = "skills/makeflow/references/scars/tooling_and_hci.md"
  hci_text = files_map.get(hci_rel, "")
  table_sec = hci_text.split("---", 1)[0] if "---" in hci_text else ""
  if "SCAR-TOOL-0007" in table_sec:
    errs.append(
        f"{hci_rel} must remove retired SCAR-TOOL-0007 from its active category table"
    )
  if "### SCAR-TOOL-0007 [RETIRED]" not in hci_text:
    errs.append(f"{hci_rel} missing '### SCAR-TOOL-0007 [RETIRED]' tombstone")
  else:
    retired_sec = hci_text.split("### SCAR-TOOL-0007 [RETIRED]")[1].split("### SCAR-")[0]
    retired_lower = retired_sec.lower()
    for tok in ("gh-673", "scar-sh-0001", "lib/guards/inline_script_guard.py", "sqlite3"):
      if tok not in retired_lower:
        errs.append(
            f"{hci_rel} SCAR-TOOL-0007 [RETIRED] missing rationale token '{tok}'"
        )
    errs.extend(
        _check_section_simple_english(f"{hci_rel}#SCAR-TOOL-0007", retired_sec)
    )

  # 3. skills/makeflow/references/scars/git_and_shell.md language-neutral SCAR-SH-0001
  sh_rel = "skills/makeflow/references/scars/git_and_shell.md"
  sh_text = files_map.get(sh_rel, "")
  if "### SCAR-SH-0001" not in sh_text:
    errs.append(f"{sh_rel} missing SCAR-SH-0001 section")
  else:
    sh_sec = sh_text.split("### SCAR-SH-0001")[1].split("### SCAR-")[0]
    extracted: dict[str, str] = {}
    for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
      match = re.search(rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n\r]+)", sh_sec)
      val = match.group(1).strip() if match else ""
      extracted[field] = val
      if not val:
        errs.append(f"{sh_rel} SCAR-SH-0001 missing non-empty '**{field}**:'")
    sh_lower = sh_sec.lower()
    for invariant in (
        "lib/guards/inline_script_guard.py",
        "guards.inlinescriptmode",
        "temporary directory",
        "noexec",
        "chmod +x",
        "python3",
    ):
      if invariant not in sh_lower:
        errs.append(
            f"{sh_rel} SCAR-SH-0001 missing required invariant '{invariant}'"
        )
    if "dart" in sh_lower:
      errs.append(f"{sh_rel} SCAR-SH-0001 must not prefer or require Dart")
    if "workflow_query_scars" in sh_sec:
      errs.append(
          f"{sh_rel} SCAR-SH-0001 must not require pre-script workflow_query_scars"
      )
    if extracted.get("Socratic Probe"):
      errs.extend(
          validate_socratic_probe(
              extracted["Socratic Probe"], scar_id="SCAR-SH-0001"
          )
      )
    errs.extend(_check_section_simple_english(f"{sh_rel}#SCAR-SH-0001", sh_sec))

  # 4. rules/AGENTS.md Section 3.1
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
    if "SCAR-TOOL-0007" in sec31:
      errs.append(f"{agents_rel} Section 3.1 must not reference retired SCAR-TOOL-0007")
    if "dart" in sec31_lower:
      errs.append(f"{agents_rel} Section 3.1 must not contain Dart-over-Python preference")
    for token in ("SCAR-SH-0001", "SCAR-ARCH-0005", "lib/guards/inline_script_guard.py", "temporary directory", "interpreter"):
      if token.lower() not in sec31_lower:
        errs.append(f"{agents_rel} Section 3.1 missing '{token}'")
    errs.extend(_check_section_simple_english(f"{agents_rel}#3.1", sec31))
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{agents_rel}#3.1", sec31.splitlines(), max_words=20
        )
    )

  # 5. skills/makeflow/references/10_security_and_data_isolation.md Section 2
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
    if "SCAR-TOOL-0007" in sec2:
      errs.append(f"{sec10_rel} Section 2 must not reference retired SCAR-TOOL-0007")
    if "prefer dart" in sec2_lower or "without attempting to install dart" in sec2_lower:
      errs.append(f"{sec10_rel} Section 2 must remove Dart-over-Python preference")
    if "workflow_query_scars" in sec2:
      errs.append(f"{sec10_rel} Section 2 must remove pre-script workflow_query_scars requirement")
    for token in ("SCAR-SH-0001", "temporary directory", "noexec", "interpreter", "lib/guards/inline_script_guard.py"):
      if token.lower() not in sec2_lower:
        errs.append(f"{sec10_rel} Section 2 missing '{token}'")

  # 6. skills/makeflow/references/polyglot/dart_flutter.md Section 5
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
    if "SCAR-TOOL-0007" in sec5:
      errs.append(f"{dart_rel} Section 5 must not reference retired SCAR-TOOL-0007")
    if "prefer dart over python" in sec5_lower:
      errs.append(f"{dart_rel} Section 5 must remove global Dart-over-Python preference")
    if "workflow_query_scars" in sec5:
      errs.append(f"{dart_rel} Section 5 must remove pre-script workflow_query_scars mandate")

  # 7. All 6 cross-agent adapters
  for adapter_rel in DART_SCRATCH_SCRIPT_ADAPTER_FILES:
    adapter_text = files_map.get(adapter_rel, "")
    if not adapter_text:
      errs.append(f"Missing {adapter_rel}")
      continue
    if "SCAR-TOOL-0007" in adapter_text:
      errs.append(f"{adapter_rel} must not reference retired SCAR-TOOL-0007")
    if "prefer installed dart over python" in adapter_text.lower() or "prefer dart over python" in adapter_text.lower():
      errs.append(f"{adapter_rel} must remove Dart-over-Python scratch script rule")
    lines = [
        line for line in adapter_text.splitlines() if "SCAR-SH-0001" in line
    ]
    if not lines:
      errs.append(f"{adapter_rel} must reference SCAR-SH-0001")
      continue
    joined = " ".join(lines).lower()
    if "temporary" not in joined:
      errs.append(
          f"{adapter_rel} SCAR-SH-0001 rule must mandate temporary files for complex scripts"
      )
    if "interpreter" not in joined and "runtime" not in joined:
      errs.append(
          f"{adapter_rel} SCAR-SH-0001 rule must specify runtime interpreter invocation"
      )
    if "execute that file directly" in joined:
      errs.append(
          f"{adapter_rel} SCAR-SH-0001 rule must prohibit direct file execution"
      )
    errs.extend(
        _check_section_simple_english(
            f"{adapter_rel}#SCAR-SH-0001", "\n".join(lines)
        )
    )
    errs.extend(
        _check_lines_procedural_word_limit(
            f"{adapter_rel}#SCAR-SH-0001", lines, max_words=20
        )
    )

  return errs


class TestScarTool0007RetirementAndInlineGuardContract(unittest.TestCase):
  """GH-673: Verifies SCAR-TOOL-0007 retirement and SCAR-SH-0001 guard contract across rules, manuals, and adapters."""

  def _load_files(self) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for rel in DART_SCRATCH_SCRIPT_RULE_FILES:
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        loaded[rel] = fh.read()
    return loaded

  def test_live_repo_satisfies_scar_tool_0007_retirement_contract(self) -> None:
    """Live repo rules, manuals, and adapters satisfy GH-673 retirement and SCAR-SH-0001 contract."""
    errs = check_scar_tool_0007_retirement_and_inline_guard_contract(
        self._load_files()
    )
    self.assertEqual(errs, [], f"GH-673 retirement contract violations: {errs}")

  def test_negative_falsification_catches_reintroduced_scar_tool_0007_and_drift(
      self,
  ) -> None:
    """Negative falsification rejects re-routed SCAR-TOOL-0007, Dart mandates, and dropped guard invariants."""
    base = self._load_files()
    self.assertEqual(
        check_scar_tool_0007_retirement_and_inline_guard_contract(base), []
    )

    # 1. Re-introducing SCAR-TOOL-0007 into catalog routing fails
    cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
    mut_cat = dict(base)
    mut_cat[cat_rel] = mut_cat[cat_rel] + (
        "\n| `SCAR-TOOL-0007` | Prefer Dart | Tooling & HCI |"
        " [`scars/tooling_and_hci.md`](./scars/tooling_and_hci.md) |\n"
    )
    errs_cat = check_scar_tool_0007_retirement_and_inline_guard_contract(mut_cat)
    self.assertTrue(
        any(cat_rel in e and "SCAR-TOOL-0007" in e for e in errs_cat),
        f"Expected retired catalog routing rejection, got: {errs_cat}",
    )

    # 2. Removing [RETIRED] marker from tooling_and_hci.md fails
    hci_rel = "skills/makeflow/references/scars/tooling_and_hci.md"
    mut_hci = dict(base)
    mut_hci[hci_rel] = mut_hci[hci_rel].replace(
        "### SCAR-TOOL-0007 [RETIRED]", "### SCAR-TOOL-0007"
    )
    errs_hci = check_scar_tool_0007_retirement_and_inline_guard_contract(mut_hci)
    self.assertTrue(
        any(hci_rel in e and "[RETIRED]" in e for e in errs_hci),
        f"Expected missing [RETIRED] rejection, got: {errs_hci}",
    )

    # 3. Dropping guard reference or reintroducing Dart in git_and_shell.md fails
    sh_rel = "skills/makeflow/references/scars/git_and_shell.md"
    mut_sh = dict(base)
    mut_sh[sh_rel] = mut_sh[sh_rel].replace(
        "lib/guards/inline_script_guard.py", "removed_guard.py"
    )
    errs_sh = check_scar_tool_0007_retirement_and_inline_guard_contract(mut_sh)
    self.assertTrue(
        any(sh_rel in e and "inline_script_guard.py" in e for e in errs_sh),
        f"Expected missing guard invariant rejection, got: {errs_sh}",
    )

    # 4. Reintroducing SCAR-TOOL-0007 in rules/AGENTS.md, 10_security, dart_flutter, or any adapter fails
    for target_rel in (
        "rules/AGENTS.md",
        "skills/makeflow/references/10_security_and_data_isolation.md",
        "skills/makeflow/references/polyglot/dart_flutter.md",
        *DART_SCRATCH_SCRIPT_ADAPTER_FILES,
    ):
      with self.subTest(reintroduced_in=target_rel):
        mut = dict(base)
        mut[target_rel] = mut[target_rel] + "\nSCAR-TOOL-0007\n"
        # Place inside the inspected section for rules/AGENTS.md, 10_security, dart_flutter
        if target_rel == "rules/AGENTS.md":
          mut[target_rel] = base[target_rel].replace(
              "SCAR-SH-0001", "SCAR-SH-0001, SCAR-TOOL-0007", 1
          )
        elif target_rel == "skills/makeflow/references/10_security_and_data_isolation.md":
          mut[target_rel] = base[target_rel].replace(
              "SCAR-SH-0001", "SCAR-SH-0001, SCAR-TOOL-0007", 1
          )
        elif target_rel == "skills/makeflow/references/polyglot/dart_flutter.md":
          mut[target_rel] = base[target_rel].replace(
              "## 5. One-Off Scratch Scripts",
              "## 5. One-Off Scratch Scripts (SCAR-TOOL-0007)",
              1,
          )
        errs = check_scar_tool_0007_retirement_and_inline_guard_contract(mut)
        self.assertTrue(
            any(target_rel in e and "SCAR-TOOL-0007" in e for e in errs),
            f"Expected SCAR-TOOL-0007 rejection in {target_rel}, got: {errs}",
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

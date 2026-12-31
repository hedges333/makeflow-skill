#!/usr/bin/env python3
"""Cross-agent compatibility contracts for SCAR-ARCH-0005 through SCAR-ARCH-0010 and three-layer Python layout (GH-502)."""

import ast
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
    _check_prose_punctuation,
    _extract_markdown_h2_section,
    check_makefile_test_discovery,
    check_scar_catalog_routing,
    repo_path,
)


def validate_basescript_pattern_scar():
  """Validates BaseScript pattern and SCAR-ARCH-0005 codification (GH-31).

  Verifies:
  1. skills/makeflow/references/scars/architecture.md documents
     SCAR-ARCH-0005 with complete Four-Part Anatomy and invariants (BaseScript,
     Template Method, execute, setup, run, cleanup, sys.exit).
  2. skills/makeflow/references/09_synthetic_scars_catalog.md routes
     SCAR-ARCH-0005 strictly to scars/architecture.md and indexes architecture.md spoke.
  3. skills/makeflow/references/14_design_patterns_and_architecture.md
     Section 4 documents SCAR-ARCH-0005 and BaseScript pattern with polyglot guide pointers.
  4. rules/AGENTS.md Section 3.1 documents SCAR-ARCH-0005 and BaseScript.
  5. All cross-agent adapters (CROSS_AGENT_ADAPTER_FILES) document SCAR-ARCH-0005.
  6. Makefile defines test-base-script target and discovers tests via unittest discover.
  7. lib/base_script.py and tests/test_base_script.py exist.
  8. Negative falsification:
     - Missing Four-Part Anatomy fields or corrupted text triggers errors.
     - Misrouted catalog table rows trigger errors.
  """
  errors = []

  arch_spoke_rel = "skills/makeflow/references/scars/architecture.md"
  arch_spoke = repo_path(arch_spoke_rel)
  if not os.path.exists(arch_spoke):
    errors.append(f"Missing {arch_spoke_rel}")
  else:
    with open(arch_spoke, "r", encoding="utf-8") as f:
      arch_text = f.read()
    if "SCAR-ARCH-0005" not in arch_text:
      errors.append(f"{arch_spoke_rel} must document SCAR-ARCH-0005")
    else:
      scar_section = (
          arch_text.split("### SCAR-ARCH-0005")[1].split("### SCAR-")[0]
          if "### SCAR-ARCH-0005" in arch_text
          else ""
      )
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        if f"**{field}**:" not in scar_section:
          errors.append(f"{arch_spoke_rel} SCAR-ARCH-0005 missing '**{field}**:'")
      for invariant in (
          "basescript",
          "template method",
          "execute",
          "setup",
          "run",
          "cleanup",
          "sys.exit",
      ):
        if invariant.lower() not in scar_section.lower():
          errors.append(
              f"{arch_spoke_rel} SCAR-ARCH-0005 missing invariant '{invariant}'"
          )

  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_path = repo_path(cat_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  else:
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    if "SCAR-ARCH-0005" not in cat_text:
      errors.append(f"{cat_rel} must index SCAR-ARCH-0005")
    if "architecture.md" not in cat_text:
      errors.append(f"{cat_rel} must list architecture.md in Hub-and-Spoke index")
    if not check_scar_catalog_routing(cat_text, "SCAR-ARCH-0005", "architecture.md"):
      errors.append(
          f"{cat_rel} must route SCAR-ARCH-0005 to scars/architecture.md"
      )

  pat_rel = "skills/makeflow/references/14_design_patterns_and_architecture.md"
  pat_path = repo_path(pat_rel)
  if not os.path.exists(pat_path):
    errors.append(f"Missing {pat_rel}")
  else:
    with open(pat_path, "r", encoding="utf-8") as f:
      pat_text = f.read()
    if "SCAR-ARCH-0005" not in pat_text:
      errors.append(f"{pat_rel} must document SCAR-ARCH-0005")
    if "BaseScript" not in pat_text:
      errors.append(f"{pat_rel} must document BaseScript pattern")
    if "Template Method" not in pat_text:
      errors.append(f"{pat_rel} must document Template Method lifecycle")

  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if not os.path.exists(agents_path):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_text = f.read()
    if "SCAR-ARCH-0005" not in agents_text:
      errors.append(f"{agents_rel} Section 3.1 must reference SCAR-ARCH-0005")
    if "BaseScript" not in agents_text:
      errors.append(f"{agents_rel} Section 3.1 must mention BaseScript")

  for adapter_rel in CROSS_AGENT_ADAPTER_FILES:
    adapter_path = repo_path(adapter_rel)
    if not os.path.exists(adapter_path):
      errors.append(f"Missing {adapter_rel}")
    else:
      with open(adapter_path, "r", encoding="utf-8") as f:
        adapter_text = f.read()
      if "SCAR-ARCH-0005" not in adapter_text:
        errors.append(f"{adapter_rel} must document SCAR-ARCH-0005")

  mk_rel = "Makefile"
  mk_path = repo_path(mk_rel)
  if not os.path.exists(mk_path):
    errors.append(f"Missing {mk_rel}")
  else:
    with open(mk_path, "r", encoding="utf-8") as f:
      mk_text = f.read()
    errors.extend(check_makefile_test_discovery(mk_text, ("test-base-script",)))

  for script_rel in ["lib/base_script.py", "tests/test_base_script.py"]:
    script_path = repo_path(script_rel)
    if not os.path.exists(script_path):
      errors.append(f"Missing {script_rel}")

  # Negative Falsification Checks
  mock_corrupted_spoke = "### SCAR-ARCH-0005: Broken\n**Wound**: Foo"
  if "**Trap**:" in mock_corrupted_spoke:
    errors.append("Falsification failed: corrupted spoke should not have Trap")
  mock_misrouted = (
      "| `SCAR-ARCH-0005` | Architecture | BaseScript |"
      " [`scars/process.md`](./scars/process.md) |"
  )
  if check_scar_catalog_routing(mock_misrouted, "SCAR-ARCH-0005", "architecture.md"):
    errors.append("Falsification failed: misrouted catalog line was accepted")

  return errors


def validate_three_layer_python_architecture():
  """Validates three-layer Python module architecture (GH-169, SCAR-ARCH-0005)."""
  import ast

  errors = []
  lib_dir = repo_path("lib")
  scripts_dir = repo_path("scripts")
  tests_dir = repo_path("tests")

  if not os.path.isdir(lib_dir) or not os.path.isfile(os.path.join(lib_dir, "__init__.py")):
    errors.append("Missing lib/__init__.py shared library package")
  else:
    from lib.python_files import collect_python_files

    for fpath in collect_python_files(lib_dir, base_dir=REPO_ROOT):
      rel = os.path.relpath(fpath, REPO_ROOT).replace(os.sep, "/")
      with open(fpath, "r", encoding="utf-8") as f:
        first_line = f.readline()
      if first_line.startswith("#!"):
        errors.append(f"{rel} must not have an executable shebang header")

  if not os.path.isdir(scripts_dir):
    errors.append("Missing scripts/ directory")
  else:
    script_py = sorted(f for f in os.listdir(scripts_dir) if f.endswith(".py"))
    script_modules = {os.path.splitext(f)[0] for f in script_py}
    for fname in script_py:
      if fname.startswith("test_"):
        errors.append(f"scripts/{fname} must not start with 'test_' in scripts/")
      if fname in ("base_script.py", "safe_copy.py", "test_scar_candidate.py"):
        errors.append(f"scripts/{fname} must not remain in scripts/")
      fpath = os.path.join(scripts_dir, fname)
      with open(fpath, "r", encoding="utf-8") as f:
        source = f.read()
      if not source.startswith("#!/usr/bin/env python3"):
        errors.append(f"scripts/{fname} must start with #!/usr/bin/env python3")
      if 'if __name__ == "__main__":' not in source:
        errors.append(f"scripts/{fname} must have an if __name__ == '__main__': entrypoint")
      tree = ast.parse(source, filename=fpath)
      for node in ast.walk(tree):
        if isinstance(node, ast.Import):
          for alias in node.names:
            top = alias.name.split(".")[0]
            if top in script_modules or top == "scripts":
              errors.append(f"scripts/{fname} must not import peer script '{alias.name}'")
        elif isinstance(node, ast.ImportFrom):
          mod = node.module or ""
          top = mod.split(".")[0] if mod else ""
          if top in script_modules or top == "scripts":
            errors.append(f"scripts/{fname} must not import from peer script '{mod}'")

  for scar_cli in (
      "sync_synthetic_scars.py",
      "maintain_scars.py",
  ):
    if not os.path.isfile(os.path.join(scripts_dir, scar_cli)):
      errors.append(f"Missing scripts/{scar_cli}")
  for removed_cli in (
      "import_synthetic_scars.py",
      "write_scar_probes.py",
      "validate_scar_candidate.py",
      "enrich_scars_index.py",
  ):
    if os.path.exists(os.path.join(scripts_dir, removed_cli)):
      errors.append(f"Removed scripts/{removed_cli} must not exist")

  if not os.path.isdir(tests_dir):
    errors.append("Missing tests/ directory")
  else:
    test_py = [f for f in os.listdir(tests_dir) if f.startswith("test_") and f.endswith(".py")]
    if len(test_py) < 18:
      errors.append(f"Expected 18 test_*.py suites in tests/, found {len(test_py)}")

  for removed_agent in (
      "agents/synthetic-scar-importer.md",
      "agents/socratic-probe-writer.md",
  ):
    if os.path.exists(repo_path(removed_agent)):
      errors.append(f"Removed {removed_agent} must not exist")

  ci_rel = ".github/workflows/ci.yml"
  ci_path = repo_path(ci_rel)
  if not os.path.isfile(ci_path):
    errors.append(f"Missing {ci_rel}")
  else:
    with open(ci_path, "r", encoding="utf-8") as f:
      ci_text = f.read()
    if "scripts/test_" in ci_text:
      errors.append(f"{ci_rel} must not reference relocated scripts/test_*.py paths")
    if 'make test-static PYTHON="$PWD/.venv/bin/python"' not in ci_text:
      errors.append(
          f'{ci_rel} must invoke make test-static PYTHON="$PWD/.venv/bin/python" in static-and-validate'
      )
    if 'make test-shard PYTHON="$PWD/.venv/bin/python"' not in ci_text:
      errors.append(
          f'{ci_rel} must invoke make test-shard PYTHON="$PWD/.venv/bin/python" in test-shard matrix'
      )
    for required_job in ("static-and-validate:", "test-shard:", "validate:"):
      if required_job not in ci_text:
        errors.append(f"{ci_rel} must define {required_job} job")
    for covered_suite in (
        "tests/test_cross_agent_compatibility.py",
        "tests/test_compat_cwd.py",
        "tests/test_mcp_server.py",
        "tests/test_hooks.py",
    ):
      if not os.path.isfile(repo_path(covered_suite)):
        errors.append(f"Missing {covered_suite} for make test discovery")
      if covered_suite in ci_text:
        errors.append(
            f"{ci_rel} must not duplicate standalone pre-step for {covered_suite}"
        )

  mk_rel = "Makefile"
  mk_path = repo_path(mk_rel)
  if os.path.isfile(mk_path):
    with open(mk_path, "r", encoding="utf-8") as f:
      mk_text = f.read()
    errors.extend(
        check_makefile_test_discovery(mk_text, ("test-interpreter-invocation",))
    )

  return errors


SCAR_ARCH_08_ADAPTER_FILES = CROSS_AGENT_ADAPTER_FILES


SCAR_ARCH_08_TARGET_FILES = (
    "skills/makeflow/references/scars/architecture.md",
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
    "agents/archaeology-worker.md",
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/11_polyglot_monorepos.md",
    "rules/AGENTS.md",
    "agents/tdd-worker.md",
    "skills/makeflow/references/03_tdd_and_code_quality.md",
    "agents/adversarial-critic.md",
    "skills/makeflow/references/04_critic_protocol.md",
) + SCAR_ARCH_08_ADAPTER_FILES


def check_scar_arch_08_layer_separation(
    files_map: dict[str, str],
) -> list[str]:
  """Validates SCAR-ARCH-0008 and shift-left structural review invariants across Target 15/20/30/40 (GH-175)."""
  errs = []
  for rel in SCAR_ARCH_08_TARGET_FILES:
    if rel not in files_map:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # a. skills/makeflow/references/scars/architecture.md
  arch_rel = "skills/makeflow/references/scars/architecture.md"
  arch_text = files_map[arch_rel]
  table_match = re.search(
      r"## Scars in this Category.*?(?=\n###|\Z)", arch_text, re.DOTALL
  )
  table_sec = table_match.group(0) if table_match else ""
  if (
      "SCAR-ARCH-0008" not in table_sec
      or "Polyglot Layer Separation and Structural Debt Triage" not in table_sec
  ):
    errs.append(
        f"{arch_rel} category table must list SCAR-ARCH-0008 (Polyglot Layer Separation and Structural Debt Triage)"
    )

  m07 = re.search(r"(?m)^###\s+SCAR-ARCH-0007\b", arch_text)
  m08 = re.search(
      r"(?m)^###\s+SCAR-ARCH-0008:\s+Polyglot Layer Separation and Structural Debt Triage\b",
      arch_text,
  )
  if not (m07 and m08 and m07.start() < m08.start()):
    errs.append(
        f"{arch_rel} must define '### SCAR-ARCH-0008: Polyglot Layer Separation and Structural Debt Triage' monotonically after SCAR-ARCH-0007"
    )
  else:
    sec08 = arch_text[m08.start() :].split("\n### SCAR-")[0]
    extracted = {}
    req_fields = ("Wound", "Trap", "Permanent Reflex", "Socratic Probe")
    for field in req_fields:
      fm = re.search(rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n\r]+)", sec08)
      val = fm.group(1).strip() if fm else ""
      extracted[field] = val
      if not val:
        errs.append(f"{arch_rel} SCAR-ARCH-0008 missing non-empty '**{field}**:'")

    for tok in (
        "skills/makeflow/references/polyglot/<lang>.md",
        "20_plan.md",
        "entrypoints -> library",
        "Target 15",
        "Target 20",
    ):
      if tok not in sec08:
        errs.append(f"{arch_rel} SCAR-ARCH-0008 missing required token '{tok}'")

    if all(extracted[f] for f in req_fields):
      candidate = {
          "id": "SCAR-ARCH-0008",
          "raw_wound": extracted["Wound"],
          "wound": extracted["Wound"],
          "raw_trap": extracted["Trap"],
          "trap": extracted["Trap"],
          "raw_circuit_breaker": "",
          "circuit_breaker": "",
          "raw_reflex": extracted["Permanent Reflex"],
          "reflex": extracted["Permanent Reflex"],
          "socratic_probe": extracted["Socratic Probe"],
      }
      errs.extend(ScarCandidateValidator().validate(candidate))
      probe_sents = split_into_sentences(extracted["Socratic Probe"])
      if not (1 <= len(probe_sents) <= 3):
        errs.append(
            f"{arch_rel} SCAR-ARCH-0008 Socratic Probe must contain 1-3 '?' sentences, found {len(probe_sents)}"
        )

  errs.extend(_check_prose_punctuation(arch_rel, arch_text))

  # b. skills/makeflow/references/09_synthetic_scars_catalog.md
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_text = files_map[cat_rel]
  if not check_scar_catalog_routing(cat_text, "SCAR-ARCH-0008", "architecture.md"):
    errs.append(
        f"{cat_rel} Master Routing Table must strictly route SCAR-ARCH-0008 to scars/architecture.md"
    )
  c07 = re.search(r"(?m)^\|\s*`SCAR-ARCH-0007`\s*\|", cat_text)
  c08 = re.search(r"(?m)^\|\s*`SCAR-ARCH-0008`\s*\|", cat_text)
  if not (c07 and c08 and c07.start() < c08.start()):
    errs.append(
        f"{cat_rel} must place SCAR-ARCH-0008 monotonically after SCAR-ARCH-0007"
    )

  # c. Target 15: agents/archaeology-worker.md and 02_archaeology_and_planning.md (Section 1)
  aw_rel = "agents/archaeology-worker.md"
  aw_text = files_map[aw_rel]
  for tok in (
      "Module Layout and Layer Separation",
      "skills/makeflow/references/polyglot/<lang>.md",
      "SCAR-ARCH-0008",
      "ESTABLISHED",
  ):
    if tok not in aw_text:
      errs.append(f"{aw_rel} missing required Target 15 structural token '{tok}'")
  if "anti-pattern" not in aw_text.lower():
    errs.append(f"{aw_rel} must instruct flagging structural anti-patterns")

  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_text = files_map[r02_rel]
  r02_sec1 = _extract_markdown_h2_section(r02_text, "## 1. Target 15")
  for tok in (
      "Module Layout and Layer Separation",
      "skills/makeflow/references/polyglot/<lang>.md",
      "SCAR-ARCH-0008",
      "ESTABLISHED",
  ):
    if tok not in r02_sec1:
      errs.append(
          f"{r02_rel} Section 1 missing required Target 15 structural token '{tok}'"
      )
  if "anti-pattern" not in r02_sec1.lower():
    errs.append(
        f"{r02_rel} Section 1 must require flagging structural anti-patterns"
    )

  # d. Target 20: 02_archaeology_and_planning.md (Section 2), 11_polyglot_monorepos.md, rules/AGENTS.md
  r02_sec2 = _extract_markdown_h2_section(r02_text, "## 2. Target 20")
  if (
      "### 2.1 Socratic Pre-Planning Deliberation" not in r02_sec2
      or "### 2.2 Socratic Invariant Audit Table" not in r02_sec2
      or "### 2.3 Required Plan Disclosures" not in r02_sec2
  ):
    errs.append(f"{r02_rel} Section 2 missing required 2.1, 2.2, or 2.3 headings")
  else:
    s21 = r02_sec2.split("### 2.1 Socratic Pre-Planning Deliberation")[1].split(
        "### 2.2"
    )[0]
    s22 = r02_sec2.split("### 2.2 Socratic Invariant Audit Table")[1].split(
        "### 2.3"
    )[0]
    s23 = r02_sec2.split("### 2.3 Required Plan Disclosures")[1]

    if "Code Structure and Layer Separation" not in s21 or "SCAR-ARCH-0008" not in s21:
      errs.append(
          f"{r02_rel} Section 2.1 must include Socratic question on Code Structure and Layer Separation (SCAR-ARCH-0008)"
      )
    if (
        "| **Code Structure and Layer Separation** |" not in s22
        or "SCAR-ARCH-0008" not in s22
    ):
      errs.append(
          f"{r02_rel} Section 2.2 Socratic Invariant Audit Table must include row '**Code Structure and Layer Separation**' citing SCAR-ARCH-0008"
      )
    for tok in (
        "layer role",
        "Adapt to clean existing layout",
        "Enforce canonical layout for new subprojects or subsystems",
        "Flag messy existing layout at Target 15 and Target 20",
        "SCAR-ARCH-0008",
    ):
      if tok not in s23:
        errs.append(
            f"{r02_rel} Section 2.3 missing required plan disclosure token '{tok}'"
        )

  r11_rel = "skills/makeflow/references/11_polyglot_monorepos.md"
  r11_text = files_map[r11_rel]
  r11_sec1 = _extract_markdown_h2_section(r11_text, "## 1. Subproject Discovery")
  r11_sec2 = _extract_markdown_h2_section(r11_text, "## 2. Directory Layout Rules")
  for tok in (
      "Module Layout and Layer Separation",
      "skills/makeflow/references/polyglot/<lang>.md",
      "SCAR-ARCH-0008",
  ):
    if tok not in r11_sec1:
      errs.append(f"{r11_rel} Section 1 missing required token '{tok}'")
  for tok in (
      "SCAR-ARCH-0008",
      "entrypoints -> library",
      "Adapt to clean existing layout",
      "Enforce canonical layout",
      "Flag messy existing layout",
  ):
    if tok not in r11_sec2:
      errs.append(f"{r11_rel} Section 2 missing required token '{tok}'")

  agents_rel = "rules/AGENTS.md"
  agents_text = files_map[agents_rel]
  for tok in (
      "SCAR-ARCH-0008",
      "entrypoints -> library",
      "skills/makeflow/references/polyglot/<lang>.md",
      "layer role",
  ):
    if tok not in agents_text:
      errs.append(f"{agents_rel} missing required token '{tok}'")
  if "messy" not in agents_text.lower() or "choice" not in agents_text.lower():
    errs.append(
        f"{agents_rel} must document Target 20 user choice when existing layout is messy"
    )

  # e. Target 30: agents/tdd-worker.md and 03_tdd_and_code_quality.md
  for t30_rel in (
      "agents/tdd-worker.md",
      "skills/makeflow/references/03_tdd_and_code_quality.md",
  ):
    t30_text = files_map[t30_rel]
    for tok in (
        "SCAR-ARCH-0008",
        "SCAR-ARCH-0005",
        "skills/makeflow/references/polyglot/<lang>.md",
        "entrypoints -> library",
    ):
      if tok not in t30_text:
        errs.append(f"{t30_rel} missing required Target 30 token '{tok}'")

  # f. Target 40: agents/adversarial-critic.md and 04_critic_protocol.md
  for t40_rel in (
      "agents/adversarial-critic.md",
      "skills/makeflow/references/04_critic_protocol.md",
  ):
    t40_text = files_map[t40_rel]
    p3_match = re.search(
        r"(?m)^###\s+3\.\s+Architecture\b.*?(?=^###\s+4\b|\Z)",
        t40_text,
        re.DOTALL,
    )
    p3_sec = p3_match.group(0) if p3_match else ""
    p3_lower = p3_sec.lower()
    if "SCAR-ARCH-0008" not in p3_sec:
      errs.append(f"{t40_rel} Pillar 3 must reference SCAR-ARCH-0008")
    if "SCAR-PROC-0108" not in p3_sec:
      errs.append(f"{t40_rel} Pillar 3 must reference SCAR-PROC-0108")
    if (
        ("layer-boundary" not in p3_lower and "layer boundary" not in p3_lower)
        or "blocker" not in p3_lower
    ):
      errs.append(
          f"{t40_rel} Pillar 3 must classify new layer-boundary violations in the diff as Pillar 3 Blockers"
      )
    if (
        "pre-existing structural debt" not in p3_lower
        or "non-blocking observation" not in p3_lower
    ):
      errs.append(
          f"{t40_rel} Pillar 3 must classify pre-existing structural debt in adjacent legacy files as Non-Blocking Observations"
      )

  # g. Cross-agent adapters
  for adapter_rel in SCAR_ARCH_08_ADAPTER_FILES:
    ad_text = files_map[adapter_rel]
    for tok in ("SCAR-ARCH-0008", "SCAR-ARCH-0005", "entrypoints -> library"):
      if tok not in ad_text:
        errs.append(f"{adapter_rel} missing required token '{tok}'")

  return errs


def validate_polyglot_layer_separation_scar_arch_08() -> list[str]:
  """Validates SCAR-ARCH-0008 codification and Target 15/20/30/40 shift-left structural rules (GH-175)."""
  errors = []
  repo_files = {}
  for rel in SCAR_ARCH_08_TARGET_FILES:
    fpath = repo_path(rel)
    if os.path.isfile(fpath):
      with open(fpath, "r", encoding="utf-8") as f:
        repo_files[rel] = f.read()

  errors.extend(check_scar_arch_08_layer_separation(repo_files))

  # Hermetic in-memory negative falsification checks (SCAR-TEST-0011)
  sample_files = {
      "skills/makeflow/references/scars/architecture.md": (
          "# Architecture and Pattern Scars\n\n"
          "## Scars in this Category\n\n"
          "| ID | Title | Scope |\n"
          "| :--- | :--- | :--- |\n"
          "| `SCAR-ARCH-0007` | Anti-Speculative Defenses and Caller Grounding | Architecture |\n"
          "| `SCAR-ARCH-0008` | Polyglot Layer Separation and Structural Debt Triage | Layer Boundaries & Structural Triage |\n\n"
          "### SCAR-ARCH-0007: Anti-Speculative Defenses and Caller Grounding\n\n"
          "- **Wound**: Speculative regex branches stalled reviews.\n"
          "- **Trap**: Designing around hypothetical scenarios.\n"
          "- **Permanent Reflex**: Ground every branch in a real caller contract.\n"
          "- **Socratic Probe**: Have you identified a real caller contract?\n\n"
          "### SCAR-ARCH-0008: Polyglot Layer Separation and Structural Debt Triage\n\n"
          "- **Wound**: Copying sibling file placement into a conflated directory compounds structural debt and cross-entrypoint coupling, while unapproved mid-ticket directory reorganizations cause severe blast-radius regressions.\n"
          "- **Trap**: Adding new domain logic into executable scripts or flat directories without auditing structure at Target 15 and Target 20. Reorganizing unrelated legacy directories mid-ticket without explicit Target 20 human approval.\n"
          "- **Permanent Reflex**: Audit subproject layout at Target 15 against `skills/makeflow/references/polyglot/<lang>.md` and disclose module placement in `20_plan.md`. Enforce one-way dependencies (`entrypoints -> library`). If an existing layout is messy, offer a user choice at Target 20. Either keep in-ticket edits minimal with a follow-up ticket, or include scoped reorganization with explicit human approval.\n"
          "- **Socratic Probe**: Does this change place reusable logic, thin entrypoints, and tests in idiomatic language layers without cross-entrypoint imports or unapproved reorganization?\n"
      ),
      "skills/makeflow/references/09_synthetic_scars_catalog.md": (
          "| `SCAR-ARCH-0007` | Anti-Speculative Defenses and Caller Grounding | Architecture | [`scars/architecture.md`](./scars/architecture.md) |\n"
          "| `SCAR-ARCH-0008` | Polyglot Layer Separation and Structural Debt Triage | Architecture | [`scars/architecture.md`](./scars/architecture.md) |\n"
      ),
      "agents/archaeology-worker.md": (
          "Record Module Layout and Layer Separation against `skills/makeflow/references/polyglot/<lang>.md` (`SCAR-ARCH-0008`) "
          "and flag structural anti-patterns with Belnap `ESTABLISHED` file evidence.\n"
      ),
      "skills/makeflow/references/02_archaeology_and_planning.md": (
          "## 1. Target 15: Codebase Archaeology\n"
          "Record Module Layout and Layer Separation against `skills/makeflow/references/polyglot/<lang>.md` (`SCAR-ARCH-0008`) "
          "and flag structural anti-patterns with Belnap `ESTABLISHED` file evidence.\n\n"
          "## 2. Target 20: Plan File Creation (`20_plan.md`)\n"
          "### 2.1 Socratic Pre-Planning Deliberation\n"
          "7. **Code Structure and Layer Separation (`SCAR-ARCH-0008`)**: Does this change place reusable logic in idiomatic layers?\n"
          "### 2.2 Socratic Invariant Audit Table\n"
          "| **Code Structure and Layer Separation** | Does this change place reusable logic in idiomatic layers? | State layer role (`SCAR-ARCH-0008`). |\n"
          "### 2.3 Required Plan Disclosures\n"
          "State the layer role of each planned file under `SCAR-ARCH-0008`: "
          "Adapt to clean existing layout, Enforce canonical layout for new subprojects or subsystems, "
          "or Flag messy existing layout at Target 15 and Target 20.\n"
      ),
      "skills/makeflow/references/11_polyglot_monorepos.md": (
          "## 1. Subproject Discovery (Target 15)\n"
          "6. **Module Layout and Layer Separation** compared against `skills/makeflow/references/polyglot/<lang>.md` (`SCAR-ARCH-0008`).\n"
          "## 2. Directory Layout Rules\n"
          "Enforce `SCAR-ARCH-0008` (`entrypoints -> library`): Adapt to clean existing layout, "
          "Enforce canonical layout for new subprojects or subsystems, or Flag messy existing layout.\n"
      ),
      "rules/AGENTS.md": (
          "Disclose each file layer role in `20_plan.md` under `SCAR-ARCH-0008` (`skills/makeflow/references/polyglot/<lang>.md`, "
          "`entrypoints -> library`). If an existing layout is messy, offer a user choice at Target 20.\n"
      ),
      "agents/tdd-worker.md": (
          "Enforce idiomatic layer separation from `skills/makeflow/references/polyglot/<lang>.md` and `SCAR-ARCH-0008` "
          "(`entrypoints -> library`) alongside `SCAR-ARCH-0005`.\n"
      ),
      "skills/makeflow/references/03_tdd_and_code_quality.md": (
          "Enforce idiomatic layer separation from `skills/makeflow/references/polyglot/<lang>.md` and `SCAR-ARCH-0008` "
          "(`entrypoints -> library`) alongside `SCAR-ARCH-0005`.\n"
      ),
      "agents/adversarial-critic.md": (
          "### 3. Architecture\n"
          "Enforce `SCAR-ARCH-0008`: treat new layer-boundary violations in the diff as Pillar 3 Blockers, "
          "and treat pre-existing structural debt in adjacent legacy files as Non-Blocking Observations (`SCAR-PROC-0108`).\n"
          "### 4. Blast Radius\n"
      ),
      "skills/makeflow/references/04_critic_protocol.md": (
          "### 3. Architecture\n"
          "Enforce `SCAR-ARCH-0008`: treat new layer-boundary violations in the diff as Pillar 3 Blockers, "
          "and treat pre-existing structural debt in adjacent legacy files as Non-Blocking Observations (`SCAR-PROC-0108`).\n"
          "### 4. Blast Radius\n"
      ),
  }
  for ad_rel in SCAR_ARCH_08_ADAPTER_FILES:
    sample_files[ad_rel] = (
        "Follow `SCAR-ARCH-0005` and `SCAR-ARCH-0008` (`entrypoints -> library`).\n"
    )

  baseline_errs = check_scar_arch_08_layer_separation(sample_files)
  if baseline_errs:
    errors.append(
        f"Negative falsification baseline failed for SCAR-ARCH-0008: {baseline_errs}"
    )

  # 1) Missing SCAR-ARCH-0008 or missing Four-Part Anatomy field in architecture.md
  bad_arch = dict(sample_files)
  bad_arch["skills/makeflow/references/scars/architecture.md"] = bad_arch[
      "skills/makeflow/references/scars/architecture.md"
  ].replace("- **Socratic Probe**:", "- **Other Field**:")
  if not any(
      "missing non-empty '**Socratic Probe**:'" in e
      for e in check_scar_arch_08_layer_separation(bad_arch)
  ):
    errors.append(
        "Negative falsification failed: missing Socratic Probe in architecture.md was not rejected"
    )

  # 2) Misrouted SCAR-ARCH-0008 row in 09_synthetic_scars_catalog.md
  bad_cat = dict(sample_files)
  bad_cat["skills/makeflow/references/09_synthetic_scars_catalog.md"] = (
      "| `SCAR-ARCH-0007` | Anti-Speculative Defenses | Architecture | [`scars/architecture.md`](./scars/architecture.md) |\n"
      "| `SCAR-ARCH-0008` | Polyglot Layer Separation | Architecture | [`scars/process.md`](./scars/process.md) |\n"
  )
  if not any(
      "must strictly route SCAR-ARCH-0008 to scars/architecture.md" in e
      for e in check_scar_arch_08_layer_separation(bad_cat)
  ):
    errors.append(
        "Negative falsification failed: misrouted SCAR-ARCH-0008 catalog row was not rejected"
    )

  # 3) Permanent Reflex sentence exceeding 20 words or containing a prose semicolon ';'
  bad_reflex_long = dict(sample_files)
  bad_reflex_long["skills/makeflow/references/scars/architecture.md"] = (
      bad_reflex_long[
          "skills/makeflow/references/scars/architecture.md"
      ].replace(
          "Enforce one-way dependencies (`entrypoints -> library`).",
          "Enforce strict one-way dependencies (`entrypoints -> library`) across every single module directory inside the entire active repository workspace before running any unit tests today.",
      )
  )
  if not any(
      "reflex" in e.lower() and "> 20 words" in e.lower()
      for e in check_scar_arch_08_layer_separation(bad_reflex_long)
  ):
    errors.append(
        "Negative falsification failed: >20-word Permanent Reflex sentence was not rejected"
    )

  bad_reflex_semi = dict(sample_files)
  bad_reflex_semi["skills/makeflow/references/scars/architecture.md"] = (
      bad_reflex_semi[
          "skills/makeflow/references/scars/architecture.md"
      ].replace(
          "Enforce one-way dependencies (`entrypoints -> library`). If",
          "Enforce one-way dependencies (`entrypoints -> library`); if",
      )
  )
  if not any(
      "semicolon" in e.lower()
      for e in check_scar_arch_08_layer_separation(bad_reflex_semi)
  ):
    errors.append(
        "Negative falsification failed: prose semicolon in SCAR-ARCH-0008 was not rejected"
    )

  # 4) Missing 6th subproject fact (Module Layout and Layer Separation) in agents/archaeology-worker.md
  bad_aw = dict(sample_files)
  bad_aw["agents/archaeology-worker.md"] = "Record five facts only.\n"
  if not any(
      "agents/archaeology-worker.md" in e
      and "Module Layout and Layer Separation" in e
      for e in check_scar_arch_08_layer_separation(bad_aw)
  ):
    errors.append(
        "Negative falsification failed: missing Module Layout and Layer Separation in archaeology-worker.md was not rejected"
    )

  # 5) Missing Code Structure and Layer Separation row or three-tier posture in 02_archaeology_and_planning.md
  bad_r02 = dict(sample_files)
  bad_r02["skills/makeflow/references/02_archaeology_and_planning.md"] = (
      bad_r02[
          "skills/makeflow/references/02_archaeology_and_planning.md"
      ].replace(
          "| **Code Structure and Layer Separation** |",
          "| **Other Row** |",
      ).replace(
          "Adapt to clean existing layout",
          "Omitted posture",
      )
  )
  r02_errs = check_scar_arch_08_layer_separation(bad_r02)
  if not any("Code Structure and Layer Separation" in e for e in r02_errs) or not any(
      "Adapt to clean existing layout" in e for e in r02_errs
  ):
    errors.append(
        "Negative falsification failed: missing Code Structure row or three-tier posture in 02_archaeology_and_planning.md was not rejected"
    )

  # 6) Missing SCAR-ARCH-0008 in agents/tdd-worker.md or 03_tdd_and_code_quality.md
  bad_tdd = dict(sample_files)
  bad_tdd["agents/tdd-worker.md"] = "Follow SCAR-ARCH-0005 only.\n"
  if not any(
      "agents/tdd-worker.md" in e and "SCAR-ARCH-0008" in e
      for e in check_scar_arch_08_layer_separation(bad_tdd)
  ):
    errors.append(
        "Negative falsification failed: missing SCAR-ARCH-0008 in tdd-worker.md was not rejected"
    )

  # 7) Missing Pillar 3 Blocker vs Non-Blocking Observation (SCAR-PROC-0108) distinction in critic files
  bad_critic = dict(sample_files)
  bad_critic["agents/adversarial-critic.md"] = (
      "### 3. Architecture\nEnforce `SCAR-ARCH-0008`.\n### 4. Blast Radius\n"
  )
  critic_errs = check_scar_arch_08_layer_separation(bad_critic)
  if not any("Pillar 3 Blockers" in e for e in critic_errs) or not any(
      "Non-Blocking Observations" in e for e in critic_errs
  ):
    errors.append(
        "Negative falsification failed: missing Pillar 3 Blocker vs NBO distinction in adversarial-critic.md was not rejected"
    )

  # 8) Missing SCAR-ARCH-0008 in any cross-agent adapter (including OpenCode)
  for bad_rel in ("CLAUDE.md", "adapters/opencode/AGENTS.md"):
    bad_adapter = dict(sample_files)
    bad_adapter[bad_rel] = "Follow SCAR-ARCH-0005 only.\n"
    if not any(
        bad_rel in e and "SCAR-ARCH-0008" in e
        for e in check_scar_arch_08_layer_separation(bad_adapter)
    ):
      errors.append(
          f"Negative falsification failed: missing SCAR-ARCH-0008 in {bad_rel} was not rejected"
      )

  return errors


SCAR_ARCH_09_TARGET_FILES = (
    "skills/makeflow/references/scars/architecture.md",
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
    "agents/tdd-worker.md",
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/04_critic_protocol.md",
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "agents/adversarial-critic.md",
)


SCAR_ARCH_09_PROBE_QUESTIONS = (
    "Would fixing the root cause upstream keep code simplest without harming other subsystems?",
    "Can you remove downstream workarounds instead of patching symptoms further down the control flow?",
)


def check_scar_arch_09_upstream_root_cause(
    files_map: dict[str, str],
) -> list[str]:
  """Validates SCAR-ARCH-0009 upstream root-cause remediation invariants across Target 20/30/40 (GH-232)."""
  errs: list[str] = []
  for rel in SCAR_ARCH_09_TARGET_FILES:
    if rel not in files_map:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # a. skills/makeflow/references/scars/architecture.md
  arch_rel = "skills/makeflow/references/scars/architecture.md"
  arch_text = files_map[arch_rel]
  table_match = re.search(
      r"## Scars in this Category.*?(?=\n###|\Z)", arch_text, re.DOTALL
  )
  table_sec = table_match.group(0) if table_match else ""
  if (
      "SCAR-ARCH-0009" not in table_sec
      or "Upstream Root-Cause Remediation Over Downstream Workarounds"
      not in table_sec
  ):
    errs.append(
        f"{arch_rel} category table must list SCAR-ARCH-0009 (Upstream Root-Cause Remediation Over Downstream Workarounds)"
    )

  m08 = re.search(r"(?m)^###\s+SCAR-ARCH-0008\b", arch_text)
  m09 = re.search(
      r"(?m)^###\s+SCAR-ARCH-0009:\s+Upstream Root-Cause Remediation Over Downstream Workarounds\b",
      arch_text,
  )
  if not (m08 and m09 and m08.start() < m09.start()):
    errs.append(
        f"{arch_rel} must define '### SCAR-ARCH-0009: Upstream Root-Cause Remediation Over Downstream Workarounds' monotonically after SCAR-ARCH-0008"
    )
  else:
    sec09 = arch_text[m09.start() :].split("\n### SCAR-")[0]
    extracted: dict[str, str] = {}
    req_fields = ("Wound", "Trap", "Permanent Reflex", "Socratic Probe")
    for field in req_fields:
      fm = re.search(rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n\r]+)", sec09)
      val = fm.group(1).strip() if fm else ""
      extracted[field] = val
      if not val:
        errs.append(f"{arch_rel} SCAR-ARCH-0009 missing non-empty '**{field}**:'")

    sec09_lower = sec09.lower()
    for tok in ("upstream", "root cause", "downstream", "workaround"):
      if tok not in sec09_lower:
        errs.append(f"{arch_rel} SCAR-ARCH-0009 missing required token '{tok}'")

    if all(extracted[f] for f in req_fields):
      candidate = {
          "id": "SCAR-ARCH-0009",
          "raw_wound": extracted["Wound"],
          "wound": extracted["Wound"],
          "raw_trap": extracted["Trap"],
          "trap": extracted["Trap"],
          "raw_circuit_breaker": "",
          "circuit_breaker": "",
          "raw_reflex": extracted["Permanent Reflex"],
          "reflex": extracted["Permanent Reflex"],
          "socratic_probe": extracted["Socratic Probe"],
      }
      errs.extend(ScarCandidateValidator().validate(candidate))
      errs.extend(
          validate_socratic_probe(
              extracted["Socratic Probe"], scar_id="SCAR-ARCH-0009"
          )
      )
      probe_sents = split_into_sentences(extracted["Socratic Probe"])
      if not (1 <= len(probe_sents) <= 3):
        errs.append(
            f"{arch_rel} SCAR-ARCH-0009 Socratic Probe must contain 1-3 '?' sentences, found {len(probe_sents)}"
        )

  errs.extend(_check_prose_punctuation(arch_rel, arch_text))

  # b. skills/makeflow/references/09_synthetic_scars_catalog.md
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_text = files_map[cat_rel]
  if not check_scar_catalog_routing(cat_text, "SCAR-ARCH-0009", "architecture.md"):
    errs.append(
        f"{cat_rel} Master Routing Table must strictly route SCAR-ARCH-0009 to scars/architecture.md"
    )
  c08 = re.search(r"(?m)^\|\s*`SCAR-ARCH-0008`\s*\|", cat_text)
  c09 = re.search(r"(?m)^\|\s*`SCAR-ARCH-0009`\s*\|", cat_text)
  if not (c08 and c09 and c08.start() < c09.start()):
    errs.append(
        f"{cat_rel} must place SCAR-ARCH-0009 monotonically after SCAR-ARCH-0008"
    )

  # c. Target 30: agents/tdd-worker.md
  tdd_rel = "agents/tdd-worker.md"
  tdd_text = files_map[tdd_rel]
  tdd_lower = tdd_text.lower()
  if "SCAR-ARCH-0009" not in tdd_text:
    errs.append(f"{tdd_rel} must reference SCAR-ARCH-0009")
  for tok in ("upstream", "root cause", "workaround", "green", "refactor", "blocker"):
    if tok not in tdd_lower:
      errs.append(
          f"{tdd_rel} must include SCAR-ARCH-0009 guidance token '{tok}'"
      )
  for q_text in SCAR_ARCH_09_PROBE_QUESTIONS:
    if q_text not in tdd_text:
      errs.append(
          f"{tdd_rel} must include SCAR-ARCH-0009 Socratic Probe question: '{q_text}'"
      )
  # Preserve existing Rule 1, Rule 3, and Rule 12 invariants
  if "did the test fail" not in tdd_lower:
    errs.append(f"{tdd_rel} must preserve Rule 1 ('did the test fail')")
  if "unnecessary abstraction" not in tdd_lower:
    errs.append(f"{tdd_rel} must preserve Rule 3 ('unnecessary abstraction')")
  for r12_tok in (
      "SCAR-ARCH-0005",
      "SCAR-ARCH-0008",
      "skills/makeflow/references/polyglot/<lang>.md",
      "entrypoints -> library",
  ):
    if r12_tok not in tdd_text:
      errs.append(f"{tdd_rel} must preserve Rule 12 token '{r12_tok}'")
  errs.extend(_check_prose_punctuation(tdd_rel, tdd_text))

  # d. Target 20: skills/makeflow/references/02_archaeology_and_planning.md Section 2.1
  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_text = files_map[r02_rel]
  r02_sec2 = _extract_markdown_h2_section(r02_text, "## 2. Target 20")
  if "### 2.1 Socratic Pre-Planning Deliberation" not in r02_sec2:
    errs.append(
        f"{r02_rel} Section 2 missing '### 2.1 Socratic Pre-Planning Deliberation'"
    )
  else:
    s21 = r02_sec2.split("### 2.1 Socratic Pre-Planning Deliberation")[1].split(
        "### 2.2"
    )[0]
    if "Upstream Root-Cause Remediation" not in s21 or "SCAR-ARCH-0009" not in s21:
      errs.append(
          f"{r02_rel} Section 2.1 must include Socratic question on Upstream Root-Cause Remediation (SCAR-ARCH-0009)"
      )
    for q_text in SCAR_ARCH_09_PROBE_QUESTIONS:
      if q_text not in s21:
        errs.append(
            f"{r02_rel} Section 2.1 must include SCAR-ARCH-0009 probe question: '{q_text}'"
        )

  # e. Target 40/42: 04_critic_protocol.md Pillar 3 and 04_six_pillars_adversarial_review.md Section 5.2
  r04_proto_rel = "skills/makeflow/references/04_critic_protocol.md"
  r04_proto_text = files_map[r04_proto_rel]
  p3_match = re.search(
      r"(?m)^###\s+3\.\s+Architecture\b.*?(?=^###\s+4\b|\Z)",
      r04_proto_text,
      re.DOTALL,
  )
  p3_sec = p3_match.group(0) if p3_match else ""
  p3_lower = p3_sec.lower()
  if "SCAR-ARCH-0009" not in p3_sec or "Upstream Root-Cause Remediation" not in p3_sec:
    errs.append(
        f"{r04_proto_rel} Pillar 3 must reference Upstream Root-Cause Remediation (SCAR-ARCH-0009)"
    )
  for tok in ("upstream", "workaround"):
    if tok not in p3_lower:
      errs.append(f"{r04_proto_rel} Pillar 3 must address '{tok}' remediation")

  r04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
  r04_text = files_map[r04_rel]

  s52_match = re.search(
      r"(?m)^###\s+5\.2\s+The Blocker Digest\b.*?(?=^###\s+5\.3\b|\Z)",
      r04_text,
      re.DOTALL,
  )
  s52_sec = s52_match.group(0) if s52_match else ""
  rem_match = re.search(
      r"\*\*Remediation Strategy\*\*:.*?(?=\n\d+\.\s+|\Z)",
      s52_sec,
      re.DOTALL,
  )
  rem_sec = rem_match.group(0) if rem_match else ""
  rem_lower = rem_sec.lower()
  if "SCAR-ARCH-0009" not in rem_sec:
    errs.append(
        f"{r04_rel} Section 5.2 item 2 (Remediation Strategy) must reference SCAR-ARCH-0009"
    )
  if "upstream" not in rem_lower or (
      "root cause" not in rem_lower and "root-cause" not in rem_lower
  ) or "workaround" not in rem_lower:
    errs.append(
        f"{r04_rel} Section 5.2 item 2 (Remediation Strategy) must mandate upstream root-cause fixes over downstream workarounds"
    )

  # f. Target 40 symmetric critic prompt: agents/adversarial-critic.md
  critic_rel = "agents/adversarial-critic.md"
  critic_text = files_map[critic_rel]
  c_p3_match = re.search(
      r"(?m)^###\s+3\.\s+Architecture\b.*?(?=^###\s+4\b|\Z)",
      critic_text,
      re.DOTALL,
  )
  c_p3_sec = c_p3_match.group(0) if c_p3_match else ""
  c_p3_lower = c_p3_sec.lower()
  if "SCAR-ARCH-0009" not in c_p3_sec:
    errs.append(f"{critic_rel} Pillar 3 must reference SCAR-ARCH-0009")
  if (
      "upstream" not in c_p3_lower
      or ("root cause" not in c_p3_lower and "root-cause" not in c_p3_lower)
      or "workaround" not in c_p3_lower
  ):
    errs.append(
        f"{critic_rel} Pillar 3 must enforce upstream root-cause fixes over downstream workarounds"
    )

  return errs


def validate_scar_arch_09_upstream_root_cause() -> list[str]:
  """Validates SCAR-ARCH-0009 upstream root-cause remediation codification and negative falsifications (GH-232)."""
  errors: list[str] = []
  repo_files: dict[str, str] = {}
  for rel in SCAR_ARCH_09_TARGET_FILES:
    fpath = repo_path(rel)
    if os.path.isfile(fpath):
      with open(fpath, "r", encoding="utf-8") as f:
        repo_files[rel] = f.read()

  errors.extend(check_scar_arch_09_upstream_root_cause(repo_files))

  # Hermetic in-memory negative falsification checks (SCAR-TEST-0011)
  sample_files = {
      "skills/makeflow/references/scars/architecture.md": (
          "# Architecture and Pattern Scars\n\n"
          "## Scars in this Category\n\n"
          "| ID | Title | Scope |\n"
          "| :--- | :--- | :--- |\n"
          "| `SCAR-ARCH-0008` | Polyglot Layer Separation and Structural Debt Triage | Layer Boundaries |\n"
          "| `SCAR-ARCH-0009` | Upstream Root-Cause Remediation Over Downstream Workarounds | Root-Cause Boundaries |\n\n"
          "### SCAR-ARCH-0008: Polyglot Layer Separation and Structural Debt Triage\n\n"
          "- **Wound**: Layer conflation.\n"
          "- **Trap**: Flat scripts.\n"
          "- **Permanent Reflex**: Enforce one-way dependencies (`entrypoints -> library`).\n"
          "- **Socratic Probe**: Does this change separate layers?\n\n"
          "### SCAR-ARCH-0009: Upstream Root-Cause Remediation Over Downstream Workarounds\n\n"
          "- **Wound**: Downstream workarounds accumulate duplicate validation, brittle parsing heuristics, and extra branching while leaving upstream contract defects intact.\n"
          "- **Trap**: An agent patches symptoms at the downstream call site instead of tracing control flow upstream to the root cause.\n"
          "- **Permanent Reflex**: Trace each defect or design friction upstream to its earliest safe boundary. If an upstream fix simplifies control flow without breaking other subsystems, fix the root cause upstream. Delete obsolete downstream workarounds instead of stacking defensive patches.\n"
          "- **Socratic Probe**: Would fixing the root cause upstream keep code simplest without harming other subsystems? Can you remove downstream workarounds instead of patching symptoms further down the control flow?\n"
      ),
      "skills/makeflow/references/09_synthetic_scars_catalog.md": (
          "| `SCAR-ARCH-0008` | Polyglot Layer Separation and Structural Debt Triage | Architecture | [`scars/architecture.md`](./scars/architecture.md) |\n"
          "| `SCAR-ARCH-0009` | Upstream Root-Cause Remediation Over Downstream Workarounds | Architecture | [`scars/architecture.md`](./scars/architecture.md) |\n"
      ),
      "agents/tdd-worker.md": (
          "1. Red phase: Did the test fail as expected?\n"
          "3. Green phase: Does this change introduce unnecessary abstraction?\n"
          "12. Separate library modules (`SCAR-ARCH-0005`). Enforce `skills/makeflow/references/polyglot/<lang>.md` (`entrypoints -> library`) under `SCAR-ARCH-0008`.\n"
          "13. Root-cause remediation (`SCAR-ARCH-0009`): During Green fixes, Refactor cleanup, or blocker remediation, trace defects upstream first. "
          "Delete obsolete downstream workarounds instead of stacking patches. "
          "Would fixing the root cause upstream keep code simplest without harming other subsystems? "
          "Can you remove downstream workarounds instead of patching symptoms further down the control flow?\n"
      ),
      "skills/makeflow/references/02_archaeology_and_planning.md": (
          "## 2. Target 20: Plan File Creation (`20_plan.md`)\n"
          "### 2.1 Socratic Pre-Planning Deliberation\n"
          "8. **Upstream Root-Cause Remediation (`SCAR-ARCH-0009`)**: "
          "Would fixing the root cause upstream keep code simplest without harming other subsystems? "
          "Can you remove downstream workarounds instead of patching symptoms further down the control flow?\n"
          "### 2.2 Socratic Invariant Audit Table\n"
      ),
      "skills/makeflow/references/04_critic_protocol.md": (
          "### 3. Architecture\n"
          "- **Upstream Root-Cause Remediation (`SCAR-ARCH-0009`)**: Fix defects upstream instead of adding downstream workarounds.\n"
          "### 4. Blast Radius\n"
      ),
      "skills/makeflow/references/04_six_pillars_adversarial_review.md": (
          "### 5.2 The Blocker Digest\n"
          "2. **Remediation Strategy**: Propose a failing reproduction test and upstream root-cause fix for each blocker (`SCAR-ARCH-0009`). Avoid downstream workarounds.\n"
          "### 5.3 Sovereign Human Direction\n"
      ),
      "agents/adversarial-critic.md": (
          "### 3. Architecture\n"
          "Does the diff fix defects upstream at the root cause rather than stacking downstream workarounds (`SCAR-ARCH-0009`)?\n"
          "### 4. Blast Radius\n"
      ),
  }

  baseline_errs = check_scar_arch_09_upstream_root_cause(sample_files)
  if baseline_errs:
    errors.append(
        f"Negative falsification baseline failed for SCAR-ARCH-0009: {baseline_errs}"
    )

  # 1) Missing SCAR-ARCH-0009 or missing Socratic Probe in architecture.md
  bad_arch_missing = dict(sample_files)
  bad_arch_missing["skills/makeflow/references/scars/architecture.md"] = (
      bad_arch_missing["skills/makeflow/references/scars/architecture.md"].split(
          "### SCAR-ARCH-0009"
      )[0]
  )
  if not any(
      "SCAR-ARCH-0009" in e
      for e in check_scar_arch_09_upstream_root_cause(bad_arch_missing)
  ):
    errors.append(
        "Negative falsification failed: stripped SCAR-ARCH-0009 in architecture.md was not rejected"
    )

  # 2) Over-20-word probe sentence in architecture.md
  bad_probe_long = dict(sample_files)
  bad_probe_long["skills/makeflow/references/scars/architecture.md"] = (
      bad_probe_long[
          "skills/makeflow/references/scars/architecture.md"
      ].replace(
          "Would fixing the root cause upstream keep code simplest without harming other subsystems?",
          "Would fixing every single underlying root cause defect upstream across all callers keep the entire codebase simplest without ever causing any unexpected regressions in other subsystems today?",
      )
  )
  if not any(
      "exceeds word limit" in e
      for e in check_scar_arch_09_upstream_root_cause(bad_probe_long)
  ):
    errors.append(
        "Negative falsification failed: >20-word SCAR-ARCH-0009 probe sentence was not rejected"
    )

  # 3) Misrouted SCAR-ARCH-0009 row in 09_synthetic_scars_catalog.md
  bad_cat = dict(sample_files)
  bad_cat["skills/makeflow/references/09_synthetic_scars_catalog.md"] = (
      "| `SCAR-ARCH-0008` | Polyglot Layer Separation | Architecture | [`scars/architecture.md`](./scars/architecture.md) |\n"
      "| `SCAR-ARCH-0009` | Upstream Root-Cause Remediation | Architecture | [`scars/process.md`](./scars/process.md) |\n"
  )
  if not any(
      "must strictly route SCAR-ARCH-0009 to scars/architecture.md" in e
      for e in check_scar_arch_09_upstream_root_cause(bad_cat)
  ):
    errors.append(
        "Negative falsification failed: misrouted SCAR-ARCH-0009 catalog row was not rejected"
    )

  # 4) Stripped probe token or missing Rule 12 invariant in agents/tdd-worker.md
  bad_tdd_probe = dict(sample_files)
  bad_tdd_probe["agents/tdd-worker.md"] = bad_tdd_probe[
      "agents/tdd-worker.md"
  ].replace(SCAR_ARCH_09_PROBE_QUESTIONS[0], "Fix code simply?")
  if not any(
      "agents/tdd-worker.md" in e and "Socratic Probe" in e
      for e in check_scar_arch_09_upstream_root_cause(bad_tdd_probe)
  ):
    errors.append(
        "Negative falsification failed: stripped SCAR-ARCH-0009 probe in tdd-worker.md was not rejected"
    )

  bad_tdd_r12 = dict(sample_files)
  bad_tdd_r12["agents/tdd-worker.md"] = bad_tdd_r12[
      "agents/tdd-worker.md"
  ].replace("SCAR-ARCH-0008", "OMITTED")
  if not any(
      "agents/tdd-worker.md" in e and "SCAR-ARCH-0008" in e
      for e in check_scar_arch_09_upstream_root_cause(bad_tdd_r12)
  ):
    errors.append(
        "Negative falsification failed: stripped Rule 12 SCAR-ARCH-0008 in tdd-worker.md was not rejected"
    )

  # 5) Missing SCAR-ARCH-0009 in 02_archaeology_and_planning.md Section 2.1
  bad_r02 = dict(sample_files)
  bad_r02["skills/makeflow/references/02_archaeology_and_planning.md"] = (
      "## 2. Target 20: Plan File Creation (`20_plan.md`)\n"
      "### 2.1 Socratic Pre-Planning Deliberation\n"
      "7. **Code Structure (`SCAR-ARCH-0008`)**: Separation?\n"
      "### 2.2 Socratic Invariant Audit Table\n"
  )
  if not any(
      "Section 2.1" in e and "SCAR-ARCH-0009" in e
      for e in check_scar_arch_09_upstream_root_cause(bad_r02)
  ):
    errors.append(
        "Negative falsification failed: missing SCAR-ARCH-0009 in 02_archaeology_and_planning.md Section 2.1 was not rejected"
    )

  # 6) Missing SCAR-ARCH-0009 in 04_critic_protocol.md Pillar 3 or 04_six_pillars Section 5.2 item 2
  bad_r04_p3 = dict(sample_files)
  bad_r04_p3["skills/makeflow/references/04_critic_protocol.md"] = (
      bad_r04_p3[
          "skills/makeflow/references/04_critic_protocol.md"
      ].replace("Upstream Root-Cause Remediation (`SCAR-ARCH-0009`)", "Removed")
  )
  if not any(
      "Pillar 3" in e and "SCAR-ARCH-0009" in e
      for e in check_scar_arch_09_upstream_root_cause(bad_r04_p3)
  ):
    errors.append(
        "Negative falsification failed: missing SCAR-ARCH-0009 in 04_six_pillars Pillar 3 was not rejected"
    )

  bad_r04_52 = dict(sample_files)
  bad_r04_52["skills/makeflow/references/04_six_pillars_adversarial_review.md"] = (
      bad_r04_52[
          "skills/makeflow/references/04_six_pillars_adversarial_review.md"
      ].replace(
          "2. **Remediation Strategy**: Propose a failing reproduction test and upstream root-cause fix for each blocker (`SCAR-ARCH-0009`). Avoid downstream workarounds.",
          "2. **Remediation Strategy**: Propose a surgical fix for each blocker.",
      )
  )
  if not any(
      "Section 5.2 item 2" in e and "SCAR-ARCH-0009" in e
      for e in check_scar_arch_09_upstream_root_cause(bad_r04_52)
  ):
    errors.append(
        "Negative falsification failed: missing SCAR-ARCH-0009 in 04_six_pillars Section 5.2 item 2 was not rejected"
    )

  # 7) Missing SCAR-ARCH-0009 in agents/adversarial-critic.md Pillar 3
  bad_critic = dict(sample_files)
  bad_critic["agents/adversarial-critic.md"] = (
      "### 3. Architecture\nCheck architecture.\n### 4. Blast Radius\n"
  )
  if not any(
      "agents/adversarial-critic.md" in e and "SCAR-ARCH-0009" in e
      for e in check_scar_arch_09_upstream_root_cause(bad_critic)
  ):
    errors.append(
        "Negative falsification failed: missing SCAR-ARCH-0009 in adversarial-critic.md Pillar 3 was not rejected"
    )

  return errors


SCAR_ARCH_10_TARGET_FILES = (
    "skills/makeflow/references/scars/architecture.md",
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/04_critic_protocol.md",
    "rules/AGENTS.md",
)


SCAR_ARCH_10_PROBE_QUESTIONS = (
    "Does this module scrape prose with regexes for data that already exists as structured JSON upstream?",
    "Can consumers read one shared structured store instead?",
)


def check_scar_arch_10_structured_data(
    files_map: dict[str, str],
) -> list[str]:
  """Validates SCAR-ARCH-0010 structured data preservation invariants (GH-240)."""
  errs: list[str] = []
  for rel in SCAR_ARCH_10_TARGET_FILES:
    if rel not in files_map:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # a. skills/makeflow/references/scars/architecture.md
  arch_rel = "skills/makeflow/references/scars/architecture.md"
  arch_text = files_map[arch_rel]
  table_match = re.search(
      r"## Scars in this Category.*?(?=\n###|\Z)", arch_text, re.DOTALL
  )
  table_sec = table_match.group(0) if table_match else ""
  if (
      "SCAR-ARCH-0010" not in table_sec
      or "Preserve Structured Data Over Lossy Prose Round-Trips" not in table_sec
  ):
    errs.append(
        f"{arch_rel} category table must list SCAR-ARCH-0010 (Preserve Structured Data Over Lossy Prose Round-Trips)"
    )

  m09 = re.search(r"(?m)^###\s+SCAR-ARCH-0009\b", arch_text)
  m10 = re.search(
      r"(?m)^###\s+SCAR-ARCH-0010:\s+Preserve Structured Data Over Lossy Prose Round-Trips\b",
      arch_text,
  )
  if not (m09 and m10 and m09.start() < m10.start()):
    errs.append(
        f"{arch_rel} must define '### SCAR-ARCH-0010: Preserve Structured Data Over Lossy Prose Round-Trips' monotonically after SCAR-ARCH-0009"
    )
  else:
    sec10 = arch_text[m10.start() :].split("\n### SCAR-")[0]
    extracted: dict[str, str] = {}
    req_fields = ("Wound", "Trap", "Permanent Reflex", "Socratic Probe")
    for field in req_fields:
      fm = re.search(rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n\r]+)", sec10)
      val = fm.group(1).strip() if fm else ""
      extracted[field] = val
      if not val:
        errs.append(f"{arch_rel} SCAR-ARCH-0010 missing non-empty '**{field}**:'")

    sec10_lower = sec10.lower()
    for tok in ("structured", "json", "regex", "prose"):
      if tok not in sec10_lower:
        errs.append(f"{arch_rel} SCAR-ARCH-0010 missing required token '{tok}'")

    if all(extracted[f] for f in req_fields):
      candidate = {
          "id": "SCAR-ARCH-0010",
          "raw_wound": extracted["Wound"],
          "wound": extracted["Wound"],
          "raw_trap": extracted["Trap"],
          "trap": extracted["Trap"],
          "raw_circuit_breaker": "",
          "circuit_breaker": "",
          "raw_reflex": extracted["Permanent Reflex"],
          "reflex": extracted["Permanent Reflex"],
          "socratic_probe": extracted["Socratic Probe"],
      }
      errs.extend(ScarCandidateValidator().validate(candidate))
      errs.extend(
          validate_socratic_probe(
              extracted["Socratic Probe"], scar_id="SCAR-ARCH-0010"
          )
      )
      probe_sents = split_into_sentences(extracted["Socratic Probe"])
      if not (1 <= len(probe_sents) <= 3):
        errs.append(
            f"{arch_rel} SCAR-ARCH-0010 Socratic Probe must contain 1-3 '?' sentences, found {len(probe_sents)}"
        )

  errs.extend(_check_prose_punctuation(arch_rel, arch_text))

  # b. skills/makeflow/references/09_synthetic_scars_catalog.md
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_text = files_map[cat_rel]
  if not check_scar_catalog_routing(cat_text, "SCAR-ARCH-0010", "architecture.md"):
    errs.append(
        f"{cat_rel} Master Routing Table must strictly route SCAR-ARCH-0010 to scars/architecture.md"
    )
  c09 = re.search(r"(?m)^\|\s*`SCAR-ARCH-0009`\s*\|", cat_text)
  c10 = re.search(r"(?m)^\|\s*`SCAR-ARCH-0010`\s*\|", cat_text)
  if not (c09 and c10 and c09.start() < c10.start()):
    errs.append(
        f"{cat_rel} must place SCAR-ARCH-0010 monotonically after SCAR-ARCH-0009"
    )

  # c. Target 20: skills/makeflow/references/02_archaeology_and_planning.md Section 2.1
  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_text = files_map[r02_rel]
  r02_sec2 = _extract_markdown_h2_section(r02_text, "## 2. Target 20")
  if "### 2.1 Socratic Pre-Planning Deliberation" not in r02_sec2:
    errs.append(
        f"{r02_rel} Section 2 missing '### 2.1 Socratic Pre-Planning Deliberation'"
    )
  else:
    s21 = r02_sec2.split("### 2.1 Socratic Pre-Planning Deliberation")[1].split(
        "### 2.2"
    )[0]
    if "Preserve Structured Data" not in s21 or "SCAR-ARCH-0010" not in s21:
      errs.append(
          f"{r02_rel} Section 2.1 must include Socratic question on Preserve Structured Data (SCAR-ARCH-0010)"
      )
    for q_text in SCAR_ARCH_10_PROBE_QUESTIONS:
      if q_text not in s21:
        errs.append(
            f"{r02_rel} Section 2.1 must include SCAR-ARCH-0010 probe question: '{q_text}'"
        )

  # d. Target 40: skills/makeflow/references/04_critic_protocol.md Pillar 3
  r04_rel = "skills/makeflow/references/04_critic_protocol.md"
  r04_text = files_map[r04_rel]
  p3_match = re.search(
      r"(?m)^###\s+3\.\s+Architecture\b.*?(?=^###\s+4\b|\Z)",
      r04_text,
      re.DOTALL,
  )
  p3_sec = p3_match.group(0) if p3_match else ""
  if "SCAR-ARCH-0010" not in p3_sec or "Preserve Structured Data" not in p3_sec:
    errs.append(
        f"{r04_rel} Pillar 3 must reference Preserve Structured Data (SCAR-ARCH-0010)"
    )

  # e. rules/AGENTS.md Section 3
  rules_rel = "rules/AGENTS.md"
  rules_text = files_map[rules_rel]
  s3_match = re.search(
      r"(?m)^##\s+3\.\s+Code Edit.*?(?=^##\s+4\b|\Z)",
      rules_text,
      re.DOTALL,
  )
  s3_sec = s3_match.group(0) if s3_match else ""
  if "SCAR-ARCH-0010" not in s3_sec:
    errs.append(f"{rules_rel} Section 3 must reference SCAR-ARCH-0010")

  return errs


def validate_scar_arch_10_structured_data() -> list[str]:
  """Validates SCAR-ARCH-0010 structured data preservation and negative falsifications (GH-240)."""
  errors: list[str] = []
  repo_files: dict[str, str] = {}
  for rel in SCAR_ARCH_10_TARGET_FILES:
    fpath = repo_path(rel)
    if os.path.isfile(fpath):
      with open(fpath, "r", encoding="utf-8") as f:
        repo_files[rel] = f.read()

  errors.extend(check_scar_arch_10_structured_data(repo_files))

  sample_files = {
      "skills/makeflow/references/scars/architecture.md": (
          "# Architecture and Pattern Scars\n\n"
          "## Scars in this Category\n\n"
          "| ID | Title | Scope |\n"
          "| :--- | :--- | :--- |\n"
          "| `SCAR-ARCH-0009` | Upstream Root-Cause Remediation Over Downstream Workarounds | Root-Cause Boundaries |\n"
          "| `SCAR-ARCH-0010` | Preserve Structured Data Over Lossy Prose Round-Trips | Data Contracts |\n\n"
          "### SCAR-ARCH-0009: Upstream Root-Cause Remediation Over Downstream Workarounds\n\n"
          "- **Wound**: Downstream workarounds.\n"
          "- **Trap**: Symptom patching.\n"
          "- **Permanent Reflex**: Fix upstream.\n"
          "- **Socratic Probe**: Would fixing upstream keep code simplest?\n\n"
          "### SCAR-ARCH-0010: Preserve Structured Data Over Lossy Prose Round-Trips\n\n"
          "- **Wound**: Serializing structured JSON records into free-form Markdown prose and scraping fields back with regexes causes silent truncation and wrong value extraction.\n"
          "- **Trap**: An agent converts structured API or store payloads into prose documents, then writes brittle regex parsers across downstream modules to recover original fields.\n"
          "- **Permanent Reflex**: If upstream systems emit structured JSON or typed records, persist that structured data directly. Read structured fields from one shared module instead of regex-scraping prose. Keep human-readable Markdown notes separate from machine-read state.\n"
          "- **Socratic Probe**: Does this module scrape prose with regexes for data that already exists as structured JSON upstream? Can consumers read one shared structured store instead?\n"
      ),
      "skills/makeflow/references/09_synthetic_scars_catalog.md": (
          "| `SCAR-ARCH-0009` | Upstream Root-Cause Remediation Over Downstream Workarounds | Architecture | [`scars/architecture.md`](./scars/architecture.md) |\n"
          "| `SCAR-ARCH-0010` | Preserve Structured Data Over Lossy Prose Round-Trips | Architecture | [`scars/architecture.md`](./scars/architecture.md) |\n"
      ),
      "skills/makeflow/references/02_archaeology_and_planning.md": (
          "## 2. Target 20: Plan File Creation (`20_plan.md`)\n"
          "### 2.1 Socratic Pre-Planning Deliberation\n"
          "9. **Preserve Structured Data (`SCAR-ARCH-0010`)**: "
          "Does this module scrape prose with regexes for data that already exists as structured JSON upstream? "
          "Can consumers read one shared structured store instead?\n"
          "### 2.2 Socratic Invariant Audit Table\n"
      ),
      "skills/makeflow/references/04_critic_protocol.md": (
          "### 3. Architecture\n"
          "- **Preserve Structured Data (`SCAR-ARCH-0010`)**: Preserve structured JSON instead of regex-scraping prose.\n"
          "### 4. Blast Radius\n"
      ),
      "rules/AGENTS.md": (
          "## 3. Code Edit and Architecture Rules (`SCAR-PROC-0104`)\n"
          "9. Preserve structured data (`SCAR-ARCH-0010`): Persist structured JSON directly.\n"
          "## 4. Simple English Documentation Rules\n"
      ),
  }
  baseline_errs = check_scar_arch_10_structured_data(sample_files)
  if baseline_errs:
    errors.append(
        f"Negative falsification baseline failed for SCAR-ARCH-0010: {baseline_errs}"
    )

  # 1) Missing SCAR-ARCH-0010 in architecture.md
  bad_missing = dict(sample_files)
  bad_missing["skills/makeflow/references/scars/architecture.md"] = (
      bad_missing["skills/makeflow/references/scars/architecture.md"].split(
          "### SCAR-ARCH-0010"
      )[0]
  )
  if not any(
      "SCAR-ARCH-0010" in e
      for e in check_scar_arch_10_structured_data(bad_missing)
  ):
    errors.append(
        "Negative falsification failed: stripped SCAR-ARCH-0010 in architecture.md was not rejected"
    )

  # 2) Missing routing row in 09_synthetic_scars_catalog.md
  bad_cat = dict(sample_files)
  bad_cat["skills/makeflow/references/09_synthetic_scars_catalog.md"] = (
      "| `SCAR-ARCH-0009` | Upstream | Architecture | [`scars/architecture.md`](./scars/architecture.md) |\n"
  )
  if not any(
      "SCAR-ARCH-0010" in e for e in check_scar_arch_10_structured_data(bad_cat)
  ):
    errors.append(
        "Negative falsification failed: missing SCAR-ARCH-0010 routing row was not rejected"
    )

  # 3) Missing SCAR-ARCH-0010 in rules/AGENTS.md Section 3
  bad_rules = dict(sample_files)
  bad_rules["rules/AGENTS.md"] = (
      "## 3. Code Edit and Architecture Rules\n1. Minimal edits.\n## 4. Simple English\n"
  )
  if not any(
      "rules/AGENTS.md" in e and "SCAR-ARCH-0010" in e
      for e in check_scar_arch_10_structured_data(bad_rules)
  ):
    errors.append(
        "Negative falsification failed: missing SCAR-ARCH-0010 in rules/AGENTS.md was not rejected"
    )

  return errors


def validate_vector4_reflex_gates_scar():
  """Validates Just-in-Time Vector 4 Reflex gates and SCAR-ARCH-0006 (GH-57)."""
  errors = []

  arch_spoke_rel = "skills/makeflow/references/scars/architecture.md"
  arch_spoke = repo_path(arch_spoke_rel)
  if not os.path.exists(arch_spoke):
    errors.append(f"Missing {arch_spoke_rel}")
  else:
    with open(arch_spoke, "r", encoding="utf-8") as f:
      arch_text = f.read()
    if "SCAR-ARCH-0006" not in arch_text:
      errors.append(f"{arch_spoke_rel} must document SCAR-ARCH-0006")
    else:
      scar_section = (
          arch_text.split("### SCAR-ARCH-0006")[1].split("### SCAR-")[0]
          if "### SCAR-ARCH-0006" in arch_text
          else ""
      )
      for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
        if f"**{field}**:" not in scar_section:
          errors.append(f"{arch_spoke_rel} SCAR-ARCH-0006 missing '**{field}**:'")

  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_path = repo_path(cat_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  else:
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    if "SCAR-ARCH-0006" not in cat_text:
      errors.append(f"{cat_rel} must index SCAR-ARCH-0006")
    if not check_scar_catalog_routing(cat_text, "SCAR-ARCH-0006", "architecture.md"):
      errors.append(
          f"{cat_rel} must route SCAR-ARCH-0006 to scars/architecture.md"
      )

  mk_rel = "Makefile"
  mk_path = repo_path(mk_rel)
  if not os.path.exists(mk_path):
    errors.append(f"Missing {mk_rel}")
  else:
    with open(mk_path, "r", encoding="utf-8") as f:
      mk_text = f.read()
    errors.extend(check_makefile_test_discovery(mk_text, ("test-reflex",)))

  for script_rel in (
      "scripts/emit_reflex.py",
      "scripts/workflow_gates.py",
      "tests/test_emit_reflex.py",
  ):
    script_path = repo_path(script_rel)
    if not os.path.exists(script_path):
      errors.append(f"Missing {script_rel}")

  reflex_test_rel = "tests/test_emit_reflex.py"
  reflex_test_path = repo_path(reflex_test_rel)
  if os.path.exists(reflex_test_path):
    with open(reflex_test_path, "r", encoding="utf-8") as f:
      rt_text = f.read()
    if "sys.executable" not in rt_text:
      errors.append(f"{reflex_test_rel} must use sys.executable for child subprocesses")
    if '["python3"' in rt_text or "['python3'" in rt_text:
      errors.append(f"{reflex_test_rel} must not hardcode 'python3' in subprocess calls")

  return errors


def validate_anti_speculation_scar():
  """Validates Anti-Speculative Defenses and Caller Grounding (GH-85, SCAR-ARCH-0007)."""
  errors = []

  # Helper to verify scar fields in a markdown document block
  def _verify_scar_block_fields(text, scar_id):
    field_errors = []
    if scar_id not in text:
      field_errors.append(f"missing {scar_id}")
      return field_errors
    section = (
        text.split(f"### {scar_id}")[1].split("### SCAR-")[0]
        if f"### {scar_id}" in text
        else ""
    )
    for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
      field_match = re.search(
          rf"\*\*{re.escape(field)}\*\*:\s*([^\n]+)", section
      )
      if not field_match or not field_match.group(1).strip():
        field_errors.append(f"missing non-empty '**{field}**:'")
    return field_errors

  # 1. Spoke verification: skills/makeflow/references/scars/architecture.md
  arch_spoke_rel = "skills/makeflow/references/scars/architecture.md"
  arch_spoke = repo_path(arch_spoke_rel)
  if not os.path.exists(arch_spoke):
    errors.append(f"Missing {arch_spoke_rel}")
  else:
    with open(arch_spoke, "r", encoding="utf-8") as f:
      arch_text = f.read()
    table_match = re.search(
        r"## Scars in this Category.*?(?=\n###|\Z)", arch_text, re.DOTALL
    )
    table_section = table_match.group(0) if table_match else ""
    if "SCAR-ARCH-0007" not in table_section:
      errors.append(f"{arch_spoke_rel} scars table must contain SCAR-ARCH-0007")
    for err in _verify_scar_block_fields(arch_text, "SCAR-ARCH-0007"):
      errors.append(f"{arch_spoke_rel} SCAR-ARCH-0007 {err}")

  # 2. Master routing catalog: skills/makeflow/references/09_synthetic_scars_catalog.md
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_path = repo_path(cat_rel)
  if not os.path.exists(cat_path):
    errors.append(f"Missing {cat_rel}")
  else:
    with open(cat_path, "r", encoding="utf-8") as f:
      cat_text = f.read()
    if "SCAR-ARCH-0007" not in cat_text:
      errors.append(f"{cat_rel} must index SCAR-ARCH-0007")
    if not check_scar_catalog_routing(cat_text, "SCAR-ARCH-0007", "architecture.md"):
      errors.append(
          f"{cat_rel} must route SCAR-ARCH-0007 to scars/architecture.md"
      )

  # 3. Critic protocol manual: skills/makeflow/references/04_critic_protocol.md
  rev_rel = "skills/makeflow/references/04_critic_protocol.md"
  rev_path = repo_path(rev_rel)
  if not os.path.exists(rev_path):
    errors.append(f"Missing {rev_rel}")
  else:
    with open(rev_path, "r", encoding="utf-8") as f:
      rev_text = f.read()
    pillar3_match = re.search(
        r"(?m)^###\s+3\.\s+Architecture\b.*?(?=^###\s+4\b|\Z)",
        rev_text,
        re.DOTALL,
    )
    pillar3_section = pillar3_match.group(0) if pillar3_match else ""
    if "SCAR-ARCH-0007" not in pillar3_section:
      errors.append(f"{rev_rel} Pillar 3 must include SCAR-ARCH-0007")

  # 4. Critic agent prompt: agents/adversarial-critic.md
  critic_rel = "agents/adversarial-critic.md"
  critic_path = repo_path(critic_rel)
  if not os.path.exists(critic_path):
    errors.append(f"Missing {critic_rel}")
  else:
    with open(critic_path, "r", encoding="utf-8") as f:
      critic_text = f.read()
    critic_p3_match = re.search(
        r"(?m)^###\s+3\.\s+Architecture\b.*?(?=^###\s+4\b|\Z)",
        critic_text,
        re.DOTALL,
    )
    critic_p3 = critic_p3_match.group(0) if critic_p3_match else ""
    if "SCAR-ARCH-0007" not in critic_p3:
      errors.append(f"{critic_rel} Pillar 3 must include SCAR-ARCH-0007")

  # 5. Antigravity rules: rules/AGENTS.md
  agents_rel = "rules/AGENTS.md"
  agents_path = repo_path(agents_rel)
  if not os.path.exists(agents_path):
    errors.append(f"Missing {agents_rel}")
  else:
    with open(agents_path, "r", encoding="utf-8") as f:
      agents_text = f.read()
    sec3_match = re.search(
        r"(?m)^##\s+3\.\s+Code Edit and Architecture Rules\b.*?(?=^##\s+4\b|\Z)",
        agents_text,
        re.DOTALL,
    )
    sec3_text = sec3_match.group(0) if sec3_match else ""
    if "SCAR-ARCH-0007" not in sec3_text:
      errors.append(f"{agents_rel} Section 3 must document SCAR-ARCH-0007")

  # 6. Negative Falsification
  if not _verify_scar_block_fields("### SCAR-ARCH-0006: Other", "SCAR-ARCH-0007"):
    errors.append("Negative falsification failed: missing SCAR-ARCH-0007 was not detected")
  for missing_field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
    all_fields = [
        "**Wound**: W",
        "**Trap**: T",
        "**Permanent Reflex**: R",
        "**Socratic Probe**: P",
    ]
    incomplete_fields = "\n".join(
        [f for f in all_fields if not f.startswith(f"**{missing_field}**:")]
    )
    mock_incomplete = (
        f"### SCAR-ARCH-0007: Incomplete\n{incomplete_fields}\n### SCAR-ARCH-0008:"
        " Next"
    )
    if not _verify_scar_block_fields(mock_incomplete, "SCAR-ARCH-0007"):
      errors.append(
          f"Negative falsification failed: missing {missing_field} was not"
          " detected"
      )
  mock_misrouted = (
      "| `SCAR-ARCH-0007` | Anti-Speculation | Architecture |"
      " [`scars/testing.md`](./scars/testing.md) |"
  )
  if check_scar_catalog_routing(mock_misrouted, "SCAR-ARCH-0007", "architecture.md"):
    errors.append("Negative falsification failed: misrouted SCAR-ARCH-0007 was accepted")

  return errors

  return errors


class TestArchitectureScarContracts(unittest.TestCase):
  """Unittest wrappers for architecture scar contracts and three-layer Python layout checks."""

  def test_basescript_pattern_scar(self) -> None:
    """Verifies BaseScript Template Method pattern invariants (SCAR-ARCH-0005)."""
    errors = validate_basescript_pattern_scar()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_three_layer_python_architecture(self) -> None:
    """Verifies three-layer lib/scripts/tests Python architecture (GH-169)."""
    errors = validate_three_layer_python_architecture()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_vector4_reflex_gates_scar(self) -> None:
    """Verifies Vector 4 Reflex gate invariants (SCAR-ARCH-0006)."""
    errors = validate_vector4_reflex_gates_scar()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_anti_speculation_scar(self) -> None:
    """Verifies anti-speculative defenses and caller grounding (SCAR-ARCH-0007)."""
    errors = validate_anti_speculation_scar()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_polyglot_layer_separation_scar_arch_08(self) -> None:
    """Verifies polyglot layer separation and structural debt triage (SCAR-ARCH-0008)."""
    errors = validate_polyglot_layer_separation_scar_arch_08()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_scar_arch_09_upstream_root_cause_invariants(self) -> None:
    """Verifies upstream root-cause remediation invariants (SCAR-ARCH-0009)."""
    errors = validate_scar_arch_09_upstream_root_cause()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_scar_arch_10_structured_data_invariants(self) -> None:
    """Verifies structured data preservation invariants (SCAR-ARCH-0010)."""
    errors = validate_scar_arch_10_structured_data()
    self.assertEqual(errors, [], "\n".join(errors))


if __name__ == "__main__":
  unittest.main()

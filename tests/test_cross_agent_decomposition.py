#!/usr/bin/env python3
"""Structural contract tests for GH-502 cross-agent compatibility test decomposition.

Verifies shared helper extraction in tests/cross_agent_helpers.py, backward-compatible
object-identity re-exports in tests/test_cross_agent_compatibility.py, automatic
unittest discovery of all nine domain-scoped tests/test_compat_*.py suites, one-way
import boundaries, line-count ceilings, and Makefile test-compat wiring.
"""

import ast
import os
import re
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

EXPECTED_DOMAIN_COMPAT_MODULES: tuple[str, ...] = (
    "test_compat_workflow_gates",
    "test_compat_architecture_scars",
    "test_compat_shell_and_system",
    "test_compat_polyglot_and_docs",
    "test_compat_technical_english",
    "test_compat_review_and_critic",
    "test_compat_scars_and_tdd",
    "test_compat_subagents",
    "test_compat_git_and_release",
)

MAX_DECOMPOSED_MODULE_LINES = 2500


def _find_forbidden_cross_test_imports(
    source_text: str, module_names: set[str]
) -> list[str]:
  """Returns sorted error strings for forbidden cross-test-module imports."""
  tree = ast.parse(source_text)
  errors: list[str] = []
  for node in ast.walk(tree):
    if isinstance(node, ast.Import):
      for alias in node.names:
        parts = alias.name.split(".")
        target = parts[-1] if parts[0] == "tests" and len(parts) > 1 else parts[0]
        if target in module_names:
          errors.append(f"Forbidden cross-test import '{alias.name}'")
    elif isinstance(node, ast.ImportFrom):
      mod = node.module or ""
      parts = mod.split(".") if mod else []
      target = parts[-1] if parts and parts[0] == "tests" and len(parts) > 1 else (parts[0] if parts else "")
      if target in module_names:
        errors.append(f"Forbidden cross-test import from '{mod}'")
      elif mod == "tests":
        for alias in node.names:
          if alias.name in module_names:
            errors.append(f"Forbidden cross-test import 'tests.{alias.name}'")
  return sorted(errors)


def check_makefile_test_compat_recipe(mk_text: str) -> list[str]:
  """Verifies Makefile test-compat runs core compatibility and discovers test_compat_*.py."""
  errors: list[str] = []
  lines = mk_text.splitlines()
  idx = next((i for i, ln in enumerate(lines) if ln.startswith("test-compat:")), None)
  if idx is None:
    return ["Makefile missing 'test-compat:' target"]

  recipe_lines: list[str] = []
  for ln in lines[idx + 1 :]:
    if ln.startswith("\t") or not ln.strip() or ln.lstrip().startswith("#"):
      recipe_lines.append(ln)
    else:
      break

  active_cmds: list[str] = []
  cur_parts: list[str] = []
  for ln in recipe_lines:
    if not ln.startswith("\t"):
      continue
    stripped = ln.lstrip()
    if stripped.startswith("#"):
      continue
    cur_parts.append(stripped.rstrip("\\").strip())
    if not ln.rstrip().endswith("\\"):
      active_cmds.append(" ".join(cur_parts))
      cur_parts = []
  if cur_parts:
    active_cmds.append(" ".join(cur_parts))

  segments = [
      seg
      for cmd in active_cmds
      for seg in re.split(r"\s*(?:\|\||&&|;)\s*", cmd)
  ]

  has_core_run = any(
      "$(PYTHON)" in seg and "test_cross_agent_compatibility.py" in seg
      for seg in segments
  )
  if not has_core_run:
    errors.append(
        "Makefile 'test-compat:' recipe must run $(PYTHON) on test_cross_agent_compatibility.py"
    )

  has_domain_discovery = any(
      "$(PYTHON)" in seg
      and "-m unittest discover" in seg
      and "$(TESTS_DIR)" in seg
      and "test_compat_*.py" in seg
      for seg in segments
  )
  if not has_domain_discovery:
    errors.append(
        "Makefile 'test-compat:' recipe must run '$(PYTHON) -m unittest discover' across '$(TESTS_DIR)' with pattern 'test_compat_*.py'"
    )

  return errors


def _collect_discovered_module_counts(suite: unittest.TestSuite) -> dict[str, int]:
  """Walks a unittest TestSuite tree and counts discovered tests per module."""
  counts: dict[str, int] = {}
  for item in suite:
    if isinstance(item, unittest.TestSuite):
      for mod_name, count in _collect_discovered_module_counts(item).items():
        counts[mod_name] = counts.get(mod_name, 0) + count
    else:
      mod_name = item.__class__.__module__
      counts[mod_name] = counts.get(mod_name, 0) + 1
  return counts


class TestCrossAgentDecomposition(unittest.TestCase):
  """Verifies GH-502 helper extraction, facade parity, domain suites, and Makefile wiring."""

  def test_cross_agent_helpers_module_exports_and_no_shebang(self) -> None:
    """tests/cross_agent_helpers.py exists without a shebang and exports canonical helpers."""
    helpers_path = os.path.join(_TESTS_DIR, "cross_agent_helpers.py")
    self.assertTrue(os.path.isfile(helpers_path), "Missing tests/cross_agent_helpers.py")
    with open(helpers_path, "r", encoding="utf-8") as fh:
      first_line = fh.readline()
    self.assertFalse(
        first_line.startswith("#!"),
        "tests/cross_agent_helpers.py must not include an executable shebang header",
    )

    import tests.cross_agent_helpers as helpers

    for symbol in (
        "REPO_ROOT",
        "repo_path",
        "CROSS_AGENT_ADAPTER_FILES",
        "TARGET_90_SUMMARY_ADAPTER_FILES",
        "check_scar_catalog_routing",
        "check_makefile_test_discovery",
        "parse_frontmatter",
        "POLYGLOT_SCRIPT_PATTERN_GUIDES",
        "check_polyglot_python_basescript_ast_lint_note",
        "check_ref14_section4_polyglot_pointers",
    ):
      with self.subTest(symbol=symbol):
        self.assertTrue(
            hasattr(helpers, symbol),
            f"tests/cross_agent_helpers.py missing canonical symbol '{symbol}'",
        )

  def test_facade_reexports_helpers_by_identity_and_meets_line_ceiling(self) -> None:
    """tests/test_cross_agent_compatibility.py keeps exact-identity facade exports under ceiling."""
    import tests.cross_agent_helpers as helpers
    import tests.test_cross_agent_compatibility as compat

    for symbol in (
        "REPO_ROOT",
        "repo_path",
        "CROSS_AGENT_ADAPTER_FILES",
        "TARGET_90_SUMMARY_ADAPTER_FILES",
        "check_scar_catalog_routing",
        "check_makefile_test_discovery",
    ):
      with self.subTest(facade_symbol=symbol):
        self.assertIs(getattr(compat, symbol), getattr(helpers, symbol))

    for preserved in (
        "validate",
        "_collect_compatibility_errors",
        "validate_all",
        "validate_diagnostic_path_formatting",
        "validate_arbitrary_cwd_execution",
        "validate_tier1_spoke_catalog_parity",
    ):
      with self.subTest(preserved_symbol=preserved):
        self.assertTrue(
            hasattr(compat, preserved),
            f"tests/test_cross_agent_compatibility.py missing preserved symbol '{preserved}'",
        )

    compat_path = os.path.join(_TESTS_DIR, "test_cross_agent_compatibility.py")
    with open(compat_path, "r", encoding="utf-8") as fh:
      line_count = sum(1 for _ in fh)
    self.assertLessEqual(
        line_count,
        MAX_DECOMPOSED_MODULE_LINES,
        f"tests/test_cross_agent_compatibility.py has {line_count} lines (ceiling {MAX_DECOMPOSED_MODULE_LINES})",
    )

  def test_domain_compat_suites_discovered_with_one_way_imports_and_falsification(
      self,
  ) -> None:
    """All nine domain test_compat_*.py suites exist, are discovered, and forbid cross-test imports."""
    forbidden_targets = set(EXPECTED_DOMAIN_COMPAT_MODULES) | {
        "test_cross_agent_compatibility",
    }
    for mod_name in EXPECTED_DOMAIN_COMPAT_MODULES:
      mod_path = os.path.join(_TESTS_DIR, f"{mod_name}.py")
      with self.subTest(module=mod_name):
        self.assertTrue(os.path.isfile(mod_path), f"Missing tests/{mod_name}.py")
        with open(mod_path, "r", encoding="utf-8") as fh:
          src = fh.read()
        line_count = len(src.splitlines())
        self.assertLessEqual(
            line_count,
            MAX_DECOMPOSED_MODULE_LINES,
            f"tests/{mod_name}.py has {line_count} lines (ceiling {MAX_DECOMPOSED_MODULE_LINES})",
        )
        self.assertEqual(
            _find_forbidden_cross_test_imports(src, forbidden_targets),
            [],
            f"tests/{mod_name}.py must not import peer test modules",
        )

    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=_TESTS_DIR, pattern="test_compat_*.py")
    self.assertEqual(loader.errors, [], f"Discovery errors: {loader.errors}")
    counts = _collect_discovered_module_counts(suite)
    for mod_name in (*EXPECTED_DOMAIN_COMPAT_MODULES, "test_compat_cwd"):
      with self.subTest(discovered=mod_name):
        self.assertGreater(
            counts.get(mod_name, 0),
            0,
            f"Expected > 0 discovered tests in tests/{mod_name}.py",
        )

    # Negative falsification (SCAR-TEST-0050): prove cross-test imports are rejected.
    bad_peer = "from tests.test_compat_workflow_gates import check_scar_proc_124_spoke\n"
    self.assertEqual(
        _find_forbidden_cross_test_imports(bad_peer, forbidden_targets),
        ["Forbidden cross-test import from 'tests.test_compat_workflow_gates'"],
    )
    bad_facade = "import test_cross_agent_compatibility\n"
    self.assertEqual(
        _find_forbidden_cross_test_imports(bad_facade, forbidden_targets),
        ["Forbidden cross-test import 'test_cross_agent_compatibility'"],
    )

  def test_makefile_test_compat_runs_core_and_domain_suites(self) -> None:
    """Makefile test-compat runs core compatibility and discovers test_compat_*.py."""
    makefile_path = os.path.join(_REPO_ROOT, "Makefile")
    with open(makefile_path, "r", encoding="utf-8") as fh:
      mk_text = fh.read()
    self.assertEqual(check_makefile_test_compat_recipe(mk_text), [])

    # Negative falsification (SCAR-TEST-0050): legacy single-file recipe must fail explicitly.
    legacy_mk = (
        "test-compat:\n"
        '\t@$(TEST_ENV) $(PYTHON) "$(TESTS_DIR)/test_cross_agent_compatibility.py"\n'
    )
    legacy_errs = check_makefile_test_compat_recipe(legacy_mk)
    self.assertEqual(len(legacy_errs), 1)
    self.assertIn("test_compat_*.py", legacy_errs[0])

    # Negative falsification (SCAR-TEST-0050): discovery-only recipe omitting core file must fail explicitly.
    no_core_mk = (
        "test-compat:\n"
        '\t@$(TEST_ENV) $(PYTHON) -m unittest discover -s "$(TESTS_DIR)" -p "test_compat_*.py" -v -f\n'
    )
    no_core_errs = check_makefile_test_compat_recipe(no_core_mk)
    self.assertEqual(len(no_core_errs), 1)
    self.assertIn("test_cross_agent_compatibility.py", no_core_errs[0])


if __name__ == "__main__":
  unittest.main()

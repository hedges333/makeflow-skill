#!/usr/bin/env python3
"""Tests for automatic unittest discovery across tests/test_*.py (GH-205).

Verifies:
1. Independent os.listdir filesystem witness parity against unittest.TestLoader.discover
   (N of N modules, zero loader errors, non-empty test count per file).
2. AST structural completeness across all tests/test_*.py files (zero top-level
   def test_* functions outside unittest.TestCase and >= 1 TestCase subclass).
3. Hermetic make -s -f Makefile test TESTS_DIR=<tmp> boundary checks for
   unregistered passing and failing test files without Makefile edits.
"""

import ast
import importlib
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

_MODULE_HOST_LOCK_TMPDIR = None
_MODULE_HOST_LOCK_PATCH = None


def setUpModule() -> None:
  """Isolates WORKFLOW_HOST_LOCK_DIR per test module run (GH-705, SCAR-TEST-0045)."""
  global _MODULE_HOST_LOCK_TMPDIR, _MODULE_HOST_LOCK_PATCH
  _MODULE_HOST_LOCK_TMPDIR = tempfile.TemporaryDirectory(
      prefix="makeflow-disc-host-lock-"
  )
  _MODULE_HOST_LOCK_PATCH = mock.patch.dict(
      os.environ,
      {"WORKFLOW_HOST_LOCK_DIR": _MODULE_HOST_LOCK_TMPDIR.name},
      clear=False,
  )
  _MODULE_HOST_LOCK_PATCH.start()


def tearDownModule() -> None:
  """Restores WORKFLOW_HOST_LOCK_DIR and removes the ephemeral lock directory."""
  global _MODULE_HOST_LOCK_TMPDIR, _MODULE_HOST_LOCK_PATCH
  if _MODULE_HOST_LOCK_PATCH is not None:
    _MODULE_HOST_LOCK_PATCH.stop()
    _MODULE_HOST_LOCK_PATCH = None
  if _MODULE_HOST_LOCK_TMPDIR is not None:
    _MODULE_HOST_LOCK_TMPDIR.cleanup()
    _MODULE_HOST_LOCK_TMPDIR = None


def _list_test_files(tests_dir: str) -> list[str]:
  """Returns sorted test_*.py filenames from the given directory."""
  return sorted(
      fname
      for fname in os.listdir(tests_dir)
      if fname.startswith("test_")
      and fname.endswith(".py")
      and os.path.isfile(os.path.join(tests_dir, fname))
  )


def _create_stub_semgrep_venv(base_dir: str) -> str:
  """Creates a stub VENV_DIR intercepting semgrep_check.py in nested make test runs (GH-640)."""
  stub_venv = os.path.join(base_dir, "stub_venv")
  bin_dir = os.path.join(stub_venv, "bin")
  os.makedirs(bin_dir, exist_ok=True)
  python_stub = os.path.join(bin_dir, "python")
  semgrep_stub = os.path.join(bin_dir, "semgrep")
  with open(python_stub, "w", encoding="utf-8") as fh:
    fh.write(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "  *semgrep_check.py) exit 0 ;;\n"
        f'  *) exec {shlex.quote(sys.executable)} "$@" ;;\n'
        "esac\n"
    )
  with open(semgrep_stub, "w", encoding="utf-8") as fh:
    fh.write("#!/bin/sh\nexit 0\n")
  os.chmod(python_stub, 0o755)
  os.chmod(semgrep_stub, 0o755)
  return stub_venv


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


def _is_testcase_base(base: ast.expr, known_testcase_classes: set[str]) -> bool:
  """Returns True if an AST base class expression inherits from unittest.TestCase."""
  if isinstance(base, ast.Name):
    return base.id in known_testcase_classes
  if isinstance(base, ast.Attribute):
    return base.attr == "TestCase"
  return False


def _is_main_guard(node: ast.If) -> bool:
  """Returns True when an AST if-statement checks __name__ == '__main__'."""
  test = node.test
  if (
      not isinstance(test, ast.Compare)
      or len(test.ops) != 1
      or len(test.comparators) != 1
      or not isinstance(test.ops[0], ast.Eq)
  ):
    return False
  left, right = test.left, test.comparators[0]
  return (
      isinstance(left, ast.Name)
      and left.id == "__name__"
      and isinstance(right, ast.Constant)
      and right.value == "__main__"
  ) or (
      isinstance(right, ast.Name)
      and right.id == "__name__"
      and isinstance(left, ast.Constant)
      and left.value == "__main__"
  )


def _iter_active_nodes(node: ast.AST):
  """Yields AST nodes in active control flow, skipping nested defs and classes."""
  stack = [node]
  while stack:
    cur = stack.pop()
    yield cur
    if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
      continue
    stack.extend(ast.iter_child_nodes(cur))


def _has_unittest_main_entrypoint(tree: ast.Module) -> bool:
  """Returns True when a top-level __main__ guard invokes unittest.main()."""
  for node in tree.body:
    if not isinstance(node, ast.If) or not _is_main_guard(node):
      continue
    for stmt in node.body:
      for sub in _iter_active_nodes(stmt):
        if (
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Attribute)
            and isinstance(sub.func.value, ast.Name)
            and sub.func.value.id == "unittest"
            and sub.func.attr == "main"
        ):
          return True
  return False


class TestMakeTestDiscovery(unittest.TestCase):
  """Validates automatic unittest discovery parity, AST TestCase completeness, and Makefile wiring (GH-205)."""

  def test_unittest_discovery_matches_filesystem_witness(self):
    """Independent os.listdir witness matches unittest.TestLoader().discover N of N modules."""
    test_files = _list_test_files(TESTS_DIR)
    self.assertGreaterEqual(
        len(test_files),
        21,
        f"Expected at least 21 test_*.py files in {TESTS_DIR}, found {len(test_files)}",
    )
    expected_modules = [os.path.splitext(fname)[0] for fname in test_files]

    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=TESTS_DIR, pattern="test_*.py")
    self.assertEqual(
        loader.errors,
        [],
        f"unittest.TestLoader().discover reported errors: {loader.errors}",
    )

    counts_by_module = _collect_discovered_module_counts(suite)
    self.assertEqual(
        sorted(counts_by_module.keys()),
        expected_modules,
        "Discovered modules do not match N of N test_*.py files on disk",
    )
    for mod_name in expected_modules:
      self.assertGreater(
          counts_by_module.get(mod_name, 0),
          0,
          f"Discovered module '{mod_name}' produced zero test cases",
      )

  def test_all_test_files_wrap_tests_in_unittest_testcase(self):
    """Every tests/test_*.py file wraps tests in unittest.TestCase with zero standalone def test_* functions."""
    test_files = _list_test_files(TESTS_DIR)
    self.assertGreaterEqual(len(test_files), 21)

    for fname in test_files:
      fpath = os.path.join(TESTS_DIR, fname)
      with open(fpath, "r", encoding="utf-8") as f:
        source = f.read()
      tree = ast.parse(source, filename=fpath)

      standalone_test_funcs = [
          node.name
          for node in tree.body
          if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
          and node.name.startswith("test_")
      ]
      self.assertEqual(
          standalone_test_funcs,
          [],
          f"{fname} contains standalone test_* functions outside unittest.TestCase: {standalone_test_funcs}",
      )

      known_testcase_classes = {"TestCase"}
      testcase_classes: list[ast.ClassDef] = []
      non_testcase_test_methods: list[str] = []
      for node in tree.body:
        if not isinstance(node, ast.ClassDef):
          continue
        if any(_is_testcase_base(base, known_testcase_classes) for base in node.bases):
          known_testcase_classes.add(node.name)
          testcase_classes.append(node)
        else:
          for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_"):
              non_testcase_test_methods.append(f"{node.name}.{item.name}")

      self.assertEqual(
          non_testcase_test_methods,
          [],
          f"{fname} defines test_* methods outside unittest.TestCase: {non_testcase_test_methods}",
      )
      self.assertGreaterEqual(
          len(testcase_classes),
          1,
          f"{fname} must define at least one unittest.TestCase subclass",
      )

      testcase_method_count = sum(
          1
          for cls in testcase_classes
          for item in cls.body
          if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
          and item.name.startswith("test_")
      )
      self.assertGreaterEqual(
          testcase_method_count,
          1,
          f"{fname} TestCase subclasses define zero test_* methods",
      )
      self.assertTrue(
          _has_unittest_main_entrypoint(tree),
          f"{fname} must invoke unittest.main() inside a top-level if __name__ == '__main__' guard",
      )

  def test_ast_main_guard_falsification_rejects_decoys_and_accepts_real_guards(self):
    """AST __main__ check rejects comment/string/unused-def decoys and accepts real unittest.main() calls."""
    comment_decoy = (
        "import unittest\n"
        'DOC = "unittest.main()"\n'
        "# if __name__ == '__main__': unittest.main()\n"
    )
    self.assertFalse(_has_unittest_main_entrypoint(ast.parse(comment_decoy)))

    custom_runner = (
        "import unittest\n"
        "def run(): pass\n"
        'if __name__ == "__main__":\n'
        '  msg = "unittest.main()"\n'
        "  run()\n"
    )
    self.assertFalse(_has_unittest_main_entrypoint(ast.parse(custom_runner)))

    nested_def_decoy = (
        "import unittest\n"
        'if __name__ == "__main__":\n'
        "  def unused():\n"
        "    unittest.main()\n"
    )
    self.assertFalse(_has_unittest_main_entrypoint(ast.parse(nested_def_decoy)))

    self_path = os.path.abspath(__file__)
    with open(self_path, "r", encoding="utf-8") as f:
      self_source = f.read()
    stripped_self = "\n".join(
        line
        for line in self_source.splitlines()
        if line not in ('if __name__ == "__main__":', "  unittest.main()")
    )
    self.assertFalse(_has_unittest_main_entrypoint(ast.parse(stripped_self)))

    reversed_guard = 'import unittest\nif "__main__" == __name__:\n  unittest.main()\n'
    self.assertTrue(_has_unittest_main_entrypoint(ast.parse(reversed_guard)))

    nested_ctrl = (
        "import sys, unittest\n"
        'if __name__ == "__main__":\n'
        '  if "-x" in sys.argv:\n'
        "    pass\n"
        "  unittest.main(verbosity=2)\n"
    )
    self.assertTrue(_has_unittest_main_entrypoint(ast.parse(nested_ctrl)))

  def test_makefile_discovers_unregistered_passing_test_without_makefile_edits(self):
    """Hermetic make test TESTS_DIR=<tmp> runs an unregistered passing suite after test-static and before budget gates."""
    makefile_path = os.path.join(REPO_ROOT, "Makefile")
    with tempfile.TemporaryDirectory() as tmp_root:
      tmp_tests = os.path.join(tmp_root, "tests")
      os.makedirs(tmp_tests, exist_ok=True)
      stub_venv = _create_stub_semgrep_venv(tmp_root)
      marker_path = os.path.join(tmp_tests, "pass_marker.txt")
      test_file = os.path.join(tmp_tests, "test_unregistered_pass.py")
      with open(test_file, "w", encoding="utf-8") as f:
        f.write(
            '"""Hermetic unregistered passing test fixture (GH-205)."""\n\n'
            "import unittest\n\n\n"
            "class TestUnregisteredPass(unittest.TestCase):\n"
            '  """Writes a marker file and passes."""\n\n'
            "  def test_unregistered_pass(self):\n"
            f"    with open({marker_path!r}, 'w', encoding='utf-8') as out:\n"
            "      out.write('passed\\n')\n"
            "    print('UNREGISTERED_DISCOVERY_PASS_MARKER', flush=True)\n"
            "    self.assertTrue(True)\n"
        )

      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test",
              f"TESTS_DIR={tmp_tests}",
              f"VENV_DIR={stub_venv}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"Expected make test exit 0, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertTrue(
          os.path.isfile(marker_path),
          "Unregistered test_unregistered_pass.py was not executed by make test",
      )
      with open(marker_path, "r", encoding="utf-8") as f:
        self.assertEqual(f.read().strip(), "passed")

      expected_order = [
          "Running structural AST scrubber...",
          "Running pre-flight structural static analysis...",
          "UNREGISTERED_DISCOVERY_PASS_MARKER",
          "Testing file structure and skill context budget...",
          "All tests passed.",
      ]
      positions = []
      for token in expected_order:
        self.assertIn(
            token,
            proc.stdout,
            f"Missing expected output '{token}' in make test stdout:\n{proc.stdout}",
        )
        positions.append(proc.stdout.index(token))
      self.assertEqual(
          positions,
          sorted(positions),
          f"Unexpected stage order in make test stdout:\n{proc.stdout}",
      )

  def test_makefile_fails_with_scar_test_09_on_unregistered_failing_test(self):
    """Hermetic make test TESTS_DIR=<tmp> fails with Vector 4 Reflex exit 2 ([SCAR-ID: TEST-0009]) on an unregistered failing suite."""
    makefile_path = os.path.join(REPO_ROOT, "Makefile")
    with tempfile.TemporaryDirectory() as tmp_root:
      tmp_tests = os.path.join(tmp_root, "tests")
      os.makedirs(tmp_tests, exist_ok=True)
      stub_venv = _create_stub_semgrep_venv(tmp_root)
      marker_path = os.path.join(tmp_tests, "fail_marker.txt")
      test_file = os.path.join(tmp_tests, "test_unregistered_fail.py")
      with open(test_file, "w", encoding="utf-8") as f:
        f.write(
            '"""Hermetic unregistered failing test fixture (GH-205)."""\n\n'
            "import unittest\n\n\n"
            "class TestUnregisteredFail(unittest.TestCase):\n"
            '  """Writes a marker file and fails deliberately."""\n\n'
            "  def test_unregistered_fail(self):\n"
            f"    with open({marker_path!r}, 'w', encoding='utf-8') as out:\n"
            "      out.write('ran_fail\\n')\n"
            "    self.fail('intentional discovery failure for GH-205')\n"
        )

      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test",
              f"TESTS_DIR={tmp_tests}",
              f"VENV_DIR={stub_venv}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          2,
          f"Expected make test exit 2, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertTrue(
          os.path.isfile(marker_path),
          "Unregistered test_unregistered_fail.py was not executed by make test",
      )
      self.assertIn("[SCAR-ID: TEST-0009]", proc.stderr)
      self.assertIn("TEST_DISCOVERY_SUITE_FAILED", proc.stderr)
      self.assertNotIn("Testing file structure and skill context budget...", proc.stdout)

  def test_makefile_test_mcp_runs_unittest_verbose_fail_fast(self):
    """Hermetic make test-mcp TESTS_DIR=<tmp> runs unittest with verbose per-method output (GH-216)."""
    makefile_path = os.path.join(REPO_ROOT, "Makefile")
    with tempfile.TemporaryDirectory() as tmp_tests:
      test_file = os.path.join(tmp_tests, "test_mcp_server.py")
      with open(test_file, "w", encoding="utf-8") as f:
        f.write(
            '"""Hermetic passing MCP fixture (GH-216)."""\n\n'
            "import unittest\n\n\n"
            "class TestHermeticMcpPass(unittest.TestCase):\n"
            '  """Two passing methods."""\n\n'
            "  def test_alpha(self):\n"
            "    self.assertEqual(1 + 1, 2)\n\n"
            "  def test_beta(self):\n"
            "    self.assertTrue(True)\n\n\n"
            'if __name__ == "__main__":\n'
            "  unittest.main()\n"
        )

      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test-mcp",
              f"TESTS_DIR={tmp_tests}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      combined = proc.stdout + "\n" + proc.stderr
      self.assertEqual(
          proc.returncode,
          0,
          f"Expected make test-mcp exit 0, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertIn("test_alpha", combined)
      self.assertIn("test_beta", combined)
      self.assertIn("... ok", combined)
      self.assertIn("Ran 2 tests", combined)

  def test_makefile_test_mcp_fails_fast_with_scar_git_25_reflex(self):
    """Hermetic make test-mcp stops on first failure (-f) and emits SCAR-GIT-0025 exit 2 (GH-216)."""
    makefile_path = os.path.join(REPO_ROOT, "Makefile")
    with tempfile.TemporaryDirectory() as tmp_tests:
      first_marker = os.path.join(tmp_tests, "first_ran.txt")
      after_marker = os.path.join(tmp_tests, "after_ran.txt")
      test_file = os.path.join(tmp_tests, "test_mcp_server.py")
      with open(test_file, "w", encoding="utf-8") as f:
        f.write(
            '"""Hermetic fail-fast MCP fixture (GH-216)."""\n\n'
            "import unittest\n\n\n"
            "class TestHermeticMcpFailFast(unittest.TestCase):\n"
            '  """Verifies -f halts after test_01_fail."""\n\n'
            "  def test_01_fail(self):\n"
            f"    with open({first_marker!r}, 'w', encoding='utf-8') as out:\n"
            "      out.write('ran\\n')\n"
            "    self.fail('deliberate fail-fast check for GH-216')\n\n"
            "  def test_02_after(self):\n"
            f"    with open({after_marker!r}, 'w', encoding='utf-8') as out:\n"
            "      out.write('ran\\n')\n\n\n"
            'if __name__ == "__main__":\n'
            "  unittest.main()\n"
        )

      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test-mcp",
              f"TESTS_DIR={tmp_tests}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          2,
          f"Expected make test-mcp exit 2, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertTrue(
          os.path.isfile(first_marker),
          "test_01_fail did not run inside make test-mcp",
      )
      self.assertFalse(
          os.path.isfile(after_marker),
          "test_02_after ran despite -f fail-fast flag",
      )
      self.assertIn("FAIL: test_01_fail", proc.stderr)
      self.assertIn("Ran 1 test", proc.stderr)
      self.assertIn("[SCAR-ID: GIT-0025]", proc.stderr)
      self.assertIn("MCP_SERVER_SUITE_FAILED", proc.stderr)
      self.assertIn("-m unittest -v -f", proc.stderr)

  def test_ci_workflow_runs_mcp_tests_via_unittest_runner(self):
    """Verifies .github/workflows/ci.yml delegates tests/test_mcp_server.py to sharded make test-shard with full 1/N..N/N coverage (GH-216, GH-549, GH-640, GH-711)."""
    from pathlib import Path
    from lib.test_runner import ShardSpec, discover_test_modules, select_shard_modules

    ci_path = os.path.join(REPO_ROOT, ".github", "workflows", "ci.yml")
    with open(ci_path, "r", encoding="utf-8") as f:
      ci_text = f.read()
    self.assertIn(
        'make test-shard PYTHON="$PWD/.venv/bin/python" SHARD="${{ matrix.shard }}/6" TIMINGS=10',
        ci_text,
    )
    self.assertRegex(
        ci_text, r"(?m)^\s*shard:\s*\[1,\s*2,\s*3,\s*4,\s*5,\s*6\]\s*$"
    )
    self.assertNotIn(
        "tests/test_mcp_server.py",
        ci_text,
    )
    mcp_path = Path(TESTS_DIR, "test_mcp_server.py").resolve()
    self.assertTrue(mcp_path.is_file())

    discovered = discover_test_modules(
        TESTS_DIR, excludes=("test_static_analysis.py",)
    )
    shard_assignments = [
        select_shard_modules(discovered, ShardSpec(index=idx, total=6))
        for idx in range(1, 7)
    ]
    mcp_hits = sum(
        1 for shard in shard_assignments if mcp_path in shard
    )
    self.assertEqual(
        mcp_hits,
        1,
        "tests/test_mcp_server.py must be executed by exactly one shard across 1/6..6/6",
    )

  def test_mcp_server_module_has_discrete_testcase_methods_without_premature_banner(self):
    """Verifies tests/test_mcp_server.py splits run_test() into discrete TestMcpServer methods (GH-216)."""
    mcp_test_path = os.path.join(TESTS_DIR, "test_mcp_server.py")
    with open(mcp_test_path, "r", encoding="utf-8") as f:
      source = f.read()
    tree = ast.parse(source, filename=mcp_test_path)

    top_level_funcs = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    self.assertNotIn("run_test", top_level_funcs)

    banner_literals = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and "All MCP Server test cases passed." in node.value
    ]
    self.assertEqual(
        banner_literals,
        [],
        f"Premature banner string still present: {banner_literals}",
    )

    test_mcp_server_cls = next(
        (
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "TestMcpServer"
        ),
        None,
    )
    self.assertIsNotNone(test_mcp_server_cls, "Missing TestMcpServer class")

    discrete_methods = [
        item.name
        for item in test_mcp_server_cls.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
        and item.name.startswith("test_")
    ]
    self.assertGreaterEqual(
        len(discrete_methods),
        8,
        f"Expected >= 8 discrete test_* methods on TestMcpServer, found {discrete_methods}",
    )

    raw_asserts = [
        node
        for node in ast.walk(test_mcp_server_cls)
        if isinstance(node, ast.Assert)
    ]
    self.assertEqual(
        raw_asserts,
        [],
        f"Found {len(raw_asserts)} raw assert statements inside TestMcpServer",
    )

    import tests.test_mcp_server as mcp_test_mod

    mcp_test_mod = importlib.reload(mcp_test_mod)
    loader = unittest.TestLoader()
    loaded_suite = loader.loadTestsFromModule(mcp_test_mod)

    methods_by_class: dict[str, list[str]] = {}

    def _walk_suite(suite: unittest.TestSuite):
      for item in suite:
        if isinstance(item, unittest.TestSuite):
          _walk_suite(item)
        else:
          cls_name = item.__class__.__name__
          methods_by_class.setdefault(cls_name, []).append(item._testMethodName)

    _walk_suite(loaded_suite)

    self.assertGreaterEqual(
        len(methods_by_class.get("TestMcpServer", [])),
        8,
        f"TestLoader discovered unexpected TestMcpServer methods: {methods_by_class.get('TestMcpServer')}",
    )
    self.assertEqual(
        len(methods_by_class.get("TestMcpDualEraProtocolAndScarsSchema", [])),
        7,
        f"Expected 7 methods on TestMcpDualEraProtocolAndScarsSchema, got {methods_by_class.get('TestMcpDualEraProtocolAndScarsSchema')}",
    )

  def test_makefile_test_disables_terminal_title_for_custom_prefix_tempdir_gh411(
      self,
  ):
    """Hermetic make test sets MAKEFLOW_DISABLE_TERMINAL_TITLE=1 and blocks ancestor PTY writes (GH-411)."""
    makefile_path = os.path.join(REPO_ROOT, "Makefile")
    with tempfile.TemporaryDirectory() as tmp_root:
      tmp_tests = os.path.join(tmp_root, "tests")
      os.makedirs(tmp_tests, exist_ok=True)
      stub_venv = _create_stub_semgrep_venv(tmp_root)
      test_file = os.path.join(tmp_tests, "test_custom_prefix_title_guard.py")
      with open(test_file, "w", encoding="utf-8") as f:
        f.write(
            '"""Hermetic terminal title guard fixture (GH-411)."""\n\n'
            "import os\n"
            "import tempfile\n"
            "import unittest\n"
            "from unittest import mock\n\n"
            "from lib.terminal_title import set_terminal_title\n\n\n"
            "class TestCustomPrefixTitleGuard(unittest.TestCase):\n"
            '  """Verifies Makefile sets MAKEFLOW_DISABLE_TERMINAL_TITLE=1."""\n\n'
            "  def test_custom_prefix_tempdir_never_writes_to_ancestor_pty(self):\n"
            '    self.assertEqual(os.environ.get("MAKEFLOW_DISABLE_TERMINAL_TITLE"), "1")\n'
            '    with tempfile.TemporaryDirectory(prefix="makeflow_custom_guard_") as repo:\n'
            '      with mock.patch("lib.terminal_title.find_ancestor_pty", return_value="/dev/pts/999"), \\\n'
            '           mock.patch("lib.terminal_title._write_escape_to_pty") as mock_write:\n'
            "        ok, applied = set_terminal_title(repo_root=repo)\n"
            "      self.assertFalse(ok)\n"
            '      self.assertEqual(applied, "")\n'
            "      mock_write.assert_not_called()\n"
        )

      clean_env = dict(os.environ)
      clean_env.pop("MAKEFLOW_DISABLE_TERMINAL_TITLE", None)
      clean_env["TERM"] = "xterm-256color"

      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test",
              f"TESTS_DIR={tmp_tests}",
              f"VENV_DIR={stub_venv}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          env=clean_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"Expected make test exit 0 with MAKEFLOW_DISABLE_TERMINAL_TITLE=1, got {proc.returncode}\n"
          f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )

  def test_makefile_test_isolates_global_git_config_and_disables_gpg_signing(
      self,
  ):
    """Hermetic make test isolates host Git config so commits succeed when commit.gpgsign is true (GH-442)."""
    makefile_path = os.path.join(REPO_ROOT, "Makefile")
    poisoned_gitconfig_body = (
        "[commit]\n"
        "\tgpgsign = true\n"
        "[gpg]\n"
        "\tprogram = /nonexistent/makeflow-broken-gpg-signer\n"
    )
    isolated_commit_suite = (
        '"""Hermetic Git config isolation fixture (GH-442)."""\n\n'
        "import os\n"
        "import subprocess\n"
        "import tempfile\n"
        "import unittest\n\n\n"
        "class TestGitConfigIsolation(unittest.TestCase):\n"
        '  """Verifies Makefile TEST_ENV isolates Git config and avoids GPG signing."""\n\n'
        "  def test_temp_git_commit_ignores_host_gpg_signing(self):\n"
        '    self.assertEqual(os.environ.get("GIT_CONFIG_GLOBAL"), "/dev/null")\n'
        '    self.assertEqual(os.environ.get("GIT_CONFIG_NOSYSTEM"), "1")\n'
        "    with tempfile.TemporaryDirectory() as repo:\n"
        '      subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)\n'
        '      subprocess.run(["git", "config", "user.name", "Makeflow Test"], cwd=repo, check=True, capture_output=True)\n'
        '      subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)\n'
        '      with open(os.path.join(repo, "README.md"), "w", encoding="utf-8") as fh:\n'
        '        fh.write("isolated\\n")\n'
        '      subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)\n'
        "      commit_proc = subprocess.run(\n"
        '          ["git", "commit", "-q", "-m", "chore: isolated test commit"],\n'
        "          cwd=repo,\n"
        "          capture_output=True,\n"
        "          text=True,\n"
        "          check=False,\n"
        "      )\n"
        "      self.assertEqual(\n"
        "          commit_proc.returncode,\n"
        "          0,\n"
        '          f"git commit failed under TEST_ENV: {commit_proc.stderr}",\n'
        "      )\n"
        "      head_proc = subprocess.run(\n"
        '          ["git", "rev-parse", "HEAD"],\n'
        "          cwd=repo,\n"
        "          capture_output=True,\n"
        "          text=True,\n"
        "          check=True,\n"
        "      )\n"
        "      self.assertEqual(len(head_proc.stdout.strip()), 40)\n"
        "      gpgsign_proc = subprocess.run(\n"
        '          ["git", "config", "--bool", "--get", "commit.gpgsign"],\n'
        "          cwd=repo,\n"
        "          capture_output=True,\n"
        "          text=True,\n"
        "          check=False,\n"
        "      )\n"
        "      self.assertNotEqual(gpgsign_proc.returncode, 0)\n\n\n"
        'if __name__ == "__main__":\n'
        "  unittest.main()\n"
    )

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "fake_home")
      xdg_git_dir = os.path.join(fake_home, ".config", "git")
      os.makedirs(xdg_git_dir, exist_ok=True)
      with open(
          os.path.join(fake_home, ".gitconfig"), "w", encoding="utf-8"
      ) as fh:
        fh.write(poisoned_gitconfig_body)
      with open(
          os.path.join(xdg_git_dir, "config"), "w", encoding="utf-8"
      ) as fh:
        fh.write(poisoned_gitconfig_body)
      poisoned_gitconfig = os.path.join(tmp_root, "poisoned.gitconfig")
      with open(poisoned_gitconfig, "w", encoding="utf-8") as fh:
        fh.write(poisoned_gitconfig_body)

      env_home_poisoned = dict(os.environ)
      env_home_poisoned.pop("GIT_CONFIG_GLOBAL", None)
      env_home_poisoned.pop("GIT_CONFIG_SYSTEM", None)
      env_home_poisoned.pop("GIT_CONFIG_NOSYSTEM", None)
      env_home_poisoned["HOME"] = fake_home
      env_home_poisoned["XDG_CONFIG_HOME"] = os.path.join(fake_home, ".config")

      # Falsification control: prove unisolated git commit fails under poisoned HOME/.gitconfig.
      control_repo = os.path.join(tmp_root, "control_repo")
      os.makedirs(control_repo, exist_ok=True)
      subprocess.run(
          ["git", "init", "-q"],
          cwd=control_repo,
          env=env_home_poisoned,
          check=True,
          capture_output=True,
      )
      subprocess.run(
          ["git", "config", "user.name", "Makeflow Test"],
          cwd=control_repo,
          env=env_home_poisoned,
          check=True,
          capture_output=True,
      )
      subprocess.run(
          ["git", "config", "user.email", "test@example.com"],
          cwd=control_repo,
          env=env_home_poisoned,
          check=True,
          capture_output=True,
      )
      with open(
          os.path.join(control_repo, "README.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("control\n")
      subprocess.run(
          ["git", "add", "README.md"],
          cwd=control_repo,
          env=env_home_poisoned,
          check=True,
          capture_output=True,
      )
      control_commit = subprocess.run(
          ["git", "commit", "-q", "-m", "chore: unisolated control commit"],
          cwd=control_repo,
          env=env_home_poisoned,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertNotEqual(
          control_commit.returncode,
          0,
          "Expected unisolated git commit to fail when host ~/.gitconfig sets commit.gpgsign=true with broken gpg.program",
      )

      # Case 1: make test-mcp isolates poisoned HOME/.gitconfig when GIT_CONFIG_GLOBAL is unset.
      tmp_tests_mcp = os.path.join(tmp_root, "tests_mcp")
      os.makedirs(tmp_tests_mcp, exist_ok=True)
      with open(
          os.path.join(tmp_tests_mcp, "test_mcp_server.py"),
          "w",
          encoding="utf-8",
      ) as fh:
        fh.write(isolated_commit_suite)

      proc_mcp = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test-mcp",
              f"TESTS_DIR={tmp_tests_mcp}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          env=env_home_poisoned,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc_mcp.returncode,
          0,
          f"Expected make test-mcp exit 0 with poisoned HOME/.gitconfig, got {proc_mcp.returncode}\n"
          f"STDOUT:\n{proc_mcp.stdout}\nSTDERR:\n{proc_mcp.stderr}",
      )

      # Case 2: make test overrides caller GIT_CONFIG_GLOBAL, GIT_CONFIG_SYSTEM, and GIT_CONFIG_NOSYSTEM.
      tmp_tests_all = os.path.join(tmp_root, "tests_all")
      os.makedirs(tmp_tests_all, exist_ok=True)
      stub_venv = _create_stub_semgrep_venv(tmp_root)
      with open(
          os.path.join(tmp_tests_all, "test_git_config_isolation.py"),
          "w",
          encoding="utf-8",
      ) as fh:
        fh.write(isolated_commit_suite)

      env_override_poisoned = dict(os.environ)
      env_override_poisoned["GIT_CONFIG_GLOBAL"] = poisoned_gitconfig
      env_override_poisoned["GIT_CONFIG_SYSTEM"] = poisoned_gitconfig
      env_override_poisoned["GIT_CONFIG_NOSYSTEM"] = "0"

      proc_all = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test",
              f"TESTS_DIR={tmp_tests_all}",
              f"VENV_DIR={stub_venv}",
              f"PYTHON={sys.executable}",
          ],
          cwd=REPO_ROOT,
          env=env_override_poisoned,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc_all.returncode,
          0,
          f"Expected make test exit 0 with poisoned GIT_CONFIG_GLOBAL/SYSTEM, got {proc_all.returncode}\n"
          f"STDOUT:\n{proc_all.stdout}\nSTDERR:\n{proc_all.stderr}",
      )

  def test_direct_unittest_git_commit_suites_disable_gpg_signing(self):
    """Direct python3 -m unittest runs succeed under poisoned host commit.gpgsign = true (GH-442)."""
    poisoned_gitconfig_body = (
        "[commit]\n"
        "\tgpgsign = true\n"
        "[gpg]\n"
        "\tprogram = /nonexistent/makeflow-broken-gpg-signer\n"
    )
    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "fake_home")
      xdg_git_dir = os.path.join(fake_home, ".config", "git")
      os.makedirs(xdg_git_dir, exist_ok=True)
      with open(
          os.path.join(fake_home, ".gitconfig"), "w", encoding="utf-8"
      ) as fh:
        fh.write(poisoned_gitconfig_body)
      with open(
          os.path.join(xdg_git_dir, "config"), "w", encoding="utf-8"
      ) as fh:
        fh.write(poisoned_gitconfig_body)

      env_home_poisoned = dict(os.environ)
      env_home_poisoned.pop("GIT_CONFIG_GLOBAL", None)
      env_home_poisoned.pop("GIT_CONFIG_SYSTEM", None)
      env_home_poisoned.pop("GIT_CONFIG_NOSYSTEM", None)
      env_home_poisoned["HOME"] = fake_home
      env_home_poisoned["XDG_CONFIG_HOME"] = os.path.join(fake_home, ".config")
      env_home_poisoned["MAKEFLOW_DISABLE_TERMINAL_TITLE"] = "1"

      for suite_rel in (
          "tests/test_workspace_mutex.py",
          "tests/test_git_ancestry.py",
      ):
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "-v", "-f", suite_rel],
            cwd=REPO_ROOT,
            env=env_home_poisoned,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Direct unittest run of {suite_rel} failed under poisoned host ~/.gitconfig "
            f"(exit {proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    missing_isolation = []
    for fname in _list_test_files(TESTS_DIR):
      fpath = os.path.join(TESTS_DIR, fname)
      with open(fpath, "r", encoding="utf-8") as fh:
        content = fh.read()
      sets_test_git_identity = (
          "user.email" in content or "GIT_COMMITTER_EMAIL" in content
      )
      disables_signing_or_global = (
          "commit.gpgsign" in content or "GIT_CONFIG_GLOBAL" in content
      )
      if sets_test_git_identity and not disables_signing_or_global:
        missing_isolation.append(fname)
    self.assertEqual(
        missing_isolation,
        [],
        f"Test suites configuring temporary Git identity must disable commit.gpgsign or isolate GIT_CONFIG_GLOBAL: {missing_isolation}",
    )


class TestMakefileTestShardTarget(unittest.TestCase):
  """Hermetic tests for Makefile test-shard target and SHARD/TIMINGS wiring (GH-640)."""

  def test_makefile_test_shard_runs_partition_with_timings_and_test_env(self):
    """make test-shard executes only the requested shard with TEST_ENV and --timings without static gates (GH-640)."""
    makefile_path = os.path.join(REPO_ROOT, "Makefile")
    with tempfile.TemporaryDirectory() as tmp_tests:
      alpha_marker = os.path.join(tmp_tests, "alpha.txt")
      beta_marker = os.path.join(tmp_tests, "beta.txt")
      alpha_file = os.path.join(tmp_tests, "test_shard_alpha.py")
      beta_file = os.path.join(tmp_tests, "test_shard_beta.py")

      with open(alpha_file, "w", encoding="utf-8") as fh:
        fh.write(
            '"""Larger shard fixture (GH-640)."""\n'
            + ("# padding line to ensure deterministic size ordering\n" * 10)
            + "import os\nimport unittest\n\n\n"
            + "class TestShardAlpha(unittest.TestCase):\n"
            + '  """Verifies TEST_ENV and writes marker."""\n\n'
            + "  def test_alpha(self):\n"
            + '    self.assertEqual(os.environ.get("MAKEFLOW_DISABLE_TERMINAL_TITLE"), "1")\n'
            + '    self.assertEqual(os.environ.get("GIT_CONFIG_GLOBAL"), "/dev/null")\n'
            + '    self.assertEqual(os.environ.get("GIT_CONFIG_NOSYSTEM"), "1")\n'
            + f"    with open({alpha_marker!r}, 'w', encoding='utf-8') as out:\n"
            + "      out.write('alpha\\n')\n"
        )
      with open(beta_file, "w", encoding="utf-8") as fh:
        fh.write(
            '"""Smaller shard fixture (GH-640)."""\n'
            "import os\nimport unittest\n\n\n"
            "class TestShardBeta(unittest.TestCase):\n"
            '  """Verifies TEST_ENV and writes marker."""\n\n'
            "  def test_beta(self):\n"
            '    self.assertEqual(os.environ.get("MAKEFLOW_DISABLE_TERMINAL_TITLE"), "1")\n'
            '    self.assertEqual(os.environ.get("GIT_CONFIG_GLOBAL"), "/dev/null")\n'
            '    self.assertEqual(os.environ.get("GIT_CONFIG_NOSYSTEM"), "1")\n'
            f"    with open({beta_marker!r}, 'w', encoding='utf-8') as out:\n"
            "      out.write('beta\\n')\n"
        )

      clean_env = dict(os.environ)
      clean_env.pop("MAKEFLOW_DISABLE_TERMINAL_TITLE", None)
      clean_env.pop("GIT_CONFIG_GLOBAL", None)
      clean_env.pop("GIT_CONFIG_NOSYSTEM", None)

      proc1 = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test-shard",
              f"TESTS_DIR={tmp_tests}",
              f"PYTHON={sys.executable}",
              "JOBS=1",
              "SHARD=1/2",
              "TIMINGS=5",
          ],
          cwd=REPO_ROOT,
          env=clean_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc1.returncode,
          0,
          f"Expected make test-shard 1/2 exit 0, got {proc1.returncode}\nSTDOUT:\n{proc1.stdout}\nSTDERR:\n{proc1.stderr}",
      )
      self.assertTrue(os.path.isfile(alpha_marker))
      self.assertFalse(os.path.isfile(beta_marker))
      self.assertIn("Slowest 1 module(s):", proc1.stdout)
      self.assertNotIn("Running structural AST scrubber...", proc1.stdout)
      self.assertNotIn("Checking generated API docs parity", proc1.stdout)
      os.remove(alpha_marker)

      proc2 = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test-shard",
              f"TESTS_DIR={tmp_tests}",
              f"PYTHON={sys.executable}",
              "JOBS=1",
              "SHARD=2/2",
              "TIMINGS=5",
          ],
          cwd=REPO_ROOT,
          env=clean_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc2.returncode,
          0,
          f"Expected make test-shard 2/2 exit 0, got {proc2.returncode}\nSTDOUT:\n{proc2.stdout}\nSTDERR:\n{proc2.stderr}",
      )
      self.assertFalse(os.path.isfile(alpha_marker))
      self.assertTrue(os.path.isfile(beta_marker))
      self.assertIn("Slowest 1 module(s):", proc2.stdout)

  def test_makefile_test_shard_emits_scar_test_09_on_failure(self):
    """make test-shard exits with code 2 and [SCAR-ID: TEST-0009] when a shard test fails (GH-640)."""
    makefile_path = os.path.join(REPO_ROOT, "Makefile")
    with tempfile.TemporaryDirectory() as tmp_tests:
      fail_file = os.path.join(tmp_tests, "test_shard_fail.py")
      with open(fail_file, "w", encoding="utf-8") as fh:
        fh.write(
            '"""Failing shard fixture (GH-640)."""\n'
            "import unittest\n\n\n"
            "class TestShardFail(unittest.TestCase):\n"
            '  """Fails deliberately."""\n\n'
            "  def test_fail(self):\n"
            "    self.fail('intentional shard failure for GH-640')\n"
        )

      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test-shard",
              f"TESTS_DIR={tmp_tests}",
              f"PYTHON={sys.executable}",
              "JOBS=1",
              "SHARD=1/1",
              "TIMINGS=5",
          ],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          2,
          f"Expected make test-shard exit 2, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertIn("[SCAR-ID: TEST-0009]", proc.stderr)
      self.assertIn("TEST_DISCOVERY_SUITE_FAILED", proc.stderr)

  def test_makefile_test_shard_scrubs_makeflags_for_nested_make(self):
    """make test-shard clears MAKEFLAGS so nested make calls do not inherit SHARD (GH-640)."""
    makefile_path = os.path.join(REPO_ROOT, "Makefile")
    with tempfile.TemporaryDirectory() as tmp_tests:
      outer_alpha = os.path.join(tmp_tests, "test_outer_alpha.py")
      outer_beta = os.path.join(tmp_tests, "test_outer_beta.py")
      nested_dir = os.path.join(tmp_tests, "nested")
      os.makedirs(nested_dir)
      nested_marker = os.path.join(nested_dir, "nested_ran.txt")
      nested_test = os.path.join(nested_dir, "test_nested_single.py")

      with open(nested_test, "w", encoding="utf-8") as fh:
        fh.write(
            '"""Single-module nested suite fixture (GH-640)."""\n'
            "import unittest\n\n\n"
            "class TestNestedSingle(unittest.TestCase):\n"
            '  """Writes a marker when executed."""\n\n'
            "  def test_writes_marker(self):\n"
            f"    with open({nested_marker!r}, 'w', encoding='utf-8') as out:\n"
            "      out.write('ran\\n')\n"
        )
      with open(outer_alpha, "w", encoding="utf-8") as fh:
        fh.write(
            '"""Padding module so nested test runs on SHARD=2/2 (GH-640)."""\n'
            + ("# padding line to ensure deterministic size ordering\n" * 40)
            + "import unittest\n\n\n"
            + "class TestOuterAlpha(unittest.TestCase):\n"
            '  """No-op shard 1 module."""\n\n'
            "  def test_noop(self):\n"
            "    self.assertTrue(True)\n"
        )
      with open(outer_beta, "w", encoding="utf-8") as fh:
        fh.write(
            '"""Spawns nested make test-shard without SHARD (GH-640)."""\n'
            "import os\nimport subprocess\nimport sys\nimport unittest\n\n\n"
            "class TestOuterBeta(unittest.TestCase):\n"
            '  """Verifies MAKEFLAGS are scrubbed and nested single-module make runs."""\n\n'
            "  def test_nested_make_runs_all_modules(self):\n"
            '    self.assertFalse(os.environ.get("MAKEFLAGS"))\n'
            '    self.assertFalse(os.environ.get("MFLAGS"))\n'
            '    self.assertFalse(os.environ.get("GNUMAKEFLAGS"))\n'
            "    proc = subprocess.run(\n"
            f"        ['make', '-s', '-f', {makefile_path!r}, 'test-shard',\n"
            f"         'TESTS_DIR=' + {nested_dir!r}, 'PYTHON=' + sys.executable, 'JOBS=1'],\n"
            f"        cwd={REPO_ROOT!r},\n"
            "        capture_output=True,\n"
            "        text=True,\n"
            "        check=False,\n"
            "    )\n"
            "    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)\n"
            f"    self.assertTrue(os.path.isfile({nested_marker!r}), proc.stdout + proc.stderr)\n"
        )

      proc = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              makefile_path,
              "test-shard",
              f"TESTS_DIR={tmp_tests}",
              f"PYTHON={sys.executable}",
              "JOBS=1",
              "SHARD=2/2",
              "TIMINGS=5",
          ],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"Expected make test-shard 2/2 exit 0, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertTrue(os.path.isfile(nested_marker))


if __name__ == "__main__":
  unittest.main()

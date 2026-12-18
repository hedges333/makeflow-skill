#!/usr/bin/env python3
"""Hermetic cold-import and acyclicity regression tests (GH-547)."""

import ast
import concurrent.futures
import glob
import os
import subprocess
import sys
import tempfile
from typing import Dict, Iterator, List, Sequence, Set, Tuple
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TESTS_DIR = os.path.join(_REPO_ROOT, "tests")
_LIB_DIR = os.path.join(_REPO_ROOT, "lib")

_PASSTHROUGH_ENV_KEYS = (
    "PATH",
    "HOME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "VIRTUAL_ENV",
    "PYTHONHOME",
    "SYSTEMROOT",
    "COMSPEC",
    "LD_LIBRARY_PATH",
    "DYLD_LIBRARY_PATH",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)

_CORE_LIB_MODULES = (
    "lib.active_state",
    "lib.config",
    "lib.config.defaults",
    "lib.config.paths",
    "lib.forges",
    "lib.forges.github",
    "lib.forges.pure_git",
    "lib.forges.registry",
    "lib.trackers",
    "lib.trackers.github",
    "lib.trackers.local",
    "lib.trackers.registry",
    "lib.ticket_state",
)


def _isolated_import_env() -> Dict[str, str]:
  """Builds a minimal allowlisted environment for cold-import subprocesses."""
  env: Dict[str, str] = {}
  for key in _PASSTHROUGH_ENV_KEYS:
    value = os.environ.get(key)
    if value is not None:
      env[key] = value
  env["PYTHONDONTWRITEBYTECODE"] = "1"
  env["MAKEFLOW_DISABLE_TERMINAL_TITLE"] = "1"
  env["GIT_CONFIG_GLOBAL"] = os.devnull
  env["GIT_CONFIG_NOSYSTEM"] = "1"
  return env


def _run_cold_python(
    code: str, extra_args: Tuple[str, ...] = ()
) -> subprocess.CompletedProcess:
  """Executes Python code in a fresh isolated subprocess with drained pipes."""
  return subprocess.run(
      [sys.executable, "-c", code, *extra_args],
      cwd=_REPO_ROOT,
      env=_isolated_import_env(),
      capture_output=True,
      text=True,
      timeout=30,
      check=False,
  )


def _top_level_component(module_name: str) -> str:
  """Returns the top-level package or module under lib (for example lib.config)."""
  parts = module_name.split(".")
  return ".".join(parts[:2]) if len(parts) >= 2 else module_name


def _is_type_checking_guard(test_node: ast.expr) -> bool:
  """Returns True when an if-guard tests TYPE_CHECKING or typing.TYPE_CHECKING."""
  if isinstance(test_node, ast.Name):
    return test_node.id == "TYPE_CHECKING"
  if isinstance(test_node, ast.Attribute):
    return test_node.attr == "TYPE_CHECKING"
  return False


def _iter_import_time_nodes(
    stmts: Sequence[ast.stmt],
) -> Iterator[ast.stmt]:
  """Yields Import and ImportFrom nodes reachable at module import time.

  Recurses into top-level control-flow blocks (if, try, with, for, while,
  match) while skipping ``if TYPE_CHECKING:`` branches and never descending
  into function or class definitions.
  """
  try_star_cls = getattr(ast, "TryStar", None)
  match_cls = getattr(ast, "Match", None)
  for stmt in stmts:
    if isinstance(stmt, (ast.Import, ast.ImportFrom)):
      yield stmt
    elif isinstance(stmt, ast.If):
      if not _is_type_checking_guard(stmt.test):
        yield from _iter_import_time_nodes(stmt.body)
      yield from _iter_import_time_nodes(stmt.orelse)
    elif isinstance(stmt, ast.Try) or (
        try_star_cls is not None and isinstance(stmt, try_star_cls)
    ):
      yield from _iter_import_time_nodes(stmt.body)
      for handler in stmt.handlers:
        yield from _iter_import_time_nodes(handler.body)
      yield from _iter_import_time_nodes(stmt.orelse)
      yield from _iter_import_time_nodes(stmt.finalbody)
    elif isinstance(stmt, (ast.With, ast.For, ast.While)):
      yield from _iter_import_time_nodes(stmt.body)
      orelse = getattr(stmt, "orelse", ())
      if orelse:
        yield from _iter_import_time_nodes(orelse)
    elif match_cls is not None and isinstance(stmt, match_cls):
      for case in stmt.cases:
        yield from _iter_import_time_nodes(case.body)


def _resolve_import_from_targets(
    mod_name: str,
    is_package: bool,
    node: ast.ImportFrom,
    modules: Dict[str, str],
) -> Set[str]:
  """Resolves absolute and relative ``from ... import ...`` targets in ``modules``."""
  if node.level == 0:
    base = node.module or ""
  else:
    pkg_parts = mod_name.split(".") if is_package else mod_name.split(".")[:-1]
    ascend = node.level - 1
    if ascend > len(pkg_parts):
      return set()
    prefix = pkg_parts[: len(pkg_parts) - ascend]
    base_parts = prefix + (node.module.split(".") if node.module else [])
    base = ".".join(base_parts)
  if not base:
    return set()

  candidates = [base] + [
      f"{base}.{alias.name}"
      for alias in node.names
      if alias.name != "*"
  ]
  return {
      candidate
      for candidate in candidates
      if candidate in modules and candidate != mod_name
  }


def _build_lib_import_graph(
    root_dir: str = _REPO_ROOT,
    package_dir: str = _LIB_DIR,
) -> Tuple[Dict[str, str], Dict[str, Set[str]]]:
  """Builds the static import-time dependency graph for Python modules under package_dir."""
  modules: Dict[str, str] = {}
  is_package_map: Dict[str, bool] = {}
  for base, _, filenames in os.walk(package_dir):
    for filename in filenames:
      if not filename.endswith(".py"):
        continue
      full_path = os.path.join(base, filename)
      rel_path = os.path.relpath(full_path, root_dir)
      if filename == "__init__.py":
        mod_name = os.path.dirname(rel_path).replace(os.sep, ".")
        is_package_map[mod_name] = True
      else:
        mod_name = rel_path[:-3].replace(os.sep, ".")
        is_package_map[mod_name] = False
      modules[mod_name] = full_path

  edges: Dict[str, Set[str]] = {mod: set() for mod in modules}
  for mod_name, full_path in modules.items():
    with open(full_path, "r", encoding="utf-8") as handle:
      tree = ast.parse(handle.read(), filename=full_path)

    parts = mod_name.split(".")
    if len(parts) > 1:
      parent = ".".join(parts[:-1])
      if parent in modules:
        edges[mod_name].add(parent)

    for node in _iter_import_time_nodes(tree.body):
      if isinstance(node, ast.Import):
        for alias in node.names:
          candidate = alias.name
          while candidate and candidate not in modules:
            candidate = candidate.rsplit(".", 1)[0] if "." in candidate else ""
          if candidate in modules and candidate != mod_name:
            edges[mod_name].add(candidate)
      elif isinstance(node, ast.ImportFrom):
        edges[mod_name].update(
            _resolve_import_from_targets(
                mod_name, is_package_map[mod_name], node, modules
            )
        )

  return modules, edges


def _find_sccs(edges: Dict[str, Set[str]]) -> List[List[str]]:
  """Computes strongly connected components using recursive Tarjan traversal."""
  index_counter = 0
  stack: List[str] = []
  on_stack: Set[str] = set()
  indices: Dict[str, int] = {}
  lowlink: Dict[str, int] = {}
  sccs: List[List[str]] = []

  def _visit(node: str) -> None:
    nonlocal index_counter
    indices[node] = index_counter
    lowlink[node] = index_counter
    index_counter += 1
    stack.append(node)
    on_stack.add(node)

    for neighbor in sorted(edges[node]):
      if neighbor not in indices:
        _visit(neighbor)
        lowlink[node] = min(lowlink[node], lowlink[neighbor])
      elif neighbor in on_stack:
        lowlink[node] = min(lowlink[node], indices[neighbor])

    if lowlink[node] == indices[node]:
      component: List[str] = []
      while True:
        member = stack.pop()
        on_stack.remove(member)
        component.append(member)
        if member == node:
          break
      if len(component) > 1:
        sccs.append(sorted(component))

  for vertex in sorted(edges):
    if vertex not in indices:
      _visit(vertex)

  return sccs


class TestColdImports(unittest.TestCase):
  """Regression tests preventing cold-import circular dependencies (GH-547)."""

  def test_ticket_state_and_config_cold_import_orders_preserve_reexports(
      self,
  ) -> None:
    """GH-547: All cold import orders succeed and preserve TICKET_JSON_FILENAME identity."""
    first_imports = (
        "lib.ticket_state",
        "lib.config",
        "lib.trackers.registry",
        "lib.forges.pure_git",
        "lib.forges.github",
        "lib.active_state",
    )
    script = (
        "import importlib, sys; "
        "sys.path.insert(0, sys.argv[1]); "
        "importlib.import_module(sys.argv[2]); "
        "import lib.active_state as active_state; "
        "import lib.config as config_pkg; "
        "import lib.ticket_state as ticket_state; "
        "assert active_state.TICKET_JSON_FILENAME == '10_ticket.json'; "
        "assert ticket_state.TICKET_JSON_FILENAME == '10_ticket.json'; "
        "assert config_pkg.TICKET_JSON_FILENAME == '10_ticket.json'; "
        "assert active_state.TICKET_JSON_FILENAME is ticket_state.TICKET_JSON_FILENAME; "
        "assert ticket_state.TICKET_JSON_FILENAME is config_pkg.TICKET_JSON_FILENAME; "
        "assert 'TICKET_JSON_FILENAME' in config_pkg.__all__; "
        "assert active_state.TICKET_JSON_FILENAME not in active_state.INTERNAL_STATE_JSON_FILES; "
        "assert active_state.is_state_card_filename(active_state.TICKET_JSON_FILENAME)"
    )

    for first_mod in first_imports:
      with self.subTest(first_import=first_mod):
        proc = _run_cold_python(script, (_REPO_ROOT, first_mod))
        self.assertEqual(
            proc.returncode,
            0,
            f"Cold import starting from {first_mod} failed:\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

  def test_lib_top_level_import_graph_has_no_inter_package_cycles(self) -> None:
    """GH-547: lib/ top-level import graph has zero inter-package cycles and leaf active_state."""
    modules, edges = _build_lib_import_graph()
    self.assertIn("lib.active_state", modules)
    self.assertIn("lib.config", modules)
    self.assertIn("lib.ticket_state", modules)

    # lib/active_state.py must remain a pure leaf with zero upward lib imports.
    active_state_lib_deps = {
        dep for dep in edges["lib.active_state"] if dep != "lib"
    }
    self.assertEqual(
        active_state_lib_deps,
        set(),
        f"lib.active_state must not import other lib modules: {sorted(active_state_lib_deps)}",
    )

    cross_package_cycles = [
        scc
        for scc in _find_sccs(edges)
        if len({_top_level_component(mod) for mod in scc}) > 1
    ]
    self.assertEqual(
        cross_package_cycles,
        [],
        f"Inter-package top-level import cycle(s) detected in lib/: {cross_package_cycles}",
    )

  def test_ast_import_graph_detects_relative_and_conditional_cycles(
      self,
  ) -> None:
    """GH-547: AST graph resolves relative and conditional imports while ignoring lazy and TYPE_CHECKING blocks."""
    with tempfile.TemporaryDirectory(prefix="makeflow_ast_graph_") as tmpdir:
      pkg_root = os.path.join(tmpdir, "lib")
      os.makedirs(os.path.join(pkg_root, "alpha"), exist_ok=True)
      os.makedirs(os.path.join(pkg_root, "beta"), exist_ok=True)

      files = {
          os.path.join(pkg_root, "__init__.py"): "",
          os.path.join(pkg_root, "alpha", "__init__.py"): (
              "from .worker import run\n"
          ),
          os.path.join(pkg_root, "alpha", "worker.py"): (
              "from typing import TYPE_CHECKING\n"
              "if TYPE_CHECKING:\n"
              "  import lib.lazy_only\n"
              "try:\n"
              "  from ..beta import helper\n"
              "except ImportError:\n"
              "  helper = None\n"
              "def run():\n"
              "  import lib.lazy_only\n"
          ),
          os.path.join(pkg_root, "beta", "__init__.py"): "",
          os.path.join(pkg_root, "beta", "helper.py"): (
              "if True:\n"
              "  from ..alpha.worker import run\n"
          ),
          os.path.join(pkg_root, "lazy_only.py"): (
              "from .alpha import worker\n"
          ),
      }
      for file_path, content in files.items():
        with open(file_path, "w", encoding="utf-8") as handle:
          handle.write(content)

      modules, edges = _build_lib_import_graph(
          root_dir=tmpdir, package_dir=pkg_root
      )
      self.assertIn("lib.beta.helper", edges["lib.alpha.worker"])
      self.assertIn("lib.alpha.worker", edges["lib.beta.helper"])
      self.assertNotIn("lib.lazy_only", edges["lib.alpha.worker"])

      cross_package_cycles = [
          scc
          for scc in _find_sccs(edges)
          if len({_top_level_component(mod) for mod in scc}) > 1
      ]
      self.assertEqual(len(cross_package_cycles), 1)
      self.assertIn("lib.alpha.worker", cross_package_cycles[0])
      self.assertIn("lib.beta.helper", cross_package_cycles[0])
      self.assertNotIn("lib.lazy_only", cross_package_cycles[0])
      self.assertIn("lib.lazy_only", modules)

  def test_core_lib_modules_import_cleanly_in_fresh_subprocesses(self) -> None:
    """GH-547: Core lib/ entrypoints import cleanly in isolated Python subprocesses."""
    script = (
        "import importlib, sys; "
        "sys.path.insert(0, sys.argv[1]); "
        "importlib.import_module(sys.argv[2])"
    )

    def _check(mod_name: str) -> Tuple[str, int, str]:
      proc = _run_cold_python(script, (_REPO_ROOT, mod_name))
      return mod_name, proc.returncode, (proc.stderr or proc.stdout).strip()

    max_workers = min(os.cpu_count() or 1, 8)
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=max_workers
    ) as executor:
      results = list(executor.map(_check, _CORE_LIB_MODULES))

    failures = [
        f"{mod_name} (exit {code}):\n{output}"
        for mod_name, code, output in results
        if code != 0
    ]
    self.assertEqual(
        failures,
        [],
        "Core lib/ cold-import failure(s):\n" + "\n---\n".join(failures),
    )

  def test_all_test_modules_import_cleanly_in_fresh_subprocesses(self) -> None:
    """GH-547: Every tests/test_*.py module imports cleanly without alphabetical warm-up."""
    test_paths = sorted(glob.glob(os.path.join(_TESTS_DIR, "test_*.py")))
    module_names = [
        os.path.splitext(os.path.basename(path))[0] for path in test_paths
    ]
    self.assertIn("test_ticket_state", module_names)
    self.assertGreater(len(module_names), 0)

    script = (
        "import importlib, sys; "
        "sys.path.insert(0, sys.argv[1]); "
        "sys.path.insert(1, sys.argv[2]); "
        "importlib.import_module(sys.argv[3])"
    )

    def _check(mod_name: str) -> Tuple[str, int, str]:
      proc = _run_cold_python(script, (_REPO_ROOT, _TESTS_DIR, mod_name))
      return mod_name, proc.returncode, (proc.stderr or proc.stdout).strip()

    max_workers = min(os.cpu_count() or 1, 8)
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=max_workers
    ) as executor:
      results = list(executor.map(_check, module_names))

    failures = [
        f"tests/{mod_name}.py (exit {code}):\n{output}"
        for mod_name, code, output in results
        if code != 0
    ]
    self.assertEqual(
        failures,
        [],
        "Cold-import failure(s) across tests/test_*.py:\n"
        + "\n---\n".join(failures),
    )


if __name__ == "__main__":
  unittest.main()

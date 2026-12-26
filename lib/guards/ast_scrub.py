"""Structural AST scrubber gate (SCAR-AST-0001, SCAR-TEST-0045, SCAR-LANG-PYTHON-ARCH-0003, GH-56, GH-215, GH-693).

Prevents autonomous coding agents from bypassing failing tests by silencing errors
in production code, creating unsafe temporary fixtures in tests, or introducing
PEP 420 namespace packages lacking ``__init__.py``. Enforces deterministic AST
and structural checks that reject:
1. Silent exception handlers (bare except:, broad except Exception: with pass/ellipsis/continue).
2. Trivial fallback returns in broad handlers (return None, {}, [], "", 0, False without logging/re-raising).
3. Production mock leakage (importing unittest.mock, MagicMock, mock, pytest in non-test code).
4. Unsafe temporary test fixtures (mkdtemp, mkstemp, mktemp, NamedTemporaryFile(delete=False),
   and fixed /tmp/ or /var/tmp/ filesystem writes in test files under SCAR-TEST-0045).
5. Python library package directories missing ``__init__.py`` (PEP 420 namespace
   shadowing risk under SCAR-LANG-PYTHON-ARCH-0003).

Emits Vector 4 Reflex recovery directives on stderr with exit code 2.
"""

import argparse
import ast
from dataclasses import dataclass
import os
import re
import subprocess
from typing import List, Optional, Set

from lib.config.agent_paths import safe_abspath, safe_getcwd
from lib.base_script import BaseScript, SilentArgumentParser
from lib.python_files import (
    SKIP_SCAN_DIRS,
    collect_python_files,
    has_ignored_dir_segment,
)
from lib.reflex import REFLEX_EXIT_CODE, emit_reflex

SCAR_ID = "SCAR-AST-0001"
TEMP_FIXTURE_SCAR_ID = "SCAR-TEST-0045"
PACKAGE_INIT_SCAR_ID = "SCAR-LANG-PYTHON-ARCH-0003"
DEFAULT_SCAN_DIRS = ("lib", "scripts", "mcp", "tests")

_NON_PACKAGE_DIR_NAMES = frozenset({
    "scripts",
    "script",
    "tests",
    "test",
    "testing",
    "bin",
    "tools",
    "examples",
    "docs",
    "benchmarks",
})
_SOURCE_CONTAINER_DIR_NAMES = frozenset({"src"})
_NON_PACKAGE_PY_FILES = frozenset({"__init__.py", "conftest.py", "setup.py"})

_FIXED_TMP_PREFIXES = ("/tmp", "/var/tmp")
_FIXED_TMP_SLASH_PREFIXES = ("/tmp/", "/var/tmp/")
_FORBIDDEN_TEMPFILE_FUNCS = frozenset({"mkdtemp", "mkstemp", "mktemp"})
_WRITE_MODE_CHARS = frozenset({"w", "a", "x", "+"})
_PATH_MUTATION_METHODS = frozenset({"write_text", "write_bytes", "mkdir", "touch"})
_SKIP_SCAN_DIRS = SKIP_SCAN_DIRS
_has_ignored_dir_segment = has_ignored_dir_segment

_COMMENT_EXEMPTION_RE = re.compile(
    r"#.*(?:pylint:\s*disable=(?:broad-except|bare-except)|noqa|ast-scrub:\s*(?:ignore|disable)|nosec)",
    re.IGNORECASE,
)

_LOGGING_NAMES = {
    "log",
    "logger",
    "logging",
    "print",
    "warn",
    "warning",
    "error",
    "exception",
    "critical",
    "write",
    "append",
}

_FORBIDDEN_MODULE_PREFIXES = (
    "unittest.mock",
    "mock",
    "pytest",
    "_pytest",
)

_FORBIDDEN_SYMBOLS = {
    "MagicMock",
    "Mock",
    "patch",
    "PropertyMock",
    "AsyncMock",
    "monkeypatch",
}


@dataclass
class Violation:
  """Represents a single structural AST violation."""

  code: str
  file_path: str
  line_number: int
  trigger: str
  rejected: str
  reflex: str
  scar_id: str = SCAR_ID


def is_test_file(filepath: str) -> bool:
  """Determines whether a file path belongs to a test file or test directory.

  Args:
    filepath: Source file path to classify.

  Returns:
    True when the path matches test naming or directory conventions.
  """
  normalized = os.path.normpath(filepath).replace(os.sep, "/")
  basename = os.path.basename(normalized)

  if basename.startswith("test_") or basename.endswith("_test.py"):
    return True

  parts = normalized.split("/")
  for part in parts[:-1]:
    if part in {"test", "tests", "testing"} or part.startswith("test_") or part.endswith("_test"):
      return True

  return False


class AstScrubberVisitor(ast.NodeVisitor):
  """AST Visitor that detects anti-shortcut violations."""

  def __init__(
      self,
      filename: str,
      source_lines: List[str],
      is_test: bool,
  ) -> None:
    """Initializes the AST scrubber visitor for one file.

    Args:
      filename: Source filename reported in violations.
      source_lines: Source file split into lines for exemption checks.
      is_test: True when scanning a test file.
    """
    self.filename = filename
    self.source_lines = source_lines
    self.is_test = is_test
    self.violations: List[Violation] = []

  def _is_line_exempt(self, lineno: int) -> bool:
    if 1 <= lineno <= len(self.source_lines):
      line = self.source_lines[lineno - 1]
      if _COMMENT_EXEMPTION_RE.search(line):
        return True
    return False

  def _is_broad_handler(self, node: ast.ExceptHandler) -> bool:
    if node.type is None:
      return True
    if isinstance(node.type, ast.Name) and node.type.id in {"Exception", "BaseException"}:
      return True
    if isinstance(node.type, ast.Tuple):
      for elt in node.type.elts:
        if isinstance(elt, ast.Name) and elt.id in {"Exception", "BaseException"}:
          return True
    return False

  def _is_silent_body(self, body: List[ast.stmt]) -> bool:
    # Filter out docstrings
    meaningful: List[ast.stmt] = []
    for s in body:
      if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str):
        continue
      meaningful.append(s)

    if not meaningful:
      return True

    for s in meaningful:
      if isinstance(s, (ast.Pass, ast.Continue)):
        continue
      if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is ...:
        continue
      return False
    return True

  def _has_logging_or_raise(self, node: ast.AST) -> bool:
    for child in ast.walk(node):
      if isinstance(child, ast.Raise):
        return True
      if isinstance(child, ast.Call):
        func_name = ""
        if isinstance(child.func, ast.Name):
          func_name = child.func.id
        elif isinstance(child.func, ast.Attribute):
          func_name = child.func.attr
          if isinstance(child.func.value, ast.Name):
            func_name = f"{child.func.value.id}.{func_name}"
        func_lower = func_name.lower()
        for token in _LOGGING_NAMES:
          if token in func_lower:
            return True
    return False

  def _get_trivial_return(self, body: List[ast.stmt]) -> Optional[ast.Return]:
    for s in body:
      if isinstance(s, ast.Return):
        # return None or empty return
        if s.value is None:
          return s
        if isinstance(s.value, ast.Constant):
          val = s.value.value
          if val is None or val == "" or val is False:
            return s
          if val == 0 and type(val) is int:
            return s
        if isinstance(s.value, ast.Dict) and len(s.value.keys) == 0:
          return s
        if isinstance(s.value, ast.List) and len(s.value.elts) == 0:
          return s
        if isinstance(s.value, ast.Tuple) and len(s.value.elts) == 0:
          return s
    return None

  def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
    """Inspects an exception handler for silent swallowing or trivial fallback returns.

    Args:
      node: AST ``ExceptHandler`` node to visit.
    """
    if self._is_line_exempt(node.lineno):
      self.generic_visit(node)
      return

    if self._is_broad_handler(node):
      if self._is_silent_body(node.body):
        self.violations.append(
            Violation(
                code="SILENT_EXCEPTION_HANDLER",
                file_path=self.filename,
                line_number=node.lineno,
                trigger=(
                    f"{self.filename}:{node.lineno}: Broad or bare exception handler"
                    " silently swallows exceptions with pass/ellipsis/continue."
                ),
                rejected=(
                    "Silently swallowing exceptions in production code without"
                    " recovery or logging."
                ),
                reflex=(
                    "Catch specific exceptions (e.g. KeyError, ValueError) or"
                    " log/re-raise the error."
                ),
            )
        )
      else:
        # Check for trivial fallback returns without logging or re-raise
        if not self._has_logging_or_raise(node):
          trivial_ret = self._get_trivial_return(node.body)
          if trivial_ret is not None:
            self.violations.append(
                Violation(
                    code="TRIVIAL_FALLBACK_RETURN",
                    file_path=self.filename,
                    line_number=trivial_ret.lineno,
                    trigger=(
                        f"{self.filename}:{trivial_ret.lineno}: Broad exception"
                        " handler returns trivial fallback default without logging or"
                        " re-raising."
                    ),
                    rejected=(
                        "Masking broken logic with trivial default returns in"
                        " broad exception handlers."
                    ),
                    reflex=(
                        "Catch specific exceptions (e.g. KeyError, ValueError) or"
                        " log the error before returning."
                    ),
                )
            )

    self.generic_visit(node)

  def visit_Import(self, node: ast.Import) -> None:
    """Inspects an import statement for forbidden test-only imports in production files.

    Args:
      node: AST ``Import`` node to visit.
    """
    if self.is_test or self._is_line_exempt(node.lineno):
      self.generic_visit(node)
      return

    for alias in node.names:
      mod = alias.name
      for forbidden in _FORBIDDEN_MODULE_PREFIXES:
        if mod == forbidden or mod.startswith(f"{forbidden}."):
          self.violations.append(
              Violation(
                  code="PRODUCTION_MOCK_LEAKAGE",
                  file_path=self.filename,
                  line_number=node.lineno,
                  trigger=(
                      f"{self.filename}:{node.lineno}: Production file imports test"
                      f" doubles or testing framework ({mod})."
                  ),
                  rejected=(
                      "Importing mock test doubles or test libraries into"
                      " non-test production modules."
                  ),
                  reflex=(
                      "Remove test mocks from production code; isolate mocks"
                      " inside test files."
                  ),
              )
          )
    self.generic_visit(node)

  def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
    """Inspects a from-import statement for forbidden test-only imports in production files.

    Args:
      node: AST ``ImportFrom`` node to visit.
    """
    if self.is_test or self._is_line_exempt(node.lineno):
      self.generic_visit(node)
      return

    mod = node.module or ""
    # Check forbidden modules
    is_forbidden_mod = False
    for forbidden in _FORBIDDEN_MODULE_PREFIXES:
      if mod == forbidden or mod.startswith(f"{forbidden}."):
        is_forbidden_mod = True
        break

    if is_forbidden_mod:
      self.violations.append(
          Violation(
              code="PRODUCTION_MOCK_LEAKAGE",
              file_path=self.filename,
              line_number=node.lineno,
              trigger=(
                  f"{self.filename}:{node.lineno}: Production file imports test"
                  f" doubles or testing framework ({mod})."
              ),
              rejected=(
                  "Importing mock test doubles or test libraries into"
                  " non-test production modules."
              ),
              reflex=(
                  "Remove test mocks from production code; isolate mocks"
                  " inside test files."
              ),
          )
      )
      self.generic_visit(node)
      return

    # Check unittest importing mock
    if mod == "unittest":
      for alias in node.names:
        if alias.name in ("mock", "MagicMock", "Mock", "patch"):
          self.violations.append(
              Violation(
                  code="PRODUCTION_MOCK_LEAKAGE",
                  file_path=self.filename,
                  line_number=node.lineno,
                  trigger=(
                      f"{self.filename}:{node.lineno}: Production file imports"
                      f" test doubles from unittest ({alias.name})."
                  ),
                  rejected=(
                      "Importing mock test doubles or test libraries into"
                      " non-test production modules."
                  ),
                  reflex=(
                      "Remove test mocks from production code; isolate mocks"
                      " inside test files."
                  ),
              )
          )
      self.generic_visit(node)
      return

    # Check forbidden symbol imports across any module
    for alias in node.names:
      if alias.name in _FORBIDDEN_SYMBOLS:
        self.violations.append(
            Violation(
                code="PRODUCTION_MOCK_LEAKAGE",
                file_path=self.filename,
                line_number=node.lineno,
                trigger=(
                    f"{self.filename}:{node.lineno}: Production file imports test"
                    f" double symbol ({alias.name})."
                ),
                rejected=(
                    "Importing mock test doubles or test libraries into"
                    " non-test production modules."
                ),
                reflex=(
                    "Remove test mocks from production code; isolate mocks"
                    " inside test files."
                ),
            )
        )

    self.generic_visit(node)

  @staticmethod
  def _starts_with_tmp_slash(expr: Optional[ast.AST]) -> bool:
    """Checks whether an AST constant or f-string starts with /tmp/ or /var/tmp/.

    Args:
      expr: AST expression node representing a leading string fragment.

    Returns:
      True when the leading literal begins with ``/tmp/`` or ``/var/tmp/``.
    """
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
      return expr.value.startswith(_FIXED_TMP_SLASH_PREFIXES)
    if isinstance(expr, ast.JoinedStr) and expr.values:
      first = expr.values[0]
      return (
          isinstance(first, ast.Constant)
          and isinstance(first.value, str)
          and first.value.startswith(_FIXED_TMP_SLASH_PREFIXES)
      )
    return False

  @staticmethod
  def _is_fixed_tmp_path_expr(expr: Optional[ast.AST]) -> bool:
    """Checks whether an AST expression targets a fixed /tmp or /var/tmp path.

    Args:
      expr: AST expression node representing a path or Path receiver.

    Returns:
      True when the expression resolves to a literal or interpolated /tmp or /var/tmp path.
    """
    if expr is None:
      return False
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
      val = expr.value
      for prefix in _FIXED_TMP_PREFIXES:
        if val == prefix or val.startswith(f"{prefix}/"):
          return True
      return False
    if isinstance(expr, ast.JoinedStr):
      return AstScrubberVisitor._starts_with_tmp_slash(expr)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
      left = expr.left
      while isinstance(left, ast.BinOp) and isinstance(left.op, ast.Add):
        left = left.left
      return AstScrubberVisitor._starts_with_tmp_slash(left)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Div):
      return AstScrubberVisitor._is_fixed_tmp_path_expr(expr.left)
    if isinstance(expr, ast.Call):
      func = expr.func
      is_path_or_join = False
      if isinstance(func, ast.Name) and func.id in {"Path", "join"}:
        is_path_or_join = True
      elif isinstance(func, ast.Attribute) and func.attr in {"Path", "join"}:
        is_path_or_join = True
      if is_path_or_join and expr.args:
        return AstScrubberVisitor._is_fixed_tmp_path_expr(expr.args[0])
    return False

  @staticmethod
  def _is_tempfile_call(func: ast.AST, names: frozenset) -> Optional[str]:
    """Matches bare or tempfile-qualified calls without matching chained receivers.

    Args:
      func: AST node for ``Call.func``.
      names: Set of target tempfile callable names to match.

    Returns:
      Matched function name when ``func`` is a bare ``ast.Name`` or direct
      ``tempfile.<name>`` attribute lookup, otherwise ``None``.
    """
    if isinstance(func, ast.Name) and func.id in names:
      return func.id
    if (
        isinstance(func, ast.Attribute)
        and func.attr in names
        and isinstance(func.value, ast.Name)
        and func.value.id == "tempfile"
    ):
      return func.attr
    return None

  @staticmethod
  def _is_write_open_mode(node: ast.Call, mode_arg_index: int) -> bool:
    """Checks whether an open() call specifies a filesystem-mutating mode.

    Args:
      node: AST Call node for open() or Path.open().
      mode_arg_index: Positional argument index for the file mode string.

    Returns:
      True when the mode literal includes w, a, x, or +.
    """
    mode_node: Optional[ast.AST] = None
    if len(node.args) > mode_arg_index:
      mode_node = node.args[mode_arg_index]
    else:
      for kw in node.keywords:
        if kw.arg == "mode":
          mode_node = kw.value
          break
    if isinstance(mode_node, ast.Constant) and isinstance(mode_node.value, str):
      return any(ch in _WRITE_MODE_CHARS for ch in mode_node.value)
    return False

  def _record_unsafe_temp_fixture(self, lineno: int, detail: str) -> None:
    """Records an UNSAFE_TEMP_FIXTURE violation tagged with SCAR-TEST-0045.

    Args:
      lineno: Source line number of the violating call expression.
      detail: Human-readable summary of the unsafe temporary fixture call.
    """
    self.violations.append(
        Violation(
            code="UNSAFE_TEMP_FIXTURE",
            file_path=self.filename,
            line_number=lineno,
            trigger=f"{self.filename}:{lineno}: {detail}",
            rejected=(
                "Creating test temp files with manual cleanup or fixed"
                " /tmp or /var/tmp paths leaks artifacts and causes collisions."
            ),
            reflex=(
                "Use tempfile.TemporaryDirectory() as a context manager or"
                " register cleanup via addCleanup."
            ),
            scar_id=TEMP_FIXTURE_SCAR_ID,
        )
    )

  def visit_Call(self, node: ast.Call) -> None:
    """Rejects unsafe temporary fixture patterns inside test files (SCAR-TEST-0045).

    Args:
      node: AST Call node visited during traversal.
    """
    if not self.is_test or self._is_line_exempt(node.lineno):
      self.generic_visit(node)
      return

    func = node.func
    obj_name: Optional[str] = None
    func_name: str = ""
    if isinstance(func, ast.Name):
      func_name = func.id
    elif isinstance(func, ast.Attribute):
      func_name = func.attr
      if isinstance(func.value, ast.Name):
        obj_name = func.value.id

    matched_temp = self._is_tempfile_call(func, _FORBIDDEN_TEMPFILE_FUNCS)
    if matched_temp is not None:
      self._record_unsafe_temp_fixture(
          node.lineno,
          f"Test file calls {matched_temp}() requiring manual temp cleanup.",
      )
    elif (
        self._is_tempfile_call(func, frozenset({"NamedTemporaryFile"}))
        is not None
    ):
      for kw in node.keywords:
        if (
            kw.arg == "delete"
            and isinstance(kw.value, ast.Constant)
            and kw.value.value is False
        ):
          self._record_unsafe_temp_fixture(
              node.lineno,
              "Test file calls NamedTemporaryFile(delete=False) requiring manual cleanup.",
          )
          break
    elif isinstance(func, ast.Name) and func_name == "open":
      if (
          node.args
          and self._is_fixed_tmp_path_expr(node.args[0])
          and self._is_write_open_mode(node, 1)
      ):
        self._record_unsafe_temp_fixture(
            node.lineno,
            "Test file opens a fixed /tmp or /var/tmp path for writing.",
        )
    elif func_name in {"mkdir", "makedirs"} and obj_name == "os":
      if node.args and self._is_fixed_tmp_path_expr(node.args[0]):
        self._record_unsafe_temp_fixture(
            node.lineno,
            f"Test file calls os.{func_name}() on a fixed /tmp or /var/tmp path.",
        )
    elif func_name == "connect" and obj_name == "sqlite3":
      if node.args and self._is_fixed_tmp_path_expr(node.args[0]):
        self._record_unsafe_temp_fixture(
            node.lineno,
            "Test file calls sqlite3.connect() on a fixed /tmp or /var/tmp path.",
        )
    elif isinstance(func, ast.Attribute) and self._is_fixed_tmp_path_expr(
        func.value
    ):
      if func_name in _PATH_MUTATION_METHODS or (
          func_name == "open" and self._is_write_open_mode(node, 0)
      ):
        self._record_unsafe_temp_fixture(
            node.lineno,
            f"Test file mutates a fixed /tmp or /var/tmp Path via .{func_name}().",
        )

    self.generic_visit(node)


def scrub_source(
    source_code: str,
    filename: str = "snippet.py",
    is_test: Optional[bool] = None,
) -> List[Violation]:
  """Scrubs a Python source code string for structural violations.

  Args:
    source_code: Python source text to inspect.
    filename: Display filename used in violation reports.
    is_test: Optional test-file override; inferred from ``filename`` when None.

  Returns:
    List of detected ``Violation`` records.
  """
  if is_test is None:
    is_test = is_test_file(filename)

  try:
    tree = ast.parse(source_code, filename=filename)
  except SyntaxError:
    # Syntax errors are handled by static_check.py (SCAR-TEST-0010)
    return []

  lines = source_code.splitlines()
  visitor = AstScrubberVisitor(filename=filename, source_lines=lines, is_test=is_test)
  visitor.visit(tree)
  return visitor.violations


def scrub_file(filepath: str) -> List[Violation]:
  """Scrubs a single Python file for structural violations.

  Args:
    filepath: Path to the Python file on disk.

  Returns:
    List of detected ``Violation`` records, or an empty list if unreadable.
  """
  try:
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
      content = f.read()
  except OSError:
    return []
  return scrub_source(content, filename=filepath)


def _is_library_py_filename(fname: str) -> bool:
  """Returns True when ``fname`` is a non-test Python library module filename."""
  return (
      fname.endswith(".py")
      and fname not in _NON_PACKAGE_PY_FILES
      and not fname.startswith("test_")
      and not fname.endswith("_test.py")
  )


def _is_excluded_package_tree(real_dir: str, real_repo: Optional[str]) -> bool:
  """Returns True when ``real_dir`` lies inside an exempt non-package or ignored tree."""
  if real_repo is not None and real_dir == real_repo:
    return False
  base_name = os.path.basename(real_dir)
  if (
      base_name in _NON_PACKAGE_DIR_NAMES
      or base_name in _SKIP_SCAN_DIRS
      or base_name.startswith(".")
  ):
    return True
  if real_repo is not None:
    try:
      rel = os.path.relpath(real_dir, real_repo)
    except ValueError:
      rel = ""
    if rel and not rel.startswith(".."):
      rel_parts = [
          p for p in rel.replace(os.sep, "/").split("/") if p and p != "."
      ]
      if any(
          part in _NON_PACKAGE_DIR_NAMES
          or part in _SKIP_SCAN_DIRS
          or part.startswith(".")
          for part in rel_parts
      ):
        return True
  return False


def _is_exempt_single_package_dir(
    real_dir: str,
    real_repo: Optional[str],
) -> bool:
  """Returns True when ``real_dir`` itself does not require ``__init__.py``."""
  if real_repo is not None and real_dir == real_repo:
    return True
  if os.path.basename(real_dir) in _SOURCE_CONTAINER_DIR_NAMES:
    return True
  return _is_excluded_package_tree(real_dir, real_repo)


def _build_missing_package_init_violation(dir_path: str) -> Violation:
  """Builds a canonical ``MISSING_PACKAGE_INIT`` violation for ``dir_path``."""
  return Violation(
      code="MISSING_PACKAGE_INIT",
      file_path=dir_path,
      line_number=1,
      trigger=(
          f"{dir_path}: Python package directory lacks __init__.py"
          " (PEP 420 namespace shadowing risk)."
      ),
      rejected=(
          "Omitting __init__.py in a library Python package allows"
          " site-packages to shadow local imports inside virtual"
          " environments."
      ),
      reflex=(
          "Add an __init__.py file to this Python package directory so"
          " local imports resolve ahead of site-packages."
      ),
      scar_id=PACKAGE_INIT_SCAR_ID,
  )


def check_missing_package_init(
    src_dir: str,
    repo_root: Optional[str] = None,
) -> List[Violation]:
  """Detects Python library package directories missing ``__init__.py`` (SCAR-LANG-PYTHON-ARCH-0003).

  Excludes non-package entrypoint and test directories (such as ``scripts/`` and
  ``tests/``) as well as ignored tooling directories from ``SKIP_SCAN_DIRS``.

  Args:
    src_dir: Source package directory to inspect recursively.
    repo_root: Optional repository root directory used to avoid requiring
      ``__init__.py`` at the repository root itself.

  Returns:
    List of ``MISSING_PACKAGE_INIT`` ``Violation`` records tagged with
    ``SCAR-LANG-PYTHON-ARCH-0003``.
  """
  abs_src = os.path.abspath(src_dir)
  if not os.path.isdir(abs_src):
    return []

  abs_repo = os.path.abspath(repo_root) if repo_root else None
  real_repo = os.path.realpath(abs_repo) if abs_repo else None
  real_src = os.path.realpath(abs_src)

  if _is_excluded_package_tree(real_src, real_repo):
    return []

  violations: List[Violation] = []
  for current_root, dirs, files in os.walk(abs_src, followlinks=False):
    dirs[:] = sorted(
        d
        for d in dirs
        if d not in _SKIP_SCAN_DIRS
        and d not in _NON_PACKAGE_DIR_NAMES
        and not d.startswith(".")
    )
    real_current = os.path.realpath(current_root)
    if real_repo is not None and real_current == real_repo:
      continue
    if os.path.basename(real_current) in _SOURCE_CONTAINER_DIR_NAMES:
      continue

    has_library_py = any(_is_library_py_filename(fname) for fname in files)
    if has_library_py and "__init__.py" not in files:
      violations.append(_build_missing_package_init_violation(current_root))

  return violations


def _resolve_git_base_commit(
    abs_repo: str,
    fallback_head: bool = False,
) -> Optional[str]:
  """Resolves the Git merge-base commit for diff and legacy-directory comparisons.

  Returns:
    Commit SHA string when resolved, empty string when Git succeeded on an
    unborn repository with no matching refs, or ``None`` when Git execution
    failed with a subprocess or OS error.
  """
  for ref in ("origin/main", "main", "origin/master", "master"):
    try:
      proc = subprocess.run(
          ["git", "merge-base", "HEAD", ref],
          cwd=abs_repo,
          capture_output=True,
          text=True,
          check=False,
          timeout=5,
      )
      if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
      return None
  if fallback_head:
    try:
      head_proc = subprocess.run(
          ["git", "rev-parse", "--verify", "HEAD"],
          cwd=abs_repo,
          capture_output=True,
          text=True,
          check=False,
          timeout=5,
      )
      if head_proc.returncode == 0 and head_proc.stdout.strip():
        return head_proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
      return None
  return ""


def _get_legacy_non_package_dirs(
    abs_repo: str,
    base_commit: str,
    rel_dirs: List[str],
) -> Set[str]:
  """Returns ``rel_dirs`` that already contained library ``.py`` files without ``__init__.py`` at ``base_commit``."""
  if not base_commit or not rel_dirs:
    return set()
  pathspecs = [f"{rel_dir}/" for rel_dir in rel_dirs]
  try:
    proc = subprocess.run(
        [
            "git",
            "-c",
            "core.quotepath=false",
            "ls-tree",
            "-z",
            "--name-only",
            base_commit,
            "--",
            *pathspecs,
        ],
        cwd=abs_repo,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
  except (subprocess.SubprocessError, OSError):
    return set(rel_dirs)
  if proc.returncode != 0:
    return set(rel_dirs)

  children_by_dir: dict[str, Set[str]] = {}
  for entry in proc.stdout.split("\0"):
    if not entry or "/" not in entry:
      continue
    parent, child = entry.rsplit("/", 1)
    children_by_dir.setdefault(parent, set()).add(child)

  legacy: Set[str] = set()
  for rel_dir in rel_dirs:
    children = children_by_dir.get(rel_dir)
    if not children or "__init__.py" in children:
      continue
    if any(_is_library_py_filename(name) for name in children):
      legacy.add(rel_dir)
  return legacy


def check_git_missing_package_init(
    repo_root: str,
    target_files: List[str],
) -> List[Violation]:
  """Detects newly introduced Python package directories missing ``__init__.py`` in a Git diff (SCAR-LANG-PYTHON-ARCH-0003).

  Inspects only parent directories of ``target_files`` inside ``repo_root``.
  Exempts repository root, PEP 517 ``src/`` container directories,
  ``scripts/``, ``tests/``, ignored tooling directories, test-only directories,
  and pre-existing legacy non-package directories present at the Git base commit.

  Args:
    repo_root: Git repository root directory path.
    target_files: Changed, untracked, or deleted Python file paths (absolute or
      relative to ``repo_root``) resolved by Git diff.

  Returns:
    List of ``MISSING_PACKAGE_INIT`` ``Violation`` records tagged with
    ``SCAR-LANG-PYTHON-ARCH-0003``.
  """
  if not target_files:
    return []

  abs_repo = os.path.abspath(repo_root)
  if not os.path.exists(os.path.join(abs_repo, ".git")):
    return []
  real_repo = os.path.realpath(abs_repo)

  unique_dirs = sorted({
      os.path.abspath(
          os.path.dirname(
              path if os.path.isabs(path) else os.path.join(abs_repo, path)
          )
      )
      for path in target_files
      if path
  })
  missing_candidates: List[tuple[str, str]] = []
  seen_rel_dirs: Set[str] = set()

  for cand_dir in unique_dirs:
    if not os.path.isdir(cand_dir):
      continue
    real_dir = os.path.realpath(cand_dir)
    if _is_exempt_single_package_dir(real_dir, real_repo):
      continue
    try:
      rel_dir = os.path.relpath(real_dir, real_repo).replace(os.sep, "/")
    except ValueError:
      continue
    if not rel_dir or rel_dir == "." or rel_dir.startswith(".."):
      continue
    if rel_dir in seen_rel_dirs:
      continue
    try:
      entries = os.listdir(cand_dir)
    except OSError:
      continue
    files = [
        name for name in entries if os.path.isfile(os.path.join(cand_dir, name))
    ]
    if "__init__.py" in files:
      continue
    if not any(_is_library_py_filename(name) for name in files):
      continue
    seen_rel_dirs.add(rel_dir)
    missing_candidates.append((cand_dir, rel_dir))

  if not missing_candidates:
    return []

  base_commit = _resolve_git_base_commit(abs_repo, fallback_head=True)
  if base_commit is None:
    return []
  legacy_dirs = _get_legacy_non_package_dirs(
      abs_repo,
      base_commit,
      [rel_dir for _, rel_dir in missing_candidates],
  )
  return [
      _build_missing_package_init_violation(cand_dir)
      for cand_dir, rel_dir in missing_candidates
      if rel_dir not in legacy_dirs
  ]


def _unquote_porcelain_path(path_part: str) -> str:
  """Strips surrounding quotes emitted by Git porcelain output for paths with spaces."""
  stripped = path_part.strip()
  if len(stripped) >= 2 and stripped[0] == '"' and stripped[-1] == '"':
    return stripped[1:-1]
  return stripped


def _collect_git_changed_paths(
    repo_root: str,
    src_dir: str,
) -> Optional[tuple[List[str], List[str]]]:
  """Collects modified/untracked Python files and deleted ``__init__.py`` paths."""
  abs_repo = os.path.abspath(repo_root)
  abs_src = os.path.abspath(
      src_dir if os.path.isabs(src_dir) else os.path.join(abs_repo, src_dir)
  )

  git_dir = os.path.join(abs_repo, ".git")
  if not os.path.exists(git_dir):
    return None

  modified_files: Set[str] = set()
  deleted_init_paths: Set[str] = set()

  def _record_deleted_init(raw_path: str) -> None:
    full_path = os.path.abspath(
        raw_path if os.path.isabs(raw_path) else os.path.join(abs_repo, raw_path)
    )
    if _has_ignored_dir_segment(abs_repo, full_path):
      return
    if os.path.basename(full_path) == "__init__.py" and not os.path.exists(full_path):
      deleted_init_paths.add(full_path)

  # 1. Uncommitted and untracked files
  try:
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", "status", "--porcelain", "--", abs_src],
        cwd=abs_repo,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if proc.returncode == 0:
      for line in proc.stdout.splitlines():
        if not line.strip():
          continue
        # Status code is first 2 chars
        raw_part = line[3:].strip()
        if " -> " in raw_part:
          old_part, new_part = raw_part.split(" -> ", 1)
          _record_deleted_init(_unquote_porcelain_path(old_part))
          path_part = _unquote_porcelain_path(new_part)
        else:
          path_part = _unquote_porcelain_path(raw_part)
        full_path = (
            path_part
            if os.path.isabs(path_part)
            else os.path.join(abs_repo, path_part)
        )
        if _has_ignored_dir_segment(abs_repo, full_path):
          continue
        if full_path.endswith(".py") and os.path.isfile(full_path):
          modified_files.add(os.path.abspath(full_path))
        elif os.path.isdir(full_path):
          for py_file in collect_python_files(full_path):
            modified_files.add(py_file)
        else:
          _record_deleted_init(full_path)
  except (subprocess.SubprocessError, OSError):
    pass

  # 2. Branch committed changes relative to merge-base with main/origin
  try:
    base_commit = _resolve_git_base_commit(abs_repo, fallback_head=False)
    if base_commit:
      diff_proc = subprocess.run(
          [
              "git",
              "-c",
              "core.quotepath=false",
              "diff",
              "--no-renames",
              "--name-only",
              base_commit,
              "HEAD",
              "--",
              abs_src,
          ],
          cwd=abs_repo,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if diff_proc.returncode == 0:
        for rel_file in diff_proc.stdout.splitlines():
          rel_file = rel_file.strip()
          if rel_file.endswith(".py"):
            full_path = os.path.abspath(os.path.join(abs_repo, rel_file))
            if _has_ignored_dir_segment(abs_repo, full_path):
              continue
            if os.path.isfile(full_path):
              modified_files.add(full_path)
            else:
              _record_deleted_init(full_path)
  except (subprocess.SubprocessError, OSError):
    pass

  return sorted(list(modified_files)), sorted(list(deleted_init_paths))


def get_git_modified_files(repo_root: str, src_dir: str) -> Optional[List[str]]:
  """Discovers git modified or untracked Python files inside src_dir.

  Args:
    repo_root: Repository root directory path.
    src_dir: Target directory path (absolute or relative to ``repo_root``).

  Returns:
    Sorted list of modified or untracked ``.py`` paths, or ``None`` when
    ``repo_root`` is not a Git repository.
  """
  changes = _collect_git_changed_paths(repo_root, src_dir)
  if changes is None:
    return None
  return changes[0]


class AstScrubScript(BaseScript):
  """BaseScript runner for the structural AST scrubber gate."""

  def __init__(self) -> None:
    """Initializes default AST scrubber CLI options."""
    super().__init__()
    self.src_dir: Optional[str] = None
    self.files: List[str] = []
    self.strict: bool = False
    self.as_json: bool = False
    self.all_files: bool = False
    self.repo_root: str = safe_getcwd("") or ""

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI arguments for the AST scrubber.

    Args:
      args: Optional CLI argument list.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="ast_scrub.py",
        description=(
            "Structural AST scrubber gate (SCAR-AST-0001, SCAR-TEST-0045,"
            " SCAR-LANG-PYTHON-ARCH-0003, GH-56, GH-215, GH-693)."
        ),
        epilog=(
            "Examples:\n"
            "  python3 scripts/ast_scrub.py --src-dir lib --strict\n"
            "  python3 scripts/ast_scrub.py --files lib/base_script.py --strict"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--src-dir", default=None, help="Source directory to scan.")
    parser.add_argument(
        "--files",
        nargs="*",
        default=[],
        help="Specific files to scan.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 2 on any violation.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit violations in JSON reflex format.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        dest="all_files",
        help="Scan all files in src-dir unconditionally (ignoring git status).",
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory.",
    )

    parsed = parser.parse_args(self.raw_args)
    self.src_dir = parsed.src_dir
    self.files = list(parsed.files)
    self.strict = parsed.strict
    self.as_json = parsed.as_json
    self.all_files = parsed.all_files
    self.repo_root = safe_abspath(parsed.repo_root or safe_getcwd())

  def _resolve_directory_targets(self, src_abs: str) -> List[str]:
    """Resolves Python target files inside src_abs via --all, Git diff, or walk.

    Args:
      src_abs: Absolute directory path to scan.

    Returns:
      List of absolute Python file paths to scrub.
    """
    if self.all_files:
      return collect_python_files(src_abs)
    git_files = get_git_modified_files(self.repo_root, src_abs)
    if git_files is not None:
      return git_files
    return collect_python_files(src_abs)

  def run(self) -> int:
    """Executes structural AST scrubbing over resolved file or directory targets.

    Returns:
      Zero when no violations are found, or ``REFLEX_EXIT_CODE`` on violations.
    """
    targets: List[str] = []
    deleted_init_paths: List[str] = []
    git_scan_repo_root = False

    if self.files:
      for f in self.files:
        p = os.path.abspath(f if os.path.isabs(f) else os.path.join(self.repo_root, f))
        if os.path.isfile(p):
          targets.append(p)
        elif os.path.isdir(p):
          targets.extend(collect_python_files(p))
    elif self.src_dir:
      src_abs = os.path.abspath(
          self.src_dir if os.path.isabs(self.src_dir) else os.path.join(self.repo_root, self.src_dir)
      )
      targets = self._resolve_directory_targets(src_abs)
    else:
      if self.all_files:
        targets = collect_python_files(self.repo_root)
      else:
        git_changes = _collect_git_changed_paths(self.repo_root, self.repo_root)
        if git_changes is not None:
          targets, deleted_init_paths = git_changes
          git_scan_repo_root = True
        else:
          targets = collect_python_files(self.repo_root)

    all_violations: List[Violation] = []
    if not self.files and self.src_dir:
      all_violations.extend(
          check_missing_package_init(src_abs, repo_root=self.repo_root)
      )
    elif git_scan_repo_root:
      all_violations.extend(
          check_git_missing_package_init(
              self.repo_root,
              sorted(set(targets) | set(deleted_init_paths)),
          )
      )
    for target_path in targets:
      violations = scrub_file(target_path)
      all_violations.extend(violations)

    if all_violations:
      for v in all_violations:
        emit_reflex(
            stderr=self.stderr,
            scar_id=v.scar_id,
            violation_code=v.code,
            trigger=v.trigger,
            rejected=v.rejected,
            reflex=v.reflex,
            as_json=self.as_json,
        )
      return REFLEX_EXIT_CODE

    if not self.as_json and targets:
      self.stdout.write(
          f"✔ Structural AST scrub passed (scanned {len(targets)} files).\n"
      )
    return 0

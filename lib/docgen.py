"""Stdlib AST API documentation generator, docstring auditor, and Markdown link checker (GH-344).

Parses Python modules under ``lib/``, ``scripts/``, and ``mcp/`` using the
standard library ``ast`` module without executing or importing target files.
Renders deterministic Markdown pages under ``docs/api/`` and validates API
parity, PEP 257 Google-style public docstrings, and relative Markdown links.
"""

import ast
from dataclasses import dataclass
import os
import re
from typing import Dict, List, Optional, Sequence, Tuple, Union

from lib.config.agent_paths import safe_abspath, safe_getcwd
from lib.base_script import BaseScript, SilentArgumentParser
from lib.python_files import SKIP_SCAN_DIRS

SOURCE_PACKAGES: Tuple[str, ...] = ("lib", "scripts", "mcp")
API_ROOT_REL = "docs/api"

_ARGS_HEADING_RE = re.compile(r"(?m)^\s*Args:\s*$")
_ARGS_BLOCK_RE = re.compile(
    r"(?ms)^\s*Args:\s*\n(.*?)(?:^\s*(?:Returns|Yields|Raises|Note|Notes|Example|Examples|Attributes):|\Z)"
)
_ARGS_ITEM_RE = re.compile(
    r"(?m)^\s+\*{0,2}([A-Za-z_][A-Za-z0-9_]*)\s*(?:\([^)]*\))?:"
)
_RETURNS_HEADING_RE = re.compile(r"(?m)^\s*(?:Returns|Yields):\s*$")
_RAISES_HEADING_RE = re.compile(r"(?m)^\s*Raises:\s*$")
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")


@dataclass(frozen=True)
class FunctionDoc:
  """Extracted documentation metadata for a Python function or method.

  Attributes:
    name: Function or method identifier.
    signature: Formatted parameter list and return annotation string.
    docstring: Normalized docstring text, or empty string if absent.
    lineno: 1-based source line number.
    is_async: True when declared with ``async def``.
  """

  name: str
  signature: str
  docstring: str
  lineno: int
  is_async: bool = False


@dataclass(frozen=True)
class ClassDoc:
  """Extracted documentation metadata for a Python class definition.

  Attributes:
    name: Class identifier.
    bases: Tuple of formatted base class expressions.
    docstring: Normalized class docstring text, or empty string if absent.
    lineno: 1-based source line number.
    methods: Tuple of public and dunder methods declared on the class.
  """

  name: str
  bases: Tuple[str, ...]
  docstring: str
  lineno: int
  methods: Tuple[FunctionDoc, ...] = ()


@dataclass(frozen=True)
class ModuleDoc:
  """Extracted documentation metadata for a single Python source module.

  Attributes:
    rel_path: POSIX-style path relative to the repository root.
    docstring: Normalized module docstring text, or empty string if absent.
    classes: Tuple of public classes in declaration order.
    functions: Tuple of public top-level functions in declaration order.
  """

  rel_path: str
  docstring: str
  classes: Tuple[ClassDoc, ...] = ()
  functions: Tuple[FunctionDoc, ...] = ()


@dataclass(frozen=True)
class DocsCheckReport:
  """Immutable result of verifying generated API docs, docstrings, and links.

  Attributes:
    python_files_checked: Count of inspected Python files.
    api_pages_checked: Count of expected generated API Markdown pages.
    markdown_files_checked: Count of inspected Markdown files for link checks.
    api_drift_errors: Tuple of generated API file drift diagnostics.
    docstring_errors: Tuple of PEP 257 public docstring diagnostics.
    link_errors: Tuple of broken relative Markdown link diagnostics.
  """

  python_files_checked: int
  api_pages_checked: int
  markdown_files_checked: int
  api_drift_errors: Tuple[str, ...] = ()
  docstring_errors: Tuple[str, ...] = ()
  link_errors: Tuple[str, ...] = ()

  @property
  def ok(self) -> bool:
    """Returns True when zero documentation errors were detected.

    Returns:
      True if all checks passed with zero errors, otherwise False.
    """
    return not (self.api_drift_errors or self.docstring_errors or self.link_errors)

  def all_errors(self) -> List[str]:
    """Returns all detected documentation errors in deterministic order.

    Returns:
      Ordered list of human-readable diagnostic strings.
    """
    return list(self.api_drift_errors) + list(self.docstring_errors) + list(self.link_errors)


def _unparse(node: Optional[ast.AST]) -> str:
  """Converts an AST expression node into normalized source text."""
  if node is None:
    return ""
  return ast.unparse(node)


def _format_arg(arg: ast.arg, default: Optional[ast.AST] = None) -> str:
  """Formats one function parameter with optional annotation and default."""
  rendered = arg.arg
  if arg.annotation is not None:
    rendered += f": {_unparse(arg.annotation)}"
  if default is not None:
    rendered += f" = {_unparse(default)}"
  return rendered


def _format_signature(
    node: Union[ast.FunctionDef, ast.AsyncFunctionDef],
) -> str:
  """Formats a function or method signature directly from its AST node."""
  args = node.args
  parts: List[str] = []

  positional = list(args.posonlyargs) + list(args.args)
  pos_defaults: List[Optional[ast.AST]] = [None] * (
      len(positional) - len(args.defaults)
  ) + list(args.defaults)

  posonly_count = len(args.posonlyargs)
  for idx, (param, default) in enumerate(zip(positional, pos_defaults)):
    parts.append(_format_arg(param, default))
    if posonly_count and idx == posonly_count - 1:
      parts.append("/")

  if args.vararg is not None:
    parts.append("*" + _format_arg(args.vararg))
  elif args.kwonlyargs:
    parts.append("*")

  for param, default in zip(args.kwonlyargs, args.kw_defaults):
    parts.append(_format_arg(param, default))

  if args.kwarg is not None:
    parts.append("**" + _format_arg(args.kwarg))

  sig = f"({', '.join(parts)})"
  if node.returns is not None:
    sig += f" -> {_unparse(node.returns)}"
  return sig


def _is_public_name(name: str) -> bool:
  """Returns True for non-private identifiers."""
  return not name.startswith("_")


def _is_public_or_dunder(name: str) -> bool:
  """Returns True for public names or standard dunder method names."""
  return not name.startswith("_") or (name.startswith("__") and name.endswith("__"))


def extract_module_doc(source: str, rel_path: str) -> ModuleDoc:
  """Extracts public API metadata from Python source text using ``ast``.

  Args:
    source: UTF-8 Python module source code.
    rel_path: POSIX-style relative module path (for example ``lib/config/loader.py``).

  Returns:
    ``ModuleDoc`` containing the module docstring, public classes, and public
    top-level functions.
  """
  tree = ast.parse(source, filename=rel_path)
  module_docstring = (ast.get_docstring(tree) or "").strip()
  classes: List[ClassDoc] = []
  functions: List[FunctionDoc] = []

  for stmt in tree.body:
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
      if not _is_public_name(stmt.name):
        continue
      functions.append(
          FunctionDoc(
              name=stmt.name,
              signature=_format_signature(stmt),
              docstring=(ast.get_docstring(stmt) or "").strip(),
              lineno=stmt.lineno,
              is_async=isinstance(stmt, ast.AsyncFunctionDef),
          )
      )
    elif isinstance(stmt, ast.ClassDef):
      if not _is_public_name(stmt.name):
        continue
      methods: List[FunctionDoc] = []
      for item in stmt.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
          if not _is_public_or_dunder(item.name):
            continue
          methods.append(
              FunctionDoc(
                  name=item.name,
                  signature=_format_signature(item),
                  docstring=(ast.get_docstring(item) or "").strip(),
                  lineno=item.lineno,
                  is_async=isinstance(item, ast.AsyncFunctionDef),
              )
          )
      classes.append(
          ClassDoc(
              name=stmt.name,
              bases=tuple(_unparse(base) for base in stmt.bases),
              docstring=(ast.get_docstring(stmt) or "").strip(),
              lineno=stmt.lineno,
              methods=tuple(methods),
          )
      )

  return ModuleDoc(
      rel_path=rel_path.replace("\\", "/"),
      docstring=module_docstring,
      classes=tuple(classes),
      functions=tuple(functions),
  )


def _iter_package_python_files(
    repo_root: str, package_dir: str
) -> List[Tuple[str, str]]:
  """Collects sorted ``(rel_path, abs_path)`` pairs recursively under one package directory."""
  abs_root = safe_abspath(repo_root)
  abs_dir = os.path.join(abs_root, package_dir)
  if not os.path.isdir(abs_dir):
    return []
  found: List[Tuple[str, str]] = []
  for current_root, dirs, filenames in os.walk(abs_dir, followlinks=False):
    dirs[:] = sorted(d for d in dirs if d not in SKIP_SCAN_DIRS)
    for fname in sorted(filenames):
      if not fname.endswith(".py"):
        continue
      abs_path = os.path.join(current_root, fname)
      if not os.path.isfile(abs_path):
        continue
      rel_path = os.path.relpath(abs_path, abs_root).replace(os.sep, "/")
      found.append((rel_path, abs_path))
  return sorted(found, key=lambda item: item[0])


def _module_api_subpath(rel_path: str) -> str:
  """Converts a POSIX module relative path such as ``lib/sub/mod.py`` to ``lib/sub/mod.md``."""
  norm = rel_path.replace("\\", "/")
  stem, _ = os.path.splitext(norm)
  return f"{stem}.md"


def _discover_package_modules(
    repo_root: str, package_dir: str
) -> List[ModuleDoc]:
  """Parses all ``*.py`` files recursively inside one source package directory."""
  modules: List[ModuleDoc] = []
  for rel_path, abs_path in _iter_package_python_files(repo_root, package_dir):
    with open(abs_path, "r", encoding="utf-8") as handle:
      source = handle.read()
    modules.append(extract_module_doc(source, rel_path))
  return modules


def _summary_line(docstring: str) -> str:
  """Returns the first non-empty line of a docstring for table summaries."""
  for line in docstring.splitlines():
    stripped = line.strip()
    if stripped:
      return stripped.replace("|", "\\|")
  return "No summary documented."


def _render_docstring_block(docstring: str) -> List[str]:
  """Formats a docstring into clean Markdown prose lines."""
  if not docstring:
    return ["_No docstring provided._", ""]
  return docstring.splitlines() + [""]


def _render_module_page(mod: ModuleDoc, back_link: str) -> str:
  """Renders one Python module into a standalone API Markdown page."""
  lines: List[str] = [
      "<!-- Auto-generated by scripts/generate_docs.py. Do not edit manually. -->",
      "",
      f"# `{mod.rel_path}`",
      "",
      f"[Back to API Reference]({back_link})",
      "",
  ]
  lines.extend(_render_docstring_block(mod.docstring))

  if mod.classes:
    lines.extend(["## Classes", ""])
    for cls in mod.classes:
      base_suffix = f"({', '.join(cls.bases)})" if cls.bases else ""
      lines.extend([f"### `class {cls.name}{base_suffix}`", ""])
      lines.extend(_render_docstring_block(cls.docstring))
      if cls.methods:
        for method in cls.methods:
          prefix = "async def " if method.is_async else ""
          lines.extend(
              [f"#### `{prefix}{cls.name}.{method.name}{method.signature}`", ""]
          )
          lines.extend(_render_docstring_block(method.docstring))

  if mod.functions:
    lines.extend(["## Functions", ""])
    for fn in mod.functions:
      prefix = "async def " if fn.is_async else ""
      lines.extend([f"### `{prefix}{fn.name}{fn.signature}`", ""])
      lines.extend(_render_docstring_block(fn.docstring))

  return "\n".join(lines).rstrip() + "\n"


def _render_scripts_index(scripts_mods: Sequence[ModuleDoc]) -> str:
  """Renders a compact index page for thin CLI entrypoints under ``scripts/``."""
  lines: List[str] = [
      "<!-- Auto-generated by scripts/generate_docs.py. Do not edit manually. -->",
      "",
      "# CLI Entrypoints (`scripts/`)",
      "",
      "[Back to API Reference](../index.md)",
      "",
      "Each executable script in `scripts/` is a thin wrapper that delegates to a `BaseScript` subclass in `lib/`.",
      "",
      "| Script | Summary |",
      "| :--- | :--- |",
  ]
  for mod in scripts_mods:
    lines.append(f"| `{mod.rel_path}` | {_summary_line(mod.docstring)} |")
  lines.append("")
  return "\n".join(lines)


def _render_api_index(
    lib_mods: Sequence[ModuleDoc],
    scripts_mods: Sequence[ModuleDoc],
    mcp_mods: Sequence[ModuleDoc],
) -> str:
  """Renders the top-level ``docs/api/index.md`` hub page."""
  lines: List[str] = [
      "<!-- Auto-generated by scripts/generate_docs.py. Do not edit manually. -->",
      "",
      "# API Reference",
      "",
      "Auto-generated from Python AST definitions and inline PEP 257 docstrings by `make docs`.",
      "",
      "## Sections",
      "",
      f"- [CLI Entrypoints (`scripts/`)](scripts/index.md) ({len(scripts_mods)} scripts)",
  ]
  for mod in mcp_mods:
    subpath = _module_api_subpath(mod.rel_path)
    lines.append(
        f"- [MCP Server (`{mod.rel_path}`)]({subpath}): {_summary_line(mod.docstring)}"
    )
  lines.extend([
      "",
      "## Library Modules (`lib/`)",
      "",
      "| Module | Summary |",
      "| :--- | :--- |",
  ])
  for mod in lib_mods:
    subpath = _module_api_subpath(mod.rel_path)
    lines.append(
        f"| [`{mod.rel_path}`]({subpath}) | {_summary_line(mod.docstring)} |"
    )
  lines.append("")
  return "\n".join(lines)


def render_api_tree(repo_root: str) -> Dict[str, str]:
  """Renders the complete deterministic ``docs/api/`` Markdown file map.

  Args:
    repo_root: Repository root directory containing ``lib/``, ``scripts/``,
      and ``mcp/``.

  Returns:
    Mapping from POSIX-style relative output path (under ``docs/api/``) to
    generated UTF-8 Markdown content.
  """
  lib_mods = _discover_package_modules(repo_root, "lib")
  scripts_mods = _discover_package_modules(repo_root, "scripts")
  mcp_mods = _discover_package_modules(repo_root, "mcp")

  files: Dict[str, str] = {}
  index_rel = f"{API_ROOT_REL}/index.md"
  files[index_rel] = _render_api_index(
      lib_mods, scripts_mods, mcp_mods
  )
  files[f"{API_ROOT_REL}/scripts/index.md"] = _render_scripts_index(scripts_mods)

  for mod in list(lib_mods) + list(mcp_mods):
    subpath = _module_api_subpath(mod.rel_path)
    page_rel = f"{API_ROOT_REL}/{subpath}"
    back_link = "../" * subpath.count("/") + "index.md"
    files[page_rel] = _render_module_page(mod, back_link)

  return dict(sorted(files.items()))


def _collect_existing_api_files(repo_root: str) -> Dict[str, str]:
  """Reads all existing Markdown files currently stored under ``docs/api/``."""
  api_abs = os.path.join(repo_root, API_ROOT_REL)
  if not os.path.isdir(api_abs):
    return {}
  existing: Dict[str, str] = {}
  for current_root, dirs, files in os.walk(api_abs):
    dirs.sort()
    files.sort()
    for fname in files:
      if not fname.endswith(".md"):
        continue
      full = os.path.join(current_root, fname)
      rel = os.path.relpath(full, repo_root).replace(os.sep, "/")
      with open(full, "r", encoding="utf-8") as handle:
        existing[rel] = handle.read()
  return dict(sorted(existing.items()))


def build_api_docs(repo_root: str) -> List[str]:
  """Generates ``docs/api/`` Markdown pages and removes stale generated files.

  Args:
    repo_root: Repository root directory.

  Returns:
    Sorted list of POSIX-style relative paths written under ``docs/api/``.
  """
  expected = render_api_tree(repo_root)
  existing = _collect_existing_api_files(repo_root)

  for stale_rel in sorted(set(existing.keys()) - set(expected.keys())):
    os.remove(os.path.join(repo_root, stale_rel))

  for rel_path, content in expected.items():
    abs_path = os.path.join(repo_root, rel_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    with open(abs_path, "w", encoding="utf-8") as handle:
      handle.write(content)

  api_abs = os.path.join(repo_root, API_ROOT_REL)
  if os.path.isdir(api_abs):
    for current_root, _, _ in os.walk(api_abs, topdown=False):
      if current_root == api_abs:
        continue
      try:
        if not os.listdir(current_root):
          os.rmdir(current_root)
      except OSError:
        pass

  return sorted(expected.keys())


def _own_returns_value(
    node: Union[ast.FunctionDef, ast.AsyncFunctionDef],
) -> bool:
  """Returns True when a function directly returns a non-None value or yields."""
  stack: List[ast.AST] = list(node.body)
  while stack:
    current = stack.pop()
    if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
      continue
    if isinstance(current, ast.Return) and current.value is not None:
      if not (isinstance(current.value, ast.Constant) and current.value.value is None):
        return True
    if isinstance(current, (ast.Yield, ast.YieldFrom)):
      return True
    stack.extend(ast.iter_child_nodes(current))
  return False


def _own_raises_exception(
    node: Union[ast.FunctionDef, ast.AsyncFunctionDef],
) -> bool:
  """Returns True when a function directly executes an explicit raise statement."""
  stack: List[ast.AST] = list(node.body)
  while stack:
    current = stack.pop()
    if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
      continue
    if isinstance(current, ast.Raise) and current.exc is not None:
      return True
    stack.extend(ast.iter_child_nodes(current))
  return False


def _function_param_names(
    node: Union[ast.FunctionDef, ast.AsyncFunctionDef],
) -> List[str]:
  """Collects parameter names excluding leading ``self`` or ``cls``."""
  names = [
      arg.arg
      for arg in (node.args.posonlyargs + node.args.args + node.args.kwonlyargs)
  ]
  if names and names[0] in ("self", "cls"):
    names = names[1:]
  if node.args.vararg is not None:
    names.append(node.args.vararg.arg)
  if node.args.kwarg is not None:
    names.append(node.args.kwarg.arg)
  return names


def audit_public_docstrings(source: str, rel_path: str) -> List[str]:
  """Audits PEP 257 Google-style docstrings for public symbols in Python source.

  Checks module docstrings, public class docstrings, and public function or
  method docstrings (including dunder methods on public classes) for presence,
  ``Args:`` parameter parity, ``Returns:`` / ``Yields:``, and ``Raises:``.
  Private helper functions and private classes are skipped.

  Args:
    source: UTF-8 Python module source text.
    rel_path: POSIX-style relative module path used in diagnostic messages.

  Returns:
    Ordered list of human-readable docstring diagnostic strings.
  """
  tree = ast.parse(source, filename=rel_path)
  norm_rel = rel_path.replace("\\", "/")
  issues: List[str] = []

  if not (ast.get_docstring(tree) or "").strip():
    issues.append(f"{norm_rel}:1: missing module docstring")

  targets: List[Tuple[str, Union[ast.FunctionDef, ast.AsyncFunctionDef]]] = []
  for stmt in tree.body:
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
      if _is_public_name(stmt.name):
        targets.append((stmt.name, stmt))
    elif isinstance(stmt, ast.ClassDef):
      if not _is_public_name(stmt.name):
        continue
      if not (ast.get_docstring(stmt) or "").strip():
        issues.append(f"{norm_rel}:{stmt.lineno}: {stmt.name}: missing class docstring")
      for item in stmt.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
          if _is_public_or_dunder(item.name):
            targets.append((f"{stmt.name}.{item.name}", item))

  for qualname, fn in targets:
    doc = (ast.get_docstring(fn) or "").strip()
    if not doc:
      issues.append(f"{norm_rel}:{fn.lineno}: {qualname}: missing docstring")
      continue

    param_names = _function_param_names(fn)
    has_args_heading = bool(_ARGS_HEADING_RE.search(doc))
    if param_names:
      if not has_args_heading:
        issues.append(
            f"{norm_rel}:{fn.lineno}: {qualname}: missing 'Args:' section "
            f"for parameter(s): {', '.join(param_names)}"
        )
      else:
        match = _ARGS_BLOCK_RE.search(doc)
        documented = set(_ARGS_ITEM_RE.findall(match.group(1))) if match else set()
        missing = [p for p in param_names if p not in documented]
        extra = sorted(documented - set(param_names))
        if missing:
          issues.append(
              f"{norm_rel}:{fn.lineno}: {qualname}: Args missing parameter(s): "
              f"{', '.join(missing)}"
          )
        if extra:
          issues.append(
              f"{norm_rel}:{fn.lineno}: {qualname}: Args documents unknown "
              f"parameter(s): {', '.join(extra)}"
          )
    elif has_args_heading:
      match = _ARGS_BLOCK_RE.search(doc)
      documented = set(_ARGS_ITEM_RE.findall(match.group(1))) if match else set()
      if documented:
        issues.append(
            f"{norm_rel}:{fn.lineno}: {qualname}: Args documents unknown "
            f"parameter(s): {', '.join(sorted(documented))}"
        )
      else:
        issues.append(
            f"{norm_rel}:{fn.lineno}: {qualname}: unnecessary 'Args:' section "
            "for zero-parameter function"
        )

    if _own_returns_value(fn) and not _RETURNS_HEADING_RE.search(doc):
      issues.append(
          f"{norm_rel}:{fn.lineno}: {qualname}: missing 'Returns:' or 'Yields:' section"
      )

    if _own_raises_exception(fn) and not _RAISES_HEADING_RE.search(doc):
      issues.append(
          f"{norm_rel}:{fn.lineno}: {qualname}: missing 'Raises:' section"
      )

  return issues


def _strip_inline_code(line: str) -> str:
  """Removes balanced single- and multi-backtick inline code spans from a line."""
  out: List[str] = []
  idx = 0
  length = len(line)
  while idx < length:
    if line[idx] != "`":
      out.append(line[idx])
      idx += 1
      continue
    end_open = idx
    while end_open < length and line[end_open] == "`":
      end_open += 1
    tick_len = end_open - idx
    scan = end_open
    closed_at = -1
    while scan < length:
      if line[scan] != "`":
        scan += 1
        continue
      end_close = scan
      while end_close < length and line[end_close] == "`":
        end_close += 1
      if end_close - scan == tick_len:
        closed_at = end_close
        break
      scan = end_close
    if closed_at != -1:
      idx = closed_at
    else:
      out.append(line[idx:end_open])
      idx = end_open
  return "".join(out)


def check_markdown_links(
    repo_root: str, markdown_paths: Sequence[str]
) -> List[str]:
  """Verifies relative Markdown links outside fenced code blocks and inline code.

  Tracks open triple-backtick and tilde code fences across lines
  (``SCAR-LOCAL-DATA-0001``) so example links inside code blocks never trigger
  false positives.

  Args:
    repo_root: Repository root directory on disk.
    markdown_paths: Sequence of repository-relative Markdown file paths.

  Returns:
    Ordered list of broken relative link diagnostic strings.
  """
  issues: List[str] = []
  for rel in sorted(markdown_paths):
    norm_rel = rel.replace("\\", "/")
    abs_path = os.path.join(repo_root, norm_rel)
    if not os.path.isfile(abs_path):
      issues.append(f"{norm_rel}:1: Markdown file does not exist")
      continue
    base_dir = os.path.dirname(abs_path)
    with open(abs_path, "r", encoding="utf-8") as handle:
      lines = handle.read().splitlines()

    fence_char: Optional[str] = None
    fence_len = 0
    for lineno, raw_line in enumerate(lines, start=1):
      if fence_char is None:
        m_open = _FENCE_OPEN_RE.match(raw_line)
        if m_open:
          marker = m_open.group(1)
          rest = m_open.group(2)
          if not (marker[0] == "`" and "`" in rest):
            fence_char = marker[0]
            fence_len = len(marker)
            continue
      else:
        m_close = _FENCE_CLOSE_RE.match(raw_line)
        if (
            m_close
            and m_close.group(1)[0] == fence_char
            and len(m_close.group(1)) >= fence_len
        ):
          fence_char = None
          fence_len = 0
        continue

      scrubbed = _strip_inline_code(raw_line)
      for match in _MD_LINK_RE.finditer(scrubbed):
        raw_target = match.group(1).strip()
        if not raw_target:
          continue
        if raw_target.startswith(
            ("http://", "https://", "mailto:", "file://", "#", "<")
        ):
          continue
        path_part = raw_target.split("#", 1)[0].strip()
        if not path_part:
          continue
        resolved = os.path.normpath(os.path.join(base_dir, path_part))
        if not os.path.exists(resolved):
          issues.append(
              f"{norm_rel}:{lineno}: broken relative link '{raw_target}'"
          )
  return issues


def _discover_markdown_files(repo_root: str) -> List[str]:
  """Collects ``README.md`` and all Markdown files under ``docs/``."""
  found: List[str] = []
  readme_abs = os.path.join(repo_root, "README.md")
  if os.path.isfile(readme_abs):
    found.append("README.md")
  docs_abs = os.path.join(repo_root, "docs")
  if os.path.isdir(docs_abs):
    for current_root, dirs, files in os.walk(docs_abs):
      dirs.sort()
      files.sort()
      for fname in files:
        if fname.endswith(".md"):
          full = os.path.join(current_root, fname)
          found.append(os.path.relpath(full, repo_root).replace(os.sep, "/"))
  return sorted(found)


def check_docs(repo_root: str) -> DocsCheckReport:
  """Verifies generated API parity, public docstrings, and relative Markdown links.

  Args:
    repo_root: Repository root directory.

  Returns:
    ``DocsCheckReport`` recording checked counts and all detected errors.
  """
  python_files = 0
  docstring_errors: List[str] = []
  for pkg in SOURCE_PACKAGES:
    for rel_path, abs_path in _iter_package_python_files(repo_root, pkg):
      python_files += 1
      with open(abs_path, "r", encoding="utf-8") as handle:
        source = handle.read()
      docstring_errors.extend(audit_public_docstrings(source, rel_path))

  expected = render_api_tree(repo_root)
  existing = _collect_existing_api_files(repo_root)
  drift_errors: List[str] = []

  for rel_path in sorted(expected.keys()):
    if rel_path not in existing:
      drift_errors.append(
          f"API drift: missing generated file '{rel_path}'. Run 'make docs'."
      )
    elif existing[rel_path] != expected[rel_path]:
      drift_errors.append(
          f"API drift: stale generated file '{rel_path}'. Run 'make docs'."
      )

  for stale_rel in sorted(set(existing.keys()) - set(expected.keys())):
    drift_errors.append(
        f"API drift: unexpected stale file '{stale_rel}'. Run 'make docs'."
    )

  md_files = _discover_markdown_files(repo_root)
  link_errors = check_markdown_links(repo_root, md_files)

  return DocsCheckReport(
      python_files_checked=python_files,
      api_pages_checked=len(expected),
      markdown_files_checked=len(md_files),
      api_drift_errors=tuple(drift_errors),
      docstring_errors=tuple(docstring_errors),
      link_errors=tuple(link_errors),
  )


class GenerateDocsScript(BaseScript):
  """CLI runner for generating and verifying Makeflow documentation."""

  def __init__(self) -> None:
    """Initializes default command and repository root state."""
    super().__init__()
    self.command: str = ""
    self.repo_root: str = ""

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses explicit ``build`` or ``check`` subcommands and options.

    Args:
      args: Optional CLI argument list.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="generate_docs.py",
        description="Build or check auto-generated API docs, docstrings, and links.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("build", "Generate docs/api/ Markdown pages from Python ASTs."),
        ("check", "Verify docs/api/ parity, public docstrings, and relative links."),
    ):
      sp = sub.add_parser(name, help=help_text)
      sp.add_argument(
          "--repo-root",
          default=None,
          help="Repository root directory (defaults to current working directory).",
      )
    parsed = parser.parse_args(self.raw_args)
    self.command = str(parsed.command)
    raw_root = (
        str(parsed.repo_root)
        if parsed.repo_root is not None
        else (safe_getcwd("") or "")
    )
    self.repo_root = safe_abspath(raw_root)

  def run(self) -> int:
    """Executes the selected ``build`` or ``check`` documentation command.

    Returns:
      Zero on success, or non-zero when documentation checks fail.
    """
    if self.command == "build":
      written = build_api_docs(self.repo_root)
      self.stdout.write(
          f"Generated {len(written)} API pages under {API_ROOT_REL}/.\n"
      )
      return 0

    report = check_docs(self.repo_root)
    if report.ok:
      self.stdout.write(
          f"Docs check passed: checked {report.python_files_checked} Python "
          f"modules, {report.api_pages_checked} API pages, and "
          f"{report.markdown_files_checked} Markdown files (0 errors).\n"
      )
      return 0

    for err in report.all_errors():
      self.stderr.write(f"ERROR: {err}\n")
    self.stderr.write(
        f"Docs check failed with {len(report.all_errors())} error(s) across "
        f"{report.python_files_checked} Python modules, "
        f"{report.api_pages_checked} API pages, and "
        f"{report.markdown_files_checked} Markdown files.\n"
    )
    return 1

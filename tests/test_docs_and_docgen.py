#!/usr/bin/env python3
"""Hermetic tests for AST API doc generation, docstring auditing, link checks, and docs accuracy (GH-344)."""

import io
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.docgen import (
    GenerateDocsScript,
    audit_public_docstrings,
    build_api_docs,
    check_docs,
    check_markdown_links,
    extract_module_doc,
    render_api_tree,
)


def _write_text(path: str, content: str) -> None:
  """Writes UTF-8 text to path, creating parent directories.

  Args:
    path: Destination file path on disk.
    content: UTF-8 string content to write.
  """
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "w", encoding="utf-8") as handle:
    handle.write(content)


class TestAstExtractorAndDocGen(unittest.TestCase):
  """Tests AST extraction, deterministic API Markdown rendering, and CLI build/check (GH-344)."""

  def test_extract_module_doc_captures_public_symbols_and_skips_privates(self) -> None:
    """Extracts module docstring, public classes/methods, and public functions while skipping private helpers."""
    source = (
        '"""Sample utility module."""\n\n'
        "def _private_helper(x: int) -> int:\n"
        '  """Hidden helper."""\n'
        "  return x + 1\n\n"
        "def compute_sum(left: int, right: int = 0) -> int:\n"
        '  """Adds two integers.\n\n'
        "  Args:\n"
        "    left: Left operand.\n"
        "    right: Right operand.\n\n"
        "  Returns:\n"
        "    Integer sum.\n"
        '  """\n'
        "  return left + right\n\n"
        "class Widget:\n"
        '  """Represents a widget."""\n\n'
        "  def __init__(self, name: str) -> None:\n"
        '    """Initializes the widget.\n\n'
        "    Args:\n"
        "      name: Widget name.\n"
        '    """\n'
        "    self.name = name\n\n"
        "  def _internal(self) -> None:\n"
        "    pass\n\n"
        "  def label(self) -> str:\n"
        '    """Returns the display label.\n\n'
        "    Returns:\n"
        "      Display label string.\n"
        '    """\n'
        "    return self.name\n"
    )

    mod = extract_module_doc(source, "lib/sample.py")
    self.assertEqual(mod.rel_path, "lib/sample.py")
    self.assertEqual(mod.docstring, "Sample utility module.")
    self.assertEqual([fn.name for fn in mod.functions], ["compute_sum"])
    self.assertEqual(mod.functions[0].signature, "(left: int, right: int = 0) -> int")
    self.assertEqual([cls.name for cls in mod.classes], ["Widget"])
    self.assertEqual(
        [m.name for m in mod.classes[0].methods], ["__init__", "label"]
    )

  def test_render_and_build_api_docs_writes_deterministic_tree_and_prunes_stale_files(
      self,
  ) -> None:
    """Builds docs/api/index.md, lib pages, scripts index, and mcp page, pruning stale pages."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _write_text(
          os.path.join(tmpdir, "lib", "alpha.py"),
          '"""Alpha module."""\n\ndef greet(name: str) -> str:\n'
          '  """Greets a caller.\n\n  Args:\n    name: Caller name.\n\n  Returns:\n    Greeting string.\n  """\n'
          '  return f"hi {name}"\n',
      )
      _write_text(
          os.path.join(tmpdir, "scripts", "run_alpha.py"),
          '#!/usr/bin/env python3\n"""CLI wrapper for alpha."""\n',
      )
      _write_text(
          os.path.join(tmpdir, "mcp", "server.py"),
          '"""MCP server entrypoint."""\n\ndef ping() -> str:\n'
          '  """Returns pong.\n\n  Returns:\n    Static pong token.\n  """\n'
          '  return "pong"\n',
      )
      stale_path = os.path.join(tmpdir, "docs", "api", "lib", "obsolete.md")
      _write_text(stale_path, "# Obsolete\n")

      expected = render_api_tree(tmpdir)
      self.assertIn("docs/api/index.md", expected)
      self.assertIn("docs/api/lib/alpha.md", expected)
      self.assertIn("docs/api/scripts/index.md", expected)
      self.assertIn("docs/api/mcp/server.md", expected)
      self.assertIn("`greet(name: str) -> str`", expected["docs/api/lib/alpha.md"])
      self.assertIn("`scripts/run_alpha.py`", expected["docs/api/scripts/index.md"])
      self.assertIn("`ping() -> str`", expected["docs/api/mcp/server.md"])

      written = build_api_docs(tmpdir)
      self.assertEqual(sorted(written), sorted(expected.keys()))
      self.assertFalse(os.path.exists(stale_path))
      for rel_path, content in expected.items():
        with open(os.path.join(tmpdir, rel_path), "r", encoding="utf-8") as handle:
          self.assertEqual(handle.read(), content)

  def test_render_build_and_check_docs_supports_nested_lib_subpackages(self) -> None:
    """Recursively discovers nested lib subpackages, computes relative back-links, audits docstrings, and prunes empty stale dirs (GH-317)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _write_text(
          os.path.join(tmpdir, "lib", "__init__.py"),
          '"""Root lib package."""\n',
      )
      _write_text(
          os.path.join(tmpdir, "lib", "subpkg", "__init__.py"),
          '"""Nested subpackage."""\n',
      )
      _write_text(
          os.path.join(tmpdir, "lib", "subpkg", "helper.py"),
          '"""Nested helper module."""\n\ndef double(value: int) -> int:\n'
          '  """Doubles an integer.\n\n  Args:\n    value: Input integer.\n\n  Returns:\n    Doubled integer.\n  """\n'
          "  return value * 2\n",
      )
      _write_text(
          os.path.join(tmpdir, "lib", "subpkg", "__pycache__", "ignored.py"),
          "def broken(:\n",
      )
      _write_text(os.path.join(tmpdir, "scripts", "cli.py"), '#!/usr/bin/env python3\n"""CLI wrapper."""\n')
      _write_text(os.path.join(tmpdir, "mcp", "server.py"), '"""MCP server."""\n')
      _write_text(os.path.join(tmpdir, "README.md"), "# Demo\n\nSee [API](docs/api/index.md).\n")

      stale_dir = os.path.join(tmpdir, "docs", "api", "lib", "removed_pkg")
      stale_page = os.path.join(stale_dir, "old.md")
      _write_text(stale_page, "# Old\n")

      expected = render_api_tree(tmpdir)
      self.assertIn("docs/api/lib/subpkg/__init__.md", expected)
      self.assertIn("docs/api/lib/subpkg/helper.md", expected)
      self.assertIn("[Back to API Reference](../../index.md)", expected["docs/api/lib/subpkg/helper.md"])
      self.assertIn("[`lib/subpkg/helper.py`](lib/subpkg/helper.md)", expected["docs/api/index.md"])
      self.assertNotIn("ignored", "\n".join(expected.keys()))

      build_api_docs(tmpdir)
      self.assertFalse(os.path.exists(stale_page))
      self.assertFalse(os.path.exists(stale_dir))

      report_ok = check_docs(tmpdir)
      self.assertTrue(report_ok.ok, report_ok.all_errors())
      self.assertEqual(report_ok.python_files_checked, 5)

      # Undocumented function inside nested subpackage must be caught by check_docs.
      _write_text(
          os.path.join(tmpdir, "lib", "subpkg", "helper.py"),
          '"""Nested helper module."""\n\ndef double(value: int) -> int:\n  return value * 2\n',
      )
      build_api_docs(tmpdir)
      report_bad = check_docs(tmpdir)
      self.assertFalse(report_bad.ok)
      self.assertTrue(
          any("lib/subpkg/helper.py" in err for err in report_bad.docstring_errors),
          report_bad.docstring_errors,
      )

  def test_cli_build_and_check_detects_drift_and_passes_when_synced(self) -> None:
    """GenerateDocsScript build writes docs/api and check fails when a generated file drifts."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _write_text(
          os.path.join(tmpdir, "lib", "mod.py"),
          '"""Sample lib module."""\n\ndef ok() -> int:\n'
          '  """Returns zero.\n\n  Returns:\n    Integer zero.\n  """\n'
          "  return 0\n",
      )
      _write_text(
          os.path.join(tmpdir, "scripts", "mod.py"),
          '#!/usr/bin/env python3\n"""Sample script wrapper."""\n',
      )
      _write_text(
          os.path.join(tmpdir, "mcp", "server.py"),
          '"""Sample MCP module."""\n',
      )
      _write_text(os.path.join(tmpdir, "README.md"), "# Demo\n\nSee [API](docs/api/index.md).\n")

      out = io.StringIO()
      err = io.StringIO()
      code = GenerateDocsScript().execute(["build", "--repo-root", tmpdir], stdout=out, stderr=err)
      self.assertEqual(code, 0, err.getvalue())

      out_ok = io.StringIO()
      err_ok = io.StringIO()
      code_ok = GenerateDocsScript().execute(["check", "--repo-root", tmpdir], stdout=out_ok, stderr=err_ok)
      self.assertEqual(code_ok, 0, err_ok.getvalue())
      self.assertIn("API pages", out_ok.getvalue())

      # Mutate a generated page to verify check detects drift.
      _write_text(os.path.join(tmpdir, "docs", "api", "lib", "mod.md"), "# Drifted\n")
      out_bad = io.StringIO()
      err_bad = io.StringIO()
      code_bad = GenerateDocsScript().execute(["check", "--repo-root", tmpdir], stdout=out_bad, stderr=err_bad)
      self.assertNotEqual(code_bad, 0)
      self.assertIn("docs/api/lib/mod.md", err_bad.getvalue())

  def test_extract_module_doc_handles_async_posonly_varargs_and_bases(self) -> None:
    """Extracts class bases, async methods, posonly /, *args, kwonly, and **kwargs signatures."""
    source = (
        '"""Async signature sample."""\n\n'
        "class Child(BaseA, pkg.BaseB):\n"
        '  """Derived widget."""\n\n'
        '  async def fetch(self, a: int, /, b: str = "x", *args: int, flag: bool = False, **kwargs: str) -> bytes:\n'
        '    """Fetches payload.\n\n'
        "    Args:\n"
        "      a: Positional-only id.\n"
        "      b: Label.\n"
        "      args: Extra ids.\n"
        "      flag: Feature toggle.\n"
        "      kwargs: Extra headers.\n\n"
        "    Returns:\n"
        "      Raw response bytes.\n"
        '    """\n'
        '    return b""\n'
    )
    mod = extract_module_doc(source, "lib/async_sample.py")
    self.assertEqual(len(mod.classes), 1)
    cls = mod.classes[0]
    self.assertEqual(cls.bases, ("BaseA", "pkg.BaseB"))
    self.assertEqual(len(cls.methods), 1)
    method = cls.methods[0]
    self.assertTrue(method.is_async)
    self.assertEqual(
        method.signature,
        "(self, a: int, /, b: str = 'x', *args: int, flag: bool = False, **kwargs: str) -> bytes",
    )

  def test_cli_build_and_check_succeed_under_deleted_cwd_with_explicit_repo_root(
      self,
  ) -> None:
    """GenerateDocsScript works when ambient CWD is unlinked and --repo-root is supplied (GH-328)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _write_text(
          os.path.join(tmpdir, "lib", "mod.py"),
          '"""Sample lib module."""\n\ndef ok() -> int:\n'
          '  """Returns zero.\n\n  Returns:\n    Integer zero.\n  """\n'
          "  return 0\n",
      )
      _write_text(
          os.path.join(tmpdir, "scripts", "mod.py"),
          '#!/usr/bin/env python3\n"""Sample script wrapper."""\n',
      )
      _write_text(os.path.join(tmpdir, "mcp", "server.py"), '"""Sample MCP module."""\n')
      _write_text(os.path.join(tmpdir, "README.md"), "# Demo\n\nSee [API](docs/api/index.md).\n")

      with mock.patch("os.getcwd", side_effect=FileNotFoundError(2, "deleted cwd")):
        out_b = io.StringIO()
        err_b = io.StringIO()
        code_b = GenerateDocsScript().execute(
            ["build", "--repo-root", tmpdir], stdout=out_b, stderr=err_b
        )
        self.assertEqual(code_b, 0, err_b.getvalue())

        out_c = io.StringIO()
        err_c = io.StringIO()
        code_c = GenerateDocsScript().execute(
            ["check", "--repo-root", tmpdir], stdout=out_c, stderr=err_c
        )
        self.assertEqual(code_c, 0, err_c.getvalue())


class TestDocstringAuditorAndLinkChecker(unittest.TestCase):
  """Tests PEP 257 Google-style public docstring auditing and fenced-code-aware link checking (GH-344)."""

  def test_audit_public_docstrings_passes_clean_module_and_ignores_privates(self) -> None:
    """Passes valid Google-style public symbols and ignores private helpers and nested closures."""
    source = (
        '"""Clean sample module."""\n\n'
        "def _private_no_doc(x):\n"
        "  return x\n\n"
        "class _PrivateClass:\n"
        "  def undocumented(self, a):\n"
        "    return a\n\n"
        "def run_action(value: int) -> None:\n"
        '  """Runs an action with a nested helper.\n\n'
        "  Args:\n"
        "    value: Positive integer input.\n\n"
        "  Raises:\n"
        "    ValueError: If value is negative.\n"
        '  """\n'
        "  def _inner():\n"
        "    return 42\n"
        "  if value < 0:\n"
        '    raise ValueError("negative")\n'
        "  _inner()\n\n"
        "def iter_items(count: int):\n"
        '  """Yields integers up to count.\n\n'
        "  Args:\n"
        "    count: Number of items.\n\n"
        "  Yields:\n"
        "    Sequential integers.\n"
        '  """\n'
        "  for i in range(count):\n"
        "    yield i\n"
    )
    issues = audit_public_docstrings(source, "lib/clean.py")
    self.assertEqual(issues, [])

  def test_audit_public_docstrings_flags_missing_sections_and_param_mismatches(self) -> None:
    """Flags missing docstrings, missing Args/Returns/Raises, and wrong Args names."""
    source = (
        "def no_doc(x: int) -> int:\n"
        "  return x\n\n"
        "def bad_args(alpha: int, beta: str) -> str:\n"
        '  """Wrong args and missing returns.\n\n'
        "  Args:\n"
        "    alpha: First arg.\n"
        "    gamma: Stale arg name.\n"
        '  """\n'
        "  if alpha < 0:\n"
        '    raise RuntimeError("boom")\n'
        "  return beta\n"
    )
    issues = audit_public_docstrings(source, "lib/broken.py")
    joined = "\n".join(issues)
    self.assertIn("missing module docstring", joined)
    self.assertIn("no_doc: missing docstring", joined)
    self.assertIn("bad_args: Args missing parameter(s): beta", joined)
    self.assertIn("bad_args: Args documents unknown parameter(s): gamma", joined)
    self.assertIn("bad_args: missing 'Returns:' or 'Yields:' section", joined)
    self.assertIn("bad_args: missing 'Raises:' section", joined)

  def test_audit_public_docstrings_flags_stale_args_on_zero_param_function(self) -> None:
    """Flags stale or empty Args: sections on zero-parameter public functions."""
    source = (
        '"""Zero-param stale Args sample."""\n\n'
        "def stale_zero_param() -> int:\n"
        '  """Returns constant.\n\n'
        "  Args:\n"
        "    old_arg: Removed parameter.\n\n"
        "  Returns:\n"
        "    Integer constant.\n"
        '  """\n'
        "  return 1\n\n"
        "def empty_args_zero_param() -> None:\n"
        '  """Performs no-op.\n\n'
        "  Args:\n"
        '  """\n'
        "  return None\n"
    )
    issues = audit_public_docstrings(source, "lib/zero_args.py")
    joined = "\n".join(issues)
    self.assertIn("stale_zero_param: Args documents unknown parameter(s): old_arg", joined)
    self.assertIn("empty_args_zero_param:", joined)
    self.assertIn("Args", joined)

  def test_audit_public_docstrings_boundary_cases(self) -> None:
    """Checks missing class docstrings, explicit return None, bare raise, and *args/**kwargs."""
    source = (
        '"""Boundary audit module."""\n\n'
        "class MissingClassDoc:\n"
        "  pass\n\n"
        "def explicit_return_none(*args: int, **kwargs: str) -> None:\n"
        '  """Accepts varargs and returns None explicitly.\n\n'
        "  Args:\n"
        "    *args: Extra positional numbers.\n"
        "    **kwargs: Extra keyword values.\n"
        '  """\n'
        "  if not args and not kwargs:\n"
        "    return None\n\n"
        "def bare_reraise() -> None:\n"
        '  """Re-raises caught errors without requiring a Raises section."""\n'
        "  try:\n"
        "    pass\n"
        "  except ValueError:\n"
        "    raise\n"
    )
    issues = audit_public_docstrings(source, "lib/boundary.py")
    joined = "\n".join(issues)
    self.assertIn("MissingClassDoc: missing class docstring", joined)
    self.assertNotIn("explicit_return_none", joined)
    self.assertNotIn("bare_reraise", joined)

  def test_check_markdown_links_ignores_double_and_triple_backtick_inline_code(self) -> None:
    """Scrubs balanced multi-backtick inline code spans (such as ReST double backticks) before link scanning."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _write_text(
          os.path.join(tmpdir, "docs", "sample.md"),
          "# Sample\n\n"
          "ReST double backticks: ``See [FakeDouble](docs/double-missing.md)`` end.\n"
          "Triple inline code: ```Use `[FakeTriple](docs/triple-missing.md)` safely``` end.\n"
          "Real broken link: [Oops](missing-target.md).\n",
      )
      issues = check_markdown_links(tmpdir, ["docs/sample.md"])
      self.assertEqual(len(issues), 1, issues)
      self.assertIn("missing-target.md", issues[0])

  def test_check_docs_flags_missing_and_unexpected_stale_api_pages(self) -> None:
    """check_docs reports both missing expected API pages and unexpected stale API pages."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _write_text(
          os.path.join(tmpdir, "lib", "demo.py"),
          '"""Demo module."""\n\ndef ok() -> int:\n'
          '  """Returns one.\n\n  Returns:\n    Integer one.\n  """\n'
          "  return 1\n",
      )
      _write_text(os.path.join(tmpdir, "scripts", "demo.py"), '#!/usr/bin/env python3\n"""Demo CLI."""\n')
      _write_text(os.path.join(tmpdir, "mcp", "server.py"), '"""MCP stub."""\n')
      _write_text(os.path.join(tmpdir, "README.md"), "# Demo\n")
      build_api_docs(tmpdir)

      os.remove(os.path.join(tmpdir, "docs", "api", "lib", "demo.md"))
      _write_text(os.path.join(tmpdir, "docs", "api", "lib", "stale.md"), "# Stale\n")

      report = check_docs(tmpdir)
      self.assertFalse(report.ok)
      drift = "\n".join(report.api_drift_errors)
      self.assertIn("missing generated file 'docs/api/lib/demo.md'", drift)
      self.assertIn("unexpected stale file 'docs/api/lib/stale.md'", drift)

  def test_check_markdown_links_resolves_valid_flags_broken_and_ignores_fences(self) -> None:
    """Validates relative links outside code fences while ignoring fenced code blocks (SCAR-LOCAL-DATA-0001)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _write_text(os.path.join(tmpdir, "docs", "guide.md"), "# Guide\n")
      _write_text(
          os.path.join(tmpdir, "README.md"),
          "# Root\n\n"
          "Read [Guide](docs/guide.md#section) and [External](https://example.com/x).\n"
          "Inline code `[Ignored](docs/inline-missing.md)` should not fail.\n\n"
          "```markdown\n"
          "See [Fenced](docs/fenced-missing.md) inside code fence.\n"
          "```\n\n"
          "~~~markdown\n"
          "See [TildeFenced](docs/tilde-missing.md).\n"
          "~~~\n\n"
          "Broken link: [Oops](docs/missing.md).\n",
      )
      issues = check_markdown_links(tmpdir, ["README.md"])
      self.assertEqual(len(issues), 1, issues)
      self.assertIn("README.md", issues[0])
      self.assertIn("docs/missing.md", issues[0])

  def test_check_docs_combines_api_parity_docstrings_and_links(self) -> None:
    """check_docs reports explicit file counts and catches docstring and link defects."""
    with tempfile.TemporaryDirectory() as tmpdir:
      _write_text(
          os.path.join(tmpdir, "lib", "demo.py"),
          '"""Demo module."""\n\ndef bad(x: int) -> int:\n  return x\n',
      )
      _write_text(os.path.join(tmpdir, "scripts", "demo.py"), '#!/usr/bin/env python3\n"""Demo CLI."""\n')
      _write_text(os.path.join(tmpdir, "mcp", "server.py"), '"""MCP stub."""\n')
      _write_text(os.path.join(tmpdir, "README.md"), "# Demo\n\n[Bad](docs/nope.md)\n")
      build_api_docs(tmpdir)

      report = check_docs(tmpdir)
      self.assertFalse(report.ok)
      self.assertEqual(report.python_files_checked, 3)
      self.assertGreaterEqual(report.markdown_files_checked, 1)
      self.assertTrue(report.docstring_errors)
      self.assertTrue(report.link_errors)

  def test_repo_public_docstrings_are_compliant(self) -> None:
    """All public symbols in lib/, scripts/, and mcp/ (including nested subpackages) pass PEP 257 Google-style checks."""
    from lib.python_files import collect_python_files

    all_issues = []
    for pkg in ("lib", "scripts", "mcp"):
      pkg_dir = os.path.join(REPO_ROOT, pkg)
      for abs_path in collect_python_files(pkg_dir, base_dir=REPO_ROOT):
        rel_path = os.path.relpath(abs_path, REPO_ROOT).replace(os.sep, "/")
        with open(abs_path, "r", encoding="utf-8") as handle:
          source = handle.read()
        all_issues.extend(audit_public_docstrings(source, rel_path))
    self.assertEqual(
        all_issues,
        [],
        "Public docstring compliance issues:\n" + "\n".join(all_issues[:40]),
    )


class TestDocsTreeAndAccuracy(unittest.TestCase):
  """Tests README.md overhaul, docs/ progressive disclosure tree, and anti-drift invariants (GH-344)."""

  def test_readme_is_concise_accurate_and_links_to_docs(self) -> None:
    """README.md stays under 200 lines, removes stale claims, and links into docs/."""
    with open(os.path.join(REPO_ROOT, "README.md"), "r", encoding="utf-8") as handle:
      readme = handle.read()
    lines = readme.splitlines()
    self.assertLessEqual(
        len(lines), 200, f"README.md should stay concise (<= 200 lines), got {len(lines)}"
    )
    self.assertNotIn("assitant", readme.lower())
    self.assertNotIn("socratic intake prompt", readme.lower())
    self.assertNotIn("jira", readme.lower())
    self.assertNotIn("linear", readme.lower())
    self.assertNotIn("feat/1-health-endpoint", readme)
    self.assertNotIn("feat/<N+1>-<slug>", readme)
    self.assertIn("feat/local-", readme)
    self.assertIn("Codex", readme)
    self.assertIn("[`./hooks.json`](./hooks.json)", readme)
    self.assertIn("CHANGELOG.md", readme)
    for expected_doc in (
        "docs/index.md",
        "docs/usage.md",
        "docs/configuration.md",
        "docs/multi-agent.md",
        "docs/polyglot.md",
        "docs/architecture.md",
        "docs/scar-maintenance.md",
        "docs/api/index.md",
    ):
      self.assertIn(expected_doc, readme, f"README.md must link to {expected_doc}")

  def test_reference_manuals_and_notes_have_no_stale_drift(self) -> None:
    """Reference manuals and notes remove obsolete Socratic intake, Jira/Linear, and count drift."""
    with open(
        os.path.join(
            REPO_ROOT, "skills", "makeflow", "references", "00_quickstart_and_mental_model.md"
        ),
        "r",
        encoding="utf-8",
    ) as handle:
      r00 = handle.read()
    self.assertNotIn("15 executable targets", r00)
    self.assertNotIn("Start with Socratic invariant constraints:", r00)

    with open(
        os.path.join(
            REPO_ROOT, "skills", "makeflow", "references", "01_intake_and_branching.md"
        ),
        "r",
        encoding="utf-8",
    ) as handle:
      r01 = handle.read()
    self.assertNotIn("Jira or Linear", r01)

    with open(
        os.path.join(REPO_ROOT, "notes", "team_swarm_compatibility_notes.md"),
        "r",
        encoding="utf-8",
    ) as handle:
      swarm_notes = handle.read()
    self.assertNotIn("socratic-probe-writer", swarm_notes)
    self.assertNotIn("synthetic-scar-importer", swarm_notes)
    self.assertNotIn("five `invoke_subagent` roles", swarm_notes)
    self.assertIn("four `invoke_subagent` roles", swarm_notes)

    self.assertFalse(
        os.path.exists(os.path.join(REPO_ROOT, "notes", "sync_scars.md")),
        "notes/sync_scars.md should be promoted into docs/scar-maintenance.md",
    )
    with open(
        os.path.join(REPO_ROOT, "docs", "scar-maintenance.md"),
        "r",
        encoding="utf-8",
    ) as handle:
      scar_maint_doc = handle.read()
    self.assertIn("scripts/maintain_scars.py", scar_maint_doc)
    self.assertIn("pending", scar_maint_doc)
    self.assertIn("validate", scar_maint_doc)
    self.assertIn("save", scar_maint_doc)
    self.assertNotIn("make import-scars", scar_maint_doc)
    self.assertNotIn("make probe-scars", scar_maint_doc)

  def test_prose_docs_exist_and_relative_links_resolve(self) -> None:
    """All required docs/ prose guides exist and README.md + docs/ prose have zero broken links."""
    required_prose = [
        "README.md",
        "docs/index.md",
        "docs/usage.md",
        "docs/configuration.md",
        "docs/multi-agent.md",
        "docs/opencode.md",
        "docs/polyglot.md",
        "docs/architecture.md",
        "docs/scar-maintenance.md",
    ]
    for rel in required_prose:
      self.assertTrue(
          os.path.isfile(os.path.join(REPO_ROOT, rel)), f"Missing required doc: {rel}"
      )
    issues = check_markdown_links(REPO_ROOT, required_prose)
    self.assertEqual(issues, [], "\n".join(issues))

  def test_readme_and_license_include_no_warranty_and_accurate_claims(
      self,
  ) -> None:
    """README.md and LICENSE document no warranty of fitness for any purpose and accurate counts (GH-607)."""
    with open(os.path.join(REPO_ROOT, "README.md"), "r", encoding="utf-8") as fh:
      readme = fh.read()
    self.assertLessEqual(len(readme.splitlines()), 200)
    self.assertIn("six built-in mechanisms:", readme)
    self.assertNotIn("five built-in mechanisms", readme)
    self.assertIn("Python 3.9+", readme)
    self.assertIn("- **TDD Resources**:", readme)
    self.assertIn("### No Warranty", readme)
    no_warranty_sec = readme.split("### No Warranty", 1)[1].split("### ", 1)[0]
    self.assertIn("no warranty", no_warranty_sec.lower())
    self.assertIn("fitness for any", no_warranty_sec.lower())
    self.assertIn("as is", no_warranty_sec.lower())

    with open(os.path.join(REPO_ROOT, "LICENSE"), "r", encoding="utf-8") as fh:
      lic = fh.read()
    self.assertIn("MIT License", lic)
    self.assertIn(
        'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND', lic
    )
    self.assertIn("Bundled Synthetic Scars Database Compilation Notice", lic)
    self.assertIn("No Warranty of Fitness for Any Purpose", lic)
    disclaimer_sec = lic.split("No Warranty of Fitness for Any Purpose", 1)[1]
    self.assertIn("fitness for any", disclaimer_sec.lower())
    self.assertIn("skills/makeflow/data/scars_registry.db", disclaimer_sec)

  def test_config_json_example_has_brief_per_field_comments_and_loads_cleanly(
      self,
  ) -> None:
    """config.json.example uses <=50-char block and per-field $comment_<field> entries and loads cleanly (GH-607)."""
    import json
    from lib.config.agent_paths import PathContext
    from lib.config.defaults import DEFAULT_WORKFLOW_CONFIG
    from lib.config.loader import WorkflowConfigLoader

    example_path = os.path.join(REPO_ROOT, ".workflow", "config.json.example")
    with open(example_path, "r", encoding="utf-8") as fh:
      example_data = json.load(fh)

    def _strip_comments(obj: object) -> object:
      if isinstance(obj, dict):
        return {
            k: _strip_comments(v)
            for k, v in obj.items()
            if not k.startswith("$comment")
        }
      return obj

    def _audit_block(block: dict, path_label: str, *, require_block_comment: bool) -> None:
      keys = list(block.keys())
      if require_block_comment:
        self.assertIn("$comment", block, f"{path_label} missing block $comment")
        self.assertEqual(
            keys[0], "$comment", f"{path_label} must place $comment first"
        )
      for idx, key in enumerate(keys):
        val = block[key]
        if key.startswith("$comment"):
          self.assertIsInstance(
              val, str, f"{path_label}.{key} must be a string"
          )
          self.assertTrue(val.strip(), f"{path_label}.{key} must not be empty")
          self.assertLessEqual(
              len(val),
              50,
              f"{path_label}.{key} exceeds 50 chars ({len(val)}): {val!r}",
          )
          self.assertNotIn(";", val, f"{path_label}.{key} contains semicolon")
          if key != "$comment":
            self.assertTrue(
                key.startswith("$comment_"),
                f"{path_label}.{key} must use $comment_<field> naming",
            )
            target_field = key[len("$comment_") :]
            self.assertLess(
                idx + 1,
                len(keys),
                f"{path_label}.{key} is a trailing orphan comment key",
            )
            self.assertEqual(
                keys[idx + 1],
                target_field,
                f"{path_label}.{key} must immediately precede '{target_field}', found '{keys[idx + 1]}'",
            )
          continue

        if path_label != "<root>":
          expected_comment_key = f"$comment_{key}"
          self.assertGreater(
              idx,
              0,
              f"{path_label}.{key} missing preceding {expected_comment_key}",
          )
          self.assertEqual(
              keys[idx - 1],
              expected_comment_key,
              f"{path_label}.{key} must be immediately preceded by {expected_comment_key}, found {keys[idx - 1]}",
          )

        if isinstance(val, dict):
          is_worker_role = path_label == "workers"
          _audit_block(
              val,
              f"{path_label}.{key}" if path_label != "<root>" else key,
              require_block_comment=not is_worker_role,
          )

    _audit_block(example_data, "<root>", require_block_comment=True)
    # Negative falsification (NBO-3): trailing or misplaced orphan $comment_* must fail.
    with self.assertRaises(AssertionError):
      _audit_block(
          {
              "$comment": "Valid block comment",
              "$comment_enabled": "Valid field comment",
              "enabled": True,
              "$comment_orphan": "Trailing orphan comment",
          },
          "sample",
          require_block_comment=True,
      )
    self.assertEqual(_strip_comments(example_data), DEFAULT_WORKFLOW_CONFIG)

    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      wf_dir = os.path.join(ws_dir, ".workflow")
      os.makedirs(wf_dir, exist_ok=True)
      with open(os.path.join(wf_dir, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(example_data, fh, indent=2)
      loader = WorkflowConfigLoader(
          context=PathContext(
              workspace_dir=ws_dir,
              agent="gemini",
              home_dir=fake_home,
              plugin_root=REPO_ROOT,
          ),
          env={},
      )
      resolved, source = loader.get_workflow_config([ws_dir])
      self.assertIsNotNone(source)
      for section, expected_val in DEFAULT_WORKFLOW_CONFIG.items():
        self.assertEqual(
            resolved[section],
            expected_val,
            f"Loaded config section '{section}' drifted or leaked $comment keys",
        )

  def test_docs_and_ref13_conform_to_current_codebase(self) -> None:
    """docs/architecture.md, docs/usage.md, and ref 13 conform to current hooks, CI watcher, and config schema (GH-607)."""
    with open(
        os.path.join(REPO_ROOT, "docs", "architecture.md"), "r", encoding="utf-8"
    ) as fh:
      arch = fh.read()
    self.assertIn("lib/alert_sound.py", arch)
    self.assertIn("`assets/`", arch)
    self.assertIn("`adapters/`", arch)
    stop_line = [
        line for line in arch.splitlines() if "`Stop` (`scripts/stop_guard.py`)" in line
    ]
    self.assertTrue(stop_line, "docs/architecture.md missing Stop hook bullet")
    self.assertIn("audio", stop_line[0].lower())

    with open(
        os.path.join(REPO_ROOT, "docs", "usage.md"), "r", encoding="utf-8"
    ) as fh:
      usage = fh.read()
    self.assertIn("review.incrementalReaudit", usage)
    self.assertIn("review.autoRemediate", usage)
    self.assertIn("scripts/wait_ci.py", usage)

    with open(
        os.path.join(
            REPO_ROOT,
            "skills",
            "makeflow",
            "references",
            "13_configuration_and_user_preferences.md",
        ),
        "r",
        encoding="utf-8",
    ) as fh:
      ref13 = fh.read()
    for token in (
        "MAKEFILE_WORKFLOW_RELEASE_PROMPT_ON_FINISH",
        "MAKEFILE_WORKFLOW_WORKSPACE",
        "MAKEFLOW_SCARS_DB",
        "release.promptOnFinish",
        '"schedulePollMode": "approve"',
        '"promptOnFinish": true',
        "scar_telemetry.db",
    ):
      self.assertIn(token, ref13, f"ref 13 missing '{token}'")


class TestCorePromptDocLifecycleHardening(unittest.TestCase):
  """Tests automatic end-to-end documentation maintenance rules in core Makeflow prompts (GH-344)."""

  def _read(self, rel_path: str) -> str:
    """Reads a repository file as UTF-8 text.

    Args:
      rel_path: POSIX-style path relative to REPO_ROOT.

    Returns:
      Full UTF-8 file contents.
    """
    with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as handle:
      return handle.read()

  def test_target15_and_target20_prompts_inventory_and_audit_doc_impact(self) -> None:
    """Target 15 and Target 20 prompts require prose doc inventory and Socratic doc impact audit."""
    aw = self._read("agents/archaeology-worker.md")
    self.assertIn("README.md", aw)
    self.assertIn("docs/", aw)
    self.assertIn("SCAR-DOC-0016", aw)

    r02 = self._read("skills/makeflow/references/02_archaeology_and_planning.md")
    self.assertIn("**Documentation Impact and Tree Synchronization**", r02)
    self.assertIn("13. **Documentation Impact and Tree Synchronization", r02)
    self.assertIn("README.md", r02)

  def test_target30_target50_and_scar_proc_159_enforce_doc_updates_and_tree_checks(
      self,
  ) -> None:
    """Target 30, Target 50, SKILL.md, AGENTS.md, and SCAR-PROC-0159 enforce automatic doc sync."""
    tdd = self._read("agents/tdd-worker.md")
    self.assertIn("SCAR-PROC-0159", tdd)
    self.assertIn("documentation tree", tdd.lower())

    r03 = self._read("skills/makeflow/references/03_tdd_and_code_quality.md")
    refactor_sec = r03.split("### Phase 3: Refactor", 1)[1].split("## 3.", 1)[0]
    self.assertIn("SCAR-PROC-0159", refactor_sec)
    self.assertIn("documentation tree", refactor_sec.lower())

    r05 = self._read("skills/makeflow/references/05_pre_commit_hygiene.md")
    self.assertIn("SCAR-PROC-0159", r05)
    self.assertIn("documentation tree", r05.lower())

    proc_scar = self._read("skills/makeflow/references/scars/process.md")
    scar_159 = proc_scar.split("### SCAR-PROC-0159", 1)[1].split("### SCAR-", 1)[0]
    self.assertIn("README.md", scar_159)
    self.assertIn("Target 30", scar_159)
    self.assertIn("Target 50", scar_159)

    skill_md = self._read("skills/makeflow/SKILL.md")
    self.assertIn("SCAR-PROC-0159", skill_md)
    self.assertLessEqual(len(skill_md.encode("utf-8")), 24576)

    agents_md = self._read("rules/AGENTS.md")
    self.assertIn("SCAR-PROC-0159", agents_md)
    self.assertLessEqual(len(agents_md.encode("utf-8")), 24000)


class TestMakefileDocsWiringAndLiveParity(unittest.TestCase):
  """Tests Makefile docs targets and live repository check_docs parity (GH-344)."""

  def test_makefile_defines_docs_targets_and_wires_docs_check(self) -> None:
    """Makefile defines docs, docs-check, test-docs, and invokes docs-check inside test."""
    with open(os.path.join(REPO_ROOT, "Makefile"), "r", encoding="utf-8") as handle:
      mk_text = handle.read()
    for target in ("docs:", "docs-check:", "test-docs:"):
      self.assertIn(target, mk_text, f"Makefile missing '{target}'")
    self.assertIn("scripts/generate_docs.py", mk_text)
    self.assertIn("\ntest: _test-body\n", mk_text)
    test_sec = mk_text.split("\n_test-body: test-static\n", 1)[1].split(
        "\nsetup-venv:", 1
    )[0]
    self.assertIn("docs-check", test_sec)

  def test_live_repo_docs_check_passes_with_explicit_denominators(self) -> None:
    """Live repository passes check_docs with zero drift, docstring, or link errors."""
    report = check_docs(REPO_ROOT)
    self.assertGreaterEqual(report.python_files_checked, 70)
    self.assertGreaterEqual(report.api_pages_checked, 55)
    self.assertGreaterEqual(report.markdown_files_checked, 60)
    self.assertTrue(
        report.ok,
        "Live check_docs failed:\n" + "\n".join(report.all_errors()[:40]),
    )


if __name__ == "__main__":
  unittest.main()

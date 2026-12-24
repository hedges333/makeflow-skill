#!/usr/bin/env python3
"""Hermetic contract tests for PowerShell synthetic scars and idiomatic defaults (GH-467).

Verifies skills/makeflow/references/polyglot/powershell.md strict static-analysis
defaults, Testable Script Pattern (Runner), Idiomatic Design Defaults, and
curated permissive lookup links, all 37 PowerShell per-scar JSON files under
skills/makeflow/data/scars/powershell/, compiled rows in
skills/makeflow/data/scars_registry.db using read-only SQLite URI opens,
ScarCandidateValidator/probe/keyword/SPDX provenance contracts, negative
falsification with concrete diagnostic assertions, happy-path FTS5 and MCP
workflow_query_scars recall, cross-language isolation, and isolated upstream
sync survival (SCAR-TEST-0008, SCAR-TEST-0045, SCAR-TEST-0050, SCAR-ARCH-0005,
SCAR-LANG-PYTHON-I18N-0001).
"""

import json
import os
import re
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.builder import (  # noqa: E402
    CANONICAL_SCAR_JSON_FIELDS,
    check_scars_db_parity,
    load_scar_json_files,
)
from lib.scars.candidate import (  # noqa: E402
    _CONTRACTION_RE,
    ScarCandidateValidator,
    count_words_in_sentence,
    split_into_sentences,
    validate_socratic_probe,
)
from lib.scars.db import (  # noqa: E402
    query_scars,
    validate_provenance_fields,
)
from lib.scars.spans import _strip_protected_and_inline_code  # noqa: E402
import mcp.server as mcp_server  # noqa: E402
from tests.scar_contract_helpers import (  # noqa: E402
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
    fetch_scar_row_readonly,
)

POWERSHELL_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "powershell.md"
)
SCARS_JSON_ROOT = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
POWERSHELL_SCARS_DIR = os.path.join(SCARS_JSON_ROOT, "powershell")
PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Strict Mode and Parameter Contracts",
    "### Output Streams and Pipeline Discipline",
    "### Collections, Null Handling, and Comparisons",
    "### Error Handling and Native Commands",
    "### Strings, Encoding, Paths, and Serialization",
    "### Modules, Scopes, ScriptBlocks, and Classes",
    "### Concurrency, Remoting, and Performance",
    "### Security and Pester v5 Testing",
)

EXPECTED_LOOKUP_URLS = (
    "https://learn.microsoft.com/en-us/powershell/scripting/overview",
    "https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_pipelines",
    "https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_error_handling",
    "https://learn.microsoft.com/en-us/powershell/scripting/learn/deep-dives/everything-about-arrays",
    "https://learn.microsoft.com/en-us/powershell/scripting/learn/deep-dives/everything-about-null",
    "https://learn.microsoft.com/en-us/powershell/scripting/learn/deep-dives/everything-about-hashtable",
    "https://learn.microsoft.com/en-us/powershell/scripting/dev-cross-plat/performance/script-authoring-considerations",
    "https://learn.microsoft.com/en-us/powershell/utility-modules/psscriptanalyzer/rules/list-of-psscriptanalyzer-rules",
    "https://pester.dev/docs/usage/discovery-and-run",
    "https://github.com/PowerShell/platyPS",
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "powershellpracticeandstyle",
    "poshcode",
    "cc-by-sa",
    "powershell in action",
    "month of lunches",
)


def _ps_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled PowerShell scar.

  Args:
    scar_id: Canonical SCAR-LANG-POWERSHELL-* identifier.
    category: Canonical uppercase domain category code.
    mf_targets: Expected Makeflow integer target tuple.
    expected_license: Expected permissive SPDX license identifier.
    trigger_queries: Happy-path FTS5 query strings expected to recall the scar.
    has_circuit_breaker: Whether circuit_breaker must be non-empty.

  Returns:
    Immutable ScarContractSpec instance.
  """
  return ScarContractSpec(
      scar_id=scar_id,
      category=category,
      category_slug=category.lower(),
      languages=("powershell",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=("WORKFLOW",),
      min_keywords=7,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_TOKENS,
  )


BATCH_ONE_SPECS: tuple[ScarContractSpec, ...] = (
    # DATA (6)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell return array from function",
            "powershell write-output noenumerate",
            "powershell unary comma operator array",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell array comparison operator",
            "powershell contains notcontains operator",
            "powershell if condition array compare",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell case sensitive hashtable",
            "powershell stringcomparer ordinal dictionary",
            "powershell exact string comparison ceq",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell automationnull versus null",
            "powershell pipe null to foreach-object",
            "powershell foreach loop null variable",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell clone hashtable deep copy",
            "powershell copy nested hashtable",
            "powershell shallow copy hashtable",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell remove keys while iterating hashtable",
            "powershell modify hashtable in foreach",
            "powershell hashtable keys snapshot array",
        ),
    ),
    # ERR (5)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell try catch cmdlet",
            "powershell terminating exception handling",
            "powershell stop preference try block",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell module preference variable scope",
            "powershell psm1 session state scope",
            "powershell caller preference inheritance",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell redirect native stderr 2>&1",
            "powershell capture git output stderr",
            "powershell remoteexception native stderr",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-ERR-0004",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell check native command exit code",
            "powershell lastexitcode check",
            "powershell external executable status check",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-ERR-0005",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell advanced function terminating exception",
            "powershell cmdletbinding report problem",
            "powershell custom cmdlet stop pipeline",
        ),
    ),
    # FAIL (3)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-FAIL-0001",
        "FAIL",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell function return extra objects",
            "powershell suppress method return value",
            "powershell discard output null assignment",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-FAIL-0002",
        "FAIL",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell foreach-object skip item",
            "powershell break inside pipeline scriptblock",
            "powershell continue inside foreach-object",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-FAIL-0003",
        "FAIL",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell set-strictmode version",
            "powershell strict mode count property",
            "powershell psobject properties lookup",
        ),
    ),
    # SYNTAX (4)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-SYNTAX-0001",
        "SYNTAX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell call function multiple arguments",
            "powershell parentheses comma arguments",
            "powershell argument mode versus expression mode",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-SYNTAX-0002",
        "SYNTAX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell string interpolation object property",
            "powershell subexpression inside double quotes",
            "powershell format operator -f string",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-SYNTAX-0003",
        "SYNTAX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell switch statement break",
            "powershell switch regex multiple matches",
            "powershell switch array iteration",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-SYNTAX-0004",
        "SYNTAX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell split string on dot",
            "powershell split simplematch option",
            "powershell split windows path backslash",
        ),
    ),
)

BATCH_TWO_SPECS: tuple[ScarContractSpec, ...] = (
    # WIRE (4)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-WIRE-0001",
        "WIRE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell convertto-json depth parameter",
            "powershell serialize nested object json",
            "powershell rest api json payload",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-WIRE-0002",
        "WIRE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell convertto-json single item array",
            "powershell convertto-json asarray switch",
            "powershell force json array output",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-WIRE-0003",
        "WIRE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell convertfrom-json ashashtable",
            "powershell parse json case sensitive keys",
            "powershell json dynamic map keys",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-WIRE-0004",
        "WIRE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell export-csv notypeinformation",
            "powershell export-csv heterogeneous objects",
            "powershell normalize properties before csv",
        ),
    ),
    # STORAGE (4)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell literalpath versus path",
            "powershell filenames with square brackets",
            "powershell test-path wildcard brackets",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-STORAGE-0002",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell net file relative path",
            "powershell environment currentdirectory versus pwd",
            "powershell getunresolvedproviderpathfrompspath",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-STORAGE-0003",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell get-content raw switch",
            "powershell read json file text",
            "powershell multiline regex file content",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-STORAGE-0004",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell write utf8 without bom",
            "powershell out-file line wrapping width",
            "powershell set-content encoding utf8nobom",
        ),
    ),
    # SEC (3)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell import-powershelldatafile psd1",
            "powershell dynamic command execution call operator",
            "powershell parse psd1 config safely",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell start-process argumentlist spaces",
            "powershell pass arguments native executable",
            "powershell psnativecommandargumentpassing standard",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell secretmanagement vault credentials",
            "powershell invoke-restmethod authentication bearer token",
            "powershell securestring cross platform linux",
        ),
    ),
    # CONC (2)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell foreach-object parallel runspace",
            "powershell concurrentdictionary concurrentbag threadsafe",
            "powershell start-threadjob shared state",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell throttlelimit parallel workers",
            "powershell wait-job timeout cleanup",
            "powershell runspacepool dispose close",
        ),
    ),
    # ARCH (2)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell class module reload",
            "powershell import-module force class type",
            "powershell using module export class",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-4.0",
        (
            "powershell dynamic variable scoping",
            "powershell function parent scope variable",
            "powershell explicit param block inputs",
        ),
    ),
    # PERF (2)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell array addition loop performance",
            "powershell accumulate items foreach loop",
            "powershell generic list add collection",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-PERF-0002",
        "PERF",
        EXEC_TARGETS,
        "CC-BY-4.0",
        (
            "powershell invoke-webrequest download speed",
            "powershell progresspreference silentlycontinue http",
            "powershell usebasicparsing headless ci",
        ),
    ),
    # TEST (2)
    _ps_spec(
        "SCAR-LANG-POWERSHELL-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        "Apache-2.0",
        (
            "pester v5 beforediscovery beforeall",
            "pester discovery phase run phase",
            "pester import-module in beforeall",
        ),
    ),
    _ps_spec(
        "SCAR-LANG-POWERSHELL-TEST-0002",
        "TEST",
        EXEC_TARGETS,
        "Apache-2.0",
        (
            "pester mock modulename internal calls",
            "pester should invoke modulename",
            "pester stub external cmdlet module",
        ),
    ),
)

POWERSHELL_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    BATCH_ONE_SPECS + BATCH_TWO_SPECS
)


def _extract_h2_section(markdown: str, heading: str) -> str:
  """Extract the body of one level-2 Markdown section up to the next H2 heading.

  Args:
    markdown: Full Markdown document text.
    heading: Exact H2 heading title without leading ``## ``.

  Returns:
    Section body text, or an empty string when the heading is absent.
  """
  marker = f"## {heading}"
  start = markdown.find(marker)
  if start < 0:
    return ""
  body_start = start + len(marker)
  next_h2 = markdown.find("\n## ", body_start)
  if next_h2 < 0:
    return markdown[body_start:]
  return markdown[body_start:next_h2]


def _prose_lines_outside_fences(section_text: str) -> list[str]:
  """Collect non-heading prose lines outside triple-backtick code fences.

  Args:
    section_text: Markdown section body.

  Returns:
    List of stripped prose lines outside fenced code blocks.
  """
  lines: list[str] = []
  in_fence = False
  for raw_line in section_text.splitlines():
    stripped = raw_line.strip()
    if stripped.startswith("```"):
      in_fence = not in_fence
      continue
    if in_fence or not stripped or stripped.startswith("#"):
      continue
    lines.append(stripped)
  return lines


class TestPowerShellPolyglotGuideDefaults(unittest.TestCase):
  """Slice 1: Verify powershell.md Runner pattern, Idiomatic Defaults, and lookup links."""

  def _read(self, path: str) -> str:
    """Read UTF-8 file text from disk with explicit encoding."""
    with open(path, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_guide_preserves_existing_sections_and_strict_linter_commands(self) -> None:
    """powershell.md preserves GH-181/GH-198 compatibility tokens and documents strict linting."""
    content = self._read(POWERSHELL_GUIDE_PATH)
    for heading in (
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Isolation",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
    ):
      with self.subTest(heading=heading):
        self.assertIn(heading, content)

    for token in (
        "Public/",
        "Private/",
        ".Tests.ps1",
        ".SYNOPSIS",
        ".PARAMETER",
        ".EXAMPLE",
        "platyPS",
        "Invoke-Pester",
        "Invoke-ScriptAnalyzer",
        "-Severity",
    ):
      with self.subTest(token=token):
        self.assertIn(token, content)

  def test_guide_includes_six_stage_testable_script_pattern_runner(self) -> None:
    """powershell.md includes Testable Script Pattern (Runner) implementing SCAR-ARCH-0005."""
    content = self._read(POWERSHELL_GUIDE_PATH)
    self.assertIn("## Testable Script Pattern (Runner)", content)
    section = _extract_h2_section(content, "Testable Script Pattern (Runner)")
    self.assertTrue(section.strip(), "Testable Script Pattern (Runner) must be non-empty")
    self.assertIn("```powershell", section)

    for expected_token in (
        "SCAR-ARCH-0005",
        "Invoke-ScriptRunner",
        "System.IO.TextReader",
        "System.IO.TextWriter",
        "ParseArgs",
        "Setup",
        "Run",
        "Cleanup",
        "try",
        "catch",
        "finally",
        "return $exitCode",
    ):
      with self.subTest(token=expected_token):
        self.assertIn(expected_token, section)

    prose = "\n".join(_prose_lines_outside_fences(section))
    prose_only = _strip_protected_and_inline_code(prose)
    self.assertNotIn(";", prose_only)
    self.assertNotIn("\u2014", prose_only)
    self.assertIsNone(_CONTRACTION_RE.search(prose_only))
    for sent in split_into_sentences(prose):
      wc = count_words_in_sentence(sent)
      self.assertLessEqual(
          wc, 25, f"Runner prose sentence exceeds 25 words ({wc}): {sent}"
      )

  def test_guide_has_structured_idiomatic_design_defaults_under_80_bullets(
      self,
  ) -> None:
    """Idiomatic Design Defaults has 8 topical subheadings and 50..80 Simple English bullets."""
    content = self._read(POWERSHELL_GUIDE_PATH)
    self.assertIn("## Idiomatic Design Defaults", content)
    section = _extract_h2_section(content, "Idiomatic Design Defaults")
    self.assertTrue(section.strip(), "Idiomatic Design Defaults must be non-empty")

    subheadings = [
        line.strip() for line in section.splitlines() if line.startswith("### ")
    ]
    self.assertEqual(tuple(subheadings), EXPECTED_IDIOMATIC_SUBHEADINGS)

    bullets = [
        line.strip() for line in section.splitlines() if line.startswith("- ")
    ]
    self.assertGreaterEqual(
        len(bullets),
        50,
        f"Expected comprehensive defaults (>= 50 bullets), found {len(bullets)}",
    )
    self.assertLessEqual(
        len(bullets),
        80,
        f"Idiomatic Design Defaults must stay <= 80 bullets, found {len(bullets)}",
    )

    for required_theme in (
        "[CmdletBinding()]",
        "Set-StrictMode",
        "$ErrorActionPreference = 'Stop'",
        "$null -eq",
        "$null =",
        "@params",
        "Verb-Noun",
        "-LiteralPath",
        "ConvertTo-Json",
        "-Depth",
        "Write-Output -NoEnumerate",
        "$LASTEXITCODE",
        "ForEach-Object -Parallel",
        "BeforeAll",
        "-ModuleName",
    ):
      with self.subTest(theme=required_theme):
        self.assertIn(required_theme, section)

    prose = "\n".join(_prose_lines_outside_fences(section))
    prose_only = _strip_protected_and_inline_code(prose)
    self.assertNotIn(";", prose_only)
    self.assertNotIn("\u2014", prose_only)
    self.assertIsNone(_CONTRACTION_RE.search(prose_only))
    for bullet in bullets:
      body = re.sub(r"^-\s+", "", bullet)
      for sent in split_into_sentences(body):
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            20,
            f"Idiomatic bullet sentence exceeds 20 words ({wc}): {sent}",
        )

  def test_guide_and_scars_enforce_net_types_runner_stop_and_cross_version_paths(
      self,
  ) -> None:
    """Guide and scars use real .NET types, local Runner stop preference, and 5.1/7+ paths."""
    content = self._read(POWERSHELL_GUIDE_PATH)
    self.assertIn("[System.Text.UTF8Encoding]::new($false)", content)
    self.assertNotIn("[System.IO.UTF8Encoding]", content)
    self.assertIn("a preserved array wrapper", content)
    self.assertNotIn("unrolled array wrapper", content)

    runner_section = _extract_h2_section(
        content, "Testable Script Pattern (Runner)"
    )
    self.assertIn("$ErrorActionPreference = 'Stop'", runner_section)

    storage2 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-POWERSHELL-STORAGE-0002"
    )
    self.assertIsNotNone(storage2)
    assert storage2 is not None
    self.assertIn(
        "$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath",
        storage2["reflex"],
    )
    self.assertNotIn(
        "[System.IO.Path]::GetFullPath($path, $PWD.ProviderPath)",
        storage2["reflex"],
    )

    for excluded_id in (
        "SCAR-LANG-POWERSHELL-ARCH-0003",
        "SCAR-LANG-POWERSHELL-FAIL-0004",
        "SCAR-LANG-POWERSHELL-SYNTAX-0005",
    ):
      with self.subTest(excluded_id=excluded_id):
        self.assertIsNone(
            fetch_scar_row_readonly(BUNDLED_SCARS_DB, excluded_id)
        )

  def test_guide_has_permissive_lookup_resources_and_excludes_non_permissive_sources(
      self,
  ) -> None:
    """Authoritative Lookup Resources lists verified permissive URLs and excludes copyleft/books."""
    content = self._read(POWERSHELL_GUIDE_PATH)
    self.assertIn("## Authoritative Lookup Resources", content)
    resources = _extract_h2_section(content, "Authoritative Lookup Resources")
    for expected_url in EXPECTED_LOOKUP_URLS:
      with self.subTest(url=expected_url):
        self.assertIn(expected_url, resources)

    lowered = content.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      with self.subTest(forbidden=forbidden):
        self.assertNotIn(
            forbidden,
            lowered,
            f"powershell.md must exclude non-permissive reference '{forbidden}'",
        )


class TestPowerShellDomainScarsSchemaAndValidators(unittest.TestCase):
  """Slice 2: Verify PowerShell JSON source files, schema contracts, and DB parity."""

  def test_all_powershell_scars_json_and_bundled_db_contracts(self) -> None:
    """Every PowerShell scar exists as a 24-key JSON file and passes DB contract checks."""
    self.assertTrue(
        os.path.isdir(POWERSHELL_SCARS_DIR), f"Missing {POWERSHELL_SCARS_DIR}"
    )
    _, load_errors = load_scar_json_files(SCARS_JSON_ROOT)
    self.assertEqual(load_errors, [], f"JSON loader errors: {load_errors}")

    disk_json_files = sorted(
        name
        for name in os.listdir(POWERSHELL_SCARS_DIR)
        if name.endswith(".json")
    )
    expected_json_files = sorted(
        f"{spec.scar_id}.json" for spec in POWERSHELL_SCAR_SPECS
    )
    self.assertEqual(disk_json_files, expected_json_files)

    validator = ScarCandidateValidator()
    for spec in POWERSHELL_SCAR_SPECS:
      json_path = os.path.join(POWERSHELL_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        self.assertTrue(
            os.path.isfile(json_path), f"Missing JSON file: {json_path}"
        )
        with open(json_path, "r", encoding="utf-8") as handle:
          raw_text = handle.read()
        self.assertTrue(
            raw_text.endswith("\n"), f"{json_path} must end with newline"
        )
        parsed = json.loads(raw_text)
        self.assertEqual(
            tuple(parsed.keys()),
            CANONICAL_SCAR_JSON_FIELDS,
            f"{spec.scar_id}.json keys must match CANONICAL_SCAR_JSON_FIELDS order",
        )
        assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, SCARS_JSON_ROOT)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_validators_reject_malformed_powershell_scar_mutations_with_specific_diagnostics(
      self,
  ) -> None:
    """Negative falsification rejects bad prose, probes, and copyleft licenses (SCAR-TEST-0050)."""
    validator = ScarCandidateValidator()
    for spec in (
        POWERSHELL_SCAR_SPECS[0],
        POWERSHELL_SCAR_SPECS[6],
        POWERSHELL_SCAR_SPECS[20],
        POWERSHELL_SCAR_SPECS[-1],
    ):
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_negative_falsification(
            self, BUNDLED_SCARS_DB, spec.scar_id, validator=validator
        )
        row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, spec.scar_id)
        self.assertIsNotNone(row)
        assert row is not None

        semi_row = dict(row, wound=f"{row['wound']}; forbidden semicolon.")
        semi_errs = validator.validate(semi_row)
        self.assertTrue(
            any("semicolon" in err.lower() for err in semi_errs),
            f"Expected semicolon diagnostic, got {semi_errs}",
        )

        emdash_row = dict(
            row, reflex=f"{row['reflex']} \u2014 forbidden em-dash."
        )
        emdash_errs = validator.validate(emdash_row)
        self.assertTrue(
            any("em-dash" in err.lower() for err in emdash_errs),
            f"Expected em-dash diagnostic, got {emdash_errs}",
        )

        probe_errs = validate_socratic_probe("Not a question.", spec.scar_id)
        self.assertTrue(
            any("end with '?'" in err.lower() for err in probe_errs),
            f"Expected question-mark diagnostic, got {probe_errs}",
        )

        cc_sa_errs = validate_provenance_fields(
            "CC-BY-SA-4.0",
            "PoshCode PowerShellPracticeAndStyle",
            "https://example.invalid/style",
            scar_id=spec.scar_id,
            require_permissive_license=True,
        )
        self.assertTrue(
            any("permissive allowlist" in err.lower() for err in cc_sa_errs),
            f"Expected permissive allowlist rejection for CC-BY-SA-4.0, got {cc_sa_errs}",
        )


class TestPowerShellDomainScarsDiscoveryAndSync(unittest.TestCase):
  """Slice 3: Verify FTS5 discovery, MCP recall, isolation, and sync survival."""

  def test_happy_path_fts5_discovery_for_all_37_powershell_scars(self) -> None:
    """Every PowerShell scar is discoverable by ID, happy-path keywords, language, and targets."""
    self.assertEqual(len(POWERSHELL_SCAR_SPECS), 37)
    for spec in POWERSHELL_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="quantum entanglement orbital ephemeris",
        language="powershell",
        limit=10,
    )
    self.assertEqual(unrelated, [])

  def test_mcp_workflow_query_scars_discovers_powershell_scars_and_isolates_languages(
      self,
  ) -> None:
    """MCP workflow_query_scars recalls curated PowerShell scars and isolates other languages."""
    mcp_cases = (
        ("powershell return array from function", "SCAR-LANG-POWERSHELL-DATA-0001"),
        ("powershell try catch cmdlet", "SCAR-LANG-POWERSHELL-ERR-0001"),
        ("powershell function return extra objects", "SCAR-LANG-POWERSHELL-FAIL-0001"),
        ("powershell convertto-json depth parameter", "SCAR-LANG-POWERSHELL-WIRE-0001"),
        ("powershell literalpath versus path", "SCAR-LANG-POWERSHELL-STORAGE-0001"),
        ("pester mock modulename internal calls", "SCAR-LANG-POWERSHELL-TEST-0002"),
    )
    for query_text, expected_id in mcp_cases:
      with self.subTest(query=query_text, expected_id=expected_id):
        resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": query_text,
                "language": "powershell",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        returned_ids = [s["id"] for s in payload["scars"]]
        self.assertIn(expected_id, returned_ids)

    python_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="powershell convertto-json depth",
        language="python",
        limit=10,
    )
    self.assertFalse(
        any(r["id"].startswith("SCAR-LANG-POWERSHELL-") for r in python_hits),
        f"PowerShell scars must not bleed into language='python': {python_hits}",
    )

  def test_powershell_scars_survive_isolated_upstream_sync(self) -> None:
    """All 37 Makeflow PowerShell scars survive mocked upstream sync on an isolated DB copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in POWERSHELL_SCAR_SPECS],
    )


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic contract tests for Bash / POSIX Shell scars and idiomatic guide (GH-461).

Verifies the structured Idiomatic Design Defaults and lookup resource links in
skills/makeflow/references/polyglot/bash_shell.md, all 25 vetted Bash per-scar
JSON files under skills/makeflow/data/scars/bash/, compiled rows in
skills/makeflow/data/scars_registry.db using read-only SQLite URI opens,
ScarCandidateValidator/probe/keyword/SPDX provenance contracts, happy-path FTS5
and MCP retrieval, negative falsification, and isolated sync-scars survival
(SCAR-TEST-0008, SCAR-TEST-0045, SCAR-TEST-0050, SCAR-SYS-0005).
"""

import json
import os
import re
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    check_scars_db_parity,
    load_scar_json_files,
)
from lib.scars.candidate import ScarCandidateValidator, validate_socratic_probe
from lib.scars.db import query_scars, validate_provenance_fields
from lib.scars.spans import _strip_protected_and_inline_code
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
    fetch_scar_row_readonly,
)

BASH_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "bash_shell.md"
)
GIT_AND_SHELL_SPOKE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "scars", "git_and_shell.md"
)
SCARS_JSON_ROOT = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
BASH_SCARS_DIR = os.path.join(SCARS_JSON_ROOT, "bash")

BATCH_ONE_SPECS = (
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-CONC-0001",
        title="Atomic Directory or `flock` Locking Over Check-Then-Create Lockfiles",
        category="CONC",
        category_slug="conc",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "shell script mutual exclusion",
            "bash lock directory mkdir",
            "util-linux flock -n bash",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-ENV-0001",
        title="Locale Drift Breaking `sort`, `comm`, Character Ranges, and Decimal Parsing",
        category="ENV",
        category_slug="env",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "bash sort comm pipeline",
            "awk decimal number formatting",
            "LC_NUMERIC=C awk decimal",
            "LC_COLLATE=C sort join bash",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-ENV-0002",
        title="Bash Dynamic Scoping Collisions and Sourced `readonly` Re-Declaration",
        category="ENV",
        category_slug="env",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "bash nameref local -n",
            "readonly variable include guard",
            "declare -r sourced guard bash",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-ERR-0001",
        title="Immediate Capture of `$?` and `PIPESTATUS` Before Diagnostic Commands",
        category="ERR",
        category_slug="err",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "bash PIPESTATUS array check",
            "capture pipeline exit codes",
            "inspect tee pipeline exit code",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-FAIL-0001",
        title="Recursive `set -e` Suppression Inside Functions Called in Conditionals or `||`/`&&`",
        category="FAIL",
        category_slug="fail",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "bash set -e function conditional",
            "bash errexit behavior functions",
            "explicit return 1 bash function",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-FAIL-0002",
        title="Arithmetic `(( count++ ))` Zero-Evaluation Abort Under `set -e`",
        category="FAIL",
        category_slug="fail",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "bash increment loop counter",
            "bash let increment variable",
            "pre-increment (( ++count )) bash",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-FAIL-0003",
        title="SIGPIPE Exit 141 Pipeline Abort Under `set -o pipefail` with Early Readers",
        category="FAIL",
        category_slug="fail",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "bash pipeline head grep -q",
            "shell pipe buffer behavior",
            "SIGPIPE exit code 141 bash",
            "sed 1q pipeline early reader",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SCRIPT-0005",
        title="Shell Complexity Threshold and Migration to a Typed Language",
        category="SCRIPT",
        category_slug="script",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "choose bash versus python script",
            "parse json yaml in bash",
            "migrate shell script to python go",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SCRIPT-0006",
        title="Side-Effect-Free Sourced Libraries and Caller Shell Option Preservation",
        category="SCRIPT",
        category_slug="script",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "sourced bash library structure",
            "BASH_SOURCE sourced script guard",
            "preserve caller shopt set options",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SEC-0001",
        title="Code Execution via `eval`, Arithmetic Contexts, and Associative Array Subscripts",
        category="SEC",
        category_slug="sec",
        languages=("bash",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "bash dynamic command arguments array",
            "validate integer input bash",
            "declare -A associative key subscript",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/bash/SCAR-LANG-BASH-SEC-0001.yaml",
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SEC-0002",
        title="Credential Exposure in Process Arguments (`ps`) and `set -x` Traces",
        category="SEC",
        category_slug="sec",
        languages=("bash",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "curl authorization header bash script",
            "bash script xtrace logging",
            "curl -K --config stdin secret",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SH-0001",
        title="Subshell Variable Loss in Pipeline `while read` Loops",
        category="SH",
        category_slug="sh",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "bash while read loop array",
            "bash process substitution read",
            "bash lastpipe shopt pipeline",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
)

BATCH_TWO_SPECS = (
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SH-0002",
        title="Empty Array Unbound Variable Abort Under `set -u` in Bash 3.2 to 4.3",
        category="SH",
        category_slug="sh",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "bash optional arguments array",
            "macos bash 3.2 array portability",
            "bash 3.2 /bin/bash set -euo",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SH-0003",
        title="Command Substitution Trailing Newline Stripping and NUL Byte Truncation",
        category="SH",
        category_slug="sh",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "preserve trailing newlines bash",
            "sentinel newline capture shell",
            "xargs -0 null delimited stream",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SH-0004",
        title="Mandatory `${VAR:?}` Parameter Guard Before Destructive Path Operations",
        category="SH",
        category_slug="sh",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "bash rm -rf directory cleanup",
            "rsync delete target directory",
            "chmod -R variable path guard",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SH-0005",
        title="Null-Delimited Path Iteration and `--` Option Termination for Arbitrary Filenames",
        category="SH",
        category_slug="sh",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "find print0 while read bash",
            "option terminator double dash shell",
            "git ls-files -z bash loop",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-STORAGE-0001",
        title="Portable `mktemp` Creation and Guaranteed Cleanup Over Hardcoded `/tmp` Paths",
        category="STORAGE",
        category_slug="storage",
        languages=("bash",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "bash mktemp portable linux macos",
            "TMPDIR fallback shell script",
            "bsd gnu mktemp -d template XXXXXX",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SYNTAX-0001",
        title="Unmatched Glob Literal Passthrough in Shell `for` Loops",
        category="SYNTAX",
        category_slug="syntax",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "bash for loop wildcard glob",
            "bash nullglob empty directory",
            "shopt -s nullglob bash loop",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SYNTAX-0002",
        title="Same-File Redirection Truncation Before Pipeline Execution",
        category="SYNTAX",
        category_slug="syntax",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "modify file in place bash",
            "atomic file replace mktemp mv",
            "moreutils sponge alternative mktemp",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SYNTAX-0003",
        title="Leading-Zero Octal Parsing in Bash Arithmetic (`08`, `09`, `010`)",
        category="SYNTAX",
        category_slug="syntax",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "bash date month arithmetic",
            "zero padded number math bash",
            "date +%-m unpadded month bash",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SYNTAX-0004",
        title="Unquoted Pattern Variable for Bash `[[ =~ ]]` Regular Expression Matching",
        category="SYNTAX",
        category_slug="syntax",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "bash regex match double bracket",
            "BASH_REMATCH capture group",
            "unquoted pattern variable =~ bash",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SYNTAX-0005",
        title="`printf '%s\\n'` Over `echo` for Arbitrary Strings and Portable Escapes",
        category="SYNTAX",
        category_slug="syntax",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "print variable value bash",
            "printf format string shell",
            "echo -n -e flag collision bash",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SYS-0001",
        title="Portable Signal Trap Cleanup, Exit-Code Preservation, and Non-Overwriting Handlers",
        category="SYS",
        category_slug="sys",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "bash trap exit cleanup function",
            "preserve exit code trap handler",
            "trap cleanup EXIT INT TERM",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-SYS-0002",
        title="Explicit PID `wait` Status Checking and Background Child Cleanup",
        category="SYS",
        category_slug="sys",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "bash parallel background jobs wait",
            "capture background pid exit status",
            "kill child background daemons EXIT",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-BASH-TEST-0001",
        title="BATS `run` Subshell Variable Isolation and Hermetic `PATH` Shim Stubbing",
        category="TEST",
        category_slug="test",
        languages=("bash",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "bats unit test bash function",
            "mock external cli commands bats",
            "stub curl git binary in bats",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
)

BASH_SCAR_SPECS = BATCH_ONE_SPECS + BATCH_TWO_SPECS

_CONTRACTION_RE = re.compile(
    r"\b(?:don't|doesn't|didn't|won't|can't|isn't|aren't|wasn't|weren't|"
    r"haven't|hasn't|hadn't|wouldn't|shouldn't|couldn't|mustn't|"
    r"it's|that's|there's|here's|what's|let's)\b",
    re.IGNORECASE,
)


def _extract_h2_section(markdown: str, heading: str) -> str:
  """Extract the body of one level-2 Markdown section up to the next H2 heading."""
  marker = f"## {heading}"
  start = markdown.find(marker)
  if start < 0:
    return ""
  body_start = start + len(marker)
  next_h2 = markdown.find("\n## ", body_start)
  if next_h2 < 0:
    return markdown[body_start:]
  return markdown[body_start:next_h2]


class TestBashPolyglotGuideDefaults(unittest.TestCase):
  """Slice 1: Verify bash_shell.md Idiomatic Design Defaults and lookup links (GH-461)."""

  def _read(self, path: str) -> str:
    """Read UTF-8 file text from disk."""
    with open(path, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_bash_guide_preserves_existing_sections_and_compatibility_tokens(self) -> None:
    """bash_shell.md retains all GH-494 sections and cross-agent compatibility tokens."""
    content = self._read(BASH_GUIDE_PATH)
    for heading in (
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Database and Network Isolation",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
    ):
      with self.subTest(heading=heading):
        self.assertIn(heading, content)

    for token in ("lib/", "bin/", ".bats", "shdoc", "@description", "@arg", "shellcheck", "shfmt"):
      with self.subTest(token=token):
        self.assertIn(token, content)

  def test_bash_guide_has_structured_idiomatic_design_defaults_under_80_bullets(
      self,
  ) -> None:
    """Idiomatic Design Defaults provides 40..80 Simple English bullets under topical headings."""
    content = self._read(BASH_GUIDE_PATH)
    self.assertIn("## Idiomatic Design Defaults", content)
    section = _extract_h2_section(content, "Idiomatic Design Defaults")
    self.assertTrue(section.strip(), "Idiomatic Design Defaults section must be non-empty")

    subheadings = [
        line.strip() for line in section.splitlines() if line.startswith("### ")
    ]
    self.assertGreaterEqual(
        len(subheadings),
        6,
        f"Expected at least 6 topical subheadings, found {len(subheadings)}",
    )

    bullets = [
        line.strip() for line in section.splitlines() if line.startswith("- ")
    ]
    self.assertGreaterEqual(
        len(bullets),
        40,
        f"Expected comprehensive defaults (>= 40 bullets), found {len(bullets)}",
    )
    self.assertLessEqual(
        len(bullets),
        80,
        f"Idiomatic Design Defaults must stay <= 80 bullets, found {len(bullets)}",
    )

    for required_theme in (
        "set -euo pipefail",
        "local",
        "trap",
        "mktemp",
        ":?",
        "SCAR-SH-0001",
        "printf",
        "find",
    ):
      with self.subTest(theme=required_theme):
        self.assertIn(required_theme, section)

    # Simple English punctuation and contraction discipline outside code spans.
    prose_only = _strip_protected_and_inline_code(section)
    self.assertNotIn(";", prose_only, "Prose in Idiomatic Design Defaults must omit semicolons")
    self.assertNotIn("\u2014", prose_only, "Prose in Idiomatic Design Defaults must omit em-dashes")
    self.assertIsNone(
        _CONTRACTION_RE.search(prose_only),
        "Prose in Idiomatic Design Defaults must omit contractions",
    )

  def test_bash_guide_has_authoritative_lookup_links_and_leaves_git_and_shell_untouched(
      self,
  ) -> None:
    """Authoritative Lookup Resources lists verified URLs while git_and_shell.md stays separate."""
    content = self._read(BASH_GUIDE_PATH)
    self.assertIn("## Authoritative Lookup Resources", content)
    resources = _extract_h2_section(content, "Authoritative Lookup Resources")
    for expected_url in (
        "https://google.github.io/styleguide/shellguide.html",
        "https://www.gnu.org/software/bash/manual/",
        "https://pubs.opengroup.org/onlinepubs/9699919799/utilities/V3_chap02.html",
        "https://www.shellcheck.net/",
        "https://github.com/mvdan/sh",
        "https://bats-core.readthedocs.io/en/stable/",
        "https://github.com/reconquest/shdoc",
    ):
      with self.subTest(url=expected_url):
        self.assertIn(expected_url, resources)

    spoke = self._read(GIT_AND_SHELL_SPOKE_PATH)
    self.assertIn("SCAR-SH-0001", spoke)
    self.assertIn("SCAR-SH-0003", spoke)
    self.assertNotIn("SCAR-LANG-BASH-", spoke)


class TestBashDomainScarsSchemaAndValidators(unittest.TestCase):
  """Slice 2 & 3: Verify all 25 Bash JSON source files, schema contracts, and DB parity (GH-461)."""

  def test_all_bash_scars_json_and_bundled_db_contracts(self) -> None:
    """Every Bash scar exists as a 24-key JSON file and passes DB contract checks."""
    self.assertTrue(os.path.isdir(BASH_SCARS_DIR), f"Missing {BASH_SCARS_DIR}")
    _, load_errors = load_scar_json_files(SCARS_JSON_ROOT)
    self.assertEqual(load_errors, [], f"JSON loader errors: {load_errors}")

    disk_json_files = sorted(
        name for name in os.listdir(BASH_SCARS_DIR) if name.endswith(".json")
    )
    expected_json_files = sorted(f"{spec.scar_id}.json" for spec in BASH_SCAR_SPECS)
    self.assertEqual(disk_json_files, expected_json_files)

    validator = ScarCandidateValidator()
    for spec in BASH_SCAR_SPECS:
      json_path = os.path.join(BASH_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        self.assertTrue(os.path.isfile(json_path), f"Missing JSON file: {json_path}")
        with open(json_path, "r", encoding="utf-8") as handle:
          raw_text = handle.read()
        self.assertTrue(raw_text.endswith("\n"), f"{json_path} must end with newline")
        parsed = json.loads(raw_text)
        self.assertEqual(
            tuple(parsed.keys()),
            CANONICAL_SCAR_JSON_FIELDS,
            f"{spec.scar_id}.json keys must match CANONICAL_SCAR_JSON_FIELDS order",
        )
        assert_scar_row_contract(self, BUNDLED_SCARS_DB, spec, validator=validator)

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, SCARS_JSON_ROOT)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_validators_reject_malformed_bash_scar_mutations_with_specific_diagnostics(
      self,
  ) -> None:
    """Negative falsification rejects bad prose, probes, and copyleft licenses (SCAR-TEST-0050)."""
    validator = ScarCandidateValidator()
    for spec in (
        BASH_SCAR_SPECS[0],
        BASH_SCAR_SPECS[4],
        BASH_SCAR_SPECS[15],
        BASH_SCAR_SPECS[-1],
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

        emdash_row = dict(row, reflex=f"{row['reflex']} \u2014 forbidden em-dash.")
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

        gpl_errs = validate_provenance_fields(
            "GPL-3.0-only",
            "ShellCheck Wiki",
            "https://www.shellcheck.net/wiki/SC2086",
            scar_id=spec.scar_id,
            require_permissive_license=True,
        )
        self.assertTrue(
            any("permissive allowlist" in err.lower() for err in gpl_errs),
            f"Expected permissive allowlist rejection for GPL-3.0-only, got {gpl_errs}",
        )

  def test_bash_scars_and_guide_enforce_valid_cli_flags_regex_var_and_posix_trap_rc(
      self,
  ) -> None:
    """Bash scars and guide enforce valid sed syntax, SC2076-blind regex vars, and POSIX trap rc (GH-461)."""
    fail3 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-BASH-FAIL-0003")
    self.assertIsNotNone(fail3)
    assert fail3 is not None
    self.assertNotIn("sed -q", fail3["applies_when"])
    self.assertIn("sed 1q", fail3["applies_when"])

    syntax4 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-BASH-SYNTAX-0004")
    self.assertIsNotNone(syntax4)
    assert syntax4 is not None
    self.assertNotIn('=~ "^[0-9]+', syntax4["wound"])
    self.assertIn('"$pattern"', syntax4["wound"])
    self.assertIn("Bash 3.2", syntax4["wound"])

    sys1 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-BASH-SYS-0001")
    self.assertIsNotNone(sys1)
    assert sys1 is not None
    self.assertIn("rc=$?", sys1["reflex"])
    self.assertIn("POSIX", sys1["reflex"])
    self.assertNotIn("Save `local rc=$?` first", sys1["reflex"])

    with open(BASH_GUIDE_PATH, "r", encoding="utf-8") as handle:
      guide_text = handle.read()
    self.assertIn("rc=$?", guide_text)
    self.assertNotIn("Save `local rc=$?` as the first line inside `cleanup()` traps", guide_text)


class TestBashDomainScarsDiscoveryAndSync(unittest.TestCase):
  """Slice 3: Verify FTS5 discovery, MCP recall, and sync survival (GH-461)."""

  def test_happy_path_fts5_discovery_for_all_25_bash_scars(self) -> None:
    """Every Bash scar is discoverable by ID, happy-path keywords, language='bash', and targets."""
    for spec in BASH_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

    # Non-vacuous negative check confirming unrelated queries return zero Bash hits.
    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="quantum entanglement orbital ephemeris",
        language="bash",
        limit=10,
    )
    self.assertEqual(unrelated, [])

  def test_mcp_workflow_query_scars_discovers_bash_scars_and_preserves_upstream(
      self,
  ) -> None:
    """MCP workflow_query_scars recalls curated Bash scars and keeps upstream rows intact."""
    mcp_cases = (
        ("bash set -e function conditional", "SCAR-LANG-BASH-FAIL-0001"),
        ("bash while read loop array", "SCAR-LANG-BASH-SH-0001"),
        ("bash rm -rf directory cleanup", "SCAR-LANG-BASH-SH-0004"),
        ("bash trap exit cleanup function", "SCAR-LANG-BASH-SYS-0001"),
        ("bats unit test bash function", "SCAR-LANG-BASH-TEST-0001"),
    )
    for query_text, expected_id in mcp_cases:
      with self.subTest(query=query_text, expected_id=expected_id):
        resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": query_text,
                "language": "bash",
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

    for upstream_id in (
        "SCAR-LANG-BASH-SCRIPT-0002",
        "SCAR-LANG-BASH-SCRIPT-0003",
        "SCAR-LANG-BASH-SCRIPT-0004",
    ):
      with self.subTest(upstream_id=upstream_id):
        row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, upstream_id)
        self.assertIsNotNone(row, f"Upstream row {upstream_id} must remain intact")
        assert row is not None
        self.assertEqual(row["source"], "upstream")

  def test_expanded_bash_keywords_recall_and_precision_without_crowding(
      self,
  ) -> None:
    """Expanded happy-path Bash keywords rank intended scars first without crowding (GH-501)."""
    expanded_cases = (
        ("SIGPIPE exit code 141 bash", "SCAR-LANG-BASH-FAIL-0003"),
        ("LC_NUMERIC=C awk decimal", "SCAR-LANG-BASH-ENV-0001"),
        ("chmod -R variable path guard", "SCAR-LANG-BASH-SH-0004"),
        ("moreutils sponge alternative mktemp", "SCAR-LANG-BASH-SYNTAX-0002"),
        ("trap cleanup EXIT INT TERM", "SCAR-LANG-BASH-SYS-0001"),
        ("curl -K --config stdin secret", "SCAR-LANG-BASH-SEC-0002"),
        ("stub curl git binary in bats", "SCAR-LANG-BASH-TEST-0001"),
    )
    for query_text, expected_id in expanded_cases:
      with self.subTest(query=query_text, expected_id=expected_id):
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="bash",
            limit=10,
        )
        hit_ids = [row["id"] for row in hits]
        self.assertIn(expected_id, hit_ids)
        self.assertEqual(
            hit_ids[0],
            expected_id,
            f"Specific Bash query '{query_text}' should rank {expected_id} first, got {hit_ids[:3]}",
        )

    # Confirm multi-faceted Bash scars are no longer capped at 10 keywords.
    fail3 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-BASH-FAIL-0003")
    self.assertIsNotNone(fail3)
    assert fail3 is not None
    self.assertGreater(len(json.loads(fail3["keywords"])), 10)

  def test_all_25_bash_scars_survive_upstream_sync(self) -> None:
    """All 25 Bash Makeflow scars survive isolated sync-scars."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in BASH_SCAR_SPECS),
        etag='"mock-bash-25-etag"',
    )


if __name__ == "__main__":
  unittest.main()

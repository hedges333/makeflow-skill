#!/usr/bin/env python3
"""Hermetic contract tests for Python synthetic scars and idiomatic defaults (GH-449, GH-553, GH-327).

Verifies skills/makeflow/references/polyglot/python.md Idiomatic Design Defaults
and curated permissive lookup links, all 49 Python per-scar JSON files under
skills/makeflow/data/scars/python/, bundled SQLite registry compilation parity,
Simple English/probe/keyword/SPDX provenance contracts, negative falsification,
happy-path FTS5 and MCP workflow_query_scars recall, and isolated upstream sync
survival (SCAR-TEST-0008, SCAR-TEST-0045, SCAR-LANG-PYTHON-SYS-0005, SCAR-TEST-0050).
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
    validate_scar_json_record,
)
from lib.scars.candidate import (
    _CONTRACTION_RE,
    ScarCandidateValidator,
    count_words_in_sentence,
    split_into_sentences,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import query_scars, validate_provenance_fields
from lib.scars.ontology import is_framework_scar_id
from lib.scars.spans import _strip_protected_and_inline_code
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
    fetch_all_scar_rows_readonly,
    fetch_scar_row_readonly,
)

PYTHON_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "python.md"
)
BUNDLED_SCARS_DIR = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "data", "scars"
)
PYTHON_SCARS_DIR = os.path.join(BUNDLED_SCARS_DIR, "python")

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Types, Data Models, and Interfaces",
    "### Functions, State, and Control Flow",
    "### Files, Paths, Encoding, and Resources",
    "### Error Handling and Logging",
    "### Concurrency and Asyncio",
    "### Subprocesses, OS Interaction, and Security",
    "### Data, Serialization, Time, and SQLite",
    "### Modularity, Packaging, and Dependency Injection",
    "### Testing and Static Verification",
)

EXPECTED_LOOKUP_URLS = (
    "https://docs.python.org/3/",
    "https://peps.python.org/",
    "https://google.github.io/styleguide/pyguide.html",
    "https://docs.astral.sh/ruff/rules/",
)

FORBIDDEN_NON_PERMISSIVE_URLS = (
    "python-guide.org",
    "quantifiedcode.com",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _py_spec(
    scar_id: str,
    category: str,
    mf_targets: tuple[int, ...],
    expected_license: str,
    trigger_queries: tuple[str, ...],
    has_circuit_breaker: bool = True,
    expected_lifecycle: str = "active",
    expected_enforced_by: str | None = None,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Python scar."""
  return ScarContractSpec(
      scar_id=scar_id,
      category=category,
      category_slug=category.lower(),
      languages=("python",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=(),
      min_keywords=5,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_URLS,
      expected_lifecycle=expected_lifecycle,
      expected_enforced_by=expected_enforced_by,
  )


PYTHON_SCAR_SPECS: tuple[ScarContractSpec, ...] = (
    _py_spec(
        "SCAR-LANG-PYTHON-API-0001",
        "API",
        PLAN_TARGETS,
        "CC0-1.0",
        (
            "python zip parallel iterables",
            "zip strict equal length",
            "dict zip keys values python",
            "PEP 618 zip strict",
        ),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-API-0002",
        "API",
        PLAN_TARGETS,
        "PSF-2.0",
        (
            "python strip file extension",
            "str removeprefix removesuffix",
            "os.path.splitext file extension",
            "PEP 616 removeprefix removesuffix",
        ),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python run package module", "python -m entrypoint"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python logging getLogger library", "logging NullHandler package"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ARCH-0003",
        "ARCH",
        PLAN_TARGETS,
        "CC0-1.0",
        ("python venv site-packages import", "python PEP 420 namespace package"),
        expected_lifecycle="hybrid",
        expected_enforced_by="lib/guards/ast_scrub.py",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ASYNC-0001",
        "ASYNC",
        EXEC_TARGETS,
        "PSF-2.0",
        ("asyncio create_task background", "add_done_callback task set"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ASYNC-0002",
        "ASYNC",
        EXEC_TARGETS,
        "PSF-2.0",
        ("asyncio to_thread blocking call", "asyncio dev mode slow callback"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ASYNC-0003",
        "ASYNC",
        EXEC_TARGETS,
        "PSF-2.0",
        ("asyncio task cancellation cleanup", "asyncio cancel propagation"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "PSF-2.0",
        ("multiprocessing get_context spawn", "forkserver parallel python workers"),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-CONC-0001.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python threading shared counter", "threading Lock synchronization"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python optional list parameter", "default function argument dict"),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-DATA-0001.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python class attribute list", "dataclass default_factory field"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python copy nested dict", "copy.copy vs copy.deepcopy"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python decimal currency math", "json.loads parse_float Decimal"),
        expected_lifecycle="hybrid",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-DATA-0004.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python isinstance int validation", "python bool subclass int"),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-DATA-0005.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python dataclass dict key", "dataclass unsafe_hash value object"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-DB-0001",
        "DB",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python sqlite3 context manager", "contextlib closing sqlite3"),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-DB-0001.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-DB-0002",
        "DB",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python sqlite3 foreign keys", "sqlite3 PRAGMA foreign_keys ON"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("python custom domain exception", "python raise from cause"),
        has_circuit_breaker=False,
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python broad exception handler", "BaseException vs Exception python"),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-ERR-0002.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "CC0-1.0",
        ("python ExceptionGroup except star", "PEP 654 exception groups"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ERR-0004",
        "ERR",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python try finally return", "loop try finally break"),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-ERR-0004.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-ERR-0005",
        "ERR",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python custom context manager", "implement __enter__ __exit__"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        "CC0-1.0",
        ("python open text file", "PEP 597 EncodingWarning"),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-I18N-0001.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-INTEROP-0001",
        "INTEROP",
        PLAN_TARGETS,
        "CC0-1.0",
        ("cpython c extension module", "PEP 687 isolated module state"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python sort float list", "math isnan isfinite check"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-NET-0001",
        "NET",
        EXEC_TARGETS,
        "PSF-2.0",
        (
            "python urllib request urlopen",
            "http.client HTTPConnection timeout",
            "http.client HTTPSConnection timeout",
            "socket.settimeout tcp client python",
        ),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-NET-0001.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "MIT",
        ("python lru_cache method memoization", "functools cached_property python"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-REGEX-0001",
        "REGEX",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python regex validate string", "re.fullmatch vs re.match"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python serialize object cache", "pickle loads dumps python"),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SEC-0001.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python generate api token", "python secrets token_urlsafe"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python verify webhook signature", "hmac compare_digest python"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        "PSF-2.0",
        (
            "python parse xml file",
            "defusedxml safe xml parsing",
            "xml.sax parseString python",
            "lxml XMLParser resolve_entities",
        ),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-STATE-0001",
        "STATE",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python lambda in loop", "functools partial loop binding"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-STATE-0002",
        "STATE",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python remove items while iterating", "prune dictionary keys in loop"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-STATE-0003",
        "STATE",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python generator multiple passes", "python Iterable vs Sequence"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        "PSF-2.0",
        (
            "python pathlib join user path",
            "pathlib resolve is_relative_to",
            "Path.joinpath untrusted filename",
            "os.path.commonpath base dir",
        ),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-STORAGE-0002",
        "STORAGE",
        PLAN_TARGETS,
        "PSF-2.0",
        (
            "python tempfile NamedTemporaryFile",
            "tempfile TemporaryDirectory cleanup",
            "NamedTemporaryFile delete_on_close",
        ),
        expected_lifecycle="hybrid",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-STORAGE-0002.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-STORAGE-0003",
        "STORAGE",
        PLAN_TARGETS,
        "PSF-2.0",
        (
            "python tarfile extractall",
            "tarfile extraction filter data",
            "shutil.unpack_archive python",
            "PEP 706 tarfile data filter",
        ),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-SYS-0001",
        "SYS",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python subprocess Popen stdout PIPE", "subprocess wait vs communicate"),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SYS-0001.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-SYS-0002",
        "SYS",
        EXEC_TARGETS,
        "PSF-2.0",
        (
            "python subprocess run arguments",
            "cli end of options separator",
            "shlex.split command arguments python",
            "hyphen prefixed filename subprocess",
        ),
        expected_lifecycle="hybrid",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SYS-0002.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-SYS-0003",
        "SYS",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python subprocess env parameter", "isolate child process environment"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-SYS-0006",
        "SYS",
        PLAN_TARGETS,
        "MIT",
        (
            "python ThreadPoolExecutor subprocess Popen",
            "parallel worker SIGTERM broadcast shutdown",
            "subprocess Popen preexec_fn PR_SET_PDEATHSIG",
        ),
        expected_lifecycle="hybrid",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-SYS-0006.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        "PSF-2.0",
        ("python unittest mock patch", "unittest mock autospec True"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "PSF-2.0",
        (
            "python datetime now utc",
            "timezone aware datetime python",
            "datetime.utcnow deprecated replacement",
            "daylight saving time DST arithmetic",
        ),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-TIME-0001.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-TIME-0002",
        "TIME",
        EXEC_TARGETS,
        "PSF-2.0",
        (
            "python measure elapsed time",
            "time.monotonic vs time.time",
            "time.monotonic_ns deadline python",
            "asyncio loop.time monotonic",
        ),
        expected_lifecycle="hybrid",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/python/SCAR-LANG-PYTHON-TIME-0002.yaml",
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        "CC0-1.0",
        ("python typing Protocol runtime_checkable", "structural subtyping python PEP 544"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-WIRE-0001",
        "WIRE",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python json dumps api response", "json allow_nan strict rfc 8259"),
    ),
    _py_spec(
        "SCAR-LANG-PYTHON-WIRE-0002",
        "WIRE",
        PLAN_TARGETS,
        "PSF-2.0",
        ("python urllib parse urljoin", "validate redirect url urlparse"),
    ),
)


def _extract_h2_section(markdown: str, heading: str) -> str:
  """Extract text under an H2 heading up to the next H2 heading or EOF."""
  pattern = re.compile(
      rf"^{re.escape(heading)}[ \t]*\n([\s\S]*?)(?=^## |\Z)",
      re.MULTILINE,
  )
  match = pattern.search(markdown)
  return match.group(1) if match else ""


class TestPythonPolyglotIdiomaticDefaults(unittest.TestCase):
  """Verify polyglot/python.md Idiomatic Design Defaults and lookup resources (GH-449)."""

  def _read_python_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/python.md as UTF-8."""
    with open(PYTHON_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_standard_commands_include_type_check_baseline(self) -> None:
    """Section 2 documents ruff check plus mypy or pyright mechanical baseline."""
    guide = self._read_python_guide()
    section = _extract_h2_section(guide, "## 2. Standard Commands")
    self.assertTrue(section, "Missing '## 2. Standard Commands' section")
    self.assertIn("ruff check", section)
    self.assertIn("mypy", section)
    self.assertIn("pyright", section)

  def test_idiomatic_design_defaults_structure_bullet_budget_and_themes(self) -> None:
    """Idiomatic Design Defaults has topical subheadings, 40-80 bullets, and core themes."""
    guide = self._read_python_guide()
    section = _extract_h2_section(guide, "## Idiomatic Design Defaults")
    self.assertTrue(section, "Missing '## Idiomatic Design Defaults' section")

    for subheading in EXPECTED_IDIOMATIC_SUBHEADINGS:
      with self.subTest(subheading=subheading):
        self.assertIn(subheading, section)

    defaults_body = section.split("### Authoritative Lookup Resources", 1)[0]
    bullets = [
        line.strip()
        for line in defaults_body.splitlines()
        if line.strip().startswith("- ")
    ]
    self.assertGreaterEqual(
        len(bullets),
        40,
        f"Expected comprehensive Idiomatic Design Defaults (>=40 bullets), got {len(bullets)}",
    )
    self.assertLessEqual(
        len(bullets),
        80,
        f"Idiomatic Design Defaults exceeds 80-bullet budget: got {len(bullets)}",
    )

    for required_theme in (
        "dataclasses",
        "Protocol",
        "pathlib.Path",
        'encoding="utf-8"',
        "context manager",
        "dependency injection",
    ):
      with self.subTest(theme=required_theme):
        self.assertIn(required_theme.lower(), defaults_body.lower())

  def test_authoritative_lookup_resources_use_permissive_sources_only(self) -> None:
    """Authoritative Lookup Resources lists approved permissive URLs and excludes NC sources."""
    guide = self._read_python_guide()
    self.assertIn("### Authoritative Lookup Resources", guide)
    resources_sec = guide.split("### Authoritative Lookup Resources", 1)[1]

    for url in EXPECTED_LOOKUP_URLS:
      with self.subTest(url=url):
        self.assertIn(url, resources_sec)

    lowered_guide = guide.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_URLS:
      with self.subTest(forbidden=forbidden):
        self.assertNotIn(forbidden, lowered_guide)

  def test_idiomatic_defaults_obey_simple_english_and_preserve_legacy_contracts(
      self,
  ) -> None:
    """Idiomatic Design Defaults obeys Simple English limits and preserves BaseScript contracts."""
    guide = self._read_python_guide()
    for legacy_token in (
        "## Testable Script Pattern (BaseScript)",
        "SCAR-AST-0001",
        "SCAR-TEST-0045",
        "SCAR-TEST-0022",
        "SCAR-ARCH-0005",
        "SCAR-PROC-0159",
        "tempfile.TemporaryDirectory()",
    ):
      with self.subTest(legacy_token=legacy_token):
        self.assertIn(legacy_token, guide)

    section = _extract_h2_section(guide, "## Idiomatic Design Defaults")
    self.assertTrue(section)
    defaults_body, resources_body = section.split(
        "### Authoritative Lookup Resources", 1
    )
    for raw_line in defaults_body.splitlines():
      stripped = raw_line.strip()
      if not stripped.startswith("- "):
        continue
      bullet_text = stripped[2:].strip()
      prose_only = _strip_protected_and_inline_code(bullet_text)
      self.assertNotIn(";", prose_only, f"Forbidden semicolon in bullet: {bullet_text}")
      self.assertNotIn("\u2014", prose_only, f"Forbidden em-dash in bullet: {bullet_text}")
      self.assertIsNone(
          _CONTRACTION_RE.search(prose_only),
          f"Forbidden contraction in bullet: {bullet_text}",
      )
      for sent in split_into_sentences(bullet_text):
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            20,
            f"Imperative bullet sentence exceeds 20-word procedural limit ({wc} words): {sent}",
        )

    for raw_line in resources_body.splitlines():
      stripped = raw_line.strip()
      if not stripped or stripped.startswith("#"):
        continue
      line_text = stripped[2:].strip() if stripped.startswith("- ") else stripped
      prose_only = _strip_protected_and_inline_code(line_text)
      self.assertNotIn(";", prose_only, f"Forbidden semicolon in resources: {line_text}")
      self.assertNotIn("\u2014", prose_only, f"Forbidden em-dash in resources: {line_text}")
      self.assertIsNone(
          _CONTRACTION_RE.search(prose_only),
          f"Forbidden contraction in resources: {line_text}",
      )
      for sent in split_into_sentences(line_text):
        wc = count_words_in_sentence(sent)
        self.assertLessEqual(
            wc,
            25,
            f"Lookup resource sentence exceeds 25-word limit ({wc} words): {sent}",
        )


class TestPythonDomainScarsContractAndDiscovery(unittest.TestCase):
  """Verify all 49 Python JSON scars, DB parity, FTS5/MCP recall, and sync survival (GH-449, GH-553, GH-327)."""

  def test_all_python_json_files_have_canonical_24_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 49 Python scar JSON files validate in canonical key order and match bundled DB 1-to-1."""
    self.assertEqual(len(PYTHON_SCAR_SPECS), 49)
    self.assertFalse(
        os.path.exists(
            os.path.join(PYTHON_SCARS_DIR, "SCAR-LANG-PYTHON-I18N-0002.json")
        ),
        "Reclassified SCAR-LANG-PYTHON-I18N-0002.json must be removed in favor of API-0002.",
    )
    validator = ScarCandidateValidator()
    for spec in PYTHON_SCAR_SPECS:
      json_path = os.path.join(PYTHON_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        self.assertTrue(os.path.isfile(json_path), f"Missing JSON scar file: {json_path}")
        with open(json_path, "r", encoding="utf-8") as handle:
          raw_text = handle.read()
        self.assertTrue(raw_text.endswith("\n"), f"{json_path} must end with trailing newline")
        record = json.loads(raw_text)
        self.assertEqual(
            tuple(record.keys()),
            CANONICAL_SCAR_JSON_FIELDS,
            f"{spec.scar_id} keys must match CANONICAL_SCAR_JSON_FIELDS order",
        )
        self.assertEqual(
            validate_scar_json_record(
                record,
                file_path=json_path,
                scars_dir=BUNDLED_SCARS_DIR,
                validator=validator,
            ),
            [],
        )

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, BUNDLED_SCARS_DIR)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_python_scars_pass_readonly_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every new Python scar passes contract assertions, probe quality, provenance, and falsification."""
    validator = ScarCandidateValidator()
    halt_question_re = re.compile(r"\b(?:halt|stop)\b", re.IGNORECASE)
    bare_pronoun_re = re.compile(r"\b(?:it|they|this)\b", re.IGNORECASE)
    for spec in PYTHON_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        probe_prose = _strip_protected_and_inline_code(row["socratic_probe"])
        self.assertIsNone(
            bare_pronoun_re.search(probe_prose),
            f"{spec.scar_id} socratic_probe must name exact components without bare pronouns: {row['socratic_probe']}",
        )
        if (row.get("circuit_breaker") or "").strip():
          self.assertIsNotNone(
              halt_question_re.search(probe_prose),
              f"{spec.scar_id} has non-empty circuit_breaker and must include a halt/stop question in socratic_probe: {row['socratic_probe']}",
          )

    # Confirm existing SCAR-LANG-PYTHON-SYS-0005 remains active alongside all 49 Python specs.
    python_rows = [
        row
        for row in fetch_all_scar_rows_readonly(BUNDLED_SCARS_DB, source="makeflow")
        if "python" in json.loads(row.get("languages") or "[]")
        and row["active"] == 1
        and not is_framework_scar_id(row["id"])
    ]
    self.assertEqual(len(python_rows), 50)
    self.assertIn("SCAR-LANG-PYTHON-SYS-0005", [row["id"] for row in python_rows])

    # Negative falsification checks specific diagnostic tokens (SCAR-TEST-0050).
    sample_id = "SCAR-LANG-PYTHON-ASYNC-0001"
    assert_scar_negative_falsification(
        self, BUNDLED_SCARS_DB, sample_id, validator=validator
    )
    sample_row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, sample_id)
    self.assertIsNotNone(sample_row)
    assert sample_row is not None

    semi_errs = validator.validate(
        dict(sample_row, wound=f"{sample_row['wound']}; bad semicolon.")
    )
    self.assertTrue(any("semicolon" in err.lower() for err in semi_errs), semi_errs)
    probe_errs = validate_socratic_probe("Declarative statement.", sample_id)
    self.assertTrue(any("?" in err for err in probe_errs), probe_errs)
    kw_errs = validate_keywords([], sample_id)
    self.assertTrue(any("keywords" in err.lower() for err in kw_errs), kw_errs)
    gpl_errs = validate_provenance_fields(
        "GPL-3.0-only",
        None,
        None,
        scar_id=sample_id,
        require_permissive_license=True,
    )
    self.assertTrue(any("allowlist" in err.lower() for err in gpl_errs), gpl_errs)
    nc_errs = validate_provenance_fields(
        "CC-BY-NC-SA-3.0",
        None,
        None,
        scar_id=sample_id,
        require_permissive_license=True,
    )
    self.assertTrue(any("allowlist" in err.lower() for err in nc_errs), nc_errs)

  def test_all_python_scars_discovered_by_fts5_and_mcp_workflow_query_scars(
      self,
  ) -> None:
    """query_scars and MCP workflow_query_scars recall every new Python scar via happy-path queries."""
    for spec in PYTHON_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, channel="fts5"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, channel="mcp"):
        mcp_args = {
            "dbPath": BUNDLED_SCARS_DB,
            "query": spec.trigger_queries[0],
            "language": "python",
            "limit": 10,
            "refreshLoaded": True,
        }
        if spec.expected_lifecycle == "automated":
          from unittest import mock

          with mock.patch.dict(os.environ, {"MAKEFLOW_FORCE_NO_SEMGREP": "1"}):
            mcp_resp = mcp_server.handle_tools_call(
                1, "workflow_query_scars", mcp_args
            )
        else:
          mcp_resp = mcp_server.handle_tools_call(
              1, "workflow_query_scars", mcp_args
          )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(
            spec.scar_id,
            [scar["id"] for scar in payload["scars"]],
            f"MCP workflow_query_scars missed {spec.scar_id} for query '{spec.trigger_queries[0]}'",
        )

  def test_expanded_python_keywords_recall_and_precision_without_crowding(
      self,
  ) -> None:
    """Expanded happy-path Python keywords improve recall without crowding out unrelated queries (GH-501)."""
    expanded_cases = (
        ("PEP 703 nogil thread safety", "SCAR-LANG-PYTHON-CONC-0002"),
        ("ProcessPoolExecutor mp_context", "SCAR-LANG-PYTHON-CONC-0001"),
        ("PYTHONWARNDEFAULTENCODING utf-8", "SCAR-LANG-PYTHON-I18N-0001"),
        ("PyModuleDef_Init PEP 489", "SCAR-LANG-PYTHON-INTEROP-0001"),
        ("secrets.compare_digest python", "SCAR-LANG-PYTHON-SEC-0003"),
        ("pytest monkeypatch setattr target", "SCAR-LANG-PYTHON-TEST-0001"),
        ("urllib.parse urlsplit scheme", "SCAR-LANG-PYTHON-WIRE-0002"),
        ("sqlite3 Connection close finally", "SCAR-LANG-PYTHON-DB-0001"),
        ("PEP 765 finally control flow", "SCAR-LANG-PYTHON-ERR-0004"),
        ("cloudpickle dill joblib load", "SCAR-LANG-PYTHON-SEC-0001"),
        ("subprocess Popen preexec_fn PR_SET_PDEATHSIG", "SCAR-LANG-PYTHON-SYS-0006"),
    )
    for query_text, expected_id in expanded_cases:
      with self.subTest(query=query_text, expected_id=expected_id):
        kwargs = {
            "query": query_text,
            "language": "python",
            "limit": 10,
        }
        if expected_id in {
            "SCAR-LANG-PYTHON-SEC-0001",
            "SCAR-LANG-PYTHON-CONC-0001",
            "SCAR-LANG-PYTHON-I18N-0001",
            "SCAR-LANG-PYTHON-DB-0001",
            "SCAR-LANG-PYTHON-ERR-0004",
        }:
          kwargs["lifecycle"] = "all"
        hits = query_scars(BUNDLED_SCARS_DB, **kwargs)
        hit_ids = [row["id"] for row in hits]
        self.assertIn(expected_id, hit_ids)
        self.assertEqual(
            hit_ids[0],
            expected_id,
            f"Specific Python query '{query_text}' should rank {expected_id} first, got {hit_ids[:3]}",
        )

    # Confirm multi-faceted Python scars are no longer artificially capped at 10 keywords.
    net1 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-PYTHON-NET-0001")
    self.assertIsNotNone(net1)
    assert net1 is not None
    self.assertGreater(len(json.loads(net1["keywords"])), 10)

    # Non-vacuous negative precision check: unrelated query returns zero Python scars.
    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="python",
        limit=10,
    )
    self.assertEqual(unrelated, [])

  def test_all_python_scars_survive_upstream_sync(
      self,
  ) -> None:
    """Isolated sync-scars preserves all 50 Python Makeflow scars."""
    all_python_ids = ("SCAR-LANG-PYTHON-SYS-0005",) + tuple(
        spec.scar_id for spec in PYTHON_SCAR_SPECS
    )
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        all_python_ids,
        etag='"mock-python-449-etag"',
    )


if __name__ == "__main__":
  unittest.main()

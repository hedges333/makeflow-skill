#!/usr/bin/env python3
"""Hermetic contract tests for C++ polyglot defaults and synthetic scars (GH-456).

Verifies skills/makeflow/references/polyglot/cpp.md Testable Script Pattern
(BaseScript), Idiomatic Design Defaults, permissive C++ reference links,
exclusion of non-permissive commercial sources, and Simple English compliance,
plus all 50 bundled SCAR-LANG-CPP-* scars in skills/makeflow/data/scars/cpp/
and skills/makeflow/data/scars_registry.db using read-only SQLite URI opens
and isolated TemporaryDirectory copies (SCAR-TEST-0008,
SCAR-LANG-PYTHON-DB-0001, SCAR-LANG-PYTHON-STORAGE-0002).
"""

import json
import os
import re
import sys
from typing import Dict, List, Tuple
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    DEFAULT_SCARS_JSON_DIR,
    DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    check_scars_db_parity,
    load_scar_json_files,
)
from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import query_scars, validate_provenance_fields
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

SCARS_ROOT_DIR = os.path.join(REPO_ROOT, "skills", "makeflow", "data", "scars")
CPP_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "cpp")
C_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "c")
CPP_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "cpp.md"
)

APPROVED_CPP_REFERENCE_PREFIXES: Tuple[str, ...] = (
    "https://isocpp.github.io/CppCoreGuidelines/",
    "https://github.com/isocpp/CppCoreGuidelines",
    "https://wiki.sei.cmu.edu/confluence/display/cplusplus/",
    "https://cmu-sei.github.io/secure-coding-standards/",
    "https://github.com/cmu-sei/secure-coding-standards",
    "https://google.github.io/styleguide/cppguide.html",
    "https://github.com/google/styleguide",
    "https://clang.llvm.org/extra/clang-tidy/",
    "https://clang.llvm.org/docs/",
)

APPROVED_CPP_LICENSES: Tuple[str, ...] = (
    "MIT",
    "CC-BY-4.0",
    "CC-BY-3.0",
    "Apache-2.0",
)

EXCLUDED_SOURCE_TOKENS: Tuple[str, ...] = (
    "effective c++",
    "effective modern c++",
    "more effective c++",
    "scott meyers",
    "all rights reserved",
    "cc-by-nc",
)

PLAN_TARGETS: Tuple[int, ...] = (15, 20, 30, 40)
EXEC_TARGETS: Tuple[int, ...] = (20, 30, 40)


def _cpp_spec(
    scar_id: str,
    category: str,
    mf_targets: Tuple[int, ...],
    expected_license: str,
    trigger_queries: Tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled C++ scar.

  Args:
    scar_id: Canonical SCAR-LANG-CPP-* identifier.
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
      languages=("cpp",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=("WORKFLOW",),
      min_keywords=5,
      max_keywords=None,
      forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
  )


CPP_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    # ARCH (6)
    _cpp_spec(
        "SCAR-LANG-CPP-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("cpp global static object initialization", "construct on first use local static"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-ARCH-0002",
        "ARCH",
        PLAN_TARGETS,
        "CC-BY-3.0",
        ("cpp static singleton destructor order", "global logger static teardown cpp"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-ARCH-0003",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("cpp polymorphic base class destructor", "delete derived via base pointer"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-ARCH-0004",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("cpp virtual function in constructor", "base constructor calling virtual init"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-ARCH-0005",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("cpp pass derived object by value", "store polymorphic class in vector"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-ARCH-0006",
        "ARCH",
        PLAN_TARGETS,
        "MIT",
        ("cpp shared_ptr parent child graph", "weak_ptr observer graph cpp"),
    ),
    # DATA (10)
    _cpp_spec(
        "SCAR-LANG-CPP-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("cpp string_view temporary string", "std span view parameter lifetime"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("cpp string_view data c api", "pass string_view to printf fopen"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("cpp range based for temporary", "range for loop chained getter"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("cpp rule of zero rule of five", "custom destructor move constructor cpp"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("cpp copy assignment operator swap", "custom move assignment operator cpp"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("cpp vector emplace_back reference element", "std vector iterator emplace_back"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-DATA-0007",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("cpp erase map element in loop", "std erase_if associative container"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-DATA-0008",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        ("cpp map lookup operator bracket", "unordered_map find contains lookup"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-DATA-0009",
        "DATA",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("cpp shared_ptr from this pointer", "enable_shared_from_this control block"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-DATA-0010",
        "DATA",
        PLAN_TARGETS,
        "MIT",
        ("cpp pass raw pointer from aliased shared_ptr", "local copy smart pointer before call"),
    ),
    # API (7)
    _cpp_spec(
        "SCAR-LANG-CPP-API-0001",
        "API",
        PLAN_TARGETS,
        "MIT",
        ("cpp return std move local variable", "named return value optimization nrvo"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-API-0002",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("cpp std move const object", "move const string vector parameter"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-API-0003",
        "API",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("cpp reuse moved from variable", "use object after std move"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-API-0004",
        "API",
        PLAN_TARGETS,
        "MIT",
        ("cpp single argument constructor explicit", "converting constructor implicit cpp"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-API-0005",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("cpp std remove vector elements", "erase remove idiom std unique"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-API-0006",
        "API",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("cpp std sort custom comparator", "strict weak ordering std set map"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-API-0007",
        "API",
        PLAN_TARGETS,
        "Apache-2.0",
        ("cpp std optional dereference value", "std variant get_if visit"),
    ),
    # ERR (5)
    _cpp_spec(
        "SCAR-LANG-CPP-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("cpp throw exception in destructor", "noexcept function exception propagation"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("cpp catch exception by const reference", "rethrow exception catch block"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("cpp noexcept move constructor vector", "mark move constructor noexcept"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-ERR-0004",
        "ERR",
        EXEC_TARGETS,
        "MIT",
        ("cpp make_unique function argument", "smart pointer construction make_shared"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-ERR-0005",
        "ERR",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("cpp std exit inside library", "return exit code main stack unwind"),
    ),
    # CONC (10)
    _cpp_spec(
        "SCAR-LANG-CPP-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("cpp lambda capture by reference async", "lambda capture this callback lifetime"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("cpp std thread join jthread", "manage thread lifecycle raii cpp"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-CONC-0003",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("cpp lock multiple mutexes scoped_lock", "acquire two mutexes std lock"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-CONC-0004",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("cpp std lock_guard mutex critical section", "unique_lock named variable guard"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-CONC-0005",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("cpp lazy thread safe initialization", "std call_once once_flag singleton"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-CONC-0006",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("cpp coroutine reference parameter co_await", "cpp20 coroutine lambda capture"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-CONC-0007",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("cpp std async future launch policy", "fire and forget std async task"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-CONC-0008",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        ("cpp coroutine mutex lock across co_await", "scoped_lock before co_await suspend"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-CONC-0009",
        "CONC",
        EXEC_TARGETS,
        "MIT",
        ("cpp shared_ptr concurrent read write", "atomic shared_ptr multithread replace"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-CONC-0010",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("cpp destroy mutex member thread teardown", "member declaration order mutex jthread"),
    ),
    # TYPE (5)
    _cpp_spec(
        "SCAR-LANG-CPP-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("cpp member initializer list order", "constructor member initialization order"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("cpp forwarding reference template constructor", "universal reference constructor constraint"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        ("cpp auto reference deduction range loop", "const auto ref container iteration"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-TYPE-0004",
        "TYPE",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("cpp base pointer array of derived", "polymorphic array span pointer arithmetic"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-TYPE-0005",
        "TYPE",
        EXEC_TARGETS,
        "MIT",
        ("cpp braced initialization initializer_list", "std vector brace vs parenthesis constructor"),
    ),
    # BUILD (2)
    _cpp_spec(
        "SCAR-LANG-CPP-BUILD-0001",
        "BUILD",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("cpp one definition rule inline header", "header function definition multiple tu"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-BUILD-0002",
        "BUILD",
        EXEC_TARGETS,
        "CC-BY-3.0",
        ("cpp using namespace std header", "namespace qualification header file cpp"),
    ),
    # SEC (2)
    _cpp_spec(
        "SCAR-LANG-CPP-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("cpp random mt19937 seed random_device", "cpp cryptographic token generator"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("cpp unique_ptr array allocation new", "custom deleter malloc free unique_ptr"),
    ),
    # INTEROP (2)
    _cpp_spec(
        "SCAR-LANG-CPP-INTEROP-0001",
        "INTEROP",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("cpp extern c callback exception boundary", "shared library abi boundary exception"),
    ),
    _cpp_spec(
        "SCAR-LANG-CPP-INTEROP-0002",
        "INTEROP",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("cpp memcpy non trivially copyable struct", "memset cpp class object vtable"),
    ),
    # STORAGE (1)
    _cpp_spec(
        "SCAR-LANG-CPP-STORAGE-0001",
        "STORAGE",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("cpp fstream read write seekg seekp", "bidirectional file stream flush cpp"),
    ),
)

EXPECTED_DIAGNOSTIC_CODE_SCARS: Dict[str, List[str]] = {
    "std::bad_optional_access": ["SCAR-LANG-CPP-API-0007"],
    "std::bad_variant_access": ["SCAR-LANG-CPP-API-0007"],
    "std::bad_weak_ptr": ["SCAR-LANG-CPP-DATA-0009"],
    "std::system_error": ["SCAR-LANG-CPP-CONC-0010"],
    "std::ios_base::failure": ["SCAR-LANG-CPP-STORAGE-0001"],
    "SIGABRT": [
        "SCAR-LANG-CPP-ARCH-0004",
        "SCAR-LANG-CPP-CONC-0002",
        "SCAR-LANG-CPP-ERR-0001",
        "SCAR-LANG-CPP-INTEROP-0001",
    ],
}

EXPECTED_REMEDIATED_ANCHORS: Dict[str, str] = {
    "SCAR-LANG-CPP-CONC-0005": "#cp110-do-not-write-your-own-double-checked-locking-for-initialization",
    "SCAR-LANG-CPP-DATA-0001": "/bugprone/dangling-handle.html",
    "SCAR-LANG-CPP-API-0005": "/bugprone/inaccurate-erase.html",
    "SCAR-LANG-CPP-DATA-0008": "/readability/container-contains.html",
    "SCAR-LANG-CPP-DATA-0003": "#prolifetime-lifetime-safety-profile",
    "SCAR-LANG-CPP-CONC-0002": "#cp25-prefer-gsljoining_thread-over-stdthread",
    "SCAR-LANG-CPP-ERR-0001": "/DCL57-CPP.",
    "SCAR-LANG-CPP-TYPE-0003": "/performance/for-range-copy.html",
    "SCAR-LANG-CPP-INTEROP-0001": "/ERR59-CPP.",
    "SCAR-LANG-CPP-INTEROP-0002": "/OOP57-CPP.",
    "SCAR-LANG-CPP-CONC-0007": "/bugprone/unused-return-value.html",
    "SCAR-LANG-CPP-CONC-0008": "/cppcoreguidelines/no-suspend-with-lock.html",
    "SCAR-LANG-CPP-CONC-0009": "#cp2-avoid-data-races",
    "SCAR-LANG-CPP-CONC-0010": "/CON50-CPP.",
    "SCAR-LANG-CPP-DATA-0010": "#r37-do-not-pass-a-pointer-or-reference-obtained-from-an-aliased-smart-pointer",
    "SCAR-LANG-CPP-STORAGE-0001": "/FIO50-CPP.",
}


class TestCppScarsSchemaAndParity(unittest.TestCase):
  """Verify all 50 C++ scar JSON files, validators, provenance, and DB parity (GH-456)."""

  def test_cpp_json_files_match_canonical_schema_and_have_zero_db_drift(
      self,
  ) -> None:
    """All 50 JSON files under skills/makeflow/data/scars/cpp/ are valid and match SQLite."""
    self.assertTrue(
        os.path.isdir(CPP_SCARS_DIR),
        f"Missing C++ scars JSON directory: {CPP_SCARS_DIR}",
    )
    json_files = sorted(
        name for name in os.listdir(CPP_SCARS_DIR) if name.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in CPP_SCAR_SPECS)
    self.assertEqual(len(expected_files), 50)
    self.assertEqual(json_files, expected_files)

    validator = ScarCandidateValidator()
    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in CPP_SCAR_SPECS:
      json_path = os.path.join(CPP_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id, check="json_schema"):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(set(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertEqual(record["category"], spec.category)
        self.assertEqual(record["languages"], ["cpp"])
        self.assertIn(record["license"], APPROVED_CPP_LICENSES)
        self.assertEqual(record["license"], spec.expected_license)
        self.assertTrue(
            any(
                record["reference_url"].startswith(prefix)
                for prefix in APPROVED_CPP_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} reference_url '{record['reference_url']}' must use an approved permissive source",
        )
        self.assertEqual(
            validator.validate(record, enforce_raw_parity=False),
            [],
        )
        self.assertEqual(
            validate_socratic_probe(record["socratic_probe"], spec.scar_id),
            [],
        )
        self.assertEqual(
            validate_keywords(record["keywords"], spec.scar_id),
            [],
        )
        self.assertEqual(
            validate_provenance_fields(
                record["license"],
                record["reference_source"],
                record["reference_url"],
                scar_id=spec.scar_id,
            ),
            [],
        )

    loaded, load_errors = load_scar_json_files(DEFAULT_SCARS_JSON_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(CPP_SCAR_SPECS))

    parity = check_scars_db_parity(
        BUNDLED_SCARS_DB,
        DEFAULT_SCARS_JSON_DIR,
        upstream_dir=DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    )
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_cpp_scars_pass_row_contract_and_negative_falsification(
      self,
  ) -> None:
    """Every compiled SCAR-LANG-CPP-* row satisfies schema, provenance, and falsification checks."""
    validator = ScarCandidateValidator()
    for spec in CPP_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, check="row_contract"):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertTrue(
            any(
                (row["reference_url"] or "").startswith(prefix)
                for prefix in APPROVED_CPP_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} DB reference_url '{row['reference_url']}' not approved",
        )
      with self.subTest(scar_id=spec.scar_id, check="negative_falsification"):
        assert_scar_negative_falsification(
            self, BUNDLED_SCARS_DB, spec.scar_id, validator=validator
        )

  def test_remediated_anchors_and_iso_cpp_precision_regressions(self) -> None:
    """Remediated reference_url anchors and Round 1 ISO C++ prose tightenings stay intact."""
    for scar_id, expected_fragment in EXPECTED_REMEDIATED_ANCHORS.items():
      with self.subTest(scar_id=scar_id, expected_fragment=expected_fragment):
        row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, scar_id)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertIn(expected_fragment, row["reference_url"])

    data6 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-CPP-DATA-0006")
    self.assertIsNotNone(data6)
    assert data6 is not None
    self.assertNotIn("vec.push_back(vec[0])", data6["trap"])
    self.assertIn("emplace_back", data6["trap"])

    err4 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-CPP-ERR-0004")
    self.assertIsNotNone(err4)
    assert err4 is not None
    self.assertIn("make_deleter", err4["trap"])


class TestCppScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, diagnostic_codes, MCP, cpp->c inheritance, and sync survival (GH-456)."""

  def test_query_scars_and_mcp_discover_all_cpp_scars_and_inherit_c_scars(
      self,
  ) -> None:
    """Every C++ scar is recalled via query_scars and MCP, inheriting all C scars via cpp->c."""
    all_cpp = query_scars(
        BUNDLED_SCARS_DB,
        language="cpp",
        exclude_categories=["WORKFLOW"],
        limit=200,
    )
    all_cpp_ids = {row["id"] for row in all_cpp}
    expected_cpp_ids = {spec.scar_id for spec in CPP_SCAR_SPECS}
    self.assertTrue(
        expected_cpp_ids.issubset(all_cpp_ids),
        f"Missing C++ scars from language='cpp' query: {sorted(expected_cpp_ids - all_cpp_ids)}",
    )

    c_json_files = [
        name[:-5] for name in os.listdir(C_SCARS_DIR) if name.endswith(".json")
    ]
    self.assertGreaterEqual(len(c_json_files), 38)
    self.assertTrue(
        set(c_json_files).issubset(all_cpp_ids),
        f"cpp queries must inherit all C scars; missing: {sorted(set(c_json_files) - all_cpp_ids)}",
    )

    for spec in CPP_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, check="fts_discovery"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, check="mcp_discovery"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "cpp",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    for diag_code, expected_diag_ids in EXPECTED_DIAGNOSTIC_CODE_SCARS.items():
      with self.subTest(diagnostic_code=diag_code):
        diag_hits = query_scars(
            BUNDLED_SCARS_DB,
            language="cpp",
            diagnostic_code=diag_code,
            limit=20,
        )
        self.assertEqual(
            sorted(row["id"] for row in diag_hits),
            expected_diag_ids,
        )

    python_scars = query_scars(
        BUNDLED_SCARS_DB,
        language="python",
        exclude_categories=["WORKFLOW"],
        limit=200,
    )
    python_ids = {row["id"] for row in python_scars}
    self.assertEqual(
        python_ids & expected_cpp_ids,
        set(),
        "C++ scars must not leak into language='python' queries",
    )

    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="cpp",
        limit=10,
    )
    self.assertEqual(unrelated, [])

  def test_upstream_sync_preserves_all_cpp_scars(self) -> None:
    """SyncSyntheticScarsScript preserves all 50 C++ scars on an isolated TemporaryDirectory copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in CPP_SCAR_SPECS),
        etag='"mock-cpp-scars-etag"',
    )


class TestCppPolyglotGuideDefaults(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/cpp.md BaseScript, defaults, and links (GH-456)."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/cpp.md as UTF-8 text."""
    with open(CPP_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def _extract_h2_section(self, text: str, heading: str) -> str:
    """Extract the body of one H2 section from cpp.md."""
    self.assertIn(heading, text)
    _, body = text.split(heading, 1)
    next_h2 = re.search(r"(?m)^##\s+", body)
    if next_h2:
      body = body[: next_h2.start()]
    return body

  def test_cpp_guide_preserves_existing_sections_and_includes_basescript(
      self,
  ) -> None:
    """cpp.md preserves all 6 existing sections and implements a safe 6-stage BaseScript pattern."""
    text = self._read_guide()
    for existing_h2 in (
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Isolation and Memory Safety",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Testable Script Pattern (BaseScript)",
        "## Idiomatic Design Defaults",
    ):
      with self.subTest(section=existing_h2):
        self.assertIn(existing_h2, text)

    basescript_body = self._extract_h2_section(
        text, "## Testable Script Pattern (BaseScript)"
    )
    for required_symbol in (
        "SCAR-ARCH-0005",
        "class BaseScript",
        "std::istream",
        "std::ostream",
        "parse_args",
        "setup()",
        "run()",
        "cleanup(",
        "execute(",
        "catch (const std::exception&",
        "write_err(",
    ):
      with self.subTest(basescript_symbol=required_symbol):
        self.assertIn(required_symbol, basescript_body)
    self.assertNotIn("std::exit(", basescript_body)

    # BLOCKER-1 regression: CleanupGuard must close inside an inner block strictly
    # before `return exit_code;` so ~CleanupGuard() mutates exit_code prior to return.
    self.assertRegex(
        basescript_body,
        r"(?s)\{\s*struct CleanupGuard.*?guard\{\*this,\s*exit_code\};.*?\n\s*\}\s*\n\s*return exit_code;",
    )
    # Round 2 NBO-2 regression: write_err() must be noexcept and wrap stream writes
    # inside try { ... } catch (...) {} so stream exceptions never call std::terminate().
    self.assertRegex(
        basescript_body,
        r"(?s)void write_err\([^)]*\)\s*noexcept\s*\{\s*try\s*\{.*?\(\*err_\).*?\}\s*catch\s*\(\.\.\.\)\s*\{\s*\}\s*\}",
    )

  def test_cpp_guide_meets_bullet_budget_covers_idioms_and_permissive_links(
      self,
  ) -> None:
    """cpp.md defines <= 80 Idiomatic Design Defaults bullets and links only permissive references."""
    text = self._read_guide()
    defaults_body = self._extract_h2_section(
        text, "## Idiomatic Design Defaults"
    )
    subheadings = re.findall(r"(?m)^###\s+.+$", defaults_body)
    self.assertGreaterEqual(len(subheadings), 8, subheadings)
    self.assertIn("### Authoritative Lookup Resources", subheadings)

    all_bullets = re.findall(r"(?m)^-\s+.+$", defaults_body)
    self.assertGreaterEqual(len(all_bullets), 55)
    self.assertLessEqual(
        len(all_bullets),
        80,
        f"Idiomatic Design Defaults exceeds 80-bullet budget ({len(all_bullets)} bullets)",
    )

    for required_token in (
        "std::unique_ptr",
        "std::make_unique",
        "Rule of Zero",
        "explicit",
        "std::string_view",
        "std::span",
        "constexpr",
        "noexcept",
        "std::scoped_lock",
        "std::jthread",
        "std::call_once",
        "std::async",
        "co_await",
        'extern "C"',
        "std::fstream",
        "clang-tidy",
        "cppcheck",
        "-fsanitize=address,undefined",
        "https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines",
        "https://wiki.sei.cmu.edu/confluence/display/cplusplus/SEI+CERT+C%2B%2B+Coding+Standard",
        "https://google.github.io/styleguide/cppguide.html",
        "https://clang.llvm.org/extra/clang-tidy/checks/list.html",
    ):
      with self.subTest(required_token=required_token):
        self.assertIn(required_token, defaults_body)

    lowered = text.lower()
    for excluded_token in EXCLUDED_SOURCE_TOKENS:
      with self.subTest(excluded_token=excluded_token):
        self.assertNotIn(
            excluded_token,
            lowered,
            f"cpp.md must not reference excluded non-permissive source '{excluded_token}'",
        )

    self.assertIn(
        "Call `seekp` or `seekg` before writing after a `std::fstream` read. Call `flush` or `seekg` before reading after writes.",
        defaults_body,
    )
    self.assertNotIn(
        "Call `seekg`, `seekp`, or `flush` before switching a bidirectional `std::fstream` between reads and writes.",
        defaults_body,
    )

    _, lookup_section = defaults_body.split(
        "### Authoritative Lookup Resources", 1
    )
    lookup_urls = re.findall(r"\[[^\]]+\]\((https?://[^)\s]+)\)", lookup_section)
    self.assertGreaterEqual(len(lookup_urls), 8)
    for url in lookup_urls:
      with self.subTest(lookup_url=url):
        self.assertTrue(
            any(
                url.startswith(prefix)
                for prefix in APPROVED_CPP_REFERENCE_PREFIXES
            ),
            f"cpp.md lookup link '{url}' must match APPROVED_CPP_REFERENCE_PREFIXES",
        )

  def test_cpp_guide_idiomatic_defaults_obey_simple_english_rules(self) -> None:
    """Every procedural bullet under Idiomatic Design Defaults obeys Simple English <= 20-word rules."""
    text = self._read_guide()
    defaults_body = self._extract_h2_section(
        text, "## Idiomatic Design Defaults"
    )

    validator = ScarCandidateValidator()
    in_lookup = False
    checked_bullets = 0
    for lineno, raw_line in enumerate(defaults_body.splitlines(), start=1):
      stripped = raw_line.strip()
      if not stripped:
        continue
      if stripped.startswith("### "):
        in_lookup = stripped == "### Authoritative Lookup Resources"
        continue
      if in_lookup or re.match(r"^-\s+\[.+?\]\(https?://", stripped):
        continue
      is_bullet = stripped.startswith("- ")
      prose_line = stripped[2:].strip() if is_bullet else stripped
      if is_bullet:
        checked_bullets += 1
      candidate = {
          "id": f"CPP-GUIDE-L{lineno}",
          "wound": "Baseline descriptive sentence.",
          "trap": "Baseline trap sentence.",
          "circuit_breaker": "",
          "reflex": prose_line,
      }
      errors = validator.validate(candidate, enforce_raw_parity=False)
      self.assertEqual(
          errors,
          [],
          f"cpp.md Idiomatic Design Defaults line {lineno} failed Simple English validation: {errors}",
      )
    self.assertGreaterEqual(checked_bullets, 50)


if __name__ == "__main__":
  unittest.main()

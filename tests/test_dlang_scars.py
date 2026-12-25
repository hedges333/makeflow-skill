#!/usr/bin/env python3
"""Hermetic contract tests for bundled D (dlang) synthetic scars and polyglot defaults (GH-473).

Verifies all 24 Makeflow-authored D scars under
skills/makeflow/data/scars/dlang/, deterministic compilation into
skills/makeflow/data/scars_registry.db, read-only SQLite URI validation,
negative falsification, happy-path FTS5 and MCP workflow_query_scars recall,
and isolated upstream sync survival.
"""

import json
import os
import re
import sys
from typing import Dict, Tuple
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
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
DLANG_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "dlang")
DLANG_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "dlang.md"
)

ALLOWED_SOURCES_BY_LICENSE: Dict[str, Tuple[str, ...]] = {
    "BSL-1.0": (
        "Official D Language Specification (dlang/dlang.org)",
        "Official D Language Articles (dlang/dlang.org)",
        "Official D Phobos Documentation (dlang/dlang.org)",
    ),
}

ALLOWED_URL_PREFIX_BY_LICENSE: Dict[str, str] = {
    "BSL-1.0": "https://dlang.org/",
}

DLANG_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-DATA-0001",
        title="Guard Dynamic Array Slice Stomping and Reallocation Detachment on `~=` Appends",
        category="DATA",
        category_slug="data",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang dynamic array slice",
            "dlang assumeSafeAppend buffer reuse",
            "dlang slice dup idup copy",
            "dlang array capacity reallocation",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-DATA-0002",
        title="Preserve `ForwardRange` State with `.save` and Detach Transient `.front` Buffers",
        category="DATA",
        category_slug="data",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang InputRange ForwardRange save",
            "dlang File byLine transient buffer",
            "dlang byLineCopy idup line",
            "dlang std.range.primitives isForwardRange",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-DATA-0003",
        title="Avoid Mutating Associative Arrays During `foreach` or Across Cached Value Pointers",
        category="DATA",
        category_slug="data",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang associative array foreach",
            "dlang hash map key in aa",
            "dlang associative array rehash",
            "dlang aa.keys snapshot",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-DATA-0004",
        title="Avoid Shared Mutable Reference Initializers in Struct `.init` Defaults",
        category="DATA",
        category_slug="data",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang struct field default initializer",
            "dlang struct T.init shared state",
            "dlang struct mutable array member",
            "dlang CTFE struct default value",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-DATA-0005",
        title="Use `ref` Iteration in `foreach` When Mutating Struct Elements In Place",
        category="DATA",
        category_slug="data",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "dlang foreach ref struct",
            "dlang mutate struct array in place",
            "dlang foreach ref const large struct",
            "dlang value type iteration dlang",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-SEC-0001",
        title="Keep `@trusted` Boundaries Minimal and Audit Generic Template Instantiations",
        category="SEC",
        category_slug="sec",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang @safe @trusted @system",
            "dlang SafeD memory safety",
            "dlang template attribute inference safe",
            "dlang trusted wrapper function",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-SEC-0002",
        title="Prevent Stack Static Array Slice Escapes with `scope`, `return`, and `-preview=dip1000`",
        category="SEC",
        category_slug="sec",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang static array slice",
            "dlang dip1000 scope return",
            "dlang stack buffer slice",
            "dlang preview dip1000 flag",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-PERF-0001",
        title="Eliminate Hidden GC Allocations in `@nogc` and Real-Time Paths",
        category="PERF",
        category_slug="perf",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang @nogc real time path",
            "dlang -vgc compiler flag",
            "dlang delegate closure heap allocation",
            "dlang scope delegate parameter",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-PERF-0002",
        title="Preallocate with `reserve` or `std.array.appender` Instead of Loop `~=` Concatenation",
        category="PERF",
        category_slug="perf",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "dlang std.array.appender",
            "dlang array reserve preallocate",
            "dlang Appender put data",
            "dlang string building loop",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-TYPE-0001",
        title="Avoid Self-Referential Interior Pointers in Movable D Structs",
        category="TYPE",
        category_slug="type",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang struct interior pointer",
            "dlang std.algorithm.mutation.move struct",
            "dlang struct bitwise relocation",
            "dlang small buffer optimization struct",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-TYPE-0002",
        title="Prefer Explicit Copy Constructors Over Legacy `this(this)` Postblits for Qualified Structs",
        category="TYPE",
        category_slug="type",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "dlang struct copy constructor",
            "dlang this(this) postblit",
            "dlang const immutable struct copy",
            "dlang disable copy struct",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-TYPE-0003",
        title="Never Cast Away Transitive `const` or `immutable` to Mutate Data",
        category="TYPE",
        category_slug="type",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang cast immutable const",
            "dlang std.exception.assumeUnique",
            "dlang pure function immutable conversion",
            "dlang inout qualifier method",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-TYPE-0004",
        title="Pair Custom `opEquals` with Matching `toHash` and Guard Null Class References with `is null`",
        category="TYPE",
        category_slug="type",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "dlang opEquals toHash",
            "dlang class is null identity",
            "dlang custom associative array key",
            "dlang hashOf struct fields",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-CONC-0001",
        title="Respect Thread-Local Storage Defaults and Isolate `__gshared` to Audited Synchronized Boundaries",
        category="CONC",
        category_slug="conc",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang thread local storage TLS",
            "dlang __gshared global variable",
            "dlang std.concurrency send receive",
            "dlang migrate to shared",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-CONC-0002",
        title="Synchronize `shared` Data with `core.atomic` or Scoped Mutexes Before Casting Away `shared`",
        category="CONC",
        category_slug="conc",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang core.atomic atomicLoad atomicStore",
            "dlang shared cast mutex",
            "dlang core.sync.mutex Mutex",
            "dlang synchronized class block",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-SYS-0001",
        title="Never Allocate GC Memory or Dereference GC References Inside Class Destructors",
        category="SYS",
        category_slug="sys",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang class destructor ~this",
            "dlang GC finalizer cleanup",
            "dlang deterministic resource teardown",
            "dlang scope(exit) close handle",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-SYS-0002",
        title="Register Non-GC Heap Allocations Containing GC Pointers with `GC.addRange`",
        category="SYS",
        category_slug="sys",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang GC.addRange GC.removeRange",
            "dlang malloc storing GC pointers",
            "dlang custom allocator GC scanning",
            "dlang core.memory GC roots",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-INTEROP-0001",
        title="Null-Terminate D Strings with `toStringz` and Root Buffers Across `extern(C)` Calls",
        category="INTEROP",
        category_slug="interop",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang std.string.toStringz",
            "dlang extern(C) string pointer",
            "dlang GC.addRoot C callback",
            "dlang C interop null terminated string",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-INTEROP-0002",
        title="Match Platform C ABI Types via `core.stdc.config` and Mark `extern(C)` Callbacks `nothrow`",
        category="INTEROP",
        category_slug="interop",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang core.stdc.config c_long c_ulong",
            "dlang extern(C) callback nothrow",
            "dlang Windows x64 LLP64 C long",
            "dlang ImportC C header binding",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-I18N-0001",
        title="Opt Out of Implicit UTF-8 Auto-Decoding Explicitly with `byCodeUnit`, `byDchar`, or `byGrapheme`",
        category="I18N",
        category_slug="i18n",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "dlang string auto decoding",
            "dlang std.utf byCodeUnit",
            "dlang std.uni byGrapheme",
            "dlang UTF-8 string length walkLength",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-ERR-0001",
        title="Catch Recoverable `Exception` Instead of `Throwable` or Unrecoverable `Error` Subclasses",
        category="ERR",
        category_slug="err",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang try catch Exception Throwable",
            "dlang custom Exception class",
            "dlang nothrow scope(exit) unwinding",
            "dlang std.exception enforce",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-MATH-0001",
        title="Initialize Floating-Point Accumulators Explicitly and Guard Signed-to-Unsigned `size_t` Promotions",
        category="MATH",
        category_slug="math",
        languages=("dlang",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "dlang double float init NaN",
            "dlang signed unsigned size_t comparison",
            "dlang std.checkedint Checked arithmetic",
            "dlang arr.length integer promotion",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-ARCH-0001",
        title="Break `static this()` Circular Module Dependencies Before Startup Cycles Fail",
        category="ARCH",
        category_slug="arch",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dlang static this module constructor",
            "dlang shared static this initialization",
            "dlang circular module import cycle",
            "dlang DRT oncycle command line",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DLANG-API-0001",
        title="Check `.length` or `.empty` Instead of Implicit Slice Truthiness (`if (slice)`)",
        category="API",
        category_slug="api",
        languages=("dlang",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "dlang if slice boolean check",
            "dlang empty string vs null slice",
            "dlang slice.length slice.empty",
            "dlang zero length non null slice",
        ),
        expected_license="BSL-1.0",
        require_reference=True,
        max_keywords=None,
    ),
)


class TestDlangScarsSchemaAndParity(unittest.TestCase):
  """Verify D (dlang) JSON scar files, SQLite contract invariants, and negative checks (GH-473)."""

  def test_dlang_json_sources_exist_with_all_24_canonical_keys_and_db_parity(
      self,
  ) -> None:
    """Every D scar exists as a 24-key JSON file and matches scars_registry.db."""
    self.assertTrue(
        os.path.isdir(DLANG_SCARS_DIR),
        f"Expected D scar directory at {DLANG_SCARS_DIR}",
    )
    actual_files = sorted(
        fname for fname in os.listdir(DLANG_SCARS_DIR) if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in DLANG_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in DLANG_SCAR_SPECS:
      json_path = os.path.join(DLANG_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(set(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["dlang"])
        lic = record["license"]
        self.assertEqual(lic, spec.expected_license)
        self.assertIn(record["reference_source"], ALLOWED_SOURCES_BY_LICENSE[lic])
        self.assertTrue(
            str(record["reference_url"]).startswith(
                ALLOWED_URL_PREFIX_BY_LICENSE[lic]
            ),
            f"{spec.scar_id} URL {record['reference_url']!r} mismatches {lic}",
        )

    loaded, load_errors = load_scar_json_files(SCARS_ROOT_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(DLANG_SCAR_SPECS))

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, SCARS_ROOT_DIR)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_dlang_scars_pass_shared_contract_harness(self) -> None:
    """Every D scar row in scars_registry.db passes schema, prose, probe, keyword, and provenance checks."""
    validator = ScarCandidateValidator()
    for spec in DLANG_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        lic = row["license"]
        self.assertIn(row["reference_source"], ALLOWED_SOURCES_BY_LICENSE[lic])
        self.assertTrue(
            str(row["reference_url"]).startswith(
                ALLOWED_URL_PREFIX_BY_LICENSE[lic]
            )
        )

  def test_negative_falsification_rejects_malformed_dlang_scar_mutations(
      self,
  ) -> None:
    """Validators reject malformed prose, probes, keywords, and non-permissive licenses with specific messages."""
    validator = ScarCandidateValidator()
    sample_ids = (
        "SCAR-LANG-DLANG-DATA-0001",
        "SCAR-LANG-DLANG-SEC-0001",
        "SCAR-LANG-DLANG-CONC-0001",
        "SCAR-LANG-DLANG-INTEROP-0001",
    )
    for scar_id in sample_ids:
      with self.subTest(scar_id=scar_id):
        assert_scar_negative_falsification(
            self, BUNDLED_SCARS_DB, scar_id, validator=validator
        )
        row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, scar_id)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(validator.validate(row), [])

        mutated_semicolon = dict(row)
        mutated_semicolon["wound"] = f"{row['wound']}; bad."
        semi_errors = validator.validate(mutated_semicolon)
        self.assertTrue(
            any("semicolon" in err.lower() for err in semi_errors), semi_errors
        )

        mutated_emdash = dict(row)
        mutated_emdash["reflex"] = f"{row['reflex']} \u2014 bad."
        emdash_errors = validator.validate(mutated_emdash)
        self.assertTrue(
            any("em-dash" in err.lower() for err in emdash_errors),
            emdash_errors,
        )

        probe_errors = validate_socratic_probe("Check slice capacity.", scar_id)
        self.assertTrue(any("?" in err for err in probe_errors), probe_errors)

        kw_errors = validate_keywords([], scar_id)
        self.assertTrue(
            any("non-empty" in err.lower() for err in kw_errors), kw_errors
        )

        lic_errors = validate_provenance_fields(
            "GPL-3.0-only",
            "Official D Language Specification (dlang/dlang.org)",
            "https://dlang.org/spec/arrays.html",
            scar_id=scar_id,
            require_permissive_license=True,
        )
        self.assertTrue(
            any("permissive allowlist" in err.lower() for err in lic_errors),
            lic_errors,
        )

    empty_cb_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-DLANG-DATA-0005"
    )
    self.assertIsNotNone(empty_cb_row)
    assert empty_cb_row is not None
    self.assertEqual(validator.validate(empty_cb_row), [])
    mutated_none_cb = dict(empty_cb_row)
    mutated_none_cb["circuit_breaker"] = None
    none_cb_errors = validator.validate(mutated_none_cb)
    self.assertTrue(
        any("circuit_breaker" in err.lower() for err in none_cb_errors),
        none_cb_errors,
    )

  def test_remediated_type_0004_distinguishes_class_opEquals_from_is_identity(
      self,
  ) -> None:
    """SCAR-LANG-DLANG-TYPE-0004 accurately explains class == opEquals vs is identity."""
    row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-DLANG-TYPE-0004")
    self.assertIsNotNone(row)
    assert row is not None
    self.assertIn("is null", row["reflex"])
    self.assertIn("object.opEquals", row["wound"])
    self.assertNotIn("obj == null", row["wound"])


class TestDlangScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP workflow_query_scars, and upstream sync survival (GH-473)."""

  def test_query_scars_and_mcp_discover_all_dlang_scars_by_happy_path_queries(
      self,
  ) -> None:
    """Every D scar is recalled via query_scars and MCP workflow_query_scars using happy-path queries."""
    all_dlang = query_scars(
        BUNDLED_SCARS_DB,
        language="dlang",
        exclude_categories=["WORKFLOW"],
        limit=100,
    )
    all_dlang_ids = {row["id"] for row in all_dlang}
    expected_ids = {spec.scar_id for spec in DLANG_SCAR_SPECS}
    self.assertEqual(all_dlang_ids, expected_ids)

    for spec in DLANG_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, check="fts_discovery"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, check="mcp_discovery"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "dlang",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

  def test_comprehensive_dlang_keywords_rank_precisely_without_crowding(
      self,
  ) -> None:
    """Specific happy-path D queries rank intended scars first while unrelated queries return empty."""
    ranking_cases = (
        ("dlang assumeSafeAppend buffer reuse", "SCAR-LANG-DLANG-DATA-0001"),
        ("dlang File byLine transient buffer", "SCAR-LANG-DLANG-DATA-0002"),
        ("dlang preview dip1000 flag", "SCAR-LANG-DLANG-SEC-0002"),
        ("dlang -vgc compiler flag", "SCAR-LANG-DLANG-PERF-0001"),
        ("dlang std.algorithm.mutation.move struct", "SCAR-LANG-DLANG-TYPE-0001"),
        ("dlang core.atomic atomicLoad atomicStore", "SCAR-LANG-DLANG-CONC-0002"),
        ("dlang GC.addRange GC.removeRange", "SCAR-LANG-DLANG-SYS-0002"),
        ("dlang std.string.toStringz", "SCAR-LANG-DLANG-INTEROP-0001"),
        ("dlang core.stdc.config c_long c_ulong", "SCAR-LANG-DLANG-INTEROP-0002"),
        ("dlang std.utf byCodeUnit", "SCAR-LANG-DLANG-I18N-0001"),
        ("dlang DRT oncycle command line", "SCAR-LANG-DLANG-ARCH-0001"),
    )
    for query_text, expected_id in ranking_cases:
      with self.subTest(query=query_text, expected_id=expected_id):
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="dlang",
            limit=10,
        )
        hit_ids = [row["id"] for row in hits]
        self.assertIn(expected_id, hit_ids)
        self.assertEqual(
            hit_ids[0],
            expected_id,
            f"Specific D query '{query_text}' should rank {expected_id} first, got {hit_ids[:3]}",
        )

    for spec in DLANG_SCAR_SPECS:
      row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, spec.scar_id)
      self.assertIsNotNone(row)
      assert row is not None
      self.assertGreaterEqual(
          len(json.loads(row["keywords"])),
          10,
          f"{spec.scar_id} must carry comprehensive happy-path keywords",
      )

    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="dlang",
        limit=10,
    )
    self.assertEqual(unrelated, [])

  def test_upstream_sync_preserves_all_dlang_scars(self) -> None:
    """SyncSyntheticScarsScript preserves all 24 D scars on an isolated copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in DLANG_SCAR_SPECS),
        etag='"mock-dlang-scars-etag"',
    )


class TestDlangPolyglotGuideDefaults(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/dlang.md BaseScript pattern, defaults, and links (GH-473)."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/dlang.md as UTF-8 text."""
    with open(DLANG_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def _extract_h2_section(self, text: str, heading: str) -> str:
    """Extract the body of one H2 Markdown section up to the next H2 heading."""
    self.assertIn(heading, text)
    _, body = text.split(heading, 1)
    next_h2 = re.search(r"(?m)^##\s+", body)
    if next_h2:
      return body[: next_h2.start()]
    return body

  def test_dlang_guide_has_testable_script_pattern_basescript_lifecycle(
      self,
  ) -> None:
    """dlang.md defines Testable Script Pattern (BaseScript) covering all six SCAR-ARCH-0005 stages."""
    text = self._read_guide()
    section = self._extract_h2_section(
        text, "## Testable Script Pattern (BaseScript)"
    )
    for token in (
        "SCAR-ARCH-0005",
        "../14_design_patterns_and_architecture.md",
        "class BaseScript",
        "File input = stdin",
        "File output = stdout",
        "File errOut = stderr",
        "parseArgs",
        "setup()",
        "abstract int run()",
        "cleanup(int exitCode)",
        "scope(exit)",
        "catch (Exception",
        "int execute(",
    ):
      with self.subTest(token=token):
        self.assertIn(token, section)

    code_match = re.search(r"```d\s*\n(.*?)```", section, re.DOTALL)
    self.assertIsNotNone(code_match, "Expected fenced ```d block in BaseScript section")
    assert code_match is not None
    code_body = code_match.group(1)

    for forbidden_exit in ("core.stdc.stdlib", "exit(", "_exit(", "abort("):
      self.assertNotIn(
          forbidden_exit,
          code_body,
          f"BaseScript example must not call bare process exit '{forbidden_exit}'",
      )

    # BLOCKER-1: scope(exit) must reside inside an explicit inner block that closes
    # strictly before `return exitCode;` so cleanup failures update exitCode before return.
    self.assertRegex(
        code_body,
        r"int exitCode = 0;\s*\{\s*scope\(exit\)",
        "scope(exit) must sit inside an inner lexical block before return exitCode;",
    )
    self.assertRegex(
        code_body,
        r"\}\s*return exitCode;",
        "Inner lexical block must close before return exitCode;",
    )

  def test_dlang_guide_has_structured_idiomatic_design_defaults_within_bullet_budget(
      self,
  ) -> None:
    """dlang.md defines Idiomatic Design Defaults with topical subheadings and at most 80 bullets."""
    text = self._read_guide()
    defaults_body = self._extract_h2_section(text, "## Idiomatic Design Defaults")

    subheadings = re.findall(r"(?m)^###\s+.+$", defaults_body)
    self.assertGreaterEqual(
        len(subheadings),
        5,
        f"Expected at least 5 topical subheadings, found {subheadings}",
    )

    bullets = re.findall(r"(?m)^-\s+.+$", defaults_body)
    self.assertGreaterEqual(len(bullets), 30)
    self.assertLessEqual(
        len(bullets),
        80,
        f"Idiomatic Design Defaults exceeds 80-bullet budget ({len(bullets)} bullets)",
    )

  def test_dlang_guide_covers_safety_tooling_compatibility_and_permissive_links(
      self,
  ) -> None:
    """dlang.md covers D defaults, compatibility tokens, no dfmt --check, and BSL-1.0 links."""
    text = self._read_guide()
    self.assertNotIn("dfmt --check", text)
    self.assertNotIn("ddili.org", text)
    self.assertNotIn("CC-BY-4.0", text)
    for required_token in (
        "source/",
        "app.d",
        "unittest",
        "Ddoc",
        "Params:",
        "Returns:",
        "dub build --build=docs",
        "dscanner",
        "dub test",
        "dmd",
        "ldc2",
        "@safe",
        "@trusted",
        "@nogc",
        "-preview=dip1000",
        "assumeSafeAppend",
        ".dup",
        ".idup",
        "__gshared",
        "core.atomic",
        "isForwardRange",
        "byLineCopy",
        "byCodeUnit",
        "toStringz",
        "GC.addRange",
        "core.stdc.config",
        "https://dlang.org/spec/memory-safe-d-spec.html",
        "https://dlang.org/spec/arrays.html",
        "https://dlang.org/articles/d-array-article.html",
        "https://dlang.org/spec/struct.html",
        "https://dlang.org/spec/const3.html",
        "https://dlang.org/spec/garbage.html",
        "https://dlang.org/spec/interfaceToC.html",
        "https://dlang.org/articles/migrate-to-shared.html",
        "https://dlang.org/phobos/std_range_primitives.html",
        "https://dlang.org/phobos/core_atomic.html",
        "https://dlang.org/spec/statement.html#ForeachStatement",
        "https://dlang.org/dstyle.html",
    ):
      with self.subTest(token=required_token):
        self.assertIn(required_token, text)

  def test_dlang_guide_idiomatic_defaults_obey_simple_english_rules(
      self,
  ) -> None:
    """Every Idiomatic Design Defaults bullet obeys Simple English word limits and punctuation rules."""
    text = self._read_guide()
    defaults_body = self._extract_h2_section(text, "## Idiomatic Design Defaults")

    validator = ScarCandidateValidator()
    checked_bullets = 0
    for lineno, raw_line in enumerate(defaults_body.splitlines(), start=1):
      stripped = raw_line.strip()
      if not stripped or stripped.startswith("### "):
        continue
      if re.match(r"^-\s+\[.+?\]\(https?://", stripped):
        continue
      is_bullet = stripped.startswith("- ")
      prose_line = stripped[2:].strip() if is_bullet else stripped
      if is_bullet:
        checked_bullets += 1
        candidate = {
            "id": f"DLANG-GUIDE-L{lineno}",
            "wound": "Baseline descriptive sentence.",
            "trap": "Baseline trap sentence.",
            "circuit_breaker": "",
            "reflex": prose_line,
        }
      else:
        candidate = {
            "id": f"DLANG-GUIDE-L{lineno}",
            "wound": prose_line,
            "trap": "Baseline trap sentence.",
            "circuit_breaker": "",
            "reflex": "Baseline procedural sentence.",
        }
      errors = validator.validate(candidate, enforce_raw_parity=False)
      self.assertEqual(
          errors,
          [],
          f"dlang.md Idiomatic Design Defaults line {lineno} violates Simple English: {errors}",
      )

    self.assertGreaterEqual(checked_bullets, 30)


if __name__ == "__main__":
  unittest.main()

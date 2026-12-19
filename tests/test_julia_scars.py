#!/usr/bin/env python3
"""Hermetic contract tests for bundled Julia synthetic scars and polyglot defaults (GH-469).

Verifies all 22 Makeflow-authored Julia scars under
skills/makeflow/data/scars/julia/, deterministic compilation into
skills/makeflow/data/scars_registry.db, read-only SQLite URI validation,
negative falsification, happy-path FTS5 and MCP workflow_query_scars recall,
isolated upstream sync survival, and
skills/makeflow/references/polyglot/julia.md Idiomatic Design Defaults.
"""

import json
import os
import re
import sys
import unittest
from typing import Tuple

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
JULIA_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "julia")
JULIA_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "julia.md"
)
EXPECTED_REFERENCE_SOURCE = "Official Julia Manual (JuliaLang/julia)"

JULIA_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-TYPE-0001",
        title="Concrete Parametric Struct Fields Over Abstract Field Types",
        category="TYPE",
        category_slug="type",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia struct field types",
            "parametric composite type",
            "julia AbstractVector struct field",
            "julia struct Real Number abstract field",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-TYPE-0002",
        title="Type-Stable Loop Accumulators and Consistent Concrete Return Types",
        category="TYPE",
        category_slug="type",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "julia loop accumulator initialization",
            "julia zero eltype oftype",
            "julia function return type stability",
            "julia JET.jl type stability check",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-PERF-0001",
        title="Typed Const Globals and Function Parameters Over Untyped Globals",
        category="PERF",
        category_slug="perf",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia module global variable",
            "julia const declaration",
            "julia Ref mutable constant",
            "julia typed global annotation",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-PERF-0002",
        title="Column-Major Array Traversal and `@views` Slice Reuse",
        category="PERF",
        category_slug="perf",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "julia matrix nested loop",
            "julia array slicing views",
            "column major array traversal",
            "julia SubArray slice allocation",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-PERF-0003",
        title="Isolate Captured Variables in Closures with `let` Blocks",
        category="PERF",
        category_slug="perf",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "julia closure captured variable",
            "julia let block scope",
            "julia Core.Box type inference",
            "julia FastClosures let binding",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-PERF-0004",
        title="Separate Dynamic Dispatch from Hot Loops with Function Barriers",
        category="PERF",
        category_slug="perf",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "julia function barrier pattern",
            "julia heterogeneous Vector Any",
            "julia dynamic dispatch kernel",
            "julia Union splitting function barrier",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-PERF-0005",
        title="Avoid Runtime `Val` Construction and Unbounded Type-Parameter Specialization",
        category="PERF",
        category_slug="perf",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia Val type dispatch",
            "value type parameter julia",
            "compile time dispatch julia",
            "julia @nospecialize method compilation",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-SEC-0001",
        title="Guard `@inbounds` Usage with Proven Index Bounds and `@boundscheck`",
        category="SEC",
        category_slug="sec",
        languages=("julia",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia @inbounds macro",
            "julia @boundscheck checkbounds",
            "julia memory safe indexing",
            "julia --check-bounds=yes test flag",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-INTEROP-0001",
        title="Root Managed Objects with `GC.@preserve` Across Raw Pointer and `ccall` Boundaries",
        category="INTEROP",
        category_slug="interop",
        languages=("julia",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia GC.@preserve pointer",
            "julia ccall Ref Ptr",
            "julia C interop buffer lifetime",
            "julia unsafe_copyto! GC preserve",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-INTEROP-0002",
        title="Validate C ABI Signatures, Null Pointers, and Ownership Across `ccall` and `_jll` Libraries",
        category="INTEROP",
        category_slug="interop",
        languages=("julia",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia @ccall C library",
            "julia jll artifact wrapper",
            "julia unsafe_wrap own flag",
            "julia Cdouble Cfloat Cstring ABI",
            "julia BinaryBuilder jll package",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-SYS-0001",
        title="Initialize Raw C Pointers and External Handles Inside `__init__()` for Precompilation",
        category="SYS",
        category_slug="sys",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia module __init__ function",
            "julia package precompilation pointer",
            "julia dlopen library handle",
            "julia Libdl.dlopen inside __init__",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-CONC-0001",
        title="Never Index Shared Buffers by `Threads.threadid()` Under Task Migration",
        category="CONC",
        category_slug="conc",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia Threads.@threads parallel loop",
            "julia Threads.@spawn reduction",
            "julia thread local scratch buffer",
            "julia Threads.threadid() indexing",
            "julia interactive threadpool migration",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-CONC-0002",
        title="Synchronize Shared Mutable Collections and Struct Fields Across Concurrent Tasks",
        category="CONC",
        category_slug="conc",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia multithreaded Dict Vector push",
            "julia ReentrantLock lock synchronization",
            "julia @atomic mutable struct field",
            "julia lock do block ReentrantLock",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-CONC-0003",
        title="Avoid Lock Acquisition and Blocking Task Switches Inside GC Finalizers",
        category="CONC",
        category_slug="conc",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia finalizer resource cleanup",
            "julia close do block resource",
            "julia garbage collector finalizer callback",
            "julia non-blocking GC finalizer",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-CONC-0004",
        title="Use Task-Local or Independent Per-Task RNG Instances in Multithreaded Julia",
        category="CONC",
        category_slug="conc",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "julia Random default_rng multithreading",
            "julia Xoshiro MersenneTwister seed",
            "julia parallel Monte Carlo simulation",
            "julia TaskLocalRNG parallel sampling",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-ARCH-0001",
        title="Eliminate Type Piracy to Prevent Method Invalidations and Interop Breakage",
        category="ARCH",
        category_slug="arch",
        languages=("julia",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia multiple dispatch method extension",
            "julia Base function overload",
            "julia type piracy Aqua check",
            "julia Aqua.test_piracies package",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-DATA-0001",
        title="Avoid Shared Mutable References from `fill()` on Mutable Objects",
        category="DATA",
        category_slug="data",
        languages=("julia",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "julia fill array initialization",
            "julia array of vectors initialization",
            "julia comprehension mutable struct",
            "julia preallocate vector of vectors",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-DATA-0002",
        title="Use `eachindex` and `axes` Instead of `1:length` for Generic `AbstractArray` Indexing",
        category="DATA",
        category_slug="data",
        languages=("julia",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "julia AbstractArray generic indexing",
            "julia eachindex axes iteration",
            "julia OffsetArray compatibility",
            "julia Base.require_one_based_indexing",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-I18N-0001",
        title="Index UTF-8 `String` Values by Valid Codeunit Boundaries Rather Than Character Positions",
        category="I18N",
        category_slug="i18n",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "julia String indexing slicing",
            "julia UTF-8 character iteration",
            "julia nextind prevind eachindex",
            "julia thisind isvalid codeunit",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-MATH-0001",
        title="Guard Fixed-Width Integer Overflow and Three-Valued `missing` Comparisons",
        category="MATH",
        category_slug="math",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "julia Int64 integer arithmetic",
            "julia checked_add checked_mul BigInt",
            "julia missing value comparison",
            "julia Base.checked_sub checked_pow",
            "julia skipmissing DataFrames filter",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-AST-0001",
        title="Keep `@generated` Functions Pure and Handle World-Age Boundaries Explicitly",
        category="AST",
        category_slug="ast",
        languages=("julia",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia @generated function metaprogramming",
            "julia world age Base.invokelatest",
            "julia macro code generation",
            "julia invokelatest plugin callback",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-JULIA-API-0001",
        title="Avoid Calling `eval` Inside Library Functions at Runtime",
        category="API",
        category_slug="api",
        languages=("julia",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "julia Meta.parse dynamic dispatch",
            "julia symbol function lookup",
            "julia Dict function registry",
            "julia Core.eval inside function",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
    ),
)


class TestJuliaScarsSchemaAndParity(unittest.TestCase):
  """Verify Julia JSON scar files, SQLite contract invariants, and negative checks (GH-469)."""

  def test_julia_json_sources_exist_with_all_24_canonical_keys_and_db_parity(
      self,
  ) -> None:
    """Every Julia scar exists as a 24-key JSON file and matches scars_registry.db."""
    self.assertTrue(
        os.path.isdir(JULIA_SCARS_DIR),
        f"Expected Julia scar directory at {JULIA_SCARS_DIR}",
    )
    actual_files = sorted(
        fname for fname in os.listdir(JULIA_SCARS_DIR) if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in JULIA_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in JULIA_SCAR_SPECS:
      json_path = os.path.join(JULIA_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(set(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["julia"])
        self.assertEqual(record["license"], "MIT")
        self.assertEqual(record["reference_source"], EXPECTED_REFERENCE_SOURCE)
        self.assertTrue(
            str(record["reference_url"]).startswith(
                "https://docs.julialang.org/en/v1/"
            ),
            f"{spec.scar_id} must reference docs.julialang.org/en/v1/",
        )

    loaded, load_errors = load_scar_json_files(SCARS_ROOT_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(JULIA_SCAR_SPECS))

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, SCARS_ROOT_DIR)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_julia_scars_pass_shared_contract_harness(self) -> None:
    """Every Julia scar row in scars_registry.db passes schema, prose, probe, keyword, and provenance checks."""
    validator = ScarCandidateValidator()
    for spec in JULIA_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertEqual(row["reference_source"], EXPECTED_REFERENCE_SOURCE)
        self.assertTrue(
            str(row["reference_url"]).startswith(
                "https://docs.julialang.org/en/v1/"
            )
        )

  def test_negative_falsification_rejects_malformed_julia_scar_mutations(
      self,
  ) -> None:
    """Validators reject malformed prose, probes, keywords, and non-permissive licenses with specific messages."""
    validator = ScarCandidateValidator()
    sample_ids = (
        "SCAR-LANG-JULIA-TYPE-0001",
        "SCAR-LANG-JULIA-SEC-0001",
        "SCAR-LANG-JULIA-INTEROP-0001",
        "SCAR-LANG-JULIA-CONC-0001",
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

        probe_errors = validate_socratic_probe("Check bounds.", scar_id)
        self.assertTrue(
            any("?" in err for err in probe_errors), probe_errors
        )

        kw_errors = validate_keywords([], scar_id)
        self.assertTrue(
            any("non-empty" in err.lower() for err in kw_errors), kw_errors
        )

        lic_errors = validate_provenance_fields(
            "GPL-3.0-only",
            EXPECTED_REFERENCE_SOURCE,
            "https://docs.julialang.org/en/v1/manual/performance-tips/",
            scar_id=scar_id,
            require_permissive_license=True,
        )
        self.assertTrue(
            any("permissive allowlist" in err.lower() for err in lic_errors),
            lic_errors,
        )

    empty_cb_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-JULIA-DATA-0001"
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

  def test_remediated_julia_scar_probes_and_diagnostic_codes(self) -> None:
    """PERF-0002, AST-0001, and MATH-0001 satisfy precise probe and diagnostic contracts."""
    perf2 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-JULIA-PERF-0002")
    self.assertIsNotNone(perf2)
    assert perf2 is not None
    self.assertIn("first index", perf2["socratic_probe"].lower())
    self.assertIn("column-major", perf2["socratic_probe"].lower())
    self.assertNotIn("iterate rows", perf2["socratic_probe"].lower())

    ast1 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-JULIA-AST-0001")
    self.assertIsNotNone(ast1)
    assert ast1 is not None
    self.assertIn("`@generated` function", ast1["socratic_probe"])
    self.assertNotIn("replace it", ast1["socratic_probe"].lower())

    math1 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-JULIA-MATH-0001")
    self.assertIsNotNone(math1)
    assert math1 is not None
    self.assertIn("TypeError", json.loads(math1["diagnostic_codes"]))


class TestJuliaScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP workflow_query_scars, and upstream sync survival (GH-469)."""

  def test_query_scars_and_mcp_discover_all_julia_scars_by_happy_path_queries(
      self,
  ) -> None:
    """Every Julia scar is recalled via query_scars and MCP workflow_query_scars using happy-path queries."""
    all_julia = query_scars(
        BUNDLED_SCARS_DB,
        language="julia",
        exclude_categories=["WORKFLOW"],
        limit=100,
    )
    all_julia_ids = {row["id"] for row in all_julia}
    expected_ids = {spec.scar_id for spec in JULIA_SCAR_SPECS}
    self.assertEqual(all_julia_ids, expected_ids)

    for spec in JULIA_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, check="fts_discovery"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, check="mcp_discovery"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "julia",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

  def test_expanded_julia_keywords_recall_and_precision_without_crowding(
      self,
  ) -> None:
    """Expanded happy-path Julia keywords rank intended scars first without crowding (GH-501)."""
    expanded_cases = (
        ("julia Threads.threadid() indexing", "SCAR-LANG-JULIA-CONC-0001"),
        ("julia BinaryBuilder jll package", "SCAR-LANG-JULIA-INTEROP-0002"),
        ("julia Base.checked_sub checked_pow", "SCAR-LANG-JULIA-MATH-0001"),
        ("julia thisind isvalid codeunit", "SCAR-LANG-JULIA-I18N-0001"),
        ("julia Aqua.test_piracies package", "SCAR-LANG-JULIA-ARCH-0001"),
        ("julia Libdl.dlopen inside __init__", "SCAR-LANG-JULIA-SYS-0001"),
        ("julia JET.jl type stability check", "SCAR-LANG-JULIA-TYPE-0002"),
    )
    for query_text, expected_id in expanded_cases:
      with self.subTest(query=query_text, expected_id=expected_id):
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="julia",
            limit=10,
        )
        hit_ids = [row["id"] for row in hits]
        self.assertIn(expected_id, hit_ids)
        self.assertEqual(
            hit_ids[0],
            expected_id,
            f"Specific Julia query '{query_text}' should rank {expected_id} first, got {hit_ids[:3]}",
        )

    # Confirm multi-faceted Julia scars exceed the old 10-keyword cap cleanly.
    interop2 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-JULIA-INTEROP-0002"
    )
    self.assertIsNotNone(interop2)
    assert interop2 is not None
    self.assertGreater(len(json.loads(interop2["keywords"])), 10)

    # Non-vacuous negative precision check: unrelated query returns zero Julia scars.
    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="julia",
        limit=10,
    )
    self.assertEqual(unrelated, [])

  def test_upstream_sync_preserves_all_julia_scars(
      self,
  ) -> None:
    """SyncSyntheticScarsScript preserves all 22 Julia scars on an isolated copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in JULIA_SCAR_SPECS),
        etag='"mock-julia-scars-etag"',
    )


class TestJuliaPolyglotGuideDefaults(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/julia.md defaults, memory safety, and links (GH-469)."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/julia.md as UTF-8 text."""
    with open(JULIA_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_julia_guide_has_structured_idiomatic_design_defaults_within_bullet_budget(
      self,
  ) -> None:
    """julia.md defines Idiomatic Design Defaults with topical subheadings and at most 80 bullets."""
    text = self._read_guide()
    self.assertIn("## Idiomatic Design Defaults", text)
    _, defaults_body = text.split("## Idiomatic Design Defaults", 1)
    next_h2 = re.search(r"(?m)^##\s+", defaults_body)
    if next_h2:
      defaults_body = defaults_body[: next_h2.start()]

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

  def test_julia_guide_covers_memory_safety_tooling_and_official_links(
      self,
  ) -> None:
    """julia.md covers memory safety, concurrency, linter division of labor, and MIT docs links."""
    text = self._read_guide()
    for required_token in (
        "Pkg.test()",
        "JET",
        "Aqua",
        "JuliaFormatter",
        "@inbounds",
        "@boundscheck",
        "ccall",
        "_jll",
        "GC.@preserve",
        "__init__",
        "Threads.threadid()",
        "ReentrantLock",
        "@atomic",
        "@views",
        "column-major",
        "type piracy",
        "eachindex",
        "axes",
        "https://docs.julialang.org/en/v1/manual/performance-tips/",
        "https://docs.julialang.org/en/v1/manual/style-guide/",
        "https://docs.julialang.org/en/v1/manual/noteworthy-differences/",
        "https://docs.julialang.org/en/v1/manual/multi-threading/",
        "https://docs.julialang.org/en/v1/manual/calling-c-and-fortran-code/",
        "https://docs.julialang.org/en/v1/devdocs/boundscheck/",
        "https://docs.julialang.org/en/v1/manual/integers-and-floating-point-numbers/",
    ):
      with self.subTest(token=required_token):
        self.assertIn(required_token, text)

  def test_julia_guide_idiomatic_defaults_obey_simple_english_rules(
      self,
  ) -> None:
    """Every Idiomatic Design Defaults sentence obeys Simple English word limits and punctuation rules."""
    text = self._read_guide()
    _, defaults_body = text.split("## Idiomatic Design Defaults", 1)
    next_h2 = re.search(r"(?m)^##\s+", defaults_body)
    if next_h2:
      defaults_body = defaults_body[: next_h2.start()]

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
            "id": f"JULIA-GUIDE-L{lineno}",
            "wound": "Baseline descriptive sentence.",
            "trap": "Baseline trap sentence.",
            "circuit_breaker": "",
            "reflex": prose_line,
        }
      else:
        candidate = {
            "id": f"JULIA-GUIDE-L{lineno}",
            "wound": prose_line,
            "trap": "Baseline trap sentence.",
            "circuit_breaker": "",
            "reflex": "Baseline reflex sentence.",
        }
      errors = validator.validate(candidate, enforce_raw_parity=False)
      self.assertEqual(errors, [], f"Simple English violation on line {lineno}: {errors}")

    self.assertGreaterEqual(checked_bullets, 30)


if __name__ == "__main__":
  unittest.main()

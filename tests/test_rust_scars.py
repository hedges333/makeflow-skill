#!/usr/bin/env python3
"""Hermetic contract tests for Rust polyglot defaults and synthetic scars (GH-453).

Verifies skills/makeflow/references/polyglot/rust.md Idiomatic Design Defaults,
permissive official Rust reference links, exclusion of non-permissive sources,
and Simple English compliance, plus all 31 bundled SCAR-LANG-RUST-* scars in
skills/makeflow/data/scars/rust/ and skills/makeflow/data/scars_registry.db
using read-only SQLite URI opens and isolated TemporaryDirectory copies
(SCAR-TEST-0008, SCAR-TEST-0045, SCAR-LANG-PYTHON-SYS-0005).
"""

import json
import os
import re
import sys
from typing import Tuple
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
RUST_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "rust")
RUST_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "rust.md"
)

APPROVED_RUST_REFERENCE_PREFIXES: Tuple[str, ...] = (
    "https://doc.rust-lang.org/nomicon/",
    "https://rust-lang.github.io/api-guidelines/",
    "https://doc.rust-lang.org/reference/",
    "https://rust-lang.github.io/async-book/",
    "https://rust-lang.github.io/rust-clippy/",
    "https://doc.rust-lang.org/std/",
    "https://doc.rust-lang.org/cargo/",
    "https://docs.rs/tokio/latest/tokio/",
)

EXCLUDED_SOURCE_TOKENS: Tuple[str, ...] = (
    "effective rust",
    "effective-rust",
    "lurklurk.org",
    "rust design patterns",
    "rust-unofficial.github.io/patterns",
    "cc-by-nc",
    "mpl-2.0",
)

RUST_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-ASYNC-0001",
        title="Blocking Async Executor Threads With Synchronous I/O or Heavy CPU Loops",
        category="ASYNC",
        category_slug="async",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "tokio spawn_blocking",
            "std::fs inside async",
            "std::thread::sleep async",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-ASYNC-0002",
        title="Holding Synchronous MutexGuard or RefCell Borrows Across `.await` Points",
        category="ASYNC",
        category_slug="async",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust MutexGuard await",
            "RefCell borrow across await",
            "tokio::sync::Mutex",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-ASYNC-0003",
        title="Cancel-Unsafe Futures Dropped Mid-Await Inside `select!` Branches",
        category="ASYNC",
        category_slug="async",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "tokio select! loop",
            "rust async cancellation safety",
            "AsyncReadExt read_buf",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-CONC-0001",
        title="Lock Poisoning Panic Cascades and Torn State on `PoisonError::into_inner`",
        category="CONC",
        category_slug="conc",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust mutex poisoning",
            "std::sync::Mutex lock",
            "sync lock recovery rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-CONC-0002",
        title="Insufficient Atomic Memory Ordering Breaking Cross-Thread Publication",
        category="CONC",
        category_slug="conc",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "std::sync::atomic",
            "AtomicUsize Acquire Release",
            "Ordering::Relaxed rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-CONC-0003",
        title="Unsound Manual `Send` and `Sync` Implementations on Raw-Pointer or Thread-Bound Types",
        category="CONC",
        category_slug="conc",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "unsafe impl Send",
            "unsafe impl Sync",
            "raw pointer Send Sync",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-DATA-0001",
        title="`Rc` and `Arc` Reference Cycles Retaining Heap Memory Permanently",
        category="DATA",
        category_slug="data",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust Rc RefCell tree",
            "Rc downgrade Weak",
            "Arc Mutex graph",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-DATA-0002",
        title="Broken `Hash`, `Eq`, or `Borrow` Contracts and Interior Mutability in Map Keys",
        category="DATA",
        category_slug="data",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust custom Hash Eq",
            "Borrow trait lookup key",
            "HashMap key PartialEq",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-DATA-0003",
        title="Nondeterministic `HashMap` and `HashSet` Iteration Breaking Reproducible Outputs",
        category="DATA",
        category_slug="data",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "rust HashMap iteration order",
            "BTreeMap vs HashMap",
            "RandomState SipHash rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-DATA-0004",
        title="Relying on `Drop` Execution for `unsafe` Memory Soundness Under `mem::forget`",
        category="DATA",
        category_slug="data",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "std::mem::forget soundness",
            "scoped thread closure api",
            "rust RAII guard unsafe",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-ERR-0001",
        title="Panicking Inside `Drop::drop` Triggering Immediate Double-Panic Process Aborts",
        category="ERR",
        category_slug="err",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust impl Drop cleanup",
            "std::thread::panicking",
            "fallible close method rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-ERR-0002",
        title="Discarded Write Failures on `BufWriter` and `File` Drop Without Explicit Flush",
        category="ERR",
        category_slug="err",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "BufWriter flush into_inner",
            "std::fs::File sync_all",
            "durable file write rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-ERR-0003",
        title="Exposing Opaque `anyhow` or Boxed Errors in Public Library Crate APIs",
        category="ERR",
        category_slug="err",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "rust library Result design",
            "anyhow in binary crate",
            "structured domain result rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-SEC-0001",
        title="Aliasing Undefined Behavior From Overlapping `&mut` References in `unsafe` Code",
        category="SEC",
        category_slug="sec",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust UnsafeCell aliasing",
            "cargo miri test",
            "stacked borrows rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-SEC-0002",
        title="Unsound Manual `Pin` Projections Violating Structural Pinning Invariants",
        category="SEC",
        category_slug="sec",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust Pin projection",
            "pin-project-lite",
            "get_unchecked_mut rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-SEC-0003",
        title="Reading Uninitialized Memory or Invalid Bit Patterns via `MaybeUninit` and `transmute`",
        category="SEC",
        category_slug="sec",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust MaybeUninit assume_init",
            "std::mem::transmute",
            "ptr::write MaybeUninit",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-SEC-0004",
        title="Broken `unsafe` Exception Safety Leaving Invalid Invariants During Mid-Mutation Panics",
        category="SEC",
        category_slug="sec",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust unsafe exception safety",
            "Vec set_len unsafe",
            "ptr::copy drop guard",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-SEC-0005",
        title="Violating `#[repr(C)]` Layout or `slice::from_raw_parts` Null, Alignment, and Size Preconditions",
        category="SEC",
        category_slug="sec",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "slice::from_raw_parts rust",
            "NonNull dangling empty slice",
            "bytemuck zerocopy rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-INTEROP-0001",
        title="Unwinding a Rust Panic Across an `extern \"C\"` FFI Boundary",
        category="INTEROP",
        category_slug="interop",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "extern C fn rust",
            "std::panic::catch_unwind ffi",
            "no_mangle ffi entrypoint",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-INTEROP-0002",
        title="Cross-Allocator Free Mismatches and Ownership Leaks on FFI Raw Pointers",
        category="INTEROP",
        category_slug="interop",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "CString into_raw from_raw",
            "Box into_raw from_raw ffi",
            "rust C allocator ownership",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-MATH-0001",
        title="Silent Two's-Complement Integer Overflow Wrapping in `--release` Builds",
        category="MATH",
        category_slug="math",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "cargo build release overflow",
            "checked_add checked_mul rust",
            "saturating_sub rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-MATH-0002",
        title="Silent Bit Truncation and Sign Reinterpretation From Numeric `as` Casts",
        category="MATH",
        category_slug="math",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "usize to u32 TryFrom",
            "clippy cast_possible_truncation",
            "rust integer conversion as",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-I18N-0001",
        title="UTF-8 Byte-Index Slicing Panics on Multi-Byte `str` Character Boundaries",
        category="I18N",
        category_slug="i18n",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "truncate String UTF-8",
            "str::get char_indices",
            "is_char_boundary rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-API-0001",
        title="Minor-Release SemVer Breakage on Public Enums and Structs Missing `#[non_exhaustive]`",
        category="API",
        category_slug="api",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "non_exhaustive attribute rust",
            "library crate semver stability",
            "rust public enum api",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-API-0002",
        title="Unsealed Public Traits Enabling Breaking Downstream Implementations",
        category="API",
        category_slug="api",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "rust sealed trait pattern",
            "private Sealed supertrait",
            "pub trait semver evolution",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-API-0003",
        title="Struct Field Drop Order Hazards With Dependent Handles and Guards",
        category="API",
        category_slug="api",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust struct field drop order",
            "ManuallyDrop explicit Drop",
            "dependent handle struct teardown",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-PERF-0001",
        title="Monomorphization Code Bloat From Large Generic API Functions",
        category="PERF",
        category_slug="perf",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "monomorphization inner helper",
            "rust AsRef Path generic",
            "rust compile time binary size",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-PERF-0002",
        title="Unbuffered Per-Write or Per-Read Syscalls on `File`, `TcpStream`, and `Stdout`",
        category="PERF",
        category_slug="perf",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "rust File BufReader BufWriter",
            "stdout lock BufWriter cli",
            "TcpStream buffered io rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-TYPE-0001",
        title="Incorrect Lifetime Variance and Missing `PhantomData` on Raw-Pointer Wrappers",
        category="TYPE",
        category_slug="type",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust PhantomData variance",
            "subtyping covariance invariance rust",
            "dropck PhantomData rust",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-DEP-0001",
        title="Non-Additive Cargo Feature Flags Breaking Workspace Feature Unification",
        category="DEP",
        category_slug="dep",
        languages=("rust",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "rust feature unification",
            "Cargo.toml features cfg",
            "no-default-features std crate",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-RUST-TEST-0001",
        title="Process-Global `std::env::set_var` and Working-Directory Races in Parallel `cargo test`",
        category="TEST",
        category_slug="test",
        languages=("rust",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "std::env::set_var test",
            "set_current_dir unit test",
            "Command::env integration test",
        ),
        expected_license="MIT",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
)


class TestRustScarsSchemaAndParity(unittest.TestCase):
  """Verify Rust JSON scar files, SQLite contracts, and negative falsification (GH-453)."""

  def test_rust_json_sources_exist_with_all_24_canonical_keys_and_db_parity(
      self,
  ) -> None:
    """Every Rust scar exists as a 24-key JSON file and compiles cleanly into scars_registry.db."""
    self.assertTrue(
        os.path.isdir(RUST_SCARS_DIR),
        f"Expected Rust scar directory at {RUST_SCARS_DIR}",
    )
    actual_files = sorted(
        fname for fname in os.listdir(RUST_SCARS_DIR) if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in RUST_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in RUST_SCAR_SPECS:
      json_path = os.path.join(RUST_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(set(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["rust"])
        self.assertEqual(record["license"], "MIT")
        self.assertTrue(
            any(
                str(record["reference_url"]).startswith(prefix)
                for prefix in APPROVED_RUST_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} reference_url must use an approved permissive Rust URL: {record['reference_url']}",
        )

    loaded, load_errors = load_scar_json_files(SCARS_ROOT_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(RUST_SCAR_SPECS))

    parity = check_scars_db_parity(
        BUNDLED_SCARS_DB,
        DEFAULT_SCARS_JSON_DIR,
        upstream_dir=DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    )
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_rust_scars_pass_shared_contract_harness(self) -> None:
    """Every Rust scar row in scars_registry.db passes schema, validator, probe, keyword, and SPDX checks."""
    validator = ScarCandidateValidator()
    for spec in RUST_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertTrue(
            any(
                str(row["reference_url"]).startswith(prefix)
                for prefix in APPROVED_RUST_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} DB reference_url not in approved prefixes: {row['reference_url']}",
        )

  def test_negative_falsification_rejects_malformed_rust_scar_mutations(
      self,
  ) -> None:
    """Validators reject malformed prose, probes, keywords, None circuit_breaker, and non-permissive licenses."""
    validator = ScarCandidateValidator()
    sample_ids = (
        "SCAR-LANG-RUST-ASYNC-0001",
        "SCAR-LANG-RUST-SEC-0001",
        "SCAR-LANG-RUST-INTEROP-0001",
        "SCAR-LANG-RUST-MATH-0001",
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

        probe_errors = validate_socratic_probe("Check aliasing.", scar_id)
        self.assertTrue(any("?" in err for err in probe_errors), probe_errors)

        kw_errors = validate_keywords([], scar_id)
        self.assertTrue(
            any("non-empty" in err.lower() for err in kw_errors), kw_errors
        )

        for disallowed_license in ("GPL-3.0-only", "CC-BY-NC-ND-4.0", "MPL-2.0"):
          lic_errors = validate_provenance_fields(
              disallowed_license,
              "Disallowed Source",
              "https://doc.rust-lang.org/nomicon/",
              scar_id=scar_id,
              require_permissive_license=True,
          )
          self.assertTrue(
              any("permissive allowlist" in err.lower() for err in lic_errors),
              lic_errors,
          )

    empty_cb_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-RUST-DATA-0003"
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

  def test_remediated_rust_scar_probes_breakers_and_clippy_blind_spots(
      self,
  ) -> None:
    """ERR-0003, SEC-0005, ASYNC-0002, and DATA-0002 satisfy Round 1 NBO wording and FTS recall."""
    err3 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-RUST-ERR-0003")
    self.assertIsNotNone(err3)
    assert err3 is not None
    self.assertIn("public library error type", err3["socratic_probe"])
    thiserror_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="thiserror",
        language="rust",
        exclude_categories=["WORKFLOW"],
        limit=10,
    )
    self.assertIn(
        "SCAR-LANG-RUST-ERR-0003", [row["id"] for row in thiserror_hits]
    )

    sec5 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-RUST-SEC-0005")
    self.assertIsNotNone(sec5)
    assert sec5 is not None
    self.assertIn("or code casts a non-`#[repr(C)]`", sec5["circuit_breaker"])

    async2 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-RUST-ASYNC-0002"
    )
    self.assertIsNotNone(async2)
    assert async2 is not None
    self.assertIn("LocalSet", async2["trap"])
    self.assertIn("Clippy", async2["trap"])

    data2 = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-RUST-DATA-0002"
    )
    self.assertIsNotNone(data2)
    assert data2 is not None
    self.assertIn("Borrow<K>", data2["trap"])
    self.assertIn("Clippy", data2["trap"])


class TestRustScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP workflow_query_scars, and upstream sync survival (GH-453)."""

  def test_query_scars_and_mcp_discover_all_rust_scars_by_happy_path_queries(
      self,
  ) -> None:
    """Every Rust scar is recalled via query_scars and MCP workflow_query_scars using happy-path queries."""
    all_rust = query_scars(
        BUNDLED_SCARS_DB,
        language="rust",
        exclude_categories=["WORKFLOW"],
        limit=100,
    )
    all_rust_ids = {row["id"] for row in all_rust}
    expected_ids = {spec.scar_id for spec in RUST_SCAR_SPECS}
    self.assertEqual(all_rust_ids, expected_ids)

    for spec in RUST_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, check="fts_discovery"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, check="mcp_discovery"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "rust",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    tokio_hits = query_scars(
        BUNDLED_SCARS_DB,
        language="rust",
        framework="tokio",
        limit=25,
    )
    self.assertEqual(
        sorted(row["id"] for row in tokio_hits),
        [
            "SCAR-LANG-RUST-ASYNC-0001",
            "SCAR-LANG-RUST-ASYNC-0002",
            "SCAR-LANG-RUST-ASYNC-0003",
        ],
    )

    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="rust",
        limit=10,
    )
    self.assertEqual(unrelated, [])

  def test_upstream_sync_preserves_all_rust_scars(self) -> None:
    """SyncSyntheticScarsScript preserves all 31 Rust scars on an isolated TemporaryDirectory copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in RUST_SCAR_SPECS),
        etag='"mock-rust-scars-etag"',
    )


class TestRustPolyglotGuideDefaults(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/rust.md defaults and links (GH-453)."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/rust.md as UTF-8 text."""
    with open(RUST_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def _extract_idiomatic_defaults(self, text: str) -> str:
    """Extract the H2 body of Idiomatic Design Defaults from rust.md."""
    self.assertIn("## Idiomatic Design Defaults", text)
    _, body = text.split("## Idiomatic Design Defaults", 1)
    next_h2 = re.search(r"(?m)^##\s+", body)
    if next_h2:
      body = body[: next_h2.start()]
    return body

  def test_rust_guide_preserves_existing_sections_and_meets_bullet_budget(
      self,
  ) -> None:
    """rust.md preserves prior sections and defines <= 80 Idiomatic Design Defaults bullets."""
    text = self._read_guide()
    for existing_h2 in (
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Isolation",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Testable Script Pattern (Runner)",
        "## Idiomatic Design Defaults",
    ):
      with self.subTest(section=existing_h2):
        self.assertIn(existing_h2, text)

    defaults_body = self._extract_idiomatic_defaults(text)
    subheadings = re.findall(r"(?m)^###\s+.+$", defaults_body)
    self.assertGreaterEqual(len(subheadings), 6, subheadings)
    self.assertIn("### Authoritative Lookup Resources", subheadings)

    all_bullets = re.findall(r"(?m)^-\s+.+$", defaults_body)
    self.assertGreaterEqual(len(all_bullets), 45)
    self.assertLessEqual(
        len(all_bullets),
        80,
        f"Idiomatic Design Defaults exceeds 80-bullet budget ({len(all_bullets)} bullets)",
    )

  def test_rust_guide_covers_idioms_permissive_links_and_excludes_non_permissive_sources(
      self,
  ) -> None:
    """rust.md includes required idioms and MIT/Apache-2.0 links while omitting excluded sources."""
    text = self._read_guide()
    defaults_body = self._extract_idiomatic_defaults(text)

    for required_token in (
        "enum",
        "newtype",
        "typestate",
        "thiserror",
        "anyhow",
        "&str",
        "&[T]",
        "unsafe",
        "// SAFETY:",
        "cargo clippy --all-targets -- -D warnings",
        "cargo test",
        "cargo miri",
        "spawn_blocking",
        "MutexGuard",
        "select!",
        "Weak",
        "BufWriter",
        "#[non_exhaustive]",
        "checked_add",
        "TryFrom",
        "char_indices",
        "PhantomData",
        "catch_unwind",
        "pin-project-lite",
        "https://doc.rust-lang.org/nomicon/",
        "https://rust-lang.github.io/api-guidelines/",
        "https://doc.rust-lang.org/reference/",
        "https://rust-lang.github.io/async-book/",
        "https://rust-lang.github.io/rust-clippy/master/index.html",
        "https://doc.rust-lang.org/std/",
        "https://doc.rust-lang.org/cargo/reference/features.html",
        "https://docs.rs/tokio/latest/tokio/",
    ):
      with self.subTest(required_token=required_token):
        self.assertIn(required_token, defaults_body)

    lowered = text.lower()
    for excluded_token in EXCLUDED_SOURCE_TOKENS:
      with self.subTest(excluded_token=excluded_token):
        self.assertNotIn(
            excluded_token,
            lowered,
            f"rust.md must not reference excluded non-permissive source '{excluded_token}'",
        )

    self.assertIn("### Authoritative Lookup Resources", defaults_body)
    _, lookup_section = defaults_body.split(
        "### Authoritative Lookup Resources", 1
    )
    lookup_urls = re.findall(r"\[[^\]]+\]\((https?://[^)\s]+)\)", lookup_section)
    self.assertGreaterEqual(len(lookup_urls), 10)
    for url in lookup_urls:
      with self.subTest(lookup_url=url):
        self.assertTrue(
            any(url.startswith(prefix) for prefix in APPROVED_RUST_REFERENCE_PREFIXES),
            f"rust.md lookup link '{url}' must match APPROVED_RUST_REFERENCE_PREFIXES",
        )

  def test_rust_guide_idiomatic_defaults_obey_simple_english_rules(
      self,
  ) -> None:
    """Every procedural sentence under Idiomatic Design Defaults obeys Simple English <= 20-word rules."""
    text = self._read_guide()
    defaults_body = self._extract_idiomatic_defaults(text)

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
          "id": f"RUST-GUIDE-L{lineno}",
          "wound": "Baseline descriptive sentence.",
          "trap": "Baseline trap sentence.",
          "circuit_breaker": "",
          "reflex": prose_line,
      }
      errors = validator.validate(candidate, enforce_raw_parity=False)
      self.assertEqual(
          errors,
          [],
          f"rust.md Idiomatic Design Defaults line {lineno} failed Simple English validation: {errors}",
      )
    self.assertGreaterEqual(checked_bullets, 40)


if __name__ == "__main__":
  unittest.main()

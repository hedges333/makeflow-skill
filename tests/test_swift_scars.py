#!/usr/bin/env python3
"""Hermetic contract tests for Swift polyglot defaults and synthetic scars (GH-462).

Verifies skills/makeflow/references/polyglot/swift.md Testable Script Pattern
(Runner), Idiomatic Design Defaults, permissive official Swift reference links,
Simple English compliance, lib/scars/automation.py native linter hints, and all
37 bundled SCAR-LANG-SWIFT-* scars in skills/makeflow/data/scars/swift/ and
skills/makeflow/data/scars_registry.db using read-only SQLite URI opens and
isolated TemporaryDirectory copies (SCAR-TEST-0008, SCAR-TEST-0045,
SCAR-SYS-0005).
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

from lib.scars.automation import (
    _NATIVE_LINTER_HINTS,
    classify_enforcement_mechanisms,
)
from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    DEFAULT_SCARS_JSON_DIR,
    DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    check_scars_db_parity,
    load_scar_json_files,
)
from lib.scars.candidate import (
    ScarCandidateValidator,
    _CONTRACTION_RE,
    count_words_in_sentence,
    split_into_sentences,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import validate_provenance_fields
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

SCARS_ROOT_DIR = os.path.join(REPO_ROOT, "skills", "makeflow", "data", "scars")
SWIFT_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "swift")
SWIFT_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "swift.md"
)

APPROVED_SWIFT_REFERENCE_PREFIXES: Tuple[str, ...] = (
    "https://docs.swift.org/swift-book/",
    "https://www.swift.org/documentation/api-design-guidelines/",
    "https://www.swift.org/migration/documentation/swift-6-concurrency-migration-guide/",
    "https://github.com/swiftlang/swift-evolution/blob/main/proposals/",
    "https://github.com/swiftlang/swift-foundation/",
    "https://github.com/apple/swift-crypto/",
)

EXCLUDED_SOURCE_TOKENS: Tuple[str, ...] = (
    "swift apprentice",
    "pro swift",
    "hacking with swift",
    "objc.io",
    "cc-by-nc",
    "mpl-2.0",
    "gpl-3.0",
)

SWIFT_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-CONC-0001",
        title="Actor Reentrancy Invalidating Pre-Suspension Invariants Across `await`",
        category="CONC",
        category_slug="conc",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift actor await",
            "swift actor state mutation",
            "swift actor cache download",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-CONC-0002",
        title="Blocking the Cooperative Thread Pool With Semaphores, Locks, or Synchronous I/O Inside Async Tasks",
        category="CONC",
        category_slug="conc",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift dispatchsemaphore async",
            "swift cooperative thread pool",
            "swift async lock synchronization",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-CONC-0003",
        title="Unchecked `@unchecked Sendable` and `nonisolated(unsafe)` Suppressing Data-Race Diagnostics Without Synchronization",
        category="CONC",
        category_slug="conc",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift unchecked sendable",
            "swift nonisolated unsafe",
            "swift sendable class conformance",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-CONC-0004",
        title="Blocking `@MainActor` With Heavy Synchronous Work and Ignoring `nonisolated` Executor Hopping",
        category="CONC",
        category_slug="conc",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift mainactor async function",
            "swift nonisolated executor hopping",
            "swift global actor main thread",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-ASYNC-0001",
        title="Unstructured `Task` and `Task.detached` Lifetimes Outliving Callers and Escaping Structured Cancellation",
        category="ASYNC",
        category_slug="async",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift unstructured task",
            "swift task detached",
            "swift task cancellation lifecycle",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-ASYNC-0002",
        title="Long-Running Async Loops Ignoring `Task.checkCancellation()` and `withTaskCancellationHandler` Cleanup",
        category="ASYNC",
        category_slug="async",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift task checkcancellation",
            "swift withtaskcancellationhandler",
            "swift cooperative cancellation loop",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-ASYNC-0003",
        title="Resuming `CheckedContinuation` or `UnsafeContinuation` Zero Times or Multiple Times",
        category="ASYNC",
        category_slug="async",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift withcheckedcontinuation",
            "swift withcheckedthrowingcontinuation",
            "swift bridge callback async",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-ASYNC-0004",
        title="Unbounded Child Task Accumulation in `withTaskGroup` Without Draining Completed Results",
        category="ASYNC",
        category_slug="async",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift withtaskgroup addtask",
            "swift throwingtaskgroup concurrency limit",
            "swift taskgroup next drain",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-STATE-0001",
        title="Strong Reference Retain Cycles in Escaping Closures Missing `[weak self]`",
        category="STATE",
        category_slug="state",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift escaping closure self",
            "swift weak self capture list",
            "swift closure property arc",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-STATE-0002",
        title="`unowned` Reference Captures Trapping With Fatal Crashes After Target Deallocation",
        category="STATE",
        category_slug="state",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift unowned self closure",
            "swift unowned vs weak",
            "swift capture list lifetime",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-STATE-0003",
        title="Strong Delegate Properties and Parent-Child Reference Graphs Creating ARC Retain Cycles",
        category="STATE",
        category_slug="state",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift weak var delegate",
            "swift delegate protocol anyobject",
            "swift parent child class reference",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-STATE-0004",
        title="Unbounded `AsyncStream` Buffering Without Explicit `BufferingPolicy` or `onTermination` Cleanup",
        category="STATE",
        category_slug="state",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift asyncstream bufferingpolicy",
            "swift asyncstream ontermination",
            "swift asyncthrowingstream continuation",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-STATE-0005",
        title="Implicit Strong `self` Retention Inside Long-Lived `Task` Loops Preventing `deinit`",
        category="STATE",
        category_slug="state",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift task self capture loop",
            "swift for await task deinit",
            "swift task weak self stream",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-DATA-0001",
        title="Mutable Reference-Type Properties Inside `struct` Breaking Value Semantics Across Copies",
        category="DATA",
        category_slug="data",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift struct reference property",
            "swift copy on write isknownuniquelyreferenced",
            "swift value semantics struct",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-DATA-0002",
        title="Inconsistent `Equatable` and `Hashable` Implementations Breaking `Dictionary` and `Set` Lookups",
        category="DATA",
        category_slug="data",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift custom hashable equatable",
            "swift hash into hasher",
            "swift dictionary key hashable",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-DATA-0003",
        title="Indexing `ArraySlice` From Zero Instead of `startIndex` Causing Out-of-Bounds Traps",
        category="DATA",
        category_slug="data",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift arrayslice index",
            "swift collection startindex indices",
            "swift dropfirst slice subscript",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-DATA-0004",
        title="Storing Long-Lived `Substring` Slices That Pin Entire Backing `String` Buffers in Memory",
        category="DATA",
        category_slug="data",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift substring memory buffer",
            "swift string split substring",
            "swift substring copy string",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-STORAGE-0001",
        title="Non-Atomic `Data.write(to:)` Leaving Truncated Files on Process Crash or Power Loss",
        category="STORAGE",
        category_slug="storage",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift data write atomic",
            "swift file persistence write options",
            "swift atomic file save",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-WIRE-0001",
        title="Synthesized `Codable` Silent Decoding Drift From Optional Defaults, Enum Raw Values, and Key Strategies",
        category="WIRE",
        category_slug="wire",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift codable jsondecoder",
            "swift codable keydecodingstrategy",
            "swift codable enum default value",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-WIRE-0002",
        title="Missing Explicit `CodingKeys` or Custom `init(from:)` Breaking Forward Schema Evolution",
        category="WIRE",
        category_slug="wire",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "swift codingkeys enum",
            "swift codable custom init from decoder",
            "swift codable schema evolution",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-TYPE-0001",
        title="Force-Unwrapping (`!`), `try!`, and Implicitly Unwrapped Optionals Trapping on External Data",
        category="TYPE",
        category_slug="type",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift optional guard let",
            "swift optional binding unwrap",
            "swift implicitly unwrapped optional",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-TYPE-0002",
        title="Protocol Extension Method Shadowing Dispatching Statically Instead of Through Protocol Witnesses",
        category="TYPE",
        category_slug="type",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift protocol extension default method",
            "swift protocol witness dispatch",
            "swift protocol extension override",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-TYPE-0003",
        title="Existential `any Protocol` Boxing Overhead and Lost Static Type Identity Versus Opaque `some Protocol`",
        category="TYPE",
        category_slug="type",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "swift some vs any protocol",
            "swift opaque return type",
            "swift existential protocol parameter",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-TYPE-0004",
        title="Double-Optional `T??` Confusion and `Dictionary` `nil` Assignment Removing Keys Instead of Storing `nil`",
        category="TYPE",
        category_slug="type",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift dictionary optional value nil",
            "swift double optional updatevalue",
            "swift optional value dictionary subscript",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-SYNTAX-0001",
        title="`defer` Executing in LIFO Order at Enclosing Block Exit Rather Than Function Return",
        category="SYNTAX",
        category_slug="syntax",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift defer loop scope",
            "swift defer lifo order",
            "swift defer cleanup block",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-API-0001",
        title="Silent `nil` Flattening With `try?` Masking Recoverable Errors",
        category="API",
        category_slug="api",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift try optional handling",
            "swift do catch throwing function",
            "swift typed throws propagation",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-ERR-0001",
        title="Calling `fatalError()` or `preconditionFailure()` on Recoverable External Input or I/O Failures",
        category="ERR",
        category_slug="err",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift precondition invariant",
            "swift throwing function result type",
            "swift recoverable runtime handling",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-MATH-0001",
        title="Overflow Operators (`&+`, `&-`, `&*`) and `Int(truncatingIfNeeded:)` Silently Wrapping Values",
        category="MATH",
        category_slug="math",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift overflow operator",
            "swift int truncatingifneeded",
            "swift int exact initializer",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-MATH-0002",
        title="Binary `Double` Precision Drift and `NaN` Comparison Hazards in Financial and Sorting Logic",
        category="MATH",
        category_slug="math",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift decimal vs double",
            "swift floating point nan sort",
            "swift monetary calculation decimal",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-I18N-0001",
        title="Confusing `String.count` Grapheme Clusters With UTF-8 Byte Length or UTF-16 `NSRange` Offsets",
        category="I18N",
        category_slug="i18n",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift string count utf8",
            "swift nsrange string index",
            "swift grapheme cluster length",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-REGEX-0001",
        title="Recompiling Dynamic `Regex` Objects Inside Hot Loops and Backtracking Risk on Untrusted Text",
        category="REGEX",
        category_slug="regex",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift regex literal builder",
            "swift regex matching loop",
            "swift regex atomic group",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-TIME-0001",
        title="Measuring Elapsed Durations With Wall-Clock `Date()` Instead of `ContinuousClock` or `SuspendingClock`",
        category="TIME",
        category_slug="time",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift continuousclock measure",
            "swift elapsed time duration",
            "swift suspendingclock timeout",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-PERF-0001",
        title="Hidden Copy-on-Write Buffer Cloning and Quadratic Collection Reallocation in Hot Loops",
        category="PERF",
        category_slug="perf",
        languages=("swift",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "swift array reservecapacity",
            "swift dictionary default subscript",
            "swift copy on write performance",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-INTEROP-0001",
        title="Escaping `UnsafePointer` or `UnsafeBufferPointer` Beyond `withUnsafeBytes` Closure Scope",
        category="INTEROP",
        category_slug="interop",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift withunsafebytes pointer",
            "swift unsafebufferpointer lifetime",
            "swift c interop pointer scope",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-INTEROP-0002",
        title="Unaligned or Type-Punning `assumingMemoryBound(to:)` Violating Swift Strict Pointer Aliasing",
        category="INTEROP",
        category_slug="interop",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift assumingmemorybound",
            "swift bindmemory loadunaligned",
            "swift unsaferawpointer type punning",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-SEC-0001",
        title="Timing-Leaky `==` Secret Comparisons Instead of Constant-Time Byte Verification",
        category="SEC",
        category_slug="sec",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift constant time token compare",
            "swift hmac signature verification",
            "swift crypto digest compare",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-SWIFT-SEC-0002",
        title="Unstandardized `URL.appendingPathComponent` Allowing `..` and Symlink Path Traversal",
        category="SEC",
        category_slug="sec",
        languages=("swift",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "swift url appendingpathcomponent",
            "swift standardizedfileurl resolving",
            "swift filemanager base directory",
        ),
        expected_license="Apache-2.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
)


def _extract_h2_section(markdown: str, heading: str) -> str:
  """Extract the body of a top-level H2 section from Markdown text."""
  pattern = re.compile(
      rf"^##\s+{re.escape(heading)}\s*$([\s\S]*?)(?=^##\s+|\Z)",
      re.MULTILINE,
  )
  match = pattern.search(markdown)
  return match.group(1).strip() if match else ""


class TestSwiftPolyglotGuide(unittest.TestCase):
  """Verify swift.md Testable Script Pattern, Idiomatic Design Defaults, and Simple English (GH-462)."""

  def test_swift_guide_preserves_core_sections_and_testable_script_runner(
      self,
  ) -> None:
    """swift.md preserves Sections 1-4 and defines ## Testable Script Pattern (Runner)."""
    self.assertTrue(os.path.isfile(SWIFT_GUIDE_PATH))
    with open(SWIFT_GUIDE_PATH, "r", encoding="utf-8") as fh:
      content = fh.read()

    for heading in (
        "1. Detection Markers",
        "2. Standard Commands",
        "3. Smoke Test Template",
        "4. Test Isolation",
        "Idiomatic Directory and Module Structure",
        "Code Documentation Standards and Tree Assembly",
        "Testable Script Pattern (Runner)",
        "Idiomatic Design Defaults",
    ):
      self.assertTrue(
          _extract_h2_section(content, heading),
          f"swift.md must define ## {heading}",
      )

    commands_body = _extract_h2_section(content, "2. Standard Commands")
    self.assertIn("strict-concurrency=complete", commands_body)

    runner_body = _extract_h2_section(
        content, "Testable Script Pattern (Runner)"
    )
    self.assertIn("SCAR-ARCH-0005", runner_body)
    self.assertIn("14_design_patterns_and_architecture.md", runner_body)
    self.assertIn("protocol ScriptRunner", runner_body)
    self.assertIn("stdin", runner_body)
    self.assertIn("Out: TextOutputStream", runner_body)
    self.assertIn("Err: TextOutputStream", runner_body)
    self.assertNotIn("inout any TextOutputStream", runner_body)
    self.assertIn("defer", runner_body)
    self.assertIn("Int32", runner_body)
    self.assertNotIn("exit(", runner_body)

    runner_prose = re.sub(r"```[\s\S]*?```", "", runner_body).strip()
    self.assertTrue(runner_prose)
    runner_prose_clean = _strip_protected_and_inline_code(runner_prose)
    self.assertNotIn(";", runner_prose_clean)
    self.assertNotIn("\u2014", runner_prose_clean)
    self.assertIsNone(_CONTRACTION_RE.search(runner_prose_clean))
    for sentence in split_into_sentences(runner_prose):
      self.assertLessEqual(
          count_words_in_sentence(sentence),
          20,
          f"Runner intro sentence exceeds 20 words: {sentence}",
      )

  def test_swift_guide_has_structured_idiomatic_defaults_and_permissive_links(
      self,
  ) -> None:
    """swift.md includes topical Idiomatic Design Defaults (<= 80 bullets) and official links."""
    with open(SWIFT_GUIDE_PATH, "r", encoding="utf-8") as fh:
      content = fh.read()

    defaults_body = _extract_h2_section(content, "Idiomatic Design Defaults")
    self.assertTrue(
        defaults_body, "swift.md must define ## Idiomatic Design Defaults"
    )
    subheadings = re.findall(r"^###\s+(.+)$", defaults_body, re.MULTILINE)
    self.assertGreaterEqual(len(subheadings), 6)
    self.assertIn("Authoritative Lookup Resources", subheadings)

    resources_split = defaults_body.split(
        "### Authoritative Lookup Resources", 1
    )
    defaults_prose = resources_split[0]
    resources_prose = resources_split[1]

    bullets = [
        line.strip()[2:].strip()
        for line in defaults_prose.splitlines()
        if line.strip().startswith("- ")
    ]
    self.assertGreaterEqual(len(bullets), 45)
    self.assertLessEqual(len(bullets), 80)

    urls = re.findall(r"\((https://[^)\s]+)\)", resources_prose)
    self.assertGreaterEqual(len(urls), 10)
    for url in urls:
      self.assertTrue(
          any(
              url.startswith(prefix)
              for prefix in APPROVED_SWIFT_REFERENCE_PREFIXES
          ),
          f"Lookup link must use an approved official Swift URL: {url}",
      )

    for bullet in bullets:
      prose_only = _strip_protected_and_inline_code(bullet)
      self.assertNotIn(
          ";", prose_only, f"Forbidden semicolon in bullet: {bullet}"
      )
      self.assertNotIn(
          "\u2014", prose_only, f"Forbidden em-dash in bullet: {bullet}"
      )
      self.assertIsNone(
          _CONTRACTION_RE.search(prose_only),
          f"Forbidden contraction in bullet: {bullet}",
      )
      for sentence in split_into_sentences(bullet):
        self.assertLessEqual(
            count_words_in_sentence(sentence),
            20,
            f"Procedural bullet sentence exceeds 20 words: {sentence}",
        )


class TestSwiftScarsSchemaAndParity(unittest.TestCase):
  """Verify Swift JSON scar files, SQLite contracts, and negative falsification (GH-462)."""

  def test_swift_json_sources_exist_with_all_24_canonical_keys_and_db_parity(
      self,
  ) -> None:
    """Every Swift scar exists as a 24-key JSON file and compiles cleanly into scars_registry.db."""
    self.assertTrue(
        os.path.isdir(SWIFT_SCARS_DIR),
        f"Expected Swift scar directory at {SWIFT_SCARS_DIR}",
    )
    actual_files = sorted(
        fname
        for fname in os.listdir(SWIFT_SCARS_DIR)
        if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in SWIFT_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in SWIFT_SCAR_SPECS:
      json_path = os.path.join(SWIFT_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(set(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["swift"])
        self.assertEqual(record["license"], "Apache-2.0")
        self.assertTrue(
            any(
                str(record["reference_url"]).startswith(prefix)
                for prefix in APPROVED_SWIFT_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} reference_url must use an approved permissive Swift URL: {record['reference_url']}",
        )

    loaded, load_errors = load_scar_json_files(SCARS_ROOT_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(SWIFT_SCAR_SPECS))

    parity = check_scars_db_parity(
        BUNDLED_SCARS_DB,
        DEFAULT_SCARS_JSON_DIR,
        upstream_dir=DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    )
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_swift_scars_pass_shared_contract_harness(self) -> None:
    """Every Swift scar row in scars_registry.db passes schema, validator, probe, keyword, and SPDX checks."""
    validator = ScarCandidateValidator()
    for spec in SWIFT_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertTrue(
            any(
                str(row["reference_url"]).startswith(prefix)
                for prefix in APPROVED_SWIFT_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} DB reference_url not in approved prefixes: {row['reference_url']}",
        )

  def test_negative_falsification_rejects_malformed_swift_scar_mutations(
      self,
  ) -> None:
    """Validators reject malformed prose, probes, keywords, None circuit_breaker, and non-permissive licenses."""
    validator = ScarCandidateValidator()
    sample_ids = (
        "SCAR-LANG-SWIFT-CONC-0001",
        "SCAR-LANG-SWIFT-ASYNC-0001",
        "SCAR-LANG-SWIFT-STATE-0001",
        "SCAR-LANG-SWIFT-SEC-0001",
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

        probe_errors = validate_socratic_probe("Check cancellation.", scar_id)
        self.assertTrue(any("?" in err for err in probe_errors), probe_errors)

        kw_errors = validate_keywords([], scar_id)
        self.assertTrue(
            any("non-empty" in err.lower() for err in kw_errors), kw_errors
        )

        for disallowed_license in ("GPL-3.0-only", "CC-BY-NC-ND-4.0", "MPL-2.0"):
          lic_errors = validate_provenance_fields(
              disallowed_license,
              "Disallowed Source",
              "https://docs.swift.org/swift-book/",
              scar_id=scar_id,
              require_permissive_license=True,
          )
          self.assertTrue(
              any("permissive allowlist" in err.lower() for err in lic_errors),
              lic_errors,
          )

    empty_cb_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-SWIFT-WIRE-0002"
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

  def test_syntax_0001_states_acquisition_order_for_lifo_defer_cleanup(
      self,
  ) -> None:
    """SCAR-LANG-SWIFT-SYNTAX-0001 registers defer cleanups in acquisition order for LIFO teardown."""
    row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-SWIFT-SYNTAX-0001"
    )
    self.assertIsNotNone(row)
    assert row is not None
    reflex_lower = row["reflex"].lower()
    self.assertNotIn("reverse acquisition order", reflex_lower)
    self.assertIn("acquisition order", reflex_lower)

  def test_native_linter_hints_registers_swift(self) -> None:
    """lib/scars/automation.py registers and classifies SwiftLint and Swift 6 diagnostics for swift."""
    expected_hint = "SwiftLint rule or Swift 6 compiler diagnostic"
    self.assertEqual(_NATIVE_LINTER_HINTS["swift"], expected_hint)
    mechanisms = classify_enforcement_mechanisms(
        scar_id="SCAR-LANG-SWIFT-CONC-0001",
        category="CONC",
        languages=("swift",),
    )
    linter_opts = [opt for opt in mechanisms if opt.mechanism == "linter"]
    self.assertEqual(len(linter_opts), 1)
    self.assertEqual(linter_opts[0].target_hint, expected_hint)


class TestSwiftScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP queries, and isolated sync-scars survival (GH-462)."""

  def test_happy_path_fts_discovery_for_all_swift_scars(self) -> None:
    """Every Swift scar is discoverable by ID, happy-path FTS5 triggers, and targets."""
    for spec in SWIFT_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

  def test_mcp_workflow_query_scars_retrieves_swift_scars(self) -> None:
    """MCP workflow_query_scars returns bundled Swift scars for language='swift' queries."""
    resp = mcp_server.handle_tools_call(
        462,
        "workflow_query_scars",
        {
            "query": "swift actor await",
            "language": "swift",
            "dbPath": BUNDLED_SCARS_DB,
            "refreshLoaded": True,
            "workspaceDir": REPO_ROOT,
        },
    )
    self.assertFalse(resp["result"].get("isError"), resp)
    data = json.loads(resp["result"]["content"][0]["text"])
    self.assertIn(
        "SCAR-LANG-SWIFT-CONC-0001",
        [s["id"] for s in data["scars"]],
    )

  def test_swift_scars_survive_mocked_upstream_sync(self) -> None:
    """All 37 Swift scars survive SyncSyntheticScarsScript on an isolated TemporaryDirectory copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in SWIFT_SCAR_SPECS],
    )


if __name__ == "__main__":
  unittest.main()

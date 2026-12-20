#!/usr/bin/env python3
"""Hermetic contract tests for C# parent polyglot defaults and synthetic scars (GH-460).

Verifies skills/makeflow/references/polyglot/csharp.md Idiomatic Design Defaults,
skills/makeflow/references/polyglot/dotnet.md child dialect scaffold, permissive
official Microsoft Learn reference links, Simple English compliance, and all 32
bundled SCAR-LANG-CSHARP-* scars in skills/makeflow/data/scars/csharp/ and
skills/makeflow/data/scars_registry.db using read-only SQLite URI opens and
isolated TemporaryDirectory copies (SCAR-TEST-0008, SCAR-TEST-0045,
SCAR-LANG-PYTHON-SYS-0005).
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

from lib.scars.automation import _NATIVE_LINTER_HINTS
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
from lib.scars.db import query_scars, validate_provenance_fields
from lib.scars.metadata import extract_scar_metadata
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

SCARS_ROOT_DIR = os.path.join(REPO_ROOT, "skills", "makeflow", "data", "scars")
CSHARP_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "csharp")
CSHARP_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "csharp.md"
)
DOTNET_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "dotnet.md"
)
RETIRED_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "csharp_dotnet.md"
)

APPROVED_CSHARP_REFERENCE_PREFIXES: Tuple[str, ...] = (
    "https://learn.microsoft.com/en-us/dotnet/csharp/",
    "https://learn.microsoft.com/en-us/dotnet/standard/",
    "https://learn.microsoft.com/en-us/dotnet/api/",
    "https://learn.microsoft.com/en-us/dotnet/fundamentals/code-analysis/",
)

EXCLUDED_SOURCE_TOKENS: Tuple[str, ...] = (
    "effective c#",
    "clr via c#",
    "c# in depth",
    "cc-by-nc",
    "mpl-2.0",
    "gpl-3.0",
)

CSHARP_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-ASYNC-0001",
        title="Unobserved Exceptions in `async void` Methods Crashing the Process",
        category="ASYNC",
        category_slug="async",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp async void",
            "async event handler csharp",
            "async return type task",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-ASYNC-0002",
        title="Sync-Over-Async Blocking With `.Result` or `.Wait()` Causing Context Deadlocks and Thread-Pool Starvation",
        category="ASYNC",
        category_slug="async",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp task result",
            "csharp task wait",
            "getawaiter getresult csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-ASYNC-0003",
        title="Missing `ConfigureAwait(false)` in General-Purpose Reusable C# Libraries",
        category="ASYNC",
        category_slug="async",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "csharp configureawait false",
            "csharp reusable library async",
            "ca2007 configureawait",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-ASYNC-0004",
        title="Awaiting or Inspecting a `ValueTask<T>` Multiple Times or Before Completion",
        category="ASYNC",
        category_slug="async",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp valuetask",
            "valuetask astask csharp",
            "ivaluetasksource csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-ASYNC-0005",
        title="Unpropagated `CancellationToken` Parameters and Undisposed Linked `CancellationTokenSource` Instances",
        category="ASYNC",
        category_slug="async",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp cancellationtoken",
            "createlinkedtokensource csharp",
            "cancellationtokensource dispose",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-ASYNC-0006",
        title="Eliding `async` and `await` Inside `using` or `try` Blocks Disposing Resources Before Completion",
        category="ASYNC",
        category_slug="async",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp eliding async await",
            "return task inside using csharp",
            "stream readasync using csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-CONC-0001",
        title="Non-Atomic `ConcurrentDictionary.GetOrAdd` Value Factories Executing Multiple Times Under Contention",
        category="CONC",
        category_slug="conc",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp concurrentdictionary getoradd",
            "concurrentdictionary lazy cache",
            "getoradd factory delegate csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-CONC-0002",
        title="Locking on Weak-Identity Objects (`this`, `typeof(T)`, `string`) or Boxing Value Types in `Monitor.Enter`",
        category="CONC",
        category_slug="conc",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp lock statement",
            "private readonly object lock",
            "csharp monitor enter",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-CONC-0003",
        title="Concurrent Writes to Non-Thread-Safe `Dictionary<TKey, TValue>`, `List<T>`, or `Random` Instances",
        category="CONC",
        category_slug="conc",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp thread safe collections",
            "dictionary multithreading csharp",
            "csharp random shared",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-STATE-0001",
        title="Incomplete `IDisposable` and `IAsyncDisposable` Disposal Leaving Handles Open or Async Buffers Unflushed",
        category="STATE",
        category_slug="state",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp idisposable",
            "csharp iasyncdisposable",
            "await using csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-STATE-0002",
        title="Touching Managed Objects Inside a C# Finalizer (`~Type`) or Adding Unneeded Finalizers",
        category="STATE",
        category_slug="state",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp finalizer destructor",
            "safehandle unmanaged resource csharp",
            "gc suppressfinalize csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-STATE-0003",
        title="Long-Lived C# Event Publishers Retaining Short-Lived Subscribers in Memory",
        category="STATE",
        category_slug="state",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp event subscribe unsubscribe",
            "csharp lambda event handler",
            "static event csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-STATE-0004",
        title="Double-Returning `ArrayPool<T>` Buffers or Skipping `clearArray` on Reference and Secret Data",
        category="STATE",
        category_slug="state",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp arraypool shared",
            "arraypool rent return csharp",
            "arraypool cleararray",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-PERF-0001",
        title="Hidden Defensive Struct Copies on `readonly` Fields and `in` Parameters",
        category="PERF",
        category_slug="perf",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "csharp readonly struct",
            "csharp in parameter struct",
            "defensive copy csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-PERF-0002",
        title="Struct Boxing and Reflection Equality Overhead From Missing `IEquatable<T>` or Interface Casts",
        category="PERF",
        category_slug="perf",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "csharp struct iequatable",
            "csharp boxing unboxing",
            "struct dictionary key csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-DATA-0001",
        title="Multiple Enumeration of Deferred LINQ `IEnumerable<T>` Sequences Re-Running Work and Side Effects",
        category="DATA",
        category_slug="data",
        languages=("csharp",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp linq deferred execution",
            "csharp ienumerable multiple enumeration",
            "ireadonlylist vs ienumerable",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-DATA-0002",
        title="Mutable `struct` Value-Copy Mutations Silently Discarded Through Properties, Indexers, and Interfaces",
        category="DATA",
        category_slug="data",
        languages=("csharp",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp mutable struct",
            "choosing between class and struct csharp",
            "csharp value type copy semantics",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-DATA-0003",
        title="Reference Equality and Shallow `with` Copying on Collection Properties Inside C# `record` Types",
        category="DATA",
        category_slug="data",
        languages=("csharp",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp record equality",
            "csharp record list property",
            "csharp record with expression",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-DATA-0004",
        title="Uninitialized `default(T)` Struct Bypassing Parameterless Constructors and `required` Invariants",
        category="DATA",
        category_slug="data",
        languages=("csharp",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp struct default value",
            "csharp struct parameterless constructor",
            "default struct array csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-DATA-0005",
        title="Mutating Key Fields After Insertion Into `Dictionary<TKey, TValue>` or `HashSet<T>`",
        category="DATA",
        category_slug="data",
        languages=("csharp",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp gethashcode equals",
            "csharp dictionary key hashcode",
            "hashcode combine csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-TYPE-0001",
        title="Unsafe Reference-Type Array Covariance Throwing `ArrayTypeMismatchException` at Runtime",
        category="TYPE",
        category_slug="type",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "csharp array covariance",
            "csharp covariance contravariance",
            "ireadonlylist covariance csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-SYNTAX-0001",
        title="`for`-Loop Variable Closure Capture Sharing the Final Counter Across Deferred Lambdas and Tasks",
        category="SYNTAX",
        category_slug="syntax",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp for loop closure",
            "csharp lambda capture loop variable",
            "task run inside for loop csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-ERR-0001",
        title="`await Task.WhenAll` Surfacing Only the First Exception While Hiding Sibling Task Exceptions",
        category="ERR",
        category_slug="err",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=False,
        trigger_queries=(
            "csharp task whenall",
            "csharp aggregateexception innerexceptions",
            "whenall exception handling csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-ERR-0002",
        title="Rethrowing Captured Exceptions Across Boundaries Without `ExceptionDispatchInfo.Capture` Wiping Stack Traces",
        category="ERR",
        category_slug="err",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp exceptiondispatchinfo",
            "csharp rethrow exception stack trace",
            "preserve stack trace csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-MATH-0001",
        title="Silent Two's-Complement Integer Overflow Wrapping in Default `unchecked` C# Contexts",
        category="MATH",
        category_slug="math",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp checked unchecked",
            "csharp integer overflow",
            "long to int cast csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-MATH-0002",
        title="Binary `double` Representation Drift in Financial Math and Implicit Banker's Rounding in `Math.Round`",
        category="MATH",
        category_slug="math",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp decimal vs double",
            "csharp math round midpointrounding",
            "monetary calculation csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-I18N-0001",
        title="Culture-Dependent String Comparison, Casing, and Number Formatting Breaking Identifiers Across Locales",
        category="I18N",
        category_slug="i18n",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp stringcomparison ordinal",
            "csharp cultureinfo invariantculture",
            "csharp toupperinvariant",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-I18N-0002",
        title="Indexing UTF-16 `string` Code Units Splitting Surrogate Pairs and Grapheme Clusters",
        category="I18N",
        category_slug="i18n",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp utf16 surrogate pair",
            "csharp string enumeraterunes",
            "stringinfo text elements csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-REGEX-0001",
        title="Unbounded `Regex` Evaluation Without `matchTimeout` Enabling Catastrophic Backtracking",
        category="REGEX",
        category_slug="regex",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp regex timeout",
            "regexoptions nonbacktracking csharp",
            "csharp generatedregex",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-TIME-0001",
        title="Ambiguous `DateTime.Now`, Ignored `DateTimeKind`, and Non-Monotonic Wall-Clock Elapsed Measurements",
        category="TIME",
        category_slug="time",
        languages=("csharp",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp datetime vs datetimeoffset",
            "stopwatch gettimestamp csharp",
            "csharp timeprovider",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-SEC-0001",
        title="Predictable `System.Random` for Security Tokens and Timing-Leaky `==` Secret Comparisons",
        category="SEC",
        category_slug="sec",
        languages=("csharp",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp randomnumbergenerator",
            "csharp cryptographicoperations fixedtimeequals",
            "constant time comparison csharp",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-CSHARP-SEC-0002",
        title="`Path.Combine` Discarding Base Directory on Rooted Inputs and Permitting `..` Traversal",
        category="SEC",
        category_slug="sec",
        languages=("csharp",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "csharp path combine",
            "csharp path getfullpath",
            "path join vs path combine csharp",
        ),
        expected_license="CC-BY-4.0",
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


class TestCSharpAndDotNetPolyglotGuides(unittest.TestCase):
  """Verify csharp.md Idiomatic Design Defaults, dotnet.md scaffold, and Simple English (GH-460)."""

  def test_combined_csharp_dotnet_guide_is_retired_and_split_guides_exist(
      self,
  ) -> None:
    """csharp_dotnet.md is removed and replaced by csharp.md and dotnet.md."""
    self.assertFalse(os.path.exists(RETIRED_GUIDE_PATH))
    self.assertTrue(os.path.isfile(CSHARP_GUIDE_PATH))
    self.assertTrue(os.path.isfile(DOTNET_GUIDE_PATH))

  def test_csharp_guide_has_structured_idiomatic_defaults_and_permissive_links(
      self,
  ) -> None:
    """csharp.md includes topical Idiomatic Design Defaults (<= 80 bullets) and official links."""
    with open(CSHARP_GUIDE_PATH, "r", encoding="utf-8") as fh:
      content = fh.read()

    defaults_body = _extract_h2_section(content, "Idiomatic Design Defaults")
    self.assertTrue(
        defaults_body, "csharp.md must define ## Idiomatic Design Defaults"
    )
    subheadings = re.findall(r"^###\s+(.+)$", defaults_body, re.MULTILINE)
    self.assertGreaterEqual(len(subheadings), 6)
    self.assertIn("Authoritative Lookup Resources", subheadings)

    resources_split = defaults_body.split("### Authoritative Lookup Resources", 1)
    defaults_prose = resources_split[0]
    resources_prose = resources_split[1]

    bullets = [
        line.strip()[2:].strip()
        for line in defaults_prose.splitlines()
        if line.strip().startswith("- ")
    ]
    self.assertGreaterEqual(len(bullets), 35)
    self.assertLessEqual(len(bullets), 80)

    urls = re.findall(r"\((https://[^)\s]+)\)", resources_prose)
    self.assertGreaterEqual(len(urls), 8)
    for url in urls:
      self.assertTrue(
          any(url.startswith(prefix) for prefix in APPROVED_CSHARP_REFERENCE_PREFIXES),
          f"Lookup link must use an approved official Microsoft Learn URL: {url}",
      )

    for bullet in bullets:
      prose_only = _strip_protected_and_inline_code(bullet)
      self.assertNotIn(";", prose_only, f"Forbidden semicolon in bullet: {bullet}")
      self.assertNotIn("\u2014", prose_only, f"Forbidden em-dash in bullet: {bullet}")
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

  def test_dotnet_scaffold_inherits_csharp_guide_and_avoids_simple_english_violations(
      self,
  ) -> None:
    """dotnet.md links ./csharp.md and obeys Simple English punctuation and length rules."""
    with open(DOTNET_GUIDE_PATH, "r", encoding="utf-8") as fh:
      content = fh.read()

    self.assertIn("./csharp.md", content)
    self.assertIn("dotnet test", content)
    self.assertIn("dotnet build /warnaserror", content)
    no_code = re.sub(r"```[\s\S]*?```", "", content)
    prose_only = _strip_protected_and_inline_code(no_code)
    self.assertNotIn(";", prose_only)
    self.assertNotIn("\u2014", prose_only)
    self.assertIsNone(_CONTRACTION_RE.search(prose_only))
    for line in no_code.splitlines():
      stripped = line.strip()
      if not stripped or stripped.startswith("#") or stripped.startswith("- "):
        continue
      for sentence in split_into_sentences(stripped):
        self.assertLessEqual(
            count_words_in_sentence(sentence),
            20,
            f"dotnet.md sentence exceeds 20 words: {sentence}",
        )


class TestCSharpScarsSchemaAndParity(unittest.TestCase):
  """Verify C# JSON scar files, SQLite contracts, and negative falsification (GH-460)."""

  def test_csharp_json_sources_exist_with_all_24_canonical_keys_and_db_parity(
      self,
  ) -> None:
    """Every C# scar exists as a 24-key JSON file and compiles cleanly into scars_registry.db."""
    self.assertTrue(
        os.path.isdir(CSHARP_SCARS_DIR),
        f"Expected C# scar directory at {CSHARP_SCARS_DIR}",
    )
    actual_files = sorted(
        fname for fname in os.listdir(CSHARP_SCARS_DIR) if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in CSHARP_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in CSHARP_SCAR_SPECS:
      json_path = os.path.join(CSHARP_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(set(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["csharp"])
        self.assertEqual(record["license"], "CC-BY-4.0")
        self.assertTrue(
            any(
                str(record["reference_url"]).startswith(prefix)
                for prefix in APPROVED_CSHARP_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} reference_url must use an approved permissive C# URL: {record['reference_url']}",
        )

    loaded, load_errors = load_scar_json_files(SCARS_ROOT_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(CSHARP_SCAR_SPECS))

    parity = check_scars_db_parity(
        BUNDLED_SCARS_DB,
        DEFAULT_SCARS_JSON_DIR,
        upstream_dir=DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    )
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_csharp_scars_pass_shared_contract_harness(self) -> None:
    """Every C# scar row in scars_registry.db passes schema, validator, probe, keyword, and SPDX checks."""
    validator = ScarCandidateValidator()
    for spec in CSHARP_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertTrue(
            any(
                str(row["reference_url"]).startswith(prefix)
                for prefix in APPROVED_CSHARP_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} DB reference_url not in approved prefixes: {row['reference_url']}",
        )

  def test_negative_falsification_rejects_malformed_csharp_scar_mutations(
      self,
  ) -> None:
    """Validators reject malformed prose, probes, keywords, None circuit_breaker, and non-permissive licenses."""
    validator = ScarCandidateValidator()
    sample_ids = (
        "SCAR-LANG-CSHARP-ASYNC-0001",
        "SCAR-LANG-CSHARP-CONC-0001",
        "SCAR-LANG-CSHARP-DATA-0001",
        "SCAR-LANG-CSHARP-SEC-0001",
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

        probe_errors = validate_socratic_probe("Verify cancellation.", scar_id)
        self.assertTrue(any("?" in err for err in probe_errors), probe_errors)

        kw_errors = validate_keywords([], scar_id)
        self.assertTrue(
            any("non-empty" in err.lower() for err in kw_errors), kw_errors
        )

        for disallowed_license in ("GPL-3.0-only", "CC-BY-NC-ND-4.0", "MPL-2.0"):
          lic_errors = validate_provenance_fields(
              disallowed_license,
              "Disallowed Source",
              "https://learn.microsoft.com/en-us/dotnet/csharp/",
              scar_id=scar_id,
              require_permissive_license=True,
          )
          self.assertTrue(
              any("permissive allowlist" in err.lower() for err in lic_errors),
              lic_errors,
          )

    empty_cb_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-CSHARP-ASYNC-0003"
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

  def test_conc_0002_distinguishes_lock_weak_identity_from_monitor_enter_boxing(
      self,
  ) -> None:
    """SCAR-LANG-CSHARP-CONC-0002 attributes value-type boxing to Monitor.Enter, not lock (CS0185)."""
    row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-CSHARP-CONC-0002"
    )
    self.assertIsNotNone(row)
    assert row is not None
    self.assertIn("Monitor.Enter", row["title"])
    self.assertIn("Monitor.Enter", row["wound"])
    self.assertNotIn("Value Types in `lock` Statements", row["title"])

  def test_metadata_detects_csharp_and_dotnet_tokens_without_universal_false_positives(
      self,
  ) -> None:
    """extract_scar_metadata detects C# and .NET tokens separately with zero universal false positives."""
    csharp_samples = (
        ("C# token", "Writing C# async methods with Task"),
        ("csharp token", "Use csharp readonly struct values"),
        ("fenced csharp", "Example:\n```csharp\nvar x = 1;\n```"),
        ("fenced cs", "Example:\n```cs\nvar x = 1;\n```"),
        ("canonical scar id", "Follow SCAR-LANG-CSHARP-ASYNC-0001 rules"),
    )
    for label, text in csharp_samples:
      with self.subTest(csharp_sample=label):
        meta = extract_scar_metadata({
            "id": "SCAR-ARCH-0999",
            "title": label,
            "applies_when": text,
            "wound": text,
            "trap": "Trap prose.",
            "reflex": "Reflex prose.",
            "languages": None,
        })
        self.assertIn("csharp", meta["languages"])
        self.assertNotIn("dotnet", meta["languages"])

    dotnet_samples = (
        ("dotnet cli", "Run dotnet build in CI"),
        ("dot-net token", "Deploying a .NET web service"),
        ("aspnet token", "Configure ASP.NET middleware"),
        ("IHttpClientFactory", "Register IHttpClientFactory in DI"),
        ("DbContext", "Avoid sharing a DbContext across concurrent requests"),
        ("WebApplicationBuilder", "Configure services on WebApplicationBuilder"),
        ("BackgroundService", "Handle exceptions in BackgroundService"),
        ("IHostedService", "Stop IHostedService gracefully"),
        ("appsettings.json", "Keep secrets out of appsettings.json"),
        ("canonical scar id", "Follow SCAR-LANG-DOTNET-NET-0001 rules"),
    )
    for label, text in dotnet_samples:
      with self.subTest(dotnet_sample=label):
        meta = extract_scar_metadata({
            "id": "SCAR-ARCH-0998",
            "title": label,
            "applies_when": text,
            "wound": text,
            "trap": "Trap prose.",
            "reflex": "Reflex prose.",
            "languages": None,
        })
        self.assertIn("dotnet", meta["languages"])
        self.assertNotIn("csharp", meta["languages"])

    negative_samples = (
        ("domain name", "Fetch JSON from https://api.example.net/v1/items"),
        (
            "universal orm migration",
            "Audit ORM migrations from Alembic, Prisma, Django, or EF Core and Entity Framework.",
        ),
    )
    for label, text in negative_samples:
      with self.subTest(negative_sample=label):
        meta = extract_scar_metadata({
            "id": "SCAR-SCHEMA-0999",
            "title": label,
            "applies_when": text,
            "wound": text,
            "trap": "Trap prose.",
            "reflex": "Reflex prose.",
            "languages": None,
        })
        self.assertNotIn("csharp", meta["languages"])
        self.assertNotIn("dotnet", meta["languages"])

    for row in fetch_all_scar_rows_readonly(BUNDLED_SCARS_DB):
      stored_langs = json.loads(row["languages"] or "[]")
      if "universal" not in stored_langs:
        continue
      probe_row = dict(row)
      probe_row["languages"] = None
      meta = extract_scar_metadata(probe_row)
      self.assertNotIn(
          "csharp",
          meta["languages"],
          f"Universal scar {row['id']} false-matched csharp",
      )
      self.assertNotIn(
          "dotnet",
          meta["languages"],
          f"Universal scar {row['id']} false-matched dotnet",
      )

  def test_native_linter_hints_registers_csharp_and_dotnet(self) -> None:
    """lib/scars/automation.py registers Roslyn analyzer hints for both csharp and dotnet."""
    self.assertEqual(_NATIVE_LINTER_HINTS["csharp"], "Roslyn analyzer rule")
    self.assertEqual(_NATIVE_LINTER_HINTS["dotnet"], "Roslyn analyzer rule")


class TestCSharpScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, dotnet->csharp inheritance, MCP queries, and sync survival (GH-460)."""

  def test_happy_path_fts_discovery_for_all_csharp_scars(self) -> None:
    """Every C# scar is discoverable by ID, happy-path FTS5 triggers, targets, and dotnet inheritance."""
    for spec in CSHARP_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)
        dotnet_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=spec.trigger_queries[0],
            language="dotnet",
            exclude_categories=["WORKFLOW"],
            limit=10,
        )
        self.assertIn(
            spec.scar_id,
            [r["id"] for r in dotnet_hits],
            f"{spec.scar_id} must inherit into language='dotnet' for query '{spec.trigger_queries[0]}'",
        )

  def test_mcp_workflow_query_scars_retrieves_csharp_scars_for_csharp_and_dotnet(
      self,
  ) -> None:
    """MCP workflow_query_scars returns bundled C# scars for both csharp and dotnet queries."""
    for lang in ("csharp", "dotnet", ".net"):
      with self.subTest(language=lang):
        resp = mcp_server.handle_tools_call(
            460,
            "workflow_query_scars",
            {
                "query": "csharp async void",
                "language": lang,
                "dbPath": BUNDLED_SCARS_DB,
                "refreshLoaded": True,
                "workspaceDir": REPO_ROOT,
            },
        )
        self.assertFalse(resp["result"].get("isError"), resp)
        data = json.loads(resp["result"]["content"][0]["text"])
        self.assertIn(
            "SCAR-LANG-CSHARP-ASYNC-0001",
            [s["id"] for s in data["scars"]],
        )

  def test_csharp_scars_survive_mocked_upstream_sync(self) -> None:
    """All 32 C# scars survive SyncSyntheticScarsScript on an isolated TemporaryDirectory copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in CSHARP_SCAR_SPECS],
    )


if __name__ == "__main__":
  unittest.main()

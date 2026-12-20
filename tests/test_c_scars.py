#!/usr/bin/env python3
"""Hermetic contract tests for C polyglot defaults and synthetic scars (GH-455).

Verifies skills/makeflow/references/polyglot/c.md Idiomatic Design Defaults,
permissive SEI CERT C and LLVM/Clang reference links, exclusion of
non-permissive sources, and Simple English compliance, plus all 38 bundled
SCAR-LANG-C-* scars in skills/makeflow/data/scars/c/ and
skills/makeflow/data/scars_registry.db using read-only SQLite URI opens and
isolated TemporaryDirectory copies (SCAR-TEST-0008, SCAR-TEST-0045,
SCAR-LANG-PYTHON-SYS-0005, SCAR-TEST-0050).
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
C_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "c")
C_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "c.md"
)

APPROVED_C_REFERENCE_PREFIXES: Tuple[str, ...] = (
    "https://wiki.sei.cmu.edu/confluence/display/c/",
    "https://cmu-sei.github.io/secure-coding-standards/",
    "https://github.com/cmu-sei/secure-coding-standards",
    "https://clang.llvm.org/extra/clang-tidy/",
    "https://clang.llvm.org/docs/",
)

EXCLUDED_SOURCE_TOKENS: Tuple[str, ...] = (
    "modern c",
    "gustedt",
    "cc-by-nc",
    "effective c",
    "expert c programming",
    "all rights reserved",
)

PLAN_TARGETS: Tuple[int, ...] = (15, 20, 30, 40)
EXEC_TARGETS: Tuple[int, ...] = (20, 30, 40)


def _c_spec(
    scar_id: str,
    category: str,
    mf_targets: Tuple[int, ...],
    expected_license: str,
    trigger_queries: Tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled C scar.

  Args:
    scar_id: Canonical SCAR-LANG-C-* identifier.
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
      languages=("c",),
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


C_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    _c_spec(
        "SCAR-LANG-C-MATH-0001",
        "MATH",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c signed integer addition", "stdckdint ckd_add ckd_mul"),
    ),
    _c_spec(
        "SCAR-LANG-C-MATH-0002",
        "MATH",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c bit shift mask", "uint64_c bitmask shift"),
    ),
    _c_spec(
        "SCAR-LANG-C-MATH-0003",
        "MATH",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("ssize_t to size_t conversion", "signed unsigned bounds check c"),
    ),
    _c_spec(
        "SCAR-LANG-C-MATH-0004",
        "MATH",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c signed integer division", "abs llabs signed integer"),
    ),
    _c_spec(
        "SCAR-LANG-C-MATH-0005",
        "MATH",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("malloc count sizeof allocation", "calloc array allocation c"),
    ),
    _c_spec(
        "SCAR-LANG-C-MATH-0006",
        "MATH",
        EXEC_TARGETS,
        "Apache-2.0",
        ("size_t width height stride", "file offset multiplication off_t"),
    ),
    _c_spec(
        "SCAR-LANG-C-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c type punning float uint32", "c strict aliasing memcpy"),
    ),
    _c_spec(
        "SCAR-LANG-C-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c bounded string copy", "strncpy fixed buffer"),
    ),
    _c_spec(
        "SCAR-LANG-C-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("snprintf append buffer loop", "vsnprintf remaining buffer size"),
    ),
    _c_spec(
        "SCAR-LANG-C-SEC-0004",
        "SEC",
        PLAN_TARGETS,
        "Apache-2.0",
        ("c dynamic array resize", "realloc grow buffer"),
    ),
    _c_spec(
        "SCAR-LANG-C-SEC-0005",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c goto cleanup pattern", "multiple allocation cleanup c"),
    ),
    _c_spec(
        "SCAR-LANG-C-SEC-0006",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c compound literal lifetime", "c storage duration scope"),
    ),
    _c_spec(
        "SCAR-LANG-C-SEC-0007",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c zero secret memory", "explicit_bzero memset_explicit"),
    ),
    _c_spec(
        "SCAR-LANG-C-SEC-0008",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c variable length array", "alloca stack allocation c"),
    ),
    _c_spec(
        "SCAR-LANG-C-SEC-0009",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c printf logging wrapper", "syslog message formatting c"),
    ),
    _c_spec(
        "SCAR-LANG-C-SEC-0010",
        "SEC",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c pointer arithmetic bounds", "ptrdiff_t array span"),
    ),
    _c_spec(
        "SCAR-LANG-C-API-0001",
        "API",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c isspace isdigit tolower", "ctype character classification c"),
    ),
    _c_spec(
        "SCAR-LANG-C-API-0002",
        "API",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c struct equality compare", "c struct alignment padding"),
    ),
    _c_spec(
        "SCAR-LANG-C-API-0003",
        "API",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c parse integer from string", "strtol strtoll strtoull c"),
    ),
    _c_spec(
        "SCAR-LANG-C-API-0004",
        "API",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c memcpy empty slice", "memmove shift array elements"),
    ),
    _c_spec(
        "SCAR-LANG-C-API-0005",
        "API",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c sizeof array parameter", "malloc sizeof pointer c"),
    ),
    _c_spec(
        "SCAR-LANG-C-API-0006",
        "API",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c tokenize string strtok", "format timestamp localtime gmtime"),
    ),
    _c_spec(
        "SCAR-LANG-C-API-0007",
        "API",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c fopen r+ read write", "stdio fread fwrite update stream"),
    ),
    _c_spec(
        "SCAR-LANG-C-SYNTAX-0001",
        "SYNTAX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c preprocessor macro min max", "multi statement macro do while"),
    ),
    _c_spec(
        "SCAR-LANG-C-SYNTAX-0002",
        "SYNTAX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c function argument evaluation order", "c increment expression sequence point"),
    ),
    _c_spec(
        "SCAR-LANG-C-SYNTAX-0003",
        "SYNTAX",
        EXEC_TARGETS,
        "Apache-2.0",
        ("c assert macro release build", "assert function return value c"),
    ),
    _c_spec(
        "SCAR-LANG-C-SYNTAX-0004",
        "SYNTAX",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c string literal char pointer", "c const cast mutable string"),
    ),
    _c_spec(
        "SCAR-LANG-C-SYS-0001",
        "SYS",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c sigaction signal handler", "sig_atomic_t shutdown flag c"),
    ),
    _c_spec(
        "SCAR-LANG-C-SYS-0002",
        "SYS",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c fgetc getchar loop", "getopt return value loop c"),
    ),
    _c_spec(
        "SCAR-LANG-C-SYS-0003",
        "SYS",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c check errno after syscall", "save errno before close c"),
    ),
    _c_spec(
        "SCAR-LANG-C-SYS-0004",
        "SYS",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("o_cloexec sock_cloexec pipe2", "handle eintr partial write c"),
    ),
    _c_spec(
        "SCAR-LANG-C-SYS-0005",
        "SYS",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("posix stat before open c", "o_creat o_excl o_nofollow"),
    ),
    _c_spec(
        "SCAR-LANG-C-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c volatile thread flag", "c11 stdatomic memory order"),
    ),
    _c_spec(
        "SCAR-LANG-C-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("pthread_cond_wait producer consumer", "c11 cnd_wait mutex loop"),
    ),
    _c_spec(
        "SCAR-LANG-C-CONC-0003",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c struct bit field flags", "zero width bitfield separator"),
    ),
    _c_spec(
        "SCAR-LANG-C-INTEROP-0001",
        "INTEROP",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c packed struct pointer", "pragma pack wire header c"),
    ),
    _c_spec(
        "SCAR-LANG-C-INTEROP-0002",
        "INTEROP",
        PLAN_TARGETS,
        "CC-BY-4.0",
        ("c flexible array member", "offsetof flexible array malloc"),
    ),
    _c_spec(
        "SCAR-LANG-C-BUILD-0001",
        "BUILD",
        EXEC_TARGETS,
        "CC-BY-4.0",
        ("c header include guard naming", "c portable header guard"),
    ),
)

EXPECTED_POSIX_FRAMEWORK_SCARS = [
    "SCAR-LANG-C-CONC-0001",
    "SCAR-LANG-C-CONC-0002",
    "SCAR-LANG-C-SYS-0001",
    "SCAR-LANG-C-SYS-0003",
    "SCAR-LANG-C-SYS-0004",
    "SCAR-LANG-C-SYS-0005",
]

EXPECTED_DIAGNOSTIC_CODE_SCARS = {
    "ERANGE": ["SCAR-LANG-C-API-0003"],
    "SIGFPE": ["SCAR-LANG-C-MATH-0004"],
    "SIGBUS": ["SCAR-LANG-C-INTEROP-0001"],
    "SIGSEGV": ["SCAR-LANG-C-SYNTAX-0004"],
    "SIGTERM": ["SCAR-LANG-C-SYS-0001"],
    "SIGINT": ["SCAR-LANG-C-SYS-0001"],
    "EINTR": ["SCAR-LANG-C-SYS-0004"],
}


class TestCScarsSchemaAndParity(unittest.TestCase):
  """Verify C JSON scar files, SQLite contracts, and negative falsification (GH-455)."""

  def test_c_json_sources_exist_with_all_24_canonical_keys_and_db_parity(
      self,
  ) -> None:
    """Every C scar exists as a 24-key JSON file and compiles cleanly into scars_registry.db."""
    self.assertTrue(
        os.path.isdir(C_SCARS_DIR),
        f"Expected C scar directory at {C_SCARS_DIR}",
    )
    actual_files = sorted(
        fname for fname in os.listdir(C_SCARS_DIR) if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in C_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in C_SCAR_SPECS:
      json_path = os.path.join(C_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(set(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["c"])
        self.assertEqual(record["license"], spec.expected_license)
        self.assertTrue(
            any(
                str(record["reference_url"]).startswith(prefix)
                for prefix in APPROVED_C_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} reference_url must use an approved permissive C URL: {record['reference_url']}",
        )

    loaded, load_errors = load_scar_json_files(SCARS_ROOT_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(C_SCAR_SPECS))

    parity = check_scars_db_parity(
        BUNDLED_SCARS_DB,
        DEFAULT_SCARS_JSON_DIR,
        upstream_dir=DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    )
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_c_scars_pass_shared_contract_harness(self) -> None:
    """Every C scar row in scars_registry.db passes schema, validator, probe, keyword, and SPDX checks."""
    validator = ScarCandidateValidator()
    for spec in C_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertTrue(
            any(
                str(row["reference_url"]).startswith(prefix)
                for prefix in APPROVED_C_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} DB reference_url not in approved prefixes: {row['reference_url']}",
        )

  def test_negative_falsification_rejects_malformed_c_scar_mutations(
      self,
  ) -> None:
    """Validators reject malformed prose, probes, keywords, empty or None circuit_breaker, and non-permissive licenses."""
    validator = ScarCandidateValidator()
    sample_ids = (
        "SCAR-LANG-C-MATH-0001",
        "SCAR-LANG-C-SEC-0001",
        "SCAR-LANG-C-API-0001",
        "SCAR-LANG-C-SYS-0001",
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
        self.assertTrue(any("?" in err for err in probe_errors), probe_errors)

        kw_errors = validate_keywords([], scar_id)
        self.assertTrue(
            any("non-empty" in err.lower() for err in kw_errors), kw_errors
        )

        mutated_empty_cb = dict(row)
        mutated_empty_cb["circuit_breaker"] = ""
        cb_errors = validator.validate(mutated_empty_cb)
        self.assertTrue(
            any("circuit_breaker" in err.lower() for err in cb_errors),
            cb_errors,
        )

        mutated_none_cb = dict(row)
        mutated_none_cb["circuit_breaker"] = None
        none_cb_errors = validator.validate(mutated_none_cb)
        self.assertTrue(
            any("circuit_breaker" in err.lower() for err in none_cb_errors),
            none_cb_errors,
        )

        for disallowed_license in ("GPL-3.0-only", "CC-BY-NC-ND-4.0", "MPL-2.0"):
          lic_errors = validate_provenance_fields(
              disallowed_license,
              "Disallowed Source",
              "https://wiki.sei.cmu.edu/confluence/display/c/",
              scar_id=scar_id,
              require_permissive_license=True,
          )
          self.assertTrue(
              any("permissive allowlist" in err.lower() for err in lic_errors),
              lic_errors,
          )

  def test_remediated_round1_blockers_and_nbo_precision_contracts(
      self,
  ) -> None:
    """Round 1 BLOCKER-2 and NBO-1/2/3/5 scar wording and provenance contracts hold in SQLite."""
    api3 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-C-API-0003")
    self.assertIsNotNone(api3)
    assert api3 is not None
    self.assertIn("halt to replace `atoi`", api3["socratic_probe"])
    self.assertNotIn("halt replacing", api3["socratic_probe"])

    math5 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-C-MATH-0005")
    self.assertIsNotNone(math5)
    assert math5 is not None
    self.assertIn("Verify `offset <= cap`", math5["reflex"])
    self.assertNotIn("Assert `offset <= cap`", math5["reflex"])

    math1 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-C-MATH-0001")
    self.assertIsNotNone(math1)
    assert math1 is not None
    self.assertIn("b > 0 && a > INT_MAX - b", math1["reflex"])
    self.assertIn("b < 0 && a < INT_MIN - b", math1["reflex"])

    api7 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-C-API-0007")
    self.assertIsNotNone(api7)
    assert api7 is not None
    self.assertIn("`fseek` before writing", api7["socratic_probe"])
    self.assertIn("`fflush` or `fseek` before reading", api7["socratic_probe"])

    sec10 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-C-SEC-0010")
    self.assertIsNotNone(sec10)
    assert sec10 is not None
    self.assertIn("/ARR30-C.", sec10["reference_url"])


class TestCScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP workflow_query_scars, cpp inheritance, and sync survival (GH-455)."""

  def test_query_scars_and_mcp_discover_all_c_scars_and_cpp_inherits_c_scars(
      self,
  ) -> None:
    """Every C scar is recalled via query_scars and MCP using happy-path queries and inherited by cpp."""
    all_c = query_scars(
        BUNDLED_SCARS_DB,
        language="c",
        exclude_categories=["WORKFLOW"],
        limit=100,
    )
    all_c_ids = {row["id"] for row in all_c}
    expected_ids = {spec.scar_id for spec in C_SCAR_SPECS}
    self.assertEqual(all_c_ids, expected_ids)

    all_cpp = query_scars(
        BUNDLED_SCARS_DB,
        language="cpp",
        exclude_categories=["WORKFLOW"],
        limit=200,
    )
    all_cpp_ids = {row["id"] for row in all_cpp}
    self.assertTrue(
        expected_ids.issubset(all_cpp_ids),
        f"cpp queries must inherit all C scars; missing: {sorted(expected_ids - all_cpp_ids)}",
    )

    for spec in C_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, check="fts_discovery"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, check="mcp_discovery"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "c",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    cpp_mcp_resp = mcp_server.handle_tools_call(
        2,
        "workflow_query_scars",
        {
            "dbPath": BUNDLED_SCARS_DB,
            "query": "c strict aliasing memcpy",
            "language": "cpp",
            "excludeCategories": ["WORKFLOW"],
            "limit": 10,
            "refreshLoaded": True,
        },
    )
    cpp_result = cpp_mcp_resp["result"]
    self.assertFalse(cpp_result.get("isError"), cpp_result)
    cpp_payload = json.loads(cpp_result["content"][0]["text"])
    self.assertIn(
        "SCAR-LANG-C-SEC-0001", [s["id"] for s in cpp_payload["scars"]]
    )

    posix_hits = query_scars(
        BUNDLED_SCARS_DB,
        language="c",
        framework="posix",
        limit=25,
    )
    self.assertEqual(
        sorted(row["id"] for row in posix_hits),
        EXPECTED_POSIX_FRAMEWORK_SCARS,
    )

    for diag_code, expected_diag_ids in EXPECTED_DIAGNOSTIC_CODE_SCARS.items():
      with self.subTest(diagnostic_code=diag_code):
        diag_hits = query_scars(
            BUNDLED_SCARS_DB,
            language="c",
            diagnostic_code=diag_code,
            limit=10,
        )
        self.assertEqual(
            sorted(row["id"] for row in diag_hits),
            expected_diag_ids,
        )

    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="c",
        limit=10,
    )
    self.assertEqual(unrelated, [])

  def test_upstream_sync_preserves_all_c_scars(self) -> None:
    """SyncSyntheticScarsScript preserves all 38 C scars on an isolated TemporaryDirectory copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in C_SCAR_SPECS),
        etag='"mock-c-scars-etag"',
    )


class TestCPolyglotGuideDefaults(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/c.md defaults and links (GH-455)."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/c.md as UTF-8 text."""
    with open(C_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def _extract_idiomatic_defaults(self, text: str) -> str:
    """Extract the H2 body of Idiomatic Design Defaults from c.md."""
    self.assertIn("## Idiomatic Design Defaults", text)
    _, body = text.split("## Idiomatic Design Defaults", 1)
    next_h2 = re.search(r"(?m)^##\s+", body)
    if next_h2:
      body = body[: next_h2.start()]
    return body

  def test_c_guide_preserves_existing_sections_and_meets_bullet_budget(
      self,
  ) -> None:
    """c.md preserves prior sections and defines <= 80 Idiomatic Design Defaults bullets."""
    text = self._read_guide()
    for existing_h2 in (
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Isolation and Memory Safety",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Idiomatic Design Defaults",
    ):
      with self.subTest(section=existing_h2):
        self.assertIn(existing_h2, text)

    defaults_body = self._extract_idiomatic_defaults(text)
    subheadings = re.findall(r"(?m)^###\s+.+$", defaults_body)
    self.assertGreaterEqual(len(subheadings), 7, subheadings)
    self.assertIn("### Authoritative Lookup Resources", subheadings)

    all_bullets = re.findall(r"(?m)^-\s+.+$", defaults_body)
    self.assertGreaterEqual(len(all_bullets), 50)
    self.assertLessEqual(
        len(all_bullets),
        80,
        f"Idiomatic Design Defaults exceeds 80-bullet budget ({len(all_bullets)} bullets)",
    )

  def test_c_guide_covers_idioms_permissive_links_and_excludes_non_permissive_sources(
      self,
  ) -> None:
    """c.md includes required C idioms and permissive links while omitting excluded sources."""
    text = self._read_guide()
    defaults_body = self._extract_idiomatic_defaults(text)

    for required_token in (
        "goto cleanup;",
        "(ptr, len)",
        "-Wall -Wextra",
        "-fsanitize=address,undefined",
        "clang-tidy",
        "cppcheck",
        "memcpy",
        "memmove",
        "snprintf",
        "realloc",
        "calloc",
        "sizeof(*ptr)",
        "strtol",
        "(unsigned char)",
        "sig_atomic_t",
        "O_CLOEXEC",
        "EINTR",
        "stdatomic.h",
        "pthread_cond_wait",
        "memset_explicit",
        "static inline",
        "do { ... } while (0)",
        "const char *",
        "-Werror=vla",
        "https://cmu-sei.github.io/secure-coding-standards/",
        "https://github.com/cmu-sei/secure-coding-standards",
        "https://wiki.sei.cmu.edu/confluence/display/c/SEI+CERT+C+Coding+Standard",
        "https://clang.llvm.org/extra/clang-tidy/checks/list.html",
        "https://clang.llvm.org/docs/AddressSanitizer.html",
        "https://clang.llvm.org/docs/UndefinedBehaviorSanitizer.html",
        "https://clang.llvm.org/docs/ThreadSanitizer.html",
    ):
      with self.subTest(required_token=required_token):
        self.assertIn(required_token, defaults_body)

    lowered = text.lower()
    for excluded_token in EXCLUDED_SOURCE_TOKENS:
      with self.subTest(excluded_token=excluded_token):
        self.assertNotIn(
            excluded_token,
            lowered,
            f"c.md must not reference excluded non-permissive source '{excluded_token}'",
        )

    self.assertIn("### Authoritative Lookup Resources", defaults_body)
    self.assertIn(
        "Call `fseek`, `fsetpos`, or `rewind` before switching an update stream from read to write.",
        defaults_body,
    )
    self.assertNotIn(
        "Call `fseek` or `fflush` before switching between reads and writes",
        defaults_body,
    )
    self.assertIn("Verify `offset <= cap`", defaults_body)
    self.assertNotIn("Assert `offset <= cap`", defaults_body)
    _, lookup_section = defaults_body.split(
        "### Authoritative Lookup Resources", 1
    )
    lookup_urls = re.findall(r"\[[^\]]+\]\((https?://[^)\s]+)\)", lookup_section)
    self.assertGreaterEqual(len(lookup_urls), 9)
    for url in lookup_urls:
      with self.subTest(lookup_url=url):
        self.assertTrue(
            any(url.startswith(prefix) for prefix in APPROVED_C_REFERENCE_PREFIXES),
            f"c.md lookup link '{url}' must match APPROVED_C_REFERENCE_PREFIXES",
        )

  def test_c_guide_idiomatic_defaults_obey_simple_english_rules(self) -> None:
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
          "id": f"C-GUIDE-L{lineno}",
          "wound": "Baseline descriptive sentence.",
          "trap": "Baseline trap sentence.",
          "circuit_breaker": "",
          "reflex": prose_line,
      }
      errors = validator.validate(candidate, enforce_raw_parity=False)
      self.assertEqual(
          errors,
          [],
          f"c.md Idiomatic Design Defaults line {lineno} failed Simple English validation: {errors}",
      )
    self.assertGreaterEqual(checked_bullets, 45)


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic contract tests for Go synthetic scars and idiomatic defaults (GH-452).

Verifies skills/makeflow/references/polyglot/go.md Idiomatic Design Defaults
and curated permissive lookup links, all 38 Go per-scar JSON files under
skills/makeflow/data/scars/go/, bundled SQLite registry compilation parity,
Simple English, probe, keyword, and SPDX provenance contracts, specific-error
negative falsification, happy-path FTS5 and MCP workflow_query_scars recall,
and isolated upstream sync survival (SCAR-TEST-0008, SCAR-TEST-0045,
SCAR-LANG-PYTHON-SYS-0005, SCAR-TEST-0050).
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
GO_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "go")
GO_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "go.md"
)

EXPECTED_IDIOMATIC_SUBHEADINGS = (
    "### Interfaces, Types, and Zero Values",
    "### Error Handling and Control Flow",
    "### Concurrency, Context, and Synchronization",
    "### Slices, Maps, Strings, and Memory Hygiene",
    "### Networking, HTTP, and Serialization",
    "### Databases, Files, and OS Processes",
    "### Security, Cryptography, and Templates",
    "### Package Design, Modularity, and Dependency Injection",
    "### Testing, Benchmarking, and Static Analysis",
    "### Authoritative Lookup Resources",
)

EXPECTED_LOOKUP_URLS = (
    "https://go.dev/doc/effective_go",
    "https://go.dev/ref/spec",
    "https://go.dev/ref/mem",
    "https://go.dev/doc/faq",
    "https://go.dev/wiki/CodeReviewComments",
    "https://go.dev/wiki/CommonMistakes",
    "https://pkg.go.dev/std",
    "https://github.com/uber-go/guide/blob/master/style.md",
    "https://google.github.io/styleguide/go/guide",
    "https://staticcheck.dev/docs/checks/",
)

APPROVED_REFERENCE_URL_PREFIXES = (
    "https://go.dev/",
    "https://pkg.go.dev/",
    "https://github.com/uber-go/guide/",
    "https://google.github.io/styleguide/go/",
    "https://staticcheck.dev/docs/checks/",
)

APPROVED_GO_LICENSES = frozenset(
    ("BSD-3-Clause", "Apache-2.0", "CC-BY-3.0", "MIT")
)

FORBIDDEN_NON_PERMISSIVE_TOKENS = (
    "100 go mistakes",
    "100go.co",
    "teiva harsanyi",
    "manning.com",
)

PLAN_TARGETS = (15, 20, 30, 40)
EXEC_TARGETS = (20, 30, 40)


def _go_spec(
    scar_id: str,
    category: str,
    mf_targets: Tuple[int, ...],
    expected_license: str,
    trigger_queries: Tuple[str, ...],
    has_circuit_breaker: bool = True,
) -> ScarContractSpec:
  """Construct an immutable ScarContractSpec for one bundled Go scar.

  Args:
    scar_id: Canonical Go scar identifier.
    category: Canonical uppercase domain category code.
    mf_targets: Expected Makeflow integer target tuple.
    expected_license: Expected permissive SPDX license identifier.
    trigger_queries: Happy-path FTS5 query strings that must recall ``scar_id``.
    has_circuit_breaker: Whether the scar defines a non-empty circuit breaker.

  Returns:
    Immutable ``ScarContractSpec`` configured for Go contract assertions.
  """
  return ScarContractSpec(
      scar_id=scar_id,
      category=category,
      category_slug=category.lower(),
      languages=("go",),
      mf_targets=mf_targets,
      has_circuit_breaker=has_circuit_breaker,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=("WORKFLOW",),
      min_keywords=5,
      max_keywords=None,
      forbidden_tokens=FORBIDDEN_NON_PERMISSIVE_TOKENS,
  )


GO_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    _go_spec(
        "SCAR-LANG-GO-TYPE-0001",
        "TYPE",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang custom err type",
            "go typed nil interface",
            "go interface nil check",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-TYPE-0002",
        "TYPE",
        EXEC_TARGETS,
        "Apache-2.0",
        (
            "golang type assertion",
            "go interface concrete cast",
            "golang type switch",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-TYPE-0003",
        "TYPE",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang method receiver pointer value",
            "go struct method set",
            "golang interface method satisfaction",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-CONC-0001",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        (
            "golang goroutine worker channel",
            "go unbuffered channel send",
            "go select ctx done",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-CONC-0002",
        "CONC",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang sync WaitGroup",
            "go WaitGroup Add Done Wait",
            "go WaitGroup reuse",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-CONC-0003",
        "CONC",
        EXEC_TARGETS,
        "Apache-2.0",
        (
            "golang struct sync Mutex",
            "go embedded mutex",
            "golang mutex encapsulation",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-CONC-0004",
        "CONC",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang shared map goroutines",
            "go concurrent map access",
            "go sync Map usage",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-CONC-0005",
        "CONC",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang close channel",
            "go multi producer channel",
            "golang fan in channel shutdown",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-CONC-0006",
        "CONC",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang goroutine inside for loop",
            "go closure loop variable",
            "golang loopvar go 1.22",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-CONC-0007",
        "CONC",
        EXEC_TARGETS,
        "CC-BY-3.0",
        (
            "golang context struct field",
            "go context first parameter",
            "go WithTimeout defer cancel",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-DATA-0001",
        "DATA",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang subslice append",
            "go slice backing array",
            "golang three index slice expression",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-DATA-0002",
        "DATA",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang subslice memory retention",
            "go large buffer slice",
            "golang strings Clone",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-DATA-0003",
        "DATA",
        PLAN_TARGETS,
        "Apache-2.0",
        (
            "golang defensive copy slice map",
            "go struct getter slice",
            "go maps Clone slices Clone",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-DATA-0004",
        "DATA",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang map range order",
            "go deterministic map iteration",
            "golang sort map keys",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-DATA-0005",
        "DATA",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang nil map initialization",
            "go zero value struct map",
            "go lazy map allocation",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-DATA-0006",
        "DATA",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang range slice mutate struct",
            "go update slice elements in place",
            "golang for range value copy",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-WIRE-0001",
        "WIRE",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang json marshal empty slice",
            "go nil slice json null",
            "golang api response array json",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-WIRE-0002",
        "WIRE",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang json decode request body",
            "golang DisallowUnknownFields",
            "golang json NewDecoder EOF",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-WIRE-0003",
        "WIRE",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang json map string any",
            "go json UseNumber",
            "golang json int64 precision",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-NET-0001",
        "NET",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang http client timeout",
            "go http Server ListenAndServe",
            "go ReadHeaderTimeout IdleTimeout",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-NET-0002",
        "NET",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang http Response Body Close",
            "go http keep alive connection reuse",
            "go io Discard LimitReader body",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-NET-0003",
        "NET",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang http Transport Clone",
            "go custom TLS http client",
            "go http DefaultTransport settings",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-TIME-0001",
        "TIME",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang time After select loop",
            "go time NewTimer Reset Stop",
            "golang time NewTicker defer Stop",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-TIME-0002",
        "TIME",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang time Time equality",
            "go time Equal monotonic clock",
            "golang time Round UTC",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-ERR-0001",
        "ERR",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang wrapped err check",
            "go sentinel err matching",
            "go sql ErrNoRows check",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-ERR-0002",
        "ERR",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang defer inside for loop",
            "go close files in loop",
            "go mutex unlock in loop",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-ERR-0003",
        "ERR",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang defer argument evaluation",
            "go writable file defer Close",
            "golang named return defer closure",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-ERR-0004",
        "ERR",
        EXEC_TARGETS,
        "Apache-2.0",
        (
            "golang panic vs return err",
            "golang Must helper startup",
            "go recover goroutine boundary",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-DB-0001",
        "DB",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang database sql QueryContext",
            "go sql Rows Next Scan",
            "golang rows Close rows Err",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-DB-0002",
        "DB",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang sql DB connection pool",
            "go SetMaxOpenConns SetConnMaxLifetime",
            "golang sql BeginTx Commit Rollback",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-SEC-0001",
        "SEC",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang generate token secret",
            "go crypto rand bytes",
            "go subtle ConstantTimeCompare",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-SEC-0002",
        "SEC",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang html template rendering",
            "go text template vs html template",
            "go web template xss prevention",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-SEC-0003",
        "SEC",
        PLAN_TARGETS,
        "BSD-3-Clause",
        (
            "golang filepath Join untrusted path",
            "go os OpenRoot directory",
            "golang filepath Rel containment",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-I18N-0001",
        "I18N",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang string truncate utf8",
            "go len string vs rune count",
            "golang utf8 RuneCountInString",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-ARCH-0001",
        "ARCH",
        PLAN_TARGETS,
        "Apache-2.0",
        (
            "golang package init function",
            "go dependency injection constructor",
            "golang avoid mutable global",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-TEST-0001",
        "TEST",
        EXEC_TARGETS,
        "CC-BY-3.0",
        (
            "golang table driven tests",
            "go t Parallel subtest isolation",
            "golang t TempDir fixture",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-SYS-0001",
        "SYS",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang os exec CommandContext",
            "go exec WaitDelay Cancel",
            "go Setpgid process group",
        ),
    ),
    _go_spec(
        "SCAR-LANG-GO-PERF-0001",
        "PERF",
        EXEC_TARGETS,
        "BSD-3-Clause",
        (
            "golang io ReadAll stream",
            "go io LimitReader body cap",
            "golang regexp MustCompile package",
        ),
    ),
)


class TestGoScarsSchemaAndParity(unittest.TestCase):
  """Verify Go JSON scar files, SQLite contract invariants, and negative checks (GH-452)."""

  def test_go_json_sources_exist_with_all_24_canonical_keys_and_db_parity(
      self,
  ) -> None:
    """Every Go scar exists as a 24-key JSON file and matches scars_registry.db."""
    self.assertTrue(
        os.path.isdir(GO_SCARS_DIR),
        f"Expected Go scar directory at {GO_SCARS_DIR}",
    )
    actual_files = sorted(
        fname for fname in os.listdir(GO_SCARS_DIR) if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in GO_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    expected_keys = list(CANONICAL_SCAR_JSON_FIELDS)
    for spec in GO_SCAR_SPECS:
      json_path = os.path.join(GO_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(list(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["go"])
        self.assertIn(record["license"], APPROVED_GO_LICENSES)
        self.assertTrue(
            str(record["reference_url"]).startswith(
                APPROVED_REFERENCE_URL_PREFIXES
            ),
            f"{spec.scar_id} must reference an approved permissive Go URL, got {record['reference_url']!r}",
        )
        if spec.scar_id == "SCAR-LANG-GO-DATA-0006":
          self.assertEqual(
              record["reference_source"],
              "Go Language Specification (golang/go)",
          )
          self.assertEqual(
              record["reference_url"],
              "https://go.dev/ref/spec#For_range",
          )

    loaded, load_errors = load_scar_json_files(SCARS_ROOT_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(GO_SCAR_SPECS))

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, SCARS_ROOT_DIR)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_go_scars_pass_shared_contract_harness(self) -> None:
    """Every Go scar row in scars_registry.db passes schema, prose, probe, keyword, and provenance checks."""
    validator = ScarCandidateValidator()
    for spec in GO_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertIn(row["license"], APPROVED_GO_LICENSES)
        self.assertTrue(
            str(row["reference_url"]).startswith(
                APPROVED_REFERENCE_URL_PREFIXES
            )
        )
        if spec.has_circuit_breaker:
          self.assertRegex(
              row["socratic_probe"],
              r"(?i)\b(?:stop|halt)\b",
              f"{spec.scar_id} socratic_probe must include an explicit stop/halt condition question",
          )

  def test_negative_falsification_rejects_malformed_go_scar_mutations(
      self,
  ) -> None:
    """Validators reject malformed prose, probes, keywords, and non-permissive licenses with specific errors."""
    validator = ScarCandidateValidator()
    sample_ids = (
        "SCAR-LANG-GO-TYPE-0001",
        "SCAR-LANG-GO-CONC-0001",
        "SCAR-LANG-GO-NET-0001",
        "SCAR-LANG-GO-SEC-0003",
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

        probe_errors = validate_socratic_probe("Check interface nil.", scar_id)
        self.assertTrue(
            any("?" in err for err in probe_errors), probe_errors
        )

        kw_errors = validate_keywords([], scar_id)
        self.assertTrue(
            any("non-empty" in err.lower() for err in kw_errors), kw_errors
        )

        lic_errors = validate_provenance_fields(
            "GPL-3.0-only",
            "Go FAQ (golang/go)",
            "https://go.dev/doc/faq#nil_error",
            scar_id=scar_id,
            require_permissive_license=True,
        )
        self.assertTrue(
            any("permissive allowlist" in err.lower() for err in lic_errors),
            lic_errors,
        )

        mutated_empty_cb = dict(row)
        mutated_empty_cb["circuit_breaker"] = ""
        cb_errors = validator.validate(mutated_empty_cb)
        self.assertTrue(
            any("circuit_breaker" in err.lower() for err in cb_errors),
            cb_errors,
        )


class TestGoScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, MCP workflow_query_scars, and upstream sync survival (GH-452)."""

  def test_query_scars_and_mcp_discover_all_go_scars_by_happy_path_queries(
      self,
  ) -> None:
    """Every Go scar is recalled via query_scars and MCP workflow_query_scars using happy-path queries."""
    all_go = query_scars(
        BUNDLED_SCARS_DB,
        language="go",
        exclude_categories=["WORKFLOW"],
        limit=100,
    )
    all_go_ids = {row["id"] for row in all_go}
    expected_ids = {spec.scar_id for spec in GO_SCAR_SPECS}
    self.assertEqual(all_go_ids, expected_ids)

    for spec in GO_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, check="fts_discovery"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)

      with self.subTest(scar_id=spec.scar_id, check="mcp_discovery"):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": spec.trigger_queries[0],
                "language": "go",
                "excludeCategories": ["WORKFLOW"],
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(spec.scar_id, [s["id"] for s in payload["scars"]])

    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="go",
        limit=10,
    )
    self.assertEqual(unrelated, [])

  def test_upstream_sync_preserves_all_go_scars(self) -> None:
    """SyncSyntheticScarsScript preserves all 38 Go scars on an isolated copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in GO_SCAR_SPECS),
        etag='"mock-go-scars-etag"',
    )


class TestGoPolyglotGuideDefaults(unittest.TestCase):
  """Verify skills/makeflow/references/polyglot/go.md defaults, tooling, and links (GH-452)."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/go.md as UTF-8 text.

    Returns:
      Full UTF-8 text of the Go polyglot stack guide.
    """
    with open(GO_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def _extract_defaults_section(self, text: str) -> str:
    """Extract the Idiomatic Design Defaults H2 section body from go.md.

    Args:
      text: Full Markdown contents of go.md.

    Returns:
      Substring under ``## Idiomatic Design Defaults`` up to the next H2.
    """
    self.assertIn("## Idiomatic Design Defaults", text)
    _, defaults_body = text.split("## Idiomatic Design Defaults", 1)
    next_h2 = re.search(r"(?m)^##\s+", defaults_body)
    if next_h2:
      defaults_body = defaults_body[: next_h2.start()]
    return defaults_body

  def test_go_guide_has_structured_idiomatic_design_defaults_within_bullet_budget(
      self,
  ) -> None:
    """go.md defines Idiomatic Design Defaults with topical subheadings and at most 80 bullets."""
    text = self._read_guide()
    defaults_body = self._extract_defaults_section(text)

    for heading in EXPECTED_IDIOMATIC_SUBHEADINGS:
      with self.subTest(heading=heading):
        self.assertIn(heading, defaults_body)

    subheadings = re.findall(r"(?m)^###\s+.+$", defaults_body)
    self.assertGreaterEqual(len(subheadings), 6)

    bullets = re.findall(r"(?m)^-\s+.+$", defaults_body)
    self.assertGreaterEqual(len(bullets), 40)
    self.assertLessEqual(
        len(bullets),
        80,
        f"Idiomatic Design Defaults exceeds 80-bullet budget ({len(bullets)} bullets)",
    )

  def test_go_guide_covers_tooling_core_idioms_and_permissive_links(
      self,
  ) -> None:
    """go.md covers static analysis division of labor, Go idioms, and permissive links only."""
    text = self._read_guide()
    for required_token in (
        "go test -race",
        "go vet",
        "staticcheck",
        "golangci-lint",
        "gofmt",
        "context.Context",
        'fmt.Errorf("...: %w", err)',
        "errors.Is",
        "errors.As",
        "t.TempDir()",
        "sync.Mutex",
        "http.Server",
        "http.Client",
        "os.OpenRoot",
        "html/template",
        "crypto/rand",
        "subtle.ConstantTimeCompare",
        "slices.Clone",
        "maps.Clone",
        "rows.Close()",
        "rows.Err()",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "## Testable Script Pattern (Runner)",
        *EXPECTED_LOOKUP_URLS,
    ):
      with self.subTest(token=required_token):
        self.assertIn(required_token, text)

    lowered = text.lower()
    for forbidden in FORBIDDEN_NON_PERMISSIVE_TOKENS:
      with self.subTest(forbidden=forbidden):
        self.assertNotIn(forbidden, lowered)

  def test_go_guide_idiomatic_defaults_obey_simple_english_rules(self) -> None:
    """Every Idiomatic Design Defaults intro and bullet line obeys Simple English rules."""
    text = self._read_guide()
    defaults_body = self._extract_defaults_section(text)
    validator = ScarCandidateValidator()
    checked_lines = 0
    checked_intro = 0
    for lineno, raw_line in enumerate(defaults_body.splitlines(), start=1):
      stripped = raw_line.strip()
      if not stripped or stripped.startswith("### "):
        continue
      if re.match(r"^-\s+\[.+?\]\(https?://", stripped):
        continue
      is_bullet = stripped.startswith("- ")
      prose_line = stripped[2:].strip() if is_bullet else stripped
      checked_lines += 1
      if not is_bullet:
        checked_intro += 1
      candidate = {
          "id": f"GO-GUIDE-L{lineno}",
          "wound": "Baseline descriptive sentence.",
          "trap": "Baseline trap sentence.",
          "circuit_breaker": "",
          "reflex": prose_line,
          "raw_wound": "Baseline descriptive sentence.",
          "raw_trap": "Baseline trap sentence.",
          "raw_circuit_breaker": "",
          "raw_reflex": prose_line,
      }
      errors = validator.validate(candidate, enforce_raw_parity=True)
      self.assertEqual(
          errors,
          [],
          f"Simple English violation at line {lineno}: {errors}",
      )
    self.assertGreaterEqual(checked_intro, 1)
    self.assertGreaterEqual(checked_lines, 41)


if __name__ == "__main__":
  unittest.main()

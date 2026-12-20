#!/usr/bin/env python3
"""Hermetic contract tests for .NET polyglot defaults and synthetic scars (GH-578).

Verifies skills/makeflow/references/polyglot/dotnet.md Testable Script Pattern
(BaseScript), Idiomatic Design Defaults, permissive official Microsoft Learn
reference links, Simple English compliance, and all 32 bundled
SCAR-LANG-DOTNET-* scars in skills/makeflow/data/scars/dotnet/ and
skills/makeflow/data/scars_registry.db using read-only SQLite URI opens and
isolated TemporaryDirectory copies (SCAR-TEST-0008, SCAR-TEST-0045).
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
    _CONTRACTION_RE,
    count_words_in_sentence,
    split_into_sentences,
    validate_keywords,
    validate_socratic_probe,
)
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

SCARS_ROOT_DIR = os.path.join(REPO_ROOT, "skills", "makeflow", "data", "scars")
DOTNET_SCARS_DIR = os.path.join(SCARS_ROOT_DIR, "dotnet")
DOTNET_GUIDE_PATH = os.path.join(
    REPO_ROOT, "skills", "makeflow", "references", "polyglot", "dotnet.md"
)

APPROVED_DOTNET_REFERENCE_PREFIXES: Tuple[str, ...] = (
    "https://learn.microsoft.com/en-us/dotnet/",
    "https://learn.microsoft.com/en-us/aspnet/core/",
    "https://learn.microsoft.com/en-us/ef/core/",
)

EXCLUDED_SOURCE_TOKENS: Tuple[str, ...] = (
    "pro asp.net core",
    "entity framework core in action",
    "cc-by-nc",
    "mpl-2.0",
    "gpl-3.0",
)

DOTNET_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-NET-0001",
        title="Per-Request `new HttpClient()` Causing Socket Exhaustion and Port Starvation",
        category="NET",
        category_slug="net",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet httpclient",
            "ihttpclientfactory dotnet",
            "addhttpclient dotnet",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-NET-0002",
        title="Static `HttpClient` Ignoring DNS Changes Without `PooledConnectionLifetime`",
        category="NET",
        category_slug="net",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet static httpclient",
            "pooledconnectionlifetime dotnet",
            "socketshttphandler dns dotnet",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-NET-0003",
        title="Injecting Typed `HttpClient` Into Singleton Services Capturing Transient Handlers",
        category="NET",
        category_slug="net",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet typed httpclient singleton",
            "addhttpclient singleton dotnet",
            "ihttpclientfactory createclient dotnet",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-ARCH-0001",
        title="Captive Dependency Injecting a Scoped Service Into a Singleton",
        category="ARCH",
        category_slug="arch",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet dependency injection lifetime",
            "addsingleton addscoped dotnet",
            "validatescopes validateonbuild dotnet",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-ARCH-0002",
        title="Resolving Scoped Services Directly Inside `BackgroundService` Without `IServiceScopeFactory`",
        category="ARCH",
        category_slug="arch",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet backgroundservice scoped service",
            "iservicescopefactory backgroundservice",
            "createasyncscope dotnet",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-STATE-0001",
        title="Registering Externally Created `IDisposable` Instances That the DI Container Never Disposes",
        category="STATE",
        category_slug="state",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet di disposal",
            "addsingleton instance idisposable",
            "serviceprovider dispose dotnet",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-STATE-0002",
        title="Resolving Transient `IDisposable` Services From the Root `IServiceProvider` Leaking Until Shutdown",
        category="STATE",
        category_slug="state",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet transient idisposable di",
            "root serviceprovider resolve dotnet",
            "dotnet di scope disposal",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-ASYNC-0001",
        title="Unhandled Exceptions in `BackgroundService` Stopping the Host Abruptly",
        category="ASYNC",
        category_slug="async",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet backgroundservice executeasync",
            "backgroundserviceexceptionbehavior dotnet",
            "hostoptions backgroundservice",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-ASYNC-0002",
        title="Blocking `BackgroundService.ExecuteAsync` Synchronously Before First `await` Stalling Host Startup",
        category="ASYNC",
        category_slug="async",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet backgroundservice startup",
            "executeasync task yield dotnet",
            "ihostedservice startasync dotnet",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-ASYNC-0003",
        title="Missing `stoppingToken` Propagation in `IHostedService` and `BackgroundService` Loops",
        category="ASYNC",
        category_slug="async",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet stoppingtoken backgroundservice",
            "graceful shutdown dotnet host",
            "ihostedservice cancellationtoken",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-ASYNC-0004",
        title="Omitting `HttpContext.RequestAborted` on Downstream EF Core and `HttpClient` Calls",
        category="ASYNC",
        category_slug="async",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "aspnet core requestaborted",
            "httpcontext requestaborted dotnet",
            "cancellationtoken endpoint aspnet core",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-WEB-0001",
        title="Accessing `HttpContext` Outside Request Scope or Concurrently Across Background Threads",
        category="WEB",
        category_slug="web",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "aspnet core httpcontext",
            "ihttpcontextaccessor dotnet",
            "httpcontext background task",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-WEB-0002",
        title="Mutating Response Headers or Status Code After `Response.HasStarted` Is True",
        category="WEB",
        category_slug="web",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "aspnet core response hasstarted",
            "response onstarting middleware",
            "aspnet core middleware headers",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-WEB-0003",
        title="Synchronous Reads or Writes on `HttpRequest.Body` and `HttpResponse.Body` Starving Kestrel Threads",
        category="WEB",
        category_slug="web",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "aspnet core request body stream",
            "kestrel allowsynchronousio",
            "httpresponse body async",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-WEB-0004",
        title="Missing `UseForwardedHeaders` Before Auth and Redirect Middleware Behind Reverse Proxies",
        category="WEB",
        category_slug="web",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "aspnet core useforwardedheaders",
            "forwardedheadersoptions dotnet",
            "aspnet core reverse proxy",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-WEB-0005",
        title="Misordered ASP.NET Core Middleware Breaking Authentication, Authorization, or CORS Preflights",
        category="WEB",
        category_slug="web",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "aspnet core middleware order",
            "userouting usecors useauthentication",
            "useauthorization middleware dotnet",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-DB-0001",
        title="Sharing One `DbContext` Across Concurrent Async Operations or Threads",
        category="DB",
        category_slug="db",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "ef core dbcontext concurrency",
            "idbcontextfactory dotnet",
            "adddbcontextfactory ef core",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-DB-0002",
        title="N+1 Queries From Implicit Lazy Loading or Missing `Include` and Projections",
        category="DB",
        category_slug="db",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "ef core include projection",
            "ef core lazy loading",
            "ef core assplitquery",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-DB-0003",
        title="Client-Side Evaluation After `AsEnumerable()` or Unmapped Method Calls Pulling Full Tables",
        category="DB",
        category_slug="db",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "ef core iqueryable asenumerable",
            "ef core client evaluation",
            "ef core sql translation",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-DB-0004",
        title="Calling `AsNoTracking()` on Entities Intended for Subsequent `SaveChangesAsync()` Updates",
        category="DB",
        category_slug="db",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "ef core asnotracking",
            "ef core change tracking",
            "ef core savechangesasync",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-DB-0005",
        title="Unbounded `ToListAsync()` Queries and Unindexed Filter Columns Causing Full Table Scans",
        category="DB",
        category_slug="db",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "ef core pagination tolistasync",
            "ef core hasindex",
            "ef core keyset pagination",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-DB-0006",
        title="Calling `Database.Migrate()` Inside Concurrent Multi-Replica App Startup",
        category="DB",
        category_slug="db",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "ef core database migrate",
            "ef core migration bundle",
            "dotnet ef migrations script",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-TEST-0001",
        title="Using EF Core `UseInMemoryDatabase` Instead of SQLite or Testcontainers Masking Relational Bugs",
        category="TEST",
        category_slug="test",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "ef core testing sqlite",
            "ef core useinmemorydatabase",
            "testcontainers dotnet ef core",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-PERF-0001",
        title="`IMemoryCache` Unbounded Growth and Concurrent `GetOrCreateAsync` Cache Stampedes",
        category="PERF",
        category_slug="perf",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet imemorycache sizelimit",
            "imemorycache getorcreateasync",
            "dotnet hybridcache caching",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-ENV-0001",
        title="Reading `IOptions<T>` Instead of `IOptionsSnapshot<T>` or `IOptionsMonitor<T>` for Live Config Reloads",
        category="ENV",
        category_slug="env",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet ioptions ioptionssnapshot",
            "dotnet ioptionsmonitor",
            "dotnet options pattern reload",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-ENV-0002",
        title="Deferred Options Validation Surfacing Misconfiguration at Request Time Instead of `ValidateOnStart()`",
        category="ENV",
        category_slug="env",
        languages=("dotnet",),
        mf_targets=(20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet validateonstart options",
            "validatedataannotations dotnet",
            "addoptions bindconfiguration dotnet",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-WIRE-0001",
        title="Allocating New `JsonSerializerOptions` Per Call Disabling Metadata Caching",
        category="WIRE",
        category_slug="wire",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "system text json jsonserializeroptions",
            "dotnet json serializer caching",
            "jsonserializercontext source generation",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-WIRE-0002",
        title="`System.Text.Json` Case-Sensitive Defaults and Unhandled Object Graph Cycles",
        category="WIRE",
        category_slug="wire",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "system text json case insensitive",
            "system text json referencehandler",
            "jsonserializeroptions propertynamingpolicy",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-SEC-0001",
        title="Ephemeral `DataProtection` Keys Breaking Auth Cookies and Antiforgery Tokens Across Containers",
        category="SEC",
        category_slug="sec",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "aspnet core dataprotection keys",
            "persistkeystodbcontext dotnet",
            "dataprotection docker kubernetes",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-SEC-0002",
        title="Storing Secrets in `appsettings.json` or Logging Sensitive Configuration Values",
        category="SEC",
        category_slug="sec",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "dotnet user secrets",
            "appsettings json configuration",
            "aspnet core secret manager",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-SEC-0003",
        title="Over-Posting (Mass Assignment) Binding HTTP Requests Directly to EF Core Entities",
        category="SEC",
        category_slug="sec",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "aspnet core model binding dto",
            "ef core entity request dto",
            "frombody dto aspnet core",
        ),
        expected_license="CC-BY-4.0",
        require_reference=True,
        max_keywords=None,
        forbidden_tokens=EXCLUDED_SOURCE_TOKENS,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-DOTNET-SEC-0004",
        title="Reflecting Arbitrary CORS Origins With `SetIsOriginAllowed(_ => true)` and `AllowCredentials()`",
        category="SEC",
        category_slug="sec",
        languages=("dotnet",),
        mf_targets=(15, 20, 30, 40),
        has_circuit_breaker=True,
        trigger_queries=(
            "aspnet core cors policy",
            "cors allowcredentials dotnet",
            "setisoriginallowed aspnet core",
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


class TestDotNetPolyglotGuide(unittest.TestCase):
  """Verify dotnet.md BaseScript pattern, Idiomatic Design Defaults, and Simple English (GH-578)."""

  def test_dotnet_guide_has_testable_script_pattern_covering_six_stages(
      self,
  ) -> None:
    """dotnet.md defines ## Testable Script Pattern (BaseScript) with all 6 SCAR-ARCH-0005 stages."""
    with open(DOTNET_GUIDE_PATH, "r", encoding="utf-8") as fh:
      content = fh.read()

    script_body = _extract_h2_section(
        content, "Testable Script Pattern (BaseScript)"
    )
    self.assertTrue(
        script_body,
        "dotnet.md must define ## Testable Script Pattern (BaseScript)",
    )
    self.assertIn("SCAR-ARCH-0005", script_body)
    for required_token in (
        "TextReader",
        "TextWriter",
        "ParseArgs",
        "Setup",
        "RunAsync",
        "Cleanup",
        "ExecuteAsync",
        "Environment.Exit",
    ):
      self.assertIn(
          required_token,
          script_body,
          f"BaseScript section must include {required_token}",
      )

    no_code = re.sub(r"```[\s\S]*?```", "", script_body)
    prose_only = _strip_protected_and_inline_code(no_code)
    self.assertNotIn(";", prose_only)
    self.assertNotIn("\u2014", prose_only)
    self.assertIsNone(_CONTRACTION_RE.search(prose_only))
    for line in no_code.splitlines():
      stripped = line.strip()
      if not stripped:
        continue
      for sentence in split_into_sentences(stripped):
        self.assertLessEqual(
            count_words_in_sentence(sentence),
            20,
            f"BaseScript prose sentence exceeds 20 words: {sentence}",
        )

    db_section = _extract_h2_section(content, "4. Test Database Isolation")
    self.assertIn("SQLite `:memory:`", db_section)
    self.assertIn("Testcontainers", db_section)
    self.assertNotIn('UseInMemoryDatabase("TestDb")', db_section)

  def test_dotnet_guide_has_structured_idiomatic_defaults_and_permissive_links(
      self,
  ) -> None:
    """dotnet.md includes topical Idiomatic Design Defaults (<= 80 bullets) and official links."""
    with open(DOTNET_GUIDE_PATH, "r", encoding="utf-8") as fh:
      content = fh.read()

    defaults_body = _extract_h2_section(content, "Idiomatic Design Defaults")
    self.assertTrue(
        defaults_body, "dotnet.md must define ## Idiomatic Design Defaults"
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
          any(url.startswith(prefix) for prefix in APPROVED_DOTNET_REFERENCE_PREFIXES),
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


class TestDotNetScarsSchemaAndParity(unittest.TestCase):
  """Verify .NET JSON scar files, SQLite contracts, and negative falsification (GH-578)."""

  def test_dotnet_json_sources_exist_with_all_24_canonical_keys_and_db_parity(
      self,
  ) -> None:
    """Every .NET scar exists as a 24-key JSON file and compiles cleanly into scars_registry.db."""
    self.assertTrue(
        os.path.isdir(DOTNET_SCARS_DIR),
        f"Expected .NET scar directory at {DOTNET_SCARS_DIR}",
    )
    actual_files = sorted(
        fname for fname in os.listdir(DOTNET_SCARS_DIR) if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in DOTNET_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    expected_keys = set(CANONICAL_SCAR_JSON_FIELDS)
    for spec in DOTNET_SCAR_SPECS:
      json_path = os.path.join(DOTNET_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.load(handle)
        self.assertEqual(set(record.keys()), expected_keys)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["dotnet"])
        self.assertEqual(record["license"], "CC-BY-4.0")
        self.assertTrue(
            any(
                str(record["reference_url"]).startswith(prefix)
                for prefix in APPROVED_DOTNET_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} reference_url must use an approved permissive .NET URL: {record['reference_url']}",
        )

    loaded, load_errors = load_scar_json_files(SCARS_ROOT_DIR)
    self.assertEqual(load_errors, [])
    self.assertGreaterEqual(len(loaded), len(DOTNET_SCAR_SPECS))

    parity = check_scars_db_parity(
        BUNDLED_SCARS_DB,
        DEFAULT_SCARS_JSON_DIR,
        upstream_dir=DEFAULT_UPSTREAM_SCARS_JSON_DIR,
    )
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_all_dotnet_scars_pass_shared_contract_harness(self) -> None:
    """Every .NET scar row in scars_registry.db passes schema, validator, probe, keyword, and SPDX checks."""
    validator = ScarCandidateValidator()
    for spec in DOTNET_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertTrue(
            any(
                str(row["reference_url"]).startswith(prefix)
                for prefix in APPROVED_DOTNET_REFERENCE_PREFIXES
            ),
            f"{spec.scar_id} DB reference_url not in approved prefixes: {row['reference_url']}",
        )

  def test_negative_falsification_rejects_malformed_dotnet_scar_mutations(
      self,
  ) -> None:
    """Validators reject malformed prose, probes, keywords, and non-permissive licenses."""
    validator = ScarCandidateValidator()
    sample_ids = (
        "SCAR-LANG-DOTNET-NET-0001",
        "SCAR-LANG-DOTNET-ARCH-0001",
        "SCAR-LANG-DOTNET-DB-0001",
        "SCAR-LANG-DOTNET-SEC-0001",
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

        probe_errors = validate_socratic_probe("Check HttpClient pooling.", scar_id)
        self.assertTrue(any("?" in err for err in probe_errors), probe_errors)

        kw_errors = validate_keywords([], scar_id)
        self.assertTrue(
            any("non-empty" in err.lower() for err in kw_errors), kw_errors
        )

        for disallowed_license in ("GPL-3.0-only", "CC-BY-NC-ND-4.0", "MPL-2.0"):
          lic_errors = validate_provenance_fields(
              disallowed_license,
              "Disallowed Source",
              "https://learn.microsoft.com/en-us/dotnet/",
              scar_id=scar_id,
              require_permissive_license=True,
          )
          self.assertTrue(
              any("permissive allowlist" in err.lower() for err in lic_errors),
              lic_errors,
          )


class TestDotNetScarsDiscoveryAndSync(unittest.TestCase):
  """Verify FTS5 recall, dotnet->csharp inheritance without reverse leakage, MCP, and sync (GH-578)."""

  def test_happy_path_fts_discovery_and_zero_reverse_leakage_into_csharp(
      self,
  ) -> None:
    """Every .NET scar is recalled for dotnet, inherits csharp scars, and never leaks into csharp."""
    for spec in DOTNET_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=10)
        csharp_hits = query_scars(
            BUNDLED_SCARS_DB,
            query=spec.trigger_queries[0],
            language="csharp",
            exclude_categories=["WORKFLOW"],
            limit=25,
        )
        self.assertNotIn(
            spec.scar_id,
            [r["id"] for r in csharp_hits],
            f"{spec.scar_id} must never leak into pure language='csharp' queries",
        )

    inherited_csharp_hits = query_scars(
        BUNDLED_SCARS_DB,
        query="csharp async void",
        language="dotnet",
        exclude_categories=["WORKFLOW"],
        limit=10,
    )
    self.assertIn(
        "SCAR-LANG-CSHARP-ASYNC-0001",
        [r["id"] for r in inherited_csharp_hits],
    )

  def test_mcp_workflow_query_scars_retrieves_dotnet_scars_without_csharp_leakage(
      self,
  ) -> None:
    """MCP workflow_query_scars returns bundled .NET scars for dotnet/.net but not pure csharp."""
    for lang in ("dotnet", ".net"):
      with self.subTest(language=lang):
        resp = mcp_server.handle_tools_call(
            578,
            "workflow_query_scars",
            {
                "query": "dotnet httpclient",
                "language": lang,
                "dbPath": BUNDLED_SCARS_DB,
                "refreshLoaded": True,
                "workspaceDir": REPO_ROOT,
            },
        )
        self.assertFalse(resp["result"].get("isError"), resp)
        data = json.loads(resp["result"]["content"][0]["text"])
        self.assertIn(
            "SCAR-LANG-DOTNET-NET-0001",
            [s["id"] for s in data["scars"]],
        )

    csharp_resp = mcp_server.handle_tools_call(
        578,
        "workflow_query_scars",
        {
            "query": "dotnet httpclient",
            "language": "csharp",
            "dbPath": BUNDLED_SCARS_DB,
            "refreshLoaded": True,
            "workspaceDir": REPO_ROOT,
        },
    )
    self.assertFalse(csharp_resp["result"].get("isError"), csharp_resp)
    csharp_data = json.loads(csharp_resp["result"]["content"][0]["text"])
    self.assertNotIn(
        "SCAR-LANG-DOTNET-NET-0001",
        [s["id"] for s in csharp_data["scars"]],
    )

  def test_net_0003_uses_canonical_set_handler_lifetime_pattern(self) -> None:
    """SCAR-LANG-DOTNET-NET-0003 documents SetHandlerLifetime(Timeout.InfiniteTimeSpan) for singletons."""
    row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-DOTNET-NET-0003")
    self.assertIsNotNone(row)
    assert row is not None
    self.assertIn("SetHandlerLifetime(Timeout.InfiniteTimeSpan)", row["reflex"])
    self.assertNotIn("UseSocketsHttpHandler", row["reflex"])

  def test_state_0002_does_not_claim_validate_scopes_catches_transient_root_leaks(
      self,
  ) -> None:
    """SCAR-LANG-DOTNET-STATE-0002 avoids false ValidateScopes claim and prescribes scoped disposal."""
    row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-DOTNET-STATE-0002"
    )
    self.assertIsNotNone(row)
    assert row is not None
    self.assertNotIn("ValidateScopes", row["reflex"])
    self.assertIn("CreateAsyncScope", row["reflex"])
    self.assertIn("AddScoped", row["reflex"])

  def test_env_0002_keeps_exception_name_in_diagnostic_codes_and_happy_path_keywords(
      self,
  ) -> None:
    """SCAR-LANG-DOTNET-ENV-0002 places OptionsValidationException in diagnostic_codes, not keywords."""
    row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-DOTNET-ENV-0002")
    self.assertIsNotNone(row)
    assert row is not None
    keywords = json.loads(row["keywords"])
    diagnostic_codes = json.loads(row["diagnostic_codes"])
    self.assertIn("ivalidateoptions dotnet", keywords)
    self.assertNotIn("optionsvalidationexception dotnet", keywords)
    self.assertIn("OptionsValidationException", diagnostic_codes)

  def test_dotnet_scars_survive_mocked_upstream_sync(self) -> None:
    """All 32 .NET scars survive SyncSyntheticScarsScript on an isolated TemporaryDirectory copy."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in DOTNET_SCAR_SPECS],
    )


if __name__ == "__main__":
  unittest.main()

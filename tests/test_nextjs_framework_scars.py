"""Hermetic contract tests for the Next.js Layer 2 framework guide, wiring, and scars (GH-789)."""

import json
import os
import subprocess
import tempfile
import unittest
from typing import Dict, Iterable, List, Optional, Tuple

from lib.repo_tree import RepoTreeCollector
from lib.stack_detect import StackDetector
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    FrameworkContractSpec,
    ScarContractSpec,
    assert_framework_guide_contract,
    assert_framework_json_scars_contract,
    assert_framework_registry_contract,
    assert_framework_scar_query_isolation,
    assert_framework_scars_survive_sync,
    fetch_scar_row_readonly,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCARS_JSON_DIR = os.path.join(REPO_ROOT, "skills", "makeflow", "data", "scars")
SCARS_UPSTREAM_DIR = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars_upstream"
)
NEXTJS_GUIDE_RELPATH = "skills/makeflow/references/frameworks/nextjs.md"
NEXTJS_GUIDE_PATH = os.path.join(REPO_ROOT, NEXTJS_GUIDE_RELPATH)
DOCS_FRAMEWORKS_PATH = os.path.join(REPO_ROOT, "docs", "frameworks.md")

NEXTJS_FRAMEWORK_SPEC = FrameworkContractSpec(
    framework_key="nextjs",
    guide_relpath=NEXTJS_GUIDE_RELPATH,
    parent_languages=("javascript", "typescript"),
    required_sections=(
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Isolation and Mocking Seams",
        "## 5. Idiomatic Directory and Architecture Patterns",
        "## Idiomatic Design Defaults",
        "### Authoritative Lookup Resources",
    ),
    expected_idiomatic_subheadings=(
        "### Server and Client Component Boundaries",
        "### App Router, Pages Router, and Navigation",
        "### Caching, Revalidation, and Static Rendering",
        "### Security, Data Access Layer, and Server Actions",
        "### Middleware, Edge Runtime, and Request Lifecycle",
        "### Assets, Bundling, and Core Web Vitals",
        "### Standalone Builds and Deployment",
        "### Testing App Router and Server Boundaries",
    ),
    expected_lookup_urls=(
        "https://github.com/vercel/next.js",
        "https://github.com/vercel/next.js/tree/canary/docs/01-app",
        "https://github.com/vercel/next.js/tree/canary/docs/02-pages",
        "https://github.com/vercel/next.js/tree/canary/packages/eslint-plugin-next",
        "https://github.com/vercel/next.js/tree/canary/examples/with-docker",
        "https://github.com/vercel/next.js/tree/canary/examples/with-vitest",
        "https://github.com/vercel/next.js/tree/canary/examples/with-playwright",
        "https://github.com/microsoft/playwright",
        "https://nextjs.org/docs",
    ),
    max_idiomatic_bullets=80,
    aliases=("next", "next.js"),
    sibling_frameworks=("react", "vue", "angular", "svelte"),
)


def _nextjs_scar_spec(
    scar_id: str,
    category: str,
    mf_targets: Tuple[int, ...],
    trigger_queries: Tuple[str, ...],
    *,
    expected_license: str = "MIT",
    expected_lifecycle: str = "active",
    expected_enforced_by: Optional[str] = None,
) -> ScarContractSpec:
  """Builds a canonical ``ScarContractSpec`` for a bundled Next.js framework scar."""
  return ScarContractSpec(
      scar_id=scar_id,
      category=category,
      category_slug=category.lower(),
      languages=("javascript", "typescript"),
      frameworks=("nextjs",),
      mf_targets=mf_targets,
      has_circuit_breaker=True,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      expected_lifecycle=expected_lifecycle,
      expected_enforced_by=expected_enforced_by,
      require_reference=True,
      exclude_categories=(),
      forbidden_tokens=("vercel.com",),
  )


NEXTJS_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-ARCH-0001",
        "ARCH",
        (15, 20, 30, 40),
        (
            "nextjs pass server component as children prop",
            "nextjs compose server component inside client component",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-ARCH-0002",
        "ARCH",
        (15, 20, 30, 40),
        (
            "nextjs serialize dto across use client boundary",
            "nextjs rsc flight serialization props",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-SEC-0001",
        "SEC",
        (15, 20, 30, 40),
        (
            "nextjs server only package import guard",
            "nextjs protect database client module boundary",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-SEC-0002",
        "SEC",
        (15, 20, 30, 40),
        (
            "nextjs authentication middleware data access layer",
            "nextjs defense in depth authorization dal",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-SEC-0003",
        "SEC",
        (15, 20, 30, 40),
        (
            "nextjs zod validate server action formdata",
            "nextjs server action resource ownership verification",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-SEC-0004",
        "SEC",
        (15, 20, 30, 40),
        (
            "nextjs environment variables NEXT_PUBLIC prefix",
            "nextjs runtime config docker container env",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-SEC-0005",
        "SEC",
        (15, 20, 30, 40),
        (
            "nextjs data access layer dto projection",
            "nextjs prisma select public fields server component",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-SEC-0006",
        "SEC",
        (15, 20, 30, 40),
        (
            "nextjs config images remotePatterns external domain",
            "nextjs restrict remotePatterns protocol pathname",
        ),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/frameworks/nextjs/SCAR-FW-NEXTJS-SEC-0006.yaml",
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-NAV-0001",
        "NAV",
        (15, 20, 30, 40),
        (
            "nextjs migrate pages router to app router",
            "nextjs useRouter app router navigation hook",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-ERR-0001",
        "ERR",
        (20, 30, 40),
        (
            "nextjs unstable_rethrow navigation control flow",
            "nextjs redirect inside server action",
        ),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/frameworks/nextjs/SCAR-FW-NEXTJS-ERR-0001.yaml",
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-ASYNC-0001",
        "ASYNC",
        (15, 20, 30, 40),
        (
            "nextjs 15 async params searchParams promise",
            "nextjs 15 await cookies headers draftMode",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-ERR-0002",
        "ERR",
        (20, 30, 40),
        (
            "nextjs root layout fallback recovery boundary",
            "nextjs app router route boundary reset",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-NAV-0002",
        "NAV",
        (20, 30, 40),
        (
            "nextjs useSearchParams suspense boundary static build",
            "nextjs csr bailout suspense wrapper",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-NAV-0003",
        "NAV",
        (15, 20, 30, 40),
        (
            "nextjs layout vs template remount navigation",
            "nextjs reset state between child routes",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-NAV-0004",
        "NAV",
        (20, 30, 40),
        (
            "nextjs parallel routes default tsx slot",
            "nextjs intercepting routes modal hard refresh",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-API-0001",
        "API",
        (15, 20, 30, 40),
        (
            "nextjs route ts alongside page tsx",
            "nextjs separate ui route and api route",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-API-0002",
        "API",
        (15, 20, 30, 40),
        (
            "nextjs server component fetch own api route",
            "nextjs localhost api fetch next build",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-STATE-0001",
        "STATE",
        (15, 20, 30, 40),
        (
            "nextjs revalidatePath after server action mutation",
            "nextjs revalidateTag cache invalidation",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-NET-0001",
        "NET",
        (15, 20, 30, 40),
        (
            "nextjs 15 fetch caching default force-cache",
            "nextjs 15 get route handler dynamic force-static",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-STATE-0002",
        "STATE",
        (20, 30, 40),
        (
            "nextjs next cache revalidatePath usage",
            "nextjs pure server component render phase",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-SSR-0001",
        "SSR",
        (15, 20, 30, 40),
        (
            "nextjs root layout cookies static rendering",
            "nextjs app layout headers dynamic opt out",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-STATE-0003",
        "STATE",
        (15, 20, 30, 40),
        (
            "nextjs unstable_cache key parts arguments",
            "nextjs cache multi tenant user specific data",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-SSR-0002",
        "SSR",
        (20, 30, 40),
        (
            "nextjs pages router getStaticProps serialization",
            "nextjs getStaticPaths fallback blocking isr",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-PERF-0001",
        "PERF",
        (15, 20, 30, 40),
        (
            "nextjs parallel data fetching server component",
            "nextjs promise all server component queries",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-STATE-0004",
        "STATE",
        (15, 20, 30, 40),
        (
            "nextjs react cache per request memoization",
            "nextjs module level variable server component",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-ENV-0001",
        "ENV",
        (15, 20, 30, 40),
        (
            "nextjs middleware edge runtime web crypto",
            "nextjs edge compatible jose jwt verification",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-NET-0002",
        "NET",
        (20, 30, 40),
        (
            "nextjs middleware config matcher exclude static",
            "nextjs middleware ignore _next static image",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-NET-0003",
        "NET",
        (20, 30, 40),
        (
            "nextjs middleware forward headers server component",
            "nextjs NextResponse next request headers clone",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-ASYNC-0002",
        "ASYNC",
        (20, 30, 40),
        (
            "nextjs after api next server background task",
            "nextjs post response logging route handler",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-BUILD-0001",
        "BUILD",
        (15, 20, 30, 40),
        (
            "nextjs serverExternalPackages next config",
            "nextjs better-sqlite3 bcrypt server route build",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-BUILD-0002",
        "BUILD",
        (15, 20, 30, 40),
        (
            "nextjs optimizePackageImports icon library bundle",
            "nextjs barrel file index ts tree shaking",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-PERF-0002",
        "PERF",
        (20, 30, 40),
        (
            "nextjs next image fill sizes responsive",
            "nextjs hero image priority lcp preload",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-UI-0001",
        "UI",
        (20, 30, 40),
        (
            "nextjs next script strategy afterInteractive lazyOnload",
            "nextjs inline script unique id next script",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-BUILD-0003",
        "BUILD",
        (15, 20, 30, 40),
        (
            "nextjs output standalone dockerfile copy static",
            "nextjs standalone public folder next static",
        ),
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-TEST-0001",
        "TEST",
        (20, 30, 40),
        (
            "nextjs testing async server components playwright",
            "nextjs playwright e2e server actions routes",
        ),
        expected_license="Apache-2.0",
    ),
    _nextjs_scar_spec(
        "SCAR-FW-NEXTJS-TEST-0002",
        "TEST",
        (20, 30, 40),
        (
            "nextjs vitest mock next navigation useRouter",
            "nextjs reset navigation mocks afterEach",
        ),
    ),
)


def _fake_runner_for_files(files: Iterable[str]):
  """Builds a deterministic RepoTreeCollector runner returning ``files``."""
  payload = "\x00".join(files) + ("\x00" if files else "")

  def _runner(cmd: List[str], cwd: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=cmd, returncode=0, stdout=payload, stderr=""
    )

  return _runner


def _write_temp_files(root: str, file_map: Dict[str, str]) -> List[str]:
  """Creates relative UTF-8 files under ``root`` and returns sorted POSIX paths."""
  created: List[str] = []
  for rel_path, content in file_map.items():
    full_path = os.path.join(root, *rel_path.split("/"))
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    with open(full_path, "w", encoding="utf-8") as handle:
      handle.write(content)
    created.append(rel_path)
  return sorted(created)


class TestNextjsFrameworkGuideAndWiring(unittest.TestCase):
  """Verifies Next.js Layer 2 guide structure, registry wiring, detection, and docs (GH-789)."""

  def test_nextjs_registry_and_alias_resolution(self) -> None:
    """Verifies ontology, parent languages, FRAMEWORK_GUIDE_BY_KEY, and alias resolution."""
    assert_framework_registry_contract(
        self, NEXTJS_FRAMEWORK_SPEC, plugin_root=REPO_ROOT
    )

  def test_nextjs_stack_detection_markers_and_manual_composition(self) -> None:
    """Detects nextjs from package.json and next.config.* markers with negative isolation."""
    cases = (
        (
            "dependencies-next-ts",
            {
                "package.json": '{"dependencies": {"next": "^15.2.0", "react": "^19.0.0"}}\n',
                "app/page.tsx": "export default function Page() { return <main>Hi</main>; }\n",
            },
            "typescript.md",
        ),
        (
            "devDependencies-next-js",
            {
                "package.json": '{"devDependencies": {"next": "^15.2.0"}}\n',
                "pages/index.jsx": "export default function Home() { return <main>Hi</main>; }\n",
            },
            "javascript.md",
        ),
        (
            "peerDependencies-next-ts",
            {
                "package.json": '{"peerDependencies": {"next": ">=14.0.0"}}\n',
                "src/app/layout.tsx": "export default function Root({ children }: { children: React.ReactNode }) { return children; }\n",
            },
            "typescript.md",
        ),
        (
            "marker-next-config-mjs",
            {
                "next.config.mjs": "export default {};\n",
                "app/page.jsx": "export default function Page() { return <main>Hi</main>; }\n",
            },
            "javascript.md",
        ),
        (
            "marker-next-config-ts",
            {
                "next.config.ts": "export default {};\n",
                "app/page.tsx": "export default function Page() { return <main>Hi</main>; }\n",
            },
            "typescript.md",
        ),
        (
            "marker-next-config-js",
            {
                "next.config.js": "module.exports = {};\n",
                "pages/index.js": "export default function Home() { return null; }\n",
            },
            "javascript.md",
        ),
    )
    for label, file_map, expected_lang_guide in cases:
      with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp_dir:
        files = _write_temp_files(tmp_dir, file_map)
        collector = RepoTreeCollector(
            tmp_dir, runner=_fake_runner_for_files(files)
        )
        result = StackDetector(
            tmp_dir,
            collector=collector,
            plugin_root=REPO_ROOT,
            pack_discoverer=lambda **_: (),
        ).detect()

        self.assertEqual(result.frameworks.get("nextjs"), (".",))
        self.assertIn(NEXTJS_GUIDE_PATH, result.framework_manuals)
        self.assertTrue(
            any(
                path.endswith(expected_lang_guide)
                for path in result.polyglot_manuals
            ),
            f"Expected {expected_lang_guide} in {result.polyglot_manuals}",
        )

    negative_cases = (
        (
            "react-only-negative-control",
            {
                "package.json": '{"dependencies": {"react": "^19.0.0", "react-dom": "^19.0.0"}}\n',
                "src/App.tsx": "export function App() { return <main>Hi</main>; }\n",
            },
        ),
        (
            "plain-js-negative-control",
            {
                "package.json": '{"dependencies": {"lodash": "^4.17.21"}}\n',
                "src/index.js": "export const ok = true;\n",
            },
        ),
    )
    for label, file_map in negative_cases:
      with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp_dir:
        files = _write_temp_files(tmp_dir, file_map)
        collector = RepoTreeCollector(
            tmp_dir, runner=_fake_runner_for_files(files)
        )
        result = StackDetector(
            tmp_dir,
            collector=collector,
            plugin_root=REPO_ROOT,
            pack_discoverer=lambda **_: (),
        ).detect()
        self.assertNotIn("nextjs", result.frameworks)
        self.assertNotIn(NEXTJS_GUIDE_PATH, result.framework_manuals)

  def test_docs_frameworks_lists_nextjs_guide(self) -> None:
    """Verifies docs/frameworks.md registers Next.js with markers and guide link."""
    with open(DOCS_FRAMEWORKS_PATH, "r", encoding="utf-8") as handle:
      docs_text = handle.read()
    self.assertIn("| Next.js |", docs_text)
    self.assertIn("`nextjs`", docs_text)
    self.assertIn("next.config.*", docs_text)
    self.assertIn("../skills/makeflow/references/frameworks/nextjs.md", docs_text)

  def test_nextjs_framework_guide_contract(self) -> None:
    """Verifies framework-delta sections, <=80 Simple English bullets, and lookup resources."""
    guide = assert_framework_guide_contract(
        self, NEXTJS_GUIDE_PATH, NEXTJS_FRAMEWORK_SPEC
    )
    self.assertIn("eslint-plugin-next", guide)
    self.assertIn("next typegen", guide)
    self.assertIn("server-only", guide)


class TestNextjsFrameworkScarsContract(unittest.TestCase):
  """Verifies all 36 Next.js synthetic scar JSON files and compiled SQLite rows (GH-789)."""

  def test_nextjs_json_scars_schema_provenance_and_sqlite_parity(self) -> None:
    """Verifies 24-key JSON schema, validators, SPDX provenance, zero prose bleed, and DB parity."""
    assert_framework_json_scars_contract(
        self,
        SCARS_JSON_DIR,
        NEXTJS_FRAMEWORK_SPEC,
        NEXTJS_SCAR_SPECS,
        db_path=BUNDLED_SCARS_DB,
        upstream_dir=SCARS_UPSTREAM_DIR,
    )

  def test_nextjs_query_isolation_and_mcp_recall(self) -> None:
    """Verifies bare-language zero leakage, sibling zero bleed, and FTS5/MCP recall."""
    assert_framework_scar_query_isolation(
        self,
        BUNDLED_SCARS_DB,
        NEXTJS_FRAMEWORK_SPEC,
        NEXTJS_SCAR_SPECS,
    )

  def test_nextjs_scars_survive_upstream_sync(self) -> None:
    """Verifies SyncSyntheticScarsScript preserves all SCAR-FW-NEXTJS-* rows on an isolated copy."""
    assert_framework_scars_survive_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in NEXTJS_SCAR_SPECS),
    )

  def test_nextjs_15_version_scoped_scars_store_and_emit_applies_versions(
      self,
  ) -> None:
    """Verifies the four Next.js 15+ scars declare applies_versions in JSON, SQLite, and slim MCP output."""
    version_scoped_cases = (
        ("SCAR-FW-NEXTJS-ASYNC-0001", "nextjs 15 async params searchParams promise"),
        ("SCAR-FW-NEXTJS-NET-0001", "nextjs 15 fetch caching default force-cache"),
        ("SCAR-FW-NEXTJS-ASYNC-0002", "nextjs after api next server background task"),
        ("SCAR-FW-NEXTJS-BUILD-0001", "nextjs serverExternalPackages next config"),
    )
    fw_dir = os.path.join(SCARS_JSON_DIR, "frameworks", "nextjs")
    for scar_id, query_text in version_scoped_cases:
      with self.subTest(scar_id=scar_id):
        json_path = os.path.join(fw_dir, f"{scar_id}.json")
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.loads(handle.read())
        self.assertEqual(record.get("applies_versions"), ">=15.0.0")

        row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, scar_id)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row.get("applies_versions"), ">=15.0.0")

        resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": query_text,
                "language": "typescript",
                "framework": "nextjs",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        matched = [s for s in payload["scars"] if s["id"] == scar_id]
        self.assertEqual(len(matched), 1, payload)
        self.assertEqual(matched[0].get("applies_versions"), ">=15.0.0")


if __name__ == "__main__":
  unittest.main()

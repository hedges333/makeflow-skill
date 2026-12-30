"""Hermetic contract tests for the Node.js Layer 2 framework guide, wiring, and scars (GH-793)."""

import json
import os
import subprocess
import tempfile
import unittest
from typing import Dict, Iterable, List, Tuple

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
NODEJS_GUIDE_RELPATH = "skills/makeflow/references/frameworks/nodejs.md"
NODEJS_GUIDE_PATH = os.path.join(REPO_ROOT, NODEJS_GUIDE_RELPATH)
DOCS_FRAMEWORKS_PATH = os.path.join(REPO_ROOT, "docs", "frameworks.md")

NODEJS_FRAMEWORK_SPEC = FrameworkContractSpec(
    framework_key="nodejs",
    guide_relpath=NODEJS_GUIDE_RELPATH,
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
        "### Module Resolution, ESM, and Package Exports",
        "### Event Loop, Libuv Threadpool, and Worker Threads",
        "### Streams, Backpressure, and Buffering",
        "### HTTP Servers, Express, Fastify, and Koa Lifecycle",
        "### Outbound HTTP, Undici, TLS, and DNS",
        "### Process Lifecycle, Signals, Cluster, and Containers",
        "### Security, Permissions, and Supply Chain Hygiene",
        "### Observability, AsyncLocalStorage, and Testing",
    ),
    expected_lookup_urls=(
        "https://github.com/nodejs/node",
        "https://nodejs.org/api/",
        "https://github.com/nodejs/undici",
        "https://github.com/expressjs/express",
        "https://github.com/fastify/fastify",
        "https://github.com/koajs/koa",
        "https://github.com/eslint-community/eslint-plugin-n",
        "https://github.com/vitest-dev/vitest",
        "https://github.com/helmetjs/helmet",
        "https://github.com/pinojs/pino",
        "https://github.com/goldbergyoni/nodebestpractices",
    ),
    max_idiomatic_bullets=80,
    aliases=("node", "node.js"),
    sibling_frameworks=("react", "nextjs", "vue", "angular", "svelte"),
)


def _nodejs_scar_spec(
    scar_id: str,
    category: str,
    mf_targets: Tuple[int, ...],
    trigger_queries: Tuple[str, ...],
    *,
    expected_license: str = "MIT",
) -> ScarContractSpec:
  """Builds a canonical ``ScarContractSpec`` for a bundled Node.js framework scar."""
  return ScarContractSpec(
      scar_id=scar_id,
      category=category,
      category_slug=category.lower(),
      languages=("javascript", "typescript"),
      frameworks=("nodejs",),
      mf_targets=mf_targets,
      has_circuit_breaker=True,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=(),
      forbidden_tokens=("nodebestpractices", "goldbergyoni"),
  )


NODEJS_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-ARCH-0001",
        "ARCH",
        (15, 20, 30, 40),
        (
            "nodejs esm relative import file extension",
            "nodejs mjs directory index resolution",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-ARCH-0002",
        "ARCH",
        (15, 20, 30, 40),
        (
            "nodejs esm import meta dirname filename",
            "nodejs createRequire load commonjs json",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-BUILD-0001",
        "BUILD",
        (15, 20, 30, 40),
        (
            "nodejs 22 require esm synchronous graph",
            "nodejs commonjs load es module interop",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-DEP-0001",
        "DEP",
        (15, 20, 30, 40),
        (
            "nodejs package json conditional exports order",
            "nodejs library subpath exports types first",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-PERF-0001",
        "PERF",
        (15, 20, 30, 40),
        (
            "nodejs UV_THREADPOOL_SIZE libuv worker pool",
            "nodejs concurrent crypto scrypt pbkdf2 zlib",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-CONC-0001",
        "CONC",
        (15, 20, 30, 40),
        (
            "nodejs worker_threads reusable worker pool",
            "nodejs offload cpu bound task worker",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-ASYNC-0001",
        "ASYNC",
        (15, 20, 30, 40),
        (
            "nodejs AsyncLocalStorage request context propagation",
            "nodejs AsyncResource bind callback queue",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-PERF-0002",
        "PERF",
        (15, 20, 30, 40),
        (
            "nodejs max-old-space-size container memory limit",
            "nodejs v8 heap headroom native buffers",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-PERF-0003",
        "PERF",
        (20, 30, 40),
        (
            "nodejs buffer subarray slice arraybuffer slab",
            "nodejs buffer poolSize memory retention",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-DATA-0001",
        "DATA",
        (15, 20, 30, 40),
        (
            "nodejs StringDecoder utf8 stream chunks",
            "nodejs readable setEncoding utf8 multibyte",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-DATA-0002",
        "DATA",
        (15, 20, 30, 40),
        (
            "nodejs readable stream flowing paused mode",
            "nodejs tee stream PassThrough multiple consumers",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-WIRE-0001",
        "WIRE",
        (15, 20, 30, 40),
        (
            "nodejs stream objectMode highWaterMark sizing",
            "nodejs transform stream large json records",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-NET-0001",
        "NET",
        (15, 20, 30, 40),
        (
            "nodejs http server keepAliveTimeout headersTimeout",
            "nodejs alb nginx reverse proxy keepalive",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-NET-0002",
        "NET",
        (15, 20, 30, 40),
        (
            "nodejs express async route handler next",
            "nodejs express 4 promise forwarding middleware",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-NET-0003",
        "NET",
        (15, 20, 30, 40),
        (
            "nodejs express trust proxy hop count",
            "nodejs fastify trustProxy cidr subnet",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-API-0001",
        "API",
        (15, 20, 30, 40),
        (
            "nodejs express centralized exception middleware four arguments",
            "nodejs express next parameter arity registration",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-API-0002",
        "API",
        (15, 20, 30, 40),
        (
            "nodejs express early return res json",
            "nodejs http response res end headersSent",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-API-0003",
        "API",
        (15, 20, 30, 40),
        (
            "nodejs fastify async route handler return reply",
            "nodejs fastify reply send payload lifecycle",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-API-0004",
        "API",
        (15, 20, 30, 40),
        (
            "nodejs koa middleware await next onion",
            "nodejs koa ctx body async composition",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-NET-0004",
        "NET",
        (15, 20, 30, 40),
        (
            "nodejs fastify listen host 0.0.0.0 docker",
            "nodejs http server bind interface kubernetes",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-STATE-0001",
        "STATE",
        (15, 20, 30, 40),
        (
            "nodejs express session redis store production",
            "nodejs distributed rate limit redis cluster",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-NET-0005",
        "NET",
        (15, 20, 30, 40),
        (
            "nodejs undici agent connection pool reuse",
            "nodejs http agent keepAlive maxSockets",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-NET-0006",
        "NET",
        (20, 30, 40),
        (
            "nodejs dns lookup vs dns resolve4",
            "nodejs getaddrinfo libuv threadpool concurrency",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-SEC-0001",
        "SEC",
        (15, 20, 30, 40),
        (
            "nodejs NODE_EXTRA_CA_CERTS custom ca bundle",
            "nodejs tls certificate verification https agent",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-SYS-0001",
        "SYS",
        (15, 20, 30, 40),
        (
            "nodejs graceful shutdown sigterm sigint",
            "nodejs http server closeIdleConnections closeAllConnections",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-SYS-0002",
        "SYS",
        (15, 20, 30, 40),
        (
            "nodejs docker container pid 1 tini",
            "nodejs dockerfile entrypoint cmd node direct",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-SYS-0003",
        "SYS",
        (15, 20, 30, 40),
        (
            "nodejs process uncaughtException shutdown restart",
            "nodejs process uncaughtExceptionMonitor logging",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-SYS-0004",
        "SYS",
        (15, 20, 30, 40),
        (
            "nodejs cluster fork worker cpu scaling",
            "nodejs cluster worker exit backoff strategy",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-ENV-0001",
        "ENV",
        (15, 20, 30, 40),
        (
            "nodejs NODE_ENV production dockerfile express",
            "nodejs express view cache production mode",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-SEC-0002",
        "SEC",
        (15, 20, 30, 40),
        (
            "nodejs helmet security headers express fastify",
            "nodejs cors origin allowlist credentials",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-SEC-0003",
        "SEC",
        (15, 20, 30, 40),
        (
            "nodejs express static public dotfiles deny",
            "nodejs serve user uploads content disposition",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-SEC-0004",
        "SEC",
        (15, 20, 30, 40),
        (
            "nodejs node vm runInNewContext execution",
            "nodejs evaluate user script plugin isolation",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-SEC-0005",
        "SEC",
        (15, 20, 30, 40),
        (
            "nodejs permission model allow-fs-read allow-fs-write",
            "nodejs 20 runtime least privilege flags",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-OBS-0001",
        "OBS",
        (15, 20, 30, 40),
        (
            "nodejs pino structured json logging production",
            "nodejs logger redact authorization header cookies",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-TEST-0001",
        "TEST",
        (20, 30, 40),
        (
            "nodejs node test ephemeral port 0",
            "nodejs export express fastify app factory",
        ),
    ),
    _nodejs_scar_spec(
        "SCAR-FW-NODEJS-TEST-0002",
        "TEST",
        (20, 30, 40),
        (
            "nodejs undici MockAgent setGlobalDispatcher restore",
            "nodejs node test mock timers reset teardown",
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


class TestNodejsFrameworkGuideAndWiring(unittest.TestCase):
  """Verifies Node.js Layer 2 guide structure, registry wiring, detection, and docs (GH-793)."""

  def test_nodejs_registry_and_alias_resolution(self) -> None:
    """Verifies ontology, parent languages, FRAMEWORK_GUIDE_BY_KEY, and alias resolution."""
    assert_framework_registry_contract(
        self, NODEJS_FRAMEWORK_SPEC, plugin_root=REPO_ROOT
    )

  def test_nodejs_stack_detection_markers_and_manual_composition(self) -> None:
    """Detects nodejs from package.json and .nvmrc markers with negative isolation."""
    cases = (
        (
            "engines-node-js",
            {
                "package.json": '{"engines": {"node": ">=22.0.0"}}\n',
                "src/server.js": "export const ready = true;\n",
            },
            "javascript.md",
        ),
        (
            "dependencies-express-ts",
            {
                "package.json": '{"dependencies": {"express": "^5.0.0"}}\n',
                "src/app.ts": "export const ok: boolean = true;\n",
            },
            "typescript.md",
        ),
        (
            "dependencies-fastify-mjs",
            {
                "package.json": '{"dependencies": {"fastify": "^5.0.0"}}\n',
                "src/index.mjs": "export const ok = true;\n",
            },
            "javascript.md",
        ),
        (
            "dependencies-koa-cjs",
            {
                "package.json": '{"dependencies": {"koa": "^2.15.0"}}\n',
                "src/index.cjs": "module.exports = { ok: true };\n",
            },
            "javascript.md",
        ),
        (
            "devDependencies-types-node-ts",
            {
                "package.json": '{"devDependencies": {"@types/node": "^22.0.0"}}\n',
                "src/worker.ts": "export const worker = true;\n",
            },
            "typescript.md",
        ),
        (
            "marker-nvmrc-js",
            {
                ".nvmrc": "22\n",
                "src/cli.js": "export const cli = true;\n",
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

        self.assertEqual(result.frameworks.get("node"), (".",))
        self.assertIn(NODEJS_GUIDE_PATH, result.framework_manuals)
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
        self.assertNotIn("node", result.frameworks)
        self.assertNotIn(NODEJS_GUIDE_PATH, result.framework_manuals)

  def test_docs_frameworks_lists_nodejs_guide(self) -> None:
    """Verifies docs/frameworks.md registers Node.js with markers and guide link."""
    with open(DOCS_FRAMEWORKS_PATH, "r", encoding="utf-8") as handle:
      docs_text = handle.read()
    self.assertIn("| Node.js |", docs_text)
    self.assertIn("`nodejs`", docs_text)
    self.assertIn("engines.node", docs_text)
    self.assertIn("hono", docs_text)
    self.assertIn("@nestjs/core", docs_text)
    self.assertIn(".nvmrc", docs_text)
    self.assertIn("../skills/makeflow/references/frameworks/nodejs.md", docs_text)

  def test_nodejs_framework_guide_contract(self) -> None:
    """Verifies framework-delta sections, <=80 Simple English bullets, and lookup resources."""
    guide = assert_framework_guide_contract(
        self, NODEJS_GUIDE_PATH, NODEJS_FRAMEWORK_SPEC
    )
    self.assertIn("eslint-plugin-n", guide)
    self.assertIn("node --test", guide)
    self.assertIn("vitest", guide)
    self.assertIn("tsc --noEmit", guide)
    self.assertIn("stream.pipeline", guide)
    self.assertIn("SIGTERM", guide)
    self.assertIn("app.maxIpsCount", guide)
    self.assertIn("--experimental-permission", guide)
    self.assertIn("CC-BY-SA-4.0", guide)


class TestNodejsFrameworkScarsContract(unittest.TestCase):
  """Verifies all 36 Node.js synthetic scar JSON files and compiled SQLite rows (GH-793)."""

  def test_nodejs_json_scars_schema_provenance_and_sqlite_parity(self) -> None:
    """Verifies 24-key JSON schema, validators, SPDX provenance, zero prose bleed, and DB parity."""
    assert_framework_json_scars_contract(
        self,
        SCARS_JSON_DIR,
        NODEJS_FRAMEWORK_SPEC,
        NODEJS_SCAR_SPECS,
        db_path=BUNDLED_SCARS_DB,
        upstream_dir=SCARS_UPSTREAM_DIR,
    )

  def test_nodejs_query_isolation_and_mcp_recall(self) -> None:
    """Verifies bare-language zero leakage, sibling zero bleed, and FTS5/MCP recall."""
    assert_framework_scar_query_isolation(
        self,
        BUNDLED_SCARS_DB,
        NODEJS_FRAMEWORK_SPEC,
        NODEJS_SCAR_SPECS,
    )

  def test_nodejs_alias_framework_node_mcp_recall(self) -> None:
    """Verifies MCP workflow_query_scars(framework='node') resolves to SCAR-FW-NODEJS-*."""
    resp = mcp_server.handle_tools_call(
        1,
        "workflow_query_scars",
        {
            "dbPath": BUNDLED_SCARS_DB,
            "query": "nodejs http server keepAliveTimeout headersTimeout",
            "language": "javascript",
            "framework": "node",
            "limit": 10,
            "refreshLoaded": True,
        },
    )
    result = resp["result"]
    self.assertFalse(result.get("isError"), result)
    payload = json.loads(result["content"][0]["text"])
    self.assertIn(
        "SCAR-FW-NODEJS-NET-0001", [row["id"] for row in payload["scars"]]
    )

  def test_nodejs_scars_survive_upstream_sync(self) -> None:
    """Verifies SyncSyntheticScarsScript preserves all SCAR-FW-NODEJS-* rows on an isolated copy."""
    assert_framework_scars_survive_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in NODEJS_SCAR_SPECS),
    )

  def test_nodejs_version_scoped_scars_store_and_emit_applies_versions(
      self,
  ) -> None:
    """Verifies version-scoped Node.js scars declare applies_versions in JSON, SQLite, and MCP."""
    version_scoped_cases = (
        (
            "SCAR-FW-NODEJS-BUILD-0001",
            ">=22.12.0",
            "nodejs 22 require esm synchronous graph",
        ),
        (
            "SCAR-FW-NODEJS-SEC-0005",
            ">=20.0.0",
            "nodejs permission model allow-fs-read allow-fs-write",
        ),
    )
    fw_dir = os.path.join(SCARS_JSON_DIR, "frameworks", "nodejs")
    for scar_id, expected_ver, query_text in version_scoped_cases:
      with self.subTest(scar_id=scar_id):
        json_path = os.path.join(fw_dir, f"{scar_id}.json")
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.loads(handle.read())
        self.assertEqual(record.get("applies_versions"), expected_ver)

        row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, scar_id)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row.get("applies_versions"), expected_ver)

        resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": query_text,
                "language": "typescript",
                "framework": "nodejs",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        matched = [s for s in payload["scars"] if s["id"] == scar_id]
        self.assertEqual(len(matched), 1, payload)
        self.assertEqual(matched[0].get("applies_versions"), expected_ver)

  def test_nodejs_koa_proxy_and_permission_flag_accuracy(self) -> None:
    """Verifies Koa maxIpsCount proxy guidance and Node 20 vs 22.13+ permission flags."""
    proxy_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-FW-NODEJS-NET-0003"
    )
    self.assertIsNotNone(proxy_row)
    assert proxy_row is not None
    self.assertIn("app.maxIpsCount", proxy_row["reflex"])
    self.assertIn("app.proxy = true", proxy_row["reflex"])
    self.assertIn("trustProxy", proxy_row["reflex"])

    perm_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-FW-NODEJS-SEC-0005"
    )
    self.assertIsNotNone(perm_row)
    assert perm_row is not None
    self.assertIn("--experimental-permission", perm_row["reflex"])
    self.assertIn("--permission", perm_row["reflex"])


if __name__ == "__main__":
  unittest.main()

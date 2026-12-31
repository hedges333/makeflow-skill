"""Hermetic contract tests for the FastAPI Layer 2 framework guide, wiring, and scars (GH-797)."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from typing import Dict, Iterable, List, Optional, Tuple
from unittest import mock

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
FASTAPI_GUIDE_RELPATH = "skills/makeflow/references/frameworks/fastapi.md"
FASTAPI_GUIDE_PATH = os.path.join(REPO_ROOT, FASTAPI_GUIDE_RELPATH)
DOCS_FRAMEWORKS_PATH = os.path.join(REPO_ROOT, "docs", "frameworks.md")

FASTAPI_FRAMEWORK_SPEC = FrameworkContractSpec(
    framework_key="fastapi",
    guide_relpath=FASTAPI_GUIDE_RELPATH,
    parent_languages=("python",),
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
        "### Async Event Loop, Threadpool, and Lifespan",
        "### Routing, Request Parsing, and Response Models",
        "### Dependency Injection and Yield Lifecycle",
        "### Pydantic v2 Schemas, Validation, and Settings",
        "### Middleware, CORS, Proxies, and Error Handling",
        "### Security, Authentication, and Upload Safety",
        "### Background Tasks, Streaming, and WebSockets",
        "### Uvicorn Deployment, Concurrency, and Testing",
    ),
    expected_lookup_urls=(
        "https://github.com/fastapi/fastapi",
        "https://fastapi.tiangolo.com/",
        "https://github.com/Kludex/starlette",
        "https://github.com/pydantic/pydantic",
        "https://github.com/pydantic/pydantic-settings",
        "https://github.com/Kludex/uvicorn",
        "https://github.com/encode/httpx",
        "https://github.com/pytest-dev/pytest-asyncio",
        "https://github.com/astral-sh/ruff",
        "https://github.com/zhanymkanov/fastapi-best-practices",
    ),
    max_idiomatic_bullets=80,
    aliases=(),
    sibling_frameworks=("django", "sqlalchemy", "pytorch", "pandas", "nodejs", "react"),
)


def _fastapi_scar_spec(
    scar_id: str,
    category: str,
    mf_targets: Tuple[int, ...],
    trigger_queries: Tuple[str, ...],
    *,
    expected_license: str = "MIT",
    expected_lifecycle: str = "active",
    expected_enforced_by: Optional[str] = None,
) -> ScarContractSpec:
  """Builds a canonical ``ScarContractSpec`` for a bundled FastAPI framework scar."""
  return ScarContractSpec(
      scar_id=scar_id,
      category=category,
      category_slug=category.lower(),
      languages=("python",),
      frameworks=("fastapi",),
      mf_targets=mf_targets,
      has_circuit_breaker=True,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license=expected_license,
      require_reference=True,
      exclude_categories=(),
      forbidden_tokens=("zhanymkanov", "fastapi-best-practices"),
      expected_lifecycle=expected_lifecycle,
      expected_enforced_by=expected_enforced_by,
  )


FASTAPI_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-ASYNC-0001",
        "ASYNC",
        (15, 20, 30, 40),
        (
            "fastapi async def endpoint database query",
            "fastapi def vs async def concurrency",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-ASYNC-0002",
        "ASYNC",
        (15, 20, 30, 40),
        (
            "fastapi def endpoint anyio threadpool",
            "starlette current_default_thread_limiter total_tokens",
        ),
        expected_license="BSD-3-Clause",
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-ASYNC-0003",
        "ASYNC",
        (15, 20, 30, 40),
        (
            "fastapi async def dependency injection",
            "fastapi depends callable sync vs async",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-ASYNC-0004",
        "ASYNC",
        (15, 20, 30, 40),
        (
            "fastapi multi worker shared state",
            "fastapi uvicorn workers in memory cache",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-PERF-0001",
        "PERF",
        (15, 20, 30, 40),
        (
            "fastapi httpx AsyncClient lifespan reuse",
            "fastapi outbound http client connection pool",
        ),
        expected_license="BSD-3-Clause",
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-PERF-0002",
        "PERF",
        (15, 20, 30, 40),
        (
            "fastapi custom asgi middleware class",
            "starlette BaseHTTPMiddleware streaming response",
        ),
        expected_license="BSD-3-Clause",
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-API-0001",
        "API",
        (15, 20, 30, 40),
        (
            "fastapi lifespan async context manager",
            "fastapi on_event migration lifespan",
        ),
        expected_lifecycle="automated",
        expected_enforced_by=(
            "semgrep:skills/makeflow/data/rules/frameworks/fastapi/"
            "SCAR-FW-FASTAPI-API-0001.yaml"
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-API-0002",
        "API",
        (15, 20, 30, 40),
        (
            "fastapi path parameters route ordering",
            "fastapi static route users me user_id",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-API-0003",
        "API",
        (15, 20, 30, 40),
        (
            "fastapi status code 204 no content",
            "fastapi delete endpoint empty response",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-API-0004",
        "API",
        (15, 20, 30, 40),
        (
            "fastapi redirect_slashes 307 redirect",
            "fastapi apirouter prefix empty path",
        ),
        expected_license="BSD-3-Clause",
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-API-0005",
        "API",
        (15, 20, 30, 40),
        (
            "fastapi uploadfile with pydantic metadata",
            "fastapi multipart form data json payload",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-API-0006",
        "API",
        (15, 20, 30, 40),
        (
            "fastapi custom response headers status code",
            "fastapi JSONResponse response_model validation",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-ARCH-0001",
        "ARCH",
        (15, 20, 30, 40),
        (
            "fastapi bigger applications apirouter structure",
            "fastapi create_app factory include_router",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-ERR-0001",
        "ERR",
        (20, 30, 40),
        (
            "fastapi dependencies with yield cleanup",
            "fastapi HTTPException dependency teardown",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-ERR-0002",
        "ERR",
        (15, 20, 30, 40),
        (
            "fastapi exception_handler RequestValidationError custom",
            "fastapi cors headers 500 response middleware",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-DEP-0001",
        "DEP",
        (15, 20, 30, 40),
        (
            "fastapi background tasks database session",
            "fastapi yield dependency background tasks order",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-DEP-0002",
        "DEP",
        (15, 20, 30, 40),
        (
            "fastapi depends use_cache false",
            "fastapi sub dependencies request caching",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-DEP-0003",
        "DEP",
        (15, 20, 30, 40),
        (
            "fastapi class dependency callable instance",
            "fastapi parameterized dependency __call__",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-STATE-0001",
        "STATE",
        (15, 20, 30, 40),
        (
            "fastapi app state typed dependency getter",
            "starlette lifespan state dictionary yield",
        ),
        expected_license="BSD-3-Clause",
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-SCHEMA-0001",
        "SCHEMA",
        (15, 20, 30, 40),
        (
            "fastapi pydantic v2 model_config ConfigDict",
            "fastapi pydantic v2 model_validate model_dump",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-SCHEMA-0002",
        "SCHEMA",
        (15, 20, 30, 40),
        (
            "fastapi response_model output schema filtering",
            "fastapi separate request and response schemas",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-DATA-0001",
        "DATA",
        (15, 20, 30, 40),
        (
            "fastapi sqlalchemy async from_attributes serialization",
            "fastapi selectinload joinedload response schema",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-DATA-0002",
        "DATA",
        (15, 20, 30, 40),
        (
            "fastapi patch endpoint partial update",
            "fastapi pydantic model_dump exclude_unset",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-ENV-0001",
        "ENV",
        (15, 20, 30, 40),
        (
            "fastapi pydantic_settings BaseSettings lru_cache",
            "fastapi get_settings depends config",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-SEC-0001",
        "SEC",
        (15, 20, 30, 40),
        (
            "fastapi CORSMiddleware allow_origins allow_credentials",
            "starlette CORSMiddleware static origin allowlist",
        ),
        expected_lifecycle="automated",
        expected_enforced_by=(
            "semgrep:skills/makeflow/data/rules/frameworks/fastapi/"
            "SCAR-FW-FASTAPI-SEC-0001.yaml"
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-SEC-0002",
        "SEC",
        (15, 20, 30, 40),
        (
            "fastapi UploadFile chunked read streaming",
            "fastapi file upload size limit 413",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-SEC-0003",
        "SEC",
        (15, 20, 30, 40),
        (
            "fastapi uvicorn proxy-headers forwarded-allow-ips",
            "starlette TrustedHostMiddleware allowed_hosts",
        ),
        expected_license="BSD-3-Clause",
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-SEC-0004",
        "SEC",
        (15, 20, 30, 40),
        (
            "fastapi disable docs_url redoc_url openapi_url",
            "fastapi production swagger ui configuration",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-AUTH-0001",
        "AUTH",
        (15, 20, 30, 40),
        (
            "fastapi oauth2 bearer jwt decode algorithms",
            "fastapi jwt audience issuer expiration verification",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-AUTH-0002",
        "AUTH",
        (15, 20, 30, 40),
        (
            "fastapi Security SecurityScopes oauth2 scopes",
            "fastapi enforce oauth2 permissions route",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-WIRE-0001",
        "WIRE",
        (15, 20, 30, 40),
        (
            "fastapi websocket connection manager cleanup",
            "fastapi WebSocketDisconnect receive_text loop",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-NET-0001",
        "NET",
        (15, 20, 30, 40),
        (
            "fastapi BackgroundTasks durable job queue",
            "fastapi celery arq dramatiq vs BackgroundTasks",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-SYS-0001",
        "SYS",
        (15, 20, 30, 40),
        (
            "fastapi uvicorn production workers dockerfile",
            "fastapi run vs fastapi dev deployment",
        ),
        expected_license="BSD-3-Clause",
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-SYS-0002",
        "SYS",
        (15, 20, 30, 40),
        (
            "fastapi behind reverse proxy root_path",
            "fastapi uvicorn --root-path subpath",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-TEST-0001",
        "TEST",
        (20, 30, 40),
        (
            "fastapi TestClient with context manager lifespan",
            "fastapi httpx AsyncClient ASGITransport testing",
        ),
    ),
    _fastapi_scar_spec(
        "SCAR-FW-FASTAPI-TEST-0002",
        "TEST",
        (20, 30, 40),
        (
            "fastapi app dependency_overrides clear teardown",
            "fastapi pytest fixture override auth dependency",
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


class TestFastapiFrameworkGuideAndWiring(unittest.TestCase):
  """Verifies FastAPI Layer 2 guide structure, registry wiring, detection, and docs (GH-797)."""

  def test_fastapi_registry_and_alias_resolution(self) -> None:
    """Verifies ontology, parent languages, FRAMEWORK_GUIDE_BY_KEY, and manual resolution."""
    assert_framework_registry_contract(
        self, FASTAPI_FRAMEWORK_SPEC, plugin_root=REPO_ROOT
    )

  def test_fastapi_stack_detection_markers_and_manual_composition(self) -> None:
    """Detects fastapi from pyproject.toml and requirements*.txt with negative isolation."""
    cases = (
        (
            "pyproject-fastapi",
            {
                "pyproject.toml": '[project]\nname = "api"\ndependencies = ["fastapi>=0.115.0"]\n',
                "src/api/main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
            },
        ),
        (
            "pyproject-fastapi-slim",
            {
                "pyproject.toml": '[project]\nname = "api"\ndependencies = ["fastapi-slim>=0.115.0"]\n',
                "src/api/main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
            },
        ),
        (
            "poetry-fastapi",
            {
                "pyproject.toml": '[tool.poetry.dependencies]\npython = "^3.12"\nfastapi = "^0.115.0"\n',
                "app/main.py": "app = None\n",
            },
        ),
        (
            "requirements-fastapi",
            {
                "requirements.txt": "fastapi[standard]==0.115.0\nuvicorn>=0.30.0\n",
                "main.py": "app = None\n",
            },
        ),
        (
            "requirements-prod-fastapi-slim",
            {
                "requirements-prod.txt": "fastapi-slim>=0.115\nstarlette>=0.38\n",
                "main.py": "app = None\n",
            },
        ),
    )
    for label, file_map in cases:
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

        self.assertEqual(result.frameworks.get("fastapi"), (".",))
        self.assertIn(FASTAPI_GUIDE_PATH, result.framework_manuals)
        self.assertTrue(
            any(path.endswith("python.md") for path in result.polyglot_manuals),
            f"Expected python.md in {result.polyglot_manuals}",
        )

    negative_cases = (
        (
            "plain-python-negative-control",
            {
                "pyproject.toml": '[project]\nname = "cli"\ndependencies = ["httpx>=0.27"]\n',
                "src/cli.py": "def main():\n    return 0\n",
            },
        ),
        (
            "django-uvicorn-negative-control",
            {
                "pyproject.toml": '[project]\nname = "web"\ndependencies = ["django>=5.0", "uvicorn>=0.30"]\n',
                "manage.py": "pass\n",
            },
        ),
        (
            "standalone-starlette-negative-control",
            {
                "requirements.txt": "starlette>=0.38.0\nuvicorn>=0.30.0\n",
                "app.py": "app = None\n",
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
        self.assertNotIn("fastapi", result.frameworks)
        self.assertNotIn(FASTAPI_GUIDE_PATH, result.framework_manuals)

  def test_docs_frameworks_lists_fastapi_guide(self) -> None:
    """Verifies docs/frameworks.md registers FastAPI with markers and guide link."""
    with open(DOCS_FRAMEWORKS_PATH, "r", encoding="utf-8") as handle:
      docs_text = handle.read()
    self.assertIn("| FastAPI |", docs_text)
    self.assertIn("`fastapi`", docs_text)
    self.assertIn("fastapi-slim", docs_text)
    self.assertIn("../skills/makeflow/references/frameworks/fastapi.md", docs_text)

  def test_fastapi_framework_guide_contract(self) -> None:
    """Verifies framework-delta sections, <=80 Simple English bullets, and lookup resources."""
    guide = assert_framework_guide_contract(
        self, FASTAPI_GUIDE_PATH, FASTAPI_FRAMEWORK_SPEC
    )
    self.assertIn("lifespan", guide)
    self.assertIn("response_model", guide)
    self.assertIn("ConfigDict", guide)
    self.assertIn("httpx.AsyncClient", guide)
    self.assertIn("ASGITransport", guide)
    self.assertIn("dependency_overrides", guide)
    self.assertIn("CORSMiddleware", guide)
    self.assertIn("anyio", guide)
    self.assertIn("All-Rights-Reserved", guide)


class TestFastapiFrameworkScarsContract(unittest.TestCase):
  """Verifies all 36 FastAPI synthetic scar JSON files and compiled SQLite rows (GH-797)."""

  def test_fastapi_json_scars_schema_provenance_and_sqlite_parity(self) -> None:
    """Verifies 24-key JSON schema, validators, SPDX provenance, zero prose bleed, and DB parity."""
    assert_framework_json_scars_contract(
        self,
        SCARS_JSON_DIR,
        FASTAPI_FRAMEWORK_SPEC,
        FASTAPI_SCAR_SPECS,
        db_path=BUNDLED_SCARS_DB,
        upstream_dir=SCARS_UPSTREAM_DIR,
    )

  def test_fastapi_query_isolation_and_mcp_recall(self) -> None:
    """Verifies bare-language zero leakage, sibling zero bleed, and FTS5/MCP recall."""
    assert_framework_scar_query_isolation(
        self,
        BUNDLED_SCARS_DB,
        FASTAPI_FRAMEWORK_SPEC,
        FASTAPI_SCAR_SPECS,
    )

  def test_fastapi_scars_survive_upstream_sync(self) -> None:
    """Verifies SyncSyntheticScarsScript preserves all SCAR-FW-FASTAPI-* rows on an isolated copy."""
    assert_framework_scars_survive_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in FASTAPI_SCAR_SPECS),
    )

  def test_fastapi_version_scoped_scars_store_and_emit_applies_versions(
      self,
  ) -> None:
    """Verifies version-scoped FastAPI scars declare applies_versions in JSON, SQLite, and MCP."""
    version_scoped_cases = (
        (
            "SCAR-FW-FASTAPI-API-0001",
            ">=0.93.0",
            "fastapi lifespan async context manager",
            True,
        ),
        (
            "SCAR-FW-FASTAPI-SCHEMA-0001",
            ">=0.100.0",
            "fastapi pydantic v2 model_config ConfigDict",
            False,
        ),
        (
            "SCAR-FW-FASTAPI-DEP-0001",
            ">=0.106.0",
            "fastapi background tasks database session",
            False,
        ),
        (
            "SCAR-FW-FASTAPI-ERR-0001",
            ">=0.106.0",
            "fastapi dependencies with yield cleanup",
            False,
        ),
    )
    fw_dir = os.path.join(SCARS_JSON_DIR, "frameworks", "fastapi")
    for scar_id, expected_ver, query_text, needs_fallback in version_scoped_cases:
      with self.subTest(scar_id=scar_id):
        json_path = os.path.join(fw_dir, f"{scar_id}.json")
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.loads(handle.read())
        self.assertEqual(record.get("applies_versions"), expected_ver)

        row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, scar_id)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row.get("applies_versions"), expected_ver)

        env_patch = {"MAKEFLOW_FORCE_NO_SEMGREP": "1"} if needs_fallback else {}
        with mock.patch.dict(os.environ, env_patch, clear=False):
          resp = mcp_server.handle_tools_call(
              1,
              "workflow_query_scars",
              {
                  "dbPath": BUNDLED_SCARS_DB,
                  "query": query_text,
                  "language": "python",
                  "framework": "fastapi",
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


class TestFastapiSemgrepRules(unittest.TestCase):
  """Verifies bundled MIT FastAPI Semgrep rules, validation, and offline fixture scans (GH-797)."""

  def test_fastapi_semgrep_rules_validate_cleanly(self) -> None:
    """Bundled FastAPI Semgrep rules pass validate_semgrep_rules and strict CLI checks."""
    from lib.guards.semgrep_guard import SemgrepCheckScript
    from lib.guards.semgrep_rules import (
        DEFAULT_RULES_DIR,
        PACK_NON_RULE_DIRS,
        detect_yaml_parser,
        discover_semgrep_rule_files,
        validate_semgrep_rules,
    )
    from lib.signal_trap import SignalTrap

    expected_rules = (
        "frameworks/fastapi/SCAR-FW-FASTAPI-API-0001.yaml",
        "frameworks/fastapi/SCAR-FW-FASTAPI-SEC-0001.yaml",
    )
    rel_files = {
        os.path.relpath(path, DEFAULT_RULES_DIR).replace(os.sep, "/")
        for path in discover_semgrep_rule_files(
            DEFAULT_RULES_DIR, exclude_dirs=PACK_NON_RULE_DIRS
        )
    }
    for rel_rule in expected_rules:
      self.assertIn(rel_rule, rel_files)

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")
    self.addCleanup(SignalTrap.reset_instance)

    val_res = validate_semgrep_rules(
        rules_dir=DEFAULT_RULES_DIR, repo_root=REPO_ROOT
    )
    self.assertTrue(val_res.ok, val_res.errors)
    fw_summaries = {s.scar_id: s for s in val_res.rules if s.framework == "fastapi"}
    self.assertIn("SCAR-FW-FASTAPI-API-0001", fw_summaries)
    self.assertIn("SCAR-FW-FASTAPI-SEC-0001", fw_summaries)

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    exit_code = SemgrepCheckScript().execute(
        ["--repo-root", REPO_ROOT, "--validate-rules", "--strict"],
        stdout=out_buf,
        stderr=err_buf,
    )
    self.assertEqual(exit_code, 0, f"{out_buf.getvalue()}\n{err_buf.getvalue()}")

  def test_offline_fastapi_semgrep_positive_and_negative_fixtures(self) -> None:
    """Offline Semgrep flags positive FastAPI traps, passes clean code, and isolates plain repos."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.guards.semgrep_rules import DEFAULT_RULES_DIR
    from lib.optional_tools import find_optional_tool
    from lib.signal_trap import SignalTrap

    live_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
    if live_semgrep is None:
      self.skipTest("semgrep not installed on host or in .venv/bin")
    self.addCleanup(SignalTrap.reset_instance)

    pos_fixture = os.path.join(
        DEFAULT_RULES_DIR,
        "frameworks",
        "fastapi",
        "fixtures",
        "positive_fastapi_traps.py",
    )
    neg_fixture = os.path.join(
        DEFAULT_RULES_DIR,
        "frameworks",
        "fastapi",
        "fixtures",
        "negative_fastapi_clean.py",
    )
    self.assertTrue(os.path.isfile(pos_fixture), f"Missing fixture: {pos_fixture}")
    self.assertTrue(os.path.isfile(neg_fixture), f"Missing fixture: {neg_fixture}")

    with tempfile.TemporaryDirectory() as lock_tmp:
      pos_res = run_semgrep_scan(
          [pos_fixture],
          repo_root=REPO_ROOT,
          rules_dir=DEFAULT_RULES_DIR,
          frameworks=("fastapi",),
          semgrep_path=live_semgrep,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_tmp,
      )
      self.assertEqual(pos_res.status, "VIOLATIONS", pos_res.to_dict())
      found_ids = {f.scar_id for f in pos_res.findings}
      self.assertIn("SCAR-FW-FASTAPI-API-0001", found_ids)
      self.assertIn("SCAR-FW-FASTAPI-SEC-0001", found_ids)
      api_matches = [
          f for f in pos_res.findings if f.scar_id == "SCAR-FW-FASTAPI-API-0001"
      ]
      sec_matches = [
          f for f in pos_res.findings if f.scar_id == "SCAR-FW-FASTAPI-SEC-0001"
      ]
      self.assertGreaterEqual(len(api_matches), 2, pos_res.to_dict())
      self.assertGreaterEqual(len(sec_matches), 3, pos_res.to_dict())

      neg_res = run_semgrep_scan(
          [neg_fixture],
          repo_root=REPO_ROOT,
          rules_dir=DEFAULT_RULES_DIR,
          frameworks=("fastapi",),
          semgrep_path=live_semgrep,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_tmp,
      )
      self.assertEqual(neg_res.status, "PASSED", neg_res.to_dict())
      self.assertEqual(neg_res.findings, ())

      plain_res = run_semgrep_scan(
          [pos_fixture],
          repo_root=REPO_ROOT,
          rules_dir=DEFAULT_RULES_DIR,
          frameworks=(),
          semgrep_path=live_semgrep,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_tmp,
      )
      self.assertEqual(plain_res.status, "PASSED", plain_res.to_dict())
      self.assertEqual(plain_res.findings, ())


if __name__ == "__main__":
  unittest.main()

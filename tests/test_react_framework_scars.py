"""Hermetic contract tests for the React Layer 2 framework guide, wiring, and scars (GH-788)."""

import json
import os
import subprocess
import tempfile
import unittest
from typing import Dict, Iterable, List, Optional, Tuple

import mcp.server as mcp_server
from lib.repo_tree import RepoTreeCollector
from lib.stack_detect import StackDetector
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
REACT_GUIDE_RELPATH = "skills/makeflow/references/frameworks/react.md"
REACT_GUIDE_PATH = os.path.join(REPO_ROOT, REACT_GUIDE_RELPATH)
DOCS_FRAMEWORKS_PATH = os.path.join(REPO_ROOT, "docs", "frameworks.md")

REACT_FRAMEWORK_SPEC = FrameworkContractSpec(
    framework_key="react",
    guide_relpath=REACT_GUIDE_RELPATH,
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
        "### State, Purity, and Derived Data",
        "### Effects, Subscriptions, and Async Flows",
        "### Keys, Reconciliation, and DOM Boundaries",
        "### Performance, Context, and Concurrent UI",
        "### Server Rendering and Hydration Safety",
        "### Security, Accessibility, and Forms",
        "### Testing With React Testing Library",
        "### TypeScript Integration",
    ),
    expected_lookup_urls=(
        "https://github.com/facebook/react",
        "https://github.com/facebook/react/tree/main/packages/eslint-plugin-react-hooks",
        "https://testing-library.com/docs/react-testing-library/intro/",
        "https://github.com/jsx-eslint/eslint-plugin-react",
        "https://github.com/jsx-eslint/eslint-plugin-jsx-a11y",
        "https://github.com/typescript-cheatsheets/react",
        "https://react.dev/reference/react",
    ),
    max_idiomatic_bullets=80,
    aliases=("react.js", "reactjs"),
    sibling_frameworks=("nextjs", "vue", "angular", "svelte"),
)


def _react_scar_spec(
    scar_id: str,
    category: str,
    mf_targets: Tuple[int, ...],
    trigger_queries: Tuple[str, ...],
    *,
    expected_lifecycle: str = "active",
    expected_enforced_by: Optional[str] = None,
) -> ScarContractSpec:
  """Builds a canonical ``ScarContractSpec`` for a bundled React framework scar."""
  return ScarContractSpec(
      scar_id=scar_id,
      category=category,
      category_slug=category.lower(),
      languages=("javascript", "typescript"),
      frameworks=("react",),
      mf_targets=mf_targets,
      has_circuit_breaker=True,
      trigger_queries=trigger_queries,
      source="makeflow",
      expected_license="MIT",
      expected_lifecycle=expected_lifecycle,
      expected_enforced_by=expected_enforced_by,
      require_reference=True,
      exclude_categories=(),
      forbidden_tokens=("react.dev",),
  )


REACT_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    _react_scar_spec(
        "SCAR-FW-REACT-STATE-0001",
        "STATE",
        (20, 30, 40),
        ("react useState functional updater", "setState previous state callback"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-STATE-0002",
        "STATE",
        (20, 30, 40),
        ("react useState update array item", "immutable reducer transition react"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-STATE-0003",
        "STATE",
        (15, 20, 30, 40),
        ("react derived state from props", "reset child state on prop change"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-STATE-0004",
        "STATE",
        (20, 30, 40),
        ("react useState lazy initializer", "useState initial value from localStorage"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-STATE-0005",
        "STATE",
        (20, 30, 40),
        ("react setInterval useEffect state", "websocket listener useEffect react"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-STATE-0006",
        "STATE",
        (20, 30, 40),
        ("react controlled input value prop", "react uncontrolled defaultValue form"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-STATE-0007",
        "STATE",
        (15, 20, 30, 40),
        ("react useSyncExternalStore subscribe", "react window matchMedia hook"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-STATE-0008",
        "STATE",
        (20, 30, 40),
        ("react useRef current render", "useRef vs useState react"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-ASYNC-0001",
        "ASYNC",
        (20, 30, 40),
        ("AbortController useEffect cleanup", "cancel previous fetch react hook"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-ASYNC-0002",
        "ASYNC",
        (20, 30, 40),
        ("ResizeObserver useEffect react", "clearInterval useEffect unmount"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-ASYNC-0003",
        "ASYNC",
        (20, 30, 40),
        ("async await inside useEffect", "promise returned from useEffect"),
        expected_lifecycle="automated",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-ASYNC-0004",
        "ASYNC",
        (15, 20, 30, 40),
        ("react form submit POST request", "react event handler vs useEffect"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-ASYNC-0005",
        "ASYNC",
        (20, 30, 40),
        ("react useTransition async action", "react useActionState form pending"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-UI-0001",
        "UI",
        (20, 30, 40),
        ("sortable editable list react", "filterable table rows react key"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-UI-0002",
        "UI",
        (15, 20, 30, 40),
        ("nested component inside parent react", "hoist child component module scope"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-UI-0003",
        "UI",
        (15, 20, 30, 40),
        ("react integrate d3 chartjs leaflet", "imperative dom library react ref"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-UI-0004",
        "UI",
        (20, 30, 40),
        ("items length logical and jsx", "jsx ternary vs logical and"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-UI-0005",
        "UI",
        (20, 30, 40),
        ("crypto randomUUID react list item", "generate unique key for jsx list"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-UI-0006",
        "UI",
        (20, 30, 40),
        ("react createPortal modal events", "nested form inside react portal"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-ARCH-0001",
        "ARCH",
        (15, 20, 30, 40),
        ("early return before useEffect react", "rules of hooks fiber call order"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-ARCH-0002",
        "ARCH",
        (15, 20, 30, 40),
        ("react useEffect dependency array object", "default object prop useEffect react"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-ERR-0001",
        "ERR",
        (15, 20, 30, 40),
        ("componentDidCatch render recovery react", "route level fallback ui react"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-PERF-0001",
        "PERF",
        (15, 20, 30, 40),
        ("react context provider value useMemo", "split state and dispatch context"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-PERF-0002",
        "PERF",
        (20, 30, 40),
        ("react memo shallow prop comparison", "useCallback prop for memoized child"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-PERF-0003",
        "PERF",
        (15, 20, 30, 40),
        ("react large list virtualization windowing", "react useDeferredValue search filter"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-SSR-0001",
        "SSR",
        (15, 20, 30, 40),
        ("react ssr hydrateRoot initial render", "read localStorage in ssr react"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-SSR-0002",
        "SSR",
        (20, 30, 40),
        ("react ssr table tbody nesting", "useLayoutEffect server rendering react"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-SEC-0001",
        "SEC",
        (15, 20, 30, 40),
        ("dangerouslySetInnerHTML DOMPurify react", "react render markdown html safely"),
        expected_lifecycle="hybrid",
        expected_enforced_by="semgrep:skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-SEC-0001.yaml",
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-SEC-0002",
        "SEC",
        (15, 20, 30, 40),
        ("react dynamic anchor href url", "jsx formAction dynamic url"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-SEC-0003",
        "SEC",
        (15, 20, 30, 40),
        ("jsx props spreading host element", "cms json component props react"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-A11Y-0001",
        "A11Y",
        (20, 30, 40),
        ("react clickable card component", "icon action button jsx accessibility"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-A11Y-0002",
        "A11Y",
        (20, 30, 40),
        ("react useId form label htmlFor", "accessible modal dialog focus react"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-TEST-0001",
        "TEST",
        (20, 30, 40),
        ("react testing library getByRole", "testing library userEvent setup await"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-TEST-0002",
        "TEST",
        (20, 30, 40),
        ("react testing library fake timers", "userEvent setup advanceTimers vitest jest"),
    ),
    _react_scar_spec(
        "SCAR-FW-REACT-TYPE-0001",
        "TYPE",
        (20, 30, 40),
        ("react ChangeEvent FormEvent handler type", "useRef HTMLInputElement null typescript"),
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


class TestReactFrameworkGuideAndWiring(unittest.TestCase):
  """Verifies React Layer 2 guide structure, registry wiring, detection, and docs (GH-788)."""

  def test_react_registry_and_alias_resolution(self) -> None:
    """Verifies ontology, parent languages, FRAMEWORK_GUIDE_BY_KEY, and alias resolution."""
    assert_framework_registry_contract(
        self, REACT_FRAMEWORK_SPEC, plugin_root=REPO_ROOT
    )

  def test_react_stack_detection_markers_and_manual_composition(self) -> None:
    """Detects react across dependencies, devDependencies, and peerDependencies with negative isolation."""
    cases = (
        (
            "dependencies-react",
            '{"dependencies": {"react": "^19.0.0"}}\n',
            "src/App.tsx",
            "export function App() { return <main>Hi</main>; }\n",
            "typescript.md",
        ),
        (
            "dependencies-react-dom",
            '{"dependencies": {"react-dom": "^18.3.0"}}\n',
            "src/index.jsx",
            "export const root = true;\n",
            "javascript.md",
        ),
        (
            "devDependencies-react",
            '{"devDependencies": {"react": "^18.3.0"}}\n',
            "src/widget.tsx",
            "export const Widget = () => <div />;\n",
            "typescript.md",
        ),
        (
            "peerDependencies-react-dom",
            '{"peerDependencies": {"react-dom": ">=18.0.0"}}\n',
            "src/mount.js",
            "export function mount() { return true; }\n",
            "javascript.md",
        ),
    )
    for label, pkg_json, src_rel, src_body, expected_lang_guide in cases:
      with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp_dir:
        files = _write_temp_files(
            tmp_dir,
            {
                "package.json": pkg_json,
                src_rel: src_body,
            },
        )
        collector = RepoTreeCollector(
            tmp_dir, runner=_fake_runner_for_files(files)
        )
        result = StackDetector(
            tmp_dir,
            collector=collector,
            plugin_root=REPO_ROOT,
            pack_discoverer=lambda **_: (),
        ).detect()

        self.assertEqual(result.frameworks.get("react"), (".",))
        self.assertIn(REACT_GUIDE_PATH, result.framework_manuals)
        self.assertTrue(
            any(
                path.endswith(expected_lang_guide)
                for path in result.polyglot_manuals
            ),
            f"Expected {expected_lang_guide} in {result.polyglot_manuals}",
        )

    with self.subTest(case="non-react-negative-control"), tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_temp_files(
          tmp_dir,
          {
              "package.json": '{"dependencies": {"lodash": "^4.17.21"}}\n',
              "src/index.js": "export const ok = true;\n",
          },
      )
      collector = RepoTreeCollector(
          tmp_dir, runner=_fake_runner_for_files(files)
      )
      result = StackDetector(
          tmp_dir,
          collector=collector,
          plugin_root=REPO_ROOT,
          pack_discoverer=lambda **_: (),
      ).detect()
      self.assertNotIn("react", result.frameworks)
      self.assertNotIn(REACT_GUIDE_PATH, result.framework_manuals)

  def test_docs_frameworks_lists_react_guide(self) -> None:
    """Verifies docs/frameworks.md registers React and removes the empty placeholder."""
    with open(DOCS_FRAMEWORKS_PATH, "r", encoding="utf-8") as handle:
      docs_text = handle.read()
    self.assertNotIn("*(None registered yet)*", docs_text)
    self.assertIn("`react`", docs_text)
    self.assertIn("react-dom", docs_text)
    self.assertIn("../skills/makeflow/references/frameworks/react.md", docs_text)

  def test_react_framework_guide_contract(self) -> None:
    """Verifies framework-delta sections, <=80 Simple English bullets, and lookup resources."""
    guide = assert_framework_guide_contract(
        self, REACT_GUIDE_PATH, REACT_FRAMEWORK_SPEC
    )
    self.assertIn("CC-BY-4.0", guide)
    self.assertIn("eslint-plugin-react-hooks", guide)
    self.assertIn("@testing-library/react", guide)


class TestReactFrameworkScarsContract(unittest.TestCase):
  """Verifies all 35 React synthetic scar JSON files and compiled SQLite rows (GH-788)."""

  def test_react_json_scars_schema_provenance_and_sqlite_parity(self) -> None:
    """Verifies 24-key JSON schema, validators, MIT provenance, zero prose bleed, and DB parity."""
    assert_framework_json_scars_contract(
        self,
        SCARS_JSON_DIR,
        REACT_FRAMEWORK_SPEC,
        REACT_SCAR_SPECS,
        db_path=BUNDLED_SCARS_DB,
        upstream_dir=SCARS_UPSTREAM_DIR,
    )

  def test_react_query_isolation_and_mcp_recall(self) -> None:
    """Verifies bare-language zero leakage, sibling zero bleed, and FTS5/MCP recall."""
    assert_framework_scar_query_isolation(
        self,
        BUNDLED_SCARS_DB,
        REACT_FRAMEWORK_SPEC,
        REACT_SCAR_SPECS,
    )

  def test_react_scars_survive_upstream_sync(self) -> None:
    """Verifies SyncSyntheticScarsScript preserves all SCAR-FW-REACT-* rows on an isolated copy."""
    assert_framework_scars_survive_sync(
        self,
        BUNDLED_SCARS_DB,
        tuple(spec.scar_id for spec in REACT_SCAR_SPECS),
    )

  def test_react_18_version_scoped_scars_store_and_emit_applies_versions(
      self,
  ) -> None:
    """Verifies the five React 18+ scars declare applies_versions in JSON, SQLite, and slim MCP output."""
    version_scoped_cases = (
        ("SCAR-FW-REACT-STATE-0007", "react useSyncExternalStore subscribe"),
        ("SCAR-FW-REACT-ASYNC-0005", "react useTransition async action"),
        ("SCAR-FW-REACT-PERF-0003", "react useDeferredValue search filter"),
        ("SCAR-FW-REACT-A11Y-0002", "react useId form label htmlFor"),
        ("SCAR-FW-REACT-TYPE-0001", "useRef HTMLInputElement null typescript"),
    )
    fw_dir = os.path.join(SCARS_JSON_DIR, "frameworks", "react")
    for scar_id, query_text in version_scoped_cases:
      with self.subTest(scar_id=scar_id):
        json_path = os.path.join(fw_dir, f"{scar_id}.json")
        with open(json_path, "r", encoding="utf-8") as handle:
          record = json.loads(handle.read())
        self.assertEqual(record.get("applies_versions"), ">=18.0.0")

        row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, scar_id)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row.get("applies_versions"), ">=18.0.0")

        resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": query_text,
                "language": "typescript",
                "framework": "react",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        matched = [s for s in payload["scars"] if s["id"] == scar_id]
        self.assertEqual(len(matched), 1, payload)
        self.assertEqual(matched[0].get("applies_versions"), ">=18.0.0")


if __name__ == "__main__":
  unittest.main()

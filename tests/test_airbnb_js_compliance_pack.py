"""Hermetic unit tests for the Airbnb JavaScript Style Guide compliance Scar Pack (GH-653)."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

_PACK_DIR = Path(_REPO_ROOT) / "packs" / "airbnb-js"
_UPSTREAM_REPO = "airbnb/javascript"
_UPSTREAM_BRANCH = "master"
_UPSTREAM_REPO_URL = "https://github.com/airbnb/javascript"
_UPSTREAM_REACT_URL = "https://github.com/airbnb/javascript/tree/master/react"
_EXPECTED_LANGUAGES = ("javascript", "typescript")


class TestAirbnbJsManifestAttributionAndWatchlist(unittest.TestCase):
  """Verifies opt-in isolation, MIT provenance, rubric, scoping, and watchlist freshness (GH-653)."""

  def test_default_config_keeps_airbnb_js_strictly_opt_in(self) -> None:
    """default_config.json leaves packs.enabled empty and airbnb-js stays inactive by default."""
    from lib.packs.scoping import resolve_active_packs

    default_cfg = json.loads(
        (Path(_REPO_ROOT) / "default_config.json").read_text(encoding="utf-8")
    )
    self.assertEqual(default_cfg["packs"]["enabled"], [])
    self.assertEqual(default_cfg["packs"]["paths"], [])

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      samples = {
          "src/app.js": "export const value = 1;\n",
          "src/widget.jsx": "export const Widget = () => <div />;\n",
          "src/index.ts": "export const count: number = 1;\n",
          "src/View.tsx": "export const View = () => <main />;\n",
      }
      for rel, content in samples.items():
        path = ws / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

      activation = resolve_active_packs(
          ticket_files=sorted(samples.keys()),
          config=default_cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertEqual(activation.active_packs, ())
      self.assertNotIn("airbnb-js", [p.id for p in activation.active_packs])

  def test_manifest_mit_provenance_license_rubric_and_watchlist(self) -> None:
    """packs/airbnb-js/pack.json, LICENSE, and critic_rubric.md preserve Airbnb MIT attribution and watchlist."""
    from lib.packs.manifest import load_pack_manifest

    self.assertTrue(_PACK_DIR.is_dir(), f"Missing pack directory: {_PACK_DIR}")
    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.id, "airbnb-js")
    self.assertEqual(manifest.kind, "compliance")
    self.assertEqual(manifest.version, "1.0.0")
    self.assertEqual(manifest.languages, _EXPECTED_LANGUAGES)
    self.assertEqual(manifest.license, "MIT")
    self.assertEqual(manifest.rules_dir, "rules")
    self.assertEqual(manifest.critic_rubric, "critic_rubric.md")
    self.assertEqual(len(manifest.manifest_sha256), 64)

    raw_manifest = json.loads(
        (_PACK_DIR / "pack.json").read_text(encoding="utf-8")
    )
    provenance = raw_manifest.get("provenance")
    self.assertIsInstance(provenance, dict)
    self.assertIn("Airbnb JavaScript Style Guide", provenance["standard"])
    self.assertEqual(provenance["url"], _UPSTREAM_REPO_URL)
    self.assertIn(_UPSTREAM_REPO_URL, provenance["urls"])
    self.assertIn(_UPSTREAM_REACT_URL, provenance["urls"])
    self.assertIn("Copyright (c) 2012 Airbnb", provenance["citation"])
    self.assertIn("MIT", provenance["licenseNotice"])
    self.assertIn("airbnb/javascript", provenance["licenseNotice"])

    license_file = _PACK_DIR / "LICENSE"
    self.assertTrue(license_file.is_file(), f"Missing LICENSE file: {license_file}")
    license_text = license_file.read_text(encoding="utf-8")
    self.assertIn("MIT", license_text)
    self.assertIn("Copyright (c) 2012 Airbnb", license_text)
    self.assertIn(_UPSTREAM_REPO_URL, license_text)

    rubric_file = _PACK_DIR / "critic_rubric.md"
    self.assertTrue(rubric_file.is_file(), f"Missing critic_rubric.md: {rubric_file}")
    rubric_text = rubric_file.read_text(encoding="utf-8")
    self.assertIn("airbnb/javascript", rubric_text)
    self.assertIn("side-effect", rubric_text.lower())
    self.assertIn("immutability", rubric_text.lower())
    self.assertIn("module", rubric_text.lower())
    self.assertIn("render purity", rubric_text.lower())

    self.assertIsNotNone(manifest.waiver_policy)
    assert manifest.waiver_policy is not None
    self.assertTrue(manifest.waiver_policy.allowed)
    self.assertTrue(manifest.waiver_policy.require_rationale)
    self.assertTrue(manifest.waiver_policy.require_approver)
    self.assertIn("airbnb-js-no-eval", manifest.waiver_policy.non_waivable_rules)
    self.assertIn("airbnb-js-no-new-func", manifest.waiver_policy.non_waivable_rules)
    self.assertIn(
        "airbnb-js-react-no-danger-without-sanitize",
        manifest.waiver_policy.non_waivable_rules,
    )

    self.assertIsNotNone(manifest.watchlist)
    assert manifest.watchlist is not None
    self.assertEqual(len(manifest.watchlist.upstream_repos), 1)
    repo_entry = manifest.watchlist.upstream_repos[0]
    self.assertEqual(repo_entry.repo, _UPSTREAM_REPO)
    self.assertEqual(repo_entry.branch, _UPSTREAM_BRANCH)

    watched_docs = {d.url: d.role for d in manifest.watchlist.upstream_docs}
    self.assertEqual(watched_docs.get(_UPSTREAM_REPO_URL), "normative")
    self.assertEqual(watched_docs.get(_UPSTREAM_REACT_URL), "normative")

    probe_ids = {p.id for p in manifest.watchlist.smoke_probes}
    self.assertIn("python3-runtime-check", probe_ids)
    self.assertIn("eslint-version-check", probe_ids)

  def test_opt_in_scoping_activates_on_js_ts_extensions_and_skips_unrelated(
      self,
  ) -> None:
    """Enabling airbnb-js activates on .js/.jsx/.mjs/.cjs/.ts/.tsx and skips unrelated stacks."""
    from lib.packs.scoping import SKIP_REASON_LANGUAGE_MISMATCH, resolve_active_packs

    cfg = {"packs": {"enabled": ["airbnb-js"], "enforcement": "advisory"}}
    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      for fname, expected_lang in (
          ("src/app.js", "javascript"),
          ("src/Card.jsx", "javascript"),
          ("src/config.mjs", "javascript"),
          ("src/legacy.cjs", "javascript"),
          ("src/service.ts", "typescript"),
          ("src/Page.tsx", "typescript"),
      ):
        activation = resolve_active_packs(
            ticket_files=[fname],
            config=cfg,
            workspace_dir=str(ws),
            plugin_root=_REPO_ROOT,
        )
        self.assertEqual([p.id for p in activation.active_packs], ["airbnb-js"])
        self.assertEqual(activation.active_packs[0].matched_languages, (expected_lang,))

      unrelated = resolve_active_packs(
          ticket_files=["src/lib.rs", "scripts/tool.py", "main.go"],
          config=cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertEqual(unrelated.active_packs, ())
      self.assertEqual(len(unrelated.skipped_packs), 1)
      self.assertEqual(unrelated.skipped_packs[0].id, "airbnb-js")
      self.assertEqual(
          unrelated.skipped_packs[0].reason_code, SKIP_REASON_LANGUAGE_MISMATCH
      )

  def test_watchlist_freshness_tracks_airbnb_javascript_hermetically(self) -> None:
    """check_pack_freshness tracks airbnb/javascript master and official docs without network calls."""
    from lib.packs.freshness import (
        HttpResponse,
        ProbeExecutionResult,
        check_pack_freshness,
    )

    seen_urls = []

    def _mock_transport(method: str, url: str, headers, timeout: float) -> HttpResponse:
      seen_urls.append((method, url))
      if f"/repos/{_UPSTREAM_REPO}/commits/{_UPSTREAM_BRANCH}" in url:
        body = json.dumps({"sha": "b1c2d3e4f5061728394a5b6c7d8e9f0123456789"}).encode(
            "utf-8"
        )
        return HttpResponse(status_code=200, headers={}, body=body, final_url=url)
      return HttpResponse(
          status_code=200,
          headers={"ETag": '"airbnb-js-v1"', "Last-Modified": "Wed, 30 Dec 2026 00:00:00 GMT"},
          body=b"<html><body>Airbnb JavaScript Style Guide</body></html>",
          final_url=url,
      )

    def _mock_probe(probe, timeout: float) -> ProbeExecutionResult:
      if probe.binary == "python3":
        return ProbeExecutionResult(
            exit_code=0, stdout="Python 3.13.5\n", stderr="", missing_binary=False
        )
      return ProbeExecutionResult(
          exit_code=None, stdout="", stderr="", missing_binary=True
      )

    report = check_pack_freshness(
        _PACK_DIR,
        http_client=_mock_transport,
        probe_runner=_mock_probe,
        today_iso="2026-12-30",
    )
    self.assertEqual(report.pack_id, "airbnb-js")
    self.assertEqual(len(report.repos), 1)
    self.assertEqual(report.repos[0].repo, _UPSTREAM_REPO)
    self.assertEqual(report.repos[0].branch, _UPSTREAM_BRANCH)
    self.assertEqual(
        report.repos[0].latest_commit,
        "b1c2d3e4f5061728394a5b6c7d8e9f0123456789",
    )
    self.assertEqual(len(report.docs), 2)
    for doc_status in report.docs:
      self.assertNotEqual(doc_status.status, "ERROR")
    probe_by_id = {p.id: p.status for p in report.probes}
    self.assertEqual(probe_by_id["python3-runtime-check"], "PASSED")
    self.assertEqual(probe_by_id["eslint-version-check"], "SKIPPED_MISSING_BINARY")
    self.assertTrue(
        any(f"/repos/{_UPSTREAM_REPO}/commits/{_UPSTREAM_BRANCH}" in u for _, u in seen_urls)
    )


class TestAirbnbJsScarsParityAndRecall(unittest.TestCase):
  """Verifies 12 MIT scars, Airbnb section provenance, SQLite parity, and FTS5 recall (GH-653)."""

  def test_twelve_scars_mit_provenance_parity_and_fts5_recall(self) -> None:
    """packs/airbnb-js/scars/ compiles cleanly into scars_registry.db with 1-to-1 parity and recall."""
    from lib.packs.mounting import validate_pack_scars_parity
    from lib.scars.builder import load_scar_json_files
    from lib.scars.db import query_scars

    scars_dir = _PACK_DIR / "scars"
    db_path = _PACK_DIR / "scars_registry.db"
    self.assertTrue(scars_dir.is_dir(), f"Missing scars directory: {scars_dir}")
    self.assertTrue(db_path.is_file(), f"Missing compiled scars_registry.db: {db_path}")

    loaded, load_errors = load_scar_json_files(str(scars_dir), pack_mode=True)
    self.assertEqual(load_errors, [])
    self.assertEqual(len(loaded), 12)

    expected_ids = [f"SCAR-PACK-AIRBNB-JS-{i:04d}" for i in range(1, 13)]
    self.assertEqual([rec["id"] for _rel, rec in loaded], expected_ids)

    for _rel, rec in loaded:
      self.assertEqual(rec["license"], "MIT")
      self.assertIn("Airbnb", rec["reference_source"])
      self.assertIn("Copyright (c) 2012 Airbnb", rec["reference_source"])
      self.assertIn("MIT", rec["reference_source"])
      self.assertTrue(
          rec["reference_url"].startswith("https://github.com/airbnb/javascript"),
          f"Unexpected reference_url on {rec['id']}: {rec['reference_url']}",
      )
      self.assertIn("#", rec["reference_url"])
      self.assertEqual(tuple(rec["languages"]), _EXPECTED_LANGUAGES)
      self.assertTrue(rec["keywords"])

    parity = validate_pack_scars_parity(str(_PACK_DIR), pack_id="airbnb-js")
    self.assertIsNotNone(parity)
    assert parity is not None
    self.assertTrue(parity.in_sync, f"Scars parity errors: {parity.validation_errors}")
    self.assertEqual(parity.json_count, 12)
    self.assertEqual(parity.db_makeflow_count, 12)

    recall_cases = (
        ("javascript", "const declaration var hoisting", "SCAR-PACK-AIRBNB-JS-0001"),
        ("typescript", "accidental global chained assignment", "SCAR-PACK-AIRBNB-JS-0002"),
        ("javascript", "parameter reassignment caller mutation", "SCAR-PACK-AIRBNB-JS-0003"),
        ("typescript", "shallow copy object spread aliasing", "SCAR-PACK-AIRBNB-JS-0004"),
        ("javascript", "object destructuring named multi return", "SCAR-PACK-AIRBNB-JS-0005"),
        ("typescript", "wildcard import mutable export module", "SCAR-PACK-AIRBNB-JS-0006"),
        ("javascript", "strict equality parseInt explicit radix", "SCAR-PACK-AIRBNB-JS-0007"),
        ("typescript", "eval function constructor execution", "SCAR-PACK-AIRBNB-JS-0008"),
        ("javascript", "hasOwnProperty prototype builtins call", "SCAR-PACK-AIRBNB-JS-0009"),
        ("typescript", "for in loop mutating array iteration", "SCAR-PACK-AIRBNB-JS-0010"),
        ("javascript", "react list key direct state mutation", "SCAR-PACK-AIRBNB-JS-0011"),
        ("typescript", "dangerouslySetInnerHTML dompurify render purity", "SCAR-PACK-AIRBNB-JS-0012"),
    )
    for lang, query_text, expected_id in recall_cases:
      hits = query_scars(
          str(db_path),
          query=query_text,
          language=lang,
          workflow_phase="Target 20: plan",
      )
      hit_ids = [h["id"] for h in hits]
      self.assertIn(
          expected_id,
          hit_ids,
          f"Expected {expected_id} for ({lang}, {query_text!r}), got {hit_ids}",
      )


class TestAirbnbJsSemgrepRulesAndFixtures(unittest.TestCase):
  """Verifies all 14 Airbnb JS/TS/React Semgrep YAML rules and 8 positive/negative fixtures (GH-653)."""

  _EXPECTED_RULE_RELPATHS = (
      "javascript/airbnb-js-core.yaml",
      "javascript/airbnb-js-react.yaml",
  )

  _CORE_RULE_IDS = frozenset({
      "airbnb-js-no-var",
      "airbnb-js-no-chain-assignment",
      "airbnb-js-no-global-assign",
      "airbnb-js-no-param-reassign",
      "airbnb-js-eqeqeq",
      "airbnb-js-no-eval",
      "airbnb-js-no-new-func",
      "airbnb-js-no-prototype-builtins",
      "airbnb-js-guard-for-in",
      "airbnb-js-no-mutating-array-iter",
      "airbnb-js-radix",
  })

  _REACT_RULE_IDS = frozenset({
      "airbnb-js-react-no-array-index-key",
      "airbnb-js-react-no-direct-mutation-state",
      "airbnb-js-react-no-danger-without-sanitize",
  })

  def test_all_fourteen_rules_validate_with_mit_metadata(self) -> None:
    """All 14 YAML rules pass schema and offline Semgrep validation with Airbnb MIT metadata."""
    from lib.guards.semgrep_guard import validate_rules_with_semgrep
    from lib.guards.semgrep_rules import (
        PACK_NON_RULE_DIRS,
        discover_semgrep_rule_files,
        load_yaml_document,
        validate_pack_semgrep_rules,
    )
    from lib.optional_tools import find_optional_tool

    rules_dir = _PACK_DIR / "rules"
    self.assertTrue(rules_dir.is_dir(), f"Missing rules dir: {rules_dir}")
    discovered = discover_semgrep_rule_files(
        str(rules_dir), exclude_dirs=PACK_NON_RULE_DIRS
    )
    relpaths = {
        os.path.relpath(p, str(rules_dir)).replace(os.sep, "/")
        for p in discovered
    }
    for expected in self._EXPECTED_RULE_RELPATHS:
      self.assertIn(expected, relpaths)

    res = validate_pack_semgrep_rules(str(rules_dir))
    self.assertTrue(res.ok, f"Semgrep rule validation errors: {res.errors}")
    self.assertEqual(len(res.rules), 14)

    for rule_path in discovered:
      doc = load_yaml_document(Path(rule_path).read_text(encoding="utf-8"))
      self.assertIsInstance(doc, dict)
      for rule in doc.get("rules", []):
        langs = [str(x).strip().lower() for x in rule.get("languages", [])]
        self.assertEqual(sorted(langs), ["javascript", "typescript"], rule["id"])
        meta = rule.get("metadata") or {}
        self.assertEqual(meta.get("license"), "MIT", rule["id"])
        self.assertEqual(
            meta.get("standard"), "Airbnb JavaScript Style Guide", rule["id"]
        )
        self.assertTrue(
            str(meta.get("source_url", "")).startswith(
                "https://github.com/airbnb/javascript"
            ),
            f"Rule {rule['id']} missing Airbnb source_url: {meta}",
        )
        self.assertTrue(
            str(meta.get("scar_id", "")).startswith("SCAR-PACK-AIRBNB-JS-"),
            f"Rule {rule['id']} missing airbnb-js scar_id: {meta}",
        )

    if find_optional_tool("semgrep", repo_root=_REPO_ROOT):
      sg_status, sg_errs = validate_rules_with_semgrep(
          str(rules_dir),
          repo_root=_REPO_ROOT,
          exclude_non_rule_dirs=True,
      )
      self.assertEqual(sg_status, "PASSED", sg_errs)

  def test_positive_and_negative_fixtures_with_offline_semgrep(self) -> None:
    """Offline Semgrep fires all 14 rules on positive fixtures and zero on negative fixtures."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.guards.semgrep_rules import (
        PACK_NON_RULE_DIRS,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    tests_dir = _PACK_DIR / "rules" / "tests"
    self.assertTrue(tests_dir.is_dir(), f"Missing rules/tests dir: {tests_dir}")

    fixture_expectations = {
        "positive_javascript.js": set(self._CORE_RULE_IDS),
        "positive_typescript.ts": set(self._CORE_RULE_IDS),
        "positive_react.jsx": set(self._REACT_RULE_IDS),
        "positive_react.tsx": set(self._REACT_RULE_IDS),
    }
    negative_fixtures = (
        "negative_javascript.js",
        "negative_typescript.ts",
        "negative_react.jsx",
        "negative_react.tsx",
    )

    for fname in (*fixture_expectations.keys(), *negative_fixtures):
      self.assertTrue(
          (tests_dir / fname).is_file(), f"Missing fixture: {tests_dir / fname}"
      )

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if not semgrep_bin:
      self.skipTest("semgrep CLI not installed in PATH or .venv")

    rule_files = discover_semgrep_rule_files(
        str(_PACK_DIR / "rules"), exclude_dirs=PACK_NON_RULE_DIRS
    )

    def _scan_targets(target_paths):
      return run_semgrep_scan(
          targets=[str(p) for p in target_paths],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )

    pos_paths = [tests_dir / fname for fname in sorted(fixture_expectations)]
    pos_scan = _scan_targets(pos_paths)
    self.assertEqual(pos_scan.status, "VIOLATIONS", pos_scan.errors)

    hits_by_file = {}
    for finding in pos_scan.findings:
      fname = os.path.basename(finding.path)
      rule_short = finding.rule_id.rsplit(".", 1)[-1]
      hits_by_file.setdefault(fname, set()).add(rule_short)

    for fname, expected_rules in fixture_expectations.items():
      actual_rules = hits_by_file.get(fname, set())
      self.assertEqual(
          actual_rules,
          expected_rules,
          f"Mismatch on {fname}: missing={expected_rules - actual_rules}, extra={actual_rules - expected_rules}",
      )

    neg_paths = [tests_dir / fname for fname in negative_fixtures]
    neg_scan = _scan_targets(neg_paths)
    self.assertEqual(
        neg_scan.status,
        "PASSED",
        f"Unexpected findings on negative fixtures: {[(f.path, f.rule_id, f.line) for f in neg_scan.findings]}",
    )
    self.assertEqual(neg_scan.findings, ())


def _load_gate_module():
  """Loads packs/airbnb-js/gates/check_airbnb_eslint.py dynamically."""
  import importlib.util

  gate_path = _PACK_DIR / "gates" / "check_airbnb_eslint.py"
  spec = importlib.util.spec_from_file_location("airbnb_js_eslint_gate", gate_path)
  if spec is None or spec.loader is None:
    raise AssertionError(f"Failed to load gate module from {gate_path}")
  mod = importlib.util.module_from_spec(spec)
  sys.modules[spec.name] = mod
  spec.loader.exec_module(mod)
  return mod


class TestAirbnbJsEslintGateAndDocsSync(unittest.TestCase):
  """Verifies optional ESLint config-aware gate, receipts, CLI validate, coverage, and docs sync (GH-653)."""

  def test_manifest_declares_eslint_gate_for_js_and_ts(self) -> None:
    """pack.json declares airbnb-js-eslint targeting javascript and typescript."""
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual([g.id for g in manifest.gates], ["airbnb-js-eslint"])
    self.assertEqual(manifest.gates[0].languages, _EXPECTED_LANGUAGES)

  def test_eslint_gate_disabled_by_default_and_skips_when_unconfigured(self) -> None:
    """Gate exits 0 when disabled or when project lacks ESLint config unless requireConfig is set."""
    mod = _load_gate_module()

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / "app.js").write_text("export const x = 1;\n", encoding="utf-8")

      invoked = []

      def _runner(argv, cwd, timeout):
        invoked.append(list(argv))
        return 0, "", ""

      # Disabled by default
      rc, errs = mod.evaluate_eslint_gate(
          ws, ["app.js"], {}, which_fn=lambda _: "/usr/bin/eslint", runner_fn=_runner
      )
      self.assertEqual((rc, errs), (0, []))
      self.assertEqual(invoked, [])

      # Enabled without ESLint config skips cleanly
      (ws / ".workflow").mkdir()
      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": True}), encoding="utf-8"
      )
      rc_unconf, errs_unconf = mod.evaluate_eslint_gate(
          ws, ["app.js"], {}, which_fn=lambda _: "/usr/bin/eslint", runner_fn=_runner
      )
      self.assertEqual((rc_unconf, errs_unconf), (0, []))
      self.assertEqual(invoked, [])

      # Enabled with requireConfig=True fails closed when ESLint config is missing
      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": True, "requireConfig": True}), encoding="utf-8"
      )
      rc_req, errs_req = mod.evaluate_eslint_gate(
          ws, ["app.js"], {}, which_fn=lambda _: "/usr/bin/eslint", runner_fn=_runner
      )
      self.assertEqual(rc_req, 1)
      self.assertTrue(any("ESLint configuration" in e for e in errs_req), errs_req)

  def test_eslint_config_detection_all_formats(self) -> None:
    """detect_eslint_config recognizes flat configs, legacy .eslintrc*, and package.json eslintConfig."""
    mod = _load_gate_module()

    for cfg_name in (
        "eslint.config.js",
        "eslint.config.mjs",
        "eslint.config.cjs",
        "eslint.config.ts",
        ".eslintrc",
        ".eslintrc.json",
        ".eslintrc.cjs",
        ".eslintrc.yml",
    ):
      with tempfile.TemporaryDirectory() as tmp_dir:
        ws = Path(tmp_dir)
        self.assertIsNone(mod.detect_eslint_config(ws))
        (ws / cfg_name).write_text("{}\n", encoding="utf-8")
        found = mod.detect_eslint_config(ws)
        self.assertIsNotNone(found, f"Failed to detect {cfg_name}")
        assert found is not None
        self.assertEqual(found.name, cfg_name)

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / "package.json").write_text(json.dumps({"name": "demo"}), encoding="utf-8")
      self.assertIsNone(mod.detect_eslint_config(ws))
      (ws / "package.json").write_text(
          json.dumps({"name": "demo", "eslintConfig": {"extends": ["airbnb-base"]}}),
          encoding="utf-8",
      )
      found = mod.detect_eslint_config(ws)
      self.assertIsNotNone(found)
      assert found is not None
      self.assertEqual(found.name, "package.json")

  def test_eslint_gate_local_and_path_binary_dispatch_and_validation(self) -> None:
    """Gate prefers repo-local node_modules/.bin/eslint, handles missing binary, and rejects bad config."""
    mod = _load_gate_module()

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / "eslint.config.mjs").write_text("export default [];\n", encoding="utf-8")
      (ws / "src").mkdir()
      (ws / "src" / "app.tsx").write_text("export const A = () => <div />;\n", encoding="utf-8")
      (ws / ".workflow").mkdir()
      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": True}), encoding="utf-8"
      )

      # Repo-local node_modules/.bin/eslint takes precedence over PATH
      local_bin = ws / "node_modules" / ".bin" / "eslint"
      local_bin.parent.mkdir(parents=True)
      local_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
      local_bin.chmod(0o755)

      calls = []

      def _ok_runner(argv, cwd, timeout):
        calls.append(list(argv))
        return 0, "", ""

      rc, errs = mod.evaluate_eslint_gate(
          ws,
          ["src/app.tsx", "README.md"],
          {},
          which_fn=lambda _: "/usr/bin/eslint",
          runner_fn=_ok_runner,
      )
      self.assertEqual((rc, errs), (0, []))
      self.assertEqual(len(calls), 1)
      self.assertEqual(calls[0][0], str(local_bin.resolve()))
      self.assertIn("--", calls[0])
      self.assertTrue(any(arg.endswith("src/app.tsx") for arg in calls[0]))

      # Remove local binary -> falls back to PATH binary and surfaces failure
      local_bin.unlink()

      def _fail_runner(argv, cwd, timeout):
        calls.append(list(argv))
        return 1, "src/app.tsx:1:1 error no-var", ""

      rc_fail, errs_fail = mod.evaluate_eslint_gate(
          ws,
          ["src/app.tsx"],
          {},
          which_fn=lambda _: "/usr/local/bin/eslint",
          runner_fn=_fail_runner,
      )
      self.assertEqual(rc_fail, 1)
      self.assertEqual(calls[-1][0], "/usr/local/bin/eslint")
      self.assertTrue(any("no-var" in e for e in errs_fail), errs_fail)

      # Missing binary skips unless requireLinter=True
      rc_skip, errs_skip = mod.evaluate_eslint_gate(
          ws, ["src/app.tsx"], {}, which_fn=lambda _: None, runner_fn=_ok_runner
      )
      self.assertEqual((rc_skip, errs_skip), (0, []))

      rc_req_bin, errs_req_bin = mod.evaluate_eslint_gate(
          ws,
          ["src/app.tsx"],
          {"MAKEFLOW_AIRBNB_JS_REQUIRE_LINTER": "true"},
          which_fn=lambda _: None,
          runner_fn=_ok_runner,
      )
      self.assertEqual(rc_req_bin, 1)
      self.assertTrue(any("not installed" in e for e in errs_req_bin), errs_req_bin)

      # Invalid timeoutSeconds and path traversal fail closed
      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": True, "timeoutSeconds": -5}), encoding="utf-8"
      )
      rc_bad_to, errs_bad_to = mod.evaluate_eslint_gate(ws, ["src/app.tsx"], {})
      self.assertEqual(rc_bad_to, 1)
      self.assertTrue(any("timeoutSeconds" in e for e in errs_bad_to), errs_bad_to)

      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": True, "receiptPath": "../escape.json"}), encoding="utf-8"
      )
      rc_esc, errs_esc = mod.evaluate_eslint_gate(ws, ["src/app.tsx"], {})
      self.assertEqual(rc_esc, 1)
      self.assertTrue(any("outside repository root" in e for e in errs_esc), errs_esc)

  def test_eslint_gate_receipt_validation_json_array_summary_and_sarif(self) -> None:
    """Receipt validator supports ESLint JSON arrays, summary JSON objects, and SARIF fail-closed."""
    mod = _load_gate_module()

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / ".workflow").mkdir()
      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": True, "receiptPath": "eslint-report.json"}),
          encoding="utf-8",
      )

      # Clean ESLint --format json array
      (ws / "eslint-report.json").write_text(
          json.dumps([{"filePath": "src/a.js", "errorCount": 0, "warningCount": 0}]),
          encoding="utf-8",
      )
      self.assertEqual(mod.evaluate_eslint_gate(ws, ["src/a.js"], {}), (0, []))

      # Failing ESLint --format json array
      (ws / "eslint-report.json").write_text(
          json.dumps([{"filePath": "src/a.js", "errorCount": 2, "warningCount": 1}]),
          encoding="utf-8",
      )
      rc_arr, errs_arr = mod.evaluate_eslint_gate(ws, ["src/a.js"], {})
      self.assertEqual(rc_arr, 1)
      self.assertTrue(any("2 error(s)" in e for e in errs_arr), errs_arr)

      # Clean and failing summary object
      (ws / "eslint-report.json").write_text(
          json.dumps({"errors": 0, "warnings": 0}), encoding="utf-8"
      )
      self.assertEqual(mod.evaluate_eslint_gate(ws, ["src/a.js"], {}), (0, []))
      (ws / "eslint-report.json").write_text(
          json.dumps({"errors": 0, "warnings": 3}), encoding="utf-8"
      )
      rc_sum, errs_sum = mod.evaluate_eslint_gate(ws, ["src/a.js"], {})
      self.assertEqual(rc_sum, 1)
      self.assertTrue(any("3 warning(s)" in e for e in errs_sum), errs_sum)

      # Clean and failing SARIF receipt
      (ws / "eslint-report.json").write_text(
          json.dumps({"version": "2.1.0", "runs": [{"results": []}]}),
          encoding="utf-8",
      )
      self.assertEqual(mod.evaluate_eslint_gate(ws, ["src/a.js"], {}), (0, []))
      (ws / "eslint-report.json").write_text(
          json.dumps({
              "version": "2.1.0",
              "runs": [{"results": [{"ruleId": "no-var", "level": "error"}]}],
          }),
          encoding="utf-8",
      )
      rc_sarif, errs_sarif = mod.evaluate_eslint_gate(ws, ["src/a.js"], {})
      self.assertEqual(rc_sarif, 1)
      self.assertTrue(any("SARIF" in e for e in errs_sarif), errs_sarif)

  def test_run_pack_gates_integration_strict_and_advisory(self) -> None:
    """lib.packs.gates.run_pack_gates executes airbnb-js-eslint in strict and advisory modes."""
    from lib.packs.gates import (
        GATE_STATUS_ADVISORY,
        GATE_STATUS_FAILED,
        GATE_STATUS_PASSED,
        run_pack_gates,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / "app.js").write_text("export const ok = true;\n", encoding="utf-8")

      strict_cfg = {"packs": {"enabled": ["airbnb-js"], "enforcement": "strict"}}
      res_pass = run_pack_gates(
          ticket_files=["app.js"],
          config=strict_cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertTrue(res_pass.ok, res_pass.errors)
      self.assertEqual(len(res_pass.outcomes), 1)
      self.assertEqual(res_pass.outcomes[0].status, GATE_STATUS_PASSED)

      (ws / ".workflow").mkdir()
      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": True, "receiptPath": "eslint.json"}),
          encoding="utf-8",
      )
      (ws / "eslint.json").write_text(
          json.dumps([{"filePath": "app.js", "errorCount": 1, "warningCount": 0}]),
          encoding="utf-8",
      )
      res_strict_fail = run_pack_gates(
          ticket_files=["app.js"],
          config=strict_cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertFalse(res_strict_fail.ok)
      self.assertEqual(res_strict_fail.outcomes[0].status, GATE_STATUS_FAILED)

      adv_cfg = {"packs": {"enabled": ["airbnb-js"], "enforcement": "advisory"}}
      res_adv = run_pack_gates(
          ticket_files=["app.js"],
          config=adv_cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertTrue(res_adv.ok)
      self.assertEqual(res_adv.outcomes[0].status, GATE_STATUS_ADVISORY)

  def test_scar_pack_validate_coverage_and_docs_sync(self) -> None:
    """validate_pack_directory passes offline and docs/doc_references.json include airbnb-js."""
    from lib.packs.management import (
        compute_pack_coverage,
        validate_pack_directory,
    )

    report = validate_pack_directory(_PACK_DIR, repo_root=_REPO_ROOT)
    self.assertTrue(report.ok, f"Pack validation errors: {report.errors}")
    checks = dict(report.checks)
    self.assertEqual(checks["manifest"], "PASSED")
    self.assertEqual(checks["watchlist"], "PASSED")
    self.assertEqual(checks["gates"], "PASSED")
    self.assertIn(checks["semgrep_rules"], ("PASSED", "PASSED_YAML_ONLY"))
    self.assertEqual(checks["scars_json"], "PASSED")
    self.assertEqual(checks["scars_parity"], "PASSED")

    coverage = compute_pack_coverage(
        extra_pack_dirs=[str(_PACK_DIR)], plugin_root=_REPO_ROOT
    )
    by_lang = {
        row["language"]: row["packs"]["airbnb-js"]
        for row in coverage["matrix"]
    }
    for lang in _EXPECTED_LANGUAGES:
      cell = by_lang[lang]
      self.assertTrue(cell["rules"], f"Missing Semgrep rules marker for {lang}: {cell}")
      self.assertTrue(cell["gates"], f"Missing gates marker for {lang}: {cell}")
      self.assertTrue(cell["scars"], f"Missing scars marker for {lang}: {cell}")
      self.assertTrue(
          cell["criticRubric"], f"Missing critic rubric marker for {lang}: {cell}"
      )

    scar_packs_doc = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    self.assertIn("packs/airbnb-js/pack.json", scar_packs_doc)
    self.assertIn("airbnb_js_gates.json", scar_packs_doc)

    index_doc = (Path(_REPO_ROOT) / "docs" / "index.md").read_text(encoding="utf-8")
    self.assertIn("packs/airbnb-js/", index_doc)

    doc_refs = json.loads(
        (Path(_REPO_ROOT) / ".workflow" / "doc_references.json").read_text(
            encoding="utf-8"
        )
    )
    links = doc_refs.get("links") or {}
    for url in (_UPSTREAM_REPO_URL, _UPSTREAM_REACT_URL):
      entry = links.get(url)
      self.assertIsNotNone(entry, f"{url} missing from .workflow/doc_references.json")
      self.assertIn("airbnb-js", entry.get("scope_keys", []))


class TestAirbnbJsRound1RemediationRegressions(unittest.TestCase):
  """Falsifiable regression tests for Round 1 critic blockers and NBOs (GH-653)."""

  def _scan_temp_files(self, files_map: dict[str, str]) -> dict[str, set[str]]:
    """Runs offline Semgrep pack rules on temporary files and returns matched rule IDs per basename."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.guards.semgrep_rules import (
        PACK_NON_RULE_DIRS,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if not semgrep_bin:
      self.skipTest("semgrep CLI not installed in PATH or .venv")

    rule_files = discover_semgrep_rule_files(
        str(_PACK_DIR / "rules"), exclude_dirs=PACK_NON_RULE_DIRS
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
      target_paths = []
      for fname, content in files_map.items():
        path = Path(tmp_dir) / fname
        path.write_text(content, encoding="utf-8")
        target_paths.append(str(path))
      scan = run_semgrep_scan(
          targets=target_paths,
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      hits: dict[str, set[str]] = {}
      for finding in scan.findings:
        fname = os.path.basename(finding.path)
        rule_short = finding.rule_id.rsplit(".", 1)[-1]
        hits.setdefault(fname, set()).add(rule_short)
      return hits

  def test_blocker1_gate_avoids_runtime_pep604_union_aliases_for_py39(self) -> None:
    """BLOCKER-1: check_airbnb_eslint.py avoids runtime PEP 604 '|' expressions for Python 3.9 compatibility."""
    import ast

    gate_src = (_PACK_DIR / "gates" / "check_airbnb_eslint.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(gate_src)
    for node in tree.body:
      if isinstance(node, ast.Assign):
        for sub in ast.walk(node.value):
          if isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr):
            self.fail(
                f"Module-level assignment on line {node.lineno} evaluates PEP 604 '|' at runtime on Python 3.9"
            )

  def test_blocker2_blocker3_nbo3_semgrep_precision_and_recall(self) -> None:
    """BLOCKER-2/3 and NBO-3: var anchor, typed/parenthesized chains, destructuring safety, and global.eval."""
    hits = self._scan_temp_files({
        "clean_css_var.js": (
            "export const bg = 'var(--surface)';\n"
            "export const label = obj.var;\n"
            "export const [first, second] = pair;\n"
            "export const { rows, rawMarkup } = props;\n"
        ),
        "bad_export_var.js": "export var leaked = 1;\n",
        "bad_ts_chain.ts": (
            "export function f(): number {\n"
            "  const a: number = b = 1;\n"
            "  return a;\n"
            "}\n"
        ),
        "bad_paren_chain.js": (
            "export function f() {\n"
            "  const a = (b = 1);\n"
            "  return a;\n"
            "}\n"
        ),
        "bad_global_eval.js": "export const out = global.eval('1 + 1');\n",
    })

    self.assertEqual(hits.get("clean_css_var.js", set()), set(), hits)
    self.assertIn("airbnb-js-no-var", hits.get("bad_export_var.js", set()), hits)
    self.assertIn(
        "airbnb-js-no-chain-assignment", hits.get("bad_ts_chain.ts", set()), hits
    )
    self.assertIn(
        "airbnb-js-no-chain-assignment",
        hits.get("bad_paren_chain.js", set()),
        hits,
    )
    self.assertIn("airbnb-js-no-eval", hits.get("bad_global_eval.js", set()), hits)

  def test_nbo1_critic_rubric_simple_english_sentence_limit(self) -> None:
    """NBO-1: Every prose sentence in packs/airbnb-js/critic_rubric.md stays at or under 25 words."""
    import re

    rubric = (_PACK_DIR / "critic_rubric.md").read_text(encoding="utf-8")
    self.assertNotIn("\u2014", rubric)
    self.assertNotIn(";", rubric)
    for raw_line in rubric.splitlines():
      line = raw_line.strip()
      if not line or line.startswith("#"):
        continue
      # Strip numbered list prefix and bold heading label before checking prose sentences
      body = re.sub(r"^\d+\.\s+\*\*[^*]+\*\*:\s*", "", line)
      body = re.sub(r"`[^`]+`", "CODE", body)
      for sentence in re.split(r"(?<=[.!?])\s+", body):
        words = [w for w in re.findall(r"[A-Za-z0-9'-]+", sentence) if w]
        if words:
          self.assertLessEqual(
              len(words),
              25,
              f"Sentence exceeds 25 words ({len(words)}): {sentence!r}",
          )

  def test_nbo2_eslint_gate_security_and_boundary_cases(self) -> None:
    """NBO-2: _minimal_env strips secrets and loader rejects NaN/bool timeouts, bad env bools, bad JSON, and symlinks."""
    mod = _load_gate_module()

    filtered = mod._minimal_env({
        "PATH": "/usr/bin",
        "LANG": "C.UTF-8",
        "AWS_SECRET_ACCESS_KEY": "secret",
        "GITHUB_TOKEN": "ghp_secret",
        "MAKEFLAGS": "-j4",
    })
    self.assertEqual(filtered, {"PATH": "/usr/bin", "LANG": "C.UTF-8"})

    with tempfile.TemporaryDirectory() as tmp_dir, tempfile.TemporaryDirectory() as outside_dir:
      ws = Path(tmp_dir)
      outside = Path(outside_dir)
      (ws / ".workflow").mkdir()

      # NaN and bool timeouts fail closed
      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          '{"enabled": true, "timeoutSeconds": NaN}', encoding="utf-8"
      )
      rc_nan, errs_nan = mod.evaluate_eslint_gate(ws, ["a.js"], {})
      self.assertEqual(rc_nan, 1)
      self.assertTrue(any("timeoutSeconds" in e or "parse" in e for e in errs_nan), errs_nan)

      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": True, "timeoutSeconds": True}), encoding="utf-8"
      )
      rc_bool, errs_bool = mod.evaluate_eslint_gate(ws, ["a.js"], {})
      self.assertEqual(rc_bool, 1)
      self.assertTrue(any("timeoutSeconds" in e for e in errs_bool), errs_bool)

      # Invalid env boolean strings fail closed
      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": False}), encoding="utf-8"
      )
      rc_env, errs_env = mod.evaluate_eslint_gate(
          ws, ["a.js"], {"MAKEFLOW_AIRBNB_JS_ESLINT_ENABLED": "maybe"}
      )
      self.assertEqual(rc_env, 1)
      self.assertTrue(
          any("MAKEFLOW_AIRBNB_JS_ESLINT_ENABLED" in e for e in errs_env), errs_env
      )

      # Malformed JSON receipt fails closed
      (ws / "bad.json").write_text("{not-json", encoding="utf-8")
      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": True, "receiptPath": "bad.json"}), encoding="utf-8"
      )
      rc_mal, errs_mal = mod.evaluate_eslint_gate(ws, ["a.js"], {})
      self.assertEqual(rc_mal, 1)
      self.assertTrue(any("Invalid JSON" in e for e in errs_mal), errs_mal)

      # Symlink receipt escaping repository root fails closed
      outside_receipt = outside / "outside.json"
      outside_receipt.write_text('{"errors": 0, "warnings": 0}', encoding="utf-8")
      symlink_receipt = ws / "linked.json"
      os.symlink(outside_receipt, symlink_receipt)
      (ws / ".workflow" / "airbnb_js_gates.json").write_text(
          json.dumps({"enabled": True, "receiptPath": "linked.json"}), encoding="utf-8"
      )
      rc_sym, errs_sym = mod.evaluate_eslint_gate(ws, ["a.js"], {})
      self.assertEqual(rc_sym, 1)
      self.assertTrue(any("outside repository root" in e for e in errs_sym), errs_sym)

      # Symlink config escaping repository root fails closed
      outside_cfg = outside / "outside_cfg.json"
      outside_cfg.write_text('{"enabled": false}', encoding="utf-8")
      cfg_link = ws / ".workflow" / "airbnb_js_gates.json"
      cfg_link.unlink()
      os.symlink(outside_cfg, cfg_link)
      rc_cfg_sym, errs_cfg_sym = mod.evaluate_eslint_gate(ws, ["a.js"], {})
      self.assertEqual(rc_cfg_sym, 1)
      self.assertTrue(
          any("outside repository root" in e for e in errs_cfg_sym), errs_cfg_sym
      )


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic unit tests for the Google Style Guides compliance Scar Pack (GH-650)."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

_PACK_DIR = Path(_REPO_ROOT) / "packs" / "google-style"
_UPSTREAM_REPO = "google/styleguide"
_UPSTREAM_BRANCH = "gh-pages"
_UPSTREAM_REPO_URL = "https://github.com/google/styleguide"
_EXPECTED_LANGUAGES = (
    "cpp",
    "python",
    "go",
    "java",
    "typescript",
    "bash",
    "r",
)
_OFFICIAL_GUIDE_URLS = (
    "https://google.github.io/styleguide/cppguide.html",
    "https://google.github.io/styleguide/pyguide.html",
    "https://google.github.io/styleguide/go/guide",
    "https://google.github.io/styleguide/javaguide.html",
    "https://google.github.io/styleguide/tsguide.html",
    "https://google.github.io/styleguide/shellguide.html",
    "https://google.github.io/styleguide/Rguide.html",
)


class TestGoogleStyleManifestAttributionAndWatchlist(unittest.TestCase):
  """Verifies opt-in isolation, CC-BY-3.0 provenance, rubric, scoping, and watchlist freshness (GH-650)."""

  def test_default_config_keeps_google_style_strictly_opt_in(self) -> None:
    """default_config.json leaves packs.enabled empty and google-style stays inactive by default."""
    from lib.packs.scoping import resolve_active_packs

    default_cfg = json.loads(
        (Path(_REPO_ROOT) / "default_config.json").read_text(encoding="utf-8")
    )
    self.assertEqual(default_cfg["packs"]["enabled"], [])
    self.assertEqual(default_cfg["packs"]["paths"], [])

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      samples = {
          "app.py": "def run():\n    return 1\n",
          "index.ts": "export const value: number = 1;\n",
          "widget.hpp": "class Widget {};\n",
          "service.go": "package service\n",
          "deploy.sh": "#!/usr/bin/env bash\necho ok\n",
          "Main.java": "public class Main {}\n",
          "analysis.R": "x <- TRUE\n",
      }
      for name, content in samples.items():
        (ws / name).write_text(content, encoding="utf-8")
      activation = resolve_active_packs(
          ticket_files=sorted(samples.keys()),
          config=default_cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertEqual(activation.active_packs, ())
      self.assertNotIn("google-style", [p.id for p in activation.active_packs])

  def test_manifest_cc_by_3_0_provenance_license_and_watchlist(self) -> None:
    """packs/google-style/pack.json, LICENSE, and critic_rubric.md declare CC-BY-3.0 Google attribution and watchlist."""
    from lib.packs.manifest import load_pack_manifest

    self.assertTrue(_PACK_DIR.is_dir(), f"Missing pack directory: {_PACK_DIR}")
    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.id, "google-style")
    self.assertEqual(manifest.kind, "compliance")
    self.assertEqual(manifest.version, "1.0.0")
    self.assertEqual(manifest.languages, _EXPECTED_LANGUAGES)
    self.assertEqual(manifest.license, "CC-BY-3.0")
    self.assertEqual(manifest.rules_dir, "rules")
    self.assertEqual(manifest.critic_rubric, "critic_rubric.md")
    self.assertEqual(len(manifest.manifest_sha256), 64)

    raw_manifest = json.loads(
        (_PACK_DIR / "pack.json").read_text(encoding="utf-8")
    )
    provenance = raw_manifest.get("provenance")
    self.assertIsInstance(provenance, dict)
    self.assertIn("Google Style Guides", provenance["standard"])
    self.assertEqual(provenance["url"], _UPSTREAM_REPO_URL)
    self.assertEqual(tuple(provenance["urls"]), _OFFICIAL_GUIDE_URLS)
    notice = provenance["licenseNotice"]
    self.assertIn("CC-BY-3.0", notice)
    self.assertIn("Google", notice)
    self.assertIn("google/styleguide", notice)

    license_file = _PACK_DIR / "LICENSE"
    self.assertTrue(license_file.is_file(), f"Missing LICENSE file: {license_file}")
    license_text = license_file.read_text(encoding="utf-8")
    self.assertIn("CC-BY-3.0", license_text)
    self.assertIn("Creative Commons Attribution 3.0", license_text)
    self.assertIn("Google", license_text)
    self.assertIn(_UPSTREAM_REPO_URL, license_text)

    rubric_file = _PACK_DIR / "critic_rubric.md"
    self.assertTrue(rubric_file.is_file(), f"Missing critic_rubric.md: {rubric_file}")
    rubric_text = rubric_file.read_text(encoding="utf-8")
    self.assertIn("CC-BY-3.0", rubric_text)
    self.assertIn("google/styleguide", rubric_text)
    self.assertIn("API", rubric_text)
    self.assertIn("docstring", rubric_text.lower())

    self.assertIsNotNone(manifest.waiver_policy)
    assert manifest.waiver_policy is not None
    self.assertTrue(manifest.waiver_policy.allowed)
    self.assertTrue(manifest.waiver_policy.require_rationale)
    self.assertTrue(manifest.waiver_policy.require_approver)
    self.assertIn(
        "google-style-bash-no-eval", manifest.waiver_policy.non_waivable_rules
    )
    self.assertIn(
        "google-style-java-unsafe-deserialization",
        manifest.waiver_policy.non_waivable_rules,
    )

    self.assertIsNotNone(manifest.watchlist)
    assert manifest.watchlist is not None
    self.assertEqual(len(manifest.watchlist.upstream_repos), 1)
    repo_entry = manifest.watchlist.upstream_repos[0]
    self.assertEqual(repo_entry.repo, _UPSTREAM_REPO)
    self.assertEqual(repo_entry.branch, _UPSTREAM_BRANCH)

    watched_docs = {d.url: d.role for d in manifest.watchlist.upstream_docs}
    for guide_url in _OFFICIAL_GUIDE_URLS:
      self.assertEqual(watched_docs.get(guide_url), "normative")

    probe_ids = {p.id for p in manifest.watchlist.smoke_probes}
    self.assertIn("python3-runtime-check", probe_ids)
    self.assertIn("ruff-version-check", probe_ids)
    self.assertIn("shellcheck-version-check", probe_ids)
    self.assertIn("golangci-lint-version-check", probe_ids)

  def test_opt_in_scoping_activates_only_on_matching_languages(self) -> None:
    """Enabling google-style activates on all seven languages and skips unrelated language tickets."""
    from lib.packs.scoping import SKIP_REASON_LANGUAGE_MISMATCH, resolve_active_packs

    cfg = {"packs": {"enabled": ["google-style"], "enforcement": "advisory"}}
    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      for fname, expected_lang in (
          ("src/app.py", "python"),
          ("src/app.ts", "typescript"),
          ("include/header.hpp", "cpp"),
          ("pkg/service.go", "go"),
          ("scripts/run.sh", "bash"),
          ("src/Main.java", "java"),
          ("R/model.R", "r"),
      ):
        activation = resolve_active_packs(
            ticket_files=[fname],
            config=cfg,
            workspace_dir=str(ws),
            plugin_root=_REPO_ROOT,
        )
        self.assertEqual([p.id for p in activation.active_packs], ["google-style"])
        self.assertEqual(activation.active_packs[0].matched_languages, (expected_lang,))

      unrelated = resolve_active_packs(
          ticket_files=["src/lib.rs", "app.rb"],
          config=cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertEqual(unrelated.active_packs, ())
      self.assertEqual(len(unrelated.skipped_packs), 1)
      self.assertEqual(unrelated.skipped_packs[0].id, "google-style")
      self.assertEqual(
          unrelated.skipped_packs[0].reason_code, SKIP_REASON_LANGUAGE_MISMATCH
      )

  def test_watchlist_freshness_tracks_google_styleguide_hermetically(self) -> None:
    """check_pack_freshness tracks google/styleguide gh-pages and official docs without live network calls."""
    from lib.packs.freshness import (
        HttpResponse,
        ProbeExecutionResult,
        check_pack_freshness,
    )

    seen_urls = []

    def _mock_transport(method: str, url: str, headers, timeout: float) -> HttpResponse:
      seen_urls.append((method, url))
      if f"/repos/{_UPSTREAM_REPO}/commits/{_UPSTREAM_BRANCH}" in url:
        body = json.dumps({"sha": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"}).encode(
            "utf-8"
        )
        return HttpResponse(status_code=200, headers={}, body=body, final_url=url)
      return HttpResponse(
          status_code=200,
          headers={"ETag": '"gs-v1"', "Last-Modified": "Tue, 30 Dec 2026 00:00:00 GMT"},
          body=b"<html><body>Google Style Guide</body></html>",
          final_url=url,
      )

    def _mock_probe(probe, timeout: float) -> ProbeExecutionResult:
      if probe.binary == "python3":
        return ProbeExecutionResult(
            exit_code=0, stdout="Python 3.12.0\n", stderr="", missing_binary=False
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
    self.assertEqual(report.pack_id, "google-style")
    self.assertEqual(len(report.repos), 1)
    self.assertEqual(report.repos[0].repo, _UPSTREAM_REPO)
    self.assertEqual(report.repos[0].branch, _UPSTREAM_BRANCH)
    self.assertEqual(
        report.repos[0].latest_commit,
        "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
    )
    self.assertEqual(len(report.docs), len(_OFFICIAL_GUIDE_URLS))
    for doc_status in report.docs:
      self.assertNotEqual(doc_status.status, "ERROR")
    probe_by_id = {p.id: p.status for p in report.probes}
    self.assertEqual(probe_by_id["python3-runtime-check"], "PASSED")
    self.assertEqual(probe_by_id["ruff-version-check"], "SKIPPED_MISSING_BINARY")
    self.assertEqual(probe_by_id["shellcheck-version-check"], "SKIPPED_MISSING_BINARY")
    self.assertEqual(
        probe_by_id["golangci-lint-version-check"], "SKIPPED_MISSING_BINARY"
    )
    self.assertTrue(
        any(f"/repos/{_UPSTREAM_REPO}/commits/{_UPSTREAM_BRANCH}" in u for _, u in seen_urls)
    )


class TestGoogleStyleScarsParityAndRecall(unittest.TestCase):
  """Verifies 14 CC-BY-3.0 scars, SQLite parity, and FTS5 recall across all seven languages (GH-650)."""

  def test_fourteen_scars_cc_by_3_0_provenance_parity_and_fts5_recall(self) -> None:
    """packs/google-style/scars/ compiles cleanly into scars_registry.db with 1-to-1 parity and recall."""
    from lib.packs.mounting import validate_pack_scars_parity
    from lib.scars.builder import load_scar_json_files
    from lib.scars.db import query_scars

    scars_dir = _PACK_DIR / "scars"
    db_path = _PACK_DIR / "scars_registry.db"
    self.assertTrue(scars_dir.is_dir(), f"Missing scars directory: {scars_dir}")
    self.assertTrue(db_path.is_file(), f"Missing compiled scars_registry.db: {db_path}")

    loaded, load_errors = load_scar_json_files(str(scars_dir), pack_mode=True)
    self.assertEqual(load_errors, [])
    self.assertEqual(len(loaded), 14)

    expected_ids = [f"SCAR-PACK-GOOGLE-STYLE-{i:04d}" for i in range(1, 15)]
    self.assertEqual([rec["id"] for _rel, rec in loaded], expected_ids)

    covered_langs = set()
    for _rel, rec in loaded:
      self.assertEqual(rec["license"], "CC-BY-3.0")
      self.assertIn("Google", rec["reference_source"])
      self.assertIn("CC-BY 3.0", rec["reference_source"])
      self.assertTrue(
          rec["reference_url"].startswith("https://google.github.io/styleguide/"),
          f"Unexpected reference_url on {rec['id']}: {rec['reference_url']}",
      )
      self.assertGreaterEqual(len(rec["keywords"]), 5)
      covered_langs.update(rec["languages"])

    self.assertEqual(covered_langs, set(_EXPECTED_LANGUAGES))

    parity = validate_pack_scars_parity(str(_PACK_DIR), pack_id="google-style")
    self.assertIsNotNone(parity)
    assert parity is not None
    self.assertTrue(parity.in_sync, f"Scars parity errors: {parity.validation_errors}")
    self.assertEqual(parity.json_count, 14)
    self.assertEqual(parity.db_makeflow_count, 14)

    recall_cases = (
        ("python", "default parameter context manager", "SCAR-PACK-GOOGLE-STYLE-0001"),
        ("python", "google style docstring", "SCAR-PACK-GOOGLE-STYLE-0002"),
        ("typescript", "unknown narrowing es module", "SCAR-PACK-GOOGLE-STYLE-0003"),
        ("typescript", "strict equality const let", "SCAR-PACK-GOOGLE-STYLE-0004"),
        ("cpp", "header namespace explicit constructor", "SCAR-PACK-GOOGLE-STYLE-0005"),
        ("cpp", "static storage named cast", "SCAR-PACK-GOOGLE-STYLE-0006"),
        ("go", "error propagation library function", "SCAR-PACK-GOOGLE-STYLE-0007"),
        ("go", "context parameter package initialization", "SCAR-PACK-GOOGLE-STYLE-0008"),
        ("bash", "variable quoting function local", "SCAR-PACK-GOOGLE-STYLE-0009"),
        ("bash", "command array shell wrapper", "SCAR-PACK-GOOGLE-STYLE-0010"),
        ("java", "immutable constant serialization json", "SCAR-PACK-GOOGLE-STYLE-0011"),
        ("java", "javadoc contract exception catch", "SCAR-PACK-GOOGLE-STYLE-0012"),
        ("r", "boolean literal data frame column", "SCAR-PACK-GOOGLE-STYLE-0013"),
        ("r", "pure function namespace qualification", "SCAR-PACK-GOOGLE-STYLE-0014"),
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


class TestGoogleStyleSemgrepRulesAndFixtures(unittest.TestCase):
  """Verifies all 7 language-scoped Semgrep YAML rule files and 14 positive/negative fixtures (GH-650)."""

  _EXPECTED_RULE_RELPATHS = (
      "python/google-style-python.yaml",
      "typescript/google-style-typescript.yaml",
      "cpp/google-style-cpp.yaml",
      "go/google-style-go.yaml",
      "bash/google-style-bash.yaml",
      "java/google-style-java.yaml",
      "r/google-style-r.yaml",
  )

  def test_all_seven_rule_files_validate_with_cc_by_3_0_metadata(self) -> None:
    """All 7 language-scoped YAML rule files pass YAML and offline Semgrep validation with CC-BY-3.0 metadata."""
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
    self.assertEqual(len(res.rules), 28)

    for rule_path in discovered:
      doc = load_yaml_document(Path(rule_path).read_text(encoding="utf-8"))
      self.assertIsInstance(doc, dict)
      for rule in doc.get("rules", []):
        langs = [str(x).strip().lower() for x in rule.get("languages", [])]
        self.assertNotIn("generic", langs, f"Rule {rule['id']} must not use generic")
        self.assertNotIn("regex", langs, f"Rule {rule['id']} must not use regex")
        meta = rule.get("metadata") or {}
        self.assertEqual(meta.get("license"), "CC-BY-3.0", rule["id"])
        self.assertEqual(meta.get("standard"), "Google Style Guides", rule["id"])
        self.assertTrue(
            str(meta.get("source_url", "")).startswith(
                "https://google.github.io/styleguide/"
            ),
            f"Rule {rule['id']} missing Google guide source_url: {meta}",
        )
        self.assertTrue(
            str(meta.get("scar_id", "")).startswith("SCAR-PACK-GOOGLE-STYLE-"),
            f"Rule {rule['id']} missing google-style scar_id: {meta}",
        )

    if find_optional_tool("semgrep", repo_root=_REPO_ROOT):
      sg_status, sg_errs = validate_rules_with_semgrep(
          str(rules_dir),
          repo_root=_REPO_ROOT,
          exclude_non_rule_dirs=True,
      )
      self.assertEqual(sg_status, "PASSED", sg_errs)

  def test_positive_and_negative_fixtures_with_offline_semgrep(self) -> None:
    """Offline Semgrep fires all 28 expected rules on positive fixtures and zero on negative fixtures."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.guards.semgrep_rules import (
        PACK_NON_RULE_DIRS,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    tests_dir = _PACK_DIR / "rules" / "tests"
    self.assertTrue(tests_dir.is_dir(), f"Missing rules/tests dir: {tests_dir}")

    fixture_expectations = {
        "positive_python.py": {
            "google-style-python-mutable-default-arg",
            "google-style-python-bare-except",
            "google-style-python-wildcard-import",
            "google-style-python-global-mutable-state",
            "google-style-python-unmanaged-open",
        },
        "positive_typescript.ts": {
            "google-style-ts-no-any",
            "google-style-ts-no-var",
            "google-style-ts-no-namespace",
            "google-style-ts-unsafe-type-assertion",
            "google-style-ts-implicit-coercion",
        },
        "positive_cpp.hpp": {
            "google-style-cpp-using-namespace-header",
            "google-style-cpp-nonconst-static-destructor",
            "google-style-cpp-implicit-single-arg-ctor",
            "google-style-cpp-c-style-cast",
        },
        "positive_go.go": {
            "google-style-go-ignored-error",
            "google-style-go-init-side-effects",
            "google-style-go-context-in-struct",
            "google-style-go-panic-in-library",
        },
        "positive_bash.sh": {
            "google-style-bash-unquoted-expansion",
            "google-style-bash-no-eval",
            "google-style-bash-missing-local",
            "google-style-bash-unchecked-cd",
        },
        "positive_java.java": {
            "google-style-java-unsafe-deserialization",
            "google-style-java-unsafe-reflection",
            "google-style-java-mutable-public-static",
        },
        "positive_r.R": {
            "google-style-r-no-attach",
            "google-style-r-no-t-f-shortcuts",
            "google-style-r-no-global-superassign",
        },
    }
    negative_fixtures = (
        "negative_python.py",
        "negative_typescript.ts",
        "negative_cpp.hpp",
        "negative_go.go",
        "negative_bash.sh",
        "negative_java.java",
        "negative_r.R",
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
          f"Mismatch on {fname}: expected {sorted(expected_rules)}, got {sorted(actual_rules)}",
      )

    neg_paths = [tests_dir / fname for fname in negative_fixtures]
    neg_scan = _scan_targets(neg_paths)
    self.assertEqual(
        neg_scan.findings,
        (),
        f"Unexpected findings on negative fixtures: {[ (os.path.basename(f.path), f.rule_id, f.line) for f in neg_scan.findings ]}",
    )


def _load_gate_module():
  """Loads packs/google-style/gates/check_google_style_linters.py dynamically."""
  import importlib.util

  gate_path = _PACK_DIR / "gates" / "check_google_style_linters.py"
  spec = importlib.util.spec_from_file_location("google_style_linters_gate", gate_path)
  if spec is None or spec.loader is None:
    raise AssertionError(f"Failed to load gate module from {gate_path}")
  mod = importlib.util.module_from_spec(spec)
  sys.modules[spec.name] = mod
  spec.loader.exec_module(mod)
  return mod


class TestGoogleStyleLinterGateAndCli(unittest.TestCase):
  """Verifies optional linter adapter gate security, receipts, CLI validation, and docs sync (GH-650)."""

  def test_gate_declared_in_manifest_with_python_bash_go_scope(self) -> None:
    """pack.json declares google-style-linters targeting python, bash, and go."""
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual([g.id for g in manifest.gates], ["google-style-linters"])
    gate = manifest.gates[0]
    self.assertEqual(gate.script, "gates/check_google_style_linters.py")
    self.assertEqual(gate.languages, ("python", "bash", "go"))
    self.assertTrue((_PACK_DIR / "gates" / "check_google_style_linters.py").is_file())

  def test_gate_disabled_by_default_exits_zero_without_invoking_linters(self) -> None:
    """Absent or disabled .workflow/google_style_gates.json exits 0 without running external linters."""
    mod = _load_gate_module()
    invoked = []

    def _runner(argv, cwd, timeout):
      invoked.append(tuple(argv))
      return 0, "", ""

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / "app.py").write_text("x = 1\n", encoding="utf-8")
      rc, errs = mod.evaluate_linter_gate(
          ws, ["app.py"], {}, which_fn=lambda _: "/usr/bin/ruff", runner_fn=_runner
      )
      self.assertEqual(rc, 0)
      self.assertEqual(errs, [])
      self.assertEqual(invoked, [])

      (ws / ".workflow").mkdir()
      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": False, "linter": "ruff"}), encoding="utf-8"
      )
      rc2, errs2 = mod.evaluate_linter_gate(
          ws, ["app.py"], {}, which_fn=lambda _: "/usr/bin/ruff", runner_fn=_runner
      )
      self.assertEqual(rc2, 0)
      self.assertEqual(errs2, [])
      self.assertEqual(invoked, [])

  def test_gate_runs_allowlisted_linters_and_auto_dispatch(self) -> None:
    """Enabled gate runs ruff, shellcheck, golangci-lint, and auto dispatch with matched files."""
    mod = _load_gate_module()

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / ".workflow").mkdir()
      (ws / "app.py").write_text("x = 1\n", encoding="utf-8")
      (ws / "deploy.sh").write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
      (ws / "service.go").write_text("package service\n", encoding="utf-8")

      # Auto mode invokes ruff, shellcheck, and golangci-lint for matching files
      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "linter": "auto"}), encoding="utf-8"
      )
      calls = []

      def _ok_runner(argv, cwd, timeout):
        calls.append(tuple(argv))
        return 0, "", ""

      rc, errs = mod.evaluate_linter_gate(
          ws,
          ["app.py", "deploy.sh", "service.go"],
          {},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=_ok_runner,
      )
      self.assertEqual(rc, 0, errs)
      self.assertEqual(errs, [])
      binaries = [c[0] for c in calls]
      self.assertEqual(binaries, ["ruff", "shellcheck", "golangci-lint"])
      self.assertIn("--", calls[0])
      self.assertIn("--", calls[1])
      self.assertTrue(any(str((ws / "app.py").resolve()) in c for c in calls))
      self.assertTrue(any(str((ws / "deploy.sh").resolve()) in c for c in calls))

      # Explicit linters list selects only listed linters
      calls.clear()
      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "linters": ["ruff", "shellcheck"]}),
          encoding="utf-8",
      )
      rc_list, errs_list = mod.evaluate_linter_gate(
          ws,
          ["app.py", "deploy.sh", "service.go"],
          {},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=_ok_runner,
      )
      self.assertEqual(rc_list, 0, errs_list)
      self.assertEqual([c[0] for c in calls], ["ruff", "shellcheck"])

      # Failing linter returns exit 1 with diagnostic
      def _fail_runner(argv, cwd, timeout):
        return 1, "", "SC2086: Double quote to prevent globbing"

      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "linter": "shellcheck"}), encoding="utf-8"
      )
      rc_fail, errs_fail = mod.evaluate_linter_gate(
          ws,
          ["deploy.sh"],
          {},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=_fail_runner,
      )
      self.assertEqual(rc_fail, 1)
      self.assertTrue(any("shellcheck" in e and "SC2086" in e for e in errs_fail), errs_fail)

  def test_gate_missing_binary_skips_by_default_and_fails_when_required(self) -> None:
    """Missing optional binary skips when requireLinter is false and fails closed when true."""
    mod = _load_gate_module()
    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / ".workflow").mkdir()
      (ws / "app.py").write_text("x = 1\n", encoding="utf-8")

      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "linter": "ruff", "requireLinter": False}),
          encoding="utf-8",
      )
      rc_opt, errs_opt = mod.evaluate_linter_gate(
          ws, ["app.py"], {}, which_fn=lambda _: None
      )
      self.assertEqual(rc_opt, 0)
      self.assertEqual(errs_opt, [])

      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "linter": "ruff", "requireLinter": True}),
          encoding="utf-8",
      )
      rc_req, errs_req = mod.evaluate_linter_gate(
          ws, ["app.py"], {}, which_fn=lambda _: None
      )
      self.assertEqual(rc_req, 1)
      self.assertTrue(
          any("ruff" in e and "not installed" in e for e in errs_req), errs_req
      )

  def test_gate_rejects_unknown_linter_symlink_escape_and_strips_ambient_secrets(
      self,
  ) -> None:
    """Gate fails closed on unallowlisted linters and symlink escapes and strips ambient secrets."""
    mod = _load_gate_module()

    clean_env = mod._minimal_env({
        "PATH": "/usr/bin",
        "HOME": "/home/tester",
        "VIRTUAL_ENV": "/tmp/venv",
        "AWS_SECRET_ACCESS_KEY": "super-secret",
        "GITHUB_TOKEN": "ghp_secret",
        "OPENAI_API_KEY": "sk-secret",
    })
    self.assertEqual(clean_env["PATH"], "/usr/bin")
    self.assertEqual(clean_env["VIRTUAL_ENV"], "/tmp/venv")
    self.assertNotIn("AWS_SECRET_ACCESS_KEY", clean_env)
    self.assertNotIn("GITHUB_TOKEN", clean_env)
    self.assertNotIn("OPENAI_API_KEY", clean_env)

    with tempfile.TemporaryDirectory() as tmp_dir, tempfile.TemporaryDirectory() as ext_dir:
      ws = Path(tmp_dir)
      (ws / ".workflow").mkdir()
      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "linter": "rm -rf /"}), encoding="utf-8"
      )
      rc_bad, errs_bad = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_bad, 1)
      self.assertTrue(any("allowlisted" in e for e in errs_bad), errs_bad)

      # Symlinked config escaping repo_root fails closed
      ext_cfg = Path(ext_dir) / "outside.json"
      ext_cfg.write_text(json.dumps({"enabled": False}), encoding="utf-8")
      cfg_link = ws / ".workflow" / "google_style_gates.json"
      cfg_link.unlink()
      os.symlink(str(ext_cfg), str(cfg_link))
      rc_sym, errs_sym = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_sym, 1)
      self.assertTrue(
          any("outside repository root" in e for e in errs_sym), errs_sym
      )

  def test_gate_validates_json_and_sarif_receipts_fail_closed(self) -> None:
    """Gate validates clean and failing JSON and SARIF linter receipts fail-closed."""
    mod = _load_gate_module()
    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / ".workflow").mkdir()
      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "receiptPath": "lint-receipt.json"}),
          encoding="utf-8",
      )

      # Clean JSON receipt passes
      (ws / "lint-receipt.json").write_text(
          json.dumps({"errors": 0, "warnings": 0}), encoding="utf-8"
      )
      rc_ok, errs_ok = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_ok, 0, errs_ok)

      # Non-zero JSON receipt fails
      (ws / "lint-receipt.json").write_text(
          json.dumps({"errors": 2, "warnings": 1}), encoding="utf-8"
      )
      rc_bad, errs_bad = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_bad, 1)
      self.assertTrue(any("2" in e and "error" in e for e in errs_bad), errs_bad)

      # Clean SARIF receipt passes
      (ws / "lint-receipt.json").write_text(
          json.dumps({"version": "2.1.0", "runs": [{"results": []}]}),
          encoding="utf-8",
      )
      rc_sarif_ok, errs_sarif_ok = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_sarif_ok, 0, errs_sarif_ok)

      # Failing SARIF receipt fails closed
      (ws / "lint-receipt.json").write_text(
          json.dumps({
              "version": "2.1.0",
              "runs": [{"results": [{"ruleId": "SC2086", "level": "warning"}]}],
          }),
          encoding="utf-8",
      )
      rc_sarif_bad, errs_sarif_bad = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_sarif_bad, 1)
      self.assertTrue(any("SARIF" in e for e in errs_sarif_bad), errs_sarif_bad)

  def test_run_pack_gates_integration_strict_and_advisory(self) -> None:
    """lib.packs.gates.run_pack_gates executes google-style-linters in strict and advisory modes."""
    from lib.packs.gates import (
        GATE_STATUS_ADVISORY,
        GATE_STATUS_FAILED,
        GATE_STATUS_PASSED,
        run_pack_gates,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / "app.py").write_text("x = 1\n", encoding="utf-8")

      # Disabled default passes under strict enforcement
      strict_cfg = {"packs": {"enabled": ["google-style"], "enforcement": "strict"}}
      res_pass = run_pack_gates(
          ticket_files=["app.py"],
          config=strict_cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertTrue(res_pass.ok, res_pass.errors)
      self.assertEqual(len(res_pass.outcomes), 1)
      self.assertEqual(res_pass.outcomes[0].status, GATE_STATUS_PASSED)

      # Failing receipt blocks under strict and warns under advisory
      (ws / ".workflow").mkdir()
      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "receiptPath": "lint.json"}),
          encoding="utf-8",
      )
      (ws / "lint.json").write_text(
          json.dumps({"errors": 1, "warnings": 0}), encoding="utf-8"
      )
      res_strict_fail = run_pack_gates(
          ticket_files=["app.py"],
          config=strict_cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertFalse(res_strict_fail.ok)
      self.assertEqual(res_strict_fail.outcomes[0].status, GATE_STATUS_FAILED)

      adv_cfg = {"packs": {"enabled": ["google-style"], "enforcement": "advisory"}}
      res_adv = run_pack_gates(
          ticket_files=["app.py"],
          config=adv_cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertTrue(res_adv.ok)
      self.assertEqual(res_adv.outcomes[0].status, GATE_STATUS_ADVISORY)

  def test_scar_pack_validate_coverage_and_docs_sync(self) -> None:
    """validate_pack_directory passes offline and docs/doc_references.json include google-style."""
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
        row["language"]: row["packs"]["google-style"]
        for row in coverage["matrix"]
    }
    for lang in _EXPECTED_LANGUAGES:
      cell = by_lang[lang]
      self.assertTrue(cell["rules"], f"Missing Semgrep rules marker for {lang}: {cell}")
      self.assertTrue(cell["scars"], f"Missing scars marker for {lang}: {cell}")
      self.assertTrue(
          cell["criticRubric"], f"Missing critic rubric marker for {lang}: {cell}"
      )
    for gate_lang in ("python", "bash", "go"):
      self.assertTrue(by_lang[gate_lang]["gates"])

    scar_packs_doc = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    self.assertIn("packs/google-style/pack.json", scar_packs_doc)
    self.assertIn("google_style_gates.json", scar_packs_doc)

    index_doc = (Path(_REPO_ROOT) / "docs" / "index.md").read_text(encoding="utf-8")
    self.assertIn("packs/google-style/", index_doc)

    doc_refs = json.loads(
        (Path(_REPO_ROOT) / ".workflow" / "doc_references.json").read_text(
            encoding="utf-8"
        )
    )
    links = doc_refs.get("links") or {}
    rguide = links.get("https://google.github.io/styleguide/Rguide.html")
    self.assertIsNotNone(rguide, "Rguide.html missing from .workflow/doc_references.json")
    self.assertIn("google-style", rguide.get("scope_keys", []))


class TestGoogleStyleRound1RemediationRegressions(unittest.TestCase):
  """Falsifiable regression tests for Round 1 critic blockers and NBOs (GH-650)."""

  def _scan_temp_files(self, files_map):
    """Runs offline Semgrep pack rules against temporary files and returns rule IDs per basename."""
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
      ws = Path(tmp_dir)
      paths = []
      for rel_name, content in files_map.items():
        p = ws / rel_name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        paths.append(str(p))
      scan = run_semgrep_scan(
          targets=paths,
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertNotEqual(scan.status, "ERROR", scan.errors)
      hits = {}
      for finding in scan.findings:
        fname = os.path.basename(finding.path)
        rule_short = finding.rule_id.rsplit(".", 1)[-1]
        hits.setdefault(fname, set()).add(rule_short)
      return hits

  def test_blocker1_bash_missing_local_respects_separated_local_and_brace_expansions(
      self,
  ) -> None:
    """BLOCKER-1: separated local declarations and reassignments pass; un-localized vars after ${var} fire."""
    hits = self._scan_temp_files({
        "clean_separated_local.sh": (
            "#!/usr/bin/env bash\n"
            "fetch_value() {\n"
            "  local my_var\n"
            "  my_var=\"$(printf ok)\"\n"
            "  local count=\"0\"\n"
            "  count=\"1\"\n"
            "  echo \"${my_var}:${count}\"\n"
            "}\n"
        ),
        "bad_after_brace_expansion.sh": (
            "#!/usr/bin/env bash\n"
            "process_dir() {\n"
            "  local base=\"$1\"\n"
            "  echo \"${base}\"\n"
            "  leaked_var=\"oops\"\n"
            "  echo \"${leaked_var}\"\n"
            "}\n"
        ),
    })
    self.assertNotIn(
        "google-style-bash-missing-local",
        hits.get("clean_separated_local.sh", set()),
        hits,
    )
    self.assertIn(
        "google-style-bash-missing-local",
        hits.get("bad_after_brace_expansion.sh", set()),
        hits,
    )

  def test_blocker2_bash_unchecked_cd_flags_trailing_comments(self) -> None:
    """BLOCKER-2: unchecked cd with trailing # comments (even # || fake) fires; checked cd with comments passes."""
    hits = self._scan_temp_files({
        "bad_cd_comment.sh": (
            "#!/usr/bin/env bash\n"
            "work() {\n"
            "  local dir=\"$1\"\n"
            "  cd \"${dir}\" # switch dir\n"
            "}\n"
        ),
        "bad_cd_fake_or_comment.sh": (
            "#!/usr/bin/env bash\n"
            "work() {\n"
            "  local dir=\"$1\"\n"
            "  cd \"${dir}\" # fallback || ignored\n"
            "}\n"
        ),
        "clean_cd_comment.sh": (
            "#!/usr/bin/env bash\n"
            "work() {\n"
            "  local dir=\"$1\"\n"
            "  cd \"${dir}\" || return 1 # safe fallback\n"
            "  if cd \"${dir}\"; then\n"
            "    pwd\n"
            "  fi\n"
            "}\n"
        ),
    })
    self.assertIn(
        "google-style-bash-unchecked-cd", hits.get("bad_cd_comment.sh", set()), hits
    )
    self.assertIn(
        "google-style-bash-unchecked-cd",
        hits.get("bad_cd_fake_or_comment.sh", set()),
        hits,
    )
    self.assertNotIn(
        "google-style-bash-unchecked-cd",
        hits.get("clean_cd_comment.sh", set()),
        hits,
    )

  def test_blocker3_cpp_implicit_ctor_ignores_wrapped_return_type_functions(
      self,
  ) -> None:
    """BLOCKER-3: wrapped-return-type PascalCase functions and methods stay clean; implicit ctors still fire."""
    hits = self._scan_temp_files({
        "clean_wrapped_funcs.hpp": (
            "#ifndef CLEAN_WRAPPED_HPP_\n"
            "#define CLEAN_WRAPPED_HPP_\n"
            "#include <string>\n"
            "namespace demo {\n"
            "std::string\n"
            "FormatCounter(int value);\n"
            "class Service {\n"
            " public:\n"
            "  explicit Service(int port) : port_(port) {}\n"
            "  Service(const Service& other) : port_(other.port_) {}\n"
            "  std::string\n"
            "  BuildLabel(int code) const { return std::to_string(code); }\n"
            " private:\n"
            "  int port_;\n"
            "};\n"
            "}  // namespace demo\n"
            "#endif\n"
        ),
        "bad_implicit_ctor.hpp": (
            "#ifndef BAD_CTOR_HPP_\n"
            "#define BAD_CTOR_HPP_\n"
            "class Widget {\n"
            " public:\n"
            "  Widget(int size) : size_(size) {}\n"
            " private:\n"
            "  int size_;\n"
            "};\n"
            "#endif\n"
        ),
    })
    self.assertNotIn(
        "google-style-cpp-implicit-single-arg-ctor",
        hits.get("clean_wrapped_funcs.hpp", set()),
        hits,
    )
    self.assertIn(
        "google-style-cpp-implicit-single-arg-ctor",
        hits.get("bad_implicit_ctor.hpp", set()),
        hits,
    )

  def test_nbo2_go_two_return_write_and_nbo3_python_docstring_wildcard(
      self,
  ) -> None:
    """NBO-2: Go two-return io.Writer.Write discards fire; NBO-3: Python docstrings do not trigger wildcard import."""
    hits = self._scan_temp_files({
        "bad_go_write.go": (
            "package writer\n"
            "import \"io\"\n"
            "func Send(w io.Writer, data []byte) {\n"
            "  _, _ = w.Write(data)\n"
            "}\n"
        ),
        "bad_go_write_short.go": (
            "package writer\n"
            "import \"io\"\n"
            "func Send(w io.Writer, data []byte) int {\n"
            "  n, _ := w.Write(data)\n"
            "  return n\n"
            "}\n"
        ),
        "clean_py_docstring.py": (
            "def explain() -> str:\n"
            "    \"\"\"Example:\n"
            "    from math import *\n"
            "    \"\"\"\n"
            "    return 'from os import *'\n"
        ),
    })
    self.assertIn(
        "google-style-go-ignored-error", hits.get("bad_go_write.go", set()), hits
    )
    self.assertIn(
        "google-style-go-ignored-error",
        hits.get("bad_go_write_short.go", set()),
        hits,
    )
    self.assertNotIn(
        "google-style-python-wildcard-import",
        hits.get("clean_py_docstring.py", set()),
        hits,
    )

  def test_nbo1_and_nbo4_linter_gate_defensive_branches_and_env_overrides(
      self,
  ) -> None:
    """NBO-1 & NBO-4: gate covers receiptPath escapes, malformed receipts, bad timeout, empty enabled, env vars, and no unused Any."""
    import ast

    gate_source = (
        _PACK_DIR / "gates" / "check_google_style_linters.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(gate_source)
    imported_names = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "typing"
        for alias in node.names
    }
    self.assertNotIn("Any", imported_names)

    mod = _load_gate_module()
    with tempfile.TemporaryDirectory() as tmp_dir, tempfile.TemporaryDirectory() as ext_dir:
      ws = Path(tmp_dir)
      (ws / ".workflow").mkdir()
      (ws / "app.py").write_text("x = 1\n", encoding="utf-8")

      # 1. Enabled config without linter, linters, or receiptPath fails closed
      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True}), encoding="utf-8"
      )
      rc_empty, errs_empty = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_empty, 1)
      self.assertTrue(any("configured" in e for e in errs_empty), errs_empty)

      # 2. Invalid timeoutSeconds (0, negative, boolean) fails closed
      for bad_to in (0, -1, True):
        (ws / ".workflow" / "google_style_gates.json").write_text(
            json.dumps({"enabled": True, "linter": "ruff", "timeoutSeconds": bad_to}),
            encoding="utf-8",
        )
        rc_to, errs_to = mod.evaluate_linter_gate(ws, ["app.py"], {})
        self.assertEqual(rc_to, 1)
        self.assertTrue(any("timeoutSeconds" in e for e in errs_to), errs_to)

      # 3. receiptPath traversal and symlink escape fail closed
      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "receiptPath": "../escape.json"}),
          encoding="utf-8",
      )
      rc_trav, errs_trav = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_trav, 1)
      self.assertTrue(
          any("outside repository root" in e for e in errs_trav), errs_trav
      )

      ext_receipt = Path(ext_dir) / "outside.json"
      ext_receipt.write_text(json.dumps({"errors": 0, "warnings": 0}), encoding="utf-8")
      link_receipt = ws / "linked-receipt.json"
      os.symlink(str(ext_receipt), str(link_receipt))
      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "receiptPath": "linked-receipt.json"}),
          encoding="utf-8",
      )
      rc_sym, errs_sym = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_sym, 1)
      self.assertTrue(
          any("outside repository root" in e for e in errs_sym), errs_sym
      )

      # 4. Malformed JSON and SARIF receipts fail closed
      (ws / ".workflow" / "google_style_gates.json").write_text(
          json.dumps({"enabled": True, "receiptPath": "bad.json"}),
          encoding="utf-8",
      )
      (ws / "bad.json").write_text("{not json", encoding="utf-8")
      rc_mal, errs_mal = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_mal, 1)
      self.assertTrue(any("Invalid JSON" in e for e in errs_mal), errs_mal)

      (ws / "bad.json").write_text(json.dumps({"runs": []}), encoding="utf-8")
      rc_sarif, errs_sarif = mod.evaluate_linter_gate(ws, ["app.py"], {})
      self.assertEqual(rc_sarif, 1)
      self.assertTrue(any("SARIF" in e for e in errs_sarif), errs_sarif)

      # 5. MAKEFLOW_GOOGLE_STYLE_* env overrides + whitespace-only treated as unset
      (ws / ".workflow" / "google_style_gates.json").unlink()
      rc_ws, errs_ws = mod.evaluate_linter_gate(
          ws,
          ["app.py"],
          {
              "MAKEFLOW_GOOGLE_STYLE_LINTER_ENABLED": "   ",
              "MAKEFLOW_GOOGLE_STYLE_REQUIRE_LINTER": "  ",
          },
      )
      self.assertEqual(rc_ws, 0, errs_ws)

      rc_bad_env, errs_bad_env = mod.evaluate_linter_gate(
          ws,
          ["app.py"],
          {"MAKEFLOW_GOOGLE_STYLE_LINTER_ENABLED": "maybe"},
      )
      self.assertEqual(rc_bad_env, 1)
      self.assertTrue(
          any("MAKEFLOW_GOOGLE_STYLE_LINTER_ENABLED" in e for e in errs_bad_env),
          errs_bad_env,
      )

      calls = []
      rc_env, errs_env = mod.evaluate_linter_gate(
          ws,
          ["app.py"],
          {
              "MAKEFLOW_GOOGLE_STYLE_LINTER_ENABLED": "true",
              "MAKEFLOW_GOOGLE_STYLE_LINTER": "ruff",
              "MAKEFLOW_GOOGLE_STYLE_REQUIRE_LINTER": "true",
          },
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=lambda argv, cwd, to: (calls.append(tuple(argv)) or 0, "", ""),
      )
      self.assertEqual(rc_env, 0, errs_env)
      self.assertEqual(len(calls), 1)
      self.assertEqual(calls[0][0], "ruff")

  def test_nbo5_java_source_url_and_nbo6_rubric_sentence_length(self) -> None:
    """NBO-5: Java reflection rule uses javaguide.html; NBO-6: critic_rubric.md sentences stay <= 25 words."""
    import re
    from lib.guards.semgrep_rules import load_yaml_document

    java_doc = load_yaml_document(
        (_PACK_DIR / "rules" / "java" / "google-style-java.yaml").read_text(
            encoding="utf-8"
        )
    )
    by_id = {r["id"]: r for r in java_doc["rules"]}
    self.assertEqual(
        by_id["google-style-java-unsafe-reflection"]["metadata"]["source_url"],
        "https://google.github.io/styleguide/javaguide.html",
    )

    rubric_text = (_PACK_DIR / "critic_rubric.md").read_text(encoding="utf-8")
    for line in rubric_text.splitlines():
      stripped = line.strip()
      if not stripped or stripped.startswith("#"):
        continue
      # Strip numbered prefix and bold lead-in label
      cleaned = re.sub(r"^\d+\.\s+\*\*[^*]+\*\*:\s*", "", stripped)
      for sent in re.split(r"(?<=[.!?])\s+", cleaned):
        sent = sent.strip()
        if not sent:
          continue
        words = sent.split()
        self.assertLessEqual(
            len(words),
            25,
            f"critic_rubric.md sentence exceeds 25 words ({len(words)}): {sent!r}",
        )

  def test_round2_nbo1_cpp_final_class_and_nbo2_clean_bash_cd_regex(
      self,
  ) -> None:
    """Round 2 NBO-1: C++11 final class implicit ctors fire while explicit/methods stay clean; NBO-2: no redundant (?!if\\s+)."""
    from lib.guards.semgrep_rules import load_yaml_document

    bash_doc = load_yaml_document(
        (_PACK_DIR / "rules" / "bash" / "google-style-bash.yaml").read_text(
            encoding="utf-8"
        )
    )
    bash_by_id = {r["id"]: r for r in bash_doc["rules"]}
    cd_regex = bash_by_id["google-style-bash-unchecked-cd"]["pattern-regex"]
    self.assertNotIn("(?!if\\s+)", cd_regex)

    hits = self._scan_temp_files({
        "bad_final_ctor.hpp": (
            "#ifndef BAD_FINAL_CTOR_HPP_\n"
            "#define BAD_FINAL_CTOR_HPP_\n"
            "class FinalWidget final {\n"
            " public:\n"
            "  FinalWidget(int size) : size_(size) {}\n"
            " private:\n"
            "  int size_;\n"
            "};\n"
            "class DerivedFinal final : public FinalWidget {\n"
            " public:\n"
            "  DerivedFinal(int size) : FinalWidget(size) {}\n"
            "};\n"
            "#endif\n"
        ),
        "clean_final_ctor.hpp": (
            "#ifndef CLEAN_FINAL_CTOR_HPP_\n"
            "#define CLEAN_FINAL_CTOR_HPP_\n"
            "#include <string>\n"
            "class CleanFinal final {\n"
            " public:\n"
            "  explicit CleanFinal(int size) : size_(size) {}\n"
            "  CleanFinal(const CleanFinal& other) : size_(other.size_) {}\n"
            "  std::string\n"
            "  FormatValue(int code) const { return std::to_string(code); }\n"
            " private:\n"
            "  int size_;\n"
            "};\n"
            "#endif\n"
        ),
        "clean_if_cd.sh": (
            "#!/usr/bin/env bash\n"
            "work() {\n"
            "  local dir=\"$1\"\n"
            "  if cd \"${dir}\"; then\n"
            "    pwd\n"
            "  fi\n"
            "  cd \"${dir}\" || return 1 # ok\n"
            "}\n"
        ),
    })
    self.assertIn(
        "google-style-cpp-implicit-single-arg-ctor",
        hits.get("bad_final_ctor.hpp", set()),
        hits,
    )
    self.assertNotIn(
        "google-style-cpp-implicit-single-arg-ctor",
        hits.get("clean_final_ctor.hpp", set()),
        hits,
    )
    self.assertNotIn(
        "google-style-bash-unchecked-cd",
        hits.get("clean_if_cd.sh", set()),
        hits,
    )


if __name__ == "__main__":
  unittest.main()

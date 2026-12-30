#!/usr/bin/env python3
"""Hermetic unit tests for the TigerBeetle TigerStyle compliance Scar Pack (GH-647)."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

_PACK_DIR = Path(_REPO_ROOT) / "packs" / "tigerstyle"
_TIGERBEETLE_REPO = "tigerbeetle/tigerbeetle"
_TIGER_STYLE_URL = (
    "https://github.com/tigerbeetle/tigerbeetle/blob/main/docs/TIGER_STYLE.md"
)
_EXPECTED_LANGUAGES = (
    "zig",
    "c",
    "cpp",
    "rust",
    "go",
)


class TestTigerStyleManifestScarsAndFreshness(unittest.TestCase):
  """Verifies opt-in isolation, Apache-2.0 provenance, 12 scars, SCAR-TOOL-0016 boundary, and freshness (GH-647)."""

  def test_default_config_keeps_tigerstyle_strictly_opt_in(self) -> None:
    """default_config.json leaves packs.enabled empty and tigerstyle stays inactive by default."""
    from lib.packs.scoping import resolve_active_packs

    default_cfg = json.loads(
        (Path(_REPO_ROOT) / "default_config.json").read_text(encoding="utf-8")
    )
    self.assertEqual(default_cfg["packs"]["enabled"], [])
    self.assertEqual(default_cfg["packs"]["paths"], [])

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / "main.zig").write_text("pub fn main() void {}\n", encoding="utf-8")
      (ws / "engine.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
      activation = resolve_active_packs(
          ticket_files=["main.zig", "engine.c"],
          config=default_cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertEqual(activation.active_packs, ())
      self.assertNotIn("tigerstyle", [p.id for p in activation.active_packs])

  def test_manifest_provenance_languages_waiver_policy_and_watchlist(
      self,
  ) -> None:
    """packs/tigerstyle/pack.json declares languages, Apache-2.0 provenance, gates, waivers, and watchlist."""
    from lib.packs.manifest import load_pack_manifest

    self.assertTrue(_PACK_DIR.is_dir(), f"Missing pack directory: {_PACK_DIR}")
    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.id, "tigerstyle")
    self.assertEqual(manifest.kind, "compliance")
    self.assertEqual(manifest.version, "1.0.0")
    self.assertEqual(manifest.languages, _EXPECTED_LANGUAGES)
    self.assertEqual(manifest.license, "Apache-2.0")
    self.assertEqual(manifest.rules_dir, "rules")
    self.assertEqual(manifest.critic_rubric, "critic_rubric.md")
    self.assertEqual(len(manifest.manifest_sha256), 64)

    raw_manifest = json.loads(
        (_PACK_DIR / "pack.json").read_text(encoding="utf-8")
    )
    provenance = raw_manifest.get("provenance")
    self.assertIsInstance(provenance, dict)
    self.assertIn("TigerStyle", provenance["standard"])
    self.assertEqual(provenance["url"], _TIGER_STYLE_URL)
    notice = provenance["licenseNotice"]
    self.assertIn("Apache-2.0", notice)
    self.assertIn("TigerBeetle", notice)

    gate_ids = [g.id for g in manifest.gates]
    self.assertEqual(
        gate_ids,
        ["tigerstyle-structural-metrics", "tigerstyle-native-toolchain"],
    )
    for gate in manifest.gates:
      self.assertEqual(gate.languages, _EXPECTED_LANGUAGES)

    self.assertIsNotNone(manifest.waiver_policy)
    assert manifest.waiver_policy is not None
    self.assertTrue(manifest.waiver_policy.allowed)
    self.assertTrue(manifest.waiver_policy.require_rationale)
    self.assertTrue(manifest.waiver_policy.require_approver)
    for rule_id in (
        "tigerstyle-c-unbounded-loop",
        "tigerstyle-cpp-unbounded-loop",
        "tigerstyle-rust-unbounded-loop",
        "tigerstyle-go-unbounded-loop",
    ):
      self.assertIn(rule_id, manifest.waiver_policy.non_waivable_rules)

    self.assertIsNotNone(manifest.watchlist)
    assert manifest.watchlist is not None
    watched_repos = [r.repo for r in manifest.watchlist.upstream_repos]
    self.assertIn(_TIGERBEETLE_REPO, watched_repos)
    watched_docs = [d.url for d in manifest.watchlist.upstream_docs]
    self.assertIn(_TIGER_STYLE_URL, watched_docs)
    probe_ids = [p.id for p in manifest.watchlist.smoke_probes]
    self.assertIn("python3-runtime-check", probe_ids)
    self.assertIn("zig-version-check", probe_ids)

  def test_twelve_scars_apache_provenance_parity_and_fts5_recall(self) -> None:
    """packs/tigerstyle/scars/ compiles cleanly into scars_registry.db with 1-to-1 parity and FTS5 recall."""
    from lib.packs.mounting import validate_pack_scars_parity
    from lib.scars.builder import load_scar_json_files
    from lib.scars.db import query_scars

    scars_dir = _PACK_DIR / "scars"
    db_path = _PACK_DIR / "scars_registry.db"
    self.assertTrue(scars_dir.is_dir(), f"Missing scars dir: {scars_dir}")
    self.assertTrue(db_path.is_file(), f"Missing compiled pack DB: {db_path}")

    loaded, errors = load_scar_json_files(str(scars_dir), pack_mode=True)
    self.assertEqual(errors, [], f"Scar JSON validation errors: {errors}")
    self.assertEqual(len(loaded), 12)

    expected_ids = {f"SCAR-PACK-TIGERSTYLE-{i:04d}" for i in range(1, 13)}
    actual_ids = {rec["id"] for _rel, rec in loaded}
    self.assertEqual(actual_ids, expected_ids)

    for _rel, rec in loaded:
      self.assertEqual(rec["license"], "Apache-2.0", rec["id"])
      self.assertIn("Apache-2.0", rec["reference_source"], rec["id"])
      self.assertIn("TigerBeetle", rec["reference_source"], rec["id"])
      self.assertEqual(rec["reference_url"], _TIGER_STYLE_URL, rec["id"])
      self.assertEqual(tuple(rec["languages"]), _EXPECTED_LANGUAGES, rec["id"])
      self.assertGreaterEqual(len(rec["keywords"]), 5, rec["id"])

    parity = validate_pack_scars_parity(str(_PACK_DIR), pack_id="tigerstyle")
    self.assertIsNotNone(parity)
    assert parity is not None
    self.assertTrue(parity.in_sync, parity.validation_errors)
    self.assertEqual(parity.json_count, 12)
    self.assertEqual(parity.db_makeflow_count, 12)

    for query_text, expected_id in (
        ("bounded loop pagination", "SCAR-PACK-TIGERSTYLE-0001"),
        ("paired assertions read write", "SCAR-PACK-TIGERSTYLE-0002"),
        ("static memory startup pool", "SCAR-PACK-TIGERSTYLE-0005"),
        ("unit suffix big endian naming", "SCAR-PACK-TIGERSTYLE-0011"),
    ):
      hits = query_scars(
          str(db_path),
          query=query_text,
          language="zig",
          workflow_phase="Target 20: plan",
      )
      hit_ids = [h["id"] for h in hits]
      self.assertIn(
          expected_id,
          hit_ids,
          f"Expected {expected_id} for query {query_text!r}, got {hit_ids}",
      )

  def test_scar_tool_0016_boundary_documented_in_scar_and_rubric(self) -> None:
    """SCAR-PACK-TIGERSTYLE-0001 and critic_rubric.md clarify bounds versus SCAR-TOOL-0016 silent truncation."""
    scar_0001 = json.loads(
        (_PACK_DIR / "scars" / "SCAR-PACK-TIGERSTYLE-0001.json").read_text(
            encoding="utf-8"
        )
    )
    scar_text = " ".join(
        str(scar_0001.get(k, ""))
        for k in ("wound", "trap", "circuit_breaker", "reflex", "socratic_probe")
    )
    self.assertIn("SCAR-TOOL-0016", scar_text)
    self.assertIn("paginate", scar_text.lower())

    rubric_path = _PACK_DIR / "critic_rubric.md"
    self.assertTrue(rubric_path.is_file(), f"Missing critic rubric: {rubric_path}")
    rubric_text = rubric_path.read_text(encoding="utf-8")
    self.assertIn("Apache-2.0", rubric_text)
    self.assertIn("TigerBeetle", rubric_text)
    self.assertIn("SCAR-TOOL-0016", rubric_text)
    self.assertIn("paired", rubric_text.lower())
    self.assertIn("state-machine", rubric_text.lower())
    self.assertIn("paginate", rubric_text.lower())
    self.assertIn("nonWaivableRules", rubric_text)

  def test_watchlist_freshness_tracks_tigerbeetle_offline(self) -> None:
    """check_pack_freshness tracks tigerbeetle/tigerbeetle and docs/TIGER_STYLE.md cleanly offline."""
    from lib.packs.freshness import (
        HttpResponse,
        ProbeExecutionResult,
        check_pack_freshness,
    )

    seen_urls = []

    def _fake_http(method, url, headers, timeout):
      _ = (method, headers, timeout)
      seen_urls.append(url)
      if "api.github.com/repos/" in url and "/commits/" in url:
        body = json.dumps({"sha": "b" * 40}).encode("utf-8")
        return HttpResponse(200, {"Content-Type": "application/json"}, body, url)
      if "api.github.com/repos/" in url:
        body = json.dumps({"tag_name": "0.16.0"}).encode("utf-8")
        return HttpResponse(200, {"Content-Type": "application/json"}, body, url)
      return HttpResponse(
          200,
          {
              "ETag": '"tigerstyle-etag"',
              "Last-Modified": "Mon, 29 Dec 2026 00:00:00 GMT",
          },
          b"# TigerStyle\nSafety, performance, developer experience.\n",
          url,
      )

    def _probe_runner(probe, _timeout):
      if probe.binary == "zig":
        return ProbeExecutionResult(
            exit_code=None,
            stdout="",
            stderr="",
            missing_binary=True,
        )
      return ProbeExecutionResult(
          exit_code=0,
          stdout="Python 3.13.5\n",
          stderr="",
          missing_binary=False,
      )

    report = check_pack_freshness(
        str(_PACK_DIR),
        http_client=_fake_http,
        probe_runner=_probe_runner,
        today_iso="2026-12-29",
    )
    self.assertTrue(report.has_watchlist)
    self.assertEqual(report.pack_id, "tigerstyle")
    self.assertEqual(report.errors, ())
    self.assertEqual([r.repo for r in report.repos], [_TIGERBEETLE_REPO])
    self.assertIn(_TIGER_STYLE_URL, [d.url for d in report.docs])
    self.assertTrue(
        any(_TIGERBEETLE_REPO in url for url in seen_urls),
        f"Expected GitHub API call for {_TIGERBEETLE_REPO}, got {seen_urls}",
    )
    probes_by_id = {p.id: p.status for p in report.probes}
    self.assertEqual(probes_by_id["python3-runtime-check"], "PASSED")
    self.assertEqual(probes_by_id["zig-version-check"], "SKIPPED_MISSING_BINARY")


class TestTigerStyleSemgrepRulesAndFixtures(unittest.TestCase):
  """Verifies all 8 C/C++/Rust/Go Semgrep YAML rule files and positive/negative fixtures (GH-647)."""

  _EXPECTED_RULE_RELPATHS = (
      "c/unbounded-loops-and-alloc.yaml",
      "c/fixed-width-and-control-flow.yaml",
      "cpp/unbounded-loops-and-alloc.yaml",
      "cpp/fixed-width-and-control-flow.yaml",
      "rust/unbounded-loops-and-alloc.yaml",
      "rust/fixed-width-and-control-flow.yaml",
      "go/unbounded-loops-and-alloc.yaml",
      "go/fixed-width-and-control-flow.yaml",
  )

  def test_all_eight_rule_files_validate_with_apache_metadata_and_no_generic(
      self,
  ) -> None:
    """All 8 rule files pass YAML and offline Semgrep validation with Apache-2.0 metadata and no generic rules."""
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
    self.assertEqual(len(res.rules), 24)

    for rule_path in discovered:
      doc = load_yaml_document(Path(rule_path).read_text(encoding="utf-8"))
      self.assertIsInstance(doc, dict)
      for rule in doc.get("rules", []):
        langs = [str(x).strip().lower() for x in rule.get("languages", [])]
        self.assertNotIn("generic", langs, f"Rule {rule['id']} must not use generic")
        self.assertNotIn("regex", langs, f"Rule {rule['id']} must not use regex")
        meta = rule.get("metadata") or {}
        self.assertEqual(meta.get("license"), "Apache-2.0", rule["id"])
        self.assertEqual(meta.get("standard"), "TigerBeetle TigerStyle", rule["id"])
        self.assertEqual(meta.get("source_url"), _TIGER_STYLE_URL, rule["id"])
        self.assertTrue(
            str(meta.get("scar_id", "")).startswith("SCAR-PACK-TIGERSTYLE-"),
            f"Rule {rule['id']} missing tigerstyle scar_id: {meta}",
        )

    if find_optional_tool("semgrep", repo_root=_REPO_ROOT):
      sg_status, sg_errs = validate_rules_with_semgrep(
          str(rules_dir),
          repo_root=_REPO_ROOT,
          exclude_non_rule_dirs=True,
      )
      self.assertEqual(sg_status, "PASSED", sg_errs)

  def test_positive_and_negative_fixtures_with_offline_semgrep(self) -> None:
    """Offline Semgrep fires all 24 expected rules on positive fixtures and zero on clean negative fixtures."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.guards.semgrep_rules import (
        PACK_NON_RULE_DIRS,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    tests_dir = _PACK_DIR / "rules" / "tests"
    self.assertTrue(tests_dir.is_dir(), f"Missing rules/tests dir: {tests_dir}")

    fixture_expectations = {
        "positive_c.c": {
            "tigerstyle-c-unbounded-loop",
            "tigerstyle-c-dynamic-heap-alloc",
            "tigerstyle-c-direct-recursion",
            "tigerstyle-c-arch-dependent-int-in-struct",
            "tigerstyle-c-compound-negated-condition",
            "tigerstyle-c-switch-missing-default",
        },
        "positive_cpp.cpp": {
            "tigerstyle-cpp-unbounded-loop",
            "tigerstyle-cpp-dynamic-heap-alloc",
            "tigerstyle-cpp-direct-recursion",
            "tigerstyle-cpp-arch-dependent-int-in-struct",
            "tigerstyle-cpp-compound-negated-condition",
            "tigerstyle-cpp-switch-missing-default",
        },
        "positive_rust.rs": {
            "tigerstyle-rust-unbounded-loop",
            "tigerstyle-rust-dynamic-alloc-in-loop",
            "tigerstyle-rust-direct-recursion",
            "tigerstyle-rust-usize-in-struct",
            "tigerstyle-rust-compound-negated-condition",
            "tigerstyle-rust-ignored-result",
        },
        "positive_go.go": {
            "tigerstyle-go-unbounded-loop",
            "tigerstyle-go-dynamic-alloc-in-loop",
            "tigerstyle-go-direct-recursion",
            "tigerstyle-go-bare-int-in-struct",
            "tigerstyle-go-compound-negated-condition",
            "tigerstyle-go-ignored-error-or-fallthrough",
        },
    }
    negative_fixtures = (
        "negative_c.c",
        "negative_cpp.cpp",
        "negative_rust.rs",
        "negative_go.go",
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
      short_id = finding.rule_id.rsplit(".", 1)[-1]
      hits_by_file.setdefault(fname, set()).add(short_id)

    for fname, expected_ids in fixture_expectations.items():
      actual = hits_by_file.get(fname, set())
      missing = sorted(expected_ids - actual)
      self.assertEqual(
          missing,
          [],
          f"{fname} missed expected rules {missing}; fired={sorted(actual)}",
      )

    neg_paths = [tests_dir / fname for fname in negative_fixtures]
    neg_scan = _scan_targets(neg_paths)
    self.assertEqual(
        neg_scan.status,
        "PASSED",
        f"Clean negative fixtures fired unexpected findings: "
        f"{[(f.path, f.line, f.rule_id) for f in neg_scan.findings]}",
    )
    self.assertEqual(len(neg_scan.findings), 0)


class TestTigerStyleGatesAndCompliance(unittest.TestCase):
  """Verifies structural metrics gate, optional native toolchain gate, and Zig/C compliance receipts (GH-647)."""

  @staticmethod
  def _load_gate_module(module_name: str, rel_path: str):
    import importlib.util

    gate_path = _PACK_DIR / rel_path
    spec = importlib.util.spec_from_file_location(module_name, str(gate_path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod

  @staticmethod
  def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

  def test_structural_metrics_gate_enforces_70_line_limit_and_ignores_comments_strings(
      self,
  ) -> None:
    """check_tigerstyle_metrics flags functions over 70 lines and ignores braces/asserts in comments and strings."""
    mod = self._load_gate_module(
        "tigerstyle_metrics_gate", "gates/check_tigerstyle_metrics.py"
    )

    # 70-line Zig function with 2 real assertions passes
    body_lines_ok = [
        "    std.debug.assert(limit_max <= 64);",
        "    std.debug.assert(limit_max > 0);",
    ] + [f"    const v_{i}: u32 = {i}; _ = v_{i};" for i in range(66)]
    zig_70 = "pub fn bounded_ok(limit_max: u32) void {\n" + "\n".join(body_lines_ok) + "\n}\n"
    self.assertEqual(len(zig_70.splitlines()), 70)
    self.assertEqual(mod.evaluate_source(zig_70, "src/ok.zig"), [])

    # 71-line Zig function fails 70-line limit
    body_lines_bad = [
        "    std.debug.assert(limit_max <= 64);",
        "    std.debug.assert(limit_max > 0);",
    ] + [f"    const v_{i}: u32 = {i}; _ = v_{i};" for i in range(67)]
    zig_71 = "pub fn too_long_fn(limit_max: u32) void {\n" + "\n".join(body_lines_bad) + "\n}\n"
    self.assertEqual(len(zig_71.splitlines()), 71)
    violations_71 = mod.evaluate_source(zig_71, "src/too_long.zig")
    self.assertTrue(
        any("71 lines" in v.message and "70" in v.message for v in violations_71),
        f"Expected 70-line limit violation, got {violations_71}",
    )

    # Fake braces and fake assert() calls inside comments and strings must not count
    tricky_c = (
        "void tricky_comments(uint32_t x) {\n"
        "  // assert(x > 0); assert(x < 10); } } }\n"
        "  /* assert(x > 0); while (1) { } */\n"
        '  const char *msg = "assert(x > 0); { { } }";\n'
        "  uint32_t a = x + 1;\n"
        "  uint32_t b = a + 2;\n"
        "  uint32_t c = b + 3;\n"
        "  uint32_t d = c + 4;\n"
        "  uint32_t e = d + 5;\n"
        "  uint32_t f = e + 6;\n"
        "  uint32_t g = f + 7;\n"
        "  uint32_t h = g + 8;\n"
        "  (void)msg;\n"
        "  (void)h;\n"
        "}\n"
    )
    tricky_violations = mod.evaluate_source(tricky_c, "src/tricky.c")
    self.assertTrue(
        any("assertion" in v.message.lower() for v in tricky_violations),
        f"Expected missing assertion density violation when asserts are only in comments/strings, got {tricky_violations}",
    )

  def test_structural_metrics_gate_enforces_assertion_density_and_zig_lexical_rules(
      self,
  ) -> None:
    """check_tigerstyle_metrics enforces assertion density and Zig unbounded loop, recursion, and negated compound checks."""
    mod = self._load_gate_module(
        "tigerstyle_metrics_gate", "gates/check_tigerstyle_metrics.py"
    )

    # Short trivial helper (< 10 body lines) passes without 2 assertions
    short_zig = "pub fn add_u32(a: u32, b: u32) u32 {\n    return a + b;\n}\n"
    self.assertEqual(mod.evaluate_source(short_zig, "src/short.zig"), [])

    # Zig file violating unbounded while(true), direct recursion, and negated compound condition
    bad_zig = (
        "const std = @import(\"std\");\n"
        "pub fn walk_bad(depth: u32, ready: bool, valid: bool) u32 {\n"
        "    std.debug.assert(depth <= 64);\n"
        "    std.debug.assert(depth >= 0);\n"
        "    if (!(ready and valid)) {\n"
        "        return 0;\n"
        "    }\n"
        "    while (true) {\n"
        "        break;\n"
        "    }\n"
        "    if (depth == 0) return 0;\n"
        "    return walk_bad(depth - 1, ready, valid);\n"
        "}\n"
    )
    zig_violations = mod.evaluate_source(bad_zig, "src/bad.zig")
    joined = "\n".join(v.message.lower() for v in zig_violations)
    self.assertIn("unbounded", joined, zig_violations)
    self.assertIn("recursion", joined, zig_violations)
    self.assertIn("negated compound", joined, zig_violations)

    # Compliant Zig file passes cleanly
    good_zig = (
        "const std = @import(\"std\");\n"
        "pub fn walk_good(limit_max: u32, ready: bool, valid: bool) u32 {\n"
        "    std.debug.assert(limit_max <= 64);\n"
        "    if (ready) {\n"
        "        if (!valid) return 0;\n"
        "    } else {\n"
        "        return 0;\n"
        "    }\n"
        "    var idx: u32 = 0;\n"
        "    while (idx < limit_max) : (idx += 1) {}\n"
        "    std.debug.assert(idx == limit_max);\n"
        "    return idx;\n"
        "}\n"
    )
    self.assertEqual(mod.evaluate_source(good_zig, "src/good.zig"), [])

    # Config file override (.workflow/tigerstyle_gates.json) works cleanly via evaluate_workspace
    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / "src").mkdir(parents=True, exist_ok=True)
      (ws / "src" / "small.zig").write_text(
          "pub fn six_lines(x: u32) u32 {\n"
          "    const a = x + 1;\n"
          "    const b = a + 1;\n"
          "    const c = b + 1;\n"
          "    return c;\n"
          "}\n",
          encoding="utf-8",
      )
      self._write_json(
          ws / ".workflow" / "tigerstyle_gates.json",
          {"maxFunctionLines": 5, "minAssertionsPerFunction": 0},
      )
      rc, errs = mod.evaluate_workspace(ws, ["src/small.zig", "../escape.zig"], env={})
      self.assertEqual(rc, 1)
      self.assertTrue(any("limit is 5" in e for e in errs), errs)

  def test_optional_toolchain_gate_disabled_allowlisted_missing_and_fail_closed(
      self,
  ) -> None:
    """check_tigerstyle_toolchain is opt-in, runs allowlisted tools with shell=False, and fails closed on bad inputs."""
    mod = self._load_gate_module(
        "tigerstyle_toolchain_gate", "gates/check_tigerstyle_toolchain.py"
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)

      # 1. Disabled by default -> exit 0 without calling runner
      called = []

      def _fake_runner(argv, cwd, timeout):
        called.append((tuple(argv), cwd, timeout))
        return 0, "ok", ""

      rc_off, errs_off = mod.evaluate_toolchain_gate(
          ws,
          matched_files=["src/main.zig"],
          env={},
          which_fn=lambda _b: "/usr/bin/zig",
          runner_fn=_fake_runner,
      )
      self.assertEqual(rc_off, 0, errs_off)
      self.assertEqual(called, [])

      # 2. Enabled with allowlisted zig-build runs exact argv
      self._write_json(
          ws / ".workflow" / "tigerstyle_gates.json",
          {"toolchainGate": {"enabled": True, "tool": "zig-build"}},
      )
      rc_ok, errs_ok = mod.evaluate_toolchain_gate(
          ws,
          matched_files=["src/main.zig"],
          env={},
          which_fn=lambda _b: "/usr/bin/zig",
          runner_fn=_fake_runner,
      )
      self.assertEqual(rc_ok, 0, errs_ok)
      self.assertEqual(len(called), 1)
      self.assertEqual(called[0][0], ("zig", "build"))

      # 3. Missing optional binary skips when requireTool=False, fails closed when requireTool=True
      rc_skip, errs_skip = mod.evaluate_toolchain_gate(
          ws,
          matched_files=["src/main.zig"],
          env={},
          which_fn=lambda _b: None,
          runner_fn=_fake_runner,
      )
      self.assertEqual(rc_skip, 0, errs_skip)

      self._write_json(
          ws / ".workflow" / "tigerstyle_gates.json",
          {
              "toolchainGate": {
                  "enabled": True,
                  "tool": "zig-build",
                  "requireTool": True,
              }
          },
      )
      rc_req, errs_req = mod.evaluate_toolchain_gate(
          ws,
          matched_files=["src/main.zig"],
          env={},
          which_fn=lambda _b: None,
          runner_fn=_fake_runner,
      )
      self.assertEqual(rc_req, 1)
      self.assertTrue(any("zig" in e.lower() for e in errs_req), errs_req)

      # 4. Non-allowlisted tool fails closed without invoking runner
      called.clear()
      self._write_json(
          ws / ".workflow" / "tigerstyle_gates.json",
          {"toolchainGate": {"enabled": True, "tool": "sh -c evil"}},
      )
      rc_bad_tool, errs_bad_tool = mod.evaluate_toolchain_gate(
          ws,
          matched_files=["src/main.zig"],
          env={},
          which_fn=lambda _b: "/bin/sh",
          runner_fn=_fake_runner,
      )
      self.assertEqual(rc_bad_tool, 1)
      self.assertEqual(called, [])
      self.assertTrue(any("allowlisted" in e.lower() for e in errs_bad_tool), errs_bad_tool)

      # 5. Receipt validation: clean JSON receipt passes, warnings>0 fails, path traversal fails
      self._write_json(
          ws / "build-warnings.json",
          {"tool": "zig-build", "errors": 0, "warnings": 0},
      )
      self._write_json(
          ws / ".workflow" / "tigerstyle_gates.json",
          {
              "toolchainGate": {
                  "enabled": True,
                  "receiptPath": "build-warnings.json",
              }
          },
      )
      rc_rec_ok, errs_rec_ok = mod.evaluate_toolchain_gate(
          ws, matched_files=["src/main.zig"], env={}
      )
      self.assertEqual(rc_rec_ok, 0, errs_rec_ok)

      self._write_json(
          ws / "build-warnings.json",
          {"tool": "zig-build", "errors": 0, "warnings": 2},
      )
      rc_rec_fail, errs_rec_fail = mod.evaluate_toolchain_gate(
          ws, matched_files=["src/main.zig"], env={}
      )
      self.assertEqual(rc_rec_fail, 1)
      self.assertTrue(any("warning" in e.lower() for e in errs_rec_fail), errs_rec_fail)

      self._write_json(
          ws / ".workflow" / "tigerstyle_gates.json",
          {
              "toolchainGate": {
                  "enabled": True,
                  "receiptPath": "../outside.json",
              }
          },
      )
      rc_trav, errs_trav = mod.evaluate_toolchain_gate(
          ws, matched_files=["src/main.zig"], env={}
      )
      self.assertEqual(rc_trav, 1)
      self.assertTrue(any("outside" in e.lower() for e in errs_trav), errs_trav)

  def test_zig_ticket_compliance_receipt_discloses_non_ast_coverage_and_runs_gate(
      self,
  ) -> None:
    """Zig ticket reports hasSemgrepAst=False, active gates+scars+critic_rubric, and enforces structural gate."""
    from lib.packs.compliance import evaluate_pack_compliance

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      state_dir = ws / ".workflow" / "state"
      state_dir.mkdir(parents=True, exist_ok=True)
      zig_file = ws / "src" / "engine.zig"
      zig_file.parent.mkdir(parents=True, exist_ok=True)
      zig_file.write_text(
          "const std = @import(\"std\");\n"
          "pub fn step_bounded(limit_max: u32) u32 {\n"
          "    std.debug.assert(limit_max <= 32);\n"
          "    var i: u32 = 0;\n"
          "    while (i < limit_max) : (i += 1) {}\n"
          "    std.debug.assert(i == limit_max);\n"
          "    return i;\n"
          "}\n",
          encoding="utf-8",
      )

      def _cfg(mode: str):
        return {
            "packs": {
                "enabled": ["tigerstyle"],
                "disabled": [],
                "paths": [],
                "enforcement": mode,
                "gateEnvAllowlist": [],
                "overrides": {},
            }
        }

      ev_clean = evaluate_pack_compliance(
          ticket_files=["src/engine.zig"],
          config=_cfg("strict"),
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          plugin_root=_REPO_ROOT,
          today_iso="2026-12-29",
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(ev_clean.ok, ev_clean.errors)
      assert ev_clean.payload is not None
      cov_by_lang = {
          row["language"]: row for row in ev_clean.payload["languageCoverage"]
      }
      self.assertIn("zig", cov_by_lang)
      zig_cov = cov_by_lang["zig"]
      self.assertFalse(zig_cov["hasSemgrepAst"])
      self.assertTrue(zig_cov["hasGates"])
      self.assertTrue(zig_cov["hasScars"])
      self.assertTrue(zig_cov["hasCriticRubric"])
      self.assertIn("No Semgrep AST rules ran for zig", zig_cov["disclosure"])
      self.assertIn("gates", zig_cov["disclosure"])
      self.assertIn("scars + critic_rubric", zig_cov["disclosure"])

      # Now introduce a Zig unbounded loop violation -> strict mode blocks, advisory passes with diagnostics
      zig_file.write_text(
          "const std = @import(\"std\");\n"
          "pub fn spin_bad() void {\n"
          "    std.debug.assert(true);\n"
          "    std.debug.assert(true);\n"
          "    while (true) { break; }\n"
          "}\n",
          encoding="utf-8",
      )
      ev_adv = evaluate_pack_compliance(
          ticket_files=["src/engine.zig"],
          config=_cfg("advisory"),
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          plugin_root=_REPO_ROOT,
          today_iso="2026-12-29",
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(ev_adv.ok, ev_adv.errors)
      assert ev_adv.payload is not None
      self.assertGreaterEqual(
          len(ev_adv.payload.get("advisoryDiagnostics") or []), 1
      )

      ev_strict = evaluate_pack_compliance(
          ticket_files=["src/engine.zig"],
          config=_cfg("strict"),
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          plugin_root=_REPO_ROOT,
          today_iso="2026-12-29",
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_strict.ok)

  def test_c_ticket_strict_mode_and_non_waivable_unbounded_loop_rejection(
      self,
  ) -> None:
    """tigerstyle activates under advisory/strict modes on C and rejects waivers on non-waivable unbounded loop rule."""
    from lib.optional_tools import find_optional_tool
    from lib.packs.compliance import evaluate_pack_compliance

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if not semgrep_bin:
      self.skipTest("semgrep CLI not installed in PATH or .venv")

    semgrep_dir = os.path.dirname(os.path.abspath(semgrep_bin))
    test_env = dict(os.environ)
    existing_path = test_env.get("PATH", "")
    test_env["PATH"] = (
        f"{semgrep_dir}{os.pathsep}{existing_path}"
        if existing_path
        else semgrep_dir
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      state_dir = ws / ".workflow" / "state"
      state_dir.mkdir(parents=True, exist_ok=True)
      c_file = ws / "loop.c"
      c_file.write_text(
          "void bad_loop(void) {\n"
          "  while (1) {\n"
          "    break;\n"
          "  }\n"
          "}\n",
          encoding="utf-8",
      )

      def _cfg(mode: str):
        return {
            "packs": {
                "enabled": ["tigerstyle"],
                "disabled": [],
                "paths": [],
                "enforcement": mode,
                "gateEnvAllowlist": [],
                "overrides": {},
            }
        }

      ev_adv = evaluate_pack_compliance(
          ticket_files=["loop.c"],
          config=_cfg("advisory"),
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          plugin_root=_REPO_ROOT,
          env=test_env,
          today_iso="2026-12-29",
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(ev_adv.ok, ev_adv.errors)
      assert ev_adv.payload is not None
      self.assertEqual(ev_adv.payload["activePacks"][0]["id"], "tigerstyle")
      cov_by_lang = {
          row["language"]: row for row in ev_adv.payload["languageCoverage"]
      }
      self.assertTrue(cov_by_lang["c"]["hasSemgrepAst"])

      ev_strict = evaluate_pack_compliance(
          ticket_files=["loop.c"],
          config=_cfg("strict"),
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          plugin_root=_REPO_ROOT,
          env=test_env,
          today_iso="2026-12-29",
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_strict.ok)

      self._write_json(
          state_dir / "ticket_packs.json",
          {
              "enabled": ["tigerstyle"],
              "waivers": [
                  {
                      "packId": "tigerstyle",
                      "ruleId": "tigerstyle-c-unbounded-loop",
                      "approver": "alice",
                      "rationale": "Attempting forbidden waiver",
                      "approvedAt": "2026-12-29",
                      "expiresAt": "2027-01-10",
                  }
              ],
          },
      )
      ev_denied = evaluate_pack_compliance(
          ticket_files=["loop.c"],
          config=_cfg("strict"),
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          plugin_root=_REPO_ROOT,
          env=test_env,
          today_iso="2026-12-29",
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_denied.ok)
      self.assertTrue(
          any("non-waivable" in e.lower() for e in ev_denied.errors),
          ev_denied.errors,
      )


class TestTigerStyleDiscoveryAndDocsSync(unittest.TestCase):
  """Verifies bundled discovery, CLI validate, coverage matrix, docs, and doc_references ledger (GH-647)."""

  def test_bundled_discovery_cli_validate_and_coverage_matrix(self) -> None:
    """packs/tigerstyle/ is discovered as bundled, passes scar_pack.py validate, and covers target languages."""
    import io
    from lib.optional_tools import find_optional_tool
    from lib.packs.cli import ScarPackScript
    from lib.packs.discovery import discover_installed_packs
    from lib.packs.management import compute_pack_coverage

    bundled = discover_installed_packs(plugin_root=_REPO_ROOT)
    by_id = {dp.manifest.id: dp for dp in bundled}
    self.assertIn("tigerstyle", by_id)
    self.assertEqual(by_id["tigerstyle"].source, "bundled")

    out = io.StringIO()
    err = io.StringIO()
    rc = ScarPackScript().execute(
        ["validate", str(_PACK_DIR), "--workspace", _REPO_ROOT, "--json"],
        stdout=out,
        stderr=err,
    )
    self.assertEqual(rc, 0, f"stdout={out.getvalue()}\nstderr={err.getvalue()}")
    payload = json.loads(out.getvalue())
    self.assertTrue(payload["ok"], payload["errors"])
    checks = payload["checks"]
    self.assertEqual(checks["manifest"], "PASSED")
    self.assertEqual(checks["watchlist"], "PASSED")
    self.assertEqual(checks["gates"], "PASSED")
    self.assertEqual(checks["scars_json"], "PASSED")
    self.assertEqual(checks["scars_parity"], "PASSED")
    if find_optional_tool("semgrep", repo_root=_REPO_ROOT):
      self.assertEqual(checks["semgrep_rules"], "PASSED")

    coverage = compute_pack_coverage(
        workspace_dir=_REPO_ROOT, plugin_root=_REPO_ROOT
    )
    self.assertIn("tigerstyle", coverage["packs"])
    cells_by_lang = {
        row["language"]: row["packs"]["tigerstyle"]
        for row in coverage["matrix"]
    }
    for lang in ("c", "cpp", "rust", "go"):
      self.assertIn(lang, cells_by_lang)
      cell = cells_by_lang[lang]
      for field in ("rules", "gates", "scars", "criticRubric"):
        self.assertTrue(
            cell[field],
            f"Expected {field}=True for {lang} in tigerstyle coverage cell {cell!r}",
        )

  def test_docs_and_doc_references_ledger_track_tigerstyle_pack(self) -> None:
    """docs/scar-packs.md, docs/index.md, and .workflow/doc_references.json track packs/tigerstyle/."""
    from lib.doc_refs import load_ledger

    scar_packs_doc = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    index_doc = (Path(_REPO_ROOT) / "docs" / "index.md").read_text(
        encoding="utf-8"
    )
    self.assertIn("packs/tigerstyle/", scar_packs_doc)
    self.assertIn("tigerstyle_gates.json", scar_packs_doc)
    self.assertIn("SCAR-TOOL-0016", scar_packs_doc)
    self.assertIn("enable tigerstyle", scar_packs_doc)
    self.assertIn("build packs/tigerstyle", scar_packs_doc)
    self.assertIn("validate packs/tigerstyle", scar_packs_doc)
    self.assertIn(_TIGER_STYLE_URL, scar_packs_doc)
    self.assertIn("packs/tigerstyle/", index_doc)

    ledger = load_ledger(Path(_REPO_ROOT) / ".workflow" / "doc_references.json")
    self.assertIn(_TIGER_STYLE_URL, ledger.links)
    self.assertIn("tigerstyle", ledger.links[_TIGER_STYLE_URL].scope_keys)
    repo_url = f"https://github.com/{_TIGERBEETLE_REPO}"
    self.assertIn(repo_url, ledger.links)
    self.assertIn("tigerstyle", ledger.links[repo_url].scope_keys)


class TestTigerStyleRound1RemediationRegressions(unittest.TestCase):
  """Regression tests for Round 1 BLOCKER-1..5 and NBO-1..4 (GH-647)."""

  @staticmethod
  def _load_gate_module(module_name: str, rel_path: str):
    import importlib.util

    gate_path = _PACK_DIR / rel_path
    spec = importlib.util.spec_from_file_location(module_name, str(gate_path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod

  @staticmethod
  def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

  def test_blocker1_c_cpp_nested_switch_and_struct_comments_precision(
      self,
  ) -> None:
    """C/C++ switch-missing-default and arch-dependent-int-in-struct handle nested braces and comments cleanly."""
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
      clean_c = ws / "clean_nested.c"
      clean_c.write_text(
          "#include <stdint.h>\n"
          "struct CleanHeader {\n"
          "  /* Avoid bare int count; or size_t length; on the wire. */\n"
          "  union { uint32_t raw; uint8_t bytes[4]; } payload;\n"
          "  uint64_t id;\n"
          "};\n"
          "uint32_t dispatch_clean(uint32_t mode, uint32_t flag) {\n"
          "  switch (mode) {\n"
          "    case 1U: {\n"
          "      if (flag > 0U) {\n"
          "        return 10U;\n"
          "      }\n"
          "      break;\n"
          "    }\n"
          "    default:\n"
          "      return 0U;\n"
          "  }\n"
          "  return 0U;\n"
          "}\n",
          encoding="utf-8",
      )
      clean_cpp = ws / "clean_nested.cpp"
      clean_cpp.write_text(
          "#include <cstdint>\n"
          "struct CleanRecord {\n"
          "  // Never use int version; or size_t payload_bytes; here.\n"
          "  union { uint32_t raw; uint8_t bytes[4]; } header;\n"
          "  uint64_t seq;\n"
          "};\n"
          "uint32_t dispatch_clean(uint32_t mode, uint32_t flag) {\n"
          "  switch (mode) {\n"
          "    case 1U: {\n"
          "      if (flag > 0U) {\n"
          "        return 10U;\n"
          "      }\n"
          "      break;\n"
          "    }\n"
          "    default:\n"
          "      return 0U;\n"
          "  }\n"
          "  return 0U;\n"
          "}\n",
          encoding="utf-8",
      )
      bad_c = ws / "bad_nested.c"
      bad_c.write_text(
          "#include <stdint.h>\n"
          "struct BadAfterUnion {\n"
          "  union { uint32_t raw; } u;\n"
          "  int count;\n"
          "};\n"
          "uint32_t dispatch_bad(uint32_t mode, uint32_t flag) {\n"
          "  switch (mode) {\n"
          "    case 1U: {\n"
          "      if (flag > 0U) {\n"
          "        return 10U;\n"
          "      }\n"
          "      break;\n"
          "    }\n"
          "  }\n"
          "  return 0U;\n"
          "}\n",
          encoding="utf-8",
      )
      bad_cpp = ws / "bad_nested.cpp"
      bad_cpp.write_text(
          "#include <cstdint>\n"
          "struct BadAfterUnionCpp {\n"
          "  union { uint32_t raw; } u;\n"
          "  long offset;\n"
          "};\n"
          "uint32_t dispatch_bad(uint32_t mode, uint32_t flag) {\n"
          "  switch (mode) {\n"
          "    case 1U: {\n"
          "      if (flag > 0U) {\n"
          "        return 10U;\n"
          "      }\n"
          "      break;\n"
          "    }\n"
          "  }\n"
          "  return 0U;\n"
          "}\n",
          encoding="utf-8",
      )

      clean_scan = run_semgrep_scan(
          targets=[str(clean_c), str(clean_cpp)],
          repo_root=str(ws),
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(
          clean_scan.status,
          "PASSED",
          f"Clean nested switch/struct fired false positives: "
          f"{[(f.path, f.line, f.rule_id) for f in clean_scan.findings]}",
      )

      bad_scan = run_semgrep_scan(
          targets=[str(bad_c), str(bad_cpp)],
          repo_root=str(ws),
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(bad_scan.status, "VIOLATIONS", bad_scan.errors)
      hits = {}
      for f in bad_scan.findings:
        hits.setdefault(os.path.basename(f.path), set()).add(
            f.rule_id.rsplit(".", 1)[-1]
        )
      self.assertEqual(
          hits.get("bad_nested.c"),
          {
              "tigerstyle-c-arch-dependent-int-in-struct",
              "tigerstyle-c-switch-missing-default",
          },
      )
      self.assertEqual(
          hits.get("bad_nested.cpp"),
          {
              "tigerstyle-cpp-arch-dependent-int-in-struct",
              "tigerstyle-cpp-switch-missing-default",
          },
      )

  def test_blocker2_zig_error_set_go_interface_and_generic_functions(
      self,
  ) -> None:
    """check_tigerstyle_metrics extracts Zig error{...}!T, Go interface{}/struct{}, and Rust/Go generic functions."""
    mod = self._load_gate_module(
        "tigerstyle_metrics_gate", "gates/check_tigerstyle_metrics.py"
    )

    # Zig inline error-set return type with missing assertions and recursion
    zig_errset = (
        "pub fn open_slot(depth: u32) error{ NotFound, Busy }!u32 {\n"
        "    const a: u32 = depth + 1;\n"
        "    const b: u32 = a + 1;\n"
        "    const c: u32 = b + 1;\n"
        "    const d: u32 = c + 1;\n"
        "    const e: u32 = d + 1;\n"
        "    const f: u32 = e + 1;\n"
        "    const g: u32 = f + 1;\n"
        "    const h: u32 = g + 1;\n"
        "    const k: u32 = h + 1;\n"
        "    if (k == 0) return error.NotFound;\n"
        "    return open_slot(depth - 1);\n"
        "}\n"
    )
    zig_viols = mod.evaluate_source(zig_errset, "src/errset.zig")
    zig_rules = {v.rule_id for v in zig_viols}
    self.assertIn("tigerstyle-assertion-density", zig_rules, zig_viols)
    self.assertIn("tigerstyle-zig-direct-recursion", zig_rules, zig_viols)

    # Go function returning interface{} and Go generic function func Sum[T ~uint32](...)
    go_code = (
        "package demo\n"
        "func BuildValue(x uint32) interface{} {\n"
        + "\n".join(f"  v{i} := x + {i}; _ = v{i}" for i in range(72))
        + "\n  return x\n"
        "}\n"
        "func SumGeneric[T ~uint32 | ~uint64](x T) struct{ Val T } {\n"
        + "\n".join(f"  g{i} := x + {i}; _ = g{i}" for i in range(12))
        + "\n  return struct{ Val T }{Val: x}\n"
        "}\n"
    )
    go_viols = mod.evaluate_source(go_code, "pkg/demo.go")
    self.assertTrue(
        any("BuildValue" in v.message and v.rule_id == "tigerstyle-function-length" for v in go_viols),
        go_viols,
    )
    self.assertTrue(
        any("SumGeneric" in v.message and v.rule_id == "tigerstyle-assertion-density" for v in go_viols),
        go_viols,
    )

    # Rust generic/lifetime function
    rust_generic = (
        "pub fn parse_frame<'a, T: Copy>(buf: &'a [u8], seed: T) -> T {\n"
        + "\n".join(f"    let v_{i} = buf.len() + {i}; let _ = v_{i};" for i in range(12))
        + "\n    seed\n"
        "}\n"
    )
    rust_viols = mod.evaluate_source(rust_generic, "src/parse.rs")
    self.assertTrue(
        any("parse_frame" in v.message and v.rule_id == "tigerstyle-assertion-density" for v in rust_viols),
        rust_viols,
    )

  def test_blocker3_c_cpp_pointers_methods_namespaces_and_classes(self) -> None:
    """check_tigerstyle_metrics extracts C/C++ pointer/ref functions, Class::methods, and nested namespace/class/extern blocks."""
    mod = self._load_gate_module(
        "tigerstyle_metrics_gate", "gates/check_tigerstyle_metrics.py"
    )

    body_12 = "\n".join(f"  uint32_t v_{i} = x + {i}; (void)v_{i};" for i in range(12))
    c_ptr = f"void *alloc_slot(uint32_t x) {{\n{body_12}\n  return 0;\n}}\n"
    c_viols = mod.evaluate_source(c_ptr, "src/alloc.c")
    self.assertTrue(
        any("alloc_slot" in v.message and v.rule_id == "tigerstyle-assertion-density" for v in c_viols),
        c_viols,
    )

    cpp_nested = (
        'extern "C" {\n'
        f"uint32_t *c_abi_entry(uint32_t x) {{\n{body_12}\n  return nullptr;\n}}\n"
        "}\n"
        "namespace storage {\n"
        "class Engine {\n"
        "public:\n"
        f"  uint32_t &slot_ref(uint32_t x) {{\n{body_12}\n    return backing_;\n  }}\n"
        "private:\n"
        "  uint32_t backing_;\n"
        "};\n"
        f"uint32_t Engine::step_out_of_line(uint32_t x) {{\n{body_12}\n  return x;\n}}\n"
        "}\n"
    )
    cpp_viols = mod.evaluate_source(cpp_nested, "src/engine.cpp")
    found_names = {
        name
        for name in ("c_abi_entry", "slot_ref", "step_out_of_line")
        if any(name in v.message for v in cpp_viols)
    }
    self.assertEqual(
        found_names,
        {"c_abi_entry", "slot_ref", "step_out_of_line"},
        cpp_viols,
    )

  def test_blocker4_rust_raw_strings_and_cpp14_digit_separators(self) -> None:
    """strip_comments_and_strings handles Rust raw strings and C++14 digit separators without corrupting braces."""
    mod = self._load_gate_module(
        "tigerstyle_metrics_gate", "gates/check_tigerstyle_metrics.py"
    )

    rust_raw = (
        'fn raw_holder() {\n'
        '    let _a = r"\\";\n'
        '    let _b = r#"hello " { } assert!(true) "#;\n'
        '    let _c = br#"{"#;\n'
        '}\n'
        "fn after_raw(x: u32) -> u32 {\n"
        + "\n".join(f"    let v_{i} = x + {i}; let _ = v_{i};" for i in range(12))
        + "\n    x\n"
        "}\n"
    )
    rust_viols = mod.evaluate_source(rust_raw, "src/raw.rs")
    self.assertTrue(
        any("after_raw" in v.message and v.rule_id == "tigerstyle-assertion-density" for v in rust_viols),
        rust_viols,
    )

    cpp_sep = (
        "uint32_t sep_check(uint32_t limit) {\n"
        "  if (limit == 1'000) {\n"
        + "\n".join(f"    uint32_t v_{i} = limit + {i}; (void)v_{i};" for i in range(12))
        + "\n    return limit;\n"
        "  }\n"
        "  return 0;\n"
        "}\n"
    )
    cpp_sep_stripped = mod.strip_comments_and_strings(cpp_sep, ".cpp")
    self.assertIn("{", cpp_sep_stripped.splitlines()[1])
    cpp_viols = mod.evaluate_source(cpp_sep, "src/sep.cpp")
    self.assertTrue(
        any("sep_check" in v.message and v.rule_id == "tigerstyle-assertion-density" for v in cpp_viols),
        cpp_viols,
    )

  def test_blocker5_sarif_receipt_fail_closed_and_non_finite_timeout(
      self,
  ) -> None:
    """check_tigerstyle_toolchain validates SARIF receipts fail-closed and rejects NaN/Infinity timeouts."""
    mod = self._load_gate_module(
        "tigerstyle_toolchain_gate", "gates/check_tigerstyle_toolchain.py"
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      self._write_json(
          ws / ".workflow" / "tigerstyle_gates.json",
          {"toolchainGate": {"enabled": True, "receiptPath": "report.sarif"}},
      )

      # Clean SARIF passes
      self._write_json(
          ws / "report.sarif",
          {"version": "2.1.0", "runs": [{"results": []}]},
      )
      rc_ok, errs_ok = mod.evaluate_toolchain_gate(ws, ["src/main.zig"], env={})
      self.assertEqual(rc_ok, 0, errs_ok)

      # Failing SARIF with warning fails closed
      self._write_json(
          ws / "report.sarif",
          {
              "version": "2.1.0",
              "runs": [{"results": [{"ruleId": "W1", "level": "warning"}]}],
          },
      )
      rc_warn, errs_warn = mod.evaluate_toolchain_gate(ws, ["src/main.zig"], env={})
      self.assertEqual(rc_warn, 1)
      self.assertTrue(any("sarif" in e.lower() for e in errs_warn), errs_warn)

      # Malformed SARIF payloads all fail closed without TypeError
      malformed_payloads = (
          {"runs": [{"results": 123}]},
          {"version": "2.1.0", "runs": []},
          {"version": "2.1.0", "runs": ["bad"]},
          {"version": "2.1.0", "runs": [{"results": "error"}]},
          {"version": "2.1.0", "runs": [{"results": [42]}]},
          {"runs": [{"results": []}]},
      )
      for payload in malformed_payloads:
        self._write_json(ws / "report.sarif", payload)
        rc_bad, errs_bad = mod.evaluate_toolchain_gate(ws, ["src/main.zig"], env={})
        self.assertEqual(rc_bad, 1, f"Expected fail-closed for {payload!r}")
        self.assertGreaterEqual(len(errs_bad), 1, f"Expected errors for {payload!r}")

      # Non-finite timeoutSeconds (NaN / Infinity) rejected fail-closed
      for raw_timeout in ("NaN", "Infinity", "-Infinity"):
        (ws / ".workflow" / "tigerstyle_gates.json").write_text(
            '{"toolchainGate": {"enabled": true, "tool": "zig-build", "timeoutSeconds": '
            + raw_timeout
            + "}}\n",
            encoding="utf-8",
        )
        rc_nf, errs_nf = mod.evaluate_toolchain_gate(ws, ["src/main.zig"], env={})
        self.assertEqual(rc_nf, 1, f"Expected rejection for timeoutSeconds={raw_timeout}")
        self.assertTrue(
            any("timeoutseconds" in e.lower() for e in errs_nf), errs_nf
        )

  def test_nbo1_nbo2_nbo3_nbo4_remediations(self) -> None:
    """Verifies NBO-1 (Rust/Zig metrics), NBO-2 (config symlink containment), NBO-3 (toolchain branches), NBO-4 (docs sentence length)."""
    metrics_mod = self._load_gate_module(
        "tigerstyle_metrics_gate", "gates/check_tigerstyle_metrics.py"
    )
    toolchain_mod = self._load_gate_module(
        "tigerstyle_toolchain_gate", "gates/check_tigerstyle_toolchain.py"
    )

    # NBO-1a: Rust debug_assert_eq! and debug_assert_ne! count as real assertions
    rust_eq = (
        "fn checked_eq(a: u32, b: u32) -> u32 {\n"
        "    debug_assert_eq!(a, b);\n"
        "    debug_assert_ne!(a, 0);\n"
        + "\n".join(f"    let v_{i} = a + {i}; let _ = v_{i};" for i in range(10))
        + "\n    a\n"
        "}\n"
    )
    self.assertEqual(metrics_mod.evaluate_source(rust_eq, "src/eq.rs"), [])

    # NBO-1b: Zig nested-paren negated compound condition and self.<fn>( recursion
    zig_nbo1 = (
        "pub fn walk_node(self: *Node, depth: u32) u32 {\n"
        "    std.debug.assert(depth <= 64);\n"
        "    std.debug.assert(depth >= 0);\n"
        "    if (!(is_ready(depth) and is_valid(depth))) {\n"
        "        return 0;\n"
        "    }\n"
        "    return self.walk_node(depth - 1);\n"
        "}\n"
    )
    zig_nbo1_viols = metrics_mod.evaluate_source(zig_nbo1, "src/node.zig")
    zig_nbo1_rules = {v.rule_id for v in zig_nbo1_viols}
    self.assertIn("tigerstyle-zig-compound-negated-condition", zig_nbo1_rules, zig_nbo1_viols)
    self.assertIn("tigerstyle-zig-direct-recursion", zig_nbo1_rules, zig_nbo1_viols)

    # NBO-2: Symlinked .workflow/tigerstyle_gates.json escaping repo_root fails closed in both gates
    with (
        tempfile.TemporaryDirectory() as ws_tmp,
        tempfile.TemporaryDirectory() as ext_tmp,
    ):
      ws = Path(ws_tmp)
      ext_cfg = Path(ext_tmp) / "outside.json"
      ext_cfg.write_text('{"maxFunctionLines": 999}\n', encoding="utf-8")
      (ws / ".workflow").mkdir(parents=True, exist_ok=True)
      os.symlink(str(ext_cfg), str(ws / ".workflow" / "tigerstyle_gates.json"))

      rc_m, errs_m = metrics_mod.evaluate_workspace(ws, ["src/a.zig"], env={})
      self.assertEqual(rc_m, 1)
      self.assertTrue(any("outside" in e.lower() for e in errs_m), errs_m)

      rc_t, errs_t = toolchain_mod.evaluate_toolchain_gate(ws, ["src/a.zig"], env={})
      self.assertEqual(rc_t, 1)
      self.assertTrue(any("outside" in e.lower() for e in errs_t), errs_t)

    # NBO-3: c-warnings/cpp-warnings filtering, empty enabled config, errors>0 receipt, env overrides
    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / "src").mkdir(parents=True, exist_ok=True)
      (ws / "src" / "a.c").write_text("int ok(void) { return 0; }\n", encoding="utf-8")
      (ws / "src" / "b.cpp").write_text("int ok() { return 0; }\n", encoding="utf-8")
      (ws / "src" / "c.zig").write_text("pub fn main() void {}\n", encoding="utf-8")

      calls = []

      def _cap_runner(argv, cwd, timeout):
        calls.append(tuple(argv))
        return 0, "", ""

      # c-warnings via env overrides filters strictly to .c files
      rc_c, errs_c = toolchain_mod.evaluate_toolchain_gate(
          ws,
          ["src/a.c", "src/b.cpp", "src/c.zig"],
          env={
              "MAKEFLOW_TIGERSTYLE_TOOLCHAIN_ENABLED": "true",
              "MAKEFLOW_TIGERSTYLE_TOOLCHAIN_TOOL": "c-warnings",
          },
          which_fn=lambda _b: "/usr/bin/cc",
          runner_fn=_cap_runner,
      )
      self.assertEqual(rc_c, 0, errs_c)
      self.assertEqual(len(calls), 1)
      self.assertTrue(calls[0][-1].endswith("src/a.c"), calls[0])
      self.assertFalse(any(arg.endswith(".cpp") or arg.endswith(".zig") for arg in calls[0]))

      # cpp-warnings filters strictly to .cpp files
      calls.clear()
      rc_cpp, errs_cpp = toolchain_mod.evaluate_toolchain_gate(
          ws,
          ["src/a.c", "src/b.cpp", "src/c.zig"],
          env={
              "MAKEFLOW_TIGERSTYLE_TOOLCHAIN_ENABLED": "true",
              "MAKEFLOW_TIGERSTYLE_TOOLCHAIN_TOOL": "cpp-warnings",
          },
          which_fn=lambda _b: "/usr/bin/c++",
          runner_fn=_cap_runner,
      )
      self.assertEqual(rc_cpp, 0, errs_cpp)
      self.assertEqual(len(calls), 1)
      self.assertTrue(calls[0][-1].endswith("src/b.cpp"), calls[0])

      # Enabled without tool or receiptPath fails closed
      rc_empty, errs_empty = toolchain_mod.evaluate_toolchain_gate(
          ws,
          ["src/a.c"],
          env={"MAKEFLOW_TIGERSTYLE_TOOLCHAIN_ENABLED": "1"},
      )
      self.assertEqual(rc_empty, 1)
      self.assertTrue(any("neither" in e.lower() for e in errs_empty), errs_empty)

      # JSON receipt with errors > 0 fails closed
      self._write_json(ws / "err.json", {"errors": 1, "warnings": 0})
      rc_err, errs_err = toolchain_mod.evaluate_toolchain_gate(
          ws,
          ["src/a.c"],
          env={
              "MAKEFLOW_TIGERSTYLE_TOOLCHAIN_ENABLED": "1",
              "MAKEFLOW_TIGERSTYLE_TOOLCHAIN_RECEIPT_PATH": "err.json",
          },
      )
      self.assertEqual(rc_err, 1)
      self.assertTrue(any("error" in e.lower() for e in errs_err), errs_err)

    # NBO-4: docs/scar-packs.md Section 10 prose sentences stay <= 25 words
    scar_doc = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(encoding="utf-8")
    sec10 = scar_doc.split("## 10. Bundled TigerBeetle TigerStyle Compliance Pack", 1)[1]
    in_fence = False
    for line in sec10.splitlines():
      stripped = line.strip()
      if stripped.startswith("```"):
        in_fence = not in_fence
        continue
      if in_fence or not stripped or stripped.startswith("#"):
        continue
      for sent in [s.strip() for s in stripped.split(". ") if s.strip()]:
        word_count = len(sent.split())
        self.assertLessEqual(
            word_count,
            25,
            f"Section 10 sentence exceeds 25 words ({word_count}): {sent!r}",
        )

  def test_round2_nbo1_cpp20_u8_char_literals_vs_cpp14_digit_separators(
      self,
  ) -> None:
    """NBO-1: strip_comments_and_strings falsifiably handles odd-quote C++14 separators and C++20 char literals."""
    mod = self._load_gate_module(
        "tigerstyle_metrics_gate", "gates/check_tigerstyle_metrics.py"
    )

    # Single-separator (odd-quote) decimal, hex, and binary literals plus C++20 char prefixes
    # must each preserve same-line braces and post-literal statements.
    cpp20_code = (
        "uint32_t decode_utf8(char8_t ch, uint32_t limit) {\n"
        "  if (ch == u8'0' || ch == u8'a' || ch == L'a') { return 1; }\n"
        "  if (limit == 1'000) { return 2; }\n"
        "  if (limit == 0xFF'FF) { return 3; }\n"
        "  if (limit == 0b1010'0101) { return 4; }\n"
        "  uint32_t v0 = limit + 0;\n"
        "  uint32_t v1 = v0 + 1;\n"
        "  uint32_t v2 = v1 + 2;\n"
        "  uint32_t v3 = v2 + 3;\n"
        "  uint32_t v4 = v3 + 4;\n"
        "  uint32_t v5 = v4 + 5;\n"
        "  uint32_t v6 = v5 + 6;\n"
        "  return v6;\n"
        "}\n"
    )
    stripped_lines = mod.strip_comments_and_strings(cpp20_code, ".cpp").splitlines()
    for idx, label in (
        (1, "C++20 u8/L char literals"),
        (2, "decimal single digit separator 1'000"),
        (3, "hex single digit separator 0xFF'FF"),
        (4, "binary single digit separator 0b1010'0101"),
    ):
      line_text = stripped_lines[idx]
      self.assertIn("{", line_text, f"{label} corrupted same-line '{{': {line_text!r}")
      self.assertIn("return", line_text, f"{label} swallowed same-line code: {line_text!r}")
      self.assertIn("}", line_text, f"{label} corrupted same-line '}}': {line_text!r}")

    # Direct positive and negative boundary verification on _is_cpp_digit_separator
    for expr in ("1'000", "1'000'000", "0xFF'FF", "0b1010'0101"):
      quote_idx = expr.index("'")
      self.assertTrue(
          mod._is_cpp_digit_separator(expr, quote_idx),
          f"Expected digit separator True for {expr!r}",
      )
    for expr in ("u8'0'", "u8'a'", "L'a'", "0x'FF", "0b'10", "0b10'20"):
      quote_idx = expr.index("'")
      self.assertFalse(
          mod._is_cpp_digit_separator(expr, quote_idx),
          f"Expected digit separator False for {expr!r}",
      )

    viols = mod.evaluate_source(cpp20_code, "src/utf8.cpp")
    self.assertTrue(
        any("decode_utf8" in v.message and v.rule_id == "tigerstyle-assertion-density" for v in viols),
        viols,
    )

  def test_round2_nbo2_multicase_c_cpp_switch_statements(self) -> None:
    """NBO-2: C and C++ switch-missing-default rules handle multi-case switches with and without default."""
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
      clean_c = ws / "multicase_clean.c"
      clean_cpp = ws / "multicase_clean.cpp"
      bad_c = ws / "multicase_bad.c"
      bad_cpp = ws / "multicase_bad.cpp"

      clean_src = (
          "#include <stdint.h>\n"
          "uint32_t route_clean(uint32_t state, uint32_t flag) {\n"
          "  switch (state) {\n"
          "    case 1U:\n"
          "      return 10U;\n"
          "    case 2U: {\n"
          "      if (flag > 0U) { return 20U; }\n"
          "      break;\n"
          "    }\n"
          "    case 3U:\n"
          "      return 30U;\n"
          "    default:\n"
          "      return 0U;\n"
          "  }\n"
          "  return 0U;\n"
          "}\n"
      )
      bad_src = (
          "#include <stdint.h>\n"
          "uint32_t route_bad(uint32_t state, uint32_t flag) {\n"
          "  switch (state) {\n"
          "    case 1U:\n"
          "      return 10U;\n"
          "    case 2U: {\n"
          "      if (flag > 0U) { return 20U; }\n"
          "      break;\n"
          "    }\n"
          "    case 3U:\n"
          "      return 30U;\n"
          "  }\n"
          "  return 0U;\n"
          "}\n"
      )
      clean_c.write_text(clean_src, encoding="utf-8")
      clean_cpp.write_text(clean_src, encoding="utf-8")
      bad_c.write_text(bad_src, encoding="utf-8")
      bad_cpp.write_text(bad_src, encoding="utf-8")

      clean_scan = run_semgrep_scan(
          targets=[str(clean_c), str(clean_cpp)],
          repo_root=str(ws),
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(
          clean_scan.status,
          "PASSED",
          f"Clean multi-case switches fired false positives: "
          f"{[(f.path, f.line, f.rule_id) for f in clean_scan.findings]}",
      )

      bad_scan = run_semgrep_scan(
          targets=[str(bad_c), str(bad_cpp)],
          repo_root=str(ws),
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(bad_scan.status, "VIOLATIONS", bad_scan.errors)
      hits = {}
      for f in bad_scan.findings:
        hits.setdefault(os.path.basename(f.path), set()).add(
            f.rule_id.rsplit(".", 1)[-1]
        )
      self.assertEqual(
          hits.get("multicase_bad.c"),
          {"tigerstyle-c-switch-missing-default"},
      )
      self.assertEqual(
          hits.get("multicase_bad.cpp"),
          {"tigerstyle-cpp-switch-missing-default"},
      )

    # Also confirm pack fixtures themselves exercise multi-case switch blocks
    for fixture_name in (
        "positive_c.c",
        "negative_c.c",
        "positive_cpp.cpp",
        "negative_cpp.cpp",
    ):
      text = (_PACK_DIR / "rules" / "tests" / fixture_name).read_text(
          encoding="utf-8"
      )
      self.assertGreaterEqual(
          text.count("case "),
          2,
          f"{fixture_name} should exercise multi-case switch blocks (>= 2 cases)",
      )


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic unit tests for the OpenSSF Secure Coding and MITRE CWE Top 25 compliance Scar Pack (GH-651)."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

_PACK_DIR = Path(_REPO_ROOT) / "packs" / "openssf-cwe"
_OPENSSF_REPO = "ossf/wg-best-practices-os-developers"
_OPENSSF_GUIDE_URL = (
    "https://github.com/ossf/wg-best-practices-os-developers/blob/main/"
    "docs/Concise-Guide-for-Developing-More-Secure-Software.md"
)
_MITRE_CWE_TOP25_URL = "https://cwe.mitre.org/top25/"
_EXPECTED_LANGUAGES = (
    "universal",
    "python",
    "javascript",
    "typescript",
    "go",
    "java",
    "c",
    "cpp",
    "rust",
    "php",
    "ruby",
    "csharp",
)
_REQUIRED_CWE_IDS = (
    "CWE-78",
    "CWE-79",
    "CWE-89",
    "CWE-22",
    "CWE-502",
    "CWE-798",
    "CWE-918",
    "CWE-306",
    "CWE-862",
    "CWE-863",
    "CWE-327",
    "CWE-330",
    "CWE-295",
    "CWE-942",
    "CWE-377",
)


class TestOpenssfCweManifestScarsAndFreshness(unittest.TestCase):
  """Verifies opt-in isolation, manifest provenance, critic rubric, 12 scars, and watchlist freshness (GH-651)."""

  def test_default_config_keeps_openssf_cwe_strictly_opt_in(self) -> None:
    """default_config.json leaves packs.enabled empty and openssf-cwe stays inactive by default."""
    from lib.packs.scoping import resolve_active_packs

    default_cfg = json.loads(
        (Path(_REPO_ROOT) / "default_config.json").read_text(encoding="utf-8")
    )
    self.assertEqual(default_cfg["packs"]["enabled"], [])
    self.assertEqual(default_cfg["packs"]["paths"], [])

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      (ws / "app.py").write_text("x = 1\n", encoding="utf-8")
      activation = resolve_active_packs(
          ticket_files=["app.py"],
          config=default_cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertEqual(activation.active_packs, ())
      self.assertNotIn(
          "openssf-cwe", [p.id for p in activation.active_packs]
      )

  def test_manifest_provenance_languages_waiver_policy_and_watchlist(
      self,
  ) -> None:
    """packs/openssf-cwe/pack.json declares all 12 languages, OpenSSF/MITRE notices, waivers, and watchlist."""
    from lib.packs.manifest import load_pack_manifest

    self.assertTrue(_PACK_DIR.is_dir(), f"Missing pack directory: {_PACK_DIR}")
    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.id, "openssf-cwe")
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
    self.assertIn("OpenSSF", provenance["standard"])
    self.assertIn("CWE", provenance["standard"])
    notice = provenance["licenseNotice"]
    self.assertIn("CC-BY-4.0", notice)
    self.assertIn("Apache-2.0", notice)
    self.assertIn("MITRE", notice)
    self.assertIn("CWE", notice)
    self.assertIn(_OPENSSF_GUIDE_URL, provenance["urls"])
    self.assertIn(_MITRE_CWE_TOP25_URL, provenance["urls"])

    self.assertIsNotNone(manifest.waiver_policy)
    assert manifest.waiver_policy is not None
    self.assertTrue(manifest.waiver_policy.allowed)
    self.assertTrue(manifest.waiver_policy.require_rationale)
    self.assertTrue(manifest.waiver_policy.require_approver)
    self.assertIn(
        "openssf-cwe-hardcoded-credentials",
        manifest.waiver_policy.non_waivable_rules,
    )
    self.assertIn(
        "openssf-cwe-disabled-tls-verification",
        manifest.waiver_policy.non_waivable_rules,
    )

    self.assertIsNotNone(manifest.watchlist)
    assert manifest.watchlist is not None
    watched_repos = [repo.repo for repo in manifest.watchlist.upstream_repos]
    self.assertIn(_OPENSSF_REPO, watched_repos)
    watched_urls = [doc.url for doc in manifest.watchlist.upstream_docs]
    self.assertIn(_OPENSSF_GUIDE_URL, watched_urls)
    self.assertIn(_MITRE_CWE_TOP25_URL, watched_urls)

  def test_critic_rubric_covers_trust_boundaries_authz_secrets_and_fail_closed(
      self,
  ) -> None:
    """critic_rubric.md audits trust boundaries, CWE-862/863 authz, secret handling, and fail-closed paths."""
    rubric_path = _PACK_DIR / "critic_rubric.md"
    self.assertTrue(rubric_path.is_file(), f"Missing {rubric_path}")
    text = rubric_path.read_text(encoding="utf-8")
    lower = text.lower()
    for term in (
        "trust boundaries",
        "authorization",
        "secret",
        "fail-closed",
        "allowlist",
        "least privilege",
    ):
      self.assertIn(term, lower)
    for cwe_id in ("CWE-862", "CWE-863", "CWE-306", "CWE-798", "CWE-755"):
      self.assertIn(cwe_id, text)

  def test_twelve_compiled_scars_cover_openssf_and_cwe_with_parity_and_fts_recall(
      self,
  ) -> None:
    """packs/openssf-cwe/scars/ compiles cleanly into scars_registry.db with 1-to-1 parity and CWE recall."""
    from lib.packs.mounting import validate_pack_scars_parity
    from lib.scars.builder import load_scar_json_files
    from lib.scars.query import query_scars

    scars_dir = _PACK_DIR / "scars"
    db_path = _PACK_DIR / "scars_registry.db"
    self.assertTrue(scars_dir.is_dir(), f"Missing scars dir: {scars_dir}")
    self.assertTrue(db_path.is_file(), f"Missing compiled pack DB: {db_path}")

    loaded, errors = load_scar_json_files(str(scars_dir), pack_mode=True)
    self.assertEqual(errors, [], f"Scar JSON validation errors: {errors}")
    self.assertEqual(len(loaded), 12)

    expected_ids = [
        f"SCAR-PACK-OPENSSF-CWE-{idx:04d}" for idx in range(1, 13)
    ]
    actual_ids = [record["id"] for _, record in loaded]
    self.assertEqual(actual_ids, expected_ids)

    covered_cwes = set()
    for _, record in loaded:
      self.assertEqual(record["license"], "MIT")
      ref_src = record.get("reference_source") or ""
      self.assertIn("CC-BY-4.0", ref_src)
      self.assertIn("Apache-2.0", ref_src)
      self.assertIn("MITRE", ref_src)
      self.assertIn("CWE", ref_src)
      self.assertGreaterEqual(len(record.get("keywords") or []), 4)
      for code in record.get("diagnostic_codes") or []:
        if code.startswith("CWE-"):
          covered_cwes.add(code)

    for required_cwe in _REQUIRED_CWE_IDS:
      self.assertIn(required_cwe, covered_cwes)

    parity = validate_pack_scars_parity(str(_PACK_DIR), pack_id="openssf-cwe")
    self.assertIsNotNone(parity)
    assert parity is not None
    self.assertTrue(parity.in_sync, parity.to_dict())
    self.assertEqual(parity.json_count, 12)

    # FTS5 keyword recall and exact CWE diagnosticCode lookup
    sqli_hits = query_scars(
        str(db_path),
        query="parameterized query prepared statement",
        language="universal",
    )
    self.assertIn(
        "SCAR-PACK-OPENSSF-CWE-0002", [s["id"] for s in sqli_hits]
    )

    authz_hits = query_scars(
        str(db_path),
        diagnostic_code="CWE-862",
        language="universal",
    )
    self.assertIn(
        "SCAR-PACK-OPENSSF-CWE-0008", [s["id"] for s in authz_hits]
    )

    ssrf_hits = query_scars(
        str(db_path),
        query="outbound url allowlist metadata",
        language="universal",
    )
    self.assertIn(
        "SCAR-PACK-OPENSSF-CWE-0007", [s["id"] for s in ssrf_hits]
    )

  def test_watchlist_freshness_tracks_openssf_repo_and_mitre_cwe_urls(
      self,
  ) -> None:
    """check_pack_freshness tracks ossf/wg-best-practices-os-developers and MITRE CWE Top 25 URLs offline."""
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
        body = json.dumps({"sha": "a" * 40}).encode("utf-8")
        return HttpResponse(200, {"Content-Type": "application/json"}, body, url)
      if "api.github.com/repos/" in url:
        body = json.dumps({"tag_name": "v2026.1"}).encode("utf-8")
        return HttpResponse(200, {"Content-Type": "application/json"}, body, url)
      return HttpResponse(
          200,
          {"ETag": '"openssf-cwe-etag"', "Last-Modified": "Mon, 29 Dec 2026 00:00:00 GMT"},
          b"OpenSSF and MITRE CWE Top 25 content",
          url,
      )

    def _ok_probe(_probe, _timeout):
      return ProbeExecutionResult(
          exit_code=0,
          stdout="Python 3.12.0\n",
          stderr="",
          missing_binary=False,
      )

    report = check_pack_freshness(
        str(_PACK_DIR),
        http_client=_fake_http,
        probe_runner=_ok_probe,
        today_iso="2026-12-29",
    )
    self.assertTrue(report.has_watchlist)
    self.assertEqual(report.pack_id, "openssf-cwe")
    self.assertEqual(report.errors, ())
    self.assertEqual([r.repo for r in report.repos], [_OPENSSF_REPO])
    doc_urls = [d.url for d in report.docs]
    self.assertIn(_OPENSSF_GUIDE_URL, doc_urls)
    self.assertIn(_MITRE_CWE_TOP25_URL, doc_urls)
    self.assertTrue(
        any(_OPENSSF_REPO in url for url in seen_urls),
        f"Expected GitHub API call for {_OPENSSF_REPO}, got {seen_urls}",
    )


class TestOpenssfCweSemgrepRulesAndFixtures(unittest.TestCase):
  """Verifies all 11 CWE Semgrep YAML rule files and positive/negative multi-language fixtures (GH-651)."""

  _EXPECTED_RULE_FILES = (
      "cwe-078-command-injection.yaml",
      "cwe-089-sql-injection.yaml",
      "cwe-079-xss.yaml",
      "cwe-022-path-traversal.yaml",
      "cwe-502-unsafe-deserialization.yaml",
      "cwe-798-hardcoded-credentials.yaml",
      "cwe-918-ssrf.yaml",
      "cwe-327-330-weak-crypto.yaml",
      "cwe-295-disabled-tls.yaml",
      "cwe-942-permissive-cors.yaml",
      "cwe-377-unsafe-temp-file.yaml",
  )

  def test_all_eleven_rule_files_validate_with_cwe_metadata_offline(
      self,
  ) -> None:
    """Every rule file under packs/openssf-cwe/rules/ passes YAML validation and declares CWE metadata."""
    from lib.guards.semgrep_rules import (
        PACK_NON_RULE_DIRS,
        discover_semgrep_rule_files,
        load_yaml_document,
        validate_pack_semgrep_rules,
    )

    rules_dir = _PACK_DIR / "rules"
    self.assertTrue(rules_dir.is_dir(), f"Missing rules dir: {rules_dir}")
    discovered = discover_semgrep_rule_files(
        str(rules_dir), exclude_dirs=PACK_NON_RULE_DIRS
    )
    basenames = {os.path.basename(p) for p in discovered}
    for expected in self._EXPECTED_RULE_FILES:
      self.assertIn(expected, basenames)

    res = validate_pack_semgrep_rules(str(rules_dir))
    self.assertTrue(res.ok, f"Semgrep rule validation errors: {res.errors}")
    self.assertGreaterEqual(len(res.rules), 40)

    for rule_path in discovered:
      doc = load_yaml_document(Path(rule_path).read_text(encoding="utf-8"))
      self.assertIsInstance(doc, dict)
      for rule in doc.get("rules", []):
        meta = rule.get("metadata") or {}
        self.assertEqual(meta.get("license"), "MIT", rule["id"])
        cwes = meta.get("cwe")
        self.assertTrue(
            isinstance(cwes, list)
            and len(cwes) >= 1
            and all(isinstance(c, str) and c.startswith("CWE-") for c in cwes),
            f"Rule {rule['id']} missing valid CWE list metadata: {meta}",
        )
        self.assertTrue(
            str(meta.get("scar_id", "")).startswith("SCAR-PACK-OPENSSF-CWE-"),
            f"Rule {rule['id']} missing openssf-cwe scar_id metadata: {meta}",
        )

  def test_positive_and_negative_fixtures_with_offline_semgrep(self) -> None:
    """Offline Semgrep fires expected CWE rules on every positive fixture and zero findings on clean fixtures."""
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
            "openssf-cwe-078-command-injection-python",
            "openssf-cwe-089-sql-injection-python",
            "openssf-cwe-079-xss-python",
            "openssf-cwe-022-path-traversal-python",
            "openssf-cwe-502-unsafe-deserialization-python",
            "openssf-cwe-hardcoded-credentials",
            "openssf-cwe-918-ssrf-python",
            "openssf-cwe-327-weak-crypto-python",
            "openssf-cwe-330-insecure-random-python",
            "openssf-cwe-disabled-tls-verification",
            "openssf-cwe-942-permissive-cors",
            "openssf-cwe-377-unsafe-temp-python",
        },
        "positive_js.js": {
            "openssf-cwe-078-command-injection-js",
            "openssf-cwe-089-sql-injection-js",
            "openssf-cwe-079-xss-js",
            "openssf-cwe-022-path-traversal-js",
            "openssf-cwe-502-unsafe-deserialization-js",
            "openssf-cwe-hardcoded-credentials",
            "openssf-cwe-918-ssrf-js",
            "openssf-cwe-327-weak-crypto-js",
            "openssf-cwe-330-insecure-random-js",
            "openssf-cwe-disabled-tls-verification",
            "openssf-cwe-942-permissive-cors",
            "openssf-cwe-377-unsafe-temp-generic",
        },
        "positive_go.go": {
            "openssf-cwe-078-command-injection-go",
            "openssf-cwe-089-sql-injection-go",
            "openssf-cwe-022-path-traversal-go",
            "openssf-cwe-918-ssrf-go",
            "openssf-cwe-327-weak-crypto-go",
            "openssf-cwe-disabled-tls-verification",
            "openssf-cwe-942-permissive-cors",
            "openssf-cwe-377-unsafe-temp-generic",
        },
        "positive_java.java": {
            "openssf-cwe-078-command-injection-java",
            "openssf-cwe-089-sql-injection-java",
            "openssf-cwe-022-path-traversal-java",
            "openssf-cwe-502-unsafe-deserialization-java",
            "openssf-cwe-918-ssrf-java",
            "openssf-cwe-327-weak-crypto-java",
            "openssf-cwe-disabled-tls-verification",
            "openssf-cwe-942-permissive-cors",
        },
        "positive_c.c": {
            "openssf-cwe-078-command-injection-c",
            "openssf-cwe-327-weak-crypto-c",
            "openssf-cwe-disabled-tls-verification",
            "openssf-cwe-377-unsafe-temp-c",
        },
        "positive_rust.rs": {
            "openssf-cwe-327-weak-crypto-rust",
            "openssf-cwe-disabled-tls-verification",
            "openssf-cwe-377-unsafe-temp-generic",
        },
        "positive_php.php": {
            "openssf-cwe-078-command-injection-php",
            "openssf-cwe-089-sql-injection-php",
            "openssf-cwe-079-xss-php",
            "openssf-cwe-022-path-traversal-php",
            "openssf-cwe-502-unsafe-deserialization-php",
            "openssf-cwe-918-ssrf-php",
            "openssf-cwe-327-weak-crypto-php",
            "openssf-cwe-disabled-tls-verification",
        },
        "positive_ruby.rb": {
            "openssf-cwe-078-command-injection-ruby",
            "openssf-cwe-089-sql-injection-ruby",
            "openssf-cwe-079-xss-ruby",
            "openssf-cwe-022-path-traversal-ruby",
            "openssf-cwe-502-unsafe-deserialization-ruby",
            "openssf-cwe-918-ssrf-ruby",
            "openssf-cwe-327-weak-crypto-ruby",
            "openssf-cwe-disabled-tls-verification",
        },
        "positive_csharp.cs": {
            "openssf-cwe-078-command-injection-csharp",
            "openssf-cwe-089-sql-injection-csharp",
            "openssf-cwe-022-path-traversal-csharp",
            "openssf-cwe-502-unsafe-deserialization-csharp",
            "openssf-cwe-918-ssrf-csharp",
            "openssf-cwe-327-weak-crypto-csharp",
            "openssf-cwe-disabled-tls-verification",
            "openssf-cwe-942-permissive-cors",
        },
    }
    negative_fixtures = (
        "negative_python.py",
        "negative_js.js",
        "negative_go.go",
        "negative_java.java",
        "negative_c.c",
        "negative_rust.rs",
        "negative_php.php",
        "negative_ruby.rb",
        "negative_csharp.cs",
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

    # Batch positive scan in one Semgrep invocation for fast execution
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

    # Batch negative scan: every clean fixture must emit zero findings
    neg_paths = [tests_dir / fname for fname in negative_fixtures]
    neg_scan = _scan_targets(neg_paths)
    self.assertEqual(
        neg_scan.status,
        "PASSED",
        f"Clean negative fixtures fired unexpected findings: "
        f"{[(f.path, f.line, f.rule_id) for f in neg_scan.findings]}",
    )
    self.assertEqual(len(neg_scan.findings), 0)

    # Verify Python pickle.loads and tempfile.mktemp in an isolated temp workspace
    # (kept outside repo tree so Makeflow Tier 1 rules do not fire on fixtures)
    with tempfile.TemporaryDirectory() as tmp_dir:
      extra_py = Path(tmp_dir) / "extra_positive.py"
      extra_py.write_text(
          "import pickle\n"
          "import tempfile\n"
          "def bad(blob):\n"
          "  p = tempfile.mktemp(prefix='cache_')\n"
          "  return pickle.loads(blob), p\n",
          encoding="utf-8",
      )
      extra_scan = _scan_targets([extra_py])
      self.assertEqual(extra_scan.status, "VIOLATIONS", extra_scan.errors)
      extra_ids = {f.rule_id.rsplit(".", 1)[-1] for f in extra_scan.findings}
      self.assertIn("openssf-cwe-502-unsafe-deserialization-python", extra_ids)
      self.assertIn("openssf-cwe-377-unsafe-temp-python", extra_ids)


class TestOpenssfCweGatesAndCompliance(unittest.TestCase):
  """Verifies optional dependency-audit and secret-scan gates, advisory/strict modes, and waivers (GH-651)."""

  @staticmethod
  def _load_gate_module(filename: str):
    import importlib.util

    gate_path = _PACK_DIR / "gates" / filename
    if not gate_path.is_file():
      raise FileNotFoundError(f"Missing gate script: {gate_path}")
    spec = importlib.util.spec_from_file_location(
        f"openssf_gate_{gate_path.stem}", str(gate_path)
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

  @staticmethod
  def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

  def test_manifest_declares_both_optional_security_gates(self) -> None:
    """packs/openssf-cwe/pack.json declares dependency-audit and secret-scan gate scripts."""
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    gate_ids = [g.id for g in manifest.gates]
    self.assertIn("openssf-cwe-dependency-audit", gate_ids)
    self.assertIn("openssf-cwe-secret-scan", gate_ids)

  def test_dependency_audit_gate_disabled_receipt_scanner_and_containment(
      self,
  ) -> None:
    """check_dependency_audit.py is no-op when disabled and enforces scanner/receipt rules when enabled."""
    mod = self._load_gate_module("check_dependency_audit.py")

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      # 1. Disabled by default -> zero violations
      violations, advisories = mod.evaluate_dependency_audit(ws, env={})
      self.assertEqual(violations, [])
      self.assertEqual(advisories, [])

      # 2. Enabled with unallowlisted scanner -> fails closed
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {"dependencyAudit": {"enabled": True, "scanner": "rm -rf /"}},
      )
      violations, _ = mod.evaluate_dependency_audit(ws, env={})
      self.assertTrue(
          any("allowlisted" in v.lower() for v in violations), violations
      )

      # 3. Missing binary degrades gracefully when requireScanner=False, fails when True
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "dependencyAudit": {
                  "enabled": True,
                  "scanner": "osv-scanner",
                  "requireScanner": False,
              }
          },
      )
      violations, advisories = mod.evaluate_dependency_audit(
          ws, env={}, which_fn=lambda _bin: None
      )
      self.assertEqual(violations, [])
      self.assertTrue(any("not installed" in a.lower() for a in advisories))

      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "dependencyAudit": {
                  "enabled": True,
                  "scanner": "osv-scanner",
                  "requireScanner": True,
              }
          },
      )
      violations, _ = mod.evaluate_dependency_audit(
          ws, env={}, which_fn=lambda _bin: None
      )
      self.assertTrue(
          any("not installed" in v.lower() for v in violations), violations
      )

      # 4. Installed scanner runs fixed argv and fails closed on non-zero exit
      seen_cmds = []

      def _fake_runner(argv, cwd, timeout):
        seen_cmds.append((tuple(argv), str(cwd), timeout))
        return (1, "", "CVE-2026-0001 high vulnerability detected")

      violations, _ = mod.evaluate_dependency_audit(
          ws,
          env={},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=_fake_runner,
      )
      self.assertEqual(len(seen_cmds), 1)
      self.assertEqual(seen_cmds[0][0][0], "osv-scanner")
      self.assertTrue(any("failed" in v.lower() for v in violations), violations)

      # 5. Path traversal in receiptPath fails closed
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "dependencyAudit": {
                  "enabled": True,
                  "receiptPath": "../outside.json",
              }
          },
      )
      violations, _ = mod.evaluate_dependency_audit(ws, env={})
      self.assertTrue(
          any("outside repository root" in v.lower() for v in violations),
          violations,
      )

      # 6. Receipt JSON with CRITICAL vulnerability fails closed; clean receipt passes
      self._write_json(
          ws / "dep-audit.json",
          {"vulnerabilities": [{"id": "CVE-2026-9999", "severity": "CRITICAL"}]},
      )
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "dependencyAudit": {
                  "enabled": True,
                  "receiptPath": "dep-audit.json",
              }
          },
      )
      violations, _ = mod.evaluate_dependency_audit(ws, env={})
      self.assertTrue(
          any("critical" in v.lower() for v in violations), violations
      )

      self._write_json(ws / "dep-audit.json", {"vulnerabilities": []})
      violations, _ = mod.evaluate_dependency_audit(ws, env={})
      self.assertEqual(violations, [])

  def test_secret_scan_gate_disabled_receipt_scanner_and_containment(
      self,
  ) -> None:
    """check_secret_scan.py is no-op when disabled and enforces scanner/receipt rules when enabled."""
    mod = self._load_gate_module("check_secret_scan.py")

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      # 1. Disabled by default
      violations, advisories = mod.evaluate_secret_scan(ws, env={})
      self.assertEqual(violations, [])
      self.assertEqual(advisories, [])

      # 2. Unallowlisted scanner rejected
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {"secretScan": {"enabled": True, "scanner": "sh -c id"}},
      )
      violations, _ = mod.evaluate_secret_scan(ws, env={})
      self.assertTrue(
          any("allowlisted" in v.lower() for v in violations), violations
      )

      # 3. Missing scanner degrades gracefully unless requireScanner=True
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "secretScan": {
                  "enabled": True,
                  "scanner": "gitleaks",
                  "requireScanner": False,
              }
          },
      )
      violations, advisories = mod.evaluate_secret_scan(
          ws, env={}, which_fn=lambda _b: None
      )
      self.assertEqual(violations, [])
      self.assertTrue(any("not installed" in a.lower() for a in advisories))

      # 4. SARIF secret scan receipt with finding fails closed; empty SARIF passes
      self._write_json(
          ws / "secret-scan.sarif.json",
          {
              "version": "2.1.0",
              "runs": [
                  {
                      "results": [
                          {
                              "ruleId": "generic-api-key",
                              "level": "error",
                              "message": {"text": "Hardcoded key found"},
                          }
                      ]
                  }
              ],
          },
      )
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "secretScan": {
                  "enabled": True,
                  "receiptPath": "secret-scan.sarif.json",
              }
          },
      )
      violations, _ = mod.evaluate_secret_scan(ws, env={})
      self.assertTrue(
          any("secret" in v.lower() for v in violations), violations
      )

      self._write_json(
          ws / "secret-scan.sarif.json",
          {"version": "2.1.0", "runs": [{"results": []}]},
      )
      violations, _ = mod.evaluate_secret_scan(ws, env={})
      self.assertEqual(violations, [])

  def test_advisory_strict_activation_and_non_waivable_rule_rejection(
      self,
  ) -> None:
    """openssf-cwe activates cleanly under advisory and strict modes and blocks non-waivable waivers."""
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
      vuln_py = ws / "app.py"
      vuln_py.write_text(
          "import hashlib\n"
          "def bad(requests):\n"
          "  h = hashlib.md5(b'x').hexdigest()\n"
          "  return requests.get('https://example.com', verify=False, timeout=5), h\n",
          encoding="utf-8",
      )

      def _cfg(mode: str):
        return {
            "packs": {
                "enabled": ["openssf-cwe"],
                "disabled": [],
                "paths": [],
                "enforcement": mode,
                "gateEnvAllowlist": [],
                "overrides": {},
            }
        }

      # Advisory mode: passes with non-blocking advisory diagnostics
      ev_adv = evaluate_pack_compliance(
          ticket_files=["app.py"],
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
      self.assertEqual(len(ev_adv.payload["activePacks"]), 1)
      self.assertEqual(ev_adv.payload["activePacks"][0]["id"], "openssf-cwe")
      self.assertGreaterEqual(
          len(ev_adv.payload.get("advisoryDiagnostics") or []), 1
      )

      # Strict mode: fails closed on unwaived ERROR findings
      ev_strict = evaluate_pack_compliance(
          ticket_files=["app.py"],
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

      # Strict mode rejects waiver on non-waivable TLS verification rule
      self._write_json(
          state_dir / "ticket_packs.json",
          {
              "enabled": ["openssf-cwe"],
              "waivers": [
                  {
                      "packId": "openssf-cwe",
                      "ruleId": "openssf-cwe-disabled-tls-verification",
                      "approver": "alice",
                      "rationale": "Attempting forbidden waiver",
                      "approvedAt": "2026-12-29",
                      "expiresAt": "2027-01-10",
                  }
              ],
          },
      )
      ev_waiver_denied = evaluate_pack_compliance(
          ticket_files=["app.py"],
          config=_cfg("strict"),
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          plugin_root=_REPO_ROOT,
          env=test_env,
          today_iso="2026-12-29",
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_waiver_denied.ok)
      self.assertEqual(ev_waiver_denied.error_code, "PACK_WAIVER_INVALID")
      self.assertTrue(
          any("non-waivable" in err.lower() for err in ev_waiver_denied.errors),
          ev_waiver_denied.errors,
      )

      # Clean file under strict mode (without invalid waiver) passes cleanly
      (state_dir / "ticket_packs.json").unlink()
      vuln_py.write_text(
          "import hashlib\n"
          "def good(requests):\n"
          "  h = hashlib.sha256(b'x').hexdigest()\n"
          "  return requests.get('https://example.com', verify=True, timeout=5), h\n",
          encoding="utf-8",
      )
      ev_clean = evaluate_pack_compliance(
          ticket_files=["app.py"],
          config=_cfg("strict"),
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          plugin_root=_REPO_ROOT,
          env=test_env,
          today_iso="2026-12-29",
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(ev_clean.ok, ev_clean.errors)


class TestOpenssfCweDiscoveryAndDocsSync(unittest.TestCase):
  """Verifies bundled pack discovery, full CLI validation, coverage matrix, and docs sync (GH-651)."""

  def test_bundled_discovery_full_cli_validation_and_coverage_matrix(
      self,
  ) -> None:
    """packs/openssf-cwe/ is discovered as bundled opt-in pack, passes validate, and covers all target languages."""
    import io
    from lib.optional_tools import find_optional_tool
    from lib.packs.cli import ScarPackScript
    from lib.packs.discovery import discover_installed_packs

    bundled = discover_installed_packs(plugin_root=_REPO_ROOT)
    by_id = {dp.manifest.id: dp for dp in bundled}
    self.assertIn("openssf-cwe", by_id)
    self.assertEqual(by_id["openssf-cwe"].source, "bundled")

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

    cov_out = io.StringIO()
    cov_err = io.StringIO()
    cov_rc = ScarPackScript().execute(
        ["coverage", "--pack-dir", str(_PACK_DIR), "--json"],
        stdout=cov_out,
        stderr=cov_err,
    )
    self.assertEqual(
        cov_rc, 0, f"stdout={cov_out.getvalue()}\nstderr={cov_err.getvalue()}"
    )
    cov_payload = json.loads(cov_out.getvalue())
    rows_by_lang = {
        row["language"]: row["packs"]["openssf-cwe"]
        for row in (cov_payload.get("matrix") or [])
    }
    for lang in _EXPECTED_LANGUAGES:
      if lang == "universal":
        continue
      cell = rows_by_lang.get(lang) or {}
      for field in ("rules", "gates", "scars", "criticRubric"):
        self.assertTrue(
            cell.get(field),
            f"Expected {field}=True for {lang} in openssf-cwe coverage cell {cell!r}",
        )

  def test_pack_contains_zero_copyleft_or_proprietary_markers(self) -> None:
    """packs/openssf-cwe/ contains only MIT original rules/scars with permissive attribution notices."""
    forbidden = (
        "cc-by-sa",
        "all rights reserved",
        "gnu general public license",
        "agpl",
    )
    for fpath in sorted(_PACK_DIR.rglob("*")):
      if (
          not fpath.is_file()
          or "__pycache__" in fpath.parts
          or fpath.suffix in (".db", ".pyc", ".pyo")
      ):
        continue
      content = fpath.read_text(encoding="utf-8").lower()
      for marker in forbidden:
        self.assertNotIn(
            marker, content, f"Forbidden marker {marker!r} found in {fpath}"
        )

  def test_docs_reference_openssf_cwe_compliance_pack(self) -> None:
    """docs/scar-packs.md and docs/index.md document packs/openssf-cwe/, gate config, and notices."""
    scar_packs_doc = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    index_doc = (Path(_REPO_ROOT) / "docs" / "index.md").read_text(
        encoding="utf-8"
    )
    self.assertIn("packs/openssf-cwe/", scar_packs_doc)
    self.assertIn("openssf_cwe_gates.json", scar_packs_doc)
    self.assertIn("ossf/wg-best-practices-os-developers", scar_packs_doc)
    self.assertIn("MITRE", scar_packs_doc)
    self.assertIn("CC-BY-4.0", scar_packs_doc)
    self.assertIn("packs/openssf-cwe/", index_doc)


class TestOpenssfCweRound1RemediationRegressions(unittest.TestCase):
  """Regression tests for Round 1 BLOCKER-1..5 and NBO-1..6 (GH-651)."""

  @staticmethod
  def _load_gate_module(filename: str):
    return TestOpenssfCweGatesAndCompliance._load_gate_module(filename)

  @staticmethod
  def _write_json(path: Path, data: object) -> None:
    TestOpenssfCweGatesAndCompliance._write_json(path, data)

  def test_blocker1_detect_secrets_and_dotnet_exit0_stdout_findings_fail_closed(
      self,
  ) -> None:
    """BLOCKER-1: detect-secrets and dotnet exit-0 JSON outputs with findings or malformed JSON fail closed."""
    sec_mod = self._load_gate_module("check_secret_scan.py")
    dep_mod = self._load_gate_module("check_dependency_audit.py")

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      # detect-secrets returns rc=0 with active results -> MUST fail closed
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {"secretScan": {"enabled": True, "scanner": "detect-secrets"}},
      )
      ds_findings = json.dumps({
          "results": {
              "src/auth.py": [
                  {
                      "type": "Secret Keyword",
                      "hashed_secret": "SHOULD_NOT_ECHO_HASH_12345",
                      "line_number": 12,
                  }
              ]
          }
      })
      violations, _ = sec_mod.evaluate_secret_scan(
          ws,
          env={},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=lambda _a, _c, _t: (0, ds_findings, ""),
      )
      self.assertTrue(
          any("1 potential secret" in v.lower() for v in violations), violations
      )
      self.assertFalse(
          any("SHOULD_NOT_ECHO_HASH_12345" in v for v in violations), violations
      )

      # detect-secrets empty results -> passes
      violations_clean, _ = sec_mod.evaluate_secret_scan(
          ws,
          env={},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=lambda _a, _c, _t: (0, json.dumps({"results": {}}), ""),
      )
      self.assertEqual(violations_clean, [])

      # detect-secrets malformed JSON -> fails closed
      violations_bad, _ = sec_mod.evaluate_secret_scan(
          ws,
          env={},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=lambda _a, _c, _t: (0, "not-json", ""),
      )
      self.assertTrue(
          any("json" in v.lower() for v in violations_bad), violations_bad
      )

      # dotnet list package --vulnerable --format json returning rc=0 with vulnerable pkg -> fails closed
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {"dependencyAudit": {"enabled": True, "scanner": "dotnet"}},
      )
      self.assertIn("--format", dep_mod.ALLOWED_DEPENDENCY_SCANNERS["dotnet"])
      self.assertIn("json", dep_mod.ALLOWED_DEPENDENCY_SCANNERS["dotnet"])
      dotnet_vuln = json.dumps({
          "projects": [
              {
                  "frameworks": [
                      {
                          "topLevelPackages": [
                              {
                                  "id": "Newtonsoft.Json",
                                  "vulnerabilities": [
                                      {"severity": "High", "advisoryurl": "https://example.test/cve"}
                                  ],
                              }
                          ],
                          "transitivePackages": [],
                      }
                  ]
              }
          ]
      })
      dep_violations, _ = dep_mod.evaluate_dependency_audit(
          ws,
          env={},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=lambda _a, _c, _t: (0, dotnet_vuln, ""),
      )
      self.assertTrue(
          any("1 vulnerable package" in v.lower() for v in dep_violations),
          dep_violations,
      )

      # dotnet clean JSON -> passes; malformed JSON -> fails closed
      dep_clean, _ = dep_mod.evaluate_dependency_audit(
          ws,
          env={},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=lambda _a, _c, _t: (
              0,
              json.dumps({"projects": [{"frameworks": [{"topLevelPackages": []}]}]}),
              "",
          ),
      )
      self.assertEqual(dep_clean, [])

      dep_bad, _ = dep_mod.evaluate_dependency_audit(
          ws,
          env={},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=lambda _a, _c, _t: (0, "{broken", ""),
      )
      self.assertTrue(any("json" in v.lower() for v in dep_bad), dep_bad)

  def test_blocker2_secret_scanner_redacts_output_and_passes_gitleaks_redact(
      self,
  ) -> None:
    """BLOCKER-2: gitleaks uses --redact and evaluate_secret_scan never echoes raw secret stdout/stderr."""
    sec_mod = self._load_gate_module("check_secret_scan.py")
    self.assertIn("--redact", sec_mod.ALLOWED_SECRET_SCANNERS["gitleaks"])

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {"secretScan": {"enabled": True, "scanner": "gitleaks"}},
      )
      fake_secret = "SUPER_SECRET_LEAK_TOKEN_99999"
      violations, _ = sec_mod.evaluate_secret_scan(
          ws,
          env={},
          which_fn=lambda b: f"/usr/bin/{b}",
          runner_fn=lambda _a, _c, _t: (1, f"Secret: {fake_secret}", f"Leak: {fake_secret}"),
      )
      self.assertEqual(len(violations), 1)
      self.assertIn("gitleaks", violations[0])
      self.assertIn("redacted", violations[0].lower())
      self.assertNotIn(fake_secret, violations[0])

  def test_blocker4_and_nbo2_generic_rules_exclude_markdown_prose_and_uppercase_placeholders(
      self,
  ) -> None:
    """BLOCKER-4 & NBO-2: Markdown docs mentioning TLS/CORS/tmp/secrets and uppercase placeholders produce 0 findings."""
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
      md_file = Path(tmp_dir) / "SECURITY_GUIDE.md"
      md_file.write_text(
          "# Security Guide\n\n"
          "Never use `verify=False`, `InsecureSkipVerify: true`, or `rejectUnauthorized: false`.\n"
          "Avoid `Access-Control-Allow-Origin: *` and `writeFileSync(\"/tmp/demo.txt\", x)`.\n"
          "Never commit `API_KEY = \"EXAMPLE_SECRET_1234567890\"`.\n",
          encoding="utf-8",
      )
      scan = run_semgrep_scan(
          targets=[str(md_file)],
          repo_root=tmp_dir,
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(
          scan.status,
          "PASSED",
          f"Markdown prose unexpectedly triggered findings: {[(f.rule_id, f.line) for f in scan.findings]}",
      )
      self.assertEqual(len(scan.findings), 0)

  def test_blocker5_empty_enabled_gates_and_truthy_waived_string_fail_closed(
      self,
  ) -> None:
    """BLOCKER-5: enabled gates with empty scanner/receiptPath fail closed, and waived='false' does not suppress."""
    dep_mod = self._load_gate_module("check_dependency_audit.py")
    sec_mod = self._load_gate_module("check_secret_scan.py")

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "dependencyAudit": {"enabled": True},
              "secretScan": {"enabled": True},
          },
      )
      dep_v, _ = dep_mod.evaluate_dependency_audit(ws, env={})
      sec_v, _ = sec_mod.evaluate_secret_scan(ws, env={})
      self.assertTrue(
          any("requires" in v.lower() and "scanner" in v.lower() for v in dep_v),
          dep_v,
      )
      self.assertTrue(
          any("requires" in v.lower() and "scanner" in v.lower() for v in sec_v),
          sec_v,
      )

      # String "false" in waived must NOT suppress secret findings
      self._write_json(
          ws / "secret-findings.json",
          {"findings": [{"rule": "api-key", "waived": "false"}]},
      )
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {"secretScan": {"enabled": True, "receiptPath": "secret-findings.json"}},
      )
      sec_waived_v, _ = sec_mod.evaluate_secret_scan(ws, env={})
      self.assertTrue(
          any("1 unwaived secret" in v.lower() for v in sec_waived_v),
          sec_waived_v,
      )

  def test_nbo3_nbo4_nbo5_nbo6_gate_branches_timeouts_osv_v2_and_docs(
      self,
  ) -> None:
    """NBO-3..6: env overrides, SARIF suppressions/malformed results, 50s timeout, OSV v2 argv, and docs allowlist."""
    dep_mod = self._load_gate_module("check_dependency_audit.py")
    sec_mod = self._load_gate_module("check_secret_scan.py")

    # NBO-4 & NBO-5
    self.assertEqual(dep_mod.DEFAULT_TIMEOUT_SECONDS, 50.0)
    self.assertEqual(sec_mod.DEFAULT_TIMEOUT_SECONDS, 50.0)
    self.assertEqual(
        dep_mod.ALLOWED_DEPENDENCY_SCANNERS["osv-scanner"],
        ("osv-scanner", "scan", "-r", "."),
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws = Path(tmp_dir)
      # Invalid boolean env var fails closed
      bad_env_v, _ = dep_mod.evaluate_dependency_audit(
          ws, env={"MAKEFLOW_OPENSSF_ENABLE_DEPENDENCY_AUDIT": "maybe"}
      )
      self.assertTrue(any("invalid boolean" in v.lower() for v in bad_env_v))

      # failOnHighOrCritical=False ignores HIGH and fails on CRITICAL
      self._write_json(
          ws / "high-only.json",
          {"vulnerabilities": [{"id": "CVE-1", "severity": "HIGH"}]},
      )
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "dependencyAudit": {
                  "enabled": True,
                  "receiptPath": "high-only.json",
                  "failOnHighOrCritical": False,
              }
          },
      )
      v_high_ok, _ = dep_mod.evaluate_dependency_audit(ws, env={})
      self.assertEqual(v_high_ok, [])

      # SARIF accepted suppression passes; rejected suppression fails; non-list results does not raise TypeError
      self._write_json(
          ws / "sarif-suppressed.json",
          {
              "version": "2.1.0",
              "runs": [
                  {
                      "results": [
                          {
                              "level": "error",
                              "suppressions": [{"status": "accepted"}],
                          }
                      ]
                  },
                  {"results": "not-a-list"},
              ],
          },
      )
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "dependencyAudit": {
                  "enabled": True,
                  "receiptPath": "sarif-suppressed.json",
              },
              "secretScan": {
                  "enabled": True,
                  "receiptPath": "sarif-suppressed.json",
              },
          },
      )
      self.assertEqual(dep_mod.evaluate_dependency_audit(ws, env={})[0], [])
      self.assertEqual(sec_mod.evaluate_secret_scan(ws, env={})[0], [])

      # Secret scan requireScanner=True and receiptPath traversal parity
      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "secretScan": {
                  "enabled": True,
                  "scanner": "gitleaks",
                  "requireScanner": True,
              }
          },
      )
      v_req, _ = sec_mod.evaluate_secret_scan(
          ws, env={}, which_fn=lambda _b: None
      )
      self.assertTrue(any("not installed" in v.lower() for v in v_req), v_req)

      self._write_json(
          ws / ".workflow" / "openssf_cwe_gates.json",
          {
              "secretScan": {
                  "enabled": True,
                  "receiptPath": "../escape.json",
              }
          },
      )
      v_trav, _ = sec_mod.evaluate_secret_scan(ws, env={})
      self.assertTrue(
          any("outside repository root" in v.lower() for v in v_trav), v_trav
      )

    # NBO-6: docs mention gateEnvAllowlist for MAKEFLOW_OPENSSF_* env overrides
    scar_packs_doc = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    self.assertIn("gateEnvAllowlist", scar_packs_doc)
    self.assertIn("MAKEFLOW_OPENSSF_", scar_packs_doc)


if __name__ == "__main__":
  unittest.main()

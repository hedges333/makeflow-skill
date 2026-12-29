#!/usr/bin/env python3
"""Hermetic unit tests for the NIST SSDF (SP 800-218) opt-in compliance Scar Pack (GH-652)."""

import json
import os
from pathlib import Path
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

_PACK_DIR = Path(_REPO_ROOT) / "packs" / "nist-ssdf"
_NIST_V11_URL = "https://csrc.nist.gov/pubs/sp/800/218/final"
_NIST_R1_IPD_URL = "https://csrc.nist.gov/pubs/sp/800/218/r1/ipd"
_EXPECTED_V11_PRACTICES = (
    "PO.1",
    "PO.2",
    "PO.3",
    "PO.4",
    "PO.5",
    "PS.1",
    "PS.2",
    "PS.3",
    "PW.1",
    "PW.2",
    "PW.4",
    "PW.5",
    "PW.6",
    "PW.7",
    "PW.8",
    "PW.9",
    "RV.1",
    "RV.2",
    "RV.3",
)


class TestNistSsdfManifestScarsAndFreshness(unittest.TestCase):
  """Verifies manifest provenance, critic rubric, 12 compiled scars, and watchlist freshness (GH-652)."""

  def test_manifest_provenance_waiver_policy_and_dual_watchlist(self) -> None:
    """packs/nist-ssdf/pack.json records SP 800-218 v1.1 provenance, Public-Domain license, and both NIST URLs."""
    from lib.packs.manifest import load_pack_manifest

    self.assertTrue(_PACK_DIR.is_dir(), f"Missing pack directory: {_PACK_DIR}")
    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.id, "nist-ssdf")
    self.assertEqual(manifest.kind, "compliance")
    self.assertEqual(manifest.languages, ("universal",))
    self.assertEqual(manifest.license, "Public-Domain")
    self.assertEqual(manifest.critic_rubric, "critic_rubric.md")
    self.assertEqual(len(manifest.manifest_sha256), 64)

    raw_manifest = json.loads(
        (_PACK_DIR / "pack.json").read_text(encoding="utf-8")
    )
    provenance = raw_manifest.get("provenance")
    self.assertIsInstance(provenance, dict)
    self.assertEqual(provenance["standard"], "NIST SP 800-218")
    self.assertEqual(provenance["version"], "1.1")
    self.assertIn("SP 800-218", provenance["citation"])
    self.assertIn("17 U.S.C.", provenance["licenseNotice"])
    self.assertEqual(provenance["url"], _NIST_V11_URL)
    for practice_id in ("PS.1", "PS.3", "PW.4", "PW.6", "PW.7", "PW.8", "RV.1"):
      self.assertIn(practice_id, provenance["practices"])
    for draft_id in ("PO.6", "PS.4"):
      self.assertNotIn(draft_id, provenance["practices"])
    for expected_id in _EXPECTED_V11_PRACTICES:
      self.assertIn(expected_id, provenance["practices"])

    self.assertIsNotNone(manifest.waiver_policy)
    assert manifest.waiver_policy is not None
    self.assertTrue(manifest.waiver_policy.allowed)
    self.assertTrue(manifest.waiver_policy.require_rationale)
    self.assertTrue(manifest.waiver_policy.require_approver)
    self.assertIn(
        "nist-ssdf-overly-broad-ci-permissions",
        manifest.waiver_policy.non_waivable_rules,
    )
    self.assertIn(
        "nist-ssdf-disabled-integrity-verification",
        manifest.waiver_policy.non_waivable_rules,
    )

    self.assertIsNotNone(manifest.watchlist)
    assert manifest.watchlist is not None
    watched_urls = [doc.url for doc in manifest.watchlist.upstream_docs]
    self.assertIn(_NIST_V11_URL, watched_urls)
    self.assertIn(_NIST_R1_IPD_URL, watched_urls)

  def test_critic_rubric_covers_ssdf_traceability_and_non_normative_ps4_note(
      self,
  ) -> None:
    """critic_rubric.md verifies threat-model deltas, dependencies, tests, waivers, and non-normative PS.4 note."""
    rubric_path = _PACK_DIR / "critic_rubric.md"
    self.assertTrue(rubric_path.is_file(), f"Missing {rubric_path}")
    text = rubric_path.read_text(encoding="utf-8")
    lower = text.lower()
    self.assertIn("threat-model", lower)
    self.assertIn("dependency", lower)
    self.assertIn("waiver", lower)
    self.assertIn("PW.4", text)
    self.assertIn("PW.8", text)
    self.assertIn("RV.2", text)
    self.assertIn("PS.4", text)
    self.assertIn("non-normative", lower)

  def test_twelve_compiled_scars_cover_po_ps_pw_rv_with_provenance_and_fts_search(
      self,
  ) -> None:
    """packs/nist-ssdf/scars/ compiles cleanly into scars_registry.db with 1-to-1 parity and FTS5 recall."""
    from lib.packs.mounting import validate_pack_scars_parity
    from lib.scars.builder import load_scar_json_files
    from lib.scars.query import query_scars

    scars_dir = _PACK_DIR / "scars"
    db_path = _PACK_DIR / "scars_registry.db"
    self.assertTrue(scars_dir.is_dir())
    self.assertTrue(db_path.is_file())

    loaded, errors = load_scar_json_files(str(scars_dir), pack_mode=True)
    self.assertEqual(errors, [], f"Scar JSON validation errors: {errors}")
    self.assertEqual(len(loaded), 12)

    parity = validate_pack_scars_parity(_PACK_DIR, pack_id="nist-ssdf")
    self.assertIsNotNone(parity)
    assert parity is not None
    self.assertTrue(parity.in_sync, parity.to_dict())
    self.assertEqual(parity.json_count, 12)

    covered_groups = set()
    for _rel, rec in loaded:
      self.assertEqual(rec["license"], "Public-Domain")
      self.assertEqual(rec["languages"], ["universal"])
      self.assertEqual(rec["reference_url"], _NIST_V11_URL)
      ref_src = rec["reference_source"] or ""
      self.assertIn("NIST SP 800-218", ref_src)
      self.assertIn("17 U.S.C.", ref_src)
      for group in ("PO.", "PS.", "PW.", "RV."):
        if group in ref_src:
          covered_groups.add(group.rstrip("."))

    self.assertEqual(covered_groups, {"PO", "PS", "PW", "RV"})

    # Verify FTS5 queries recall PO, PS, PW, and RV scars from compiled SQLite DB
    for query_text, expected_id in (
        ("security requirements planning", "SCAR-PACK-NIST-SSDF-0001"),
        ("github actions permissions", "SCAR-PACK-NIST-SSDF-0003"),
        ("pin github actions sha", "SCAR-PACK-NIST-SSDF-0006"),
        ("security policy disclosure", "SCAR-PACK-NIST-SSDF-0011"),
        ("vulnerability root cause fix", "SCAR-PACK-NIST-SSDF-0012"),
    ):
      rows = query_scars(str(db_path), query=query_text, language="universal")
      found_ids = [r["id"] for r in rows]
      self.assertIn(
          expected_id,
          found_ids,
          f"Query {query_text!r} did not return {expected_id}: {found_ids}",
      )

  def test_watchlist_freshness_tracks_both_nist_urls_hermetically(self) -> None:
    """check_pack_freshness audits both NIST SP 800-218 v1.1 Final and Rev. 1 IPD URLs offline."""
    from lib.packs.freshness import (
        HttpResponse,
        ProbeExecutionResult,
        check_pack_freshness,
    )
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    assert manifest.watchlist is not None
    seen_urls = []

    def _fake_http(
        _method: str, url: str, _headers: object, _timeout: float
    ) -> HttpResponse:
      seen_urls.append(url)
      return HttpResponse(
          status_code=200,
          headers={"ETag": '"nist-doc-v1"'},
          body=b"<html>NIST SP 800-218</html>",
          final_url=url,
      )

    def _ok_probe(_probe: object, _timeout: float) -> ProbeExecutionResult:
      return ProbeExecutionResult(
          exit_code=0,
          stdout="Python 3.12.0\n",
          stderr="",
          missing_binary=False,
      )

    report = check_pack_freshness(
        _PACK_DIR,
        today_iso=manifest.watchlist.last_verified_at,
        http_client=_fake_http,
        probe_runner=_ok_probe,
    )
    self.assertTrue(report.has_watchlist)
    self.assertFalse(report.stale)
    self.assertEqual(len(report.docs), 2)
    doc_urls = {doc.url for doc in report.docs}
    self.assertEqual(doc_urls, {_NIST_V11_URL, _NIST_R1_IPD_URL})
    self.assertIn(_NIST_V11_URL, seen_urls)
    self.assertIn(_NIST_R1_IPD_URL, seen_urls)

  def test_pack_contains_zero_copyleft_or_proprietary_markers(self) -> None:
    """packs/nist-ssdf/ contains only public-domain / clean-room original text."""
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
        self.assertNotIn(marker, content, f"Forbidden marker {marker!r} in {fpath}")


class TestNistSsdfSemgrepRulesAndFixtures(unittest.TestCase):
  """Verifies NIST SSDF supply-chain Semgrep YAML rules and positive/negative fixtures (GH-652)."""

  EXPECTED_RULE_FILES = (
      "yaml/unpinned-github-actions.yaml",
      "yaml/overly-broad-ci-permissions.yaml",
      "dockerfile/unpinned-base-image.yaml",
      "generic/curl-pipe-shell.yaml",
      "generic/disabled-integrity-verification.yaml",
  )

  def test_manifest_declares_rules_dir_and_all_five_rules_validate(self) -> None:
    """pack.json declares rulesDir='rules' and all five supply-chain rules pass YAML and offline compilation."""
    import io
    from lib.guards.semgrep_rules import (
        PACK_NON_RULE_DIRS,
        discover_semgrep_rule_files,
        validate_pack_semgrep_rules,
    )
    from lib.optional_tools import find_optional_tool
    from lib.packs.cli import ScarPackScript
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.rules_dir, "rules")

    rules_root = _PACK_DIR / "rules"
    for rel_rule in self.EXPECTED_RULE_FILES:
      self.assertTrue(
          (rules_root / rel_rule).is_file(),
          f"Missing Semgrep rule file: {rules_root / rel_rule}",
      )

    discovered = discover_semgrep_rule_files(
        str(rules_root), exclude_dirs=PACK_NON_RULE_DIRS
    )
    self.assertEqual(len(discovered), 5)

    yaml_res = validate_pack_semgrep_rules(str(rules_root), allow_empty=False)
    if not yaml_res.skipped:
      self.assertTrue(yaml_res.ok, yaml_res.errors)
      self.assertEqual(len(yaml_res.rules), 5)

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
    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if semgrep_bin and not yaml_res.skipped:
      self.assertEqual(payload["checks"]["semgrep_rules"], "PASSED")

  def test_positive_and_negative_fixtures_with_offline_semgrep(self) -> None:
    """Offline Semgrep fires exact rule IDs on positive fixtures and zero findings on negative fixtures."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.guards.semgrep_rules import (
        PACK_NON_RULE_DIRS,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    tests_dir = _PACK_DIR / "rules" / "tests"
    self.assertTrue(tests_dir.is_dir(), f"Missing rules/tests dir: {tests_dir}")

    fixtures = {
        "pos_yml": tests_dir / "positive_github_workflow.yml",
        "neg_yml": tests_dir / "negative_github_workflow.yml",
        "pos_docker": tests_dir / "positive.dockerfile",
        "neg_docker": tests_dir / "negative.dockerfile",
        "pos_sh": tests_dir / "positive_build_script.sh",
        "neg_sh": tests_dir / "negative_build_script.sh",
    }
    for name, path in fixtures.items():
      self.assertTrue(path.is_file(), f"Missing fixture {name}: {path}")

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if not semgrep_bin:
      self.skipTest("semgrep CLI not installed in PATH or .venv")

    rule_files = discover_semgrep_rule_files(
        str(_PACK_DIR / "rules"), exclude_dirs=PACK_NON_RULE_DIRS
    )

    def _scan_fixture(target_path: Path):
      return run_semgrep_scan(
          targets=[str(target_path)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )

    # Positive GitHub Actions workflow
    pos_yml_scan = _scan_fixture(fixtures["pos_yml"])
    self.assertEqual(pos_yml_scan.status, "VIOLATIONS", pos_yml_scan.errors)
    pos_yml_rules = {f.rule_id.rsplit(".", 1)[-1] for f in pos_yml_scan.findings}
    self.assertIn("nist-ssdf-unpinned-github-actions", pos_yml_rules)
    self.assertIn("nist-ssdf-overly-broad-ci-permissions", pos_yml_rules)
    self.assertIn("nist-ssdf-curl-pipe-shell", pos_yml_rules)
    self.assertIn("nist-ssdf-disabled-integrity-verification", pos_yml_rules)
    self.assertNotIn("nist-ssdf-unpinned-base-image", pos_yml_rules)

    # Positive Dockerfile
    pos_docker_scan = _scan_fixture(fixtures["pos_docker"])
    self.assertEqual(pos_docker_scan.status, "VIOLATIONS", pos_docker_scan.errors)
    pos_docker_rules = {
        f.rule_id.rsplit(".", 1)[-1] for f in pos_docker_scan.findings
    }
    self.assertIn("nist-ssdf-unpinned-base-image", pos_docker_rules)
    self.assertIn("nist-ssdf-curl-pipe-shell", pos_docker_rules)
    self.assertIn("nist-ssdf-disabled-integrity-verification", pos_docker_rules)

    # Positive shell build script
    pos_sh_scan = _scan_fixture(fixtures["pos_sh"])
    self.assertEqual(pos_sh_scan.status, "VIOLATIONS", pos_sh_scan.errors)
    pos_sh_rules = {f.rule_id.rsplit(".", 1)[-1] for f in pos_sh_scan.findings}
    self.assertIn("nist-ssdf-curl-pipe-shell", pos_sh_rules)
    self.assertIn("nist-ssdf-disabled-integrity-verification", pos_sh_rules)

    # Negative clean fixtures must yield 0 findings
    for neg_key in ("neg_yml", "neg_docker", "neg_sh"):
      neg_scan = _scan_fixture(fixtures[neg_key])
      self.assertEqual(
          neg_scan.status,
          "PASSED",
          f"{neg_key} unexpectedly failed: errors={neg_scan.errors}, findings={neg_scan.findings}",
      )
      self.assertEqual(len(neg_scan.findings), 0, neg_scan.findings)


class TestNistSsdfGatesAndComplianceReceipts(unittest.TestCase):
  """Verifies deterministic SSDF gates, optional SBOM/vuln hooks, waivers, and compliance receipts (GH-652)."""

  @staticmethod
  def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

  @staticmethod
  def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

  def _strict_pack_config(
      self,
      *,
      enforcement: str = "strict",
      gate_env_allowlist: list[str] | None = None,
  ) -> dict:
    packs_cfg: dict = {
        "enabled": [],
        "disabled": [],
        "paths": [str(_PACK_DIR)],
        "enforcement": enforcement,
    }
    if gate_env_allowlist is not None:
      packs_cfg["gateEnvAllowlist"] = list(gate_env_allowlist)
    return {"packs": packs_cfg}

  def test_manifest_declares_both_ssdf_gates(self) -> None:
    """pack.json declares ssdf-lockfile-and-security-policy and ssdf-sbom-and-vuln-receipt."""
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    gate_ids = [g.id for g in manifest.gates]
    self.assertEqual(
        gate_ids,
        [
            "ssdf-lockfile-and-security-policy",
            "ssdf-sbom-and-vuln-receipt",
        ],
    )

  def test_compliant_repo_passes_and_records_compliance_receipt(self) -> None:
    """Compliant repo passes strict mode and records pack version, manifestSha256, and gate outcomes."""
    import tempfile
    from lib.packs.compliance import evaluate_pack_compliance
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp)
      self._write_text(
          ws / "SECURITY.md",
          "# Security Policy\n\nReport vulnerabilities to security@example.org.\n",
      )
      self._write_json(ws / "package.json", {"name": "demo", "version": "1.0.0"})
      self._write_json(
          ws / "package-lock.json",
          {"name": "demo", "lockfileVersion": 3, "packages": {}},
      )
      self._write_text(ws / "src" / "app.py", "print('ok')\n")

      ev = evaluate_pack_compliance(
          ticket_files=("src/app.py",),
          config=self._strict_pack_config(enforcement="strict"),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(ev.ok, f"Unexpected compliance errors: {ev.errors}")
      self.assertFalse(ev.is_noop)
      assert ev.payload is not None
      self.assertEqual(len(ev.payload["activePacks"]), 1)
      entry = ev.payload["activePacks"][0]
      self.assertEqual(entry["id"], "nist-ssdf")
      self.assertEqual(entry["version"], manifest.version)
      self.assertEqual(entry["manifestSha256"], manifest.manifest_sha256)
      gates_by_id = {g["id"]: g for g in entry["gates"]}
      self.assertEqual(
          gates_by_id["ssdf-lockfile-and-security-policy"]["status"], "PASSED"
      )
      self.assertEqual(
          gates_by_id["ssdf-sbom-and-vuln-receipt"]["status"], "PASSED"
      )

  def test_hygiene_gate_fails_closed_on_missing_security_md_or_lockfiles(
      self,
  ) -> None:
    """Missing SECURITY.md, missing Cargo.lock, or unpinned requirements.txt fail closed with exact reasons."""
    import tempfile
    from lib.packs.compliance import evaluate_pack_compliance

    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp)
      self._write_text(ws / "src" / "lib.rs", "pub fn ok() -> i32 { 1 }\n")
      self._write_text(ws / "Cargo.toml", '[package]\nname = "demo"\n')

      ev = evaluate_pack_compliance(
          ticket_files=("src/lib.rs",),
          config=self._strict_pack_config(enforcement="strict"),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev.ok)
      self.assertEqual(ev.error_code, "PACK_GATE_FAILED")
      assert ev.payload is not None
      gates_by_id = {
          g["id"]: g for g in ev.payload["activePacks"][0]["gates"]
      }
      hygiene = gates_by_id["ssdf-lockfile-and-security-policy"]
      self.assertEqual(hygiene["status"], "FAILED")
      self.assertTrue(hygiene["blocking"])
      self.assertIn("SECURITY.md", hygiene["outputTail"])
      self.assertIn("Cargo.toml", hygiene["outputTail"])

      # Advisory mode surfaces diagnostic without blocking
      ev_adv = evaluate_pack_compliance(
          ticket_files=("src/lib.rs",),
          config=self._strict_pack_config(enforcement="advisory"),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(ev_adv.ok)
      assert ev_adv.payload is not None
      adv_diags = ev_adv.payload.get("advisoryDiagnostics") or []
      self.assertTrue(
          any(
              d.get("kind") == "gate_failure"
              and d.get("gateId") == "ssdf-lockfile-and-security-policy"
              for d in adv_diags
          ),
          adv_diags,
      )

      # Unpinned requirements.txt for pyproject.toml fails; pinned == passes
      self._write_text(ws / ".github" / "SECURITY.md", "# Security\n")
      self._write_text(ws / "Cargo.lock", "# lock\n")
      self._write_text(ws / "pyproject.toml", '[project]\nname = "demo"\n')
      self._write_text(ws / "requirements.txt", "requests>=2.0\n")
      ev_unpinned = evaluate_pack_compliance(
          ticket_files=("src/lib.rs",),
          config=self._strict_pack_config(enforcement="strict"),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_unpinned.ok)
      assert ev_unpinned.payload is not None
      tail_unpinned = ev_unpinned.payload["activePacks"][0]["gates"][0][
          "outputTail"
      ]
      self.assertIn("pyproject.toml", tail_unpinned)

      self._write_text(ws / "requirements.txt", "requests==2.32.3\n")
      ev_pinned = evaluate_pack_compliance(
          ticket_files=("src/lib.rs",),
          config=self._strict_pack_config(enforcement="strict"),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(ev_pinned.ok, ev_pinned.errors)

  def test_optional_sbom_and_vuln_receipt_gate_behavior(self) -> None:
    """ssdf-sbom-and-vuln-receipt validates CycloneDX, SPDX, SARIF, path containment, and critical vulns when enabled."""
    import tempfile
    from lib.packs.compliance import evaluate_pack_compliance

    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp)
      self._write_text(ws / "SECURITY.md", "# Security Policy\n")
      self._write_text(ws / "app.py", "x = 1\n")

      # 1. Enabled via .workflow/ssdf_gates.json with missing SBOM -> fails closed
      self._write_json(
          ws / ".workflow" / "ssdf_gates.json",
          {"requireSbom": True, "requireVulnScan": True},
      )
      ev_missing = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=self._strict_pack_config(enforcement="strict"),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_missing.ok)
      assert ev_missing.payload is not None
      gates_missing = {
          g["id"]: g for g in ev_missing.payload["activePacks"][0]["gates"]
      }
      rec_gate = gates_missing["ssdf-sbom-and-vuln-receipt"]
      self.assertEqual(rec_gate["status"], "FAILED")
      self.assertIn("SBOM", rec_gate["outputTail"])
      self.assertIn("vulnerability", rec_gate["outputTail"].lower())

      # 2. Path traversal in sbomPath -> fails closed
      self._write_json(
          ws / ".workflow" / "ssdf_gates.json",
          {"requireSbom": True, "sbomPath": "../escaped.json"},
      )
      ev_escape = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=self._strict_pack_config(enforcement="strict"),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_escape.ok)
      assert ev_escape.payload is not None
      gates_escape = {
          g["id"]: g for g in ev_escape.payload["activePacks"][0]["gates"]
      }
      self.assertIn(
          "outside repository root",
          gates_escape["ssdf-sbom-and-vuln-receipt"]["outputTail"].lower(),
      )

      # 3. Valid CycloneDX SBOM + clean SARIF -> passes
      self._write_json(
          ws / ".workflow" / "ssdf_gates.json",
          {
              "requireSbom": True,
              "sbomPath": "sbom.cdx.json",
              "requireVulnScan": True,
              "vulnScanPath": "vuln.sarif.json",
              "failOnCritical": True,
          },
      )
      self._write_json(
          ws / "sbom.cdx.json",
          {"bomFormat": "CycloneDX", "specVersion": "1.5", "components": []},
      )
      self._write_json(
          ws / "vuln.sarif.json",
          {"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "trivy"}}, "results": []}]},
      )
      ev_ok = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=self._strict_pack_config(enforcement="strict"),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(ev_ok.ok, ev_ok.errors)

      # 4. Valid SPDX SBOM + JSON receipt with unwaived CRITICAL -> fails closed
      self._write_json(
          ws / ".workflow" / "ssdf_gates.json",
          {
              "requireSbom": True,
              "sbomPath": "sbom.spdx.json",
              "requireVulnScan": True,
              "vulnScanPath": "vuln.json",
              "failOnCritical": True,
          },
      )
      self._write_json(
          ws / "sbom.spdx.json",
          {"spdxVersion": "SPDX-2.3", "SPDXID": "SPDXRef-DOCUMENT", "name": "demo"},
      )
      self._write_json(
          ws / "vuln.json",
          {
              "scanner": "osv-scanner",
              "vulnerabilities": [{"id": "CVE-2026-0001", "severity": "CRITICAL"}],
          },
      )
      ev_crit = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=self._strict_pack_config(enforcement="strict"),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_crit.ok)
      assert ev_crit.payload is not None
      gates_crit = {
          g["id"]: g for g in ev_crit.payload["activePacks"][0]["gates"]
      }
      self.assertIn(
          "CRITICAL",
          gates_crit["ssdf-sbom-and-vuln-receipt"]["outputTail"],
      )

      # 5. Allowlisted MAKEFLOW_SSDF_REQUIRE_SBOM env var enables hook without file config
      (ws / ".workflow" / "ssdf_gates.json").unlink()
      (ws / "sbom.cdx.json").unlink()
      (ws / "sbom.spdx.json").unlink()
      ev_env = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=self._strict_pack_config(
              enforcement="strict",
              gate_env_allowlist=["MAKEFLOW_SSDF_REQUIRE_SBOM"],
          ),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          env={**os.environ, "MAKEFLOW_SSDF_REQUIRE_SBOM": "1"},
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_env.ok)
      assert ev_env.payload is not None
      gates_env = {
          g["id"]: g for g in ev_env.payload["activePacks"][0]["gates"]
      }
      self.assertEqual(gates_env["ssdf-sbom-and-vuln-receipt"]["status"], "FAILED")

  def test_waiver_policy_allows_waivable_gate_and_rejects_non_waivable_rule(
      self,
  ) -> None:
    """Valid human waiver waives hygiene gate; nonWaivableRules reject waivers fail-closed."""
    import tempfile
    from lib.packs.compliance import evaluate_pack_compliance

    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp)
      state_dir = ws / ".workflow" / "state"
      self._write_text(ws / "app.py", "x = 1\n")

      # Valid waiver for ssdf-lockfile-and-security-policy
      self._write_json(
          state_dir / "ticket_packs.json",
          {
              "waivers": [
                  {
                      "packId": "nist-ssdf",
                      "ruleId": "ssdf-lockfile-and-security-policy",
                      "rationale": "Bootstrap prototype before SECURITY.md review.",
                      "approver": "security-lead",
                      "approvedAt": "2026-12-29",
                      "expiresAt": "2027-01-15",
                  }
              ]
          },
      )
      ev_waived = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=self._strict_pack_config(enforcement="strict"),
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          today_iso="2026-12-29",
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(ev_waived.ok, ev_waived.errors)
      assert ev_waived.payload is not None
      gates_waived = {
          g["id"]: g for g in ev_waived.payload["activePacks"][0]["gates"]
      }
      self.assertEqual(
          gates_waived["ssdf-lockfile-and-security-policy"]["status"], "WAIVED"
      )
      self.assertEqual(
          gates_waived["ssdf-lockfile-and-security-policy"]["waivedBy"],
          "security-lead",
      )

      # Non-waivable rule must be rejected fail-closed
      self._write_json(
          state_dir / "ticket_packs.json",
          {
              "waivers": [
                  {
                      "packId": "nist-ssdf",
                      "ruleId": "nist-ssdf-overly-broad-ci-permissions",
                      "rationale": "Attempted bypass.",
                      "approver": "security-lead",
                      "approvedAt": "2026-12-29",
                      "expiresAt": "2027-01-15",
                  }
              ]
          },
      )
      ev_rejected = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=self._strict_pack_config(enforcement="strict"),
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          today_iso="2026-12-29",
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_rejected.ok)
      self.assertEqual(ev_rejected.error_code, "PACK_WAIVER_INVALID")
      self.assertTrue(
          any("non-waivable" in err.lower() for err in ev_rejected.errors),
          ev_rejected.errors,
      )


class TestNistSsdfDiscoveryAndDocsSync(unittest.TestCase):
  """Verifies bundled pack discovery, full CLI validation, and documentation tree parity (GH-652)."""

  def test_bundled_discovery_and_full_cli_validation_pass(self) -> None:
    """packs/nist-ssdf/ is discovered as bundled opt-in pack and passes every scar_pack.py validate check."""
    import io
    from lib.optional_tools import find_optional_tool
    from lib.packs.cli import ScarPackScript
    from lib.packs.discovery import discover_installed_packs

    bundled = discover_installed_packs(plugin_root=_REPO_ROOT)
    by_id = {dp.manifest.id: dp for dp in bundled}
    self.assertIn("nist-ssdf", by_id)
    self.assertEqual(by_id["nist-ssdf"].source, "bundled")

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

  def test_docs_reference_nist_ssdf_compliance_pack(self) -> None:
    """docs/scar-packs.md and docs/index.md document packs/nist-ssdf/ and optional receipt config."""
    scar_packs_doc = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    index_doc = (Path(_REPO_ROOT) / "docs" / "index.md").read_text(
        encoding="utf-8"
    )
    self.assertIn("packs/nist-ssdf/", scar_packs_doc)
    self.assertIn("ssdf_gates.json", scar_packs_doc)
    self.assertIn("https://csrc.nist.gov/pubs/sp/800/218/r1/ipd", scar_packs_doc)
    self.assertIn("packs/nist-ssdf/", index_doc)


class TestNistSsdfRound1RemediationRegressions(unittest.TestCase):
  """Regression tests for Round 1 BLOCKER-1..3 and NBO-1..5 (GH-652)."""

  @staticmethod
  def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

  @staticmethod
  def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

  @staticmethod
  def _load_gate_module(filename: str):
    import importlib.util

    gate_path = _PACK_DIR / "gates" / filename
    spec = importlib.util.spec_from_file_location(
        f"_ssdf_gate_{gate_path.stem}", str(gate_path)
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    prev_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
      spec.loader.exec_module(mod)
    finally:
      sys.dont_write_bytecode = prev_dont_write
    return mod

  def test_blocker1_and_nbo3_multiline_hash_pinned_requirements_and_empty_lockfiles(
      self,
  ) -> None:
    """pip-compile --generate-hashes passes; unpinned backslash lines, masking, standalone unpinned, and zero-byte locks fail."""
    import tempfile

    hygiene = self._load_gate_module("check_ssdf_hygiene.py")

    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp)
      self._write_text(ws / "SECURITY.md", "# Security\n")
      self._write_text(ws / "pyproject.toml", '[project]\nname = "demo"\n')

      # 1. Valid pip-compile --generate-hashes multiline lockfile passes
      self._write_text(
          ws / "requirements.txt",
          (
              "requests==2.32.3 \\\n"
              "    --hash=sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef \\\n"
              "    --hash=sha256:fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210\n"
              "urllib3==2.2.2 \\\n"
              "    --hash=sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n"
          ),
      )
      self.assertEqual(hygiene.evaluate_ssdf_hygiene(ws), [])

      # 2. Unpinned backslash-continued line fails even alongside pinned entries
      self._write_text(
          ws / "requirements.txt",
          (
              "requests==2.32.3\n"
              "urllib3>=2.0 \\\n"
              "    --hash=sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n"
          ),
      )
      errs_unpinned_cont = hygiene.evaluate_ssdf_hygiene(ws)
      self.assertTrue(
          any("pyproject.toml" in e or "requirements.txt" in e for e in errs_unpinned_cont),
          errs_unpinned_cont,
      )

      # 3. Pinned requirements-dev.txt cannot mask unpinned production requirements.txt
      self._write_text(ws / "requirements-dev.txt", "pytest==8.3.0\n")
      errs_masked = hygiene.evaluate_ssdf_hygiene(ws)
      self.assertTrue(
          any("requirements.txt" in e or "pyproject.toml" in e for e in errs_masked),
          errs_masked,
      )

      # 4. Standalone unpinned requirements.txt (no pyproject.toml) fails; pinned passes
      (ws / "pyproject.toml").unlink()
      (ws / "requirements-dev.txt").unlink()
      errs_standalone = hygiene.evaluate_ssdf_hygiene(ws)
      self.assertTrue(
          any("requirements.txt" in e for e in errs_standalone),
          errs_standalone,
      )
      self._write_text(ws / "requirements.txt", "requests==2.32.3\n")
      self.assertEqual(hygiene.evaluate_ssdf_hygiene(ws), [])

      # 5. Zero-byte Cargo.lock fails closed
      self._write_text(ws / "Cargo.toml", '[package]\nname = "demo"\n')
      self._write_text(ws / "Cargo.lock", "")
      errs_empty_lock = hygiene.evaluate_ssdf_hygiene(ws)
      self.assertTrue(
          any("Cargo.toml" in e for e in errs_empty_lock),
          errs_empty_lock,
      )

  def test_blocker2_curl_config_k_safe_and_git_config_sslverify_false_flagged(
      self,
  ) -> None:
    """curl -K yields 0 findings while curl -k, curl -fsSLk, and git config http.sslVerify false fire."""
    import tempfile
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.optional_tools import find_optional_tool

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if not semgrep_bin:
      self.skipTest("semgrep CLI not installed in PATH or .venv")

    rule_file = str(
        _PACK_DIR / "rules" / "generic" / "disabled-integrity-verification.yaml"
    )
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      safe_sh = root / "safe_curl_config.sh"
      self._write_text(
          safe_sh,
          "#!/usr/bin/env bash\ncurl -K /etc/curl/auth.cfg -fsSL https://example.org/file.tar.gz -o file.tar.gz\n",
      )
      unsafe_sh = root / "unsafe_git_and_curl.sh"
      self._write_text(
          unsafe_sh,
          (
              "#!/usr/bin/env bash\n"
              "git config --global http.sslVerify false\n"
              "curl -fsSLk https://example.org/file.tar.gz -o file.tar.gz\n"
          ),
      )

      safe_scan = run_semgrep_scan(
          targets=[str(safe_sh)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=[rule_file],
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(safe_scan.status, "PASSED", safe_scan.findings)
      self.assertEqual(len(safe_scan.findings), 0)

      unsafe_scan = run_semgrep_scan(
          targets=[str(unsafe_sh)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=[rule_file],
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(unsafe_scan.status, "VIOLATIONS", unsafe_scan.errors)
      self.assertEqual(len(unsafe_scan.findings), 2, unsafe_scan.findings)

  def test_blocker3_dockerfile_malformed_digest_registry_port_and_tagless_remote(
      self,
  ) -> None:
    """Malformed digest, registry port, and tagless remote images fire; valid digest-pinned images with ports pass."""
    import tempfile
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.optional_tools import find_optional_tool

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if not semgrep_bin:
      self.skipTest("semgrep CLI not installed in PATH or .venv")

    rule_file = str(
        _PACK_DIR / "rules" / "dockerfile" / "unpinned-base-image.yaml"
    )
    digest = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      bad_df = root / "bad.dockerfile"
      self._write_text(
          bad_df,
          (
              "FROM python:3.12@sha256:short\n"
              "FROM registry.example.com:5000/org/app:latest\n"
              "FROM ghcr.io/org/app\n"
              "FROM registry.example.com:5000/org/app\n"
              "FROM --platform=linux/amd64 python:latest\n"
              "FROM --platform=linux/amd64 ghcr.io/org/app\n"
          ),
      )
      good_df = root / "good.dockerfile"
      self._write_text(
          good_df,
          (
              f"FROM registry.example.com:5000/org/app:1.2@sha256:{digest} AS builder\n"
              f"FROM ghcr.io/org/app@sha256:{digest} AS tools\n"
              f"FROM --platform=linux/amd64 python:3.12-slim@sha256:{digest} AS multiarch\n"
              "FROM --platform=linux/amd64 builder AS runtime\n"
              "FROM --platform=linux/amd64 scratch AS minimal\n"
          ),
      )

      bad_scan = run_semgrep_scan(
          targets=[str(bad_df)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=[rule_file],
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(bad_scan.status, "VIOLATIONS", bad_scan.errors)
      self.assertEqual(len(bad_scan.findings), 6, bad_scan.findings)

      good_scan = run_semgrep_scan(
          targets=[str(good_df)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=[rule_file],
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(good_scan.status, "PASSED", good_scan.findings)
      self.assertEqual(len(good_scan.findings), 0)

  def test_nbo1_nbo2_nbo4_env_bool_symlinks_sarif_suppressions_and_malformed_json(
      self,
  ) -> None:
    """Invalid MAKEFLOW_SSDF_* booleans, symlink escapes, symlinked repo_root, SARIF rejections, and malformed JSON fail closed."""
    import tempfile

    hygiene = self._load_gate_module("check_ssdf_hygiene.py")
    receipts = self._load_gate_module("check_ssdf_receipts.py")

    with tempfile.TemporaryDirectory() as tmp:
      base = Path(tmp)
      real_ws = base / "real_ws"
      real_ws.mkdir()
      outside = base / "outside_secret.json"
      self._write_json(
          outside,
          {"bomFormat": "CycloneDX", "specVersion": "1.5", "components": []},
      )
      self._write_text(real_ws / "SECURITY.md", "# Security\n")

      # NBO-2: Direct call with unresolved symlinked repo_root succeeds on valid files
      link_ws = base / "link_ws"
      link_ws.symlink_to(real_ws)
      self.assertEqual(hygiene.evaluate_ssdf_hygiene(link_ws), [])

      # NBO-2: Symlinked SECURITY.md escaping repo_root fails closed
      (real_ws / "SECURITY.md").unlink()
      (real_ws / "SECURITY.md").symlink_to(outside)
      errs_sym_sec = hygiene.evaluate_ssdf_hygiene(real_ws)
      self.assertTrue(any("SECURITY.md" in e for e in errs_sym_sec), errs_sym_sec)
      (real_ws / "SECURITY.md").unlink()
      self._write_text(real_ws / "SECURITY.md", "# Security\n")

      # NBO-2: Symlinked sbom.cdx.json escaping repo_root fails closed
      (real_ws / "sbom.cdx.json").symlink_to(outside)
      errs_sym_sbom = receipts.evaluate_ssdf_receipts(
          real_ws,
          env={"MAKEFLOW_SSDF_REQUIRE_SBOM": "1", "MAKEFLOW_SSDF_SBOM_PATH": "sbom.cdx.json"},
      )
      self.assertTrue(
          any("outside repository root" in e.lower() for e in errs_sym_sbom),
          errs_sym_sbom,
      )
      (real_ws / "sbom.cdx.json").unlink()

      # NBO-1: Unrecognized non-empty boolean env var fails closed
      errs_bad_env = receipts.evaluate_ssdf_receipts(
          real_ws, env={"MAKEFLOW_SSDF_REQUIRE_SBOM": "enabled"}
      )
      self.assertTrue(
          any("MAKEFLOW_SSDF_REQUIRE_SBOM" in e for e in errs_bad_env),
          errs_bad_env,
      )

      # NBO-4: Malformed JSON config and SBOM fail closed
      self._write_text(real_ws / ".workflow" / "ssdf_gates.json", "{not-json")
      errs_bad_cfg = receipts.evaluate_ssdf_receipts(real_ws, env={})
      self.assertTrue(
          any("ssdf_gates.json" in e for e in errs_bad_cfg), errs_bad_cfg
      )
      self._write_json(
          real_ws / ".workflow" / "ssdf_gates.json",
          {"requireSbom": True, "sbomPath": "sbom.cdx.json"},
      )
      self._write_text(real_ws / "sbom.cdx.json", "{bad-sbom")
      errs_bad_sbom = receipts.evaluate_ssdf_receipts(real_ws, env={})
      self.assertTrue(
          any("Invalid SBOM JSON" in e for e in errs_bad_sbom), errs_bad_sbom
      )

      # NBO-4: SARIF blank version fails closed
      self._write_json(
          real_ws / ".workflow" / "ssdf_gates.json",
          {"requireVulnScan": True, "vulnScanPath": "vuln.sarif.json"},
      )
      self._write_json(real_ws / "vuln.sarif.json", {"version": "   ", "runs": []})
      errs_blank_ver = receipts.evaluate_ssdf_receipts(real_ws, env={})
      self.assertTrue(
          any("SARIF" in e for e in errs_blank_ver), errs_blank_ver
      )

      # NBO-4: SARIF critical finding with rejected suppression fails closed
      self._write_json(
          real_ws / "vuln.sarif.json",
          {
              "version": "2.1.0",
              "runs": [
                  {
                      "results": [
                          {
                              "level": "error",
                              "suppressions": [
                                  {"kind": "inSource", "status": "rejected"}
                              ],
                          }
                      ]
                  }
              ],
          },
      )
      errs_rejected_sup = receipts.evaluate_ssdf_receipts(real_ws, env={})
      self.assertTrue(
          any("CRITICAL" in e for e in errs_rejected_sup), errs_rejected_sup
      )

      # NBO-4: SARIF accepted suppression passes
      self._write_json(
          real_ws / "vuln.sarif.json",
          {
              "version": "2.1.0",
              "runs": [
                  {
                      "results": [
                          {
                              "level": "error",
                              "suppressions": [
                                  {"kind": "inSource", "status": "accepted"}
                              ],
                          }
                      ]
                  }
              ],
          },
      )
      self.assertEqual(receipts.evaluate_ssdf_receipts(real_ws, env={}), [])

      # NBO-4: Generic JSON waived critical finding passes
      self._write_json(
          real_ws / ".workflow" / "ssdf_gates.json",
          {"requireVulnScan": True, "vulnScanPath": "vuln.json"},
      )
      self._write_json(
          real_ws / "vuln.json",
          {
              "scanner": "osv-scanner",
              "vulnerabilities": [
                  {"id": "CVE-2026-0001", "severity": "CRITICAL", "waived": True}
              ],
          },
      )
      self.assertEqual(receipts.evaluate_ssdf_receipts(real_ws, env={}), [])


if __name__ == "__main__":
  unittest.main()

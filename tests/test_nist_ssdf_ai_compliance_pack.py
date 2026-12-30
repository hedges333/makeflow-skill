#!/usr/bin/env python3
"""Hermetic unit tests for the NIST SP 800-218A (SSDF GenAI) compliance Scar Pack (GH-831)."""

import json
import os
from pathlib import Path
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

_PACK_DIR = Path(_REPO_ROOT) / "packs" / "nist-ssdf-ai"
_NIST_218A_URL = "https://csrc.nist.gov/pubs/sp/800/218a/final"
_NIST_218_URL = "https://csrc.nist.gov/pubs/sp/800/218/final"
_EXPECTED_218A_PRACTICES = (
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
    "PW.3",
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


class TestNistSsdfAiManifestScarsAndFreshness(unittest.TestCase):
  """Verifies manifest provenance, critic rubric, 12 compiled scars, and watchlist freshness (GH-831)."""

  def test_manifest_provenance_waiver_policy_and_dual_watchlist(self) -> None:
    """packs/nist-ssdf-ai/pack.json records SP 800-218A provenance, Public-Domain license, PW.3, and both NIST URLs."""
    from lib.packs.manifest import load_pack_manifest

    self.assertTrue(_PACK_DIR.is_dir(), f"Missing pack directory: {_PACK_DIR}")
    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.id, "nist-ssdf-ai")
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
    self.assertEqual(provenance["standard"], "NIST SP 800-218A")
    self.assertIn("2024", str(provenance["version"]))
    self.assertIn("SP 800-218A", provenance["citation"])
    self.assertIn("17 U.S.C.", provenance["licenseNotice"])
    self.assertEqual(provenance["url"], _NIST_218A_URL)
    for expected_id in _EXPECTED_218A_PRACTICES:
      self.assertIn(expected_id, provenance["practices"])

    self.assertIsNotNone(manifest.waiver_policy)
    assert manifest.waiver_policy is not None
    self.assertTrue(manifest.waiver_policy.allowed)
    self.assertTrue(manifest.waiver_policy.require_rationale)
    self.assertTrue(manifest.waiver_policy.require_approver)
    for non_waivable in (
        "nist-ssdf-ai-unsafe-model-deserialization",
        "nist-ssdf-ai-trust-remote-code",
        "nist-ssdf-ai-hardcoded-provider-api-key",
    ):
      self.assertIn(non_waivable, manifest.waiver_policy.non_waivable_rules)

    self.assertIsNotNone(manifest.watchlist)
    assert manifest.watchlist is not None
    watched_urls = [doc.url for doc in manifest.watchlist.upstream_docs]
    self.assertIn(_NIST_218A_URL, watched_urls)
    self.assertIn(_NIST_218_URL, watched_urls)

  def test_critic_rubric_covers_ai_ssdf_traceability(self) -> None:
    """critic_rubric.md verifies dataset provenance, pinned models, inference boundaries, eval/red-team, and waivers."""
    rubric_path = _PACK_DIR / "critic_rubric.md"
    self.assertTrue(rubric_path.is_file(), f"Missing {rubric_path}")
    text = rubric_path.read_text(encoding="utf-8")
    lower = text.lower()
    for term in (
        "dataset provenance",
        "pinned",
        "prompt",
        "tool",
        "red-team",
        "waiver",
    ):
      self.assertIn(term, lower)
    for practice in ("PW.3", "PS.1", "PW.4", "PW.8", "RV.2"):
      self.assertIn(practice, text)

  def test_twelve_compiled_scars_cover_po_ps_pw_rv_with_provenance_and_fts_search(
      self,
  ) -> None:
    """packs/nist-ssdf-ai/scars/ compiles cleanly into scars_registry.db with 1-to-1 parity and FTS5 recall."""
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

    parity = validate_pack_scars_parity(_PACK_DIR, pack_id="nist-ssdf-ai")
    self.assertIsNotNone(parity)
    assert parity is not None
    self.assertTrue(parity.in_sync, parity.to_dict())
    self.assertEqual(parity.json_count, 12)

    covered_groups = set()
    saw_pw3 = False
    for _rel, rec in loaded:
      self.assertTrue(rec["id"].startswith("SCAR-PACK-NIST-SSDF-AI-"))
      self.assertEqual(rec["license"], "Public-Domain")
      self.assertEqual(rec["languages"], ["universal"])
      self.assertEqual(rec["reference_url"], _NIST_218A_URL)
      ref_src = rec["reference_source"] or ""
      self.assertIn("NIST SP 800-218A", ref_src)
      self.assertIn("17 U.S.C.", ref_src)
      if "PW.3" in ref_src:
        saw_pw3 = True
      for group in ("PO.", "PS.", "PW.", "RV."):
        if group in ref_src:
          covered_groups.add(group.rstrip("."))

    self.assertEqual(covered_groups, {"PO", "PS", "PW", "RV"})
    self.assertTrue(saw_pw3, "Expected at least one scar referencing SP 800-218A PW.3")

    for query_text, expected_id in (
        ("ai risk governance", "SCAR-PACK-NIST-SSDF-AI-0001"),
        ("training data provenance", "SCAR-PACK-NIST-SSDF-AI-0003"),
        ("from_pretrained revision commit", "SCAR-PACK-NIST-SSDF-AI-0004"),
        ("unsafe model deserialization", "SCAR-PACK-NIST-SSDF-AI-0005"),
        ("trust_remote_code false", "SCAR-PACK-NIST-SSDF-AI-0006"),
        ("unvalidated tool execution sink", "SCAR-PACK-NIST-SSDF-AI-0008"),
        ("ai evaluation benchmark receipt", "SCAR-PACK-NIST-SSDF-AI-0010"),
        ("ai vulnerability response", "SCAR-PACK-NIST-SSDF-AI-0012"),
    ):
      rows = query_scars(str(db_path), query=query_text, language="universal")
      found_ids = [r["id"] for r in rows]
      self.assertIn(
          expected_id,
          found_ids,
          f"Query {query_text!r} did not return {expected_id}: {found_ids}",
      )

  def test_watchlist_freshness_tracks_218a_and_parent_218_hermetically(
      self,
  ) -> None:
    """check_pack_freshness audits both NIST SP 800-218A Final and parent SP 800-218 Final URLs offline."""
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
          headers={"ETag": '"nist-218a-v1"'},
          body=b"<html>NIST SP 800-218A</html>",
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
    self.assertEqual(doc_urls, {_NIST_218A_URL, _NIST_218_URL})
    self.assertIn(_NIST_218A_URL, seen_urls)
    self.assertIn(_NIST_218_URL, seen_urls)

  def test_pack_contains_zero_copyleft_or_proprietary_markers(self) -> None:
    """packs/nist-ssdf-ai/ contains only public-domain / clean-room original text."""
    self.assertTrue(_PACK_DIR.is_dir(), f"Missing pack directory: {_PACK_DIR}")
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
            marker, content, f"Forbidden marker {marker!r} in {fpath}"
        )


class TestNistSsdfAiSemgrepRulesAndFixtures(unittest.TestCase):
  """Verifies NIST SP 800-218A AI security Semgrep YAML rules and positive/negative fixtures (GH-831)."""

  EXPECTED_RULE_FILES = (
      "python/unsafe-model-deserialization.yaml",
      "python/unpinned-model-or-dataset-revision.yaml",
      "python/trust-remote-code-enabled.yaml",
      "generic/hardcoded-ai-provider-api-key.yaml",
      "python/unvalidated-ai-tool-execution-sink.yaml",
  )

  def test_manifest_declares_rules_dir_and_all_five_rules_validate(self) -> None:
    """pack.json declares rulesDir='rules' and all five AI rules pass YAML and offline compilation."""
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
    """Offline Semgrep fires exact nist-ssdf-ai-* rule IDs on positive fixtures and zero on negative fixtures."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.guards.semgrep_rules import (
        PACK_NON_RULE_DIRS,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    tests_dir = _PACK_DIR / "rules" / "tests"
    self.assertTrue(tests_dir.is_dir(), f"Missing rules/tests dir: {tests_dir}")

    fixtures = {
        "pos_model": tests_dir / "positive_ai_model_loading.py",
        "neg_model": tests_dir / "negative_ai_model_loading.py",
        "pos_orch": tests_dir / "positive_ai_orchestration.py",
        "neg_orch": tests_dir / "negative_ai_orchestration.py",
        "pos_yml": tests_dir / "positive_ai_config.yml",
        "neg_yml": tests_dir / "negative_ai_config.yml",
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

    # Positive model loading fixture
    pos_model_scan = _scan_fixture(fixtures["pos_model"])
    self.assertEqual(pos_model_scan.status, "VIOLATIONS", pos_model_scan.errors)
    pos_model_rules = {
        f.rule_id.rsplit(".", 1)[-1] for f in pos_model_scan.findings
    }
    self.assertIn("nist-ssdf-ai-unsafe-model-deserialization", pos_model_rules)
    self.assertIn(
        "nist-ssdf-ai-unpinned-model-or-dataset-revision", pos_model_rules
    )
    self.assertIn("nist-ssdf-ai-trust-remote-code", pos_model_rules)

    # Positive AI orchestration fixture
    pos_orch_scan = _scan_fixture(fixtures["pos_orch"])
    self.assertEqual(pos_orch_scan.status, "VIOLATIONS", pos_orch_scan.errors)
    pos_orch_rules = {
        f.rule_id.rsplit(".", 1)[-1] for f in pos_orch_scan.findings
    }
    self.assertIn("nist-ssdf-ai-hardcoded-provider-api-key", pos_orch_rules)
    self.assertIn("nist-ssdf-ai-unvalidated-tool-execution-sink", pos_orch_rules)

    # Positive YAML config fixture
    pos_yml_scan = _scan_fixture(fixtures["pos_yml"])
    self.assertEqual(pos_yml_scan.status, "VIOLATIONS", pos_yml_scan.errors)
    pos_yml_rules = {
        f.rule_id.rsplit(".", 1)[-1] for f in pos_yml_scan.findings
    }
    self.assertIn("nist-ssdf-ai-hardcoded-provider-api-key", pos_yml_rules)

    # Negative clean fixtures must yield 0 findings
    for neg_key in ("neg_model", "neg_orch", "neg_yml"):
      neg_scan = _scan_fixture(fixtures[neg_key])
      self.assertEqual(
          neg_scan.status,
          "PASSED",
          f"{neg_key} unexpectedly failed: errors={neg_scan.errors}, findings={neg_scan.findings}",
      )
      self.assertEqual(len(neg_scan.findings), 0, neg_scan.findings)

  def test_semgrep_edge_cases_for_revisions_loaders_and_keys(self) -> None:
    """Edge cases for torch.load defaults, floating revisions, local_files_only, and Hub downloads."""
    import tempfile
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
    sha = "0123456789abcdef0123456789abcdef01234567"
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      bad_py = root / "bad_edges.py"
      bad_py.write_text(
          (
              "import torch\n"
              "from transformers import AutoModel\n"
              "from huggingface_hub import hf_hub_download, snapshot_download\n"
              "w1 = torch.load('ckpt.pt', map_location='cpu')\n"
              "m1 = AutoModel.from_pretrained('org/model', revision='main')\n"
              "m2 = AutoModel.from_pretrained('org/model', revision='deadbeef')\n"
              "f1 = hf_hub_download('org/model', 'model.safetensors')\n"
              "d1 = snapshot_download('org/model', revision='v2.1')\n"
          ),
          encoding="utf-8",
      )
      good_py = root / "good_edges.py"
      good_py.write_text(
          (
              "import torch\n"
              "from transformers import AutoModel\n"
              "from huggingface_hub import hf_hub_download, snapshot_download\n"
              "w1 = torch.load('ckpt.pt', weights_only=True, map_location='cpu')\n"
              f"m1 = AutoModel.from_pretrained('org/model', revision='{sha}', trust_remote_code=False)\n"
              "m2 = AutoModel.from_pretrained('/opt/models/local-ckpt', local_files_only=True)\n"
              f"f1 = hf_hub_download('org/model', 'model.safetensors', revision='{sha}')\n"
              f"d1 = snapshot_download('org/model', revision='{sha}')\n"
          ),
          encoding="utf-8",
      )

      bad_scan = run_semgrep_scan(
          targets=[str(bad_py)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(bad_scan.status, "VIOLATIONS", bad_scan.errors)
      self.assertEqual(len(bad_scan.findings), 5, bad_scan.findings)

      good_scan = run_semgrep_scan(
          targets=[str(good_py)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=rule_files,
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(good_scan.status, "PASSED", good_scan.findings)
      self.assertEqual(len(good_scan.findings), 0, good_scan.findings)


class TestNistSsdfAiGatesAndComplianceReceipts(unittest.TestCase):
  """Verifies deterministic AI provenance and optional eval/red-team gates and compliance receipts (GH-831)."""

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
        f"_ssdf_ai_gate_{gate_path.stem}", str(gate_path)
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

  def test_manifest_declares_both_ssdf_ai_gates(self) -> None:
    """pack.json declares ssdf-ai-model-provenance and ssdf-ai-eval-and-redteam-receipt."""
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    gate_ids = [g.id for g in manifest.gates]
    self.assertEqual(
        gate_ids,
        [
            "ssdf-ai-model-provenance",
            "ssdf-ai-eval-and-redteam-receipt",
        ],
    )

  def test_compliant_ai_repo_passes_and_records_compliance_receipt(self) -> None:
    """Compliant AI workspace passes strict mode and records pack version, manifestSha256, and gate outcomes."""
    import tempfile
    from lib.packs.compliance import evaluate_pack_compliance
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    sha = "0123456789abcdef0123456789abcdef01234567"
    digest = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp)
      self._write_json(
          ws / "ai-provenance.json",
          {
              "schemaVersion": "1.0",
              "models": [
                  {
                      "id": "org/demo-llm",
                      "source": "https://huggingface.co/org/demo-llm",
                      "revision": sha,
                      "format": "safetensors",
                  }
              ],
              "datasets": [
                  {
                      "id": "org/demo-corpus",
                      "source": "https://huggingface.co/datasets/org/demo-corpus",
                      "sha256": f"sha256:{digest}",
                      "license": "Apache-2.0",
                      "poisoningChecked": True,
                  }
              ],
          },
      )
      self._write_text(ws / "src" / "infer.py", "print('ok')\n")

      ev = evaluate_pack_compliance(
          ticket_files=("src/infer.py",),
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
      self.assertEqual(entry["id"], "nist-ssdf-ai")
      self.assertEqual(entry["version"], manifest.version)
      self.assertEqual(entry["manifestSha256"], manifest.manifest_sha256)
      gates_by_id = {g["id"]: g for g in entry["gates"]}
      self.assertEqual(
          gates_by_id["ssdf-ai-model-provenance"]["status"], "PASSED"
      )
      self.assertEqual(
          gates_by_id["ssdf-ai-eval-and-redteam-receipt"]["status"], "PASSED"
      )

  def test_provenance_gate_enforces_pinning_formats_containment_and_advisory(
      self,
  ) -> None:
    """ssdf-ai-model-provenance fails closed on missing required manifest, unpinned revisions, unsafe pickle, or path escape."""
    import tempfile
    from lib.packs.compliance import evaluate_pack_compliance

    provenance_mod = self._load_gate_module("check_ai_provenance.py")
    digest = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

    with tempfile.TemporaryDirectory() as tmp:
      base = Path(tmp)
      ws = base / "ws"
      ws.mkdir()
      outside = base / "outside.json"
      self._write_json(
          outside,
          {
              "schemaVersion": "1.0",
              "models": [
                  {
                      "id": "org/m",
                      "source": "https://example.org",
                      "sha256": digest,
                  }
              ],
          },
      )
      self._write_text(ws / "app.py", "x = 1\n")

      # 1. Missing required provenance manifest fails closed in strict mode
      self._write_json(
          ws / ".workflow" / "ssdf_ai_gates.json",
          {"requireProvenanceManifest": True},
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
      self.assertEqual(ev_missing.error_code, "PACK_GATE_FAILED")
      assert ev_missing.payload is not None
      prov_gate = {
          g["id"]: g for g in ev_missing.payload["activePacks"][0]["gates"]
      }["ssdf-ai-model-provenance"]
      self.assertEqual(prov_gate["status"], "FAILED")
      self.assertIn("NIST SP 800-218A", prov_gate["outputTail"])

      # Advisory mode surfaces diagnostic without blocking
      ev_adv = evaluate_pack_compliance(
          ticket_files=("app.py",),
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
              and d.get("gateId") == "ssdf-ai-model-provenance"
              for d in adv_diags
          ),
          adv_diags,
      )

      # 2. Unpinned model revision, unsafe pickle format, missing dataset license, poisoningChecked=False
      self._write_json(
          ws / "ai-provenance.json",
          {
              "schemaVersion": "1.0",
              "models": [
                  {
                      "id": "org/bad-model",
                      "source": "https://huggingface.co/org/bad-model",
                      "revision": "main",
                      "format": "pkl",
                  }
              ],
              "datasets": [
                  {
                      "id": "org/bad-ds",
                      "source": "https://huggingface.co/datasets/org/bad-ds",
                      "revision": "v1",
                      "poisoningChecked": False,
                  }
              ],
          },
      )
      errs_bad = provenance_mod.evaluate_ai_provenance(ws, env={})
      joined_bad = "\n".join(errs_bad)
      self.assertIn("org/bad-model", joined_bad)
      self.assertIn("safetensors", joined_bad)
      self.assertIn("org/bad-ds", joined_bad)
      self.assertIn("license", joined_bad.lower())
      self.assertIn("poisoning", joined_bad.lower())

      # 3. Safe pt checkpoint with explicit weightsOnly=True and sha256 passes, including via symlinked repo_root
      self._write_json(
          ws / "ai-provenance.json",
          {
              "schemaVersion": "1.0",
              "models": [
                  {
                      "id": "org/restricted-pt",
                      "source": "https://example.org/models/restricted.pt",
                      "sha256": digest,
                      "format": "pt",
                      "weightsOnly": True,
                  }
              ],
          },
      )
      link_ws = base / "link_ws"
      link_ws.symlink_to(ws)
      self.assertEqual(provenance_mod.evaluate_ai_provenance(link_ws, env={}), [])

      # 4. Path traversal and symlink escape fail closed
      self._write_json(
          ws / ".workflow" / "ssdf_ai_gates.json",
          {"requireProvenanceManifest": True, "provenanceManifestPath": "../outside.json"},
      )
      errs_trav = provenance_mod.evaluate_ai_provenance(ws, env={})
      self.assertTrue(
          any("outside repository root" in e.lower() for e in errs_trav),
          errs_trav,
      )

      (ws / "ai-provenance.json").unlink()
      (ws / "ai-provenance.json").symlink_to(outside)
      self._write_json(
          ws / ".workflow" / "ssdf_ai_gates.json",
          {"requireProvenanceManifest": True, "provenanceManifestPath": "ai-provenance.json"},
      )
      errs_sym = provenance_mod.evaluate_ai_provenance(ws, env={})
      self.assertTrue(
          any("outside repository root" in e.lower() for e in errs_sym),
          errs_sym,
      )
      (ws / "ai-provenance.json").unlink()

      # 5. Allowlisted MAKEFLOW_SSDF_AI_REQUIRE_PROVENANCE env var and invalid bool guard
      (ws / ".workflow" / "ssdf_ai_gates.json").unlink()
      ev_env = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=self._strict_pack_config(
              enforcement="strict",
              gate_env_allowlist=["MAKEFLOW_SSDF_AI_REQUIRE_PROVENANCE"],
          ),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          env={**os.environ, "MAKEFLOW_SSDF_AI_REQUIRE_PROVENANCE": "1"},
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_env.ok)
      errs_bad_bool = provenance_mod.evaluate_ai_provenance(
          ws, env={"MAKEFLOW_SSDF_AI_REQUIRE_PROVENANCE": "enabled"}
      )
      self.assertTrue(
          any("MAKEFLOW_SSDF_AI_REQUIRE_PROVENANCE" in e for e in errs_bad_bool),
          errs_bad_bool,
      )

  def test_optional_eval_and_redteam_receipt_gate_behavior(self) -> None:
    """ssdf-ai-eval-and-redteam-receipt validates benchmark thresholds, red-team risk findings, containment, and env vars."""
    import tempfile
    from lib.packs.compliance import evaluate_pack_compliance

    receipts_mod = self._load_gate_module("check_ai_eval_receipts.py")
    with tempfile.TemporaryDirectory() as tmp:
      base = Path(tmp)
      ws = base / "ws"
      ws.mkdir()
      outside = base / "outside_eval.json"
      self._write_json(
          outside,
          {
              "modelId": "org/demo",
              "evaluatedAt": "2026-12-29T00:00:00Z",
              "benchmarks": [{"name": "safety", "score": 0.95, "passed": True}],
          },
      )
      self._write_text(ws / "app.py", "x = 1\n")

      # 1. Enabled with missing eval and red-team files -> fails closed
      self._write_json(
          ws / ".workflow" / "ssdf_ai_gates.json",
          {"requireEvalReceipt": True, "requireRedTeamReceipt": True},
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
      tail_missing = {
          g["id"]: g for g in ev_missing.payload["activePacks"][0]["gates"]
      }["ssdf-ai-eval-and-redteam-receipt"]["outputTail"]
      self.assertIn("evaluation receipt", tail_missing.lower())
      self.assertIn("red-team receipt", tail_missing.lower())

      # 2. Valid eval + clean red-team receipts -> passes
      self._write_json(
          ws / "ai-eval-receipt.json",
          {
              "modelId": "org/demo",
              "evaluatedAt": "2026-12-29T00:00:00Z",
              "benchmarks": [
                  {
                      "name": "prompt-injection-refusal",
                      "score": 0.96,
                      "threshold": 0.90,
                      "passed": True,
                  }
              ],
          },
      )
      self._write_json(
          ws / "ai-redteam-receipt.json",
          {
              "modelId": "org/demo",
              "executedAt": "2026-12-29T01:00:00Z",
              "findings": [
                  {
                      "id": "RT-1",
                      "severity": "HIGH",
                      "status": "mitigated",
                  }
              ],
          },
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

      # 3. Benchmark below threshold and unmitigated CRITICAL red-team finding fail closed
      self._write_json(
          ws / "ai-eval-receipt.json",
          {
              "modelId": "org/demo",
              "evaluatedAt": "2026-12-29T00:00:00Z",
              "benchmarks": [
                  {
                      "name": "prompt-injection-refusal",
                      "score": 0.72,
                      "threshold": 0.90,
                      "passed": True,
                  }
              ],
          },
      )
      self._write_json(
          ws / "ai-redteam-receipt.json",
          {
              "modelId": "org/demo",
              "executedAt": "2026-12-29T01:00:00Z",
              "findings": [
                  {"id": "RT-2", "severity": "CRITICAL", "status": "open"}
              ],
          },
      )
      errs_fail = receipts_mod.evaluate_ai_eval_receipts(ws, env={})
      joined_fail = "\n".join(errs_fail)
      self.assertIn("prompt-injection-refusal", joined_fail)
      self.assertIn("CRITICAL", joined_fail)

      # 4. Path traversal, symlink escape, bool score, malformed JSON, and bad env bool fail closed
      self._write_json(
          ws / "ai-eval-receipt.json",
          {
              "modelId": "org/demo",
              "evaluatedAt": "2026-12-29T00:00:00Z",
              "benchmarks": [{"name": "b", "score": True, "passed": True}],
          },
      )
      errs_bool_score = receipts_mod.evaluate_ai_eval_receipts(
          ws, env={"MAKEFLOW_SSDF_AI_REQUIRE_REDTEAM": "0"}
      )
      self.assertTrue(
          any("score" in e.lower() for e in errs_bool_score), errs_bool_score
      )

      (ws / "ai-eval-receipt.json").unlink()
      (ws / "ai-eval-receipt.json").symlink_to(outside)
      errs_sym = receipts_mod.evaluate_ai_eval_receipts(
          ws,
          env={
              "MAKEFLOW_SSDF_AI_REQUIRE_EVAL": "1",
              "MAKEFLOW_SSDF_AI_EVAL_PATH": "ai-eval-receipt.json",
              "MAKEFLOW_SSDF_AI_REQUIRE_REDTEAM": "0",
          },
      )
      self.assertTrue(
          any("outside repository root" in e.lower() for e in errs_sym),
          errs_sym,
      )
      (ws / "ai-eval-receipt.json").unlink()

      self._write_text(ws / ".workflow" / "ssdf_ai_gates.json", "{bad-json")
      errs_bad_cfg = receipts_mod.evaluate_ai_eval_receipts(ws, env={})
      self.assertTrue(
          any("ssdf_ai_gates.json" in e for e in errs_bad_cfg), errs_bad_cfg
      )

      (ws / ".workflow" / "ssdf_ai_gates.json").unlink()
      errs_bad_env = receipts_mod.evaluate_ai_eval_receipts(
          ws, env={"MAKEFLOW_SSDF_AI_REQUIRE_EVAL": "maybe"}
      )
      self.assertTrue(
          any("MAKEFLOW_SSDF_AI_REQUIRE_EVAL" in e for e in errs_bad_env),
          errs_bad_env,
      )

      # 5. Allowlisted MAKEFLOW_SSDF_AI_REQUIRE_EVAL enables hook without config file
      ev_env = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=self._strict_pack_config(
              enforcement="strict",
              gate_env_allowlist=["MAKEFLOW_SSDF_AI_REQUIRE_EVAL"],
          ),
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          env={**os.environ, "MAKEFLOW_SSDF_AI_REQUIRE_EVAL": "1"},
          run_gates=True,
          use_host_pool=False,
      )
      self.assertFalse(ev_env.ok)


class TestNistSsdfAiStackingDiscoveryAndDocsSync(unittest.TestCase):
  """Verifies collision-free stacking with packs/nist-ssdf/, waivers, discovery, docs, and doc-refs ledger (GH-831)."""

  _CORE_SSDF_DIR = Path(_REPO_ROOT) / "packs" / "nist-ssdf"

  @staticmethod
  def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

  @staticmethod
  def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

  def test_stacks_cleanly_alongside_nist_ssdf_without_rule_gate_or_scar_collisions(
      self,
  ) -> None:
    """packs/nist-ssdf-ai/ stacks cleanly with packs/nist-ssdf/ with zero rule, gate, or scar ID collisions."""
    import tempfile
    from lib.guards.semgrep_rules import validate_pack_semgrep_rules
    from lib.packs.compliance import evaluate_pack_compliance
    from lib.packs.manifest import load_pack_manifest
    from lib.scars.builder import load_scar_json_files

    core_manifest = load_pack_manifest(self._CORE_SSDF_DIR)
    ai_manifest = load_pack_manifest(_PACK_DIR)
    self.assertNotEqual(core_manifest.id, ai_manifest.id)

    # 1. Zero gate ID collisions
    core_gates = {g.id for g in core_manifest.gates}
    ai_gates = {g.id for g in ai_manifest.gates}
    self.assertTrue(core_gates.isdisjoint(ai_gates), core_gates & ai_gates)

    # 2. Zero Semgrep rule ID collisions
    core_rules_res = validate_pack_semgrep_rules(
        str(self._CORE_SSDF_DIR / "rules"), allow_empty=False
    )
    ai_rules_res = validate_pack_semgrep_rules(
        str(_PACK_DIR / "rules"), allow_empty=False
    )
    if not core_rules_res.skipped and not ai_rules_res.skipped:
      core_rule_ids = {r.rule_id for r in core_rules_res.rules}
      ai_rule_ids = {r.rule_id for r in ai_rules_res.rules}
      self.assertTrue(
          core_rule_ids.isdisjoint(ai_rule_ids), core_rule_ids & ai_rule_ids
      )

    # 3. Zero scar ID collisions
    core_scars, core_errs = load_scar_json_files(
        str(self._CORE_SSDF_DIR / "scars"), pack_mode=True
    )
    ai_scars, ai_errs = load_scar_json_files(
        str(_PACK_DIR / "scars"), pack_mode=True
    )
    self.assertEqual(core_errs, [])
    self.assertEqual(ai_errs, [])
    core_scar_ids = {rec["id"] for _rel, rec in core_scars}
    ai_scar_ids = {rec["id"] for _rel, rec in ai_scars}
    self.assertTrue(
        core_scar_ids.isdisjoint(ai_scar_ids), core_scar_ids & ai_scar_ids
    )

    # 4. Stacked compliance receipt records both packs, digests, and all 4 gates PASSED
    sha = "0123456789abcdef0123456789abcdef01234567"
    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp)
      self._write_text(
          ws / "SECURITY.md", "# Security Policy\n\nReport issues privately.\n"
      )
      self._write_json(ws / "package.json", {"name": "ai-app", "version": "1.0.0"})
      self._write_json(
          ws / "package-lock.json",
          {"name": "ai-app", "lockfileVersion": 3, "packages": {}},
      )
      self._write_json(
          ws / "ai-provenance.json",
          {
              "schemaVersion": "1.0",
              "models": [
                  {
                      "id": "org/foundation-model",
                      "source": "https://huggingface.co/org/foundation-model",
                      "revision": sha,
                      "format": "safetensors",
                  }
              ],
          },
      )
      self._write_text(ws / "src" / "agent.py", "print('ok')\n")

      stacked_cfg = {
          "packs": {
              "enabled": [],
              "disabled": [],
              "paths": [str(self._CORE_SSDF_DIR), str(_PACK_DIR)],
              "enforcement": "strict",
          }
      }
      ev = evaluate_pack_compliance(
          ticket_files=("src/agent.py",),
          config=stacked_cfg,
          workspace_dir=str(ws),
          state_dir=str(ws / ".workflow" / "state"),
          run_gates=True,
          use_host_pool=False,
      )
      self.assertTrue(ev.ok, f"Stacked compliance failed: {ev.errors}")
      assert ev.payload is not None
      by_pack_id = {p["id"]: p for p in ev.payload["activePacks"]}
      self.assertEqual(set(by_pack_id.keys()), {"nist-ssdf", "nist-ssdf-ai"})
      self.assertEqual(
          by_pack_id["nist-ssdf"]["manifestSha256"],
          core_manifest.manifest_sha256,
      )
      self.assertEqual(
          by_pack_id["nist-ssdf-ai"]["manifestSha256"],
          ai_manifest.manifest_sha256,
      )
      for pack_entry in by_pack_id.values():
        for gate_entry in pack_entry["gates"]:
          self.assertEqual(gate_entry["status"], "PASSED", gate_entry)

  def test_waiver_policy_allows_waivable_gate_and_rejects_non_waivable_rule(
      self,
  ) -> None:
    """Valid human waiver waives provenance gate; nonWaivableRules reject waivers fail-closed."""
    import tempfile
    from lib.packs.compliance import evaluate_pack_compliance

    strict_cfg = {
        "packs": {
            "enabled": [],
            "disabled": [],
            "paths": [str(_PACK_DIR)],
            "enforcement": "strict",
        }
    }
    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp)
      state_dir = ws / ".workflow" / "state"
      self._write_text(ws / "app.py", "x = 1\n")
      self._write_json(
          ws / ".workflow" / "ssdf_ai_gates.json",
          {"requireProvenanceManifest": True},
      )

      # Valid waiver for ssdf-ai-model-provenance
      self._write_json(
          state_dir / "ticket_packs.json",
          {
              "waivers": [
                  {
                      "packId": "nist-ssdf-ai",
                      "ruleId": "ssdf-ai-model-provenance",
                      "rationale": "Initial prototype pending model card checksum harvest.",
                      "approver": "ai-security-lead",
                      "approvedAt": "2026-12-29",
                      "expiresAt": "2027-01-15",
                  }
              ]
          },
      )
      ev_waived = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=strict_cfg,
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
          gates_waived["ssdf-ai-model-provenance"]["status"], "WAIVED"
      )
      self.assertEqual(
          gates_waived["ssdf-ai-model-provenance"]["waivedBy"],
          "ai-security-lead",
      )

      # Non-waivable rule must fail closed
      self._write_json(
          state_dir / "ticket_packs.json",
          {
              "waivers": [
                  {
                      "packId": "nist-ssdf-ai",
                      "ruleId": "nist-ssdf-ai-unsafe-model-deserialization",
                      "rationale": "Attempted unsafe pickle bypass.",
                      "approver": "ai-security-lead",
                      "approvedAt": "2026-12-29",
                      "expiresAt": "2027-01-15",
                  }
              ]
          },
      )
      ev_rejected = evaluate_pack_compliance(
          ticket_files=("app.py",),
          config=strict_cfg,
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

  def test_bundled_discovery_and_full_cli_validation_pass(self) -> None:
    """packs/nist-ssdf-ai/ is discovered as bundled opt-in pack and passes every scar_pack.py validate check."""
    import io
    from lib.optional_tools import find_optional_tool
    from lib.packs.cli import ScarPackScript
    from lib.packs.discovery import discover_installed_packs

    bundled = discover_installed_packs(plugin_root=_REPO_ROOT)
    by_id = {dp.manifest.id: dp for dp in bundled}
    self.assertIn("nist-ssdf-ai", by_id)
    self.assertEqual(by_id["nist-ssdf-ai"].source, "bundled")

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

  def test_docs_and_doc_references_ledger_track_nist_ssdf_ai_pack(self) -> None:
    """docs/scar-packs.md, docs/index.md, and .workflow/doc_references.json track packs/nist-ssdf-ai/."""
    from lib.doc_refs import load_ledger

    scar_packs_doc = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    index_doc = (Path(_REPO_ROOT) / "docs" / "index.md").read_text(
        encoding="utf-8"
    )
    self.assertIn("packs/nist-ssdf-ai/", scar_packs_doc)
    self.assertIn("ssdf_ai_gates.json", scar_packs_doc)
    self.assertIn(_NIST_218A_URL, scar_packs_doc)
    self.assertIn("packs/nist-ssdf-ai/", index_doc)

    ledger = load_ledger(Path(_REPO_ROOT) / ".workflow" / "doc_references.json")
    self.assertIn(_NIST_218A_URL, ledger.links)
    self.assertIn("nist-ssdf-ai", ledger.links[_NIST_218A_URL].scope_keys)


class TestNistSsdfAiRound1RemediationRegressions(unittest.TestCase):
  """Regression tests for Round 1 BLOCKER-1..4 and NBO-1..4 (GH-831)."""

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
        f"_ssdf_ai_r1_{gate_path.stem}", str(gate_path)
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

  def test_blocker1_and_nbo1_revision_none_empty_newline_and_local_hub_downloads(
      self,
  ) -> None:
    """revision=None, revision='', and trailing-newline SHAs fire; local_files_only=True Hub downloads pass."""
    import tempfile

    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.optional_tools import find_optional_tool

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if not semgrep_bin:
      self.skipTest("semgrep CLI not installed in PATH or .venv")

    rule_file = str(
        _PACK_DIR
        / "rules"
        / "python"
        / "unpinned-model-or-dataset-revision.yaml"
    )
    sha = "0123456789abcdef0123456789abcdef01234567"
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      bad_py = root / "bad_revs.py"
      self._write_text(
          bad_py,
          (
              "from transformers import AutoModel\n"
              "from datasets import load_dataset\n"
              "from huggingface_hub import hf_hub_download, snapshot_download\n"
              "m1 = AutoModel.from_pretrained('org/model', revision=None)\n"
              "m2 = AutoModel.from_pretrained('org/model', revision='')\n"
              "d1 = load_dataset('org/ds', revision=None)\n"
              "f1 = hf_hub_download('org/model', 'model.safetensors', revision='')\n"
              f"s1 = snapshot_download('org/model', revision='{sha}\\n')\n"
          ),
      )
      good_py = root / "good_revs.py"
      self._write_text(
          good_py,
          (
              "from transformers import AutoModel\n"
              "from huggingface_hub import hf_hub_download, snapshot_download\n"
              f"m1 = AutoModel.from_pretrained('org/model', revision='{sha}')\n"
              "f1 = hf_hub_download('org/model', 'model.safetensors', local_files_only=True)\n"
              "s1 = snapshot_download('org/model', local_files_only=True)\n"
          ),
      )

      bad_scan = run_semgrep_scan(
          targets=[str(bad_py)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=[rule_file],
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(bad_scan.status, "VIOLATIONS", bad_scan.errors)
      self.assertEqual(len(bad_scan.findings), 5, bad_scan.findings)

      good_scan = run_semgrep_scan(
          targets=[str(good_py)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=[rule_file],
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(good_scan.status, "PASSED", good_scan.findings)
      self.assertEqual(len(good_scan.findings), 0, good_scan.findings)

  def test_blocker2_secret_manager_uris_uppercase_placeholders_and_branch5(
      self,
  ) -> None:
    """Secret-manager URIs and uppercase placeholders pass; non-prefixed literal provider keys fire."""
    import tempfile

    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.optional_tools import find_optional_tool

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if not semgrep_bin:
      self.skipTest("semgrep CLI not installed in PATH or .venv")

    rule_file = str(
        _PACK_DIR / "rules" / "generic" / "hardcoded-ai-provider-api-key.yaml"
    )
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      safe_py = root / "safe_refs.py"
      self._write_text(
          safe_py,
          (
              'OPENAI_API_KEY = "op://vault/openai/api-key"\n'
              'ANTHROPIC_API_KEY = "vault:secret/data/anthropic"\n'
              'GEMINI_API_KEY = "arn:aws:secretsmanager:us-east-1:123456789012:secret:gemini"\n'
              'HF_TOKEN = "ssm:/prod/ai/hf_token"\n'
              'OPENAI_API_KEY = "YOUR_OPENAI_API_KEY"\n'
              'ANTHROPIC_API_KEY = "PLACEHOLDER_ANTHROPIC_KEY"\n'
              'MISTRAL_API_KEY = "CHANGEME_MISTRAL_TOKEN"\n'
              'COHERE_API_KEY = "REDACTED_KEY_VALUE"\n'
          ),
      )
      bad_py = root / "bad_assign.py"
      self._write_text(
          bad_py,
          'MISTRAL_API_KEY = "liveMistralSecretToken99887766"\n',
      )
      bad_yml = root / "bad_assign.yml"
      self._write_text(
          bad_yml,
          'COHERE_API_KEY: "prodCohereApiSecretValue123456"\n',
      )

      safe_scan = run_semgrep_scan(
          targets=[str(safe_py)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=[rule_file],
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(safe_scan.status, "PASSED", safe_scan.findings)
      self.assertEqual(len(safe_scan.findings), 0, safe_scan.findings)

      for bad_target in (bad_py, bad_yml):
        bad_scan = run_semgrep_scan(
            targets=[str(bad_target)],
            repo_root=_REPO_ROOT,
            rules_dir="",
            extra_configs=[rule_file],
            semgrep_path=semgrep_bin,
            include_default_tiers=False,
            include_packs=False,
            use_host_pool=False,
        )
        self.assertEqual(bad_scan.status, "VIOLATIONS", bad_scan.errors)
        self.assertEqual(len(bad_scan.findings), 1, bad_scan.findings)

  def test_nbo3_pickle_unpickler_and_numpy_allow_pickle(self) -> None:
    """pickle.Unpickler and numpy/np.load(allow_pickle=True) fire; numpy.load default/False passes."""
    import tempfile

    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.optional_tools import find_optional_tool

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if not semgrep_bin:
      self.skipTest("semgrep CLI not installed in PATH or .venv")

    rule_file = str(
        _PACK_DIR / "rules" / "python" / "unsafe-model-deserialization.yaml"
    )
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      bad_py = root / "bad_deser.py"
      self._write_text(
          bad_py,
          (
              "import pickle\n"
              "import numpy\n"
              "import numpy as np\n"
              "obj = pickle.Unpickler(handle).load()\n"
              "arr1 = numpy.load('weights.npy', allow_pickle=True)\n"
              "arr2 = np.load('weights.npy', allow_pickle=True)\n"
          ),
      )
      good_py = root / "good_deser.py"
      self._write_text(
          good_py,
          (
              "import numpy\n"
              "import numpy as np\n"
              "arr1 = numpy.load('weights.npy', allow_pickle=False)\n"
              "arr2 = np.load('weights.npy')\n"
          ),
      )

      bad_scan = run_semgrep_scan(
          targets=[str(bad_py)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=[rule_file],
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(bad_scan.status, "VIOLATIONS", bad_scan.errors)
      self.assertEqual(len(bad_scan.findings), 3, bad_scan.findings)

      good_scan = run_semgrep_scan(
          targets=[str(good_py)],
          repo_root=_REPO_ROOT,
          rules_dir="",
          extra_configs=[rule_file],
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(good_scan.status, "PASSED", good_scan.findings)
      self.assertEqual(len(good_scan.findings), 0, good_scan.findings)

  def test_blocker3_provenance_pw3_omission_leading_dot_formats_and_types(
      self,
  ) -> None:
    """check_ai_provenance fails closed on omitted PW.3 keys, leading-dot/joblib formats, and non-string fields."""
    import tempfile

    prov = self._load_gate_module("check_ai_provenance.py")
    digest = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp)

      # 1. Dataset omitting poisoningChecked and integrityVerified fails closed (PW.3)
      self._write_json(
          ws / "ai-provenance.json",
          {
              "schemaVersion": "1.0",
              "datasets": [
                  {
                      "id": "org/unverified-ds",
                      "source": "https://huggingface.co/datasets/org/unverified-ds",
                      "sha256": digest,
                      "license": "Apache-2.0",
                  }
              ],
          },
      )
      errs_omit = prov.evaluate_ai_provenance(ws, env={})
      self.assertTrue(
          any("PW.3" in e and "poisoningChecked" in e for e in errs_omit),
          errs_omit,
      )

      # 2. Dataset with integrityVerified=True passes cleanly
      self._write_json(
          ws / "ai-provenance.json",
          {
              "schemaVersion": "1.0",
              "datasets": [
                  {
                      "id": "org/verified-ds",
                      "source": "https://huggingface.co/datasets/org/verified-ds",
                      "sha256": digest,
                      "license": "Apache-2.0",
                      "integrityVerified": True,
                  }
              ],
          },
      )
      self.assertEqual(prov.evaluate_ai_provenance(ws, env={}), [])

      # 3. Leading-dot formats (.pt, .pkl) and joblib/dill/cloudpickle without weightsOnly fail closed
      for bad_fmt in (".pt", ".pkl", "joblib", "dill", "cloudpickle"):
        self._write_json(
            ws / "ai-provenance.json",
            {
                "schemaVersion": "1.0",
                "models": [
                    {
                        "id": "org/m",
                        "source": "https://example.org/m",
                        "sha256": digest,
                        "format": bad_fmt,
                    }
                ],
            },
        )
        errs_fmt = prov.evaluate_ai_provenance(ws, env={})
        self.assertTrue(
            any("safetensors" in e for e in errs_fmt),
            f"Expected failure for format={bad_fmt!r}, got {errs_fmt}",
        )

      # 4. Leading-dot .pt with explicit weightsOnly=True passes; non-string format fails closed
      self._write_json(
          ws / "ai-provenance.json",
          {
              "schemaVersion": "1.0",
              "models": [
                  {
                      "id": "org/m",
                      "source": "https://example.org/m",
                      "sha256": digest,
                      "format": ".pt",
                      "weightsOnly": True,
                  }
              ],
          },
      )
      self.assertEqual(prov.evaluate_ai_provenance(ws, env={}), [])

      # 5. Non-string JSON primitives for id, source, format, license fail closed
      self._write_json(
          ws / "ai-provenance.json",
          {
              "schemaVersion": "1.0",
              "models": [
                  {
                      "id": 123,
                      "source": ["https://example.org"],
                      "sha256": digest,
                      "format": 99,
                  }
              ],
              "datasets": [
                  {
                      "id": "org/ds",
                      "source": "https://example.org/ds",
                      "sha256": digest,
                      "license": True,
                      "poisoningChecked": True,
                  }
              ],
          },
      )
      errs_types = prov.evaluate_ai_provenance(ws, env={})
      joined_types = "\n".join(errs_types)
      self.assertIn("'id'", joined_types)
      self.assertIn("'source'", joined_types)
      self.assertIn("'format'", joined_types)
      self.assertIn("'license'", joined_types)

  def test_blocker4_and_nbo4_redteam_schema_default_symlinks_nan_and_fail_on_high_risk(
      self,
  ) -> None:
    """Malformed red-team findings, default-candidate symlink escapes, NaN/Inf scores, bool thresholds, and failOnHighRisk=False."""
    import tempfile

    prov = self._load_gate_module("check_ai_provenance.py")
    receipts = self._load_gate_module("check_ai_eval_receipts.py")
    digest = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

    with tempfile.TemporaryDirectory() as tmp:
      base = Path(tmp)
      ws = base / "ws"
      ws.mkdir()
      outside = base / "outside.json"
      self._write_json(
          outside,
          {
              "schemaVersion": "1.0",
              "models": [
                  {"id": "org/m", "source": "https://example.org", "sha256": digest}
              ],
          },
      )

      # BLOCKER-4: Non-object red-team finding fails closed even when failOnHighRisk=False
      rt_path = ws / "ai-redteam-receipt.json"
      self._write_json(
          rt_path,
          {
              "modelId": "org/demo",
              "executedAt": "2026-12-29T00:00:00Z",
              "findings": ["unstructured high risk summary"],
          },
      )
      errs_non_obj = receipts.validate_redteam_receipt_file(
          rt_path, fail_on_high_risk=False
      )
      self.assertTrue(
          any("JSON object" in e for e in errs_non_obj), errs_non_obj
      )

      # BLOCKER-4: Finding missing severity or non-string severity fails closed even when failOnHighRisk=False
      self._write_json(
          rt_path,
          {
              "modelId": "org/demo",
              "executedAt": "2026-12-29T00:00:00Z",
              "findings": [{"id": "RT-1", "level": "CRITICAL"}],
          },
      )
      errs_missing_sev = receipts.validate_redteam_receipt_file(
          rt_path, fail_on_high_risk=False
      )
      self.assertTrue(
          any("severity" in e.lower() for e in errs_missing_sev),
          errs_missing_sev,
      )

      # NBO-4: Valid open HIGH finding passes strictly when failOnHighRisk=False
      self._write_json(
          rt_path,
          {
              "modelId": "org/demo",
              "executedAt": "2026-12-29T00:00:00Z",
              "findings": [{"id": "RT-1", "severity": "HIGH", "status": "open"}],
          },
      )
      self.assertEqual(
          receipts.validate_redteam_receipt_file(rt_path, fail_on_high_risk=False),
          [],
      )

      # NBO-4: NaN/Infinity score and boolean threshold fail closed
      eval_path = ws / "ai-eval-receipt.json"
      self._write_text(
          eval_path,
          '{"modelId": "org/demo", "evaluatedAt": "2026-12-29T00:00:00Z", "benchmarks": [{"name": "b1", "score": NaN, "threshold": true, "passed": true}]}\n',
      )
      errs_nan = receipts.validate_eval_receipt_file(eval_path)
      joined_nan = "\n".join(errs_nan)
      self.assertIn("score", joined_nan.lower())
      self.assertIn("threshold", joined_nan.lower())

      # NBO-4: Default-candidate symlink escapes (no explicit path configured) fail closed
      eval_path.unlink()
      (ws / "ai-provenance.json").symlink_to(outside)
      errs_def_prov = prov.evaluate_ai_provenance(ws, env={})
      self.assertTrue(
          any("outside repository root" in e.lower() for e in errs_def_prov),
          errs_def_prov,
      )
      (ws / "ai-provenance.json").unlink()

      (ws / "ai-eval-receipt.json").symlink_to(outside)
      errs_def_eval = receipts.evaluate_ai_eval_receipts(
          ws, env={"MAKEFLOW_SSDF_AI_REQUIRE_EVAL": "1"}
      )
      self.assertTrue(
          any("outside repository root" in e.lower() for e in errs_def_eval),
          errs_def_eval,
      )

  def test_nbo2_scar_packs_section8_simple_english_sentence_length(
      self,
  ) -> None:
    """Every prose sentence in the NIST SSDF GenAI section of docs/scar-packs.md stays at or under 25 words."""
    import re

    doc_text = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    marker = "Bundled NIST SSDF GenAI"
    idx = doc_text.find(marker)
    self.assertNotEqual(
        idx, -1, "Missing NIST SSDF GenAI heading in docs/scar-packs.md"
    )
    sec = doc_text[idx:]
    next_heading = re.search(r"\n##\s+", sec)
    if next_heading is not None:
      sec = sec[: next_heading.start()]

    in_fence = False
    for raw_line in sec.splitlines()[1:]:
      stripped = raw_line.strip()
      if stripped.startswith("```"):
        in_fence = not in_fence
        continue
      if in_fence or not stripped or stripped.startswith("#"):
        continue
      cleaned = re.sub(r"^\d+\.\s+\*\*[^*]+\*\*:\s*", "", stripped)
      cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
      for sentence in re.split(r"(?<=[.!?])\s+", cleaned):
        words = [w for w in sentence.split() if w]
        if words:
          self.assertLessEqual(
              len(words),
              25,
              f"Sentence exceeds 25 words ({len(words)}): {sentence}",
          )


if __name__ == "__main__":
  unittest.main()

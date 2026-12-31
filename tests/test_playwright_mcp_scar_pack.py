#!/usr/bin/env python3
"""Hermetic unit tests for the Playwright MCP Scar Pack (GH-627)."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

_PACK_DIR = Path(_REPO_ROOT) / "packs" / "playwright-mcp"
_EXPECTED_SCAR_IDS = tuple(
    f"SCAR-PACK-PLAYWRIGHT-{idx:04d}" for idx in range(1, 15)
)


class TestPlaywrightMcpScarPackCore(unittest.TestCase):
  """Verifies packs/playwright-mcp/ manifest, 14-scar parity, rubric, and mocked freshness (GH-627)."""

  def test_manifest_watchlist_rubric_and_fourteen_scar_parity(self) -> None:
    """packs/playwright-mcp/ passes manifest, 14-scar SQLite parity, license hygiene, and CLI validate."""
    from lib.packs.cli import ScarPackScript
    from lib.packs.manifest import load_pack_manifest
    from lib.packs.mounting import validate_pack_scars_parity
    from lib.scars.builder import validate_scar_json_record
    from lib.scars.query import query_scars

    self.assertTrue(_PACK_DIR.is_dir(), f"Missing {_PACK_DIR}")
    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.id, "playwright-mcp")
    self.assertEqual(manifest.kind, "application_mcp")
    self.assertEqual(manifest.license, "MIT")
    self.assertEqual(manifest.applications, ("playwright",))
    self.assertEqual(
        manifest.languages, ("typescript", "javascript", "python")
    )
    self.assertEqual(manifest.critic_rubric, "critic_rubric.md")
    self.assertIsNotNone(manifest.waiver_policy)
    self.assertIsNotNone(manifest.watchlist)
    assert manifest.watchlist is not None

    watched_repos = {item.repo: item for item in manifest.watchlist.upstream_repos}
    self.assertIn("microsoft/playwright-mcp", watched_repos)
    self.assertIn("microsoft/playwright", watched_repos)
    self.assertGreaterEqual(len(manifest.watchlist.upstream_docs), 3)
    self.assertIn("playwright", dict(manifest.watchlist.tested_versions))
    self.assertIn("playwright-mcp", dict(manifest.watchlist.tested_versions))
    self.assertEqual(manifest.watchlist.review_cadence_days, 90)
    self.assertTrue(
        any(probe.binary == "playwright" for probe in manifest.watchlist.smoke_probes)
    )

    rubric_path = _PACK_DIR / "critic_rubric.md"
    self.assertTrue(rubric_path.is_file())
    rubric_text = rubric_path.read_text(encoding="utf-8")
    for token in (
        "browser_snapshot",
        "networkidle",
        "frameLocator",
        "--isolated",
        "browser_console_messages",
    ):
      self.assertIn(token, rubric_text)

    scars_dir = _PACK_DIR / "scars"
    db_path = _PACK_DIR / "scars_registry.db"
    self.assertTrue(db_path.is_file())

    for scar_id in _EXPECTED_SCAR_IDS:
      scar_file = scars_dir / f"{scar_id}.json"
      self.assertTrue(scar_file.is_file(), f"Missing scar JSON: {scar_file}")
      rec = json.loads(scar_file.read_text(encoding="utf-8"))
      self.assertEqual(rec["id"], scar_id)
      self.assertEqual(rec["applications"], ["playwright"])
      self.assertIn(rec["license"], ("MIT", "Apache-2.0"))
      self.assertEqual(
          rec["languages"], ["typescript", "javascript", "python"]
      )
      errs = validate_scar_json_record(
          rec, file_path=str(scar_file), pack_mode=True
      )
      self.assertEqual(errs, [], f"{scar_id} validation errors: {errs}")

    parity = validate_pack_scars_parity(_PACK_DIR, pack_id=manifest.id)
    self.assertIsNotNone(parity)
    self.assertTrue(parity.in_sync, parity.to_dict())
    self.assertEqual(parity.json_count, 14)

    all_rows = query_scars(str(db_path), application="playwright")
    self.assertEqual(len(all_rows), 14)
    self.assertEqual(
        tuple(sorted(row["id"] for row in all_rows)), _EXPECTED_SCAR_IDS
    )

    out_val = io.StringIO()
    err_val = io.StringIO()
    rc_val = ScarPackScript().execute(
        ["validate", str(_PACK_DIR), "--workspace", _REPO_ROOT, "--json"],
        stdout=out_val,
        stderr=err_val,
    )
    self.assertEqual(
        rc_val,
        0,
        f"stdout={out_val.getvalue()}\nstderr={err_val.getvalue()}",
    )
    val_payload = json.loads(out_val.getvalue())
    self.assertTrue(val_payload["ok"])
    self.assertEqual(val_payload["errors"], [])

    forbidden_markers = (
        "cc-by-sa",
        "all rights reserved",
        "gnu general public license",
        "agpl",
    )
    for fpath in sorted(_PACK_DIR.rglob("*")):
      if not fpath.is_file() or fpath.suffix == ".db":
        continue
      lower_text = fpath.read_text(encoding="utf-8").lower()
      for marker in forbidden_markers:
        self.assertNotIn(marker, lower_text, f"Forbidden '{marker}' in {fpath}")

  def test_freshness_check_hermetic_mocked_http_and_missing_binary(self) -> None:
    """check_pack_freshness succeeds offline with mocked HTTP and reports SKIPPED_MISSING_BINARY."""
    from lib.packs.freshness import (
        HttpResponse,
        ProbeExecutionResult,
        check_pack_freshness,
    )
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    assert manifest.watchlist is not None
    expected_tags = {
        item.repo: item.last_reviewed_tag or "v1.0.0"
        for item in manifest.watchlist.upstream_repos
    }

    def _fake_http(
        method: str, url: str, _headers: object, _timeout: float
    ) -> HttpResponse:
      if "api.github.com/repos/" in url:
        for slug, tag in expected_tags.items():
          if slug in url:
            return HttpResponse(
                status_code=200,
                headers={"Content-Type": "application/json"},
                body=json.dumps({"tag_name": tag}).encode("utf-8"),
                final_url=url,
            )
      return HttpResponse(
          status_code=200,
          headers={"ETag": '"playwright-doc-v1"'},
          body=b"<html>Playwright docs</html>",
          final_url=url,
      )

    def _missing_playwright(
        _probe: object, _timeout: float
    ) -> ProbeExecutionResult:
      return ProbeExecutionResult(
          exit_code=None, stdout="", stderr="", missing_binary=True
      )

    report = check_pack_freshness(
        _PACK_DIR,
        today_iso=manifest.watchlist.last_verified_at,
        http_client=_fake_http,
        probe_runner=_missing_playwright,
    )
    self.assertTrue(report.has_watchlist)
    self.assertEqual(len(report.repos), 2)
    self.assertTrue(all(r.status == "UP_TO_DATE" for r in report.repos))
    self.assertGreaterEqual(len(report.docs), 3)
    self.assertEqual(report.probes[0].status, "SKIPPED_MISSING_BINARY")

  def test_semgrep_rules_and_positive_negative_fixtures(self) -> None:
    """Offline Semgrep rules catch waitForTimeout/networkidle traps in TS/JS and Python with zero false positives."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.optional_tools import find_optional_tool
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.rules_dir, "rules")

    for scar_id in ("SCAR-PACK-PLAYWRIGHT-0004", "SCAR-PACK-PLAYWRIGHT-0005"):
      rec = json.loads(
          (_PACK_DIR / "scars" / f"{scar_id}.json").read_text(encoding="utf-8")
      )
      self.assertEqual(rec["lifecycle"], "hybrid")
      self.assertIsNotNone(rec["enforced_by"])
      self.assertTrue(rec["enforced_by"].startswith("semgrep:rules/"))
      rel_rule = rec["enforced_by"].removeprefix("semgrep:")
      self.assertTrue((_PACK_DIR / rel_rule).is_file(), f"Missing {rel_rule}")

    fixtures_dir = _PACK_DIR / "rules" / "fixtures"
    pos_ts = fixtures_dir / "positive_playwright_traps.ts"
    neg_ts = fixtures_dir / "negative_playwright_clean.ts"
    pos_js = fixtures_dir / "positive_playwright_traps.js"
    neg_js = fixtures_dir / "negative_playwright_clean.js"
    pos_py = fixtures_dir / "positive_playwright_traps.py"
    neg_py = fixtures_dir / "negative_playwright_clean.py"
    for fpath in (pos_ts, neg_ts, pos_js, neg_js, pos_py, neg_py):
      self.assertTrue(fpath.is_file(), f"Missing fixture: {fpath}")

    def _lines_by_rule_suffix(findings, suffixes: tuple[str, ...]) -> dict[str, list[int]]:
      grouped: dict[str, list[int]] = {suffix: [] for suffix in suffixes}
      for finding in findings:
        for suffix in suffixes:
          if finding.rule_id.endswith(suffix):
            grouped[suffix].append(finding.line)
      return {k: sorted(v) for k, v in grouped.items()}

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if semgrep_bin:
      ts_pos_scan = run_semgrep_scan(
          targets=[str(pos_ts)],
          repo_root=_REPO_ROOT,
          rules_dir=str(_PACK_DIR / "rules"),
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(ts_pos_scan.status, "VIOLATIONS", ts_pos_scan.errors)
      self.assertEqual(len(ts_pos_scan.findings), 4, ts_pos_scan.findings)
      ts_lines = _lines_by_rule_suffix(
          ts_pos_scan.findings,
          ("playwright-no-networkidle-wait", "playwright-no-wait-for-timeout"),
      )
      self.assertEqual(ts_lines["playwright-no-networkidle-wait"], [4, 5, 6])
      self.assertEqual(ts_lines["playwright-no-wait-for-timeout"], [7])

      ts_neg_scan = run_semgrep_scan(
          targets=[str(neg_ts)],
          repo_root=_REPO_ROOT,
          rules_dir=str(_PACK_DIR / "rules"),
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(ts_neg_scan.status, "PASSED", ts_neg_scan.errors)
      self.assertEqual(len(ts_neg_scan.findings), 0)

      js_pos_scan = run_semgrep_scan(
          targets=[str(pos_js)],
          repo_root=_REPO_ROOT,
          rules_dir=str(_PACK_DIR / "rules"),
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(js_pos_scan.status, "VIOLATIONS", js_pos_scan.errors)
      self.assertEqual(len(js_pos_scan.findings), 3, js_pos_scan.findings)
      js_lines = _lines_by_rule_suffix(
          js_pos_scan.findings,
          ("playwright-no-networkidle-wait", "playwright-no-wait-for-timeout"),
      )
      self.assertEqual(js_lines["playwright-no-networkidle-wait"], [4, 5])
      self.assertEqual(js_lines["playwright-no-wait-for-timeout"], [6])

      js_neg_scan = run_semgrep_scan(
          targets=[str(neg_js)],
          repo_root=_REPO_ROOT,
          rules_dir=str(_PACK_DIR / "rules"),
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(js_neg_scan.status, "PASSED", js_neg_scan.errors)
      self.assertEqual(len(js_neg_scan.findings), 0)

      py_pos_scan = run_semgrep_scan(
          targets=[str(pos_py)],
          repo_root=_REPO_ROOT,
          rules_dir=str(_PACK_DIR / "rules"),
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(py_pos_scan.status, "VIOLATIONS", py_pos_scan.errors)
      self.assertEqual(len(py_pos_scan.findings), 4, py_pos_scan.findings)
      py_lines = _lines_by_rule_suffix(
          py_pos_scan.findings,
          (
              "playwright-python-no-networkidle-wait",
              "playwright-python-no-wait-for-timeout",
          ),
      )
      self.assertEqual(
          py_lines["playwright-python-no-networkidle-wait"], [6, 7, 8]
      )
      self.assertEqual(py_lines["playwright-python-no-wait-for-timeout"], [9])

      py_neg_scan = run_semgrep_scan(
          targets=[str(neg_py)],
          repo_root=_REPO_ROOT,
          rules_dir=str(_PACK_DIR / "rules"),
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(py_neg_scan.status, "PASSED", py_neg_scan.errors)
      self.assertEqual(len(py_neg_scan.findings), 0)

  def test_standalone_mcp_query_recall_and_polyglot_isolation(self) -> None:
    """workflow_query_scars(application='playwright') recalls all five scar families while unrelated Rust diffs skip it."""
    from lib.packs.discovery import discover_installed_packs
    from lib.packs.mounting import (
        resolve_active_pack_critic_rubrics,
        resolve_active_pack_scar_databases,
        resolve_active_pack_semgrep_rules,
    )
    from mcp import server as mcp_server

    bundled = discover_installed_packs(plugin_root=_REPO_ROOT)
    by_id = {dp.manifest.id: dp for dp in bundled}
    self.assertIn("playwright-mcp", by_id)
    self.assertEqual(by_id["playwright-mcp"].source, "bundled")

    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp) / "workspace"
      cfg = {"packs": {"enabled": ["playwright-mcp"]}}
      cfg_path = ws / ".workflow" / "config.json"
      cfg_path.parent.mkdir(parents=True, exist_ok=True)
      cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

      family_probes = (
          ("accessibility snapshot", "SCAR-PACK-PLAYWRIGHT-0001"),
          ("networkidle timeout", "SCAR-PACK-PLAYWRIGHT-0005"),
          ("framelocator iframe", "SCAR-PACK-PLAYWRIGHT-0007"),
          ("isolated ephemeral context", "SCAR-PACK-PLAYWRIGHT-0010"),
          ("console messages screenshot", "SCAR-PACK-PLAYWRIGHT-0013"),
      )
      from unittest import mock

      expected_db = str((_PACK_DIR / "scars_registry.db").resolve())
      with mock.patch.dict(os.environ, {"HOME": str(tmp)}, clear=False):
        for req_id, (query_text, expected_scar_id) in enumerate(
            family_probes, start=201
        ):
          resp = mcp_server.handle_tools_call(
              req_id,
              "workflow_query_scars",
              {
                  "workspaceDir": str(ws),
                  "application": "playwright",
                  "query": query_text,
                  "includeMetadata": True,
                  "refreshLoaded": True,
              },
          )
          payload = json.loads(resp["result"]["content"][0]["text"])
          self.assertEqual(payload["status"], "OK", payload)
          returned_ids = [item["id"] for item in payload["scars"]]
          self.assertIn(expected_scar_id, returned_ids, f"Query '{query_text}' missed {expected_scar_id}")
          searched = [os.path.realpath(p) for p in payload["searchedDatabases"]]
          self.assertEqual(searched[0], expected_db)

      # Unrelated Rust ticket diff skips playwright-mcp cleanly across DBs, Semgrep rules, and rubrics
      rust_dbs = resolve_active_pack_scar_databases(
          ticket_files=("src/main.rs",),
          config=cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertEqual(rust_dbs, ())
      rust_rules, rust_skipped = resolve_active_pack_semgrep_rules(
          ticket_files=("src/main.rs",),
          config=cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertEqual(rust_rules, ())
      self.assertEqual(rust_skipped, ("playwright-mcp",))
      rust_rubrics = resolve_active_pack_critic_rubrics(
          ticket_files=("src/main.rs",),
          config=cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertEqual(rust_rubrics, ())

      # Active TypeScript, JavaScript, and Python ticket files mount matching rules and critic_rubric.md
      expected_rubric = str((_PACK_DIR / "critic_rubric.md").resolve())
      for rel_file, expected_lang, expected_rule_subdir in (
          ("e2e/home.spec.ts", "typescript", "javascript"),
          ("e2e/home.spec.js", "javascript", "javascript"),
          ("tests/test_ui.py", "python", "python"),
      ):
        fpath = ws / rel_file
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text("// stub\n", encoding="utf-8")

        mounted_rules, rule_warnings = resolve_active_pack_semgrep_rules(
            ticket_files=(rel_file,),
            config=cfg,
            workspace_dir=str(ws),
            plugin_root=_REPO_ROOT,
        )
        self.assertEqual(rule_warnings, ())
        self.assertEqual(len(mounted_rules), 1)
        self.assertEqual(mounted_rules[0].pack_id, "playwright-mcp")
        self.assertEqual(mounted_rules[0].matched_languages, (expected_lang,))
        self.assertTrue(
            any(
                f"/{expected_rule_subdir}/" in p.replace(os.sep, "/")
                for p in mounted_rules[0].rule_paths
            ),
            mounted_rules[0].rule_paths,
        )

        rubrics = resolve_active_pack_critic_rubrics(
            ticket_files=(rel_file,),
            config=cfg,
            workspace_dir=str(ws),
            plugin_root=_REPO_ROOT,
        )
        self.assertEqual([os.path.realpath(p) for p in rubrics], [expected_rubric])

  def test_detect_stack_recommends_playwright_mcp_for_playwright_repo(
      self,
  ) -> None:
    """Target 15 stack detection detects application 'playwright' and suggests 'playwright-mcp'."""
    from lib.repo_tree import RepoTreeCollector
    from lib.stack_detect import detect_stack

    with tempfile.TemporaryDirectory() as tmp:
      repo = Path(tmp) / "web-app"
      (repo / "tests").mkdir(parents=True, exist_ok=True)
      (repo / "playwright.config.ts").write_text(
          "export default {};\n", encoding="utf-8"
      )
      (repo / "tests" / "home.spec.ts").write_text(
          "// spec\n", encoding="utf-8"
      )
      files = ("playwright.config.ts", "tests/home.spec.ts")
      payload = "\x00".join(files) + "\x00"

      def _fake_runner(cmd: list[str], _cwd: str) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=payload, stderr=""
        )

      collector = RepoTreeCollector(str(repo), runner=_fake_runner)
      result = detect_stack(
          str(repo), collector=collector, plugin_root=_REPO_ROOT
      )
      self.assertIn("playwright", result.applications)
      suggested_ids = [item.id for item in result.suggested_packs]
      self.assertIn("playwright-mcp", suggested_ids)

  def test_docs_document_playwright_mcp_pack(self) -> None:
    """docs/scar-packs.md and docs/index.md document packs/playwright-mcp/ activation and validation."""
    scar_packs_doc = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    index_doc = (Path(_REPO_ROOT) / "docs" / "index.md").read_text(
        encoding="utf-8"
    )
    self.assertIn("packs/playwright-mcp/", scar_packs_doc)
    self.assertIn("enable playwright-mcp", scar_packs_doc)
    self.assertIn("build packs/playwright-mcp", scar_packs_doc)
    self.assertIn("validate packs/playwright-mcp", scar_packs_doc)
    self.assertIn("--scope global", scar_packs_doc.split("### Playwright MCP Pack", 1)[1])
    self.assertIn("packs/playwright-mcp/", index_doc)


if __name__ == "__main__":
  unittest.main()

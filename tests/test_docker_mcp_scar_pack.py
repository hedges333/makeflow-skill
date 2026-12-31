#!/usr/bin/env python3
"""Hermetic unit tests for the Docker MCP Scar Pack (GH-631)."""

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

_PACK_DIR = Path(_REPO_ROOT) / "packs" / "docker-mcp"
_EXPECTED_SCAR_IDS = tuple(
    f"SCAR-PACK-DOCKER-{idx:04d}" for idx in range(1, 15)
)


class TestDockerMcpScarPackCore(unittest.TestCase):
  """Verifies packs/docker-mcp/ manifest, 14-scar parity, rubric, and mocked freshness (GH-631)."""

  def test_manifest_watchlist_rubric_and_fourteen_scar_parity(self) -> None:
    """packs/docker-mcp/ passes manifest, 14-scar SQLite parity, license hygiene, and CLI validate."""
    from lib.packs.cli import ScarPackScript
    from lib.packs.manifest import load_pack_manifest
    from lib.packs.mounting import validate_pack_scars_parity
    from lib.scars.builder import validate_scar_json_record
    from lib.scars.query import query_scars

    self.assertTrue(_PACK_DIR.is_dir(), f"Missing {_PACK_DIR}")
    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.id, "docker-mcp")
    self.assertEqual(manifest.kind, "application_mcp")
    self.assertEqual(manifest.license, "MIT")
    self.assertEqual(manifest.applications, ("docker",))
    self.assertEqual(manifest.languages, ("dockerfile", "yaml"))
    self.assertEqual(manifest.critic_rubric, "critic_rubric.md")
    self.assertIsNotNone(manifest.waiver_policy)
    self.assertIsNotNone(manifest.watchlist)
    assert manifest.watchlist is not None

    watched_repos = {
        item.repo: item for item in manifest.watchlist.upstream_repos
    }
    self.assertIn("docker/mcp-gateway", watched_repos)
    self.assertIn("docker/compose", watched_repos)
    self.assertIn("moby/buildkit", watched_repos)
    self.assertGreaterEqual(len(manifest.watchlist.upstream_docs), 4)
    tested_versions = dict(manifest.watchlist.tested_versions)
    self.assertIn("docker-engine", tested_versions)
    self.assertIn("buildkit", tested_versions)
    self.assertIn("compose", tested_versions)
    self.assertIn("mcp-gateway", tested_versions)
    self.assertEqual(manifest.watchlist.review_cadence_days, 90)
    self.assertTrue(
        any(probe.binary == "docker" for probe in manifest.watchlist.smoke_probes)
    )

    rubric_path = _PACK_DIR / "critic_rubric.md"
    self.assertTrue(rubric_path.is_file())
    rubric_text = rubric_path.read_text(encoding="utf-8")
    for token in (
        "/var/run/docker.sock",
        "--privileged",
        "--mount=type=secret",
        "--since",
        "127.0.0.1",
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
      self.assertEqual(rec["applications"], ["docker"])
      self.assertIn(rec["license"], ("MIT", "Apache-2.0"))
      self.assertEqual(rec["languages"], ["universal"])
      errs = validate_scar_json_record(
          rec, file_path=str(scar_file), pack_mode=True
      )
      self.assertEqual(errs, [], f"{scar_id} validation errors: {errs}")

    parity = validate_pack_scars_parity(_PACK_DIR, pack_id=manifest.id)
    self.assertIsNotNone(parity)
    self.assertTrue(parity.in_sync, parity.to_dict())
    self.assertEqual(parity.json_count, 14)

    all_rows = query_scars(str(db_path), application="docker")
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
            if slug == "docker/mcp-gateway" and url.endswith("/releases/latest"):
              return HttpResponse(
                  status_code=404,
                  headers={"Content-Type": "application/json"},
                  body=b'{"message": "Not Found"}',
                  final_url=url,
              )
            if "/tags" in url:
              return HttpResponse(
                  status_code=200,
                  headers={"Content-Type": "application/json"},
                  body=json.dumps([{"name": tag}]).encode("utf-8"),
                  final_url=url,
              )
            return HttpResponse(
                status_code=200,
                headers={"Content-Type": "application/json"},
                body=json.dumps({"tag_name": tag}).encode("utf-8"),
                final_url=url,
            )
      return HttpResponse(
          status_code=200,
          headers={"ETag": '"docker-doc-v1"'},
          body=b"<html>Docker docs</html>",
          final_url=url,
      )

    def _missing_docker(
        _probe: object, _timeout: float
    ) -> ProbeExecutionResult:
      return ProbeExecutionResult(
          exit_code=None, stdout="", stderr="", missing_binary=True
      )

    report = check_pack_freshness(
        _PACK_DIR,
        today_iso=manifest.watchlist.last_verified_at,
        http_client=_fake_http,
        probe_runner=_missing_docker,
    )
    self.assertTrue(report.has_watchlist)
    self.assertEqual(report.errors, ())
    self.assertEqual(len(report.repos), 3)
    self.assertTrue(all(r.status == "UP_TO_DATE" for r in report.repos))
    self.assertGreaterEqual(len(report.docs), 4)
    self.assertTrue(all(doc.status != "ERROR" for doc in report.docs))
    self.assertEqual(report.probes[0].status, "SKIPPED_MISSING_BINARY")

  def test_semgrep_rules_and_positive_negative_fixtures(self) -> None:
    """Offline Semgrep rules catch Dockerfile and Compose traps with zero false positives."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.guards.semgrep_rules import (
        PACK_NON_RULE_DIRS,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool
    from lib.packs.manifest import load_pack_manifest

    manifest = load_pack_manifest(_PACK_DIR)
    self.assertEqual(manifest.rules_dir, "rules")

    for scar_id in (
        "SCAR-PACK-DOCKER-0001",
        "SCAR-PACK-DOCKER-0002",
        "SCAR-PACK-DOCKER-0006",
        "SCAR-PACK-DOCKER-0008",
        "SCAR-PACK-DOCKER-0012",
    ):
      rec = json.loads(
          (_PACK_DIR / "scars" / f"{scar_id}.json").read_text(encoding="utf-8")
      )
      self.assertEqual(rec["lifecycle"], "hybrid")
      self.assertIsNotNone(rec["enforced_by"])
      self.assertTrue(rec["enforced_by"].startswith("semgrep:rules/"))
      rel_rule = rec["enforced_by"].removeprefix("semgrep:")
      self.assertTrue((_PACK_DIR / rel_rule).is_file(), f"Missing {rel_rule}")

    fixtures_dir = _PACK_DIR / "rules" / "fixtures"
    pos_df = fixtures_dir / "positive_docker_traps.dockerfile"
    neg_df = fixtures_dir / "negative_docker_clean.dockerfile"
    pos_yaml = fixtures_dir / "positive_compose_traps.yaml"
    neg_yaml = fixtures_dir / "negative_compose_clean.yaml"
    for fpath in (pos_df, neg_df, pos_yaml, neg_yaml):
      self.assertTrue(fpath.is_file(), f"Missing fixture: {fpath}")

    def _lines_by_rule_suffix(
        findings, suffixes: tuple[str, ...]
    ) -> dict[str, list[int]]:
      grouped: dict[str, list[int]] = {suffix: [] for suffix in suffixes}
      for finding in findings:
        for suffix in suffixes:
          if finding.rule_id.endswith(suffix):
            grouped[suffix].append(finding.line)
      return {k: sorted(v) for k, v in grouped.items()}

    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if semgrep_bin:
      rule_files = discover_semgrep_rule_files(
          str(_PACK_DIR / "rules"), exclude_dirs=PACK_NON_RULE_DIRS
      )
      self.assertEqual(len(rule_files), 5, rule_files)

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

      df_pos_scan = _scan_fixture(pos_df)
      self.assertEqual(df_pos_scan.status, "VIOLATIONS", df_pos_scan.errors)
      self.assertEqual(len(df_pos_scan.findings), 6, df_pos_scan.findings)
      df_lines = _lines_by_rule_suffix(
          df_pos_scan.findings,
          (
              "docker-no-floating-base-image-tag",
              "docker-no-secrets-in-env-arg",
          ),
      )
      self.assertEqual(df_lines["docker-no-floating-base-image-tag"], [3, 5, 6])
      self.assertEqual(df_lines["docker-no-secrets-in-env-arg"], [8, 10, 11])

      df_neg_scan = _scan_fixture(neg_df)
      self.assertEqual(df_neg_scan.status, "PASSED", df_neg_scan.errors)
      self.assertEqual(len(df_neg_scan.findings), 0)

      yaml_pos_scan = _scan_fixture(pos_yaml)
      self.assertEqual(yaml_pos_scan.status, "VIOLATIONS", yaml_pos_scan.errors)
      self.assertEqual(len(yaml_pos_scan.findings), 5, yaml_pos_scan.findings)
      yaml_lines = _lines_by_rule_suffix(
          yaml_pos_scan.findings,
          (
              "docker-no-privileged-container",
              "docker-no-docker-socket-mount",
              "docker-no-wildcard-port-bind",
          ),
      )
      self.assertEqual(yaml_lines["docker-no-privileged-container"], [5])
      self.assertEqual(yaml_lines["docker-no-docker-socket-mount"], [8, 17])
      self.assertEqual(yaml_lines["docker-no-wildcard-port-bind"], [11, 12])

      yaml_neg_scan = _scan_fixture(neg_yaml)
      self.assertEqual(yaml_neg_scan.status, "PASSED", yaml_neg_scan.errors)
      self.assertEqual(len(yaml_neg_scan.findings), 0)

  def test_standalone_mcp_query_recall_and_polyglot_isolation(self) -> None:
    """workflow_query_scars(application='docker') recalls all five families while unrelated Rust diffs skip it."""
    from lib.packs.discovery import discover_installed_packs
    from lib.packs.mounting import (
        resolve_active_pack_critic_rubrics,
        resolve_active_pack_scar_databases,
        resolve_active_pack_semgrep_rules,
    )
    from mcp import server as mcp_server

    bundled = discover_installed_packs(plugin_root=_REPO_ROOT)
    by_id = {dp.manifest.id: dp for dp in bundled}
    self.assertIn("docker-mcp", by_id)
    self.assertEqual(by_id["docker-mcp"].source, "bundled")

    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp) / "workspace"
      cfg = {"packs": {"enabled": ["docker-mcp"]}}
      cfg_path = ws / ".workflow" / "config.json"
      cfg_path.parent.mkdir(parents=True, exist_ok=True)
      cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

      family_probes = (
          ("docker sock mount", "SCAR-PACK-DOCKER-0001"),
          ("system prune volumes", "SCAR-PACK-DOCKER-0004"),
          ("buildkit mount secret", "SCAR-PACK-DOCKER-0008"),
          ("docker logs since", "SCAR-PACK-DOCKER-0010"),
          ("compose ports 127.0.0.1", "SCAR-PACK-DOCKER-0012"),
      )
      from unittest import mock

      expected_db = str((_PACK_DIR / "scars_registry.db").resolve())
      with mock.patch.dict(os.environ, {"HOME": str(tmp)}, clear=False):
        for req_id, (query_text, expected_scar_id) in enumerate(
            family_probes, start=301
        ):
          resp = mcp_server.handle_tools_call(
              req_id,
              "workflow_query_scars",
              {
                  "workspaceDir": str(ws),
                  "application": "docker",
                  "query": query_text,
                  "includeMetadata": True,
                  "refreshLoaded": True,
              },
          )
          payload = json.loads(resp["result"]["content"][0]["text"])
          self.assertEqual(payload["status"], "OK", payload)
          returned_ids = [item["id"] for item in payload["scars"]]
          self.assertIn(
              expected_scar_id,
              returned_ids,
              f"Query '{query_text}' missed {expected_scar_id}",
          )
          searched = [os.path.realpath(p) for p in payload["searchedDatabases"]]
          self.assertEqual(searched[0], expected_db)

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
      self.assertEqual(rust_skipped, ("docker-mcp",))
      rust_rubrics = resolve_active_pack_critic_rubrics(
          ticket_files=("src/main.rs",),
          config=cfg,
          workspace_dir=str(ws),
          plugin_root=_REPO_ROOT,
      )
      self.assertEqual(rust_rubrics, ())

      expected_rubric = str((_PACK_DIR / "critic_rubric.md").resolve())
      for rel_file, expected_lang, expected_rule_subdir in (
          ("Dockerfile", "dockerfile", "dockerfile"),
          ("compose.yaml", "yaml", "yaml"),
      ):
        fpath = ws / rel_file
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text("# stub\n", encoding="utf-8")

        mounted_rules, rule_warnings = resolve_active_pack_semgrep_rules(
            ticket_files=(rel_file,),
            config=cfg,
            workspace_dir=str(ws),
            plugin_root=_REPO_ROOT,
        )
        self.assertEqual(rule_warnings, ())
        self.assertEqual(len(mounted_rules), 1)
        self.assertEqual(mounted_rules[0].pack_id, "docker-mcp")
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
        self.assertEqual(
            [os.path.realpath(p) for p in rubrics], [expected_rubric]
        )

  def test_detect_stack_recommends_docker_mcp_for_docker_repo(self) -> None:
    """Target 15 stack detection detects Docker files and MCP config and suggests 'docker-mcp'."""
    from lib.mcp_config_detect import McpConfigDetector
    from lib.repo_tree import RepoTreeCollector
    from lib.stack_detect import detect_stack

    with tempfile.TemporaryDirectory() as tmp:
      repo = Path(tmp) / "container-app"
      repo.mkdir(parents=True, exist_ok=True)
      (repo / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
      (repo / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
      (repo / ".mcp.json").write_text(
          json.dumps({
              "mcpServers": {
                  "docker": {
                      "command": "docker",
                      "args": ["mcp", "gateway", "run"],
                  }
              }
          })
          + "\n",
          encoding="utf-8",
      )
      files = ("Dockerfile", "compose.yaml", ".mcp.json")
      payload = "\x00".join(files) + "\x00"

      def _fake_runner(
          cmd: list[str], _cwd: str
      ) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=payload, stderr=""
        )

      mcp_scan = McpConfigDetector(str(repo)).detect(tree_files=files)
      self.assertIn("docker", mcp_scan.applications)

      collector = RepoTreeCollector(str(repo), runner=_fake_runner)
      result = detect_stack(
          str(repo), collector=collector, plugin_root=_REPO_ROOT
      )
      self.assertIn("docker", result.applications)
      by_id = {item.id: item for item in result.suggested_packs}
      self.assertIn("docker-mcp", by_id)
      self.assertEqual(by_id["docker-mcp"].matched_applications, ("docker",))

  def test_docs_and_doc_references_track_docker_mcp_pack(self) -> None:
    """docs/scar-packs.md, docs/index.md, and .workflow/doc_references.json track packs/docker-mcp/."""
    from lib.doc_refs import load_ledger

    scar_packs_doc = (Path(_REPO_ROOT) / "docs" / "scar-packs.md").read_text(
        encoding="utf-8"
    )
    index_doc = (Path(_REPO_ROOT) / "docs" / "index.md").read_text(
        encoding="utf-8"
    )
    self.assertIn("packs/docker-mcp/", scar_packs_doc)
    self.assertIn("enable docker-mcp", scar_packs_doc)
    self.assertIn("build packs/docker-mcp", scar_packs_doc)
    self.assertIn("validate packs/docker-mcp", scar_packs_doc)
    self.assertIn(
        "--scope global",
        scar_packs_doc.split("### Docker MCP Pack", 1)[1],
    )
    self.assertIn("packs/docker-mcp/", index_doc)

    ledger = load_ledger(Path(_REPO_ROOT) / ".workflow" / "doc_references.json")
    self.assertIn(
        "https://github.com/docker/mcp-gateway/blob/main/README.md",
        ledger.links,
    )
    self.assertIn(
        "https://docs.docker.com/engine/security/",
        ledger.links,
    )
    self.assertIn(
        "https://docs.docker.com/build/building/best-practices/",
        ledger.links,
    )
    self.assertIn(
        "https://docs.docker.com/compose/compose-file/",
        ledger.links,
    )


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic unit tests for Scar Pack CLI, watchlist freshness engine, MIT template pack, and docs (GH-683)."""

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


def _write_json(path: Path, data: object) -> None:
  """Writes pretty JSON with UTF-8 encoding, creating parent directories."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _create_minimal_pack(
    pack_dir: Path,
    *,
    pack_id: str,
    name: str = "Sample Pack",
    kind: str = "compliance",
    version: str = "1.0.0",
    languages: list[str] | None = None,
    license_id: str = "MIT",
    extra_manifest: dict | None = None,
) -> Path:
  """Creates a minimal valid pack.json directory inside a temporary test fixture."""
  manifest = {
      "id": pack_id,
      "name": name,
      "kind": kind,
      "version": version,
      "languages": list(languages) if languages is not None else ["python"],
      "license": license_id,
  }
  if extra_manifest:
    manifest.update(extra_manifest)
  _write_json(pack_dir / "pack.json", manifest)
  return pack_dir


class TestScarPackListAndActivationCli(unittest.TestCase):
  """Tests scar_pack.py list, enable, disable, and blank-input validation (GH-683)."""

  def test_list_discovers_all_tiers_and_packs_paths_with_enabled_state(self) -> None:
    """list --json and text discover project, global, bundled, and packs.paths packs deterministically."""
    from lib.packs.cli import ScarPackScript

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      ws = root / "workspace"
      home = root / "home"
      plugin_root = root / "plugin"
      custom_dir = root / "shared-packs" / "custom-net"

      _create_minimal_pack(
          ws / ".workflow" / "packs" / "proj-sec",
          pack_id="proj-sec",
          name="Project Security",
          kind="compliance",
          version="1.2.0",
          languages=["python"],
      )
      _create_minimal_pack(
          home / ".gemini" / "antigravity-cli" / "plugin_data" / "makeflow" / "packs" / "user-go",
          pack_id="user-go",
          name="User Go Pack",
          kind="domain",
          version="0.4.0",
          languages=["go"],
      )
      _create_minimal_pack(
          plugin_root / "packs" / "bundled-c",
          pack_id="bundled-c",
          name="Bundled C Pack",
          kind="compliance",
          version="2.0.0",
          languages=["c"],
      )
      _create_minimal_pack(
          custom_dir,
          pack_id="custom-net",
          name="Custom Network Pack",
          kind="application_mcp",
          version="0.9.1",
          languages=["rust", "c"],
      )

      _write_json(
          ws / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["proj-sec"],
                  "paths": [str(custom_dir)],
                  "enforcement": "advisory",
                  "overrides": {"proj-sec": {"enforcement": "strict"}},
              }
          },
      )

      out_json = io.StringIO()
      err_json = io.StringIO()
      rc = ScarPackScript().execute(
          [
              "list",
              "--json",
              "--workspace",
              str(ws),
              "--home",
              str(home),
              "--plugin-root",
              str(plugin_root),
              "--agent",
              "antigravity",
          ],
          stdout=out_json,
          stderr=err_json,
      )
      self.assertEqual(rc, 0, err_json.getvalue())
      payload = json.loads(out_json.getvalue())
      by_id = {item["id"]: item for item in payload["packs"]}
      self.assertEqual(set(by_id.keys()), {"proj-sec", "user-go", "bundled-c", "custom-net"})

      self.assertTrue(by_id["proj-sec"]["enabled"])
      self.assertEqual(by_id["proj-sec"]["enforcement"], "strict")
      self.assertEqual(by_id["proj-sec"]["kind"], "compliance")
      self.assertEqual(by_id["proj-sec"]["version"], "1.2.0")
      self.assertEqual(by_id["proj-sec"]["languages"], ["python"])

      self.assertTrue(by_id["custom-net"]["enabled"])
      self.assertEqual(by_id["custom-net"]["source"], "path")
      self.assertEqual(by_id["custom-net"]["kind"], "application_mcp")

      self.assertFalse(by_id["user-go"]["enabled"])
      self.assertEqual(by_id["user-go"]["source"], "user_global")
      self.assertFalse(by_id["bundled-c"]["enabled"])
      self.assertEqual(by_id["bundled-c"]["source"], "bundled")

      out_text = io.StringIO()
      err_text = io.StringIO()
      rc_text = ScarPackScript().execute(
          [
              "list",
              "--workspace",
              str(ws),
              "--home",
              str(home),
              "--plugin-root",
              str(plugin_root),
              "--agent",
              "antigravity",
          ],
          stdout=out_text,
          stderr=err_text,
      )
      self.assertEqual(rc_text, 0, err_text.getvalue())
      rendered = out_text.getvalue()
      self.assertIn("proj-sec", rendered)
      self.assertIn("custom-net", rendered)
      self.assertIn("strict", rendered)

  def test_enable_and_disable_manage_project_global_and_ticket_scopes_atomically(
      self,
  ) -> None:
    """enable and disable update project, global, and ticket JSON files without clobbering sibling keys."""
    from lib.packs.cli import ScarPackScript

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      ws = root / "workspace"
      home = root / "home"
      state_dir = ws / ".workflow" / "state"
      state_dir.mkdir(parents=True, exist_ok=True)
      _write_json(ws / ".workflow" / "config.json", {"planning": {"bddMode": "adaptive"}})

      # Enable at project scope with strict enforcement
      out = io.StringIO()
      err = io.StringIO()
      rc = ScarPackScript().execute(
          [
              "enable",
              "embedded-c",
              "--scope",
              "project",
              "--enforcement",
              "strict",
              "--workspace",
              str(ws),
              "--home",
              str(home),
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      proj_cfg = json.loads((ws / ".workflow" / "config.json").read_text(encoding="utf-8"))
      self.assertEqual(proj_cfg["planning"]["bddMode"], "adaptive")
      self.assertIn("embedded-c", proj_cfg["packs"]["enabled"])
      self.assertEqual(proj_cfg["packs"]["overrides"]["embedded-c"]["enforcement"], "strict")

      # Disable at project scope moves pack from enabled to disabled
      rc_dis = ScarPackScript().execute(
          [
              "disable",
              "embedded-c",
              "--scope",
              "project",
              "--workspace",
              str(ws),
              "--home",
              str(home),
          ],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_dis, 0)
      proj_cfg_after = json.loads((ws / ".workflow" / "config.json").read_text(encoding="utf-8"))
      self.assertNotIn("embedded-c", proj_cfg_after["packs"]["enabled"])
      self.assertIn("embedded-c", proj_cfg_after["packs"]["disabled"])

      # Enable at global scope
      rc_glob = ScarPackScript().execute(
          [
              "enable",
              "global-pack",
              "--scope",
              "global",
              "--enforcement",
              "advisory",
              "--home",
              str(home),
              "--agent",
              "antigravity",
          ],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_glob, 0)
      global_cfg_path = (
          home / ".gemini" / "antigravity-cli" / "plugin_data" / "makeflow" / "config.json"
      )
      global_cfg = json.loads(global_cfg_path.read_text(encoding="utf-8"))
      self.assertIn("global-pack", global_cfg["packs"]["enabled"])
      self.assertEqual(global_cfg["packs"]["overrides"]["global-pack"]["enforcement"], "advisory")

      # Enable and disable at ticket scope (.workflow/state/ticket_packs.json)
      rc_tick = ScarPackScript().execute(
          [
              "enable",
              "ticket-pack",
              "--scope",
              "ticket",
              "--enforcement",
              "strict",
              "--workspace",
              str(ws),
              "--state-dir",
              str(state_dir),
          ],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_tick, 0)
      ticket_cfg = json.loads((state_dir / "ticket_packs.json").read_text(encoding="utf-8"))
      self.assertIn("ticket-pack", ticket_cfg["enabled"])
      self.assertEqual(ticket_cfg["overrides"]["ticket-pack"]["enforcement"], "strict")

      rc_tick_dis = ScarPackScript().execute(
          [
              "disable",
              "ticket-pack",
              "--scope",
              "ticket",
              "--workspace",
              str(ws),
              "--state-dir",
              str(state_dir),
          ],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_tick_dis, 0)
      ticket_cfg_after = json.loads((state_dir / "ticket_packs.json").read_text(encoding="utf-8"))
      self.assertNotIn("ticket-pack", ticket_cfg_after["enabled"])
      self.assertIn("ticket-pack", ticket_cfg_after["disabled"])

  def test_blank_flags_and_invalid_pack_ids_fail_fast_nonzero(self) -> None:
    """Explicit empty-string path flags and invalid pack IDs fail non-zero (SCAR-API-0011)."""
    from lib.packs.cli import ScarPackScript

    err1 = io.StringIO()
    rc1 = ScarPackScript().execute(["list", "--workspace", ""], stdout=io.StringIO(), stderr=err1)
    self.assertNotEqual(rc1, 0)
    self.assertIn("workspace", err1.getvalue().lower())

    err2 = io.StringIO()
    rc2 = ScarPackScript().execute(
        ["enable", "BAD PACK!", "--scope", "project", "--workspace", "/tmp/unused"],
        stdout=io.StringIO(),
        stderr=err2,
    )
    self.assertNotEqual(rc2, 0)
    self.assertIn("pack", err2.getvalue().lower())

    err3 = io.StringIO()
    rc3 = ScarPackScript().execute(
        ["enable", "valid-pack", "--scope", "ticket", "--state-dir", "   "],
        stdout=io.StringIO(),
        stderr=err3,
    )
    self.assertNotEqual(rc3, 0)
    self.assertIn("state", err3.getvalue().lower())

  def test_thin_scripts_wrapper_executes_help_cleanly(self) -> None:
    """scripts/scar_pack.py re-exports ScarPackScript and runs --help cleanly."""
    import scripts.scar_pack as wrapper

    self.assertTrue(hasattr(wrapper, "ScarPackScript"))
    proc = subprocess.run(
        [sys.executable, os.path.join(_REPO_ROOT, "scripts", "scar_pack.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    self.assertEqual(proc.returncode, 0, proc.stderr)
    self.assertIn("scar_pack.py", proc.stdout)


class TestScarPackInitBuildValidateAndCoverage(unittest.TestCase):
  """Tests scar_pack.py init, build, validate, and polyglot coverage matrix (GH-683)."""

  def test_init_build_and_validate_lifecycle_across_all_pack_kinds(self) -> None:
    """init scaffolds valid skeleton for each pack kind that compiles via build and passes validate."""
    from lib.packs.cli import ScarPackScript

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      for kind in ("compliance", "application_mcp", "domain"):
        pack_dir = root / f"demo-{kind.replace('_', '-')}"
        out_init = io.StringIO()
        err_init = io.StringIO()
        rc_init = ScarPackScript().execute(
            ["init", str(pack_dir), "--kind", kind, "--json"],
            stdout=out_init,
            stderr=err_init,
        )
        self.assertEqual(rc_init, 0, err_init.getvalue())
        init_payload = json.loads(out_init.getvalue())
        self.assertEqual(init_payload["kind"], kind)
        self.assertTrue((pack_dir / "pack.json").is_file())
        self.assertTrue((pack_dir / "rules").is_dir())
        self.assertTrue((pack_dir / "scars").is_dir())
        self.assertTrue((pack_dir / "gates").is_dir())
        self.assertTrue((pack_dir / "critic_rubric.md").is_file())

        # Refuses overwrite without --force
        rc_dup = ScarPackScript().execute(
            ["init", str(pack_dir), "--kind", kind],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        self.assertNotEqual(rc_dup, 0)

        out_build = io.StringIO()
        err_build = io.StringIO()
        rc_build = ScarPackScript().execute(
            ["build", str(pack_dir), "--json"],
            stdout=out_build,
            stderr=err_build,
        )
        self.assertEqual(rc_build, 0, err_build.getvalue())
        build_payload = json.loads(out_build.getvalue())
        self.assertGreaterEqual(build_payload["totalScars"], 1)
        self.assertTrue((pack_dir / "scars_registry.db").is_file())

        out_val = io.StringIO()
        err_val = io.StringIO()
        rc_val = ScarPackScript().execute(
            ["validate", str(pack_dir), "--skip-semgrep", "--json"],
            stdout=out_val,
            stderr=err_val,
        )
        self.assertEqual(rc_val, 0, err_val.getvalue())
        val_payload = json.loads(out_val.getvalue())
        self.assertTrue(val_payload["ok"])
        self.assertEqual(val_payload["errors"], [])

  def test_validate_catches_parity_drift_invalid_scar_and_bad_semgrep_yaml(
      self,
  ) -> None:
    """validate fails closed on SQLite parity drift, invalid scar prose, and invalid Semgrep rules."""
    from lib.packs.cli import ScarPackScript

    with tempfile.TemporaryDirectory() as tmpdir:
      pack_dir = Path(tmpdir) / "drift-pack"
      self.assertEqual(
          ScarPackScript().execute(["init", str(pack_dir)], stdout=io.StringIO(), stderr=io.StringIO()),
          0,
      )
      self.assertEqual(
          ScarPackScript().execute(["build", str(pack_dir)], stdout=io.StringIO(), stderr=io.StringIO()),
          0,
      )

      # Remove compiled DB -> parity failure
      (pack_dir / "scars_registry.db").unlink()
      out_drift = io.StringIO()
      rc_drift = ScarPackScript().execute(
          ["validate", str(pack_dir), "--skip-semgrep", "--json"],
          stdout=out_drift,
          stderr=io.StringIO(),
      )
      self.assertNotEqual(rc_drift, 0)
      drift_payload = json.loads(out_drift.getvalue())
      self.assertFalse(drift_payload["ok"])
      self.assertTrue(any("parity" in e.lower() or "drift" in e.lower() for e in drift_payload["errors"]))

      # Rebuild DB, then introduce contraction in scar JSON -> ScarCandidateValidator error
      self.assertEqual(
          ScarPackScript().execute(["build", str(pack_dir)], stdout=io.StringIO(), stderr=io.StringIO()),
          0,
      )
      scar_file = next((pack_dir / "scars").glob("*.json"))
      scar_doc = json.loads(scar_file.read_text(encoding="utf-8"))
      scar_doc["wound"] = "Don't ignore return values in production."
      _write_json(scar_file, scar_doc)
      out_scar = io.StringIO()
      rc_scar = ScarPackScript().execute(
          ["validate", str(pack_dir), "--skip-semgrep", "--json"],
          stdout=out_scar,
          stderr=io.StringIO(),
      )
      self.assertNotEqual(rc_scar, 0)
      scar_payload = json.loads(out_scar.getvalue())
      self.assertFalse(scar_payload["ok"])
      self.assertTrue(any("contraction" in e.lower() for e in scar_payload["errors"]))

      # Bad Semgrep rule YAML fails validation
      bad_rule = pack_dir / "rules" / "bad.yaml"
      bad_rule.write_text("rules: not-a-list\n", encoding="utf-8")
      out_rule = io.StringIO()
      rc_rule = ScarPackScript().execute(
          ["validate", str(pack_dir), "--skip-semgrep", "--json"],
          stdout=out_rule,
          stderr=io.StringIO(),
      )
      self.assertNotEqual(rc_rule, 0)

  def test_coverage_prints_deterministic_language_by_pack_matrix(self) -> None:
    """coverage cross-references lib/reference_manuals.py polyglot languages against installed packs."""
    from lib.packs.cli import ScarPackScript
    from lib.reference_manuals import POLYGLOT_GUIDE_BY_LANGUAGE

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      ws = root / "workspace"
      home = root / "home"
      plugin_root = root / "plugin"
      pack_dir = ws / ".workflow" / "packs" / "c-safety"

      self.assertEqual(
          ScarPackScript().execute(
              ["init", str(pack_dir), "--kind", "compliance", "--languages", "c"],
              stdout=io.StringIO(),
              stderr=io.StringIO(),
          ),
          0,
      )
      self.assertEqual(
          ScarPackScript().execute(["build", str(pack_dir)], stdout=io.StringIO(), stderr=io.StringIO()),
          0,
      )

      out_json = io.StringIO()
      err_json = io.StringIO()
      rc = ScarPackScript().execute(
          [
              "coverage",
              "--json",
              "--workspace",
              str(ws),
              "--home",
              str(home),
              "--plugin-root",
              str(plugin_root),
              "--agent",
              "antigravity",
          ],
          stdout=out_json,
          stderr=err_json,
      )
      self.assertEqual(rc, 0, err_json.getvalue())
      cov = json.loads(out_json.getvalue())
      expected_canonical_count = len(set(POLYGLOT_GUIDE_BY_LANGUAGE.values()))
      self.assertEqual(len(cov["languages"]), expected_canonical_count)
      self.assertIn("c-safety", cov["packs"])

      c_row = next(row for row in cov["matrix"] if row["language"] == "c")
      c_cell = c_row["packs"]["c-safety"]
      self.assertTrue(c_cell["rules"])
      self.assertTrue(c_cell["gates"])
      self.assertTrue(c_cell["scars"])
      self.assertTrue(c_cell["criticRubric"])

      py_row = next(row for row in cov["matrix"] if row["language"] == "python")
      py_cell = py_row["packs"]["c-safety"]
      self.assertFalse(py_cell["rules"])
      self.assertFalse(py_cell["gates"])
      self.assertFalse(py_cell["scars"])
      self.assertFalse(py_cell["criticRubric"])

      out_text = io.StringIO()
      rc_text = ScarPackScript().execute(
          [
              "coverage",
              "--workspace",
              str(ws),
              "--home",
              str(home),
              "--plugin-root",
              str(plugin_root),
              "--agent",
              "antigravity",
          ],
          stdout=out_text,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_text, 0)
      rendered = out_text.getvalue()
      self.assertIn("LANGUAGE", rendered)
      self.assertIn("c-safety", rendered)
      self.assertIn("R,G,S,C", rendered)


class TestWatchlistFreshnessEngine(unittest.TestCase):
  """Tests zero-LLM watchlist freshness checks, smoke probes, snapshot updates, and Makefile wiring (GH-683)."""

  def test_check_freshness_detects_stale_cadence_new_release_changed_doc_and_failing_probe(
      self,
  ) -> None:
    """check_pack_freshness reports stale packs, new releases, changed docs, and failing probes hermetically."""
    import hashlib
    from lib.packs.freshness import (
        HttpResponse,
        ProbeExecutionResult,
        check_pack_freshness,
        format_freshness_report,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      pack_dir = Path(tmpdir) / "watched-pack"
      old_body = b"old docs v1"
      new_body = b"updated docs v2"
      old_sha = hashlib.sha256(old_body).hexdigest()
      new_sha = hashlib.sha256(new_body).hexdigest()

      _create_minimal_pack(
          pack_dir,
          pack_id="watched-pack",
          languages=["c"],
          extra_manifest={
              "watchlist": {
                  "upstream_repos": [
                      {"repo": "org/tool-a", "last_reviewed_tag": "v1.0.0"},
                      {"repo": "org/tool-b", "last_reviewed_commit": "abcdef1", "branch": "main"},
                  ],
                  "upstream_docs": [
                      {
                          "url": "https://docs.example.test/manual",
                          "etag": '"v1-etag"',
                          "content_sha256": old_sha,
                      }
                  ],
                  "tested_versions": {"tool-a": "1.0.0"},
                  "last_verified_at": "2026-01-01",
                  "review_cadence_days": 30,
                  "smoke_probes": [
                      {
                          "id": "installed-fail",
                          "binary": "mocktool",
                          "args": ["--version"],
                          "expect_exit_code": 0,
                          "expect_stdout_regex": r"mocktool 2\.",
                      },
                      {
                          "id": "missing-skip",
                          "binary": "absenttool",
                          "args": ["--version"],
                          "expect_exit_code": 0,
                      },
                  ],
              }
          },
      )

      captured_headers: dict[str, dict[str, str]] = {}

      def fake_http(method: str, url: str, headers: dict, timeout: float) -> HttpResponse:
        captured_headers[f"{method} {url}"] = dict(headers)
        if url == "https://api.github.com/repos/org/tool-a/releases/latest":
          return HttpResponse(
              status_code=200,
              headers={"content-type": "application/json"},
              body=json.dumps({"tag_name": "v2.0.0"}).encode("utf-8"),
              final_url=url,
          )
        if url == "https://api.github.com/repos/org/tool-b/commits/main":
          return HttpResponse(
              status_code=200,
              headers={"content-type": "application/json"},
              body=json.dumps({"sha": "abcdef1234567890"}).encode("utf-8"),
              final_url=url,
          )
        if url == "https://docs.example.test/manual" and method == "HEAD":
          return HttpResponse(
              status_code=200,
              headers={"ETag": '"v2-etag"', "Last-Modified": "Fri, 01 May 2026 00:00:00 GMT"},
              body=b"",
              final_url=url,
          )
        if url == "https://docs.example.test/manual" and method == "GET":
          return HttpResponse(
              status_code=200,
              headers={"ETag": '"v2-etag"', "Last-Modified": "Fri, 01 May 2026 00:00:00 GMT"},
              body=new_body,
              final_url=url,
          )
        return HttpResponse(status_code=404, headers={}, body=b"", final_url=url)

      def fake_probe(probe, timeout: float) -> ProbeExecutionResult:
        if probe.binary == "absenttool":
          return ProbeExecutionResult(exit_code=None, stdout="", stderr="", missing_binary=True)
        return ProbeExecutionResult(exit_code=0, stdout="mocktool 1.5.0\n", stderr="")

      report = check_pack_freshness(
          pack_dir,
          http_client=fake_http,
          probe_runner=fake_probe,
          today_iso="2026-06-01",
          github_token="ghp_test_secret_token",
      )
      self.assertFalse(report.fresh)
      self.assertTrue(report.stale)
      self.assertEqual(report.repos[0].status, "NEW_RELEASE")
      self.assertEqual(report.repos[0].latest_tag, "v2.0.0")
      self.assertEqual(report.repos[1].status, "UP_TO_DATE")
      self.assertEqual(report.docs[0].status, "CHANGED")
      self.assertEqual(report.docs[0].observed_sha256, new_sha)
      self.assertEqual(report.probes[0].status, "FAILED")
      self.assertEqual(report.probes[1].status, "SKIPPED_MISSING_BINARY")

      # Verify GitHub token is sent only to api.github.com and never to third-party doc hosts (SCAR-AUTH-0002)
      self.assertIn(
          "Authorization",
          captured_headers["GET https://api.github.com/repos/org/tool-a/releases/latest"],
      )
      self.assertNotIn(
          "Authorization",
          captured_headers["HEAD https://docs.example.test/manual"],
      )
      self.assertNotIn(
          "Authorization",
          captured_headers["GET https://docs.example.test/manual"],
      )

      rendered = format_freshness_report((report,))
      self.assertIn("watched-pack", rendered)
      self.assertIn("NEW_RELEASE", rendered)
      self.assertIn("CHANGED", rendered)
      self.assertIn("FAILED", rendered)

      # Now run --update-snapshot with passing probe and verify atomic pack.json refresh
      def passing_probe(probe, timeout: float) -> ProbeExecutionResult:
        if probe.binary == "absenttool":
          return ProbeExecutionResult(exit_code=None, stdout="", stderr="", missing_binary=True)
        return ProbeExecutionResult(exit_code=0, stdout="mocktool 2.0.0\n", stderr="")

      updated = check_pack_freshness(
          pack_dir,
          http_client=fake_http,
          probe_runner=passing_probe,
          today_iso="2026-06-01",
          update_snapshot=True,
      )
      self.assertTrue(updated.snapshot_updated)
      saved_manifest = json.loads((pack_dir / "pack.json").read_text(encoding="utf-8"))
      self.assertEqual(saved_manifest["watchlist"]["last_verified_at"], "2026-06-01")
      self.assertEqual(saved_manifest["watchlist"]["upstream_repos"][0]["last_reviewed_tag"], "v2.0.0")
      self.assertEqual(saved_manifest["watchlist"]["upstream_docs"][0]["etag"], '"v2-etag"')
      self.assertEqual(saved_manifest["watchlist"]["upstream_docs"][0]["content_sha256"], new_sha)

      # Re-check after snapshot update -> completely fresh
      refreshed = check_pack_freshness(
          pack_dir,
          http_client=fake_http,
          probe_runner=passing_probe,
          today_iso="2026-06-01",
      )
      self.assertTrue(refreshed.fresh)
      self.assertFalse(refreshed.stale)
      self.assertEqual(refreshed.repos[0].status, "UP_TO_DATE")
      self.assertEqual(refreshed.docs[0].status, "UP_TO_DATE")
      self.assertEqual(refreshed.probes[0].status, "PASSED")

  def test_cli_check_freshness_and_makefile_target_wired(self) -> None:
    """scar_pack.py check-freshness runs cleanly via CLI and Makefile declares check-pack-freshness."""
    from lib.packs.cli import ScarPackScript

    with tempfile.TemporaryDirectory() as tmpdir:
      pack_dir = Path(tmpdir) / "clean-pack"
      _create_minimal_pack(
          pack_dir,
          pack_id="clean-pack",
          languages=["python"],
          extra_manifest={
              "watchlist": {
                  "upstream_repos": [],
                  "upstream_docs": [],
                  "last_verified_at": "2026-12-20",
                  "review_cadence_days": 30,
                  "smoke_probes": [],
              }
          },
      )
      out = io.StringIO()
      err = io.StringIO()
      rc = ScarPackScript().execute(
          ["check-freshness", str(pack_dir), "--today", "2026-12-26", "--json"],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      payload = json.loads(out.getvalue())
      self.assertTrue(payload["allFresh"])
      self.assertEqual(len(payload["packs"]), 1)
      self.assertTrue(payload["packs"][0]["fresh"])

    makefile_text = Path(_REPO_ROOT, "Makefile").read_text(encoding="utf-8")
    self.assertIn("check-pack-freshness:", makefile_text)
    self.assertIn("scar_pack.py", makefile_text)


class TestStrictEmbeddedCTemplatePack(unittest.TestCase):
  """Verifies examples/packs/strict-embedded-c-template/ validates, builds, scans, and runs gates (GH-683)."""

  TEMPLATE_DIR = Path(_REPO_ROOT) / "examples" / "packs" / "strict-embedded-c-template"

  def test_template_pack_validates_builds_and_has_sqlite_parity(self) -> None:
    """Template pack passes validate_pack_directory, build_pack_scars, and contains all required artifacts."""
    from lib.packs.cli import ScarPackScript
    from lib.packs.manifest import load_pack_manifest
    from lib.packs.mounting import validate_pack_scars_parity

    self.assertTrue(self.TEMPLATE_DIR.is_dir(), f"Missing template pack: {self.TEMPLATE_DIR}")
    manifest = load_pack_manifest(self.TEMPLATE_DIR)
    self.assertEqual(manifest.id, "strict-embedded-c-template")
    self.assertEqual(manifest.kind, "compliance")
    self.assertEqual(manifest.license, "MIT")
    self.assertEqual(manifest.languages, ("c",))
    self.assertIsNotNone(manifest.watchlist)
    self.assertGreaterEqual(len(manifest.gates), 1)
    self.assertTrue((self.TEMPLATE_DIR / "critic_rubric.md").is_file())
    self.assertTrue((self.TEMPLATE_DIR / "scars_registry.db").is_file())
    self.assertTrue(
        (self.TEMPLATE_DIR / "rules" / "fixtures" / "positive_heap_alloc.c").is_file()
    )
    self.assertTrue(
        (self.TEMPLATE_DIR / "rules" / "fixtures" / "negative_static_buffer.c").is_file()
    )

    parity = validate_pack_scars_parity(self.TEMPLATE_DIR, pack_id=manifest.id)
    self.assertIsNotNone(parity)
    self.assertTrue(parity.in_sync)

    out_val = io.StringIO()
    err_val = io.StringIO()
    rc_val = ScarPackScript().execute(
        ["validate", str(self.TEMPLATE_DIR), "--workspace", _REPO_ROOT, "--json"],
        stdout=out_val,
        stderr=err_val,
    )
    self.assertEqual(rc_val, 0, f"stdout={out_val.getvalue()}\nstderr={err_val.getvalue()}")
    val_payload = json.loads(out_val.getvalue())
    self.assertTrue(val_payload["ok"])
    self.assertEqual(val_payload["errors"], [])

  def test_template_pack_gate_script_and_semgrep_fixtures_behave_deterministically(
      self,
  ) -> None:
    """Custom C length gate passes short functions, fails oversized functions, and Semgrep matches fixtures."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.optional_tools import find_optional_tool

    gate_script = self.TEMPLATE_DIR / "gates" / "check_c_function_length.py"
    self.assertTrue(gate_script.is_file())
    gate_source = gate_script.read_text(encoding="utf-8")
    self.assertIn("PRODUCTION CONSIDERATION", gate_source)

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      short_c = root / "short.c"
      short_c.write_text(
          "int add_one(int x) {\n  return x + 1;\n}\n",
          encoding="utf-8",
      )
      long_body = "\n".join(f"  acc += {i};" for i in range(70))
      long_c = root / "long.c"
      long_c.write_text(
          f"int too_long(int acc) {{\n{long_body}\n  return acc;\n}}\n",
          encoding="utf-8",
      )

      env_pass = {
          "PATH": os.environ.get("PATH", ""),
          "MAKEFLOW_REPO_ROOT": str(root),
          "MAKEFLOW_PACK_MATCHED_FILES": "short.c",
      }
      proc_pass = subprocess.run(
          [sys.executable, str(gate_script)],
          cwd=str(root),
          env=env_pass,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_pass.returncode, 0, proc_pass.stderr)

      env_fail = {
          "PATH": os.environ.get("PATH", ""),
          "MAKEFLOW_REPO_ROOT": str(root),
          "MAKEFLOW_PACK_MATCHED_FILES": "long.c",
      }
      proc_fail = subprocess.run(
          [sys.executable, str(gate_script)],
          cwd=str(root),
          env=env_fail,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertNotEqual(proc_fail.returncode, 0)
      self.assertIn("long.c", proc_fail.stderr + proc_fail.stdout)

    # Verify real offline Semgrep scan on positive vs negative C fixtures when semgrep is installed
    semgrep_bin = find_optional_tool("semgrep", repo_root=_REPO_ROOT)
    if semgrep_bin:
      rules_dir = self.TEMPLATE_DIR / "rules"
      pos_fixture = self.TEMPLATE_DIR / "rules" / "fixtures" / "positive_heap_alloc.c"
      neg_fixture = self.TEMPLATE_DIR / "rules" / "fixtures" / "negative_static_buffer.c"

      pos_scan = run_semgrep_scan(
          targets=[str(pos_fixture)],
          repo_root=_REPO_ROOT,
          rules_dir=str(rules_dir),
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(pos_scan.status, "VIOLATIONS", pos_scan.errors)
      self.assertGreaterEqual(len(pos_scan.findings), 1)

      neg_scan = run_semgrep_scan(
          targets=[str(neg_fixture)],
          repo_root=_REPO_ROOT,
          rules_dir=str(rules_dir),
          semgrep_path=semgrep_bin,
          include_default_tiers=False,
          include_packs=False,
          use_host_pool=False,
      )
      self.assertEqual(neg_scan.status, "PASSED", neg_scan.errors)
      self.assertEqual(len(neg_scan.findings), 0)

  def test_template_pack_contains_zero_third_party_copyrighted_prose(self) -> None:
    """Template pack contains only MIT-licensed original text with zero proprietary standard quotes."""
    forbidden_markers = (
        "All rights reserved",
        "MISRA Ltd",
        "ISO Copyright",
        "RTCA, Inc.",
    )
    for fpath in sorted(self.TEMPLATE_DIR.rglob("*")):
      if not fpath.is_file() or fpath.suffix == ".db":
        continue
      content = fpath.read_text(encoding="utf-8")
      for marker in forbidden_markers:
        self.assertNotIn(marker.lower(), content.lower(), f"Forbidden marker in {fpath}")


class TestScarPacksOperatorDocs(unittest.TestCase):
  """Verifies docs/scar-packs.md completeness, cross-links, and Simple English rules (GH-683)."""

  def test_scar_packs_doc_covers_enterprise_pitch_standards_catalog_walkthrough_and_watchlist(
      self,
  ) -> None:
    """docs/scar-packs.md includes all required standards, walkthrough sections, and clean Simple English."""
    doc_path = Path(_REPO_ROOT) / "docs" / "scar-packs.md"
    self.assertTrue(doc_path.is_file(), f"Missing {doc_path}")
    text = doc_path.read_text(encoding="utf-8")

    required_tokens = (
        "packs.paths",
        "JPL-D-60411",
        "NPR 7150.2",
        "DO-178C",
        "DO-254",
        "JSF AV C++",
        "ECSS-E-ST-40C",
        "MISRA-C",
        "AUTOSAR C++14",
        "ISO 26262",
        "EN 50128",
        "IEC 61508",
        "TigerStyle",
        "CERT",
        "IEC 62304",
        "HIPAA",
        "NIST SSDF",
        "PCI-DSS",
        "C++ Core Guidelines",
        "Rust API Guidelines",
        "OpenSSF",
        "Google Style Guides",
        "Airbnb JS",
        "D < N * C",
        "scripts/scar_pack.py",
        "strict-embedded-c-template",
        "make check-pack-freshness",
        "--update-snapshot",
        "dormant",
        "packCompliance",
        "Production",
    )
    for token in required_tokens:
      self.assertIn(token, text, f"docs/scar-packs.md missing required token '{token}'")

    # Verify Simple English punctuation bans (no em-dashes or contractions in prose)
    self.assertNotIn("\u2014", text, "docs/scar-packs.md must not use em-dashes")
    for contraction in ("don't", "can't", "won't", "it's", "doesn't", "isn't"):
      self.assertNotIn(contraction, text.lower(), f"docs/scar-packs.md contains contraction '{contraction}'")

  def test_required_docs_link_to_scar_packs_guide_and_readme_stays_under_200_lines(
      self,
  ) -> None:
    """README.md, docs/index.md, docs/configuration.md, docs/semgrep.md, and ref 09 link docs/scar-packs.md."""
    readme = Path(_REPO_ROOT, "README.md").read_text(encoding="utf-8")
    self.assertLess(len(readme.splitlines()), 200, "README.md must stay under 200 lines")
    self.assertIn("docs/scar-packs.md", readme)

    for rel_path, expected_link in (
        ("docs/index.md", "scar-packs.md"),
        ("docs/configuration.md", "scar-packs.md"),
        ("docs/semgrep.md", "scar-packs.md"),
        ("skills/makeflow/references/09_synthetic_scars_catalog.md", "docs/scar-packs.md"),
    ):
      content = Path(_REPO_ROOT, rel_path).read_text(encoding="utf-8")
      self.assertIn(expected_link, content, f"{rel_path} must link to {expected_link}")


class TestRound1BlockerAndNboRegressions(unittest.TestCase):
  """Regression tests reproducing Round 1 critic blockers (BLOCKER-1..5) and NBO-1..3 (GH-683)."""

  def test_blocker1_init_universal_maps_to_generic_semgrep_language_and_covers_all_langs(
      self,
  ) -> None:
    """BLOCKER-1: init --languages universal emits languages: [generic] and yields full rules coverage."""
    from lib.packs.cli import ScarPackScript
    from lib.packs.management import compute_pack_coverage

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      ws = root / "ws"
      pack_dir = ws / ".workflow" / "packs" / "uni-pack"
      rc_init = ScarPackScript().execute(
          ["init", str(pack_dir), "--languages", "universal"],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_init, 0)
      rule_text = (pack_dir / "rules" / "universal" / "starter-rule.yaml").read_text(
          encoding="utf-8"
      )
      self.assertIn("languages: [generic]", rule_text)
      self.assertNotIn("languages: [universal]", rule_text)

      self.assertEqual(
          ScarPackScript().execute(["build", str(pack_dir)], stdout=io.StringIO(), stderr=io.StringIO()),
          0,
      )
      out_val = io.StringIO()
      rc_val = ScarPackScript().execute(
          ["validate", str(pack_dir), "--skip-semgrep", "--json"],
          stdout=out_val,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_val, 0, out_val.getvalue())

      cov = compute_pack_coverage(
          workspace_dir=str(ws),
          home_dir=str(root / "home"),
          plugin_root=str(root / "plugin"),
          agent="antigravity",
      )
      py_row = next(row for row in cov["matrix"] if row["language"] == "python")
      c_row = next(row for row in cov["matrix"] if row["language"] == "c")
      self.assertTrue(py_row["packs"]["uni-pack"]["rules"])
      self.assertTrue(c_row["packs"]["uni-pack"]["rules"])

  def test_blocker2_invalid_today_and_non_positive_or_non_finite_timeout_fail_closed(
      self,
  ) -> None:
    """BLOCKER-2: check_pack_freshness fails closed with PackValidationError on invalid today_iso or timeout."""
    from lib.packs.cli import ScarPackScript
    from lib.packs.freshness import check_pack_freshness
    from lib.packs.manifest import PackValidationError

    with tempfile.TemporaryDirectory() as tmpdir:
      pack_dir = Path(tmpdir) / "bad-args-pack"
      _create_minimal_pack(
          pack_dir,
          pack_id="bad-args-pack",
          extra_manifest={
              "watchlist": {
                  "upstream_repos": [],
                  "upstream_docs": [],
                  "last_verified_at": "2026-01-01",
                  "review_cadence_days": 30,
                  "smoke_probes": [],
              }
          },
      )

      with self.assertRaises(PackValidationError):
        check_pack_freshness(pack_dir, today_iso="2026-13-45")

      for bad_timeout in (0, -1.5, float("nan"), float("inf"), float("-inf")):
        with self.assertRaises(PackValidationError):
          check_pack_freshness(pack_dir, timeout_seconds=bad_timeout)

      err_cli = io.StringIO()
      rc_cli = ScarPackScript().execute(
          ["check-freshness", str(pack_dir), "--today", "not-a-date"],
          stdout=io.StringIO(),
          stderr=err_cli,
      )
      self.assertNotEqual(rc_cli, 0)
      self.assertIn("today", err_cli.getvalue().lower())

  def test_blocker3_update_snapshot_clears_stale_flag_and_prints_snapshot_updated_badge(
      self,
  ) -> None:
    """BLOCKER-3: --update-snapshot on a stale pack sets stale=False and renders [SNAPSHOT_UPDATED]."""
    from lib.packs.freshness import check_pack_freshness, format_freshness_report

    with tempfile.TemporaryDirectory() as tmpdir:
      pack_dir = Path(tmpdir) / "stale-pack"
      _create_minimal_pack(
          pack_dir,
          pack_id="stale-pack",
          extra_manifest={
              "watchlist": {
                  "upstream_repos": [],
                  "upstream_docs": [],
                  "last_verified_at": "2025-01-01",
                  "review_cadence_days": 30,
                  "smoke_probes": [],
              }
          },
      )
      updated = check_pack_freshness(
          pack_dir,
          today_iso="2026-06-01",
          update_snapshot=True,
      )
      self.assertTrue(updated.snapshot_updated)
      self.assertTrue(updated.fresh)
      self.assertFalse(updated.stale)
      self.assertEqual(updated.days_since_verified, 0)
      rendered = format_freshness_report((updated,))
      self.assertIn("[SNAPSHOT_UPDATED]", rendered)
      self.assertNotIn("[STALE:", rendered)

  def test_blocker4_security_helpers_refusal_and_http_fallback_branches(self) -> None:
    """BLOCKER-4 & NBO-1/NBO-2: verifies redirect auth stripping, URL schemes, probe env, refusal, 304/405/404."""
    import hashlib
    from unittest import mock
    import urllib.request
    from lib.packs.freshness import (
        HttpResponse,
        ProbeExecutionResult,
        _SameOriginAuthRedirectHandler,
        _allowlisted_probe_env,
        _validate_http_url,
        check_pack_freshness,
    )

    # 1. URL scheme validation (SCAR-LANG-PYTHON-WIRE-0002)
    self.assertEqual(_validate_http_url("https://api.github.com/repos/a/b"), ("https", "api.github.com"))
    for bad_url in ("file:///etc/passwd", "ftp://example.com/a", "javascript:alert(1)", "https:///no-host"):
      with self.assertRaises(ValueError):
        _validate_http_url(bad_url)

    # 2. Same-origin vs cross-origin redirect Authorization stripping (SCAR-AUTH-0002)
    handler = _SameOriginAuthRedirectHandler()
    orig_req = urllib.request.Request(
        "https://api.github.com/repos/a/b",
        headers={"Authorization": "Bearer secret-tok"},
    )
    same_req = handler.redirect_request(
        orig_req, None, 302, "Found", {}, "https://api.github.com/repos/a/c"
    )
    self.assertEqual(same_req.get_header("Authorization"), "Bearer secret-tok")

    cross_req = handler.redirect_request(
        orig_req, None, 302, "Found", {}, "https://evil.example.test/steal"
    )
    self.assertIsNone(cross_req.get_header("Authorization"))
    self.assertNotIn("Authorization", cross_req.unredirected_hdrs)

    # 3. Allowlisted probe env strips secrets (SCAR-LANG-PYTHON-SYS-0003)
    env = _allowlisted_probe_env({
        "PATH": "/usr/bin",
        "LANG": "C.UTF-8",
        "AWS_SECRET_ACCESS_KEY": "supersecret",
        "GITHUB_TOKEN": "ghp_secret",
        "DATABASE_URL": "postgres://prod",
    })
    self.assertEqual(env.get("PATH"), "/usr/bin")
    self.assertEqual(env.get("LANG"), "C.UTF-8")
    self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
    self.assertNotIn("GITHUB_TOKEN", env)
    self.assertNotIn("DATABASE_URL", env)

    # 4. HTTP 304, HTTP 405 HEAD->GET, GitHub 404->tags, NBO-1 env isolation, NBO-2 missing headers, refusal
    with tempfile.TemporaryDirectory() as tmpdir:
      pack_dir = Path(tmpdir) / "fallback-pack"
      body_405 = b"method-not-allowed-fallback-body"
      sha_405 = hashlib.sha256(body_405).hexdigest()
      _create_minimal_pack(
          pack_dir,
          pack_id="fallback-pack",
          extra_manifest={
              "watchlist": {
                  "upstream_repos": [
                      {"repo": "org/tags-only", "last_reviewed_tag": "v1.2.3"},
                  ],
                  "upstream_docs": [
                      {"url": "https://docs.test/304", "etag": '"etag-304"'},
                      {"url": "https://docs.test/405", "content_sha256": sha_405},
                      {"url": "https://docs.test/no-headers", "etag": '"etag-old"'},
                  ],
                  "last_verified_at": "2026-06-01",
                  "review_cadence_days": 30,
                  "smoke_probes": [
                      {"id": "p1", "binary": "tool", "args": [], "expect_exit_code": 0},
                  ],
              }
          },
      )

      seen_auth: list[str | None] = []

      def fallback_http(method: str, url: str, headers: dict, timeout: float) -> HttpResponse:
        if "api.github.com" in url:
          seen_auth.append(headers.get("Authorization"))
        if url.endswith("/releases/latest"):
          return HttpResponse(status_code=404, headers={}, body=b"", final_url=url)
        if url.endswith("/tags?per_page=1"):
          return HttpResponse(
              status_code=200,
              headers={},
              body=json.dumps([{"name": "v1.2.3"}]).encode("utf-8"),
              final_url=url,
          )
        if url == "https://docs.test/304" and method == "HEAD":
          return HttpResponse(status_code=304, headers={}, body=b"", final_url=url)
        if url == "https://docs.test/405" and method == "HEAD":
          return HttpResponse(status_code=405, headers={}, body=b"", final_url=url)
        if url == "https://docs.test/405" and method == "GET":
          return HttpResponse(status_code=200, headers={}, body=body_405, final_url=url)
        if url == "https://docs.test/no-headers" and method == "HEAD":
          return HttpResponse(status_code=200, headers={}, body=b"", final_url=url)
        if url == "https://docs.test/no-headers" and method == "GET":
          return HttpResponse(status_code=200, headers={}, body=b"some content", final_url=url)
        return HttpResponse(status_code=500, headers={}, body=b"", final_url=url)

      def failing_probe(probe, timeout: float) -> ProbeExecutionResult:
        return ProbeExecutionResult(exit_code=1, stdout="", stderr="boom")

      raw_before = (pack_dir / "pack.json").read_text(encoding="utf-8")
      with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "ambient_leak_token"}):
        report = check_pack_freshness(
            pack_dir,
            http_client=fallback_http,
            probe_runner=failing_probe,
            today_iso="2026-06-05",
            update_snapshot=True,
        )

      # NBO-1: ambient token must NOT be injected into mocked http_client
      self.assertTrue(all(tok is None for tok in seen_auth), seen_auth)
      # GitHub 404 -> tags fallback succeeded
      self.assertEqual(report.repos[0].status, "UP_TO_DATE")
      # HTTP 304 -> UP_TO_DATE
      self.assertEqual(report.docs[0].status, "UP_TO_DATE")
      # HTTP 405 HEAD -> GET SHA-256 -> UP_TO_DATE
      self.assertEqual(report.docs[1].status, "UP_TO_DATE")
      # NBO-2: stored etag disappeared on HTTP 200 -> CHANGED, never UP_TO_DATE
      self.assertEqual(report.docs[2].status, "CHANGED")
      # BLOCKER-4: --update-snapshot refused fail-closed on failing probe, pack.json untouched
      self.assertFalse(report.snapshot_updated)
      self.assertFalse(report.fresh)
      self.assertTrue(any("Skipped --update-snapshot" in e for e in report.errors))
      self.assertEqual((pack_dir / "pack.json").read_text(encoding="utf-8"), raw_before)

  def test_blocker5_list_form_ticket_packs_and_malformed_json_translation(self) -> None:
    """BLOCKER-5: set_pack_activation normalizes list-form ticket_packs.json and wraps JSONDecodeError."""
    from lib.packs.management import set_pack_activation
    from lib.packs.manifest import PackValidationError

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      state_dir = root / "state"
      state_dir.mkdir(parents=True, exist_ok=True)
      ticket_file = state_dir / "ticket_packs.json"
      ticket_file.write_text('["existing-pack"]\n', encoding="utf-8")

      res = set_pack_activation(
          "new-pack",
          enable=True,
          scope="ticket",
          enforcement="strict",
          state_dir=state_dir,
      )
      self.assertEqual(res["action"], "enabled")
      saved = json.loads(ticket_file.read_text(encoding="utf-8"))
      self.assertEqual(saved["enabled"], ["existing-pack", "new-pack"])
      self.assertEqual(saved["overrides"]["new-pack"]["enforcement"], "strict")

      # Malformed JSON translates cleanly to PackValidationError
      bad_ws = root / "bad_ws"
      (bad_ws / ".workflow").mkdir(parents=True, exist_ok=True)
      (bad_ws / ".workflow" / "config.json").write_text("{broken json", encoding="utf-8")
      with self.assertRaises(PackValidationError) as ctx:
        set_pack_activation("demo", enable=True, scope="project", workspace_dir=str(bad_ws))
      self.assertIn("config.json", str(ctx.exception))

  def test_nbo3_blank_agent_id_name_and_empty_makefile_pack_dirs_fail_nonzero(self) -> None:
    """NBO-3: --agent/--id/--name blank strings and make check-pack-freshness PACK_DIRS= fail non-zero."""
    from lib.packs.cli import ScarPackScript

    with tempfile.TemporaryDirectory() as tmpdir:
      self.assertNotEqual(
          ScarPackScript().execute(["list", "--agent", ""], stdout=io.StringIO(), stderr=io.StringIO()),
          0,
      )
      self.assertNotEqual(
          ScarPackScript().execute(
              ["init", str(Path(tmpdir) / "p1"), "--id", "   "],
              stdout=io.StringIO(),
              stderr=io.StringIO(),
          ),
          0,
      )
      self.assertNotEqual(
          ScarPackScript().execute(
              ["init", str(Path(tmpdir) / "p2"), "--name", ""],
              stdout=io.StringIO(),
              stderr=io.StringIO(),
          ),
          0,
      )

    proc = subprocess.run(
        ["make", "-f", os.path.join(_REPO_ROOT, "Makefile"), "check-pack-freshness", "PACK_DIRS="],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    self.assertNotEqual(proc.returncode, 0, proc.stdout)


if __name__ == "__main__":
  unittest.main()

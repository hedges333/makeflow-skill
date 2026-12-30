"""Hermetic behavioral tests for privacy sanitizer, allowlist export, and upstream airlock (GH-394)."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)


class TestPrivacySanitizerAndAllowlistExport(unittest.TestCase):
  """Tests strict allowlist telemetry export and workspace-aware prose scrubbing (GH-394)."""

  def test_telemetry_export_allowlist_strips_private_tiers_and_metadata_by_construction(
      self,
  ) -> None:
    """GH-394: Telemetry export allows only Tier 1a/1b/2 scar IDs, version, and integer aggregate counts."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.sanitizer import (
        ALLOWED_TELEMETRY_SCAR_KEYS,
        build_sanitized_telemetry_export,
        validate_telemetry_export_payload,
    )
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    sanitizer_path = os.path.join(REPO_ROOT, "lib", "scars", "sanitizer.py")
    with open(sanitizer_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))

    with tempfile.TemporaryDirectory() as tmp_root:
      db_path = os.path.join(tmp_root, "scar_telemetry.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_root, "secret_client_repo"))

      receipt = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-9876",
          disposition="dismissed",
          reason="Makeflow hook bug in secret_client_repo.",
          regret_signal_count=1,
          axis_triage=(
              {"axis": "axis3b", "disposition": "dismissed", "reason": "Hook bug"},
          ),
          scars_exposed=(
              {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
              {"scarId": "SCAR-PROC-0102", "sourceTier": "core-md", "exposureKind": "cited"},
              {"scarId": "SCAR-LOCAL-DB-0001", "sourceTier": "project", "exposureKind": "queried"},
              {"scarId": "SCAR-USER-API-0002", "sourceTier": "user", "exposureKind": "queried"},
              {"scarId": "SCAR-CUSTOM-SEC-0003", "sourceTier": "custom", "exposureKind": "queried"},
          ),
          critic_rounds=2,
          critic_blockers=1,
          bot_findings_accepted=0,
          sealed_at="2026-12-05T18:00:00Z",
      )
      store.ingest_receipt(receipt, repo_fingerprint=fp, makeflow_version="1.2.3")
      store.update_soak(
          ticket_id="GH-9876",
          soak_status="healthy",
          soak_invariant="Private secret_client_repo billing check passed",
      )

      export = build_sanitized_telemetry_export(store, makeflow_version="1.2.3")
      self.assertEqual(export["schemaVersion"], 1)
      self.assertEqual(export["makeflow_version"], "1.2.3")
      self.assertEqual(validate_telemetry_export_payload(export), [])

      exported_ids = {row["scar_id"] for row in export["scars"]}
      self.assertEqual(exported_ids, {"SCAR-WIRE-0001", "SCAR-PROC-0102"})

      for row in export["scars"]:
        self.assertEqual(set(row.keys()), set(ALLOWED_TELEMETRY_SCAR_KEYS))
        for count_key in (
            "n_exposed",
            "axis1_regressions",
            "axis3b_harness",
            "soak_healthy",
            "soak_hotfix",
            "soak_rollback",
        ):
          self.assertIsInstance(row[count_key], int)
          self.assertNotIsInstance(row[count_key], bool)

      serialized = json.dumps(export)
      for forbidden in (
          "SCAR-LOCAL-DB-0001",
          "SCAR-USER-API-0002",
          "SCAR-CUSTOM-SEC-0003",
          "GH-9876",
          "secret_client_repo",
          "billing check",
          fp,
          tmp_root,
      ):
        self.assertNotIn(forbidden, serialized)

      # Validator rejects leaked local scar IDs or extra fields
      bad_payload = {
          "schemaVersion": 1,
          "makeflow_version": "1.2.3",
          "scars": [
              {
                  "scar_id": "SCAR-LOCAL-DB-0001",
                  "source_tier": "bundled",
                  "n_exposed": 1,
                  "axis1_regressions": 0,
                  "axis3b_harness": 0,
                  "soak_healthy": 1,
                  "soak_hotfix": 0,
                  "soak_rollback": 0,
                  "repo_name": "leaked",
              }
          ],
      }
      errs = validate_telemetry_export_payload(bad_payload)
      self.assertTrue(len(errs) >= 2, errs)

  def test_prose_sanitizer_redacts_sensitive_patterns_and_workspace_identifiers(
      self,
  ) -> None:
    """GH-394: PrivacySanitizer scrubs paths, emails, IPs, URLs, tokens, UUIDs, $USER, and workspace/remote identifiers."""
    from lib.scars.sanitizer import (
        PrivacySanitizer,
        collect_workspace_identifiers,
    )

    with tempfile.TemporaryDirectory() as tmp_root:
      ws_dir = os.path.join(tmp_root, "acme_billing_portal")
      os.makedirs(ws_dir, exist_ok=True)
      with open(os.path.join(ws_dir, "pyproject.toml"), "w", encoding="utf-8") as fh:
        fh.write('[project]\nname = "acme_ledger"\nversion = "0.1.0"\n')

      fake_git_remote = mock.MagicMock(
          returncode=0,
          stdout="origin\tgit@github.com:acme-corp/billing-secret.git (fetch)\n",
          stderr="",
      )
      with mock.patch("subprocess.run", return_value=fake_git_remote):
        ctx = collect_workspace_identifiers(
            workspace_dir=ws_dir,
            env={"USER": "jdoe_admin"},
        )

      self.assertIn("acme_billing_portal", ctx.workspace_names)
      self.assertIn("acme_ledger", ctx.package_names)
      self.assertIn("jdoe_admin", ctx.usernames)
      self.assertIn("acme-corp/billing-secret", ctx.remote_slugs)

      sanitizer = PrivacySanitizer(workspace_context=ctx)
      raw_text = (
          "In /home/jdoe_admin/src/acme_billing_portal/db.py and "
          "/Users/jdoe_admin/work/file.py and C:\\Users\\jdoe_admin\\app\\x.py, "
          "user jdoe_admin hit ops@acme-corp.example.com at 10.42.8.19 and "
          "2001:db8:85a3::8a2e:370:7334 using https://internal.acme-corp.io/v2/pay "
          "with token ghp_1234567890abcdef1234567890abcdef1234 and "
          "AKIAIOSFODNN7EXAMPLE and uuid 550e8400-e29b-41d4-a716-446655440000 "
          "inside acme-corp/billing-secret package acme_ledger. "
          "Reference https://github.com/hedges333/makeflow-skill remains public."
      )
      res = sanitizer.scrub_text(raw_text)
      for secret in (
          "/home/jdoe_admin",
          "/Users/jdoe_admin",
          "C:\\Users\\jdoe_admin",
          "jdoe_admin",
          "ops@acme-corp.example.com",
          "10.42.8.19",
          "2001:db8:85a3::8a2e:370:7334",
          "internal.acme-corp.io",
          "ghp_1234567890abcdef1234567890abcdef1234",
          "AKIAIOSFODNN7EXAMPLE",
          "550e8400-e29b-41d4-a716-446655440000",
          "acme_billing_portal",
          "acme-corp/billing-secret",
          "acme_ledger",
      ):
        self.assertNotIn(secret, res.sanitized_text)

      self.assertIn("https://github.com/hedges333/makeflow-skill", res.sanitized_text)
      categories = {f.category for f in res.findings}
      self.assertTrue(
          {"token", "path", "email", "ip", "url", "uuid", "workspace"}.issubset(
              categories
          ),
          categories,
      )

      preview = sanitizer.format_human_preview(
          title="Sample Title",
          body=res.sanitized_text,
          findings=res.findings,
          repo="hedges333/makeflow-skill",
          labels=("enhancement",),
          payload_kind="upstream-submit",
      )
      self.assertIn("Sample Title", preview)
      self.assertIn("hedges333/makeflow-skill", preview)
      self.assertIn("Redactions", preview)


class TestUpstreamSubmitAirlockAndFeedback(unittest.TestCase):
  """Tests privacy airlock in upstream-submit and opt-in upstream-feedback (GH-394)."""

  def test_upstream_submit_preview_and_approved_airlock_scrubs_private_data(
      self,
  ) -> None:
    """GH-394: upstream-submit --preview renders scrubbed output with zero gh calls and --approved submits scrubbed body."""
    from lib.scars.miner import ScarMinerScript

    with tempfile.TemporaryDirectory() as tmp_root:
      ws_dir = os.path.join(tmp_root, "acme_secret_portal")
      os.makedirs(ws_dir, exist_ok=True)
      flags = [
          "--workspace",
          ws_dir,
          "--title",
          "Guard Empty Config in acme_secret_portal",
          "--category",
          "DB",
          "--wound",
          "File /home/alice/acme_secret_portal/db.py leaked ops@acme.example.com and ghp_1234567890abcdef1234567890abcdef1234.",
          "--trap",
          "Callers assumed config always existed in acme_secret_portal.",
          "--reflex",
          "Validate config paths before opening a database handle.",
          "--socratic-probe",
          "Did you validate the config path before opening a handle?",
      ]

      # 1. --preview must never invoke gh
      with mock.patch("subprocess.run") as run_mock:
        run_mock.return_value = mock.MagicMock(returncode=1, stdout="", stderr="")
        out, err = io.StringIO(), io.StringIO()
        rc = ScarMinerScript().execute(
            args=["upstream-submit", "--preview"] + flags,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc, 0, msg=err.getvalue())
        for call in run_mock.call_args_list:
          self.assertNotEqual(call.args[0][0], "gh")

      prev = json.loads(out.getvalue())
      self.assertTrue(prev["previewOnly"])
      self.assertFalse(prev["submitted"])
      self.assertTrue(prev["requiresApproval"])
      self.assertGreaterEqual(prev["redactionCount"], 3)
      for secret in (
          "/home/alice/acme_secret_portal/db.py",
          "ops@acme.example.com",
          "ghp_1234567890abcdef1234567890abcdef1234",
          "acme_secret_portal",
      ):
        self.assertNotIn(secret, prev["title"])
        self.assertNotIn(secret, prev["body"])
        self.assertNotIn(secret, prev["previewText"])

      # 2. --approved scrubs body before calling gh issue create --body-file
      captured = {}

      def _fake_gh(cmd, **kwargs):
        if cmd[0] == "git":
          return mock.MagicMock(returncode=1, stdout="", stderr="")
        if cmd[:3] == ["gh", "issue", "create"]:
          body_path = cmd[cmd.index("--body-file") + 1]
          with open(body_path, "r", encoding="utf-8") as fh:
            captured["body"] = fh.read()
          captured["title"] = cmd[cmd.index("--title") + 1]
          return mock.MagicMock(
              returncode=0,
              stdout="https://github.com/hedges333/makeflow-skill/issues/901\n",
              stderr="",
          )
        return mock.MagicMock(returncode=0, stdout="ok", stderr="")

      with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
          "subprocess.run", side_effect=_fake_gh
      ):
        out_ok, err_ok = io.StringIO(), io.StringIO()
        rc_ok = ScarMinerScript().execute(
            args=["upstream-submit", "--approved"] + flags,
            stdout=out_ok,
            stderr=err_ok,
        )
      self.assertEqual(rc_ok, 0, msg=err_ok.getvalue())
      sub = json.loads(out_ok.getvalue())
      self.assertTrue(sub["submitted"])
      self.assertGreaterEqual(sub["redactionCount"], 3)
      for secret in (
          "/home/alice/acme_secret_portal/db.py",
          "ops@acme.example.com",
          "ghp_1234567890abcdef1234567890abcdef1234",
          "acme_secret_portal",
      ):
        self.assertNotIn(secret, captured["title"])
        self.assertNotIn(secret, captured["body"])

  def test_upstream_feedback_stats_and_targeted_axis_issues(self) -> None:
    """GH-394: upstream-feedback enforces opt-in preview, allowlist stats export, and scrubbed Axis 1 / 3b issues."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.miner import ScarMinerScript
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_root:
      ws_dir = os.path.join(tmp_root, "client_delta_app")
      os.makedirs(ws_dir, exist_ok=True)
      telemetry_db = os.path.join(tmp_root, "scar_telemetry.db")
      store = ScarTelemetryStore(telemetry_db)
      fp = compute_repo_fingerprint(ws_dir)
      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-777",
              disposition="dismissed",
              reason="Axis 3b harness check.",
              regret_signal_count=1,
              axis_triage=(
                  {"axis": "axis3b", "disposition": "dismissed", "reason": "Hook bug"},
              ),
              scars_exposed=(
                  {"scarId": "SCAR-WIRE-0001", "sourceTier": "bundled", "exposureKind": "queried"},
                  {"scarId": "SCAR-LOCAL-DB-0001", "sourceTier": "project", "exposureKind": "queried"},
              ),
              critic_rounds=1,
              critic_blockers=1,
              sealed_at="2026-12-05T19:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="0.0.1",
      )

      # 1. stats mode without --approved previews without calling gh
      with mock.patch("subprocess.run") as run_mock:
        out, err = io.StringIO(), io.StringIO()
        rc = ScarMinerScript().execute(
            args=[
                "upstream-feedback",
                "--mode",
                "stats",
                "--telemetry-db",
                telemetry_db,
            ],
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc, 0, msg=err.getvalue())
        run_mock.assert_not_called()

      prev = json.loads(out.getvalue())
      self.assertTrue(prev["previewOnly"])
      self.assertFalse(prev["submitted"])
      self.assertEqual([s["scar_id"] for s in prev["export"]["scars"]], ["SCAR-WIRE-0001"])
      self.assertNotIn("SCAR-LOCAL-DB-0001", prev["body"])
      self.assertNotIn("client_delta_app", prev["body"])
      self.assertNotIn("GH-777", prev["body"])

      # 2. stats mode with --approved submits via gh issue create
      captured_bodies = []

      def _fake_gh(cmd, **kwargs):
        if cmd[0] == "git":
          return mock.MagicMock(returncode=1, stdout="", stderr="")
        if cmd[:3] == ["gh", "issue", "create"]:
          body_path = cmd[cmd.index("--body-file") + 1]
          with open(body_path, "r", encoding="utf-8") as fh:
            captured_bodies.append(fh.read())
          return mock.MagicMock(
              returncode=0,
              stdout="https://github.com/hedges333/makeflow-skill/issues/902\n",
              stderr="",
          )
        return mock.MagicMock(returncode=0, stdout="ok", stderr="")

      with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
          "subprocess.run", side_effect=_fake_gh
      ):
        out_sub, err_sub = io.StringIO(), io.StringIO()
        rc_sub = ScarMinerScript().execute(
            args=[
                "upstream-feedback",
                "--mode",
                "stats",
                "--telemetry-db",
                telemetry_db,
                "--approved",
            ],
            stdout=out_sub,
            stderr=err_sub,
        )
      self.assertEqual(rc_sub, 0, msg=err_sub.getvalue())
      self.assertTrue(json.loads(out_sub.getvalue())["submitted"])
      self.assertEqual(len(captured_bodies), 1)
      self.assertIn("SCAR-WIRE-0001", captured_bodies[0])
      self.assertNotIn("SCAR-LOCAL-DB-0001", captured_bodies[0])

      # 3. issue mode for Axis 1 bundled scar failure scrubs prose and rejects private scar IDs
      out_a1, err_a1 = io.StringIO(), io.StringIO()
      rc_a1 = ScarMinerScript().execute(
          args=[
              "upstream-feedback",
              "--mode",
              "issue",
              "--axis",
              "axis1",
              "--scar-id",
              "SCAR-WIRE-0001",
              "--workspace",
              ws_dir,
              "--summary",
              "Bundled scar missed /home/dev/client_delta_app/wire.py schema drift.",
          ],
          stdout=out_a1,
          stderr=err_a1,
      )
      self.assertEqual(rc_a1, 0, msg=err_a1.getvalue())
      a1_prev = json.loads(out_a1.getvalue())
      self.assertTrue(a1_prev["previewOnly"])
      self.assertIn("SCAR-WIRE-0001", a1_prev["title"])
      self.assertNotIn("client_delta_app", a1_prev["body"])
      self.assertNotIn("/home/dev/", a1_prev["body"])

      # 4. issue mode for Axis 3b harness failure with --approved
      with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
          "subprocess.run", side_effect=_fake_gh
      ):
        out_3b, err_3b = io.StringIO(), io.StringIO()
        rc_3b = ScarMinerScript().execute(
            args=[
                "upstream-feedback",
                "--mode",
                "issue",
                "--axis",
                "axis3b",
                "--workspace",
                ws_dir,
                "--summary",
                "PreToolUse hook blocked edit in /home/dev/client_delta_app/app.py.",
                "--approved",
            ],
            stdout=out_3b,
            stderr=err_3b,
        )
      self.assertEqual(rc_3b, 0, msg=err_3b.getvalue())
      self.assertTrue(json.loads(out_3b.getvalue())["submitted"])
      self.assertNotIn("client_delta_app", captured_bodies[-1])

      # 5. Reject private SCAR-LOCAL-* IDs and non-Axis1/Axis3b axes
      out_bad, err_bad = io.StringIO(), io.StringIO()
      rc_bad = ScarMinerScript().execute(
          args=[
              "upstream-feedback",
              "--mode",
              "issue",
              "--axis",
              "axis1",
              "--scar-id",
              "SCAR-LOCAL-DB-0001",
              "--summary",
              "Private scar.",
          ],
          stdout=out_bad,
          stderr=err_bad,
      )
      self.assertNotEqual(rc_bad, 0)

  def test_round1_remediation_sanitizer_bypasses_ipv6_cwd_and_feedback_prose(
      self,
  ) -> None:
    """GH-394 Round 1 remediation: tests SCP Git URLs, allowlist boundaries, tilde/forward-slash paths, C++/Rust :: vs IPv6, CWD fallback, and feedback private scar ID scrubbing."""
    from lib.scars.miner import ScarMinerScript
    from lib.scars.sanitizer import PrivacySanitizer

    sanitizer = PrivacySanitizer()

    # 1. BLOCKER-1: SCP Git URL (nested subgroups) redacts completely before email matching
    scp_text = (
        "Cloned git@gitlab.corp.example.com:secret-org/sub-team/payments-core.git "
        "and emailed ops@corp.example.com."
    )
    scp_res = sanitizer.scrub_text(scp_text)
    self.assertNotIn("secret-org", scp_res.sanitized_text)
    self.assertNotIn("sub-team", scp_res.sanitized_text)
    self.assertNotIn("payments-core", scp_res.sanitized_text)
    self.assertNotIn("[REDACTED_EMAIL]:", scp_res.sanitized_text)
    self.assertIn("[REDACTED_URL]", scp_res.sanitized_text)
    self.assertIn("[REDACTED_EMAIL]", scp_res.sanitized_text)

    # 2. BLOCKER-1: Allowlist URL boundary checks block lookalikes and userinfo while keeping canonical public URLs
    url_text = (
        "Bad1 https://github.com/hedges333/makeflow-skill-private/issues/1 "
        "Bad2 https://syntheticscars.org.evil.com/secret "
        "Bad3 https://user:secret@github.com/hedges333/makeflow-skill/issues/1 "
        "Good1 https://github.com/hedges333/makeflow-skill "
        "Good2 https://github.com/hedges333/makeflow-skill/issues/394 "
        "Good3 https://syntheticscars.org/registry.json"
    )
    url_res = sanitizer.scrub_text(url_text)
    self.assertNotIn("makeflow-skill-private", url_res.sanitized_text)
    self.assertNotIn("evil.com", url_res.sanitized_text)
    self.assertNotIn("user:secret@", url_res.sanitized_text)
    self.assertIn("https://github.com/hedges333/makeflow-skill ", url_res.sanitized_text)
    self.assertIn("https://github.com/hedges333/makeflow-skill/issues/394", url_res.sanitized_text)
    self.assertIn("https://syntheticscars.org/registry.json", url_res.sanitized_text)

    # 3. BLOCKER-2: Preserve C++/Rust :: tokens while redacting true IPv6 and tilde/Windows forward-slash paths
    code_and_paths = (
        "Call db::query and my_db::run and ::add() and face::book and std::vector "
        "at 2001:db8:85a3::8a2e:370:7334 and fe80::1 and ::1 "
        "reading ~/dev/secret_proj/config.yaml and C:/projects/secret_proj/db.py."
    )
    cp_res = sanitizer.scrub_text(code_and_paths)
    for kept in ("db::query", "my_db::run", "::add()", "face::book", "std::vector"):
      self.assertIn(kept, cp_res.sanitized_text)
    for scrubbed in (
        "2001:db8:85a3::8a2e:370:7334",
        "fe80::1",
        "~/dev/secret_proj/config.yaml",
        "C:/projects/secret_proj/db.py",
    ):
      self.assertNotIn(scrubbed, cp_res.sanitized_text)
    self.assertNotIn(" ::1 ", cp_res.sanitized_text)

    # 4. BLOCKER-3: CLI CWD fallback when --workspace is omitted + private scar ID scrubbing in feedback prose
    with tempfile.TemporaryDirectory() as tmp_root:
      ws_dir = os.path.join(tmp_root, "zephyr_private_repo")
      os.makedirs(ws_dir, exist_ok=True)
      prev_cwd = os.getcwd()
      try:
        os.chdir(ws_dir)
        with mock.patch(
            "subprocess.run",
            return_value=mock.MagicMock(returncode=1, stdout="", stderr=""),
        ):
          out_sub, err_sub = io.StringIO(), io.StringIO()
          rc_sub = ScarMinerScript().execute(
              args=[
                  "upstream-submit",
                  "--preview",
                  "--title",
                  "Guard Null Cursor in zephyr_private_repo",
                  "--category",
                  "DB",
                  "--wound",
                  "Query in zephyr_private_repo crashed on null cursor.",
                  "--trap",
                  "Callers skipped null checks.",
                  "--reflex",
                  "Check cursor before reading rows.",
                  "--socratic-probe",
                  "Did you check the cursor before reading rows?",
              ],
              stdout=out_sub,
              stderr=err_sub,
          )
          self.assertEqual(rc_sub, 0, msg=err_sub.getvalue())
          sub_prev = json.loads(out_sub.getvalue())
          self.assertNotIn("zephyr_private_repo", sub_prev["title"])
          self.assertNotIn("zephyr_private_repo", sub_prev["body"])

          out_fb, err_fb = io.StringIO(), io.StringIO()
          rc_fb = ScarMinerScript().execute(
              args=[
                  "upstream-feedback",
                  "--mode",
                  "issue",
                  "--axis",
                  "axis3b",
                  "--summary",
                  "Hook failed in zephyr_private_repo referencing SCAR-LOCAL-DB-0001 and SCAR-WIRE-0001.",
                  "--details",
                  "Also saw SCAR-USER-API-0002 and SCAR-CUSTOM-SEC-0009.",
              ],
              stdout=out_fb,
              stderr=err_fb,
          )
          self.assertEqual(rc_fb, 0, msg=err_fb.getvalue())
          fb_prev = json.loads(out_fb.getvalue())
          self.assertNotIn("zephyr_private_repo", fb_prev["body"])
          self.assertNotIn("SCAR-LOCAL-DB-0001", fb_prev["body"])
          self.assertNotIn("SCAR-USER-API-0002", fb_prev["body"])
          self.assertNotIn("SCAR-CUSTOM-SEC-0009", fb_prev["body"])
          self.assertIn("SCAR-WIRE-0001", fb_prev["body"])

          # 5. Round 2 NBO-1: case-insensitive private scar scrubbing preserves Markdown blank lines
          out_nbo, err_nbo = io.StringIO(), io.StringIO()
          rc_nbo = ScarMinerScript().execute(
              args=[
                  "upstream-feedback",
                  "--mode",
                  "issue",
                  "--axis",
                  "axis3b",
                  "--summary",
                  "Hook failed on lowercase scar-local-db-0001",
                  "--details",
                  "Also triggered Scar-User-Api-0002 in tests.",
              ],
              stdout=out_nbo,
              stderr=err_nbo,
          )
          self.assertEqual(rc_nbo, 0, msg=err_nbo.getvalue())
          nbo_prev = json.loads(out_nbo.getvalue())
          self.assertNotIn("scar-local-db-0001", nbo_prev["body"].lower())
          self.assertNotIn("scar-user-api-0002", nbo_prev["body"].lower())
          self.assertIn("[REDACTED_PRIVATE_SCAR]\n\n### Additional Context\n\n", nbo_prev["body"])
      finally:
        os.chdir(prev_cwd)

  def test_sanitized_telemetry_export_excludes_false_regressions_from_unscoped_axis_events(
      self,
  ) -> None:
    """GH-663: Unscoped scar_id=None axis events update summary.axisCounts without inflating sanitized per-scar exports."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.sanitizer import (
        build_sanitized_telemetry_export,
        validate_telemetry_export_payload,
    )
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_root:
      db_path = os.path.join(tmp_root, "scar_telemetry.db")
      store = ScarTelemetryStore(db_path)
      fp = compute_repo_fingerprint(os.path.join(tmp_root, "repo"))
      receipt = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-663-SAN",
          disposition="dismissed",
          reason="Unscoped run-level events.",
          regret_signal_count=2,
          axis_triage=(
              {"candidateIndex": 1, "axis": "axis1", "disposition": "dismissed", "reason": "Unscoped trap"},
              {"candidateIndex": 2, "axis": "axis3b", "disposition": "dismissed", "reason": "Unscoped hook bug"},
          ),
          scars_exposed=(
              {"scarId": "SCAR-A2UI-0001", "sourceTier": "bundled", "exposureKind": "queried"},
          ),
          sealed_at="2026-12-24T14:00:00Z",
      )
      store.ingest_receipt(receipt, repo_fingerprint=fp, makeflow_version="1.2.3")

      stats = store.compute_stats(tier="all")
      self.assertEqual(stats["summary"]["axisCounts"]["axis1"], 1)
      self.assertEqual(stats["summary"]["axisCounts"]["axis3b"], 1)

      export = build_sanitized_telemetry_export(store, makeflow_version="1.2.3")
      self.assertEqual(validate_telemetry_export_payload(export), [])
      self.assertEqual(len(export["scars"]), 1)
      row = export["scars"][0]
      self.assertEqual(row["scar_id"], "SCAR-A2UI-0001")
      self.assertEqual(row["n_exposed"], 1)
      self.assertEqual(row["axis1_regressions"], 0)
      self.assertEqual(row["axis3b_harness"], 0)

  def test_bundled_export_allows_framework_and_verified_bundled_pack_ids_and_blocks_private_packs(
      self,
  ) -> None:
    """GH-884: Allowlist permits SCAR-FW-* and verified bundled SCAR-PACK-* while blocking private packs."""
    import sqlite3
    from lib.scars.sanitizer import (
        ALLOWED_TELEMETRY_TIERS,
        build_sanitized_telemetry_export,
        is_bundled_export_scar_id,
        validate_telemetry_export_payload,
    )
    from lib.scars.schema import init_scars_db_schema

    self.assertIn("pack-bundled", ALLOWED_TELEMETRY_TIERS)
    self.assertNotIn("pack-local", ALLOWED_TELEMETRY_TIERS)

    self.assertTrue(is_bundled_export_scar_id("SCAR-FW-REACT-STATE-0001"))
    self.assertTrue(is_bundled_export_scar_id("SCAR-FW-NEXTJS-SSR-0002"))
    self.assertTrue(is_bundled_export_scar_id("SCAR-PACK-CHROME-DEVTOOLS-0001"))
    self.assertTrue(is_bundled_export_scar_id("SCAR-PACK-NIST-SSDF-AI-0001"))
    self.assertTrue(is_bundled_export_scar_id("SCAR-PACK-TIGERSTYLE-0001"))

    self.assertFalse(is_bundled_export_scar_id("SCAR-PACK-ACME-SECRET-0001"))
    self.assertFalse(is_bundled_export_scar_id("SCAR-PACK-0001"))
    self.assertFalse(is_bundled_export_scar_id("SCAR-FW-REACT-STATE-0001\nINJECT"))

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_plugin = os.path.join(tmp_root, "plugin_root")
      bundled_pack_dir = os.path.join(fake_plugin, "packs", "demo-bundled")
      private_pack_dir = os.path.join(tmp_root, "enterprise_packs", "acme")
      os.makedirs(bundled_pack_dir)
      os.makedirs(private_pack_dir)

      def _seed_pack_db(db_path: str, scar_id: str) -> None:
        conn = sqlite3.connect(db_path)
        try:
          init_scars_db_schema(conn)
          conn.execute(
              "INSERT INTO scars (id, title, category, wound, trap, reflex, socratic_probe) "
              "VALUES (?, ?, ?, ?, ?, ?, ?)",
              (scar_id, "Pack scar", "ARCH", "Wound.", "Trap.", "Reflex.", "Probe?"),
          )
          conn.commit()
        finally:
          conn.close()

      _seed_pack_db(
          os.path.join(bundled_pack_dir, "scars_registry.db"),
          "SCAR-PACK-DEMO-BUNDLED-0001",
      )
      _seed_pack_db(
          os.path.join(private_pack_dir, "scars_registry.db"),
          "SCAR-PACK-ACME-PRIVATE-0001",
      )
      os.symlink(
          private_pack_dir,
          os.path.join(fake_plugin, "packs", "smuggled-symlink"),
      )

      self.assertTrue(
          is_bundled_export_scar_id(
              "SCAR-PACK-DEMO-BUNDLED-0001", plugin_root=fake_plugin
          )
      )
      self.assertFalse(
          is_bundled_export_scar_id(
              "SCAR-PACK-ACME-PRIVATE-0001", plugin_root=fake_plugin
          )
      )

      raw_stats = {
          "scars": [
              {
                  "scarId": "SCAR-FW-REACT-STATE-0001",
                  "sourceTier": "bundled",
                  "nExposed": 4,
                  "axis1Regressions": 1,
                  "axis3bCount": 0,
                  "soakHealthy": 3,
                  "soakHotfix": 1,
                  "soakRollback": 0,
              },
              {
                  "scarId": "SCAR-PACK-DEMO-BUNDLED-0001",
                  "sourceTier": "pack-bundled",
                  "nExposed": 2,
                  "axis1Regressions": 0,
                  "axis3bCount": 0,
                  "soakHealthy": 2,
                  "soakHotfix": 0,
                  "soakRollback": 0,
              },
              {
                  "scarId": "SCAR-PACK-ACME-PRIVATE-0001",
                  "sourceTier": "pack-local",
                  "nExposed": 5,
                  "axis1Regressions": 2,
                  "axis3bCount": 0,
                  "soakHealthy": 3,
                  "soakHotfix": 2,
                  "soakRollback": 0,
              },
              {
                  "scarId": "SCAR-PACK-ACME-PRIVATE-0001",
                  "sourceTier": "bundled",
                  "nExposed": 1,
                  "axis1Regressions": 0,
                  "axis3bCount": 0,
                  "soakHealthy": 1,
                  "soakHotfix": 0,
                  "soakRollback": 0,
              },
          ]
      }
      export = build_sanitized_telemetry_export(
          raw_stats, makeflow_version="2.0.0", plugin_root=fake_plugin
      )
      self.assertEqual(
          validate_telemetry_export_payload(export, plugin_root=fake_plugin), []
      )
      exported_pairs = {(r["scar_id"], r["source_tier"]) for r in export["scars"]}
      self.assertEqual(
          exported_pairs,
          {
              ("SCAR-FW-REACT-STATE-0001", "bundled"),
              ("SCAR-PACK-DEMO-BUNDLED-0001", "pack-bundled"),
          },
      )

      forged = {
          "schemaVersion": 1,
          "makeflow_version": "2.0.0",
          "scars": [
              {
                  "scar_id": "SCAR-PACK-ACME-PRIVATE-0001",
                  "source_tier": "pack-bundled",
                  "n_exposed": 1,
                  "axis1_regressions": 0,
                  "axis3b_harness": 0,
                  "soak_healthy": 1,
                  "soak_hotfix": 0,
                  "soak_rollback": 0,
              }
          ],
      }
      errs = validate_telemetry_export_payload(forged, plugin_root=fake_plugin)
      self.assertTrue(errs, msg="Forged private pack export must fail validation")

  def test_upstream_rule_contribution_rewrites_framework_and_pack_scar_ids(
      self,
  ) -> None:
    """GH-884: prepare_upstream_semgrep_rule rewrites SCAR-FW-* and SCAR-PACK-* to SCAR-TBD."""
    from lib.scars.rule_authoring import (
        SemgrepRuleContribution,
        prepare_upstream_semgrep_rule,
    )

    rule_yaml = (
        "rules:\n"
        "  - id: SCAR-FW-REACT-STATE-0001\n"
        "    languages: [typescript]\n"
        "    severity: ERROR\n"
        "    message: Prevent stale state (SCAR-PACK-CHROME-DEVTOOLS-0001)\n"
        "    pattern: setState($X)\n"
        "    metadata:\n"
        "      scar_id: SCAR-FW-REACT-STATE-0001\n"
        "      license: MIT\n"
    )
    contrib = SemgrepRuleContribution(
        rule_yaml=rule_yaml,
        language="typescript",
        positive_example="// triggers SCAR-FW-REACT-STATE-0001\nsetState(a);\n",
        negative_example="// clean for SCAR-PACK-CHROME-DEVTOOLS-0001\nsetState((prev) => prev);\n",
    )
    prepared = prepare_upstream_semgrep_rule(contrib)
    self.assertNotIn("SCAR-FW-REACT-STATE-0001", prepared["ruleYaml"])
    self.assertNotIn("SCAR-PACK-CHROME-DEVTOOLS-0001", prepared["ruleYaml"])
    self.assertIn("id: SCAR-TBD", prepared["ruleYaml"])
    self.assertNotIn("SCAR-FW-REACT-STATE-0001", prepared["positiveExample"])
    self.assertIn("SCAR-TBD", prepared["positiveExample"])
    self.assertNotIn("SCAR-PACK-CHROME-DEVTOOLS-0001", prepared["negativeExample"])
    self.assertIn("SCAR-TBD", prepared["negativeExample"])

  def test_build_sanitized_telemetry_export_honors_plugin_root_override_on_store(
      self,
  ) -> None:
    """GH-884 NBO-1: build_sanitized_telemetry_export applies plugin_root override when reading legacy bundled pack rows from a store."""
    import sqlite3
    from lib.scars.sanitizer import (
        build_sanitized_telemetry_export,
        validate_telemetry_export_payload,
    )
    from lib.scars.schema import init_scars_db_schema
    from lib.scars.telemetry import ScarTelemetryStore, init_telemetry_db_schema

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_plugin = os.path.join(tmp_root, "plugin_root")
      pack_dir = os.path.join(fake_plugin, "packs", "demo-bundled")
      os.makedirs(pack_dir)
      pconn = sqlite3.connect(os.path.join(pack_dir, "scars_registry.db"))
      try:
        init_scars_db_schema(pconn)
        pconn.execute(
            "INSERT INTO scars (id, title, category, wound, trap, reflex, socratic_probe) "
            "VALUES ('SCAR-PACK-DEMO-BUNDLED-0001', 'Demo', 'ARCH', 'W.', 'T.', 'R.', 'P?')"
        )
        pconn.commit()
      finally:
        pconn.close()

      tel_db = os.path.join(tmp_root, "scar_telemetry.db")
      tconn = sqlite3.connect(tel_db)
      try:
        init_telemetry_db_schema(tconn)
        tconn.execute(
            "INSERT INTO ticket_runs (run_id, repo_fingerprint, ticket_id, makeflow_version, completed_at) "
            "VALUES ('legacy-r1', 'fp', 'GH-1', '1.5.0', '2026-12-20T00:00:00Z')"
        )
        tconn.execute(
            "INSERT INTO scar_exposures (run_id, scar_id, source_tier, exposure_kind) "
            "VALUES ('legacy-r1', 'SCAR-PACK-DEMO-BUNDLED-0001', 'bundled', 'queried')"
        )
        tconn.commit()
      finally:
        tconn.close()

      # Store constructed WITHOUT plugin_root, override supplied to export builder
      store = ScarTelemetryStore(tel_db)
      export = build_sanitized_telemetry_export(
          store, makeflow_version="2.0.0", plugin_root=fake_plugin
      )
      self.assertEqual(
          validate_telemetry_export_payload(export, plugin_root=fake_plugin), []
      )
      self.assertEqual(
          {(r["scar_id"], r["source_tier"]) for r in export["scars"]},
          {("SCAR-PACK-DEMO-BUNDLED-0001", "pack-bundled")},
      )


if __name__ == "__main__":
  unittest.main()

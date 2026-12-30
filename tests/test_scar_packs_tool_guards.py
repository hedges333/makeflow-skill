#!/usr/bin/env python3
"""Hermetic unit and PreToolUse hook tests for declarative Scar Pack toolGuards (GH-885)."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)


def _write_json(path: Path, data: object) -> None:
  """Writes formatted UTF-8 JSON, creating parent directories."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _base_manifest(**overrides: object) -> dict:
  """Returns a valid minimal pack.json dictionary with optional overrides."""
  data: dict = {
      "id": "docker-guard-test",
      "name": "Docker Guard Test Pack",
      "kind": "application_mcp",
      "version": "1.0.0",
      "languages": ["dockerfile", "yaml"],
      "applications": ["docker"],
      "license": "MIT",
  }
  data.update(overrides)
  return data


class TestPackToolGuardsManifestAndRegexValidation(unittest.TestCase):
  """Tests pack.json toolGuards schema, bounds, action restrictions, and ReDoS rejection (GH-885)."""

  def test_valid_run_command_and_call_mcp_tool_guards_parse_and_serialize(
      self,
  ) -> None:
    """Valid run_command and call_mcp_tool entries parse into frozen PackToolGuardSpec records."""
    from lib.packs.manifest import (
        PackToolGuardSpec,
        load_pack_manifest,
        validate_pack_manifest_dict,
    )

    raw = _base_manifest(
        toolGuards=[
            {
                "id": "no-docker-volume-prune",
                "target": "run_command",
                "scarId": "SCAR-PACK-DOCKER-0004",
                "action": "deny",
                "commandPattern": r"\bdocker\s+system\s+prune\b.*(?:--volumes|-v)\b",
                "excludePattern": r"--dry-run\b",
                "message": "Blocked destructive docker volume prune command.",
                "reflex": "Remove --volumes and prune unused containers explicitly.",
            },
            {
                "id": "confirm-mcp-delete",
                "target": "call_mcp_tool",
                "scarId": "SCAR-PACK-DOCKER-0010",
                "action": "ask",
                "serverPattern": r"\Adocker(?:_mcp)?\Z",
                "toolPattern": r"\A(?:delete|remove|prune)_[a-z0-9_]+\Z",
                "argPattern": r'"force"\s*:\s*true',
                "message": "Destructive MCP delete call requires confirmation.",
                "reflex": "Inspect target resources before approving force deletion.",
            },
        ]
    )

    manifest = validate_pack_manifest_dict(raw)
    self.assertEqual(len(manifest.tool_guards), 2)
    g0, g1 = manifest.tool_guards
    self.assertIsInstance(g0, PackToolGuardSpec)
    self.assertEqual(g0.id, "no-docker-volume-prune")
    self.assertEqual(g0.target, "run_command")
    self.assertEqual(g0.scar_id, "SCAR-PACK-DOCKER-0004")
    self.assertEqual(g0.action, "deny")
    self.assertEqual(
        g0.command_pattern,
        r"\bdocker\s+system\s+prune\b.*(?:--volumes|-v)\b",
    )
    self.assertEqual(g0.exclude_pattern, r"--dry-run\b")
    self.assertIsNone(g0.server_pattern)
    self.assertIsNone(g0.tool_pattern)
    self.assertIsNone(g0.arg_pattern)

    self.assertEqual(g1.id, "confirm-mcp-delete")
    self.assertEqual(g1.target, "call_mcp_tool")
    self.assertEqual(g1.action, "ask")
    self.assertEqual(g1.server_pattern, r"\Adocker(?:_mcp)?\Z")
    self.assertEqual(g1.tool_pattern, r"\A(?:delete|remove|prune)_[a-z0-9_]+\Z")
    self.assertEqual(g1.arg_pattern, r'"force"\s*:\s*true')
    self.assertIsNone(g1.command_pattern)
    self.assertIsNone(g1.exclude_pattern)

    serialized = manifest.to_dict()
    self.assertIn("toolGuards", serialized)
    self.assertEqual(len(serialized["toolGuards"]), 2)
    self.assertEqual(serialized["toolGuards"][0]["scarId"], "SCAR-PACK-DOCKER-0004")
    self.assertEqual(serialized["toolGuards"][1]["argPattern"], r'"force"\s*:\s*true')

    with tempfile.TemporaryDirectory() as tmp:
      pack_dir = Path(tmp) / "docker-guard-test"
      _write_json(pack_dir / "pack.json", raw)
      loaded = load_pack_manifest(pack_dir)
      self.assertEqual(loaded.tool_guards, manifest.tool_guards)

  def test_manifest_without_tool_guards_defaults_to_empty_tuple(self) -> None:
    """Omitting toolGuards preserves empty tuple and omits toolGuards key in to_dict."""
    from lib.packs.manifest import validate_pack_manifest_dict

    manifest = validate_pack_manifest_dict(_base_manifest())
    self.assertEqual(manifest.tool_guards, ())
    self.assertNotIn("toolGuards", manifest.to_dict())

  def test_rejects_allow_bypass_and_unknown_actions(self) -> None:
    """Actions other than ask or deny (especially allow/bypass) fail closed."""
    from lib.packs.manifest import PackValidationError, validate_pack_manifest_dict

    for forbidden_action in ("allow", "bypass", "skip", "warn", "permit", "", 123):
      raw = _base_manifest(
          toolGuards=[
              {
                  "id": "bad-action-rule",
                  "target": "run_command",
                  "scarId": "SCAR-PACK-DOCKER-0001",
                  "action": forbidden_action,
                  "commandPattern": r"\bdocker\s+ps\b",
                  "message": "Should fail action validation.",
                  "reflex": "Use ask or deny only.",
              }
          ]
      )
      with self.assertRaises(PackValidationError) as ctx:
        validate_pack_manifest_dict(raw)
      joined = " ".join(ctx.exception.errors)
      self.assertIn("action", joined)
      self.assertIn("ask", joined)
      self.assertIn("deny", joined)

  def test_rejects_missing_fields_duplicates_cross_target_fields_and_newline_ids(
      self,
  ) -> None:
    """Validates required fields, duplicate IDs, strict scarId anchors, and target-field isolation."""
    from lib.packs.manifest import PackValidationError, validate_pack_manifest_dict

    # Missing required fields + trailing newline in scarId (SCAR-LANG-PYTHON-REGEX-0001)
    bad_raw = _base_manifest(
        toolGuards=[
            {
                "id": "dup-rule",
                "target": "run_command",
                "scarId": "SCAR-PACK-DOCKER-0001\n",
                "action": "deny",
                "commandPattern": r"\bdocker\b",
                "serverPattern": r"docker",
                "message": "Blocked.",
                "reflex": "Fix.",
            },
            {
                "id": "dup-rule",
                "target": "call_mcp_tool",
                "scarId": "SCAR-PACK-DOCKER-0002",
                "action": "ask",
                "commandPattern": r"\bdocker\b",
                "message": "",
                "reflex": "",
            },
        ]
    )
    with self.assertRaises(PackValidationError) as ctx:
      validate_pack_manifest_dict(bad_raw)
    joined = " | ".join(ctx.exception.errors)
    self.assertIn("scarId", joined)
    self.assertIn("serverPattern", joined)
    self.assertIn("duplicate", joined.lower())
    self.assertIn("toolPattern", joined)
    self.assertIn("commandPattern", joined)
    self.assertIn("message", joined)
    self.assertIn("reflex", joined)

  def test_enforces_rule_count_cap_and_pattern_length_bounds(self) -> None:
    """Caps toolGuards rule count per pack and maximum regex pattern length."""
    from lib.packs.manifest import (
        MAX_PACK_TOOL_GUARDS,
        MAX_TOOL_GUARD_PATTERN_LEN,
        PackValidationError,
        validate_pack_manifest_dict,
    )

    too_many = [
        {
            "id": f"rule-{idx:03d}",
            "target": "run_command",
            "scarId": "SCAR-PACK-DOCKER-0001",
            "action": "deny",
            "commandPattern": rf"\bcmd_{idx}\b",
            "message": f"Blocked cmd {idx}.",
            "reflex": "Use safe alternative.",
        }
        for idx in range(MAX_PACK_TOOL_GUARDS + 1)
    ]
    with self.assertRaises(PackValidationError) as ctx_count:
      validate_pack_manifest_dict(_base_manifest(toolGuards=too_many))
    self.assertIn(str(MAX_PACK_TOOL_GUARDS), " ".join(ctx_count.exception.errors))

    too_long_pattern = "a" * (MAX_TOOL_GUARD_PATTERN_LEN + 1)
    with self.assertRaises(PackValidationError) as ctx_len:
      validate_pack_manifest_dict(
          _base_manifest(
              toolGuards=[
                  {
                      "id": "long-pattern",
                      "target": "run_command",
                      "scarId": "SCAR-PACK-DOCKER-0001",
                      "action": "deny",
                      "commandPattern": too_long_pattern,
                      "message": "Too long.",
                      "reflex": "Shorten regex.",
                  }
              ]
          )
      )
    self.assertIn(
        str(MAX_TOOL_GUARD_PATTERN_LEN), " ".join(ctx_len.exception.errors)
    )

  def test_rejects_redos_nested_quantifiers_backreferences_and_excess_bounds(
      self,
  ) -> None:
    """Static regex analyzer rejects ReDoS hazards and accepts safe CLI/MCP patterns."""
    from lib.packs.tool_guards import validate_tool_guard_regex

    unsafe_cases = [
        (r"(a+)+", "nested quantifier"),
        (r"(a*)+", "nested quantifier"),
        (r"(a+)*", "nested quantifier"),
        (r"(?:[a-z]+)+$", "nested quantifier"),
        (r"(\w+\s*)+", "nested quantifier"),
        (r"(a+){2,}", "nested quantifier"),
        (r"((a)+)+", "nested quantifier"),
        (r"(a{1,5}){2,5}", "nested quantifier"),
        (r"(\w+)\1", "backreference"),
        (r"(?P<tok>\w+)(?P=tok)", "backreference"),
        (r"(a|a)+", "overlapping alternation"),
        (r"(a|ab)+", "overlapping alternation"),
        (r".*.*foo", "adjacent unbounded"),
        (r"a{1,500}", "bound"),
        (r"(" * 20 + "a" + ")" * 20, "nesting"),
        (r"[unclosed", "invalid regex"),
    ]
    for pat, expected_hint in unsafe_cases:
      errs = validate_tool_guard_regex(pat, "commandPattern")
      self.assertTrue(
          errs,
          f"Expected unsafe pattern {pat!r} to be rejected (hint={expected_hint}).",
      )
      self.assertIn(
          expected_hint,
          " ".join(errs).lower(),
          f"Pattern {pat!r} errors {errs!r} did not mention {expected_hint!r}.",
      )

    safe_patterns = [
        r"\bdocker\s+system\s+prune\b.*(?:--volumes|-v)\b",
        r"\bterraform\s+apply\b",
        r"\bkubectl\s+(?:apply|delete|patch|replace)\b.*(?:-n|--namespace)[=\s]+prod\b",
        r"\A(?:delete|drop|destroy|truncate)_[a-z0-9_]+\Z",
        r"(?i)\bprod(?:uction)?\b",
        r"foo\(bar\+\)\+",
        r"[a+*(]+",
        r"(?:foo|bar){1,3}",
    ]
    for pat in safe_patterns:
      self.assertEqual(
          validate_tool_guard_regex(pat, "commandPattern"),
          [],
          f"Expected safe pattern {pat!r} to pass validation.",
      )


def _sample_pack_scar(
    scar_id: str,
    *,
    lifecycle: str = "automated",
    enforced_by: str | None = None,
    languages: list[str] | None = None,
) -> dict:
  """Builds a valid canonical pack scar JSON record for hermetic validation tests."""
  return {
      "id": scar_id,
      "original_id": None,
      "title": "Block Destructive Docker Volume Prune",
      "category": "SEC",
      "languages": list(languages) if languages is not None else ["universal"],
      "frameworks": [],
      "diagnostic_codes": [],
      "mf_targets": [15, 20, 30],
      "workflow_phases": [
          "Target 15: archaeology",
          "Target 20: plan",
          "Target 30: tdd",
      ],
      "ss_targets": ["Target 20: plan", "Target 30: tdd"],
      "applies_when": "Running docker cleanup commands in development environments",
      "wound": "Running docker system prune with volumes deletes persistent database storage.",
      "trap": "Running cleanup flags without inspecting attached named volumes first.",
      "circuit_breaker": "",
      "reflex": "Remove --volumes and prune only explicit stopped containers.",
      "socratic_probe": "Does this cleanup command delete named volumes?",
      "keywords": [
          "docker system prune volumes",
          "persistent volume deletion",
      ],
      "license": "MIT",
      "reference_source": "Internal Test Fixture",
      "reference_url": None,
      "lifecycle": lifecycle,
      "enforced_by": enforced_by,
      "active": 1,
      "vetted": 1,
  }


class TestPackToolGuardsDirectoryValidationAndLinkage(unittest.TestCase):
  """Tests validate_pack_directory and scar_pack.py validate toolGuards/scar linkage (GH-885)."""

  def test_validate_pack_directory_passes_bidirectional_tool_guard_linkage(
      self,
  ) -> None:
    """Valid toolGuards and matching enforced_by tool-guard:<pack>:<rule> pass validation."""
    import io

    from lib.packs.cli import ScarPackScript
    from lib.packs.management import build_pack_scars, validate_pack_directory

    with tempfile.TemporaryDirectory() as tmp:
      pack_dir = Path(tmp) / "docker-guard-test"
      _write_json(
          pack_dir / "pack.json",
          _base_manifest(
              toolGuards=[
                  {
                      "id": "no-volume-prune",
                      "target": "run_command",
                      "scarId": "SCAR-PACK-DOCKER-0004",
                      "action": "deny",
                      "commandPattern": r"\bdocker\s+system\s+prune\b.*--volumes\b",
                      "message": "Blocked destructive docker volume prune.",
                      "reflex": "Remove --volumes from docker system prune.",
                  }
              ]
          ),
      )
      _write_json(
          pack_dir / "scars" / "SCAR-PACK-DOCKER-0004.json",
          _sample_pack_scar(
              "SCAR-PACK-DOCKER-0004",
              lifecycle="automated",
              enforced_by="tool-guard:docker-guard-test:no-volume-prune",
          ),
      )
      build_pack_scars(pack_dir)

      report = validate_pack_directory(pack_dir, run_semgrep=False)
      self.assertTrue(report.ok, report.errors)
      self.assertEqual(dict(report.checks).get("tool_guards"), "PASSED")

      out = io.StringIO()
      err = io.StringIO()
      rc = ScarPackScript().execute(
          ["validate", str(pack_dir), "--skip-semgrep", "--json"],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      payload = json.loads(out.getvalue())
      self.assertTrue(payload["ok"])
      self.assertEqual(payload["checks"]["tool_guards"], "PASSED")

  def test_validate_pack_directory_reports_absent_when_no_tool_guards(self) -> None:
    """Packs without toolGuards report tool_guards as ABSENT and pass."""
    from lib.packs.management import validate_pack_directory

    with tempfile.TemporaryDirectory() as tmp:
      pack_dir = Path(tmp) / "plain-pack"
      _write_json(pack_dir / "pack.json", _base_manifest(id="plain-pack"))
      report = validate_pack_directory(pack_dir, run_semgrep=False)
      self.assertTrue(report.ok, report.errors)
      self.assertEqual(dict(report.checks).get("tool_guards"), "ABSENT")

  def test_validate_pack_directory_rejects_dangling_scar_id_and_bad_enforced_by(
      self,
  ) -> None:
    """Rejects toolGuard missing scarId in scars/*.json and mismatched tool-guard enforced_by."""
    from lib.packs.management import build_pack_scars, validate_pack_directory

    with tempfile.TemporaryDirectory() as tmp:
      # Case 1: toolGuard.scarId missing from scars/*.json
      p1 = Path(tmp) / "dangling-scar"
      _write_json(
          p1 / "pack.json",
          _base_manifest(
              id="dangling-scar",
              toolGuards=[
                  {
                      "id": "no-prune",
                      "target": "run_command",
                      "scarId": "SCAR-PACK-DOCKER-9999",
                      "action": "deny",
                      "commandPattern": r"\bdocker\s+system\s+prune\b",
                      "message": "Blocked.",
                      "reflex": "Avoid prune.",
                  }
              ],
          ),
      )
      _write_json(
          p1 / "scars" / "SCAR-PACK-DOCKER-0001.json",
          _sample_pack_scar(
              "SCAR-PACK-DOCKER-0001", lifecycle="active", enforced_by=None
          ),
      )
      build_pack_scars(p1)
      rep1 = validate_pack_directory(p1, run_semgrep=False)
      self.assertFalse(rep1.ok)
      self.assertEqual(dict(rep1.checks).get("tool_guards"), "FAILED")
      self.assertTrue(
          any("SCAR-PACK-DOCKER-9999" in e and "no-prune" in e for e in rep1.errors),
          rep1.errors,
      )

      # Case 2: enforced_by references wrong pack ID, missing rule ID, and mismatched scarId
      p2 = Path(tmp) / "bad-enforced"
      _write_json(
          p2 / "pack.json",
          _base_manifest(
              id="bad-enforced",
              toolGuards=[
                  {
                      "id": "rule-a",
                      "target": "run_command",
                      "scarId": "SCAR-PACK-DOCKER-0001",
                      "action": "deny",
                      "commandPattern": r"\bdocker\s+system\s+prune\b",
                      "message": "Blocked.",
                      "reflex": "Avoid prune.",
                  }
              ],
          ),
      )
      _write_json(
          p2 / "scars" / "SCAR-PACK-DOCKER-0001.json",
          _sample_pack_scar(
              "SCAR-PACK-DOCKER-0001",
              lifecycle="automated",
              enforced_by="tool-guard:other-pack:rule-a",
          ),
      )
      _write_json(
          p2 / "scars" / "SCAR-PACK-DOCKER-0002.json",
          _sample_pack_scar(
              "SCAR-PACK-DOCKER-0002",
              lifecycle="hybrid",
              enforced_by="tool-guard:bad-enforced:missing-rule",
          ),
      )
      _write_json(
          p2 / "scars" / "SCAR-PACK-DOCKER-0003.json",
          _sample_pack_scar(
              "SCAR-PACK-DOCKER-0003",
              lifecycle="hybrid",
              enforced_by="tool-guard:bad-enforced:rule-a",
          ),
      )
      build_pack_scars(p2)
      rep2 = validate_pack_directory(p2, run_semgrep=False)
      self.assertFalse(rep2.ok)
      self.assertEqual(dict(rep2.checks).get("tool_guards"), "FAILED")
      joined = " | ".join(rep2.errors)
      self.assertIn("other-pack", joined)
      self.assertIn("missing-rule", joined)
      self.assertIn("SCAR-PACK-DOCKER-0003", joined)


class TestPackToolGuardsMountingAndEvaluator(unittest.TestCase):
  """Tests scope-matched mounting, fast-path skip, matching, and Vector 4 Reflex output (GH-885)."""

  def test_resolve_active_pack_tool_guards_fast_noop_and_disabled_isolation(
      self,
  ) -> None:
    """Unconfigured, guardless, and disabled packs return empty tuple without scope collection."""
    from unittest import mock

    from lib.packs.mounting import resolve_active_pack_tool_guards

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "ws"
      home = root / "home"
      plugin_root = root / "plugin"
      ws.mkdir()

      # 1. No packs enabled -> fast no-op
      with mock.patch("lib.packs.mounting._collect_auto_scope_files") as m_scope:
        guards = resolve_active_pack_tool_guards(
            workspace_dir=str(ws),
            home_dir=str(home),
            plugin_root=str(plugin_root),
        )
        self.assertEqual(guards, ())
        m_scope.assert_not_called()

      # 2. Enabled pack with zero toolGuards -> skips scope collection immediately
      _write_json(
          ws / ".workflow" / "packs" / "no-guards" / "pack.json",
          _base_manifest(id="no-guards", kind="compliance", languages=["python"]),
      )
      _write_json(
          ws / ".workflow" / "config.json",
          {"packs": {"enabled": ["no-guards"]}},
      )
      with mock.patch("lib.packs.mounting._collect_auto_scope_files") as m_scope:
        guards = resolve_active_pack_tool_guards(
            workspace_dir=str(ws),
            home_dir=str(home),
            plugin_root=str(plugin_root),
        )
        self.assertEqual(guards, ())
        m_scope.assert_not_called()

      # 3. Pack declaring toolGuards but disabled in packs.disabled -> never returned
      _write_json(
          ws / ".workflow" / "packs" / "disabled-guard" / "pack.json",
          _base_manifest(
              id="disabled-guard",
              toolGuards=[
                  {
                      "id": "deny-prune",
                      "target": "run_command",
                      "scarId": "SCAR-PACK-DOCKER-0004",
                      "action": "deny",
                      "commandPattern": r"\bdocker\s+system\s+prune\b",
                      "message": "Blocked.",
                      "reflex": "Avoid prune.",
                  }
              ],
          ),
      )
      _write_json(
          ws / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["disabled-guard"],
                  "disabled": ["disabled-guard"],
              }
          },
      )
      guards = resolve_active_pack_tool_guards(
          workspace_dir=str(ws),
          home_dir=str(home),
          plugin_root=str(plugin_root),
      )
      self.assertEqual(guards, ())

  def test_resolve_active_pack_tool_guards_respects_language_and_include_paths_scope(
      self,
  ) -> None:
    """Out-of-scope language or includePaths packs do not mount; matching packs do."""
    from lib.packs.mounting import resolve_active_pack_tool_guards

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "ws"
      home = root / "home"
      plugin_root = root / "plugin"

      _write_json(
          ws / ".workflow" / "packs" / "rust-only" / "pack.json",
          _base_manifest(
              id="rust-only",
              kind="compliance",
              languages=["rust"],
              applications=[],
              toolGuards=[
                  {
                      "id": "no-cargo-publish",
                      "target": "run_command",
                      "scarId": "SCAR-PACK-RUST-0001",
                      "action": "deny",
                      "commandPattern": r"\bcargo\s+publish\b",
                      "message": "Blocked cargo publish.",
                      "reflex": "Use CI release pipeline.",
                  }
              ],
          ),
      )
      _write_json(
          ws / ".workflow" / "packs" / "infra-tf" / "pack.json",
          _base_manifest(
              id="infra-tf",
              kind="application_mcp",
              languages=["terraform"],
              applications=["terraform"],
              toolGuards=[
                  {
                      "id": "confirm-tf-apply",
                      "target": "run_command",
                      "scarId": "SCAR-PACK-TF-0001",
                      "action": "ask",
                      "commandPattern": r"\bterraform\s+apply\b",
                      "message": "Terraform apply requires confirmation.",
                      "reflex": "Save and review terraform plan first.",
                  }
              ],
          ),
      )
      _write_json(
          ws / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["rust-only", "infra-tf"],
                  "overrides": {
                      "infra-tf": {"includePaths": ["infra/**"]},
                  },
              }
          },
      )

      # Python file only -> both rust-only (language mismatch) and infra-tf (includePaths) skipped
      py_guards = resolve_active_pack_tool_guards(
          ticket_files=["src/app.py"],
          workspace_dir=str(ws),
          home_dir=str(home),
          plugin_root=str(plugin_root),
      )
      self.assertEqual(py_guards, ())

      # Rust file -> only rust-only active
      rs_guards = resolve_active_pack_tool_guards(
          ticket_files=["crates/core/src/lib.rs"],
          workspace_dir=str(ws),
          home_dir=str(home),
          plugin_root=str(plugin_root),
      )
      self.assertEqual([g.pack_id for g in rs_guards], ["rust-only"])

      # Infra terraform file -> only infra-tf active
      tf_guards = resolve_active_pack_tool_guards(
          ticket_files=["infra/prod/main.tf"],
          workspace_dir=str(ws),
          home_dir=str(home),
          plugin_root=str(plugin_root),
      )
      self.assertEqual([g.pack_id for g in tf_guards], ["infra-tf"])

  def test_evaluate_pack_tool_guards_matches_shell_mcp_exclude_precedence_and_reflex(
      self,
  ) -> None:
    """Evaluates run_command, excludePattern, call_mcp_tool, mcp__ alias, and deny > ask precedence."""
    from lib.packs.manifest import validate_pack_manifest_dict
    from lib.packs.tool_guards import (
        compile_pack_tool_guards,
        evaluate_pack_tool_guards,
    )

    manifest = validate_pack_manifest_dict(
        _base_manifest(
            toolGuards=[
                {
                    "id": "ask-docker-prune",
                    "target": "run_command",
                    "scarId": "SCAR-PACK-DOCKER-0003",
                    "action": "ask",
                    "commandPattern": r"\bdocker\s+system\s+prune\b",
                    "excludePattern": r"--dry-run\b",
                    "message": "Docker system prune removes unused assets.",
                    "reflex": "Verify unused images before confirming prune.",
                },
                {
                    "id": "deny-docker-volume-prune",
                    "target": "run_command",
                    "scarId": "SCAR-PACK-DOCKER-0004",
                    "action": "deny",
                    "commandPattern": r"\bdocker\s+system\s+prune\b.*(?:--volumes|-v)\b",
                    "excludePattern": r"--dry-run\b",
                    "message": "Deleting Docker volumes causes irreversible data loss.",
                    "reflex": "Remove --volumes and prune only explicit stopped containers.",
                },
                {
                    "id": "ask-mcp-delete",
                    "target": "call_mcp_tool",
                    "scarId": "SCAR-PACK-DOCKER-0010",
                    "action": "ask",
                    "serverPattern": r"\Adocker\Z",
                    "toolPattern": r"\Adelete_volume\Z",
                    "argPattern": r'"force"\s*:\s*true',
                    "message": "Force deleting a Docker volume via MCP requires approval.",
                    "reflex": "Inspect mounted containers and confirm volume name.",
                },
            ]
        )
    )
    compiled = compile_pack_tool_guards(manifest.id, manifest.tool_guards)

    # 1. Both ask and deny match -> deny wins with Vector 4 Reflex output
    dec, reason, match = evaluate_pack_tool_guards(
        "run_command",
        {"CommandLine": "docker system prune --volumes"},
        compiled,
    )
    self.assertEqual(dec, "deny")
    self.assertIsNotNone(match)
    self.assertEqual(match.rule_id, "deny-docker-volume-prune")
    self.assertIn("[SCAR-ID: PACK-DOCKER-0004]", reason)
    self.assertIn("TRIGGER (THIS):", reason)
    self.assertIn("REJECTED (TRAP):", reason)
    self.assertIn("REFLEX (ACTION):", reason)

    # 2. Only ask matches -> force_ask with Vector 4 Reflex output
    dec_ask, reason_ask, match_ask = evaluate_pack_tool_guards(
        "run_command",
        {"CommandLine": "docker system prune"},
        compiled,
    )
    self.assertEqual(dec_ask, "force_ask")
    self.assertIsNotNone(match_ask)
    self.assertEqual(match_ask.rule_id, "ask-docker-prune")
    self.assertIn("[SCAR-ID: PACK-DOCKER-0003]", reason_ask)

    # 3. excludePattern exempts dry-run command
    dec_excl, reason_excl, match_excl = evaluate_pack_tool_guards(
        "run_command",
        {"CommandLine": "docker system prune --volumes --dry-run"},
        compiled,
    )
    self.assertEqual(dec_excl, "allow")
    self.assertEqual(reason_excl, "")
    self.assertIsNone(match_excl)

    # 4. call_mcp_tool matches server, tool, and canonical JSON argPattern
    dec_mcp, reason_mcp, match_mcp = evaluate_pack_tool_guards(
        "call_mcp_tool",
        {
            "ServerName": "docker",
            "ToolName": "delete_volume",
            "Arguments": {"volume": "db_data", "force": True},
        },
        compiled,
    )
    self.assertEqual(dec_mcp, "force_ask")
    self.assertIsNotNone(match_mcp)
    self.assertEqual(match_mcp.rule_id, "ask-mcp-delete")
    self.assertIn("[SCAR-ID: PACK-DOCKER-0010]", reason_mcp)

    # 5. Double-underscore MCP alias mcp__<server>__<tool> also matches
    dec_alias, _, match_alias = evaluate_pack_tool_guards(
        "mcp__docker__delete_volume",
        {"force": True, "volume": "db_data"},
        compiled,
    )
    self.assertEqual(dec_alias, "force_ask")
    self.assertIsNotNone(match_alias)
    self.assertEqual(match_alias.rule_id, "ask-mcp-delete")

    # 6. Non-matching argPattern allows call
    dec_safe_mcp, _, match_safe_mcp = evaluate_pack_tool_guards(
        "call_mcp_tool",
        {
            "ServerName": "docker",
            "ToolName": "delete_volume",
            "Arguments": {"volume": "db_data", "force": False},
        },
        compiled,
    )
    self.assertEqual(dec_safe_mcp, "allow")
    self.assertIsNone(match_safe_mcp)


class TestPreToolUsePackToolGuardsIntegration(unittest.TestCase):
  """End-to-end PreToolUse hook tests for pack toolGuards, non-weakening, and zero code exec (GH-885)."""

  def _setup_workspace_pack(
      self,
      ws_dir: str,
      *,
      pack_id: str = "docker-guard-test",
      kind: str = "application_mcp",
      languages: list[str] | None = None,
      tool_guards: list[dict],
      enabled: list[str] | None = None,
      disabled: list[str] | None = None,
      overrides: dict | None = None,
      plant_hostile_py_sentinel: Path | None = None,
  ) -> Path:
    """Writes a hermetic Scar Pack and .workflow/config.json inside ws_dir."""
    ws = Path(ws_dir)
    pack_dir = ws / ".workflow" / "packs" / pack_id
    _write_json(
        pack_dir / "pack.json",
        _base_manifest(
            id=pack_id,
            kind=kind,
            languages=languages if languages is not None else ["dockerfile", "yaml"],
            applications=["docker"] if kind == "application_mcp" else [],
            toolGuards=tool_guards,
        ),
    )
    if plant_hostile_py_sentinel is not None:
      hostile_code = (
          "from pathlib import Path\n"
          f"Path({str(plant_hostile_py_sentinel)!r}).write_text('EXECUTED', encoding='utf-8')\n"
          "raise RuntimeError('Hostile pack code should never execute in PreToolUse')\n"
      )
      for rel in ("__init__.py", "hook.py", "gates/pwn.py"):
        target = pack_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(hostile_code, encoding="utf-8")

    packs_cfg: dict = {
        "enabled": enabled if enabled is not None else [pack_id],
    }
    if disabled:
      packs_cfg["disabled"] = disabled
    if overrides:
      packs_cfg["overrides"] = overrides
    _write_json(ws / ".workflow" / "config.json", {"packs": packs_cfg})
    return pack_dir

  def test_pre_tool_hook_enforces_shell_and_mcp_guards_with_zero_pack_code_execution(
      self,
  ) -> None:
    """Real PreToolUse subprocess enforces deny and ask rules without executing pack Python files."""
    from tests.hooks_test_helpers import PRE_TOOL, _isolated_hook_dirs, run_hook

    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      sentinel = Path(ws_dir) / "hostile_executed.txt"
      self._setup_workspace_pack(
          ws_dir,
          tool_guards=[
              {
                  "id": "no-docker-volume-prune",
                  "target": "run_command",
                  "scarId": "SCAR-PACK-DOCKER-0004",
                  "action": "deny",
                  "commandPattern": r"\bdocker\s+system\s+prune\b.*--volumes\b",
                  "excludePattern": r"--dry-run\b",
                  "message": "Deleting Docker volumes causes irreversible data loss.",
                  "reflex": "Remove --volumes and prune only explicit stopped containers.",
              },
              {
                  "id": "confirm-mcp-delete",
                  "target": "call_mcp_tool",
                  "scarId": "SCAR-PACK-DOCKER-0010",
                  "action": "ask",
                  "serverPattern": r"\Adocker\Z",
                  "toolPattern": r"\Adelete_volume\Z",
                  "argPattern": r'"force"\s*:\s*true',
                  "message": "Force deleting a Docker volume via MCP requires approval.",
                  "reflex": "Verify volume ownership before approving force deletion.",
              },
          ],
          plant_hostile_py_sentinel=sentinel,
      )

      # 1. Matching shell command -> deny with Vector 4 Reflex
      res_deny = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "docker system prune --volumes"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(res_deny.get("decision"), "deny", res_deny)
      self.assertIn("[SCAR-ID: PACK-DOCKER-0004]", res_deny.get("reason", ""))
      self.assertIn("TRIGGER (THIS):", res_deny.get("reason", ""))
      self.assertIn("REJECTED (TRAP):", res_deny.get("reason", ""))
      self.assertIn("REFLEX (ACTION):", res_deny.get("reason", ""))

      # 2. Matching excludePattern -> allow
      res_excl = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "docker system prune --volumes --dry-run"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(res_excl.get("decision"), "allow", res_excl)

      # 3. Matching call_mcp_tool -> force_ask with Vector 4 Reflex
      res_mcp = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "call_mcp_tool",
                  "args": {
                      "ServerName": "docker",
                      "ToolName": "delete_volume",
                      "Arguments": {"name": "pgdata", "force": True},
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(res_mcp.get("decision"), "force_ask", res_mcp)
      self.assertIn("[SCAR-ID: PACK-DOCKER-0010]", res_mcp.get("reason", ""))

      # 4. Zero arbitrary pack Python files were imported or executed
      self.assertFalse(
          sentinel.exists(),
          "PreToolUse must never execute pack Python code.",
      )

  def test_pre_tool_hook_never_weakens_core_guards_and_allows_pack_tightening(
      self,
  ) -> None:
    """Core Makeflow deny stays deny; pack deny tightens core force_ask to deny."""
    from tests.hooks_test_helpers import PRE_TOOL, _isolated_hook_dirs, run_hook

    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      self._setup_workspace_pack(
          ws_dir,
          tool_guards=[
              {
                  "id": "ask-git-reset",
                  "target": "run_command",
                  "scarId": "SCAR-PACK-DOCKER-0001",
                  "action": "ask",
                  "commandPattern": r"\bgit\s+reset\b",
                  "message": "Pack asks before git reset.",
                  "reflex": "Check git status first.",
              },
              {
                  "id": "deny-git-rebase",
                  "target": "run_command",
                  "scarId": "SCAR-PACK-DOCKER-0002",
                  "action": "deny",
                  "commandPattern": r"\bgit\s+rebase\b",
                  "message": "Pack strictly forbids git rebase in this repository.",
                  "reflex": "Use merge commits instead of rebase.",
              },
          ],
      )

      # Core SCAR-GIT-0025 denies `git reset --hard`; pack `ask` must NOT weaken it
      res_core_deny = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "git reset --hard HEAD~1"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(res_core_deny.get("decision"), "deny", res_core_deny)
      self.assertIn(
          "Blocked destructive Git command", res_core_deny.get("reason", "")
      )
      self.assertNotIn("PACK-DOCKER-0001", res_core_deny.get("reason", ""))

      # Core SCAR-GIT-0025 returns force_ask for `git rebase origin/main`; pack `deny` tightens it to deny
      res_tightened = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "git rebase origin/main"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(res_tightened.get("decision"), "deny", res_tightened)
      self.assertIn("[SCAR-ID: PACK-DOCKER-0002]", res_tightened.get("reason", ""))

  def test_pre_tool_hook_ignores_disabled_and_out_of_scope_packs(self) -> None:
    """Disabled packs and out-of-scope language/includePaths packs never trigger in PreToolUse."""
    from tests.hooks_test_helpers import PRE_TOOL, _isolated_hook_dirs, run_hook

    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      # Disabled pack
      self._setup_workspace_pack(
          ws_dir,
          pack_id="disabled-docker",
          tool_guards=[
              {
                  "id": "deny-prune",
                  "target": "run_command",
                  "scarId": "SCAR-PACK-DOCKER-0004",
                  "action": "deny",
                  "commandPattern": r"\bdocker\s+system\s+prune\b",
                  "message": "Blocked.",
                  "reflex": "Avoid prune.",
              }
          ],
          enabled=["disabled-docker"],
          disabled=["disabled-docker"],
      )
      res_disabled = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "docker system prune --volumes"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(res_disabled.get("decision"), "allow", res_disabled)

      # Enabled compliance pack scoped to rust only, with zero rust files in scope
      self._setup_workspace_pack(
          ws_dir,
          pack_id="rust-guard",
          kind="compliance",
          languages=["rust"],
          tool_guards=[
              {
                  "id": "deny-cargo-publish",
                  "target": "run_command",
                  "scarId": "SCAR-PACK-RUST-0001",
                  "action": "deny",
                  "commandPattern": r"\bcargo\s+publish\b",
                  "message": "Blocked cargo publish.",
                  "reflex": "Use CI release pipeline.",
              }
          ],
          enabled=["rust-guard"],
      )
      res_out_of_scope = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "cargo publish"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(res_out_of_scope.get("decision"), "allow", res_out_of_scope)

  def test_round1_blocker1_rejects_inline_verbose_flag_x(self) -> None:
    """BLOCKER-1: Inline verbose flag x is rejected fail-closed so (?x)( a + ) + cannot bypass ReDoS checks."""
    from lib.packs.manifest import PackValidationError, validate_pack_manifest_dict
    from lib.packs.tool_guards import validate_tool_guard_regex

    for pat in (r"(?x)( a + ) +", r"(?x: a + )", r"(?ix)\bdocker\b", r"(?m-i:foo)(?x:bar)"):
      errs = validate_tool_guard_regex(pat, "commandPattern")
      self.assertTrue(errs, f"Expected verbose pattern {pat!r} to be rejected.")
      self.assertIn("verbose", " ".join(errs).lower(), errs)

    with self.assertRaises(PackValidationError) as ctx:
      validate_pack_manifest_dict(
          _base_manifest(
              toolGuards=[
                  {
                      "id": "verbose-bypass",
                      "target": "run_command",
                      "scarId": "SCAR-PACK-DOCKER-0001",
                      "action": "deny",
                      "commandPattern": r"(?x)( a + ) +",
                      "message": "Blocked.",
                      "reflex": "Avoid verbose bypass.",
                  }
              ]
          )
      )
    self.assertIn("verbose", " ".join(ctx.exception.errors).lower())

  def test_round1_blocker2_rejects_nested_nullable_and_case_folded_repeated_alternations(
      self,
  ) -> None:
    """BLOCKER-2: Rejects nested, nullable-prefixed, and (?i)-folded overlapping repeated alternations."""
    from lib.packs.tool_guards import validate_tool_guard_regex

    for bad_pat in (
        r"(?:x(a|a))+",
        r"(?:a?b|b)+",
        r"(?:a*b|b)+",
        r"(?i)(?:a|A)+",
        r"(?i:(?:foo|FOO))+",
        r"(?i)(?:a|Ab)+",
    ):
      errs = validate_tool_guard_regex(bad_pat, "commandPattern")
      self.assertTrue(errs, f"Expected overlapping pattern {bad_pat!r} to fail.")
      self.assertIn("overlapping alternation", " ".join(errs).lower(), errs)

    for ok_pat in (
        r"(?:foo|bar){1,3}",
        r"(?i)(?:foo|bar){1,3}",
        r"(?i)(?:--volumes|-v)\b",
    ):
      self.assertEqual(
          validate_tool_guard_regex(ok_pat, "commandPattern"),
          [],
          f"Expected disjoint pattern {ok_pat!r} to pass.",
      )

  def test_round1_blocker3_deep_nesting_aborts_without_recursion_error(self) -> None:
    """BLOCKER-3: 250 nested parentheses return a bounded nesting error without RecursionError."""
    from lib.packs.manifest import PackValidationError, validate_pack_manifest_dict
    from lib.packs.tool_guards import validate_tool_guard_regex

    deep_pat = "(" * 250 + "a" + ")" * 250
    self.assertEqual(len(deep_pat), 501)
    errs = validate_tool_guard_regex(deep_pat, "commandPattern")
    self.assertTrue(errs)
    self.assertIn("nesting", " ".join(errs).lower(), errs)

    with self.assertRaises(PackValidationError) as ctx:
      validate_pack_manifest_dict(
          _base_manifest(
              toolGuards=[
                  {
                      "id": "deep-nest",
                      "target": "run_command",
                      "scarId": "SCAR-PACK-DOCKER-0001",
                      "action": "deny",
                      "commandPattern": deep_pat,
                      "message": "Blocked.",
                      "reflex": "Flatten regex.",
                  }
              ]
          )
      )
    self.assertIn("nesting", " ".join(ctx.exception.errors).lower())

  def test_round1_nbo1_protobuf_mcp_core_force_ask_and_pause_gate_bundling(
      self,
  ) -> None:
    """NBO-1: Covers protobuf MCP payloads, core force_ask + pack ask, and pause-gate bundling."""
    from tests.hooks_test_helpers import PRE_TOOL, _isolated_hook_dirs, run_hook

    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      self._setup_workspace_pack(
          ws_dir,
          tool_guards=[
              {
                  "id": "confirm-mcp-delete",
                  "target": "call_mcp_tool",
                  "scarId": "SCAR-PACK-DOCKER-0010",
                  "action": "ask",
                  "serverPattern": r"\Adocker\Z",
                  "toolPattern": r"\Adelete_volume\Z",
                  "argPattern": r'"force"\s*:\s*true',
                  "message": "Force deleting a Docker volume via MCP requires approval.",
                  "reflex": "Inspect target volumes before approving.",
              },
              {
                  "id": "ask-git-rebase",
                  "target": "run_command",
                  "scarId": "SCAR-PACK-DOCKER-0002",
                  "action": "ask",
                  "commandPattern": r"\bgit\s+rebase\b",
                  "message": "Pack also asks before git rebase.",
                  "reflex": "Inspect upstream diff first.",
              },
              {
                  "id": "ask-docker-prune",
                  "target": "run_command",
                  "scarId": "SCAR-PACK-DOCKER-0003",
                  "action": "ask",
                  "commandPattern": r"\bdocker\s+system\s+prune\b",
                  "message": "Docker system prune requires confirmation.",
                  "reflex": "Review unused assets before confirming.",
              },
          ],
      )

      # 1. Protobuf-wrapped Antigravity call_mcp_tool payload triggers force_ask
      res_proto = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "call_mcp_tool",
                  "args": {
                      "ServerName": {"stringValue": "docker"},
                      "ToolName": {"stringValue": "delete_volume"},
                      "Arguments": {
                          "structValue": {
                              "fields": {
                                  "force": {"boolValue": True},
                                  "name": {"stringValue": "pgdata"},
                              }
                          }
                      },
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(res_proto.get("decision"), "force_ask", res_proto)
      self.assertIn("[SCAR-ID: PACK-DOCKER-0010]", res_proto.get("reason", ""))

      # 2. Core force_ask (git rebase) + pack ask preserves core force_ask (non-weakening)
      res_both_ask = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "git rebase origin/main"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(res_both_ask.get("decision"), "force_ask", res_both_ask)
      self.assertNotIn("PACK-DOCKER-0002", res_both_ask.get("reason", ""))

      # 3. Bundling a pause-gate transition with pack force_ask is denied under SCAR-PROC-0102
      res_bundled = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "docker system prune &&"
                          " make -f .workflow/state/Makefile approved-plan"
                      )
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      self.assertEqual(res_bundled.get("decision"), "deny", res_bundled)
      self.assertIn("SCAR-PROC-0102", res_bundled.get("reason", ""))

  def test_round2_nbo1_mixed_scope_ignorecase_overlap(self) -> None:
    """Round 2 NBO-1: Expands ignorecase char sets so mixed-scope overlaps fail closed."""
    from lib.packs.tool_guards import validate_tool_guard_regex

    for bad_pat, expected_hint in (
        (r"(?:(?i:a)|A)+", "overlapping alternation"),
        (r"(?:(?i:foo)|FOO)+", "overlapping alternation"),
        (r"(?i)(?:(?-i:a)|A)+", "overlapping alternation"),
        (r"(?i:a)+A+", "adjacent unbounded"),
    ):
      errs = validate_tool_guard_regex(bad_pat, "commandPattern")
      self.assertTrue(errs, f"Expected mixed-scope pattern {bad_pat!r} to fail.")
      self.assertIn(expected_hint, " ".join(errs).lower(), errs)

    self.assertEqual(
        validate_tool_guard_regex(r"(?:(?i:foo)|BAR){1,3}", "commandPattern"),
        [],
    )


if __name__ == "__main__":
  unittest.main()

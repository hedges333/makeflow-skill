#!/usr/bin/env python3
"""Hermetic unit tests for GH-680 core Scar Pack manifest, config, discovery, stacking, and scoping."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)


def _write_json(path: Path, data: object) -> None:
  """Writes JSON payload with UTF-8 encoding, creating parent directories."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _make_valid_pack(
    pack_dir: Path,
    *,
    pack_id: str = "sample-c-pack",
    name: str = "Sample C Pack",
    kind: str = "compliance",
    version: str = "1.2.3",
    languages: object = ("c",),
    license_id: str = "MIT",
    extra_manifest: dict | None = None,
    create_rules: bool = False,
    create_rubric: bool = False,
    create_gate_script: str | None = None,
) -> Path:
  """Creates a hermetic pack directory fixture inside a TemporaryDirectory."""
  pack_dir.mkdir(parents=True, exist_ok=True)
  manifest: dict = {
      "id": pack_id,
      "name": name,
      "kind": kind,
      "version": version,
      "languages": list(languages) if isinstance(languages, (list, tuple)) else languages,
      "license": license_id,
  }
  if create_rules:
    (pack_dir / "rules").mkdir(parents=True, exist_ok=True)
    manifest["rulesDir"] = "rules"
  if create_rubric:
    (pack_dir / "critic_rubric.md").write_text("# Critic Rubric\n", encoding="utf-8")
    manifest["criticRubric"] = "critic_rubric.md"
  if create_gate_script:
    gate_path = pack_dir / create_gate_script
    gate_path.parent.mkdir(parents=True, exist_ok=True)
    gate_path.write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
  if extra_manifest:
    manifest.update(extra_manifest)
  _write_json(pack_dir / "pack.json", manifest)
  return pack_dir


class TestPackManifestSchema(unittest.TestCase):
  """Verifies pack.json schema validation, containment guards, and SHA-256 digest (GH-680)."""

  def test_loads_full_valid_manifest_with_normalized_languages_and_sha256(self) -> None:
    """Valid pack.json with all optional subsystems parses into frozen PackManifest with stable SHA-256."""
    from lib.packs.manifest import (
        PackManifest,
        compute_manifest_sha256,
        load_pack_manifest,
    )

    with tempfile.TemporaryDirectory() as tmp:
      pack_dir = _make_valid_pack(
          Path(tmp) / "embedded-pack",
          pack_id="power-of-ten-c",
          name="Power of 10 Embedded C",
          kind="compliance",
          version="2.0.1-rc.1+build.4",
          languages=["C", "c++", "rs"],
          license_id="Proprietary",
          create_rules=True,
          create_rubric=True,
          create_gate_script="gates/check_flags.py",
          extra_manifest={
              "description": "Strict flight software constraints.",
              "gates": [
                  {
                      "id": "compiler-warnings",
                      "command": "python3 gates/check_flags.py",
                      "script": "gates/check_flags.py",
                      "languages": ["c", "c++"],
                      "description": "Enforce -Wall -Werror.",
                      "timeoutSeconds": 45,
                  }
              ],
              "waiverPolicy": {
                  "allowed": True,
                  "requireRationale": True,
                  "requireApprover": True,
                  "maxDurationDays": 90,
                  "nonWaivableRules": ["p10-no-recursion"],
              },
              "watchlist": {
                  "upstream_repos": [
                      {
                          "repo": "nasa/jpl-c-spec",
                          "last_reviewed_tag": "v2.0.0",
                          "last_reviewed_commit": "0123456789abcdef",
                          "branch": "main",
                      }
                  ],
                  "upstream_docs": [
                      {
                          "url": "https://example.org/spec/power-of-ten.html",
                          "etag": "\"abc123\"",
                          "last_modified": "2026-01-15T00:00:00Z",
                          "content_sha256": "a" * 64,
                      }
                  ],
                  "tested_versions": {"gcc": ">=12.0 <15.0"},
                  "last_verified_at": "2026-12-20T10:30:00Z",
                  "review_cadence_days": 30,
                  "smoke_probes": [
                      {
                          "id": "gcc-version",
                          "binary": "gcc",
                          "args": ["--version"],
                          "expect_exit_code": 0,
                          "expect_stdout_regex": r"gcc\s+\d+",
                      }
                  ],
              },
          },
      )

      manifest = load_pack_manifest(pack_dir)
      self.assertIsInstance(manifest, PackManifest)
      self.assertEqual(manifest.id, "power-of-ten-c")
      self.assertEqual(manifest.name, "Power of 10 Embedded C")
      self.assertEqual(manifest.kind, "compliance")
      self.assertEqual(manifest.version, "2.0.1-rc.1+build.4")
      self.assertEqual(manifest.languages, ("c", "cpp", "rust"))
      self.assertEqual(manifest.license, "Proprietary")
      self.assertEqual(manifest.rules_dir, "rules")
      self.assertEqual(manifest.critic_rubric, "critic_rubric.md")
      self.assertEqual(len(manifest.gates), 1)
      self.assertEqual(manifest.gates[0].id, "compiler-warnings")
      self.assertEqual(manifest.gates[0].languages, ("c", "cpp"))
      self.assertEqual(manifest.gates[0].timeout_seconds, 45.0)
      self.assertIsNotNone(manifest.waiver_policy)
      assert manifest.waiver_policy is not None
      self.assertEqual(manifest.waiver_policy.max_duration_days, 90)
      self.assertEqual(manifest.waiver_policy.non_waivable_rules, ("p10-no-recursion",))
      self.assertIsNotNone(manifest.watchlist)
      assert manifest.watchlist is not None
      self.assertEqual(manifest.watchlist.review_cadence_days, 30)
      self.assertEqual(manifest.watchlist.upstream_repos[0].repo, "nasa/jpl-c-spec")
      self.assertEqual(manifest.watchlist.upstream_docs[0].url, "https://example.org/spec/power-of-ten.html")
      self.assertEqual(manifest.watchlist.smoke_probes[0].id, "gcc-version")
      self.assertEqual(len(manifest.manifest_sha256), 64)

      # Canonical JSON SHA-256 is invariant to whitespace and key ordering.
      raw = json.loads((pack_dir / "pack.json").read_text(encoding="utf-8"))
      reordered = dict(reversed(list(raw.items())))
      self.assertEqual(manifest.manifest_sha256, compute_manifest_sha256(reordered))
      mutated = dict(raw)
      mutated["version"] = "2.0.2"
      self.assertNotEqual(manifest.manifest_sha256, compute_manifest_sha256(mutated))

  def test_loads_minimal_manifest_for_all_valid_kinds(self) -> None:
    """Minimal pack.json accepts compliance, application_mcp, and domain kinds."""
    from lib.packs.manifest import load_pack_manifest

    with tempfile.TemporaryDirectory() as tmp:
      for kind in ("compliance", "application_mcp", "domain"):
        pack_dir = _make_valid_pack(
            Path(tmp) / f"pack-{kind}",
            pack_id=f"pack-{kind.replace('_', '-')}",
            kind=kind,
            languages=["universal"],
            license_id="GPL-3.0-only",
        )
        manifest = load_pack_manifest(pack_dir)
        self.assertEqual(manifest.kind, kind)
        self.assertEqual(manifest.languages, ("universal",))
        self.assertIsNone(manifest.rules_dir)
        self.assertIsNone(manifest.critic_rubric)
        self.assertEqual(manifest.gates, ())
        self.assertIsNone(manifest.waiver_policy)
        self.assertIsNone(manifest.watchlist)

  def test_rejects_missing_or_invalid_required_metadata(self) -> None:
    """Missing pack.json, missing required keys, invalid kind/version/id/languages fail fast."""
    from lib.packs.manifest import PackValidationError, load_pack_manifest

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      with self.assertRaisesRegex(PackValidationError, "pack.json"):
        load_pack_manifest(root / "missing-dir")

      bad_json = root / "bad-json"
      bad_json.mkdir()
      (bad_json / "pack.json").write_text("{invalid", encoding="utf-8")
      with self.assertRaisesRegex(PackValidationError, "JSON"):
        load_pack_manifest(bad_json)

      # Trailing newline must not bypass regex allowlist (SCAR-LANG-PYTHON-REGEX-0001).
      newline_id = _make_valid_pack(root / "nl-id", pack_id="valid-id\n")
      with self.assertRaisesRegex(PackValidationError, "id"):
        load_pack_manifest(newline_id)

      bad_kind = _make_valid_pack(root / "bad-kind", kind="security")
      with self.assertRaisesRegex(PackValidationError, "kind"):
        load_pack_manifest(bad_kind)

      bad_ver = _make_valid_pack(root / "bad-ver", version="1.2\n")
      with self.assertRaisesRegex(PackValidationError, "version"):
        load_pack_manifest(bad_ver)

      empty_langs = _make_valid_pack(root / "empty-langs", languages=[])
      with self.assertRaisesRegex(PackValidationError, "languages"):
        load_pack_manifest(empty_langs)

      unknown_lang = _make_valid_pack(root / "bad-lang", languages=["brainfuck99"])
      with self.assertRaisesRegex(PackValidationError, "brainfuck99"):
        load_pack_manifest(unknown_lang)

      empty_license = _make_valid_pack(root / "bad-lic", license_id="   ")
      with self.assertRaisesRegex(PackValidationError, "license"):
        load_pack_manifest(empty_license)

  def test_rejects_missing_or_escaping_subsystem_paths(self) -> None:
    """rulesDir, criticRubric, and gate script paths must exist and stay within pack root."""
    from lib.packs.manifest import PackValidationError, load_pack_manifest

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      outside_file = root / "secret.md"
      outside_file.write_text("outside", encoding="utf-8")

      escape_rules = _make_valid_pack(
          root / "escape-rules",
          extra_manifest={"rulesDir": "../outside"},
      )
      with self.assertRaisesRegex(PackValidationError, "rulesDir"):
        load_pack_manifest(escape_rules)

      missing_rules = _make_valid_pack(
          root / "missing-rules",
          extra_manifest={"rulesDir": "rules"},
      )
      with self.assertRaisesRegex(PackValidationError, "rulesDir"):
        load_pack_manifest(missing_rules)

      missing_rubric = _make_valid_pack(
          root / "missing-rubric",
          extra_manifest={"criticRubric": "critic_rubric.md"},
      )
      with self.assertRaisesRegex(PackValidationError, "criticRubric"):
        load_pack_manifest(missing_rubric)

      symlink_pack = _make_valid_pack(
          root / "symlink-rubric",
          extra_manifest={"criticRubric": "rubric_link.md"},
      )
      os.symlink(outside_file, symlink_pack / "rubric_link.md")
      with self.assertRaisesRegex(PackValidationError, "criticRubric"):
        load_pack_manifest(symlink_pack)

      escape_gate = _make_valid_pack(
          root / "escape-gate",
          extra_manifest={
              "gates": [
                  {
                      "id": "bad-gate",
                      "command": "python3 ../secret.md",
                      "script": "../secret.md",
                  }
              ]
          },
      )
      with self.assertRaisesRegex(PackValidationError, "script"):
        load_pack_manifest(escape_gate)

  def test_rejects_invalid_gates_waiver_and_watchlist_entries(self) -> None:
    """Malformed gates, waiverPolicy, and watchlist URLs, repos, dates, or probes fail fast."""
    from lib.packs.manifest import PackValidationError, load_pack_manifest

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)

      dup_gates = _make_valid_pack(
          root / "dup-gates",
          extra_manifest={
              "gates": [
                  {"id": "lint", "command": "echo a"},
                  {"id": "lint", "command": "echo b"},
              ]
          },
      )
      with self.assertRaisesRegex(PackValidationError, "duplicate"):
        load_pack_manifest(dup_gates)

      bool_waiver = _make_valid_pack(
          root / "bool-waiver",
          extra_manifest={"waiverPolicy": {"allowed": True, "maxDurationDays": True}},
      )
      with self.assertRaisesRegex(PackValidationError, "maxDurationDays"):
        load_pack_manifest(bool_waiver)

      bad_url = _make_valid_pack(
          root / "bad-url",
          extra_manifest={
              "watchlist": {
                  "upstream_docs": [{"url": "file:///etc/passwd"}],
              }
          },
      )
      with self.assertRaisesRegex(PackValidationError, "url"):
        load_pack_manifest(bad_url)

      bad_repo = _make_valid_pack(
          root / "bad-repo",
          extra_manifest={
              "watchlist": {
                  "upstream_repos": [{"repo": "not-a-slug"}],
              }
          },
      )
      with self.assertRaisesRegex(PackValidationError, "repo"):
        load_pack_manifest(bad_repo)

      bad_cadence = _make_valid_pack(
          root / "bad-cadence",
          extra_manifest={"watchlist": {"review_cadence_days": True}},
      )
      with self.assertRaisesRegex(PackValidationError, "review_cadence_days"):
        load_pack_manifest(bad_cadence)

      bad_date = _make_valid_pack(
          root / "bad-date",
          extra_manifest={"watchlist": {"last_verified_at": "not-a-date"}},
      )
      with self.assertRaisesRegex(PackValidationError, "last_verified_at"):
        load_pack_manifest(bad_date)

      bad_probe_regex = _make_valid_pack(
          root / "bad-probe",
          extra_manifest={
              "watchlist": {
                  "smoke_probes": [
                      {
                          "id": "probe-1",
                          "binary": "python3",
                          "args": ["--version"],
                          "expect_stdout_regex": "[unclosed",
                      }
                  ]
              }
          },
      )
      with self.assertRaisesRegex(PackValidationError, "expect_stdout_regex"):
        load_pack_manifest(bad_probe_regex)

      # BLOCKER-3: smoke_probes.binary must reject traversal, absolute paths, whitespace, and NUL bytes.
      for bad_binary in ("../../bin/evil", "/bin/sh", "gcc --flag", "bad\x00bin"):
        bad_bin_pack = _make_valid_pack(
            root / f"bad-bin-{abs(hash(bad_binary))}",
            extra_manifest={
                "watchlist": {
                    "smoke_probes": [
                        {"id": "probe-bin", "binary": bad_binary, "args": []}
                    ]
                }
            },
        )
        with self.assertRaisesRegex(PackValidationError, "binary"):
          load_pack_manifest(bad_bin_pack)

      # NBO-2: embedded NUL bytes in manifest relative paths raise PackValidationError, not ValueError.
      nul_path_pack = _make_valid_pack(
          root / "nul-rules",
          extra_manifest={"rulesDir": "rules\x00evil"},
      )
      with self.assertRaisesRegex(PackValidationError, "rulesDir"):
        load_pack_manifest(nul_path_pack)


class TestPacksConfigCascade(unittest.TestCase):
  """Verifies packs config schema, cascade, env overrides, and expand_pack_path (GH-680)."""

  def test_defaults_and_example_parity_for_packs_block(self) -> None:
    """default_config.json, config.json.example, and DEFAULT_WORKFLOW_CONFIG share canonical packs defaults."""
    from lib.config import DEFAULT_PACKS_CONFIG, DEFAULT_WORKFLOW_CONFIG, load_default_config

    expected = {
        "enabled": [],
        "disabled": [],
        "paths": [],
        "enforcement": "advisory",
        "gateEnvAllowlist": [],
        "overrides": {},
    }
    self.assertEqual(DEFAULT_PACKS_CONFIG, expected)
    self.assertEqual(DEFAULT_WORKFLOW_CONFIG["packs"], expected)
    disk_default = load_default_config(plugin_root=_REPO_ROOT)
    self.assertEqual(
        {k: v for k, v in disk_default["packs"].items() if not k.startswith("$comment")},
        expected,
    )
    example_path = Path(_REPO_ROOT) / ".workflow" / "config.json.example"
    example_data = json.loads(example_path.read_text(encoding="utf-8"))
    example_packs = {
        k: (
            {ok: ov for ok, ov in v.items() if not ok.startswith("$comment")}
            if isinstance(v, dict)
            else v
        )
        for k, v in example_data["packs"].items()
        if not k.startswith("$comment")
    }
    self.assertEqual(example_packs, expected)

  def test_expand_pack_path_supports_project_root_agent_data_plugin_root_and_tilde(self) -> None:
    """expand_pack_path resolves {project_root}, {workspace}, {agent_data}, {plugin_root}, ~, relative, and abs paths."""
    from lib.config import AgentPathRegistry, PathContext, expand_pack_path

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "repo"
      home = root / "home"
      plugin = root / "plugin"
      ws.mkdir()
      home.mkdir()
      plugin.mkdir()
      ctx = PathContext(
          workspace_dir=str(ws),
          agent="gemini",
          home_dir=str(home),
          plugin_root=str(plugin),
      )
      profile = AgentPathRegistry(home_dir=str(home)).get_profile("gemini")

      self.assertEqual(
          expand_pack_path("{project_root}/submodules/corp-pack", context=ctx),
          os.path.abspath(str(ws / "submodules" / "corp-pack")),
      )
      self.assertEqual(
          expand_pack_path("{workspace}/vendor/pack", context=ctx),
          os.path.abspath(str(ws / "vendor" / "pack")),
      )
      self.assertEqual(
          expand_pack_path("{agent_data}/packs/personal", context=ctx),
          os.path.abspath(os.path.join(profile.plugin_data_dir, "packs", "personal")),
      )
      self.assertEqual(
          expand_pack_path("{plugin_root}/packs/bundled", context=ctx),
          os.path.abspath(str(plugin / "packs" / "bundled")),
      )
      self.assertEqual(
          expand_pack_path("~/shared/packs/team", context=ctx),
          os.path.abspath(str(home / "shared" / "packs" / "team")),
      )
      self.assertEqual(
          expand_pack_path("relative/pack", context=ctx),
          os.path.abspath(str(ws / "relative" / "pack")),
      )
      self.assertIsNone(
          expand_pack_path("{project_root}/pack", context=PathContext(home_dir=str(home)))
      )

  def test_cascades_user_global_project_local_and_env_overrides(self) -> None:
    """packs.* cascades across global, project, and env layers with deterministic union order and overrides."""
    from lib.config import AgentPathRegistry, PathContext, WorkflowConfigLoader

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "repo"
      home = root / "home"
      ws.mkdir()
      home.mkdir()

      profile = AgentPathRegistry(home_dir=str(home)).get_profile("gemini")
      _write_json(
          Path(profile.global_config_path),
          {
              "packs": {
                  "enabled": ["global-c", "shared-pack"],
                  "disabled": ["legacy-pack"],
                  "paths": ["~/global-packs/company"],
                  "enforcement": "advisory",
                  "overrides": {
                      "global-c": {
                          "enforcement": "strict",
                          "includePaths": ["src/**"],
                      },
                      "shared-pack": {
                          "enforcement": "advisory",
                          "includePaths": ["lib/**"],
                      },
                  },
              }
          },
      )
      _write_json(
          ws / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["proj-rust", "shared-pack"],
                  "disabled": ["global-c"],
                  "paths": ["{project_root}/submodules/flight-pack"],
                  "enforcement": "strict",
                  "overrides": {
                      "shared-pack": {
                          "enforcement": "strict",
                      },
                      "power-of-ten-c": {
                          "$comment": "Restrict to firmware subtree",
                          "enforcement": "strict",
                          "includePaths": ["firmware/**", "drivers/*.c"],
                      },
                  },
              }
          },
      )

      ctx = PathContext(
          workspace_dir=str(ws),
          agent="gemini",
          home_dir=str(home),
          plugin_root=_REPO_ROOT,
      )
      env = {
          "MAKEFILE_WORKFLOW_PACKS_ENABLED": "env-pack,proj-rust",
          "MAKEFILE_WORKFLOW_PACKS_DISABLED": "env-disabled",
          "MAKEFILE_WORKFLOW_PACKS_PATHS": "/opt/env-pack",
          "MAKEFILE_WORKFLOW_PACKS_ENFORCEMENT": "advisory",
      }
      loader = WorkflowConfigLoader(context=ctx, env=env)
      resolved = loader.resolve_workflow_config()
      packs = resolved["packs"]

      # Precedence order: env > project-local > user-global, deduplicated preserving first occurrence.
      self.assertEqual(
          packs["enabled"],
          ["env-pack", "proj-rust", "shared-pack", "global-c"],
      )
      self.assertEqual(
          packs["disabled"],
          ["env-disabled", "global-c", "legacy-pack"],
      )
      self.assertEqual(
          packs["paths"],
          [
              "/opt/env-pack",
              "{project_root}/submodules/flight-pack",
              "~/global-packs/company",
          ],
      )
      self.assertEqual(packs["enforcement"], "advisory")
      self.assertEqual(
          packs["overrides"]["shared-pack"],
          {"enforcement": "strict", "includePaths": ["lib/**"]},
      )
      self.assertEqual(
          packs["overrides"]["power-of-ten-c"],
          {"enforcement": "strict", "includePaths": ["firmware/**", "drivers/*.c"]},
      )
      self.assertNotIn("$comment", packs["overrides"]["power-of-ten-c"])
      self.assertIn("MAKEFILE_WORKFLOW_PACKS_ENFORCEMENT=advisory", resolved["envOverrides"])

      hook_cfg, hook_source = loader.get_workflow_config([str(ws)])
      self.assertEqual(hook_cfg["packs"], packs)
      self.assertIsNotNone(hook_source)
      assert hook_source is not None
      self.assertIn("MAKEFILE_WORKFLOW_PACKS_ENABLED", hook_source)


class TestPackDiscoveryAndStacking(unittest.TestCase):
  """Verifies opt-in pack discovery, precedence stacking, suppression, and fast no-op (GH-680)."""

  def test_fast_noop_when_zero_packs_configured_even_if_packs_installed(self) -> None:
    """Installed packs stay inactive until explicitly opted in; empty config takes fast no-op path."""
    from lib.config import PathContext
    from lib.packs.discovery import discover_installed_packs, resolve_stacked_packs

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "repo"
      home = root / "home"
      plugin = root / "plugin"
      _make_valid_pack(ws / ".workflow" / "packs" / "rust-pack", pack_id="rust-pack", languages=["rust"])
      _make_valid_pack(plugin / "packs" / "c-pack", pack_id="c-pack", languages=["c"])
      ctx = PathContext(
          workspace_dir=str(ws),
          agent="gemini",
          home_dir=str(home),
          plugin_root=str(plugin),
      )

      installed = discover_installed_packs(context=ctx)
      self.assertEqual([p.manifest.id for p in installed], ["rust-pack", "c-pack"])

      result = resolve_stacked_packs(context=ctx, env={})
      self.assertTrue(result.is_noop)
      self.assertEqual(result.stacked_packs, ())
      self.assertEqual(result.disabled_packs, ())

  def test_precedence_stacking_dedup_suppression_and_overrides(self) -> None:
    """Stacks ticket_packs.json > packs.paths > packs.enabled, subtracts packs.disabled, applies overrides."""
    from lib.config import AgentPathRegistry, PathContext
    from lib.packs.discovery import resolve_stacked_packs

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "repo"
      home = root / "home"
      plugin = root / "plugin"
      state_dir = ws / ".workflow" / "state"
      state_dir.mkdir(parents=True)
      profile = AgentPathRegistry(home_dir=str(home)).get_profile("gemini")

      # Same pack ID in bundled vs project: project wins for packs.enabled resolution.
      _make_valid_pack(
          plugin / "packs" / "shared-c",
          pack_id="shared-c",
          version="1.0.0",
          languages=["c"],
      )
      _make_valid_pack(
          ws / ".workflow" / "packs" / "shared-c",
          pack_id="shared-c",
          version="2.0.0",
          languages=["c"],
      )
      _make_valid_pack(
          Path(profile.plugin_data_dir) / "packs" / "user-rust",
          pack_id="user-rust",
          version="1.1.0",
          languages=["rust"],
      )
      _make_valid_pack(
          ws / "submodules" / "corp-cpp",
          pack_id="corp-cpp",
          version="3.0.0",
          languages=["cpp"],
      )
      _make_valid_pack(
          ws / "submodules" / "ticket-only",
          pack_id="ticket-only",
          version="0.9.0",
          languages=["universal"],
      )
      # Higher-precedence path version of shared-c (should shadow enabled shared-c).
      _make_valid_pack(
          ws / "submodules" / "shared-c-override",
          pack_id="shared-c",
          version="2.5.0",
          languages=["c"],
      )

      _write_json(
          ws / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["shared-c", "user-rust", "missing-but-disabled"],
                  "disabled": ["missing-but-disabled"],
                  "paths": [
                      "{project_root}/submodules/corp-cpp",
                      "{project_root}/submodules/shared-c-override",
                  ],
                  "enforcement": "advisory",
                  "overrides": {
                      "corp-cpp": {
                          "enforcement": "strict",
                          "includePaths": ["engine/**"],
                      },
                  },
              }
          },
      )
      _write_json(
          state_dir / "ticket_packs.json",
          {
              "paths": ["{project_root}/submodules/ticket-only"],
              "overrides": {
                  "ticket-only": {
                      "enforcement": "strict",
                  }
              },
          },
      )

      ctx = PathContext(
          workspace_dir=str(ws),
          agent="gemini",
          home_dir=str(home),
          plugin_root=str(plugin),
      )
      result = resolve_stacked_packs(state_dir=str(state_dir), context=ctx, env={})
      self.assertFalse(result.is_noop)
      self.assertEqual(
          [p.manifest.id for p in result.stacked_packs],
          ["ticket-only", "corp-cpp", "shared-c", "user-rust"],
      )
      by_id = {p.manifest.id: p for p in result.stacked_packs}
      self.assertEqual(by_id["ticket-only"].source, "ticket")
      self.assertEqual(by_id["ticket-only"].enforcement, "strict")
      self.assertEqual(by_id["corp-cpp"].source, "path")
      self.assertEqual(by_id["corp-cpp"].enforcement, "strict")
      self.assertEqual(by_id["corp-cpp"].include_paths, ("engine/**",))
      # packs.paths version 2.5.0 shadowed packs.enabled version 2.0.0.
      self.assertEqual(by_id["shared-c"].source, "path")
      self.assertEqual(by_id["shared-c"].manifest.version, "2.5.0")
      self.assertEqual(by_id["user-rust"].source, "enabled")
      self.assertEqual(by_id["user-rust"].enforcement, "advisory")
      self.assertEqual(result.disabled_packs, ("missing-but-disabled",))

  def test_fails_fast_on_unknown_pack_id_missing_path_or_malformed_ticket_packs(self) -> None:
    """Unknown active pack IDs, missing packs.paths, and invalid ticket_packs.json raise PackValidationError."""
    from lib.config import PathContext
    from lib.packs.discovery import resolve_stacked_packs
    from lib.packs.manifest import PackValidationError

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "repo"
      home = root / "home"
      plugin = root / "plugin"
      ws.mkdir()
      home.mkdir()
      plugin.mkdir()
      ctx = PathContext(
          workspace_dir=str(ws),
          agent="gemini",
          home_dir=str(home),
          plugin_root=str(plugin),
      )

      _write_json(ws / ".workflow" / "config.json", {"packs": {"enabled": ["nonexistent-pack"]}})
      with self.assertRaisesRegex(PackValidationError, "nonexistent-pack"):
        resolve_stacked_packs(context=ctx, env={})

      _write_json(ws / ".workflow" / "config.json", {"packs": {"paths": ["{project_root}/missing-dir"]}})
      with self.assertRaisesRegex(PackValidationError, "missing-dir"):
        resolve_stacked_packs(context=ctx, env={})

      _write_json(ws / ".workflow" / "config.json", {"packs": {}})
      state_dir = ws / ".workflow" / "state"
      state_dir.mkdir(parents=True)
      (state_dir / "ticket_packs.json").write_text("{bad json", encoding="utf-8")
      with self.assertRaisesRegex(PackValidationError, "ticket_packs.json"):
        resolve_stacked_packs(state_dir=str(state_dir), context=ctx, env={})

  def test_rejects_traversal_and_nul_pack_ids_and_isolates_unrelated_broken_packs(self) -> None:
    """BLOCKER-1 and NBO-1: malformed pack IDs fail fast before path joining; unrelated broken packs stay isolated."""
    from lib.config import AgentPathRegistry, PathContext
    from lib.packs.discovery import resolve_stacked_packs
    from lib.packs.manifest import PackValidationError

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "repo"
      home = root / "home"
      plugin = root / "plugin"
      ws.mkdir()
      home.mkdir()
      plugin.mkdir()
      # External valid pack outside discovery roots must never be read via traversal or absolute ID.
      outside = _make_valid_pack(root / "outside-pack", pack_id="outside-pack", languages=["c"])
      profile = AgentPathRegistry(home_dir=str(home)).get_profile("gemini")
      # Unrelated broken unconfigured pack inside user_global packs root (NBO-1).
      broken_dir = Path(profile.plugin_data_dir) / "packs" / "broken-unrelated"
      broken_dir.mkdir(parents=True)
      (broken_dir / "pack.json").write_text("{broken json", encoding="utf-8")
      # Valid pack whose directory name differs from its manifest id.
      _make_valid_pack(
          ws / ".workflow" / "packs" / "custom-folder-name",
          pack_id="aliased-pack",
          languages=["python"],
      )
      ctx = PathContext(
          workspace_dir=str(ws),
          agent="gemini",
          home_dir=str(home),
          plugin_root=str(plugin),
      )

      for bad_id in ("../../outside-pack", str(outside), "bad\x00id"):
        _write_json(ws / ".workflow" / "config.json", {"packs": {"enabled": [bad_id]}})
        with self.assertRaisesRegex(PackValidationError, "Invalid Scar Pack ID"):
          resolve_stacked_packs(context=ctx, env={})

      # Resolving valid aliased-pack ignores broken-unrelated pack (NBO-1).
      _write_json(ws / ".workflow" / "config.json", {"packs": {"enabled": ["aliased-pack"]}})
      res = resolve_stacked_packs(context=ctx, env={})
      self.assertEqual([p.manifest.id for p in res.stacked_packs], ["aliased-pack"])

      # Unknown pack ID reports unknown ID instead of crashing on broken-unrelated pack.
      _write_json(ws / ".workflow" / "config.json", {"packs": {"enabled": ["still-missing"]}})
      with self.assertRaisesRegex(PackValidationError, "Unknown Scar Pack ID 'still-missing'"):
        resolve_stacked_packs(context=ctx, env={})


class TestPolyglotTicketScopingAndTarget15Gate(unittest.TestCase):
  """Verifies polyglot ticket-scoped activation, glob intersection, diff/plan collection, and T15 gate (GH-680)."""

  def test_detect_languages_and_recursive_include_globs(self) -> None:
    """detect_languages_from_file_paths and match_include_glob handle polyglot paths and ** globs."""
    from lib.packs.scoping import detect_languages_from_file_paths, match_include_glob

    langs = detect_languages_from_file_paths([
        "crates/engine/src/lib.rs",
        "firmware/drivers/spi.c",
        "firmware/include/spi.h",
        "src/render.cpp",
        "scripts/check.ps1",
        "game/player.gd",
        "Dockerfile",
        "README.md",
    ])
    self.assertEqual(
        langs,
        ("c", "cpp", "dockerfile", "gdscript", "powershell", "rust"),
    )

    self.assertTrue(match_include_glob("firmware/main.c", "firmware/**"))
    self.assertTrue(match_include_glob("firmware/drivers/spi/bus.c", "firmware/**"))
    self.assertFalse(match_include_glob("firmware2/main.c", "firmware/**"))
    self.assertFalse(match_include_glob("tools/main.c", "firmware/**"))
    self.assertTrue(match_include_glob("./firmware/a.h", "**/*.h"))
    self.assertTrue(match_include_glob("drivers/adc.c", "drivers/*.c"))
    self.assertFalse(match_include_glob("drivers/sub/adc.c", "drivers/*.c"))
    # BLOCKER-4: bracket expressions must never match '/' and malformed ranges must not raise re.error.
    self.assertTrue(match_include_glob("src/ayb.c", "src/a[!x]b.c"))
    self.assertFalse(match_include_glob("src/a/b.c", "src/a[!x]b.c"))
    self.assertFalse(match_include_glob("src/a/b.c", "src/a[/-z]b.c"))
    self.assertFalse(match_include_glob("src/foo/bar.c", "src/[z-a]/*.c"))

  def test_polyglot_ticket_scoping_ignores_untouched_repo_languages_and_intersects_globs(self) -> None:
    """Only packs matching ticket files (intersected with includePaths) activate; others record skip reasons."""
    from lib.config import PathContext
    from lib.packs.scoping import resolve_active_packs

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "repo"
      home = root / "home"
      plugin = root / "plugin"
      # Untouched files in repo must NEVER activate packs.
      (ws / "untouched" / "legacy.cpp").parent.mkdir(parents=True)
      (ws / "untouched" / "legacy.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")

      _make_valid_pack(ws / ".workflow" / "packs" / "rust-api", pack_id="rust-api", languages=["rust"])
      _make_valid_pack(ws / ".workflow" / "packs" / "cpp-core", pack_id="cpp-core", languages=["cpp"])
      _make_valid_pack(ws / ".workflow" / "packs" / "p10-c", pack_id="p10-c", languages=["c"])
      _make_valid_pack(ws / ".workflow" / "packs" / "org-universal", pack_id="org-universal", languages=["universal"])

      _write_json(
          ws / ".workflow" / "config.json",
          {
              "packs": {
                  "enabled": ["rust-api", "cpp-core", "p10-c", "org-universal", "suppressed-pack"],
                  "disabled": ["suppressed-pack"],
                  "enforcement": "advisory",
                  "overrides": {
                      "p10-c": {
                          "enforcement": "strict",
                          "includePaths": ["firmware/**"],
                      }
                  },
              }
          },
      )
      ctx = PathContext(
          workspace_dir=str(ws),
          agent="gemini",
          home_dir=str(home),
          plugin_root=str(plugin),
      )

      # Case 1: Rust-only ticket activates rust-api + org-universal, skips cpp-core and p10-c.
      rust_res = resolve_active_packs(
          ticket_files=["crates/core/src/lib.rs"],
          context=ctx,
          env={},
      )
      self.assertFalse(rust_res.is_noop)
      self.assertEqual([p.id for p in rust_res.active_packs], ["rust-api", "org-universal"])
      skipped_by_id = {p.id: p for p in rust_res.skipped_packs}
      self.assertEqual(skipped_by_id["cpp-core"].reason_code, "language_mismatch")
      self.assertEqual(skipped_by_id["p10-c"].reason_code, "include_paths_unmatched")
      self.assertEqual(skipped_by_id["suppressed-pack"].reason_code, "disabled")
      serialized = rust_res.to_dict()
      self.assertEqual([p["id"] for p in serialized["activePacks"]], ["rust-api", "org-universal"])
      self.assertEqual(len(serialized["skippedPacks"]), 3)

      # Case 2: Disjoint includePaths match (firmware/README.md) + C file outside (tools/helper.c) MUST NOT activate p10-c.
      disjoint_res = resolve_active_packs(
          ticket_files=["firmware/README.md", "tools/helper.c"],
          context=ctx,
          env={},
      )
      disjoint_skipped = {p.id: p for p in disjoint_res.skipped_packs}
      self.assertNotIn("p10-c", [p.id for p in disjoint_res.active_packs])
      self.assertEqual(disjoint_skipped["p10-c"].reason_code, "language_mismatch")

      # Case 3: C file inside firmware/** activates p10-c in strict mode with matched file.
      fw_res = resolve_active_packs(
          ticket_files=["firmware/drivers/adc.c"],
          context=ctx,
          env={},
      )
      active_by_id = {p.id: p for p in fw_res.active_packs}
      self.assertIn("p10-c", active_by_id)
      self.assertEqual(active_by_id["p10-c"].enforcement, "strict")
      self.assertEqual(active_by_id["p10-c"].matched_files, ("firmware/drivers/adc.c",))
      self.assertEqual(active_by_id["p10-c"].matched_languages, ("c",))

      # Case 4: Empty ticket file list skips all packs with no_ticket_files.
      empty_res = resolve_active_packs(ticket_files=[], context=ctx, env={})
      self.assertEqual(empty_res.active_packs, ())
      empty_skipped = {p.id: p for p in empty_res.skipped_packs}
      self.assertEqual(empty_skipped["rust-api"].reason_code, "no_ticket_files")
      self.assertEqual(empty_skipped["org-universal"].reason_code, "no_ticket_files")

  def test_collect_ticket_scope_files_from_plan_and_git_diff(self) -> None:
    """collect_ticket_scope_files reads planned files from 20_plan.md and changed files from Git diff."""
    import subprocess
    from lib.packs.scoping import collect_ticket_scope_files

    with tempfile.TemporaryDirectory() as tmp:
      ws = Path(tmp) / "repo"
      state_dir = ws / ".workflow" / "state"
      state_dir.mkdir(parents=True)

      # Phase 'plan' extracts Section 3 planned files and ignores Untouched Files.
      plan_text = (
          "# Target 20 Implementation Plan: GH-680\n\n"
          "## 3. Target Subprojects, Planned File Edits, and Layer Posture\n\n"
          "### Specific Edits to Existing Files\n"
          "- `crates/app/src/main.rs`: Update parser.\n\n"
          "### New Files to Create\n"
          "- `crates/app/src/pack.rs`: Add pack support.\n\n"
          "### Untouched Files and Scope Quarantine\n"
          "- `cpp/untouched.cpp`: Do not touch.\n"
      )
      (state_dir / "20_plan.md").write_text(plan_text, encoding="utf-8")
      planned = collect_ticket_scope_files(
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          phase="plan",
      )
      self.assertEqual(planned, ("crates/app/src/main.rs", "crates/app/src/pack.rs"))

      # Phase 'diff' collects only changed/untracked Git files, never untouched tracked files.
      git_env = {
          **os.environ,
          "GIT_CONFIG_GLOBAL": "/dev/null",
          "GIT_CONFIG_NOSYSTEM": "1",
          "GIT_AUTHOR_NAME": "Test",
          "GIT_AUTHOR_EMAIL": "test@example.com",
          "GIT_COMMITTER_NAME": "Test",
          "GIT_COMMITTER_EMAIL": "test@example.com",
      }
      subprocess.run(["git", "init", "-b", "main"], cwd=ws, env=git_env, check=True, capture_output=True)
      (ws / "untouched.cpp").write_text("int x = 0;\n", encoding="utf-8")
      (ws / "tracked.rs").write_text("fn a() {}\n", encoding="utf-8")
      subprocess.run(["git", "add", "untouched.cpp", "tracked.rs"], cwd=ws, env=git_env, check=True, capture_output=True)
      subprocess.run(["git", "commit", "-m", "init"], cwd=ws, env=git_env, check=True, capture_output=True)

      # Modify tracked.rs and add an untracked firmware/boot.c file.
      (ws / "tracked.rs").write_text("fn a() { let _ = 1; }\n", encoding="utf-8")
      (ws / "firmware").mkdir()
      (ws / "firmware" / "boot.c").write_text("void boot(void) {}\n", encoding="utf-8")
      diff_files = collect_ticket_scope_files(
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          phase="diff",
      )
      self.assertEqual(diff_files, ("firmware/boot.c", "tracked.rs"))
      self.assertNotIn("untouched.cpp", diff_files)

      # NBO-3: clean-tree committed feature-branch diff against main.
      # NBO-5: non-ASCII UTF-8 filenames stay unquoted even when repo core.quotepath=true.
      subprocess.run(["git", "config", "core.quotepath", "true"], cwd=ws, env=git_env, check=True, capture_output=True)
      unicode_rel = "firmware/caf\u00e9_sensor.c"
      (ws / "firmware" / "caf\u00e9_sensor.c").write_text("void cafe(void) {}\n", encoding="utf-8")
      subprocess.run(["git", "checkout", "-b", "feat/branch-test"], cwd=ws, env=git_env, check=True, capture_output=True)
      subprocess.run(["git", "add", "firmware/boot.c", unicode_rel, "tracked.rs"], cwd=ws, env=git_env, check=True, capture_output=True)
      subprocess.run(["git", "commit", "-m", "feat commit"], cwd=ws, env=git_env, check=True, capture_output=True)
      branch_diff_files = collect_ticket_scope_files(
          workspace_dir=str(ws),
          state_dir=str(state_dir),
          phase="diff",
          base_ref="main",
      )
      self.assertEqual(branch_diff_files, ("firmware/boot.c", unicode_rel, "tracked.rs"))
      self.assertNotIn("untouched.cpp", branch_diff_files)

  def test_target15_state_machine_validates_configured_packs_and_noops_when_unconfigured(self) -> None:
    """T10 -> T15 and T15 -> T20 fail fast on invalid packs and no-op hermetically when unconfigured."""
    from lib.gates.state_machine import advance_workflow_target_outcome

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "repo"
      home = root / "home"
      home.mkdir()
      state_dir = ws / ".workflow" / "state"
      state_dir.mkdir(parents=True)
      _write_json(
          state_dir / "10_ticket.json",
          {
              "ticket_id": "GH-680",
              "title": "Test Pack Gate",
              "url": "https://example.invalid/680",
              "branch": "feat/680-test",
          },
      )

      # BLOCKER-2: isolate HOME and clear MAKEFILE_WORKFLOW_PACKS_* for strict hermeticity.
      isolated_env = {
          k: v
          for k, v in os.environ.items()
          if not k.startswith("MAKEFILE_WORKFLOW_PACKS_")
      }
      isolated_env["HOME"] = str(home)
      isolated_env["MAKEFLOW_AGENT"] = "gemini"

      with mock.patch.dict(os.environ, isolated_env, clear=True):
        # 1. Zero packs configured -> fast no-op succeeds.
        noop_outcome = advance_workflow_target_outcome(
            "T10", "T15", workspace_dir=str(ws), state_dir=str(state_dir)
        )
        self.assertTrue(noop_outcome.ok, noop_outcome.message)

        # 2. Invalid configured pack -> fails closed at T10 -> T15 with PACK_MANIFEST_VALIDATION_FAILED.
        _write_json(
            ws / ".workflow" / "config.json",
            {"packs": {"enabled": ["unknown-missing-pack"]}},
        )
        bad_outcome = advance_workflow_target_outcome(
            "T10", "T15", workspace_dir=str(ws), state_dir=str(state_dir)
        )
        self.assertFalse(bad_outcome.ok)
        self.assertIsNotNone(bad_outcome.failure)
        assert bad_outcome.failure is not None
        self.assertEqual(bad_outcome.failure.code, "PACK_MANIFEST_VALIDATION_FAILED")
        self.assertIn("unknown-missing-pack", bad_outcome.message)

        # 3. Valid configured pack -> passes cleanly.
        _make_valid_pack(
            ws / ".workflow" / "packs" / "valid-pack",
            pack_id="valid-pack",
            languages=["python"],
        )
        _write_json(
            ws / ".workflow" / "config.json",
            {"packs": {"enabled": ["valid-pack"]}},
        )
        good_outcome = advance_workflow_target_outcome(
            "T10", "T15", workspace_dir=str(ws), state_dir=str(state_dir)
        )
        self.assertTrue(good_outcome.ok, good_outcome.message)

        # 4. NBO-3: Invalid ticket_packs.json fails closed on T15 -> T20 transition.
        _write_json(
            state_dir / "15_archaeology_receipt.json",
            {
                "ticket_id": "GH-680",
                "hosting_mode": "PURE_GIT",
                "subprojects": ["."],
                "belnap_facts": [
                    {"claim": "ok", "truth_state": "ESTABLISHED", "evidence": "test"}
                ],
                "testing_strategy": {
                    "failure_mechanism": "none",
                    "burden_balance": "fast",
                    "scenarios": ["Given x when y then z"],
                },
                "consulted_references": ["skills/makeflow/SKILL.md"],
                "applicable_scars": [],
            },
        )
        (state_dir / "ticket_packs.json").write_text("{bad json", encoding="utf-8")
        t15_t20_bad = advance_workflow_target_outcome(
            "T15", "T20", workspace_dir=str(ws), state_dir=str(state_dir)
        )
        self.assertFalse(t15_t20_bad.ok)
        self.assertIsNotNone(t15_t20_bad.failure)
        assert t15_t20_bad.failure is not None
        self.assertEqual(t15_t20_bad.failure.code, "PACK_MANIFEST_VALIDATION_FAILED")
        self.assertIn("ticket_packs.json", t15_t20_bad.message)


class TestPacksGateEnvAllowlistConfigAndDiscovery(unittest.TestCase):
  """Verifies packs.gateEnvAllowlist config cascade, per-pack overrides, and ticket_packs.json validation (GH-703)."""

  def test_gate_env_allowlist_cascades_filters_invalid_and_merges_per_pack_overrides(
      self,
  ) -> None:
    """packs.gateEnvAllowlist unions env > project > global, filters wildcards/Make vars, and merges per-pack overrides."""
    from lib.config import (
        PACKS_GATE_ENV_ALLOWLIST_ENV_VAR,
        AgentPathRegistry,
        PathContext,
        WorkflowConfigLoader,
    )
    from lib.packs.scoping import resolve_active_packs

    self.assertEqual(
        PACKS_GATE_ENV_ALLOWLIST_ENV_VAR,
        "MAKEFILE_WORKFLOW_PACKS_GATE_ENV_ALLOWLIST",
    )

    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      ws = root / "repo"
      home = root / "home"
      plugin = root / "plugin"
      state_dir = ws / ".workflow" / "state"
      ws.mkdir()
      home.mkdir()
      plugin.mkdir()
      state_dir.mkdir(parents=True)

      _make_valid_pack(
          ws / ".workflow" / "packs" / "pack-a",
          pack_id="pack-a",
          languages=["python"],
      )
      _make_valid_pack(
          ws / ".workflow" / "packs" / "pack-b",
          pack_id="pack-b",
          languages=["python"],
      )

      profile = AgentPathRegistry(home_dir=str(home)).get_profile("gemini")
      _write_json(
          Path(profile.global_config_path),
          {
              "packs": {
                  "enabled": ["pack-a", "pack-b"],
                  "gateEnvAllowlist": ["GLOBAL_FLAG", "*", "MAKEFLAGS", "SHARED_FLAG"],
                  "overrides": {
                      "pack-a": {
                          "gateEnvAllowlist": ["PACK_A_GLOBAL", "AWS_*"],
                      }
                  },
              }
          },
      )
      _write_json(
          ws / ".workflow" / "config.json",
          {
              "packs": {
                  "gateEnvAllowlist": ["PROJ_FLAG", "SHARED_FLAG", "BAD=NAME", "TICKET"],
                  "overrides": {
                      "pack-a": {
                          "gateEnvAllowlist": ["PACK_A_PROJ", "MAKELEVEL"],
                      }
                  },
              }
          },
      )
      _write_json(
          state_dir / "ticket_packs.json",
          {
              "gateEnvAllowlist": ["TICKET_GLOBAL_FLAG"],
              "overrides": {
                  "pack-b": {
                      "gateEnvAllowlist": ["PACK_B_TICKET"],
                  }
              },
          },
      )

      ctx = PathContext(
          workspace_dir=str(ws),
          agent="gemini",
          home_dir=str(home),
          plugin_root=str(plugin),
      )
      env = {
          "MAKEFILE_WORKFLOW_PACKS_GATE_ENV_ALLOWLIST": "ENV_FLAG,PROJ_FLAG,*,MAKEFLAGS"
      }
      loader = WorkflowConfigLoader(context=ctx, env=env)
      resolved = loader.resolve_workflow_config()
      packs_cfg = resolved["packs"]

      self.assertEqual(
          packs_cfg["gateEnvAllowlist"],
          ["ENV_FLAG", "PROJ_FLAG", "SHARED_FLAG", "GLOBAL_FLAG"],
      )
      self.assertEqual(
          packs_cfg["overrides"]["pack-a"],
          {"gateEnvAllowlist": ["PACK_A_PROJ"]},
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_PACKS_GATE_ENV_ALLOWLIST=ENV_FLAG,PROJ_FLAG",
          resolved["envOverrides"],
      )
      hook_cfg, hook_source = loader.get_workflow_config([str(ws)])
      self.assertEqual(hook_cfg["packs"], packs_cfg)
      self.assertIsNotNone(hook_source)
      assert hook_source is not None
      self.assertIn("MAKEFILE_WORKFLOW_PACKS_GATE_ENV_ALLOWLIST", hook_source)

      activation = resolve_active_packs(
          ticket_files=["src/app.py"],
          state_dir=str(state_dir),
          context=ctx,
          env=env,
      )
      by_id = {ap.id: ap for ap in activation.active_packs}
      self.assertEqual(
          by_id["pack-a"].gate_env_allowlist,
          (
              "ENV_FLAG",
              "PROJ_FLAG",
              "SHARED_FLAG",
              "GLOBAL_FLAG",
              "TICKET_GLOBAL_FLAG",
              "PACK_A_PROJ",
          ),
      )
      self.assertEqual(
          by_id["pack-b"].gate_env_allowlist,
          (
              "ENV_FLAG",
              "PROJ_FLAG",
              "SHARED_FLAG",
              "GLOBAL_FLAG",
              "TICKET_GLOBAL_FLAG",
              "PACK_B_TICKET",
          ),
      )
      self.assertIn("gateEnvAllowlist", by_id["pack-a"].to_dict())

  def test_ticket_packs_rejects_invalid_wildcard_or_make_recursion_gate_env_names(
      self,
  ) -> None:
    """load_ticket_packs fails closed on wildcards, malformed names, or Make recursion vars in gateEnvAllowlist."""
    from lib.packs.discovery import load_ticket_packs
    from lib.packs.manifest import PackValidationError

    invalid_payloads = [
        {"gateEnvAllowlist": "NOT_A_LIST"},
        {"gateEnvAllowlist": ["*"]},
        {"gateEnvAllowlist": ["AWS_*"]},
        {"gateEnvAllowlist": ["BAD=NAME"]},
        {"gateEnvAllowlist": ["MAKEFLAGS"]},
        {"gateEnvAllowlist": ["TICKET"]},
        {"overrides": {"p1": {"gateEnvAllowlist": ["1BAD"]}}},
        {"overrides": {"p1": {"gateEnvAllowlist": ["NUL\x00BYTE"]}}},
        {"overrides": {"p1": {"gateEnvAllowlist": ["MFLAGS"]}}},
    ]
    for payload in invalid_payloads:
      with self.subTest(payload=payload):
        with tempfile.TemporaryDirectory() as tmp:
          state_dir = Path(tmp) / "state"
          state_dir.mkdir()
          _write_json(state_dir / "ticket_packs.json", payload)
          with self.assertRaises(PackValidationError):
            load_ticket_packs(state_dir)


if __name__ == "__main__":
  unittest.main()

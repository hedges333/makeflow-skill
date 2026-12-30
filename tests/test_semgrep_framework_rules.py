"""Hermetic unit and offline fixture tests for framework-scoped Semgrep rules (GH-883)."""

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

from tests.semgrep_test_helpers import (
    _write_executable,
    _write_text,
    make_host_lock_module_hooks,
)

setUpModule, tearDownModule = make_host_lock_module_hooks()


def _valid_framework_rule_yaml(
    scar_id: str = "SCAR-FW-REACT-SEC-0001",
    *,
    languages: str = "[javascript, typescript]",
    license_id: str = "MIT",
) -> str:
  """Builds a minimal valid MIT Semgrep YAML rule for a framework scar."""
  return (
      "rules:\n"
      f"  - id: {scar_id}\n"
      f"    languages: {languages}\n"
      "    severity: ERROR\n"
      f"    message: '{scar_id}: unsafe framework pattern.'\n"
      "    pattern: eval(...)\n"
      "    metadata:\n"
      f"      scar_id: {scar_id}\n"
      f"      license: {license_id}\n"
      "      author: makeflow\n"
      "      category: SEC\n"
  )


class TestFrameworkSemgrepRuleValidation(unittest.TestCase):
  """Slice 1: Canonical rules/frameworks/<fw>/ layout, MIT licensing, and parent language checks (GH-883)."""

  def test_allowed_semgrep_languages_for_framework_maps_parent_languages(
      self,
  ) -> None:
    """Expands FRAMEWORK_PARENT_LANGUAGES aliases and rejects unknown framework keys."""
    from lib.guards.semgrep_rules import allowed_semgrep_languages_for_framework

    react_langs = allowed_semgrep_languages_for_framework("react")
    self.assertEqual(react_langs, ("javascript", "js", "ts", "typescript"))

    fastapi_langs = allowed_semgrep_languages_for_framework("fastapi")
    self.assertEqual(fastapi_langs, ("py", "python"))

    with self.assertRaisesRegex(ValueError, "Unsupported framework"):
      allowed_semgrep_languages_for_framework("unknownfw")

  def test_validate_semgrep_rules_accepts_framework_layout_and_skips_fixtures(
      self,
  ) -> None:
    """Accepts MIT rules under frameworks/<fw>/, enforces parity, and ignores fixture subdirectories."""
    from lib.guards.semgrep_rules import (
        detect_yaml_parser,
        validate_semgrep_rules,
    )

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(
          tmp_dir, "skills", "makeflow", "data", "rules"
      )
      rule_rel = (
          "skills/makeflow/data/rules/frameworks/react/"
          "SCAR-FW-REACT-SEC-0001.yaml"
      )
      _write_text(
          os.path.join(tmp_dir, rule_rel),
          _valid_framework_rule_yaml("SCAR-FW-REACT-SEC-0001"),
      )
      # Non-rule YAML inside fixtures/ and tests/ must be skipped cleanly.
      _write_text(
          os.path.join(rules_dir, "frameworks", "react", "fixtures", "sample.yaml"),
          "not_a_semgrep_rule: [1, 2, 3]\n",
      )
      _write_text(
          os.path.join(rules_dir, "frameworks", "react", "tests", "case.yml"),
          "invalid: : yaml:\n",
      )

      known_scars = {
          "SCAR-FW-REACT-SEC-0001": {
              "id": "SCAR-FW-REACT-SEC-0001",
              "frameworks": ["react"],
              "lifecycle": "hybrid",
              "enforced_by": f"semgrep:{rule_rel}",
          },
      }
      result = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars=known_scars,
      )
      self.assertTrue(result.ok, result.errors)
      self.assertEqual(len(result.rules), 1)
      summary = result.rules[0]
      self.assertEqual(summary.scar_id, "SCAR-FW-REACT-SEC-0001")
      self.assertEqual(summary.framework, "react")
      self.assertEqual(summary.language_dir, "frameworks/react")
      self.assertEqual(summary.languages, ("javascript", "typescript"))
      self.assertEqual(summary.license, "MIT")

  def test_validate_semgrep_rules_rejects_invalid_framework_parent_lang_license_and_stem(
      self,
  ) -> None:
    """Rejects unknown frameworks, non-parent languages, non-MIT licenses, stem mismatches, and missing scar files."""
    from lib.guards.semgrep_rules import (
        detect_yaml_parser,
        validate_semgrep_rules,
    )

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    # 1. Unknown framework directory.
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      _write_text(
          os.path.join(
              rules_dir, "frameworks", "bogusfw", "SCAR-FW-BOGUSFW-SEC-0001.yaml"
          ),
          _valid_framework_rule_yaml("SCAR-FW-BOGUSFW-SEC-0001"),
      )
      res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars={
              "SCAR-FW-BOGUSFW-SEC-0001": {
                  "id": "SCAR-FW-BOGUSFW-SEC-0001",
                  "frameworks": ["bogusfw"],
                  "lifecycle": "active",
                  "enforced_by": None,
              }
          },
      )
      self.assertFalse(res.ok)
      self.assertTrue(
          any("unsupported framework" in err.lower() and "bogusfw" in err for err in res.errors),
          res.errors,
      )

    # 2. Language outside FRAMEWORK_PARENT_LANGUAGES (python inside react rule).
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      _write_text(
          os.path.join(
              rules_dir, "frameworks", "react", "SCAR-FW-REACT-SEC-0001.yaml"
          ),
          _valid_framework_rule_yaml(
              "SCAR-FW-REACT-SEC-0001",
              languages="[javascript, python]",
          ),
      )
      res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars={
              "SCAR-FW-REACT-SEC-0001": {
                  "id": "SCAR-FW-REACT-SEC-0001",
                  "frameworks": ["react"],
                  "lifecycle": "active",
                  "enforced_by": None,
              }
          },
      )
      self.assertFalse(res.ok)
      self.assertTrue(
          any("python" in err and "react" in err.lower() for err in res.errors),
          res.errors,
      )

    # 3. Non-MIT license in framework rule.
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      _write_text(
          os.path.join(
              rules_dir, "frameworks", "react", "SCAR-FW-REACT-SEC-0001.yaml"
          ),
          _valid_framework_rule_yaml(
              "SCAR-FW-REACT-SEC-0001",
              license_id="Apache-2.0",
          ),
      )
      res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars={
              "SCAR-FW-REACT-SEC-0001": {
                  "id": "SCAR-FW-REACT-SEC-0001",
                  "frameworks": ["react"],
                  "lifecycle": "active",
                  "enforced_by": None,
              }
          },
      )
      self.assertFalse(res.ok)
      self.assertTrue(
          any("mit" in err.lower() and "Apache-2.0" in err for err in res.errors),
          res.errors,
      )

    # 4. Framework stem mismatch (NEXTJS scar inside react directory).
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      _write_text(
          os.path.join(
              rules_dir, "frameworks", "react", "SCAR-FW-NEXTJS-SEC-0006.yaml"
          ),
          _valid_framework_rule_yaml("SCAR-FW-NEXTJS-SEC-0006"),
      )
      res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars={
              "SCAR-FW-NEXTJS-SEC-0006": {
                  "id": "SCAR-FW-NEXTJS-SEC-0006",
                  "frameworks": ["nextjs"],
                  "lifecycle": "active",
                  "enforced_by": None,
              }
          },
      )
      self.assertFalse(res.ok)
      self.assertTrue(
          any("nextjs" in err.lower() and "react" in err.lower() for err in res.errors),
          res.errors,
      )

    # 5. SCAR-FW-* placed directly under <lang>/ instead of frameworks/<fw>/.
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      _write_text(
          os.path.join(rules_dir, "javascript", "SCAR-FW-REACT-SEC-0001.yaml"),
          _valid_framework_rule_yaml("SCAR-FW-REACT-SEC-0001"),
      )
      res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars={
              "SCAR-FW-REACT-SEC-0001": {
                  "id": "SCAR-FW-REACT-SEC-0001",
                  "frameworks": ["react"],
                  "lifecycle": "active",
                  "enforced_by": None,
              }
          },
      )
      self.assertFalse(res.ok)
      self.assertTrue(
          any("not a canonical scar id" in err.lower() or "frameworks/" in err.lower() for err in res.errors),
          res.errors,
      )

    # 6. Bidirectional parity rejects automated framework scar whose rule file is missing.
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "skills", "makeflow", "data", "rules")
      _write_text(
          os.path.join(
              rules_dir, "frameworks", "react", "SCAR-FW-REACT-SEC-0001.yaml"
          ),
          _valid_framework_rule_yaml("SCAR-FW-REACT-SEC-0001"),
      )
      res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars={
              "SCAR-FW-REACT-SEC-0001": {
                  "id": "SCAR-FW-REACT-SEC-0001",
                  "frameworks": ["react"],
                  "lifecycle": "hybrid",
                  "enforced_by": "semgrep:skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-SEC-0001.yaml",
              },
              "SCAR-FW-REACT-ASYNC-0003": {
                  "id": "SCAR-FW-REACT-ASYNC-0003",
                  "frameworks": ["react"],
                  "lifecycle": "automated",
                  "enforced_by": "semgrep:skills/makeflow/data/rules/frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
              },
          },
      )
      self.assertFalse(res.ok)
      self.assertTrue(
          any("SCAR-FW-REACT-ASYNC-0003" in err and "not found" in err.lower() for err in res.errors),
          res.errors,
      )

    # 7. Scar JSON with empty frameworks list fails closed (NBO-2).
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      _write_text(
          os.path.join(
              rules_dir, "frameworks", "react", "SCAR-FW-REACT-SEC-0001.yaml"
          ),
          _valid_framework_rule_yaml("SCAR-FW-REACT-SEC-0001"),
      )
      res = validate_semgrep_rules(
          rules_dir=rules_dir,
          repo_root=tmp_dir,
          known_scars={
              "SCAR-FW-REACT-SEC-0001": {
                  "id": "SCAR-FW-REACT-SEC-0001",
                  "frameworks": [],
                  "lifecycle": "active",
                  "enforced_by": None,
              }
          },
      )
      self.assertFalse(res.ok)
      self.assertTrue(
          any("frameworks" in err.lower() and "react" in err.lower() for err in res.errors),
          res.errors,
      )

  def test_validate_single_semgrep_rule_file_accepts_canonical_framework_scar_id(
      self,
  ) -> None:
    """validate_single_semgrep_rule_file accepts canonical SCAR-FW-* IDs when allow_tier_scar_ids=False."""
    from lib.guards.semgrep_rules import (
        detect_yaml_parser,
        validate_single_semgrep_rule_file,
    )

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with tempfile.TemporaryDirectory() as tmp_dir:
      rule_file = os.path.join(tmp_dir, "SCAR-FW-REACT-SEC-0001.yaml")
      _write_text(rule_file, _valid_framework_rule_yaml("SCAR-FW-REACT-SEC-0001"))
      res = validate_single_semgrep_rule_file(
          rule_file,
          expected_language="typescript",
          require_mit_license=True,
          allow_tier_scar_ids=False,
      )
      self.assertTrue(res.ok, res.errors)
      self.assertEqual(len(res.rules), 1)
      self.assertEqual(res.rules[0].scar_id, "SCAR-FW-REACT-SEC-0001")


class TestFrameworkSemgrepScopingAndCli(unittest.TestCase):
  """Slice 2: Deterministic stack_detect scoping, --frameworks override, and diagnostics (GH-883)."""

  def _make_stub_semgrep(self, bin_path: str, log_path: str) -> str:
    """Writes an offline stub semgrep executable that logs argv and returns zero findings."""
    return _write_executable(
        bin_path,
        (
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"with open({log_path!r}, 'a', encoding='utf-8') as fh:\n"
            "  fh.write(json.dumps({'argv': sys.argv[1:]}) + '\\n')\n"
            "print(json.dumps({'results': [], 'errors': []}))\n"
            "sys.exit(0)\n"
        ),
    )

  def test_detect_repo_frameworks_supports_git_and_non_git_directories(
      self,
  ) -> None:
    """Detects react and nextjs from manifests in both non-Git and Git repositories without false positives."""
    from lib.guards.semgrep_guard import detect_repo_frameworks

    with tempfile.TemporaryDirectory() as plain_dir:
      _write_text(
          os.path.join(plain_dir, "package.json"),
          '{"dependencies": {"lodash": "^4.17.21"}}\n',
      )
      _write_text(os.path.join(plain_dir, "src", "index.js"), "export const x = 1;\n")
      self.assertEqual(detect_repo_frameworks(plain_dir), ())

    with tempfile.TemporaryDirectory() as react_dir:
      _write_text(
          os.path.join(react_dir, "package.json"),
          '{"dependencies": {"react": "^19.0.0"}}\n',
      )
      _write_text(os.path.join(react_dir, "src", "App.tsx"), "export const App = () => null;\n")
      self.assertEqual(detect_repo_frameworks(react_dir), ("react",))

    with tempfile.TemporaryDirectory() as git_next_dir:
      subprocess.run(
          ["git", "init", "-q"],
          cwd=git_next_dir,
          check=True,
          capture_output=True,
      )
      _write_text(
          os.path.join(git_next_dir, "package.json"),
          '{"dependencies": {"next": "^15.2.0", "react": "^19.0.0"}}\n',
      )
      _write_text(os.path.join(git_next_dir, "next.config.mjs"), "export default {};\n")
      self.assertEqual(detect_repo_frameworks(git_next_dir), ("nextjs", "react"))

    # Alias-emitting stacks (node -> nodejs, actix -> actixweb) normalize and drop non-Layer-2 tools (vite) (BLOCKER-1).
    with tempfile.TemporaryDirectory() as alias_dir:
      _write_text(
          os.path.join(alias_dir, "package.json"),
          '{"dependencies": {"express": "^4.19.0"}, "devDependencies": {"vite": "^6.0.0"}}\n',
      )
      _write_text(
          os.path.join(alias_dir, "Cargo.toml"),
          '[package]\nname = "demo"\nversion = "0.1.0"\n[dependencies]\nactix-web = "4"\n',
      )
      _write_text(os.path.join(alias_dir, "src", "server.js"), "export const ok = 1;\n")
      _write_text(os.path.join(alias_dir, "src", "main.rs"), "fn main() {}\n")
      self.assertEqual(detect_repo_frameworks(alias_dir), ("actixweb", "nodejs"))

  def test_select_framework_rule_packs_scopes_strictly_and_excludes_fixtures(
      self,
  ) -> None:
    """Selects only YAML rules for active frameworks while skipping fixtures/ and tests/ subdirectories."""
    from lib.guards.semgrep_guard import select_framework_rule_packs

    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      react_rule = os.path.join(
          rules_dir, "frameworks", "react", "SCAR-FW-REACT-SEC-0001.yaml"
      )
      next_rule = os.path.join(
          rules_dir, "frameworks", "nextjs", "SCAR-FW-NEXTJS-SEC-0006.yaml"
      )
      _write_text(react_rule, _valid_framework_rule_yaml("SCAR-FW-REACT-SEC-0001"))
      _write_text(next_rule, _valid_framework_rule_yaml("SCAR-FW-NEXTJS-SEC-0006"))
      _write_text(
          os.path.join(rules_dir, "frameworks", "react", "fixtures", "ignored.yaml"),
          "not_rules: true\n",
      )
      _write_text(
          os.path.join(rules_dir, "frameworks", "react", "tests", "ignored.yml"),
          "not_rules: true\n",
      )

      self.assertEqual(select_framework_rule_packs((), rules_dir=rules_dir), ())
      selected = select_framework_rule_packs(("react",), rules_dir=rules_dir)
      self.assertEqual(selected, (os.path.abspath(react_rule),))

      # Path traversal or unknown framework keys are filtered out (NBO-1).
      _write_text(
          os.path.join(rules_dir, "python", "SCAR-LANG-PYTHON-SEC-0001.yaml"),
          _valid_framework_rule_yaml(
              "SCAR-LANG-PYTHON-SEC-0001", languages="[python]"
          ),
      )
      self.assertEqual(
          select_framework_rule_packs(("../python", "bogusfw"), rules_dir=rules_dir),
          (),
      )

  def test_run_semgrep_scan_mounts_framework_rules_strictly_and_isolates_plain_repos(
      self,
  ) -> None:
    """Zero framework rules mount on plain JS repos; matching rules mount on React/Next.js or explicit override."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.signal_trap import SignalTrap

    self.addCleanup(SignalTrap.reset_instance)
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      react_rule = os.path.join(
          rules_dir, "frameworks", "react", "SCAR-FW-REACT-SEC-0001.yaml"
      )
      next_rule = os.path.join(
          rules_dir, "frameworks", "nextjs", "SCAR-FW-NEXTJS-SEC-0006.yaml"
      )
      _write_text(react_rule, _valid_framework_rule_yaml("SCAR-FW-REACT-SEC-0001"))
      _write_text(next_rule, _valid_framework_rule_yaml("SCAR-FW-NEXTJS-SEC-0006"))
      _write_text(
          os.path.join(rules_dir, "python", "SCAR-LANG-PYTHON-SEC-0001.yaml"),
          _valid_framework_rule_yaml(
              "SCAR-LANG-PYTHON-SEC-0001", languages="[python]"
          ),
      )

      log_path = os.path.join(tmp_dir, "semgrep.jsonl")
      stub = self._make_stub_semgrep(os.path.join(tmp_dir, "bin", "semgrep"), log_path)
      lock_dir = os.path.join(tmp_dir, "locks")

      # 1. Plain JS repo -> zero framework rules mounted.
      plain_repo = os.path.join(tmp_dir, "plain_js")
      _write_text(
          os.path.join(plain_repo, "package.json"),
          '{"dependencies": {"lodash": "^4.17.21"}}\n',
      )
      _write_text(os.path.join(plain_repo, "src", "index.ts"), "export const v = 1;\n")
      plain_res = run_semgrep_scan(
          plain_repo,
          repo_root=plain_repo,
          rules_dir=rules_dir,
          semgrep_path=stub,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_dir,
      )
      self.assertEqual(plain_res.status, "NO_MATCHING_RULES", plain_res.errors)
      self.assertEqual(plain_res.frameworks, ())
      self.assertEqual(plain_res.rule_packs, ())
      self.assertEqual(plain_res.to_dict()["frameworks"], [])

      # 2. React repo -> mounts react rules only, zero nextjs rules.
      react_repo = os.path.join(tmp_dir, "react_app")
      _write_text(
          os.path.join(react_repo, "package.json"),
          '{"dependencies": {"react": "^19.0.0"}}\n',
      )
      _write_text(os.path.join(react_repo, "src", "App.tsx"), "export const App = () => null;\n")
      react_res = run_semgrep_scan(
          react_repo,
          repo_root=react_repo,
          rules_dir=rules_dir,
          semgrep_path=stub,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_dir,
      )
      self.assertEqual(react_res.status, "PASSED", react_res.errors)
      self.assertEqual(react_res.frameworks, ("react",))
      self.assertEqual(react_res.rule_packs, (os.path.abspath(react_rule),))
      self.assertEqual(react_res.to_dict()["frameworks"], ["react"])

      # 3. Monorepo with React manifest scanning only Python backend -> zero React leakage.
      _write_text(os.path.join(react_repo, "backend", "api.py"), "x = 1\n")
      py_only_res = run_semgrep_scan(
          [os.path.join(react_repo, "backend", "api.py")],
          repo_root=react_repo,
          rules_dir=rules_dir,
          semgrep_path=stub,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_dir,
      )
      self.assertEqual(py_only_res.status, "PASSED", py_only_res.errors)
      self.assertEqual(py_only_res.frameworks, ())
      self.assertFalse(
          any("frameworks" in p for p in py_only_res.rule_packs),
          py_only_res.rule_packs,
      )

      # 4. Explicit frameworks override mounts Next.js even on plain repo (alias normalized).
      override_res = run_semgrep_scan(
          plain_repo,
          repo_root=plain_repo,
          rules_dir=rules_dir,
          frameworks=("next.js",),
          semgrep_path=stub,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_dir,
      )
      self.assertEqual(override_res.status, "PASSED", override_res.errors)
      self.assertEqual(override_res.frameworks, ("nextjs",))
      self.assertEqual(override_res.rule_packs, (os.path.abspath(next_rule),))

      # 6. Alias-emitting Node.js repo auto-mounts nodejs rules cleanly (BLOCKER-1).
      node_rule = os.path.join(
          rules_dir, "frameworks", "nodejs", "SCAR-FW-NODEJS-SEC-0001.yaml"
      )
      _write_text(node_rule, _valid_framework_rule_yaml("SCAR-FW-NODEJS-SEC-0001"))
      node_repo = os.path.join(tmp_dir, "node_app")
      _write_text(
          os.path.join(node_repo, "package.json"),
          '{"dependencies": {"express": "^4.19.0"}, "devDependencies": {"vite": "^6.0.0"}}\n',
      )
      _write_text(os.path.join(node_repo, "src", "server.js"), "export const port = 3000;\n")
      node_res = run_semgrep_scan(
          node_repo,
          repo_root=node_repo,
          rules_dir=rules_dir,
          semgrep_path=stub,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_dir,
      )
      self.assertEqual(node_res.status, "PASSED", node_res.errors)
      self.assertEqual(node_res.frameworks, ("nodejs",))
      self.assertEqual(node_res.rule_packs, (os.path.abspath(node_rule),))

      # 5. Unknown explicit framework fails closed with ERROR.
      bad_res = run_semgrep_scan(
          plain_repo,
          repo_root=plain_repo,
          rules_dir=rules_dir,
          frameworks=("unknownfw",),
          semgrep_path=stub,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_dir,
      )
      self.assertEqual(bad_res.status, "ERROR")
      self.assertTrue(
          any("unknownfw" in err for err in bad_res.errors),
          bad_res.errors,
      )

  def test_semgrep_check_cli_frameworks_override_and_diagnostics(self) -> None:
    """SemgrepCheckScript supports --frameworks override and reports detected frameworks in text and JSON output."""
    from lib.guards.semgrep_guard import SemgrepCheckScript
    from lib.signal_trap import SignalTrap

    self.addCleanup(SignalTrap.reset_instance)
    with tempfile.TemporaryDirectory() as tmp_dir:
      rules_dir = os.path.join(tmp_dir, "rules")
      _write_text(
          os.path.join(
              rules_dir, "frameworks", "react", "SCAR-FW-REACT-SEC-0001.yaml"
          ),
          _valid_framework_rule_yaml("SCAR-FW-REACT-SEC-0001"),
      )
      _write_text(
          os.path.join(
              rules_dir, "frameworks", "nextjs", "SCAR-FW-NEXTJS-SEC-0006.yaml"
          ),
          _valid_framework_rule_yaml("SCAR-FW-NEXTJS-SEC-0006"),
      )
      repo = os.path.join(tmp_dir, "repo")
      _write_text(
          os.path.join(repo, "package.json"),
          '{"dependencies": {"react": "^19.0.0"}}\n',
      )
      _write_text(os.path.join(repo, "src", "App.tsx"), "export const App = () => null;\n")
      log_path = os.path.join(tmp_dir, "calls.jsonl")
      self._make_stub_semgrep(os.path.join(repo, ".venv", "bin", "semgrep"), log_path)

      env = dict(os.environ)
      env["WORKFLOW_LOCK_DIR"] = os.path.join(tmp_dir, "locks")
      env.pop("MAKEFLOW_FORCE_NO_SEMGREP", None)

      with mock.patch.dict(os.environ, env, clear=True):
        out_txt = io.StringIO()
        err_txt = io.StringIO()
        code_txt = SemgrepCheckScript().execute(
            [
                "--repo-root",
                repo,
                "--rules-dir",
                rules_dir,
                "--no-config",
            ],
            stdout=out_txt,
            stderr=err_txt,
        )
        self.assertEqual(code_txt, 0, f"{out_txt.getvalue()}\n{err_txt.getvalue()}")
        self.assertIn("frameworks: react", out_txt.getvalue())

        out_ovr = io.StringIO()
        err_ovr = io.StringIO()
        code_ovr = SemgrepCheckScript().execute(
            [
                "--repo-root",
                repo,
                "--rules-dir",
                rules_dir,
                "--no-config",
                "--frameworks",
                "react,next.js",
                "--json",
            ],
            stdout=out_ovr,
            stderr=err_ovr,
        )
        self.assertEqual(code_ovr, 0, f"{out_ovr.getvalue()}\n{err_ovr.getvalue()}")
        payload = json.loads(out_ovr.getvalue())
        self.assertEqual(payload["status"], "PASSED")
        self.assertEqual(payload["frameworks"], ["nextjs", "react"])

        out_bad = io.StringIO()
        err_bad = io.StringIO()
        code_bad = SemgrepCheckScript().execute(
            [
                "--repo-root",
                repo,
                "--rules-dir",
                rules_dir,
                "--no-config",
                "--frameworks",
                "bogusfw",
            ],
            stdout=out_bad,
            stderr=err_bad,
        )
        self.assertNotEqual(code_bad, 0)
        self.assertIn("bogusfw", err_bad.getvalue())


class TestStarterFrameworkRulesAndProseFallback(unittest.TestCase):
  """Slice 3: Bundled starter React/Next.js MIT rules, offline fixtures, and MCP prose fallback (GH-883)."""

  def test_bundled_starter_framework_rules_validate_cleanly_and_compile_offline(
      self,
  ) -> None:
    """Bundled React and Next.js rules pass validate_semgrep_rules and --validate-rules --strict."""
    from lib.guards.semgrep_guard import SemgrepCheckScript
    from lib.guards.semgrep_rules import (
        DEFAULT_RULES_DIR,
        PACK_NON_RULE_DIRS,
        detect_yaml_parser,
        discover_semgrep_rule_files,
        validate_semgrep_rules,
    )
    from lib.signal_trap import SignalTrap

    expected_rules = (
        "frameworks/react/SCAR-FW-REACT-SEC-0001.yaml",
        "frameworks/react/SCAR-FW-REACT-ASYNC-0003.yaml",
        "frameworks/nextjs/SCAR-FW-NEXTJS-SEC-0006.yaml",
        "frameworks/nextjs/SCAR-FW-NEXTJS-ERR-0001.yaml",
    )
    rel_files = {
        os.path.relpath(path, DEFAULT_RULES_DIR).replace(os.sep, "/")
        for path in discover_semgrep_rule_files(
            DEFAULT_RULES_DIR, exclude_dirs=PACK_NON_RULE_DIRS
        )
    }
    for rel_rule in expected_rules:
      self.assertIn(rel_rule, rel_files)

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")
    self.addCleanup(SignalTrap.reset_instance)

    val_res = validate_semgrep_rules(
        rules_dir=DEFAULT_RULES_DIR, repo_root=REPO_ROOT
    )
    self.assertTrue(val_res.ok, val_res.errors)

    fw_summaries = {s.scar_id: s for s in val_res.rules if s.framework}
    self.assertIn("SCAR-FW-REACT-SEC-0001", fw_summaries)
    self.assertIn("SCAR-FW-REACT-ASYNC-0003", fw_summaries)
    self.assertIn("SCAR-FW-NEXTJS-SEC-0006", fw_summaries)
    self.assertIn("SCAR-FW-NEXTJS-ERR-0001", fw_summaries)

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    exit_code = SemgrepCheckScript().execute(
        ["--repo-root", REPO_ROOT, "--validate-rules", "--strict"],
        stdout=out_buf,
        stderr=err_buf,
    )
    self.assertEqual(exit_code, 0, f"{out_buf.getvalue()}\n{err_buf.getvalue()}")
    self.assertIn("VALID", out_buf.getvalue())

  def test_offline_react_and_nextjs_starter_rules_positive_and_negative_fixtures(
      self,
  ) -> None:
    """Offline Semgrep matches positive React/Next.js fixtures, passes clean fixtures, and prevents plain-repo leakage."""
    from lib.guards.semgrep_guard import run_semgrep_scan
    from lib.guards.semgrep_rules import DEFAULT_RULES_DIR
    from lib.optional_tools import find_optional_tool
    from lib.signal_trap import SignalTrap

    live_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
    if live_semgrep is None:
      self.skipTest("semgrep not installed on host or in .venv/bin")
    self.addCleanup(SignalTrap.reset_instance)

    react_pos = os.path.join(
        DEFAULT_RULES_DIR,
        "frameworks",
        "react",
        "fixtures",
        "positive_react_traps.tsx",
    )
    react_neg = os.path.join(
        DEFAULT_RULES_DIR,
        "frameworks",
        "react",
        "fixtures",
        "negative_react_clean.tsx",
    )
    next_pos = os.path.join(
        DEFAULT_RULES_DIR,
        "frameworks",
        "nextjs",
        "fixtures",
        "positive_nextjs_traps.tsx",
    )
    next_neg = os.path.join(
        DEFAULT_RULES_DIR,
        "frameworks",
        "nextjs",
        "fixtures",
        "negative_nextjs_clean.tsx",
    )
    for fpath in (react_pos, react_neg, next_pos, next_neg):
      self.assertTrue(os.path.isfile(fpath), f"Missing fixture: {fpath}")

    with tempfile.TemporaryDirectory() as lock_tmp:
      # 1. React positive traps -> detects both React starter scars.
      r_pos = run_semgrep_scan(
          [react_pos],
          repo_root=REPO_ROOT,
          rules_dir=DEFAULT_RULES_DIR,
          frameworks=("react",),
          semgrep_path=live_semgrep,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_tmp,
      )
      self.assertEqual(r_pos.status, "VIOLATIONS", r_pos.to_dict())
      r_scars = {f.scar_id for f in r_pos.findings}
      self.assertIn("SCAR-FW-REACT-SEC-0001", r_scars)
      self.assertIn("SCAR-FW-REACT-ASYNC-0003", r_scars)
      # Both ref.current.innerHTML (line 11) and dangerouslySetInnerHTML (line 15) branches must match (NBO-3).
      react_sec_lines = sorted(
          f.line for f in r_pos.findings if f.scar_id == "SCAR-FW-REACT-SEC-0001"
      )
      self.assertEqual(react_sec_lines, [11, 15], r_pos.to_dict())

      # 2. React negative clean -> zero findings.
      r_neg = run_semgrep_scan(
          [react_neg],
          repo_root=REPO_ROOT,
          rules_dir=DEFAULT_RULES_DIR,
          frameworks=("react",),
          semgrep_path=live_semgrep,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_tmp,
      )
      self.assertEqual(r_neg.status, "PASSED", r_neg.to_dict())
      self.assertEqual(r_neg.findings, ())

      # 3. Next.js positive traps -> detects both Next.js starter scars.
      n_pos = run_semgrep_scan(
          [next_pos],
          repo_root=REPO_ROOT,
          rules_dir=DEFAULT_RULES_DIR,
          frameworks=("nextjs",),
          semgrep_path=live_semgrep,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_tmp,
      )
      self.assertEqual(n_pos.status, "VIOLATIONS", n_pos.to_dict())
      n_scars = {f.scar_id for f in n_pos.findings}
      self.assertIn("SCAR-FW-NEXTJS-SEC-0006", n_scars)
      self.assertIn("SCAR-FW-NEXTJS-ERR-0001", n_scars)

      # 4. Next.js negative clean -> zero findings.
      n_neg = run_semgrep_scan(
          [next_neg],
          repo_root=REPO_ROOT,
          rules_dir=DEFAULT_RULES_DIR,
          frameworks=("nextjs",),
          semgrep_path=live_semgrep,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_tmp,
      )
      self.assertEqual(n_neg.status, "PASSED", n_neg.to_dict())
      self.assertEqual(n_neg.findings, ())

      # 5. Plain JS/TS repo containing the exact React trap triggers zero framework findings without manifest.
      plain_repo = os.path.join(lock_tmp, "plain_ts_repo")
      with open(react_pos, "r", encoding="utf-8") as fh:
        trap_source = fh.read()
      _write_text(
          os.path.join(plain_repo, "package.json"),
          '{"dependencies": {"zod": "^3.23.0"}}\n',
      )
      _write_text(os.path.join(plain_repo, "src", "trap.tsx"), trap_source)
      plain_scan = run_semgrep_scan(
          plain_repo,
          repo_root=plain_repo,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
          include_default_tiers=False,
          include_packs=False,
          lock_dir=lock_tmp,
      )
      self.assertEqual(plain_scan.frameworks, ())
      self.assertEqual(plain_scan.findings, ())
      self.assertFalse(
          any("frameworks" in p for p in plain_scan.rule_packs),
          plain_scan.rule_packs,
      )

  def test_mcp_workflow_query_scars_keeps_automated_framework_scars_active_when_semgrep_missing(
      self,
  ) -> None:
    """Missing semgrep keeps automated SCAR-FW-* scars active as prose with warning while preserving bare-language isolation."""
    import mcp.server as mcp_server

    db_path = os.path.join(
        REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    automated_cases = (
        ("SCAR-FW-REACT-ASYNC-0003", "react", "typescript"),
        ("SCAR-FW-NEXTJS-SEC-0006", "nextjs", "typescript"),
        ("SCAR-FW-NEXTJS-ERR-0001", "nextjs", "typescript"),
    )

    with tempfile.TemporaryDirectory() as ws_with_tool:
      _write_executable(
          os.path.join(ws_with_tool, ".venv", "bin", "semgrep"),
          "#!/bin/sh\nexit 0\n",
      )
      present_env = dict(os.environ)
      present_env.pop("MAKEFLOW_FORCE_NO_SEMGREP", None)
      with mock.patch.dict(os.environ, present_env, clear=True):
        for scar_id, fw_key, lang in automated_cases:
          resp = mcp_server.handle_tools_call(
              1,
              "workflow_query_scars",
              {
                  "dbPath": db_path,
                  "workspaceDir": ws_with_tool,
                  "query": scar_id,
                  "language": lang,
                  "framework": fw_key,
                  "limit": 5,
                  "refreshLoaded": True,
              },
          )
          payload = json.loads(resp["result"]["content"][0]["text"])
          self.assertEqual(
              [s["id"] for s in payload["scars"]],
              [],
              f"Automated {scar_id} must stay omitted when semgrep is installed",
          )

        # Hybrid SCAR-FW-REACT-SEC-0001 stays visible even when semgrep is installed.
        hybrid_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": db_path,
                "workspaceDir": ws_with_tool,
                "query": "SCAR-FW-REACT-SEC-0001",
                "language": "typescript",
                "framework": "react",
                "limit": 5,
                "refreshLoaded": True,
            },
        )
        hybrid_payload = json.loads(hybrid_resp["result"]["content"][0]["text"])
        self.assertEqual(
            [s["id"] for s in hybrid_payload["scars"]],
            ["SCAR-FW-REACT-SEC-0001"],
        )

    # Missing semgrep -> all automated SCAR-FW-* scars return as prose with install warning.
    with mock.patch.dict(
        os.environ,
        {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
        clear=True,
    ):
      for scar_id, fw_key, lang in automated_cases:
        resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": db_path,
                "query": scar_id,
                "language": lang,
                "framework": fw_key,
                "limit": 5,
                "refreshLoaded": True,
            },
        )
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(
            [s["id"] for s in payload["scars"]],
            [scar_id],
            f"Missing semgrep must keep automated {scar_id} active as prose",
        )
        warnings = payload.get("warnings") or []
        self.assertTrue(
            any("semgrep" in w.lower() and "prose" in w.lower() for w in warnings),
            payload,
        )

        # Bare language query without framework filter must still exclude SCAR-FW-* rows.
        bare_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": db_path,
                "query": scar_id,
                "language": lang,
                "limit": 5,
                "refreshLoaded": True,
            },
        )
        bare_payload = json.loads(bare_resp["result"]["content"][0]["text"])
        self.assertEqual(
            [s["id"] for s in bare_payload["scars"]],
            [],
            f"Bare language query leaked automated {scar_id} under missing-semgrep fallback",
        )


if __name__ == "__main__":
  unittest.main()

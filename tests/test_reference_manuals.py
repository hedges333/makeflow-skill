#!/usr/bin/env python3
"""Hermetic unit and boundary tests for reference manual breadcrumbs (GH-416)."""

import ast
import os
import sys
import tempfile
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)


class TestReferenceManualRegistry(unittest.TestCase):
  """Tests canonical routing tables, disk existence, polyglot guides, and scar spokes (GH-416)."""

  def test_module_has_no_shebang_and_only_leaf_imports(self):
    """Verifies lib/reference_manuals.py obeys SCAR-ARCH-0005 and acyclic layer boundaries."""
    mod_path = os.path.join(_REPO_ROOT, "lib", "reference_manuals.py")
    self.assertTrue(os.path.isfile(mod_path))
    with open(mod_path, "r", encoding="utf-8") as fh:
      src = fh.read()
    self.assertFalse(src.startswith("#!"))
    tree = ast.parse(src, filename=mod_path)
    for node in ast.walk(tree):
      if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("lib."):
        self.assertEqual(
            node.module,
            "lib.config.defaults",
            f"Unexpected non-leaf import in lib/reference_manuals.py: {node.module}",
        )

  def test_all_mapped_manuals_polyglot_guides_and_scar_spokes_exist_on_disk(self):
    """Verifies every mapped manual, companion, polyglot guide, and scar spoke exists on disk."""
    from lib.reference_manuals import (
        ALL_CANONICAL_TARGETS,
        FALLBACK_PHASE_MANUAL,
        PHASE_MANUAL_BY_TARGET,
        POLYGLOT_GUIDE_BY_LANGUAGE,
        SCAR_SPOKE_BY_CATEGORY,
        TARGET_MANUAL_SPECS,
        all_canonical_manual_relpaths,
    )

    self.assertEqual(
        set(ALL_CANONICAL_TARGETS),
        {
            "T00",
            "T10",
            "T15",
            "T20",
            "T30",
            "T40",
            "T42",
            "T45",
            "T50",
            "T60",
            "T70",
            "T75",
            "T80",
            "T90",
        },
    )
    self.assertEqual(set(TARGET_MANUAL_SPECS.keys()), set(ALL_CANONICAL_TARGETS))
    self.assertEqual(set(PHASE_MANUAL_BY_TARGET.keys()), set(ALL_CANONICAL_TARGETS))
    self.assertEqual(FALLBACK_PHASE_MANUAL, "skills/makeflow/SKILL.md")

    relpaths = all_canonical_manual_relpaths()
    self.assertGreater(len(relpaths), 30)
    for rel in relpaths:
      full = os.path.join(_REPO_ROOT, rel)
      self.assertTrue(
          os.path.isfile(full),
          f"Canonical mapped manual does not exist on disk: {rel}",
      )

    # Ensure every actual polyglot/*.md and scars/*.md file on disk is covered.
    polyglot_dir = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "references", "polyglot"
    )
    disk_polyglot = {
        f"skills/makeflow/references/polyglot/{name}"
        for name in os.listdir(polyglot_dir)
        if name.endswith(".md")
    }
    self.assertEqual(set(POLYGLOT_GUIDE_BY_LANGUAGE.values()), disk_polyglot)
    self.assertIn("skills/makeflow/references/polyglot/sql.md", disk_polyglot)
    self.assertIn("skills/makeflow/references/polyglot/sqlite.md", disk_polyglot)
    self.assertIn(
        "skills/makeflow/references/polyglot/postgresql.md", disk_polyglot
    )
    self.assertIn("skills/makeflow/references/polyglot/csharp.md", disk_polyglot)
    self.assertIn("skills/makeflow/references/polyglot/dotnet.md", disk_polyglot)
    for retired in (
        "typescript_javascript.md",
        "c_cpp.md",
        "csharp_dotnet.md",
        "java_kotlin_scala.md",
        "scientific_r_julia_lua.md",
        "sql_migrations.md",
    ):
      self.assertFalse(
          os.path.exists(os.path.join(polyglot_dir, retired)),
          f"Retired combined polyglot guide must be removed: {retired}",
      )

    scars_dir = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "references", "scars"
    )
    disk_spokes = {
        f"skills/makeflow/references/scars/{name}"
        for name in os.listdir(scars_dir)
        if name.endswith(".md")
    }
    self.assertEqual(set(SCAR_SPOKE_BY_CATEGORY.values()), disk_spokes)

  def test_target_breadcrumbs_match_gh416_table_and_external_plugin_root(self):
    """Verifies exact primary, companion, conditional, and consumer-repo PLUGIN_ROOT resolution."""
    from lib.reference_manuals import (
        resolve_gate_breadcrumbs,
        resolve_target_breadcrumbs,
    )

    with tempfile.TemporaryDirectory() as fake_plugin_root:
      def exp(rel: str) -> str:
        return os.path.join(os.path.abspath(fake_plugin_root), rel)

      # T00 / init-makefile
      t00 = resolve_target_breadcrumbs("T00", plugin_root=fake_plugin_root)
      self.assertEqual(
          t00.phase_manual,
          exp("skills/makeflow/references/01_intake_and_branching.md"),
      )
      self.assertEqual(
          t00.companion_manuals,
          (exp("skills/makeflow/references/13_configuration_and_user_preferences.md"),),
      )
      self.assertIsNone(t00.next_after_approval_manual)
      self.assertEqual(
          resolve_gate_breadcrumbs("init-makefile", plugin_root=fake_plugin_root),
          t00,
      )

      # T10 (ticket-assigned)
      t10 = resolve_target_breadcrumbs("T10", plugin_root=fake_plugin_root)
      self.assertEqual(
          t10.phase_manual,
          exp("skills/makeflow/references/02_archaeology_and_planning.md"),
      )
      self.assertEqual(
          t10.companion_manuals,
          (
              exp("skills/makeflow/references/11_polyglot_monorepos.md"),
              exp("skills/makeflow/references/14_design_patterns_and_architecture.md"),
              exp("skills/makeflow/references/09_synthetic_scars_catalog.md"),
          ),
      )

      # T15 with detected languages
      t15 = resolve_target_breadcrumbs(
          "T15",
          plugin_root=fake_plugin_root,
          detected_languages=[
              "mobile (Dart/Flutter)",
              "web (TypeScript, JavaScript)",
              "native (C++)",
              ". (Python 3)",
          ],
      )
      self.assertEqual(
          t15.phase_manual,
          exp("skills/makeflow/references/02_archaeology_and_planning.md"),
      )
      self.assertEqual(
          t15.companion_manuals,
          (
              exp("skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md"),
              exp("skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md"),
              exp("skills/makeflow/references/polyglot/dart_flutter.md"),
              exp("skills/makeflow/references/polyglot/typescript.md"),
              exp("skills/makeflow/references/polyglot/javascript.md"),
              exp("skills/makeflow/references/polyglot/cpp.md"),
              exp("skills/makeflow/references/polyglot/c.md"),
              exp("skills/makeflow/references/polyglot/python.md"),
          ),
      )
      self.assertEqual(
          t15.polyglot_manuals,
          (
              exp("skills/makeflow/references/polyglot/dart_flutter.md"),
              exp("skills/makeflow/references/polyglot/typescript.md"),
              exp("skills/makeflow/references/polyglot/javascript.md"),
              exp("skills/makeflow/references/polyglot/cpp.md"),
              exp("skills/makeflow/references/polyglot/c.md"),
              exp("skills/makeflow/references/polyglot/python.md"),
          ),
      )

      # T20 pause gate with next-after-approval hint
      t20 = resolve_target_breadcrumbs("T20", plugin_root=fake_plugin_root)
      self.assertEqual(
          t20.phase_manual,
          exp("skills/makeflow/references/02_archaeology_and_planning.md"),
      )
      self.assertEqual(
          t20.next_after_approval_manual,
          exp("skills/makeflow/references/03_tdd_and_code_quality.md"),
      )

      # T30 implementation-diff
      t30 = resolve_target_breadcrumbs("T30", plugin_root=fake_plugin_root)
      self.assertEqual(
          t30.phase_manual,
          exp("skills/makeflow/references/03_tdd_and_code_quality.md"),
      )
      self.assertEqual(
          t30.companion_manuals,
          (
              exp("skills/makeflow/references/04_testing_isolation.md"),
              exp("skills/makeflow/references/10_security_and_data_isolation.md"),
              exp("skills/makeflow/references/14_design_patterns_and_architecture.md"),
              exp("skills/makeflow/references/resources/tdd/00_index_and_tdd_synthesis.md"),
          ),
      )

      # T40 / verify-regression conditional critic mode
      t40_sub = resolve_target_breadcrumbs(
          "T40", plugin_root=fake_plugin_root, critic_mode="subagent"
      )
      self.assertEqual(
          t40_sub.phase_manual,
          exp("skills/makeflow/references/04_six_pillars_adversarial_review.md"),
      )
      self.assertEqual(
          t40_sub.companion_manuals,
          (
              exp("skills/makeflow/references/04_critic_protocol.md"),
              exp("skills/makeflow/references/08_subagent_orchestration.md"),
          ),
      )
      self.assertEqual(
          resolve_gate_breadcrumbs(
              "verify-regression",
              plugin_root=fake_plugin_root,
              critic_mode="subagent",
          ),
          t40_sub,
      )
      t40_sup = resolve_target_breadcrumbs(
          "T40", plugin_root=fake_plugin_root, critic_mode="supervisor"
      )
      self.assertEqual(
          t40_sup.companion_manuals,
          (exp("skills/makeflow/references/04_critic_protocol.md"),),
      )

      # T42 and T45 (next-after-approval hint on T45 only)
      t42 = resolve_target_breadcrumbs("T42", plugin_root=fake_plugin_root)
      self.assertEqual(
          t42.phase_manual,
          exp("skills/makeflow/references/04_six_pillars_adversarial_review.md"),
      )
      self.assertIsNone(t42.next_after_approval_manual)

      t45 = resolve_target_breadcrumbs("T45", plugin_root=fake_plugin_root)
      self.assertEqual(
          t45.phase_manual,
          exp("skills/makeflow/references/04_six_pillars_adversarial_review.md"),
      )
      self.assertEqual(
          t45.next_after_approval_manual,
          exp("skills/makeflow/references/05_pre_commit_hygiene.md"),
      )

      # T50, T60 / check-post-commit, T70/T75/T80, T90
      self.assertEqual(
          resolve_target_breadcrumbs("T50", plugin_root=fake_plugin_root).phase_manual,
          exp("skills/makeflow/references/05_pre_commit_hygiene.md"),
      )
      t60 = resolve_target_breadcrumbs("T60", plugin_root=fake_plugin_root)
      self.assertEqual(
          t60.phase_manual,
          exp("skills/makeflow/references/06_clean_commit_and_pr.md"),
      )
      self.assertEqual(
          resolve_gate_breadcrumbs("check-post-commit", plugin_root=fake_plugin_root),
          t60,
      )
      for tid in ("T70", "T75", "T80"):
        self.assertEqual(
            resolve_target_breadcrumbs(tid, plugin_root=fake_plugin_root).phase_manual,
            exp("skills/makeflow/references/07_ci_and_bot_triage.md"),
        )
      t90 = resolve_target_breadcrumbs("T90", plugin_root=fake_plugin_root)
      self.assertEqual(
          t90.phase_manual,
          exp("skills/makeflow/references/12_request_history_ledger.md"),
      )
      self.assertEqual(
          t90.companion_manuals,
          (exp("skills/makeflow/references/09_synthetic_scars_catalog.md"),),
      )

  def test_polyglot_language_detection_avoids_false_positives_and_resolves_aliases(
      self,
  ):
    """Verifies polyglot language extraction handles aliases and ignores bare dots/prose."""
    from lib.reference_manuals import resolve_polyglot_manuals

    with tempfile.TemporaryDirectory() as fake_root:
      # Bare workspace root "." or generic description without language yields empty tuple.
      self.assertEqual(
          resolve_polyglot_manuals([".", "docs/"], plugin_root=fake_root), ()
      )
      resolved = resolve_polyglot_manuals(
          [
              "api (Go 1.23, go.mod)",
              "client (TypeScript / React)",
              "mobile (Flutter)",
              "engine (Rust, Cargo.toml)",
              "native (C/C++)",
              "scripts (Python 3)",
              "dotnet (C# .NET)",
          ],
          plugin_root=fake_root,
      )
      expected_suffixes = [
          "skills/makeflow/references/polyglot/go.md",
          "skills/makeflow/references/polyglot/typescript.md",
          "skills/makeflow/references/polyglot/javascript.md",
          "skills/makeflow/references/polyglot/dart_flutter.md",
          "skills/makeflow/references/polyglot/rust.md",
          "skills/makeflow/references/polyglot/c.md",
          "skills/makeflow/references/polyglot/cpp.md",
          "skills/makeflow/references/polyglot/python.md",
          "skills/makeflow/references/polyglot/dotnet.md",
          "skills/makeflow/references/polyglot/csharp.md",
      ]
      self.assertEqual(
          list(resolved),
          [os.path.join(os.path.abspath(fake_root), s) for s in expected_suffixes],
      )

  def test_polyglot_companion_expansion_bash_and_manifest_resolution(
      self,
  ):
    """Verifies 1:1 split guides, companion expansion, bash markers, and cycle safety (GH-494)."""
    from lib.reference_manuals import (
        POLYGLOT_COMPANION_LANGUAGES,
        _expand_companion_languages,
        resolve_polyglot_manuals,
    )

    self.assertEqual(POLYGLOT_COMPANION_LANGUAGES["typescript"], ("javascript",))
    self.assertEqual(POLYGLOT_COMPANION_LANGUAGES["cpp"], ("c",))
    self.assertEqual(POLYGLOT_COMPANION_LANGUAGES["c++"], ("c",))
    self.assertEqual(POLYGLOT_COMPANION_LANGUAGES["sqlite"], ("sql",))
    self.assertEqual(POLYGLOT_COMPANION_LANGUAGES["sqlite3"], ("sql",))
    for pg_key in ("postgresql", "postgres", "pg", "plpgsql", "psql"):
      self.assertEqual(POLYGLOT_COMPANION_LANGUAGES[pg_key], ("sql",))
    for dotnet_key in ("dotnet", ".net"):
      self.assertEqual(POLYGLOT_COMPANION_LANGUAGES[dotnet_key], ("csharp",))
    for independent in ("java", "kotlin", "scala", "r", "julia", "lua", "javascript", "c", "csharp", "sql"):
      self.assertNotIn(independent, POLYGLOT_COMPANION_LANGUAGES)
    with self.assertRaises(TypeError):
      POLYGLOT_COMPANION_LANGUAGES["kotlin"] = ("java",)  # type: ignore[index]

    with tempfile.TemporaryDirectory() as fake_root:
      def exp(name: str) -> str:
        return os.path.join(
            os.path.abspath(fake_root),
            f"skills/makeflow/references/polyglot/{name}",
        )

      self.assertEqual(
          resolve_polyglot_manuals(["typescript"], plugin_root=fake_root),
          (exp("typescript.md"), exp("javascript.md")),
      )
      self.assertEqual(
          resolve_polyglot_manuals(["ts"], plugin_root=fake_root),
          (exp("typescript.md"), exp("javascript.md")),
      )
      self.assertEqual(
          resolve_polyglot_manuals(["cpp"], plugin_root=fake_root),
          (exp("cpp.md"), exp("c.md")),
      )
      self.assertEqual(
          resolve_polyglot_manuals(["c++"], plugin_root=fake_root),
          (exp("cpp.md"), exp("c.md")),
      )
      for bash_input in ("bash", "sh", "shell", ".shellcheckrc", "tests/smoke.bats"):
        with self.subTest(bash_input=bash_input):
          self.assertEqual(
              resolve_polyglot_manuals([bash_input], plugin_root=fake_root),
              (exp("bash_shell.md"),),
          )
      for lang_key, guide_file in (
          ("javascript", "javascript.md"),
          ("c", "c.md"),
          ("java", "java.md"),
          ("kotlin", "kotlin.md"),
          ("scala", "scala.md"),
          ("r", "r.md"),
          ("julia", "julia.md"),
          ("lua", "lua.md"),
      ):
        with self.subTest(lang_key=lang_key):
          self.assertEqual(
              resolve_polyglot_manuals([lang_key], plugin_root=fake_root),
              (exp(guide_file),),
          )
      self.assertEqual(
          resolve_polyglot_manuals(["app (package.json)"], plugin_root=fake_root),
          (exp("javascript.md"),),
      )
      self.assertEqual(
          resolve_polyglot_manuals(["app (tsconfig.json)"], plugin_root=fake_root),
          (exp("typescript.md"), exp("javascript.md")),
      )
      self.assertEqual(
          resolve_polyglot_manuals(["sql"], plugin_root=fake_root),
          (exp("sql.md"),),
      )
      for sqlite_input in (
          "sqlite",
          "sqlite3",
          "storage (app.sqlite)",
          "storage (cache.sqlite3)",
      ):
        with self.subTest(sqlite_input=sqlite_input):
          self.assertEqual(
              resolve_polyglot_manuals([sqlite_input], plugin_root=fake_root),
              (exp("sqlite.md"), exp("sql.md")),
          )
      for pg_input in (
          "postgresql",
          "postgres",
          "pg",
          "plpgsql",
          "psql",
          "db (postgresql.conf)",
          "db (pg_hba.conf)",
          "migrations (.squawk.toml)",
      ):
        with self.subTest(pg_input=pg_input):
          self.assertEqual(
              resolve_polyglot_manuals([pg_input], plugin_root=fake_root),
              (exp("postgresql.md"), exp("sql.md")),
          )
      for csharp_input in (
          "csharp",
          "c#",
          "game (C# / Unity)",
          "scripts (Player.cs)",
          "unity (Game.asmdef)",
      ):
        with self.subTest(csharp_input=csharp_input):
          self.assertEqual(
              resolve_polyglot_manuals([csharp_input], plugin_root=fake_root),
              (exp("csharp.md"),),
          )
      for dotnet_input in (
          "dotnet",
          ".net",
          "api (App.csproj)",
          "workspace (App.sln)",
          "sdk (global.json)",
          "build (Directory.Build.props)",
          "deps (Directory.Packages.props)",
          "config (appsettings.json)",
      ):
        with self.subTest(dotnet_input=dotnet_input):
          self.assertEqual(
              resolve_polyglot_manuals([dotnet_input], plugin_root=fake_root),
              (exp("dotnet.md"), exp("csharp.md")),
          )

    # Transitive chain and cycle safety
    self.assertEqual(
        _expand_companion_languages(
            "plpgsql",
            companion_map={"plpgsql": ("sql",), "sql": ("ansi_sql",)},
        ),
        ("plpgsql", "sql", "ansi_sql"),
    )
    self.assertEqual(
        _expand_companion_languages(
            "alpha",
            companion_map={"alpha": ("beta",), "beta": ("alpha",)},
        ),
        ("alpha", "beta"),
    )

  def test_scar_spoke_resolution_maps_all_known_categories_and_returns_none_for_unknown(
      self,
  ):
    """Verifies SCAR-ID category parsing across short, full, local, and lang-prefixed IDs."""
    from lib.reference_manuals import resolve_scar_spoke_path

    with tempfile.TemporaryDirectory() as fake_root:
      cases = {
          "PROC-0102": "process.md",
          "SCAR-PROC-0160": "process.md",
          "TEST-0012": "testing.md",
          "SCAR-AST-0001": "testing.md",
          "GIT-0025": "git_and_shell.md",
          "SCAR-SH-0001": "git_and_shell.md",
          "SYS-0008": "system_and_os.md",
          "SCAR-ENV-0004": "system_and_os.md",
          "SCAR-LOCAL-DATA-0001": "data_and_database.md",
          "DB-0009": "data_and_database.md",
          "SEC-0001": "security_and_auth.md",
          "AUTH-0002": "security_and_auth.md",
          "TOOL-0016": "tooling_and_hci.md",
          "HCI-0008": "tooling_and_hci.md",
          "DOC-0016": "tooling_and_hci.md",
          "ARCH-0006": "architecture.md",
          "SCAR-LANG-PYTHON-SYS-0005": "system_and_os.md",
      }
      for scar_id, filename in cases.items():
        with self.subTest(scar_id=scar_id):
          self.assertEqual(
              resolve_scar_spoke_path(scar_id, plugin_root=fake_root),
              os.path.join(
                  os.path.abspath(fake_root),
                  "skills",
                  "makeflow",
                  "references",
                  "scars",
                  filename,
              ),
          )
      self.assertIsNone(
          resolve_scar_spoke_path("SCAR-UNKNOWN-99", plugin_root=fake_root)
      )
      self.assertIsNone(resolve_scar_spoke_path("", plugin_root=fake_root))

  def test_pre_invocation_reexports_shared_table_and_resolves_against_plugin_root(
      self,
  ):
    """Verifies lib/pre_invocation.py delegates to lib/reference_manuals.py with zero duplication."""
    import lib.pre_invocation as pre_inv
    import lib.reference_manuals as ref_mod
    from lib.active_state import ActiveTargetState
    from lib.config.defaults import PLUGIN_ROOT

    self.assertIs(pre_inv.PHASE_MANUAL_BY_TARGET, ref_mod.PHASE_MANUAL_BY_TARGET)
    self.assertIs(pre_inv.FALLBACK_PHASE_MANUAL, ref_mod.FALLBACK_PHASE_MANUAL)
    self.assertIs(pre_inv.resolve_phase_manual, ref_mod.resolve_phase_manual)

    # Confirm lib/pre_invocation.py does not define its own PHASE_MANUAL_BY_TARGET dict literal.
    pre_inv_path = os.path.join(_REPO_ROOT, "lib", "pre_invocation.py")
    with open(pre_inv_path, "r", encoding="utf-8") as fh:
      tree = ast.parse(fh.read(), filename=pre_inv_path)
    assigned_names = set()
    for node in tree.body:
      if isinstance(node, ast.Assign):
        for target in node.targets:
          if isinstance(target, ast.Name):
            assigned_names.add(target.id)
      elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        assigned_names.add(node.target.id)
    self.assertNotIn("PHASE_MANUAL_BY_TARGET", assigned_names)

    msg = pre_inv.build_compaction_reload_message(
        state_dir="/tmp/consumer/.workflow/state",
        active_state=ActiveTargetState(
            target="T60",
            target_name="push",
            status="ACTIVE",
            ticket_id="GH-416",
            branch="feat/416-reference-manual-breadcrumbs",
        ),
        approval_state=None,
        compaction_step=42,
    )
    expected_abs = os.path.join(
        PLUGIN_ROOT, "skills", "makeflow", "references", "06_clean_commit_and_pr.md"
    )
    self.assertIn(expected_abs, msg)


class TestStateMachineAndWorkflowGateBreadcrumbs(unittest.TestCase):
  """Tests Make transitions, 99_next_action.md readerboard, and auxiliary gates (GH-416)."""

  def _init_git_repo(self, repo_dir: str) -> None:
    """Initializes an ephemeral local Git repository with one seed commit."""
    import subprocess

    for args in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "test@example.com"],
        ["git", "config", "user.name", "Makeflow Test"],
        ["git", "config", "commit.gpgsign", "false"],
        ["git", "branch", "-M", "main"],
    ):
      subprocess.run(args, cwd=repo_dir, check=True, capture_output=True, text=True)
    with open(os.path.join(repo_dir, "README.md"), "w", encoding="utf-8") as fh:
      fh.write("# Consumer Repo\n")
    subprocess.run(
        ["git", "add", "README.md"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "chore: initial seed"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
        text=True,
    )

  def test_readerboard_renders_primary_companion_conditional_and_hint_manuals(self):
    """Verifies 99_next_action.md includes exact PLUGIN_ROOT-resolved breadcrumbs across targets."""
    import json
    from lib.config.defaults import PLUGIN_ROOT
    from lib.gates.state_machine import RenderCardSpec, render_next_action_card

    with tempfile.TemporaryDirectory() as ws:
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "15_archaeology_receipt.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "ticket_id": "GH-416",
                "hosting_mode": "GITHUB",
                "subprojects": ["backend (Python 3)", "web (TypeScript)"],
            },
            fh,
        )

      # T15 includes BDD/TDD companions plus detected polyglot guides
      t15_md = render_next_action_card(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T15",
              previous_target="T10",
              workspace_dir=ws,
          )
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/02_archaeology_and_planning.md"
          ),
          t15_md,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/resources/bdd/00_bdd_discovery_and_scenarios.md",
          ),
          t15_md,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/polyglot/python.md",
          ),
          t15_md,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/polyglot/typescript.md",
          ),
          t15_md,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/polyglot/javascript.md",
          ),
          t15_md,
      )

      # T20 includes next-after-approval hint 03_tdd_and_code_quality.md
      t20_md = render_next_action_card(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T20",
              previous_target="T15",
              workspace_dir=ws,
          )
      )
      self.assertIn("Next After Approval Manual:", t20_md)
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/03_tdd_and_code_quality.md"
          ),
          t20_md,
      )

      # T40 includes 08_subagent_orchestration.md when critic mode is subagent (default),
      # and omits it when critic mode is configured as supervisor.
      t40_sub_md = render_next_action_card(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T40",
              previous_target="T30",
              workspace_dir=ws,
          )
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/04_six_pillars_adversarial_review.md",
          ),
          t40_sub_md,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/08_subagent_orchestration.md"
          ),
          t40_sub_md,
      )

      with open(
          os.path.join(ws, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {"workers": {"adversarial-critic": {"mode": "supervisor"}}}, fh
        )
      t40_sup_md = render_next_action_card(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T40",
              previous_target="T30",
              workspace_dir=ws,
          )
      )
      self.assertNotIn("08_subagent_orchestration.md", t40_sup_md)

      # T45 includes next-after-approval hint 05_pre_commit_hygiene.md
      t45_md = render_next_action_card(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T45",
              previous_target="T40",
              workspace_dir=ws,
          )
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/05_pre_commit_hygiene.md"
          ),
          t45_md,
      )

  def test_transitions_and_auxiliary_gates_emit_resolved_breadcrumbs(self):
    """Verifies init-makefile, read-init-d, T00->T10, verify-regression, and check-post-commit emit breadcrumbs."""
    import io
    import json
    import subprocess
    from lib.config.defaults import PLUGIN_ROOT
    from lib.gates.state_machine import (
        advance_workflow_target_outcome,
        restore_session_state,
    )
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as ws:
      self._init_git_repo(ws)

      # 1. init-makefile emits T00 intake + config manuals
      out_init = io.StringIO()
      err_init = io.StringIO()
      rc_init = WorkflowGatesScript().execute(
          args=["--repo-root", ws, "init-makefile"],
          stdout=out_init,
          stderr=err_init,
      )
      self.assertEqual(rc_init, 0, err_init.getvalue())
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/01_intake_and_branching.md"
          ),
          out_init.getvalue(),
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/13_configuration_and_user_preferences.md",
          ),
          out_init.getvalue(),
      )

      # 2. read-init-d emits T00 manuals when clean
      state_dir = os.path.join(ws, ".workflow", "state")
      ok_r0, msg_r0 = restore_session_state(state_dir, workspace_dir=ws)
      self.assertTrue(ok_r0)
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/01_intake_and_branching.md"
          ),
          msg_r0,
      )

      # 3. T00 -> T10 transition emits archaeology manuals
      out_t10 = advance_workflow_target_outcome(
          "T00", "T10", workspace_dir=ws, state_dir=state_dir
      )
      self.assertTrue(out_t10.ok, out_t10.message)
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/02_archaeology_and_planning.md"
          ),
          out_t10.message,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/11_polyglot_monorepos.md"
          ),
          out_t10.message,
      )

      # 4. verify-regression emits T40 review + subagent orchestration manuals (text & JSON)
      out_reg = io.StringIO()
      err_reg = io.StringIO()
      rc_reg = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              ws,
              "verify-regression",
              "--regression-cmd",
              "true",
          ],
          stdout=out_reg,
          stderr=err_reg,
      )
      self.assertEqual(rc_reg, 0, err_reg.getvalue())
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/04_six_pillars_adversarial_review.md",
          ),
          out_reg.getvalue(),
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/08_subagent_orchestration.md"
          ),
          out_reg.getvalue(),
      )

      out_reg_json = io.StringIO()
      rc_reg_json = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              ws,
              "verify-regression",
              "--regression-cmd",
              "true",
              "--json",
          ],
          stdout=out_reg_json,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_reg_json, 0)
      reg_data = json.loads(out_reg_json.getvalue())
      self.assertEqual(
          reg_data["phaseManual"],
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/04_six_pillars_adversarial_review.md",
          ),
      )

      # 5. check-post-commit emits T60 06_clean_commit_and_pr.md (text & JSON)
      commit_msg_path = os.path.join(state_dir, "50_commit_msg.txt")
      with open(commit_msg_path, "w", encoding="utf-8") as fh:
        fh.write("feat(core): add breadcrumb output\n\nTicket: LOCAL-1\n")
      with open(os.path.join(ws, "README.md"), "a", encoding="utf-8") as fh:
        fh.write("Updated.\n")
      subprocess.run(
          ["git", "add", "README.md"], cwd=ws, check=True, capture_output=True
      )
      tree_sha = subprocess.run(
          ["git", "write-tree"],
          cwd=ws,
          check=True,
          capture_output=True,
          text=True,
      ).stdout.strip()
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(tree_sha + "\n")
      subprocess.run(
          ["git", "commit", "-q", "-F", commit_msg_path],
          cwd=ws,
          check=True,
          capture_output=True,
      )

      out_pc = io.StringIO()
      err_pc = io.StringIO()
      rc_pc = WorkflowGatesScript().execute(
          args=["--repo-root", ws, "post-commit"],
          stdout=out_pc,
          stderr=err_pc,
      )
      self.assertEqual(rc_pc, 0, err_pc.getvalue())
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/06_clean_commit_and_pr.md"
          ),
          out_pc.getvalue(),
      )

      out_pc_json = io.StringIO()
      rc_pc_json = WorkflowGatesScript().execute(
          args=["--repo-root", ws, "post-commit", "--json"],
          stdout=out_pc_json,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_pc_json, 0)
      pc_data = json.loads(out_pc_json.getvalue())
      self.assertEqual(
          pc_data["phaseManual"],
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/06_clean_commit_and_pr.md"
          ),
      )


class TestReflexAndSessionStartBreadcrumbs(unittest.TestCase):
  """Tests Vector 4 Reflex scar spoke/phase manual paths and SessionStart breadcrumbs (GH-416)."""

  def test_emit_reflex_text_and_json_include_scar_spoke_and_phase_manual(self):
    """Verifies emit_reflex emits PLUGIN_ROOT-resolved scar spoke and phase manual in text and JSON."""
    import io
    import json
    from lib.reflex import EmitReflexScript, GateFailure, emit_reflex

    with tempfile.TemporaryDirectory() as fake_root:
      # GateFailure preserves backward-compatible 5-arg construction and optional target/phase_manual
      gf_legacy = GateFailure("GIT-0025", "CODE", "trig", "rej", "ref")
      self.assertEqual(gf_legacy.target, "")
      self.assertEqual(gf_legacy.phase_manual, "")

      gf_targeted = GateFailure(
          "PROC-0160", "INVALID_PLAN", "trig", "rej", "ref", target="T20"
      )
      self.assertEqual(gf_targeted.target, "T20")

      # Text format includes SCAR SPOKE and PHASE MANUAL under fake_root
      err_txt = io.StringIO()
      rc_txt = emit_reflex(
          scar_id="GIT-0025",
          code="DIRTY_TREE",
          trigger="Dirty working tree.",
          rejected="Advancing with dirty tree.",
          reflex="Clean tree first.",
          target="T60",
          plugin_root=fake_root,
          stream=err_txt,
      )
      self.assertEqual(rc_txt, 2)
      rendered = err_txt.getvalue()
      expected_spoke = os.path.join(
          os.path.abspath(fake_root),
          "skills/makeflow/references/scars/git_and_shell.md",
      )
      expected_manual = os.path.join(
          os.path.abspath(fake_root),
          "skills/makeflow/references/06_clean_commit_and_pr.md",
      )
      self.assertIn(f"SCAR SPOKE:      {expected_spoke}", rendered)
      self.assertIn(f"PHASE MANUAL:    {expected_manual}", rendered)

      # JSON format includes additive scar_spoke and phase_manual without dropping existing keys
      err_json = io.StringIO()
      rc_json = emit_reflex(
          scar_id="PROC-0160",
          code="INVALID_PLAN_SPEC",
          trigger="Missing section.",
          rejected="Advancing invalid plan.",
          reflex="Fix 20_plan.md.",
          target="T20",
          plugin_root=fake_root,
          output_json=True,
          stream=err_json,
      )
      self.assertEqual(rc_json, 2)
      payload = json.loads(err_json.getvalue())
      self.assertEqual(payload["scar_id"], "SCAR-PROC-0160")
      self.assertEqual(
          payload["scar_spoke"],
          os.path.join(
              os.path.abspath(fake_root),
              "skills/makeflow/references/scars/process.md",
          ),
      )
      self.assertEqual(
          payload["phase_manual"],
          os.path.join(
              os.path.abspath(fake_root),
              "skills/makeflow/references/02_archaeology_and_planning.md",
          ),
      )
      self.assertEqual(payload["exit_code"], 2)

      # Unknown scar category omits SCAR SPOKE line cleanly without error
      err_unknown = io.StringIO()
      rc_unk = emit_reflex(
          scar_id="CUSTOMCAT-99",
          code="CUSTOM_CODE",
          trigger="Custom trigger.",
          rejected="Custom trap.",
          reflex="Custom fix.",
          plugin_root=fake_root,
          stream=err_unknown,
      )
      self.assertEqual(rc_unk, 2)
      self.assertNotIn("SCAR SPOKE:", err_unknown.getvalue())
      self.assertNotIn("PHASE MANUAL:", err_unknown.getvalue())

      # CLI EmitReflexScript accepts --target flag
      cli_err = io.StringIO()
      cli_rc = EmitReflexScript().execute(
          args=[
              "--scar-id",
              "TEST-0012",
              "--code",
              "TDD_FAIL",
              "--trigger",
              "Red missing.",
              "--rejected",
              "Skipped Red.",
              "--reflex",
              "Run witness-red.",
              "--target",
              "T30",
              "--json",
          ],
          stdout=io.StringIO(),
          stderr=cli_err,
      )
      self.assertEqual(cli_rc, 2)
      cli_data = json.loads(cli_err.getvalue())
      self.assertTrue(
          cli_data["scar_spoke"].endswith("skills/makeflow/references/scars/testing.md")
      )
      self.assertTrue(
          cli_data["phase_manual"].endswith(
              "skills/makeflow/references/03_tdd_and_code_quality.md"
          )
      )

  def test_blocked_workflow_gate_advance_emits_phase_manual_and_scar_spoke(self):
    """Verifies blocked WorkflowGatesScript advance forwards target and scar spoke to reflex stderr."""
    import io
    from lib.config.defaults import PLUGIN_ROOT
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as ws:
      err = io.StringIO()
      rc = WorkflowGatesScript().execute(
          args=["--repo-root", ws, "advance", "--from", "T20", "--to", "T30"],
          stdout=io.StringIO(),
          stderr=err,
      )
      self.assertEqual(rc, 2)
      rendered = err.getvalue()
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/scars/architecture.md"
          ),
          rendered,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/03_tdd_and_code_quality.md"
          ),
          rendered,
      )

  def test_session_start_emits_additive_phase_manual_and_companions_for_clean_and_active_workspaces(
      self,
  ):
    """Verifies SessionStartScript emits inline phase and companion manuals with strict protojson keys (GH-889)."""
    import io
    import json
    from unittest import mock
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.config.defaults import PLUGIN_ROOT
    from lib.session_start import SessionStartScript

    with (
        tempfile.TemporaryDirectory() as ws_clean,
        tempfile.TemporaryDirectory() as ws_active,
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, {"HOME": fake_home}, clear=True),
        mock.patch("lib.terminal_title.set_terminal_title"),
    ):
      # Clean workspace -> T00 intake + configuration manuals inline only
      out_clean = io.StringIO()
      rc_clean = SessionStartScript().execute(
          args=[],
          stdout=out_clean,
          stderr=io.StringIO(),
          stdin=io.StringIO(json.dumps({"workspacePaths": [ws_clean]})),
      )
      self.assertEqual(rc_clean, 0)
      clean_data = json.loads(out_clean.getvalue())
      expected_t00 = os.path.join(
          PLUGIN_ROOT, "skills/makeflow/references/01_intake_and_branching.md"
      )
      expected_cfg = os.path.join(
          PLUGIN_ROOT,
          "skills/makeflow/references/13_configuration_and_user_preferences.md",
      )
      self.assertEqual(set(clean_data.keys()), {"injectSteps"})
      self.assertNotIn("phaseManual", clean_data)
      self.assertNotIn("companionManuals", clean_data)
      clean_msg = clean_data["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn(expected_t00, clean_msg)
      self.assertIn(expected_cfg, clean_msg)

      # Active workspace at T60 -> 06_clean_commit_and_pr.md inline only
      state_dir = os.path.join(ws_active, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T60",
              target_name="push",
              status="ACTIVE",
              ticket_id="GH-416",
              branch="feat/416-reference-manual-breadcrumbs",
          )
      )
      out_active = io.StringIO()
      rc_active = SessionStartScript().execute(
          args=[],
          stdout=out_active,
          stderr=io.StringIO(),
          stdin=io.StringIO(json.dumps({"workspacePaths": [ws_active]})),
      )
      self.assertEqual(rc_active, 0)
      active_data = json.loads(out_active.getvalue())
      expected_t60 = os.path.join(
          PLUGIN_ROOT, "skills/makeflow/references/06_clean_commit_and_pr.md"
      )
      self.assertEqual(set(active_data.keys()), {"injectSteps"})
      self.assertNotIn("phaseManual", active_data)
      self.assertNotIn("companionManuals", active_data)
      active_msg = active_data["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn(expected_t60, active_msg)


class TestMcpServerBreadcrumbsAndZeroDuplication(unittest.TestCase):
  """Tests additive MCP breadcrumb fields and single-source-of-truth invariants (GH-416)."""

  def test_workflow_get_state_exposes_additive_breadcrumbs_across_lifecycle_states(
      self,
  ):
    """Verifies workflow_get_state adds phaseManual and companionManuals without breaking keys."""
    import json
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.config.defaults import PLUGIN_ROOT
    import mcp.server as mcp_server

    with tempfile.TemporaryDirectory() as ws:
      # 1. Missing state dir -> T00 intake + configuration manuals
      resp_missing = mcp_server.handle_tools_call(
          1, "workflow_get_state", {"workspaceDir": ws}
      )
      self.assertFalse(resp_missing["result"].get("isError"))
      data_missing = json.loads(resp_missing["result"]["content"][0]["text"])
      self.assertEqual(data_missing["status"], "MISSING_STATE_DIR")
      self.assertEqual(
          data_missing["phaseManual"],
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/01_intake_and_branching.md"
          ),
      )
      self.assertEqual(
          data_missing["companionManuals"],
          [
              os.path.join(
                  PLUGIN_ROOT,
                  "skills/makeflow/references/13_configuration_and_user_preferences.md",
              )
          ],
      )

      # 2. Active state at T20 -> primary + nextAfterApprovalManual
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T20",
              target_name="approved-plan",
              status="ACTIVE",
              ticket_id="GH-416",
              branch="feat/416-reference-manual-breadcrumbs",
          )
      )
      resp_t20 = mcp_server.handle_tools_call(
          2, "workflow_get_state", {"workspaceDir": ws}
      )
      data_t20 = json.loads(resp_t20["result"]["content"][0]["text"])
      self.assertEqual(data_t20["status"], "ACTIVE")
      self.assertEqual(
          data_t20["phaseManual"],
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/02_archaeology_and_planning.md"
          ),
      )
      self.assertEqual(
          data_t20["nextAfterApprovalManual"],
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/03_tdd_and_code_quality.md"
          ),
      )

      # 3. Active state at T40 with critic mode supervisor omits 08_subagent_orchestration.md
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T40",
              target_name="adversarial-review",
              status="ACTIVE",
              ticket_id="GH-416",
              branch="feat/416-reference-manual-breadcrumbs",
          )
      )
      with open(
          os.path.join(ws, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {"workers": {"adversarial-critic": {"mode": "supervisor"}}}, fh
        )
      resp_t40 = mcp_server.handle_tools_call(
          3, "workflow_get_state", {"workspaceDir": ws}
      )
      data_t40 = json.loads(resp_t40["result"]["content"][0]["text"])
      self.assertEqual(
          data_t40["phaseManual"],
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/04_six_pillars_adversarial_review.md",
          ),
      )
      self.assertEqual(
          data_t40["companionManuals"],
          [
              os.path.join(
                  PLUGIN_ROOT,
                  "skills/makeflow/references/04_critic_protocol.md",
              )
          ],
      )

  def test_workflow_advance_target_exposes_additive_breadcrumbs_and_preserves_success_text(
      self,
  ):
    """Verifies workflow_advance_target returns JSON with message, phaseManual, and companionManuals."""
    import json
    from lib.config.defaults import PLUGIN_ROOT
    import mcp.server as mcp_server

    resp = mcp_server.handle_tools_call(
        10,
        "workflow_advance_target",
        {
            "currentTarget": "T20",
            "nextTarget": "T30",
            "evidence": {"humanPlanApproved": True},
        },
    )
    self.assertFalse(resp["result"].get("isError"))
    raw_text = resp["result"]["content"][0]["text"]
    self.assertIn("SUCCESS", raw_text)
    data = json.loads(raw_text)
    self.assertTrue(data["ok"])
    self.assertEqual(data["nextTarget"], "T30")
    self.assertEqual(
        data["phaseManual"],
        os.path.join(
            PLUGIN_ROOT, "skills/makeflow/references/03_tdd_and_code_quality.md"
        ),
    )
    self.assertIn(
        os.path.join(
            PLUGIN_ROOT, "skills/makeflow/references/04_testing_isolation.md"
        ),
        data["companionManuals"],
    )

  def test_workflow_submit_report_archaeology_returns_resolved_polyglot_manuals(
      self,
  ):
    """Verifies workflow_submit_report(archaeology) returns resolved polyglot/<lang>.md paths."""
    import json
    from lib.config.defaults import PLUGIN_ROOT
    import mcp.server as mcp_server

    with tempfile.TemporaryDirectory() as ws:
      payload = {
          "ticket_id": "GH-416",
          "hosting_mode": "GITHUB",
          "subprojects": [
              "mobile (Dart/Flutter)",
              "web (TypeScript, JavaScript)",
              "native (C++)",
              "scripts (Python 3)",
          ],
          "belnap_facts": [
              {
                  "claim": "Polyglot monorepo detected.",
                  "truth_state": "ESTABLISHED",
                  "evidence": "repo-tree",
              }
          ],
          "testing_strategy": {
              "failure_mechanism": "Missing polyglot breadcrumbs.",
              "burden_balance": "Hermetic tests run in under 100ms.",
              "scenarios": ["Archaeology submission emits resolved polyglot guides."],
          },
          "consulted_references": [
              "skills/makeflow/references/02_archaeology_and_planning.md"
          ],
          "applicable_scars": [],
          "notes": "",
      }
      resp = mcp_server.handle_tools_call(
          20,
          "workflow_submit_report",
          {
              "reportType": "archaeology",
              "payload": payload,
              "workspaceDir": ws,
          },
      )
      self.assertFalse(resp["result"].get("isError"), resp)
      data = json.loads(resp["result"]["content"][0]["text"])
      self.assertTrue(data["ok"])
      self.assertEqual(data["reportType"], "archaeology")
      self.assertEqual(
          data["phaseManual"],
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/02_archaeology_and_planning.md"
          ),
      )
      expected_polyglot = [
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/polyglot/dart_flutter.md"
          ),
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/polyglot/typescript.md",
          ),
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/polyglot/javascript.md",
          ),
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/polyglot/cpp.md"
          ),
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/polyglot/c.md"
          ),
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/polyglot/python.md"
          ),
      ]
      self.assertEqual(data["polyglotManuals"], expected_polyglot)
      for guide in expected_polyglot:
        self.assertIn(guide, data["companionManuals"])

  def test_all_five_consumers_share_single_routing_module_with_zero_duplication(
      self,
  ):
    """Verifies all six consumers import lib.reference_manuals and define zero duplicate tables."""
    consumers = (
        "lib/pre_invocation.py",
        "lib/gates/state_machine.py",
        "lib/gates/workflow_gates.py",
        "lib/session_start.py",
        "lib/reflex.py",
        "mcp/server.py",
    )
    for rel_path in consumers:
      with self.subTest(module=rel_path):
        full_path = os.path.join(_REPO_ROOT, rel_path)
        with open(full_path, "r", encoding="utf-8") as fh:
          source = fh.read()
        tree = ast.parse(source, filename=full_path)
        imported = {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        }
        self.assertIn(
            "lib.reference_manuals",
            imported,
            f"{rel_path} must import from lib.reference_manuals",
        )
        # Ensure zero duplicated target-to-manual dict literals in consumers
        for node in tree.body:
          if isinstance(node, ast.Assign):
            for target in node.targets:
              if isinstance(target, ast.Name):
                self.assertNotIn(
                    target.id,
                    (
                        "PHASE_MANUAL_BY_TARGET",
                        "TARGET_MANUAL_SPECS",
                        "POLYGLOT_GUIDE_BY_LANGUAGE",
                        "SCAR_SPOKE_BY_CATEGORY",
                    ),
                )


class TestRound1RemediationBoundaries(unittest.TestCase):
  """Regression tests for Round 1 blockers (BLOCKER-1, BLOCKER-2) and NBO-1/NBO-3 (GH-416)."""

  def test_blocker1_standalone_prerequisite_gates_and_post_commit_emit_exact_phase_manual(
      self,
  ):
    """Verifies failed standalone prerequisite gates and T50->T60 post-commit emit exact PHASE MANUAL."""
    import io
    import subprocess
    from lib.config.defaults import PLUGIN_ROOT
    from lib.gates.state_machine import advance_workflow_target_outcome
    from lib.gates.workflow_gates import WorkflowGatesScript

    def exp(rel: str) -> str:
      return os.path.join(PLUGIN_ROOT, rel)

    with tempfile.TemporaryDirectory() as ws:
      # 1. init-makefile against nonexistent root emits T00 phase manual
      err_init = io.StringIO()
      rc_init = WorkflowGatesScript().execute(
          args=["--repo-root", os.path.join(ws, "missing"), "init-makefile"],
          stdout=io.StringIO(),
          stderr=err_init,
      )
      self.assertEqual(rc_init, 2)
      self.assertIn(
          f"PHASE MANUAL:    {exp('skills/makeflow/references/01_intake_and_branching.md')}",
          err_init.getvalue(),
      )

      # 2. check-plan missing 20_plan.md emits T20 phase manual
      err_plan = io.StringIO()
      rc_plan = WorkflowGatesScript().execute(
          args=["--repo-root", ws, "check-plan"],
          stdout=io.StringIO(),
          stderr=err_plan,
      )
      self.assertEqual(rc_plan, 2)
      self.assertIn(
          f"PHASE MANUAL:    {exp('skills/makeflow/references/02_archaeology_and_planning.md')}",
          err_plan.getvalue(),
      )

      # 3. check-commit-msg missing 50_commit_msg.txt emits T50 phase manual
      err_msg = io.StringIO()
      rc_msg = WorkflowGatesScript().execute(
          args=["--repo-root", ws, "commit-msg"],
          stdout=io.StringIO(),
          stderr=err_msg,
      )
      self.assertEqual(rc_msg, 2)
      self.assertIn(
          f"PHASE MANUAL:    {exp('skills/makeflow/references/05_pre_commit_hygiene.md')}",
          err_msg.getvalue(),
      )

      # 4. check-approved-tree, check-regression, verify-regression, promote-review emit T40 manual
      for gate_args in (
          ["approved-tree"],
          ["check-regression"],
          ["verify-regression", "--regression-cmd", "false"],
          ["promote-review", "--round", "1"],
      ):
        with self.subTest(gate_args=gate_args):
          err_g = io.StringIO()
          rc_g = WorkflowGatesScript().execute(
              args=["--repo-root", ws, *gate_args],
              stdout=io.StringIO(),
              stderr=err_g,
          )
          self.assertEqual(rc_g, 2)
          self.assertIn(
              f"PHASE MANUAL:    {exp('skills/makeflow/references/04_six_pillars_adversarial_review.md')}",
              err_g.getvalue(),
          )

      # 5. Standalone post-commit failure emits T60 manual
      err_pc = io.StringIO()
      rc_pc = WorkflowGatesScript().execute(
          args=["--repo-root", ws, "post-commit"],
          stdout=io.StringIO(),
          stderr=err_pc,
      )
      self.assertEqual(rc_pc, 2)
      self.assertIn(
          f"PHASE MANUAL:    {exp('skills/makeflow/references/06_clean_commit_and_pr.md')}",
          err_pc.getvalue(),
      )

      # 6. T50 -> T60 _post_commit_gate_failure populates target='T50' (05_pre_commit_hygiene.md),
      # never contradicting its own reflex text with 06_clean_commit_and_pr.md.
      for git_cmd in (
          ["git", "init", "-q"],
          ["git", "config", "user.email", "test@example.com"],
          ["git", "config", "user.name", "Makeflow Test"],
          ["git", "config", "commit.gpgsign", "false"],
          ["git", "branch", "-M", "main"],
      ):
        subprocess.run(git_cmd, cwd=ws, check=True, capture_output=True)
      with open(os.path.join(ws, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("# Repo\n")
      subprocess.run(["git", "add", "README.md"], cwd=ws, check=True, capture_output=True)
      subprocess.run(
          ["git", "commit", "-q", "-m", "bad commit subject"],
          cwd=ws,
          check=True,
          capture_output=True,
      )
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "50_commit_msg.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write("feat(core): add feature\n\nTicket: LOCAL-1\n")
      outcome = advance_workflow_target_outcome(
          "T50",
          "T60",
          evidence={"humanCommitApproved": True, "skipMainFetch": True},
          workspace_dir=ws,
          state_dir=state_dir,
      )
      self.assertFalse(outcome.ok)
      self.assertIsNotNone(outcome.failure)
      self.assertEqual(outcome.failure.target, "T50")

      err_t60 = io.StringIO()
      rc_t60 = WorkflowGatesScript().execute(
          args=[
              "--repo-root",
              ws,
              "advance",
              "--from",
              "T50",
              "--to",
              "T60",
              "--approved",
              "1",
              "--no-fetch",
          ],
          stdout=io.StringIO(),
          stderr=err_t60,
      )
      self.assertEqual(rc_t60, 2)
      self.assertIn(
          f"PHASE MANUAL:    {exp('skills/makeflow/references/05_pre_commit_hygiene.md')}",
          err_t60.getvalue(),
      )

  def test_blocker2_session_start_infers_target_when_active_target_json_missing(
      self,
  ):
    """Verifies SessionStartScript falls back to infer_current_target when active_target.json is absent."""
    import io
    import json
    from unittest import mock
    from lib.config.defaults import PLUGIN_ROOT
    from lib.parking_state import ParkingState, ParkingStateStore
    from lib.session_start import SessionStartScript

    with (
        tempfile.TemporaryDirectory() as ws_parked,
        tempfile.TemporaryDirectory() as ws_plan,
        tempfile.TemporaryDirectory() as fake_home,
        mock.patch.dict(os.environ, {"HOME": fake_home}, clear=True),
        mock.patch("lib.terminal_title.set_terminal_title"),
    ):
      # Parked workspace with 70_bot_triage.md + 70_parking_state.json but NO active_target.json -> T70
      parked_state = os.path.join(ws_parked, ".workflow", "state")
      os.makedirs(parked_state, exist_ok=True)
      with open(
          os.path.join(parked_state, "70_bot_triage.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("# Target 70\n")
      ParkingStateStore(parked_state).save(
          ParkingState(parked=True, pr_number=47, reason="Awaiting review")
      )
      out_parked = io.StringIO()
      rc_parked = SessionStartScript().execute(
          args=[],
          stdout=out_parked,
          stderr=io.StringIO(),
          stdin=io.StringIO(json.dumps({"workspacePaths": [ws_parked]})),
      )
      self.assertEqual(rc_parked, 0)
      parked_data = json.loads(out_parked.getvalue())
      expected_t70 = os.path.join(
          PLUGIN_ROOT, "skills/makeflow/references/07_ci_and_bot_triage.md"
      )
      self.assertEqual(set(parked_data.keys()), {"injectSteps"})
      self.assertNotIn("phaseManual", parked_data)
      self.assertIn(
          expected_t70,
          parked_data["injectSteps"][0]["systemMessage"]["systemMessage"],
      )

      # Legacy active workspace with 20_plan.md and NO active_target.json -> T20
      plan_state = os.path.join(ws_plan, ".workflow", "state")
      os.makedirs(plan_state, exist_ok=True)
      with open(
          os.path.join(plan_state, "20_plan.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("# Plan\n")
      out_plan = io.StringIO()
      rc_plan = SessionStartScript().execute(
          args=[],
          stdout=out_plan,
          stderr=io.StringIO(),
          stdin=io.StringIO(json.dumps({"workspacePaths": [ws_plan]})),
      )
      self.assertEqual(rc_plan, 0)
      plan_data = json.loads(out_plan.getvalue())
      self.assertEqual(set(plan_data.keys()), {"injectSteps"})
      self.assertNotIn("phaseManual", plan_data)
      self.assertNotIn("nextAfterApprovalManual", plan_data)
      plan_msg = plan_data["injectSteps"][0]["systemMessage"]["systemMessage"]
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT,
              "skills/makeflow/references/02_archaeology_and_planning.md",
          ),
          plan_msg,
      )
      self.assertIn(
          os.path.join(
              PLUGIN_ROOT, "skills/makeflow/references/03_tdd_and_code_quality.md"
          ),
          plan_msg,
      )

  def test_nbo1_and_nbo3_polyglot_bare_str_punctuation_unknown_target_and_override(
      self,
  ):
    """Verifies bare-str coercion, trailing punctuation stripping, unknown target fallback, and phase_manual override."""
    import io
    import json
    from lib.reference_manuals import (
        extract_polyglot_languages,
        resolve_polyglot_manuals,
        resolve_target_breadcrumbs,
    )
    from lib.reflex import emit_reflex

    with tempfile.TemporaryDirectory() as fake_root:
      # NBO-1: bare str input does not iterate character-by-character ('Rust' must not match 'R')
      self.assertEqual(extract_polyglot_languages("Rust"), ("rust",))
      self.assertEqual(
          resolve_polyglot_manuals("Rust", plugin_root=fake_root),
          (
              os.path.join(
                  os.path.abspath(fake_root),
                  "skills/makeflow/references/polyglot/rust.md",
              ),
          ),
      )
      # NBO-1: trailing sentence punctuation is stripped while preserving leading '.' in '.NET'
      self.assertEqual(
          extract_polyglot_languages(["Python.", "Go:", "Service (.NET)!"]),
          ("python", "go", ".net"),
      )

      # NBO-3: unknown target falls back to SKILL.md under fake_root
      unk = resolve_target_breadcrumbs("T99", plugin_root=fake_root)
      self.assertEqual(unk.target, "UNKNOWN")
      self.assertEqual(
          unk.phase_manual,
          os.path.join(os.path.abspath(fake_root), "skills/makeflow/SKILL.md"),
      )
      self.assertEqual(unk.companion_manuals, ())

      # NBO-3: emit_reflex explicit phase_manual overrides target
      err_ovr = io.StringIO()
      rc_ovr = emit_reflex(
          scar_id="PROC-0102",
          code="EXPLICIT_OVERRIDE",
          trigger="Trigger.",
          rejected="Trap.",
          reflex="Fix.",
          target="T60",
          phase_manual="skills/makeflow/references/05_pre_commit_hygiene.md",
          plugin_root=fake_root,
          output_json=True,
          stream=err_ovr,
      )
      self.assertEqual(rc_ovr, 2)
      data_ovr = json.loads(err_ovr.getvalue())
      self.assertEqual(
          data_ovr["phase_manual"],
          os.path.join(
              os.path.abspath(fake_root),
              "skills/makeflow/references/05_pre_commit_hygiene.md",
          ),
      )


class TestDatabaseMigrationsManualRouting(unittest.TestCase):
  """Tests cross-cutting Database Migrations manifest detection and T15 routing (GH-497)."""

  def test_migration_manifest_markers_route_database_migrations_manual_without_polyglot_drift(
      self,
  ):
    """Verifies migration manifests resolve database_migrations.md while keeping 28 polyglot guides."""
    from lib.reference_manuals import (
        DATABASE_MIGRATIONS_MANUAL,
        MIGRATION_MANIFEST_MARKERS,
        POLYGLOT_GUIDE_BY_LANGUAGE,
        all_canonical_manual_relpaths,
        extract_domain_manual_keys,
        resolve_domain_manuals,
        resolve_target_breadcrumbs,
    )

    self.assertEqual(
        DATABASE_MIGRATIONS_MANUAL,
        "skills/makeflow/references/database_migrations.md",
    )
    self.assertIn(DATABASE_MIGRATIONS_MANUAL, all_canonical_manual_relpaths())
    self.assertNotIn(
        DATABASE_MIGRATIONS_MANUAL, POLYGLOT_GUIDE_BY_LANGUAGE.values()
    )
    self.assertIsInstance(MIGRATION_MANIFEST_MARKERS, tuple)
    for required_marker in (
        "migrations/",
        "flyway.conf",
        "liquibase.properties",
        "alembic.ini",
        "prisma/migrations/",
        "schema.prisma",
        "drizzle.config.*",
    ):
      self.assertIn(required_marker, MIGRATION_MANIFEST_MARKERS)

    with tempfile.TemporaryDirectory() as fake_root:
      expected_abs = os.path.join(
          os.path.abspath(fake_root), DATABASE_MIGRATIONS_MANUAL
      )

      positive_cases = (
          ["db (migrations/)"],
          ["service/db/migrations/"],
          [r"service\db\migrations\001_init.sql"],
          ["db (flyway.conf)"],
          ["schema (liquibase.properties)"],
          ["backend (Python 3, alembic.ini)"],
          ["web (TypeScript, prisma/migrations/)"],
          ["web (TypeScript, prisma/schema.prisma)"],
          ["app (drizzle.config.ts)"],
          ["app (drizzle.config.js)"],
          ["app (drizzle.config.mjs)"],
          "alembic.ini",
          "database_migrations",
          "database-migrations",
      )
      for entry in positive_cases:
        with self.subTest(entry=entry):
          self.assertEqual(
              extract_domain_manual_keys(entry), ("database_migrations",)
          )
          self.assertEqual(
              resolve_domain_manuals(entry, plugin_root=fake_root),
              (expected_abs,),
          )

      # Non-migration entries and malformed boundaries must not false-positive
      for negative in (
          [".", "docs/", "backend (Python 3)"],
          ["frontend (TypeScript, package.json)"],
          ["notes about migrating UI state"],
          ["drizzle.config."],
          ["", "   "],
          [None, 123, ""],  # type: ignore[list-item]
          [],
      ):
        with self.subTest(negative=negative):
          self.assertEqual(extract_domain_manual_keys(negative), ())
          self.assertEqual(
              resolve_domain_manuals(negative, plugin_root=fake_root), ()
          )

      # Target 15 breadcrumbs include database_migrations.md alongside stack guides
      t15 = resolve_target_breadcrumbs(
          "T15",
          plugin_root=fake_root,
          detected_languages=[
              "backend (Python 3, alembic.ini)",
              "web (TypeScript, prisma/migrations/)",
          ],
      )
      self.assertEqual(t15.domain_manuals, (expected_abs,))
      self.assertIn(expected_abs, t15.companion_manuals)
      self.assertIn(
          os.path.join(
              os.path.abspath(fake_root),
              "skills/makeflow/references/polyglot/python.md",
          ),
          t15.companion_manuals,
      )
      self.assertIn(
          os.path.join(
              os.path.abspath(fake_root),
              "skills/makeflow/references/polyglot/typescript.md",
          ),
          t15.companion_manuals,
      )
      t15_dict = t15.to_dict(include_polyglot=True)
      self.assertEqual(t15_dict["domainManuals"], [expected_abs])
      self.assertIn(expected_abs, t15_dict["companionManuals"])

      # Target 15 without migration markers omits domainManuals cleanly
      t15_plain = resolve_target_breadcrumbs(
          "T15",
          plugin_root=fake_root,
          detected_languages=["backend (Python 3)"],
      )
      self.assertEqual(t15_plain.domain_manuals, ())
      self.assertNotIn("domainManuals", t15_plain.to_dict(include_polyglot=True))

  def test_workflow_submit_report_archaeology_routes_database_migrations_manual(
      self,
  ):
    """Verifies workflow_submit_report(archaeology) emits database_migrations.md on migration manifests."""
    import json
    from lib.config.defaults import PLUGIN_ROOT
    import mcp.server as mcp_server

    with tempfile.TemporaryDirectory() as ws:
      payload = {
          "ticket_id": "GH-497",
          "hosting_mode": "GITHUB",
          "subprojects": [
              "api (Python 3, alembic.ini)",
              "web (TypeScript, drizzle.config.ts)",
          ],
          "belnap_facts": [
              {
                  "claim": "Migration manifests detected.",
                  "truth_state": "ESTABLISHED",
                  "evidence": "repo-tree",
              }
          ],
          "testing_strategy": {
              "failure_mechanism": "Missing migration manual breadcrumb.",
              "burden_balance": "Hermetic routing test runs under 100ms.",
              "scenarios": ["Migration manifests surface database_migrations.md."],
          },
          "consulted_references": [
              "skills/makeflow/references/02_archaeology_and_planning.md"
          ],
          "applicable_scars": [],
          "notes": "",
      }
      resp = mcp_server.handle_tools_call(
          21,
          "workflow_submit_report",
          {
              "reportType": "archaeology",
              "payload": payload,
              "workspaceDir": ws,
          },
      )
      self.assertFalse(resp["result"].get("isError"), resp)
      data = json.loads(resp["result"]["content"][0]["text"])
      expected_mig = os.path.join(
          PLUGIN_ROOT, "skills/makeflow/references/database_migrations.md"
      )
      self.assertEqual(data["domainManuals"], [expected_mig])
      self.assertIn(expected_mig, data["companionManuals"])


class TestCiAndTestHarnessManualRouting(unittest.TestCase):
  """Tests cross-cutting CI and Test Harness manifest detection and T15 routing (GH-672)."""

  def test_ci_manifest_markers_route_ci_manual_without_false_positives(
      self,
  ):
    """Verifies CI manifests resolve 15_ci_and_test_harness_engineering.md with zero source false positives."""
    from lib.reference_manuals import (
        CI_AND_TEST_HARNESS_MANUAL,
        CI_MANIFEST_MARKERS,
        CROSS_CUTTING_MANUAL_BY_KEY,
        DATABASE_MIGRATIONS_MANUAL,
        POLYGLOT_GUIDE_BY_LANGUAGE,
        all_canonical_manual_relpaths,
        extract_domain_manual_keys,
        resolve_domain_manuals,
        resolve_target_breadcrumbs,
    )

    self.assertEqual(
        CI_AND_TEST_HARNESS_MANUAL,
        "skills/makeflow/references/15_ci_and_test_harness_engineering.md",
    )
    self.assertEqual(
        CROSS_CUTTING_MANUAL_BY_KEY["ci_and_test_harness"],
        CI_AND_TEST_HARNESS_MANUAL,
    )
    self.assertIn(CI_AND_TEST_HARNESS_MANUAL, all_canonical_manual_relpaths())
    self.assertNotIn(
        CI_AND_TEST_HARNESS_MANUAL, POLYGLOT_GUIDE_BY_LANGUAGE.values()
    )
    self.assertIsInstance(CI_MANIFEST_MARKERS, tuple)
    for required_marker in (
        ".github/workflows/",
        ".github/dependabot.yml",
        ".gitlab-ci.yml",
        ".forgejo/workflows/",
        "renovate.json",
    ):
      self.assertIn(required_marker, CI_MANIFEST_MARKERS)

    with tempfile.TemporaryDirectory() as fake_root:
      expected_ci = os.path.join(
          os.path.abspath(fake_root), CI_AND_TEST_HARNESS_MANUAL
      )
      expected_mig = os.path.join(
          os.path.abspath(fake_root), DATABASE_MIGRATIONS_MANUAL
      )

      positive_cases = (
          ["repo (.github/workflows/)"],
          [".github/workflows/ci.yml"],
          [r"repo\.github\workflows\test.yaml"],
          [".github/dependabot.yml"],
          ["service (.github/dependabot.yaml)"],
          [".gitlab-ci.yml"],
          ["subproject/.gitlab-ci.yml"],
          [".forgejo/workflows/"],
          ["ci (.forgejo/workflows/build.yml)"],
          ["renovate.json"],
          [".github/renovate.json"],
          "ci_and_test_harness",
          "ci-and-test-harness",
      )
      for entry in positive_cases:
        with self.subTest(entry=entry):
          self.assertEqual(
              extract_domain_manual_keys(entry), ("ci_and_test_harness",)
          )
          self.assertEqual(
              resolve_domain_manuals(entry, plugin_root=fake_root),
              (expected_ci,),
          )

      # Routine source files and prose must never false-positive
      for negative in (
          [".", "docs/", "backend (Python 3)"],
          ["src/ci.py", "lib/test_runner.py", "tests/test_ci.py"],
          ["docs/workflows/guide.md", "workflows/build.py"],
          ["dependabot.py", "renovate_notes.md", "gitlab_helper.py"],
          ["notes about ci and test harness tuning"],
          ["", "   "],
          [None, 123, ""],  # type: ignore[list-item]
          [],
      ):
        with self.subTest(negative=negative):
          self.assertEqual(extract_domain_manual_keys(negative), ())
          self.assertEqual(
              resolve_domain_manuals(negative, plugin_root=fake_root), ()
          )

      # Combined migration and CI manifests inside one entry resolve both
      combined = ["backend (Python 3, alembic.ini, .github/workflows/ci.yml)"]
      self.assertEqual(
          extract_domain_manual_keys(combined),
          ("database_migrations", "ci_and_test_harness"),
      )
      self.assertEqual(
          resolve_domain_manuals(combined, plugin_root=fake_root),
          (expected_mig, expected_ci),
      )

      # Target 15 breadcrumbs include 15_ci_and_test_harness_engineering.md
      t15 = resolve_target_breadcrumbs(
          "T15",
          plugin_root=fake_root,
          detected_languages=[
              "backend (Python 3, .github/workflows/ci.yml)",
              "deps (.github/dependabot.yml)",
          ],
      )
      self.assertEqual(t15.domain_manuals, (expected_ci,))
      self.assertIn(expected_ci, t15.companion_manuals)
      self.assertIn(
          os.path.join(
              os.path.abspath(fake_root),
              "skills/makeflow/references/polyglot/python.md",
          ),
          t15.companion_manuals,
      )
      t15_dict = t15.to_dict(include_polyglot=True)
      self.assertEqual(t15_dict["domainManuals"], [expected_ci])
      self.assertIn(expected_ci, t15_dict["companionManuals"])

  def test_workflow_submit_report_archaeology_routes_ci_manual(
      self,
  ):
    """Verifies workflow_submit_report(archaeology) emits CI manual on CI manifests."""
    import json
    from lib.config.defaults import PLUGIN_ROOT
    import mcp.server as mcp_server

    with tempfile.TemporaryDirectory() as ws:
      payload = {
          "ticket_id": "GH-672",
          "hosting_mode": "GITHUB",
          "subprojects": [
              "api (Python 3, .github/workflows/ci.yml)",
              "deps (renovate.json)",
          ],
          "belnap_facts": [
              {
                  "claim": "CI manifests detected.",
                  "truth_state": "ESTABLISHED",
                  "evidence": "repo-tree",
              }
          ],
          "testing_strategy": {
              "failure_mechanism": "Missing CI manual breadcrumb.",
              "burden_balance": "Hermetic routing test runs under 100ms.",
              "scenarios": ["CI manifests surface 15_ci_and_test_harness_engineering.md."],
          },
          "consulted_references": [
              "skills/makeflow/references/02_archaeology_and_planning.md"
          ],
          "applicable_scars": [],
          "notes": "",
      }
      resp = mcp_server.handle_tools_call(
          22,
          "workflow_submit_report",
          {
              "reportType": "archaeology",
              "payload": payload,
              "workspaceDir": ws,
          },
      )
      self.assertFalse(resp["result"].get("isError"), resp)
      data = json.loads(resp["result"]["content"][0]["text"])
      expected_ci = os.path.join(
          PLUGIN_ROOT,
          "skills/makeflow/references/15_ci_and_test_harness_engineering.md",
      )
      self.assertEqual(data["domainManuals"], [expected_ci])
      self.assertIn(expected_ci, data["companionManuals"])


if __name__ == "__main__":
  unittest.main()

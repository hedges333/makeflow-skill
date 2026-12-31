"""Behavioral tests for SQLite Rapid-Regret Miner library and thin CLI wrapper (GH-117, GH-304)."""

import ast
import importlib.util
import inspect
import io
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
from typing import Dict, List, Tuple
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.config.agent_paths import AgentPathRegistry
from lib.config import DEFAULT_BUNDLED_SCAR_DB_TOKEN, DEFAULT_SCAR_DATABASES
from lib.scars.miner import (
    TIER_ID_PREFIXES,
    UPSTREAM_REPO,
    MinedScarRecord,
    ScarConfigStore,
    ScarMinerScript,
    SqliteScarStore,
    UpstreamIssuePublisher,
    validate_mined_scar,
    validate_scar_id,
)
from lib.scars.db import next_tier_scar_id, query_scars


def _sample_record(
    title="Guard Empty Database URLs",
    category="DB",
    circuit_breaker="If URL is empty, halt before opening a connection.",
    wound="An empty database URL opened an unintended local file.",
    trap="Callers assumed configuration loading always returned a valid connection string.",
    reflex="Validate the connection URL before opening a database handle.",
    socratic_probe="Did you validate the database URL before opening a connection?",
    applies_when="",
):
  """Construct a valid Simple English MinedScarRecord fixture."""
  return MinedScarRecord(
      title=title,
      category=category,
      wound=wound,
      trap=trap,
      circuit_breaker=circuit_breaker,
      reflex=reflex,
      socratic_probe=socratic_probe,
      applies_when=applies_when,
  )


def _isolated_env(home_dir, extra=None):
  """Build a minimal isolated environment pointing HOME to a temporary directory."""
  env = {
      "HOME": home_dir,
      "PATH": os.environ.get("PATH", ""),
  }
  if extra:
    env.update(extra)
  return env


class TestScarMinerLayerSeparation(unittest.TestCase):
  """Tests SCAR-ARCH-0005, SCAR-ARCH-0008, and SCAR-ARCH-0002 invariants."""

  def test_lib_scar_miner_has_no_shebang_and_no_dead_passthrough_shim(self):
    """Verifies lib/scars/miner.py has no shebang and SqliteScarStore omits pass-through allocate_scar_id."""
    lib_path = os.path.join(REPO_ROOT, "lib", "scars", "miner.py")
    with open(lib_path, "r", encoding="utf-8") as fh:
      first_line = fh.readline()
    self.assertFalse(first_line.startswith("#!"))
    self.assertFalse(hasattr(SqliteScarStore, "allocate_scar_id"))

  def test_scripts_scar_miner_is_thin_executable_wrapper(self):
    """Verifies scripts/scar_miner.py is executable with zero local defs/classes."""
    script_path = os.path.join(REPO_ROOT, "scripts", "scar_miner.py")
    self.assertTrue(os.path.isfile(script_path))
    mode = os.stat(script_path).st_mode
    self.assertTrue(bool(mode & stat.S_IXUSR), "scripts/scar_miner.py must be executable")

    with open(script_path, "r", encoding="utf-8") as fh:
      source = fh.read()
    self.assertTrue(source.startswith("#!/usr/bin/env python3"))
    self.assertIn("sys.exit(ScarMinerScript().execute())", source)

    tree = ast.parse(source, filename=script_path)
    local_defs = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    self.assertEqual(local_defs, [])

    spec = importlib.util.spec_from_file_location("scar_miner_wrapper", script_path)
    self.assertIsNotNone(spec)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    self.assertIn("ScarMinerScript", module.__all__)
    self.assertIn("SqliteScarStore", module.__all__)
    self.assertIs(module.ScarMinerScript, ScarMinerScript)
    self.assertIs(module.SqliteScarStore, SqliteScarStore)


class TestValidationAndScarIdRules(unittest.TestCase):
  """Tests scar record validation, category guards, and explicit --id validation."""

  def test_validate_mined_scar_accepts_valid_and_rejects_invalid(self):
    """Verifies validation enforces four-part anatomy, Simple English, and Socratic probe rules."""
    self.assertEqual(validate_mined_scar(_sample_record()), [])
    self.assertEqual(validate_mined_scar(_sample_record(circuit_breaker="")), [])

    bad_probe = _sample_record(socratic_probe="This probe has no question mark.")
    self.assertTrue(any("?" in err for err in validate_mined_scar(bad_probe)))

    bad_contraction = _sample_record(
        wound="It's broken because tests don't isolate state."
    )
    self.assertTrue(
        any("contraction" in err.lower() for err in validate_mined_scar(bad_contraction))
    )

    missing_title = _sample_record(title="   ")
    self.assertTrue(
        any("title" in err.lower() for err in validate_mined_scar(missing_title))
    )

    for bad_cat in ("", "../evil", "foo/bar", "a\\b", "proc\x00"):
      with self.subTest(bad_cat=bad_cat):
        self.assertTrue(validate_mined_scar(_sample_record(category=bad_cat)))

    for bad_applies in ("Target 30\nExtra", "Target 30\rExtra"):
      with self.subTest(bad_applies=bad_applies):
        errors = validate_mined_scar(_sample_record(applies_when=bad_applies))
        self.assertTrue(any("applies_when" in err for err in errors))

  def test_validate_scar_id_accepts_canonical_and_rejects_malformed(self):
    """Verifies explicit scar ID validation accepts canonical forms and rejects malformed values."""
    self.assertEqual(validate_scar_id("SCAR-ARCH-0001"), "SCAR-ARCH-0001")
    self.assertEqual(validate_scar_id("scar-local-data-0001"), "SCAR-LOCAL-DATA-0001")
    self.assertEqual(
        validate_scar_id("SCAR-LANG-PYTHON-ARCH-0005"),
        "SCAR-LANG-PYTHON-ARCH-0005",
    )
    self.assertEqual(validate_scar_id("SCAR-TEST-0045"), "SCAR-TEST-0045")

    for bad_id in (
        "",
        "   ",
        "NOT-A-SCAR",
        "SCAR-ARCH",
        "SCAR-123",
        "SCAR-ARCH-01 extra",
        "../SCAR-ARCH-01",
        "SCAR-ARCH-0001\n",
    ):
      with self.subTest(bad_id=bad_id):
        with self.assertRaises(ValueError):
          validate_scar_id(bad_id)


class TestSqliteScarStoreAndConfigStore(unittest.TestCase):
  """Tests SQLite tier saves, explicit --id upserts, FTS5 refresh, and save-config persistence."""

  def test_sqlite_tier_saves_enrichment_and_fts5_searchability(self):
    """Verifies project, user, and custom SQLite saves allocate IDs, populate raw_hash/metadata, and update FTS5."""
    with tempfile.TemporaryDirectory() as tmp_root:
      store = SqliteScarStore()
      self.assertEqual(TIER_ID_PREFIXES["project"], "LOCAL")
      self.assertEqual(TIER_ID_PREFIXES["user"], "USER")
      self.assertEqual(TIER_ID_PREFIXES["custom"], "CUSTOM")

      proj_db = os.path.join(tmp_root, "workspace", ".workflow", "scars", "scars_registry.db")
      first = store.save_scar(
          proj_db,
          _sample_record(
              title="First Python SQLite Guard",
              category="DB",
              wound="Python sqlite3 connection leaked temporary handles.",
              reflex="Close Python sqlite3 handles inside a finally block.",
              socratic_probe="Did you close sqlite3 handles in a finally block?",
          ),
          tier="project",
      )
      second = store.save_scar(
          proj_db,
          _sample_record(title="Second DB Guard", category="DB", circuit_breaker=""),
          tier="project",
      )
      self.assertEqual(first["scarId"], "SCAR-LOCAL-DB-0001")
      self.assertEqual(second["scarId"], "SCAR-LOCAL-DB-0002")
      self.assertEqual(first["dbPath"], proj_db)
      self.assertEqual(first["source"], "local")
      self.assertFalse(first["updated"])
      self.assertTrue(os.path.isfile(proj_db))

      # next_tier_scar_id expands tilde paths safely (NBO-1)
      with mock.patch.dict(os.environ, _isolated_env(tmp_root), clear=True):
        self.assertEqual(
            next_tier_scar_id(
                "~/workspace/.workflow/scars/scars_registry.db", "DB", tier="project"
            ),
            "SCAR-LOCAL-DB-0003",
        )

      conn = sqlite3.connect(proj_db)
      try:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r[0] for r in cur.fetchall()}
        self.assertTrue({"scars", "scars_fts", "meta"}.issubset(tables))

        cur.execute(
            "SELECT raw_wound, raw_hash, keywords, languages, workflow_phases, source "
            "FROM scars WHERE id = 'SCAR-LOCAL-DB-0001'"
        )
        row = cur.fetchone()
        self.assertIsNotNone(row)
        self.assertIn("sqlite3", row[0])
        self.assertEqual(len(row[1]), 64)
        self.assertTrue(json.loads(row[2]))
        self.assertIn("python", json.loads(row[3]))
        self.assertTrue(json.loads(row[4]))
        self.assertEqual(row[5], "local")
      finally:
        conn.close()

      hits = query_scars(proj_db, query="sqlite3", language="python", limit=5)
      self.assertEqual([h["id"] for h in hits], ["SCAR-LOCAL-DB-0001"])

      user_db = os.path.join(tmp_root, "home", ".claude", "plugin_data", "makeflow", "scars_registry.db")
      custom_db = os.path.join(tmp_root, "shared_team", "team.db")
      user_res = store.save_scar(user_db, _sample_record(category="PROC"), tier="user")
      custom_res = store.save_scar(custom_db, _sample_record(category="TEST"), tier="custom")
      self.assertEqual(user_res["scarId"], "SCAR-USER-PROC-0001")
      self.assertEqual(user_res["source"], "user")
      self.assertEqual(custom_res["scarId"], "SCAR-CUSTOM-TEST-0001")
      self.assertEqual(custom_res["source"], "custom")

  def test_explicit_id_override_idempotent_upsert_and_fts5_refresh(self):
    """Verifies --id override inserts exact ID, updates in place on re-save, and purges stale FTS5 tokens."""
    with tempfile.TemporaryDirectory() as tmp_root:
      store = SqliteScarStore()
      proj_db = os.path.join(tmp_root, "workspace", ".workflow", "scars", "scars_registry.db")

      ins = store.save_scar(
          proj_db,
          _sample_record(
              title="Initial Override TokenAlpha",
              category="ARCH",
              wound="Initial failure mentioning tokenalpha_only.",
              reflex="Handle tokenalpha_only safely.",
              socratic_probe="Did you handle tokenalpha_only safely?",
          ),
          tier="project",
          scar_id="SCAR-ARCH-0001",
      )
      self.assertEqual(ins["scarId"], "SCAR-ARCH-0001")
      self.assertFalse(ins["updated"])
      self.assertEqual(
          [r["id"] for r in query_scars(proj_db, query="tokenalpha_only", limit=5)],
          ["SCAR-ARCH-0001"],
      )

      upd = store.save_scar(
          proj_db,
          _sample_record(
              title="Updated Override TokenBeta",
              category="ARCH",
              wound="Updated failure mentioning tokenbeta_only.",
              reflex="Handle tokenbeta_only safely.",
              socratic_probe="Did you handle tokenbeta_only safely?",
          ),
          tier="project",
          scar_id="SCAR-ARCH-0001",
      )
      self.assertEqual(upd["scarId"], "SCAR-ARCH-0001")
      self.assertTrue(upd["updated"])

      conn = sqlite3.connect(proj_db)
      try:
        count = conn.execute("SELECT COUNT(*) FROM scars").fetchone()[0]
      finally:
        conn.close()
      self.assertEqual(count, 1)

      self.assertEqual(query_scars(proj_db, query="tokenalpha_only", limit=5), [])
      beta_hits = query_scars(proj_db, query="tokenbeta_only", limit=5)
      self.assertEqual(len(beta_hits), 1)
      self.assertEqual(beta_hits[0]["title"], "Updated Override TokenBeta")

  def test_validation_rejects_malformed_id_or_payload_before_mutating_sqlite(self):
    """Verifies invalid --id, invalid record, or invalid db_path never creates or mutates SQLite files."""
    with tempfile.TemporaryDirectory() as tmp_root:
      store = SqliteScarStore()
      db_path = os.path.join(tmp_root, "never_created.db")

      with self.assertRaises(ValueError):
        store.save_scar(db_path, _sample_record(), tier="project", scar_id="BAD-ID")
      self.assertFalse(os.path.exists(db_path))

      bad_rec = _sample_record(socratic_probe="Missing question mark.")
      with self.assertRaises(ValueError):
        store.save_scar(db_path, bad_rec, tier="project", scar_id="SCAR-ARCH-0001")
      self.assertFalse(os.path.exists(db_path))

      for bad_db in ("", "   ", None, os.path.join(tmp_root, "bad\x00.db"), tmp_root):
        with self.subTest(bad_db=bad_db):
          with self.assertRaises(ValueError):
            store.save_scar(bad_db, _sample_record(), tier="project")  # type: ignore[arg-type]

  def test_scar_config_store_persists_scars_databases_without_clobbering_keys(self):
    """Verifies save-config updates scars.databases before bundled DB or appends if bundled omitted."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(fake_home, "my_workspace")
      os.makedirs(ws_dir, exist_ok=True)

      registry = AgentPathRegistry(home_dir=fake_home)
      cfg_store = ScarConfigStore(registry=registry)

      # Local config omits bundled DB -> new DB appends at end
      local_cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg_path), exist_ok=True)
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "workers": {"tdd-worker": {"mode": "subagent", "model": "pro"}},
                "ci": {"quiescenceSeconds": 0},
                "scars": {"databases": [".workflow/scars/scars_registry.db"]},
            },
            fh,
        )

      # Global config lacks scars.databases -> seeds from DEFAULT_SCAR_DATABASES and inserts before bundled
      global_cfg_path = registry.get_profile("cursor").global_config_path
      os.makedirs(os.path.dirname(global_cfg_path), exist_ok=True)
      with open(global_cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"state": {"completedCardAction": "archive"}}, fh)

      team_db_a = os.path.join(tmp_root, "shared_team", "team_a.db")
      team_db_b = os.path.join(tmp_root, "shared_team", "team_b.db")

      # Tilde workspace_dir resolves against registry.home_dir (NBO-1)
      res_both = cfg_store.add_scar_database(
          team_db_a,
          scope="both",
          workspace_dir="~/my_workspace",
          agent="cursor",
      )
      self.assertEqual(set(res_both["updatedFiles"]), {global_cfg_path, local_cfg_path})

      # Re-adding is idempotent
      cfg_store.add_scar_database(
          team_db_a, scope="project-local", workspace_dir=ws_dir, agent="cursor"
      )
      cfg_store.add_scar_database(
          team_db_b, scope="user-global", workspace_dir=ws_dir, agent="cursor"
      )

      with open(local_cfg_path, "r", encoding="utf-8") as fh:
        local_data = json.load(fh)
      self.assertEqual(
          local_data["workers"]["tdd-worker"],
          {"mode": "subagent", "model": "pro"},
      )
      self.assertEqual(
          local_data["scars"]["databases"],
          [".workflow/scars/scars_registry.db", team_db_a],
      )
      self.assertNotIn("extraDatabases", local_data["scars"])

      with open(global_cfg_path, "r", encoding="utf-8") as fh:
        global_data = json.load(fh)
      self.assertEqual(global_data["state"]["completedCardAction"], "archive")
      self.assertEqual(
          global_data["scars"]["databases"],
          [
              DEFAULT_SCAR_DATABASES[0],
              DEFAULT_SCAR_DATABASES[1],
              team_db_a,
              team_db_b,
              DEFAULT_BUNDLED_SCAR_DB_TOKEN,
          ],
      )

      with self.assertRaises(ValueError):
        cfg_store.add_scar_database(team_db_a, scope="invalid-scope", workspace_dir=ws_dir)

  def test_scar_config_store_error_paths(self):
    """Verifies ScarConfigStore rejects invalid paths, missing workspace_dir, and corrupt/non-dict JSON (BLOCKER-2)."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      registry = AgentPathRegistry(home_dir=fake_home)
      cfg_store = ScarConfigStore(registry=registry)

      for bad_db in ("", "   ", None, os.path.join(ws_dir, "bad\x00.db")):
        with self.subTest(bad_db=bad_db):
          with self.assertRaises(ValueError):
            cfg_store.add_scar_database(
                bad_db, scope="user-global", workspace_dir=ws_dir  # type: ignore[arg-type]
            )

      for bad_ws in (None, "", "   ", os.path.join(ws_dir, "bad\x00ws")):
        with self.subTest(bad_ws=bad_ws):
          with self.assertRaises(ValueError):
            cfg_store.add_scar_database(
                os.path.join(fake_home, "team.db"),
                scope="project-local",
                workspace_dir=bad_ws,  # type: ignore[arg-type]
            )

      local_cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg_path), exist_ok=True)
      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        fh.write("{corrupt json")
      with self.assertRaises(json.JSONDecodeError):
        cfg_store.add_scar_database(
            os.path.join(fake_home, "team.db"),
            scope="project-local",
            workspace_dir=ws_dir,
        )

      with open(local_cfg_path, "w", encoding="utf-8") as fh:
        json.dump(["not", "a", "dict"], fh)
      with self.assertRaises(ValueError):
        cfg_store.add_scar_database(
            os.path.join(fake_home, "team.db"),
            scope="project-local",
            workspace_dir=ws_dir,
        )


class TestUpstreamIssuePublisher(unittest.TestCase):
  """Tests gh auth preflight, tier+built-in integer-ID stripping, --approved gate, and failure paths."""

  def test_format_issue_payload_strips_tier_builtin_and_lang_integer_ids(self):
    """Verifies upstream payload strips SCAR-LOCAL-*, SCAR-ARCH-0001, and SCAR-LANG-PYTHON-ARCH-0001 IDs."""
    publisher = UpstreamIssuePublisher()
    self.assertEqual(publisher.repo, UPSTREAM_REPO)

    cases = [
        ("SCAR-LOCAL-DATA-0001: Track Fenced Code Blocks", "SCAR-LOCAL-DATA-0001"),
        ("SCAR-ARCH-0001: Premature Abstraction Guard", "SCAR-ARCH-0001"),
        ("SCAR-LANG-PYTHON-ARCH-0001: Python Layer Separation", "SCAR-LANG-PYTHON-ARCH-0001"),
    ]
    for raw_title, forbidden_id in cases:
      with self.subTest(raw_title=raw_title):
        rec = _sample_record(
            title=raw_title,
            category="ARCH",
            wound=f"Failure recorded under {forbidden_id} in local registry.",
            trap=f"Overrides referencing {forbidden_id} leaked assigned integer IDs.",
            circuit_breaker=f"If {forbidden_id} appears in draft text, strip it first.",
            reflex=f"Always strip {forbidden_id} while keeping SCAR-TEST-0045 references.",
            socratic_probe=f"Did you strip {forbidden_id} before opening an upstream issue?",
        )
        payload = publisher.format_issue_payload(rec)
        self.assertNotIn(forbidden_id, payload["title"])
        self.assertNotIn(forbidden_id, payload["body"])
        self.assertIn("SCAR-TEST-0045", payload["body"])

    for id_only in ("SCAR-LOCAL-DB-0042", "SCAR-ARCH-0001:", "SCAR-LANG-PYTHON-ARCH-0001 - "):
      with self.subTest(id_only=id_only):
        with self.assertRaises(ValueError):
          publisher.format_issue_payload(_sample_record(title=id_only))

  def test_check_access_handles_missing_gh_unauth_and_ready(self):
    """Verifies preflight handles missing gh binary, unauthenticated state, and full access (BLOCKER-2)."""
    publisher = UpstreamIssuePublisher()
    with mock.patch("shutil.which", return_value=None):
      res_missing = publisher.check_access()
      self.assertFalse(res_missing["ready"])
      self.assertFalse(res_missing["ghInstalled"])

    with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
        "subprocess.run",
        return_value=mock.MagicMock(returncode=1, stdout="", stderr="not logged in"),
    ):
      res_unauth = publisher.check_access()
      self.assertFalse(res_unauth["ready"])
      self.assertTrue(res_unauth["ghInstalled"])
      self.assertFalse(res_unauth["authenticated"])

    def _ok_subp(cmd, **kwargs):
      if cmd[:3] == ["gh", "auth", "status"]:
        return mock.MagicMock(returncode=0, stdout="Logged in", stderr="")
      if cmd[:3] == ["gh", "repo", "view"]:
        return mock.MagicMock(
            returncode=0,
            stdout='{"nameWithOwner":"hedges333/makeflow-skill"}',
            stderr="",
        )
      return mock.MagicMock(returncode=0, stdout="", stderr="")

    with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
        "subprocess.run", side_effect=_ok_subp
    ):
      res_ready = publisher.check_access()
      self.assertTrue(res_ready["ready"])
      self.assertTrue(res_ready["authenticated"])
      self.assertTrue(res_ready["repoAccessible"])

  def test_submit_issue_requires_approval_and_uses_body_file(self):
    """Verifies unapproved submit is blocked and approved submit passes --body-file via temp dir."""
    publisher = UpstreamIssuePublisher()
    rec = _sample_record(title="SCAR-ARCH-0001: Guard Empty URLs")

    with mock.patch("subprocess.run") as run_mock:
      with self.assertRaises(PermissionError):
        publisher.submit_issue(rec, approved=False)
      run_mock.assert_not_called()

    captured_body = {}

    def _mock_create(cmd, **kwargs):
      if cmd[:3] == ["gh", "auth", "status"]:
        return mock.MagicMock(returncode=0, stdout="Logged in", stderr="")
      if cmd[:3] == ["gh", "repo", "view"]:
        return mock.MagicMock(
            returncode=0, stdout='{"nameWithOwner":"hedges333/makeflow-skill"}', stderr=""
        )
      if cmd[:3] == ["gh", "issue", "create"]:
        self.assertIn("--body-file", cmd)
        body_path = cmd[cmd.index("--body-file") + 1]
        captured_body["path"] = body_path
        with open(body_path, "r", encoding="utf-8") as fh:
          captured_body["text"] = fh.read()
        return mock.MagicMock(
            returncode=0,
            stdout="https://github.com/hedges333/makeflow-skill/issues/999\n",
            stderr="",
        )
      return mock.MagicMock(returncode=1, stdout="", stderr="unexpected")

    with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
        "subprocess.run", side_effect=_mock_create
    ):
      result = publisher.submit_issue(rec, approved=True)

    self.assertTrue(result["submitted"])
    self.assertNotIn("SCAR-ARCH-0001", result["title"])
    self.assertNotIn("SCAR-ARCH-0001", captured_body["text"])
    self.assertFalse(os.path.exists(captured_body["path"]))

  def test_repo_validation_failure_paths_and_subprocess_timeouts(self):
    """Verifies owner/repo validation, timeout=30, TimeoutExpired/OSError handling, and gh failure paths (BLOCKER-2)."""
    for bad_repo in ("-flag", "-owner/repo", "noslash", "a/b/c", "", "owner/bad repo"):
      with self.subTest(bad_repo=bad_repo):
        with self.assertRaises(ValueError):
          UpstreamIssuePublisher(repo=bad_repo)

    publisher = UpstreamIssuePublisher(repo="org_1.2/repo-3.4")
    self.assertEqual(publisher.repo, "org_1.2/repo-3.4")

    # gh repo view inaccessible + verify timeout=30 passed
    seen_timeouts = []

    def _repo_inaccessible(cmd, **kwargs):
      seen_timeouts.append(kwargs.get("timeout"))
      if cmd[:3] == ["gh", "auth", "status"]:
        return mock.MagicMock(returncode=0, stdout="ok", stderr="")
      return mock.MagicMock(returncode=1, stdout="", stderr="HTTP 404")

    with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
        "subprocess.run", side_effect=_repo_inaccessible
    ):
      res = publisher.check_access()
    self.assertFalse(res["ready"])
    self.assertTrue(res["authenticated"])
    self.assertFalse(res["repoAccessible"])
    self.assertEqual(seen_timeouts, [30, 30])

    # TimeoutExpired on gh auth status returns structured ready=False
    with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
        "subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["gh", "auth", "status"], timeout=30),
    ):
      res_timeout = publisher.check_access()
    self.assertFalse(res_timeout["ready"])
    self.assertFalse(res_timeout["authenticated"])

    # OSError on gh repo view returns structured ready=False
    def _repo_oserror(cmd, **kwargs):
      if cmd[:3] == ["gh", "auth", "status"]:
        return mock.MagicMock(returncode=0, stdout="ok", stderr="")
      raise OSError("exec error")

    with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
        "subprocess.run", side_effect=_repo_oserror
    ):
      res_oserr = publisher.check_access()
    self.assertFalse(res_oserr["ready"])
    self.assertTrue(res_oserr["authenticated"])
    self.assertFalse(res_oserr["repoAccessible"])

    # submit_issue rejects invalid scar before calling gh
    invalid_rec = MinedScarRecord(
        title="Bad Scar",
        category="DB",
        wound="Wound.",
        trap="Trap.",
        reflex="Reflex.",
        socratic_probe="Missing question mark.",
    )
    with mock.patch("subprocess.run") as run_mock:
      with self.assertRaises(ValueError):
        publisher.submit_issue(invalid_rec, approved=True)
      run_mock.assert_not_called()

    # submit_issue converts gh issue create non-zero exit into RuntimeError and passes timeout=30
    create_timeouts = []

    def _create_fails(cmd, **kwargs):
      create_timeouts.append(kwargs.get("timeout"))
      if cmd[:3] == ["gh", "issue", "create"]:
        return mock.MagicMock(returncode=1, stdout="", stderr="permission denied")
      return mock.MagicMock(returncode=0, stdout="ok", stderr="")

    with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
        "subprocess.run", side_effect=_create_fails
    ):
      with self.assertRaises(RuntimeError):
        publisher.submit_issue(_sample_record(), approved=True)
    self.assertEqual(create_timeouts, [30, 30, 30])

    # submit_issue converts gh issue create TimeoutExpired/OSError into RuntimeError
    for exc in (
        subprocess.TimeoutExpired(cmd=["gh", "issue", "create"], timeout=30),
        OSError("spawn failed"),
    ):
      def _create_raises(cmd, _exc=exc, **kwargs):
        if cmd[:3] == ["gh", "issue", "create"]:
          raise _exc
        return mock.MagicMock(returncode=0, stdout="ok", stderr="")

      with self.subTest(exc=type(exc).__name__):
        with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
            "subprocess.run", side_effect=_create_raises
        ):
          with self.assertRaises(RuntimeError):
            publisher.submit_issue(_sample_record(), approved=True)


class TestScarMinerScriptSubcommands(unittest.TestCase):
  """Tests all five explicit BaseScript CLI subcommands for SQLite storage (GH-304)."""

  def test_all_five_subcommands_via_execute(self):
    """Verifies paths, save (with --id/--custom-db), save-config (--db), upstream-check, upstream-submit."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(tmp_root, "workspace")
      plugin_root = os.path.join(tmp_root, "plugin_root")
      custom_db = os.path.join(tmp_root, "shared_team", "team.db")
      for d in (fake_home, ws_dir, plugin_root):
        os.makedirs(d, exist_ok=True)
      spokes_dir = os.path.join(plugin_root, "skills", "makeflow", "references", "scars")
      os.makedirs(spokes_dir, exist_ok=True)
      spoke_file = os.path.join(spokes_dir, "process.md")
      with open(spoke_file, "w", encoding="utf-8") as fh:
        fh.write("# Process\n")

      # 1. paths subcommand emits process_scars_dir, process_scar_files, project_db, user_db, bundled_db, configured_databases, existing_databases
      with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
        out, err = io.StringIO(), io.StringIO()
        rc = ScarMinerScript().execute(
            args=[
                "paths",
                "--workspace",
                ws_dir,
                "--agent",
                "claude",
                "--home",
                fake_home,
                "--plugin-root",
                plugin_root,
            ],
            stdout=out,
            stderr=err,
        )
      self.assertEqual(rc, 0, msg=err.getvalue())
      paths_data = json.loads(out.getvalue())
      expected_proj_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
      expected_user_db = os.path.join(
          fake_home, ".claude", "plugin_data", "makeflow", "scars_registry.db"
      )
      expected_bundled_db = os.path.join(
          plugin_root, "skills", "makeflow", "data", "scars_registry.db"
      )
      self.assertEqual(paths_data["process_scars_dir"], spokes_dir)
      self.assertEqual(paths_data["process_scar_files"], [spoke_file])
      self.assertEqual(paths_data["project_db"], expected_proj_db)
      self.assertEqual(paths_data["user_db"], expected_user_db)
      self.assertEqual(paths_data["bundled_db"], expected_bundled_db)
      self.assertEqual(
          paths_data["configured_databases"],
          [expected_proj_db, expected_user_db, expected_bundled_db],
      )
      self.assertEqual(paths_data["existing_databases"], [])

      # 2a. save --tier project with explicit --id override
      common_flags = [
          "--title",
          "Guard Empty URLs",
          "--category",
          "DB",
          "--wound",
          "An empty database URL opened an unintended local file.",
          "--trap",
          "Callers assumed configuration always returned a connection string.",
          "--circuit-breaker",
          "If URL is empty, stop before opening a handle.",
          "--reflex",
          "Validate the connection URL before opening a handle.",
          "--socratic-probe",
          "Did you validate the database URL before opening a handle?",
      ]
      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "save",
              "--tier",
              "project",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--id",
              "SCAR-ARCH-0001",
          ]
          + common_flags,
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      save_data = json.loads(out.getvalue())
      self.assertEqual(save_data["scarId"], "SCAR-ARCH-0001")
      self.assertEqual(save_data["dbPath"], expected_proj_db)
      self.assertTrue(os.path.isfile(expected_proj_db))

      # 2b. save --tier user
      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=["save", "--tier", "user", "--agent", "claude", "--home", fake_home]
          + common_flags,
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      user_save = json.loads(out.getvalue())
      self.assertEqual(user_save["scarId"], "SCAR-USER-DB-0001")
      self.assertEqual(user_save["dbPath"], expected_user_db)

      # 2c. save --tier custom with --custom-db (and failure when missing --custom-db)
      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=["save", "--tier", "custom", "--custom-db", custom_db] + common_flags,
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      custom_save = json.loads(out.getvalue())
      self.assertEqual(custom_save["scarId"], "SCAR-CUSTOM-DB-0001")
      self.assertEqual(custom_save["dbPath"], custom_db)

      out_bad, err_bad = io.StringIO(), io.StringIO()
      rc_bad = ScarMinerScript().execute(
          args=["save", "--tier", "custom"] + common_flags,
          stdout=out_bad,
          stderr=err_bad,
      )
      self.assertNotEqual(rc_bad, 0)
      self.assertIn("--custom-db", err_bad.getvalue())

      # 3. save-config --db --scope both
      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "save-config",
              "--db",
              custom_db,
              "--scope",
              "both",
              "--workspace",
              ws_dir,
              "--agent",
              "claude",
              "--home",
              fake_home,
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      cfg_res = json.loads(out.getvalue())
      self.assertEqual(cfg_res["scope"], "both")
      self.assertEqual(cfg_res["database"], custom_db)
      self.assertEqual(len(cfg_res["updatedFiles"]), 2)

      # 4 & 5. upstream-check and upstream-submit
      def _ok_gh(cmd, **kwargs):
        if cmd[:3] == ["gh", "issue", "create"]:
          return mock.MagicMock(
              returncode=0,
              stdout="https://github.com/hedges333/makeflow-skill/issues/777\n",
              stderr="",
          )
        return mock.MagicMock(returncode=0, stdout="ok", stderr="")

      with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch(
          "subprocess.run", side_effect=_ok_gh
      ):
        out, err = io.StringIO(), io.StringIO()
        rc = ScarMinerScript().execute(args=["upstream-check"], stdout=out, stderr=err)
        self.assertEqual(rc, 0, msg=err.getvalue())
        self.assertTrue(json.loads(out.getvalue())["ready"])

        out_un, err_un = io.StringIO(), io.StringIO()
        rc_un = ScarMinerScript().execute(
            args=["upstream-submit"] + common_flags, stdout=out_un, stderr=err_un
        )
        self.assertNotEqual(rc_un, 0)
        self.assertIn("--approved", err_un.getvalue())

        out_ok, err_ok = io.StringIO(), io.StringIO()
        rc_ok = ScarMinerScript().execute(
            args=[
                "upstream-submit",
                "--approved",
                "--title",
                "SCAR-LANG-PYTHON-DB-0001: Guard Empty URLs",
                "--category",
                "DB",
                "--wound",
                "An empty database URL opened an unintended local file.",
                "--trap",
                "Callers assumed configuration always returned a connection string.",
                "--reflex",
                "Validate the connection URL before opening a handle.",
                "--socratic-probe",
                "Did you validate the database URL before opening a handle?",
            ],
            stdout=out_ok,
            stderr=err_ok,
        )
        self.assertEqual(rc_ok, 0, msg=err_ok.getvalue())
        sub_res = json.loads(out_ok.getvalue())
        self.assertTrue(sub_res["submitted"])
        self.assertNotIn("SCAR-LANG-PYTHON-DB-0001", sub_res["title"])

  def test_cli_json_file_snake_camel_overrides_and_non_object_rejection(self):
    """Verifies --json-file supports snake_case and camelCase, CLI overrides, and rejects non-objects (BLOCKER-2)."""
    with tempfile.TemporaryDirectory() as ws_dir, tempfile.TemporaryDirectory() as fake_home:
      snake_path = os.path.join(fake_home, "snake.json")
      with open(snake_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "title": "Snake Case Scar",
                "category": "DB",
                "wound": "An empty database URL opened an unintended local file.",
                "trap": "Callers assumed configuration always returned a connection string.",
                "circuit_breaker": "If URL is empty, halt before connecting.",
                "permanent_reflex": "Validate the connection URL before opening a handle.",
                "socratic_probe": "Did you validate the database URL before connecting?",
                "applies_when": "Target 30: tdd",
            },
            fh,
        )

      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "save",
              "--tier",
              "project",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--json-file",
              snake_path,
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      snake_res = json.loads(out.getvalue())
      self.assertEqual(snake_res["scarId"], "SCAR-LOCAL-DB-0001")

      camel_path = os.path.join(fake_home, "camel.json")
      with open(camel_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "title": "Original Camel Title",
                "category": "TEST",
                "wound": "Tests wrote files into the workspace root.",
                "trap": "Tests skipped temporary directories.",
                "circuitBreaker": "If writing test files, stop before using CWD.",
                "permanentReflex": "Use TemporaryDirectory for every test file write.",
                "socraticProbe": "Does this test use TemporaryDirectory?",
                "appliesWhen": "Target 30: tdd",
            },
            fh,
        )
      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "save",
              "--tier",
              "project",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--json-file",
              camel_path,
              "--title",
              "CLI Override Title",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      camel_res = json.loads(out.getvalue())
      saved_rows = query_scars(camel_res["dbPath"], query=camel_res["scarId"], limit=5)
      self.assertEqual(len(saved_rows), 1)
      self.assertEqual(saved_rows[0]["title"], "CLI Override Title")
      self.assertEqual(saved_rows[0]["appliesWhen"], "Target 30: tdd")

      bad_json_path = os.path.join(fake_home, "array.json")
      with open(bad_json_path, "w", encoding="utf-8") as fh:
        json.dump(["not", "an", "object"], fh)
      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "save",
              "--tier",
              "project",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--json-file",
              bad_json_path,
          ],
          stdout=out,
          stderr=err,
      )
      self.assertNotEqual(rc, 0)
      self.assertIn("JSON object", err.getvalue())

  def test_cli_upstream_check_returns_exit_code_1_when_not_ready(self):
    """Verifies upstream-check CLI returns exit code 1 when gh access is not ready (BLOCKER-2)."""
    with mock.patch("shutil.which", return_value=None):
      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(args=["upstream-check"], stdout=out, stderr=err)
    self.assertEqual(rc, 1)
    payload = json.loads(out.getvalue())
    self.assertFalse(payload["ready"])
    self.assertFalse(payload["ghInstalled"])

  def test_save_scar_signature_invariance_and_paths_context_cwd_isolation(self):
    """Verifies SqliteScarStore.save_scar stays free of path context and paths subcommand isolates CWD (GH-319)."""
    save_sig = inspect.signature(SqliteScarStore.save_scar)
    self.assertEqual(
        list(save_sig.parameters.keys()),
        ["self", "db_path", "record", "tier", "scar_id"],
    )
    for forbidden in ("home_dir", "agent", "context"):
      self.assertNotIn(forbidden, save_sig.parameters)

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(tmp_root, "workspace")
      plugin_root = os.path.join(tmp_root, "plugin_root")
      ambient_db = os.path.join(tmp_root, "ambient_cwd.db")
      for d in (fake_home, ws_dir, plugin_root):
        os.makedirs(d, exist_ok=True)
      local_cfg = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(local_cfg), exist_ok=True)
      with open(local_cfg, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "scars": {
                    "databases": [
                        ".workflow/scars/scars_registry.db",
                        ambient_db,
                        "{agent_data}/scars_registry.db",
                        "{plugin_root}/skills/makeflow/data/scars_registry.db",
                    ]
                }
            },
            fh,
        )

      prev_cwd = os.getcwd()
      try:
        os.chdir(ws_dir)
        with mock.patch.dict(os.environ, _isolated_env(fake_home), clear=True):
          out, err = io.StringIO(), io.StringIO()
          rc = ScarMinerScript().execute(
              args=[
                  "paths",
                  "--agent",
                  "claude",
                  "--home",
                  fake_home,
                  "--plugin-root",
                  plugin_root,
              ],
              stdout=out,
              stderr=err,
          )
      finally:
        os.chdir(prev_cwd)

      self.assertEqual(rc, 0, msg=err.getvalue())
      data = json.loads(out.getvalue())
      self.assertIsNone(data["project_db"])
      self.assertNotIn(ambient_db, data["configured_databases"])
      self.assertEqual(
          data["user_db"],
          os.path.join(
              fake_home, ".claude", "plugin_data", "makeflow", "scars_registry.db"
          ),
      )


class TestRepositoryMigrationVerification(unittest.TestCase):
  """Verifies SCAR-LOCAL-DATA-0001 promotion to bundled SCAR-DATA-0014 and local DB retirement (GH-303, GH-304)."""

  def test_scar_local_data_0001_promoted_to_bundled_db_and_project_local_db_retired(self):
    """Verifies legacy data.md and .workflow/scars/scars_registry.db are absent while SCAR-DATA-0014 lives in bundled DB."""
    legacy_md = os.path.join(REPO_ROOT, ".workflow", "scars", "data.md")
    project_db = os.path.join(REPO_ROOT, ".workflow", "scars", "scars_registry.db")
    bundled_db = os.path.join(
        REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    self.assertFalse(
        os.path.exists(legacy_md),
        "Obsolete .workflow/scars/data.md must stay deleted.",
    )
    self.assertFalse(
        os.path.exists(project_db),
        "Retired .workflow/scars/scars_registry.db must not exist in makeflow-skill.",
    )
    self.assertTrue(
        os.path.isfile(bundled_db),
        "Bundled skills/makeflow/data/scars_registry.db must exist.",
    )
    hits = query_scars(
        bundled_db,
        query="fenced code block",
        category="DATA",
        language="universal",
        limit=5,
    )
    ids = [h["id"] for h in hits]
    self.assertIn("SCAR-DATA-0014", ids)
    promoted = next(h for h in hits if h["id"] == "SCAR-DATA-0014")
    self.assertEqual(promoted["category"], "DATA")
    self.assertEqual(promoted["source"], "makeflow")
    self.assertIsNone(promoted["originalId"])
    self.assertTrue(promoted["keywords"])
    self.assertTrue(promoted["workflowPhases"])
    self.assertIn("fenced", promoted["circuitBreaker"].lower())

    canon_hits = query_scars(bundled_db, query="SCAR-DATA-0014", limit=5)
    self.assertEqual([h["id"] for h in canon_hits], ["SCAR-DATA-0014"])

  def test_audit_and_closeout_cli_subcommands(self):
    """GH-402: Verifies scar_miner.py audit and closeout CLI subcommands seal 90_scar_mining_receipt.json."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"ticketId": "GH-402"}, fh)
      with open(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "round": 1,
                "verdict": "REJECTED",
                "blockers": [
                    {
                        "id": "BLK-1",
                        "pillar": "Architecture",
                        "location": "lib/scars/miner.py:1",
                        "wound": "Missing closeout subcommand.",
                        "trap": "Relied on prose only.",
                        "diagnostic_invariant": "Require sealed receipt.",
                    }
                ],
                "non_blocking_observations": [],
            },
            fh,
        )

      # 1. audit subcommand prints structured candidates and Tri-Axis choices
      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=["audit", "--workspace", ws_dir],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      audit_data = json.loads(out.getvalue())
      self.assertEqual(audit_data["ticketId"], "GH-402")
      self.assertEqual(audit_data["regretSignalCount"], 1)
      self.assertEqual(len(audit_data["candidates"]), 1)
      self.assertIn("axis3b", audit_data["triAxisOptions"])

      # 2. closeout --saved seals receipt cleanly (isolated --home preserves SCAR-TEST-0008)
      out2, err2 = io.StringIO(), io.StringIO()
      rc2 = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              ws_dir,
              "--saved",
              "--scar-id",
              "SCAR-LOCAL-PROC-0001",
              "--axis",
              "axis1",
              "--reason",
              "Saved regression rule.",
          ],
          stdout=out2,
          stderr=err2,
      )
      self.assertEqual(rc2, 0, msg=err2.getvalue())
      closeout_data = json.loads(out2.getvalue())
      self.assertEqual(closeout_data["disposition"], "saved")
      self.assertEqual(closeout_data["savedScarIds"], ["SCAR-LOCAL-PROC-0001"])
      self.assertTrue(
          os.path.isfile(
              os.path.join(state_dir, "90_scar_mining_receipt.json")
          )
      )

      # 3. closeout --no-scars rejected when regret signals > 0 (NBO-2)
      out3, err3 = io.StringIO(), io.StringIO()
      rc3 = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              ws_dir,
              "--no-scars",
              "--reason",
              "Trying to skip blockers.",
          ],
          stdout=out3,
          stderr=err3,
      )
      self.assertNotEqual(rc3, 0)

      # 4. closeout --automated seals automatedScarIds cleanly and rejects legacy --graduated (GH-541)
      out4, err4 = io.StringIO(), io.StringIO()
      rc4 = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              ws_dir,
              "--automated",
              "--scar-id",
              "SCAR-LOCAL-PROC-0001",
              "--reason",
              "Automated with PreToolUse gate.",
          ],
          stdout=out4,
          stderr=err4,
      )
      self.assertEqual(rc4, 0, msg=err4.getvalue())
      auto_data = json.loads(out4.getvalue())
      self.assertEqual(auto_data["disposition"], "automated")
      self.assertEqual(auto_data["automatedScarIds"], ["SCAR-LOCAL-PROC-0001"])
      self.assertNotIn("graduatedScarIds", auto_data)

      legacy_err = io.StringIO()
      legacy_rc = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              ws_dir,
              "--graduated",
              "--scar-id",
              "SCAR-LOCAL-PROC-0001",
              "--reason",
              "Legacy flag.",
          ],
          stdout=io.StringIO(),
          stderr=legacy_err,
      )
      self.assertNotEqual(legacy_rc, 0)
      self.assertIn("unrecognized arguments: --graduated", legacy_err.getvalue())

  def test_closeout_cli_surfaces_session_audit_and_updates_history_on_opt_in(self):
    """GH-419: scar_miner.py audit and closeout --update-history surface and persist path-free session_audit."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"ticketId": "GH-419"}, fh)
      with open(
          os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("# Plan\nUse `SCAR-WIRE-0001` and `SCAR-TEST-0008`.\n")

      transcript_path = os.path.join(ws_dir, "session_transcript.jsonl")
      with open(transcript_path, "w", encoding="utf-8") as fh:
        for rec in (
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "workflow_query_scars", "args": {"query": "wire"}}
                ],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "content": json.dumps({
                    "totalResults": 1,
                    "scars": [{"id": "SCAR-WIRE-0001"}],
                }),
            },
            {
                "step_index": 3,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "git push"}}
                ],
            },
            {
                "step_index": 4,
                "type": "GENERIC",
                "content": "tool call denied by pre-tool hook: BLOCKED: T60",
            },
        ):
          fh.write(json.dumps(rec) + "\n")

      with open(
          os.path.join(state_dir, "gate_entry.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"gate": "T90", "transcriptPath": transcript_path}, fh)

      history_path = os.path.join(ws_dir, ".workflow", "history.json")
      with open(history_path, "w", encoding="utf-8") as fh:
        json.dump([{"id": "GH-419", "title": "Scoped session audit"}], fh)

      out_a, err_a = io.StringIO(), io.StringIO()
      rc_a = ScarMinerScript().execute(
          args=["audit", "--workspace", ws_dir],
          stdout=out_a,
          stderr=err_a,
      )
      self.assertEqual(rc_a, 0, msg=err_a.getvalue())
      audit_payload = json.loads(out_a.getvalue())
      self.assertEqual(
          audit_payload["sessionAudit"]["citation_comparison"]["returned_and_cited"],
          ["SCAR-WIRE-0001"],
      )
      self.assertEqual(
          audit_payload["sessionAudit"]["citation_comparison"]["cited_not_returned"],
          ["SCAR-TEST-0008"],
      )
      self.assertEqual(
          audit_payload["sessionAudit"]["flight_recorder"]["pre_tool_denials"], 1
      )

      out_c, err_c = io.StringIO(), io.StringIO()
      rc_c = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              ws_dir,
              "--no-scars",
              "--reason",
              "Clean session.",
              "--update-history",
          ],
          stdout=out_c,
          stderr=err_c,
      )
      self.assertEqual(rc_c, 0, msg=err_c.getvalue())
      closeout_payload = json.loads(out_c.getvalue())
      self.assertTrue(closeout_payload["historyUpdated"])
      self.assertIn("sessionAudit", closeout_payload)

      with open(history_path, "r", encoding="utf-8") as fh:
        history_entries = json.load(fh)
      self.assertIn("session_audit", history_entries[0])
      self.assertNotIn("transcript_path", history_entries[0]["session_audit"])
      self.assertEqual(
          history_entries[0]["session_audit"]["flight_recorder"]["pre_tool_denials"],
          1,
      )


class TestScarMinerPerCandidateCloseoutCli(unittest.TestCase):
  """Focused CLI tests for scar_miner.py audit askQuestionSpec and per-candidate closeout (GH-414)."""

  def _seed_two_blocker_workspace(self, ws_dir: str) -> Tuple[str, str]:
    """Seeds a workspace with 2 critic blockers and a T90 gate_entry pointing at transcript.jsonl."""
    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    with open(
        os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
    ) as fh:
      json.dump({"ticketId": "GH-414"}, fh)
    with open(
        os.path.join(state_dir, "40_critic_review_round1.json"),
        "w",
        encoding="utf-8",
    ) as fh:
      json.dump(
          {
              "round": 1,
              "verdict": "REJECTED",
              "blockers": [
                  {
                      "id": "BLK-1",
                      "pillar": "Architecture",
                      "location": "lib/scars/closeout.py:10",
                      "wound": "Collapsed triage.",
                      "trap": "Single question.",
                      "diagnostic_invariant": "Emit askQuestionSpec.",
                  },
                  {
                      "id": "BLK-2",
                      "pillar": "Verification",
                      "location": "lib/scars/miner.py:20",
                      "wound": "Missing exit code 2.",
                      "trap": "Plain ValueError.",
                      "diagnostic_invariant": "Return exit code 2.",
                  },
              ],
              "non_blocking_observations": [],
          },
          fh,
      )
    transcript_path = os.path.join(ws_dir, "transcript.jsonl")
    with open(
        os.path.join(state_dir, "gate_entry.json"), "w", encoding="utf-8"
    ) as fh:
      json.dump(
          {"gate": "T90", "entryStepIndex": 5, "transcriptPath": transcript_path},
          fh,
      )
    return state_dir, transcript_path

  def test_audit_cli_emits_ask_question_spec_and_next_required_action(self):
    """GH-414: scar_miner.py audit emits copy-ready askQuestionSpec matching regretSignalCount."""
    with tempfile.TemporaryDirectory() as ws_dir:
      self._seed_two_blocker_workspace(ws_dir)
      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=["audit", "--workspace", ws_dir], stdout=out, stderr=err
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      data = json.loads(out.getvalue())
      self.assertEqual(data["regretSignalCount"], 2)
      self.assertEqual(len(data["askQuestionSpec"]), 2)
      self.assertIn("askQuestionSpec", data["nextRequiredAction"])

  def test_closeout_cli_rejects_collapsed_partial_ambiguous_and_shortfall_with_exit_code_2(
      self,
  ):
    """GH-414: scar_miner.py closeout fails closed with exit code 2 on collapsed, partial, ambiguous, or shortfall triage."""
    with tempfile.TemporaryDirectory() as ws_dir:
      _, transcript_path = self._seed_two_blocker_workspace(ws_dir)
      out_a, err_a = io.StringIO(), io.StringIO()
      self.assertEqual(
          ScarMinerScript().execute(
              args=["audit", "--workspace", ws_dir], stdout=out_a, stderr=err_a
          ),
          0,
      )
      audit_data = json.loads(out_a.getvalue())
      spec = audit_data["askQuestionSpec"]

      with open(transcript_path, "w", encoding="utf-8") as fh:
        for rec in (
            {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
            {
                "step_index": 6,
                "type": "PLANNER_RESPONSE",
                "content": audit_data["humanBriefingTemplate"],
                "tool_calls": [{"name": "ask_question", "args": {"questions": [spec[0]]}}],
            },
            {"step_index": 7, "type": "GENERIC", "content": "A1: Save 1 dismiss 2"},
        ):
          fh.write(json.dumps(rec) + "\n")

      bad_invocations = [
          ["--dismissed", "--axis", "axis2", "--reason", "Collapsed."],
          ["--candidate", "1:dismissed:axis2", "--reason", "Partial."],
          [
              "--candidate",
              "1:dismissed:axis2",
              "--candidate",
              "2:dismissed:axis3a",
              "--scar-id",
              "SCAR-LOCAL-PROC-0099",
              "--reason",
              "Ambiguous scar-id.",
          ],
          [
              "--candidate",
              "1:dismissed:axis2",
              "--candidate",
              "2:dismissed:axis3a",
              "--axis",
              "axis2",
              "--reason",
              "Ambiguous axis.",
          ],
      ]
      for extra in bad_invocations:
        out, err = io.StringIO(), io.StringIO()
        rc = ScarMinerScript().execute(
            args=["closeout", "--workspace", ws_dir, "--home", ws_dir] + extra,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc, 2, msg=f"Expected exit 2 for {extra}, got {rc}: {err.getvalue()}")

      out_s, err_s = io.StringIO(), io.StringIO()
      rc_s = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              ws_dir,
              "--transcript",
              transcript_path,
              "--candidate",
              "1:saved:axis1:SCAR-LOCAL-PROC-0001",
              "--candidate",
              "2:dismissed:axis2",
              "--reason",
              "Mixed triage.",
          ],
          stdout=out_s,
          stderr=err_s,
      )
      self.assertEqual(rc_s, 2)
      self.assertIn("SCAR-ID: HCI-0008", err_s.getvalue())
      self.assertIn("1 of 2", err_s.getvalue())

  def test_closeout_cli_candidate_flags_mixed_with_update_history_interop(self):
    """GH-414 + GH-419: repeatable --candidate mixed closeout works cleanly alongside --update-history."""
    with tempfile.TemporaryDirectory() as ws_dir:
      _, transcript_path = self._seed_two_blocker_workspace(ws_dir)
      history_path = os.path.join(ws_dir, ".workflow", "history.json")
      with open(history_path, "w", encoding="utf-8") as fh:
        json.dump([{"id": "GH-414", "title": "Per-candidate closeout"}], fh)

      out_a, err_a = io.StringIO(), io.StringIO()
      self.assertEqual(
          ScarMinerScript().execute(
              args=["audit", "--workspace", ws_dir], stdout=out_a, stderr=err_a
          ),
          0,
      )
      audit_data = json.loads(out_a.getvalue())
      spec = audit_data["askQuestionSpec"]

      with open(transcript_path, "w", encoding="utf-8") as fh:
        for rec in (
            {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
            {
                "step_index": 6,
                "type": "PLANNER_RESPONSE",
                "content": audit_data["humanBriefingTemplate"],
                "tool_calls": [{"name": "ask_question", "args": {"questions": spec}}],
            },
            {"step_index": 7, "type": "GENERIC", "content": "A1: Save\nA2: Dismiss"},
        ):
          fh.write(json.dumps(rec) + "\n")

      out_ok, err_ok = io.StringIO(), io.StringIO()
      rc_ok = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              ws_dir,
              "--transcript",
              transcript_path,
              "--candidate",
              "1:saved:axis1:SCAR-LOCAL-PROC-0001",
              "--candidate",
              "2:dismissed:axis2",
              "--reason",
              "Item 1 saved, item 2 dismissed.",
              "--update-history",
          ],
          stdout=out_ok,
          stderr=err_ok,
      )
      self.assertEqual(rc_ok, 0, msg=err_ok.getvalue())
      res = json.loads(out_ok.getvalue())
      self.assertEqual(res["disposition"], "saved")
      self.assertEqual(res["savedScarIds"], ["SCAR-LOCAL-PROC-0001"])
      self.assertEqual(len(res["axisTriage"]), 2)
      self.assertEqual(res["axisTriage"][0]["candidateIndex"], 1)
      self.assertEqual(res["axisTriage"][1]["candidateIndex"], 2)
      self.assertTrue(res["telemetryIngested"])
      self.assertTrue(res["historyUpdated"])
      self.assertIn("sessionAudit", res)

  def test_closeout_cli_triage_json_seals_mixed_automated_and_dismissed(self):
    """GH-414 + GH-541: --triage-json seals mixed dismissed + automated closeout cleanly."""
    with tempfile.TemporaryDirectory() as ws_dir:
      _, transcript_path = self._seed_two_blocker_workspace(ws_dir)
      out_a, err_a = io.StringIO(), io.StringIO()
      self.assertEqual(
          ScarMinerScript().execute(
              args=["audit", "--workspace", ws_dir], stdout=out_a, stderr=err_a
          ),
          0,
      )
      spec = json.loads(out_a.getvalue())["askQuestionSpec"]

      with open(transcript_path, "w", encoding="utf-8") as fh:
        for rec in (
            {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
            {
                "step_index": 6,
                "type": "PLANNER_RESPONSE",
                "content": "Briefing.",
                "tool_calls": [{"name": "ask_question", "args": {"questions": spec}}],
            },
            {"step_index": 7, "type": "GENERIC", "content": "A1: Fixture\nA2: Automate"},
        ):
          fh.write(json.dumps(rec) + "\n")

      triage_json = os.path.join(ws_dir, "triage.json")
      with open(triage_json, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "candidates": [
                    {
                        "candidateIndex": 1,
                        "disposition": "dismissed",
                        "axis": "axis3a",
                        "reason": "Local fixture issue.",
                    },
                    {
                        "candidateIndex": 2,
                        "disposition": "automated",
                        "axis": "axis1",
                        "scarId": "SCAR-LOCAL-PROC-0002",
                        "reason": "Automated with pre-tool check.",
                    },
                ]
            },
            fh,
        )
      out_tj, err_tj = io.StringIO(), io.StringIO()
      rc_tj = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              ws_dir,
              "--transcript",
              transcript_path,
              "--triage-json",
              triage_json,
          ],
          stdout=out_tj,
          stderr=err_tj,
      )
      self.assertEqual(rc_tj, 0, msg=err_tj.getvalue())
      res_tj = json.loads(out_tj.getvalue())
      self.assertEqual(res_tj["disposition"], "automated")
      self.assertEqual(res_tj["automatedScarIds"], ["SCAR-LOCAL-PROC-0002"])
      self.assertNotIn("graduatedScarIds", res_tj)
      self.assertEqual(len(res_tj["axisTriage"]), 2)

  def test_closeout_cli_already_handled_shorthand_candidate_triage_json_and_errors(
      self,
  ):
    """GH-427: closeout CLI supports --already-handled/--reference, --candidate already_handled, and mixed --triage-json."""
    with tempfile.TemporaryDirectory() as ws_one:
      state_dir = os.path.join(ws_one, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"ticketId": "GH-427"}, fh)
      with open(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "round": 1,
                "verdict": "REJECTED",
                "blockers": [
                    {
                        "id": "BLK-1",
                        "pillar": "Verification",
                        "location": "lib/scars/closeout.py:10",
                        "wound": "One-off CLI bug.",
                        "trap": "Trap.",
                        "diagnostic_invariant": "Invariant.",
                    }
                ],
                "non_blocking_observations": [],
            },
            fh,
        )

      # Missing --reference fails closed with exit code 2
      out_bad, err_bad = io.StringIO(), io.StringIO()
      rc_bad = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_one,
              "--home",
              ws_one,
              "--already-handled",
              "--axis",
              "axis2",
              "--reason",
              "Fixed and tested.",
          ],
          stdout=out_bad,
          stderr=err_bad,
      )
      self.assertEqual(rc_bad, 2, msg=err_bad.getvalue())

      # Single-item --already-handled with --reference succeeds
      out_one, err_one = io.StringIO(), io.StringIO()
      rc_one = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_one,
              "--home",
              ws_one,
              "--already-handled",
              "--axis",
              "axis2",
              "--reference",
              "PR #426 / tests/test_scar_miner.py",
              "--reason",
              "Contradictory CLI flags were fixed and tested.",
          ],
          stdout=out_one,
          stderr=err_one,
      )
      self.assertEqual(rc_one, 0, msg=err_one.getvalue())
      res_one = json.loads(out_one.getvalue())
      self.assertEqual(res_one["disposition"], "already_handled")
      self.assertEqual(res_one["actionableCount"], 0)
      self.assertEqual(res_one["alreadyHandledCount"], 1)
      self.assertTrue(res_one["telemetryIngested"])

    with tempfile.TemporaryDirectory() as ws_two:
      _, transcript_path = self._seed_two_blocker_workspace(ws_two)
      with open(transcript_path, "w", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"}
            )
            + "\n"
        )

      # Ambiguous --reference combined with --candidate fails with exit code 2
      out_amb, err_amb = io.StringIO(), io.StringIO()
      rc_amb = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_two,
              "--home",
              ws_two,
              "--candidate",
              "1:already_handled:axis2:PR #426",
              "--candidate",
              "2:already_handled:axis3b:GH-427",
              "--reference",
              "extra",
              "--reason",
              "Both handled.",
          ],
          stdout=out_amb,
          stderr=err_amb,
      )
      self.assertEqual(rc_amb, 2, msg=err_amb.getvalue())

      # All already_handled via repeatable --candidate seals cleanly without ask_question
      out_all, err_all = io.StringIO(), io.StringIO()
      rc_all = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_two,
              "--home",
              ws_two,
              "--transcript",
              transcript_path,
              "--candidate",
              "1:already_handled:axis2:PR #426 / tests/test_scar_miner.py:1340",
              "--candidate",
              "2:already_handled:axis3b:GH-427",
              "--reason",
              "Both earlier items were already fixed or tracked.",
          ],
          stdout=out_all,
          stderr=err_all,
      )
      self.assertEqual(rc_all, 0, msg=err_all.getvalue())
      res_all = json.loads(out_all.getvalue())
      self.assertEqual(res_all["disposition"], "already_handled")
      self.assertEqual(res_all["actionableCount"], 0)
      self.assertEqual(res_all["alreadyHandledCount"], 2)
      self.assertEqual(
          res_all["axisTriage"][0]["reference"],
          "PR #426 / tests/test_scar_miner.py:1340",
      )

      # Mixed --triage-json (1 already_handled + 1 actionable dismissed) passes with 1 answered ask_question
      out_a, err_a = io.StringIO(), io.StringIO()
      self.assertEqual(
          ScarMinerScript().execute(
              args=["audit", "--workspace", ws_two], stdout=out_a, stderr=err_a
          ),
          0,
      )
      spec = json.loads(out_a.getvalue())["askQuestionSpec"]
      with open(transcript_path, "w", encoding="utf-8") as fh:
        for rec in (
            {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "T90"},
            {
                "step_index": 6,
                "type": "PLANNER_RESPONSE",
                "content": "Item 1 is already handled (ask for details). Item 2 is actionable.",
                "tool_calls": [
                    {"name": "ask_question", "args": {"questions": [spec[1]]}}
                ],
            },
            {"step_index": 7, "type": "GENERIC", "content": "A1: One-off slip"},
        ):
          fh.write(json.dumps(rec) + "\n")

      triage_json = os.path.join(ws_two, "mixed_triage.json")
      with open(triage_json, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "candidates": [
                    {
                        "candidateIndex": 1,
                        "disposition": "already_handled",
                        "axis": "axis2",
                        "summary": "Contradictory flags were accepted.",
                        "reference": "PR #426",
                    },
                    {
                        "candidateIndex": 2,
                        "disposition": "dismissed",
                        "axis": "axis2",
                        "reason": "One-off slip.",
                    },
                ]
            },
            fh,
        )
      out_mix, err_mix = io.StringIO(), io.StringIO()
      rc_mix = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_two,
              "--home",
              ws_two,
              "--transcript",
              transcript_path,
              "--triage-json",
              triage_json,
          ],
          stdout=out_mix,
          stderr=err_mix,
      )
      self.assertEqual(rc_mix, 0, msg=err_mix.getvalue())
      res_mix = json.loads(out_mix.getvalue())
      self.assertEqual(res_mix["disposition"], "dismissed")
      self.assertEqual(res_mix["actionableCount"], 1)
      self.assertEqual(res_mix["alreadyHandledCount"], 1)

  def test_closeout_cli_rejects_contradictory_reference_and_scar_id_flags(self):
    """GH-427 Round 1 BLOCKER-3: closeout CLI fails closed with exit code 2 on incompatible --reference or --scar-id."""
    with tempfile.TemporaryDirectory() as ws_zero:
      state_zero = os.path.join(ws_zero, ".workflow", "state")
      os.makedirs(state_zero, exist_ok=True)
      with open(
          os.path.join(state_zero, "10_ticket.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"ticketId": "GH-427"}, fh)

      for extra in (
          ["--no-scars", "--reason", "Clean.", "--reference", "PR #1"],
          ["--no-scars", "--reason", "Clean.", "--scar-id", "SCAR-LOCAL-PROC-0001"],
      ):
        out, err = io.StringIO(), io.StringIO()
        rc = ScarMinerScript().execute(
            args=["closeout", "--workspace", ws_zero, "--home", ws_zero] + extra,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc, 2, msg=f"Expected exit 2 for {extra}, got {rc}: {err.getvalue()}")

    with tempfile.TemporaryDirectory() as ws_one:
      state_one = os.path.join(ws_one, ".workflow", "state")
      os.makedirs(state_one, exist_ok=True)
      with open(
          os.path.join(state_one, "10_ticket.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"ticketId": "GH-427"}, fh)
      with open(
          os.path.join(state_one, "40_critic_review_round1.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "round": 1,
                "verdict": "REJECTED",
                "blockers": [
                    {
                        "id": "BLK-1",
                        "pillar": "Architecture",
                        "location": "lib/scars/closeout.py:5",
                        "wound": "Single blocker.",
                        "trap": "Trap.",
                        "diagnostic_invariant": "Invariant.",
                    }
                ],
                "non_blocking_observations": [],
            },
            fh,
        )

      for extra in (
          ["--dismissed", "--axis", "axis2", "--reason", "Slip.", "--reference", "PR #1"],
          ["--saved", "--scar-id", "SCAR-LOCAL-PROC-0001", "--reference", "PR #1"],
          ["--automated", "--scar-id", "SCAR-LOCAL-PROC-0001", "--reference", "PR #1"],
          [
              "--already-handled",
              "--axis",
              "axis2",
              "--reference",
              "PR #1",
              "--reason",
              "Fixed.",
              "--scar-id",
              "SCAR-LOCAL-PROC-0001",
          ],
          [
              "--dismissed",
              "--axis",
              "axis2",
              "--reason",
              "Slip.",
              "--scar-id",
              "SCAR-LOCAL-PROC-0001",
          ],
      ):
        out, err = io.StringIO(), io.StringIO()
        rc = ScarMinerScript().execute(
            args=["closeout", "--workspace", ws_one, "--home", ws_one] + extra,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc, 2, msg=f"Expected exit 2 for {extra}, got {rc}: {err.getvalue()}")

  def test_closeout_help_documents_triage_json_schema_and_valid_example(self):
    """GH-485: closeout --help documents --triage-json schema keys, containers, and a valid JSON example."""
    out, err = io.StringIO(), io.StringIO()
    rc = ScarMinerScript().execute(
        args=["closeout", "--help"],
        stdout=out,
        stderr=err,
    )
    self.assertEqual(rc, 0, msg=err.getvalue())
    self.assertEqual(err.getvalue(), "")

    help_text = out.getvalue()
    for token in (
        "--triage-json",
        "candidates",
        "axisTriage",
        "candidateIndex",
        "disposition",
        "axis",
        "Required for dismissed or already_handled.",
        "scarId",
        "reference",
        "summary",
        "reason",
        "saved",
        "hybrid",
        "automated",
        "dismissed",
        "already_handled",
    ):
      with self.subTest(token=token):
        self.assertIn(token, help_text)
    self.assertNotIn("--graduated", help_text)
    self.assertNotIn("graduated", help_text)

    example_marker = help_text.find("Example")
    self.assertNotEqual(
        example_marker, -1, msg="closeout --help must include an Example section"
    )
    json_start = help_text.find("{", example_marker)
    self.assertNotEqual(
        json_start, -1, msg="closeout --help Example section must contain a JSON object"
    )
    example_payload, _ = json.JSONDecoder().raw_decode(help_text, json_start)
    self.assertIsInstance(example_payload, dict)

    candidates = example_payload.get("candidates")
    self.assertIsInstance(candidates, list)
    self.assertEqual(len(candidates), 2)
    observed_keys = set()
    for entry in candidates:
      self.assertIsInstance(entry, dict)
      observed_keys.update(entry.keys())
    self.assertTrue(
        {
            "candidateIndex",
            "disposition",
            "axis",
            "scarId",
            "reference",
            "summary",
            "reason",
        }.issubset(observed_keys)
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      self._seed_two_blocker_workspace(ws_dir)
      triage_path = os.path.join(ws_dir, "triage_example.json")
      with open(triage_path, "w", encoding="utf-8") as fh:
        json.dump(example_payload, fh)

      out_close, err_close = io.StringIO(), io.StringIO()
      rc_close = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              ws_dir,
              "--triage-json",
              triage_path,
          ],
          stdout=out_close,
          stderr=err_close,
      )
      self.assertEqual(rc_close, 0, msg=err_close.getvalue())
      self.assertEqual(err_close.getvalue(), "")
      res_close = json.loads(out_close.getvalue())
      self.assertEqual(res_close["disposition"], "saved")
      self.assertEqual(res_close["actionableCount"], 1)
      self.assertEqual(res_close["alreadyHandledCount"], 1)
      self.assertEqual(res_close["savedScarIds"], ["SCAR-LOCAL-PROC-0001"])

  def test_closeout_cli_supports_hybrid_and_automated_flags_and_candidates(
      self,
  ) -> None:
    """GH-531: scar_miner closeout supports --hybrid, --automated, and mixed candidate specs."""
    with tempfile.TemporaryDirectory() as ws_dir:
      self._seed_two_blocker_workspace(ws_dir)
      out_mix, err_mix = io.StringIO(), io.StringIO()
      rc_mix = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              ws_dir,
              "--candidate",
              "1:hybrid:axis1:SCAR-LOCAL-TOOL-0016",
              "--candidate",
              "2:automated:axis1:SCAR-LOCAL-SEC-0001",
              "--reason",
              "Hybrid and automated guards added.",
          ],
          stdout=out_mix,
          stderr=err_mix,
      )
      self.assertEqual(rc_mix, 0, msg=err_mix.getvalue())
      res_mix = json.loads(out_mix.getvalue())
      self.assertEqual(res_mix["disposition"], "hybrid")
      self.assertEqual(res_mix["hybridScarIds"], ["SCAR-LOCAL-TOOL-0016"])
      self.assertEqual(res_mix["automatedScarIds"], ["SCAR-LOCAL-SEC-0001"])

      # Single-item --automated and --hybrid flags work cleanly
      ws_one = os.path.join(ws_dir, "single")
      state_one = os.path.join(ws_one, ".workflow", "state")
      os.makedirs(state_one, exist_ok=True)
      with open(os.path.join(state_one, "10_ticket.json"), "w", encoding="utf-8") as fh:
        json.dump({"ticketId": "GH-531"}, fh)
      with open(
          os.path.join(state_one, "40_critic_review_round1.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "round": 1,
                "verdict": "REJECTED",
                "blockers": [
                    {
                        "id": "BLK-1",
                        "pillar": "Architecture",
                        "location": "lib/scars/schema.py:10",
                        "wound": "Single blocker.",
                        "trap": "Trap.",
                        "diagnostic_invariant": "Inv.",
                    }
                ],
            },
            fh,
        )
      for flag, expected_disp, expected_key, scar_id in (
          ("--hybrid", "hybrid", "hybridScarIds", "SCAR-LOCAL-TOOL-0016"),
          ("--automated", "automated", "automatedScarIds", "SCAR-LOCAL-SEC-0001"),
      ):
        with self.subTest(flag=flag):
          out_s, err_s = io.StringIO(), io.StringIO()
          rc_s = ScarMinerScript().execute(
              args=[
                  "closeout",
                  "--workspace",
                  ws_one,
                  "--home",
                  ws_one,
                  flag,
                  "--scar-id",
                  scar_id,
                  "--reason",
                  f"Closed out as {expected_disp}.",
              ],
              stdout=out_s,
              stderr=err_s,
          )
          self.assertEqual(rc_s, 0, msg=err_s.getvalue())
          res_s = json.loads(out_s.getvalue())
          self.assertEqual(res_s["disposition"], expected_disp)
          self.assertEqual(res_s[expected_key], [scar_id])


class TestTelemetryCitationsAndExposedSqliteScars(unittest.TestCase):
  """Tests ScarTelemetryStore citation metrics and closeout SQLite cited-scar extraction."""

  def test_telemetry_store_persists_cited_exposures_and_computes_metrics_without_double_counting(
      self,
  ) -> None:
    """ingest_receipt records cited_scar_ids and get_scar_exposure_metrics tracks distinct runs."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_root:
      telemetry_db = os.path.join(tmp_root, "scar_telemetry.db")
      store = ScarTelemetryStore(telemetry_db)
      self.assertEqual(store.get_scar_exposure_metrics(), {})

      fp = compute_repo_fingerprint(os.path.join(tmp_root, "repo"))
      r1 = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-101",
          disposition="no_scars",
          reason="Clean run 1.",
          regret_signal_count=0,
          scars_exposed=(
              {
                  "scarId": "SCAR-LOCAL-DB-0001",
                  "sourceTier": "project",
                  "exposureKind": "queried",
              },
              {
                  "scarId": "SCAR-LANG-PYTHON-DB-0001",
                  "sourceTier": "bundled",
                  "exposureKind": "queried",
              },
          ),
          sealed_at="2026-12-16T10:00:00Z",
      )
      r2 = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-102",
          disposition="no_scars",
          reason="Clean run 2.",
          regret_signal_count=0,
          scars_exposed=(
              {
                  "scarId": "SCAR-LOCAL-DB-0001",
                  "sourceTier": "project",
                  "exposureKind": "queried",
              },
          ),
          sealed_at="2026-12-16T11:00:00Z",
      )

      ing1 = store.ingest_receipt(
          r1,
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
          cited_scar_ids=("SCAR-LOCAL-DB-0001",),
      )
      ing2 = store.ingest_receipt(
          r2,
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
          cited_scar_ids=(),
      )
      store.update_soak(
          soak_status="healthy", run_id=ing1["runId"]
      )

      stats = store.compute_stats(tier="all")
      by_id = {row["scarId"]: row for row in stats["scars"]}
      self.assertEqual(by_id["SCAR-LOCAL-DB-0001"]["nExposed"], 2)
      self.assertEqual(by_id["SCAR-LOCAL-DB-0001"]["nCited"], 1)
      self.assertEqual(by_id["SCAR-LOCAL-DB-0001"]["nTriggered"], 0)
      self.assertEqual(by_id["SCAR-LOCAL-DB-0001"]["soakHealthy"], 1)

      metrics = store.get_scar_exposure_metrics(scar_ids=("SCAR-LOCAL-DB-0001",))
      proj_metric = metrics[("SCAR-LOCAL-DB-0001", "project")]
      self.assertEqual(proj_metric["runIds"], frozenset({ing1["runId"], ing2["runId"]}))
      self.assertEqual(proj_metric["citedRunIds"], frozenset({ing1["runId"]}))
      self.assertEqual(proj_metric["soakHealthy"], 1)
      self.assertEqual(proj_metric["soakPending"], 1)
      self.assertNotIn(("SCAR-LANG-PYTHON-DB-0001", "bundled"), metrics)

  def test_audit_extracts_cited_sqlite_scars_even_when_absent_from_loaded_scars(
      self,
  ) -> None:
    """audit_target90_state retains cited SQLite scars across tiers and tracks cited_scar_ids."""
    from lib.scars.closeout import audit_target90_state

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8") as fh:
        json.dump({"ticketId": "GH-526"}, fh)
      with open(os.path.join(state_dir, "loaded_scars.json"), "w", encoding="utf-8") as fh:
        json.dump({"ticketId": "GH-526", "loadedIds": ["SCAR-LOCAL-DB-0001"]}, fh)
      with open(
          os.path.join(state_dir, "15_archaeology_receipt.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "applicable_scars": [
                    {"id": "SCAR-LOCAL-DB-0001", "probe": "Check DB URL?"},
                    {"id": "SCAR-USER-API-0004", "probe": "Check API flag?"},
                ]
            },
            fh,
        )
      with open(
          os.path.join(state_dir, "30_tdd_report.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "applied_scars": ["SCAR-CUSTOM-SEC-0002", "SCAR-LANG-PYTHON-DB-0001"],
            },
            fh,
        )

      report = audit_target90_state(state_dir)
      exposed_by_id = {e.scar_id: e for e in report.scars_exposed}
      self.assertEqual(exposed_by_id["SCAR-LOCAL-DB-0001"].exposure_kind, "queried")
      self.assertEqual(exposed_by_id["SCAR-USER-API-0004"].source_tier, "user")
      self.assertEqual(exposed_by_id["SCAR-USER-API-0004"].exposure_kind, "cited")
      self.assertEqual(exposed_by_id["SCAR-CUSTOM-SEC-0002"].source_tier, "custom")
      self.assertEqual(exposed_by_id["SCAR-CUSTOM-SEC-0002"].exposure_kind, "cited")
      self.assertEqual(exposed_by_id["SCAR-LANG-PYTHON-DB-0001"].source_tier, "bundled")
      self.assertEqual(exposed_by_id["SCAR-LANG-PYTHON-DB-0001"].exposure_kind, "cited")
      self.assertIn("SCAR-LOCAL-DB-0001", report.cited_scar_ids)
      self.assertIn("SCAR-USER-API-0004", report.cited_scar_ids)
      self.assertIn("SCAR-CUSTOM-SEC-0002", report.cited_scar_ids)
      self.assertIn("SCAR-LANG-PYTHON-DB-0001", report.cited_scar_ids)

  def test_audit_ignores_two_digit_rubric_ids_as_bundled_sqlite_scars_and_resolves_workspace_config(
      self,
  ) -> None:
    """BLOCKER-1 and NBO-3: 2-digit non-core-md IDs never enter bundled SQLite tier; direct audit reads workspace config."""
    from lib.scars.closeout import audit_target90_state

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(tmp_root, "workspace")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"scars": {"automationExposureThreshold": 1}}, fh)
      with open(os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8") as fh:
        json.dump({"ticketId": "GH-526"}, fh)
      with open(
          os.path.join(state_dir, "40_critic_review_round1.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "round": 1,
                "verdict": "APPROVED",
                "pillars": {
                    "intent": "Checked SCAR-API-06, SCAR-DIFF-05, SCAR-ERR-02, SCAR-ERR-03, SCAR-INV-03, SCAR-REVIEW-05, SCAR-REVIEW-12, SCAR-REVIEW-28, SCAR-PROC-0102, and SCAR-API-0006."
                },
                "blockers": [],
                "non_blocking_observations": [],
            },
            fh,
        )

      report = audit_target90_state(
          state_dir, workspace_dir=ws_dir, home_dir=fake_home
      )
      exposed_by_id = {e.scar_id: e for e in report.scars_exposed}
      for stray_two_digit in (
          "SCAR-API-06",
          "SCAR-DIFF-05",
          "SCAR-ERR-02",
          "SCAR-ERR-03",
          "SCAR-INV-03",
          "SCAR-REVIEW-05",
          "SCAR-REVIEW-12",
          "SCAR-REVIEW-28",
      ):
        self.assertNotIn(stray_two_digit, exposed_by_id)
      self.assertEqual(exposed_by_id["SCAR-PROC-0102"].source_tier, "core-md")
      self.assertEqual(exposed_by_id["SCAR-API-0006"].source_tier, "bundled")

      # NBO-3: direct Python caller with config=None honors .workflow/config.json threshold=1
      payload = report.to_dict()
      self.assertEqual(payload["automationExposureThreshold"], 1)
      self.assertEqual(
          [c["scarId"] for c in payload["automationCandidates"]],
          ["SCAR-API-0006"],
      )


class TestTarget90SessionAutomationWorkflow(unittest.TestCase):
  """Tests end-to-end Target 90 audit and closeout session automation evaluation (GH-526)."""

  def _seed_session_state(
      self,
      state_dir: str,
      *,
      ticket_id: str,
      loaded_ids: list,
      applied_scars: list,
  ) -> None:
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8") as fh:
      json.dump({"ticketId": ticket_id}, fh)
    with open(os.path.join(state_dir, "loaded_scars.json"), "w", encoding="utf-8") as fh:
      json.dump({"ticketId": ticket_id, "loadedIds": loaded_ids}, fh)
    with open(os.path.join(state_dir, "30_tdd_report.json"), "w", encoding="utf-8") as fh:
      json.dump(
          {
              "ticket_id": ticket_id,
              "changed_files": ["lib/example.py"],
              "test_commands_run": [
                  {"command": "unittest", "exit_code": 0, "phase": "green"}
              ],
              "applied_scars": applied_scars,
              "summary": "Implemented.",
          },
          fh,
      )

  def test_multi_session_audit_and_closeout_surface_candidates_at_threshold_without_noise_or_double_counting(
      self,
  ) -> None:
    """Target 90 audit stays read-only, suppresses below-threshold/enforced/unresolved noise, and surfaces threshold crossings."""
    from lib.scars.db import upsert_scar

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(tmp_root, "workspace")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      proj_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(state_dir, exist_ok=True)

      upsert_scar(
          proj_db,
          {
              "id": "SCAR-LOCAL-DB-0001",
              "title": "Validate DB URL before connect",
              "category": "DB",
              "languages": ["python"],
              "wound": "Empty DB URL opened wrong file.",
              "trap": "Assumed config always returned URL.",
              "reflex": "Validate DB URL before opening sqlite3.",
              "socratic_probe": "Did you validate the DB URL before connecting?",
              "source": "local",
              "lifecycle": "active",
          },
      )
      upsert_scar(
          proj_db,
          {
              "id": "SCAR-LOCAL-SEC-0001",
              "title": "Already automated project scar",
              "category": "SEC",
              "languages": ["python"],
              "wound": "Unsafe eval call.",
              "trap": "Used eval on input.",
              "reflex": "Reject eval.",
              "socratic_probe": "Did you avoid eval?",
              "source": "local",
              "lifecycle": "automated",
              "enforced_by": "semgrep:skills/makeflow/data/rules/python/SCAR-LOCAL-SEC-0001.yaml",
          },
      )
      upsert_scar(
          proj_db,
          {
              "id": "SCAR-LOCAL-TOOL-0016",
              "title": "Already hybrid project scar",
              "category": "TOOL",
              "languages": ["universal"],
              "wound": "Arbitrary limit flags truncated output.",
              "trap": "Added --limit without asking.",
              "reflex": "Ask before limiting output.",
              "socratic_probe": "Did you avoid arbitrary output limits?",
              "source": "local",
              "lifecycle": "hybrid",
              "enforced_by": "lib/guards/output_limit_guard.py",
          },
      )

      exposed_ids = [
          "SCAR-LOCAL-DB-0001",
          "SCAR-LOCAL-SEC-0001",
          "SCAR-LOCAL-TOOL-0016",
          "SCAR-LANG-PYTHON-DB-0002",
          "SCAR-LOCAL-PHANTOM-9999",
      ]
      cited_ids = ["SCAR-LOCAL-DB-0001", "SCAR-LANG-PYTHON-DB-0002"]

      expected_telemetry_db = os.path.join(
          fake_home,
          ".gemini",
          "antigravity-cli",
          "plugin_data",
          "makeflow",
          "scar_telemetry.db",
      )

      # Session 1: below threshold (default 3) -> read-only audit creates zero DB and zero noise
      self._seed_session_state(
          state_dir,
          ticket_id="GH-601",
          loaded_ids=exposed_ids,
          applied_scars=cited_ids,
      )
      out_a1, err_a1 = io.StringIO(), io.StringIO()
      rc_a1 = ScarMinerScript().execute(
          args=["audit", "--workspace", ws_dir, "--home", fake_home],
          stdout=out_a1,
          stderr=err_a1,
      )
      self.assertEqual(rc_a1, 0, msg=err_a1.getvalue())
      self.assertFalse(os.path.exists(expected_telemetry_db))
      audit1 = json.loads(out_a1.getvalue())
      self.assertEqual(audit1["automationExposureThreshold"], 3)
      self.assertEqual(audit1["automationCandidates"], [])
      self.assertEqual(audit1["automationCandidateCount"], 0)
      self.assertEqual(audit1["automationExcludedEnforcedCount"], 2)
      self.assertEqual(audit1["automationExcludedUnresolvedCount"], 1)
      self.assertEqual(audit1["automationSummary"], "")

      out_md1, err_md1 = io.StringIO(), io.StringIO()
      rc_md1 = ScarMinerScript().execute(
          args=[
              "audit",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--format",
              "markdown",
          ],
          stdout=out_md1,
          stderr=err_md1,
      )
      self.assertEqual(rc_md1, 0, msg=err_md1.getvalue())
      self.assertNotIn("Automation Candidates", out_md1.getvalue())

      # Close out Session 1 and Session 2
      for tid in ("GH-601", "GH-602"):
        self._seed_session_state(
            state_dir,
            ticket_id=tid,
            loaded_ids=exposed_ids,
            applied_scars=cited_ids,
        )
        out_c, err_c = io.StringIO(), io.StringIO()
        rc_c = ScarMinerScript().execute(
            args=[
                "closeout",
                "--workspace",
                ws_dir,
                "--home",
                fake_home,
                "--no-scars",
                "--reason",
                f"Clean run {tid}.",
            ],
            stdout=out_c,
            stderr=err_c,
        )
        self.assertEqual(rc_c, 0, msg=err_c.getvalue())
        closed = json.loads(out_c.getvalue())
        self.assertTrue(closed["telemetryIngested"])
        self.assertEqual(closed["automationCandidates"], [])

      # Session 3: crosses threshold (3) on audit BEFORE closeout; phantom ID stays excluded
      self._seed_session_state(
          state_dir,
          ticket_id="GH-603",
          loaded_ids=exposed_ids,
          applied_scars=cited_ids,
      )
      out_a3, err_a3 = io.StringIO(), io.StringIO()
      rc_a3 = ScarMinerScript().execute(
          args=["audit", "--workspace", ws_dir, "--home", fake_home],
          stdout=out_a3,
          stderr=err_a3,
      )
      self.assertEqual(rc_a3, 0, msg=err_a3.getvalue())
      audit3 = json.loads(out_a3.getvalue())
      self.assertEqual(audit3["automationCandidateCount"], 2)
      self.assertEqual(audit3["automationExcludedEnforcedCount"], 2)
      self.assertEqual(audit3["automationExcludedUnresolvedCount"], 1)
      cand_by_id = {c["scarId"]: c for c in audit3["automationCandidates"]}
      self.assertEqual(
          set(cand_by_id.keys()),
          {"SCAR-LOCAL-DB-0001", "SCAR-LANG-PYTHON-DB-0002"},
      )
      self.assertEqual(cand_by_id["SCAR-LOCAL-DB-0001"]["nExposed"], 3)
      self.assertEqual(cand_by_id["SCAR-LOCAL-DB-0001"]["nCited"], 3)
      self.assertEqual(
          cand_by_id["SCAR-LOCAL-DB-0001"]["recommendedActionKind"],
          "local_automate",
      )
      self.assertEqual(cand_by_id["SCAR-LANG-PYTHON-DB-0002"]["nExposed"], 3)
      self.assertEqual(
          cand_by_id["SCAR-LANG-PYTHON-DB-0002"]["recommendedActionKind"],
          "upstream_automation_proposal",
      )
      self.assertIn("D < N * C", cand_by_id["SCAR-LOCAL-DB-0001"]["crossoverContext"])
      self.assertTrue(len(cand_by_id["SCAR-LOCAL-DB-0001"]["candidateMechanisms"]) >= 1)

      out_md3, err_md3 = io.StringIO(), io.StringIO()
      rc_md3 = ScarMinerScript().execute(
          args=[
              "audit",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--format",
              "markdown",
          ],
          stdout=out_md3,
          stderr=err_md3,
      )
      self.assertEqual(rc_md3, 0, msg=err_md3.getvalue())
      md3 = out_md3.getvalue()
      self.assertIn("## Automation Candidates (D < N * C)", md3)
      self.assertIn("SCAR-LOCAL-DB-0001", md3)
      self.assertIn("SCAR-LANG-PYTHON-DB-0002", md3)
      self.assertNotIn("SCAR-LOCAL-SEC-0001", md3)
      self.assertNotIn("SCAR-LOCAL-TOOL-0016", md3)
      self.assertNotIn("SCAR-LOCAL-PHANTOM-9999", md3)

      # Closeout Session 3: persists telemetry and reports exact nExposed == 3 (no double counting)
      out_c3, err_c3 = io.StringIO(), io.StringIO()
      rc_c3 = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--no-scars",
              "--reason",
              "Clean run GH-603.",
          ],
          stdout=out_c3,
          stderr=err_c3,
      )
      self.assertEqual(rc_c3, 0, msg=err_c3.getvalue())
      closed3 = json.loads(out_c3.getvalue())
      self.assertEqual(closed3["automationCandidateCount"], 2)
      c3_by_id = {c["scarId"]: c for c in closed3["automationCandidates"]}
      self.assertEqual(c3_by_id["SCAR-LOCAL-DB-0001"]["nExposed"], 3)
      self.assertEqual(c3_by_id["SCAR-LOCAL-DB-0001"]["nCited"], 3)

      # Re-running audit after closeout stays at exact nExposed == 3 (no double counting)
      out_a3_post, err_a3_post = io.StringIO(), io.StringIO()
      rc_a3_post = ScarMinerScript().execute(
          args=["audit", "--workspace", ws_dir, "--home", fake_home],
          stdout=out_a3_post,
          stderr=err_a3_post,
      )
      self.assertEqual(rc_a3_post, 0, msg=err_a3_post.getvalue())
      post_by_id = {
          c["scarId"]: c
          for c in json.loads(out_a3_post.getvalue())["automationCandidates"]
      }
      self.assertEqual(post_by_id["SCAR-LOCAL-DB-0001"]["nExposed"], 3)

  def test_audit_honors_config_threshold_and_rejects_non_positive_cli_threshold(
      self,
  ) -> None:
    """audit honors .workflow/config.json scars.automationExposureThreshold and rejects --threshold <= 0."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(tmp_root, "workspace")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"scars": {"automationExposureThreshold": 1}}, fh)

      self._seed_session_state(
          state_dir,
          ticket_id="GH-701",
          loaded_ids=["SCAR-LANG-PYTHON-DB-0002"],
          applied_scars=[],
      )
      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=["audit", "--workspace", ws_dir, "--home", fake_home],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      data = json.loads(out.getvalue())
      self.assertEqual(data["automationExposureThreshold"], 1)
      self.assertEqual(
          [c["scarId"] for c in data["automationCandidates"]],
          ["SCAR-LANG-PYTHON-DB-0002"],
      )

      out_bad, err_bad = io.StringIO(), io.StringIO()
      rc_bad = ScarMinerScript().execute(
          args=[
              "audit",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--threshold",
              "0",
          ],
          stdout=out_bad,
          stderr=err_bad,
      )
      self.assertNotEqual(rc_bad, 0)


class TestInteractiveScarAutomationAuthoring(unittest.TestCase):
  """GH-534 Slice 2: Interactive format/storage prompts, rule scaffolding, validation, and lifecycle updates."""

  def _write_fake_semgrep(self, bin_dir: str, *, fail_msg: str = "") -> str:
    os.makedirs(bin_dir, exist_ok=True)
    path = os.path.join(bin_dir, "semgrep")
    if fail_msg:
      payload = json.dumps({"results": [], "errors": [{"message": fail_msg}]})
      body = f"#!/bin/sh\nprintf '%s\\n' '{payload}'\nexit 2\n"
    else:
      payload = json.dumps({"results": [], "errors": []})
      body = f"#!/bin/sh\nprintf '%s\\n' '{payload}'\nexit 0\n"
    with open(path, "w", encoding="utf-8") as fh:
      fh.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path

  def test_automate_plan_returns_four_format_and_three_storage_tier_prompts(
      self,
  ) -> None:
    """automate-plan emits structured ask_question specs covering all 4 formats and 3 Semgrep storage tiers."""
    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(tmp_root, "workspace")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)
      proj_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
      saved = SqliteScarStore().save_scar(
          proj_db,
          _sample_record(
              title="Block Unsafe Eval Calls",
              category="SEC",
              wound="Calling eval on request strings executed attacker code.",
              trap="Developers assumed internal parameters were sanitized.",
              reflex="Replace eval with ast.literal_eval or JSON parsing.",
              socratic_probe="Does this Python parser avoid eval on untrusted strings?",
          ),
          tier="project",
      )
      scar_id = saved["scarId"]

      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "automate-plan",
              "--tier",
              "project",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--id",
              scar_id,
              "--language",
              "python",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      data = json.loads(out.getvalue())
      self.assertEqual(data["scarId"], scar_id)
      self.assertEqual(data["language"], "python")

      fmt_prompt = data["formatPrompt"]
      self.assertEqual(
          fmt_prompt["formats"],
          ["semgrep", "native_linter", "project_test_or_script", "keep_prose"],
      )
      self.assertEqual(len(fmt_prompt["options"]), 4)
      self.assertTrue(
          any("Semgrep" in opt for opt in fmt_prompt["options"]),
          fmt_prompt["options"],
      )
      self.assertTrue(
          any("linter" in opt.lower() for opt in fmt_prompt["options"]),
          fmt_prompt["options"],
      )
      self.assertTrue(
          any("test" in opt.lower() or "script" in opt.lower() for opt in fmt_prompt["options"]),
          fmt_prompt["options"],
      )
      self.assertTrue(
          any("prose" in opt.lower() for opt in fmt_prompt["options"]),
          fmt_prompt["options"],
      )

      storage_prompt = data["storageScopePrompt"]
      self.assertEqual(storage_prompt["tiers"], ["project", "user", "custom"])
      self.assertEqual(len(storage_prompt["options"]), 3)
      self.assertEqual(
          storage_prompt["resolvedPaths"]["project"],
          os.path.join(ws_dir, ".workflow", "rules", "python", f"{scar_id}.yaml"),
      )
      self.assertTrue(
          storage_prompt["resolvedPaths"]["user"].endswith(
              os.path.join("rules", "python", f"{scar_id}.yaml")
          )
      )

  def test_author_rule_supports_project_user_and_custom_tiers_with_automated_and_hybrid(
      self,
  ) -> None:
    """author-rule writes validated YAML to project, user, and custom tiers, registers extraRuleDirs, and updates SQLite."""
    from lib.guards.semgrep_rules import detect_yaml_parser

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(tmp_root, "workspace")
      bin_dir = os.path.join(tmp_root, "bin")
      custom_rules_dir = os.path.join(tmp_root, "team_rules")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(ws_dir, exist_ok=True)
      os.makedirs(custom_rules_dir, exist_ok=True)
      fake_semgrep = self._write_fake_semgrep(bin_dir)

      # 1. Project-local rule -> automated
      proj_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
      proj_saved = SqliteScarStore().save_scar(
          proj_db,
          _sample_record(title="Ban Unsafe Eval", category="SEC"),
          tier="project",
      )
      proj_id = proj_saved["scarId"]

      with mock.patch.dict(os.environ, _isolated_env(fake_home, {"PATH": bin_dir}), clear=True):
        out1, err1 = io.StringIO(), io.StringIO()
        rc1 = ScarMinerScript().execute(
            args=[
                "author-rule",
                "--tier",
                "project",
                "--rule-tier",
                "project",
                "--workspace",
                ws_dir,
                "--home",
                fake_home,
                "--id",
                proj_id,
                "--language",
                "python",
                "--pattern",
                "eval(...)",
                "--lifecycle",
                "automated",
            ],
            stdout=out1,
            stderr=err1,
        )
      self.assertEqual(rc1, 0, msg=err1.getvalue())
      res1 = json.loads(out1.getvalue())
      expected_proj_rule = os.path.join(
          ws_dir, ".workflow", "rules", "python", f"{proj_id}.yaml"
      )
      self.assertEqual(res1["rulePath"], expected_proj_rule)
      self.assertTrue(os.path.isfile(expected_proj_rule))
      self.assertEqual(
          res1["enforcedBy"],
          f"semgrep:.workflow/rules/python/{proj_id}.yaml",
      )
      self.assertEqual(res1["lifecycle"], "automated")
      self.assertEqual(res1["semgrepValidation"], "PASSED")

      # Confirm SQLite scar transitioned to automated with enforced_by.
      conn = sqlite3.connect(proj_db)
      try:
        row = conn.execute(
            "SELECT lifecycle, enforced_by FROM scars WHERE id = ?",
            (proj_id,),
        ).fetchone()
      finally:
        conn.close()
      self.assertEqual(row, ("automated", f"semgrep:.workflow/rules/python/{proj_id}.yaml"))

      # 2. User-global rule -> hybrid
      profile = AgentPathRegistry(home_dir=fake_home).get_profile("gemini")
      user_db = os.path.join(profile.plugin_data_dir, "scars_registry.db")
      user_saved = SqliteScarStore().save_scar(
          user_db,
          _sample_record(title="Warn On Raw Execute", category="DB"),
          tier="user",
      )
      user_id = user_saved["scarId"]

      with mock.patch.dict(os.environ, _isolated_env(fake_home, {"PATH": bin_dir}), clear=True):
        out2, err2 = io.StringIO(), io.StringIO()
        rc2 = ScarMinerScript().execute(
            args=[
                "author-rule",
                "--tier",
                "user",
                "--rule-tier",
                "user",
                "--workspace",
                ws_dir,
                "--agent",
                "gemini",
                "--home",
                fake_home,
                "--id",
                user_id,
                "--language",
                "python",
                "--pattern",
                "cursor.execute($Q % $X)",
                "--lifecycle",
                "hybrid",
            ],
            stdout=out2,
            stderr=err2,
        )
      self.assertEqual(rc2, 0, msg=err2.getvalue())
      res2 = json.loads(out2.getvalue())
      expected_user_rule = os.path.join(
          profile.plugin_data_dir, "rules", "python", f"{user_id}.yaml"
      )
      self.assertEqual(res2["rulePath"], expected_user_rule)
      self.assertTrue(os.path.isfile(expected_user_rule))
      self.assertEqual(res2["lifecycle"], "hybrid")
      self.assertEqual(
          res2["enforcedBy"],
          f"semgrep:{{agent_data}}/rules/python/{user_id}.yaml",
      )

      # 3. Custom rule directory + semgrep.extraRuleDirs registration
      custom_db = os.path.join(tmp_root, "custom_scars.db")
      custom_saved = SqliteScarStore().save_scar(
          custom_db,
          _sample_record(title="Guard Shell True", category="SEC"),
          tier="custom",
      )
      custom_id = custom_saved["scarId"]

      with mock.patch.dict(os.environ, _isolated_env(fake_home, {"PATH": bin_dir}), clear=True):
        out3, err3 = io.StringIO(), io.StringIO()
        rc3 = ScarMinerScript().execute(
            args=[
                "author-rule",
                "--tier",
                "custom",
                "--custom-db",
                custom_db,
                "--rule-tier",
                "custom",
                "--custom-rule-dir",
                custom_rules_dir,
                "--register-config-scope",
                "project-local",
                "--workspace",
                ws_dir,
                "--home",
                fake_home,
                "--id",
                custom_id,
                "--language",
                "python",
                "--pattern",
                "subprocess.run(..., shell=True)",
                "--lifecycle",
                "automated",
            ],
            stdout=out3,
            stderr=err3,
        )
      self.assertEqual(rc3, 0, msg=err3.getvalue())
      res3 = json.loads(out3.getvalue())
      expected_custom_rule = os.path.join(
          custom_rules_dir, "python", f"{custom_id}.yaml"
      )
      self.assertEqual(res3["rulePath"], expected_custom_rule)
      self.assertTrue(os.path.isfile(expected_custom_rule))
      self.assertTrue(res3["enforcedBy"].startswith("semgrep:"))
      self.assertEqual(len(res3["registeredConfigFiles"]), 1)

      cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      with open(cfg_path, "r", encoding="utf-8") as fh:
        cfg_data = json.load(fh)
      self.assertIn(custom_rules_dir, cfg_data["semgrep"]["extraRuleDirs"])
      self.assertTrue(os.path.isfile(fake_semgrep))

  def test_author_rule_fails_closed_without_writing_file_or_mutating_sqlite(
      self,
  ) -> None:
    """Invalid YAML, non-MIT license, or failing semgrep compile leaves disk and SQLite untouched (SCAR-TEST-0050)."""
    from lib.guards.semgrep_rules import detect_yaml_parser

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "home")
      ws_dir = os.path.join(tmp_root, "workspace")
      bin_fail = os.path.join(tmp_root, "bin_fail")
      bin_ok = os.path.join(tmp_root, "bin_ok")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(ws_dir, exist_ok=True)
      self._write_fake_semgrep(bin_fail, fail_msg="Invalid AST pattern")
      self._write_fake_semgrep(bin_ok)

      proj_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
      saved = SqliteScarStore().save_scar(
          proj_db,
          _sample_record(title="Ban Unsafe Pickle", category="SEC"),
          tier="project",
      )
      scar_id = saved["scarId"]
      dest_rule = os.path.join(
          ws_dir, ".workflow", "rules", "python", f"{scar_id}.yaml"
      )

      # Case 1: Semgrep compilation failure -> fail closed, no file written, lifecycle remains active.
      with mock.patch.dict(os.environ, _isolated_env(fake_home, {"PATH": bin_fail}), clear=True):
        out_f, err_f = io.StringIO(), io.StringIO()
        rc_f = ScarMinerScript().execute(
            args=[
                "author-rule",
                "--tier",
                "project",
                "--rule-tier",
                "project",
                "--workspace",
                ws_dir,
                "--home",
                fake_home,
                "--id",
                scar_id,
                "--language",
                "python",
                "--pattern",
                "pickle.loads(...)",
            ],
            stdout=out_f,
            stderr=err_f,
        )
      self.assertNotEqual(rc_f, 0)
      self.assertIn("Invalid AST pattern", err_f.getvalue())
      self.assertFalse(os.path.exists(dest_rule))

      # Case 2: Non-MIT custom --rule-yaml file -> fail closed.
      bad_rule_src = os.path.join(tmp_root, "bad_rule.yaml")
      with open(bad_rule_src, "w", encoding="utf-8") as fh:
        fh.write(
            "rules:\n"
            f"  - id: {scar_id}\n"
            "    languages: [python]\n"
            "    severity: ERROR\n"
            "    message: 'Avoid pickle.'\n"
            "    pattern: pickle.loads(...)\n"
            "    metadata:\n"
            f"      scar_id: {scar_id}\n"
            "      license: Proprietary\n"
        )
      with mock.patch.dict(os.environ, _isolated_env(fake_home, {"PATH": bin_ok}), clear=True):
        out_m, err_m = io.StringIO(), io.StringIO()
        rc_m = ScarMinerScript().execute(
            args=[
                "author-rule",
                "--tier",
                "project",
                "--rule-tier",
                "project",
                "--workspace",
                ws_dir,
                "--home",
                fake_home,
                "--id",
                scar_id,
                "--language",
                "python",
                "--rule-yaml",
                bad_rule_src,
            ],
            stdout=out_m,
            stderr=err_m,
        )
      self.assertNotEqual(rc_m, 0)
      self.assertIn("MIT", err_m.getvalue())
      self.assertFalse(os.path.exists(dest_rule))

      # Case 3: Missing semgrep with --require-semgrep -> fail closed.
      with mock.patch.dict(
          os.environ,
          _isolated_env(fake_home, {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"}),
          clear=True,
      ):
        out_r, err_r = io.StringIO(), io.StringIO()
        rc_r = ScarMinerScript().execute(
            args=[
                "author-rule",
                "--tier",
                "project",
                "--rule-tier",
                "project",
                "--workspace",
                ws_dir,
                "--home",
                fake_home,
                "--id",
                scar_id,
                "--language",
                "python",
                "--pattern",
                "pickle.loads(...)",
                "--require-semgrep",
            ],
            stdout=out_r,
            stderr=err_r,
        )
      self.assertNotEqual(rc_r, 0)
      self.assertIn("semgrep", err_r.getvalue().lower())
      self.assertFalse(os.path.exists(dest_rule))

      # Confirm SQLite row stayed active with NULL enforced_by across all failures.
      conn = sqlite3.connect(proj_db)
      try:
        row = conn.execute(
            "SELECT lifecycle, enforced_by FROM scars WHERE id = ?",
            (scar_id,),
        ).fetchone()
      finally:
        conn.close()
      self.assertEqual(row, ("active", None))


class TestUpstreamMitSemgrepRuleContribution(unittest.TestCase):
  """GH-534 Slice 3: Privacy-scrubbed MIT Semgrep rule and synthetic example upstream submission."""

  def _mit_rule_yaml(self, scar_id: str = "SCAR-LOCAL-SEC-0001") -> str:
    return (
        "rules:\n"
        f"  - id: {scar_id}\n"
        "    languages: [python]\n"
        "    severity: ERROR\n"
        f"    message: \"{scar_id}: Avoid unsafe eval inside /home/alice/acme_secret/app.py\"\n"
        "    pattern: eval($X)\n"
        "    metadata:\n"
        f"      scar_id: {scar_id}\n"
        "      license: MIT\n"
        "      author: user\n"
        "      category: SEC\n"
    )

  def test_upstream_submit_preview_and_approved_attach_scrubbed_mit_rule_and_examples(
      self,
  ) -> None:
    """upstream-submit --preview and --approved scrub MIT YAML + synthetic examples, rewrite local IDs, and hide local paths."""
    from lib.guards.semgrep_rules import detect_yaml_parser

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with tempfile.TemporaryDirectory() as tmp_root:
      ws_dir = os.path.join(tmp_root, "acme_secret")
      os.makedirs(ws_dir, exist_ok=True)
      rule_file = os.path.join(
          ws_dir, ".workflow", "rules", "python", "SCAR-LOCAL-SEC-0001.yaml"
      )
      os.makedirs(os.path.dirname(rule_file), exist_ok=True)
      with open(rule_file, "w", encoding="utf-8") as fh:
        fh.write(self._mit_rule_yaml("SCAR-LOCAL-SEC-0001"))

      pos_file = os.path.join(tmp_root, "pos.py")
      with open(pos_file, "w", encoding="utf-8") as fh:
        fh.write("token = 'ghp_abcdefghijklmnopqrstuvwxyz123456'\neval(user_expr)\n")

      neg_file = os.path.join(tmp_root, "neg.py")
      with open(neg_file, "w", encoding="utf-8") as fh:
        fh.write("import json\ndata = json.loads(user_expr)\n")

      base_args = [
          "upstream-submit",
          "--workspace",
          ws_dir,
          "--title",
          "SCAR-LOCAL-SEC-0001: Block Unsafe Eval",
          "--category",
          "SEC",
          "--wound",
          "Calling eval executed attacker code in acme_secret.",
          "--trap",
          "Developers assumed internal config strings were static.",
          "--reflex",
          "Parse structured JSON instead of calling eval.",
          "--socratic-probe",
          "Does this parser avoid eval on untrusted strings?",
          "--semgrep-rule",
          rule_file,
          "--rule-language",
          "python",
          "--positive-example-file",
          pos_file,
          "--negative-example-file",
          neg_file,
      ]

      # 1. --preview must never call gh subprocesses.
      with mock.patch("subprocess.run") as mock_run:
        out_prev, err_prev = io.StringIO(), io.StringIO()
        rc_prev = ScarMinerScript().execute(
            args=base_args + ["--preview"],
            stdout=out_prev,
            stderr=err_prev,
        )
      self.assertEqual(rc_prev, 0, msg=err_prev.getvalue())
      # collect_workspace_identifiers may call `git -C ws remote -v`, never `gh`.
      for call_args in mock_run.call_args_list:
        cmd = call_args.args[0] if call_args.args else []
        self.assertNotEqual(cmd[0] if cmd else "", "gh")

      preview = json.loads(out_prev.getvalue())
      self.assertTrue(preview["previewOnly"])
      self.assertFalse(preview["submitted"])
      self.assertTrue(preview["hasSemgrepRule"])
      self.assertEqual(preview["ruleLicense"], "MIT")
      body = preview["body"]
      self.assertIn("## Proposed MIT-Licensed Semgrep Rule", body)
      self.assertIn("```yaml", body)
      self.assertIn("SCAR-TBD", body)
      self.assertNotIn("SCAR-LOCAL-SEC-0001", body)
      self.assertNotIn(rule_file, body)
      self.assertNotIn("/home/alice", body)
      self.assertNotIn("acme_secret", body)
      self.assertNotIn("ghp_abcdefghijklmnopqrstuvwxyz123456", body)
      self.assertIn("[REDACTED_TOKEN]", body)
      self.assertIn("[REDACTED_PATH]", body)
      self.assertIn("### Synthetic Positive Example (Should Match)", body)
      self.assertIn("### Synthetic Negative Example (Should Not Match)", body)
      self.assertIn("eval(user_expr)", body)
      self.assertIn("json.loads(user_expr)", body)
      self.assertGreater(preview["redactionCount"], 0)

      # 2. Without --approved and without --preview -> fails closed (SCAR-PROC-0108).
      with mock.patch("subprocess.run") as mock_unapproved:
        out_no, err_no = io.StringIO(), io.StringIO()
        rc_no = ScarMinerScript().execute(
            args=base_args,
            stdout=out_no,
            stderr=err_no,
        )
      self.assertNotEqual(rc_no, 0)
      self.assertIn("--approved", err_no.getvalue())
      for call_args in mock_unapproved.call_args_list:
        cmd = call_args.args[0] if call_args.args else []
        self.assertNotEqual(cmd[0] if cmd else "", "gh")

      # 3. With --approved -> submits exact sanitized payload via gh issue create --body-file.
      captured_bodies = []

      def _fake_subprocess(cmd, *args, **kwargs):
        if cmd and cmd[0] == "gh" and "create" in cmd:
          bf_idx = cmd.index("--body-file")
          with open(cmd[bf_idx + 1], "r", encoding="utf-8") as bf:
            captured_bodies.append(bf.read())
          return subprocess.CompletedProcess(
              cmd, 0, stdout="https://github.com/hedges333/makeflow-skill/issues/999\n", stderr=""
          )
        return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

      with (
          mock.patch("shutil.which", return_value="/usr/bin/gh"),
          mock.patch("subprocess.run", side_effect=_fake_subprocess),
      ):
        out_ok, err_ok = io.StringIO(), io.StringIO()
        rc_ok = ScarMinerScript().execute(
            args=base_args + ["--approved"],
            stdout=out_ok,
            stderr=err_ok,
        )
      self.assertEqual(rc_ok, 0, msg=err_ok.getvalue())
      submitted = json.loads(out_ok.getvalue())
      self.assertTrue(submitted["submitted"])
      self.assertTrue(submitted["hasSemgrepRule"])
      self.assertEqual(
          submitted["issueUrl"],
          "https://github.com/hedges333/makeflow-skill/issues/999",
      )
      self.assertEqual(len(captured_bodies), 1)
      self.assertEqual(captured_bodies[0], preview["body"])

  def test_upstream_submit_rejects_non_mit_rule_and_malformed_yaml(self) -> None:
    """upstream-submit rejects non-MIT Semgrep rules, invalid YAML, and orphaned examples without calling gh."""
    from lib.guards.semgrep_rules import detect_yaml_parser

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")

    with tempfile.TemporaryDirectory() as tmp_root:
      lgpl_rule = os.path.join(tmp_root, "lgpl.yaml")
      with open(lgpl_rule, "w", encoding="utf-8") as fh:
        fh.write(
            "rules:\n"
            "  - id: SCAR-LOCAL-SEC-0001\n"
            "    languages: [python]\n"
            "    severity: ERROR\n"
            "    message: 'Avoid eval.'\n"
            "    pattern: eval(...)\n"
            "    metadata:\n"
            "      scar_id: SCAR-LOCAL-SEC-0001\n"
            "      license: LGPL-2.1\n"
        )
      common = [
          "upstream-submit",
          "--preview",
          "--title",
          "Block Unsafe Eval",
          "--category",
          "SEC",
          "--wound",
          "Calling eval executed attacker code.",
          "--trap",
          "Developers assumed internal config strings were static.",
          "--reflex",
          "Parse structured JSON instead of calling eval.",
          "--socratic-probe",
          "Does this parser avoid eval on untrusted strings?",
      ]
      out_lgpl, err_lgpl = io.StringIO(), io.StringIO()
      rc_lgpl = ScarMinerScript().execute(
          args=common + ["--semgrep-rule", lgpl_rule],
          stdout=out_lgpl,
          stderr=err_lgpl,
      )
      self.assertNotEqual(rc_lgpl, 0)
      self.assertIn("MIT", err_lgpl.getvalue())

      # Orphaned example without --semgrep-rule fails closed.
      out_orp, err_orp = io.StringIO(), io.StringIO()
      rc_orp = ScarMinerScript().execute(
          args=common + ["--positive-example", "eval(x)"],
          stdout=out_orp,
          stderr=err_orp,
      )
      self.assertNotEqual(rc_orp, 0)
      self.assertIn("--semgrep-rule", err_orp.getvalue())


class TestTarget90AutomationAskQuestionClassification(unittest.TestCase):
  """GH-534 Slice 4: Target 90 automation format and Semgrep storage pickers stay excluded from triage counts."""

  def test_step2b_excludes_automation_format_and_semgrep_storage_prompts_from_triage_counts(
      self,
  ) -> None:
    """_is_step2b_non_triage_ask_question_call excludes format and Semgrep storage pickers without spoofing replies."""
    from lib.guards.turn_boundary import (
        _is_step2b_non_triage_ask_question_call,
        summarize_completed_ask_question_steps,
    )
    from lib.scars.rule_authoring import (
        build_automation_format_prompt,
        build_semgrep_storage_scope_prompt,
    )

    fmt_spec = build_automation_format_prompt(
        "SCAR-LOCAL-SEC-0001",
        title="Ban Unsafe Eval",
        languages=("python",),
    )
    storage_spec = build_semgrep_storage_scope_prompt(
        "SCAR-LOCAL-SEC-0001",
        "python",
    )

    fmt_call = {
        "name": "ask_question",
        "args": {
            "questions": [
                {"question": fmt_spec["question"], "options": fmt_spec["options"]}
            ]
        },
    }
    storage_call = {
        "name": "ask_question",
        "args": {
            "questions": [
                {
                    "question": storage_spec["question"],
                    "options": storage_spec["options"],
                }
            ]
        },
    }
    self.assertTrue(_is_step2b_non_triage_ask_question_call(fmt_call))
    self.assertTrue(_is_step2b_non_triage_ask_question_call(storage_call))

    # Completed Step 2b automation pickers never spoof triage counts or plain replies.
    steps = [
        {"type": "PLANNER_RESPONSE", "tool_calls": [fmt_call]},
        {"type": "USER_INPUT", "content": "(Recommended) Semgrep YAML rule"},
        {"type": "PLANNER_RESPONSE", "tool_calls": [storage_call]},
        {"type": "USER_INPUT", "content": "(Recommended) Project-local (.workflow/rules/)"},
    ]
    summary = summarize_completed_ask_question_steps(steps, -1)
    self.assertEqual(summary["completedCalls"], 0)
    self.assertEqual(summary["answeredQuestions"], 0)
    self.assertFalse(summary["hasPlainHumanReply"])


class TestRound1BlockerAndNboRemediation(unittest.TestCase):
  """GH-534 Round 1 remediation tests covering BLOCKER-1..4 and NBO-1..3."""

  def _write_fake_semgrep(self, bin_dir: str) -> str:
    os.makedirs(bin_dir, exist_ok=True)
    path = os.path.join(bin_dir, "semgrep")
    payload = json.dumps({"results": [], "errors": []})
    with open(path, "w", encoding="utf-8") as fh:
      fh.write(f"#!/bin/sh\nprintf '%s\\n' '{payload}'\nexit 0\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path

  def test_blocker1_upstream_rewrites_private_scar_ids_in_synthetic_examples(
      self,
  ) -> None:
    """BLOCKER-1: prepare_upstream_semgrep_rule and preview/submit scrub private IDs in positive and negative examples."""
    from lib.scars.rule_authoring import SemgrepRuleContribution

    rule_yaml = (
        "rules:\n"
        "  - id: SCAR-LOCAL-SEC-0001\n"
        "    languages: [python]\n"
        "    severity: ERROR\n"
        "    message: 'SCAR-LOCAL-SEC-0001: Avoid eval.'\n"
        "    pattern: eval($X)\n"
        "    metadata:\n"
        "      scar_id: SCAR-LOCAL-SEC-0001\n"
        "      license: MIT\n"
    )
    contrib = SemgrepRuleContribution(
        rule_yaml=rule_yaml,
        language="python",
        positive_example="# ruleid: SCAR-LOCAL-SEC-0001\neval(payload)\n",
        negative_example="# ok: SCAR-USER-DB-0002 (see SCAR-ARCH-0001)\njson.loads(payload)\n",
    )
    pub = UpstreamIssuePublisher()
    preview = pub.preview_issue(_sample_record(), rule_contribution=contrib)
    body = preview["body"]
    self.assertNotIn("SCAR-LOCAL-SEC-0001", body)
    self.assertNotIn("SCAR-USER-DB-0002", body)
    self.assertNotIn("SCAR-ARCH-0001", body)
    self.assertIn("# ruleid: SCAR-TBD", body)
    self.assertIn("# ok: SCAR-TBD", body)

  def test_blocker2_zero_dep_yaml_fallback_enforces_mit_for_every_rule_entry(
      self,
  ) -> None:
    """BLOCKER-2: When detect_yaml_parser() is None, author_and_automate and prepare_upstream_semgrep_rule fail closed on non-MIT, mixed-license, or non-rules YAML."""
    from lib.scars.rule_authoring import (
        SemgrepRuleAuthor,
        SemgrepRuleContribution,
        prepare_upstream_semgrep_rule,
    )

    mixed_yaml = (
        "rules:\n"
        "  - id: SCAR-LOCAL-SEC-0001\n"
        "    languages: [python]\n"
        "    severity: ERROR\n"
        "    message: 'Rule 1'\n"
        "    pattern: eval($X)\n"
        "    metadata:\n"
        "      scar_id: SCAR-LOCAL-SEC-0001\n"
        "      license: MIT\n"
        "  - id: SCAR-LOCAL-SEC-0001.extra\n"
        "    languages: [python]\n"
        "    severity: ERROR\n"
        "    message: 'Rule 2'\n"
        "    pattern: exec($X)\n"
        "    metadata:\n"
        "      scar_id: SCAR-LOCAL-SEC-0001\n"
        "      license: LGPL-2.1\n"
    )
    single_non_mit = (
        "rules:\n"
        "  - id: SCAR-LOCAL-SEC-0001\n"
        "    languages: [python]\n"
        "    severity: ERROR\n"
        "    message: 'Rule 1'\n"
        "    pattern: eval($X)\n"
        "    metadata:\n"
        "      scar_id: SCAR-LOCAL-SEC-0001\n"
        "      license: Proprietary\n"
    )
    not_rules_yaml = "not_rules:\n  license: MIT\n"
    all_mit_multi = (
        "rules:\n"
        "  - id: SCAR-LOCAL-SEC-0001\n"
        "    languages: [python]\n"
        "    severity: ERROR\n"
        "    message: 'Rule 1'\n"
        "    pattern: eval($X)\n"
        "    metadata:\n"
        "      scar_id: SCAR-LOCAL-SEC-0001\n"
        "      license: MIT\n"
        "  - id: SCAR-LOCAL-SEC-0001.extra\n"
        "    languages: [python]\n"
        "    severity: ERROR\n"
        "    message: 'Rule 2'\n"
        "    pattern: exec($X)\n"
        "    metadata:\n"
        "      scar_id: SCAR-LOCAL-SEC-0001\n"
        "      license: MIT\n"
    )

    with mock.patch("lib.guards.semgrep_rules.detect_yaml_parser", return_value=None):
      for bad_label, bad_yaml in (
          ("mixed", mixed_yaml),
          ("non_mit", single_non_mit),
          ("not_rules", not_rules_yaml),
      ):
        with self.subTest(upstream=bad_label):
          with self.assertRaises(ValueError) as ctx:
            prepare_upstream_semgrep_rule(SemgrepRuleContribution(rule_yaml=bad_yaml))
          err_txt = str(ctx.exception).lower()
          self.assertTrue("mit" in err_txt or "rules" in err_txt, err_txt)

      # All-MIT multi-rule YAML still passes under zero-dep fallback.
      ok_prep = prepare_upstream_semgrep_rule(
          SemgrepRuleContribution(rule_yaml=all_mit_multi)
      )
      self.assertEqual(ok_prep["license"], "MIT")
      self.assertNotIn("SCAR-LOCAL-SEC-0001", ok_prep["ruleYaml"])

      # author_and_automate also fails closed under zero-dep fallback without writing disk or SQLite.
      with tempfile.TemporaryDirectory() as tmp_root:
        ws_dir = os.path.join(tmp_root, "ws")
        os.makedirs(ws_dir, exist_ok=True)
        proj_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
        saved = SqliteScarStore().save_scar(
            proj_db,
            _sample_record(title="Ban Eval", category="SEC"),
            tier="project",
        )
        scar_id = saved["scarId"]
        dest_rule = os.path.join(
            ws_dir, ".workflow", "rules", "python", f"{scar_id}.yaml"
        )
        for bad_label, bad_yaml in (
            ("mixed", mixed_yaml),
            ("non_mit", single_non_mit),
            ("not_rules", not_rules_yaml),
        ):
          with self.subTest(author=bad_label):
            with self.assertRaises(ValueError):
              SemgrepRuleAuthor(env={"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"}).author_and_automate(
                  db_path=proj_db,
                  scar_id=scar_id,
                  scar_tier="project",
                  rule_tier="project",
                  language="python",
                  rule_yaml=bad_yaml,
                  workspace_dir=ws_dir,
                  home_dir=tmp_root,
              )
            self.assertFalse(os.path.exists(dest_rule))

  def test_blocker3_author_and_automate_rolls_back_rule_and_config_on_db_or_config_error(
      self,
  ) -> None:
    """BLOCKER-3: Failed SQLite update or corrupt config.json leaves zero orphaned rule files or mutated config."""
    from lib.scars.rule_authoring import SemgrepRuleAuthor

    with tempfile.TemporaryDirectory() as tmp_root:
      ws_dir = os.path.join(tmp_root, "ws")
      custom_dir = os.path.join(tmp_root, "custom_rules")
      bin_dir = os.path.join(tmp_root, "bin")
      os.makedirs(ws_dir, exist_ok=True)
      os.makedirs(custom_dir, exist_ok=True)
      fake_semgrep = self._write_fake_semgrep(bin_dir)

      proj_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
      saved = SqliteScarStore().save_scar(
          proj_db,
          _sample_record(title="Ban Unsafe Eval", category="SEC"),
          tier="project",
      )
      scar_id = saved["scarId"]

      # 1. Corrupt .workflow/config.json during custom tier registration -> rolls back rule file.
      cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      with open(cfg_path, "w", encoding="utf-8") as fh:
        fh.write("{broken json")
      custom_rule = os.path.join(custom_dir, "python", f"{scar_id}.yaml")
      with self.assertRaises(ValueError):
        SemgrepRuleAuthor().author_and_automate(
            db_path=proj_db,
            scar_id=scar_id,
            scar_tier="project",
            rule_tier="custom",
            language="python",
            pattern="eval(...)",
            workspace_dir=ws_dir,
            custom_rule_dir=custom_dir,
            register_config_scope="project-local",
            home_dir=tmp_root,
            semgrep_path=fake_semgrep,
        )
      self.assertFalse(os.path.exists(custom_rule))

      # 2. Valid config.json + failing automate_scar_in_db (e.g. read-only SQLite) -> rolls back both rule file and config.json.
      initial_cfg = json.dumps({"review": {"maxReviewRounds": 3}}, indent=2) + "\n"
      with open(cfg_path, "w", encoding="utf-8") as fh:
        fh.write(initial_cfg)

      with mock.patch(
          "lib.scars.rule_authoring.automate_scar_in_db",
          side_effect=sqlite3.OperationalError("attempt to write a readonly database"),
      ):
        with self.assertRaises(sqlite3.OperationalError):
          SemgrepRuleAuthor().author_and_automate(
              db_path=proj_db,
              scar_id=scar_id,
              scar_tier="project",
              rule_tier="custom",
              language="python",
              pattern="eval(...)",
              workspace_dir=ws_dir,
              custom_rule_dir=custom_dir,
              register_config_scope="project-local",
              home_dir=tmp_root,
              semgrep_path=fake_semgrep,
          )
      self.assertFalse(os.path.exists(custom_rule))
      with open(cfg_path, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), initial_cfg)

      # SQLite remains untouched (active, enforced_by NULL).
      conn = sqlite3.connect(proj_db)
      try:
        row = conn.execute(
            "SELECT lifecycle, enforced_by FROM scars WHERE id = ?",
            (scar_id,),
        ).fetchone()
      finally:
        conn.close()
      self.assertEqual(row, ("active", None))

  def test_blocker4_traversal_symlink_escape_and_malformed_yaml_fail_closed(
      self,
  ) -> None:
    """BLOCKER-4: Path traversal, symlink escape, and malformed YAML fail closed in author-rule and upstream-submit."""
    from lib.guards.semgrep_rules import detect_yaml_parser
    from lib.scars.rule_authoring import resolve_semgrep_rule_target

    with tempfile.TemporaryDirectory() as tmp_root:
      ws_dir = os.path.join(tmp_root, "ws")
      outside_dir = os.path.join(tmp_root, "outside")
      bin_dir = os.path.join(tmp_root, "bin")
      os.makedirs(ws_dir, exist_ok=True)
      os.makedirs(outside_dir, exist_ok=True)
      self._write_fake_semgrep(bin_dir)

      # 1. Direct traversal in language and scar_id.
      with self.assertRaises(ValueError) as lang_ctx:
        resolve_semgrep_rule_target(
            "SCAR-LOCAL-SEC-0001",
            "../evil",
            rule_tier="project",
            workspace_dir=ws_dir,
        )
      self.assertIn("forbidden path", str(lang_ctx.exception).lower())

      with self.assertRaises(ValueError) as id_ctx:
        resolve_semgrep_rule_target(
            "../SCAR-LOCAL-SEC-0001",
            "python",
            rule_tier="project",
            workspace_dir=ws_dir,
        )
      self.assertIn("invalid scar id", str(id_ctx.exception).lower())

      # 2. Symlink escape: .workflow/rules/python -> outside_dir must fail is_relative_to containment.
      rules_root = os.path.join(ws_dir, ".workflow", "rules")
      os.makedirs(rules_root, exist_ok=True)
      os.symlink(outside_dir, os.path.join(rules_root, "python"))
      with self.assertRaises(ValueError) as sym_ctx:
        resolve_semgrep_rule_target(
            "SCAR-LOCAL-SEC-0001",
            "python",
            rule_tier="project",
            workspace_dir=ws_dir,
        )
      self.assertIn("escapes", str(sym_ctx.exception).lower())
      self.assertEqual(os.listdir(outside_dir), [])

      # 3. Malformed YAML in author-rule --rule-yaml and upstream-submit --semgrep-rule (including --approved).
      if detect_yaml_parser() is not None:
        bad_yaml_path = os.path.join(tmp_root, "malformed.yaml")
        with open(bad_yaml_path, "w", encoding="utf-8") as fh:
          fh.write("rules:\n  - id: [unterminated\n")

        ws2 = os.path.join(tmp_root, "ws2")
        os.makedirs(ws2, exist_ok=True)
        proj_db = os.path.join(ws2, ".workflow", "scars", "scars_registry.db")
        saved = SqliteScarStore().save_scar(
            proj_db, _sample_record(title="Ban Eval", category="SEC"), tier="project"
        )
        scar_id = saved["scarId"]
        dest_rule = os.path.join(ws2, ".workflow", "rules", "python", f"{scar_id}.yaml")

        with mock.patch.dict(os.environ, _isolated_env(tmp_root, {"PATH": bin_dir}), clear=True):
          out_ar, err_ar = io.StringIO(), io.StringIO()
          rc_ar = ScarMinerScript().execute(
              args=[
                  "author-rule",
                  "--tier",
                  "project",
                  "--rule-tier",
                  "project",
                  "--workspace",
                  ws2,
                  "--home",
                  tmp_root,
                  "--id",
                  scar_id,
                  "--language",
                  "python",
                  "--rule-yaml",
                  bad_yaml_path,
              ],
              stdout=out_ar,
              stderr=err_ar,
          )
        self.assertNotEqual(rc_ar, 0)
        self.assertIn("yaml", err_ar.getvalue().lower())
        self.assertFalse(os.path.exists(dest_rule))

        for mode_flag in ("--preview", "--approved"):
          with self.subTest(upstream_malformed=mode_flag):
            with mock.patch("subprocess.run") as mock_subp:
              out_u, err_u = io.StringIO(), io.StringIO()
              rc_u = ScarMinerScript().execute(
                  args=[
                      "upstream-submit",
                      mode_flag,
                      "--title",
                      "Block Unsafe Eval",
                      "--category",
                      "SEC",
                      "--wound",
                      "Calling eval executed attacker code.",
                      "--trap",
                      "Developers assumed internal config strings were static.",
                      "--reflex",
                      "Parse structured JSON instead of calling eval.",
                      "--socratic-probe",
                      "Does this parser avoid eval on untrusted strings?",
                      "--semgrep-rule",
                      bad_yaml_path,
                  ],
                  stdout=out_u,
                  stderr=err_u,
              )
            self.assertNotEqual(rc_u, 0)
            self.assertIn("yaml", err_u.getvalue().lower())
            for call_args in mock_subp.call_args_list:
              cmd = call_args.args[0] if call_args.args else []
              self.assertNotEqual(cmd[0] if cmd else "", "gh")

  def test_nbo1_nbo2_nbo3_home_dir_fence_length_and_legacy_language_fallback(
      self,
  ) -> None:
    """NBO-1, NBO-2, NBO-3: tilde workspace honors home_dir, fence exceeds max backticks, automate-plan handles legacy language tags."""
    from lib.scars.rule_authoring import resolve_semgrep_rule_target

    with tempfile.TemporaryDirectory() as tmp_root:
      fake_home = os.path.join(tmp_root, "fake_home")
      ws_dir = os.path.join(fake_home, "proj")
      os.makedirs(ws_dir, exist_ok=True)

      # NBO-1: ~/proj expands against explicit home_dir, not os.environ["HOME"].
      target = resolve_semgrep_rule_target(
          "SCAR-LOCAL-SEC-0001",
          "python",
          rule_tier="project",
          workspace_dir="~/proj",
          home_dir=fake_home,
      )
      self.assertEqual(
          target.rule_path,
          os.path.join(ws_dir, ".workflow", "rules", "python", "SCAR-LOCAL-SEC-0001.yaml"),
      )

      # NBO-2: 4-backtick code snippet gets wrapped in a 5-backtick fence.
      pub = UpstreamIssuePublisher()
      fenced = pub._format_code_fence("before\n````\ninner\n````\nafter", "markdown")
      self.assertEqual(fenced[0], "`````markdown")
      self.assertEqual(fenced[-1], "`````")

      # NBO-3: legacy unknown language tag in SQLite falls back cleanly in automate-plan.
      proj_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
      saved = SqliteScarStore().save_scar(
          proj_db,
          _sample_record(title="Legacy Language Scar", category="ARCH"),
          tier="project",
      )
      scar_id = saved["scarId"]
      conn = sqlite3.connect(proj_db)
      try:
        conn.execute(
            "UPDATE scars SET languages = ? WHERE id = ?",
            (json.dumps(["weird-legacy-lang"]), scar_id),
        )
        conn.commit()
      finally:
        conn.close()

      out_p, err_p = io.StringIO(), io.StringIO()
      rc_p = ScarMinerScript().execute(
          args=[
              "automate-plan",
              "--tier",
              "project",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--id",
              scar_id,
          ],
          stdout=out_p,
          stderr=err_p,
      )
      self.assertEqual(rc_p, 0, msg=err_p.getvalue())
      self.assertEqual(json.loads(out_p.getvalue())["language"], "universal")

      # Explicit invalid --language still fails closed.
      out_bad, err_bad = io.StringIO(), io.StringIO()
      rc_bad = ScarMinerScript().execute(
          args=[
              "automate-plan",
              "--tier",
              "project",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--id",
              scar_id,
              "--language",
              "weird-legacy-lang",
          ],
          stdout=out_bad,
          stderr=err_bad,
      )
      self.assertNotEqual(rc_bad, 0)

  def test_closeout_persists_automation_candidates_on_receipt_and_formats_closing_hint(
      self,
  ) -> None:
    """GH-663: closeout persists crossed automationCandidates on 90_scar_mining_receipt.json for make finish hint."""
    from lib.scars.closeout import (
        ScarMiningReceipt,
        Target90CloseoutStore,
        format_target90_closing_telemetry_hint,
    )
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws_dir = os.path.join(tmp_dir, "workspace")
      fake_home = os.path.join(tmp_dir, "home")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      os.makedirs(fake_home)
      proj_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
      tel_db = os.path.join(tmp_dir, "scar_telemetry.db")

      saved = SqliteScarStore().save_scar(
          proj_db,
          _sample_record(title="Repeated Project SQLite Scar", category="DB"),
          tier="project",
      )
      scar_id = saved["scarId"]

      store = ScarTelemetryStore(tel_db)
      fp = compute_repo_fingerprint(ws_dir)
      for prior_idx in (1, 2):
        store.ingest_receipt(
            ScarMiningReceipt(
                schema_version=1,
                ticket_id=f"GH-89{prior_idx}",
                disposition="no_scars",
                reason="Prior clean run.",
                regret_signal_count=0,
                scars_exposed=(
                    {"scarId": scar_id, "sourceTier": "project", "exposureKind": "queried"},
                ),
                sealed_at=f"2026-12-23T1{prior_idx}:00:00Z",
            ),
            repo_fingerprint=fp,
            makeflow_version="1.0.0",
        )

      with open(os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8") as fh:
        json.dump({"ticketId": "GH-900"}, fh)
      with open(os.path.join(state_dir, "loaded_scars.json"), "w", encoding="utf-8") as fh:
        json.dump({"loadedIds": [scar_id]}, fh)

      out, err = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--telemetry-db",
              tel_db,
              "--no-scars",
              "--reason",
              "Clean closeout.",
              "--threshold",
              "3",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      payload = json.loads(out.getvalue())
      self.assertEqual(payload["automationCandidateCount"], 1)

      persisted = Target90CloseoutStore(state_dir).load()
      self.assertIsNotNone(persisted)
      assert persisted is not None
      self.assertEqual(len(persisted.automation_candidates), 1)
      self.assertEqual(persisted.automation_candidates[0]["scarId"], scar_id)

      hint = format_target90_closing_telemetry_hint(persisted)
      hint_lines = [ln for ln in hint.splitlines() if ln.strip()]
      self.assertGreaterEqual(len(hint_lines), 2)
      self.assertLessEqual(len(hint_lines), 4)
      self.assertIn(scar_id, hint)
      self.assertIn("python3 scripts/maintain_scars.py automation-candidates", hint)
      self.assertIn("python3 scripts/scar_miner.py upstream-feedback --mode stats", hint)

      # Clean receipt with neither automation candidates nor deferred regrets emits empty hint
      clean_receipt = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-901",
          disposition="no_scars",
          reason="Zero candidates and zero deferred.",
          regret_signal_count=0,
      )
      self.assertEqual(format_target90_closing_telemetry_hint(clean_receipt), "")

      # NBO-2: deferred-only hint and >5 candidates truncation
      deferred_only = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-902",
          disposition="autopilot_deferred",
          reason="Deferred under autopilot.",
          regret_signal_count=2,
          axis_triage=(
              {
                  "candidateIndex": 1,
                  "axis": "deferred",
                  "disposition": "autopilot_deferred",
                  "autopilotDeferred": True,
                  "summary": "Item one.",
                  "reference": "GH-902",
              },
              {
                  "candidateIndex": 2,
                  "axis": "deferred",
                  "disposition": "autopilot_deferred",
                  "autopilotDeferred": True,
                  "summary": "Item two.",
                  "reference": "GH-902",
              },
          ),
      )
      def_hint = format_target90_closing_telemetry_hint(deferred_only)
      def_lines = [ln for ln in def_hint.splitlines() if ln.strip()]
      self.assertEqual(len(def_lines), 3)
      self.assertIn("deferred 2 earlier-round regret items", def_hint)
      self.assertIn("maintain_scars.py deferred-regrets", def_hint)

      many_cands = ScarMiningReceipt(
          schema_version=1,
          ticket_id="GH-903",
          disposition="no_scars",
          reason="Seven candidates.",
          regret_signal_count=0,
          automation_candidates=tuple(
              {"scarId": f"SCAR-DB-000{i}"} for i in range(1, 8)
          ),
      )
      many_hint = format_target90_closing_telemetry_hint(many_cands)
      self.assertIn("(+2 more)", many_hint)
      self.assertIn("SCAR-DB-0005", many_hint)
      self.assertNotIn("SCAR-DB-0006", many_hint)

      # NBO-1: parse_candidate_disposition_spec explicitly rejects autopilot_deferred
      from lib.scars.closeout import (
          CloseoutValidationError,
          parse_candidate_disposition_spec,
      )

      for raw_spec in (
          "1:autopilot_deferred:deferred:GH-663",
          "1:autopilot_deferred:axis2:GH-663",
      ):
        with self.assertRaises(CloseoutValidationError) as ctx_spec:
          parse_candidate_disposition_spec(raw_spec)
        self.assertIn("--autopilot", str(ctx_spec.exception))

      with self.assertRaises(CloseoutValidationError) as ctx_unknown:
        parse_candidate_disposition_spec("1:bogus:axis1")
      self.assertNotIn("autopilot_deferred", str(ctx_unknown.exception))


class TestCompactCloseoutStdout(unittest.TestCase):
  """GH-915: Verifies compact closeout summary formatting and CLI stdout modes."""

  def test_build_compact_closeout_summary_allowlist_isolation_and_size_cap(
      self,
  ) -> None:
    """GH-915: build_compact_closeout_summary allowlists 21 keys, isolates lists, and caps large automationSummary."""
    from lib.scars.closeout import (
        COMPACT_CLOSEOUT_SUMMARY_KEYS,
        build_compact_closeout_summary,
    )

    candidates = [
        {
            "scarId": f"SCAR-LANG-PYTHON-ARCH-{idx:04d}",
            "tier": "bundled",
            "nExposed": 10 + idx,
            "nCited": 5,
            "summary": "Large candidate payload " * 30,
        }
        for idx in range(1, 51)
    ]
    raw_summary = (
        "50 non-enforced session-exposed scars reached the exposure "
        "threshold (3): "
        + ", ".join(c["scarId"] for c in candidates)
        + ". Review D < N * C automation options optionally without blocking closeout."
    )
    saved_src = ["SCAR-LOCAL-ARCH-0001"]
    hybrid_src = ["SCAR-LOCAL-TEST-0002"]
    auto_src = ["SCAR-LOCAL-PROC-0003"]
    full_payload = {
        "schemaVersion": 1,
        "ticketId": "GH-915",
        "disposition": "autopilot_deferred",
        "reason": "Post-commit autopilot closeout.",
        "regretSignalCount": 2,
        "actionableCount": 0,
        "alreadyHandledCount": 0,
        "deferredCount": 2,
        "axisTriage": [{"candidateIndex": 1, "axis": "deferred"}],
        "savedScarIds": saved_src,
        "hybridScarIds": hybrid_src,
        "automatedScarIds": auto_src,
        "scarsExposed": [
            {"scarId": f"SCAR-ARCH-{i:04d}", "sourceTier": "bundled"}
            for i in range(1, 61)
        ],
        "criticRounds": 2,
        "criticBlockers": 1,
        "botFindingsAccepted": 1,
        "retractedPremiseBounces": 0,
        "tddForensicAnomalies": 0,
        "sealedAt": "2026-12-30T20:00:00Z",
        "sessionAudit": {"totalQueries": 120, "hitRate": 0.95},
        "queryRelevanceDeltas": [
            {
                "query_term": f"term{i}",
                "scar_id": f"SCAR-ARCH-{i:04d}",
                "relevant_delta": 1,
                "irrelevant_delta": 0,
            }
            for i in range(1, 151)
        ],
        "packFeedback": [{"packId": "docker-mcp", "itemId": "SCAR-DOCKER-0001"}],
        "receiptPath": "/tmp/ws/.workflow/state/90_scar_mining_receipt.json",
        "telemetryIngested": True,
        "telemetryDbPath": "/tmp/home/scar_telemetry.db",
        "runId": "run-915-abc",
        "queryRelevanceRecorded": 150,
        "historyUpdated": True,
        "automationExposureThreshold": 3,
        "automationCandidateCount": 50,
        "automationCandidates": candidates,
        "automationSummary": raw_summary,
    }

    compact = build_compact_closeout_summary(full_payload)
    expected_keys = {
        "schemaVersion",
        "ticketId",
        "disposition",
        "reason",
        "regretSignalCount",
        "actionableCount",
        "alreadyHandledCount",
        "deferredCount",
        "savedScarIds",
        "hybridScarIds",
        "automatedScarIds",
        "criticRounds",
        "criticBlockers",
        "botFindingsAccepted",
        "receiptPath",
        "telemetryIngested",
        "runId",
        "queryRelevanceRecorded",
        "historyUpdated",
        "automationCandidateCount",
        "automationSummary",
    }
    self.assertEqual(set(COMPACT_CLOSEOUT_SUMMARY_KEYS), expected_keys)
    self.assertEqual(set(compact.keys()), expected_keys)

    for omitted in (
        "automationCandidates",
        "queryRelevanceDeltas",
        "scarsExposed",
        "sessionAudit",
        "axisTriage",
        "packFeedback",
        "telemetryDbPath",
    ):
      self.assertNotIn(omitted, compact)

    self.assertEqual(compact["ticketId"], "GH-915")
    self.assertEqual(compact["runId"], "run-915-abc")
    self.assertEqual(compact["queryRelevanceRecorded"], 150)
    self.assertIs(compact["historyUpdated"], True)
    self.assertEqual(compact["automationCandidateCount"], 50)
    self.assertIn("SCAR-LANG-PYTHON-ARCH-0005", compact["automationSummary"])
    self.assertIn("(+45 more)", compact["automationSummary"])
    self.assertNotIn("SCAR-LANG-PYTHON-ARCH-0006", compact["automationSummary"])

    encoded = json.dumps(compact, indent=2, allow_nan=False).encode("utf-8")
    self.assertLess(len(encoded), 1536)

    # SCAR-LANG-PYTHON-DATA-0003: mutating returned lists must not alias source lists
    compact["savedScarIds"].append("SCAR-MUTATED")
    compact["hybridScarIds"].append("SCAR-MUTATED")
    compact["automatedScarIds"].append("SCAR-MUTATED")
    self.assertEqual(saved_src, ["SCAR-LOCAL-ARCH-0001"])
    self.assertEqual(hybrid_src, ["SCAR-LOCAL-TEST-0002"])
    self.assertEqual(auto_src, ["SCAR-LOCAL-PROC-0003"])

    # Small candidate count (<= 5) keeps summary verbatim and defaults historyUpdated to False
    small_payload = dict(full_payload)
    small_payload.pop("historyUpdated", None)
    small_payload["automationCandidates"] = candidates[:2]
    small_payload["automationCandidateCount"] = 2
    small_payload["automationSummary"] = (
        "2 non-enforced session-exposed scars reached the exposure threshold (3): "
        "SCAR-LANG-PYTHON-ARCH-0001, SCAR-LANG-PYTHON-ARCH-0002."
    )
    compact_small = build_compact_closeout_summary(small_payload)
    self.assertIs(compact_small["historyUpdated"], False)
    self.assertEqual(
        compact_small["automationSummary"], small_payload["automationSummary"]
    )

    # NBO-2: exact 5-vs-6 candidate preview boundary
    five_payload = dict(full_payload)
    five_payload["automationCandidates"] = candidates[:5]
    five_payload["automationCandidateCount"] = 5
    five_payload["automationSummary"] = (
        "5 non-enforced session-exposed scars reached the exposure threshold (3): "
        + ", ".join(c["scarId"] for c in candidates[:5])
        + "."
    )
    compact_five = build_compact_closeout_summary(five_payload)
    self.assertEqual(
        compact_five["automationSummary"], five_payload["automationSummary"]
    )
    self.assertNotIn("more)", compact_five["automationSummary"])

    six_payload = dict(full_payload)
    six_payload["automationCandidates"] = candidates[:6]
    six_payload["automationCandidateCount"] = 6
    compact_six = build_compact_closeout_summary(six_payload)
    self.assertIn("SCAR-LANG-PYTHON-ARCH-0005", compact_six["automationSummary"])
    self.assertIn("(+1 more)", compact_six["automationSummary"])
    self.assertNotIn(
        "SCAR-LANG-PYTHON-ARCH-0006", compact_six["automationSummary"]
    )

    # NBO-1 + NBO-2: >5 candidates lacking scarId omits preview colon and double space
    empty_id_payload = dict(full_payload)
    empty_id_payload["automationCandidates"] = [{"tier": "bundled"} for _ in range(6)]
    empty_id_payload["automationCandidateCount"] = 6
    compact_empty_id = build_compact_closeout_summary(empty_id_payload)
    self.assertEqual(
        compact_empty_id["automationSummary"],
        "6 non-enforced session-exposed scars reached the exposure threshold (3). "
        "See receiptPath for full details.",
    )
    self.assertNotIn("  ", compact_empty_id["automationSummary"])
    self.assertNotIn("(+", compact_empty_id["automationSummary"])

    # NBO-2: _emit_json rejects non-standard float("nan") per SCAR-LANG-PYTHON-WIRE-0001
    script = ScarMinerScript()
    script.stdout = io.StringIO()
    with self.assertRaises(ValueError):
      script._emit_json({"bad": float("nan")})

  def _setup_heavy_autopilot_workspace(
      self, tmp: str, *, num_project_scars: int = 45
  ) -> Dict[str, str]:
    """Builds a hermetic armed-autopilot workspace with many scars and deltas."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.approval_state import ApprovalStateStore
    from lib.guards.turn_boundary import record_gate_entry
    from lib.scars.db import upsert_scar
    from lib.ticket_state import TicketMetadata, TicketStateStore

    ws_dir = os.path.join(tmp, "ws")
    fake_home = os.path.join(tmp, "home")
    state_dir = os.path.join(ws_dir, ".workflow", "state")
    scars_dir = os.path.join(ws_dir, ".workflow", "scars")
    os.makedirs(state_dir, exist_ok=True)
    os.makedirs(scars_dir, exist_ok=True)
    os.makedirs(fake_home, exist_ok=True)

    proj_db = os.path.join(scars_dir, "scars_registry.db")
    scar_ids: List[str] = []
    for idx in range(1, num_project_scars + 1):
      sid = f"SCAR-LOCAL-ARCH-{idx:04d}"
      scar_ids.append(sid)
      upsert_scar(
          proj_db,
          {
              "id": sid,
              "title": f"Local architecture guard {idx}",
              "category": "ARCH",
              "languages": ["python"],
              "workflow_phases": ["Target 30: tdd"],
              "applies_when": "When writing Python CLI summaries.",
              "wound": f"Verbose payload overflowed stdout in case {idx}.",
              "trap": f"Dumped full arrays blindly in case {idx}.",
              "reflex": f"Emit allowlisted compact summaries in case {idx}.",
              "socratic_probe": f"Did case {idx} bound stdout size?",
              "keywords": f"compact stdout summary case{idx}",
              "source": "local",
              "lifecycle": "active",
          },
      )

    tr_path = os.path.join(tmp, "transcript.jsonl")
    transcript_steps = [
        {
            "step_index": 0,
            "type": "PLANNER_RESPONSE",
            "content": "Entering Target 50",
            "tool_calls": [
                {
                    "name": "run_command",
                    "args": {
                        "CommandLine": (
                            "make -f .workflow/state/Makefile commit APPROVED=1"
                        )
                    },
                }
            ],
        },
        {
            "step_index": 1,
            "type": "USER_INPUT",
            "content": "Commit approved with autopilot to make finish.",
        },
    ]
    with open(tr_path, "w", encoding="utf-8") as fh:
      for step in transcript_steps:
        fh.write(json.dumps(step) + "\n")

    TicketStateStore(state_dir).save(
        TicketMetadata(
            ticket_id="GH-915",
            title="Compact closeout stdout",
            branch="feat/915-compact-closeout-stdout",
        )
    )
    ActiveStateStore(state_dir).save(
        ActiveTargetState(
            target="T90",
            target_name="finish",
            previous_target="T80",
            status="ACTIVE",
            ticket_id="GH-915",
            branch="feat/915-compact-closeout-stdout",
        )
    )
    approvals = ApprovalStateStore(state_dir)
    approvals.record_plan_approval("a" * 64, ())
    approvals.record_review_approval(1, "f" * 40)
    approvals.arm_autopilot(
        ticket_id="GH-915",
        human_turn_step_index=1,
        transcript_path=tr_path,
    )
    record_gate_entry(state_dir, "T45", "T50", transcript_path=tr_path)

    with open(
        os.path.join(ws_dir, ".workflow", "history.json"),
        "w",
        encoding="utf-8",
    ) as fh:
      json.dump([{"id": "GH-915", "title": "Compact closeout stdout"}], fh)

    # Populate 45 exposed scars + 150 bundled query relevance ratings + 1 critic blocker
    relevance_entries = [
        {
            "query": f"compact_term_{i}",
            "scar_id": "SCAR-ARCH-0010",
            "relevant": True,
        }
        for i in range(1, 151)
    ]
    with open(
        os.path.join(state_dir, "15_archaeology_receipt.json"),
        "w",
        encoding="utf-8",
    ) as fh:
      json.dump(
          {
              "ticket_id": "GH-915",
              "hosting_mode": "GITHUB",
              "subprojects": ["."],
              "belnap_facts": [
                  {
                      "claim": "Closeout dumps full JSON.",
                      "truth_state": "ESTABLISHED",
                      "evidence": "lib/scars/miner.py:3032",
                  }
              ],
              "testing_strategy": {
                  "failure_mechanism": "Verbose stdout.",
                  "burden_balance": "Fast unittest.",
                  "scenarios": ["Compact stdout under 1.5 KB."],
              },
              "consulted_references": ["skills/makeflow/references/02_archaeology_and_planning.md"],
              "applicable_scars": [
                  {"id": sid, "probe": f"Probe for {sid}?"} for sid in scar_ids
              ]
              + [{"id": "SCAR-ARCH-0010", "probe": "Preserve structured data?"}],
              "scar_relevance": relevance_entries,
          },
          fh,
      )

    with open(
        os.path.join(state_dir, "40_critic_review_round1.json"),
        "w",
        encoding="utf-8",
    ) as fh:
      json.dump(
          {
              "round": 1,
              "verdict": "REJECTED",
              "pillars": {
                  "intent": "ok",
                  "verification": "ok",
                  "architecture": "ok",
                  "blast_radius": "ok",
                  "reviewer_defense": "ok",
                  "immune_defenses": "ok",
              },
              "blockers": [
                  {
                      "id": "BLOCKER-1",
                      "pillar": "verification",
                      "location": "lib/scars/miner.py:3032",
                      "wound": "Stdout payload exceeded 98 KB under autopilot.",
                      "trap": "Emitted unabridged arrays unconditionally.",
                      "diagnostic_invariant": "Keep compact stdout under 1.5 KB.",
                  }
              ],
              "non_blocking_observations": [],
          },
          fh,
      )

    return {
        "ws_dir": ws_dir,
        "fake_home": fake_home,
        "state_dir": state_dir,
        "tr_path": tr_path,
        "tel_db": os.path.join(tmp, "scar_telemetry.db"),
    }

  def test_closeout_cli_autopilot_emits_compact_stdout_and_persists_full_receipt(
      self,
  ) -> None:
    """GH-915: closeout --autopilot --update-history emits <1.5 KB JSON with 21 keys while persisting full receipt."""
    from lib.scars.closeout import (
        COMPACT_CLOSEOUT_SUMMARY_KEYS,
        SCAR_MINING_RECEIPT_FILENAME,
    )

    with tempfile.TemporaryDirectory() as tmp:
      env = self._setup_heavy_autopilot_workspace(tmp, num_project_scars=45)
      out_c, err_c = io.StringIO(), io.StringIO()
      rc = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              env["ws_dir"],
              "--home",
              env["fake_home"],
              "--autopilot",
              "--update-history",
              "--threshold",
              "1",
              "--transcript",
              env["tr_path"],
              "--telemetry-db",
              env["tel_db"],
          ],
          stdout=out_c,
          stderr=err_c,
      )
      self.assertEqual(rc, 0, msg=err_c.getvalue())
      raw_stdout = out_c.getvalue()
      self.assertLess(len(raw_stdout.encode("utf-8")), 1536)

      payload = json.loads(raw_stdout)
      self.assertEqual(set(payload.keys()), set(COMPACT_CLOSEOUT_SUMMARY_KEYS))
      for omitted in (
          "automationCandidates",
          "queryRelevanceDeltas",
          "scarsExposed",
          "sessionAudit",
          "axisTriage",
          "packFeedback",
      ):
        self.assertNotIn(omitted, payload)

      self.assertEqual(payload["schemaVersion"], 1)
      self.assertEqual(payload["ticketId"], "GH-915")
      self.assertEqual(payload["disposition"], "autopilot_deferred")
      self.assertEqual(payload["regretSignalCount"], 1)
      self.assertEqual(payload["deferredCount"], 1)
      self.assertEqual(payload["actionableCount"], 0)
      self.assertEqual(payload["criticRounds"], 1)
      self.assertEqual(payload["criticBlockers"], 1)
      self.assertIs(payload["telemetryIngested"], True)
      self.assertTrue(payload["runId"])
      self.assertEqual(payload["queryRelevanceRecorded"], 150)
      self.assertIs(payload["historyUpdated"], True)
      self.assertEqual(payload["automationCandidateCount"], 45)
      self.assertIn("(+40 more)", payload["automationSummary"])
      expected_receipt_path = os.path.join(
          env["state_dir"], SCAR_MINING_RECEIPT_FILENAME
      )
      self.assertEqual(payload["receiptPath"], expected_receipt_path)

      # Verify unabridged receipt on disk
      with open(expected_receipt_path, "r", encoding="utf-8") as fh:
        disk_receipt = json.load(fh)
      self.assertEqual(len(disk_receipt["automationCandidates"]), 45)
      self.assertEqual(len(disk_receipt["queryRelevanceDeltas"]), 150)
      self.assertGreaterEqual(len(disk_receipt["scarsExposed"]), 45)
      self.assertEqual(len(disk_receipt["axisTriage"]), 1)
      self.assertIn("sessionAudit", disk_receipt)

      # Verify --verbose and --full-output restore full stdout under --autopilot
      for flag in ("--verbose", "--full-output"):
        with self.subTest(flag=flag):
          out_v, err_v = io.StringIO(), io.StringIO()
          rc_v = ScarMinerScript().execute(
              args=[
                  "closeout",
                  "--workspace",
                  env["ws_dir"],
                  "--home",
                  env["fake_home"],
                  "--autopilot",
                  "--update-history",
                  "--threshold",
                  "1",
                  "--transcript",
                  env["tr_path"],
                  "--telemetry-db",
                  env["tel_db"],
                  flag,
              ],
              stdout=out_v,
              stderr=err_v,
          )
          self.assertEqual(rc_v, 0, msg=err_v.getvalue())
          verbose_payload = json.loads(out_v.getvalue())
          self.assertEqual(len(verbose_payload["automationCandidates"]), 45)
          self.assertEqual(len(verbose_payload["queryRelevanceDeltas"]), 150)
          self.assertGreaterEqual(len(verbose_payload["scarsExposed"]), 45)
          self.assertIn("sessionAudit", verbose_payload)
          self.assertIn("axisTriage", verbose_payload)
          self.assertTrue(verbose_payload["runId"])
          self.assertEqual(verbose_payload["queryRelevanceRecorded"], 150)

  def test_closeout_cli_interactive_default_compact_and_conflicting_flags(
      self,
  ) -> None:
    """GH-915: interactive closeout keeps full default, supports --compact, and rejects conflicting flags."""
    from lib.scars.closeout import (
        COMPACT_CLOSEOUT_SUMMARY_KEYS,
        SCAR_MINING_RECEIPT_FILENAME,
    )

    with tempfile.TemporaryDirectory() as tmp:
      ws_dir = os.path.join(tmp, "ws")
      fake_home = os.path.join(tmp, "home")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      os.makedirs(fake_home, exist_ok=True)
      with open(
          os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump({"ticket_id": "GH-915", "title": "Compact interactive"}, fh)
      tel_db = os.path.join(tmp, "scar_telemetry.db")
      receipt_path = os.path.join(state_dir, SCAR_MINING_RECEIPT_FILENAME)

      # 1. Conflicting --compact with --verbose or --full-output exits 2 before writing receipt
      for conflict_flag in ("--verbose", "--full-output"):
        with self.subTest(conflict_flag=conflict_flag):
          out_bad, err_bad = io.StringIO(), io.StringIO()
          rc_bad = ScarMinerScript().execute(
              args=[
                  "closeout",
                  "--workspace",
                  ws_dir,
                  "--home",
                  fake_home,
                  "--no-scars",
                  "--reason",
                  "Conflict check.",
                  "--telemetry-db",
                  tel_db,
                  "--compact",
                  conflict_flag,
              ],
              stdout=out_bad,
              stderr=err_bad,
          )
          self.assertEqual(rc_bad, 2)
          self.assertIn("not allowed with argument", err_bad.getvalue())
          self.assertFalse(os.path.exists(receipt_path))

      # 2. Interactive --compact emits compact stdout and full receipt on disk
      out_cmp, err_cmp = io.StringIO(), io.StringIO()
      rc_cmp = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--no-scars",
              "--reason",
              "Clean interactive compact run.",
              "--telemetry-db",
              tel_db,
              "--compact",
          ],
          stdout=out_cmp,
          stderr=err_cmp,
      )
      self.assertEqual(rc_cmp, 0, msg=err_cmp.getvalue())
      cmp_payload = json.loads(out_cmp.getvalue())
      self.assertEqual(set(cmp_payload.keys()), set(COMPACT_CLOSEOUT_SUMMARY_KEYS))
      self.assertIs(cmp_payload["historyUpdated"], False)
      self.assertTrue(cmp_payload["runId"])
      self.assertEqual(cmp_payload["queryRelevanceRecorded"], 0)
      self.assertEqual(cmp_payload["receiptPath"], receipt_path)
      self.assertNotIn("axisTriage", cmp_payload)
      self.assertNotIn("scarsExposed", cmp_payload)
      self.assertTrue(os.path.isfile(receipt_path))

      # 3. Default interactive closeout preserves backward-compatible full stdout
      out_full, err_full = io.StringIO(), io.StringIO()
      rc_full = ScarMinerScript().execute(
          args=[
              "closeout",
              "--workspace",
              ws_dir,
              "--home",
              fake_home,
              "--no-scars",
              "--reason",
              "Clean interactive default run.",
              "--telemetry-db",
              tel_db,
          ],
          stdout=out_full,
          stderr=err_full,
      )
      self.assertEqual(rc_full, 0, msg=err_full.getvalue())
      full_payload = json.loads(out_full.getvalue())
      self.assertIn("axisTriage", full_payload)
      self.assertIn("scarsExposed", full_payload)
      self.assertIn("automationCandidates", full_payload)
      self.assertIn("telemetryDbPath", full_payload)


if __name__ == "__main__":
  unittest.main()

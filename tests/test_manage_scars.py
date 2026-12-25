#!/usr/bin/env python3
"""Hermetic behavioral unit tests for user-local and project-local scar DB manager (GH-191)."""

import os
import sqlite3
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.indexing import upsert_scar
from lib.scars.query import query_scars
from lib.scars.schema import init_scars_db_schema


def _sample_scar_row(
    scar_id: str = "SCAR-LOCAL-DB-0001",
    *,
    title: str = "Close SQLite connections explicitly",
    category: str = "DB",
    source: str = "local",
) -> dict:
  """Build a valid scar record dictionary for hermetic SQLite tests."""
  return {
      "id": scar_id,
      "title": title,
      "category": category,
      "languages": ["python"],
      "frameworks": ["sqlite"],
      "diagnostic_codes": [],
      "workflow_phases": ["Target 30: tdd"],
      "applies_when": "Opening SQLite connections in Python",
      "wound": "Open SQLite handles leak file descriptors until garbage collection.",
      "trap": "Developers assume with sqlite3.connect closes the connection.",
      "circuit_breaker": "If code skips conn.close, stop and wrap it.",
      "reflex": "Close every SQLite connection explicitly inside a finally block.",
      "socratic_probe": "Does every opened SQLite connection close inside finally?",
      "keywords": ["sqlite connection close", "python sqlite3 finally"],
      "source": source,
      "lifecycle": "active",
      "enforced_by": None,
      "active": 1,
      "vetted": 1,
  }


class TestDeleteScarFromDb(unittest.TestCase):
  """Tests atomic SQLite scar deletion, FTS5 rebuild, and db facade identity (GH-191)."""

  def test_delete_scar_removes_row_rebuilds_fts_and_updates_db_size_meta(self) -> None:
    """Deleting one scar removes it from scars and scars_fts while preserving peers."""
    from lib.scars import db as scars_db
    from lib.scars import indexing as scars_indexing

    self.assertIs(scars_db.delete_scar_from_db, scars_indexing.delete_scar_from_db)

    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "scars_registry.db")
      upsert_scar(db_path, _sample_scar_row("SCAR-LOCAL-DB-0001", title="Alpha SQLite rule"))
      upsert_scar(db_path, _sample_scar_row("SCAR-LOCAL-DB-0002", title="Beta SQLite rule"))

      receipt = scars_indexing.delete_scar_from_db(
          db_path, "SCAR-LOCAL-DB-0001", vacuum=True
      )
      self.assertEqual(receipt["id"], "SCAR-LOCAL-DB-0001")
      self.assertEqual(receipt["db_path"], os.path.abspath(db_path))
      self.assertTrue(receipt["deleted"])
      self.assertEqual(receipt["db_size_bytes"], os.path.getsize(db_path))

      remaining = query_scars(db_path, query="sqlite", language="python")
      self.assertEqual([row["id"] for row in remaining], ["SCAR-LOCAL-DB-0002"])

      deleted_hits = query_scars(db_path, query="Alpha", language="python")
      self.assertEqual(deleted_hits, [])

  def test_delete_scar_rejects_missing_db_invalid_inputs_and_unknown_id(self) -> None:
    """delete_scar_from_db fails closed with specific errors on invalid inputs."""
    from lib.scars.indexing import delete_scar_from_db

    with self.assertRaisesRegex(ValueError, "non-empty filesystem path"):
      delete_scar_from_db("", "SCAR-LOCAL-DB-0001")

    with tempfile.TemporaryDirectory() as tmpdir:
      missing_db = os.path.join(tmpdir, "missing.db")
      with self.assertRaisesRegex(ValueError, "Scars database not found"):
        delete_scar_from_db(missing_db, "SCAR-LOCAL-DB-0001")
      self.assertFalse(os.path.exists(missing_db))

      db_path = os.path.join(tmpdir, "scars_registry.db")
      upsert_scar(db_path, _sample_scar_row("SCAR-LOCAL-DB-0001"))

      with self.assertRaisesRegex(ValueError, "single-line string"):
        delete_scar_from_db(db_path, "SCAR-LOCAL-DB-0001\nDROP")

      with self.assertRaisesRegex(ValueError, "does not exist"):
        delete_scar_from_db(db_path, "SCAR-LOCAL-DB-9999")

  def test_delete_scar_supports_caller_managed_in_memory_connection(self) -> None:
    """delete_scar_from_db reuses a caller-managed :memory: connection without closing it."""
    from lib.scars.indexing import delete_scar_from_db

    conn = sqlite3.connect(":memory:")
    try:
      init_scars_db_schema(conn)
      upsert_scar(
          ":memory:",
          _sample_scar_row("SCAR-LOCAL-DB-0001"),
          conn=conn,
          rebuild_fts=True,
          commit=True,
      )
      receipt = delete_scar_from_db(":memory:", "SCAR-LOCAL-DB-0001", conn=conn)
      self.assertEqual(receipt["db_path"], ":memory:")
      self.assertTrue(receipt["deleted"])
      cur = conn.cursor()
      cur.execute("SELECT COUNT(*) FROM scars")
      self.assertEqual(cur.fetchone()[0], 0)
      cur.execute("SELECT COUNT(*) FROM scars_fts")
      self.assertEqual(cur.fetchone()[0], 0)
    finally:
      conn.close()


class TestUserScarJsonAndValidation(unittest.TestCase):
  """Tests canonical user scar JSON formatting, strict parsing, and validation (GH-191)."""

  def _valid_payload(self, **overrides: object) -> dict:
    """Return a clean valid user-editable scar JSON payload."""
    base = {
        "id": "SCAR-LOCAL-DB-0001",
        "title": "Close SQLite connections explicitly",
        "category": "DB",
        "languages": ["python"],
        "frameworks": ["sqlite"],
        "diagnostic_codes": [],
        "mf_targets": [20, 30],
        "workflow_phases": ["Target 20: plan", "Target 30: tdd"],
        "applies_when": "Opening SQLite connections in Python",
        "wound": "Open SQLite handles leak file descriptors until garbage collection.",
        "trap": "Developers assume with sqlite3.connect closes the connection.",
        "circuit_breaker": "If code skips conn.close, stop and wrap it.",
        "reflex": "Close every SQLite connection explicitly inside a finally block.",
        "socratic_probe": "Does every opened SQLite connection close inside finally?",
        "keywords": ["sqlite connection close", "python sqlite3 finally"],
        "license": "Proprietary-Internal",
        "reference_source": "Team postmortem",
        "reference_url": "https://example.com/postmortems/42",
        "lifecycle": "active",
        "enforced_by": None,
        "active": 1,
    }
    base.update(overrides)
    return base

  def test_format_template_and_strict_json_round_trip(self) -> None:
    """format_user_scar_json, build_new_scar_template, and strict JSON reject NaN/Infinity."""
    from lib.scars.manager import (
        USER_SCAR_JSON_FIELDS,
        build_new_scar_template,
        format_user_scar_json,
        parse_strict_json,
        serialize_pretty_json,
    )

    template = build_new_scar_template(category="DB")
    self.assertEqual(tuple(template.keys()), USER_SCAR_JSON_FIELDS)
    self.assertIsNone(template["id"])
    self.assertEqual(template["category"], "DB")
    self.assertEqual(template["languages"], ["universal"])
    self.assertEqual(template["lifecycle"], "active")
    self.assertEqual(template["active"], 1)

    rendered = serialize_pretty_json(template)
    self.assertTrue(rendered.endswith("\n"))
    self.assertEqual(parse_strict_json(rendered), template)

    with self.assertRaisesRegex(ValueError, "Non-standard JSON constant"):
      parse_strict_json('{"active": NaN}')
    with self.assertRaisesRegex(ValueError, "Non-standard JSON constant"):
      parse_strict_json('{"active": Infinity}')
    with self.assertRaises(ValueError):
      serialize_pretty_json({"val": float("nan")})

    formatted = format_user_scar_json({
        "id": "SCAR-USER-ARCH-0003",
        "title": "Isolate IO helpers",
        "category": "ARCH",
        "languages": '["python"]',
        "frameworks": "[]",
        "diagnostic_codes": "[]",
        "mf_targets": "[15, 20]",
        "workflow_phases": '["Target 15: archaeology", "Target 20: plan"]',
        "applies_when": "Structuring CLI modules",
        "wound": "Mixed IO resists unit tests.",
        "trap": "Embedding subprocess calls inside logic.",
        "circuit_breaker": "",
        "reflex": "Inject IO collaborators through constructors.",
        "socratic_probe": "Can unit tests replace every IO collaborator?",
        "keywords": '["dependency injection"]',
        "license": None,
        "reference_source": None,
        "reference_url": None,
        "lifecycle": "active",
        "enforced_by": None,
        "active": 1,
    })
    self.assertEqual(tuple(formatted.keys()), USER_SCAR_JSON_FIELDS)
    self.assertEqual(formatted["languages"], ["python"])
    self.assertEqual(formatted["mf_targets"], [15, 20])
    self.assertEqual(formatted["keywords"], ["dependency injection"])

  def test_validate_user_scar_payload_accepts_valid_and_custom_licenses(self) -> None:
    """Valid user scars with arbitrary licenses or canonical category aliases pass validation."""
    from lib.scars.manager import validate_user_scar_payload

    self.assertEqual(
        validate_user_scar_payload(self._valid_payload(), require_id=True), []
    )
    self.assertEqual(
        validate_user_scar_payload(
            self._valid_payload(id=None, category="Database"), require_id=False
        ),
        [],
    )
    self.assertEqual(
        validate_user_scar_payload(
            self._valid_payload(
                lifecycle="automated", enforced_by="semgrep:.workflow/rules/db.yaml"
            ),
            require_id=True,
        ),
        [],
    )

  def test_validate_user_scar_payload_rejects_schema_prose_and_domain_errors(self) -> None:
    """Validator catches unknown keys, bogus categories, Simple English, probe, lifecycle, and URL errors."""
    from lib.scars.manager import validate_user_scar_payload

    errs_unknown = validate_user_scar_payload(self._valid_payload(typo_key="x"))
    self.assertTrue(any("unknown key 'typo_key'" in e for e in errs_unknown), errs_unknown)

    errs_missing_id = validate_user_scar_payload(
        self._valid_payload(id=None), require_id=True
    )
    self.assertTrue(any("field 'id'" in e for e in errs_missing_id), errs_missing_id)

    errs_bad_cat = validate_user_scar_payload(self._valid_payload(category="DABASE"))
    self.assertTrue(any("unknown domain 'DABASE'" in e for e in errs_bad_cat), errs_bad_cat)

    errs_prose = validate_user_scar_payload(
        self._valid_payload(
            wound="This sentence has a forbidden contraction it's bad; and semicolon.",
            socratic_probe="Not a question.",
        )
    )
    self.assertTrue(any("semicolon" in e for e in errs_prose), errs_prose)
    self.assertTrue(any("contraction" in e for e in errs_prose), errs_prose)
    self.assertTrue(any("must end with '?'" in e for e in errs_prose), errs_prose)

    errs_lifecycle = validate_user_scar_payload(
        self._valid_payload(lifecycle="automated", enforced_by=None)
    )
    self.assertTrue(any("enforced_by" in e for e in errs_lifecycle), errs_lifecycle)

    errs_url = validate_user_scar_payload(
        self._valid_payload(reference_url="ftp://invalid.example/doc")
    )
    self.assertTrue(any("reference_url" in e for e in errs_url), errs_url)

    errs_active = validate_user_scar_payload(self._valid_payload(active=True))
    self.assertTrue(any("active" in e for e in errs_active), errs_active)

    errs_targets = validate_user_scar_payload(self._valid_payload(mf_targets=[999]))
    self.assertTrue(any("mf_targets" in e for e in errs_targets), errs_targets)


class TestUserScarDatabaseManager(unittest.TestCase):
  """Tests UserScarDatabaseManager tier guards, read-only ops, override lookup, and atomic import (GH-191)."""

  def _valid_payload(self, **overrides: object) -> dict:
    """Return a clean valid user-editable scar JSON payload."""
    base = {
        "id": None,
        "title": "Close SQLite connections explicitly",
        "category": "DB",
        "languages": ["python"],
        "frameworks": ["sqlite"],
        "diagnostic_codes": [],
        "mf_targets": [20, 30],
        "workflow_phases": ["Target 20: plan", "Target 30: tdd"],
        "applies_when": "Opening SQLite connections in Python",
        "wound": "Open SQLite handles leak file descriptors until garbage collection.",
        "trap": "Developers assume with sqlite3.connect closes the connection.",
        "circuit_breaker": "If code skips conn.close, stop and wrap it.",
        "reflex": "Close every SQLite connection explicitly inside a finally block.",
        "socratic_probe": "Does every opened SQLite connection close inside finally?",
        "keywords": ["sqlite connection close", "python sqlite3 finally"],
        "license": "MIT",
        "reference_source": None,
        "reference_url": None,
        "lifecycle": "active",
        "enforced_by": None,
        "active": 1,
    }
    base.update(overrides)
    return base

  def test_read_operations_never_create_missing_db_and_guard_bundled_writes(self) -> None:
    """describe_paths and list_scars stay read-only; writes targeting bundled_db fail closed."""
    from lib.scars.manager import UserScarDatabaseManager

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)
      bundled_db = os.path.join(
          plugin_root, "skills", "makeflow", "data", "scars_registry.db"
      )
      upsert_scar(bundled_db, _sample_scar_row("SCAR-DB-0001", source="makeflow"))

      mgr = UserScarDatabaseManager(
          tier="project",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      info = mgr.describe_paths()
      self.assertEqual(info["tier"], "project")
      self.assertFalse(os.path.exists(mgr.target_db))
      self.assertEqual(mgr.list_scars(), [])
      self.assertFalse(os.path.exists(mgr.target_db))

      bundled_mgr = UserScarDatabaseManager(
          tier="custom",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          custom_db=bundled_db,
          plugin_root=plugin_root,
      )
      with self.assertRaisesRegex(ValueError, "bundled Tier 1"):
        bundled_mgr.save_scar_payload(self._valid_payload())
      with self.assertRaisesRegex(ValueError, "bundled Tier 1"):
        bundled_mgr.delete_scar("SCAR-DB-0001")
      with self.assertRaisesRegex(ValueError, "bundled Tier 1"):
        bundled_mgr.import_scars([self._valid_payload()])

  def test_save_override_lookup_list_export_and_delete_lifecycle(self) -> None:
    """Manager saves auto-allocated IDs, resolves lower-tier overrides, filters, exports, and deletes."""
    from lib.scars.manager import UserScarDatabaseManager, UserScarValidationError

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)
      bundled_db = os.path.join(
          plugin_root, "skills", "makeflow", "data", "scars_registry.db"
      )
      upsert_scar(
          bundled_db,
          _sample_scar_row(
              "SCAR-DB-0001", title="Bundled SQLite rule", source="makeflow"
          ),
      )

      mgr = UserScarDatabaseManager(
          tier="project",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      saved = mgr.save_scar_payload(self._valid_payload())
      self.assertEqual(saved["id"], "SCAR-LOCAL-DB-0001")
      self.assertFalse(saved["updated"])

      # Cannot silently change ID when expected_id is enforced on edit
      with self.assertRaises(UserScarValidationError):
        mgr.save_scar_payload(
            self._valid_payload(id="SCAR-LOCAL-DB-0099"),
            expected_id="SCAR-LOCAL-DB-0001",
        )

      # Override lookup finds bundled scar read-only when include_lower_tiers=True
      missing, src_none = mgr.get_scar("SCAR-DB-0001", include_lower_tiers=False)
      self.assertIsNone(missing)
      self.assertIsNone(src_none)

      found, src_bundled = mgr.get_scar("SCAR-DB-0001", include_lower_tiers=True)
      self.assertIsNotNone(found)
      assert found is not None
      self.assertEqual(found["id"], "SCAR-DB-0001")
      self.assertEqual(os.path.realpath(src_bundled or ""), os.path.realpath(bundled_db))

      # Save override into project DB
      override_payload = dict(found)
      override_payload["title"] = "Project override for SQLite rule"
      override_saved = mgr.save_scar_payload(
          override_payload, expected_id="SCAR-DB-0001"
      )
      self.assertEqual(override_saved["id"], "SCAR-DB-0001")

      all_scars = mgr.list_scars()
      self.assertEqual(
          [row["id"] for row in all_scars],
          ["SCAR-DB-0001", "SCAR-LOCAL-DB-0001"],
      )
      filtered = mgr.list_scars(query="Project override")
      self.assertEqual([row["id"] for row in filtered], ["SCAR-DB-0001"])

      exported = mgr.export_scars()
      self.assertEqual(len(exported), 2)

      del_receipt = mgr.delete_scar("SCAR-LOCAL-DB-0001")
      self.assertTrue(del_receipt["deleted"])
      self.assertEqual([row["id"] for row in mgr.list_scars()], ["SCAR-DB-0001"])

  def test_atomic_batch_import_rejects_partial_failures_and_allocates_sequential_ids(
      self,
  ) -> None:
    """import_scars performs zero writes on any invalid entry and allocates distinct IDs atomically."""
    from lib.scars.manager import UserScarDatabaseManager, UserScarValidationError

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)

      mgr = UserScarDatabaseManager(
          tier="user",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      bad_batch = [
          self._valid_payload(title="First valid rule"),
          self._valid_payload(title="Invalid probe rule", socratic_probe="Not a question."),
      ]
      with self.assertRaises(UserScarValidationError):
        mgr.import_scars(bad_batch)
      self.assertFalse(os.path.exists(mgr.target_db))

      dup_batch = [
          self._valid_payload(id="SCAR-USER-DB-0010", title="Dup A"),
          self._valid_payload(id="SCAR-USER-DB-0010", title="Dup B"),
      ]
      with self.assertRaises(UserScarValidationError):
        mgr.import_scars(dup_batch)
      self.assertFalse(os.path.exists(mgr.target_db))

      good_batch = [
          self._valid_payload(title="First user rule"),
          self._valid_payload(title="Second user rule"),
      ]
      receipt = mgr.import_scars(good_batch)
      self.assertEqual(receipt["imported"], 2)
      self.assertEqual(
          receipt["ids"],
          ["SCAR-USER-DB-0001", "SCAR-USER-DB-0002"],
      )
      self.assertEqual(
          [row["id"] for row in mgr.list_scars()],
          ["SCAR-USER-DB-0001", "SCAR-USER-DB-0002"],
      )


class TestEditorLauncherAndInteractiveLoop(unittest.TestCase):
  """Tests EditorLauncher command resolution and interactive TTY re-edit recovery (GH-191)."""

  def _valid_payload(self, **overrides: object) -> dict:
    """Return a clean valid user-editable scar JSON payload."""
    base = {
        "id": "SCAR-LOCAL-DB-0001",
        "title": "Close SQLite connections explicitly",
        "category": "DB",
        "languages": ["python"],
        "frameworks": ["sqlite"],
        "diagnostic_codes": [],
        "mf_targets": [20, 30],
        "workflow_phases": ["Target 20: plan", "Target 30: tdd"],
        "applies_when": "Opening SQLite connections in Python",
        "wound": "Open SQLite handles leak file descriptors until garbage collection.",
        "trap": "Developers assume with sqlite3.connect closes the connection.",
        "circuit_breaker": "If code skips conn.close, stop and wrap it.",
        "reflex": "Close every SQLite connection explicitly inside a finally block.",
        "socratic_probe": "Does every opened SQLite connection close inside finally?",
        "keywords": ["sqlite connection close", "python sqlite3 finally"],
        "license": None,
        "reference_source": None,
        "reference_url": None,
        "lifecycle": "active",
        "enforced_by": None,
        "active": 1,
    }
    base.update(overrides)
    return base

  def test_editor_launcher_resolution_precedence_and_subprocess_shell_false(self) -> None:
    """EditorLauncher resolves --editor > VISUAL > EDITOR > fallback and passes argv with shell=False."""
    from unittest import mock
    from lib.scars.manager import EditorLauncher

    l_explicit = EditorLauncher(
        editor="code --wait", env={"VISUAL": "nano", "EDITOR": "vim"}
    )
    self.assertEqual(l_explicit.resolve_command(), ["code", "--wait"])

    l_visual = EditorLauncher(env={"VISUAL": "vim -u NONE", "EDITOR": "nano"})
    self.assertEqual(l_visual.resolve_command(), ["vim", "-u", "NONE"])

    l_editor = EditorLauncher(env={"VISUAL": "", "EDITOR": "nano"})
    self.assertEqual(l_editor.resolve_command(), ["nano"])

    l_default = EditorLauncher(env={})
    self.assertEqual(
        l_default.resolve_command(),
        ["notepad"] if os.name == "nt" else ["vi"],
    )

    fake_proc = mock.Mock(returncode=0)
    with mock.patch("lib.scars.manager.subprocess.run", return_value=fake_proc) as run_mock:
      rc = l_explicit.open("/tmp/sample.json")
      self.assertEqual(rc, 0)
      run_mock.assert_called_once_with(
          ["code", "--wait", "/tmp/sample.json"],
          check=False,
          shell=False,
      )

  def test_edit_loop_handles_unchanged_nonzero_exit_non_tty_and_temp_cleanup(self) -> None:
    """edit_scar_in_editor cleans up temp dir on unchanged, editor error, and non-TTY failure."""
    import io
    from lib.scars.manager import EditorLauncher, edit_scar_in_editor

    seen_paths: list = []

    def noop_runner(argv: list) -> int:
      seen_paths.append(argv[-1])
      self.assertTrue(os.path.isfile(argv[-1]))
      return 0

    err_buf = io.StringIO()
    res_unchanged = edit_scar_in_editor(
        self._valid_payload(),
        EditorLauncher(editor="stub", runner=noop_runner),
        filename="SCAR-LOCAL-DB-0001.json",
        require_id=True,
        is_tty=False,
        stderr=err_buf,
    )
    self.assertEqual(res_unchanged.status, "unchanged")
    self.assertFalse(os.path.exists(seen_paths[-1]))
    self.assertFalse(os.path.exists(os.path.dirname(seen_paths[-1])))

    def fail_exit_runner(argv: list) -> int:
      seen_paths.append(argv[-1])
      return 2

    res_exit = edit_scar_in_editor(
        self._valid_payload(),
        EditorLauncher(editor="stub", runner=fail_exit_runner),
        is_tty=False,
        stderr=io.StringIO(),
    )
    self.assertEqual(res_exit.status, "error")
    self.assertTrue(any("exited with status 2" in e for e in res_exit.errors))
    self.assertFalse(os.path.exists(seen_paths[-1]))

    def bad_json_runner(argv: list) -> int:
      seen_paths.append(argv[-1])
      with open(argv[-1], "w", encoding="utf-8") as fh:
        fh.write("{invalid json")
      return 0

    err_non_tty = io.StringIO()
    res_bad = edit_scar_in_editor(
        self._valid_payload(),
        EditorLauncher(editor="stub", runner=bad_json_runner),
        is_tty=False,
        stderr=err_non_tty,
    )
    self.assertEqual(res_bad.status, "error")
    self.assertTrue(any("Invalid JSON" in e for e in res_bad.errors))
    self.assertIn("Invalid JSON", err_non_tty.getvalue())
    self.assertFalse(os.path.exists(seen_paths[-1]))

  def test_edit_loop_tty_reedit_preserves_edits_and_succeeds_or_aborts(self) -> None:
    """Interactive TTY mode prompts [r]e-edit / [a]bort, preserves temp edits on r, and aborts on a."""
    import io
    from lib.scars.manager import (
        EditorLauncher,
        edit_scar_in_editor,
        parse_strict_json,
        serialize_pretty_json,
    )

    attempts = {"count": 0}
    seen_second_draft: list = []

    def fix_on_second_try(argv: list) -> int:
      attempts["count"] += 1
      path = argv[-1]
      if attempts["count"] == 1:
        bad = self._valid_payload(
            title="Updated title draft",
            socratic_probe="Missing question mark.",
        )
        with open(path, "w", encoding="utf-8") as fh:
          fh.write(serialize_pretty_json(bad))
      else:
        with open(path, "r", encoding="utf-8") as fh:
          current = parse_strict_json(fh.read())
        seen_second_draft.append(current["title"])
        current["socratic_probe"] = "Does every opened SQLite connection close?"
        with open(path, "w", encoding="utf-8") as fh:
          fh.write(serialize_pretty_json(current))
      return 0

    err_tty = io.StringIO()
    res_ok = edit_scar_in_editor(
        self._valid_payload(),
        EditorLauncher(editor="stub", runner=fix_on_second_try),
        require_id=True,
        expected_id="SCAR-LOCAL-DB-0001",
        is_tty=True,
        stdin=io.StringIO("r\n"),
        stderr=err_tty,
    )
    self.assertEqual(res_ok.status, "saved")
    self.assertEqual(attempts["count"], 2)
    self.assertEqual(seen_second_draft, ["Updated title draft"])
    assert res_ok.payload is not None
    self.assertEqual(res_ok.payload["title"], "Updated title draft")
    self.assertIn("must end with '?'", err_tty.getvalue())

    def always_bad_runner(argv: list) -> int:
      with open(argv[-1], "w", encoding="utf-8") as fh:
        fh.write(serialize_pretty_json(self._valid_payload(category="BOGUS")))
      return 0

    res_abort = edit_scar_in_editor(
        self._valid_payload(),
        EditorLauncher(editor="stub", runner=always_bad_runner),
        require_id=True,
        is_tty=True,
        stdin=io.StringIO("a\n"),
        stderr=io.StringIO(),
    )
    self.assertEqual(res_abort.status, "aborted")
    self.assertIsNone(res_abort.payload)


class TestManageScarsCli(unittest.TestCase):
  """Tests end-to-end ManageScarsScript CLI subcommands and thin script entrypoint (GH-191)."""

  def _valid_payload(self, **overrides: object) -> dict:
    """Return a clean valid user-editable scar JSON payload."""
    base = {
        "id": None,
        "title": "Close SQLite connections explicitly",
        "category": "DB",
        "languages": ["python"],
        "frameworks": ["sqlite"],
        "diagnostic_codes": [],
        "mf_targets": [20, 30],
        "workflow_phases": ["Target 20: plan", "Target 30: tdd"],
        "applies_when": "Opening SQLite connections in Python",
        "wound": "Open SQLite handles leak file descriptors until garbage collection.",
        "trap": "Developers assume with sqlite3.connect closes the connection.",
        "circuit_breaker": "If code skips conn.close, stop and wrap it.",
        "reflex": "Close every SQLite connection explicitly inside a finally block.",
        "socratic_probe": "Does every opened SQLite connection close inside finally?",
        "keywords": ["sqlite connection close", "python sqlite3 finally"],
        "license": "MIT",
        "reference_source": None,
        "reference_url": None,
        "lifecycle": "active",
        "enforced_by": None,
        "active": 1,
    }
    base.update(overrides)
    return base

  def test_cli_full_crud_editor_override_validate_export_and_import_workflow(self) -> None:
    """ManageScarsScript runs paths, add, list, show, edit, override, validate, export, import, delete."""
    import io
    import json
    from lib.scars.manager import (
        ManageScarsScript,
        parse_strict_json,
        serialize_pretty_json,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)
      bundled_db = os.path.join(
          plugin_root, "skills", "makeflow", "data", "scars_registry.db"
      )
      upsert_scar(
          bundled_db,
          _sample_scar_row(
              "SCAR-DB-0001", title="Bundled SQLite rule", source="makeflow"
          ),
      )

      base_flags = [
          "--workspace", ws,
          "--home", home,
          "--agent", "gemini",
          "--plugin-root", plugin_root,
      ]

      # 1. paths (read-only, creates no DB)
      out = io.StringIO()
      err = io.StringIO()
      rc = ManageScarsScript().execute(["paths", *base_flags], stdout=out, stderr=err)
      self.assertEqual(rc, 0, err.getvalue())
      paths_data = json.loads(out.getvalue())
      self.assertEqual(paths_data["tier"], "project")
      self.assertFalse(os.path.exists(paths_data["projectDb"]))

      # 2. add via editor runner
      def add_editor(argv: list) -> int:
        with open(argv[-1], "r", encoding="utf-8") as fh:
          draft = parse_strict_json(fh.read())
        draft.update(self._valid_payload(title="Project SQLite close rule"))
        with open(argv[-1], "w", encoding="utf-8") as fh:
          fh.write(serialize_pretty_json(draft))
        return 0

      out = io.StringIO()
      err = io.StringIO()
      rc = ManageScarsScript(editor_runner=add_editor, is_tty=False).execute(
          ["add", "--tier", "project", "--category", "DB", *base_flags],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      added = json.loads(out.getvalue())
      self.assertEqual(added["id"], "SCAR-LOCAL-DB-0001")

      # 3. list and show
      out = io.StringIO()
      rc = ManageScarsScript().execute(
          ["list", "--tier", "project", "--format", "json", *base_flags],
          stdout=out,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)
      listed = json.loads(out.getvalue())
      self.assertEqual([r["id"] for r in listed["scars"]], ["SCAR-LOCAL-DB-0001"])

      out = io.StringIO()
      rc = ManageScarsScript().execute(
          ["show", "SCAR-LOCAL-DB-0001", "--tier", "project", *base_flags],
          stdout=out,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc, 0)
      shown = json.loads(out.getvalue())
      self.assertEqual(shown["title"], "Project SQLite close rule")

      # 4. edit via editor runner
      def edit_editor(argv: list) -> int:
        with open(argv[-1], "r", encoding="utf-8") as fh:
          draft = parse_strict_json(fh.read())
        draft["title"] = "Updated SQLite close rule"
        with open(argv[-1], "w", encoding="utf-8") as fh:
          fh.write(serialize_pretty_json(draft))
        return 0

      out = io.StringIO()
      err = io.StringIO()
      rc = ManageScarsScript(editor_runner=edit_editor, is_tty=False).execute(
          ["edit", "SCAR-LOCAL-DB-0001", "--tier", "project", *base_flags],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      edited = json.loads(out.getvalue())
      self.assertTrue(edited["updated"])

      # 5. edit bundled scar without --override hints --override; with --override copies into project DB
      err_hint = io.StringIO()
      rc_hint = ManageScarsScript(editor_runner=edit_editor, is_tty=False).execute(
          ["edit", "SCAR-DB-0001", "--tier", "project", *base_flags],
          stdout=io.StringIO(),
          stderr=err_hint,
      )
      self.assertEqual(rc_hint, 1)
      self.assertIn("--override", err_hint.getvalue())

      out_ovr = io.StringIO()
      err_ovr = io.StringIO()
      rc_ovr = ManageScarsScript(editor_runner=edit_editor, is_tty=False).execute(
          ["edit", "SCAR-DB-0001", "--tier", "project", "--override", *base_flags],
          stdout=out_ovr,
          stderr=err_ovr,
      )
      self.assertEqual(rc_ovr, 0, err_ovr.getvalue())
      self.assertEqual(json.loads(out_ovr.getvalue())["id"], "SCAR-DB-0001")

      # 6. export to file, validate file, import into user DB
      export_path = os.path.join(tmpdir, "exported.json")
      out_exp = io.StringIO()
      err_exp = io.StringIO()
      rc_exp = ManageScarsScript().execute(
          ["export", "--tier", "project", "--output", export_path, *base_flags],
          stdout=out_exp,
          stderr=err_exp,
      )
      self.assertEqual(rc_exp, 0, err_exp.getvalue())
      self.assertTrue(os.path.isfile(export_path))

      out_val = io.StringIO()
      rc_val = ManageScarsScript().execute(
          ["validate", export_path],
          stdout=out_val,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_val, 0)
      val_data = json.loads(out_val.getvalue())
      self.assertTrue(val_data["valid"])
      self.assertEqual(val_data["checked"], 2)

      out_imp = io.StringIO()
      err_imp = io.StringIO()
      rc_imp = ManageScarsScript().execute(
          ["import", export_path, "--tier", "user", *base_flags],
          stdout=out_imp,
          stderr=err_imp,
      )
      self.assertEqual(rc_imp, 0, err_imp.getvalue())
      self.assertEqual(json.loads(out_imp.getvalue())["imported"], 2)

      # 7. delete requires --yes in non-TTY, succeeds with --yes
      err_del = io.StringIO()
      rc_del_no = ManageScarsScript(is_tty=False).execute(
          ["delete", "SCAR-LOCAL-DB-0001", "--tier", "project", *base_flags],
          stdout=io.StringIO(),
          stderr=err_del,
      )
      self.assertEqual(rc_del_no, 1)
      self.assertIn("--yes", err_del.getvalue())

      out_del = io.StringIO()
      err_del_ok = io.StringIO()
      rc_del_ok = ManageScarsScript(is_tty=False).execute(
          ["delete", "SCAR-LOCAL-DB-0001", "--tier", "project", "--yes", *base_flags],
          stdout=out_del,
          stderr=err_del_ok,
      )
      self.assertEqual(rc_del_ok, 0, err_del_ok.getvalue())
      self.assertTrue(json.loads(out_del.getvalue())["deleted"])

      # 8. add/edit --from-file, text/table output, show --include-lower-tiers, validate error, TTY delete
      from_file_path = os.path.join(tmpdir, "single_add.json")
      with open(from_file_path, "w", encoding="utf-8") as fh:
        fh.write(serialize_pretty_json(self._valid_payload(title="Added from file")))
      out_ff = io.StringIO()
      rc_ff = ManageScarsScript(is_tty=False).execute(
          ["add", "--tier", "project", "--from-file", from_file_path, *base_flags],
          stdout=out_ff,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_ff, 0)
      ff_id = json.loads(out_ff.getvalue())["id"]

      out_tbl = io.StringIO()
      rc_tbl = ManageScarsScript().execute(
          ["list", "--tier", "project", "--format", "table", *base_flags],
          stdout=out_tbl,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_tbl, 0)
      self.assertIn(ff_id, out_tbl.getvalue())

      out_pt = io.StringIO()
      rc_pt = ManageScarsScript().execute(
          ["paths", "--format", "text", *base_flags],
          stdout=out_pt,
          stderr=io.StringIO(),
      )
      self.assertEqual(rc_pt, 0)
      self.assertIn("Active tier: project", out_pt.getvalue())

      bad_val_file = os.path.join(tmpdir, "bad_scar.json")
      with open(bad_val_file, "w", encoding="utf-8") as fh:
        fh.write(serialize_pretty_json(self._valid_payload(category="BADCAT")))
      out_bval = io.StringIO()
      rc_bval = ManageScarsScript().execute(
          ["validate", bad_val_file], stdout=out_bval, stderr=io.StringIO()
      )
      self.assertEqual(rc_bval, 1)
      self.assertFalse(json.loads(out_bval.getvalue())["valid"])

      # TTY delete decline leaves row intact; confirm deletes row
      rc_decline = ManageScarsScript(is_tty=True).execute(
          ["delete", ff_id, "--tier", "project", *base_flags],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          stdin=io.StringIO("n\n"),
      )
      self.assertEqual(rc_decline, 0)
      rc_confirm = ManageScarsScript(is_tty=True).execute(
          ["delete", ff_id, "--tier", "project", *base_flags],
          stdout=io.StringIO(),
          stderr=io.StringIO(),
          stdin=io.StringIO("y\n"),
      )
      self.assertEqual(rc_confirm, 0)

  def test_thin_script_wrapper_exports_and_runs_help(self) -> None:
    """scripts/manage_scars.py re-exports ManageScarsScript cleanly and runs --help."""
    import subprocess
    import scripts.manage_scars as wrapper

    self.assertTrue(hasattr(wrapper, "ManageScarsScript"))
    self.assertTrue(hasattr(wrapper, "UserScarDatabaseManager"))
    proc = subprocess.run(
        [sys.executable, os.path.join(_REPO_ROOT, "scripts", "manage_scars.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    self.assertEqual(proc.returncode, 0, proc.stderr)
    self.assertIn("manage_scars.py", proc.stdout)
    for sub in ("paths", "list", "show", "add", "edit", "delete", "validate", "export", "import"):
      self.assertIn(sub, proc.stdout)


class TestRound1BlockerAndNboRemediation(unittest.TestCase):
  """Regression tests covering Round 1 BLOCKER-1..4 and NBO-1..3 (GH-191)."""

  def _valid_payload(self, **overrides: object) -> dict:
    """Return a clean valid user-editable scar JSON payload."""
    base = {
        "id": None,
        "title": "Close SQLite connections explicitly",
        "category": "DB",
        "languages": ["python"],
        "frameworks": ["sqlite"],
        "diagnostic_codes": [],
        "mf_targets": [20, 30],
        "workflow_phases": ["Target 20: plan", "Target 30: tdd"],
        "applies_when": "Opening SQLite connections in Python",
        "wound": "Open SQLite handles leak file descriptors until garbage collection.",
        "trap": "Developers assume with sqlite3.connect closes the connection.",
        "circuit_breaker": "If code skips conn.close, stop and wrap it.",
        "reflex": "Close every SQLite connection explicitly inside a finally block.",
        "socratic_probe": "Does every opened SQLite connection close inside finally?",
        "keywords": ["stale-old-keyword", "sqlite connection close"],
        "license": "MIT",
        "reference_source": None,
        "reference_url": None,
        "lifecycle": "active",
        "enforced_by": None,
        "active": 1,
    }
    base.update(overrides)
    return base

  def test_blocker1_batch_import_into_non_empty_db_never_overwrites_existing_ids(self) -> None:
    """BLOCKER-1: Multi-record auto-ID and mixed explicit+auto imports preserve existing SQLite rows."""
    from lib.scars.manager import UserScarDatabaseManager

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)

      mgr = UserScarDatabaseManager(
          tier="project",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      first = mgr.save_scar_payload(self._valid_payload(title="Original row one"))
      self.assertEqual(first["id"], "SCAR-LOCAL-DB-0001")

      # Batch of two id=None records into non-empty DB must allocate 0002 and 0003
      batch1 = mgr.import_scars([
          self._valid_payload(title="Imported row two"),
          self._valid_payload(title="Imported row three"),
      ])
      self.assertEqual(batch1["ids"], ["SCAR-LOCAL-DB-0002", "SCAR-LOCAL-DB-0003"])
      orig_row, _ = mgr.get_scar("SCAR-LOCAL-DB-0001")
      assert orig_row is not None
      self.assertEqual(orig_row["title"], "Original row one")

      # Mixed batch with explicit next ID (0004) + id=None must allocate 0005 without touching 0001
      batch2 = mgr.import_scars([
          self._valid_payload(id="SCAR-LOCAL-DB-0004", title="Explicit row four"),
          self._valid_payload(id=None, title="Auto row five"),
      ])
      self.assertEqual(batch2["ids"], ["SCAR-LOCAL-DB-0004", "SCAR-LOCAL-DB-0005"])
      orig_again, _ = mgr.get_scar("SCAR-LOCAL-DB-0001")
      assert orig_again is not None
      self.assertEqual(orig_again["title"], "Original row one")

  def test_blocker2_list_query_honors_include_inactive_and_readonly_db_file(self) -> None:
    """BLOCKER-2: list_scars(query=..., include_inactive=True) finds inactive scars strictly read-only."""
    from lib.scars.manager import UserScarDatabaseManager

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)

      mgr = UserScarDatabaseManager(
          tier="project",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      mgr.save_scar_payload(
          self._valid_payload(title="Active nebula sqlite rule", active=1)
      )
      mgr.save_scar_payload(
          self._valid_payload(title="Inactive nebula sqlite rule", active=0)
      )

      # Make SQLite DB file strictly read-only (0444) and verify query works without writes
      os.chmod(mgr.target_db, 0o444)
      try:
        active_only = mgr.list_scars(query="nebula", include_inactive=False)
        self.assertEqual([r["id"] for r in active_only], ["SCAR-LOCAL-DB-0001"])

        with_inactive = mgr.list_scars(query="nebula", include_inactive=True)
        self.assertEqual(
            [r["id"] for r in with_inactive],
            ["SCAR-LOCAL-DB-0001", "SCAR-LOCAL-DB-0002"],
        )
      finally:
        os.chmod(mgr.target_db, 0o644)

  def test_blocker3_user_tier_override_lookup_never_reads_higher_precedence_project_db(
      self,
  ) -> None:
    """BLOCKER-3: tier='user' get_scar(include_lower_tiers=True) reads bundled_db, never project_db."""
    from lib.scars.manager import UserScarDatabaseManager

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)

      bundled_db = os.path.join(
          plugin_root, "skills", "makeflow", "data", "scars_registry.db"
      )
      upsert_scar(
          bundled_db,
          _sample_scar_row(
              "SCAR-DB-0001", title="Bundled baseline rule", source="makeflow"
          ),
      )

      project_mgr = UserScarDatabaseManager(
          tier="project",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      project_mgr.save_scar_payload(
          self._valid_payload(
              id="SCAR-DB-0001", title="Private workspace override secret"
          )
      )

      user_mgr = UserScarDatabaseManager(
          tier="user",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      found, src_db = user_mgr.get_scar("SCAR-DB-0001", include_lower_tiers=True)
      self.assertIsNotNone(found)
      assert found is not None
      self.assertEqual(found["title"], "Bundled baseline rule")
      self.assertEqual(os.path.realpath(src_db or ""), os.path.realpath(bundled_db))

  def test_blocker4_edit_persists_mf_targets_and_clears_stale_keywords_and_flags_conflict(
      self,
  ) -> None:
    """BLOCKER-4: Conflicting mf_targets/workflow_phases fail validation; matching edits and keywords=[] persist."""
    from lib.scars.manager import (
        UserScarDatabaseManager,
        validate_user_scar_payload,
    )

    # Conflicting non-empty mf_targets vs workflow_phases must fail validation
    conflict_errs = validate_user_scar_payload(
        self._valid_payload(
            id="SCAR-LOCAL-DB-0001",
            mf_targets=[30, 40],
            workflow_phases=["Target 20: plan"],
        ),
        require_id=True,
    )
    self.assertTrue(
        any("conflict" in err.lower() for err in conflict_errs), conflict_errs
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)

      mgr = UserScarDatabaseManager(
          tier="project",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      saved = mgr.save_scar_payload(
          self._valid_payload(
              mf_targets=[20, 30],
              workflow_phases=["Target 20: plan", "Target 30: tdd"],
              keywords=["stale-obsolete-token", "sqlite close"],
          )
      )
      scar_id = saved["id"]

      # Edit mf_targets (clearing workflow_phases to derive) and clear keywords=[]
      updated_payload = self._valid_payload(
          id=scar_id,
          mf_targets=[30, 40],
          workflow_phases=[],
          keywords=[],
      )
      mgr.save_scar_payload(updated_payload, expected_id=scar_id)

      reloaded, _ = mgr.get_scar(scar_id)
      self.assertIsNotNone(reloaded)
      assert reloaded is not None
      self.assertEqual(reloaded["mf_targets"], [30, 40])
      self.assertEqual(
          reloaded["workflow_phases"],
          ["Target 30: tdd", "Target 40: review"],
      )
      self.assertNotIn("stale-obsolete-token", reloaded["keywords"])

  def test_nbo1_nbo2_nbo3_public_ensure_writable_tilde_export_and_executable_mode(
      self,
  ) -> None:
    """NBO-1, NBO-2, NBO-3: ensure_writable() is public, export expands ~, manage_scars.py is 0755."""
    import io
    import json
    import stat
    from lib.scars.manager import ManageScarsScript, UserScarDatabaseManager

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)

      bundled_db = os.path.join(
          plugin_root, "skills", "makeflow", "data", "scars_registry.db"
      )
      upsert_scar(bundled_db, _sample_scar_row("SCAR-DB-0001", source="makeflow"))

      bundled_mgr = UserScarDatabaseManager(
          tier="custom",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          custom_db=bundled_db,
          plugin_root=plugin_root,
      )
      with self.assertRaisesRegex(ValueError, "bundled Tier 1"):
        bundled_mgr.ensure_writable()

      proj_mgr = UserScarDatabaseManager(
          tier="project",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      proj_mgr.ensure_writable()
      proj_mgr.save_scar_payload(self._valid_payload())

      out = io.StringIO()
      err = io.StringIO()
      rc = ManageScarsScript().execute(
          [
              "export",
              "--tier",
              "project",
              "--output",
              "~/exported_scars.json",
              "--workspace",
              ws,
              "--home",
              home,
              "--agent",
              "gemini",
              "--plugin-root",
              plugin_root,
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      expected_out = os.path.join(home, "exported_scars.json")
      self.assertTrue(os.path.isfile(expected_out))
      self.assertEqual(json.loads(out.getvalue())["outputPath"], expected_out)

    script_mode = os.stat(
        os.path.join(_REPO_ROOT, "scripts", "manage_scars.py")
    ).st_mode
    self.assertTrue(bool(script_mode & stat.S_IXUSR))


class TestRound3NboRemediation(unittest.TestCase):
  """Regression tests for Round 3 NBO-1 and NBO-2 fixes."""

  def test_nbo1_upsert_scar_preserve_explicit_targets_derives_workflow_phases_when_omitted(
      self,
  ) -> None:
    """Direct upsert_scar(preserve_explicit_targets=True) derives workflow_phases if omitted."""
    import json

    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "project_scars.db")
      omitted_record = _sample_scar_row("SCAR-PROJ-DATA-0001")
      omitted_record.pop("workflow_phases", None)
      omitted_record["mf_targets"] = [50, 30]
      upsert_scar(db_path, omitted_record, preserve_explicit_targets=True)

      empty_record = _sample_scar_row("SCAR-PROJ-DATA-0002")
      empty_record["workflow_phases"] = []
      empty_record["mf_targets"] = [40]
      upsert_scar(db_path, empty_record, preserve_explicit_targets=True)

      explicit_record = _sample_scar_row("SCAR-PROJ-DATA-0003")
      explicit_record["workflow_phases"] = ["Target 20: plan"]
      explicit_record["mf_targets"] = [20]
      upsert_scar(db_path, explicit_record, preserve_explicit_targets=True)

      conn = sqlite3.connect(db_path)
      try:
        rows = {
            r[0]: (json.loads(r[1]), json.loads(r[2]))
            for r in conn.execute(
                "SELECT id, mf_targets, workflow_phases FROM scars"
            ).fetchall()
        }
      finally:
        conn.close()

      self.assertEqual(
          rows["SCAR-PROJ-DATA-0001"],
          ([30, 50], ["Target 30: tdd", "Target 50: commit"]),
      )
      self.assertEqual(
          rows["SCAR-PROJ-DATA-0002"],
          ([40], ["Target 40: review"]),
      )
      self.assertEqual(
          rows["SCAR-PROJ-DATA-0003"],
          ([20], ["Target 20: plan"]),
      )

  def test_nbo2_list_query_ranks_high_signal_columns_above_prose_via_weighted_bm25(
      self,
  ) -> None:
    """list_scars(query=...) ranks title/keyword hits above prose-only hits via weighted BM25."""
    from lib.scars.manager import UserScarDatabaseManager

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)

      mgr = UserScarDatabaseManager(
          tier="project",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      prose_only = {
          "id": "SCAR-PROJ-DATA-0001",
          "title": "Alpha prose match for generic cache refresh",
          "category": "DATA",
          "applies_when": "Refreshing cache entries during background cleanup.",
          "wound": "Stale quorumtoken quorumtoken values broke quorumtoken reads.",
          "trap": "Ignoring quorumtoken quorumtoken invalidation left stale rows.",
          "circuit_breaker": "",
          "reflex": "Clear quorumtoken quorumtoken entries after every write.",
          "socratic_probe": "Did you clear stale quorumtoken cache keys?",
          "keywords": ["cache", "refresh", "stale"],
          "languages": ["python"],
          "frameworks": [],
          "diagnostic_codes": [],
          "workflow_phases": ["Target 30: tdd"],
          "mf_targets": [30],
          "lifecycle": "active",
          "enforced_by": "",
          "active": 1,
          "license": "internal",
          "reference_source": "internal",
          "reference_url": "",
      }
      high_signal = {
          "id": "SCAR-PROJ-DATA-0002",
          "title": "Guard quorumtoken validation boundary",
          "category": "DATA",
          "applies_when": "Validating quorumtoken inputs at service boundaries.",
          "wound": "Malformed payloads bypassed boundary checks silently.",
          "trap": "Skipping strict schema validation accepted bad inputs.",
          "circuit_breaker": "",
          "reflex": "Validate payload structure before saving records.",
          "socratic_probe": "Did you validate payload keys before saving?",
          "keywords": ["quorumtoken", "validation"],
          "languages": ["python"],
          "frameworks": [],
          "diagnostic_codes": [],
          "workflow_phases": ["Target 30: tdd"],
          "mf_targets": [30],
          "lifecycle": "active",
          "enforced_by": "",
          "active": 1,
          "license": "internal",
          "reference_source": "internal",
          "reference_url": "",
      }
      mgr.save_scar_payload(prose_only)
      mgr.save_scar_payload(high_signal)

      os.chmod(mgr.target_db, 0o444)
      try:
        rows = mgr.list_scars(query="quorumtoken")
        self.assertEqual(
            [r["id"] for r in rows],
            ["SCAR-PROJ-DATA-0002", "SCAR-PROJ-DATA-0001"],
        )
      finally:
        os.chmod(mgr.target_db, 0o644)

  def test_nbo2_list_query_supports_legacy_scars_fts_column_subset(
      self,
  ) -> None:
    """_search_scars_readonly adapts BM25 weights to legacy scars_fts column subsets."""
    from lib.scars.manager import UserScarDatabaseManager

    with tempfile.TemporaryDirectory() as tmpdir:
      ws = os.path.join(tmpdir, "ws")
      home = os.path.join(tmpdir, "home")
      plugin_root = os.path.join(tmpdir, "plugin")
      os.makedirs(ws)
      os.makedirs(home)

      mgr = UserScarDatabaseManager(
          tier="project",
          workspace_dir=ws,
          home_dir=home,
          agent="gemini",
          plugin_root=plugin_root,
      )
      mgr.save_scar_payload({
          "id": "SCAR-PROJ-DATA-0001",
          "title": "Legacy FTS compatibility check",
          "category": "DATA",
          "applies_when": "Reading older scar databases.",
          "wound": "Hard-coded BM25 weights crash on legacy FTS tables.",
          "trap": "Assuming fixed column counts breaks upgrades.",
          "circuit_breaker": "",
          "reflex": "Inspect PRAGMA table_info(scars_fts) dynamically.",
          "socratic_probe": "Did you inspect live FTS columns first?",
          "keywords": ["legacyfts", "bm25"],
          "languages": ["python"],
          "frameworks": [],
          "diagnostic_codes": [],
          "workflow_phases": ["Target 30: tdd"],
          "mf_targets": [30],
          "lifecycle": "active",
          "enforced_by": "",
          "active": 1,
          "license": "internal",
          "reference_source": "internal",
          "reference_url": "",
      })
      conn = sqlite3.connect(mgr.target_db)
      try:
        conn.execute("DROP TABLE scars_fts")
        conn.execute(
            "CREATE VIRTUAL TABLE scars_fts USING fts5(id, title, wound, keywords)"
        )
        conn.execute(
            "INSERT INTO scars_fts (id, title, wound, keywords) "
            "SELECT id, title, wound, keywords FROM scars"
        )
        conn.commit()
      finally:
        conn.close()

      rows = mgr.list_scars(query="legacyfts")
      self.assertEqual([r["id"] for r in rows], ["SCAR-PROJ-DATA-0001"])


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Hermetic contract tests for GDScript (Godot) synthetic scars and polyglot guide (GH-471).

Verifies all 28 per-scar JSON source files under skills/makeflow/data/scars/gdscript/,
compiled SQLite parity in skills/makeflow/data/scars_registry.db, CC-BY-3.0 permissive
SPDX provenance, Simple English and Socratic probe rules, specific negative falsification
diagnostics, happy-path FTS5 and MCP workflow_query_scars recall, and isolated
sync-scars survival using read-only SQLite URI opens and TemporaryDirectory
copies (SCAR-TEST-0008, SCAR-TEST-0045, SCAR-TEST-0047, SCAR-TEST-0050, SCAR-SYS-0005).
"""

import json
import os
import re
import sys
import unittest
from typing import Tuple

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.builder import (
    CANONICAL_SCAR_JSON_FIELDS,
    check_scars_db_parity,
    validate_scar_json_record,
)
from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import query_scars, validate_provenance_fields
import mcp.server as mcp_server
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    ScarContractSpec,
    assert_scar_fts_discovery,
    assert_scar_negative_falsification,
    assert_scar_row_contract,
    assert_scars_survive_upstream_sync,
    fetch_scar_row_readonly,
)
from tests.test_tdd_resources import validate_markdown_simple_english

SCARS_JSON_DIR = os.path.join(_REPO_ROOT, "skills", "makeflow", "data", "scars")
GDSCRIPT_SCARS_DIR = os.path.join(SCARS_JSON_DIR, "gdscript")
GDSCRIPT_GUIDE_PATH = os.path.join(
    _REPO_ROOT, "skills", "makeflow", "references", "polyglot", "gdscript_godot.md"
)

PLAN_PROMOTED_TARGETS: Tuple[int, ...] = (15, 20, 30, 40)
EXEC_TARGETS: Tuple[int, ...] = (20, 30, 40)

GDSCRIPT_SCAR_SPECS: Tuple[ScarContractSpec, ...] = (
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-ARCH-0001",
        title="Brittle Relative NodePath Coupling vs Call Down, Signal Up",
        category="ARCH",
        category_slug="arch",
        languages=("gdscript",),
        mf_targets=PLAN_PROMOTED_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot node communication",
            "call down signal up",
            "%UniqueName scene node reference",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-ARCH-0002",
        title="Abusing Autoload Singletons for Scene-Local State",
        category="ARCH",
        category_slug="arch",
        languages=("gdscript",),
        mf_targets=PLAN_PROMOTED_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot autoload singleton",
            "change_scene_to_file state",
            "reload_current_scene state reset",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-ARCH-0003",
        title="Cyclic `preload()` Dependencies Between Scripts and Scenes",
        category="ARCH",
        category_slug="arch",
        languages=("gdscript",),
        mf_targets=PLAN_PROMOTED_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "gdscript preload scene",
            "mutual scene spawning",
            "runtime ResourceLoader.load scene",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-ASYNC-0001",
        title="Resuming `await` Coroutines After Object or Node Freeing",
        category="ASYNC",
        category_slug="async",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "gdscript await timer",
            "is_instance_valid check",
            "is_inside_tree after await",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-ASYNC-0002",
        title="Reentrant `await` Inside Frame Loops or Rapid Signal Handlers",
        category="ASYNC",
        category_slug="async",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "gdscript await process loop",
            "cooldown timer gdscript",
            "in-flight guard async signal",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-CONC-0001",
        title="Mutating the Active SceneTree Directly From Worker Threads",
        category="CONC",
        category_slug="conc",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot multithreading scene tree",
            "call_deferred main thread",
            "off-tree node construction thread",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-CONC-0002",
        title="Dropping a Started `Thread` Without Calling `wait_to_finish()`",
        category="CONC",
        category_slug="conc",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot thread start",
            "thread wait_to_finish",
            "WorkerThreadPool wait_for_task_completion",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-DATA-0001",
        title="Copy-on-Write Value Semantics of `Packed*Array` Parameters",
        category="DATA",
        category_slug="data",
        languages=("gdscript",),
        mf_targets=PLAN_PROMOTED_TARGETS,
        has_circuit_breaker=False,
        trigger_queries=(
            "packedbytearray parameter",
            "gdscript array pass by value",
            "PackedVector3Array helper function",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-DATA-0002",
        title="Shared Mutable `Array` or `Dictionary` Containers Across Instances",
        category="DATA",
        category_slug="data",
        languages=("gdscript",),
        mf_targets=PLAN_PROMOTED_TARGETS,
        has_circuit_breaker=False,
        trigger_queries=(
            "gdscript export array",
            "gdscript duplicate deep copy",
            "Dictionary.duplicate(true) clone",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-DATA-0003",
        title="Direct Assignment of Untyped `Array` to Typed `Array[T]`",
        category="DATA",
        category_slug="data",
        languages=("gdscript",),
        mf_targets=PLAN_PROMOTED_TARGETS,
        has_circuit_breaker=False,
        trigger_queries=(
            "gdscript typed array",
            "array assign method",
            "typed_array.assign(raw_array)",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-GEOM-0001",
        title="Frame-Rate-Dependent Physics in `_process(delta)` vs `_physics_process(delta)`",
        category="GEOM",
        category_slug="geom",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot process vs physics_process",
            "fixed timestep physics",
            "PhysicsDirectSpaceState2D intersect_ray",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-GEOM-0002",
        title="Multiplying `CharacterBody` Velocity by `delta` Before `move_and_slide()`",
        category="GEOM",
        category_slug="geom",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=False,
        trigger_queries=(
            "characterbody2d move_and_slide",
            "characterbody3d velocity",
            "CharacterBody2D units per second",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-GEOM-0003",
        title="Synchronous Collision State Mutation Inside Physics Callbacks",
        category="GEOM",
        category_slug="geom",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "area2d body_entered callback",
            "godot set_deferred physics",
            "CollisionShape3D disabled deferred",
            "Area3D monitoring monitorable",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-GEOM-0004",
        title="Direct Transform Mutation on Active `RigidBody2D` or `RigidBody3D`",
        category="GEOM",
        category_slug="geom",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "rigidbody2d teleport position",
            "integrate_forces physics state",
            "PhysicsDirectBodyState2D transform",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-MATH-0001",
        title="Integer Division Truncation in GDScript Ratio Calculations",
        category="MATH",
        category_slug="math",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=False,
        trigger_queries=(
            "gdscript integer division",
            "health bar percentage ratio",
            "current_hp max_hp ratio gdscript",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-NET-0001",
        title="Unvalidated `@rpc(\"any_peer\")` Authority on Multiplayer Methods",
        category="NET",
        category_slug="net",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot multiplayer rpc",
            "get_remote_sender_id validation",
            "multiplayer.is_server() check",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-PERF-0001",
        title="Main-Thread Stalls From Synchronous `load()` on Large Runtime Assets",
        category="PERF",
        category_slug="perf",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=False,
        trigger_queries=(
            "godot level transition loading",
            "resourceloader load_threaded_request",
            "ResourceLoader load_threaded_get_status",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-SEC-0001",
        title="Deserializing Untrusted Saves With `allow_objects` or `ResourceLoader.load()`",
        category="SEC",
        category_slug="sec",
        languages=("gdscript",),
        mf_targets=PLAN_PROMOTED_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot save game serialization",
            "fileaccess get_var store_var",
            "ResourceLoader.load tres save",
            "FileAccess get_var allow_objects false",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-STATE-0001",
        title="Cyclic References Between `RefCounted` Objects",
        category="STATE",
        category_slug="state",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "gdscript refcounted class",
            "weakref back reference",
            "WeakRef get_ref() gdscript",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-STATE-0002",
        title="Orphan `Object` and Detached `Node` Instances Outside the SceneTree",
        category="STATE",
        category_slug="state",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot remove_child node",
            "node queue_free lifecycle",
            "Object.free() manual disposal godot",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-STATE-0003",
        title="Accessing `@onready` Variables Before `_ready()` Completes",
        category="STATE",
        category_slug="state",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=False,
        trigger_queries=(
            "gdscript onready initialization",
            "is_node_ready guard",
            "await ready inside setter gdscript",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-STATE-0004",
        title="Shared `Resource` Mutation Across Scene Instances",
        category="STATE",
        category_slug="state",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot custom resource stats",
            "resource_local_to_scene flag",
            "StyleBoxFlat per instance theme",
            "ShaderMaterial set_shader_parameter",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-STATE-0005",
        title="Unguarded `@tool` Script Execution Inside the Godot Editor",
        category="STATE",
        category_slug="state",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot tool script",
            "engine is_editor_hint",
            "EditorPlugin live preview gdscript",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-STATE-0006",
        title="Unbound or Competing `Tween` Lifecycles on Nodes",
        category="STATE",
        category_slug="state",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=False,
        trigger_queries=(
            "godot create_tween animation",
            "tween_property hover effect",
            "tween.kill() overlapping animation",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-STORAGE-0001",
        title="Writing Runtime Save Files to Read-Only `res://` Instead of `user://`",
        category="STORAGE",
        category_slug="storage",
        languages=("gdscript",),
        mf_targets=PLAN_PROMOTED_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot fileaccess write",
            "godot res vs user path",
            "FileAccess.open user:// WRITE",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-TEST-0001",
        title="Orphan Nodes and Shared `user://` Writes in Headless Godot Tests",
        category="TEST",
        category_slug="test",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=True,
        trigger_queries=(
            "godot headless unit test",
            "gut test autofree",
            "gut add_child_autofree node",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-TYPE-0001",
        title="Untyped `Variant` Duck-Typing and Silent Null `as` Casts",
        category="TYPE",
        category_slug="type",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=False,
        trigger_queries=(
            "gdscript static typing",
            "variant downcast as",
            "if body is Player downcast",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
    ScarContractSpec(
        scar_id="SCAR-LANG-GDSCRIPT-UI-0001",
        title="Gameplay Clicks in `_input()` Bypassing GUI Controls",
        category="UI",
        category_slug="ui",
        languages=("gdscript",),
        mf_targets=EXEC_TARGETS,
        has_circuit_breaker=False,
        trigger_queries=(
            "godot mouse click input",
            "unhandled_input gameplay",
            "MOUSE_FILTER_STOP MOUSE_FILTER_IGNORE",
            "get_viewport set_input_as_handled",
        ),
        expected_license="CC-BY-3.0",
        require_reference=True,
        max_keywords=None,
    ),
)


class TestGdscriptScarsRegistryAndDiscovery(unittest.TestCase):
  """Slice 1: Per-scar JSON sources, compiled SQLite parity, FTS5/MCP recall, and sync survival (GH-471)."""

  def test_all_gdscript_json_files_exist_with_canonical_keys_and_zero_db_drift(
      self,
  ) -> None:
    """All 28 GDScript JSON files exist in canonical key order, validate cleanly, and match SQLite."""
    self.assertTrue(
        os.path.isdir(GDSCRIPT_SCARS_DIR),
        f"Missing GDScript scars directory: {GDSCRIPT_SCARS_DIR}",
    )
    actual_files = sorted(
        fname for fname in os.listdir(GDSCRIPT_SCARS_DIR) if fname.endswith(".json")
    )
    expected_files = sorted(f"{spec.scar_id}.json" for spec in GDSCRIPT_SCAR_SPECS)
    self.assertEqual(actual_files, expected_files)

    validator = ScarCandidateValidator()
    for spec in GDSCRIPT_SCAR_SPECS:
      json_path = os.path.join(GDSCRIPT_SCARS_DIR, f"{spec.scar_id}.json")
      with self.subTest(scar_id=spec.scar_id):
        with open(json_path, "r", encoding="utf-8") as handle:
          raw_text = handle.read()
        self.assertTrue(raw_text.endswith("\n"))
        record = json.loads(raw_text)
        self.assertEqual(tuple(record.keys()), CANONICAL_SCAR_JSON_FIELDS)
        self.assertEqual(record["id"], spec.scar_id)
        self.assertIsNone(record["original_id"])
        self.assertEqual(record["languages"], ["gdscript"])
        self.assertEqual(record["frameworks"], ["godot"])
        self.assertEqual(record["license"], "CC-BY-3.0")
        self.assertTrue(
            str(record.get("reference_url") or "").startswith(
                "https://docs.godotengine.org/en/stable/"
            ),
            f"{spec.scar_id} reference_url must point to official stable Godot docs",
        )
        for broken_slug in (
            "gdscript_style_guide.html",
            "gdscript_warnings.html",
            "tutorials/scripting/running_code_in_the_editor.html",
        ):
          self.assertNotIn(
              broken_slug,
              str(record.get("reference_url") or ""),
              f"{spec.scar_id} must not use 404 Godot URL slug '{broken_slug}'",
          )
        self.assertEqual(
            validate_scar_json_record(
                record,
                file_path=json_path,
                scars_dir=SCARS_JSON_DIR,
                validator=validator,
            ),
            [],
        )

    parity = check_scars_db_parity(BUNDLED_SCARS_DB, SCARS_JSON_DIR)
    self.assertTrue(parity.in_sync, parity.to_dict())

  def test_compiled_gdscript_rows_pass_contract_and_specific_falsification(
      self,
  ) -> None:
    """Every compiled GDScript row satisfies ScarContractSpec and rejects mutated prose specifically."""
    validator = ScarCandidateValidator()
    for spec in GDSCRIPT_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id):
        row = assert_scar_row_contract(
            self, BUNDLED_SCARS_DB, spec, validator=validator
        )
        self.assertEqual(row["graduation_status"], "graduated")
        self.assertIn("godot", json.loads(row["frameworks"]))
        self.assertTrue((row["applies_when"] or "").strip())
        self.assertTrue(
            str(row["reference_url"]).startswith(
                "https://docs.godotengine.org/en/stable/"
            )
        )
        # Round 1 BLOCKER-2 & NBO-3: enforce halt cue, zero bare pronouns, and condition-first order.
        probe_prose = re.sub(r"`[^`\n]+`", " ", str(row["socratic_probe"] or ""))
        if spec.has_circuit_breaker:
          self.assertRegex(
              probe_prose,
              r"(?i)\b(?:halt|stop)\b",
              f"{spec.scar_id} socratic_probe must include a halt or stop cue when circuit_breaker is non-empty",
          )
        self.assertNotRegex(
            probe_prose,
            r"(?i)\b(?:it|they)\b",
            f"{spec.scar_id} socratic_probe must name exact components without bare 'it' or 'they'",
        )
        self.assertNotRegex(
            probe_prose,
            r"(?i)\bthis\s*[?.!,]",
            f"{spec.scar_id} socratic_probe must not use bare 'this' without a noun",
        )
        self.assertNotRegex(
            probe_prose,
            r"(?i)\b(?:should|will|does|do|can|is|are)\b[^?]*\bif\b",
            f"{spec.scar_id} socratic_probe must place conditional 'if' clauses before the question clause",
        )

    # Round 1 BLOCKER-1, BLOCKER-3, and NBO-2 technical precision contracts.
    tool_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-GDSCRIPT-STATE-0005"
    )
    self.assertIsNotNone(tool_row)
    assert tool_row is not None
    self.assertEqual(
        tool_row["reference_url"],
        "https://docs.godotengine.org/en/stable/tutorials/plugins/running_code_in_the_editor.html",
    )

    test_scar_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-GDSCRIPT-TEST-0001"
    )
    self.assertIsNotNone(test_scar_row)
    assert test_scar_row is not None
    self.assertIn("Node.new()", test_scar_row["trap"])
    self.assertIn("PackedScene.instantiate()", test_scar_row["trap"])
    self.assertIn("auto_free()", test_scar_row["reflex"])
    self.assertIn("autofree()", test_scar_row["reflex"])
    self.assertIn("auto_free()", test_scar_row["socratic_probe"])

    data_scar_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-GDSCRIPT-DATA-0002"
    )
    self.assertIsNotNone(data_scar_row)
    assert data_scar_row is not None
    self.assertNotIn("DEFAULT_ITEMS", data_scar_row["trap"])

    sec_scar_row = fetch_scar_row_readonly(
        BUNDLED_SCARS_DB, "SCAR-LANG-GDSCRIPT-SEC-0001"
    )
    self.assertIsNotNone(sec_scar_row)
    assert sec_scar_row is not None
    self.assertIn("bytes_to_var_with_objects()", sec_scar_row["wound"])
    self.assertIn("bytes_to_var_with_objects()", sec_scar_row["circuit_breaker"])

    # Shared negative falsification plus specific diagnostic token checks (SCAR-TEST-0050).
    sample_id = "SCAR-LANG-GDSCRIPT-STATE-0001"
    assert_scar_negative_falsification(
        self, BUNDLED_SCARS_DB, sample_id, validator=validator
    )
    base_row = fetch_scar_row_readonly(BUNDLED_SCARS_DB, sample_id)
    self.assertIsNotNone(base_row)
    assert base_row is not None
    self.assertEqual(validator.validate(base_row), [])

    semicolon_errs = validator.validate(
        dict(base_row, wound=f"{base_row['wound']}; forbidden pause.")
    )
    self.assertTrue(
        any("semicolon" in err.lower() for err in semicolon_errs),
        f"Expected semicolon diagnostic, got: {semicolon_errs}",
    )
    emdash_errs = validator.validate(
        dict(base_row, reflex=f"{base_row['reflex']} \u2014 forbidden dash.")
    )
    self.assertTrue(
        any("em-dash" in err.lower() for err in emdash_errs),
        f"Expected em-dash diagnostic, got: {emdash_errs}",
    )
    probe_errs = validate_socratic_probe("Use WeakRef here.", sample_id)
    self.assertTrue(
        any("?" in err for err in probe_errs),
        f"Expected question-mark diagnostic, got: {probe_errs}",
    )
    kw_errs = validate_keywords([], sample_id)
    self.assertTrue(
        any("keywords" in err.lower() for err in kw_errs),
        f"Expected keywords diagnostic, got: {kw_errs}",
    )
    lic_errs = validate_provenance_fields(
        "CC-BY-NC-4.0",
        "Non-Commercial Blog",
        "https://example.org/nc",
        scar_id=sample_id,
        require_permissive_license=True,
    )
    self.assertTrue(
        any("license" in err.lower() for err in lic_errs),
        f"Expected license diagnostic, got: {lic_errs}",
    )

  def test_query_scars_and_mcp_discover_all_gdscript_scars(self) -> None:
    """query_scars and MCP workflow_query_scars recall all 28 GDScript scars via happy-path queries."""
    for spec in GDSCRIPT_SCAR_SPECS:
      with self.subTest(scar_id=spec.scar_id, check="fts_discovery"):
        assert_scar_fts_discovery(self, BUNDLED_SCARS_DB, spec, limit=15)

    for mcp_query, expected_id in (
        ("gdscript refcounted weakref back reference", "SCAR-LANG-GDSCRIPT-STATE-0001"),
        ("characterbody2d move_and_slide velocity", "SCAR-LANG-GDSCRIPT-GEOM-0002"),
        ("godot save game serialization allow_objects", "SCAR-LANG-GDSCRIPT-SEC-0001"),
        ("godot multithreading scene tree call_deferred", "SCAR-LANG-GDSCRIPT-CONC-0001"),
        ("godot autoload singleton scene state", "SCAR-LANG-GDSCRIPT-ARCH-0002"),
    ):
      with self.subTest(mcp_query=mcp_query):
        mcp_resp = mcp_server.handle_tools_call(
            1,
            "workflow_query_scars",
            {
                "dbPath": BUNDLED_SCARS_DB,
                "query": mcp_query,
                "language": "gdscript",
                "framework": "godot",
                "limit": 10,
                "refreshLoaded": True,
            },
        )
        result = mcp_resp["result"]
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn(
            expected_id,
            [scar["id"] for scar in payload["scars"]],
            f"MCP workflow_query_scars did not recall {expected_id} for '{mcp_query}'",
        )

  def test_expanded_gdscript_keywords_recall_and_precision_without_crowding(
      self,
  ) -> None:
    """Expanded happy-path GDScript keywords rank intended scars first without crowding (GH-501)."""
    expanded_cases = (
        ("CollisionShape3D disabled deferred", "SCAR-LANG-GDSCRIPT-GEOM-0003"),
        ("StyleBoxFlat per instance theme", "SCAR-LANG-GDSCRIPT-STATE-0004"),
        ("ResourceLoader.load tres save", "SCAR-LANG-GDSCRIPT-SEC-0001"),
        ("MOUSE_FILTER_STOP MOUSE_FILTER_IGNORE", "SCAR-LANG-GDSCRIPT-UI-0001"),
        ("PackedVector3Array helper function", "SCAR-LANG-GDSCRIPT-DATA-0001"),
        ("gut add_child_autofree node", "SCAR-LANG-GDSCRIPT-TEST-0001"),
        ("off-tree node construction thread", "SCAR-LANG-GDSCRIPT-CONC-0001"),
    )
    for query_text, expected_id in expanded_cases:
      with self.subTest(query=query_text, expected_id=expected_id):
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=query_text,
            language="gdscript",
            limit=10,
        )
        hit_ids = [row["id"] for row in hits]
        self.assertIn(expected_id, hit_ids)
        self.assertEqual(
            hit_ids[0],
            expected_id,
            f"Specific GDScript query '{query_text}' should rank {expected_id} first, got {hit_ids[:3]}",
        )

    # Confirm multi-faceted GDScript scars exceed the old 10-keyword cap cleanly.
    ui1 = fetch_scar_row_readonly(BUNDLED_SCARS_DB, "SCAR-LANG-GDSCRIPT-UI-0001")
    self.assertIsNotNone(ui1)
    assert ui1 is not None
    self.assertGreater(len(json.loads(ui1["keywords"])), 10)

    # Non-vacuous negative precision check: unrelated query returns zero GDScript scars.
    unrelated = query_scars(
        BUNDLED_SCARS_DB,
        query="orbital ephemeris quaternion attitude",
        language="gdscript",
        limit=10,
    )
    self.assertEqual(unrelated, [])

  def test_gdscript_scars_survive_upstream_sync(self) -> None:
    """All 28 GDScript scars survive isolated upstream sync with CC-BY-3.0 provenance intact."""
    assert_scars_survive_upstream_sync(
        self,
        BUNDLED_SCARS_DB,
        [spec.scar_id for spec in GDSCRIPT_SCAR_SPECS],
        etag='"mock-gdscript-471-etag"',
    )


class TestGdscriptPolyglotGuideContract(unittest.TestCase):
  """Slice 2: Idiomatic Design Defaults, lookup links, and Simple English in gdscript_godot.md (GH-471)."""

  def _read_guide(self) -> str:
    """Read skills/makeflow/references/polyglot/gdscript_godot.md as UTF-8 text."""
    self.assertTrue(
        os.path.isfile(GDSCRIPT_GUIDE_PATH),
        f"Missing GDScript polyglot guide: {GDSCRIPT_GUIDE_PATH}",
    )
    with open(GDSCRIPT_GUIDE_PATH, "r", encoding="utf-8") as handle:
      return handle.read()

  def test_guide_preserves_existing_sections_and_compatibility_tokens(self) -> None:
    """Existing sections and cross-agent compatibility tokens remain intact in gdscript_godot.md."""
    text = self._read_guide()
    for token in (
        "## 1. Detection Markers",
        "## 2. Standard Commands",
        "## 3. Smoke Test Template",
        "## 4. Test Isolation and Game Architecture",
        "## Idiomatic Directory and Module Structure",
        "## Code Documentation Standards and Tree Assembly",
        "scripts/",
        "scenes/",
        "test_",
        "project.godot",
        "##",
        "--doctool",
        "gdlint",
        "gdformat",
    ):
      with self.subTest(token=token):
        self.assertIn(token, text)

  def test_idiomatic_design_defaults_structure_bullet_budget_and_lookup_links(
      self,
  ) -> None:
    """Guide defines up to 80 topical Idiomatic Design Defaults bullets and official Godot links."""
    text = self._read_guide()
    self.assertIn("\n## 5. Idiomatic Design Defaults\n", text)
    self.assertIn("\n## 6. Authoritative Lookup Resources\n", text)

    defaults_section = text.split("\n## 5. Idiomatic Design Defaults\n", 1)[1].split(
        "\n## 6. Authoritative Lookup Resources\n", 1
    )[0]
    subheadings = re.findall(r"(?m)^###\s+.+$", defaults_section)
    self.assertGreaterEqual(
        len(subheadings),
        6,
        f"Expected at least 6 topical subheadings under Idiomatic Design Defaults, got {len(subheadings)}",
    )
    bullets = re.findall(r"(?m)^-\s+.+$", defaults_section)
    self.assertGreaterEqual(len(bullets), 40)
    self.assertLessEqual(
        len(bullets),
        80,
        f"Idiomatic Design Defaults exceeds 80-bullet limit ({len(bullets)} > 80)",
    )

    # Verify starting themes from GH-471 are covered.
    for theme_token in (
        "static type",
        "call down, signal up",
        "@export",
        "_physics_process(delta)",
        "Autoload",
        "WeakRef",
        "queue_free()",
        "resource_local_to_scene",
        "set_deferred",
        "auto_free()",
        "PackedScene.instantiate()",
    ):
      with self.subTest(theme_token=theme_token):
        self.assertIn(theme_token.lower(), defaults_section.lower())

    resources_section = text.split("\n## 6. Authoritative Lookup Resources\n", 1)[1].split(
        "\n## ", 1
    )[0]
    for broken_slug in (
        "gdscript_style_guide.html",
        "gdscript_warnings.html",
        "tutorials/scripting/running_code_in_the_editor.html",
        "MikeSchulze/gdUnit4",
    ):
      with self.subTest(broken_slug=broken_slug):
        self.assertNotIn(broken_slug, resources_section)
    for expected_url in (
        "https://docs.godotengine.org/en/stable/tutorials/best_practices/index.html",
        "https://docs.godotengine.org/en/stable/tutorials/best_practices/scene_organization.html",
        "https://docs.godotengine.org/en/stable/tutorials/best_practices/node_alternatives.html",
        "https://docs.godotengine.org/en/stable/tutorials/best_practices/autoloads_versus_internal_nodes.html",
        "https://docs.godotengine.org/en/stable/tutorials/scripting/gdscript/gdscript_basics.html",
        "https://docs.godotengine.org/en/stable/tutorials/scripting/gdscript/static_typing.html",
        "https://docs.godotengine.org/en/stable/tutorials/scripting/gdscript/gdscript_styleguide.html",
        "https://docs.godotengine.org/en/stable/tutorials/scripting/gdscript/warning_system.html",
        "https://docs.godotengine.org/en/stable/tutorials/plugins/running_code_in_the_editor.html",
        "https://docs.godotengine.org/en/stable/tutorials/performance/thread_safe_apis.html",
        "https://docs.godotengine.org/en/stable/tutorials/io/saving_games.html",
        "https://docs.godotengine.org/en/stable/tutorials/io/data_paths.html",
        "https://github.com/bitwes/Gut",
        "https://github.com/godot-gdunit-labs/gdUnit4",
        "https://github.com/Scony/godot-gdscript-toolkit",
    ):
      with self.subTest(url=expected_url):
        self.assertIn(expected_url, resources_section)

  def test_guide_passes_simple_english_validation(self) -> None:
    """New Idiomatic Design Defaults and Lookup Resources sections comply with Simple English rules."""
    text = self._read_guide()
    self.assertIn("\n## 5. Idiomatic Design Defaults\n", text)
    new_sections = text.split("\n## 5. Idiomatic Design Defaults\n", 1)[1].split(
        "\n## Idiomatic Directory and Module Structure\n", 1
    )[0]
    errors = validate_markdown_simple_english(
        new_sections, doc_id="gdscript_godot.md"
    )
    self.assertEqual(
        errors,
        [],
        "Simple English violations in gdscript_godot.md Sections 5-6:\n"
        + "\n".join(errors),
    )


if __name__ == "__main__":
  unittest.main()

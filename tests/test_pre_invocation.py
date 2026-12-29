#!/usr/bin/env python3
"""Hermetic unit tests for PreInvocation compaction detection and reload hook (GH-392)."""

import ast
import importlib.util
import io
import json
import os
import pty
import select
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.active_state import (
    COMPACTION_CURSOR_FILENAME,
    INTERNAL_STATE_JSON_FILES,
    ActiveStateStore,
    ActiveTargetState,
    list_state_card_files,
)
from lib.approval_state import ApprovalStateStore
from lib.base_script import BaseScript
from lib.gates.intake_gates import (
    IntakeGateRequest,
    cleanup_tdd_receipt,
    run_intake_gate,
)
from lib.gates.state_machine import _finalize_completed_ticket
from lib.hook_io import (
    extract_hook_workspace_context,
    format_system_message_payload,
    read_hook_payload,
)
from lib.pre_invocation import (
    PHASE_MANUAL_BY_TARGET,
    CompactionCursorStore,
    PreInvocationScript,
    build_compaction_reload_message,
    find_latest_compaction_step,
    main,
    resolve_phase_manual,
)
from lib.session_start import (
    extract_hook_workspace_context as ss_extract_hook_workspace_context,
    format_system_message_payload as ss_format_system_message_payload,
    read_hook_payload as ss_read_hook_payload,
)


def _write_jsonl(path: str, records) -> None:
  """Writes JSONL lines (dicts or raw strings) into ``path``."""
  with open(path, "w", encoding="utf-8") as fh:
    for item in records:
      if isinstance(item, str):
        fh.write(item + "\n")
      else:
        fh.write(json.dumps(item) + "\n")


class TestPreInvocationPrimitives(unittest.TestCase):
  """Tests compaction scanning, cursor persistence, manual routing, and shared helpers (GH-392)."""

  def test_compaction_cursor_excluded_from_state_cards(self):
    """Verifies compaction_cursor.json is registered as internal state and excluded from card counts."""
    self.assertEqual(COMPACTION_CURSOR_FILENAME, "compaction_cursor.json")
    self.assertIn(COMPACTION_CURSOR_FILENAME, INTERNAL_STATE_JSON_FILES)
    with tempfile.TemporaryDirectory() as state_dir:
      with open(
          os.path.join(state_dir, COMPACTION_CURSOR_FILENAME),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump({"conversations": {}}, fh)
      with open(
          os.path.join(state_dir, "20_plan.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("# Plan\n")
      self.assertEqual(list_state_card_files(state_dir), ["20_plan.md"])

  def test_shared_hook_helpers_in_session_start(self):
    """Verifies shared payload parsing and systemMessage formatting helpers."""
    self.assertEqual(read_hook_payload(io.StringIO("")), {})
    self.assertEqual(read_hook_payload(io.StringIO("[]")), {})
    self.assertEqual(
        read_hook_payload(io.StringIO('{"workspacePaths": ["/tmp/ws"]}')),
        {"workspacePaths": ["/tmp/ws"]},
    )

    ws_paths, artifact_dir = extract_hook_workspace_context({
        "workspacePaths": ["/a", "", 123, "/b"],
        "artifactDirectoryPath": "/art",
    })
    self.assertEqual(ws_paths, ["/a", "/b"])
    self.assertEqual(artifact_dir, "/art")

    ws_empty, art_empty = extract_hook_workspace_context({
        "workspacePaths": "not-a-list",
        "artifactDirectoryPath": 42,
    })
    self.assertEqual(ws_empty, [])
    self.assertEqual(art_empty, "")

    self.assertEqual(
        format_system_message_payload("Reload state now."),
        {
            "injectSteps": [
                {"systemMessage": {"systemMessage": "Reload state now."}}
            ]
        },
    )
    # Re-exports on lib.session_start point to leaf lib.hook_io helpers (NBO-1).
    self.assertIs(ss_read_hook_payload, read_hook_payload)
    self.assertIs(ss_extract_hook_workspace_context, extract_hook_workspace_context)
    self.assertIs(ss_format_system_message_payload, format_system_message_payload)

    # read_hook_payload raises json.JSONDecodeError on malformed JSON (NBO-2).
    with self.assertRaises(json.JSONDecodeError):
      read_hook_payload(io.StringIO("{not-json"))

  def test_hook_io_is_stdlib_leaf_and_pre_invocation_avoids_session_start_import(
      self,
  ):
    """Verifies lib/hook_io.py has zero Makeflow imports and lib/pre_invocation.py uses it (NBO-1)."""
    hook_io_path = os.path.join(_REPO_ROOT, "lib", "hook_io.py")
    with open(hook_io_path, "r", encoding="utf-8") as fh:
      hook_io_src = fh.read()
    self.assertFalse(hook_io_src.startswith("#!"))
    hook_tree = ast.parse(hook_io_src, filename=hook_io_path)
    for node in ast.walk(hook_tree):
      if isinstance(node, ast.ImportFrom) and node.module:
        self.assertFalse(
            node.module.startswith("lib."),
            f"lib/hook_io.py must remain stdlib-only, found import from {node.module}",
        )
      elif isinstance(node, ast.Import):
        for alias in node.names:
          self.assertFalse(
              alias.name.startswith("lib."),
              f"lib/hook_io.py must remain stdlib-only, found import {alias.name}",
          )

    pre_inv_path = os.path.join(_REPO_ROOT, "lib", "pre_invocation.py")
    with open(pre_inv_path, "r", encoding="utf-8") as fh:
      pre_inv_tree = ast.parse(fh.read(), filename=pre_inv_path)
    imported_modules = {
        node.module
        for node in ast.walk(pre_inv_tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    self.assertIn("lib.hook_io", imported_modules)
    self.assertNotIn("lib.session_start", imported_modules)

  def test_find_latest_compaction_step_no_checkpoints_returns_none(self):
    """Returns None when transcript contains only ordinary non-checkpoint steps."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      transcript = os.path.join(tmp_dir, "transcript.jsonl")
      _write_jsonl(
          transcript,
          [
              {
                  "step_index": 0,
                  "type": "USER_INPUT",
                  "content": "Mention CHECKPOINT in prose",
              },
              {
                  "step_index": 1,
                  "type": "PLANNER_RESPONSE",
                  "content": "Discussing CHECKPOINT type",
              },
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "Tool result with CHECKPOINT text",
              },
          ],
      )
      self.assertIsNone(find_latest_compaction_step(transcript))

  def test_find_latest_compaction_step_detects_done_and_highest_step(self):
    """Returns the highest step_index among completed CHECKPOINT records."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      transcript = os.path.join(tmp_dir, "transcript.jsonl")
      _write_jsonl(
          transcript,
          [
              {"step_index": 10, "type": "USER_INPUT", "content": "hi"},
              {
                  "step_index": 54,
                  "source": "SYSTEM",
                  "type": "CHECKPOINT",
                  "status": "DONE",
                  "content": "# Resuming from a compaction",
              },
              {
                  "step_index": 80,
                  "source": "SYSTEM",
                  "type": "CHECKPOINT",
                  "status": "RUNNING",
                  "content": "in progress",
              },
              {
                  "step_index": 90,
                  "source": "SYSTEM",
                  "type": "CHECKPOINT",
                  "status": "ERROR",
                  "content": "failed",
              },
              {
                  "step_index": 120,
                  "source": "SYSTEM",
                  "type": "CHECKPOINT",
                  "status": "DONE",
                  "content": "# Resuming from a compaction",
              },
          ],
      )
      self.assertEqual(find_latest_compaction_step(transcript), 120)

  def test_find_latest_compaction_step_handles_missing_status_step_index_and_malformed_lines(
      self,
  ):
    """Supports omitted status/step_index fallback and skips malformed JSONL lines."""
    with tempfile.TemporaryDirectory() as tmp_dir:
      transcript = os.path.join(tmp_dir, "transcript.jsonl")
      _write_jsonl(
          transcript,
          [
              "{not valid json CHECKPOINT",
              {"type": "USER_INPUT", "content": "turn 1"},
              {"type": "CHECKPOINT", "content": "minimal fixture"},
          ],
      )
      self.assertEqual(find_latest_compaction_step(transcript), 2)
      self.assertIsNone(
          find_latest_compaction_step(os.path.join(tmp_dir, "missing.jsonl"))
      )
      self.assertIsNone(find_latest_compaction_step(""))

  def test_compaction_cursor_store_atomic_persistence_and_isolation(self):
    """Persists per-conversation cursors independently and fails open on corrupt JSON."""
    with tempfile.TemporaryDirectory() as state_dir:
      store = CompactionCursorStore(state_dir)
      self.assertEqual(
          store.path, os.path.join(state_dir, "compaction_cursor.json")
      )
      self.assertIsNone(store.get_cursor("conv-a"))
      self.assertFalse(os.path.exists(store.path))

      store.record_cursor("conv-a", 54, transcript_path="/tmp/a.jsonl")
      store.record_cursor("conv-b", 20, transcript_path="/tmp/b.jsonl")

      self.assertEqual(store.get_cursor("conv-a"), 54)
      self.assertEqual(store.get_cursor("conv-b"), 20)

      store.record_cursor("conv-a", 120, transcript_path="/tmp/a.jsonl")
      self.assertEqual(store.get_cursor("conv-a"), 120)
      self.assertEqual(store.get_cursor("conv-b"), 20)

      with open(store.path, "w", encoding="utf-8") as fh:
        fh.write("{corrupt")
      self.assertIsNone(store.get_cursor("conv-a"))

  def test_compaction_cursor_store_validation_and_malformed_entry_guards(self):
    """Falsifies record_cursor ValueError guards and get_cursor malformed-type paths (BLOCKER-2)."""
    with tempfile.TemporaryDirectory() as state_dir:
      store = CompactionCursorStore(state_dir)
      for bad_key in ("", None, 123):
        with self.assertRaises(ValueError):
          store.record_cursor(bad_key, 10)  # type: ignore[arg-type]
      for bad_step in (True, False, "10", 1.5, None):
        with self.assertRaises(ValueError):
          store.record_cursor("conv-1", bad_step)  # type: ignore[arg-type]

      # get_cursor fails open on invalid lookup keys and malformed JSON schemas.
      self.assertIsNone(store.get_cursor(""))
      self.assertIsNone(store.get_cursor(None))  # type: ignore[arg-type]
      for bad_payload in (
          "[]",
          json.dumps({"conversations": ["not-a-dict"]}),
          json.dumps({"conversations": {"conv-1": "not-a-dict"}}),
          json.dumps({"conversations": {"conv-1": {"lastCompactionStep": True}}}),
          json.dumps({"conversations": {"conv-1": {"lastCompactionStep": "54"}}}),
      ):
        with open(store.path, "w", encoding="utf-8") as fh:
          fh.write(bad_payload)
        self.assertIsNone(store.get_cursor("conv-1"))

  def test_resolve_phase_manual_covers_all_canonical_targets(self):
    """Maps every canonical Makeflow target T00..T90 to an existing reference manual."""
    expected = {
        "T00": "skills/makeflow/references/01_intake_and_branching.md",
        "T10": "skills/makeflow/references/02_archaeology_and_planning.md",
        "T15": "skills/makeflow/references/02_archaeology_and_planning.md",
        "T20": "skills/makeflow/references/02_archaeology_and_planning.md",
        "T30": "skills/makeflow/references/03_tdd_and_code_quality.md",
        "T40": "skills/makeflow/references/04_six_pillars_adversarial_review.md",
        "T42": "skills/makeflow/references/04_six_pillars_adversarial_review.md",
        "T45": "skills/makeflow/references/04_six_pillars_adversarial_review.md",
        "T50": "skills/makeflow/references/05_pre_commit_hygiene.md",
        "T60": "skills/makeflow/references/06_clean_commit_and_pr.md",
        "T70": "skills/makeflow/references/07_ci_and_bot_triage.md",
        "T75": "skills/makeflow/references/07_ci_and_bot_triage.md",
        "T80": "skills/makeflow/references/07_ci_and_bot_triage.md",
        "T90": "skills/makeflow/references/12_request_history_ledger.md",
    }
    self.assertEqual(set(PHASE_MANUAL_BY_TARGET.keys()), set(expected.keys()))
    for target, rel_manual in expected.items():
      resolved = resolve_phase_manual(target)
      self.assertEqual(resolved, rel_manual)
      self.assertTrue(
          os.path.isfile(os.path.join(_REPO_ROOT, resolved)),
          f"Missing manual for {target}: {resolved}",
      )

    self.assertEqual(
        resolve_phase_manual(" t40 "),
        "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    )
    self.assertEqual(resolve_phase_manual(""), "skills/makeflow/SKILL.md")
    self.assertEqual(resolve_phase_manual("T99"), "skills/makeflow/SKILL.md")


class _ExplodingStdin:
  """Sentinel stream that fails if read during --help."""

  def read(self, *_args, **_kwargs):
    raise AssertionError("stdin.read() must not be called for --help")


class TestPreInvocationScript(unittest.TestCase):
  """Hermetic in-memory tests for PreInvocationScript lifecycle and fail-open behavior (GH-392)."""

  def _execute_isolated(self, payload_text: str, args=None):
    """Runs PreInvocationScript in memory with poisoned OS stdio streams."""
    in_stream = io.StringIO(payload_text)
    out_stream = io.StringIO()
    err_stream = io.StringIO()
    orig_stdin, orig_stdout, orig_stderr = sys.stdin, sys.stdout, sys.stderr
    try:
      sys.stdin = None
      sys.stdout = None
      sys.stderr = None
      code = PreInvocationScript().execute(
          args=[] if args is None else args,
          stdout=out_stream,
          stderr=err_stream,
          stdin=in_stream,
      )
    finally:
      sys.stdin, sys.stdout, sys.stderr = orig_stdin, orig_stdout, orig_stderr
    return code, out_stream.getvalue(), err_stream.getvalue()

  def _seed_active_workspace(
      self,
      ws_dir: str,
      target: str = "T40",
      target_name: str = "adversarial-review",
      ticket_id: str = "GH-392",
      branch: str = "feat/392-preinvocation-compaction-hook",
      status: str = "ACTIVE",
      complete: bool = False,
      plan_approved: bool = True,
      review_round: int = 0,
  ) -> str:
    """Seeds active_target.json and optional approvals.json under ws_dir."""
    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    ActiveStateStore(state_dir).save(
        ActiveTargetState(
            target=target,
            target_name=target_name,
            status=status,
            complete=complete,
            ticket_id=ticket_id,
            branch=branch,
        )
    )
    if plan_approved:
      ApprovalStateStore(state_dir).record_plan_approval(
          plan_sha256="a" * 64,
          authorized_governance_files=["hooks.json"],
      )
    if review_round > 0:
      ApprovalStateStore(state_dir).record_review_approval(
          review_round=review_round,
          locked_tree_sha="b" * 40,
      )
    return state_dir

  def test_subclasses_base_script_and_has_no_shebang(self):
    """Verifies BaseScript inheritance and zero shebang in lib/pre_invocation.py (SCAR-ARCH-0005)."""
    self.assertTrue(issubclass(PreInvocationScript, BaseScript))
    lib_path = os.path.join(_REPO_ROOT, "lib", "pre_invocation.py")
    with open(lib_path, "r", encoding="utf-8") as fh:
      first_line = fh.readline()
    self.assertFalse(first_line.startswith("#!"))

  def test_help_flag_exits_zero_without_reading_stdin(self):
    """Verifies --help prints usage and exits 0 without consuming stdin."""
    out_stream = io.StringIO()
    err_stream = io.StringIO()
    code = PreInvocationScript().execute(
        args=["--help"],
        stdout=out_stream,
        stderr=err_stream,
        stdin=_ExplodingStdin(),
    )
    self.assertEqual(code, 0)
    self.assertIn("pre_invocation.py", out_stream.getvalue())
    self.assertEqual(err_stream.getvalue(), "")

  def test_normal_turn_without_checkpoint_returns_empty_without_writing_cursor(
      self,
  ):
    """Normal turn with no CHECKPOINT emits {} and writes zero cursor files."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_active_workspace(ws_dir, target="T30")
      transcript = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          transcript,
          [
              {"step_index": 0, "type": "USER_INPUT", "content": "start"},
              {"step_index": 1, "type": "PLANNER_RESPONSE", "content": "ok"},
          ],
      )
      payload = json.dumps({
          "conversationId": "conv-1",
          "workspacePaths": [ws_dir],
          "transcriptPath": transcript,
      })
      code, out, err = self._execute_isolated(payload)
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      self.assertEqual(json.loads(out), {})
      self.assertFalse(
          os.path.exists(os.path.join(state_dir, COMPACTION_CURSOR_FILENAME))
      )

  def test_compaction_lifecycle_inject_once_then_noop_then_reinject_on_second(
      self,
  ):
    """Injects reload systemMessage on new CHECKPOINT, returns {} next turn, re-injects on second."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_active_workspace(
          ws_dir,
          target="T40",
          target_name="adversarial-review",
          plan_approved=True,
      )
      transcript = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          transcript,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "work"},
              {
                  "step_index": 54,
                  "source": "SYSTEM",
                  "type": "CHECKPOINT",
                  "status": "DONE",
                  "content": "# Resuming from a compaction",
              },
          ],
      )
      payload = json.dumps({
          "conversationId": "conv-1",
          "workspacePaths": [ws_dir],
          "transcriptPath": transcript,
      })

      # 1. First compaction triggers injection and persists cursor 54.
      code1, out1, err1 = self._execute_isolated(payload)
      self.assertEqual(code1, 0)
      self.assertEqual(err1, "")
      data1 = json.loads(out1)
      self.assertIn("injectSteps", data1)
      self.assertEqual(len(data1["injectSteps"]), 1)
      msg1 = data1["injectSteps"][0]["systemMessage"]["systemMessage"]
      for token in (
          "T40",
          "GH-392",
          "feat/392-preinvocation-compaction-hook",
          "plan=approved",
          "review=pending",
          "SCAR-PROC-0102",
          "SCAR-PROC-0161",
          "skills/makeflow/references/04_six_pillars_adversarial_review.md",
          "workflow_get_state",
      ):
        self.assertIn(token, msg1)
      self.assertNotIn(";", msg1)
      self.assertNotIn("Approved", msg1)
      self.assertEqual(CompactionCursorStore(state_dir).get_cursor("conv-1"), 54)

      # 2. Immediate next turn without newer compaction returns {}.
      code2, out2, _ = self._execute_isolated(payload)
      self.assertEqual(code2, 0)
      self.assertEqual(json.loads(out2), {})

      # 3. Advance target to T45 with review approval and append a second CHECKPOINT.
      self._seed_active_workspace(
          ws_dir,
          target="T45",
          target_name="approved-review",
          plan_approved=True,
          review_round=1,
      )
      with open(transcript, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 120,
                "source": "SYSTEM",
                "type": "CHECKPOINT",
                "status": "DONE",
                "content": "# Resuming from a compaction",
            })
            + "\n"
        )
      code3, out3, _ = self._execute_isolated(payload)
      self.assertEqual(code3, 0)
      data3 = json.loads(out3)
      msg3 = data3["injectSteps"][0]["systemMessage"]["systemMessage"]
      for token in (
          "T45",
          "plan=approved",
          "review=approved (round 1)",
          "step 120",
      ):
        self.assertIn(token, msg3)
      self.assertNotIn(";", msg3)
      self.assertNotIn("Approved", msg3)
      self.assertEqual(
          CompactionCursorStore(state_dir).get_cursor("conv-1"), 120
      )

  def test_falsy_step_index_zero_compaction_injected_once_then_suppressed(self):
    """Falsifies truthiness bugs when CHECKPOINT occurs at step_index 0 (BLOCKER-2)."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_active_workspace(ws_dir, target="T30")
      transcript = os.path.join(ws_dir, "zero.jsonl")
      _write_jsonl(
          transcript,
          [{"step_index": 0, "type": "CHECKPOINT", "status": "DONE"}],
      )
      self.assertEqual(find_latest_compaction_step(transcript), 0)

      payload = json.dumps({
          "conversationId": "conv-zero",
          "workspacePaths": [ws_dir],
          "transcriptPath": transcript,
      })
      code1, out1, _ = self._execute_isolated(payload)
      self.assertEqual(code1, 0)
      self.assertIn("injectSteps", json.loads(out1))
      self.assertEqual(
          CompactionCursorStore(state_dir).get_cursor("conv-zero"), 0
      )

      # Second invocation must recognize stored cursor 0 and return {}.
      code2, out2, _ = self._execute_isolated(payload)
      self.assertEqual(code2, 0)
      self.assertEqual(json.loads(out2), {})

  def test_cursor_write_oserror_still_emits_reload_message_fail_open(self):
    """Verifies cursor persistence OSError does not suppress reload or fail hook (BLOCKER-2)."""
    with tempfile.TemporaryDirectory() as ws_dir:
      self._seed_active_workspace(ws_dir, target="T30")
      transcript = os.path.join(ws_dir, "ro.jsonl")
      _write_jsonl(
          transcript,
          [{"step_index": 15, "type": "CHECKPOINT", "status": "DONE"}],
      )
      payload = json.dumps({
          "conversationId": "conv-ro",
          "workspacePaths": [ws_dir],
          "transcriptPath": transcript,
      })
      with mock.patch.object(
          CompactionCursorStore,
          "record_cursor",
          side_effect=OSError("read-only filesystem"),
      ):
        code, out, err = self._execute_isolated(payload)
      self.assertEqual(code, 0)
      self.assertEqual(err, "")
      data = json.loads(out)
      self.assertIn("injectSteps", data)
      self.assertIn(
          "T30", data["injectSteps"][0]["systemMessage"]["systemMessage"]
      )

  def test_independent_conversations_and_transcript_path_fallback_key(self):
    """Separate conversations sharing one workspace track independent cursors."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._seed_active_workspace(ws_dir, target="T30")
      tr_a = os.path.join(ws_dir, "a.jsonl")
      tr_b = os.path.join(ws_dir, "b.jsonl")
      _write_jsonl(
          tr_a, [{"step_index": 54, "type": "CHECKPOINT", "status": "DONE"}]
      )
      _write_jsonl(
          tr_b, [{"step_index": 20, "type": "CHECKPOINT", "status": "DONE"}]
      )

      code_a, out_a, _ = self._execute_isolated(
          json.dumps({
              "conversationId": "conv-a",
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_a,
          })
      )
      self.assertEqual(code_a, 0)
      self.assertIn("injectSteps", json.loads(out_a))

      # Empty conversationId falls back to normalized transcript path.
      code_b, out_b, _ = self._execute_isolated(
          json.dumps({
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_b,
          })
      )
      self.assertEqual(code_b, 0)
      self.assertIn("injectSteps", json.loads(out_b))

      store = CompactionCursorStore(state_dir)
      self.assertEqual(store.get_cursor("conv-a"), 54)
      self.assertEqual(store.get_cursor(os.path.abspath(tr_b)), 20)

  def test_fail_open_on_malformed_inactive_complete_running_and_exception(self):
    """Fails open with exit 0 and {} across all invalid, inactive, and error cases."""
    with tempfile.TemporaryDirectory() as ws_dir:
      # Inactive workspace (no .workflow/state)
      tr = os.path.join(ws_dir, "t.jsonl")
      _write_jsonl(
          tr, [{"step_index": 10, "type": "CHECKPOINT", "status": "DONE"}]
      )
      for raw in (
          "",
          "{bad-json",
          "[]",
          json.dumps({"workspacePaths": [ws_dir], "transcriptPath": tr}),
          json.dumps(
              {"workspacePaths": [ws_dir], "transcriptPath": "/no/such/file"}
          ),
      ):
        code, out, err = self._execute_isolated(raw)
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(json.loads(out), {})

      # Completed ticket fails open with {}
      self._seed_active_workspace(
          ws_dir,
          target="T90",
          target_name="finish",
          status="COMPLETE",
          complete=True,
      )
      code_done, out_done, _ = self._execute_isolated(
          json.dumps({
              "conversationId": "conv-done",
              "workspacePaths": [ws_dir],
              "transcriptPath": tr,
          })
      )
      self.assertEqual(code_done, 0)
      self.assertEqual(json.loads(out_done), {})

      # Running checkpoint fails open with {}
      self._seed_active_workspace(ws_dir, target="T30")
      tr_run = os.path.join(ws_dir, "run.jsonl")
      _write_jsonl(
          tr_run,
          [{"step_index": 12, "type": "CHECKPOINT", "status": "RUNNING"}],
      )
      code_run, out_run, _ = self._execute_isolated(
          json.dumps({
              "conversationId": "conv-run",
              "workspacePaths": [ws_dir],
              "transcriptPath": tr_run,
          })
      )
      self.assertEqual(code_run, 0)
      self.assertEqual(json.loads(out_run), {})

      # Unexpected internal exception fails open with {}
      with mock.patch(
          "lib.pre_invocation.find_latest_compaction_step",
          side_effect=RuntimeError("boom"),
      ):
        code_err, out_err, _ = self._execute_isolated(
            json.dumps({
                "conversationId": "conv-err",
                "workspacePaths": [ws_dir],
                "transcriptPath": tr,
            })
        )
        self.assertEqual(code_err, 0)
        self.assertEqual(json.loads(out_err), {})

  def test_build_compaction_reload_message_fallback_without_active_target(self):
    """Handles missing active_target.json gracefully with SKILL.md fallback."""
    msg = build_compaction_reload_message(
        state_dir="/tmp/ws/.workflow/state",
        active_state=None,
        approval_state=None,
        compaction_step=7,
    )
    self.assertIn("target=UNKNOWN", msg)
    self.assertIn("skills/makeflow/SKILL.md", msg)
    self.assertIn("SCAR-PROC-0102", msg)
    self.assertIn("SCAR-PROC-0161", msg)
    self.assertIn("workflow_get_state", msg)

  def test_main_defaults_args_ignoring_sys_argv(self):
    """Verifies main() defaults args to [] so test-runner argv flags do not fail."""
    out_stream = io.StringIO()
    err_stream = io.StringIO()
    with mock.patch.object(sys, "argv", ["pytest", "-k", "unrelated"]):
      code = main(
          stdout=out_stream,
          stderr=err_stream,
          stdin=io.StringIO("{}"),
      )
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out_stream.getvalue()), {})


class TestPreInvocationWrapperHooksAndCleanup(unittest.TestCase):
  """Tests thin CLI wrapper, hooks.json wiring, and lifecycle cursor cleanup (GH-392)."""

  def test_scripts_wrapper_is_thin_and_delegates_to_base_script(self):
    """Verifies scripts/pre_invocation.py is a thin BaseScript wrapper (SCAR-ARCH-0005)."""
    wrapper_path = os.path.join(_REPO_ROOT, "scripts", "pre_invocation.py")
    self.assertTrue(os.path.isfile(wrapper_path))
    with open(wrapper_path, "r", encoding="utf-8") as fh:
      source = fh.read()
    self.assertTrue(source.startswith("#!/usr/bin/env python3\n"))

    tree = ast.parse(source, filename=wrapper_path)
    top_defs = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    self.assertEqual(top_defs, [])

    spec = importlib.util.spec_from_file_location(
        "pre_invocation_wrapper_test", wrapper_path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    self.assertIs(module.PreInvocationScript, PreInvocationScript)
    self.assertIs(module.main, main)
    self.assertEqual(
        set(module.__all__),
        {"PreInvocationScript", "main"},
    )

  def test_hooks_json_registers_pre_invocation_command_handler(self):
    """Verifies hooks.json declares flat PreInvocation handler with explicit python3."""
    hooks_path = os.path.join(_REPO_ROOT, "hooks.json")
    with open(hooks_path, "r", encoding="utf-8") as fh:
      hooks_data = json.load(fh)
    guard = hooks_data.get("makeflow-guard", {})
    self.assertIn("PreInvocation", guard)
    handlers = guard["PreInvocation"]
    self.assertIsInstance(handlers, list)
    self.assertTrue(handlers)
    first = handlers[0]
    self.assertEqual(first.get("type"), "command")
    self.assertEqual(
        first.get("command"), "python3 ./scripts/pre_invocation.py"
    )

  def test_finish_and_intake_cleanup_unlink_compaction_cursor(self):
    """Verifies Target 90 finish and intake cleanup remove compaction_cursor.json."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      cursor_store = CompactionCursorStore(state_dir)
      cursor_store.record_cursor("conv-1", 54, transcript_path="/tmp/t.jsonl")
      self.assertTrue(os.path.isfile(cursor_store.path))

      cleanup_tdd_receipt(ws_dir, "GH-392")
      self.assertFalse(os.path.exists(cursor_store.path))

      cursor_store.record_cursor("conv-2", 99, transcript_path="/tmp/t2.jsonl")
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="codified-scars-consolidated",
              status="ACTIVE",
              ticket_id="GH-392",
              branch="feat/392-preinvocation-compaction-hook",
          )
      )
      self.assertTrue(os.path.isfile(cursor_store.path))
      _finalize_completed_ticket(state_dir, ws_dir, "T90")
      self.assertFalse(os.path.exists(cursor_store.path))

  def test_run_intake_gate_unlinks_stale_compaction_cursor(self):
    """Verifies run_intake_gate removes stale compaction_cursor.json on intake (BLOCKER-2)."""
    with (
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as lock_dir,
    ):
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      cursor_store = CompactionCursorStore(state_dir)
      cursor_store.record_cursor("conv-old", 33, transcript_path="/tmp/old.jsonl")
      self.assertTrue(os.path.isfile(cursor_store.path))

      def fake_git(*args):
        if args[:2] == ("status", "--porcelain"):
          return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if args[:2] == ("check-ignore", "-q"):
          return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if args[:2] == ("rev-parse", "--abbrev-ref"):
          return subprocess.CompletedProcess(args, 0, stdout="main\n", stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

      fake_mutex = mock.MagicMock()
      fake_mutex.acquire.return_value = {"acquired": True, "reentrant": False}
      fake_mutex.check_remote.return_value = {"conflict": False}
      fake_mutex.check_dependencies.return_value = {"blocked": False}
      fake_mutex.last_remote_issue = None

      with mock.patch(
          "lib.workspace_mutex.WorkspaceMutex", return_value=fake_mutex
      ):
        failure = run_intake_gate(
            IntakeGateRequest(
                repo_root=ws_dir,
                ticket="LOCAL-99",
                lock_dir=lock_dir,
            ),
            git_runner=fake_git,
        )
      self.assertIsNone(failure)
      self.assertFalse(os.path.exists(cursor_store.path))


class TestPreInvocationTerminalTitleRestore(unittest.TestCase):
  """Hermetic tests for PreInvocation active-ticket terminal title restoration (GH-565)."""

  def _execute_isolated(self, payload_text: str):
    """Runs PreInvocationScript in memory with poisoned OS stdio streams."""
    in_stream = io.StringIO(payload_text)
    out_stream = io.StringIO()
    err_stream = io.StringIO()
    orig_stdin, orig_stdout, orig_stderr = sys.stdin, sys.stdout, sys.stderr
    try:
      sys.stdin = None
      sys.stdout = None
      sys.stderr = None
      code = PreInvocationScript().execute(
          args=[], stdout=out_stream, stderr=err_stream, stdin=in_stream
      )
    finally:
      sys.stdin, sys.stdout, sys.stderr = orig_stdin, orig_stdout, orig_stderr
    return code, out_stream.getvalue(), err_stream.getvalue()

  def _seed_active_workspace(
      self,
      ws_dir: str,
      *,
      status: str = "ACTIVE",
      complete: bool = False,
      ticket_id: str = "GH-565",
      title: str = "[BUG] restore title after ask_question",
  ) -> str:
    """Seeds active_target.json and 10_ticket.json under ws_dir."""
    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    ActiveStateStore(state_dir).save(
        ActiveTargetState(
            target="T90" if complete else "T15",
            target_name="finish" if complete else "archaeology-verified",
            status=status,
            complete=complete,
            ticket_id=ticket_id,
            branch="fix/565-terminal-title-ask-question",
        )
    )
    with open(
        os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
    ) as fh:
      json.dump({"ticket_id": ticket_id, "title": title}, fh)
    return state_dir

  def _open_pty_pair(self):
    master_fd, slave_fd = pty.openpty()
    slave_path = os.ttyname(slave_fd)

    def _close_fds():
      for fd in (master_fd, slave_fd):
        try:
          os.close(fd)
        except OSError:
          pass

    self.addCleanup(_close_fds)
    return master_fd, slave_fd, slave_path

  def _read_pty_nonblocking(self, master_fd: int) -> str:
    ready, _, _ = select.select([master_fd], [], [], 0.05)
    if not ready:
      return ""
    chunks = []
    while True:
      ready, _, _ = select.select([master_fd], [], [], 0.01)
      if not ready:
        break
      try:
        data = os.read(master_fd, 4096)
      except OSError:
        break
      if not data:
        break
      chunks.append(data)
    return b"".join(chunks).decode("utf-8", errors="replace")

  def test_active_ticket_mid_turn_no_checkpoint_restores_title_and_emits_empty_json(
      self,
  ):
    """GH-565: PreInvocation restores the title via direct TTY on active turns with no CHECKPOINT."""
    with tempfile.TemporaryDirectory() as ws_dir:
      self._seed_active_workspace(ws_dir)
      transcript = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          transcript,
          [{"step_index": 0, "type": "USER_INPUT", "content": "work"}],
      )
      payload = json.dumps({
          "invocationNum": 5,
          "conversationId": "conv-565",
          "workspacePaths": [ws_dir],
          "transcriptPath": transcript,
      })
      with (
          mock.patch(
              "lib.terminal_title.is_temporary_directory_name",
              return_value=False,
          ),
          mock.patch(
              "lib.terminal_title.set_terminal_title",
              return_value=(True, "ws/: GH-565"),
          ) as set_title,
      ):
        code, out, err = self._execute_isolated(payload)
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    self.assertEqual(err, "")
    set_title.assert_called_once_with(
        repo_root=os.path.abspath(ws_dir),
        env=None,
        direct_tty_only=True,
    )

  def test_empty_transcript_and_cwd_fallback_still_restore_active_ticket_title(
      self,
  ):
    """GH-565: PreInvocation restores title via cwd fallback even when transcriptPath is empty."""
    with tempfile.TemporaryDirectory() as ws_dir:
      self._seed_active_workspace(ws_dir)
      payload = json.dumps({
          "invocationNum": 1,
          "conversationId": "conv-565",
          "workspacePaths": [],
          "cwd": ws_dir,
          "transcriptPath": "",
      })
      with (
          mock.patch(
              "lib.terminal_title.is_temporary_directory_name",
              return_value=False,
          ),
          mock.patch(
              "lib.terminal_title.set_terminal_title",
              return_value=(True, "ws/: GH-565"),
          ) as set_title,
      ):
        code, out, err = self._execute_isolated(payload)
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    self.assertEqual(err, "")
    set_title.assert_called_once_with(
        repo_root=os.path.abspath(ws_dir),
        env=None,
        direct_tty_only=True,
    )

  def test_complete_inactive_temp_and_artifact_dir_skip_title_restore(self):
    """GH-565: PreInvocation skips title restoration for COMPLETE, inactive, temp, and artifact-dir states."""
    from lib.terminal_title import is_temporary_directory_name

    with tempfile.TemporaryDirectory(prefix="makeflow_gh565_skip_") as tmp_root:
      complete_ws = os.path.join(tmp_root, "complete-ws")
      self._seed_active_workspace(complete_ws, status="COMPLETE", complete=True)

      inactive_ws = os.path.join(tmp_root, "inactive-ws")
      os.makedirs(inactive_ws)

      temp_ws = os.path.join(tmp_root, "tmpabcd1234")
      self._seed_active_workspace(temp_ws)

      cwd_dir = os.path.join(tmp_root, "empty-cwd")
      os.makedirs(cwd_dir)
      brain_dir = os.path.join(tmp_root, "brain")
      brain_state = os.path.join(brain_dir, "state")
      os.makedirs(brain_state)
      ActiveStateStore(brain_state).save(
          ActiveTargetState(
              target="T15",
              target_name="archaeology-verified",
              status="ACTIVE",
              complete=False,
              ticket_id="GH-565",
              branch="fix/565-terminal-title-ask-question",
          )
      )

      # Precondition: only temp_ws triggers is_temporary_directory_name (SCAR-TEST-0050).
      self.assertFalse(is_temporary_directory_name(complete_ws))
      self.assertFalse(is_temporary_directory_name(inactive_ws))
      self.assertFalse(is_temporary_directory_name(brain_dir))
      self.assertTrue(is_temporary_directory_name(temp_ws))

      cases = [
          ("complete", {"workspacePaths": [complete_ws]}),
          ("inactive", {"workspacePaths": [inactive_ws]}),
          ("temp", {"workspacePaths": [temp_ws]}),
          (
              "artifact_dir",
              {"workspacePaths": [], "artifactDirectoryPath": brain_dir},
          ),
      ]
      for label, payload_dict in cases:
        with self.subTest(case=label):
          with (
              mock.patch("lib.config.paths.safe_getcwd", return_value=cwd_dir),
              mock.patch("lib.terminal_title.set_terminal_title") as set_title,
          ):
            code, out, err = self._execute_isolated(json.dumps(payload_dict))
          self.assertEqual(code, 0)
          self.assertEqual(json.loads(out), {})
          self.assertEqual(err, "")
          set_title.assert_not_called()

  def test_title_restore_oserror_fails_open_and_preserves_compaction_reload(
      self,
  ):
    """GH-565: OSError during title restoration fails open without blocking compaction reload."""
    with tempfile.TemporaryDirectory() as ws_dir:
      self._seed_active_workspace(ws_dir)
      transcript = os.path.join(ws_dir, "transcript.jsonl")
      _write_jsonl(
          transcript,
          [{"step_index": 21, "type": "CHECKPOINT", "status": "DONE"}],
      )
      payload = json.dumps({
          "invocationNum": 3,
          "conversationId": "conv-565-err",
          "workspacePaths": [ws_dir],
          "transcriptPath": transcript,
      })
      with (
          mock.patch(
              "lib.terminal_title.is_temporary_directory_name",
              return_value=False,
          ),
          mock.patch(
              "lib.terminal_title.set_terminal_title",
              side_effect=OSError("EIO"),
          ) as set_title,
      ):
        code, out, err = self._execute_isolated(payload)
    self.assertEqual(code, 0)
    self.assertEqual(err, "")
    data = json.loads(out)
    self.assertIn("injectSteps", data)
    set_title.assert_called_once()

  def test_end_to_end_pty_delivery_preserves_pure_json_stdout(self):
    """GH-565: PreInvocation writes OSC bytes to controlling /dev/tty under TERM=dumb while stdout stays pure {}."""
    from lib import terminal_title

    master_fd, _, slave_path = self._open_pty_pair()
    with tempfile.TemporaryDirectory(prefix="makeflow_gh565_pre_") as tmp_root:
      repo_dir = os.path.join(tmp_root, "makeflow-demo")
      self._seed_active_workspace(repo_dir)
      payload = json.dumps({
          "invocationNum": 7,
          "conversationId": "conv-565-pty",
          "workspacePaths": [repo_dir],
          "transcriptPath": "",
      })
      with (
          mock.patch.dict(os.environ, {"TERM": "dumb"}, clear=True),
          mock.patch("lib.terminal_title.find_ancestor_pty", return_value=None),
          mock.patch.object(terminal_title, "_DEV_TTY_PATH", slave_path),
      ):
        code, out, err = self._execute_isolated(payload)
    self.assertEqual(code, 0)
    self.assertEqual(json.loads(out), {})
    self.assertEqual(err, "")
    self.assertEqual(
        self._read_pty_nonblocking(master_fd),
        "\033]0;makeflow-demo/: GH-565 restore title after ask_question\007",
    )

  def test_pre_invocation_records_and_refreshes_supervisor_conversation_id_for_human_sessions_only(
      self,
  ):
    """GH-783: PreInvocation records and refreshes supervisorConversationId on human USER_INPUT while ignoring subagents."""
    with tempfile.TemporaryDirectory() as ws_dir:
      self._seed_active_workspace(ws_dir)
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      human_tr1 = os.path.join(ws_dir, "human1.jsonl")
      _write_jsonl(
          human_tr1,
          [
              {
                  "step_index": 0,
                  "type": "USER_INPUT",
                  "source": "USER_EXPLICIT",
                  "content": "Start GH-783",
              }
          ],
      )
      sub_tr = os.path.join(ws_dir, "sub.jsonl")
      _write_jsonl(
          sub_tr,
          [
              {
                  "step_index": 0,
                  "type": "USER_INPUT",
                  "source": "SYSTEM",
                  "content": "Critic subagent instructions",
              }
          ],
      )
      human_tr2 = os.path.join(ws_dir, "human2.jsonl")
      _write_jsonl(
          human_tr2,
          [
              {
                  "step_index": 0,
                  "type": "USER_INPUT",
                  "source": "",
                  "content": "Resume GH-783 in new session",
              }
          ],
      )

      # 1. Initial human session records supervisorConversationId
      code, out, err = self._execute_isolated(
          json.dumps({
              "invocationNum": 1,
              "conversationId": "conv-sup-1",
              "workspacePaths": [ws_dir],
              "transcriptPath": human_tr1,
          })
      )
      self.assertEqual(code, 0, err)
      self.assertEqual(json.loads(out), {})
      st = ActiveStateStore(state_dir).load()
      self.assertIsNotNone(st)
      assert st is not None
      self.assertEqual(st.supervisor_conversation_id, "conv-sup-1")

      # 2. Child subagent (no human USER_INPUT) cannot overwrite supervisorConversationId
      code, _, _ = self._execute_isolated(
          json.dumps({
              "invocationNum": 1,
              "conversationId": "conv-sub-1",
              "workspacePaths": [ws_dir],
              "transcriptPath": sub_tr,
          })
      )
      self.assertEqual(code, 0)
      st = ActiveStateStore(state_dir).load()
      assert st is not None
      self.assertEqual(st.supervisor_conversation_id, "conv-sup-1")

      # 3. Child subagent payload marker cannot overwrite even if transcript has USER_INPUT
      code, _, _ = self._execute_isolated(
          json.dumps({
              "invocationNum": 1,
              "conversationId": "conv-sub-2",
              "isSubagent": True,
              "workspacePaths": [ws_dir],
              "transcriptPath": human_tr2,
          })
      )
      self.assertEqual(code, 0)
      st = ActiveStateStore(state_dir).load()
      assert st is not None
      self.assertEqual(st.supervisor_conversation_id, "conv-sup-1")

      # 4. Resumed human session refreshes supervisorConversationId
      code, _, _ = self._execute_isolated(
          json.dumps({
              "invocationNum": 1,
              "conversationId": "conv-sup-2",
              "workspacePaths": [ws_dir],
              "transcriptPath": human_tr2,
          })
      )
      self.assertEqual(code, 0)
      st = ActiveStateStore(state_dir).load()
      assert st is not None
      self.assertEqual(st.supervisor_conversation_id, "conv-sup-2")


if __name__ == "__main__":
  unittest.main()

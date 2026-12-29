#!/usr/bin/env python3
"""Hermetic behavioral tests for full native OpenCode support (GH-480)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.active_state import ActiveStateStore, ActiveTargetState
from lib.config.agent_paths import (
    AGENT_ALIASES,
    SUPPORTED_AGENTS,
    AgentPathRegistry,
    normalize_agent_name,
)
from lib.config.paths import is_plugin_dir
from lib.guards.harness_boundary import (
    evaluate_harness_read_boundary,
    is_plugin_cache_path,
)
from lib.guards.pre_tool_guard import evaluate_tool_call
from lib.guards.turn_boundary import (
    evaluate_subagent_airlock,
    extract_advance_target_calls,
    step_enters_gate,
)


class TestOpenCodePathAndCacheSupport(unittest.TestCase):
  """Tests OpenCode agent path profile and plugin cache detection (GH-480)."""

  def test_opencode_registered_in_agent_path_registry_with_aliases(self) -> None:
    """AgentPathRegistry maps opencode and its aliases to ~/.config/opencode/plugin_data/makeflow."""
    self.assertIn("opencode", SUPPORTED_AGENTS)
    self.assertEqual(normalize_agent_name("opencode"), "opencode")
    self.assertEqual(normalize_agent_name("opencode-ai"), "opencode")
    self.assertEqual(normalize_agent_name("opencode_ai"), "opencode")
    self.assertEqual(AGENT_ALIASES.get("opencode-ai"), "opencode")
    self.assertEqual(AGENT_ALIASES.get("opencode_ai"), "opencode")

    with tempfile.TemporaryDirectory() as fake_home:
      registry = AgentPathRegistry(home_dir=fake_home)
      profile = registry.get_profile("opencode")
      expected_dir = os.path.join(
          fake_home, ".config", "opencode", "plugin_data", "makeflow"
      )
      self.assertEqual(profile.name, "opencode")
      self.assertEqual(profile.plugin_data_dir, expected_dir)
      self.assertEqual(
          profile.global_config_path, os.path.join(expected_dir, "config.json")
      )
      self.assertEqual(
          profile.scars_db_path, os.path.join(expected_dir, "scars_registry.db")
      )
      self.assertEqual(
          profile.telemetry_db_path,
          os.path.join(expected_dir, "scar_telemetry.db"),
      )

      with mock.patch.dict(
          os.environ, {"HOME": fake_home, "MAKEFLOW_AGENT": "opencode"}, clear=True
      ):
        self.assertEqual(registry.resolve_active_agent(), "opencode")
        self.assertEqual(registry.all_profiles()[0].name, "opencode")

  def test_opencode_global_plugins_dir_recognized_as_plugin_cache(self) -> None:
    """is_plugin_dir and harness_boundary recognize ~/.config/opencode/plugins."""
    with tempfile.TemporaryDirectory() as fake_home:
      opencode_plugin_path = os.path.join(
          fake_home, ".config", "opencode", "plugins", "makeflow.js"
      )
      os.makedirs(os.path.dirname(opencode_plugin_path), exist_ok=True)
      with open(opencode_plugin_path, "w", encoding="utf-8") as handle:
        handle.write("export default async () => ({});\n")

      with mock.patch.dict(os.environ, {"HOME": fake_home}):
        self.assertTrue(is_plugin_dir(os.path.dirname(opencode_plugin_path)))
        self.assertTrue(is_plugin_cache_path(opencode_plugin_path))

        runtime_file = os.path.join(
            fake_home,
            ".config",
            "opencode",
            "plugin_data",
            "makeflow",
            "runtime",
            "lib",
            "guards",
            "pre_tool_guard.py",
        )
        os.makedirs(os.path.dirname(runtime_file), exist_ok=True)
        with open(runtime_file, "w", encoding="utf-8") as handle:
          handle.write("# staged runtime\n")
        self.assertTrue(is_plugin_dir(os.path.dirname(runtime_file)))
        self.assertTrue(is_plugin_cache_path(runtime_file))


class TestOpenCodeGuardToolParity(unittest.TestCase):
  """Tests Makeflow PreToolUse guards with OpenCode tool names and camelCase args (GH-480)."""

  def _init_active_state(
      self, ws_dir: str, target: str, target_name: str
  ) -> str:
    """Creates an isolated .workflow/state directory with active_target.json."""
    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    ActiveStateStore(state_dir).save(
        ActiveTargetState(
            target=target,
            target_name=target_name,
            previous_target="T15",
            ticket_id="GH-480",
            branch="feat/480-native-opencode-support",
            status="ACTIVE",
        )
    )
    return state_dir

  def test_write_edit_and_patch_block_state_governance_files_with_filePath(
      self,
  ) -> None:
    """OpenCode write, edit, and patch tools targeting .workflow/state/approvals.json are denied."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._init_active_state(ws_dir, "T30", "implementation-diff")
      approvals_path = os.path.join(state_dir, "approvals.json")
      for tool_name in ("write", "Write", "edit", "Edit", "patch"):
        with self.subTest(tool=tool_name):
          res = evaluate_tool_call({
              "toolCall": {
                  "name": tool_name,
                  "args": {"filePath": approvals_path},
              },
              "workspacePaths": [ws_dir],
          })
          self.assertEqual(res["decision"], "deny")
          self.assertIn("governance", res["reason"].lower())

  def test_read_tool_enforces_harness_read_boundary_with_filePath(self) -> None:
    """OpenCode read tool is blocked from reading active_target.json during T30."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._init_active_state(ws_dir, "T30", "implementation-diff")
      lock_path = os.path.join(state_dir, "active_target.json")
      for tool_name in ("read", "Read"):
        with self.subTest(tool=tool_name):
          payload = {
              "toolCall": {
                  "name": tool_name,
                  "args": {"filePath": lock_path},
              },
              "workspacePaths": [ws_dir],
          }
          allowed, reason = evaluate_harness_read_boundary(
              payload, state_dir, workspace_paths=[ws_dir]
          )
          self.assertFalse(allowed)
          self.assertIn("SCAR-PROC-0124", reason)

          decision = evaluate_tool_call(payload)
          self.assertEqual(decision["decision"], "deny")
          self.assertIn("SCAR-PROC-0124", decision["reason"])

  def test_question_tool_blocked_at_pause_gate(self) -> None:
    """OpenCode question tool is denied at pause gate T20 under SCAR-PROC-0161."""
    with tempfile.TemporaryDirectory() as ws_dir:
      self._init_active_state(ws_dir, "T20", "approved-plan")
      res = evaluate_tool_call({
          "toolCall": {
              "name": "question",
              "args": {"questions": [{"question": "Approve?"}]},
          },
          "workspacePaths": [ws_dir],
      })
      self.assertEqual(res["decision"], "deny")
      self.assertIn("SCAR-PROC-0161", res["reason"])

  def test_extract_advance_target_calls_recognizes_opencode_mcp_tool_name(
      self,
  ) -> None:
    """extract_advance_target_calls extracts makeflow_workflow_advance_target transitions."""
    calls = extract_advance_target_calls([
        {
            "name": "makeflow_workflow_advance_target",
            "args": {
                "currentTarget": "T20",
                "nextTarget": "T30",
                "evidence": {"humanPlanApproved": True},
            },
        }
    ])
    self.assertEqual(len(calls), 1)
    self.assertEqual(calls[0]["currentTarget"], "T20")
    self.assertEqual(calls[0]["nextTarget"], "T30")
    self.assertEqual(calls[0]["evidence"], {"humanPlanApproved": True})

  def test_step_enters_gate_recognizes_opencode_write_with_filePath(
      self,
  ) -> None:
    """step_enters_gate detects 20_plan.md written via OpenCode write + filePath."""
    step = {
        "type": "PLANNER_RESPONSE",
        "tool_calls": [
            {
                "name": "write",
                "args": {"filePath": "/repo/.workflow/state/20_plan.md"},
            }
        ],
    }
    self.assertTrue(step_enters_gate(step, "T20"))

  def test_subagent_airlock_tracks_opencode_task_phase_workers(self) -> None:
    """OpenCode task tool dispatching adversarial-critic locks concurrent supervisor tools until wakeup."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._init_active_state(ws_dir, "T40", "adversarial-review")
      transcript_path = os.path.join(ws_dir, "session.jsonl")
      with open(transcript_path, "w", encoding="utf-8") as handle:
        handle.write(
            json.dumps({
                "step_index": 0,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "content": "Review diff",
            })
            + "\n"
        )

      ok, reason = evaluate_subagent_airlock(
          {
              "conversationId": "oc-session-1",
              "transcriptPath": transcript_path,
              "toolCall": {
                  "name": "task",
                  "args": {"subagent_type": "adversarial-critic"},
              },
          },
          state_dir,
      )
      self.assertTrue(ok, reason)

      blocked, block_reason = evaluate_subagent_airlock(
          {
              "conversationId": "oc-session-1",
              "transcriptPath": transcript_path,
              "toolCall": {
                  "name": "read",
                  "args": {"filePath": os.path.join(ws_dir, "README.md")},
              },
          },
          state_dir,
      )
      self.assertFalse(blocked)
      self.assertIn("SCAR-PROC-0095", block_reason)

      # Wakeup step releases the airlock
      with open(transcript_path, "a", encoding="utf-8") as handle:
        handle.write(
            json.dumps({
                "step_index": 1,
                "type": "SYSTEM_MESSAGE",
                "content": "Subagent adversarial-critic completed.",
            })
            + "\n"
        )

      released, rel_reason = evaluate_subagent_airlock(
          {
              "conversationId": "oc-session-1",
              "transcriptPath": transcript_path,
              "toolCall": {
                  "name": "read",
                  "args": {"filePath": os.path.join(ws_dir, "README.md")},
              },
          },
          state_dir,
      )
      self.assertTrue(released, rel_reason)

  def test_read_only_flag_prevents_gate_and_subagent_state_mutation(self) -> None:
    """evaluate_tool_call with readOnly=True evaluates rules without writing gate_entry.json or active_subagent.json (BLOCKER-2)."""
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._init_active_state(ws_dir, "T15", "archaeology-verified")
      res = evaluate_tool_call({
          "readOnly": True,
          "workspacePaths": [ws_dir],
          "conversationId": "oc-ro-1",
          "toolCall": {
              "name": "bash",
              "args": {"command": "make -f .workflow/state/Makefile approved-plan"},
          },
      })
      self.assertEqual(res["decision"], "allow")
      self.assertFalse(
          os.path.exists(os.path.join(state_dir, "gate_entry.json"))
      )

      res_task = evaluate_tool_call({
          "readOnly": True,
          "workspacePaths": [ws_dir],
          "conversationId": "oc-ro-1",
          "toolCall": {
              "name": "task",
              "args": {"subagent_type": "adversarial-critic"},
          },
      })
      self.assertEqual(res_task["decision"], "allow")
      self.assertFalse(
          os.path.exists(os.path.join(state_dir, "active_subagent.json"))
      )

  def test_t90_question_release_prompt_with_opencode_option_objects_unlocks_finish(
      self,
  ) -> None:
    """OpenCode question tool with {label, description} options satisfies Target 90 release prompt check (BLOCKER-3)."""
    from lib.guards.turn_boundary import (
        evaluate_t90_release_prompt_boundary,
        record_t90_entry,
    )

    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = self._init_active_state(
          ws_dir, "T90", "codified-scars-consolidated"
      )
      transcript_path = os.path.join(ws_dir, "t90.jsonl")
      with open(transcript_path, "w", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 0,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "content": "Finish ticket",
            })
            + "\n"
        )
      record_t90_entry(state_dir, from_target="T80", transcript_path=transcript_path)

      blocked, _ = evaluate_t90_release_prompt_boundary(
          transcript_path, state_dir=state_dir, from_target="T90"
      )
      self.assertFalse(blocked)

      with open(transcript_path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "content": "Choose whether to keep Unreleased or cut a patch/minor/major release.",
                "tool_calls": [
                    {
                        "name": "question",
                        "args": {
                            "questions": [
                                {
                                    "question": "Release version?",
                                    "options": [
                                        {"label": "Keep Unreleased", "description": "Stay under Unreleased"},
                                        {"label": "Patch release", "description": "Bump patch"},
                                        {"label": "Minor release", "description": "Bump minor"},
                                    ],
                                }
                            ]
                        },
                    }
                ],
            })
            + "\n"
        )
        fh.write(
            json.dumps({
                "step_index": 2,
                "type": "TOOL_RESULT",
                "content": "Selected: Keep Unreleased",
            })
            + "\n"
        )

      allowed, reason = evaluate_t90_release_prompt_boundary(
          transcript_path, state_dir=state_dir, from_target="T90"
      )
      self.assertTrue(allowed, reason)


class TestOpenCodeEsmPluginBridge(unittest.TestCase):
  """End-to-end Node.js tests for adapters/opencode/plugins/makeflow.js (GH-480)."""

  PLUGIN_PATH = os.path.join(
      REPO_ROOT, "adapters", "opencode", "plugins", "makeflow.js"
  )

  def _run_node_harness(
      self, script_body: str, env_extra: dict
  ) -> subprocess.CompletedProcess:
    """Runs an inline ESM Node.js test harness against the OpenCode plugin."""
    node_bin = shutil.which("node")
    if not node_bin:
      self.skipTest("node executable not available on PATH")
    env = os.environ.copy()
    env.update(env_extra)
    return subprocess.run(
        [node_bin, "--input-type=module", "-e", script_body],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env=env,
    )

  def test_plugin_blocks_destructive_git_prod_db_and_enforces_pause_gate_turn_boundary(
      self,
  ) -> None:
    """OpenCode plugin denies destructive Git, prod DB, and same-turn T20->T30, then allows after chat.message."""
    self.assertTrue(
        os.path.isfile(self.PLUGIN_PATH),
        f"Missing OpenCode plugin file: {self.PLUGIN_PATH}",
    )
    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "repo")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      transcript_dir = os.path.join(tmpdir, "transcripts")
      os.makedirs(state_dir, exist_ok=True)
      os.makedirs(transcript_dir, exist_ok=True)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {"database": {"prodDatabases": ["prod_billing"], "prodHosts": []}},
            fh,
        )
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T15",
              target_name="archaeology-verified",
              previous_target="T10",
              ticket_id="GH-480",
              branch="feat/480-native-opencode-support",
              status="ACTIVE",
          )
      )

      harness = f"""
import assert from "node:assert/strict";
import {{ pathToFileURL }} from "node:url";

const mod = await import(pathToFileURL({json.dumps(self.PLUGIN_PATH)}).href);
const hooks = await mod.MakeflowPlugin({{ directory: {json.dumps(ws_dir)} }});

// 1. Session start system transform injects Makeflow state once
const sysOut1 = {{ system: [] }};
await hooks["experimental.chat.system.transform"]({{ sessionID: "sess-1" }}, sysOut1);
assert.ok(sysOut1.system.some((s) => s.includes("Makefile Workflow")), "expected session_start injection");
const sysOut2 = {{ system: [] }};
await hooks["experimental.chat.system.transform"]({{ sessionID: "sess-1" }}, sysOut2);
assert.equal(sysOut2.system.length, 0, "session_start should inject once per session");

// 2. Destructive Git command is blocked
await assert.rejects(
  () => hooks["tool.execute.before"](
    {{ tool: "bash", sessionID: "sess-1", callID: "c1" }},
    {{ args: {{ command: "git push --force origin main" }} }}
  ),
  /force-push/i
);

// 3. Production database command is blocked
await assert.rejects(
  () => hooks["tool.execute.before"](
    {{ tool: "bash", sessionID: "sess-1", callID: "c2" }},
    {{ args: {{ command: "psql prod_billing -c 'DROP TABLE users;'" }} }}
  ),
  /prod_billing/i
);

// 4. Enter pause gate T20 and verify same-turn T20->T30 is denied
await hooks["chat.message"]({{ sessionID: "sess-1" }}, {{ message: {{ role: "user" }}, parts: [{{ type: "text", text: "Create plan" }}] }});
await hooks["tool.execute.before"](
  {{ tool: "makeflow_workflow_advance_target", sessionID: "sess-1", callID: "c3" }},
  {{ args: {{ currentTarget: "T15", nextTarget: "T20", workspaceDir: {json.dumps(ws_dir)} }} }}
);
await assert.rejects(
  () => hooks["tool.execute.before"](
    {{ tool: "makeflow_workflow_advance_target", sessionID: "sess-1", callID: "c4" }},
    {{ args: {{ currentTarget: "T20", nextTarget: "T30", evidence: {{ humanPlanApproved: true }}, workspaceDir: {json.dumps(ws_dir)} }} }}
  ),
  /SCAR-PROC-0102/
);

// 5. After human chat.message turn, T20->T30 is allowed
await hooks["chat.message"]({{ sessionID: "sess-1" }}, {{ message: {{ role: "user" }}, parts: [{{ type: "text", text: "Plan approved. Proceed." }}] }});
await hooks["tool.execute.before"](
  {{ tool: "makeflow_workflow_advance_target", sessionID: "sess-1", callID: "c5" }},
  {{ args: {{ currentTarget: "T20", nextTarget: "T30", evidence: {{ humanPlanApproved: true }}, workspaceDir: {json.dumps(ws_dir)} }} }}
);

// 6. permission.ask maps force_ask -> ask and deny -> deny
const askOut = {{ status: "allow" }};
await hooks["permission.ask"](
  {{ permission: "bash", sessionID: "sess-1", patterns: ["git rebase origin/main"], metadata: {{ command: "git rebase origin/main" }} }},
  askOut
);
assert.equal(askOut.status, "ask");

const denyOut = {{ status: "allow" }};
await hooks["permission.ask"](
  {{ permission: "bash", sessionID: "sess-1", patterns: ["git push --force origin main"], metadata: {{ command: "git push --force origin main" }} }},
  denyOut
);
assert.equal(denyOut.status, "deny");

// 7. Compaction hook appends CHECKPOINT and injects pre_invocation reload context
const compactOut = {{ context: [] }};
await hooks["experimental.session.compacting"]({{ sessionID: "sess-1" }}, compactOut);
assert.ok(compactOut.context.some((s) => s.includes("context compaction")), "expected pre_invocation compaction reload");

// 8. Subagent task airlock blocks concurrent supervisor read and releases on tool.execute.after
await hooks["tool.execute.before"](
  {{ tool: "task", sessionID: "sess-1", callID: "c6" }},
  {{ args: {{ subagent_type: "adversarial-critic" }} }}
);
await assert.rejects(
  () => hooks["tool.execute.before"](
    {{ tool: "read", sessionID: "sess-1", callID: "c7" }},
    {{ args: {{ filePath: {json.dumps(os.path.join(ws_dir, "README.md"))} }} }}
  ),
  /SCAR-PROC-0095/
);
await hooks["tool.execute.after"](
  {{ tool: "task", sessionID: "sess-1", callID: "c6", args: {{ subagent_type: "adversarial-critic" }} }},
  {{}}
);
await hooks["tool.execute.before"](
  {{ tool: "read", sessionID: "sess-1", callID: "c8" }},
  {{ args: {{ filePath: {json.dumps(os.path.join(ws_dir, "README.md"))} }} }}
);
console.log("OPENCODE_PLUGIN_OK");
"""
      proc = self._run_node_harness(
          harness,
          {
              "MAKEFLOW_PLUGIN_ROOT": REPO_ROOT,
              "MAKEFLOW_PYTHON": sys.executable,
              "MAKEFLOW_OPENCODE_TRANSCRIPT_DIR": transcript_dir,
              "MAKEFLOW_DISABLE_ALERTS": "1",
              "MAKEFLOW_DISABLE_TERMINAL_TITLE": "1",
          },
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertIn("OPENCODE_PLUGIN_OK", proc.stdout)

  def test_plugin_review_chat_flush_question_flows_t90_finish_and_permission_readonly(
      self,
  ) -> None:
    """Node harness proves BLOCKER-1 (T42/T45 flush + role filter), BLOCKER-2 (permission.ask read-only), BLOCKER-3 (chained question + T90), and NBO-1 (UID transcript dir)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "repo")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      transcript_dir = os.path.join(tmpdir, "transcripts")
      os.makedirs(state_dir, exist_ok=True)
      os.makedirs(transcript_dir, exist_ok=True)

      # Seed canonical 40_critic_review.json with 1 blocker for T42 test
      with open(
          os.path.join(state_dir, "40_critic_review.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(
            {
                "round": 1,
                "verdict": "REJECTED",
                "blockers": [
                    {
                        "id": "BLOCKER-1",
                        "pillar": "Architecture",
                        "location": "foo.py:1",
                        "wound": "Broken.",
                        "trap": "Bad.",
                        "diagnostic_invariant": "Fix.",
                    }
                ],
                "non_blocking_observations": [],
                "pillars": {
                    "intent": "Intent ok.",
                    "verification": "Verification ok.",
                    "architecture": "Architecture issue.",
                    "blast_radius": "Blast radius ok.",
                    "reviewer_defense": "Defense ok.",
                    "immune_defenses": "Immune ok.",
                },
            },
            fh,
        )
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T15",
              target_name="archaeology-verified",
              previous_target="T10",
              ticket_id="GH-480",
              branch="feat/480-native-opencode-support",
              status="ACTIVE",
          )
      )

      harness = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {{ pathToFileURL }} from "node:url";

const mod = await import(pathToFileURL({json.dumps(self.PLUGIN_PATH)}).href);

// NBO-1: default transcript dir is user-scoped when env override is unset
const savedEnv = process.env.MAKEFLOW_OPENCODE_TRANSCRIPT_DIR;
delete process.env.MAKEFLOW_OPENCODE_TRANSCRIPT_DIR;
const defaultStore = mod.createTranscriptStore();
const uidToken = typeof process.getuid === "function" ? String(process.getuid()) : "";
if (uidToken) {{
  assert.ok(defaultStore.rootDir.includes(uidToken), "expected UID-scoped transcript dir: " + defaultStore.rootDir);
}}
process.env.MAKEFLOW_OPENCODE_TRANSCRIPT_DIR = savedEnv;

const hooks = await mod.MakeflowPlugin({{ directory: {json.dumps(ws_dir)} }});
const gateEntryPath = path.join({json.dumps(state_dir)}, "gate_entry.json");

// BLOCKER-2: permission.ask on T15 -> T20 does NOT create gate_entry.json
const permOut = {{ status: "allow" }};
await hooks["permission.ask"](
  {{ permission: "bash", sessionID: "sess-r2", metadata: {{ command: "make -f .workflow/state/Makefile approved-plan" }} }},
  permOut
);
assert.equal(fs.existsSync(gateEntryPath), false, "permission.ask must not mutate gate_entry.json");

// BLOCKER-1: user-role message.part.updated does NOT count as assistant prose for question
await hooks["chat.message"]({{ sessionID: "sess-r2" }}, {{ message: {{ id: "u1", role: "user" }}, parts: [{{ type: "text", text: "Start discovery" }}] }});
await hooks["event"]({{ event: {{ type: "message.updated", properties: {{ info: {{ id: "u1", sessionID: "sess-r2", role: "user" }} }} }} }});
await hooks["event"]({{ event: {{ type: "message.part.updated", properties: {{ part: {{ sessionID: "sess-r2", messageID: "u1", type: "text", text: "User prose only" }} }} }} }});
await assert.rejects(
  () => hooks["tool.execute.before"](
    {{ tool: "question", sessionID: "sess-r2", callID: "q0" }},
    {{ args: {{ questions: [{{ question: "Mode?", options: [{{ label: "adaptive", description: "Adaptive" }}] }}] }} }}
  ),
  /ASK_QUESTION_WITHOUT_CHAT_CONTEXT/
);

// BLOCKER-1 + BLOCKER-3: assistant prose unlocks question #1 and chained question #2
await hooks["event"]({{ event: {{ type: "message.updated", properties: {{ info: {{ id: "a1", sessionID: "sess-r2", role: "assistant" }} }} }} }});
await hooks["event"]({{ event: {{ type: "message.part.updated", properties: {{ part: {{ sessionID: "sess-r2", messageID: "a1", type: "text", text: "Choose your BDD mode: adaptive or planning_only." }} }} }} }});
await hooks["tool.execute.before"](
  {{ tool: "question", sessionID: "sess-r2", callID: "q1" }},
  {{ args: {{ questions: [{{ question: "Mode?", options: [{{ label: "adaptive", description: "Adaptive" }}] }}] }} }}
);
await hooks["tool.execute.after"](
  {{ tool: "question", sessionID: "sess-r2", callID: "q1" }},
  {{ output: "Selected: adaptive" }}
);
// Chained question #2 without extra prose succeeds because question #1 is recognized as ask tool
await hooks["tool.execute.before"](
  {{ tool: "question", sessionID: "sess-r2", callID: "q2" }},
  {{ args: {{ questions: [{{ question: "Save choice?", options: [{{ label: "Save", description: "Save" }}] }}] }} }}
);
await hooks["tool.execute.after"](
  {{ tool: "question", sessionID: "sess-r2", callID: "q2" }},
  {{ output: "Selected: Save" }}
);

// BLOCKER-1: T42 -> T30 succeeds when assistant Blocker Digest prose is flushed before human reply
await hooks["tool.execute.before"](
  {{ tool: "makeflow_workflow_advance_target", sessionID: "sess-r2", callID: "t42-enter" }},
  {{ args: {{ currentTarget: "T40", nextTarget: "T42", evidence: {{ blockersCount: 1 }}, workspaceDir: {json.dumps(ws_dir)} }} }}
);
const t42Digest = [
  "## Target 42: Blocker Digest (Round 1 - VERDICT: REJECTED (1 BLOCKERS))",
  "Full review report: [40_critic_review.md](file://{ws_dir}/.workflow/state/40_critic_review.md).",
  "### 1. Blocker Manifest",
  "1. `BLOCKER-1` (`Architecture`, `foo.py:1`)",
  "   - **Wound**: Broken.",
  "   - **Trap**: Bad.",
  "   - **Diagnostic Invariant**: Fix.",
  "### 2. Proposed Remediation Strategy",
  "- `BLOCKER-1`: Fix root cause upstream.",
  "### 3. Documentation Impact",
  "- None.",
  "### 4. Non-Blocking Observations (NBO) Summary",
  "- None."
].join("\\n");
await hooks["event"]({{ event: {{ type: "message.updated", properties: {{ info: {{ id: "a2", sessionID: "sess-r2", role: "assistant" }} }} }} }});
await hooks["event"]({{ event: {{ type: "message.part.updated", properties: {{ part: {{ sessionID: "sess-r2", messageID: "a2", type: "text", text: t42Digest }} }} }} }});
await hooks["chat.message"]({{ sessionID: "sess-r2" }}, {{ message: {{ id: "u2", role: "user" }}, parts: [{{ type: "text", text: "Proceed with remediation." }}] }});
await hooks["tool.execute.before"](
  {{ tool: "makeflow_workflow_advance_target", sessionID: "sess-r2", callID: "t42-exit" }},
  {{ args: {{ currentTarget: "T42", nextTarget: "T30", evidence: {{ humanBlockerTriageApproved: true }}, workspaceDir: {json.dumps(ws_dir)} }} }}
);

// BLOCKER-1 + BLOCKER-2: T45 -> T50 permission.ask does NOT overwrite gate_entry.json, then tool.execute.before succeeds
fs.writeFileSync(
  path.join({json.dumps(state_dir)}, "40_critic_review.json"),
  JSON.stringify({{
    round: 2,
    verdict: "APPROVED",
    blockers: [],
    non_blocking_observations: [],
    pillars: {{ intent: "ok", verification: "ok", architecture: "ok", blast_radius: "ok", reviewer_defense: "ok", immune_defenses: "ok" }}
  }})
);
await hooks["tool.execute.before"](
  {{ tool: "makeflow_workflow_advance_target", sessionID: "sess-r2", callID: "t45-enter" }},
  {{ args: {{ currentTarget: "T40", nextTarget: "T45", evidence: {{ blockersCount: 0 }}, workspaceDir: {json.dumps(ws_dir)} }} }}
);
const t45Summary = [
  "Full review report: [40_critic_review.md](file://{ws_dir}/.workflow/state/40_critic_review.md).",
  "### 1. Intent",
  "Changes stay tightly scoped to the ticket.",
  "### 2. Verification",
  "Hermetic unit tests cover all boundaries.",
  "### 3. Architecture",
  "Modules follow clean layer separation.",
  "### 4. Blast Radius",
  "Existing adapters remain untouched.",
  "### 5. Reviewer Defense",
  "Trade-offs are clearly documented.",
  "### 6. Immune Defenses & Crash Antibodies",
  "All scar checks pass cleanly."
].join("\\n");
await hooks["event"]({{ event: {{ type: "message.updated", properties: {{ info: {{ id: "a3", sessionID: "sess-r2", role: "assistant" }} }} }} }});
await hooks["event"]({{ event: {{ type: "message.part.updated", properties: {{ part: {{ sessionID: "sess-r2", messageID: "a3", type: "text", text: t45Summary }} }} }} }});
await hooks["chat.message"]({{ sessionID: "sess-r2" }}, {{ message: {{ id: "u3", role: "user" }}, parts: [{{ type: "text", text: "Review approved." }}] }});

const gateBeforePerm = fs.readFileSync(gateEntryPath, "utf8");
const permT45 = {{ status: "allow" }};
await hooks["permission.ask"](
  {{ permission: "bash", sessionID: "sess-r2", metadata: {{ command: "make -f .workflow/state/Makefile commit APPROVED=1" }} }},
  permT45
);
assert.equal(fs.readFileSync(gateEntryPath, "utf8"), gateBeforePerm, "permission.ask must preserve T45 gate_entry.json");
await hooks["tool.execute.before"](
  {{ tool: "makeflow_workflow_advance_target", sessionID: "sess-r2", callID: "t45-exit" }},
  {{ args: {{ currentTarget: "T45", nextTarget: "T50", evidence: {{ humanReviewApproved: true }}, workspaceDir: {json.dumps(ws_dir)} }} }}
);

// BLOCKER-3: Target 90 question release prompt unlocks make finish
await hooks["tool.execute.before"](
  {{ tool: "makeflow_workflow_advance_target", sessionID: "sess-r2", callID: "t90-enter" }},
  {{ args: {{ currentTarget: "T80", nextTarget: "T90", workspaceDir: {json.dumps(ws_dir)} }} }}
);
await assert.rejects(
  () => hooks["tool.execute.before"](
    {{ tool: "bash", sessionID: "sess-r2", callID: "t90-finish-blocked" }},
    {{ args: {{ command: "make -f .workflow/state/Makefile finish" }} }}
  ),
  /RELEASE_PROMPT/i
);
await hooks["event"]({{ event: {{ type: "message.updated", properties: {{ info: {{ id: "a4", sessionID: "sess-r2", role: "assistant" }} }} }} }});
await hooks["event"]({{ event: {{ type: "message.part.updated", properties: {{ part: {{ sessionID: "sess-r2", messageID: "a4", type: "text", text: "Choose release: Keep Unreleased, Patch, Minor, or Major." }} }} }} }});
await hooks["tool.execute.before"](
  {{ tool: "question", sessionID: "sess-r2", callID: "q-rel" }},
  {{ args: {{ questions: [{{ question: "Release?", options: [{{ label: "Keep Unreleased", description: "Stay unreleased" }}, {{ label: "Patch", description: "Patch bump" }}] }}] }} }}
);
await hooks["tool.execute.after"](
  {{ tool: "question", sessionID: "sess-r2", callID: "q-rel" }},
  {{ output: "Selected: Keep Unreleased" }}
);
await hooks["tool.execute.before"](
  {{ tool: "bash", sessionID: "sess-r2", callID: "t90-finish-ok" }},
  {{ args: {{ command: "make -f .workflow/state/Makefile finish" }} }}
);

console.log("OPENCODE_PLUGIN_REMEDIATION_OK");
"""
      proc = self._run_node_harness(
          harness,
          {
              "MAKEFLOW_PLUGIN_ROOT": REPO_ROOT,
              "MAKEFLOW_PYTHON": sys.executable,
              "MAKEFLOW_OPENCODE_TRANSCRIPT_DIR": transcript_dir,
              "MAKEFLOW_DISABLE_ALERTS": "1",
              "MAKEFLOW_DISABLE_TERMINAL_TITLE": "1",
          },
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"Node remediation harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertIn("OPENCODE_PLUGIN_REMEDIATION_OK", proc.stdout)


class TestOpenCodeAdaptersAndInstaller(unittest.TestCase):
  """Tests OpenCode adapter files, 4 subagents, and non-destructive installer (GH-480)."""

  def test_opencode_adapter_bundle_and_four_subagent_contracts(self) -> None:
    """adapters/opencode/ ships valid AGENTS.md, opencode.json, and four subagent Markdown files."""
    agents_md_path = os.path.join(REPO_ROOT, "adapters", "opencode", "AGENTS.md")
    self.assertTrue(os.path.isfile(agents_md_path), f"Missing {agents_md_path}")
    with open(agents_md_path, "r", encoding="utf-8") as fh:
      agents_text = fh.read()
    self.assertIn("SCAR-PROC-0102", agents_text)
    self.assertNotIn("<brain>", agents_text)
    self.assertIn("~/.config/opencode/plugin_data/makeflow/config.json", agents_text)

    cfg_path = os.path.join(REPO_ROOT, "adapters", "opencode", "opencode.json")
    self.assertTrue(os.path.isfile(cfg_path), f"Missing {cfg_path}")
    with open(cfg_path, "r", encoding="utf-8") as fh:
      cfg = json.load(fh)
    self.assertEqual(cfg.get("$schema"), "https://opencode.ai/config.json")
    self.assertEqual(cfg["mcp"]["makeflow"]["type"], "local")
    self.assertEqual(
        cfg["mcp"]["makeflow"]["environment"]["MAKEFLOW_AGENT"], "opencode"
    )
    self.assertFalse(
        cfg["mcp"]["makeflow"]["command"][1].startswith("~/"),
        "NBO-3: command argv must not contain an unexpanded tilde path",
    )
    self.assertIn("permission", cfg)

    expected_agents = {
        "archaeology-worker.md": False,
        "tdd-worker.md": True,
        "adversarial-critic.md": False,
        "triage-worker.md": False,
    }
    for filename, can_write in expected_agents.items():
      path = os.path.join(
          REPO_ROOT, "adapters", "opencode", "agents", filename
      )
      with self.subTest(agent=filename):
        self.assertTrue(os.path.isfile(path), f"Missing {path}")
        with open(path, "r", encoding="utf-8") as fh:
          content = fh.read()
        self.assertTrue(content.startswith("---\n"))
        self.assertIn("mode: subagent", content)
        self.assertIn("description:", content)
        if not can_write:
          self.assertIn("write: false", content)
          self.assertIn("edit: false", content)
        if filename == "archaeology-worker.md":
          self.assertIn("bash: false", content)
          self.assertIn("workflow_repo_grep", content)

  def test_lib_opencode_installer_has_no_shebang_and_cli_is_thin_wrapper(
      self,
  ) -> None:
    """lib/opencode_installer.py obeys SCAR-ARCH-0005 with zero shebang and scripts/install_opencode.py delegates."""
    lib_path = os.path.join(REPO_ROOT, "lib", "opencode_installer.py")
    cli_path = os.path.join(REPO_ROOT, "scripts", "install_opencode.py")
    self.assertTrue(os.path.isfile(lib_path), f"Missing {lib_path}")
    self.assertTrue(os.path.isfile(cli_path), f"Missing {cli_path}")
    with open(lib_path, "r", encoding="utf-8") as fh:
      self.assertFalse(fh.readline().startswith("#!"))
    with open(cli_path, "r", encoding="utf-8") as fh:
      cli_text = fh.read()
    self.assertTrue(cli_text.startswith("#!/usr/bin/env python3"))
    self.assertIn("InstallOpenCodeScript", cli_text)

  def test_global_install_merges_config_idempotently_and_uninstall_preserves_user_data(
      self,
  ) -> None:
    """install_opencode merges opencode.json non-destructively and uninstall preserves user data."""
    from lib.opencode_installer import (
        install_opencode,
        resolve_opencode_install_paths,
        uninstall_opencode,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      fake_home = os.path.join(tmpdir, "home")
      paths = resolve_opencode_install_paths(home_dir=fake_home)
      os.makedirs(paths.config_dir, exist_ok=True)
      os.makedirs(paths.agents_dir, exist_ok=True)
      os.makedirs(paths.plugin_data_dir, exist_ok=True)

      # Pre-existing user config, custom agent, and user scars DB
      existing_cfg = {
          "$schema": "https://opencode.ai/config.json",
          "model": "anthropic/claude-sonnet-4-5",
          "instructions": ["~/my-personal-rules.md"],
          "mcp": {
              "context7": {
                  "type": "remote",
                  "url": "https://mcp.context7.com/mcp",
                  "enabled": True,
              }
          },
      }
      with open(paths.opencode_json_path, "w", encoding="utf-8") as fh:
        json.dump(existing_cfg, fh, indent=2)
      user_agent_path = os.path.join(paths.agents_dir, "my-custom-agent.md")
      with open(user_agent_path, "w", encoding="utf-8") as fh:
        fh.write("---\ndescription: Custom\nmode: subagent\n---\n")
      user_scars_db = os.path.join(paths.plugin_data_dir, "scars_registry.db")
      with open(user_scars_db, "w", encoding="utf-8") as fh:
        fh.write("user-scars-sentinel")
      user_mf_cfg = os.path.join(paths.plugin_data_dir, "config.json")
      with open(user_mf_cfg, "w", encoding="utf-8") as fh:
        fh.write('{"planning": {"bddMode": "adaptive"}}\n')

      # Dry run leaves filesystem unchanged
      dry_res = install_opencode(REPO_ROOT, home_dir=fake_home, dry_run=True)
      self.assertTrue(dry_res["dryRun"])
      self.assertFalse(os.path.exists(paths.plugin_file_path))

      # Real install (twice to prove idempotency)
      install_opencode(REPO_ROOT, home_dir=fake_home)
      install_opencode(REPO_ROOT, home_dir=fake_home)

      self.assertTrue(os.path.isfile(paths.plugin_file_path))
      self.assertTrue(
          os.path.isfile(os.path.join(paths.skill_dir, "SKILL.md"))
      )
      self.assertTrue(
          os.path.isfile(os.path.join(paths.runtime_dir, "mcp", "server.py"))
      )
      self.assertTrue(
          os.path.isfile(
              os.path.join(paths.runtime_dir, "scripts", "pre_tool_guard.py")
          )
      )
      self.assertFalse(
          os.path.exists(os.path.join(paths.runtime_dir, "tests"))
      )
      self.assertFalse(
          os.path.exists(os.path.join(paths.runtime_dir, "adapters"))
      )
      self.assertTrue(os.path.isfile(paths.rules_file_path))
      for agent_file in (
          "archaeology-worker.md",
          "tdd-worker.md",
          "adversarial-critic.md",
          "triage-worker.md",
      ):
        self.assertTrue(
            os.path.isfile(os.path.join(paths.agents_dir, agent_file))
        )

      with open(paths.opencode_json_path, "r", encoding="utf-8") as fh:
        merged = json.load(fh)
      self.assertEqual(merged["model"], "anthropic/claude-sonnet-4-5")
      self.assertIn("context7", merged["mcp"])
      self.assertEqual(merged["mcp"]["makeflow"]["type"], "local")
      self.assertEqual(
          merged["mcp"]["makeflow"]["command"],
          ["python3", os.path.join(paths.runtime_dir, "mcp", "server.py")],
      )
      self.assertEqual(
          merged["instructions"].count(paths.rules_file_path), 1
      )
      self.assertIn("~/my-personal-rules.md", merged["instructions"])

      # Uninstall removes Makeflow assets while preserving user config & data
      uninstall_opencode(home_dir=fake_home)
      self.assertFalse(os.path.exists(paths.plugin_file_path))
      self.assertFalse(os.path.exists(paths.skill_dir))
      self.assertFalse(os.path.exists(paths.runtime_dir))
      self.assertFalse(os.path.exists(paths.rules_file_path))
      self.assertTrue(os.path.isfile(user_agent_path))
      self.assertTrue(os.path.isfile(user_scars_db))
      self.assertTrue(os.path.isfile(user_mf_cfg))
      with open(paths.opencode_json_path, "r", encoding="utf-8") as fh:
        after = json.load(fh)
      self.assertNotIn("makeflow", after.get("mcp", {}))
      self.assertIn("context7", after["mcp"])
      self.assertNotIn(paths.rules_file_path, after.get("instructions", []))
      self.assertIn("~/my-personal-rules.md", after["instructions"])

  def test_project_install_and_install_sh_opencode_flags(self) -> None:
    """install.sh --opencode supports global, --project, --dry-run, and --uninstall-opencode."""
    with tempfile.TemporaryDirectory() as tmpdir:
      fake_home = os.path.join(tmpdir, "home")
      project_dir = os.path.join(tmpdir, "sample_project")
      os.makedirs(fake_home, exist_ok=True)
      os.makedirs(project_dir, exist_ok=True)
      env = os.environ.copy()
      env["HOME"] = fake_home

      dry = subprocess.run(
          [
              "bash",
              os.path.join(REPO_ROOT, "install.sh"),
              "--opencode",
              "--project",
              project_dir,
              "--dry-run",
          ],
          cwd=REPO_ROOT,
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(dry.returncode, 0, dry.stderr)
      self.assertFalse(
          os.path.exists(os.path.join(project_dir, ".opencode", "plugins", "makeflow.js"))
      )

      inst = subprocess.run(
          [
              "bash",
              os.path.join(REPO_ROOT, "install.sh"),
              "--opencode",
              "--project",
              project_dir,
          ],
          cwd=REPO_ROOT,
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(inst.returncode, 0, inst.stderr)
      self.assertTrue(
          os.path.isfile(
              os.path.join(project_dir, ".opencode", "plugins", "makeflow.js")
          )
      )
      self.assertTrue(
          os.path.isfile(os.path.join(project_dir, "opencode.json"))
      )

      uninst = subprocess.run(
          [
              "bash",
              os.path.join(REPO_ROOT, "install.sh"),
              "--uninstall-opencode",
              "--project",
              project_dir,
          ],
          cwd=REPO_ROOT,
          env=env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(uninst.returncode, 0, uninst.stderr)
      self.assertFalse(
          os.path.exists(
              os.path.join(project_dir, ".opencode", "plugins", "makeflow.js")
          )
      )

  def test_installer_error_paths_scalar_permission_symlinks_cli_and_install_sh_guards(
      self,
  ) -> None:
    """Verifies NBO-2, NBO-5, and BLOCKER-4 installer negative paths, symlink safety, and CLI entrypoints."""
    import io
    from lib.opencode_installer import (
        InstallOpenCodeScript,
        install_opencode,
        main as installer_main,
        merge_opencode_config,
        resolve_opencode_install_paths,
        uninstall_opencode,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      # Missing adapter source raises FileNotFoundError
      empty_src = os.path.join(tmpdir, "empty_src")
      os.makedirs(empty_src, exist_ok=True)
      with self.assertRaises(FileNotFoundError):
        install_opencode(empty_src, home_dir=os.path.join(tmpdir, "h1"))

      # Malformed opencode.json fails BEFORE writing any files (NBO-2)
      bad_home = os.path.join(tmpdir, "bad_home")
      bad_paths = resolve_opencode_install_paths(home_dir=bad_home)
      os.makedirs(bad_paths.config_dir, exist_ok=True)
      with open(bad_paths.opencode_json_path, "w", encoding="utf-8") as fh:
        fh.write("{not valid json")
      with self.assertRaises(json.JSONDecodeError):
        install_opencode(REPO_ROOT, home_dir=bad_home)
      self.assertFalse(os.path.exists(bad_paths.plugin_file_path))
      self.assertFalse(os.path.exists(bad_paths.runtime_dir))

      # Non-object opencode.json fails BEFORE writing any files (NBO-2)
      with open(bad_paths.opencode_json_path, "w", encoding="utf-8") as fh:
        fh.write("[]\n")
      with self.assertRaises(ValueError):
        install_opencode(REPO_ROOT, home_dir=bad_home)
      self.assertFalse(os.path.exists(bad_paths.plugin_file_path))

      # Scalar permission string is preserved untouched (NBO-2)
      merged_scalar = merge_opencode_config(
          {"permission": "allow"}, bad_paths
      )
      self.assertEqual(merged_scalar["permission"], "allow")

      # Symlinked destination dirs are unlinked safely on install and uninstall (NBO-2)
      sym_home = os.path.join(tmpdir, "sym_home")
      sym_paths = resolve_opencode_install_paths(home_dir=sym_home)
      dummy_target = os.path.join(tmpdir, "dummy_target")
      os.makedirs(dummy_target, exist_ok=True)
      os.makedirs(sym_paths.skills_dir, exist_ok=True)
      os.makedirs(sym_paths.plugin_data_dir, exist_ok=True)
      os.symlink(dummy_target, sym_paths.skill_dir)
      os.symlink(dummy_target, sym_paths.runtime_dir)
      install_opencode(REPO_ROOT, home_dir=sym_home)
      self.assertTrue(os.path.isdir(sym_paths.skill_dir))
      self.assertFalse(os.path.islink(sym_paths.skill_dir))
      self.assertTrue(os.path.isdir(dummy_target))

      # Symlink on uninstall is also unlinked safely
      shutil.rmtree(sym_paths.skill_dir)
      os.symlink(dummy_target, sym_paths.skill_dir)
      uninstall_opencode(home_dir=sym_home)
      self.assertFalse(os.path.lexists(sym_paths.skill_dir))
      self.assertTrue(os.path.isdir(dummy_target))

      # InstallOpenCodeScript and main() CLI execution
      cli_home = os.path.join(tmpdir, "cli_home")
      out_buf = io.StringIO()
      rc = InstallOpenCodeScript().execute(
          args=["install", "--source-root", REPO_ROOT, "--home-dir", cli_home],
          stdout=out_buf,
      )
      self.assertEqual(rc, 0)
      self.assertIn("Installed Makeflow for OpenCode", out_buf.getvalue())
      self.assertEqual(
          installer_main(["uninstall", "--home-dir", cli_home]), 0
      )

      # NBO-5: install.sh rejects stray --project, empty --project=, and skips clone on remote --uninstall-opencode --dry-run
      empty_cwd = os.path.join(tmpdir, "empty_cwd")
      os.makedirs(empty_cwd, exist_ok=True)
      stray = subprocess.run(
          ["bash", os.path.join(REPO_ROOT, "install.sh"), "--project", empty_cwd],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertNotEqual(stray.returncode, 0)
      empty_proj = subprocess.run(
          ["bash", os.path.join(REPO_ROOT, "install.sh"), "--opencode", "--project="],
          cwd=REPO_ROOT,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertNotEqual(empty_proj.returncode, 0)

      # Remote --uninstall-opencode --dry-run succeeds without git on PATH
      bin_dir = os.path.join(tmpdir, "no_git_bin")
      os.makedirs(bin_dir, exist_ok=True)
      for tool in ("bash", "sh", "make", "mktemp", "rm"):
        resolved = shutil.which(tool)
        if resolved:
          os.symlink(resolved, os.path.join(bin_dir, tool))
      dry_remote_uninst = subprocess.run(
          [
              "bash",
              os.path.join(REPO_ROOT, "install.sh"),
              "--uninstall-opencode",
              "--dry-run",
          ],
          cwd=empty_cwd,
          env={"HOME": cli_home, "PATH": bin_dir},
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          dry_remote_uninst.returncode,
          0,
          f"Remote dry-run uninstall should not invoke git:\n{dry_remote_uninst.stderr}",
      )

  def test_uninstall_validates_opencode_json_before_removing_files_and_docstrings_cover_readonly(
      self,
  ) -> None:
    """Round 2 NBO-1 & NBO-2: uninstall_opencode validates opencode.json before unlinking, and evaluate_tool_call documents readOnly/checkOnly."""
    from lib.opencode_installer import (
        install_opencode,
        resolve_opencode_install_paths,
        uninstall_opencode,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      fake_home = os.path.join(tmpdir, "home")
      install_opencode(REPO_ROOT, home_dir=fake_home)
      paths = resolve_opencode_install_paths(home_dir=fake_home)

      # Corrupt opencode.json and verify uninstall fails BEFORE unlinking files
      with open(paths.opencode_json_path, "w", encoding="utf-8") as fh:
        fh.write("{corrupt json")
      with self.assertRaises(json.JSONDecodeError):
        uninstall_opencode(home_dir=fake_home)
      self.assertTrue(os.path.isfile(paths.plugin_file_path))
      self.assertTrue(os.path.isdir(paths.runtime_dir))
      self.assertTrue(os.path.isdir(paths.skill_dir))

      # Non-object opencode.json also fails BEFORE unlinking files
      with open(paths.opencode_json_path, "w", encoding="utf-8") as fh:
        fh.write("[]\n")
      with self.assertRaises(ValueError):
        uninstall_opencode(home_dir=fake_home)
      self.assertTrue(os.path.isfile(paths.plugin_file_path))

    doc = evaluate_tool_call.__doc__ or ""
    self.assertIn("readOnly", doc)
    self.assertIn("checkOnly", doc)


if __name__ == "__main__":
  unittest.main()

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

  def test_subagent_airlock_tracks_opencode_v2_subagent_and_blocks_shell(
      self,
  ) -> None:
    """OpenCode v2 subagent tool locks concurrent supervisor shell calls until wakeup (GH-921)."""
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
              "conversationId": "oc-v2-session-1",
              "transcriptPath": transcript_path,
              "toolCall": {
                  "name": "subagent",
                  "args": {
                      "agent": "adversarial-critic",
                      "prompt": "Audit diff",
                      "description": "Six-pillar review",
                  },
              },
          },
          state_dir,
      )
      self.assertTrue(ok, reason)

      blocked, block_reason = evaluate_subagent_airlock(
          {
              "conversationId": "oc-v2-session-1",
              "transcriptPath": transcript_path,
              "toolCall": {
                  "name": "shell",
                  "args": {"command": "git status"},
              },
          },
          state_dir,
      )
      self.assertFalse(blocked)
      self.assertIn("SCAR-PROC-0095", block_reason)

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
              "conversationId": "oc-v2-session-1",
              "transcriptPath": transcript_path,
              "toolCall": {
                  "name": "shell",
                  "args": {"command": "git status"},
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
  """End-to-end Node.js tests for adapters/opencode/plugins/makeflow/ (GH-480, GH-925)."""

  PLUGIN_DIR = os.path.join(
      REPO_ROOT, "adapters", "opencode", "plugins", "makeflow"
  )
  PLUGIN_PATH = os.path.join(PLUGIN_DIR, "index.js")
  TUI_PLUGIN_PATH = os.path.join(PLUGIN_DIR, "tui.js")
  RPC_PATH = os.path.join(PLUGIN_DIR, "rpc.js")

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
    """OpenCode v2 plugin denies destructive Git, prod DB, and same-turn T20->T30, then allows after prompt admission (GH-921)."""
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

function createMockV2Context(wsDir) {{
  const hooks = {{
    tool: new Map(),
    session: new Map(),
    permission: new Map(),
  }};
  const queue = [];
  let waitingResolve = null;
  let subscribedTypes = null;
  let aborted = false;

  async function pushEvent(ev) {{
    if (aborted) return;
    queue.push(ev);
    if (waitingResolve) {{
      const resolve = waitingResolve;
      waitingResolve = null;
      resolve();
    }}
    await new Promise((r) => setImmediate(r));
  }}

  const ctx = {{
    location: {{
      directory: wsDir,
      project: {{ id: "proj-test", directory: wsDir, canonical: wsDir }},
    }},
    worktree: {{ list: async () => [] }},
    tool: {{
      async hook(name, cb) {{
        hooks.tool.set(name, cb);
        return {{ async dispose() {{ hooks.tool.delete(name); }} }};
      }},
    }},
    session: {{
      async hook(name, cb) {{
        hooks.session.set(name, cb);
        return {{ async dispose() {{ hooks.session.delete(name); }} }};
      }},
    }},
    permission: {{
      async hook(name, cb) {{
        hooks.permission.set(name, cb);
        return {{ async dispose() {{ hooks.permission.delete(name); }} }};
      }},
    }},
    event: {{
      subscribe(opts = {{}}) {{
        subscribedTypes = opts.types || null;
        const signal = opts.signal;
        if (signal) {{
          signal.addEventListener("abort", () => {{
            aborted = true;
            if (waitingResolve) {{
              const resolve = waitingResolve;
              waitingResolve = null;
              resolve();
            }}
          }}, {{ once: true }});
        }}
        return {{
          [Symbol.asyncIterator]() {{
            return {{
              async next() {{
                while (queue.length === 0) {{
                  if (aborted) return {{ value: undefined, done: true }};
                  await new Promise((resolve) => {{ waitingResolve = resolve; }});
                }}
                return {{ value: queue.shift(), done: false }};
              }},
            }};
          }},
        }};
      }},
    }},
  }};
  return {{ ctx, hooks, pushEvent, isAborted: () => aborted, getSubscribedTypes: () => subscribedTypes }};
}}

const mod = await import(pathToFileURL({json.dumps(self.PLUGIN_PATH)}).href);
assert.equal(typeof mod.default, "object", "OpenCode v2 requires default export object");
assert.equal(mod.default.id, "makeflow", "OpenCode v2 requires string id");
assert.equal(typeof mod.default.setup, "function", "OpenCode v2 requires setup(ctx)");
assert.equal(mod.MakeflowPlugin, mod.default, "named MakeflowPlugin aliases default export");

const mock = createMockV2Context({json.dumps(ws_dir)});
const cleanup = await mod.default.setup(mock.ctx);
assert.equal(typeof cleanup, "function", "setup(ctx) should return cleanup callback");

const onContext = mock.hooks.session.get("context");
const onPrompt = mock.hooks.session.get("prompt");
const onCompaction = mock.hooks.session.get("compaction");
const onBefore = mock.hooks.tool.get("execute.before");
const onAfter = mock.hooks.tool.get("execute.after");
const onPerm = mock.hooks.permission.get("evaluate");
assert.ok(onContext && onPrompt && onCompaction && onBefore && onAfter && onPerm, "expected all V2 hooks registered");

// 1. Session context hook injects Makeflow state once as SystemPart objects
const ctxEv1 = {{ sessionID: "sess-1", system: [], messages: [], options: {{}}, agent: "build", tools: {{}} }};
await onContext(ctxEv1);
assert.ok(
  ctxEv1.system.some((part) => part && part.type === "text" && part.text.includes("Makefile Workflow")),
  "expected session_start SystemPart injection"
);
const ctxEv2 = {{ sessionID: "sess-1", system: [], messages: [], options: {{}}, agent: "build", tools: {{}} }};
await onContext(ctxEv2);
assert.equal(ctxEv2.system.length, 0, "session_start should inject once per session");

// 2. Destructive Git command via V2 shell tool is blocked
await assert.rejects(
  () => onBefore({{
    tool: "shell",
    sessionID: "sess-1",
    id: "c1",
    input: {{ command: "git push --force origin main" }},
  }}),
  /force-push/i
);

// 3. Production database command via V2 shell tool is blocked
await assert.rejects(
  () => onBefore({{
    tool: "shell",
    sessionID: "sess-1",
    id: "c2",
    input: {{ command: "psql prod_billing -c 'DROP TABLE users;'" }},
  }}),
  /prod_billing/i
);

// 4. Enter pause gate T20 and verify same-turn T20->T30 is denied (with prompt messageID dedup)
await onPrompt({{ sessionID: "sess-1", messageID: "m1", prompt: {{ text: "Create plan" }}, delivery: "steer" }});
await onPrompt({{ sessionID: "sess-1", messageID: "m1", prompt: {{ text: "Create plan" }}, delivery: "steer" }});
await onBefore({{
  tool: "makeflow_workflow_advance_target",
  sessionID: "sess-1",
  id: "c3",
  input: {{ currentTarget: "T15", nextTarget: "T20", workspaceDir: {json.dumps(ws_dir)} }},
}});
await assert.rejects(
  () => onBefore({{
    tool: "makeflow_workflow_advance_target",
    sessionID: "sess-1",
    id: "c4",
    input: {{ currentTarget: "T20", nextTarget: "T30", evidence: {{ humanPlanApproved: true }}, workspaceDir: {json.dumps(ws_dir)} }},
  }}),
  /SCAR-PROC-0102/
);

// 5. After human prompt admission turn, T20->T30 is allowed
await onPrompt({{ sessionID: "sess-1", messageID: "m2", prompt: {{ text: "Plan approved. Proceed." }}, delivery: "steer" }});
await onBefore({{
  tool: "makeflow_workflow_advance_target",
  sessionID: "sess-1",
  id: "c5",
  input: {{ currentTarget: "T20", nextTarget: "T30", evidence: {{ humanPlanApproved: true }}, workspaceDir: {json.dumps(ws_dir)} }},
}});

// 6. permission evaluate hook maps force_ask -> ask and deny -> deny with event.message
const askEv = {{
  sessionID: "sess-1",
  action: "shell",
  resources: ["git rebase origin/main"],
  metadata: {{ command: "git rebase origin/main" }},
  effect: "allow",
}};
await onPerm(askEv);
assert.equal(askEv.effect, "ask");
assert.ok(typeof askEv.message === "string" && askEv.message.length > 0, "expected permission message on ask");

const denyEv = {{
  sessionID: "sess-1",
  action: "shell",
  resources: ["git push --force origin main"],
  metadata: {{ command: "git push --force origin main" }},
  effect: "allow",
}};
await onPerm(denyEv);
assert.equal(denyEv.effect, "deny");
assert.ok(typeof denyEv.message === "string" && denyEv.message.length > 0, "expected permission message on deny");

// 7. Compaction hook appends CHECKPOINT and injects pre_invocation reload into event.system
const compactEv = {{ sessionID: "sess-1", system: [], messages: [], options: {{}}, agent: "build", tools: {{}} }};
await onCompaction(compactEv);
assert.ok(
  compactEv.system.some((part) => part && part.type === "text" && part.text.includes("context compaction")),
  "expected pre_invocation compaction reload in event.system"
);

// 8. V2 subagent tool airlock blocks concurrent supervisor shell/read until background child finishes
await onBefore({{
  tool: "subagent",
  sessionID: "sess-1",
  id: "c6",
  input: {{ agent: "adversarial-critic", prompt: "Audit diff", description: "Review" }},
}});
await assert.rejects(
  () => onBefore({{
    tool: "shell",
    sessionID: "sess-1",
    id: "c7",
    input: {{ command: "git status" }},
  }}),
  /SCAR-PROC-0095/
);
// Background child session returned by execute.after keeps airlock active until session.execution.succeeded
await onAfter({{
  tool: "subagent",
  sessionID: "sess-1",
  id: "c6",
  input: {{ agent: "adversarial-critic" }},
  status: "completed",
  result: {{ output: {{ sessionID: "child-sess-1" }}, content: "Started child-sess-1" }},
}});
await assert.rejects(
  () => onBefore({{
    tool: "read",
    sessionID: "sess-1",
    id: "c7b",
    input: {{ filePath: {json.dumps(os.path.join(ws_dir, "README.md"))} }},
  }}),
  /SCAR-PROC-0095/
);
await mock.pushEvent({{
  type: "session.execution.succeeded",
  data: {{ sessionID: "child-sess-1" }},
}});
await onBefore({{
  tool: "read",
  sessionID: "sess-1",
  id: "c8",
  input: {{ filePath: {json.dumps(os.path.join(ws_dir, "README.md"))} }},
}});

// 9. Synchronous subagent completion (no child sessionID in result) releases immediately on execute.after
await onBefore({{
  tool: "subagent",
  sessionID: "sess-1",
  id: "c9",
  input: {{ agent: "archaeology-worker" }},
}});
await onAfter({{
  tool: "subagent",
  sessionID: "sess-1",
  id: "c9",
  input: {{ agent: "archaeology-worker" }},
  status: "completed",
  result: {{ content: "Done" }},
}});
await onBefore({{
  tool: "shell",
  sessionID: "sess-1",
  id: "c10",
  input: {{ command: "git status" }},
}});

// 10. BLOCKER-1: child finishes BEFORE execute.after runs -> no deadlock
await onBefore({{
  tool: "subagent",
  sessionID: "sess-1",
  id: "c11",
  input: {{ agent: "tdd-worker" }},
}});
await mock.pushEvent({{
  type: "session.execution.succeeded",
  data: {{ sessionID: "child-fast-1" }},
}});
await onAfter({{
  tool: "subagent",
  sessionID: "sess-1",
  id: "c11",
  input: {{ agent: "tdd-worker" }},
  status: "completed",
  result: {{ output: {{ sessionID: "child-fast-1" }} }},
}});
await onBefore({{
  tool: "shell",
  sessionID: "sess-1",
  id: "c12",
  input: {{ command: "git status" }},
}});

// 11. BLOCKER-1: parent sessionID echo in result -> releases immediately
await onBefore({{
  tool: "subagent",
  sessionID: "sess-1",
  id: "c13",
  input: {{ agent: "triage-worker" }},
}});
await onAfter({{
  tool: "subagent",
  sessionID: "sess-1",
  id: "c13",
  input: {{ agent: "triage-worker" }},
  status: "completed",
  result: {{ output: {{ sessionID: "sess-1" }} }},
}});
await onBefore({{
  tool: "shell",
  sessionID: "sess-1",
  id: "c14",
  input: {{ command: "git status" }},
}});

// 12. NBO-3: multi-resource permission evaluate inspects later resources (deny beats ask)
const multiDenyEv = {{
  sessionID: "sess-1",
  action: "shell",
  resources: ["git status", "git rebase origin/main", "git push --force origin main"],
  metadata: {{}},
  effect: "allow",
}};
await onPerm(multiDenyEv);
assert.equal(multiDenyEv.effect, "deny", "expected deny from later resource");

const multiAskEv = {{
  sessionID: "sess-1",
  action: "shell",
  resources: ["git status", "git rebase origin/main"],
  metadata: {{}},
  effect: "allow",
}};
await onPerm(multiAskEv);
assert.equal(multiAskEv.effect, "ask", "expected ask from later resource");

// 13. BLOCKER-2: cleanup aborts stream and disposes all registered hook handles
await cleanup();
assert.equal(mock.isAborted(), true, "cleanup should abort event subscription");
assert.equal(mock.hooks.tool.size, 0, "cleanup should dispose tool hooks");
assert.equal(mock.hooks.session.size, 0, "cleanup should dispose session hooks");
assert.equal(mock.hooks.permission.size, 0, "cleanup should dispose permission hooks");

// 14. BLOCKER-2: partial setup failure disposes prior hooks and never subscribes
const disposedOnFail = [];
let subscribeCalledOnFail = false;
const failCtx = {{
  location: {{ directory: {json.dumps(ws_dir)} }},
  session: {{
    async hook(name) {{
      return {{ async dispose() {{ disposedOnFail.push("session:" + name); }} }};
    }},
  }},
  tool: {{
    async hook(name) {{
      return {{ async dispose() {{ disposedOnFail.push("tool:" + name); }} }};
    }},
  }},
  permission: {{
    async hook() {{
      throw new Error("permission hook registration boom");
    }},
  }},
  event: {{
    subscribe() {{
      subscribeCalledOnFail = true;
      return (async function* () {{}})();
    }},
  }},
}};
await assert.rejects(() => mod.default.setup(failCtx), /permission hook registration boom/);
assert.equal(subscribeCalledOnFail, false, "event.subscribe must not start before hooks register");
assert.equal(disposedOnFail.length, 6, "all 6 earlier hooks must be disposed on partial setup failure");

// 15. BLOCKER-1: dropped event stream releases active child airlock cleanly via finally
const dropHooks = {{ tool: new Map(), session: new Map(), permission: new Map() }};
let triggerDrop = null;
const dropCtx = {{
  location: {{ directory: {json.dumps(ws_dir)} }},
  session: {{ async hook(n, cb) {{ dropHooks.session.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  tool: {{ async hook(n, cb) {{ dropHooks.tool.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  permission: {{ async hook(n, cb) {{ dropHooks.permission.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  event: {{
    subscribe() {{
      return {{
        [Symbol.asyncIterator]() {{
          return {{
            async next() {{
              await new Promise((resolve) => {{ triggerDrop = resolve; }});
              const err = new Error("stream dropped");
              err.code = "ECONNRESET";
              throw err;
            }},
          }};
        }},
      }};
    }},
  }},
}};
const dropCleanup = await mod.default.setup(dropCtx);
await dropHooks.tool.get("execute.before")({{
  tool: "subagent",
  sessionID: "sess-drop",
  id: "d1",
  input: {{ agent: "adversarial-critic" }},
}});
await dropHooks.tool.get("execute.after")({{
  tool: "subagent",
  sessionID: "sess-drop",
  id: "d1",
  input: {{ agent: "adversarial-critic" }},
  status: "completed",
  result: {{ output: {{ sessionID: "child-drop-1" }} }},
}});
triggerDrop();
await new Promise((r) => setImmediate(r));
await dropHooks.tool.get("execute.before")({{
  tool: "shell",
  sessionID: "sess-drop",
  id: "d2",
  input: {{ command: "git status" }},
}});
await dropCleanup();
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
    """Node harness proves V2 assistant prose flush, permission evaluate read-only, chained question + T90, and UID transcript dir (GH-921)."""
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
              ticket_id="GH-921",
              branch="fix/921-opencode-v2-migration",
              status="ACTIVE",
          )
      )

      harness = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {{ pathToFileURL }} from "node:url";

function createMockV2Context(wsDir) {{
  const hooks = {{ tool: new Map(), session: new Map(), permission: new Map() }};
  const queue = [];
  let waitingResolve = null;
  let aborted = false;

  async function pushEvent(ev) {{
    if (aborted) return;
    queue.push(ev);
    if (waitingResolve) {{
      const resolve = waitingResolve;
      waitingResolve = null;
      resolve();
    }}
    await new Promise((r) => setImmediate(r));
  }}

  const ctx = {{
    location: {{
      directory: wsDir,
      project: {{ id: "proj-r2", directory: wsDir, canonical: wsDir }},
    }},
    tool: {{
      async hook(name, cb) {{ hooks.tool.set(name, cb); return {{ async dispose() {{}} }}; }},
    }},
    session: {{
      async hook(name, cb) {{ hooks.session.set(name, cb); return {{ async dispose() {{}} }}; }},
    }},
    permission: {{
      async hook(name, cb) {{ hooks.permission.set(name, cb); return {{ async dispose() {{}} }}; }},
    }},
    event: {{
      subscribe(opts = {{}}) {{
        if (opts.signal) {{
          opts.signal.addEventListener("abort", () => {{
            aborted = true;
            if (waitingResolve) {{
              const resolve = waitingResolve;
              waitingResolve = null;
              resolve();
            }}
          }}, {{ once: true }});
        }}
        return {{
          [Symbol.asyncIterator]() {{
            return {{
              async next() {{
                while (queue.length === 0) {{
                  if (aborted) return {{ value: undefined, done: true }};
                  await new Promise((resolve) => {{ waitingResolve = resolve; }});
                }}
                return {{ value: queue.shift(), done: false }};
              }},
            }};
          }},
        }};
      }},
    }},
  }};
  return {{ ctx, hooks, pushEvent }};
}}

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

const mock = createMockV2Context({json.dumps(ws_dir)});
const cleanup = await mod.default.setup(mock.ctx);
const onPrompt = mock.hooks.session.get("prompt");
const onBefore = mock.hooks.tool.get("execute.before");
const onAfter = mock.hooks.tool.get("execute.after");
const onPerm = mock.hooks.permission.get("evaluate");
const gateEntryPath = path.join({json.dumps(state_dir)}, "gate_entry.json");

// BLOCKER-2: permission evaluate on T15 -> T20 does NOT create gate_entry.json
const permEv = {{
  sessionID: "sess-r2",
  action: "shell",
  resources: ["make -f .workflow/state/Makefile approved-plan"],
  metadata: {{ command: "make -f .workflow/state/Makefile approved-plan" }},
  effect: "allow",
}};
await onPerm(permEv);
assert.equal(fs.existsSync(gateEntryPath), false, "permission evaluate must not mutate gate_entry.json");

// BLOCKER-1 + NBO-2: question without assistant prose is denied, including user-role / seenPromptId content updates
await onPrompt({{ sessionID: "sess-r2", messageID: "u1", prompt: {{ text: "Start discovery" }}, delivery: "steer" }});
await mock.pushEvent({{
  type: "session.message.content.updated",
  data: {{ sessionID: "sess-r2", messageID: "u1", content: [{{ type: "text", text: "Prompt echo should be ignored" }}] }},
}});
await mock.pushEvent({{
  type: "session.message.content.updated",
  data: {{ sessionID: "sess-r2", messageID: "u-other", role: "user", content: [{{ type: "text", text: "User role update should be ignored" }}] }},
}});
await assert.rejects(
  () => onBefore({{
    tool: "question",
    sessionID: "sess-r2",
    id: "q0",
    input: {{ questions: [{{ question: "Mode?", options: [{{ label: "adaptive", description: "Adaptive" }}] }}] }},
  }}),
  /ASK_QUESTION_WITHOUT_CHAT_CONTEXT/
);

// BLOCKER-1 + BLOCKER-3: V2 session.text.ended unlocks question #1 and chained question #2
await mock.pushEvent({{
  type: "session.text.ended",
  data: {{
    sessionID: "sess-r2",
    assistantMessageID: "a1",
    ordinal: 0,
    text: "Choose your BDD mode: adaptive or planning_only.",
  }},
}});
await onBefore({{
  tool: "question",
  sessionID: "sess-r2",
  id: "q1",
  input: {{ questions: [{{ question: "Mode?", options: [{{ label: "adaptive", description: "Adaptive" }}] }}] }},
}});
await onAfter({{
  tool: "question",
  sessionID: "sess-r2",
  id: "q1",
  input: {{}},
  status: "completed",
  result: {{ content: [{{ type: "text", text: "Selected: adaptive" }}] }},
}});
await onBefore({{
  tool: "question",
  sessionID: "sess-r2",
  id: "q2",
  input: {{ questions: [{{ question: "Save choice?", options: [{{ label: "Save", description: "Save" }}] }}] }},
}});
await onAfter({{
  tool: "question",
  sessionID: "sess-r2",
  id: "q2",
  input: {{}},
  status: "completed",
  result: {{ content: "Selected: Save" }},
}});

// BLOCKER-1: T42 -> T30 succeeds when assistant Blocker Digest arrives via session.text.ended
await onBefore({{
  tool: "makeflow_workflow_advance_target",
  sessionID: "sess-r2",
  id: "t42-enter",
  input: {{ currentTarget: "T40", nextTarget: "T42", evidence: {{ blockersCount: 1 }}, workspaceDir: {json.dumps(ws_dir)} }},
}});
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
await mock.pushEvent({{
  type: "session.text.ended",
  data: {{ sessionID: "sess-r2", assistantMessageID: "a2", ordinal: 0, text: t42Digest }},
}});
await onPrompt({{ sessionID: "sess-r2", messageID: "u2", prompt: {{ text: "Proceed with remediation." }}, delivery: "steer" }});
await onBefore({{
  tool: "makeflow_workflow_advance_target",
  sessionID: "sess-r2",
  id: "t42-exit",
  input: {{ currentTarget: "T42", nextTarget: "T30", evidence: {{ humanBlockerTriageApproved: true }}, workspaceDir: {json.dumps(ws_dir)} }},
}});

// BLOCKER-1 + BLOCKER-2: T45 -> T50 via session.text.ended and permission evaluate preserves gate_entry.json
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
await onBefore({{
  tool: "makeflow_workflow_advance_target",
  sessionID: "sess-r2",
  id: "t45-enter",
  input: {{ currentTarget: "T40", nextTarget: "T45", evidence: {{ blockersCount: 0 }}, workspaceDir: {json.dumps(ws_dir)} }},
}});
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
await mock.pushEvent({{
  type: "session.text.ended",
  data: {{ sessionID: "sess-r2", assistantMessageID: "a3", ordinal: 0, text: t45Summary }},
}});
await onPrompt({{ sessionID: "sess-r2", messageID: "u3", prompt: {{ text: "Review approved." }}, delivery: "steer" }});

const gateBeforePerm = fs.readFileSync(gateEntryPath, "utf8");
const permT45 = {{
  sessionID: "sess-r2",
  action: "shell",
  resources: ["make -f .workflow/state/Makefile commit APPROVED=1"],
  metadata: {{ command: "make -f .workflow/state/Makefile commit APPROVED=1" }},
  effect: "allow",
}};
await onPerm(permT45);
assert.equal(fs.readFileSync(gateEntryPath, "utf8"), gateBeforePerm, "permission evaluate must preserve T45 gate_entry.json");
await onBefore({{
  tool: "makeflow_workflow_advance_target",
  sessionID: "sess-r2",
  id: "t45-exit",
  input: {{ currentTarget: "T45", nextTarget: "T50", evidence: {{ humanReviewApproved: true }}, workspaceDir: {json.dumps(ws_dir)} }},
}});

// BLOCKER-3: Target 90 question release prompt unlocks make finish via V2 shell tool
await onBefore({{
  tool: "makeflow_workflow_advance_target",
  sessionID: "sess-r2",
  id: "t90-enter",
  input: {{ currentTarget: "T80", nextTarget: "T90", workspaceDir: {json.dumps(ws_dir)} }},
}});
await assert.rejects(
  () => onBefore({{
    tool: "shell",
    sessionID: "sess-r2",
    id: "t90-finish-blocked",
    input: {{ command: "make -f .workflow/state/Makefile finish" }},
  }}),
  /RELEASE_PROMPT/i
);
await mock.pushEvent({{
  type: "session.text.ended",
  data: {{
    sessionID: "sess-r2",
    assistantMessageID: "a4",
    ordinal: 0,
    text: "Choose release: Keep Unreleased, Patch, Minor, or Major.",
  }},
}});
await onBefore({{
  tool: "question",
  sessionID: "sess-r2",
  id: "q-rel",
  input: {{ questions: [{{ question: "Release?", options: [{{ label: "Keep Unreleased", description: "Stay unreleased" }}, {{ label: "Patch", description: "Patch bump" }}] }}] }},
}});
await onAfter({{
  tool: "question",
  sessionID: "sess-r2",
  id: "q-rel",
  input: {{}},
  status: "completed",
  result: {{ content: [{{ type: "text", text: "Selected: Keep Unreleased" }}] }},
}});
await onBefore({{
  tool: "shell",
  sessionID: "sess-r2",
  id: "t90-finish-ok",
  input: {{ command: "make -f .workflow/state/Makefile finish" }},
}});

await cleanup();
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

  def test_plugin_stop_alerts_subagent_isolation_synthetic_continue_and_valid_events(
      self,
  ) -> None:
    """Server plugin wires stop_guard.py, protects supervisorConversationId, tracks fullyIdle, emits RPC alerts, and removes invalid events (GH-925)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "repo")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      transcript_dir = os.path.join(tmpdir, "transcripts")
      os.makedirs(state_dir, exist_ok=True)
      os.makedirs(transcript_dir, exist_ok=True)

      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T90",
              target_name="finish",
              previous_target="T80",
              ticket_id="GH-925",
              branch="fix/925-opencode-v2-alerts-and-titles",
              status="ACTIVE",
          )
      )

      # Part 1: Real pre_tool_guard.py and stop_guard.py integration
      harness_real = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {{ pathToFileURL }} from "node:url";

const mod = await import(pathToFileURL({json.dumps(self.PLUGIN_PATH)}).href);
assert.equal(
  mod.SUBSCRIBED_EVENT_TYPES.includes("session.message.content.updated"),
  false,
  "Invalid event session.message.content.updated must be removed"
);
assert.ok(mod.SUBSCRIBED_EVENT_TYPES.includes("session.text.ended"));
assert.ok(mod.SUBSCRIBED_EVENT_TYPES.includes("session.execution.succeeded"));
assert.ok(mod.SUBSCRIBED_EVENT_TYPES.includes("session.execution.failed"));
assert.ok(mod.SUBSCRIBED_EVENT_TYPES.includes("session.execution.interrupted"));

const hooks = {{ tool: new Map(), session: new Map(), permission: new Map() }};
const queue = [];
let waitingResolve = null;
let aborted = false;
const syntheticCalls = [];
const sessions = new Map([
  ["sup-1", {{ id: "sup-1", parentID: null }}],
  ["child-critic", {{ id: "child-critic", parentID: "sup-1" }}],
]);

async function pushEvent(ev) {{
  queue.push(ev);
  if (waitingResolve) {{
    const r = waitingResolve;
    waitingResolve = null;
    r();
  }}
  await new Promise((r) => setTimeout(r, 30));
}}

const ctx = {{
  location: {{ directory: {json.dumps(ws_dir)} }},
  tool: {{ async hook(n, cb) {{ hooks.tool.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  session: {{
    async hook(n, cb) {{ hooks.session.set(n, cb); return {{ async dispose() {{}} }}; }},
    async get({{ sessionID }}) {{ return sessions.get(sessionID) || {{ id: sessionID }}; }},
    async synthetic(input) {{ syntheticCalls.push(input); return {{ id: "syn-1" }}; }},
  }},
  permission: {{ async hook(n, cb) {{ hooks.permission.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  event: {{
    subscribe(opts = {{}}) {{
      if (opts.signal) {{
        opts.signal.addEventListener("abort", () => {{
          aborted = true;
          if (waitingResolve) {{ const r = waitingResolve; waitingResolve = null; r(); }}
        }}, {{ once: true }});
      }}
      return {{
        [Symbol.asyncIterator]() {{
          return {{
            async next() {{
              while (queue.length === 0) {{
                if (aborted) return {{ value: undefined, done: true }};
                await new Promise((resolve) => {{ waitingResolve = resolve; }});
              }}
              return {{ value: queue.shift(), done: false }};
            }},
          }};
        }},
      }};
    }},
  }},
}};

const cleanup = await mod.MakeflowPlugin.setup(ctx);
const onPrompt = hooks.session.get("prompt");
const onBefore = hooks.tool.get("execute.before");
const onAfter = hooks.tool.get("execute.after");

// 1. Supervisor prompt + tool sets supervisorConversationId="sup-1"
await onPrompt({{ sessionID: "sup-1", messageID: "u1", prompt: {{ text: "Finish GH-925" }} }});
await onBefore({{ tool: "shell", sessionID: "sup-1", id: "c1", input: {{ command: "git status" }} }});
const activePath = path.join({json.dumps(state_dir)}, "active_target.json");
let stateData = JSON.parse(fs.readFileSync(activePath, "utf8"));
assert.equal(stateData.supervisorConversationId, "sup-1");

// 2. Child subagent prompt + tool must NOT hijack supervisorConversationId or write USER_EXPLICIT
await onPrompt({{ sessionID: "child-critic", messageID: "u-child", prompt: {{ text: "Run Six Pillars" }} }});
await onBefore({{ tool: "shell", sessionID: "child-critic", id: "c-child", input: {{ command: "git diff" }} }});
stateData = JSON.parse(fs.readFileSync(activePath, "utf8"));
assert.equal(
  stateData.supervisorConversationId,
  "sup-1",
  "Child subagent must never overwrite supervisorConversationId"
);
const childTranscript = fs.readFileSync(
  path.join({json.dumps(transcript_dir)}, "child-critic.jsonl"),
  "utf8"
);
assert.equal(childTranscript.includes("USER_EXPLICIT"), false, "Child prompt must not write USER_EXPLICIT");

// 3. Child ends -> no synthetic continuation; supervisor emits plain-text T90 release prompt -> stop_guard continue -> ctx.session.synthetic once
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "child-critic" }} }});
assert.equal(syntheticCalls.length, 0);

await pushEvent({{
  type: "session.text.ended",
  data: {{
    sessionID: "sup-1",
    assistantMessageID: "a-t90",
    ordinal: 0,
    text: "Choose release bump: keep Unreleased, patch, minor, or major.",
  }},
}});
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "sup-1" }} }});
assert.equal(syntheticCalls.length, 1, "Stop continue should invoke ctx.session.synthetic once");
assert.equal(syntheticCalls[0].sessionID, "sup-1");
assert.match(syntheticCalls[0].text, /SCAR-HCI-0008/);

// Second stop on same turn passes continuationActive=true so stop_guard allows without looping
await pushEvent({{
  type: "session.text.ended",
  data: {{
    sessionID: "sup-1",
    assistantMessageID: "a-t90-2",
    ordinal: 0,
    text: "Choose release bump: keep Unreleased, patch, minor, or major.",
  }},
}});
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "sup-1" }} }});
assert.equal(syntheticCalls.length, 1, "continuationActive guard must prevent infinite continuation loops");

// 4. Round 2 BLOCKER-1: child runs prompt and finishes BEFORE execute.after -> SCAR-PROC-0095 airlock must release
sessions.set("child-fast-prompt-real", {{ id: "child-fast-prompt-real", parentID: "sup-1" }});
await onBefore({{ tool: "subagent", sessionID: "sup-1", id: "sub-fast-real", input: {{ agent: "adversarial-critic" }} }});
await onPrompt({{ sessionID: "child-fast-prompt-real", messageID: "u-child-fast", prompt: {{ text: "Fast audit" }} }});
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "child-fast-prompt-real" }} }});
await onAfter({{
  tool: "subagent",
  sessionID: "sup-1",
  id: "sub-fast-real",
  status: "completed",
  input: {{ agent: "adversarial-critic" }},
  result: {{ metadata: {{ childSessionID: "child-fast-prompt-real" }} }},
}});
await onBefore({{ tool: "shell", sessionID: "sup-1", id: "c-after-fast", input: {{ command: "git status" }} }});

await cleanup();
console.log("REAL_STOP_AND_SUBAGENT_OK");
"""
      proc_real = self._run_node_harness(
          harness_real,
          {
              "MAKEFLOW_PLUGIN_ROOT": REPO_ROOT,
              "MAKEFLOW_PYTHON": sys.executable,
              "MAKEFLOW_OPENCODE_TRANSCRIPT_DIR": transcript_dir,
              "MAKEFLOW_DISABLE_ALERTS": "1",
          },
      )
      self.assertEqual(
          proc_real.returncode,
          0,
          f"Real stop/subagent harness failed:\nSTDOUT:\n{proc_real.stdout}\nSTDERR:\n{proc_real.stderr}",
      )
      self.assertIn("REAL_STOP_AND_SUBAGENT_OK", proc_real.stdout)

      # Part 2: Recording stub hooks verifying exact payloads (fullyIdle, terminationReason, delegateFlash, isSubagent) and RPC alert emission
      stub_root = os.path.join(tmpdir, "stub_makeflow")
      stub_scripts = os.path.join(stub_root, "scripts")
      os.makedirs(stub_scripts, exist_ok=True)
      stub_log = os.path.join(tmpdir, "stub_calls.jsonl")

      with open(os.path.join(stub_scripts, "pre_tool_guard.py"), "w", encoding="utf-8") as fh:
        fh.write(
            "import json, sys\n"
            "p = json.loads(sys.stdin.read() or '{}')\n"
            f"open({stub_log!r}, 'a', encoding='utf-8').write(json.dumps({{'hook': 'pre', 'payload': p}}) + '\\n')\n"
            "tc = (p.get('toolCall') or {}).get('name', '')\n"
            "resp = {'decision': 'allow'}\n"
            "if p.get('includeAlertMeta') and tc == 'question':\n"
            "  resp['alertEvent'] = {'played': True, 'flash': True, 'pulses': 3, 'durationMs': 250, 'gapMs': 150, 'hook': 'PreToolUse', 'reason': 'spawned', 'ticketId': 'GH-925'}\n"
            "print(json.dumps(resp))\n"
        )
      with open(os.path.join(stub_scripts, "stop_guard.py"), "w", encoding="utf-8") as fh:
        fh.write(
            "import json, sys\n"
            "p = json.loads(sys.stdin.read() or '{}')\n"
            f"open({stub_log!r}, 'a', encoding='utf-8').write(json.dumps({{'hook': 'stop', 'payload': p}}) + '\\n')\n"
            "cid = str(p.get('conversationId') or '')\n"
            "if cid.startswith('cont-') and not p.get('continuationActive'):\n"
            "  print(json.dumps({'decision': 'continue', 'reason': 'Continue once'}))\n"
            "else:\n"
            "  flash = bool(p.get('fullyIdle') is True and p.get('terminationReason') in ('NO_TOOL_CALL', 'ERROR'))\n"
            "  resp = {'decision': 'allow', 'alertEvent': {'played': flash, 'flash': flash, 'pulses': 3, 'durationMs': 250, 'gapMs': 150, 'hook': 'Stop', 'reason': 'spawned' if flash else 'silent', 'ticketId': 'GH-925'}}\n"
            "  print(json.dumps(resp))\n"
        )
      with open(os.path.join(stub_scripts, "session_start.py"), "w", encoding="utf-8") as fh:
        fh.write(
            "import json, sys\n"
            "p = json.loads(sys.stdin.read() or '{}')\n"
            f"open({stub_log!r}, 'a', encoding='utf-8').write(json.dumps({{'hook': 'start', 'payload': p}}) + '\\n')\n"
            "print(json.dumps({'systemMessage': 'Makeflow injected'}))\n"
        )
      with open(os.path.join(stub_scripts, "pre_invocation.py"), "w", encoding="utf-8") as fh:
        fh.write(
            "import json, sys\n"
            "p = json.loads(sys.stdin.read() or '{}')\n"
            f"open({stub_log!r}, 'a', encoding='utf-8').write(json.dumps({{'hook': 'compact', 'payload': p}}) + '\\n')\n"
            "print(json.dumps({}))\n"
        )

      harness_stub = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import {{ pathToFileURL }} from "node:url";

const mod = await import(pathToFileURL({json.dumps(self.PLUGIN_PATH)}).href);
const hooks = {{ tool: new Map(), session: new Map(), permission: new Map() }};
const queue = [];
let waitingResolve = null;
let aborted = false;
const rpcEvents = [];
let runningJobs = [];
const sessions = new Map([
  ["sup-2", {{ id: "sup-2", parentID: null }}],
  ["child-explore", {{ id: "child-explore", parentID: "sup-2" }}],
]);

async function pushEvent(ev) {{
  queue.push(ev);
  if (waitingResolve) {{
    const r = waitingResolve;
    waitingResolve = null;
    r();
  }}
  await new Promise((r) => setTimeout(r, 30));
}}

const ctx = {{
  location: {{ directory: {json.dumps(ws_dir)} }},
  tool: {{ async hook(n, cb) {{ hooks.tool.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  session: {{
    async hook(n, cb) {{ hooks.session.set(n, cb); return {{ async dispose() {{}} }}; }},
    async get({{ sessionID }}) {{ return sessions.get(sessionID) || {{ id: sessionID }}; }},
  }},
  permission: {{ async hook(n, cb) {{ hooks.permission.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  rpc: {{
    async register(def, impl) {{
      return {{
        events: {{
          async emit(name, payload) {{ rpcEvents.push({{ name, payload }}); }},
        }},
        async dispose() {{}},
      }};
    }},
  }},
  experimental: {{
    job: {{
      async list() {{ return {{ data: runningJobs }}; }},
    }},
  }},
  event: {{
    subscribe(opts = {{}}) {{
      if (opts.signal) {{
        opts.signal.addEventListener("abort", () => {{
          aborted = true;
          if (waitingResolve) {{ const r = waitingResolve; waitingResolve = null; r(); }}
        }}, {{ once: true }});
      }}
      return {{
        [Symbol.asyncIterator]() {{
          return {{
            async next() {{
              while (queue.length === 0) {{
                if (aborted) return {{ value: undefined, done: true }};
                await new Promise((resolve) => {{ waitingResolve = resolve; }});
              }}
              return {{ value: queue.shift(), done: false }};
            }},
          }};
        }},
      }};
    }},
  }},
}};

const cleanup = await mod.MakeflowPlugin.setup(ctx);
const onBefore = hooks.tool.get("execute.before");
const onAfter = hooks.tool.get("execute.after");

// 1. PreToolUse question emits RPC alert event and passes delegateFlash + includeAlertMeta
await onBefore({{ tool: "question", sessionID: "sup-2", id: "q1", input: {{}} }});
assert.equal(rpcEvents.length, 1);
assert.equal(rpcEvents[0].name, "alert");
assert.equal(rpcEvents[0].payload.sessionID, "sup-2");
assert.equal(rpcEvents[0].payload.flash, true);
assert.equal(rpcEvents[0].payload.hook, "PreToolUse");

// 2. Non-phase subagent ('explore') marks parent non-idle until child ends
await onBefore({{ tool: "subagent", sessionID: "sup-2", id: "s1", input: {{ agent: "explore" }} }});
await onAfter({{ tool: "subagent", sessionID: "sup-2", id: "s1", status: "completed", input: {{ agent: "explore" }}, result: {{ metadata: {{ childSessionID: "child-explore" }} }} }});
await onBefore({{ tool: "read", sessionID: "child-explore", id: "r1", input: {{ filePath: "README.md" }} }});

await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "sup-2" }} }});
assert.equal(rpcEvents.length, 1, "Supervisor stop while non-phase child runs must set fullyIdle=false");

// Child finishes (silent)
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "child-explore" }} }});
assert.equal(rpcEvents.length, 1);

// 3. Active non-persistent background job keeps fullyIdle=false; persistent shell allows fullyIdle=true
runningJobs = [{{ kind: "shell", id: "j1", sessionID: "sup-2", status: "running", persistent: false }}];
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "sup-2" }} }});
assert.equal(rpcEvents.length, 1);

runningJobs = [{{ kind: "shell", id: "j2", sessionID: "sup-2", status: "running", persistent: true }}];
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "sup-2" }} }});
assert.equal(rpcEvents.length, 2);
assert.equal(rpcEvents[1].payload.hook, "Stop");
assert.equal(rpcEvents[1].payload.sessionID, "sup-2");

// 4. Failed maps to ERROR (emits alert), interrupted maps to USER_CANCELED (no alert)
runningJobs = [];
await pushEvent({{ type: "session.execution.failed", data: {{ sessionID: "sup-2" }} }});
assert.equal(rpcEvents.length, 3);
await pushEvent({{ type: "session.execution.interrupted", data: {{ sessionID: "sup-2" }} }});
assert.equal(rpcEvents.length, 3);

// 5. BLOCKER-2: Resuming a completed child session keeps airlock & fullyIdle=false until resumed turn finishes
sessions.set("child-critic-resume", {{ id: "child-critic-resume", parentID: "sup-2" }});
await onBefore({{ tool: "subagent", sessionID: "sup-2", id: "s-res-1", input: {{ agent: "adversarial-critic" }} }});
await onAfter({{ tool: "subagent", sessionID: "sup-2", id: "s-res-1", status: "completed", input: {{ agent: "adversarial-critic" }}, result: {{ metadata: {{ childSessionID: "child-critic-resume" }} }} }});
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "child-critic-resume" }} }});

// Now resume the SAME child session ID
await onBefore({{ tool: "subagent", sessionID: "sup-2", id: "s-res-2", input: {{ agent: "adversarial-critic", sessionID: "child-critic-resume" }} }});
await onAfter({{ tool: "subagent", sessionID: "sup-2", id: "s-res-2", status: "completed", input: {{ agent: "adversarial-critic", sessionID: "child-critic-resume" }}, result: {{ metadata: {{ childSessionID: "child-critic-resume" }} }} }});
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "sup-2" }} }});
assert.equal(rpcEvents.length, 3, "BLOCKER-2: resumed child session must keep fullyIdle=false");
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "child-critic-resume" }} }});

// 6. NBO-3: Grandchild background job keeps supervisor fullyIdle=false
sessions.set("grandchild-1", {{ id: "grandchild-1", parentID: "child-explore" }});
runningJobs = [{{ kind: "shell", id: "j-grand", sessionID: "grandchild-1", status: "running", persistent: false }}];
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "sup-2" }} }});
assert.equal(rpcEvents.length, 3, "NBO-3: grandchild running job must keep fullyIdle=false");
runningJobs = [];

// 7. NBO-1: Child compaction passes isSubagent and parentConversationId
const onCompaction = hooks.session.get("compaction");
await onCompaction({{ sessionID: "child-explore", system: [] }});

// 8. Round 2 BLOCKER-1: child runs prompt and completes BEFORE execute.after -> fullyIdle must return true
const onPromptStub = hooks.session.get("prompt");
sessions.set("child-fast-prompt", {{ id: "child-fast-prompt", parentID: "sup-2" }});
await onBefore({{ tool: "subagent", sessionID: "sup-2", id: "s-fast-p", input: {{ agent: "adversarial-critic" }} }});
await onPromptStub({{ sessionID: "child-fast-prompt", messageID: "m-fast-p", prompt: {{ text: "Fast child prompt" }} }});
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "child-fast-prompt" }} }});
await onAfter({{ tool: "subagent", sessionID: "sup-2", id: "s-fast-p", status: "completed", input: {{ agent: "adversarial-critic" }}, result: {{ metadata: {{ childSessionID: "child-fast-prompt" }} }} }});
await pushEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "sup-2" }} }});
assert.equal(rpcEvents.length, 4, "Round 2 BLOCKER-1: fast child completing after prompt and before execute.after must not strand fullyIdle=false");

// 9. NBO-2: Synchronous throw from rpc.events.emit fails open without crashing hook
let shouldThrowEmit = true;
const origRpc = ctx.rpc;
await cleanup();
const throwHooks = {{ tool: new Map(), session: new Map(), permission: new Map() }};
const throwCtx = {{
  ...ctx,
  tool: {{ async hook(n, cb) {{ throwHooks.tool.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  session: {{
    ...ctx.session,
    async hook(n, cb) {{ throwHooks.session.set(n, cb); return {{ async dispose() {{}} }}; }},
  }},
  permission: {{ async hook(n, cb) {{ throwHooks.permission.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  rpc: {{
    async register() {{
      return {{
        events: {{
          emit() {{
            if (shouldThrowEmit) throw new Error("sync rpc boom");
          }},
        }},
        async dispose() {{}},
      }};
    }},
  }},
}};
const throwCleanup = await mod.MakeflowPlugin.setup(throwCtx);
await throwHooks.tool.get("execute.before")({{ tool: "question", sessionID: "sup-2", id: "q-throw", input: {{}} }});
await throwCleanup();

// 10. NBO-5: sessionInjected and continuationActive evict oldest entries when bounded
const boundHooks = {{ tool: new Map(), session: new Map(), permission: new Map() }};
const boundQueue = [];
let boundResolve = null;
let boundAborted = false;
async function pushBoundEvent(ev) {{
  boundQueue.push(ev);
  if (boundResolve) {{
    const r = boundResolve;
    boundResolve = null;
    r();
  }}
  await new Promise((r) => setTimeout(r, 30));
}}
const boundCtx = {{
  location: {{ directory: {json.dumps(ws_dir)} }},
  options: {{ _maxTrackedSessions: 2 }},
  tool: {{ async hook(n, cb) {{ boundHooks.tool.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  session: {{
    async hook(n, cb) {{ boundHooks.session.set(n, cb); return {{ async dispose() {{}} }}; }},
    async get({{ sessionID }}) {{ return {{ id: sessionID }}; }},
    async synthetic() {{ return {{ id: "syn-bound" }}; }},
  }},
  permission: {{ async hook(n, cb) {{ boundHooks.permission.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  event: {{
    subscribe(opts = {{}}) {{
      if (opts.signal) {{
        opts.signal.addEventListener("abort", () => {{
          boundAborted = true;
          if (boundResolve) {{ const r = boundResolve; boundResolve = null; r(); }}
        }}, {{ once: true }});
      }}
      return {{
        [Symbol.asyncIterator]() {{
          return {{
            async next() {{
              while (boundQueue.length === 0) {{
                if (boundAborted) return {{ value: undefined, done: true }};
                await new Promise((resolve) => {{ boundResolve = resolve; }});
              }}
              return {{ value: boundQueue.shift(), done: false }};
            }},
          }};
        }},
      }};
    }},
  }},
}};
const boundCleanup = await mod.MakeflowPlugin.setup(boundCtx);
const onBoundContext = boundHooks.session.get("context");
const c1 = {{ sessionID: "inj-1", system: [] }};
const c2 = {{ sessionID: "inj-2", system: [] }};
const c3 = {{ sessionID: "inj-3", system: [] }};
const c1Again = {{ sessionID: "inj-1", system: [] }};
const c3Again = {{ sessionID: "inj-3", system: [] }};
await onBoundContext(c1);
assert.equal(c1.system.length, 1, "NBO-5: first session must inject on context");
await onBoundContext(c2);
await onBoundContext(c3);
await onBoundContext(c3Again);
assert.equal(c3Again.system.length, 0, "NBO-5: recent session must remain in sessionInjected");
await onBoundContext(c1Again);
assert.equal(c1Again.system.length, 1, "NBO-5: evicted oldest session must re-inject on context");

// continuationActive bounded to 2 sessions: cont-1, cont-2, cont-3 -> cont-1 evicted, cont-3 retained
await pushBoundEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "cont-1" }} }});
await pushBoundEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "cont-2" }} }});
await pushBoundEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "cont-3" }} }});
await pushBoundEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "cont-3" }} }});
await pushBoundEvent({{ type: "session.execution.succeeded", data: {{ sessionID: "cont-1" }} }});
await boundCleanup();

const calls = fs.readFileSync({json.dumps(stub_log)}, "utf8").trim().split("\\n").map((l) => JSON.parse(l));
const childPre = calls.find((c) => c.hook === "pre" && c.payload.conversationId === "child-explore");
assert.ok(childPre, "Expected child pre_tool_guard call");
assert.equal(childPre.payload.isSubagent, true);
assert.equal(childPre.payload.parentConversationId, "sup-2");

const childCompact = calls.find((c) => c.hook === "compact" && c.payload.conversationId === "child-explore");
assert.ok(childCompact, "NBO-1: expected child pre_invocation call");
assert.equal(childCompact.payload.isSubagent, true);
assert.equal(childCompact.payload.parentConversationId, "sup-2");

const stopCalls = calls.filter((c) => c.hook === "stop").map((c) => c.payload);
assert.equal(stopCalls.length, 13);
assert.equal(stopCalls[0].fullyIdle, false);
assert.equal(stopCalls[1].fullyIdle, false);
assert.equal(stopCalls[2].fullyIdle, true);
assert.equal(stopCalls[2].terminationReason, "NO_TOOL_CALL");
assert.equal(stopCalls[2].delegateFlash, true);
assert.equal(stopCalls[2].includeAlertMeta, true);
assert.equal(stopCalls[3].terminationReason, "ERROR");
assert.equal(stopCalls[4].terminationReason, "USER_CANCELED");
assert.equal(stopCalls[5].fullyIdle, false, "BLOCKER-2: resumed child turn must set fullyIdle=false");
assert.equal(stopCalls[6].fullyIdle, false, "NBO-3: grandchild running job must set fullyIdle=false");
assert.equal(stopCalls[7].fullyIdle, true, "Round 2 BLOCKER-1: fast child completing after prompt and before execute.after must leave fullyIdle=true");
assert.equal(stopCalls[11].conversationId, "cont-3");
assert.equal(stopCalls[11].continuationActive, true, "NBO-5: recent continuationActive entry must remain tracked");
assert.equal(stopCalls[12].conversationId, "cont-1");
assert.equal(stopCalls[12].continuationActive, false, "NBO-5: evicted oldest continuationActive entry must reset to false");

console.log("STUB_STOP_RPC_OK");
"""
      proc_stub = self._run_node_harness(
          harness_stub,
          {
              "MAKEFLOW_PLUGIN_ROOT": stub_root,
              "MAKEFLOW_PYTHON": sys.executable,
              "MAKEFLOW_OPENCODE_TRANSCRIPT_DIR": transcript_dir,
              "MAKEFLOW_DISABLE_ALERTS": "1",
          },
      )
      self.assertEqual(
          proc_stub.returncode,
          0,
          f"Stub stop/RPC harness failed:\nSTDOUT:\n{proc_stub.stdout}\nSTDERR:\n{proc_stub.stderr}",
      )
      self.assertIn("STUB_STOP_RPC_OK", proc_stub.stdout)

  def test_plugin_manages_opencode_session_title_natively_and_resets_on_finish_or_cancel(
      self,
  ) -> None:
    """Server plugin sets Makeflow title via ctx.session.update and title hook, resets on finish/cancel, and skips non-Makeflow repos (GH-925)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "my_app_repo")
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      plain_ws = os.path.join(tmpdir, "plain_repo")
      transcript_dir = os.path.join(tmpdir, "transcripts")
      os.makedirs(state_dir, exist_ok=True)
      os.makedirs(plain_ws, exist_ok=True)
      os.makedirs(transcript_dir, exist_ok=True)

      ticket_json = os.path.join(state_dir, "10_ticket.json")
      with open(ticket_json, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "ticket_id": "GH-925",
                "branch": "fix/925-opencode-alerts",
                "title": "Fix OpenCode alerts",
            },
            fh,
        )
      ActiveStateStore(state_dir).save(
          ActiveTargetState(
              target="T15",
              target_name="archaeology-verified",
              previous_target="T10",
              ticket_id="GH-925",
              branch="fix/925-opencode-alerts",
              status="ACTIVE",
          )
      )

      harness = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {{ pathToFileURL }} from "node:url";

const mod = await import(pathToFileURL({json.dumps(self.PLUGIN_PATH)}).href);

function buildTitleContext(dir) {{
  const hooks = {{ tool: new Map(), session: new Map(), permission: new Map() }};
  const updates = [];
  const sessions = new Map([
    ["sup-title", {{ id: "sup-title", parentID: null }}],
    ["child-title", {{ id: "child-title", parentID: "sup-title" }}],
  ]);
  const ctx = {{
    location: {{ directory: dir }},
    tool: {{ async hook(n, cb) {{ hooks.tool.set(n, cb); return {{ async dispose() {{}} }}; }} }},
    session: {{
      async hook(n, cb) {{ hooks.session.set(n, cb); return {{ async dispose() {{}} }}; }},
      async get({{ sessionID }}) {{ return sessions.get(sessionID) || {{ id: sessionID }}; }},
      async update(input) {{ updates.push(input); }},
    }},
    permission: {{ async hook(n, cb) {{ hooks.permission.set(n, cb); return {{ async dispose() {{}} }}; }} }},
  }};
  return {{ ctx, hooks, updates }};
}}

// 1. Makeflow workspace: session start sets ticket title, title hook supplies event.result
const mf = buildTitleContext({json.dumps(ws_dir)});
const cleanupMf = await mod.MakeflowPlugin.setup(mf.ctx);
const onContext = mf.hooks.session.get("context");
const onTitle = mf.hooks.session.get("title");
const onAfter = mf.hooks.tool.get("execute.after");
assert.equal(typeof onTitle, "function", "Expected ctx.session.hook('title') registration");

await onContext({{ sessionID: "sup-title", system: [] }});
assert.equal(mf.updates.length, 1);
assert.equal(mf.updates[0].sessionID, "sup-title");
assert.ok(
  mf.updates[0].title.startsWith("my_app_repo/: GH-925"),
  `Unexpected active title: ${{mf.updates[0].title}}`
);
const activeTitle = mf.updates[0].title;

const titleEv = {{ sessionID: "sup-title", system: [], messages: [], options: {{}} }};
await onTitle(titleEv);
assert.equal(titleEv.result, activeTitle);

// Child session title generation is left untouched
const childTitleEv = {{ sessionID: "child-title", system: [], messages: [], options: {{}} }};
await onTitle(childTitleEv);
assert.equal(childTitleEv.result, undefined);

// Redundant shell tool without state change does not spam ctx.session.update
await onAfter({{ tool: "shell", sessionID: "sup-title", id: "sh1", status: "completed", result: {{}} }});
assert.equal(mf.updates.length, 1);

// 2. Finish transition (COMPLETE) resets title cleanly to "<dir>/"
fs.unlinkSync({json.dumps(ticket_json)});
const activePath = path.join({json.dumps(state_dir)}, "active_target.json");
const completedState = JSON.parse(fs.readFileSync(activePath, "utf8"));
completedState.status = "COMPLETE";
completedState.complete = true;
completedState.target = "T90";
fs.writeFileSync(activePath, JSON.stringify(completedState));

await onAfter({{ tool: "shell", sessionID: "sup-title", id: "sh2", status: "completed", result: {{}} }});
assert.equal(mf.updates.length, 2);
assert.equal(mf.updates[1].title, "my_app_repo/");

// 3. New ticket followed by cancel transition (CANCELED) resets title cleanly to "<dir>/"
fs.writeFileSync(
  {json.dumps(ticket_json)},
  JSON.stringify({{ ticket_id: "GH-926", branch: "feat/926-next-task" }})
);
const activeNext = JSON.parse(fs.readFileSync(activePath, "utf8"));
activeNext.status = "ACTIVE";
activeNext.complete = false;
activeNext.target = "T10";
activeNext.ticketId = "GH-926";
activeNext.branch = "feat/926-next-task";
fs.writeFileSync(activePath, JSON.stringify(activeNext));

await onAfter({{ tool: "shell", sessionID: "sup-title", id: "sh3", status: "completed", result: {{}} }});
assert.equal(mf.updates.length, 3);
assert.ok(mf.updates[2].title.startsWith("my_app_repo/: GH-926"));

const canceledState = JSON.parse(fs.readFileSync(activePath, "utf8"));
canceledState.status = "CANCELED";
canceledState.complete = false;
fs.writeFileSync(activePath, JSON.stringify(canceledState));

await onAfter({{ tool: "shell", sessionID: "sup-title", id: "sh4", status: "completed", result: {{}} }});
assert.equal(mf.updates.length, 4);
assert.equal(mf.updates[3].title, "my_app_repo/");

await cleanupMf();

// 4. Non-Makeflow workspace leaves session title untouched
const plain = buildTitleContext({json.dumps(plain_ws)});
const cleanupPlain = await mod.MakeflowPlugin.setup(plain.ctx);
await plain.hooks.session.get("context")({{ sessionID: "sup-title", system: [] }});
assert.equal(plain.updates.length, 0);
const plainTitleEv = {{ sessionID: "sup-title", system: [], messages: [], options: {{}} }};
await plain.hooks.session.get("title")(plainTitleEv);
assert.equal(plainTitleEv.result, undefined);
await cleanupPlain();

console.log("OPENCODE_TITLE_OK");
"""
      proc = self._run_node_harness(
          harness,
          {
              "MAKEFLOW_PLUGIN_ROOT": REPO_ROOT,
              "MAKEFLOW_PYTHON": sys.executable,
              "MAKEFLOW_OPENCODE_TRANSCRIPT_DIR": transcript_dir,
              "MAKEFLOW_DISABLE_ALERTS": "1",
          },
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"Title integration harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertIn("OPENCODE_TITLE_OK", proc.stdout)

  def test_tui_plugin_flashes_only_matching_window_with_signal_safe_decscnm(
      self,
  ) -> None:
    """TUI plugin flashes only the OpenCode window hosting the alerted session with bounded, signal-safe DECSCNM pulses (GH-925)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      harness = f"""
import assert from "node:assert/strict";
import {{ pathToFileURL }} from "node:url";

const rpcMod = await import(pathToFileURL({json.dumps(self.RPC_PATH)}).href);
const tuiMod = await import(pathToFileURL({json.dumps(self.TUI_PLUGIN_PATH)}).href);

assert.equal(rpcMod.MakeflowRpc.id, "makeflow");
assert.ok(rpcMod.MakeflowRpc.events.alert.schema.required.includes("sessionID"));
assert.ok(rpcMod.MakeflowRpc.events.alert.schema.required.includes("flash"));
assert.equal(tuiMod.MakeflowTuiPlugin.id, "makeflow.tui");

// 1. Direct unit tests for isSessionHostedInTui
const ctxRoute = {{
  ui: {{
    router: {{ current: () => ({{ type: "session", sessionID: "child-A" }}) }},
    tabs: {{ enabled: () => true, list: () => [{{ sessionID: "sess-tab-obj" }}, "sess-tab-str"] }},
  }},
  data: {{
    session: {{ root: (id) => (id === "child-A" ? "sess-A" : id) }},
  }},
}};
assert.equal(tuiMod.isSessionHostedInTui(ctxRoute, "sess-A"), true);
assert.equal(tuiMod.isSessionHostedInTui(ctxRoute, "child-A"), true);
assert.equal(tuiMod.isSessionHostedInTui(ctxRoute, "sess-tab-obj"), true);
assert.equal(tuiMod.isSessionHostedInTui(ctxRoute, "sess-tab-str"), true);
assert.equal(tuiMod.isSessionHostedInTui(ctxRoute, "sess-other"), false);

// 2. Direct unit tests for flashControllingTerminal: 3 pulses, clamping, env suppression, abort restore
const written = [];
const sleeps = [];
const ok = await tuiMod.flashControllingTerminal({{
  pulses: 3,
  durationMs: 250,
  gapMs: 150,
  env: {{}},
  writer: (seq) => {{ written.push(seq); return true; }},
  sleep: async (ms) => {{ sleeps.push(ms); }},
}});
assert.equal(ok, true);
assert.deepEqual(written, [
  "\\x1b[?5h", "\\x1b[?5l",
  "\\x1b[?5h", "\\x1b[?5l",
  "\\x1b[?5h", "\\x1b[?5l",
]);
assert.deepEqual(sleeps, [250, 150, 250, 150, 250]);

// Clamping bounds (SCAR-ARCH-0024): pulses 1..5, duration/gap 10..2000
const clampedWritten = [];
const clampedSleeps = [];
await tuiMod.flashControllingTerminal({{
  pulses: 99,
  durationMs: 5000,
  gapMs: 1,
  env: {{}},
  writer: (seq) => {{ clampedWritten.push(seq); return true; }},
  sleep: async (ms) => {{ clampedSleeps.push(ms); }},
}});
assert.equal(clampedWritten.length, 10, "Pulses must clamp to max 5 (10 writes)");
assert.equal(clampedSleeps[0], 2000);
assert.equal(clampedSleeps[1], 10);

// Abort mid-pulse restores normal video \\x1b[?5l SYNCHRONOUSLY before abort() returns (BLOCKER-1)
const abortWritten = [];
const ac = new AbortController();
let syncRestoredBeforeReturn = false;
await tuiMod.flashControllingTerminal({{
  pulses: 3,
  durationMs: 250,
  gapMs: 150,
  signal: ac.signal,
  env: {{}},
  writer: (seq) => {{ abortWritten.push(seq); return true; }},
  sleep: async () => {{
    ac.abort();
    syncRestoredBeforeReturn = abortWritten[abortWritten.length - 1] === "\\x1b[?5l";
  }},
}});
assert.equal(abortWritten[0], "\\x1b[?5h");
assert.equal(syncRestoredBeforeReturn, true, "BLOCKER-1: abort must restore \\x1b[?5l synchronously");
assert.equal(abortWritten[abortWritten.length - 1], "\\x1b[?5l");
assert.equal(abortWritten.filter((s) => s === "\\x1b[?5l").length, 1, "No duplicate restore write after sync restore");

// Overlapping alerts synchronously restore prior reverse video before emitting next \\x1b[?5h (BLOCKER-1)
const overlapWrites = [];
let releaseFirstSleep = null;
let firstPulseStarted = false;
const overlapListeners = new Set();
const overlapCleanup = await tuiMod.MakeflowTuiPlugin.setup({{
  options: {{
    _flashWriter: (seq) => {{ overlapWrites.push(seq); return true; }},
    _flashSleep: (ms, sig) => new Promise((resolve) => {{
      if (!firstPulseStarted) {{
        firstPulseStarted = true;
        releaseFirstSleep = resolve;
        sig?.addEventListener("abort", () => resolve(), {{ once: true }});
      }} else {{
        resolve();
      }}
    }}),
    _flashEnv: {{}},
  }},
  ui: {{
    router: {{ current: () => ({{ type: "session", sessionID: "sess-ov" }}) }},
    tabs: {{ enabled: () => false, list: () => [] }},
  }},
  data: {{ session: {{ root: (id) => id }} }},
  client: {{
    rpc() {{
      return {{
        events: {{
          on(_name, cb) {{
            overlapListeners.add(cb);
            return () => overlapListeners.delete(cb);
          }},
        }},
      }};
    }},
  }},
}});
for (const cb of overlapListeners) {{
  cb({{ data: {{ sessionID: "sess-ov", flash: true, pulses: 2, durationMs: 50, gapMs: 50 }} }});
}}
assert.deepEqual(overlapWrites, ["\\x1b[?5h"]);
// Second alert fires immediately while first is inverted -> must restore \\x1b[?5l BEFORE second \\x1b[?5h
for (const cb of overlapListeners) {{
  cb({{ data: {{ sessionID: "sess-ov", flash: true, pulses: 1, durationMs: 10, gapMs: 10 }} }});
}}
assert.equal(overlapWrites[0], "\\x1b[?5h");
assert.equal(overlapWrites[1], "\\x1b[?5l", "BLOCKER-1: overlapping alert must restore prior pulse before starting next pulse");
assert.equal(overlapWrites[2], "\\x1b[?5h");
await new Promise((r) => setTimeout(r, 20));
assert.equal(overlapWrites[overlapWrites.length - 1], "\\x1b[?5l");
await overlapCleanup();

// SIGTERM while sole listener restores normal video and preserves default termination (BLOCKER-1)
const reRaisedSignals = [];
const sigCtx = {{
  options: {{
    _flashWriter: () => true,
    _flashSleep: async () => {{}},
    _flashEnv: {{}},
    _reRaiseSignal: (sig) => {{ reRaisedSignals.push(sig); }},
  }},
  ui: {{ router: {{ current: () => ({{ type: "home" }}) }}, tabs: {{ enabled: () => false, list: () => [] }} }},
  data: {{ session: {{ root: (id) => id }} }},
  client: {{ rpc() {{ return {{ events: {{ on() {{ return () => {{}}; }} }} }}; }} }},
}};
const sigCleanup = await tuiMod.MakeflowTuiPlugin.setup(sigCtx);
process.emit("SIGTERM");
assert.deepEqual(reRaisedSignals, ["SIGTERM"], "BLOCKER-1: sole SIGTERM listener must preserve default termination");
await sigCleanup();

// Env disable suppresses all writes
const disabledWritten = [];
const okDisabled = await tuiMod.flashControllingTerminal({{
  pulses: 3,
  env: {{ MAKEFLOW_DISABLE_ALERTS: "1" }},
  writer: (seq) => {{ disabledWritten.push(seq); return true; }},
  sleep: async () => {{}},
}});
assert.equal(okDisabled, false);
assert.deepEqual(disabledWritten, []);

// 3. Multi-window TUI isolation over shared RPC bus + signal listener cleanup
const listeners = new Set();
function createTuiContext(routeSessionId, tabIds, outWrites) {{
  return {{
    options: {{
      _flashWriter: (seq) => {{ outWrites.push(seq); return true; }},
      _flashSleep: async () => {{}},
      _flashEnv: {{}},
    }},
    ui: {{
      router: {{ current: () => ({{ type: "session", sessionID: routeSessionId }}) }},
      tabs: {{ enabled: () => true, list: () => tabIds }},
    }},
    data: {{
      session: {{ root: (id) => id }},
    }},
    client: {{
      rpc(def) {{
        assert.equal(def.id, "makeflow");
        return {{
          events: {{
            on(name, cb) {{
              assert.equal(name, "alert");
              listeners.add(cb);
              return () => {{ listeners.delete(cb); }};
            }},
          }},
        }};
      }},
    }},
  }};
}}

const sigtermBefore = process.listenerCount("SIGTERM");
const sigintBefore = process.listenerCount("SIGINT");

const writesA = [];
const writesB = [];
const cleanupA = await tuiMod.MakeflowTuiPlugin.setup(
  createTuiContext("sess-A", ["sess-A"], writesA)
);
const cleanupB = await tuiMod.MakeflowTuiPlugin.setup(
  createTuiContext("sess-B", ["sess-B", {{ sessionID: "sess-C" }}], writesB)
);
assert.equal(listeners.size, 2);

for (const cb of listeners) {{
  cb({{ type: "rpc.makeflow.alert", data: {{ sessionID: "sess-A", flash: true, pulses: 3, durationMs: 10, gapMs: 10 }} }});
}}
await new Promise((r) => setTimeout(r, 20));
assert.equal(writesA.length, 6);
assert.equal(writesB.length, 0);

for (const cb of listeners) {{
  cb({{ type: "rpc.makeflow.alert", data: {{ sessionID: "sess-C", flash: true, pulses: 2, durationMs: 10, gapMs: 10 }} }});
}}
await new Promise((r) => setTimeout(r, 20));
assert.equal(writesA.length, 6);
assert.equal(writesB.length, 4);

// flash: false triggers zero writes
for (const cb of listeners) {{
  cb({{ type: "rpc.makeflow.alert", data: {{ sessionID: "sess-A", flash: false }} }});
}}
await new Promise((r) => setTimeout(r, 20));
assert.equal(writesA.length, 6);
assert.equal(writesB.length, 4);

await cleanupA();
await cleanupB();
assert.equal(listeners.size, 0, "Cleanup must unsubscribe RPC listeners");
assert.equal(process.listenerCount("SIGTERM"), sigtermBefore, "Cleanup must detach SIGTERM listeners");
assert.equal(process.listenerCount("SIGINT"), sigintBefore, "Cleanup must detach SIGINT listeners");

console.log("OPENCODE_TUI_FLASH_OK");
"""
      proc = self._run_node_harness(
          harness,
          {
              "MAKEFLOW_PLUGIN_ROOT": REPO_ROOT,
              "MAKEFLOW_OPENCODE_TRANSCRIPT_DIR": tmpdir,
          },
      )
      self.assertEqual(
          proc.returncode,
          0,
          f"TUI flash harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
      )
      self.assertIn("OPENCODE_TUI_FLASH_OK", proc.stdout)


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
    self.assertNotIn("makeflow", cfg["mcp"])
    mf_server = cfg["mcp"]["servers"]["makeflow"]
    self.assertEqual(mf_server["type"], "local")
    self.assertIs(mf_server["disabled"], False)
    self.assertNotIn("enabled", mf_server)
    self.assertEqual(mf_server["environment"]["MAKEFLOW_AGENT"], "opencode")
    self.assertFalse(
        mf_server["command"][1].startswith("~/"),
        "NBO-3: command argv must not contain an unexpanded tilde path",
    )
    self.assertNotIn("permission", cfg)
    self.assertIsInstance(cfg.get("permissions"), list)
    self.assertIn(
        {"action": "shell", "resource": "git commit *", "effect": "ask"},
        cfg["permissions"],
    )
    self.assertIn(
        {"action": "shell", "resource": "git push *", "effect": "ask"},
        cfg["permissions"],
    )

    from lib.opencode_installer import OPENCODE_GATED_SHELL_PERMISSIONS
    from tests.cross_agent_helpers import parse_opencode_permissions_frontmatter

    # NBO-4: OPENCODE_GATED_SHELL_PERMISSIONS entries are immutable mappings
    for rule in OPENCODE_GATED_SHELL_PERMISSIONS:
      with self.assertRaises(TypeError):
        rule["effect"] = "allow"  # type: ignore[index]

    expected_agents = {
        "archaeology-worker.md": [
            ("edit", "*", "deny"),
            ("shell", "*", "deny"),
        ],
        "tdd-worker.md": [
            ("edit", "*", "allow"),
            ("shell", "*", "allow"),
        ],
        "adversarial-critic.md": [
            ("edit", "*", "deny"),
            ("shell", "*", "allow"),
        ],
        "triage-worker.md": [
            ("edit", "*", "deny"),
            ("shell", "*", "allow"),
        ],
    }
    for filename, expected_rules in expected_agents.items():
      path = os.path.join(
          REPO_ROOT, "adapters", "opencode", "agents", filename
      )
      with self.subTest(agent=filename):
        self.assertTrue(os.path.isfile(path), f"Missing {path}")
        with open(path, "r", encoding="utf-8") as fh:
          content = fh.read()
        self.assertTrue(content.startswith("---\n"))
        frontmatter = content.split("---", 2)[1]
        self.assertIn("mode: subagent", frontmatter)
        self.assertIn("description:", frontmatter)
        self.assertNotIn("tools:", frontmatter)
        self.assertNotIn("bash:", frontmatter)
        self.assertEqual(
            parse_opencode_permissions_frontmatter(content),
            expected_rules,
        )
        if filename == "archaeology-worker.md":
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

      # Pre-existing user config with V2 servers/permissions + legacy V1 Makeflow entries
      existing_cfg = {
          "$schema": "https://opencode.ai/config.json",
          "model": "anthropic/claude-sonnet-4-5",
          "instructions": ["~/my-personal-rules.md"],
          "mcp": {
              "makeflow": {
                  "type": "local",
                  "command": ["python3", "/legacy/makeflow/mcp/server.py"],
                  "enabled": True,
              },
              "servers": {
                  "context7": {
                      "type": "remote",
                      "url": "https://mcp.context7.com/mcp",
                      "disabled": False,
                  }
              },
          },
          "permission": {
              "bash": {
                  "git commit*": "ask",
                  "git push*": "ask",
                  "npm run deploy*": "ask",
              }
          },
          "permissions": [
              {"action": "shell", "resource": "git push *", "effect": "deny"},
          ],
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

      # Pre-existing legacy single-file plugins/makeflow.js should be cleaned on upgrade (GH-925)
      os.makedirs(paths.plugins_dir, exist_ok=True)
      with open(paths.legacy_plugin_file_path, "w", encoding="utf-8") as fh:
        fh.write("export default {};\n")

      # Dry run leaves filesystem unchanged
      dry_res = install_opencode(REPO_ROOT, home_dir=fake_home, dry_run=True)
      self.assertTrue(dry_res["dryRun"])
      self.assertEqual(dry_res["pluginDir"], paths.plugin_dir)
      self.assertFalse(os.path.exists(paths.plugin_dir))
      self.assertTrue(os.path.isfile(paths.legacy_plugin_file_path))

      # Real install (twice to prove idempotency, V1 -> V2, and legacy makeflow.js upgrade cleanup)
      install_opencode(REPO_ROOT, home_dir=fake_home)
      install_opencode(REPO_ROOT, home_dir=fake_home)

      self.assertFalse(os.path.exists(paths.legacy_plugin_file_path))
      self.assertTrue(os.path.isdir(paths.plugin_dir))
      self.assertTrue(os.path.isfile(paths.plugin_file_path))
      for plugin_member in ("package.json", "index.js", "tui.js", "rpc.js"):
        self.assertTrue(
            os.path.isfile(os.path.join(paths.plugin_dir, plugin_member)),
            f"Missing installed plugin package member: {plugin_member}",
        )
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
      self.assertNotIn("makeflow", merged["mcp"])
      self.assertIn("context7", merged["mcp"]["servers"])
      mf_srv = merged["mcp"]["servers"]["makeflow"]
      self.assertEqual(mf_srv["type"], "local")
      self.assertIs(mf_srv["disabled"], False)
      self.assertNotIn("enabled", mf_srv)
      self.assertEqual(
          mf_srv["command"],
          ["python3", os.path.join(paths.runtime_dir, "mcp", "server.py")],
      )
      self.assertEqual(
          merged["instructions"].count(paths.rules_file_path), 1
      )
      self.assertIn("~/my-personal-rules.md", merged["instructions"])
      # V2 permissions preserve user's custom git push deny rule (SCAR-DATA-0016) and stay idempotent
      perms = merged["permissions"]
      self.assertIn(
          {"action": "shell", "resource": "git push *", "effect": "deny"},
          perms,
      )
      self.assertNotIn(
          {"action": "shell", "resource": "git push *", "effect": "ask"},
          perms,
      )
      self.assertEqual(
          perms.count(
              {"action": "shell", "resource": "git commit *", "effect": "ask"}
          ),
          1,
      )
      # Legacy V1 Makeflow bash keys are stripped while custom V1 user rule remains
      self.assertEqual(
          merged["permission"], {"bash": {"npm run deploy*": "ask"}}
      )

      # Uninstall removes Makeflow assets (including any stray legacy file) while preserving user data
      with open(paths.legacy_plugin_file_path, "w", encoding="utf-8") as fh:
        fh.write("export default {};\n")
      uninstall_opencode(home_dir=fake_home)
      self.assertFalse(os.path.exists(paths.plugin_dir))
      self.assertFalse(os.path.exists(paths.plugin_file_path))
      self.assertFalse(os.path.exists(paths.legacy_plugin_file_path))
      self.assertFalse(os.path.exists(paths.skill_dir))
      self.assertFalse(os.path.exists(paths.runtime_dir))
      self.assertFalse(os.path.exists(paths.rules_file_path))
      self.assertTrue(os.path.isfile(user_agent_path))
      self.assertTrue(os.path.isfile(user_scars_db))
      self.assertTrue(os.path.isfile(user_mf_cfg))
      with open(paths.opencode_json_path, "r", encoding="utf-8") as fh:
        after = json.load(fh)
      self.assertNotIn("makeflow", after.get("mcp", {}).get("servers", {}))
      self.assertIn("context7", after["mcp"]["servers"])
      self.assertNotIn(paths.rules_file_path, after.get("instructions", []))
      self.assertIn("~/my-personal-rules.md", after["instructions"])
      self.assertEqual(
          after["permissions"],
          [{"action": "shell", "resource": "git push *", "effect": "deny"}],
      )
      self.assertEqual(
          after["permission"], {"bash": {"npm run deploy*": "ask"}}
      )

      # Pure V1 uninstall removes legacy mcp.makeflow and legacy Makeflow permission.bash cleanly
      with open(paths.opencode_json_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "$schema": "https://opencode.ai/config.json",
                "mcp": {
                    "makeflow": {
                        "type": "local",
                        "command": ["python3", "/old/server.py"],
                        "enabled": True,
                    }
                },
                "permission": {
                    "bash": {
                        "git commit*": "ask",
                        "git push*": "ask",
                    }
                },
            },
            fh,
        )
      uninstall_opencode(home_dir=fake_home)
      with open(paths.opencode_json_path, "r", encoding="utf-8") as fh:
        after_v1 = json.load(fh)
      self.assertNotIn("mcp", after_v1)
      self.assertNotIn("permission", after_v1)
      self.assertNotIn("permissions", after_v1)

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
          os.path.exists(os.path.join(project_dir, ".opencode", "plugins", "makeflow"))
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
      for plugin_member in ("package.json", "index.js", "tui.js", "rpc.js"):
        self.assertTrue(
            os.path.isfile(
                os.path.join(
                    project_dir, ".opencode", "plugins", "makeflow", plugin_member
                )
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
              os.path.join(project_dir, ".opencode", "plugins", "makeflow")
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

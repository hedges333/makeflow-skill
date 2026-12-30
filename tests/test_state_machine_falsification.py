"""Hermetic falsification, prerequisite, MCP, and hook guard tests for lib/gates/state_machine.py (GH-219, GH-711)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from tests.state_machine_test_helpers import (
    PRE_TOOL_SCRIPT,
    SESSION_START_SCRIPT,
    _VALID_CANONICAL_PLAN,
    _append_transcript_step,
    _assert_make_rc,
    _git,
    _init_git_repo,
    _load_script_module,
    _lock_approved_tree,
    _run_make,
    _write_archaeology_json,
    _write_bot_triage_json,
    _write_critic_review_json,
    _write_file,
    _write_tdd_report_json,
)


class TestFalsificationPrerequisitesMcpAndHooks(unittest.TestCase):
  """Falsification tests for Make prerequisites, MCP delegation, and PreToolUse."""

  def test_makefile_and_generic_advance_prerequisite_reflexes(self) -> None:
    """Verifies exit code 2 and Vector 4 Reflex probes on gate violations."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      _init_git_repo(tmp)
      WorkflowGatesScript().execute(["--repo-root", tmp, "init-makefile"])
      state_dir = os.path.join(tmp, ".workflow", "state")

      bad_jump = _assert_make_rc(
          self, _run_make(tmp, "advance", "FROM=T10", "TO=T50"), 2
      )
      self.assertIn("?", bad_jump.stderr)

      no_card = _assert_make_rc(
          self, _run_make(tmp, "archaeology-verified", "FROM=T10"), 2
      )
      self.assertIn("10_ticket.md", no_card.stderr)

      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_plan_approval("a" * 64, ())
      no_tree_named = _assert_make_rc(
          self, _run_make(tmp, "adversarial-review", "FROM=T30"), 2
      )
      self.assertIn("UNAPPROVED_TREE_DRIFT", no_tree_named.stderr)

      no_tree_generic = _assert_make_rc(
          self, _run_make(tmp, "advance", "FROM=T30", "TO=T40"), 2
      )
      self.assertIn("UNAPPROVED_TREE_DRIFT", no_tree_generic.stderr)

      _lock_approved_tree(tmp)
      _write_file(os.path.join(state_dir, "40_critic_review.md"), "Blockers\n")
      _assert_make_rc(
          self, _run_make(tmp, "approved-review", "FROM=T40", "BLOCKERS=2"), 2
      )
      _assert_make_rc(
          self, _run_make(tmp, "advance", "FROM=T40", "TO=T45"), 2
      )
      _assert_make_rc(
          self, _run_make(tmp, "triaged-blockers", "FROM=T40", "BLOCKERS=0"), 2
      )

      _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0)
      _lock_approved_tree(tmp)
      no_msg = _assert_make_rc(
          self, _run_make(tmp, "commit", "FROM=T45", "APPROVED=1"), 2
      )
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", no_msg.stderr)

      no_msg_generic = _assert_make_rc(
          self,
          _run_make(tmp, "advance", "FROM=T45", "TO=T50", "APPROVED=1"),
          2,
      )
      self.assertIn("INVALID_COMMIT_MESSAGE_CONTRACT", no_msg_generic.stderr)

      _write_archaeology_json(state_dir)
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
      _assert_make_rc(self, _run_make(tmp, "approved-plan", "FROM=T15"), 0)
      same_turn = _assert_make_rc(
          self,
          _run_make(tmp, "implementation-diff", "FROM=T20", "APPROVED=1"),
          2,
      )
      self.assertIn("SCAR-PROC-0102", same_turn.stderr)

  def test_push_upstream_conflict_and_allow_main_conflict_override(
      self,
  ) -> None:
    """Verifies push blocks on upstream main conflict unless ALLOW_MAIN_CONFLICT=1."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      bare = os.path.join(tmp, "origin.git")
      clone1 = os.path.join(tmp, "clone1")
      clone2 = os.path.join(tmp, "clone2")
      os.makedirs(bare)
      os.makedirs(clone1)
      _git(bare, "init", "--bare", "-q")
      _init_git_repo(clone1, branch="main")
      _git(clone1, "remote", "add", "origin", bare)
      _git(clone1, "push", "-q", "-u", "origin", "main")
      _git(clone1, "checkout", "-q", "-b", "feat/219-conflict")

      _git(tmp, "clone", "-q", "-b", "main", bare, clone2)
      _git(clone2, "config", "user.email", "c2@example.com")
      _git(clone2, "config", "user.name", "Clone Two")
      _git(clone2, "config", "commit.gpgsign", "false")
      _write_file(os.path.join(clone2, "README.md"), "# Upstream Conflict\n")
      _git(clone2, "add", "README.md")
      _git(clone2, "commit", "-q", "-m", "feat: upstream edit")
      _git(clone2, "push", "-q", "origin", "main")

      _write_file(os.path.join(clone1, "README.md"), "# Local Conflict\n")
      _git(clone1, "add", "README.md")
      WorkflowGatesScript().execute(["--repo-root", clone1, "init-makefile"])
      _lock_approved_tree(clone1)
      msg_file = os.path.join(
          clone1, ".workflow", "state", "50_commit_msg.txt"
      )
      _write_file(
          msg_file,
          "feat(sync): local edit\n\nTicket: LOCAL-1\n",
      )
      _git(clone1, "commit", "-q", "-F", msg_file)
      _git(clone1, "fetch", "-q", "origin", "main")

      blocked_push = _assert_make_rc(
          self,
          _run_make(clone1, "push", "FROM=T50", "APPROVED=1", "NO_FETCH=1"),
          2,
      )
      self.assertIn("UPSTREAM_MAIN_CONFLICT", blocked_push.stderr)

      _assert_make_rc(
          self,
          _run_make(
              clone1,
              "push",
              "FROM=T50",
              "APPROVED=1",
              "NO_FETCH=1",
              "ALLOW_MAIN_CONFLICT=1",
          ),
          0,
      )

  def test_mcp_workflow_advance_target_executes_real_make_when_present(
      self,
  ) -> None:
    """Verifies MCP workflow_advance_target runs GNU Make prerequisites on disk."""
    from lib.gates.state_machine import read_active_target
    from lib.gates.workflow_gates import WorkflowGatesScript
    import mcp.server as mcp_server

    with tempfile.TemporaryDirectory() as tmp:
      _init_git_repo(tmp, branch="feat/219-mcp-make")
      WorkflowGatesScript().execute(["--repo-root", tmp, "init-makefile"])
      from lib.approval_state import ApprovalStateStore

      state_dir = os.path.join(tmp, ".workflow", "state")
      ApprovalStateStore(state_dir).record_plan_approval("a" * 64, ())
      _write_tdd_report_json(state_dir)

      blocked_t40 = mcp_server.handle_tools_call(
          1,
          "workflow_advance_target",
          {
              "currentTarget": "T30",
              "nextTarget": "T40",
              "workspaceDir": tmp,
          },
      )
      self.assertTrue(blocked_t40["result"].get("isError"))
      self.assertIn(
          "UNAPPROVED_TREE_DRIFT", blocked_t40["result"]["content"][0]["text"]
      )

      _lock_approved_tree(tmp)
      blocked_t40_reg = mcp_server.handle_tools_call(
          2,
          "workflow_advance_target",
          {
              "currentTarget": "T30",
              "nextTarget": "T40",
              "workspaceDir": tmp,
          },
      )
      self.assertTrue(blocked_t40_reg["result"].get("isError"))
      self.assertIn(
          "MISSING_REGRESSION_RECEIPT",
          blocked_t40_reg["result"]["content"][0]["text"],
      )

      _assert_make_rc(
          self, _run_make(tmp, "verify-regression", "REGRESSION_CMD=true"), 0
      )

      ok_t40 = mcp_server.handle_tools_call(
          2,
          "workflow_advance_target",
          {
              "currentTarget": "T30",
              "nextTarget": "T40",
              "workspaceDir": tmp,
          },
      )
      self.assertFalse(ok_t40["result"].get("isError"), ok_t40)
      self.assertEqual(read_active_target(state_dir)["target"], "T40")
      self.assertTrue(
          os.path.isfile(os.path.join(state_dir, "99_next_action.md"))
      )

      _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0)
      _lock_approved_tree(tmp)
      blocked_t50 = mcp_server.handle_tools_call(
          3,
          "workflow_advance_target",
          {
              "currentTarget": "T45",
              "nextTarget": "T50",
              "workspaceDir": tmp,
              "evidence": {"humanReviewApproved": True},
          },
      )
      self.assertTrue(blocked_t50["result"].get("isError"))
      self.assertIn(
          "INVALID_COMMIT_MESSAGE_CONTRACT",
          blocked_t50["result"]["content"][0]["text"],
      )

      _write_file(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "feat(mcp): delegate advance to Makefile\n\n"
          "- mcp/server.py: invoke GNU Make when Makefile exists.\n\n"
          "Ticket: LOCAL-9\n",
      )
      _lock_approved_tree(tmp)
      ok_t50 = mcp_server.handle_tools_call(
          4,
          "workflow_advance_target",
          {
              "currentTarget": "T45",
              "nextTarget": "T50",
              "workspaceDir": tmp,
              "evidence": {"humanReviewApproved": True},
          },
      )
      self.assertFalse(ok_t50["result"].get("isError"), ok_t50)
      self.assertEqual(read_active_target(state_dir)["target"], "T50")

  def test_pre_tool_guard_shell_pause_gates_and_governance_protection(
      self,
  ) -> None:
    """Verifies PreToolUse guards Make advance commands and governance files."""
    from lib.guards.turn_boundary import read_gate_entry, record_gate_entry
    guard = _load_script_module("pre_tool_guard_sm", PRE_TOOL_SCRIPT)

    self.assertIn("lib/gates/state_machine.py", guard.GOVERNANCE_FILE_RELPATHS)
    self.assertIn(
        ".workflow/state/active_target.json", guard.GOVERNANCE_FILE_RELPATHS
    )

    for bad_shell in (
        "echo '{}' > .workflow/state/active_target.json",
        "rm -f lib/gates/state_machine.py",
    ):
      safe, _ = guard.evaluate_self_modification_safety(bad_shell)
      self.assertFalse(safe, bad_shell)

    with tempfile.TemporaryDirectory() as ws:
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir)
      for gov_rel in (
          ".workflow/state/active_target.json",
          ".workflow/state/Makefile",
      ):
        wf_res = guard.evaluate_tool_call({
            "workspacePaths": [ws],
            "toolCall": {
                "name": "write_file",
                "args": {
                    "Path": os.path.join(ws, gov_rel),
                    "Content": "{}",
                },
            },
        })
        self.assertEqual(wf_res["decision"], "deny", gov_rel)

      transcript = os.path.join(ws, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Plan this"},
      )

      bundled = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile approved-plan && "
                      "make -f .workflow/state/Makefile implementation-diff APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(bundled["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", bundled["reason"])

      bundled_git = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile commit FROM=T45 APPROVED=1 && "
                      "git commit -F .workflow/state/50_commit_msg.txt"
                  )
              },
          },
      })
      self.assertEqual(bundled_git["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", bundled_git["reason"])

      enter_res = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile approved-plan FROM=T15"
                  )
              },
          },
      })
      self.assertEqual(enter_res["decision"], "allow")
      entry_before = read_gate_entry(state_dir)
      self.assertEqual(entry_before["gate"], "T20")
      self.assertEqual(entry_before["transcriptPath"], transcript)

      record_gate_entry(state_dir, "T15", "T20", transcript_path="")
      entry_after_child = read_gate_entry(state_dir)
      self.assertEqual(entry_after_child["transcriptPath"], transcript)
      self.assertEqual(
          entry_after_child["userInputCountAtEntry"],
          entry_before["userInputCountAtEntry"],
      )

      same_turn_exit = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile implementation-diff APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(same_turn_exit["decision"], "deny")
      self.assertIn("SCAR-PROC-0102", same_turn_exit["reason"])

      _append_transcript_step(
          transcript,
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": "Presenting plan",
              "tool_calls": [{
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile approved-plan FROM=T15"
                      )
                  },
              }],
          },
      )
      _append_transcript_step(
          transcript,
          {"step_index": 3, "type": "USER_INPUT", "content": "Approved"},
      )
      next_turn_exit = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile implementation-diff APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(next_turn_exit["decision"], "allow", next_turn_exit)

  def test_direct_file_governance_across_checkout_cache_and_consumer(
      self,
  ) -> None:
    """Verifies BLOCKER-1 write_file governance across clone, cache, and consumer."""
    guard = _load_script_module("pre_tool_guard_b1", PRE_TOOL_SCRIPT)

    with tempfile.TemporaryDirectory() as tmp:
      # 1. Standard .git-directory makeflow clone: deny inactive, allow active
      clone_dir = os.path.join(tmp, "makeflow_clone")
      os.makedirs(clone_dir)
      _init_git_repo(clone_dir)
      _write_file(
          os.path.join(clone_dir, "plugin.json"),
          json.dumps({"name": "makeflow", "version": "1.0.0"}),
      )
      inactive_res = guard.evaluate_tool_call({
          "workspacePaths": [clone_dir],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": "lib/gates/state_machine.py", "Content": "# x\n"},
          },
      })
      self.assertEqual(inactive_res["decision"], "deny")

      _write_file(
          os.path.join(clone_dir, ".workflow", "state", "10_ticket.md"),
          "# 10_ticket: GH-219\n",
      )
      # GH-331: 10_ticket.md alone without approved 20_plan.md stays denied
      ticket_only_res = guard.evaluate_tool_call({
          "workspacePaths": [clone_dir],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": "lib/gates/state_machine.py", "Content": "# x\n"},
          },
      })
      self.assertEqual(ticket_only_res["decision"], "deny", ticket_only_res)

      from lib.approval_state import ApprovalStateStore, compute_file_sha256
      from lib.gates.plan_validation import extract_planned_edit_paths

      clone_plan_path = os.path.join(clone_dir, ".workflow", "state", "20_plan.md")
      clone_plan_text = "### Specific Edits to Existing Files\n\n- `lib/gates/state_machine.py`\n"
      _write_file(clone_plan_path, clone_plan_text)
      ApprovalStateStore(os.path.join(clone_dir, ".workflow", "state")).record_plan_approval(
          compute_file_sha256(clone_plan_path),
          extract_planned_edit_paths(clone_plan_text, plugin_root=clone_dir),
      )
      active_res = guard.evaluate_tool_call({
          "workspacePaths": [clone_dir],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": "lib/gates/state_machine.py", "Content": "# x\n"},
          },
      })
      self.assertEqual(active_res["decision"], "allow", active_res)
      active_mk = guard.evaluate_tool_call({
          "workspacePaths": [clone_dir],
          "toolCall": {
              "name": "write_file",
              "args": {"Path": ".workflow/state/Makefile", "Content": "all:\n"},
          },
      })
      self.assertEqual(active_mk["decision"], "deny")

      # 2. Installed read-only plugin cache (no .git): always deny even if plan approved
      cache_dir = os.path.join(tmp, "plugin_cache")
      _write_file(
          os.path.join(cache_dir, "plugin.json"),
          json.dumps({"name": "makeflow", "version": "1.0.0"}),
      )
      _write_file(
          os.path.join(cache_dir, ".workflow", "state", "10_ticket.md"),
          "# 10_ticket: GH-219\n",
      )
      cache_plan_path = os.path.join(cache_dir, ".workflow", "state", "20_plan.md")
      cache_plan_text = "### Specific Edits to Existing Files\n\n- `lib/gates/state_machine.py`\n"
      _write_file(cache_plan_path, cache_plan_text)
      ApprovalStateStore(os.path.join(cache_dir, ".workflow", "state")).record_plan_approval(
          compute_file_sha256(cache_plan_path),
          extract_planned_edit_paths(cache_plan_text, plugin_root=cache_dir),
      )
      cache_res = guard.evaluate_tool_call({
          "workspacePaths": [cache_dir],
          "toolCall": {
              "name": "edit_file",
              "args": {
                  "Path": os.path.join(cache_dir, "lib", "gates", "state_machine.py")
              },
          },
      })
      self.assertEqual(cache_res["decision"], "deny")

      # 3. External consumer repo with .git/ directory: allow its own lib/config/__init__.py etc.
      consumer = os.path.join(tmp, "consumer_app")
      os.makedirs(consumer)
      _init_git_repo(consumer)
      for rel in ("lib/config/__init__.py", "lib/gates/state_machine.py", "hooks.json"):
        cons_res = guard.evaluate_tool_call({
            "workspacePaths": [consumer],
            "toolCall": {
                "name": "write_file",
                "args": {"Path": rel, "Content": "# app\n"},
            },
        })
        self.assertEqual(cons_res["decision"], "allow", (rel, cons_res))

  def test_transcript_spaces_and_shell_metacharacters_not_executed(
      self,
  ) -> None:
    """Verifies BLOCKER-2 passes transcript paths safely via environment."""
    from lib.gates.workflow_gates import WorkflowGatesScript, generate_state_makefile
    from mcp.server import handle_tools_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="feat/219-env")
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      mk_text = generate_state_makefile(repo)
      self.assertNotIn("--transcript $(TRANSCRIPT)", mk_text)
      self.assertNotIn("--ticket $(TICKET)", mk_text)

      state_dir = os.path.join(repo, ".workflow", "state")
      _write_archaeology_json(state_dir)
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)

      pwned = os.path.join(tmp, "pwned_marker")
      evil_dir = os.path.join(
          tmp, f"dir with spaces $(touch {pwned}); echo hi"
      )
      transcript = os.path.join(evil_dir, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Start"},
      )
      r_t20 = handle_tools_call(
          1,
          "workflow_advance_target",
          {
              "currentTarget": "T15",
              "nextTarget": "T20",
              "workspaceDir": repo,
              "transcriptPath": transcript,
              "evidence": {"skipMainFetch": True},
          },
      )
      self.assertFalse(r_t20["result"].get("isError"), r_t20)
      self.assertFalse(os.path.exists(pwned))

      _append_transcript_step(
          transcript,
          {"step_index": 2, "type": "USER_INPUT", "content": "Approved"},
      )
      r_t30 = handle_tools_call(
          2,
          "workflow_advance_target",
          {
              "currentTarget": "T20",
              "nextTarget": "T30",
              "workspaceDir": repo,
              "transcriptPath": transcript,
              "evidence": {"humanPlanApproved": True, "skipMainFetch": True},
          },
      )
      self.assertFalse(r_t30["result"].get("isError"), r_t30)
      self.assertFalse(os.path.exists(pwned))

  def test_strict_blockers_count_and_invalid_targets_never_raise(self) -> None:
    """Verifies BLOCKER-3 strict blockersCount and target validation without raising."""
    from lib.gates.state_machine import advance_workflow_target, run_makefile_advance
    from lib.gates.workflow_gates import WorkflowGatesScript
    from mcp.server import handle_tools_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="feat/219-strict")
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      state_dir = os.path.join(repo, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "40_critic_review.md"), "1 blocker\n"
      )
      _write_file(os.path.join(repo, "app.py"), "X = 1\n")
      _lock_approved_tree(repo)

      for bad_val in (-1, False, True, None, "0", 1.5):
        for next_t in ("T45", "T42"):
          ok_adv, msg_adv = advance_workflow_target(
              "T40",
              next_t,
              evidence={"blockersCount": bad_val, "skipMainFetch": True},
              workspace_dir=repo,
              state_dir=state_dir,
          )
          self.assertFalse(ok_adv, (bad_val, next_t, msg_adv))
          self.assertIn("BLOCKED:", msg_adv)

          ok_mk, msg_mk = run_makefile_advance(
              "T40",
              next_t,
              evidence={"blockersCount": bad_val, "skipMainFetch": True},
              workspace_dir=repo,
              state_dir=state_dir,
          )
          self.assertFalse(ok_mk, (bad_val, next_t, msg_mk))
          self.assertIn("BLOCKED:", msg_mk)

      for bad_curr, bad_next in (("T99", "T10"), ("T10", "T99")):
        ok_bad, msg_bad = run_makefile_advance(
            bad_curr,
            bad_next,
            workspace_dir=repo,
            state_dir=state_dir,
        )
        self.assertFalse(ok_bad)
        self.assertIn("BLOCKED:", msg_bad)
        mcp_bad = handle_tools_call(
            3,
            "workflow_advance_target",
            {
                "currentTarget": bad_curr,
                "nextTarget": bad_next,
                "workspaceDir": repo,
            },
        )
        self.assertTrue(mcp_bad["result"].get("isError"))

      for cli_val in ("-1", "abc"):
        cli_proc = _assert_make_rc(
            self,
            _run_make(
                repo, "approved-review", "FROM=T40", f"BLOCKERS={cli_val}"
            ),
            2,
        )
        self.assertIn("[SCAR-ID:", cli_proc.stderr)

  def test_prefix_env_make_pause_gate_bundling_and_turn_boundary(self) -> None:
    """Verifies BLOCKER-4 prefix KEY=VALUE make detection and override precedence."""
    from lib.guards.turn_boundary import read_gate_entry
    guard = _load_script_module("pre_tool_guard_b4", PRE_TOOL_SCRIPT)

    with tempfile.TemporaryDirectory() as ws:
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir)
      transcript = os.path.join(ws, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Plan"},
      )

      for bundled_cmd in (
          "TO=T20 make -f .workflow/state/Makefile advance && "
          "TO=T30 APPROVED=1 make -f .workflow/state/Makefile advance",
          "TO=T50 FROM=T45 APPROVED=1 make -f .workflow/state/Makefile advance"
          ' && git commit -m "x"',
      ):
        res = guard.evaluate_tool_call({
            "transcriptPath": transcript,
            "workspacePaths": [ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": bundled_cmd},
            },
        })
        self.assertEqual(res["decision"], "deny", bundled_cmd)
        self.assertIn("SCAR-PROC-0102", res["reason"])

      # Trailing Make argument overrides prefix env variable
      enter_cmd = "TO=T15 FROM=T15 make -f .workflow/state/Makefile advance TO=T20"
      enter_res = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {"name": "run_command", "args": {"CommandLine": enter_cmd}},
      })
      self.assertEqual(enter_res["decision"], "allow")
      self.assertEqual(read_gate_entry(state_dir)["gate"], "T20")
      self.assertEqual(read_gate_entry(state_dir)["transcriptPath"], transcript)

      same_turn = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "TO=T30 APPROVED=1 make -f .workflow/state/Makefile advance"
                  )
              },
          },
      })
      self.assertEqual(same_turn["decision"], "deny")

      _append_transcript_step(
          transcript,
          {"step_index": 2, "type": "USER_INPUT", "content": "Approved"},
      )
      next_turn = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "TO=T30 APPROVED=1 make -f .workflow/state/Makefile advance"
                  )
              },
          },
      })
      self.assertEqual(next_turn["decision"], "allow", next_turn)

  def test_brand_new_repo_intake_and_card_only_transitions_without_read_init_d(
      self,
  ) -> None:
    """Verifies Round 2 BLOCKER-1 card-only transitions without self-collision."""
    from lib.gates.state_machine import infer_current_target, read_active_target
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "fresh_repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="main")
      remote = os.path.join(tmp, "github.com", "hedges333", "fresh.git")
      os.makedirs(remote)
      _git(remote, "init", "--bare", "-q", "-b", "main")
      _git(repo, "remote", "add", "origin", remote)
      _git(repo, "push", "-q", "-u", "origin", "main")

      self.assertEqual(
          WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"]),
          0,
      )
      _git(repo, "checkout", "-q", "-b", "feat/219-first-intake")
      state_dir = os.path.join(repo, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "10_ticket.md"),
          "# 10_ticket: `GH-219`\n\n"
          "- **Ticket ID**: `GH-219`\n"
          "- **Title**: First intake without read-init-d\n",
      )
      self.assertEqual(infer_current_target(state_dir), "T10")
      _assert_make_rc(self, _run_make(repo, "ticket-assigned", "NO_FETCH=1"), 0)
      self.assertEqual(read_active_target(state_dir)["target"], "T10")

      def strip_state_tracking() -> None:
        for fname in (
            "active_target.json",
            "99_next_action.md",
            "gate_entry.json",
        ):
          fpath = os.path.join(state_dir, fname)
          if os.path.exists(fpath):
            os.unlink(fpath)

      # T15 -> T20 with 20_plan.md already written on disk
      strip_state_tracking()
      _write_archaeology_json(state_dir)
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
      self.assertEqual(infer_current_target(state_dir), "T20")
      _assert_make_rc(self, _run_make(repo, "approved-plan", "NO_FETCH=1"), 0)
      self.assertEqual(read_active_target(state_dir)["target"], "T20")

      # T20 -> T30 with 20_plan.md on disk (records approvals.json automatically)
      strip_state_tracking()
      self.assertEqual(infer_current_target(state_dir), "T20")
      _assert_make_rc(
          self,
          _run_make(repo, "implementation-diff", "APPROVED=1", "NO_FETCH=1"),
          0,
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T30")

      # T30 -> T40 even when prior round 40_critic_review.md exists
      strip_state_tracking()
      _write_file(
          os.path.join(state_dir, "40_critic_review.md"), "Round 1\n"
      )
      _write_tdd_report_json(state_dir)
      _write_file(os.path.join(repo, "mod.py"), "VAL = 1\n")
      _assert_make_rc(
          self,
          _run_make(repo, "verify-regression", "REGRESSION_CMD=true"),
          0,
      )
      _lock_approved_tree(repo)
      _assert_make_rc(
          self, _run_make(repo, "adversarial-review", "NO_FETCH=1"), 0
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T40")

      # T45 -> T50 with promoted 40_critic_review.json (APPROVED) and 50_commit_msg.txt on disk
      strip_state_tracking()
      _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0)
      _write_file(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "feat(state): support card-only inference\n\n"
          "- mod.py: add module constant.\n\n"
          "Closes #219\n",
      )
      self.assertEqual(infer_current_target(state_dir, next_target="T50"), "T45")
      _assert_make_rc(
          self, _run_make(repo, "commit", "APPROVED=1", "NO_FETCH=1"), 0
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T50")

  def test_denied_pre_tool_guard_never_mutates_gate_entry_on_disk(
      self,
  ) -> None:
    """Verifies Round 2 BLOCKER-2 Part A zero disk mutation on denied commands."""
    from lib.guards.turn_boundary import record_gate_entry
    guard = _load_script_module("pre_tool_guard_r2a", PRE_TOOL_SCRIPT)

    with tempfile.TemporaryDirectory() as ws:
      state_dir = os.path.join(ws, ".workflow", "state")
      os.makedirs(state_dir)
      transcript = os.path.join(ws, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Start"},
      )

      # 1. Denied command when gate_entry.json does not exist must not create it
      res_reset = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [ws],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile approved-plan FROM=T15"
                      " && git reset --hard"
                  )
              },
          },
      })
      self.assertEqual(res_reset["decision"], "deny")
      gate_file = os.path.join(state_dir, "gate_entry.json")
      self.assertFalse(os.path.exists(gate_file))

      # 2. Denied bundled git commit after T45 approval must leave gate_entry.json intact
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )
      record_gate_entry(state_dir, "T40", "T45", transcript_path=transcript)
      _append_transcript_step(
          transcript,
          {"step_index": 2, "type": "USER_INPUT", "content": "Review approved"},
      )
      with open(gate_file, "rb") as f:
        before_bytes = f.read()

      for bad_cmd in (
          "make -f .workflow/state/Makefile commit FROM=T45 APPROVED=1 && "
          "git commit -F .workflow/state/50_commit_msg.txt",
          "make -f .workflow/state/Makefile commit FROM=T45 APPROVED=1 && "
          "git reset --hard",
      ):
        denied = guard.evaluate_tool_call({
            "transcriptPath": transcript,
            "workspacePaths": [ws],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": bad_cmd},
            },
        })
        self.assertEqual(denied["decision"], "deny", bad_cmd)
        with open(gate_file, "rb") as f:
          self.assertEqual(f.read(), before_bytes, bad_cmd)

  def test_consecutive_pause_gates_pre_tool_guard_then_real_make_without_active_target(
      self,
  ) -> None:
    """Verifies Round 2 BLOCKER-2 Part B T45 -> T50 -> T60 PreToolUse + make."""
    from lib.gates.state_machine import (
        RenderCardSpec,
        read_active_target,
        render_next_action_card,
    )
    from lib.guards.turn_boundary import record_gate_entry
    from lib.gates.workflow_gates import WorkflowGatesScript

    guard = _load_script_module("pre_tool_guard_r2b", PRE_TOOL_SCRIPT)

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      remote = os.path.join(tmp, "github.com", "hedges333", "r2.git")
      os.makedirs(remote)
      _git(remote, "init", "--bare", "-q", "-b", "main")
      _init_git_repo(repo, branch="main")
      _git(repo, "remote", "add", "origin", remote)
      _git(repo, "push", "-q", "-u", "origin", "main")
      _git(repo, "checkout", "-q", "-b", "feat/219-r2-gates")

      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      state_dir = os.path.join(repo, ".workflow", "state")
      _write_file(
          os.path.join(state_dir, "10_ticket.md"),
          "# 10_ticket: `GH-219`\n\n- **Ticket ID**: `GH-219`\n",
      )
      _write_critic_review_json(state_dir, verdict="APPROVED", blocker_count=0)
      _write_file(
          os.path.join(state_dir, "50_commit_msg.txt"),
          "feat(state): consecutive pause gate verification\n\n"
          "- app.py: add application constant.\n\n"
          "Closes #219\n",
      )
      _write_file(os.path.join(repo, "app.py"), "READY = True\n")
      _assert_make_rc(
          self,
          _run_make(repo, "verify-regression", "REGRESSION_CMD=true"),
          0,
      )
      _lock_approved_tree(repo)

      # Simulate upgraded in-flight workspace at T45 without active_target.json
      render_next_action_card(
          RenderCardSpec(
              state_dir=state_dir,
              active_target="T45",
              previous_target="T40",
              workspace_dir=repo,
          )
      )
      self.assertIsNone(read_active_target(state_dir))

      transcript = os.path.join(tmp, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Start"},
      )
      _append_transcript_step(
          transcript,
          {
              "step_index": 2,
              "type": "PLANNER_RESPONSE",
              "content": (
                  "Target 45 review summary. Full report: `.workflow/state/40_critic_review.md`.\n\n"
                  "### 1. Intent\nScoped change matches ticket requirements.\n\n"
                  "### 2. Verification\nHermetic tests pass.\n\n"
                  "### 3. Architecture\nClean boundaries preserved.\n\n"
                  "### 4. Blast Radius\nNo sibling regressions.\n\n"
                  "### 5. Reviewer Defense\nDocumentation synced.\n\n"
                  "### 6. Immune Defenses & Crash Antibodies\nDefensive checks hold.\n"
              ),
              "tool_calls": [{
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "make -f .workflow/state/Makefile approved-review"
                          " BLOCKERS=0"
                      )
                  },
              }],
          },
      )
      record_gate_entry(state_dir, "T40", "T45", transcript_path=transcript)

      # Human approves T45, model emits T45 -> T50 command without FROM=
      _append_transcript_step(
          transcript,
          {"step_index": 3, "type": "USER_INPUT", "content": "Review approved"},
      )
      cmd_t50 = "make -f .workflow/state/Makefile commit APPROVED=1"
      _append_transcript_step(
          transcript,
          {
              "step_index": 4,
              "type": "PLANNER_RESPONSE",
              "tool_calls": [
                  {"name": "run_command", "args": {"CommandLine": cmd_t50}}
              ],
          },
      )
      g_t50 = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [repo],
          "toolCall": {"name": "run_command", "args": {"CommandLine": cmd_t50}},
      })
      self.assertEqual(g_t50["decision"], "allow", g_t50)
      _assert_make_rc(
          self, _run_make(repo, "commit", "APPROVED=1", "NO_FETCH=1"), 0
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T50")

      # Human approves T50, commit runs, then T50 -> T60 runs without FROM=
      _append_transcript_step(
          transcript,
          {"step_index": 5, "type": "USER_INPUT", "content": "Commit approved"},
      )
      _git(repo, "commit", "-q", "-F", os.path.join(state_dir, "50_commit_msg.txt"))
      cmd_t60 = "make -f .workflow/state/Makefile push APPROVED=1 NO_FETCH=1"
      _append_transcript_step(
          transcript,
          {
              "step_index": 6,
              "type": "PLANNER_RESPONSE",
              "tool_calls": [
                  {"name": "run_command", "args": {"CommandLine": cmd_t60}}
              ],
          },
      )
      g_t60 = guard.evaluate_tool_call({
          "transcriptPath": transcript,
          "workspacePaths": [repo],
          "toolCall": {"name": "run_command", "args": {"CommandLine": cmd_t60}},
      })
      self.assertEqual(g_t60["decision"], "allow", g_t60)
      _assert_make_rc(
          self, _run_make(repo, "push", "APPROVED=1", "NO_FETCH=1"), 0
      )
      self.assertEqual(read_active_target(state_dir)["target"], "T60")

  def test_read_init_d_restores_active_session_and_rejects_explicit_from_reset(
      self,
  ) -> None:
    """Verifies Round 3 BLOCKER-1 non-destructive read-init-d on active state."""
    from lib.gates.state_machine import read_active_target
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "repo")
      os.makedirs(repo)
      _init_git_repo(repo, branch="feat/219-restore")
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      state_dir = os.path.join(repo, ".workflow", "state")
      self._prepare_ticket_cards_standalone(state_dir)

      _assert_make_rc(self, _run_make(repo, "ticket-assigned", "NO_FETCH=1"), 0)
      _write_archaeology_json(state_dir)
      _assert_make_rc(
          self, _run_make(repo, "archaeology-verified", "NO_FETCH=1"), 0
      )
      os.unlink(os.path.join(state_dir, "active_target.json"))

      _assert_make_rc(self, _run_make(repo, "read-init-d", "NO_FETCH=1"), 0)
      self.assertEqual(read_active_target(state_dir)["target"], "T15")
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        self.assertIn("Active Target: Target 15", f.read())

      transcript = os.path.join(tmp, "transcript.jsonl")
      _append_transcript_step(
          transcript,
          {"step_index": 1, "type": "USER_INPUT", "content": "Plan"},
      )
      _write_file(os.path.join(state_dir, "20_plan.md"), _VALID_CANONICAL_PLAN)
      _assert_make_rc(
          self,
          _run_make(
              repo, "approved-plan", "NO_FETCH=1", f"TRANSCRIPT={transcript}"
          ),
          0,
      )
      gate_path = os.path.join(state_dir, "gate_entry.json")
      with open(gate_path, "rb") as f:
        gate_bytes = f.read()
      os.unlink(os.path.join(state_dir, "active_target.json"))

      _assert_make_rc(self, _run_make(repo, "read-init-d", "NO_FETCH=1"), 0)
      self.assertEqual(read_active_target(state_dir)["target"], "T20")
      with open(gate_path, "rb") as f:
        self.assertEqual(f.read(), gate_bytes)

      _assert_make_rc(
          self,
          _run_make(
              repo,
              "implementation-diff",
              "APPROVED=1",
              "NO_FETCH=1",
              f"TRANSCRIPT={transcript}",
          ),
          2,
      )

      _assert_make_rc(
          self, _run_make(repo, "read-init-d", "FROM=T20", "NO_FETCH=1"), 2
      )

  @staticmethod
  def _prepare_ticket_cards_standalone(state_dir: str) -> None:
    """Writes a minimal 10_ticket.md card into state_dir."""
    _write_file(
        os.path.join(state_dir, "10_ticket.md"),
        "# 10_ticket: `GH-219`\n\n"
        "- **Ticket ID**: `GH-219`\n"
        "- **Title**: Active restore verification\n",
    )

  def test_pre_tool_guard_invalid_edges_cli_variants_and_unwitnessed_entry(
      self,
  ) -> None:
    """Verifies Round 3 BLOCKER-2 gate_entry protection and CLI extraction."""
    from lib.guards.turn_boundary import read_gate_entry, record_gate_entry
    guard = _load_script_module("pre_tool_guard_r3b2", PRE_TOOL_SCRIPT)

    with tempfile.TemporaryDirectory() as tmp:
      # 1. Invalid edges and unapproved exits must not mutate gate_entry.json
      ws1 = os.path.join(tmp, "ws1")
      st1 = os.path.join(ws1, ".workflow", "state")
      os.makedirs(st1)
      tr1 = os.path.join(ws1, "transcript.jsonl")
      _append_transcript_step(
          tr1, {"step_index": 1, "type": "USER_INPUT", "content": "Go"}
      )
      record_gate_entry(st1, "T15", "T20", transcript_path=tr1)
      gate_file1 = os.path.join(st1, "gate_entry.json")
      with open(gate_file1, "rb") as f:
        t20_bytes = f.read()

      for noop_cmd in (
          "make -f .workflow/state/Makefile ticket-assigned",
          "make -f .workflow/state/Makefile approved-review",
          "make -f .workflow/state/Makefile read-init-d",
      ):
        guard.evaluate_tool_call({
            "transcriptPath": tr1,
            "workspacePaths": [ws1],
            "toolCall": {"name": "run_command", "args": {"CommandLine": noop_cmd}},
        })
        with open(gate_file1, "rb") as f:
          self.assertEqual(f.read(), t20_bytes, noop_cmd)

      record_gate_entry(st1, "T40", "T45", transcript_path=tr1)
      _append_transcript_step(
          tr1, {"step_index": 2, "type": "USER_INPUT", "content": "Approved"}
      )
      with open(gate_file1, "rb") as f:
        t45_bytes = f.read()
      guard.evaluate_tool_call({
          "transcriptPath": tr1,
          "workspacePaths": [ws1],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "make -f .workflow/state/Makefile commit"},
          },
      })
      with open(gate_file1, "rb") as f:
        self.assertEqual(f.read(), t45_bytes)

      # 2. --flag=value, -m scripts.workflow_gates --make-env, and .workflow/./state/Makefile
      for idx, enter_t60_cmd in enumerate((
          f"{sys.executable} scripts/workflow_gates.py --repo-root=. advance"
          " --from=T50 --to=T60 --approved=1",
          f"TO=T60 FROM=T50 APPROVED=1 {sys.executable} -m"
          " scripts.workflow_gates advance --make-env",
          "make -f .workflow/./state/Makefile push FROM=T50 APPROVED=1",
      )):
        ws_v = os.path.join(tmp, f"ws_var_{idx}")
        st_v = os.path.join(ws_v, ".workflow", "state")
        os.makedirs(st_v)
        tr_v = os.path.join(ws_v, "transcript.jsonl")
        _append_transcript_step(
            tr_v, {"step_index": 1, "type": "USER_INPUT", "content": "Commit ok"}
        )
        res_enter = guard.evaluate_tool_call({
            "transcriptPath": tr_v,
            "workspacePaths": [ws_v],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": enter_t60_cmd},
            },
        })
        self.assertEqual(res_enter["decision"], "allow", enter_t60_cmd)
        entry_v = read_gate_entry(st_v)
        self.assertIsNotNone(entry_v, enter_t60_cmd)
        self.assertEqual(entry_v["gate"], "T60")
        self.assertEqual(entry_v["transcriptPath"], tr_v)
        self.assertGreaterEqual(entry_v["entryStepIndex"], 0)

        for blocked_next in (
            "make -f .workflow/state/Makefile bot-quiescence APPROVED=1",
            "git push -u origin feat/219",
        ):
          res_blk = guard.evaluate_tool_call({
              "transcriptPath": tr_v,
              "workspacePaths": [ws_v],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": blocked_next},
              },
          })
          self.assertEqual(
              res_blk["decision"], "deny", (enter_t60_cmd, blocked_next)
          )

      # 3. Unwitnessed gate_entry.json (entryStepIndex == -1) must block same-turn exit
      ws_unw = os.path.join(tmp, "ws_unw")
      st_unw = os.path.join(ws_unw, ".workflow", "state")
      os.makedirs(st_unw)
      tr_unw = os.path.join(ws_unw, "transcript.jsonl")
      _append_transcript_step(
          tr_unw, {"step_index": 5, "type": "USER_INPUT", "content": "Earlier"}
      )
      record_gate_entry(st_unw, "T15", "T20", transcript_path="")
      unw_exit = guard.evaluate_tool_call({
          "transcriptPath": tr_unw,
          "workspacePaths": [ws_unw],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": (
                      "make -f .workflow/state/Makefile implementation-diff"
                      " APPROVED=1"
                  )
              },
          },
      })
      self.assertEqual(unw_exit["decision"], "deny", unw_exit)

  def test_ambient_cmd_and_scars_env_do_not_leak_into_verify_green(
      self,
  ) -> None:
    """Verifies Round 3 BLOCKER-3 Chesterton's Fence against CMD/SCARS leakage."""
    from lib.gates.workflow_gates import WorkflowGatesScript

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "tdd_repo")
      os.makedirs(repo)
      _init_git_repo(repo)
      _write_file(
          os.path.join(repo, "tests", "test_add.py"),
          "import unittest\nimport calc\n\n"
          "class T(unittest.TestCase):\n"
          "  def test_a(self):\n"
          "    self.assertEqual(calc.add(2, 3), 5)\n\n"
          "if __name__ == '__main__':\n  unittest.main()\n",
      )
      _git(repo, "add", "tests/test_add.py")
      _git(repo, "commit", "-q", "-m", "test: add failing calc test")
      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])

      test_cmd = f"{sys.executable} -m unittest tests/test_add.py"
      _assert_make_rc(
          self,
          _run_make(
              repo, "witness-red", "TEST_DIR=tests", f"TEST_CMD={test_cmd}"
          ),
          0,
      )

      _write_file(
          os.path.join(repo, "calc.py"), "def add(a, b):\n  return a + b\n"
      )
      polluted_env = dict(os.environ)
      polluted_env["CMD"] = "/bin/false"
      polluted_env["SCARS"] = "SCAR-BOGUS-99"
      r_green = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              ".workflow/state/Makefile",
              "verify-green",
              f"PYTHON={sys.executable}",
          ],
          cwd=repo,
          env=polluted_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(r_green.returncode, 0, r_green.stderr)

  def _assert_seven_consumers(
      self,
      repo: str,
      state_dir: str,
      lock_dir: str,
      expected: dict,
  ) -> None:
    """Asserts all 7 state consumers match expected lifecycle contract."""
    from lib.config import is_ticket_active
    from lib.guards.target90_guard import is_target_90_state_dir
    from lib.terminal_title import detect_issue_tag, detect_ticket_id
    from lib.workspace_mutex import WorkspaceMutex
    from mcp.server import handle_tools_call

    guard = _load_script_module("pre_tool_guard_matrix", PRE_TOOL_SCRIPT)
    self.assertEqual(is_ticket_active(state_dir), expected["active"])
    self.assertEqual(
        WorkspaceMutex(repo, lock_dir=lock_dir).is_session_active(
            {"pid": None, "ticket_id": "GH-219", "workspace_path": repo}
        ),
        expected["session_active"],
    )
    self.assertEqual(is_target_90_state_dir(state_dir), expected["t90"])
    self.assertEqual(detect_ticket_id(repo_root=repo), expected["ticket_id"])
    self.assertEqual(
        bool(detect_issue_tag(repo_root=repo)), expected["has_tag"]
    )

    ss_proc = subprocess.run(
        [sys.executable, SESSION_START_SCRIPT],
        input=json.dumps({"workspacePaths": [repo]}),
        text=True,
        capture_output=True,
        check=False,
    )
    self.assertIn(expected["session_substr"], ss_proc.stdout)

    mcp_state = handle_tools_call(
        99, "workflow_get_state", {"workspaceDir": repo}
    )
    mcp_payload = json.loads(mcp_state["result"]["content"][0]["text"])
    self.assertEqual(mcp_payload["status"], expected["mcp_status"])
    self.assertIs(mcp_payload["readyForIntake"], expected["mcp_ready"])
    self.assertEqual(
        len(mcp_payload["stateFiles"]), expected["mcp_cards_count"]
    )
    if "mcp_plan_approved" in expected:
      self.assertIs(
          mcp_payload["approvals"]["planApproved"],
          expected["mcp_plan_approved"],
      )

    gov_res = guard.evaluate_tool_call({
        "workspacePaths": [repo],
        "toolCall": {
            "name": "write_file",
            "args": {"Path": "lib/gates/state_machine.py", "Content": "# edit\n"},
        },
    })
    self.assertEqual(gov_res["decision"], expected["gov_decision"], gov_res)

  def test_two_ticket_lifecycle_matrix_across_all_readers_and_gates(
      self,
  ) -> None:
    """Verifies Round 4 2-ticket x 4-state x 7-consumer lifecycle matrix."""
    from lib.config import is_ticket_active
    from lib.gates.workflow_gates import WorkflowGatesScript
    from mcp.server import handle_tools_call

    with tempfile.TemporaryDirectory() as tmp:
      repo = os.path.join(tmp, "makeflow_repo")
      os.makedirs(repo)
      remote = os.path.join(tmp, "github.com", "hedges333", "matrix.git")
      os.makedirs(remote)
      _git(remote, "init", "--bare", "-q", "-b", "main")
      _init_git_repo(repo, branch="main")
      _write_file(
          os.path.join(repo, "plugin.json"),
          json.dumps({"name": "makeflow", "version": "1.0.0"}),
      )
      _git(repo, "add", "plugin.json")
      _git(repo, "commit", "-q", "-m", "chore: add makeflow plugin manifest")
      _git(repo, "remote", "add", "origin", remote)
      _git(repo, "push", "-q", "-u", "origin", "main")

      lock_dir = os.path.join(tmp, "locks")
      bin_dir = os.path.join(tmp, "bin")
      os.makedirs(bin_dir)
      fake_gh = os.path.join(bin_dir, "gh")
      _write_file(
          fake_gh,
          "#!/bin/sh\n"
          'if echo "$*" | grep -q "219"; then\n'
          '  echo \'{"assignees":[{"login":"alice"}],"labels":[{"name":"in-progress"}]}\'\n'
          "  exit 0\n"
          "fi\n"
          "exit 0\n",
      )
      os.chmod(fake_gh, 0o755)

      WorkflowGatesScript().execute(["--repo-root", repo, "init-makefile"])
      state_dir = os.path.join(repo, ".workflow", "state")

      # State 1: UNINITIALIZED (0-card clean workspace)
      _assert_make_rc(self, _run_make(repo, "read-init-d", "NO_FETCH=1"), 0)
      self.assertEqual(
          [f for f in os.listdir(state_dir) if f.endswith(".md")], []
      )
      self._assert_seven_consumers(
          repo,
          state_dir,
          lock_dir,
          {
              "active": False,
              "session_active": False,
              "t90": False,
              "ticket_id": "",
              "has_tag": False,
              "session_substr": "Workspace is clean and ready for Target 10 intake.",
              "mcp_status": "CLEAN",
              "mcp_ready": True,
              "mcp_cards_count": 0,
              "gov_decision": "deny",
          },
      )
      _assert_make_rc(self, _run_make(repo, "read-init-d", "FROM=T20"), 2)
      for src_t in ("T00", "T20"):
        bad_mcp = handle_tools_call(
            101,
            "workflow_advance_target",
            {
                "currentTarget": src_t,
                "nextTarget": "T00",
                "workspaceDir": repo,
                "evidence": {"allowInit": True, "explicitFrom": False},
            },
        )
        self.assertTrue(bad_mcp["result"].get("isError"), (src_t, bad_mcp))

      # Defensive check: unassigned Target 00 99_next_action.md is inactive
      unassigned_na = os.path.join(state_dir, "99_next_action.md")
      _write_file(
          unassigned_na,
          "# 99_next_action\n\n- Ticket: Unassigned (Ready for Intake)\n"
          "- Active Target: Target 00 (`read-init-d`)\n",
      )
      self.assertFalse(is_ticket_active(state_dir))
      os.unlink(unassigned_na)

      # State 2: ACTIVE_T10_T80 (Ticket #1 GH-219)
      _assert_make_rc(self, _run_make(repo, "check-intake"), 0)
      _git(repo, "checkout", "-q", "-b", "feat/219-first")
      _write_file(
          os.path.join(state_dir, "10_ticket.json"),
          json.dumps(
              {
                  "ticket_id": "GH-219",
                  "title": "[FEAT] Lifecycle matrix verification",
                  "url": "https://github.com/hedges333/makeflow-skill/issues/219",
              },
              indent=2,
          )
          + "\n",
      )
      _assert_make_rc(self, _run_make(repo, "ticket-assigned", "NO_FETCH=1"), 0)
      self._assert_seven_consumers(
          repo,
          state_dir,
          lock_dir,
          {
              "active": True,
              "session_active": True,
              "t90": False,
              "ticket_id": "GH-219",
              "has_tag": True,
              "session_substr": "2 state card(s)",
              "mcp_status": "ACTIVE",
              "mcp_ready": False,
              "mcp_cards_count": 2,
              "mcp_plan_approved": False,
              # GH-331: active ticket without approved 20_plan.md stays denied
              "gov_decision": "deny",
          },
      )

      # Approving a plan naming lib/gates/state_machine.py unlocks planned governance writes
      from lib.approval_state import ApprovalStateStore, compute_file_sha256
      from lib.gates.plan_validation import extract_planned_edit_paths

      matrix_plan = os.path.join(state_dir, "20_plan.md")
      matrix_plan_text = "### Specific Edits to Existing Files\n\n- `lib/gates/state_machine.py`\n"
      _write_file(matrix_plan, matrix_plan_text)
      ApprovalStateStore(state_dir).record_plan_approval(
          compute_file_sha256(matrix_plan),
          extract_planned_edit_paths(matrix_plan_text, plugin_root=repo),
      )
      self._assert_seven_consumers(
          repo,
          state_dir,
          lock_dir,
          {
              "active": True,
              "session_active": True,
              "t90": False,
              "ticket_id": "GH-219",
              "has_tag": True,
              "session_substr": "3 state card(s)",
              "mcp_status": "ACTIVE",
              "mcp_ready": False,
              "mcp_cards_count": 3,
              "mcp_plan_approved": True,
              "gov_decision": "allow",
          },
      )

      transcript = os.path.join(tmp, "matrix_transcript.jsonl")
      _append_transcript_step(
          transcript, {"step_index": 1, "type": "USER_INPUT", "content": "Go"}
      )
      _write_bot_triage_json(state_dir, hosting_mode="GITHUB", ready_to_land=True)
      _assert_make_rc(
          self,
          _run_make(
              repo,
              "ready-to-land",
              "FROM=T70",
              "NO_FETCH=1",
              f"TRANSCRIPT={transcript}",
          ),
          0,
      )
      _append_transcript_step(
          transcript,
          {"step_index": 2, "type": "USER_INPUT", "content": "Land"},
      )
      _assert_make_rc(
          self,
          _run_make(
              repo,
              "land",
              "APPROVED=1",
              "NO_FETCH=1",
              f"TRANSCRIPT={transcript}",
          ),
          0,
      )

      # State 3: ACTIVE_T90 on main (merged, before finish)
      _git(repo, "checkout", "-q", "main")
      _git(repo, "branch", "-D", "-q", "feat/219-first")
      _assert_make_rc(
          self, _run_make(repo, "codified-scars-consolidated", "NO_FETCH=1"), 0
      )
      self._assert_seven_consumers(
          repo,
          state_dir,
          lock_dir,
          {
              "active": True,
              "session_active": True,
              "t90": True,
              "ticket_id": "GH-219",
              "has_tag": True,
              "session_substr": "5 state card(s)",
              "mcp_status": "ACTIVE",
              "mcp_ready": False,
              "mcp_cards_count": 5,
              "mcp_plan_approved": True,
              "gov_decision": "allow",
          },
      )

      # State 4: COMPLETED -> read-init-d -> Ticket #2 check-intake -> Ticket #2 ACTIVE
      from lib.scars.closeout import seal_scar_mining_receipt

      seal_scar_mining_receipt(
          state_dir,
          disposition="dismissed",
          axis="axis2",
          reason="Test fixture closeout.",
      )
      _assert_make_rc(self, _run_make(repo, "finish", "NO_FETCH=1"), 0)
      self._assert_seven_consumers(
          repo,
          state_dir,
          lock_dir,
          {
              "active": False,
              "session_active": False,
              "t90": False,
              "ticket_id": "",
              "has_tag": False,
              "session_substr": "Workspace is clean and ready for Target 10 intake.",
              "mcp_status": "COMPLETE",
              "mcp_ready": True,
              "mcp_cards_count": 1,
              "gov_decision": "deny",
          },
      )

      _assert_make_rc(self, _run_make(repo, "read-init-d", "NO_FETCH=1"), 0)
      with open(
          os.path.join(state_dir, "99_next_action.md"), "r", encoding="utf-8"
      ) as f:
        fin_na = f.read()
      self.assertIn("# Target 90 Finished: COMPLETE", fin_na)
      self.assertNotIn("(In Progress)", fin_na)
      self.assertFalse(is_ticket_active(state_dir))
      _assert_make_rc(self, _run_make(repo, "read-init-d", "FROM=T20"), 2)

      # Next ticket check-intake on main with fake gh that would reject GH-219
      gh_env = dict(os.environ)
      gh_env["PATH"] = f"{bin_dir}:{gh_env.get('PATH', '')}"
      intake2 = subprocess.run(
          [
              "make",
              "-s",
              "-f",
              ".workflow/state/Makefile",
              "check-intake",
              f"PYTHON={sys.executable}",
          ],
          cwd=repo,
          env=gh_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(intake2.returncode, 0, intake2.stderr)

      # Ticket #2 starts cleanly
      _git(repo, "checkout", "-q", "-b", "feat/local-2-second")
      _write_file(
          os.path.join(state_dir, "10_ticket.md"),
          "# 10_ticket: `LOCAL-2`\n\n"
          "- **Ticket ID**: `LOCAL-2`\n"
          "- **Title**: Second ticket after finish\n",
      )
      _assert_make_rc(self, _run_make(repo, "ticket-assigned", "NO_FETCH=1"), 0)
      self.assertTrue(is_ticket_active(state_dir))


if __name__ == "__main__":
  unittest.main()

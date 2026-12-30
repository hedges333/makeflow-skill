"""Test suite for SessionStart, PreToolUse lifecycle, Target 90 hooks, and MCP parity."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from tests.hooks_test_helpers import (
    MCP_SERVER,
    PRE_TOOL,
    SESSION_START,
    _clean_hook_env,
    _isolated_hook_dirs,
    _load_module,
    run_hook,
)


class TestHooksLifecycleAndParity(unittest.TestCase):
  """Test suite for SessionStart, PreToolUse, MCP parity, and isolation (GH-205)."""

  def test_pre_tool_guard(self):
    """Verifies PreToolUse database, destructive Git, and milestone gate checks in isolation (GH-269)."""
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      def _run_isolated_case(cmd):
        return run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )

      # 1. Hostname with 'production' is denied
      r1 = _run_isolated_case("psql -h production.db.internal myapp")
      assert r1["decision"] == "deny", r1
      assert (
          "Blocked database command targeting a production host"
          in r1["reason"]
      ), r1

      # 2. Underscore database name 'myapp_prod' with mariadb is denied
      r2 = _run_isolated_case("mariadb -u root myapp_prod")
      assert r2["decision"] == "deny", r2
      assert (
          "Blocked database command with production name 'prod'"
          in r2["reason"]
      ), r2

      # 3. Safe *_test database and 'product' table name are allowed
      r3 = _run_isolated_case(
          "psql -h localhost myapp_test -c 'SELECT * FROM product'"
      )
      assert r3["decision"] == "allow", r3

      # 4. Force-push to main is denied
      r4 = _run_isolated_case("git push --force origin main")
      assert r4["decision"] == "deny", r4
      assert "Blocked force-push command" in r4["reason"], r4

    # 5. git commit checks workspacePaths/.workflow/state/ even when cwd is isolated
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, fake_home, env):
      r5_missing = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "git commit -m 'feat: add test'"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r5_missing["decision"] == "force_ask"
      assert "missing" in r5_missing["reason"]

      from lib.approval_state import ApprovalStateStore

      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )

      r5_present = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "git commit -m 'feat: add test' -m 'Ticket: LOCAL-1'"
                      )
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r5_present["decision"] == "force_ask", r5_present
      assert "present" in r5_present["reason"]

      # Regression test for BLOCKER-2: Realistic 99_next_action.md with static milestone list
      with open(
          os.path.join(state_dir, "10_ticket.json"), "w", encoding="utf-8"
      ) as f:
        json.dump(
            {
                "ticket_id": "GH-42",
                "title": "Fix auth timeout",
                "source": "github",
            },
            f,
        )
      with open(
          os.path.join(state_dir, "99_next_action.md"), "w", encoding="utf-8"
      ) as f:
        f.write(
            "# 99_next_action: Live Memento Readerboard\n\n"
            "- Ticket: [GH-42: Fix auth timeout](https://github.com/org/repo/issues/42)\n"
            "- Branch: feat/42-auth-timeout\n"
            "- Active Target: Target 50 (commit)\n"
            "- Last Completed Step: Target 45 (approved-review)\n\n"
            "## Milestone Progress\n"
            "- [x] T00: read-init-d\n"
            "- [x] T10: ticket-assigned\n"
            "- [x] T15: archaeology-verified\n"
            "- [x] T20: approved-plan\n"
            "- [x] T30: implementation-diff\n"
            "- [x] T40: adversarial-review\n"
            "- [x] T45: approved-review\n"
            "- [>] T50: commit\n"
            "- [ ] T60: push\n"
            "- [ ] T70: bot-quiescence\n"
            "- [ ] T75: ready-to-land\n"
            "- [ ] T80: land\n"
            "- [ ] T90: finish (History Ledger)\n"
        )

      r5_milestones_present = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "git commit -m 'feat: regular feature commit (closes #42)'"
                      )
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r5_milestones_present["decision"] == "force_ask", r5_milestones_present
      assert "Target 50 Commit Gate" in r5_milestones_present["reason"]
      assert "Target 90 History Ledger Gate" not in r5_milestones_present["reason"]
      assert "present" in r5_milestones_present["reason"]

      # Active Target 50 remote commit missing issue trailer is denied (GH-292)
      r5_missing_trailer = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "git commit -m 'feat: regular feature commit'"
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r5_missing_trailer["decision"] == "deny", r5_missing_trailer
      assert "INVALID_COMMIT_MESSAGE_CONTRACT" in r5_missing_trailer["reason"]

      # Also test missing review approval in presence of 99_next_action.md
      ApprovalStateStore(state_dir).clear_review_approval()
      r5_milestones_missing = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "git commit -m 'feat: regular feature commit (closes #42)'"
                      )
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r5_milestones_missing["decision"] == "force_ask", r5_milestones_missing
      assert "Target 50 Commit Gate" in r5_milestones_missing["reason"]
      assert "Target 90 History Ledger Gate" not in r5_milestones_missing["reason"]
      assert "missing" in r5_milestones_missing["reason"]

      # Restore canonical review approval in approvals.json
      ApprovalStateStore(state_dir).record_review_approval(
          review_round=1, locked_tree_sha=""
      )

      # 6. git push and gh pr merge always prompt with force_ask
      r6 = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "git push -u origin feat/1-test"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r6["decision"] == "force_ask"

      r7 = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "gh pr merge 1 --squash"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r7["decision"] == "force_ask"

      # 6b. Target 90 History Ledger commit and push gates
      # a) Commit with docs(history): message returns Target 90 History Ledger Gate
      r_t90_commit_msg = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "git commit -m 'docs(history): record GH-4'"
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r_t90_commit_msg["decision"] == "force_ask"
      assert "Target 90 History Ledger Gate" in r_t90_commit_msg["reason"]
      assert "Target 50 Commit Gate" not in r_t90_commit_msg["reason"]

      # Commit under Target 90 state card (99_next_action.md indicating Target 90)
      with open(
          os.path.join(state_dir, "99_next_action.md"), "w", encoding="utf-8"
      ) as f:
        f.write("# 99_next_action\n- Active Target: Target 90 (finish)\n")

      r_t90_commit_state = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "git commit -m 'chore: update ledger'"
                          " .workflow/history.json"
                      )
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r_t90_commit_state["decision"] == "force_ask"
      assert "Target 90 History Ledger Gate" in r_t90_commit_state["reason"]
      assert "Target 50 Commit Gate" not in r_t90_commit_state["reason"]

      # b) Push command on branch main under Target 90 state returns Target 90 History Push Gate
      r_t90_push = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "git push origin main"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r_t90_push["decision"] == "force_ask"
      assert "Target 90 History Push Gate" in r_t90_push["reason"]
      assert "Target 60 Push Gate" not in r_t90_push["reason"]

      # 7. Configured prodDatabases, prodHosts, and testDatabases in .workflow/config.json
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "database": {
                    "prodDatabases": ["billing_live"],
                    "testDatabases": ["myapp_test"],
                    "prodHosts": ["db.company.internal"],
                }
            },
            f,
        )

      r8_custom_prod = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "psql -h localhost billing_live"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r8_custom_prod["decision"] == "deny"

      r9_custom_host = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "psql -h db.company.internal myapp_test"},
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r9_custom_host["decision"] == "deny"

      r10_test_db_prod_col = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "psql -h localhost myapp_test -c 'SELECT prod FROM items'"
                      )
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r10_test_db_prod_col["decision"] == "allow"

      r10_prod_host_still_denied = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "psql -h prod.db.internal myapp_test -c 'SELECT 1'"
                      )
                  },
              },
          },
          cwd=hook_cwd,
          env=env,
      )
      assert r10_prod_host_still_denied["decision"] == "deny"

      # 8. Environment variable database overrides
      custom_env = _clean_hook_env(
          fake_home,
          MAKEFILE_WORKFLOW_PROD_DBS="core_live,analytics_main",
          MAKEFILE_WORKFLOW_TEST_DBS="analytics_sandbox",
          MAKEFILE_WORKFLOW_PROD_HOSTS="rds.live.internal",
      )

      r11_env_prod = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "psql -h localhost core_live"},
              },
          },
          cwd=hook_cwd,
          env=custom_env,
      )
      assert r11_env_prod["decision"] == "deny"

      r11_env_host = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": "psql -h rds.live.internal analytics_sandbox"
                  },
              },
          },
          cwd=hook_cwd,
          env=custom_env,
      )
      assert r11_env_host["decision"] == "deny"

      r11_env_test = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {
                      "CommandLine": (
                          "psql -h localhost analytics_sandbox -c 'SELECT prod FROM events'"
                      )
                  },
              },
          },
          cwd=hook_cwd,
          env=custom_env,
      )
      assert r11_env_test["decision"] == "allow"

      # 9. Compound commands, quoted/PGHOST/host= flags, hyphenated names, multi-DB args, URI userinfo@, and non-string JSON items
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "database": {
                    "prodDatabases": [1, True, None, "billing-live"],
                    "testDatabases": [1, False, None, "myapp_test", "billing"],
                    "prodHosts": [1, None, "db.company.internal"],
                }
            },
            f,
        )

      for blocked_cmd in (
          "pg_dump myapp_prod | psql myapp_test",
          "psql myapp_test -c 'SELECT 1' && psql myapp_prod -c 'DROP TABLE users'",
          'psql -h "prod.db.internal" myapp_test',
          "psql --host='prod.db.internal' myapp_test",
          "PGHOST=prod.db.internal psql myapp_test",
          "psql -hprod.db.internal myapp_test",
          'psql "host=prod.db.internal dbname=myapp_test"',
          "psql -h localhost billing-prod",
          "psql -h localhost billing-live",
          "pg_restore -d myapp_prod myapp_test.dump",
          'sqlite3 prod.db ".backup myapp_test.db"',
          "psql -h 127.0.0.1 myapp_prod",
      ):
        res_blocked = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": blocked_cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        assert res_blocked["decision"] == "deny", (
            f"Expected deny for '{blocked_cmd}', got {res_blocked}"
        )

      for allowed_cmd in (
          'psql "postgresql://prod_user:secret@localhost:5432/myapp_test" -c "SELECT prod FROM items"',
          "psql -h 127.0.0.1 myapp_test -c 'SELECT 1; SELECT prod FROM items'",
          'sqlite3 myapp_test.db "SELECT prod FROM items"',
      ):
        res_allowed = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": allowed_cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        assert res_allowed["decision"] == "allow", (
            f"Expected allow for '{allowed_cmd}', got {res_allowed}"
        )

    print("✔ PreToolUse hook assertions passed.")


  def test_session_start(self):
    """Verifies SessionStart config loading, env overrides, and ticket lifecycle in isolation (GH-269)."""
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, fake_home, env):
      # 1. Valid config with models and database lists
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      with open(os.path.join(state_dir, "10_ticket.md"), "w", encoding="utf-8") as f:
        f.write("# Ticket 1\n")
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "workers": {
                    "adversarial-critic": {
                        "mode": "subagent",
                        "model": "gemini-4-argon-high",
                    }
                },
                "ci": {
                    "quiescenceSeconds": 45,
                    "pollIntervalSeconds": 15,
                },
                "database": {
                    "prodDatabases": ["billing_live", 1, None],
                    "testDatabases": ["billing_test"],
                },
            },
            f,
        )

      res = run_hook(
          SESSION_START,
          {"workspacePaths": [ws_dir]},
          cwd=hook_cwd,
          env=env,
      )
      steps = res.get("injectSteps", [])
      assert len(steps) == 1
      msg = steps[0]["systemMessage"]["systemMessage"]
      assert "1 state card(s)" in msg
      assert "gemini-4-argon-high" in msg
      assert "billing_live" in msg
      assert "None" not in msg
      assert "ci.quiescence=45s" in msg
      assert "ci.poll=15s" in msg

      # 1b. Single-item partial config override (preserves default poll interval)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump({"ci": {"quiescenceSeconds": 20}}, f)

      res_partial = run_hook(
          SESSION_START,
          {"workspacePaths": [ws_dir]},
          cwd=hook_cwd,
          env=env,
      )
      msg_partial = res_partial["injectSteps"][0]["systemMessage"]["systemMessage"]
      assert "ci.quiescence=20s" in msg_partial
      assert "ci.poll=30s" in msg_partial

      # 2. Environment variable database overrides in SessionStart
      env_override = _clean_hook_env(
          fake_home,
          MAKEFILE_WORKFLOW_PROD_DBS="warehouse_live",
          MAKEFILE_WORKFLOW_TEST_DBS="warehouse_test",
          MAKEFILE_WORKFLOW_PROD_HOSTS="warehouse.internal",
          MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS="25",
          MAKEFILE_WORKFLOW_CI_POLL_INTERVAL="5",
      )
      res_env = run_hook(
          SESSION_START,
          {"workspacePaths": [ws_dir]},
          cwd=hook_cwd,
          env=env_override,
      )
      msg_env = res_env["injectSteps"][0]["systemMessage"]["systemMessage"]
      assert "warehouse_live" in msg_env
      assert "warehouse_test" in msg_env
      assert "warehouse.internal" in msg_env
      assert "ci.quiescence=25s" in msg_env
      assert "ci.poll=5s" in msg_env

      # 3. Malformed or non-dict config values must never drop Target 00 state card restoration
      for bad_cfg_raw in (
          "{not valid json",
          json.dumps(["not", "a", "dict"]),
          json.dumps({"workers": None, "database": "invalid_string"}),
          json.dumps({"workers": "bad", "database": {"prodDatabases": "not_a_list"}}),
      ):
        with open(
            os.path.join(ws_dir, ".workflow", "config.json"),
            "w",
            encoding="utf-8",
        ) as f:
          f.write(bad_cfg_raw)
        res_bad = run_hook(
            SESSION_START,
            {"workspacePaths": [ws_dir]},
            cwd=hook_cwd,
            env=env_override,
        )
        steps_bad = res_bad.get("injectSteps", [])
        assert len(steps_bad) == 1, f"Dropped state card prompt on {bad_cfg_raw}"
        assert "1 state card(s)" in steps_bad[0]["systemMessage"]["systemMessage"]

      # 4. GH-152: SessionStart must not emit external simple-english plugin or ASD-STE100 advisories
      with tempfile.TemporaryDirectory(prefix="fake_home_") as se_fake_home:
        env_no_se = _clean_hook_env(se_fake_home)
        res_no_se = run_hook(
            SESSION_START,
            {"workspacePaths": [ws_dir]},
            cwd=hook_cwd,
            env=env_no_se,
        )
        msg_no_se = res_no_se["injectSteps"][0]["systemMessage"]["systemMessage"]
        assert "simple-english" not in msg_no_se.lower()
        assert "asd-ste100" not in msg_no_se.lower()

      # 5. GH-74: Ticket lifecycle and clean intake check in SessionStart
      # 5a. Empty state directory reports clean and ready for Target 10 intake
      with tempfile.TemporaryDirectory() as empty_ws:
        empty_state = os.path.join(empty_ws, ".workflow", "state")
        os.makedirs(empty_state)
        res_empty = run_hook(
            SESSION_START,
            {"workspacePaths": [empty_ws]},
            cwd=hook_cwd,
            env=env,
        )
        steps_empty = res_empty.get("injectSteps", [])
        assert len(steps_empty) == 1
        msg_empty = steps_empty[0]["systemMessage"]["systemMessage"]
        assert "clean and ready for Target 10 intake" in msg_empty
        assert "Call workflow_get_state at Target 00" not in msg_empty
        assert "loaded configuration" not in msg_empty

      # 5b. Completed ticket (99_next_action.md indicating COMPLETE) reports clean intake readiness
      with tempfile.TemporaryDirectory() as completed_ws:
        comp_state = os.path.join(completed_ws, ".workflow", "state")
        os.makedirs(comp_state)
        with open(os.path.join(comp_state, "10_ticket.md"), "w", encoding="utf-8") as f:
          f.write("# Ticket Intake: GH-10\n")
        with open(os.path.join(comp_state, "99_next_action.md"), "w", encoding="utf-8") as f:
          f.write("# Target 90 Finished: COMPLETE\n- Status: COMPLETE (make finish satisfied)\n")
        res_comp = run_hook(
            SESSION_START,
            {"workspacePaths": [completed_ws]},
            cwd=hook_cwd,
            env=env,
        )
        steps_comp = res_comp.get("injectSteps", [])
        assert len(steps_comp) == 1
        msg_comp = steps_comp[0]["systemMessage"]["systemMessage"]
        assert "clean and ready for Target 10 intake" in msg_comp
        assert "Call workflow_get_state at Target 00" not in msg_comp
        assert "loaded configuration" not in msg_comp

      # 5c. Active ticket in progress reports state cards and prompts Target 00
      with tempfile.TemporaryDirectory() as active_ws:
        active_state = os.path.join(active_ws, ".workflow", "state")
        os.makedirs(active_state)
        with open(os.path.join(active_state, "10_ticket.md"), "w", encoding="utf-8") as f:
          f.write("# Ticket Intake: GH-11\n")
        with open(os.path.join(active_state, "99_next_action.md"), "w", encoding="utf-8") as f:
          f.write("# 99_next_action: Live Memento Readerboard\n- Active Target: Target 15\n- Last Completed Step: Target 10\n")
        res_active = run_hook(
            SESSION_START,
            {"workspacePaths": [active_ws]},
            cwd=hook_cwd,
            env=env,
        )
        steps_active = res_active.get("injectSteps", [])
        assert len(steps_active) == 1
        msg_active = steps_active[0]["systemMessage"]["systemMessage"]
        assert "2 state card(s)" in msg_active
        assert "Call workflow_get_state at Target 00" in msg_active
        assert "loaded configuration" not in msg_active

    print("✔ SessionStart hook assertions passed.")


  def test_hook_mcp_parity(self):
    """Verifies hook and MCP Git guard parity with an isolated empty state directory (GH-269)."""
    guard_mod = _load_module("pre_tool_guard", PRE_TOOL)
    mcp_mod = _load_module("mcp_server", MCP_SERVER)

    parity_commands = (
        "git reset --hard",
        "git -- reset --hard",
        "git clean -fd",
        "git clean -n --no-dry-run -fd",
        "git clean -nd",
        "git checkout -- README.md",
        "git checkout --ours README.md",
        "git checkout main 2>&1",
        "git checkout main 2>/dev/null",
        "git 2>&1 reset --hard",
        "git restore README.md",
        "git restore --staged README.md",
        "git restore --staged --no-staged README.md",
        "git stash drop",
        "git update-ref --stdin",
        "git push --force origin feat/2-test",
        "git push --mirror origin",
        "git push -u origin feat/2-test",
        "git --no-pager push --force origin main",
        "git push --force-with-lease origin main",
        "git push origin +HEAD:main",
        "git push --force-if-includes origin main",
        "git push origin +main",
        'git -C . commit -m "bypass"',
        "git --exec-path /path reset --hard",
        'git --exec-path /path commit -m "test"',
        "git --attr-source HEAD reset --hard",
        'git --attr-source HEAD commit -m "test"',
        "git rebase main",
        "git branch -D feat/old",
        "git branch -M old main",
        "git branch -d feat/1-done",
        'git commit -m "feat: add guard"',
        "git commit -m 'docs(changelog): update unreleased notes'",
        "git commit -m 'docs(release): cut v1.5.0'",
        "git commit -m 'chore(release): bump manifests to v1.5.0'",
        "git commit -m 'docs(scars): add project scar'",
        "git commit -m 'chore: add local scar' .workflow/scars/local.md",
        "git commit -m 'feat: add api' CHANGELOG.md",
        "git commit -m 'feat(hooks): handle docs(changelog): commits'",
        "git commit -m 'fix(ledger): handle .workflow/history'",
        "git commit -m 'docs(changelog): document fix: edge case'",
        "git commit -S -m 'docs(changelog): signed update'",
        "git commit -m 'docs(changelog): sneak' src/app.py",
        "git commit -am 'docs(changelog): update unreleased notes'",
        "git commit --all -m 'docs(release): cut v1.5.0'",
        "git commit -S src/app.py -m 'docs(changelog): sneak'",
        "git commit --amend -m 'docs(changelog): amend'",
        "git rm src/app.py && git commit -m 'docs(changelog): remove'",
        "# docs(changelog): note\ngit commit -m 'feat: unreviewed'",
        "git commit -m 'docs(changelog): a' && git commit -m 'feat: b'",
        "gh pr merge 2 --squash",
        'for f in README.md; do git checkout -- "$f"; done',
        'sh -c -- "git reset --hard"',
        'eval "git reset --hard"',
        'env -S "git reset --hard"',
        "# Don't fail\ngit reset --hard",
        "echo $'a\\'b';git reset --hard",
    )

    with tempfile.TemporaryDirectory() as tmp_state_dir:
      for cmd in parity_commands:
        hook_res = guard_mod.evaluate_git_command(
            cmd, has_review=True, state_dir=tmp_state_dir
        )
        mcp_safe, mcp_reason = mcp_mod.evaluate_git_safety(
            cmd, state_dir=tmp_state_dir
        )
        assert (hook_res["decision"] == "deny") == (not mcp_safe), (
            f"Deny parity mismatch on '{cmd}': hook={hook_res}, mcp=({mcp_safe}, {mcp_reason})"
        )
        assert (hook_res["decision"] == "force_ask") == (
            mcp_safe and mcp_reason.startswith("Requires human operator approval")
        ), (
            f"Gate parity mismatch on '{cmd}': hook={hook_res}, mcp=({mcp_safe}, {mcp_reason})"
        )
        hook_is_t90 = "Target 90 History Ledger Gate" in hook_res.get("reason", "")
        mcp_is_t90 = "Target 90 History Ledger Gate" in mcp_reason
        assert hook_is_t90 == mcp_is_t90, (
            f"Target 90 vs 50 parity mismatch on '{cmd}': hook={hook_res}, mcp=({mcp_safe}, {mcp_reason})"
        )

    print("✔ Hook and MCP Git guard parity assertions passed.")


  def test_plugin_directory_isolation(self):
    """Tests that plugin installation directory never leaks state cards or host config (GH-269)."""
    guard_mod = _load_module("pre_tool_guard", PRE_TOOL)

    with (
        tempfile.TemporaryDirectory() as mock_plugin_dir,
        tempfile.TemporaryDirectory() as ws_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      clean_env = _clean_hook_env(fake_home)
      # 1. Setup mock plugin directory with leftover state cards
      with open(os.path.join(mock_plugin_dir, "plugin.json"), "w", encoding="utf-8") as f:
        json.dump({"name": "makeflow"}, f)
      plugin_state = os.path.join(mock_plugin_dir, ".workflow", "state")
      os.makedirs(plugin_state)
      with open(os.path.join(plugin_state, "10_ticket.md"), "w", encoding="utf-8") as f:
        f.write("# Ticket\n- Ticket ID: GH-999\n")
      with open(os.path.join(plugin_state, "99_next_action.md"), "w", encoding="utf-8") as f:
        f.write("# Target 90 Finished: COMPLETE\n- Status: COMPLETE (make finish satisfied)\n- Active Target: Target 90\n")
      from lib.approval_state import ApprovalStateStore

      ApprovalStateStore(plugin_state).record_review_approval(
          review_round=1, locked_tree_sha=""
      )

      # 2. Test session_start: pristine workspace reports ZERO cards and does not mention plugin state cards
      res = run_hook(
          SESSION_START,
          {"workspacePaths": [ws_dir]},
          cwd=mock_plugin_dir,
          env=clean_env,
      )
      if "injectSteps" in res:
        msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        assert "state card(s)" not in msg, f"Leaked state cards into session message: {msg}"
        assert "GH-999" not in msg
        assert "loaded configuration" not in msg

      # 3. Test pre_tool_guard: commit in pristine workspace is Target 50, NOT Target 90
      commit_res = run_hook(
          PRE_TOOL,
          {
              "workspacePaths": [ws_dir],
              "toolCall": {
                  "name": "run_command",
                  "args": {"CommandLine": "git commit -m 'feat: test isolation'"},
              },
          },
          cwd=mock_plugin_dir,
          env=clean_env,
      )
      assert commit_res["decision"] == "force_ask"
      assert "Target 50 Commit Gate" in commit_res["reason"], f"Wrong gate: {commit_res['reason']}"
      assert "Target 90" not in commit_res["reason"]

      # 4. Test resolve_state_dir: strictly returns workspace state, never plugin dir
      with mock.patch.dict(os.environ, clean_env, clear=True):
        state_dir = guard_mod.resolve_state_dir({"workspacePaths": [ws_dir]})
        assert state_dir == os.path.join(ws_dir, ".workflow", "state")
        assert state_dir != plugin_state

        # When workspacePaths is empty and cwd is plugin directory, resolve_state_dir returns ""
        old_cwd = os.getcwd()
        try:
          os.chdir(mock_plugin_dir)
          state_dir_no_ws = guard_mod.resolve_state_dir({})
          assert state_dir_no_ws == "", f"Expected empty string, got: {state_dir_no_ws}"
        finally:
          os.chdir(old_cwd)

    print("✔ Plugin directory state isolation assertions passed.")

class TestTarget90ScarsHook(unittest.TestCase):
  """Unit tests for Target 90 .workflow/scars/ and docs(scars): detection (GH-93)."""

  def test_detect_target_90_recognizes_workflow_scars_and_docs_scars(self):
    guard_mod = _load_module("pre_tool_guard", PRE_TOOL)
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(state_dir, "99_next_action.md"), "w", encoding="utf-8"
      ) as f:
        f.write("# 99_next_action\n- Active Target: Target 90 (finish)\n")

      is_hist_1, is_t90_1 = guard_mod._detect_target_90(
          "git commit -m 'docs(scars): record project lesson' .workflow/scars/local.md",
          state_dir=state_dir,
      )
      self.assertTrue(is_hist_1)
      self.assertTrue(is_t90_1)

      is_hist_2, is_t90_2 = guard_mod._detect_target_90(
          "git commit -m 'chore: add local scar' .workflow/scars/auth.md",
          state_dir=state_dir,
      )
      self.assertTrue(is_hist_2)
      self.assertTrue(is_t90_2)

      is_hist_3, is_t90_3 = guard_mod._detect_target_90(
          "git commit -m 'docs(scars): add project scar'",
          state_dir=state_dir,
      )
      self.assertTrue(is_hist_3)
      self.assertTrue(is_t90_3)

      # Negative check: normal feature commit does not match history/scars message
      is_hist_4, _ = guard_mod._detect_target_90(
          "git commit -m 'feat: add login'",
          state_dir=state_dir,
      )
      self.assertFalse(is_hist_4)

  def test_pre_tool_guard_allows_target_90_scars_commit_gate(self):
    """Verifies Target 90 scar commit gate routing under isolated HOME and cwd (GH-269)."""
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      with open(
          os.path.join(state_dir, "99_next_action.md"), "w", encoding="utf-8"
      ) as f:
        f.write(
            "# Next Action: COMPLETE (make finish satisfied)\n"
            "- Active Target: Target 90 (finish)\n"
        )

      for cmd in (
          "git commit -m 'docs(scars): record local scar' .workflow/scars/local.md",
          "git commit -m 'chore: add project scar' .workflow/scars/db.md",
      ):
        res = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        self.assertEqual(res["decision"], "force_ask")
        self.assertIn("Target 90 History Ledger Gate", res["reason"])
        self.assertNotIn("Target 50 Commit Gate", res["reason"])

class TestTarget90ChangelogAndReleaseHook(unittest.TestCase):
  """Tests Target 90 changelog, release commit markers, and Target 50 boundary safety."""

  def test_shared_target90_guard_helpers(self):
    if REPO_ROOT not in sys.path:
      sys.path.insert(0, REPO_ROOT)
    from lib.guards.target90_guard import is_target_90_commit_command

    for cmd in (
        "git commit -m 'docs(changelog): update unreleased notes'",
        "git commit -m 'docs(release): cut v1.5.0'",
        "git commit -m 'chore(release): bump manifests to v1.5.0'",
    ):
      self.assertTrue(is_target_90_commit_command(cmd, is_t90_state=False))
      self.assertTrue(is_target_90_commit_command(cmd, is_t90_state=True))

    self.assertFalse(
        is_target_90_commit_command(
            "git commit -m 'chore: finalize notes' CHANGELOG.md",
            is_t90_state=False,
        )
    )
    self.assertTrue(
        is_target_90_commit_command(
            "git commit -m 'chore: finalize notes' CHANGELOG.md",
            is_t90_state=True,
        )
    )
    self.assertTrue(
        is_target_90_commit_command(
            "git commit -m 'chore: bump version' ./plugin.json",
            is_t90_state=True,
        )
    )
    self.assertFalse(
        is_target_90_commit_command(
            "git commit -m 'feat: add api' CHANGELOG.md",
            is_t90_state=False,
        )
    )
    self.assertFalse(
        is_target_90_commit_command(
            "git commit -m 'feat: add api' CHANGELOG.md",
            is_t90_state=True,
        )
    )
    self.assertFalse(
        is_target_90_commit_command(
            "git commit -m 'fix(mcp): repair parser' CHANGELOG.md",
            is_t90_state=True,
        )
    )
    for blocked_header_cmd in (
        "git commit -m 'feat(hooks): handle docs(changelog): commits'",
        "git commit -m 'fix(ledger): handle .workflow/history'",
        "git commit -m 'docs(changelog): sneak' src/app.py",
        "git commit -am 'docs(changelog): update unreleased notes'",
        "git commit --all -m 'docs(release): cut v1.5.0'",
        "git commit -a -m 'chore(release): bump manifests to v1.5.0'",
        "git add CHANGELOG.md && git commit -a -m 'chore: release notes'",
        "git commit -S src/app.py -m 'docs(changelog): sneak'",
        "git commit -u src/app.py -m 'docs(changelog): sneak'",
        "git commit --amend -m 'docs(changelog): amend'",
        "git rm src/app.py && git commit -m 'docs(changelog): remove'",
        "git mv src/a.py src/b.py && git commit -m 'docs(changelog): move'",
        "# docs(changelog): note\ngit commit -m 'feat: unreviewed'",
        "git commit -m 'docs(changelog): a' && git commit -m 'feat: b'",
    ):
      self.assertFalse(
          is_target_90_commit_command(blocked_header_cmd, is_t90_state=False),
          msg=blocked_header_cmd,
      )
      self.assertFalse(
          is_target_90_commit_command(blocked_header_cmd, is_t90_state=True),
          msg=blocked_header_cmd,
      )
    self.assertTrue(
        is_target_90_commit_command(
            "git commit -m 'docs(changelog): document fix: edge case'",
            is_t90_state=False,
        )
    )
    self.assertTrue(
        is_target_90_commit_command(
            "git commit -S -m 'docs(changelog): signed update'",
            is_t90_state=False,
        )
    )
    self.assertTrue(
        is_target_90_commit_command(
            "git commit --gpg-sign -m 'docs(release): cut v1.5.0'",
            is_t90_state=False,
        )
    )
    self.assertFalse(
        is_target_90_commit_command(
            "git add CHANGELOG.md && git commit -m 'chore: release notes'",
            is_t90_state=False,
        )
    )
    self.assertTrue(
        is_target_90_commit_command(
            "git add CHANGELOG.md && git commit -m 'chore: release notes'",
            is_t90_state=True,
        )
    )
    self.assertFalse(
        is_target_90_commit_command(
            "git add src/app.py CHANGELOG.md && git commit -m 'chore: release notes'",
            is_t90_state=True,
        )
    )

  def test_detect_target_90_recognizes_changelog_and_release_markers(self):
    guard_mod = _load_module("pre_tool_guard", PRE_TOOL)
    with tempfile.TemporaryDirectory() as ws_dir:
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)

      for cmd in (
          "git commit -m 'docs(changelog): update unreleased notes'",
          "git commit -m 'docs(release): cut v1.5.0'",
          "git commit -m 'chore(release): bump version manifests'",
      ):
        is_hist, is_t90 = guard_mod._detect_target_90(cmd, state_dir=state_dir)
        self.assertTrue(is_hist, f"Expected T90 commit marker for: {cmd}")
        self.assertFalse(is_t90)

      is_hist_feat, _ = guard_mod._detect_target_90(
          "git commit -m 'feat: add api' CHANGELOG.md", state_dir=state_dir
      )
      self.assertFalse(is_hist_feat)

      with open(
          os.path.join(state_dir, "99_next_action.md"), "w", encoding="utf-8"
      ) as f:
        f.write("# 99_next_action\n- Active Target: Target 90 (finish)\n")

      for t90_cmd in (
          "git commit -m 'chore: finalize notes' CHANGELOG.md",
          "git commit -m 'chore: update manifest version' plugin.json",
      ):
        is_hist_ok, is_t90_ok = guard_mod._detect_target_90(
            t90_cmd, state_dir=state_dir
        )
        self.assertTrue(is_hist_ok, f"Expected T90 match at Target 90: {t90_cmd}")
        self.assertTrue(is_t90_ok)

      is_hist_stale_feat, is_t90_stale = guard_mod._detect_target_90(
          "git commit -m 'feat: add api' CHANGELOG.md", state_dir=state_dir
      )
      self.assertTrue(is_t90_stale)
      self.assertFalse(is_hist_stale_feat)

  def test_pre_tool_guard_changelog_and_release_gate_routing(self):
    """Verifies Target 90 changelog and release gate routing in isolation (GH-269)."""
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      state_dir = os.path.join(ws_dir, ".workflow", "state")
      os.makedirs(state_dir)
      next_card = os.path.join(state_dir, "99_next_action.md")
      with open(next_card, "w", encoding="utf-8") as f:
        f.write(
            "# Next Action: COMPLETE (make finish satisfied)\n"
            "- Active Target: Target 90 (finish)\n"
        )

      for cmd in (
          "git commit -m 'docs(changelog): update unreleased notes'",
          "git commit -m 'docs(release): cut v1.5.0'",
          "git commit -m 'chore(release): bump manifests to v1.5.0'",
          "git commit -m 'chore: finalize notes' CHANGELOG.md",
          "git add CHANGELOG.md && git commit -m 'chore: release notes'",
          "git commit -m 'docs(changelog): document fix: edge case'",
          "git commit -S -m 'docs(changelog): signed update'",
      ):
        res = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        self.assertEqual(res["decision"], "force_ask", msg=cmd)
        self.assertIn("Target 90 History Ledger Gate", res["reason"], msg=cmd)
        self.assertNotIn("Target 50 Commit Gate", res["reason"], msg=cmd)

      for t50_cmd in (
          "git commit -m 'feat: add api' CHANGELOG.md",
          "git commit -m 'feat(hooks): handle docs(changelog): commits'",
          "git commit -m 'fix(ledger): handle .workflow/history'",
          "git commit -m 'docs(changelog): sneak' src/app.py",
          "git commit -am 'docs(changelog): update unreleased notes'",
          "git commit --all -m 'docs(release): cut v1.5.0'",
          "git commit -S src/app.py -m 'docs(changelog): sneak'",
          "git commit --amend -m 'docs(changelog): amend'",
          "git rm src/app.py && git commit -m 'docs(changelog): remove'",
          "# docs(changelog): note\ngit commit -m 'feat: unreviewed'",
          "git commit -m 'docs(changelog): a' && git commit -m 'feat: b'",
          "git add src/app.py CHANGELOG.md && git commit -m 'chore: release notes'",
      ):
        stale_res = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": t50_cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        self.assertEqual(stale_res["decision"], "force_ask", msg=t50_cmd)
        self.assertIn("Target 50 Commit Gate", stale_res["reason"], msg=t50_cmd)
        self.assertNotIn(
            "Target 90 History Ledger Gate", stale_res["reason"], msg=t50_cmd
        )

      with _isolated_hook_dirs() as (t30_ws, t30_cwd, _t30_home, t30_env):
        t30_state = os.path.join(t30_ws, ".workflow", "state")
        os.makedirs(t30_state)
        with open(
            os.path.join(t30_state, "99_next_action.md"), "w", encoding="utf-8"
        ) as f:
          f.write("- Active Target: Target 30 (implementation-diff)\n")
        with open(
            os.path.join(t30_state, "gate_entry.json"), "w", encoding="utf-8"
        ) as f:
          json.dump({"gate": "T50", "humanTurnVerified": False}, f)
        for smuggle_cmd in (
            "# docs(changelog): note\ngit commit -m 'feat: unreviewed'",
            "git commit -m 'docs(changelog): a' && git commit -m 'feat: b'",
            "git commit -m 'feat(hooks): handle docs(changelog): commits'",
            "git commit -am 'docs(changelog): update unreleased notes'",
            "git commit --all -m 'docs(release): cut v1.5.0'",
            "git commit -S src/app.py -m 'docs(changelog): sneak'",
            "git commit --amend -m 'docs(changelog): amend'",
        ):
          smuggle_res = run_hook(
              PRE_TOOL,
              {
                  "workspacePaths": [t30_ws],
                  "toolCall": {
                      "name": "run_command",
                      "args": {"CommandLine": smuggle_cmd},
                  },
              },
              cwd=t30_cwd,
              env=t30_env,
          )
          self.assertEqual(smuggle_res["decision"], "deny", msg=smuggle_cmd)
          self.assertIn("T50", smuggle_res["reason"], msg=smuggle_cmd)

class TestHookMcpLineContinuationParity(unittest.TestCase):
  """Parity tests between PreToolUse Hook and MCP workflow_safety_check across line continuations (GH-279)."""

  def test_hook_and_mcp_parity_across_posix_line_continuations(self):
    """Verifies Hook and MCP safety checks stay in parity across LF and CRLF continuations (GH-279)."""
    guard_mod = _load_module("pre_tool_guard_gh279", PRE_TOOL)
    mcp_mod = _load_module("mcp_server_gh279", MCP_SERVER)

    git_cases = (
        ("echo ok && \\\ngit reset --hard", "deny"),
        ("echo ok && \\\r\ngit push --force origin main", "deny"),
        ("gi\\\nt reset --hard", "deny"),
        ("# comment \\\ngit reset --hard", "deny"),
        ("echo ok\\\\\ngit reset --hard", "deny"),
        ('echo ok && \\\ngit commit -m "feat: multiline"', "force_ask"),
        ("echo ok && \\\ngit status --short", "allow"),
    )

    with (
        _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env),
        tempfile.TemporaryDirectory() as tmp_state_dir,
    ):
      for cmd, expected_decision in git_cases:
        hook_res = guard_mod.evaluate_git_command(
            cmd, has_review=True, state_dir=tmp_state_dir
        )
        mcp_safe, mcp_reason = mcp_mod.evaluate_git_safety(
            cmd, state_dir=tmp_state_dir
        )
        mcp_rpc = mcp_mod.handle_tools_call(
            1,
            "workflow_safety_check",
            {"commandLine": cmd, "workspaceDir": ws_dir},
        )
        mcp_payload = json.loads(mcp_rpc["result"]["content"][0]["text"])
        self.assertEqual(
            hook_res["decision"],
            expected_decision,
            f"Unexpected Hook decision for {cmd!r}: {hook_res}",
        )
        self.assertEqual(
            hook_res["decision"] == "deny",
            not mcp_safe,
            f"Deny parity mismatch on {cmd!r}: hook={hook_res}, mcp=({mcp_safe}, {mcp_reason})",
        )
        self.assertEqual(mcp_payload["safe"], mcp_safe)
        self.assertEqual(
            hook_res["decision"] == "force_ask",
            mcp_safe
            and mcp_reason.startswith("Requires human operator approval"),
            f"Gate parity mismatch on {cmd!r}: hook={hook_res}, mcp=({mcp_safe}, {mcp_reason})",
        )

      for bad_db_cmd in (
          "ps\\\nql -h prod.db.internal myapp",
          "echo ok && \\\r\npsql -h prod.db.internal myapp",
      ):
        hook_wire = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": bad_db_cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        mcp_db_safe, _ = mcp_mod.evaluate_database_safety(bad_db_cmd, {})
        mcp_rpc = mcp_mod.handle_tools_call(
            2,
            "workflow_safety_check",
            {"commandLine": bad_db_cmd, "workspaceDir": ws_dir},
        )
        mcp_payload = json.loads(mcp_rpc["result"]["content"][0]["text"])
        self.assertEqual(
            hook_wire["decision"],
            "deny",
            f"Expected Hook wire deny for {bad_db_cmd!r}, got {hook_wire}",
        )
        self.assertFalse(
            mcp_db_safe,
            f"Expected MCP DB deny for {bad_db_cmd!r}",
        )
        self.assertFalse(mcp_payload["safe"])

  def test_hook_and_mcp_parity_for_db_text_payloads_and_heredocs(self):
    """Verifies Hook and MCP parity for local DB payloads mentioning production vs prod targets (GH-384)."""
    mcp_mod = _load_module("mcp_server_db_payload_parity", MCP_SERVER)
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      allowed_cmds = (
          'sqlite3 skills/makeflow/data/scars_registry.db "SELECT id FROM scars WHERE wound LIKE \'%production outage%\'"',
          'python3 -c \'import sqlite3, json; conn = sqlite3.connect("skills/makeflow/data/scars_registry.db"); print(json.dumps({"override_notes": "live production deployment"}))\'',
          "python3 - <<'EOF'\nimport sqlite3\nconn = sqlite3.connect('local.db')\nprint('live production deployment')\nEOF",
      )
      for cmd in allowed_cmds:
        hook_wire = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        mcp_rpc = mcp_mod.handle_tools_call(
            3,
            "workflow_safety_check",
            {"commandLine": cmd, "workspaceDir": ws_dir},
        )
        mcp_payload = json.loads(mcp_rpc["result"]["content"][0]["text"])
        self.assertEqual(
            hook_wire["decision"],
            "allow",
            f"Expected Hook allow for {cmd!r}, got {hook_wire}",
        )
        self.assertTrue(
            mcp_payload["safe"],
            f"Expected MCP allow for {cmd!r}, got {mcp_payload}",
        )

      blocked_cmds = (
          'sqlite3 prod.db "SELECT 1"',
          'python3 -c \'import sqlite3; sqlite3.connect("production.db")\'',
          "python3 - <<'EOF'\nimport sqlite3\ndb = 'prod.db'\nsqlite3.connect(db)\nEOF",
      )
      for cmd in blocked_cmds:
        hook_wire = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        mcp_rpc = mcp_mod.handle_tools_call(
            4,
            "workflow_safety_check",
            {"commandLine": cmd, "workspaceDir": ws_dir},
        )
        mcp_payload = json.loads(mcp_rpc["result"]["content"][0]["text"])
        self.assertEqual(
            hook_wire["decision"],
            "deny",
            f"Expected Hook deny for {cmd!r}, got {hook_wire}",
        )
        self.assertFalse(
            mcp_payload["safe"],
            f"Expected MCP deny for {cmd!r}, got {mcp_payload}",
        )


if __name__ == "__main__":
  unittest.main()

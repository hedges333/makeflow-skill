#!/usr/bin/env python3
"""Hermetic positive and negative unit tests for SCAR-TOOL-0016 output-limit guard (GH-521).

Verifies deterministic classification of arbitrary output-limit flags across
query CLIs, shell pipelines (including wrapped subshells and brace groups),
Git history commands, and inline DB CLI SQL LIMIT clauses, alongside the
three-mode guard policy ('approve', 'reason', 'strict'), MAKEFLOW_LIMIT_REASON
validation, turn-local speed bumps, and standalone file-read allowances
(SCAR-TEST-0008, SCAR-TEST-0050).
"""

import dataclasses
import json
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.guards.output_limit_guard import (  # noqa: E402
    LIMIT_REASON_ENV_VAR,
    OutputLimitVerdict,
    classify_output_limit_command,
    evaluate_output_limit_safety,
    extract_limit_reason,
    format_output_limit_reflex,
    has_turn_local_speed_bump_or_volume_check,
    is_valid_limit_reason,
)


class TestOutputLimitClassifier(unittest.TestCase):
  """Tests pure command classification and bypass resistance for SCAR-TOOL-0016 (GH-521)."""

  def _assert_denied(self, cmd, expected_rule, mode="approve"):
    """Asserts classifier denial and exact SCAR-TOOL-0016 reflex payload."""
    verdict = classify_output_limit_command(cmd)
    self.assertIsInstance(verdict, OutputLimitVerdict)
    self.assertEqual(verdict.decision, "deny", f"Expected deny for: {cmd}")
    self.assertEqual(verdict.rule, expected_rule, f"Wrong rule for: {cmd}")
    self.assertTrue(verdict.detail, f"Expected non-empty detail for: {cmd}")

    decision, reason = evaluate_output_limit_safety(cmd, mode=mode)
    self.assertEqual(
        decision, "deny", f"Expected deny decision for {cmd!r}, got {decision}"
    )
    self.assertIn("[SCAR-ID: TOOL-0016]", reason)
    self.assertIn("ARBITRARY_OUTPUT_LIMIT_BLOCKED", reason)
    self.assertIn("TRIGGER (THIS):", reason)
    self.assertIn("REJECTED (TRAP):", reason)
    self.assertIn("REFLEX (ACTION):", reason)
    return verdict, reason

  def _assert_allowed(self, cmd, mode="approve"):
    """Asserts command is allowed by both classifier and evaluator."""
    verdict = classify_output_limit_command(cmd)
    self.assertEqual(
        verdict.decision,
        "allow",
        f"Expected allow for {cmd!r}, got {verdict}",
    )
    decision, reason = evaluate_output_limit_safety(cmd, mode=mode)
    self.assertEqual(
        decision, "allow", f"Expected allow for {cmd!r}, got {decision}: {reason}"
    )
    self.assertEqual(reason, "")

  def test_verdict_is_frozen_dataclass_and_no_dead_internal_allowlist(self):
    """OutputLimitVerdict is immutable and dead internal-script scaffolding is removed (BLOCKER-4)."""
    import lib.guards.output_limit_guard as guard_mod

    verdict = classify_output_limit_command("gh issue list --limit 20")
    self.assertTrue(dataclasses.is_dataclass(verdict))
    with self.assertRaises(dataclasses.FrozenInstanceError):
      verdict.decision = "allow"  # type: ignore[misc]
    self.assertFalse(hasattr(guard_mod, "_INTERNAL_MAKEFLOW_SCRIPTS"))
    self.assertFalse(hasattr(guard_mod, "_is_internal_makeflow_stage"))
    self.assertFalse(hasattr(guard_mod, "_ATTACHED_SHORT_DIGITS_RE"))

  def test_blocks_query_cli_limit_flags_including_after_boolean_flags(self):
    """Blocks --limit, -L, --per-page, -P, -P<N>, and --max-items even after boolean flags (BLOCKER-2, NBO-2)."""
    blocked_cases = [
        "gh issue list --state open --limit 50",
        "gh issue list --limit=25",
        "gh issue list -L 20",
        "gh issue list -L20",
        "gh issue list -w --limit 50",
        "gh pr list -w -L 20",
        "gh repo list -A --limit 30",
        "gh pr list --state all --limit 10",
        "gh run list --branch main --limit=5",
        "gh search issues guard --limit 15",
        "gh search prs -w --limit=10",
        "gh release list -L 5",
        "gh project item-list 1 --limit 20",
        "glab issue list --limit 20",
        "glab issue list -P 10",
        "glab issue list -P10",
        "glab mr list --per-page=10",
        "gcloud compute instances list --limit 10",
        "tea issues list --limit=15",
        "aws s3api list-objects-v2 --bucket b --max-items 20",
    ]
    for cmd in blocked_cases:
      with self.subTest(cmd=cmd):
        self._assert_denied(cmd, "query_cli_limit")

  def test_allows_targeted_query_cli_filters_and_real_makeflow_commands(self):
    """Allows targeted filters, gh value args containing --limit, and real Makeflow scripts (BLOCKER-4)."""
    allowed_cases = [
        "gh issue list --state open",
        'gh issue list --search "SCAR-TOOL-0016"',
        "gh issue list -l enhancement --json number,title",
        'gh issue list --search "--limit 50"',
        'gh issue list -A "--limit"',
        'gh run list -w "--limit"',
        "gh pr list --state open --base main",
        "gh pr view 521 --comments",
        "gh issue view 521 --comments",
        'echo "gh issue list --limit 50"',
        "gh issue list -- --limit 50",
        "python3 scripts/workflow_gates.py --repo-root . git-ancestry",
        "python3 scripts/maintain_scars.py query --limit 10",
        "make -f .workflow/state/Makefile git-ancestry ANCESTRY_LIMIT=10",
    ]
    for cmd in allowed_cases:
      with self.subTest(cmd=cmd):
        self._assert_allowed(cmd)

  def test_blocks_pipeline_head_tail_including_attached_bytes_and_wrapped_groups(
      self,
  ):
    """Blocks piped head/tail across SHELL_C wrappers, subshells, brace groups, and -c<N> (BLOCKER-1, NBO-2)."""
    blocked_cases = [
        "gh issue list | head -n 20",
        "gh issue list | head -n20",
        "git status | head -20",
        "git status | head --lines=15",
        "git status | head --lines 15",
        "git status | head -c 256",
        "git status | head",
        "make test | tail -n 30",
        "make test | tail -n30",
        "make test | tail -10",
        "make test | tail --lines=25",
        "make test | tail -c 128",
        "make test | tail",
        "cat data.csv | tail -n +2 -c10",
        "cat data.csv | tail -n +2 -c 10",
        "git log --oneline |& head -n 10",
        "git log --oneline | grep feat | tail -n 5",
        'gh issue list | bash -c "head -n 20"',
        'git status | sh -c "tail -n 10"',
        'git status | eval "tail -n 10"',
        'git status | env -S "head -n 10"',
        "gh issue list | (head -n 20)",
        "git status | (echo ok && head -n 10)",
        "git status | { echo ok; head -n 10; }",
        "git status | { echo ok; tail -n 5; }",
        "git status | { echo ${FOO}; head -n 10; }",
        "git status | { echo ${FOO} && head -n 10; }",
        "git status | { echo {a,b}; head -n 10; }",
        "git status | { echo ${FOO:-{bar}}; head -n 10; }",
        "(gh issue list | head -n 20)",
    ]
    for cmd in blocked_cases:
      with self.subTest(cmd=cmd):
        self._assert_denied(cmd, "pipeline_truncation")

  def test_allows_standalone_file_head_tail_and_non_truncating_tail_header_skip(
      self,
  ):
    """Allows standalone file head/tail and non-truncating tail -n +K header skips."""
    allowed_cases = [
        "tail -n 50 multi_gigabyte_logfile.log",
        "head -n 1 scripts/pre_tool_guard.py",
        "(head -n 1 scripts/pre_tool_guard.py)",
        "cat data.csv | tail -n +2",
        "cat data.csv | tail -n+2",
        "cat data.csv | tail --lines=+2",
        "cat data.csv | tail --lines +2",
        "cat data.csv | tail +2",
        "git status || echo ok",
        "gh issue list --json number | wc -l",
        "git grep -n SCAR-TOOL-0016 lib/ | sort",
        "cat file.txt >| out.txt",
    ]
    for cmd in allowed_cases:
      with self.subTest(cmd=cmd):
        self._assert_allowed(cmd)

  def test_blocks_git_count_limits_including_after_boolean_flags_and_shortlog_numeric(
      self,
  ):
    """Blocks git log/rev-list/shortlog count caps even after boolean/optional flags (BLOCKER-2, NBO-2)."""
    blocked_cases = [
        "git log -n 10",
        "git log -n10",
        "git log -5",
        "git log --oneline -20",
        "git log --max-count 15",
        "git log --max-count=15",
        "git log --decorate -n 10",
        "git log --branches -5",
        "git log --tags -n 5",
        "git log --remotes -n 5",
        "git log --color --max-count=10",
        "git log --pretty -5",
        "git log --pretty --max-count=10",
        "git log --grep=foo --invert-grep -n 10",
        "git -C /tmp/repo log -n 5",
        "git rev-list -n 10 HEAD",
        "git rev-list --max-count=20 HEAD",
        "git rev-list -5 HEAD",
        "git shortlog --max-count=5 HEAD",
        "git shortlog -5 HEAD",
    ]
    for cmd in blocked_cases:
      with self.subTest(cmd=cmd):
        self._assert_denied(cmd, "git_count_limit")

  def test_allows_targeted_git_history_and_shortlog_numbered(self):
    """Allows commit ranges, date/path filters, pathspec --, and git shortlog -n."""
    allowed_cases = [
        "git log --oneline HEAD..origin/main",
        "git log --oneline --stat HEAD..origin/main",
        'git log --since="1 week ago" --oneline',
        'git log --grep="-n 5" --oneline',
        "git log -- -n",
        "git shortlog -sn HEAD..origin/main",
        "git shortlog -n HEAD..origin/main",
        "git status -sb",
        "git diff --stat",
    ]
    for cmd in allowed_cases:
      with self.subTest(cmd=cmd):
        self._assert_allowed(cmd)

  def test_blocks_inline_sql_limit_on_db_cli_commands_including_limit_1(self):
    """Blocks inline SQL LIMIT, FETCH FIRST, and TOP on DB CLI invocations (no LIMIT 1 loophole)."""
    blocked_cases = [
        'sqlite3 app_test.db "SELECT * FROM scars LIMIT 50"',
        'sqlite3 app_test.db "SELECT id FROM scars LIMIT 1"',
        'sqlite3 app_test.db "SELECT * FROM scars LIMIT 10, 20"',
        'sqlite3 -A app_test.db "SELECT * FROM scars LIMIT 50"',
        'sqlite3 -cmd "SELECT * FROM scars LIMIT 10" app_test.db',
        'psql -d app_test -c "SELECT id FROM items LIMIT 50"',
        'psql -d app_test -t -c "SELECT * FROM users LIMIT 50"',
        'psql -d app_test -A -c "SELECT * FROM users LIMIT 50"',
        'psql -d app_test -q -c "SELECT * FROM users LIMIT 50"',
        'psql -d app_test -tAc "SELECT * FROM users LIMIT 50"',
        'psql -d app_test --command="SELECT id FROM items FETCH FIRST 10 ROWS ONLY"',
        'mysql -D app_test -e "SELECT * FROM jobs LIMIT 25"',
        'mysql -D app_test -A -e "SELECT * FROM jobs LIMIT 25"',
        'mysql -D app_test -q -e "SELECT * FROM jobs LIMIT 25"',
        'mysql -D app_test -p -e "SELECT * FROM jobs LIMIT 25"',
        'mysql -D app_test -sNe "SELECT * FROM jobs LIMIT 25"',
        'mysql -D app_test --pager -e "SELECT * FROM jobs LIMIT 25"',
        'mariadb -D app_test --execute "SELECT * FROM jobs LIMIT 5"',
        'mariadb -D app_test --pager -e "SELECT * FROM jobs LIMIT 5"',
        'duckdb app_test.duckdb "SELECT * FROM events LIMIT 100"',
        'sqlcmd -d app_test -Q "SELECT TOP 50 * FROM items"',
        'sqlcmd -d app_test -Q "SELECT TOP (50) * FROM items"',
        'sqlcmd -d app_test -Q "SELECT DISTINCT TOP(10) id FROM items"',
        'clickhouse-client --query="SELECT * FROM logs LIMIT 20"',
    ]
    for cmd in blocked_cases:
      with self.subTest(cmd=cmd):
        self._assert_denied(cmd, "sql_cli_limit")

  def test_allows_unbounded_db_cli_queries_counts_dot_commands_and_sql_string_literals(
      self,
  ):
    """Allows SELECT COUNT(*), filtered queries, sqlite dot commands, and LIMIT inside string literals."""
    allowed_cases = [
        'sqlite3 app_test.db "SELECT COUNT(*) FROM scars"',
        'sqlite3 app_test.db "SELECT id FROM scars WHERE category = \'TOOL\'"',
        "sqlite3 app_test.db \"SELECT * FROM notes WHERE body = 'LIMIT 50'\"",
        'sqlite3 app_test.db "PRAGMA table_info(scars)"',
        'sqlite3 app_test.db ".schema"',
        'psql -d app_test -c "SELECT COUNT(*) FROM items"',
        'mysql -D app_test -e "SELECT id FROM jobs WHERE status = \'open\'"',
    ]
    for cmd in allowed_cases:
      with self.subTest(cmd=cmd):
        self._assert_allowed(cmd)

  def test_blocks_wrapper_subshell_continuation_and_compound_bypasses(self):
    """Resists bash -c, eval, $(...), backticks, line continuations, and compound commands."""
    bypass_cases = [
        ('bash -c "gh issue list --limit 50"', "query_cli_limit"),
        ('eval "git log -n 5"', "git_count_limit"),
        ("echo $(gh pr list --limit 10)", "query_cli_limit"),
        ("echo `git log -5`", "git_count_limit"),
        ("(gh run list -L 20)", "query_cli_limit"),
        ("gh issue list --lim\\\nit 50", "query_cli_limit"),
        ("git status | he\\\nad -n 10", "pipeline_truncation"),
        ("env FOO=1 gh issue list --limit 25", "query_cli_limit"),
        ("sudo git log -n 5", "git_count_limit"),
        ("command gh pr list --limit=10", "query_cli_limit"),
        ("git status | env /usr/bin/head -n 10", "pipeline_truncation"),
        (
            "make -f .workflow/state/Makefile read-init-d && gh issue list --limit 10",
            "query_cli_limit",
        ),
        (
            "python3 scripts/workflow_gates.py --repo-root . git-ancestry | head -n 5",
            "pipeline_truncation",
        ),
        ("git status; git log -5", "git_count_limit"),
    ]
    for cmd, expected_rule in bypass_cases:
      with self.subTest(cmd=cmd):
        self._assert_denied(cmd, expected_rule)


class TestThreeModeOutputLimitPolicy(unittest.TestCase):
  """Tests approve, reason, and strict modes plus MAKEFLOW_LIMIT_REASON validation (GH-521)."""

  def _write_steps(self, tmpdir, steps):
    path = os.path.join(tmpdir, "transcript.jsonl")
    with open(path, "w", encoding="utf-8") as fh:
      for step in steps:
        fh.write(json.dumps(step) + "\n")
    return path

  def test_extract_and_validate_limit_reason(self):
    """Extracts MAKEFLOW_LIMIT_REASON from leading env assignments and rejects trivial strings."""
    self.assertEqual(LIMIT_REASON_ENV_VAR, "MAKEFLOW_LIMIT_REASON")
    self.assertEqual(
        extract_limit_reason(
            'MAKEFLOW_LIMIT_REASON="4GB log file, inspecting last 50 errors" grep ERROR 4gb.log'
        ),
        "4GB log file, inspecting last 50 errors",
    )
    self.assertEqual(
        extract_limit_reason(
            'env FOO=1 MAKEFLOW_LIMIT_REASON="sampling 5 rows from 100k table" sqlite3 app.db "SELECT * FROM t LIMIT 5"'
        ),
        "sampling 5 rows from 100k table",
    )
    self.assertEqual(extract_limit_reason("gh issue list --limit 50"), "")

    for trivial in ("", "because", "short reason", "   a b   ", "123456789012345"):
      with self.subTest(trivial=trivial):
        self.assertFalse(is_valid_limit_reason(trivial))
    self.assertTrue(
        is_valid_limit_reason("4GB log file, inspecting last 50 error lines")
    )

  def test_approve_mode_denies_without_reason_and_force_asks_with_valid_reason(
      self,
  ):
    """Default approve mode denies autopilot limits and escalates valid reasons to force_ask."""
    cmd_no_reason = "gh issue list --limit 20"
    dec1, reason1 = evaluate_output_limit_safety(cmd_no_reason, mode="approve")
    self.assertEqual(dec1, "deny")
    self.assertIn("[SCAR-ID: TOOL-0016]", reason1)
    self.assertIn("ARBITRARY_OUTPUT_LIMIT_BLOCKED", reason1)
    self.assertIn("MAKEFLOW_LIMIT_REASON", reason1)
    self.assertIn("M of N", reason1)

    cmd_trivial = 'MAKEFLOW_LIMIT_REASON="because" gh issue list --limit 20'
    dec_triv, reason_triv = evaluate_output_limit_safety(
        cmd_trivial, mode="approve"
    )
    self.assertEqual(dec_triv, "deny")
    self.assertIn("[SCAR-ID: TOOL-0016]", reason_triv)

    cmd_valid = (
        'MAKEFLOW_LIMIT_REASON="5000 open issues measured, sampling newest 20"'
        " gh issue list --limit 20"
    )
    dec2, reason2 = evaluate_output_limit_safety(cmd_valid, mode="approve")
    self.assertEqual(dec2, "force_ask")
    self.assertIn("SCAR-TOOL-0016", reason2)
    self.assertIn("5000 open issues measured, sampling newest 20", reason2)
    self.assertIn("M of N", reason2)

    # Reason on pipeline stage 0 covers piped stage 1
    cmd_pipe_valid = (
        'MAKEFLOW_LIMIT_REASON="4.2GB log file checked, reading last 50 errors"'
        " grep ERROR app.log | tail -n 50"
    )
    dec_pipe, reason_pipe = evaluate_output_limit_safety(
        cmd_pipe_valid, mode="approve"
    )
    self.assertEqual(dec_pipe, "force_ask")
    self.assertIn("4.2GB log file checked, reading last 50 errors", reason_pipe)

    # Compound piggybacking: second unreasoned command forces deny (top-level & grouped)
    for cmd_piggyback in (
        'MAKEFLOW_LIMIT_REASON="4.2GB log file checked, reading last 50 errors"'
        " grep ERROR app.log | tail -n 50 && gh issue list --limit 50",
        '{ MAKEFLOW_LIMIT_REASON="4.2GB log file checked, reading last 50 errors"'
        " echo ok; gh issue list --limit 50; git log -n 10; }",
        '( MAKEFLOW_LIMIT_REASON="4.2GB log file checked, reading last 50 errors"'
        " echo ok && gh issue list --limit 50 )",
    ):
      with self.subTest(cmd_piggyback=cmd_piggyback):
        dec_pb, reason_pb = evaluate_output_limit_safety(
            cmd_piggyback, mode="approve"
        )
        self.assertEqual(dec_pb, "deny")
        self.assertIn("[SCAR-ID: TOOL-0016]", reason_pb)

    # Legitimate single reasoned command inside a subshell or brace group still escalates
    for cmd_grouped_valid in (
        '( MAKEFLOW_LIMIT_REASON="4.2GB log file checked, reading last 50 errors"'
        " gh issue list --limit 50 )",
        '{ MAKEFLOW_LIMIT_REASON="4.2GB log file checked, reading last 50 errors"'
        " gh issue list --limit 50; }",
    ):
      with self.subTest(cmd_grouped_valid=cmd_grouped_valid):
        dec_gv, reason_gv = evaluate_output_limit_safety(
            cmd_grouped_valid, mode="approve"
        )
        self.assertEqual(dec_gv, "force_ask", reason_gv)
        self.assertIn("4.2GB log file checked, reading last 50 errors", reason_gv)

  def test_reason_mode_enforces_turn_local_speed_bump_or_volume_check(self):
    """Unattended reason mode requires turn-local SCAR-TOOL-0016 bump or volume check plus valid reason."""
    cmd_valid = (
        'MAKEFLOW_LIMIT_REASON="4.2GB log file checked, reading last 50 errors"'
        " grep ERROR app.log | tail -n 50"
    )
    with tempfile.TemporaryDirectory() as tmpdir:
      # 1. Fresh turn with pre-attached reason and NO prior bump or volume check -> DENY
      fresh_tr = self._write_steps(
          tmpdir,
          [
              {
                  "step_index": 1,
                  "type": "USER_INPUT",
                  "content": "CI failed in the last 5 minutes, check all open issues.",
              }
          ],
      )
      self.assertFalse(has_turn_local_speed_bump_or_volume_check(fresh_tr))
      dec_fresh, reason_fresh = evaluate_output_limit_safety(
          cmd_valid, mode="reason", transcript_path=fresh_tr
      )
      self.assertEqual(dec_fresh, "deny")
      self.assertIn("[SCAR-ID: TOOL-0016]", reason_fresh)

      # 2. Stale bump in an earlier turn superseded by new USER_INPUT -> DENY
      stale_tr = self._write_steps(
          tmpdir,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Turn 1"},
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "[SCAR-ID: TOOL-0016] ARBITRARY_OUTPUT_LIMIT_BLOCKED",
              },
              {"step_index": 3, "type": "USER_INPUT", "content": "Turn 2"},
          ],
      )
      self.assertFalse(has_turn_local_speed_bump_or_volume_check(stale_tr))

      # 3. Prior SCAR-TOOL-0016 bump in current turn -> ALLOW with valid reason
      bumped_tr = self._write_steps(
          tmpdir,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Inspect errors."},
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "[SCAR-ID: TOOL-0016] ARBITRARY_OUTPUT_LIMIT_BLOCKED",
              },
          ],
      )
      self.assertTrue(has_turn_local_speed_bump_or_volume_check(bumped_tr))
      dec_bumped, reason_bumped = evaluate_output_limit_safety(
          cmd_valid, mode="reason", transcript_path=bumped_tr
      )
      self.assertEqual(dec_bumped, "allow", reason_bumped)
      self.assertEqual(reason_bumped, "")

      # 4. Prior volume check (wc -l / ls -lh / SELECT COUNT) in current turn -> ALLOW
      for vol_cmd in (
          "wc -l app.log",
          "ls -lh app.log",
          'sqlite3 app_test.db "SELECT COUNT(*) FROM scars"',
          'psql -d app_test -t -c "SELECT COUNT(*) FROM users"',
          "git rev-list --count HEAD",
      ):
        with self.subTest(vol_cmd=vol_cmd):
          vol_tr = self._write_steps(
              tmpdir,
              [
                  {"step_index": 1, "type": "USER_INPUT", "content": "Check log."},
                  {
                      "step_index": 2,
                      "type": "PLANNER_RESPONSE",
                      "content": "Checking size first.",
                      "tool_calls": [
                          {
                              "name": "run_command",
                              "args": {"CommandLine": vol_cmd},
                          }
                      ],
                  },
                  {"step_index": 3, "type": "GENERIC", "content": "42000000 app.log"},
              ],
          )
          self.assertTrue(has_turn_local_speed_bump_or_volume_check(vol_tr))
          dec_vol, reason_vol = evaluate_output_limit_safety(
              cmd_valid, mode="reason", transcript_path=vol_tr
          )
          self.assertEqual(dec_vol, "allow", reason_vol)

      # 5. Even after bump, trivial reason or grouped piggybacking still DENIED
      for bad_cmd in (
          'MAKEFLOW_LIMIT_REASON="because" gh issue list --limit 20',
          '{ MAKEFLOW_LIMIT_REASON="4.2GB log file checked, reading last 50 errors"'
          " echo ok; gh issue list --limit 50; }",
          '( MAKEFLOW_LIMIT_REASON="4.2GB log file checked, reading last 50 errors"'
          " echo ok && gh issue list --limit 50 )",
      ):
        with self.subTest(bad_cmd=bad_cmd):
          dec_bad, _ = evaluate_output_limit_safety(
              bad_cmd,
              mode="reason",
              transcript_path=bumped_tr,
          )
          self.assertEqual(dec_bad, "deny")

      # 6. Negative turn-local checks (NBO-1, NBO-4): denied volume check,
      # SYSTEM USER_INPUT boundary, nonexistent transcript, and single-marker prose.
      denied_vol_tr = self._write_steps(
          tmpdir,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Check log."},
              {
                  "step_index": 2,
                  "type": "PLANNER_RESPONSE",
                  "content": "Checking size first.",
                  "tool_calls": [
                      {
                          "name": "run_command",
                          "args": {"CommandLine": "wc -l app.log"},
                      }
                  ],
              },
              {
                  "step_index": 3,
                  "type": "GENERIC",
                  "content": "BLOCKED: Denied by unrelated PreToolUse guard.",
              },
          ],
      )
      self.assertFalse(has_turn_local_speed_bump_or_volume_check(denied_vol_tr))
      dec_dvol, _ = evaluate_output_limit_safety(
          cmd_valid, mode="reason", transcript_path=denied_vol_tr
      )
      self.assertEqual(dec_dvol, "deny")

      sys_user_tr = self._write_steps(
          tmpdir,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Turn 1"},
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "[SCAR-ID: TOOL-0016] ARBITRARY_OUTPUT_LIMIT_BLOCKED",
              },
              {
                  "step_index": 3,
                  "type": "USER_INPUT",
                  "source": "SYSTEM",
                  "content": "Background notification.",
              },
          ],
      )
      self.assertTrue(has_turn_local_speed_bump_or_volume_check(sys_user_tr))

      sys_only_after_new_turn_tr = self._write_steps(
          tmpdir,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Turn 1"},
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "[SCAR-ID: TOOL-0016] ARBITRARY_OUTPUT_LIMIT_BLOCKED",
              },
              {"step_index": 3, "type": "USER_INPUT", "content": "Turn 2"},
              {
                  "step_index": 4,
                  "type": "USER_INPUT",
                  "source": "SYSTEM",
                  "content": "Background notification.",
              },
          ],
      )
      self.assertFalse(
          has_turn_local_speed_bump_or_volume_check(sys_only_after_new_turn_tr)
      )

      missing_tr = os.path.join(tmpdir, "does_not_exist.jsonl")
      self.assertFalse(has_turn_local_speed_bump_or_volume_check(missing_tr))
      dec_miss, _ = evaluate_output_limit_safety(
          cmd_valid, mode="reason", transcript_path=missing_tr
      )
      self.assertEqual(dec_miss, "deny")

      single_marker_tr = self._write_steps(
          tmpdir,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Read source."},
              {
                  "step_index": 2,
                  "type": "TOOL_RESULT",
                  "content": 'VIOLATION_CODE = "ARBITRARY_OUTPUT_LIMIT_BLOCKED"',
              },
          ],
      )
      self.assertFalse(
          has_turn_local_speed_bump_or_volume_check(single_marker_tr)
      )
      dec_sm, _ = evaluate_output_limit_safety(
          cmd_valid, mode="reason", transcript_path=single_marker_tr
      )
      self.assertEqual(dec_sm, "deny")

  def test_strict_mode_always_denies_even_with_valid_reason_and_bump(self):
    """Strict mode denies all arbitrary limits with zero env-var override."""
    cmd_valid = (
        'MAKEFLOW_LIMIT_REASON="4.2GB log file checked, reading last 50 errors"'
        " grep ERROR app.log | tail -n 50"
    )
    with tempfile.TemporaryDirectory() as tmpdir:
      bumped_tr = self._write_steps(
          tmpdir,
          [
              {"step_index": 1, "type": "USER_INPUT", "content": "Inspect errors."},
              {
                  "step_index": 2,
                  "type": "GENERIC",
                  "content": "[SCAR-ID: TOOL-0016] ARBITRARY_OUTPUT_LIMIT_BLOCKED",
              },
          ],
      )
      dec, reason = evaluate_output_limit_safety(
          cmd_valid, mode="strict", transcript_path=bumped_tr
      )
      self.assertEqual(dec, "deny")
      self.assertIn("[SCAR-ID: TOOL-0016]", reason)
      self.assertIn("ARBITRARY_OUTPUT_LIMIT_BLOCKED", reason)
      self.assertNotIn("MAKEFLOW_LIMIT_REASON", reason)

  def test_format_output_limit_reflex_varies_guidance_by_mode(self):
    """Reflex text includes MAKEFLOW_LIMIT_REASON in approve/reason modes and omits it in strict mode."""
    verdict = classify_output_limit_command("gh issue list --limit 50")
    approve_reflex = format_output_limit_reflex(verdict, mode="approve")
    strict_reflex = format_output_limit_reflex(verdict, mode="strict")
    self.assertIn("MAKEFLOW_LIMIT_REASON", approve_reflex)
    self.assertIn("M of N", approve_reflex)
    self.assertNotIn("MAKEFLOW_LIMIT_REASON", strict_reflex)
    self.assertIn("strict", strict_reflex.lower())


class TestBundledScarAndDocsSync(unittest.TestCase):
  """Verifies active SCAR-TOOL-0016 FTS5 recall, docs parity, and Simple English limits (GH-521)."""

  def test_active_bundled_scar_tool_0016_is_searchable_in_sqlite_fts5(self):
    """Bundled active SCAR-TOOL-0016.json surfaces in default SQLite FTS5 searches for scripts/batching."""
    from lib.scars.db import query_scars

    json_path = os.path.join(
        REPO_ROOT,
        "skills",
        "makeflow",
        "data",
        "scars",
        "universal",
        "SCAR-TOOL-0016.json",
    )
    self.assertTrue(os.path.isfile(json_path), f"Missing {json_path}")
    with open(json_path, "r", encoding="utf-8") as fh:
      rec = json.load(fh)
    self.assertEqual(rec["id"], "SCAR-TOOL-0016")
    self.assertEqual(rec["original_id"], "SCAR-TOOL-16")
    self.assertEqual(rec["lifecycle"], "hybrid")
    self.assertEqual(rec["enforced_by"], "lib/guards/output_limit_guard.py")
    self.assertEqual(rec["active"], 1)

    bundled_db = os.path.join(
        REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    for query_text in ("SELECT LIMIT", "batch processing", "partial completion"):
      with self.subTest(query_text=query_text):
        rows = query_scars(bundled_db, query=query_text, limit=25)
        ids = [r["id"] for r in rows]
        self.assertIn("SCAR-TOOL-0016", ids, f"Missing from query={query_text!r}: {ids}")
        hot_rows = query_scars(
            bundled_db, query=query_text, include_dormant=False, limit=25
        )
        self.assertIn("SCAR-TOOL-0016", [r["id"] for r in hot_rows])

    hybrid_rows = query_scars(
        bundled_db, query="SCAR-TOOL-0016", lifecycle="hybrid", limit=5
    )
    self.assertEqual([r["id"] for r in hybrid_rows], ["SCAR-TOOL-0016"])
    self.assertEqual(hybrid_rows[0]["lifecycle"], "hybrid")
    self.assertEqual(
        hybrid_rows[0]["enforced_by"], "lib/guards/output_limit_guard.py"
    )

    # Unrelated Dart fork scar stays untouched
    dart_rows = query_scars(
        bundled_db, query="SCAR-LANG-DART-TOOL-0016", limit=5
    )
    self.assertEqual([r["id"] for r in dart_rows], ["SCAR-LANG-DART-TOOL-0016"])
    self.assertEqual(dart_rows[0]["lifecycle"], "active")

  def test_docs_configuration_and_simple_english_sentence_ceiling(self):
    """Docs record all 3 guard modes, governance registration, and <=25-word spoke sentences (NBO-4)."""
    import re
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import GOVERNANCE_FILE_RELPATHS

    self.assertIn("lib/guards/output_limit_guard.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/guards/output_limit_guard.py", HARNESS_INTERNAL_RELPATHS)

    spoke_path = os.path.join(
        REPO_ROOT, "skills", "makeflow", "references", "scars", "tooling_and_hci.md"
    )
    with open(spoke_path, "r", encoding="utf-8") as fh:
      spoke_text = fh.read()
    sec_match = re.search(
        r"(?ms)^###\s+SCAR-TOOL-0016\b.*?(?=^###\s+SCAR-|\Z)", spoke_text
    )
    self.assertIsNotNone(sec_match)
    sec = sec_match.group(0)
    self.assertIn("lib/guards/output_limit_guard.py", sec)
    self.assertIn("guards.outputLimitMode", sec)
    for line in sec.splitlines():
      stripped = line.strip()
      if not stripped.startswith("- **"):
        continue
      body = stripped.split(":", 1)[1].strip()
      for sent in re.split(r"(?<=[.!?])\s+", body):
        words = [w for w in sent.split() if w]
        self.assertLessEqual(
            len(words),
            25,
            f"Sentence exceeds 25 words ({len(words)}): {sent}",
        )

    for rel_path in (
        os.path.join("docs", "configuration.md"),
        os.path.join(
            "skills",
            "makeflow",
            "references",
            "13_configuration_and_user_preferences.md",
        ),
    ):
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        doc_text = fh.read()
      for tok in (
          "outputLimitMode",
          "approve",
          "reason",
          "strict",
          "MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE",
      ):
        self.assertIn(tok, doc_text, f"{rel_path} missing '{tok}'")

    # NBO-3: Simple English <=25-word ceiling on docs/configuration.md outputLimitMode section
    # and SCAR-TOOL-0016.json prose fields.
    cfg_doc_path = os.path.join(REPO_ROOT, "docs", "configuration.md")
    with open(cfg_doc_path, "r", encoding="utf-8") as fh:
      cfg_doc = fh.read()
    guard_sec_match = re.search(
        r"(?ms)^## Output-Limit Guard Modes.*?(?=^---|\Z)", cfg_doc
    )
    self.assertIsNotNone(guard_sec_match)
    for line in guard_sec_match.group(0).splitlines():
      stripped = line.strip()
      if not stripped or stripped.startswith("#"):
        continue
      body = stripped.split(":", 1)[1].strip() if stripped.startswith("- ") and ":" in stripped else stripped
      for sent in re.split(r"(?<=[.!?])\s+", body):
        words = [w for w in sent.split() if w]
        self.assertLessEqual(
            len(words),
            25,
            f"docs/configuration.md sentence exceeds 25 words ({len(words)}): {sent}",
        )

    scar_json_path = os.path.join(
        REPO_ROOT,
        "skills",
        "makeflow",
        "data",
        "scars",
        "universal",
        "SCAR-TOOL-0016.json",
    )
    with open(scar_json_path, "r", encoding="utf-8") as fh:
      scar_rec = json.load(fh)
    for field in ("wound", "trap", "circuit_breaker", "reflex", "socratic_probe"):
      for sent in re.split(r"(?<=[.!?])\s+", scar_rec[field].strip()):
        words = [w for w in sent.split() if w]
        self.assertLessEqual(
            len(words),
            25,
            f"SCAR-TOOL-0016.json {field} sentence exceeds 25 words ({len(words)}): {sent}",
        )

  def test_scar_tool_0016_distinguishes_pagination_and_production_bounds(self):
    """SCAR-TOOL-0016 distinguishes truncation caps from paginated loops and fail-fast bounds (GH-586)."""
    import re
    from lib.scars.candidate import (
        ScarCandidateValidator,
        validate_keywords,
        validate_socratic_probe,
    )
    from lib.scars.db import query_scars
    from tests.scar_contract_helpers import FORBIDDEN_KEYWORD_FAILURE_WORDS

    scar_json_path = os.path.join(
        REPO_ROOT,
        "skills",
        "makeflow",
        "data",
        "scars",
        "universal",
        "SCAR-TOOL-0016.json",
    )
    with open(scar_json_path, "r", encoding="utf-8") as fh:
      scar_rec = json.load(fh)

    self.assertEqual(
        ScarCandidateValidator().validate(scar_rec, enforce_raw_parity=False),
        [],
    )
    self.assertEqual(
        validate_socratic_probe(scar_rec["socratic_probe"], "SCAR-TOOL-0016"),
        [],
    )
    self.assertEqual(
        validate_keywords(scar_rec["keywords"], "SCAR-TOOL-0016"), []
    )
    for kw in scar_rec["keywords"]:
      for bad_word in FORBIDDEN_KEYWORD_FAILURE_WORDS:
        self.assertNotIn(
            bad_word,
            kw.lower(),
            f"SCAR-TOOL-0016 keyword '{kw}' must stay happy-path without '{bad_word}'",
        )

    reflex_lower = scar_rec["reflex"].lower()
    self.assertIn("one-off", reflex_lower)
    self.assertIn("sequential paginated", reflex_lower)
    self.assertIn("per-page", reflex_lower)
    self.assertIn("completion", reflex_lower)
    self.assertIn("fail-fast", reflex_lower)
    self.assertIn("production", reflex_lower)

    spoke_path = os.path.join(
        REPO_ROOT, "skills", "makeflow", "references", "scars", "tooling_and_hci.md"
    )
    with open(spoke_path, "r", encoding="utf-8") as fh:
      spoke_text = fh.read()
    sec_match = re.search(
        r"(?ms)^###\s+SCAR-TOOL-0016\b.*?(?=^###\s+SCAR-|\Z)", spoke_text
    )
    self.assertIsNotNone(sec_match)
    sec_lower = sec_match.group(0).lower()
    self.assertIn("one-off", sec_lower)
    self.assertIn("truncation", sec_lower)
    self.assertIn("sequential paginated", sec_lower)
    self.assertIn("per-page", sec_lower)
    self.assertIn("completion", sec_lower)
    self.assertIn("fail-fast", sec_lower)
    self.assertIn("production", sec_lower)

    bundled_db = os.path.join(
        REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    for query_text in (
        "sequential paginated query",
        "production resource bound",
    ):
      with self.subTest(query_text=query_text):
        rows = query_scars(bundled_db, query=query_text, limit=25)
        self.assertIn("SCAR-TOOL-0016", [r["id"] for r in rows])


if __name__ == "__main__":
  unittest.main()

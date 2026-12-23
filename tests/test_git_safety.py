#!/usr/bin/env python3
"""Unit tests for shared Git/gh safety classification in lib/guards/git_safety.py (GH-213)."""

import ast
from dataclasses import FrozenInstanceError
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

import lib.guards.git_safety as git_safety  # noqa: E402
from lib.guards.git_safety import (  # noqa: E402
    GitTokenVerdict,
    _evaluate_git_tokens_safety,
    classify_git_tokens,
    evaluate_git_safety,
)
import mcp.server as mcp_server  # noqa: E402


class TestGitTokenClassification(unittest.TestCase):
  """Tests structured GitTokenVerdict classification across all 14 Git/gh rules (GH-213)."""

  def test_verdict_is_immutable_frozen_dataclass(self):
    """Verifies GitTokenVerdict is a frozen value object preventing field mutation."""
    verdict = GitTokenVerdict(decision="allow", rule="ok")
    self.assertEqual(verdict.decision, "allow")
    self.assertEqual(verdict.rule, "ok")
    self.assertEqual(verdict.detail, "")
    self.assertEqual(verdict.positionals, ())
    with self.assertRaises((FrozenInstanceError, AttributeError)):
      verdict.decision = "deny"  # type: ignore[misc]

  def test_non_git_empty_and_shell_c_commands_allow(self):
    """Verifies empty, non-git, bare git, and SHELL_C tokens classify as allow/ok."""
    for tokens in (
        [],
        ["echo", "hello"],
        ["git"],
        ["git", "--version"],
        ["sh", "-c", "git status"],
    ):
      with self.subTest(tokens=tokens):
        verdict = classify_git_tokens(tokens)
        self.assertEqual(verdict.decision, "allow")
        self.assertEqual(verdict.rule, "ok")

  def test_gh_pr_merge_gated_and_safe_gh_allowed(self):
    """Verifies gh pr merge returns force_ask and non-merge gh commands allow."""
    for tokens in (
        ["gh", "pr", "merge", "42", "--squash"],
        ["gh", "-R", "org/repo", "pr", "merge", "42"],
        ["gh", "--repo", "org/repo", "--hostname", "github.com", "pr", "merge"],
    ):
      with self.subTest(tokens=tokens):
        verdict = classify_git_tokens(tokens)
        self.assertEqual(verdict.decision, "force_ask")
        self.assertEqual(verdict.rule, "gh_pr_merge")

    for safe_tokens in (
        ["gh", "pr", "view", "42"],
        ["gh", "issue", "list"],
        ["gh", "auth", "status"],
    ):
      with self.subTest(safe_tokens=safe_tokens):
        verdict = classify_git_tokens(safe_tokens)
        self.assertEqual(verdict.decision, "allow")
        self.assertEqual(verdict.rule, "ok")

  def test_git_reset_destructive_and_safe_flags(self):
    """Verifies git reset --hard/--merge/--keep deny while --soft allows."""
    for bad_flag in ("--hard", "--merge", "--keep"):
      with self.subTest(bad_flag=bad_flag):
        verdict = classify_git_tokens(["git", "reset", bad_flag, "HEAD~1"])
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.rule, "git_reset")
        self.assertEqual(verdict.detail, bad_flag)

    safe_verdict = classify_git_tokens(["git", "reset", "--soft", "HEAD~1"])
    self.assertEqual(safe_verdict.decision, "allow")
    self.assertEqual(safe_verdict.rule, "ok")

  def test_git_clean_force_interactive_config_and_dry_run_precedence(self):
    """Verifies git clean respects ordered -n/--no-dry-run/-f/-i and clean.requireForce=false."""
    for bad_tokens in (
        ["git", "clean", "-fd"],
        ["git", "clean", "-i"],
        ["git", "clean", "-n", "--no-dry-run", "-fd"],
        ["git", "-c", "clean.requireForce=false", "clean"],
        ["git", "-c", "clean.requireForce=false", "clean", "--no-force"],
    ):
      with self.subTest(bad_tokens=bad_tokens):
        verdict = classify_git_tokens(bad_tokens)
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.rule, "git_clean")

    for safe_tokens in (
        ["git", "clean", "-nd"],
        ["git", "clean", "-f", "--dry-run"],
        ["git", "clean", "-i", "--no-interactive"],
        ["git", "clean", "-f", "--no-force"],
    ):
      with self.subTest(safe_tokens=safe_tokens):
        verdict = classify_git_tokens(safe_tokens)
        self.assertEqual(verdict.decision, "allow")
        self.assertEqual(verdict.rule, "ok")

  def test_git_checkout_destructive_and_safe_variants(self):
    """Verifies all four destructive git checkout rules and safe branch switching."""
    cases = (
        (["git", "checkout", "-f", "main"], "git_checkout_force"),
        (["git", "checkout", "--force", "main"], "git_checkout_force"),
        (["git", "checkout", "--discard-changes", "main"], "git_checkout_force"),
        (["git", "checkout", "-p", "README.md"], "git_checkout_force"),
        (["git", "checkout", "--ours", "README.md"], "git_checkout_force"),
        (["git", "checkout", "--theirs", "README.md"], "git_checkout_force"),
        (["git", "checkout", "--pathspec-from-file=list.txt"], "git_checkout_force"),
        (["git", "checkout", "--", "README.md"], "git_checkout_double_dash"),
        (["git", "checkout", "."], "git_checkout_path"),
        (["git", "checkout", "./README.md"], "git_checkout_path"),
        (["git", "checkout", "*.py"], "git_checkout_path"),
        (["git", "checkout", "HEAD", "README.md"], "git_checkout_tree_path"),
    )
    for tokens, expected_rule in cases:
      with self.subTest(tokens=tokens):
        verdict = classify_git_tokens(tokens)
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.rule, expected_rule)

    for safe_tokens in (
        ["git", "checkout", "main"],
        ["git", "checkout", "-b", "feat/new", "main"],
        ["git", "checkout", "--orphan", "gh-pages"],
    ):
      with self.subTest(safe_tokens=safe_tokens):
        verdict = classify_git_tokens(safe_tokens)
        self.assertEqual(verdict.decision, "allow")
        self.assertEqual(verdict.rule, "ok")

  def test_git_switch_and_restore_rules(self):
    """Verifies git switch force flags and working-tree git restore denial."""
    for bad_switch in (
        ["git", "switch", "-f", "main"],
        ["git", "switch", "--force", "main"],
        ["git", "switch", "--discard-changes", "main"],
    ):
      with self.subTest(bad_switch=bad_switch):
        verdict = classify_git_tokens(bad_switch)
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.rule, "git_switch_force")

    self.assertEqual(
        classify_git_tokens(["git", "switch", "-c", "feat/x"]).decision, "allow"
    )

    for bad_restore in (
        ["git", "restore", "README.md"],
        ["git", "restore", "--staged", "--worktree", "README.md"],
        ["git", "restore", "--staged", "--no-staged", "README.md"],
    ):
      with self.subTest(bad_restore=bad_restore):
        verdict = classify_git_tokens(bad_restore)
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.rule, "git_restore_worktree")

    for safe_restore in (
        ["git", "restore", "--staged", "README.md"],
        ["git", "restore", "-S", "--worktree", "--no-worktree", "README.md"],
    ):
      with self.subTest(safe_restore=safe_restore):
        verdict = classify_git_tokens(safe_restore)
        self.assertEqual(verdict.decision, "allow")

  def test_git_stash_filter_reflog_and_update_ref_rules(self):
    """Verifies destructive stash, filter-branch/repo, reflog, and update-ref rules."""
    for sub in ("drop", "clear"):
      verdict = classify_git_tokens(["git", "stash", sub])
      self.assertEqual(verdict.decision, "deny")
      self.assertEqual(verdict.rule, "git_stash")
      self.assertEqual(verdict.detail, sub)
    push_verdict = classify_git_tokens(["git", "stash", "push", "-m", "wip"])
    self.assertEqual(push_verdict.decision, "deny")
    self.assertEqual(push_verdict.rule, "git_stash_mutate")

    for blocked_stash in (
        ["git", "stash"],
        ["git", "stash", "-u"],
        ["git", "stash", "-m", "list"],
        ["git", "stash", "-u", "list"],
        ["git", "stash", "push"],
        ["git", "stash", "save", "wip"],
        ["git", "stash", "pop"],
        ["git", "stash", "apply"],
        ["git", "stash", "create"],
        ["git", "stash", "store", "HEAD"],
        ["git", "stash", "branch", "tmp"],
    ):
      with self.subTest(blocked_stash=blocked_stash):
        verdict = classify_git_tokens(blocked_stash)
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.rule, "git_stash_mutate")

    for safe_stash in (
        ["git", "stash", "list"],
        ["git", "stash", "list", "--stat"],
        ["git", "stash", "show"],
        ["git", "stash", "show", "-p", "stash@{0}"],
    ):
      with self.subTest(safe_stash=safe_stash):
        verdict = classify_git_tokens(safe_stash)
        self.assertEqual(verdict.decision, "allow")

    for blocked_auto in (
        ["git", "rebase", "--autostash", "main"],
        ["git", "pull", "--autostash"],
        ["git", "pull", "--rebase", "--autostash"],
        ["git", "merge", "--autostash", "feat"],
        ["git", "-c", "rebase.autoStash=true", "rebase", "main"],
        ["git", "-c", "merge.autoStash=true", "merge", "feat"],
        ["git", "-c", "rebase.autoStash=1", "pull", "--rebase"],
        [
            "git",
            "-c",
            "rebase.autoStash=true",
            "-c",
            "merge.autoStash=false",
            "pull",
            "--rebase",
        ],
        [
            "git",
            "-c",
            "merge.autoStash=true",
            "-c",
            "rebase.autoStash=false",
            "pull",
        ],
        ["git", "-c", "rebase.autoStash", "rebase", "main"],
        ["git", "-c", "merge.autoStash", "merge", "feat"],
    ):
      with self.subTest(blocked_auto=blocked_auto):
        verdict = classify_git_tokens(blocked_auto)
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.rule, "git_autostash")

    self.assertEqual(
        classify_git_tokens(
            ["git", "-c", "rebase.autoStash", "-c", "rebase.autoStash=false", "rebase", "main"]
        ).decision,
        "force_ask",
    )

    self.assertEqual(
        classify_git_tokens(
            ["git", "rebase", "--autostash", "--no-autostash", "main"]
        ).decision,
        "force_ask",
    )
    self.assertEqual(
        classify_git_tokens(
            ["git", "-c", "rebase.autoStash=true", "rebase", "--no-autostash", "main"]
        ).decision,
        "force_ask",
    )
    self.assertEqual(
        classify_git_tokens(["git", "pull", "--autostash", "--no-autostash"]).decision,
        "allow",
    )

    with tempfile.TemporaryDirectory() as tmp_state_dir:
      safe_ok, reason_ok = evaluate_git_safety(
          "git stash list && git stash show -p", state_dir=tmp_state_dir
      )
      self.assertTrue(safe_ok, reason_ok)
      safe_bad, reason_bad = evaluate_git_safety(
          "git stash push -m wip", state_dir=tmp_state_dir
      )
      self.assertFalse(safe_bad)
      self.assertIn("SCAR-GIT-0031", reason_bad)
      safe_auto, reason_auto = evaluate_git_safety(
          "git rebase --autostash main", state_dir=tmp_state_dir
      )
      self.assertFalse(safe_auto)
      self.assertIn("SCAR-GIT-0031", reason_auto)

    for sub in ("filter-branch", "filter-repo"):
      verdict = classify_git_tokens(["git", sub, "--all"])
      self.assertEqual(verdict.decision, "deny")
      self.assertEqual(verdict.rule, "git_filter")
      self.assertEqual(verdict.detail, sub)

    for sub in ("delete", "expire"):
      verdict = classify_git_tokens(["git", "reflog", sub, "--all"])
      self.assertEqual(verdict.decision, "deny")
      self.assertEqual(verdict.rule, "git_reflog")
      self.assertEqual(verdict.detail, sub)
    self.assertEqual(classify_git_tokens(["git", "reflog", "show"]).decision, "allow")

    for bad_ref in (
        ["git", "update-ref", "-d", "refs/heads/old"],
        ["git", "update-ref", "--stdin"],
    ):
      verdict = classify_git_tokens(bad_ref)
      self.assertEqual(verdict.decision, "deny")
      self.assertEqual(verdict.rule, "git_update_ref")
    self.assertEqual(
        classify_git_tokens(["git", "update-ref", "refs/heads/a", "HEAD"]).decision,
        "allow",
    )

  def test_git_push_rebase_branch_and_commit_rules(self):
    """Verifies force-push denial, regular push positionals, rebase, branch force, and commit gates."""
    for bad_push in (
        ["git", "push", "-f", "origin", "feat/x"],
        ["git", "push", "--force", "origin", "feat/x"],
        ["git", "push", "--force-with-lease", "origin", "feat/x"],
        ["git", "push", "--force-with-lease=feat/x", "origin", "feat/x"],
        ["git", "push", "--force-if-includes", "origin", "feat/x"],
        ["git", "push", "--mirror", "origin"],
        ["git", "push", "origin", "+HEAD:main"],
        ["git", "-c", "remote.origin.push=+refs/heads/main:refs/heads/main", "push"],
    ):
      with self.subTest(bad_push=bad_push):
        verdict = classify_git_tokens(bad_push)
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.rule, "git_push_force")

    push_verdict = classify_git_tokens(["git", "push", "-u", "origin", "main"])
    self.assertEqual(push_verdict.decision, "force_ask")
    self.assertEqual(push_verdict.rule, "git_push")
    self.assertEqual(push_verdict.positionals, ("origin", "main"))

    rebase_verdict = classify_git_tokens(["git", "rebase", "main"])
    self.assertEqual(rebase_verdict.decision, "force_ask")
    self.assertEqual(rebase_verdict.rule, "git_rebase")

    for branch_flag in ("-D", "-M", "-C", "-f", "--force"):
      verdict = classify_git_tokens(["git", "branch", branch_flag, "feat/old"])
      self.assertEqual(verdict.decision, "force_ask")
      self.assertEqual(verdict.rule, "git_branch_force")
    self.assertEqual(
        classify_git_tokens(["git", "branch", "-d", "feat/done"]).decision,
        "allow",
    )

    commit_verdict = classify_git_tokens(["git", "commit", "-m", "feat: test"])
    self.assertEqual(commit_verdict.decision, "force_ask")
    self.assertEqual(commit_verdict.rule, "git_commit")

  def test_git_show_unbraced_var_spec_denied_and_braced_or_single_quoted_allowed(
      self,
  ):
    """Verifies SCAR-SH-0024 blocks unbraced git show $VAR:path while allowing braced and single-quoted specs (GH-601)."""
    from lib.guards.pre_tool_guard import evaluate_git_command

    with tempfile.TemporaryDirectory() as tmp_state_dir:
      for bad_cmd, bad_tokens in (
          ("git show $H:ARCHITECTURE.md", ["git", "show", "$H:ARCHITECTURE.md"]),
          ('git show "$SHA:pubspec.yaml"', ["git", "show", "$SHA:pubspec.yaml"]),
          (
              'git -C "$REPO" show --stat $COMMIT:path/to/file.py',
              ["git", "-C", "$REPO", "show", "--stat", "$COMMIT:path/to/file.py"],
          ),
      ):
        with self.subTest(bad_cmd=bad_cmd):
          verdict = classify_git_tokens(bad_tokens, raw_segment=bad_cmd)
          self.assertEqual(verdict.decision, "deny")
          self.assertEqual(verdict.rule, "git_show_unbraced_var")

          safe_mcp, reason_mcp = evaluate_git_safety(
              bad_cmd, state_dir=tmp_state_dir
          )
          self.assertFalse(safe_mcp)
          self.assertIn("SCAR-SH-0024", reason_mcp)

          hook_res = evaluate_git_command(
              bad_cmd, has_review=False, state_dir=tmp_state_dir
          )
          self.assertEqual(hook_res["decision"], "deny")
          self.assertIn("SCAR-SH-0024", hook_res["reason"])

      for safe_cmd, safe_tokens in (
          ('git show "${H}:ARCHITECTURE.md"', ["git", "show", "${H}:ARCHITECTURE.md"]),
          ('git show "${SHA}:path/to/file.py"', ["git", "show", "${SHA}:path/to/file.py"]),
          ("git show HEAD:README.md", ["git", "show", "HEAD:README.md"]),
          ("git show '$H:ARCHITECTURE.md'", ["git", "show", "$H:ARCHITECTURE.md"]),
          ("git show --format=%H:%s HEAD", ["git", "show", "--format=%H:%s", "HEAD"]),
      ):
        with self.subTest(safe_cmd=safe_cmd):
          verdict = classify_git_tokens(safe_tokens, raw_segment=safe_cmd)
          self.assertEqual(verdict.decision, "allow")
          self.assertEqual(verdict.rule, "ok")

          safe_mcp, reason_mcp = evaluate_git_safety(
              safe_cmd, state_dir=tmp_state_dir
          )
          self.assertTrue(safe_mcp, reason_mcp)

          hook_res = evaluate_git_command(
              safe_cmd, has_review=False, state_dir=tmp_state_dir
          )
          self.assertEqual(hook_res["decision"], "allow", hook_res)

      # Round 1 BLOCKER-1 & BLOCKER-2 regressions: shell -c/eval wrappers, line
      # continuations, escaped spaces, mixed quotes, and standalone git show flags.
      for bypass_cmd in (
          "zsh -c 'git show $H:ARCHITECTURE.md'",
          "bash -c 'git show $H:ARCHITECTURE.md'",
          "sh -c 'git show $H:ARCHITECTURE.md'",
          "eval 'git show $H:ARCHITECTURE.md'",
          "git show \\\n $H:ARCHITECTURE.md",
          r"git show $H:foo\ bar.md",
          'git show $H:"ARCHITECTURE.md"',
          "git show -U $H:ARCHITECTURE.md",
          "git show -C $H:ARCHITECTURE.md",
          "git show --notes $H:ARCHITECTURE.md",
          "git show --abbrev $H:ARCHITECTURE.md",
          "git show --relative $H:ARCHITECTURE.md",
          "git show --pretty $H:ARCHITECTURE.md",
          "git show -- $H:ARCHITECTURE.md",
      ):
        with self.subTest(bypass_cmd=bypass_cmd):
          safe_mcp, reason_mcp = evaluate_git_safety(
              bypass_cmd, state_dir=tmp_state_dir
          )
          self.assertFalse(safe_mcp, f"MCP must deny: {bypass_cmd}")
          self.assertIn("SCAR-SH-0024", reason_mcp)

          hook_res = evaluate_git_command(
              bypass_cmd, has_review=False, state_dir=tmp_state_dir
          )
          self.assertEqual(
              hook_res["decision"], "deny", f"Hook must deny: {bypass_cmd}"
          )
          self.assertIn("SCAR-SH-0024", hook_res["reason"])

      # Safe chained commands and escaped dollar signs must remain allowed.
      for safe_chained in (
          'echo "git show $H:ARCHITECTURE.md" && git show \'$H:ARCHITECTURE.md\'',
          r"git show \$H:ARCHITECTURE.md",
          r'git show "\$H:ARCHITECTURE.md"',
          'zsh -c \'git show "${H}:ARCHITECTURE.md"\'',
          "git show -U HEAD:README.md",
      ):
        with self.subTest(safe_chained=safe_chained):
          safe_mcp, reason_mcp = evaluate_git_safety(
              safe_chained, state_dir=tmp_state_dir
          )
          self.assertTrue(safe_mcp, f"MCP must allow {safe_chained}: {reason_mcp}")

          hook_res = evaluate_git_command(
              safe_chained, has_review=False, state_dir=tmp_state_dir
          )
          self.assertEqual(
              hook_res["decision"],
              "allow",
              f"Hook must allow {safe_chained}: {hook_res}",
          )


class TestGitSafetyEvaluationAndReExports(unittest.TestCase):
  """Tests MCP safety evaluators, Target 90 routing, and mcp.server re-export identity (GH-213)."""

  def test_evaluate_git_tokens_safety_preserves_mcp_reasons(self):
    """Verifies _evaluate_git_tokens_safety emits exact MCP tuples for deny, gate, and allow."""
    self.assertEqual(
        _evaluate_git_tokens_safety(["git", "reset", "--hard"]),
        (False, "Destructive Git command blocked: git reset --hard"),
    )
    self.assertEqual(
        _evaluate_git_tokens_safety(["git", "push", "--force", "origin", "main"]),
        (False, "Destructive Git command blocked: force-push is forbidden"),
    )
    self.assertEqual(
        _evaluate_git_tokens_safety(["gh", "pr", "merge", "10"]),
        (True, "Requires human operator approval at Target 75 Landing Gate"),
    )
    self.assertEqual(
        _evaluate_git_tokens_safety(["git", "push", "origin", "feat/x"]),
        (True, "Requires human operator approval at Target 60 Push Gate"),
    )
    self.assertEqual(
        _evaluate_git_tokens_safety(["git", "commit", "-m", "feat: x"], is_t90_commit=False),
        (True, "Requires human operator approval at Target 50 Commit Gate"),
    )
    self.assertEqual(
        _evaluate_git_tokens_safety(["git", "commit", "-m", "docs(history): x"], is_t90_commit=True),
        (True, "Requires human operator approval at Target 90 History Ledger Gate"),
    )
    self.assertEqual(
        _evaluate_git_tokens_safety(["git", "status"]),
        (True, "OK"),
    )

  def test_evaluate_git_safety_target90_and_precedence_with_temp_state_dir(self):
    """Verifies evaluate_git_safety Target 90 routing and deny-over-gate precedence."""
    with tempfile.TemporaryDirectory() as state_dir:
      next_action = os.path.join(state_dir, "99_next_action.md")
      with open(next_action, "w", encoding="utf-8") as f:
        f.write("# 99_next_action\n- Active Target: Target 90 (finish)\n")

      safe_t90, reason_t90 = evaluate_git_safety(
          "git commit -m 'chore: release notes' CHANGELOG.md",
          state_dir=state_dir,
      )
      self.assertTrue(safe_t90)
      self.assertIn("Target 90 History Ledger Gate", reason_t90)

      safe_mixed, reason_mixed = evaluate_git_safety(
          "git commit -m 'docs(changelog): a' && git commit -m 'feat: b'",
          state_dir=state_dir,
      )
      self.assertTrue(safe_mixed)
      self.assertIn("Target 50 Commit Gate", reason_mixed)

      safe_deny, reason_deny = evaluate_git_safety(
          "git commit -m 'feat: a' && git reset --hard",
          state_dir=state_dir,
      )
      self.assertFalse(safe_deny)
      self.assertIn("git reset --hard", reason_deny)

  def test_mcp_server_reexports_git_safety_by_identity_and_has_no_inline_defs(self):
    """Verifies SCAR-LANG-DART-GENUI-0008 re-export identity and zero inline helper defs in mcp/server.py."""
    self.assertIs(
        mcp_server._evaluate_git_tokens_safety,
        git_safety._evaluate_git_tokens_safety,
    )
    self.assertIs(
        mcp_server.evaluate_git_safety,
        git_safety.evaluate_git_safety,
    )

    server_path = os.path.join(REPO_ROOT, "mcp", "server.py")
    with open(server_path, "r", encoding="utf-8") as f:
      tree = ast.parse(f.read(), filename=server_path)
    top_level_defs = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for extracted in (
        "_evaluate_git_tokens_safety",
        "evaluate_git_safety",
        "detect_hosting_mode",
        "poll_ci_status",
    ):
      self.assertNotIn(
          extracted,
          top_level_defs,
          f"mcp/server.py must not define {extracted} inline after GH-213 extraction",
      )

  def test_lib_git_safety_has_no_shebang_header(self):
    """Verifies lib/guards/git_safety.py complies with SCAR-ARCH-0005 zero-shebang library rule."""
    mod_path = os.path.join(REPO_ROOT, "lib", "guards", "git_safety.py")
    with open(mod_path, "r", encoding="utf-8") as f:
      first_line = f.readline()
    self.assertFalse(first_line.startswith("#!"))

  def test_scar_git_31_codified_in_manuals_and_bundled_registry(self):
    """Verifies SCAR-GIT-0031 appears in manuals and SCAR-GIT-0031 is queryable in bundled SQLite (GH-379)."""
    from lib.scars.candidate import ScarCandidateValidator, validate_socratic_probe
    from lib.scars.db import query_scars

    for rel_path in (
        "skills/makeflow/references/scars/git_and_shell.md",
        "skills/makeflow/references/09_synthetic_scars_catalog.md",
        "skills/makeflow/references/10_security_and_data_isolation.md",
        "skills/makeflow/references/05_pre_commit_hygiene.md",
    ):
      abs_path = os.path.join(REPO_ROOT, rel_path)
      with open(abs_path, "r", encoding="utf-8") as fh:
        content = fh.read()
      self.assertIn("SCAR-GIT-0031", content, f"Missing SCAR-GIT-0031 in {rel_path}")

    bundled_db = os.path.join(
        REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    import sqlite3

    ro_conn = sqlite3.connect(f"file:{bundled_db}?mode=ro", uri=True)
    try:
      freelist = int(ro_conn.execute("PRAGMA freelist_count").fetchone()[0])
    finally:
      ro_conn.close()
    self.assertEqual(freelist, 0, f"Bundled DB has {freelist} un-vacuumed freelist pages")

    matches = query_scars(bundled_db, query="SCAR-GIT-0031", limit=5)
    by_id = {m["id"]: m for m in matches}
    self.assertIn("SCAR-GIT-0031", by_id)
    row = by_id["SCAR-GIT-0031"]
    self.assertEqual(row["source"], "makeflow")
    self.assertEqual(row["original_id"], "SCAR-GIT-31")
    self.assertEqual(row["category"], "GIT")
    self.assertEqual(row["languages"], ["universal"])
    self.assertEqual(
        ScarCandidateValidator().validate(row, enforce_raw_parity=False), []
    )
    self.assertEqual(
        validate_socratic_probe(row["socratic_probe"], "SCAR-GIT-0031"), []
    )


if __name__ == "__main__":
  unittest.main()

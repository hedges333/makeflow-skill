#!/usr/bin/env python3
"""Hermetic unit and integration tests for the Target 40 large-diff guard (GH-909).

Verifies small unscoped diffs, unconditional metadata-only flag allowances,
oversized unscoped diffs and unscoped --diff-filter calls, path-scoped
single-file vs oversized multi-file diffs, Deleted/Renamed (D/R) visibility
under --diff-filter=a, canonical $(git merge-base ...) and $APPROVED_TREE
resolution without shell=True, threshold opt-out, PreToolUse hook integration,
MCP workflow_safety_check parity, and governance registration.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

_HERMETIC_GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test User",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test User",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def _git(repo_dir: str, *args: str) -> subprocess.CompletedProcess:
  """Runs a hermetic Git command in repo_dir without touching global config."""
  env = dict(os.environ)
  env.update(_HERMETIC_GIT_ENV)
  return subprocess.run(
      ["git", "-C", repo_dir, *args],
      capture_output=True,
      text=True,
      env=env,
      check=True,
  )


def _init_repo(repo_dir: str) -> None:
  """Initializes a hermetic Git repository with an initial main commit."""
  _git(repo_dir, "init", "-b", "main")
  with open(os.path.join(repo_dir, "base.py"), "w", encoding="utf-8") as fh:
    fh.write("x = 1\n")
  _git(repo_dir, "add", "base.py")
  _git(repo_dir, "commit", "-m", "initial commit")


def _write_lines(repo_dir: str, rel_path: str, count: int, prefix: str = "line") -> None:
  """Writes count deterministic text lines to repo_dir/rel_path."""
  full = os.path.join(repo_dir, rel_path)
  os.makedirs(os.path.dirname(full), exist_ok=True)
  with open(full, "w", encoding="utf-8") as fh:
    for idx in range(count):
      fh.write(f"{prefix}_{idx} = {idx}\n")


class TestLargeDiffGuard(unittest.TestCase):
  """Tests GH-909 large git diff detection, Target 40 ref resolution, and parity."""

  def test_allows_small_unscoped_diffs_and_exact_threshold_boundary(self) -> None:
    """Small unscoped diffs and diffs equal to max_lines stay allowed; max_lines+1 denies."""
    from lib.guards.large_diff_guard import (
        VIOLATION_CODE,
        classify_large_diff,
        evaluate_large_diff_safety,
    )

    with tempfile.TemporaryDirectory() as repo_dir:
      _init_repo(repo_dir)
      _write_lines(repo_dir, "base.py", 20, prefix="small")

      verdict = classify_large_diff(
          "git diff", repo_root=repo_dir, max_lines=400
      )
      self.assertEqual(verdict.decision, "allow")
      dec, reason = evaluate_large_diff_safety(
          "git diff", workspace_paths=[repo_dir], max_lines=400
      )
      self.assertEqual(dec, "allow")
      self.assertEqual(reason, "")

      # Exact boundary: base.py had 1 line replaced by 400 lines -> 401 changed lines;
      # replace with 399 lines -> 1 deleted + 399 added = 400 changed lines.
      _write_lines(repo_dir, "base.py", 399, prefix="exact")
      at_limit = classify_large_diff(
          "git diff", repo_root=repo_dir, max_lines=400
      )
      self.assertEqual(at_limit.decision, "allow")
      self.assertEqual(at_limit.changed_lines, 400)

      # 400 added + 1 deleted = 401 changed lines -> exceeds 400.
      _write_lines(repo_dir, "base.py", 400, prefix="over")
      over_limit = classify_large_diff(
          "git diff", repo_root=repo_dir, max_lines=400
      )
      self.assertEqual(over_limit.decision, "deny")
      self.assertEqual(over_limit.changed_lines, 401)
      dec_over, msg_over = evaluate_large_diff_safety(
          "git diff", workspace_paths=[repo_dir], max_lines=400
      )
      self.assertEqual(dec_over, "deny")
      self.assertIn(VIOLATION_CODE, msg_over)
      self.assertIn("--stat --summary", msg_over)
      self.assertIn("--diff-filter=a", msg_over)
      self.assertIn("read_file", msg_over)

  def test_allows_metadata_only_flags_unconditionally_and_blocks_patch_combos(
      self,
  ) -> None:
    """Metadata-only git diff flags stay allowed on huge diffs unless patch output is forced."""
    from lib.guards.large_diff_guard import evaluate_large_diff_safety

    with tempfile.TemporaryDirectory() as repo_dir:
      _init_repo(repo_dir)
      _write_lines(repo_dir, "base.py", 600, prefix="huge")

      metadata_cmds = (
          "git diff --stat",
          "git diff --stat --summary",
          "git diff --stat=120",
          "git diff --numstat",
          "git diff --shortstat",
          "git diff --summary",
          "git diff --name-only",
          "git diff --name-status",
          "git diff --check",
          "git diff -s",
          "git diff --no-patch",
      )
      for cmd in metadata_cmds:
        with self.subTest(cmd=cmd):
          dec, reason = evaluate_large_diff_safety(
              cmd, workspace_paths=[repo_dir], max_lines=400
          )
          self.assertEqual(dec, "allow", f"Expected allow for {cmd}, got {reason}")
          self.assertEqual(reason, "")

      for patch_cmd in (
          "git diff --stat -p",
          "git diff --stat --patch",
          "git diff --patch-with-stat",
      ):
        with self.subTest(patch_cmd=patch_cmd):
          dec, _ = evaluate_large_diff_safety(
              patch_cmd, workspace_paths=[repo_dir], max_lines=400
          )
          self.assertEqual(dec, "deny", f"Expected deny for {patch_cmd}")

  def test_blocks_unscoped_diff_filter_and_dot_pathspec_above_threshold(self) -> None:
    """Unscoped --diff-filter=a and dot pathspecs exceeding threshold are blocked."""
    from lib.guards.large_diff_guard import evaluate_large_diff_safety

    with tempfile.TemporaryDirectory() as repo_dir:
      _init_repo(repo_dir)
      _write_lines(repo_dir, "mod_a.py", 2, prefix="init_a")
      _write_lines(repo_dir, "mod_b.py", 2, prefix="init_b")
      _git(repo_dir, "add", "mod_a.py", "mod_b.py")
      _git(repo_dir, "commit", "-m", "add base modules")

      _write_lines(repo_dir, "mod_a.py", 260, prefix="changed_a")
      _write_lines(repo_dir, "mod_b.py", 260, prefix="changed_b")
      _write_lines(repo_dir, "brand_new.py", 500, prefix="added_only")
      _git(repo_dir, "add", "-A")

      for blocked_cmd in (
          "git diff --cached",
          "git diff --cached --diff-filter=a",
          "git diff --cached --diff-filter a",
          "git diff --cached -- .",
          "git diff --cached -- ./",
      ):
        with self.subTest(cmd=blocked_cmd):
          dec, reason = evaluate_large_diff_safety(
              blocked_cmd, workspace_paths=[repo_dir], max_lines=400
          )
          self.assertEqual(dec, "deny")
          self.assertIn("--diff-filter=a", reason)

      # When non-added changes are small (20 lines) while added file is huge (500 lines),
      # unscoped git diff is blocked, while unscoped --diff-filter=a measures only 20 lines and passes.
      _write_lines(repo_dir, "mod_a.py", 10, prefix="small_a")
      _write_lines(repo_dir, "mod_b.py", 10, prefix="small_b")
      _git(repo_dir, "add", "-A")

      dec_all, _ = evaluate_large_diff_safety(
          "git diff --cached", workspace_paths=[repo_dir], max_lines=400
      )
      self.assertEqual(dec_all, "deny")

      dec_filtered, _ = evaluate_large_diff_safety(
          "git diff --cached --diff-filter=a",
          workspace_paths=[repo_dir],
          max_lines=400,
      )
      self.assertEqual(dec_filtered, "allow")

  def test_path_scoped_single_file_vs_oversized_multi_file_diffs(self) -> None:
    """Single-file path-scoped diffs always pass; oversized multi-file diffs block."""
    from lib.guards.large_diff_guard import evaluate_large_diff_safety

    with tempfile.TemporaryDirectory() as repo_dir:
      _init_repo(repo_dir)
      _write_lines(repo_dir, "src/big_one.py", 5, prefix="init1")
      _write_lines(repo_dir, "src/big_two.py", 5, prefix="init2")
      _write_lines(repo_dir, "src/tiny_a.py", 5, prefix="t1")
      _write_lines(repo_dir, "src/tiny_b.py", 5, prefix="t2")
      _git(repo_dir, "add", "-A")
      _git(repo_dir, "commit", "-m", "seed files")

      _write_lines(repo_dir, "src/big_one.py", 450, prefix="mod1")
      _write_lines(repo_dir, "src/big_two.py", 450, prefix="mod2")
      _write_lines(repo_dir, "src/tiny_a.py", 20, prefix="tm1")
      _write_lines(repo_dir, "src/tiny_b.py", 20, prefix="tm2")

      # Single-file path-scoped diff > 400 lines MUST stay allowed (no deadlock).
      for ok_cmd in (
          "git diff -- src/big_one.py",
          "git diff --diff-filter=a -- src/big_one.py",
          "git diff src/big_one.py",
          "git diff --diff-filter=a -- src/tiny_a.py src/tiny_b.py",
      ):
        with self.subTest(ok_cmd=ok_cmd):
          dec, reason = evaluate_large_diff_safety(
              ok_cmd, workspace_paths=[repo_dir], max_lines=400
          )
          self.assertEqual(dec, "allow", f"Expected allow for {ok_cmd}, got {reason}")

      # Oversized multi-file path-scoped diffs (>400 lines across >=2 files) block.
      for bad_cmd in (
          "git diff --diff-filter=a -- src/big_one.py src/big_two.py",
          "git diff --diff-filter=a -- src/",
      ):
        with self.subTest(bad_cmd=bad_cmd):
          dec, reason = evaluate_large_diff_safety(
              bad_cmd, workspace_paths=[repo_dir], max_lines=400
          )
          self.assertEqual(dec, "deny", f"Expected deny for {bad_cmd}")
          self.assertIn("--stat --summary", reason)

  def test_deleted_and_renamed_files_stay_visible_under_lowercase_diff_filter_a(
      self,
  ) -> None:
    """Lowercase --diff-filter=a hides only A files while preserving D, R, and M visibility."""
    from lib.guards.large_diff_guard import evaluate_large_diff_safety

    with tempfile.TemporaryDirectory() as repo_dir:
      _init_repo(repo_dir)
      _write_lines(repo_dir, "legacy_fallback.py", 450, prefix="fallback")
      _write_lines(repo_dir, "old_name.py", 200, prefix="orig")
      _git(repo_dir, "add", "-A")
      _git(repo_dir, "commit", "-m", "add fallback and rename target")

      # Delete legacy_fallback.py (D), rename+edit old_name.py -> new_name.py (R),
      # modify base.py (M), and add fresh.py (A).
      os.unlink(os.path.join(repo_dir, "legacy_fallback.py"))
      os.unlink(os.path.join(repo_dir, "old_name.py"))
      with open(os.path.join(repo_dir, "new_name.py"), "w", encoding="utf-8") as fh:
        for idx in range(200):
          if idx == 0:
            fh.write("orig_0 = 999\n")
          else:
            fh.write(f"orig_{idx} = {idx}\n")
      _write_lines(repo_dir, "base.py", 5, prefix="mod")
      _write_lines(repo_dir, "fresh.py", 500, prefix="brand_new")
      _git(repo_dir, "add", "-A")

      # Prove real Git --diff-filter=a keeps D, R, M and hides A.
      name_status = _git(
          repo_dir, "diff", "--cached", "--diff-filter=a", "--name-status"
      ).stdout
      self.assertIn("legacy_fallback.py", name_status)
      self.assertIn("new_name.py", name_status)
      self.assertIn("base.py", name_status)
      self.assertNotIn("fresh.py", name_status)

      # Unscoped --diff-filter=a counts the 450-line deletion and blocks (>400).
      dec_unscoped, _ = evaluate_large_diff_safety(
          "git diff --cached --diff-filter=a",
          workspace_paths=[repo_dir],
          max_lines=400,
      )
      self.assertEqual(dec_unscoped, "deny")

      # Path-scoped single deleted file or renamed file is allowed.
      dec_del, _ = evaluate_large_diff_safety(
          "git diff --cached --diff-filter=a -- legacy_fallback.py",
          workspace_paths=[repo_dir],
          max_lines=400,
      )
      self.assertEqual(dec_del, "allow")

      dec_ren, _ = evaluate_large_diff_safety(
          "git diff --cached --diff-filter=a -- old_name.py new_name.py",
          workspace_paths=[repo_dir],
          max_lines=400,
      )
      self.assertEqual(dec_ren, "allow")

  def test_resolves_canonical_target40_merge_base_and_approved_tree_forms(
      self,
  ) -> None:
    """Resolves $(git merge-base HEAD origin/main) and $APPROVED_TREE via Python Git plumbing."""
    from lib.guards.large_diff_guard import evaluate_large_diff_safety

    with tempfile.TemporaryDirectory() as repo_dir:
      _init_repo(repo_dir)
      base_sha = _git(repo_dir, "rev-parse", "HEAD").stdout.strip()
      _git(repo_dir, "update-ref", "refs/remotes/origin/main", base_sha)
      _git(repo_dir, "checkout", "-b", "feat/909-test")

      _write_lines(repo_dir, "base.py", 500, prefix="feature")
      _git(repo_dir, "add", "-A")
      tree_sha = _git(repo_dir, "write-tree").stdout.strip()
      state_dir = os.path.join(repo_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(tree_sha + "\n")

      # Canonical multiline Target 40 form
      multiline_cmd = (
          "APPROVED_TREE=$(cat .workflow/state/approved_tree.txt)\n"
          'git diff $(git merge-base HEAD origin/main) "$APPROVED_TREE"'
      )
      dec1, reason1 = evaluate_large_diff_safety(
          multiline_cmd, workspace_paths=[repo_dir], state_dir=state_dir, max_lines=400
      )
      self.assertEqual(dec1, "deny")
      self.assertIn("--stat --summary", reason1)

      # Direct $APPROVED_TREE reference without inline assignment (reads state_dir/approved_tree.txt)
      direct_cmd = 'git diff $(git merge-base HEAD origin/main) "$APPROVED_TREE"'
      dec2, _ = evaluate_large_diff_safety(
          direct_cmd, workspace_paths=[repo_dir], state_dir=state_dir, max_lines=400
      )
      self.assertEqual(dec2, "deny")

      # Variable-captured merge-base + inline $(cat ...)
      var_cmd = (
          "BASE=$(git merge-base HEAD origin/main) && "
          'git diff "$BASE" "$(cat .workflow/state/approved_tree.txt)"'
      )
      dec3, _ = evaluate_large_diff_safety(
          var_cmd, workspace_paths=[repo_dir], state_dir=state_dir, max_lines=400
      )
      self.assertEqual(dec3, "deny")

      # Canonical --stat --summary stays allowed
      stat_cmd = (
          "APPROVED_TREE=$(cat .workflow/state/approved_tree.txt) && "
          'git diff --stat --summary $(git merge-base HEAD origin/main) "$APPROVED_TREE"'
      )
      dec_stat, _ = evaluate_large_diff_safety(
          stat_cmd, workspace_paths=[repo_dir], state_dir=state_dir, max_lines=400
      )
      self.assertEqual(dec_stat, "allow")

      # Canonical single-file path-scoped diff stays allowed
      scoped_cmd = (
          "APPROVED_TREE=$(cat .workflow/state/approved_tree.txt) && "
          'git diff --diff-filter=a $(git merge-base HEAD origin/main) "$APPROVED_TREE" -- base.py'
      )
      dec_scoped, _ = evaluate_large_diff_safety(
          scoped_cmd, workspace_paths=[repo_dir], state_dir=state_dir, max_lines=400
      )
      self.assertEqual(dec_scoped, "allow")

  def test_opt_out_custom_threshold_cd_git_c_and_safe_plumbing_guards(self) -> None:
    """Supports max_lines=0 opt-out, git -C / cd repo tracking, and rejects unsafe substitutions."""
    from lib.guards.large_diff_guard import classify_large_diff, evaluate_large_diff_safety

    with tempfile.TemporaryDirectory() as repo_dir:
      _init_repo(repo_dir)
      _write_lines(repo_dir, "base.py", 500, prefix="optout")

      # max_lines=0 disables the guard completely.
      dec_off, _ = evaluate_large_diff_safety(
          "git diff", workspace_paths=[repo_dir], max_lines=0
      )
      self.assertEqual(dec_off, "allow")

      # git -C and cd resolve the repository even without workspace_paths.
      dec_dash_c, _ = evaluate_large_diff_safety(
          f"git -C '{repo_dir}' diff", workspace_paths=[], max_lines=400
      )
      self.assertEqual(dec_dash_c, "deny")

      dec_cd, _ = evaluate_large_diff_safety(
          f"cd '{repo_dir}' && git diff", workspace_paths=[], max_lines=400
      )
      self.assertEqual(dec_cd, "deny")

      # --no-index stays allowed.
      dec_noindex, _ = evaluate_large_diff_safety(
          "git diff --no-index a.txt b.txt",
          workspace_paths=[repo_dir],
          max_lines=400,
      )
      self.assertEqual(dec_noindex, "allow")

      # Option injection inside $(git merge-base --evil HEAD) or non-plumbing $(rm -rf /)
      # must never execute unsafe commands and fails open cleanly.
      invoked_args = []

      def _spy_runner(cwd, args):
        invoked_args.append(list(args))
        return subprocess.CompletedProcess(args=args, returncode=1, stdout="", stderr="")

      classify_large_diff(
          "git diff $(rm -rf /tmp/nonexistent) HEAD",
          repo_root=repo_dir,
          max_lines=400,
          git_runner=_spy_runner,
      )
      for call in invoked_args:
        self.assertNotIn("rm", call)

      invoked_args.clear()
      classify_large_diff(
          "git diff $(git merge-base --evil HEAD) HEAD",
          repo_root=repo_dir,
          max_lines=400,
          git_runner=_spy_runner,
      )
      for call in invoked_args:
        self.assertNotIn("--evil", call)

    # Non-Git directory fails open cleanly.
    with tempfile.TemporaryDirectory() as plain_dir:
      dec_plain, _ = evaluate_large_diff_safety(
          "git diff", workspace_paths=[plain_dir], max_lines=400
      )
      self.assertEqual(dec_plain, "allow")

  def test_pre_tool_guard_subprocess_mcp_and_governance_registration(self) -> None:
    """Verifies scripts/pre_tool_guard.py, MCP workflow_safety_check, and governance registries."""
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.large_diff_guard import VIOLATION_CODE
    from lib.guards.pre_tool_guard import GOVERNANCE_FILE_RELPATHS
    from lib.guards.tdd_guard import CORE_GOVERNANCE_FILES
    import mcp.server as mcp_server

    self.assertIn("lib/guards/large_diff_guard.py", CORE_GOVERNANCE_FILES)
    self.assertIn("lib/guards/large_diff_guard.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn("lib/guards/large_diff_guard.py", HARNESS_INTERNAL_RELPATHS)

    hook_script = os.path.join(REPO_ROOT, "scripts", "pre_tool_guard.py")
    with tempfile.TemporaryDirectory() as repo_dir:
      _init_repo(repo_dir)
      _write_lines(repo_dir, "base.py", 500, prefix="hook")

      env = dict(os.environ)
      env.pop("MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES", None)
      env["MAKEFLOW_DISABLE_ALERTS"] = "1"

      deny_payload = {
          "workspacePaths": [repo_dir],
          "toolCall": {"name": "run_command", "args": {"CommandLine": "git diff"}},
      }
      proc_deny = subprocess.run(
          [sys.executable, hook_script],
          input=json.dumps(deny_payload),
          text=True,
          capture_output=True,
          env=env,
          check=False,
      )
      self.assertEqual(proc_deny.returncode, 0)
      res_deny = json.loads(proc_deny.stdout)
      self.assertEqual(res_deny["decision"], "deny")
      self.assertIn(VIOLATION_CODE, res_deny["reason"])

      stat_payload = {
          "workspacePaths": [repo_dir],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git diff --stat --summary"},
          },
      }
      proc_stat = subprocess.run(
          [sys.executable, hook_script],
          input=json.dumps(stat_payload),
          text=True,
          capture_output=True,
          env=env,
          check=False,
      )
      self.assertEqual(proc_stat.returncode, 0)
      self.assertEqual(json.loads(proc_stat.stdout)["decision"], "allow")

      # MCP workflow_safety_check blocks large unscoped diff by default.
      mcp_deny = mcp_server.handle_tools_call(
          1,
          "workflow_safety_check",
          {"commandLine": "git diff", "workspaceDir": repo_dir},
      )
      data_deny = json.loads(mcp_deny["result"]["content"][0]["text"])
      self.assertFalse(data_deny["safe"])
      self.assertIn(VIOLATION_CODE, data_deny["reason"])

      # Opt-out via .workflow/config.json allows both hook and MCP.
      cfg_path = os.path.join(repo_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"largeDiffMaxLines": 0}}, fh)

      proc_optout = subprocess.run(
          [sys.executable, hook_script],
          input=json.dumps(deny_payload),
          text=True,
          capture_output=True,
          env=env,
          check=False,
      )
      self.assertEqual(proc_optout.returncode, 0)
      self.assertEqual(json.loads(proc_optout.stdout)["decision"], "allow")

      mcp_optout = mcp_server.handle_tools_call(
          2,
          "workflow_safety_check",
          {"commandLine": "git diff", "workspaceDir": repo_dir},
      )
      data_optout = json.loads(mcp_optout["result"]["content"][0]["text"])
      self.assertTrue(data_optout["safe"])
      self.assertEqual(data_optout["reason"], "OK")

  def test_critic_prompts_protocol_and_docs_enforce_split_diff_acquisition(
      self,
  ) -> None:
    """Verifies Target 40 prompts, manuals, and config docs mandate split diff acquisition in Simple English."""
    from lib.simple_english import check_simple_english_prose

    def _read(rel: str) -> str:
      with open(os.path.join(REPO_ROOT, rel), "r", encoding="utf-8") as fh:
        return fh.read()

    def _strip_frontmatter(text: str) -> str:
      if text.startswith("---\n"):
        parts = text.split("\n---\n", 1)
        if len(parts) == 2:
          return parts[1]
      return text

    monolithic_line = 'git diff $(git merge-base HEAD origin/main) "$APPROVED_TREE"'

    for agent_rel in (
        "agents/adversarial-critic.md",
        "adapters/opencode/agents/adversarial-critic.md",
        "adapters/grok/agents/adversarial-critic.md",
    ):
      with self.subTest(file=agent_rel):
        text = _read(agent_rel)
        self.assertIn("--stat --summary", text)
        self.assertIn("--diff-filter=a", text)
        self.assertNotIn(monolithic_line, text)
        self.assertEqual(
            check_simple_english_prose(
                _strip_frontmatter(text), context_label=agent_rel
            ),
            (),
        )

    proto_rel = "skills/makeflow/references/04_critic_protocol.md"
    proto_text = _read(proto_rel)
    for token in (
        "--stat --summary",
        "--diff-filter=a",
        "read_file",
        "SCAR-TEST-0024",
        "T30 -> T40",
        "approved_tree.txt",
        "Round 1",
        "Round 2",
    ):
      self.assertIn(token, proto_text, f"{proto_rel} missing {token!r}")
    self.assertNotIn(monolithic_line, proto_text)
    self.assertLess(os.path.getsize(os.path.join(REPO_ROOT, proto_rel)), 13000)
    self.assertEqual(
        check_simple_english_prose(proto_text, context_label=proto_rel), ()
    )

    sup_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
    sup_text = _read(sup_rel)
    self.assertIn("--stat --summary", sup_text)
    self.assertIn("--diff-filter=a", sup_text)
    self.assertLess(os.path.getsize(os.path.join(REPO_ROOT, sup_rel)), 28000)
    self.assertEqual(
        check_simple_english_prose(sup_text, context_label=sup_rel), ()
    )

    for cfg_doc in (
        "skills/makeflow/references/13_configuration_and_user_preferences.md",
        "docs/configuration.md",
    ):
      with self.subTest(file=cfg_doc):
        doc_text = _read(cfg_doc)
        self.assertIn("guards.largeDiffMaxLines", doc_text)
        self.assertIn("MAKEFILE_WORKFLOW_GUARDS_LARGE_DIFF_MAX_LINES", doc_text)

    cfg_md = _read("docs/configuration.md")
    large_diff_section = cfg_md.split("## Large-Diff Guard Threshold")[1].split(
        "\n---\n"
    )[0]
    self.assertEqual(
        check_simple_english_prose(
            large_diff_section, context_label="docs/configuration.md"
        ),
        (),
    )

  def test_optional_eq_flags_readonly_isolation_and_non_value_flags(self) -> None:
    """Round 1 BLOCKER-1 & BLOCKER-2: optional-= and boolean flags never drop tokens or write files."""
    from lib.guards.large_diff_guard import (
        classify_large_diff,
        evaluate_large_diff_safety,
    )

    with tempfile.TemporaryDirectory() as repo_dir:
      _init_repo(repo_dir)
      _write_lines(repo_dir, "src/big_one.py", 5, prefix="init1")
      _write_lines(repo_dir, "src/big_two.py", 5, prefix="init2")
      _git(repo_dir, "add", "-A")
      _git(repo_dir, "commit", "-m", "seed")

      _write_lines(repo_dir, "src/big_one.py", 450, prefix="mod1")
      _write_lines(repo_dir, "src/big_two.py", 450, prefix="mod2")
      _git(repo_dir, "add", "-A")
      _git(repo_dir, "commit", "-m", "big commit")

      # Working tree edits on top for working-tree diff tests too
      _write_lines(repo_dir, "src/big_one.py", 460, prefix="wt1")
      _write_lines(repo_dir, "src/big_two.py", 460, prefix="wt2")

      # Optional-= and boolean flags followed by --stat stay allowed.
      for ok_cmd in (
          "git diff --find-renames --stat",
          "git diff --find-copies --stat",
          "git diff --relative --stat",
          "git diff --word-diff --stat",
          "git diff --color-moved --stat",
          "git diff --abbrev --stat",
          "git diff --submodule --stat",
          "git diff --relative src/big_one.py",
          "git diff -D src/big_one.py",
      ):
        with self.subTest(ok_cmd=ok_cmd):
          dec, reason = evaluate_large_diff_safety(
              ok_cmd, workspace_paths=[repo_dir], max_lines=400
          )
          self.assertEqual(dec, "allow", f"Expected allow for {ok_cmd}, got {reason}")

      # --color-moved HEAD~1 must not swallow HEAD~1; it blocks the oversized diff.
      dec_cm, _ = evaluate_large_diff_safety(
          "git diff --color-moved HEAD~1",
          workspace_paths=[repo_dir],
          max_lines=400,
      )
      self.assertEqual(dec_cm, "deny")

      # --relative --output=<probe> and --diff-filter --output=<probe> must NOT write files.
      probe_out = os.path.join(repo_dir, "should_not_exist.txt")
      dec_rel_out, _ = evaluate_large_diff_safety(
          f"git diff --relative --output={probe_out}",
          workspace_paths=[repo_dir],
          max_lines=400,
      )
      self.assertFalse(
          os.path.exists(probe_out),
          "Read-only large-diff guard must never execute --output file writes",
      )
      self.assertEqual(dec_rel_out, "deny")

      probe_out2 = os.path.join(repo_dir, "should_not_exist_2.txt")
      evaluate_large_diff_safety(
          f"git diff --diff-filter --output={probe_out2}",
          workspace_paths=[repo_dir],
          max_lines=400,
      )
      self.assertFalse(
          os.path.exists(probe_out2),
          "Read-only large-diff guard must reject option-like --diff-filter values",
      )

      # numstat invocation always passes --no-ext-diff and --no-textconv.
      seen_numstat_calls = []

      def _spy_runner(cwd, args):
        if "diff" in args and "--numstat" in args:
          seen_numstat_calls.append(list(args))
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )

      classify_large_diff(
          "git diff", repo_root=repo_dir, max_lines=400, git_runner=_spy_runner
      )
      self.assertTrue(seen_numstat_calls)
      self.assertIn("--no-ext-diff", seen_numstat_calls[0])
      self.assertIn("--no-textconv", seen_numstat_calls[0])

  def test_input_redirect_substitution_and_dot_range_forms_and_nbos(self) -> None:
    """Round 1 BLOCKER-3 & NBO-1/2/5: $(< file), .. ranges, reflex scar ID, invalid max_lines, and payload cwd."""
    from lib.guards.large_diff_guard import (
        classify_large_diff,
        evaluate_large_diff_safety,
    )
    from lib.guards.pre_tool_guard import evaluate_tool_call

    with tempfile.TemporaryDirectory() as repo_dir:
      _init_repo(repo_dir)
      base_sha = _git(repo_dir, "rev-parse", "HEAD").stdout.strip()
      _git(repo_dir, "update-ref", "refs/remotes/origin/main", base_sha)
      _git(repo_dir, "checkout", "-b", "feat/909-r2")

      _write_lines(repo_dir, "base.py", 500, prefix="range")
      _git(repo_dir, "add", "-A")
      tree_sha = _git(repo_dir, "write-tree").stdout.strip()
      _git(repo_dir, "commit", "-m", "commit large change for symmetric range")
      state_dir = os.path.join(repo_dir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(state_dir, "approved_tree.txt"), "w", encoding="utf-8"
      ) as fh:
        fh.write(tree_sha + "\n")

      # BLOCKER-3: unquoted $(< file) and .. / ... range substitutions must block.
      for blocked_cmd in (
          "git diff $(git merge-base HEAD origin/main) $(< .workflow/state/approved_tree.txt)",
          'APPROVED_TREE=$(< .workflow/state/approved_tree.txt) && git diff $(git merge-base HEAD origin/main) "$APPROVED_TREE"',
          "git diff $(git merge-base HEAD origin/main)..$(cat .workflow/state/approved_tree.txt)",
          "git diff $(git merge-base HEAD origin/main)..$APPROVED_TREE",
          "git diff $(git merge-base HEAD origin/main)...HEAD",
          "git diff origin/main..$(< .workflow/state/approved_tree.txt)",
      ):
        with self.subTest(blocked_cmd=blocked_cmd):
          dec, reason = evaluate_large_diff_safety(
              blocked_cmd,
              workspace_paths=[repo_dir],
              state_dir=state_dir,
              max_lines=400,
          )
          self.assertEqual(dec, "deny", f"Expected deny for {blocked_cmd}")
          # NBO-1: Reflex cites SCAR-PROC-0105, not unrelated SCAR-PROC-0099 SKILL.md probe.
          self.assertIn("SCAR-ID: PROC-0105", reason)
          self.assertNotIn("SCAR-ID: PROC-0099", reason)

      # Single-file path-scoped range remains allowed.
      dec_scoped, _ = evaluate_large_diff_safety(
          "git diff $(git merge-base HEAD origin/main)..$(cat .workflow/state/approved_tree.txt) -- base.py",
          workspace_paths=[repo_dir],
          state_dir=state_dir,
          max_lines=400,
      )
      self.assertEqual(dec_scoped, "allow")

      # NBO-2: classify_large_diff falls back to 400 on negative or bool max_lines.
      for bad_max in (-5, True, "bad"):
        with self.subTest(bad_max=bad_max):
          verdict = classify_large_diff(
              "git diff origin/main",
              repo_root=repo_dir,
              max_lines=bad_max,  # type: ignore[arg-type]
          )
          self.assertEqual(verdict.decision, "deny")
          self.assertEqual(verdict.max_lines, 400)

      # NBO-5: evaluate_tool_call falls back to top-level payload["cwd"] when workspacePaths is empty.
      payload_cwd = {
          "cwd": repo_dir,
          "workspacePaths": [],
          "toolCall": {
              "name": "run_command",
              "args": {"CommandLine": "git diff origin/main"},
          },
      }
      res_cwd = evaluate_tool_call(payload_cwd)
      self.assertEqual(res_cwd["decision"], "deny")


if __name__ == "__main__":
  unittest.main()

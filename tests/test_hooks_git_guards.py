"""PreToolUse Git bypass denial, force-ask gate, and safe command matrix tests (SCAR-GIT-0025, GH-711)."""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from tests.hooks_test_helpers import (
    PRE_TOOL,
    _isolated_hook_dirs,
    run_hook,
)


class TestPreToolGuardGitBypassAndAllowedCommands(unittest.TestCase):
  """Verifies PreToolUse shell-wrapper bypass denials, force-ask gates, and safe Git commands."""

  def test_denies_shell_wrapper_and_redirection_git_bypasses(self):
    """Denies redirection, compound shell, eval, env -S, and multiline Git bypass commands."""
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      for denied_git_cmd in (
          # BLOCKER-2 redirection bypass regressions
          "git 2>&1 reset --hard",
          "psql 2>&1 -h prod.db.internal myapp",
          ">/dev/null git reset --hard",
          "> /dev/null git clean -fd",
          "git 2>/dev/null reset --hard",
          # BLOCKER-3 compound shell keywords, sh -c flag order, eval, env -S
          'for f in README.md; do git checkout -- "$f"; done',
          "if ! make test; then git reset --hard; fi",
          "if false; then :; else git clean -fd; fi",
          "! git reset --hard",
          'sh -c -- "git reset --hard"',
          'bash -c -e "git reset --hard"',
          'bash -co pipefail "git reset --hard"',
          'bash -O extglob -c "git reset --hard"',
          'eval "git reset --hard"',
          "eval git reset --hard",
          'env -S "git reset --hard"',
          'env -S"git reset --hard"',
          'env --split-string="git reset --hard"',
          'env --split-string "git reset --hard"',
          # BLOCKER-4 multiline comments with apostrophes, ANSI-C quotes, unspaced fallback
          "# Don't fail if dirty\ngit reset --hard",
          "# it's step 1\ngit reset --hard\n# it's step 2",
          "echo $'a\\'b';git reset --hard",
          'echo "unterminated;git reset --hard',
          'bash -c "psql -h prod.db.internal myapp"',
          'git commit -m "unterminated && git reset --hard',
      ):
        res_git_deny = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": denied_git_cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        assert res_git_deny["decision"] == "deny", (
            f"Expected deny for '{denied_git_cmd}', got {res_git_deny}"
        )

  def test_force_ask_and_safe_git_commands(self):
    """Verifies force-ask approval gates and allowed read-only or workflow Git commands."""
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      for ask_git_cmd in (
          "git rebase main",
          "git rebase origin/main",
          "git -C /tmp rebase main",
          "git branch -D feat/old",
          "git branch -df feat/old",
          "git branch -d -f feat/old",
          "git branch --delete --force feat/old",
          "git branch -f main HEAD~2",
          "git branch -M old main",
          "git branch -C old main",
          'git -C . commit -m "bypass"',
          'git --exec-path /path commit -m "test"',
          'git --attr-source HEAD commit -m "test"',
          'git -- commit -m "feat: test"',
          "echo ok && git rebase main",
          'git commit -m "block git reset --hard and git clean -fd"',
      ):
        res_git_ask = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": ask_git_cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        assert res_git_ask["decision"] == "force_ask", (
            f"Expected force_ask for '{ask_git_cmd}', got {res_git_ask}"
        )

      for safe_git_cmd in (
          "git status --short",
          "git diff --staged",
          "git add -A",
          "git write-tree",
          "git checkout main",
          "git checkout main 2>/dev/null",
          "git checkout main 2>&1",
          "git checkout main > ./checkout.log",
          "git checkout main &>/dev/null",
          "git checkout main 2>/dev/null || git checkout -b main",
          "git restore -W --no-worktree -S README.md",
          "git checkout feat/2-git-command-protections",
          "git checkout -b feat/2-git-command-protections",
          "git checkout -b feat/2-git-command-protections origin/main",
          "git switch main",
          "git switch -c feat/2-git-command-protections",
          "git reset HEAD README.md",
          "git reset --soft HEAD~1",
          "git restore --staged README.md",
          "git restore -S .",
          "git clean -n",
          "git clean -nd",
          "git clean -n -fd",
          "git clean -n -efoo",
          "git stash list",
          "git stash show",
          "git stash show -p",
          "git branch -d feat/1-done",
          "git branch -d feat/1-Destroy",
          "git merge --ff-only feat/1-done",
          "git merge-tree $(git merge-base HEAD origin/main) HEAD origin/main",
          'echo "do not run git reset --hard or git push --force"',
          "echo 'never run $(git reset --hard) or git commit'",
      ):
        res_git_safe = run_hook(
            PRE_TOOL,
            {
                "workspacePaths": [ws_dir],
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": safe_git_cmd},
                },
            },
            cwd=hook_cwd,
            env=env,
        )
        assert res_git_safe["decision"] == "allow", (
            f"Expected allow for '{safe_git_cmd}', got {res_git_safe}"
        )


if __name__ == "__main__":
  unittest.main()

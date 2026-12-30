"""PreToolUse core destructive Git command denial matrix tests (SCAR-GIT-0025, GH-711)."""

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


class TestPreToolGuardDestructiveGitCommands(unittest.TestCase):
  """Verifies PreToolUse denies core destructive Git commands and flag-level bypasses (SCAR-GIT-0025)."""

  def test_denies_core_destructive_git_commands(self):
    """Denies work-discarding, history-rewriting, and force-push Git commands via PreToolUse CLI."""
    with _isolated_hook_dirs() as (ws_dir, hook_cwd, _fake_home, env):
      for denied_git_cmd in (
          "git reset --hard",
          "git reset --hard HEAD~1",
          "git reset --merge",
          "git reset --keep",
          "git clean -f",
          "git clean -fd",
          "git clean -xfd",
          "git clean --force",
          "git checkout -- README.md",
          "git checkout HEAD -- scripts/pre_tool_guard.py",
          "git checkout .",
          "git checkout ./scripts",
          "git checkout HEAD README.md",
          "git checkout -f main",
          "git checkout --force main",
          "git switch -f main",
          "git switch --force main",
          "git switch --discard-changes main",
          "git restore README.md",
          "git restore .",
          "git restore -W README.md",
          "git restore --staged --worktree README.md",
          "git restore -SW README.md",
          "git stash drop",
          "git stash drop stash@{0}",
          "git stash clear",
          "git stash",
          "git stash -u",
          "git stash push -m wip",
          "git stash save wip",
          "git stash pop",
          "git stash apply",
          "git rebase --autostash main",
          "git pull --autostash",
          "git merge --autostash feat/1-done",
          "git filter-branch --tree-filter 'rm -f passwords.txt' HEAD",
          "git filter-repo --path README.md",
          "git reflog delete HEAD@{1}",
          "git reflog expire --expire=now --all",
          "git update-ref -d refs/heads/feat/old",
          "git push --force origin feat/2-test",
          "git push -f origin feat/2-test",
          "git push -uf origin feat/2-test",
          "git push --force-with-lease origin feat/2-test",
          "git push --force-with-lease=feat/2-test:abcdef origin feat/2-test",
          "git push --force-if-includes origin feat/2-test",
          "git push origin +HEAD:feat/2-test",
          "git push origin +feat/2-test",
          "git --no-pager push --force origin main",
          "git push --force-with-lease origin main",
          "git push origin +HEAD:main",
          "git push --force-if-includes origin main",
          "git push origin +main",
          "git --exec-path /path reset --hard",
          "git --exec-path /path push --force origin main",
          "git --attr-source HEAD reset --hard",
          "git -C /tmp reset --hard",
          "git -C/tmp reset --hard",
          "GIT_PAGER=cat git clean -fd",
          "env GIT_TERMINAL_PROMPT=0 git reset --hard",
          "git status && git reset --hard",
          "git rebase main && git reset --hard",
          'echo "$(git reset --hard)"',
          'bash -c "git clean -fd"',
          'bash -euo pipefail -c "git reset --hard"',
          "(cd /tmp && git reset --hard)",
          "timeout 30 git reset --hard",
          "nice -n 10 git clean -fd",
          "git checkout '*.py'",
          "git update-ref --stdin",
          "git clean -i",
          "git clean --interactive",
          "git checkout -p",
          "git checkout --patch",
          "git checkout --discard-changes main",
          "git push --mirror origin",
          # BLOCKER-1 regressions
          "git -- reset --hard",
          "git -- clean -fd",
          "git -- push --force origin main",
          "git clean -n --no-dry-run -fd",
          "git restore --staged --no-staged README.md",
          "git checkout --ours README.md",
          "git checkout --theirs README.md",
          "git checkout -2 README.md",
          "git checkout -3 README.md",
          "git checkout --pathspec-from-file=paths.txt",
          "git checkout --pathspec-from-file paths.txt",
          "git -c clean.requireForce=false clean -d",
          "git -cclean.requireForce=0 clean -d",
          "git -c remote.origin.push=+HEAD:main push origin",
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


if __name__ == "__main__":
  unittest.main()

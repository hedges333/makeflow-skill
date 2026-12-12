#!/usr/bin/env python3
"""Hermetic tests proving temporary Git repositories never invoke a signing program (GH-442).

`make test` and `make install` run the suites through the Makefile's `TEST_ENV`,
which now points `GIT_CONFIG_GLOBAL` at `tests/fixtures/gitconfig-no-signing`. That
stops a host whose `~/.gitconfig` enables `commit.gpgsign` from making the test
commits fail (or wait on a pinentry prompt).

The tests below do not depend on the ambient host config: they build a hostile
HOME themselves and show that a temporary commit fails under it, and succeeds once
the fixture is used, so the isolation is proven to do the work.
"""

import os
import subprocess
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAKEFILE = os.path.join(REPO_ROOT, "Makefile")
SIGNING_FIXTURE = os.path.join(REPO_ROOT, "tests", "fixtures", "gitconfig-no-signing")

HOSTILE_GITCONFIG = """[commit]
\tgpgsign = true
[gpg]
\tprogram = /bin/false
"""


def _hostile_home(base: str) -> str:
  """Creates a HOME whose global Git config signs every commit with a broken program."""
  home = os.path.join(base, "home")
  os.makedirs(home, exist_ok=True)
  with open(os.path.join(home, ".gitconfig"), "w", encoding="utf-8") as handle:
    handle.write(HOSTILE_GITCONFIG)
  return home


def _commit_in_new_repo(base: str, home: str, config_global: str | None) -> subprocess.CompletedProcess:
  """Creates a temp repo, stages one file, commits, and returns the git result."""
  repo = os.path.join(base, "repo")
  os.makedirs(repo, exist_ok=True)
  env = {
      key: value
      for key, value in os.environ.items()
      if key not in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM")
  }
  env.update({
      "HOME": home,
      "GIT_CONFIG_NOSYSTEM": "1",
      "GIT_CONFIG_SYSTEM": os.devnull,
      "GIT_AUTHOR_NAME": "Test",
      "GIT_AUTHOR_EMAIL": "test@example.invalid",
      "GIT_COMMITTER_NAME": "Test",
      "GIT_COMMITTER_EMAIL": "test@example.invalid",
  })
  if config_global is not None:
    env["GIT_CONFIG_GLOBAL"] = config_global
  subprocess.run(["git", "init", "-q", "."], cwd=repo, env=env, check=True)
  with open(os.path.join(repo, "file.txt"), "w", encoding="utf-8") as handle:
    handle.write("x\n")
  subprocess.run(["git", "add", "file.txt"], cwd=repo, env=env, check=True)
  return subprocess.run(
      ["git", "commit", "-q", "-m", "test commit"],
      cwd=repo,
      env=env,
      capture_output=True,
      text=True,
      check=False,
  )


class GitSigningIsolationTest(unittest.TestCase):
  """Proves the test-suite Git config cannot reach a host signing program."""

  def test_fixture_disables_commit_and_tag_signing(self) -> None:
    self.assertTrue(os.path.isfile(SIGNING_FIXTURE), f"missing fixture: {SIGNING_FIXTURE}")
    for key in ("commit.gpgsign", "tag.gpgsign"):
      result = subprocess.run(
          ["git", "config", "-f", SIGNING_FIXTURE, "--get", key],
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(result.returncode, 0, result.stderr)
      self.assertEqual(result.stdout.strip(), "false", f"{key} must be false")

  def test_makefile_test_env_isolates_the_global_git_config(self) -> None:
    with open(MAKEFILE, encoding="utf-8") as handle:
      lines = handle.read().splitlines()
    test_env = [line for line in lines if line.startswith("TEST_ENV")]
    self.assertTrue(test_env, "Makefile has no TEST_ENV line")
    joined = " ".join(test_env)
    self.assertIn("GIT_CONFIG_GLOBAL=", joined, "TEST_ENV must set GIT_CONFIG_GLOBAL")
    self.assertIn("GIT_CONFIG_NOSYSTEM=1", joined, "TEST_ENV must ignore the system Git config")
    # The value may be spelled inline or through a variable; either way the fixture
    # that disables signing has to be the file the suites actually point at.
    self.assertIn("gitconfig-no-signing", " ".join(lines), "the signing fixture is not referenced")

  def test_make_test_runs_discovery_through_test_env(self) -> None:
    with open(MAKEFILE, encoding="utf-8") as handle:
      makefile = handle.read()
    discovery = [line for line in makefile.splitlines() if "unittest discover" in line]
    self.assertTrue(discovery, "Makefile has no unittest discovery line")
    self.assertTrue(
        any("$(TEST_ENV)" in line for line in discovery),
        "the discovery line must run under $(TEST_ENV) so the isolation applies",
    )

  def test_a_temporary_commit_succeeds_under_the_isolation(self) -> None:
    with tempfile.TemporaryDirectory() as base:
      home = _hostile_home(base)
      result = _commit_in_new_repo(base, home, SIGNING_FIXTURE)
      self.assertEqual(result.returncode, 0, result.stderr)

  def test_the_same_commit_fails_without_the_isolation(self) -> None:
    """The hostile host config is real, so the test above exercises the fix."""
    with tempfile.TemporaryDirectory() as base:
      home = _hostile_home(base)
      result = _commit_in_new_repo(base, home, None)
      self.assertNotEqual(result.returncode, 0, "a hostile host config should fail without isolation")
      self.assertIn("gpg failed to sign the data", result.stderr.lower())


if __name__ == "__main__":
  unittest.main()

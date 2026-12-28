#!/usr/bin/env python3
"""Hermetic unit tests for decoupled issue tracker and Git forge providers (GH-314).

Verifies forge and tracker configuration cascades, base provider contracts,
registries, mixed-mode composition, declarative Target 75 merge CLI gating,
MCP state/polling fields, and end-to-end extensibility with custom providers.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.config import (
    DEFAULT_WORKFLOW_CONFIG,
    PathContext,
    WorkflowConfigLoader,
    load_default_config,
)


class TestForgeAndTrackerConfig(unittest.TestCase):
  """Verifies backward-compatible forge and tracker config defaults and overrides (GH-314)."""

  def test_default_config_declares_auto_forge_and_tracker_blocks(self) -> None:
    """Both default_config.json, config.json.example, and DEFAULT_WORKFLOW_CONFIG default to auto providers."""
    file_defaults = load_default_config(plugin_root=REPO_ROOT)
    with open(
        os.path.join(REPO_ROOT, ".workflow", "config.json.example"),
        "r",
        encoding="utf-8",
    ) as fh:
      example_defaults = json.load(fh)
    for cfg in (DEFAULT_WORKFLOW_CONFIG, file_defaults, example_defaults):
      forge_values = {
          k: v for k, v in cfg["forge"].items() if not k.startswith("$comment")
      }
      tracker_values = {
          k: (
              {
                  ok: ov
                  for ok, ov in v.items()
                  if not ok.startswith("$comment")
              }
              if k == "options" and isinstance(v, dict)
              else v
          )
          for k, v in cfg["tracker"].items()
          if not k.startswith("$comment")
      }
      self.assertEqual(
          forge_values,
          {"provider": "auto", "host": "", "edition": "ce", "tokenEnvVar": ""},
      )
      self.assertEqual(
          tracker_values,
          {
              "provider": "auto",
              "baseUrl": "",
              "project": "",
              "tokenEnvVar": "",
              "enableRemoteClaims": False,
              "options": {},
          },
      )

  def test_workspace_config_and_env_overrides_normalize_forge_and_tracker(
      self,
  ) -> None:
    """Normalizes workspace forge/tracker blocks and applies env variable overrides."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "repo")
      fake_home = os.path.join(tmpdir, "home")
      os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)
      os.makedirs(fake_home, exist_ok=True)

      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {
                    "provider": "  GitHub  ",
                    "host": "  github.example.com  ",
                    "tokenEnvVar": "  GH_ENTERPRISE_TOKEN ",
                },
                "tracker": {
                    "provider": " Local ",
                    "baseUrl": " https://tracker.example.com/ ",
                    "project": " CORE ",
                    "tokenEnvVar": " TRACKER_TOKEN ",
                    "enableRemoteClaims": True,
                },
            },
            fh,
        )

      ctx = PathContext(
          workspace_dir=ws_dir,
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      resolved = WorkflowConfigLoader(context=ctx, env={}).resolve_workflow_config()
      self.assertEqual(
          resolved["forge"],
          {
              "provider": "github",
              "host": "github.example.com",
              "edition": "ce",
              "tokenEnvVar": "GH_ENTERPRISE_TOKEN",
          },
      )
      self.assertEqual(
          resolved["tracker"],
          {
              "provider": "local",
              "baseUrl": "https://tracker.example.com/",
              "project": "CORE",
              "tokenEnvVar": "TRACKER_TOKEN",
              "enableRemoteClaims": True,
              "options": {},
          },
      )

      env_override = {
          "MAKEFILE_WORKFLOW_FORGE_PROVIDER": "PURE_GIT",
          "MAKEFILE_WORKFLOW_FORGE_HOST": "git.internal",
          "MAKEFILE_WORKFLOW_FORGE_TOKEN_ENV_VAR": "FORGE_PAT",
          "MAKEFILE_WORKFLOW_TRACKER_PROVIDER": "custom_tracker",
          "MAKEFILE_WORKFLOW_TRACKER_BASE_URL": "https://issues.internal",
          "MAKEFILE_WORKFLOW_TRACKER_PROJECT": "ENG",
          "MAKEFILE_WORKFLOW_TRACKER_TOKEN_ENV_VAR": "ISSUE_PAT",
          "MAKEFILE_WORKFLOW_TRACKER_ENABLE_REMOTE_CLAIMS": "false",
      }
      env_cfg = WorkflowConfigLoader(
          context=ctx, env=env_override
      ).resolve_workflow_config()
      self.assertEqual(
          env_cfg["forge"],
          {
              "provider": "pure_git",
              "host": "git.internal",
              "edition": "ce",
              "tokenEnvVar": "FORGE_PAT",
          },
      )
      self.assertEqual(
          env_cfg["tracker"],
          {
              "provider": "custom_tracker",
              "baseUrl": "https://issues.internal",
              "project": "ENG",
              "tokenEnvVar": "ISSUE_PAT",
              "enableRemoteClaims": False,
              "options": {},
          },
      )
      self.assertIn("MAKEFILE_WORKFLOW_FORGE_PROVIDER=pure_git", env_cfg["envOverrides"])
      self.assertIn(
          "MAKEFILE_WORKFLOW_TRACKER_PROVIDER=custom_tracker",
          env_cfg["envOverrides"],
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_TRACKER_ENABLE_REMOTE_CLAIMS=False",
          env_cfg["envOverrides"],
      )

  def test_malformed_forge_and_tracker_values_fall_back_to_safe_defaults(
      self,
  ) -> None:
    """Non-string or blank forge/tracker fields normalize cleanly to defaults."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "repo")
      fake_home = os.path.join(tmpdir, "home")
      os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)
      os.makedirs(fake_home, exist_ok=True)

      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {"provider": "   ", "host": 123, "tokenEnvVar": None},
                "tracker": "not-a-dict",
            },
            fh,
        )

      ctx = PathContext(
          workspace_dir=ws_dir,
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      resolved = WorkflowConfigLoader(context=ctx, env={}).resolve_workflow_config()
      self.assertEqual(
          resolved["forge"],
          {"provider": "auto", "host": "", "edition": "ce", "tokenEnvVar": ""},
      )
      self.assertEqual(
          resolved["tracker"],
          {
              "provider": "auto",
              "baseUrl": "",
              "project": "",
              "tokenEnvVar": "",
              "enableRemoteClaims": False,
              "options": {},
          },
      )

  def test_malformed_truthy_enable_remote_claims_and_config_facade_reexport(
      self,
  ) -> None:
    """Truthy non-boolean enableRemoteClaims values fall back to False and lib.config re-exports TRACKER_BOOL_ENV_MAPPINGS (GH-444)."""
    import lib.config as config_pkg

    self.assertIn("TRACKER_BOOL_ENV_MAPPINGS", config_pkg.__all__)
    self.assertEqual(
        config_pkg.TRACKER_BOOL_ENV_MAPPINGS,
        {"MAKEFILE_WORKFLOW_TRACKER_ENABLE_REMOTE_CLAIMS": "enableRemoteClaims"},
    )

    for bad_value in ("true", "1", 1, ["yes"]):
      with tempfile.TemporaryDirectory() as tmpdir:
        ws_dir = os.path.join(tmpdir, "repo")
        fake_home = os.path.join(tmpdir, "home")
        os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)
        os.makedirs(fake_home, exist_ok=True)
        with open(
            os.path.join(ws_dir, ".workflow", "config.json"),
            "w",
            encoding="utf-8",
        ) as fh:
          json.dump(
              {"tracker": {"provider": "local", "enableRemoteClaims": bad_value}},
              fh,
          )
        ctx = PathContext(
            workspace_dir=ws_dir,
            home_dir=fake_home,
            plugin_root=REPO_ROOT,
        )
        resolved = WorkflowConfigLoader(
            context=ctx, env={}
        ).resolve_workflow_config()
        self.assertIs(resolved["tracker"]["enableRemoteClaims"], False)


class TestIssueTrackerLayer(unittest.TestCase):
  """Verifies lib/trackers/ base contracts, reference providers, and registry (GH-314)."""

  def test_tracker_registry_resolves_auto_and_explicit_providers(self) -> None:
    """Resolves github/local from forge provider in auto mode and honors explicit config."""
    from lib.trackers import (
        GitHubTrackerProvider,
        LocalTicketTrackerProvider,
        resolve_tracker_provider,
    )

    gh_auto = resolve_tracker_provider(
        repo_root=".",
        config={"tracker": {"provider": "auto"}},
        forge_provider="github",
    )
    self.assertIsInstance(gh_auto, GitHubTrackerProvider)
    self.assertEqual(gh_auto.provider_name, "github")

    local_auto = resolve_tracker_provider(
        repo_root=".",
        config={"tracker": {"provider": "auto"}},
        forge_provider="pure_git",
    )
    self.assertIsInstance(local_auto, LocalTicketTrackerProvider)
    self.assertEqual(local_auto.provider_name, "local")

    mixed_local = resolve_tracker_provider(
        repo_root=".",
        config={"tracker": {"provider": "local"}},
        forge_provider="github",
    )
    self.assertIsInstance(mixed_local, LocalTicketTrackerProvider)

    with self.assertRaises(ValueError):
      resolve_tracker_provider(
          repo_root=".",
          config={"tracker": {"provider": "unknown_tracker"}},
      )

  def test_local_tracker_provider_crud_search_dependencies_and_close(self) -> None:
    """LocalTicketTrackerProvider adapts LocalTicketStore into frozen passive records."""
    from lib.trackers import LocalTicketTrackerProvider, TicketDetail, TicketSummary

    with tempfile.TemporaryDirectory() as tmpdir:
      lock_dir = os.path.join(tmpdir, "locks")
      provider = LocalTicketTrackerProvider(repo_root=tmpdir, lock_dir=lock_dir)

      upstream = provider.create_ticket(
          title="Build base layer",
          body="Foundation work.",
          priority="P1",
          labels=["arch"],
      )
      self.assertIsInstance(upstream, TicketDetail)
      self.assertEqual(upstream.ticket_id, "LOCAL-1")
      self.assertEqual(upstream.source, "local")

      child = provider.create_ticket(
          title="Wire mixed mode",
          body="Depends on base.",
          priority="P2",
          blocked_by=[upstream.ticket_id],
      )
      self.assertEqual(child.ticket_id, "LOCAL-2")

      fetched = provider.fetch_ticket("local-2")
      self.assertIsNotNone(fetched)
      self.assertEqual(fetched.ticket_id, "LOCAL-2")
      self.assertEqual(fetched.title, "Wire mixed mode")

      backlog = provider.list_backlog(status="OPEN")
      self.assertEqual([t.ticket_id for t in backlog], ["LOCAL-1", "LOCAL-2"])
      self.assertTrue(all(isinstance(t, TicketSummary) for t in backlog))

      found = provider.search_open(query="mixed")
      self.assertEqual([t.ticket_id for t in found], ["LOCAL-2"])

      dep = provider.check_dependencies("LOCAL-2")
      self.assertTrue(dep["blocked"])
      self.assertEqual(dep["blocking_count"], 1)

      closed = provider.close_ticket("LOCAL-1", comment="Done in T90.")
      self.assertTrue(closed["closed"])
      self.assertEqual(closed["ticket_id"], "LOCAL-1")

      dep_after = provider.check_dependencies("LOCAL-2")
      self.assertFalse(dep_after["blocked"])
      self.assertEqual(dep_after["blocking_count"], 0)

  def test_github_tracker_provider_fetch_conflict_dependencies_claim_and_close(
      self,
  ) -> None:
    """GitHubTrackerProvider encapsulates gh issue and GraphQL calls hermetically."""
    from lib.trackers import GitHubTrackerProvider, TicketDetail

    provider = GitHubTrackerProvider(repo_root="/fake/repo")

    issue_json = json.dumps({
        "number": 314,
        "title": "Decouple providers",
        "body": "Base architecture",
        "url": "https://github.com/org/repo/issues/314",
        "state": "OPEN",
        "labels": [{"name": "enhancement"}],
        "assignees": [],
        "comments": [{"author": {"login": "alice"}, "body": "Looks good"}],
    })
    with mock.patch(
        "subprocess.run",
        return_value=mock.MagicMock(returncode=0, stdout=issue_json, stderr=""),
    ):
      detail = provider.fetch_ticket("GH-314")
      self.assertIsInstance(detail, TicketDetail)
      self.assertEqual(detail.ticket_id, "GH-314")
      self.assertEqual(detail.title, "Decouple providers")
      self.assertEqual(detail.labels, ("enhancement",))
      self.assertEqual(len(detail.comments), 1)
      self.assertEqual(detail.source, "github")

    conflict_json = json.dumps({
        "number": 314,
        "title": "Decouple providers",
        "url": "https://github.com/org/repo/issues/314",
        "assignees": [{"login": "bob"}],
        "labels": [{"name": "in-progress"}],
    })
    with mock.patch(
        "subprocess.run",
        return_value=mock.MagicMock(returncode=0, stdout=conflict_json, stderr=""),
    ):
      rem = provider.check_remote_conflict("GH-314")
      self.assertTrue(rem["conflict"])
      self.assertEqual(rem["reason"], "REMOTE_ASSIGNED_OR_IN_PROGRESS")
      self.assertEqual(rem["assignees"], ["bob"])

    graphql_json = json.dumps({
        "data": {
            "repository": {
                "issue": {
                    "blockedBy": {
                        "totalCount": 1,
                        "nodes": [
                            {"number": 190, "title": "Umbrella", "state": "OPEN"}
                        ],
                    }
                }
            }
        }
    })
    with mock.patch(
        "subprocess.run",
        return_value=mock.MagicMock(returncode=0, stdout=graphql_json, stderr=""),
    ):
      dep = provider.check_dependencies("GH-314")
      self.assertTrue(dep["blocked"])
      self.assertEqual(dep["blocking_count"], 1)

    with mock.patch(
        "subprocess.run",
        return_value=mock.MagicMock(returncode=0, stdout="", stderr=""),
    ):
      claim = provider.claim_ticket("GH-314")
      self.assertTrue(claim["claimed"])
      self.assertEqual(claim["issue_num"], "314")
      closed = provider.close_ticket("GH-314", comment="Target 90 complete")
      self.assertTrue(closed["closed"])

  def test_ticket_id_scheme_canonicalizes_parses_branches_and_formats_trailers(
      self,
  ) -> None:
    """TicketIdScheme handles GH-, LOCAL-, and custom registered schemes disjointly."""
    from lib.trackers import (
        GITHUB_ID_SCHEME,
        LOCAL_ID_SCHEME,
        TicketIdScheme,
        TrackerRegistry,
    )

    self.assertEqual(GITHUB_ID_SCHEME.canonicalize("#314"), "GH-314")
    self.assertEqual(GITHUB_ID_SCHEME.canonicalize("314"), "GH-314")
    self.assertEqual(GITHUB_ID_SCHEME.parse_branch_ticket_id("feat/314-providers"), "GH-314")
    self.assertEqual(GITHUB_ID_SCHEME.parse_branch_slug("feat/314-providers"), "providers")
    self.assertEqual(GITHUB_ID_SCHEME.format_trailer("GH-314", auto_close=True), "Issue: #314")

    self.assertEqual(LOCAL_ID_SCHEME.canonicalize("local-7"), "LOCAL-7")
    self.assertIsNone(LOCAL_ID_SCHEME.canonicalize("7"))
    self.assertEqual(LOCAL_ID_SCHEME.parse_branch_ticket_id("fix/local-7-bug"), "LOCAL-7")
    self.assertEqual(LOCAL_ID_SCHEME.parse_branch_slug("fix/local-7-bug"), "bug")
    self.assertEqual(LOCAL_ID_SCHEME.format_trailer("LOCAL-7", auto_close=False), "Ticket: LOCAL-7")

    custom_scheme = TicketIdScheme(
        provider_name="acme",
        prefix="PROJ-",
        branch_prefix="proj-",
        trailer_key="Ticket",
    )
    self.assertEqual(custom_scheme.canonicalize("proj-42"), "PROJ-42")
    self.assertEqual(custom_scheme.parse_branch_ticket_id("feat/proj-42-sync"), "PROJ-42")
    self.assertEqual(custom_scheme.parse_branch_slug("feat/proj-42-sync"), "sync")
    self.assertEqual(custom_scheme.format_trailer("PROJ-42", auto_close=False), "Ticket: PROJ-42")

    reg = TrackerRegistry()
    self.assertEqual(reg.canonicalize_ticket_id("local-9"), "LOCAL-9")
    self.assertEqual(reg.canonicalize_ticket_id("9"), "GH-9")


class TestGitForgeLayerAndCiPollingFacade(unittest.TestCase):
  """Verifies lib/forges/ contracts, registry, and lib/ci_polling.py delegation (GH-314)."""

  def test_forge_registry_auto_detection_and_explicit_resolution(self) -> None:
    """Auto mode selects GitHubForgeProvider when detected, else PureGitForgeProvider."""
    from lib.forges import (
        GitHubForgeProvider,
        PureGitForgeProvider,
        resolve_forge_provider,
    )

    with mock.patch.object(GitHubForgeProvider, "detect", return_value=True):
      forge = resolve_forge_provider(
          repo_root="/fake/repo", config={"forge": {"provider": "auto"}}
      )
      self.assertIsInstance(forge, GitHubForgeProvider)
      self.assertTrue(forge.capabilities.supports_change_requests)
      self.assertTrue(forge.capabilities.auto_closes_same_provider_issues)

    with mock.patch.object(GitHubForgeProvider, "detect", return_value=False):
      fallback = resolve_forge_provider(
          repo_root="/fake/repo", config={"forge": {"provider": "auto"}}
      )
      self.assertIsInstance(fallback, PureGitForgeProvider)
      self.assertFalse(fallback.capabilities.supports_change_requests)
      self.assertFalse(fallback.capabilities.auto_closes_same_provider_issues)

    explicit = resolve_forge_provider(
        repo_root="/fake/repo", config={"forge": {"provider": "pure_git"}}
    )
    self.assertIsInstance(explicit, PureGitForgeProvider)

    with self.assertRaises(ValueError):
      resolve_forge_provider(
          repo_root="/fake/repo", config={"forge": {"provider": "unknown_forge"}}
      )

  def test_pure_git_forge_provider_makes_zero_external_api_calls(self) -> None:
    """PureGitForgeProvider returns READY/SKIPPED poll status and checks remotes via raw git."""
    from lib.forges import PureGitForgeProvider

    forge = PureGitForgeProvider(repo_root="/fake/repo")
    res = forge.poll_change_request(pr_number=0, ws="/fake/repo")
    self.assertEqual(res["mode"], "pure_git")
    self.assertEqual(res["ciStatus"], "SKIPPED")
    self.assertTrue(res["readyToLand"])

    cr = forge.create_change_request(title="Local change", body="Summary")
    self.assertFalse(cr["created"])
    self.assertEqual(cr["mode"], "pure_git")

    with mock.patch(
        "subprocess.run",
        return_value=mock.MagicMock(
            returncode=0, stdout="abc123\trefs/heads/feat/local-5-work\n", stderr=""
        ),
    ):
      conflict = forge.check_remote_branch_conflict("LOCAL-5", repo_root="/fake/repo")
      self.assertTrue(conflict["conflict"])
      self.assertEqual(conflict["reason"], "REMOTE_BRANCH_EXISTS")

  def test_ci_polling_facade_delegates_and_surfaces_forge_and_tracker_modes(
      self,
  ) -> None:
    """poll_ci_status delegates through resolve_forge_provider and reports decoupled modes."""
    from lib.ci_polling import poll_ci_status

    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "repo")
      fake_home = os.path.join(tmpdir, "home")
      os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)
      os.makedirs(fake_home, exist_ok=True)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {"provider": "pure_git"},
                "tracker": {"provider": "local"},
            },
            fh,
        )

      ctx = PathContext(
          workspace_dir=ws_dir, home_dir=fake_home, plugin_root=REPO_ROOT
      )
      res = poll_ci_status(pr_number=42, ws=ws_dir, context=ctx)
      self.assertEqual(res["mode"], "pure_git")
      self.assertEqual(res["forgeMode"], "pure_git")
      self.assertEqual(res["trackerMode"], "local")
      self.assertTrue(res["readyToLand"])


def _make_fake_tracker_class():
  """Constructs a custom registered IssueTrackerProvider subclass for tests."""
  from lib.trackers import IssueTrackerProvider, TicketDetail, TicketIdScheme, TicketSummary

  scheme = TicketIdScheme(
      provider_name="acme",
      prefix="PROJ-",
      branch_prefix="proj-",
      trailer_key="Ticket",
      uses_hash_ref=False,
      accepts_bare_digits=False,
  )

  class FakeAcmeTrackerProvider(IssueTrackerProvider):
    """Fake external tracker using PROJ-<N> keys."""

    provider_name = "acme"
    id_scheme = scheme
    claimed_ids = []
    closed_ids = []

    def fetch_ticket(self, ticket_id: str):
      canon = self.id_scheme.canonicalize(ticket_id) or ticket_id
      return TicketDetail(
          ticket_id=canon,
          title="Sync external board",
          body="External body",
          labels=("backend",),
          url=f"https://acme.example.com/browse/{canon}",
          source="acme",
      )

    def list_backlog(self, status: str = "OPEN"):
      return [
          TicketSummary(
              ticket_id="PROJ-42",
              title="Sync external board",
              status=status,
              source="acme",
          )
      ]

    def check_remote_conflict(self, ticket_id: str):
      self.last_raw_issue = {
          "ticket_id": self.id_scheme.canonicalize(ticket_id) or ticket_id,
          "title": "Sync external board",
          "url": "https://acme.example.com/browse/PROJ-42",
          "labels": ["backend"],
          "source": "acme",
      }
      return {"conflict": False, "provider": "acme"}

    def check_dependencies(self, ticket_id: str):
      return {"blocked": False, "blocking_count": 0, "open_blockers": []}

    def claim_ticket(self, ticket_id: str):
      self.claimed_ids.append(ticket_id)
      return {"claimed": True, "ticket_id": ticket_id, "provider": "acme"}

    def search_open(self, query: str = ""):
      return self.list_backlog("OPEN")

    def create_ticket(self, title, body="", labels=None, priority="", blocked_by=None):
      return TicketDetail(
          ticket_id="PROJ-99",
          title=title,
          body=body,
          labels=tuple(labels or ()),
          source="acme",
      )

    def close_ticket(self, ticket_id: str, comment: str = ""):
      self.closed_ids.append((ticket_id, comment))
      return {"closed": True, "ticket_id": ticket_id}

  return FakeAcmeTrackerProvider


class TestDecoupledIntakeMutexTitleAndCommit(unittest.TestCase):
  """Verifies mixed-mode and custom tracker behavior across core gates (GH-314)."""

  def _init_git_repo(self, repo_dir: str, origin_url: str = "") -> None:
    os.makedirs(repo_dir, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo_dir, capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_dir,
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_dir,
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "config", "commit.gpgsign", "false"],
        cwd=repo_dir,
        capture_output=True,
        check=True,
    )
    with open(os.path.join(repo_dir, "README.md"), "w", encoding="utf-8") as fh:
      fh.write("demo\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "init"], cwd=repo_dir, capture_output=True, check=True
    )
    if origin_url:
      subprocess.run(
          ["git", "remote", "add", "origin", origin_url],
          cwd=repo_dir,
          capture_output=True,
          check=True,
      )
    exclude_path = os.path.join(repo_dir, ".git", "info", "exclude")
    os.makedirs(os.path.dirname(exclude_path), exist_ok=True)
    with open(exclude_path, "a", encoding="utf-8") as fh:
      fh.write("\n.workflow/state/\n.workflow/archive/\n")

  def test_mixed_github_forge_and_local_tracker_commit_trailer_rules(self) -> None:
    """GitHub forge paired with Local tracker disables closes #<N> and requires Ticket: LOCAL-<N>."""
    from lib.commit_msg import (
        format_commit_message,
        resolve_commit_provider_context,
        validate_commit_message,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      repo_dir = os.path.join(tmpdir, "repo")
      self._init_git_repo(repo_dir, origin_url="git@github.com:org/repo.git")
      os.makedirs(os.path.join(repo_dir, ".workflow", "state"), exist_ok=True)
      with open(
          os.path.join(repo_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {"provider": "github"},
                "tracker": {"provider": "local"},
            },
            fh,
        )
      subprocess.run(
          ["git", "checkout", "-b", "feat/local-5-mixed"],
          cwd=repo_dir,
          capture_output=True,
          check=True,
      )

      ctx = resolve_commit_provider_context(repo_dir)
      self.assertEqual(ctx.forge_mode, "github")
      self.assertEqual(ctx.tracker_mode, "local")
      self.assertFalse(ctx.auto_close_allowed)
      self.assertTrue(ctx.is_local)
      self.assertEqual(ctx.ticket_id, "LOCAL-5")

      bad_msg = "feat(core): add mixed mode (closes #5)\n\nIssue: #5\n"
      bad_res = validate_commit_message(
          bad_msg,
          is_local=ctx.is_local,
          ticket_id=ctx.ticket_id,
          id_scheme=ctx.id_scheme,
          auto_close=ctx.auto_close_allowed,
      )
      self.assertFalse(bad_res.valid)

      good_msg = format_commit_message(
          type_name="feat",
          scope="core",
          description="add mixed mode",
          ticket_id=ctx.ticket_id,
          is_local=ctx.is_local,
          id_scheme=ctx.id_scheme,
          auto_close=ctx.auto_close_allowed,
      )
      self.assertIn("Ticket: LOCAL-5", good_msg)
      self.assertNotIn("closes #", good_msg)
      good_res = validate_commit_message(
          good_msg,
          is_local=ctx.is_local,
          ticket_id=ctx.ticket_id,
          id_scheme=ctx.id_scheme,
          auto_close=ctx.auto_close_allowed,
      )
      self.assertTrue(good_res.valid, good_res.errors)

  def test_custom_registered_tracker_works_across_intake_state_title_and_commit(
      self,
  ) -> None:
    """Custom registered PROJ- tracker works end-to-end without editing core gates."""
    from lib.commit_msg import (
        format_commit_message,
        resolve_commit_provider_context,
        validate_commit_message,
    )
    from lib.gates.intake_gates import IntakeGateRequest, run_intake_gate
    from lib.terminal_title import detect_issue_tag, detect_ticket_id
    from lib.ticket_state import TicketStateStore, canonicalize_ticket_id
    from lib.trackers import register_tracker_provider, unregister_tracker_provider

    fake_cls = _make_fake_tracker_class()
    register_tracker_provider("acme", fake_cls)
    try:
      self.assertEqual(canonicalize_ticket_id("proj-42"), "PROJ-42")
      self.assertEqual(
          detect_ticket_id(branch="feat/proj-42-sync-board"), "PROJ-42"
      )
      self.assertEqual(
          detect_issue_tag(branch="feat/proj-42-sync-board"), "sync board"
      )

      with tempfile.TemporaryDirectory() as tmpdir:
        repo_dir = os.path.join(tmpdir, "repo")
        lock_dir = os.path.join(tmpdir, "locks")
        self._init_git_repo(repo_dir)
        os.makedirs(os.path.join(repo_dir, ".workflow"), exist_ok=True)
        with open(
            os.path.join(repo_dir, ".workflow", "config.json"),
            "w",
            encoding="utf-8",
        ) as fh:
          json.dump(
              {
                  "forge": {"provider": "pure_git"},
                  "tracker": {"provider": "acme"},
              },
              fh,
          )
        subprocess.run(
            ["git", "add", ".workflow/config.json"],
            cwd=repo_dir,
            capture_output=True,
            check=True,
        )
        subprocess.run(
            ["git", "commit", "-m", "configure acme tracker"],
            cwd=repo_dir,
            capture_output=True,
            check=True,
        )

        failure = run_intake_gate(
            IntakeGateRequest(
                repo_root=repo_dir, ticket="proj-42", lock_dir=lock_dir
            )
        )
        self.assertIsNone(failure)
        self.assertIn("PROJ-42", fake_cls.claimed_ids)

        meta = TicketStateStore.from_repo_root(repo_dir).load()
        self.assertIsNotNone(meta)
        self.assertEqual(meta.ticket_id, "PROJ-42")
        self.assertEqual(meta.title, "Sync external board")
        self.assertEqual(meta.source, "acme")

        ctx = resolve_commit_provider_context(repo_dir)
        self.assertEqual(ctx.forge_mode, "pure_git")
        self.assertEqual(ctx.tracker_mode, "acme")
        self.assertFalse(ctx.auto_close_allowed)
        self.assertEqual(ctx.ticket_id, "PROJ-42")

        formatted = format_commit_message(
            type_name="feat",
            scope="sync",
            description="integrate acme board",
            ticket_id="PROJ-42",
            is_local=ctx.is_local,
            id_scheme=ctx.id_scheme,
            auto_close=ctx.auto_close_allowed,
        )
        self.assertIn("Ticket: PROJ-42", formatted)
        val_ok = validate_commit_message(
            formatted,
            is_local=ctx.is_local,
            ticket_id="PROJ-42",
            id_scheme=ctx.id_scheme,
            auto_close=ctx.auto_close_allowed,
        )
        self.assertTrue(val_ok.valid, val_ok.errors)
        val_bad = validate_commit_message(
            "feat(sync): integrate acme board (closes #42)\n\nIssue: #42\n",
            is_local=ctx.is_local,
            ticket_id="PROJ-42",
            id_scheme=ctx.id_scheme,
            auto_close=ctx.auto_close_allowed,
        )
        self.assertFalse(val_bad.valid)
    finally:
      unregister_tracker_provider("acme")


class TestStateMachineGitSafetyAndMcpDecoupling(unittest.TestCase):
  """Verifies declarative merge gating, forge-aware state machine, and MCP fields (GH-314)."""

  def test_declarative_forge_merge_cli_commands_gate_at_target_75(self) -> None:
    """Registering a forge with merge_cli_commands gates its merge CLI in git_safety and pre_tool_guard."""
    from lib.forges import (
        ForgeCapabilities,
        GitForgeProvider,
        register_forge_provider,
        unregister_forge_provider,
    )
    from lib.guards.git_safety import classify_git_tokens, evaluate_git_safety
    from lib.guards.pre_tool_guard import evaluate_git_command

    class FakeGitLabForge(GitForgeProvider):
      """Fake GitLab forge declaring glab mr merge for Target 75 gating."""

      provider_name = "fake_gitlab"
      capabilities = ForgeCapabilities(
          supports_change_requests=True,
          supports_ci_polling=True,
          supports_peer_reviews=True,
          auto_closes_same_provider_issues=True,
          merge_cli_commands=(("glab", "mr", "merge"),),
      )

      @classmethod
      def detect(cls, repo_root: str) -> bool:
        return False

      def create_change_request(self, title, body="", base_branch="", head_branch="", draft=False):
        return {"created": True, "mode": "fake_gitlab"}

      def poll_change_request(self, pr_number, ws, **kwargs):
        return {"mode": "fake_gitlab", "ciStatus": "SUCCESS", "readyToLand": True}

      def merge_change_request(self, pr_number=0, branch="", strategy="squash", delete_branch=True):
        return {"merged": True, "mode": "fake_gitlab"}

    # Baseline gh pr merge still uses gh_pr_merge rule
    gh_verdict = classify_git_tokens(["gh", "pr", "merge", "314", "--squash"])
    self.assertEqual(gh_verdict.decision, "force_ask")
    self.assertEqual(gh_verdict.rule, "gh_pr_merge")

    register_forge_provider("fake_gitlab", FakeGitLabForge)
    try:
      gl_verdict = classify_git_tokens(["glab", "mr", "merge", "12", "--squash"])
      self.assertEqual(gl_verdict.decision, "force_ask")
      self.assertEqual(gl_verdict.rule, "forge_merge")

      with tempfile.TemporaryDirectory() as tmp_state_dir:
        safe, reason = evaluate_git_safety(
            "glab mr merge 12 --squash", state_dir=tmp_state_dir
        )
        self.assertTrue(safe)
        self.assertIn("Target 75 Landing Gate", reason)

        hook_res = evaluate_git_command(
            "glab mr merge 12 --squash",
            has_review=True,
            state_dir=tmp_state_dir,
        )
        self.assertEqual(hook_res["decision"], "force_ask")
        self.assertIn("Target 75 Landing Gate", hook_res["reason"])

      # Unrelated glab subcommands remain allowed
      view_verdict = classify_git_tokens(["glab", "mr", "view", "12"])
      self.assertEqual(view_verdict.decision, "allow")
    finally:
      unregister_forge_provider("fake_gitlab")

  def test_state_machine_blocks_t50_to_t70_when_hosted_forge_is_declared(
      self,
  ) -> None:
    """State machine generalizes receipt and config checks for any hosted forge mode."""
    from lib.gates.state_machine import _hosted_forge_receipt_source

    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      receipt_md = os.path.join(state_dir, "15_archaeology_receipt.md")

      with open(receipt_md, "w", encoding="utf-8") as fh:
        fh.write("- HOSTING_MODE: GITLAB\n")
      self.assertEqual(
          _hosted_forge_receipt_source(state_dir),
          ("15_archaeology_receipt.md", "GITLAB"),
      )

      with open(receipt_md, "w", encoding="utf-8") as fh:
        fh.write("- HOSTING_MODE: PURE_GIT\n")
      self.assertIsNone(_hosted_forge_receipt_source(state_dir))

  def test_mcp_workflow_get_state_surfaces_decoupled_forge_and_tracker_modes(
      self,
  ) -> None:
    """workflow_get_state preserves existing keys while surfacing forgeMode and trackerMode."""
    import mcp.server as mcp_server

    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "repo")
      os.makedirs(os.path.join(ws_dir, ".workflow", "state"), exist_ok=True)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {"provider": "github"},
                "tracker": {"provider": "local"},
            },
            fh,
        )

      resp = mcp_server.handle_tools_call(
          1, "workflow_get_state", {"workspaceDir": ws_dir}
      )
      payload = json.loads(resp["result"]["content"][0]["text"])
      self.assertEqual(payload["status"], "CLEAN")
      self.assertEqual(payload["forgeMode"], "github")
      self.assertEqual(payload["trackerMode"], "local")
      self.assertIn("approvals", payload)
      self.assertIn("reports", payload)


class TestEndToEndExtensibilityAndGovernanceParity(unittest.TestCase):
  """Verifies Slice 6 dual custom provider extensibility and governance parity."""

  def test_dual_custom_forge_and_tracker_work_simultaneously_without_core_edits(
      self,
  ) -> None:
    """Simultaneous custom forge and tracker work across intake, commit, CI, merge, and MCP."""
    from lib.ci_polling import poll_ci_status
    from lib.commit_msg import (
        resolve_commit_provider_context,
        validate_commit_message,
    )
    from lib.forges.base import (
        ForgeCapabilities,
        GitForgeProvider,
        MergeCliPattern,
    )
    from lib.forges.registry import (
        register_forge_provider,
        unregister_forge_provider,
    )
    from lib.gates.intake_gates import IntakeGateRequest, run_intake_gate
    from lib.guards.git_safety import classify_git_tokens
    from lib.guards.pre_tool_guard import evaluate_git_command
    from lib.ticket_state import TicketStateStore
    from lib.trackers.base import (
        IssueTrackerProvider,
        TicketDetail,
        TicketIdScheme,
        TicketSummary,
    )
    from lib.trackers.registry import (
        register_tracker_provider,
        unregister_tracker_provider,
    )
    import mcp.server as mcp_server

    plane_scheme = TicketIdScheme(
        provider_name="fake_plane",
        prefix="PLN-",
        branch_prefix="pln-",
        trailer_key="Ticket",
        uses_hash_ref=False,
        accepts_bare_digits=False,
    )

    class FakePlaneTracker(IssueTrackerProvider):
      provider_name = "fake_plane"
      id_scheme = plane_scheme

      def fetch_ticket(self, ticket_id):
        return TicketDetail(
            ticket_id="PLN-99",
            title="Wire Plane tracker",
            status="OPEN",
            body="Decoupled issue tracker smoke test.",
            source="fake_plane",
        )

      def list_backlog(self, status="OPEN"):
        return [
            TicketSummary(
                ticket_id="PLN-99",
                title="Wire Plane tracker",
                status="OPEN",
                source="fake_plane",
            )
        ]

      def search_open(self, query=""):
        return self.list_backlog()

      def create_ticket(
          self,
          title,
          body="",
          labels=None,
          priority="",
          blocked_by=None,
      ):
        return TicketDetail(
            ticket_id="PLN-100",
            title=title,
            body=body,
            labels=tuple(labels or ()),
            status="OPEN",
            priority=priority,
            source="fake_plane",
        )

      def check_remote_conflict(self, ticket_id):
        return {"conflict": False, "reason": "NONE"}

      def check_dependencies(self, ticket_id):
        return {"blocked": False, "open_blockers": [], "blocking_count": 0}

      def claim_ticket(self, ticket_id):
        return {"claimed": True, "ticket_id": ticket_id}

      def close_ticket(self, ticket_id, comment=""):
        return {"closed": True, "ticket_id": ticket_id}

    class FakeForgejoForge(GitForgeProvider):
      provider_name = "fake_forgejo"
      capabilities = ForgeCapabilities(
          supports_change_requests=True,
          supports_ci_polling=True,
          supports_peer_reviews=True,
          auto_closes_same_provider_issues=True,
          merge_cli_commands=(
              MergeCliPattern(
                  tokens=("tea", "pulls", "merge"),
              ),
          ),
      )

      @classmethod
      def detect(cls, repo_root):
        return False

      def check_remote_branch_conflict(self, ticket_id, repo_root=None):
        return {"conflict": False, "hosting_mode": "FAKE_FORGEJO", "refs": []}

      def create_change_request(
          self,
          title,
          body="",
          base_branch="",
          head_branch="",
          draft=False,
      ):
        return {
            "created": True,
            "mode": "fake_forgejo",
            "url": "https://forgejo.example/pr/99",
        }

      def poll_change_request(
          self,
          pr_number,
          ws,
          quiescence_sec=180,
          poll_interval_sec=30,
          max_wait_sec=600,
          expected_branch=None,
          enable_peer_reviews=False,
          min_approvals=0,
          require_code_owner_reviews=False,
          enable_session_parking=False,
      ):
        return {
            "status": "READY",
            "hosting_mode": "FAKE_FORGEJO",
            "pr_number": pr_number,
            "head_branch": expected_branch or "feat/pln-99-wire-plane",
            "checks": [],
            "bot_comments": [],
            "peer_reviews": {"enabled": enable_peer_reviews, "status": "DISABLED"},
            "blocking_reasons": [],
            "message": "Fake Forgejo PR ready.",
        }

      def merge_change_request(
          self, pr_number=0, branch="", strategy="squash", delete_branch=True
      ):
        return {"merged": True, "mode": "fake_forgejo"}

    register_tracker_provider("fake_plane", FakePlaneTracker)
    register_forge_provider("fake_forgejo", FakeForgejoForge)
    try:
      with tempfile.TemporaryDirectory() as tmpdir:
        repo = os.path.join(tmpdir, "repo")
        TestDecoupledIntakeMutexTitleAndCommit._init_git_repo(self, repo)
        subprocess.run(
            ["git", "checkout", "-q", "-b", "feat/pln-99-wire-plane"],
            cwd=repo,
            capture_output=True,
            check=True,
        )
        with open(
            os.path.join(repo, ".git", "info", "exclude"),
            "a",
            encoding="utf-8",
        ) as fh:
          fh.write("\n.workflow/config.json\n")
        os.makedirs(os.path.join(repo, ".workflow", "state"), exist_ok=True)
        with open(
            os.path.join(repo, ".workflow", "config.json"),
            "w",
            encoding="utf-8",
        ) as fh:
          json.dump(
              {
                  "forge": {"provider": "fake_forgejo"},
                  "tracker": {"provider": "fake_plane"},
              },
              fh,
          )

        lock_dir = os.path.join(tmpdir, "locks")
        # 1. Intake
        failure = run_intake_gate(
            IntakeGateRequest(repo_root=repo, ticket="PLN-99", lock_dir=lock_dir)
        )
        self.assertIsNone(failure)
        meta = TicketStateStore.from_repo_root(repo).load()
        self.assertIsNotNone(meta)
        self.assertEqual(meta.ticket_id, "PLN-99")
        self.assertEqual(meta.source, "fake_plane")

        # 2. Commit validation disables closes #<N> (mismatched tracker != forge)
        ctx = resolve_commit_provider_context(repo)
        self.assertEqual(ctx.forge_mode, "fake_forgejo")
        self.assertEqual(ctx.tracker_mode, "fake_plane")
        self.assertFalse(ctx.auto_close_allowed)
        good_res = validate_commit_message(
            "feat(tracker): wire plane adapter\n\nTicket: PLN-99\n",
            is_local=ctx.is_local,
            ticket_id=ctx.ticket_id,
            id_scheme=ctx.id_scheme,
            auto_close=ctx.auto_close_allowed,
        )
        self.assertTrue(good_res.valid, good_res.errors)
        bad_res = validate_commit_message(
            "feat(tracker): wire plane adapter (closes #99)\n\nIssue: #99\n",
            is_local=ctx.is_local,
            ticket_id=ctx.ticket_id,
            id_scheme=ctx.id_scheme,
            auto_close=ctx.auto_close_allowed,
        )
        self.assertFalse(bad_res.valid)

        # 3. CI polling delegates to fake_forgejo and surfaces both modes
        poll_res = poll_ci_status(pr_number=99, ws=repo)
        self.assertEqual(poll_res["status"], "READY")
        self.assertEqual(poll_res["forgeMode"], "fake_forgejo")
        self.assertEqual(poll_res["trackerMode"], "fake_plane")

        # 4. Target 75 merge CLI gating recognizes tea pulls merge
        verdict = classify_git_tokens(["tea", "pulls", "merge", "99"])
        self.assertEqual(verdict.decision, "force_ask")
        hook_res = evaluate_git_command(
            "tea pulls merge 99",
            has_review=True,
            state_dir=os.path.join(repo, ".workflow", "state"),
        )
        self.assertEqual(hook_res["decision"], "force_ask")
        self.assertIn("Target 75 Landing Gate", hook_res["reason"])

        # 5. MCP workflow_get_state surfaces forgeMode and trackerMode
        resp = mcp_server.handle_tools_call(
            1, "workflow_get_state", {"workspaceDir": repo}
        )
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload["forgeMode"], "fake_forgejo")
        self.assertEqual(payload["trackerMode"], "fake_plane")
    finally:
      unregister_forge_provider("fake_forgejo")
      unregister_tracker_provider("fake_plane")

  def test_forges_and_trackers_subpackages_are_registered_in_governance_guards(
      self,
  ) -> None:
    """All lib/forges and lib/trackers modules are protected across governance guards."""
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import (
        GOVERNANCE_FILE_RELPATHS,
        evaluate_self_modification_safety,
    )
    from lib.guards.tdd_guard import CORE_GOVERNANCE_FILES

    expected_paths = {
        "lib/forges/__init__.py",
        "lib/forges/base.py",
        "lib/forges/github.py",
        "lib/forges/gitlab.py",
        "lib/forges/gitlab_client.py",
        "lib/forges/pure_git.py",
        "lib/forges/registry.py",
        "lib/trackers/__init__.py",
        "lib/trackers/base.py",
        "lib/trackers/cli.py",
        "lib/trackers/github.py",
        "lib/trackers/gitlab.py",
        "lib/trackers/http_client.py",
        "lib/trackers/local.py",
        "lib/trackers/openproject.py",
        "lib/trackers/registry.py",
    }
    self.assertTrue(expected_paths.issubset(set(CORE_GOVERNANCE_FILES)))
    self.assertTrue(expected_paths.issubset(set(GOVERNANCE_FILE_RELPATHS)))
    self.assertTrue(expected_paths.issubset(set(HARNESS_INTERNAL_RELPATHS)))

    for cmd in ("rm -rf lib/forges", "rm -rf lib/trackers"):
      is_safe, reason = evaluate_self_modification_safety(
          cmd, workspace_paths=[REPO_ROOT]
      )
      self.assertFalse(is_safe, f"Expected deny for {cmd!r}")
      self.assertTrue(reason)

  def test_tracker_registry_rejects_colliding_id_scheme_prefix(self) -> None:
    """Registering a distinct tracker with a colliding prefix raises ValueError (SCAR-DATA-0007)."""
    from lib.trackers.base import IssueTrackerProvider, TicketIdScheme
    from lib.trackers.registry import TrackerRegistry

    class CollidingTracker(IssueTrackerProvider):
      provider_name = "colliding"
      id_scheme = TicketIdScheme(
          provider_name="colliding",
          prefix="LOCAL-",
          branch_prefix="local-",
      )

      def fetch_ticket(self, ticket_id):
        return None

      def list_backlog(self, status="OPEN"):
        return []

      def search_open(self, query=""):
        return []

      def create_ticket(
          self,
          title,
          body="",
          labels=None,
          priority="",
          blocked_by=None,
      ):
        raise NotImplementedError

      def check_remote_conflict(self, ticket_id):
        return {"conflict": False}

      def check_dependencies(self, ticket_id):
        return {"blocked": False, "open_blockers": [], "blocking_count": 0}

      def claim_ticket(self, ticket_id):
        return {"claimed": True, "ticket_id": ticket_id}

      def close_ticket(self, ticket_id, comment=""):
        return {"closed": True, "ticket_id": ticket_id}

    reg = TrackerRegistry()
    with self.assertRaises(ValueError):
      reg.register("colliding", CollidingTracker)


class TestRound1CriticRemediations(unittest.TestCase):
  """Verifies Slice 7 remediations for BLOCKER-1..4 and NBO-1..4."""

  def test_check_commit_msg_gate_supports_custom_registered_tracker(self) -> None:
    """BLOCKER-1: check_commit_msg uses CommitProviderContext and scheme reflexes."""
    from lib.gates.commit_gates import check_commit_msg
    from lib.trackers.base import (
        IssueTrackerProvider,
        TicketDetail,
        TicketIdScheme,
        TicketSummary,
    )
    from lib.trackers.registry import (
        register_tracker_provider,
        unregister_tracker_provider,
    )

    proj_scheme = TicketIdScheme(
        provider_name="fake_proj",
        prefix="PROJ-",
        branch_prefix="proj-",
        trailer_key="Ticket",
    )

    class FakeProjTracker(IssueTrackerProvider):
      provider_name = "fake_proj"
      id_scheme = proj_scheme

      def fetch_ticket(self, ticket_id):
        return TicketDetail(ticket_id=ticket_id, title="T", source="fake_proj")

      def list_backlog(self, status="OPEN"):
        return []

      def search_open(self, query=""):
        return []

      def create_ticket(self, title, body="", labels=None, priority="", blocked_by=None):
        return TicketDetail(ticket_id="PROJ-1", title=title, source="fake_proj")

      def check_remote_conflict(self, ticket_id):
        return {"conflict": False}

      def check_dependencies(self, ticket_id):
        return {"blocked": False, "open_blockers": [], "blocking_count": 0}

      def claim_ticket(self, ticket_id):
        return {"claimed": True, "ticket_id": ticket_id}

      def close_ticket(self, ticket_id, comment=""):
        return {"closed": True, "ticket_id": ticket_id}

    register_tracker_provider("fake_proj", FakeProjTracker)
    try:
      with tempfile.TemporaryDirectory() as tmpdir:
        repo = os.path.join(tmpdir, "repo")
        TestDecoupledIntakeMutexTitleAndCommit._init_git_repo(self, repo)
        state_dir = os.path.join(repo, ".workflow", "state")
        os.makedirs(state_dir, exist_ok=True)
        with open(
            os.path.join(repo, ".workflow", "config.json"),
            "w",
            encoding="utf-8",
        ) as fh:
          json.dump(
              {
                  "forge": {"provider": "pure_git"},
                  "tracker": {"provider": "fake_proj"},
              },
              fh,
          )

        msg_path = os.path.join(state_dir, "50_commit_msg.txt")
        # Valid custom-tracker commit on branch without ticket ID or 10_ticket.json
        with open(msg_path, "w", encoding="utf-8") as fh:
          fh.write("feat(core): wire custom tracker\n\nTicket: PROJ-42\n")
        self.assertIsNone(check_commit_msg(repo))

        # Subject formatting error with valid Ticket: PROJ-42 must NOT claim missing LOCAL-
        with open(msg_path, "w", encoding="utf-8") as fh:
          fh.write("Bad subject.\n\nTicket: PROJ-42\n")
        subject_fail = check_commit_msg(repo)
        self.assertIsNotNone(subject_fail)
        self.assertNotIn("LOCAL-", subject_fail.trigger)
        self.assertNotIn("LOCAL-", subject_fail.reflex)

        # Missing trailer must direct operator to Ticket: PROJ-<N>, not LOCAL-<N>
        with open(msg_path, "w", encoding="utf-8") as fh:
          fh.write("feat(core): missing trailer\n")
        missing_fail = check_commit_msg(repo)
        self.assertIsNotNone(missing_fail)
        self.assertIn("PROJ-", missing_fail.trigger)
        self.assertIn("PROJ-", missing_fail.reflex)
        self.assertNotIn("LOCAL-", missing_fail.reflex)
    finally:
      unregister_tracker_provider("fake_proj")

  def test_pure_git_forge_with_github_tracker_commit_formatting_and_validation(
      self,
  ) -> None:
    """BLOCKER-2: pure_git forge + github tracker uses Issue: GH-42, never Ticket: LOCAL-GH-42."""
    from lib.commit_msg import (
        format_commit_message,
        resolve_commit_provider_context,
        validate_commit_message,
    )
    from lib.ticket_state import TicketMetadata, TicketStateStore
    from lib.trackers.github import GITHUB_ID_SCHEME

    with tempfile.TemporaryDirectory() as tmpdir:
      repo = os.path.join(tmpdir, "repo")
      TestDecoupledIntakeMutexTitleAndCommit._init_git_repo(self, repo)
      state_dir = os.path.join(repo, ".workflow", "state")
      os.makedirs(state_dir, exist_ok=True)
      with open(
          os.path.join(repo, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {"provider": "pure_git"},
                "tracker": {"provider": "github"},
            },
            fh,
        )
      TicketStateStore(state_dir).save(
          TicketMetadata(ticket_id="GH-42", title="Sync", source="github")
      )

      ctx = resolve_commit_provider_context(repo)
      self.assertEqual(ctx.forge_mode, "pure_git")
      self.assertEqual(ctx.tracker_mode, "github")
      self.assertFalse(ctx.auto_close_allowed)
      self.assertEqual(ctx.id_scheme, GITHUB_ID_SCHEME)

      formatted = format_commit_message(
          type_name="feat",
          scope="api",
          description="sync state",
          ticket_id="GH-42",
          is_local=ctx.is_local,
          id_scheme=ctx.id_scheme,
          auto_close=ctx.auto_close_allowed,
      )
      self.assertIn("Issue: GH-42", formatted)
      self.assertNotIn("LOCAL-", formatted)
      self.assertNotIn("closes #42", formatted.lower())

      good = validate_commit_message(
          formatted,
          is_local=ctx.is_local,
          ticket_id=ctx.ticket_id,
          id_scheme=ctx.id_scheme,
          auto_close=ctx.auto_close_allowed,
      )
      self.assertTrue(good.valid, good.errors)

      bad_local = validate_commit_message(
          "feat(api): sync state\n\nTicket: LOCAL-GH-42\n",
          is_local=ctx.is_local,
          ticket_id=ctx.ticket_id,
          id_scheme=ctx.id_scheme,
          auto_close=ctx.auto_close_allowed,
      )
      self.assertFalse(bad_local.valid)

      bad_autoclose = validate_commit_message(
          "feat(api): sync state (closes #42)\n\nIssue: #42\n",
          is_local=ctx.is_local,
          ticket_id=ctx.ticket_id,
          id_scheme=ctx.id_scheme,
          auto_close=ctx.auto_close_allowed,
      )
      self.assertFalse(bad_autoclose.valid)

  def test_intake_gate_invalid_provider_config_returns_failure_without_leaking_mutex(
      self,
  ) -> None:
    """BLOCKER-3: Invalid forge or tracker provider fails cleanly without leaking mutex lock."""
    from lib.gates.intake_gates import IntakeGateRequest, run_intake_gate

    for bad_cfg in (
        {"forge": {"provider": "nonexistent_forge"}},
        {"tracker": {"provider": "nonexistent_tracker"}},
    ):
      with tempfile.TemporaryDirectory() as tmpdir:
        repo = os.path.join(tmpdir, "repo")
        lock_dir = os.path.join(tmpdir, "locks")
        os.makedirs(lock_dir, exist_ok=True)
        TestDecoupledIntakeMutexTitleAndCommit._init_git_repo(self, repo)
        with open(
            os.path.join(repo, ".git", "info", "exclude"),
            "a",
            encoding="utf-8",
        ) as fh:
          fh.write("\n.workflow/config.json\n")
        os.makedirs(os.path.join(repo, ".workflow", "state"), exist_ok=True)
        with open(
            os.path.join(repo, ".workflow", "config.json"),
            "w",
            encoding="utf-8",
        ) as fh:
          json.dump(bad_cfg, fh)

        failure = run_intake_gate(
            IntakeGateRequest(repo_root=repo, ticket="GH-314", lock_dir=lock_dir)
        )
        self.assertIsNotNone(failure)
        self.assertEqual(os.listdir(lock_dir), [])

  def test_github_create_ticket_and_create_change_request_handle_whitespace_stdout(
      self,
  ) -> None:
    """BLOCKER-4: Whitespace-only stdout on gh create commands never raises IndexError."""
    from lib.forges.github import GitHubForgeProvider
    from lib.trackers.github import GitHubTrackerProvider

    ws_proc = subprocess.CompletedProcess(
        args=["gh"], returncode=0, stdout="   \n\t\n", stderr=""
    )
    with mock.patch("lib.trackers.github.subprocess.run", return_value=ws_proc):
      detail = GitHubTrackerProvider(repo_root=".").create_ticket("Empty stdout")
      self.assertEqual(detail.url, "")
      self.assertEqual(detail.ticket_id, "")

    with mock.patch("lib.forges.github.subprocess.run", return_value=ws_proc):
      pr_res = GitHubForgeProvider(repo_root=".").create_change_request(
          "Empty stdout PR"
      )
      self.assertTrue(pr_res["created"])
      self.assertEqual(pr_res["url"], "")

  def test_merge_cli_pattern_validates_rule_and_safety_guards_fail_safe(
      self,
  ) -> None:
    """NBO-1: MergeCliPattern validates rule IDs and guards fail safe on unknown gate rules."""
    from lib.forges.base import MergeCliPattern
    from lib.guards.git_safety import GitTokenVerdict, _evaluate_git_tokens_safety
    from lib.guards.pre_tool_guard import _evaluate_git_tokens

    with self.assertRaises(ValueError):
      MergeCliPattern(tokens=("tea", "pulls", "merge"), rule="bogus_rule")

    synthetic_verdict = GitTokenVerdict(
        decision="force_ask", rule="custom_merge_rule", detail="tea pulls merge"
    )
    with mock.patch(
        "lib.guards.git_safety.classify_git_tokens", return_value=synthetic_verdict
    ):
      safe, reason = _evaluate_git_tokens_safety(["tea", "pulls", "merge"])
      self.assertTrue(safe)
      self.assertIn("Target 75", reason)

    with (
        tempfile.TemporaryDirectory() as tmp_state_dir,
        mock.patch(
            "lib.guards.pre_tool_guard.classify_git_tokens",
            return_value=synthetic_verdict,
        ),
    ):
      decision, reason = _evaluate_git_tokens(
          ["tea", "pulls", "merge"],
          has_review=True,
          state_dir=tmp_state_dir,
      )
      self.assertEqual(decision, "force_ask")
      self.assertIn("Target 75", reason)

  def test_forge_matches_remote_url_delegates_offline_auto_detection(self) -> None:
    """NBO-3: Custom registered forge auto-detects offline from origin URL across call sites."""
    from lib.commit_msg import resolve_commit_provider_context
    from lib.forges.base import ForgeCapabilities, GitForgeProvider
    from lib.forges.registry import (
        detect_forge_from_remote_url,
        register_forge_provider,
        unregister_forge_provider,
    )
    import mcp.server as mcp_server

    class FakeSelfHostedForge(GitForgeProvider):
      provider_name = "fake_selfhosted"
      capabilities = ForgeCapabilities(
          supports_change_requests=True,
          supports_ci_polling=True,
      )

      @classmethod
      def matches_remote_url(cls, remote_url: str) -> bool:
        return "forgejo.example.com" in (remote_url or "").lower()

      @classmethod
      def detect(cls, repo_root: str) -> bool:
        return False

      def create_change_request(
          self, title, body="", base_branch="", head_branch="", draft=False
      ):
        return {"created": True, "mode": "fake_selfhosted", "url": ""}

      def poll_change_request(
          self,
          pr_number,
          ws,
          quiescence_sec=180,
          poll_interval_sec=30,
          max_wait_sec=600,
          expected_branch=None,
          enable_peer_reviews=False,
          min_approvals=0,
          require_code_owner_reviews=False,
          enable_session_parking=False,
      ):
        return {"status": "READY", "hosting_mode": "FAKE_SELFHOSTED"}

      def merge_change_request(
          self, pr_number=0, branch="", strategy="squash", delete_branch=True
      ):
        return {"merged": True, "mode": "fake_selfhosted"}

    register_forge_provider("fake_selfhosted", FakeSelfHostedForge)
    try:
      self.assertEqual(
          detect_forge_from_remote_url("https://forgejo.example.com/org/repo.git"),
          "fake_selfhosted",
      )
      self.assertEqual(
          detect_forge_from_remote_url("git@github.com:org/repo.git"),
          "github",
      )
      self.assertEqual(
          detect_forge_from_remote_url("/tmp/bare-origin.git"),
          "pure_git",
      )

      with tempfile.TemporaryDirectory() as tmpdir:
        repo = os.path.join(tmpdir, "repo")
        TestDecoupledIntakeMutexTitleAndCommit._init_git_repo(
            self,
            repo,
            origin_url="https://forgejo.example.com/org/repo.git",
        )
        os.makedirs(os.path.join(repo, ".workflow", "state"), exist_ok=True)
        ctx = resolve_commit_provider_context(repo)
        self.assertEqual(ctx.forge_mode, "fake_selfhosted")

        resp = mcp_server.handle_tools_call(
            1, "workflow_get_state", {"workspaceDir": repo}
        )
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload["forgeMode"], "fake_selfhosted")
    finally:
      unregister_forge_provider("fake_selfhosted")

  def test_ticket_id_scheme_matches_commit_trailer_enforces_exact_auto_close_number(
      self,
  ) -> None:
    """NBO-4: matches_commit_trailer enforces exact ticket_id number when auto_close=True."""
    from lib.trackers.github import GITHUB_ID_SCHEME

    self.assertTrue(
        GITHUB_ID_SCHEME.matches_commit_trailer(
            "fix(core): patch bug\n\nIssue: #42\n",
            ticket_id="GH-42",
            auto_close=True,
        )
    )
    self.assertFalse(
        GITHUB_ID_SCHEME.matches_commit_trailer(
            "fix(core): patch bug\n\nIssue: #99\n",
            ticket_id="GH-42",
            auto_close=True,
        )
    )
    self.assertTrue(
        GITHUB_ID_SCHEME.matches_commit_trailer(
            "fix(core): patch bug (closes #42)\n",
            ticket_id="GH-42",
            auto_close=True,
        )
    )
    self.assertFalse(
        GITHUB_ID_SCHEME.matches_commit_trailer(
            "fix(core): patch bug (closes #99)\n",
            ticket_id="GH-42",
            auto_close=True,
        )
    )
    self.assertTrue(
        GITHUB_ID_SCHEME.matches_commit_trailer(
            "fix(core): patch bug\n\nIssue: #99\n",
            ticket_id=None,
            auto_close=True,
        )
    )


class TestGuardStateDirIsolation(unittest.TestCase):
  """Verifies Git guard tests stay isolated from ambient armed autopilot state (GH-605)."""

  @staticmethod
  def _create_armed_autopilot_workspace(
      ws_dir: str,
      *,
      include_ready_triage: bool,
  ) -> str:
    """Creates a temporary workspace with verified armed Target 90 autopilot state."""
    from lib.active_state import ActiveStateStore, ActiveTargetState
    from lib.approval_state import ApprovalStateStore
    from lib.ticket_state import TicketMetadata, TicketStateStore

    state_dir = os.path.join(ws_dir, ".workflow", "state")
    os.makedirs(state_dir, exist_ok=True)
    transcript_path = os.path.join(ws_dir, "transcript.jsonl")
    transcript_steps = [
        {
            "step_index": 0,
            "type": "PLANNER_RESPONSE",
            "content": "Entering Target 50",
            "tool_calls": [
                {
                    "name": "run_command",
                    "args": {
                        "CommandLine": (
                            "make -f .workflow/state/Makefile commit APPROVED=1"
                        )
                    },
                }
            ],
        },
        {
            "step_index": 1,
            "type": "USER_INPUT",
            "content": "Commit approved with autopilot to make finish.",
        },
    ]
    with open(transcript_path, "w", encoding="utf-8") as fh:
      for step in transcript_steps:
        fh.write(json.dumps(step) + "\n")

    TicketStateStore(state_dir).save(
        TicketMetadata(
            ticket_id="GH-605",
            title="Isolate state_dir in provider decoupling tests",
            branch="fix/605-isolate-state-dir-provider-tests",
        )
    )
    ActiveStateStore(state_dir).save(
        ActiveTargetState(
            target="T90",
            target_name="finish",
            previous_target="T80",
            status="ACTIVE",
            ticket_id="GH-605",
            branch="main",
        )
    )
    store = ApprovalStateStore(state_dir)
    store.arm_autopilot(
        ticket_id="GH-605",
        human_turn_step_index=1,
        transcript_path=transcript_path,
    )
    if include_ready_triage:
      triage_payload = {
          "hosting_mode": "GITHUB",
          "pr_number": 605,
          "ci_status": "PASSING",
          "quiescence_satisfied": True,
          "checks": [{"name": "ci", "status": "PASS", "details": "green"}],
          "findings": [],
          "ready_to_land": True,
      }
      with open(
          os.path.join(state_dir, "70_bot_triage.json"), "w", encoding="utf-8"
      ) as fh:
        json.dump(triage_payload, fh)
    return state_dir

  def test_provider_decoupling_merge_assertions_stay_isolated_under_armed_autopilot(
      self,
  ) -> None:
    """Provider-decoupling merge tests stay isolated when parent CWD has armed autopilot (GH-605)."""
    from lib.approval_state import ApprovalStateStore
    from lib.guards.pre_tool_guard import _resolve_effective_state_dir
    from lib.guards.turn_boundary import is_verified_autopilot_armed
    from lib.state_reports import validate_bot_triage_ready_for_landing

    orig_cwd = os.getcwd()
    for include_ready_triage in (True, False):
      with self.subTest(include_ready_triage=include_ready_triage):
        with tempfile.TemporaryDirectory() as parent_ws:
          armed_state_dir = self._create_armed_autopilot_workspace(
              parent_ws, include_ready_triage=include_ready_triage
          )
          self.assertTrue(is_verified_autopilot_armed(armed_state_dir))
          if include_ready_triage:
            self.assertTrue(
                validate_bot_triage_ready_for_landing(armed_state_dir).valid
            )
          try:
            os.chdir(parent_ws)
            self.assertEqual(
                os.path.realpath(_resolve_effective_state_dir(None)),
                os.path.realpath(armed_state_dir),
            )
            TestStateMachineGitSafetyAndMcpDecoupling(
                "test_declarative_forge_merge_cli_commands_gate_at_target_75"
            ).test_declarative_forge_merge_cli_commands_gate_at_target_75()
            TestEndToEndExtensibilityAndGovernanceParity(
                "test_dual_custom_forge_and_tracker_work_simultaneously_without_core_edits"
            ).test_dual_custom_forge_and_tracker_work_simultaneously_without_core_edits()
            TestRound1CriticRemediations(
                "test_merge_cli_pattern_validates_rule_and_safety_guards_fail_safe"
            ).test_merge_cli_pattern_validates_rule_and_safety_guards_fail_safe()
          finally:
            os.chdir(orig_cwd)

          self.assertTrue(
              ApprovalStateStore(armed_state_dir).load().has_armed_autopilot("GH-605")
          )
          self.assertTrue(is_verified_autopilot_armed(armed_state_dir))

  def test_all_git_guard_test_calls_pass_explicit_state_dir(self) -> None:
    """All direct Git guard calls across tests/test_*.py pass an explicit non-None state_dir (GH-605)."""
    import ast
    import glob

    positional_state_dir_index = {
        "evaluate_git_command": 2,
        "evaluate_git_safety": 1,
        "_evaluate_git_tokens": 4,
    }
    violations = []
    tests_glob = os.path.join(REPO_ROOT, "tests", "test_*.py")
    for path in sorted(glob.glob(tests_glob)):
      with open(path, "r", encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=path)
      rel_path = os.path.relpath(path, REPO_ROOT).replace(os.sep, "/")
      for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
          continue
        if isinstance(node.func, ast.Name):
          func_name = node.func.id
        elif isinstance(node.func, ast.Attribute):
          func_name = node.func.attr
        else:
          continue
        if func_name not in positional_state_dir_index:
          continue
        state_dir_node = None
        for kw in node.keywords:
          if kw.arg == "state_dir":
            state_dir_node = kw.value
            break
        if state_dir_node is None:
          pos_idx = positional_state_dir_index[func_name]
          if len(node.args) > pos_idx:
            state_dir_node = node.args[pos_idx]
        is_literal_none = (
            isinstance(state_dir_node, ast.Constant)
            and state_dir_node.value is None
        )
        if state_dir_node is None or is_literal_none:
          violations.append(f"{rel_path}:{node.lineno}:{func_name}")

    self.assertEqual(
        violations,
        [],
        "Direct Git guard calls in tests must pass an explicit isolated"
        f" state_dir: {violations}",
    )


if __name__ == "__main__":
  unittest.main()

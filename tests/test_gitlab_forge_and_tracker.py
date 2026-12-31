#!/usr/bin/env python3
"""Hermetic unit tests for GitLab CE forge, tracker, and NBO-5 governance (GH-312).

Covers GitLab CE config (`forge.edition`), GH-314 NBO-5 governance
generalization (`turn_boundary.py` and `state_reports.py`), shared
`GitLabClient` URL/subgroup parsing and same-origin redirect auth safety,
`GitLabForgeProvider`, `GitLabTrackerProvider`, and DAG lifecycle seams.
"""

import json
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.config import (
    DEFAULT_WORKFLOW_CONFIG,
    FORGE_STR_ENV_MAPPINGS,
    PathContext,
    WorkflowConfigLoader,
    load_default_config,
)
from lib.forges import (
    ForgeCapabilities,
    GitForgeProvider,
    MergeCliPattern,
    register_forge_provider,
    unregister_forge_provider,
)
from lib.guards.turn_boundary import (
    DEFAULT_TARGETS_CONFIG,
    is_denied_gated_git_pause_bundle,
)
from lib.opencode_installer import OPENCODE_GATED_SHELL_PERMISSIONS
from lib.state_reports import (
    StateReportStore,
    load_archaeology_hosting_mode,
    validate_archaeology_payload,
    validate_bot_triage_payload,
)


def _sample_archaeology_payload(hosting_mode: str) -> dict:
  """Builds a valid canonical Target 15 archaeology report payload."""
  return {
      "ticket_id": "GL-42",
      "hosting_mode": hosting_mode,
      "subprojects": [". (Python 3)"],
      "belnap_facts": [
          {
              "claim": "Origin points to GitLab CE.",
              "truth_state": "ESTABLISHED",
              "evidence": "git remote get-url origin",
          }
      ],
      "testing_strategy": {
          "failure_mechanism": "Missing forge adapter",
          "burden_balance": "Hermetic mocks < 100 ms",
          "scenarios": ["Given GitLab CE, When polled, Then READY."],
      },
      "consulted_references": [
          "skills/makeflow/references/02_archaeology_and_planning.md"
      ],
      "applicable_scars": [],
  }


def _sample_bot_triage_payload(hosting_mode: str) -> dict:
  """Builds a valid canonical Target 70 bot_triage report payload."""
  return {
      "hosting_mode": hosting_mode,
      "pr_number": 12,
      "ci_status": "PASSING",
      "quiescence_satisfied": True,
      "checks": [{"name": "pipeline", "status": "SUCCESS", "details": "ok"}],
      "findings": [],
      "ready_to_land": True,
  }


class TestGitLabConfigAndGovernanceGeneralization(unittest.TestCase):
  """Verifies forge.edition config and GH-314 NBO-5 governance fixes (GH-312)."""

  def test_default_config_declares_forge_edition_and_glab_gated_commands(
      self,
  ) -> None:
    """default_config.json, config.json.example, and defaults declare forge.edition='ce' and gate glab mr merge."""
    disk_defaults = load_default_config(plugin_root=REPO_ROOT)
    with open(
        os.path.join(REPO_ROOT, ".workflow", "config.json.example"),
        "r",
        encoding="utf-8",
    ) as fh:
      example_defaults = json.load(fh)

    for cfg in (DEFAULT_WORKFLOW_CONFIG, disk_defaults, example_defaults):
      self.assertEqual(cfg["forge"]["edition"], "ce")

    self.assertEqual(
        FORGE_STR_ENV_MAPPINGS.get("MAKEFILE_WORKFLOW_FORGE_EDITION"),
        "edition",
    )
    self.assertIn("glab mr merge", disk_defaults["targets"]["T75"]["gatedCommands"])
    self.assertIn("glab mr merge", DEFAULT_TARGETS_CONFIG["T75"]["gatedCommands"])
    self.assertIn(
        {"action": "shell", "resource": "glab mr merge *", "effect": "ask"},
        OPENCODE_GATED_SHELL_PERMISSIONS,
    )

  def test_forge_edition_normalizes_and_supports_env_override(self) -> None:
    """forge.edition normalizes to 'ce'/'ee', rejects junk to 'ce', and honors env overrides."""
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
                    "provider": "gitlab",
                    "host": "gitlab.corp.internal",
                    "edition": "  EE ",
                    "tokenEnvVar": "GITLAB_TOKEN",
                }
            },
            fh,
        )

      ctx = PathContext(
          workspace_dir=ws_dir,
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      resolved = WorkflowConfigLoader(context=ctx, env={}).resolve_workflow_config()
      self.assertEqual(resolved["forge"]["edition"], "ee")

      env_resolved = WorkflowConfigLoader(
          context=ctx,
          env={"MAKEFILE_WORKFLOW_FORGE_EDITION": "CE"},
      ).resolve_workflow_config()
      self.assertEqual(env_resolved["forge"]["edition"], "ce")
      self.assertIn(
          "MAKEFILE_WORKFLOW_FORGE_EDITION=ce", env_resolved["envOverrides"]
      )

      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump({"forge": {"edition": "invalid_edition"}}, fh)
      bad_resolved = WorkflowConfigLoader(
          context=ctx, env={}
      ).resolve_workflow_config()
      self.assertEqual(bad_resolved["forge"]["edition"], "ce")

  def test_turn_boundary_reads_declarative_forge_merge_commands(self) -> None:
    """Pause-gate bundling denies glab mr merge and custom registered forge merge CLIs (GH-314 NBO-5)."""
    adv_t75 = [{"nextTarget": "T75"}]

    self.assertTrue(
        is_denied_gated_git_pause_bundle(
            "make -f .workflow/state/Makefile ready-to-land && glab mr merge 12 --squash",
            adv_t75,
        )
    )
    self.assertFalse(
        is_denied_gated_git_pause_bundle(
            "make -f .workflow/state/Makefile ready-to-land && glab mr view 12",
            adv_t75,
        )
    )

    class CustomForgejoTestForge(GitForgeProvider):
      """Minimal test forge declaring a custom Target 75 merge CLI."""

      provider_name = "custom_forgejo_nbo5"
      capabilities = ForgeCapabilities(
          supports_change_requests=True,
          merge_cli_commands=(
              MergeCliPattern(
                  tokens=("fj", "pr", "merge"),
                  rule="forge_merge",
                  short_value_chars="R",
                  long_value_flags=("--repo",),
              ),
          ),
      )

      @classmethod
      def detect(cls, repo_root: str) -> bool:
        return False

      def create_change_request(
          self, title, body="", base_branch="", head_branch="", draft=False
      ):
        return {"created": False}

      def poll_change_request(self, pr_number, ws, **kwargs):
        return {"ciStatus": "SKIPPED", "readyToLand": True}

      def merge_change_request(
          self, pr_number=0, branch="", strategy="squash", delete_branch=True
      ):
        return {"merged": False}

    register_forge_provider("custom_forgejo_nbo5", CustomForgejoTestForge)
    try:
      self.assertTrue(
          is_denied_gated_git_pause_bundle(
              "make -f .workflow/state/Makefile ready-to-land && fj -R org/repo pr merge 7 --squash",
              adv_t75,
          )
      )
      self.assertFalse(
          is_denied_gated_git_pause_bundle(
              "make -f .workflow/state/Makefile ready-to-land && fj pr view 7",
              adv_t75,
          )
      )
    finally:
      unregister_forge_provider("custom_forgejo_nbo5")

  def test_state_reports_accept_gitlab_and_custom_registered_forges(
      self,
  ) -> None:
    """state_reports validates hosting_mode dynamically against registered forges (GH-314 NBO-5)."""
    from lib.state_reports import get_valid_hosting_modes

    self.assertIn("GITLAB", get_valid_hosting_modes())

    gl_arch = validate_archaeology_payload(_sample_archaeology_payload("GITLAB"))
    self.assertTrue(gl_arch.valid, gl_arch.errors)

    gl_triage = validate_bot_triage_payload(_sample_bot_triage_payload("GITLAB"))
    self.assertTrue(gl_triage.valid, gl_triage.errors)

    bad_arch = validate_archaeology_payload(
        _sample_archaeology_payload("BITBUCKET")
    )
    self.assertFalse(bad_arch.valid)

    class CustomOneDevTestForge(GitForgeProvider):
      """Minimal test forge verifying dynamic hosting mode registration."""

      provider_name = "custom_onedev_nbo5"
      capabilities = ForgeCapabilities(supports_change_requests=True)

      @classmethod
      def detect(cls, repo_root: str) -> bool:
        return False

      def create_change_request(
          self, title, body="", base_branch="", head_branch="", draft=False
      ):
        return {"created": False}

      def poll_change_request(self, pr_number, ws, **kwargs):
        return {"ciStatus": "SKIPPED", "readyToLand": True}

      def merge_change_request(
          self, pr_number=0, branch="", strategy="squash", delete_branch=True
      ):
        return {"merged": False}

    register_forge_provider("custom_onedev_nbo5", CustomOneDevTestForge)
    try:
      self.assertIn("CUSTOM_ONEDEV_NBO5", get_valid_hosting_modes())
      custom_arch = validate_archaeology_payload(
          _sample_archaeology_payload("CUSTOM_ONEDEV_NBO5")
      )
      self.assertTrue(custom_arch.valid, custom_arch.errors)

      with tempfile.TemporaryDirectory() as tmpdir:
        state_dir = os.path.join(tmpdir, ".workflow", "state")
        res = StateReportStore(state_dir).submit(
            "archaeology",
            _sample_archaeology_payload("CUSTOM_ONEDEV_NBO5"),
        )
        self.assertTrue(res.ok, res.errors)
        self.assertEqual(
            load_archaeology_hosting_mode(state_dir), "CUSTOM_ONEDEV_NBO5"
        )
    finally:
      unregister_forge_provider("custom_onedev_nbo5")


class TestGitLabClientAndTransport(unittest.TestCase):
  """Verifies GitLab URL/subgroup parsing, redirect auth safety, and dual transport (GH-312)."""

  def test_parse_gitlab_remote_url_handles_nested_subgroups_and_rejects_local(
      self,
  ) -> None:
    """Parses SSH/HTTPS remotes with nested subgroups, strips userinfo, and rejects local paths."""
    from lib.forges.gitlab_client import parse_gitlab_remote_url

    scp = parse_gitlab_remote_url(
        "git@gitlab.corp.example:org/team/subteam/service.git"
    )
    self.assertIsNotNone(scp)
    assert scp is not None
    self.assertEqual(scp.scheme, "https")
    self.assertEqual(scp.host, "gitlab.corp.example")
    self.assertEqual(scp.project_path, "org/team/subteam/service")
    self.assertEqual(
        scp.encoded_project_path, "org%2Fteam%2Fsubteam%2Fservice"
    )
    self.assertEqual(scp.base_url, "https://gitlab.corp.example")

    ssh_url = parse_gitlab_remote_url(
        "ssh://git@gitlab.local:2222/group/sub/app.git"
    )
    self.assertIsNotNone(ssh_url)
    assert ssh_url is not None
    self.assertEqual(ssh_url.host, "gitlab.local")
    self.assertEqual(ssh_url.encoded_project_path, "group%2Fsub%2Fapp")

    https_url = parse_gitlab_remote_url(
        "https://oauth2:secret@gitlab.internal:8443/a/b/c.git"
    )
    self.assertIsNotNone(https_url)
    assert https_url is not None
    self.assertEqual(https_url.scheme, "https")
    self.assertEqual(https_url.host, "gitlab.internal:8443")
    self.assertEqual(https_url.base_url, "https://gitlab.internal:8443")
    self.assertEqual(https_url.encoded_project_path, "a%2Fb%2Fc")

    for bad in (
        "",
        "/tmp/gitlab/repo.git",
        "file:///var/repos/gitlab.git",
        "ftp://gitlab.com/org/repo.git",
        "https://gitlab.com/single-segment-only",
    ):
      self.assertIsNone(parse_gitlab_remote_url(bad), f"Expected None for {bad!r}")

  def test_build_gitlab_api_url_blocks_scheme_and_host_overrides(self) -> None:
    """build_gitlab_api_url enforces SCAR-LANG-PYTHON-WIRE-0002 scheme and netloc bounds."""
    from lib.forges.gitlab_client import build_gitlab_api_url

    ok_url = build_gitlab_api_url(
        "https://gitlab.example.com",
        "/api/v4/projects/org%2Fsub%2Frepo/issues",
    )
    self.assertEqual(
        ok_url,
        "https://gitlab.example.com/api/v4/projects/org%2Fsub%2Frepo/issues",
    )

    for bad_endpoint in (
        "https://evil.test/api/v4/version",
        "//evil.test/api/v4/version",
        "file:///etc/passwd",
    ):
      with self.assertRaises(ValueError):
        build_gitlab_api_url("https://gitlab.example.com", bad_endpoint)

    with self.assertRaises(ValueError):
      build_gitlab_api_url("file:///etc/passwd", "/api/v4/version")

  def test_same_origin_redirect_handler_preserves_and_strips_auth_headers(
      self,
  ) -> None:
    """Preserves auth on same-origin redirects and strips on cross-origin redirects (SCAR-AUTH-0002)."""
    import urllib.request
    from lib.forges.gitlab_client import _SameOriginAuthRedirectHandler

    handler = _SameOriginAuthRedirectHandler()
    orig_req = urllib.request.Request(
        "https://gitlab.example.com/api/v4/projects/a%2Fb",
        headers={
            "PRIVATE-TOKEN": "glpat-secret",
            "Authorization": "Bearer glpat-secret",
        },
    )

    same_origin = handler.redirect_request(
        orig_req,
        None,
        301,
        "Moved",
        {},
        "https://gitlab.example.com:443/api/v4/projects/123",
    )
    self.assertIsNotNone(same_origin)
    assert same_origin is not None
    self.assertEqual(same_origin.get_header("Private-token"), "glpat-secret")
    self.assertEqual(
        same_origin.get_header("Authorization"), "Bearer glpat-secret"
    )

    cross_origin = handler.redirect_request(
        orig_req,
        None,
        302,
        "Found",
        {},
        "https://other.example.net/steal",
    )
    self.assertIsNotNone(cross_origin)
    assert cross_origin is not None
    self.assertIsNone(cross_origin.get_header("Private-token"))
    self.assertIsNone(cross_origin.get_header("Authorization"))

  def test_gitlab_client_direct_http_and_glab_fallback_transport(self) -> None:
    """GitLabClient uses urllib with PRIVATE-TOKEN when token is set and falls back to glab api."""
    import io
    from unittest import mock
    from lib.forges.gitlab_client import GitLabClient

    captured_requests = []

    class _FakeResp:
      status = 200

      def __init__(self, payload: dict) -> None:
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

      def read(self) -> bytes:
        return self._buf.read()

      def __enter__(self):
        return self

      def __exit__(self, *args):
        return False

    class _FakeOpener:
      def open(self, req, timeout=15.0):
        captured_requests.append((req, timeout))
        return _FakeResp({"version": "17.5.0-ce", "revision": "abc123"})

    client = GitLabClient(
        repo_root="/fake/repo",
        config={
            "host": "gitlab.corp.local",
            "tokenEnvVar": "CUSTOM_GL_TOKEN",
            "edition": "ce",
        },
        remote_url="git@gitlab.corp.local:org/sub/repo.git",
        env={"CUSTOM_GL_TOKEN": "glpat-123"},
        opener=_FakeOpener(),
    )
    res = client.probe_version(timeout=5.0)
    self.assertTrue(res.ok)
    self.assertEqual(res.status_code, 200)
    self.assertEqual(res.transport, "urllib")
    self.assertEqual(res.data["version"], "17.5.0-ce")
    self.assertEqual(len(captured_requests), 1)
    req, timeout = captured_requests[0]
    self.assertEqual(req.full_url, "https://gitlab.corp.local/api/v4/version")
    self.assertEqual(req.get_header("Private-token"), "glpat-123")
    self.assertEqual(timeout, 5.0)

    # Without token env var, falls back to glab api via stdin JSON
    glab_client = GitLabClient(
        repo_root="/fake/repo",
        remote_url="git@gitlab.corp.local:org/sub/repo.git",
        env={},
    )
    with mock.patch("shutil.which", return_value="/usr/bin/glab"), mock.patch(
        "subprocess.run",
        return_value=mock.MagicMock(
            returncode=0,
            stdout=json.dumps({"data": {"project": {"name": "repo"}}}),
            stderr="",
        ),
    ) as mock_run:
      gql_res = glab_client.graphql_request(
          "query { project { name } }", {"fullPath": "org/sub/repo"}
      )
      self.assertTrue(gql_res.ok)
      self.assertEqual(gql_res.transport, "glab")
      self.assertEqual(gql_res.data["data"]["project"]["name"], "repo")
      called_cmd = mock_run.call_args.args[0]
      self.assertEqual(called_cmd[:3], ["glab", "api", "graphql"])


class TestGitLabForgeProvider(unittest.TestCase):
  """Verifies GitLabForgeProvider detection, MR CRUD, CE polling, and Target 75 gating (GH-312)."""

  def test_matches_remote_url_and_registry_registration(self) -> None:
    """GitLabForgeProvider is registered by default and matches GitLab hosts offline."""
    from lib.forges import (
        GitLabForgeProvider,
        detect_forge_from_remote_url,
        list_forge_providers,
    )
    from lib.guards.git_safety import classify_git_tokens
    from lib.guards.pre_tool_guard import evaluate_git_command

    self.assertIn("gitlab", list_forge_providers())
    self.assertEqual(
        detect_forge_from_remote_url("git@gitlab.com:org/sub/repo.git"),
        "gitlab",
    )
    self.assertEqual(
        detect_forge_from_remote_url("https://gitlab.corp.internal/a/b/c.git"),
        "gitlab",
    )
    self.assertFalse(
        GitLabForgeProvider.matches_remote_url("/tmp/gitlab/repo.git")
    )
    self.assertFalse(
        GitLabForgeProvider.matches_remote_url("https://github.com/org/repo.git")
    )

    verdict = classify_git_tokens(
        ["glab", "mr", "merge", "12", "--squash", "--remove-source-branch"]
    )
    self.assertEqual(verdict.decision, "force_ask")
    self.assertEqual(verdict.rule, "forge_merge")

    with tempfile.TemporaryDirectory() as tmpdir:
      hook_res = evaluate_git_command(
          "glab mr merge 12 --squash --remove-source-branch",
          has_review=True,
          state_dir=tmpdir,
      )
      self.assertEqual(hook_res["decision"], "force_ask")
      self.assertIn("Target 75 Landing Gate", hook_res["reason"])

  def test_detect_requires_auth_and_supports_glab_or_version_probe(
      self,
  ) -> None:
    """detect() blocks token leaks to third-party hosts, honors forge.host/tokenEnvVar, and verifies project reachability (BLOCKER-1)."""
    from unittest import mock
    from lib.forges import GitLabForgeProvider
    from lib.forges.gitlab_client import GitLabApiResponse, GitLabClient

    # 1. Unauthenticated gitlab.com falls back cleanly to False (SCAR-GIT-0030)
    with mock.patch(
        "lib.forges.gitlab.read_origin_remote_url",
        return_value="git@gitlab.com:org/repo.git",
    ), mock.patch("shutil.which", return_value=None), mock.patch.dict(
        os.environ, {}, clear=True
    ):
      self.assertFalse(GitLabForgeProvider.detect("/fake/repo"))

    # 2. Third-party host (e.g. Bitbucket or unconfigured corp host) with GITLAB_TOKEN NEVER sends PRIVATE-TOKEN
    for third_party_url in (
        "https://bitbucket.org/org/repo.git",
        "https://code.corp.internal/org/team/repo.git",
    ):
      with mock.patch(
          "lib.forges.gitlab.read_origin_remote_url",
          return_value=third_party_url,
      ), mock.patch("shutil.which", return_value=None), mock.patch.dict(
          os.environ, {"GITLAB_TOKEN": "glpat-secret"}, clear=True
      ), mock.patch.object(
          GitLabClient, "probe_version"
      ) as mock_probe, mock.patch.object(
          GitLabClient, "rest_request"
      ) as mock_rest:
        self.assertFalse(GitLabForgeProvider.detect("/fake/repo"))
        mock_probe.assert_not_called()
        mock_rest.assert_not_called()

    # 3. Configured forge.host + custom tokenEnvVar probes version AND verifies project reachability
    with tempfile.TemporaryDirectory() as tmpdir:
      os.makedirs(os.path.join(tmpdir, ".workflow"), exist_ok=True)
      with open(
          os.path.join(tmpdir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {
                    "host": "code.corp.internal",
                    "tokenEnvVar": "CORP_GL_TOKEN",
                }
            },
            fh,
        )

      with mock.patch(
          "lib.forges.gitlab.read_origin_remote_url",
          return_value="https://code.corp.internal/org/team/repo.git",
      ), mock.patch("shutil.which", return_value=None), mock.patch.dict(
          os.environ, {"CORP_GL_TOKEN": "glpat-xyz"}, clear=True
      ), mock.patch.object(
          GitLabClient,
          "probe_version",
          return_value=GitLabApiResponse(
              ok=True,
              status_code=200,
              data={"version": "17.4.0", "revision": "deadbeef"},
              transport="urllib",
          ),
      ), mock.patch.object(
          GitLabClient,
          "rest_request",
          return_value=GitLabApiResponse(
              ok=True,
              status_code=200,
              data={"id": 99, "path_with_namespace": "org/team/repo"},
              transport="urllib",
          ),
      ):
        self.assertTrue(GitLabForgeProvider.detect(tmpdir))

      # Version 200 but project 404 -> False (SCAR-GIT-0030 repository-scoped check)
      with mock.patch(
          "lib.forges.gitlab.read_origin_remote_url",
          return_value="https://code.corp.internal/org/team/repo.git",
      ), mock.patch("shutil.which", return_value=None), mock.patch.dict(
          os.environ, {"CORP_GL_TOKEN": "glpat-xyz"}, clear=True
      ), mock.patch.object(
          GitLabClient,
          "probe_version",
          return_value=GitLabApiResponse(
              ok=True,
              status_code=200,
              data={"version": "17.4.0"},
              transport="urllib",
          ),
      ), mock.patch.object(
          GitLabClient,
          "rest_request",
          return_value=GitLabApiResponse(
              ok=False, status_code=404, error="Project Not Found"
          ),
      ):
        self.assertFalse(GitLabForgeProvider.detect(tmpdir))

    # 4. glab auth status + project reachability succeeds
    with mock.patch(
        "lib.forges.gitlab.read_origin_remote_url",
        return_value="git@gitlab.example.com:org/team/repo.git",
    ), mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
        GitLabClient, "check_glab_auth", return_value=True
    ), mock.patch.object(
        GitLabClient,
        "rest_request",
        return_value=GitLabApiResponse(
            ok=True, status_code=200, data={"id": 42}, transport="glab"
        ),
    ):
      self.assertTrue(GitLabForgeProvider.detect("/fake/repo"))

  def test_create_and_merge_change_request_rest_payloads(self) -> None:
    """create_change_request and merge_change_request send encoded subgroup REST payloads."""
    from unittest import mock
    from lib.forges import GitLabForgeProvider
    from lib.forges.gitlab_client import GitLabApiResponse, GitLabClient

    calls = []

    def fake_rest(method, endpoint, payload=None, params=None, timeout=15.0):
      calls.append((method, endpoint, payload))
      if method == "POST":
        return GitLabApiResponse(
            ok=True,
            status_code=201,
            data={
                "iid": 19,
                "web_url": "https://gitlab.example.com/org/sub/repo/-/merge_requests/19",
            },
            transport="urllib",
        )
      return GitLabApiResponse(
          ok=True,
          status_code=200,
          data={"iid": 19, "state": "merged"},
          transport="urllib",
      )

    client = GitLabClient(
        repo_root="/fake/repo",
        remote_url="git@gitlab.example.com:org/sub/repo.git",
        env={"GITLAB_TOKEN": "glpat-123"},
    )
    forge = GitLabForgeProvider(repo_root="/fake/repo", client=client)
    with mock.patch.object(client, "rest_request", side_effect=fake_rest):
      created = forge.create_change_request(
          title="Add caching",
          body="Six Pillars summary",
          base_branch="main",
          head_branch="feat/gl-19-cache",
          draft=True,
      )
      self.assertTrue(created["created"])
      self.assertEqual(created["mode"], "gitlab")
      self.assertEqual(created["iid"], 19)
      self.assertIn("merge_requests/19", created["url"])
      self.assertEqual(
          calls[0][1], "/api/v4/projects/org%2Fsub%2Frepo/merge_requests"
      )
      self.assertTrue(calls[0][2]["title"].startswith("Draft: "))

      merged = forge.merge_change_request(
          pr_number=19, strategy="squash", delete_branch=True
      )
      self.assertTrue(merged["merged"])
      self.assertEqual(merged["mode"], "gitlab")
      self.assertEqual(
          calls[1][1],
          "/api/v4/projects/org%2Fsub%2Frepo/merge_requests/19/merge",
      )
      self.assertEqual(
          calls[1][2],
          {"squash": True, "should_remove_source_branch": True},
      )

  def test_poll_change_request_ce_graphql_statuses_firewall_and_fallback(
      self,
  ) -> None:
    """poll_change_request covers branch firewall, detailed_merge_status, CE degradation, and REST fallback."""
    from unittest import mock
    from lib.forges import GitLabForgeProvider
    from lib.forges.gitlab_client import GitLabApiResponse, GitLabClient

    client = GitLabClient(
        repo_root="/fake/repo",
        remote_url="https://gitlab.example.com/org/team/repo.git",
        env={"GITLAB_TOKEN": "glpat-123"},
    )
    forge = GitLabForgeProvider(repo_root="/fake/repo", client=client)

    def _make_mr_gql(
        *,
        source_branch="feat/gl-7-demo",
        state="opened",
        detailed_status="mergeable",
        draft=False,
        pipeline_status="SUCCESS",
        job_status="SUCCESS",
        approved_by=None,
        discussions=None,
    ):
      return GitLabApiResponse(
          ok=True,
          status_code=200,
          data={
              "data": {
                  "project": {
                      "mergeRequest": {
                          "iid": "7",
                          "title": "Demo MR",
                          "state": state,
                          "draft": draft,
                          "webUrl": "https://gitlab.example.com/org/team/repo/-/merge_requests/7",
                          "sourceBranch": source_branch,
                          "targetBranch": "main",
                          "diffHeadSha": "abc1234",
                          "detailedMergeStatus": detailed_status,
                          "mergeableDiscussionsState": (
                              detailed_status != "discussions_not_resolved"
                          ),
                          "updatedAt": "2026-01-01T00:00:00Z",
                          "author": {"username": "alice"},
                          "approved": bool(approved_by),
                          "approvedBy": {
                              "nodes": [
                                  {"username": u} for u in (approved_by or [])
                              ]
                          },
                          "headPipeline": {
                              "status": pipeline_status,
                              "finishedAt": "2026-01-01T00:00:00Z",
                              "updatedAt": "2026-01-01T00:00:00Z",
                              "jobs": {
                                  "nodes": [
                                      {
                                          "name": "unit-tests",
                                          "status": job_status,
                                          "finishedAt": "2026-01-01T00:00:00Z",
                                      }
                                  ]
                              },
                          },
                          "discussions": {"nodes": discussions or []},
                      }
                  }
              }
          },
          transport="urllib",
      )

    # 1. Branch firewall mismatch
    with mock.patch.object(
        client,
        "graphql_request",
        return_value=_make_mr_gql(source_branch="feat/other-branch"),
    ):
      res = forge.poll_change_request(
          pr_number=7,
          ws="/fake/repo",
          quiescence_sec=0,
          max_wait_sec=1,
          expected_branch="feat/gl-7-demo",
      )
      self.assertEqual(res["ciStatus"], "ERROR")
      self.assertTrue(res["branchMismatch"])
      self.assertEqual(res["sessionStatus"], "ERROR")

    # 2. Clean mergeable MR -> READY (CE-safe query has zero EE fields)
    captured_queries = []

    def _capture_gql(query, variables=None, timeout=15.0):
      captured_queries.append(query)
      return _make_mr_gql(detailed_status="mergeable")

    with mock.patch.object(
        client, "graphql_request", side_effect=_capture_gql
    ), mock.patch.object(
        client,
        "rest_request",
        return_value=GitLabApiResponse(ok=True, status_code=200, data=[]),
    ):
      ready = forge.poll_change_request(
          pr_number=7,
          ws="/fake/repo",
          quiescence_sec=0,
          max_wait_sec=1,
          expected_branch="feat/gl-7-demo",
      )
      self.assertEqual(ready["mode"], "gitlab")
      self.assertEqual(ready["ciStatus"], "SUCCESS")
      self.assertTrue(ready["readyToLand"])
      self.assertEqual(ready["sessionStatus"], "READY")
      self.assertNotIn("approvalState", captured_queries[0])
      self.assertNotIn("codeowner", captured_queries[0].lower())

    # 3. Conflict detailed_merge_status -> REMEDIATION_REQUIRED
    with mock.patch.object(
        client,
        "graphql_request",
        return_value=_make_mr_gql(detailed_status="conflict"),
    ), mock.patch.object(
        client,
        "rest_request",
        return_value=GitLabApiResponse(ok=True, status_code=200, data=[]),
    ):
      conflict = forge.poll_change_request(
          pr_number=7,
          ws="/fake/repo",
          quiescence_sec=0,
          max_wait_sec=1,
          expected_branch="feat/gl-7-demo",
      )
      self.assertFalse(conflict["readyToLand"])
      self.assertEqual(conflict["sessionStatus"], "REMEDIATION_REQUIRED")
      self.assertEqual(conflict["mergeable"], "CONFLICTING")

    # 4. Unresolved discussions with bot + human comments (ignoring system notes)
    discussions = [
        {
            "id": "disc-1",
            "resolvable": True,
            "resolved": False,
            "notes": {
                "nodes": [
                    {
                        "id": "note-sys",
                        "body": "added 1 commit",
                        "system": True,
                        "createdAt": "2026-01-01T00:00:00Z",
                        "author": {"username": "alice", "bot": False},
                    },
                    {
                        "id": "note-bot",
                        "body": "Lint issue found",
                        "system": False,
                        "createdAt": "2026-01-01T00:00:01Z",
                        "author": {"username": "sonarcloud-bot", "bot": True},
                        "position": {"newPath": "lib/app.py", "newLine": 10},
                    },
                    {
                        "id": "note-human",
                        "body": "Please rename variable",
                        "system": False,
                        "createdAt": "2026-01-01T00:00:02Z",
                        "author": {"username": "bob", "bot": False},
                        "position": {"newPath": "lib/app.py", "newLine": 12},
                    },
                ]
            },
        }
    ]
    with mock.patch.object(
        client,
        "graphql_request",
        return_value=_make_mr_gql(
            detailed_status="discussions_not_resolved",
            discussions=discussions,
        ),
    ), mock.patch.object(
        client,
        "rest_request",
        return_value=GitLabApiResponse(ok=True, status_code=200, data=[]),
    ):
      disc_res = forge.poll_change_request(
          pr_number=7,
          ws="/fake/repo",
          quiescence_sec=0,
          max_wait_sec=1,
          expected_branch="feat/gl-7-demo",
      )
      self.assertEqual(disc_res["unresolvedBotCommentsCount"], 1)
      self.assertEqual(disc_res["humanCommentsCount"], 1)
      self.assertEqual(disc_res["unresolvedThreadsCount"], 1)
      self.assertEqual(disc_res["sessionStatus"], "REMEDIATION_REQUIRED")

    # 5. Peer review enabled + not_approved + EE 403 approval rules degrades cleanly to PARKED/WAITING_REVIEW
    with mock.patch.object(
        client,
        "graphql_request",
        return_value=_make_mr_gql(
            detailed_status="not_approved", approved_by=[]
        ),
    ), mock.patch.object(
        client,
        "rest_request",
        return_value=GitLabApiResponse(
            ok=False, status_code=403, error="403 Forbidden (EE feature)"
        ),
    ):
      waiting = forge.poll_change_request(
          pr_number=7,
          ws="/fake/repo",
          quiescence_sec=0,
          max_wait_sec=1,
          expected_branch="feat/gl-7-demo",
          enable_peer_reviews=True,
          min_approvals=1,
          enable_session_parking=True,
      )
      self.assertFalse(waiting["readyToLand"])
      self.assertEqual(waiting["sessionStatus"], "PARKED")
      self.assertTrue(waiting["parkingRecommended"])
      self.assertEqual(waiting["approvalsCount"], 0)
      self.assertEqual(waiting["requiredApprovals"], 1)

    # 6. REST v4 fallback when GraphQL returns schema/HTTP error + failed external commit status
    def _rest_fallback(method, endpoint, payload=None, params=None, timeout=15.0):
      if endpoint.endswith("/merge_requests/7"):
        return GitLabApiResponse(
            ok=True,
            status_code=200,
            data={
                "iid": 7,
                "title": "Demo MR",
                "state": "opened",
                "draft": False,
                "web_url": "https://gitlab.example.com/org/team/repo/-/merge_requests/7",
                "source_branch": "feat/gl-7-demo",
                "target_branch": "main",
                "sha": "abc1234",
                "detailed_merge_status": "mergeable",
                "blocking_discussions_resolved": True,
                "updated_at": "2026-01-01T00:00:00Z",
                "author": {"username": "alice"},
                "head_pipeline": {
                    "id": 99,
                    "status": "success",
                    "updated_at": "2026-01-01T00:00:00Z",
                },
            },
        )
      if endpoint.endswith("/pipelines/99/jobs"):
        return GitLabApiResponse(
            ok=True,
            status_code=200,
            data=[{"name": "pytest", "status": "success", "finished_at": "2026-01-01T00:00:00Z"}],
        )
      if endpoint.endswith("/commits/abc1234/statuses"):
        return GitLabApiResponse(
            ok=True,
            status_code=200,
            data=[{"name": "external-lint", "status": "failed"}],
        )
      if endpoint.endswith("/discussions"):
        return GitLabApiResponse(ok=True, status_code=200, data=[])
      return GitLabApiResponse(ok=False, status_code=404, error="Not Found")

    with mock.patch.object(
        client,
        "graphql_request",
        return_value=GitLabApiResponse(
            ok=False, status_code=404, error="GraphQL disabled"
        ),
    ), mock.patch.object(client, "rest_request", side_effect=_rest_fallback):
      rest_fail = forge.poll_change_request(
          pr_number=7,
          ws="/fake/repo",
          quiescence_sec=0,
          max_wait_sec=1,
          expected_branch="feat/gl-7-demo",
      )
      self.assertEqual(rest_fail["ciStatus"], "FAILURE")
      self.assertEqual(rest_fail["sessionStatus"], "REMEDIATION_REQUIRED")
      self.assertIn("external-lint", rest_fail["failedChecks"])


class TestGitLabTrackerProvider(unittest.TestCase):
  """Verifies GitLabTrackerProvider intake, mutex, CE-safe blockers, and CRUD (GH-312)."""

  def test_gitlab_id_scheme_and_tracker_registry(self) -> None:
    """GITLAB_ID_SCHEME is registered and handles GL-<iid>, gl- branches, and trailers."""
    from lib.trackers import (
        GITLAB_ID_SCHEME,
        list_tracker_providers,
        parse_slug_from_branch,
        parse_ticket_from_branch,
        resolve_tracker_provider,
    )

    self.assertIn("gitlab", list_tracker_providers())
    self.assertEqual(GITLAB_ID_SCHEME.canonicalize("gl-42"), "GL-42")
    self.assertIsNone(GITLAB_ID_SCHEME.canonicalize("42"))
    self.assertEqual(parse_ticket_from_branch("feat/gl-42-cache"), "GL-42")
    self.assertEqual(parse_slug_from_branch("feat/gl-42-cache"), "cache")
    self.assertEqual(
        GITLAB_ID_SCHEME.format_trailer("GL-42", auto_close=True), "Issue: #42"
    )
    self.assertEqual(
        GITLAB_ID_SCHEME.format_trailer("GL-42", auto_close=False),
        "Issue: GL-42",
    )
    self.assertTrue(
        GITLAB_ID_SCHEME.matches_commit_trailer(
            "feat(api): add cache\n\nCloses #42\n",
            ticket_id="GL-42",
            auto_close=True,
        )
    )

    tracker = resolve_tracker_provider(
        repo_root="/fake/repo",
        config={"tracker": {"provider": "auto"}},
        forge_provider="gitlab",
    )
    self.assertEqual(tracker.provider_name, "gitlab")

  def test_fetch_ticket_list_backlog_conflict_claim_create_and_close(
      self,
  ) -> None:
    """GitLabTrackerProvider fetches passive notes, sorts backlog, checks mutex, claims, creates, and closes."""
    from unittest import mock
    from lib.forges.gitlab_client import GitLabApiResponse, GitLabClient
    from lib.trackers import GitLabTrackerProvider

    client = GitLabClient(
        repo_root="/fake/repo",
        remote_url="git@gitlab.example.com:org/team/repo.git",
        env={"GITLAB_TOKEN": "glpat-123"},
    )
    tracker = GitLabTrackerProvider(repo_root="/fake/repo", client=client)
    calls = []

    def fake_rest(method, endpoint, payload=None, params=None, timeout=15.0):
      calls.append((method, endpoint, payload, params))
      if method == "GET" and endpoint.endswith("/issues/42"):
        return GitLabApiResponse(
            ok=True,
            status_code=200,
            data={
                "iid": 42,
                "title": "Add GitLab CE support",
                "description": "Implement provider",
                "state": "opened",
                "labels": ["enhancement", "in-progress"],
                "assignees": [{"username": "alice", "id": 10}],
                "web_url": "https://gitlab.example.com/org/team/repo/-/issues/42",
            },
        )
      if method == "GET" and endpoint.endswith("/issues/42/notes"):
        return GitLabApiResponse(
            ok=True,
            status_code=200,
            data=[
                {
                    "id": 1,
                    "body": "assigned to @alice",
                    "system": True,
                    "created_at": "2026-01-01T00:00:00Z",
                    "author": {"username": "alice"},
                },
                {
                    "id": 2,
                    "body": "Keep CE queries free of EE fields.",
                    "system": False,
                    "created_at": "2026-01-01T01:00:00Z",
                    "author": {"username": "bob"},
                },
            ],
        )
      if method == "GET" and endpoint.endswith("/issues"):
        return GitLabApiResponse(
            ok=True,
            status_code=200,
            data=[
                {
                    "iid": 9,
                    "title": "Unlabeled task",
                    "state": "opened",
                    "labels": ["chore"],
                    "assignees": [],
                    "web_url": "https://gitlab.example.com/org/team/repo/-/issues/9",
                },
                {
                    "iid": 3,
                    "title": "Urgent fix",
                    "state": "opened",
                    "labels": ["P0", "bug"],
                    "assignees": [],
                    "web_url": "https://gitlab.example.com/org/team/repo/-/issues/3",
                },
                {
                    "iid": 5,
                    "title": "Medium feature",
                    "state": "opened",
                    "labels": ["P2"],
                    "assignees": [],
                    "web_url": "https://gitlab.example.com/org/team/repo/-/issues/5",
                },
            ],
        )
      if method == "GET" and endpoint == "/api/v4/user":
        return GitLabApiResponse(
            ok=True, status_code=200, data={"id": 77, "username": "agent"}
        )
      if method == "PUT" and endpoint.endswith("/issues/42"):
        return GitLabApiResponse(ok=True, status_code=200, data={"iid": 42})
      if method == "POST" and endpoint.endswith("/issues/42/notes"):
        return GitLabApiResponse(ok=True, status_code=201, data={"id": 99})
      if method == "POST" and endpoint.endswith("/issues"):
        return GitLabApiResponse(
            ok=True,
            status_code=201,
            data={
                "iid": 100,
                "title": payload["title"],
                "description": payload.get("description", ""),
                "state": "opened",
                "labels": ["P1", "bug"],
                "assignees": [],
                "web_url": "https://gitlab.example.com/org/team/repo/-/issues/100",
            },
        )
      return GitLabApiResponse(ok=False, status_code=404, error="Not Found")

    with mock.patch.object(client, "rest_request", side_effect=fake_rest):
      detail = tracker.fetch_ticket("GL-42")
      self.assertIsNotNone(detail)
      assert detail is not None
      self.assertEqual(detail.ticket_id, "GL-42")
      self.assertEqual(detail.source, "gitlab")
      self.assertEqual(len(detail.comments), 1)
      self.assertEqual(detail.comments[0]["author"], "bob")

      backlog = tracker.list_backlog("OPEN")
      self.assertEqual([b.ticket_id for b in backlog], ["GL-3", "GL-5", "GL-9"])
      self.assertEqual(backlog[0].priority, "P0")

      conflict = tracker.check_remote_conflict("GL-42")
      self.assertTrue(conflict["conflict"])
      self.assertEqual(conflict["hosting_mode"], "GITLAB")
      self.assertEqual(conflict["reason"], "REMOTE_ASSIGNED_OR_IN_PROGRESS")

      claim = tracker.claim_ticket("GL-42")
      self.assertTrue(claim["claimed"])

      search = tracker.search_open("Urgent")
      self.assertEqual(len(search), 3)

      created = tracker.create_ticket(
          title="New issue", body="Details", labels=["bug"], priority="P1"
      )
      self.assertEqual(created.ticket_id, "GL-100")

      closed = tracker.close_ticket("GL-42", comment="Target 90: Workflow Complete")
      self.assertTrue(closed["closed"])
      self.assertEqual(closed["ticket_id"], "GL-42")

  def test_check_dependencies_ce_safe_links_ee_blocks_and_fallbacks(
      self,
  ) -> None:
    """check_dependencies handles CE relates_to, EE is_blocked_by, 403/404, blocked label, and Blocked by: #N."""
    from unittest import mock
    from lib.forges.gitlab_client import GitLabApiResponse, GitLabClient
    from lib.trackers import GitLabTrackerProvider

    client = GitLabClient(
        repo_root="/fake/repo",
        remote_url="https://gitlab.example.com/org/repo.git",
        env={"GITLAB_TOKEN": "glpat-123"},
    )
    tracker = GitLabTrackerProvider(repo_root="/fake/repo", client=client)

    # 1. CE relates_to only -> not blocked
    def _ce_relates(method, endpoint, **kwargs):
      if endpoint.endswith("/issues/10/links"):
        return GitLabApiResponse(
            ok=True,
            status_code=200,
            data=[{"iid": 2, "title": "Related", "state": "opened", "link_type": "relates_to"}],
        )
      return GitLabApiResponse(
          ok=True,
          status_code=200,
          data={"iid": 10, "description": "No blockers", "labels": []},
      )

    with mock.patch.object(client, "rest_request", side_effect=_ce_relates):
      res = tracker.check_dependencies("GL-10")
      self.assertFalse(res["blocked"])
      self.assertEqual(res["blocking_count"], 0)
      self.assertEqual(res["hosting_mode"], "GITLAB")

    # 2. EE is_blocked_by open issue -> blocked
    def _ee_blocked(method, endpoint, **kwargs):
      if endpoint.endswith("/issues/10/links"):
        return GitLabApiResponse(
            ok=True,
            status_code=200,
            data=[
                {"iid": 4, "title": "Base arch", "state": "opened", "link_type": "is_blocked_by"},
                {"iid": 5, "title": "Closed item", "state": "closed", "link_type": "is_blocked_by"},
            ],
        )
      return GitLabApiResponse(
          ok=True, status_code=200, data={"iid": 10, "description": "", "labels": []}
      )

    with mock.patch.object(client, "rest_request", side_effect=_ee_blocked):
      res = tracker.check_dependencies("GL-10")
      self.assertTrue(res["blocked"])
      self.assertEqual(res["blocking_count"], 1)
      self.assertEqual(res["open_blockers"][0]["number"], 4)

    # 3. HTTP 403 on /links degrades cleanly to Blocked by: #8 description convention and blocked label
    def _ce_fallback(method, endpoint, **kwargs):
      if endpoint.endswith("/issues/10/links"):
        return GitLabApiResponse(ok=False, status_code=403, error="Forbidden")
      if endpoint.endswith("/issues/10"):
        return GitLabApiResponse(
            ok=True,
            status_code=200,
            data={
                "iid": 10,
                "description": "Blocked by: #8\nWait for schema.",
                "labels": ["blocked"],
            },
        )
      if endpoint.endswith("/issues/8"):
        return GitLabApiResponse(
            ok=True,
            status_code=200,
            data={"iid": 8, "title": "Schema migration", "state": "opened"},
        )
      return GitLabApiResponse(ok=False, status_code=404, error="Not Found")

    with mock.patch.object(client, "rest_request", side_effect=_ce_fallback):
      res = tracker.check_dependencies("GL-10")
      self.assertTrue(res["blocked"])
      self.assertEqual(res["blocking_count"], 1)
      self.assertEqual(res["open_blockers"][0]["number"], 8)


class TestGitLabLifecycleSeams(unittest.TestCase):
  """Verifies commit_msg, ticket_state, terminal_title, pr_comments, and changelog for GitLab (GH-312)."""

  def test_commit_msg_parses_gitlab_hosting_mode_and_validates_trailers(
      self,
  ) -> None:
    """commit_msg recognizes HOSTING_MODE: GITLAB and enforces Closes #N vs Issue: GL-N."""
    from lib.commit_msg import (
        parse_receipt_hosting_mode,
        resolve_commit_provider_context,
        validate_commit_message,
    )

    self.assertEqual(
        parse_receipt_hosting_mode("- **HOSTING_MODE**: `GITLAB`\n"),
        "GITLAB",
    )
    self.assertEqual(
        parse_receipt_hosting_mode("HOSTING_MODE: PURE_GIT\nHOSTING_MODE: GITLAB\n"),
        "GITLAB",
    )
    self.assertIsNone(
        parse_receipt_hosting_mode('- Quote: "HOSTING_MODE: GITLAB" in prose.\n')
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      os.makedirs(os.path.join(tmpdir, ".workflow", "state"), exist_ok=True)
      with open(
          os.path.join(tmpdir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {"provider": "gitlab"},
                "tracker": {"provider": "gitlab"},
            },
            fh,
        )
      ctx = resolve_commit_provider_context(
          repo_root=tmpdir, ticket_id="GL-42"
      )
      self.assertEqual(ctx.forge_mode, "gitlab")
      self.assertEqual(ctx.tracker_mode, "gitlab")
      self.assertTrue(ctx.auto_close_allowed)

      valid_msg = (
          "feat(gitlab): add CE forge provider (closes #42)\n\n"
          "Implements GitLab CE forge and tracker adapters.\n\n"
          "Closes #42\n"
      )
      res = validate_commit_message(
          valid_msg,
          is_local=ctx.is_local,
          ticket_id=ctx.ticket_id,
          id_scheme=ctx.id_scheme,
          auto_close=ctx.auto_close_allowed,
      )
      self.assertTrue(res.valid, res.errors)

      # Pure Git forge + GitLab tracker forbids auto-close and requires Issue: GL-42
      with open(
          os.path.join(tmpdir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {"provider": "pure_git"},
                "tracker": {"provider": "gitlab"},
            },
            fh,
        )
      pg_ctx = resolve_commit_provider_context(
          repo_root=tmpdir, ticket_id="GL-42"
      )
      self.assertFalse(pg_ctx.auto_close_allowed)
      pg_msg = (
          "feat(gitlab): add CE forge provider\n\n"
          "Implements GitLab CE tracker offline.\n\n"
          "Issue: GL-42\n"
      )
      pg_res = validate_commit_message(
          pg_msg,
          is_local=pg_ctx.is_local,
          ticket_id=pg_ctx.ticket_id,
          id_scheme=pg_ctx.id_scheme,
          auto_close=pg_ctx.auto_close_allowed,
      )
      self.assertTrue(pg_res.valid, pg_res.errors)

  def test_ticket_state_supports_gitlab_iid_and_web_url(self) -> None:
    """TicketMetadata.from_dict extracts GL-<iid> even when global integer id is present (BLOCKER-2)."""
    from lib.ticket_state import TicketMetadata

    meta = TicketMetadata.from_dict({
        "id": 98765432,
        "iid": 42,
        "title": "Add GitLab CE forge",
        "web_url": "https://gitlab.example.com/org/repo/-/issues/42",
        "labels": ["enhancement"],
        "source": "gitlab",
    })
    self.assertEqual(meta.ticket_id, "GL-42")
    self.assertEqual(
        meta.url, "https://gitlab.example.com/org/repo/-/issues/42"
    )
    self.assertEqual(meta.source, "gitlab")

    # Explicit prefixed id (such as LOCAL-7) still takes precedence over iid
    prefixed = TicketMetadata.from_dict({"id": "LOCAL-7", "iid": 42})
    self.assertEqual(prefixed.ticket_id, "LOCAL-7")

  def test_terminal_title_resolves_gl_prefixed_and_bare_gitlab_branches(
      self,
  ) -> None:
    """detect_ticket_id resolves feat/gl-<iid>-slug and GitLab-configured feat/<iid>-slug to GL-<iid>."""
    from lib.terminal_title import detect_ticket_id

    self.assertEqual(detect_ticket_id(branch="feat/gl-42-cache"), "GL-42")
    self.assertEqual(detect_ticket_id(branch="feat/42-cache"), "GH-42")

    with tempfile.TemporaryDirectory() as tmpdir:
      os.makedirs(os.path.join(tmpdir, ".workflow"), exist_ok=True)
      with open(
          os.path.join(tmpdir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {"provider": "gitlab"},
                "tracker": {"provider": "gitlab"},
            },
            fh,
        )
      self.assertEqual(
          detect_ticket_id(repo_root=tmpdir, branch="feat/42-cache"),
          "GL-42",
      )

  def test_pr_comments_gate_blocks_unseen_gitlab_mr_comments(self) -> None:
    """evaluate_pre_merge_pr_comments blocks Target 80 land on unseen GitLab MR comments."""
    from lib.gates.pr_comments import evaluate_pre_merge_pr_comments

    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      res = StateReportStore(state_dir).submit(
          "bot_triage", _sample_bot_triage_payload("GITLAB")
      )
      self.assertTrue(res.ok, res.errors)

      decision = evaluate_pre_merge_pr_comments(
          state_dir=state_dir,
          workspace_dir=tmpdir,
          poll_fn=lambda **kwargs: {
              "mode": "gitlab",
              "ciStatus": "SUCCESS",
              "botComments": [],
              "humanComments": [
                  {
                      "id": "note-late-9",
                      "type": "discussion",
                      "author": "reviewer",
                      "body": "Please fix edge case before merge.",
                      "url": "https://gitlab.example.com/org/repo/-/merge_requests/12#note_9",
                  }
              ],
          },
      )
      self.assertFalse(decision.allowed)
      self.assertIsNotNone(decision.failure)
      assert decision.failure is not None
      self.assertEqual(decision.failure.code, "UNSEEN_PR_COMMENTS_BEFORE_MERGE")
      self.assertEqual(len(decision.unseen_comments), 1)

  def test_changelog_registry_supports_gitlab_tickets(self) -> None:
    """TicketTypeRegistry.default_registry includes GITLAB and validates GL-<N> bullets."""
    from lib.changelog import (
        TicketTypeRegistry,
        format_changelog_bullet,
        validate_changelog_bullet,
    )

    reg = TicketTypeRegistry.default_registry()
    self.assertIn("GITLAB", reg)
    self.assertEqual(reg.normalize("gl-42"), "GL-42")
    self.assertEqual(reg.normalize("42", ticket_type="gitlab"), "GL-42")
    bullet = format_changelog_bullet("GL-42", "Added GitLab CE forge support.")
    self.assertEqual(bullet, "- GL-42: Added GitLab CE forge support.")
    parsed = validate_changelog_bullet(bullet)
    self.assertEqual(parsed.ticket_id, "GL-42")

  def test_round1_remediation_blockers_and_apply_nbos(self) -> None:
    """Verifies BLOCKER-3 fail-closed detailedMergeStatus and Apply NBOs 1, 2, 3, 4, 5, and 7."""
    import urllib.request
    from unittest import mock
    from lib.forges import GitLabForgeProvider
    from lib.forges.gitlab_client import (
        GitLabApiResponse,
        GitLabClient,
        _SameOriginAuthRedirectHandler,
    )
    from lib.gates.pr_comments import evaluate_pre_merge_pr_comments
    from lib.guards.git_safety import classify_git_tokens
    from lib.trackers import GitLabTrackerProvider

    # BLOCKER-3 + NBO-5: fail-closed detailedMergeStatus transitions and reviewDecision consistency
    client = GitLabClient(
        repo_root="/fake/repo",
        remote_url="https://gitlab.example.com/org/team/repo.git",
        env={"GITLAB_TOKEN": "glpat-123"},
    )
    forge = GitLabForgeProvider(repo_root="/fake/repo", client=client)

    def _gql_for(detailed_status, job_status="SUCCESS", approved=False, approved_by=None):
      return GitLabApiResponse(
          ok=True,
          status_code=200,
          data={
              "data": {
                  "project": {
                      "mergeRequest": {
                          "iid": "9",
                          "title": "Status test MR",
                          "state": "opened",
                          "draft": False,
                          "webUrl": "https://gitlab.example.com/org/team/repo/-/merge_requests/9",
                          "sourceBranch": "feat/gl-9-status",
                          "targetBranch": "main",
                          "diffHeadSha": "def5678",
                          "detailedMergeStatus": detailed_status,
                          "mergeableDiscussionsState": True,
                          "updatedAt": "2026-01-01T00:00:00Z",
                          "author": {"username": "alice"},
                          "approved": approved,
                          "approvedBy": {
                              "nodes": [{"username": u} for u in (approved_by or [])]
                          },
                          "headPipeline": {
                              "status": "SUCCESS",
                              "finishedAt": "2026-01-01T00:00:00Z",
                              "updatedAt": "2026-01-01T00:00:00Z",
                              "jobs": {
                                  "nodes": [
                                      {
                                          "name": "manual-job",
                                          "status": job_status,
                                          "finishedAt": "2026-01-01T00:00:00Z",
                                      }
                                  ]
                              },
                          },
                          "discussions": {"nodes": []},
                      }
                  }
              }
          },
          transport="urllib",
      )

    with mock.patch.object(
        client,
        "rest_request",
        return_value=GitLabApiResponse(ok=True, status_code=200, data=[]),
    ):
      for transient_status in ("checking", "unchecked", "preparing"):
        with mock.patch.object(
            client, "graphql_request", return_value=_gql_for(transient_status)
        ):
          res = forge.poll_change_request(
              pr_number=9,
              ws="/fake/repo",
              quiescence_sec=0,
              max_wait_sec=1,
              expected_branch="feat/gl-9-status",
          )
          self.assertFalse(res["readyToLand"], transient_status)
          self.assertEqual(res["ciStatus"], "PENDING", transient_status)

      with mock.patch.object(
          client,
          "graphql_request",
          return_value=_gql_for("ci_must_pass", job_status="MANUAL"),
      ):
        ci_must = forge.poll_change_request(
            pr_number=9,
            ws="/fake/repo",
            quiescence_sec=0,
            max_wait_sec=1,
            expected_branch="feat/gl-9-status",
        )
        self.assertFalse(ci_must["readyToLand"])
        self.assertEqual(ci_must["ciStatus"], "PENDING")

      for blocked_status in ("blocked_status", "broken_status", "requested_changes"):
        with mock.patch.object(
            client, "graphql_request", return_value=_gql_for(blocked_status)
        ):
          blk = forge.poll_change_request(
              pr_number=9,
              ws="/fake/repo",
              quiescence_sec=0,
              max_wait_sec=1,
              expected_branch="feat/gl-9-status",
          )
          self.assertFalse(blk["readyToLand"], blocked_status)
          self.assertEqual(blk["sessionStatus"], "REMEDIATION_REQUIRED", blocked_status)

      # not_approved even when enable_peer_reviews=False must NOT report readyToLand=True
      with mock.patch.object(
          client, "graphql_request", return_value=_gql_for("not_approved")
      ):
        na = forge.poll_change_request(
            pr_number=9,
            ws="/fake/repo",
            quiescence_sec=0,
            max_wait_sec=1,
            expected_branch="feat/gl-9-status",
            enable_peer_reviews=False,
        )
        self.assertFalse(na["readyToLand"])
        self.assertEqual(na["sessionStatus"], "WAITING_REVIEW")

      # NBO-5: approved=True with 1 approval and min_approvals=2 must NOT set reviewDecision=APPROVED
      with mock.patch.object(
          client,
          "graphql_request",
          return_value=_gql_for("mergeable", approved=True, approved_by=["bob"]),
      ):
        under_min = forge.poll_change_request(
            pr_number=9,
            ws="/fake/repo",
            quiescence_sec=0,
            max_wait_sec=1,
            expected_branch="feat/gl-9-status",
            enable_peer_reviews=True,
            min_approvals=2,
        )
        self.assertFalse(under_min["readyToLand"])
        self.assertEqual(under_min["reviewDecision"], "REVIEW_REQUIRED")

    # NBO-1: glab mr accept alias gated across git_safety, turn_boundary, default_config, and opencode
    accept_verdict = classify_git_tokens(["glab", "mr", "accept", "12", "--squash"])
    self.assertEqual(accept_verdict.decision, "force_ask")
    self.assertEqual(accept_verdict.rule, "forge_merge")
    self.assertTrue(
        is_denied_gated_git_pause_bundle(
            "make -f .workflow/state/Makefile ready-to-land && glab mr accept 12",
            [{"nextTarget": "T75"}],
        )
    )
    disk_defaults = load_default_config(plugin_root=REPO_ROOT)
    self.assertIn("glab mr accept", disk_defaults["targets"]["T75"]["gatedCommands"])
    self.assertIn(
        {"action": "shell", "resource": "glab mr accept *", "effect": "ask"},
        OPENCODE_GATED_SHELL_PERMISSIONS,
    )

    # NBO-2: malformed non-numeric ticket ID fails closed without REST call
    tracker = GitLabTrackerProvider(repo_root="/fake/repo", client=client)
    with mock.patch.object(client, "rest_request") as mock_rest:
      self.assertIsNone(tracker.fetch_ticket("../../admin"))
      mock_rest.assert_not_called()

    # NBO-3: malformed redirect port strips auth headers without raising ValueError
    handler = _SameOriginAuthRedirectHandler()
    orig_req = urllib.request.Request(
        "https://gitlab.example.com/api/v4/version",
        headers={"PRIVATE-TOKEN": "glpat-secret", "Authorization": "Bearer glpat-secret"},
    )
    bad_port_req = handler.redirect_request(
        orig_req, None, 302, "Found", {}, "https://gitlab.example.com:99999/steal"
    )
    self.assertIsNotNone(bad_port_req)
    assert bad_port_req is not None
    self.assertIsNone(bad_port_req.get_header("Private-token"))
    self.assertIsNone(bad_port_req.get_header("Authorization"))

    # NBO-4: Target 80 probe failure wording uses GitLab diagnostics in GITLAB mode
    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      StateReportStore(state_dir).submit(
          "bot_triage", _sample_bot_triage_payload("GITLAB")
      )
      dec = evaluate_pre_merge_pr_comments(
          state_dir=state_dir,
          workspace_dir=tmpdir,
          poll_fn=lambda **kwargs: {
              "mode": "gitlab_error",
              "ciStatus": "ERROR",
              "message": "connection refused",
          },
      )
      self.assertFalse(dec.allowed)
      assert dec.failure is not None
      self.assertIn("GitLab", dec.failure.rejected)
      self.assertIn("glab auth status", dec.failure.reflex)
      self.assertNotIn("gh auth status", dec.failure.reflex)

    # NBO-7: glab mr create with draft=True passes --draft without prepending 'Draft: ' to --title
    glab_client = GitLabClient(
        repo_root="/fake/repo",
        remote_url="git@gitlab.example.com:org/repo.git",
        env={},
    )
    glab_forge = GitLabForgeProvider(repo_root="/fake/repo", client=glab_client)
    with mock.patch("shutil.which", return_value="/usr/bin/glab"), mock.patch(
        "subprocess.run",
        return_value=mock.MagicMock(
            returncode=0,
            stdout="https://gitlab.example.com/org/repo/-/merge_requests/22\n",
            stderr="",
        ),
    ) as mock_run:
      res = glab_forge.create_change_request(
          title="Add feature",
          body="Details",
          base_branch="main",
          head_branch="feat/gl-22-feat",
          draft=True,
      )
      self.assertTrue(res["created"])
      cmd = mock_run.call_args.args[0]
      self.assertIn("--draft", cmd)
      title_idx = cmd.index("--title")
      self.assertEqual(cmd[title_idx + 1], "Add feature")

  def test_round2_remediation_blocker1_nbo1_and_nbo2(self) -> None:
    """Verifies Round 2 BLOCKER-1 token-free glab detect, NBO-1 WorkspaceMutex config, and NBO-2 regex fullmatch."""
    from unittest import mock
    from lib.forges import GitLabForgeProvider
    from lib.forges.gitlab_client import GitLabClient
    from lib.trackers.gitlab import _ISSUE_IID_RE, _extract_issue_iid
    from lib.workspace_mutex import WorkspaceMutex

    # BLOCKER-1: GITLAB_TOKEN set in env + unconfigured self-hosted host + glab authenticated
    captured_envs = []

    def fake_glab_subp(cmd, **kwargs):
      captured_envs.append((cmd, kwargs.get("env")))
      if cmd[:3] == ["glab", "auth", "status"]:
        return mock.MagicMock(returncode=0, stdout="Logged in\n", stderr="")
      if cmd[:2] == ["glab", "api"]:
        return mock.MagicMock(
            returncode=0,
            stdout=json.dumps({"id": 42, "path_with_namespace": "org/team/repo"}),
            stderr="",
        )
      return mock.MagicMock(returncode=1, stdout="", stderr="unexpected")

    with mock.patch(
        "lib.forges.gitlab.read_origin_remote_url",
        return_value="https://code.corp.internal/org/team/repo.git",
    ), mock.patch("shutil.which", return_value="/usr/bin/glab"), mock.patch.dict(
        os.environ,
        {
            "PATH": os.environ.get("PATH", ""),
            "GITLAB_TOKEN": "glpat-gitlab-com-secret",
            "GL_TOKEN": "glpat-alias-secret",
        },
        clear=True,
    ), mock.patch.object(
        GitLabClient, "_urllib_json_request"
    ) as mock_urllib, mock.patch(
        "subprocess.run", side_effect=fake_glab_subp
    ):
      detected = GitLabForgeProvider.detect("/fake/repo")
      self.assertTrue(detected)
      mock_urllib.assert_not_called()
      self.assertEqual(len(captured_envs), 2)
      for cmd, subp_env in captured_envs:
        self.assertIsNotNone(subp_env, f"Expected sanitized env for {cmd}")
        assert subp_env is not None
        self.assertNotIn("GITLAB_TOKEN", subp_env)
        self.assertNotIn("GL_TOKEN", subp_env)
      self.assertEqual(captured_envs[0][0][:3], ["glab", "auth", "status"])
      self.assertEqual(captured_envs[1][0][:2], ["glab", "api"])

    # NBO-1: WorkspaceMutex._resolve_tracker preserves workspace tracker config for GITLAB
    with tempfile.TemporaryDirectory() as tmpdir:
      os.makedirs(os.path.join(tmpdir, ".workflow"), exist_ok=True)
      with open(
          os.path.join(tmpdir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "tracker": {
                    "provider": "auto",
                    "baseUrl": "https://gitlab.corp.internal",
                    "project": "org/team/repo",
                    "tokenEnvVar": "CORP_TRACKER_TOKEN",
                    "enableRemoteClaims": True,
                }
            },
            fh,
        )
      mutex = WorkspaceMutex(repo_root=tmpdir)
      resolved = mutex._resolve_tracker(
          ticket_id="GL-42", hosting_mode="GITLAB"
      )
      self.assertIsNotNone(resolved)
      assert resolved is not None
      self.assertEqual(resolved.provider_name, "gitlab")
      self.assertEqual(
          resolved.config.get("baseUrl"), "https://gitlab.corp.internal"
      )
      self.assertEqual(resolved.config.get("project"), "org/team/repo")
      self.assertEqual(
          resolved.config.get("tokenEnvVar"), "CORP_TRACKER_TOKEN"
      )
      self.assertTrue(resolved.config.get("enableRemoteClaims"))

    # NBO-2: _ISSUE_IID_RE uses \A...\Z fullmatch (SCAR-LANG-PYTHON-REGEX-0001)
    self.assertIsNone(_ISSUE_IID_RE.fullmatch("42\n"))
    self.assertIsNone(_ISSUE_IID_RE.match("42\n"))
    self.assertEqual(_extract_issue_iid("GL-42"), "42")
    self.assertEqual(_extract_issue_iid("#42"), "42")
    self.assertEqual(_extract_issue_iid("42"), "42")
    self.assertEqual(_extract_issue_iid("not-an-id"), "")

  def test_round3_nbo1_self_hosted_pr_comments_and_nbo2_regex_anchors(
      self,
  ) -> None:
    """Verifies Round 3 NBO-1 (self-hosted GitLab Target 80 probe) and NBO-2 (\\A...\\Z fullmatch regexes)."""
    from unittest import mock
    from lib.changelog import GitLabTicketStrategy
    from lib.forges import GitLabForgeProvider
    from lib.forges.gitlab_client import _SCP_REMOTE_RE
    from lib.gates.pr_comments import evaluate_pre_merge_pr_comments

    # NBO-1: unconfigured self-hosted GitLab remote (non-'gitlab' hostname) runs live Target 80 probe
    with tempfile.TemporaryDirectory() as tmpdir:
      state_dir = os.path.join(tmpdir, ".workflow", "state")
      StateReportStore(state_dir).submit(
          "bot_triage", _sample_bot_triage_payload("GITLAB")
      )
      with mock.patch(
          "lib.gates.pr_comments._read_origin_remote_url",
          return_value="https://code.corp.internal/org/team/repo.git",
      ), mock.patch.object(
          GitLabForgeProvider,
          "poll_change_request",
          return_value={
              "mode": "gitlab",
              "ciStatus": "SUCCESS",
              "botComments": [],
              "humanComments": [
                  {
                      "id": "note-selfhosted-1",
                      "type": "discussion",
                      "author": "reviewer",
                      "body": "Please double-check timeout.",
                      "url": "https://code.corp.internal/org/team/repo/-/merge_requests/12#note_1",
                  }
              ],
          },
      ) as mock_poll:
        decision = evaluate_pre_merge_pr_comments(
            state_dir=state_dir,
            workspace_dir=tmpdir,
        )
        self.assertFalse(decision.allowed)
        mock_poll.assert_called_once()
        assert decision.failure is not None
        self.assertEqual(
            decision.failure.code, "UNSEEN_PR_COMMENTS_BEFORE_MERGE"
        )

      # Local file:// remote still skips probe safely
      with mock.patch(
          "lib.gates.pr_comments._read_origin_remote_url",
          return_value="file:///var/repos/local.git",
      ), mock.patch.object(
          GitLabForgeProvider, "poll_change_request"
      ) as mock_local_poll:
        local_dec = evaluate_pre_merge_pr_comments(
            state_dir=state_dir,
            workspace_dir=tmpdir,
        )
        self.assertTrue(local_dec.allowed)
        mock_local_poll.assert_not_called()

    # NBO-2: _SCP_REMOTE_RE and GitLabTicketStrategy._EXPLICIT_RE reject trailing newlines via \A...\Z
    self.assertIsNone(
        _SCP_REMOTE_RE.fullmatch("git@gitlab.example.com:org/repo.git\n")
    )
    self.assertIsNone(
        _SCP_REMOTE_RE.match("git@gitlab.example.com:org/repo.git\n")
    )
    self.assertIsNone(GitLabTicketStrategy._EXPLICIT_RE.fullmatch("GL-42\n"))
    self.assertIsNone(GitLabTicketStrategy._EXPLICIT_RE.match("GL-42\n"))
    self.assertEqual(GitLabTicketStrategy().normalize("GL-42"), "GL-42")


if __name__ == "__main__":
  unittest.main()

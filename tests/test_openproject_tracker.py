#!/usr/bin/env python3
"""Hermetic unit, loopback, and opt-in integration tests for OpenProject tracker (GH-305).

Covers three testing tiers under SCAR-TEST-0008 and SCAR-TEST-0011:
- Tier 1A: Pure in-memory unit tests (zero sockets) for config ``tracker.options``,
  reusable ``TrackerHttpClient``, ``OpenProjectTrackerProvider``, DAG gates,
  changelog strategy, and ``TrackerScript`` CLI.
- Tier 1B: Ephemeral loopback ``ThreadingHTTPServer`` on ``("127.0.0.1", 0)``
  exercising real ``urllib.request`` Basic Auth, HAL+JSON filters, pagination,
  ``lockVersion`` HTTP 409 conflicts, and end-to-end ``check-intake`` /
  ``WorkspaceMutex`` / ``TrackerScript`` flows under 100 ms.
- Tier 2: Opt-in live integration tests gated by
  ``MAKEFLOW_RUN_OPENPROJECT_INTEGRATION=1``, ``OPENPROJECT_BASE_URL``, and
  ``OPENPROJECT_API_TOKEN`` (skipped by default during ``make test``).
"""

import base64
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.config import (
    DEFAULT_WORKFLOW_CONFIG,
    PathContext,
    WorkflowConfigLoader,
    load_default_config,
)


class TestTrackerOptionsConfig(unittest.TestCase):
  """Verifies extensible tracker.options config defaults, normalization, and cascade (GH-305)."""

  def test_default_configs_declare_empty_tracker_options(self) -> None:
    """DEFAULT_WORKFLOW_CONFIG, default_config.json, and config.json.example declare tracker.options={}."""
    disk_defaults = load_default_config(plugin_root=REPO_ROOT)
    with open(
        os.path.join(REPO_ROOT, ".workflow", "config.json.example"),
        "r",
        encoding="utf-8",
    ) as fh:
      example_defaults = json.load(fh)

    for cfg in (DEFAULT_WORKFLOW_CONFIG, disk_defaults, example_defaults):
      self.assertIn("options", cfg["tracker"])
      clean_opts = {
          k: v
          for k, v in cfg["tracker"]["options"].items()
          if not k.startswith("$comment")
      }
      self.assertEqual(clean_opts, {})

  def test_tracker_options_normalizes_and_cascades_across_layers(self) -> None:
    """tracker.options strips whitespace, drops comments and invalid entries, and deep-merges global -> project."""
    with tempfile.TemporaryDirectory() as tmpdir:
      ws_dir = os.path.join(tmpdir, "repo")
      fake_home = os.path.join(tmpdir, "home")
      os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)
      global_cfg_dir = os.path.join(
          fake_home, ".gemini", "antigravity-cli", "plugin_data", "makeflow"
      )
      os.makedirs(global_cfg_dir, exist_ok=True)

      with open(
          os.path.join(global_cfg_dir, "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "tracker": {
                    "provider": "openproject",
                    "baseUrl": "https://op.example.com",
                    "options": {
                        "inProgressStatus": " In progress ",
                        "closedStatus": "Closed",
                        "defaultType": "Task",
                        "$comment_note": "ignored",
                    },
                }
            },
            fh,
        )

      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "tracker": {
                    "project": "demo-project",
                    "options": {
                        "closedStatus": " Done ",
                        "pageSize": 50,
                        "strictSsl": True,
                        "badList": [1, 2],
                        "badNone": None,
                        "   ": "ignored",
                    },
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
      self.assertEqual(resolved["tracker"]["provider"], "openproject")
      self.assertEqual(resolved["tracker"]["baseUrl"], "https://op.example.com")
      self.assertEqual(resolved["tracker"]["project"], "demo-project")
      self.assertEqual(
          resolved["tracker"]["options"],
          {
              "inProgressStatus": "In progress",
              "closedStatus": "Done",
              "defaultType": "Task",
              "pageSize": 50,
              "strictSsl": True,
          },
      )

  def test_malformed_tracker_options_falls_back_to_empty_dict(self) -> None:
    """Non-dict tracker.options values normalize safely to an empty dict."""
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
        json.dump({"tracker": {"provider": "openproject", "options": ["bad"]}}, fh)

      ctx = PathContext(
          workspace_dir=ws_dir,
          home_dir=fake_home,
          plugin_root=REPO_ROOT,
      )
      resolved = WorkflowConfigLoader(context=ctx, env={}).resolve_workflow_config()
      self.assertEqual(resolved["tracker"]["options"], {})


class TestTrackerHttpClient(unittest.TestCase):
  """Verifies reusable stdlib TrackerHttpClient URL, redirect, auth, and redaction safety (GH-305)."""

  def test_build_tracker_api_url_preserves_subpath_and_blocks_origin_override(
      self,
  ) -> None:
    """build_tracker_api_url preserves base subpath prefixes and rejects scheme or host overrides (SCAR-LANG-PYTHON-WIRE-0002)."""
    from lib.trackers.http_client import build_tracker_api_url

    self.assertEqual(
        build_tracker_api_url(
            "https://pm.example.com/openproject", "/api/v3/work_packages/42"
        ),
        "https://pm.example.com/openproject/api/v3/work_packages/42",
    )
    self.assertEqual(
        build_tracker_api_url(
            "https://pm.example.com/openproject/", "api/v3/users/me"
        ),
        "https://pm.example.com/openproject/api/v3/users/me",
    )

    for bad_base in (
        "",
        "file:///etc/passwd",
        "ftp://pm.example.com",
        "javascript:alert(1)",
        "pm.example.com",
    ):
      with self.assertRaises(ValueError):
        build_tracker_api_url(bad_base, "/api/v3/work_packages/1")

    for bad_ep in (
        "",
        "https://evil.example.com/api/v3/work_packages/1",
        "//evil.example.com/api/v3/work_packages/1",
    ):
      with self.assertRaises(ValueError):
        build_tracker_api_url("https://pm.example.com", bad_ep)

  def test_same_origin_redirect_handler_preserves_and_strips_auth(self) -> None:
    """Redirect handler keeps Authorization on exact same-origin hops and strips on cross-origin or downgrade (SCAR-AUTH-0002)."""
    from lib.trackers.http_client import _SameOriginAuthRedirectHandler

    handler = _SameOriginAuthRedirectHandler()
    orig_req = urllib.request.Request(
        "https://pm.example.com/api/v3/work_packages/1",
        headers={"Authorization": "Basic dGVzdA=="},
        method="GET",
    )
    same_origin = handler.redirect_request(
        orig_req,
        None,
        302,
        "Found",
        {},
        "https://pm.example.com/api/v3/work_packages/1/",
    )
    self.assertIsNotNone(same_origin)
    self.assertEqual(same_origin.get_header("Authorization"), "Basic dGVzdA==")

    cross_origin = handler.redirect_request(
        orig_req,
        None,
        302,
        "Found",
        {},
        "https://evil.example.com/steal",
    )
    self.assertIsNotNone(cross_origin)
    self.assertIsNone(cross_origin.get_header("Authorization"))

    downgrade = handler.redirect_request(
        orig_req,
        None,
        302,
        "Found",
        {},
        "http://pm.example.com/api/v3/work_packages/1",
    )
    self.assertIsNotNone(downgrade)
    self.assertIsNone(downgrade.get_header("Authorization"))

  def test_request_json_encodes_basic_auth_and_redacts_secrets_on_error(
      self,
  ) -> None:
    """TrackerHttpClient sends Basic apikey:<token>, validates finite timeout, and redacts secrets in error strings."""
    from lib.trackers.http_client import HttpApiResponse, TrackerHttpClient

    captured = {}

    def fake_transport(method, url, headers, body_bytes, timeout):
      captured["method"] = method
      captured["url"] = url
      captured["headers"] = dict(headers)
      captured["body_bytes"] = body_bytes
      captured["timeout"] = timeout
      return HttpApiResponse(ok=True, status_code=200, data={"id": 42})

    secret = "super-secret-op-token-999"
    client = TrackerHttpClient(
        base_url="https://pm.example.com/op",
        basic_auth=("apikey", secret),
        transport=fake_transport,
    )
    resp = client.request_json(
        "GET",
        "/api/v3/work_packages/42",
        params={"pageSize": 50},
        timeout=12.0,
    )
    self.assertTrue(resp.ok)
    self.assertEqual(resp.status_code, 200)
    self.assertEqual(resp.data, {"id": 42})
    self.assertEqual(
        captured["url"],
        "https://pm.example.com/op/api/v3/work_packages/42?pageSize=50",
    )
    expected_b64 = base64.b64encode(f"apikey:{secret}".encode("utf-8")).decode(
        "ascii"
    )
    self.assertEqual(
        captured["headers"]["Authorization"], f"Basic {expected_b64}"
    )
    self.assertEqual(captured["timeout"], 12.0)

    def leaky_transport(method, url, headers, body_bytes, timeout):
      return HttpApiResponse(
          ok=False,
          status_code=401,
          error=f"Auth failed for token={secret} header=Basic {expected_b64}",
      )

    leaky_client = TrackerHttpClient(
        base_url="https://pm.example.com",
        basic_auth=("apikey", secret),
        transport=leaky_transport,
    )
    err_resp = leaky_client.request_json("GET", "/api/v3/users/me")
    self.assertFalse(err_resp.ok)
    self.assertEqual(err_resp.status_code, 401)
    self.assertNotIn(secret, err_resp.error)
    self.assertNotIn(expected_b64, err_resp.error)
    self.assertIn("[REDACTED]", err_resp.error)

    bad_timeout_resp = client.request_json(
        "GET", "/api/v3/users/me", timeout=0.0
    )
    self.assertFalse(bad_timeout_resp.ok)
    self.assertEqual(bad_timeout_resp.status_code, 0)
    self.assertIn("timeout", bad_timeout_resp.error.lower())

    nan_resp = client.request_json(
        "POST", "/api/v3/work_packages", payload={"bad": float("nan")}
    )
    self.assertFalse(nan_resp.ok)
    self.assertEqual(nan_resp.status_code, 0)


def _op_wp(
    wp_id: int,
    subject: str,
    *,
    description: str = "",
    lock_version: int = 1,
    status_id: int = 1,
    status_title: str = "New",
    status_closed: bool = False,
    priority_title: str = "Normal",
    assignee_href: str = "",
    assignee_title: str = "",
    type_title: str = "Task",
    embed_status: bool = True,
) -> dict:
  """Builds a realistic OpenProject HAL+JSON work package fixture."""
  links = {
      "self": {"href": f"/api/v3/work_packages/{wp_id}", "title": subject},
      "status": {"href": f"/api/v3/statuses/{status_id}", "title": status_title},
      "priority": {"href": "/api/v3/priorities/8", "title": priority_title},
      "type": {"href": "/api/v3/types/1", "title": type_title},
      "assignee": (
          {"href": assignee_href, "title": assignee_title}
          if assignee_href
          else {"href": None}
      ),
  }
  payload = {
      "_type": "WorkPackage",
      "id": wp_id,
      "lockVersion": lock_version,
      "subject": subject,
      "description": {"format": "markdown", "raw": description},
      "_links": links,
  }
  if embed_status:
    payload["_embedded"] = {
        "status": {
            "_type": "Status",
            "id": status_id,
            "name": status_title,
            "isClosed": status_closed,
        }
    }
  return payload


class TestOpenProjectReadAndChecks(unittest.TestCase):
  """Verifies OpenProject ID scheme, fetch, pagination, backlog, conflicts, and blockers (GH-305)."""

  def test_openproject_scheme_and_registry_auto_registration(self) -> None:
    """OpenProjectTrackerProvider registers OP-<N>, op- branch prefix, and Ticket trailer."""
    from lib.trackers import (
        OPENPROJECT_ID_SCHEME,
        OpenProjectTrackerProvider,
        canonicalize_registered_ticket_id,
        parse_slug_from_branch,
        parse_ticket_from_branch,
        resolve_tracker_provider,
    )

    self.assertEqual(OPENPROJECT_ID_SCHEME.provider_name, "openproject")
    self.assertEqual(OPENPROJECT_ID_SCHEME.prefix, "OP-")
    self.assertEqual(OPENPROJECT_ID_SCHEME.branch_prefix, "op-")
    self.assertEqual(OPENPROJECT_ID_SCHEME.trailer_key, "Ticket")
    self.assertFalse(OPENPROJECT_ID_SCHEME.uses_hash_ref)
    self.assertEqual(canonicalize_registered_ticket_id("op-42"), "OP-42")
    self.assertEqual(parse_ticket_from_branch("feat/op-42-sync-api"), "OP-42")
    self.assertEqual(parse_slug_from_branch("fix/op-42-sync-api"), "sync-api")
    self.assertEqual(
        OPENPROJECT_ID_SCHEME.format_trailer("OP-42", auto_close=False),
        "Ticket: OP-42",
    )

    provider = resolve_tracker_provider(
        config={
            "tracker": {
                "provider": "openproject",
                "baseUrl": "https://pm.example.com",
                "project": "demo",
            }
        }
    )
    self.assertIsInstance(provider, OpenProjectTrackerProvider)

  def test_fetch_ticket_paginates_activity_comments_as_passive_data(
      self,
  ) -> None:
    """fetch_ticket collects paginated Activity::Comment entries and skips system activities."""
    from lib.trackers.http_client import HttpApiResponse, TrackerHttpClient
    from lib.trackers.openproject import OpenProjectTrackerProvider

    calls = []

    def transport(method, url, headers, body_bytes, timeout):
      calls.append((method, url))
      if url.endswith("/api/v3/work_packages/42"):
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data=_op_wp(
                42,
                "Implement HAL parser",
                description="Parse HAL+JSON responses safely.",
                assignee_href="/api/v3/users/7",
                assignee_title="Alice",
                type_title="Feature",
            ),
        )
      if "/api/v3/work_packages/42/activities" in url and "offset=1" in url:
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={
                "_type": "Collection",
                "total": 3,
                "count": 2,
                "pageSize": 2,
                "offset": 1,
                "_embedded": {
                    "elements": [
                        {
                            "_type": "Activity",
                            "id": 1,
                            "comment": {"raw": ""},
                            "createdAt": "2026-12-01T10:00:00Z",
                            "_links": {"user": {"title": "System"}},
                        },
                        {
                            "_type": "Activity::Comment",
                            "id": 2,
                            "comment": {"raw": "First human comment"},
                            "createdAt": "2026-12-01T11:00:00Z",
                            "_links": {"user": {"title": "Alice"}},
                        },
                    ]
                },
            },
        )
      if "/api/v3/work_packages/42/activities" in url and "offset=2" in url:
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={
                "_type": "Collection",
                "total": 3,
                "count": 1,
                "pageSize": 2,
                "offset": 2,
                "_embedded": {
                    "elements": [
                        {
                            "_type": "Activity::Comment",
                            "id": 3,
                            "comment": {"raw": "Second page comment"},
                            "createdAt": "2026-12-02T12:00:00Z",
                            "_links": {"user": {"title": "Bob"}},
                        }
                    ]
                },
            },
        )
      return HttpApiResponse(ok=False, status_code=404, error="Not found")

    client = TrackerHttpClient(
        base_url="https://pm.example.com/op",
        basic_auth=("apikey", "tok"),
        transport=transport,
    )
    provider = OpenProjectTrackerProvider(
        config={
            "baseUrl": "https://pm.example.com/op",
            "project": "demo",
            "options": {"pageSize": 2},
        },
        http_client=client,
    )
    detail = provider.fetch_ticket("op-42")
    self.assertIsNotNone(detail)
    self.assertEqual(detail.ticket_id, "OP-42")
    self.assertEqual(detail.title, "Implement HAL parser")
    self.assertEqual(detail.body, "Parse HAL+JSON responses safely.")
    self.assertEqual(detail.status, "OPEN")
    self.assertEqual(detail.assignees, ("Alice",))
    self.assertEqual(detail.url, "https://pm.example.com/op/work_packages/42")
    self.assertEqual(detail.source, "openproject")
    self.assertEqual(len(detail.comments), 2)
    self.assertEqual(detail.comments[0]["author"], "Alice")
    self.assertEqual(detail.comments[0]["body"], "First human comment")
    self.assertEqual(detail.comments[1]["body"], "Second page comment")
    self.assertIsNone(provider.fetch_ticket("OP-999"))

  def test_list_backlog_filters_and_sorts_by_priority_and_search_open(
      self,
  ) -> None:
    """list_backlog applies OpenProject status filters, paginates, and sorts Immediate > High > Normal > Low."""
    import urllib.parse
    from lib.trackers.http_client import HttpApiResponse, TrackerHttpClient
    from lib.trackers.openproject import OpenProjectTrackerProvider

    seen_filters = []

    def transport(method, url, headers, body_bytes, timeout):
      parsed = urllib.parse.urlparse(url)
      qs = urllib.parse.parse_qs(parsed.query)
      if "filters" in qs:
        seen_filters.append(json.loads(qs["filters"][0]))
      offset = int(qs.get("offset", ["1"])[0])
      if offset == 1:
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={
                "_type": "Collection",
                "total": 3,
                "count": 2,
                "pageSize": 2,
                "offset": 1,
                "_embedded": {
                    "elements": [
                        _op_wp(20, "Low task", priority_title="Low"),
                        _op_wp(15, "Urgent bug", priority_title="Immediate"),
                    ]
                },
            },
        )
      return HttpApiResponse(
          ok=True,
          status_code=200,
          data={
              "_type": "Collection",
              "total": 3,
              "count": 1,
              "pageSize": 2,
              "offset": 2,
              "_embedded": {
                  "elements": [
                      _op_wp(18, "High task", priority_title="High"),
                  ]
              },
          },
      )

    client = TrackerHttpClient(
        base_url="https://pm.example.com",
        basic_auth=("apikey", "tok"),
        transport=transport,
    )
    provider = OpenProjectTrackerProvider(
        config={
            "baseUrl": "https://pm.example.com",
            "project": "demo-proj",
            "options": {"pageSize": 2},
        },
        http_client=client,
    )
    items = provider.list_backlog(status="OPEN")
    self.assertEqual([i.ticket_id for i in items], ["OP-15", "OP-18", "OP-20"])
    self.assertEqual([i.priority for i in items], ["P0", "P1", "P3"])
    self.assertEqual(seen_filters[0], [{"status": {"operator": "o", "values": []}}])

    matches = provider.search_open("Urgent")
    self.assertEqual([m.ticket_id for m in matches], ["OP-15"])

  def test_check_remote_conflict_detects_assignee_and_in_progress_status(
      self,
  ) -> None:
    """check_remote_conflict flags assigned or inProgressStatus work packages and populates last_raw_issue."""
    from lib.trackers.http_client import HttpApiResponse, TrackerHttpClient
    from lib.trackers.openproject import OpenProjectTrackerProvider

    responses = {
        "/api/v3/work_packages/1": _op_wp(
            1, "Free item", status_id=1, status_title="New"
        ),
        "/api/v3/work_packages/2": _op_wp(
            2,
            "Assigned item",
            assignee_href="/api/v3/users/9",
            assignee_title="Bob",
        ),
        "/api/v3/work_packages/3": _op_wp(
            3, "In progress item", status_id=7, status_title="In Progress"
        ),
    }

    def transport(method, url, headers, body_bytes, timeout):
      for suffix, payload in responses.items():
        if url.endswith(suffix):
          return HttpApiResponse(ok=True, status_code=200, data=payload)
      return HttpApiResponse(ok=False, status_code=403, error="Forbidden")

    client = TrackerHttpClient(
        base_url="https://pm.example.com",
        basic_auth=("apikey", "tok"),
        transport=transport,
    )
    provider = OpenProjectTrackerProvider(
        config={
            "baseUrl": "https://pm.example.com",
            "project": "demo",
            "options": {"inProgressStatus": "in progress"},
        },
        http_client=client,
    )

    free = provider.check_remote_conflict("OP-1")
    self.assertFalse(free["conflict"])
    self.assertEqual(free["hosting_mode"], "OPENPROJECT")
    self.assertIsNotNone(provider.last_raw_issue)
    self.assertEqual(provider.last_raw_issue["title"], "Free item")
    self.assertEqual(
        provider.last_raw_issue["url"], "https://pm.example.com/work_packages/1"
    )

    assigned = provider.check_remote_conflict("OP-2")
    self.assertTrue(assigned["conflict"])
    self.assertEqual(assigned["reason"], "REMOTE_ASSIGNED_OR_IN_PROGRESS")
    self.assertEqual(assigned["assignees"], ["Bob"])

    in_prog = provider.check_remote_conflict("OP-3")
    self.assertTrue(in_prog["conflict"])
    self.assertEqual(in_prog["reason"], "REMOTE_ASSIGNED_OR_IN_PROGRESS")

    err = provider.check_remote_conflict("OP-403")
    self.assertFalse(err["conflict"])
    self.assertIn("Forbidden", err["error"])

  def test_check_dependencies_respects_relation_directionality_and_is_closed(
      self,
  ) -> None:
    """check_dependencies flags only open upstream blockers/predecessors and checks status.isClosed dynamically."""
    from lib.trackers.http_client import HttpApiResponse, TrackerHttpClient
    from lib.trackers.openproject import OpenProjectTrackerProvider

    relations_payload = {
        "_type": "Collection",
        "total": 7,
        "count": 7,
        "_embedded": {
            "elements": [
                # 10 blocks 42 (open, status not embedded -> fetched from /statuses/1) -> BLOCKER
                {
                    "_type": "Relation",
                    "type": "blocks",
                    "reverseType": "blocked",
                    "_links": {
                        "from": {"href": "/api/v3/work_packages/10", "title": "Upstream 10"},
                        "to": {"href": "/api/v3/work_packages/42", "title": "Target 42"},
                    },
                },
                # 11 precedes 42 (custom closed status name "Shipped" with isClosed=True) -> IGNORED
                {
                    "_type": "Relation",
                    "type": "precedes",
                    "reverseType": "follows",
                    "_links": {
                        "from": {"href": "/api/v3/work_packages/11", "title": "Closed 11"},
                        "to": {"href": "/api/v3/work_packages/42", "title": "Target 42"},
                    },
                },
                # 42 blocked by 12 (open) -> BLOCKER
                {
                    "_type": "Relation",
                    "type": "blocked",
                    "reverseType": "blocks",
                    "_links": {
                        "from": {"href": "/api/v3/work_packages/42", "title": "Target 42"},
                        "to": {"href": "/api/v3/work_packages/12", "title": "Upstream 12"},
                    },
                },
                # 42 follows 13 (open) -> BLOCKER
                {
                    "_type": "Relation",
                    "type": "follows",
                    "reverseType": "precedes",
                    "_links": {
                        "from": {"href": "/api/v3/work_packages/42", "title": "Target 42"},
                        "to": {"href": "/api/v3/work_packages/13", "title": "Upstream 13"},
                    },
                },
                # 42 blocks 99 (downstream!) -> IGNORED
                {
                    "_type": "Relation",
                    "type": "blocks",
                    "reverseType": "blocked",
                    "_links": {
                        "from": {"href": "/api/v3/work_packages/42", "title": "Target 42"},
                        "to": {"href": "/api/v3/work_packages/99", "title": "Downstream 99"},
                    },
                },
                # 42 precedes 98 (downstream!) -> IGNORED
                {
                    "_type": "Relation",
                    "type": "precedes",
                    "reverseType": "follows",
                    "_links": {
                        "from": {"href": "/api/v3/work_packages/42", "title": "Target 42"},
                        "to": {"href": "/api/v3/work_packages/98", "title": "Downstream 98"},
                    },
                },
                # 97 relates to 42 (non-blocking!) -> IGNORED
                {
                    "_type": "Relation",
                    "type": "relates",
                    "reverseType": "relates",
                    "_links": {
                        "from": {"href": "/api/v3/work_packages/97", "title": "Related 97"},
                        "to": {"href": "/api/v3/work_packages/42", "title": "Target 42"},
                    },
                },
            ]
        },
    }

    wp_map = {
        "/api/v3/work_packages/10": _op_wp(
            10, "Upstream 10", status_id=1, status_title="Open", embed_status=False
        ),
        "/api/v3/work_packages/11": _op_wp(
            11,
            "Closed 11",
            status_id=12,
            status_title="Shipped",
            status_closed=True,
            embed_status=True,
        ),
        "/api/v3/work_packages/12": _op_wp(
            12,
            "Upstream 12",
            status_id=1,
            status_title="In Progress",
            status_closed=False,
        ),
        "/api/v3/work_packages/13": _op_wp(
            13,
            "Upstream 13",
            status_id=1,
            status_title="New",
            status_closed=False,
        ),
    }

    def transport(method, url, headers, body_bytes, timeout):
      if "/api/v3/work_packages/42/relations" in url:
        return HttpApiResponse(ok=True, status_code=200, data=relations_payload)
      if url.endswith("/api/v3/statuses/1"):
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={"_type": "Status", "id": 1, "name": "Open", "isClosed": False},
        )
      for suffix, payload in wp_map.items():
        if url.endswith(suffix):
          return HttpApiResponse(ok=True, status_code=200, data=payload)
      return HttpApiResponse(ok=False, status_code=404, error="Not found")

    client = TrackerHttpClient(
        base_url="https://pm.example.com",
        basic_auth=("apikey", "tok"),
        transport=transport,
    )
    provider = OpenProjectTrackerProvider(
        config={"baseUrl": "https://pm.example.com", "project": "demo"},
        http_client=client,
    )
    dep = provider.check_dependencies("OP-42")
    self.assertTrue(dep["blocked"])
    self.assertEqual(dep["blocking_count"], 3)
    blocker_ids = [b["ticket_id"] for b in dep["open_blockers"]]
    self.assertEqual(blocker_ids, ["OP-10", "OP-12", "OP-13"])


class TestOpenProjectMutationsAndLockVersion(unittest.TestCase):
  """Verifies claim_ticket, create_ticket, close_ticket, and HTTP 409/422 policies (GH-305)."""

  def test_claim_ticket_happy_path_and_409_collision_refetch(self) -> None:
    """claim_ticket sends fresh lockVersion + /users/me + status, and treats 409 as remote collision without overwrite."""
    from lib.trackers.http_client import HttpApiResponse, TrackerHttpClient
    from lib.trackers.openproject import OpenProjectTrackerProvider

    patch_bodies = []

    def ok_transport(method, url, headers, body_bytes, timeout):
      if method == "GET" and url.endswith("/api/v3/work_packages/42"):
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data=_op_wp(42, "Claim me", lock_version=3),
        )
      if method == "GET" and url.endswith("/api/v3/users/me"):
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={
                "_type": "User",
                "id": 7,
                "name": "Alice",
                "_links": {"self": {"href": "/api/v3/users/7"}},
            },
        )
      if method == "GET" and url.endswith("/api/v3/statuses"):
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={
                "_embedded": {
                    "elements": [
                        {
                            "id": 1,
                            "name": "New",
                            "isClosed": False,
                            "_links": {"self": {"href": "/api/v3/statuses/1"}},
                        },
                        {
                            "id": 7,
                            "name": "In progress",
                            "isClosed": False,
                            "_links": {"self": {"href": "/api/v3/statuses/7"}},
                        },
                    ]
                }
            },
        )
      if method == "PATCH" and url.endswith("/api/v3/work_packages/42"):
        patch_bodies.append(json.loads(body_bytes.decode("utf-8")))
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data=_op_wp(
                42,
                "Claim me",
                lock_version=4,
                status_id=7,
                status_title="In progress",
                assignee_href="/api/v3/users/7",
                assignee_title="Alice",
            ),
        )
      return HttpApiResponse(ok=False, status_code=404, error="Not found")

    client = TrackerHttpClient(
        base_url="https://pm.example.com",
        basic_auth=("apikey", "tok"),
        transport=ok_transport,
    )
    provider = OpenProjectTrackerProvider(
        config={
            "baseUrl": "https://pm.example.com",
            "project": "demo",
            "options": {"inProgressStatus": "In progress"},
        },
        http_client=client,
    )
    claimed = provider.claim_ticket("OP-42")
    self.assertTrue(claimed["claimed"])
    self.assertFalse(claimed.get("conflict", False))
    self.assertEqual(len(patch_bodies), 1)
    self.assertEqual(patch_bodies[0]["lockVersion"], 3)
    self.assertEqual(
        patch_bodies[0]["_links"]["assignee"]["href"], "/api/v3/users/7"
    )
    self.assertEqual(
        patch_bodies[0]["_links"]["status"]["href"], "/api/v3/statuses/7"
    )

    # HTTP 409 Conflict must re-fetch and report collision without retrying PATCH.
    get_count = 0
    patch_count = 0

    def conflict_transport(method, url, headers, body_bytes, timeout):
      nonlocal get_count, patch_count
      if method == "GET" and url.endswith("/api/v3/work_packages/42"):
        get_count += 1
        if get_count == 1:
          return HttpApiResponse(
              ok=True, status_code=200, data=_op_wp(42, "Race", lock_version=3)
          )
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data=_op_wp(
                42,
                "Race",
                lock_version=4,
                assignee_href="/api/v3/users/9",
                assignee_title="Bob",
            ),
        )
      if method == "GET" and url.endswith("/api/v3/users/me"):
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={"_links": {"self": {"href": "/api/v3/users/7"}}},
        )
      if method == "PATCH" and url.endswith("/api/v3/work_packages/42"):
        patch_count += 1
        return HttpApiResponse(
            ok=False, status_code=409, error="UpdateConflict: stale lockVersion"
        )
      return HttpApiResponse(ok=False, status_code=404, error="Not found")

    conflict_provider = OpenProjectTrackerProvider(
        config={"baseUrl": "https://pm.example.com", "project": "demo"},
        http_client=TrackerHttpClient(
            base_url="https://pm.example.com",
            basic_auth=("apikey", "tok"),
            transport=conflict_transport,
        ),
    )
    res = conflict_provider.claim_ticket("OP-42")
    self.assertFalse(res["claimed"])
    self.assertTrue(res["conflict"])
    self.assertEqual(res["reason"], "REMOTE_CLAIM_CONFLICT")
    self.assertEqual(res["assignees"], ["Bob"])
    self.assertEqual(patch_count, 1)
    self.assertEqual(get_count, 2)

  def test_create_ticket_resolves_type_links_blockers_and_surfaces_422(
      self,
  ) -> None:
    """create_ticket resolves project type, creates blocks relations, and reports HTTP 422 details."""
    from lib.trackers.http_client import HttpApiResponse, TrackerHttpClient
    from lib.trackers.openproject import OpenProjectTrackerProvider

    posted_wps = []
    posted_rels = []

    def transport(method, url, headers, body_bytes, timeout):
      if method == "GET" and url.endswith("/api/v3/projects/demo/types"):
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={
                "_embedded": {
                    "elements": [
                        {
                            "id": 1,
                            "name": "Task",
                            "_links": {"self": {"href": "/api/v3/types/1"}},
                        },
                        {
                            "id": 2,
                            "name": "Feature",
                            "_links": {"self": {"href": "/api/v3/types/2"}},
                        },
                    ]
                }
            },
        )
      if method == "POST" and url.endswith("/api/v3/work_packages"):
        payload = json.loads(body_bytes.decode("utf-8"))
        posted_wps.append(payload)
        return HttpApiResponse(
            ok=True,
            status_code=201,
            data=_op_wp(
                105,
                payload["subject"],
                description=payload["description"]["raw"],
                type_title="Feature",
            ),
        )
      if method == "POST" and url.endswith("/api/v3/work_packages/10/relations"):
        posted_rels.append(json.loads(body_bytes.decode("utf-8")))
        return HttpApiResponse(ok=True, status_code=201, data={"id": 88})
      return HttpApiResponse(ok=False, status_code=404, error="Not found")

    provider = OpenProjectTrackerProvider(
        config={
            "baseUrl": "https://pm.example.com",
            "project": "demo",
            "options": {"defaultType": "Feature"},
        },
        http_client=TrackerHttpClient(
            base_url="https://pm.example.com",
            basic_auth=("apikey", "tok"),
            transport=transport,
        ),
    )
    created = provider.create_ticket(
        title="Add OpenProject client",
        body="Detailed description",
        blocked_by=["OP-10"],
    )
    self.assertEqual(created.ticket_id, "OP-105")
    self.assertEqual(created.title, "Add OpenProject client")
    self.assertEqual(created.url, "https://pm.example.com/work_packages/105")
    self.assertEqual(
        posted_wps[0]["_links"]["project"]["href"], "/api/v3/projects/demo"
    )
    self.assertEqual(
        posted_wps[0]["_links"]["type"]["href"], "/api/v3/types/2"
    )
    self.assertEqual(len(posted_rels), 1)
    self.assertEqual(posted_rels[0]["type"], "blocks")
    self.assertEqual(
        posted_rels[0]["_links"]["to"]["href"], "/api/v3/work_packages/105"
    )

    # HTTP 422 validation error surfaces HAL+JSON error message clearly.
    def fail_422(method, url, headers, body_bytes, timeout):
      if method == "GET" and url.endswith("/api/v3/projects/demo/types"):
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={
                "_embedded": {
                    "elements": [
                        {"id": 1, "name": "Task", "_links": {"self": {"href": "/api/v3/types/1"}}}
                    ]
                }
            },
        )
      return HttpApiResponse(
          ok=False,
          status_code=422,
          data={
              "_type": "Error",
              "errorIdentifier": "urn:openproject-org:api:v3:errors:PropertyConstraintViolation",
              "message": "Subject can't be blank.",
          },
          error="HTTP 422",
      )

    err_provider = OpenProjectTrackerProvider(
        config={"baseUrl": "https://pm.example.com", "project": "demo"},
        http_client=TrackerHttpClient(
            base_url="https://pm.example.com",
            basic_auth=("apikey", "tok"),
            transport=fail_422,
        ),
    )
    with self.assertRaises(RuntimeError) as ctx:
      err_provider.create_ticket("Bad payload")
    self.assertIn("422", str(ctx.exception))
    self.assertIn("Subject can't be blank", str(ctx.exception))

    with self.assertRaises(ValueError):
      err_provider.create_ticket("   ")

  def test_close_ticket_posts_activity_and_retries_409_once(self) -> None:
    """close_ticket posts to /activities, PATCHes closedStatus, and performs one bounded retry on HTTP 409."""
    from lib.trackers.http_client import HttpApiResponse, TrackerHttpClient
    from lib.trackers.openproject import OpenProjectTrackerProvider

    activity_posts = []
    patch_versions = []
    get_calls = 0

    def transport(method, url, headers, body_bytes, timeout):
      nonlocal get_calls
      if method == "GET" and url.endswith("/api/v3/statuses"):
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={
                "_embedded": {
                    "elements": [
                        {
                            "id": 12,
                            "name": "Closed",
                            "isClosed": True,
                            "_links": {"self": {"href": "/api/v3/statuses/12"}},
                        }
                    ]
                }
            },
        )
      if method == "GET" and url.endswith("/api/v3/work_packages/42"):
        get_calls += 1
        lv = 3 if get_calls == 1 else 4
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data=_op_wp(42, "Close me", lock_version=lv, status_closed=False),
        )
      if method == "POST" and url.endswith("/api/v3/work_packages/42/activities"):
        activity_posts.append(json.loads(body_bytes.decode("utf-8")))
        return HttpApiResponse(ok=True, status_code=201, data={"id": 9})
      if method == "PATCH" and url.endswith("/api/v3/work_packages/42"):
        payload = json.loads(body_bytes.decode("utf-8"))
        patch_versions.append(payload["lockVersion"])
        if payload["lockVersion"] == 3:
          return HttpApiResponse(ok=False, status_code=409, error="Conflict")
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data=_op_wp(
                42,
                "Close me",
                lock_version=5,
                status_id=12,
                status_title="Closed",
                status_closed=True,
            ),
        )
      return HttpApiResponse(ok=False, status_code=404, error="Not found")

    provider = OpenProjectTrackerProvider(
        config={
            "baseUrl": "https://pm.example.com",
            "project": "demo",
            "options": {"closedStatus": "Closed"},
        },
        http_client=TrackerHttpClient(
            base_url="https://pm.example.com",
            basic_auth=("apikey", "tok"),
            transport=transport,
        ),
    )
    res = provider.close_ticket("OP-42", comment="Landed in PR #710.")
    self.assertTrue(res["closed"])
    self.assertEqual(res["ticket_id"], "OP-42")
    self.assertEqual(len(activity_posts), 1)
    self.assertEqual(
        activity_posts[0]["comment"]["raw"], "Landed in PR #710."
    )
    self.assertEqual(patch_versions, [3, 4])


class TestOpenProjectDagIntegrationAndCli(unittest.TestCase):
  """Verifies intake blocker formatting, mutex resolution, commit/changelog wiring, and TrackerScript CLI (GH-305)."""

  def test_intake_blocker_formatting_and_non_ref_claim_collision(self) -> None:
    """intake_gates formats OP-12 and LOCAL-1 without '#' while preserving '#42' for numeric GitHub blockers."""
    from lib.gates.intake_gates import _format_blocker_ref

    self.assertEqual(
        _format_blocker_ref(
            {"ticket_id": "OP-12", "number": "OP-12", "title": "Setup auth"}
        ),
        "OP-12 (Setup auth)",
    )
    self.assertEqual(
        _format_blocker_ref({"number": "LOCAL-5", "title": "Local spec"}),
        "LOCAL-5 (Local spec)",
    )
    self.assertEqual(
        _format_blocker_ref({"number": 42, "title": "GitHub blocker"}),
        "#42 (GitHub blocker)",
    )

  def test_workspace_mutex_resolves_openproject_under_pure_git_hosting(
      self,
  ) -> None:
    """WorkspaceMutex._resolve_tracker honors configured openproject tracker and OP- prefix under PURE_GIT."""
    from lib.trackers import LocalTicketTrackerProvider, OpenProjectTrackerProvider
    from lib.workspace_mutex import WorkspaceMutex

    with tempfile.TemporaryDirectory() as tmpdir:
      os.makedirs(os.path.join(tmpdir, ".workflow"), exist_ok=True)
      with open(
          os.path.join(tmpdir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {"provider": "pure_git"},
                "tracker": {
                    "provider": "openproject",
                    "baseUrl": "https://pm.example.com",
                    "project": "demo",
                },
            },
            fh,
        )
      mutex = WorkspaceMutex(repo_root=tmpdir, lock_dir=os.path.join(tmpdir, "locks"))
      op_tracker = mutex._resolve_tracker("OP-42", hosting_mode="PURE_GIT")
      self.assertIsInstance(op_tracker, OpenProjectTrackerProvider)

      local_tracker = mutex._resolve_tracker("LOCAL-5", hosting_mode="PURE_GIT")
      self.assertIsInstance(local_tracker, LocalTicketTrackerProvider)

  def test_commit_msg_and_changelog_support_openproject_tickets(self) -> None:
    """Commit validation requires Ticket: OP-42 (forbids closes #42) and changelog accepts OP-42."""
    from lib.changelog import format_changelog_bullet
    from lib.commit_msg import validate_commit_message
    from lib.trackers import OPENPROJECT_ID_SCHEME

    ok_res = validate_commit_message(
        "feat(tracker): add OpenProject support\n\nTicket: OP-42\n",
        is_local=True,
        ticket_id="OP-42",
        id_scheme=OPENPROJECT_ID_SCHEME,
        auto_close=False,
    )
    self.assertTrue(ok_res.valid, f"Unexpected errors: {ok_res.errors}")
    self.assertEqual(ok_res.errors, [])

    bad_res = validate_commit_message(
        "feat(tracker): add OpenProject support (closes #42)\n\nIssue: #42\n",
        is_local=True,
        ticket_id="OP-42",
        id_scheme=OPENPROJECT_ID_SCHEME,
        auto_close=False,
    )
    self.assertFalse(bad_res.valid)
    self.assertTrue(any("Ticket: OP-42" in err for err in bad_res.errors))

    bullet = format_changelog_bullet("op-42", "Added OpenProject tracker.")
    self.assertEqual(bullet, "- OP-42: Added OpenProject tracker.")

  def test_tracker_cli_script_executes_subcommands_via_base_script(
      self,
  ) -> None:
    """TrackerScript delegates view, list, search, create, claim, close, and checks over IssueTrackerProvider."""
    import io
    from lib.trackers.base import TicketDetail, TicketSummary
    from lib.trackers.cli import TrackerScript

    class StubProvider:
      provider_name = "openproject"

      def fetch_ticket(self, ticket_id: str):
        return TicketDetail(
            ticket_id="OP-42",
            title="Stub ticket",
            body="Body text",
            comments=({"author": "Alice", "body": "Hi", "createdAt": ""},),
            status="OPEN",
            url="https://pm.example.com/work_packages/42",
            source="openproject",
        )

      def list_backlog(self, status: str = "OPEN"):
        return [
            TicketSummary(
                ticket_id="OP-42",
                title="Stub ticket",
                status=status,
                priority="P1",
                source="openproject",
            )
        ]

      def search_open(self, query: str = ""):
        return self.list_backlog("OPEN")

      def create_ticket(self, title, body="", labels=None, priority="", blocked_by=None):
        return TicketDetail(
            ticket_id="OP-99",
            title=title,
            body=body,
            status="OPEN",
            url="https://pm.example.com/work_packages/99",
            source="openproject",
        )

      def claim_ticket(self, ticket_id: str):
        return {"claimed": True, "conflict": False, "ticket_id": ticket_id}

      def close_ticket(self, ticket_id: str, comment: str = ""):
        return {"closed": True, "ticket_id": ticket_id, "comment": comment}

      def check_remote_conflict(self, ticket_id: str):
        return {"conflict": False, "ticket_id": ticket_id}

      def check_dependencies(self, ticket_id: str):
        return {"blocked": False, "blocking_count": 0, "open_blockers": []}

    stub = StubProvider()
    for argv, key, expected in (
        (["--json", "view", "--ticket", "OP-42"], "ticket_id", "OP-42"),
        (["--json", "list", "--status", "OPEN"], "count", 1),
        (["--json", "search", "--query", "Stub"], "count", 1),
        (["--json", "create", "--title", "New WP"], "ticket_id", "OP-99"),
        (["--json", "claim", "--ticket", "OP-42"], "claimed", True),
        (
            ["--json", "close", "--ticket", "OP-42", "--comment", "Done"],
            "closed",
            True,
        ),
        (["--json", "check-conflict", "--ticket", "OP-42"], "conflict", False),
        (
            ["--json", "check-dependencies", "--ticket", "OP-42"],
            "blocked",
            False,
        ),
    ):
      out = io.StringIO()
      err = io.StringIO()
      code = TrackerScript(provider_factory=lambda *_: stub).execute(
          args=argv, stdout=out, stderr=err
      )
      self.assertEqual(code, 0, f"Failed for {argv}: {err.getvalue()}")
      parsed = json.loads(out.getvalue())
      self.assertEqual(parsed[key], expected)

    wrapper_path = os.path.join(REPO_ROOT, "scripts", "tracker.py")
    self.assertTrue(os.path.isfile(wrapper_path))


class _FakeOpenProjectState:
  """In-memory state backing the ephemeral Tier 1B OpenProject HAL+JSON server."""

  def __init__(self, expected_token: str) -> None:
    self.expected_token = expected_token
    self.next_id = 100
    self.statuses = {
        1: {"id": 1, "name": "New", "isClosed": False},
        7: {"id": 7, "name": "In progress", "isClosed": False},
        12: {"id": 12, "name": "Closed", "isClosed": True},
    }
    self.types = [
        {"id": 1, "name": "Task", "_links": {"self": {"href": "/api/v3/types/1"}}},
        {"id": 2, "name": "Feature", "_links": {"self": {"href": "/api/v3/types/2"}}},
    ]
    self.work_packages = {
        10: {
            "id": 10,
            "subject": "Provision auth middleware",
            "description": "Blocker work package",
            "lockVersion": 1,
            "status_id": 1,
            "priority": "High",
            "assignee_href": "",
            "assignee_title": "",
            "type_title": "Task",
        },
        42: {
            "id": 42,
            "subject": "Integrate OpenProject API v3",
            "description": "Support work packages across Makeflow DAG.",
            "lockVersion": 2,
            "status_id": 1,
            "priority": "Immediate",
            "assignee_href": "",
            "assignee_title": "",
            "type_title": "Feature",
        },
    }
    self.activities = {
        42: [
            {
                "_type": "Activity",
                "id": 1,
                "comment": {"raw": ""},
                "createdAt": "2026-12-01T00:00:00Z",
                "_links": {"user": {"title": "System"}},
            },
            {
                "_type": "Activity::Comment",
                "id": 2,
                "comment": {"raw": "Confirm lockVersion 409 handling."},
                "createdAt": "2026-12-02T00:00:00Z",
                "_links": {"user": {"title": "Reviewer"}},
            },
        ]
    }
    self.relations = {
        42: [
            {
                "_type": "Relation",
                "type": "blocks",
                "reverseType": "blocked",
                "_links": {
                    "from": {"href": "/api/v3/work_packages/10", "title": "Provision auth middleware"},
                    "to": {"href": "/api/v3/work_packages/42", "title": "Integrate OpenProject API v3"},
                },
            }
        ]
    }

  def render_wp(self, wp_id: int) -> dict:
    wp = self.work_packages[wp_id]
    st = self.statuses[wp["status_id"]]
    return _op_wp(
        wp["id"],
        wp["subject"],
        description=wp["description"],
        lock_version=wp["lockVersion"],
        status_id=st["id"],
        status_title=st["name"],
        status_closed=st["isClosed"],
        priority_title=wp["priority"],
        assignee_href=wp["assignee_href"],
        assignee_title=wp["assignee_title"],
        type_title=wp["type_title"],
    )


def _start_fake_openproject_server(state: _FakeOpenProjectState):
  """Starts a hermetic ThreadingHTTPServer on ('127.0.0.1', 0) (SCAR-TEST-0008)."""
  import http.server
  import threading
  import urllib.parse

  expected_header = (
      "Basic "
      + base64.b64encode(f"apikey:{state.expected_token}".encode("utf-8")).decode(
          "ascii"
      )
  )

  class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
      return

    def _send_json(self, code: int, payload: dict) -> None:
      body = json.dumps(payload).encode("utf-8")
      self.send_response(code)
      self.send_header("Content-Type", "application/hal+json")
      self.send_header("Content-Length", str(len(body)))
      self.end_headers()
      self.wfile.write(body)

    def _check_auth(self) -> bool:
      if self.headers.get("Authorization") != expected_header:
        self._send_json(
            401,
            {"_type": "Error", "message": "Invalid API token"},
        )
        return False
      return True

    def _read_json(self) -> dict:
      length = int(self.headers.get("Content-Length") or "0")
      raw = self.rfile.read(length) if length > 0 else b"{}"
      return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
      if not self._check_auth():
        return
      parsed = urllib.parse.urlparse(self.path)
      path = parsed.path
      qs = urllib.parse.parse_qs(parsed.query)

      if path == "/api/v3/users/me":
        self._send_json(
            200,
            {
                "_type": "User",
                "id": 7,
                "name": "Agent",
                "_links": {"self": {"href": "/api/v3/users/7"}},
            },
        )
        return

      if path == "/api/v3/statuses":
        elems = [
            {
                **st,
                "_links": {"self": {"href": f"/api/v3/statuses/{st['id']}"}},
            }
            for st in state.statuses.values()
        ]
        self._send_json(200, {"_type": "Collection", "_embedded": {"elements": elems}})
        return

      if path.startswith("/api/v3/statuses/"):
        sid = int(path.rsplit("/", 1)[-1])
        st = state.statuses.get(sid)
        if st is None:
          self._send_json(404, {"message": "Status not found"})
          return
        self._send_json(200, {**st, "_links": {"self": {"href": path}}})
        return

      if path == "/api/v3/projects/demo/types":
        self._send_json(
            200, {"_type": "Collection", "_embedded": {"elements": state.types}}
        )
        return

      if path in ("/api/v3/projects/demo/work_packages", "/api/v3/work_packages"):
        filters = json.loads(qs["filters"][0]) if "filters" in qs else []
        elems = []
        for wp_id in sorted(state.work_packages):
          wp = state.work_packages[wp_id]
          is_closed = state.statuses[wp["status_id"]]["isClosed"]
          skip = False
          for flt in filters:
            if "status" in flt:
              op = flt["status"].get("operator")
              if op == "o" and is_closed:
                skip = True
              elif op == "c" and not is_closed:
                skip = True
            if "subjectOrId" in flt:
              val = (flt["subjectOrId"].get("values") or [""])[0].lower()
              if val and val not in f"{wp_id} {wp['subject']}".lower():
                skip = True
          if not skip:
            elems.append(state.render_wp(wp_id))
        page_size = int(qs.get("pageSize", ["100"])[0])
        offset = int(qs.get("offset", ["1"])[0])
        start = (offset - 1) * page_size
        page = elems[start : start + page_size]
        self._send_json(
            200,
            {
                "_type": "Collection",
                "total": len(elems),
                "count": len(page),
                "pageSize": page_size,
                "offset": offset,
                "_embedded": {"elements": page},
            },
        )
        return

      if path.startswith("/api/v3/work_packages/") and path.endswith("/activities"):
        wp_id = int(path.split("/")[4])
        acts = state.activities.get(wp_id, [])
        page_size = int(qs.get("pageSize", ["100"])[0])
        offset = int(qs.get("offset", ["1"])[0])
        start = (offset - 1) * page_size
        page = acts[start : start + page_size]
        self._send_json(
            200,
            {
                "_type": "Collection",
                "total": len(acts),
                "count": len(page),
                "pageSize": page_size,
                "offset": offset,
                "_embedded": {"elements": page},
            },
        )
        return

      if path.startswith("/api/v3/work_packages/") and path.endswith("/relations"):
        wp_id = int(path.split("/")[4])
        rels = state.relations.get(wp_id, [])
        self._send_json(
            200,
            {
                "_type": "Collection",
                "total": len(rels),
                "count": len(rels),
                "_embedded": {"elements": rels},
            },
        )
        return

      if path.startswith("/api/v3/work_packages/"):
        wp_id = int(path.rsplit("/", 1)[-1])
        if wp_id not in state.work_packages:
          self._send_json(404, {"message": "Work package not found"})
          return
        self._send_json(200, state.render_wp(wp_id))
        return

      self._send_json(404, {"message": f"Unknown path {path}"})

    def do_POST(self) -> None:  # noqa: N802
      if not self._check_auth():
        return
      parsed = urllib.parse.urlparse(self.path)
      path = parsed.path
      body = self._read_json()

      if path == "/api/v3/work_packages":
        wp_id = state.next_id
        state.next_id += 1
        state.work_packages[wp_id] = {
            "id": wp_id,
            "subject": body.get("subject", ""),
            "description": (body.get("description") or {}).get("raw", ""),
            "lockVersion": 0,
            "status_id": 1,
            "priority": "Normal",
            "assignee_href": "",
            "assignee_title": "",
            "type_title": "Feature",
        }
        self._send_json(201, state.render_wp(wp_id))
        return

      if path.startswith("/api/v3/work_packages/") and path.endswith("/activities"):
        wp_id = int(path.split("/")[4])
        act = {
            "_type": "Activity::Comment",
            "id": len(state.activities.get(wp_id, [])) + 1,
            "comment": body.get("comment") or {"raw": ""},
            "createdAt": "2026-12-27T00:00:00Z",
            "_links": {"user": {"title": "Agent"}},
        }
        state.activities.setdefault(wp_id, []).append(act)
        self._send_json(201, act)
        return

      self._send_json(404, {"message": f"Unknown POST {path}"})

    def do_PATCH(self) -> None:  # noqa: N802
      if not self._check_auth():
        return
      parsed = urllib.parse.urlparse(self.path)
      path = parsed.path
      body = self._read_json()
      if path.startswith("/api/v3/work_packages/"):
        wp_id = int(path.rsplit("/", 1)[-1])
        wp = state.work_packages.get(wp_id)
        if wp is None:
          self._send_json(404, {"message": "Not found"})
          return
        if body.get("lockVersion") != wp["lockVersion"]:
          self._send_json(
              409,
              {"_type": "Error", "message": "lockVersion conflict"},
          )
          return
        links = body.get("_links") or {}
        if "assignee" in links and links["assignee"].get("href"):
          wp["assignee_href"] = links["assignee"]["href"]
          wp["assignee_title"] = "Agent"
        if "status" in links and links["status"].get("href"):
          sid = int(links["status"]["href"].rsplit("/", 1)[-1])
          wp["status_id"] = sid
        wp["lockVersion"] += 1
        self._send_json(200, state.render_wp(wp_id))
        return
      self._send_json(404, {"message": f"Unknown PATCH {path}"})

  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
  thread = threading.Thread(target=server.serve_forever, daemon=True)
  thread.start()
  host, port = server.server_address
  return server, f"http://{host}:{port}"


class TestOpenProjectLoopbackEndToEnd(unittest.TestCase):
  """Tier 1B ephemeral loopback HAL+JSON server tests exercising real urllib and intake gates (GH-305)."""

  def setUp(self) -> None:
    self.token = "loopback-secret-token-305"
    self.state = _FakeOpenProjectState(expected_token=self.token)
    self.server, self.base_url = _start_fake_openproject_server(self.state)

  def tearDown(self) -> None:
    self.server.shutdown()
    self.server.server_close()

  def test_real_urllib_end_to_end_intake_mutex_and_cli(self) -> None:
    """Real urllib Basic Auth exercises intake blocker gate, claim PATCH, 10_ticket.json, and TrackerScript."""
    import io
    import subprocess
    from unittest import mock
    from lib.gates.workflow_gates import WorkflowGatesScript
    from lib.ticket_state import TicketStateStore
    from lib.trackers.cli import TrackerScript

    with tempfile.TemporaryDirectory() as tmpdir:
      repo_dir = os.path.join(tmpdir, "repo")
      lock_dir = os.path.join(tmpdir, "locks")
      os.makedirs(os.path.join(repo_dir, ".workflow"), exist_ok=True)
      subprocess.run(
          ["git", "init", "-b", "main"],
          cwd=repo_dir,
          check=True,
          capture_output=True,
      )
      subprocess.run(
          ["git", "config", "user.email", "test@example.com"],
          cwd=repo_dir,
          check=True,
          capture_output=True,
      )
      subprocess.run(
          ["git", "config", "user.name", "Test User"],
          cwd=repo_dir,
          check=True,
          capture_output=True,
      )
      subprocess.run(
          ["git", "config", "commit.gpgsign", "false"],
          cwd=repo_dir,
          check=True,
          capture_output=True,
      )
      with open(
          os.path.join(repo_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump(
            {
                "forge": {"provider": "pure_git"},
                "tracker": {
                    "provider": "openproject",
                    "baseUrl": self.base_url,
                    "project": "demo",
                    "tokenEnvVar": "TEST_OP_TOKEN",
                    "options": {
                        "inProgressStatus": "In progress",
                        "closedStatus": "Closed",
                        "defaultType": "Feature",
                    },
                },
            },
            fh,
        )
      with open(
          os.path.join(repo_dir, ".git", "info", "exclude"),
          "a",
          encoding="utf-8",
      ) as fh:
        fh.write(".workflow/state/\n.workflow/archive/\n")
      subprocess.run(
          ["git", "add", ".workflow/config.json"],
          cwd=repo_dir,
          check=True,
          capture_output=True,
      )
      subprocess.run(
          ["git", "commit", "-m", "chore: seed config"],
          cwd=repo_dir,
          check=True,
          capture_output=True,
      )

      with mock.patch.dict(os.environ, {"TEST_OP_TOKEN": self.token}):
        # 1. Intake fails with INTAKE_DEPENDENCY_BLOCKED formatted as OP-10 (not #OP-10).
        err_blocked = io.StringIO()
        code_blocked = WorkflowGatesScript().execute(
            args=[
                "--repo-root",
                repo_dir,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "OP-42",
            ],
            stdout=io.StringIO(),
            stderr=err_blocked,
        )
        self.assertEqual(code_blocked, 2)
        self.assertIn("INTAKE_DEPENDENCY_BLOCKED", err_blocked.getvalue())
        self.assertIn("OP-10 (Provision auth middleware)", err_blocked.getvalue())
        self.assertNotIn("#OP-10", err_blocked.getvalue())

        # 2. Intake with --allow-blocked claims OP-42 via real PATCH and writes 10_ticket.json.
        err_ok = io.StringIO()
        code_ok = WorkflowGatesScript().execute(
            args=[
                "--repo-root",
                repo_dir,
                "--lock-dir",
                lock_dir,
                "intake",
                "--ticket",
                "OP-42",
                "--allow-blocked",
            ],
            stdout=io.StringIO(),
            stderr=err_ok,
        )
        self.assertEqual(code_ok, 0, f"Unexpected intake failure: {err_ok.getvalue()}")
        self.assertEqual(self.state.work_packages[42]["status_id"], 7)
        self.assertEqual(self.state.work_packages[42]["lockVersion"], 3)
        self.assertEqual(self.state.work_packages[42]["assignee_title"], "Agent")

        meta = TicketStateStore.from_repo_root(repo_dir).load()
        self.assertIsNotNone(meta)
        self.assertEqual(meta.ticket_id, "OP-42")
        self.assertEqual(meta.title, "Integrate OpenProject API v3")
        self.assertEqual(meta.url, f"{self.base_url}/work_packages/42")
        self.assertEqual(meta.source, "openproject")

        # 3. TrackerScript CLI view, list, and close work end-to-end against loopback server.
        cli_out = io.StringIO()
        cli_code = TrackerScript().execute(
            args=["--repo-root", repo_dir, "--json", "view", "--ticket", "OP-42"],
            stdout=cli_out,
            stderr=io.StringIO(),
        )
        self.assertEqual(cli_code, 0)
        viewed = json.loads(cli_out.getvalue())
        self.assertEqual(viewed["ticket_id"], "OP-42")
        self.assertEqual(len(viewed["comments"]), 1)

        close_out = io.StringIO()
        close_code = TrackerScript().execute(
            args=[
                "--repo-root",
                repo_dir,
                "--json",
                "close",
                "--ticket",
                "OP-42",
                "--comment",
                "Merged cleanly.",
            ],
            stdout=close_out,
            stderr=io.StringIO(),
        )
        self.assertEqual(close_code, 0)
        self.assertTrue(json.loads(close_out.getvalue())["closed"])
        self.assertEqual(self.state.work_packages[42]["status_id"], 12)
        self.assertEqual(len(self.state.activities[42]), 3)

  def test_docs_document_openproject_tracker_options_and_cli(self) -> None:
    """User configuration docs and workflow manuals document OpenProject, tracker.options, and scripts/tracker.py."""
    checks = {
        "docs/configuration.md": ("openproject", "tracker.options", "OPENPROJECT_API_TOKEN"),
        "skills/makeflow/references/01_intake_and_branching.md": ("OP-<N>", "scripts/tracker.py"),
        "skills/makeflow/references/03_tdd_and_code_quality.md": (
            "lib/trackers/http_client.py",
            "lib/trackers/openproject.py",
            "lib/trackers/cli.py",
        ),
        "skills/makeflow/references/05_pre_commit_hygiene.md": ("Ticket: OP-<N>",),
        "skills/makeflow/references/13_configuration_and_user_preferences.md": (
            "openproject",
            "options",
        ),
    }
    for rel_path, needles in checks.items():
      with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as fh:
        content = fh.read()
      for needle in needles:
        self.assertIn(
            needle, content, f"Expected {needle!r} in {rel_path}"
        )


class TestRound1CriticRemediations(unittest.TestCase):
  """Regression tests for Round 1 adversarial-critic blockers and applied NBOs (GH-305)."""

  def test_redirect_handler_handles_x_api_key_and_private_token_case_insensitively(
      self,
  ) -> None:
    """BLOCKER-1: Same-origin redirects preserve and cross-origin/downgrade redirects strip X-Api-Key and Private-Token."""
    from lib.trackers.http_client import _SameOriginAuthRedirectHandler

    handler = _SameOriginAuthRedirectHandler()
    orig_req = urllib.request.Request(
        "https://pm.example.com/api/v3/work_packages/1",
        headers={
            "Authorization": "Basic dGVzdA==",
            "X-Api-Key": "secret-api-key",
            "Private-Token": "secret-private-token",
        },
        method="GET",
    )

    same_origin = handler.redirect_request(
        orig_req,
        None,
        302,
        "Found",
        {},
        "https://pm.example.com/api/v3/work_packages/1/",
    )
    self.assertIsNotNone(same_origin)
    same_hdrs = {k.lower(): v for k, v in same_origin.header_items()}
    self.assertEqual(same_hdrs.get("authorization"), "Basic dGVzdA==")
    self.assertEqual(same_hdrs.get("x-api-key"), "secret-api-key")
    self.assertEqual(same_hdrs.get("private-token"), "secret-private-token")

    for bad_dest in (
        "https://evil.example.com/steal",
        "http://pm.example.com/api/v3/work_packages/1",
    ):
      redirected = handler.redirect_request(
          orig_req, None, 302, "Found", {}, bad_dest
      )
      self.assertIsNotNone(redirected)
      hdr_keys = {k.lower() for k, _ in redirected.header_items()}
      self.assertNotIn("authorization", hdr_keys)
      self.assertNotIn("x-api-key", hdr_keys)
      self.assertNotIn("private-token", hdr_keys)

  def test_tracker_cli_accepts_post_subcommand_global_flags_scenario_7(
      self,
  ) -> None:
    """BLOCKER-2: Scenario 7 (view --ticket OP-42 --json) and post-subcommand --repo-root/--provider work cleanly."""
    import io
    from lib.trackers.base import TicketDetail, TicketSummary
    from lib.trackers.cli import TrackerScript

    seen_calls = []

    class StubProvider:
      provider_name = "openproject"

      def fetch_ticket(self, ticket_id: str):
        return TicketDetail(
            ticket_id=ticket_id,
            title="Scenario 7 item",
            status="OPEN",
            source="openproject",
        )

      def list_backlog(self, status: str = "OPEN"):
        return [
            TicketSummary(
                ticket_id="OP-42",
                title="Scenario 7 item",
                status=status,
                source="openproject",
            )
        ]

    def factory(repo_root: str, provider_override):
      seen_calls.append((repo_root, provider_override))
      return StubProvider()

    out = io.StringIO()
    err = io.StringIO()
    code = TrackerScript(provider_factory=factory).execute(
        args=["view", "--ticket", "OP-42", "--json"],
        stdout=out,
        stderr=err,
    )
    self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")
    self.assertEqual(json.loads(out.getvalue())["ticket_id"], "OP-42")

    with tempfile.TemporaryDirectory() as tmpdir:
      out2 = io.StringIO()
      err2 = io.StringIO()
      code2 = TrackerScript(provider_factory=factory).execute(
          args=[
              "list",
              "--status",
              "OPEN",
              "--json",
              "--repo-root",
              tmpdir,
              "--provider",
              "openproject",
          ],
          stdout=out2,
          stderr=err2,
      )
      self.assertEqual(code2, 0, f"Unexpected stderr: {err2.getvalue()}")
      self.assertEqual(json.loads(out2.getvalue())["count"], 1)
      self.assertEqual(seen_calls[-1], (os.path.abspath(tmpdir), "openproject"))

  def test_json_error_payload_and_hal_error_redact_secrets(self) -> None:
    """BLOCKER-3 & NBO-2/NBO-4: Both _execute_urllib and injected transports redact secrets inside JSON error data and close HTTPError."""
    import io
    from lib.trackers.http_client import HttpApiResponse, TrackerHttpClient
    from lib.trackers.openproject import OpenProjectTrackerProvider

    secret = "op-secret-json-leak-777"
    encoded_auth = base64.b64encode(f"apikey:{secret}".encode("utf-8")).decode(
        "ascii"
    )
    err_json_bytes = json.dumps({
        "_type": "MultipleErrors",
        "message": f"Rejected token {secret}",
        "_embedded": {
            "errors": [{"message": f"Bad auth header Basic {encoded_auth}"}]
        },
    }).encode("utf-8")

    closed_flag = {"closed": False}

    class TrackedHttpError(urllib.error.HTTPError):
      def close(self) -> None:
        closed_flag["closed"] = True
        super().close()

    class FailingOpener:
      def open(self, req, timeout=None):
        raise TrackedHttpError(
            req.full_url,
            422,
            "Unprocessable Entity",
            {},
            io.BytesIO(err_json_bytes),
        )

    urllib_client = TrackerHttpClient(
        base_url="https://pm.example.com",
        basic_auth=("apikey", secret),
        opener=FailingOpener(),
    )
    resp = urllib_client.request_json("POST", "/api/v3/work_packages", payload={"subject": "x"})
    self.assertFalse(resp.ok)
    self.assertEqual(resp.status_code, 422)
    self.assertTrue(closed_flag["closed"])
    self.assertNotIn(secret, json.dumps(resp.data))
    self.assertNotIn(encoded_auth, json.dumps(resp.data))
    self.assertIn("[REDACTED]", resp.data["message"])

    # Injected transport leaking secrets inside data must also redact before _format_hal_error raises.
    def leaky_json_transport(method, url, headers, body_bytes, timeout):
      if method == "GET" and url.endswith("/api/v3/projects/demo/types"):
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={"_embedded": {"elements": [{"id": 1, "name": "Task"}]}},
        )
      return HttpApiResponse(
          ok=False,
          status_code=422,
          data={"_type": "Error", "message": f"Echo {secret} {encoded_auth}"},
          error="HTTP 422",
      )

    op_provider = OpenProjectTrackerProvider(
        config={"baseUrl": "https://pm.example.com", "project": "demo"},
        http_client=TrackerHttpClient(
            base_url="https://pm.example.com",
            basic_auth=("apikey", secret),
            transport=leaky_json_transport,
        ),
    )
    with self.assertRaises(RuntimeError) as ctx:
      op_provider.create_ticket("Leaky error test")
    self.assertNotIn(secret, str(ctx.exception))
    self.assertNotIn(encoded_auth, str(ctx.exception))
    self.assertIn("[REDACTED]", str(ctx.exception))

    # NBO-4: malformed 200 JSON, URLError, and bearer_token redaction in _execute_urllib.
    class MalformedJsonOpener:
      def open(self, req, timeout=None):
        class _Resp:
          status = 200
          headers = {}
          def read(self):
            return b"{not-json"
          def __enter__(self):
            return self
          def __exit__(self, *a):
            return False
        return _Resp()

    bad_json_resp = TrackerHttpClient(
        base_url="https://pm.example.com",
        bearer_token="bearer-secret-999",
        opener=MalformedJsonOpener(),
    ).request_json("GET", "/api/v3/users/me")
    self.assertFalse(bad_json_resp.ok)
    self.assertEqual(bad_json_resp.status_code, 0)

    class UrlErrOpener:
      def open(self, req, timeout=None):
        raise urllib.error.URLError("connection failed with bearer-secret-999")

    url_err_resp = TrackerHttpClient(
        base_url="https://pm.example.com",
        bearer_token="bearer-secret-999",
        opener=UrlErrOpener(),
    ).request_json("GET", "/api/v3/users/me")
    self.assertFalse(url_err_resp.ok)
    self.assertNotIn("bearer-secret-999", url_err_resp.error)
    self.assertIn("[REDACTED]", url_err_resp.error)

  def test_claim_ticket_fails_closed_when_no_assignee_or_status_resolves(
      self,
  ) -> None:
    """BLOCKER-4: claim_ticket fails closed without issuing a no-op PATCH when /users/me fails and no status is configured."""
    from lib.trackers.http_client import HttpApiResponse, TrackerHttpClient
    from lib.trackers.openproject import OpenProjectTrackerProvider

    patch_calls = 0

    def transport(method, url, headers, body_bytes, timeout):
      nonlocal patch_calls
      if method == "GET" and url.endswith("/api/v3/work_packages/42"):
        return HttpApiResponse(
            ok=True, status_code=200, data=_op_wp(42, "Unclaimable", lock_version=2)
        )
      if method == "GET" and url.endswith("/api/v3/users/me"):
        return HttpApiResponse(ok=False, status_code=403, error="Forbidden")
      if method == "PATCH":
        patch_calls += 1
        return HttpApiResponse(ok=True, status_code=200, data=_op_wp(42, "Oops"))
      return HttpApiResponse(ok=False, status_code=404, error="Not found")

    provider = OpenProjectTrackerProvider(
        config={"baseUrl": "https://pm.example.com", "project": "demo"},
        http_client=TrackerHttpClient(
            base_url="https://pm.example.com",
            basic_auth=("apikey", "tok"),
            transport=transport,
        ),
    )
    res = provider.claim_ticket("OP-42")
    self.assertFalse(res["claimed"])
    self.assertFalse(res["conflict"])
    self.assertEqual(patch_calls, 0)
    self.assertIn("assignee", res["error"].lower())

  def test_activity_comment_ingestion_create_id_relation_errors_and_search_op_id(
      self,
  ) -> None:
    """NBO-1, NBO-3, NBO-5: Ingest non-empty Activity comments, validate created ID and relations, normalize OP-<N> search, and reject empty host."""
    import urllib.parse
    from lib.trackers.http_client import (
        HttpApiResponse,
        TrackerHttpClient,
        build_tracker_api_url,
    )
    from lib.trackers.openproject import OpenProjectTrackerProvider

    # NBO-5: reject empty hostname like https://:443
    with self.assertRaises(ValueError):
      build_tracker_api_url("https://:443", "/api/v3/users/me")

    # NBO-1: _type == 'Activity' with non-empty comment.raw is ingested; empty is skipped.
    # NBO-5: search_open('OP-42') sends numeric '42' to subjectOrId filter.
    seen_search_filters = []

    def transport(method, url, headers, body_bytes, timeout):
      if method == "GET" and url.endswith("/api/v3/work_packages/42"):
        return HttpApiResponse(ok=True, status_code=200, data=_op_wp(42, "Combined activity"))
      if method == "GET" and "/api/v3/work_packages/42/activities" in url:
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={
                "total": 2,
                "count": 2,
                "_embedded": {
                    "elements": [
                        {
                            "_type": "Activity",
                            "id": 1,
                            "comment": {"raw": "   "},
                            "_links": {"user": {"title": "System"}},
                        },
                        {
                            "_type": "Activity",
                            "id": 2,
                            "comment": {"raw": "Status changed with scope note."},
                            "createdAt": "2026-12-03T00:00:00Z",
                            "_links": {"user": {"title": "Lead"}},
                        },
                    ]
                },
            },
        )
      if method == "GET" and "/api/v3/projects/demo/work_packages" in url:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        seen_search_filters.append(json.loads(qs["filters"][0]))
        return HttpApiResponse(
            ok=True,
            status_code=200,
            data={
                "total": 1,
                "count": 1,
                "_embedded": {"elements": [_op_wp(42, "Combined activity")]},
            },
        )
      return HttpApiResponse(ok=False, status_code=404, error="Not found")

    provider = OpenProjectTrackerProvider(
        config={"baseUrl": "https://pm.example.com", "project": "demo"},
        http_client=TrackerHttpClient(
            base_url="https://pm.example.com",
            basic_auth=("apikey", "tok"),
            transport=transport,
        ),
    )
    detail = provider.fetch_ticket("OP-42")
    self.assertIsNotNone(detail)
    self.assertEqual(len(detail.comments), 1)
    self.assertEqual(detail.comments[0]["body"], "Status changed with scope note.")

    found = provider.search_open("OP-42")
    self.assertEqual([f.ticket_id for f in found], ["OP-42"])
    self.assertEqual(
        seen_search_filters[0][1]["subjectOrId"]["values"], ["42"]
    )

    # NBO-3: create_ticket raises on missing ID or failed blocked_by relation POST.
    def missing_id_transport(method, url, headers, body_bytes, timeout):
      if method == "GET" and url.endswith("/api/v3/projects/demo/types"):
        return HttpApiResponse(
            ok=True, status_code=200, data={"_embedded": {"elements": [{"id": 1, "name": "Task"}]}}
        )
      if method == "POST" and url.endswith("/api/v3/work_packages"):
        return HttpApiResponse(ok=True, status_code=201, data={"subject": "No ID"})
      return HttpApiResponse(ok=False, status_code=404, error="Not found")

    bad_id_provider = OpenProjectTrackerProvider(
        config={"baseUrl": "https://pm.example.com", "project": "demo"},
        http_client=TrackerHttpClient(
            base_url="https://pm.example.com",
            basic_auth=("apikey", "tok"),
            transport=missing_id_transport,
        ),
    )
    with self.assertRaises(RuntimeError) as ctx_id:
      bad_id_provider.create_ticket("Missing ID")
    self.assertIn("id", str(ctx_id.exception).lower())

    def failed_rel_transport(method, url, headers, body_bytes, timeout):
      if method == "GET" and url.endswith("/api/v3/projects/demo/types"):
        return HttpApiResponse(
            ok=True, status_code=200, data={"_embedded": {"elements": [{"id": 1, "name": "Task"}]}}
        )
      if method == "POST" and url.endswith("/api/v3/work_packages"):
        return HttpApiResponse(ok=True, status_code=201, data=_op_wp(200, "With bad rel"))
      if method == "POST" and url.endswith("/api/v3/work_packages/10/relations"):
        return HttpApiResponse(ok=False, status_code=422, error="Circular dependency")
      return HttpApiResponse(ok=False, status_code=404, error="Not found")

    bad_rel_provider = OpenProjectTrackerProvider(
        config={"baseUrl": "https://pm.example.com", "project": "demo"},
        http_client=TrackerHttpClient(
            base_url="https://pm.example.com",
            basic_auth=("apikey", "tok"),
            transport=failed_rel_transport,
        ),
    )
    with self.assertRaises(RuntimeError) as ctx_rel:
      bad_rel_provider.create_ticket("With bad rel", blocked_by=["OP-10"])
    self.assertIn("OP-10", str(ctx_rel.exception))

  def test_intake_gate_formats_non_ref_http_409_claim_collision(self) -> None:
    """NBO-4: run_intake_gate emits clear non-ref REMOTE_TICKET_COLLISION when claim_ticket hits HTTP 409."""
    import subprocess
    from unittest import mock
    from lib.gates.intake_gates import IntakeGateRequest, run_intake_gate

    with tempfile.TemporaryDirectory() as tmpdir:
      repo_dir = os.path.join(tmpdir, "repo")
      lock_dir = os.path.join(tmpdir, "locks")
      os.makedirs(os.path.join(repo_dir, ".workflow"), exist_ok=True)
      subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
      subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo_dir, check=True, capture_output=True)
      subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True, capture_output=True)
      subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=repo_dir, check=True, capture_output=True)
      with open(os.path.join(repo_dir, ".git", "info", "exclude"), "a", encoding="utf-8") as fh:
        fh.write(".workflow/state/\n.workflow/archive/\n")
      with open(os.path.join(repo_dir, ".workflow", "config.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "forge": {"provider": "pure_git"},
                "tracker": {"provider": "openproject", "baseUrl": "https://pm.example.com", "project": "demo"},
            },
            fh,
        )
      subprocess.run(["git", "add", ".workflow/config.json"], cwd=repo_dir, check=True, capture_output=True)
      subprocess.run(["git", "commit", "-m", "chore: init"], cwd=repo_dir, check=True, capture_output=True)

      class CollidingTracker:
        provider_name = "openproject"
        last_raw_issue = None
        def check_remote_conflict(self, ticket_id):
          return {"conflict": False, "hosting_mode": "OPENPROJECT", "assignees": [], "labels": []}
        def check_dependencies(self, ticket_id):
          return {"blocked": False, "blocking_count": 0, "open_blockers": [], "hosting_mode": "OPENPROJECT"}
        def claim_ticket(self, ticket_id):
          return {
              "claimed": False,
              "conflict": True,
              "reason": "REMOTE_CLAIM_CONFLICT",
              "ticket_id": ticket_id,
              "assignees": ["Bob"],
              "error": "lockVersion conflict",
          }

      with mock.patch(
          "lib.gates.intake_gates.resolve_tracker_provider",
          return_value=CollidingTracker(),
      ):
        failure = run_intake_gate(
            IntakeGateRequest(repo_root=repo_dir, ticket="OP-42", lock_dir=lock_dir)
        )
      self.assertIsNotNone(failure)
      self.assertEqual(failure.code, "REMOTE_TICKET_COLLISION")
      self.assertIn("REMOTE_CLAIM_CONFLICT", failure.trigger)
      self.assertIn("Bob", failure.trigger)
      self.assertNotIn("Remote claim ref already exists", failure.trigger)


_LIVE_OPENPROJECT_ENABLED = (
    os.environ.get("MAKEFLOW_RUN_OPENPROJECT_INTEGRATION") == "1"
    and bool(os.environ.get("OPENPROJECT_BASE_URL", "").strip())
    and bool(os.environ.get("OPENPROJECT_API_TOKEN", "").strip())
)


@unittest.skipUnless(
    _LIVE_OPENPROJECT_ENABLED,
    "Opt-in Tier 2 live OpenProject integration test (set MAKEFLOW_RUN_OPENPROJECT_INTEGRATION=1, OPENPROJECT_BASE_URL, OPENPROJECT_API_TOKEN).",
)
class TestOpenProjectLiveIntegration(unittest.TestCase):
  """Tier 2 opt-in live OpenProject integration tests excluded from default make test (SCAR-TEST-0008)."""

  def test_live_list_backlog_smoke(self) -> None:
    """Queries live OpenProject instance backlog when explicitly enabled."""
    from lib.trackers.openproject import OpenProjectTrackerProvider

    provider = OpenProjectTrackerProvider(
        config={
            "baseUrl": os.environ["OPENPROJECT_BASE_URL"],
            "project": os.environ.get("OPENPROJECT_PROJECT", ""),
            "tokenEnvVar": "OPENPROJECT_API_TOKEN",
        }
    )
    items = provider.list_backlog(status="OPEN")
    self.assertIsInstance(items, list)


if __name__ == "__main__":
  unittest.main()

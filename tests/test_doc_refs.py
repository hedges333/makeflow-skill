#!/usr/bin/env python3
"""Hermetic unit tests for centralized documentation reference freshness tracker (GH-830)."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)


def _write_json(path: Path, payload: object) -> None:
  """Writes formatted JSON to ``path``, creating parent directories."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _write_text(path: Path, content: str) -> None:
  """Writes UTF-8 text to ``path``, creating parent directories."""
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(content, encoding="utf-8")


def _build_sample_repo(root: Path) -> None:
  """Populates a realistic hermetic mini-repository covering all four scope types."""
  # 1. Bundled language scar JSON
  _write_json(
      root / "skills" / "makeflow" / "data" / "scars" / "python" / "SCAR-LANG-PYTHON-DATA-0001.json",
      {
          "id": "SCAR-LANG-PYTHON-DATA-0001",
          "languages": ["python"],
          "frameworks": [],
          "license": "PSF-2.0",
          "reference_source": "Python 3 Docs",
          "reference_url": "https://docs.python.org/3/library/decimal.html",
      },
  )
  # 2. Bundled framework-tagged scar JSON
  _write_json(
      root / "skills" / "makeflow" / "data" / "scars" / "javascript" / "SCAR-LANG-JAVASCRIPT-UI-0001.json",
      {
          "id": "SCAR-LANG-JAVASCRIPT-UI-0001",
          "languages": ["javascript"],
          "frameworks": ["react"],
          "license": "MIT",
          "reference_source": "React Docs",
          "reference_url": "https://react.dev/reference/react/useEffect",
      },
  )
  # 3. Polyglot Markdown guide with curated links + fenced/example URLs to ignore
  _write_text(
      root / "skills" / "makeflow" / "references" / "polyglot" / "python.md",
      "# Python Guide\n\n"
      "Read [Python 3 Docs](https://docs.python.org/3/library/decimal.html) and "
      "[Ruff Rules](https://docs.astral.sh/ruff/rules/).\n"
      "Ignore inline code `https://ignored-inline.invalid/foo` and "
      "[Localhost](http://localhost:8000/docs) and "
      "[Example](https://example.com/demo).\n\n"
      "```python\n"
      "URL = 'https://ignored-fence.invalid/bar'\n"
      "```\n",
  )
  # 4. Framework Markdown guide
  _write_text(
      root / "skills" / "makeflow" / "references" / "frameworks" / "react.md",
      "# React Guide\n\n"
      "- [React Reference](https://react.dev/reference/react/useEffect)\n"
      "- [React Compiler](https://react.dev/learn/react-compiler)\n",
  )
  # 5. Compliance pack manifest + scar JSON
  _write_json(
      root / "packs" / "nist-ssdf" / "pack.json",
      {
          "id": "nist-ssdf",
          "name": "NIST SSDF Pack",
          "kind": "compliance",
          "version": "1.0.0",
          "languages": ["universal"],
          "license": "Public-Domain",
          "provenance": {
              "standard": "NIST SP 800-218",
              "url": "https://csrc.nist.gov/pubs/sp/800/218/final",
          },
          "watchlist": {
              "upstream_repos": [],
              "upstream_docs": [
                  {
                      "url": "https://csrc.nist.gov/pubs/sp/800/218/final",
                      "role": "normative",
                  },
                  {
                      "url": "https://csrc.nist.gov/pubs/sp/800/218/r1/ipd",
                      "role": "revision_watch",
                  },
                  {
                      "url": "https://csrc.nist.gov/pubs/sp/800/218a/final",
                      "role": "companion_profile",
                  },
              ],
          },
      },
  )
  _write_json(
      root / "packs" / "nist-ssdf" / "scars" / "SCAR-PACK-NIST-SSDF-0001.json",
      {
          "id": "SCAR-PACK-NIST-SSDF-0001",
          "languages": ["universal"],
          "license": "Public-Domain",
          "reference_source": "NIST SP 800-218 v1.1",
          "reference_url": "https://csrc.nist.gov/pubs/sp/800/218/final",
      },
  )
  # 6. App/MCP pack manifest + scar JSON (without explicit role to test inference)
  _write_json(
      root / "packs" / "blender-mcp" / "pack.json",
      {
          "id": "blender-mcp",
          "name": "Blender MCP Pack",
          "kind": "application_mcp",
          "version": "1.0.0",
          "languages": ["python"],
          "applications": ["blender"],
          "license": "MIT",
          "watchlist": {
              "upstream_repos": [
                  {"repo": "blender/blender", "last_reviewed_tag": "v5.0.0"}
              ],
              "upstream_docs": [
                  {"url": "https://docs.blender.org/api/current/"}
              ],
          },
      },
  )
  _write_json(
      root / "packs" / "blender-mcp" / "scars" / "SCAR-PACK-BLENDER-0001.json",
      {
          "id": "SCAR-PACK-BLENDER-0001",
          "languages": ["python"],
          "license": "MIT",
          "reference_source": "Blender Python API",
          "reference_url": "https://docs.blender.org/api/current/",
      },
  )


class TestDocRefsSharedHelpersAndHarvester(unittest.TestCase):
  """Verifies shared freshness helpers, WatchlistDoc role support, and deterministic harvesting."""

  def test_freshness_exposes_public_transport_helpers(self) -> None:
    """lib.packs.freshness exposes public validate_http_url, default_http_transport, and parse_iso_utc_date."""
    from lib.packs.freshness import (
        default_http_transport,
        parse_iso_utc_date,
        validate_http_url,
    )

    self.assertEqual(
        validate_http_url("https://docs.python.org/3/"),
        ("https", "docs.python.org"),
    )
    self.assertTrue(callable(default_http_transport))
    parsed = parse_iso_utc_date("2026-12-29T12:00:00Z")
    self.assertIsNotNone(parsed)
    assert parsed is not None
    self.assertEqual(parsed.isoformat(), "2026-12-29")

  def test_watchlist_doc_optional_role_validation(self) -> None:
    """WatchlistDoc accepts valid optional role values and rejects unknown role strings."""
    from lib.packs.manifest import (
        PackValidationError,
        validate_pack_manifest_dict,
    )

    base = {
        "id": "demo-pack",
        "name": "Demo Pack",
        "kind": "compliance",
        "version": "1.0.0",
        "languages": ["universal"],
        "license": "MIT",
        "watchlist": {
            "upstream_docs": [
                {"url": "https://csrc.nist.gov/pubs/sp/800/218/final", "role": "normative"},
                {"url": "https://csrc.nist.gov/pubs/sp/800/218/r1/ipd", "role": "revision_watch"},
                {"url": "https://csrc.nist.gov/pubs/sp/800/218a/final"},
            ]
        },
    }
    manifest = validate_pack_manifest_dict(base)
    assert manifest.watchlist is not None
    self.assertEqual(manifest.watchlist.upstream_docs[0].role, "normative")
    self.assertEqual(manifest.watchlist.upstream_docs[1].role, "revision_watch")
    self.assertIsNone(manifest.watchlist.upstream_docs[2].role)

    bad = dict(base)
    bad["watchlist"] = {
        "upstream_docs": [
            {"url": "https://csrc.nist.gov/pubs/sp/800/218/final", "role": "bogus_role"}
        ]
    }
    with self.assertRaises(PackValidationError) as ctx:
      validate_pack_manifest_dict(bad)
    self.assertIn("role", str(ctx.exception))

  def test_harvest_doc_references_all_layers_and_excludes_fenced_and_local_urls(self) -> None:
    """Harvests URLs, exact file lineage, scopes, and link roles across all four Makeflow layers."""
    from lib.doc_refs import harvest_doc_references

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _build_sample_repo(root)

      harvested = harvest_doc_references(root)
      by_url = {link.url: link for link in harvested.links}

      # Ignored URLs must not appear
      self.assertNotIn("https://ignored-fence.invalid/bar", by_url)
      self.assertNotIn("https://ignored-inline.invalid/foo", by_url)
      self.assertNotIn("http://localhost:8000/docs", by_url)
      self.assertNotIn("https://example.com/demo", by_url)

      # Shared Python URL cited by both scar JSON and polyglot MD
      py_url = "https://docs.python.org/3/library/decimal.html"
      self.assertIn(py_url, by_url)
      self.assertEqual(by_url[py_url].scope_types, ("language",))
      self.assertEqual(by_url[py_url].scope_keys, ("python",))
      self.assertEqual(by_url[py_url].license, "PSF-2.0")
      py_sources = sorted(
          (src.rel_path, src.file_kind, src.scope_type, src.scope_key)
          for src in harvested.sources
          if src.url == py_url
      )
      self.assertEqual(
          py_sources,
          [
              (
                  "skills/makeflow/data/scars/python/SCAR-LANG-PYTHON-DATA-0001.json",
                  "json",
                  "language",
                  "python",
              ),
              (
                  "skills/makeflow/references/polyglot/python.md",
                  "md",
                  "language",
                  "python",
              ),
          ],
      )

      # Framework + language URL
      react_url = "https://react.dev/reference/react/useEffect"
      self.assertIn(react_url, by_url)
      self.assertEqual(by_url[react_url].scope_types, ("framework", "language"))
      self.assertEqual(by_url[react_url].scope_keys, ("javascript", "react"))

      # Compliance pack normative, revision_watch, and companion_profile roles
      nist_final = "https://csrc.nist.gov/pubs/sp/800/218/final"
      nist_ipd = "https://csrc.nist.gov/pubs/sp/800/218/r1/ipd"
      nist_218a = "https://csrc.nist.gov/pubs/sp/800/218a/final"
      self.assertEqual(by_url[nist_final].link_role, "normative")
      self.assertEqual(by_url[nist_final].scope_types, ("compliance",))
      self.assertEqual(by_url[nist_final].scope_keys, ("nist-ssdf",))
      self.assertEqual(by_url[nist_ipd].link_role, "revision_watch")
      self.assertEqual(by_url[nist_218a].link_role, "companion_profile")

      # App/MCP pack upstream repo and doc
      self.assertIn("https://github.com/blender/blender", by_url)
      self.assertEqual(
          by_url["https://github.com/blender/blender"].scope_types, ("app_mcp",)
      )
      self.assertEqual(
          by_url["https://github.com/blender/blender"].scope_keys, ("blender-mcp",)
      )
      self.assertIn("https://docs.blender.org/api/current/", by_url)

  def test_sync_preserves_existing_freshness_metadata_and_prunes_removed_urls(self) -> None:
    """sync_doc_references preserves prior check fields for retained URLs and drops removed URLs."""
    from lib.doc_refs import sync_doc_references

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _build_sample_repo(root)
      ledger_path = root / ".workflow" / "doc_references.json"

      # Pre-seed ledger with retained URL metadata + one obsolete URL
      _write_json(
          ledger_path,
          {
              "schema_version": 1,
              "links": {
                  "https://docs.python.org/3/library/decimal.html": {
                      "url": "https://docs.python.org/3/library/decimal.html",
                      "scope_types": ["language"],
                      "scope_keys": ["python"],
                      "link_role": "reference",
                      "license": "PSF-2.0",
                      "http_status": 200,
                      "final_url": "https://docs.python.org/3/library/decimal.html",
                      "redirected": False,
                      "etag": '"abc123"',
                      "content_sha256": "a" * 64,
                      "source_last_modified": "2026-10-01T00:00:00Z",
                      "content_changed_detected_at": None,
                      "last_checked_at": "2026-12-01T00:00:00Z",
                      "last_incorporated_at": "2026-12-01T00:00:00Z",
                      "lifecycle_status": None,
                      "previous_lifecycle_status": None,
                      "lifecycle_transition": None,
                      "lifecycle_detail": None,
                      "status": "OK",
                  },
                  "https://obsolete.invalid/removed": {
                      "url": "https://obsolete.invalid/removed",
                      "scope_types": ["language"],
                      "scope_keys": ["old"],
                      "link_role": "reference",
                      "license": None,
                      "http_status": 404,
                      "status": "BROKEN",
                  },
              },
              "sources": [],
          },
      )

      result = sync_doc_references(root, ledger_path=ledger_path)
      self.assertGreater(result.total_links, 0)
      self.assertEqual(result.removed_links, 1)

      saved = json.loads(ledger_path.read_text(encoding="utf-8"))
      self.assertEqual(saved["schema_version"], 1)
      self.assertNotIn("https://obsolete.invalid/removed", saved["links"])
      # Retained check metadata survived sync
      py_entry = saved["links"]["https://docs.python.org/3/library/decimal.html"]
      self.assertEqual(py_entry["http_status"], 200)
      self.assertEqual(py_entry["etag"], '"abc123"')
      self.assertEqual(py_entry["status"], "OK")
      # Newly added URL starts UNCHECKED
      ruff_entry = saved["links"]["https://docs.astral.sh/ruff/rules/"]
      self.assertEqual(ruff_entry["status"], "UNCHECKED")
      self.assertIsNone(ruff_entry["last_checked_at"])
      # Deterministic sorted key order
      self.assertEqual(list(saved["links"].keys()), sorted(saved["links"].keys()))


class TestDocRefsLedgerAndSqliteStore(unittest.TestCase):
  """Verifies two-table SQLite compilation, FK cascades, parity checks, and SQL queries."""

  def test_build_db_creates_normalized_tables_enforces_fks_and_passes_check(self) -> None:
    """build_doc_refs_db compiles doc_links and doc_link_sources with FK enforcement and parity."""
    from lib.doc_refs import (
        DocRefError,
        build_doc_refs_db,
        open_doc_refs_db,
        query_doc_refs,
        sync_doc_references,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _build_sample_repo(root)
      ledger_path = root / ".workflow" / "doc_references.json"
      db_path = root / ".workflow" / "doc_references.db"

      sync_result = sync_doc_references(root, ledger_path=ledger_path)
      build_result = build_doc_refs_db(ledger_path, db_path)
      self.assertEqual(build_result.total_links, sync_result.total_links)
      self.assertEqual(build_result.total_sources, sync_result.total_sources)
      self.assertTrue(db_path.is_file())

      # Parity check succeeds read-only
      check_result = build_doc_refs_db(ledger_path, db_path, check_only=True)
      self.assertEqual(check_result.total_links, sync_result.total_links)

      # Query by scope_type and scope_key
      compliance_rows = query_doc_refs(db_path, scope_type="compliance", scope_key="nist-ssdf")
      compliance_urls = {row["url"] for row in compliance_rows}
      self.assertEqual(
          compliance_urls,
          {
              "https://csrc.nist.gov/pubs/sp/800/218/final",
              "https://csrc.nist.gov/pubs/sp/800/218/r1/ipd",
              "https://csrc.nist.gov/pubs/sp/800/218a/final",
          },
      )
      final_row = next(
          r for r in compliance_rows if r["url"] == "https://csrc.nist.gov/pubs/sp/800/218/final"
      )
      self.assertEqual(
          sorted(final_row["affected_files"]),
          [
              "packs/nist-ssdf/pack.json",
              "packs/nist-ssdf/scars/SCAR-PACK-NIST-SSDF-0001.json",
          ],
      )

      # Query by derived file path
      py_md_rows = query_doc_refs(
          db_path, rel_path="skills/makeflow/references/polyglot/python.md"
      )
      self.assertEqual(
          sorted(row["url"] for row in py_md_rows),
          [
              "https://docs.astral.sh/ruff/rules/",
              "https://docs.python.org/3/library/decimal.html",
          ],
      )

      # Verify PRAGMA foreign_keys = ON and ON DELETE CASCADE
      conn = open_doc_refs_db(db_path)
      try:
        fk_enabled = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        self.assertEqual(fk_enabled, 1)
        conn.execute(
            "DELETE FROM doc_links WHERE url = ?",
            ("https://docs.python.org/3/library/decimal.html",),
        )
        conn.commit()
        orphan_count = conn.execute(
            "SELECT COUNT(*) FROM doc_link_sources WHERE url = ?",
            ("https://docs.python.org/3/library/decimal.html",),
        ).fetchone()[0]
        self.assertEqual(orphan_count, 0)
      finally:
        conn.close()

      # Now parity check must fail closed because DB drifted from JSON ledger
      with self.assertRaises(DocRefError) as ctx:
        build_doc_refs_db(ledger_path, db_path, check_only=True)
      self.assertIn("drift", str(ctx.exception).lower())


class TestDocRefsProberAndDatePriority(unittest.TestCase):
  """Verifies zero-LLM GitHub/HTTP/HTML probing, date priority, ETag/SHA-256 drift, and broken links."""

  def test_github_repo_and_file_probing_with_scoped_token(self) -> None:
    """Probes GitHub repo release date, commit fallback, and file path commit date while scoping Bearer token."""
    from lib.doc_refs import check_doc_references, load_ledger, sync_doc_references
    from lib.packs.freshness import HttpResponse

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _write_text(
          root / "skills" / "makeflow" / "references" / "polyglot" / "python.md",
          "- [Repo Release](https://github.com/org/released)\n"
          "- [Repo Commits](https://github.com/org/unreleased)\n"
          "- [Repo File](https://github.com/org/docs/blob/main/guide/intro.md)\n"
          "- [Non GitHub](https://docs.python.org/3/)\n",
      )
      ledger_path = root / ".workflow" / "doc_references.json"
      sync_doc_references(root, ledger_path=ledger_path)

      seen_auth_hosts = []

      def fake_http(method: str, url: str, headers: dict, timeout: float) -> HttpResponse:
        if "Authorization" in headers:
          seen_auth_hosts.append(url)
        if url == "https://api.github.com/repos/org/released/releases/latest":
          body = json.dumps({
              "tag_name": "v2.0.0",
              "published_at": "2026-11-15T10:30:00Z",
          }).encode("utf-8")
          return HttpResponse(200, {"Content-Type": "application/json"}, body, url)
        if url == "https://api.github.com/repos/org/unreleased/releases/latest":
          return HttpResponse(404, {}, b"{}", url)
        if url == "https://api.github.com/repos/org/unreleased/commits?per_page=1":
          body = json.dumps([
              {"sha": "abcdef123456", "commit": {"committer": {"date": "2026-12-01T08:00:00Z"}}}
          ]).encode("utf-8")
          return HttpResponse(200, {"Content-Type": "application/json"}, body, url)
        if url == "https://api.github.com/repos/org/docs/commits?path=guide/intro.md&sha=main&per_page=1":
          body = json.dumps([
              {"sha": "999999aaaa", "commit": {"committer": {"date": "2026-12-10T12:45:00Z"}}}
          ]).encode("utf-8")
          return HttpResponse(200, {"Content-Type": "application/json"}, body, url)
        if url == "https://docs.python.org/3/":
          return HttpResponse(
              200,
              {"Last-Modified": "Mon, 14 Dec 2026 09:00:00 GMT", "ETag": '"py-etag-1"'},
              b"<html><body>Python Docs</body></html>",
              url,
          )
        raise AssertionError(f"Unexpected URL: {method} {url}")

      summary = check_doc_references(
          ledger_path,
          http_client=fake_http,
          today_iso="2026-12-29T18:00:00Z",
          github_token="secret-gh-token",
          force=True,
      )
      self.assertEqual(summary.checked_count, 4)
      # Token must ONLY ever be sent to api.github.com
      self.assertTrue(seen_auth_hosts)
      for auth_url in seen_auth_hosts:
        self.assertTrue(auth_url.startswith("https://api.github.com/"), auth_url)

      ledger = load_ledger(ledger_path)
      self.assertEqual(
          ledger.links["https://github.com/org/released"].source_last_modified,
          "2026-11-15T10:30:00Z",
      )
      self.assertEqual(
          ledger.links["https://github.com/org/unreleased"].source_last_modified,
          "2026-12-01T08:00:00Z",
      )
      self.assertEqual(
          ledger.links["https://github.com/org/docs/blob/main/guide/intro.md"].source_last_modified,
          "2026-12-10T12:45:00Z",
      )
      py_rec = ledger.links["https://docs.python.org/3/"]
      self.assertEqual(py_rec.source_last_modified, "2026-12-14T09:00:00Z")
      self.assertEqual(py_rec.etag, '"py-etag-1"')
      self.assertEqual(py_rec.status, "OK")

  def test_html_date_fallback_priority_etag_sha256_drift_and_broken_links(self) -> None:
    """Extracts HTML metadata dates in priority order, detects SHA-256/ETag drift, 304, and 404 BROKEN."""
    from lib.doc_refs import check_doc_references, load_ledger, sync_doc_references
    from lib.packs.freshness import HttpResponse

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _write_text(
          root / "skills" / "makeflow" / "references" / "polyglot" / "rust.md",
          "- [Meta](https://docs.example.test/meta)\n"
          "- [JsonLD](https://docs.example.test/jsonld)\n"
          "- [TimeTag](https://docs.example.test/timetag)\n"
          "- [HashOnly](https://docs.example.test/hashonly)\n"
          "- [NotModified](https://docs.example.test/notmod)\n"
          "- [Broken](https://docs.example.test/missing)\n",
      )
      ledger_path = root / ".workflow" / "doc_references.json"
      sync_doc_references(root, ledger_path=ledger_path)

      phase = {"round": 1}

      def fake_http(method: str, url: str, headers: dict, timeout: float) -> HttpResponse:
        if url == "https://docs.example.test/meta":
          html = (
              '<html><head><meta property="article:modified_time" content="2026-10-05T14:00:00Z">'
              '<script type="application/ld+json">{"dateModified":"2025-01-01T00:00:00Z"}</script>'
              "</head><body><time datetime='2024-01-01'>old</time></body></html>"
          ).encode("utf-8")
          return HttpResponse(200, {"Content-Type": "text/html"}, html, url)
        if url == "https://docs.example.test/jsonld":
          html = (
              '<html><head><script type="application/ld+json">'
              '{"@context":"https://schema.org","dateModified":"2026-11-20T05:30:00Z"}'
              "</script></head><body><time datetime='2024-01-01'>old</time></body></html>"
          ).encode("utf-8")
          return HttpResponse(200, {"Content-Type": "text/html"}, html, url)
        if url == "https://docs.example.test/timetag":
          html = b'<html><body><time datetime="2026-12-02">Dec 2</time></body></html>'
          return HttpResponse(200, {"Content-Type": "text/html"}, html, url)
        if url == "https://docs.example.test/hashonly":
          body = b"<html><body>v1 content</body></html>" if phase["round"] == 1 else b"<html><body>v2 changed</body></html>"
          return HttpResponse(200, {"Content-Type": "text/html"}, body, url)
        if url == "https://docs.example.test/notmod":
          if headers.get("If-None-Match") == '"stable-v1"':
            return HttpResponse(304, {"ETag": '"stable-v1"'}, b"", url)
          return HttpResponse(200, {"ETag": '"stable-v1"'}, b"<html><body>stable</body></html>", url)
        if url == "https://docs.example.test/missing":
          return HttpResponse(404, {}, b"Not Found", url)
        raise AssertionError(f"Unexpected request: {method} {url}")

      # Round 1: establish baselines
      check_doc_references(
          ledger_path,
          http_client=fake_http,
          today_iso="2026-12-01T00:00:00Z",
          force=True,
      )
      ledger1 = load_ledger(ledger_path)
      self.assertEqual(
          ledger1.links["https://docs.example.test/meta"].source_last_modified,
          "2026-10-05T14:00:00Z",
      )
      self.assertEqual(
          ledger1.links["https://docs.example.test/jsonld"].source_last_modified,
          "2026-11-20T05:30:00Z",
      )
      self.assertEqual(
          ledger1.links["https://docs.example.test/timetag"].source_last_modified,
          "2026-12-02T00:00:00Z",
      )
      self.assertEqual(ledger1.links["https://docs.example.test/hashonly"].status, "OK")
      self.assertIsNotNone(ledger1.links["https://docs.example.test/hashonly"].content_sha256)
      self.assertEqual(ledger1.links["https://docs.example.test/missing"].status, "BROKEN")
      self.assertEqual(ledger1.links["https://docs.example.test/missing"].http_status, 404)

      # Round 2: hashonly mutates, notmod returns 304
      phase["round"] = 2
      check_doc_references(
          ledger_path,
          http_client=fake_http,
          today_iso="2026-12-29T12:00:00Z",
          force=True,
      )
      ledger2 = load_ledger(ledger_path)
      changed = ledger2.links["https://docs.example.test/hashonly"]
      self.assertEqual(changed.status, "CHANGED")
      self.assertEqual(changed.content_changed_detected_at, "2026-12-29T12:00:00Z")
      self.assertNotEqual(
          changed.content_sha256,
          ledger1.links["https://docs.example.test/hashonly"].content_sha256,
      )
      notmod = ledger2.links["https://docs.example.test/notmod"]
      self.assertEqual(notmod.status, "OK")
      self.assertEqual(notmod.http_status, 304)


class TestStandardsRevisionAndLifecycleTracking(unittest.TestCase):
  """Verifies canonical redirect detection and standards lifecycle transitions (GH-830 comment)."""

  def test_nist_sp_800_218_draft_promotion_redirect_and_superseded_banner(self) -> None:
    """Detects Initial Public Draft -> Final Public Draft -> Final redirect and Superseded banners."""
    from lib.doc_refs import check_doc_references, load_ledger, sync_doc_references
    from lib.packs.freshness import HttpResponse

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _build_sample_repo(root)
      ledger_path = root / ".workflow" / "doc_references.json"
      sync_doc_references(root, ledger_path=ledger_path)

      v11_url = "https://csrc.nist.gov/pubs/sp/800/218/final"
      ipd_url = "https://csrc.nist.gov/pubs/sp/800/218/r1/ipd"
      ai_url = "https://csrc.nist.gov/pubs/sp/800/218a/final"
      stage = {"num": 1}

      def fake_http(method: str, url: str, headers: dict, timeout: float) -> HttpResponse:
        if url == ai_url:
          # Trivial trailing-slash redirect must NOT trigger revision_available
          return HttpResponse(
              200,
              {"Content-Type": "text/html"},
              b"<html><head><title>NIST SP 800-218A Final</title></head><body><h1>Status: Final</h1></body></html>",
              ai_url + "/",
          )
        if url == v11_url:
          if stage["num"] < 3:
            return HttpResponse(
                200,
                {"Content-Type": "text/html"},
                b"<html><head><title>NIST SP 800-218</title></head><body><h1>SP 800-218 Final</h1></body></html>",
                v11_url,
            )
          return HttpResponse(
              200,
              {"Content-Type": "text/html"},
              b"<html><body><div class='banner'>Superseded by NIST SP 800-218 Rev. 1</div></body></html>",
              v11_url,
          )
        if url == ipd_url:
          if stage["num"] == 1:
            return HttpResponse(
                200,
                {"Content-Type": "text/html"},
                b"<html><body><h1>SP 800-218 Rev. 1</h1><p>Initial Public Draft</p></body></html>",
                ipd_url,
            )
          if stage["num"] == 2:
            return HttpResponse(
                200,
                {"Content-Type": "text/html"},
                b"<html><body><h1>SP 800-218 Rev. 1</h1><p>Final Public Draft</p></body></html>",
                ipd_url,
            )
          return HttpResponse(
              200,
              {"Content-Type": "text/html"},
              b"<html><body><h1>SP 800-218 Rev. 1</h1><p>Status: Final</p></body></html>",
              "https://csrc.nist.gov/pubs/sp/800/218/r1/final",
          )
        raise AssertionError(f"Unexpected URL: {method} {url}")

      # Stage 1: Baseline (v1.1 Final, r1 Initial Public Draft, 218A Final with trivial slash)
      check_doc_references(
          ledger_path,
          scope_type="compliance",
          http_client=fake_http,
          today_iso="2026-12-01T00:00:00Z",
          force=True,
      )
      l1 = load_ledger(ledger_path)
      self.assertEqual(l1.links[v11_url].lifecycle_status, "Final")
      self.assertIsNone(l1.links[v11_url].lifecycle_transition)
      self.assertEqual(l1.links[ipd_url].lifecycle_status, "Initial Public Draft")
      self.assertIsNone(l1.links[ipd_url].lifecycle_transition)
      self.assertFalse(l1.links[ai_url].redirected)
      self.assertIsNone(l1.links[ai_url].lifecycle_transition)

      # Stage 2: IPD advances to Final Public Draft -> status_changed
      stage["num"] = 2
      s2 = check_doc_references(
          ledger_path,
          scope_type="compliance",
          http_client=fake_http,
          today_iso="2026-12-15T00:00:00Z",
          force=True,
      )
      self.assertGreaterEqual(s2.lifecycle_alerts, 1)
      l2 = load_ledger(ledger_path)
      self.assertEqual(l2.links[ipd_url].lifecycle_status, "Final Public Draft")
      self.assertEqual(l2.links[ipd_url].previous_lifecycle_status, "Initial Public Draft")
      self.assertEqual(l2.links[ipd_url].lifecycle_transition, "status_changed")
      self.assertEqual(l2.links[ipd_url].status, "CHANGED")

      # Stage 3: IPD redirects to /r1/final (Final) and v1.1 shows Superseded by -> revision_available
      stage["num"] = 3
      s3 = check_doc_references(
          ledger_path,
          scope_type="compliance",
          http_client=fake_http,
          today_iso="2026-12-29T00:00:00Z",
          force=True,
      )
      self.assertEqual(s3.lifecycle_alerts, 2)
      l3 = load_ledger(ledger_path)
      self.assertTrue(l3.links[ipd_url].redirected)
      self.assertEqual(
          l3.links[ipd_url].final_url,
          "https://csrc.nist.gov/pubs/sp/800/218/r1/final",
      )
      self.assertEqual(l3.links[ipd_url].lifecycle_status, "Final")
      self.assertEqual(l3.links[ipd_url].lifecycle_transition, "revision_available")
      self.assertEqual(l3.links[v11_url].lifecycle_status, "Superseded")
      self.assertEqual(l3.links[v11_url].lifecycle_transition, "revision_available")
      self.assertIn("Superseded by", l3.links[v11_url].lifecycle_detail or "")

  def test_extract_lifecycle_detects_obsoleted_and_withdrawn_hints(self) -> None:
    """extract_html_lifecycle_status detects Obsoleted by and Withdrawn standard markers."""
    from lib.doc_refs import extract_html_lifecycle_status

    obs_status, obs_detail = extract_html_lifecycle_status(
        b"<html><body><p>This document is Obsoleted by RFC 9457.</p></body></html>"
    )
    self.assertEqual(obs_status, "Obsoleted")
    self.assertIn("Obsoleted by RFC 9457", obs_detail or "")

    wd_status, _ = extract_html_lifecycle_status(
        b"<html><body><h2>Document Status: Withdrawn</h2></body></html>"
    )
    self.assertEqual(wd_status, "Withdrawn")


class TestDocRefsReportingCliAndRepoIntegration(unittest.TestCase):
  """Verifies prioritized reports, mark-incorporated, BaseScript CLI, Makefile, and docs."""

  def test_report_prioritizes_filters_and_mark_incorporated_clears_changed_state(self) -> None:
    """report surfaces broken/revision/changed/stale links with affected files and mark-incorporated stamps them."""
    from lib.doc_refs import (
        DocRefError,
        build_doc_refs_db,
        check_doc_references,
        format_doc_refs_report,
        generate_doc_refs_report,
        load_ledger,
        mark_doc_refs_incorporated,
        sync_doc_references,
    )
    from lib.packs.freshness import HttpResponse

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _build_sample_repo(root)
      ledger_path = root / ".workflow" / "doc_references.json"
      db_path = root / ".workflow" / "doc_references.db"
      sync_doc_references(root, ledger_path=ledger_path)

      v11_url = "https://csrc.nist.gov/pubs/sp/800/218/final"
      ipd_url = "https://csrc.nist.gov/pubs/sp/800/218/r1/ipd"
      py_url = "https://docs.python.org/3/library/decimal.html"
      ruff_url = "https://docs.astral.sh/ruff/rules/"
      blender_url = "https://docs.blender.org/api/current/"

      round_num = {"n": 1}

      def fake_http(method: str, url: str, headers: dict, timeout: float) -> HttpResponse:
        if url == ruff_url:
          return HttpResponse(404, {}, b"Not Found", url)
        if url == ipd_url:
          if round_num["n"] == 1:
            return HttpResponse(200, {}, b"<html><body>Initial Public Draft</body></html>", url)
          return HttpResponse(
              200,
              {},
              b"<html><body>Status: Final</body></html>",
              "https://csrc.nist.gov/pubs/sp/800/218/r1/final",
          )
        if url == py_url:
          body = b"<html><body>py v1</body></html>" if round_num["n"] == 1 else b"<html><body>py v2</body></html>"
          return HttpResponse(200, {}, body, url)
        if url == v11_url:
          return HttpResponse(200, {}, b"<html><body><h1>SP 800-218 Final</h1></body></html>", url)
        if url == blender_url:
          return HttpResponse(200, {}, b"<html><body>Blender Docs</body></html>", url)
        if url.startswith("https://api.github.com/"):
          return HttpResponse(
              200,
              {},
              json.dumps({"tag_name": "v5.0.0", "published_at": "2026-06-01T00:00:00Z"}).encode("utf-8"),
              url,
          )
        return HttpResponse(200, {}, b"<html><body>ok</body></html>", url)

      # Round 1 on 2026-01-01
      check_doc_references(
          ledger_path,
          http_client=fake_http,
          today_iso="2026-01-01T00:00:00Z",
          force=True,
      )
      # Round 2 on 2026-06-01 checks only compliance and python (leaving react/blender stale > 90d)
      round_num["n"] = 2
      check_doc_references(
          ledger_path,
          scope_key="nist-ssdf",
          http_client=fake_http,
          today_iso="2026-06-01T00:00:00Z",
          force=True,
      )
      check_doc_references(
          ledger_path,
          scope_key="python",
          http_client=fake_http,
          today_iso="2026-06-01T00:00:00Z",
          force=True,
      )
      build_doc_refs_db(ledger_path, db_path)

      full_report = generate_doc_refs_report(
          ledger_path,
          stale_days=90,
          today_iso="2026-06-01T00:00:00Z",
      )
      statuses = {item.url: item.effective_status for item in full_report.items}
      self.assertEqual(statuses[ruff_url], "BROKEN")
      self.assertEqual(statuses[ipd_url], "CHANGED")
      self.assertEqual(statuses[py_url], "CHANGED")
      self.assertEqual(statuses[blender_url], "STALE")

      broken_only = generate_doc_refs_report(
          ledger_path,
          broken_only=True,
          stale_days=90,
          today_iso="2026-06-01T00:00:00Z",
      )
      self.assertEqual([item.url for item in broken_only.items], [ruff_url])

      changed_only = generate_doc_refs_report(
          ledger_path,
          changed_only=True,
          stale_days=90,
          today_iso="2026-06-01T00:00:00Z",
      )
      self.assertEqual({item.url for item in changed_only.items}, {ipd_url, py_url})

      rendered = format_doc_refs_report(full_report)
      self.assertIn("BROKEN", rendered)
      self.assertIn("revision_available", rendered)
      self.assertIn("packs/nist-ssdf/pack.json", rendered)
      self.assertIn("skills/makeflow/references/polyglot/python.md", rendered)

      # Incorporate changed URLs and verify DB stays in parity
      inc_result = mark_doc_refs_incorporated(
          ledger_path,
          [py_url, ipd_url],
          db_path=db_path,
          today_iso="2026-06-02T00:00:00Z",
      )
      self.assertEqual(inc_result.updated_count, 2)
      updated = load_ledger(ledger_path)
      self.assertEqual(updated.links[py_url].last_incorporated_at, "2026-06-02T00:00:00Z")
      self.assertEqual(updated.links[py_url].status, "OK")
      self.assertEqual(updated.links[ipd_url].status, "OK")
      self.assertIsNone(updated.links[ipd_url].lifecycle_transition)
      build_doc_refs_db(ledger_path, db_path, check_only=True)

      # Unknown URL must fail closed
      with self.assertRaises(DocRefError):
        mark_doc_refs_incorporated(ledger_path, ["https://unknown.example.test/nope"])

  def test_basescript_cli_subcommands_and_thin_script_wrapper(self) -> None:
    """DocRefsScript executes sync, build-db, report, and mark-incorporated cleanly via BaseScript."""
    import io
    import subprocess
    from lib.doc_refs import DocRefsScript

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _build_sample_repo(root)
      ledger_path = root / ".workflow" / "doc_references.json"
      db_path = root / ".workflow" / "doc_references.db"

      out = io.StringIO()
      err = io.StringIO()
      rc = DocRefsScript().execute(
          ["sync", "--repo-root", str(root), "--ledger", str(ledger_path), "--json"],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      sync_json = json.loads(out.getvalue())
      self.assertGreater(sync_json["total_links"], 0)

      out = io.StringIO()
      err = io.StringIO()
      rc = DocRefsScript().execute(
          ["build-db", "--ledger", str(ledger_path), "--db", str(db_path), "--json"],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      self.assertTrue(db_path.is_file())

      out = io.StringIO()
      err = io.StringIO()
      rc = DocRefsScript().execute(
          ["report", "--ledger", str(ledger_path), "--json"],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, err.getvalue())
      rep_json = json.loads(out.getvalue())
      self.assertEqual(rep_json["total_links"], sync_json["total_links"])

      # Invalid scope fails non-zero without sys.exit
      out = io.StringIO()
      err = io.StringIO()
      rc = DocRefsScript().execute(
          ["report", "--ledger", str(ledger_path), "--scope", "invalid_scope"],
          stdout=out,
          stderr=err,
      )
      self.assertNotEqual(rc, 0)

    # Thin wrapper executes --help cleanly
    proc = subprocess.run(
        [sys.executable, os.path.join(_REPO_ROOT, "scripts", "doc_refs.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    self.assertEqual(proc.returncode, 0, proc.stderr)
    self.assertIn("sync", proc.stdout)
    self.assertIn("mark-incorporated", proc.stdout)

  def test_repo_makefile_docs_gitignore_and_synced_ledger_contracts(self) -> None:
    """Repository Makefile, docs/scar-maintenance.md, .gitignore, and .workflow/doc_references.json are wired."""
    from lib.doc_refs import load_ledger

    makefile_text = (Path(_REPO_ROOT) / "Makefile").read_text(encoding="utf-8")
    self.assertIn("check-doc-refs:", makefile_text)
    self.assertIn("test-doc-refs:", makefile_text)

    gitignore_text = (Path(_REPO_ROOT) / ".gitignore").read_text(encoding="utf-8")
    self.assertIn(".workflow/doc_references.db", gitignore_text)

    docs_text = (Path(_REPO_ROOT) / "docs" / "scar-maintenance.md").read_text(
        encoding="utf-8"
    )
    for token in (
        "scripts/doc_refs.py sync",
        "scripts/doc_refs.py build-db",
        "scripts/doc_refs.py check",
        "scripts/doc_refs.py report",
        "scripts/doc_refs.py mark-incorporated",
        "make check-doc-refs",
        "revision_available",
    ):
      self.assertIn(token, docs_text)

    repo_ledger_path = Path(_REPO_ROOT) / ".workflow" / "doc_references.json"
    self.assertTrue(repo_ledger_path.is_file())
    ledger = load_ledger(repo_ledger_path)
    self.assertIn("https://csrc.nist.gov/pubs/sp/800/218/final", ledger.links)
    self.assertIn("https://csrc.nist.gov/pubs/sp/800/218/r1/ipd", ledger.links)
    self.assertEqual(
        ledger.links["https://csrc.nist.gov/pubs/sp/800/218/r1/ipd"].link_role,
        "revision_watch",
    )
    self.assertIn("https://github.com/blender/blender", ledger.links)
    self.assertIn("https://docs.python.org/3/", ledger.links)
    self.assertIn("https://doc.rust-lang.org/std/rc/index.html", ledger.links)
    self.assertEqual(
        ledger.links["https://doc.rust-lang.org/std/rc/index.html"].link_role,
        "reference",
    )


class TestRound1RemediationRegressions(unittest.TestCase):
  """Regression tests for Round 1 blockers (BLOCKER-1..4) and recommended NBOs (NBO-1..3)."""

  def test_blocker1_non_compliance_rc_path_stays_reference_while_compliance_infers_watch(self) -> None:
    """BLOCKER-1: Non-compliance /rc/ paths stay 'reference'; compliance /ipd paths infer 'revision_watch'."""
    from lib.doc_refs import harvest_doc_references

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _write_text(
          root / "skills" / "makeflow" / "references" / "polyglot" / "rust.md",
          "- [Rust Rc](https://doc.rust-lang.org/std/rc/index.html)\n"
          "- [Rust Draft](https://doc.rust-lang.org/reference/draft/notes.html)\n",
      )
      _write_json(
          root / "packs" / "nist-ssdf" / "pack.json",
          {
              "id": "nist-ssdf",
              "name": "NIST SSDF Pack",
              "kind": "compliance",
              "version": "1.0.0",
              "languages": ["universal"],
              "license": "Public-Domain",
              "watchlist": {
                  "upstream_docs": [
                      {"url": "https://csrc.nist.gov/pubs/sp/800/218/r1/ipd"}
                  ]
              },
          },
      )
      harvested = harvest_doc_references(root)
      by_url = {link.url: link for link in harvested.links}
      self.assertEqual(by_url["https://doc.rust-lang.org/std/rc/index.html"].link_role, "reference")
      self.assertEqual(
          by_url["https://doc.rust-lang.org/reference/draft/notes.html"].link_role,
          "reference",
      )
      self.assertEqual(
          by_url["https://csrc.nist.gov/pubs/sp/800/218/r1/ipd"].link_role,
          "revision_watch",
      )

  def test_blocker2_if_modified_since_uses_rfc9110_http_date_format(self) -> None:
    """BLOCKER-2: Outgoing If-Modified-Since header uses RFC 9110 IMF-fixdate GMT format."""
    from lib.doc_refs import check_doc_references, sync_doc_references
    from lib.packs.freshness import HttpResponse

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _write_text(
          root / "skills" / "makeflow" / "references" / "polyglot" / "python.md",
          "- [PyDocs](https://docs.python.org/3/)\n",
      )
      ledger_path = root / ".workflow" / "doc_references.json"
      sync_doc_references(root, ledger_path=ledger_path)

      seen_ims = []

      def fake_http(method: str, url: str, headers: dict, timeout: float) -> HttpResponse:
        if "If-Modified-Since" in headers:
          seen_ims.append(headers["If-Modified-Since"])
          return HttpResponse(304, {"ETag": '"v1"'}, b"", url)
        return HttpResponse(
            200,
            {"Last-Modified": "Mon, 14 Dec 2026 09:00:00 GMT", "ETag": '"v1"'},
            b"<html><body>ok</body></html>",
            url,
        )

      check_doc_references(
          ledger_path,
          http_client=fake_http,
          today_iso="2026-12-15T00:00:00Z",
          force=True,
      )
      check_doc_references(
          ledger_path,
          http_client=fake_http,
          today_iso="2026-12-20T00:00:00Z",
          force=True,
      )
      self.assertEqual(seen_ims, ["Mon, 14 Dec 2026 09:00:00 GMT"])

  def test_blocker3_multi_cycle_drift_after_mark_incorporated_persists_changed_status(self) -> None:
    """BLOCKER-3: Second drift after mark-incorporated stamps new detection time and stays CHANGED on recheck."""
    from lib.doc_refs import (
        check_doc_references,
        load_ledger,
        mark_doc_refs_incorporated,
        sync_doc_references,
    )
    from lib.packs.freshness import HttpResponse

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _write_text(
          root / "skills" / "makeflow" / "references" / "polyglot" / "python.md",
          "- [Doc](https://docs.example.test/hash-cycle)\n",
      )
      ledger_path = root / ".workflow" / "doc_references.json"
      sync_doc_references(root, ledger_path=ledger_path)

      url = "https://docs.example.test/hash-cycle"
      payload = {"body": b"<html><body>v1</body></html>"}

      def fake_http(method: str, req_url: str, headers: dict, timeout: float) -> HttpResponse:
        return HttpResponse(200, {}, payload["body"], req_url)

      # T1: baseline
      check_doc_references(ledger_path, http_client=fake_http, today_iso="2026-01-01T00:00:00Z", force=True)
      # T2: change 1
      payload["body"] = b"<html><body>v2</body></html>"
      check_doc_references(ledger_path, http_client=fake_http, today_iso="2026-02-01T00:00:00Z", force=True)
      self.assertEqual(load_ledger(ledger_path).links[url].status, "CHANGED")
      # T3: mark incorporated
      mark_doc_refs_incorporated(ledger_path, [url], today_iso="2026-03-01T00:00:00Z")
      self.assertEqual(load_ledger(ledger_path).links[url].status, "OK")
      # T4: change 2
      payload["body"] = b"<html><body>v3</body></html>"
      check_doc_references(ledger_path, http_client=fake_http, today_iso="2026-04-01T00:00:00Z", force=True)
      rec_t4 = load_ledger(ledger_path).links[url]
      self.assertEqual(rec_t4.status, "CHANGED")
      self.assertEqual(rec_t4.content_changed_detected_at, "2026-04-01T00:00:00Z")
      # T5: re-check against unchanged v3 before re-incorporation must STAY CHANGED
      check_doc_references(ledger_path, http_client=fake_http, today_iso="2026-04-02T00:00:00Z", force=True)
      rec_t5 = load_ledger(ledger_path).links[url]
      self.assertEqual(rec_t5.status, "CHANGED")
      self.assertEqual(rec_t5.content_changed_detected_at, "2026-04-01T00:00:00Z")

  def test_blocker4_transport_errors_mark_broken_while_non_transport_exceptions_propagate(self) -> None:
    """BLOCKER-4: OSError marks BROKEN (http_status=0) while AssertionError propagates uncaught."""
    from lib.doc_refs import check_doc_references, load_ledger, sync_doc_references
    from lib.packs.freshness import HttpResponse

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _write_text(
          root / "skills" / "makeflow" / "references" / "polyglot" / "python.md",
          "- [Down](https://docs.example.test/down)\n",
      )
      ledger_path = root / ".workflow" / "doc_references.json"
      sync_doc_references(root, ledger_path=ledger_path)

      def os_err_http(method: str, url: str, headers: dict, timeout: float) -> HttpResponse:
        raise OSError("connection refused")

      check_doc_references(
          ledger_path,
          http_client=os_err_http,
          today_iso="2026-12-29T00:00:00Z",
          force=True,
      )
      rec = load_ledger(ledger_path).links["https://docs.example.test/down"]
      self.assertEqual(rec.status, "BROKEN")
      self.assertEqual(rec.http_status, 0)

      def assertion_http(method: str, url: str, headers: dict, timeout: float) -> HttpResponse:
        raise AssertionError("unexpected test URL")

      with self.assertRaises(AssertionError):
        check_doc_references(
            ledger_path,
            http_client=assertion_http,
            today_iso="2026-12-29T00:00:00Z",
            force=True,
        )

  def test_nbo1_nbo2_nbo3_lifecycle_gate_corrupt_ledger_staleness_boundary_and_head_405(self) -> None:
    """NBO-1..3: reference links skip lifecycle alerts, corrupt sync fails closed, staleness aligns, HEAD 405 falls back."""
    from lib.doc_refs import (
        DocRefError,
        check_doc_references,
        generate_doc_refs_report,
        load_ledger,
        sync_doc_references,
    )
    from lib.packs.freshness import HttpResponse

    with tempfile.TemporaryDirectory() as tmpdir:
      root = Path(tmpdir)
      _write_text(
          root / "skills" / "makeflow" / "references" / "polyglot" / "python.md",
          "- [RefDoc](https://docs.example.test/refdoc)\n",
      )
      ledger_path = root / ".workflow" / "doc_references.json"
      sync_doc_references(root, ledger_path=ledger_path)

      # NBO-1 + NBO-3 (HEAD 405 -> GET fallback + general reference page with 'Withdrawn' text)
      calls = []

      def fake_http(method: str, url: str, headers: dict, timeout: float) -> HttpResponse:
        calls.append(method)
        if method == "HEAD":
          return HttpResponse(405, {}, b"", url)
        return HttpResponse(
            200,
            {"Content-Type": "text/html"},
            b"<html><body><h1>Final Notes</h1><p>Withdrawn example in tutorial.</p></body></html>",
            url,
        )

      check_doc_references(
          ledger_path,
          http_client=fake_http,
          today_iso="2026-01-01T00:00:00Z",
          force=True,
      )
      self.assertEqual(calls, ["HEAD", "GET"])
      rec = load_ledger(ledger_path).links["https://docs.example.test/refdoc"]
      self.assertEqual(rec.status, "OK")
      self.assertIsNone(rec.lifecycle_status)
      self.assertIsNone(rec.lifecycle_transition)

      # NBO-3: Exact staleness boundary alignment (age == stale_days)
      # Day 89 (2026-03-31): fresh -> report OK and force=False skips
      rep_89 = generate_doc_refs_report(ledger_path, stale_days=90, today_iso="2026-03-31")
      self.assertEqual(rep_89.items[0].effective_status, "OK")
      calls.clear()
      s_skip = check_doc_references(
          ledger_path,
          http_client=fake_http,
          stale_days=90,
          today_iso="2026-03-31",
          force=False,
      )
      self.assertEqual(s_skip.checked_count, 0)
      self.assertEqual(s_skip.skipped_count, 1)
      self.assertEqual(calls, [])

      # Day 90 (2026-04-01): stale -> report STALE and force=False probes
      rep_90 = generate_doc_refs_report(ledger_path, stale_days=90, today_iso="2026-04-01")
      self.assertEqual(rep_90.items[0].effective_status, "STALE")
      s_probe = check_doc_references(
          ledger_path,
          http_client=fake_http,
          stale_days=90,
          today_iso="2026-04-01",
          force=False,
      )
      self.assertEqual(s_probe.checked_count, 1)

      # NBO-3: invalid numeric flags fail closed
      with self.assertRaises(DocRefError):
        check_doc_references(ledger_path, http_client=fake_http, timeout_seconds=0)
      with self.assertRaises(DocRefError):
        check_doc_references(ledger_path, http_client=fake_http, stale_days=-1)

      # NBO-2: corrupted ledger fails closed during sync instead of wiping history
      ledger_path.write_text("{corrupt merge conflict <<<", encoding="utf-8")
      with self.assertRaises(DocRefError):
        sync_doc_references(root, ledger_path=ledger_path)

  def test_nbo4_readonly_sqlite_uri_supports_rfc8089_windows_and_posix_paths(self) -> None:
    """NBO-4: _readonly_sqlite_uri produces RFC 8089 file:/// URIs for Windows drive-letter and POSIX paths."""
    from pathlib import PurePosixPath, PureWindowsPath
    from lib.doc_refs.store import _readonly_sqlite_uri

    posix_uri = _readonly_sqlite_uri(PurePosixPath("/tmp/my repo/doc_references.db"))
    self.assertEqual(posix_uri, "file:///tmp/my%20repo/doc_references.db?mode=ro")

    win_uri = _readonly_sqlite_uri(
        PureWindowsPath("C:\\Users\\hedges\\my repo\\doc_references.db")
    )
    self.assertEqual(
        win_uri,
        "file:///C:/Users/hedges/my%20repo/doc_references.db?mode=ro",
    )


if __name__ == "__main__":
  unittest.main()

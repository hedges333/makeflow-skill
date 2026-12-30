#!/usr/bin/env python3
"""Hermetic unit tests for interactive scar maintenance CLI and metadata (GH-357).

Covers lib/scars/metadata.py, lib/scars/maintenance.py, and thin wrapper
scripts/maintain_scars.py using ephemeral TemporaryDirectory SQLite databases
with zero external network or subprocess agent calls (SCAR-TEST-08,
SCAR-TEST-11, SCAR-TEST-45).
"""

import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.base_script import BaseScript
from lib.scars.candidate import count_words_in_sentence, split_into_sentences
from lib.scars.maintenance import (
    MaintainScarsScript,
    validate_maintenance_records,
)
from lib.scars.metadata import (
    _default_targets_for_domain,
    _normalize_workflow_phases,
    extract_scar_metadata,
)
from lib.scars.db import (
    compute_raw_fields_hash,
    enrich_scars_cursor,
    enrich_scars_database,
    init_scars_db_schema,
    query_scars,
    upsert_scar,
)
from lib.scars.ontology import is_framework_scar_id


def _seed_maintenance_db(db_path: str, rows) -> None:
  """Initialize a temporary SQLite DB and insert test scar rows."""
  conn = sqlite3.connect(db_path)
  init_scars_db_schema(conn)
  cur = conn.cursor()
  for row in rows:
    raw_wound = row.get("raw_wound", "Raw wound text.")
    raw_trap = row.get("raw_trap", "Raw trap text.")
    raw_cb = row.get("raw_circuit_breaker", "")
    raw_reflex = row.get("raw_reflex", "Raw reflex text.")
    raw_hash = row.get(
        "raw_hash",
        compute_raw_fields_hash(raw_wound, raw_trap, raw_cb, raw_reflex),
    )
    cur.execute(
        """
        INSERT INTO scars (
            id, ss_id, title, category, category_slug, visibility,
            workflow_phases, ss_targets, mf_targets, applies_when,
            graduation_status, raw_wound, raw_trap, raw_circuit_breaker,
            raw_reflex, raw_hash, wound, trap, circuit_breaker, reflex,
            socratic_probe, source, original_id, keywords, languages,
            active, vetted, override, override_notes
        ) VALUES (
            :id, :ss_id, :title, :category, :category_slug, 'public',
            :workflow_phases, :ss_targets, :mf_targets, :applies_when,
            'graduated', :raw_wound, :raw_trap, :raw_circuit_breaker,
            :raw_reflex, :raw_hash, :wound, :trap, :circuit_breaker, :reflex,
            :socratic_probe, :source, :original_id, :keywords, :languages,
            :active, :vetted, :override, :override_notes
        )
        """,
        {
            "id": row["id"],
            "ss_id": row.get("ss_id", row["id"]),
            "title": row.get("title", "Sample Scar"),
            "category": row.get("category", "ARCH"),
            "category_slug": row.get("category", "ARCH").lower(),
            "workflow_phases": row.get(
                "workflow_phases", '["Target 20: plan", "Target 30: tdd"]'
            ),
            "ss_targets": row.get(
                "ss_targets", '["Target 20: plan", "Target 30: tdd"]'
            ),
            "mf_targets": row.get("mf_targets", "[20, 30]"),
            "applies_when": row.get("applies_when", "Python SQLite worker"),
            "raw_wound": raw_wound,
            "raw_trap": raw_trap,
            "raw_circuit_breaker": raw_cb,
            "raw_reflex": raw_reflex,
            "raw_hash": raw_hash,
            "wound": row.get("wound"),
            "trap": row.get("trap"),
            "circuit_breaker": row.get("circuit_breaker"),
            "reflex": row.get("reflex"),
            "socratic_probe": row.get("socratic_probe"),
            "source": row.get("source", "upstream"),
            "original_id": row.get("original_id"),
            "keywords": json.dumps(row.get("keywords", [])),
            "languages": (
                json.dumps(row["languages"])
                if "languages" in row and row["languages"] is not None
                else None
            ),
            "active": row.get("active", 1),
            "vetted": row.get("vetted", 0),
            "override": row.get("override", 0),
            "override_notes": row.get("override_notes"),
        },
    )
  conn.commit()
  conn.close()


class TestScarMetadata(unittest.TestCase):
  """Preserved unit tests for lib/scars/metadata.py and keyword enrichment (GH-209, GH-364)."""

  def test_extract_scar_metadata_dimensions_and_defaults(self) -> None:
    """Verify languages, frameworks, diagnostics, keywords, and shift-left targets."""
    meta = extract_scar_metadata({
        "id": "SCAR-LANG-PYTHON-SYS-0007",
        "ss_id": "SCAR-SYS-07",
        "title": "Pytest FastAPI Signal Trap Guard",
        "category": "SYS",
        "workflow_phases": '["Target 30: tdd"]',
        "applies_when": "Running Python pytest with SQLite",
        "raw_wound": "Uncaught `SIGTERM` triggers `FileExistsError` and `EADDRINUSE`.",
        "raw_trap": "Ignoring zombie process cleanup.",
        "raw_reflex": "Use `SignalTrap` in Python.",
    })
    self.assertIn("python", meta["languages"])
    self.assertIn("fastapi", meta["frameworks"])
    self.assertIn("pytest", meta["frameworks"])
    self.assertIn("sqlite", meta["frameworks"])
    self.assertIn("SIGTERM", meta["diagnostic_codes"])
    self.assertIn("FileExistsError", meta["diagnostic_codes"])
    self.assertIn("EADDRINUSE", meta["diagnostic_codes"])
    self.assertIn("zombie process", meta["keywords"])
    self.assertIn("SignalTrap", meta["keywords"])
    self.assertNotIn("SCAR-SYS-07", meta["keywords"])
    self.assertEqual(meta["domain_category"], "SYS")
    self.assertIn(30, meta["mf_targets"])

    self.assertEqual(_default_targets_for_domain("ARCH"), [15, 20, 30])
    self.assertEqual(_default_targets_for_domain("GIT"), [50, 60])
    self.assertEqual(_default_targets_for_domain("CI"), [70])
    self.assertIn(
        "Target 30: tdd",
        _normalize_workflow_phases(["T30"], default_fallback=False),
    )

  def test_extract_scar_metadata_excludes_ss_id_from_keywords_and_classification(
      self,
  ) -> None:
    """Verify extract_scar_metadata ignores ss_id and parses 4/5-part canonical IDs (GH-418)."""
    from lib.scars.ontology import normalize_domain_category

    meta = extract_scar_metadata({
        "id": "SCAR-ARCH-0042",
        "ss_id": "SCAR-RIV-42",
        "title": "Boundary Isolation Guard",
        "category": "",
        "raw_wound": "Direct storage calls couple components.",
        "raw_trap": "Skipping a clean interface boundary.",
        "raw_reflex": "Separate storage behind a repository boundary.",
    })
    self.assertIn("SCAR-ARCH-0042", meta["keywords"])
    self.assertNotIn("SCAR-RIV-42", meta["keywords"])
    self.assertEqual(meta["domain_category"], "ARCH")
    self.assertEqual(meta["languages"], ["universal"])
    self.assertNotIn("riverpod", meta["frameworks"])

    # NBO-3: normalize_domain_category extracts domain from 5-part LANG and 4-part tier IDs
    self.assertEqual(
        normalize_domain_category("", scar_id="SCAR-LANG-DART-RIV-0002"), "RIV"
    )
    self.assertEqual(
        normalize_domain_category("", scar_id="SCAR-LOCAL-DATA-0002"), "DATA"
    )
    self.assertEqual(
        normalize_domain_category("", scar_id="SCAR-USER-API-0001"), "API"
    )
    meta_5part = extract_scar_metadata({
        "id": "SCAR-LANG-PYTHON-DB-0005",
        "ss_id": "SCAR-ARCH-05",
        "title": "Query Guard",
        "category": "",
        "raw_wound": "Unbounded query scans.",
        "raw_trap": "Missing index constraint.",
        "raw_reflex": "Add parameterized query index.",
    })
    self.assertEqual(meta_5part["domain_category"], "DB")
    self.assertNotIn("SCAR-ARCH-05", meta_5part["keywords"])

  def test_extract_scar_metadata_matches_canonical_namespaced_framework_ids(
      self,
  ) -> None:
    """Verify _FRAMEWORK_RULES extracts frameworks from canonical SCAR-LANG-* and tier-scoped IDs (GH-434)."""
    positive_cases = (
        ("SCAR-LANG-DART-RIV-0005", "RIV", "riverpod"),
        ("SCAR-LANG-DART-CI-0010", "CI", "github-actions"),
        ("SCAR-LANG-DART-CI-0014", "CI", "github-actions"),
        ("SCAR-LANG-DART-CI-0019", "CI", "github-actions"),
        ("SCAR-LANG-DART-FLUTTER-0001", "FLUTTER", "flutter"),
        ("SCAR-LANG-DART-BLOC-0001", "BLOC", "bloc"),
        ("SCAR-LANG-PYTHON-GIT-0001", "GIT", "git"),
        ("SCAR-LANG-DART-A2UI-0001", "A2UI", "a2ui"),
        ("SCAR-LANG-DART-GENUI-0001", "GENUI", "genui"),
        ("SCAR-LANG-GO-OTEL-0001", "OTEL", "opentelemetry"),
        ("SCAR-LOCAL-RIV-0001", "RIV", "riverpod"),
        ("SCAR-USER-CI-0001", "CI", "github-actions"),
        ("SCAR-CUSTOM-OTEL-0001", "OTEL", "opentelemetry"),
        ("SCAR-RIV-0005", "RIV", "riverpod"),
        ("SCAR-CI-0010", "CI", "github-actions"),
    )
    for scar_id, category, expected_fw in positive_cases:
      with self.subTest(scar_id=scar_id, expected_fw=expected_fw):
        meta = extract_scar_metadata({
            "id": scar_id,
            "title": "Generic Guard Title",
            "category": category,
            "raw_wound": "Untracked scope leaks state.",
            "raw_trap": "Assuming implicit isolation.",
            "raw_reflex": "Isolate each scope explicitly.",
        })
        self.assertIn(expected_fw, meta["frameworks"])

    negative_cases = (
        ("SCAR-RIVER-0001", "ARCH", None, "riverpod"),
        ("SCAR-LANG-DART-RIVER-0001", "ARCH", None, "riverpod"),
        ("SCAR-CIDR-0001", "NET", None, "github-actions"),
        ("SCAR-LANG-PYTHON-CIDR-0001", "NET", None, "github-actions"),
        ("SCAR-ARCH-0042", "ARCH", "SCAR-RIV-42", "riverpod"),
    )
    for scar_id, category, ss_id, forbidden_fw in negative_cases:
      with self.subTest(scar_id=scar_id, forbidden_fw=forbidden_fw):
        row = {
            "id": scar_id,
            "title": "Generic Guard Title",
            "category": category,
            "raw_wound": "Untracked scope leaks state.",
            "raw_trap": "Assuming implicit isolation.",
            "raw_reflex": "Isolate each scope explicitly.",
        }
        if ss_id is not None:
          row["ss_id"] = ss_id
        meta = extract_scar_metadata(row)
        self.assertNotIn(forbidden_fw, meta["frameworks"])

  def test_extract_scar_metadata_docker_framework_requires_container_runtime_context(
      self,
  ) -> None:
    """Verify docker framework matches container-runtime terms and rejects generic container prose (GH-505)."""
    positive_cases = (
        ("docker_cli", "Run `docker run --rm ubuntu:latest` only with consent."),
        ("dockerfile_singular", "Pin base image digest inside `Dockerfile`."),
        ("dockerfile_plural", "Validate Dockerfiles and deployment manifests in unit tests."),
        ("docker_compose_hyphen", "Define healthchecks in `docker-compose.yml`."),
        ("docker_compose_space", "Stop using `docker compose up` without isolated networks."),
        ("podman", "Rootless `podman` maps UIDs differently across bind mounts."),
        ("containerd", "Configure `containerd` snapshotter limits explicitly."),
        ("buildah", "Layer caching in `buildah` requires explicit mount flags."),
        ("skopeo", "Mirror signed artifacts via `skopeo` copy commands."),
        ("buildkit", "Secret mounts in `buildkit` avoid baking tokens into layers."),
        ("oci_container", "Verify OCI container seccomp profiles before deployment."),
        ("oci_image", "Sign every OCI image digest prior to promotion."),
        ("container_image", "Scan every container image for root user defaults."),
        ("container_engine", "Require consent before launching a container engine."),
        ("container_daemon", "Do not expose the container daemon socket to builds."),
        ("container_registry", "Pin immutable digests from the container registry."),
        (
            "aks_container_registry",
            "Pull signed images from Azure Kubernetes Service container registry.",
        ),
        (
            "container_registries_plural",
            "Mirror signed images across private container registries.",
        ),
        (
            "container_registry_hyphen",
            "Configure container-registry credentials via OIDC.",
        ),
        ("container_escape", "Drop CAP_SYS_ADMIN to prevent container escape risks."),
        ("container_breakout", "Read-only rootfs hardens against container breakout."),
        ("container_virtualization", "Avoid container virtualization when mocks suffice."),
        ("container_orchestration", "Test liveness probes for container orchestration."),
        ("container_layer", "Combine package cleanup inside one container layer."),
        ("container_entrypoint", "Use exec form for the container entrypoint."),
        ("container_runtime", "Verify the container runtime supports user namespaces."),
        (
            "container_runtimes_plural",
            "Audit container runtimes for rootless user namespace support.",
        ),
        (
            "container_runtime_hyphen",
            "Pin the container-runtime version in cluster node images.",
        ),
    )
    for label, prose in positive_cases:
      with self.subTest(case=label):
        meta = extract_scar_metadata({
            "id": "SCAR-SYS-0505",
            "title": f"Positive case {label}",
            "category": "SYS",
            "raw_wound": prose,
            "raw_trap": "Assuming defaults are safe.",
            "raw_reflex": "Enforce explicit configuration.",
        })
        self.assertIn("docker", meta["frameworks"])

    negative_cases = (
        (
            "gdscript_collection_containers",
            "SCAR-LANG-GDSCRIPT-DATA-0002",
            "Shared Mutable `Array` or `Dictionary` Containers Across Instances",
            "Clone template or shared `Array` and `Dictionary` containers with `.duplicate(true)`.",
        ),
        (
            "a2ui_ui_containers",
            "SCAR-A2UI-0001",
            "Dual-Resolution Dynamic Child Extraction in Declarative UI Surfaces",
            "Composite containers like `Modal` and `Tabs` nest child components in container slots.",
        ),
        (
            "di_and_riverpod_containers",
            "SCAR-LANG-DART-RIV-0005",
            "Container Scope Guard",
            "Shared dependency-injection container overrides leak across ProviderContainer scopes.",
        ),
        (
            "state_containers",
            "SCAR-ARCH-0005",
            "State Container Architecture Evaluation",
            "Structured `CubitSignal` containers encapsulate reactive state ownership.",
        ),
        (
            "markdown_container_directives",
            "SCAR-DOC-0003",
            "Site-Generator Container Directives in Public Copy",
            "Replace container directives like `:::code-group` with standard Markdown headings.",
        ),
        (
            "dart_container_runtime_type",
            "SCAR-LANG-DART-OTEL-0003",
            "Canonical Attribute Precedence in OTel",
            "Caller metadata keys must not overwrite the canonical container runtime type attribute.",
        ),
        (
            "python_mutable_containers",
            "SCAR-LANG-PYTHON-DATA-0003",
            "Shallow Copy Aliasing of Nested Mutable Containers",
            "Calling `dict.copy()` duplicates only the outer container and aliases nested lists.",
        ),
        (
            "incidental_ci_and_linux_containers",
            "SCAR-LANG-PYTHON-I18N-0001",
            "Implicit Locale-Dependent File Encoding",
            "Omitting encoding breaks UTF-8 files in minimal Linux containers and CI containers.",
        ),
        (
            "state_container_registries",
            "SCAR-LANG-DART-DIAG-0002",
            "Release-Mode Diagnostic Allocation and Mutable Hash Lookup",
            "Key active state container registries by identityHashCode instead of hashCode.",
        ),
    )
    for label, scar_id, title, prose in negative_cases:
      with self.subTest(case=label):
        meta = extract_scar_metadata({
            "id": scar_id,
            "title": title,
            "category": "DATA",
            "raw_wound": prose,
            "raw_trap": "Assuming bare container terms mean virtualization.",
            "raw_reflex": "Keep container semantics domain-specific.",
        })
        self.assertNotIn("docker", meta["frameworks"])

  def test_bundled_scars_registry_docker_framework_tags(self) -> None:
    """Verify bundled scars_registry.db has clean docker framework tags after rebuild (GH-505)."""
    bundled_db = os.path.join(
        _REPO_ROOT, "skills", "makeflow", "data", "scars_registry.db"
    )
    conn = sqlite3.connect(f"file:{bundled_db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
      cur = conn.cursor()
      rows = {
          row["id"]: dict(row)
          for row in cur.execute("SELECT * FROM scars").fetchall()
      }
    finally:
      conn.close()

    gdscript_fw = json.loads(rows["SCAR-LANG-GDSCRIPT-DATA-0002"]["frameworks"] or "[]")
    self.assertEqual(gdscript_fw, ["godot"])

    for false_positive_id in (
        "SCAR-A2UI-0001",
        "SCAR-LANG-DART-DIAG-0002",
        "SCAR-LANG-DART-OTEL-0003",
        "SCAR-LANG-BASH-ENV-0001",
        "SCAR-LANG-PYTHON-I18N-0001",
    ):
      with self.subTest(false_positive_id=false_positive_id):
        stored_fw = json.loads(rows[false_positive_id]["frameworks"] or "[]")
        self.assertNotIn("docker", stored_fw)

    for true_positive_id in ("SCAR-TOOL-0012", "SCAR-TEST-0026"):
      with self.subTest(true_positive_id=true_positive_id):
        stored_fw = json.loads(rows[true_positive_id]["frameworks"] or "[]")
        self.assertIn("docker", stored_fw)

    for scar_id in sorted(rows):
      with self.subTest(bundled_row_id=scar_id):
        stored_fw = json.loads(rows[scar_id]["frameworks"] or "[]")
        if is_framework_scar_id(scar_id):
          self.assertNotIn(
              "docker",
              stored_fw,
              f"Layer 2 framework row {scar_id} must preserve exact framework scope without prose-extracted docker tag: stored={stored_fw}",
          )
          continue
        recomputed = extract_scar_metadata(rows[scar_id])["frameworks"]
        self.assertEqual(
            "docker" in stored_fw,
            "docker" in recomputed,
            f"Bundled row {scar_id} docker tag mismatch: stored={stored_fw}, extracted={recomputed}",
        )

  def test_enrich_scars_cursor_does_not_read_ss_id_column(self) -> None:
    """Verify enrich_scars_cursor operates without projecting ss_id from scars (GH-418 NBO-1)."""
    conn = sqlite3.connect(":memory:")
    try:
      cur = conn.cursor()
      cur.execute(
          """
          CREATE TABLE scars (
              id TEXT PRIMARY KEY,
              title TEXT,
              category TEXT,
              category_slug TEXT,
              workflow_phases TEXT,
              ss_targets TEXT,
              mf_targets TEXT,
              applies_when TEXT,
              raw_wound TEXT,
              raw_trap TEXT,
              raw_circuit_breaker TEXT,
              raw_reflex TEXT,
              wound TEXT,
              trap TEXT,
              circuit_breaker TEXT,
              reflex TEXT,
              socratic_probe TEXT,
              original_id TEXT,
              keywords TEXT,
              languages TEXT,
              frameworks TEXT,
              diagnostic_codes TEXT
          )
          """
      )
      cur.execute(
          """
          INSERT INTO scars (
              id, title, category, category_slug, workflow_phases,
              ss_targets, applies_when, raw_wound, raw_trap,
              raw_circuit_breaker, raw_reflex, wound, trap,
              circuit_breaker, reflex, socratic_probe, original_id,
              keywords, languages
          ) VALUES (
              'SCAR-LANG-PYTHON-SYS-0005', 'Cross-User Copy Guard', 'SYS', 'sys',
              '["Target 30: tdd"]', NULL, 'Copying files in Python',
              'shutil.copy2 fails.', 'Using copystat.', '', 'Use shutil.copyfile.',
              'shutil.copy2 fails.', 'Using copystat.', '', 'Use shutil.copyfile.',
              'Did you use shutil.copyfile?', NULL, NULL, NULL
          )
          """
      )
      enriched = enrich_scars_cursor(cur)
      self.assertEqual(enriched, 1)
      row = cur.execute(
          "SELECT languages, mf_targets FROM scars WHERE id = 'SCAR-LANG-PYTHON-SYS-0005'"
      ).fetchone()
      self.assertIn("python", json.loads(row[0]))
      self.assertIn(30, json.loads(row[1]))
    finally:
      conn.close()

  def test_extract_scar_metadata_preserves_existing_happy_path_keywords(self) -> None:
    """Verify extract_scar_metadata preserves existing happy-path keywords without copying title words."""
    meta_list = extract_scar_metadata({
        "id": "SCAR-SYS-0005",
        "title": "Cross-User Metadata Ownership Failure",
        "category": "SYS",
        "applies_when": "Promoting files across system users",
        "keywords": ["copy file", "promote file", "preserve permissions", "Copy File"],
        "wound": "shutil.copy2 fails with EPERM across system users.",
        "trap": "Using copystat across users.",
        "reflex": "Use shutil.copyfile instead.",
    })
    self.assertEqual(
        meta_list["keywords"],
        ["copy file", "promote file", "preserve permissions"],
    )
    self.assertNotIn("ownership", meta_list["keywords"])
    self.assertNotIn("failure", meta_list["keywords"])

    meta_json = extract_scar_metadata({
        "id": "SCAR-SYS-0005",
        "title": "Cross-User Metadata Ownership Failure",
        "category": "SYS",
        "keywords": json.dumps(["copy file", "promote file"]),
    })
    self.assertEqual(
        meta_json["keywords"], ["copy file", "promote file"]
    )

  def test_extract_scar_metadata_ignores_fenced_bash_for_non_shell_domains(
      self,
  ) -> None:
    """Verify non-shell domains default to universal despite fenced CLI examples (GH-378)."""
    for domain in ("PROC", "GIT", "REVIEW", "HCI", "GOV", "TOOL", "CI", "DOC"):
      with self.subTest(domain=domain):
        meta = extract_scar_metadata({
            "id": f"SCAR-{domain}-16",
            "ss_id": f"SCAR-{domain}-16",
            "title": f"Universal {domain} Workflow Gate",
            "category": domain,
            "raw_wound": "Operators skip checks during workflow handoffs.",
            "raw_trap": "Running ad-hoc commands in terminal.",
            "raw_reflex": "Run the command below.\n```bash\ngit status && gh pr view 1\n```",
        })
        self.assertEqual(meta["languages"], ["universal"])

    ci_dart_fence = extract_scar_metadata({
        "id": "SCAR-CI-15",
        "ss_id": "SCAR-CI-15",
        "title": "CI Step Order Invariant",
        "category": "CI",
        "raw_wound": "Pipeline runs steps out of order.",
        "raw_trap": "Skipping cache verification.",
        "raw_reflex": "Example command.\n```bash\ndart test\n```",
    })
    self.assertEqual(ci_dart_fence["languages"], ["universal"])

    shell_meta = extract_scar_metadata({
        "id": "SCAR-SH-01",
        "ss_id": "SCAR-SH-01",
        "title": "Prefer Temp Script Over Complex Shell Quoting",
        "category": "SH",
        "raw_wound": "Complex bash quoting breaks commands.",
        "raw_trap": "Nesting quotes in sh -c.",
        "raw_reflex": "Write a script.\n```bash\n#!/bin/bash\necho ok\n```",
    })
    self.assertIn("bash", shell_meta["languages"])

    python_meta = extract_scar_metadata({
        "id": "SCAR-ARCH-05",
        "ss_id": "SCAR-ARCH-05",
        "title": "BaseScript Template Method",
        "category": "ARCH",
        "raw_wound": "Procedural scripts exit the runner.",
        "raw_trap": "Calling sys.exit directly.",
        "raw_reflex": "Use BaseScript.\n```python\nclass S(BaseScript):\n  pass\n```",
    })
    self.assertIn("python", python_meta["languages"])

  def test_enrich_and_upsert_preserve_happy_path_keywords(self) -> None:
    """Verify upsert_scar, enrich_scars_cursor, and enrich_scars_database preserve happy-path keywords."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "keywords_preserve.db")
      upsert_scar(
          db_path,
          {
              "id": "SCAR-LOCAL-SYS-0001",
              "title": "Cross-User Metadata Ownership Failure",
              "category": "SYS",
              "applies_when": "Promoting files across system users",
              "wound": "shutil.copy2 fails with EPERM across system users.",
              "trap": "Using copystat across users.",
              "reflex": "Use shutil.copyfile instead.",
              "socratic_probe": "Did you use shutil.copyfile across users?",
              "keywords": ["copy file", "promote file", "move file across users"],
          },
      )
      enrich_scars_database(db_path)
      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      enrich_scars_cursor(cur, scar_ids=["SCAR-LOCAL-SYS-0001"])
      conn.commit()
      cur.execute("SELECT keywords FROM scars WHERE id = 'SCAR-LOCAL-SYS-0001'")
      stored_keywords = json.loads(cur.fetchone()[0])
      conn.close()

      self.assertEqual(
          stored_keywords,
          ["copy file", "promote file", "move file across users"],
      )
      matches = query_scars(db_path, query="promote file", limit=5)
      self.assertEqual([m["id"] for m in matches], ["SCAR-LOCAL-SYS-0001"])

  def test_extract_enrich_upsert_and_finalize_preserve_curated_languages(self) -> None:
    """Verify curated languages survive extract_scar_metadata, enrich, upsert, and finalize (GH-378)."""
    meta = extract_scar_metadata({
        "id": "SCAR-CI-0015",
        "ss_id": "SCAR-CI-15",
        "title": "CI Step Order Invariant",
        "category": "CI",
        "languages": ["universal"],
        "raw_wound": "Example mentions dart and flutter commands in bash.",
        "raw_trap": "Running dart test out of order.",
        "raw_reflex": "Verify CI order before running .dart checks.",
    })
    self.assertEqual(meta["languages"], ["universal"])

    meta_dedup = extract_scar_metadata({
        "id": "SCAR-ARCH-0020",
        "title": "Curated Python List",
        "category": "ARCH",
        "languages": json.dumps(["Python", " python "]),
    })
    self.assertEqual(meta_dedup["languages"], ["python"])

    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "curated_langs.db")
      upsert_scar(
          db_path,
          {
              "id": "SCAR-CI-0015",
              "ss_id": "SCAR-CI-15",
              "title": "CI Step Order Invariant",
              "category": "CI",
              "applies_when": "Running CI checks on dart or python repos",
              "wound": "Pipeline mentions dart and bash commands out of order.",
              "trap": "Assuming dart test runs after build.",
              "reflex": "Enforce explicit CI stage ordering.",
              "socratic_probe": "Did the CI pipeline enforce stage order?",
              "keywords": ["ci pipeline", "stage order"],
              "languages": ["universal"],
          },
      )
      enrich_scars_database(db_path)

      out = io.StringIO()
      err = io.StringIO()
      code = MaintainScarsScript().execute(
          ["finalize", "--db-path", db_path], stdout=out, stderr=err
      )
      self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")

      conn = sqlite3.connect(db_path)
      stored_langs = json.loads(
          conn.execute(
              "SELECT languages FROM scars WHERE id = 'SCAR-CI-0015'"
          ).fetchone()[0]
      )
      conn.close()
      self.assertEqual(stored_langs, ["universal"])
      univ_matches = query_scars(
          db_path, query="stage order", language="universal", limit=5
      )
      self.assertEqual([m["id"] for m in univ_matches], ["SCAR-CI-0015"])


class TestMaintainScarsCli(unittest.TestCase):
  """Hermetic unit and CLI tests for MaintainScarsScript (GH-357)."""

  def test_inherits_base_script(self) -> None:
    """Verify MaintainScarsScript subclasses BaseScript (SCAR-ARCH-05)."""
    self.assertTrue(issubclass(MaintainScarsScript, BaseScript))

  def test_pending_separates_reconciliation_processing_and_unvetted(self) -> None:
    """Verify pending subcommand emits counts and separated queues with raw and overridden fields."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "pending.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-API-0001",
                  "ss_id": "SCAR-API-01",
                  "title": "New Unprocessed Scar",
                  "raw_wound": "Raw API wound.",
                  "raw_trap": "Raw API trap.",
                  "raw_reflex": "Raw API reflex.",
              },
              {
                  "id": "SCAR-GIT-0018",
                  "ss_id": "SCAR-GIT-18",
                  "title": "Overridden Changed Scar",
                  "raw_wound": "Updated upstream wound.",
                  "raw_trap": "Updated upstream trap.",
                  "raw_reflex": "Updated upstream reflex.",
                  "wound": "Custom Makeflow wound.",
                  "trap": "Custom Makeflow trap.",
                  "circuit_breaker": "Custom halt.",
                  "reflex": "Custom Makeflow reflex.",
                  "socratic_probe": "Did you verify the combined tree?",
                  "keywords": ["trial merge", "open pr"],
                  "active": 1,
                  "vetted": 0,
                  "override": 1,
                  "override_notes": "Preserves trial-merge worktree invariant.",
              },
              {
                  "id": "SCAR-ARCH-0002",
                  "ss_id": "SCAR-ARCH-02",
                  "title": "Complete Unvetted Scar",
                  "wound": "Simple wound.",
                  "trap": "Simple trap.",
                  "circuit_breaker": "",
                  "reflex": "Simple reflex.",
                  "socratic_probe": "Did you check the module boundary?",
                  "keywords": ["module layout"],
                  "active": 1,
                  "vetted": 0,
                  "override": 0,
              },
              {
                  "id": "SCAR-ARCH-0003",
                  "ss_id": "SCAR-ARCH-03",
                  "title": "Vetted Complete Scar",
                  "wound": "Vetted wound.",
                  "trap": "Vetted trap.",
                  "circuit_breaker": "",
                  "reflex": "Vetted reflex.",
                  "socratic_probe": "Did you check vetted rule?",
                  "keywords": ["vetted rule"],
                  "active": 1,
                  "vetted": 1,
                  "override": 0,
              },
          ],
      )

      out = io.StringIO()
      err = io.StringIO()
      code = MaintainScarsScript().execute(
          ["pending", "--db-path", db_path], stdout=out, stderr=err
      )
      self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")
      payload = json.loads(out.getvalue())
      self.assertEqual(payload["counts"]["total"], 4)
      self.assertEqual(payload["counts"]["needs_processing"], 1)
      self.assertEqual(payload["counts"]["needs_reconciliation"], 1)
      self.assertEqual(
          [r["id"] for r in payload["needs_reconciliation"]],
          ["SCAR-GIT-0018"],
      )
      rec = payload["needs_reconciliation"][0]
      self.assertEqual(rec["raw_wound"], "Updated upstream wound.")
      self.assertEqual(rec["wound"], "Custom Makeflow wound.")
      self.assertEqual(
          rec["override_notes"], "Preserves trial-merge worktree invariant."
      )
      self.assertEqual(rec["keywords"], ["trial merge", "open pr"])
      self.assertEqual(
          [r["id"] for r in payload["needs_processing"]],
          ["SCAR-API-0001"],
      )
      self.assertEqual(
          [r["id"] for r in payload["unvetted_complete"]],
          ["SCAR-ARCH-0002"],
      )

      # Mode filter isolates reconcile queue only
      out_rec = io.StringIO()
      err_rec = io.StringIO()
      code_rec = MaintainScarsScript().execute(
          ["pending", "--db-path", db_path, "--mode", "reconcile"],
          stdout=out_rec,
          stderr=err_rec,
      )
      self.assertEqual(code_rec, 0)
      rec_payload = json.loads(out_rec.getvalue())
      self.assertEqual(len(rec_payload["needs_reconciliation"]), 1)
      self.assertEqual(rec_payload["needs_processing"], [])
      self.assertEqual(rec_payload["unvetted_complete"], [])

  def test_validate_enforces_normal_override_ignore_and_immutable_rules(self) -> None:
    """Verify validate subcommand enforces Simple English, raw parity, override notes, ignore, and immutability."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "validate.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-MATH-0001",
                  "ss_id": "SCAR-MATH-01",
                  "raw_wound": "Wound with $a + b = c$ math.",
                  "raw_trap": "Trap with ```python\nx = 1\n``` snippet.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Use $$y = 2x$$ formula.",
              },
              {
                  "id": "SCAR-GIT-0018",
                  "ss_id": "SCAR-GIT-18",
                  "raw_wound": "Wrong upstream $bad = 0$ claim.",
                  "raw_trap": "Wrong trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Wrong reflex.",
                  "override": 1,
                  "vetted": 0,
                  "override_notes": "Prior note.",
              },
              {
                  "id": "SCAR-UI-0001",
                  "ss_id": "SCAR-UI-01",
                  "raw_wound": "Irrelevant UI wound.",
                  "raw_trap": "Irrelevant trap.",
                  "raw_reflex": "Irrelevant reflex.",
              },
          ],
      )

      # 1. Valid batch containing normal, override (with diverged math/cb), and ignore
      valid_batch = [
          {
              "id": "SCAR-MATH-0001",
              "wound": "Simple wound keeps $a + b = c$ intact.",
              "trap": "Simple trap keeps ```python\nx = 1\n``` intact.",
              "circuit_breaker": "",
              "reflex": "Apply $$y = 2x$$ directly.",
              "socratic_probe": "What fails when inputs violate $a + b = c$? Did you check $$y = 2x$$?",
              "keywords": ["linear equation", "formula check", "math invariant"],
              "active": 1,
              "vetted": 1,
              "override": 0,
              "override_notes": None,
          },
          {
              "id": "SCAR-GIT-0018",
              "wound": "Rebasing open pull requests breaks review diffs while skipping combined-tree tests ships drift.",
              "trap": "Agents assume GitHub mergeability proves combined-tree correctness.",
              "circuit_breaker": "Separate history hygiene from combined-tree verification.",
              "reflex": "Run trial-merge tests in an ephemeral worktree before landing.",
              "socratic_probe": "If origin/main moved ahead, will GitHub merge status catch semantic drift?",
              "keywords": ["pull request", "trial merge", "open pr"],
              "active": 1,
              "vetted": 1,
              "override": 1,
              "override_notes": "GH-357: Replaces wrong upstream formula with Makeflow trial-merge invariant.",
          },
          {
              "id": "SCAR-UI-0001",
              "active": 0,
              "vetted": 1,
              "override": 0,
              "override_notes": None,
          },
      ]
      valid_path = os.path.join(tmpdir, "valid.json")
      with open(valid_path, "w", encoding="utf-8") as fh:
        json.dump(valid_batch, fh)

      out = io.StringIO()
      err = io.StringIO()
      code = MaintainScarsScript().execute(
          ["validate", "--db-path", db_path, "--input", valid_path],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(code, 0, f"Unexpected failure: {out.getvalue()} {err.getvalue()}")
      res = json.loads(out.getvalue())
      self.assertTrue(res["valid"])
      self.assertEqual(res["checked"], 3)
      self.assertEqual(res["errors"], [])

      # 2. Normal scar dropping $a + b = c$ fails raw-span parity
      bad_normal = dict(valid_batch[0], wound="Simple wound dropped the math.")
      bad_path = os.path.join(tmpdir, "bad_normal.json")
      with open(bad_path, "w", encoding="utf-8") as fh:
        json.dump(bad_normal, fh)
      out_bad = io.StringIO()
      code_bad = MaintainScarsScript().execute(
          ["validate", "--db-path", db_path, "--input", bad_path],
          stdout=out_bad,
          stderr=io.StringIO(),
      )
      self.assertEqual(code_bad, 1)
      bad_res = json.loads(out_bad.getvalue())
      self.assertFalse(bad_res["valid"])
      self.assertTrue(any("inline_math mismatch" in e for e in bad_res["errors"]))

      # 3. Override missing override_notes fails
      bad_override = dict(valid_batch[1], override_notes="")
      conn = sqlite3.connect(db_path)
      errs_notes = validate_maintenance_records(conn.cursor(), [bad_override])
      self.assertTrue(any("override_notes" in e for e in errs_notes))

      # 4. Non-override with override_notes fails
      bad_non_override = dict(valid_batch[0], override_notes="Stale note.")
      errs_stale = validate_maintenance_records(conn.cursor(), [bad_non_override])
      self.assertTrue(any("override_notes" in e for e in errs_stale))

      # 5. Mutating immutable upstream columns fails
      bad_immutable = dict(valid_batch[0], source="makeflow", ss_id="SCAR-HACK-99")
      errs_imm = validate_maintenance_records(conn.cursor(), [bad_immutable])
      self.assertTrue(any("immutable" in e.lower() and "source" in e for e in errs_imm))
      self.assertTrue(any("immutable" in e.lower() and "ss_id" in e for e in errs_imm))

      # 6. Ignore with vetted=0 fails
      bad_ignore = {"id": "SCAR-UI-0001", "active": 0, "vetted": 0}
      errs_ign = validate_maintenance_records(conn.cursor(), [bad_ignore])
      self.assertTrue(any("vetted" in e for e in errs_ign))

      # 7. Unknown typo keys fail deterministically
      bad_typo = dict(valid_batch[0], overide=1, override_note="typo")
      errs_typo = validate_maintenance_records(conn.cursor(), [bad_typo])
      self.assertTrue(any("unknown" in e.lower() and "overide" in e for e in errs_typo))
      self.assertTrue(any("unknown" in e.lower() and "override_note" in e for e in errs_typo))

      # 8. Mutating title, category, or applies_when fails as immutable (BLOCKER-2)
      bad_meta = dict(
          valid_batch[0],
          title="Edited Title",
          category="GIT",
          applies_when="Edited Scope",
      )
      errs_meta = validate_maintenance_records(conn.cursor(), [bad_meta])
      for col_name in ("title", "category", "applies_when"):
        self.assertTrue(
            any("immutable" in e.lower() and col_name in e for e in errs_meta),
            f"Expected immutable error for '{col_name}', got {errs_meta}",
        )

      # 9. Non-string circuit_breaker on override=1 fails (BLOCKER-3)
      bad_cb_override = dict(valid_batch[1], circuit_breaker=["not", "a", "string"])
      errs_cb_type = validate_maintenance_records(conn.cursor(), [bad_cb_override])
      self.assertTrue(
          any("circuit_breaker" in e and "string" in e.lower() for e in errs_cb_type),
          f"Expected circuit_breaker type error, got {errs_cb_type}",
      )

      # 10. Round-tripping pending row with null circuit_breaker on override=0 passes (BLOCKER-3)
      null_cb_normal = dict(valid_batch[0], circuit_breaker=None)
      self.assertEqual(
          validate_maintenance_records(conn.cursor(), [null_cb_normal]), []
      )
      conn.close()

  def test_save_commits_valid_batch_and_rolls_back_invalid_batch(self) -> None:
    """Verify save re-validates atomically, enriches, rebuilds FTS5, and protects immutable columns."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "save.db")
      orig_hash = compute_raw_fields_hash(
          "Raw wound.", "Raw trap.", "", "Raw reflex."
      )
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-SYS-0010",
                  "ss_id": "SCAR-SYS-10",
                  "raw_wound": "Raw wound.",
                  "raw_trap": "Raw trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw reflex.",
                  "raw_hash": orig_hash,
              },
              {
                  "id": "SCAR-SYS-0011",
                  "ss_id": "SCAR-SYS-11",
                  "raw_wound": "Ignored raw wound.",
                  "raw_trap": "Ignored raw trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Ignored raw reflex.",
              },
          ],
      )

      # Invalid batch (1 valid + 1 invalid) must write ZERO rows
      mixed_path = os.path.join(tmpdir, "mixed.json")
      with open(mixed_path, "w", encoding="utf-8") as fh:
        json.dump(
            [
                {
                    "id": "SCAR-SYS-0010",
                    "wound": "Simple wound.",
                    "trap": "Simple trap.",
                    "circuit_breaker": "",
                    "reflex": "Simple reflex.",
                    "socratic_probe": "What happens if this check fails?",
                    "keywords": ["signal handler", "process teardown"],
                    "active": 1,
                    "vetted": 1,
                    "override": 0,
                },
                {
                    "id": "SCAR-SYS-0011",
                    "wound": "Don't allow contractions.",
                    "trap": "Simple trap.",
                    "circuit_breaker": "",
                    "reflex": "Simple reflex.",
                    "socratic_probe": "Missing question mark.",
                    "keywords": ["bad row"],
                    "active": 1,
                    "vetted": 1,
                    "override": 0,
                },
            ],
            fh,
        )
      out_fail = io.StringIO()
      err_fail = io.StringIO()
      code_fail = MaintainScarsScript().execute(
          ["save", "--db-path", db_path, "--input", mixed_path],
          stdout=out_fail,
          stderr=err_fail,
      )
      self.assertEqual(code_fail, 1)
      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute("SELECT wound, vetted FROM scars WHERE id = 'SCAR-SYS-0010'")
      self.assertEqual(cur.fetchone(), (None, 0))
      conn.close()

      # Valid batch commits atomically, preserves keywords/immutables, rebuilds FTS5
      valid_path = os.path.join(tmpdir, "valid_save.json")
      with open(valid_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "scars": [
                    {
                        "id": "SCAR-SYS-0010",
                        "wound": "Child workers survive exit when signals go unhandled.",
                        "trap": "Scripts assume child processes exit with the parent.",
                        "circuit_breaker": "",
                        "reflex": "Trap signals and terminate registered child processes.",
                        "socratic_probe": "If the parent receives SIGTERM, will child processes stay orphaned?",
                        "keywords": ["signal handler", "process teardown", "cleanup child"],
                        "active": 1,
                        "vetted": 1,
                        "override": 0,
                    },
                    {
                        "id": "SCAR-SYS-0011",
                        "active": 0,
                        "vetted": 1,
                        "override": 0,
                    },
                ]
            },
            fh,
        )
      out_ok = io.StringIO()
      err_ok = io.StringIO()
      code_ok = MaintainScarsScript().execute(
          ["save", "--db-path", db_path, "--input", valid_path],
          stdout=out_ok,
          stderr=err_ok,
      )
      self.assertEqual(code_ok, 0, f"Unexpected stderr: {err_ok.getvalue()}")
      saved_res = json.loads(out_ok.getvalue())
      self.assertEqual(saved_res["saved"], ["SCAR-SYS-0010", "SCAR-SYS-0011"])
      self.assertEqual(saved_res["count"], 2)

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute(
          "SELECT source, ss_id, raw_hash, wound, circuit_breaker, socratic_probe, "
          "keywords, active, vetted, override, override_notes "
          "FROM scars WHERE id = 'SCAR-SYS-0010'"
      )
      row = cur.fetchone()
      self.assertEqual(row[0], "upstream")
      self.assertEqual(row[1], "SCAR-SYS-10")
      self.assertEqual(row[2], orig_hash)
      self.assertEqual(row[3], "Child workers survive exit when signals go unhandled.")
      self.assertIsNone(row[4])
      self.assertIn("SIGTERM", row[5])
      self.assertEqual(
          json.loads(row[6]),
          ["signal handler", "process teardown", "cleanup child"],
      )
      self.assertEqual(row[7:11], (1, 1, 0, None))

      cur.execute(
          "SELECT active, vetted, override, override_notes FROM scars WHERE id = 'SCAR-SYS-0011'"
      )
      self.assertEqual(cur.fetchone(), (0, 1, 0, None))
      cur.execute("SELECT value FROM meta WHERE key = 'db_size_bytes'")
      self.assertGreater(int(cur.fetchone()[0]), 0)
      conn.close()

      # FTS5 query finds active saved scar via happy-path keyword and excludes inactive scar
      matches = query_scars(db_path, query="process teardown", limit=5)
      self.assertEqual([m["id"] for m in matches], ["SCAR-SYS-0010"])
      inactive_matches = query_scars(db_path, query="SCAR-SYS-0011", limit=5)
      self.assertEqual(inactive_matches, [])

  def test_finalize_and_thin_script_entrypoint(self) -> None:
    """Verify finalize subcommand and python3 scripts/maintain_scars.py CLI entrypoint."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "finalize.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-DOC-0001",
                  "ss_id": "SCAR-DOC-01",
                  "wound": "Simple wound.",
                  "trap": "Simple trap.",
                  "circuit_breaker": "",
                  "reflex": "Simple reflex.",
                  "socratic_probe": "Did you check docs?",
                  "keywords": ["api docs"],
                  "active": 1,
                  "vetted": 1,
                  "override": 0,
              }
          ],
      )
      script_path = os.path.join(_REPO_ROOT, "scripts", "maintain_scars.py")
      proc = subprocess.run(
          [sys.executable, script_path, "finalize", "--db-path", db_path],
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc.returncode, 0, f"stderr: {proc.stderr}")
      data = json.loads(proc.stdout)
      self.assertEqual(data["counts"]["total"], 1)
      self.assertEqual(data["counts"]["complete"], 1)
      self.assertGreater(data["db_size_bytes"], 0)

  def test_finalize_leaves_scars_unmodified_while_rebuilding_fts_vacuum_and_meta(
      self,
  ) -> None:
    """Verify finalize never mutates scars rows while rebuilding FTS5, vacuuming, and updating meta (GH-434)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "finalize_non_mutating.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-LANG-DART-RIV-0005",
                  "ss_id": "SCAR-RIV-05",
                  "title": "Override Scoping Guard",
                  "category": "RIV",
                  "applies_when": "Scoping container overrides",
                  "wound": "Shared container state leaks across scopes.",
                  "trap": "Reusing one container across scopes.",
                  "circuit_breaker": "",
                  "reflex": "Isolate each container scope cleanly.",
                  "socratic_probe": "Does each container scope isolate its overrides?",
                  "keywords": ["container override"],
                  "languages": ["dart"],
                  "active": 1,
                  "vetted": 1,
                  "override": 0,
              },
              {
                  "id": "SCAR-LANG-DART-CI-0014",
                  "ss_id": "SCAR-CI-14",
                  "title": "Pipeline Stage Ordering",
                  "category": "CI",
                  "applies_when": "Running automated pipeline steps",
                  "wound": "Pipeline stages run out of order.",
                  "trap": "Assuming steps serialize implicitly.",
                  "circuit_breaker": "",
                  "reflex": "Declare stage dependencies explicitly.",
                  "socratic_probe": "Does every pipeline step declare its dependencies?",
                  "keywords": ["ci step order"],
                  "languages": ["dart"],
                  "active": 1,
                  "vetted": 1,
                  "override": 0,
              },
          ],
      )

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      # Populate custom frameworks/diagnostics/targets and create freelist pages + stale FTS5/meta
      cur.execute(
          """
          UPDATE scars
          SET frameworks = ?,
              diagnostic_codes = ?,
              workflow_phases = ?,
              ss_targets = ?,
              mf_targets = ?
          WHERE id = 'SCAR-LANG-DART-RIV-0005'
          """,
          (
              json.dumps(["riverpod", "docker"]),
              json.dumps(["CUSTOM_CANARY_DIAG"]),
              json.dumps(["Target 30: tdd"]),
              json.dumps(["Target 30: tdd"]),
              json.dumps([30]),
          ),
      )
      cur.execute(
          """
          UPDATE scars
          SET frameworks = ?,
              diagnostic_codes = ?
          WHERE id = 'SCAR-LANG-DART-CI-0014'
          """,
          (
              json.dumps(["github-actions"]),
              json.dumps(["CI_CANARY_DIAG"]),
          ),
      )
      # Create and delete filler rows so SQLite holds non-zero freelist pages before VACUUM
      for idx in range(40):
        cur.execute(
            "INSERT INTO scars (id, title, wound) VALUES (?, ?, ?)",
            (f"SCAR-TMP-{idx:04d}", "Temp Filler", "X" * 4096),
        )
      cur.execute("DELETE FROM scars WHERE id LIKE 'SCAR-TMP-%'")
      cur.execute("DELETE FROM scars_fts")
      # Seed a stale non-empty scars_fts row so init_scars_db_schema does not auto-backfill
      cur.execute(
          """
          INSERT INTO scars_fts (
              id, title, category, applies_when,
              wound, trap, reflex, socratic_probe,
              keywords, languages, frameworks, diagnostic_codes, workflow_phases,
              source, original_id
          ) VALUES (
              'SCAR-STALE-0001', 'Stale FTS Row', 'ARCH', 'Stale scope',
              'Stale wound.', 'Stale trap.', 'Stale reflex.', 'Is this stale?',
              '["stale ghost token"]', '["universal"]', '[]', '[]', '[]',
              'upstream', ''
          )
          """
      )
      cur.execute(
          "INSERT OR REPLACE INTO meta (key, value) VALUES ('db_size_bytes', '1')"
      )
      conn.commit()

      pre_freelist = int(cur.execute("PRAGMA freelist_count").fetchone()[0])
      self.assertGreater(pre_freelist, 0)
      self.assertEqual(
          cur.execute("SELECT id FROM scars_fts ORDER BY id ASC").fetchall(),
          [("SCAR-STALE-0001",)],
      )
      self.assertEqual(
          cur.execute(
              "SELECT id FROM scars_fts WHERE scars_fts MATCH 'stale'"
          ).fetchall(),
          [("SCAR-STALE-0001",)],
      )
      self.assertEqual(
          cur.execute(
              "SELECT id FROM scars_fts WHERE scars_fts MATCH 'container'"
          ).fetchall(),
          [],
      )
      before_rows = cur.execute(
          "SELECT * FROM scars ORDER BY id ASC"
      ).fetchall()
      conn.close()

      out = io.StringIO()
      err = io.StringIO()
      code = MaintainScarsScript().execute(
          ["finalize", "--db-path", db_path], stdout=out, stderr=err
      )
      self.assertEqual(code, 0, f"Unexpected stderr: {err.getvalue()}")
      payload = json.loads(out.getvalue())
      disk_size = os.path.getsize(db_path)
      self.assertEqual(payload["db_path"], db_path)
      self.assertEqual(payload["db_size_bytes"], disk_size)
      self.assertNotIn("enriched", payload)
      self.assertEqual(payload["counts"]["total"], 2)
      self.assertEqual(payload["counts"]["complete"], 2)

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      after_rows = cur.execute(
          "SELECT * FROM scars ORDER BY id ASC"
      ).fetchall()
      self.assertEqual(after_rows, before_rows)
      self.assertEqual(
          cur.execute("SELECT id FROM scars_fts ORDER BY id ASC").fetchall(),
          [("SCAR-LANG-DART-CI-0014",), ("SCAR-LANG-DART-RIV-0005",)],
      )
      self.assertEqual(
          cur.execute(
              "SELECT id FROM scars_fts WHERE scars_fts MATCH 'stale'"
          ).fetchall(),
          [],
      )
      self.assertEqual(
          cur.execute(
              "SELECT id FROM scars_fts WHERE scars_fts MATCH 'container'"
          ).fetchall(),
          [("SCAR-LANG-DART-RIV-0005",)],
      )
      post_freelist = int(cur.execute("PRAGMA freelist_count").fetchone()[0])
      self.assertEqual(post_freelist, 0)
      stored_size = cur.execute(
          "SELECT value FROM meta WHERE key = 'db_size_bytes'"
      ).fetchone()[0]
      self.assertEqual(stored_size, str(disk_size))
      conn.close()

      # Rebuilt scars_fts removes the stale row and serves exact framework-filtered queries
      self.assertEqual(
          query_scars(db_path, query="stale ghost token", limit=5), []
      )
      riv_matches = query_scars(
          db_path, query="container override", framework="riverpod", limit=5
      )
      self.assertEqual([m["id"] for m in riv_matches], ["SCAR-LANG-DART-RIV-0005"])
      ci_matches = query_scars(
          db_path, query="ci step order", framework="github-actions", limit=5
      )
      self.assertEqual([m["id"] for m in ci_matches], ["SCAR-LANG-DART-CI-0014"])

      # Simulated FTS failure exits 1 and leaves scars table untouched
      err_fail = io.StringIO()
      with patch(
          "lib.scars.maintenance.populate_scars_fts",
          side_effect=sqlite3.OperationalError("simulated finalize FTS failure"),
      ):
        code_fail = MaintainScarsScript().execute(
            ["finalize", "--db-path", db_path],
            stdout=io.StringIO(),
            stderr=err_fail,
        )
      self.assertEqual(code_fail, 1)
      self.assertIn("simulated finalize FTS failure", err_fail.getvalue())
      conn = sqlite3.connect(db_path)
      self.assertEqual(
          conn.execute("SELECT * FROM scars ORDER BY id ASC").fetchall(),
          before_rows,
      )
      conn.close()

  def test_save_enriches_saved_canonical_frameworks_without_mutating_untouched_rows(
      self,
  ) -> None:
    """Verify save extracts canonical SCAR-LANG-* frameworks on saved rows while leaving untouched rows intact (GH-434)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "save_canonical_fw.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-LANG-DART-RIV-0005",
                  "ss_id": "SCAR-RIV-05",
                  "title": "Container Scope Guard",
                  "category": "RIV",
                  "applies_when": "Scoping container overrides",
                  "raw_wound": "Shared container state leaks across scopes.",
                  "raw_trap": "Reusing one container across scopes.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Isolate each container scope cleanly.",
                  "languages": ["dart"],
              },
              {
                  "id": "SCAR-LANG-DART-CI-0014",
                  "ss_id": "SCAR-CI-14",
                  "title": "Untouched CI Row",
                  "category": "CI",
                  "applies_when": "Running pipeline jobs",
                  "wound": "Pipeline stages run out of order.",
                  "trap": "Assuming implicit stage order.",
                  "circuit_breaker": "",
                  "reflex": "Declare stage dependencies.",
                  "socratic_probe": "Does every pipeline job declare dependencies?",
                  "keywords": ["pipeline stage"],
                  "languages": ["dart"],
                  "active": 1,
                  "vetted": 1,
                  "override": 0,
              },
          ],
      )

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      cur.execute(
          """
          UPDATE scars
          SET frameworks = ?,
              diagnostic_codes = ?
          WHERE id = 'SCAR-LANG-DART-CI-0014'
          """,
          (
              json.dumps(["github-actions", "custom-canary"]),
              json.dumps(["UNTOUCHED_CANARY"]),
          ),
      )
      conn.commit()
      untouched_before = cur.execute(
          "SELECT * FROM scars WHERE id = 'SCAR-LANG-DART-CI-0014'"
      ).fetchone()
      conn.close()

      cand_path = os.path.join(tmpdir, "save_riv.json")
      with open(cand_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "id": "SCAR-LANG-DART-RIV-0005",
                "wound": "Shared container state leaks across scopes.",
                "trap": "Reusing one container across scopes.",
                "circuit_breaker": "",
                "reflex": "Isolate each container scope cleanly.",
                "socratic_probe": "Does each container scope isolate its overrides?",
                "keywords": ["container override", "scope isolation"],
                "languages": ["dart"],
                "active": 1,
                "vetted": 1,
                "override": 0,
                "override_notes": None,
            },
            fh,
        )

      out = io.StringIO()
      err = io.StringIO()
      code = MaintainScarsScript().execute(
          ["save", "--db-path", db_path, "--input", cand_path],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(code, 0, f"out: {out.getvalue()} err: {err.getvalue()}")

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      saved_fws = json.loads(
          cur.execute(
              "SELECT frameworks FROM scars WHERE id = 'SCAR-LANG-DART-RIV-0005'"
          ).fetchone()[0]
      )
      untouched_after = cur.execute(
          "SELECT * FROM scars WHERE id = 'SCAR-LANG-DART-CI-0014'"
      ).fetchone()
      conn.close()

      self.assertEqual(saved_fws, ["riverpod"])
      self.assertEqual(untouched_after, untouched_before)
      matches = query_scars(
          db_path, query="container override", framework="riverpod", limit=5
      )
      self.assertEqual([m["id"] for m in matches], ["SCAR-LANG-DART-RIV-0005"])

  def test_read_only_pending_and_validate_do_not_mutate_db(self) -> None:
    """Verify pending and validate operate strictly read-only on 0444 SQLite files (BLOCKER-4)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "readonly.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-RO-0001",
                  "ss_id": "SCAR-RO-01",
                  "raw_wound": "Raw read-only wound.",
                  "raw_trap": "Raw read-only trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw read-only reflex.",
                  "wound": "Simple read-only wound.",
                  "trap": "Simple read-only trap.",
                  "circuit_breaker": None,
                  "reflex": "Simple read-only reflex.",
                  "socratic_probe": "Did you open SQLite read-only?",
                  "keywords": ["readonly query", "sqlite uri"],
                  "active": 1,
                  "vetted": 0,
                  "override": 0,
              }
          ],
      )
      before_bytes = open(db_path, "rb").read()
      os.chmod(db_path, 0o444)
      try:
        out_p = io.StringIO()
        err_p = io.StringIO()
        code_p = MaintainScarsScript().execute(
            ["pending", "--db-path", db_path], stdout=out_p, stderr=err_p
        )
        self.assertEqual(code_p, 0, f"stderr: {err_p.getvalue()}")
        pending_data = json.loads(out_p.getvalue())
        row = pending_data["unvetted_complete"][0]
        cand_path = os.path.join(tmpdir, "roundtrip.json")
        row["vetted"] = 1
        with open(cand_path, "w", encoding="utf-8") as fh:
          json.dump(row, fh)

        out_v = io.StringIO()
        err_v = io.StringIO()
        code_v = MaintainScarsScript().execute(
            ["validate", "--db-path", db_path, "--input", cand_path],
            stdout=out_v,
            stderr=err_v,
        )
        self.assertEqual(code_v, 0, f"out: {out_v.getvalue()} err: {err_v.getvalue()}")
        self.assertTrue(json.loads(out_v.getvalue())["valid"])
        after_bytes = open(db_path, "rb").read()
        self.assertEqual(before_bytes, after_bytes)
      finally:
        os.chmod(db_path, 0o644)

  def test_cli_boundary_errors_and_no_vacuum_flag(self) -> None:
    """Verify --limit 0, missing DB, malformed/empty JSON, duplicate IDs, and --no-vacuum (NBO-2)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      missing_db = os.path.join(tmpdir, "does_not_exist.db")
      err_missing = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["pending", "--db-path", missing_db],
              stdout=io.StringIO(),
              stderr=err_missing,
          ),
          1,
      )
      self.assertIn("not found", err_missing.getvalue())

      db_path = os.path.join(tmpdir, "bounds.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-BND-0001",
                  "ss_id": "SCAR-BND-01",
                  "raw_wound": "Raw wound.",
                  "raw_trap": "Raw trap.",
                  "raw_circuit_breaker": "Upstream halt.",
                  "raw_reflex": "Raw reflex.",
              }
          ],
      )

      # --limit 0 fails argument parsing with exit code 2
      self.assertEqual(
          MaintainScarsScript().execute(
              ["pending", "--db-path", db_path, "--limit", "0"],
              stdout=io.StringIO(),
              stderr=io.StringIO(),
          ),
          2,
      )

      # Malformed JSON file fails validate with exit code 1
      bad_json = os.path.join(tmpdir, "malformed.json")
      with open(bad_json, "w", encoding="utf-8") as fh:
        fh.write("{broken")
      out_mal = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["validate", "--db-path", db_path, "--input", bad_json],
              stdout=out_mal,
              stderr=io.StringIO(),
          ),
          1,
      )
      self.assertFalse(json.loads(out_mal.getvalue())["valid"])

      # Empty JSON array fails validate with exit code 1
      empty_json = os.path.join(tmpdir, "empty.json")
      with open(empty_json, "w", encoding="utf-8") as fh:
        fh.write("[]")
      out_emp = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["validate", "--db-path", db_path, "--input", empty_json],
              stdout=out_emp,
              stderr=io.StringIO(),
          ),
          1,
      )
      self.assertFalse(json.loads(out_emp.getvalue())["valid"])

      # Duplicate IDs in one batch fail validate with exit code 1
      valid_override = {
          "id": "SCAR-BND-0001",
          "wound": "Simple override wound.",
          "trap": "Simple override trap.",
          "circuit_breaker": "",
          "reflex": "Simple override reflex.",
          "socratic_probe": "Did you check the override boundary?",
          "keywords": ["override save", "no vacuum"],
          "active": 1,
          "vetted": 1,
          "override": 1,
          "override_notes": "Drops wrong upstream circuit breaker.",
      }
      dup_json = os.path.join(tmpdir, "dup.json")
      with open(dup_json, "w", encoding="utf-8") as fh:
        json.dump([valid_override, valid_override], fh)
      out_dup = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["validate", "--db-path", db_path, "--input", dup_json],
              stdout=out_dup,
              stderr=io.StringIO(),
          ),
          1,
      )
      self.assertTrue(
          any("duplicate" in e.lower() for e in json.loads(out_dup.getvalue())["errors"])
      )

      # save --no-vacuum commits override with cleared circuit_breaker and remains queryable (BLOCKER-1 + NBO-2)
      ok_json = os.path.join(tmpdir, "ok_override.json")
      with open(ok_json, "w", encoding="utf-8") as fh:
        json.dump(valid_override, fh)
      out_nv = io.StringIO()
      err_nv = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["save", "--db-path", db_path, "--input", ok_json, "--no-vacuum"],
              stdout=out_nv,
              stderr=err_nv,
          ),
          0,
          f"out: {out_nv.getvalue()} err: {err_nv.getvalue()}",
      )
      self.assertEqual(json.loads(out_nv.getvalue())["saved"], ["SCAR-BND-0001"])
      self.assertEqual(
          [m["id"] for m in query_scars(db_path, query="override save", limit=5)],
          ["SCAR-BND-0001"],
      )

  def test_validate_curated_languages_target_namespace_and_target_domain(
      self,
  ) -> None:
    """Verify Option 3 validation for languages, target_namespace, and target_domain (GH-378)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "opt3_validate.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-LANG-BASH-PROC-0016",
                  "ss_id": "SCAR-PROC-16",
                  "category": "PROC",
                  "languages": ["bash"],
                  "raw_wound": "Raw workflow wound.",
                  "raw_trap": "Raw workflow trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw workflow reflex.",
              },
              {
                  "id": "SCAR-ARCH-0010",
                  "ss_id": "SCAR-ARCH-10",
                  "category": "ARCH",
                  "languages": ["universal"],
                  "raw_wound": "Raw arch wound.",
                  "raw_trap": "Raw arch trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw arch reflex.",
              },
          ],
      )
      base_proc = {
          "id": "SCAR-LANG-BASH-PROC-0016",
          "wound": "Simple workflow wound.",
          "trap": "Simple workflow trap.",
          "circuit_breaker": "",
          "reflex": "Simple workflow reflex.",
          "socratic_probe": "Did you check the workflow gate?",
          "keywords": ["workflow gate", "pause check"],
          "active": 1,
          "vetted": 1,
          "override": 0,
          "override_notes": None,
      }
      base_arch = dict(base_proc, id="SCAR-ARCH-0010")

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      try:
        # Valid Option 3 combinations
        self.assertEqual(
            validate_maintenance_records(
                cur,
                [dict(base_proc, languages=["universal"], target_namespace="SCAR-PROC")],
            ),
            [],
        )
        self.assertEqual(
            validate_maintenance_records(
                cur,
                [
                    dict(
                        base_proc,
                        languages=["universal"],
                        target_namespace="SCAR-PROC",
                        target_domain="PROC",
                    )
                ],
            ),
            [],
        )
        self.assertEqual(
            validate_maintenance_records(
                cur,
                [dict(base_arch, languages=["python"], target_domain="DB")],
            ),
            [],
        )
        self.assertEqual(
            validate_maintenance_records(
                cur,
                [dict(base_arch, languages=["python", "dart"])],
            ),
            [],
        )
        self.assertEqual(
            validate_maintenance_records(
                cur,
                [dict(base_arch, target_domain="DB")],
            ),
            [],
        )

        # Invalid cases
        invalid_cases = [
            ("empty_langs", dict(base_proc, languages=[]), "languages"),
            ("bad_lang", dict(base_proc, languages=["notalang"]), "notalang"),
            (
                "universal_mixed",
                dict(base_proc, languages=["universal", "python"]),
                "universal",
            ),
            ("bad_domain", dict(base_arch, target_domain="NOTADOMAIN"), "target_domain"),
            (
                "bad_namespace_digits",
                dict(base_proc, languages=["universal"], target_namespace="SCAR-PROC-0016"),
                "target_namespace",
            ),
            (
                "domain_mismatch",
                dict(
                    base_proc,
                    languages=["universal"],
                    target_namespace="SCAR-PROC",
                    target_domain="CI",
                ),
                "target_domain",
            ),
            (
                "ns_univ_lang_single",
                dict(base_arch, languages=["python"], target_namespace="SCAR-ARCH"),
                "target_namespace",
            ),
            (
                "ns_lang_vs_univ",
                dict(
                    base_arch,
                    languages=["universal"],
                    target_namespace="SCAR-LANG-PYTHON-ARCH",
                ),
                "target_namespace",
            ),
            (
                "ns_bash_on_non_shell",
                dict(
                    base_proc,
                    languages=["bash"],
                    target_namespace="SCAR-LANG-BASH-PROC",
                ),
                "target_namespace",
            ),
            (
                "ignore_with_rename",
                {
                    "id": "SCAR-ARCH-0010",
                    "active": 0,
                    "vetted": 1,
                    "override": 0,
                    "target_namespace": "SCAR-DB",
                },
                "active=0",
            ),
        ]
        for label, rec, expected_substr in invalid_cases:
          with self.subTest(case=label):
            errs = validate_maintenance_records(cur, [rec])
            self.assertTrue(
                any(expected_substr.lower() in e.lower() for e in errs),
                f"Expected '{expected_substr}' in {errs}",
            )
      finally:
        conn.close()

  def test_save_atomic_rename_collision_avoidance_fts5_and_languages_only_update(
      self,
  ) -> None:
    """Verify atomic ID renaming, collision avoidance, ss_id stability, FTS5 rebuild, and renamed output (GH-378)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "atomic_rename.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-PROC-0016",
                  "ss_id": "SCAR-PROC-99",
                  "title": "Existing Occupied Slot",
                  "category": "PROC",
                  "languages": ["universal"],
                  "wound": "Occupied wound.",
                  "trap": "Occupied trap.",
                  "circuit_breaker": "",
                  "reflex": "Occupied reflex.",
                  "socratic_probe": "Is slot 16 occupied?",
                  "keywords": ["occupied slot"],
                  "active": 1,
                  "vetted": 1,
              },
              {
                  "id": "SCAR-LANG-BASH-PROC-0016",
                  "ss_id": "SCAR-PROC-16",
                  "title": "Pause Gate Check",
                  "category": "PROC",
                  "languages": ["bash"],
                  "raw_wound": "Raw bash fence wound.",
                  "raw_trap": "Raw bash trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw bash reflex.\n```bash\ngit status\n```",
              },
              {
                  "id": "SCAR-LANG-DART-CI-0015",
                  "ss_id": "SCAR-CI-15",
                  "title": "CI Pipeline Ordering",
                  "category": "CI",
                  "languages": ["dart"],
                  "raw_wound": "CI runs dart test before build.",
                  "raw_trap": "Assuming dart ordering.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Order CI build before test.",
              },
              {
                  "id": "SCAR-ARCH-0005",
                  "ss_id": "SCAR-ARCH-05",
                  "title": "Python SQLite Transaction Scope",
                  "category": "ARCH",
                  "languages": ["universal"],
                  "raw_wound": "Partial commits corrupt SQLite.",
                  "raw_trap": "Writing without transaction.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Wrap SQLite writes in a transaction.",
              },
              {
                  "id": "SCAR-ARCH-0006",
                  "ss_id": "SCAR-ARCH-06",
                  "title": "Keep ID On Languages Only Edit",
                  "category": "ARCH",
                  "languages": ["universal"],
                  "raw_wound": "Raw arch 6 wound.",
                  "raw_trap": "Raw arch 6 trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw arch 6 reflex.",
              },
          ],
      )

      # pending surfaces current languages list
      out_p = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["pending", "--db-path", db_path, "--mode", "unprocessed"],
              stdout=out_p,
              stderr=io.StringIO(),
          ),
          0,
      )
      pending_by_id = {
          row["id"]: row for row in json.loads(out_p.getvalue())["needs_processing"]
      }
      self.assertEqual(pending_by_id["SCAR-LANG-BASH-PROC-0016"]["languages"], ["bash"])
      self.assertEqual(pending_by_id["SCAR-LANG-DART-CI-0015"]["languages"], ["dart"])

      batch = [
          {
              "id": "SCAR-LANG-BASH-PROC-0016",
              "wound": "Skipping pause gates breaks human approval.",
              "trap": "Agents assume bash checks prove approval.",
              "circuit_breaker": "",
              "reflex": "Stop at pause gates.\n```bash\ngit status\n```",
              "socratic_probe": "Did you pause before advancing past the gate?",
              "keywords": ["pause gate", "human approval"],
              "languages": ["universal"],
              "target_namespace": "SCAR-PROC",
              "active": 1,
              "vetted": 1,
              "override": 0,
          },
          {
              "id": "SCAR-LANG-DART-CI-0015",
              "wound": "Pipeline stages run out of order.",
              "trap": "Jobs assume build finished before tests.",
              "circuit_breaker": "",
              "reflex": "Declare stage dependencies in CI.",
              "socratic_probe": "Does each CI job declare its build dependency?",
              "keywords": ["ci stage order", "pipeline build"],
              "languages": ["universal"],
              "target_namespace": "SCAR-CI",
              "active": 1,
              "vetted": 1,
              "override": 0,
          },
          {
              "id": "SCAR-ARCH-0005",
              "wound": "Unwrapped SQLite writes leave partial state.",
              "trap": "Scripts commit each statement separately.",
              "circuit_breaker": "",
              "reflex": "Wrap related SQLite writes in one transaction.",
              "socratic_probe": "Will one failure roll back every related SQLite write?",
              "keywords": ["sqlite transaction", "atomic write"],
              "languages": ["python"],
              "target_domain": "DB",
              "active": 1,
              "vetted": 1,
              "override": 0,
          },
          {
              "id": "SCAR-ARCH-0006",
              "wound": "Simple arch 6 wound.",
              "trap": "Simple arch 6 trap.",
              "circuit_breaker": "",
              "reflex": "Simple arch 6 reflex.",
              "socratic_probe": "Did you preserve the existing scar ID?",
              "keywords": ["stable id", "language tag"],
              "languages": ["python"],
              "active": 1,
              "vetted": 1,
              "override": 0,
          },
      ]
      batch_path = os.path.join(tmpdir, "rename_batch.json")
      with open(batch_path, "w", encoding="utf-8") as fh:
        json.dump(batch, fh)

      out_s = io.StringIO()
      err_s = io.StringIO()
      code_s = MaintainScarsScript().execute(
          ["save", "--db-path", db_path, "--input", batch_path],
          stdout=out_s,
          stderr=err_s,
      )
      self.assertEqual(code_s, 0, f"out: {out_s.getvalue()} err: {err_s.getvalue()}")
      res = json.loads(out_s.getvalue())
      self.assertEqual(
          res["renamed"],
          {
              "SCAR-LANG-BASH-PROC-0016": "SCAR-PROC-0001",
              "SCAR-LANG-DART-CI-0015": "SCAR-CI-0015",
              "SCAR-ARCH-0005": "SCAR-LANG-PYTHON-DB-0005",
          },
      )
      self.assertEqual(
          res["saved"],
          [
              "SCAR-PROC-0001",
              "SCAR-CI-0015",
              "SCAR-LANG-PYTHON-DB-0005",
              "SCAR-ARCH-0006",
          ],
      )

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      # Old renamed IDs no longer exist
      for old_id in (
          "SCAR-LANG-BASH-PROC-0016",
          "SCAR-LANG-DART-CI-0015",
          "SCAR-ARCH-0005",
      ):
        self.assertIsNone(
            cur.execute("SELECT id FROM scars WHERE id = ?", (old_id,)).fetchone()
        )
      # New rows have preserved ss_id, updated category/slug, and curated languages
      cur.execute(
          "SELECT ss_id, category, category_slug, languages FROM scars WHERE id = 'SCAR-PROC-0001'"
      )
      self.assertEqual(cur.fetchone(), ("SCAR-PROC-16", "PROC", "proc", '["universal"]'))
      cur.execute(
          "SELECT ss_id, category, category_slug, languages FROM scars WHERE id = 'SCAR-CI-0015'"
      )
      self.assertEqual(cur.fetchone(), ("SCAR-CI-15", "CI", "ci", '["universal"]'))
      cur.execute(
          "SELECT ss_id, category, category_slug, languages FROM scars WHERE id = 'SCAR-LANG-PYTHON-DB-0005'"
      )
      self.assertEqual(cur.fetchone(), ("SCAR-ARCH-05", "DB", "db", '["python"]'))
      cur.execute(
          "SELECT ss_id, category, languages FROM scars WHERE id = 'SCAR-ARCH-0006'"
      )
      self.assertEqual(cur.fetchone(), ("SCAR-ARCH-06", "ARCH", '["python"]'))
      conn.close()

      # FTS5 query finds renamed universal rows and drops old IDs
      self.assertEqual(
          [
              m["id"]
              for m in query_scars(
                  db_path, query="pause gate", language="universal", limit=5
              )
          ],
          ["SCAR-PROC-0001"],
      )
      self.assertEqual(
          [
              m["id"]
              for m in query_scars(
                  db_path, query="ci stage order", language="universal", limit=5
              )
          ],
          ["SCAR-CI-0015"],
      )
      self.assertEqual(
          query_scars(db_path, query="SCAR-LANG-BASH-PROC-0016", limit=5), []
      )

      # finalize preserves curated languages without mutating scars rows
      out_f = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["finalize", "--db-path", db_path],
              stdout=out_f,
              stderr=io.StringIO(),
          ),
          0,
      )
      self.assertEqual(
          [
              m["id"]
              for m in query_scars(
                  db_path, query="ci stage order", language="universal", limit=5
              )
          ],
          ["SCAR-CI-0015"],
      )

  def test_rename_validation_boundaries_cli_errors_and_atomic_rollback(
      self,
  ) -> None:
    """Verify helper-only non-shell rejection, active=0 boundaries, intra-batch collisions, no-op rename, CLI errors, and rollback (GH-378)."""
    with tempfile.TemporaryDirectory() as tmpdir:
      db_path = os.path.join(tmpdir, "boundaries_rollback.db")
      _seed_maintenance_db(
          db_path,
          [
              {
                  "id": "SCAR-LANG-BASH-PROC-0016",
                  "ss_id": "SCAR-PROC-16",
                  "title": "First Misclassified Proc Scar",
                  "category": "PROC",
                  "languages": ["bash"],
                  "raw_wound": "Raw proc 16 wound.",
                  "raw_trap": "Raw proc 16 trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw proc 16 reflex.",
              },
              {
                  "id": "SCAR-LANG-DART-PROC-0016",
                  "ss_id": "SCAR-PROC-116",
                  "title": "Second Misclassified Proc Scar Same Suffix",
                  "category": "PROC",
                  "languages": ["dart"],
                  "raw_wound": "Raw proc 116 wound.",
                  "raw_trap": "Raw proc 116 trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw proc 116 reflex.",
              },
              {
                  "id": "SCAR-CI-0015",
                  "ss_id": "SCAR-CI-15",
                  "title": "Already Canonical CI Scar",
                  "category": "CI",
                  "languages": ["universal"],
                  "raw_wound": "Raw ci 15 wound.",
                  "raw_trap": "Raw ci 15 trap.",
                  "raw_circuit_breaker": "",
                  "raw_reflex": "Raw ci 15 reflex.",
              },
          ],
      )

      base_proc = {
          "id": "SCAR-LANG-BASH-PROC-0016",
          "wound": "Simple proc 16 wound.",
          "trap": "Simple proc 16 trap.",
          "circuit_breaker": "",
          "reflex": "Simple proc 16 reflex.",
          "socratic_probe": "Did you check the proc gate?",
          "keywords": ["proc gate", "workflow check"],
          "active": 1,
          "vetted": 1,
          "override": 0,
          "override_notes": None,
      }

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      try:
        # 1. BLOCKER-1 falsification: helper-only languages (omitted/inherited or explicit bash/sql)
        #    MUST fail on NON_SHELL_DOMAINS renames so id never renames while keeping ["bash"]/["sql"].
        for label, cand in (
            ("omitted_inherited_bash", dict(base_proc, target_namespace="SCAR-PROC")),
            (
                "explicit_bash_ns",
                dict(base_proc, languages=["bash"], target_namespace="SCAR-PROC"),
            ),
            (
                "explicit_bash_domain",
                dict(base_proc, languages=["bash"], target_domain="PROC"),
            ),
            (
                "explicit_sql_ns",
                dict(base_proc, languages=["sql"], target_namespace="SCAR-PROC"),
            ),
        ):
          with self.subTest(blocker1_case=label):
            errs = validate_maintenance_records(cur, [cand])
            self.assertTrue(
                any("languages" in e.lower() for e in errs),
                f"Expected helper-only languages error for {label}, got {errs}",
            )

        # 2. NBO-3: invalid languages skips secondary target_namespace mismatch noise
        bad_lang_with_ns = dict(
            base_proc, languages=["notalang"], target_namespace="SCAR-PROC"
        )
        errs_nbo3 = validate_maintenance_records(cur, [bad_lang_with_ns])
        self.assertEqual(len(errs_nbo3), 1, f"Expected single language error, got {errs_nbo3}")
        self.assertIn("notalang", errs_nbo3[0])

        # 3. active=0 boundaries: reject target_domain and mutated languages, allow unchanged languages
        errs_ign_dom = validate_maintenance_records(
            cur,
            [
                {
                    "id": "SCAR-LANG-BASH-PROC-0016",
                    "active": 0,
                    "vetted": 1,
                    "override": 0,
                    "target_domain": "DB",
                }
            ],
        )
        self.assertTrue(any("target_domain" in e for e in errs_ign_dom))

        errs_ign_mut_lang = validate_maintenance_records(
            cur,
            [
                {
                    "id": "SCAR-LANG-BASH-PROC-0016",
                    "active": 0,
                    "vetted": 1,
                    "override": 0,
                    "languages": ["universal"],
                }
            ],
        )
        self.assertTrue(any("languages" in e for e in errs_ign_mut_lang))

        errs_ign_same_lang = validate_maintenance_records(
            cur,
            [
                {
                    "id": "SCAR-LANG-BASH-PROC-0016",
                    "active": 0,
                    "vetted": 1,
                    "override": 0,
                    "languages": ["bash"],
                }
            ],
        )
        self.assertEqual(errs_ign_same_lang, [])
      finally:
        conn.close()

      # 4. CLI validate and save exit 1 with renamed: {} and zero writes on invalid Option 3 input
      bad_cli_path = os.path.join(tmpdir, "bad_opt3.json")
      with open(bad_cli_path, "w", encoding="utf-8") as fh:
        json.dump(dict(base_proc, target_namespace="SCAR-PROC"), fh)

      out_val = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["validate", "--db-path", db_path, "--input", bad_cli_path],
              stdout=out_val,
              stderr=io.StringIO(),
          ),
          1,
      )
      self.assertFalse(json.loads(out_val.getvalue())["valid"])

      out_save_bad = io.StringIO()
      self.assertEqual(
          MaintainScarsScript().execute(
              ["save", "--db-path", db_path, "--input", bad_cli_path],
              stdout=out_save_bad,
              stderr=io.StringIO(),
          ),
          1,
      )
      bad_save_res = json.loads(out_save_bad.getvalue())
      self.assertFalse(bad_save_res["valid"])
      self.assertEqual(bad_save_res["saved"], [])
      self.assertEqual(bad_save_res["renamed"], {})
      self.assertEqual(bad_save_res["count"], 0)

      # 5. Mid-transaction failure rolls back rename, category, languages, and FTS5 atomically
      valid_batch = [
          dict(
              base_proc,
              languages=["universal"],
              target_namespace="SCAR-PROC",
          ),
          {
              "id": "SCAR-LANG-DART-PROC-0016",
              "wound": "Simple proc 116 wound.",
              "trap": "Simple proc 116 trap.",
              "circuit_breaker": "",
              "reflex": "Simple proc 116 reflex.",
              "socratic_probe": "Did you check the second proc gate?",
              "keywords": ["second proc gate", "batch collision"],
              "languages": ["universal"],
              "target_namespace": "SCAR-PROC",
              "active": 1,
              "vetted": 1,
              "override": 0,
              "override_notes": None,
          },
          {
              "id": "SCAR-CI-0015",
              "wound": "Simple ci 15 wound.",
              "trap": "Simple ci 15 trap.",
              "circuit_breaker": "",
              "reflex": "Simple ci 15 reflex.",
              "socratic_probe": "Did you keep the canonical CI ID?",
              "keywords": ["canonical ci", "noop rename"],
              "languages": ["universal"],
              "target_namespace": "SCAR-CI",
              "active": 1,
              "vetted": 1,
              "override": 0,
              "override_notes": None,
          },
      ]
      valid_batch_path = os.path.join(tmpdir, "batch_collision_noop.json")
      with open(valid_batch_path, "w", encoding="utf-8") as fh:
        json.dump(valid_batch, fh)

      err_rb = io.StringIO()
      with patch(
          "lib.scars.maintenance.populate_scars_fts",
          side_effect=sqlite3.OperationalError("simulated FTS failure"),
      ):
        code_rb = MaintainScarsScript().execute(
            ["save", "--db-path", db_path, "--input", valid_batch_path],
            stdout=io.StringIO(),
            stderr=err_rb,
        )
      self.assertEqual(code_rb, 1)
      self.assertIn("simulated FTS failure", err_rb.getvalue())

      conn = sqlite3.connect(db_path)
      cur = conn.cursor()
      self.assertEqual(
          cur.execute(
              "SELECT id, category, languages, vetted FROM scars ORDER BY id ASC"
          ).fetchall(),
          [
              ("SCAR-CI-0015", "CI", '["universal"]', 0),
              ("SCAR-LANG-BASH-PROC-0016", "PROC", '["bash"]', 0),
              ("SCAR-LANG-DART-PROC-0016", "PROC", '["dart"]', 0),
          ],
      )
      conn.close()

      # 6. Successful save resolves intra-batch collision (0016 -> 0016 and 0001) and omits no-op rename
      out_ok = io.StringIO()
      err_ok = io.StringIO()
      code_ok = MaintainScarsScript().execute(
          ["save", "--db-path", db_path, "--input", valid_batch_path],
          stdout=out_ok,
          stderr=err_ok,
      )
      self.assertEqual(code_ok, 0, f"out: {out_ok.getvalue()} err: {err_ok.getvalue()}")
      ok_res = json.loads(out_ok.getvalue())
      self.assertEqual(
          ok_res["renamed"],
          {
              "SCAR-LANG-BASH-PROC-0016": "SCAR-PROC-0016",
              "SCAR-LANG-DART-PROC-0016": "SCAR-PROC-0001",
          },
      )
      self.assertNotIn("SCAR-CI-0015", ok_res["renamed"])
      self.assertEqual(
          ok_res["saved"],
          ["SCAR-PROC-0016", "SCAR-PROC-0001", "SCAR-CI-0015"],
      )
      self.assertEqual(
          [
              m["id"]
              for m in query_scars(
                  db_path, query="batch collision", language="universal", limit=5
              )
          ],
          ["SCAR-PROC-0001"],
      )

  def test_scar_maintenance_doc_prose_within_simple_english_limit(self) -> None:
    """Verify prose sentences in docs/scar-maintenance.md stay within 25 words (NBO-1)."""
    doc_path = os.path.join(_REPO_ROOT, "docs", "scar-maintenance.md")
    with open(doc_path, "r", encoding="utf-8") as fh:
      lines = fh.readlines()
    in_fence = False
    long_sentences = []
    for lineno, raw_line in enumerate(lines, start=1):
      stripped = raw_line.strip()
      if stripped.startswith("```"):
        in_fence = not in_fence
        continue
      if in_fence or not stripped or stripped.startswith("#") or stripped.startswith("|"):
        continue
      for sent in split_into_sentences(stripped):
        wcount = count_words_in_sentence(sent)
        if wcount > 25:
          long_sentences.append(f"L{lineno} ({wcount} words): {sent}")
    self.assertEqual(
        long_sentences,
        [],
        "docs/scar-maintenance.md has prose sentences > 25 words:\n"
        + "\n".join(long_sentences),
    )

  def test_deferred_regrets_subcommand_lists_unreviewed_autopilot_items_read_only(
      self,
  ) -> None:
    """GH-663: maintain_scars.py deferred-regrets lists unreviewed autopilot regret items read-only in json and text."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    with tempfile.TemporaryDirectory() as tmp_dir:
      tel_db = os.path.join(tmp_dir, "scar_telemetry.db")
      store = ScarTelemetryStore(tel_db)
      fp = compute_repo_fingerprint(os.path.join(tmp_dir, "repo"))
      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-701",
              disposition="autopilot_deferred",
              reason="Autopilot deferred.",
              regret_signal_count=1,
              axis_triage=(
                  {
                      "candidateIndex": 1,
                      "axis": "deferred",
                      "disposition": "autopilot_deferred",
                      "autopilotDeferred": True,
                      "summary": "Round 1 schema validation gap.",
                      "reference": "GH-701",
                  },
              ),
              sealed_at="2026-12-24T10:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-702",
              disposition="dismissed",
              reason="Human slip.",
              regret_signal_count=1,
              axis_triage=(
                  {
                      "candidateIndex": 1,
                      "axis": "axis2",
                      "disposition": "dismissed",
                      "reason": "One-off slip.",
                  },
              ),
              sealed_at="2026-12-24T11:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )
      store.ingest_receipt(
          ScarMiningReceipt(
              schema_version=1,
              ticket_id="GH-703",
              disposition="autopilot_deferred",
              reason="Autopilot deferred.",
              regret_signal_count=1,
              axis_triage=(
                  {
                      "candidateIndex": 1,
                      "axis": "deferred",
                      "disposition": "autopilot_deferred",
                      "autopilotDeferred": True,
                      "summary": "Round 2 flaky mock cleanup.",
                      "reference": "GH-703",
                  },
              ),
              sealed_at="2026-12-24T12:00:00Z",
          ),
          repo_fingerprint=fp,
          makeflow_version="1.0.0",
      )

      before_bytes = open(tel_db, "rb").read()
      out_j, err_j = io.StringIO(), io.StringIO()
      rc_j = MaintainScarsScript().execute(
          ["deferred-regrets", "--telemetry-db", tel_db, "--format", "json"],
          stdout=out_j,
          stderr=err_j,
      )
      self.assertEqual(rc_j, 0, err_j.getvalue())
      data = json.loads(out_j.getvalue())
      self.assertEqual(data["totalDeferred"], 2)
      self.assertEqual([item["ticketId"] for item in data["items"]], ["GH-703", "GH-701"])

      out_t, err_t = io.StringIO(), io.StringIO()
      rc_t = MaintainScarsScript().execute(
          [
              "deferred-regrets",
              "--telemetry-db",
              tel_db,
              "--ticket",
              "GH-701",
              "--format",
              "text",
          ],
          stdout=out_t,
          stderr=err_t,
      )
      self.assertEqual(rc_t, 0, err_t.getvalue())
      text_out = out_t.getvalue()
      self.assertIn("GH-701", text_out)
      self.assertIn("Round 1 schema validation gap.", text_out)
      self.assertNotIn("GH-703", text_out)
      self.assertEqual(open(tel_db, "rb").read(), before_bytes)

  def test_automation_candidates_subcommand_ranks_filters_sorts_and_excludes_fail_closed_read_only(
      self,
  ) -> None:
    """GH-663: maintain_scars.py automation-candidates ranks non-enforced active SQLite scars strictly read-only."""
    from lib.scars.closeout import ScarMiningReceipt
    from lib.scars.indexing import init_scars_db_schema, upsert_scar
    from lib.scars.telemetry import ScarTelemetryStore, compute_repo_fingerprint

    def _seed_scar(
        db_file: str,
        scar_id: str,
        *,
        title: str,
        category: str = "DB",
        languages: tuple = ("python",),
        lifecycle: str = "active",
        enforced_by: str = None,
        active: int = 1,
    ) -> None:
      os.makedirs(os.path.dirname(db_file), exist_ok=True)
      conn = sqlite3.connect(db_file)
      try:
        init_scars_db_schema(conn)
        upsert_scar(
            db_file,
            {
                "id": scar_id,
                "title": title,
                "category": category,
                "languages": list(languages),
                "frameworks": [],
                "diagnostic_codes": [],
                "workflow_phases": ["Target 30: tdd"],
                "mf_targets": [30],
                "ss_targets": [],
                "applies_when": "SQLite calls in Python",
                "wound": "SQLite connection leaked without closing.",
                "trap": "Relied on context manager to close connection.",
                "circuit_breaker": "",
                "reflex": "Close sqlite3 connection inside finally block.",
                "socratic_probe": "Does every sqlite3 connection close in finally?",
                "keywords": ["sqlite connection close"],
                "source": "makeflow",
                "active": active,
                "vetted": 1,
                "lifecycle": lifecycle,
                "enforced_by": enforced_by,
            },
            conn=conn,
            rebuild_fts=False,
        )
      finally:
        conn.close()

    with tempfile.TemporaryDirectory() as tmp_dir:
      ws_dir = os.path.join(tmp_dir, "workspace")
      fake_home = os.path.join(tmp_dir, "home")
      os.makedirs(ws_dir)
      os.makedirs(fake_home)
      bundled_db = os.path.join(tmp_dir, "bundled_scars.db")
      project_db = os.path.join(ws_dir, ".workflow", "scars", "scars_registry.db")
      tel_db = os.path.join(tmp_dir, "scar_telemetry.db")

      # Seed bundled and project registries
      _seed_scar(bundled_db, "SCAR-DB-0001", title="Bundled high exposure scar")
      _seed_scar(bundled_db, "SCAR-DB-0002", title="Bundled high cited scar")
      _seed_scar(bundled_db, "SCAR-DB-0003", title="Bundled high regression scar")
      _seed_scar(bundled_db, "SCAR-DB-0004", title="Bundled below threshold scar")
      _seed_scar(
          bundled_db,
          "SCAR-DB-0005",
          title="Bundled hybrid scar",
          lifecycle="hybrid",
          enforced_by="ruff:E001",
      )
      _seed_scar(bundled_db, "SCAR-DB-0006", title="Bundled inactive scar", active=0)
      _seed_scar(bundled_db, "SCAR-DB-0007", title="Bundled overridden by automated project scar")

      _seed_scar(project_db, "SCAR-LOCAL-DB-0001", title="Project active scar")
      _seed_scar(
          project_db,
          "SCAR-DB-0007",
          title="Project automated override",
          lifecycle="automated",
          enforced_by="semgrep:.workflow/rules/python/SCAR-DB-0007.yaml",
      )

      store = ScarTelemetryStore(tel_db)
      fp = compute_repo_fingerprint(ws_dir)

      def _record_run(
          ticket: str,
          exposed: list,
          cited: tuple = (),
          soak: str = "healthy",
          ts_hour: int = 10,
      ) -> None:
        store.ingest_receipt(
            ScarMiningReceipt(
                schema_version=1,
                ticket_id=ticket,
                disposition="no_scars",
                reason="Seed run.",
                regret_signal_count=0,
                scars_exposed=tuple(exposed),
                sealed_at=f"2026-12-24T{ts_hour:02d}:00:00Z",
            ),
            repo_fingerprint=fp,
            makeflow_version="1.0.0",
            cited_scar_ids=cited,
        )
        if soak != "pending":
          store.update_soak(ticket_id=ticket, soak_status=soak, repo_fingerprint=fp)

      # 5 runs for SCAR-DB-0001 (1 cited, 1 regression), 4 runs for SCAR-DB-0003 (0 cited, 2 regressions),
      # 3 runs for SCAR-DB-0002 (3 cited, 1 regression), 3 runs for SCAR-LOCAL-DB-0001 (2 cited, 1 triggered, 1 regression),
      # 2 runs for SCAR-DB-0004 (below threshold 3), 4+ runs for excluded/unresolved/core-md scars.
      for idx in range(1, 7):
        ex = [
            {"scarId": "SCAR-DB-0005", "sourceTier": "bundled", "exposureKind": "queried"},
            {"scarId": "SCAR-DB-0006", "sourceTier": "bundled", "exposureKind": "queried"},
            {"scarId": "SCAR-DB-0007", "sourceTier": "bundled", "exposureKind": "queried"},
            {"scarId": "SCAR-UNKNOWN-9999", "sourceTier": "bundled", "exposureKind": "queried"},
            {"scarId": "SCAR-PROC-0102", "sourceTier": "core-md", "exposureKind": "triggered"},
        ]
        cited = []
        soak = "healthy"
        if idx != 4:
          ex.append({"scarId": "SCAR-DB-0001", "sourceTier": "bundled", "exposureKind": "queried"})
        if idx == 1:
          cited.append("SCAR-DB-0001")
        if idx <= 4:
          ex.append({"scarId": "SCAR-DB-0003", "sourceTier": "bundled", "exposureKind": "queried"})
        if idx <= 3:
          ex.append({"scarId": "SCAR-DB-0002", "sourceTier": "bundled", "exposureKind": "queried"})
          cited.append("SCAR-DB-0002")
          ex.append({
              "scarId": "SCAR-LOCAL-DB-0001",
              "sourceTier": "project",
              "exposureKind": "triggered" if idx == 1 else "queried",
          })
          if idx <= 2:
            cited.append("SCAR-LOCAL-DB-0001")
        if idx <= 2:
          ex.append({"scarId": "SCAR-DB-0004", "sourceTier": "bundled", "exposureKind": "queried"})
        if idx == 3:
          soak = "hotfix"
        elif idx == 4:
          soak = "rollback"
        _record_run(f"GH-80{idx}", ex, cited=tuple(cited), soak=soak, ts_hour=10 + idx)

      tel_before = open(tel_db, "rb").read()
      bundled_before = open(bundled_db, "rb").read()
      project_before = open(project_db, "rb").read()

      base_args = [
          "automation-candidates",
          "--telemetry-db",
          tel_db,
          "--db-path",
          bundled_db,
          "--workspace",
          ws_dir,
          "--home",
          fake_home,
      ]

      # 1. Default sort (exposed) in JSON
      out1, err1 = io.StringIO(), io.StringIO()
      rc1 = MaintainScarsScript().execute(
          base_args + ["--format", "json"], stdout=out1, stderr=err1
      )
      self.assertEqual(rc1, 0, err1.getvalue())
      rep1 = json.loads(out1.getvalue())
      self.assertEqual(
          [c["scarId"] for c in rep1["automationCandidates"]],
          ["SCAR-DB-0001", "SCAR-DB-0003", "SCAR-DB-0002", "SCAR-LOCAL-DB-0001"],
      )
      self.assertEqual(rep1["automationExcludedEnforcedCount"], 3)
      self.assertEqual(rep1["automationExcludedUnresolvedCount"], 1)
      self.assertEqual(rep1["automationBelowThresholdCount"], 1)
      by_id = {c["scarId"]: c for c in rep1["automationCandidates"]}
      self.assertEqual(by_id["SCAR-DB-0001"]["nExposed"], 5)
      self.assertEqual(by_id["SCAR-DB-0001"]["nCited"], 1)
      self.assertEqual(by_id["SCAR-LOCAL-DB-0001"]["nTriggered"], 1)
      self.assertEqual(by_id["SCAR-DB-0003"]["axis1Regressions"], 2)

      # 2. Sort by cited + --min-cited 2
      out2, err2 = io.StringIO(), io.StringIO()
      rc2 = MaintainScarsScript().execute(
          base_args + ["--sort", "cited", "--min-cited", "2", "--format", "json"],
          stdout=out2,
          stderr=err2,
      )
      self.assertEqual(rc2, 0, err2.getvalue())
      rep2 = json.loads(out2.getvalue())
      self.assertEqual(
          [c["scarId"] for c in rep2["automationCandidates"]],
          ["SCAR-DB-0002", "SCAR-LOCAL-DB-0001"],
      )

      # 3. Sort by regressions
      out3, err3 = io.StringIO(), io.StringIO()
      rc3 = MaintainScarsScript().execute(
          base_args + ["--sort", "regressions", "--format", "json"],
          stdout=out3,
          stderr=err3,
      )
      self.assertEqual(rc3, 0, err3.getvalue())
      rep3 = json.loads(out3.getvalue())
      self.assertEqual(
          [c["scarId"] for c in rep3["automationCandidates"][:2]],
          ["SCAR-DB-0003", "SCAR-DB-0001"],
      )

      # 4. Filter by --tier project and --threshold 2
      out4, err4 = io.StringIO(), io.StringIO()
      rc4 = MaintainScarsScript().execute(
          base_args + ["--tier", "project", "--threshold", "2", "--format", "json"],
          stdout=out4,
          stderr=err4,
      )
      self.assertEqual(rc4, 0, err4.getvalue())
      rep4 = json.loads(out4.getvalue())
      self.assertEqual(
          [c["scarId"] for c in rep4["automationCandidates"]],
          ["SCAR-LOCAL-DB-0001"],
      )

      # 5. Text output includes metrics, soak counts, mechanism codes, and next CLI steps
      out5, err5 = io.StringIO(), io.StringIO()
      rc5 = MaintainScarsScript().execute(
          base_args + ["--format", "text"], stdout=out5, stderr=err5
      )
      self.assertEqual(rc5, 0, err5.getvalue())
      txt = out5.getvalue()
      self.assertIn("SCAR-DB-0001", txt)
      self.assertIn("SCAR-LOCAL-DB-0001", txt)
      self.assertIn("N_exposed=5", txt)
      self.assertIn("N_cited=1", txt)
      self.assertIn("N_triggered=1", txt)
      self.assertIn("hotfix=", txt)
      self.assertIn("semgrep", txt)
      self.assertIn("automate-plan", txt)

      # Strictly read-only: zero bytes mutated across all SQLite files
      self.assertEqual(open(tel_db, "rb").read(), tel_before)
      self.assertEqual(open(bundled_db, "rb").read(), bundled_before)
      self.assertEqual(open(project_db, "rb").read(), project_before)

  def test_evaluate_global_validation_and_missing_telemetry_db_cli_paths(
      self,
  ) -> None:
    """GH-663 NBO-2: evaluate_global validates bad inputs and new CLI subcommands handle missing telemetry DB read-only."""
    from lib.scars.automation import SessionAutomationEvaluator

    evaluator = SessionAutomationEvaluator(threshold=3)
    with self.assertRaises(ValueError):
      evaluator.evaluate_global(tier="core-md")
    with self.assertRaises(ValueError):
      evaluator.evaluate_global(min_cited=-1)
    with self.assertRaises(ValueError):
      evaluator.evaluate_global(min_cited=True)
    with self.assertRaises(ValueError):
      evaluator.evaluate_global(sort_by="invalid")

    with tempfile.TemporaryDirectory() as tmp_dir:
      missing_db = os.path.join(tmp_dir, "does_not_exist.db")
      fake_home = os.path.join(tmp_dir, "home")
      os.makedirs(fake_home)

      for fmt in ("text", "json"):
        out_d, err_d = io.StringIO(), io.StringIO()
        rc_d = MaintainScarsScript().execute(
            ["deferred-regrets", "--telemetry-db", missing_db, "--format", fmt],
            stdout=out_d,
            stderr=err_d,
        )
        self.assertEqual(rc_d, 0, err_d.getvalue())
        if fmt == "json":
          self.assertEqual(json.loads(out_d.getvalue())["totalDeferred"], 0)
        else:
          self.assertIn("No autopilot-deferred regret items found.", out_d.getvalue())

        out_a, err_a = io.StringIO(), io.StringIO()
        rc_a = MaintainScarsScript().execute(
            [
                "automation-candidates",
                "--telemetry-db",
                missing_db,
                "--home",
                fake_home,
                "--format",
                fmt,
            ],
            stdout=out_a,
            stderr=err_a,
        )
        self.assertEqual(rc_a, 0, err_a.getvalue())
        if fmt == "json":
          self.assertEqual(json.loads(out_a.getvalue())["automationCandidateCount"], 0)
        else:
          self.assertIn("No non-enforced SQLite scars matched", out_a.getvalue())

      self.assertFalse(os.path.exists(missing_db))

  def test_automation_candidates_cli_supports_pack_tiers_and_safe_recommendations(
      self,
  ) -> None:
    """GH-884: maintain_scars.py automation-candidates filters pack-bundled and pack-local with safe guidance."""
    from lib.scars.telemetry import init_telemetry_db_schema

    with tempfile.TemporaryDirectory() as tmp_dir:
      fake_plugin = os.path.join(tmp_dir, "plugin_root")
      bundled_pack_dir = os.path.join(fake_plugin, "packs", "demo-bundled")
      private_pack_dir = os.path.join(tmp_dir, "enterprise_packs", "acme")
      ws_dir = os.path.join(tmp_dir, "workspace")
      home_dir = os.path.join(tmp_dir, "home")
      os.makedirs(bundled_pack_dir)
      os.makedirs(private_pack_dir)
      os.makedirs(os.path.join(ws_dir, ".workflow"))
      os.makedirs(home_dir)

      def _seed_pack(pdir: str, pid: str, sid: str, title: str) -> None:
        with open(os.path.join(pdir, "pack.json"), "w", encoding="utf-8") as fh:
          json.dump(
              {
                  "schemaVersion": 1,
                  "id": pid,
                  "name": f"Pack {pid}",
                  "version": "1.0.0",
                  "kind": "domain",
                  "description": "Test pack.",
                  "license": "MIT",
                  "languages": ["python"],
              },
              fh,
          )
        conn = sqlite3.connect(os.path.join(pdir, "scars_registry.db"))
        try:
          init_scars_db_schema(conn)
          conn.execute(
              "INSERT INTO scars (id, title, category, languages, wound, trap, reflex, socratic_probe, lifecycle, active) "
              "VALUES (?, ?, 'ARCH', '[\"python\"]', 'Wound.', 'Trap.', 'Reflex.', 'Probe?', 'active', 1)",
              (sid, title),
          )
          conn.commit()
        finally:
          conn.close()

      _seed_pack(bundled_pack_dir, "demo-bundled", "SCAR-PACK-DEMO-0001", "Bundled demo pack scar")
      _seed_pack(private_pack_dir, "acme", "SCAR-PACK-ACME-0001", "Private enterprise pack scar")

      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as fh:
        json.dump({"packs": {"paths": [private_pack_dir]}}, fh)

      tel_db = os.path.join(tmp_dir, "scar_telemetry.db")
      conn = sqlite3.connect(tel_db)
      try:
        init_telemetry_db_schema(conn)
        for idx in (1, 2, 3):
          rid = f"run-{idx}"
          conn.execute(
              "INSERT INTO ticket_runs (run_id, repo_fingerprint, ticket_id, makeflow_version, completed_at) "
              "VALUES (?, 'fp', ?, '2.0.0', '2026-12-30T00:00:00Z')",
              (rid, f"GH-{idx}"),
          )
          # Mix legacy 'bundled' rows and canonical pack tier rows
          b_tier = "bundled" if idx == 1 else "pack-bundled"
          p_tier = "bundled" if idx == 1 else "pack-local"
          conn.execute(
              "INSERT INTO scar_exposures (run_id, scar_id, source_tier, exposure_kind) VALUES (?, ?, ?, 'queried')",
              (rid, "SCAR-PACK-DEMO-0001", b_tier),
          )
          conn.execute(
              "INSERT INTO scar_exposures (run_id, scar_id, source_tier, exposure_kind) VALUES (?, ?, ?, 'queried')",
              (rid, "SCAR-PACK-ACME-0001", p_tier),
          )
        conn.commit()
      finally:
        conn.close()

      out_b, err_b = io.StringIO(), io.StringIO()
      rc_b = MaintainScarsScript().execute(
          [
              "automation-candidates",
              "--telemetry-db",
              tel_db,
              "--workspace",
              ws_dir,
              "--home",
              home_dir,
              "--plugin-root",
              fake_plugin,
              "--tier",
              "pack-bundled",
              "--format",
              "json",
          ],
          stdout=out_b,
          stderr=err_b,
      )
      self.assertEqual(rc_b, 0, msg=err_b.getvalue())
      data_b = json.loads(out_b.getvalue())
      self.assertEqual(
          [c["scarId"] for c in data_b["automationCandidates"]],
          ["SCAR-PACK-DEMO-0001"],
      )
      cand_b = data_b["automationCandidates"][0]
      self.assertEqual(cand_b["sourceTier"], "pack-bundled")
      self.assertEqual(cand_b["nExposed"], 3)
      self.assertIn("SCAR-PROC-0108", cand_b["recommendedAction"])
      self.assertNotIn("--tier custom", cand_b["recommendedAction"])

      out_l, err_l = io.StringIO(), io.StringIO()
      rc_l = MaintainScarsScript().execute(
          [
              "automation-candidates",
              "--telemetry-db",
              tel_db,
              "--workspace",
              ws_dir,
              "--home",
              home_dir,
              "--plugin-root",
              fake_plugin,
              "--tier",
              "pack-local",
              "--format",
              "json",
          ],
          stdout=out_l,
          stderr=err_l,
      )
      self.assertEqual(rc_l, 0, msg=err_l.getvalue())
      data_l = json.loads(out_l.getvalue())
      self.assertEqual(
          [c["scarId"] for c in data_l["automationCandidates"]],
          ["SCAR-PACK-ACME-0001"],
      )
      cand_l = data_l["automationCandidates"][0]
      self.assertEqual(cand_l["sourceTier"], "pack-local")
      self.assertEqual(cand_l["nExposed"], 3)
      self.assertIn("python3 scripts/scar_pack.py build", cand_l["recommendedAction"])
      self.assertNotIn("--tier custom", cand_l["recommendedAction"])
      self.assertNotIn("--custom-db", cand_l["recommendedAction"])

  def test_automation_candidates_discovers_user_global_packs_without_workspace(
      self,
  ) -> None:
    """GH-884 BLOCKER-2: automation-candidates resolves user-global packs.paths private packs when --workspace is omitted."""
    from lib.config.agent_paths import AgentPathRegistry
    from lib.scars.telemetry import init_telemetry_db_schema

    with tempfile.TemporaryDirectory() as tmp_dir:
      fake_plugin = os.path.join(tmp_dir, "plugin_root")
      private_pack_dir = os.path.join(tmp_dir, "enterprise_packs", "acme")
      home_dir = os.path.join(tmp_dir, "home")
      os.makedirs(fake_plugin)
      os.makedirs(private_pack_dir)
      os.makedirs(home_dir)

      with open(os.path.join(private_pack_dir, "pack.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "schemaVersion": 1,
                "id": "acme",
                "name": "Acme Pack",
                "version": "1.0.0",
                "kind": "domain",
                "description": "Private user-global pack.",
                "license": "MIT",
                "languages": ["python"],
            },
            fh,
        )
      conn = sqlite3.connect(os.path.join(private_pack_dir, "scars_registry.db"))
      try:
        init_scars_db_schema(conn)
        conn.execute(
            "INSERT INTO scars (id, title, category, languages, wound, trap, reflex, socratic_probe, lifecycle, active) "
            "VALUES ('SCAR-PACK-ACME-0001', 'User-global private pack scar', 'ARCH', '[\"python\"]', 'Wound.', 'Trap.', 'Reflex.', 'Probe?', 'active', 1)"
        )
        conn.commit()
      finally:
        conn.close()

      user_cfg_path = AgentPathRegistry(home_dir=home_dir).get_profile("claude").global_config_path
      os.makedirs(os.path.dirname(user_cfg_path), exist_ok=True)
      with open(user_cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"packs": {"paths": [private_pack_dir]}}, fh)

      tel_db = os.path.join(tmp_dir, "scar_telemetry.db")
      tconn = sqlite3.connect(tel_db)
      try:
        init_telemetry_db_schema(tconn)
        for idx in (1, 2, 3):
          rid = f"ug-run-{idx}"
          tconn.execute(
              "INSERT INTO ticket_runs (run_id, repo_fingerprint, ticket_id, makeflow_version, completed_at) "
              "VALUES (?, 'fp', ?, '2.0.0', '2026-12-30T00:00:00Z')",
              (rid, f"GH-{idx}"),
          )
          tconn.execute(
              "INSERT INTO scar_exposures (run_id, scar_id, source_tier, exposure_kind) VALUES (?, 'SCAR-PACK-ACME-0001', 'pack-local', 'queried')",
              (rid,),
          )
        tconn.commit()
      finally:
        tconn.close()

      out, err = io.StringIO(), io.StringIO()
      rc = MaintainScarsScript().execute(
          [
              "automation-candidates",
              "--telemetry-db",
              tel_db,
              "--agent",
              "claude",
              "--home",
              home_dir,
              "--plugin-root",
              fake_plugin,
              "--tier",
              "pack-local",
              "--format",
              "json",
          ],
          stdout=out,
          stderr=err,
      )
      self.assertEqual(rc, 0, msg=err.getvalue())
      data = json.loads(out.getvalue())
      self.assertEqual(
          [c["scarId"] for c in data["automationCandidates"]],
          ["SCAR-PACK-ACME-0001"],
      )
      self.assertEqual(data["automationCandidates"][0]["sourceTier"], "pack-local")
      self.assertIn(
          "python3 scripts/scar_pack.py build",
          data["automationCandidates"][0]["recommendedAction"],
      )


if __name__ == "__main__":
  unittest.main()

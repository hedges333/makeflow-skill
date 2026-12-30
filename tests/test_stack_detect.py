"""Hermetic unit tests for deterministic Target 15 stack detection (GH-785)."""

import os
import subprocess
import tempfile
import unittest
from typing import Iterable, List

from lib.repo_tree import RepoTreeCollector


def _fake_runner_for_files(files: Iterable[str]):
  """Builds a deterministic RepoTreeCollector runner returning ``files``."""
  payload = "\x00".join(files) + ("\x00" if files else "")

  def _runner(cmd: List[str], cwd: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=cmd, returncode=0, stdout=payload, stderr=""
    )

  return _runner


def _write_files(root: str, file_map: dict) -> List[str]:
  """Creates relative files under ``root`` and returns sorted POSIX paths."""
  created: List[str] = []
  for rel_path, content in file_map.items():
    full_path = os.path.join(root, *rel_path.split("/"))
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    if isinstance(content, bytes):
      with open(full_path, "wb") as fh:
        fh.write(content)
    else:
      with open(full_path, "w", encoding="utf-8") as fh:
        fh.write(content)
    created.append(rel_path)
  return sorted(created)


class TestCollapseSubdirectories(unittest.TestCase):
  """Tests highest-level subdirectory collapsing invariants (GH-785)."""

  def test_empty_and_root_collapsing(self) -> None:
    """Root '.' collapses all nested subdirectories; empty returns empty tuple."""
    from lib.stack_detect import collapse_subdirectories

    self.assertEqual(collapse_subdirectories([]), ())
    self.assertEqual(
        collapse_subdirectories(["lib/sub", ".", "scripts/tools", "a/b/c"]),
        (".",),
    )

  def test_nested_collapsing_preserves_sibling_prefixes(self) -> None:
    """Drops descendants while keeping distinct sibling directories sharing a name prefix."""
    from lib.stack_detect import collapse_subdirectories

    collapsed = collapse_subdirectories([
        "backend/api/v1",
        "backend/models",
        "backend",
        "backend_admin/views",
        "ml/train",
        "ml/eval",
    ])
    self.assertEqual(
        collapsed,
        ("backend", "backend_admin/views", "ml/eval", "ml/train"),
    )

    collapsed_with_ml_root = collapse_subdirectories([
        "backend/api/v1",
        "backend",
        "ml",
        "ml/train",
        "ml/eval",
    ])
    self.assertEqual(collapsed_with_ml_root, ("backend", "ml"))


class TestStackDetectorSignalsAndManuals(unittest.TestCase):
  """Tests extension/manifest detection, collapsing, and polyglot manuals (GH-785)."""

  def test_single_stack_python_repo_ignores_generic_config_extensions(
      self,
  ) -> None:
    """Single-stack Python repo maps python to '.', resolves python.md, and skips json/yaml noise."""
    from lib.stack_detect import StackDetector

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "pyproject.toml": '[project]\nname = "demo"\n',
              "lib/app.py": "print('ok')\n",
              "tests/test_app.py": "assert True\n",
              "config.json": '{"ok": true}\n',
              ".github/workflows/ci.yml": "name: ci\n",
              "README.md": "# Demo\n",
          },
      )
      collector = RepoTreeCollector(
          tmp_dir, runner=_fake_runner_for_files(files)
      )
      result = StackDetector(
          tmp_dir,
          collector=collector,
          pack_discoverer=lambda **_: (),
      ).detect()

      self.assertEqual(result.languages, {"python": (".",)})
      self.assertEqual(result.frameworks, {})
      self.assertEqual(result.applications, {})
      self.assertEqual(
          [os.path.basename(p) for p in result.polyglot_manuals],
          ["python.md"],
      )

  def test_polyglot_monorepo_collapses_subprojects_and_resolves_companions(
      self,
  ) -> None:
    """Monorepo collapses nested dirs per stack and includes companion polyglot manuals."""
    from lib.stack_detect import StackDetector

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "frontend/package.json": '{"name": "web"}\n',
              "frontend/tsconfig.json": "{}\n",
              "frontend/src/components/App.tsx": "export const App = () => null;\n",
              "backend/pyproject.toml": '[project]\nname = "api"\n',
              "backend/api/v1/routes.py": "def index(): return {}\n",
              "ml/pyproject.toml": '[project]\nname = "ml"\n',
              "ml/models/net.py": "x = 1\n",
              "assets/3d/hero.blend": b"BLENDER",
              "assets/3d/props/crate.blend": b"BLENDER",
              "infra/main.tf": 'terraform {}\n',
              "infra/prod/network.tf": 'resource "x" "y" {}\n',
              "deploy/Dockerfile": "FROM python:3.12\n",
              "deploy/compose.yaml": "services: {}\n",
              "deploy/k8s/kustomization.yaml": "resources: []\n",
              "deploy/charts/app/Chart.yaml": "name: app\n",
              "e2e/playwright.config.ts": "export default {};\n",
          },
      )
      collector = RepoTreeCollector(
          tmp_dir, runner=_fake_runner_for_files(files)
      )
      result = StackDetector(
          tmp_dir,
          collector=collector,
          pack_discoverer=lambda **_: (),
      ).detect()

      self.assertEqual(
          result.languages,
          {
              "javascript": ("frontend",),
              "python": ("backend", "ml"),
              "typescript": ("e2e", "frontend"),
          },
      )
      self.assertEqual(
          result.applications,
          {
              "blender": ("assets/3d",),
              "docker": ("deploy",),
              "helm": ("deploy/charts/app",),
              "kustomize": ("deploy/k8s",),
              "playwright": ("e2e",),
              "terraform": ("infra",),
          },
      )
      manual_names = [os.path.basename(p) for p in result.polyglot_manuals]
      self.assertIn("typescript.md", manual_names)
      self.assertIn("javascript.md", manual_names)
      self.assertIn("python.md", manual_names)
      self.assertEqual(len(manual_names), len(set(manual_names)))

  def test_application_asset_markers_detect_creative_and_cad_tools(
      self,
  ) -> None:
    """Detects Simulink, Godot, Scribus, GIMP, Audacity, and KiCad assets."""
    from lib.stack_detect import StackDetector

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "sim/plant.slx": b"PK",
              "sim/legacy/ctrl.mdl": "Model {}",
              "game/project.godot": "[application]\n",
              "game/scenes/main.tscn": "[gd_scene]\n",
              "print/brochure.sla": "<SCRIBUSUTF8NEW/>",
              "art/banner.xcf": b"gimp xcf ",
              "audio/voice.aup3": b"SQLite",
              "pcb/board.kicad_pro": "{}",
          },
      )
      collector = RepoTreeCollector(
          tmp_dir, runner=_fake_runner_for_files(files)
      )
      result = StackDetector(
          tmp_dir,
          collector=collector,
          pack_discoverer=lambda **_: (),
      ).detect()

      self.assertEqual(
          result.applications,
          {
              "audacity": ("audio",),
              "gimp": ("art",),
              "godot": ("game",),
              "kicad": ("pcb",),
              "scribus": ("print",),
              "simulink": ("sim",),
          },
      )
      self.assertEqual(result.languages, {"gdscript": ("game",)})


class TestShebangAndManifestDetection(unittest.TestCase):
  """Tests bounded shebang reads, framework manifests, and resilience (GH-785)."""

  def test_extensionless_shebangs_and_binary_skipping(self) -> None:
    """Reads bounded 128-byte shebangs on extensionless files and skips binaries and extended files."""
    from lib.stack_detect import StackDetector

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "bin/pytool": "#!/usr/bin/env python3\nprint('hi')\n",
              "bin/shdeploy": "#!/bin/bash\necho ok\n",
              "bin/nodetool": "#!/usr/bin/env -S node --no-warnings\n",
              "bin/denotool": "#!/usr/bin/env deno\n",
              "bin/buntool": "#!/usr/bin/env bun\n",
              "bin/rbtool": "#!/usr/bin/env ruby\n",
              "bin/pltool": "#!/usr/bin/perl -w\n",
              "bin/pwshtool": "#!/usr/bin/env pwsh\n",
              "bin/rtool": "#!/usr/bin/env Rscript\n",
              "bin/luatool": "#!/usr/bin/env lua5.4\n",
              "bin/native_blob": b"\x7fELF\x00\x01\x02binary",
              "bin/nul_shebang": b"#!/usr/bin/env python3\x00corrupt",
              "bin/LICENSE": "MIT License\n",
              "docs/example.txt": "#!/usr/bin/env ruby\nnot an extensionless script\n",
          },
      )
      collector = RepoTreeCollector(
          tmp_dir, runner=_fake_runner_for_files(files)
      )
      result = StackDetector(
          tmp_dir,
          collector=collector,
          pack_discoverer=lambda **_: (),
      ).detect()

      self.assertEqual(
          result.languages,
          {
              "bash": ("bin",),
              "javascript": ("bin",),
              "lua": ("bin",),
              "perl": ("bin",),
              "powershell": ("bin",),
              "python": ("bin",),
              "r": ("bin",),
              "ruby": ("bin",),
          },
      )

  def test_manifest_dependency_parsing_across_ecosystems(self) -> None:
    """Extracts canonical frameworks from recognized manifests and marker files."""
    from lib.stack_detect import StackDetector

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "web/package.json": (
                  '{"dependencies": {"react": "^18.0.0", "next": "14.0.0"},'
                  ' "devDependencies": {"@playwright/test": "^1.40.0"}}\n'
              ),
              "spa/angular.json": "{}\n",
              "srv/package.json": (
                  '{"dependencies": {"vue": "^3.4.0", "express": "^4.19.0"}}\n'
              ),
              "api/pyproject.toml": (
                  '[project]\nname = "api"\n'
                  'dependencies = ["fastapi>=0.110", "SQLAlchemy[asyncio]>=2.0", "torch>=2.2", "amaranth>=0.5"]\n'
              ),
              "admin/manage.py": "# django manage\n",
              "worker/requirements-prod.txt": (
                  "# comment\n-r base.txt\nFlask==3.0.2\ndjango>=5.0\n"
              ),
              "rustsvc/Cargo.toml": (
                  '[package]\nname = "svc"\n[dependencies]\naxum = "0.7"\ntokio = { version = "1" }\n'
              ),
              "gosvc/go.mod": (
                  "module example.com/svc\n\nrequire (\n"
                  "\tgithub.com/gin-gonic/gin v1.10.0\n"
                  "\tgorm.io/gorm v1.25.0\n)\n"
              ),
              "rubysvc/Gemfile": 'source "https://rubygems.org"\ngem "rails", "~> 7.1"\n',
              "phpsvc/composer.json": '{"require": {"laravel/framework": "^11.0"}}\n',
              "javasvc/pom.xml": (
                  '<project xmlns="http://maven.apache.org/POM/4.0.0">'
                  "<dependencies><dependency>"
                  "<groupId>org.springframework.boot</groupId>"
                  "<artifactId>spring-boot-starter-web</artifactId>"
                  "</dependency></dependencies></project>\n"
              ),
              "ktsvc/build.gradle.kts": (
                  'dependencies { implementation("org.springframework.boot:spring-boot-starter:3.2.0") }\n'
              ),
              "hw/build.sbt": (
                  'libraryDependencies += "edu.berkeley.cs" %% "chisel3" % "3.6.0"\n'
                  'libraryDependencies += "com.github.spinalhdl" %% "spinalhdl-core" % "1.10.0"\n'
              ),
              "exsvc/mix.exs": (
                  'defp deps do\n  [{:phoenix, "~> 1.7"}, {:ecto, "~> 3.11"}]\nend\n'
              ),
              "dotsvc/App.csproj": (
                  '<Project Sdk="Microsoft.NET.Sdk.Web">'
                  "<ItemGroup>"
                  '<PackageReference Include="Microsoft.EntityFrameworkCore" Version="8.0.0" />'
                  "</ItemGroup></Project>\n"
              ),
              "jl/Project.toml": (
                  'name = "Viz"\n[deps]\nMakie = "ee78f7c6-11fb-53f2-987a-cfe4a2b5a57a"\n'
              ),
              "mobile/pubspec.yaml": (
                  "name: app\ndependencies:\n  flutter:\n    sdk: flutter\n"
                  "  flutter_riverpod: ^2.5.0\n"
              ),
          },
      )
      collector = RepoTreeCollector(
          tmp_dir, runner=_fake_runner_for_files(files)
      )
      result = StackDetector(
          tmp_dir,
          collector=collector,
          pack_discoverer=lambda **_: (),
      ).detect()

      self.assertEqual(result.frameworks.get("react"), ("web",))
      self.assertEqual(result.frameworks.get("nextjs"), ("web",))
      self.assertEqual(result.frameworks.get("playwright"), ("web",))
      self.assertEqual(result.frameworks.get("angular"), ("spa",))
      self.assertEqual(result.frameworks.get("vue"), ("srv",))
      self.assertEqual(result.frameworks.get("node"), ("srv",))
      self.assertEqual(result.frameworks.get("fastapi"), ("api",))
      self.assertEqual(result.frameworks.get("sqlalchemy"), ("api",))
      self.assertEqual(result.frameworks.get("pytorch"), ("api",))
      self.assertEqual(result.frameworks.get("amaranth"), ("api",))
      self.assertEqual(result.frameworks.get("django"), ("admin", "worker"))
      self.assertEqual(result.frameworks.get("flask"), ("worker",))
      self.assertEqual(result.frameworks.get("axum"), ("rustsvc",))
      self.assertEqual(result.frameworks.get("tokio"), ("rustsvc",))
      self.assertEqual(result.frameworks.get("gin"), ("gosvc",))
      self.assertEqual(result.frameworks.get("gorm"), ("gosvc",))
      self.assertEqual(result.frameworks.get("rails"), ("rubysvc",))
      self.assertEqual(result.frameworks.get("laravel"), ("phpsvc",))
      self.assertEqual(result.frameworks.get("spring"), ("javasvc", "ktsvc"))
      self.assertEqual(result.frameworks.get("chisel"), ("hw",))
      self.assertEqual(result.frameworks.get("spinalhdl"), ("hw",))
      self.assertEqual(result.frameworks.get("phoenix"), ("exsvc",))
      self.assertEqual(result.frameworks.get("ecto"), ("exsvc",))
      self.assertEqual(result.frameworks.get("aspnet"), ("dotsvc",))
      self.assertEqual(result.frameworks.get("efcore"), ("dotsvc",))
      self.assertEqual(result.frameworks.get("makie"), ("jl",))
      self.assertEqual(result.frameworks.get("flutter"), ("mobile",))
      self.assertEqual(result.frameworks.get("riverpod"), ("mobile",))

  def test_malformed_manifests_and_dtd_xml_degrade_safely(self) -> None:
    """Skips invalid JSON/TOML/UTF-8/XML and rejects DTD/ENTITY XML payloads (SCAR-LANG-PYTHON-SEC-0004)."""
    from lib.stack_detect import StackDetector

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "bad_js/package.json": "{not valid json",
              "bad_py/requirements.txt": b"\xff\xfe\x00invalid utf8",
              "bad_toml/pyproject.toml": "[project\nbroken = [",
              "bad_xml/pom.xml": "<project><unclosed>",
              "xxe_java/pom.xml": (
                  '<?xml version="1.0"?>'
                  '<!DOCTYPE lolz [<!ENTITY lol "lol">]>'
                  "<project><dependencies><dependency>"
                  "<groupId>org.springframework.boot</groupId>"
                  "<artifactId>spring-boot-starter-web</artifactId>"
                  "</dependency></dependencies></project>"
              ),
              "xxe_dotnet/App.csproj": (
                  '<!DOCTYPE proj [<!ENTITY x "y">]>'
                  '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>'
              ),
              "good_py/requirements.txt": "flask==3.0.0\n",
          },
      )
      collector = RepoTreeCollector(
          tmp_dir, runner=_fake_runner_for_files(files)
      )
      result = StackDetector(
          tmp_dir,
          collector=collector,
          pack_discoverer=lambda **_: (),
      ).detect()

      self.assertEqual(result.frameworks, {"flask": ("good_py",)})
      self.assertNotIn("spring", result.frameworks)
      self.assertNotIn("aspnet", result.frameworks)

  def test_toml_regex_fallback_parses_pyproject_cargo_and_julia(self) -> None:
    """Regex fallback handles multiline PEP 508 extras and ignores non-dependency arrays (BLOCKER-1)."""
    from unittest import mock
    import lib.stack_detect as stack_detect

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "py/pyproject.toml": (
                  '[project]\n'
                  'name = "demo"\n'
                  'keywords = ["django", "flask"]\n'
                  'classifiers = ["Framework :: Django"]\n'
                  'dependencies = [\n'
                  '  "SQLAlchemy[asyncio]>=2.0",\n'
                  '  "fastapi>=0.100",\n'
                  '  "torch>=2.0",\n'
                  ']\n'
                  '[project.optional-dependencies]\n'
                  'hw = [\n'
                  '  "amaranth[sim]>=0.5",\n'
                  '  "pydantic>=2.0",\n'
                  ']\n'
                  '[tool.poetry.dependencies]\n'
                  'celery = "^5.0"\n'
              ),
              "rs/Cargo.toml": '[dependencies]\naxum = "0.7"\n',
              "jl/Project.toml": '[deps]\nMakie = "ee78f7c6-11fb-53f2-987a-cfe4a2b5a57a"\n',
          },
      )
      collector = RepoTreeCollector(
          tmp_dir, runner=_fake_runner_for_files(files)
      )
      with mock.patch.object(stack_detect, "_tomllib", None):
        result = stack_detect.StackDetector(
            tmp_dir,
            collector=collector,
            pack_discoverer=lambda **_: (),
        ).detect()

      self.assertEqual(result.frameworks.get("sqlalchemy"), ("py",))
      self.assertEqual(result.frameworks.get("fastapi"), ("py",))
      self.assertEqual(result.frameworks.get("pytorch"), ("py",))
      self.assertEqual(result.frameworks.get("amaranth"), ("py",))
      self.assertEqual(result.frameworks.get("pydantic"), ("py",))
      self.assertEqual(result.frameworks.get("celery"), ("py",))
      self.assertNotIn("django", result.frameworks)
      self.assertNotIn("flask", result.frameworks)
      self.assertEqual(result.frameworks.get("axum"), ("rs",))
      self.assertEqual(result.frameworks.get("makie"), ("jl",))

  def test_toml_parsers_propagate_unexpected_runtime_errors_and_return_immutable_maps(
      self,
  ) -> None:
    """TOML parsers catch only decode errors (BLOCKER-2) and result mappings stay immutable (NBO-1)."""
    from unittest import mock
    import lib.stack_detect as stack_detect

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {"py/pyproject.toml": '[project]\ndependencies = ["fastapi"]\n'},
      )
      collector = RepoTreeCollector(
          tmp_dir, runner=_fake_runner_for_files(files)
      )
      result = stack_detect.StackDetector(
          tmp_dir,
          collector=collector,
          pack_discoverer=lambda **_: (),
      ).detect()
      with self.assertRaises(TypeError):
        result.languages["ruby"] = (".",)  # type: ignore[index]
      with self.assertRaises(TypeError):
        result.frameworks["flask"] = (".",)  # type: ignore[index]
      with self.assertRaises(TypeError):
        result.applications["godot"] = (".",)  # type: ignore[index]

      if stack_detect._tomllib is not None:
        with mock.patch.object(
            stack_detect._tomllib, "loads", side_effect=RuntimeError("boom")
        ):
          with self.assertRaises(RuntimeError):
            stack_detect.StackDetector(
                tmp_dir,
                collector=collector,
                pack_discoverer=lambda **_: (),
            ).detect()


class TestPackSuggestionsAndCli(unittest.TestCase):
  """Tests advisory Scar Pack suggestions and DetectStackScript CLI (GH-785)."""

  def _make_discovered_pack(
      self,
      *,
      pack_id: str,
      name: str,
      kind: str,
      languages: tuple,
      applications: tuple = (),
      source: str = "bundled",
  ):
    from lib.packs.discovery import DiscoveredPack
    from lib.packs.manifest import PackManifest

    manifest = PackManifest(
        id=pack_id,
        name=name,
        kind=kind,
        version="1.0.0",
        languages=languages,
        license="MIT",
        manifest_sha256="a" * 64,
        applications=applications,
    )
    return DiscoveredPack(
        manifest=manifest,
        pack_dir=f"/packs/{pack_id}",
        manifest_path=f"/packs/{pack_id}/pack.json",
        source=source,
    )

  def test_pack_suggestions_preserve_opt_in_and_avoid_false_positives(
      self,
  ) -> None:
    """Suggests matching app/language packs without false positives or activation."""
    from lib.stack_detect import StackDetector

    packs = (
        self._make_discovered_pack(
            pack_id="blender-mcp",
            name="Blender MCP Scar Pack",
            kind="application_mcp",
            languages=("python",),
            applications=("blender",),
        ),
        self._make_discovered_pack(
            pack_id="nist-ssdf",
            name="NIST SSDF Compliance Pack",
            kind="compliance",
            languages=("universal",),
            applications=(),
        ),
        self._make_discovered_pack(
            pack_id="rust-embedded",
            name="Rust Embedded Pack",
            kind="domain",
            languages=("rust",),
            applications=(),
        ),
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      # 1. Pure Python repo must NOT trigger blender-mcp or universal nist-ssdf
      py_files = _write_files(tmp_dir, {"app.py": "x = 1\n"})
      res_py = StackDetector(
          tmp_dir,
          collector=RepoTreeCollector(
              tmp_dir, runner=_fake_runner_for_files(py_files)
          ),
          pack_discoverer=lambda **_: packs,
      ).detect()
      self.assertEqual(res_py.suggested_packs, ())

      # 2. Repo with .blend and Cargo.toml suggests blender-mcp and rust-embedded only
      mixed_files = _write_files(
          tmp_dir,
          {
              "app.py": "x = 1\n",
              "scenes/hero.blend": b"BLENDER",
              "firmware/Cargo.toml": '[package]\nname = "fw"\n',
          },
      )
      res_mixed = StackDetector(
          tmp_dir,
          collector=RepoTreeCollector(
              tmp_dir, runner=_fake_runner_for_files(mixed_files)
          ),
          pack_discoverer=lambda **_: packs,
      ).detect()

      self.assertEqual(
          [p.id for p in res_mixed.suggested_packs],
          ["blender-mcp", "rust-embedded"],
      )
      blender_sug = res_mixed.suggested_packs[0]
      self.assertEqual(blender_sug.matched_applications, ("blender",))
      self.assertEqual(blender_sug.matched_languages, ("python",))
      rust_sug = res_mixed.suggested_packs[1]
      self.assertEqual(rust_sug.matched_applications, ())
      self.assertEqual(rust_sug.matched_languages, ("rust",))

      # Opt-in isolation: neither config.json nor ticket_packs.json is created
      self.assertFalse(
          os.path.exists(os.path.join(tmp_dir, ".workflow", "config.json"))
      )
      self.assertFalse(
          os.path.exists(
              os.path.join(tmp_dir, ".workflow", "state", "ticket_packs.json")
          )
      )

  def test_pack_discovery_errors_degrade_gracefully(self) -> None:
    """Broken installed pack manifests never crash stack detection."""
    from lib.packs.manifest import PackValidationError
    from lib.stack_detect import StackDetector

    def _broken_discoverer(**_):
      raise PackValidationError("corrupt pack manifest")

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(tmp_dir, {"main.py": "print(1)\n"})
      result = StackDetector(
          tmp_dir,
          collector=RepoTreeCollector(
              tmp_dir, runner=_fake_runner_for_files(files)
          ),
          pack_discoverer=_broken_discoverer,
      ).detect()
      self.assertEqual(result.languages, {"python": (".",)})
      self.assertEqual(result.suggested_packs, ())

  def test_cli_json_text_and_blank_path_rejection(self) -> None:
    """DetectStackScript emits JSON/text with isolated HOME and rejects blank/missing paths (NBO-2)."""
    import io
    import json
    from unittest import mock
    from lib.stack_detect import DetectStackScript
    import scripts.detect_stack as detect_stack_script

    self.assertIs(detect_stack_script.DetectStackScript, DetectStackScript)

    with (
        tempfile.TemporaryDirectory() as tmp_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      subprocess.run(
          ["git", "init", "-q"],
          cwd=tmp_dir,
          check=True,
          capture_output=True,
      )
      _write_files(
          tmp_dir,
          {
              "api/pyproject.toml": '[project]\ndependencies = ["fastapi"]\n',
              "scenes/prop.blend": b"BLENDER",
          },
      )

      with mock.patch.dict(os.environ, {"HOME": fake_home}, clear=False):
        out_json = io.StringIO()
        err_json = io.StringIO()
        rc_json = DetectStackScript().execute(
            ["--repo-root", tmp_dir, "--json"],
            stdout=out_json,
            stderr=err_json,
        )
        self.assertEqual(rc_json, 0, err_json.getvalue())
        payload = json.loads(out_json.getvalue())
        self.assertEqual(payload["languages"], {"python": ["api"]})
        self.assertEqual(payload["frameworks"], {"fastapi": ["api"]})
        self.assertEqual(payload["applications"], {"blender": ["scenes"]})
        self.assertTrue(
            any(p.endswith("python.md") for p in payload["polyglot_manuals"])
        )
        self.assertIn(
            "blender-mcp",
            [p["id"] for p in payload["suggested_packs"]],
        )

        out_txt = io.StringIO()
        err_txt = io.StringIO()
        rc_txt = DetectStackScript().execute(
            ["--repo-root", tmp_dir],
            stdout=out_txt,
            stderr=err_txt,
        )
        self.assertEqual(rc_txt, 0, err_txt.getvalue())
        text = out_txt.getvalue()
        self.assertIn("Languages:", text)
        self.assertIn("python: api", text)
        self.assertIn("Frameworks:", text)
        self.assertIn("fastapi: api", text)
        self.assertIn("Applications:", text)
        self.assertIn("blender: scenes", text)
        self.assertIn("blender-mcp", text)

        # Explicit empty/whitespace path flags and missing repo root must fail fast
        missing_dir = os.path.join(tmp_dir, "does-not-exist")
        for bad_args, expected_token in (
            (["--repo-root", ""], "--repo-root"),
            (["--repo-root", "   "], "--repo-root"),
            (["--repo-root", tmp_dir, "--plugin-root", ""], "--plugin-root"),
            (["--repo-root", tmp_dir, "--plugin-root", "   "], "--plugin-root"),
            (["--repo-root", missing_dir], "does not exist"),
        ):
          out_bad = io.StringIO()
          err_bad = io.StringIO()
          rc_bad = DetectStackScript().execute(
              bad_args, stdout=out_bad, stderr=err_bad
          )
          self.assertNotEqual(rc_bad, 0)
          self.assertIn(expected_token, err_bad.getvalue())


class TestStateMakefileAndGuidanceIntegration(unittest.TestCase):
  """Tests .workflow/state/Makefile detect-stack recipe and Target 15 docs (GH-785)."""

  def test_generate_state_makefile_exposes_detect_stack_without_new_exports(
      self,
  ) -> None:
    """State Makefile declares detect-stack phony target, unexported JSON, and runs end-to-end."""
    import json
    from lib.gates.state_makefile import generate_state_makefile

    with tempfile.TemporaryDirectory() as tmp_dir:
      subprocess.run(
          ["git", "init", "-q"],
          cwd=tmp_dir,
          check=True,
          capture_output=True,
      )
      _write_files(tmp_dir, {"svc/go.mod": "module ex\nrequire github.com/gin-gonic/gin v1.10.0\n"})

      mk_text = generate_state_makefile(tmp_dir)
      self.assertIn("detect-stack", mk_text)
      self.assertIn("detect-stack:\n", mk_text)
      self.assertIn("JSON ?=\n", mk_text)
      self.assertIn("detect_stack.py", mk_text)

      exported = set()
      for line in mk_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("export "):
          exported.update(stripped[len("export "):].split())
      self.assertNotIn("JSON", exported)
      self.assertEqual(len(exported), 20)

      mk_path = os.path.join(tmp_dir, "state.mk")
      with open(mk_path, "w", encoding="utf-8") as fh:
        fh.write(mk_text)

      child_env = {
          k: v
          for k, v in os.environ.items()
          if k not in ("MAKELEVEL", "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEOVERRIDES")
      }
      proc = subprocess.run(
          ["make", "--no-print-directory", "-f", mk_path, "detect-stack", "JSON=1"],
          cwd=tmp_dir,
          env=child_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc.returncode, 0, proc.stderr)
      payload = json.loads(proc.stdout)
      self.assertEqual(payload["languages"], {"go": ["svc"]})
      self.assertEqual(payload["frameworks"], {"gin": ["svc"]})

  def test_target15_manuals_reference_detect_stack_and_scar_query_wiring(
      self,
  ) -> None:
    """Target 15 reference manuals wire detect-stack into archaeology and scar queries."""
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for rel in (
        "skills/makeflow/references/02_archaeology_and_planning.md",
        "skills/makeflow/references/11_polyglot_monorepos.md",
    ):
      with open(os.path.join(repo_root, rel), "r", encoding="utf-8") as fh:
        content = fh.read()
      self.assertIn("detect-stack", content, rel)
      self.assertIn("scripts/detect_stack.py", content, rel)
      self.assertIn("workflow_query_scars", content, rel)


if __name__ == "__main__":
  unittest.main()

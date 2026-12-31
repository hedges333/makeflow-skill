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


class TestMcpConfigDetector(unittest.TestCase):
  """Tests project-local and user-global MCP config discovery and secret safety (GH-859)."""

  def test_detects_all_project_local_json_and_toml_mcp_configs(self) -> None:
    """Parses all supported JSON and TOML MCP config files including ignored root dot-configs."""
    import json
    from lib.mcp_config_detect import McpConfigDetector, _tomllib

    with tempfile.TemporaryDirectory() as tmp_dir:
      tracked_files = _write_files(
          tmp_dir,
          {
              ".mcp.json": json.dumps({
                  "mcpServers": {
                      "playwright": {
                          "command": "npx",
                          "args": ["-y", "@playwright/mcp@latest"],
                      }
                  }
              }),
              "mcp.json": json.dumps({
                  "mcpServers": {
                      "devtools": {
                          "command": "npx",
                          "args": ["-y", "chrome-devtools-mcp"],
                      }
                  }
              }),
              "mcp_config.json": json.dumps({
                  "mcpServers": {
                      "makeflow": {
                          "command": "python3",
                          "args": ["./mcp/server.py"],
                      },
                      "terraform": {
                          "command": "/usr/local/bin/terraform-mcp-server",
                          "args": ["stdio"],
                      },
                  }
              }),
              ".vscode/mcp.json": json.dumps({
                  "servers": {
                      "k8s": {
                          "command": "npx",
                          "args": ["-y", "kubernetes-mcp-server"],
                      }
                  }
              }),
              ".gemini/settings.json": json.dumps({
                  "mcpServers": {
                      "docker-gw": {
                          "command": "docker",
                          "args": ["mcp-gateway"],
                      }
                  }
              }),
              ".claude/settings.json": json.dumps({
                  "mcpServers": {
                      "godot": {
                          "command": "npx",
                          "args": ["-y", "godot-mcp"],
                      }
                  }
              }),
              "opencode.json": json.dumps({
                  "mcp": {
                      "makeflow": {
                          "type": "local",
                          "command": ["python3", "/opt/makeflow/mcp/server.py"],
                          "enabled": True,
                      },
                      "blender": {
                          "type": "local",
                          "command": ["uvx", "blender-mcp"],
                          "enabled": True,
                      },
                  }
              }),
              "services/web/.mcp.json": json.dumps({
                  "mcpServers": {
                      "playwright": {
                          "command": "npx",
                          "args": ["-y", "@playwright/mcp"],
                      }
                  }
              }),
          },
      )
      # Ignored root dot-configs written on disk but omitted from tree_files
      _write_files(
          tmp_dir,
          {
              ".cursor/mcp.json": json.dumps({
                  "mcpServers": {
                      "blender-scene": {
                          "command": "uv",
                          "args": [
                              "--directory",
                              "/private/home/alice/work",
                              "run",
                              "blender-mcp",
                          ],
                      }
                  }
              }),
              ".grok/config.toml": (
                  '[mcp_servers.kicad]\n'
                  'command = "python3"\n'
                  'args = ["-m", "kicad_mcp"]\n'
              ),
          },
      )

      scan = McpConfigDetector(tmp_dir).detect(tree_files=tracked_files)
      self.assertEqual(
          scan.mcp_servers["@playwright/mcp"],
          (".mcp.json", "services/web/.mcp.json"),
      )
      self.assertEqual(scan.mcp_servers["chrome-devtools-mcp"], ("mcp.json",))
      self.assertEqual(
          scan.mcp_servers["terraform-mcp-server"], ("mcp_config.json",)
      )
      self.assertEqual(
          scan.mcp_servers["kubernetes-mcp-server"], (".vscode/mcp.json",)
      )
      self.assertEqual(
          scan.mcp_servers["mcp-gateway"], (".gemini/settings.json",)
      )
      self.assertEqual(
          scan.mcp_servers["godot-mcp"], (".claude/settings.json",)
      )
      self.assertEqual(
          scan.mcp_servers["blender-mcp"],
          (".cursor/mcp.json", "opencode.json"),
      )
      self.assertNotIn("makeflow", scan.mcp_servers)
      if _tomllib is not None:
        self.assertEqual(
            scan.mcp_servers["kicad_mcp"], (".grok/config.toml",)
        )
        self.assertIn("kicad", scan.applications)

      for expected_app in (
          "playwright",
          "chrome-devtools",
          "terraform",
          "kubernetes",
          "docker",
          "godot",
          "blender",
      ):
        self.assertIn(expected_app, scan.applications)

      # Immutability check (SCAR-LANG-PYTHON-DATA-0003)
      with self.assertRaises(TypeError):
        scan.mcp_servers["injected"] = ("bad",)  # type: ignore[index]

  def test_excludes_secrets_env_headers_urls_and_secret_cli_flags(self) -> None:
    """Never reads, stores, or emits env blocks, headers, URL credentials, or secret args."""
    import json
    from lib.mcp_config_detect import McpConfigDetector

    secrets = (
        "SUPER_SECRET_ENV_VALUE",
        "OPENCODE_SECRET_ENV",
        "Bearer_Secret_Header_Token",
        "AUTH_OBJ_SECRET_777",
        "UrlUserPass123",
        "url_query_secret_999",
        "ghp_SuperSecretArgToken123456",
        "sk-live-InlineSecretKey987654",
        "TopSecretDbPass",
        "/Users/private-alice/secret-dir",
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              ".mcp.json": json.dumps({
                  "mcpServers": {
                      "playwright-sec": {
                          "command": "npx",
                          "args": [
                              "-y",
                              "--token",
                              "ghp_SuperSecretArgToken123456",
                              "--api-key=sk-live-InlineSecretKey987654",
                              "-e",
                              "DB_PASS=TopSecretDbPass",
                              "--cwd",
                              "/Users/private-alice/secret-dir",
                              "@playwright/mcp@1.2.3",
                          ],
                          "env": {
                              "API_TOKEN": "SUPER_SECRET_ENV_VALUE",
                          },
                          "headers": {
                              "Authorization": "Bearer_Secret_Header_Token",
                          },
                          "auth": {
                              "bearer": "AUTH_OBJ_SECRET_777",
                          },
                          "url": (
                              "https://admin:UrlUserPass123@mcp.internal/sse"
                              "?token=url_query_secret_999"
                          ),
                      },
                      "kubernetes": {
                          "url": (
                              "https://admin:UrlUserPass123@k8s.internal/mcp"
                              "?api_key=url_query_secret_999"
                          ),
                          "headers": {
                              "X-Api-Key": "Bearer_Secret_Header_Token",
                          },
                      },
                  }
              }),
              "opencode.json": json.dumps({
                  "mcp": {
                      "blender": {
                          "type": "local",
                          "command": ["uvx", "blender-mcp"],
                          "environment": {
                              "SECRET_TOKEN": "OPENCODE_SECRET_ENV",
                          },
                          "enabled": True,
                      }
                  }
              }),
          },
      )

      scan = McpConfigDetector(tmp_dir).detect(tree_files=files)
      self.assertEqual(scan.mcp_servers["@playwright/mcp"], (".mcp.json",))
      self.assertEqual(scan.mcp_servers["kubernetes"], (".mcp.json",))
      self.assertEqual(scan.mcp_servers["blender-mcp"], ("opencode.json",))
      self.assertEqual(
          scan.applications,
          frozenset({"playwright", "kubernetes", "blender"}),
      )

      serialized = json.dumps({
          "mcp_servers": {k: list(v) for k, v in scan.mcp_servers.items()},
          "applications": sorted(scan.applications),
      })
      for secret in secrets:
        self.assertNotIn(secret, serialized)

  def test_skips_makeflow_self_server_disabled_and_malformed_configs(self) -> None:
    """Self-filters makeflow entries, skips disabled servers, and degrades softly on bad files."""
    import json
    from unittest import mock
    import lib.mcp_config_detect as mcp_mod

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "mcp_config.json": json.dumps({
                  "mcpServers": {
                      "makeflow": {
                          "command": "python3",
                          "args": ["./mcp/server.py"],
                      },
                      "makeflow_makeflow": {
                          "command": "python3",
                          "args": ["/opt/plugins/makeflow/mcp/server.py"],
                      },
                      "disabled-blender": {
                          "command": "uvx",
                          "args": ["blender-mcp"],
                          "disabled": True,
                      },
                      "internal-notes": {
                          "command": "npx",
                          "args": ["-y", "acme-internal-notes-mcp"],
                      },
                  }
              }),
              "opencode.json": json.dumps({
                  "mcp": {
                      "disabled-godot": {
                          "type": "local",
                          "command": ["npx", "-y", "godot-mcp"],
                          "enabled": False,
                      }
                  }
              }),
              ".mcp.json": "{not valid json",
              "mcp.json": "[1, 2, 3]",
              ".cursor/mcp.json": b"\x00\x01binary",
              ".grok/config.toml": "[mcp_servers.broken\ncommand = ",
          },
      )

      scan = mcp_mod.McpConfigDetector(tmp_dir).detect(tree_files=files)
      self.assertEqual(
          dict(scan.mcp_servers),
          {"acme-internal-notes-mcp": ("mcp_config.json",)},
      )
      self.assertEqual(scan.applications, frozenset())

      # Missing tomllib degrades cleanly without raising
      _write_files(
          tmp_dir,
          {
              ".grok/config.toml": (
                  '[mcp_servers.terraform]\n'
                  'command = "terraform-mcp-server"\n'
              ),
          },
      )
      with mock.patch.object(mcp_mod, "_tomllib", None):
        scan_no_toml = mcp_mod.McpConfigDetector(tmp_dir).detect(
            tree_files=files
        )
        self.assertNotIn("terraform-mcp-server", scan_no_toml.mcp_servers)

  def test_detects_opencode_v2_mcp_servers_jsonc_and_nested_config(
      self,
  ) -> None:
    """Detects OpenCode v2 mcp.servers in opencode.json, opencode.jsonc, and .opencode/ without leaking secrets (GH-921)."""
    import json
    from lib.mcp_config_detect import (
        McpConfigDetector,
        is_project_mcp_config_path,
    )

    for rel in (
        "opencode.json",
        "opencode.jsonc",
        ".opencode/opencode.json",
        ".opencode/opencode.jsonc",
    ):
      self.assertTrue(is_project_mcp_config_path(rel), f"Expected match: {rel}")

    with tempfile.TemporaryDirectory() as tmp_dir:
      fake_home = os.path.join(tmp_dir, "home")
      ws_dir = os.path.join(tmp_dir, "repo")
      os.makedirs(os.path.join(fake_home, ".config", "opencode"), exist_ok=True)
      os.makedirs(ws_dir, exist_ok=True)

      # V2 opencode.json with mcp.servers + timeout + legacy top-level key (V2 wins per SCAR-DATA-0016)
      files = _write_files(
          ws_dir,
          {
              "opencode.json": json.dumps({
                  "$schema": "https://opencode.ai/config.json",
                  "mcp": {
                      "timeout": {"startup": 30000, "catalog": 30000},
                      "legacy-ignored": {
                          "type": "local",
                          "command": ["npx", "-y", "godot-mcp"],
                          "enabled": True,
                      },
                      "servers": {
                          "makeflow": {
                              "type": "local",
                              "command": ["python3", "/opt/mf/mcp/server.py"],
                              "disabled": False,
                          },
                          "blender": {
                              "type": "local",
                              "command": ["uvx", "blender-mcp"],
                              "environment": {
                                  "API_KEY": "OPENCODE_V2_SECRET_VALUE",
                              },
                              "disabled": False,
                          },
                          "disabled-k8s": {
                              "type": "local",
                              "command": ["npx", "-y", "kubernetes-mcp-server"],
                              "disabled": True,
                          },
                      },
                  },
              }),
              ".opencode/opencode.jsonc": (
                  "{\n"
                  "  // Leading line comment\n"
                  '  "$schema": "https://opencode.ai/config.json",\n'
                  '  "mcp": {\n'
                  "    /* Block comment before servers */\n"
                  '    "servers": {\n'
                  '      "playwright": {\n'
                  '        "type": "local",\n'
                  '        "command": ["npx", "-y", "@playwright/mcp"],\n'
                  '        "disabled": false,\n'
                  "      },\n"
                  '      "remote-docs": {\n'
                  '        "type": "remote",\n'
                  '        "url": "https://mcp.example.com/mcp",\n'
                  '        "disabled": false,\n'
                  "      },\n"
                  "    },\n"
                  "  },\n"
                  "}\n"
              ),
          },
      )

      # User-global opencode.jsonc with comments and trailing comma
      user_jsonc = os.path.join(
          fake_home, ".config", "opencode", "opencode.jsonc"
      )
      with open(user_jsonc, "w", encoding="utf-8") as fh:
        fh.write(
            "{\n"
            "  // User global OpenCode v2 config\n"
            '  "mcp": {\n'
            '    "servers": {\n'
            '      "terraform": {\n'
            '        "type": "local",\n'
            '        "command": ["npx", "-y", "terraform-mcp-server"],\n'
            '        "disabled": false,\n'
            "      },\n"
            "    },\n"
            "  },\n"
            "}\n"
        )

      scan = McpConfigDetector(
          ws_dir,
          include_user_mcp_config=True,
          home_dir=fake_home,
          agent="opencode",
      ).detect(tree_files=files)
      self.assertEqual(scan.mcp_servers["blender-mcp"], ("opencode.json",))
      self.assertEqual(
          scan.mcp_servers["@playwright/mcp"], (".opencode/opencode.jsonc",)
      )
      self.assertEqual(
          scan.mcp_servers["remote-docs"], (".opencode/opencode.jsonc",)
      )
      self.assertEqual(
          scan.mcp_servers["terraform-mcp-server"],
          ("~/.config/opencode/opencode.jsonc",),
      )
      self.assertNotIn("servers", scan.mcp_servers)
      self.assertNotIn("timeout", scan.mcp_servers)
      self.assertNotIn("makeflow", scan.mcp_servers)
      self.assertNotIn("kubernetes-mcp-server", scan.mcp_servers)
      self.assertNotIn("godot-mcp", scan.mcp_servers)
      self.assertEqual(
          scan.applications,
          frozenset({"blender", "playwright", "terraform"}),
      )
      self.assertNotIn(
          "OPENCODE_V2_SECRET_VALUE",
          json.dumps({k: list(v) for k, v in scan.mcp_servers.items()}),
      )

  def test_oversized_config_docker_image_and_dot_slash_path_matching(
      self,
  ) -> None:
    """Rejects oversized MCP files safely, extracts docker image leaf, and handles ./ prefixes."""
    import json
    from lib.mcp_config_detect import (
        McpConfigDetector,
        _MAX_MANIFEST_BYTES,
        is_project_mcp_config_path,
    )

    self.assertTrue(is_project_mcp_config_path("./.cursor/mcp.json"))
    self.assertTrue(is_project_mcp_config_path("./.mcp.json"))
    self.assertFalse(is_project_mcp_config_path("src/app.py"))

    with tempfile.TemporaryDirectory() as tmp_dir:
      oversized = '{"mcpServers": {"huge": {"command": "blender-mcp", "pad": "' + (
          "x" * (_MAX_MANIFEST_BYTES + 64)
      ) + '"}}}'
      files = _write_files(
          tmp_dir,
          {
              ".mcp.json": oversized,
              "mcp.json": json.dumps({
                  "mcpServers": {
                      "tf-docker": {
                          "command": "docker",
                          "args": [
                              "run",
                              "-i",
                              "--rm",
                              "-e",
                              "TF_TOKEN=SuperHiddenDockerSecret",
                              "ghcr.io/hashicorp/terraform-mcp-server:v1.0.0",
                          ],
                      }
                  }
              }),
          },
      )
      scan = McpConfigDetector(tmp_dir).detect(tree_files=files)
      self.assertEqual(
          dict(scan.mcp_servers), {"terraform-mcp-server": ("mcp.json",)}
      )
      self.assertEqual(scan.applications, frozenset({"terraform"}))
      self.assertNotIn("SuperHiddenDockerSecret", str(scan.mcp_servers))

  def test_stack_detector_suggests_application_mcp_pack_without_static_files(
      self,
  ) -> None:
    """Suggests installed application_mcp packs from MCP config even with zero static app files."""
    import json
    from lib.packs.discovery import DiscoveredPack
    from lib.packs.manifest import PackManifest
    from lib.stack_detect import StackDetectionResult, StackDetector

    blender_pack = DiscoveredPack(
        manifest=PackManifest(
            id="blender-mcp",
            name="Blender MCP Scar Pack",
            kind="application_mcp",
            version="1.0.0",
            languages=("python",),
            license="MIT",
            manifest_sha256="b" * 64,
            applications=("blender",),
        ),
        pack_dir="/packs/blender-mcp",
        manifest_path="/packs/blender-mcp/pack.json",
        source="bundled",
    )

    # Backward-compatible StackDetectionResult construction without mcp_servers
    legacy_res = StackDetectionResult(
        repo_root="/tmp/repo",
        total_files=1,
        languages={"python": (".",)},
        frameworks={},
        applications={},
    )
    self.assertEqual(dict(legacy_res.mcp_servers), {})

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "README.md": "# Scene tooling\n",
              ".mcp.json": json.dumps({
                  "mcpServers": {
                      "blender": {
                          "command": "uvx",
                          "args": ["blender-mcp"],
                          "env": {"BLENDER_TOKEN": "DO_NOT_LEAK_TOKEN"},
                      }
                  }
              }),
          },
      )
      result = StackDetector(
          tmp_dir,
          collector=RepoTreeCollector(
              tmp_dir, runner=_fake_runner_for_files(files)
          ),
          pack_discoverer=lambda **_: (blender_pack,),
      ).detect()

      self.assertEqual(dict(result.applications), {})
      self.assertEqual(dict(result.mcp_servers), {"blender-mcp": (".mcp.json",)})
      self.assertEqual([p.id for p in result.suggested_packs], ["blender-mcp"])
      self.assertEqual(
          result.suggested_packs[0].matched_applications, ("blender",)
      )

      with self.assertRaises(TypeError):
        result.mcp_servers["injected"] = ("bad",)  # type: ignore[index]

      payload = result.to_dict()
      self.assertEqual(payload["mcp_servers"], {"blender-mcp": [".mcp.json"]})
      for legacy_key in (
          "repo_root",
          "total_files",
          "languages",
          "frameworks",
          "applications",
          "polyglot_manuals",
          "framework_manuals",
          "suggested_packs",
      ):
        self.assertIn(legacy_key, payload)

      text = result.format_text()
      self.assertIn("MCP servers:", text)
      self.assertIn("blender-mcp: .mcp.json", text)
      self.assertNotIn("DO_NOT_LEAK_TOKEN", json.dumps(payload))
      self.assertNotIn("DO_NOT_LEAK_TOKEN", text)

  def test_include_user_mcp_config_opt_in_cli_and_default_off(self) -> None:
    """User-global MCP config is off by default and activates only with --include-user-mcp-config."""
    import io
    import json
    from unittest import mock
    from lib.mcp_config_detect import _tomllib
    from lib.stack_detect import DetectStackScript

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
      _write_files(tmp_dir, {"README.md": "# Empty project\n"})
      _write_files(
          fake_home,
          {
              ".cursor/mcp.json": json.dumps({
                  "mcpServers": {
                      "blender": {
                          "command": "uvx",
                          "args": ["blender-mcp"],
                          "env": {"BLENDER_API_KEY": "USER_HOME_SECRET_42"},
                      }
                  }
              }),
              ".codex/config.toml": (
                  '[mcp_servers.terraform]\n'
                  'command = "terraform-mcp-server"\n'
                  '[mcp_servers.terraform.env]\n'
                  'TF_API_TOKEN = "CODEX_SECRET_99"\n'
              ),
          },
      )

      env_cursor = {"HOME": fake_home, "MAKEFLOW_AGENT": "cursor"}
      with mock.patch.dict(os.environ, env_cursor, clear=False):
        out_default = io.StringIO()
        err_default = io.StringIO()
        rc_default = DetectStackScript().execute(
            ["--repo-root", tmp_dir, "--json"],
            stdout=out_default,
            stderr=err_default,
        )
        self.assertEqual(rc_default, 0, err_default.getvalue())
        default_payload = json.loads(out_default.getvalue())
        self.assertEqual(default_payload["mcp_servers"], {})
        self.assertEqual(default_payload["suggested_packs"], [])

        out_optin = io.StringIO()
        err_optin = io.StringIO()
        rc_optin = DetectStackScript().execute(
            ["--repo-root", tmp_dir, "--include-user-mcp-config", "--json"],
            stdout=out_optin,
            stderr=err_optin,
        )
        self.assertEqual(rc_optin, 0, err_optin.getvalue())
        optin_raw = out_optin.getvalue()
        optin_payload = json.loads(optin_raw)
        self.assertEqual(
            optin_payload["mcp_servers"],
            {"blender-mcp": ["~/.cursor/mcp.json"]},
        )
        self.assertIn(
            "blender-mcp",
            [p["id"] for p in optin_payload["suggested_packs"]],
        )
        self.assertNotIn("USER_HOME_SECRET_42", optin_raw)
        self.assertNotIn(fake_home, json.dumps(optin_payload["mcp_servers"]))

      if _tomllib is not None:
        env_codex = {"HOME": fake_home, "MAKEFLOW_AGENT": "codex"}
        with mock.patch.dict(os.environ, env_codex, clear=False):
          out_codex = io.StringIO()
          err_codex = io.StringIO()
          rc_codex = DetectStackScript().execute(
              ["--repo-root", tmp_dir, "--include-user-mcp-config", "--json"],
              stdout=out_codex,
              stderr=err_codex,
          )
          self.assertEqual(rc_codex, 0, err_codex.getvalue())
          codex_raw = out_codex.getvalue()
          codex_payload = json.loads(codex_raw)
          self.assertEqual(
              codex_payload["mcp_servers"],
              {"terraform-mcp-server": ["~/.codex/config.toml"]},
          )
          self.assertNotIn("CODEX_SECRET_99", codex_raw)

  def test_local_script_and_url_targets_fail_closed_without_leaking_trailing_args(
      self,
  ) -> None:
    """Stops scanning after rejected local script or URL targets so trailing secrets never leak (BLOCKER-1)."""
    import json
    from lib.mcp_config_detect import McpConfigDetector

    leaked_tokens = (
        "opaque_node_secret_abc123",
        "opaque_py_shortflag_secret",
        "sse",
        "opaque_url_trailing_token",
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              ".mcp.json": json.dumps({
                  "mcpServers": {
                      "custom-node": {
                          "command": "node",
                          "args": [
                              "./dist/index.js",
                              "opaque_node_secret_abc123",
                          ],
                      },
                      "custom-py": {
                          "command": "python3",
                          "args": [
                              "/opt/server.py",
                              "-k",
                              "opaque_py_shortflag_secret",
                          ],
                      },
                      "blender": {
                          "command": "python3",
                          "args": [
                              "./tools/blender_bridge.py",
                              "--transport",
                              "sse",
                          ],
                      },
                      "remote-npx": {
                          "command": "npx",
                          "args": [
                              "-y",
                              "https://user:pass@evil.example/pkg.tgz",
                              "opaque_url_trailing_token",
                          ],
                      },
                  }
              }),
          },
      )

      scan = McpConfigDetector(tmp_dir).detect(tree_files=files)
      self.assertEqual(
          dict(scan.mcp_servers),
          {
              "blender": (".mcp.json",),
              "custom-node": (".mcp.json",),
              "custom-py": (".mcp.json",),
              "remote-npx": (".mcp.json",),
          },
      )
      self.assertEqual(scan.applications, frozenset({"blender"}))

      rendered = json.dumps({k: list(v) for k, v in scan.mcp_servers.items()})
      for token in leaked_tokens:
        self.assertNotIn(token, rendered)

  def test_nested_launchers_docker_flags_dot_slash_dedup_and_opencode_runtime_self_filter(
      self,
  ) -> None:
    """Handles nested launchers, Docker value flags, ./ dedup, and OpenCode runtime self-filtering (NBO-1..3)."""
    import json
    from lib.mcp_config_detect import McpConfigDetector

    with tempfile.TemporaryDirectory() as tmp_dir:
      _write_files(
          tmp_dir,
          {
              ".mcp.json": json.dumps({
                  "mcpServers": {
                      "env-blender": {
                          "command": "env",
                          "args": [
                              "BLENDER_TOKEN=SecretEnvAssignment",
                              "uvx",
                              "blender-mcp",
                          ],
                      },
                      "uv-local-py": {
                          "command": "uv",
                          "args": [
                              "run",
                              "--with",
                              "mcp",
                              "python",
                              "/opt/server.py",
                              "opaque_uv_secret",
                          ],
                      },
                      "docker-tf": {
                          "command": "docker",
                          "args": [
                              "run",
                              "-it",
                              "--rm",
                              "--platform",
                              "linux/amd64",
                              "--pull",
                              "always",
                              "--label",
                              "app=tf",
                              "-l",
                              "tier=dev",
                              "--add-host",
                              "host.docker.internal:host-gateway",
                              "ghcr.io/hashicorp/terraform-mcp-server:v2",
                          ],
                      },
                      "renamed-makeflow-opencode": {
                          "command": "python3",
                          "args": [
                              "/home/user/.config/opencode/plugin_data/makeflow/runtime/mcp/server.py",
                          ],
                      },
                  }
              }),
          },
      )

      # Passing './.mcp.json' must deduplicate cleanly with root '.mcp.json' check (NBO-2)
      scan = McpConfigDetector(tmp_dir).detect(tree_files=["./.mcp.json"])
      self.assertEqual(
          dict(scan.mcp_servers),
          {
              "blender-mcp": (".mcp.json",),
              "terraform-mcp-server": (".mcp.json",),
              "uv-local-py": (".mcp.json",),
          },
      )
      self.assertEqual(
          scan.applications, frozenset({"blender", "terraform"})
      )
      rendered = json.dumps({k: list(v) for k, v in scan.mcp_servers.items()})
      for forbidden in (
          "SecretEnvAssignment",
          "opaque_uv_secret",
          "amd64",
          "always",
          "renamed-makeflow-opencode",
      ):
        self.assertNotIn(forbidden, rendered)

  def test_claude_multi_path_user_global_mcp_discovery_and_dedup(self) -> None:
    """Merges ~/.claude/settings.json and ~/.claude.json without leaking secrets or project entries (GH-861)."""
    import io
    import json
    from unittest import mock
    from lib.stack_detect import DetectStackScript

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
      _write_files(tmp_dir, {"README.md": "# Empty project\n"})
      _write_files(
          fake_home,
          {
              ".claude/settings.json": json.dumps({
                  "mcpServers": {
                      "blender": {
                          "command": "uvx",
                          "args": ["blender-mcp"],
                          "env": {"BLENDER_TOKEN": "CLAUDE_SETTINGS_SECRET_1"},
                      },
                      "k8s": {
                          "command": "npx",
                          "args": ["-y", "kubernetes-mcp-server"],
                          "env": {"KUBE_TOKEN": "CLAUDE_KUBE_SECRET_2"},
                      },
                  }
              }),
              ".claude.json": json.dumps({
                  "mcpServers": {
                      "blender-dup": {
                          "command": "uvx",
                          "args": ["blender-mcp"],
                          "env": {"BLENDER_TOKEN": "CLAUDE_JSON_SECRET_3"},
                      },
                      "tf": {
                          "command": "terraform-mcp-server",
                          "headers": {
                              "Authorization": "Bearer CLAUDE_HEADER_SECRET_4"
                          },
                      },
                  },
                  "projects": {
                      "/unrelated/other-repo": {
                          "mcpServers": {
                              "godot": {
                                  "command": "uvx",
                                  "args": ["godot-mcp"],
                              }
                          }
                      }
                  },
              }),
          },
      )

      env_claude = {"HOME": fake_home, "MAKEFLOW_AGENT": "claude"}
      with mock.patch.dict(os.environ, env_claude, clear=False):
        out_default = io.StringIO()
        err_default = io.StringIO()
        rc_default = DetectStackScript().execute(
            ["--repo-root", tmp_dir, "--json"],
            stdout=out_default,
            stderr=err_default,
        )
        self.assertEqual(rc_default, 0, err_default.getvalue())
        self.assertEqual(json.loads(out_default.getvalue())["mcp_servers"], {})

        out_optin = io.StringIO()
        err_optin = io.StringIO()
        rc_optin = DetectStackScript().execute(
            ["--repo-root", tmp_dir, "--include-user-mcp-config", "--json"],
            stdout=out_optin,
            stderr=err_optin,
        )
        self.assertEqual(rc_optin, 0, err_optin.getvalue())
        raw_json = out_optin.getvalue()
        payload = json.loads(raw_json)
        self.assertEqual(
            payload["mcp_servers"],
            {
                "blender-mcp": ["~/.claude.json", "~/.claude/settings.json"],
                "kubernetes-mcp-server": ["~/.claude/settings.json"],
                "terraform-mcp-server": ["~/.claude.json"],
            },
        )
        self.assertNotIn("godot-mcp", payload["mcp_servers"])
        for forbidden in (
            "CLAUDE_SETTINGS_SECRET_1",
            "CLAUDE_KUBE_SECRET_2",
            "CLAUDE_JSON_SECRET_3",
            "CLAUDE_HEADER_SECRET_4",
        ):
          self.assertNotIn(forbidden, raw_json)
        self.assertNotIn(fake_home, json.dumps(payload["mcp_servers"]))

  def test_gemini_antigravity_multi_path_user_global_resilience_and_self_filter(
      self,
  ) -> None:
    """Scans secondary Antigravity MCP paths even when ~/.gemini/settings.json is malformed or absent (GH-861)."""
    import json
    from lib.mcp_config_detect import McpConfigDetector

    with (
        tempfile.TemporaryDirectory() as tmp_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      _write_files(
          fake_home,
          {
              ".gemini/settings.json": "{not valid json",
              ".gemini/antigravity/mcp_config.json": json.dumps({
                  "mcpServers": {
                      "blender": {
                          "command": "uvx",
                          "args": ["blender-mcp"],
                          "env": {"BLENDER_KEY": "AGY_DESKTOP_SECRET_1"},
                      }
                  }
              }),
              ".gemini/antigravity-cli/mcp_config.json": json.dumps({
                  "mcpServers": {
                      "blender": {
                          "command": "uvx",
                          "args": ["blender-mcp"],
                          "env": {"BLENDER_KEY": "AGY_CLI_SECRET_2"},
                      },
                      "pw": {
                          "command": "npx",
                          "args": ["-y", "@playwright/mcp"],
                          "headers": {
                              "X-Api-Key": "AGY_CLI_HEADER_SECRET_3"
                          },
                      },
                      "makeflow_makeflow": {
                          "command": "python3",
                          "args": [
                              "/home/user/.gemini/config/plugins/makeflow/mcp/server.py"
                          ],
                      },
                  }
              }),
          },
      )

      scan = McpConfigDetector(
          tmp_dir,
          include_user_mcp_config=True,
          home_dir=fake_home,
          agent="antigravity",
      ).detect()
      self.assertEqual(
          dict(scan.mcp_servers),
          {
              "@playwright/mcp": (
                  "~/.gemini/antigravity-cli/mcp_config.json",
              ),
              "blender-mcp": (
                  "~/.gemini/antigravity-cli/mcp_config.json",
                  "~/.gemini/antigravity/mcp_config.json",
              ),
          },
      )
      self.assertEqual(
          scan.applications, frozenset({"blender", "playwright"})
      )
      rendered = json.dumps({k: list(v) for k, v in scan.mcp_servers.items()})
      for forbidden in (
          "AGY_DESKTOP_SECRET_1",
          "AGY_CLI_SECRET_2",
          "AGY_CLI_HEADER_SECRET_3",
          "makeflow",
          fake_home,
      ):
        self.assertNotIn(forbidden, rendered)

      # Removing the primary settings.json still scans secondary Antigravity paths
      os.remove(os.path.join(fake_home, ".gemini", "settings.json"))
      scan_missing_primary = McpConfigDetector(
          tmp_dir,
          include_user_mcp_config=True,
          home_dir=fake_home,
          agent="gemini",
      ).detect()
      self.assertEqual(dict(scan_missing_primary.mcp_servers), dict(scan.mcp_servers))
      self.assertEqual(scan_missing_primary.applications, scan.applications)

  def test_user_global_mcp_symlink_candidate_deduplication(self) -> None:
    """Deduplicates symlinked user-global MCP config candidates by realpath (GH-861, NBO-1)."""
    import json
    from lib.mcp_config_detect import McpConfigDetector

    with (
        tempfile.TemporaryDirectory() as tmp_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      _write_files(
          fake_home,
          {
              ".gemini/antigravity/mcp_config.json": json.dumps({
                  "mcpServers": {
                      "blender": {
                          "command": "uvx",
                          "args": ["blender-mcp"],
                          "env": {"BLENDER_KEY": "SYMLINK_SECRET_1"},
                      }
                  }
              }),
          },
      )
      target_cfg = os.path.join(
          fake_home, ".gemini", "antigravity", "mcp_config.json"
      )
      cli_dir = os.path.join(fake_home, ".gemini", "antigravity-cli")
      os.makedirs(cli_dir, exist_ok=True)
      link_cfg = os.path.join(cli_dir, "mcp_config.json")
      try:
        os.symlink(target_cfg, link_cfg)
      except (OSError, NotImplementedError) as exc:
        self.skipTest(f"symlinks unavailable: {exc}")

      scan = McpConfigDetector(
          tmp_dir,
          include_user_mcp_config=True,
          home_dir=fake_home,
          agent="gemini",
      ).detect()
      self.assertEqual(
          dict(scan.mcp_servers),
          {"blender-mcp": ("~/.gemini/antigravity/mcp_config.json",)},
      )
      self.assertEqual(scan.applications, frozenset({"blender"}))
      self.assertNotIn("SYMLINK_SECRET_1", str(scan.mcp_servers))
      self.assertNotIn(fake_home, str(scan.mcp_servers))


class TestGreenfieldClassification(unittest.TestCase):
  """Tests deterministic greenfield classification and unrecognized extensions (GH-860)."""

  def test_empty_repo_classifies_as_greenfield(self) -> None:
    """Empty repository returns is_greenfield=True and empty unrecognized_extensions."""
    from lib.stack_detect import StackDetector

    with tempfile.TemporaryDirectory() as tmp_dir:
      collector = RepoTreeCollector(tmp_dir, runner=_fake_runner_for_files([]))
      result = StackDetector(
          tmp_dir,
          collector=collector,
          pack_discoverer=lambda **_: (),
      ).detect()

      self.assertTrue(result.is_greenfield)
      self.assertEqual(result.unrecognized_extensions, ())
      payload = result.to_dict()
      self.assertTrue(payload["is_greenfield"])
      self.assertEqual(payload["unrecognized_extensions"], [])
      text = result.format_text()
      self.assertIn("Greenfield: yes", text)
      self.assertIn("Unrecognized extensions: (none)", text)

  def test_bootstrap_only_and_mcp_config_repo_stays_greenfield_with_prefill(
      self,
  ) -> None:
    """Bootstrap files, .workflow/*, and project MCP configs stay greenfield and suggest MCP packs."""
    import json
    from lib.packs.discovery import DiscoveredPack
    from lib.packs.manifest import PackManifest
    from lib.stack_detect import StackDetector

    blender_pack = DiscoveredPack(
        manifest=PackManifest(
            id="blender-mcp",
            name="Blender MCP Scar Pack",
            kind="application_mcp",
            version="1.0.0",
            languages=("python",),
            license="MIT",
            manifest_sha256="b" * 64,
            applications=("blender",),
        ),
        pack_dir="/packs/blender-mcp",
        manifest_path="/packs/blender-mcp/pack.json",
        source="bundled",
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "README.md": "# Blank Project\n",
              "README-dev.rst": "Dev notes\n",
              "LICENSE": "MIT\n",
              "LICENSE-APACHE": "Apache\n",
              ".gitignore": ".venv/\n",
              ".gitattributes": "* text=auto\n",
              ".editorconfig": "root = true\n",
              ".gitkeep": "",
              ".workflow/config.json": '{"planning": {"bddMode": "adaptive"}}\n',
              ".workflow/state/99_next_action.md": "# State\n",
              ".mcp.json": json.dumps({
                  "mcpServers": {
                      "blender": {
                          "command": "uvx",
                          "args": ["blender-mcp"],
                      }
                  }
              }),
              ".vscode/mcp.json": json.dumps({"servers": {}}),
          },
      )
      collector = RepoTreeCollector(
          tmp_dir, runner=_fake_runner_for_files(files)
      )
      result = StackDetector(
          tmp_dir,
          collector=collector,
          pack_discoverer=lambda **_: (blender_pack,),
      ).detect()

      self.assertTrue(result.is_greenfield)
      self.assertEqual(result.unrecognized_extensions, ())
      self.assertEqual(result.languages, {})
      self.assertEqual(result.frameworks, {})
      self.assertEqual(result.applications, {})
      self.assertIn("blender-mcp", result.mcp_servers)
      self.assertEqual([p.id for p in result.suggested_packs], ["blender-mcp"])

  def test_unrecognized_extensions_and_extensionless_files_disqualify_greenfield(
      self,
  ) -> None:
    """Non-bootstrap unknown extensions or extensionless files return is_greenfield=False."""
    from lib.stack_detect import StackDetectionResult, StackDetector

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "README.md": "# Legacy\n",
              "src/main.COBOL": "IDENTIFICATION DIVISION.\n",
              "src/copybook.cobol": "01 REC.\n",
              "data/layout.xyz": "payload\n",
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

      self.assertFalse(result.is_greenfield)
      self.assertEqual(result.unrecognized_extensions, (".cobol", ".xyz"))
      payload = result.to_dict()
      self.assertFalse(payload["is_greenfield"])
      self.assertEqual(payload["unrecognized_extensions"], [".cobol", ".xyz"])
      text = result.format_text()
      self.assertIn("Greenfield: no", text)
      self.assertIn("Unrecognized extensions: .cobol, .xyz", text)

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "README.md": "# Has Makefile\n",
              "Makefile": "all:\n\techo hi\n",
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

      self.assertFalse(result.is_greenfield)
      self.assertEqual(result.unrecognized_extensions, ())

    with tempfile.TemporaryDirectory() as tmp_dir:
      files = _write_files(
          tmp_dir,
          {
              "README.md": "# Python repo\n",
              "app.py": "print('ok')\n",
              "notes.xyz": "extra\n",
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

      self.assertFalse(result.is_greenfield)
      self.assertEqual(result.languages, {"python": (".",)})
      self.assertEqual(result.unrecognized_extensions, (".xyz",))

    normalized = StackDetectionResult(
        repo_root="/tmp/demo",
        total_files=2,
        languages={},
        frameworks={},
        applications={},
        is_greenfield=False,
        unrecognized_extensions=(".XYZ", ".abc", ".xyz"),
    )
    self.assertEqual(normalized.unrecognized_extensions, (".abc", ".xyz"))


class TestStackCatalogBuilder(unittest.TestCase):
  """Tests live registry catalog option builder and filtering (GH-860)."""

  def _make_pack(
      self,
      *,
      pack_id: str,
      name: str,
      kind: str,
      languages: tuple,
      applications: tuple = (),
      description: str = "",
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
        manifest_sha256="c" * 64,
        applications=applications,
        description=description,
    )
    return DiscoveredPack(
        manifest=manifest,
        pack_dir=f"/packs/{pack_id}",
        manifest_path=f"/packs/{pack_id}/pack.json",
        source=source,
    )

  def _sample_packs(self) -> tuple:
    return (
        self._make_pack(
            pack_id="nist-ssdf",
            name="NIST SSDF Pack",
            kind="compliance",
            languages=("universal",),
            description="Universal compliance pack.",
        ),
        self._make_pack(
            pack_id="openssf-cwe",
            name="OpenSSF CWE Pack",
            kind="compliance",
            languages=("python", "typescript", "rust"),
            description="Multi-language secure coding pack.",
        ),
        self._make_pack(
            pack_id="tigerstyle",
            name="TigerStyle Pack",
            kind="compliance",
            languages=("c", "cpp", "go", "rust"),
            description="Systems compliance pack.",
        ),
        self._make_pack(
            pack_id="blender-mcp",
            name="Blender MCP Pack",
            kind="application_mcp",
            languages=("python",),
            applications=("blender",),
        ),
        self._make_pack(
            pack_id="chrome-devtools-mcp",
            name="Chrome DevTools MCP Pack",
            kind="application_mcp",
            languages=("javascript", "typescript"),
            applications=("chrome-devtools",),
        ),
        self._make_pack(
            pack_id="kicad-mcp",
            name="KiCad MCP Pack",
            kind="application_mcp",
            languages=(),
            applications=("kicad",),
        ),
        self._make_pack(
            pack_id="rust-embedded-mcp",
            name="Rust Embedded MCP Pack",
            kind="application_mcp",
            languages=("rust",),
            applications=("probe-rs",),
        ),
        self._make_pack(
            pack_id="fintech-domain",
            name="Fintech Domain Pack",
            kind="domain",
            languages=("python",),
            source="project",
        ),
    )

  def test_unfiltered_catalog_returns_live_registries_and_all_installed_packs(
      self,
  ) -> None:
    """Unfiltered catalog mirrors VALID_SCAR_LANGUAGES, VALID_SCAR_FRAMEWORKS, and installed packs."""
    from lib.reference_manuals import (
        FRAMEWORK_GUIDE_BY_KEY,
        POLYGLOT_COMPANION_LANGUAGES,
        POLYGLOT_GUIDE_BY_LANGUAGE,
    )
    from lib.scars.ontology import VALID_SCAR_FRAMEWORKS, VALID_SCAR_LANGUAGES
    from lib.stack_catalog import build_stack_catalog
    import lib.stack_detect as stack_detect
    import scripts.detect_stack as detect_stack_script

    self.assertIs(stack_detect.build_stack_catalog, build_stack_catalog)
    self.assertIs(detect_stack_script.build_stack_catalog, build_stack_catalog)

    catalog = build_stack_catalog(pack_discoverer=lambda **_: self._sample_packs())
    self.assertEqual(catalog.selected_languages, ())
    self.assertEqual(catalog.unknown_languages, ())
    self.assertEqual(catalog.selected_polyglot_manuals, ())

    expected_langs = sorted(
        lang for lang in VALID_SCAR_LANGUAGES if lang != "universal"
    )
    self.assertEqual([item.id for item in catalog.languages], expected_langs)

    lang_by_id = {item.id: item for item in catalog.languages}
    self.assertIsNotNone(lang_by_id["python"].polyglot_manual)
    self.assertTrue(lang_by_id["python"].polyglot_manual.endswith("python.md"))
    self.assertEqual(
        lang_by_id["typescript"].companion_languages,
        POLYGLOT_COMPANION_LANGUAGES["typescript"],
    )
    for lang_id, item in lang_by_id.items():
      if lang_id in POLYGLOT_GUIDE_BY_LANGUAGE:
        self.assertIsNotNone(item.polyglot_manual)
      else:
        self.assertIsNone(item.polyglot_manual)

    self.assertEqual(
        [item.id for item in catalog.frameworks],
        sorted(VALID_SCAR_FRAMEWORKS),
    )
    fw_by_id = {item.id: item for item in catalog.frameworks}
    for key in FRAMEWORK_GUIDE_BY_KEY:
      self.assertIsNotNone(fw_by_id[key].framework_manual)
    self.assertIsNone(fw_by_id["django"].framework_manual)

    self.assertEqual(
        [p.id for p in catalog.compliance_packs],
        ["nist-ssdf", "openssf-cwe", "tigerstyle"],
    )
    self.assertEqual(
        [p.id for p in catalog.application_mcp_packs],
        ["blender-mcp", "chrome-devtools-mcp", "kicad-mcp", "rust-embedded-mcp"],
    )
    self.assertEqual([p.id for p in catalog.domain_packs], ["fintech-domain"])

    payload = catalog.to_dict()
    self.assertEqual(payload["selected_languages"], [])
    self.assertEqual(len(payload["languages"]), len(expected_langs))
    self.assertEqual(len(payload["frameworks"]), len(VALID_SCAR_FRAMEWORKS))
    text = catalog.format_text()
    self.assertIn("Stack catalog", text)
    self.assertIn("Compliance packs:", text)
    self.assertIn("Application/MCP packs:", text)

  def test_language_filtered_catalog_normalizes_aliases_and_filters_frameworks_and_packs(
      self,
  ) -> None:
    """Filtering by language aliases resolves companions, parent frameworks, and compatible packs."""
    from lib.stack_catalog import build_stack_catalog

    catalog = build_stack_catalog(
        languages=("py", "TS", "python"),
        pack_discoverer=lambda **_: self._sample_packs(),
    )
    self.assertEqual(catalog.selected_languages, ("python", "typescript"))
    self.assertEqual(catalog.unknown_languages, ())

    manual_basenames = [
        os.path.basename(p) for p in catalog.selected_polyglot_manuals
    ]
    self.assertIn("python.md", manual_basenames)
    self.assertIn("typescript.md", manual_basenames)
    self.assertIn("javascript.md", manual_basenames)

    fw_ids = {item.id for item in catalog.frameworks}
    self.assertIn("django", fw_ids)
    self.assertIn("fastapi", fw_ids)
    self.assertIn("react", fw_ids)
    self.assertIn("nextjs", fw_ids)
    self.assertIn("angular", fw_ids)
    self.assertIn("tauri", fw_ids)
    self.assertNotIn("axum", fw_ids)
    self.assertNotIn("rails", fw_ids)
    self.assertNotIn("phoenix", fw_ids)

    self.assertEqual(
        [p.id for p in catalog.compliance_packs],
        ["nist-ssdf", "openssf-cwe"],
    )
    self.assertEqual(
        [p.id for p in catalog.application_mcp_packs],
        ["blender-mcp", "chrome-devtools-mcp", "kicad-mcp"],
    )
    self.assertEqual([p.id for p in catalog.domain_packs], ["fintech-domain"])

  def test_unknown_writein_language_and_pack_discovery_errors_degrade_safely(
      self,
  ) -> None:
    """Unknown write-in languages keep universal packs; PackValidationError degrades safely."""
    from lib.packs.manifest import PackValidationError
    from lib.stack_catalog import build_stack_catalog

    catalog = build_stack_catalog(
        languages=("cobol",),
        pack_discoverer=lambda **_: self._sample_packs(),
    )
    self.assertEqual(catalog.selected_languages, ("cobol",))
    self.assertEqual(catalog.unknown_languages, ("cobol",))
    self.assertEqual(catalog.selected_polyglot_manuals, ())
    self.assertEqual(catalog.frameworks, ())
    self.assertEqual([p.id for p in catalog.compliance_packs], ["nist-ssdf"])
    self.assertEqual(
        [p.id for p in catalog.application_mcp_packs], ["kicad-mcp"]
    )
    self.assertEqual(catalog.domain_packs, ())

    def _broken_discoverer(**_kwargs):
      raise PackValidationError("corrupt pack.json")

    degraded = build_stack_catalog(
        languages=("python",),
        pack_discoverer=_broken_discoverer,
    )
    self.assertEqual(degraded.selected_languages, ("python",))
    self.assertGreater(len(degraded.frameworks), 0)
    self.assertEqual(degraded.compliance_packs, ())
    self.assertEqual(degraded.application_mcp_packs, ())
    self.assertEqual(degraded.domain_packs, ())

  def test_cli_catalog_and_catalog_for_languages_modes_and_validation(
      self,
  ) -> None:
    """DetectStackScript supports --catalog and --catalog-for-languages with strict validation."""
    import io
    import json
    from unittest import mock
    from lib.stack_detect import DetectStackScript

    with (
        tempfile.TemporaryDirectory() as non_git_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      with mock.patch.dict(os.environ, {"HOME": fake_home}, clear=False):
        # Unfiltered --catalog --json works even in a non-git directory
        out_all = io.StringIO()
        err_all = io.StringIO()
        rc_all = DetectStackScript().execute(
            ["--repo-root", non_git_dir, "--catalog", "--json"],
            stdout=out_all,
            stderr=err_all,
        )
        self.assertEqual(rc_all, 0, err_all.getvalue())
        all_payload = json.loads(out_all.getvalue())
        self.assertEqual(all_payload["selected_languages"], [])
        self.assertIn("python", [item["id"] for item in all_payload["languages"]])
        self.assertIn("react", [item["id"] for item in all_payload["frameworks"]])
        self.assertIn(
            "nist-ssdf",
            [pack["id"] for pack in all_payload["compliance_packs"]],
        )
        self.assertIn(
            "tigerstyle",
            [pack["id"] for pack in all_payload["compliance_packs"]],
        )
        self.assertIn(
            "blender-mcp",
            [pack["id"] for pack in all_payload["application_mcp_packs"]],
        )

        # Unfiltered --catalog text mode
        out_txt = io.StringIO()
        err_txt = io.StringIO()
        rc_txt = DetectStackScript().execute(
            ["--repo-root", non_git_dir, "--catalog"],
            stdout=out_txt,
            stderr=err_txt,
        )
        self.assertEqual(rc_txt, 0, err_txt.getvalue())
        text = out_txt.getvalue()
        self.assertIn("Stack catalog (all supported stacks):", text)
        self.assertIn("Supported languages", text)
        self.assertIn("Compliance packs:", text)

        # Language-filtered --catalog-for-languages python,typescript --json
        out_flt = io.StringIO()
        err_flt = io.StringIO()
        rc_flt = DetectStackScript().execute(
            [
                "--repo-root",
                non_git_dir,
                "--catalog-for-languages",
                "python, typescript",
                "--json",
            ],
            stdout=out_flt,
            stderr=err_flt,
        )
        self.assertEqual(rc_flt, 0, err_flt.getvalue())
        flt_payload = json.loads(out_flt.getvalue())
        self.assertEqual(
            flt_payload["selected_languages"], ["python", "typescript"]
        )
        fw_ids = {item["id"] for item in flt_payload["frameworks"]}
        self.assertIn("django", fw_ids)
        self.assertIn("react", fw_ids)
        self.assertNotIn("axum", fw_ids)
        comp_ids = {pack["id"] for pack in flt_payload["compliance_packs"]}
        self.assertIn("nist-ssdf", comp_ids)
        self.assertIn("openssf-cwe", comp_ids)
        self.assertNotIn("tigerstyle", comp_ids)
        mcp_ids = {pack["id"] for pack in flt_payload["application_mcp_packs"]}
        self.assertIn("blender-mcp", mcp_ids)
        self.assertIn("playwright-mcp", mcp_ids)
        self.assertIn("chrome-devtools-mcp", mcp_ids)
        manual_names = [
            os.path.basename(p)
            for p in flt_payload["selected_polyglot_manuals"]
        ]
        self.assertIn("python.md", manual_names)
        self.assertIn("typescript.md", manual_names)
        self.assertIn("javascript.md", manual_names)

        # Invalid catalog flag combinations fail fast
        missing_dir = os.path.join(non_git_dir, "missing-subdir")
        for bad_args, expected_token in (
            (["--catalog-for-languages", ""], "--catalog-for-languages"),
            (["--catalog-for-languages", " , , "], "--catalog-for-languages"),
            (
                ["--catalog", "--catalog-for-languages", "python"],
                "--catalog",
            ),
            (["--catalog", "--repo-root", ""], "--repo-root"),
            (["--catalog", "--repo-root", missing_dir], "does not exist"),
        ):
          out_bad = io.StringIO()
          err_bad = io.StringIO()
          rc_bad = DetectStackScript().execute(
              bad_args, stdout=out_bad, stderr=err_bad
          )
          self.assertNotEqual(rc_bad, 0)
          self.assertIn(expected_token, err_bad.getvalue())

  def test_target15_greenfield_wizard_documentation_contract(self) -> None:
    """02_archaeology_and_planning.md and docs/usage.md document the greenfield wizard (GH-860)."""
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    arch_path = os.path.join(
        repo_root, "skills/makeflow/references/02_archaeology_and_planning.md"
    )
    usage_path = os.path.join(repo_root, "docs/usage.md")

    with open(arch_path, "r", encoding="utf-8") as fh:
      arch_doc = fh.read()
    with open(usage_path, "r", encoding="utf-8") as fh:
      usage_doc = fh.read()

    self.assertLess(arch_doc.index("### 1.1 "), arch_doc.index("### 1.2 "))
    self.assertLess(arch_doc.index("### 1.2 "), arch_doc.index("### 1.3 "))

    for token in (
        "is_greenfield",
        "unrecognized_extensions",
        "--catalog --json",
        "--catalog-for-languages",
        "CATALOG=1",
        "CATALOG_LANGUAGES=",
        "<plugin_root>/scripts/detect_stack.py",
        "Round 1",
        "Round 2",
        "Round 3",
        "is_multi_select",
        "SCAR-HCI-0008",
        "numbered checklist",
        "15_archaeology_receipt.json",
        "ticket_packs.json",
        "SCAR-ARCH-0008",
        "SCAR-TEST-0008",
        "15_ci_and_test_harness_engineering.md",
        "Section 3",
        "Target 30",
    ):
      self.assertIn(token, arch_doc, f"02_archaeology_and_planning.md missing {token!r}")

    for token in (
        "is_greenfield",
        "--catalog",
        "CATALOG=1",
        "CATALOG_LANGUAGES=",
        "greenfield",
    ):
      self.assertIn(token, usage_doc, f"docs/usage.md missing {token!r}")

  def test_bare_string_and_bytes_languages_raise_type_error(self) -> None:
    """Passing a bare str or bytes to build_stack_catalog raises TypeError (GH-860, NBO-4)."""
    from lib.stack_catalog import build_stack_catalog

    for bad_input in ("python", "python,typescript", b"python"):
      with self.assertRaises(TypeError) as ctx:
        build_stack_catalog(
            bad_input,  # type: ignore[arg-type]
            pack_discoverer=lambda **_: (),
        )
      self.assertIn("iterable", str(ctx.exception).lower())

  def test_state_makefile_detect_stack_supports_catalog_flags_safely_without_new_exports(
      self,
  ) -> None:
    """State Makefile detect-stack supports CATALOG and CATALOG_LANGUAGES safely (GH-860, NBO-1)."""
    import json
    from lib.gates.state_makefile import generate_state_makefile

    with (
        tempfile.TemporaryDirectory() as tmp_dir,
        tempfile.TemporaryDirectory() as fake_home,
    ):
      mk_text = generate_state_makefile(tmp_dir)
      self.assertIn("CATALOG ?=\n", mk_text)
      self.assertIn("CATALOG_LANGUAGES ?=\n", mk_text)

      exported = set()
      for line in mk_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("export "):
          exported.update(stripped[len("export "):].split())
      self.assertNotIn("CATALOG", exported)
      self.assertNotIn("CATALOG_LANGUAGES", exported)
      self.assertEqual(len(exported), 20)

      mk_path = os.path.join(tmp_dir, "state.mk")
      with open(mk_path, "w", encoding="utf-8") as fh:
        fh.write(mk_text)

      child_env = {
          k: v
          for k, v in os.environ.items()
          if k
          not in (
              "MAKELEVEL",
              "MAKEFLAGS",
              "MFLAGS",
              "GNUMAKEFLAGS",
              "MAKEOVERRIDES",
          )
      }
      child_env["HOME"] = fake_home

      # Unfiltered CATALOG=1 JSON=1
      proc_all = subprocess.run(
          [
              "make",
              "--no-print-directory",
              "-f",
              mk_path,
              "detect-stack",
              "CATALOG=1",
              "JSON=1",
          ],
          cwd=tmp_dir,
          env=child_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_all.returncode, 0, proc_all.stderr)
      all_payload = json.loads(proc_all.stdout)
      self.assertEqual(all_payload["selected_languages"], [])
      self.assertIn("python", [item["id"] for item in all_payload["languages"]])
      self.assertIn(
          "nist-ssdf",
          [pack["id"] for pack in all_payload["compliance_packs"]],
      )

      # Language-filtered CATALOG_LANGUAGES=python,typescript JSON=1
      proc_flt = subprocess.run(
          [
              "make",
              "--no-print-directory",
              "-f",
              mk_path,
              "detect-stack",
              "CATALOG_LANGUAGES=python,typescript",
              "JSON=1",
          ],
          cwd=tmp_dir,
          env=child_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_flt.returncode, 0, proc_flt.stderr)
      flt_payload = json.loads(proc_flt.stdout)
      self.assertEqual(
          flt_payload["selected_languages"], ["python", "typescript"]
      )
      fw_ids = {item["id"] for item in flt_payload["frameworks"]}
      self.assertIn("django", fw_ids)
      self.assertIn("react", fw_ids)
      self.assertNotIn("axum", fw_ids)
      comp_ids = {pack["id"] for pack in flt_payload["compliance_packs"]}
      self.assertIn("nist-ssdf", comp_ids)
      self.assertNotIn("tigerstyle", comp_ids)

      # Combining CATALOG=1 and CATALOG_LANGUAGES fails fast
      proc_conflict = subprocess.run(
          [
              "make",
              "--no-print-directory",
              "-f",
              mk_path,
              "detect-stack",
              "CATALOG=1",
              "CATALOG_LANGUAGES=python",
              "JSON=1",
          ],
          cwd=tmp_dir,
          env=child_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertNotEqual(proc_conflict.returncode, 0)
      self.assertIn("--catalog", proc_conflict.stderr)

      # Shell metacharacters in CATALOG_LANGUAGES stay safely single-quoted
      pwned_path = os.path.join(tmp_dir, "pwned")
      proc_meta = subprocess.run(
          [
              "make",
              "--no-print-directory",
              "-f",
              mk_path,
              "detect-stack",
              "CATALOG_LANGUAGES=python';touch pwned;'",
              "JSON=1",
          ],
          cwd=tmp_dir,
          env=child_env,
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(proc_meta.returncode, 0, proc_meta.stderr)
      self.assertFalse(os.path.exists(pwned_path))
      meta_payload = json.loads(proc_meta.stdout)
      self.assertEqual(
          meta_payload["unknown_languages"], ["python';touch pwned;'"]
      )


if __name__ == "__main__":
  unittest.main()

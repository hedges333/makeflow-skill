"""Deterministic Target 15 project stack detector (GH-785).

Inspects a Git repository using ``RepoTreeCollector`` and Python standard
library parsers to detect languages, frameworks, and applications along with
the highest-level subdirectories where each stack lives, resolved polyglot
manuals, and advisory opt-in Scar Pack suggestions.
"""

from collections import defaultdict
from dataclasses import dataclass, field
import json
import os
import re
from types import MappingProxyType
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple
import xml.etree.ElementTree as ET

try:
  import tomllib as _tomllib  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - Python 3.9/3.10 fallback
  _tomllib = None

from lib.base_script import BaseScript, ScriptArgumentError, ScriptArgumentParser
from lib.mcp_config_detect import (
    McpConfigDetector,
    McpConfigScanResult,
    is_project_mcp_config_path,
)
from lib.packs.discovery import DiscoveredPack, discover_installed_packs
from lib.packs.manifest import PackValidationError
from lib.packs.scoping import PACK_EXTENSION_TO_LANGUAGE
from lib.reference_manuals import (
    _MANIFEST_TO_LANGUAGE,
    resolve_framework_manuals,
    resolve_polyglot_manuals,
)
from lib.repo_tree import RepoTreeCollector
from lib.scars.ontology import VALID_SCAR_LANGUAGES
from lib.stack_catalog import (
    CatalogFramework,
    CatalogLanguage,
    CatalogPack,
    StackCatalogBuilder,
    StackCatalogResult,
    build_stack_catalog,
)

_SHEBANG_READ_BYTES = 128
_MAX_MANIFEST_BYTES = 1024 * 1024

_GREENFIELD_BOOTSTRAP_FILENAMES: FrozenSet[str] = frozenset({
    ".gitignore",
    ".gitattributes",
    ".editorconfig",
    ".gitkeep",
})

LANGUAGE_EXTENSION_MAP: Mapping[str, str] = MappingProxyType({
    ext: lang
    for ext, lang in PACK_EXTENSION_TO_LANGUAGE.items()
    if lang in VALID_SCAR_LANGUAGES and lang != "universal"
})

_EXTRA_MANIFEST_TO_LANGUAGE: Mapping[str, str] = MappingProxyType({
    "project.toml": "julia",
    "manifest.toml": "julia",
    "renv.lock": "r",
})

MANIFEST_LANGUAGE_MAP: Mapping[str, str] = MappingProxyType({
    **_MANIFEST_TO_LANGUAGE,
    **_EXTRA_MANIFEST_TO_LANGUAGE,
})

_SUFFIX_TO_LANGUAGE: Tuple[Tuple[str, str], ...] = (
    (".nimble", "nim"),
    (".hxml", "haxe"),
    (".rockspec", "lua"),
    (".bats", "bash"),
    (".vbproj", "dotnet"),
    (".asmdef", "csharp"),
)

APPLICATION_EXTENSION_MAP: Mapping[str, str] = MappingProxyType({
    ".blend": "blender",
    ".blend1": "blender",
    ".slx": "simulink",
    ".mdl": "simulink",
    ".tscn": "godot",
    ".tres": "godot",
    ".sla": "scribus",
    ".xcf": "gimp",
    ".aup3": "audacity",
    ".kicad_pro": "kicad",
    ".kicad_sch": "kicad",
    ".kicad_pcb": "kicad",
    ".tf": "terraform",
    ".tfvars": "terraform",
    ".dockerfile": "docker",
    ".fcstd": "freecad",
    ".kra": "krita",
})

APPLICATION_FILENAME_MAP: Mapping[str, str] = MappingProxyType({
    "project.godot": "godot",
    "dockerfile": "docker",
    "compose.yaml": "docker",
    "compose.yml": "docker",
    "docker-compose.yaml": "docker",
    "docker-compose.yml": "docker",
    "chart.yaml": "helm",
    "kustomization.yaml": "kustomize",
    "kustomization.yml": "kustomize",
    "vagrantfile": "vagrant",
    "ansible.cfg": "ansible",
    "terragrunt.hcl": "terraform",
})

_FRAMEWORK_MARKER_FILENAMES: Mapping[str, str] = MappingProxyType({
    "manage.py": "django",
    "angular.json": "angular",
    "schema.prisma": "prisma",
    "alembic.ini": "alembic",
    "dbt_project.yml": "dbt",
    ".nvmrc": "node",
})

_FRAMEWORK_MARKER_PREFIXES: Tuple[Tuple[str, str], ...] = (
    ("next.config.", "nextjs"),
    ("nuxt.config.", "nuxt"),
    ("svelte.config.", "svelte"),
    ("astro.config.", "astro"),
    ("vite.config.", "vite"),
    ("tailwind.config.", "tailwindcss"),
    ("drizzle.config.", "drizzle"),
)

_SHEBANG_INTERPRETER_MAP: Mapping[str, str] = MappingProxyType({
    "python": "python",
    "bash": "bash",
    "sh": "bash",
    "zsh": "bash",
    "ksh": "bash",
    "dash": "bash",
    "ash": "bash",
    "node": "javascript",
    "nodejs": "javascript",
    "deno": "javascript",
    "bun": "javascript",
    "ts-node": "typescript",
    "tsx": "typescript",
    "ruby": "ruby",
    "perl": "perl",
    "pwsh": "powershell",
    "powershell": "powershell",
    "rscript": "r",
    "lua": "lua",
    "luajit": "lua",
})

_JS_DEPENDENCY_TO_FRAMEWORKS: Mapping[str, Tuple[str, ...]] = MappingProxyType({
    "react": ("react",),
    "react-dom": ("react",),
    "react-native": ("react-native",),
    "vue": ("vue",),
    "next": ("nextjs",),
    "@angular/core": ("angular",),
    "svelte": ("svelte",),
    "nuxt": ("nuxt",),
    "astro": ("astro",),
    "express": ("express", "node"),
    "fastify": ("fastify", "node"),
    "koa": ("koa", "node"),
    "hono": ("hono", "node"),
    "@nestjs/core": ("nestjs", "node"),
    "@types/node": ("node",),
    "electron": ("electron",),
    "playwright": ("playwright",),
    "@playwright/test": ("playwright",),
    "tailwindcss": ("tailwindcss",),
    "vite": ("vite",),
    "vitest": ("vitest",),
    "jest": ("jest",),
    "prisma": ("prisma",),
    "@prisma/client": ("prisma",),
    "drizzle-orm": ("drizzle",),
})

_PYTHON_DEPENDENCY_TO_FRAMEWORK: Mapping[str, str] = MappingProxyType({
    "django": "django",
    "fastapi": "fastapi",
    "fastapi-slim": "fastapi",
    "flask": "flask",
    "torch": "pytorch",
    "tensorflow": "tensorflow",
    "sqlalchemy": "sqlalchemy",
    "pydantic": "pydantic",
    "celery": "celery",
    "pytest": "pytest",
    "playwright": "playwright",
    "amaranth": "amaranth",
    "scikit-learn": "scikit-learn",
    "pandas": "pandas",
    "numpy": "numpy",
    "streamlit": "streamlit",
    "scrapy": "scrapy",
    "tornado": "tornado",
    "aiohttp": "aiohttp",
    "starlette": "starlette",
    "litestar": "litestar",
    "alembic": "alembic",
})

_RUST_DEPENDENCY_TO_FRAMEWORK: Mapping[str, str] = MappingProxyType({
    "axum": "axum",
    "actix-web": "actix",
    "rocket": "rocket",
    "tokio": "tokio",
    "bevy": "bevy",
    "tauri": "tauri",
    "yew": "yew",
    "leptos": "leptos",
    "diesel": "diesel",
    "sqlx": "sqlx",
})

_GO_MODULE_TO_FRAMEWORK: Tuple[Tuple[str, str], ...] = (
    ("github.com/gin-gonic/gin", "gin"),
    ("github.com/gofiber/fiber", "fiber"),
    ("github.com/labstack/echo", "echo"),
    ("github.com/go-chi/chi", "chi"),
    ("gorm.io/gorm", "gorm"),
    ("github.com/spf13/cobra", "cobra"),
    ("google.golang.org/grpc", "grpc"),
)

_RUBY_GEM_TO_FRAMEWORK: Mapping[str, str] = MappingProxyType({
    "rails": "rails",
    "sinatra": "sinatra",
    "hanami": "hanami",
    "sidekiq": "sidekiq",
    "rspec": "rspec",
    "devise": "devise",
})

_PHP_PACKAGE_TO_FRAMEWORK: Mapping[str, str] = MappingProxyType({
    "laravel/framework": "laravel",
    "symfony/framework-bundle": "symfony",
    "cakephp/cakephp": "cakephp",
    "drupal/core": "drupal",
    "phpunit/phpunit": "phpunit",
})

_JVM_COORDINATE_TO_FRAMEWORK: Tuple[Tuple[str, str], ...] = (
    ("org.springframework", "spring"),
    ("spring-boot", "spring"),
    ("io.quarkus", "quarkus"),
    ("io.micronaut", "micronaut"),
    ("io.ktor", "ktor"),
    ("org.hibernate", "hibernate"),
    ("com.android.application", "android"),
    ("com.android.library", "android"),
)

_SBT_TOKEN_TO_FRAMEWORK: Tuple[Tuple[str, str], ...] = (
    ("chisel3", "chisel"),
    ("chisel", "chisel"),
    ("spinalhdl", "spinalhdl"),
    ("akka", "akka"),
    ("pekko", "pekko"),
    ("com.typesafe.play", "play"),
    ("play-server", "play"),
    ("zio", "zio"),
    ("http4s", "http4s"),
)

_ELIXIR_DEP_TO_FRAMEWORK: Mapping[str, str] = MappingProxyType({
    "phoenix": "phoenix",
    "phoenix_live_view": "phoenix",
    "ecto": "ecto",
    "ecto_sql": "ecto",
    "oban": "oban",
    "ash": "ash",
    "nerves": "nerves",
    "nx": "nx",
})

_DOTNET_PREFIX_TO_FRAMEWORK: Tuple[Tuple[str, str], ...] = (
    ("microsoft.net.sdk.web", "aspnet"),
    ("microsoft.aspnetcore.components", "blazor"),
    ("microsoft.aspnetcore", "aspnet"),
    ("microsoft.entityframeworkcore", "efcore"),
    ("microsoft.maui", "maui"),
    ("xunit", "xunit"),
    ("nunit", "nunit"),
    ("avalonia", "avalonia"),
)

_JULIA_DEP_TO_FRAMEWORK: Mapping[str, str] = MappingProxyType({
    "makie": "makie",
    "glmakie": "makie",
    "cairomakie": "makie",
    "wglmakie": "makie",
    "flux": "flux",
    "lux": "lux",
    "genie": "genie",
    "differentialequations": "diffeq",
    "dataframes": "dataframes",
    "plots": "plots",
    "jump": "jump",
})

_DART_DEP_TO_FRAMEWORK: Mapping[str, str] = MappingProxyType({
    "flutter": "flutter",
    "riverpod": "riverpod",
    "flutter_riverpod": "riverpod",
    "hooks_riverpod": "riverpod",
    "bloc": "bloc",
    "flutter_bloc": "bloc",
    "shelf": "shelf",
    "flame": "flame",
    "genui": "genui",
})

_INTERPRETER_VERSION_RE = re.compile(r"^([a-z][a-z0-9_-]*?)(?:\d+(?:\.\d+)*)?$")
_PEP503_SEP_RE = re.compile(r"[-_.]+")
_PEP508_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_XML_UNSAFE_DTD_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_TOML_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_TOML_KEY_RE = re.compile(r'^\s*([A-Za-z0-9_.-]+|"[^"]+")\s*=')
_QUOTED_STR_RE = re.compile(r"""["']([^"']+)["']""")
_GEMFILE_GEM_RE = re.compile(r"""^\s*gem\s+["']([^"']+)["']""")
_MIX_DEP_RE = re.compile(r"\{\s*:([a-z0-9_]+)\b")
_GO_MOD_PATH_RE = re.compile(r"^\s*(?:require\s+)?([A-Za-z0-9._~/-]+)\s+v\d+")
_PUBSPEC_DEP_KEY_RE = re.compile(r"^  ([a-zA-Z0-9_]+)\s*:")

PackDiscovererFn = Callable[..., Sequence[DiscoveredPack]]


@dataclass(frozen=True)
class SuggestedPack:
  """Immutable advisory recommendation for an installed opt-in Scar Pack.

  Attributes:
    id: Canonical lowercase pack identifier.
    name: Human-readable pack display name.
    kind: Pack category (``"application_mcp"``, ``"domain"``, or ``"compliance"``).
    version: Declared SemVer pack version string.
    source: Discovery tier (``"project"``, ``"user_global"``, or ``"bundled"``).
    matched_applications: Sorted tuple of detected applications matching this pack.
    matched_languages: Sorted tuple of detected languages matching this pack.
  """

  id: str
  name: str
  kind: str
  version: str
  source: str
  matched_applications: Tuple[str, ...] = ()
  matched_languages: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the advisory pack suggestion to a JSON-compatible dictionary.

    Returns:
      Dictionary containing pack identity, discovery source, and matched stacks.
    """
    return {
        "id": self.id,
        "name": self.name,
        "kind": self.kind,
        "version": self.version,
        "source": self.source,
        "matched_applications": list(self.matched_applications),
        "matched_languages": list(self.matched_languages),
    }


@dataclass(frozen=True)
class StackDetectionResult:
  """Immutable structured output of repository stack detection.

  Attributes:
    repo_root: Normalized repository root path.
    total_files: Total non-ignored files scanned from ``RepoTreeCollector``.
    languages: Sorted mapping of canonical language key to highest-level subdirectories.
    frameworks: Sorted mapping of canonical framework key to highest-level subdirectories.
    applications: Sorted mapping of canonical application key to highest-level subdirectories.
    polyglot_manuals: Ordered tuple of resolved ``polyglot/*.md`` manual paths.
    framework_manuals: Ordered tuple of resolved ``frameworks/*.md`` manual paths.
    suggested_packs: Ordered tuple of advisory ``SuggestedPack`` recommendations.
    mcp_servers: Sorted mapping of canonical MCP server identifier to config source paths.
    is_greenfield: True only when no languages, frameworks, applications, or
      non-bootstrap files exist in the repository.
    unrecognized_extensions: Sorted tuple of lowercase non-bootstrap file
      extensions that did not map to any known language, framework, or
      application.
  """

  repo_root: str
  total_files: int
  languages: Mapping[str, Tuple[str, ...]]
  frameworks: Mapping[str, Tuple[str, ...]]
  applications: Mapping[str, Tuple[str, ...]]
  polyglot_manuals: Tuple[str, ...] = ()
  framework_manuals: Tuple[str, ...] = ()
  suggested_packs: Tuple[SuggestedPack, ...] = ()
  mcp_servers: Mapping[str, Tuple[str, ...]] = field(
      default_factory=lambda: MappingProxyType({})
  )
  is_greenfield: bool = False
  unrecognized_extensions: Tuple[str, ...] = ()

  def __post_init__(self) -> None:
    """Enforces immutable MappingProxyType snapshots and normalized greenfield fields."""
    for field_name in ("languages", "frameworks", "applications", "mcp_servers"):
      raw_map = getattr(self, field_name)
      frozen_map = MappingProxyType({
          str(key): tuple(dirs) for key, dirs in sorted(raw_map.items())
      })
      object.__setattr__(self, field_name, frozen_map)
    object.__setattr__(self, "is_greenfield", bool(self.is_greenfield))
    normalized_exts = tuple(
        sorted({
            str(ext).strip().lower()
            for ext in self.unrecognized_extensions
            if str(ext).strip()
        })
    )
    object.__setattr__(self, "unrecognized_extensions", normalized_exts)

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the stack detection result to a JSON-ready dictionary.

    Returns:
      Dictionary containing ``repo_root``, ``total_files``, ``languages``,
      ``frameworks``, ``applications``, ``mcp_servers``, ``polyglot_manuals``,
      ``framework_manuals``, ``suggested_packs``, ``is_greenfield``, and
      ``unrecognized_extensions``.
    """
    return {
        "repo_root": self.repo_root,
        "total_files": self.total_files,
        "languages": {
            key: list(dirs) for key, dirs in sorted(self.languages.items())
        },
        "frameworks": {
            key: list(dirs) for key, dirs in sorted(self.frameworks.items())
        },
        "applications": {
            key: list(dirs) for key, dirs in sorted(self.applications.items())
        },
        "mcp_servers": {
            key: list(sources)
            for key, sources in sorted(self.mcp_servers.items())
        },
        "polyglot_manuals": list(self.polyglot_manuals),
        "framework_manuals": list(self.framework_manuals),
        "suggested_packs": [pack.to_dict() for pack in self.suggested_packs],
        "is_greenfield": self.is_greenfield,
        "unrecognized_extensions": list(self.unrecognized_extensions),
    }

  def format_text(self) -> str:
    """Formats a concise Simple English summary for Target 15 terminal display.

    Returns:
      Multiline string listing greenfield status, unrecognized extensions,
      detected languages, frameworks, applications, MCP servers, polyglot
      manuals, framework manuals, and advisory pack suggestions.
    """
    lines = [
        f"Stack detection ({self.total_files} files in {self.repo_root}):",
        f"Greenfield: {'yes' if self.is_greenfield else 'no'}",
        (
            f"Unrecognized extensions: {', '.join(self.unrecognized_extensions)}"
            if self.unrecognized_extensions
            else "Unrecognized extensions: (none)"
        ),
    ]
    for heading, mapping in (
        ("Languages", self.languages),
        ("Frameworks", self.frameworks),
        ("Applications", self.applications),
        ("MCP servers", self.mcp_servers),
    ):
      if mapping:
        lines.append(f"{heading}:")
        for key, dirs in sorted(mapping.items()):
          lines.append(f"  - {key}: {', '.join(dirs)}")
      else:
        lines.append(f"{heading}: (none)")

    if self.polyglot_manuals:
      lines.append("Polyglot manuals:")
      for manual in self.polyglot_manuals:
        lines.append(f"  - {manual}")
    else:
      lines.append("Polyglot manuals: (none)")

    if self.framework_manuals:
      lines.append("Framework manuals:")
      for manual in self.framework_manuals:
        lines.append(f"  - {manual}")
    else:
      lines.append("Framework manuals: (none)")

    if self.suggested_packs:
      lines.append("Suggested opt-in Scar Packs (advisory, not activated):")
      for pack in self.suggested_packs:
        reasons: List[str] = []
        if pack.matched_applications:
          reasons.append(f"applications={','.join(pack.matched_applications)}")
        if pack.matched_languages:
          reasons.append(f"languages={','.join(pack.matched_languages)}")
        suffix = f" ({'; '.join(reasons)})" if reasons else ""
        lines.append(
            f"  - {pack.id} [{pack.kind}, {pack.source}]: {pack.name} v{pack.version}{suffix}"
        )
    else:
      lines.append("Suggested opt-in Scar Packs: (none)")
    return "\n".join(lines)


def _normalize_directory(raw_dir: str) -> str:
  """Normalizes a relative directory string into POSIX form or ``'.'``."""
  cleaned = str(raw_dir or "").strip().replace("\\", "/")
  while cleaned.startswith("./"):
    cleaned = cleaned[2:]
  cleaned = cleaned.strip("/")
  return "." if cleaned in ("", ".") else cleaned


def _parent_directory(rel_path: str) -> str:
  """Returns the normalized repository-relative parent directory for ``rel_path``."""
  cleaned = str(rel_path or "").strip().replace("\\", "/")
  while cleaned.startswith("./"):
    cleaned = cleaned[2:]
  cleaned = cleaned.lstrip("/")
  if "/" not in cleaned:
    return "."
  return _normalize_directory(cleaned.rsplit("/", 1)[0])


def _is_greenfield_bootstrap_path(rel_path: str) -> bool:
  """Returns True when ``rel_path`` is an ignored greenfield bootstrap or MCP config file."""
  cleaned = str(rel_path or "").strip().replace("\\", "/")
  while cleaned.startswith("./"):
    cleaned = cleaned[2:]
  cleaned = cleaned.lstrip("/")
  if not cleaned:
    return True
  lowered = cleaned.lower()
  if lowered == ".workflow" or lowered.startswith(".workflow/"):
    return True
  base_lower = os.path.basename(lowered)
  if base_lower in _GREENFIELD_BOOTSTRAP_FILENAMES:
    return True
  if is_project_mcp_config_path(cleaned):
    return True
  for prefix in ("readme", "license", "licence"):
    if base_lower == prefix or base_lower.startswith(
        (f"{prefix}.", f"{prefix}-", f"{prefix}_")
    ):
      return True
  return False


def collapse_subdirectories(directories: Iterable[str]) -> Tuple[str, ...]:
  """Collapses nested subdirectories to minimal highest-level ancestors.

  Reports ``('.', )`` when any match occurs at repository root. Otherwise sorts
  unique directories shallowest-first and drops any path whose directory prefix
  matches an already-kept ancestor.

  Args:
    directories: Iterable of repository-relative directory paths.

  Returns:
    Sorted tuple of minimal non-overlapping directory strings.
  """
  unique: Set[str] = {_normalize_directory(item) for item in directories}
  if not unique:
    return ()
  if "." in unique:
    return (".",)

  ordered = sorted(unique, key=lambda d: (d.count("/"), len(d), d))
  kept: List[str] = []
  for candidate in ordered:
    if any(
        candidate == ancestor or candidate.startswith(f"{ancestor}/")
        for ancestor in kept
    ):
      continue
    kept.append(candidate)
  return tuple(sorted(kept))


def _match_language_from_filename(basename_lower: str) -> Optional[str]:
  """Maps a lowercase filename to a canonical language key with zero file I/O."""
  if basename_lower in MANIFEST_LANGUAGE_MAP:
    return MANIFEST_LANGUAGE_MAP[basename_lower]
  if basename_lower.startswith("requirements") and basename_lower.endswith(".txt"):
    return "python"
  if basename_lower.startswith("tsconfig.") and basename_lower.endswith(".json"):
    return "typescript"
  for suffix, lang in _SUFFIX_TO_LANGUAGE:
    if basename_lower.endswith(suffix):
      return lang
  ext = os.path.splitext(basename_lower)[1]
  if ext:
    return LANGUAGE_EXTENSION_MAP.get(ext)
  return None


def _match_application_from_filename(basename_lower: str) -> Optional[str]:
  """Maps a lowercase filename to a canonical application slug with zero file I/O."""
  if basename_lower in APPLICATION_FILENAME_MAP:
    return APPLICATION_FILENAME_MAP[basename_lower]
  if basename_lower.startswith("dockerfile."):
    return "docker"
  if basename_lower.startswith("docker-compose.") and basename_lower.endswith(
      (".yaml", ".yml")
  ):
    return "docker"
  if basename_lower.startswith("playwright.config.") and len(
      basename_lower
  ) > len("playwright.config."):
    return "playwright"
  ext = os.path.splitext(basename_lower)[1]
  if ext:
    return APPLICATION_EXTENSION_MAP.get(ext)
  return None


def _match_framework_marker_filename(basename_lower: str) -> Optional[str]:
  """Maps recognized zero-I/O framework marker filenames to canonical keys."""
  if basename_lower in _FRAMEWORK_MARKER_FILENAMES:
    return _FRAMEWORK_MARKER_FILENAMES[basename_lower]
  for prefix, framework in _FRAMEWORK_MARKER_PREFIXES:
    if basename_lower.startswith(prefix) and len(basename_lower) > len(prefix):
      return framework
  return None


def _detect_shebang_language(full_path: str) -> Optional[str]:
  """Reads up to 128 bytes of an extensionless file to map its shebang interpreter."""
  if not os.path.isfile(full_path):
    return None
  try:
    with open(full_path, "rb") as fh:
      chunk = fh.read(_SHEBANG_READ_BYTES)
  except OSError:
    return None

  if b"\x00" in chunk or not chunk.startswith(b"#!"):
    return None
  first_line = chunk.split(b"\n", 1)[0].decode("utf-8", errors="ignore").strip()
  shebang_body = first_line[2:].strip()
  if not shebang_body:
    return None

  tokens = shebang_body.split()
  if not tokens:
    return None

  cmd_base = os.path.basename(tokens[0]).lower()
  interp = cmd_base
  if cmd_base == "env":
    interp = ""
    for tok in tokens[1:]:
      if tok.startswith("-") or "=" in tok:
        continue
      interp = os.path.basename(tok).lower()
      break
  if not interp:
    return None

  if interp in _SHEBANG_INTERPRETER_MAP:
    return _SHEBANG_INTERPRETER_MAP[interp]
  match = _INTERPRETER_VERSION_RE.match(interp)
  if match:
    return _SHEBANG_INTERPRETER_MAP.get(match.group(1))
  return None


def _read_bounded_utf8(full_path: str) -> Optional[str]:
  """Reads a bounded UTF-8 text manifest safely, returning ``None`` on error."""
  if not os.path.isfile(full_path):
    return None
  try:
    with open(full_path, "rb") as fh:
      raw = fh.read(_MAX_MANIFEST_BYTES)
  except OSError:
    return None
  if b"\x00" in raw:
    return None
  try:
    return raw.decode("utf-8")
  except UnicodeDecodeError:
    return None


def _normalize_python_pkg(raw: str) -> Optional[str]:
  """Extracts and PEP 503-normalizes a Python package name from a requirement."""
  match = _PEP508_NAME_RE.match(raw)
  if not match:
    return None
  return _PEP503_SEP_RE.sub("-", match.group(1).lower())


def _parse_package_json_frameworks(text: str) -> Set[str]:
  """Extracts framework keys from ``package.json`` dependency sections."""
  try:
    data = json.loads(text)
  except (json.JSONDecodeError, ValueError):
    return set()
  if not isinstance(data, dict):
    return set()

  found: Set[str] = set()
  for section in (
      "dependencies",
      "devDependencies",
      "peerDependencies",
      "optionalDependencies",
  ):
    deps = data.get(section)
    if not isinstance(deps, dict):
      continue
    for dep_name in deps:
      if not isinstance(dep_name, str):
        continue
      mapped = _JS_DEPENDENCY_TO_FRAMEWORKS.get(dep_name.strip().lower())
      if mapped:
        found.update(mapped)

  engines = data.get("engines")
  if isinstance(engines, dict) and engines.get("node"):
    found.add("node")
  return found


def _strip_toml_comment(raw_line: str) -> str:
  """Strips trailing ``#`` comments outside single or double quoted strings."""
  in_single = False
  in_double = False
  escaped = False
  for idx, ch in enumerate(raw_line):
    if escaped:
      escaped = False
      continue
    if in_double:
      if ch == "\\":
        escaped = True
      elif ch == '"':
        in_double = False
    elif in_single:
      if ch == "'":
        in_single = False
    else:
      if ch == '"':
        in_double = True
      elif ch == "'":
        in_single = True
      elif ch == "#":
        return raw_line[:idx].strip()
  return raw_line.strip()


def _strip_quoted_strings(text: str) -> str:
  """Removes quoted string literals so bracket checks ignore PEP 508 extras."""
  out: List[str] = []
  in_single = False
  in_double = False
  escaped = False
  for ch in text:
    if escaped:
      escaped = False
      continue
    if in_double:
      if ch == "\\":
        escaped = True
      elif ch == '"':
        in_double = False
    elif in_single:
      if ch == "'":
        in_single = False
    else:
      if ch == '"':
        in_double = True
      elif ch == "'":
        in_single = True
      else:
        out.append(ch)
  return "".join(out)


def _load_toml_dict(text: str) -> Optional[Dict[str, Any]]:
  """Parses TOML text with ``tomllib``, catching only TOML decode errors."""
  assert _tomllib is not None
  try:
    data = _tomllib.loads(text)
  except (_tomllib.TOMLDecodeError, ValueError):
    return None
  return data if isinstance(data, dict) else None


def _parse_pyproject_toml_regex(text: str) -> Set[str]:
  """Fallback regex dependency extractor for ``pyproject.toml`` on Python < 3.11."""
  found: Set[str] = set()
  section = ""
  in_dep_list = False
  for raw_line in text.splitlines():
    line = _strip_toml_comment(raw_line)
    if not line:
      continue
    sec_match = _TOML_SECTION_RE.match(line)
    if sec_match:
      section = sec_match.group(1).strip().lower()
      in_dep_list = False
      continue

    if section == "project" or section.startswith(
        ("project.optional-dependencies", "dependency-groups")
    ):
      scan_text = line
      if not in_dep_list:
        key_match = _TOML_KEY_RE.match(line)
        if not key_match:
          continue
        key_name = key_match.group(1).strip('"').lower()
        if section == "project" and key_name != "dependencies":
          continue
        rhs = line.split("=", 1)[1]
        if "[" not in _strip_quoted_strings(rhs):
          continue
        in_dep_list = True
        scan_text = rhs

      if in_dep_list:
        for item in _QUOTED_STR_RE.findall(scan_text):
          pkg = _normalize_python_pkg(item)
          if pkg and pkg in _PYTHON_DEPENDENCY_TO_FRAMEWORK:
            found.add(_PYTHON_DEPENDENCY_TO_FRAMEWORK[pkg])
        if "]" in _strip_quoted_strings(scan_text):
          in_dep_list = False
    elif section == "tool.poetry.dependencies" or (
        section.startswith("tool.poetry.group.")
        and section.endswith(".dependencies")
    ):
      key_match = _TOML_KEY_RE.match(line)
      if key_match:
        pkg = _normalize_python_pkg(key_match.group(1).strip('"'))
        if pkg and pkg in _PYTHON_DEPENDENCY_TO_FRAMEWORK:
          found.add(_PYTHON_DEPENDENCY_TO_FRAMEWORK[pkg])
  return found


def _parse_pyproject_toml_frameworks(text: str) -> Set[str]:
  """Extracts Python framework keys from ``pyproject.toml``."""
  if _tomllib is None:
    return _parse_pyproject_toml_regex(text)
  data = _load_toml_dict(text)
  if data is None:
    return set()

  dep_strings: List[str] = []
  project = data.get("project")
  if isinstance(project, dict):
    deps = project.get("dependencies")
    if isinstance(deps, list):
      dep_strings.extend(item for item in deps if isinstance(item, str))
    opt_deps = project.get("optional-dependencies")
    if isinstance(opt_deps, dict):
      for group_list in opt_deps.values():
        if isinstance(group_list, list):
          dep_strings.extend(item for item in group_list if isinstance(item, str))

  dep_groups = data.get("dependency-groups")
  if isinstance(dep_groups, dict):
    for group_list in dep_groups.values():
      if isinstance(group_list, list):
        dep_strings.extend(item for item in group_list if isinstance(item, str))

  tool = data.get("tool")
  poetry = tool.get("poetry") if isinstance(tool, dict) else None
  if isinstance(poetry, dict):
    poetry_deps = poetry.get("dependencies")
    if isinstance(poetry_deps, dict):
      dep_strings.extend(k for k in poetry_deps if isinstance(k, str))
    groups = poetry.get("group")
    if isinstance(groups, dict):
      for grp in groups.values():
        if isinstance(grp, dict) and isinstance(grp.get("dependencies"), dict):
          dep_strings.extend(
              k for k in grp["dependencies"] if isinstance(k, str)
          )

  found: Set[str] = set()
  for raw in dep_strings:
    pkg = _normalize_python_pkg(raw)
    if pkg and pkg in _PYTHON_DEPENDENCY_TO_FRAMEWORK:
      found.add(_PYTHON_DEPENDENCY_TO_FRAMEWORK[pkg])
  return found


def _parse_requirements_txt_frameworks(text: str) -> Set[str]:
  """Extracts Python framework keys from ``requirements*.txt`` lines."""
  found: Set[str] = set()
  for raw_line in text.splitlines():
    line = raw_line.split("#", 1)[0].strip()
    if not line or line.startswith("-"):
      continue
    pkg = _normalize_python_pkg(line)
    if pkg and pkg in _PYTHON_DEPENDENCY_TO_FRAMEWORK:
      found.add(_PYTHON_DEPENDENCY_TO_FRAMEWORK[pkg])
  return found


def _parse_toml_table_keys_regex(
    text: str, target_sections: Set[str]
) -> List[str]:
  """Extracts key names from matching TOML table sections without ``tomllib``."""
  keys: List[str] = []
  section = ""
  for raw_line in text.splitlines():
    line = raw_line.split("#", 1)[0].strip()
    if not line:
      continue
    sec_match = _TOML_SECTION_RE.match(line)
    if sec_match:
      section = sec_match.group(1).strip().lower()
      continue
    if section in target_sections:
      key_match = _TOML_KEY_RE.match(line)
      if key_match:
        keys.append(key_match.group(1).strip('"'))
  return keys


def _parse_cargo_toml_frameworks(text: str) -> Set[str]:
  """Extracts Rust framework keys from ``Cargo.toml``."""
  dep_names: List[str] = []
  if _tomllib is None:
    dep_names = _parse_toml_table_keys_regex(
        text,
        {
            "dependencies",
            "dev-dependencies",
            "build-dependencies",
            "workspace.dependencies",
        },
    )
  else:
    data = _load_toml_dict(text)
    if data is None:
      return set()
    for section in ("dependencies", "dev-dependencies", "build-dependencies"):
      tbl = data.get(section)
      if isinstance(tbl, dict):
        dep_names.extend(k for k in tbl if isinstance(k, str))
    ws = data.get("workspace")
    if isinstance(ws, dict) and isinstance(ws.get("dependencies"), dict):
      dep_names.extend(k for k in ws["dependencies"] if isinstance(k, str))

  found: Set[str] = set()
  for name in dep_names:
    mapped = _RUST_DEPENDENCY_TO_FRAMEWORK.get(name.strip().lower())
    if mapped:
      found.add(mapped)
  return found


def _parse_go_mod_frameworks(text: str) -> Set[str]:
  """Extracts Go framework keys from ``go.mod`` require directives."""
  found: Set[str] = set()
  for raw_line in text.splitlines():
    line = raw_line.split("//", 1)[0].strip()
    if not line:
      continue
    match = _GO_MOD_PATH_RE.match(line)
    if not match:
      continue
    mod_path = match.group(1).lower()
    for prefix, framework in _GO_MODULE_TO_FRAMEWORK:
      if mod_path == prefix or mod_path.startswith(f"{prefix}/"):
        found.add(framework)
  return found


def _parse_gemfile_frameworks(text: str) -> Set[str]:
  """Extracts Ruby framework keys from ``Gemfile`` gem declarations."""
  found: Set[str] = set()
  for raw_line in text.splitlines():
    line = raw_line.split("#", 1)[0]
    match = _GEMFILE_GEM_RE.match(line)
    if match:
      mapped = _RUBY_GEM_TO_FRAMEWORK.get(match.group(1).strip().lower())
      if mapped:
        found.add(mapped)
  return found


def _parse_composer_json_frameworks(text: str) -> Set[str]:
  """Extracts PHP framework keys from ``composer.json``."""
  try:
    data = json.loads(text)
  except (json.JSONDecodeError, ValueError):
    return set()
  if not isinstance(data, dict):
    return set()
  found: Set[str] = set()
  for section in ("require", "require-dev"):
    deps = data.get(section)
    if not isinstance(deps, dict):
      continue
    for pkg_name in deps:
      if not isinstance(pkg_name, str):
        continue
      mapped = _PHP_PACKAGE_TO_FRAMEWORK.get(pkg_name.strip().lower())
      if mapped:
        found.add(mapped)
  return found


def _parse_xml_safely(text: str) -> Optional[ET.Element]:
  """Parses XML only after rejecting DTD and ENTITY declarations (SCAR-LANG-PYTHON-SEC-0004)."""
  if _XML_UNSAFE_DTD_RE.search(text):
    return None
  try:
    return ET.fromstring(text)
  except ET.ParseError:
    return None


def _match_jvm_coordinates(tokens: Iterable[str]) -> Set[str]:
  """Matches JVM group/artifact strings against canonical framework tokens."""
  found: Set[str] = set()
  for raw in tokens:
    lowered = raw.strip().lower()
    if not lowered:
      continue
    for needle, framework in _JVM_COORDINATE_TO_FRAMEWORK:
      if needle in lowered:
        found.add(framework)
  return found


def _parse_pom_xml_frameworks(text: str) -> Set[str]:
  """Extracts JVM framework keys from DTD-free Maven ``pom.xml`` files."""
  root = _parse_xml_safely(text)
  if root is None:
    return set()
  tokens: List[str] = []
  for elem in root.iter():
    tag = elem.tag.rsplit("}", 1)[-1].lower()
    if tag in ("groupid", "artifactid") and elem.text:
      tokens.append(elem.text)
  return _match_jvm_coordinates(tokens)


def _parse_gradle_frameworks(text: str) -> Set[str]:
  """Extracts JVM framework keys from Gradle Groovy or Kotlin scripts."""
  return _match_jvm_coordinates(_QUOTED_STR_RE.findall(text))


def _parse_sbt_frameworks(text: str) -> Set[str]:
  """Extracts Scala/HDL framework keys from ``build.sbt``."""
  found: Set[str] = set()
  for token in _QUOTED_STR_RE.findall(text):
    lowered = token.strip().lower()
    for needle, framework in _SBT_TOKEN_TO_FRAMEWORK:
      if lowered == needle or needle in lowered:
        found.add(framework)
  return found


def _parse_mix_exs_frameworks(text: str) -> Set[str]:
  """Extracts Elixir framework keys from ``mix.exs``."""
  found: Set[str] = set()
  for dep_name in _MIX_DEP_RE.findall(text):
    mapped = _ELIXIR_DEP_TO_FRAMEWORK.get(dep_name.lower())
    if mapped:
      found.add(mapped)
  return found


def _parse_csproj_frameworks(text: str) -> Set[str]:
  """Extracts .NET framework keys from DTD-free ``*.csproj`` manifests."""
  root = _parse_xml_safely(text)
  if root is None:
    return set()
  tokens: List[str] = []
  sdk = root.attrib.get("Sdk")
  if sdk:
    tokens.append(sdk)
  for elem in root.iter():
    tag = elem.tag.rsplit("}", 1)[-1].lower()
    if tag in ("packagereference", "frameworkreference"):
      inc = elem.attrib.get("Include") or elem.attrib.get("Update")
      if inc:
        tokens.append(inc)

  found: Set[str] = set()
  for raw in tokens:
    lowered = raw.strip().lower()
    for prefix, framework in _DOTNET_PREFIX_TO_FRAMEWORK:
      if lowered == prefix or lowered.startswith(f"{prefix}."):
        found.add(framework)
  return found


def _parse_julia_project_toml_frameworks(text: str) -> Set[str]:
  """Extracts Julia framework keys from ``Project.toml``."""
  dep_names: List[str] = []
  if _tomllib is None:
    dep_names = _parse_toml_table_keys_regex(text, {"deps", "extras"})
  else:
    data = _load_toml_dict(text)
    if data is None:
      return set()
    for section in ("deps", "extras"):
      tbl = data.get(section)
      if isinstance(tbl, dict):
        dep_names.extend(k for k in tbl if isinstance(k, str))

  found: Set[str] = set()
  for name in dep_names:
    mapped = _JULIA_DEP_TO_FRAMEWORK.get(name.strip().lower())
    if mapped:
      found.add(mapped)
  return found


def _parse_pubspec_yaml_frameworks(text: str) -> Set[str]:
  """Extracts Dart and Flutter framework keys from ``pubspec.yaml``."""
  found: Set[str] = set()
  in_deps = False
  for raw_line in text.splitlines():
    stripped = raw_line.split("#", 1)[0].rstrip()
    if not stripped:
      continue
    if not stripped.startswith(" "):
      in_deps = stripped in ("dependencies:", "dev_dependencies:")
      continue
    if in_deps:
      match = _PUBSPEC_DEP_KEY_RE.match(stripped)
      if match:
        mapped = _DART_DEP_TO_FRAMEWORK.get(match.group(1).lower())
        if mapped:
          found.add(mapped)
  return found


def _select_manifest_parser(
    basename_lower: str,
) -> Optional[Callable[[str], Set[str]]]:
  """Returns the stdlib framework dependency parser for a recognized manifest."""
  if basename_lower == "package.json":
    return _parse_package_json_frameworks
  if basename_lower == "pyproject.toml":
    return _parse_pyproject_toml_frameworks
  if basename_lower.startswith("requirements") and basename_lower.endswith(".txt"):
    return _parse_requirements_txt_frameworks
  if basename_lower == "cargo.toml":
    return _parse_cargo_toml_frameworks
  if basename_lower == "go.mod":
    return _parse_go_mod_frameworks
  if basename_lower == "gemfile":
    return _parse_gemfile_frameworks
  if basename_lower == "composer.json":
    return _parse_composer_json_frameworks
  if basename_lower == "pom.xml":
    return _parse_pom_xml_frameworks
  if basename_lower == "build.gradle" or basename_lower.startswith("build.gradle."):
    return _parse_gradle_frameworks
  if basename_lower == "build.sbt":
    return _parse_sbt_frameworks
  if basename_lower == "mix.exs":
    return _parse_mix_exs_frameworks
  if basename_lower.endswith(".csproj"):
    return _parse_csproj_frameworks
  if basename_lower == "project.toml":
    return _parse_julia_project_toml_frameworks
  if basename_lower == "pubspec.yaml":
    return _parse_pubspec_yaml_frameworks
  return None


class StackDetector:
  """Detects repository languages, frameworks, applications, manuals, and packs."""

  def __init__(
      self,
      repo_root: str,
      *,
      collector: Optional[RepoTreeCollector] = None,
      plugin_root: Optional[str] = None,
      home_dir: Optional[str] = None,
      agent: Optional[str] = None,
      pack_discoverer: Optional[PackDiscovererFn] = None,
      include_user_mcp_config: bool = False,
      mcp_detector: Optional[McpConfigDetector] = None,
  ) -> None:
    """Initializes the stack detector with optional injected collaborators.

    Args:
      repo_root: Path to the target Git repository root.
      collector: Optional preconfigured ``RepoTreeCollector`` for testing.
      plugin_root: Optional Makeflow plugin root override.
      home_dir: Optional home directory override for pack and MCP discovery.
      agent: Optional active agent override for pack and MCP discovery.
      pack_discoverer: Optional callable returning installed ``DiscoveredPack``
        entries for hermetic testing.
      include_user_mcp_config: When True, also inspects the active agent's
        user-global MCP configuration files.
      mcp_detector: Optional preconfigured ``McpConfigDetector`` collaborator.
    """
    self.repo_root = os.path.abspath(repo_root)
    self._collector = (
        collector
        if collector is not None
        else RepoTreeCollector(self.repo_root)
    )
    self._plugin_root = plugin_root
    self._home_dir = home_dir
    self._agent = agent
    self._pack_discoverer: PackDiscovererFn = (
        pack_discoverer
        if pack_discoverer is not None
        else discover_installed_packs
    )
    self._mcp_detector = (
        mcp_detector
        if mcp_detector is not None
        else McpConfigDetector(
            self.repo_root,
            include_user_mcp_config=include_user_mcp_config,
            home_dir=home_dir,
            agent=agent,
        )
    )

  def detect(self) -> StackDetectionResult:
    """Scans the repository once and returns an immutable ``StackDetectionResult``.

    Returns:
      ``StackDetectionResult`` containing collapsed directory maps, resolved
      polyglot manuals (including companions), resolved framework manuals, and
      advisory pack suggestions.

    Raises:
      RepoTreeError: If repository file collection fails.
    """
    tree = self._collector.collect()
    lang_dirs: Dict[str, Set[str]] = defaultdict(set)
    framework_dirs: Dict[str, Set[str]] = defaultdict(set)
    app_dirs: Dict[str, Set[str]] = defaultdict(set)
    unrecognized_exts: Set[str] = set()
    has_non_bootstrap_unrecognized = False

    for rel_path in tree.files:
      parent = _parent_directory(rel_path)
      base_lower = os.path.basename(rel_path).lower()
      full_path = os.path.join(self.repo_root, *rel_path.split("/"))
      matched_known = False

      lang = _match_language_from_filename(base_lower)
      if lang:
        lang_dirs[lang].add(parent)
        matched_known = True
      elif (
          not base_lower.startswith(".")
          and os.path.splitext(base_lower)[1] == ""
      ):
        shebang_lang = _detect_shebang_language(full_path)
        if shebang_lang:
          lang_dirs[shebang_lang].add(parent)
          matched_known = True

      app = _match_application_from_filename(base_lower)
      if app:
        app_dirs[app].add(parent)
        matched_known = True

      marker_fw = _match_framework_marker_filename(base_lower)
      if marker_fw:
        framework_dirs[marker_fw].add(parent)
        matched_known = True

      manifest_parser = _select_manifest_parser(base_lower)
      if manifest_parser is not None:
        matched_known = True
        manifest_text = _read_bounded_utf8(full_path)
        if manifest_text is not None:
          for framework in manifest_parser(manifest_text):
            framework_dirs[framework].add(parent)

      if not matched_known and not _is_greenfield_bootstrap_path(rel_path):
        has_non_bootstrap_unrecognized = True
        ext = os.path.splitext(base_lower)[1]
        if ext:
          unrecognized_exts.add(ext)

    collapsed_langs = MappingProxyType({
        key: collapse_subdirectories(dirs)
        for key, dirs in sorted(lang_dirs.items())
    })
    collapsed_frameworks = MappingProxyType({
        key: collapse_subdirectories(dirs)
        for key, dirs in sorted(framework_dirs.items())
    })
    collapsed_apps = MappingProxyType({
        key: collapse_subdirectories(dirs)
        for key, dirs in sorted(app_dirs.items())
    })

    mcp_scan = self._mcp_detector.detect(tree_files=tree.files)

    polyglot_manuals = resolve_polyglot_manuals(
        tuple(collapsed_langs.keys()),
        plugin_root=self._plugin_root,
    )
    framework_manuals = resolve_framework_manuals(
        tuple(collapsed_frameworks.keys()),
        plugin_root=self._plugin_root,
    )
    suggested_packs = self._suggest_matching_packs(
        detected_languages=set(collapsed_langs.keys()),
        detected_applications=(
            set(collapsed_apps.keys()) | set(mcp_scan.applications)
        ),
    )
    is_greenfield = (
        not collapsed_langs
        and not collapsed_frameworks
        and not collapsed_apps
        and not has_non_bootstrap_unrecognized
    )

    return StackDetectionResult(
        repo_root=self.repo_root,
        total_files=tree.total_count,
        languages=collapsed_langs,
        frameworks=collapsed_frameworks,
        applications=collapsed_apps,
        polyglot_manuals=polyglot_manuals,
        framework_manuals=framework_manuals,
        suggested_packs=suggested_packs,
        mcp_servers=mcp_scan.mcp_servers,
        is_greenfield=is_greenfield,
        unrecognized_extensions=tuple(sorted(unrecognized_exts)),
    )

  def _suggest_matching_packs(
      self,
      *,
      detected_languages: Set[str],
      detected_applications: Set[str],
  ) -> Tuple[SuggestedPack, ...]:
    """Matches installed opt-in Scar Packs against detected stacks read-only."""
    if not detected_languages and not detected_applications:
      return ()
    try:
      installed = self._pack_discoverer(
          workspace_dir=self.repo_root,
          agent=self._agent,
          home_dir=self._home_dir,
          plugin_root=self._plugin_root,
      )
    except (PackValidationError, OSError):
      return ()

    suggestions: List[SuggestedPack] = []
    for pack in installed:
      manifest = pack.manifest
      matched_apps = tuple(
          sorted(set(manifest.applications) & detected_applications)
      )
      non_univ_langs = {
          lang for lang in manifest.languages if lang != "universal"
      }
      matched_langs = tuple(sorted(non_univ_langs & detected_languages))

      if manifest.applications:
        if not matched_apps:
          continue
      elif not matched_langs:
        continue

      suggestions.append(
          SuggestedPack(
              id=manifest.id,
              name=manifest.name,
              kind=manifest.kind,
              version=manifest.version,
              source=pack.source,
              matched_applications=matched_apps,
              matched_languages=matched_langs,
          )
      )
    suggestions.sort(key=lambda item: item.id)
    return tuple(suggestions)


def detect_stack(
    repo_root: str = ".",
    *,
    collector: Optional[RepoTreeCollector] = None,
    plugin_root: Optional[str] = None,
    home_dir: Optional[str] = None,
    agent: Optional[str] = None,
    pack_discoverer: Optional[PackDiscovererFn] = None,
    include_user_mcp_config: bool = False,
    mcp_detector: Optional[McpConfigDetector] = None,
) -> StackDetectionResult:
  """Convenience facade running ``StackDetector(repo_root, ...).detect()``.

  Args:
    repo_root: Path to the target Git repository root.
    collector: Optional preconfigured ``RepoTreeCollector`` for testing.
    plugin_root: Optional Makeflow plugin root override.
    home_dir: Optional home directory override for pack and MCP discovery.
    agent: Optional active agent override for pack and MCP discovery.
    pack_discoverer: Optional callable returning installed packs for testing.
    include_user_mcp_config: When True, also inspects the active agent's
      user-global MCP configuration files.
    mcp_detector: Optional preconfigured ``McpConfigDetector`` collaborator.

  Returns:
    Populated ``StackDetectionResult``.
  """
  return StackDetector(
      repo_root,
      collector=collector,
      plugin_root=plugin_root,
      home_dir=home_dir,
      agent=agent,
      pack_discoverer=pack_discoverer,
      include_user_mcp_config=include_user_mcp_config,
      mcp_detector=mcp_detector,
  ).detect()


class DetectStackScript(BaseScript):
  """Testable BaseScript CLI entrypoint for Target 15 stack detection (SCAR-ARCH-0005)."""

  def __init__(self) -> None:
    """Initializes default CLI option state."""
    super().__init__()
    self.repo_root: str = "."
    self._explicit_repo_root: bool = False
    self.plugin_root: Optional[str] = None
    self.as_json: bool = False
    self.include_user_mcp_config: bool = False
    self.catalog_mode: bool = False
    self.catalog_languages: Optional[Tuple[str, ...]] = None

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI flags and rejects explicit blank path strings (SCAR-API-0011).

    Args:
      args: Optional list of CLI argument strings.

    Raises:
      HelpExit: When ``--help`` is requested.
      ScriptArgumentError: When arguments are invalid or path flags are blank.
    """
    parser = ScriptArgumentParser(
        prog="detect_stack.py",
        description=(
            "Detect repository languages, frameworks, applications, MCP servers, "
            "highest-level subdirectories, polyglot manuals, and opt-in packs, "
            "or query Makeflow's live greenfield stack catalog."
        ),
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Target Git repository root directory (default: current directory).",
    )
    parser.add_argument(
        "--plugin-root",
        default=None,
        help="Optional Makeflow plugin root override for manuals and bundled packs.",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Emit structured JSON output instead of concise text.",
    )
    parser.add_argument(
        "--include-user-mcp-config",
        dest="include_user_mcp_config",
        action="store_true",
        help=(
            "Opt in to inspecting the active agent's user-global MCP "
            "configuration files (off by default for deterministic runs)."
        ),
    )
    parser.add_argument(
        "--catalog",
        dest="catalog",
        action="store_true",
        help=(
            "Emit live supported languages, frameworks, and installed Scar "
            "Packs for Target 15 greenfield discovery."
        ),
    )
    parser.add_argument(
        "--catalog-for-languages",
        dest="catalog_for_languages",
        default=None,
        help=(
            "Comma-separated list of language keys or aliases to filter live "
            "catalog frameworks and compatible Scar Packs."
        ),
    )
    ns = parser.parse_args(args)

    if ns.repo_root is None:
      self.repo_root = "."
      self._explicit_repo_root = False
    else:
      cleaned_root = str(ns.repo_root).strip()
      if not cleaned_root:
        raise ScriptArgumentError(
            "--repo-root must be a non-empty directory path."
        )
      self.repo_root = cleaned_root
      self._explicit_repo_root = True

    if ns.plugin_root is None:
      self.plugin_root = None
    else:
      cleaned_plugin = str(ns.plugin_root).strip()
      if not cleaned_plugin:
        raise ScriptArgumentError(
            "--plugin-root must be a non-empty directory path."
        )
      self.plugin_root = cleaned_plugin

    if ns.catalog and ns.catalog_for_languages is not None:
      raise ScriptArgumentError(
          "Cannot combine --catalog and --catalog-for-languages."
      )

    if ns.catalog_for_languages is not None:
      parsed_langs = tuple(
          token.strip()
          for token in str(ns.catalog_for_languages).split(",")
          if token.strip()
      )
      if not parsed_langs:
        raise ScriptArgumentError(
            "--catalog-for-languages must contain at least one language."
        )
      self.catalog_mode = True
      self.catalog_languages = parsed_langs
    elif ns.catalog:
      self.catalog_mode = True
      self.catalog_languages = None
    else:
      self.catalog_mode = False
      self.catalog_languages = None

    self.as_json = bool(ns.as_json)
    self.include_user_mcp_config = bool(ns.include_user_mcp_config)

  def run(self) -> int:
    """Executes stack detection or live catalog queries and writes output to ``self.stdout``.

    Returns:
      Zero exit code on success.

    Raises:
      ScriptArgumentError: When an explicit ``--repo-root`` directory does not
        exist in catalog mode.
    """
    if self.catalog_mode:
      if self._explicit_repo_root and not os.path.isdir(self.repo_root):
        raise ScriptArgumentError(
            f"--repo-root directory does not exist: {self.repo_root}"
        )
      catalog = build_stack_catalog(
          self.catalog_languages,
          repo_root=self.repo_root,
          plugin_root=self.plugin_root,
      )
      if self.as_json:
        self.stdout.write(
            json.dumps(catalog.to_dict(), indent=2, allow_nan=False) + "\n"
        )
      else:
        self.stdout.write(catalog.format_text() + "\n")
      return 0

    result = detect_stack(
        self.repo_root,
        plugin_root=self.plugin_root,
        include_user_mcp_config=self.include_user_mcp_config,
    )
    if self.as_json:
      self.stdout.write(
          json.dumps(result.to_dict(), indent=2, allow_nan=False) + "\n"
      )
    else:
      self.stdout.write(result.format_text() + "\n")
    return 0


def main(args: Optional[List[str]] = None) -> int:
  """Executes ``DetectStackScript`` with optional CLI arguments.

  Args:
    args: Optional CLI argument list. Defaults to ``sys.argv[1:]``.

  Returns:
    Process exit status code.
  """
  return DetectStackScript().execute(args)

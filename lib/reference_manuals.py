"""Canonical reference manual routing and PLUGIN_ROOT breadcrumb resolution (GH-416).

Provides the single shared source of truth mapping Makeflow workflow targets,
auxiliary gates, polyglot stack guides, cross-cutting domain manuals, and
8 synthetic scar category spokes to deterministic ``PLUGIN_ROOT``-resolved
Markdown reference paths.
"""

from collections import deque
from dataclasses import dataclass
import os
import re
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

from lib.config.defaults import PLUGIN_ROOT

_REF_PREFIX = "skills/makeflow/references"
FALLBACK_PHASE_MANUAL = "skills/makeflow/SKILL.md"
CRITIC_PROTOCOL_MANUAL = f"{_REF_PREFIX}/04_critic_protocol.md"

ALL_CANONICAL_TARGETS: Tuple[str, ...] = (
    "T00",
    "T10",
    "T15",
    "T20",
    "T30",
    "T40",
    "T42",
    "T45",
    "T50",
    "T60",
    "T70",
    "T75",
    "T80",
    "T90",
)


@dataclass(frozen=True)
class TargetManualSpec:
  """Canonical relative manual routing specification for one workflow target.

  Attributes:
    primary: Repository-relative path to the primary phase manual.
    companions: Tuple of repository-relative companion manual paths.
    next_after_approval: Optional relative manual hint for post-approval work
      at human pause gates (such as T20 and T45).
    subagent_companion: Optional relative manual path appended when the active
      role runs in ``"subagent"`` mode (such as T40 critic review).
  """

  primary: str
  companions: Tuple[str, ...] = ()
  next_after_approval: Optional[str] = None
  subagent_companion: Optional[str] = None


@dataclass(frozen=True)
class ManualBreadcrumbs:
  """Resolved ``PLUGIN_ROOT``-anchored reference manual breadcrumbs.

  Attributes:
    target: Normalized canonical target identifier (for example ``"T30"``) or
      ``"UNKNOWN"`` when unrecognized.
    phase_manual: Resolved absolute path to the primary phase manual.
    companion_manuals: Ordered tuple of resolved absolute companion manual paths.
    next_after_approval_manual: Optional resolved hint manual path after human
      pause-gate approval.
    polyglot_manuals: Ordered tuple of resolved ``polyglot/<lang>.md`` paths
      matched from detected subproject languages.
    framework_manuals: Ordered tuple of resolved ``frameworks/<guide>.md`` paths
      matched from detected subproject frameworks.
    domain_manuals: Ordered tuple of resolved cross-cutting domain manual paths
      (such as ``database_migrations.md`` and
      ``15_ci_and_test_harness_engineering.md``) matched from manifest markers.
    pack_critic_rubrics: Ordered tuple of resolved absolute ``critic_rubric.md``
      paths from active matching Scar Packs anchored verbatim at ``T40``.
  """

  target: str
  phase_manual: str
  companion_manuals: Tuple[str, ...] = ()
  next_after_approval_manual: Optional[str] = None
  polyglot_manuals: Tuple[str, ...] = ()
  framework_manuals: Tuple[str, ...] = ()
  domain_manuals: Tuple[str, ...] = ()
  pack_critic_rubrics: Tuple[str, ...] = ()

  def to_dict(self, *, include_polyglot: bool = False) -> Dict[str, Any]:
    """Serializes breadcrumbs into additive camelCase JSON fields.

    Args:
      include_polyglot: When True, includes the ``polyglotManuals`` key even if
        empty (used by ``workflow_submit_report`` for archaeology receipts).

    Returns:
      Dictionary containing ``phaseManual``, ``companionManuals``, optional
      ``nextAfterApprovalManual``, optional ``polyglotManuals``, optional
      ``frameworkManuals``, optional ``domainManuals``, and optional
      ``packCriticRubrics``.
    """
    payload: Dict[str, Any] = {
        "phaseManual": self.phase_manual,
        "companionManuals": list(self.companion_manuals),
    }
    if self.next_after_approval_manual:
      payload["nextAfterApprovalManual"] = self.next_after_approval_manual
    if include_polyglot or self.polyglot_manuals:
      payload["polyglotManuals"] = list(self.polyglot_manuals)
    if self.framework_manuals:
      payload["frameworkManuals"] = list(self.framework_manuals)
    if self.domain_manuals:
      payload["domainManuals"] = list(self.domain_manuals)
    if self.pack_critic_rubrics:
      payload["packCriticRubrics"] = list(self.pack_critic_rubrics)
    return payload

  def format_inline(self) -> str:
    """Formats a single-line Simple English breadcrumb string for CLI and hooks.

    Returns:
      Concise inline summary containing resolved primary, companion, optional
      next-after-approval, and optional active pack critic rubric paths.
    """
    parts = [f"Reference manual: {self.phase_manual}."]
    if self.companion_manuals:
      parts.append(f"Companion manuals: {', '.join(self.companion_manuals)}.")
    if self.pack_critic_rubrics:
      parts.append(
          f"Active pack critic rubrics: {', '.join(self.pack_critic_rubrics)}."
      )
    if self.next_after_approval_manual:
      parts.append(
          f"Next after approval: {self.next_after_approval_manual}."
      )
    return " ".join(parts)

  def format_markdown_lines(self) -> List[str]:
    """Formats deterministic Markdown bullet lines for ``99_next_action.md``.

    Returns:
      List of Markdown bullet lines listing primary, companion, optional active
      pack critic rubrics, and optional next-after-approval manual paths.
    """
    lines = [f"- Reference Manual: `{self.phase_manual}`"]
    if self.companion_manuals:
      joined = ", ".join(f"`{path}`" for path in self.companion_manuals)
      lines.append(f"- Companion Manuals: {joined}")
    if self.pack_critic_rubrics:
      joined_rubrics = ", ".join(
          f"`{path}`" for path in self.pack_critic_rubrics
      )
      lines.append(f"- Active Pack Critic Rubrics: {joined_rubrics}")
    if self.next_after_approval_manual:
      lines.append(
          f"- Next After Approval Manual: `{self.next_after_approval_manual}`"
      )
    return lines


TARGET_MANUAL_SPECS: Mapping[str, TargetManualSpec] = MappingProxyType({
    "T00": TargetManualSpec(
        primary=f"{_REF_PREFIX}/01_intake_and_branching.md",
        companions=(
            f"{_REF_PREFIX}/13_configuration_and_user_preferences.md",
        ),
    ),
    "T10": TargetManualSpec(
        primary=f"{_REF_PREFIX}/02_archaeology_and_planning.md",
        companions=(
            f"{_REF_PREFIX}/11_polyglot_monorepos.md",
            f"{_REF_PREFIX}/14_design_patterns_and_architecture.md",
            f"{_REF_PREFIX}/09_synthetic_scars_catalog.md",
        ),
    ),
    "T15": TargetManualSpec(
        primary=f"{_REF_PREFIX}/02_archaeology_and_planning.md",
        companions=(
            f"{_REF_PREFIX}/resources/bdd/00_bdd_discovery_and_scenarios.md",
            f"{_REF_PREFIX}/resources/tdd/00_index_and_tdd_synthesis.md",
        ),
    ),
    "T20": TargetManualSpec(
        primary=f"{_REF_PREFIX}/02_archaeology_and_planning.md",
        next_after_approval=f"{_REF_PREFIX}/03_tdd_and_code_quality.md",
    ),
    "T30": TargetManualSpec(
        primary=f"{_REF_PREFIX}/03_tdd_and_code_quality.md",
        companions=(
            f"{_REF_PREFIX}/04_testing_isolation.md",
            f"{_REF_PREFIX}/10_security_and_data_isolation.md",
            f"{_REF_PREFIX}/14_design_patterns_and_architecture.md",
            f"{_REF_PREFIX}/resources/tdd/00_index_and_tdd_synthesis.md",
        ),
    ),
    "T40": TargetManualSpec(
        primary=f"{_REF_PREFIX}/04_six_pillars_adversarial_review.md",
        companions=(CRITIC_PROTOCOL_MANUAL,),
        subagent_companion=f"{_REF_PREFIX}/08_subagent_orchestration.md",
    ),
    "T42": TargetManualSpec(
        primary=f"{_REF_PREFIX}/04_six_pillars_adversarial_review.md",
    ),
    "T45": TargetManualSpec(
        primary=f"{_REF_PREFIX}/04_six_pillars_adversarial_review.md",
        next_after_approval=f"{_REF_PREFIX}/05_pre_commit_hygiene.md",
    ),
    "T50": TargetManualSpec(
        primary=f"{_REF_PREFIX}/05_pre_commit_hygiene.md",
    ),
    "T60": TargetManualSpec(
        primary=f"{_REF_PREFIX}/06_clean_commit_and_pr.md",
    ),
    "T70": TargetManualSpec(
        primary=f"{_REF_PREFIX}/07_ci_and_bot_triage.md",
    ),
    "T75": TargetManualSpec(
        primary=f"{_REF_PREFIX}/07_ci_and_bot_triage.md",
    ),
    "T80": TargetManualSpec(
        primary=f"{_REF_PREFIX}/07_ci_and_bot_triage.md",
    ),
    "T90": TargetManualSpec(
        primary=f"{_REF_PREFIX}/12_request_history_ledger.md",
        companions=(f"{_REF_PREFIX}/09_synthetic_scars_catalog.md",),
    ),
})

PHASE_MANUAL_BY_TARGET: Mapping[str, str] = MappingProxyType({
    target_id: spec.primary for target_id, spec in TARGET_MANUAL_SPECS.items()
})

AUXILIARY_GATE_TARGET_MAP: Mapping[str, str] = MappingProxyType({
    "init-makefile": "T00",
    "verify-regression": "T40",
    "check-post-commit": "T60",
    "post-commit": "T60",
    "prepare-sync": "T60",
    "complete-sync": "T30",
    "rebuild-artifacts": "T60",
    "relock-artifacts": "T60",
})

_TARGET_NAME_TO_ID: Mapping[str, str] = MappingProxyType({
    "read-init-d": "T00",
    "ticket-assigned": "T10",
    "archaeology-verified": "T15",
    "approved-plan": "T20",
    "implementation-diff": "T30",
    "adversarial-review": "T40",
    "triaged-blockers": "T42",
    "approved-review": "T45",
    "commit": "T50",
    "push": "T60",
    "bot-quiescence": "T70",
    "ready-to-land": "T75",
    "land": "T80",
    "codified-scars-consolidated": "T90",
    "finish": "T90",
})

POLYGLOT_GUIDE_BY_LANGUAGE: Mapping[str, str] = MappingProxyType({
    "bash": f"{_REF_PREFIX}/polyglot/bash_shell.md",
    "sh": f"{_REF_PREFIX}/polyglot/bash_shell.md",
    "shell": f"{_REF_PREFIX}/polyglot/bash_shell.md",
    "c": f"{_REF_PREFIX}/polyglot/c.md",
    "cpp": f"{_REF_PREFIX}/polyglot/cpp.md",
    "c++": f"{_REF_PREFIX}/polyglot/cpp.md",
    "csharp": f"{_REF_PREFIX}/polyglot/csharp.md",
    "c#": f"{_REF_PREFIX}/polyglot/csharp.md",
    "dotnet": f"{_REF_PREFIX}/polyglot/dotnet.md",
    ".net": f"{_REF_PREFIX}/polyglot/dotnet.md",
    "dart": f"{_REF_PREFIX}/polyglot/dart_flutter.md",
    "flutter": f"{_REF_PREFIX}/polyglot/dart_flutter.md",
    "d": f"{_REF_PREFIX}/polyglot/dlang.md",
    "dlang": f"{_REF_PREFIX}/polyglot/dlang.md",
    "elixir": f"{_REF_PREFIX}/polyglot/elixir.md",
    "gdscript": f"{_REF_PREFIX}/polyglot/gdscript_godot.md",
    "godot": f"{_REF_PREFIX}/polyglot/gdscript_godot.md",
    "go": f"{_REF_PREFIX}/polyglot/go.md",
    "golang": f"{_REF_PREFIX}/polyglot/go.md",
    "haxe": f"{_REF_PREFIX}/polyglot/haxe.md",
    "java": f"{_REF_PREFIX}/polyglot/java.md",
    "javascript": f"{_REF_PREFIX}/polyglot/javascript.md",
    "js": f"{_REF_PREFIX}/polyglot/javascript.md",
    "julia": f"{_REF_PREFIX}/polyglot/julia.md",
    "kotlin": f"{_REF_PREFIX}/polyglot/kotlin.md",
    "lua": f"{_REF_PREFIX}/polyglot/lua.md",
    "nim": f"{_REF_PREFIX}/polyglot/nim.md",
    "node": f"{_REF_PREFIX}/polyglot/javascript.md",
    "nodejs": f"{_REF_PREFIX}/polyglot/javascript.md",
    "odin": f"{_REF_PREFIX}/polyglot/odin.md",
    "perl": f"{_REF_PREFIX}/polyglot/perl.md",
    "pg": f"{_REF_PREFIX}/polyglot/postgresql.md",
    "php": f"{_REF_PREFIX}/polyglot/php.md",
    "plpgsql": f"{_REF_PREFIX}/polyglot/postgresql.md",
    "postgres": f"{_REF_PREFIX}/polyglot/postgresql.md",
    "postgresql": f"{_REF_PREFIX}/polyglot/postgresql.md",
    "powershell": f"{_REF_PREFIX}/polyglot/powershell.md",
    "psql": f"{_REF_PREFIX}/polyglot/postgresql.md",
    "pwsh": f"{_REF_PREFIX}/polyglot/powershell.md",
    "python": f"{_REF_PREFIX}/polyglot/python.md",
    "py": f"{_REF_PREFIX}/polyglot/python.md",
    "r": f"{_REF_PREFIX}/polyglot/r.md",
    "ruby": f"{_REF_PREFIX}/polyglot/ruby.md",
    "rb": f"{_REF_PREFIX}/polyglot/ruby.md",
    "rust": f"{_REF_PREFIX}/polyglot/rust.md",
    "rs": f"{_REF_PREFIX}/polyglot/rust.md",
    "scala": f"{_REF_PREFIX}/polyglot/scala.md",
    "sql": f"{_REF_PREFIX}/polyglot/sql.md",
    "sqlite": f"{_REF_PREFIX}/polyglot/sqlite.md",
    "sqlite3": f"{_REF_PREFIX}/polyglot/sqlite.md",
    "swift": f"{_REF_PREFIX}/polyglot/swift.md",
    "typescript": f"{_REF_PREFIX}/polyglot/typescript.md",
    "ts": f"{_REF_PREFIX}/polyglot/typescript.md",
})

POLYGLOT_COMPANION_LANGUAGES: Mapping[str, Tuple[str, ...]] = MappingProxyType({
    "typescript": ("javascript",),
    "ts": ("javascript",),
    "cpp": ("c",),
    "c++": ("c",),
    "sqlite": ("sql",),
    "sqlite3": ("sql",),
    "postgresql": ("sql",),
    "postgres": ("sql",),
    "pg": ("sql",),
    "plpgsql": ("sql",),
    "psql": ("sql",),
    "dotnet": ("csharp",),
    ".net": ("csharp",),
})

FRAMEWORK_GUIDE_BY_KEY: Mapping[str, str] = MappingProxyType({
    "fastapi": "skills/makeflow/references/frameworks/fastapi.md",
    "nextjs": "skills/makeflow/references/frameworks/nextjs.md",
    "nodejs": "skills/makeflow/references/frameworks/nodejs.md",
    "react": "skills/makeflow/references/frameworks/react.md",
})

FRAMEWORK_KEY_ALIASES: Mapping[str, str] = MappingProxyType({
    "actix": "actixweb",
    "actix-web": "actixweb",
    "actix_web": "actixweb",
    "asp.net": "aspnetcore",
    "aspnet": "aspnetcore",
    "aspnet-core": "aspnetcore",
    "aspnet_core": "aspnetcore",
    "chisel3": "chisel",
    "d3.js": "d3",
    "ef-core": "aspnetcore",
    "efcore": "aspnetcore",
    "jetpack-compose": "android",
    "liveview": "phoenix",
    "mod-perl2": "modperl2",
    "mod_perl2": "modperl2",
    "next": "nextjs",
    "next.js": "nextjs",
    "node": "nodejs",
    "node.js": "nodejs",
    "react.js": "react",
    "reactjs": "react",
    "ruby-on-rails": "rails",
    "sea-orm": "seaorm",
    "sea_orm": "seaorm",
    "spring-boot": "spring",
    "springboot": "spring",
    "sveltekit": "svelte",
    "three.js": "three",
    "threejs": "three",
    "torch": "pytorch",
    "vue.js": "vue",
    "vuejs": "vue",
})

FRAMEWORK_PARENT_LANGUAGES: Mapping[str, Tuple[str, ...]] = MappingProxyType({
    # JavaScript & TypeScript
    "react": ("javascript", "typescript"),
    "nextjs": ("javascript", "typescript"),
    "vue": ("javascript", "typescript"),
    "angular": ("typescript",),
    "svelte": ("javascript", "typescript"),
    "nodejs": ("javascript", "typescript"),
    "d3": ("javascript", "typescript"),
    "three": ("javascript", "typescript"),
    # Python
    "django": ("python",),
    "fastapi": ("python",),
    "sqlalchemy": ("python",),
    "pytorch": ("python",),
    "pandas": ("python",),
    "amaranth": ("python",),
    # Rust
    "tokio": ("rust",),
    "axum": ("rust",),
    "actixweb": ("rust",),
    "seaorm": ("rust",),
    "rocket": ("rust",),
    "tauri": ("rust", "typescript", "javascript"),
    "ratatui": ("rust",),
    "leptos": ("rust",),
    "dioxus": ("rust",),
    "loco": ("rust",),
    "yew": ("rust",),
    # Perl
    "moose": ("perl",),
    "mojolicious": ("perl",),
    "dancer2": ("perl",),
    "catalyst": ("perl",),
    "modperl2": ("perl",),
    # Java & Kotlin
    "spring": ("java", "kotlin"),
    "android": ("kotlin", "java"),
    # C# & .NET
    "aspnetcore": ("csharp", "dotnet"),
    # Ruby
    "rails": ("ruby",),
    # PHP
    "laravel": ("php",),
    # Elixir
    "phoenix": ("elixir",),
    # Swift
    "swiftui": ("swift",),
    # C++
    "qt": ("cpp",),
    # Scala
    "chisel": ("scala",),
    "spinalhdl": ("scala",),
    # Julia
    "makie": ("julia",),
})

_MANIFEST_TO_LANGUAGE: Mapping[str, str] = MappingProxyType({
    ".shellcheckrc": "bash",
    ".bats": "bash",
    "cargo.toml": "rust",
    "package.json": "javascript",
    "tsconfig.json": "typescript",
    "pyproject.toml": "python",
    "requirements.txt": "python",
    "setup.py": "python",
    "pipfile": "python",
    "tox.ini": "python",
    "go.mod": "go",
    "pubspec.yaml": "dart",
    "composer.json": "php",
    "pom.xml": "java",
    "build.gradle": "java",
    "build.gradle.kts": "kotlin",
    "build.sbt": "scala",
    "cmakelists.txt": "cpp",
    "meson.build": "cpp",
    "mix.exs": "elixir",
    "makefile.pl": "perl",
    "cpanfile": "perl",
    "package.swift": "swift",
    "gemfile": "ruby",
    "flyway.conf": "sql",
    "dbt_project.yml": "sql",
    "postgresql.conf": "postgresql",
    "pg_hba.conf": "postgresql",
    ".squawk.toml": "postgresql",
    "project.godot": "gdscript",
    "nim.cfg": "nim",
    "config.nims": "nim",
    "build.hxml": "haxe",
    "haxelib.json": "haxe",
    "ols.json": "odin",
    "dub.json": "dlang",
    "dub.sdl": "dlang",
    "global.json": "dotnet",
    "directory.build.props": "dotnet",
    "directory.packages.props": "dotnet",
    "appsettings.json": "dotnet",
})

_SINGLE_LETTER_LANGUAGES = frozenset({"c", "d", "r"})
_TOKEN_SPLIT_RE = re.compile(r"[\s,;/()\[\]{}|]+")
_PATH_TOKEN_SPLIT_RE = re.compile(r"[\s,;()\[\]{}|]+")

DATABASE_MIGRATIONS_MANUAL = f"{_REF_PREFIX}/database_migrations.md"
CI_AND_TEST_HARNESS_MANUAL = (
    f"{_REF_PREFIX}/15_ci_and_test_harness_engineering.md"
)

MIGRATION_MANIFEST_MARKERS: Tuple[str, ...] = (
    "migrations/",
    "flyway.conf",
    "liquibase.properties",
    "alembic.ini",
    "prisma/migrations/",
    "schema.prisma",
    "drizzle.config.*",
)

CI_MANIFEST_MARKERS: Tuple[str, ...] = (
    ".github/workflows/",
    ".github/dependabot.yml",
    ".gitlab-ci.yml",
    ".forgejo/workflows/",
    "renovate.json",
)

CROSS_CUTTING_MANUAL_BY_KEY: Mapping[str, str] = MappingProxyType({
    "database_migrations": DATABASE_MIGRATIONS_MANUAL,
    "ci_and_test_harness": CI_AND_TEST_HARNESS_MANUAL,
})

_MIGRATION_EXACT_FILENAMES = frozenset({
    "flyway.conf",
    "liquibase.properties",
    "alembic.ini",
    "schema.prisma",
})

_CI_EXACT_FILENAMES = frozenset({
    ".gitlab-ci.yml",
    "renovate.json",
})

SCAR_SPOKE_BY_CATEGORY: Mapping[str, str] = MappingProxyType({
    "PROC": f"{_REF_PREFIX}/scars/process.md",
    "TEST": f"{_REF_PREFIX}/scars/testing.md",
    "AST": f"{_REF_PREFIX}/scars/testing.md",
    "GIT": f"{_REF_PREFIX}/scars/git_and_shell.md",
    "SH": f"{_REF_PREFIX}/scars/git_and_shell.md",
    "SYS": f"{_REF_PREFIX}/scars/system_and_os.md",
    "ENV": f"{_REF_PREFIX}/scars/system_and_os.md",
    "DATA": f"{_REF_PREFIX}/scars/data_and_database.md",
    "DB": f"{_REF_PREFIX}/scars/data_and_database.md",
    "SEC": f"{_REF_PREFIX}/scars/security_and_auth.md",
    "AUTH": f"{_REF_PREFIX}/scars/security_and_auth.md",
    "TOOL": f"{_REF_PREFIX}/scars/tooling_and_hci.md",
    "HCI": f"{_REF_PREFIX}/scars/tooling_and_hci.md",
    "DOC": f"{_REF_PREFIX}/scars/tooling_and_hci.md",
    "ARCH": f"{_REF_PREFIX}/scars/architecture.md",
})

_SCAR_CATEGORY_RE = re.compile(
    r"\A(?:SCAR-)?(?:(?:LOCAL|USER|CUSTOM)-|LANG-[A-Z0-9]+-|FW-[A-Z0-9]+-)?([A-Z0-9]+)-\d+\Z"
)


def extract_critic_mode(config: Optional[Mapping[str, Any]]) -> str:
  """Extracts the configured ``adversarial-critic`` execution mode.

  Args:
    config: Optional resolved workflow configuration dictionary.

  Returns:
    Lowercase critic mode string (``"subagent"`` or ``"supervisor"``),
    defaulting to ``"subagent"`` when unset or malformed.
  """
  workers = config.get("workers") if isinstance(config, Mapping) else None
  critic = (
      workers.get("adversarial-critic") if isinstance(workers, Mapping) else None
  )
  raw_mode = critic.get("mode") if isinstance(critic, Mapping) else None
  if isinstance(raw_mode, str) and raw_mode.strip():
    return raw_mode.strip().lower()
  return "subagent"


def resolve_manual_path(
    rel_path: str, plugin_root: Optional[str] = None
) -> str:
  """Resolves a plugin-relative reference manual path against ``PLUGIN_ROOT``.

  Args:
    rel_path: Relative path beneath the Makeflow plugin root (or an already
      absolute path).
    plugin_root: Optional plugin installation root override. Defaults to
      ``lib.config.defaults.PLUGIN_ROOT``.

  Returns:
    Normalized absolute filesystem path anchored to ``plugin_root``.
  """
  cleaned = (rel_path or "").strip() or FALLBACK_PHASE_MANUAL
  if os.path.isabs(cleaned):
    return os.path.abspath(cleaned)
  base_root = os.path.abspath(plugin_root) if plugin_root else PLUGIN_ROOT
  return os.path.abspath(os.path.join(base_root, cleaned))


def _normalize_target_id(target_or_gate: str) -> str:
  """Normalizes a target ID, Make target name, or auxiliary gate name to ``Txx``."""
  if not isinstance(target_or_gate, str):
    return ""
  cleaned = target_or_gate.strip()
  if not cleaned:
    return ""
  upper = cleaned.upper()
  if upper in TARGET_MANUAL_SPECS:
    return upper
  lower = cleaned.lower()
  if lower in AUXILIARY_GATE_TARGET_MAP:
    return AUXILIARY_GATE_TARGET_MAP[lower]
  return _TARGET_NAME_TO_ID.get(lower, "")


def resolve_phase_manual(target: str) -> str:
  """Resolves the repository-relative canonical phase manual path for ``target``.

  Preserves the backward-compatible relative-path contract used by
  ``lib.pre_invocation.resolve_phase_manual`` (SCAR-API-0002).

  Args:
    target: Canonical Makeflow target identifier such as ``"T30"`` or ``"T45"``.

  Returns:
    Repository-relative path to the active phase manual, or
    ``skills/makeflow/SKILL.md`` when ``target`` is empty or unrecognized.
  """
  normalized = _normalize_target_id(target)
  return PHASE_MANUAL_BY_TARGET.get(normalized, FALLBACK_PHASE_MANUAL)


def extract_polyglot_languages(
    entries: Union[str, Sequence[str]],
) -> Tuple[str, ...]:
  """Extracts canonical polyglot language keys from subproject descriptions.

  Matches explicit language names, aliases (for example ``C++``, ``C#``,
  ``.NET``, ``Flutter``), and common manifest filenames while avoiding false
  positives on bare directory paths such as ``"."`` or ``"docs/"``.

  Args:
    entries: Single subproject description string or sequence of subproject
      descriptions or language names.

  Returns:
    Ordered deduplicated tuple of canonical language keys present in
    ``POLYGLOT_GUIDE_BY_LANGUAGE``.
  """
  found: List[str] = []
  seen = set()

  def _add(lang_key: str) -> None:
    if lang_key in POLYGLOT_GUIDE_BY_LANGUAGE and lang_key not in seen:
      seen.add(lang_key)
      found.append(lang_key)

  items: Sequence[str] = (entries,) if isinstance(entries, str) else (entries or ())
  for raw in items:
    if not isinstance(raw, str):
      continue
    stripped = raw.strip().strip("\"'`").rstrip(".:!?,;")
    if not stripped:
      continue
    direct_lower = stripped.lower()
    if direct_lower in POLYGLOT_GUIDE_BY_LANGUAGE:
      _add(direct_lower)
      continue

    for token in _TOKEN_SPLIT_RE.split(stripped):
      if not token:
        continue
      cleaned_tok = token.strip("\"'`").rstrip(".:!?,;")
      if not cleaned_tok:
        continue
      tok_lower = cleaned_tok.lower()
      if tok_lower in _MANIFEST_TO_LANGUAGE:
        _add(_MANIFEST_TO_LANGUAGE[tok_lower])
        continue
      if tok_lower in ("c++", "c#", ".net"):
        _add(tok_lower)
        continue
      if tok_lower.endswith((".csproj", ".sln")):
        _add("dotnet")
        continue
      if tok_lower.endswith((".cs", ".asmdef")):
        _add("csharp")
        continue
      if tok_lower.endswith(".nimble"):
        _add("nim")
        continue
      if tok_lower.endswith(".hxml"):
        _add("haxe")
        continue
      if tok_lower.endswith(".rockspec"):
        _add("lua")
        continue
      if tok_lower.endswith(".bats"):
        _add("bash")
        continue
      if tok_lower.endswith((".sqlite", ".sqlite3")):
        _add("sqlite")
        continue
      if tok_lower in _SINGLE_LETTER_LANGUAGES:
        if cleaned_tok.isupper():
          _add(tok_lower)
        continue
      if tok_lower in POLYGLOT_GUIDE_BY_LANGUAGE:
        _add(tok_lower)

  return tuple(found)


def _expand_companion_languages(
    lang_key: str,
    *,
    companion_map: Optional[Mapping[str, Tuple[str, ...]]] = None,
) -> Tuple[str, ...]:
  """Expands a polyglot language key into itself plus cycle-safe companions."""
  start = str(lang_key or "").strip().lower()
  if not start:
    return ()
  active_map = (
      POLYGLOT_COMPANION_LANGUAGES if companion_map is None else companion_map
  )
  ordered: List[str] = []
  seen: Set[str] = set()
  queue: deque[str] = deque([start])
  while queue:
    current = queue.popleft()
    if not current or current in seen:
      continue
    seen.add(current)
    ordered.append(current)
    for companion in active_map.get(current, ()):
      norm_comp = str(companion or "").strip().lower()
      if norm_comp and norm_comp not in seen:
        queue.append(norm_comp)
  return tuple(ordered)


def normalize_framework_key(raw_key: str) -> str:
  """Normalizes a framework identifier or stack-detector alias to a canonical key.

  Args:
    raw_key: Raw framework token (for example ``"node"``, ``"Next.js"``,
      ``"actix"``, or ``"react"``).

  Returns:
    Lowercase canonical framework key with known aliases resolved, or an empty
    string when ``raw_key`` is blank.
  """
  if not isinstance(raw_key, str):
    return ""
  cleaned = raw_key.strip().strip("\"'`").rstrip(".:!?,;").lower()
  if not cleaned:
    return ""
  return FRAMEWORK_KEY_ALIASES.get(cleaned, cleaned)


def extract_framework_keys(
    entries: Union[str, Sequence[str]],
    *,
    guide_map: Optional[Mapping[str, str]] = None,
) -> Tuple[str, ...]:
  """Extracts canonical registered framework keys from stack detector entries.

  Resolves aliases via ``normalize_framework_key`` and preserves first-seen
  order without duplicates.

  Args:
    entries: Single framework string or sequence of detected framework tokens.
    guide_map: Optional mapping overriding ``FRAMEWORK_GUIDE_BY_KEY`` for
      hermetic testing.

  Returns:
    Ordered deduplicated tuple of canonical keys present in ``guide_map``.
  """
  active_map = FRAMEWORK_GUIDE_BY_KEY if guide_map is None else guide_map
  found: List[str] = []
  seen: Set[str] = set()

  def _add(raw_token: str) -> None:
    norm = normalize_framework_key(raw_token)
    if norm and norm in active_map and norm not in seen:
      seen.add(norm)
      found.append(norm)

  items: Sequence[str] = (entries,) if isinstance(entries, str) else (entries or ())
  for raw in items:
    if not isinstance(raw, str):
      continue
    stripped = raw.strip().strip("\"'`").rstrip(".:!?,;")
    if not stripped:
      continue
    norm_direct = normalize_framework_key(stripped)
    if norm_direct in active_map:
      _add(norm_direct)
      continue
    for token in _TOKEN_SPLIT_RE.split(stripped):
      if token:
        _add(token)
  return tuple(found)


def resolve_framework_manuals(
    entries: Union[str, Sequence[str]],
    *,
    plugin_root: Optional[str] = None,
    guide_map: Optional[Mapping[str, str]] = None,
) -> Tuple[str, ...]:
  """Resolves matching ``frameworks/<guide>.md`` paths for detected frameworks.

  Args:
    entries: Single framework key or sequence of detected framework keys or
      aliases.
    plugin_root: Optional plugin installation root override. Defaults to
      ``PLUGIN_ROOT``.
    guide_map: Optional mapping overriding ``FRAMEWORK_GUIDE_BY_KEY`` for
      hermetic testing.

  Returns:
    Ordered deduplicated tuple of absolute ``PLUGIN_ROOT``-resolved framework
    guide paths.
  """
  active_map = FRAMEWORK_GUIDE_BY_KEY if guide_map is None else guide_map
  resolved: List[str] = []
  seen: Set[str] = set()
  for fw_key in extract_framework_keys(entries, guide_map=active_map):
    rel_path = active_map.get(fw_key)
    if not rel_path:
      continue
    abs_path = resolve_manual_path(rel_path, plugin_root=plugin_root)
    if abs_path not in seen:
      seen.add(abs_path)
      resolved.append(abs_path)
  return tuple(resolved)


def resolve_polyglot_manuals(
    entries: Union[str, Sequence[str]], *, plugin_root: Optional[str] = None
) -> Tuple[str, ...]:
  """Resolves matching ``polyglot/<lang>.md`` paths for detected languages.

  Expands superset languages through ``POLYGLOT_COMPANION_LANGUAGES`` in
  deterministic breadth-first order without duplicates (for example
  ``typescript`` -> ``(typescript.md, javascript.md)`` and ``cpp`` ->
  ``(cpp.md, c.md)``).

  Args:
    entries: Sequence of subproject summary strings or language identifiers.
    plugin_root: Optional plugin installation root override. Defaults to
      ``PLUGIN_ROOT``.

  Returns:
    Ordered deduplicated tuple of absolute ``PLUGIN_ROOT``-resolved polyglot
    guide paths.
  """
  resolved: List[str] = []
  seen = set()
  for lang_key in extract_polyglot_languages(entries):
    for expanded_key in _expand_companion_languages(lang_key):
      rel_path = POLYGLOT_GUIDE_BY_LANGUAGE.get(expanded_key)
      if not rel_path:
        continue
      abs_path = resolve_manual_path(rel_path, plugin_root=plugin_root)
      if abs_path not in seen:
        seen.add(abs_path)
        resolved.append(abs_path)
  return tuple(resolved)


def _matches_migration_manifest_token(raw_token: str) -> bool:
  """Returns True when ``raw_token`` matches a known database migration manifest."""
  cleaned = raw_token.strip().strip("\"'`").rstrip(".:!?,;").replace("\\", "/")
  if not cleaned:
    return False
  lowered = cleaned.lower()
  if lowered in ("database_migrations", "database-migrations"):
    return True
  if lowered == "migrations/" or lowered.endswith("/migrations/") or lowered.endswith("/migrations"):
    return True
  if "/migrations/" in lowered or lowered.startswith("migrations/"):
    return True
  basename = lowered.rsplit("/", 1)[-1]
  if basename in _MIGRATION_EXACT_FILENAMES:
    return True
  if basename.startswith("drizzle.config.") and len(basename) > len("drizzle.config."):
    return True
  return False


def _matches_ci_manifest_token(raw_token: str) -> bool:
  """Returns True when ``raw_token`` matches a known CI or dependency automation manifest."""
  cleaned = raw_token.strip().strip("\"'`").rstrip(".:!?,;").replace("\\", "/")
  if not cleaned:
    return False
  lowered = cleaned.lower()
  if lowered in ("ci_and_test_harness", "ci-and-test-harness"):
    return True
  for wf_dir in (".github/workflows", ".forgejo/workflows"):
    if (
        lowered == wf_dir
        or lowered == f"{wf_dir}/"
        or lowered.startswith(f"{wf_dir}/")
        or f"/{wf_dir}/" in lowered
        or lowered.endswith(f"/{wf_dir}")
    ):
      return True
  for dep_file in (".github/dependabot.yml", ".github/dependabot.yaml"):
    if lowered == dep_file or lowered.endswith(f"/{dep_file}"):
      return True
  basename = lowered.rsplit("/", 1)[-1]
  if basename in _CI_EXACT_FILENAMES:
    return True
  return False


def extract_domain_manual_keys(
    entries: Union[str, Sequence[str]],
) -> Tuple[str, ...]:
  """Extracts cross-cutting domain manual keys from subproject or manifest entries.

  Detects cross-stack migration markers (``migrations/``, ``flyway.conf``,
  ``liquibase.properties``, ``alembic.ini``, ``prisma/migrations/``,
  ``schema.prisma``, ``drizzle.config.*``, and ``database_migrations``) and CI
  workflow markers (``.github/workflows/``, ``.github/dependabot.yml``,
  ``.gitlab-ci.yml``, ``.forgejo/workflows/``, ``renovate.json``, and
  ``ci_and_test_harness``) without triggering false positives on bare prose or
  routine source files.

  Args:
    entries: Single description/path string or sequence of subproject strings.

  Returns:
    Ordered deduplicated tuple of canonical keys in
    ``CROSS_CUTTING_MANUAL_BY_KEY``.
  """
  found: List[str] = []
  seen: Set[str] = set()

  def _add(key: str) -> None:
    if key in CROSS_CUTTING_MANUAL_BY_KEY and key not in seen:
      seen.add(key)
      found.append(key)

  items: Sequence[str] = (entries,) if isinstance(entries, str) else (entries or ())
  for raw in items:
    if not isinstance(raw, str) or not raw.strip():
      continue
    for token in _PATH_TOKEN_SPLIT_RE.split(raw.strip()):
      if not token:
        continue
      if _matches_migration_manifest_token(token):
        _add("database_migrations")
      if _matches_ci_manifest_token(token):
        _add("ci_and_test_harness")

  return tuple(found)


def resolve_domain_manuals(
    entries: Union[str, Sequence[str]], *, plugin_root: Optional[str] = None
) -> Tuple[str, ...]:
  """Resolves matching cross-cutting domain manual paths for detected manifests.

  Args:
    entries: Sequence of subproject descriptions or manifest markers.
    plugin_root: Optional plugin installation root override. Defaults to
      ``PLUGIN_ROOT``.

  Returns:
    Ordered deduplicated tuple of absolute ``PLUGIN_ROOT``-resolved domain
    manual paths.
  """
  resolved: List[str] = []
  seen: Set[str] = set()
  for key in extract_domain_manual_keys(entries):
    rel_path = CROSS_CUTTING_MANUAL_BY_KEY.get(key)
    if not rel_path:
      continue
    abs_path = resolve_manual_path(rel_path, plugin_root=plugin_root)
    if abs_path not in seen:
      seen.add(abs_path)
      resolved.append(abs_path)
  return tuple(resolved)


def resolve_target_breadcrumbs(
    target: str,
    *,
    plugin_root: Optional[str] = None,
    critic_mode: Optional[str] = None,
    detected_languages: Sequence[str] = (),
    detected_frameworks: Sequence[str] = (),
    pack_critic_rubrics: Sequence[str] = (),
) -> ManualBreadcrumbs:
  """Resolves ``PLUGIN_ROOT``-anchored reference breadcrumbs for a target.

  Args:
    target: Canonical target ID (``T00``..``T90``), Make target name, or
      auxiliary gate name.
    plugin_root: Optional plugin installation root override. Defaults to
      ``PLUGIN_ROOT``.
    critic_mode: Optional ``adversarial-critic`` execution mode
      (``"subagent"`` or ``"supervisor"``). When ``"subagent"``, ``T40``
      includes ``08_subagent_orchestration.md``.
    detected_languages: Optional detected subproject descriptions, language
      names, or cross-cutting manifest markers used to append
      ``polyglot/<lang>.md`` and domain manuals at ``T15``.
    detected_frameworks: Optional detected framework keys or aliases used to
      append ``frameworks/<guide>.md`` manuals at ``T15``.
    pack_critic_rubrics: Optional active matching Scar Pack ``critic_rubric.md``
      paths anchored verbatim at ``T40`` alongside
      ``04_critic_protocol.md`` (SCAR-PROC-0105).

  Returns:
    Immutable ``ManualBreadcrumbs`` instance with ``PLUGIN_ROOT``-resolved paths.
  """
  normalized = _normalize_target_id(target)
  spec = TARGET_MANUAL_SPECS.get(normalized)
  if spec is None:
    return ManualBreadcrumbs(
        target="UNKNOWN",
        phase_manual=resolve_manual_path(
            FALLBACK_PHASE_MANUAL, plugin_root=plugin_root
        ),
    )

  phase_manual = resolve_manual_path(spec.primary, plugin_root=plugin_root)
  companions: List[str] = [
      resolve_manual_path(rel, plugin_root=plugin_root)
      for rel in spec.companions
  ]
  if (
      spec.subagent_companion
      and isinstance(critic_mode, str)
      and critic_mode.strip().lower() == "subagent"
  ):
    sub_path = resolve_manual_path(
        spec.subagent_companion, plugin_root=plugin_root
    )
    if sub_path not in companions:
      companions.append(sub_path)

  polyglot_manuals: Tuple[str, ...] = ()
  framework_manuals: Tuple[str, ...] = ()
  domain_manuals: Tuple[str, ...] = ()
  if normalized == "T15" and detected_languages:
    polyglot_manuals = resolve_polyglot_manuals(
        detected_languages, plugin_root=plugin_root
    )
    for guide in polyglot_manuals:
      if guide not in companions:
        companions.append(guide)
    domain_manuals = resolve_domain_manuals(
        detected_languages, plugin_root=plugin_root
    )
    for domain_guide in domain_manuals:
      if domain_guide not in companions:
        companions.append(domain_guide)
  if normalized == "T15" and detected_frameworks:
    framework_manuals = resolve_framework_manuals(
        detected_frameworks, plugin_root=plugin_root
    )
    for fw_guide in framework_manuals:
      if fw_guide not in companions:
        companions.append(fw_guide)

  anchored_rubrics: Tuple[str, ...] = ()
  if normalized == "T40" and pack_critic_rubrics:
    dedup_rubrics: List[str] = []
    seen_rubrics: Set[str] = set()
    for raw_rubric in pack_critic_rubrics:
      if not isinstance(raw_rubric, str) or not raw_rubric.strip():
        continue
      cleaned = os.path.abspath(raw_rubric.strip())
      if cleaned not in seen_rubrics:
        seen_rubrics.add(cleaned)
        dedup_rubrics.append(cleaned)
    anchored_rubrics = tuple(dedup_rubrics)

  next_hint = (
      resolve_manual_path(spec.next_after_approval, plugin_root=plugin_root)
      if spec.next_after_approval
      else None
  )

  return ManualBreadcrumbs(
      target=normalized,
      phase_manual=phase_manual,
      companion_manuals=tuple(companions),
      next_after_approval_manual=next_hint,
      polyglot_manuals=polyglot_manuals,
      framework_manuals=framework_manuals,
      domain_manuals=domain_manuals,
      pack_critic_rubrics=anchored_rubrics,
  )


def resolve_gate_breadcrumbs(
    gate_name: str,
    *,
    plugin_root: Optional[str] = None,
    critic_mode: Optional[str] = None,
    detected_languages: Sequence[str] = (),
    detected_frameworks: Sequence[str] = (),
    pack_critic_rubrics: Sequence[str] = (),
) -> ManualBreadcrumbs:
  """Resolves reference breadcrumbs for an auxiliary Make gate or target name.

  Args:
    gate_name: Gate identifier such as ``"init-makefile"``,
      ``"verify-regression"``, ``"check-post-commit"``, or a canonical target.
    plugin_root: Optional plugin installation root override.
    critic_mode: Optional critic worker mode for ``verify-regression`` / ``T40``.
    detected_languages: Optional detected subproject languages for ``T15``.
    detected_frameworks: Optional detected subproject frameworks for ``T15``.
    pack_critic_rubrics: Optional active matching Scar Pack ``critic_rubric.md``
      paths anchored verbatim at ``T40``.

  Returns:
    Immutable ``ManualBreadcrumbs`` resolved against ``plugin_root``.
  """
  return resolve_target_breadcrumbs(
      gate_name,
      plugin_root=plugin_root,
      critic_mode=critic_mode,
      detected_languages=detected_languages,
      detected_frameworks=detected_frameworks,
      pack_critic_rubrics=pack_critic_rubrics,
  )


def resolve_scar_spoke_path(
    scar_id: str, *, plugin_root: Optional[str] = None
) -> Optional[str]:
  """Resolves the matching ``skills/makeflow/references/scars/<spoke>.md`` path.

  Supports short IDs (``GIT-0025``), full IDs (``SCAR-PROC-0160``), tier-scoped
  IDs (``SCAR-LOCAL-DATA-0001``), language-scoped IDs
  (``SCAR-LANG-PYTHON-SYS-0005``), and framework-scoped IDs
  (``SCAR-FW-REACT-ARCH-0001``).

  Args:
    scar_id: Raw or normalized synthetic scar identifier.
    plugin_root: Optional plugin installation root override. Defaults to
      ``PLUGIN_ROOT``.

  Returns:
    Resolved absolute path to the matching category spoke Markdown file, or
    ``None`` when ``scar_id`` is empty or maps to an unknown category.
  """
  if not isinstance(scar_id, str) or not scar_id.strip():
    return None
  cleaned = scar_id.strip().upper()
  while cleaned.startswith("SCAR-SCAR-"):
    cleaned = cleaned[5:]
  match = _SCAR_CATEGORY_RE.match(cleaned)
  if not match:
    return None
  category = match.group(1)
  rel_spoke = SCAR_SPOKE_BY_CATEGORY.get(category)
  if not rel_spoke:
    return None
  return resolve_manual_path(rel_spoke, plugin_root=plugin_root)


def all_canonical_manual_relpaths() -> Tuple[str, ...]:
  """Returns every unique plugin-relative manual path registered in this module.

  Returns:
    Sorted tuple of unique relative paths covering ``FALLBACK_PHASE_MANUAL``,
    all ``TARGET_MANUAL_SPECS`` entries, all ``POLYGLOT_GUIDE_BY_LANGUAGE``
    values, all ``FRAMEWORK_GUIDE_BY_KEY`` values, all
    ``CROSS_CUTTING_MANUAL_BY_KEY`` values, and all
    ``SCAR_SPOKE_BY_CATEGORY`` values.
  """
  paths = {FALLBACK_PHASE_MANUAL}
  for spec in TARGET_MANUAL_SPECS.values():
    paths.add(spec.primary)
    paths.update(spec.companions)
    if spec.next_after_approval:
      paths.add(spec.next_after_approval)
    if spec.subagent_companion:
      paths.add(spec.subagent_companion)
  paths.update(POLYGLOT_GUIDE_BY_LANGUAGE.values())
  paths.update(FRAMEWORK_GUIDE_BY_KEY.values())
  paths.update(CROSS_CUTTING_MANUAL_BY_KEY.values())
  paths.update(SCAR_SPOKE_BY_CATEGORY.values())
  return tuple(sorted(paths))

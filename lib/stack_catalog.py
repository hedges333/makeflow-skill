"""Live Makeflow stack catalog builder for Target 15 greenfield discovery (GH-860).

Queries live Makeflow registries (``lib/reference_manuals.py``,
``lib/scars/ontology.py``, and ``lib/packs/discovery.py``) read-only to produce
deterministic language, Layer 2 framework, and opt-in Scar Pack options for
cascading Target 15 discovery rounds without hardcoding stale lists.
"""

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from lib.packs.discovery import DiscoveredPack, discover_installed_packs
from lib.packs.manifest import PACK_LANGUAGE_ALIASES, PackValidationError
from lib.reference_manuals import (
    FRAMEWORK_GUIDE_BY_KEY,
    FRAMEWORK_PARENT_LANGUAGES,
    POLYGLOT_COMPANION_LANGUAGES,
    POLYGLOT_GUIDE_BY_LANGUAGE,
    resolve_manual_path,
    resolve_polyglot_manuals,
)
from lib.scars.ontology import VALID_SCAR_FRAMEWORKS, VALID_SCAR_LANGUAGES

PackDiscovererFn = Callable[..., Sequence[DiscoveredPack]]

_SUPPORTED_CATALOG_LANGUAGES: Tuple[str, ...] = tuple(
    sorted(lang for lang in VALID_SCAR_LANGUAGES if lang != "universal")
)
_SUPPORTED_CATALOG_LANGUAGE_SET = frozenset(_SUPPORTED_CATALOG_LANGUAGES)


def _normalize_catalog_language(raw_token: str) -> Tuple[str, bool]:
  """Normalizes one language token and reports whether it is a known catalog language.

  Args:
    raw_token: Raw language key or alias string.

  Returns:
    Tuple of ``(normalized_key, is_known)``.
  """
  cleaned = str(raw_token or "").strip().lower()
  if cleaned in _SUPPORTED_CATALOG_LANGUAGE_SET:
    return (cleaned, True)
  aliased = PACK_LANGUAGE_ALIASES.get(cleaned)
  if aliased and aliased in _SUPPORTED_CATALOG_LANGUAGE_SET:
    return (aliased, True)
  return (cleaned, False)


@dataclass(frozen=True)
class CatalogLanguage:
  """Immutable catalog entry for one supported Makeflow programming language.

  Attributes:
    id: Canonical lowercase language identifier.
    polyglot_manual: Resolved path to the language's Layer 1 polyglot manual,
      or ``None`` when no polyglot guide exists yet.
    companion_languages: Ordered tuple of companion language keys expanded
      alongside this language (for example ``("javascript",)`` for TypeScript).
  """

  id: str
  polyglot_manual: Optional[str] = None
  companion_languages: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the language catalog entry to a JSON-compatible dictionary.

    Returns:
      Dictionary containing ``id``, ``polyglot_manual``, and
      ``companion_languages``.
    """
    return {
        "id": self.id,
        "polyglot_manual": self.polyglot_manual,
        "companion_languages": list(self.companion_languages),
    }


@dataclass(frozen=True)
class CatalogFramework:
  """Immutable catalog entry for one Layer 2 framework in Makeflow's ontology.

  Attributes:
    id: Canonical lowercase framework key.
    parent_languages: Ordered tuple of parent languages that use this framework.
    framework_manual: Resolved path to the Layer 2 framework guide, or ``None``
      when no dedicated framework guide exists yet.
  """

  id: str
  parent_languages: Tuple[str, ...] = ()
  framework_manual: Optional[str] = None

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the framework catalog entry to a JSON-compatible dictionary.

    Returns:
      Dictionary containing ``id``, ``parent_languages``, and
      ``framework_manual``.
    """
    return {
        "id": self.id,
        "parent_languages": list(self.parent_languages),
        "framework_manual": self.framework_manual,
    }


@dataclass(frozen=True)
class CatalogPack:
  """Immutable catalog entry for one installed opt-in Scar Pack.

  Attributes:
    id: Canonical lowercase pack identifier.
    name: Human-readable pack display name.
    kind: Pack category (``"compliance"``, ``"application_mcp"``, or ``"domain"``).
    version: Declared SemVer pack version string.
    source: Discovery tier (``"project"``, ``"user_global"``, or ``"bundled"``).
    languages: Ordered tuple of compatible language keys declared by the pack.
    applications: Ordered tuple of application slugs declared by the pack.
    description: Concise pack description from ``pack.json``.
  """

  id: str
  name: str
  kind: str
  version: str
  source: str
  languages: Tuple[str, ...] = ()
  applications: Tuple[str, ...] = ()
  description: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the pack catalog entry to a JSON-compatible dictionary.

    Returns:
      Dictionary containing pack identity, kind, discovery tier, languages,
      applications, and description.
    """
    return {
        "id": self.id,
        "name": self.name,
        "kind": self.kind,
        "version": self.version,
        "source": self.source,
        "languages": list(self.languages),
        "applications": list(self.applications),
        "description": self.description,
    }


@dataclass(frozen=True)
class StackCatalogResult:
  """Immutable live registry catalog output for Target 15 greenfield discovery.

  Attributes:
    selected_languages: Sorted tuple of normalized filter languages passed to
      the catalog query, or empty when unfiltered.
    unknown_languages: Sorted tuple of requested language tokens not present in
      ``VALID_SCAR_LANGUAGES``.
    languages: Ordered tuple of all supported ``CatalogLanguage`` entries.
    selected_polyglot_manuals: Ordered tuple of resolved polyglot manual paths
      (including companions) for ``selected_languages``.
    frameworks: Ordered tuple of ``CatalogFramework`` entries filtered to
      ``selected_languages`` (or all frameworks when unfiltered).
    compliance_packs: Ordered tuple of compatible installed compliance packs.
    application_mcp_packs: Ordered tuple of compatible installed
      ``application_mcp`` packs.
    domain_packs: Ordered tuple of compatible installed domain packs.
  """

  selected_languages: Tuple[str, ...] = ()
  unknown_languages: Tuple[str, ...] = ()
  languages: Tuple[CatalogLanguage, ...] = ()
  selected_polyglot_manuals: Tuple[str, ...] = ()
  frameworks: Tuple[CatalogFramework, ...] = ()
  compliance_packs: Tuple[CatalogPack, ...] = ()
  application_mcp_packs: Tuple[CatalogPack, ...] = ()
  domain_packs: Tuple[CatalogPack, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the catalog result to a JSON-ready dictionary.

    Returns:
      Dictionary with live languages, filtered frameworks, resolved manuals,
      and grouped compatible Scar Packs.
    """
    return {
        "selected_languages": list(self.selected_languages),
        "unknown_languages": list(self.unknown_languages),
        "languages": [item.to_dict() for item in self.languages],
        "selected_polyglot_manuals": list(self.selected_polyglot_manuals),
        "frameworks": [item.to_dict() for item in self.frameworks],
        "compliance_packs": [pack.to_dict() for pack in self.compliance_packs],
        "application_mcp_packs": [
            pack.to_dict() for pack in self.application_mcp_packs
        ],
        "domain_packs": [pack.to_dict() for pack in self.domain_packs],
    }

  def format_text(self) -> str:
    """Formats a concise Simple English catalog summary for terminal display.

    Returns:
      Multiline string listing selected languages, available languages,
      matching frameworks, and compatible opt-in Scar Packs.
    """
    scope = (
        f"filtered by {', '.join(self.selected_languages)}"
        if self.selected_languages
        else "all supported stacks"
    )
    lines = [f"Stack catalog ({scope}):"]
    if self.unknown_languages:
      lines.append(
          f"Unknown languages: {', '.join(self.unknown_languages)}"
      )

    lang_ids = [item.id for item in self.languages]
    lines.append(
        f"Supported languages ({len(lang_ids)}): {', '.join(lang_ids)}"
    )

    if self.selected_polyglot_manuals:
      lines.append("Selected polyglot manuals:")
      for manual in self.selected_polyglot_manuals:
        lines.append(f"  - {manual}")

    if self.frameworks:
      lines.append("Frameworks:")
      for fw in self.frameworks:
        parents = ", ".join(fw.parent_languages)
        guide_tag = " [guide]" if fw.framework_manual else ""
        lines.append(f"  - {fw.id} ({parents}){guide_tag}")
    else:
      lines.append("Frameworks: (none)")

    for heading, packs in (
        ("Compliance packs", self.compliance_packs),
        ("Application/MCP packs", self.application_mcp_packs),
        ("Domain packs", self.domain_packs),
    ):
      if packs:
        lines.append(f"{heading}:")
        for pack in packs:
          lines.append(
              f"  - {pack.id} [{pack.source}]: {pack.name} v{pack.version}"
          )
      else:
        lines.append(f"{heading}: (none)")

    return "\n".join(lines)


class StackCatalogBuilder:
  """Builds live, deterministic greenfield discovery catalogs from Makeflow registries."""

  def __init__(
      self,
      *,
      repo_root: Optional[str] = None,
      plugin_root: Optional[str] = None,
      home_dir: Optional[str] = None,
      agent: Optional[str] = None,
      pack_discoverer: Optional[PackDiscovererFn] = None,
  ) -> None:
    """Initializes the catalog builder with optional path and pack overrides.

    Args:
      repo_root: Optional repository root directory for project-local packs.
      plugin_root: Optional Makeflow plugin root override for manuals and packs.
      home_dir: Optional home directory override for user-global pack discovery.
      agent: Optional active agent override for pack discovery.
      pack_discoverer: Optional callable returning installed ``DiscoveredPack``
        entries for hermetic testing.
    """
    self._repo_root = repo_root
    self._plugin_root = plugin_root
    self._home_dir = home_dir
    self._agent = agent
    self._pack_discoverer: PackDiscovererFn = (
        pack_discoverer
        if pack_discoverer is not None
        else discover_installed_packs
    )

  def build(
      self,
      languages: Optional[Iterable[str]] = None,
  ) -> StackCatalogResult:
    """Queries live Makeflow registries and returns an immutable ``StackCatalogResult``.

    Args:
      languages: Optional iterable of language names or aliases to filter
        Layer 2 frameworks and compatible Scar Packs. When ``None`` or empty,
        returns all frameworks and all installed packs.

    Returns:
      Populated ``StackCatalogResult``.

    Raises:
      TypeError: When ``languages`` is a bare ``str`` or ``bytes`` instead of
        an iterable of language strings.
    """
    if isinstance(languages, (str, bytes)):
      raise TypeError(
          "languages must be an iterable of language strings, not a bare str or bytes."
      )
    selected_set: Set[str] = set()
    unknown_set: Set[str] = set()
    if languages is not None:
      for raw in languages:
        token = str(raw or "").strip()
        if not token:
          continue
        normalized, is_known = _normalize_catalog_language(token)
        if not normalized:
          continue
        selected_set.add(normalized)
        if not is_known:
          unknown_set.add(normalized)

    selected_tuple = tuple(sorted(selected_set))
    unknown_tuple = tuple(sorted(unknown_set))
    known_selected = tuple(
        lang for lang in selected_tuple if lang in _SUPPORTED_CATALOG_LANGUAGE_SET
    )

    catalog_languages = self._build_languages()
    selected_polyglot_manuals = (
        resolve_polyglot_manuals(
            known_selected,
            plugin_root=self._plugin_root,
        )
        if known_selected
        else ()
    )
    catalog_frameworks = self._build_frameworks(selected_set)
    compliance_packs, app_mcp_packs, domain_packs = self._build_packs(
        selected_set
    )

    return StackCatalogResult(
        selected_languages=selected_tuple,
        unknown_languages=unknown_tuple,
        languages=catalog_languages,
        selected_polyglot_manuals=selected_polyglot_manuals,
        frameworks=catalog_frameworks,
        compliance_packs=compliance_packs,
        application_mcp_packs=app_mcp_packs,
        domain_packs=domain_packs,
    )

  def _build_languages(self) -> Tuple[CatalogLanguage, ...]:
    """Builds sorted catalog entries for all supported Makeflow languages."""
    items: List[CatalogLanguage] = []
    for lang in _SUPPORTED_CATALOG_LANGUAGES:
      rel_manual = POLYGLOT_GUIDE_BY_LANGUAGE.get(lang)
      resolved_manual = (
          resolve_manual_path(rel_manual, plugin_root=self._plugin_root)
          if rel_manual
          else None
      )
      companions = POLYGLOT_COMPANION_LANGUAGES.get(lang, ())
      items.append(
          CatalogLanguage(
              id=lang,
              polyglot_manual=resolved_manual,
              companion_languages=tuple(companions),
          )
      )
    return tuple(items)

  def _build_frameworks(
      self,
      selected_languages: Set[str],
  ) -> Tuple[CatalogFramework, ...]:
    """Builds sorted Layer 2 framework entries filtered to ``selected_languages``."""
    items: List[CatalogFramework] = []
    for fw in sorted(VALID_SCAR_FRAMEWORKS):
      parents = tuple(FRAMEWORK_PARENT_LANGUAGES.get(fw, ()))
      if selected_languages and not (set(parents) & selected_languages):
        continue
      rel_guide = FRAMEWORK_GUIDE_BY_KEY.get(fw)
      resolved_guide = (
          resolve_manual_path(rel_guide, plugin_root=self._plugin_root)
          if rel_guide
          else None
      )
      items.append(
          CatalogFramework(
              id=fw,
              parent_languages=parents,
              framework_manual=resolved_guide,
          )
      )
    return tuple(items)

  def _build_packs(
      self,
      selected_languages: Set[str],
  ) -> Tuple[
      Tuple[CatalogPack, ...],
      Tuple[CatalogPack, ...],
      Tuple[CatalogPack, ...],
  ]:
    """Discovers installed Scar Packs and filters them by compatibility."""
    try:
      installed = self._pack_discoverer(
          workspace_dir=self._repo_root,
          agent=self._agent,
          home_dir=self._home_dir,
          plugin_root=self._plugin_root,
      )
    except (PackValidationError, OSError):
      return ((), (), ())

    compliance: List[CatalogPack] = []
    app_mcp: List[CatalogPack] = []
    domain: List[CatalogPack] = []

    for pack in installed:
      manifest = pack.manifest
      if selected_languages and not self._is_pack_compatible(
          manifest.kind, manifest.languages, selected_languages
      ):
        continue
      entry = CatalogPack(
          id=manifest.id,
          name=manifest.name,
          kind=manifest.kind,
          version=manifest.version,
          source=pack.source,
          languages=tuple(manifest.languages),
          applications=tuple(manifest.applications),
          description=manifest.description,
      )
      if manifest.kind == "compliance":
        compliance.append(entry)
      elif manifest.kind == "application_mcp":
        app_mcp.append(entry)
      else:
        domain.append(entry)

    compliance.sort(key=lambda item: item.id)
    app_mcp.sort(key=lambda item: item.id)
    domain.sort(key=lambda item: item.id)
    return (tuple(compliance), tuple(app_mcp), tuple(domain))

  @staticmethod
  def _is_pack_compatible(
      kind: str,
      pack_languages: Sequence[str],
      selected_languages: Set[str],
  ) -> bool:
    """Returns True when a pack applies to ``selected_languages`` or ``universal``."""
    lang_set = set(pack_languages)
    if "universal" in lang_set:
      return True
    if kind == "application_mcp" and not lang_set:
      return True
    return bool(lang_set & selected_languages)


def build_stack_catalog(
    languages: Optional[Iterable[str]] = None,
    *,
    repo_root: Optional[str] = None,
    plugin_root: Optional[str] = None,
    home_dir: Optional[str] = None,
    agent: Optional[str] = None,
    pack_discoverer: Optional[PackDiscovererFn] = None,
) -> StackCatalogResult:
  """Convenience facade running ``StackCatalogBuilder(...).build(languages)``.

  Args:
    languages: Optional iterable of language keys or aliases to filter options.
    repo_root: Optional repository root directory for project-local packs.
    plugin_root: Optional Makeflow plugin root override for manuals and packs.
    home_dir: Optional home directory override for user-global pack discovery.
    agent: Optional active agent override for pack discovery.
    pack_discoverer: Optional callable returning installed ``DiscoveredPack``
      entries for hermetic testing.

  Returns:
    Populated ``StackCatalogResult``.

  Raises:
    TypeError: When ``languages`` is a bare ``str`` or ``bytes`` instead of an
      iterable of language strings.
  """
  return StackCatalogBuilder(
      repo_root=repo_root,
      plugin_root=plugin_root,
      home_dir=home_dir,
      agent=agent,
      pack_discoverer=pack_discoverer,
  ).build(languages)

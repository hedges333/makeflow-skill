"""Registry and auto-resolution factory for ``IssueTrackerProvider`` subclasses (GH-314).

Maps provider names to tracker constructors, resolves ``"auto"`` mode cleanly
from the active Git forge provider, and provides disjoint ``TicketIdScheme``
canonicalization and branch parsing across all registered trackers.
"""

from typing import Any, Dict, List, Mapping, Optional, Tuple, Type

from lib.trackers.base import IssueTrackerProvider, TicketIdScheme
from lib.trackers.github import GITHUB_ID_SCHEME, GitHubTrackerProvider
from lib.trackers.gitlab import GITLAB_ID_SCHEME, GitLabTrackerProvider
from lib.trackers.local import LOCAL_ID_SCHEME, LocalTicketTrackerProvider
from lib.trackers.openproject import (
    OPENPROJECT_ID_SCHEME,
    OpenProjectTrackerProvider,
)


class TrackerRegistry:
  """Registry mapping issue tracker names to ``IssueTrackerProvider`` classes."""

  def __init__(self) -> None:
    """Initializes the registry with built-in GitHub, GitLab, OpenProject, and Local trackers."""
    self._providers: Dict[str, Type[IssueTrackerProvider]] = {}
    self.register("github", GitHubTrackerProvider)
    self.register("gitlab", GitLabTrackerProvider)
    self.register("openproject", OpenProjectTrackerProvider)
    self.register("local", LocalTicketTrackerProvider)

  def register(
      self,
      name: str,
      provider_cls: Type[IssueTrackerProvider],
  ) -> None:
    """Registers an ``IssueTrackerProvider`` subclass under ``name``.

    Args:
      name: Lowercase canonical tracker provider name (for example ``jira``).
      provider_cls: Concrete subclass of ``IssueTrackerProvider``.

    Raises:
      ValueError: If ``name`` is empty, ``"auto"``, or collides with an
        existing registered tracker's ``TicketIdScheme.prefix``.
      TypeError: If ``provider_cls`` is not an ``IssueTrackerProvider`` subclass.
    """
    clean_name = (name or "").strip().lower()
    if not clean_name or clean_name == "auto":
      raise ValueError("Tracker provider name must be a non-empty name other than 'auto'.")
    if not (
        isinstance(provider_cls, type)
        and issubclass(provider_cls, IssueTrackerProvider)
    ):
      raise TypeError(
          "provider_cls must be a subclass of IssueTrackerProvider."
      )
    new_scheme = getattr(provider_cls, "id_scheme", None)
    new_prefix = (
        new_scheme.prefix.strip().upper()
        if isinstance(new_scheme, TicketIdScheme) and new_scheme.prefix
        else ""
    )
    if new_prefix:
      for existing_name, existing_cls in self._providers.items():
        if existing_name == clean_name:
          continue
        existing_scheme = getattr(existing_cls, "id_scheme", None)
        existing_prefix = (
            existing_scheme.prefix.strip().upper()
            if isinstance(existing_scheme, TicketIdScheme)
            and existing_scheme.prefix
            else ""
        )
        if existing_prefix and existing_prefix == new_prefix:
          raise ValueError(
              f"Tracker '{clean_name}' prefix '{new_prefix}' collides with "
              f"registered tracker '{existing_name}'."
          )
    self._providers[clean_name] = provider_cls

  def unregister(self, name: str) -> bool:
    """Removes a registered tracker provider by name if present.

    Args:
      name: Registered provider name to remove.

    Returns:
      True when an existing registration was removed, otherwise False.
    """
    clean_name = (name or "").strip().lower()
    return self._providers.pop(clean_name, None) is not None

  def get(self, name: str) -> Optional[Type[IssueTrackerProvider]]:
    """Returns the registered provider class for ``name``, or None.

    Args:
      name: Tracker provider name.

    Returns:
      Registered ``IssueTrackerProvider`` subclass, or None if absent.
    """
    clean_name = (name or "").strip().lower()
    return self._providers.get(clean_name)

  def list_providers(self) -> Tuple[str, ...]:
    """Returns registered tracker provider names in registration order.

    Returns:
      Tuple of registered lowercase provider names.
    """
    return tuple(self._providers.keys())

  def iter_schemes(self) -> Tuple[TicketIdScheme, ...]:
    """Returns ``TicketIdScheme`` instances for all registered tracker classes.

    Orders explicit-prefix schemes before bare-digit fallback schemes so
    custom tracker prefixes never collide with GitHub bare integer matching
    (SCAR-DATA-0007).

    Returns:
      Ordered tuple of registered ``TicketIdScheme`` objects.
    """
    explicit: List[TicketIdScheme] = []
    fallback: List[TicketIdScheme] = []
    for cls in self._providers.values():
      scheme = getattr(cls, "id_scheme", None)
      if not isinstance(scheme, TicketIdScheme):
        continue
      if scheme.accepts_bare_digits:
        fallback.append(scheme)
      else:
        explicit.append(scheme)
    return tuple(explicit + fallback)

  def resolve(
      self,
      repo_root: str = ".",
      config: Optional[Mapping[str, Any]] = None,
      forge_provider: Optional[str] = None,
      lock_dir: Optional[str] = None,
  ) -> IssueTrackerProvider:
    """Resolves and instantiates the active ``IssueTrackerProvider``.

    When ``tracker.provider`` is ``"auto"``, resolves ``"github"`` (or a
    same-named registered tracker) when ``forge_provider`` matches, and falls
    back to ``"local"`` for ``"pure_git"`` or unknown forge providers.

    Args:
      repo_root: Git repository root directory.
      config: Optional full workflow config or ``tracker`` config dict.
      forge_provider: Optional resolved forge provider name (for example
        ``"github"`` or ``"pure_git"``).
      lock_dir: Optional workspace mutex lock directory override.

    Returns:
      Instantiated ``IssueTrackerProvider`` for the workspace.

    Raises:
      ValueError: When an explicit ``tracker.provider`` is not registered.
    """
    tracker_cfg: Dict[str, Any] = {}
    if isinstance(config, Mapping):
      nested = config.get("tracker")
      if isinstance(nested, Mapping):
        tracker_cfg = dict(nested)
      elif "provider" in config:
        tracker_cfg = dict(config)

    raw_provider = str(tracker_cfg.get("provider") or "auto").strip().lower()
    if not raw_provider or raw_provider == "auto":
      forge_key = (forge_provider or "").strip().lower()
      if forge_key and forge_key != "pure_git" and forge_key in self._providers:
        selected = forge_key
      else:
        selected = "local"
    else:
      selected = raw_provider

    provider_cls = self._providers.get(selected)
    if provider_cls is None:
      known = ", ".join(self.list_providers())
      raise ValueError(
          f"Unknown issue tracker provider '{selected}'. Registered providers: {known}."
      )
    return provider_cls(
        repo_root=repo_root, config=tracker_cfg, lock_dir=lock_dir
    )

  def resolve_scheme_for_ticket(
      self,
      ticket_id: str,
      provider_name: Optional[str] = None,
  ) -> Optional[TicketIdScheme]:
    """Resolves the ``TicketIdScheme`` matching ``provider_name`` or ``ticket_id``.

    Args:
      ticket_id: Raw or canonical ticket identifier string.
      provider_name: Optional explicit provider name hint (for example from
        ``10_ticket.json`` ``source``).

    Returns:
      Matching ``TicketIdScheme``, or None when no scheme matches.
    """
    if provider_name:
      cls = self.get(provider_name)
      if cls is not None and isinstance(getattr(cls, "id_scheme", None), TicketIdScheme):
        return cls.id_scheme
    for scheme in self.iter_schemes():
      if scheme.matches(ticket_id):
        return scheme
    return None

  def canonicalize_ticket_id(self, value: Any) -> str:
    """Canonicalizes ``value`` using registered ``TicketIdScheme`` definitions.

    Preserves non-empty unregistered identifiers trimmed verbatim (for example
    ``PROJ-123`` when no custom ``PROJ-`` tracker is registered).

    Args:
      value: Raw ticket identifier scalar (str, int, bool, or None).

    Returns:
      Canonical ticket identifier string, or ``""`` for None, bool, or empty input.
    """
    if value is None or isinstance(value, bool):
      return ""
    raw = str(value).strip()
    if not raw:
      return ""
    for scheme in self.iter_schemes():
      canonical = scheme.canonicalize(raw)
      if canonical is not None:
        return canonical
    return raw

  def parse_ticket_from_branch(self, branch_name: str) -> Optional[str]:
    """Extracts a canonical ticket ID from ``branch_name`` across registered schemes.

    Checks schemes with explicit ``branch_prefix`` before bare-digit schemes so
    ``feat/local-5-foo`` or ``feat/proj-42-foo`` never mis-parses as GitHub.

    Args:
      branch_name: Active Git branch name.

    Returns:
      Canonical ticket identifier string, or None when unmatched.
    """
    clean = (branch_name or "").strip()
    if not clean:
      return None
    schemes = self.iter_schemes()
    prefixed = [s for s in schemes if s.branch_prefix]
    unprefixed = [s for s in schemes if not s.branch_prefix]
    for scheme in prefixed + unprefixed:
      ticket_id = scheme.parse_branch_ticket_id(clean)
      if ticket_id:
        return ticket_id
    return None

  def parse_slug_from_branch(self, branch_name: str) -> Optional[str]:
    """Extracts the descriptive slug from ``branch_name`` across registered schemes.

    Args:
      branch_name: Active Git branch name.

    Returns:
      Raw slug substring after the ticket segment, or None when unmatched.
    """
    clean = (branch_name or "").strip()
    if not clean:
      return None
    schemes = self.iter_schemes()
    prefixed = [s for s in schemes if s.branch_prefix]
    unprefixed = [s for s in schemes if not s.branch_prefix]
    for scheme in prefixed + unprefixed:
      slug = scheme.parse_branch_slug(clean)
      if slug is not None:
        return slug
    return None


DEFAULT_TRACKER_REGISTRY = TrackerRegistry()


def register_tracker_provider(
    name: str, provider_cls: Type[IssueTrackerProvider]
) -> None:
  """Registers an ``IssueTrackerProvider`` subclass in the default registry.

  Args:
    name: Canonical lowercase provider name.
    provider_cls: Concrete ``IssueTrackerProvider`` subclass.
  """
  DEFAULT_TRACKER_REGISTRY.register(name, provider_cls)


def unregister_tracker_provider(name: str) -> bool:
  """Unregisters a tracker provider from the default registry.

  Args:
    name: Registered provider name to remove.

  Returns:
    True when an existing registration was removed, otherwise False.
  """
  return DEFAULT_TRACKER_REGISTRY.unregister(name)


def get_tracker_provider_class(
    name: str,
) -> Optional[Type[IssueTrackerProvider]]:
  """Looks up a tracker provider class in the default registry.

  Args:
    name: Registered provider name.

  Returns:
    Registered ``IssueTrackerProvider`` subclass, or None.
  """
  return DEFAULT_TRACKER_REGISTRY.get(name)


def list_tracker_providers() -> Tuple[str, ...]:
  """Lists all registered tracker provider names in the default registry.

  Returns:
    Tuple of registered provider names.
  """
  return DEFAULT_TRACKER_REGISTRY.list_providers()


def resolve_tracker_provider(
    repo_root: str = ".",
    config: Optional[Mapping[str, Any]] = None,
    forge_provider: Optional[str] = None,
    lock_dir: Optional[str] = None,
) -> IssueTrackerProvider:
  """Resolves the active ``IssueTrackerProvider`` from the default registry.

  Args:
    repo_root: Git repository root directory.
    config: Optional full workflow config or ``tracker`` config dict.
    forge_provider: Optional resolved forge provider name.
    lock_dir: Optional workspace mutex lock directory override.

  Returns:
    Instantiated ``IssueTrackerProvider``.
  """
  return DEFAULT_TRACKER_REGISTRY.resolve(
      repo_root=repo_root,
      config=config,
      forge_provider=forge_provider,
      lock_dir=lock_dir,
  )


def resolve_ticket_id_scheme(
    ticket_id: str,
    provider_name: Optional[str] = None,
) -> Optional[TicketIdScheme]:
  """Resolves a ``TicketIdScheme`` from the default registry.

  Args:
    ticket_id: Raw or canonical ticket identifier string.
    provider_name: Optional explicit provider name hint.

  Returns:
    Matching ``TicketIdScheme`` or None.
  """
  return DEFAULT_TRACKER_REGISTRY.resolve_scheme_for_ticket(
      ticket_id=ticket_id, provider_name=provider_name
  )


def canonicalize_registered_ticket_id(value: Any) -> str:
  """Canonicalizes a ticket ID using the default tracker registry.

  Args:
    value: Raw ticket identifier scalar.

  Returns:
    Canonical ticket ID string, or ``""`` when empty/invalid.
  """
  return DEFAULT_TRACKER_REGISTRY.canonicalize_ticket_id(value)


def parse_ticket_from_branch(branch_name: str) -> Optional[str]:
  """Parses a canonical ticket ID from ``branch_name`` via the default registry.

  Args:
    branch_name: Active Git branch name.

  Returns:
    Canonical ticket ID string, or None when unmatched.
  """
  return DEFAULT_TRACKER_REGISTRY.parse_ticket_from_branch(branch_name)


def parse_slug_from_branch(branch_name: str) -> Optional[str]:
  """Parses a branch slug after the ticket ID via the default registry.

  Args:
    branch_name: Active Git branch name.

  Returns:
    Slug substring, or None when unmatched.
  """
  return DEFAULT_TRACKER_REGISTRY.parse_slug_from_branch(branch_name)


__all__ = [
    "DEFAULT_TRACKER_REGISTRY",
    "GITHUB_ID_SCHEME",
    "GITLAB_ID_SCHEME",
    "LOCAL_ID_SCHEME",
    "OPENPROJECT_ID_SCHEME",
    "TrackerRegistry",
    "canonicalize_registered_ticket_id",
    "get_tracker_provider_class",
    "list_tracker_providers",
    "parse_slug_from_branch",
    "parse_ticket_from_branch",
    "register_tracker_provider",
    "resolve_ticket_id_scheme",
    "resolve_tracker_provider",
    "unregister_tracker_provider",
]

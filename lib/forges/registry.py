"""Registry and auto-detection factory for ``GitForgeProvider`` subclasses (GH-314).

Maps forge names to provider constructors, resolves ``"auto"`` mode via
registered providers' ``detect()`` hooks with ``PureGitForgeProvider`` as the
safe fallback, and aggregates declarative Target 75 merge CLI patterns.
"""

from typing import Any, Dict, List, Mapping, Optional, Tuple, Type

from lib.forges.base import GitForgeProvider, MergeCliPattern
from lib.forges.github import GitHubForgeProvider
from lib.forges.gitlab import GitLabForgeProvider
from lib.forges.pure_git import PureGitForgeProvider


class ForgeRegistry:
  """Registry mapping hosted Git forge names to ``GitForgeProvider`` classes."""

  def __init__(self) -> None:
    """Initializes the registry with built-in GitHub, GitLab, and Pure Git forges."""
    self._providers: Dict[str, Type[GitForgeProvider]] = {}
    self.register("github", GitHubForgeProvider)
    self.register("gitlab", GitLabForgeProvider)
    self.register("pure_git", PureGitForgeProvider)

  def register(
      self,
      name: str,
      provider_cls: Type[GitForgeProvider],
  ) -> None:
    """Registers a ``GitForgeProvider`` subclass under ``name``.

    Args:
      name: Lowercase canonical forge provider name (for example ``gitlab``).
      provider_cls: Concrete subclass of ``GitForgeProvider``.

    Raises:
      ValueError: If ``name`` is empty or ``"auto"``.
      TypeError: If ``provider_cls`` is not a ``GitForgeProvider`` subclass.
    """
    clean_name = (name or "").strip().lower()
    if not clean_name or clean_name == "auto":
      raise ValueError(
          "Forge provider name must be a non-empty name other than 'auto'."
      )
    if not (
        isinstance(provider_cls, type)
        and issubclass(provider_cls, GitForgeProvider)
    ):
      raise TypeError("provider_cls must be a subclass of GitForgeProvider.")
    self._providers[clean_name] = provider_cls

  def unregister(self, name: str) -> bool:
    """Removes a registered forge provider by name if present.

    Args:
      name: Registered provider name to remove.

    Returns:
      True when an existing registration was removed, otherwise False.
    """
    clean_name = (name or "").strip().lower()
    return self._providers.pop(clean_name, None) is not None

  def get(self, name: str) -> Optional[Type[GitForgeProvider]]:
    """Returns the registered forge provider class for ``name``, or None.

    Args:
      name: Forge provider name.

    Returns:
      Registered ``GitForgeProvider`` subclass, or None if absent.
    """
    clean_name = (name or "").strip().lower()
    return self._providers.get(clean_name)

  def list_providers(self) -> Tuple[str, ...]:
    """Returns registered forge provider names in registration order.

    Returns:
      Tuple of registered lowercase provider names.
    """
    return tuple(self._providers.keys())

  def resolve(
      self,
      repo_root: str = ".",
      config: Optional[Mapping[str, Any]] = None,
      explicit_provider: Optional[str] = None,
  ) -> GitForgeProvider:
    """Resolves and instantiates the active ``GitForgeProvider``.

    When ``forge.provider`` is ``"auto"``, probes each non-``pure_git``
    registered provider's ``detect(repo_root)`` hook in order and falls back
    safely to ``PureGitForgeProvider``.

    Args:
      repo_root: Git repository root directory path.
      config: Optional full workflow config or ``forge`` config dictionary.
      explicit_provider: Optional explicit provider name override.

    Returns:
      Instantiated ``GitForgeProvider`` for the workspace.

    Raises:
      ValueError: When an explicit forge provider name is not registered.
    """
    forge_cfg: Dict[str, Any] = {}
    if isinstance(config, Mapping):
      nested = config.get("forge")
      if isinstance(nested, Mapping):
        forge_cfg = dict(nested)
      elif "provider" in config:
        forge_cfg = dict(config)

    raw_provider = (
        explicit_provider
        if explicit_provider is not None and str(explicit_provider).strip()
        else str(forge_cfg.get("provider") or "auto")
    )
    selected = raw_provider.strip().lower() or "auto"

    if selected != "auto":
      provider_cls = self._providers.get(selected)
      if provider_cls is None:
        known = ", ".join(self.list_providers())
        raise ValueError(
            f"Unknown Git forge provider '{selected}'. Registered providers: {known}."
        )
      return provider_cls(repo_root=repo_root, config=forge_cfg)

    for name, provider_cls in self._providers.items():
      if name == "pure_git":
        continue
      if provider_cls.detect(repo_root):
        return provider_cls(repo_root=repo_root, config=forge_cfg)

    fallback_cls = self._providers.get("pure_git", PureGitForgeProvider)
    return fallback_cls(repo_root=repo_root, config=forge_cfg)

  def detect_from_remote_url(self, remote_url: str) -> str:
    """Detects a registered forge provider name offline from a remote URL.

    Checks registered hosted forge providers' ``matches_remote_url`` hooks
    without running network CLI commands, falling back to ``"pure_git"``.

    Args:
      remote_url: Raw Git ``origin`` remote URL string.

    Returns:
      Matched lowercase forge provider name, or ``"pure_git"`` when unmatched.
    """
    clean_url = (remote_url or "").strip()
    if not clean_url:
      return "pure_git"
    for name, provider_cls in self._providers.items():
      if name == "pure_git":
        continue
      if provider_cls.matches_remote_url(clean_url):
        return name
    return "pure_git"

  def iter_gated_merge_cli_commands(self) -> Tuple[MergeCliPattern, ...]:
    """Collects Target 75 gated merge CLI patterns from all registered forges.

    Returns:
      Deduplicated tuple of ``MergeCliPattern`` entries in registration order.
    """
    patterns: List[MergeCliPattern] = []
    seen = set()
    for provider_cls in self._providers.values():
      caps = getattr(provider_cls, "capabilities", None)
      if caps is None:
        continue
      for pat in caps.iter_merge_patterns():
        key = (pat.executable, pat.subcommand_tokens)
        if key not in seen:
          seen.add(key)
          patterns.append(pat)
    return tuple(patterns)


DEFAULT_FORGE_REGISTRY = ForgeRegistry()


def register_forge_provider(
    name: str, provider_cls: Type[GitForgeProvider]
) -> None:
  """Registers a ``GitForgeProvider`` subclass in the default registry.

  Args:
    name: Canonical lowercase forge provider name.
    provider_cls: Concrete ``GitForgeProvider`` subclass.
  """
  DEFAULT_FORGE_REGISTRY.register(name, provider_cls)


def unregister_forge_provider(name: str) -> bool:
  """Unregisters a forge provider from the default registry.

  Args:
    name: Registered forge provider name to remove.

  Returns:
    True when an existing registration was removed, otherwise False.
  """
  return DEFAULT_FORGE_REGISTRY.unregister(name)


def get_forge_provider_class(
    name: str,
) -> Optional[Type[GitForgeProvider]]:
  """Looks up a forge provider class in the default registry.

  Args:
    name: Registered forge provider name.

  Returns:
    Registered ``GitForgeProvider`` subclass, or None.
  """
  return DEFAULT_FORGE_REGISTRY.get(name)


def list_forge_providers() -> Tuple[str, ...]:
  """Lists all registered forge provider names in the default registry.

  Returns:
    Tuple of registered forge provider names.
  """
  return DEFAULT_FORGE_REGISTRY.list_providers()


def resolve_forge_provider(
    repo_root: str = ".",
    config: Optional[Mapping[str, Any]] = None,
    explicit_provider: Optional[str] = None,
) -> GitForgeProvider:
  """Resolves the active ``GitForgeProvider`` from the default registry.

  Args:
    repo_root: Git repository root directory path.
    config: Optional full workflow config or ``forge`` config dictionary.
    explicit_provider: Optional explicit forge provider name override.

  Returns:
    Instantiated ``GitForgeProvider``.
  """
  return DEFAULT_FORGE_REGISTRY.resolve(
      repo_root=repo_root,
      config=config,
      explicit_provider=explicit_provider,
  )


def detect_forge_from_remote_url(remote_url: str) -> str:
  """Detects a registered forge provider name offline from ``remote_url``.

  Args:
    remote_url: Raw Git ``origin`` remote URL string.

  Returns:
    Matched lowercase forge provider name, or ``"pure_git"`` when unmatched.
  """
  return DEFAULT_FORGE_REGISTRY.detect_from_remote_url(remote_url)


def iter_gated_merge_cli_commands() -> Tuple[MergeCliPattern, ...]:
  """Returns all Target 75 gated merge CLI patterns from the default registry.

  Returns:
    Tuple of ``MergeCliPattern`` entries declared by registered forges.
  """
  return DEFAULT_FORGE_REGISTRY.iter_gated_merge_cli_commands()


__all__ = [
    "DEFAULT_FORGE_REGISTRY",
    "ForgeRegistry",
    "detect_forge_from_remote_url",
    "get_forge_provider_class",
    "iter_gated_merge_cli_commands",
    "list_forge_providers",
    "register_forge_provider",
    "resolve_forge_provider",
    "unregister_forge_provider",
]

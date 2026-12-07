"""Pluggable hosted Git forge provider package (GH-314).

Facade re-exporting ``MergeCliPattern``, ``ForgeCapabilities``,
``GitForgeProvider``, built-in GitHub and Pure Git reference subclasses, and
the default forge registry API.
"""

from lib.forges.base import (
    ForgeCapabilities,
    GitForgeProvider,
    MergeCliPattern,
)
from lib.forges.github import (
    GITHUB_MERGE_CLI_PATTERN,
    BranchProtectionPolicy,
    GitHubForgeProvider,
    PrReviewSummary,
)
from lib.forges.pure_git import PureGitForgeProvider
from lib.forges.registry import (
    DEFAULT_FORGE_REGISTRY,
    ForgeRegistry,
    detect_forge_from_remote_url,
    get_forge_provider_class,
    iter_gated_merge_cli_commands,
    list_forge_providers,
    register_forge_provider,
    resolve_forge_provider,
    unregister_forge_provider,
)

__all__ = [
    "BranchProtectionPolicy",
    "DEFAULT_FORGE_REGISTRY",
    "ForgeCapabilities",
    "ForgeRegistry",
    "GITHUB_MERGE_CLI_PATTERN",
    "GitForgeProvider",
    "GitHubForgeProvider",
    "MergeCliPattern",
    "PrReviewSummary",
    "PureGitForgeProvider",
    "detect_forge_from_remote_url",
    "get_forge_provider_class",
    "iter_gated_merge_cli_commands",
    "list_forge_providers",
    "register_forge_provider",
    "resolve_forge_provider",
    "unregister_forge_provider",
]

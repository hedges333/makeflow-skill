"""Pluggable issue tracker provider package (GH-314).

Facade re-exporting immutable passive ticket models, ``TicketIdScheme``,
``IssueTrackerProvider``, built-in GitHub and Local reference subclasses,
and the default tracker registry API.
"""

from lib.trackers.base import (
    IssueTrackerProvider,
    TicketDetail,
    TicketIdScheme,
    TicketSummary,
)
from lib.trackers.github import GITHUB_ID_SCHEME, GitHubTrackerProvider
from lib.trackers.gitlab import GITLAB_ID_SCHEME, GitLabTrackerProvider
from lib.trackers.local import LOCAL_ID_SCHEME, LocalTicketTrackerProvider
from lib.trackers.registry import (
    DEFAULT_TRACKER_REGISTRY,
    TrackerRegistry,
    canonicalize_registered_ticket_id,
    get_tracker_provider_class,
    list_tracker_providers,
    parse_slug_from_branch,
    parse_ticket_from_branch,
    register_tracker_provider,
    resolve_ticket_id_scheme,
    resolve_tracker_provider,
    unregister_tracker_provider,
)

__all__ = [
    "DEFAULT_TRACKER_REGISTRY",
    "GITHUB_ID_SCHEME",
    "GITLAB_ID_SCHEME",
    "GitHubTrackerProvider",
    "GitLabTrackerProvider",
    "IssueTrackerProvider",
    "LOCAL_ID_SCHEME",
    "LocalTicketTrackerProvider",
    "TicketDetail",
    "TicketIdScheme",
    "TicketSummary",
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

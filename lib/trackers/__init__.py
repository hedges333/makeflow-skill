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
from lib.trackers.http_client import (
    HttpApiResponse,
    TrackerHttpClient,
    build_tracker_api_url,
    redact_secret,
)
from lib.trackers.local import LOCAL_ID_SCHEME, LocalTicketTrackerProvider
from lib.trackers.openproject import (
    OPENPROJECT_ID_SCHEME,
    OpenProjectTrackerProvider,
)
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
    "HttpApiResponse",
    "IssueTrackerProvider",
    "LOCAL_ID_SCHEME",
    "LocalTicketTrackerProvider",
    "OPENPROJECT_ID_SCHEME",
    "OpenProjectTrackerProvider",
    "TicketDetail",
    "TicketIdScheme",
    "TicketSummary",
    "TrackerHttpClient",
    "TrackerRegistry",
    "build_tracker_api_url",
    "canonicalize_registered_ticket_id",
    "get_tracker_provider_class",
    "list_tracker_providers",
    "parse_slug_from_branch",
    "parse_ticket_from_branch",
    "redact_secret",
    "register_tracker_provider",
    "resolve_ticket_id_scheme",
    "resolve_tracker_provider",
    "unregister_tracker_provider",
]

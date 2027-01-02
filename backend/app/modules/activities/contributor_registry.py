"""Process-local registry for installed activity package contributors."""

import core.logger as core_logger
import modules.activities.contributors as activities_contributors

logger = core_logger.get_logger(__name__)

_activity_ingestion: dict[str, activities_contributors.ActivityIngestionContributor] = {}
_file_ingestion: dict[str, activities_contributors.FileIngestionContributor] = {}
_profile_activity: dict[str, activities_contributors.ProfileActivityContributor] = {}
_profile_global: dict[str, activities_contributors.ProfileGlobalContributor] = {}
_thumbnail_url_resolver: activities_contributors.ThumbnailUrlResolver | None = None
_gps_activity_ids_resolver: activities_contributors.GpsActivityIdsResolver | None = None
_parsed_gps_checker: activities_contributors.ParsedGpsChecker | None = None
_warned_missing_gps_activity_ids_resolver = False
_warned_missing_parsed_gps_checker = False


def register_activity_ingestion(contributor: activities_contributors.ActivityIngestionContributor) -> None:
    """Register or replace an activity-ingestion contributor by key.

    Args:
        contributor: The contributor to register.
    """
    _activity_ingestion[contributor.key] = contributor


def register_file_ingestion(contributor: activities_contributors.FileIngestionContributor) -> None:
    """Register or replace a file-ingestion contributor by key.

    Args:
        contributor: The contributor to register.
    """
    _file_ingestion[contributor.key] = contributor


def register_profile_activity(contributor: activities_contributors.ProfileActivityContributor) -> None:
    """Register or replace an activity-scoped profile contributor by key.

    Args:
        contributor: The contributor to register.
    """
    _profile_activity[contributor.key] = contributor


def register_profile_global(contributor: activities_contributors.ProfileGlobalContributor) -> None:
    """Register or replace a global profile contributor by key.

    Args:
        contributor: The contributor to register.
    """
    _profile_global[contributor.key] = contributor


def activity_ingestion_contributors() -> tuple[activities_contributors.ActivityIngestionContributor, ...]:
    """Return activity-ingestion contributors in registration order.

    Returns:
        Activity-ingestion contributors in registration order.
    """
    return tuple(_activity_ingestion.values())


def file_ingestion_contributors() -> tuple[activities_contributors.FileIngestionContributor, ...]:
    """Return file-ingestion contributors in registration order.

    Returns:
        File-ingestion contributors in registration order.
    """
    return tuple(_file_ingestion.values())


def profile_activity_contributors() -> tuple[activities_contributors.ProfileActivityContributor, ...]:
    """Return activity-scoped profile contributors in registration order.

    Returns:
        Activity-scoped profile contributors in registration order.
    """
    return tuple(_profile_activity.values())


def profile_global_contributors() -> tuple[activities_contributors.ProfileGlobalContributor, ...]:
    """Return global profile contributors in registration order.

    Returns:
        Global profile contributors in registration order.
    """
    return tuple(_profile_global.values())


def get_activity_ingestion_contributor(
    key: str,
) -> activities_contributors.ActivityIngestionContributor | None:
    """Return the activity-ingestion contributor registered for a key.

    Args:
        key: The contributor key.

    Returns:
        The contributor, or None when none is registered.
    """
    return _activity_ingestion.get(key)


def get_file_ingestion_contributor(key: str) -> activities_contributors.FileIngestionContributor | None:
    """Return the file-ingestion contributor registered for a key.

    Args:
        key: The contributor key.

    Returns:
        The contributor, or None when none is registered.
    """
    return _file_ingestion.get(key)


def register_thumbnail_url_resolver(resolver: activities_contributors.ThumbnailUrlResolver) -> None:
    """Install the resolver that turns a stored thumbnail key into a servable URL.

    Args:
        resolver: Callable resolving a stored key and activity ID to a URL.
    """
    global _thumbnail_url_resolver
    _thumbnail_url_resolver = resolver


def resolve_thumbnail_url(key: str | None, activity_id: int) -> str | None:
    """Return the servable URL for an activity's stored thumbnail key.

    The seam that keeps the root ``activity`` package from importing
    ``activity_thumbnail``. Returning an activity to a client has to turn the
    stored key into a URL, but the thumbnail subsystem derives its work *from* the activity
    row, so the root cannot import it without a cycle. The root states the
    question; whichever package can answer it registers itself at composition
    time.

    Args:
        key: The stored thumbnail key, or ``None``.
        activity_id: The owning activity, bound into the signed URL.

    Returns:
        The servable URL, or ``None`` when there is no key or no installed
        thumbnail subsystem to address it.
    """
    if _thumbnail_url_resolver is None:
        return None
    return _thumbnail_url_resolver(key, activity_id)


def register_gps_activity_resolvers(
    stored_resolver: activities_contributors.GpsActivityIdsResolver,
    parsed_checker: activities_contributors.ParsedGpsChecker,
) -> None:
    """Install resolvers that detect valid GPS streams without inverting package deps."""
    global _gps_activity_ids_resolver, _parsed_gps_checker
    global _warned_missing_gps_activity_ids_resolver, _warned_missing_parsed_gps_checker
    _gps_activity_ids_resolver = stored_resolver
    _parsed_gps_checker = parsed_checker
    _warned_missing_gps_activity_ids_resolver = False
    _warned_missing_parsed_gps_checker = False


def stored_activities_with_gps(activity_ids: list[int], db) -> set[int]:
    """Return which stored activity IDs carry valid GPS waypoints."""
    global _warned_missing_gps_activity_ids_resolver
    if not activity_ids:
        return set()
    if _gps_activity_ids_resolver is None:
        if not _warned_missing_gps_activity_ids_resolver:
            logger.warning(
                "GpsActivityIdsResolver is not registered; falling back to empty set for GPS detection"
            )
            _warned_missing_gps_activity_ids_resolver = True
        return set()
    return _gps_activity_ids_resolver(activity_ids, db)


def parsed_activity_has_gps(streams) -> bool:
    """Return whether a parsed activity's streams carry valid GPS waypoints."""
    global _warned_missing_parsed_gps_checker
    if not streams:
        return False
    if _parsed_gps_checker is None:
        if not _warned_missing_parsed_gps_checker:
            logger.warning(
                "ParsedGpsChecker is not registered; falling back to False for GPS detection"
            )
            _warned_missing_parsed_gps_checker = True
        return False
    return _parsed_gps_checker(streams)


def clear() -> None:
    """Remove every installed contributor."""
    global _thumbnail_url_resolver, _gps_activity_ids_resolver, _parsed_gps_checker
    global _warned_missing_gps_activity_ids_resolver, _warned_missing_parsed_gps_checker
    _activity_ingestion.clear()
    _file_ingestion.clear()
    _profile_activity.clear()
    _profile_global.clear()
    _thumbnail_url_resolver = None
    _gps_activity_ids_resolver = None
    _parsed_gps_checker = None
    _warned_missing_gps_activity_ids_resolver = False
    _warned_missing_parsed_gps_checker = False

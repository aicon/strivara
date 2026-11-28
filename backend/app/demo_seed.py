"""Idempotent demo user, gear, weight rows, and sample activities.

Run at startup when ``DEMO_SEED_DATA`` is true. A second run does not
duplicate the user or the activities; it only moves existing activity
dates into the last 60 days so the calendar stays current.

Activity files live in ``backend/demo_data`` (``.fit``, ``.tcx``, ``.gpx``).
An empty folder gets three short GPX tracks, imported through the same
ingestion path as an upload.
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import core.config as core_config
import core.logger as core_logger

logger = core_logger.get_logger(__name__)

_DEMO_DATA_DIR = Path(__file__).resolve().parent.parent / "demo_data"
_ACTIVITY_SUFFIXES = {".fit", ".tcx", ".gpx"}
_WINDOW_DAYS = 60

_SAMPLE_TRACKS: tuple[tuple[str, str, str, str], ...] = (
    ("demo-walk.gpx", "Morning walk", "walking", "46.8300,17.7300"),
    ("demo-run.gpx", "Easy run", "running", "46.8400,17.7400"),
    ("demo-ride.gpx", "Lake loop", "cycling", "46.8500,17.7500"),
)


def seed_demo_data() -> None:
    """Create the demo account and sample data, then refresh activity dates."""
    _ensure_platform()

    import core.database as core_database

    db = core_database.SessionLocal()
    try:
        user_id = _ensure_user(db)
        _ensure_gear(user_id, db)
        _ensure_weights(user_id, db)
        _import_missing_activities(user_id, db)
        _shift_activity_dates(user_id, db)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _ensure_platform() -> None:
    """Start the storage platform when the seed runs outside the web process."""
    import jasil.container as platform_container
    import jasil.runtime as platform_runtime
    import jasil.settings as jasil_settings

    import core.platform_settings as core_platform_settings

    try:
        platform_runtime.get_active_platform()
    except Exception:
        substrate = core_platform_settings.build_jasil_settings(core_config.settings)
        jasil_settings.configure(substrate)
        platform = platform_container.build_platform(substrate)
        platform_runtime.set_active_platform(platform)
        platform.events.start()


def _ensure_user(db) -> int:
    """Return the demo user's id, creating the account when it is missing."""
    import modules.auth._internal.password_hasher as auth_password_hasher
    import modules.auth._internal.token_manager as auth_token_manager
    import modules.auth.identity_service as auth_identity_service
    import modules.users.users.crud as users_crud
    import modules.users.users.schema as users_schema
    import modules.users.users.utils as users_utils

    username = core_config.settings.DEMO_USERNAME
    existing = users_crud.get_user_by_username(username, db)
    if existing is not None:
        return existing.id

    identity = auth_identity_service.DefaultIdentityService(
        db,
        auth_token_manager.get_token_manager(),
        auth_password_hasher.get_password_hasher(),
    )
    created = users_crud.create_user(
        users_schema.UsersCreate(
            name="Demo",
            username=username,
            email=f"{username}@demo.strivara.local",
            password=core_config.settings.DEMO_PASSWORD,
            access_type=users_schema.UserAccessType.REGULAR,
            active=True,
            email_verified=True,
            pending_admin_approval=False,
            preferred_language=users_schema.Language.ENGLISH,
            height=178,
            city="Balatonakali",
        ),
        identity,
        db,
    )
    users_utils.create_user_default_data(created.id, identity, db)
    logger.info("Created demo user %s", username)
    return created.id


def _ensure_gear(user_id: int, db) -> None:
    """Add a shoe and a bicycle when the demo user has no gear yet."""
    from sqlalchemy import func, select

    import modules.gears.gear.crud as gears_crud
    import modules.gears.gear.models as gears_models
    import modules.gears.gear.schema as gears_schema

    count = db.scalar(select(func.count()).select_from(gears_models.Gear).where(gears_models.Gear.user_id == user_id))
    if count:
        return
    gears_crud.create_gear(
        gears_schema.GearCreate(
            nickname="Demo shoes",
            brand="Strivara",
            model="Walk",
            gear_type=gears_schema.GearType.SHOES,
        ),
        user_id,
        db,
    )
    gears_crud.create_gear(
        gears_schema.GearCreate(nickname="Demo bicycle", brand="Strivara", model="Road", gear_type=gears_schema.GearType.BIKE),
        user_id,
        db,
    )


def _ensure_weights(user_id: int, db) -> None:
    """Add a few weight rows when the demo user has none."""
    from sqlalchemy import func, select

    import modules.health.health_weight.crud as health_weight_crud
    import modules.health.health_weight.models as health_weight_models
    import modules.health.health_weight.schema as health_weight_schema

    count = db.scalar(
        select(func.count())
        .select_from(health_weight_models.HealthWeight)
        .where(health_weight_models.HealthWeight.user_id == user_id)
    )
    if count:
        return
    today = date.today()
    for days_ago, kilos in ((3, 74.2), (18, 74.6), (40, 75.1)):
        health_weight_crud.create_health_weight(
            user_id,
            health_weight_schema.HealthWeightCreate(
                date=today - timedelta(days=days_ago),
                weight=kilos,
                source=health_weight_schema.Source.GARMIN,
            ),
            db,
        )


def _import_missing_activities(user_id: int, db) -> None:
    """Import demo files once, when the user has no activities yet."""
    from sqlalchemy import func, select

    import modules.activities.activity.models as activity_models
    import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
    import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration

    count = db.scalar(
        select(func.count())
        .select_from(activity_models.Activity)
        .where(activity_models.Activity.user_id == user_id)
    )
    if count:
        return

    _ensure_sample_files()
    files = sorted(
        path for path in _DEMO_DATA_DIR.iterdir() if path.is_file() and path.suffix.lower() in _ACTIVITY_SUFFIXES
    )
    for path in files:
        stored = activity_ingestion_integration.ingest_activity_file(
            user_id,
            str(path),
            db,
            source=activity_ingestion_contracts.UploadSource(activity_name=path.stem.replace("-", " ").title()),
        )
        if stored is None:
            logger.warning("Demo file was not imported: %s", path.name)


def _shift_activity_dates(user_id: int, db) -> None:
    """Spread the user's activities across the last 60 days, newest last."""
    from sqlalchemy import select

    import modules.activities.activity.models as activity_models

    activities = list(
        db.scalars(
            select(activity_models.Activity)
            .where(activity_models.Activity.user_id == user_id)
            .order_by(activity_models.Activity.start_time)
        ).all()
    )
    total = len(activities)
    if total == 0:
        return
    now = datetime.now(UTC)
    for index, activity in enumerate(activities):
        duration = activity.end_time - activity.start_time
        if duration.total_seconds() < 0:
            duration = timedelta(0)
        days_ago = _WINDOW_DAYS - int((index + 1) * _WINDOW_DAYS / total)
        start = now - timedelta(days=days_ago, hours=8)
        activity.start_time = start
        activity.end_time = start + duration


def _ensure_sample_files() -> None:
    """Write three short GPX tracks when the demo folder has no activity files."""
    _DEMO_DATA_DIR.mkdir(parents=True, exist_ok=True)
    existing = [path for path in _DEMO_DATA_DIR.iterdir() if path.suffix.lower() in _ACTIVITY_SUFFIXES]
    if existing:
        return
    for filename, name, sport, origin in _SAMPLE_TRACKS:
        lat_text, lon_text = origin.split(",")
        lat = float(lat_text)
        lon = float(lon_text)
        points = []
        for step in range(6):
            stamp = datetime(2020, 1, 1, 8, step * 5, tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            points.append(
                f'      <trkpt lat="{lat + step * 0.002:.5f}" lon="{lon + step * 0.002:.5f}">'
                f"<ele>{110 + step}</ele><time>{stamp}</time></trkpt>"
            )
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<gpx version="1.1" creator="Strivara demo" xmlns="http://www.topografix.com/GPX/1/1">\n'
            "  <trk>\n"
            f"    <name>{name}</name>\n"
            f"    <type>{sport}</type>\n"
            "    <trkseg>\n" + "\n".join(points) + "\n    </trkseg>\n  </trk>\n</gpx>\n"
        )
        (_DEMO_DATA_DIR / filename).write_text(body, encoding="utf-8")


if __name__ == "__main__":
    seed_demo_data()

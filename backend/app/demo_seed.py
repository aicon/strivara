"""Idempotent demo user, gear, weight rows, and sample activities.

Run at startup when ``DEMO_MODE`` or ``DEMO_SEED_DATA`` is true. A second
run does not duplicate the user or the activities. It does set the demo
user's password to the published ``DEMO_PASSWORD``, and it moves existing
activity dates into the last 60 days so the calendar stays current.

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
    import modules.users.users.utils as users_utils

    username = core_config.settings.DEMO_USERNAME
    password = core_config.settings.DEMO_PASSWORD
    identity = auth_identity_service.DefaultIdentityService(
        db,
        auth_token_manager.get_token_manager(),
        auth_password_hasher.get_password_hasher(),
    )
    existing = _demo_user_row(username, db)
    if existing is None:
        created = _create_demo_user(username, password, identity, db)
        users_utils.create_user_default_data(created.id, identity, db)
        logger.info("Created demo user %s", username)
        user_id = created.id
    else:
        _repair_stored_enums(existing)
        user_id = existing.id
        # An earlier seed committed the user, then failed before the
        # companion rows. Profile and activity import both require them.
        _ensure_default_data(user_id, identity, db)

    _activate_demo_user(user_id, db)
    _sync_password(user_id, password, identity, db)
    return user_id


def _create_demo_user(username: str, password: str, identity, db):
    """Create the demo account, even when the server password policy rejects the published password."""
    from fastapi import HTTPException

    import modules.auth._internal.password_hasher as auth_password_hasher
    import modules.users.users.crud as users_crud
    import modules.users.users.schema as users_schema

    def build(plain: str) -> users_schema.UsersCreate:
        return users_schema.UsersCreate(
            name="Demo",
            username=username,
            email=f"{username}@example.com",
            password=plain,
            access_type=users_schema.UserAccessType.REGULAR,
            active=True,
            email_verified=True,
            pending_admin_approval=False,
            preferred_language=users_schema.Language.ENGLISH,
            height=178,
            city="Balatonakali",
        )

    try:
        return users_crud.create_user(build(password), identity, db)
    except HTTPException as err:
        if err.status_code != 400:
            raise
        # The published password is what the login page shows. Store a policy-sized
        # placeholder here; _sync_password replaces it with the published value.
        placeholder = auth_password_hasher.PasswordHasher.generate_password(32)
        return users_crud.create_user(build(placeholder), identity, db)


# Postgres stores a Python enum's name when the insert passes the enum object.
# UsersRead only accepts the lowercase values.
_STORED_ENUM_VALUES: dict[str, dict[str, str]] = {
    "gender": {"MALE": "male", "FEMALE": "female", "UNSPECIFIED": "unspecified"},
    "units": {"METRIC": "metric", "IMPERIAL": "imperial"},
    "first_day_of_week": {
        "SUNDAY": "sunday",
        "MONDAY": "monday",
        "TUESDAY": "tuesday",
        "WEDNESDAY": "wednesday",
        "THURSDAY": "thursday",
        "FRIDAY": "friday",
        "SATURDAY": "saturday",
    },
    "currency": {"EURO": "euro", "DOLLAR": "dollar", "POUND": "pound"},
}


def _demo_user_row(username: str, db):
    """Load the demo user as an ORM row, without the read-schema enum check."""
    from sqlalchemy import select

    import modules.users.users.models as users_models

    return db.execute(
        select(users_models.Users).where(users_models.Users.username == username.lower())
    ).scalar_one_or_none()


def _repair_stored_enums(row) -> None:
    """Rewrite enum names already stored on the demo user to the values the schema accepts."""
    for field, names in _STORED_ENUM_VALUES.items():
        current = getattr(row, field)
        if isinstance(current, str) and current in names:
            setattr(row, field, names[current])


def _ensure_default_data(user_id: int, identity, db) -> None:
    """Create the companion rows a profile read and an activity import require."""
    from fastapi import HTTPException
    from sqlalchemy.exc import IntegrityError

    import modules.health.health_targets.crud as health_targets_crud
    import modules.users.users_default_gear.crud as user_default_gear_crud
    import modules.users.users_integrations.crud as user_integrations_crud
    import modules.users.users_privacy_settings.crud as users_privacy_settings_crud

    steps = (
        lambda: user_integrations_crud.create_user_integrations(user_id, db),
        lambda: users_privacy_settings_crud.create_user_privacy_settings(user_id, db),
        lambda: health_targets_crud.create_health_targets(user_id, db),
        lambda: user_default_gear_crud.create_user_default_gear(user_id, db),
        lambda: identity.initialize_user_mfa(user_id),
    )
    for step in steps:
        try:
            step()
        except HTTPException as err:
            if err.status_code != 409:
                raise
        except IntegrityError:
            db.rollback()


def _activate_demo_user(user_id: int, db) -> None:
    """Keep the published demo account able to sign in."""
    import modules.users.users.models as users_models

    row = db.get(users_models.Users, user_id)
    if row is None:
        return
    row.active = True
    row.email_verified = True
    row.pending_admin_approval = False


def _sync_password(user_id: int, password: str, identity, db) -> None:
    """Store the published demo password when the account does not already use it."""
    stored = identity.get_password_hash(user_id)
    if stored is not None and identity.verify_password(password, stored):
        return
    identity.set_local_password_hash(user_id, identity.hash_password(password))
    db.flush()
    logger.info("Updated the demo user password to the published demo password")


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

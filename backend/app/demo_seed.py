"""Idempotent demo user, gear, weight rows, and sample activities.

Run at startup when ``DEMO_MODE`` or ``DEMO_SEED_DATA`` is true. A second
run does not duplicate the user or the activities. It does set the demo
user's password to the published ``DEMO_PASSWORD``, and it moves existing
activity dates into the last 60 days so the calendar stays current.

Activity files live in ``backend/demo_data``. The first ten are imported
immediately. Each later week imports four more, and the four newest stay
inside the last seven days.
"""

from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import core.config as core_config
import core.logger as core_logger

logger = core_logger.get_logger(__name__)

_DEMO_DATA_DIR = Path(__file__).resolve().parent.parent / "demo_data"
_ACTIVITY_SUFFIXES = {".fit", ".tcx", ".gpx"}
_WINDOW_DAYS = 60
_BASE_ACTIVITIES = 10
_WEEKLY_ACTIVITIES = 4
_CATALOG_EPOCH = date(2026, 11, 23)
_RECENT_DAY_OFFSETS = (6, 4, 2, 1)
# Names of the generated two-point tracks. The GPX file stored the name
# from its <name> tag, which is the first three; the filename titles are
# the last three.
_RETIRED_ACTIVITY_NAMES = frozenset(
    {"Morning walk", "Easy run", "Lake loop", "Demo Walk", "Demo Run", "Demo Ride"}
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
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    # A failed file rolls its own session back. That must not skip the date
    # refresh, which is what keeps the demo calendar in the current weeks.
    try:
        _import_missing_activities(user_id)
    except Exception as err:
        logger.error(
            "Demo catalog import failed; activity dates will still be refreshed",
            exc_info=err,
            extra=core_logger.context(console=True),
        )
    _shift_activity_dates(user_id)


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
    import modules.users.users_integrations.crud as user_integrations_crud
    import modules.users.users_privacy_settings.crud as users_privacy_settings_crud

    steps = (
        lambda: user_integrations_crud.create_user_integrations(user_id, db),
        lambda: users_privacy_settings_crud.create_user_privacy_settings(user_id, db),
        lambda: health_targets_crud.create_health_targets(user_id, db),
        lambda: _ensure_one_default_gear(user_id, db),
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


def _ensure_one_default_gear(user_id: int, db) -> None:
    """Keep a single default-gear row.

    The table does not enforce one row per user, and an activity import
    refuses to continue when it finds more than one. Earlier demo starts
    inserted a new row on every boot.
    """
    from sqlalchemy import select

    import modules.users.users_default_gear.crud as user_default_gear_crud
    import modules.users.users_default_gear.models as users_default_gear_models

    rows = list(
        db.scalars(
            select(users_default_gear_models.UsersDefaultGear)
            .where(users_default_gear_models.UsersDefaultGear.user_id == user_id)
            .order_by(users_default_gear_models.UsersDefaultGear.id)
        ).all()
    )
    if not rows:
        user_default_gear_crud.create_user_default_gear(user_id, db)
        return
    for extra in rows[1:]:
        db.delete(extra)
    if len(rows) > 1:
        db.commit()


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


def visible_catalog_count(today: date, available: int) -> int:
    """How many catalog files are due on ``today``.

    The first ten are due from the catalog epoch. Each later week adds four,
    and the count never exceeds the files that exist.
    """
    weeks = max(0, (today - _CATALOG_EPOCH).days // 7)
    return min(available, _BASE_ACTIVITIES + weeks * _WEEKLY_ACTIVITIES)


def _activity_zone(name: str | None) -> ZoneInfo:
    """The activity's IANA zone, or UTC when it is missing or unknown."""
    if name:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return ZoneInfo("UTC")


def demo_activity_start(
    now: datetime,
    index: int,
    total: int,
    *,
    zone: str | None = None,
    clock: time | None = None,
) -> datetime:
    """Start instant for one demo activity after a restart.

    ``index`` is the activity's position when ordered by id. The four newest
    land 6, 4, 2 and 1 calendar days before ``now`` in ``zone``. The rest
    spread from day 8 to day 60. ``clock`` stays on that calendar day, so an
    early-morning restart does not push yesterday into the previous week.
    """
    recent = min(len(_RECENT_DAY_OFFSETS), total)
    older = total - recent
    if index >= older:
        days_ago = _RECENT_DAY_OFFSETS[index - older]
    elif older <= 1:
        days_ago = 20
    else:
        days_ago = 8 + int(index * (_WINDOW_DAYS - 8) / (older - 1))
    tz = _activity_zone(zone)
    day = now.astimezone(tz).date() - timedelta(days=days_ago)
    wall = time(16, 0) if clock is None else clock.replace(tzinfo=None)
    return datetime.combine(day, wall, tzinfo=tz).astimezone(UTC)


def _catalog_files() -> list[Path]:
    """Return the recordings that should exist for the current week."""
    if not _DEMO_DATA_DIR.is_dir():
        return []
    files = sorted(
        path for path in _DEMO_DATA_DIR.iterdir() if path.is_file() and path.suffix.lower() in _ACTIVITY_SUFFIXES
    )
    return files[: visible_catalog_count(date.today(), len(files))]


def _drop_retired_activities(user_id: int, db) -> None:
    """Remove the generated two-point tracks from earlier demo builds."""
    from sqlalchemy import select

    import modules.activities.activity.models as activity_models
    import modules.activities.activity.service as activity_service

    retired = list(
        db.scalars(
            select(activity_models.Activity).where(
                activity_models.Activity.user_id == user_id,
                activity_models.Activity.name.in_(_RETIRED_ACTIVITY_NAMES),
            )
        ).all()
    )
    for activity in retired:
        activity_service.delete_activity(activity.id, user_id, db)


def _import_missing_activities(user_id: int) -> None:
    """Import catalog recordings that are not stored yet."""
    import shutil
    import tempfile

    from sqlalchemy import func, select

    import core.database as core_database
    import modules.activities.activity.models as activity_models
    import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
    import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration

    files = _catalog_files()
    if not files:
        logger.warning(
            "Demo catalog is empty at %s; no activities were imported",
            _DEMO_DATA_DIR,
            extra=core_logger.context(console=True),
        )
        return
    logger.info(
        "Demo catalog has %s recording(s) at %s",
        len(files),
        _DEMO_DATA_DIR,
        extra=core_logger.context(console=True),
    )

    db = core_database.SessionLocal()
    try:
        _drop_retired_activities(user_id, db)
        count = db.scalar(
            select(func.count()).select_from(activity_models.Activity).where(activity_models.Activity.user_id == user_id)
        )
        if count is not None and count >= len(files):
            db.commit()
            return

        # Ingest deletes the file it was given. Copy first so the catalog stays
        # available for the activities that become visible in later weeks.
        with tempfile.TemporaryDirectory() as temporary:
            for path in files:
                copy = Path(temporary) / path.name
                shutil.copyfile(path, copy)
                stored = activity_ingestion_integration.ingest_activity_file(
                    user_id,
                    str(copy),
                    db,
                    source=activity_ingestion_contracts.UploadSource(activity_name=path.stem),
                )
                if stored is None:
                    logger.warning(
                        "Demo file was not imported: %s",
                        path.name,
                        extra=core_logger.context(console=True),
                    )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _shift_activity_dates(user_id: int) -> None:
    """Keep the four newest activities inside the last week and spread the rest."""
    from sqlalchemy import select

    import core.database as core_database
    import modules.activities.activity.models as activity_models

    db = core_database.SessionLocal()
    try:
        activities = list(
            db.scalars(
                select(activity_models.Activity)
                .where(activity_models.Activity.user_id == user_id)
                .order_by(activity_models.Activity.id)
            ).all()
        )
        total = len(activities)
        if total == 0:
            return
        now = datetime.now(UTC)
        for index, activity in enumerate(activities):
            previous = activity.start_time
            if previous is None:
                clock = None
                duration = timedelta(0)
            else:
                if previous.tzinfo is None:
                    previous = previous.replace(tzinfo=UTC)
                clock = previous.astimezone(_activity_zone(activity.timezone)).time()
                end = activity.end_time
                if end is None:
                    duration = timedelta(0)
                else:
                    if end.tzinfo is None:
                        end = end.replace(tzinfo=UTC)
                    duration = end - previous
                    if duration.total_seconds() < 0:
                        duration = timedelta(0)
            start = demo_activity_start(now, index, total, zone=activity.timezone, clock=clock)
            activity.start_time = start
            activity.end_time = start + duration
        db.commit()
        logger.info(
            "Refreshed %s demo activity date(s); newest starts %s",
            total,
            activities[-1].start_time.isoformat(),
            extra=core_logger.context(console=True),
        )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    seed_demo_data()

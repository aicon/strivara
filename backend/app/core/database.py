"""Database engine, session factory, and declarative base."""

import logging
import os
import re
from collections.abc import Generator
from datetime import datetime

import jasil.orm as jasil_orm
from sqlalchemy import DateTime, create_engine, func, text
from sqlalchemy.engine.url import URL
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    sessionmaker,
)
from sqlalchemy.pool import NullPool

import core.config as core_config

logger = logging.getLogger(__name__)
_DATABASE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")

# Resolve and validate the database password before
# building the connection URL so the failure mode is a
# clear startup error instead of a confusing connection
# refusal later.
_db_password = core_config.read_secret("DB_PASSWORD")
if not _db_password:
    raise RuntimeError("DB_PASSWORD is not configured. Set DB_PASSWORD or DB_PASSWORD_FILE environment variable.")

# Define the database connection URL using environment variables
db_url = URL.create(
    drivername="postgresql+psycopg",
    username=os.environ.get("DB_USER", "strivara"),
    password=_db_password,
    host=os.environ.get("DB_HOST", "postgres"),
    port=int(os.environ.get("DB_PORT", "5432")),
    database=os.environ.get("DB_DATABASE", "strivara"),
)

# Pin the database session timezone to UTC. The import
# parsers emit naive UTC wall-clock timestamps, and the
# datetime columns are TIMESTAMP WITH TIME ZONE. Without
# this, PostgreSQL interprets naive values in the server's
# session timezone (driven by the container TZ env var),
# which shifts stored instants when TZ != UTC. Forcing UTC
# makes storage deterministic regardless of deployment TZ.
_connect_args: dict = {"options": "-c timezone=utc"}

# Optional TLS for the database connection (OWASP A02 —
# Cryptographic Failures). Opt-in via the DB_SSLMODE env
# var so self-hosters running plain Postgres are not
# broken by default. Accepted values match libpq:
# disable | allow | prefer | require | verify-ca |
# verify-full. Recommended for any deployed environment:
# DB_SSLMODE=require (or stricter).
_db_sslmode = os.environ.get("DB_SSLMODE", "").strip().lower()
if _db_sslmode:
    _connect_args["sslmode"] = _db_sslmode

# Create the SQLAlchemy engine.
# Pool budget: pool_size + max_overflow = 60 connections
# per worker. With --workers=N the total is 60*N, which
# must stay below PostgreSQL max_connections (default 100).
# For >1 worker, lower these values or front the database
# with PgBouncer in session pooling mode: the postgres-advisory:// lock
# is a session-level advisory lock and breaks under transaction pooling.
engine = create_engine(
    db_url,
    pool_size=20,
    max_overflow=40,
    pool_timeout=30,
    pool_recycle=3600,
    pool_pre_ping=True,
    connect_args=_connect_args,
)


def application_database_name() -> str:
    """Return the configured database name, or reject one PostgreSQL cannot use."""
    name = os.environ.get("DB_DATABASE", "strivara")
    if _DATABASE_NAME.fullmatch(name) is None:
        raise RuntimeError(f"DB_DATABASE {name!r} is not a usable PostgreSQL name")
    return name


def ensure_application_database() -> None:
    """Create the application database when this cluster does not have it yet.

    Connects to the maintenance database with the configured user. A database
    that is already there is left alone, so a later start does not rebuild it.
    """
    name = application_database_name()
    admin = create_engine(
        db_url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
        pool_pre_ping=True,
        connect_args=_connect_args,
    )
    try:
        with admin.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
            ).scalar()
            if exists:
                logger.info("Database %s is present", name)
                return
            connection.execute(text(f'CREATE DATABASE "{name}"'))
            logger.info("Created database %s", name)
    finally:
        admin.dispose()


# Create a session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


# Create a base class for declarative models
class Base(DeclarativeBase):
    """Base class for all ORM models."""


# JASIL's companion tables (event_log, event_outbox, processing_jobs) are mapped
# into this registry so one metadata object and one migration run cover the whole
# schema. Both calls must precede any import of a JASIL model module.
jasil_orm.map_models(Base)
jasil_orm.configure_sessionmaker(SessionLocal)


class TimestampMixin:
    """
    Mixin that adds created_at and updated_at columns.

    Mix into any ORM model that should track record
    creation and modification timestamps. Both columns
    are timezone-aware and maintained by the database
    server, preventing clock-skew issues in distributed
    deployments.

    Attributes:
        created_at: UTC timestamp set when the row is
            first inserted.
        updated_at: UTC timestamp refreshed on every
            UPDATE; mirrors created_at at insertion.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


def get_db() -> Generator[Session]:
    """
    Yields a new SQLAlchemy database session.

    Rolls back on any unhandled exception so that partial
    writes are never silently committed to the database,
    then closes the session. Intended for use as a
    dependency in FastAPI routes.

    Yields:
        Session: An active SQLAlchemy database session.
    """
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

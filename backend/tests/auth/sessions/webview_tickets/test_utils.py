"""Tests for WebView ticket issue/exchange (Backend 1)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
import pytest
from fastapi import Request, Response
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

import model_registry as orm_model_registry
import modules.auth._internal.password_hasher as auth_password_hasher
import modules.auth._internal.token_manager as auth_token_manager
import modules.auth.exceptions as auth_exceptions
import modules.auth.sessions.models as sessions_models
import modules.auth.sessions.webview_tickets.crud as ticket_crud
import modules.auth.sessions.webview_tickets.schema as ticket_schema
import modules.auth.sessions.webview_tickets.utils as ticket_utils
import modules.auth.token_hashing as token_hashing
import modules.users.users.models as users_models
from core.database import Base


@pytest.fixture
def password_hasher():
    return auth_password_hasher.PasswordHasher(hasher=None)


@pytest.fixture
def token_manager():
    return auth_token_manager.TokenManager(
        secret_key="test-secret-key-for-testing-only-min-32-chars"
    )


@pytest.fixture
def sqlite_factory(tmp_path):
    """File-backed SQLite so concurrent sessions can BEGIN IMMEDIATE."""
    orm_model_registry.import_all_models()
    db_path = tmp_path / "webview_tickets.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _connection_record):  # noqa: ANN001
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    yield factory
    engine.dispose()


def _ensure_user(db: Session, user_id: int = 1) -> None:
    if db.get(users_models.Users, user_id) is None:
        db.add(
            users_models.Users(
                id=user_id,
                name=f"User {user_id}",
                username=f"user{user_id}",
                email=f"user{user_id}@example.com",
                preferred_language="en",
                access_type="regular",
            )
        )
        db.commit()


def _add_native_session(
    db: Session,
    *,
    session_id: str = "native-sid-1",
    user_id: int = 1,
    refresh_hash: str = "hashed-rt",
) -> sessions_models.UsersSessions:
    now = datetime.now(UTC)
    row = sessions_models.UsersSessions(
        id=session_id,
        user_id=user_id,
        refresh_token=refresh_hash,
        ip_address="127.0.0.1",
        device_type="Mobile",
        operating_system="Android",
        operating_system_version="14",
        browser="Strivara",
        browser_version="1",
        created_at=now,
        last_activity_at=now,
        expires_at=now + timedelta(days=30),
        tokens_exchanged=True,
        token_family_id=session_id,
        rotation_count=0,
        last_rotation_at=None,
        csrf_token_hash=None,
        parent_session_id=None,
    )
    db.add(row)
    db.commit()
    return row


def _fake_request() -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/auth/webview-exchange",
        "headers": [(b"user-agent", b"StrivaraWebView/1.0")],
        "client": ("127.0.0.1", 12345),
        "scheme": "https",
        "server": ("test", 443),
        "query_string": b"",
    }
    return Request(scope)


class TestIssueWebviewTicket:
    def test_issues_ticket_for_valid_native_session(self, sqlite_factory, password_hasher):
        with sqlite_factory() as db:
            _ensure_user(db)
            _add_native_session(
                db, refresh_hash=password_hasher.hash_password("rt")
            )

            raw, expires_in = ticket_utils.issue_webview_ticket(
                user_id=1, native_session_id="native-sid-1", db=db
            )

        assert isinstance(raw, str) and len(raw) >= 16
        assert expires_in > 0

        with sqlite_factory() as db:
            row = ticket_crud.get_ticket_by_hash(token_hashing.sha256_hex(raw), db)
            assert row is not None
            assert row.consumed_at is None
            assert row.native_session_id == "native-sid-1"

    def test_missing_native_session_raises_session_not_found(self, sqlite_factory):
        with sqlite_factory() as db:
            _ensure_user(db)
            with pytest.raises(auth_exceptions.SessionNotFoundError):
                ticket_utils.issue_webview_ticket(
                    user_id=1, native_session_id="missing", db=db
                )

    def test_new_ticket_invalidates_prior_pending(self, sqlite_factory, password_hasher):
        with sqlite_factory() as db:
            _ensure_user(db)
            _add_native_session(
                db, refresh_hash=password_hasher.hash_password("rt")
            )
            first, _ = ticket_utils.issue_webview_ticket(
                user_id=1, native_session_id="native-sid-1", db=db
            )
            second, _ = ticket_utils.issue_webview_ticket(
                user_id=1, native_session_id="native-sid-1", db=db
            )

        assert first != second
        with sqlite_factory() as db:
            first_row = ticket_crud.get_ticket_by_hash(
                token_hashing.sha256_hex(first), db
            )
            second_row = ticket_crud.get_ticket_by_hash(
                token_hashing.sha256_hex(second), db
            )
            assert first_row is not None and first_row.consumed_at is not None
            assert second_row is not None and second_row.consumed_at is None


class TestExchangeWebviewTicket:
    def _seed_ticket(
        self, db: Session, password_hasher, *, ticket_raw: str | None = None
    ) -> str:
        _ensure_user(db)
        _add_native_session(db, refresh_hash=password_hasher.hash_password("rt"))
        raw, _ = ticket_utils.issue_webview_ticket(
            user_id=1, native_session_id="native-sid-1", db=db
        )
        return ticket_raw or raw

    def test_exchange_creates_web_child_session(
        self, sqlite_factory, password_hasher, token_manager
    ):
        with sqlite_factory() as db:
            raw = self._seed_ticket(db, password_hasher)

        with sqlite_factory() as db:
            body = ticket_utils.exchange_webview_ticket(
                ticket=raw,
                response=Response(),
                request=_fake_request(),
                password_hasher=password_hasher,
                token_manager=token_manager,
                db=db,
            )

        assert "access_token" in body
        assert "csrf_token" in body
        assert "refresh_token" not in body

        with sqlite_factory() as db:
            children = list(
                db.execute(
                    select(sessions_models.UsersSessions).where(
                        sessions_models.UsersSessions.parent_session_id
                        == "native-sid-1"
                    )
                )
                .scalars()
                .all()
            )
            assert len(children) == 1
            assert children[0].id == body["session_id"]
            assert children[0].token_family_id == body["session_id"]
            ticket_row = ticket_crud.get_ticket_by_hash(
                token_hashing.sha256_hex(raw), db
            )
            assert ticket_row is not None and ticket_row.consumed_at is not None

    def test_second_exchange_same_ticket_fails(
        self, sqlite_factory, password_hasher, token_manager
    ):
        with sqlite_factory() as db:
            raw = self._seed_ticket(db, password_hasher)

        with sqlite_factory() as db:
            ticket_utils.exchange_webview_ticket(
                ticket=raw,
                response=Response(),
                request=_fake_request(),
                password_hasher=password_hasher,
                token_manager=token_manager,
                db=db,
            )

        with sqlite_factory() as db:
            with pytest.raises(auth_exceptions.TicketConsumedError):
                ticket_utils.exchange_webview_ticket(
                    ticket=raw,
                    response=Response(),
                    request=_fake_request(),
                    password_hasher=password_hasher,
                    token_manager=token_manager,
                    db=db,
                )

    def test_expired_ticket_fails(self, sqlite_factory, password_hasher, token_manager):
        with sqlite_factory() as db:
            _ensure_user(db)
            _add_native_session(db, refresh_hash=password_hasher.hash_password("rt"))
            raw, ticket_hash = token_hashing.generate_token_and_hash()
            now = datetime.now(UTC)
            ticket_crud.create_ticket(
                ticket_schema.WebviewTicketCreate(
                    ticket_hash=ticket_hash,
                    user_id=1,
                    native_session_id="native-sid-1",
                    created_at=now - timedelta(minutes=5),
                    expires_at=now - timedelta(seconds=1),
                ),
                db,
            )

        with sqlite_factory() as db:
            with pytest.raises(auth_exceptions.TicketExpiredError):
                ticket_utils.exchange_webview_ticket(
                    ticket=raw,
                    response=Response(),
                    request=_fake_request(),
                    password_hasher=password_hasher,
                    token_manager=token_manager,
                    db=db,
                )

    def test_sequential_exchange_revokes_previous_web(
        self, sqlite_factory, password_hasher, token_manager
    ):
        with sqlite_factory() as db:
            first = self._seed_ticket(db, password_hasher)

        with sqlite_factory() as db:
            first_body = ticket_utils.exchange_webview_ticket(
                ticket=first,
                response=Response(),
                request=_fake_request(),
                password_hasher=password_hasher,
                token_manager=token_manager,
                db=db,
            )
            first_sid = first_body["session_id"]

        with sqlite_factory() as db:
            # Native session already exists; only mint a fresh ticket.
            second, _ = ticket_utils.issue_webview_ticket(
                user_id=1, native_session_id="native-sid-1", db=db
            )

        with sqlite_factory() as db:
            second_body = ticket_utils.exchange_webview_ticket(
                ticket=second,
                response=Response(),
                request=_fake_request(),
                password_hasher=password_hasher,
                token_manager=token_manager,
                db=db,
            )

        with sqlite_factory() as db:
            first_gone = db.get(sessions_models.UsersSessions, first_sid)
            assert first_gone is None
            children = list(
                db.execute(
                    select(sessions_models.UsersSessions).where(
                        sessions_models.UsersSessions.parent_session_id
                        == "native-sid-1"
                    )
                )
                .scalars()
                .all()
            )
            assert len(children) == 1
            assert children[0].id == second_body["session_id"]

    def test_parallel_same_ticket_one_winner(
        self, sqlite_factory, password_hasher, token_manager
    ):
        with sqlite_factory() as db:
            raw = self._seed_ticket(db, password_hasher)

        def _run() -> str | Exception:
            with sqlite_factory() as db:
                try:
                    body = ticket_utils.exchange_webview_ticket(
                        ticket=raw,
                        response=Response(),
                        request=_fake_request(),
                        password_hasher=password_hasher,
                        token_manager=token_manager,
                        db=db,
                    )
                    return body["session_id"]
                except Exception as exc:  # noqa: BLE001 — collect race outcomes
                    return exc

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: _run(), range(2)))

        successes = [r for r in results if isinstance(r, str)]
        failures = [r for r in results if isinstance(r, Exception)]
        assert len(successes) == 1
        assert len(failures) == 1
        assert isinstance(failures[0], auth_exceptions.TicketConsumedError)

        with sqlite_factory() as db:
            children = list(
                db.execute(
                    select(sessions_models.UsersSessions).where(
                        sessions_models.UsersSessions.parent_session_id
                        == "native-sid-1"
                    )
                )
                .scalars()
                .all()
            )
            assert len(children) == 1

    def test_parallel_two_tickets_one_active_web(
        self, sqlite_factory, password_hasher, token_manager
    ):
        with sqlite_factory() as db:
            _ensure_user(db)
            _add_native_session(db, refresh_hash=password_hasher.hash_password("rt"))
            # Bypass invalidate-on-issue so both tickets stay pending.
            raw_a, hash_a = token_hashing.generate_token_and_hash()
            raw_b, hash_b = token_hashing.generate_token_and_hash()
            now = datetime.now(UTC)
            for ticket_hash in (hash_a, hash_b):
                ticket_crud.create_ticket(
                    ticket_schema.WebviewTicketCreate(
                        ticket_hash=ticket_hash,
                        user_id=1,
                        native_session_id="native-sid-1",
                        created_at=now,
                        expires_at=now + timedelta(seconds=60),
                    ),
                    db,
                    commit=False,
                )
            db.commit()

        def _run(ticket: str) -> str:
            with sqlite_factory() as db:
                body = ticket_utils.exchange_webview_ticket(
                    ticket=ticket,
                    response=Response(),
                    request=_fake_request(),
                    password_hasher=password_hasher,
                    token_manager=token_manager,
                    db=db,
                )
                return body["session_id"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(_run, t) for t in (raw_a, raw_b)]
            session_ids = [f.result() for f in as_completed(futures)]

        assert len(session_ids) == 2
        with sqlite_factory() as db:
            children = list(
                db.execute(
                    select(sessions_models.UsersSessions).where(
                        sessions_models.UsersSessions.parent_session_id
                        == "native-sid-1"
                    )
                )
                .scalars()
                .all()
            )
            # 1:1: whichever finished last revoked the other.
            assert len(children) == 1
            assert children[0].id in session_ids


class TestTryConsumeTicket:
    def test_consume_returns_none_when_already_consumed(self, sqlite_factory):
        with sqlite_factory() as db:
            _ensure_user(db)
            _add_native_session(db)
            raw, ticket_hash = token_hashing.generate_token_and_hash()
            now = datetime.now(UTC)
            ticket_crud.create_ticket(
                ticket_schema.WebviewTicketCreate(
                    ticket_hash=ticket_hash,
                    user_id=1,
                    native_session_id="native-sid-1",
                    created_at=now,
                    expires_at=now + timedelta(seconds=60),
                ),
                db,
            )
            assert ticket_crud.try_consume_ticket(ticket_hash, db) is not None
            db.commit()
            assert ticket_crud.try_consume_ticket(ticket_hash, db) is None

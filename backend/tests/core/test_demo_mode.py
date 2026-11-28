"""Read-only demo middleware."""

from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

import core.demo_mode as core_demo_mode


def _client() -> TestClient:
    app = FastAPI()
    app.add_middleware(core_demo_mode.DemoReadOnlyMiddleware)

    @app.get("/api/v1/activities")
    def read_activities():
        return {"ok": True}

    @app.post("/api/v1/activities/upload")
    def upload():
        return {"ok": True}

    @app.post("/api/v1/auth/login")
    def login():
        return {"ok": True}

    @app.post("/api/v1/auth/refresh")
    def refresh():
        return {"ok": True}

    @app.post("/api/v1/auth/logout")
    def logout():
        return {"ok": True}

    @app.post("/api/v1/auth/mfa/verify")
    def mfa():
        return {"ok": True}

    return TestClient(app)


def test_demo_mode_off_allows_writes():
    client = _client()
    with patch("core.demo_mode.core_config.settings.DEMO_MODE", False):
        response = client.post("/api/v1/activities/upload")
    assert response.status_code == 200


def test_demo_mode_blocks_writes_and_allows_session_and_reads():
    client = _client()
    with patch("core.demo_mode.core_config.settings.DEMO_MODE", True):
        blocked = client.post("/api/v1/activities/upload")
        allowed_login = client.post("/api/v1/auth/login")
        allowed_refresh = client.post("/api/v1/auth/refresh")
        allowed_logout = client.post("/api/v1/auth/logout")
        blocked_mfa = client.post("/api/v1/auth/mfa/verify")
        allowed_read = client.get("/api/v1/activities")

    assert blocked.status_code == 403
    assert blocked.json() == {
        "code": "DEMO_MODE_READ_ONLY",
        "detail": "Demo mode is read-only. Changes are disabled.",
    }
    assert allowed_login.status_code == 200
    assert allowed_refresh.status_code == 200
    assert allowed_logout.status_code == 200
    assert blocked_mfa.status_code == 403
    assert allowed_read.status_code == 200

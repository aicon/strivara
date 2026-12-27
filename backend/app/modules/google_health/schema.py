"""Pydantic schemas for Google Health integration endpoints."""

from pydantic import BaseModel, Field


class GoogleHealthClient(BaseModel):
    """Per-user Google Health OAuth2 client credentials."""

    client_id: str | None = Field(default=None, max_length=256)
    client_secret: str | None = Field(default=None, max_length=256)


class GoogleHealthConfigResponse(BaseModel):
    """Configuration metadata for connecting Google Health in the UI."""

    has_server_client: bool
    has_user_client: bool
    redirect_uri: str
    scopes: list[str]
    missing_sleep_scope: bool = False
    missing_scopes: list[str] = Field(default_factory=list)


class GoogleHealthAuthorizeResponse(BaseModel):
    """OAuth2 authorization URL and CSRF state generated for a user."""

    authorization_url: str
    state: str

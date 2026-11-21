"""Pydantic schemas for WebView tickets."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr


class WebviewTicketCreate(BaseModel):
    """Internal create payload for a hashed WebView ticket."""

    model_config = ConfigDict(extra="forbid")

    ticket_hash: StrictStr = Field(..., min_length=64, max_length=64)
    user_id: StrictInt = Field(..., ge=1)
    native_session_id: StrictStr = Field(..., min_length=1, max_length=36)
    created_at: datetime
    expires_at: datetime


class WebviewTicketRead(BaseModel):
    """Read schema for a WebView ticket row."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: StrictInt
    ticket_hash: StrictStr
    user_id: StrictInt
    native_session_id: StrictStr
    created_at: datetime
    expires_at: datetime
    consumed_at: datetime | None

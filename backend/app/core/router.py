"""Core metadata and static fallback routes."""

import html
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.orm import Session

import core.config as core_config
import core.database as core_database
import core.utils as core_utils

# Define the API router
router = APIRouter()


class LicenseInfo(BaseModel):
    """
    API license metadata.

    Attributes:
        name: License display name.
        identifier: SPDX license identifier.
        url: Public license URL.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    identifier: str
    url: str


class AboutResponse(BaseModel):
    """
    API metadata returned by the about endpoint.

    Attributes:
        name: API display name.
        version: API version string.
        license: License metadata.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    version: str
    license: LicenseInfo


@router.get(
    core_config.ROOT_PATH + "/about",
    response_model=AboutResponse,
    status_code=status.HTTP_200_OK,
)
async def about() -> AboutResponse:
    """
    Returns metadata information about the Strivara API.

    Returns:
        API name, version, and license details.
    """
    return AboutResponse(
        name="Strivara API",
        version=core_config.API_VERSION,
        license=LicenseInfo(
            name=core_config.LICENSE_NAME,
            identifier=core_config.LICENSE_IDENTIFIER,
            url=core_config.LICENSE_URL,
        ),
    )


@router.get(core_config.ROOT_PATH + "/health", status_code=status.HTTP_200_OK)
def health(db: Annotated[Session, Depends(core_database.get_db)]) -> dict[str, str]:
    """
    Liveness check that needs a database connection.

    Unlike ``/about``, this fails when the connection pool is exhausted or the
    database is unreachable, so orchestrators can detect a wedged instance.

    Args:
        db: Database session.

    Returns:
        ``{"status": "ok"}`` when the database answers.

    Raises:
        HTTPException: 503 when no connection can be obtained or the query fails.
    """
    try:
        db.execute(text("SELECT 1"))
    except Exception as err:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from err
    return {"status": "ok"}


@router.get("/server_images/{server_img}", response_class=FileResponse)
def server_img_return(
    server_img: str,
) -> FileResponse:
    """
    Retrieves the file path for a given server image.

    Args:
        server_img (str): The identifier or filename of the server image.

    Returns:
        str: The file path to the server image.

    Raises:
        HTTPException: If the server image path cannot be found.
    """
    path = core_utils.return_server_img_path(server_img)

    if path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Server image not found",
        )

    return path


# NOTE: there is deliberately no ``/user_images/{user_img}``,
# ``/activity_media/{media}`` or ``/activity_thumbnails/{thumbnail}`` route here.
# All three serve private user data and are reachable only through their
# token-gated routes. A filename-addressed route beside them is a full bypass of
# that gate, which is what these used to be — and for user photos, stored as
# ``{user_id}.{ext}``, it enumerated the entire user base.


def _render_privacy_policy_html(contact_email: str | None) -> str:
    """Render the self-contained HTML privacy policy for bots and direct visits."""
    cleaned_email = (contact_email or "").strip()
    if cleaned_email:
        escaped_email = html.escape(cleaned_email, quote=True)
        contact_html = (
            f'For privacy inquiries, data access requests, or full account deletion requests, '
            f'contact the instance operator at '
            f'<a href="mailto:{escaped_email}">{escaped_email}</a>.'
        )
    else:
        contact_html = (
            "This is a self-hosted Strivara instance. For privacy inquiries, data access requests, "
            "or full account deletion requests, please contact your instance administrator "
            "(administrators can publish a direct contact address by setting "
            "<code>PRIVACY_CONTACT_EMAIL</code>)."
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Privacy Policy — Strivara</title>
  <style>
    :root {{ color-scheme: light dark; }}
    body {{
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      line-height: 1.6;
      max-width: 780px;
      margin: 2.5rem auto;
      padding: 0 1.25rem;
    }}
    h1 {{ font-size: 1.75rem; margin-bottom: 0.25rem; }}
    h2 {{ font-size: 1.15rem; margin-top: 1.75rem; }}
    p, li {{ opacity: 0.92; }}
    .meta {{ font-size: 0.9rem; opacity: 0.72; margin-bottom: 1.5rem; }}
    code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.9em; }}
  </style>
</head>
<body>
  <main>
    <h1>Strivara Privacy Policy</h1>
    <p class="meta">Self-hosted fitness, activity &amp; health tracking platform (Web &amp; Strivara Mobile)</p>

    <h2>1. Self-Hosted Data Ownership</h2>
    <p>
      Strivara is a self-hosted application operated by the instance administrator.
      All account details, workouts, GPS tracks, sensor telemetry, and health metrics are stored
      exclusively on this server and on your own devices. Your data is never sold, rented, or
      shared with advertisers, data brokers, external AI/ML training pipelines, or unauthorized
      third parties.
    </p>

    <h2>2. Strivara Mobile — GPS Location &amp; Bluetooth (BLE) Sensors</h2>
    <p>
      When you record workouts using the Strivara Mobile companion app, the app requests only the
      device permissions required for live workout tracking:
    </p>
    <ul>
      <li><strong>Precise GPS Location (foreground &amp; background):</strong> collected solely while you actively record an outdoor workout so your route, distance, elevation, and pace remain accurate even when the screen is off or the app is in the background.</li>
      <li><strong>Bluetooth Low Energy (BLE) Sensors:</strong> connects to compatible fitness sensors (such as heart-rate monitors and cadence/speed sensors) to record live telemetry during workouts.</li>
    </ul>

    <h2>3. Bidirectional Android Health Connect Integration</h2>
    <p>
      On Android devices, Strivara Mobile offers an optional, user-initiated, bidirectional
      <strong>Android Health Connect</strong> integration:
    </p>
    <ul>
      <li><strong>Read from Health Connect:</strong> with your explicit permission, Strivara reads exercise sessions, GPS exercise routes, heart-rate samples, step counts, distance, and active calories to display and sync them with your self-hosted Strivara server.</li>
      <li><strong>Write to Health Connect:</strong> with your explicit permission, workouts recorded directly in Strivara Mobile can be written back to Android Health Connect so your training log stays consistent across your device.</li>
    </ul>

    <h2>4. Google Health API v4 &amp; Third-Party Integrations</h2>
    <p>
      You may optionally connect external services to your Strivara server account, including
      <strong>Google Health API v4</strong> (Fitbit / Google Health workouts, GPS routes, and health
      metrics), <strong>Garmin Connect</strong>, <strong>Strava</strong>, and <strong>OmroLog</strong>.
      When you connect Google Health API v4 via OAuth 2.0, Strivara requests only the scopes needed
      for your chosen features:
    </p>
    <ul>
      <li><strong>Activity &amp; Fitness:</strong> exercise sessions and workout types.</li>
      <li><strong>Location:</strong> GPS route exports (TCX) for recorded workouts.</li>
      <li><strong>Health Metrics:</strong> heart-rate and related health measurements associated with your account.</li>
    </ul>

    <h2>5. Limited Use Disclosure (Google API Services &amp; Health Connect)</h2>
    <p>
      Strivara&rsquo;s use and transfer of information received from Google APIs adheres to the
      <strong>Google API Services User Data Policy</strong>, including the
      <strong>Limited Use requirements</strong>, and the
      <strong>Android Health Connect Permissions Policy</strong>. Health and fitness data obtained
      through Google Health API v4 or Android Health Connect is used exclusively to provide and
      improve user-facing fitness and health tracking features on your self-hosted Strivara
      instance. It is never used for serving advertisements, never sold, and never transferred to
      data brokers, external AI/ML services, or third parties except as necessary to operate your
      explicitly configured self-hosted server or as required by law.
    </p>

    <h2>6. Storage &amp; Security</h2>
    <p>
      OAuth 2.0 access tokens, refresh tokens, and per-user client credentials are encrypted
      at rest using symmetric Fernet encryption before being saved to the database. Traffic between
      Strivara Mobile, web browsers, and the server is protected in transit over HTTPS/TLS.
    </p>

    <h2>7. Data Retention, Revocation &amp; Full Account Deletion</h2>
    <p>
      You retain full control over your data and connected permissions at all times:
    </p>
    <ul>
      <li><strong>Revoke integrations:</strong> disconnect Google Health, Strava, or Garmin Connect at any time from <em>Settings &rarr; Integrations</em>, which immediately removes stored OAuth tokens from this server and attempts to revoke them with Google. You can also revoke access directly in your Google Account security settings or in Android Health Connect system settings.</li>
      <li><strong>Delete activities &amp; health records:</strong> individual workouts and health entries can be deleted directly inside Strivara at any time.</li>
      <li><strong>Full account &amp; data deletion:</strong> you may request complete deletion of your Strivara account and all associated personal data (profile, activities, GPS tracks, health metrics, media, and integration tokens) by contacting the instance administrator below (or via an administrator in <em>Settings &rarr; Users</em>). Deleted accounts and their associated data are permanently removed from the server.</li>
    </ul>

    <h2>8. Operator Contact</h2>
    <p>{contact_html}</p>
  </main>
</body>
</html>
"""


@router.get(
    "/privacy",
    include_in_schema=False,
    response_class=HTMLResponse,
)
def privacy_policy() -> HTMLResponse:
    """Serve a public, self-contained HTML privacy policy without authentication.

    Returns:
        HTMLResponse: Static privacy policy page for Google OAuth, Android Health
        Connect, Google Play Store verification, and direct browser visits.
    """
    return HTMLResponse(
        content=_render_privacy_policy_html(core_config.settings.PRIVACY_CONTACT_EMAIL),
        status_code=status.HTTP_200_OK,
    )


@router.get(
    "/{path:path}",
    include_in_schema=False,
    response_class=FileResponse,
)
def frontend_not_found(
    path: str,
) -> FileResponse:
    """
    Return the requested frontend asset or app index.

    Args:
        path (str): The requested resource path.

    Returns:
        Response: The frontend index file or the requested resource if found.

    Raises:
        HTTPException: If the requested resource is not found.
    """
    if "." in path.split("/")[-1]:
        result = core_utils.return_frontend_index(path)
        if result is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Resource not found",
            )
        return result

    result = core_utils.return_frontend_index("index.html")
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Frontend index not found",
        )
    return result

<div align="center">
  <img src="logo/brand_full_logo_dark_theme.png" width="600" height="250">

# Strivara

[![Release](https://img.shields.io/badge/version-1.0.3-blue.svg)](https://github.com/aicon/strivara/releases)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-green.svg)](LICENSE)
[![Docker Image](https://img.shields.io/badge/docker-ghcr.io%2Faicon%2Fstrivara-blue?logo=docker)](https://github.com/aicon/strivara/pkgs/container/strivara)
[![Documentation](https://img.shields.io/badge/docs-strivara--docs-brightgreen.svg)](https://aicon.github.io/strivara-docs/)
[![Support on Ko-fi](https://img.shields.io/badge/Ko--fi-Support-ff5e5b?logo=ko-fi)](https://ko-fi.com/aiconwg)

**A self-hosted fitness tracking service**

  <img src="demo_img/demo_dark.png" alt="Strivara Screenshot">
  <img src="demo_img/demo_light.png" alt="Strivara Screenshot">
</div>

## Try the Demo

Look around Strivara without installing it:

**Demo URL:** [https://demo-strivara.776515.xyz/](https://demo-strivara.776515.xyz/)

- **Username:** `demo`
- **Password:** `Demo-user-1!`
- **Calendar refresh:** Daily at 03:00 (Europe/Budapest)

> ⚠️ **Note:** The demo is view-only. Sign-in works, and changes are disabled. The 03:00 restart does not wipe the database: it moves the sample activities so the calendar stays in the last 60 days, with four of them in the past week. More sample recordings are added at the start of each week. Do not store important data here.

**Documentation:** [aicon.github.io/strivara-docs](https://aicon.github.io/strivara-docs/)

---
**Strivara** is a self-hosted, multi-user workout and health tracking platform built on the foundation of [Endurain](https://github.com/endurain-project/endurain). It gives you full ownership of your training logs, GPS tracks, and physiological data while adding a blood pressure log, an activity calendar, weather enrichment, route playback, SRTM elevation correction, and activity-to-daily-steps aggregation.

> **Ecosystem note:** This repository contains **Strivara Server** (backend API, web UI, import pipelines, and database). Native mobile recording is handled by the separate **Strivara Mobile** client, which can authenticate against and upload activities to your Strivara Server instance.

**A broader approach to devices:** Endurain’s sync path has long centered on Garmin Connect. Strivara keeps that foundation, and also aims to be useful when training data arrives from more than one brand. Garmin Connect and Strava imports are available today. Strava remains valuable for many athletes, but its newer API terms make continued third-party access harder and often paid; self-hosting Strivara can be one way to keep your own history without depending only on that platform. A Health Connect-based sync is planned next: the goal is to bring activity and health data into Strivara from watches and apps that can already share records with Health Connect on an Android phone. That path is still planned work and is not available yet; what can be imported will depend on each device, app, and the permissions granted. Over time, it should make Strivara a practical option for everyday use beyond a single-vendor Garmin workflow.

---

## Key Enhancements Over Endurain

Compared to upstream Endurain (evaluated against `v0.20.2` / `master`), Strivara Server adds and extends the following capabilities:

- **Home Activity Calendar:** Monthly calendar view on the home screen displaying sport-specific activity markers that link directly to each activity.
- **Automatic Activity Weather:** Background hourly weather lookup via Open-Meteo based on the activity's GPS start point and start time (weather condition, temperature, humidity, wind).
- **Interactive Route Replay:** Animated playback with play/pause, timeline scrubbing, selectable speed, place name display, bidirectional chart-to-map scrubbing, and a tilted perspective camera view during playback *(camera tilt only, not 3D terrain mesh rendering)*.
- **FABDEM Elevation Correction & Bootstrap:** Detects GPS elevation spikes and slow flat-terrain elevation drift, replacing suspect GPS elevation with local FABDEM terrain tiles when available. Automatically bootstraps terrain tiles on startup (defaulting to Hungary / 28 tiles, configurable to Central Europe, or disableable).
- **Recording Device Detection:** Extracts device names from FIT, TCX, and GPX files when present and displays them on the activity header.
- **Sport-Specific Metric Cards:** Dynamic activity summary cards (moving and elapsed time, distance, pace/speed, elevation gain, heart rate, calories, power, and step count for foot activities) that automatically omit missing or hidden fields.
- **Activity File Download:** Owners can download the preserved original FIT/TCX/GPX file, or a GPX file generated from stored GPS/sensor streams when the original file is unavailable.
- **Activity-to-Steps Aggregation:** Contributes steps from walking, running, and similar foot activities toward daily step totals without duplicating days already covered by manual entries or Garmin totals, and automatically rolls back the contribution if the activity is deleted.
- **Blood Pressure Log & External Ingest API:** Dedicated blood pressure tracking with systolic/diastolic values, pulse, timestamp, optional weight, arrhythmia flag, age-adjusted informational classification, chart view, and a scrollable history list. Supports programmatic create/update/delete via `health:write` API keys and external IDs.
- **Import Resilience & Session Polish:** Cross-source and concurrent duplicate detection, duplicate protection on repeated full-account restores, preservation of activities even when some calculated metrics are missing, a 30-day default refresh session lifetime, and live release version display in the footer.
- **Optimized Home Feed:** Loads 10 activities per page with duplicate filtering, concurrent fetch prevention, and lightweight feed cards that skip full gallery lookups.

---

## Features

### Accounts, Security & Administration
- Local accounts with password login, plus email verification and password reset *(when SMTP is configured)*.
- Two-factor authentication (TOTP via authenticator apps) and persistent sessions (30-day default refresh lifetime).
- External OIDC/OAuth2 provider configuration (admin-managed) and user account linking.
- Scoped API keys (e.g., `health:write` for external health data ingestion).
- Admin interface for user management, registration controls, public link visibility, and server settings.
- Per-user preferences for language, measurement units, timezone, first day of the week, and appearance.

### Activity Ingestion & Sync
- **Manual Entry & File Upload:** Log activities manually or upload `FIT`, `GPX`, `TCX`, and compressed/ZIP files directly from the UI.
- **Bulk Import:** Process uploaded ZIP archives or server-side per-user import directories in the background with status and error tracking.
- **Strava Integration:** One-way sync to pull activities and gear *from* Strava (Strivara does not upload activities back to Strava), plus a dedicated importer for full Strava account export archives (activities, bikes, shoes, metadata, and attached photos).
- **Garmin Connect Integration:** Syncs activities, gear, and available health metrics.
- **Deduplication:** Identifies matching activities across sources using source IDs, file content, and activity metadata.

### Activity Analysis & Maps
- Searchable, filterable activity list with sport and time-period summaries.
- Detailed activity view featuring interactive maps, charts, laps/splits, workout steps, strength sets, photo gallery, gear assignment, start location city/country resolution, and links back to Strava/Garmin records.
- Route playback with tilted perspective camera, speed control, timeline scrubber, and synchronized chart hovering.
- Automated background weather enrichment (Open-Meteo) and DEM-assisted elevation cleanup.

### Health Tracking
Track daily trends with chronological lists, charts, and goals/manual entry where applicable:
- **Blood Pressure:** Systolic, diastolic, pulse, optional weight, arrhythmia flag, and age-adjusted informational category.
- **Sleep & Recovery:** Sleep duration, sleep-derived resting heart rate, and HRV status classification *(when provided by the source data; HRV is represented as a sleep-linked status rather than a standalone HRV measurement interface)*.
- **Daily Steps:** Combined from manual logs, Garmin sync, and eligible foot activities.
- **Weight & Body Composition:** Weight tracking with optional body fat percentage and muscle mass *(depending on data source)*.
- **Additional Logs:** Fasting, water intake, and bowel movements.

### Gear, Goals & Social Privacy
- **Gear & Components:** Track shoes, bikes, and individual components linked to sports and activities.
- **Goals:** Create and monitor personal training goals.
- **Social Feed & Notifications:** Follow users, manage follow requests, switch between personal and followed feeds, and view notifications *(no likes or comments)*.
- **Granular Privacy:** Set activity visibility to private, followers-only, or public *(subject to server admin settings)*, and hide individual fields on shared views—including start time, location/map, heart rate, power, elevation, pace, laps, workout steps, and gear *(uses field-level hiding rather than coordinate-based privacy radius zones)*.

### Backup & Data Portability
- **Full Account Export & Restore:** Export your account archive (activities, source files/media, gear, profile, and account data) and restore it later into Strivara with duplicate protection. *(Kept distinct from activity-only file imports.)*

---

## Self-Hosting & Deployment

Strivara Server runs as a containerized stack with persistent mounted storage for your database, uploaded media/source files, and terrain data.

### Quick Start

1. Clone the Strivara Server repository and create the local configuration files:
   ```bash
   git clone https://github.com/aicon/strivara.git
   cd strivara
   cp docker-compose.yml.example docker-compose.yml
   cp .env.example .env
   ```

2. Edit `.env` before starting. Replace the example values for `DB_PASSWORD`, `POSTGRES_PASSWORD`, `SECRET_KEY`, and `FERNET_KEY` with secure values. The two database password values must match. Set `STRIVARA_HOST` to the address people will use to reach your server.

3. Start Strivara:
   ```bash
   docker compose up -d
   ```

4. Open `http://localhost:8080` on the server itself, or replace `localhost` with the server's address. For an internet-facing installation, configure a domain and HTTPS through a reverse proxy before inviting users.

---

> [!NOTE]
> Strivara is a personal hobby project that I develop in my spare time, primarily for my own use. I am glad to share it with others who may find it useful, but I cannot provide customer support, guarantee individual assistance, or take on custom feature requests. Contributions are entirely voluntary and do not imply support, priority, or influence over the direction of the project.

---

## Support

Strivara is a free, non-profit hobby project. If you enjoy it, you can help cover the one-time $25 Google Play Developer fee to bring the Android app to the Play Store!

From January 2027, Google tightens installation on certified Android devices: the straightforward path is the Play Store, and installing an APK another way becomes a much harder, limited flow. Support now is what keeps phone updates installable after that change. Play closed-test volunteers are needed too.

- Download the signed `.apk` from [GitHub Releases](https://github.com/aicon/strivara-mobile/releases).
- Track and install those releases with [Obtainium](https://apps.obtainium.imranr.dev/redirect?r=obtainium://add/https%3A%2F%2Fgithub.com%2Faicon%2Fstrivara-mobile). Obtainium itself is available from [obtainium.imranr.dev](https://obtainium.imranr.dev/).
- Sponsors can help on [Ko-fi](https://ko-fi.com/aiconwg). Testers can say they are available by opening an issue on [aicon/strivara-mobile](https://github.com/aicon/strivara-mobile/issues).

[![Support on Ko-fi](https://img.shields.io/badge/Ko--fi-Support-ff5e5b?style=for-the-badge&logo=ko-fi)](https://ko-fi.com/aiconwg)

---

## License & AGPL Compliance

Strivara is licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)**.

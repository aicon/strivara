<div align="center">
  <p>
    <img class="index-logo" src="assets/brand_logo_light_theme.png" width="150" height="150">
  </p>

  <p>
    <a href="https://translate.codeberg.org/engage/strivara/"><img src="https://translate.codeberg.org/widget/strivara/svg-badge.svg" alt="Translation status"></a>
    </a>
    <img src="https://img.shields.io/badge/license-AGPL%20v3-blue" alt="License">
    <a href="https://github.com/aicon/strivara/releases">
      <img src="https://img.shields.io/github/v/release/strivara-project/strivara?label=release&color=blue" alt="Latest Release">
    </a>
    <a href="https://github.com/aicon/strivara">
      <img src="https://img.shields.io/github/stars/strivara-project/strivara?label=stars&logo=github" alt="Stars">
    </a>
    <a href="https://github.com/aicon/strivara/blob/master/TRADEMARK.md">
      <img src="https://img.shields.io/badge/trademark-Strivara%E2%84%A2-blue" alt="Trademark Policy">
    </a>
  </p>

  <h2>
      Strivara
  </h2>
  <p>
    A self-hosted fitness tracking service - <a href="https://fosstodon.org/@strivara">Mastodon profile</a> - <a href="https://bsky.app/profile/strivara.bsky.social">Bluesky profile</a> - <a href="https://discord.gg/6VUjUq2uZR">Discord server</a> - <a href="https://www.linkedin.com/company/strivara">LinkedIn page</a> - <a href="#newsletter">Newsletter</a>
  </p>
</div>

## 🚀 Try the Demo

Experience Strivara without installation:

**Demo URL:** [https://demo.strivara.local](https://demo.strivara.local)

- **Username:** `admin`
- **Password:** `admin`
- **Reset Schedule:** Daily at midnight (Europe/Lisbon timezone)

!!! warning "Demo Environment"
    The demo environment resets every day at midnight. Do not store important data or expect persistence.

## What is Strivara?

Strivara is a self-hosted fitness tracking service designed to give users full control over their data and hosting environment. Built with:

- **Frontend:** Vue.js 3 with TypeScript, Tailwind CSS and shadcn-vue components, with Pinia and TanStack Query for state management
- **Backend:** Python FastAPI, Alembic, SQLAlchemy, stravalib and python-garminconnect for Strava and Garmin Connect integration, gpxpy, tcxreader and fitdecode for .gpx, .tcx and .fit file import respectively 
- **Database:** PostgreSQL for efficient data management

To deploy Strivara, a Docker image is available, and a comprehensive example can be found in the "docker-compose.yml.example" file provided in the project repository. Configuration is facilitated through environment variables, ensuring flexibility and ease of customization.

## Developer's note

As a non-professional developer, my journey with Strivara involved learning and implementing new technologies and concepts, with invaluable assistance from GitHub Copilot and ChatGPT. The primary motivation behind this project was to gain hands-on experience and expand my understanding of modern development practices. Second motivation is that I'm an amateur triathlete and I want to keep track of my gear and gear components usage.

If you have any recommendations or insights on improving any aspect of Strivara, whether related to technology choices, user experience, or any other relevant area, I would greatly appreciate your input. The goal is to create a reliable and user-friendly fitness tracking solution that caters to the needs of individuals who prefer self-hosted applications. Your constructive feedback will undoubtedly contribute to the refinement of Strivara.

## Features

Strivara currently supports:

- Multi-user functionality with admin and user profiles adaptable interfaces
- Activity import via manual or bulk upload (.gpx, .tcx and .fit files. .fit files are preferred)
- Strava integration for syncing activities and gear
- Garmin Connect integration for syncing activities, gear and body composition
- Activity feeds and statistics (week/month)
- Basic activity privacy settings
- Gear tracking (wetsuits, bicycles, shoes, racquets, skis, snowboards)
- Gear component tracking (e.g., track when components like bike chains need replacing)
- Default gear for activity types
- User pages with stats and activity histories
- Follower features (view activities)
- Multi-language support
- Imperial and metric units support
- Dark/light theme switcher
- Third-party app support
- Weight, steps and sleep logging
- Notification system
- Define and track goals
- MFA TOTP support
- Password reset through email link. Sends emails through the configured SMTP server
- Sign-up with configurable email verification and admin approval
- SSO support (OIDC/SAML)

## Planned features

Please visit the [ROADMAP.md file on GitHub](https://github.com/aicon/strivara/blob/master/ROADMAP.md).

## Contributing

Contributions are welcomed! Please open an issue to discuss any changes or improvements before submitting a PR. Check out the [Contributing Guidelines](https://github.com/aicon/strivara/blob/master/CONTRIBUTING.md) for more details.

## License

This project is licensed under the AGPL-3.0 or later License.

## Help translate

Strivara has multi-language support, and you can help translate it into more languages via [Codeberg Translate](https://translate.codeberg.org/projects/strivara/). 

Currently supported in:

 - Catalan by [@rubenixnagios](https://github.com/rubenixnagios)
 - Chinese Simplified
 - Chinese Traditional
 - German by [@ThreeCO](https://github.com/ThreeCO)
 - French (FR) [@gwenvador](https://github.com/gwenvador)
 - GALICIAN (GL)
 - Dutch (NL) [@woutvanderaa](https://github.com/woutvanderaa)
 - Portuguese (PT)
 - Slovenian (SL) [@thehijacker](https://github.com/thehijacker)
 - Spanish (ES) [@rgmelkor](https://github.com/rgmelkor) and [@tinchodin](https://github.com/tinchodin)
 - English (US)

## Branding & origin

Strivara is an independent brand derived from AGPL-licensed Endurain® code.
See [TRADEMARK.md](https://github.com/aicon/strivara/blob/master/TRADEMARK.md).
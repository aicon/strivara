> [!NOTE]
> **Strivara** is an independent AGPL-3.0 product derived from
> [endurain-project/endurain](https://github.com/endurain-project/endurain) v0.20.2.
> It is **not** the official Endurain project. Endurain® is a registered trademark
> of João Vitória Silva. See [`TRADEMARK.md`](./TRADEMARK.md) and [`FORK.md`](./FORK.md).

<div align="center">
  <img src="logo/brand_logo_dark_theme.png" width="128" height="128" alt="Strivara">

  # Strivara

  [![License](https://img.shields.io/badge/license-AGPL%20v3-blue)](./LICENSE)
  [![Image](https://img.shields.io/badge/ghcr.io-aicon%2Fstrivara-blue)](https://github.com/aicon/strivara/pkgs/container/strivara)

  **Self-hosted fitness tracking stack**  
  Docker: `ghcr.io/aicon/strivara:0.20.2` · `ghcr.io/aicon/strivara:latest`
</div>

## Quick start

```bash
cp docker-compose.yml.example docker-compose.yml
# set STRIVARA_HOST, DB_*, secrets in .env
docker compose up -d
```

Default compose service image: `ghcr.io/aicon/strivara:latest`.

## Docs & origin

- Product notes / fork history: [`FORK.md`](./FORK.md)
- Branding & AGPL origin: [`TRADEMARK.md`](./TRADEMARK.md)
- Upstream Endurain docs (reference): https://docs.endurain.com

## License

AGPL-3.0 — see [`LICENSE`](./LICENSE).

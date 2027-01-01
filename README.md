# Homelab

The IaC and config for a home server: one Linux machine running each app as a separate Docker Compose stack. [Komodo](https://komo.do) deploys the stacks, Renovate updates them, and a Cloudflare Tunnel with Traefik serves them.

This repo is public. Secrets, the domain, email addresses, subdomains and other identifying values are never committed. Config refers to them as variables.

## How it works

- **Komodo** runs every stack, the scheduled jobs and the nightly backups. Its config is the TOML in `komodo/`, applied by a Resource Sync that also deletes anything in Komodo that isn't in those files.
- **This repo deploys itself.** Every push to `main` runs the checks in `.github/workflows/validate.yml`. Once they pass, a `deploy` job asks Komodo to run the `homelab-deploy` Procedure, which runs the sync and redeploys whichever stacks changed. Pull requests never deploy.
- **Renovate** keeps image versions current. Most minor and patch updates merge themselves between 02:00 and 06:00, once they're a day old. Most major updates, and images that need more care, come as pull requests to merge by hand. `renovate.json` says which images those are.
- **First-party apps** keep their compose file in their own repo, and their CI pushes images to GHCR. Komodo's `cd-poll` Procedure checks every 5 minutes for new images and compose changes and deploys them.
- **Ingress:** one Cloudflare Tunnel sends every subdomain to Traefik, which routes by hostname. Cloudflare Access puts a login in front of every app, except those in `apps_without_access` in `terraform/cloudflare/variables.tf`, which have only their own. No ports are open on the router or the server.
- **Logs and alerts:** Grafana Alloy sends every container's logs to Loki, which keeps them for 30 days, and Grafana has the dashboards. Alerts from Komodo and Grafana go to Telegram, through the internal `ntfy-to-telegram` service.

The stacks:

| Stack              | Services                                         | Deployed by                             |
| ------------------ | ------------------------------------------------ | --------------------------------------- |
| `komodo`           | core, periphery, ferretdb, postgres              | By hand, with `docker compose`          |
| `ingress`          | cloudflared, traefik, whoami                     | `homelab-deploy`                        |
| `observability`    | socket-proxy, alloy, loki, grafana               | `homelab-deploy`                        |
| `ntfy-to-telegram` | ntfy-to-telegram, internal only, for alerts      | `homelab-deploy`                        |
| `nginx`            | web, an example third-party app                  | `homelab-deploy`                        |
| `linkwarden`       | linkwarden, postgres, meilisearch                | `homelab-deploy`                        |
| `bentopdf`         | bentopdf                                         | `homelab-deploy`                        |
| `job-hello`        | hello, an example container job                  | Never: its Procedure runs it once a day |
| `recipe-manager`   | web, postgres, calendar-sync (its job)           | `cd-poll`                               |
| `task-planner`     | api                                              | `cd-poll`                               |

## Where things live

| Path                             | Contents                                             |
| -------------------------------- | ---------------------------------------------------- |
| `stacks/<stack>/`                | Compose files and config for the core stacks         |
| `stacks/apps/<app>/`             | Compose files for third-party apps                   |
| `jobs/<job>/`                    | Compose files for scheduled container jobs           |
| `komodo/`                        | Komodo resources as TOML, applied by a Resource Sync |
| `terraform/cloudflare/`          | Cloudflare Access, tunnel and wildcard DNS record    |
| `scripts/`                       | Backup scripts, config and stack tests, public guard |
| `docs/`                          | Guides and decisions                                 |
| `.github/workflows/validate.yml` | Checks run on every push and pull request            |

On the server, app data lives in `/srv/data/<app>/` or in named Docker volumes, backups in `/srv/backups/`, Komodo's env files in `/etc/komodo/env/`, and Komodo's clones of repos under `/etc/komodo/`.

## Documents

- [docs/SETUP.md](docs/SETUP.md): setting up the server from scratch, then updates, jobs, backups, alerts, secrets and the handover checklist.
- [docs/ADDING-AN-APP.md](docs/ADDING-AN-APP.md): adding, changing, rolling back and removing an app, its jobs, backups and secrets.
- [docs/RESTORE.md](docs/RESTORE.md): restoring each kind of backup, and Komodo itself.
- [docs/DECISIONS.md](docs/DECISIONS.md): where the build differs from the original plan, and why.

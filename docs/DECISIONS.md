# Decisions

Where the build differs from the original plan, and why.

## 2026-12-20: the Resource Sync uses delete mode, not managed mode

The plan was one sync over the whole `komodo/` directory, in managed mode so that UI edits are committed back to the repo. In Komodo v2.4.0, managed mode can only commit to a single `.toml` file. It refuses a directory, and it rewrites the file from the database, which would lose comments that Renovate needs.

`komodo/` stays a directory, and the sync sets `delete = true` instead of `managed = true`. Running it has the same effect as managed mode, including deleting resources that aren't in the files. UI edits aren't committed, and the next sync overwrites them, so changes are made in the files. The GitHub token needs only read access.

The sync also declares itself, in `komodo/sync.toml`. In delete mode a sync that isn't in its own files reports an error on every run.

## 2026-12-20: Komodo isn't redeployed by Komodo

Periphery runs inside the `komodo` stack. A redeploy runs `docker compose up` inside the Periphery container, so replacing that container kills the command partway through and can leave Komodo down.

The `komodo` stack is in `komodo/stacks-core.toml` with `deploy = false`, for status, logs and alerts only. It must stay out of the `homelab-deploy` pattern, and its images must not automerge in Renovate. Updates are applied by hand, as described in the README.

## 2026-12-20: the `komodo` stack creates the `ingress` network

The plan had the `ingress` stack create it. Core joins this network, and Komodo has to be running before it can deploy the `ingress` stack, so the `komodo` stack creates it, with a fixed subnet. Other stacks list it as external.

## 2026-12-20: CI uses exactly `/execute`, and the rest of Komodo's API stays with the wildcard Access application

The plan had one Access application on `komodo.<DOMAIN>/execute*` that accepts only the CI service token. Komodo's UI sends its own actions to `/execute/<type>` on the same hostname, so every button that runs something would have been blocked.

Komodo also accepts executions at `/execute` itself, with the type in the request body, and the UI doesn't use that. The CI application covers only `/execute`. Access paths also cover everything below them, so `/execute/*` is added to the wildcard application as a second hostname, which is more specific and keeps the UI on its normal login.

## 2026-12-20: the `ingress` stack lists its Traefik files and always recreates its containers

Komodo only checks the compose and env files for changes. Traefik's config is mounted from the repo, so a change to it alone wouldn't be pulled to the server. Every file in `stacks/ingress/traefik/` is therefore listed under `config_files` in `komodo/stacks-core.toml`, and a change restarts Traefik. Komodo doesn't accept a directory there, so adding an app means adding its route file to this list too.

If the Resource Sync deploys the change first, it runs a plain `docker compose up`, which leaves Traefik running with its old static config, and Komodo then records the change as deployed. `force_recreate = true` prevents that. The cost is a few seconds without ingress on each deploy of this stack.

The `observability` stack does the same for its Alloy, Loki and Grafana config.

## 2026-12-20: the socket proxy is in the `observability` stack and uses a different image

The plan put `socket-proxy` in the `ingress` stack, on the `observability_default` network. Only Alloy uses it, and the first sync deploys both stacks at the same time, so `ingress` could fail because that network didn't exist yet. It is now in the `observability` stack, on an internal network that only it and Alloy join.

Tecnativa no longer publishes version tags for `docker-socket-proxy`, so the image is `wollomatic/socket-proxy`, which does. It also allows individual API paths rather than whole sections. Alloy can list containers and networks, inspect a container and read its logs. It can't use `EVENTS` or `INFO`, which the plan allowed but Alloy doesn't need, or copy files out of containers.

## 2026-12-20: how the "no logs for 30 minutes" alert works

A query for an app that has stopped logging returns nothing, so there is no value to alert on. The rule looks for apps that logged in the last 24 hours but not in the last 30 minutes. It fires 35 to 40 minutes after the last line, and clears when the app logs again or after 24 hours.

- Stacks named `job-*` are left out, because they run and exit.
- An app that is normally quiet also triggers it, for example `ingress` when nobody visits. Add such apps to the exclusion in `rules.yaml`.
- A removed app triggers it until 24 hours after its last line.
- It works per stack, so it misses one silent service in a stack that is still logging.

## 2026-12-20: the Platform dashboard doesn't show scheduled Komodo runs

Komodo Core logs the actions it receives through its UI and API, including deploys by homelab CI. It doesn't log the Procedures it starts on a schedule, or the steps inside a Procedure. The dashboard shows job runs through the container jobs' own logs instead. Komodo's UI has the full history.

## 2026-12-20: Cloudflare is set up with Terraform

The plan had these as dashboard steps. `terraform/cloudflare/` now creates the same Access applications, service token, tunnel and wildcard DNS record, in an order that puts Access in place first. State stays on the machine that runs it, because it contains secrets and this repo is public. CI doesn't run Terraform.

Choosing a Zero Trust team name and creating the API token are still done in the dashboard. Existing DNS records aren't in Terraform, so it can't change them.

## 2026-12-20: `cd-poll` deploys own apps every 5 minutes, instead of using Auto Update

The plan had `cd-poll` run `BatchDeployStackIfChanged`, then `GlobalAutoUpdate` for stacks with Auto Update on. In Komodo v2.4.0, `GlobalAutoUpdate` reuses an image digest it looked up in the last 10 minutes, so a new `:main` image would go live 10 to 15 minutes after the push, not about 5.

This is the plan's fallback for `cd-poll`, with one change. Its only stage runs `BatchDeployStack` on the own apps. Each deploy pulls the repo and runs `docker compose pull`, which always asks the registry, then `docker compose up -d`, which only recreates containers whose image or config changed. A separate `BatchPullStack` stage would pull every image twice, so it isn't used. Own-app stacks don't turn on Auto Update.

- New images and compose file changes both go live within about 5 minutes.
- Every image in an own app's compose file is checked every 5 minutes. Images that aren't the app's own, such as a database, use an exact version and `pull_policy: missing`, which also keeps Docker Hub's pull limits out of reach.
- Komodo records a deploy for each own app every 5 minutes, even when nothing changed.

## 2026-12-20: own apps' environments are changed, and rolled back, in their TOML files

The plan was to roll back an own app by setting `IMAGE_TAG` in its environment in Komodo's UI. The Resource Sync overwrites UI edits, so the next sync would undo the rollback. `IMAGE_TAG` is set in `komodo/apps/<app>.toml` instead, and the sync applies it.

## 2026-12-20: an own app is added in two commits

`ingress` can't deploy until the new app's network exists. The sync deploys every changed stack at the same time, so the app is deployed first, and its route and network entry are added in a second commit.

A Stack's `after` setting could order the two within one sync, but isn't used. With `after` listing the apps, the sync would redeploy `ingress` whenever one of them deploys through the sync, and its `force_recreate` cuts off every app for a few seconds each time. A failed app deploy would also stop `ingress` from deploying.

When a server is rebuilt, one sync deploys everything, so `ingress` fails on that first run and the sync has to be run again. The README says so.

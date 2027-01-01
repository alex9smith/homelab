# Decisions

Where the build differs from the original plan, and why.

## 2026-12-20: the Resource Sync uses delete mode, not managed mode

The plan was one sync over the whole `komodo/` directory, in managed mode so that UI edits are committed back to the repo. In Komodo v2.4.0, managed mode can only commit to a single `.toml` file. It refuses a directory, and it rewrites the file from the database, which would lose comments that Renovate needs.

`komodo/` stays a directory, and the sync sets `delete = true` instead of `managed = true`. Running it has the same effect as managed mode, including deleting resources that aren't in the files. UI edits aren't committed, and the next sync overwrites them, so changes are made in the files. The GitHub token needs only read access.

The sync also declares itself, in `komodo/sync.toml`. In delete mode a sync that isn't in its own files reports an error on every run.

## 2026-12-20: Komodo isn't redeployed by Komodo

Periphery runs inside the `komodo` stack. A redeploy runs `docker compose up` inside the Periphery container, so replacing that container kills the command partway through and can leave Komodo down.

The `komodo` stack is in `komodo/stacks-core.toml` with `deploy = false`, for status, logs and alerts only. It must stay out of the `homelab-stacks` pattern, and its images must not automerge in Renovate. Updates are applied by hand, as described in SETUP.md.

## 2026-12-20: the `komodo` stack creates the `ingress` network

The plan had the `ingress` stack create it. Core joins this network, and Komodo has to be running before it can deploy the `ingress` stack, so the `komodo` stack creates it, with a fixed subnet. Other stacks list it as external.

## 2026-12-20: CI uses exactly `/execute` and `/read`, and the rest of Komodo's API stays with the wildcard Access application

The plan had one Access application on `komodo.<DOMAIN>/execute*` that accepts only the CI service token. Komodo's UI sends its own actions to `/execute/<type>` on the same hostname, so every button that runs something would have been blocked.

Komodo also accepts executions at `/execute` itself, with the type in the request body, and the UI doesn't use that. The CI application covers only `/execute`. Access paths also cover everything below them, so `/execute/*` is added to the wildcard application as a second hostname, which is more specific and keeps the UI on its normal login.

Updated 2026-12-21: the deploy job also reads the result of its run, so `/read` is handled the same way. The CI application covers bare `/read`, which takes the type in the body like `/execute`, and the wildcard application covers `/read/*`, which the UI uses for every read.

## 2026-12-20: the `ingress` stack lists its Traefik files and always recreates its containers

Komodo only checks the compose and env files for changes. Traefik's config is mounted from the repo, so a change to it alone wouldn't be pulled to the server. Every file in `stacks/ingress/traefik/` is therefore listed under `config_files` in `komodo/stacks-core.toml`, and a change restarts Traefik. Komodo doesn't accept a directory there, so adding an app means adding its route file to this list too.

If the Resource Sync deploys the change first, it runs a plain `docker compose up`, which leaves Traefik running with its old static config, and Komodo then records the change as deployed. `force_recreate = true` prevents that. The cost is a few seconds without ingress on each deploy of this stack.

The `observability` stack does the same for its Alloy, Loki and Grafana config.

## 2026-12-20: the socket proxy is in the `observability` stack and uses a different image

The plan put `socket-proxy` in the `ingress` stack, on the `observability_default` network. Only Alloy uses it, and the first sync deploys both stacks at the same time, so `ingress` could fail because that network didn't exist yet. It is now in the `observability` stack, on an internal network that only it and Alloy join.

Tecnativa no longer publishes version tags for `docker-socket-proxy`, so the image is `wollomatic/socket-proxy`, which does. It also allows individual API paths rather than whole sections. Alloy can list containers and networks, inspect a container and read its logs. It can't use `EVENTS` or `INFO`, which the plan allowed but Alloy doesn't need, or copy files out of containers.

## 2026-12-20: how the "no logs for 30 minutes" alert works

A query for an app that has stopped logging returns nothing, so there is no value to alert on. The rule looks for apps that logged in the last 24 hours but not in the last 30 minutes. It fires 35 to 40 minutes after the last line. It clears within about 10 minutes of the app logging again, at the rule's next 5-minute evaluation and the notification policy's next 5-minute group interval, or 24 hours after the last line.

- Stacks named `job-*` are left out, because they run and exit.
- An app that is normally quiet would also trigger it. Updated 2026-12-22: `ingress` and `nginx` are left out too. Traefik only logs requests, and nginx only its access log, and the hourly nginx job doesn't run at night, so both would alert every night. Komodo's alerts still cover their containers stopping or crashing, which is the likelier failure. Other quiet apps are added to the same pattern, as ADDING-AN-APP.md says.
- A removed app triggers it until 24 hours after its last line.
- It works per stack, so it misses one silent service in a stack that is still logging.

## 2026-12-20: the Platform dashboard doesn't show scheduled Komodo runs

Komodo Core logs the actions it receives through its UI and API, including deploys by homelab CI. It doesn't log the Procedures it starts on a schedule, or the steps inside a Procedure. The dashboard shows job runs through the container jobs' own logs instead. Komodo's UI has the full history.

## 2026-12-20: Cloudflare is set up with Terraform

The plan had these as dashboard steps. `terraform/cloudflare/` now creates the same Access applications, service token, tunnel and wildcard DNS record, in an order that puts Access in place first. The CI application covers `/execute` and `/read` on Komodo's hostname, as described above. State stays on the machine that runs it, because it contains secrets and this repo is public. CI validates the files, but never plans or applies.

Choosing a Zero Trust team name and creating the API token are still done in the dashboard. Existing DNS records aren't in Terraform, so it can't change them.

## 2026-12-20: `cd-poll` deploys first-party apps every 5 minutes, instead of using Auto Update

The plan had `cd-poll` run `BatchDeployStackIfChanged`, then `GlobalAutoUpdate` for stacks with Auto Update on. In Komodo v2.4.0, `GlobalAutoUpdate` reuses an image digest it looked up in the last 10 minutes, so a new `:main` image would go live 10 to 15 minutes after the push, not about 5.

This is the plan's fallback for `cd-poll`, with one change. Its only stage runs `BatchDeployStack` on the first-party apps. Each deploy pulls the repo and runs `docker compose pull`, which always asks the registry, then `docker compose up -d`, which only recreates containers whose image or config changed. A separate `BatchPullStack` stage would pull every image twice, so it isn't used. First-party app stacks don't turn on Auto Update.

- New images and compose file changes both go live within about 5 minutes.
- Every image in a first-party app's compose file is checked every 5 minutes. Images that aren't the app's own, such as a database, use an exact version and `pull_policy: missing`, which also keeps Docker Hub's pull limits out of reach.
- Komodo records a deploy for each first-party app every 5 minutes, even when nothing changed.

## 2026-12-20: first-party apps' environments are changed, and rolled back, in their TOML files

The plan was to roll back a first-party app by setting `IMAGE_TAG` in its environment in Komodo's UI. The Resource Sync overwrites UI edits, so the next sync would undo the rollback. `IMAGE_TAG` is set in `komodo/apps/<app>.toml` instead, and the sync applies it.

## 2026-12-20: a first-party app is added in two commits

`ingress` can't deploy until the new app's network exists. The sync deploys every changed stack at the same time, so the app is deployed first, and its route and network entry are added in a second commit.

A Stack's `after` setting could order the two within one sync, but isn't used. With `after` listing the apps, the sync would redeploy `ingress` whenever one of them deploys through the sync, and its `force_recreate` cuts off every app for a few seconds each time. A failed app deploy would also stop `ingress` from deploying.

When a server is new or rebuilt, one sync deploys everything, so `ingress` usually fails on that first run and the sync has to be run again. SETUP.md says so.

Updated 2026-12-22: third-party apps are added the same way, and removing an app is the reverse, its route first and then the app. Deleting a Stack runs `docker compose down`, which can't remove the app's network while Traefik is still attached to it. ADDING-AN-APP.md has the steps.

## 2026-12-21: how the deploy job waits for `homelab-deploy`

In Komodo v2.4.0, `/execute` replies as soon as the run is recorded, with no option to wait. The job therefore takes the run's id from that reply and polls `GetUpdate` on `/read` every 10 seconds until the run is complete, then fails if Komodo reports it failed. It doesn't print the run's logs, because they can quote config, including the domain. For the same reason it never prints curl's or jq's error messages, which can name the host, or Komodo's error text, only exit codes and HTTP statuses.

- Komodo refuses a run of a Procedure that is already running, and sends no alert for it. The `homelab-deploy` concurrency group holds each job until its run has finished, so CI's own deploys never overlap. Before starting, the job also waits while `GetProcedureActionState` says a run is going, such as one started from Komodo's UI.
- The concurrency group uses `queue: max`, so waiting jobs queue up to 100 deep. With GitHub's default, only the last job to arrive waits and the others are cancelled. That job isn't always the newest commit's, because an older commit's checks can finish later, so the newest commit could go undeployed.
- The Procedure deploys the head of `main`, not the commit that passed its checks. So a job whose commit is no longer the head skips with a notice, reading the head with `git ls-remote` on the public repo, which needs no token. Otherwise it could deploy a newer commit that is still being checked, or that failed its checks. The newer commit's own job deploys it. A commit pushed while a run is going can still be deployed early, because the sync and then each stack deploy pull `main` again, so the window is as long as the run. A newer commit with no workflow run, such as one marked `[skip ci]`, makes the older job skip too, and nothing deploys until the next push or a manual run.
- The job waits up to 5 minutes for an earlier run started outside CI, and up to 15 minutes for its own run. Retries can add about 3 minutes to each wait and to starting the run, about 31 minutes in all, so GitHub stops it after 35. A run normally takes a minute or two, and longer when it pulls new images.
- A deploy that restarts `ingress` cuts the tunnel for a few seconds, while the job is polling. Each request is retried for up to about 3 minutes when it failed in a way that means it didn't reach Komodo, such as Cloudflare's 502 and 530. Reads are also retried after a timeout or a 429. `/execute` isn't, because the run may have started, and the job says so when it fails.

The job also needs `KOMODO_URL`, a sixth secret, because the domain can't be in this public repo. Until all the secrets exist, the job skips with a warning instead of failing on every push.

## 2026-12-21: the `homelab-ci` user and its permission are set in the UI

Komodo's sync files can't define users. Permissions could only be given through user groups, which the sync leaves out because this repo is public. SETUP.md lists the steps.

The user gets Execute on the `homelab-deploy` Procedure. A Procedure's stages run as Komodo's own procedure user, not as the user who started it, so this is enough to deploy. Execute includes Read, which lets the job read the Procedure's state and its own runs. Like every Komodo user, it can also read the values of variables that aren't marked secret, so anything identifying must be a secret variable.

By default, Komodo also lets every user create resources, with Write and Execute on what they create. homelab-ci could then create and run a Procedure of its own, which would run with the procedure user's rights. `KOMODO_DISABLE_NON_ADMIN_CREATE` turns that off. It is in `stacks/komodo/compose.yaml`, so it takes effect when Komodo is started from that file, at setup or at the next manual update. The CI Access application doesn't cover `/write` anyway.

## 2026-12-21: Renovate doesn't wait a day for Komodo and FerretDB images

Renovate only knows release dates for Docker Hub images. By default it holds back any update without a date, so it would never offer Komodo or FerretDB updates, which are on GHCR. Their rule sets `minimumReleaseAge` to `0 days`. They never automerge, so a pull request opens as soon as a version is out, and the owner decides when to merge it.

Other GHCR images keep the 1-day wait, so Renovate never offers their updates unless they get a rule too. Updated 2026-12-30: zizmor, Linkwarden and `ntfy-to-telegram` have one, and `ntfy-to-telegram`'s updates automerge (see its entry below). ADDING-AN-APP.md says how to handle a third-party app with one.

## 2026-12-21: how Renovate reads FerretDB's Postgres tags

Tags of `ghcr.io/ferretdb/postgres-documentdb` look like `17-0.107.0-ferretdb-2.7.0`. Renovate's Docker versioning reads that as version 17 with a fixed suffix, so it would never update it. A regex versioning rule reads the FerretDB version as the version, and keeps the Postgres major fixed, because changing that needs a database migration. Release candidates count as unstable, and tags without a FerretDB version are ignored. Both FerretDB images are grouped, so they come in one pull request, and so are Komodo's core and periphery. Merge it only when both images are on the same FerretDB version.

## 2026-12-21: Renovate never automerges the Cloudflare Terraform provider

Renovate also finds the provider version in `terraform/cloudflare/`. CI validates the Terraform files but never plans or applies, so an automerged bump would change the repo without changing Cloudflare, and the next manual apply would pick it up untested. Updates from the `terraform` manager always open a pull request, and the owner applies them by hand, as SETUP.md describes.

## 2026-12-21: nginx starts on 1.29.8

"One minor version behind the latest stable release" is 1.29, because the latest stable is 1.30. nginx uses odd minor versions for mainline and even ones for stable, so 1.29 was a mainline series, and 1.29.8 is its last release. Renovate moves to the highest version, which is currently the mainline 1.31 series, not stable 1.30. That's fine for an example app. A real app that has to stay on stable releases needs an `allowedVersions` rule in `renovate.json`.

## 2026-12-21: Komodo keeps Updates for 30 days

Komodo records an Update for every run and deploy, and keeps them forever by default. Once there is a first-party app, `cd-poll` adds one per first-party app every 5 minutes, about 288 a day each, plus its own run, so the database would keep growing. `KOMODO_KEEP_UPDATES_FOR_DAYS` is set to 30 in `stacks/komodo/compose.yaml`, which matches Loki's log retention. Komodo always keeps the latest run of each Procedure, Build, Repo and Action. It takes effect when Komodo is started from that file.

## 2026-12-21: Renovate never automerges GitHub Actions updates

Renovate also finds the actions in `.github/workflows/`, which are pinned to commit SHAs. They run in the checks that every deploy waits for, so an automerged update would run new third-party code there without anyone reading it, and a compromised action could make broken config pass. The `deploy` job, which holds the Komodo and Access secrets, uses no actions. Updates from the `github-actions` manager therefore always open a pull request, and the owner merges them by hand. Merging one deploys like any other push.

## 2026-12-22: how the scheduled jobs are set up

- **The HTTP job's Action lives with its app.** The `nginx-request` Action is in `komodo/apps/nginx.toml` with its Procedure, rather than in a separate `actions.toml`, so each job is defined in one place. The host-wide container job is in `procedures.toml`, as planned.
- **Container jobs aren't deployed.** `job-*` stacks have `deploy = false` and stay out of the `homelab-stacks` pattern. `BatchDeployStackIfChanged` would deploy a stack it has never deployed, which runs the job once and leaves an exited container. `RunStackService` pulls the repo before each run and Compose pulls a missing image, so changes to a job's compose file, including Renovate's, take effect at its next run. Its runs move the stack between down and running, so it has `send_alerts = false`, and failures alert through the Procedure.
- **A failed run fails the Procedure.** Komodo v2.4.0 fails a `RunStackService` when `docker compose run` exits non-zero, and a Procedure fails, and alerts, when one of its executions fails. So U7's fallback isn't needed. This is from Komodo's source, and still needs a forced failure on the server to confirm it.
- **The HTTP job sets `Host` through a custom client.** Actions run on Deno, whose `fetch` drops a `Host` header unless it comes from `Deno.createHttpClient({ allowHost: true })`, which is stable in the Deno 2.9.8 that Komodo 2.4.0 ships. Komodo Core reaches Traefik as `traefik` on the `ingress` network, the same name cloudflared uses. The Action's own failure alert is off, so a failure alerts once, from the Procedure.
- **The domain comes from the `DOMAIN` variable.** Komodo v2.4.0 fills in variables in an Action's script and its `arguments`. The hostname is passed as an argument, `nginx.[[DOMAIN]]`, because arguments are safely quoted into the script, and because Komodo would treat any double square brackets in the script as a variable.
- **Failures are forced with a variable.** Both jobs fail when a Komodo variable `JOBS_FORCE_FAIL` is `true`: the Action through its arguments, and the container through its Stack's environment. Komodo leaves a variable that doesn't exist as written, so the jobs run as normal without it, and the owner only creates it to test the alert. This uses the scheduled Procedures themselves, and changes nothing in the repo. A `command` override in the Procedure would have needed a commit to switch on and off.
- **Schedules.** The HTTP job runs every hour from 07:20 to 23:20 and the container job at 07:30, so neither runs during the nightly backups or Renovate's 02:00 to 06:00 automerge window, when a restart could make the HTTP job fail. The container job waits 10 seconds before exiting, because Alloy looks for new containers every 5 seconds.

## 2026-12-22: how the backups are set up

- **Komodo's database backup is a Procedure in `procedures.toml`.** Komodo normally creates a "Backup Core Database" Procedure, but its default resources are turned off, so `komodo-database-backup` runs `BackupCoreDatabase` at 01:15. Core runs `km database backup`, which writes a dated folder to `/backups`, mounted from `<BACKUP_ROOT>/komodo` since setup, and keeps the newest 14 complete ones.
- **The scripts run in the Periphery container.** Komodo v2.4.0 runs a Repo's on-pull command in Periphery, as root, from the root of the Repo's clone under `/etc/komodo/repos/`, with bash. Periphery's image has the Docker CLI, gzip and tar. It doesn't have the compose file's variables, so the scripts default to `/srv/backups`, and refuse to run if it doesn't exist, rather than writing backups inside the container. A failed on-pull command fails `PullRepo`, and so the Procedure. This is from Komodo's source, and still needs the forced failure on the server to confirm it.
- **The scripts find containers by their compose labels**, such as project `komodo` and service `postgres`, rather than by container name, and fail unless exactly one is running.
- **A dump counts as failed in more ways than the plan lists.** As well as a non-zero exit or an empty file, a gzipped file must pass `gzip --test` and contain something once unpacked, because gzip of nothing isn't empty. Postgres and MariaDB dumps must end with the closing comment their tools write when they finish. A dump is written to a `.partial` file, which only gets its dated name once it has passed, so a failed dump never looks like a good one.
- **14 of each kind are kept for each app.** "The newest 14 per app" is read as 14 nights, so an app with a database and a files backup keeps 14 of each. Pruning only touches files named by the scripts, so Komodo's dated folders in `<BACKUP_ROOT>/komodo` are left to Komodo, and the Postgres dump sits next to them.
- **Failures are forced with a variable,** as for the jobs. The Repo's environment has `BACKUP_FORCE_FAIL = [[BACKUP_FORCE_FAIL]]`, which Komodo writes to `.backup.env` in the clone before the on-pull command runs. `run-all.sh` reads only that line from the file, never runs it, and acts only on `true` or `empty`: every dump then exits with an error or writes nothing, which the normal checks catch. Any other value, including the text left as written when the variable doesn't exist, is ignored. The value isn't put into the on-pull command, where a quote in it could change the command that runs as root.
- **Two images are pinned by tag and digest in `lib.sh`:** `keinos/sqlite3` for SQLite backups and `alpine` for volume archives. They are only used by apps with those kinds of data, of which there are none yet. `keinos/sqlite3` is one person's image, and it runs as root with the app's data mounted read-write, so the digest pins exactly the image that was checked. Updated 2026-12-22: Renovate now updates both, and opens a pull request for `keinos/sqlite3` instead of merging it (see the handover follow-ups below). If an app's own container has `sqlite3`, an app script can use that through `docker exec` instead.
- **The Postgres dump of Komodo proves the postgres handler, and doesn't restore Komodo.** FerretDB keeps its catalog of collections and indexes in tables that belong to the DocumentDB extension, and the extension doesn't mark them for dumping, so `pg_dumpall` leaves out their rows. A restored copy has the collections' data but no catalog. Komodo is restored from its own backup, which `RESTORE.md` describes.
- **How the restore test works.** It uses Komodo's own Postgres image, because the dump needs the DocumentDB extension. The image's setup scripts would create the extension, and the roles and tables that come with it, before the restore, which the dump expects to create itself. So `RESTORE.md` starts the image without them and passes the libraries they would load as options. Creating the extension also schedules its pg_cron jobs, and pg_cron's job tables are marked for dumping, so the dump's rows for `cron.job` and `cron.job_run_details` would clash with the new ones. An `awk` filter leaves those rows out. The test compares row counts only for tables that don't belong to an extension. Updated 2026-12-29: the first run on the server stopped at a `GRANT` of a DocumentDB role made as `komodo`. Komodo's Postgres was created with that user, so it can grant any role, but the throwaway was created with `postgres`. The throwaway is now created with `komodo` too, and the filter also leaves out the dump's `CREATE ROLE komodo;`. With that, the dump restored without errors.
- **The backup folder is kept private.** `run-all.sh` removes group and other permissions from `<BACKUP_ROOT>` at each run, because Komodo's dated folders hold its whole database.
- **The times fall in the hour the clocks change.** 01:15 and 01:30 Europe/London don't happen on the night the clocks go forward, and happen twice on the night they go back, so those backups may be skipped or run twice. This is accepted, because the plan fixes the times.
- **Komodo's compose file didn't need changing.** It has mounted `<BACKUP_ROOT>` and `<DATA_ROOT>` into Periphery at the same paths, and `<BACKUP_ROOT>/komodo` into Core, since setup.

## 2026-12-22: how the alerts are set up

Updated 2026-12-30: alerts now go to `ntfy-to-telegram` instead of ntfy.sh. What this entry says about the URL, ntfy seeing the domain, and the topic letting people read alerts no longer applies. See [the newer entry](#2026-12-30-ntfy-to-telegram-is-an-internal-core-stack).

- **Komodo's alerter is in the sync's files, and the topic isn't.** `komodo/alerters.toml` declares the `ntfy` alerter, with Komodo's Ntfy endpoint type, so U9's fallback isn't needed. Its URL is `https://ntfy.sh/[[NTFY_TOPIC]]`. Komodo v2.4.0 fills in variables and secrets in an alerter's URL each time it sends, and keeps the URL encrypted and redacted in its logs, which its docs recommend for exactly this. `NTFY_TOPIC` is a secret variable, created in the UI like the others.
- **Komodo has no alert type for a failed deploy or sync.** Deploys and syncs reach the server through `homelab-deploy` and `cd-poll`, so they alert as `ProcedureFailed`, as the jobs and backups do. A deploy or sync started by hand from the UI that fails doesn't alert, and its page shows the failure. The alerter sends stack state changes and failed healthchecks, failed Procedures and Actions, the server or its Docker being unreachable, and memory and disk usage. It leaves out CPU, which spikes during image pulls, image update notices, because Renovate handles updates, sync pending notices, because `homelab-deploy` applies every push to `main` anyway, and version mismatches, because Komodo's two images are updated together by hand.
- **Thresholds.** Disk alerts open at 85%, as planned, and become critical at 95%. Memory alerts open at 90% and become critical at 95%, because Komodo's default of 75% would be normal on this server. Komodo counts memory in use without the page cache. Komodo only checked the disk Docker runs on, so Periphery now also checks the disks of `/srv/data` and `/srv/backups`. That's in `stacks/komodo/compose.yaml`, so it takes effect when Komodo is restarted by hand, as SETUP.md says.
- **Grafana posts to ntfy through a webhook.** Grafana 13.4 has no ntfy integration. Its webhook contact point posts to the topic's URL, with a custom payload written by a provisioned template, because ntfy shows the body as the message and Grafana's default JSON would be unreadable. The template writes one line per alert, from its summary. When a rule can't query Loki, Grafana 13.4 sends an alert named `DatasourceError` (or `DatasourceNoData`) that keeps the rule's annotations, so its summary would read `<no value> logged ...` and look like an app's problem. The template checks for those names first, and writes the name, the rule's title and Grafana's error instead. One file holds the template, the contact point and the notification policy, which sends every alert to ntfy, grouped by rule and app, and repeats one still firing every 12 hours.
- **Grafana's topic comes from its environment.** Grafana fills in `$NTFY_TOPIC` in provisioning files from its environment, and the observability Stack sets that from the `[[NTFY_TOPIC]]` variable, as it does for the admin password. Grafana stores the URL it filled in, topic included, unencrypted in its database. The webhook's URL field isn't one of Grafana's secure fields, so any Grafana user who can read contact points sees it, which includes Viewers and Editors by default. The owner is the only user, so this is accepted, but anyone given a Grafana login can read the alerts too. Its debug logs also print the URL, so Grafana's log level must stay at the default, info. Its errors redact the URL.
- **ntfy sees the domain.** Komodo's notifications link to Komodo's URL. That's accepted: only someone with the topic can read them.
- **If `NTFY_TOPIC` is missing,** Komodo leaves `[[NTFY_TOPIC]]` as written, in the alerter's URL and in Grafana's environment. ntfy refuses that as a topic name, so alerts fail to send rather than going to a public topic. Komodo's alerter picks up the variable at its next alert, and Grafana when the observability stack is next deployed, which SETUP.md's setup steps do.

## 2026-12-22: follow-ups from the observability and backup reviews

- **Grafana no longer downloads plugins at start.** Grafana 13.4 installs a list of plugins at every start, unpinned, and updates them to the latest version, including the Loki datasource, which is no longer part of Grafana's own code. `GF_PLUGINS_PREINSTALL_DISABLED` turns that off. The official image bundles Loki and the other datasources in `data/plugins-bundled`, so Grafana uses the bundled Loki, and plugins change only when Renovate updates the image. Updated 2026-12-22: the stack test in CI shows that the bundled Loki works, because Grafana has no internet access there and queries Loki with it. On the server, SETUP.md's setup step for alerts still removes any plugins downloaded before.
- **Secure cookies.** `GF_SECURITY_COOKIE_SECURE` is on, because browsers reach Grafana over HTTPS through Cloudflare, even though Traefik talks to it over HTTP.
- **Numeric log levels.** The error alert and the Apps overview's error panel also count `detected_level` 50 and 60, pino's error and fatal. Loki 3.7 keeps a numeric level as it is, so `50` never became `error`.
- **Traefik's access log drops query strings and headers.** `accessLog.fields.queryParameters.defaultMode: drop`, which Traefik 3.8.3 supports, logs each path without its query string, which can hold tokens. Headers are dropped explicitly too, because they hold Cloudflare Access tokens and cookies.
- **A wrong registry login stops a deploy.** The note to write that it "only logs a warning" didn't match Komodo v2.4.0. Its source shows that a deploy or image pull stops with an error at a failed registry login, and only `RunStackService`, which runs container jobs, ignores it. ADDING-AN-APP.md says that instead.
- **Komodo's restore puts Periphery's key back.** The restored database pins Periphery's old public key on the `home` Server, and Komodo v2.4.0 rejects a Periphery with another key until someone accepts it on the Server's page. So setup step 4 now saves `periphery.key` too, and `RESTORE.md` puts it back, or accepts the new key if it wasn't saved.
- **`prune` failures count.** `run-all.sh` calls `prune ... || failed+=(...)`, which turns off `set -e` inside the function, so a failed `rm` was ignored. Each step in `prune` now returns 1 when it fails.
- **The MariaDB and MongoDB restores read `*_PASSWORD_FILE`,** in the same order as `lib.sh`.

## 2026-12-22: handover follow-ups

- **CI checks the shell scripts with shellcheck.** The `ubuntu-26.04` runner image comes with shellcheck 0.11.0, so CI downloads nothing for it. It checks every `scripts/**/*.sh` file and follows `source` into `lib.sh`. `lib.sh` has no shebang, because it is only sourced, so a `shell=bash` directive tells shellcheck which shell it is written for.
- **Renovate updates images pinned outside compose files.** A regex manager finds every `image:tag@sha256:digest` in `scripts/backup/lib.sh`, `docs/SETUP.md` and `docs/RESTORE.md`, and the usual rules apply to it. `alpine` there is automerged like any minor or digest update. Changing only those files deploys nothing new, because no stack changes. `keinos/sqlite3` always opens a pull request, because it is one person's image and runs as root with an app's data. The `komodo-cli` image in `RESTORE.md` matches the Komodo rules, so it comes in the Komodo pull request and stays on the same version as Komodo, which its restore needs.

## 2026-12-22: `main` is protected by two rulesets, set up by hand

REQ-SC-1 asks for only the owner and the Renovate app to be able to push to `main`, with force pushes blocked. In a GitHub ruleset, an actor on the bypass list skips every rule in that ruleset, so one ruleset can't do both. `main: who can push` has Restrict updates, with the owner and Renovate on its bypass list. `main: no force pushes` has Block force pushes and Restrict deletions, with no bypass list, and GitHub applies both rulesets to `main`. Since May 2026, a repository ruleset can name an individual user as a bypass actor. Where GitHub doesn't offer that, SETUP.md falls back to the Repository admin role, which only the owner has.

Neither ruleset requires a pull request or passing checks. The owner pushes to `main` directly, as the plan intends, and Renovate's branch automerge pushes its branch to `main` once its own checks have passed, which is why it is on the bypass list. The `deploy` job waits for the checks on `main` anyway.

The rulesets aren't a file in this repo. GitHub can import a ruleset from JSON, but nothing here could apply one: CI has no admin token, by design, so the owner would still set it up by hand in GitHub's UI. SETUP.md lists those steps instead, with the Actions approval setting and the checks that only `main` deploys. They haven't been applied yet.

## 2026-12-22: how A12 searches Loki for secrets

Loki logs the text of every query it runs, Grafana logs the queries it sends to Loki, and Alloy sends both logs back to Loki. Grafana also keeps a history of Explore searches. Searching Loki for a whole secret would write it into the logs being checked. SETUP.md's A12 steps search for 16 characters from the middle of each secret instead, or a third of a short one. Any copy of the secret in the logs contains that part, and the rest of the value stays unknown. The query leaves out lines that contain the start of the query itself, so logged searches aren't taken for a leak. It does this for the plain text and for the URL-encoded form, which Loki logs when a request fails or times out. The ntfy topic is one of the secrets checked, because Grafana's debug logs would print it.

The plan's "known test secret value" is read as the real secrets, checked in part, rather than a separate test value. A test value would only show up in the logs if something used it, which would need a change to a stack.

## 2026-12-22: where the plan's uncertainties ended up

| #   | Outcome                                                                                                                                                                   |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| U1  | Not encountered yet: no upstream compose file is used.                                                                                                                   |
| U2  | Not checked. Using an upstream compose file at a release tag isn't set up, though `renovate.json` has its regex manager.                                                 |
| U3  | Covered as planned, by `homelab-deploy`'s second stage.                                                                                                                  |
| U4  | Fallback not needed, from Komodo's source: the HTTP job sets `Host` through Deno's client. Still to confirm on the server with A7.                                        |
| U5  | Fallback applied: Komodo isn't redeployed by Komodo.                                                                                                                     |
| U6  | Fallback applied before testing, changed to one `BatchDeployStack` stage, because of `GlobalAutoUpdate`'s 10-minute digest cache.                                         |
| U7  | Fallback not needed, from Komodo's source: a failed `RunStackService` fails its Procedure. Still to confirm on the server with A7.                                         |
| U8  | Field names follow Komodo v2.4.0. Managed mode is replaced by delete mode, as above. The first sync shows any field Komodo rejects.                                       |
| U9  | Fallback not needed: Komodo has an Ntfy endpoint type.                                                                                                                   |
| U10 | Applied for Komodo's and FerretDB's GHCR images, which have `minimumReleaseAge` set to `0 days` and never automerge. Others have been added since (see the 2026-12-21 entry on GHCR images). |

## 2026-12-22: the setup and running instructions are in SETUP.md, not the README

The plan puts the Cloudflare checklist, rollback, "Replacing ntfy" and the public guard's setup in `README.md`. The owner asked for a short README that says what the project is and how it works, so they are in `docs/SETUP.md` with the rest of the instructions, and the README links to it.

## 2026-12-22: CI checks that files which change together agree

Adding an app means editing about six files, and a forgotten one can go unnoticed: without a `config_files` entry or a place in the deploy pattern, later changes don't deploy and nothing fails. `scripts/check-config.py` compares them in the `config` job, so `homelab-deploy` doesn't run after a mismatch. It passes after each commit of adding and removing an app, as ADDING-AN-APP.md describes them.

- Every app's name has to be in the reserved subdomains as soon as it has a Stack, before it has a route.
- Files next to a job's compose file don't need `config_files`, because each run of a job pulls the whole repo. The `komodo` stack's don't either, because it is updated by hand.
- `cd-poll` has to list every first-party app with `deploy = true`. To stop an app, ADDING-AN-APP.md now sets `deploy = false` as well as taking it out of the pattern. Komodo v2.4.0's source shows that a sync deploys any stack with `deploy = true` that isn't running, so the next push would have started it again.

## 2026-12-22: CI enforces the rules for compose files

`scripts/check-config.py` also checks every service in `stacks/` and `jobs/` against the rules in ADDING-AN-APP.md, because a push to `main` deploys without review. A failure stops `homelab-deploy`, but not container jobs or the nightly backups, which pull `main` at each run. It reads the files as Docker Compose resolves them, with the values from each Stack's `environment`, so a path such as `DATA_DIR` is checked as it will be on the server.

- **An exact version** starts with three numbers, with an optional `v` or a leading major such as FerretDB's `17-`. `postgres` needs only two, because its releases have two. Anything else, including an image whose versions look different, is pinned by digest. A tag such as `traefik:v3.8` fails, because it moves to new patch versions.
- **Images can't use variables,** because Renovate couldn't update them and a dummy value could hide a moving tag. `build` isn't allowed either, because nothing checks or updates the images it builds from.
- **`extends` and `include` aren't allowed,** because the script and Renovate only read the compose files themselves. The script looks for those words as keys anywhere in the file, so an inline config or script that contains one has to go in its own file. Nor are variables called `HOME`, `PATH` or `DOCKER_CONFIG`, which the docker command needs from the caller, so their real values could end up in a message.
- **The Docker socket** can only be mounted by `periphery` and `socket-proxy`, which are named in the script. Mounting a folder that contains it, such as `/var/run`, fails for every service. So do `volumes_from` and joining another container with `container:`, which can pass the socket on. `service:` is allowed, because that service is in the same file and follows the same rules. Core stacks have no other exceptions.
- **`restart: unless-stopped`** is required in `stacks/`, except on a service that another one waits for with `condition: service_completed_successfully`, such as a migration. That is how Compose marks a service that runs once.
- **Every Stack needs `repo`,** and can't use `file_contents`, `files_on_host` or `linked_repo`, which would leave its compose file unchecked.
- **Host paths, `networks` and joining a network with `network_mode`** are only limited for apps. Core stacks and jobs have reasons to use others. Host paths of the `komodo` stack are only known on the server, so the check can't see them.
- **Not checked:** first-party apps' compose files, which are in other repos, and rarer ways to reach the server, such as `devices`, `security_opt`, privileged lifecycle hooks (`post_start` and `pre_stop`), and files given through `configs` and `secrets`. External volumes aren't looked into, and nor is what a job or core stack mounts, apart from the socket. The script doesn't check that a job has only one service, or that an app has a healthcheck.

## 2026-12-22: CI lints the workflow, the Terraform files and all the YAML

- **Terraform** is initialised with `-backend=false`, validated and checked for formatting. CI has no Cloudflare token and no state, so it can't plan or apply. This works with or without a committed `.terraform.lock.hcl`.
- **actionlint, zizmor and Terraform run from images** in `uses: docker://` steps, pinned by version and digest. Renovate already updates those, but not versions written in a script. The updates are merged by hand, like the actions. zizmor's image is on GHCR, which gives Renovate no release dates, so it has `minimumReleaseAge` set to `0 days`.
- **actionlint 1.7.12 doesn't know** the `ubuntu-26.04` runner or `queue` in `concurrency`. `.github/actionlint.yaml` allows those two and nothing else. zizmor runs with `--offline`, so it needs no GitHub token.
- **yamllint checks every YAML file** with `--strict`. `.yamllint` allows one space before an inline comment, which is how Prettier and Renovate write them. The `truthy` rule is only turned off for the workflow's `on:` line.
- **Dashboards** have to be valid JSON with a unique `uid`. They and the alert rules can only refer to datasources in this repo. This is in `scripts/check-config.py`.

## 2026-12-22: CI starts the `ingress` and `observability` stacks

Renovate merges most updates to Traefik, whoami, Loki, Alloy, the socket proxy and Grafana by itself, so `scripts/test-stacks.py` starts them before a deploy or a merge. The `deploy` job waits for it, and Renovate only merges a branch whose checks pass. It uses the real compose files and config, and dummy values for everything that comes from Komodo.

- **What it checks:** `loki -verify-config` and `alloy validate` pass. Traefik has loaded the hostname of every route file and reports no errors, and a request to whoami's hostname reaches whoami. Grafana can query Loki, and has every dashboard, alert rule, contact point and the notification policy from the files. Each alert rule's queries run without an error. A line from Traefik's access log reaches Loki through the socket proxy and Alloy, with the right labels.
- **The names it expects come from the files,** so a new app, dashboard or alert rule needs no change to the test. Grafana ignores a mistyped key, such as `group:` for `groups:`, so the test only accepts the top-level keys that Grafana 13.4 reads, and Grafana has to load exactly the rules, contact points and templates in the files. The test reads YAML without a library, so it also fails on a style that the files don't use, such as `- {uid: a}`. Apps aren't started, only their empty networks, so their routes have to load but not answer.
- **No alert can be delivered.** Every network in the test is internal, which gives a container no way out, except one that only Traefik joins to publish its port on `127.0.0.1`. The test makes every request through Traefik, with an app's hostname, so it also covers Grafana's own route.
- **It can't touch the real stacks.** The test changes a copy of the compose files, as Docker Compose resolves them: it renames the networks, volumes and containers, and adds the real container names, such as `ingress-whoami-1`, as network aliases for the routes. It stops with an error if a service mounts a folder from outside the repo, apart from the Docker socket.
- **Alert rules are run through Grafana's API,** with the queries that Grafana loaded, because waiting for their own schedule could take 5 minutes.
- **Not checked:** cloudflared, which is never started, so its updates still merge after only the other checks. Nor are the apps' own images, Komodo, the queries in the dashboards, or whether a notification arrives.

The first run found that `socket-proxy` couldn't start. It had `user: root`, but its image has no `/etc/passwd`, and Docker 27.4 refuses a user name it can't look up. It is now `user: "0"`, the same user by number.

## 2026-12-29: Linkwarden, the first real app

The compose file follows upstream's at v2.18.0, with each service given only the variables it uses instead of a shared `.env`.

- **The stack is `linkwarden` and its subdomain is `links`.** Both are reserved in `terraform/cloudflare/variables.tf`.
- **Postgres stays on 16 and Meilisearch on 1.13.3,** as upstream has them. Renovate doesn't offer Postgres majors for this app, because a new major can't open the old data. It doesn't offer Meilisearch updates either, because the version should only change when upstream's does, and 1.14.0 refused to start on an index from 1.13.3. Linkwarden's update pull requests say to check both.
- **Meilisearch isn't backed up.** Linkwarden rebuilds the index from its database, but only after the links' `indexVersion` is cleared, which RESTORE.md covers. Tested by restoring both backups into empty folders.
- **Its files are backed up while it runs.** The plan stops the stack for a files backup, which would send Komodo's alerts for the stack stopping and starting on many nights. Linkwarden writes each file once, and its database is dumped first, so the owner chose a copy without stopping. `backup_files_live` in `lib.sh` tries up to 3 times if a file changes while it is read, which GNU tar reports with its own exit status, then fails. A link deleted between the two copies is still in the dump, without its files. `backup_files` still stops the stack, for apps that need it.
- **Sign-ups are off,** because `links` has no Cloudflare Access login. Tested on v2.18.0: the admin can still add people, and no other route makes an account while no SSO provider or email is set up. SSO sign-ups have a setting of their own, `DISABLE_NEW_SSO_USERS`, so set that too if a provider is ever added.
- **It isn't in the silence alert's quiet pattern.** Linkwarden and Postgres log next to nothing when nobody uses the app, but Meilisearch logs each healthcheck, every 30 seconds. So the alert means that Meilisearch or the log collection has stopped, not that the app has.

## 2026-12-29: Traefik only accepts requests from the `ingress` network

Traefik joins every app's network, so a compromised app container could have called it with the hostname of Komodo, Grafana or another app, and skipped Cloudflare Access. Traefik's own dashboard has no other login. An `ipAllowList` on the `web` entry point now covers every route, including the dashboard's, and allows only the `ingress` network's subnet.

- **It checks the address that connects,** not `X-Forwarded-For`, which a container can set to anything. cloudflared and Komodo Core connect from the `ingress` network, so visitors and the HTTP jobs aren't affected.
- **It fails closed.** If the middleware's file is missing, Traefik disables the routes instead of opening them.
- **It doesn't protect against the containers on `ingress` itself:** cloudflared, whoami, Grafana, Komodo Core and `ntfy-to-telegram`. An app can still be reached by the other containers in its own stack.
- **It relies on Docker keeping bridge networks apart,** so that a container on an app's network can't connect from an `ingress` address.
- **It only covers HTTP on `web`.** `scripts/check-config.py` fails if Traefik's config has another entry point, or a TCP or UDP route, which the allowlist doesn't check.
- **The subnet is in three files,** which `scripts/check-config.py` compares.
- **The stack test uses its own subnets.** `scripts/test-stacks.py` gives Traefik a copy of its config with the subnet replaced by those Docker picked for the test, so it can't clash with the real network. It checks that every hostname gives 403 from each app's network, even with a forwarded address from the `ingress` network, and that a request from `ingress` gets through with any forwarded address.

## 2026-12-29: the list of stacks to deploy is in its own Procedure

`homelab-deploy` held the pattern of stacks in its second stage. Komodo refuses to update a Procedure while it is running, and `homelab-deploy` is running when its first stage runs the sync, so every commit that added or removed an app failed with `Procedure busy`. The pattern is now in `homelab-stacks`, which the second stage runs with `RunProcedure`.

- **From Komodo v2.4.0's source:** the parent waits for the nested run and fails if it fails. The nested Procedure is read from the database when its run starts, after the sync, so it has the new pattern. Only a running Procedure is busy, and `homelab-stacks` isn't running during the sync.
- **One failure alerts once,** from `homelab-deploy`. `homelab-stacks` has `failure_alert = false`.
- **`homelab-ci` still needs only Execute on `homelab-deploy`,** because stages run as Komodo's own procedure user.
- **A commit that changes `homelab-deploy` itself still fails once,** including the one that made this change. SETUP.md says how to finish it.

## 2026-12-29: Linkwarden has no Cloudflare Access login

The plan (D11) puts every service behind Cloudflare Access. The owner chose to leave Linkwarden out, because its browser extension and phone app can't pass the Access login. `links` has its own Bypass application, from `apps_without_access` in `terraform/cloudflare/variables.tf`. Every other app is still behind the wildcard application, and that list refuses wildcards, the core services, nginx and Recipe Manager. Updated 2026-12-31: it refuses Task Planner too.

- **Linkwarden's own login is the only barrier,** so every account needs a long, unique password, and sign-ups stay off.
- **Its security updates need merging quickly.** Renovate opens them as pull requests, which don't merge themselves.
- **Some things are public.** Anyone can read a user's name and username at `/api/v1/public/users/<id>`, and a collection marked as public is public to the internet.
- **Login attempts are only limited by the app,** to 3 in 10 seconds. From its source, all visitors probably share that limit, so someone guessing passwords could also keep the owner from logging in. This hasn't been confirmed. There is no rate limit in Cloudflare.
- **The list's default is in the repo,** not in `terraform.tfvars`, so a change to it is reviewed. `-var 'apps_without_access=[]'` puts Access back for the time it takes to make a first account, which SETUP.md covers.

## 2026-12-29: BentoPDF loads some of its tools from outside

BentoPDF processes files in the browser and doesn't upload them, so its container only serves static files, and there is nothing to back up. Tested on 2.8.12: Office conversion uses only files from the container, but other tools make the browser download their code from `cdn.jsdelivr.net`, including merging, OCR and PDF to Markdown. OCR also gets a font from `rawcdn.githack.com`. Those tools don't work if the browser can't reach these sites. Serving that code from here would mean building our own image, so the published one is used as it is.

- **Nothing enforces that files stay in the browser.** That is how the app behaves, but the code from outside runs with access to the open file.
- **Timestamping a PDF shouldn't work here.** From its source and the image's `Content-Security-Policy`, the app's own headers block the timestamp servers on a self-hosted copy. This hasn't been tested.

Its healthcheck writes to nginx's access log every 30 seconds, so it isn't in the silence alert's quiet pattern.

## 2026-12-29: Recipe Manager, the first first-party app

`cd-poll`'s schedule is now on, with `recipe-manager` in its pattern. The app has no login of its own on the server: it takes the user's email address from the token that Cloudflare Access adds to each request, after checking the token's signature, issuer and AUD tag. So it has to stay behind Access, and Terraform refuses its names in `apps_without_access`.

- **Its subdomain is `plan`,** not the stack's name, `recipe-manager`. Both names are in the reserved list in `terraform/cloudflare/variables.tf`.
- **The AUD tag is shared.** The app is covered by the wildcard `homelab` application, like most others, so its AUD tag is the same as theirs. A token issued for one of them is accepted by this app too. That is acceptable, because the same people can use them all. An app for fewer people would need its own Access application.
- **The calendar job uses the app's own stack,** not a `job-*` stack with an image pinned by digest. `calendar-sync` is a service in the app's compose file, so it always runs the deployed version, with the same database and settings, and a rollback covers it too.
- **Deploys don't start it,** because it is in the `jobs` profile. `docker compose run` starts a service that it names, even if its profile is off, and `RunStackService` uses that command, after pulling the repo.
- **It doesn't make the stack unhealthy.** From Komodo v2.4.0's source, a deploy records only the services in `docker compose config`, which leaves out inactive profiles. A service that was never deployed is listed on the stack's page, but doesn't count towards its state. Until the first successful deploy, every service in the file counts. On the server, the stack shows as healthy while `calendar-sync` isn't running.
- **It runs at 00:32,** before the nightly backups, and between two runs of `cd-poll`. Komodo doesn't treat a stack as busy during a `RunStackService`, so it wouldn't refuse either one, but both pull the same clone of the app's repo.

## 2026-12-30: `ntfy-to-telegram` is an internal core stack

It accepts messages like ntfy does and forwards them to Telegram, and replaces ntfy.sh for alerts from Komodo and Grafana (D12). It is only for services on this server to send notifications, and **must not be reachable from outside**: don't give it a published port, a Traefik route or a hostname, even for a test. The tunnel only forwards to Traefik, which only routes what is in its own files, so without a route there is no way in. `scripts/check-config.py` refuses a published port, but wouldn't refuse a route.

- **It is on `ingress`, not behind Traefik like an app.** Komodo Core and Grafana are both on that network, so they can reach it by name. Komodo's Ntfy alerter only takes a URL, so it couldn't send the `Host` header that Traefik routes by.
- **That lets it reach Traefik without Cloudflare Access,** as every container on `ingress` can. That's accepted: the image is the owner's own, and it runs as a non-root user with a read-only filesystem, no capabilities and no volumes. It needs the internet to reach Telegram, so the network can't be an internal one.
- **What a compromised copy could reach:** Traefik's dashboard, which has no login of its own, and the other routes without the Access login. Komodo Core on port 9120 and Grafana on port 3000 directly, which have their own logins. The internet, and probably the home network. It also holds the bot token and the topic.
- **A push to its repo's `main` gets here without review,** as a new digest that Renovate merges. So that branch needs the same ruleset as a first-party app's (see "First-party app repos" in SETUP.md).
- **The topic is the password.** The alerter can't send a token separately, so `ALLOWED_TOPICS` is the secret `NTFY_TOPIC`, and any other topic is refused. The service doesn't log topics. Alerts no longer take the topic off the server, and knowing it only lets something on the server send messages, not read them.
- **The image is pinned by digest,** because it has no version tags, only `latest` and one for each commit. Renovate merges new digests like other digest updates, without waiting a day, because it has no release dates for GHCR images. CI doesn't start this stack, so a broken image would only show once deployed.
- **It can't report its own failure.** It runs on the server it reports on, so if it, the server or the internet connection is down, no alert arrives. With ntfy.sh, only the last two mattered. A broken image stops every alert, and only Komodo's UI shows it.
- **Telegram sees the alerts, not ntfy.sh.** Bot messages aren't end-to-end encrypted, and they stay in the chat's history. They name the apps, and Komodo's link to its URL, so they show the domain. That's accepted.
- **All alerts go to one chat,** whichever service sent them.
- **Komodo gives up on a request before the service does.** From Komodo v2.4.0's source, it waits 10 seconds and doesn't retry a timeout, though it does retry an error reply twice. The service keeps trying Telegram for up to 25. So when Telegram is slow, Komodo can log a failed send for a message that still arrives.
- **It only logs when it is used,** so it is in the silence alert's quiet pattern.

## 2026-12-31: Task Planner, a first-party app whose repo belongs to someone else

`task-planner` is deployed by `cd-poll` like `recipe-manager`, but its repo and image belong to another GitHub account. Its subdomain is `tasks`. Like Recipe Manager, it has no login of its own and identifies its users from the Access token, so Terraform refuses both of its names in `apps_without_access`.

- **Its repo's owner can run code on this server.** A push to its `main` deploys within about 5 minutes, without any review here. A change to its `compose.yml` deploys even if its CI fails, and nothing here checks that file, so it could mount any folder or the Docker socket and take over the server. The same goes for anyone else who can push there, or who gets into one of their accounts. That is accepted, because the repo's owner is trusted.
- **Its dependency updates merge themselves.** When its CI passes, Dependabot's npm and Docker updates merge and deploy with nobody looking at them, at any time of day, if they are clearly a patch, or a minor of version 1 or later. Anything else waits for a person. Its repo waits 3 days for new versions, but not for security fixes. The owner chose quick updates over a review. A bad dependency would run inside the app's container, which isn't root, has no capabilities, and can write only to its own data and a temporary `/tmp`. Those limits are set in the app's own repo, so they last only as long as it keeps them. Bad code could still read and change the app's data, and reach the internet, and probably the home network and the server's own ports. Recipe Manager's containers can probably reach the same.
- **The app sees its users' Access tokens,** and they carry the same AUD tag as most other apps here (see the entry on Recipe Manager). So bad code in it could probably use a visitor's token to get past Access to those apps until the token expires. Recipe Manager and Traefik's dashboard matter most, because they have no other login. Komodo and Grafana also have their own. Its own Access application, with its own AUD tag, would prevent that. It would also be needed to let someone use this app but not the others.
- **Only its owner can protect its `main`.** The ruleset that SETUP.md asks for has to be set up there, not here.
- **To stop following it,** pin `IMAGE_TAG` in `komodo/apps/task-planner.toml`, which holds the image but not `compose.yml`. To hold both, take it out of the `cd-poll` pattern and set `deploy = false`, as in "Stopping the app" in ADDING-AN-APP.md. The running containers stay up until they are stopped in Komodo.
- **It has no `git_account`.** From Komodo v2.4.0's source, a Stack without one is cloned without a token, which works for a public repo. A token would also work, but isn't needed.
- **A bad release can lose up to a day of changes.** The app updates its database when it starts and takes no copy first, so going back may mean restoring the last nightly backup. RESTORE.md has the steps.
- **It only logs when it starts, adds a user at their first sign-in, refuses a sign-in or has an error,** so it is in the silence alert's quiet pattern.

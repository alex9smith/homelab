# Adding an app

There are two kinds of app:

- **First-party apps**, which have their own repo. The app's CI builds an image, and Komodo checks every 5 minutes for new images and compose file changes on `main` and deploys them. The app repo needs no deploy step, webhook or Komodo key. Follow sections 1, 2 and 4.
- **Third-party apps**, whose compose file is written in this repo. Renovate updates their image versions, and each push to `main` deploys them. Follow sections 3 and 4.

Section 5 adds scheduled jobs to either kind, and section 6 covers the alerts every app gets. [Removing an app](#removing-an-app) undoes all of it. An app with a database or other data also needs `scripts/backup/my-app.sh`, which calls the `lib.sh` function for each kind of data, as `komodo.sh` does (see [Backups](SETUP.md#backups)).

Either way, an app is added in two commits: first the app, then its route. The `ingress` stack can't deploy until the app's network exists, and one deploy starts every changed stack at the same time.

The examples use an app called `my-app`. Its name becomes its Komodo stack name and its subdomain:

- Use one lower-case name with no dots. Cloudflare's certificate, DNS record and Access login only cover one level of subdomain.
- It can't be the name of an existing subdomain.
- It will be visible in this public repo, even if the app's repo is private.
- The subdomain can be another name, as long as it follows the same rules, such as `links` for the `linkwarden` stack. Both names then go in the reserved list in `terraform/cloudflare/variables.tf`, and the route file is named after the subdomain, such as `links.yml`.

The steps below change several files that have to agree. `scripts/check-config.py` runs in CI and names any file you missed, such as a config file that isn't in `config_files` or an app that isn't in its Procedure's pattern. It also checks this repo's compose files against most of the rules in sections 3 and 5, such as pinned images and no published ports. `homelab-deploy` doesn't run until it passes. Container jobs and the nightly backups don't wait for it: they pull `main` at each run, so fix or revert a failing change before the next one. To run it before you push, see [Checking changes locally](SETUP.md#checking-changes-locally).

It can't see first-party apps' compose files, which are in their own repos, so nothing enforces the rules in section 1, and `cd-poll` keeps deploying those apps even while the check fails.

## 1. Prepare the app's repo

1. Add a workflow that tests the app, then builds and pushes its image. The repo name must be lower case. The actions are pinned to commit SHAs, so a moved tag can't change what runs with the token that pushes images. Renovate in this repo doesn't update the SHAs in this guide, so check for newer versions when you copy it, and set up Renovate or Dependabot in the app's repo to keep them current there.

   ```yaml
   # .github/workflows/build.yml
   name: build

   on:
     push:
       branches: [main]

   # Builds one at a time, normally in push order, so that an older build is unlikely to replace a newer :main image.
   concurrency:
     group: build
     queue: max

   permissions:
     contents: read
     packages: write

   jobs:
     build:
       runs-on: ubuntu-latest
       steps:
         - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
           with:
             # Keeps the job's token, which can push packages, away from the tests.
             persist-credentials: false

         # Run the app's tests here, so that a failure stops the build.

         - name: Get the short SHA
           id: sha
           run: echo "short=${GITHUB_SHA::7}" >> "$GITHUB_OUTPUT"

         - uses: docker/login-action@8aa5831fb8d48d8f76594c7ddde61ae58019f550 # v4.8.0
           with:
             registry: ghcr.io
             username: ${{ github.actor }}
             password: ${{ github.token }}

         - uses: docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc # v7.4.0
           with:
             context: .
             push: true
             tags: |
               ghcr.io/${{ github.repository }}:main
               ghcr.io/${{ github.repository }}:sha-${{ steps.sha.outputs.short }}
   ```

2. Add a `compose.yml` that uses the image and has a healthcheck:

   ```yaml
   services:
     web:
       image: ghcr.io/alex9smith/my-app:${IMAGE_TAG:-main}
       restart: unless-stopped
       volumes:
         - ${DATA_DIR:?}:/data
       healthcheck:
         # The command has to exist in the image.
         test: ["CMD", "wget", "-qO-", "http://localhost:8080/health"]
   ```

   - Keep data in named volumes or under `/srv/data/<app>/`, never in a relative path such as `./data`. Komodo manages the folder the repo is cloned into.
   - Don't publish ports or set `container_name` or `networks`. Traefik finds the app by its default container and network names.
   - Don't mount the Docker socket, or set `privileged`, `cap_add` or `network_mode: host`, and don't mount any host path outside `/srv/data/my-app/`. Each of these gives the app's repo control of the server, and a push to its `main` deploys without review here.
   - Komodo pulls every image in the file every 5 minutes. Give other images, such as a database, an exact version and `pull_policy: missing`, so that they are only pulled when that version changes.
   - If the app needs its own URL, take it from the environment, such as `APP_URL`. Never write the domain into the app's repo.

3. Protect `main` with a ruleset that blocks force pushes and deletion, because a push there deploys to the server. The steps are in [first-party app repos](SETUP.md#first-party-app-repos) in SETUP.md. On GitHub's Free plan, this only works for public repos.
4. Push, and check that the image appears under Packages on GitHub.

Check whether the package is public. GitHub's documentation says that a new package starts private, whatever the repo is, but `task-planner`'s, in a public repo, was public from the start. This command uses no saved login, so it only works if the package is public:

```sh
DOCKER_CONFIG=$(mktemp -d) docker pull ghcr.io/<owner>/my-app:main
```

If it is private, either make it public, which can't be undone, or let Komodo log in: in Settings > Providers, add a registry account for `ghcr.io` with username `alex9smith` and a classic GitHub token with only the `read:packages` scope. GHCR doesn't accept fine-grained tokens. One account covers every app.

If that account's username or token is wrong, or the Stack names an account that doesn't exist, each deploy stops at its registry login with an error, so `cd-poll` fails and alerts every 5 minutes. A GHCR outage does the same until it ends, because each run pulls the images. A container job is different: its run ignores a failed login and carries on, so it only fails if the image then can't be pulled, and it may run an older image that is already on the server.

If the repo is private, also check that the GitHub token on Komodo's git account can read it.

## 2. Deploy the app

1. In Komodo, under Settings > Variables, create each secret the app needs, named `<APP>_<KEY>`, such as `MY_APP_DB_PASSWORD`, and fill in its value. Mark them as secret. Never put their values in this repo. [Each app's variables](SETUP.md#each-apps-variables) in SETUP.md shows the pattern and where each is referenced. For the app's URL, use `https://my-app.[[DOMAIN]]` in the environment, never the domain itself.
2. Copy `komodo/apps/example-own-app.toml` to `komodo/apps/my-app.toml`, uncomment the Stack, change the names, and remove the settings the app doesn't need. If the repo is public and belongs to another GitHub account, leave out `git_account` too, as `komodo/apps/task-planner.toml` does: Komodo then clones it without a token. Its owner can run code on this server, so only add a repo whose owner you trust.
3. In `komodo/procedures.toml`, add the stack name to the pattern in `cd-poll`, such as `"my-app, other-app"`. If this is the only first-party app so far, also set `schedule_enabled = true`.
4. In `terraform/cloudflare/variables.tf`, add the name to the reserved list in `existing_subdomains` and to its error message. This stops it being listed as an existing subdomain by mistake, which would make the app public. You don't need to run Terraform.
5. Commit and push. Once the checks pass, `homelab-deploy` runs the sync, which deploys the app. Check that its stack is healthy in Komodo.

## 3. Add a third-party app

1. Write `stacks/apps/my-app/compose.yaml`, starting from the app's own example. Name that source in a comment at the top. `stacks/apps/nginx/compose.yaml` is a working example.
   - Pin every image to an exact version, such as `name:1.2.3`, never `latest` or a major version on its own, and write it in full, without variables. Renovate updates these tags. If an image only publishes a moving tag, pin it by digest, such as `name:latest@sha256:...`, and Renovate updates the digest.
   - Keep data in named volumes or under `/srv/data/my-app/`, never in a relative path such as `./data`. Take the paths from variables, such as `${DATA_DIR:?}`, so they are set in the Stack's environment.
   - Take secrets from variables too, such as `${DB_PASSWORD:?}`. Never write their values here.
   - Don't publish ports or set `container_name`, `networks` or a `network_mode` other than `none` or `service:<name>`, and don't use the Docker socket, `privileged`, `cap_add`, host namespaces such as `network_mode: host`, or other host paths, as for first-party apps.
   - Write every service out in this file, with an image from a registry. Don't use `build`, `volumes_from`, `extends` or `include`, which bring in images or mounts that aren't checked.
   - Give each service that keeps running `restart: unless-stopped`, so that it comes back after a reboot. Docker restarts the containers at boot, not Komodo. A service that runs once, such as a migration, doesn't need it, if the service that needs it lists it in `depends_on` with `condition: service_completed_successfully`.
   - If the app has config files here, mount their directory, not the files, and list every file under `config_files` in its Stack, as the `observability` stack does in `komodo/stacks-core.toml`. Otherwise changes to them aren't deployed.
   - Add a healthcheck if the image has a command to run one, so that Komodo can report the app as unhealthy.
   - Prefer images on Docker Hub. Renovate has no release dates for GHCR and some other registries, so it waits forever for the image to be a day old and never offers an update. If the app is only published elsewhere, add a rule to `packageRules` in `renovate.json` so that its updates come as pull requests that you merge:

     ```json
     { "matchPackageNames": ["ghcr.io/some-org/my-app"], "minimumReleaseAge": "0 days", "automerge": false }
     ```
2. Copy `komodo/apps/nginx.toml` to `komodo/apps/my-app.toml`, and change the name and `run_directory`. If the compose file uses variables, add them:

   ```toml
   environment = """
   DATA_DIR = /srv/data/my-app
   DB_PASSWORD = [[MY_APP_DB_PASSWORD]]
   """
   ```

3. Create the secret variables in Komodo, as in section 2.
4. In `komodo/procedures.toml`, add the stack name to the pattern in `homelab-stacks`, such as `"ingress, ..., my-app"`. Otherwise later changes to its compose file aren't deployed.
5. Add the name to the reserved list in `terraform/cloudflare/variables.tf`, as in section 2.
6. Commit and push. Once the checks pass, `homelab-deploy` deploys the app. Check that its stack is healthy in Komodo.

From then on, Renovate keeps its images up to date. To roll back an update, revert its commit, as described in [SETUP.md](SETUP.md#adding-removing-and-rolling-back-apps).

Using an upstream repo's compose file at a release tag, instead of writing one here, isn't set up yet.

## 4. Add its route

Do this after the app is running. The `ingress` stack can't deploy until the app's network exists. The `nginx` route is a working example.

1. Add `stacks/ingress/traefik/dynamic/my-app.yml`. The container name is `<stack>-<service>-1`, and the port is the one the app listens on:

   ```yaml
   http:
     routers:
       my-app:
         rule: Host(`my-app.{{ env "DOMAIN" }}`)
         entryPoints: [web]
         service: my-app
     services:
       my-app:
         loadBalancer:
           servers:
             - url: http://my-app-web-1:8080
   ```

2. In `stacks/ingress/compose.yaml`, add `my-app_default` to the `traefik` service's `networks`, and to the `networks` at the end of the file:

   ```yaml
   networks:
     my-app_default:
       external: true
   ```

3. In `komodo/stacks-core.toml`, add the route file to the `ingress` stack's `config_files`:

   ```toml
   { path = "traefik/dynamic/my-app.yml", services = ["traefik"], requires = "Restart" },
   ```

4. Commit and push. `homelab-deploy` redeploys `ingress`, and every app is unreachable for a few seconds while it restarts. The app is then live at `my-app.<domain>` behind the Access login, with no change in Cloudflare.

An app's containers can't reach other apps, or their own hostname, through Traefik: it answers 403 to anything that doesn't connect from the `ingress` network. Containers of the same app reach each other by service name.

### Without the Access login

Only do this if something that has to use the app can't pass the Access login, such as a phone app. It makes the app public, with only its own login. Terraform refuses the core services, nginx, and Recipe Manager and Task Planner, which have no login of their own.

1. While the app is still behind Access, check that:
   - every page and API that matters needs the app's own login, and you know what the rest shows to anyone
   - your account exists with a long, unique password, no default account is left, and sign-ups are off
   - it limits login attempts, and you will merge its security updates quickly.
2. Add its subdomain to the default of `apps_without_access` in `terraform/cloudflare/variables.tf`, record why in `docs/DECISIONS.md`, and commit.
3. Run `terraform apply` in `terraform/cloudflare/`, with an API token as in [setting up Cloudflare](SETUP.md#setting-up-cloudflare). The plan should only add one application, in `app_bypass`.
4. In a private window, check that the app shows its own login, and that `https://whoami.<domain>` still asks for an Access login.

To put it back behind Access, remove it from the list and apply again.

## 5. Add a job

A job is a Komodo Procedure with a schedule, which alerts when it fails. An app's jobs go in `komodo/apps/my-app.toml`, and jobs that belong to no app in `komodo/procedures.toml`. There are two kinds, with a working example of each.

- Give each Procedure `schedule_format = "Cron"`, a 6-field schedule with seconds first, `schedule_timezone = "Europe/London"`, `schedule_alert = false` and `failure_alert = true`.
- Avoid 01:00 to 07:00, when the nightly backups and Renovate's automerge window run, and updates can restart stacks.
- Komodo doesn't retry a failed Procedure. If a job should try again, do it inside the job.

### Calling the app's API

Copy the `nginx-request` Action and Procedure from `komodo/apps/nginx.toml`. The Action runs in Komodo Core, which isn't on the app's network, so it calls Traefik at `http://traefik/` with the app's hostname in the `Host` header. That reaches the app without Cloudflare Access.

- Pass the hostname and any secrets in the Action's `arguments`, such as `TOKEN = [[MY_APP_API_TOKEN]]`, and read them in the script as `ARGS.TOKEN`. Komodo replaces anything between double square brackets in the script too, so keep the script itself free of them.
- If the job sends a secret, write the app's subdomain in the script and pass only the domain, as `DOMAIN = [[DOMAIN]]`, so the script builds the hostname as `` `my-app.${ARGS.DOMAIN}` ``. Arguments can be changed when the Action is run, so a hostname taken whole from them could send the token to another app behind Traefik. The `nginx-request` job sends no secret, so it takes the whole hostname.
- Keep `failure_alert = false` on the Action, so that a failure alerts once, from the Procedure.
- Create any secret in Komodo, as in section 2. Komodo hides secrets in the Action's output.

### Running a container

If the job runs a first-party app's own image, it doesn't need a stack of its own. Give the app's compose file a service with `profiles: [jobs]`, so deploys don't start it, and copy only the Procedure, with the app's stack and that service. `komodo/apps/recipe-manager.toml` is the example. For any other job:

1. Write `jobs/<name>/compose.yaml`, with one service that does its work and exits. `jobs/hello/compose.yaml` is the example.
   - Pin the image to an exact version, as for apps. Renovate updates it. Images of first-party apps have no version tags, so pin those by digest, such as `ghcr.io/alex9smith/my-app:main@sha256:...`. They are on GHCR, so Renovate only offers their updates if you add the `packageRules` entry from [section 3](#3-add-a-third-party-app).
   - Don't set `restart` or publish ports.
   - Exit with an error when the work fails, which fails the Procedure.
   - Alloy can miss a container that exits within about 5 seconds, so a job that is quicker than that loses its logs. Add a `sleep 10` if the logs matter.
   - If it needs the app's database, list `my-app_default` under `networks` as `external: true`, and reach the database by its container name.
2. Copy the `job-hello` Stack and Procedure from `komodo/procedures.toml`, and change the names, `run_directory` and `service`. Keep the stack name starting with `job-`, which the Grafana dashboard and the silence alert expect, and keep `deploy = false` and `send_alerts = false`.

Don't add a job stack to the `homelab-stacks` pattern. That would start it on every deploy. Each run pulls the repo first, so changes to the compose file take effect at the next run.

## 6. Check its alerts

Every stack gets the same alerts, with no change here (see [Alerts](SETUP.md#alerts)):

- Komodo alerts when the app's stack stops or restarts outside a deploy, or a container with a healthcheck fails it.
- Grafana alerts when the app logs more than 50 error lines in 5 minutes. It counts lines whose level is `error`, `critical` or `fatal`, from a JSON `level` field or the text of the line, and pino-style numeric levels `50` and `60`.
- Grafana also alerts when the app has logged nothing for 30 minutes. An app that only logs when someone uses it, such as one that only writes an access log, would set this off every night. Add it to the pattern that leaves out `ingress` and `nginx` in `stacks/observability/grafana/provisioning/alerting/rules.yaml`, such as `app!~"job-.+|...|my-app"`. Komodo still alerts if its containers stop.

## Changing the app

For a third-party app, edit its compose file or `komodo/apps/my-app.toml` and push. For first-party apps:

- **Code and compose file:** push to the app's `main`. A compose file change is live within about 5 minutes, and a new image within about 5 minutes of CI finishing. If one commit changes both, the new compose file may run with the old image until the next check.
- **Environment:** edit `komodo/apps/my-app.toml` and push. `homelab-deploy` applies it. `cd-poll` doesn't read this repo.
- **A secret's value:** change the variable in Komodo. The next `cd-poll` run deploys it, or deploy the stack from its page.
- **Stopping the app:** `cd-poll` runs `docker compose up -d` on every stack in its pattern every 5 minutes, which starts any of the app's containers that were stopped, and runs one-off services, such as a migration, again. To keep the app down, set `deploy = false` in `komodo/apps/my-app.toml`, remove it from the `cd-poll` pattern in `komodo/procedures.toml` and push, then stop it in Komodo. With `deploy = true`, the next sync would start it again.

Rarely, `cd-poll` and a `homelab-deploy` sync deploy the same stack at the same moment. Komodo refuses the second deploy because the stack is busy, so that Procedure fails and alerts once. The next `cd-poll` run deploys the stack as normal.

## Rolling back

To roll back a third-party app, revert the commit that changed it, as described in [SETUP.md](SETUP.md#adding-removing-and-rolling-back-apps). For first-party apps, to go back to an earlier image:

1. Find its `sha-` tag under Packages on GitHub.
2. Add it to the `environment` in `komodo/apps/my-app.toml`:

   ```
   IMAGE_TAG = sha-1a2b3c4
   ```

3. Commit and push.

The app stays on that image until you remove the line and push again, because `cd-poll` pulls the pinned tag, which never changes. Compose file changes on `main` still deploy. Don't set `IMAGE_TAG` in Komodo's UI, because the next sync removes it.

If the compose file has to go back too, run `git revert` in the app's repo and push instead. CI then builds a new `:main` image.

## Removing an app

An app is removed in two commits, the reverse of adding one: first its route, then the app. Traefik is attached to the app's network until `ingress` is redeployed without it. If the app's stack went first, Docker couldn't remove that network while Traefik was on it, and if the network were later removed anyway, `ingress` couldn't deploy until its entry was taken out.

The steps are the same for both kinds of app, except where they say otherwise.

1. If the app has data, take a last backup: run the `nightly-backups` Procedure in Komodo, and check that `/srv/backups/my-app/` has a file from today for each kind of data.
2. **First commit: the route.**
   - Delete `stacks/ingress/traefik/dynamic/my-app.yml`.
   - In `stacks/ingress/compose.yaml`, remove `my-app_default` from the `traefik` service's `networks`, and from the `networks` at the end of the file.
   - In `komodo/stacks-core.toml`, remove the route file's line from the `ingress` stack's `config_files`.
   - If its subdomain is in `apps_without_access` in `terraform/cloudflare/variables.tf`, remove it and run `terraform apply`. Otherwise, a later app with the same name would be public.

   Commit and push. `homelab-deploy` redeploys `ingress`, which cuts off every app for a few seconds. Check that `ingress` is healthy in Komodo, and that `https://my-app.<domain>` now gives Traefik's `404 page not found` after the Access login.
3. **Second commit: the app.**
   - Delete `komodo/apps/my-app.toml`, which holds its Stack and any Actions and Procedures for its jobs.
   - For a third-party app, delete `stacks/apps/my-app/`, and remove the name from the pattern in `homelab-stacks` in `komodo/procedures.toml`.
   - For a first-party app, remove the name from the pattern in `cd-poll` in `komodo/procedures.toml`. If it was the last first-party app, leave the pattern as `""` and set `schedule_enabled = false`.
   - For each of its container jobs, delete `jobs/<name>/`. Their Stacks and Procedures are in `komodo/apps/my-app.toml`, or in `komodo/procedures.toml` if they were put there.
   - Delete `scripts/backup/my-app.sh`, if it has one.
   - If it is in the pattern that leaves quiet apps out of the silence alert, in `stacks/observability/grafana/provisioning/alerting/rules.yaml`, see the note below.
   - In `terraform/cloudflare/variables.tf`, remove the name from the reserved list in `existing_subdomains` and from its error message. You don't need to run Terraform.
   - Remove any rule for its images from `packageRules` in `renovate.json`.
   - Search the repo for the name and for `MY_APP_`, to find anything else that refers to it.

   Commit and push. The sync deletes the app's Stack, Actions and Procedures from Komodo. Deleting a Stack runs `docker compose down --remove-orphans`, which removes its containers and its default network, but not its named volumes or its data in `/srv/data`. Check that the stack has gone from Komodo, and that nothing of it is left running:

   ```sh
   sudo docker ps -a --filter label=com.docker.compose.project=my-app
   sudo docker network ls --filter name=my-app_default
   ```

   If its network is still listed, remove it with `sudo docker network rm my-app_default`. If Komodo's clone of the stack's repo is still under your `PERIPHERY_ROOT_DIRECTORY`, normally in `/etc/komodo/stacks/my-app`, delete that folder with `sudo rm -rf`.

   A job Stack is never deployed, so Komodo sees it as down and deletes it without running `docker compose down`. Its runs leave its default network behind, so remove that for each of the app's jobs, if `sudo docker network ls` lists it:

   ```sh
   sudo docker network rm job-<name>_default
   ```

4. In Komodo, under Settings > Variables, delete the app's variables, such as `MY_APP_DB_PASSWORD`. Do this after the second commit has deployed, so that nothing still refers to them. If the app used a token or key from another service, revoke it there too.
5. When you are sure you won't want it back, delete its data and backups. This can't be undone:

   ```sh
   sudo docker volume ls --filter label=com.docker.compose.project=my-app
   sudo docker volume rm <each volume listed>
   sudo rm -rf /srv/data/my-app /srv/backups/my-app
   ```

   Until then, its backups stay in `/srv/backups/my-app/`, and aren't pruned any more, because the nightly run only prunes apps that have a script.

For a first-party app, also think about its repo: its CI can keep pushing images, but nothing deploys them. If its images were private and it was the last first-party app, the GHCR registry account in Komodo's Settings > Providers can go too.

**The silence alert.** Grafana alerts when an app that logged in the last 24 hours has logged nothing for 30 minutes, so a removed app sets it off about 35 to 40 minutes after it stops, and it clears 24 hours after its last line. To avoid that, leave the app in the quiet pattern, or add it there, in the second commit, and take it out in a later commit a day or more after.

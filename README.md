# Homelab

The IaC and config for my home server: one Linux machine running each app as a separate Docker Compose stack. [Komodo](https://komo.do) deploys the stacks, Renovate updates them, and a Cloudflare Tunnel with Traefik serves them.

This repo is public. Secrets, the domain, email addresses, subdomains and other identifying values are never committed. Config refers to them as variables.

## Where things live

The platform is being built in stages, so some of these don't exist yet.

| Path                             | Contents                                             |
| -------------------------------- | ---------------------------------------------------- |
| `stacks/<stack>/`                | Compose files and config for the core stacks         |
| `stacks/apps/<app>/`             | Compose files for third-party apps                   |
| `jobs/<job>/`                    | Compose files for scheduled container jobs           |
| `komodo/`                        | Komodo resources as TOML, applied by a Resource Sync |
| `terraform/cloudflare/`          | Cloudflare Access, tunnel and wildcard DNS record    |
| `scripts/`                       | Backup scripts and the public guard                  |
| `docs/`                          | Guides and decisions                                 |
| `.github/workflows/validate.yml` | Checks run on every push and pull request            |

## Setting up Cloudflare

This is done once, before Komodo's first sync, because that sync starts the tunnel. Terraform in `terraform/cloudflare/` creates the Access applications, then the tunnel route and DNS record, so that Access protects everything before the tunnel serves it. Run it on your own machine, with Terraform 1.9 or newer.

In the Cloudflare dashboard:

1. Open Zero Trust. If it asks, choose a team name and a plan. The Free plan is enough, but still asks for payment details.
2. In Zero Trust > Integrations > Identity providers, check whether One-time PIN is listed.
3. In DNS > Records, list the existing subdomains that are proxied (orange cloud). Terraform never changes their records, which take priority over its wildcard record. None may be called `komodo`, `grafana`, `traefik`, `whoami` or `nginx`. If there is already a record named `*`, stop and decide what to do with it, because `terraform apply` fails while it exists.
4. Create an API token with a short expiry, limited to this account and domain:

   | Scope   | Permission                 | Access |
   | ------- | -------------------------- | ------ |
   | Account | Access: Apps and Policies  | Edit   |
   | Account | Access: Identity Providers | Edit   |
   | Account | Access: Service Tokens     | Edit   |
   | Account | Cloudflare Tunnel          | Edit   |
   | Zone    | DNS                        | Edit   |

Then, in a clone of this repo:

1. Create the variables file. `umask` makes the files you create in this terminal, including Terraform's state, readable only by you:

   ```sh
   cd terraform/cloudflare
   umask 077
   cp terraform.tfvars.example terraform.tfvars
   ```

2. Fill in `terraform.tfvars`, which is gitignored:
   - The account ID and zone ID are in the API section of the domain's Overview page in the dashboard.
   - In `existing_subdomains`, list every proxied subdomain from the dashboard, except any that already has its own Access application for the whole hostname, not just a path. Any you miss gets a login in front of it.
   - Set `create_one_time_pin` to `false` if One-time PIN was already listed. Don't change it later, or Terraform deletes the login method it created.
3. Run this, paste the API token and press Enter. The token isn't shown or saved in the shell history.

   ```sh
   read -rs CLOUDFLARE_API_TOKEN && export CLOUDFLARE_API_TOKEN
   ```

   Then run Terraform in the same terminal. Check the plan before you approve it: on the first run it should only add resources.

   ```sh
   terraform init
   terraform apply
   ```

   When apply has finished, run:

   ```sh
   unset CLOUDFLARE_API_TOKEN
   ```

   Run the `read` command again before any later apply, such as to renew the service token or remove a subdomain.

4. Commit `.terraform.lock.hcl`, which `terraform init` creates. It contains only provider versions and checksums.
5. Back up `terraform.tfstate` somewhere secure, such as a password manager, and again after each apply. It contains the tunnel token and the service token's secret in plain text, and Terraform can't manage these resources without it.

These commands print the values that later steps need. Run them in `terraform/cloudflare/` on the machine where you ran `terraform apply`:

| Command                                  | Used for                                            |
| ---------------------------------------- | --------------------------------------------------- |
| `terraform output -raw tunnel_token`     | `TUNNEL_TOKEN` in Komodo                            |
| `terraform output -raw ci_client_id`     | The deploy job in GitHub Actions and testing Access |
| `terraform output -raw ci_client_secret` | The same                                            |

If you later delete an existing subdomain's DNS record, remove it from `existing_subdomains` and apply again. Otherwise, an app on this server that uses the same name would be public.

The service token expires after a year. To renew it with the same ID and secret, change its `duration` in `access.tf` to a different value, such as `8761h`, and apply.

Stop the `ingress` stack before you change `domain` or run `terraform destroy`. Otherwise, changing `domain` could briefly leave apps without a login, and Cloudflare doesn't delete a tunnel that is still connected.

## Setting up Komodo

This is done by hand, once, after [setting up Cloudflare](#setting-up-cloudflare). It needs Docker Compose v2.24 or newer.

1. On the server, clone this repo and create the env files:

   ```sh
   git clone https://github.com/alex9smith/homelab.git && cd homelab
   sudo install -d -m 700 /etc/komodo/env
   sudo install -m 600 stacks/komodo/core.env.example /etc/komodo/env/core.env
   sudo install -m 600 stacks/komodo/periphery.env.example /etc/komodo/env/periphery.env
   ```

2. Fill in both files with `sudoedit`. Generate each password and secret with `openssl rand -hex 32`.

   | Variable                     | Value                                                                         |
   | ---------------------------- | ----------------------------------------------------------------------------- |
   | `DOMAIN`                     | The domain, without a subdomain                                               |
   | `BACKUP_ROOT`                | `/srv/backups`                                                                |
   | `KOMODO_DATABASE_PASSWORD`   | Generated. Changing it here after the first start doesn't change the database |
   | `KOMODO_INIT_ADMIN_USERNAME` | Your Komodo username                                                          |
   | `KOMODO_INIT_ADMIN_PASSWORD` | Generated. Only used on the first start                                       |
   | `KOMODO_WEBHOOK_SECRET`      | Generated                                                                     |
   | `PERIPHERY_ROOT_DIRECTORY`   | `/etc/komodo`                                                                 |
   | `DATA_ROOT`                  | `/srv/data`                                                                   |

3. Start Komodo:

   ```sh
   sudo docker compose -p komodo -f stacks/komodo/compose.yaml --env-file /etc/komodo/env/core.env --env-file /etc/komodo/env/periphery.env up -d
   ```

4. Save Komodo's keys in a password manager, each as a separate item. Its database backups can't be restored without them. The command prints three, each under its name: `encryption.key`, a single line, then `core.key` and `periphery.key`, which may each have several lines. If you saved the first two before `periphery.key` was added here, save it too.

   ```sh
   for key in encryption core periphery; do echo "== $key.key"; sudo docker exec komodo-core-1 cat "/config/keys/$key.key"; echo; done
   ```

5. Komodo publishes no port, so until ingress is running, reach it through an SSH tunnel. Get its address on the server:

   ```sh
   sudo docker inspect -f '{{.NetworkSettings.Networks.ingress.IPAddress}}' komodo-core-1
   ```

   Then run `ssh -L 9120:<address>:9120 <server>` on your own machine and open `http://localhost:9120` in Chrome or Firefox. Safari may drop the login cookie over plain HTTP.

6. Log in with the admin username and password, and turn on TOTP on your profile page. Passkeys only work on Komodo's real URL, so they have to wait for ingress.
7. On the Servers page, check that `home` is connected. It registers itself on the first start.
8. In Settings > Providers, add a git account for `github.com` with username `alex9smith` and a fine-grained GitHub token. Give the token read-only Contents access to this repo and any private app repos.
9. In Settings > Variables, create these variables. The first sync deploys the stacks that need them.

   | Variable                 | Secret | Value                                                                                                     |
   | ------------------------ | ------ | --------------------------------------------------------------------------------------------------------- |
   | `DOMAIN`                 | No     | The domain, without a subdomain                                                                           |
   | `TUNNEL_TOKEN`           | Yes    | From `terraform output -raw tunnel_token`                                                                 |
   | `GRAFANA_ADMIN_PASSWORD` | Yes    | Generated with `openssl rand -hex 32` and saved in a password manager. Only used on Grafana's first start |
   | `NTFY_TOPIC`             | Yes    | The ntfy topic for alerts. See [Setting up alerts](#setting-up-alerts)                                   |

   Every user can read the values of variables that aren't secret, including the `homelab-ci` user whose key is in GitHub. Turn on Secret for anything else that identifies the setup. `DOMAIN` can stay as it is, because the deploy job already has Komodo's URL.

10. Create a Resource Sync named `homelab` in Git Repo mode:
    - Account `alex9smith`, repo `alex9smith/homelab`, branch `main`, resource path `komodo`.
    - Turn on Delete Unmatched Resources. Leave Managed, Sync Variables and Sync User Groups off, because this repo is public.
    - Don't add its webhook to GitHub.
11. Execute the sync. It adds the `komodo` stack, the [scheduled jobs](#scheduled-jobs), the [backups](#backups) and the [alerter](#alerts), deploys the `ingress`, `observability` and `nginx` stacks, and deletes the unused default builder. On a new or rebuilt server, `ingress` usually fails on this first sync, because it joins the networks of the apps in `komodo/apps/`, such as `nginx`, and those may not exist yet: the sync starts every stack at the same time. Run the sync again once the apps are running, and `ingress` deploys. Later syncs don't need this, because the apps' networks already exist.
12. Check ingress:
    - `https://whoami.<domain>` and `https://komodo.<domain>` load after an Access login. From now on, use that Komodo URL instead of the SSH tunnel.
    - `https://nginx.<domain>` shows nginx's welcome page after an Access login.
    - On that URL, Pull Images on the `ingress` stack works. This shows that Access lets Komodo's buttons through.
    - Every existing subdomain behaves as it did before.
    - This command returns a JSON error from Komodo, because it has no API key. It reads the two headers from the terminal, which keeps the secret out of the shell history.

      ```sh
      curl -i https://komodo.<domain>/execute --json '{}' -H @-
      ```

      Enter these lines, with the `ci_client_id` and `ci_client_secret` Terraform outputs, then press Enter and Ctrl-D:

      ```
      CF-Access-Client-Id: <client ID>
      CF-Access-Client-Secret: <client secret>
      ```

      Run it again and press Ctrl-D without entering anything. Cloudflare blocks it instead.

      Do both again with `/read` in place of `/execute`. The deploy job uses both paths.

13. Check logging. Open `https://grafana.<domain>` and log in as `admin` with `GRAFANA_ADMIN_PASSWORD`.
    - In the Apps overview dashboard, the `App` dropdown lists every running stack, and choosing one shows its logs.
    - The Ingress and Platform dashboards show data. In Platform, the homelab CI and container job panels stay empty until those exist.

14. Run the `cd-poll` Procedure. It finishes without errors, and does nothing until there is an own app.

After that, change Komodo resources in `komodo/`, not in the UI. The sync overwrites UI edits. Variables and secrets are the exception, and exist only in the Komodo UI.

### Updating Komodo

Komodo can't redeploy itself, so Renovate opens a pull request for new Komodo and FerretDB versions instead of merging them. Komodo's two images come in one pull request, with the `komodo-cli` image in `docs/RESTORE.md`, and FerretDB's two come in another. Merge the FerretDB one only when it moves both images to the same FerretDB version. After merging one, run `git pull` in the clone on the server, then the command from step 3. Read FerretDB's release notes first, because its updates can break Komodo's database.

## Deploying from GitHub

Once this is set up, every push to `main` deploys, including Renovate's. After the checks in `.github/workflows/validate.yml` pass, its `deploy` job asks Komodo to run the `homelab-deploy` Procedure. That runs the `homelab` sync, then redeploys whichever of the stacks in this repo changed. Pull requests never deploy. Until this is set up, the job skips with a warning, and you run `homelab-deploy` in Komodo yourself after each push.

This means that anyone who can push to `main` controls the server.

The job waits for the Procedure to finish, and fails if it fails. The logs are on the Procedure's page in Komodo. Deploys run one at a time, and a push made during a deploy waits in a queue for it to finish. The Procedure always deploys the head of `main`, so a job whose commit is no longer the head skips, and the newest commit's own job deploys it. If the newest commit fails its checks, nothing deploys, not even earlier commits that hadn't deployed yet, until the next push or a manual run. A manual run of `homelab-deploy` deploys the failing commit too, so fix it and push instead (see [docs/DECISIONS.md](docs/DECISIONS.md)).

Do this once, after [setting up Komodo](#setting-up-komodo):

1. In `terraform/cloudflare/`, run `terraform apply` again, so that Access lets the deploy job through to `/read` as well as `/execute`. If you set up Cloudflare after this was added, it shows no changes.
2. If Komodo was started before `KOMODO_DISABLE_NON_ADMIN_CREATE` was added to `stacks/komodo/compose.yaml`, run `git pull` in the clone on the server, then the command from step 3 of [setting up Komodo](#setting-up-komodo). Otherwise the `homelab-ci` user could create resources of its own.
3. In Komodo, under Settings > Users, create a Service User named exactly `homelab-ci`. The Platform dashboard in Grafana finds its deploys by this name. Then open the user:
   - Under API Keys, create a key with an expiry of 1 year. Keep the page open, because the secret is only shown once.
   - Under Per Resource Permissions, choose Procedure, and set `homelab-deploy` to Execute. Leave everything else, including Base Permissions on Resource Types, at None.

   Users can't be defined in the sync's files. Permissions could only go in user groups, which this public repo keeps out of the sync. So both stay in the UI, and the sync doesn't remove them.

4. On GitHub, in this repo's Settings > Environments, open or create the `production` environment. GitHub creates it on the first push that runs the `deploy` job.
   - Under Deployment branches and tags, choose Selected branches and tags, and add `main`. Do this before adding any secrets.
   - Add these environment secrets:

     | Secret                    | Value                                         |
     | ------------------------- | --------------------------------------------- |
     | `KOMODO_URL`              | `https://komodo.<domain>`                     |
     | `KOMODO_API_KEY`          | The key from step 3                           |
     | `KOMODO_API_SECRET`       | The secret from step 3                        |
     | `CF_ACCESS_CLIENT_ID`     | From `terraform output -raw ci_client_id`     |
     | `CF_ACCESS_CLIENT_SECRET` | From `terraform output -raw ci_client_secret` |

5. In the Actions tab, run the `validate` workflow on `main`. Its `deploy` job passes, and in Komodo, `homelab-deploy` has a new run by `homelab-ci` that finished without errors.
6. Install the [Renovate GitHub app](https://github.com/apps/renovate), and give it access to this repo only. It reads `renovate.json` and opens a Dependency Dashboard issue that lists the updates it has found.

Renovate merges minor, patch and digest updates, and every cloudflared update, between 02:00 and 06:00, once the version is at least a day old and the checks pass on its branch. It opens a pull request instead for major updates, and for Komodo, FerretDB, the `keinos/sqlite3` image that SQLite backups use, the Cloudflare Terraform provider and the GitHub Actions in `.github/workflows/`. As well as the compose files, it updates the images pinned by tag and digest in `scripts/backup/lib.sh` and in the commands in this README and `docs/RESTORE.md`. Merging a pull request deploys the update, except for:

- Komodo and FerretDB, which you apply as in [Updating Komodo](#updating-komodo).
- The Terraform provider, because CI doesn't run Terraform. Pull the merged change, then run `terraform init -upgrade` and `terraform apply` in `terraform/cloudflare/`. Commit `.terraform.lock.hcl` if it changed.

When the API key or the Access service token expires, the `deploy` job fails until you replace its secret.

## Scheduled jobs

Jobs are Komodo Procedures with a schedule, in Europe/London time. A Procedure that fails sends an alert. There are two examples:

| Procedure       | Defined in               | Runs                           | What it does                                                                                              |
| --------------- | ------------------------ | ------------------------------ | --------------------------------------------------------------------------------------------------------- |
| `nginx-request` | `komodo/apps/nginx.toml` | Every hour from 07:20 to 23:20 | Runs the `nginx-request` Action, which requests nginx's page through Traefik and fails if it doesn't load |
| `job-hello`     | `komodo/procedures.toml` | 07:30 every day                | Runs `jobs/hello/compose.yaml` once in the `job-hello` stack, which prints a line and exits               |

The HTTP job gets nginx's hostname from the `DOMAIN` variable created in [setting up Komodo](#setting-up-komodo), so neither job needs a new variable to run. Neither runs between 01:00 and 07:00, when the nightly backups and Renovate's automerge window run, and updates can restart stacks. The HTTP job tries 3 times, waiting 15 and then 30 seconds between tries, so a short restart doesn't alert.

To check them, open each Procedure in Komodo after its scheduled time. Its last run finished without errors, and `job-hello`'s run shows the container's output. That output is also in the Platform dashboard in Grafana, under the container job panels. `job-hello` shows as down between runs, which is expected: it is never deployed, and it doesn't send stack alerts.

### Testing the failure alert

One variable makes both jobs fail, without changing this repo. Each job reads it at every run, and does its work as normal while it doesn't exist.

1. In Komodo, under Settings > Variables, create `JOBS_FORCE_FAIL` with the value `true`. It doesn't need to be secret.
2. Run the `nginx-request` and `job-hello` Procedures from their pages. Both fail, and their logs say they failed on purpose.
3. Check that an ntfy notification arrived for each, saying the Procedure failed. Komodo sends these through its `ntfy` alerter (see [Alerts](#alerts)).
4. Delete `JOBS_FORCE_FAIL`, or set it to `false`, and run both Procedures again. Both finish without errors.

While the variable is `true`, every scheduled run fails and alerts too.

## Backups

Two Procedures back up the server every night, before Renovate's 02:00 to 06:00 automerge window. Both are in `komodo/procedures.toml`, and a failure alerts.

| Procedure                | Runs  | What it does                                                                                                                                  |
| ------------------------ | ----- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `komodo-database-backup` | 01:15 | Komodo's built-in backup of its own database, into a dated folder in `/srv/backups/komodo/`. Komodo keeps the newest 14                     |
| `nightly-backups`        | 01:30 | Pulls this repo into the `homelab-scripts` Repo, whose on-pull command runs `scripts/backup/run-all.sh`. That runs every app's backup script |

`run-all.sh` runs each script in `scripts/backup/` except `lib.sh`, as root in the Periphery container. Each writes `/srv/backups/<app>/<YYYY-MM-DD>_<kind>.<ext>`, and the newest 14 of each are kept. A dump that exits with an error, is empty or looks cut short counts as failed, and leaves no file. If any app fails, the Procedure fails. The only app script so far is `komodo.sh`, which dumps Komodo's own Postgres to prove that the postgres backup works. That dump can't restore Komodo, which is restored from its own backup instead. [docs/RESTORE.md](docs/RESTORE.md) says how to restore each kind, and Komodo.

Database passwords never pass through the scripts: each dump runs inside the database's container, with the credentials in that container's environment. The backups are readable by root only. Off-site copies aren't set up yet. `run-all.sh` shows where they would go.

### Setting up backups

1. On the server, make the backup folder readable by root only, and make sure the data folder exists. Ideally `/srv/backups` is on a different disk from `/srv/data`. If Komodo is already running, Docker has created both folders, and these commands only set their permissions:

   ```sh
   sudo install -d -m 700 /srv/backups
   sudo install -d -m 755 /srv/data
   ```

   Komodo's compose file has mounted both into Periphery at the same paths, and `/srv/backups/komodo` into Core as `/backups`, since setup, so Komodo doesn't need restarting.

2. After the next sync, run `komodo-database-backup` and then `nightly-backups` from their pages in Komodo. Both finish without errors.
3. Check that both made a backup:

   ```sh
   sudo ls -l /srv/backups/komodo
   ```

   It lists a folder named for today's date and time, from Komodo, and today's `<date>_postgres.sql.gz`, which isn't empty. Run `sudo ls /srv/backups/komodo/<folder>` on the folder: it contains a `COMPLETE` file, which Komodo writes once its backup has finished.

4. Test a restore with [Testing a restore](docs/RESTORE.md#testing-a-restore-a10) in `docs/RESTORE.md`.

To back up a new app, add `scripts/backup/<app>.sh`, which calls a function from `lib.sh` for each of its databases or data folders. `lib.sh` describes the functions, and `komodo.sh` is an example. It runs the next night, with no change in Komodo.

### Testing the backup failure alert

One variable makes every dump fail, without changing this repo. The `homelab-scripts` Repo writes it to a file in its clone before each run, and `run-all.sh` reads it from there. Only the values `true` and `empty` do anything, and the scripts back up as normal with any other value, or while the variable doesn't exist.

1. In Komodo, under Settings > Variables, create `BACKUP_FORCE_FAIL` with the value `true`. It doesn't need to be secret.
2. Run the `nightly-backups` Procedure. It fails, and its log says each dump failed on purpose. No backup file is written or changed.
3. Check that an ntfy notification arrived saying the Procedure failed. Komodo sends these through its `ntfy` alerter (see [Alerts](#alerts)).
4. To test the empty-file check too, set the variable to `empty` and run it again. It fails, saying each dump is empty.
5. Delete `BACKUP_FORCE_FAIL`, or set it to `false`, and run `nightly-backups` again. It finishes without errors.

While the variable is `true` or `empty`, the 01:30 run fails and alerts too. It doesn't affect `komodo-database-backup`.

## Alerts

Alerts go to a topic on [ntfy.sh](https://ntfy.sh), from two places:

- **Komodo's `ntfy` alerter**, in `komodo/alerters.toml`. It sends when a stack stops, crashes or restarts outside a deploy, a container fails its healthcheck, a Procedure or Action fails, Komodo loses the server or Docker on it, or memory or a disk is too full. Deploys and syncs run in Procedures (`homelab-deploy`, `cd-poll`), so a failed deploy or sync arrives as a failed Procedure, like a failed job or backup. A deploy or sync you start from Komodo's UI and that fails doesn't alert: its page shows the failure.
- **Grafana's `ntfy` contact point**, in `stacks/observability/grafana/provisioning/alerting/notifications.yaml`. It sends Grafana's alert rules: an app logging more than 50 error lines in 5 minutes, or an app that has logged nothing for 30 minutes. When a rule can't query Loki, it sends `DatasourceError` and the rule's title instead, so a Loki outage doesn't look like an app's problem.

Komodo's thresholds are in `komodo/server.toml`: memory at 90% and 95%, and each disk at 85% and 95%. Komodo checks the disk Docker runs on and the disks holding `/srv/data` and `/srv/backups`. CPU alerts show in Komodo's UI only.

The topic is the only thing that keeps the alerts private: anyone who knows it can read them, and they name the apps and link to Komodo's URL. So it is a long random name, kept in the `NTFY_TOPIC` secret variable in Komodo and never in this repo.

### Setting up alerts

1. Make a topic name, and keep it in a password manager. This command makes one:

   ```sh
   openssl rand -hex 24
   ```

   A topic you choose yourself must be 1 to 64 characters from `A-Z`, `a-z`, `0-9`, `_` and `-` only. ntfy refuses any other name, and `{{` would also break Grafana's templating of the URL.

2. Add it to `.public-guard` in your clone, so the [public guard](#public-guard) stops it from being committed.
3. In Komodo, under Settings > Variables, create `NTFY_TOPIC` with the topic as its value, and turn on Secret.
4. In the ntfy app on your phone, subscribe to the topic on the `ntfy.sh` server.
5. Check that the push that added alerts has deployed: the Alerters page in Komodo lists `ntfy`. If it doesn't, run `homelab-deploy`.
6. Deploy the `observability` stack from its page in Komodo. Grafana reads the topic only when it starts, so do this whenever `NTFY_TOPIC` changes. Komodo's alerter reads it each time it sends.
7. On the server, run `git pull` in the clone, then the command from step 3 of [setting up Komodo](#setting-up-komodo). This restarts Komodo with the data and backup disks in its disk checks.
8. In Komodo, open Alerters > `ntfy` and run Test Alerter. A notification arrives.
9. In Grafana, open Alerting > Contact points. `ntfy` is listed, with a webhook integration. It is provisioned from the file, so it can't be changed in Grafana. The [Grafana test below](#testing-alerts) sends a real alert through it.
10. Grafana no longer downloads plugins when it starts, and uses the versions in its image. Before this, it may have downloaded newer ones into its data volume, which would stay in use. This stops Grafana, lists them and removes them, then starts it again. Komodo sends an alert when Grafana stops, and another when it starts:

    ```sh
    sudo docker stop observability-grafana-1
    sudo docker run --rm -v observability_grafana-data:/data alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e sh -c 'ls -A /data/plugins; rm -rf /data/plugins/* /data/plugins/.[!.]*'
    sudo docker start observability-grafana-1
    ```

    Then check that the dashboards still show logs, which shows that the Loki datasource in the image works.

### Testing alerts

The jobs and backups each have a test of their failure alert, which now also checks ntfy:

- **Jobs (A7):** [Testing the failure alert](#testing-the-failure-alert). Each forced failure sends a notification that the Procedure failed.
- **Backups (A8):** [Testing the backup failure alert](#testing-the-backup-failure-alert). The forced failure sends a notification that `nightly-backups` failed.

**A stopped app (A9, Komodo).** On the server, stop nginx's container without telling Komodo:

```sh
sudo docker stop nginx-nginx-1
```

Within a minute, a notification says the `nginx` stack's state changed. Start it again with Deploy on the stack's page in Komodo.

**An app logging errors (A9, Grafana).** Run a throwaway container that logs an error line every second for 6 minutes. Its labels make Alloy treat it as an app called `job-error-test`, so it needs no change to this repo, and its name starting with `job-` keeps it out of the silence alert. It logs JSON with pino's numeric level 50, which the alert counts as an error:

```sh
sudo docker run --rm --network none \
  --label com.docker.compose.project=job-error-test --label com.docker.compose.service=loop \
  alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e sh -c 'i=0; while [ $i -lt 360 ]; do i=$((i + 1)); echo "{\"level\":50,\"msg\":\"error test $i\"}"; sleep 1; done'
```

About 3 to 5 minutes after it starts, a notification says `job-error-test` logged more than 50 error lines in 5 minutes. Another says it resolved, about 5 to 10 minutes after the container exits. The Apps overview dashboard shows the errors under `job-error-test`. To test a text level instead, replace `50` with `"error"`.

The silence alert isn't part of these tests. It fires 35 to 40 minutes after an app's last line (see [docs/DECISIONS.md](docs/DECISIONS.md)).

### Replacing ntfy

The ntfy server's URL is written in exactly two places, which also fill in the topic. To move to another service, change both:

| Where                                                                   | What                                                                                                                                                                                          |
| ----------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `komodo/alerters.toml`                                                  | The `ntfy` alerter: `endpoint.type` and `endpoint.params.url`, which is `https://ntfy.sh/[[NTFY_TOPIC]]`. Komodo also has Slack, Discord, Pushover and Custom (a JSON webhook) endpoint types |
| `stacks/observability/grafana/provisioning/alerting/notifications.yaml` | The `ntfy` contact point: its `type`, and `settings`, whose `url` is `https://ntfy.sh/$NTFY_TOPIC`. The `ntfy` templates there write ntfy's plain-text message                                |

The topic itself is the `NTFY_TOPIC` secret variable in Komodo. The observability Stack passes it to Grafana as an environment variable, in `komodo/stacks-core.toml` and `stacks/observability/compose.yaml`. A new service's secret, such as a webhook URL or token, can replace it the same way. If the new contact point has another name, change `receiver` in the policy in `notifications.yaml` too, and add the old one's `uid`, `ntfy`, to a `deleteContactPoints` list there, or Grafana keeps it.

## Adding and rolling back apps

[docs/ADDING-AN-APP.md](docs/ADDING-AN-APP.md) explains how to add an app, either one of my own or a third-party one, and how to [roll back](docs/ADDING-AN-APP.md#rolling-back) one of my own by setting `IMAGE_TAG`.

To roll back a Renovate update, or any other change to this repo, revert its commit and push:

```sh
git revert <commit>
git push
```

The revert deploys like any other push. Renovate offers the same update again on its next run. To hold it back until a fixed version is out, add a rule to `packageRules` in `renovate.json`, such as `{ "matchPackageNames": ["nginx"], "allowedVersions": "<1.31.0" }`, and remove it later.

## Public guard

`scripts/public-guard.sh` fails if a value from `.public-guard` appears in a tracked or staged file, or in a file name. `.public-guard` is gitignored, so CI can't see it and skips the check. The pre-commit hook is what enforces it.

To set it up in a clone:

1. Create `.public-guard` in the repo root with one value per line, such as the domain, email addresses, existing subdomains and ntfy topic. Blank lines and lines starting with `#` are ignored. Matching ignores case and includes parts of words, so write a short subdomain as its full hostname.
2. Install the hook:

   ```sh
   ln -s ../../scripts/public-guard.sh .git/hooks/pre-commit
   ```

The hook blocks every commit until `.public-guard` exists. It reports matches by line number and never prints the values.

# Setting up and running the server

How to set up everything in this repo, check that it works and keep it running. The [README](../README.md) explains how it fits together.

- [Setting up from scratch](#setting-up-from-scratch)
- [Public guard](#public-guard)
- [Checking changes locally](#checking-changes-locally)
- [Setting up Cloudflare](#setting-up-cloudflare)
- [Setting up Komodo](#setting-up-komodo)
- [Deploying from GitHub](#deploying-from-github)
- [Protecting the repo](#protecting-the-repo)
- [Alerts](#alerts)
- [Backups](#backups)
- [Scheduled jobs](#scheduled-jobs)
- [Secrets and variables](#secrets-and-variables)
- [Adding, removing and rolling back apps](#adding-removing-and-rolling-back-apps)
- [After a reboot (A11)](#after-a-reboot-a11)
- [Checking for leaked secrets (A12)](#checking-for-leaked-secrets-a12)
- [Handover checklist](#handover-checklist)

## Setting up from scratch

The server needs Linux with Docker Engine and the Docker Compose plugin, version 2.24 or newer (`docker compose version`). Docker must start at boot: `systemctl is-enabled docker` prints `enabled`.

Make Docker wait for the server's DNS settings at boot. On some systems, such as Debian with `allow-hotplug` in `/etc/network/interfaces`, Docker can start before DHCP has filled in `/etc/resolv.conf`. Its containers then can't look up outside names until they are restarted, though everything looks healthy. This takes effect at the next boot:

```sh
sudo mkdir -p /etc/systemd/system/docker.service.d
sudo tee /etc/systemd/system/docker.service.d/wait-for-dns.conf <<'EOF'
[Service]
ExecStartPre=/bin/sh -c 'for i in $(seq 60); do grep -q "^nameserver" /etc/resolv.conf && exit 0; sleep 1; done; echo "No DNS server after 60 seconds, starting anyway"'
EOF
sudo systemctl daemon-reload
```

Do these in order. Each step links to its section below, and the [handover checklist](#handover-checklist) lists the checks that go with them.

1. On your own machine, clone this repo and set up the [public guard](#public-guard), before you commit anything.
2. [Set up Cloudflare](#setting-up-cloudflare) with Terraform, from your own machine.
3. Make the ntfy topic, and add it to `.public-guard`: steps 1 and 2 of [setting up alerts](#setting-up-alerts). Get a Telegram bot token and chat ID: step 1 of [forwarding to Telegram](#forwarding-to-telegram). Komodo needs all three in step 9 of setting up Komodo.
4. On the server, [set up Komodo](#setting-up-komodo). Its first sync deploys `ingress`, `observability`, `ntfy-to-telegram` and the apps in `komodo/apps/`, and adds the jobs, backups and alerter.
5. [Set up deploying from GitHub](#deploying-from-github), including the Renovate app.
6. [Protect the repo](#protecting-the-repo) with GitHub's rulesets and Actions settings.
7. Finish [setting up alerts](#setting-up-alerts), from step 4.
8. [Set up backups](#setting-up-backups), and test a restore.
9. Check the [scheduled jobs](#scheduled-jobs) after their first runs, and test their failure alert.
10. Work through the [handover checklist](#handover-checklist), including the acceptance checks.

After that, changes are made in this repo and pushed, apps are added with [docs/ADDING-AN-APP.md](ADDING-AN-APP.md), and the only regular manual work is merging Renovate's pull requests and [updating Komodo](#updating-komodo).

## Public guard

`scripts/public-guard.sh` fails if a value from `.public-guard` appears in a tracked or staged file, or in a file name. `.public-guard` is gitignored, so CI can't see it and skips the check. The pre-commit hook is what enforces it.

To set it up in a clone:

1. Create `.public-guard` in the repo root with one value per line, such as the domain, email addresses, existing subdomains and ntfy topic. Blank lines and lines starting with `#` are ignored. Matching ignores case and includes parts of words, so write a short subdomain as its full hostname.
2. Install the hook:

   ```sh
   ln -s ../../scripts/public-guard.sh .git/hooks/pre-commit
   ```

The hook blocks every commit until `.public-guard` exists. It reports matches by line number and never prints the values.

## Checking changes locally

`scripts/check-config.py` fails when files that have to change together disagree, such as a config file missing from `config_files`, an app missing from the `homelab-stacks` or `cd-poll` pattern or from the reserved subdomains, or a variable that a compose file needs and its Stack doesn't set. It also fails when a compose file breaks the rules in [ADDING-AN-APP.md](ADDING-AN-APP.md), such as a published port, an image without an exact version, or a Docker socket mount, or when a Grafana dashboard isn't valid JSON or refers to a datasource that isn't in this repo. CI runs it on every push and pull request. To run it before you push, you need Python 3.11 or newer and Docker Compose:

```sh
python3 scripts/check-config.py
```

It only reads the repo, includes files you haven't committed yet, and never prints a value from your own environment or a `.env` file.

`scripts/test-stacks.py` starts the `ingress` and `observability` stacks with dummy values, without cloudflared, and checks that the routes, dashboards, alert rules and logging work, and that Traefik refuses requests from the apps' networks. CI runs it too, before a deploy or a Renovate merge. It needs the same tools, with Docker running, and takes under a minute once it has downloaded about 3 GB of images:

```sh
python3 scripts/test-stacks.py
```

Everything it creates has a random name starting with `homelab-test-`, and is removed at the end. If it is killed before it can clean up, `docker ps -a`, `docker network ls` and `docker volume ls` list what is left, with `--filter name=homelab-test`. While it runs, its copy of Alloy reads the logs of every container on the machine into its own Loki, which is removed with the rest. If the test fails, its output can name your other containers and Compose projects, so read it before you share it. Don't run it on the server: the real Alloy would collect the test's logs, and Grafana would alert half an hour later that the test had stopped logging.

CI also lints every YAML file, the shell scripts and the workflow, and checks the Terraform files without credentials. The commands are in `.github/workflows/validate.yml`. If `terraform fmt -check` fails, run `terraform fmt` in `terraform/cloudflare/`.

## Setting up Cloudflare

This is done once, before Komodo's first sync, because that sync starts the tunnel. Terraform in `terraform/cloudflare/` creates the Access applications, then the tunnel route and DNS record, so that the Access logins are in place before the tunnel serves anything. Apps in `apps_without_access` in `variables.tf` get no Access login, only their own (see [docs/DECISIONS.md](DECISIONS.md)). Run it on your own machine, with Terraform 1.9 or newer.

In the Cloudflare dashboard:

1. Open Zero Trust. If it asks, choose a team name and a plan. The Free plan is enough, but still asks for payment details.
2. In Zero Trust > Integrations > Identity providers, check whether One-time PIN is listed.
3. In DNS > Records, list the existing subdomains that are proxied (orange cloud). Terraform never changes their records, which take priority over its wildcard record. None may be called `komodo`, `grafana`, `traefik`, `whoami`, `nginx`, `linkwarden`, `links`, `bentopdf`, `recipe-manager`, `plan`, `task-planner` or `tasks`. If there is already a record named `*`, stop and decide what to do with it, because `terraform apply` fails while it exists.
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

| Command                                    | Used for                                                            |
| ------------------------------------------ | ------------------------------------------------------------------- |
| `terraform output -raw tunnel_token`       | `TUNNEL_TOKEN` in Komodo                                            |
| `terraform output -raw ci_client_id`       | The deploy job in GitHub Actions and testing Access                 |
| `terraform output -raw ci_client_secret`   | The same                                                            |
| `terraform output -raw homelab_access_aud` | `RECIPE_MANAGER_ACCESS_AUD` and `TASK_PLANNER_ACCESS_AUD` in Komodo |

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
9. In Settings > Variables, create these variables, and every app's own secrets, which are the names in double square brackets in `komodo/apps/*.toml` that start with the app's name. Do this before the first sync, because Komodo leaves a missing variable as written: an app would start with text from this public repo as its password, and its database would keep it. If you are restoring an app's data, use the values you saved, not new ones. The first sync deploys the stacks that need them. [Secrets and variables](#secrets-and-variables) lists every variable and where it is used.

   | Variable                 | Secret | Value                                                                                                     |
   | ------------------------ | ------ | --------------------------------------------------------------------------------------------------------- |
   | `DOMAIN`                 | No     | The domain, without a subdomain                                                                           |
   | `TUNNEL_TOKEN`           | Yes    | From `terraform output -raw tunnel_token`                                                                 |
   | `GRAFANA_ADMIN_PASSWORD` | Yes    | Generated with `openssl rand -hex 32` and saved in a password manager. Only used on Grafana's first start |
   | `NTFY_TOPIC`             | Yes    | The ntfy topic for alerts. See [Setting up alerts](#setting-up-alerts)                                    |
   | `TELEGRAM_BOT_TOKEN`     | Yes    | The Telegram bot's token. See [Forwarding to Telegram](#forwarding-to-telegram)                           |
   | `TELEGRAM_CHAT_ID`       | Yes    | The Telegram chat to send to. See [Forwarding to Telegram](#forwarding-to-telegram)                       |

   Every user can read the values of variables that aren't secret, including the `homelab-ci` user whose key is in GitHub. Turn on Secret for anything else that identifies the setup. `DOMAIN` can stay as it is, because the deploy job already has Komodo's URL.

10. Create a Resource Sync named `homelab` in Git Repo mode:
    - Account `alex9smith`, repo `alex9smith/homelab`, branch `main`, resource path `komodo`.
    - Turn on Delete Unmatched Resources. Leave Managed, Sync Variables and Sync User Groups off, because this repo is public.
    - Don't add its webhook to GitHub.
11. Execute the sync. It adds the `komodo` stack, the [scheduled jobs](#scheduled-jobs), the [backups](#backups) and the [alerter](#alerts), deploys `ingress`, `observability`, `ntfy-to-telegram` and the apps in `komodo/apps/`, and deletes the unused default builder. On a new or rebuilt server, `ingress` usually fails on this first sync, because it joins the networks of the apps in `komodo/apps/`, such as `nginx`, and those may not exist yet: the sync starts every stack at the same time. Run the sync again once the apps are running, and `ingress` deploys. Later syncs don't need this, because the apps' networks already exist.
12. Check ingress:
    - `https://whoami.<domain>` and `https://komodo.<domain>` load after an Access login. From now on, use that Komodo URL instead of the SSH tunnel.
    - `https://nginx.<domain>` shows nginx's welcome page after an Access login.
    - `https://links.<domain>` shows Linkwarden's own login page, without an Access login. Nobody can sign up yet, including you. Either restore its database, or once [pushes deploy](#deploying-from-github), make the first account as in [Linkwarden's accounts](#linkwardens-accounts).
    - In Komodo, at `https://komodo.<domain>`, Pull Images on the `ingress` stack works. This shows that Access lets Komodo's buttons through.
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

14. Run the `cd-poll` Procedure. It finishes without errors, and deploys `recipe-manager` and `task-planner` again, which changes nothing unless an image or compose file has changed.

After that, change Komodo resources in `komodo/`, not in the UI. The sync overwrites UI edits. Variables and secrets are the exception, and exist only in the Komodo UI.

### Updating Komodo

Komodo can't redeploy itself, so Renovate opens a pull request for new Komodo and FerretDB versions instead of merging them. Komodo's two images come in one pull request, with the `komodo-cli` image in `docs/RESTORE.md`, and FerretDB's two come in another. Merge the FerretDB one only when it moves both images to the same FerretDB version. After merging one, run `git pull` in the clone on the server, then the command from step 3. Read FerretDB's release notes first, because its updates can break Komodo's database.

## Deploying from GitHub

Once this is set up, every push to `main` deploys, including Renovate's. After the checks in `.github/workflows/validate.yml` pass, its `deploy` job asks Komodo to run the `homelab-deploy` Procedure. That runs the `homelab` sync, then the `homelab-stacks` Procedure, which redeploys whichever of the stacks in this repo changed. Pull requests never deploy. Until this is set up, the job skips with a warning, and you run `homelab-deploy` in Komodo yourself after each push.

This means that anyone who can push to `main` controls the server.

The job waits for the Procedure to finish, and fails if it fails. The logs are on the Procedure's page in Komodo. Deploys run one at a time, and a push made during a deploy waits in a queue for it to finish. The Procedure always deploys the head of `main`, so a job whose commit is no longer the head skips, and the newest commit's own job deploys it. If the newest commit fails its checks, `homelab-deploy` doesn't run, so earlier commits that hadn't deployed yet wait too, until the next push or a manual run. Container jobs and the nightly backups still use the failing commit, because they pull `main` at each run. A manual run of `homelab-deploy` deploys the failing commit too, so fix it and push instead (see [docs/DECISIONS.md](DECISIONS.md)).

A commit that changes `homelab-deploy` itself in `komodo/procedures.toml` fails its deploy once, because the sync can't update a Procedure while it is running. The `homelab` sync's log says `Procedure busy`, and also `deploys held back` if a stack was due to deploy. To finish it, run the `homelab` sync from its page in Komodo, then run `homelab-deploy`. If the commit changed only a stack's `environment`, neither run deploys that stack, so deploy it from its page. Keep changes to `homelab-deploy` in a commit of their own to avoid that.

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

Renovate merges most minor, patch and digest updates between 02:00 and 06:00, once the version is at least a day old and the checks pass on its branch. The `ntfy-to-telegram` image doesn't wait for the day. Renovate opens a pull request instead for most major updates, and for images and tools that need more care. The `packageRules` in `renovate.json` say which those are, and why. As well as the compose files, it updates the images pinned by tag and digest in `scripts/backup/lib.sh` and in the commands in this file and `docs/RESTORE.md`. Merging a pull request deploys the update, except for:

- Komodo and FerretDB, which you apply as in [Updating Komodo](#updating-komodo).
- The Terraform provider, because CI validates the Terraform files but never applies them. Pull the merged change, then run `terraform init -upgrade` and `terraform apply` in `terraform/cloudflare/`. Commit `.terraform.lock.hcl` if it changed.

When the API key or the Access service token expires, the `deploy` job fails until you replace its secret. Both last a year, so set a reminder to renew them: the service token as in [setting up Cloudflare](#setting-up-cloudflare), and the key by creating a new one on `homelab-ci` and replacing `KOMODO_API_KEY` and `KOMODO_API_SECRET`.

### Checking updates (A3 to A6)

These need Renovate to have run for a day or two. Its Dependency Dashboard issue lists what it has found and when it will act.

- **A3, an automatic update.** Renovate moves nginx to a newer version, because `stacks/apps/nginx/compose.yaml` starts on an older one (see [docs/DECISIONS.md](DECISIONS.md)). Its commit lands on `main` between 02:00 and 06:00, once the version is a day old. In the Actions tab, that commit's `validate` run passed, including `deploy`, and in Komodo the `nginx` stack runs the new version.
- **A3, a manual edit.** Change something harmless in a compose file in this repo, such as the `interval` of nginx's healthcheck, and push. Within 5 minutes the `deploy` job has passed and Komodo shows a new deploy of that stack. Then push a commit that fails a check, such as a Traefik route file with broken indentation. `validate` fails, `deploy` doesn't run, and nothing changes in Komodo. Revert both commits.
- **A4, a major update.** In a commit, change the image in `jobs/hello/compose.yaml` to an older major version that is still published, such as `bash:4.4.23`, which can run the same job. Within a day Renovate opens a pull request labelled `major-update` that moves it to the current major, and doesn't merge it. While it is open, `deploy` is skipped in the `validate` runs for its branch, and Komodo shows no `homelab-deploy` run for it. Merge it, and `deploy` runs. Then put back the image that was there before. A job stack isn't deployed, so nothing restarts either way.
- **A5, rolling back.** Revert Renovate's nginx commit, as in [rolling back](#adding-removing-and-rolling-back-apps). The revert deploys, and the `nginx` stack goes back to the previous version. Renovate offers the update again on its next run, which is fine here.
- **A6, a core update.** When Renovate updates a core image, such as Grafana's minor version, it merges by itself and the stack is redeployed, as for nginx. Komodo and FerretDB updates come as pull requests instead (see [updating Komodo](#updating-komodo)).

## Protecting the repo

Anyone who can push to `main` controls the server, because every push deploys. Do this once, after the Renovate app is installed in step 6 of [deploying from GitHub](#deploying-from-github), because GitHub only offers an app for a bypass list once it is installed.

### The `main` rulesets

`main` gets two rulesets. The first lets only you and Renovate push to it. An actor on a ruleset's bypass list skips every rule in that ruleset, so force pushes and deleting `main` are blocked in a second ruleset that has no bypass list, which applies to you and Renovate too. GitHub applies every ruleset that targets a branch.

Neither ruleset requires pull requests or passing checks. You push to `main` directly, Renovate merges its own branches by pushing them to `main` once their checks have passed, and the `deploy` job runs only after the checks pass on `main`. The `deploy` job, Komodo's sync and its Repo only read the repo, so the rulesets don't affect them.

1. On GitHub, open this repo's Settings. In the sidebar, under Code, planning, and automation, open Rules > Rulesets.
2. Choose New ruleset > New branch ruleset, and fill it in:
   - Ruleset name: `main: who can push`.
   - Enforcement status: Active.
   - Bypass list: choose Add bypass, and select your own GitHub user and the `Renovate` app, then Add Selected. If GitHub doesn't offer your user, choose the Repository admin role instead, which only you have while nobody else is an admin of this repo. Leave both on Always allow.
   - Target branches: choose Add target > Include default branch.
   - Rules: turn on Restrict updates, and leave Restrict deletions and Block force pushes on. Leave every other rule off.
3. Choose Create.
4. Choose New ruleset > New branch ruleset again:
   - Ruleset name: `main: no force pushes`.
   - Enforcement status: Active.
   - Bypass list: leave it empty.
   - Target branches: Add target > Include default branch.
   - Rules: Restrict deletions and Block force pushes only.
5. Choose Create.

To check them:

- Your next push to `main` works. Git may print that it bypassed a rule, which is the first ruleset letting you through. Merging a pull request works too, though GitHub may ask you to confirm that you are bypassing the rules.
- Renovate's next automatic update lands on `main` as a commit by `renovate[bot]`. If an update that should merge itself stays on its branch, or Renovate opens a pull request for it saying it couldn't push, check that the `Renovate` app is on the first ruleset's bypass list.
- Rules > Insights in the repo's settings lists each push to `main` and the rulesets it was checked against.

Don't test the force push block by force pushing `main`. If it isn't working, that push deploys the older commit.

### Pull requests from other people

Pull requests run the checks but never deploy. GitHub doesn't give secrets to pull requests from forks, the `deploy` job only runs on `main`, and the `production` environment only allows `main`. To also stop a stranger's pull request from running anything in Actions until you have read it:

1. In this repo's Settings, open Actions > General.
2. Under Approval for running fork pull request workflows from contributors, choose Require approval for all external contributors, and save.

### What deploys

Only `main` reaches the server. Check these once:

- In Komodo, the `homelab` sync on the Syncs page uses branch `main`. It is set in `komodo/sync.toml`, as is every Stack's and Repo's branch in `komodo/`.
- In this repo's Settings > Webhooks, there are no webhooks. Komodo's sync, stacks and Procedures have theirs turned off, so the `deploy` job is the only thing outside Komodo that can start a deploy of this repo.
- In Settings > Environments, `production` allows only `main`, as set up in step 4 of [deploying from GitHub](#deploying-from-github).

### First-party app repos

A push to a first-party app's `main` deploys within 5 minutes, without any review here, so protect its `main` too: in the app repo, create the `main: no force pushes` ruleset as above. If anyone else, or any bot, can push to the repo, also create `main: who can push`, with yourself and anything that should push on the bypass list, except in `task-planner`'s repo (see below). GitHub's Free plan only enforces rulesets on public repos, so a private app repo needs a paid plan for this.

Do the same for `ntfy-to-telegram`'s repo. It isn't an app, but a push to its `main` publishes an image, and Renovate merges that here overnight without review.

Only the owner of a repo, or an admin of it, can set these up. `task-planner`'s repo belongs to someone else, so ask them (see [docs/DECISIONS.md](DECISIONS.md)). There, only `main: no force pushes` is needed. Don't add `main: who can push`: it would stop the repo's Dependabot updates, which merge with GitHub Actions' own token, and GitHub probably doesn't let a personal account's repo exempt that.

## Alerts

Alerts arrive in one Telegram chat. The internal `ntfy-to-telegram` service forwards them there (see [Forwarding to Telegram](#forwarding-to-telegram)), from two places:

- **Komodo's `ntfy` alerter**, in `komodo/alerters.toml`. It sends when a stack stops, crashes or restarts outside a deploy, a container fails its healthcheck, a Procedure or Action fails, Komodo loses the server or Docker on it, or memory or a disk is too full. Deploys and syncs run in Procedures (`homelab-deploy`, `cd-poll`), so a failed deploy or sync arrives as a failed Procedure, like a failed job or backup. A deploy or sync you start from Komodo's UI and that fails doesn't alert: its page shows the failure.
- **Grafana's `ntfy` contact point**, in `stacks/observability/grafana/provisioning/alerting/notifications.yaml`. It sends Grafana's alert rules: an app logging more than 50 error lines in 5 minutes, or an app that has logged nothing for 30 minutes. When a rule can't query Loki, it sends `DatasourceError` and the rule's title instead, so a Loki outage doesn't look like an app's problem.

Komodo's thresholds are in `komodo/server.toml`: memory at 90% and 95%, and each disk at 85% and 95%. Komodo checks the disk Docker runs on and the disks holding `/srv/data` and `/srv/backups`. CPU alerts show in Komodo's UI only.

**No alert arrives while the service, the server or its internet connection is down.** Nothing outside the server watches it.

Telegram can read the alerts, which name the apps and link to Komodo's URL, so it sees the domain. The topic works as the service's password, and never leaves the server. Someone who learned it couldn't read any alerts, and could only send you messages from the server itself. It is still a long random name, kept in the `NTFY_TOPIC` secret variable in Komodo and never in this repo.

### Setting up alerts

1. Make a topic name, and keep it in a password manager. This command makes one:

   ```sh
   openssl rand -hex 24
   ```

   A topic you choose yourself must be 1 to 64 characters from `A-Z`, `a-z`, `0-9`, `_` and `-` only. Those are the characters the service accepts, and they also keep out `{{`, which would break Grafana's templating of the URL.

2. Add it to `.public-guard` in your clone, so the [public guard](#public-guard) stops it from being committed.
3. In Komodo, under Settings > Variables, create `NTFY_TOPIC` with the topic as its value, and turn on Secret.
4. Do the steps in [forwarding to Telegram](#forwarding-to-telegram), including its test.
5. Check that the push that added alerts has deployed: the Alerters page in Komodo lists `ntfy`. If it doesn't, run `homelab-deploy`.
6. Deploy the `observability` stack from its page in Komodo. Grafana and `ntfy-to-telegram` read the topic only when they start, so deploy both stacks whenever `NTFY_TOPIC` changes. Komodo's alerter reads it each time it sends.
7. On the server, run `git pull` in the clone, then the command from step 3 of [setting up Komodo](#setting-up-komodo). This restarts Komodo with the data and backup disks in its disk checks. On a server set up after alerts were added to this repo, Komodo already has them, and the command changes nothing.
8. In Komodo, open Alerters > `ntfy` and run Test Alerter. A message arrives in Telegram.
9. In Grafana, open Alerting > Contact points. `ntfy` is listed, with a webhook integration. It is provisioned from the file, so it can't be changed in Grafana. The [Grafana test below](#testing-alerts) sends a real alert through it.
10. Grafana no longer downloads plugins when it starts, and uses the versions in its image. Before this, it may have downloaded newer ones into its data volume, which would stay in use. This stops Grafana, lists them and removes them, then starts it again. Komodo sends an alert when Grafana stops, and another when it starts:

    ```sh
    sudo docker stop observability-grafana-1
    sudo docker run --rm -v observability_grafana-data:/data alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e sh -c 'ls -A /data/plugins; rm -rf /data/plugins/* /data/plugins/.[!.]*'
    sudo docker start observability-grafana-1
    ```

    Then check that the dashboards still show logs, which shows that the Loki datasource in the image works. On a server set up after this was added, the list is empty and you can skip the commands, but not this check.

### Testing alerts

The jobs and backups each have a test of their failure alert, which also checks that alerts reach Telegram:

- **Jobs (A7):** [Testing the failure alert](#testing-the-failure-alert). Each forced failure sends a notification that the Procedure failed.
- **Backups (A8):** [Testing the backup failure alert](#testing-the-backup-failure-alert). The forced failure sends a notification that `nightly-backups` failed.

**A stopped app (A9, Komodo).** On the server, stop nginx's container without telling Komodo:

```sh
sudo docker stop nginx-web-1
```

Within a minute, a notification says the `nginx` stack's state changed. Start it again with Deploy on the stack's page in Komodo.

**An app logging errors (A9, Grafana).** Run a throwaway container that logs an error line every second for 6 minutes. Its labels make Alloy treat it as an app called `job-error-test`, so it needs no change to this repo, and its name starting with `job-` keeps it out of the silence alert. It logs JSON with pino's numeric level 50, which the alert counts as an error:

```sh
sudo docker run --rm --network none \
  --label com.docker.compose.project=job-error-test --label com.docker.compose.service=loop \
  alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e sh -c 'i=0; while [ $i -lt 360 ]; do i=$((i + 1)); echo "{\"level\":50,\"msg\":\"error test $i\"}"; sleep 1; done'
```

About 3 to 5 minutes after it starts, a notification says `job-error-test` logged more than 50 error lines in 5 minutes. Another says it resolved, about 5 to 10 minutes after the container exits. The Apps overview dashboard shows the errors under `job-error-test`. To test a text level instead, replace `50` with `"error"`.

The silence alert isn't part of these tests. It fires 35 to 40 minutes after an app's last line (see [docs/DECISIONS.md](DECISIONS.md)).

### Forwarding to Telegram

The `ntfy-to-telegram` stack runs [ntfy-to-telegram](https://github.com/alex9smith/ntfy-to-telegram), which accepts messages like ntfy does and forwards them to Telegram. Komodo's alerter and Grafana's contact point send to it. It is only for services on this server, so it has no port, route or hostname. Containers on the `ingress` network reach it at `http://ntfy-to-telegram:8080/<topic>`, and it refuses every topic except the one in `NTFY_TOPIC`.

1. If you don't have a bot token and chat ID, get them as in steps 1 and 2 of [its README](https://github.com/alex9smith/ntfy-to-telegram#running-it). Use a private browser window for step 2, because the address contains the token and would stay in the browser's history. Keep them in a password manager, and add both to `.public-guard` in your clone.
2. In Komodo, under Settings > Variables, create `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`, and turn on Secret for both. Do this before you push the commit that adds the stack, because Komodo leaves a missing variable as written. `NTFY_TOPIC` has to exist too, from [setting up alerts](#setting-up-alerts).
3. Push, and check in Komodo that the `ntfy-to-telegram` stack is running and healthy.
4. On the server, send a test message from a throwaway container on the `ingress` network. The service's own image has no shell or curl. Paste the topic when it asks. It isn't shown, and doesn't go in the shell history:

   ```sh
   sudo docker run --rm -it --network ingress alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e sh -c 'read -rsp "Topic: " topic; echo; wget -q -O /dev/null --post-data "Test from the server" "http://ntfy-to-telegram:8080/$topic" && echo Sent'
   ```

   It prints `Sent`, and the message arrives in Telegram. An error with `403` means the topic is wrong, and `502` means Telegram couldn't be reached or refused the message: the stack's log in Komodo says why.

The service reads these variables only when it starts, so deploy the stack from its page in Komodo whenever one of them changes.

### Replacing ntfy

The URL that alerts are sent to is written in exactly two places, which also fill in the topic. To move to another service, change both:

| Where                                                                   | What                                                                                                                                                                                          |
| ----------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `komodo/alerters.toml`                                                  | The `ntfy` alerter: `endpoint.type` and `endpoint.params.url`, which is `http://ntfy-to-telegram:8080/[[NTFY_TOPIC]]`. Komodo also has Slack, Discord, Pushover and Custom (a JSON webhook) endpoint types |
| `stacks/observability/grafana/provisioning/alerting/notifications.yaml` | The `ntfy` contact point: its `type`, and `settings`, whose `url` is `http://ntfy-to-telegram:8080/$NTFY_TOPIC`. The `ntfy` templates there write ntfy's plain-text message                                |

The topic itself is the `NTFY_TOPIC` secret variable in Komodo. The observability Stack passes it to Grafana as an environment variable, in `komodo/stacks-core.toml` and `stacks/observability/compose.yaml`. A new service's secret, such as a webhook URL or token, can replace it the same way. If the new contact point has another name, change `receiver` in the policy in `notifications.yaml` too, and add the old one's `uid`, `ntfy`, to a `deleteContactPoints` list there, or Grafana keeps it.

To go back to ntfy.sh, revert the commit that changed both URLs to `ntfy-to-telegram`, push, and subscribe to the topic on the `ntfy.sh` server in the ntfy app on your phone. Anyone who knows the topic can then read the alerts.

## Backups

Two Procedures back up the server every night, before Renovate's 02:00 to 06:00 automerge window. Both are in `komodo/procedures.toml`, and a failure alerts.

| Procedure                | Runs  | What it does                                                                                                                                  |
| ------------------------ | ----- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `komodo-database-backup` | 01:15 | Komodo's built-in backup of its own database, into a dated folder in `/srv/backups/komodo/`. Komodo keeps the newest 14                     |
| `nightly-backups`        | 01:30 | Pulls this repo into the `homelab-scripts` Repo, whose on-pull command runs `scripts/backup/run-all.sh`. That runs every app's backup script |

`run-all.sh` runs each script in `scripts/backup/` except `lib.sh`, as root in the Periphery container. Each writes `/srv/backups/<app>/<YYYY-MM-DD>_<kind>.<ext>`, and the newest 14 of each are kept. A dump that exits with an error, is empty or looks cut short counts as failed, and leaves no file. If any app fails, the Procedure fails. `linkwarden.sh` backs up Linkwarden's database and files, and `recipe-manager.sh` and `task-planner.sh` back up those apps' databases. `komodo.sh` dumps Komodo's own Postgres to prove that the postgres backup works. That dump can't restore Komodo, which is restored from its own backup instead. [docs/RESTORE.md](RESTORE.md) says how to restore each kind, and Komodo.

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

4. Test a restore with [Testing a restore](RESTORE.md#testing-a-restore-a10) in `docs/RESTORE.md`.

To back up a new app, add `scripts/backup/<app>.sh`, which calls a function from `lib.sh` for each of its databases or data folders. `lib.sh` describes the functions, and `komodo.sh` is an example. For files, `backup_files` stops the app's stack while it makes the archive, which can alert, and `backup_files_live` doesn't, for files that are written once and rarely change. The script runs the next night, with no change in Komodo.

### Testing the backup failure alert

One variable makes every dump fail, without changing this repo. The `homelab-scripts` Repo writes it to a file in its clone before each run, and `run-all.sh` reads it from there. Only the values `true` and `empty` do anything, and the scripts back up as normal with any other value, or while the variable doesn't exist.

1. In Komodo, under Settings > Variables, create `BACKUP_FORCE_FAIL` with the value `true`. It doesn't need to be secret.
2. Run the `nightly-backups` Procedure. It fails, and its log says each dump failed on purpose. No backup file is written or changed.
3. Check that a message arrived in Telegram saying the Procedure failed. Komodo sends these through its `ntfy` alerter (see [Alerts](#alerts)).
4. To test the empty-file check too, set the variable to `empty` and run it again. It fails, saying each dump is empty.
5. Delete `BACKUP_FORCE_FAIL`, or set it to `false`, and run `nightly-backups` again. It finishes without errors.

While the variable is `true` or `empty`, the 01:30 run fails and alerts too. It doesn't affect `komodo-database-backup`.

## Scheduled jobs

Jobs are Komodo Procedures with a schedule, in Europe/London time. A Procedure that fails sends an alert. There are two examples, and one app's own job:

| Procedure                 | Defined in                        | Runs                           | What it does                                                                                              |
| ------------------------- | --------------------------------- | ------------------------------ | --------------------------------------------------------------------------------------------------------- |
| `nginx-request`           | `komodo/apps/nginx.toml`          | Every hour from 07:20 to 23:20 | Runs the `nginx-request` Action, which requests nginx's page through Traefik and fails if it doesn't load |
| `job-hello`               | `komodo/procedures.toml`          | 07:30 every day                | Runs `jobs/hello/compose.yaml` once in the `job-hello` stack, which prints a line and exits               |
| `recipe-manager-calendar` | `komodo/apps/recipe-manager.toml` | 00:32 every day                | Runs the `calendar-sync` service in the `recipe-manager` stack, which copies the plan to Google Calendar  |

The HTTP job gets nginx's hostname from the `DOMAIN` variable created in [setting up Komodo](#setting-up-komodo), so neither example needs a new variable to run. No job runs between 01:00 and 07:00, when the nightly backups and Renovate's automerge window run, and updates can restart stacks. The HTTP job tries 3 times, waiting 15 and then 30 seconds between tries, so a short restart doesn't alert.

To check them, open each Procedure in Komodo after its scheduled time. Its last run finished without errors, and `job-hello`'s run shows the container's output. That output is also in the Platform dashboard in Grafana, under the container job panels. `job-hello` shows as down between runs, which is expected: it is never deployed, and it doesn't send stack alerts.

### Testing the failure alert

One variable makes both examples fail, without changing this repo. Each job reads it at every run, and does its work as normal while it doesn't exist.

1. In Komodo, under Settings > Variables, create `JOBS_FORCE_FAIL` with the value `true`. It doesn't need to be secret.
2. Run the `nginx-request` and `job-hello` Procedures from their pages. Both fail, and their logs say they failed on purpose.
3. Check that a message arrived in Telegram for each, saying the Procedure failed. Komodo sends these through its `ntfy` alerter (see [Alerts](#alerts)).
4. Delete `JOBS_FORCE_FAIL`, or set it to `false`, and run both Procedures again. Both finish without errors.

While the variable is `true`, every scheduled run fails and alerts too.

## Secrets and variables

No secret is ever in this repo. Komodo's variables are created in its UI, under Settings > Variables, and the sync never reads or writes them. The TOML in `komodo/` only names them, as `[[NAME]]`, and Komodo fills in the value when it deploys a stack or runs an Action, Repo or alerter. A variable that doesn't exist is left as written, so a missing one shows up as a literal `[[NAME]]`.

Turn on Secret for every variable except those marked No below. Komodo hides secret values in its logs and from other users, including `homelab-ci`, whose key is in GitHub. Never type a value into a Stack's environment in the UI: the next sync removes it, and it could be shown in plain text.

### Platform variables

These exist on every install. The last two exist only while you test an alert.

| Variable                 | Secret | Value                                                                             | Used in                                                                                                                                  |
| ------------------------ | ------ | --------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `DOMAIN`                 | No     | The domain, without a subdomain                                                   | `komodo/stacks-core.toml` (Traefik's routes, Grafana's URL), `komodo/apps/nginx.toml` (the HTTP job), apps' URLs in `komodo/apps/`       |
| `TUNNEL_TOKEN`           | Yes    | `terraform output -raw tunnel_token`                                              | `komodo/stacks-core.toml`, for cloudflared in the `ingress` stack                                                                        |
| `GRAFANA_ADMIN_PASSWORD` | Yes    | Generated. Only used on Grafana's first start                                     | `komodo/stacks-core.toml`, for Grafana in the `observability` stack                                                                      |
| `NTFY_TOPIC`             | Yes    | The ntfy topic, from [setting up alerts](#setting-up-alerts)                      | `komodo/alerters.toml` (Komodo's alerter), `komodo/stacks-core.toml` (Grafana's contact point, and the topic `ntfy-to-telegram` accepts) |
| `TELEGRAM_BOT_TOKEN`     | Yes    | The bot's token, from [forwarding to Telegram](#forwarding-to-telegram)           | `komodo/stacks-core.toml`, for the `ntfy-to-telegram` stack                                                                              |
| `TELEGRAM_CHAT_ID`       | Yes    | The chat to send to, from [forwarding to Telegram](#forwarding-to-telegram)       | `komodo/stacks-core.toml`, for the `ntfy-to-telegram` stack                                                                              |
| `JOBS_FORCE_FAIL`        | No     | `true` to [test the jobs' alert](#testing-the-failure-alert)                      | `komodo/procedures.toml` (`job-hello`), `komodo/apps/nginx.toml` (`nginx-request`)                                                       |
| `BACKUP_FORCE_FAIL`      | No     | `true` or `empty` to [test the backups' alert](#testing-the-backup-failure-alert) | `komodo/procedures.toml` (the `homelab-scripts` Repo)                                                                                    |

### Each app's variables

An app's secrets are named `<APP>_<KEY>`: the app's name in upper case, with `-` as `_`, then what the value is. They are referenced only in the app's own `komodo/apps/<app>.toml`, never in a compose file, which takes them from the environment instead. For an app called `my-app`:

| Variable             | Referenced in `komodo/apps/my-app.toml`                           | Reaches the app as                     |
| -------------------- | ----------------------------------------------------------------- | -------------------------------------- |
| `MY_APP_DB_PASSWORD` | The Stack's `environment`: `DB_PASSWORD = [[MY_APP_DB_PASSWORD]]` | `${DB_PASSWORD:?}` in its compose file |
| `MY_APP_SECRET_KEY`  | The Stack's `environment`: `SECRET_KEY = [[MY_APP_SECRET_KEY]]`   | `${SECRET_KEY:?}` in its compose file  |
| `MY_APP_API_TOKEN`   | An HTTP job's Action `arguments`: `TOKEN = [[MY_APP_API_TOKEN]]`  | `ARGS.TOKEN` in the Action's script    |

For each new app, list the secrets its compose file or jobs need, create each one in Komodo before the push that adds the app, and fill in its value. [docs/ADDING-AN-APP.md](ADDING-AN-APP.md) says where in each section, and how to remove them with the app.

### Secrets that aren't Komodo variables

| Secret                                                                                        | Where it lives                                                                              | Set in                                                    |
| --------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| `KOMODO_DATABASE_PASSWORD`, `KOMODO_INIT_ADMIN_PASSWORD`, `KOMODO_WEBHOOK_SECRET`             | `/etc/komodo/env/core.env` on the server, mode 0600                                         | [Setting up Komodo](#setting-up-komodo), step 2           |
| Komodo's `encryption.key`, `core.key` and `periphery.key`                                     | Komodo's `keys` volume, and your password manager                                           | [Setting up Komodo](#setting-up-komodo), step 4           |
| The GitHub token for Komodo's git account                                                     | Komodo, under Settings > Providers                                                          | [Setting up Komodo](#setting-up-komodo), step 8           |
| The GHCR token for Komodo's registry account, for private first-party app images              | Komodo, under Settings > Providers                                                          | [docs/ADDING-AN-APP.md](ADDING-AN-APP.md), section 1 |
| `homelab-ci`'s API key and secret, the Access service token's ID and secret, and `KOMODO_URL` | GitHub, in the `production` environment's secrets                                           | [Deploying from GitHub](#deploying-from-github), step 4   |
| The Cloudflare API token                                                                      | Nowhere: it is typed in for each `terraform apply`                                          | [Setting up Cloudflare](#setting-up-cloudflare)           |
| `terraform.tfvars` and `terraform.tfstate`                                                    | `terraform/cloudflare/` on your machine, gitignored, and the state in your password manager | [Setting up Cloudflare](#setting-up-cloudflare)           |
| The domain, email addresses, existing subdomains and ntfy topic                               | `.public-guard` in each clone, gitignored                                                   | [Public guard](#public-guard)                             |

## Adding, removing and rolling back apps

[docs/ADDING-AN-APP.md](ADDING-AN-APP.md) explains how to add an app, either a first-party or a third-party one, how to [roll back](ADDING-AN-APP.md#rolling-back) a first-party one by setting `IMAGE_TAG`, and how to [remove](ADDING-AN-APP.md#removing-an-app) one.

To roll back a Renovate update, or any other change to this repo, revert its commit and push:

```sh
git revert <commit>
git push
```

The revert deploys like any other push. Renovate offers the same update again on its next run. To hold it back until a fixed version is out, add a rule to `packageRules` in `renovate.json`, such as `{ "matchPackageNames": ["nginx"], "allowedVersions": "<1.31.0" }`, and remove it later.

### Linkwarden's accounts

Sign-ups are off, set by `NEXT_PUBLIC_DISABLE_REGISTRATION` in `stacks/apps/linkwarden/compose.yaml`. The first account made is the admin.

- **To add another person,** log in as the admin, open the profile menu, then Server Administration, and click the + button. Fill in a display name, a username and a password, and click Create User. They log in with those, and should then change the password in their settings, because the admin knows it. Both passwords need to be long and unique, such as one from a password manager, because nothing else protects the app.
- **On a rebuild without a backup to restore,** there is no admin, so the first account needs sign-ups on. Whoever signs up first becomes the admin, and `links` is normally public, so put the Access login in front of it first. Restoring the database brings the accounts back, so it doesn't need this.
  1. In `terraform/cloudflare/`, with the API token set as in [setting up Cloudflare](#setting-up-cloudflare), run `terraform apply -var 'apps_without_access=[]'`. The plan should only destroy the Bypass applications in `app_bypass`. Until step 5, don't run `terraform apply` without that `-var`.
  2. Open `https://links.<domain>` in a private window. Don't go on until it asks for an Access login.
  3. Set `NEXT_PUBLIC_DISABLE_REGISTRATION` to `"false"` and push. Once it has deployed, create your account at `https://links.<domain>/register`, with a long, unique password.
  4. Set it back to `"true"` and push. Once it has deployed, check that `https://links.<domain>/register` no longer shows a form.
  5. Run `terraform apply`, which should only add the Bypass applications again. `https://links.<domain>` then shows Linkwarden's login in a private window.

## After a reboot (A11)

Docker starts every stack again at boot, not Komodo: every long-running service in this repo has `restart: unless-stopped`. Container jobs have no restart policy, because they run and exit. A container you stopped yourself before the reboot stays stopped.

1. Before rebooting, check in Komodo that every stack is healthy, and note any you have stopped on purpose.
2. Check that Docker starts at boot. This prints `enabled`:

   ```sh
   systemctl is-enabled docker
   ```

3. If `/srv/data` or `/srv/backups` is on another disk, make Docker wait for it at boot. Otherwise Docker can start the containers before the disk is mounted, and they would write to the empty folder underneath it. Run `sudo systemctl edit docker`, add these lines, and save:

   ```ini
   [Unit]
   RequiresMountsFor=/srv/data /srv/backups
   ```

4. Reboot the server with `sudo reboot`. While it comes back, Komodo may send alerts that the server was unreachable and that stacks changed state.
5. After a few minutes, check on the server that every container is running, and those with a healthcheck say `healthy`. Komodo Core may have restarted once or twice while its database started:

   ```sh
   sudo docker ps -a --format 'table {{.Names}}\t{{.Status}}'
   ```

6. Check that containers can look up outside names. This prints an address:

   ```sh
   sudo docker exec komodo-periphery-1 getent hosts github.com
   ```

   If it prints nothing, Docker started before the server had its DNS settings. Check the `wait-for-dns.conf` file from [setting up from scratch](#setting-up-from-scratch), then reboot again.

7. In Komodo, `home` is connected on the Servers page, and the `komodo`, `ingress`, `observability`, `ntfy-to-telegram` and `nginx` stacks, and every app, are running and healthy. `job-hello` shows as down, as it always does between runs.
8. `https://whoami.<domain>`, `https://nginx.<domain>` and `https://grafana.<domain>` load after an Access login, and Grafana's Apps overview dashboard shows logs from after the reboot.

## Checking for leaked secrets (A12)

**In this repo.** The `gitleaks` job in `.github/workflows/validate.yml` scans the whole history on every push and pull request. In the Actions tab, the newest `validate` run on `main` passed, including `gitleaks`.

**In Loki.** Search Loki for each secret, to check that no container logs it. Do this after the secrets have been used: after [setting up alerts](#setting-up-alerts), including Test Alerter, and after the `deploy` job has run at least once.

Loki and Grafana both log every search, and Alloy sends those logs back to Loki. Grafana also keeps a history of searches. So searching for a whole secret would write it into the logs you are checking. Search for a part of each instead: 16 characters from the middle of the value, or a third of it if it is shorter than 48 characters. Any copy of the secret in the logs contains that part, and the rest of the value stays unknown. Don't use the start or end of a token, which can be the same for every token of its kind.

Check these, from your password manager, `/etc/komodo/env/core.env` and Komodo:

- `NTFY_TOPIC`
- `TELEGRAM_BOT_TOKEN`
- `TUNNEL_TOKEN`
- `GRAFANA_ADMIN_PASSWORD`
- `KOMODO_DATABASE_PASSWORD`, `KOMODO_INIT_ADMIN_PASSWORD` and `KOMODO_WEBHOOK_SECRET`
- the GitHub token on Komodo's git account. Periphery puts it in the URL it clones from, so a clone or pull error is the likeliest place for it to leak. Do this one after a sync or deploy has pulled the repo
- the GHCR token on Komodo's registry account, once there is one
- `homelab-ci`'s API secret, and the Access service token's secret
- Komodo's `encryption.key`, `core.key` and `periphery.key`, as saved in step 4 of [setting up Komodo](#setting-up-komodo). For a key with several lines, take the part from a line in the middle, never from a line that starts with `-----`, which is the same in every key
- every app's secret variables

For each one:

1. In Grafana, open Explore, choose the Loki datasource, set the time range to Last 30 days, and switch the query editor to Code.
2. Run this, with the part of the secret between the quotes. If it contains `"` or `\`, put a `\` before each:

   ```
   {app=~".+"} |= "<part of the secret>" != "{app=~" != "%7Bapp%3D"
   ```

   The last two filters leave out the lines in which Loki and Grafana log these searches. The second is for searches that fail or time out, which Loki logs as an encoded URL.

3. It finds nothing. Any line it does find is a leak, unless it is visibly the text of a search, from the `loki` or `grafana` service. The line's labels name the app. Stop it logging the secret, then change the secret. The old value stays in Loki for up to 30 days.

If a search times out, search 7 days at a time. When you have finished, open Query history in Explore and delete these searches.

## Handover checklist

Everything still to do by hand. The checks that need the server were deferred while it was built, so none of these has been done yet.

Setup:

- [ ] The [public guard](#public-guard) is installed in each clone, and `.public-guard` lists the domain, email addresses, existing subdomains and ntfy topic.
- [ ] [Cloudflare](#setting-up-cloudflare): the first `terraform plan` only adds resources, `terraform apply` succeeds, every existing subdomain behaves as before, `.terraform.lock.hcl` is committed, and `terraform.tfstate` is saved in a password manager.
- [ ] [Komodo](#setting-up-komodo), steps 1 to 11: Komodo's keys are saved, `home` is connected, and the `homelab` sync runs without errors. On a new server it needs a second run for `ingress`.
- [ ] Ingress, step 12: `whoami`, `komodo` and `nginx` load after an Access login, `links` shows only Linkwarden's login, Komodo's buttons work through its real URL, existing subdomains behave as before, and `/execute` and `/read` accept the service token and reject requests without it.
- [ ] Logging, step 13: every running stack's logs can be chosen by `app` in Grafana, and the three dashboards show data.
- [ ] `cd-poll`, step 14: it runs by hand without errors.
- [ ] [Deploying from GitHub](#deploying-from-github), steps 1 to 6: Terraform applied again, `homelab-ci` created with Execute on `homelab-deploy` only, the `production` environment limited to `main` with its secrets, a `deploy` run that passes, and the Renovate app installed on this repo only.
- [ ] [Protecting the repo](#protecting-the-repo): both `main` rulesets, approval for external contributors' workflows, and the checks under "What deploys".
- [ ] [Alerts](#setting-up-alerts), steps 1 to 10: Test Alerter arrives in Telegram, Grafana lists the `ntfy` contact point, and the dashboards show logs with Grafana's bundled Loki datasource.
- [ ] [Forwarding to Telegram](#forwarding-to-telegram), steps 1 to 4: the test message arrives in Telegram.
- [ ] [Backups](#setting-up-backups), steps 1 to 4: `/srv/backups` is readable by root only, and both backup Procedures run without errors.
- [ ] A reminder to renew the Access service token and `homelab-ci`'s API key before they expire, a year after they were made.

Acceptance checks:

- [ ] **A1**, when a first-party app is first added: a push to its `main` is live within 10 minutes of CI pushing the image, and a compose-only change within 10 minutes too. See [docs/ADDING-AN-APP.md](ADDING-AN-APP.md), section 2.
- [ ] **A2**, when a first-party app is first added: setting `IMAGE_TAG` to the previous `sha-` tag rolls it back. See [rolling back](ADDING-AN-APP.md#rolling-back).
- [ ] **A3**: Renovate's nginx update merges itself between 02:00 and 06:00 and deploys, a manual edit deploys within 5 minutes, and a push that fails a check deploys nothing. See [checking updates](#checking-updates-a3-to-a6).
- [ ] **A4**: a major update opens a pull request and deploys nothing until it is merged.
- [ ] **A5**: reverting Renovate's commit deploys the previous version.
- [ ] **A6**: a core image update, such as Grafana's, merges itself and deploys, and FerretDB updates open a pull request.
- [ ] **A7**: both jobs run on schedule, and a forced failure of each sends an alert to Telegram. See [testing the failure alert](#testing-the-failure-alert).
- [ ] **A8**: `nightly-backups` makes non-empty files, plus Komodo's own backup, and a forced failure alerts. See [setting up backups](#setting-up-backups) and [testing the backup failure alert](#testing-the-backup-failure-alert).
- [ ] **A9**: stopping nginx's container sends a Komodo alert, and an app logging errors sends a Grafana alert. See [testing alerts](#testing-alerts).
- [ ] **A10**: a Postgres dump restores into a throwaway container. See [testing a restore](RESTORE.md#testing-a-restore-a10).
- [ ] **A11**: after a reboot, every stack comes back healthy. See [after a reboot](#after-a-reboot-a11).
- [ ] **A12**: gitleaks passes, and no secret is found in Loki. See [checking for leaked secrets](#checking-for-leaked-secrets-a12).

Later:

- [ ] Protect `main` in `ntfy-to-telegram`'s repo and each first-party app repo, as in [first-party app repos](#first-party-app-repos).
- [ ] Check A1 and A2 with `recipe-manager`, the first first-party app.
- [ ] When a first-party app with private images is first added: add the GHCR registry account.

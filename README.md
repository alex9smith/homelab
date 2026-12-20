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
| `scripts/`                       | Backup scripts and the public guard                  |
| `docs/`                          | Guides and decisions                                 |
| `.github/workflows/validate.yml` | Checks run on every push and pull request            |

## Setting up Cloudflare

This is done by hand, once, before Komodo's first sync, because that sync starts the tunnel. Keep to this order, so that Access protects everything before the tunnel serves it. `<domain>` is the domain without a subdomain. Paths are in the Cloudflare dashboard.

1. In DNS > Records, find the existing subdomains and note which are proxied (orange cloud). Don't change or delete them: they take priority over the wildcard record added in step 9. None may be called `komodo`, `grafana`, `traefik`, `whoami` or `nginx`.
2. In Zero Trust > Integrations > Identity providers, add One-time PIN if it isn't listed.
3. In Zero Trust > Access controls > Applications, create a self-hosted application for each proxied existing subdomain that doesn't already have one. Use its exact hostname and a policy with action Bypass that includes Everyone. Without this, the wildcard application in step 6 would put a login in front of it.
4. In Zero Trust > Access controls > Service credentials > Service Tokens, create a token named `homelab-ci`. Save its Client ID and Client Secret in a password manager. The deploy job in GitHub Actions will use them.
5. Create a self-hosted application named `homelab-ci` for `komodo.<domain>` with path `execute`. Give it one policy, with action Service Auth, that includes only the `homelab-ci` service token.
6. Create a self-hosted application named `homelab` with a session duration of 24 hours or more, and one policy with action Allow that includes the emails of everyone who should have access. Give it both of these public hostnames:
   - `*.<domain>`
   - `komodo.<domain>` with path `execute/*`. Komodo's UI needs this, or its buttons are blocked by the application from step 5.
7. In Networking > Tunnels, create a tunnel. Don't run the install command it shows. Copy the token from it (the long string starting `eyJ`), which is needed when setting up Komodo.
8. On the tunnel's Routes tab, add one published application: subdomain `*`, your domain, and service URL `http://traefik:80`.
9. In DNS > Records, check for a proxied CNAME record named `*` with target `<tunnel-id>.cfargotunnel.com`. Add it if it isn't there.

If you later delete an existing subdomain's DNS record, delete its Bypass application from step 3 too. Otherwise, an app on this server that uses the same name would be public.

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

4. Save Komodo's keys in a password manager. Its database backups can't be restored without them.

   ```sh
   sudo docker exec komodo-core-1 cat /config/keys/encryption.key /config/keys/core.key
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
   | `TUNNEL_TOKEN`           | Yes    | The tunnel token from the Cloudflare setup                                                                |
   | `GRAFANA_ADMIN_PASSWORD` | Yes    | Generated with `openssl rand -hex 32` and saved in a password manager. Only used on Grafana's first start |

10. Create a Resource Sync named `homelab` in Git Repo mode:
    - Account `alex9smith`, repo `alex9smith/homelab`, branch `main`, resource path `komodo`.
    - Turn on Delete Unmatched Resources. Leave Managed, Sync Variables and Sync User Groups off, because this repo is public.
    - Don't add its webhook to GitHub.
11. Execute the sync. It adds the `komodo` stack, deploys the `ingress` and `observability` stacks, and deletes the unused default builder.
12. Check ingress:
    - `https://whoami.<domain>` and `https://komodo.<domain>` load after an Access login. From now on, use that Komodo URL instead of the SSH tunnel.
    - On that URL, Pull Images on the `ingress` stack works. This shows that Access lets Komodo's buttons through.
    - Every existing subdomain behaves as it did before.
    - This command returns a JSON error from Komodo, because it has no API key. It reads the two headers from the terminal, which keeps the secret out of the shell history.

      ```sh
      curl -i https://komodo.<domain>/execute --json '{}' -H @-
      ```

      Enter these lines, then press Enter and Ctrl-D:

      ```
      CF-Access-Client-Id: <client ID>
      CF-Access-Client-Secret: <client secret>
      ```

      Run it again and press Ctrl-D without entering anything. Cloudflare blocks it instead.

13. Check logging. Open `https://grafana.<domain>` and log in as `admin` with `GRAFANA_ADMIN_PASSWORD`.
    - In the Apps overview dashboard, the `App` dropdown lists every running stack, and choosing one shows its logs.
    - The Ingress and Platform dashboards show data. In Platform, the homelab CI and container job panels stay empty until those exist.

After that, change Komodo resources in `komodo/`, not in the UI. The sync overwrites UI edits. Variables and secrets are the exception, and exist only in the Komodo UI.

### Updating Komodo

Komodo can't redeploy itself. After its image versions change in this repo, run `git pull` in the clone on the server, then the command from step 3.

## Public guard

`scripts/public-guard.sh` fails if a value from `.public-guard` appears in a tracked or staged file, or in a file name. `.public-guard` is gitignored, so CI can't see it and skips the check. The pre-commit hook is what enforces it.

To set it up in a clone:

1. Create `.public-guard` in the repo root with one value per line, such as the domain, email addresses, existing subdomains and ntfy topic. Blank lines and lines starting with `#` are ignored. Matching ignores case and includes parts of words, so write a short subdomain as its full hostname.
2. Install the hook:

   ```sh
   ln -s ../../scripts/public-guard.sh .git/hooks/pre-commit
   ```

The hook blocks every commit until `.public-guard` exists. It reports matches by line number and never prints the values.

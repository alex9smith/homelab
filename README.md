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

## Setting up Komodo

This is done by hand, once. It needs Docker Compose v2.24 or newer.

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
9. Create a Resource Sync named `homelab` in Git Repo mode:
   - Account `alex9smith`, repo `alex9smith/homelab`, branch `main`, resource path `komodo`.
   - Turn on Delete Unmatched Resources. Leave Managed, Sync Variables and Sync User Groups off, because this repo is public.
   - Don't add its webhook to GitHub.
10. Execute the sync. It adds the `komodo` stack and deletes the unused default builder.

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

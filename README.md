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

## Public guard

`scripts/public-guard.sh` fails if a value from `.public-guard` appears in a tracked or staged file, or in a file name. `.public-guard` is gitignored, so CI can't see it and skips the check. The pre-commit hook is what enforces it.

To set it up in a clone:

1. Create `.public-guard` in the repo root with one value per line, such as the domain, email addresses, existing subdomains and ntfy topic. Blank lines and lines starting with `#` are ignored. Matching ignores case and includes parts of words, so write a short subdomain as its full hostname.
2. Install the hook:

   ```sh
   ln -s ../../scripts/public-guard.sh .git/hooks/pre-commit
   ```

The hook blocks every commit until `.public-guard` exists. It reports matches by line number and never prints the values.

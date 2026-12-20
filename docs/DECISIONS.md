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

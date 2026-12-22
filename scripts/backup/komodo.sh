#!/usr/bin/env bash
# Komodo's own Postgres, which holds FerretDB's data. Run by run-all.sh.
# This proves the postgres handler, and docs/RESTORE.md tests restoring it. It can't restore Komodo, because pg_dumpall
# leaves out the rows of FerretDB's catalog tables. Komodo is restored from its own backup, made at 01:15 by the
# komodo-database-backup Procedure into the same folder.
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

# The komodo stack is started with "docker compose -p komodo", and its database service is called postgres.
container=$(compose_container komodo postgres)
backup_postgres komodo "$container"

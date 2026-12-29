#!/usr/bin/env bash
# Linkwarden's database, then its files: saved pages, screenshots, PDFs and uploads. Run by run-all.sh.
# The app keeps running. The database goes first, so that the files it refers to are already there when they are archived,
# and Linkwarden writes each file once and rarely changes it.
#
# Meilisearch isn't backed up. It only holds the search index, which Linkwarden rebuilds from the database. That isn't
# automatic: each link in the database is marked as indexed. docs/RESTORE.md says how to clear the marks.
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

failed=0
# One failing doesn't stop the other. Both have to work for this script to pass.
if ! container=$(compose_container linkwarden postgres) || ! backup_postgres linkwarden "$container"; then failed=1; fi
if ! backup_files_live linkwarden /srv/data/linkwarden/files; then failed=1; fi
exit "$failed"

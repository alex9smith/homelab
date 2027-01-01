#!/usr/bin/env bash
# Fitness tracker's database, which holds all its data, including the original activity files. Run by run-all.sh.
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

container=$(compose_container fitness-tracker postgres)
backup_postgres fitness-tracker "$container"

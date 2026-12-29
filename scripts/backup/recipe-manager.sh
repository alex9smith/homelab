#!/usr/bin/env bash
# Recipe Manager's database, which holds all its data. Run by run-all.sh.
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

container=$(compose_container recipe-manager postgres)
backup_postgres recipe-manager "$container"

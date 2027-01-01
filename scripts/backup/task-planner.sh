#!/usr/bin/env bash
# Task Planner's database, which holds all its data. Run by run-all.sh.
# The app keeps running. Its image has no sqlite3 command, so this uses the one in lib.sh's image.
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

backup_sqlite task-planner task-planner_data household.sqlite

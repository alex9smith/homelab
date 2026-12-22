#!/usr/bin/env bash
# Runs every app's backup script in this folder, then keeps the newest 14 backups of each kind for each app.
# Exits non-zero if any app's backup failed.
#
# Run every night at 01:30 by the nightly-backups Procedure, as the on-pull command of the homelab-scripts Repo
# (komodo/procedures.toml). A non-zero exit fails the Procedure, which sends an alert. It runs as root in the
# Periphery container. To run it by hand on the server instead: sudo scripts/backup/run-all.sh
#
# Environment, all optional:
#   BACKUP_ROOT        where backups go, default /srv/backups. It must already exist.
#   BACKUP_FORCE_FAIL  "true" or "empty" makes every dump fail, to test the alert (see docs/SETUP.md). Anything else
#                      is ignored. In Komodo it comes from .backup.env in the clone, written from the Repo's
#                      environment, which overrides this.
set -euo pipefail
umask 077

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
export BACKUP_ROOT="${BACKUP_ROOT:-/srv/backups}"
export BACKUP_DATE="${BACKUP_DATE:-$(date +%F)}"
export BACKUP_FORCE_FAIL="${BACKUP_FORCE_FAIL:-}"
# Read the one line, never run the file: the value comes from a Komodo variable.
env_file="$here/../../.backup.env"
if [ -f "$env_file" ]; then
  BACKUP_FORCE_FAIL=$(sed -n 's/^BACKUP_FORCE_FAIL=//p' "$env_file" | tail -n 1)
fi
case "$BACKUP_FORCE_FAIL" in
  true | empty) ;;
  *) BACKUP_FORCE_FAIL="" ;;
esac
keep=14
date_glob='[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'

# A missing BACKUP_ROOT means it isn't mounted into Periphery. Creating it would write the backups inside the
# container, where they'd be lost.
if [ ! -d "$BACKUP_ROOT" ] || [ ! -w "$BACKUP_ROOT" ]; then
  echo "ERROR: $BACKUP_ROOT doesn't exist or isn't writable. Is it mounted into the Periphery container?" >&2
  exit 1
fi
# Komodo's dated folders hold its whole database, so nobody else may read any of it.
chmod go-rwx "$BACKUP_ROOT"
if ! docker version --format '{{.Server.Version}}' >/dev/null; then
  echo "ERROR: can't reach Docker" >&2
  exit 1
fi

# One run at a time, in case a manual run overlaps the scheduled one.
if command -v flock >/dev/null; then
  exec 9> "$BACKUP_ROOT/.run-all.lock"
  if ! flock --nonblock 9; then
    echo "ERROR: another backup run is still going" >&2
    exit 1
  fi
fi

case "$BACKUP_FORCE_FAIL" in
  true | empty) echo "BACKUP_FORCE_FAIL is $BACKUP_FORCE_FAIL, so every dump will fail on purpose" ;;
esac

# prune <app>
# Keeps the newest $keep files of each kind, such as 2026-01-31_postgres.sql.gz, and removes leftover partial files.
# Only touches files named by these scripts, so it leaves alone Komodo's own dated backup folders in komodo/.
# Returns 1 if anything couldn't be removed. It's called as "prune || ...", where set -e doesn't apply, so every
# step that can fail checks for itself.
prune() {
  local dir="$BACKUP_ROOT/$1" file path name kinds kind removed
  [ -d "$dir" ] || return 0
  rm -f "$dir"/*.partial || return 1
  # $date_glob is left unquoted below on purpose, so that it matches as a pattern.
  # shellcheck disable=SC2231
  kinds=$(
    for file in "$dir"/$date_glob"_"*; do
      [ -f "$file" ] || continue
      name=${file##*/}
      printf '%s\n' "${name#*_}"
    done | sort -u
  )
  while IFS= read -r kind; do
    [ -n "$kind" ] || continue
    # Names start with the date, so sorting them sorts by age.
    removed=0
    # shellcheck disable=SC2086
    while IFS= read -r path; do
      rm -f -- "$path" || return 1
      removed=$((removed + 1))
    done < <(printf '%s\n' "$dir"/$date_glob"_$kind" | sort -r | tail -n +$((keep + 1)))
    if [ "$removed" -gt 0 ]; then
      echo "$1: removed $removed old $kind backup(s)"
    fi
  done <<< "$kinds"
}

shopt -s nullglob
failed=()
apps=0
for script in "$here"/*.sh; do
  app=$(basename "$script" .sh)
  case "$app" in lib | run-all) continue ;; esac
  apps=$((apps + 1))
  echo "== $app"
  # Each app runs in its own shell, so one failing doesn't stop the others.
  if ! bash "$script"; then
    failed+=("$app")
  fi
  prune "$app" || failed+=("$app (pruning)")
done

# Off-site copies to S3 are planned but not part of this build. A restic step would go here, after every app has
# been backed up and pruned, for example:
#   restic --repo "s3:<endpoint>/<bucket>" backup "$BACKUP_ROOT"
#   restic --repo "s3:<endpoint>/<bucket>" forget --keep-daily 14 --prune
# Its password and S3 keys would be Komodo secret variables, never values in this repo. A failed upload should add
# to $failed, so it alerts like a failed dump.

if [ "${#failed[@]}" -gt 0 ]; then
  echo "ERROR: backups failed for: ${failed[*]}" >&2
  exit 1
fi
echo "All $apps app backup(s) finished"

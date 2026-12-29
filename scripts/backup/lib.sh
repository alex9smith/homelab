# shellcheck shell=bash
# Backup helpers, sourced by each app's script in this folder. run-all.sh runs those scripts. See docs/RESTORE.md.
#
# Each backup_* function writes one file, <BACKUP_ROOT>/<app>/<YYYY-MM-DD>_<kind>.<ext>, and returns non-zero if
# the dump exits non-zero, is empty or fails its check. The file only gets that name once it has passed, so a failed
# dump never leaves a file that looks like a good one.
#
# Database credentials are read inside the database container, from its own environment, so no secret passes through
# these scripts, their arguments or Komodo's logs. The functions expect the variable names of the official images.
#
# These scripts run as root in the Periphery container, which has bash, coreutils, gzip, tar and the docker CLI.
# Paths under BACKUP_ROOT and DATA_ROOT are the same inside and outside that container.

set -o pipefail
# Backups are readable by root only.
umask 077

# Images for short-lived containers, pinned by tag and digest. Renovate updates both (see renovate.json).
# keinos/sqlite3 is one person's image, and runs as root with the app's data mounted, so Renovate opens a pull request
# for it instead of merging: check the new version before merging it. If an app's own container has sqlite3, its
# script can use that through docker exec instead.
BACKUP_SQLITE_IMAGE="keinos/sqlite3:3.55.0@sha256:0138718854c2b65d4134b2f835e9feede6245f72064efbc86a0dc702f7850329"
BACKUP_TAR_IMAGE="alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e"
# For backup_files_live, which needs the exit statuses of GNU tar. Alpine has BusyBox tar.
BACKUP_GNU_TAR_IMAGE="debian:13.8-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979"

: "${BACKUP_ROOT:=/srv/backups}"
: "${BACKUP_DATE:=$(date +%F)}"
# "true" makes every dump exit non-zero, and "empty" makes every dump write nothing. Anything else is ignored.
# run-all.sh sets it from the BACKUP_FORCE_FAIL Komodo variable, to test the failure alert (see docs/SETUP.md).
: "${BACKUP_FORCE_FAIL:=}"
# Seconds that backup_files_live waits before it tries again.
: "${BACKUP_RETRY_WAIT:=30}"

backup_log() { printf '%s\n' "$*" >&2; }
backup_error() { printf 'ERROR: %s\n' "$*" >&2; }

# compose_container <project> <service>
# Prints the ID of the one running container of a compose service, or fails.
compose_container() {
  local project=$1 service=$2 ids count
  ids=$(docker ps --quiet \
    --filter "label=com.docker.compose.project=$project" \
    --filter "label=com.docker.compose.service=$service") || return 1
  count=$(printf '%s' "$ids" | grep -c .) || true
  if [ "$count" -ne 1 ]; then
    backup_error "expected 1 running container for service $service of $project, found $count"
    return 1
  fi
  printf '%s\n' "$ids"
}

# _backup_write <app> <kind> <ext> <last_line> <producer> [args...]
# Runs the producer with its output going to a temporary file, checks the result, then gives the file its final name.
# A gzipped file (<ext> ending in .gz) must be valid gzip and not empty inside. If <last_line> isn't empty, the last
# lines of the dump must contain it: dump tools write a closing comment only when they finish, so this catches a dump
# that stopped early but still exited 0. The functions below pass their producers.
_backup_write() {
  local app=$1 kind=$2 ext=$3 last_line=$4
  shift 4
  local dir="$BACKUP_ROOT/$app"
  local final="$dir/${BACKUP_DATE}_${kind}.${ext}"
  local partial="$final.partial"

  case "$BACKUP_FORCE_FAIL" in
    true) set -- _backup_forced_exit ;;
    empty) set -- true ;;
  esac

  # Never create BACKUP_ROOT here: if it's missing, it isn't mounted, and files would vanish with the container.
  if [ ! -d "$BACKUP_ROOT" ]; then
    backup_error "$BACKUP_ROOT doesn't exist. Is it mounted into the Periphery container?"
    return 1
  fi
  if [ ! -d "$dir" ]; then
    mkdir -m 700 "$dir" || return 1
  fi
  rm -f "$partial"
  backup_log "$app: writing $final"
  if ! "$@" > "$partial"; then
    rm -f "$partial"
    backup_error "$app: the $kind dump exited with an error"
    return 1
  fi
  if ! _backup_check "$partial" "$ext" "$last_line"; then
    rm -f "$partial"
    backup_error "$app: the $kind dump failed its check"
    return 1
  fi
  mv -f "$partial" "$final" || { rm -f "$partial"; return 1; }
  backup_log "$app: wrote $(wc -c < "$final" | tr -d " ") bytes"
}

# _backup_check <file> <ext> <last_line>
_backup_check() {
  local file=$1 ext=$2 last_line=$3
  if [ ! -s "$file" ]; then
    backup_error "the dump is empty"
    return 1
  fi
  case "$ext" in
    *.gz)
      if ! gzip --test "$file"; then
        backup_error "the dump isn't valid gzip"
        return 1
      fi
      # Gzip of nothing isn't an empty file, so look inside too.
      if [ "$(gzip -dc "$file" | head -c 1 | wc -c)" -eq 0 ]; then
        backup_error "the dump is empty"
        return 1
      fi
      # No grep -q: it can exit before tail has finished writing, which pipefail would count as a failure.
      if [ -n "$last_line" ] && ! gzip -dc "$file" | tail -n 5 | grep -F -- "$last_line" >/dev/null; then
        backup_error "the dump doesn't end with \"$last_line\", so it may be incomplete"
        return 1
      fi
      ;;
  esac
}

_backup_forced_exit() {
  backup_error "failing on purpose, because BACKUP_FORCE_FAIL is true"
  return 1
}

# --- postgres ---------------------------------------------------------------

_backup_postgres_dump() {
  local container=$1
  # Single quotes: the variables are expanded by the shell inside the container.
  # shellcheck disable=SC2016
  docker exec "$container" sh -c '
    if [ -n "${POSTGRES_PASSWORD_FILE:-}" ]; then export PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"
    elif [ -n "${POSTGRES_PASSWORD:-}" ]; then export PGPASSWORD="$POSTGRES_PASSWORD"
    fi
    exec pg_dumpall --username="${POSTGRES_USER:-postgres}"
  ' | gzip -c
}

# backup_postgres <app> <container> [label]
# Every database, role and setting in the cluster, with pg_dumpall. No downtime.
backup_postgres() {
  _backup_write "$1" "postgres${3:+-$3}" sql.gz "PostgreSQL database cluster dump complete" _backup_postgres_dump "$2"
}

# --- mariadb / mysql --------------------------------------------------------

_backup_mariadb_dump() {
  local container=$1
  # Dumps as root, using the root password from the container's environment. MYSQL_PWD keeps it out of the process
  # list. An image started with a random or empty root password needs its own function.
  # shellcheck disable=SC2016
  docker exec "$container" sh -c '
    if [ -n "${MARIADB_ROOT_PASSWORD_FILE:-}" ]; then MYSQL_PWD="$(cat "$MARIADB_ROOT_PASSWORD_FILE")"
    elif [ -n "${MYSQL_ROOT_PASSWORD_FILE:-}" ]; then MYSQL_PWD="$(cat "$MYSQL_ROOT_PASSWORD_FILE")"
    else MYSQL_PWD="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}"
    fi
    export MYSQL_PWD
    if command -v mariadb-dump >/dev/null 2>&1; then dump=mariadb-dump; else dump=mysqldump; fi
    exec "$dump" --user=root --all-databases --single-transaction --routines --events
  ' | gzip -c
}

# backup_mariadb <app> <container> [label]
# Every database, with mariadb-dump, or mysqldump in a MySQL container. No downtime for InnoDB tables.
backup_mariadb() {
  _backup_write "$1" "mariadb${3:+-$3}" sql.gz "-- Dump completed" _backup_mariadb_dump "$2"
}

# --- mongodb ----------------------------------------------------------------

_backup_mongodb_dump() {
  local container=$1
  # With a root user, mongodump reads the password from stdin, which keeps it out of the process list.
  # shellcheck disable=SC2016
  docker exec "$container" sh -c '
    if [ -n "${MONGO_INITDB_ROOT_PASSWORD_FILE:-}" ]; then pw="$(cat "$MONGO_INITDB_ROOT_PASSWORD_FILE")"
    else pw="${MONGO_INITDB_ROOT_PASSWORD:-}"
    fi
    if [ -n "${MONGO_INITDB_ROOT_USERNAME:-}" ]; then
      printf "%s\n" "$pw" | mongodump --quiet --archive --gzip \
        --username="$MONGO_INITDB_ROOT_USERNAME" --authenticationDatabase=admin
    else
      exec mongodump --quiet --archive --gzip
    fi
  '
}

# backup_mongodb <app> <container> [label]
# Every database, as one mongodump archive. Gzip is applied inside the archive, so restore it with
# mongorestore --archive --gzip, not gunzip. No downtime.
backup_mongodb() {
  _backup_write "$1" "mongodb${3:+-$3}" archive "" _backup_mongodb_dump "$2"
}

# --- sqlite -----------------------------------------------------------------

_backup_sqlite_dump() {
  local source=$1 db=$2
  # Runs as root, because the image's own user can't read most apps' files. SQLite gives any file it creates
  # next to the database, such as the -shm file, the database file's owner.
  # shellcheck disable=SC2016
  docker run --rm --network none --user 0:0 --volume "$source:/data" --entrypoint sh "$BACKUP_SQLITE_IMAGE" -c '
    set -e
    # Without this check, sqlite3 would back up a new, empty database.
    if [ ! -f "/data/$1" ]; then echo "/data/$1 not found" >&2; exit 1; fi
    sqlite3 "/data/$1" ".backup /tmp/backup.db"
    result="$(sqlite3 /tmp/backup.db "PRAGMA quick_check;")"
    if [ "$result" != ok ]; then echo "quick_check of the copy failed: $result" >&2; exit 1; fi
    cat /tmp/backup.db
  ' sh "$db" | gzip -c
}

# backup_sqlite <app> <source> <db> [label]
# A consistent copy of a SQLite database, made with sqlite3's .backup while the app keeps running.
# <source> is a named volume, or an absolute path under DATA_ROOT. <db> is the database file's path inside it.
backup_sqlite() {
  local source=$2
  if [ "${source#/}" != "$source" ] && [ ! -d "$source" ]; then
    backup_error "$1: $source isn't a directory"
    return 1
  fi
  if [ "${source#/}" = "$source" ] && ! docker volume inspect "$source" >/dev/null 2>&1; then
    backup_error "$1: there is no volume called $source"
    return 1
  fi
  _backup_write "$1" "sqlite${4:+-$4}" db.gz "" _backup_sqlite_dump "$source" "$3"
}

# --- files ------------------------------------------------------------------

# _backup_source_exists <app> <source>
_backup_source_exists() {
  local app=$1 source=$2
  if [ "${source#/}" != "$source" ] && [ ! -d "$source" ]; then
    backup_error "$app: $source isn't a directory"
    return 1
  fi
  if [ "${source#/}" = "$source" ] && ! docker volume inspect "$source" >/dev/null 2>&1; then
    backup_error "$app: there is no volume called $source"
    return 1
  fi
}

# _backup_tar <source> [image]
# A directory is archived with this container's own tar, which is GNU tar, and a volume with the tar in <image>.
_backup_tar() {
  local source=$1 image=${2:-$BACKUP_TAR_IMAGE}
  if [ "${source#/}" != "$source" ]; then
    tar --create --file=- --directory="$source" .
  else
    docker run --rm --network none --volume "$source:/data:ro" "$image" tar -c -f - -C /data .
  fi
}

_backup_files_dump() {
  local stack=$1 source=$2 ids rc=0
  local -a containers=()
  # This function's output is the archive, so Docker's own output goes to stderr.
  ids=$(docker ps --quiet --filter "label=com.docker.compose.project=$stack") || return 1
  if [ -n "$ids" ]; then
    read -r -d '' -a containers <<< "$ids" || true
    backup_log "stopping ${#containers[@]} container(s) of $stack"
    docker stop "${containers[@]}" >&2 || rc=1
  fi
  if [ "$rc" -eq 0 ]; then
    _backup_tar "$source" | gzip -c || rc=1
  fi
  # Always start them again, even if stopping or the archive failed. If this script is killed before here, the
  # stack stays stopped until it is started from Komodo.
  if [ "${#containers[@]}" -gt 0 ]; then
    backup_log "starting $stack again"
    if ! docker start "${containers[@]}" >&2; then
      backup_error "couldn't start every container of $stack again"
      rc=1
    fi
  fi
  return "$rc"
}

# backup_files <app> <stack> <source> [label]
# A tar.gz of a directory or volume, taken with the stack's running containers stopped, so nothing changes during it.
# <source> is a named volume, or an absolute path under DATA_ROOT. Downtime lasts as long as the archive takes.
backup_files() {
  local app=$1 stack=$2 source=$3
  if [ "$stack" = komodo ]; then
    # Stopping it would stop the Periphery container running this script.
    backup_error "$app: the komodo stack can't be stopped for a files backup"
    return 1
  fi
  _backup_source_exists "$app" "$source" || return 1
  _backup_write "$app" "files${4:+-$4}" tar.gz "" _backup_files_dump "$stack" "$source"
}

_backup_files_live_dump() {
  local source=$1
  local -a statuses
  _backup_tar "$source" "$BACKUP_GNU_TAR_IMAGE" | gzip -c
  statuses=("${PIPESTATUS[@]}")
  # GNU tar exits 1 only when a file changed, shrank or was removed while it was read. Errors such as an unreadable
  # file are 2, and Docker's own are higher.
  if [ "${statuses[0]}" -eq 1 ] && [ "${statuses[1]}" -eq 0 ]; then _backup_files_changed=1; fi
  [ "${statuses[0]}" -eq 0 ] && [ "${statuses[1]}" -eq 0 ]
}

# backup_files_live <app> <source> [label]
# The same archive as backup_files, taken while the app keeps running, so with no downtime. If a file changes while
# the archive is made, it tries again, up to 3 times in all, and then fails. Any other error fails straight away.
# Only for files that are written once and then left alone, such as saved pages or uploads, never for a database. If
# a database refers to the files, back it up first, so that they are already there when the archive is made.
backup_files_live() {
  local app=$1 source=$2 attempt
  _backup_source_exists "$app" "$source" || return 1
  for attempt in 1 2 3; do
    # Set by _backup_files_live_dump. A forced failure doesn't run that, so it isn't tried again.
    _backup_files_changed=0
    if _backup_write "$app" "files${3:+-$3}" tar.gz "" _backup_files_live_dump "$source"; then return 0; fi
    if [ "$_backup_files_changed" -eq 0 ]; then return 1; fi
    if [ "$attempt" -lt 3 ]; then
      backup_log "$app: files changed during attempt $attempt of 3, trying again in $BACKUP_RETRY_WAIT seconds"
      sleep "$BACKUP_RETRY_WAIT"
    fi
  done
  backup_error "$app: files changed during every attempt"
  return 1
}

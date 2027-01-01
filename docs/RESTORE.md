# Restoring backups

How to restore each kind of backup made by `scripts/backup/`, and Komodo's own database backup. [Testing a restore](#testing-a-restore-a10) restores Komodo's Postgres into a throwaway container, which is the restore test to run after setup and now and then afterwards.

## Where the backups are

Every night at 01:30, the `nightly-backups` Procedure runs `scripts/backup/run-all.sh`, which writes one file per app and kind:

```
/srv/backups/<app>/<YYYY-MM-DD>_<kind>.<ext>
```

| Kind       | File                       | Made with                                                   |
| ---------- | -------------------------- | ----------------------------------------------------------- |
| `postgres` | `<date>_postgres.sql.gz`   | `pg_dumpall`, gzipped                                       |
| `mariadb`  | `<date>_mariadb.sql.gz`    | `mariadb-dump --all-databases` or `mysqldump`, gzipped      |
| `mongodb`  | `<date>_mongodb.archive`   | `mongodump --archive --gzip`. Not a gzip file: don't gunzip |
| `sqlite`   | `<date>_sqlite.db.gz`      | sqlite3's `.backup`, gzipped                                |
| `files`    | `<date>_files.tar.gz`      | `tar` of a directory or volume, gzipped                     |

An app with more than one of a kind has a label after it, such as `<date>_sqlite-media.db.gz`. The newest 14 of each are kept.

Komodo's own database backup is in dated folders, such as `/srv/backups/komodo/2026-01-31_01-15-00/`, made at 01:15 by the `komodo-database-backup` Procedure. Komodo keeps the newest 14.

Everything is readable by root only, so the commands below use `sudo`. Containers are named `<stack>-<service>-1`, such as `komodo-postgres-1`. `sudo docker ps` lists them.

Before restoring, check that the file is complete. A file with a date in its name always passed the scripts' checks, but test it anyway:

```sh
sudo gzip --test /srv/backups/<app>/<date>_<kind>.<ext>   # not for mongodb archives
```

The scripts don't back up while restoring, so if a restore runs past 01:30, the night's backup of that app may fail and alert.

For a first-party app, such as `recipe-manager`, `cd-poll` starts a stopped stack again within 5 minutes. Before restoring, keep it down as in "Stopping the app" under [Changing the app](ADDING-AN-APP.md#changing-the-app). Also set `schedule_enabled = false` on its scheduled jobs in `komodo/apps/<app>.toml`, because a job run in its stack uses `docker compose run`, which starts the database that the job depends on. Put its settings back afterwards.

## postgres

`pg_dumpall` restores into a new, empty database server. Restoring over an existing one stops on objects that already exist.

1. In Komodo, stop the app's stack.
2. Move the database's data directory aside, so Postgres starts empty, for example:

   ```sh
   sudo mv /srv/data/<app>/postgres /srv/data/<app>/postgres.before-restore
   ```

   If the data is in a named volume instead, leave it, and use [Restoring over existing databases](#restoring-over-existing-databases) below.

3. Start only the database container, and wait until it accepts connections. `-h 127.0.0.1` waits for the real server, not the one Postgres runs while it first sets up:

   ```sh
   sudo docker start <app>-<db service>-1
   until sudo docker exec <app>-<db service>-1 pg_isready -h 127.0.0.1 -q; do sleep 2; done
   ```

4. Restore. The role the container was created with already exists, so expect one `role "<user>" already exists` error. If the image sets `POSTGRES_DB` to something other than `postgres`, that database exists too, so also expect a `database "<name>" already exists` error:

   ```sh
   sudo gunzip -c /srv/backups/<app>/<date>_postgres.sql.gz |
     sudo docker exec -i <app>-<db service>-1 sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres -q'
   ```

5. Start the stack in Komodo, and check the app. Once it works, delete the `.before-restore` directory.

### Restoring over existing databases

For a database in a named volume, drop the app's databases first, then restore into the same server. Stop the app's other containers with `sudo docker stop`, so nothing reconnects. List the databases with `\l` in `psql`, then drop each one the app uses, except `postgres`:

```sh
sudo docker exec -it <app>-<db service>-1 sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres'
# then, in psql: DROP DATABASE <name> WITH (FORCE);
```

Restore with the command in step 4. Roles that exist give `already exists` errors, which are harmless. If the app keeps its tables in the `postgres` database itself, as Komodo does, they conflict instead, so use the steps above with a fresh data directory.

## mariadb / mysql

The dump drops and recreates each table, so it restores over the running server. It includes the `mysql` database, so users and passwords go back to how they were at the time of the backup.

1. In Komodo, stop every service of the app except the database, or stop the stack and start only the database container with `sudo docker start <app>-<db service>-1`.
2. Restore, as root, with the root password from the container's environment. Like the backup, this reads the password from the file that `MARIADB_ROOT_PASSWORD_FILE` or `MYSQL_ROOT_PASSWORD_FILE` names, if the container has one, and otherwise from `MARIADB_ROOT_PASSWORD` or `MYSQL_ROOT_PASSWORD`. It uses `mysql` in a container without `mariadb`:

   ```sh
   sudo gunzip -c /srv/backups/<app>/<date>_mariadb.sql.gz |
     sudo docker exec -i <app>-<db service>-1 sh -c '
       if [ -n "${MARIADB_ROOT_PASSWORD_FILE:-}" ]; then MYSQL_PWD="$(cat "$MARIADB_ROOT_PASSWORD_FILE")"
       elif [ -n "${MYSQL_ROOT_PASSWORD_FILE:-}" ]; then MYSQL_PWD="$(cat "$MYSQL_ROOT_PASSWORD_FILE")"
       else MYSQL_PWD="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}"
       fi
       export MYSQL_PWD
       if command -v mariadb >/dev/null 2>&1; then exec mariadb --user=root; else exec mysql --user=root; fi'
   ```

3. Start the stack in Komodo.

## mongodb

`mongorestore` reads the archive, and `--drop` replaces each collection that is in it. The archive is gzipped inside, so pass it as it is with `--gzip`.

1. In Komodo, stop every service of the app except the database.
2. Copy the archive into the container and restore it. Like the backup, this logs in as the root user from the container's environment, if it has one, with the password from the file that `MONGO_INITDB_ROOT_PASSWORD_FILE` names, or else from `MONGO_INITDB_ROOT_PASSWORD`:

   ```sh
   sudo docker cp /srv/backups/<app>/<date>_mongodb.archive <app>-<db service>-1:/tmp/restore.archive
   sudo docker exec <app>-<db service>-1 sh -c '
     if [ -n "${MONGO_INITDB_ROOT_PASSWORD_FILE:-}" ]; then pw="$(cat "$MONGO_INITDB_ROOT_PASSWORD_FILE")"
     else pw="${MONGO_INITDB_ROOT_PASSWORD:-}"
     fi
     if [ -n "${MONGO_INITDB_ROOT_USERNAME:-}" ]; then
       printf "%s\n" "$pw" | mongorestore --archive=/tmp/restore.archive --gzip --drop \
         --username="$MONGO_INITDB_ROOT_USERNAME" --authenticationDatabase=admin
     else
       mongorestore --archive=/tmp/restore.archive --gzip --drop
     fi
     rc=$?; rm -f /tmp/restore.archive; exit $rc'
   ```

3. Start the stack in Komodo.

## sqlite

The backup is a complete database file. Put it back with the app stopped, and remove the old write-ahead log, which belongs to the old file.

1. In Komodo, stop the app's stack.
2. For a database under `/srv/data`, keep the old file and write the backup over it. Writing into the existing file keeps its owner:

   ```sh
   cd /srv/data/<app>
   sudo cp -p <db file> <db file>.before-restore
   sudo sh -c 'gunzip -c /srv/backups/<app>/<date>_sqlite.db.gz > <db file>'
   sudo rm -f <db file>-wal <db file>-shm
   ```

   For a database in a named volume, do the same through a container:

   ```sh
   sudo gunzip -c /srv/backups/<app>/<date>_sqlite.db.gz |
     sudo docker run --rm -i -v <volume>:/data alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e \
       sh -c 'cp -p "/data/$1" "/data/$1.before-restore" && cat > "/data/$1" && rm -f "/data/$1-wal" "/data/$1-shm"' sh <db file>
   ```

3. Start the stack in Komodo, and check the app. Once it works, delete the `.before-restore` file.

### Task Planner

Task Planner keeps everything in `household.sqlite`, in the `task-planner_data` volume. The app runs as user 1000, not root, and needs a database that belongs to that user. The steps below write into the existing file, which keeps its owner. On a new server, let the stack start once before restoring, so that the app creates the volume and an empty database for you to replace.

1. Keep the app down, as described for first-party apps under [Where the backups are](#where-the-backups-are), and stop the `task-planner` stack in Komodo.
2. Restore the backup, then list the files. `gzip --test` comes first because a missing or damaged backup would otherwise leave an empty database, which the app starts with as if it were new. Both `household.sqlite` and `household.sqlite.before-restore` should belong to `1000 1000`, and there should be no `-wal` or `-shm` file:

   ```sh
   sudo gzip --test /srv/backups/task-planner/<date>_sqlite.db.gz &&
     sudo gunzip -c /srv/backups/task-planner/<date>_sqlite.db.gz |
     sudo docker run --rm -i -v task-planner_data:/data alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e \
       sh -c 'cp -p "/data/$1" "/data/$1.before-restore" && cat > "/data/$1" && rm -f "/data/$1-wal" "/data/$1-shm"' sh household.sqlite
   sudo docker run --rm -v task-planner_data:/data alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e ls -ln /data
   ```

3. Put the app's settings back and push, which starts it again. It updates an older database to its own version as it starts, but doesn't start with a database from a newer version. So when going back to an earlier image, set `IMAGE_TAG` as in [rolling back](ADDING-AN-APP.md#rolling-back), and use a backup from before the update.
4. Check the app. Once it works, delete the old copy:

   ```sh
   sudo docker run --rm -v task-planner_data:/data alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e rm /data/household.sqlite.before-restore
   ```

## files

The archive holds the contents of the directory or volume, with each file's owner and permissions.

1. In Komodo, stop the app's stack.
2. For a directory, move it aside and unpack the archive in its place. `--numeric-owner` keeps the owners' IDs as they were, whatever users the server has:

   ```sh
   sudo mv /srv/data/<app>/<dir> /srv/data/<app>/<dir>.before-restore
   sudo mkdir /srv/data/<app>/<dir>
   sudo tar -xzpf /srv/backups/<app>/<date>_files.tar.gz --numeric-owner -C /srv/data/<app>/<dir>
   ```

   For a named volume, empty it and unpack the archive into it:

   ```sh
   sudo docker run --rm -i -v <volume>:/data alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e \
     sh -c 'find /data -mindepth 1 -delete && tar -xzpf - -C /data' < /srv/backups/<app>/<date>_files.tar.gz
   ```

3. Start the stack in Komodo, and check the app. Once it works, delete the `.before-restore` directory.

## Linkwarden's search index

Linkwarden's Meilisearch index isn't backed up, because the app rebuilds it from its database. Rebuild it after restoring that database, or when Meilisearch moves to another minor version, which can't open the old index. The app only indexes links that its database doesn't mark as indexed, so an empty index stays empty until the marks are cleared.

1. In Komodo, stop the `linkwarden` stack.
2. Move the old index aside:

   ```sh
   sudo mv /srv/data/linkwarden/meilisearch /srv/data/linkwarden/meilisearch.before-rebuild
   ```

3. Start the stack in Komodo. If you are changing Meilisearch's version, merge the pull request that changes it instead, which deploys it. That is normally a Linkwarden update, because Renovate doesn't offer Meilisearch's own.
4. Once the stack is healthy, clear the marks. Linkwarden then indexes 50 links about every 10 seconds, and logs how many are left:

   ```sh
   sudo docker exec linkwarden-postgres-1 psql -U postgres -c 'UPDATE "Link" SET "indexVersion" = NULL'
   ```

5. Check that searching in Linkwarden finds a link, then delete the `.before-rebuild` directory.

## Komodo's own database

Restore Komodo from its own backup, made at 01:15 by the `komodo-database-backup` Procedure. The nightly Postgres dump from `scripts/backup/komodo.sh` can't restore Komodo: it proves that the postgres backup works, which is what [Testing a restore](#testing-a-restore-a10) checks. FerretDB keeps its list of collections and indexes in tables that belong to the DocumentDB extension, and `pg_dumpall` leaves out the data of such tables, so in a restored copy the collections' data is there but FerretDB can't find it.

Komodo's backup needs Komodo's keys from step 4 of [setting up Komodo](SETUP.md#setting-up-komodo). Komodo encrypts secrets in its database with `encryption.key`, and doesn't start with a different one. Periphery rejects a Core without the same `core.key`. The restored database pins Periphery's public key on the `home` Server, so Core rejects a Periphery without the same `periphery.key` until you accept its new key.

To rebuild Komodo from its own backup on an empty server, or after removing the `komodo` stack's volumes:

1. Clone this repo and recreate `/etc/komodo/env/` as in steps 1 and 2 of [setting up Komodo](SETUP.md#setting-up-komodo), with the same `KOMODO_DATABASE_PASSWORD`. Put the backup folders back in `/srv/backups/komodo/`.
2. Create Komodo's containers and volumes without starting them, then start only the database services:

   ```sh
   compose="docker compose -p komodo -f stacks/komodo/compose.yaml --env-file /etc/komodo/env/core.env --env-file /etc/komodo/env/periphery.env"
   sudo $compose up --no-start
   sudo $compose up -d postgres ferretdb
   ```

3. Restore the newest complete backup with Komodo's CLI, at the same version as Komodo Core in `stacks/komodo/compose.yaml`. This reads only the two values it needs from `core.env`, and passes the password to the container through the environment, so it isn't on the command line:

   ```sh
   sudo sh -c '
     KOMODO_CLI_DATABASE_TARGET_PASSWORD="$(sed -n "s/^KOMODO_DATABASE_PASSWORD=//p" /etc/komodo/env/core.env)"
     backups="$(sed -n "s/^BACKUP_ROOT=//p" /etc/komodo/env/core.env)/komodo"
     export KOMODO_CLI_DATABASE_TARGET_PASSWORD
     docker run --rm --network komodo_default \
       -v "$backups:/backups:ro" \
       -e KOMODO_CLI_DATABASE_TARGET_ADDRESS=ferretdb:27017 \
       -e KOMODO_CLI_DATABASE_TARGET_USERNAME=komodo \
       -e KOMODO_CLI_DATABASE_TARGET_PASSWORD \
       -e KOMODO_CLI_DATABASE_TARGET_DB_NAME=komodo \
       ghcr.io/moghtech/komodo-cli:2.4.0@sha256:6e58a262fd94fbf031ede79f8bb94b32eca93ee4802755753609054b6c9e5d9d km database restore -y'
   ```

   To restore an older backup, add `--restore-folder <folder name>` after `-y`. Komodo's restore doesn't clear the database first, so restore only into an empty one.

4. Put the saved keys back into the `keys` volume, before Core and Periphery start for the first time. Paste each key exactly as you saved it, all of its lines, then press Enter and Ctrl-D:

   ```sh
   sudo docker run --rm -i -v komodo_keys:/keys alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e sh -c 'umask 077; cat > /keys/encryption.key'
   sudo docker run --rm -i -v komodo_keys:/keys alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e sh -c 'umask 077; cat > /keys/core.key'
   sudo docker run --rm -i -v komodo_keys:/keys alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e sh -c 'umask 077; cat > /keys/periphery.key'
   ```

   If you don't have `periphery.key`, because it wasn't saved at setup, skip the last command. Periphery then makes a new key when it starts.

5. Start the rest of Komodo with `sudo $compose up -d`, which is the command from step 3 of [setting up Komodo](SETUP.md#setting-up-komodo).
6. Log in to Komodo and open the Servers page. `home` connects within a minute. If Periphery has a new key, Komodo shows `home` as not connected, because the restored database expects the old key. Open `home`, check that the key Komodo offers to accept is the one Periphery printed when it started (`sudo $compose logs periphery`), and accept it. Then save the new `periphery.key` as in step 4 of [setting up Komodo](SETUP.md#setting-up-komodo).

## Testing a restore (A10)

This restores last night's Postgres dump of Komodo's database into a throwaway container, and compares the tables it carries with the live database. It proves that the postgres backup and restore work. It changes nothing in Komodo, and the container has no network.

1. Pick the dump to test, and make a private folder for the lists below:

   ```sh
   dump=$(sudo sh -c 'ls /srv/backups/komodo/*_postgres.sql.gz' | tail -n 1)
   echo "$dump"
   d=$(mktemp -d)
   ```

2. Start a throwaway Postgres from the image Komodo's Postgres runs on, which has the DocumentDB extension the dump needs. On a new data directory, the image's setup scripts would create the extension, and the roles and tables that come with it, before the restore. The dump creates those itself, so the setup scripts are replaced with an empty folder, and the libraries they would load are passed as options. The server then starts as empty as the dump expects, apart from the `komodo` role. Its data is an anonymous volume, removed in step 6.

   The throwaway's own user has to be `komodo`, as in Komodo's Postgres. The dump grants DocumentDB's roles as `komodo`, which only works if `komodo` is the user the server was created with.

   ```sh
   image=$(sudo docker inspect --format '{{.Config.Image}}' komodo-postgres-1)
   sudo docker run -d --name restore-test --network none \
     -e POSTGRES_USER=komodo -e POSTGRES_DB=postgres \
     -e POSTGRES_HOST_AUTH_METHOD=trust \
     --tmpfs /docker-entrypoint-initdb.d \
     "$image" \
     postgres -c shared_preload_libraries=pg_cron,pg_documentdb_core,pg_documentdb -c cron.database_name=postgres
   until sudo docker exec restore-test pg_isready -h 127.0.0.1 -U komodo -q; do sleep 2; done
   ```

3. Restore the dump. `ON_ERROR_STOP` stops at the first error and exits non-zero, so a restore that finishes had no errors.

   The `awk` leaves out the dump's `CREATE ROLE komodo;` line, because that role already exists. It also leaves out the dump's rows for pg_cron's `cron.job` and `cron.job_run_details` tables. When the restore creates the DocumentDB extension, the extension schedules its own pg_cron jobs, so rows with the same IDs already exist, and pg_cron starts running them. The jobs it schedules are the same ones the dump lists.

   ```sh
   sudo gunzip -c "$dump" |
     awk '/^CREATE ROLE komodo;$/{next} /^COPY cron\.(job|job_run_details) /{s=1} s&&/^\\\.$/{s=0;next} !s' |
     sudo docker exec -i restore-test psql -U komodo -d postgres -q -v ON_ERROR_STOP=1 >/dev/null && echo "Restored without errors"
   ```

   If it stops with an error instead, the test has failed. Keep the error message, and clean up as in step 6.

4. Count the rows in every table the dump carries, in the restored copy and in the live database. Tables that belong to an extension are left out, because `pg_dumpall` doesn't copy their rows. These include DocumentDB's `documentdb_api_catalog` tables, so they are empty in the copy by design. FerretDB's collections are the `documentdb_data` tables.

   ```sh
   cat > "$d/count-rows.sql" <<'EOF'
   SELECT format('%I.%I', n.nspname, c.relname),
          (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text
   FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE c.relkind IN ('r', 'p')
     AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\_toast%'
     AND NOT EXISTS (SELECT 1 FROM pg_depend e WHERE e.classid = 'pg_class'::regclass AND e.objid = c.oid AND e.deptype = 'e')
   ORDER BY 1;
   EOF
   sudo docker exec -i restore-test psql -U komodo -d postgres -At -F ' ' < "$d/count-rows.sql" > "$d/restored.txt"
   sudo docker exec -i komodo-postgres-1 sh -c 'psql -U "$POSTGRES_USER" -d postgres -At -F " "' < "$d/count-rows.sql" > "$d/live.txt"
   diff "$d/live.txt" "$d/restored.txt" && echo "Identical"
   cat "$d/restored.txt"
   ```

5. The test passes when step 3 printed `Restored without errors`, both lists name the same tables, and the `documentdb_data` tables have rows. Komodo writes to its database all the time, so a few tables usually have more rows in the live list than in the dump from the night before. That's expected, but a table with rows in the live list and none in the restored one isn't.

6. Remove the throwaway container, its data and the lists:

   ```sh
   sudo docker rm -f -v restore-test
   rm -rf "$d"
   ```

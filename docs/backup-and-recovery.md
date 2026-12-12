# Backup and recovery

The whole installation is one SQLite file. `backup_health_info` writes a consistent copy of it
plus a manifest, checks the copy before it says it succeeded, and prunes the old ones.
`restore_health_info` proves the same backup again and lays it down as a fresh data directory
that you can boot beside the live one.

## Back up while the service runs

```sh
docker compose -f compose.yaml -f compose.backup.yaml run --rm app \
  python manage.py backup_health_info /backups/2026-11-24T0310
```

`compose.backup.yaml` mounts `${APP_BACKUP_PATH}` at `/backups`; `/data` comes from
`compose.yaml`, so the command reads the live database and writes outside it while the app
keeps serving. The copy is a `VACUUM INTO`, which SQLite guarantees is one consistent snapshot
even with writers running.

The destination is a **new** directory name, and that is load-bearing:

- it must not exist — SQLite overwrites an empty file silently, so an existing name is refused
- it must not be inside the data directory
- its parent must already be a directory, because the command does not create a path

Each run writes `db.sqlite3` and `manifest.json` and nothing else, then prunes. On the way out
it prints the row count, the first twelve characters of the digest and how many directories it
removed, which is the line a scheduled job should log.

## The manifest

`manifest.json` is what makes the copy self-describing:

| Field | What it holds |
| --- | --- |
| `app_version` | the version of the code that wrote the backup |
| `image` | the image reference Compose ran, read from `HEALTH_INFO_IMAGE` |
| `image_digest` | that reference's digest, or `HEALTH_INFO_IMAGE_DIGEST` when set |
| `created_at` | UTC, seconds precision |
| `database` | `file`, `sha256` and `size` of the copy |
| `counts` | rows per health model, counted in the copy |

`counts` describes the same snapshot as the digest, so a restore can prove it wrote every row
the backup held. `image` and `image_digest` are why a shell override wins over `.env`: what
runs is what is recorded.

A directory is a backup only if it holds exactly those two files and its manifest still
describes the copy. Anything else in the directory, a symlink, a size that moved and a digest
that does not match are all refusals.

## Retention

After a successful backup the command prunes the directory it wrote into: it keeps the newest
fourteen, plus the newest of each of the last twelve months, and never the newest itself even
when the clock is odd. A directory without a valid manifest is neither counted nor deleted —
it is not this command's to remove. That is enough history for "yesterday" and "last quarter"
without turning `/backups` into an archive you have to groom by hand.

So `/backups` holds at most twenty-six directories: the newest fourteen, plus the newest of each
of the last twelve months. A backup older than both is deleted, so a month you mean to keep for
longer has to be copied out of the directory.

## Why not copy the file alone

`cp data/db.sqlite3` is a torn read. In WAL mode the recent commits live in `db.sqlite3-wal`
until a checkpoint, so a copy of the main file alone can be missing the last day — or worse,
be readable and wrong. A copy taken mid-write can also carry a half-applied transaction. The
only correct ways to copy a live WAL database are `VACUUM INTO`, the backup API, or
`.backup` in the SQLite shell, and all three go through the same locking. `stop the
container and cp` is not one of them either: after a crash the WAL still has to be replayed,
and the restore checks it for a reason.

## Restore

A restore writes a new directory; it never edits a live file.

```sh
docker compose -f compose.yaml -f compose.backup.yaml -f compose.restore.yaml run --rm app \
  python manage.py restore_health_info /backups/2026-11-24T0310 /restores/check-1
```

`/backups` and `/restores` come from the two overlays, so both have to be named when the
backup and the restore are one command. The command refuses a destination that overlaps the
live data directory, that exists as anything but a directory, or that already holds files — a
`.restore-lock` of its own does not count as content, but anything arriving after the check
does, and then nothing is written over it. Either way the destination ends up holding
`db.sqlite3` and nothing else: the manifest is not copied, because the directory is about to
be mounted at `/data`, where nothing reads one.

Before it says yes it checks the manifest, copies the file, re-hashes it against the manifest,
runs `integrity_check` and `foreign_key_check` on the copy, opens it through a temporary
database alias to confirm the schema is current, and compares the row counts with the
manifest. Any failure discards what it wrote, and a backup written by a different
`app_version` only warns — that is what the migration check on the next start is for.

## The drill

A restore is proven by booting it. `compose.restore.yaml` gives the drill its own project
network, a spare loopback port and `HEALTH_INFO_MIGRATE_ON_START=false`, so the copy is
asserted at startup rather than migrated into shape:

```sh
APP_DATA_PATH="/volume1/docker/health-info/restores/check-1" \
  docker compose -p health-info-restore -f compose.yaml -f compose.restore.yaml up -d
curl -sS http://127.0.0.1:8001/api/v1/healthz -H 'Host: 127.0.0.1'
```

`APP_DATA_PATH` is spelled out in full rather than read from `.env`: Compose parses that file
itself, so a value in it cannot be expanded by the shell, and the override is what keeps the
drill off the live data directory.

Two things to get right:

- Only one container may have a directory as `/data`. Stop the drill —
  `docker compose -p health-info-restore down` — before you point the live stack at the
  restored directory.
- The drill runs whatever `HEALTH_INFO_IMAGE` names. To drill an image you built locally, add
  `-f compose.local-build.yaml`, or the drill will run the released image while the backup was
  written by your working copy.

The probe answers on `127.0.0.1:8001` for the two health paths only; `/` is redirected to
HTTPS, because production settings always are. Log in on the same port through the loopback
address only if you have turned the redirect off, which is not something to do on a host with
anyone else on it.

## Scheduling it

The repository ships the command, not a timer: nothing here runs the backup for you. The
command's own module says the nightly caller has to alert on a non-zero exit. One line on the
host is enough:

```sh
30 3 * * * cd /opt/health-info && docker compose -f compose.yaml -f compose.backup.yaml \
  run --rm app python manage.py backup_health_info /backups/$(date +\%Y-\%m-\%dT\%H\%M) \
  >> backup.log 2>&1 || mail -s "health-info backup failed" ops@example.com
```

Watch two things: the exit code, and the newest directory in `/backups` being younger than a
day. A backup that quietly stopped running is the failure mode that hurts, and pruning never
deletes the newest, so "the newest is three weeks old" is the signal.

## Purge and the backup

`/purge` in the UI empties the account and leaves the account, its tokens and the audit trail —
except the copies it kept of the deleted rows, which go with them, so a deleted row cannot be
brought back afterwards. It does not reach into `/backups`: a copy made before the purge still
holds the rows the check commands verified, and deleting a backup is a separate act. If a purge
is meant to remove data from existence, delete the copies too — and remember that the same data
is in whatever `/data` was before the purge, in any snapshot your host keeps, and on any copy
you moved off the host.

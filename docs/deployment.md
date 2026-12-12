# Deployment

A deployment is one container, one private directory holding one SQLite database, and a
reverse proxy in front of it that terminates TLS. The app publishes no ports of its own and
serves HTTP on `0.0.0.0:8000` inside the container, on `HEALTH_INFO_PORT` if you set another.

## Requirements

- Docker Engine 24 or newer with a current Compose release, on `amd64` or `arm64`
- A reverse proxy that terminates TLS for one hostname
- A private, host-local filesystem for the database: `ext4`, `xfs`, `btrfs` or the host's own
  SSD. Not NFS, not SMB, not a fuse mount — the backend uses WAL and checks it at startup.
- No other account, service or cloud storage is involved. The one request the image makes at
  runtime is the release check described under [Update check](#update-check); turn it off with
  `HEALTH_INFO_UPDATE_CHECK=false` and the container touches nothing outside `/data`.

## Images

The release workflow publishes `ghcr.io/martinwa/health-info` for `linux/amd64` and
`linux/arm64`, with provenance attestations and one SBOM per platform.

```sh
HEALTH_INFO_IMAGE=ghcr.io/martinwa/health-info:0.3.3
HEALTH_INFO_IMAGE=ghcr.io/martinwa/health-info:latest      # the newest stable release
HEALTH_INFO_IMAGE=ghcr.io/martinwa/health-info@sha256:…    # the exact bytes
```

A digest needs no second variable: the manifest of every backup records the reference and, when
that reference is pinned by one, its digest. `HEALTH_INFO_IMAGE_DIGEST` exists for the case
where you run a tag and still want the digest spelled out — a tag carries no digest, so the
manifest's `image_digest` is empty without it.

To run the image you built from a working copy, add `-f compose.local-build.yaml`, which
builds the `production` target and tags it `health-info:local`.

Nothing is built in the container at runtime: the static files and the compiled Swedish
catalogue are baked into the image, `pip` and the test dependencies are removed, and it runs
as uid `10001` under `python -m health_info.server` — one Waitress process with two threads.

## Configuration

Values come from a private `.env` read by Compose. Every variable below is read by the app or
by Compose; the table says which.

| Variable | Default | Effect |
| --- | --- | --- |
| `HEALTH_INFO_IMAGE` | none — Compose refuses to start | the image tag or digest to run |
| `HEALTH_INFO_ENV_FILE` | `.env` | the file Compose reads these values from |
| `HEALTH_INFO_IMAGE_DIGEST` | empty | overrides the digest recorded in a backup manifest |
| `HEALTH_INFO_SECRET_KEY` | empty — startup fails | key material; at least 50 characters, no placeholder word |
| `HEALTH_INFO_SECRET_KEY_FILE` | empty | a file to read the key from instead, e.g. a Docker secret |
| `HEALTH_INFO_ALLOWED_HOSTS` | empty — startup fails | comma-separated hostnames; no `*`, no scheme |
| `HEALTH_INFO_CSRF_TRUSTED_ORIGINS` | empty | exact `https://` origins for cross-origin POSTs |
| `HEALTH_INFO_TIME_ZONE` | `Europe/Stockholm` | the server's zone; each account carries its own |
| `HEALTH_INFO_DATA_DIR` | `.data/` — `/data` in the image | where `db.sqlite3` lives; absolute in production |
| `HEALTH_INFO_MIGRATE_ON_START` | `true` | migrate under a lock at startup, or assert the schema and refuse |
| `HEALTH_INFO_PORT` | `8000` | the port the server binds and the healthcheck probes |
| `HEALTH_INFO_TRUST_PROXY` | `false` | believe `X-Forwarded-Proto` and `X-Forwarded-For` |
| `HEALTH_INFO_TRUSTED_PROXY` | empty — startup fails when the flag is on | the one peer those headers are believed from |
| `HEALTH_INFO_VERSION` | `development` — the release workflow passes the tag | the version the footer, `/healthz` and the API report; a working copy derives it from `git describe` instead |
| `HEALTH_INFO_UPDATE_CHECK` | `true` | ask GitHub for the newest stable release and mark the footer version when this build is behind it. Only a build that reports a stable `X.Y.Z` asks, so a `development` or working-copy build never does |
| `APP_UID` / `APP_GID` | none — Compose refuses to start | the non-root user the container runs as |
| `APP_DATA_PATH` | none — Compose refuses to start | host directory mounted at `/data` |
| `APP_BACKUP_PATH` | none — `compose.backup.yaml` refuses to start | host directory mounted at `/backups` |
| `APP_RESTORE_PATH` | none — `compose.restore.yaml` refuses to start | host directory mounted at `/restores` |
| `HEALTH_INFO_NETWORK` | `health-info` | the Compose network name the container joins |
| `PROXY_NETWORK` | none — `compose.proxy-network.yaml` refuses to start | the existing proxy network to attach to |
| `HEALTH_INFO_RESTORE_NETWORK` | `health-info-restore` | the network a restore drill gets instead of the live one |

Startup is deliberately loud about a half-filled file. It refuses to run when the key is
shorter than 50 characters or carries one of the placeholder words the repository's own tests
use, when `HEALTH_INFO_ALLOWED_HOSTS` is empty or holds a wildcard or a scheme, when
`HEALTH_INFO_DATA_DIR` is relative, when a CSRF origin is not `https://`, when
`HEALTH_INFO_TRUST_PROXY` is on and the named peer is missing or is not exactly one IP
address, when the port is not a number, when the data directory does not exist, or when the
process is root. The message names the variable — apart from the missing data directory and the
non-root check, which say only what to fix. The port and the trusted-proxy address are quoted
back, because they are not secrets; the secret key and the allowed hosts never are.

Copy `.env.example` to `.env`, fill it in, and `chmod 600 .env`. The example's
`HEALTH_INFO_TRUSTED_PROXY=172.18.0.2` is a stand-in: an unedited copy trusts the wrong peer.

## First start

```sh
mkdir -p data && sudo chown -R 10001:10001 data
cp .env.example .env       # HEALTH_INFO_IMAGE, HEALTH_INFO_SECRET_KEY,
                           # HEALTH_INFO_ALLOWED_HOSTS, HEALTH_INFO_TRUSTED_PROXY, APP_DATA_PATH
chmod 600 .env
docker compose up -d
```

`/data` must be writable by `APP_UID`: the image creates `/data` as `10001:10001`, and a host
directory keeps whatever ownership it already had. With `HEALTH_INFO_MIGRATE_ON_START=true` the
container migrates under a file lock before it serves, so the first start creates the schema
and writes `db.sqlite3` beside `db.sqlite3-wal` and `db.sqlite3-shm`. The lock times out after
300 seconds, which is long enough for one migration on a slow disk and short enough to fail
rather than hang.

Create the first account, which is also the operator:

```sh
docker compose exec app python manage.py createsuperuser
```

## Accounts

Accounts are created by the operator: there is no sign-up page and no password reset by
e-mail. `python manage.py createsuperuser` adds one, `changepassword` resets it, and the
account menu does the rest for the account itself.

There is no self-service route to the Django admin beyond a session; the admin holds accounts
and API-token metadata, never a health row. A superuser can read the database file and its
backups, so the operator is trusted; see [SECURITY.md](../SECURITY.md#data-isolation).

### Routes that need no session

Every page needs a session, apart from these:

- `/login/` — the form itself, and `/logout/`, which takes a `POST` and nothing else
- `/admin/login/` — the Django admin's own sign-in form; the rest of `/admin/` needs a session
- `/healthz` — `status: "ok"` and the app version, no data and no database read
- `/favicon.ico` — a permanent redirect to the icon in `/static/`
- `/i18n/setlang/` — the language switch, and `/static/`, which holds the stylesheet and icons

`/api/v1/` is the other anonymous prefix, under its own rules: see [API](api.md). `/password/`
and every page under `/` need a session, and a token is not one.

## Connecting a reverse proxy

Two patterns, one overlay each.

**A proxy container on a shared Docker network** — the default. Attach the app to the network
your proxy already uses, under a stable alias:

```sh
PROXY_NETWORK=proxy docker compose -f compose.yaml -f compose.proxy-network.yaml up -d
```

The proxy forwards to `http://health-info:8000`. The app's own network stays separate, so
nothing else reaches the container.

**A proxy on the host** — publish loopback only:

```sh
docker compose -f compose.yaml -f compose.host-port.yaml up -d
```

That overlay publishes `127.0.0.1:8000:8000`. Loopback is an address any local process can
use, so with `HEALTH_INFO_TRUST_PROXY=true` and this pattern, `HEALTH_INFO_TRUSTED_PROXY` has
to be `127.0.0.1` — or the flag has to be off. If you change `HEALTH_INFO_PORT`, change the
published port in the overlay to match; it names `8000` literally.

### Proxy headers

The app believes `X-Forwarded-Proto` and `X-Forwarded-For` from exactly one peer: the address
in `HEALTH_INFO_TRUSTED_PROXY`. Waitress compares the peer with that value literally and
deletes both headers from every other client, so a caller that reaches the port directly
cannot choose the address it is counted against. Hence:

- `HEALTH_INFO_TRUST_PROXY=true` without an address refuses to start: the flag alone would let
  any client that reaches the port pick its own address.
- The value is one IP address. A range, a CIDR, a hostname or `*` is refused, because a
  literal comparison against any of those matches nobody and every header would be dropped.
- The proxy has to append or replace `X-Forwarded-For`. A proxy that passes the client's own
  value through hands the client the choice of address, and nothing in the app can tell.
- Behind `compose.proxy-network.yaml`, `REMOTE_ADDR` is the proxy for every visitor, so the
  proxy's address is also what a CSRF check and a sign-in pause are keyed on. See
  [SECURITY.md](../SECURITY.md#data-isolation) for why the address has to be the proxy's own.

`HEALTH_INFO_CSRF_TRUSTED_ORIGINS` is a separate list and is not derived from the host: a
reverse proxy that rewrites the `Host` header still needs the origin a browser sends. Set it
to the one origin the app is served from, for example `https://health.example.com`.

### TLS, HSTS and cookies

TLS terminates in the proxy; the container speaks plain HTTP on a private network. The
production settings then do the rest and do not take orders from the environment: `DEBUG` is
off, `SECURE_SSL_REDIRECT` is on, HSTS is one year, and the session, CSRF and language cookies
are all `Secure`, with the session cookie named `__Host-health_info_session` (the dev settings
use the plain name, because a browser rejects a `__Host-` cookie without `Secure`).

Two paths are exempt from the HTTPS redirect: `^healthz$` and `^api/v1/healthz$`. The container
probe calls them over loopback, where there is no TLS. They are not a way in: one answers a
version, the other reads a table.

## Static files and the read-only root

Static files are collected and the catalogue is compiled at image build, both into the image.
At runtime only two paths are writable: `/data`, the volume, and `/tmp`, a 512 MiB tmpfs.
`compose.yaml` sets `read_only: true`, drops every capability, sets `no-new-privileges`, and
uses `init: true` — an unpacked root filesystem is what a compromised process would want, and
none of it is needed to serve a page.

If you add a package that writes anywhere else at request time, give it a tmpfs path rather
than turning `read_only` off.

## Health checks

Two probes, and they answer different questions.

- `GET /api/v1/healthz` is anonymous, reads one table and answers `status: "ok"` in the API
  envelope; a database it cannot read is a `503`. This is the container's healthcheck, run by
  `tools/healthcheck.py` every 30 seconds on `HEALTH_INFO_PORT` with the first allowed host as
  `Host`, so a probe distinguishes a running process from one that cannot read its own data.
- `GET /healthz` outside the API prefix answers `status: "ok"` and the app version, and touches
  no data. It is up whenever the process is.

`restart: unless-stopped` brings the container back when the process exits. An unhealthy
healthcheck marks it on `docker compose ps` and leaves it running, because restarting does not
fix a database the process cannot read. The log line that says why is in
`docker compose logs app`.

## Update check

The footer of every page links its version to `https://github.com/MartinWa/health-info/releases`.
When the build reports a stable `X.Y.Z` tag, the page also asks `/release-status/` — a route that
needs a session and answers `GET` only — whether a newer stable release exists, and marks the
version with a dot when it does. A build that reports anything else, such as `development` or
`0.4.4-1-geae1bac-dirty`, is not a release and never asks.

The answer comes from the GitHub API's latest release: drafts and prereleases are ignored, the
request times out after three seconds and reads at most 64 KiB, and the answer is cached for six
hours, or one after a failure so a bad network is retried sooner. The request carries a user
agent and nothing about the installation, and the answer is not logged. Set
`HEALTH_INFO_UPDATE_CHECK=false` to stop it; the version link stays.

## Upgrading

1. Take a [backup](backup-and-recovery.md). There are no down-migrations, so an upgrade is a
   one-way door and the backup is the way back.
2. Change `HEALTH_INFO_IMAGE` to the new tag or digest.
3. `docker compose pull` and `docker compose up -d`.

The new container migrates on start. If `HEALTH_INFO_MIGRATE_ON_START=false`, it asserts the
schema instead and refuses to serve while migrations are pending, which is the right setting
when something else runs `migrate` for you and you would rather fail loudly than migrate twice.

An upgrade from 0.2.0 with `HEALTH_INFO_TRUST_PROXY=true` needs `HEALTH_INFO_TRUSTED_PROXY` set
before the replacement container starts: that release read `X-Forwarded-For` from any peer, so
the address was not a variable yet, and the new one refuses to start without it. With the flag
off, nothing changes.

Nothing in the image is stateful except `/data`, so a rollback is: stop the container, restore
the backup into a fresh directory, point `APP_DATA_PATH` at it, start the old image. The
restore drill in [backup and recovery](backup-and-recovery.md#the-drill) is the rehearsal.

## Ownership

The database, its WAL files and the backups are the whole asset. Keep them:

- owned by `APP_UID`, mode `0700` for the data directory and 0600 for the files
- off any shared volume, network share or cloud sync
- out of this repository, out of a `.env` file that is world-readable, and out of any path a
  second container mounts

Backups are written 0700 by the command itself. Copy them somewhere else only if that copy is
encrypted and access-controlled; a backup is the same health data as the database.

## Verifying an installation

```sh
curl -sS http://127.0.0.1:8000/api/v1/healthz -H 'Host: health.example.com'
curl -sS -H "authorization: Bearer $TOKEN" https://health.example.com/api/v1/health
```

The first answers `{"contract_version":"1.0",…,"status":"ok"}` through the proxy or from
inside the host; the second needs a token and answers the app version, the account's local
`today` and the row count of every domain, which is the quickest way to see that a restored
copy holds what you expect. `docker compose ps` shows the healthcheck state, and the footer of
every page shows the version the image was built with.

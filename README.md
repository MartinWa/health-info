# healthinfo

One self-hosted service for one household's authored health records: a server-rendered UI,
one SQLite file, one container, no build step. Device/series aggregation belongs to Open
Wearables; this service joins by date.

## What exists in this build

- Accounts and context: person, environment, goals, programme, dashboard, domain state,
  audit events, per-account timezone.
- Medical context: conditions, injuries, allergies, medication courses with a schedule
  builder, practitioners, vaccinations, appointments.
- Logs: measurements (blood pressure as a panel plus components), symptoms, check-ins,
  doses, events, notes, timeline, derived expected doses and adherence.
- Memory: entries, corrections with the supersede chain, pin/lock, close follow-up,
  `/memory/review` for client-written rows, promoting a symptom into an injury or condition,
  API tokens, settings and audit.
- JSON API at `/api/v1`: bearer tokens from `/tokens`, one success envelope, page blocks,
  owner-scoped ids (`404`, never `403`), the write rules, `/summary`,
  `/expected-doses`, `/adherence`, `/health`, `/metrics` and the metric vocabulary a client
  writes against, plus public `/docs` (Swagger) and `/openapi.json`. The schema is generated
  from the routes and served at `/api/v1/openapi.json` and `/api/v1/docs`, and documents
  every error response. The contract in prose — codes, paging, parameters and sort keys — is
  [docs/api.md](docs/api.md).
- Labs: `/labs` lists panels, `/labs/new` adds one panel's analytes in a single form and
  pre-fills analytes, units and reference bounds from the last panel with the same name.
- Polish: `/export` (zip of the account's JSON), `/purge`, `/search` and `/llms.txt`.
- Chrome: every page ends in the footer band with the app version and the repository link,
  the account menu reaches the API reference, and `404`/`500` are the app's own pages. The
  sun/moon button pins light or dark for this browser (the system theme is the default, and
  the pin is applied before the first paint so no page flashes the wrong one). Printing drops
  the chrome, forces the light palette and expands folded sections. List pages carry the same
  filters, elided pager and empty state as the sibling apps: a filter form that submits itself,
  "nothing yet" told apart from "no match", and dates and counts formatted by
  `records/templatetags/formatting.py` rather than three different `|date` formats.
- Languages: English and Swedish. The account menu's selector swaps the UI, and the choice is
  a cookie — the browser's `Accept-Language` is ignored, so a first visit is English, and the
  admin and the JSON API stay English either way. The Swedish catalogue is maintained by hand
  in `locale/sv/LC_MESSAGES/django.po` and compiled by `tools/compile_translations.py`, because
  GNU gettext is not installed here; the `.mo` is gitignored, compiled into the production image
  and on the way into the development container.

### Backup and restore

`compose.backup.yaml` mounts `${APP_BACKUP_PATH}` at `/backups`; each run is one
verified copy, and older ones are pruned:

```sh
docker compose -f compose.yaml -f compose.backup.yaml run --rm app \
  python manage.py backup_health_info /backups/2026-11-24T0310
```

The manifest beside the copy records the app version and the image reference Compose ran
(`compose.yaml` passes `HEALTH_INFO_IMAGE` into the container, so a shell override wins over
`.env`), plus its digest: `HEALTH_INFO_IMAGE=…@sha256:…` is enough, `HEALTH_INFO_IMAGE_DIGEST`
only overrides it.

`restore_health_info <backup> <destination>` re-checks a backup and writes
`<destination>/db.sqlite3`; it never edits a live file. `<destination>` is a host path under
`${APP_RESTORE_PATH}`, which `compose.restore.yaml` mounts at `/restores`. First write the
copy with a one-shot container — `/backups` comes from `compose.backup.yaml`, not from the
restore one:

```sh
docker compose -f compose.yaml -f compose.backup.yaml -f compose.restore.yaml run --rm app \
  python manage.py restore_health_info /backups/2026-11-24T0310 /restores/check-1
```

Then boot that copy on the spare port under its own project, so the drill gets its own
container and can neither recreate nor detach the live app. `APP_DATA_PATH` is spelled out in
full rather than read from `.env`: Compose parses that file itself, so the shell cannot expand
a value from it, and the override keeps this run off the live data directory:

```sh
APP_DATA_PATH="/volume1/docker/health-info/restores/check-1" \
  docker compose -p health-info-restore -f compose.yaml -f compose.restore.yaml up -d
```

Stop the drill first — `docker compose -p health-info-restore down` — so that only one
container ever has `/data`. Point `APP_DATA_PATH` at that directory only once it has answered
on `127.0.0.1:8001`.

## Run it locally

```sh
uv sync
uv run python manage.py migrate
uv run python manage.py createsuperuser
uv run python manage.py runserver
```

Development data lives in `.data/` and is not tracked.

## Check it

```sh
uv run ruff check . && uv run ruff format --check .
uv run python manage.py makemigrations --check --dry-run
uv run pytest -q
```

## Run it as a container

```sh
cp .env.example .env      # fill in, chmod 600
docker compose -f compose.yaml -f compose.proxy-network.yaml up -d
```

The app listens on `0.0.0.0:8000` inside the container and never publicly; TLS terminates
in the proxy. With `HEALTH_INFO_TRUST_PROXY=true` the container refuses to start until
`HEALTH_INFO_TRUSTED_PROXY` names the proxy's own address — one literal IP, never a range
or a hostname — and it must be set in `.env` before pulling or replacing the container.
`/healthz`, `/login`, `/logout`, `/password`, `/favicon.ico` and the API's own
`/api/v1/healthz`, `/api/v1/docs` and `/api/v1/openapi.json` are anonymous; every other route
needs a session or a token. `/api/v1/healthz` probes the database, so a probe distinguishes a
running process from one that cannot read its own data. `/data` holds `db.sqlite3` and must be a private, host-local filesystem.
`compose.host-port.yaml` publishes `127.0.0.1:8000` for a host proxy;
`compose.local-build.yaml` builds the image from this working copy instead of pulling a
published one.

## Development container

`compose.development.yaml` is a standalone development stack: it builds the `development`
image target, needs no `.env`, serves on `127.0.0.1:8000` only, and keeps all state —
database, virtualenv, caches — on named volumes while the working copy is bound into the
container. Rebuild after a dependency change so the seeded virtualenv is refreshed.
`HEALTH_INFO_DEV_PORT` moves the published host port, for a host that already uses 8000:

```sh
HEALTH_INFO_DEV_PORT=8020 docker compose -f compose.development.yaml up --build
```

The first account is `docker compose -f compose.development.yaml exec web python manage.py
createsuperuser`.

```sh
docker compose -f compose.development.yaml up --build
docker compose -f compose.development.yaml run --rm web ruff check .
docker compose -f compose.development.yaml run --rm web pytest -q
docker compose -f compose.development.yaml down
```

CI runs every check in this container, plus the lockfile check, the dependency and image
audits and the production-image check.

## Releases

Only `main` is protected; changes land through a pull request whose CI is green. A release
is a stable `X.Y.Z` tag on a tested `main` commit:

```sh
pwsh -File tools/tag_release.ps1 -Push
```

The tag triggers the release workflow, which builds `linux/amd64` and `linux/arm64`, runs
`tools/check_production.py` against each image, audits them, publishes the multi-platform
image to `ghcr.io/martinwa/health-info`, and creates the GitHub Release. A re-run that finds
the version already published finishes only what a run that did not build the image can
truthfully do — it re-checks each published platform image against the release commit via
the revision label stamped at build time, keeps the original build's provenance instead of
minting new provenance, and stops with instructions to delete the package version and
re-run when the published image lacks its build's provenance. There are no down-migrations;
the "Backup and restore" section above says how to back up and restore. An upgrade from
0.2.0 needs `HEALTH_INFO_TRUSTED_PROXY` set before the replacement container starts.

Before it builds anything the workflow refuses a tag whose commit has no successful CI push
run on `main`. A merge made with `GITHUB_TOKEN` starts no push run, so
`dependabot-auto-merge.yml` merges with the `AUTOMERGE_TOKEN` Dependabot secret: a fine-grained
token limited to this repository with `contents: write` and `pull requests: write`, stored
under Dependabot secrets because Actions secrets are not visible to workflows that Dependabot
triggers. Without it that job fails in seconds, before waiting on CI, instead of leaving a
commit no release can be tagged on.

## License

PolyForm Noncommercial License 1.0.0 (see [LICENSE](LICENSE) and [NOTICE](NOTICE));
commercial use needs a separate license. [CONTRIBUTING.md](CONTRIBUTING.md) covers the
rules and the contributor agreement.

## Layout

```
health_info/   settings (base/development/production/test), server, urls, wsgi
records/       models, forms, views, api, registries, schedule (derived), summary
records/db/    the WAL-enforcing SQLite backend
tests/         schedule, isolation (UI and API), registry, memory, UI, auth
tools/         healthcheck, production check, image audit, release scripts
```

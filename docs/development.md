# Development

Nothing is built to run this: the templates are rendered on the server, the stylesheet is
one file, and the only compile step is the Swedish catalogue. `uv sync` is the whole setup.

## Setup

Python is pinned by `.python-version` (3.14) and the dependencies by `uv.lock`.

```sh
uv sync
uv run python manage.py migrate
uv run python manage.py createsuperuser
uv run python manage.py runserver
```

`manage.py` selects `health_info.settings.development`, which turns `DEBUG` on and keeps the
database in `.data/` — `db.sqlite3` beside its `-wal` and `-shm` files. The directory is
created for you and is gitignored.

With `HEALTH_INFO_VERSION` unset, the development settings ask git what this checkout is: the
tag itself (`0.4.4`), the tag and how far past it (`0.4.4-1-geae1bac`), `dev-` and the short
commit on an untagged commit, and `development` where git is missing or fails. Only the exact
tag counts as a release, so the footer's update check runs on a tag and nowhere else. A
container is told its version instead, by `HEALTH_INFO_VERSION` at build.

One platform note: the SQLite backend refuses to run on a library without the reference's
WAL-reset fix (it accepts 3.44.6 up to 3.45, 3.50.7 up to 3.51, or 3.51.3 and newer) and
refuses a database that cannot be switched to WAL. On a system whose SQLite is older or
patched differently, the message is `use the Linux container`, and the development container
below is the answer. It also refuses a network filesystem, WAL being what it is.

## Language and the Swedish catalogue

The interface is English and Swedish, and the choice is a cookie set from the account menu.
The catalogue is maintained by hand in `locale/sv/LC_MESSAGES/django.po`, because GNU gettext
is not installed here or in the image.

`.mo` files are gitignored, so a plain `uv run` serves English only until you compile them:

```sh
uv run python tools/compile_translations.py           # writes django.mo beside django.po
uv run python tools/compile_translations.py --check   # reports only, writes nothing
```

The tool is also the validator: it parses both files, checks that every placeholder survives
translation, that plural forms have the count they declare, and that no entry is left fuzzy.
CI runs it with `--check`, and the production image compiles it at build time. The development
container compiles into its writable state volume, because the working copy belongs to the
host user.

## Container development

`compose.development.yaml` is a standalone stack: it builds the `development` target, needs no
`.env`, serves on `127.0.0.1` only, and keeps every piece of state on named volumes while the
working copy is bound into the container at `/app`.

```sh
docker compose -f compose.development.yaml up --build
docker compose -f compose.development.yaml exec web python manage.py createsuperuser
HEALTH_INFO_DEV_PORT=8020 docker compose -f compose.development.yaml up   # when 8000 is taken
```

State lives on `development-state`: the seeded virtualenv, the database, the compiled
catalogue, the test databases and the caches. `editor-home` holds the editor's home
directory. The entrypoint refreshes the virtualenv from the image's seed when the fingerprint
changed, which is why a dependency change needs a rebuild and nothing else does. The
container's command migrates and then runs `runserver`, so the first start is ready to log in
to.

Tests inside the container write to `/state/test-state`, not into the bind mount, so a test
run never leaves root-owned files in your working copy. `HEALTH_INFO_DEV_PORT` moves only the
published host port; inside the container it is always 8000.

## Commands

Run these from the repository root. The first four are the fast loop; the rest are what a
merge is gated on.

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run python manage.py check --database default
```

```sh
uv lock --check
uv run python manage.py makemigrations --check --dry-run
uv run python tools/check_no_private_data.py
uv run python tools/check_no_private_data.py --untracked
uv run python tools/compile_translations.py --check
uv run pytest -q tests/test_restore.py
```

Everything but `--untracked` runs in CI: `uv lock --check` on the runner, the rest inside the
development container built from this working copy — the same image you get from
`docker compose -f compose.development.yaml run --rm web <command>`. CI adds three things a
working copy cannot: a clean startup that polls `tools/healthcheck.py` and then asserts no
migration is pending, a validation of every Compose overlay combination against
`.env.example`, and the production image checks below.

`uv sync` is not part of the gate because the container seeds its own environment; the local
commands above are for the loop, not for the merge.

## Documentation screenshots

`docs/images/` holds the pictures `README.md` shows. Every one comes from a synthetic history,
never from a record: `seed_demo` writes a hundred and twenty days of it from a fixed seed and
dated relative to today, so the dashboard, the adherence heatmap and the trends are populated
whenever it runs.

```sh
export HEALTH_INFO_DATA_DIR="$PWD/.data/demo"
uv run python manage.py migrate
uv run python manage.py seed_demo
uv run python manage.py runserver 127.0.0.1:8011
```

It seeds the account `demo` / `demo` and refuses any database that already holds an account:
delete the data directory and start again. Sign in as that account, stay in English and in the
light theme, and capture at 1280 CSS pixels wide:

| File | Page |
| --- | --- |
| `dashboard.png` | `/`, the whole page |
| `regimen.png` | `/regimen`, the whole page |
| `labs.png` | `/labs`, the whole page, the clinical blocks opened (they load shut) |
| `memory.png` | `/memory`, the whole page |
| `tokens.png` | `/tokens`, the whole page |
| `api-docs.png` | `/api/v1/docs`, the first screen only — the expanded schema is fifteen thousand pixels tall |

The seed dates everything from the day it runs, so a regeneration months later still shows a
full heatmap; only the dates move, and the greeting's time of day. The pixels are the part the
private-data scan cannot check, so the page itself has to be synthetic: seed it, never point
a capture at a real installation.

The two wordmarks are not pages and are the only pictures here that are rendered rather than
photographed: the name `healthinfo`, with no icon and no hyphen, as the header brand draws it —
`health` in the ink colour, `info` in the accent colour, both pairs taken from
`records/static/records/app.css` — in a bold face at `-0.02em` tracking, on a transparent
background, cropped to the glyphs, with 96 pixels of type in a file the README shows at 256
pixels wide, one file per theme so its `<picture>` element can swap them with
`prefers-color-scheme`. The face is Segoe UI Bold where it exists and the bold DejaVu face
otherwise, which moves the metrics by a hair.

## The test suite

`pytest` reads `DJANGO_SETTINGS_MODULE=health_info.settings.test` from `pyproject.toml` — not
from the environment, because an exported settings module would point the tests at the WAL
database. Test databases live under `HEALTH_INFO_TEST_DATA_DIR`, `.data/test-state` by
default, with a second alias for the migration tests. `--strict-markers` is on, and only the
built-in markers are used.

```sh
uv run pytest -q tests/test_api.py::test_every_success_carries_the_envelope   # one test
uv run pytest -q tests/test_api.py                                           # one module
docker compose -f compose.development.yaml run --rm web pytest -q tests/test_ui.py
```

`tests/conftest.py` holds the fixtures everything shares: `user` and `stranger` (two accounts),
`logged_in` and `other_client` (sessions for each), `api` and `other_api` (bearer clients),
`make_row` (any resource row for one account), `course` (a medication course), `api_token`
(a token and its secret), and `patch_render` (asserts a test really patched the renderer it
meant to).

| Area | Modules |
| --- | --- |
| API contract | `test_api` (envelope, auth, paging, write rules), `test_api_contract` (the published schema), `test_api_isolation` (every route, driven from the schema) |
| Isolation and leaks | `test_isolation` (another account's id is 404), `test_sentinels` (no field is echoed back), `test_regressions` |
| Auth and sessions | `test_auth`, `test_tokens`, `test_csrf`, `test_headers`, `test_request_log` |
| Data rules | `test_schedule` (expected doses and adherence, hand-counted cases first), `test_registry`, `test_memory`, `test_labs_and_polish`, `test_analyte_identity`, `test_lab_import` (a pasted table written once, refused whole), `test_summary_surface`, `test_doses_ui`, `test_proposals` (a client asks, the owner answers) |
| Storage and images | `test_backup`, `test_restore`, `test_server`, `test_settings`, `test_secrets` |
| Chrome | `test_ui`, `test_navigation`, `test_domain_settings` (a domain off leaves the app, keeps its rows), `test_i18n`, `test_targets` (44×44 px, read from the stylesheet), `test_admin`, `test_hygiene`, `test_migrations` |

`tests/test_restore.py` is also run on its own, deliberately. Its `live` fixture builds the
session database itself when a run collected no database test, and a whole-suite run never
reaches that branch — so the file is proven twice, once in the suite and once alone.

## The private-data scan

`tools/check_no_private_data.py` is the guard on the one thing this repository cannot get
wrong. It reads the tracked tree by object id, so it checks what a commit actually contains:

```sh
uv run python tools/check_no_private_data.py              # the index
uv run python tools/check_no_private_data.py --untracked   # what git would add
```

Both modes apply the same rules: file names and suffixes that carry records, images whose
metadata carries a location or a device, private-key blocks, cloud and chat tokens, an
assigned `HEALTH_INFO_*` secret, absolute host paths and real e-mail addresses. `.env.example`
is the one allowed name. A line that has to carry an example can be marked `hygiene: allow`.
Exit code 0 is clean, 1 is a finding, 2 means it could not run (no git). Ignored paths stay
outside both modes, which is why a private file is never force-added.

## The production image check

The image proves itself before it is published, and you can ask it to prove itself locally.
On disposable storage, with no network:

```sh
docker build --target production -t health-info:prod .
docker run --rm --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges:true --tmpfs /tmp \
  --env HEALTH_INFO_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(64))')" \
  --env HEALTH_INFO_ALLOWED_HOSTS=127.0.0.1 \
  health-info:prod python -m tools.check_production
```

It asserts that the process is not root, that `pip` and the test dependencies are gone, that
the settings refuse to import without a key, that `APP_VERSION` matches `EXPECTED_VERSION` when
that is set, then boots the server on a temporary data directory and checks that `/healthz`
answers, that the migrations table is non-empty and that the journal mode is WAL.

That proves the image, not the startup path: CI separately runs the shipped command on an
empty `/data` and waits for the container to report healthy, then asserts no migration is
pending inside it. Both are worth reproducing when you touch `Dockerfile`.

## Layout

```
health_info/   settings (base/development/production/test), server, urls, wsgi, runtime
records/       models, forms, views, api, registries, schedule (derived), summary, backup
records/db/    the WAL-enforcing SQLite backend
tests/         the suite described above
tools/         healthcheck, production check, private-data scan, translations, release
docs/          this documentation
```

## Releasing

Only `main` is protected, and changes land through a pull request with green CI. A release is
a stable `X.Y.Z` tag on a tested `main` commit:

```sh
pwsh -File tools/tag_release.ps1 -Push          # bumps the patch version
pwsh -File tools/tag_release.ps1 -Version 0.4.0 -Push
```

The script refuses anything but `main` or a dirty tree, rejects a `v` prefix and a prerelease,
and pushes the one tag without following others.

The tag starts `release.yml`, which first refuses a commit that has no successful CI push run
on `main` — it waits up to fifteen minutes for that run, since a tag pushed the second after a
merge would otherwise fail. Then it builds `linux/amd64` and `linux/arm64`, runs
`tools/check_production.py` and an image audit against each, publishes the multi-platform image
to `ghcr.io/martinwa/health-info`, attests provenance on the index and one SBOM per platform,
moves `:latest` only when the tag is the newest release, and creates the GitHub Release. A
re-run that finds the version already published finishes only what a run that did not build
the image can truthfully do: it re-checks each published platform image against the release
commit through the revision label stamped at build time, keeps the original provenance, and
stops with instructions when the published image lacks it.

Dependabot pulls are merged by `dependabot-auto-merge.yml`, patch updates only. It merges with
the `AUTOMERGE_TOKEN` Dependabot secret rather than `GITHUB_TOKEN`: a merge made with the
workflow token starts no push run, and a commit with no push run can never be tagged. The
token is a fine-grained token limited to this repository with `contents: write` and
`pull requests: write`, stored under Dependabot secrets because Actions secrets are not
visible to workflows Dependabot triggers. Without it the job fails in seconds, before waiting
on CI, instead of leaving an untaggable commit on `main`.

## Definition of done

The commands above pass, the production image passes `tools/check_production.py`, and no
private data is in the tree. A behaviour change also updates this documentation and
[README](../README.md): they are the description of record, and a rule that lives only in code
is a rule nobody can follow.

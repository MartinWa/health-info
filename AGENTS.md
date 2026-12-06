# AGENTS.md

Instructions for automated agents working in this repository.

## Ground rules

- `README.md` and `docs/` are the source of truth for behavior. Keep them in sync with any
  change: usage, deployment, backup, development and the API contract each have a page there.
- `planning/` is private and gitignored: never commit or copy its contents out.
- Never commit health records, CSV, database, backup, `.env` or token files. Every
  fixture, screenshot and example is wholly synthetic; redacting real data is not enough.
  `python tools/check_no_private_data.py` enforces the file-name and content rules on the
  tracked tree, and `--untracked` runs it over the files git would add. It reads image
  metadata, not pixels, so a screenshot of real data is yours to catch. Ignored paths stay
  outside that scan, so never force-add one with `git add -f`.
- Use Django migrations, checked in, never hand-edited; there are no down-migrations.
- The app believes `X-Forwarded-For` only from the peer named in
  `HEALTH_INFO_TRUSTED_PROXY`, and refuses to start with `HEALTH_INFO_TRUST_PROXY` on and no
  address. Never widen it to a wildcard or a range; the proxy must append or replace it.
- No comments in code unless explicitly requested.

## Commands

Run from the repository root; `uv sync` creates the environment the rest use. Python is
pinned by `.python-version` (3.14).

```sh
uv sync
uv run python manage.py migrate
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run python manage.py check --database default
uv run python manage.py makemigrations --check --dry-run
uv run python tools/compile_translations.py --check
uv run python tools/check_no_private_data.py
uv run python tools/check_no_private_data.py --untracked
```

## Container checks

The development stack builds the `development` target and needs no `.env`:

```sh
docker compose -f compose.development.yaml run --rm web ruff check .
docker compose -f compose.development.yaml run --rm web ruff format --check .
docker compose -f compose.development.yaml run --rm web python manage.py check --database default
docker compose -f compose.development.yaml run --rm web python tools/compile_translations.py --check
docker compose -f compose.development.yaml run --rm web pytest -q
docker compose -f compose.development.yaml run --rm web pytest -q tests/test_restore.py
docker compose -f compose.development.yaml run --rm web python tools/check_no_private_data.py
```

The production image, on disposable storage:

```sh
docker build --target production -t health-info:prod .
docker run --rm --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges:true --tmpfs /tmp \
  --env HEALTH_INFO_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(64))')" \
  --env HEALTH_INFO_ALLOWED_HOSTS=127.0.0.1 \
  health-info:prod python -m tools.check_production
```

## Layout

- `health_info/` — settings (base/development/production/test), Waitress entry point, URLs
- `records/` — models, forms, views, the `/api/v1` router, registries, the derived
  schedule, summary, lockout, backup, templates and `records/db/`, the WAL SQLite backend
- `tests/` — schedule, isolation, registry, memory, UI, auth, migrations, backup, headers
- `tools/` — healthcheck, production check, private-data scan, image audit, release scripts
- `.github/` — CI, release, Scorecard, zizmor, dependency review and Dependabot

## Definition of done for a change

Every command above passes in the development container, the production image passes
`tools/check_production.py`, and no private data is in the tree.

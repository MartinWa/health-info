<p align="center">
  <a href="https://github.com/MartinWa/health-info/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/MartinWa/health-info/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/MartinWa/health-info/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/MartinWa/health-info?label=release"></a>
  <a href="https://github.com/MartinWa/health-info/pkgs/container/health-info"><img alt="Container image on GHCR" src="https://img.shields.io/badge/ghcr.io-health--info%3Alatest-2496ED?logo=docker&amp;logoColor=white"></a>
  <a href="LICENSE"><img alt="License: PolyForm Noncommercial 1.0.0" src="https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue"></a>
</p>

Self-hosted record of one household's health history as it was written down: a
server-rendered web UI and a JSON API over one SQLite database you run yourself.

What a monitor or a scale measured belongs to Open Wearables; this service keeps what a
person authored — conditions, medication and the doses actually taken, symptoms, lab
panels, appointments, notes, and what was learned along the way — and joins the two by
date. The database stays yours: one file on one host, no account anywhere else, no
telemetry, no sidecar, nothing loaded from a CDN.

- One container, one database file, no asset build: the UI is server-rendered, the static
  files and the Swedish catalogue are compiled at image build
- The clinical context in one place: conditions, injuries, allergies, medication courses
  with a schedule builder, practitioners, vaccinations and appointments
- A schedule is derived, never typed twice: expected doses, the dose checklist, a 12-week
  adherence heatmap, and "unlogged" kept apart from "missed"
- Logs that match the shape of the thing measured: a blood-pressure reading is a panel with
  systolic and diastolic components and the pulse beside it, a lab panel is one analyte per
  row
- Memory with corrections rather than edits: a changed claim forks a new entry and dates
  the old one out, pinned and locked entries stay put, and client-written rows wait in
  `/memory/review`
- A delete leaves a record: every collection of a record answers `DELETE` behind the same
  token, and what the row held lands in the audit before it goes, while `/proposals` queues
  the retractions a client asked for, where nothing goes until the owner clicks, through the
  same rules as the row's own page
- Owner-scoped everywhere: one account per person, and another account's id is a `404` in
  the UI as well as in the API
- English and Swedish interface, chosen in the account menu and kept in a cookie: table
  dates stay ISO, and the admin and the API stay English
- The same rows over HTTP: a versioned JSON API with a contract envelope on every response,
  and the metric and enum vocabularies a client writes against

## Quick start

Docker Engine 24 or newer with a current Compose release, on `amd64` or `arm64`, behind a
TLS-terminating reverse proxy. [First start](docs/deployment.md#first-start) has the commands:
fill in `.env` from `.env.example`, `docker compose up -d`, then `createsuperuser` for the first
account.

`HEALTH_INFO_IMAGE` has to name an image that exists: a released tag such as
`ghcr.io/martinwa/health-info:0.3.3`, or the local build from this working copy with
`-f compose.local-build.yaml`. Then attach the proxy to the `health-info` network and see
[connecting a reverse proxy](docs/deployment.md#connecting-a-reverse-proxy) — a wrong
`HEALTH_INFO_TRUSTED_PROXY` makes every page, the login form included, redirect to itself,
because the app cannot see that the request arrived over TLS.

## Documentation

**Using the app**

- [Usage](docs/usage.md) — the dashboard, logging, medication and adherence, labs, memory,
  tokens, export and purge
- [API](docs/api.md) — authentication, the envelope, parameters and the write rules; the
  generated reference is at `/api/v1/docs`

**Deploying and running the server**

- [Deployment](docs/deployment.md) — every variable, the reverse proxy, TLS, upgrades,
  ownership
- [Backup and recovery](docs/backup-and-recovery.md) — one verified copy, its manifest, the
  restore drill

**Developing**

- [Development](docs/development.md) — setup, the checks, the test suite, releasing
- [Contributing](CONTRIBUTING.md) and the [security policy](SECURITY.md)

## Personal data

This repository is public and holds no health data, and it must never hold any: never
commit a record, an export, a database or backup file, a token, a `.env` file or a real
hostname. Fixtures and examples are wholly synthetic; redacting real data is not enough.
[SECURITY.md](SECURITY.md#personal-data) lists what counts as personal data, and
`tools/check_no_private_data.py` is the check that runs in CI and on your working copy.

## License

PolyForm Noncommercial 1.0.0: source-available, not OSI open source. Run, modify and share
it for any noncommercial purpose, including a home lab, a nonprofit or research use.
Commercial use needs a separate license. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

You keep your copyright and grant the project the rights to license your contributions
under other terms when you sign the [CLA](CLA.md).

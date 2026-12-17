<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/wordmark-on-dark.png">
    <img src="docs/images/wordmark-on-light.png" alt="health-info" width="256">
  </picture>
</p>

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

- One container, one database file, no asset build: the UI is server-rendered, the Swedish
  catalogue is compiled at image build
- The clinical context in one place: conditions, injuries, allergies, medication courses with
  a schedule builder, practitioners, vaccinations and appointments
- A schedule is derived, never typed twice: expected doses, the dose checklist, a 12-week
  adherence heatmap, and "unlogged" kept apart from "missed"
- Logs that match the shape of the thing measured: a blood-pressure reading is a panel with
  systolic and diastolic components and the pulse beside it, a lab panel one analyte per row
- Corrections rather than edits: a changed claim forks a new entry and dates the old one out,
  a delete keeps what the row held in the audit before it goes, and the retraction a client
  asked for waits in `/proposals` until the owner answers it
- Owner-scoped everywhere: one account per person, and another account's id is a `404` in
  the UI as well as in the API
- English and Swedish interface, chosen in the account menu and kept in a cookie: table
  dates stay ISO, and the admin and the API stay English
- The same rows over HTTP: a versioned JSON API with a contract envelope on every response,
  and the metric and enum vocabularies a client writes against

## What it looks like

The dashboard is the today view: four cards of numbers, today's doses as a checklist, twelve
weeks of adherence, the weight trend, and one line per domain so a gap is visible instead of
being mistaken for "nothing wrong" — [the dashboard](docs/usage.md#the-dashboard).

![The dashboard: a greeting, four cards for doses taken, the last weight, the next dose and due follow-ups, the dose checklist, the weight trend and the adherence heatmap, recent activity, one line per domain of the record, and the coming appointments](docs/images/dashboard.png)

A course carries a schedule, never a list of doses: `/regimen` says each one in words and
counts the doses it has, and the checklist, the heatmap and `/api/v1/expected-doses` all come
from that one function — [medication and adherence](docs/usage.md#medication-and-adherence).

![The regimen page: every course with its schedule in words and the doses it holds](docs/images/regimen.png)

Lab results are grouped the way a report groups them: one block per clinical group, one row per
test with its newest value and the reference interval that came with it, and the panels below.
Each test has its own history page with one series and one trend however many labs, spellings and
specimens printed it — [labs](docs/usage.md#labs).

![The labs page: one block per clinical group, a row per test with its newest value and reference, then the panels](docs/images/labs.png)

What was learned is kept apart from what was measured: an entry is a claim with a kind, an
observation date and a status, and a correction forks a new claim instead of editing the old
one — [memory](docs/usage.md#memory).

![The memory page: the claims newest first, each a statement with its kind, subject and observation date, and the pinned one marked](docs/images/memory.png)

Tokens are named and revocable, and the secret is shown once — [the tokens page](docs/usage.md#api-tokens).

![The tokens page: named tokens with prefix, creation date, expiry, last use and status](docs/images/tokens.png)

The API reference is served by the app itself, from the same schema the endpoints answer with
— [the API](docs/api.md).

![The API reference at /api/v1/docs: the measurements operations with their summaries, and the next resource groups below them](docs/images/api-docs.png)

## Quick start

Docker Engine 24 or newer with a current Compose release, on `amd64` or `arm64`, behind a
TLS-terminating reverse proxy. [First start](docs/deployment.md#first-start) has the commands:
fill in `.env` from `.env.example`, `docker compose up -d`, then `createsuperuser` for the first
account.

`HEALTH_INFO_IMAGE` has to name an image that exists: a released tag such as
`ghcr.io/martinwa/health-info:0.3.3`, or the local build from this working copy with
`-f compose.local-build.yaml` — [images](docs/deployment.md#images). A wrong
`HEALTH_INFO_TRUSTED_PROXY` then makes every page, the login form included, redirect to
itself, because the app cannot see that the request arrived over TLS; see
[connecting a reverse proxy](docs/deployment.md#connecting-a-reverse-proxy).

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
The screenshots under `docs/images/` come from a synthetic history seeded by
`manage.py seed_demo` — [the screenshot recipe](docs/development.md#documentation-screenshots)
is the part the check cannot see. [SECURITY.md](SECURITY.md#personal-data) lists what counts
as personal data, and `tools/check_no_private_data.py` is the check that runs in CI and on
your working copy.

## License

PolyForm Noncommercial 1.0.0: source-available, not OSI open source. Run, modify and share
it for any noncommercial purpose, including a home lab, a nonprofit or research use.
Commercial use needs a separate license. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

You keep your copyright and grant the project the rights to license your contributions
under other terms when you sign the [CLA](CLA.md).

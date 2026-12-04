# API

The API is versioned and owner-scoped, served at `/api/v1/`. It exposes the same rows the
pages read and write: the person and environment singletons, the dashboard summary, twelve
writable collections with item routes, five read-only collections, and the two derived dose
views. Every response carries a contract envelope, every query is scoped to the token's
owner, and errors never echo a value. The generated reference is at `GET /api/v1/docs` and
its OpenAPI schema at `GET /api/v1/openapi.json`; this page covers what a schema cannot
express.

## Authentication

`GET /api/v1/healthz` is the only endpoint that needs no token, and `GET /api/v1/docs` and
`GET /api/v1/openapi.json` are anonymous because a browser has to fetch them without a
header. Everything else requires a bearer token:

```sh
curl -H "authorization: Bearer $TOKEN" http://localhost:8000/api/v1/summary
```

- The token resolves to an account, and **every** queryset is filtered by that account. No
  user identifier appears in any URL or body, so there is no owner parameter to send: an
  unknown query parameter is a `422`, not something that quietly narrows the page.
- Only a SHA-256 digest of the secret and its first 12 characters are stored, so a database
  copy does not hand anyone a working token. The prefix is what the tokens page shows
  beside the name.
- A missing, malformed, unknown, revoked or expired token is a `401` with
  `error.code: "invalid_credentials"` and `WWW-Authenticate: Bearer realm="healthinfo"`. So
  is a token whose account has been deactivated; reactivating the account makes the same
  token work again. The four failures are indistinguishable on purpose.
- Secrets are created on the `/tokens` page in the UI and are shown once. A token may
  carry an expiry date and stops working when it passes; revoking one takes effect on the
  next request.

## Envelope

Every response, errors included, carries `contract_version`, `generated_at` and
`registry_version`:

- `contract_version` is the string `"1.0"`. Additive fields keep this version; a breaking
  shape change needs a new one, so a client can tell a contract change from a data change.
- `generated_at` is the UTC instant the response was produced, as a string from
  `utc_now_iso()` with seconds precision and a `Z` suffix, for example
  `2026-11-26T16:25:21Z`. It is never a local time and never `+00:00`.
- `registry_version` is the version of the metric, unit and vocabulary registry the payload
  was rendered against. It changes when a metric code, unit or enum does, and it is the
  same number for every response in a deploy.

Timestamps inside a payload (`at`, `onset_at`, `observed_at`, and so on) are stored in UTC
and rendered in the account's own time zone, so they carry that zone's offset:
`2026-11-02T08:00:00+01:00`. Dates are `YYYY-MM-DD`.

Collections add the page block: `items`, the complete filtered `count`, the `next` and
`previous` continuation paths and `has_more`. A continuation path keeps every other query
parameter, so paging never loses a filter or a sort:

```json
{
  "items": [],
  "count": 3,
  "next": "/api/v1/notes?start=2026-11-01&end=2026-11-30&limit=2&offset=2",
  "previous": null,
  "has_more": true,
  "contract_version": "1.0",
  "generated_at": "2026-11-26T16:25:21Z",
  "registry_version": 1
}
```

`next` is `null` on the last page and `previous` is `null` on the first.

## Errors

Errors are the envelope plus an `error` object with `code`, `message` and `details`.
`details` is `null` when there is nothing more to say, and a list of the offending
**parameter names** when there is — never a value and never the payload it refused:

```json
{
  "contract_version": "1.0",
  "generated_at": "2026-11-26T16:25:21Z",
  "registry_version": 1,
  "error": {
    "code": "validation_error",
    "message": "Unknown query parameter: foo",
    "details": ["foo"]
  }
}
```

| Status | `error.code` |
| --- | --- |
| 400 | `bad_request` |
| 401 | `invalid_credentials` |
| 403 | `permission_denied` |
| 404 | `not_found` |
| 405 | `method_not_allowed` |
| 409 | `conflict`; the memory routes say `has_corrections` |
| 413 | `payload_too_large` |
| 415 | `unsupported_media_type` |
| 422 | `validation_error`; `unit_mismatch` and `locked` narrow it further |
| 500 | `internal_error` |
| 503 | `service_unavailable` |

Every one of those codes comes from one `STATUS_CODES` table, so the schema, the handlers
and this page cannot disagree. `500` is what an unexpected failure returns, with the
traceback in the server log and not in the body. `503` is a database that is locked by
another writer; the request may be retried.

Nothing outside JSON escapes `/api/v1`. A Django page raised under the prefix — an
unmatched route, a rejected verb, a permission check, an unexpected server error — is
converted into the error body, so a client never has to parse HTML.

## Endpoints

| Path | Parameters | Returns |
| --- | --- | --- |
| `GET /api/v1/healthz` | none | `status: "ok"`; anonymous liveness, queries the database and answers `503` when it cannot |
| `GET /api/v1/health` | none | the app version, the account's local `today` and per-domain row counts |
| `GET /api/v1/metrics` | none | the metric vocabulary: every code with its `display`, `unit`, `digits`, `plausible` and `hard` range, `use`, `contexts` and `paired`; not a paged collection |
| `GET /api/v1/person` | none | the person this account describes |
| `GET /api/v1/environment`, `PATCH /api/v1/environment` | none | the living and training context, edited in place |
| `GET /api/v1/summary` | none | the dashboard composite: person, goals, program, environment, constraints, regimen, availability, memory |
| `GET /api/v1/expected-doses` | `start`, `end`, `sort`, `limit`, `offset` | the dose slots the courses expect in the window |
| `GET /api/v1/adherence` | `start`, `end`, `medication_id` | expected, taken, skipped, unlogged and `coverage` for the window |
| `GET /api/v1/docs`, `GET /api/v1/openapi.json` | none | the generated reference and its OpenAPI 3.1 schema |

Twelve further collections share one shape — `GET` the page, `POST` a row, and
`GET`/`PATCH`/`DELETE` on `/{id}`: `goals`, `programs`, `events`, `conditions`, `injuries`,
`doses`, `measurements`, `symptoms`, `checkins`, `notes`, `appointments`, `memory`.

Five collections are **read-only** in the API and writable only in the UI: `allergies`,
`medications`, `labs`, `vaccinations`, `practitioners`. They list but expose no item route,
so a client that needs one row pages the collection.

`GET /api/v1/metrics` is the one machine-readable place the metric codes are published,
sorted by `code`, and `use` says where each one belongs: `log` is a measurement, `goal` can
carry a goal, and a `panel` code is the `blood_pressure` panel rather than a single value.
The route lists canonical codes; the write endpoints also accept the registry's short
aliases (`weight`, `bp`, `hr`). A code the registry does not know is a `422` naming
`metric`, and so is logging one whose `use` has no `log` — except the panel, which is
accepted when it carries `systolic` and `diastolic`.

Every `{id}` route takes no parameters, and a row that belongs to another account is a
`404`, never a `403`.

## Parameters

| Parameter | Default | Accepted |
| --- | --- | --- |
| `limit` | `50` | 1 to 1000 |
| `offset` | `0` | 0 to 2147483647; negative is a `422` |
| `sort` | `id` (`scheduled_for` on `expected-doses`) | one of the keys the operation lists, optionally prefixed with `-` |
| `start` | 29 days before `end` | `YYYY-MM-DD`, inclusive |
| `end` | today, in the account's zone | `YYYY-MM-DD`, inclusive |
| `medication_id` | none | one course; another owner's id is a `404` |

The routes with no parameters listed above (`/healthz`, `/health`, `/metrics`, `/person`,
`/environment`, `/summary`, `/adherence`, and every `/{id}` other than the two derived
ones) reject **any** query parameter with a `422` rather than ignoring it. Repeating a
parameter — `?limit=1&limit=2` — is the same `422`, so a client cannot send two answers to
one question.

### `sort`

Each collection has its own allowlist — the columns worth ordering by, `id`, `created_at`
and `updated_at` included — and the schema spells the whole list out under the `sort`
parameter. `-` sorts descending, and ties are always broken by `id` ascending, so a page
boundary cannot move between two requests of the same page.
`expected-doses` sorts on `scheduled_for`, `date` or `medication_id`, because a derived
slot has no row id of its own.

### The time window

A collection with a date column narrows to a window: `events` and `expected-doses` by day,
`doses`, `measurements`, `symptoms`, `checkins`, `notes`, `appointments` and `memory` by
local day boundaries in the account's zone. Both ends are inclusive, and the default is the
last 30 days ending today, so a request without `start` never pages through a whole
lifetime.

`end` before `start` is a `422` naming `end`, and a span that reaches 1830 days is the same
`422` — a longer question has to be asked in windows.

## What is a 422

Filtering and paging are strict: no value is coerced, clamped or silently dropped. All of
these are `422` with `error.code: "validation_error"` and the parameter named in `details`.

| Condition | `error.message` |
| --- | --- |
| A parameter the route does not accept | `Unknown query parameter: foo` |
| The same parameter twice | `Repeated query parameter: limit` |
| A `start` or `end` that is not `YYYY-MM-DD` | a field error naming `start` or `end` |
| `end` before `start` | `The end date must be on or after the start date.` |
| A span of 1830 days or more | `The date range must be 1830 days or less.` |
| `limit` below 1 or above 1000 | `limit must be between 1 and 1000.` |
| A negative `offset` | `offset must be non-negative.` |
| A sort key the collection does not have | `Unsupported sort key: password.` |
| An unknown field in a write body | a field error naming that field |
| A value a registry rejects | `Unknown metric.`, `Unknown equipment.`, `Unknown movement pattern.` |

A `PATCH` distinguishes an absent field from an explicit `null`: an absent field is left
alone, and `null` on a column that cannot hold one is a `422` naming it.

## Writes

A write is the resource plus the envelope, so a `201` answers with everything a `GET` would,
plus `warnings`:

- `source` is `client` and `reported_by` is the token's name, so an imported row and a
  client row stay distinguishable.
- A successful `POST` answers `201` with a `Location` header pointing at the new item. A
  `DELETE` answers `204` with no body.
- `warnings` is a list of human-readable notes: an outlier value that was stored anyway, a
  goal whose metric is recorded elsewhere, a second active goal pointing the other way. A
  warning is never an error; a value outside the accepted range is a `422` instead.
- `conditions` and `injuries` land with `verification_status: "unconfirmed"`. Verification
  is a UI act, so sending the field is an unknown field, and a `422`.
- `appointments` land with `status: "planned"`; the outcome and the status are the UI's.
- `memory` rows can be pinned and locked. A locked row refuses `PATCH` and `DELETE` with
  `422` and `error.code: "locked"`. A correction supersedes the claim it corrects, and
  deleting a claim a later entry corrects is `409` with `error.code: "has_corrections"`.
- `doses` is idempotent on `(medication_id, scheduled_for)`: a retried tap returns `200`
  with the row that already exists instead of logging a second dose.
- Write bodies must be `application/json`. Anything else is a `415`, and a body over
  64 KiB is a `413` before it is read.

`measurements` is the one resource with a shape of its own:

- A metric that takes a value is sent as `metric` and `value`, with the metric's own `unit`
  as the default. A unit that does not match the metric is `422` with
  `error.code: "unit_mismatch"`.
- A blood-pressure reading is a panel: `metric: "blood_pressure"` with
  `components: {systolic, diastolic}` and an optional `pulse`. It carries no `value`. The
  components have no routes of their own; reading a component's id is a `404`.
- `context` takes `posture`, `side` and `fasted`, each only where the metric declares it.
  Sending one it does not take is a `422` naming `context.<name>`.
- Editing a panel accepts `at` and `note` only, since its numbers live on its components.

## Probing

`GET /api/v1/healthz` is anonymous, reads a table and answers `status: "ok"` in the
envelope. It is a liveness probe rather than a readiness one: the process answers, and the
database is reachable. A failure is a `503` with `error.code: "service_unavailable"`, which
is what a load balancer or container health check should see. `GET /healthz` outside the
prefix is the UI's own probe and is a different route.

`GET /api/v1/health` needs a token and answers the app version, the account's local `today`
and how many rows each domain holds, which is what tells a client whether a domain has been
filled in at all.

## Caching

`/api/v1/docs` and `/api/v1/openapi.json` are the only answers a shared cache may keep
(`Cache-Control: public, max-age=300`), and only when they carry no `Set-Cookie`. Every
other API response is `no-store` and `Vary: Cookie, Authorization`, because it is scoped to
one token. The API answers no CORS header at all: it is not a cross-origin service.

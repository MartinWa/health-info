# API

The API is versioned and owner-scoped, served at `/api/v1/`. It exposes the rows the pages
read: the person and the environment, the dashboard summary, the metric and enum vocabularies,
sixteen writable collections with item routes, one read-only collection with a list and an
item route, and the two derived dose views. Every response carries a contract envelope, every
query is scoped to the token's owner, and an error names the parameter at fault rather than
repeating what was sent. The generated reference is at `GET /api/v1/docs` and its OpenAPI
schema at `GET /api/v1/openapi.json`; this page covers what a schema cannot express.

## Authentication

`GET /api/v1/healthz` is the only **data** endpoint that needs no token. `GET /api/v1/docs` and
`GET /api/v1/openapi.json` are anonymous too, because a browser has to fetch them without a
header, and both describe shapes rather than data. Everything else requires a bearer token:

```sh
curl -H "authorization: Bearer $TOKEN" http://localhost:8000/api/v1/summary
```

- The token resolves to an account, and **every** queryset is filtered by that account. No
  user identifier appears in any URL or body, so there is no owner parameter to send: an
  unknown query parameter is a `422`, not something that quietly narrows the page.
- Only a SHA-256 digest of the secret and its first twelve characters are stored, so a
  database copy does not hand anyone a working token. The prefix is what the tokens page
  shows beside the name.
- Five conditions answer the same `401` with `error.code: "invalid_credentials"` and
  `WWW-Authenticate: Bearer realm="healthinfo"`: a missing or malformed header, a token with
  no such prefix, a revoked token, an expired one, and a token whose account has been
  deactivated. Reactivating the account makes the same token work again. The five are
  indistinguishable on purpose.
- Secrets are created on the `/tokens` page in the UI and shown once. A token may carry an
  expiry date and stops working when it passes; revoking one takes effect on the next request.
- A token carries no scopes. It can write everything this page documents for its account.

## Envelope

Every response, errors included, carries `contract_version`, `generated_at` and
`registry_version`:

- `contract_version` is the string `"1.0"`. Additive fields keep this version; a breaking
  shape change needs a new one, so a client can tell a contract change from a data change.
- `generated_at` is the UTC instant the response was produced, as a string from
  `utc_now_iso()` with seconds precision and a `Z` suffix, for example
  `2026-11-26T16:25:21Z`. It is never a local time and never `+00:00`.
- `registry_version` is the version of the metric, unit and vocabulary registry the payload
  was rendered against. It is an integer digest — the first twelve hex digits of a SHA-256 over
  everything `GET /api/v1/vocabulary` publishes (the enums, the units, the metric contexts and
  the check-in anchors), read as a 48-bit number, which stays under 2^53 so a JavaScript
  `JSON.parse` keeps it exact — computed when the registry module loads, so it cannot go stale
  when a list changes, and the same for every response in a deploy. Treat it as opaque: compare
  it with the last one you saw and expect it to change whenever a member is added to or removed
  from a published list or a block appears. A label or display change does not change it: the
  codes are what a client validates against.

Timestamps inside a payload are stored in UTC and rendered in UTC: `at`, `onset_at`,
`observed_at` and their kin come back as `2026-11-02T07:00:00Z`. Dates are `YYYY-MM-DD`. The
one exception is `expected-doses`, whose derived `scheduled_for` is built in the account's
time zone and therefore carries its offset (`2026-11-02T08:00:00+01:00`). Compare days with
`GET /api/v1/health`, which returns the account's own `today`.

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
  "registry_version": 37054918153018
}
```

`next` is `null` on the last page and `previous` is `null` on the first. The objects inside
`items` are bare: the envelope is on the page, not on each row.

## Errors

Errors are the envelope plus an `error` object with `code`, `message`, `details`, `allowed`,
`required`, `unknown` and `fields`. `details` is `null` when there is nothing more to say, and a
list of the offending **parameter names** when there is — never the payload it refused, and,
apart from the two exceptions below, never a value. `required` names the fields a body left out
and `unknown` the ones it sent that its shape does not declare; `details` holds both of them, so
a client that reads only `details` loses nothing. `allowed` is `null` except where the answer is
a closed set: the state route names the domains that accept a state, or the states it takes, and
a field declared with a closed vocabulary names its members, which `/vocabulary` publishes
anyway. `fields` says **what went wrong with each name** in a body the schema refused, one word
per name and in the same order as `details`, so a client can retry only the fields it can fix.
A refusal a rule makes later — a dose without its slot, a metric whose `use` has no `log` — is
`null` here, because the rule names the field and says the reason in `message`. A metric code
the vocabulary does not hold is not one of those: the schema refuses it, so it carries `member`
like every other closed set:

| `fields` value | what it means |
| --- | --- |
| `required` | the body left the field out |
| `unknown` | the body sent a field its shape does not declare |
| `type` | the right field, the wrong JSON type |
| `member` | not a member of the closed set that field takes |
| `range` | outside the bounds the generated document publishes |
| `format` | a string that misses the published pattern, or a day that does not parse |
| `precision` | a day where an instant is required, or the reverse |
| `timezone` | a timestamp with no zone, which would name two instants |
| `too_long`, `too_short` | over or under the length the document publishes |
| `invalid` | a value the parameter itself refused, such as a page size that is not a number |
| anything else | pydantic's own error type, passed through when it is none of the above |

A name is a path into the body: `schedule.every_days` names the field and the key the schedule
shape it chose requires, and `limits.0.kind` names one entry of a list. The shape itself is not
part of the name — the body chose it, so there is nothing there for a client to fix. A field's
path is its own name, so `{"at": 5}` is `details: ["at"]`.

```json
{
  "contract_version": "1.0",
  "generated_at": "2026-11-26T16:25:21Z",
  "registry_version": 37054918153018,
  "error": {
    "code": "validation_error",
    "message": "Unknown query parameter: foo",
    "details": ["foo"],
    "allowed": null,
    "required": null,
    "unknown": null,
    "fields": null
  }
}
```

| Status | `error.code` |
| --- | --- |
| 400 | `bad_request` |
| 401 | `invalid_credentials` |
| 403 | `permission_denied` |
| 404 | `not_found` |
| 405 | `method_not_allowed`; the `Allow` header still says which verbs exist |
| 409 | `conflict`; a delete answers `has_corrections`, `in_use` or `undo_conflict` |
| 413 | `payload_too_large` |
| 415 | `unsupported_media_type` |
| 422 | `validation_error` |
| 500 | `internal_error` |
| 503 | `service_unavailable` |

The code for a status comes from one `STATUS_CODES` table, so the schema, the handlers and
this page cannot disagree about the statuses. Three routes narrow it with a code of their own,
because the client has to act differently: `unit_mismatch` and `locked` are `422`s from the
measurement, memory and state routes (`invalid_state` is a `422` from `PUT /state/{domain}`),
and a delete answers one of three `409`s: `has_corrections` when a correction replaces the row,
`in_use` when a row of another collection still names it, such as a dose logged against a
course, and `undo_conflict` when deleting the correction would undo it into a clash. All three
are in `DELETE_CONFLICTS`, and the generated document names them in its `409` response, so a
client reading the schema alone sees them too. `500` is
what an unexpected failure returns, with the traceback in the server log and not in the body.
`503` is a database locked by another writer; the request may be retried.

A single-line field is stored without its surrounding spaces, and a field of nothing but
spaces is stored empty, which a required one refuses. A long text field keeps the whitespace
it was sent with, so indentation in a note body survives the round trip.

A text field over its cap is refused before the model's own checks run, so it answers the one
message every invalid body gets, `Some fields are invalid.`, with `details` naming the field.
Every such cap is in the generated document as `maxLength`, which is what lets a client reject
an over-long field without a round trip: the note body at 5000, a memory statement at 280, and
each field of a write body at its own column's size. A closed vocabulary is not published as a
length — `/vocabulary` lists its members under `enums` and names the list each field of a write
body takes under `write_fields` — and a bad member answers with the router's own
message, such as `Unknown value.` The refused sort key is the other value that comes back, in
`Unsupported sort key: <key>.` Nothing else in an error body is taken from the request or from
a row.

Nothing outside JSON escapes `/api/v1`. A Django page raised under the prefix — an unmatched
route, a rejected verb, a permission check, an unexpected server error — is converted into
the error body, so a client never has to parse HTML. That includes redirects: a `3xx` under
the prefix becomes a `404` in the envelope, because nothing there is somewhere else.

## Endpoints

| Path | Parameters | Returns |
| --- | --- | --- |
| `GET /api/v1/healthz` | none | `status: "ok"`; anonymous liveness, queries the database and answers `503` when it cannot |
| `GET /api/v1/health` | none | the app version, the account's local `today` and the row count of every domain |
| `GET /api/v1/metrics` | none | the metric vocabulary; not a paged collection |
| `GET /api/v1/vocabulary` | none | every enum, unit, metric context and check-in anchor a write body accepts, plus `write_fields` binding each write field to its list; not a paged collection |
| `GET /api/v1/person` | none | the person this account describes; read-only, the UI edits it |
| `GET /api/v1/environment`, `PATCH /api/v1/environment` | none | the living and training context, edited in place |
| `PUT /api/v1/state/{domain}` | body: `state` | the owner's answer that a domain was never asked (`unknown`) or has none (`none`); `present` is derived and cannot be written |
| `GET /api/v1/summary` | none | the dashboard composite: person, goals, program, environment, constraints, regimen, availability, `domains` (every answerable domain's state, whether it is `enabled`, and the stamp of the answer that state comes from), `missing` and memory |
| `GET /api/v1/expected-doses` | `start`, `end`, `sort`, `limit`, `offset` | the dose slots the courses expect in the window |
| `GET /api/v1/adherence` | `start`, `end`, `medication_id` | expected, taken, skipped, unlogged and `coverage` for the window, plus the same counts per local day |
| `GET /api/v1/docs`, `GET /api/v1/openapi.json` | none | the generated reference and its OpenAPI 3.1 schema |
| `GET /api/v1/proposals`, `GET /api/v1/proposals/{id}`, `POST /api/v1/proposals` | list: `status`, `sort`, `limit`, `offset`; item: none; body: `collection`, `row_id`, `reason` | the retractions this account asked for, and one more ask |
| `POST /api/v1/{collection}/validate` | the body its create takes, and `Idempotency-Key` where the create takes one | `200` with the row the create would have written; writes nothing |

Thirteen further collections share one shape — `GET` the page, `POST` a row, and
`GET`/`PATCH`/`DELETE` on `/{id}`: `goals`, `programs`, `events`, `conditions`, `injuries`,
`doses`, `measurements`, `symptoms`, `checkins`, `notes`, `appointments`, `memory`, `labs`.

In `GET /api/v1/openapi.json`, the list operation of every paged collection carries an
`x-collection` extension — `paths./api/v1/labs.get["x-collection"]` is
`{"name": "labs", "writable": true}` — so a client does not have to infer a collection from the
path shape. `writable` is whether a `POST` on the same path writes the collection
(`practitioners` and `expected-doses` answer `false`). The `/{id}` routes, the `/validate`
probes and the singletons (`/person`, `/environment`, `/summary`, `/health`, …) carry no
extension.

`proposals` is a collection you can write to and cannot retract through. A row names one row of
one of the sixteen writable collections and the reason in the client's own words, which a `422`
naming `reason` refuses when it is nothing but spaces; a `422` names the collections it does
take when the name is unknown, and says which of three things a `row_id` is when it names none
of them: an id that is not this account's, a blood-pressure panel's component, which has no
delete of its own and is proposed through its panel, or a row a correction has dated out. This
collection answers no `DELETE`, by design: a token asks, and the owner clicks on `/proposals`,
where the retraction runs in his own session through the same rules as the row's own page. The
other collections are not closed that way: each one answers a `DELETE` to the same token, and it
keeps the row's own columns in the audit. An ask for a row that already has an open proposal
answers that proposal with `200` and writes nothing, so a retried ask never fills the queue twice;
a decided proposal leaves the row free for the next ask. `status` narrows the list to `pending`,
`applied` or `dismissed`, and `GET /{id}` answers one proposal, so the `Location` a write
returns resolves.

### Correction

A wrong row is corrected, never edited: `POST` the shape again with `corrects_id` set to the
row it replaces. `goals`, `programs`, `conditions`, `injuries`, `doses`, `measurements`,
`allergies`, `medications`, `vaccinations`, `appointments` and `memory` accept the field. The new row is
stored and the old one keeps its values and gains a `valid_until`: it leaves every collection
and every total, and `GET /{id}` still answers for it, so the history stays readable without
being counted. A refuted row is read as not true: a course whose `verification_status` is
`refuted` stops filling dose slots and leaves the regimen counts, while `suspected` and
`unconfirmed` still schedule until the owner settles them. The same holds outside courses: a
refuted allergy, condition, injury or vaccination leaves its domain's count, and a domain whose
only rows are refuted stops answering `present`, so it is `unknown` until the owner answers it.
A refuted row is not corrected either: a `POST` whose `corrects_id` names it is a `422`, because
the replacement would date out the dismissal; add a new row instead.
`summary.constraints` still lists the row with its `verification_status`, because a reader who
would act on a refuted allergy had better be able to see that the owner dismissed it. The as-needed picker on the
log-a-dose page reads the same rule, `POST /doses` naming a refuted course is a `422`, and a
refuted course does not block a new course of the same substance. A `PATCH` on a dated-out
row is a `422`, the same as a second correction of it:
history is read, not rewritten, on the API and in the UI, which offers no edit link for a
corrected row. A `POST /doses` naming a dated-out course is the same `422`, because the
correction took the doses that course had: the replacement is the course to log against. A third correction names the second row, not the first. An id that belongs to
another account is a `404` naming `corrects_id`. Deleting the row a correction created undoes
the correction: the row it replaced is current again, with `valid_until` back to `null`. The
undo is refused with `409 undo_conflict` when a later record now answers what it would restore,
such as a dose logged again in the slot or a course of the same substance that would overlap.

A correction is cleaned like the row it replaces: the same padding rules apply, so a correction
whose name is nothing but spaces answers the same `422` a create does. A memory correction
carries no kind of its own and no due date: it is `correction`, whatever the body says, so `kind`
is optional in the body and is ignored; a body that sends `due_at` with `corrects_id` is a `422`
naming the field. A body that creates a memory row does need a `kind`, and one that omits it is a
`422` naming it.

An appointment is corrected like the rest: the replacement states its own `at` or `on`, never
both, and keeps the `status` of the row it replaces unless its body names one, so a correction
that posts the whole row back can also fix a status that was wrong. A correction re-states the
whole row rather than patching it, so a client reads the row it replaces, changes what is wrong
and posts the whole thing back.
`GET /appointments` lists the replacement only, and the dashboard's upcoming list follows it.

Every row of a collection that corrects carries `corrects_id` and `valid_until`, `null` on a
current row; `events`, `symptoms`, `checkins`, `notes`, `labs` and `practitioners` carry neither
key, because nothing replaces them. `valid_until` is what
"current" means: a corrected row is counted in no total, no goal list, no trend and no `/health`
count, and no adherence figure unless that course's own id is the one asked for, which answers
the slots that course expected and none of the doses the correction moved onto its replacement —
ask the replacement for those. That is why correcting a goal cannot fire the opposite-direction
warning against the row it replaced. Two refusals are deliberate: a `blood_pressure` panel is
not corrected through `measurements`, because its components are rows of their own, and deleting
a row that a correction names is the `409` above. A correction carries no audit kind of its own
— it is a create, and the pairing is visible in the two rows.

One collection is **read-only** in the API and writable only in the UI: `practitioners`. It
answers `GET` on the collection and `GET` on `/{id}`, and nothing else: no `POST`, no `PATCH`, no
`DELETE`; a practitioner is not something to invent.

`labs` is written like the rest, because a panel is transcribed from a report and the UI has
always done exactly that: a client holding the report sends the rows the form would. A row holds
a number or a word, never both, and a client moving one to the other sends both keys, because the
model's own check refuses the save with a `422` naming `non_field_errors` otherwise. Nothing
grades a result: `ref_low` and `ref_high` are the report's own bounds, and no route compares a
value with them. Four things follow from that, and a reader should not have to infer them:
`panel` and `analyte` are the report's own strings, stored as printed, and `analyte_code` is
that name folded onto one code per test: `B-Hb`, `B-Hemoglobin(Hb)` and `B—Hemoglobin (Hb)` all
arrive as `B-Hemoglobin`, and a name the table does not know is its own code, so an import never
fails on one. Case is not folded into the stored code — `alat` and `P-ALAT` stay two codes until
the table learns the lowercase spelling — but the `analyte` filter compares families without
case, so one question still answers both series. It is the fold of the printed name *as the table reads it now*, never the code the
row happened to store when it was written, so two rows of one test cannot come back under two
codes. The code keeps its specimen prefix; the family the lab pages group on drops it, so
`P-ALAT` and `S-ALAT` are one series while `U-Albumin` and `S-Albumin` are two, and
`analyte_family` publishes that family on the row, computed from `analyte_code` the same way, so
a client needs no copy of the table and one test cannot arrive under two keys. It is derived,
never a column, so a row keeps answering today's family; a row whose `analyte` is blank answers
with a blank family. The field is additive, so `contract_version` stays `1.0`. `unit` folds onto
one spelling of itself, so a litre spelled out arrives as `L` and an `E` notation as `10^12/L`,
and a unit the registry does not know is kept as sent; a bound the report did not print is
`null`, so `<40` arrives as a `ref_high` with no `ref_low`; a censored print such as `>120`
arrives as `value` 120 with `qualifier` `>`, and the only marks a body may send are `<` and `>`
(the vocabulary publishes them; anything else is a `422` naming `qualifier`), while a
qualitative `neg` arrives in `value_text` with `value` null and no qualifier; and `fasting` is `true` only when the report says the sample
was fasting, `null` when it does not say. A write touches only the row it names, while the UI's own edit form rewrites
the `lab_name` and `fasting` of every row sharing its panel and time, so a client changing a
panel's header sends it with each of the panel's rows.

`allergies`, `medications` and `vaccinations` are written like the rest, and carry a
`verification_status` no client can set: every row a token writes *or edits* lands `unconfirmed`, so
a `PATCH` cannot preserve a confirmation it did not earn, and only the owner confirms it, in
`/memory/review`. An edit that sends back the value the row already holds changes nothing, and
leaves the confirmation where it was. The one mark an edit leaves alone is a dismissal: a row the
owner set to `refuted` stays `refuted` through any number of client edits, so a typo fix cannot
bring back a course the owner took off the checklist. That dismissal is not lost either: the queue
lists the row again, marked as edited, so the owner answers the new wording rather than the old; the
owner saving that row's own edit form answers it and clears that mark. The queue lists every
unconfirmed row of that kind, whether a token created it or rewrote it, and
`summary.constraints.allergies` shows the state per row, so a reader sees an unconfirmed allergy
rather than a bare substance. `labs` and `practitioners` have no `verification_status` at all.

Some fields exist only in a response, because they are derived: `person.age_years`,
`environment.state` (the same `unknown`, `none` or `present` `summary.domains` publishes),
`summary.missing` (the domains that accept an answer and are still marked `unknown`, so a
domain explicitly set to `none` is not in it, and no disabled domain ever is),
`summary.domains[].enabled` (false when the owner turned that domain off on `/settings`),
`measurement.components`, which is
re-ordered into registry order rather than the order it was written in, and
`lab.analyte_family`, which is read off the published `analyte_code` and is never a column.
`health.counts` has one key per domain plus `doses`, which is a row about a course rather
than a domain. A response row is not a write body: echoing back a key the body does not declare,
`analyte_code` and `analyte_family` among them, is the `422` above naming it, so send the
writable keys only.

A domain's state has three values. `present` means it has at least one row the owner has not
dismissed: a row whose `verification_status` is `refuted` is not on file, so a domain that was
never answered and whose every row is refuted answers `unknown` and is asked again in
`summary.missing`, while `GET /{collection}` still lists the refuted row with its flag. `none`
and `unknown` are the owner's own answers, written with `PUT /api/v1/state/{domain}`: `unknown`
says the question was never put, and is also what a domain that was never answered answers
while every row it holds is refuted; `none` says it was and the answer is "no current ones",
and it outlives a refuted row of its own. A row older than the answer, left alone, does not erase
it — that is how "no current injuries" survives a 2023 injury that stays readable in `/injuries`
and, untouched, leaves the `none` standing. A live row recorded or changed *after* the answer
takes the domain back to `present`, so a state can never hide data recorded later — annotating
that 2023 injury is enough to retire the `none`; one recorded after it and then dismissed does
not. A course split at a change date carries the day its history began rather than the day the
change was written, but the change itself is a later statement, so it answers the none like any
other. `identity` and `environment` are singletons the UI edits in place, and the programmes
list answers no state at all, so all three are refused with `invalid_state`. The answer is
audited as `domain_state` with the domain and the state, and no value.

`enabled` is a separate answer, and a config one: it says whether the domain is part of the
record at all, and it is written on `/settings`, not over the API. A disabled domain keeps its
state and its rows — `GET /{collection}` still lists them and a write is still accepted — but
it is left out of `summary.missing`, so a client stops asking about it. No API call turns a
domain on or off: the only writer is `/settings`, and the purge resets every switch to on.

### The metric vocabulary

`GET /api/v1/metrics` is the one machine-readable place the metric codes are published, sorted
by `code`. Each entry carries `code`, `display`, `unit`, `digits`, `plausible` and `hard`
ranges, `use`, `contexts` and `paired`:

- `use` is a list, not one value: `log` when the code can be a measurement, `goal` when it can
  carry a goal, and `panel` for `blood_pressure`, which is a reading rather than a single value.
  `body_weight`, `waist_cm` and `body_fat_pct` carry both `log` and `goal`; the blood-pressure
  components and `pulse` carry only `log`, and `workout_sessions` only `goal`.
- `plausible` is the range that stores with a warning; `hard` is the range that is a `422`.
  Both are `[low, high]` or `null` when the code has no such bound.
- `contexts` lists what the code accepts besides a value — `posture`, `side`, `fasted`.
- `paired` names the code a value is meaningless without: systolic for diastolic and back.

The document carries the codes: `metric` in a measurement or goal body is a string whose `enum`
is every canonical code followed by every short alias (`weight`, `bp`, `hr`), generated from the
registry rather than written down twice, and `maxLength: 32` still bounds it. That enum is
enforced: a code it does not hold is a `422` naming `metric` with `fields.metric: "member"`,
refused before the route runs. A code it holds can still be refused by a rule — logging one
whose `use` has no `log`, except the panel, which is accepted when it carries `components` — and
that refusal names `metric` and leaves `fields` `null`. An enum says which codes exist, not
which shape each one wants, so the description says it: `blood_pressure` takes
`components: {systolic, diastolic}` and no `value`; `systolic_bp`, `diastolic_bp` and `pulse` are
readings of their own; `workout_sessions` carries goals only. A stored row is read back as it
holds whatever code it holds, because a code retired after a row was written still names it. Such
a row cannot take an unrelated edit until its code is restated as one that exists: the model's own
check refuses the save with `422` naming `non_field_errors`, and a `PATCH` carrying a current
`metric` is the way out.

### The schedule shapes

`schedule` is one of five shapes, chosen by `type`, published as a discriminated union so a
client can read the keys each one requires before it posts. `times` and `with_food` apply to all
five:

| `type` | its own required keys |
| --- | --- |
| `daily` | none |
| `interval` | `every_days`, 1 to 365, counted from `started` |
| `weekly` | `days_of_week`, ISO weekdays 1 to 7 with Monday as 1, at least one |
| `cycle` | `on_days`, 1 to 365, and `off_days`, 0 to 365 |
| `prn` | `max_per_day`, 1 to 24 |

`times` is a list of `HH:MM`, 24-hour, and `with_food` is `no_requirement`, `with` or `without`.
The write normalises `times` and `days_of_week` — deduplicated and sorted, which is what the
answer and a later `GET` show. The five tags are the registry's own list and the shapes are built
from it, so the document cannot publish a shape the registry does not accept: a sixth tag added
there is published as soon as the document has an annotation for every field it names, and fails
at import until it does, rather than serving a shape it cannot describe.

A key that belongs to another shape is not dropped quietly: `{"type": "daily", "every_days": 3}`
is a `422` whose `details` names `schedule.every_days` and whose `fields` says `unknown`, because
a bound sent against the wrong shape is more often a mistake than a spare. A count is an integer
and nothing else — `true`, `"3"` and `3.0` are all a `422` saying `type`, which is the check the
registry has always made and the document now makes first. An empty object, or no field at all,
is a course with no schedule; a schedule that is not an object — a list, a number, `false` — is a
`422` naming `schedule` rather than a course with no schedule. A stored schedule is read back as
the object the row holds, so the read is permissive even where the write is not.

### The enum vocabulary

`GET /api/v1/vocabulary` publishes every code a write body accepts, so a client can check a
value before it posts one. It is one payload in five blocks, and every one of them is read
straight out of `records/registries.py` or derived from the models' own field choices, so nothing
is copied by hand:

- `enums` maps a list name to its codes: `CONDITION_STATUS`, `MEMORY_KIND`, `ROUTES`,
  `EQUIPMENT`, `STRENGTH_UNITS` and the rest. A body field of that kind takes one of the listed
  strings. `DOMAINS` and `CHECKIN_FIELDS` are there too: they name the domains and the check-in
  scales rather than the values of a single field. Two lists are response-only — `SOURCE` and
  `VERIFICATION_STATUS` are what a row carries, and no write body accepts either, because a
  client cannot claim to be the owner and cannot confirm its own row.
- `units` carries `display` and `aliases`: the printed form of each unit and the spellings the
  write endpoints fold onto the canonical one.
- `context` carries the metric contexts — `posture`, `side` and `fasted`. `fasted` is a JSON
  boolean in a write body but a string here, so a client validating one payload does a string
  comparison on `"true"` and `"false"`.
- `anchors` carries the two labels that describe each check-in scale, low end then high.
- `write_fields` maps `"<route>.<field>"` to the `enums` name a write body checks that field
  against: `"appointments.status": "APPOINTMENT_STATUS"`, and the two sides are not the same
  list, `"measurements.side": "SIDE"` while `"injuries.side": "BODY_SIDE"`. A nested field is
  published at the path the body carries it — the measurement create nests its context, so
  `"measurements.context.side"` answers beside the flat `"measurements.side"` the patch
  takes — and a `[]` marks a list item, as the error paths do. The binding is derived from the
  same `choices` the write itself is checked against, so it cannot disagree with the router;
  response-only lists never appear in it. Four closed fields no model `choices` can express are
  listed beside the derivation: `medications.schedule.type` and `medications.schedule.with_food`,
  which the schedule shapes enforce, and `injuries.limits[].kind` and `injuries.limits[].pattern`,
  which the injury router checks. `labs.qualifier` is the one closed write field none of this
  names: that one is a pattern, and the generated document publishes the pattern beside it.

Posting a code from a list is accepted. Posting one outside it is a `422` naming the field,
with `error.message` of `Unknown value.` and the refused value left out: the answer points at
the field and this route says which values it takes.

One list is deliberately absent: `WORKOUT_TYPES`. A program's `workout_types` is free text —
the write lowercases it and folds punctuation into underscores, and never refuses a value — so
no closed list is published for it. The registry's own spellings are a starting set, not a
rule, and an agent that validates against this payload must leave that field alone.

### Adherence

`GET /api/v1/adherence` answers the window twice. The top level carries the totals: `expected`,
`taken`, `skipped`, `unlogged`, and `coverage`, which is `(taken + skipped) / expected` rounded
to two places, or `null` when the window expects no dose at all. `days` carries the same four
counts for each local day of the window, in order, starting with `start` and ending with `end`.

A day that expects nothing stays in the list with every count at `0`, so a client drawing a
streak has no missing day to fill in, and the day counts add up to the totals. A dose counts on
the local day of its `at`, not on the day of the slot it answers, so a dose logged on the wrong
side of midnight lands on the day it was taken.

`expected` counts only the days the course was **on file** for: the expansion starts at the later
of `started` and the local day the row was written, so a course written today that states a
`started` of last year asserts no dose before today. Recording a history therefore reports no
missing dose from the days before it, and `coverage` answers about the days the owner could have
logged. The clamp is the day, not the instant: a course written at 10:50 still expects that
day's 08:00 slot, so the checklist can be filled in after the fact. A corrected
course inherits the day its lineage became knowable rather than the day the correction was
written, so restating a course does not reset its history. A course change splits a course the
owner dated the same way: the row the change starts inherits that day too, so it expects every
day from the change date on, and a dose already logged against the row before it counts on the
day it was taken. The same window is what `expected-doses` and the today grid read, so a window
that ends before the row existed answers nothing.

### Every other route

An `/{id}` route takes no parameters, and a row that belongs to another account is a `404`,
never a `403`. `/api/v1/` itself, the API root, is a `404` in the envelope: there is nothing to
discover there that `/api/v1/openapi.json` does not describe better.

## Parameters

| Parameter | Default | Accepted |
| --- | --- | --- |
| `limit` | `50` | 1 to 1000 |
| `offset` | `0` | 0 to 2147483647; negative is a `422` |
| `sort` | `id` (`scheduled_for` on `expected-doses`) | one of the keys the operation lists, optionally prefixed with `-` |
| `start` | 29 days before `end` | `YYYY-MM-DD`, inclusive |
| `end` | today, in the account's zone | `YYYY-MM-DD`, inclusive |
| `medication_id` | none | one course; another owner's id is a `404` |
| `analyte` | none | an analyte name or code, matched without case; the whole family answers, so `alat`, `P-ALAT`, `S-ALAT` and `P—ALAT` are one question, and `analyte_family` is the key it answers on |

The routes with no parameters listed above (`/healthz`, `/health`, `/metrics`, `/vocabulary`,
`/person`, `/environment`, `/summary`, and every `/{id}` route) reject **any** query parameter
with a
`422` rather than ignoring it. Repeating a parameter — `?limit=1&limit=2` — is the same `422`,
so a client cannot send two answers to one question.

### `sort`

Each collection has its own allowlist and the schema spells the whole list out under the `sort`
parameter. `id` and `created_at` are on every list route. `updated_at` is in the allowlist of
seven — `goals`, `programs`, `events`, `conditions`, `injuries`, `doses` and `symptoms` — even
though every row's payload carries the field, so `measurements`, `checkins`, `notes`,
`appointments`, `memory` and `labs` answer a `422` for it. `practitioners` answers the same
`422`. `-` sorts
descending, and ties are broken by `id` ascending, so a page boundary cannot move between two
requests of the same page.

`expected-doses` is the exception: its slots are derived, so it sorts on `scheduled_for`,
`date` or `medication_id` and has no row id to break a tie with.

### The time window

These routes narrow to a window, and only these: `events` and `expected-doses` by day,
`doses`, `measurements`, `checkins`, `notes` and `appointments` by `at`, `symptoms` by
`onset_at`, `memory` by `observed_at`, `adherence` by its own pair of dates. Both ends are
inclusive and the window is the account's local day boundaries, so a request without `start`
never pages through a whole lifetime.

`labs` takes the same pair by `collected_at`, and is the one collection whose window is opt-in:
without `start` or `end` it answers every row, because a test's history is asked for with
`analyte`, and a quiet 30-day default would hide the years that make it a history.

The rest take no window at all: `goals`, `programs`, `conditions`, `injuries`, the
transcribed collections and `practitioners` answer a `422` for `start` or `end` rather
than quietly ignoring half a question. Where a collection has a date but is not windowed, the date is a column you can sort
by.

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
| An `offset` above 2147483647 | `offset must be at most 2147483647.` |
| A sort key the collection does not have | `Unsupported sort key: password.` |
| An unknown field in a write body | a field error naming that field |
| A timestamp without a time zone | a field error naming `at` |
| A value a registry rejects | `Unknown equipment.`, `Unknown movement pattern.` |
| A dose of a scheduled course without `scheduled_for` | `A scheduled course requires the slot it answers.` |
| A field of the wrong JSON type | `Some fields are invalid.`, with `fields` saying `type` |
| A member outside a closed set | `Some fields are invalid.`, or `Unknown value.` when the model checks it |
| A schedule shape a key short of its own | `Some fields are invalid.`, with `fields` naming the key |
| A value outside a published bound | `Some fields are invalid.`, with `fields` saying `range` |

A `PATCH` distinguishes an absent field from an explicit `null`: an absent field is left alone,
and `null` on a column that cannot hold one is a `422` naming it. A course's `schedule` is the
one column where `null` and `{}` both answer "no schedule", because an empty object has to mean
that on the create path.

## Writes

A write is the resource plus the envelope, so a `201` — or a `200` for a repeated
`Idempotency-Key` — answers with everything a `GET` would, plus `warnings`:

- `source` is `client` and `reported_by` is the token's name, so an imported row and a client
  row stay distinguishable.
- A successful `POST` answers `201` with a `Location` header pointing at the new item, and
  `200` with the same body and `Location` when the request repeats an `Idempotency-Key` this
  owner already used. A `DELETE` answers `204` with no body.
- `Idempotency-Key` names one client **attempt**, never the body it sent. A write that timed
  out after the row committed can be retried with the same key and adds nothing; a write with a
  new key is a new row even when every field matches, which is what keeps a correction — a
  second row that names the first — from being read as a duplicate. The key is scoped to one
  owner and one collection, and optional: without it every `POST` appends. The pair is unique in
  the database, so a second row with the same key for the same owner cannot be written even by a
  path that skips the lookup, and a write that loses that race answers the row that won with the
  same `200`.
- A repeat answers the row that **stands** now: when the row that attempt wrote has since been
  corrected, the `200` carries the replacement, because a client asking again should see what a
  `GET` would show rather than a row no list returns. The walk forward stops 64 corrections
  along, which bounds a pathology rather than promising anything about a row restated that many
  times. The row the first attempt wrote is still readable at its own `/{id}`, carrying the
  `valid_until` the correction gave it.
- On `/measurements` the key names the attempt within the collection rather than within one
  metric, so a key reused for a different metric answers the row it already wrote.
- The key is up to 64 characters, and that is a refusal rather than a truncation: a longer key
  is a `422` naming `Idempotency-Key` in `details` with `too_long` in `fields`, never shortened
  into a key another attempt could share. It is declared on every create in the
  generated document.
- `warnings` is a list of human-readable notes: an outlier value that was stored anyway, a goal
  whose metric is recorded elsewhere, a second active goal pointing the other way. A warning is
  never an error; a value outside the hard range is a `422` instead.
- `conditions`, `injuries`, `allergies`, `medications` and `vaccinations` land with
  `verification_status: "unconfirmed"`. Verification is a UI act, so sending the field is an
  unknown field, and a `422`.
- `appointments` land with `status: "planned"`. A body may name any member of the status
  vocabulary `GET /api/v1/vocabulary` publishes instead, so an import can record a visit that
  already happened without the owner editing it in the UI; a member the vocabulary does not hold
  is a `422` naming the field. `outcome_note` and every other field are yours to write too. An
  import of past visits draws the same-day warning on each pair that shares a day, because only a
  `cancelled` appointment leaves its day free.
- `vaccinations` carries `note`, free text capped at 2000, so what an owner knows about a
  course of doses — "all doses taken, refill 2028" — has somewhere to go that is not the batch
  number in `lot`. `at` takes a day, as it always has, or an instant: an aware datetime is read
  in the account's own zone and stored as that local day, because the column is a date. The
  answer echoes the day it stored, so a client that sent a time can see the time was dropped.
- A second appointment landing on a day that already holds one is stored with a `warnings`
  entry naming the row it joins. It is not refused: two appointments on one day are plausible,
  and a client that cannot see the other row can still read the note. An edit that moves one
  onto an occupied day warns the same way, so a reschedule is not the one write that says
  nothing. A correcting create is never warned about the row it replaces, because that row is
  dated out already, and a cancelled appointment does not occupy its day: the row that was
  called off is not what the new one joins.
- An appointment names `at`, or `on` for a day whose time the owner does not know: exactly one
  of the two, never both. `on` is the flag and `at` never disagrees with it, because a `PATCH`
  that sets one clears the other. While `on` is set, `at` holds that day's first instant in the
  account's own zone and means only that: it is there for sorting and for window filters, and it
  is **not** a time to show. Read `on` first and render the day alone; a client that ignores the
  flag prints a midnight the owner never gave, which is the fabrication the field exists to stop.
- Timestamps in a body must carry a time zone. A naive `at` is a `422` naming it, wherever the
  account's own zone is configured, because the value would otherwise mean two instants.
- Write bodies must be `application/json`. Anything else is a `415`, and a body over 64 KiB is
  a `413` before it is read.

`doses` and `memory` have rules of their own:

- `doses` is idempotent on `(medication_id, scheduled_for)`: a retried tap answers `200` with
  the row that already exists instead of logging a second dose. A course whose schedule expects
  doses — `daily`, `interval`, `weekly`, `cycle` — requires `scheduled_for`, and a body without
  it is a `422` naming it, because a retry with nothing to match on would log a second row. An
  as-needed (`prn`) course expects no slot, so a dose of one carries none and each such write
  logs a new row. The UI's quick dose is not held to this rule: it can still log a slotless dose
  of a scheduled course, so such a row only ever comes from the UI.
- `memory` rows can be pinned and locked. A locked row refuses `PATCH` and `DELETE`, and refuses
  to be corrected with `corrects_id`, each with a `422` and `error.code: "locked"`. A correction
  also moves the old claim's `status` to `superseded`, which no other collection does: the
  `valid_until` pair is the authority everywhere, and memory keeps its status for the UI's
  review queue. A `follow_up` memory without a `due_at` is a `422`, and `PATCH` accepts the
  wording, the subject, the tags, the pin and the follow-up date — a changed claim is a
  correction, not an edit.

`environment` is the one resource edited in place rather than by `POST` and `DELETE`, and it
answers nested under its own key — `{...envelope, environment: {...}}` — like the `GET`.
`PATCH` creates the row when the account has none, so a first write needs no `PUT`.

`measurements` is the one resource with a shape of its own:

- A metric that takes a value is sent as `metric` and `value`, with the metric's own `unit` as
  the default. A unit that does not match the metric is a `422` with
  `error.code: "unit_mismatch"`.
- A blood-pressure reading is a panel: `metric: "blood_pressure"` with
  `components: {systolic, diastolic}`. It carries no `value`, and both numbers are required.
- An optional `pulse` is stored as its own measurement row, not as a component: it appears in
  the collection as a separate item and does not come back inside the panel's `components`.
- The components have no routes of their own; reading a component's id is a `404`. The
  collection lists every top-level row — a single-value metric, a panel, and the pulse row
  beside one — so paging `measurements` never returns half a reading.
- `context` takes `posture`, `side` and `fasted`, each only where the metric declares it.
  Sending one it does not take is a `422` naming `context.<name>`.
- Editing a panel accepts `at` and `note` only, since its numbers live on its components, and
  moving the panel's `at` moves its components with it.
- `PATCH` takes `metric`, so a code that names the wrong metric is corrected in place rather
  than superseded by a second reading; a code the vocabulary does not hold never reaches the
  route, since the enum refuses it with `member`. An alias is stored under its canonical code,
  `unit` becomes the new metric's own, and `value` is rounded to the digits that metric keeps, so
  read the answer and not the request, and a stored value the new metric would refuse is a `422`
  naming `value` rather than a number that metric never accepted. `value` is never cleared: a
  patch that sends `null` for it is a `422` naming `value`, because only a panel has no number
  of its own. A stored `posture`, `side` or `fasted` the new metric does not declare is cleared
  with the relabel, so a row is never a shape its own create refuses; a context the request
  sends for it is still a `422` naming `context.<name>`. A metric that is a panel, or that is
  recorded elsewhere, is a `422` naming `metric` with `fields` left `null`: those are rules, not
  the enum. A reading cannot be edited into a panel, and a panel cannot be edited into a
  reading.

### Checking a write

`POST /api/v1/{collection}/validate` answers one question: would this create be accepted, and
what would it write? Every collection a token can write answers it — the sixteen the proposal
list names, plus `proposals` — and each route takes exactly the body, and the `Idempotency-Key`,
that its create takes.

The checks are the create's own: the schema, the registry, the unit and context rules, the
warnings, the panel expansion, the idempotency lookup and the audit row all run, in a
transaction that is rolled back afterwards. The answer is `200` with the row a `201` would have
carried, and no `Location`, because the row a location would name does not exist. Nothing the
create would write is kept: no row, no component, no audit entry, and no key consumed, so the same
`Idempotency-Key` is still free for the real `POST` — and validating twice with one key runs the
create twice rather than replaying a row that was never written. The token's `last_used_at` still
moves, as it does on every request.

A refusal arrives unchanged, because nothing here re-implements a rule: a `422` carries the
create's own `details`, `fields`, `allowed`, `required` and `unknown`, the `422 locked` of a
locked row is the create's, and a body id that is not this account's is the create's `404`.
Validating a blood-pressure panel answers the panel with its components and writes none of them.

Use it instead of a probe. Posting a body to the real route to see whether it is accepted writes
the row; a validate answers the same question and leaves nothing behind. It is also how a client
reads the `warnings` a row would carry — an outlier, a second goal pointing the other way —
before deciding to send it. A validate holds the database write lock for as long as the create
would, so use it to check a body, not as a probe in front of every write.

## Probing

`GET /api/v1/healthz` is anonymous, reads a table and answers `status: "ok"` in the envelope.
A failure is a `503` with `error.code: "service_unavailable"`, which is what a load balancer or
a container health check should see: the process is up and it cannot read its own data. The
container's own check calls this route, so a green container means the database is reachable.
`GET /healthz` outside the prefix is the UI's own probe: it answers `status: "ok"` and the app
version, and touches no data.

`GET /api/v1/health` needs a token and answers the app version, the account's local `today` and
how many rows each domain holds, which is what tells a client whether a domain has been filled
in at all.

## Caching

`/api/v1/docs` and `/api/v1/openapi.json` are the only answers a shared cache may keep
(`Cache-Control: public, max-age=300`), and only when they carry no `Set-Cookie`. Every other
API response is `no-store` and `Vary: Cookie, Authorization`, because it is scoped to one
token, and no response carries an `ETag`. The API answers no CORS header at all: it is not a
cross-origin service. The docs page's own assets come from `/static/`, outside the prefix and
outside this policy.

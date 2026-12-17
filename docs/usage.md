# Usage

healthinfo keeps one household's health history as it was written down: the context a
clinician would ask for, the medication you were put on and the doses you actually took,
the symptoms and lab panels along the way, and the notes that make sense of it later. Every
page reads and writes one account's rows.

This page follows the order a new user meets them: signing in, the dashboard, logging
something, the pages behind the navigation, and the two commands that move data out again.

## Accounts

Accounts are created by the operator, on the command line; there is no self-service
sign-up and no password reset by e-mail. Sign in at `/login/` with a username and password.
*Remember me* is ticked by default; clear it and the session ends when the browser window
closes. Asking for `/login/` while already signed in takes you on to the page you asked
for.

Five wrong passwords for one username from one client address pause that pair for an hour: the
form becomes the app's own `429` lockout page, and even the right password waits. A successful
sign-in clears the count early. [SECURITY.md](../SECURITY.md) has the full rule and how to clear
a pause before it expires.

`/password/` changes your own password. That is the only self-service account action; the
timezone, the units and the name on the dashboard are edited on
[the person page](#the-context-pages) by the account itself.

## The dashboard

`/` is the today view: a greeting, then four cards — doses taken against doses expected, the
last weight, the next dose due, and how many follow-ups are due. Under them:

- **Today's doses** as a checklist grouped morning, afternoon, evening and night, one tap
  per slot to mark it taken or skipped
- **Adherence**, twelve weeks of days coloured by how much of what was expected was logged
- **The next appointments**, the three planned ones that are closest
- **The weight trend**, one line over the recent measurements
- **Recent activity**, the newest few rows across every kind
- **Where the record stands**: one line per domain, with what it holds and a link to it, so an
  empty domain reads as empty instead of being mistaken for "nothing wrong"

A strip at the top appears when a client has written rows that still need a look; it links
to [reviewing client writes](#reviewing-client-writes).

No page asks whether a domain was checked, and no page prints a state word: a list shows the
rows it holds, and an empty one says so. A domain that is not part of the record is turned off
on [settings](#settings-export-and-purge), which keeps every row it holds and takes it out of
the app; recording that a domain is `unknown` or `none` is the API's job, with
`PUT /api/v1/state/{domain}`.

## Logging something

The header is `Today` plus four groups — Entries, Health, Plans and Manage — so a page outside
Today is two taps away, and the group holding the page you are on is marked. Your own name and
the environment are singletons: they live on `/settings`.

`Log something` in the Entries group opens `/quick`: six tiles for a blood-pressure reading, a
dose, a symptom, a check-in, a note and an event, less the tiles of any domain that is turned
off. Logging from the kitchen counter is one
screen and one tap: five of the six return to the dashboard, and the blood-pressure one opens
the reading it just wrote.

- **Blood pressure** is a panel, not a number: two fields for systolic and diastolic, and
  the reading is stored as the panel plus its component rows. The same form logs a single
  metric when it is opened with a metric chosen, and a prefilled timestamp left untouched is
  replaced with "now" rather than saved.
- **A dose** is picked from today's slots and the PRN courses of the day. Marking the same
  slot twice does not log a second dose: a dose is unique per course and scheduled time.
- **A symptom** takes a severity from 0 to 10, and `0` is a reading, not an empty field.
- **A check-in** is six questions answered on a 1-to-5 radio scale — the words are the anchors
  in each question's label, `1` being the low end and `5` the high one.

A value outside the plausible range — a weight of 9 kg — saves and shows a warning. A value
outside the hard range is refused. The same rule holds in the API.

## The record pages

Each kind of row has the same three pages, so learning one of them is learning all of them:

- **The list** — 50 rows a page, newest first, with a source
  badge on each row and a filter for where it came from, plus a filter that can hide the rows
  a correction replaced. "Nothing yet" and "no match for these filters" are different pages,
  and the pager elides instead of printing a hundred numbers.
- **The detail** — every field with its label, and the actions this kind allows.
- **The form and the confirm page** — a new row, an edit, and a delete that asks first.

The record pages are: conditions, injuries, allergies, medications, vaccinations,
practitioners, appointments, events, measurements, symptoms, check-ins and notes, plus goals
and programmes.

Every column header in a list is a link. One click sorts by that column, largest, newest or
latest first, a second click turns the order around; the header in force carries the arrow,
`aria-sort` says which way, and `?sort=` in the address keeps the order through a filter, a
page or a bookmark. The bearer token list, the audit trail and the `All panels` table sort the
same way, and on a phone the headers become a row of buttons above the cards, because the
table drops its header there. Only a column the table shows can be sorted on: any other key is
ignored and the default order stands.

Two rules show up on all of them. A row that belongs to another account is a `404`, never a
`403`, because the lookup is scoped to you before it is a lookup. And a delete that would
orphan something is refused with a message and the row survives: a course that still has
doses, or a claim a later entry corrects, stays until what points at it is dealt with first.

A row a later row replaced wears a **Corrected** badge in its list, and its own page adds the
moment it stopped being current under **Valid until**. It keeps its values and stays readable;
it just stops being counted anywhere, since only the current row is the record. It has no
**Edit** link, because a row that was replaced is history. Deleting the row that replaced it
undoes the correction: the older row is current again. The list shows it by default, and the
**Corrected** filter on the list hides those rows when you only want what is current; the
badge itself stays wherever a row is shown.

## The context pages

`/context/person` is the account itself: name, birth date and how precise it is, sex at
birth, gender, height, units, locale, and the **timezone** every page and every derived
schedule counts days in. `/context/environment` is the living and training context the
dashboard reads — country, region, urban or not, the equipment you have, work, tobacco,
alcohol, notes. **Tobacco amount** and **Alcohol units** are free text, and their hint asks
for the period with the number — `8 units a week` — because neither field implies one, and
the context carries no date of its own.

Goals have their own list at `/context/goals`: a metric, a direction, a target and an
optional review date. A goal whose metric is recorded elsewhere, or a second active goal
pointing the other way, is saved with a warning rather than refused.

Programmes have their own list at `/programs`, newest added first: name, phase, started and
sessions a week. Each row opens its detail page, which carries the dates, deload, progression
and the workout types. `/context/program` was the single current programme page and now
permanently redirects, so an old bookmark still lands: a link carrying `?id=` lands on that
programme's page, and any other `/context/program` URL lands on the list. Only a `GET` or
`HEAD` is redirected, and any other method answers `405`, so a stale open form cannot submit
into nothing.

## Medication and adherence

A course carries the schedule builder, not a list of doses. Five shapes:

| Kind | What it means | Fields |
| --- | --- | --- |
| `daily` | every day | — |
| `interval` | every N days | `every_days` |
| `weekly` | on chosen weekdays | `days_of_week` (ISO 1–7) |
| `cycle` | N days on, M days off | `on_days`, `off_days` |
| `prn` | as needed | `max_per_day` |

Each course also has the times of day a dose is expected; a course with none gets noon.
Everything else is derived: `/regimen` lists every course the owner has not dismissed with its
schedule in words and how many doses it has, and the dashboard checklist and the adherence
heatmap come from the same function, so the pages and `/api/v1/expected-doses` cannot disagree.
A refuted course keeps its page on `/medications`, which is where a wrong dismissal is undone.

The course page lists the ten newest doses it logged, newest first, and each row opens that
dose's own page: status, when it was taken, the scheduled time it answers, the amount and the
reason, with Edit and Delete beside them. Edit writes the same four fields `PATCH
/api/v1/doses/{id}` writes: status, when, amount and reason. Delete asks for confirmation like
every other record and lands back on the course. A dose a correction dated out cannot be edited,
and it cannot be deleted either: the correction names it. Deleting the correction is the undo —
the dose it replaced is current again, and the pair stays in the audit log.

Changing the strength or the schedule of a course that is already running asks for the date
of the change and forks the course in two: the old one stops the day before, both keep their
own doses, and the pair is written in one transaction. Two courses of the same substance may
not cover the same day, and a dose is unique per course and scheduled time.

Adherence counts a day by what was expected of it. A day with no dose logged is `unlogged`,
not `missed`: without that distinction, a holiday would read as non-compliance.

## Labs

A lab panel is every row that shares a panel name and a collection time, so "the lipids from
March" is one page however many analytes it holds.

`/labs/new` is one form with a header and twelve analyte rows, prefilled from the most recent
panel with the same name — name, unit and reference bounds come along, so a repeat panel is
mostly typing numbers. The analyte field offers the names a report prints and takes any other
name as it is typed. A prefilled row left untouched is ignored; a form with no changed row
is refused rather than saving twelve empty analytes.

`/labs/import` takes a table pasted from a spreadsheet or a report export, comma, semicolon or
tab separated: a header line, then one row per result. A column it does not know is ignored.
A panel and a lab can be supplied once for a table that has no such column; every row needs a
panel, from the table or from that field. The paste is
parsed and previewed first, each row marked new or already saved, and written only when
confirmed — every row or none, because one bad line refuses the whole paste and names the line,
and the confirm writes the paste it previewed rather than whatever is in the box by then.
Pasting the same table again adds nothing: a row is keyed on its printed name, its number or
word, its unit and its time, so a second paste of an unchanged export lands on the rows the
first one wrote. A row the account already holds counts as saved even when the export spells
its name or its unit another way, because the folded names and units are what get compared.

`/labs` is tests, not dates: one block per clinical group, one row per test, showing its newest
value, the reference interval that came with that value, when it was collected and how many
values exist. The check-up measurements have groups of their own — `Audiometry` for the audiogram's
pure-tone averages and `Spirometry` for the spirometry — and a test the groups do not name
lands under `Other` rather than vanishing. Below the groups, `All panels` is the raw list, one
row per collection time, drawn quieter than the groups — a tinted, dashed card with a small
muted label — so it reads as the paperwork behind the series rather than one more test. Every
block is a disclosure that starts shut, and a printed page expands them all so nothing folded
goes unread on paper.

`/labs/analytes/<code>` is one test's whole history, newest first, with a trend per unit the
test was reported in — two charts where a lab changed unit, never one line that jumps. This is
the page that survives ten years and several labs: `P-ALAT`, `S-ALAT` and `P—ALAT` are one test
with one series, because the printed name folds to a code and plasma and serum fold to one
family. Urine albumin and serum albumin stay two tests, and so do blood-gas potassium and serum
potassium. Each row keeps the reference interval its own report printed, so an old value stays
outside the bounds it was measured against after the lab moved them; a row outside them is
marked `*`. A censored result prints its mark, `>90` rather than `90`, and the row form has a
mark beside the number for exactly that, so a bound can be entered without the API. Numbers are written the
way the selected language writes them, so a Swedish page shows `0,45` and a reference `<1,1`.

A panel page lists each analyte with its unit, its reference range and whether the value falls
outside it, and each analyte links to its history. Editing a result's panel metadata edits the
panel: the lab name and the fasting flag are copied onto every row that shares that panel and
that collection time, in one transaction, so a header cannot disagree with the rows under it. A
value stored as text is never flagged as out of range.

## Memory

`/memory` is what was learned, kept apart from what was measured: an entry has a kind, a
subject, a statement, when it was observed and a status. An entry can be pinned to the top,
locked so it cannot change, and given a follow-up date.

Two actions look similar and are not:

- **Edit** changes the wording, the tags, the pin and the follow-up. It cannot change the
  claim into a different claim.
- **Correct** forks a new entry that supersedes the old one: the new row points at the claim
  it corrects, and the old row is dated out of the current picture. Both stay readable, in
  one transaction. A correction observed *before* the claim it corrects is refused, and a
  locked entry refuses edit, correction and deletion alike.

Deleting a claim that a later entry corrects is refused: the page says a newer entry corrects
it, and the API answers `409` with `error.code: "has_corrections"`. Deal with the correction
first: deleting the correction brings the claim back, active and current again, which is how a
correction made by mistake is undone.

### Reviewing client writes

Rows a token wrote arrive `unconfirmed`, and so does a row a token edited: a confirmation the owner
gave does not survive a rewrite it did not see. A rewrite is a change: a write that sends back the
values the row already holds, padding and all, leaves the row where it was. A dismissal does survive
an edit, so fixing a typo on a refuted row leaves it refuted. The edit is not silent either: an
edited dismissal comes back to that list marked as edited after the dismissal, so the owner sees the
new wording beside the answer they gave the old one. Saving that row's own edit form records the
answer again, so the mark clears once the owner has looked at it. `/memory/review` lists the ones
that need a person — unconfirmed allergies, conditions, injuries, courses and vaccinations, whether
a client created them or changed them — each with confirm and dismiss. Dismissing marks the row
refuted and keeps it. The `Verified` field on any of those five edit forms sets the same value, so a
wrong dismissal is undone by editing the row back to `confirmed`; confirming in the queue runs the
row's own validation, so a course that would then overlap another course of the same substance stays
dismissed and says why. A refuted course stops filling checklist slots and comes off the as-needed
picker on the log-a-dose page, and its logged doses leave `/health` and the dashboard's recent
activity; a refuted row of any of the five leaves its domain's count, and a domain that was never
answered whose every row is refuted is asked again. Under that, the newest few rows of the other
kinds are listed read-only, so a glance is enough to notice something odd without turning the page
into a queue.

### Proposed retractions

A token can delete, and a delete keeps what it removed: every collection of a record answers
`DELETE` and writes the row's own columns to the audit first, which is the one copy a wrong
delete leaves. A client that would rather ask proposes instead. `/proposals` is that queue — the
collection, the row as the list pages name it, who asked, and the reason in its own words. Each
row carries two buttons. **Delete the record** runs the same delete as the row's own page, so
everything that refuses a delete there refuses it here: a row a correction replaces says a
correction replaces it, and a row another row refers to says so. Either way the proposal stays
pending and nothing is deleted. **Dismiss** answers no and keeps the row. A row deleted by hand
before the click ends the proposal as dismissed, with a message saying the row was already gone.

Nothing applies itself and nothing expires: a proposal waits until the owner answers it. One
open proposal per row is all the queue holds, so a client asking twice is told about the first
ask rather than filling the page. A decided proposal frees the row for the next ask.

### Promoting a symptom

A symptom's page offers two buttons that carry it into the record: into an **injury**
(prefilled with the onset date, the area and the side) or into a **condition** (prefilled with
the name and the note). The symptom is left untouched, so the log still says what was felt.

## Timeline and search

`/timeline` is the hundred newest log rows across every kind, for the question "what happened
around then". `/search` is free text over a fixed set of fields — the text of a note, a name,
a substance — ten hits per kind with a link for more, and paging by kind and offset. Codes,
JSON fields and numbers are not searched.

## API tokens

`/tokens` issues the bearer tokens the API accepts. A token needs a name that is unique among
the active ones, and optionally an expiry: leave it empty and the token does not expire, or
pick a time in the future, up to ten years ahead. The secret is shown
once, in that one response: store it where it is needed, because only its first twelve
characters and a SHA-256 digest are kept. The page lists each token with its prefix, creation
date, expiry, last use and status.

Revoking a token stops it on the next request. A revoked or expired token can then be
deleted; a live one cannot. A token carries no scopes: it can write everything the API
exposes for its account.

## Settings, export and purge

`/settings` is the summary of the account — name, timezone, units, how many tokens are active,
the app version — and links to everything else: the person, the environment, the password,
tokens, the review queue, the audit trail, search, export and purge.

It is also the one page that writes: **Domains** turns each of the thirteen answerable domains
on or off, one tap per domain, with no save button. A domain that is off keeps every row it
holds. The app stops offering it — its row in the header group, its tile on `/quick`, its line
and its cards on the dashboard, so no dose count, weight chart or appointment for it is left
behind — and a client reading `GET /api/v1/summary` sees `enabled: false` for it and no longer
finds it in `missing`. The collection still lists and accepts rows, so a write that
arrives while a domain is off is kept and comes back when the domain does. Deleting all health
data resets every switch to on.

`/export` streams a zip with one `healthinfo-export.json` written from a single snapshot of
the database. It leaves out API tokens and the audit trail, so the copy a delete keeps of a row
travels in a [backup](backup-and-recovery.md), not in an export.

`/purge` empties the account: the record, the memories, the goals, the doses and the
proposals waiting for an answer. It asks you to type `purge` first, and it leaves the account,
its tokens and the audit trail in place, so the purge itself remains visible afterwards. One
part of the trail goes with the records: the rows a delete kept a copy of, because that copy is
the record. Those copies go too, so a deleted row cannot be brought back afterwards. There is
no undo: take an export first, or a [backup](backup-and-recovery.md).

The audit trail at `/audit` counts changes by kind, 100 rows a page. It records what happened
and when, and a delete is the one action that also keeps the row it removed — every column of
it, so a delete made by mistake can be written back by hand. No other action stores a value.
The copy is that one row, and a blood-pressure panel's copy goes on to hold its components,
because deleting the panel takes their readings with it. A course's doses are not restated: they
have a page of their own.

## Language and appearance

The account menu's language selector switches the interface between English and Swedish. The
choice is a cookie, so it follows the browser and not the account; `Accept-Language` is
ignored, which makes a first visit English. The admin and the JSON API stay English either
way, and table dates stay ISO whatever the copy says.

The sun and moon button pins light or dark for this browser. The system theme is the default,
and the pin is applied before the first paint, so no page flashes the wrong palette.
Printing drops the navigation, forces the light palette and expands folded sections.

## From a token

Everything the pages show is also behind `/api/v1`: the same rows, scoped to the token's
account, in one envelope. The [API](api.md) page covers the envelope, the parameters and the
write rules; the generated reference is served by the app itself at `/api/v1/docs`.
Automation that logs a reading should read `GET /api/v1/metrics` first: it is the vocabulary
of codes, units, ranges and contexts the write endpoints accept. `GET /api/v1/vocabulary` is
the same service for every other field that takes one of a fixed set of values.

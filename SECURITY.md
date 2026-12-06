# Security policy

## Reporting a vulnerability

Report vulnerabilities privately through GitHub advisory reporting:

<https://github.com/MartinWa/health-info/security/advisories/new>

Do not open a public issue for a security problem. Include the affected version,
the impact and a minimal reproduction. Reports are acknowledged within 7 days;
fixes are coordinated privately and the advisory is published after disclosure.

## Data isolation

Each account's data is only returned to that account by the UI and by `/api/v1`. There
is no admin data API and no health model in Django admin: the admin holds accounts and
API-token metadata only. A superuser can reset a password, read the database file and
read its backups, so the operator is trusted. There is no encryption at rest and no
client-side encryption.

API tokens are digest hashes (`sha256`, prefix lookup then `compare_digest`); the secret
is shown once and never stored or logged. A token carries no scopes: it can write every
resource the API exposes for its account. Another account's id answers `404`, never
`403`, and error messages never echo a value, dose, substance or note. `/api/v1/docs`
and `/api/v1/openapi.json` are public: the contract describes the shapes, never the
data, and every call still needs a token. Requests over 64 KiB on `/api/v1` are
rejected; there is no per-token rate limit, so `429` there comes from the proxy.

Sessions are `__Host-health_info_session` (`Secure`, `HttpOnly`, `SameSite=Lax`), and an
unticked "remember me" ends the session with the browser window instead of keeping it
for the default two weeks. Sign-in is limited by
[django-axes](https://django-axes.readthedocs.io/): five wrong passwords for one username
from one client address pause that pair for an hour, a paused attempt is answered with
`429` and the app's own lockout page rather than the form, and a successful sign-in clears
the count early. The name is counted the way Django matches it — trimmed and lowercased —
so `alice`, `Alice` and `aLiCe` share one count instead of getting five tries each. The
record is a database row, so it is shared by every worker, survives a restart and is not
lost when the container is replaced; the password is masked before anything is written, and
so is the `next` return URL, which can carry a search page's query. The counter keys on
the client address the proxy forwards as well as the username: behind
`compose.proxy-network.yaml` `REMOTE_ADDR` is the proxy for every visitor, so counting it
alone would let one stranger's failures pause the owner's sign-in. The app believes
`X-Forwarded-For` from one peer only — the address named in `HEALTH_INFO_TRUSTED_PROXY` —
and its server deletes that header from every other client, so a caller that reaches the
port directly cannot choose the address it is counted against. `HEALTH_INFO_TRUST_PROXY`
without that address refuses to start instead of trusting everyone. Two things outside the
app still have to hold: the named address has to be the proxy, because the app cannot tell
two machines behind one address apart, and the proxy has to append or replace
`X-Forwarded-For` rather than pass the client's own value through. Nothing here can verify
what the proxy wrote — a proxy that forwards an unmodified header hands the client the
choice of address. Every refused sign-in and every pause is a line on the `axes` logger in
the container log. The proxy's rate zones remain the second, independent limit. To clear a
pause before it expires, see [Self-hosting](#self-hosting).

## Personal data

Health records are personal data and this repository is public, so it must contain none
of them:

- no real measurements, doses, notes, dates or account data
- no real names, accounts, e-mail addresses, tokens or token hashes
- no real hostnames, volume paths, usernames, groups or UIDs
- no database, backup, CSV or `.env` files

Fixtures, screenshots, examples and documentation are wholly synthetic; redacting real
data is not sufficient. `.gitignore` excludes `*.csv`, `*.sqlite3`, `.data/` and
`planning/`, so a commit that carries one of them got there past the ignore rules and
is worth reporting. CI fails if such a file or a secret is tracked
(`python tools/check_no_private_data.py`). The same script with `--untracked` runs
those name and content checks over the files git would add, so a stray export is caught
before it is committed; ignored paths stay outside that scan.

## Self-hosting

Run the app behind a TLS reverse proxy; it publishes no ports. Set
`HEALTH_INFO_SECRET_KEY` and `HEALTH_INFO_ALLOWED_HOSTS`, name that proxy's address in
`HEALTH_INFO_TRUSTED_PROXY` with `HEALTH_INFO_TRUST_PROXY=true`, and keep the SQLite
database and its backups private: `HEALTH_INFO_DATA_DIR` decides where the file lives,
`.data/` by default, and that directory is the thing to protect. Mark a token you no longer
need as revoked instead of leaving it live. [Deployment](docs/deployment.md) says how to run it
as a container, and [backup and recovery](docs/backup-and-recovery.md) how to back up and
restore.

A sign-in pause lifts on its own after an hour. To lift one now, name the affected account
in lower case: that is the form the attempt row stores, so a mixed-case name matches
nothing. The service is `app` under `compose.yaml` and `web` under
`compose.development.yaml`:

```sh
docker compose exec app python manage.py axes_reset_username alice
```

The same command with no argument clears every account, and `axes_list_attempts` shows
who is paused. The rows are in the database with the rest of the installation, so a
backup carries them.

# Catalog Manager

Web UI for cataloging Project Gutenberg books: the record, authors, subjects, categories, languages, LoC classes and MARC fields. Edits are validated server-side, then applied to Postgres; every applied edit also writes its SQL to a `public.changelog` row, a history that is never replayed.

## Requirements

- Python 3.12 or newer.
- PostgreSQL with the Project Gutenberg catalog tables that `libgutenberg` expects.
- An existing catalog database and a role allowed to read and write it.
- A reverse proxy for anything other than local development.

The app keeps Django's auth/session/admin tables in the same Postgres server as the catalog, but in their own schema (default `django`). The two never mix.

## Configuration

Copy `catalog/settings/local_settings.example.py` to `catalog/settings/local_settings.py` (gitignored) and edit it. It is loaded after `common.py`, so every value there overrides the defaults.

The example file documents every security setting and links to the matching Django documentation page. The most important deployment settings are:

| Setting | What it does |
| --- | --- |
| `SECRET_KEY` | Signing key; required when `DEBUG` is off. |
| `DEBUG` | Must be `False` in production. |
| `ALLOWED_HOSTS` | Host names Django may serve. |
| `CSRF_TRUSTED_ORIGINS` | HTTPS origins trusted for forms. |
| `DATABASES` | Catalog and auth database. |
| `AUTH_SCHEMA` | Schema for Django's own tables (default `django`). |
| `DEFAULT_FROM_EMAIL` | Sender for password-set links. |
| `JOBQUEUE_API_TOKEN` | Shared token for the job queue API; empty disables it. |

See `catalog/settings/local_settings.example.py` for the full list, dummy database values, and documentation links.

## Install and first run

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt   # or requirements.lock
cp catalog/settings/local_settings.example.py catalog/settings/local_settings.py
# edit local_settings.py; set DEBUG = True for local development
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py collectstatic --noinput
.venv/bin/python manage.py runserver 127.0.0.1:8000
```

`migrate` creates Django's tables and the `cataloguer` gate group, and adds existing superusers to it. Every new superuser joins the group on save, so `createsuperuser` needs no extra step. Add each other cataloger to that group through the Django admin; new accounts are created without a password and receive a one-time emailed link to choose their own. An admin action re-sends the link later. If email is not configured, the admin gets the link to pass along by hand.

Django creates the auth schema automatically on first connect when the database role has `CREATE` rights. If it does not, create it once with a privileged account and migrate again:

```sql
CREATE SCHEMA IF NOT EXISTS django;
```

Keep the schema name in `AUTH_SCHEMA`; it must match the `search_path` in `DATABASES`.

## Code layout

- `catalog/catalog.py` — read/search layer over the libgutenberg models.
- `catalog/clean.py` — forms and shared validation helpers.
- `catalog/changes.py` — applies one edit and records its changelog row.
- `catalog/ops/helpers.py` — the `Op` registry plus common edit helpers and factories.
- `catalog/ops/books.py` — the book record, book links and book-author links.
- `catalog/ops/authors.py` — authors and aliases.
- `catalog/ops/attributes.py` — MARC 21 attribute fields.
- `catalog/ops/entities.py` — subjects, categories, languages and LoC classes.
- `catalog/changelog.py` — builds the SQL recorded for each applied edit.
- `catalog/jobs/` — the job table and the job queue API.
- `examples/` — deployment and worker examples:
  - `catalog_manager.service` — systemd unit
  - `apache-catalog_manager.conf` — Apache reverse proxy
  - `gitpull_example.py` — queue worker that claims jobs and runs gitpull

## Job queue (gitpull)

Catalog Manager stores jobs in Postgres and exposes an API. A worker on the
PGLAF system pulls a job, runs `gitpull.py` on its own host, and reports the
result. Catalog Manager never runs gitpull.

The queue is the `jobs_job` table in the Django schema.

### Setup

```bash
.venv/bin/python manage.py migrate
```

### Add a job

Set `JOBQUEUE_API_TOKEN` in `catalog/settings/local_settings.py`. An empty token
turns the API off.

```bash
curl -X POST https://catalog.example.org/api/jobs/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"kind":"gitpull","payload":{"ebook":12345,"target_root":"/var/lib/pg/gitpull"},"requested_by":"dopull"}'
```

`payload` is stored as JSONB and can be any JSON object. The gitpull example
uses `ebook` and `target_root`. Another job can use different fields:

```bash
curl -X POST https://catalog.example.org/api/jobs/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"kind":"metadata","payload":{"book":123}}'
```

`idempotency_key` is optional. If omitted, it is derived from `kind` and
`payload`.

`target_root` is a path on the worker host. The gitpull worker reads it from
the payload.

A new job returns `201`. A job that is already queued or running returns `200`
with the same job.

### Pull a job

```bash
curl -X POST https://catalog.example.org/api/jobs/claim/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"worker": "pglaf-host-1", "kind": "gitpull"}'
```

It returns the next queued job, or `{"job": null}`. A worker can send `kind`
to pull only jobs it handles.

### Report the result

```bash
curl -X POST https://catalog.example.org/api/jobs/17/complete/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"result": "pulled 12345"}'
```

Use `/fail/` instead of `/complete/` and send `error` instead of `result`.

A claimed job is leased for `JOBQUEUE_LEASE_SECONDS`. If the worker does not
report in time, it can be claimed again.

### Read jobs

```bash
curl -H "Authorization: Bearer <token>" \
  https://catalog.example.org/api/jobs/?id=17
```

`GET /api/jobs/` also accepts `state` and `limit`. The Django admin has a
read-only Job queue page.

### Behavior

- One active job is allowed per kind and idempotency key.
- Claim, complete, and fail are conditional updates.
- A failed job returns to `queued` until `max_attempts` is reached.

`examples/gitpull_example.py` shows both sides. Use `--enqueue` to add a job.
Run it without that flag to claim a job and run gitpull.

## Tests

```bash
.venv/bin/python manage.py test
```

The Django test command defaults to `catalog.settings.test`: Django's auth
tables use in-memory SQLite, email is captured in memory, and a fixture
(`catalog/fixtures/cataloger.json`) supplies a cataloger account. The catalog
database and a running Postgres are not needed.

## Deploy

1. **Install** the locked requirements into a virtualenv:

   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.lock
   ```

2. **Configure** `catalog/settings/local_settings.py` from the example. Production needs these values pinned: `SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` and the database password. Keep the file readable only by the service account.

3. **Prepare the database.** Confirm the catalog tables exist and the app role can read and write them. Create the auth schema if the role lacks `CREATE`, then run:

   ```bash
   .venv/bin/python manage.py migrate
   .venv/bin/python manage.py createsuperuser
   .venv/bin/python manage.py collectstatic --noinput
   ```

4. **Check the deployment** before switching traffic:

   ```bash
   .venv/bin/python manage.py check --deploy
   ```

   With `DEBUG = False`, the app refuses to start on the built-in development key. Secure cookies are on by default; `SECURE_COOKIES = True` pins them. Enable `SSL_REDIRECT = True` only after the proxy sends `X-Forwarded-Proto`, or HTTPS requests will loop.

5. **Run the service.** `examples/catalog_manager.service` is a starting point: it expects the app in `/var/lib/catalog_manager`, a configured `catalog/settings/local_settings.py`, and gunicorn on `127.0.0.1:8000`. Adjust `User`, paths and workers for the host.

6. **Put it behind a reverse proxy.** `examples/apache-catalog_manager.conf` is an Apache example. The proxy should terminate TLS, preserve the public `Host`, and send `X-Forwarded-Proto`, `X-Real-IP` and `X-Forwarded-For`. Set `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` to the public names, and keep `CATALOG_TRUSTED_PROXIES` limited to the proxy addresses that may supply `X-Real-IP`.

7. **Email.** Configure the `EMAIL_*` settings so password-set links go out. Without email, the admin still gets each link to send by hand. Links are single-use and expire after `RESET_TIMEOUT` seconds (two hours by default).

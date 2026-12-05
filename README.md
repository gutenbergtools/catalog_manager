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
- `catalog/jobs/` — the job queue API.
- `examples/` — deployment and job queue examples:
  - `catalog_manager.service` — systemd unit
  - `apache-catalog_manager.conf` — Apache reverse proxy
  - `gitpull_producer.py` — adds a gitpull job over HTTPS
  - `gitpull_post_receive.sh` — Git hook that adds a job on each push to a book's `main` branch
  - `gitpull_worker.py` — waits for gitpull jobs and runs them on ibiblio

## Job queue (gitpull)

Catalog Manager stores jobs in Postgres with
[Procrastinate](https://procrastinate.readthedocs.io/). A producer adds a job
over HTTPS, for example from the PGLAF system. A worker on ibiblio connects to
the same database, waits for gitpull jobs, and runs them.

The queue is the `procrastinate_jobs` table in the Django schema. `manage.py
migrate` creates it.

### Add a job

Set `JOBQUEUE_API_TOKEN` in `catalog/settings/local_settings.py`. An empty token
turns the API off.

```bash
curl -X POST https://catalog.example.org/api/jobs/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"kind":"gitpull","payload":{"ebook":12345}}'
```

The API returns the new job:

```json
{"id": 17, "kind": "gitpull", "payload": {"ebook": 12345}}
```

`payload` can be any JSON object. A job for an existing book only needs the
ebook number. The worker works out where the files go on ibiblio.

A new book also needs its catalog metadata. That is the JSON file the Workflow
writes for the book. Put the contents of that file in `metadata`. Here `{}`
stands for the whole file:

```json
{"kind": "gitpull", "payload": {"ebook": 12345, "metadata": {}}}
```

The worker writes it to `$PRIVATE/logs/json/<ebook number>.json`, where the
catalog update reads it.

`kind` is the name of the job and of its queue. A worker only takes the kinds
it knows how to run, so a new kind needs its own worker:

```bash
curl -X POST https://catalog.example.org/api/jobs/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"kind":"metadata","payload":{"book":123}}'
```

### Run a worker

`examples/gitpull_worker.py` takes the place of the cron job that ran
`puller.py`. Put it on ibiblio, in the folder that has `gitpull.py`, then:

```bash
pip install procrastinate
export JOBQUEUE_DATABASE_URL="postgresql://user:password@127.0.0.1:5432/gutenberg"
python gitpull_worker.py
```

It uses the same `PUBLIC`, `PRIVATE` and `UPSTREAM_REPO_DIR` variables as
`puller.py`. For each job it pulls the ebook into `$PUBLIC/files/<ebook number>`,
creating that folder if it is missing. If the job has `metadata`, it writes
that file to `$PRIVATE/logs/json/<ebook number>.json`. It then creates the
trigger file in `$PRIVATE/logs/dopush` that starts the catalog update.

The worker runs one job at a time. A job that fails is tried once more, then
marked `failed`. If the worker is killed while a job runs, the job goes back in
the queue and runs again. The worker checks for this every ten minutes.

The worker signs in with its own database role. That role needs to read and
write the job tables in the Django schema. If Catalog Manager does not use the
default `django` schema, set the same `DB_SCHEMA` for the worker.

Run the worker under systemd so it starts on boot and restarts after a crash.

### Add a job without curl

`examples/gitpull_producer.py` makes the same request as the curl call above:

```bash
export JOBQUEUE_API_URL="https://catalog.example.org"
export JOBQUEUE_API_TOKEN="<token>"
python gitpull_producer.py --ebook 12345
```

The producer also looks in `PUSHDIR`, which is `/home/push` unless you set it,
for the Workflow's trigger file for the ebook. If `<ebook number>.json` is
there, it sends the contents as `metadata`. It also sends the addresses in the
file's `NOTIFY` field as `notify`. If there is only a `<ebook number>.txt`
file, it sends the name of the user who owns that file as `notify` instead.

When a job has addresses in `notify`, the worker emails them with the result
after the job's last attempt. Set `EMAIL_FROM` on ibiblio to choose the
address those emails come from.

### Call the producer from a git hook

`examples/gitpull_post_receive.sh` is a Git `post-receive` hook. Installed on
the Git server, it adds a job for a book each time its `main` branch changes.
A push then updates the files on ibiblio without anyone adding a job by hand.

The hook carries only the ebook number. If the Git server can also read the
Workflow's `PUSHDIR` folder, a new book gets its metadata this way too.
Otherwise the Workflow still has to add the job for a new book.

### Look at the jobs

Query the table:

```sql
SELECT id, status, attempts, args FROM django.procrastinate_jobs ORDER BY id DESC LIMIT 20;
```

A job is `todo` while it waits, `doing` while it runs, then `succeeded` or
`failed`. The Django admin also lists the jobs. The worker adds one
`retry_stalled_jobs` job every ten minutes, so the table grows by about 150 rows
a day.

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

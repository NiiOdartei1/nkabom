# PostgreSQL database setup

PostgreSQL is required for development, testing, staging, and production.
The application has no file-database fallback. Set `DATABASE_URL` in every
environment; Railway's PostgreSQL service URL is read from that variable.

## Local development

Copy `.env.example` to `.env`, set a strong local `SECRET_KEY`, and configure
the local PostgreSQL connection. Never copy a production database URL into
local development or test configuration.

Start the local PostgreSQL service:

```powershell
docker compose up -d db
```

Initialize or advance the local schema:

```powershell
flask --app app:create_app db-init
```

`db-init` applies the existing Alembic history to its current head, creates any
registered model tables not yet represented in that history, and verifies the
schema. Repeated runs preserve existing tables and records.
It creates no sample application data. If configured, SuperAdmin bootstrap
uses `NKABOM_BOOTSTRAP_ADMIN_NAME`, `NKABOM_BOOTSTRAP_ADMIN_EMAIL`, and
`NKABOM_BOOTSTRAP_ADMIN_PASSWORD`. Production initialization fails if no active
SuperAdmin exists and these values are missing. Existing administrators are
never promoted, overwritten, or deleted by bootstrap.

## URLs and credentials

`DATABASE_URL` must be a valid PostgreSQL URL. Standard Railway
`postgresql://` and legacy `postgres://` URLs are normalized to use
`postgresql+psycopg://`. PostgreSQL query parameters such as TLS settings are
preserved. The psycopg driver is installed from the project requirements.

Do not print, log, commit, or paste database URLs or credentials. Keep `.env`
ignored by Git and use a secret manager for staging and production.

## Fresh databases versus existing data

- For normal initial setup and later deployments, use `db-init`.
- Railway runs `db-init` as a pre-deploy command, and the Docker image runs it
  again before Gunicorn. Either failure prevents the application from starting.
- PostgreSQL advisory locking serializes overlapping initialization attempts
  across replicas; the command reports dialect, migration head, and schema
  verification without logging credentials.
- `db-init-fresh` is only a guarded fresh-database operation. It refuses a
  database that already has tables and uses the same migration path.
- Never drop tables, reset a database, or use a fresh-database command against
  an existing database. Back up and review any manual recovery before running
  schema commands.

Check an existing schema without changing it:

```powershell
flask --app app:create_app db-verify
```
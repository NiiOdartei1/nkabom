# Docker deployment

The repository includes a Dockerfile and Railway deployment configuration.
The Dockerfile installs production dependencies and starts Gunicorn on
Railway's `PORT`, defaulting to `8080` to match the current Railway service
networking configuration. The image runs `flask --app wsgi:app db-init` before
Gunicorn; shell `&&` prevents Gunicorn from starting if initialization fails.
Railway also declares `db-init` as a pre-deploy command so failures stop the
release before replicas start. Startup initialization is repeatable and uses a
PostgreSQL advisory lock to serialize concurrent replicas.

## Railway

Follow [NKABOM_RAILWAY_DEPLOYMENT.md](../NKABOM_RAILWAY_DEPLOYMENT.md) for the
complete setup procedure. Railway detects the root `railway.toml`, builds with
the Dockerfile, and checks `GET /health`.

Required production variables:

- `DATABASE_URL`: PostgreSQL connection URL.
- `SECRET_KEY`: strong random value of at least 32 characters.
- `PORT`: `8080`, matching the service's public networking target. The Docker
  image still honors a platform-provided `PORT`.
- `PUBLIC_BASE_URL`: `https://nkabom-production.up.railway.app` for the
  currently configured generated domain. Railway's `RAILWAY_PUBLIC_DOMAIN`
  is detected automatically when this is unset.
- `FLASK_ENV=production`.

All environments require a PostgreSQL `DATABASE_URL`; local development uses
the same configuration rule. Never use a SQLite URL or copy production
credentials into a local `.env`.

To create the initial SuperAdmin without a manual shell command, set all three
of these optional variables in the Railway service's Variables settings before
its first deployment:

- `ADMIN_BOOTSTRAP_EMAIL`
- `ADMIN_BOOTSTRAP_FULL_NAME`
- `ADMIN_BOOTSTRAP_PASSWORD`

Railway's existing `db-init` initialization creates an active SuperAdmin when
the configured email has no administrator account. The bootstrap is repeatable:
an existing active SuperAdmin is left unchanged, and its password is never
reset from the environment. A partial configuration, an inactive account, or
an account without SuperAdmin status fails initialization. After the account
has been created successfully, remove all three bootstrap variables from
Railway. If none are set, initialization logs that the bootstrap is skipped
and continues without creating an administrator. Sign in at `/admin/login`
with the configured email and password.

Railway does not provision PostgreSQL for the app automatically. Add a
PostgreSQL service in the same project and reference its `DATABASE_URL`
variable from the app service. Railway generates the app's private hostname
(`nkabom.railway.internal`) for service-to-service traffic; the app listens
on port `8080` on that network as well.

Railway's `preDeployCommand` runs `flask --app wsgi:app db-init` before the
release starts. The Docker image runs it again before Gunicorn, so startup
remains fail-closed even if the pre-deploy hook is not invoked. Both calls
apply migrations, create any remaining registered model tables, and verify
the same schema. A PostgreSQL advisory lock serializes overlapping replica
startup. The command is safe to repeat and does not drop existing tables or
data. Logs report the PostgreSQL dialect, connection status, migration head,
and schema verification without printing credentials.

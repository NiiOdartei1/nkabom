# Nkabom Railway Deployment

This guide prepares the repository for deployment on Railway. It does not
create Railway resources or databases.

## 1. Create the Railway project

1. Create a new Railway project.
2. Add this GitHub repository as a service.
3. Railway will use `railway.toml` and build with the root `Dockerfile`.
4. Add a PostgreSQL service to the same project.

The application listens on Railway's `PORT` (configured as `8080` for the
current service) and exposes `GET /health`. The Docker image defaults to the
same port but honors a platform-provided `PORT`. Keep one replica while using
local or Railway volume storage.

## 2. Configure variables

Set the application service variables:

| Variable | Value |
| --- | --- |
| `FLASK_ENV` | `production` |
| `DATABASE_URL` | Reference the PostgreSQL service `DATABASE_URL` |
| `SECRET_KEY` | A generated random value of at least 32 characters |
| `PORT` | `8080`, matching the service's public networking target |
| `PUBLIC_BASE_URL` | `https://nkabom-production.up.railway.app` or custom HTTPS domain |
| `PROFILE_MEDIA_ROOT` | `/data/nkabom` if a volume is attached |
| `EMAIL_DELIVERY_ENABLED` | `false` until SMTP is configured |
| `EMAIL_INFRASTRUCTURE_ENABLED` | `false` until SMTP is configured |

Railway also provides `RAILWAY_PUBLIC_DOMAIN`. The app converts that value to
an HTTPS base URL when `PUBLIC_BASE_URL` is absent.
The app's current private hostname is `nkabom.railway.internal`; services in
the same Railway project can use `http://nkabom.railway.internal:8080` for
private app traffic. Use the PostgreSQL service's own `DATABASE_URL` reference
for database connectivity rather than hard-coding a public database address.

Generate a secret locally:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Do not place the generated secret in source control or copy development values
from `.env.example` into production.

## 3. Add PostgreSQL

Reference Railway PostgreSQL's `DATABASE_URL` in the app service. The app
normalizes native `postgresql://` and legacy `postgres://` URLs for psycopg.
TLS query parameters are preserved.

## 4. Initialize and migrate the database

The pre-deploy command in `railway.toml` runs before a release starts:

```powershell
flask --app wsgi:app db-init
```

It applies Alembic migrations, creates any registered model tables not yet
represented by migrations, and verifies the schema. The Docker image also
runs this command before Gunicorn, so initialization is enforced at container
startup even if Railway does not invoke the pre-deploy hook. Any failure
prevents Gunicorn from starting. PostgreSQL advisory locking serializes
concurrent replica initialization; repeated runs do not drop or overwrite
existing tables or records.

For a read-only verification from a linked Railway environment:

```powershell
railway run flask --app wsgi:app db-verify
```

Do not use `db-init-fresh` for normal deployments or against a database that
already contains tables. For other hosts, run `flask --app wsgi:app db-init`
as a release step before starting Gunicorn.

## 5. Create the first SuperAdmin

Before the first deployment, set these variables in the Railway app service:

- `NKABOM_BOOTSTRAP_ADMIN_NAME`
- `NKABOM_BOOTSTRAP_ADMIN_EMAIL`
- `NKABOM_BOOTSTRAP_ADMIN_PASSWORD` (use a strong, unique secret)

The pre-deploy `db-init` command creates and verifies the initial active
SuperAdmin after migrations. If no active SuperAdmin exists in production and
these values are missing or incomplete, initialization fails and Gunicorn does
not start. Existing administrator records are never promoted or overwritten.
After successful creation, remove the three bootstrap variables. Sign in at
`/admin/login`.

## 6. Configure a public domain

In Railway, generate or attach a public domain for the app service. Set
`PUBLIC_BASE_URL` when using a custom domain. If the generated Railway domain
is used, the app can derive the HTTPS URL from `RAILWAY_PUBLIC_DOMAIN`.

## 7. Optional persistent media

For profile images, feed media and private documents, attach a Railway volume
and mount it at `/data/nkabom`, then set:

```text
PROFILE_MEDIA_ROOT=/data/nkabom
```

Keep the service at one replica while using local volume storage. Use external
object storage for shared or horizontally scaled storage; that provider is not
implemented in this repository.

## 8. Verify deployment

Check:

- `https://<railway-domain>/health` returns HTTP 200 with
  `{"database":"connected","status":"ok"}`;
- `https://nkabom-production.up.railway.app/health` returns HTTP 200;
- Railway logs show Gunicorn binding to port `8080` (or the injected `PORT`);
- HTTPS and secure cookies work;
- profile and feed uploads persist;
- private documents require authorization;
- Railway's pre-deploy `db-init` completed successfully before Gunicorn started;
- `/health` reports the expected PostgreSQL schema and Alembic head.

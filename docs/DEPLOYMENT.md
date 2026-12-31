# Docker deployment

The repository includes a Dockerfile and Railway deployment configuration.
The Dockerfile installs production dependencies and starts Gunicorn on
Railway's `PORT`, defaulting to `8080` to match the current Railway service
networking configuration. Before starting the application, Railway runs the
`db-init` pre-deploy command to apply Alembic migrations, create any missing
registered model tables, and verify the resulting schema.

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

Railway does not provision PostgreSQL for the app automatically. Add a
PostgreSQL service in the same project and reference its `DATABASE_URL`
variable from the app service. Railway generates the app's private hostname
(`nkabom.railway.internal`) for service-to-service traffic; the app listens
on port `8080` on that network as well.

Railway's `preDeployCommand` runs `flask --app wsgi:app db-init` before
starting Gunicorn. The command applies migrations, creates any remaining
registered model tables, and verifies the result. A command failure prevents
the deploy from starting. For other hosts, run the same command as a release
step before Gunicorn. It is safe to repeat and does not drop existing tables
or data.

# Docker deployment

The repository includes a Dockerfile and Railway deployment configuration.
The Dockerfile installs production dependencies and starts Gunicorn on
Railway's dynamically assigned `PORT`, with a local fallback of `8000`.

## Railway

Follow [NKABOM_RAILWAY_DEPLOYMENT.md](../NKABOM_RAILWAY_DEPLOYMENT.md) for the
complete setup procedure. Railway detects the root `railway.toml`, builds with
the Dockerfile, and checks `GET /health`.

Required production variables:

- `DATABASE_URL`: PostgreSQL connection URL.
- `SECRET_KEY`: strong random value of at least 32 characters.
- `PUBLIC_BASE_URL`: optional; Railway's `RAILWAY_PUBLIC_DOMAIN` is detected
  automatically. Set this explicitly for a custom domain.
- `FLASK_ENV=production`.

Railway does not provision PostgreSQL for the app automatically. Add a
PostgreSQL service and reference its `DATABASE_URL` variable.

## Other providers

The Dockerfile is also compatible with providers that assign a runtime `PORT`,
including Koyeb. Provider-specific steps are in
[NKABOM_KOYEB_STAGING_DEPLOYMENT.md](../NKABOM_KOYEB_STAGING_DEPLOYMENT.md).

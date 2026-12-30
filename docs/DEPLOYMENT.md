# Docker deployment

The repository includes a Dockerfile and Railway deployment configuration.
The Dockerfile installs production dependencies and starts Gunicorn on
Railway's `PORT`, defaulting to `8080` to match the current Railway service
networking configuration.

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

Railway does not provision PostgreSQL for the app automatically. Add a
PostgreSQL service in the same project and reference its `DATABASE_URL`
variable from the app service. Railway generates the app's private hostname
(`nkabom.railway.internal`) for service-to-service traffic; the app listens
on port `8080` on that network as well.

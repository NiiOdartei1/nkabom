# Koyeb Docker deployment

Create a Koyeb service from the GitHub repository and select the Dockerfile
builder with the repository root as the build context. The root `Dockerfile`
installs the production requirements and starts the WSGI application with
Gunicorn, binding to Koyeb's `PORT` (default `8000`). Configure the service to
listen on port `8000`.

Set these production environment variables in Koyeb:

- `DATABASE_URL`: a PostgreSQL connection URL.
- `SECRET_KEY`: a strong random value of at least 32 characters.
- `PUBLIC_BASE_URL`: optional when Koyeb provides `KOYEB_PUBLIC_DOMAIN`; set it
  explicitly if using a custom domain.

Koyeb provides `PORT` automatically, and the Dockerfile binds Gunicorn to it.
Koyeb does not provide the database URL automatically; configure `DATABASE_URL`
with your PostgreSQL provider's connection string.

The app validates these values at startup. Do not use the development values
from `.env.example` in production.

For a complete private-staging procedure, see
[NKABOM_STAGING_DEPLOYMENT_GUIDE.md](../NKABOM_STAGING_DEPLOYMENT_GUIDE.md).

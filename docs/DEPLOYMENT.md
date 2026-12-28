# Koyeb Docker deployment

Create a Koyeb service from the GitHub repository and select the Dockerfile
builder with the repository root as the build context. The root `Dockerfile`
installs the production requirements and starts the WSGI application with
Gunicorn, binding to Koyeb's `PORT` (default `8000`). Configure the service to
listen on port `8000`.

Set these production environment variables in Koyeb:

- `DATABASE_URL`: a PostgreSQL connection URL.
- `SECRET_KEY`: a strong random value of at least 32 characters.
- `PUBLIC_BASE_URL`: the app's public HTTPS URL.

The app validates these values at startup. Do not use the development values
from `.env.example` in production.

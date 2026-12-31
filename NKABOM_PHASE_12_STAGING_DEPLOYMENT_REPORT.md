# Nkabom Phase 12 - Staging Deployment Preparation Report

> Historical snapshot: the PostgreSQL-only configuration and deployment flow
> now supersede this report's earlier development database and fresh-init
> recommendations. See `docs/DATABASE.md` and `NKABOM_RAILWAY_DEPLOYMENT.md`.

## Classification

**READY WITH CONDITIONS**

The application has provider-neutral staging instructions, guarded fresh-PostgreSQL initialization, production validation, Docker health support, secure response headers, and private-file cache hardening. Actual PostgreSQL, private staging deployment, HTTPS, persistent storage, and third-party email verification remain unverified and require the real staging environment.

No Alembic migration history was modified. No production database or credentials were used.

## Deployment documentation

Created:

- `NKABOM_STAGING_DEPLOYMENT_GUIDE.md`

Updated:

- `docs/DEPLOYMENT.md`

The guide documents environment variables, fresh PostgreSQL setup, `db-init-fresh`, Gunicorn startup, `/health`, administrator creation, persistent file storage, troubleshooting, and staging acceptance checks.

## Application audit

Verified components:

- Flask application factory registers all models and Blueprints.
- Production configuration requires PostgreSQL, a strong secret, and HTTPS public URL.
- Development configuration remains separate and may use SQLite or PostgreSQL.
- Flask-WTF CSRF remains enabled.
- Production session and remember cookies are secure.
- `/health` checks database connectivity and returns 503 for database failure.
- Gunicorn is the production WSGI process.
- The Dockerfile exposes port 8000 and binds to the host `PORT`.
- Docker health uses `/health`.
- Feed, profile, organization, and application media use server-side authorization.
- Upload types and sizes are server-side validated.
- Private application-document responses use `private, no-store`.

No WebSocket or real-time transport was found.

## Fresh PostgreSQL process

Implemented a PostgreSQL-only CLI command:

```bash
flask --app wsgi:app db-init-fresh
```

It:

- Rejects SQLite and in-memory databases.
- Refuses databases that already contain tables.
- Imports registered models through the application factory.
- Calls `db.create_all()` only for an empty PostgreSQL database.
- Verifies all registered model tables exist.
- Creates no users, organizations, jobs, recommendations, notifications, or sample content.

For existing databases, use the separately reviewed migration process. Do not stamp or rewrite migration history.

## PostgreSQL and staging status

Not performed:

- Live PostgreSQL connection.
- PostgreSQL migration or `db.create_all()` execution.
- PostgreSQL query-plan validation.
- Private staging deployment.
- Persistent volume mount behavior.
- HTTPS certificate/session behavior.
- External SMTP delivery.

Docker and `psql` are unavailable in this execution environment, so no claim is made about real PostgreSQL compatibility.

## Environment configuration

The guide defines required and optional variables for:

- `FLASK_ENV`
- `DATABASE_URL`
- `SECRET_KEY`
- `PUBLIC_BASE_URL`
- `PORT`
- CSRF/session behavior
- SMTP and email verification
- profile, feed, and application upload limits
- `PROFILE_MEDIA_ROOT`
- optional credential encryption

Startup validation rejects:

- Missing PostgreSQL URL.
- Non-PostgreSQL production database URLs.
- Missing/weak/development-like production secret keys.
- Non-HTTPS public base URLs.

## Deployment configuration

Added:

- Docker container `/health` health check.
- Gunicorn stdout/stderr logging.
- Container exposure on port 8000.

Existing Docker deployment remains provider-neutral and is compatible with private hosting or containers that provide PostgreSQL and persistent storage.

Persistent storage must be mounted for `PROFILE_MEDIA_ROOT`. Multiple application replicas cannot share local instance disk without shared storage or a storage protocol implementation.

## Security hardening

Added application security headers:

- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: SAMEORIGIN`
- `Referrer-Policy: strict-origin-when-cross-origin`
- Production `Strict-Transport-Security`

Private application documents now add:

- `Cache-Control: private, no-store`
- `X-Content-Type-Options: nosniff`

Organization images now distinguish public cacheable images from private API media.

## Files changed

- `app/database.py` - guarded `db-init-fresh` PostgreSQL CLI.
- `app/__init__.py` - deployment security response headers.
- `app/applications/routes.py` - private document cache headers.
- `app/companies/routes.py` - public/private organization media cache headers.
- `Dockerfile` - container health check.
- `docs/DEPLOYMENT.md` - links staging guide.
- `tests/test_personalized_dashboard.py` - security header and CLI guard coverage.
- `NKABOM_STAGING_DEPLOYMENT_GUIDE.md`
- `NKABOM_PHASE_12_STAGING_DEPLOYMENT_REPORT.md`

## Automated verification

- Complete suite: **110 tests passed**.
- Python compilation passed.
- `git diff --check` passed.
- Fresh database CLI rejected SQLite with an explicit PostgreSQL-only error.
- Security headers and private response behavior were added and covered where testable.
- Critical route registration remains intact.

## Outstanding staging requirements

1. Start or attach a real PostgreSQL staging instance.
2. Run `db-init-fresh` against only a verified empty database.
3. Confirm all model tables and foreign keys in PostgreSQL.
4. Mount persistent upload storage and test profile/feed/document uploads.
5. Configure HTTPS and verify secure cookies and HSTS.
6. Configure and test staging SMTP only if email delivery is enabled.
7. Create an initial administrator through `admin create`.
8. Run browser, security, and role acceptance with actual staging accounts.

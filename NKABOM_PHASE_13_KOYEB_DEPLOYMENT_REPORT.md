# Nkabom Phase 13 - Koyeb Deployment Preparation Report

## Classification

**READY FOR KOYEB DEPLOYMENT**

The repository is prepared for Koyeb staging deployment review. This classification means the repository configuration and instructions are complete for a manual Koyeb deployment. It does not claim that Koyeb, PostgreSQL, TLS, volumes, HTTPS or SMTP were actually deployed or verified.

No production database was accessed and no migration history was changed.

## Koyeb compatibility

Verified from repository inspection:

- Dockerfile-based deployment is supported.
- Gunicorn binds to `0.0.0.0` and dynamically reads `PORT`, with an `8000` fallback.
- `wsgi:app` is the production WSGI entry point.
- The Dockerfile does not start Flask's development server.
- `/health` is an application-level GET endpoint.
- Production validation requires PostgreSQL, HTTPS public URL and a strong secret.
- The Dockerfile and `.dockerignore` keep `.env` secrets out of the image.
- Psycopg is included for PostgreSQL.
- PostgreSQL TLS query parameters are preserved in connection URL normalization.
- Koyeb reverse-proxy forwarded headers are handled with one-hop `ProxyFix`.
- No database initialization or migration runs during application startup.

Official Koyeb documentation reviewed:

- GitHub/Dockerfile deployment.
- HTTP health checks.
- Secrets.
- Regions and Frankfurt.
- Volumes and public-preview limitations.
- Container and local storage behavior.

## Files changed

Code:

- `app/__init__.py` - production one-hop `ProxyFix` and deployment headers.
- `app/database.py` - fresh PostgreSQL CLI verifies model tables without Alembic state.
- `tests/test_deployment_config.py` - PostgreSQL URL, production validation and proxy/header tests.

Documentation:

- `NKABOM_KOYEB_STAGING_DEPLOYMENT.md`
- `NKABOM_PHASE_13_KOYEB_DEPLOYMENT_REPORT.md`
- Updated `docs/DEPLOYMENT.md` links provider-neutral and Koyeb staging guidance.

No migration files were created or changed.

## PostgreSQL

The exact supported staging command is:

```bash
flask --app wsgi:app db-init-fresh
```

The command remains guarded:

- PostgreSQL only.
- refuses existing tables;
- imports registered models;
- creates all SQLAlchemy tables;
- verifies model tables;
- does not seed data.

No real PostgreSQL connection was made. Native PostgreSQL URLs and `postgres://` URLs normalize to psycopg-compatible URLs. TLS query parameters remain in the connection URL.

## Media storage

`PROFILE_MEDIA_ROOT` is the single application storage root for:

- profile and cover images;
- organization images;
- feed media;
- private application documents.

The recommended first staging mount is `/data/nkabom`. It requires a Koyeb volume in the same Frankfurt region and a scale-one Service. Koyeb volumes are public preview and suitable for testing, not a redundant production storage service.

Private file routes remain authorization-controlled. Private documents use `Cache-Control: private, no-store` and are not placed in static directories.

For multiple instances or high availability, a shared private object store is required. No object-storage provider is approved or implemented.

## Security

- Secure session and remember cookies in production.
- CSRF enabled.
- Production HTTPS URL validation.
- HSTS, no-sniff, frame, and referrer headers.
- One-hop forwarded proxy handling.
- Interactive administrator and SuperAdmin CLI commands.
- No automatic administrator bootstrap in Docker/WSGI startup.
- Health response contains no credentials or database URLs.
- Private media and document cache behavior remains authorization based.

## Test results

- Complete suite: **113 tests passed**.
- Deployment-focused test suite:
  - PostgreSQL URL normalization.
  - psycopg compatibility.
  - production secret/database validation.
  - ProxyFix wrapper and security headers.
- Python compilation passed.
- `git diff --check` passed.
- `db-init-fresh` SQLite guard passed.

No live Koyeb deployment, PostgreSQL connection, volume mount or HTTPS certificate was tested.

## Remaining manual Koyeb steps

1. Connect GitHub and deploy with the Dockerfile builder.
2. Select the Frankfurt region.
3. Provision and attach an empty PostgreSQL database.
4. Configure `DATABASE_URL`, `SECRET_KEY`, `PUBLIC_BASE_URL`, `FLASK_ENV` and `PROFILE_MEDIA_ROOT`.
5. Create and attach a 1-10 GB staging volume at `/data/nkabom`.
6. Keep the staging Service scale at one when using a volume.
7. Expose the runtime HTTP port and configure GET `/health`.
8. Run `db-init-fresh` once against the empty staging database.
9. Create the first administrator with `admin create`.
10. Grant SuperAdmin only after account verification.
11. Verify HTTPS, secure cookies, uploads, private documents and logs.

## Infrastructure limitations

- Koyeb volumes are public preview and do not provide shared scale-out storage.
- A single-instance volume may experience redeployment downtime.
- No external object-storage provider is implemented.
- PostgreSQL and volume availability require the real Koyeb staging account.
- Production/staging SMTP cannot be verified without credentials and a staging sender.

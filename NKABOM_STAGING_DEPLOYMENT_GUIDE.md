# Nkabom Staging Deployment Guide

## Purpose

This guide prepares a private staging deployment without changing migration history or seeding application data. It does not verify a live PostgreSQL service or production credentials.

## 1. Required environment variables

Required in production/staging:

| Variable | Purpose |
|---|---|
| `FLASK_ENV=production` | Enables production validation and secure cookies. |
| `DATABASE_URL` | PostgreSQL-only SQLAlchemy URL. `postgres://` is normalized to `postgresql+psycopg://`. |
| `SECRET_KEY` | Random secret of at least 32 characters. Never use a development or placeholder value. |
| `PUBLIC_BASE_URL` | HTTPS staging URL, for example `https://staging.example.com`. |
| `PORT` | Host-provided listening port. Docker defaults to `8000`. |

Session and CSRF:

| Variable | Default | Guidance |
|---|---|---|
| `WTF_CSRF_ENABLED` | `true` | Keep enabled. Bearer-mobile requests use the existing bearer-auth exemption. |
| `PUBLIC_BASE_URL` | localhost fallback | Must use HTTPS in production/staging validation. |

Email:

| Variable | Default | Guidance |
|---|---|---|
| `MAIL_FROM` | `Nkabom <noreply@nkabom.local>` | Set to an authorized staging sender. |
| `EMAIL_DELIVERY_ENABLED` | `false` | Enable only after email infrastructure is configured. |
| `EMAIL_INFRASTRUCTURE_ENABLED` | `false` | Existing database-backed SMTP settings remain optional. |
| `EMAIL_VERIFICATION_REQUIRED` | `false` | Enable only after sender and verification delivery are tested. |
| `SMTP_HOST` | unset | SMTP host for legacy/environment-managed email. |
| `SMTP_PORT` | `587` | SMTP port. |
| `SMTP_USERNAME` | unset | SMTP username when authentication is required. |
| `SMTP_PASSWORD` | unset | SMTP password. Store only in the deployment secret manager. |
| `SMTP_USE_TLS` | `true` | Use TLS unless SSL is explicitly selected. |
| `SMTP_USE_SSL` | `false` | Do not enable TLS and SSL together. |
| `SMTP_TIMEOUT` | `10` | SMTP connection timeout in seconds. |
| `EMAIL_CREDENTIAL_ENCRYPTION_KEY` | unset | Valid Fernet key for database-encrypted SMTP credentials. |

Uploads and limits:

| Variable | Default | Guidance |
|---|---|---|
| `PROFILE_MEDIA_ROOT` | Flask instance `profile-media` directory | Set to a persistent mounted directory. |
| `MAX_PROFILE_IMAGE_BYTES` | `5242880` | Profile and organization image limit. |
| `MAX_PROFILE_IMAGE_PIXELS` | `20000000` | Decoded image pixel limit. |
| `MAX_FEED_MEDIA_BYTES` | `52428800` | Feed image/video limit. |
| `MAX_RECRUITMENT_DOCUMENT_BYTES` | `10485760` | PDF/DOCX application document limit. |
| `MAX_REQUEST_BYTES` | `6291456` | Request limit is raised internally to the largest configured upload plus 1 MB. |

Do not commit `.env` or credentials. The deployment platform should inject secrets at runtime.

## 2. Fresh PostgreSQL database setup

Create an empty PostgreSQL database and role outside the application. The database must contain no application tables before fresh initialization.

Set `DATABASE_URL`, for example:

```text
postgresql://<user>:<password>@<host>:5432/<database>
```

The application normalizes this to a psycopg driver URL. Use TLS according to the PostgreSQL provider's requirement.

Do not use SQLite to validate PostgreSQL initialization. Do not stamp revisions or modify migration files.

## 3. Exact database initialization command

The app imports all model modules before CLI commands are registered. The fresh database command is intentionally PostgreSQL-only and refuses a database that already contains tables:

```bash
flask --app wsgi:app db-init-fresh
```

PowerShell equivalent:

```powershell
flask --app wsgi:app db-init-fresh
```

The command:

1. Rejects non-PostgreSQL databases.
2. Rejects databases with existing tables.
3. Calls `db.create_all()` for registered SQLAlchemy models.
4. Verifies every model table exists.
5. Inserts no users, organizations, jobs, notifications, recommendations, or sample content.

For an existing database, do not use `db-init-fresh`. Use the separately reviewed migration and backup process already documented for Alembic deployments. Do not stamp or rewrite migration history.

## 4. Initial administrator

Create an administrator through an interactive secret-safe command:

```bash
flask --app wsgi:app admin create
```

Enter the administrator email, name, and password through the prompt. Do not configure a default password or add a credential to source control.

Grant SuperAdmin access only after verification:

```bash
flask --app wsgi:app admin grant-superadmin
```

The bootstrap variables in `.env.example` are development-only. Production startup does not create a default administrator.

## 5. Application startup

Production WSGI:

```bash
gunicorn --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 4 --timeout 120 --access-logfile - --error-logfile - wsgi:app
```

The Dockerfile uses this command and binds to the host-provided `PORT`.

`wsgi:app` creates the production app factory and validates:

- PostgreSQL `DATABASE_URL`
- strong `SECRET_KEY`
- HTTPS `PUBLIC_BASE_URL`

Gunicorn should receive `SIGTERM` for graceful shutdown. The host should allow the process to finish its configured request timeout before forcing termination.

## 6. Deployment configuration

- Run one or more Gunicorn instances according to host capacity.
- Terminate HTTPS at the reverse proxy/load balancer and forward the public scheme.
- Set secure HTTPS session cookies; production configuration sets session and remember cookies secure.
- Keep Flask CSRF protection enabled.
- Keep `DEBUG=False` and `TESTING=False`.
- Serve static assets through Flask or a configured CDN/cache. Do not expose private media through static paths.
- Mount `PROFILE_MEDIA_ROOT` to persistent storage for profile, organization, feed, and private application files.
- For multiple replicas, local disk is not shared. Use a shared volume or implement the existing `MediaStorage` protocol with private object storage.
- Send Gunicorn access logs and application logs to stdout/stderr.
- Do not log private document filenames or recommendation payloads.

## 7. Health check

`GET /health`:

- `200 {"database":"connected","status":"ok"}` when PostgreSQL responds.
- `503 {"database":"unavailable","status":"degraded"}` if the database query fails.

Configure the platform health check as:

```text
GET <PUBLIC_BASE_URL>/health
```

The Dockerfile includes a container-level health check using the local `/health` endpoint.

## 8. File storage requirements

The current storage implementation:

- Saves profile and organization images.
- Saves feed media.
- Saves private application PDF/DOCX documents.
- Uses authorization checks before private downloads.
- Stores database keys, not public URLs or credentials.

Required staging behavior:

- Mount persistent storage at `PROFILE_MEDIA_ROOT`.
- Restrict storage permissions.
- Back up the volume/database consistently.
- Do not expose private application documents through a public object bucket.
- Keep `Cache-Control: private, no-store` for private media/document responses.

The existing `MediaStorage` protocol can support object storage later, but no third-party provider or credentials are required by the current implementation.

## 9. Troubleshooting

`DATABASE_URL is required`

- Set `DATABASE_URL` explicitly in the platform environment.

`DATABASE_URL must point to PostgreSQL`

- Remove SQLite URLs from production configuration.

`A strong production SECRET_KEY must be set`

- Replace placeholders/development values with a random secret of at least 32 characters.

`PUBLIC_BASE_URL must use HTTPS`

- Set an HTTPS staging domain or provider HTTPS domain.

`db-init-fresh is restricted to PostgreSQL`

- Run the command only against staging PostgreSQL, not SQLite or in-memory databases.

`Fresh database initialization refused: database already contains tables`

- Stop. This database is not fresh. Use the reviewed migration/backup procedure instead of stamping or deleting tables.

`MEDIA storage unavailable`

- Verify `PROFILE_MEDIA_ROOT` exists and is writable, or configure shared storage consistently across replicas.

Email delivery unavailable

- Verify sender configuration, SMTP host/port, TLS/SSL mode, and credentials. Keep delivery disabled until verification succeeds.

## 10. Staging acceptance checklist

- [ ] Empty PostgreSQL database created.
- [ ] `DATABASE_URL` uses PostgreSQL and passes health.
- [ ] `SECRET_KEY` and `PUBLIC_BASE_URL` validated.
- [ ] `db-init-fresh` completed with no seed records.
- [ ] `/health` returns 200.
- [ ] Interactive administrator created through `admin create`.
- [ ] SuperAdmin granted only after administrator verification.
- [ ] HTTPS and secure cookies confirmed.
- [ ] CSRF rejects missing/invalid tokens.
- [ ] Persistent upload volume confirmed.
- [ ] Private application documents are not publicly downloadable.
- [ ] Email verification and delivery tested if enabled.
- [ ] Desktop, tablet, and mobile routes checked.
- [ ] Feed ranking remains disabled.
- [ ] Migration history and production database remain untouched.

# Nkabom Koyeb Staging Deployment

## Classification

**Repository preparation: READY FOR KOYEB DEPLOYMENT**

The repository is prepared for a private Koyeb staging review. It has not been deployed, no PostgreSQL connection has been tested, no volume has been mounted, and no HTTPS domain or email provider has been verified.

## Official Koyeb behavior used

The repository follows the current Koyeb interfaces:

- Dockerfile builds are supported by Koyeb.
- GitHub repositories can be configured with the Dockerfile builder.
- A Web Service can expose an HTTP port and use a GET HTTP health check.
- Secrets can be supplied as environment variable values.
- Volumes persist across deployments, but the current public-preview volume limitations apply.
- Frankfurt (`fra`) is available for volumes and application deployments.

This guide does not claim provider features beyond the repository and official Koyeb documentation reviewed for this preparation.

## 1. Koyeb account and application preparation

1. Sign in to the Koyeb control panel.
2. Create or select the private staging organization.
3. Create a Koyeb App named, for example, `nkabom-staging`.
4. Use the GitHub deployment method and install/authorize the Koyeb GitHub App for this repository.
5. Select the deployment branch that contains the reviewed code.
6. Choose **Dockerfile** as the builder.
7. Keep the Dockerfile at the repository root.
8. Create a Web Service, not a Worker.
9. For staging, recommend the Frankfurt region (`fra`) because it is both a core region and a volume-supported region.

Do not enable a public database or expose private application documents.

## 2. GitHub and Docker build

Koyeb should build `Dockerfile` from the repository root.

The Dockerfile:

- Uses Python 3.12.
- Installs `requirements.txt`, which includes the production requirements and Gunicorn.
- Copies the repository without `.env` or `.env.*` because `.dockerignore` excludes them.
- Starts Gunicorn through `wsgi:app`.
- Binds Gunicorn to `0.0.0.0:$PORT`.
- Falls back to port `8000` only if `PORT` is absent.
- Does not start Flask's development server.

No runtime command override is required. If the Koyeb control panel asks for the run command, use:

```text
gunicorn --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 4 --timeout 120 --access-logfile - --error-logfile - wsgi:app
```

Do not hardcode `PORT=8000` as a secret or staging URL. Koyeb provides `PORT` dynamically; the container and exposed port configuration must use the same runtime port.

## 3. PostgreSQL provisioning

Create a completely empty PostgreSQL database for staging.

The application accepts:

- `postgresql://...`
- `postgres://...`
- `postgresql+psycopg://...`

`normalize_database_uri()` converts PostgreSQL URLs to `postgresql+psycopg://`, and `psycopg[binary]` is included in the requirements. Query parameters such as `sslmode=require` are preserved.

Set `DATABASE_URL` as a Koyeb Secret rather than a plaintext variable.

Do not:

- paste credentials into source files or GitHub;
- print the database URL with password in logs;
- use SQLite in staging;
- stamp an Alembic revision;
- create migration revisions;
- reconcile migration history.

The exact database initialization command is:

```bash
flask --app wsgi:app db-init-fresh
```

Run it only after the database is verified empty. The command:

- rejects non-PostgreSQL database URLs;
- refuses databases that already contain tables;
- calls `db.create_all()` for registered SQLAlchemy models;
- verifies every model table was created;
- does not seed users, organizations, jobs, notifications, recommendations or sample content.

Do not run this command during normal application startup. `wsgi.py` and the Dockerfile start the application only; they do not initialize or reset the database.

## 4. Koyeb environment variables

Plaintext configuration:

| Variable | Staging value |
|---|---|
| `FLASK_ENV` | `production` |
| `PUBLIC_BASE_URL` | `https://<the-verified-staging-domain>` |
| `EMAIL_DELIVERY_ENABLED` | `false` until staging SMTP is verified |
| `EMAIL_INFRASTRUCTURE_ENABLED` | `false` until staging SMTP is verified |
| `EMAIL_VERIFICATION_REQUIRED` | `false` unless verification delivery is configured |
| `PROFILE_MEDIA_ROOT` | `/data/nkabom` |
| `MAX_PROFILE_IMAGE_BYTES` | optional override |
| `MAX_PROFILE_IMAGE_PIXELS` | optional override |
| `MAX_FEED_MEDIA_BYTES` | optional override |
| `MAX_RECRUITMENT_DOCUMENT_BYTES` | optional override |
| `MAX_REQUEST_BYTES` | optional override |

Use Koyeb Secrets:

| Variable | Secret |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string |
| `SECRET_KEY` | random value at least 32 characters |
| `SMTP_USERNAME` | if SMTP delivery is enabled |
| `SMTP_PASSWORD` | if SMTP delivery is enabled |
| `EMAIL_CREDENTIAL_ENCRYPTION_KEY` | valid Fernet key only if database SMTP credentials are used |

Optional plaintext SMTP configuration:

| Variable | Example/default |
|---|---|
| `MAIL_FROM` | staging-authorized sender |
| `SMTP_HOST` | staging SMTP host |
| `SMTP_PORT` | `587` |
| `SMTP_USE_TLS` | `true` |
| `SMTP_USE_SSL` | `false` |
| `SMTP_TIMEOUT` | `10` |

Do not enable email delivery until sender verification and TLS/authentication are tested.

The runtime `PORT` variable is provided by Koyeb. Configure the HTTP exposed port to match the value expected by the container, normally `8000` because the Dockerfile and Gunicorn fallback use `8000`. If Koyeb injects a different runtime port, the Dockerfile command reads it dynamically.

## 5. HTTP port and health check

Configure:

- Protocol: HTTP
- Exposed port: the service's runtime port
- Health check method: GET
- Health check path: `/health`
- Success status: 2xx

`/health` returns:

- `200` with `status=ok` and `database=connected` when PostgreSQL responds.
- `503` with `status=degraded` and `database=unavailable` when PostgreSQL does not respond.

The health response does not include database URLs or secrets. Do not set the health path to `/`; it does not perform a database check.

## 6. Persistent media storage

Every upload category uses `PROFILE_MEDIA_ROOT` through the existing `MediaStorage` protocol:

- Profile images: `profile-media/<profile_id>/profile/<uuid>.jpg`
- Profile cover images: `profile-media/<profile_id>/cover/<uuid>.jpg`
- Organization logos/covers: `organization-media/<organization_id>/<slot>/<uuid>.jpg`
- Feed images/videos: `feed-media/<post_id>/<uuid>.<jpg|mp4|webm>`
- Private application documents: `application-documents/<application_id>/<uuid>.<pdf|docx>`

Recommended staging volume mount:

```text
Mount path: /data/nkabom
PROFILE_MEDIA_ROOT: /data/nkabom
```

The application can use this directory without code changes. It creates directories and stores uploaded files by database key. Private documents and private organization media remain protected by the existing authorization routes; they are not published to static directories.

Koyeb volume limitations at the time of this preparation:

- public preview;
- available in Frankfurt (`fra`) and Washington D.C. (`was`);
- 1-10 GB size;
- scale of one;
- only standard/GPU Instances, not `eco-*` or `free` Instances;
- redeployment may experience downtime while the volume is detached/attached;
- volumes are not shared or redundant and should be backed up;
- a volume is attached to one Service and should not be expected to support scale-out.

Use a volume for one staging instance only. If staging needs multiple instances or high availability, do not assume this volume is a shared private object store. Implement an approved object-storage backend using the existing `MediaStorage` protocol and a private bucket only after an infrastructure-provider decision. The current implementation cannot safely share private files across instances without persistent shared storage or object storage.

## 7. HTTPS, proxy, cookies and security

Production configuration:

- `DEBUG=False`
- `TESTING=False`
- `SESSION_COOKIE_SECURE=True`
- `REMEMBER_COOKIE_SECURE=True`
- `PREFERRED_URL_SCHEME=https`
- CSRF enabled

The WSGI app now uses `ProxyFix` for one forwarded hop from Koyeb's HTTPS proxy:

- `X-Forwarded-For`
- `X-Forwarded-Proto`
- `X-Forwarded-Host`
- `X-Forwarded-Port`

Koyeb's HTTPS edge supplies the public TLS endpoint. Configure the custom domain and verify the certificate in the Koyeb dashboard. HSTS is emitted by application responses in production.

Existing security headers include:

- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: SAMEORIGIN`
- `Referrer-Policy: strict-origin-when-cross-origin`
- HSTS in production

Private application documents return `Cache-Control: private, no-store`.

## 8. First deployment procedure

1. Review this guide and the Git branch to deploy.
2. Create the staging PostgreSQL database and copy a TLS-enabled connection URL.
3. Create Koyeb Secrets for `DATABASE_URL` and `SECRET_KEY`.
4. Create the Frankfurt Web Service from GitHub using the Dockerfile builder.
5. Set `FLASK_ENV=production`.
6. Set `PUBLIC_BASE_URL` to the staging HTTPS domain.
7. Set `PROFILE_MEDIA_ROOT=/data/nkabom`.
8. Create and attach the staging volume only when scale is one and the chosen Instance supports volumes.
9. Expose the runtime HTTP port and configure GET `/health`.
10. Deploy the code.
11. Inspect build/runtime logs for startup and health-check failures.
12. Run `flask --app wsgi:app db-init-fresh` once against the verified empty staging PostgreSQL database.
13. Redeploy or restart only if the initialization workflow requires it.
14. Create the initial administrator interactively.
15. Verify SuperAdmin access and the staging acceptance checklist.

Do not add `run.py` initialization or `db-init-fresh` to the Docker startup command.

## 9. Initial administrator

Create a regular administrator interactively:

```bash
flask --app wsgi:app admin create
```

Enter the staging email, name, and password when prompted. Do not pass a password in shell history or source control.

After the administrator can sign in and its identity is confirmed:

```bash
flask --app wsgi:app admin grant-superadmin
```

Confirm the exact staging administrator before granting SuperAdmin.

The development bootstrap variables do not execute in production. Do not configure `ADMIN_BOOTSTRAP_PASSWORD` for production or add an automatic administrator bootstrap command to the Docker startup.

## 10. Koyeb logs and troubleshooting

View build and runtime logs in the Koyeb control panel. Confirm:

- Docker build succeeds.
- Gunicorn binds to the runtime `PORT`.
- `/health` becomes healthy.
- PostgreSQL connections succeed.
- no database credentials appear in logs.
- no private file keys or recommendation payloads appear in logs.

Common failures:

| Failure | Check |
|---|---|
| Missing `SECRET_KEY` | Configure a Secret with at least 32 characters. |
| Missing PostgreSQL URL | Set `DATABASE_URL` and verify TLS/query parameters. |
| Health check 503 | Verify PostgreSQL hostname, credentials, network access and TLS. |
| Port conflict | Expose the Koyeb runtime `PORT` and do not hardcode a mismatched port. |
| Database already initialized | Stop; `db-init-fresh` intentionally refuses existing tables. |
| Upload cannot open after redeploy | Verify the volume mount and `PROFILE_MEDIA_ROOT`. |
| Private file exposed | Verify authorization route and `private, no-store`; do not place files in static directories. |
| 403 admin route | Confirm the administrator or SuperAdmin account and session role. |
| Secure cookie/sign-in loop | Verify HTTPS public base URL and X-Forwarded-Proto forwarding. |

## 11. Rollback and redeployment

- Redeploy the last known-good Git commit or container image in Koyeb.
- Redeploying code does not initialize or change the database.
- Keep database backups before any future migration or schema change.
- For a staging database initialized with `db-init-fresh`, a rollback should be code-only unless the schema was changed separately.
- Do not use `db-init-fresh` to reset or recreate an existing database.
- Before changing the migration graph or schema, stop and follow the existing database owner/backup procedure.
- If a volume attachment causes deployment downtime, wait for redeployment to finish and verify file availability.

## 12. Staging acceptance checklist

- [ ] Koyeb GitHub App has repository access.
- [ ] Dockerfile builder is selected.
- [ ] Service is Frankfurt or the approved region.
- [ ] `DATABASE_URL` and `SECRET_KEY` are Secrets.
- [ ] `PUBLIC_BASE_URL` uses the verified HTTPS staging domain.
- [ ] Runtime `PORT` and exposed port match.
- [ ] `/health` is configured as GET and returns 200.
- [ ] Fresh PostgreSQL database is empty.
- [ ] `db-init-fresh` completes once and creates no sample records.
- [ ] Initial administrator is interactive and no hardcoded password is used.
- [ ] SuperAdmin is granted only after account verification.
- [ ] Volume is mounted at `/data/nkabom` and scale is one.
- [ ] Profile, organization, feed and private application uploads work.
- [ ] Private application documents require applicant/recruiter authorization.
- [ ] Desktop, tablet and mobile browser checks pass.
- [ ] HSTS, secure cookies, CSRF and security headers are verified.
- [ ] Feed ranking remains disabled.
- [ ] Logs contain no database credentials or private payloads.
- [ ] A rollback deployment and database backup procedure are confirmed.

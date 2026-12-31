# Nkabom

Nkabom is a Flask application backed exclusively by PostgreSQL through
SQLAlchemy and Flask-Migrate/Alembic.

## Local development

1. Copy `.env.example` to `.env` and configure a local PostgreSQL instance.
2. Start the database with `docker compose up -d db`.
3. Initialize the local application database:

   ```powershell
   flask --app app:create_app db-init
   ```

   This does not create sample application data. A local SuperAdmin is created
   only if all three `ADMIN_BOOTSTRAP_*` settings are intentionally configured;
   otherwise use `flask --app app:create_app admin create` after initialization.

4. Start the development server:

   ```powershell
   flask --app app:create_app run
   ```

See [database setup](docs/DATABASE.md), [testing](docs/TESTING.md), and
[deployment](docs/DEPLOYMENT.md) for environment and operational details.
Create a separate `_test` database before running the automated suite, as
described in [testing](docs/TESTING.md).
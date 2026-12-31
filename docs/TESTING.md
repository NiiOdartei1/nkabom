# Automated testing

Database-backed tests require a dedicated PostgreSQL database configured by
`TEST_DATABASE_URL`. The test helper never falls back to `DATABASE_URL`,
requires a PostgreSQL database name ending in `_test` or `-test`, and rejects
the configured application database target. Do not point it at Railway or any
production database.

## Local test database

Start PostgreSQL and create a separate test database (once per local volume):

```powershell
docker compose up -d db
docker compose exec db sh -c 'createdb -U "$POSTGRES_USER" "${POSTGRES_DB}_test"'
```

Set `TEST_DATABASE_URL` in `.env` to that database. The checked-in example
shows the expected local URL shape. Keep test and development databases
separate.

## Run tests

```powershell
python -m unittest discover -s tests -v
```

The database-backed test fixtures reset only the database named by
`TEST_DATABASE_URL` before each test and remove application tables plus
Alembic's version table afterwards. The suite is intentionally serial because
tests share this isolated database; do not run it in parallel against the same
test database. Tests create temporary fixture rows only in this database and
do not seed or connect to production.

Pure unit tests should remain runnable without a database when separated from
database-backed fixture classes. A missing or unsafe test database setting
must fail fast rather than using a development or production database.
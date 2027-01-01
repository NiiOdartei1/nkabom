import os

from sqlalchemy.engine import make_url

from app import create_app
from app.config import normalize_database_uri
from app.extensions import db


def test_database_uri():
    if os.environ.get("FLASK_ENV", "development").casefold() == "production":
        raise RuntimeError("Database-backed tests cannot run in production mode.")

    configured_uri = os.environ.get("TEST_DATABASE_URL")
    if not configured_uri:
        raise RuntimeError(
            "TEST_DATABASE_URL is required; tests never use DATABASE_URL as a fallback."
        )

    try:
        uri = normalize_database_uri(configured_uri)
    except RuntimeError as error:
        raise RuntimeError(
            f"TEST_DATABASE_URL is invalid: {error}"
        ) from None
    test_url = make_url(uri)
    if test_url.drivername != "postgresql+psycopg":
        raise RuntimeError("TEST_DATABASE_URL must use PostgreSQL with psycopg.")
    if not test_url.database or not test_url.database.casefold().endswith(
        ("_test", "-test")
    ):
        raise RuntimeError("TEST_DATABASE_URL must target a dedicated test database.")

    application_uri = os.environ.get("DATABASE_URL")
    if application_uri:
        application_url = make_url(normalize_database_uri(application_uri))
        loopback_hosts = {"localhost", "127.0.0.1", "::1"}
        application_host = (application_url.host or "").casefold()
        test_host = (test_url.host or "").casefold()
        same_server = (
            (
                application_host == test_host
                or (
                    application_host in loopback_hosts
                    and test_host in loopback_hosts
                )
            )
            and (application_url.port or 5432) == (test_url.port or 5432)
        )
        same_database = (application_url.database or "").casefold() == (
            test_url.database or ""
        ).casefold()
        test_host_is_loopback = test_host in loopback_hosts
        if same_database or (same_server and not test_host_is_loopback):
            raise RuntimeError(
                "TEST_DATABASE_URL must not point to the application database server."
            )

    return uri


def create_test_app(overrides=None):
    if overrides and "SQLALCHEMY_DATABASE_URI" in overrides:
        raise RuntimeError(
            "Test application database URLs must come from TEST_DATABASE_URL."
        )
    config = {
        "ENV": "development",
        "SQLALCHEMY_DATABASE_URI": test_database_uri(),
        "SECRET_KEY": "isolated-postgresql-test-secret",
        "TESTING": True,
        "NKABOM_BOOTSTRAP_ADMIN_EMAIL": None,
        "NKABOM_BOOTSTRAP_ADMIN_NAME": None,
        "NKABOM_BOOTSTRAP_ADMIN_PASSWORD": None,
    }
    if overrides:
        config.update(overrides)
    return create_app(config)


def drop_test_schema():
    engine = db.engine
    if engine.dialect.name != "postgresql":
        raise RuntimeError("Test schema cleanup requires PostgreSQL.")
    if not engine.url.database or not engine.url.database.casefold().endswith(
        ("_test", "-test")
    ):
        raise RuntimeError("Test schema cleanup requires a dedicated test database.")
    if engine.url != make_url(test_database_uri()):
        raise RuntimeError("Test schema cleanup is limited to TEST_DATABASE_URL.")
    db.session.remove()
    db.drop_all()
    with db.engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")


def reset_test_schema():
    drop_test_schema()
    db.create_all()

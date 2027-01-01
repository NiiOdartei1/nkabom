from pathlib import Path

import click
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from flask import current_app
from flask.cli import with_appcontext
from flask_migrate import upgrade
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models.identity import Administrator


# Stable PostgreSQL advisory-lock keys shared by every app replica.
_INITIALIZATION_LOCK_NAMESPACE = 0x4E4B4142
_INITIALIZATION_LOCK_ID = 1


def _migration_status(app):
    migration = app.extensions["migrate"].migrate
    directory = Path(migration.directory).resolve()
    scripts = ScriptDirectory(str(directory))
    heads = scripts.get_heads()
    revisions = list(scripts.walk_revisions())
    revision_files = [
        path
        for path in (directory / "versions").glob("*.py")
        if path.name != "__init__.py"
    ]
    bases = [revision for revision in revisions if not revision.down_revision]
    valid = (
        len(heads) == 1
        and len(bases) == 1
        and bool(revisions)
        and len(revisions) == len(revision_files)
    )
    return {
        "directory": directory,
        "heads": heads,
        "head": heads[0] if len(heads) == 1 else None,
        "revision_count": len(revisions),
        "valid": valid,
    }


def inspect_database(app):
    with app.app_context():
        engine = db.engine
        backend = engine.dialect.name
        tables = []
        current_revision = None
        connection_status = False
        error_message = None
        migration = _migration_status(app)

        if backend != "postgresql":
            error_message = "Database must use PostgreSQL."
        else:
            try:
                with engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
                    connection_status = True
                    tables = sorted(inspect(connection).get_table_names())
                    current_revision = MigrationContext.configure(
                        connection
                    ).get_current_revision()
            except SQLAlchemyError:
                error_message = (
                    "PostgreSQL connection failed; verify DATABASE_URL and "
                    "database availability."
                )

        expected_tables = sorted(db.metadata.tables)
        missing_tables = sorted(set(expected_tables) - set(tables))
        has_alembic_version = "alembic_version" in tables
        head_matches = migration["head"] is not None and (
            current_revision == migration["head"]
        )
        initialized = (
            backend == "postgresql"
            and connection_status
            and migration["valid"]
            and has_alembic_version
            and head_matches
            and not missing_tables
        )
        return {
            "database_type": backend,
            "schema_management": "alembic_migrations",
            "connection_status": connection_status,
            "current_revision": current_revision,
            "expected_head": migration["head"],
            "migration_heads": migration["heads"],
            "migration_count": migration["revision_count"],
            "migration_chain_valid": migration["valid"],
            "alembic_version_present": has_alembic_version,
            "expected_tables": expected_tables,
            "tables": tables,
            "missing_tables": missing_tables,
            "initialized": initialized,
            "error": error_message,
        }


def print_database_report(report):
    click.echo(f"Database schema management: {report['schema_management']}")
    click.echo(f"Database type: {report['database_type']}")
    click.echo(f"Connection status: {'connected' if report['connection_status'] else 'unavailable'}")
    click.echo(f"alembic_version table exists: {report['alembic_version_present']}")
    click.echo(f"Current Alembic revision: {report['current_revision'] or 'none'}")
    click.echo(
        f"Expected migration head: {report['expected_head'] or report['migration_heads']}"
    )
    click.echo(
        "Migration chain: "
        f"{'valid' if report['migration_chain_valid'] else 'invalid'} "
        f"({report['migration_count']} revision(s))"
    )
    click.echo(f"Expected model table count: {len(report['expected_tables'])}")
    click.echo(f"Actual table count: {len(report['tables'])}")
    click.echo("Actual tables: " + (", ".join(report["tables"]) or "(none)"))
    click.echo("Missing expected tables: " + (", ".join(report["missing_tables"]) or "none"))
    if report["error"]:
        click.echo(f"Database error: {report['error']}", err=True)
    click.echo(f"Schema verification: {'PASS' if report['initialized'] else 'FAIL'}")


def initialize_database(app):
    with app.app_context():
        engine = db.engine
        backend = engine.dialect.name
        migration = _migration_status(app)
        click.echo(f"Database dialect: {backend}")
        click.echo(
            f"Expected Alembic head: {migration['head'] or 'unavailable'}"
        )
        if backend != "postgresql":
            click.echo("Schema verification: FAIL", err=True)
            raise RuntimeError("Database initialization requires PostgreSQL.")
        if not migration["valid"]:
            click.echo("Schema verification: FAIL", err=True)
            raise RuntimeError(
                "Migration history must contain one reachable base-to-head chain "
                "before database initialization."
            )
        try:
            with engine.connect() as lock_connection:
                lock_connection.execute(text("SELECT 1"))
                click.echo("PostgreSQL connection: connected")
                click.echo("Waiting for PostgreSQL schema initialization lock.")
                lock_connection.execute(
                    text("SELECT pg_advisory_xact_lock(:namespace, :lock_id)"),
                    {
                        "namespace": _INITIALIZATION_LOCK_NAMESPACE,
                        "lock_id": _INITIALIZATION_LOCK_ID,
                    },
                )
                click.echo("PostgreSQL schema initialization lock: acquired")
                click.echo(
                    f"Applying Alembic migrations to head {migration['head']} "
                    f"from {migration['directory']}."
                )
                upgrade(
                    directory=str(migration["directory"]),
                    revision=migration["head"],
                )
                click.echo(
                    "Creating any remaining model tables. "
                    "Existing tables and data will be preserved."
                )
                db.create_all()
                report = inspect_database(app)
                print_database_report(report)
                if not report["initialized"]:
                    details = (
                        report["error"]
                        or "The schema or migration revision is incomplete."
                    )
                    raise RuntimeError(
                        f"Database initialization verification failed: {details}"
                    )
                _bootstrap_configured_administrator(app)
                return report
        except SQLAlchemyError as error:
            sqlstate = getattr(getattr(error, "orig", None), "sqlstate", None)
            code = f" (SQLSTATE {sqlstate})" if sqlstate else ""
            click.echo("Schema verification: FAIL", err=True)
            raise RuntimeError(
                f"PostgreSQL schema initialization failed{code}; "
                "verify the PostgreSQL service, DATABASE_URL, and migration "
                "compatibility. Credentials are omitted from this message."
            ) from None


def _bootstrap_configured_administrator(app):
    if app.config.get("ENV") not in {"development", "production"}:
        return

    active_superadmin = db.session.scalar(
        select(Administrator.id)
        .where(
            Administrator.role == "superadmin",
            Administrator.account_active.is_(True),
            Administrator.suspended_at.is_(None),
        )
        .limit(1)
    )
    if active_superadmin is not None:
        click.echo("An active SuperAdmin already exists; bootstrap is unchanged.")
        return

    existing_administrator = db.session.scalar(
        select(Administrator.id).limit(1)
    )
    if existing_administrator is not None:
        message = (
            "Administrator accounts exist, but no active SuperAdmin is available. "
            "No existing account was promoted or modified; grant SuperAdmin "
            "privileges explicitly."
        )
        if app.config.get("ENV") == "production":
            raise RuntimeError(message)
        click.echo(message)
        return

    email = app.config.get("NKABOM_BOOTSTRAP_ADMIN_EMAIL")
    full_name = app.config.get("NKABOM_BOOTSTRAP_ADMIN_NAME")
    password = app.config.get("NKABOM_BOOTSTRAP_ADMIN_PASSWORD")
    if not any((email, full_name, password)):
        if app.config.get("ENV") == "production":
            raise RuntimeError(
                "No active SuperAdmin exists. Configure "
                "NKABOM_BOOTSTRAP_ADMIN_NAME, NKABOM_BOOTSTRAP_ADMIN_EMAIL, "
                "and NKABOM_BOOTSTRAP_ADMIN_PASSWORD."
            )
        click.echo("SuperAdmin bootstrap is not configured; skipping.")
        return
    if not all((email, full_name, password)):
        raise RuntimeError(
            "SuperAdmin bootstrap requires all three NKABOM_BOOTSTRAP_ADMIN_* "
            "settings."
        )

    from app.auth.services import normalize_email

    normalized_email = normalize_email(email)
    administrator = db.session.scalar(
        select(Administrator).where(Administrator.email == normalized_email)
    )
    if administrator is None:
        from app.auth.services import AuthError, provision_administrator

        try:
            administrator = provision_administrator(
                full_name,
                normalized_email,
                password,
                superadmin=True,
            )
        except AuthError as error:
            raise RuntimeError(
                f"Could not create the configured SuperAdmin: {error}"
            ) from error
        administrator = db.session.scalar(
            select(Administrator).where(Administrator.email == normalized_email)
        )
        if (
            administrator is None
            or administrator.role != "superadmin"
            or not administrator.is_active
        ):
            raise RuntimeError(
                "The configured SuperAdmin account failed post-creation verification."
            )
        click.echo("Created and verified the configured SuperAdmin account.")
        return

    raise RuntimeError(
        "The configured bootstrap email already belongs to an administrator, "
        "but no active SuperAdmin exists. No account or password was changed; "
        "review the account and grant SuperAdmin privileges explicitly."
    )


def register_database_cli(app):
    @app.cli.command("db-verify")
    @with_appcontext
    def db_verify():
        report = inspect_database(current_app._get_current_object())
        print_database_report(report)
        if not report["initialized"]:
            raise click.ClickException("Database verification failed.")

    @app.cli.command("db-init")
    @with_appcontext
    def db_init():
        """Apply migrations and create any missing registered model tables."""
        report = initialize_database(current_app._get_current_object())
        if not report["initialized"]:
            raise click.ClickException("Database initialization failed.")

    @app.cli.command("db-init-fresh")
    @with_appcontext
    def db_init_fresh():
        """Initialize an empty PostgreSQL database through Alembic."""
        engine = db.engine
        if engine.dialect.name != "postgresql":
            raise click.ClickException(
                "db-init-fresh requires PostgreSQL."
            )

        inspector = inspect(engine)
        existing_tables = sorted(inspector.get_table_names())
        if existing_tables:
            raise click.ClickException(
                "Fresh database initialization refused: database already contains tables "
                "(" + ", ".join(existing_tables[:10]) + ")."
            )

        report = initialize_database(current_app._get_current_object())
        if not report["initialized"]:
            raise click.ClickException("Fresh PostgreSQL initialization failed.")

import sqlite3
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
        model_managed_schema = app.config.get("ENV") == "development"
        database_url = engine.url.render_as_string(hide_password=True)
        sqlite_path = None
        file_exists = None
        pragma_database_list = []
        tables = []
        current_revision = None
        connection_status = False
        physical_path_matches = True
        error_message = None
        migration = (
            {
                "directory": None,
                "heads": [],
                "head": None,
                "revision_count": 0,
                "valid": True,
            }
            if model_managed_schema
            else _migration_status(app)
        )

        if backend == "sqlite" and engine.url.database not in (None, "", ":memory:"):
            sqlite_path = str(Path(engine.url.database).resolve())
            file_exists = Path(sqlite_path).is_file()

        if backend == "sqlite" and sqlite_path and not file_exists:
            error_message = f"SQLite file does not exist: {sqlite_path}"
        else:
            try:
                with engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
                    connection_status = True
                    if backend == "sqlite":
                        pragma_database_list = [
                            {
                                "seq": row[0],
                                "name": row[1],
                                "file": row[2],
                            }
                            for row in connection.exec_driver_sql(
                                "PRAGMA database_list"
                            ).all()
                        ]
                        if sqlite_path:
                            main_file = next(
                                (
                                    item["file"]
                                    for item in pragma_database_list
                                    if item["name"] == "main"
                                ),
                                "",
                            )
                            physical_path_matches = (
                                bool(main_file)
                                and Path(main_file).resolve()
                                == Path(sqlite_path).resolve()
                            )
                    tables = sorted(inspect(connection).get_table_names())
                    if not model_managed_schema:
                        current_revision = MigrationContext.configure(
                            connection
                        ).get_current_revision()
                    if sqlite_path:
                        file_exists = Path(sqlite_path).is_file()
            except (SQLAlchemyError, sqlite3.Error, OSError) as error:
                raw_url = engine.url.render_as_string(hide_password=False)
                error_message = str(error).replace(raw_url, database_url)

        expected_tables = sorted(db.metadata.tables)
        missing_tables = sorted(set(expected_tables) - set(tables))
        has_alembic_version = "alembic_version" in tables
        if model_managed_schema:
            initialized = (
                connection_status
                and physical_path_matches
                and file_exists is not False
                and not missing_tables
            )
        else:
            head_matches = migration["head"] is not None and (
                current_revision == migration["head"]
            )
            initialized = (
                connection_status
                and physical_path_matches
                and file_exists is not False
                and migration["valid"]
                and has_alembic_version
                and head_matches
                and not missing_tables
            )
        return {
            "database_type": backend,
            "schema_management": (
                "sqlalchemy_models" if model_managed_schema else "alembic_migrations"
            ),
            "database_url": database_url,
            "sqlite_path": sqlite_path,
            "file_exists": file_exists,
            "pragma_database_list": pragma_database_list,
            "connection_status": connection_status,
            "physical_path_matches": physical_path_matches,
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
    click.echo(f"Effective database URL: {report['database_url']}")
    click.echo(f"Absolute SQLite path: {report['sqlite_path'] or 'not applicable'}")
    click.echo(f"Database file exists: {report['file_exists']}")
    click.echo(f"Connection status: {'connected' if report['connection_status'] else 'unavailable'}")
    click.echo(f"Physical path matches configuration: {report['physical_path_matches']}")
    click.echo(f"PRAGMA database_list: {report['pragma_database_list'] or 'not applicable'}")
    click.echo(f"alembic_version table exists: {report['alembic_version_present']}")
    if report["schema_management"] == "alembic_migrations":
        click.echo(f"Current Alembic revision: {report['current_revision'] or 'none'}")
        click.echo(
            f"Expected migration head: {report['expected_head'] or report['migration_heads']}"
        )
        click.echo(
            "Migration chain: "
            f"{'valid' if report['migration_chain_valid'] else 'invalid'} "
            f"({report['migration_count']} revision(s))"
        )
    else:
        click.echo("Alembic revision: not used for development schema initialization")
    click.echo(f"Expected model table count: {len(report['expected_tables'])}")
    click.echo(f"Actual table count: {len(report['tables'])}")
    click.echo("Actual tables: " + (", ".join(report["tables"]) or "(none)"))
    click.echo("Missing expected tables: " + (", ".join(report["missing_tables"]) or "none"))
    if report["error"]:
        click.echo(f"Database error: {report['error']}", err=True)
    click.echo(f"Database verification: {'PASS' if report['initialized'] else 'FAIL'}")


def initialize_database(app):
    with app.app_context():
        engine = db.engine
        if engine.dialect.name == "sqlite" and engine.url.database not in (
            None,
            "",
            ":memory:",
        ):
            database_path = Path(engine.url.database).resolve()
            database_path.parent.mkdir(parents=True, exist_ok=True)
            click.echo(
                "Initializing SQLite database at "
                f"{database_path} using {engine.url.render_as_string(hide_password=True)}"
            )
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        else:
            click.echo(
                "Initializing database using "
                f"{engine.url.render_as_string(hide_password=True)}"
            )

        if app.config.get("ENV") == "development":
            click.echo(
                "Creating any missing development tables from SQLAlchemy models. "
                "Existing development data will be preserved."
            )
            db.create_all()
        else:
            migration = _migration_status(app)
            if not migration["valid"]:
                raise RuntimeError(
                    "Migration history must contain one reachable base-to-head chain "
                    "before database initialization."
                )
            click.echo(
                f"Applying Alembic migrations to head {migration['head']} "
                f"from {migration['directory']}."
            )
            upgrade(directory=str(migration["directory"]), revision=migration["head"])
            click.echo(
                "Creating any remaining model tables. "
                "Existing tables and data will be preserved."
            )
            db.create_all()
        report = inspect_database(app)
        print_database_report(report)
        if not report["initialized"]:
            details = report["error"] or "The schema or migration revision is incomplete."
            raise RuntimeError(f"Database initialization verification failed: {details}")
        _bootstrap_development_administrator(app)
        return report


def _bootstrap_development_administrator(app):
    if app.config.get("ENV") != "development":
        return

    email = app.config.get("ADMIN_BOOTSTRAP_EMAIL")
    full_name = app.config.get("ADMIN_BOOTSTRAP_FULL_NAME")
    password = app.config.get("ADMIN_BOOTSTRAP_PASSWORD")
    if not email or not full_name or not password:
        raise RuntimeError(
            "Development SuperAdmin bootstrap requires "
            "ADMIN_BOOTSTRAP_EMAIL, ADMIN_BOOTSTRAP_FULL_NAME, and "
            "ADMIN_BOOTSTRAP_PASSWORD in the project .env file."
        )

    normalized_email = email.strip().casefold()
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
                f"Could not create the development SuperAdmin: {error}"
            ) from error
        click.echo(
            f"Created development SuperAdmin account for {normalized_email}."
        )
        return

    if administrator.role != "superadmin":
        raise RuntimeError(
            "The configured development bootstrap email already belongs to an "
            "account without SuperAdmin status. No account or password was changed; "
            "review the account and promote it explicitly."
        )
    click.echo(f"Development SuperAdmin account is ready for {normalized_email}.")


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
        """Create all registered model tables in an explicitly fresh PostgreSQL database."""
        engine = db.engine
        if engine.dialect.name != "postgresql":
            raise click.ClickException(
                "db-init-fresh is restricted to PostgreSQL staging databases."
            )

        inspector = inspect(engine)
        existing_tables = sorted(inspector.get_table_names())
        if existing_tables:
            raise click.ClickException(
                "Fresh database initialization refused: database already contains tables "
                "(" + ", ".join(existing_tables[:10]) + ")."
            )

        db.create_all()
        created_tables = sorted(inspect(engine).get_table_names())
        missing_tables = sorted(set(db.metadata.tables) - set(created_tables))
        if missing_tables:
            raise click.ClickException(
                "Fresh PostgreSQL initialization failed; missing model tables: "
                + ", ".join(missing_tables)
            )
        click.echo(
            "Fresh PostgreSQL initialization passed "
            f"({len(db.metadata.tables)} model tables)."
        )

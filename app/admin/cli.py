import click
from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select

from app.auth.services import (
    AuthError,
    normalize_email,
    provision_administrator,
    record_auth_event,
)
from app.extensions import db
from app.models.identity import Administrator


@click.group("admin")
def admin_cli():
    """Manage privileged Nkabom accounts."""


@admin_cli.command("create")
def create_administrator():
    """Create an administrator account separate from regular user accounts."""
    try:
        email = validate_email(
            normalize_email(click.prompt("Administrator email")),
            check_deliverability=False,
        ).normalized.casefold()
    except EmailNotValidError as error:
        raise click.ClickException("Enter a valid email address.") from error

    existing = db.session.scalar(
        select(Administrator.id).where(Administrator.email == email)
    )
    if existing is not None:
        raise click.ClickException("This account is already an administrator.")

    full_name = click.prompt("Administrator full name")
    password = click.prompt(
        "Administrator password",
        hide_input=True,
        confirmation_prompt=True,
    )
    try:
        administrator = provision_administrator(full_name, email, password)
    except AuthError as error:
        raise click.ClickException(str(error)) from error
    click.echo(
        f"Created active administrator account for {administrator.email}."
    )


@admin_cli.command("grant-superadmin")
def grant_superadministrator():
    """Grant SuperAdmin access to an existing active administrator."""
    try:
        email = validate_email(
            normalize_email(click.prompt("Administrator email")),
            check_deliverability=False,
        ).normalized.casefold()
    except EmailNotValidError as error:
        raise click.ClickException("Enter a valid email address.") from error

    administrator = db.session.scalar(
        select(Administrator).where(Administrator.email == email)
    )
    if administrator is None or not administrator.is_active:
        raise click.ClickException(
            "Only an existing active administrator can be granted SuperAdmin access."
        )
    if administrator.is_super_admin:
        raise click.ClickException("This account is already a SuperAdmin.")
    if not click.confirm(
        f"Grant SuperAdmin access to {administrator.email}?",
        default=False,
    ):
        raise click.Abort()
    administrator.role = "superadmin"
    record_auth_event(
        "superadministrator_granted",
        administrator=administrator,
    )
    db.session.commit()
    click.echo(f"Granted SuperAdmin access to {administrator.email}.")

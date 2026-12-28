import smtplib
from dataclasses import dataclass
from email.message import EmailMessage as MIMEEmailMessage
from email.utils import formataddr
from typing import Protocol

from flask import current_app
from email_validator import EmailNotValidError, validate_email
from sqlalchemy import event, select, update
from sqlalchemy.orm import Session as SQLAlchemySession

from app.extensions import db
from app.models.email_infrastructure import EmailInfrastructureSettings, EmailOutbox
from app.services.email_infrastructure import (
    decrypt_email_value,
    email_delivery_configured,
    encrypt_email_value,
    get_stored_smtp_settings,
    mark_email_delivery_active,
    mark_email_delivery_error,
)


@dataclass(frozen=True)
class OutgoingEmail:
    recipient: str
    subject: str
    body: str


@dataclass(frozen=True)
class EmailDeliveryResult:
    status: str
    error_code: str | None = None


class EmailProvider(Protocol):
    def send(self, message: OutgoingEmail) -> None:
        ...


class EmailDeliveryError(RuntimeError):
    pass


class SMTPEmailProvider:
    def __init__(self, settings=None):
        self.settings = settings

    def _setting(self, name, config_name=None, default=None):
        if self.settings is not None:
            return self.settings.get(name, default)
        return current_app.config.get(config_name or name, default)

    def send(self, message: OutgoingEmail) -> None:
        host = self._setting("host", "SMTP_HOST")
        if not host:
            raise EmailDeliveryError("SMTP is not configured")

        sender_email = self._setting("sender_email", "MAIL_FROM")
        sender_name = self._setting("sender_name")
        sender = (
            formataddr((sender_name, sender_email))
            if sender_name and sender_email
            else sender_email
        )
        email = MIMEEmailMessage()
        email["Subject"] = message.subject
        email["From"] = sender
        email["To"] = message.recipient
        email.set_content(message.body)

        port = self._setting("port", "SMTP_PORT", 587)
        timeout = current_app.config.get("SMTP_TIMEOUT", 10)
        use_ssl = self._setting("use_ssl", "SMTP_USE_SSL", False)
        use_tls = self._setting("use_tls", "SMTP_USE_TLS", True)
        client_type = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
        try:
            with client_type(host, port, timeout=timeout) as client:
                if use_tls and not use_ssl:
                    client.starttls()
                username = self._setting("username", "SMTP_USERNAME")
                if username:
                    client.login(username, self._setting("password", "SMTP_PASSWORD", ""))
                refused = client.send_message(email)
                if refused:
                    raise EmailDeliveryError("Email server refused the recipient")
        except (OSError, smtplib.SMTPException) as error:
            raise EmailDeliveryError("Email delivery failed") from error


def _configured_provider(session):
    settings = session.get(EmailInfrastructureSettings, 1)
    if settings is not None and settings.status == "DISABLED":
        return None
    if (
        settings is not None
        and settings.status != "NOT_CONFIGURED"
        and not (settings.interface_enabled and settings.delivery_enabled)
    ):
        return None
    provider = current_app.extensions.get("email_provider")
    if provider is not None:
        return provider
    stored_settings = get_stored_smtp_settings(session)
    if stored_settings is not None:
        return SMTPEmailProvider(stored_settings)
    if (
        current_app.config.get("EMAIL_INFRASTRUCTURE_ENABLED")
        and current_app.config.get("EMAIL_DELIVERY_ENABLED")
        and current_app.config.get("SMTP_HOST")
    ):
        return SMTPEmailProvider()
    return None


def queue_email(
    recipient: str,
    subject: str,
    body: str,
    *,
    user_id=None,
    dedupe_key=None,
):
    if not isinstance(recipient, str) or not recipient.strip() or len(recipient) > 254:
        raise ValueError("Email recipient must contain 1 to 254 characters.")
    try:
        recipient = validate_email(
            recipient.strip(), check_deliverability=False
        ).normalized
    except EmailNotValidError as error:
        raise ValueError("Email recipient must be a valid email address.") from error
    if (
        not isinstance(subject, str)
        or not subject.strip()
        or len(subject) > 200
        or "\r" in subject
        or "\n" in subject
    ):
        raise ValueError("Email subject must contain 1 to 200 characters without newlines.")
    if not isinstance(body, str) or not body or len(body) > 100_000:
        raise ValueError("Email body must contain 1 to 100000 characters.")
    if dedupe_key is not None:
        if not isinstance(dedupe_key, str) or not dedupe_key or len(dedupe_key) > 180:
            raise ValueError("Email dedupe keys must contain 1 to 180 characters.")
        existing = db.session.scalar(
            select(EmailOutbox).where(EmailOutbox.dedupe_key == dedupe_key)
        )
        if existing is not None:
            db.session.info.setdefault("email_outbox_ids", set()).add(existing.id)
            return existing

    outbox = EmailOutbox(
        user_id=user_id,
        recipient=recipient.strip(),
        subject=subject.strip(),
        body_encrypted=encrypt_email_value(body),
        dedupe_key=dedupe_key,
    )
    db.session.add(outbox)
    db.session.flush()
    db.session.info.setdefault("email_outbox_ids", set()).add(outbox.id)
    return outbox


def send_email(recipient: str, subject: str, body: str, *, user_id=None):
    outbox = queue_email(
        recipient,
        subject,
        body,
        user_id=user_id,
    )
    db.session.commit()
    db.session.refresh(outbox)
    return EmailDeliveryResult(
        status=outbox.status,
        error_code=outbox.last_error_code,
    )


def retry_email_outbox(outbox_id, *, actor=None):
    outbox = db.session.get(EmailOutbox, outbox_id)
    if (
        outbox is None
        or outbox.status != "queued"
        or outbox.last_error_code is None
        or _configured_provider(db.session) is None
    ):
        return None

    attempt_count = outbox.attempt_count
    retry = db.session.execute(
        update(EmailOutbox)
        .where(
            EmailOutbox.id == outbox_id,
            EmailOutbox.status == "queued",
            EmailOutbox.last_error_code.is_not(None),
            EmailOutbox.attempt_count == attempt_count,
        )
        .values(last_error_code=None)
        .execution_options(synchronize_session="fetch")
    )
    if retry.rowcount != 1:
        db.session.rollback()
        return None

    db.session.info.setdefault("email_outbox_ids", set()).add(outbox.id)
    if actor is not None:
        from app.auth.services import record_auth_event
        from app.models.identity import Administrator

        if isinstance(actor, Administrator):
            record_auth_event(
                "email_delivery_retry_requested",
                administrator=actor,
            )
        else:
            record_auth_event("email_delivery_retry_requested", user=actor)
    db.session.commit()
    db.session.refresh(outbox)
    return EmailDeliveryResult(
        status=outbox.status,
        error_code=outbox.last_error_code,
    )


def email_retry_is_available():
    return _configured_provider(db.session) is not None


def _development_console_enabled():
    return bool(
        current_app.config.get("EMAIL_CONSOLE_OUTPUT")
        and current_app.config.get("ENV") == "development"
    )


def _dispatch_outbox(ids):
    with SQLAlchemySession(bind=db.engine) as session:
        messages = session.scalars(
            select(EmailOutbox).where(
                EmailOutbox.id.in_(ids),
                EmailOutbox.status == "queued",
            )
        ).all()
        if not messages:
            return
        provider = _configured_provider(session)
        if provider is None:
            if _development_console_enabled():
                for record in messages:
                    try:
                        body = decrypt_email_value(record.body_encrypted)
                    except RuntimeError:
                        current_app.logger.error(
                            "Queued development email %s could not be decrypted.",
                            record.id,
                        )
                        continue
                    current_app.logger.info(
                        "Development email recipient=%s subject=%s\n%s",
                        record.recipient,
                        record.subject,
                        body,
                    )
            return

        for record in messages:
            try:
                body = decrypt_email_value(record.body_encrypted)
                provider.send(
                    OutgoingEmail(
                        recipient=record.recipient,
                        subject=record.subject,
                        body=body,
                    )
                )
            except (EmailDeliveryError, RuntimeError):
                record.attempt_count += 1
                record.last_error_code = "DELIVERY_FAILED"
                mark_email_delivery_error(record.last_error_code, session=session)
                if current_app.extensions.get("email_provider") is not None:
                    current_app.extensions["email_provider_error"] = True
                current_app.logger.warning(
                    "Email delivery failed for outbox item %s.",
                    record.id,
                )
                continue
            record.status = "sent"
            record.sent_at = db.func.now()
            record.last_error_code = None
            mark_email_delivery_active(session=session)
            if current_app.extensions.get("email_provider") is not None:
                current_app.extensions["email_provider_error"] = False
        session.commit()


@event.listens_for(SQLAlchemySession, "after_commit")
def _dispatch_queued_email(session):
    ids = session.info.pop("email_outbox_ids", set())
    if not ids:
        return
    _dispatch_outbox(ids)


@event.listens_for(SQLAlchemySession, "after_rollback")
def _discard_queued_email(session):
    session.info.pop("email_outbox_ids", None)


def email_delivery_is_available():
    return email_delivery_configured()

import base64
import hashlib
import hmac
import re

from cryptography.fernet import Fernet, InvalidToken
from email_validator import EmailNotValidError, validate_email
from flask import current_app
from sqlalchemy import select

from app.extensions import db
from app.models.email_infrastructure import EmailInfrastructureSettings, EmailOutbox
from app.models.security import ActivityAuditEvent


SMTP_FIELDS = {
    "provider_type",
    "smtp_host",
    "smtp_port",
    "smtp_username",
    "smtp_password",
    "smtp_use_tls",
    "smtp_use_ssl",
    "sender_email",
    "sender_name",
}


def _fernet():
    configured_key = current_app.config.get("EMAIL_CREDENTIAL_ENCRYPTION_KEY")
    try:
        if configured_key:
            key = (
                configured_key.encode("ascii")
                if isinstance(configured_key, str)
                else configured_key
            )
        else:
            secret = current_app.config.get("SECRET_KEY")
            if not isinstance(secret, str) or not secret:
                raise RuntimeError("A SECRET_KEY is required to encrypt email data.")
            key = base64.urlsafe_b64encode(
                hmac.new(
                    secret.encode("utf-8"),
                    b"nkabom-email-infrastructure-v1",
                    hashlib.sha256,
                ).digest()
            )
        return Fernet(key)
    except (TypeError, ValueError, UnicodeError) as error:
        raise RuntimeError(
            "EMAIL_CREDENTIAL_ENCRYPTION_KEY must be a valid Fernet key."
        ) from error


def encrypt_email_value(value):
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_email_value(value):
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError, ValueError) as error:
        raise RuntimeError("Stored email data could not be decrypted.") from error


def _settings(create=False):
    settings = db.session.get(EmailInfrastructureSettings, 1)
    if settings is None and create:
        settings = EmailInfrastructureSettings(id=1)
        db.session.add(settings)
        db.session.flush()
    return settings


def email_interface_enabled():
    settings = _settings()
    return bool(settings and settings.interface_enabled)


def email_delivery_configured():
    provider = current_app.extensions.get("email_provider")
    settings = _settings()
    if settings is not None and settings.status == "DISABLED":
        return False
    if settings is not None and settings.status == "ERROR":
        return False
    if (
        settings is not None
        and settings.status != "NOT_CONFIGURED"
    ):
        return bool(
            settings.interface_enabled
            and settings.delivery_enabled
            and settings.status == "ACTIVE"
            and not current_app.extensions.get("email_provider_error", False)
        )
    if provider is not None:
        return not current_app.extensions.get("email_provider_error", False)
    return bool(
        current_app.config.get("EMAIL_INFRASTRUCTURE_ENABLED")
        and current_app.config.get("EMAIL_DELIVERY_ENABLED")
        and current_app.config.get("SMTP_HOST")
    )


def _has_smtp_configuration(settings):
    return bool(
        settings.smtp_host
        and settings.smtp_port
        and settings.sender_email
        and settings.sender_name
        and (not settings.smtp_username or settings.smtp_password_encrypted)
    )


def email_infrastructure_payload():
    settings = _settings()
    if settings is None:
        legacy_host = current_app.config.get("SMTP_HOST")
        state = (
            "ACTIVE"
            if email_delivery_configured()
            else "CONFIGURED"
            if legacy_host
            else "NOT_CONFIGURED"
        )
        return {
            "interface_enabled": False,
            "email_infrastructure_enabled": email_delivery_configured(),
            "delivery_enabled": email_delivery_configured(),
            "provider_type": "smtp",
            "status": state,
            "smtp_host": "",
            "smtp_port": 587,
            "smtp_username": "",
            "smtp_password_configured": False,
            "smtp_use_tls": bool(current_app.config.get("SMTP_USE_TLS", True)),
            "smtp_use_ssl": bool(current_app.config.get("SMTP_USE_SSL", False)),
            "sender_email": "",
            "sender_name": "",
            "last_error_code": None,
        }
    return {
        "interface_enabled": settings.interface_enabled,
        "email_infrastructure_enabled": email_delivery_configured(),
        "delivery_enabled": settings.delivery_enabled,
        "provider_type": settings.provider_type,
        "status": settings.status,
        "smtp_host": settings.smtp_host or "",
        "smtp_port": settings.smtp_port or 587,
        "smtp_username": settings.smtp_username or "",
        "smtp_password_configured": bool(settings.smtp_password_encrypted),
        "smtp_use_tls": settings.smtp_use_tls,
        "smtp_use_ssl": settings.smtp_use_ssl,
        "sender_email": settings.sender_email or "",
        "sender_name": settings.sender_name or "",
        "last_error_code": settings.last_error_code,
    }


def _record_email_admin_event(actor, event_type):
    from app.auth.services import record_auth_event

    record_auth_event(event_type, administrator=actor)


def _record_system_setting_change(actor, event_type, setting, previous, current):
    db.session.add(
        ActivityAuditEvent(
            administrator_id=actor.id,
            event_type=event_type,
            target_type="system_setting",
            target_id=1,
            details={
                "setting": setting,
                "previous": previous,
                "current": current,
            },
        )
    )


def _queue_pending_outbox():
    pending_ids = db.session.scalars(
        select(EmailOutbox.id).where(EmailOutbox.status == "queued")
    ).all()
    if pending_ids:
        db.session.info.setdefault("email_outbox_ids", set()).update(pending_ids)


def set_email_interface_enabled(actor, enabled):
    if not isinstance(enabled, bool):
        raise ValueError("The email infrastructure feature flag must be a boolean.")
    settings = _settings()
    previous_interface_enabled = bool(settings and settings.interface_enabled)
    previous_delivery_enabled = email_delivery_configured()
    if settings is not None and settings.interface_enabled == enabled and (
        enabled or not settings.delivery_enabled
    ):
        return settings
    if settings is None and not enabled and not previous_delivery_enabled:
        return None
    if not enabled and previous_delivery_enabled:
        from app.auth.services import configured_email_verification_required

        if configured_email_verification_required():
            raise ValueError(
                "Disable the email verification policy before disabling email delivery."
            )
    if settings is None:
        settings = _settings(create=True)
    settings.interface_enabled = enabled
    if not enabled and previous_delivery_enabled:
        settings.delivery_enabled = False
        settings.status = "DISABLED"
    settings.last_error_code = None
    settings.updated_by_id = actor.id
    _record_email_admin_event(
        actor,
        "email_infrastructure_enabled" if enabled else "email_infrastructure_disabled",
    )
    if previous_interface_enabled != enabled:
        _record_system_setting_change(
            actor,
            "email_interface_setting_updated",
            "email_settings_interface_enabled",
            previous_interface_enabled,
            enabled,
        )
    current_delivery_enabled = email_delivery_configured()
    if previous_delivery_enabled != current_delivery_enabled:
        _record_system_setting_change(
            actor,
            "email_delivery_setting_updated",
            "email_delivery_enabled",
            previous_delivery_enabled,
            current_delivery_enabled,
        )
    db.session.commit()
    return settings


def set_email_delivery_enabled(actor, enabled):
    if not isinstance(enabled, bool):
        raise ValueError("Email delivery enabled must be a boolean.")
    if enabled:
        return update_email_settings(actor, {"delivery_enabled": True})

    was_delivery_enabled = email_delivery_configured()
    from app.auth.services import configured_email_verification_required

    if was_delivery_enabled and configured_email_verification_required():
        raise ValueError(
            "Disable the email verification policy before disabling email delivery."
        )
    settings = _settings()
    previous_setting = (
        bool(settings.delivery_enabled)
        if settings is not None
        else was_delivery_enabled
    )
    if settings is None:
        if not was_delivery_enabled:
            return None
        settings = _settings(create=True)
    elif not settings.delivery_enabled and not was_delivery_enabled:
        return settings
    settings.delivery_enabled = False
    settings.status = "DISABLED"
    settings.last_error_code = None
    settings.updated_by_id = actor.id
    _record_email_admin_event(actor, "email_infrastructure_disabled")
    if previous_setting:
        _record_system_setting_change(
            actor,
            "email_delivery_setting_updated",
            "email_delivery_enabled",
            previous_setting,
            False,
        )
    db.session.commit()
    return settings


def _validate_payload(payload):
    if not isinstance(payload, dict):
        raise ValueError("Email settings must be a JSON object.")
    allowed = SMTP_FIELDS | {"delivery_enabled"}
    if set(payload) - allowed:
        raise ValueError("The request contains unsupported email settings.")

    result = {}
    if "provider_type" in payload:
        provider_type = payload["provider_type"]
        if provider_type != "smtp":
            raise ValueError("Only the SMTP provider is currently available.")
        result["provider_type"] = provider_type
    if "smtp_host" in payload:
        host = payload["smtp_host"]
        if not isinstance(host, str) or len(host.strip()) > 255:
            raise ValueError("SMTP host must be a string of at most 255 characters.")
        host = host.strip()
        if host and (re.search(r"\s", host) or "/" in host or "\\" in host):
            raise ValueError("Enter a valid SMTP hostname.")
        result["smtp_host"] = host or None
    if "smtp_port" in payload:
        port = payload["smtp_port"]
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("SMTP port must be an integer between 1 and 65535.")
        result["smtp_port"] = port
    if "smtp_username" in payload:
        username = payload["smtp_username"]
        if not isinstance(username, str) or len(username.strip()) > 254:
            raise ValueError("SMTP username must be at most 254 characters.")
        result["smtp_username"] = username.strip() or None
    if "smtp_password" in payload:
        password = payload["smtp_password"]
        if not isinstance(password, str) or len(password) > 1024:
            raise ValueError("SMTP password must be a string of at most 1024 characters.")
        result["smtp_password"] = password
    for field in ("smtp_use_tls", "smtp_use_ssl", "delivery_enabled"):
        if field in payload:
            value = payload[field]
            if not isinstance(value, bool):
                raise ValueError(f"{field} must be a boolean.")
            result[field] = value
    if result.get("smtp_use_tls") and result.get("smtp_use_ssl"):
        raise ValueError("Choose either SMTP TLS or SMTP SSL, not both.")
    if "sender_email" in payload:
        address = payload["sender_email"]
        if not isinstance(address, str) or len(address.strip()) > 254:
            raise ValueError("Sender email must be at most 254 characters.")
        if address.strip():
            try:
                address = validate_email(
                    address.strip(), check_deliverability=False
                ).normalized
            except EmailNotValidError as error:
                raise ValueError("Enter a valid sender email address.") from error
        result["sender_email"] = address.strip() or None
    if "sender_name" in payload:
        name = payload["sender_name"]
        if not isinstance(name, str) or len(name.strip()) > 120:
            raise ValueError("Sender name must be at most 120 characters.")
        result["sender_name"] = name.strip() or None
    return result


def update_email_settings(actor, payload):
    if not email_interface_enabled():
        raise ValueError("Email infrastructure settings are not enabled.")
    updates = _validate_payload(payload)
    settings = _settings(create=True)
    previous_delivery_enabled = bool(settings.delivery_enabled)
    safe_audit_fields = {
        "provider_type",
        "smtp_host",
        "smtp_port",
        "smtp_use_tls",
        "smtp_use_ssl",
        "sender_email",
        "sender_name",
        "delivery_enabled",
    }
    previous_values = {
        field: getattr(settings, field)
        for field in safe_audit_fields
    }
    previous_username = settings.smtp_username
    previous_credential_configured = bool(settings.smtp_password_encrypted)
    would_disable_delivery = previous_delivery_enabled and (
        ("delivery_enabled" in updates and not updates["delivery_enabled"])
        or (
            "delivery_enabled" not in updates
            and bool(set(updates) - {"delivery_enabled"})
        )
    )
    if would_disable_delivery:
        from app.auth.services import configured_email_verification_required

        if configured_email_verification_required():
            raise ValueError(
                "Disable the email verification policy before changing settings "
                "that disable email delivery."
            )
    for field, value in updates.items():
        if field == "smtp_password":
            if value:
                settings.smtp_password_encrypted = encrypt_email_value(value)
        elif field != "delivery_enabled":
            setattr(settings, field, value)

    if settings.smtp_use_tls and settings.smtp_use_ssl:
        raise ValueError("Choose either SMTP TLS or SMTP SSL, not both.")
    if "delivery_enabled" in updates and updates["delivery_enabled"]:
        if not _has_smtp_configuration(settings):
            raise ValueError(
                "Complete SMTP host, port, sender details, and authenticated credentials before activation."
            )
        settings.delivery_enabled = True
        settings.status = "ACTIVE"
        _queue_pending_outbox()
    elif "delivery_enabled" in updates and not updates["delivery_enabled"]:
        settings.delivery_enabled = False
        settings.status = "DISABLED"
    elif set(updates) - {"delivery_enabled"}:
        settings.delivery_enabled = False
        settings.status = (
            "CONFIGURED" if _has_smtp_configuration(settings) else "NOT_CONFIGURED"
        )
    settings.last_error_code = None
    settings.updated_by_id = actor.id
    _record_email_admin_event(actor, "email_infrastructure_settings_updated")
    changed_fields = {
        field
        for field, value in updates.items()
        if field in safe_audit_fields and previous_values[field] != value
    }
    if "smtp_username" in updates and previous_username != updates["smtp_username"]:
        changed_fields.add("smtp_username")
    credential_replaced = bool(updates.get("smtp_password"))
    if credential_replaced:
        changed_fields.add("smtp_credential")
    if changed_fields:
        safe_before = {
            field: previous_values[field]
            for field in sorted(changed_fields & safe_audit_fields)
        }
        safe_after = {
            field: getattr(settings, field)
            for field in sorted(changed_fields & safe_audit_fields)
        }
        if "smtp_credential" in changed_fields:
            safe_before["smtp_credential_configured"] = previous_credential_configured
            safe_after["smtp_credential_configured"] = True
        db.session.add(
            ActivityAuditEvent(
                administrator_id=actor.id,
                event_type="email_infrastructure_configuration_updated",
                target_type="system_setting",
                target_id=1,
                details={
                    "settings_changed": sorted(changed_fields),
                    "previous": safe_before,
                    "current": safe_after,
                },
            )
        )
    if previous_delivery_enabled != bool(settings.delivery_enabled):
        _record_system_setting_change(
            actor,
            "email_delivery_setting_updated",
            "email_delivery_enabled",
            previous_delivery_enabled,
            bool(settings.delivery_enabled),
        )
    db.session.commit()
    return settings


def mark_email_delivery_error(error_code, session=None):
    session = session or db.session
    settings = session.get(EmailInfrastructureSettings, 1)
    if settings is None:
        return
    settings.status = "ERROR"
    settings.last_error_code = str(error_code)[:64]


def mark_email_delivery_active(session=None):
    session = session or db.session
    settings = session.get(EmailInfrastructureSettings, 1)
    if settings is None:
        return
    settings.status = "ACTIVE"
    settings.last_error_code = None


def get_stored_smtp_settings(session):
    settings = session.get(EmailInfrastructureSettings, 1)
    if (
        settings is None
        or not settings.interface_enabled
        or not settings.delivery_enabled
        or settings.provider_type != "smtp"
    ):
        return None
    return {
        "host": settings.smtp_host,
        "port": settings.smtp_port,
        "username": settings.smtp_username,
        "password": (
            decrypt_email_value(settings.smtp_password_encrypted)
            if settings.smtp_password_encrypted
            else ""
        ),
        "use_tls": settings.smtp_use_tls,
        "use_ssl": settings.smtp_use_ssl,
        "sender_email": settings.sender_email,
        "sender_name": settings.sender_name,
    }

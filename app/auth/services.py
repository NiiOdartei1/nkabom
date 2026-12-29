import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from email_validator import EmailNotValidError, validate_email
from flask import current_app, has_request_context, request
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.identity import (
    Administrator,
    AuthAuditEvent,
    AuthLoginAttempt,
    EmailVerificationToken,
    PasswordResetToken,
    User,
)
from app.models.email_verification import (
    EmailVerificationPolicy,
    UserEmailVerificationState,
)
from app.models.security import ActivityAuditEvent


_password_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
)
_dummy_password_hash = None


class AuthError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def utc_now():
    return datetime.now(timezone.utc)


def normalize_email(email):
    return email.strip().casefold() if isinstance(email, str) else ""


def _fingerprint(value):
    key = current_app.config["SECRET_KEY"].encode("utf-8")
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).hexdigest()


def _source_address():
    if not has_request_context():
        return "unknown"
    return request.remote_addr or "unknown"


def record_auth_event(event_type, user=None, administrator=None, email=None):
    if user is not None and administrator is not None:
        raise ValueError("An authentication audit event can have only one account actor.")
    source = _source_address()
    actor = administrator if administrator is not None else user
    subject_email = email or (actor.email if actor is not None else None)
    db.session.add(
        AuthAuditEvent(
            event_type=event_type,
            user_id=user.id if user is not None else None,
            administrator_id=(
                administrator.id if administrator is not None else None
            ),
            subject_fingerprint=(
                _fingerprint(normalize_email(subject_email)) if subject_email else None
            ),
            source_fingerprint=_fingerprint(source),
        )
    )


def _validated_account_identity(full_name, email):
    name = full_name.strip() if isinstance(full_name, str) else ""
    if not name or len(name) > 120:
        raise AuthError("INVALID_NAME", "Enter a valid full name.")
    try:
        normalized_email = validate_email(
            normalize_email(email or ""),
            check_deliverability=False,
        ).normalized.casefold()
    except EmailNotValidError:
        raise AuthError("INVALID_EMAIL", "Enter a valid email address.")
    return name, normalized_email


def _new_token():
    return secrets.token_urlsafe(32)


def _token_digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def configured_email_verification_required():
    policy = db.session.get(EmailVerificationPolicy, 1)
    if policy is not None:
        return policy.required
    return bool(current_app.config.get("EMAIL_VERIFICATION_REQUIRED", False))


def _verification_channel_available():
    from app.services.email_service import email_delivery_is_available

    return bool(
        email_delivery_is_available()
        or (
            current_app.config.get("ENV") == "development"
            and current_app.config.get("EMAIL_CONSOLE_OUTPUT")
        )
    )


def email_verification_policy_payload():
    configured_required = configured_email_verification_required()
    infrastructure_enabled = _verification_channel_available()
    email_infrastructure_enabled = False
    if infrastructure_enabled:
        from app.services.email_service import email_delivery_is_available

        email_infrastructure_enabled = email_delivery_is_available()
    effective_required = configured_required and infrastructure_enabled
    warning = (
        "Email verification is configured as required, but email delivery is "
        "unavailable and no alternative verification channel is configured. "
        "Verification is not being enforced until a channel is available."
        if configured_required and not infrastructure_enabled
        else None
    )
    if warning:
        current_app.logger.warning(warning)
    return {
        "email_infrastructure_enabled": email_infrastructure_enabled,
        "verification_channel_available": infrastructure_enabled,
        "email_verification_required": configured_required,
        "effective_email_verification_required": effective_required,
        "warning": warning,
    }


def set_email_verification_policy(actor, required):
    if not isinstance(required, bool):
        raise ValueError("Email verification required must be a boolean.")
    if required and not _verification_channel_available():
        raise ValueError(
            "Email verification cannot be required while email delivery is "
            "disabled or unavailable. Configure and activate email delivery first."
        )

    policy = db.session.get(EmailVerificationPolicy, 1)
    current_value = (
        policy.required
        if policy is not None
        else configured_email_verification_required()
    )
    if current_value == required:
        return email_verification_policy_payload()
    if policy is None:
        policy = EmailVerificationPolicy(id=1, required=required)
        db.session.add(policy)
    else:
        policy.required = required
    policy.updated_by_id = actor.id
    db.session.add(
        ActivityAuditEvent(
            administrator_id=actor.id,
            event_type="email_verification_policy_updated",
            target_type="system_setting",
            target_id=1,
            details={
                "setting": "email_verification_required",
                "previous": current_value,
                "current": required,
            },
        )
    )
    db.session.commit()
    return email_verification_policy_payload()


def _verification_state_row(user):
    return db.session.get(UserEmailVerificationState, user.id)


def get_user_email_verification_state(user):
    if user.email_verified_at is not None:
        return "VERIFIED"
    state = _verification_state_row(user)
    return state.state if state is not None else "PENDING"


def user_session_is_allowed(user):
    if not user.is_active:
        return False
    if get_user_email_verification_state(user) in {"VERIFIED", "NOT_REQUIRED"}:
        return True
    return not email_verification_policy_payload()[
        "effective_email_verification_required"
    ]


def _set_user_email_verification_state(user, value):
    state = _verification_state_row(user)
    if state is None:
        state = UserEmailVerificationState(user_id=user.id, state=value)
        db.session.add(state)
    else:
        state.state = value
    return state


def is_user_verification_allowed(user):
    if user.suspended_at is not None:
        return False
    if user.email_verified_at is not None:
        state = _verification_state_row(user)
        if state is None or state.state != "VERIFIED":
            _set_user_email_verification_state(user, "VERIFIED")
        return user.account_active

    state_row = _verification_state_row(user)
    state = state_row.state if state_row is not None else "PENDING"
    if state == "NOT_REQUIRED":
        return user.account_active
    if email_verification_policy_payload()["effective_email_verification_required"]:
        return False

    _set_user_email_verification_state(user, "NOT_REQUIRED")
    if not user.account_active:
        # Legacy registrations were inactive solely while awaiting verification.
        # Moderation deactivation also sets suspended_at and is rejected above.
        user.account_active = True
    record_auth_event("email_verification_not_required", user=user)
    return True


def _password_hash(password):
    _validate_password(password)
    return _password_hasher.hash(password)


def _validate_password(password):
    if not isinstance(password, str) or len(password) < 12 or len(password) > 128:
        raise AuthError(
            "INVALID_PASSWORD",
            "Password must be between 12 and 128 characters.",
        )


def register_user(full_name, email, password):
    name, normalized_email = _validated_account_identity(full_name, email)

    if db.session.scalar(select(User.id).where(User.email == normalized_email)) is not None:
        raise AuthError("EMAIL_IN_USE", "An account with that email already exists.", 409)

    verification_required = email_verification_policy_payload()[
        "effective_email_verification_required"
    ]
    user = User(
        email=normalized_email,
        full_name=name,
        password_hash=_password_hash(password),
        account_active=True,
    )
    token = _new_token() if verification_required else None
    try:
        db.session.add(user)
        db.session.flush()
        from app.models.communication import UserDashboardPreference

        db.session.add(UserDashboardPreference(user_id=user.id))
        db.session.add(
            UserEmailVerificationState(
                user_id=user.id,
                state="PENDING" if verification_required else "NOT_REQUIRED",
            )
        )
        from app.profiles.services import get_or_create_profile

        get_or_create_profile(user, commit=False)
        if token is not None:
            db.session.add(
                EmailVerificationToken(
                    user_id=user.id,
                    token_hash=_token_digest(token),
                    expires_at=utc_now()
                    + timedelta(
                        seconds=current_app.config[
                            "EMAIL_VERIFICATION_TOKEN_TTL_SECONDS"
                        ]
                    ),
                )
            )
        record_auth_event("registration_created", user=user)
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise AuthError("EMAIL_IN_USE", "An account with that email already exists.", 409) from error
    return user, token


def provision_administrator(full_name, email, password, *, superadmin=False):
    name, normalized_email = _validated_account_identity(full_name, email)
    if db.session.scalar(
        select(Administrator.id).where(Administrator.email == normalized_email)
    ) is not None:
        raise AuthError("EMAIL_IN_USE", "An account with that email already exists.", 409)
    if not isinstance(superadmin, bool):
        raise AuthError("INVALID_ADMIN_ROLE", "Administrator role must be a boolean.")

    administrator = Administrator(
        email=normalized_email,
        full_name=name,
        password_hash=_password_hash(password),
        account_active=True,
        role="superadmin" if superadmin else "admin",
    )
    try:
        db.session.add(administrator)
        db.session.flush()
        record_auth_event(
            "superadministrator_bootstrapped" if superadmin else "administrator_created",
            administrator=administrator,
        )
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise AuthError("EMAIL_IN_USE", "An account with that email already exists.", 409) from error
    return administrator


def _rate_limit_keys(email):
    return _fingerprint(normalize_email(email)), _fingerprint(_source_address())


def _record_login_failure(email, email_key, source_key, event_type="login_failed"):
    now = utc_now()
    db.session.add(
        AuthLoginAttempt(
            email_fingerprint=email_key,
            source_fingerprint=source_key,
            created_at=now,
        )
    )
    retention = now - timedelta(
        seconds=current_app.config["AUTH_LOGIN_ATTEMPT_RETENTION_SECONDS"]
    )
    db.session.execute(
        delete(AuthLoginAttempt).where(AuthLoginAttempt.created_at < retention)
        .execution_options(synchronize_session=False)
    )
    record_auth_event(event_type, email=email)
    db.session.commit()


def _check_login_rate_limit(normalized_email):
    email_key, source_key = _rate_limit_keys(normalized_email)
    cutoff = utc_now() - timedelta(
        seconds=current_app.config["AUTH_LOGIN_WINDOW_SECONDS"]
    )
    attempts = db.session.scalar(
        select(func.count(AuthLoginAttempt.id)).where(
            or_(
                AuthLoginAttempt.email_fingerprint == email_key,
                AuthLoginAttempt.source_fingerprint == source_key,
            ),
            AuthLoginAttempt.created_at >= cutoff,
        )
    )
    if attempts >= current_app.config["AUTH_LOGIN_MAX_ATTEMPTS"]:
        record_auth_event("login_rate_limited", email=normalized_email)
        db.session.commit()
        raise AuthError("RATE_LIMITED", "Too many sign-in attempts. Try again later.", 429)
    return email_key, source_key


def _authenticate_account(email, password, model, *, administrator=False):
    global _dummy_password_hash

    normalized_email = normalize_email(email or "")
    email_key, source_key = _check_login_rate_limit(normalized_email)
    if not isinstance(password, str) or len(password) > 128:
        _record_login_failure(normalized_email, email_key, source_key)
        raise AuthError("INVALID_CREDENTIALS", "Email or password is incorrect.", 401)

    account = db.session.scalar(select(model).where(model.email == normalized_email))
    valid_password = False
    candidate_password = password
    password_hash = account.password_hash if account is not None else None
    if password_hash is None:
        if _dummy_password_hash is None:
            _dummy_password_hash = _password_hasher.hash("Nkabom dummy password hash")
        password_hash = _dummy_password_hash
    try:
        password_matches = _password_hasher.verify(password_hash, candidate_password)
        valid_password = account is not None and password_matches
    except VerificationError:
        valid_password = False

    if not valid_password:
        _record_login_failure(normalized_email, email_key, source_key)
        raise AuthError("INVALID_CREDENTIALS", "Email or password is incorrect.", 401)

    verification_allowed = (
        is_user_verification_allowed(account) if not administrator else True
    )
    available = account.is_active and verification_allowed
    if not available:
        _record_login_failure(
            normalized_email,
            email_key,
            source_key,
            event_type="login_inactive_or_suspended",
        )
        raise AuthError(
            "ACCOUNT_UNAVAILABLE",
            (
                "This administrator account is not available for sign-in."
                if administrator
                else "This account is not available for sign-in. Verify your email or contact support."
            ),
            403,
        )

    if _password_hasher.check_needs_rehash(account.password_hash):
        account.password_hash = _password_hasher.hash(candidate_password)
    if administrator:
        record_auth_event("login_succeeded", administrator=account)
    else:
        from app.profiles.services import get_or_create_profile

        get_or_create_profile(account, commit=False)
        record_auth_event("login_succeeded", user=account)
    db.session.commit()
    return account


def authenticate_user(email, password):
    return _authenticate_account(email, password, User)


def authenticate_administrator(email, password):
    return _authenticate_account(email, password, Administrator, administrator=True)


def record_logout(account):
    if isinstance(account, Administrator):
        record_auth_event("logout_succeeded", administrator=account)
    else:
        record_auth_event("logout_succeeded", user=account)
    db.session.commit()


def issue_email_verification(user):
    if (
        user.email_verified_at is not None
        or get_user_email_verification_state(user) == "NOT_REQUIRED"
        or not email_verification_policy_payload()[
            "effective_email_verification_required"
        ]
    ):
        return None
    now = utc_now()
    db.session.execute(
        update(EmailVerificationToken)
        .where(
            EmailVerificationToken.user_id == user.id,
            EmailVerificationToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    token = _new_token()
    db.session.add(
        EmailVerificationToken(
            user_id=user.id,
            token_hash=_token_digest(token),
            expires_at=now
            + timedelta(seconds=current_app.config["EMAIL_VERIFICATION_TOKEN_TTL_SECONDS"]),
        )
    )
    record_auth_event("verification_email_requested", user=user)
    db.session.commit()
    return token


def verify_email_token(token):
    now = utc_now()
    digest = _token_digest(token or "")
    token_row = db.session.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.token_hash == digest,
            EmailVerificationToken.used_at.is_(None),
            EmailVerificationToken.expires_at > now,
        )
    )
    if token_row is None:
        record_auth_event("email_verification_rejected")
        db.session.commit()
        raise AuthError("INVALID_TOKEN", "This verification link is invalid or expired.", 400)

    result = db.session.execute(
        update(EmailVerificationToken)
        .where(
            EmailVerificationToken.id == token_row.id,
            EmailVerificationToken.used_at.is_(None),
            EmailVerificationToken.expires_at > now,
        )
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.session.rollback()
        raise AuthError("INVALID_TOKEN", "This verification link is invalid or expired.", 400)

    user = db.session.get(User, token_row.user_id)
    user.email_verified_at = now
    user.account_active = True
    _set_user_email_verification_state(user, "VERIFIED")
    record_auth_event("email_verified", user=user)
    db.session.commit()
    return user


def request_password_reset(email):
    normalized_email = normalize_email(email or "")
    user = db.session.scalar(select(User).where(User.email == normalized_email))
    verification_allowed = (
        is_user_verification_allowed(user) if user is not None else False
    )
    if user is None or not verification_allowed or not user.is_active:
        record_auth_event(
            "password_reset_requested",
            user=user,
            email=normalized_email,
        )
        db.session.commit()
        return None

    record_auth_event("password_reset_requested", user=user, email=normalized_email)
    now = utc_now()
    db.session.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    token = _new_token()
    db.session.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=_token_digest(token),
            expires_at=now
            + timedelta(seconds=current_app.config["PASSWORD_RESET_TOKEN_TTL_SECONDS"]),
        )
    )
    db.session.commit()
    return user, token


def reset_password(token, new_password):
    _validate_password(new_password)
    now = utc_now()
    digest = _token_digest(token or "")
    token_row = db.session.scalar(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == digest,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > now,
        )
    )
    if token_row is None:
        record_auth_event("password_reset_rejected")
        db.session.commit()
        raise AuthError("INVALID_TOKEN", "This reset link is invalid or expired.", 400)

    result = db.session.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.id == token_row.id,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > now,
        )
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.session.rollback()
        raise AuthError("INVALID_TOKEN", "This reset link is invalid or expired.", 400)

    user = db.session.get(User, token_row.user_id)
    verification_allowed = (
        is_user_verification_allowed(user) if user is not None else False
    )
    if user is None or not verification_allowed or not user.is_active:
        db.session.rollback()
        raise AuthError("INVALID_TOKEN", "This reset link is invalid or expired.", 400)
    user.password_hash = _password_hasher.hash(new_password)
    user.auth_version += 1
    record_auth_event("password_reset_completed", user=user)

    # Revoke all active mobile sessions when password is reset
    from app.mobile_auth.services import revoke_all_mobile_sessions

    revoke_all_mobile_sessions(user, reason="password_reset")

    from app.services.notification_service import notify

    notify(
        user.id,
        None,
        "password_reset_completed",
        "security",
        user.id,
        "Your account password was reset.",
        dedupe_key=f"password-reset:{token_row.id}",
    )
    db.session.commit()
    return user

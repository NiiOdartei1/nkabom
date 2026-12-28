import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from flask import current_app, has_request_context, request
from sqlalchemy import select, update

from app.auth.services import (
    AuthError,
    record_auth_event,
    utc_now,
)
from app.extensions import db
from app.models.identity import MobileSession, User


def _ensure_utc(dt: datetime) -> datetime:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _token_digest(token: str) -> str:
    if not isinstance(token, str) or not token:
        return ""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _generate_token(prefix: str = "nka") -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"


def _source_ip() -> str:
    if not has_request_context():
        return "127.0.0.1"
    return request.remote_addr or "127.0.0.1"


def _user_agent() -> str:
    if not has_request_context():
        return "NkabomNativeClient"
    return request.headers.get("User-Agent", "NkabomNativeClient")[:255]


def access_token_ttl() -> int:
    return int(current_app.config.get("MOBILE_ACCESS_TOKEN_TTL_SECONDS", 900))


def refresh_token_ttl() -> int:
    return int(current_app.config.get("MOBILE_REFRESH_TOKEN_TTL_SECONDS", 2592000))


def issue_mobile_session(user, device_name=None, device_platform=None, device_id=None):
    if not user.is_active:
        raise AuthError("ACCOUNT_UNAVAILABLE", "Account is not active or available.", 403)

    now = utc_now()
    access_token = _generate_token("nka")
    refresh_token = _generate_token("nkr")
    family_id = str(uuid.uuid4())
    session_id = str(uuid.uuid4())

    session = MobileSession(
        id=session_id,
        user_id=user.id,
        family_id=family_id,
        device_name=(device_name or "Mobile Device")[:120],
        device_platform=(device_platform or "android")[:32],
        device_id=(device_id or None)[:120] if device_id else None,
        access_token_hash=_token_digest(access_token),
        refresh_token_hash=_token_digest(refresh_token),
        access_expires_at=now + timedelta(seconds=access_token_ttl()),
        refresh_expires_at=now + timedelta(seconds=refresh_token_ttl()),
        auth_version=user.auth_version,
        created_at=now,
        last_used_at=now,
        ip_address=_source_ip(),
        user_agent=_user_agent(),
    )

    db.session.add(session)
    record_auth_event("mobile_session_issued", user=user)
    db.session.commit()

    return session, access_token, refresh_token


def refresh_mobile_session(refresh_token: str):
    if not refresh_token or not isinstance(refresh_token, str):
        raise AuthError("INVALID_REFRESH_TOKEN", "Refresh token is required.", 400)

    now = utc_now()
    refresh_hash = _token_digest(refresh_token)

    # Acquire lock on session row to prevent race conditions during concurrent refreshes
    session = db.session.scalar(
        select(MobileSession)
        .where(MobileSession.refresh_token_hash == refresh_hash)
        .with_for_update()
    )

    if session is None:
        record_auth_event("mobile_refresh_rejected")
        db.session.commit()
        raise AuthError("INVALID_REFRESH_TOKEN", "Invalid or expired refresh token.", 401)

    # Reuse Detection: If token is already revoked or replaced, revoke entire token family!
    if session.revoked_at is not None or session.replaced_by_session_id is not None:
        # Security event: Revoke all active sessions in this family
        db.session.execute(
            update(MobileSession)
            .where(
                MobileSession.family_id == session.family_id,
                MobileSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revocation_reason="reuse_detected")
        )
        record_auth_event("mobile_refresh_reuse_detected", user=session.user)
        db.session.commit()
        raise AuthError(
            "REFRESH_TOKEN_REUSE_DETECTED",
            "Security violation: Refresh token reuse detected. All sessions in this family have been revoked.",
            401,
        )

    # Check refresh token expiration
    if _ensure_utc(session.refresh_expires_at) <= now:
        session.revoked_at = now
        session.revocation_reason = "expired"
        record_auth_event("mobile_refresh_expired", user=session.user)
        db.session.commit()
        raise AuthError("REFRESH_TOKEN_EXPIRED", "Refresh token has expired. Please sign in again.", 401)

    user = session.user
    if user is None or not user.is_active or user.auth_version != session.auth_version:
        session.revoked_at = now
        session.revocation_reason = "account_invalid"
        record_auth_event("mobile_refresh_account_invalid", user=user)
        db.session.commit()
        raise AuthError("ACCOUNT_UNAVAILABLE", "Account is no longer active or auth version changed.", 401)

    # Rotate refresh token atomically
    new_access_token = _generate_token("nka")
    new_refresh_token = _generate_token("nkr")
    new_session_id = str(uuid.uuid4())

    new_session = MobileSession(
        id=new_session_id,
        user_id=user.id,
        family_id=session.family_id,
        device_name=session.device_name,
        device_platform=session.device_platform,
        device_id=session.device_id,
        access_token_hash=_token_digest(new_access_token),
        refresh_token_hash=_token_digest(new_refresh_token),
        access_expires_at=now + timedelta(seconds=access_token_ttl()),
        refresh_expires_at=now + timedelta(seconds=refresh_token_ttl()),
        auth_version=user.auth_version,
        created_at=now,
        last_used_at=now,
        ip_address=_source_ip(),
        user_agent=_user_agent(),
    )

    session.revoked_at = now
    session.revocation_reason = "rotated"
    session.replaced_by_session_id = new_session_id

    db.session.add(new_session)
    record_auth_event("mobile_session_rotated", user=user)
    db.session.commit()

    return new_session, new_access_token, new_refresh_token


def verify_access_token(access_token: str):
    if not access_token or not isinstance(access_token, str):
        raise AuthError("AUTHENTICATION_REQUIRED", "Bearer access token is required.", 401)

    now = utc_now()
    access_hash = _token_digest(access_token)

    session = db.session.scalar(
        select(MobileSession).where(MobileSession.access_token_hash == access_hash)
    )

    if session is None:
        raise AuthError("INVALID_ACCESS_TOKEN", "Access token is invalid.", 401)

    if session.revoked_at is not None:
        raise AuthError("SESSION_REVOKED", "This device session has been revoked.", 401)

    if _ensure_utc(session.access_expires_at) <= now:
        raise AuthError("EXPIRED_ACCESS_TOKEN", "Access token expired. Use refresh token.", 401)

    user = session.user
    if user is None or not user.is_active or user.auth_version != session.auth_version:
        session.revoked_at = now
        session.revocation_reason = "account_invalid"
        db.session.commit()
        raise AuthError("ACCOUNT_UNAVAILABLE", "Account is inactive or session invalidated.", 401)

    session.last_used_at = now
    db.session.commit()

    return user, session


def revoke_mobile_session(session_id: str, user):
    now = utc_now()
    session = db.session.scalar(
        select(MobileSession).where(
            MobileSession.id == session_id,
            MobileSession.user_id == user.id,
            MobileSession.revoked_at.is_(None),
        )
    )
    if session is None:
        raise AuthError("SESSION_NOT_FOUND", "Device session not found or already revoked.", 404)

    session.revoked_at = now
    session.revocation_reason = "user_logout"
    record_auth_event("mobile_session_revoked", user=user)
    db.session.commit()


def revoke_all_mobile_sessions(user, reason: str = "logout_all"):
    now = utc_now()
    db.session.execute(
        update(MobileSession)
        .where(
            MobileSession.user_id == user.id,
            MobileSession.revoked_at.is_(None),
        )
        .values(revoked_at=now, revocation_reason=reason)
    )
    record_auth_event("mobile_all_sessions_revoked", user=user)
    db.session.commit()


def get_active_mobile_sessions(user):
    now = utc_now()
    sessions = db.session.scalars(
        select(MobileSession)
        .where(
            MobileSession.user_id == user.id,
            MobileSession.revoked_at.is_(None),
            MobileSession.refresh_expires_at > now,
        )
        .order_by(MobileSession.last_used_at.desc())
    ).all()
    return [s for s in sessions if _ensure_utc(s.refresh_expires_at) > now]

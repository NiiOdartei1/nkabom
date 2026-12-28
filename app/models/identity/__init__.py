from flask_login import UserMixin
from sqlalchemy import Index, func

from app.extensions import db


class User(UserMixin, db.Model):
    __tablename__ = "users"
    __table_args__ = (Index("ix_users_full_name", "full_name"),)

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(254), nullable=False, unique=True)
    full_name = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    account_active = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    email_verified_at = db.Column(db.DateTime(timezone=True))
    suspended_at = db.Column(db.DateTime(timezone=True))
    auth_version = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    @property
    def is_active(self):
        if not self.account_active or self.suspended_at is not None:
            return False
        if self.email_verified_at is not None:
            return True
        from app.models.email_verification import UserEmailVerificationState

        state = db.session.get(UserEmailVerificationState, self.id)
        return state is not None and state.state == "NOT_REQUIRED"

    def get_id(self):
        return f"{self.id}:{self.auth_version}"


class Administrator(UserMixin, db.Model):
    __tablename__ = "administrators"
    __table_args__ = (
        db.CheckConstraint(
            "role IN ('admin', 'superadmin')",
            name="ck_administrators_role",
        ),
        db.UniqueConstraint("email", name="uq_administrators_email"),
    )

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(254), nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    account_active = db.Column(
        db.Boolean, nullable=False, default=True, server_default="true"
    )
    suspended_at = db.Column(db.DateTime(timezone=True))
    role = db.Column(db.String(16), nullable=False, default="admin", server_default="admin")
    auth_version = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    @property
    def is_active(self):
        return self.account_active and self.suspended_at is None

    @property
    def is_admin(self):
        return self.role in {"admin", "superadmin"}

    @property
    def is_super_admin(self):
        return self.role == "superadmin"

    def get_id(self):
        return f"admin:{self.id}:{self.auth_version}"


class EmailVerificationToken(db.Model):
    __tablename__ = "email_verification_tokens"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    used_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())


class PasswordResetToken(db.Model):
    __tablename__ = "password_reset_tokens"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    used_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())


class AuthLoginAttempt(db.Model):
    __tablename__ = "auth_login_attempts"
    __table_args__ = (
        Index("ix_auth_login_attempts_email_created", "email_fingerprint", "created_at"),
        Index("ix_auth_login_attempts_source_created", "source_fingerprint", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    email_fingerprint = db.Column(db.String(64), nullable=False)
    source_fingerprint = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())


class AuthAuditEvent(db.Model):
    __tablename__ = "auth_audit_events"
    __table_args__ = (
        Index("ix_auth_audit_events_type_occurred", "event_type", "occurred_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    event_type = db.Column(db.String(64), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    administrator_id = db.Column(
        db.Integer, db.ForeignKey("administrators.id", ondelete="SET NULL")
    )
    subject_fingerprint = db.Column(db.String(64))
    source_fingerprint = db.Column(db.String(64))
    occurred_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())


class MobileSession(db.Model):
    __tablename__ = "mobile_sessions"
    __table_args__ = (
        Index("ix_mobile_sessions_user_created", "user_id", "created_at"),
        Index("ix_mobile_sessions_family_id", "family_id"),
    )

    id = db.Column(db.String(36), primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    family_id = db.Column(db.String(64), nullable=False)
    device_name = db.Column(db.String(120), nullable=False, default="Mobile Device")
    device_platform = db.Column(db.String(32), nullable=False, default="android")
    device_id = db.Column(db.String(120))
    access_token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    refresh_token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    access_expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    refresh_expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    auth_version = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    last_used_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    revoked_at = db.Column(db.DateTime(timezone=True))
    revocation_reason = db.Column(db.String(64))
    replaced_by_session_id = db.Column(db.String(36))
    ip_address = db.Column(db.String(45))
    user_agent = db.Column(db.String(255))

    user = db.relationship("User", backref=db.backref("mobile_sessions", lazy="dynamic", cascade="all, delete-orphan"))

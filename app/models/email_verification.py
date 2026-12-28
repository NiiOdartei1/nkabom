from sqlalchemy import CheckConstraint, func

from app.extensions import db


class EmailVerificationPolicy(db.Model):
    __tablename__ = "email_verification_policies"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_email_verification_policy_singleton"),
    )

    id = db.Column(db.Integer, primary_key=True, default=1)
    required = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    updated_by_id = db.Column(
        db.Integer,
        db.ForeignKey("administrators.id", ondelete="SET NULL"),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class UserEmailVerificationState(db.Model):
    __tablename__ = "user_email_verification_states"
    __table_args__ = (
        CheckConstraint(
            "state IN ('PENDING', 'VERIFIED', 'NOT_REQUIRED')",
            name="ck_user_email_verification_state",
        ),
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    state = db.Column(
        db.String(16),
        nullable=False,
        default="PENDING",
        server_default="PENDING",
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

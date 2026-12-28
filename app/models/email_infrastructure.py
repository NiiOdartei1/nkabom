from sqlalchemy import CheckConstraint, Index, UniqueConstraint, func

from app.extensions import db


class EmailInfrastructureSettings(db.Model):
    __tablename__ = "email_infrastructure_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_email_infrastructure_singleton"),
        CheckConstraint(
            "status IN ('NOT_CONFIGURED', 'DISABLED', 'CONFIGURED', 'ACTIVE', 'ERROR')",
            name="ck_email_infrastructure_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True, default=1)
    interface_enabled = db.Column(
        db.Boolean, nullable=False, default=False, server_default="false"
    )
    delivery_enabled = db.Column(
        db.Boolean, nullable=False, default=False, server_default="false"
    )
    provider_type = db.Column(
        db.String(32), nullable=False, default="smtp", server_default="smtp"
    )
    status = db.Column(
        db.String(20),
        nullable=False,
        default="NOT_CONFIGURED",
        server_default="NOT_CONFIGURED",
    )
    smtp_host = db.Column(db.String(255))
    smtp_port = db.Column(db.Integer)
    smtp_username = db.Column(db.String(254))
    smtp_password_encrypted = db.Column(db.Text)
    smtp_use_tls = db.Column(
        db.Boolean, nullable=False, default=True, server_default="true"
    )
    smtp_use_ssl = db.Column(
        db.Boolean, nullable=False, default=False, server_default="false"
    )
    sender_email = db.Column(db.String(254))
    sender_name = db.Column(db.String(120))
    last_error_code = db.Column(db.String(64))
    updated_by_id = db.Column(
        db.Integer, db.ForeignKey("administrators.id", ondelete="SET NULL")
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class EmailOutbox(db.Model):
    __tablename__ = "email_outbox"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'sent')",
            name="ck_email_outbox_status",
        ),
        UniqueConstraint("dedupe_key", name="uq_email_outbox_dedupe_key"),
        Index("ix_email_outbox_status_created", "status", "created_at"),
        Index("ix_email_outbox_recipient_created", "recipient", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    recipient = db.Column(db.String(254), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    body_encrypted = db.Column(db.Text, nullable=False)
    status = db.Column(
        db.String(16), nullable=False, default="queued", server_default="queued"
    )
    attempt_count = db.Column(
        db.Integer, nullable=False, default=0, server_default="0"
    )
    last_error_code = db.Column(db.String(64))
    dedupe_key = db.Column(db.String(180))
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    sent_at = db.Column(db.DateTime(timezone=True))

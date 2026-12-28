from sqlalchemy import CheckConstraint, Index

from app.extensions import db


class ActivityAuditEvent(db.Model):
    __tablename__ = "activity_audit_events"
    __table_args__ = (
        Index("ix_activity_audit_actor_created", "actor_id", "created_at"),
        Index("ix_activity_audit_target", "target_type", "target_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    administrator_id = db.Column(
        db.Integer, db.ForeignKey("administrators.id", ondelete="SET NULL")
    )
    event_type = db.Column(db.String(64), nullable=False)
    target_type = db.Column(db.String(24), nullable=False)
    target_id = db.Column(db.Integer)
    details = db.Column(db.JSON)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())


class RateLimitBucket(db.Model):
    __tablename__ = "rate_limit_buckets"
    __table_args__ = (
        CheckConstraint("count > 0", name="ck_rate_limit_positive_count"),
        Index("ix_rate_limit_bucket_window", "window_start"),
    )

    action = db.Column(db.String(40), primary_key=True)
    subject_hash = db.Column(db.String(64), primary_key=True)
    window_start = db.Column(db.DateTime(timezone=True), primary_key=True)
    count = db.Column(db.Integer, nullable=False, default=0, server_default="0")

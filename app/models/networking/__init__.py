from sqlalchemy import CheckConstraint, Index, UniqueConstraint, text

from app.extensions import db


class ConnectionRequest(db.Model):
    __tablename__ = "connection_requests"
    __table_args__ = (
        CheckConstraint("requester_id != recipient_id", name="ck_connection_request_not_self"),
        CheckConstraint("pair_low_id < pair_high_id", name="ck_connection_request_pair_order"),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'withdrawn')",
            name="ck_connection_request_status",
        ),
        Index(
            "uq_connection_request_pending_pair",
            "pair_low_id",
            "pair_high_id",
            unique=True,
            sqlite_where=text("status = 'pending'"),
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_connection_requests_recipient_status", "recipient_id", "status", "created_at"),
        Index("ix_connection_requests_requester_status", "requester_id", "status", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    requester_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    recipient_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    pair_low_id = db.Column(db.Integer, nullable=False)
    pair_high_id = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending", server_default="pending")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )


class Connection(db.Model):
    __tablename__ = "connections"
    __table_args__ = (
        UniqueConstraint("user_low_id", "user_high_id", name="uq_connection_user_pair"),
        CheckConstraint("user_low_id < user_high_id", name="ck_connection_pair_order"),
        Index("ix_connections_user_low", "user_low_id"),
        Index("ix_connections_user_high", "user_high_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_low_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    user_high_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())


class Following(db.Model):
    __tablename__ = "followings"
    __table_args__ = (
        UniqueConstraint("follower_id", "followed_id", name="uq_following_pair"),
        CheckConstraint("follower_id != followed_id", name="ck_following_not_self"),
        Index("ix_followings_follower_created", "follower_id", "created_at"),
        Index("ix_followings_followed_created", "followed_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    follower_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    followed_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())


class UserBlock(db.Model):
    __tablename__ = "user_blocks"
    __table_args__ = (
        UniqueConstraint("blocker_id", "blocked_id", name="uq_user_block_pair"),
        CheckConstraint("blocker_id != blocked_id", name="ck_user_block_not_self"),
        Index("ix_user_blocks_blocked", "blocked_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    blocker_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    blocked_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

from sqlalchemy import CheckConstraint, Index, UniqueConstraint

from app.extensions import db


class Conversation(db.Model):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint(
            "participant_low_id < participant_high_id",
            name="ck_conversation_participant_order",
        ),
        UniqueConstraint(
            "participant_low_id",
            "participant_high_id",
            name="uq_conversation_participants",
        ),
        Index("ix_conversations_low_last_message", "participant_low_id", "last_message_at"),
        Index("ix_conversations_high_last_message", "participant_high_id", "last_message_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    participant_low_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    participant_high_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
    )
    last_message_at = db.Column(db.DateTime(timezone=True))

    participant_low = db.relationship("User", foreign_keys=[participant_low_id])
    participant_high = db.relationship("User", foreign_keys=[participant_high_id])


class ConversationParticipant(db.Model):
    __tablename__ = "conversation_participants"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "user_id",
            name="uq_conversation_participant",
        ),
        CheckConstraint(
            "last_read_message_id IS NULL OR last_read_message_id > 0",
            name="ck_conversation_read_cursor",
        ),
        Index("ix_conversation_participants_user_archived", "user_id", "archived_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(
        db.Integer,
        db.ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    last_read_message_id = db.Column(db.Integer)
    archived_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
    )

    conversation = db.relationship("Conversation")
    user = db.relationship("User")


class Message(db.Model):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(
            "length(body) BETWEEN 1 AND 5000",
            name="ck_message_body_length",
        ),
        UniqueConstraint(
            "conversation_id",
            "sender_id",
            "client_message_id",
            name="uq_message_client_id",
        ),
        Index("ix_messages_conversation_id_id", "conversation_id", "id"),
        Index("ix_messages_conversation_sender_id", "conversation_id", "sender_id", "id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(
        db.Integer,
        db.ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    sender_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    body = db.Column(db.Text, nullable=False)
    client_message_id = db.Column(db.String(64))
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
    )

    conversation = db.relationship("Conversation")
    sender = db.relationship("User")


class MessageHide(db.Model):
    __tablename__ = "message_hides"
    __table_args__ = (
        UniqueConstraint("message_id", "user_id", name="uq_message_hidden_for_user"),
        Index("ix_message_hides_user_message", "user_id", "message_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    message_id = db.Column(db.Integer, db.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    hidden_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

    message = db.relationship("Message")
    user = db.relationship("User")


class Notification(db.Model):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_recipient_created", "recipient_id", "created_at"),
        Index("ix_notifications_recipient_unread", "recipient_id", "read_at", "created_at"),
        Index("uq_notifications_dedupe_key", "dedupe_key", unique=True),
    )

    id = db.Column(db.Integer, primary_key=True)
    recipient_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    administrator_id = db.Column(
        db.Integer, db.ForeignKey("administrators.id", ondelete="SET NULL")
    )
    event_type = db.Column(db.String(40), nullable=False)
    category = db.Column(db.String(24), nullable=False, default="system", server_default="system")
    target_type = db.Column(db.String(24), nullable=False)
    target_id = db.Column(db.Integer)
    message = db.Column(db.String(240), nullable=False)
    dedupe_key = db.Column(db.String(160))
    read_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())


class NotificationPreference(db.Model):
    __tablename__ = "notification_preferences"
    __table_args__ = (
        CheckConstraint(
            "category IN ('networking', 'feed', 'recruitment', 'messages', "
            "'organizations', 'security', 'system')",
            name="ck_notification_preference_category",
        ),
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    category = db.Column(db.String(24), primary_key=True)
    in_app_enabled = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    email_enabled = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )

    user = db.relationship("User")


class UserDashboardPreference(db.Model):
    __tablename__ = "user_dashboard_preferences"

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    show_professionals = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    show_jobs = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    show_development = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    show_networking = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )

    user = db.relationship("User")
